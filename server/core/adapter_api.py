"""Seat adapter, manager, key vault, and prompt generator contracts.

Bridges `server/core/` + `server/api/` (owned by `core-engine`) with
`server/adapters/` (owned by `seat-runtime`), strictly aligned with
`02-seat-and-protocol.md` section 1.2.

Factory entrypoints expected from `server/adapters/__init__.py`:
- `create_key_vault(settings: Settings) -> KeyVaultProtocol`
- `create_prompt_generator(settings: Settings) -> PromptGeneratorProtocol`
- `create_seat_manager(settings: Settings, key_vault: KeyVaultProtocol | None = None) -> SeatManagerProtocol`
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from server.core.models import (
    ActionInput,
    ActionSubmission,
    AdapterType,
    Seat,
    SeatPresenceSnapshot,
    SeatUsageDelta,
    ThinkingProgressEvent,
    TurnPacket,
)

__all__ = [
    "AdapterCallbacks",
    "KeyVaultProtocol",
    "PromptGeneratorProtocol",
    "SeatAdapter",
    "SeatManagerProtocol",
]


@dataclass(slots=True)
class AdapterCallbacks:
    """Async callbacks injected by MatchActor into SeatManager / SeatAdapters.

    Enables push adapters (`api_hosted`, `rule_bot`) and pull adapters (`cli`,
    `mcp`, `human_web`) to submit actions and emit telemetry without circular
    imports or direct plugin access.
    """

    submit_action: Callable[[str, ActionSubmission, dict[str, Any]], Awaitable[dict[str, Any]]]
    on_presence_changed: Callable[[SeatPresenceSnapshot], Awaitable[None]]
    on_thinking_progress: Callable[[ThinkingProgressEvent], Awaitable[None]]
    on_usage_recorded: Callable[[SeatUsageDelta], Awaitable[None]]
    on_adapter_error: Callable[[str, str, str], Awaitable[None]]
    get_rules_prompt: Callable[[], str]
    get_private_brief: Callable[[str], str | None]
    get_default_action: Callable[[str], ActionInput | None]
    on_human_turn_opened: Callable[[str, TurnPacket], Awaitable[None]] | None = None


@runtime_checkable
class SeatAdapter(Protocol):
    """Unified seat adapter contract (Pull & Push modes)."""

    adapter_type: AdapterType

    async def bind(
        self,
        match_id: str,
        seat_id: str,
        seat_token: str,
        config: dict[str, Any],
    ) -> None: ...

    async def unbind(self) -> None: ...

    async def on_turn_open(self, packet: TurnPacket) -> None: ...

    async def on_turn_cancelled(self, turn_token: str, reason: str) -> None: ...

    async def on_seat_exited(self, summary: dict[str, Any]) -> None: ...

    async def on_match_ended(self, summary: dict[str, Any]) -> None: ...

    def get_presence(self) -> SeatPresenceSnapshot: ...


@runtime_checkable
class KeyVaultProtocol(Protocol):
    """In-memory + .env/.env.local BYOK API key vault (never writes keys to SQLite/JSONL)."""

    def set_key(
        self,
        key_name: str,
        api_key: str = "",
        *,
        persist_env_local: bool = False,
        persist_local: bool = False,
        provider: str | None = None,
        base_url: str | None = None,
    ) -> str:
        """Store raw key (and optional provider/base_url metadata) and return masked preview."""
        ...

    def get_key(self, key_ref: str) -> str | None:
        """Resolve a key reference ('env:XAI_API_KEY', 'vault:grok', or raw env var name)."""
        ...

    def has_key(self, key_ref: str) -> bool: ...

    def mask_key(self, raw_key: str) -> str: ...

    def list_configured_refs(self) -> list[dict[str, Any]]:
        """List configured key refs with masked previews only."""
        ...

    def delete_key(self, key_name: str) -> bool: ...


@runtime_checkable
class PromptGeneratorProtocol(Protocol):
    """Generates one-click copyable CLI/Bash/MCP join & nudge prompts."""

    def generate_join_prompts(
        self,
        *,
        base_url: str,
        match_id: str,
        seat_id: str,
        seat_token: str,
        seat_label: str,
        game_title: str,
        cli_abs_path: str,
        mcp_abs_path: str | None = None,
    ) -> dict[str, str]:
        """Return dict with keys: powershell, bash, mcp, join_command_ps, join_command_bash, nudge_command_ps."""
        ...


@runtime_checkable
class SeatManagerProtocol(Protocol):
    """Orchestrates seat adapters, TurnMailboxes, and runtime seat handoff."""

    async def register_seat(
        self,
        match_id: str,
        seat: Seat,
        seat_token: str,
        callbacks: AdapterCallbacks,
    ) -> SeatAdapter: ...

    async def unregister_match(self, match_id: str) -> None: ...

    def get_adapter(self, match_id: str, seat_id: str) -> SeatAdapter | None: ...

    async def replace_adapter(
        self,
        match_id: str,
        seat_id: str,
        new_adapter_type: AdapterType,
        new_config: dict[str, Any],
        new_seat_token: str,
        callbacks: AdapterCallbacks,
        current_packet: TurnPacket | None = None,
    ) -> SeatAdapter: ...

    async def dispatch_turn_open(self, match_id: str, seat_id: str, packet: TurnPacket) -> None: ...

    async def dispatch_turn_cancelled(
        self,
        match_id: str,
        seat_id: str,
        turn_token: str,
        reason: str,
    ) -> None: ...

    async def dispatch_seat_exited(
        self,
        match_id: str,
        seat_id: str,
        summary: dict[str, Any],
    ) -> None: ...

    async def dispatch_match_paused(self, match_id: str, reason: str = "") -> None: ...

    async def dispatch_match_resumed(self, match_id: str) -> None: ...

    async def dispatch_match_ended(self, match_id: str, summary: dict[str, Any]) -> None: ...

    async def dispatch_epoch_boundary(
        self,
        match_id: str,
        prev_phase: str,
        next_phase: str,
    ) -> None: ...

    async def nudge_seat(
        self,
        match_id: str,
        seat_id: str,
        current_packet: TurnPacket | None = None,
    ) -> dict[str, Any]: ...

    def get_presence(self, match_id: str, seat_id: str) -> SeatPresenceSnapshot | None: ...

    def get_all_presences(self, match_id: str) -> dict[str, SeatPresenceSnapshot]: ...

    # Pull-seat (CLI / MCP / Human) mailbox coordination
    async def mark_seat_joined(
        self,
        match_id: str,
        seat_id: str,
        client_label: str | None = None,
    ) -> SeatPresenceSnapshot: ...

    async def wait_for_signal(
        self,
        match_id: str,
        seat_id: str,
        timeout_sec: float,
    ) -> str:
        """Block on seat's TurnMailbox until woken or timeout.

        Returns one of: 'turn_open', 'state_change', 'paused', 'exited',
        'match_ended', 'timeout', 'cancelled'.
        """
        ...

    def notify_seat(self, match_id: str, seat_id: str, signal: str = "state_change") -> None: ...

    def notify_all_seats(self, match_id: str, signal: str = "state_change") -> None: ...

    def mark_seat_thinking(self, match_id: str, seat_id: str) -> None: ...

    def mark_seat_submitted(self, match_id: str, seat_id: str) -> None: ...

    def mark_seat_disconnected(self, match_id: str, seat_id: str) -> None: ...
