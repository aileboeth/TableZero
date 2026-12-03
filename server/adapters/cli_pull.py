"""Pull-mode TurnMailbox and CLI/MCP SeatAdapter.

Implements zero-polling HTTP long-poll wakeup coordination (`act --wait` / `wait`),
explicit client ACK tracking, same-seat fast-path support, and clean terminal
delivery for `ELIMINATED_EXIT` / `MATCH_ENDED`.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from server.core.adapter_api import AdapterCallbacks
from server.core.models import (
    AdapterType,
    SeatPresenceSnapshot,
    SeatPresenceState,
    TurnPacket,
)


def _now_ms() -> int:
    return int(time.time() * 1000)


class TurnMailbox:
    """Per-seat asyncio wakeup mailbox for pull-mode adapters (CLI, MCP, Human Web).

    Combines an asyncio.Event (for state visibility) with a single active
    asyncio.Future waiter so:
    - Signals posted before `wait_for_signal()` are latched and consumed immediately
      (zero missed wakeups).
    - Signals posted while a client is blocked wake the waiter immediately.
    - Reconnecting clients cleanly supersede stale waiters with `"cancelled"`.
    - Terminal signals (`exited`, `match_ended`) never hang subsequent polls.
    """

    def __init__(self, match_id: str, seat_id: str) -> None:
        self.match_id = match_id
        self.seat_id = seat_id
        self._event = asyncio.Event()
        self._pending_signal: str | None = None
        self._waiters: set[asyncio.Future[str]] = set()
        self._closed: bool = False

        self.pending_packet: TurnPacket | None = None
        self.active_turn_token: str | None = None
        self.exited_summary: dict[str, Any] | None = None
        self.ended_summary: dict[str, Any] | None = None
        self.last_heartbeat_ms: int | None = None
        self.client_label: str | None = None
        self.last_acked_seq: int = 0
        self.paused: bool = False

    def touch_heartbeat(self) -> int:
        ts = _now_ms()
        self.last_heartbeat_ms = ts
        return ts

    def record_ack(self, ack_seq: int | None) -> int:
        if ack_seq is not None and ack_seq > self.last_acked_seq:
            self.last_acked_seq = ack_seq
        return self.last_acked_seq

    def post_signal(self, signal: str) -> None:
        """Deliver a wakeup signal to waiting client(s) or latch it for the next poll."""
        live_waiters = [w for w in list(self._waiters) if not w.done()]
        self._waiters.clear()
        if live_waiters:
            self._pending_signal = None
            self._event.clear()
            for waiter in live_waiters:
                waiter.set_result(signal)
            return
        self._pending_signal = signal
        self._event.set()

    def deliver_turn(self, packet: TurnPacket) -> None:
        self.pending_packet = packet
        self.active_turn_token = packet.turn_token
        self.paused = False
        self.post_signal("turn_open")

    def clear_turn(self, turn_token: str | None = None, *, clear_pending_turn_signal: bool = True) -> None:
        if turn_token is None or self.active_turn_token == turn_token:
            self.pending_packet = None
            self.active_turn_token = None
            if clear_pending_turn_signal and self._pending_signal == "turn_open":
                self._pending_signal = None
                self._event.clear()

    def mark_submitted(self) -> None:
        """Clear previous turn wakeup state right after a valid submission is accepted."""
        self.pending_packet = None
        self.active_turn_token = None
        if self._pending_signal in ("turn_open", "state_change"):
            self._pending_signal = None
            self._event.clear()

    def mark_paused(self) -> None:
        self.paused = True
        self.post_signal("paused")

    def mark_resumed(self) -> None:
        self.paused = False
        self.post_signal("turn_open" if self.active_turn_token else "state_change")

    def mark_exited(self, summary: dict[str, Any]) -> None:
        self.exited_summary = dict(summary)
        self.pending_packet = None
        self.active_turn_token = None
        self.post_signal("exited")

    def mark_ended(self, summary: dict[str, Any]) -> None:
        self.ended_summary = dict(summary)
        self.pending_packet = None
        self.active_turn_token = None
        self.post_signal("match_ended")

    def cancel_waiters(self) -> None:
        self._closed = True
        self.post_signal("timeout")

    async def wait_for_signal(self, timeout_sec: float) -> str:
        """Block until a wakeup signal arrives or timeout_sec elapses."""
        self.touch_heartbeat()

        if self._closed:
            return "timeout"
        if self.ended_summary is not None:
            return "match_ended"
        if self.exited_summary is not None:
            return "exited"

        if self._pending_signal is not None:
            sig = self._pending_signal
            self._pending_signal = None
            self._event.clear()
            return sig

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[str] = loop.create_future()
        self._waiters.add(fut)

        try:
            wait_s = max(0.05, float(timeout_sec))
            result = await asyncio.wait_for(fut, timeout=wait_s)
            self.touch_heartbeat()
            return result
        except asyncio.TimeoutError:
            self._waiters.discard(fut)
            self.touch_heartbeat()
            return "timeout"
        except asyncio.CancelledError:
            self._waiters.discard(fut)
            raise
        finally:
            self._waiters.discard(fut)


class CliPullSeatAdapter:
    """Pull-mode seat adapter for autonomous CLI (`cli/arena.py`) and MCP (`cli/mcp_bridge.py`) agents."""

    def __init__(
        self,
        *,
        adapter_type: AdapterType = AdapterType.CLI,
        callbacks: AdapterCallbacks | None = None,
    ) -> None:
        if adapter_type not in (AdapterType.CLI, AdapterType.MCP):
            raise ValueError(f"CliPullSeatAdapter supports CLI/MCP only, got {adapter_type}")
        self.adapter_type: AdapterType = adapter_type
        self._callbacks = callbacks
        self.match_id: str = ""
        self.seat_id: str = ""
        self.seat_token: str = ""
        self.config: dict[str, Any] = {}
        self.mailbox: TurnMailbox | None = None

        self._state: SeatPresenceState = SeatPresenceState.UNCLAIMED
        self._thinking_since_ms: int | None = None
        self._error_message: str | None = None
        self._joined: bool = False

    async def bind(
        self,
        match_id: str,
        seat_id: str,
        seat_token: str,
        config: dict[str, Any],
    ) -> None:
        self.match_id = match_id
        self.seat_id = seat_id
        self.seat_token = seat_token
        self.config = dict(config or {})
        self.mailbox = TurnMailbox(match_id=match_id, seat_id=seat_id)
        self._state = SeatPresenceState.UNCLAIMED
        self._thinking_since_ms = None
        self._error_message = None
        self._joined = False

    async def unbind(self) -> None:
        if self.mailbox is not None:
            self.mailbox.cancel_waiters()

    def _ensure_mailbox(self) -> TurnMailbox:
        if self.mailbox is None:
            self.mailbox = TurnMailbox(match_id=self.match_id, seat_id=self.seat_id)
        return self.mailbox

    async def _emit_presence(self) -> None:
        if self._callbacks is not None:
            await self._callbacks.on_presence_changed(self.get_presence())

    def _schedule_presence_emit(self) -> None:
        if self._callbacks is None:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._callbacks.on_presence_changed(self.get_presence()))
        except RuntimeError:
            pass

    async def mark_joined(self, client_label: str | None = None) -> SeatPresenceSnapshot:
        mb = self._ensure_mailbox()
        mb.touch_heartbeat()
        if client_label:
            mb.client_label = client_label
        self._joined = True
        self._error_message = None
        if self._state != SeatPresenceState.ELIMINATED:
            if mb.paused:
                self._state = SeatPresenceState.PAUSED
            elif mb.active_turn_token:
                self._state = SeatPresenceState.WAITING_ACTION
            else:
                self._state = SeatPresenceState.READY
        await self._emit_presence()
        return self.get_presence()

    async def on_turn_open(self, packet: TurnPacket) -> None:
        if self._state == SeatPresenceState.ELIMINATED:
            return
        mb = self._ensure_mailbox()
        self._error_message = None
        self._state = SeatPresenceState.WAITING_ACTION
        self._thinking_since_ms = None
        mb.deliver_turn(packet)
        await self._emit_presence()

    async def on_turn_cancelled(self, turn_token: str, reason: str) -> None:
        mb = self._ensure_mailbox()
        mb.clear_turn(turn_token)
        if self._state in (SeatPresenceState.WAITING_ACTION, SeatPresenceState.THINKING):
            self._state = SeatPresenceState.READY if self._joined else SeatPresenceState.UNCLAIMED
            self._thinking_since_ms = None
        mb.post_signal("state_change")
        await self._emit_presence()

    async def on_match_paused(self, reason: str = "") -> None:
        mb = self._ensure_mailbox()
        if self._state != SeatPresenceState.ELIMINATED:
            self._state = SeatPresenceState.PAUSED
            self._thinking_since_ms = None
        mb.mark_paused()
        await self._emit_presence()

    async def on_match_resumed(self) -> None:
        mb = self._ensure_mailbox()
        if self._state == SeatPresenceState.PAUSED:
            if mb.active_turn_token:
                self._state = SeatPresenceState.WAITING_ACTION
            elif self._joined:
                self._state = SeatPresenceState.READY
            else:
                self._state = SeatPresenceState.UNCLAIMED
        mb.mark_resumed()
        await self._emit_presence()

    async def on_seat_exited(self, summary: dict[str, Any]) -> None:
        mb = self._ensure_mailbox()
        self._state = SeatPresenceState.ELIMINATED
        self._thinking_since_ms = None
        mb.mark_exited(summary)
        await self._emit_presence()

    async def on_match_ended(self, summary: dict[str, Any]) -> None:
        mb = self._ensure_mailbox()
        self._thinking_since_ms = None
        if self._state != SeatPresenceState.ELIMINATED:
            self._state = SeatPresenceState.READY if self._joined else SeatPresenceState.UNCLAIMED
        mb.mark_ended(summary)
        await self._emit_presence()

    def mark_thinking(self) -> None:
        mb = self._ensure_mailbox()
        mb.touch_heartbeat()
        if self._state != SeatPresenceState.ELIMINATED:
            self._state = SeatPresenceState.THINKING
            if self._thinking_since_ms is None:
                self._thinking_since_ms = _now_ms()
            self._schedule_presence_emit()

    def mark_submitted(self) -> None:
        mb = self._ensure_mailbox()
        mb.touch_heartbeat()
        mb.mark_submitted()
        self._thinking_since_ms = None
        if self._state != SeatPresenceState.ELIMINATED:
            self._state = SeatPresenceState.SUBMITTED
            self._schedule_presence_emit()

    def mark_disconnected(self) -> None:
        if self._state != SeatPresenceState.ELIMINATED:
            self._state = SeatPresenceState.DISCONNECTED
            self._thinking_since_ms = None
            self._schedule_presence_emit()

    def notify(self, signal: str = "state_change") -> None:
        self._ensure_mailbox().post_signal(signal)

    async def wait_for_signal(self, timeout_sec: float) -> str:
        return await self._ensure_mailbox().wait_for_signal(timeout_sec)

    def get_presence(self) -> SeatPresenceSnapshot:
        mb = self.mailbox
        return SeatPresenceSnapshot(
            seat_id=self.seat_id,
            adapter_type=self.adapter_type,
            state=self._state,
            thinking_since_ms=self._thinking_since_ms,
            last_heartbeat_ms=mb.last_heartbeat_ms if mb is not None else None,
            stream_stage="idle",
            stream_chars=0,
            estimated_tps=None,
            error_message=self._error_message,
        )
