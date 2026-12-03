"""Multi-match lifecycle manager, crash recovery coordinator, and What-If fork engine."""

from __future__ import annotations

import copy
import logging
import random
import secrets
from datetime import datetime
from typing import Any

from server.api.ws_hub import WsHub
from server.config import Settings
from server.core.adapter_api import PromptGeneratorProtocol, SeatManagerProtocol
from server.core.errors import MatchNotFoundError
from server.core.match_actor import MatchActor
from server.core.models import (
    AdapterType,
    Match,
    MatchLimits,
    MatchStatus,
    Seat,
    SeatPresenceState,
    generate_seat_token,
    generate_turn_token,
    hash_token,
    utc_now,
)
from server.core.registry import PluginRegistry
from server.storage.event_log import EventLogStore
from server.storage.sqlite_store import SqliteStore, serialize_rng_state

logger = logging.getLogger(__name__)

DEFAULT_AVATAR_COLORS = [
    "#F43F5E",  # Coral Red
    "#22D3EE",  # Neon Cyan
    "#10B981",  # Emerald
    "#F59E0B",  # Amber Gold
    "#A855F7",  # Vivid Purple
    "#EC4899",  # Pink
    "#3B82F6",  # Electric Blue
    "#84CC16",  # Lime
]


class MatchManager:
    """Registry of active MatchActors with crash recovery and What-If timeline forking."""

    def __init__(
        self,
        *,
        registry: PluginRegistry,
        store: SqliteStore,
        event_log: EventLogStore,
        seat_manager: SeatManagerProtocol,
        ws_hub: WsHub,
        settings: Settings,
        prompt_generator: PromptGeneratorProtocol,
    ) -> None:
        self.registry = registry
        self.store = store
        self.event_log = event_log
        self.seat_manager = seat_manager
        self.ws_hub = ws_hub
        self.settings = settings
        self.prompt_generator = prompt_generator

        self._actors: dict[str, MatchActor] = {}

    async def startup_recover(self) -> list[str]:
        """Scan SQLite for running/paused matches and restore them safely frozen as PAUSED."""
        recoverable = await self.store.list_recoverable_matches()
        recovered_ids: list[str] = []
        for match in recoverable:
            if not self.registry.has(match.game_id):
                logger.warning(
                    "Skipping recovery of match %s: plugin '%s' not registered.",
                    match.match_id,
                    match.game_id,
                )
                continue
            plugin = self.registry.get(match.game_id)
            actor = MatchActor(
                match=match,
                plugin=plugin,
                store=self.store,
                event_log=self.event_log,
                seat_manager=self.seat_manager,
                ws_hub=self.ws_hub,
                settings=self.settings,
                prompt_generator=self.prompt_generator,
            )
            await actor.restore_from_storage()
            await actor.register_all_adapters()
            self._actors[match.match_id] = actor
            recovered_ids.append(match.match_id)
        if recovered_ids:
            logger.info("Recovered %d match(es) into safe PAUSED state: %s", len(recovered_ids), recovered_ids)
        return recovered_ids

    async def shutdown(self) -> None:
        for actor in list(self._actors.values()):
            await actor.shutdown()
        self._actors.clear()

    async def create_match(
        self,
        *,
        game_id: str,
        title: str | None = None,
        config: dict[str, Any] | None = None,
        seats_spec: list[dict[str, Any]],
        seed: int | None = None,
        limits: MatchLimits | None = None,
        auto_start: bool = False,
    ) -> tuple[MatchActor, dict[str, str]]:
        plugin = self.registry.get(game_id)
        seat_count = len(seats_spec)
        if seat_count < plugin.manifest.min_players or seat_count > plugin.manifest.max_players:
            from server.core.errors import InvalidActionSchemaError

            raise InvalidActionSchemaError(
                f"Game '{game_id}' requires {plugin.manifest.min_players}–{plugin.manifest.max_players} seats (got {seat_count})."
            )

        normalized_config = plugin.validate_config(dict(config or {}), seat_count)
        now = utc_now()
        match_id = f"m_{now.strftime('%Y%m%d')}_{secrets.token_hex(3)}"
        resolved_seed = seed if seed is not None else secrets.randbelow(2**31 - 1)
        resolved_limits = limits or MatchLimits(
            default_turn_timeout_sec=self.settings.default_turn_timeout_sec,
            poll_timeout_sec=self.settings.default_poll_timeout_sec,
            max_total_turns=self.settings.max_total_turns,
            max_consecutive_system_steps=self.settings.max_consecutive_system_steps,
        )

        seats: list[Seat] = []
        plain_tokens: dict[str, str] = {}
        for idx, spec in enumerate(seats_spec, start=1):
            seat_id = spec.get("seat_id") or f"seat_{idx}"
            raw_token = generate_seat_token()
            plain_tokens[seat_id] = raw_token
            adapter_type = AdapterType(spec.get("adapter_type", AdapterType.RULE_BOT.value))
            initial_presence = (
                SeatPresenceState.READY
                if adapter_type in (AdapterType.RULE_BOT, AdapterType.API_HOSTED)
                else SeatPresenceState.UNCLAIMED
            )
            seats.append(
                Seat(
                    seat_id=seat_id,
                    display_name=spec.get("display_name") or f"Player-{idx}",
                    avatar_color=spec.get("avatar_color")
                    or DEFAULT_AVATAR_COLORS[(idx - 1) % len(DEFAULT_AVATAR_COLORS)],
                    adapter_type=adapter_type,
                    model_label=spec.get("model_label"),
                    adapter_config=dict(spec.get("adapter_config") or {}),
                    presence_state=initial_presence,
                    seat_token_hash=hash_token(raw_token),
                )
            )

        match = Match(
            match_id=match_id,
            game_id=game_id,
            game_version=plugin.manifest.version,
            title=title or f"{plugin.manifest.name} · {match_id[-6:]}",
            status=MatchStatus.LOBBY,
            seed=resolved_seed,
            config=normalized_config,
            seats=seats,
            limits=resolved_limits,
            created_at=now,
        )

        await self.store.save_match(match)
        self.event_log.init_match_log(match)

        actor = MatchActor(
            match=match,
            plugin=plugin,
            store=self.store,
            event_log=self.event_log,
            seat_manager=self.seat_manager,
            ws_hub=self.ws_hub,
            settings=self.settings,
            prompt_generator=self.prompt_generator,
            seat_tokens=plain_tokens,
        )
        await actor.register_all_adapters()
        self._actors[match_id] = actor

        if auto_start:
            await actor.start_match()

        return actor, plain_tokens

    async def get_actor(self, match_id: str) -> MatchActor:
        actor = self._actors.get(match_id)
        if actor is not None:
            return actor

        match = await self.store.load_match(match_id)
        if match is None:
            raise MatchNotFoundError(match_id)

        plugin = self.registry.get(match.game_id)
        actor = MatchActor(
            match=match,
            plugin=plugin,
            store=self.store,
            event_log=self.event_log,
            seat_manager=self.seat_manager,
            ws_hub=self.ws_hub,
            settings=self.settings,
            prompt_generator=self.prompt_generator,
        )
        await actor.restore_from_storage()
        if match.status in (MatchStatus.LOBBY, MatchStatus.RUNNING, MatchStatus.PAUSED):
            await actor.register_all_adapters()
        self._actors[match_id] = actor
        return actor

    async def list_matches(
        self,
        *,
        status: MatchStatus | None = None,
        game_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        matches = await self.store.list_matches(status=status, game_id=game_id, limit=limit)
        summaries: list[dict[str, Any]] = []
        for m in matches:
            active = self._actors.get(m.match_id)
            if active is not None:
                summaries.append(active.build_match_summary_locked())
            else:
                summaries.append(
                    {
                        "match_id": m.match_id,
                        "game_id": m.game_id,
                        "game_version": m.game_version,
                        "title": m.title,
                        "status": m.status.value,
                        "seed": m.seed,
                        "config": m.config,
                        "seats": [s.to_public_info().model_dump(mode="json") for s in m.seats],
                        "current_phase": (
                            m.current_phase.model_dump(mode="json", exclude={"active_turn_tokens"})
                            if m.current_phase
                            else None
                        ),
                        "turn_seq": m.turn_seq,
                        "event_seq": m.event_seq,
                        "outcome": m.outcome.model_dump(mode="json") if m.outcome else None,
                        "parent_match_id": m.parent_match_id,
                        "forked_from_seq": m.forked_from_seq,
                        "created_at": m.created_at.isoformat(),
                        "started_at": m.started_at.isoformat() if m.started_at else None,
                        "finished_at": m.finished_at.isoformat() if m.finished_at else None,
                    }
                )
        return summaries

    async def fork_match(
        self,
        src_match_id: str,
        *,
        from_turn_seq: int | None = None,
        from_event_seq: int | None = None,
        new_seed: int | None = None,
        seat_overrides: dict[str, dict[str, Any]] | None = None,
        title: str | None = None,
    ) -> tuple[MatchActor, dict[str, str]]:
        """Create a What-If parallel universe match forked from a historical snapshot (starts PAUSED)."""
        src_match = await self.store.load_match(src_match_id)
        if src_match is None:
            raise MatchNotFoundError(src_match_id)
        plugin = self.registry.get(src_match.game_id)

        if from_turn_seq is not None:
            snap = await self.store.get_snapshot_by_turn(src_match_id, from_turn_seq)
        elif from_event_seq is not None:
            snap = await self.store.get_snapshot_at_or_before_event(src_match_id, from_event_seq)
        else:
            snap = await self.store.get_latest_snapshot(src_match_id)

        if snap is None:
            from server.core.errors import InvalidActionSchemaError

            raise InvalidActionSchemaError(
                f"No snapshot found for match '{src_match_id}' to fork from."
            )

        now = utc_now()
        fork_id = f"m_{now.strftime('%Y%m%d')}_{secrets.token_hex(3)}"
        resolved_seed = new_seed if new_seed is not None else src_match.seed

        overrides = seat_overrides or {}
        fork_seats: list[Seat] = []
        plain_tokens: dict[str, str] = {}
        for s in src_match.seats:
            raw_token = generate_seat_token()
            plain_tokens[s.seat_id] = raw_token
            ov = overrides.get(s.seat_id, {})
            new_type = AdapterType(ov["adapter_type"]) if "adapter_type" in ov else s.adapter_type
            fork_seats.append(
                Seat(
                    seat_id=s.seat_id,
                    display_name=ov.get("display_name", s.display_name),
                    avatar_color=ov.get("avatar_color", s.avatar_color),
                    adapter_type=new_type,
                    model_label=ov.get("model_label", s.model_label),
                    adapter_config=dict(ov.get("adapter_config", s.adapter_config)),
                    presence_state=SeatPresenceState.PAUSED,
                    seat_token_hash=hash_token(raw_token),
                    last_acked_event_seq=0,
                    role_card_acked=False,
                    role_brief_seq=max(1, snap.event_seq),
                )
            )

        # Regenerate fresh active_turn_tokens for the forked timeline
        fork_phase = snap.phase_state.model_copy(deep=True)
        fork_phase.deadline_at = None
        fork_phase.active_turn_tokens = {
            sid: generate_turn_token(fork_id, snap.turn_seq, sid)
            for sid in fork_phase.policy.expected_seats
        }

        fork_match = Match(
            match_id=fork_id,
            game_id=src_match.game_id,
            game_version=src_match.game_version,
            title=title or f"{src_match.title} (What-If @T{snap.turn_seq})",
            status=MatchStatus.PAUSED,
            seed=resolved_seed,
            config=copy.deepcopy(src_match.config),
            seats=fork_seats,
            current_phase=fork_phase,
            turn_seq=snap.turn_seq,
            event_seq=snap.event_seq,
            limits=src_match.limits.model_copy(deep=True),
            queued_interventions=copy.deepcopy(snap.queued_god),
            outcome=None,
            parent_match_id=src_match_id,
            forked_from_seq=snap.event_seq,
            created_at=now,
            started_at=now,
        )

        # Copy event log prefix up to snap.event_seq
        self.event_log.copy_prefix_for_fork(src_match_id, fork_match, up_to_seq=snap.event_seq)

        rng_json = (
            serialize_rng_state(random.Random(resolved_seed))
            if new_seed is not None and new_seed != src_match.seed
            else snap.rng_state_json
        )

        await self.store.save_match(fork_match)
        await self.store.save_snapshot(
            match_id=fork_id,
            turn_seq=snap.turn_seq,
            event_seq=snap.event_seq,
            phase_state=fork_phase,
            game_state=copy.deepcopy(snap.game_state),
            rng_state_json=rng_json,
            pending_actions=copy.deepcopy(snap.pending_actions),
            queued_god=copy.deepcopy(snap.queued_god),
            god_view_cache=copy.deepcopy(snap.god_view_cache),
        )

        actor = MatchActor(
            match=fork_match,
            plugin=plugin,
            store=self.store,
            event_log=self.event_log,
            seat_manager=self.seat_manager,
            ws_hub=self.ws_hub,
            settings=self.settings,
            prompt_generator=self.prompt_generator,
            seat_tokens=plain_tokens,
        )
        await actor.restore_from_storage()
        await actor.register_all_adapters()
        self._actors[fork_id] = actor
        return actor, plain_tokens
