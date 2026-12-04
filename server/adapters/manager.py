"""SeatManager — unified orchestration of Pull/Push SeatAdapters, TurnMailboxes, and Seat Handoff.

Implements SeatManagerProtocol from server/core/adapter_api.py.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from server.adapters.api_hosted import ApiHostedSeatAdapter, KeyVault
from server.adapters.cli_pull import CliPullSeatAdapter, TurnMailbox
from server.adapters.human_web import HumanWebSeatAdapter
from server.adapters.prompt_templates import PromptGenerator
from server.adapters.rule_bot import RuleBotSeatAdapter
from server.core.adapter_api import AdapterCallbacks, KeyVaultProtocol, SeatAdapter
from server.core.models import (
    AdapterType,
    Seat,
    SeatPresenceSnapshot,
    SeatPresenceState,
    TurnPacket,
)

if TYPE_CHECKING:
    from server.config import Settings

__all__ = ["SeatManager", "TurnMailbox"]


class SeatManager:
    """Orchestrates per-match SeatAdapters, TurnMailboxes, heartbeats, and hot seat handoff."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        key_vault: KeyVaultProtocol | None = None,
        prompt_generator: PromptGenerator | None = None,
    ) -> None:
        self._settings = settings
        self._key_vault: KeyVaultProtocol = key_vault if key_vault is not None else KeyVault(settings=settings)
        self._prompt_generator = prompt_generator if prompt_generator is not None else PromptGenerator(settings=settings)

        # match_id -> {seat_id -> SeatAdapter}
        self._matches: dict[str, dict[str, SeatAdapter]] = {}
        # (match_id, seat_id) -> in-memory raw seat_token (for nudge command generation; never logged)
        self._seat_tokens: dict[tuple[str, str], str] = {}
        # (match_id, seat_id) -> fallback TurnMailbox for non-pull adapters if waited on
        self._fallback_mailboxes: dict[tuple[str, str], TurnMailbox] = {}

    @property
    def key_vault(self) -> KeyVaultProtocol:
        return self._key_vault

    def _build_adapter(
        self,
        adapter_type: AdapterType,
        callbacks: AdapterCallbacks,
    ) -> SeatAdapter:
        if adapter_type in (AdapterType.CLI, AdapterType.MCP):
            return CliPullSeatAdapter(adapter_type=adapter_type, callbacks=callbacks)
        if adapter_type == AdapterType.API_HOSTED:
            return ApiHostedSeatAdapter(
                settings=self._settings,
                key_vault=self._key_vault,
                callbacks=callbacks,
            )
        if adapter_type == AdapterType.HUMAN_WEB:
            return HumanWebSeatAdapter(callbacks=callbacks)
        if adapter_type == AdapterType.RULE_BOT:
            return RuleBotSeatAdapter(callbacks=callbacks)
        raise ValueError(f"Unsupported adapter_type: {adapter_type}")

    async def register_seat(
        self,
        match_id: str,
        seat: Seat,
        seat_token: str,
        callbacks: AdapterCallbacks,
    ) -> SeatAdapter:
        seats_map = self._matches.setdefault(match_id, {})
        existing = seats_map.get(seat.seat_id)
        if existing is not None:
            await existing.unbind()

        adapter = self._build_adapter(seat.adapter_type, callbacks)
        await adapter.bind(match_id, seat.seat_id, seat_token, dict(seat.adapter_config))
        seats_map[seat.seat_id] = adapter
        self._seat_tokens[(match_id, seat.seat_id)] = seat_token

        # Respect persisted terminal presence on crash recovery
        if seat.presence_state == SeatPresenceState.ELIMINATED:
            await adapter.on_seat_exited({"reason": "restored_eliminated"})
        return adapter

    async def unregister_match(self, match_id: str) -> None:
        seats_map = self._matches.pop(match_id, {})
        for adapter in list(seats_map.values()):
            try:
                await adapter.unbind()
            except Exception:
                pass

        token_keys = [k for k in self._seat_tokens if k[0] == match_id]
        for k in token_keys:
            self._seat_tokens.pop(k, None)

        mb_keys = [k for k in self._fallback_mailboxes if k[0] == match_id]
        for k in mb_keys:
            mb = self._fallback_mailboxes.pop(k, None)
            if mb is not None:
                mb.cancel_waiters()

    def get_adapter(self, match_id: str, seat_id: str) -> SeatAdapter | None:
        return self._matches.get(match_id, {}).get(seat_id)

    def rotate_seat_token(self, match_id: str, seat_id: str, new_seat_token: str) -> None:
        """Update in-memory raw seat_token after God rotates a seat's token."""
        self._seat_tokens[(match_id, seat_id)] = new_seat_token
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is not None and hasattr(adapter, "seat_token"):
            setattr(adapter, "seat_token", new_seat_token)

    async def replace_adapter(
        self,
        match_id: str,
        seat_id: str,
        new_adapter_type: AdapterType,
        new_config: dict[str, Any],
        new_seat_token: str,
        callbacks: AdapterCallbacks,
        current_packet: TurnPacket | None = None,
    ) -> SeatAdapter:
        """Runtime Seat Handoff: cancel old adapter, rotate token, bind new adapter, replay active TurnPacket."""
        seats_map = self._matches.setdefault(match_id, {})
        old = seats_map.get(seat_id)
        if old is not None:
            await old.unbind()

        new_adapter = self._build_adapter(new_adapter_type, callbacks)
        await new_adapter.bind(match_id, seat_id, new_seat_token, dict(new_config or {}))
        seats_map[seat_id] = new_adapter
        self._seat_tokens[(match_id, seat_id)] = new_seat_token

        await callbacks.on_presence_changed(new_adapter.get_presence())

        if current_packet is not None and current_packet.is_your_turn and current_packet.turn_token:
            await new_adapter.on_turn_open(current_packet)

        return new_adapter

    async def dispatch_turn_open(self, match_id: str, seat_id: str, packet: TurnPacket) -> None:
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is not None:
            await adapter.on_turn_open(packet)
        mb = self._fallback_mailboxes.get((match_id, seat_id))
        if mb is not None:
            mb.deliver_turn(packet)

    async def dispatch_turn_cancelled(
        self,
        match_id: str,
        seat_id: str,
        turn_token: str,
        reason: str,
    ) -> None:
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is not None:
            await adapter.on_turn_cancelled(turn_token, reason)
        mb = self._fallback_mailboxes.get((match_id, seat_id))
        if mb is not None:
            mb.clear_turn(turn_token)
            mb.post_signal("state_change")

    async def dispatch_seat_exited(
        self,
        match_id: str,
        seat_id: str,
        summary: dict[str, Any],
    ) -> None:
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is not None:
            await adapter.on_seat_exited(summary)
        mb = self._fallback_mailboxes.get((match_id, seat_id))
        if mb is not None:
            mb.mark_exited(summary)

    async def dispatch_match_paused(self, match_id: str, reason: str = "") -> None:
        seats_map = self._matches.get(match_id, {})
        for adapter in list(seats_map.values()):
            hook = getattr(adapter, "on_match_paused", None)
            if callable(hook):
                try:
                    await hook(reason)
                except Exception:
                    pass

        for (m_id, _), mb in list(self._fallback_mailboxes.items()):
            if m_id == match_id:
                mb.mark_paused()

    async def dispatch_match_resumed(self, match_id: str) -> None:
        seats_map = self._matches.get(match_id, {})
        for adapter in list(seats_map.values()):
            hook = getattr(adapter, "on_match_resumed", None)
            if callable(hook):
                try:
                    await hook()
                except Exception:
                    pass

        for (m_id, _), mb in list(self._fallback_mailboxes.items()):
            if m_id == match_id:
                mb.mark_resumed()

    async def dispatch_match_ended(self, match_id: str, summary: dict[str, Any]) -> None:
        seats_map = self._matches.get(match_id, {})
        for adapter in list(seats_map.values()):
            try:
                await adapter.on_match_ended(summary)
            except Exception:
                pass
        for (m_id, _), mb in list(self._fallback_mailboxes.items()):
            if m_id == match_id:
                mb.mark_ended(summary)

    async def dispatch_epoch_boundary(
        self,
        match_id: str,
        prev_phase: str,
        next_phase: str,
    ) -> None:
        seats_map = self._matches.get(match_id, {})
        for adapter in seats_map.values():
            hook = getattr(adapter, "on_epoch_boundary", None)
            if callable(hook):
                hook(prev_phase, next_phase)

    async def nudge_seat(
        self,
        match_id: str,
        seat_id: str,
        current_packet: TurnPacket | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is None:
            return {"action": "seat_not_found", "seat_id": seat_id}

        # Push & Human adapters implement native nudge()
        native_nudge = getattr(adapter, "nudge", None)
        if callable(native_nudge):
            return await native_nudge(current_packet)

        # Pull CLI / MCP adapters: wake mailbox + generate copyable resume/resync command
        self.notify_seat(match_id, seat_id, "state_change")
        effective_base_url = (
            base_url.strip().rstrip("/")
            if base_url and base_url.strip()
            else (
                self._settings.base_url.rstrip("/")
                if self._settings is not None
                else "http://127.0.0.1:8765"
            )
        )
        cli_path = (
            str(self._settings.cli_script_path)
            if self._settings is not None
            else "cli/arena.py"
        )
        raw_token = self._seat_tokens.get((match_id, seat_id), "<seat_token>")
        cmds = self._prompt_generator.build_nudge_commands(
            base_url=effective_base_url,
            match_id=match_id,
            seat_id=seat_id,
            seat_token=raw_token,
            cli_abs_path=cli_path,
        )
        return {
            "action": "cli_nudge_command",
            "seat_id": seat_id,
            "adapter_type": adapter.adapter_type.value,
            **cmds,
        }

    def get_presence(self, match_id: str, seat_id: str) -> SeatPresenceSnapshot | None:
        adapter = self.get_adapter(match_id, seat_id)
        return adapter.get_presence() if adapter is not None else None

    def get_all_presences(self, match_id: str) -> dict[str, SeatPresenceSnapshot]:
        seats_map = self._matches.get(match_id, {})
        return {sid: adapter.get_presence() for sid, adapter in seats_map.items()}

    # ------------------------------------------------------------------
    # Pull-Seat (CLI / MCP / Human) Mailbox Coordination
    # ------------------------------------------------------------------

    def _get_or_create_fallback_mailbox(self, match_id: str, seat_id: str) -> TurnMailbox:
        key = (match_id, seat_id)
        mb = self._fallback_mailboxes.get(key)
        if mb is None:
            mb = TurnMailbox(match_id=match_id, seat_id=seat_id)
            self._fallback_mailboxes[key] = mb
        return mb

    async def mark_seat_joined(
        self,
        match_id: str,
        seat_id: str,
        client_label: str | None = None,
    ) -> SeatPresenceSnapshot:
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is None:
            return SeatPresenceSnapshot(
                seat_id=seat_id,
                adapter_type=AdapterType.CLI,
                state=SeatPresenceState.READY,
            )
        hook = getattr(adapter, "mark_joined", None)
        if callable(hook):
            return await hook(client_label=client_label)
        return adapter.get_presence()

    async def wait_for_signal(
        self,
        match_id: str,
        seat_id: str,
        timeout_sec: float,
    ) -> str:
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is not None:
            waiter = getattr(adapter, "wait_for_signal", None)
            if callable(waiter):
                return await waiter(timeout_sec)
        return await self._get_or_create_fallback_mailbox(match_id, seat_id).wait_for_signal(timeout_sec)

    def notify_seat(self, match_id: str, seat_id: str, signal: str = "state_change") -> None:
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is not None:
            notifier = getattr(adapter, "notify", None)
            if callable(notifier):
                notifier(signal)
        mb = self._fallback_mailboxes.get((match_id, seat_id))
        if mb is not None:
            mb.post_signal(signal)

    def notify_all_seats(self, match_id: str, signal: str = "state_change") -> None:
        seats_map = self._matches.get(match_id, {})
        for sid in list(seats_map.keys()):
            self.notify_seat(match_id, sid, signal)
        for (m_id, _), mb in list(self._fallback_mailboxes.items()):
            if m_id == match_id:
                mb.post_signal(signal)

    def mark_seat_thinking(self, match_id: str, seat_id: str) -> None:
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is not None:
            hook = getattr(adapter, "mark_thinking", None)
            if callable(hook):
                hook()

    def mark_seat_submitted(self, match_id: str, seat_id: str) -> None:
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is not None:
            hook = getattr(adapter, "mark_submitted", None)
            if callable(hook):
                hook()
        mb = self._fallback_mailboxes.get((match_id, seat_id))
        if mb is not None:
            mb.mark_submitted()

    def mark_seat_disconnected(self, match_id: str, seat_id: str) -> None:
        adapter = self.get_adapter(match_id, seat_id)
        if adapter is not None:
            hook = getattr(adapter, "mark_disconnected", None)
            if callable(hook):
                hook()
