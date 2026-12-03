"""Human browser player SeatAdapter (HumanWebSeatAdapter).

Pushes `turn.opened` to the human player's seat WebSocket via
`AdapterCallbacks.on_human_turn_opened`, enforces no stressful auto-kill timeout,
and also maintains a TurnMailbox for uniform SeatManager coordination.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from server.adapters.cli_pull import TurnMailbox
from server.core.adapter_api import AdapterCallbacks
from server.core.models import (
    AdapterType,
    SeatPresenceSnapshot,
    SeatPresenceState,
    TurnPacket,
)


def _now_ms() -> int:
    return int(time.time() * 1000)


class HumanWebSeatAdapter:
    """Pull/WebSocket seat adapter for a human player in the browser."""

    adapter_type: AdapterType = AdapterType.HUMAN_WEB

    def __init__(self, *, callbacks: AdapterCallbacks | None = None) -> None:
        self._callbacks = callbacks
        self.match_id: str = ""
        self.seat_id: str = ""
        self.seat_token: str = ""
        self.config: dict[str, Any] = {}
        self.mailbox: TurnMailbox | None = None

        self._state: SeatPresenceState = SeatPresenceState.READY
        self._thinking_since_ms: int | None = None
        self._error_message: str | None = None
        self._current_packet: TurnPacket | None = None
        self._connected: bool = False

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
        self.mailbox.touch_heartbeat()
        # Human web seats created from the local lobby are immediately ready to play
        self._state = SeatPresenceState.READY
        self._thinking_since_ms = None
        self._error_message = None
        self._current_packet = None
        self._connected = True

    async def unbind(self) -> None:
        self._current_packet = None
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
        self._connected = True
        if self._state != SeatPresenceState.ELIMINATED:
            if mb.paused:
                self._state = SeatPresenceState.PAUSED
            elif self._current_packet is not None:
                self._state = SeatPresenceState.THINKING
            else:
                self._state = SeatPresenceState.READY
        await self._emit_presence()
        return self.get_presence()

    async def on_turn_open(self, packet: TurnPacket) -> None:
        if self._state == SeatPresenceState.ELIMINATED:
            return
        # Per 02-seat-and-protocol.md section 5.2: human seats default to deadline_at=None (no pressure)
        human_packet = packet.model_copy(update={"deadline_at": None})
        self._current_packet = human_packet
        self._error_message = None
        self._state = SeatPresenceState.THINKING
        self._thinking_since_ms = _now_ms()

        mb = self._ensure_mailbox()
        mb.touch_heartbeat()
        mb.deliver_turn(human_packet)

        await self._emit_presence()
        if self._callbacks is not None and self._callbacks.on_human_turn_opened is not None:
            await self._callbacks.on_human_turn_opened(self.seat_id, human_packet)

    async def on_turn_cancelled(self, turn_token: str, reason: str) -> None:
        mb = self._ensure_mailbox()
        mb.clear_turn(turn_token)
        if self._current_packet is not None and self._current_packet.turn_token == turn_token:
            self._current_packet = None
        if self._state in (SeatPresenceState.WAITING_ACTION, SeatPresenceState.THINKING):
            self._state = SeatPresenceState.READY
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
            if self._current_packet is not None:
                self._state = SeatPresenceState.THINKING
                self._thinking_since_ms = _now_ms()
            else:
                self._state = SeatPresenceState.READY
        mb.mark_resumed()
        await self._emit_presence()
        if (
            self._current_packet is not None
            and self._callbacks is not None
            and self._callbacks.on_human_turn_opened is not None
        ):
            await self._callbacks.on_human_turn_opened(self.seat_id, self._current_packet)

    async def on_seat_exited(self, summary: dict[str, Any]) -> None:
        mb = self._ensure_mailbox()
        self._current_packet = None
        self._state = SeatPresenceState.ELIMINATED
        self._thinking_since_ms = None
        mb.mark_exited(summary)
        await self._emit_presence()

    async def on_match_ended(self, summary: dict[str, Any]) -> None:
        mb = self._ensure_mailbox()
        self._current_packet = None
        self._thinking_since_ms = None
        if self._state != SeatPresenceState.ELIMINATED:
            self._state = SeatPresenceState.READY
        mb.mark_ended(summary)
        await self._emit_presence()

    async def nudge(self, current_packet: TurnPacket | None = None) -> dict[str, Any]:
        pkt = current_packet or self._current_packet
        if pkt is not None and self._callbacks is not None and self._callbacks.on_human_turn_opened is not None:
            human_pkt = pkt.model_copy(update={"deadline_at": None})
            await self._callbacks.on_human_turn_opened(self.seat_id, human_pkt)
        self._ensure_mailbox().post_signal("state_change")
        return {
            "action": "human_nudge_sent",
            "seat_id": self.seat_id,
            "has_active_turn": pkt is not None,
        }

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
        self._current_packet = None
        self._thinking_since_ms = None
        if self._state != SeatPresenceState.ELIMINATED:
            self._state = SeatPresenceState.SUBMITTED
            self._schedule_presence_emit()

    def mark_disconnected(self) -> None:
        self._connected = False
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
