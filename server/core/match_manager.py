"""Multi-match lifecycle manager, crash recovery coordinator, and What-If fork engine."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import copy
import logging
import random
import secrets
import shutil
import time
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

# Muted earthy seat colours, same as the web shell's PALETTE (ivory editorial style)
DEFAULT_AVATAR_COLORS = [
    "#D97757",  # clay
    "#6A9BCC",  # sky
    "#788C5D",  # olive
    "#C9A04E",  # ochre
    "#8E7CC3",  # heather
    "#C46A7E",  # rose
    "#5F7182",  # slate
    "#4E9A8C",  # teal
]


DEFAULT_MAX_IDLE_TERMINAL_ACTORS = 4
DEFAULT_IDLE_TERMINAL_TTL_SEC = 300.0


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
        max_idle_terminal_actors: int = DEFAULT_MAX_IDLE_TERMINAL_ACTORS,
        idle_terminal_ttl_sec: float = DEFAULT_IDLE_TERMINAL_TTL_SEC,
    ) -> None:
        self.registry = registry
        self.store = store
        self.event_log = event_log
        self.seat_manager = seat_manager
        self.ws_hub = ws_hub
        self.settings = settings
        self.prompt_generator = prompt_generator
        self.max_idle_terminal_actors = max(0, int(max_idle_terminal_actors))
        self.idle_terminal_ttl_sec = max(0.0, float(idle_terminal_ttl_sec))

        self._actors: dict[str, MatchActor] = {}
        self._actor_locks: dict[str, asyncio.Lock] = {}
        self._actor_lock_refs: dict[str, int] = {}
        self._actor_last_access: dict[str, float] = {}
        self._shutting_down: bool = False

    def _get_actor_lock(self, match_id: str) -> asyncio.Lock:
        lock = self._actor_locks.get(match_id)
        if lock is None:
            lock = asyncio.Lock()
            self._actor_locks[match_id] = lock
        return lock

    @asynccontextmanager
    async def _hold_match_lock(self, match_id: str) -> AsyncIterator[None]:
        lock = self._get_actor_lock(match_id)
        self._actor_lock_refs[match_id] = self._actor_lock_refs.get(match_id, 0) + 1
        try:
            async with lock:
                yield
        finally:
            rem = self._actor_lock_refs.get(match_id, 1) - 1
            if rem <= 0:
                self._actor_lock_refs.pop(match_id, None)
                if match_id not in self._actors:
                    self._actor_locks.pop(match_id, None)
            else:
                self._actor_lock_refs[match_id] = rem

    def _touch_actor(self, match_id: str) -> None:
        self._actor_last_access[match_id] = time.monotonic()

    async def startup_recover(self) -> list[str]:
        """Scan SQLite for running/paused matches and restore them safely frozen as PAUSED."""
        self._shutting_down = False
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
            async with self._hold_match_lock(match.match_id):
                if match.match_id in self._actors:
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
                self._touch_actor(match.match_id)
                recovered_ids.append(match.match_id)
        if recovered_ids:
            logger.info("Recovered %d match(es) into safe PAUSED state: %s", len(recovered_ids), recovered_ids)
        return recovered_ids

    async def shutdown(self) -> None:
        self._shutting_down = True
        for match_id in list(self._actors.keys()):
            async with self._hold_match_lock(match_id):
                actor = self._actors.pop(match_id, None)
                self._actor_last_access.pop(match_id, None)
                if actor is not None:
                    await actor.shutdown()
        self._actors.clear()
        self._actor_last_access.clear()

    async def evict_actor(self, match_id: str) -> bool:
        """Safely evict a terminal (`FINISHED`/`ABORTED`) actor with zero WS clients."""
        async with self._hold_match_lock(match_id):
            actor = self._actors.get(match_id)
            if actor is None:
                return False
            if actor.match.status not in (MatchStatus.FINISHED, MatchStatus.ABORTED):
                return False
            if actor._lock.locked():
                return False
            if self.ws_hub.connection_count(match_id) > 0:
                return False
            await actor.shutdown()
            self._actors.pop(match_id, None)
            self._actor_last_access.pop(match_id, None)
            return True

    async def evict_idle_actors(
        self,
        *,
        max_retained: int | None = None,
        max_idle_sec: float | None = None,
        exclude_match_id: str | None = None,
    ) -> list[str]:
        """Evict excess or expired idle terminal (`FINISHED`/`ABORTED`) actors from memory."""
        keep_limit = (
            self.max_idle_terminal_actors
            if max_retained is None
            else max(0, int(max_retained))
        )
        ttl_sec = (
            self.idle_terminal_ttl_sec
            if max_idle_sec is None
            else max(0.0, float(max_idle_sec))
        )
        now_mono = time.monotonic()

        candidates: list[tuple[float, str]] = []
        for mid, actor in list(self._actors.items()):
            if mid == exclude_match_id:
                continue
            if actor.match.status not in (MatchStatus.FINISHED, MatchStatus.ABORTED):
                continue
            if actor._lock.locked():
                continue
            if self.ws_hub.connection_count(mid) > 0:
                continue
            last_ts = self._actor_last_access.get(mid, 0.0)
            candidates.append((last_ts, mid))

        if not candidates:
            return []

        candidates.sort(key=lambda item: item[0])
        excess_count = max(0, len(candidates) - keep_limit)

        to_evict: list[str] = []
        for idx, (last_ts, mid) in enumerate(candidates):
            idle_age = now_mono - last_ts
            if idx < excess_count or idle_age >= ttl_sec:
                to_evict.append(mid)

        evicted: list[str] = []
        for mid in to_evict:
            if await self.evict_actor(mid):
                evicted.append(mid)
        return evicted

    async def unload_actor(self, match_id: str) -> bool:
        """Force-unload an actor from memory under per-match lock and unregister its adapters."""
        async with self._hold_match_lock(match_id):
            actor = self._actors.pop(match_id, None)
            self._actor_last_access.pop(match_id, None)
            if actor is not None:
                await actor.shutdown()
                return True
            await self.seat_manager.unregister_match(match_id)
            return False

    async def delete_match(self, match_id: str) -> bool:
        """Delete a match from memory, SQLite (cascading), and event log under per-match lock."""
        async with self._hold_match_lock(match_id):
            actor = self._actors.pop(match_id, None)
            self._actor_last_access.pop(match_id, None)
            if actor is not None:
                await actor.shutdown()
            else:
                await self.seat_manager.unregister_match(match_id)
            async with self.store._write_tx() as conn:
                cur = await conn.execute("DELETE FROM matches WHERE match_id = ?", (match_id,))
                deleted = cur.rowcount > 0
            mdir = self.event_log.match_dir(match_id)
            if mdir.exists():
                shutil.rmtree(mdir, ignore_errors=True)
            return deleted or actor is not None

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
            external_turn_timeout_sec=self.settings.default_external_turn_timeout_sec,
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

        if self._shutting_down:
            raise RuntimeError("MatchManager is shutting down.")

        async with self._hold_match_lock(match_id):
            if self._shutting_down:
                raise RuntimeError("MatchManager is shutting down.")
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
            self._touch_actor(match_id)

        if auto_start:
            await actor.start_match()

        await self.evict_idle_actors(exclude_match_id=match_id)
        return actor, plain_tokens

    async def get_actor(self, match_id: str) -> MatchActor:
        if self._shutting_down:
            raise MatchNotFoundError(match_id)

        actor = self._actors.get(match_id)
        if actor is not None:
            self._touch_actor(match_id)
            return actor

        async with self._hold_match_lock(match_id):
            if self._shutting_down:
                raise MatchNotFoundError(match_id)

            actor = self._actors.get(match_id)
            if actor is not None:
                self._touch_actor(match_id)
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
            if self._shutting_down:
                await actor.shutdown()
                raise MatchNotFoundError(match_id)

            self._actors[match_id] = actor
            self._touch_actor(match_id)

        await self.evict_idle_actors(exclude_match_id=match_id)
        return actor

    async def list_matches(
        self,
        *,
        status: MatchStatus | None = None,
        game_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        await self.evict_idle_actors()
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

        if self._shutting_down:
            raise RuntimeError("MatchManager is shutting down.")

        async with self._hold_match_lock(fork_id):
            if self._shutting_down:
                raise RuntimeError("MatchManager is shutting down.")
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
            self._touch_actor(fork_id)

        await self.evict_idle_actors(exclude_match_id=fork_id)
        return actor, plain_tokens
