"""Per-match serialized state machine actor (`MatchActor`).

Guarantees:
- Single per-match `asyncio.Lock` serializes all state mutations (zero phase race conditions).
- Supports all 3 orthogonal TurnModes: SIMULTANEOUS, SEQUENTIAL, SYSTEM_AUTO.
- Same-seat fast-path for consecutive SEQUENTIAL turns (e.g. multi-AP tactical grid).
- Three-tier monotonic timeout hierarchy (poll 45s < API 240s <= logic 300s / 0 unlimited).
- SYSTEM_AUTO spin circuit breaker (`max_consecutive_system_steps = 16`).
- Strict explicit client ACK (`ack_seq`/`since_seq` + `role_card_acked`).
- Idempotency & anti-tamper via SQLite `turn_receipts` + `action_hash`.
- Queued GodCard second validation of `allowed_phases` at both enqueue and dequeue.
- Plugin-driven permanent exit via `plugin.get_exited_seats(state)`.
- Hard God-only interception of `inner_thought`, `mental_model`, and `pending_actions`.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import logging
import random
import secrets
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from server.api.ws_hub import WsHub
from server.config import Settings
from server.core.adapter_api import AdapterCallbacks, PromptGeneratorProtocol, SeatManagerProtocol
from server.core.errors import (
    AlreadySubmittedError,
    ErrorCode,
    ForbiddenSeatError,
    GodInterventionRejectedError,
    IllegalGameMoveError,
    InvalidActionSchemaError,
    MatchNotRunningError,
    MatchPausedError,
    NotYourTurnError,
    SeatNotFoundError,
    StaleTurnTokenError,
)
from server.core.models import (
    ActionEnvelope,
    ActionInput,
    ActionSubmission,
    AdapterType,
    DomainEvent,
    DomainEventDraft,
    GameOutcome,
    GodCardSpec,
    GodCardTiming,
    GodInterventionRequest,
    Match,
    MatchStatus,
    PendingVisibility,
    PhaseState,
    PollStatus,
    QueuedGodIntervention,
    Seat,
    SeatPresenceSnapshot,
    SeatPresenceState,
    SeatPollResponse,
    SeatUsageDelta,
    ThinkingProgressEvent,
    TimeoutBehavior,
    TurnMode,
    TurnPacket,
    ViewProjection,
    VisibilityScope,
    WaitingSeatInfo,
    canonical_action_hash,
    generate_seat_token,
    generate_turn_token,
    hash_token,
    utc_now,
)
from server.core.plugin_api import GamePlugin, StepContext, StepResult
from server.core.visibility import VisibilityFilter
from server.storage.event_log import EventLogStore
from server.storage.sqlite_store import (
    SnapshotRecord,
    SqliteStore,
    deserialize_rng_state,
    serialize_rng_state,
)

logger = logging.getLogger(__name__)

PostLockFn = Callable[[], Awaitable[None]]

_HIDDEN_PHASE_ID = "hidden_phase"
_HIDDEN_PHASE_LABEL = "暗夜/隐蔽阶段（请等待）"
_HIDDEN_MASKED_PRESENCE_STATES: frozenset[SeatPresenceState] = frozenset(
    {
        SeatPresenceState.WAITING_ACTION,
        SeatPresenceState.THINKING,
        SeatPresenceState.SUBMITTED,
    }
)


def _now_ms() -> int:
    return int(time.time() * 1000)


class MatchActor:
    """Authoritative runtime coordinator for a single TableZero match."""

    MAX_IN_MEMORY_THOUGHTS: int = 400
    MAX_FULL_REASONING_THOUGHTS: int = 20
    OLDER_REASONING_PREVIEW_CHARS: int = 200

    def __init__(
        self,
        *,
        match: Match,
        plugin: GamePlugin,
        store: SqliteStore,
        event_log: EventLogStore,
        seat_manager: SeatManagerProtocol,
        ws_hub: WsHub,
        settings: Settings,
        prompt_generator: PromptGeneratorProtocol,
        seat_tokens: dict[str, str] | None = None,
    ) -> None:
        self.match = match
        self.plugin = plugin
        self.store = store
        self.event_log = event_log
        self.seat_manager = seat_manager
        self.ws_hub = ws_hub
        self.settings = settings
        self.prompt_generator = prompt_generator

        self._lock = asyncio.Lock()
        self.game_state: dict[str, Any] = {}
        self.rng = random.Random(match.seed)
        self.pending_actions: dict[str, ActionInput] = {}
        self.seat_tokens: dict[str, str] = dict(seat_tokens or {})
        self.mental_models: dict[str, dict[str, Any]] = {}
        self.inner_thoughts: list[dict[str, Any]] = []
        self.exited_seats: set[str] = set()

        self._retired_turn_tokens: set[str] = set()
        self._consecutive_system_steps: int = 0
        self._consecutive_invalid_counts: dict[str, int] = {}
        self._turn_timer_task: asyncio.Task[None] | None = None
        self._remaining_timeout_sec: float | None = None
        self._window_opened_monotonic: float = time.monotonic()
        self._rules_prompt_cache: str | None = None
        self._private_brief_cache: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Adapter Registration & Callbacks
    # ------------------------------------------------------------------

    def build_adapter_callbacks(self) -> AdapterCallbacks:
        async def _submit_action(
            seat_id: str,
            submission: ActionSubmission,
            client_meta: dict[str, Any],
        ) -> dict[str, Any]:
            return await self.submit_action(
                seat_id=seat_id,
                submission=submission,
                client_meta=client_meta,
            )

        async def _on_presence_changed(snapshot: SeatPresenceSnapshot) -> None:
            seat = self.match.get_seat(snapshot.seat_id)
            if seat is not None:
                seat.presence_state = snapshot.state
                seat.last_seen_at = utc_now()
            hide_active = self._is_hidden_phase_locked()
            await self.ws_hub.broadcast_seat_presence(
                self.match.match_id,
                snapshot,
                hide_active_from_seats=hide_active,
            )

        async def _on_thinking_progress(progress: ThinkingProgressEvent) -> None:
            await self.ws_hub.broadcast_thinking_progress(self.match.match_id, progress)

        async def _on_usage_recorded(delta: SeatUsageDelta) -> None:
            await self.record_seat_usage(delta)

        async def _on_adapter_error(seat_id: str, error_code: str, message: str) -> None:
            await self.handle_adapter_error(seat_id, error_code, message)

        def _get_rules_prompt() -> str:
            return self.get_rules_prompt()

        def _get_private_brief(seat_id: str) -> str | None:
            if not self.game_state:
                return None
            return self.get_private_brief(seat_id)

        def _get_default_action(seat_id: str) -> ActionInput | None:
            if not self.game_state:
                return None
            try:
                return self.plugin.default_action(self.game_state, seat_id)
            except Exception:
                return None

        async def _on_human_turn_opened(seat_id: str, packet: TurnPacket) -> None:
            # Broadcasted centrally via broadcast_turn_opened; keep hook available.
            return None

        return AdapterCallbacks(
            submit_action=_submit_action,
            on_presence_changed=_on_presence_changed,
            on_thinking_progress=_on_thinking_progress,
            on_usage_recorded=_on_usage_recorded,
            on_adapter_error=_on_adapter_error,
            get_rules_prompt=_get_rules_prompt,
            get_private_brief=_get_private_brief,
            get_default_action=_get_default_action,
            on_human_turn_opened=_on_human_turn_opened,
        )

    async def register_all_adapters(self) -> None:
        callbacks = self.build_adapter_callbacks()
        for seat in self.match.seats:
            token = self.seat_tokens.get(seat.seat_id, "")
            adapter = await self.seat_manager.register_seat(
                self.match.match_id,
                seat,
                token,
                callbacks,
            )
            presence = adapter.get_presence()
            if seat.presence_state == SeatPresenceState.UNCLAIMED:
                seat.presence_state = presence.state

    async def shutdown(self) -> None:
        self._cancel_timer()
        await self.seat_manager.unregister_match(self.match.match_id)

    # ------------------------------------------------------------------
    # Prompt & Brief Helpers
    # ------------------------------------------------------------------

    def _seat_briefs(self) -> list[dict[str, Any]]:
        return [
            {
                "seat_id": s.seat_id,
                "display_name": s.display_name,
                "avatar_color": s.avatar_color,
                "adapter_type": s.adapter_type.value,
                "model_label": s.model_label,
            }
            for s in self.match.seats
        ]

    def get_rules_prompt(self) -> str:
        if self._rules_prompt_cache is None:
            fn = self.plugin.render_rules_prompt
            sig = inspect.signature(fn)
            if len(sig.parameters) >= 2:
                self._rules_prompt_cache = fn(self.match.config, self._seat_briefs())
            else:
                self._rules_prompt_cache = fn(self.match.config)
        return self._rules_prompt_cache

    def get_private_brief(self, seat_id: str) -> str | None:
        if not self.game_state:
            return None
        cached = self._private_brief_cache.get(seat_id)
        if cached is None:
            cached = self.plugin.render_private_brief(self.game_state, seat_id)
            self._private_brief_cache[seat_id] = cached
        return cached

    def get_join_prompts_for_seat(self, seat_id: str, *, base_url: str | None = None) -> dict[str, Any]:
        seat = self._require_seat(seat_id)
        token = self.seat_tokens.get(seat_id)
        if not token:
            return {
                "seat_id": seat_id,
                "token_available": False,
                "needs_rotate": True,
                "prompts": {},
            }
        url = (base_url or self.settings.base_url).rstrip("/")
        prompts = self.prompt_generator.generate_join_prompts(
            base_url=url,
            match_id=self.match.match_id,
            seat_id=seat_id,
            seat_token=token,
            seat_label=seat.display_name,
            game_title=self.plugin.manifest.name,
            cli_abs_path=str(self.settings.cli_script_path),
            mcp_abs_path=str(self.settings.mcp_script_path),
        )
        return {
            "seat_id": seat_id,
            "token_available": True,
            "needs_rotate": False,
            "seat_token": token,
            "prompts": prompts,
        }

    # ------------------------------------------------------------------
    # Authentication Helpers
    # ------------------------------------------------------------------

    def verify_seat_token(self, seat_id: str, raw_token: str) -> Seat:
        seat = self._require_seat(seat_id)
        if not raw_token:
            raise ForbiddenSeatError("Missing seat_token.")
        digest = hash_token(raw_token)
        if digest != seat.seat_token_hash:
            # Check if token belongs to another seat -> 403 ERR_FORBIDDEN_SEAT
            for other in self.match.seats:
                if other.seat_token_hash == digest:
                    raise ForbiddenSeatError(
                        f"Token belongs to '{other.seat_id}', not '{seat_id}'."
                    )
            from server.core.errors import UnauthorizedError

            raise UnauthorizedError("Invalid seat_token.")
        return seat

    def resolve_seat_by_token(self, raw_token: str) -> Seat | None:
        digest = hash_token(raw_token)
        for seat in self.match.seats:
            if seat.seat_token_hash == digest:
                return seat
        return None

    # ------------------------------------------------------------------
    # Lifecycle: Start & Crash Recovery
    # ------------------------------------------------------------------

    async def start_match(self) -> Match:
        post_lock: list[PostLockFn] = []
        try:
            async with self._lock:
                if self.match.status != MatchStatus.LOBBY:
                    raise MatchNotRunningError(
                        self.match.status.value,
                        f"Cannot start match in status '{self.match.status.value}'.",
                    )
                self.match.status = MatchStatus.RUNNING
                self.match.started_at = utc_now()
                self._consecutive_system_steps = 0
                self._private_brief_cache.clear()

                if not self.event_log.log_path(self.match.match_id).is_file():
                    self.event_log.init_match_log(self.match)

                start_ev = self._make_event(
                    event_type="core.match_started",
                    visibility=VisibilityScope(scope="public"),
                    payload={"game_id": self.match.game_id, "seat_count": len(self.match.seats)},
                    summary_text=f"对局《{self.match.title}》正式开始。",
                )
                self._append_and_queue_events([start_ev], post_lock)

                ctx = self._make_ctx(round_no=0, turn_seq=0)
                init_res = self.plugin.init_state(self._seat_briefs(), copy.deepcopy(self.match.config), ctx)
                self.game_state = init_res.state
                init_round = init_res.next_phase.round_no if init_res.next_phase else 1
                init_phase_id = init_res.next_phase.phase_id if init_res.next_phase else "setup"
                init_phase_label = init_res.next_phase.phase_label if init_res.next_phase else "Setup"

                init_policy = self.plugin.get_turn_policy(self.game_state)
                init_is_hidden = init_policy.pending_visibility == PendingVisibility.HIDDEN
                init_events = [
                    self._make_event(
                        event_type=d.event_type,
                        visibility=d.visibility,
                        actor_seat_id=d.actor_seat_id,
                        payload=d.payload,
                        summary_text=d.summary_text,
                        round_no=init_round,
                        phase_id=init_phase_id,
                        hidden_phase=init_is_hidden,
                    )
                    for d in init_res.events
                ]
                self._append_and_queue_events(init_events, post_lock)

                if init_res.outcome is not None:
                    await self._finish_match_locked(init_res.outcome, post_lock)
                else:
                    await self._advance_and_open_window_locked(
                        round_no=init_round,
                        phase_id=init_phase_id,
                        phase_label=init_phase_label,
                        post_lock=post_lock,
                    )

                # Record role_brief_seq so private_role_card stays active until explicitly ACKed
                brief_seq = max(1, self.match.event_seq)
                for seat in self.match.seats:
                    if seat.role_brief_seq == 0:
                        seat.role_brief_seq = brief_seq

                await self.store.save_match(self.match)
                self._queue_match_state_changed(post_lock, reason="match_started")
        finally:
            if post_lock:
                await self._flush_post_lock(post_lock)
        return self.match

    async def restore_from_storage(self) -> bool:
        """Recover persisted match state after process restart; safely freeze RUNNING -> PAUSED."""
        async with self._lock:
            repaired, last_log_seq = self.event_log.repair_tail(self.match.match_id)
            if repaired:
                logger.warning("Repaired torn JSONL tail for match %s (last_seq=%d)", self.match.match_id, last_log_seq)

            snap = await self.store.get_latest_snapshot(self.match.match_id)
            all_events = self.event_log.read_events(self.match.match_id, since_seq=0)
            self._rebuild_god_memory_from_events(all_events)

            if snap is not None:
                self._apply_snapshot_to_memory(snap)
                if last_log_seq > self.match.event_seq:
                    self.match.event_seq = last_log_seq
                self.exited_seats = set(self.plugin.get_exited_seats(self.game_state))
                for seat in self.match.seats:
                    if seat.role_brief_seq == 0 and self.match.event_seq > 0:
                        seat.role_brief_seq = 1
                    if seat.seat_id in self.exited_seats:
                        seat.presence_state = SeatPresenceState.ELIMINATED
                    elif self.match.status in (MatchStatus.FINISHED, MatchStatus.ABORTED):
                        if (
                            seat.stats.actions_submitted > 0
                            or seat.last_acked_event_seq > 0
                            or seat.adapter_type in (AdapterType.RULE_BOT, AdapterType.API_HOSTED)
                        ):
                            seat.presence_state = SeatPresenceState.READY

            # Crash safety freeze: never auto-run timers on restart
            if self.match.status in (MatchStatus.RUNNING, MatchStatus.PAUSED):
                was_running = self.match.status == MatchStatus.RUNNING
                self.match.status = MatchStatus.PAUSED
                if self.match.current_phase is not None:
                    self.match.current_phase.deadline_at = None
                for seat in self.match.seats:
                    if seat.seat_id not in self.exited_seats:
                        seat.presence_state = SeatPresenceState.PAUSED
                if was_running:
                    ev = self._make_event(
                        event_type="core.match_paused",
                        visibility=VisibilityScope(scope="public"),
                        payload={"reason": "crash_recovery_freeze"},
                        summary_text="服务重启恢复：对局已自动安全暂停，等待上帝点击继续。",
                    )
                    self.event_log.append_event(self.match.match_id, ev)
                await self.store.save_match(self.match)
                return True
            return False

    def _apply_snapshot_to_memory(self, snap: SnapshotRecord) -> None:
        self.game_state = copy.deepcopy(snap.game_state)
        self.rng.setstate(deserialize_rng_state(snap.rng_state_json))
        self.match.current_phase = snap.phase_state.model_copy(deep=True)
        if snap.active_turn_tokens:
            self.match.current_phase.active_turn_tokens = dict(snap.active_turn_tokens)
        if self.match.status not in (MatchStatus.FINISHED, MatchStatus.ABORTED) or self.match.turn_seq == 0:
            self.match.turn_seq = snap.turn_seq
        self.match.event_seq = max(self.match.event_seq, snap.event_seq)
        self.pending_actions = copy.deepcopy(snap.pending_actions)
        self.match.queued_interventions = list(snap.queued_god)

    def _rebuild_god_memory_from_events(self, events: list[DomainEvent]) -> None:
        self.mental_models.clear()
        self.inner_thoughts.clear()
        for ev in events:
            if ev.event_type == "core.mental_model_updated":
                sid = ev.payload.get("seat_id") or ev.actor_seat_id
                mm = ev.payload.get("mental_model")
                if isinstance(sid, str) and isinstance(mm, dict):
                    self.mental_models[sid] = mm
            elif ev.event_type == "core.thought_recorded":
                txt = str(ev.payload.get("inner_thought", ""))
                r_txt = ev.payload.get("reasoning_text")
                self.inner_thoughts.append(
                    {
                        "id": f"th_{ev.event_seq}",
                        "event_seq": ev.event_seq,
                        "round_no": ev.round_no,
                        "phase_id": ev.phase_id,
                        "turn_seq": ev.turn_seq,
                        "seat_id": ev.actor_seat_id or ev.payload.get("seat_id"),
                        "thought": txt,
                        "inner_thought": txt,
                        "reasoning_text": str(r_txt) if r_txt else None,
                        "timestamp": ev.timestamp.isoformat(),
                    }
                )
        self._compact_inner_thoughts_locked()

    def _compact_inner_thoughts_locked(self) -> None:
        """Bound in-memory `inner_thoughts` count and compact older `reasoning_text`."""
        if len(self.inner_thoughts) > self.MAX_IN_MEMORY_THOUGHTS:
            self.inner_thoughts = self.inner_thoughts[-self.MAX_IN_MEMORY_THOUGHTS :]

        cutoff = len(self.inner_thoughts) - self.MAX_FULL_REASONING_THOUGHTS
        if cutoff <= 0:
            return

        preview_limit = self.OLDER_REASONING_PREVIEW_CHARS
        for idx in range(cutoff):
            entry = self.inner_thoughts[idx]
            r_txt = entry.get("reasoning_text")
            if isinstance(r_txt, str) and len(r_txt) > preview_limit + 1:
                self.inner_thoughts[idx] = {
                    **entry,
                    "reasoning_text": f"{r_txt[:preview_limit]}…",
                }

    # ------------------------------------------------------------------
    # Seat Join, Explicit ACK, Wait, & Status
    # ------------------------------------------------------------------

    async def seat_join(
        self,
        seat_id: str,
        *,
        client_label: str | None = None,
        wait: bool = True,
        timeout_sec: int = 45,
    ) -> SeatPollResponse:
        async with self._lock:
            seat = self._require_seat(seat_id)
            if client_label and not seat.model_label:
                seat.model_label = client_label
            seat.last_seen_at = utc_now()
            snapshot = await self.seat_manager.mark_seat_joined(
                self.match.match_id,
                seat_id,
                client_label=client_label,
            )
            if seat.presence_state in (SeatPresenceState.UNCLAIMED, SeatPresenceState.DISCONNECTED):
                seat.presence_state = snapshot.state
            await self.store.save_seat(self.match.match_id, seat)
            rules_static = self.get_rules_prompt()
            hide_active = self._is_hidden_phase_locked()

        await self.ws_hub.broadcast_seat_presence(
            self.match.match_id,
            snapshot,
            hide_active_from_seats=hide_active,
        )

        if wait:
            resp = await self.wait_for_turn(
                seat_id=seat_id,
                since_seq=None,
                timeout_sec=timeout_sec,
                resync=False,
                include_rules_static=rules_static,
            )
            return resp

        async with self._lock:
            return self._build_poll_response_locked(
                seat_id=seat_id,
                since_seq=None,
                resync=False,
                include_rules_static=rules_static,
            )

    async def wait_for_turn(
        self,
        seat_id: str,
        *,
        since_seq: int | None = None,
        timeout_sec: int = 45,
        resync: bool = False,
        include_rules_static: str | None = None,
        accepted: bool | None = None,
        idempotent_replay: bool | None = None,
    ) -> SeatPollResponse:
        clamped_timeout = max(1, min(int(timeout_sec), self.settings.max_poll_timeout_sec))

        # Step 1: Process explicit since_seq ACK (only if client explicitly supplied since_seq!)
        async with self._lock:
            seat = self._require_seat(seat_id)
            seat.last_seen_at = utc_now()
            if since_seq is not None and not resync:
                await self._advance_seat_ack_locked(seat, since_seq)
            if resync and include_rules_static is None:
                include_rules_static = self.get_rules_prompt()

            # Check immediate readiness (YOUR_TURN, ELIMINATED_EXIT, MATCH_ENDED, PAUSED)
            immediate = self._check_immediate_poll_state_locked(
                seat_id=seat_id,
                since_seq=since_seq,
                resync=resync,
                include_rules_static=include_rules_static,
                accepted=accepted,
                idempotent_replay=idempotent_replay,
            )
            if immediate is not None:
                if immediate.status == PollStatus.YOUR_TURN:
                    self.seat_manager.mark_seat_thinking(self.match.match_id, seat_id)
                    seat.presence_state = SeatPresenceState.THINKING
                return immediate

        # Step 2: Block on TurnMailbox until woken or soft timeout (45s)
        deadline = time.monotonic() + clamped_timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            signal = await self.seat_manager.wait_for_signal(
                self.match.match_id,
                seat_id,
                timeout_sec=remaining,
            )
            async with self._lock:
                seat = self._require_seat(seat_id)
                seat.last_seen_at = utc_now()
                immediate = self._check_immediate_poll_state_locked(
                    seat_id=seat_id,
                    since_seq=since_seq,
                    resync=resync,
                    include_rules_static=include_rules_static,
                    accepted=accepted,
                    idempotent_replay=idempotent_replay,
                )
                if immediate is not None:
                    if immediate.status == PollStatus.YOUR_TURN:
                        self.seat_manager.mark_seat_thinking(self.match.match_id, seat_id)
                        seat.presence_state = SeatPresenceState.THINKING
                    return immediate
            if signal == "timeout":
                break

        # Step 3: Soft timeout reached -> HTTP 200 WAITING (never error!)
        async with self._lock:
            seat = self._require_seat(seat_id)
            seat.stats.wait_polls += 1
            seat.last_seen_at = utc_now()
            await self.store.save_seat(self.match.match_id, seat)
            return self._build_poll_response_locked(
                seat_id=seat_id,
                since_seq=since_seq,
                resync=resync,
                include_rules_static=include_rules_static,
                accepted=accepted,
                idempotent_replay=idempotent_replay,
            )

    async def get_seat_status(self, seat_id: str, *, since_seq: int | None = None) -> SeatPollResponse:
        async with self._lock:
            self._require_seat(seat_id)
            return self._build_poll_response_locked(
                seat_id=seat_id,
                since_seq=since_seq,
                resync=False,
            )

    def _check_immediate_poll_state_locked(
        self,
        *,
        seat_id: str,
        since_seq: int | None,
        resync: bool,
        include_rules_static: str | None,
        accepted: bool | None,
        idempotent_replay: bool | None,
    ) -> SeatPollResponse | None:
        if self.match.status in (MatchStatus.FINISHED, MatchStatus.ABORTED):
            return self._build_poll_response_locked(
                seat_id=seat_id,
                since_seq=since_seq,
                resync=resync,
                include_rules_static=include_rules_static,
                accepted=accepted,
                idempotent_replay=idempotent_replay,
            )
        if seat_id in self.exited_seats:
            return self._build_poll_response_locked(
                seat_id=seat_id,
                since_seq=since_seq,
                resync=resync,
                include_rules_static=include_rules_static,
                accepted=accepted,
                idempotent_replay=idempotent_replay,
            )
        if self.match.status == MatchStatus.PAUSED:
            return self._build_poll_response_locked(
                seat_id=seat_id,
                since_seq=since_seq,
                resync=resync,
                include_rules_static=include_rules_static,
                accepted=accepted,
                idempotent_replay=idempotent_replay,
            )
        if self._is_seat_turn_locked(seat_id):
            return self._build_poll_response_locked(
                seat_id=seat_id,
                since_seq=since_seq,
                resync=resync,
                include_rules_static=include_rules_static,
                accepted=accepted,
                idempotent_replay=idempotent_replay,
            )
        if resync:
            return self._build_poll_response_locked(
                seat_id=seat_id,
                since_seq=0,
                resync=True,
                include_rules_static=include_rules_static,
                accepted=accepted,
                idempotent_replay=idempotent_replay,
            )
        return None

    async def _advance_seat_ack_locked(self, seat: Seat, ack_seq: int) -> None:
        clamped = min(max(0, int(ack_seq)), self.match.event_seq)
        changed = False
        if clamped > seat.last_acked_event_seq:
            seat.last_acked_event_seq = clamped
            changed = True
        if seat.role_brief_seq > 0 and clamped >= seat.role_brief_seq and not seat.role_card_acked:
            seat.role_card_acked = True
            changed = True
        if changed:
            await self.store.save_seat(self.match.match_id, seat)

    # ------------------------------------------------------------------
    # Action Submission (Idempotency, Anti-Tamper, Validation, Fast-Path)
    # ------------------------------------------------------------------

    async def submit_action(
        self,
        seat_id: str,
        submission: ActionSubmission,
        *,
        client_meta: dict[str, Any] | None = None,
        is_god_override: bool = False,
        allow_while_paused: bool = False,
    ) -> dict[str, Any]:
        post_lock: list[PostLockFn] = []
        result: dict[str, Any] = {}

        try:
            async with self._lock:
                seat = self._require_seat(seat_id)

                if self.match.status == MatchStatus.PAUSED and not allow_while_paused:
                    raise MatchPausedError()
                if self.match.status not in (MatchStatus.RUNNING, MatchStatus.PAUSED):
                    raise MatchNotRunningError(self.match.status.value)

                # Explicit client ACK
                if submission.ack_seq is not None:
                    await self._advance_seat_ack_locked(seat, submission.ack_seq)

                action_hash = canonical_action_hash(submission.action_type, submission.payload)

                # Check persistent turn_receipts FIRST (handles retries even across restarts / phase advances!)
                receipt = await self.store.get_turn_receipt(self.match.match_id, submission.turn_token)
                if receipt is not None:
                    if receipt.seat_id != seat_id:
                        raise ForbiddenSeatError(
                            f"turn_token belongs to '{receipt.seat_id}', not '{seat_id}'."
                        )
                    if receipt.action_hash == action_hash:
                        return {
                            "accepted": True,
                            "idempotent_replay": True,
                            "turn_seq": receipt.turn_seq,
                            "window_id": receipt.window_id,
                            "cursor_seq": self.match.event_seq,
                            "same_seat_next_turn": False,
                            "next_turn_packet": None,
                        }
                    raise AlreadySubmittedError(
                        extra={"accepted_action": receipt.response},
                    )

                phase = self.match.current_phase
                if phase is None:
                    raise MatchNotRunningError(self.match.status.value, "No active phase window.")

                active_token = phase.active_turn_tokens.get(seat_id)
                if seat_id not in phase.policy.expected_seats:
                    if self._looks_like_stale_token(submission.turn_token):
                        pkt = self._build_turn_packet_locked(seat_id, since_seq=submission.ack_seq)
                        raise StaleTurnTokenError(turn_packet=pkt.model_dump(mode="json"))
                    raise NotYourTurnError(seat_id)

                if not is_god_override and submission.turn_token != active_token:
                    pkt = self._build_turn_packet_locked(seat_id, since_seq=submission.ack_seq)
                    raise StaleTurnTokenError(turn_packet=pkt.model_dump(mode="json"))

                effective_token = active_token or submission.turn_token
                action_input = ActionInput(action_type=submission.action_type, payload=submission.payload)

                # Validate action against plugin
                val = self.plugin.validate_action(self.game_state, seat_id, action_input)
                if not val.ok:
                    seat.stats.invalid_retries += 1
                    self._consecutive_invalid_counts[seat_id] = (
                        self._consecutive_invalid_counts.get(seat_id, 0) + 1
                    )
                    await self.store.save_seat(self.match.match_id, seat)

                    limit = (
                        self.match.limits.max_consecutive_invalid_actions_api
                        if seat.adapter_type == AdapterType.API_HOSTED
                        else self.match.limits.max_consecutive_invalid_actions_cli
                    )
                    if self._consecutive_invalid_counts[seat_id] >= limit and self.match.status == MatchStatus.RUNNING:
                        await self._pause_locked(
                            f"Seat '{seat_id}' reached {limit} consecutive invalid actions.",
                            post_lock,
                        )

                    legal_specs = [
                        spec.model_dump(mode="json")
                        for spec in self.plugin.get_legal_actions(self.game_state, seat_id)
                    ]
                    err_code = val.error_code or ErrorCode.ERR_ILLEGAL_GAME_MOVE.value
                    if err_code == ErrorCode.ERR_INVALID_ACTION_SCHEMA.value:
                        raise InvalidActionSchemaError(
                            val.reason or "Invalid action schema.",
                            hint=val.hint,
                            legal_actions=legal_specs,
                        )
                    raise IllegalGameMoveError(
                        val.reason or "Illegal game move.",
                        hint=val.hint,
                        legal_actions=legal_specs,
                    )

                # Valid action accepted!
                self._consecutive_invalid_counts[seat_id] = 0
                now = utc_now()
                elapsed_ms = max(0, int((time.monotonic() - self._window_opened_monotonic) * 1000))
                meta = dict(client_meta or {})
                meta.setdefault("adapter_type", seat.adapter_type.value)
                meta.setdefault("think_ms", elapsed_ms)
                meta["submitted_at"] = now.isoformat()
                if is_god_override:
                    meta["is_god_override"] = True

                seat.stats.actions_submitted += 1
                seat.stats.total_think_ms += int(meta.get("think_ms", 0))
                seat.last_seen_at = now

                inner_thought_text = (submission.inner_thought or "").strip()
                envelope = ActionEnvelope(
                    match_id=self.match.match_id,
                    seat_id=seat_id,
                    turn_seq=self.match.turn_seq,
                    window_id=phase.window_id,
                    turn_token=effective_token,
                    action_hash=action_hash,
                    ack_seq=submission.ack_seq,
                    action_type=submission.action_type,
                    payload=submission.payload,
                    inner_thought=inner_thought_text,
                    mental_model=submission.mental_model,
                    client_meta=meta,
                )

                # Hard God-only interception (Red Line #3: never enters plugin state!)
                god_events: list[DomainEvent] = []
                thought_event_seq = self.match.event_seq
                raw_reasoning = meta.get("reasoning_text") if isinstance(meta, dict) else None
                reasoning_text = str(raw_reasoning).strip()[:12000] if raw_reasoning else None
                effective_thought = inner_thought_text or ("（完成推理并提交动作）" if reasoning_text else "")
                if effective_thought:
                    th_payload: dict[str, Any] = {"seat_id": seat_id, "inner_thought": effective_thought}
                    if reasoning_text:
                        th_payload["reasoning_text"] = reasoning_text
                    thought_ev = self._make_event(
                        event_type="core.thought_recorded",
                        visibility=VisibilityScope(scope="god_only"),
                        actor_seat_id=seat_id,
                        payload=th_payload,
                        summary_text=f"[{seat.display_name} 内心 OS] {effective_thought[:120]}",
                    )
                    thought_event_seq = thought_ev.event_seq
                    god_events.append(thought_ev)
                    self.inner_thoughts.append(
                        {
                            "id": f"th_{thought_ev.event_seq}",
                            "event_seq": thought_ev.event_seq,
                            "round_no": thought_ev.round_no,
                            "phase_id": thought_ev.phase_id,
                            "turn_seq": thought_ev.turn_seq,
                            "seat_id": seat_id,
                            "thought": effective_thought,
                            "inner_thought": effective_thought,
                            "reasoning_text": reasoning_text,
                            "mental_model": copy.deepcopy(submission.mental_model),
                            "timestamp": thought_ev.timestamp.isoformat(),
                        }
                    )
                    self._compact_inner_thoughts_locked()

                if submission.mental_model is not None:
                    self.mental_models[seat_id] = copy.deepcopy(submission.mental_model)
                    mm_ev = self._make_event(
                        event_type="core.mental_model_updated",
                        visibility=VisibilityScope(scope="god_only"),
                        actor_seat_id=seat_id,
                        payload={"seat_id": seat_id, "mental_model": submission.mental_model},
                        summary_text=f"[{seat.display_name}] 更新心智模型。",
                    )
                    thought_event_seq = mm_ev.event_seq
                    god_events.append(mm_ev)

                if god_events:
                    self._append_and_queue_events(god_events, post_lock)
                    captured_seq = thought_event_seq
                    captured_round = phase.round_no
                    captured_phase = phase.phase_id
                    captured_turn = self.match.turn_seq
                    captured_mm = copy.deepcopy(submission.mental_model)

                    async def _emit_thought(
                        _seq: int = captured_seq,
                        _r: int = captured_round,
                        _p: str = captured_phase,
                        _t: int = captured_turn,
                        _sid: str = seat_id,
                        _txt: str = effective_thought,
                        _rtxt: str | None = reasoning_text,
                        _mm: dict[str, Any] | None = captured_mm,
                    ) -> None:
                        await self.ws_hub.broadcast_thought(
                            self.match.match_id,
                            event_seq=_seq,
                            round_no=_r,
                            phase_id=_p,
                            turn_seq=_t,
                            seat_id=_sid,
                            inner_thought=_txt,
                            reasoning_text=_rtxt,
                            mental_model=_mm,
                        )

                    post_lock.append(_emit_thought)

                is_hidden_phase = phase.policy.pending_visibility == PendingVisibility.HIDDEN
                # Submission light (NEVER contains action payload; hidden phases stay god_only)
                submitted_ev = self._make_event(
                    event_type="core.seat_submitted",
                    visibility=VisibilityScope(scope="god_only" if is_hidden_phase else "public"),
                    actor_seat_id=seat_id,
                    payload={
                        "seat_id": seat_id,
                        "turn_seq": self.match.turn_seq,
                        "window_id": phase.window_id,
                    },
                    summary_text=f"{seat.display_name} 已提交行动。",
                )
                self._append_and_queue_events([submitted_ev], post_lock)

                if seat_id not in phase.submitted_seats:
                    phase.submitted_seats.append(seat_id)
                seat.presence_state = SeatPresenceState.SUBMITTED
                self.seat_manager.mark_seat_submitted(self.match.match_id, seat_id)

                receipt_response = {
                    "accepted": True,
                    "turn_seq": self.match.turn_seq,
                    "window_id": phase.window_id,
                    "action_type": envelope.action_type,
                }
                await self.store.save_turn_receipt(
                    match_id=self.match.match_id,
                    turn_token=effective_token,
                    seat_id=seat_id,
                    turn_seq=self.match.turn_seq,
                    window_id=phase.window_id,
                    action_hash=action_hash,
                    response=receipt_response,
                )
                await self.store.save_seat(self.match.match_id, seat)

                presence_snap = self._seat_presence_snapshot(seat)
                staged_payload = (
                    action_input.model_dump(mode="json")
                    if phase.policy.mode == TurnMode.SIMULTANEOUS
                    else None
                )

                cap_submitted = list(phase.submitted_seats)
                cap_hide_active = is_hidden_phase

                async def _broadcast_sub_presence(
                    _p: SeatPresenceSnapshot = presence_snap,
                    _subs: list[str] = cap_submitted,
                    _staged: dict[str, Any] | None = staged_payload,
                    _hide: bool = cap_hide_active,
                ) -> None:
                    await self.ws_hub.broadcast_seat_presence(
                        self.match.match_id,
                        _p,
                        submitted_seats=_subs,
                        god_pending_action=_staged,
                        hide_active_from_seats=_hide,
                    )

                post_lock.append(_broadcast_sub_presence)

                prev_turn_seq = self.match.turn_seq

                # Branch on TurnMode
                if phase.policy.mode == TurnMode.SEQUENTIAL:
                    self._cancel_timer()
                    self._retire_window_tokens(phase)
                    ctx = self._make_ctx(round_no=phase.round_no, turn_seq=self.match.turn_seq)
                    step_res = self.plugin.apply_action(self.game_state, seat_id, action_input, ctx)
                    await self._complete_step_and_open_next_locked(step_res, post_lock)
                elif phase.policy.mode == TurnMode.SIMULTANEOUS:
                    self.pending_actions[seat_id] = action_input
                    barrier_complete = all(
                        s in self.pending_actions for s in phase.policy.expected_seats
                    )
                    if barrier_complete and phase.policy.allow_early_resolve:
                        self._cancel_timer()
                        self._retire_window_tokens(phase)
                        batch = dict(self.pending_actions)
                        self.pending_actions.clear()
                        ctx = self._make_ctx(round_no=phase.round_no, turn_seq=self.match.turn_seq)
                        step_res = self.plugin.resolve_batch(self.game_state, batch, ctx)
                        await self._complete_step_and_open_next_locked(step_res, post_lock)
                    else:
                        # If all CLI/MCP seats have already submitted and default_turn_timeout_sec == 0,
                        # lift the external safety timer so slow-thinking API/Human seats aren't cut off.
                        if (
                            phase.policy.timeout_sec is None
                            and self.match.limits.default_turn_timeout_sec == 0
                            and phase.deadline_at is not None
                        ):
                            remaining_seats = [
                                s for s in phase.policy.expected_seats if s not in phase.submitted_seats
                            ]
                            if self._compute_effective_timeout_sec(
                                phase.policy,
                                pending_seats=remaining_seats,
                            ) == 0:
                                phase.deadline_at = None
                                self._remaining_timeout_sec = None
                                self._cancel_timer()
                        # In-place UPDATE current (match_id, turn_seq) snapshot (zero bloat!)
                        await self.store.update_snapshot_pending(
                            match_id=self.match.match_id,
                            turn_seq=self.match.turn_seq,
                            event_seq=self.match.event_seq,
                            phase_state=phase,
                            pending_actions=self.pending_actions,
                            queued_god=self.match.queued_interventions,
                        )
                        await self.store.save_match(self.match)

                # Same-seat fast-path check (e.g. multi-AP tactical grid or sequential follow-up)
                same_seat_next = (
                    self.match.status == MatchStatus.RUNNING
                    and self.match.turn_seq > prev_turn_seq
                    and self._is_seat_turn_locked(seat_id)
                )
                next_pkt = (
                    self._build_turn_packet_locked(seat_id, since_seq=submission.ack_seq)
                    if same_seat_next
                    else None
                )
                if same_seat_next:
                    seat.presence_state = SeatPresenceState.THINKING
                    self.seat_manager.mark_seat_thinking(self.match.match_id, seat_id)

                result = {
                    "accepted": True,
                    "idempotent_replay": False,
                    "turn_seq": prev_turn_seq,
                    "window_id": phase.window_id,
                    "cursor_seq": self.match.event_seq,
                    "same_seat_next_turn": same_seat_next,
                    "next_turn_packet": next_pkt,
                }
        finally:
            if post_lock:
                await self._flush_post_lock(post_lock)
        return result

    # ------------------------------------------------------------------
    # Step Resolution, Hooks, Queued GodCards, SYSTEM_AUTO & Window Open
    # ------------------------------------------------------------------

    async def _complete_step_and_open_next_locked(
        self,
        step_res: StepResult,
        post_lock: list[PostLockFn],
    ) -> None:
        prev_phase_id = self.match.current_phase.phase_id if self.match.current_phase else ""
        prev_round_no = self.match.current_phase.round_no if self.match.current_phase else 0
        prev_phase_label = self.match.current_phase.phase_label if self.match.current_phase else ""
        prev_is_hidden = self._is_hidden_phase_locked()

        self.game_state = step_res.state
        next_round = step_res.next_phase.round_no if step_res.next_phase else prev_round_no
        next_phase_id = step_res.next_phase.phase_id if step_res.next_phase else prev_phase_id
        next_phase_label = step_res.next_phase.phase_label if step_res.next_phase else prev_phase_label

        events = [
            self._make_event(
                event_type=d.event_type,
                visibility=d.visibility,
                actor_seat_id=d.actor_seat_id,
                payload=d.payload,
                summary_text=d.summary_text,
                round_no=prev_round_no,
                phase_id=prev_phase_id,
                hidden_phase=prev_is_hidden,
            )
            for d in step_res.events
        ]
        self._append_and_queue_events(events, post_lock)

        # Outcome check (step_res + independent plugin.check_outcome)
        outcome = step_res.outcome or self.plugin.check_outcome(self.game_state)
        if outcome is not None:
            await self._sync_exited_seats_locked(post_lock)
            await self._finish_match_locked(outcome, post_lock)
            return

        phase_changed = (next_phase_id != prev_phase_id) or (next_round != prev_round_no)

        # Phase exit hook
        if phase_changed and prev_phase_id:
            exit_fn = getattr(self.plugin, "on_phase_exit", None)
            if callable(exit_fn):
                ctx = self._make_ctx(round_no=prev_round_no, turn_seq=self.match.turn_seq)
                exit_res = exit_fn(self.game_state, prev_phase_id, ctx)
                if exit_res is not None:
                    self.game_state = exit_res.state
                    self._append_and_queue_events(
                        [
                            self._make_event(
                                event_type=d.event_type,
                                visibility=d.visibility,
                                actor_seat_id=d.actor_seat_id,
                                payload=d.payload,
                                summary_text=d.summary_text,
                                round_no=prev_round_no,
                                phase_id=prev_phase_id,
                                hidden_phase=prev_is_hidden,
                            )
                            for d in exit_res.events
                        ],
                        post_lock,
                    )
                    outcome = exit_res.outcome or self.plugin.check_outcome(self.game_state)
                    if outcome is not None:
                        await self._sync_exited_seats_locked(post_lock)
                        await self._finish_match_locked(outcome, post_lock)
                        return

        # Consume queued GodCards with mandatory second validation of allowed_phases
        next_round, next_phase_id, next_phase_label, god_outcome = await self._consume_queued_god_cards_locked(
            target_round=next_round,
            target_phase_id=next_phase_id,
            target_phase_label=next_phase_label,
            phase_changed=phase_changed,
            post_lock=post_lock,
        )
        if god_outcome is not None:
            await self._sync_exited_seats_locked(post_lock)
            await self._finish_match_locked(god_outcome, post_lock)
            return

        # Re-evaluate phase_changed in case a GodCard transitioned phases (e.g. force_meeting)
        phase_changed = (next_phase_id != prev_phase_id) or (next_round != prev_round_no)

        # Phase enter hook & epoch boundary notification
        if phase_changed:
            enter_fn = getattr(self.plugin, "on_phase_enter", None)
            if callable(enter_fn):
                ctx = self._make_ctx(round_no=next_round, turn_seq=self.match.turn_seq)
                enter_res = enter_fn(self.game_state, next_phase_id, ctx)
                if enter_res is not None:
                    self.game_state = enter_res.state
                    enter_policy = self.plugin.get_turn_policy(self.game_state)
                    enter_is_hidden = enter_policy.pending_visibility == PendingVisibility.HIDDEN
                    self._append_and_queue_events(
                        [
                            self._make_event(
                                event_type=d.event_type,
                                visibility=d.visibility,
                                actor_seat_id=d.actor_seat_id,
                                payload=d.payload,
                                summary_text=d.summary_text,
                                round_no=next_round,
                                phase_id=next_phase_id,
                                hidden_phase=enter_is_hidden,
                            )
                            for d in enter_res.events
                        ],
                        post_lock,
                    )
                    outcome = enter_res.outcome or self.plugin.check_outcome(self.game_state)
                    if outcome is not None:
                        await self._sync_exited_seats_locked(post_lock)
                        await self._finish_match_locked(outcome, post_lock)
                        return

            is_epoch_fn = getattr(self.plugin, "is_epoch_boundary", None)
            is_epoch = (
                bool(is_epoch_fn(prev_phase_id, next_phase_id, self.game_state))
                if callable(is_epoch_fn)
                else (next_round != prev_round_no)
            )
            if is_epoch:
                cap_prev, cap_next = prev_phase_id, next_phase_id

                async def _dispatch_epoch(_p: str = cap_prev, _n: str = cap_next) -> None:
                    await self.seat_manager.dispatch_epoch_boundary(self.match.match_id, _p, _n)

                post_lock.append(_dispatch_epoch)

        await self._advance_and_open_window_locked(
            round_no=next_round,
            phase_id=next_phase_id,
            phase_label=next_phase_label,
            post_lock=post_lock,
        )

    async def _advance_and_open_window_locked(
        self,
        *,
        round_no: int,
        phase_id: str,
        phase_label: str,
        post_lock: list[PostLockFn],
    ) -> None:
        cur_round = round_no
        cur_phase_id = phase_id
        cur_phase_label = phase_label

        while True:
            await self._sync_exited_seats_locked(post_lock)

            # Check outcome before opening window
            outcome = self.plugin.check_outcome(self.game_state)
            if outcome is not None:
                await self._finish_match_locked(outcome, post_lock)
                return

            # Max rounds hard ceiling -> graceful outcome
            if self.match.limits.max_rounds > 0 and cur_round > self.match.limits.max_rounds:
                limit_outcome = GameOutcome(
                    winner_seats=[],
                    winner_factions=[],
                    reason=f"Reached max_rounds limit ({self.match.limits.max_rounds}).",
                )
                await self._finish_match_locked(limit_outcome, post_lock)
                return

            policy = self.plugin.get_turn_policy(self.game_state)

            if policy.mode == TurnMode.SYSTEM_AUTO:
                if self._consecutive_system_steps >= self.match.limits.max_consecutive_system_steps:
                    await self._pause_locked(
                        f"SYSTEM_AUTO spin circuit breaker triggered ({self._consecutive_system_steps} consecutive steps).",
                        post_lock,
                    )
                    return

                self._consecutive_system_steps += 1
                ctx = self._make_ctx(round_no=cur_round, turn_seq=self.match.turn_seq)
                auto_res = self.plugin.advance_system_phase(self.game_state, ctx)

                prev_p = cur_phase_id
                prev_r = cur_round
                self.game_state = auto_res.state
                if auto_res.next_phase is not None:
                    cur_round = auto_res.next_phase.round_no
                    cur_phase_id = auto_res.next_phase.phase_id
                    cur_phase_label = auto_res.next_phase.phase_label

                self._append_and_queue_events(
                    [
                        self._make_event(
                            event_type=d.event_type,
                            visibility=d.visibility,
                            actor_seat_id=d.actor_seat_id,
                            payload=d.payload,
                            summary_text=d.summary_text,
                            round_no=prev_r,
                            phase_id=prev_p,
                        )
                        for d in auto_res.events
                    ],
                    post_lock,
                )

                outcome = auto_res.outcome or self.plugin.check_outcome(self.game_state)
                if outcome is not None:
                    await self._sync_exited_seats_locked(post_lock)
                    await self._finish_match_locked(outcome, post_lock)
                    return

                phase_changed = (cur_phase_id != prev_p) or (cur_round != prev_r)
                if phase_changed:
                    exit_fn = getattr(self.plugin, "on_phase_exit", None)
                    if callable(exit_fn) and prev_p:
                        exit_res = exit_fn(self.game_state, prev_p, ctx)
                        if exit_res is not None:
                            self.game_state = exit_res.state
                            self._append_and_queue_events(
                                [
                                    self._make_event(
                                        event_type=d.event_type,
                                        visibility=d.visibility,
                                        actor_seat_id=d.actor_seat_id,
                                        payload=d.payload,
                                        summary_text=d.summary_text,
                                        round_no=prev_r,
                                        phase_id=prev_p,
                                    )
                                    for d in exit_res.events
                                ],
                                post_lock,
                            )

                cur_round, cur_phase_id, cur_phase_label, god_outcome = (
                    await self._consume_queued_god_cards_locked(
                        target_round=cur_round,
                        target_phase_id=cur_phase_id,
                        target_phase_label=cur_phase_label,
                        phase_changed=phase_changed,
                        post_lock=post_lock,
                    )
                )
                if god_outcome is not None:
                    await self._sync_exited_seats_locked(post_lock)
                    await self._finish_match_locked(god_outcome, post_lock)
                    return

                if phase_changed:
                    enter_fn = getattr(self.plugin, "on_phase_enter", None)
                    if callable(enter_fn):
                        enter_res = enter_fn(self.game_state, cur_phase_id, ctx)
                        if enter_res is not None:
                            self.game_state = enter_res.state
                            enter_is_hidden = (
                                self.plugin.get_turn_policy(self.game_state).pending_visibility
                                == PendingVisibility.HIDDEN
                            )
                            self._append_and_queue_events(
                                [
                                    self._make_event(
                                        event_type=d.event_type,
                                        visibility=d.visibility,
                                        actor_seat_id=d.actor_seat_id,
                                        payload=d.payload,
                                        summary_text=d.summary_text,
                                        round_no=cur_round,
                                        phase_id=cur_phase_id,
                                        hidden_phase=enter_is_hidden,
                                    )
                                    for d in enter_res.events
                                ],
                                post_lock,
                            )
                    is_epoch_fn = getattr(self.plugin, "is_epoch_boundary", None)
                    is_epoch = (
                        bool(is_epoch_fn(prev_p, cur_phase_id, self.game_state))
                        if callable(is_epoch_fn)
                        else (cur_round != prev_r)
                    )
                    if is_epoch:
                        cap_p, cap_n = prev_p, cur_phase_id

                        async def _ep(_p: str = cap_p, _n: str = cap_n) -> None:
                            await self.seat_manager.dispatch_epoch_boundary(self.match.match_id, _p, _n)

                        post_lock.append(_ep)
                continue

            # Non-SYSTEM_AUTO window -> reset spin counter
            self._consecutive_system_steps = 0

            # Max total turns hard ceiling -> auto-pause
            if self.match.limits.max_total_turns > 0 and self.match.turn_seq >= self.match.limits.max_total_turns:
                await self._pause_locked(
                    f"Reached max_total_turns limit ({self.match.limits.max_total_turns}).",
                    post_lock,
                )
                return

            # Open new player window
            self.match.turn_seq += 1
            window_id = f"w_{self.match.turn_seq:04d}"
            active_tokens = {
                sid: generate_turn_token(self.match.match_id, self.match.turn_seq, sid)
                for sid in policy.expected_seats
            }
            now = utc_now()
            effective_timeout = self._compute_effective_timeout_sec(policy)
            deadline_at = (
                now + timedelta(seconds=effective_timeout)
                if effective_timeout and effective_timeout > 0
                else None
            )

            phase_state = PhaseState(
                round_no=cur_round,
                phase_id=cur_phase_id,
                phase_label=cur_phase_label,
                window_id=window_id,
                policy=policy,
                active_turn_tokens=active_tokens,
                opened_at=now,
                deadline_at=deadline_at,
                submitted_seats=[],
            )
            self.match.current_phase = phase_state
            self.pending_actions.clear()
            self._consecutive_invalid_counts.clear()
            self._window_opened_monotonic = time.monotonic()

            is_hidden_phase = policy.pending_visibility == PendingVisibility.HIDDEN
            phase_ev = self._make_event(
                event_type="core.phase_changed",
                visibility=VisibilityScope(scope="god_only" if is_hidden_phase else "public"),
                payload={
                    "round_no": cur_round,
                    "phase_id": cur_phase_id,
                    "phase_label": cur_phase_label,
                    "turn_seq": self.match.turn_seq,
                    "window_id": window_id,
                    "turn_policy": policy.model_dump(mode="json"),
                    "deadline_at": deadline_at.isoformat() if deadline_at else None,
                },
                summary_text=f"第 {cur_round} 回合 · 进入阶段「{cur_phase_label}」。",
                round_no=cur_round,
                phase_id=cur_phase_id,
            )
            self._append_and_queue_events([phase_ev], post_lock)

            # Update seat presences
            for seat in self.match.seats:
                if seat.seat_id in self.exited_seats:
                    seat.presence_state = SeatPresenceState.ELIMINATED
                elif seat.seat_id in policy.expected_seats:
                    seat.presence_state = SeatPresenceState.WAITING_ACTION
                elif seat.presence_state not in (
                    SeatPresenceState.UNCLAIMED,
                    SeatPresenceState.DISCONNECTED,
                ):
                    seat.presence_state = SeatPresenceState.READY

            # Compute GodView cache for version-resilient replay
            god_view_cache: dict[str, Any] | None = None
            try:
                god_view = VisibilityFilter.sanitize_god_view(
                    self.plugin.render_view(self.game_state, "god")
                )
                god_view_cache = god_view.model_dump(mode="json")
            except Exception as exc:
                logger.warning("Failed rendering god_view_cache: %s", exc)

            # Persist checkpoint snapshot (with active_turn_tokens!) and Match
            await self.store.save_snapshot(
                match_id=self.match.match_id,
                turn_seq=self.match.turn_seq,
                event_seq=self.match.event_seq,
                phase_state=phase_state,
                game_state=self.game_state,
                rng_state_json=serialize_rng_state(self.rng),
                pending_actions=self.pending_actions,
                queued_god=self.match.queued_interventions,
                god_view_cache=god_view_cache,
            )
            await self.store.save_match(self.match)

            # Start turn timeout watchdog if deadline_at is active
            self._schedule_turn_timer(self.match.turn_seq, deadline_at)

            # Build personalized TurnPackets for expected seats (and WS human seats)
            expected_packets: dict[str, TurnPacket] = {}
            for sid in policy.expected_seats:
                expected_packets[sid] = self._build_turn_packet_locked(sid)

            # Queue WS turn.opened + presence + adapter turn dispatches AFTER releasing lock
            cap_round = cur_round
            cap_phase_id = cur_phase_id
            cap_phase_label = cur_phase_label
            cap_turn_seq = self.match.turn_seq
            cap_window_id = window_id
            cap_expected = list(policy.expected_seats)
            cap_deadline = deadline_at.isoformat() if deadline_at else None
            cap_god_view = god_view_cache
            cap_packets = expected_packets
            cap_presences = [self._seat_presence_snapshot(s) for s in self.match.seats]

            cap_turn_mode = policy.mode.value
            cap_pending_visibility = policy.pending_visibility
            cap_hide_active = is_hidden_phase
            cap_ev_seq = self.match.event_seq
            cap_seat_views = {
                s.seat_id: self._render_seat_view_locked(s.seat_id).model_dump(mode="json")
                for s in self.match.seats
            }

            async def _dispatch_window() -> None:
                await self.ws_hub.broadcast_turn_opened(
                    self.match.match_id,
                    round_no=cap_round,
                    phase_id=cap_phase_id,
                    phase_label=cap_phase_label,
                    turn_seq=cap_turn_seq,
                    window_id=cap_window_id,
                    expected_seats=cap_expected,
                    turn_policy_mode=cap_turn_mode,
                    deadline_at=cap_deadline,
                    god_view=cap_god_view,
                    seat_packets=cap_packets,
                    seat_views=cap_seat_views,
                    event_seq=cap_ev_seq,
                    pending_visibility=cap_pending_visibility,
                )
                for p in cap_presences:
                    await self.ws_hub.broadcast_seat_presence(
                        self.match.match_id,
                        p,
                        submitted_seats=[],
                        hide_active_from_seats=cap_hide_active,
                    )
                for sid, pkt in cap_packets.items():
                    if self.match.status != MatchStatus.RUNNING or self.match.turn_seq != cap_turn_seq:
                        break
                    await self.seat_manager.dispatch_turn_open(self.match.match_id, sid, pkt)

            post_lock.append(_dispatch_window)
            return

    async def _sync_exited_seats_locked(self, post_lock: list[PostLockFn]) -> None:
        if not self.game_state:
            return
        current_exited = set(self.plugin.get_exited_seats(self.game_state))
        newly_exited = current_exited - self.exited_seats
        for sid in sorted(newly_exited):
            self.exited_seats.add(sid)
            seat = self.match.get_seat(sid)
            if seat is None:
                continue
            seat.presence_state = SeatPresenceState.ELIMINATED
            await self.store.save_seat(self.match.match_id, seat)
            snap = self._seat_presence_snapshot(seat)
            summary = {
                "seat_id": sid,
                "match_id": self.match.match_id,
                "reason": "permanently_exited",
                "round_no": self.match.current_phase.round_no if self.match.current_phase else 0,
            }

            async def _notify_exit(_sid: str = sid, _sum: dict[str, Any] = summary, _p: SeatPresenceSnapshot = snap) -> None:
                await self.seat_manager.dispatch_seat_exited(self.match.match_id, _sid, _sum)
                await self.ws_hub.broadcast_seat_presence(self.match.match_id, _p)

            post_lock.append(_notify_exit)

    async def _finish_match_locked(self, outcome: GameOutcome, post_lock: list[PostLockFn]) -> None:
        self._cancel_timer()
        if self.match.current_phase is not None:
            self._retire_window_tokens(self.match.current_phase)
            self.match.current_phase.deadline_at = None
        self.match.status = MatchStatus.FINISHED
        self.match.outcome = outcome
        self.match.finished_at = utc_now()

        fin_ev = self._make_event(
            event_type="core.match_finished",
            visibility=VisibilityScope(scope="public"),
            payload={"outcome": outcome.model_dump(mode="json")},
            summary_text=f"对局结束：{outcome.reason}",
        )
        self._append_and_queue_events([fin_ev], post_lock)

        # Save final snapshot for complete replay accuracy
        if self.match.current_phase is not None:
            god_view_cache: dict[str, Any] | None = None
            try:
                gv = VisibilityFilter.sanitize_god_view(self.plugin.render_view(self.game_state, "god"))
                god_view_cache = gv.model_dump(mode="json")
            except Exception:
                pass
            await self.store.save_snapshot(
                match_id=self.match.match_id,
                turn_seq=self.match.turn_seq + 1,
                event_seq=self.match.event_seq,
                phase_state=self.match.current_phase,
                game_state=self.game_state,
                rng_state_json=serialize_rng_state(self.rng),
                pending_actions={},
                queued_god=self.match.queued_interventions,
                god_view_cache=god_view_cache,
            )

        await self.store.save_match(self.match)
        self._queue_match_state_changed(post_lock, reason=outcome.reason)

        summary = {
            "match_id": self.match.match_id,
            "status": self.match.status.value,
            "outcome": outcome.model_dump(mode="json"),
        }

        async def _notify_end(_sum: dict[str, Any] = summary) -> None:
            await self.seat_manager.dispatch_match_ended(self.match.match_id, _sum)

        post_lock.append(_notify_end)

    # ------------------------------------------------------------------
    # God Controls & Interventions
    # ------------------------------------------------------------------

    async def pause(self, reason: str = "Paused by God") -> Match:
        post_lock: list[PostLockFn] = []
        try:
            async with self._lock:
                if self.match.status == MatchStatus.PAUSED:
                    # Idempotent pause: re-persist & re-broadcast current paused state so out-of-sync clients heal.
                    await self.store.save_match(self.match)
                    self._queue_match_state_changed(post_lock, reason="already_paused")
                else:
                    await self._pause_locked(reason, post_lock)
        finally:
            if post_lock:
                await self._flush_post_lock(post_lock)
        return self.match

    async def _pause_locked(self, reason: str, post_lock: list[PostLockFn]) -> None:
        if self.match.status != MatchStatus.RUNNING:
            return
        self._cancel_timer()
        if self.match.current_phase and self.match.current_phase.deadline_at:
            rem = (self.match.current_phase.deadline_at - utc_now()).total_seconds()
            self._remaining_timeout_sec = max(1.0, rem)
            self.match.current_phase.deadline_at = None
        self.match.status = MatchStatus.PAUSED
        for seat in self.match.seats:
            if seat.seat_id not in self.exited_seats:
                seat.presence_state = SeatPresenceState.PAUSED

        ev = self._make_event(
            event_type="core.match_paused",
            visibility=VisibilityScope(scope="public"),
            payload={"reason": reason},
            summary_text=f"对局已暂停：{reason}",
        )
        await self.store.save_match(self.match)
        self._append_and_queue_events([ev], post_lock)
        self._queue_match_state_changed(post_lock, reason=reason)

        cap_presences = [self._seat_presence_snapshot(s) for s in self.match.seats]
        cap_hide_active = self._is_hidden_phase_locked()

        async def _dispatch_pause() -> None:
            await self.seat_manager.dispatch_match_paused(self.match.match_id, reason)
            for p in cap_presences:
                await self.ws_hub.broadcast_seat_presence(
                    self.match.match_id,
                    p,
                    hide_active_from_seats=cap_hide_active,
                )

        post_lock.append(_dispatch_pause)

    async def resume(self) -> Match:
        post_lock: list[PostLockFn] = []
        try:
            async with self._lock:
                if self.match.status != MatchStatus.PAUSED:
                    raise MatchNotRunningError(
                        self.match.status.value,
                        f"Cannot resume match in status '{self.match.status.value}'.",
                    )
                self.match.status = MatchStatus.RUNNING
                phase = self.match.current_phase
                if phase is not None:
                    rem = self._remaining_timeout_sec
                    if rem is None:
                        eff = self._compute_effective_timeout_sec(phase.policy)
                        rem = float(eff) if eff and eff > 0 else None
                    self._remaining_timeout_sec = None
                    phase.deadline_at = (
                        utc_now() + timedelta(seconds=rem) if rem and rem > 0 else None
                    )
                    self._window_opened_monotonic = time.monotonic()
                    self._schedule_turn_timer(self.match.turn_seq, phase.deadline_at)

                    for seat in self.match.seats:
                        if seat.seat_id in self.exited_seats:
                            seat.presence_state = SeatPresenceState.ELIMINATED
                        elif seat.seat_id in phase.submitted_seats:
                            seat.presence_state = SeatPresenceState.SUBMITTED
                        elif seat.seat_id in phase.policy.expected_seats:
                            seat.presence_state = SeatPresenceState.WAITING_ACTION
                        else:
                            seat.presence_state = SeatPresenceState.READY

                ev = self._make_event(
                    event_type="core.match_resumed",
                    visibility=VisibilityScope(scope="public"),
                    payload={},
                    summary_text="对局已恢复进行。",
                )
                await self.store.save_match(self.match)
                self._append_and_queue_events([ev], post_lock)
                self._queue_match_state_changed(post_lock, reason="resumed")

                # Re-dispatch TurnPackets for unsubmitted expected seats
                pending_packets: dict[str, TurnPacket] = {}
                if phase is not None:
                    for sid in phase.policy.expected_seats:
                        if sid not in phase.submitted_seats:
                            pending_packets[sid] = self._build_turn_packet_locked(sid)
                cap_presences = [self._seat_presence_snapshot(s) for s in self.match.seats]
                cap_hide_active = self._is_hidden_phase_locked()
                cap_turn_seq = self.match.turn_seq

                async def _dispatch_resume() -> None:
                    await self.seat_manager.dispatch_match_resumed(self.match.match_id)
                    for p in cap_presences:
                        if self.match.status != MatchStatus.RUNNING or self.match.turn_seq != cap_turn_seq:
                            return
                        await self.ws_hub.broadcast_seat_presence(
                            self.match.match_id,
                            p,
                            hide_active_from_seats=cap_hide_active,
                        )
                    for sid, pkt in pending_packets.items():
                        if self.match.status != MatchStatus.RUNNING or self.match.turn_seq != cap_turn_seq:
                            break
                        await self.seat_manager.dispatch_turn_open(self.match.match_id, sid, pkt)

                post_lock.append(_dispatch_resume)
        finally:
            if post_lock:
                await self._flush_post_lock(post_lock)
        return self.match

    async def abort(self, reason: str = "Aborted by God") -> Match:
        post_lock: list[PostLockFn] = []
        try:
            async with self._lock:
                if self.match.status in (MatchStatus.FINISHED, MatchStatus.ABORTED):
                    return self.match
                self._cancel_timer()
                if self.match.current_phase is not None:
                    self._retire_window_tokens(self.match.current_phase)
                    self.match.current_phase.deadline_at = None
                self.match.status = MatchStatus.ABORTED
                self.match.finished_at = utc_now()
                ev = self._make_event(
                    event_type="core.match_aborted",
                    visibility=VisibilityScope(scope="public"),
                    payload={"reason": reason},
                    summary_text=f"对局已中止：{reason}",
                )
                await self.store.save_match(self.match)
                self._append_and_queue_events([ev], post_lock)
                self._queue_match_state_changed(post_lock, reason=reason)
                summary = {"match_id": self.match.match_id, "status": "aborted", "reason": reason}

                async def _notify_abort() -> None:
                    await self.seat_manager.dispatch_match_ended(self.match.match_id, summary)

                post_lock.append(_notify_abort)
        finally:
            if post_lock:
                await self._flush_post_lock(post_lock)
        return self.match

    async def force_skip_seat(
        self,
        seat_id: str,
        *,
        custom_action: ActionInput | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            self._require_seat(seat_id)
            phase = self.match.current_phase
            if phase is None or seat_id not in phase.policy.expected_seats:
                raise NotYourTurnError(seat_id)
            token = phase.active_turn_tokens.get(seat_id, "")
            action = custom_action or self.plugin.default_action(self.game_state, seat_id)
            was_paused = self.match.status == MatchStatus.PAUSED
            if was_paused:
                self.match.status = MatchStatus.RUNNING
        await self.seat_manager.dispatch_turn_cancelled(self.match.match_id, seat_id, token, "god_skip")
        sub = ActionSubmission(
            turn_token=token,
            action_type=action.action_type,
            payload=action.payload,
            inner_thought="（上帝代为跳过本回合）",
        )
        return await self.submit_action(
            seat_id=seat_id,
            submission=sub,
            client_meta={"is_fallback": custom_action is None, "is_god_override": True},
            is_god_override=True,
            allow_while_paused=True,
        )

    async def force_advance_phase(self) -> dict[str, Any]:
        async with self._lock:
            phase = self.match.current_phase
            if phase is None:
                raise MatchNotRunningError(self.match.status.value)
            missing = [s for s in phase.policy.expected_seats if s not in phase.submitted_seats]
            if self.match.status == MatchStatus.PAUSED:
                self.match.status = MatchStatus.RUNNING
        results = []
        for sid in missing:
            results.append(await self.force_skip_seat(sid))
        return {"advanced": True, "skipped_seats": missing, "count": len(results)}

    async def adjust_timeout(self, timeout_sec: int) -> Match:
        async with self._lock:
            phase = self.match.current_phase
            if phase is None:
                raise MatchNotRunningError(self.match.status.value)
            phase.policy.timeout_sec = max(0, int(timeout_sec))
            if self.match.status == MatchStatus.RUNNING:
                if phase.policy.timeout_sec == 0:
                    phase.deadline_at = None
                    self._cancel_timer()
                else:
                    phase.deadline_at = utc_now() + timedelta(seconds=phase.policy.timeout_sec)
                    self._schedule_turn_timer(self.match.turn_seq, phase.deadline_at)
            await self.store.save_match(self.match)
            return self.match

    async def rotate_seat_token(self, seat_id: str, *, base_url: str | None = None) -> dict[str, Any]:
        async with self._lock:
            seat = self._require_seat(seat_id)
            new_token = generate_seat_token()
            seat.seat_token_hash = hash_token(new_token)
            self.seat_tokens[seat_id] = new_token
            await self.store.save_seat(self.match.match_id, seat)
            return self.get_join_prompts_for_seat(seat_id, base_url=base_url)

    async def swap_seat_adapter(
        self,
        seat_id: str,
        *,
        new_adapter_type: AdapterType,
        new_config: dict[str, Any] | None = None,
        display_name: str | None = None,
        model_label: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        post_lock: list[PostLockFn] = []
        try:
            async with self._lock:
                seat = self._require_seat(seat_id)
                old_type = seat.adapter_type
                new_token = generate_seat_token()
                seat.seat_token_hash = hash_token(new_token)
                self.seat_tokens[seat_id] = new_token
                seat.adapter_type = new_adapter_type
                if new_config is not None:
                    seat.adapter_config = dict(new_config)
                if display_name:
                    seat.display_name = display_name
                if model_label is not None:
                    seat.model_label = model_label
                await self.store.save_seat(self.match.match_id, seat)

                # Re-evaluate turn timer if adapter changed mid-turn while default_turn_timeout_sec == 0
                cur_phase = self.match.current_phase
                if (
                    self.match.status == MatchStatus.RUNNING
                    and cur_phase is not None
                    and cur_phase.policy.timeout_sec is None
                    and self.match.limits.default_turn_timeout_sec == 0
                    and seat_id in cur_phase.policy.expected_seats
                    and seat_id not in cur_phase.submitted_seats
                ):
                    pending = [
                        s for s in cur_phase.policy.expected_seats if s not in cur_phase.submitted_seats
                    ]
                    eff_t = self._compute_effective_timeout_sec(cur_phase.policy, pending_seats=pending)
                    if eff_t == 0 and cur_phase.deadline_at is not None:
                        cur_phase.deadline_at = None
                        self._remaining_timeout_sec = None
                        self._cancel_timer()
                        await self.store.save_match(self.match)
                    elif eff_t > 0 and cur_phase.deadline_at is None:
                        cur_phase.deadline_at = utc_now() + timedelta(seconds=eff_t)
                        self._schedule_turn_timer(self.match.turn_seq, cur_phase.deadline_at)
                        await self.store.save_match(self.match)

                ev = self._make_event(
                    event_type="core.seat_adapter_swapped",
                    visibility=VisibilityScope(scope="god_only"),
                    actor_seat_id=seat_id,
                    payload={
                        "seat_id": seat_id,
                        "old_adapter_type": old_type.value,
                        "new_adapter_type": new_adapter_type.value,
                    },
                    summary_text=f"座位 {seat.display_name} 热切换：{old_type.value} → {new_adapter_type.value}。",
                )
                self._append_and_queue_events([ev], post_lock)
                current_pkt = (
                    self._build_turn_packet_locked(seat_id)
                    if self._is_seat_turn_locked(seat_id)
                    else None
                )
                callbacks = self.build_adapter_callbacks()
                prompts_info = self.get_join_prompts_for_seat(seat_id, base_url=base_url)
                hide_active = self._is_hidden_phase_locked()
        finally:
            if post_lock:
                await self._flush_post_lock(post_lock)

        adapter = await self.seat_manager.replace_adapter(
            self.match.match_id,
            seat_id,
            new_adapter_type,
            seat.adapter_config,
            new_token,
            callbacks,
            current_packet=current_pkt,
        )
        await self.ws_hub.broadcast_seat_presence(
            self.match.match_id,
            adapter.get_presence(),
            hide_active_from_seats=hide_active,
        )
        return {
            "seat": seat.to_public_info().model_dump(mode="json"),
            **prompts_info,
        }

    async def nudge_seat(self, seat_id: str, *, base_url: str | None = None) -> dict[str, Any]:
        async with self._lock:
            self._require_seat(seat_id)
            pkt = (
                self._build_turn_packet_locked(seat_id)
                if self._is_seat_turn_locked(seat_id)
                else None
            )
            prompt_info = self.get_join_prompts_for_seat(seat_id, base_url=base_url)
        nudge_fn = self.seat_manager.nudge_seat
        if base_url is not None and "base_url" in inspect.signature(nudge_fn).parameters:
            nudge_res = await nudge_fn(
                self.match.match_id,
                seat_id,
                current_packet=pkt,
                base_url=base_url,
            )
        else:
            nudge_res = await nudge_fn(self.match.match_id, seat_id, current_packet=pkt)
        ps_cmd = prompt_info.get("prompts", {}).get("nudge_command_ps") or nudge_res.get("nudge_command_ps", "")
        return {
            **nudge_res,
            "nudge_command_ps": ps_cmd,
        }

    async def inject_god_card(self, req: GodInterventionRequest) -> dict[str, Any]:
        post_lock: list[PostLockFn] = []
        try:
            async with self._lock:
                if self.match.status not in (MatchStatus.RUNNING, MatchStatus.PAUSED):
                    raise GodInterventionRejectedError(
                        f"Cannot inject god card while match is '{self.match.status.value}'."
                    )
                card_spec = self._find_god_card(req.card_id)
                if card_spec is None:
                    raise GodInterventionRejectedError(
                        f"Unknown god card '{req.card_id}' for game '{self.match.game_id}'.",
                        http_status=422,
                    )
                current_phase_id = self.match.current_phase.phase_id if self.match.current_phase else ""
                if not self._is_phase_allowed(card_spec, current_phase_id):
                    raise GodInterventionRejectedError(
                        f"God card '{req.card_id}' is not allowed in phase '{current_phase_id}'. "
                        f"Allowed phases: {card_spec.allowed_phases}",
                        http_status=409,
                    )

                timing = req.timing or card_spec.default_timing
                intervention_id = req.intervention_id or f"gi_{secrets.token_hex(4)}"

                if timing == GodCardTiming.IMMEDIATE:
                    ctx = self._make_ctx(
                        round_no=self.match.current_phase.round_no if self.match.current_phase else 0,
                        turn_seq=self.match.turn_seq,
                    )
                    try:
                        card_res = self.plugin.apply_god_card(
                            self.game_state,
                            req.card_id,
                            dict(req.params),
                            ctx,
                        )
                    except Exception as exc:
                        raise GodInterventionRejectedError(
                            f"Plugin rejected god card '{req.card_id}': {exc}",
                            http_status=422,
                        ) from exc

                    self.game_state = card_res.state
                    ann = req.announcement or f"【上帝空投】{card_spec.name}：{card_spec.description}"
                    vis = VisibilityScope(scope="public" if card_spec.public_announcement else "god_only")
                    god_ev = self._make_event(
                        event_type="core.god_intervention",
                        visibility=vis,
                        payload={
                            "intervention_id": intervention_id,
                            "card_id": req.card_id,
                            "name": card_spec.name,
                            "timing": timing.value,
                            "status": "applied",
                            "params": req.params,
                            "announcement": ann,
                        },
                        summary_text=ann,
                    )
                    plugin_events = [
                        self._make_event(
                            event_type=d.event_type,
                            visibility=d.visibility,
                            actor_seat_id=d.actor_seat_id,
                            payload=d.payload,
                            summary_text=d.summary_text,
                        )
                        for d in card_res.events
                    ]
                    self._append_and_queue_events([god_ev, *plugin_events], post_lock)

                    outcome = card_res.outcome or self.plugin.check_outcome(self.game_state)
                    if outcome is not None:
                        await self._sync_exited_seats_locked(post_lock)
                        await self._finish_match_locked(outcome, post_lock)
                    elif self.match.current_phase is not None:
                        await self.store.save_snapshot(
                            match_id=self.match.match_id,
                            turn_seq=self.match.turn_seq,
                            event_seq=self.match.event_seq,
                            phase_state=self.match.current_phase,
                            game_state=self.game_state,
                            rng_state_json=serialize_rng_state(self.rng),
                            pending_actions=self.pending_actions,
                            queued_god=self.match.queued_interventions,
                        )
                        await self.store.save_match(self.match)
                    response = {
                        "intervention_id": intervention_id,
                        "card_id": req.card_id,
                        "timing": timing.value,
                        "status": "applied",
                    }
                else:
                    queued = QueuedGodIntervention(
                        intervention_id=intervention_id,
                        card_id=req.card_id,
                        params=dict(req.params),
                        timing=timing,
                        announcement=req.announcement,
                        queued_at=utc_now(),
                    )
                    self.match.queued_interventions.append(queued)
                    if self.match.current_phase is not None:
                        await self.store.update_snapshot_pending(
                            match_id=self.match.match_id,
                            turn_seq=self.match.turn_seq,
                            event_seq=self.match.event_seq,
                            phase_state=self.match.current_phase,
                            pending_actions=self.pending_actions,
                            queued_god=self.match.queued_interventions,
                        )
                    response = {
                        "intervention_id": intervention_id,
                        "card_id": req.card_id,
                        "timing": timing.value,
                        "status": "queued",
                        "queued_count": len(self.match.queued_interventions),
                    }
        finally:
            if post_lock:
                await self._flush_post_lock(post_lock)
        return response

    async def cancel_queued_god_card(self, intervention_id: str) -> bool:
        async with self._lock:
            before = len(self.match.queued_interventions)
            self.match.queued_interventions = [
                q for q in self.match.queued_interventions if q.intervention_id != intervention_id
            ]
            removed = len(self.match.queued_interventions) < before
            if removed and self.match.current_phase is not None:
                await self.store.update_snapshot_pending(
                    match_id=self.match.match_id,
                    turn_seq=self.match.turn_seq,
                    event_seq=self.match.event_seq,
                    phase_state=self.match.current_phase,
                    pending_actions=self.pending_actions,
                    queued_god=self.match.queued_interventions,
                )
            return removed

    async def _consume_queued_god_cards_locked(
        self,
        *,
        target_round: int,
        target_phase_id: str,
        target_phase_label: str,
        phase_changed: bool,
        post_lock: list[PostLockFn],
    ) -> tuple[int, str, str, GameOutcome | None]:
        if not self.match.queued_interventions:
            return target_round, target_phase_id, target_phase_label, None

        remaining: list[QueuedGodIntervention] = []
        cur_round = target_round
        cur_phase_id = target_phase_id
        cur_phase_label = target_phase_label

        for q in self.match.queued_interventions:
            should_fire = (
                q.timing == GodCardTiming.NEXT_TURN_BOUNDARY
                or (q.timing == GodCardTiming.NEXT_PHASE_BOUNDARY and phase_changed)
            )
            if not should_fire:
                remaining.append(q)
                continue

            card_spec = self._find_god_card(q.card_id)
            # Mandatory second validation against actual target phase!
            if card_spec is None or not self._is_phase_allowed(card_spec, cur_phase_id):
                reject_ev = self._make_event(
                    event_type="core.god_intervention",
                    visibility=VisibilityScope(scope="god_only"),
                    payload={
                        "intervention_id": q.intervention_id,
                        "card_id": q.card_id,
                        "status": "expired_rejected",
                        "error_code": ErrorCode.ERR_GOD_INTERVENTION_REJECTED.value,
                        "target_phase_id": cur_phase_id,
                        "reason": f"Phase transitioned to '{cur_phase_id}', incompatible with card allowed_phases.",
                    },
                    summary_text=f"排队上帝卡 {q.card_id} 因阶段切换至 {cur_phase_id} 而失效退回。",
                    round_no=cur_round,
                    phase_id=cur_phase_id,
                )
                self._append_and_queue_events([reject_ev], post_lock)
                continue

            ctx = self._make_ctx(round_no=cur_round, turn_seq=self.match.turn_seq)
            try:
                card_res = self.plugin.apply_god_card(self.game_state, q.card_id, dict(q.params), ctx)
            except Exception as exc:
                reject_ev = self._make_event(
                    event_type="core.god_intervention",
                    visibility=VisibilityScope(scope="god_only"),
                    payload={
                        "intervention_id": q.intervention_id,
                        "card_id": q.card_id,
                        "status": "failed",
                        "error_code": ErrorCode.ERR_GOD_INTERVENTION_REJECTED.value,
                        "reason": str(exc),
                    },
                    summary_text=f"上帝卡 {card_spec.name} 执行失败：{exc}",
                    round_no=cur_round,
                    phase_id=cur_phase_id,
                )
                self._append_and_queue_events([reject_ev], post_lock)
                continue

            self.game_state = card_res.state
            card_is_hidden = (
                self.plugin.get_turn_policy(self.game_state).pending_visibility
                == PendingVisibility.HIDDEN
            )
            ann = q.announcement or f"【上帝空投】{card_spec.name}：{card_spec.description}"
            vis = VisibilityScope(scope="public" if card_spec.public_announcement else "god_only")
            god_ev = self._make_event(
                event_type="core.god_intervention",
                visibility=vis,
                payload={
                    "intervention_id": q.intervention_id,
                    "card_id": q.card_id,
                    "name": card_spec.name,
                    "timing": q.timing.value,
                    "status": "applied",
                    "params": q.params,
                    "announcement": ann,
                },
                summary_text=ann,
                round_no=cur_round,
                phase_id=cur_phase_id,
                hidden_phase=card_is_hidden,
            )
            plugin_events = [
                self._make_event(
                    event_type=d.event_type,
                    visibility=d.visibility,
                    actor_seat_id=d.actor_seat_id,
                    payload=d.payload,
                    summary_text=d.summary_text,
                    round_no=cur_round,
                    phase_id=cur_phase_id,
                    hidden_phase=card_is_hidden,
                )
                for d in card_res.events
            ]
            self._append_and_queue_events([god_ev, *plugin_events], post_lock)

            if card_res.next_phase is not None:
                cur_round = card_res.next_phase.round_no
                cur_phase_id = card_res.next_phase.phase_id
                cur_phase_label = card_res.next_phase.phase_label

            outcome = card_res.outcome or self.plugin.check_outcome(self.game_state)
            if outcome is not None:
                self.match.queued_interventions = remaining
                return cur_round, cur_phase_id, cur_phase_label, outcome

        self.match.queued_interventions = remaining
        return cur_round, cur_phase_id, cur_phase_label, None

    # ------------------------------------------------------------------
    # Usage / Cost Ledger & Adapter Error Handling
    # ------------------------------------------------------------------

    async def record_seat_usage(self, delta: SeatUsageDelta) -> None:
        post_lock: list[PostLockFn] = []
        try:
            async with self._lock:
                seat = self.match.get_seat(delta.seat_id)
                if seat is None:
                    return
                seat.stats.est_prompt_tokens += delta.prompt_tokens
                seat.stats.est_completion_tokens += delta.completion_tokens
                seat.stats.cached_tokens += delta.cached_tokens
                seat.stats.reasoning_tokens += delta.reasoning_tokens
                seat.stats.est_cost_usd = round(seat.stats.est_cost_usd + delta.est_cost_usd, 6)
                seat.stats.total_think_ms += delta.think_ms
                seat.stats.wait_polls += delta.wait_polls
                await self.store.save_seat(self.match.match_id, seat)

                totals = self._compute_match_cost_totals()
                cap_stats = seat.stats.model_dump(mode="json")
                all_stats = {s.seat_id: s.stats.model_dump(mode="json") for s in self.match.seats}

                async def _broadcast_cost(
                    _sid: str = seat.seat_id,
                    _ss: dict[str, Any] = cap_stats,
                    _tot: dict[str, Any] = totals,
                    _all: dict[str, dict[str, Any]] = all_stats,
                ) -> None:
                    await self.ws_hub.broadcast_cost_updated(
                        self.match.match_id,
                        seat_id=_sid,
                        seat_stats=_ss,
                        match_totals=_tot,
                        all_seat_stats=_all,
                    )

                post_lock.append(_broadcast_cost)

                # Soft budget guard -> auto-pause with ERR_BUDGET_EXCEEDED
                cost_limit = self.match.limits.cost_guard_usd
                tok_limit = self.match.limits.token_budget
                total_tokens = totals["est_prompt_tokens"] + totals["est_completion_tokens"]
                if self.match.status == MatchStatus.RUNNING:
                    if (cost_limit is not None and totals["est_cost_usd"] >= cost_limit) or (
                        tok_limit is not None and total_tokens >= tok_limit
                    ):
                        await self._pause_locked(
                            f"{ErrorCode.ERR_BUDGET_EXCEEDED.value}: budget ceiling reached "
                            f"(cost=${totals['est_cost_usd']:.4f}, tokens={total_tokens}).",
                            post_lock,
                        )
        finally:
            if post_lock:
                await self._flush_post_lock(post_lock)

    async def handle_adapter_error(self, seat_id: str, error_code: str, message: str) -> None:
        post_lock: list[PostLockFn] = []
        try:
            async with self._lock:
                seat = self.match.get_seat(seat_id)
                if seat is not None and seat.seat_id not in self.exited_seats:
                    seat.presence_state = SeatPresenceState.PAUSED
                if self.match.status == MatchStatus.RUNNING:
                    await self._pause_locked(
                        f"Seat '{seat_id}' adapter error ({error_code}): {message}",
                        post_lock,
                    )
        finally:
            if post_lock:
                await self._flush_post_lock(post_lock)

    # ------------------------------------------------------------------
    # Views & WS Snapshot Builders
    # ------------------------------------------------------------------

    async def get_god_fog_view(self, seat_id: str) -> ViewProjection:
        async with self._lock:
            self._require_seat(seat_id)
            return self._render_seat_view_locked(seat_id)

    async def build_ws_snapshot(
        self,
        *,
        role: str,
        seat_id: str | None = None,
        last_seq: int = 0,
    ) -> tuple[dict[str, Any], list[DomainEvent], list[dict[str, Any]]]:
        """Build `snapshot.full` payload plus missed events/thoughts after `last_seq`."""
        async with self._lock:
            all_events = self.event_log.read_events(self.match.match_id, since_seq=0)
            missed_raw = [ev for ev in all_events if ev.event_seq > last_seq] if last_seq > 0 else []

            match_summary = self.build_match_summary_locked()
            presences_raw = self.seat_manager.get_all_presences(self.match.match_id)

            if role == "god":
                god_view = self._render_god_view_locked()
                bookmarks = await self.store.list_bookmarks(self.match.match_id)
                full_presences = {
                    s.seat_id: (
                        presences_raw[s.seat_id].model_dump(mode="json")
                        if s.seat_id in presences_raw
                        else self._seat_presence_snapshot(s).model_dump(mode="json")
                    )
                    for s in self.match.seats
                }
                pending_for_god = (
                    VisibilityFilter.filter_pending_actions_for_viewer(
                        self.pending_actions,
                        self.match.current_phase.policy.pending_visibility,
                        "god",
                    )
                    if self.match.current_phase
                    else {}
                )
                self._compact_inner_thoughts_locked()
                bounded_thoughts = list(self.inner_thoughts)
                serialized_events = (
                    [self._serialize_snapshot_event_for_god(ev) for ev in all_events]
                    if last_seq == 0
                    else []
                )
                snapshot_payload: dict[str, Any] = {
                    "role": "god",
                    "match": match_summary,
                    "view": god_view.model_dump(mode="json"),
                    "mental_models": copy.deepcopy(self.mental_models),
                    "pending_actions": pending_for_god,
                    "thoughts": bounded_thoughts,
                    "inner_thoughts": bounded_thoughts,
                    "presence": full_presences,
                    "presences": full_presences,
                    "bookmarks": [b.model_dump(mode="json") for b in bookmarks],
                    "queued_interventions": [
                        q.model_dump(mode="json") for q in self.match.queued_interventions
                    ],
                    "cost_totals": self._compute_match_cost_totals(),
                    "events": serialized_events,
                    "last_event_seq": self.match.event_seq,
                }
                missed_thoughts = [
                    t for t in bounded_thoughts if int(t.get("event_seq", 0)) > last_seq
                ] if last_seq > 0 else []
                return snapshot_payload, missed_raw, missed_thoughts

            # role == "seat" (strictly isolated!)
            assert seat_id is not None
            seat_view = self._render_seat_view_locked(seat_id)
            visible_all = VisibilityFilter.filter_events(all_events, seat_id)
            visible_missed = VisibilityFilter.filter_events(missed_raw, seat_id)
            is_hidden = self._is_hidden_phase_locked()
            is_seat_turn = self._is_seat_turn_locked(seat_id)

            sanitized_presences: dict[str, dict[str, Any]] = {}
            for s in self.match.seats:
                p_state = s.presence_state
                raw_p = presences_raw.get(s.seat_id)
                thinking_since = raw_p.thinking_since_ms if raw_p is not None else None
                if is_hidden and s.seat_id != seat_id:
                    if p_state in _HIDDEN_MASKED_PRESENCE_STATES:
                        p_state = SeatPresenceState.READY
                    thinking_since = None
                sanitized_presences[s.seat_id] = {
                    "seat_id": s.seat_id,
                    "adapter_type": s.adapter_type.value,
                    "state": p_state.value,
                    "thinking_since_ms": thinking_since,
                    "stream_stage": "idle",
                    "stream_chars": 0,
                }

            turn_pkt = (
                self._build_turn_packet_locked(seat_id).model_dump(mode="json")
                if is_seat_turn
                else None
            )
            # Strip god-only fields & mask hidden-phase state from match_summary for seat viewers
            seat_match_summary = self.build_seat_match_summary_locked(seat_id, base_summary=match_summary)

            snapshot_payload = {
                "role": "seat",
                "seat_id": seat_id,
                "match": seat_match_summary,
                "view": seat_view.model_dump(mode="json"),
                "presence": sanitized_presences,
                "presences": sanitized_presences,
                "active_turn_packet": turn_pkt,
                "turn_packet": turn_pkt,
                "events": [ev.model_dump(mode="json") for ev in visible_all] if last_seq == 0 else [],
                "last_event_seq": self.match.event_seq,
            }
            return snapshot_payload, visible_missed, []

    def build_seat_match_summary_locked(
        self,
        seat_id: str,
        *,
        base_summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build a seat-isolated match summary (strips god-only config & masks HIDDEN phases)."""
        match_summary = base_summary if base_summary is not None else self.build_match_summary_locked()
        is_hidden = self._is_hidden_phase_locked()
        is_seat_turn = self._is_seat_turn_locked(seat_id)

        seat_match_summary = copy.deepcopy(
            {k: v for k, v in match_summary.items() if k != "queued_interventions"}
        )
        if isinstance(seat_match_summary.get("config"), dict):
            seat_match_summary["config"] = {
                k: v
                for k, v in seat_match_summary["config"].items()
                if k != "role_assignments"
            }
        if is_hidden:
            masked_state_values = {st.value for st in _HIDDEN_MASKED_PRESENCE_STATES}
            for s_info in seat_match_summary.get("seats", []):
                if (
                    s_info.get("seat_id") != seat_id
                    and s_info.get("presence_state") in masked_state_values
                ):
                    s_info["presence_state"] = SeatPresenceState.READY.value
            cur_phase_dict = seat_match_summary.get("current_phase")
            if isinstance(cur_phase_dict, dict):
                pol_dict = cur_phase_dict.get("policy")
                if isinstance(pol_dict, dict):
                    exp_list = pol_dict.get("expected_seats") or []
                    pol_dict["expected_seats"] = [seat_id] if seat_id in exp_list else []
                sub_list = cur_phase_dict.get("submitted_seats") or []
                cur_phase_dict["submitted_seats"] = [seat_id] if seat_id in sub_list else []
                if not is_seat_turn:
                    cur_phase_dict["phase_id"] = _HIDDEN_PHASE_ID
                    cur_phase_dict["phase_label"] = _HIDDEN_PHASE_LABEL
        return seat_match_summary

    async def get_match_summary_for_seat(self, seat_id: str) -> dict[str, Any]:
        async with self._lock:
            return self.build_seat_match_summary_locked(seat_id)

    def build_match_summary_locked(self) -> dict[str, Any]:
        return {
            "match_id": self.match.match_id,
            "game_id": self.match.game_id,
            "game_version": self.match.game_version,
            "title": self.match.title,
            "status": self.match.status.value,
            "seed": self.match.seed,
            "config": self.match.config,
            "seats": [s.to_public_info().model_dump(mode="json") for s in self.match.seats],
            "current_phase": (
                self.match.current_phase.model_dump(
                    mode="json",
                    exclude={"active_turn_tokens"},
                )
                if self.match.current_phase
                else None
            ),
            "turn_seq": self.match.turn_seq,
            "event_seq": self.match.event_seq,
            "limits": self.match.limits.model_dump(mode="json"),
            "queued_interventions": [
                q.model_dump(mode="json") for q in self.match.queued_interventions
            ],
            "outcome": self.match.outcome.model_dump(mode="json") if self.match.outcome else None,
            "parent_match_id": self.match.parent_match_id,
            "forked_from_seq": self.match.forked_from_seq,
            "created_at": self.match.created_at.isoformat(),
            "started_at": self.match.started_at.isoformat() if self.match.started_at else None,
            "finished_at": self.match.finished_at.isoformat() if self.match.finished_at else None,
        }

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    def _require_seat(self, seat_id: str) -> Seat:
        seat = self.match.get_seat(seat_id)
        if seat is None:
            raise SeatNotFoundError(seat_id, self.match.match_id)
        return seat

    def _is_hidden_phase_locked(self) -> bool:
        return bool(
            self.match.current_phase
            and self.match.current_phase.policy.pending_visibility == PendingVisibility.HIDDEN
        )

    def _is_seat_turn_locked(self, seat_id: str) -> bool:
        if self.match.status != MatchStatus.RUNNING:
            return False
        phase = self.match.current_phase
        if phase is None:
            return False
        return (
            seat_id in phase.policy.expected_seats
            and seat_id not in phase.submitted_seats
            and seat_id not in self.exited_seats
        )

    def _build_waiting_seats_locked(self, *, for_viewer: str = "god") -> list[WaitingSeatInfo]:
        if self.match.status == MatchStatus.LOBBY:
            return [
                WaitingSeatInfo(
                    seat_id=s.seat_id,
                    label=s.display_name,
                    state=s.presence_state,
                    elapsed_sec=0,
                )
                for s in self.match.seats
                if s.presence_state == SeatPresenceState.UNCLAIMED
            ]
        phase = self.match.current_phase
        if phase is None:
            return []
        if for_viewer != "god" and self._is_hidden_phase_locked():
            return []
        elapsed = int(max(0.0, time.monotonic() - self._window_opened_monotonic))
        waiting: list[WaitingSeatInfo] = []
        for sid in phase.policy.expected_seats:
            if sid in phase.submitted_seats:
                continue
            seat = self.match.get_seat(sid)
            if seat is None:
                continue
            waiting.append(
                WaitingSeatInfo(
                    seat_id=sid,
                    label=seat.display_name,
                    state=seat.presence_state,
                    elapsed_sec=elapsed,
                )
            )
        return waiting

    def _render_seat_view_locked(self, seat_id: str) -> ViewProjection:
        if not self.game_state:
            return ViewProjection(
                viewer=seat_id,
                game_id=self.match.game_id,
                round_no=0,
                phase_id="lobby",
                phase_label="Lobby",
                public_board={"match_status": self.match.status.value},
                private_state={},
            )
        raw = self.plugin.render_view(self.game_state, seat_id)
        return VisibilityFilter.sanitize_view_for_seat(raw, seat_id)

    def _render_god_view_locked(self) -> ViewProjection:
        if not self.game_state:
            return ViewProjection(
                viewer="god",
                game_id=self.match.game_id,
                round_no=0,
                phase_id="lobby",
                phase_label="Lobby",
                public_board={"match_status": self.match.status.value},
                private_state={},
            )
        raw = self.plugin.render_view(self.game_state, "god")
        return VisibilityFilter.sanitize_god_view(raw)

    def _build_turn_packet_locked(
        self,
        seat_id: str,
        *,
        since_seq: int | None = None,
        resync: bool = False,
    ) -> TurnPacket:
        seat = self._require_seat(seat_id)
        effective_since = 0 if resync else (since_seq if since_seq is not None else seat.last_acked_event_seq)
        raw_events = self.event_log.read_events(self.match.match_id, since_seq=effective_since)
        delta_events = VisibilityFilter.filter_events(raw_events, seat_id)
        phase = self.match.current_phase
        is_your_turn = self._is_seat_turn_locked(seat_id)
        turn_token = phase.active_turn_tokens.get(seat_id) if (is_your_turn and phase) else None
        legal_actions = (
            self.plugin.get_legal_actions(self.game_state, seat_id)
            if (is_your_turn and self.game_state)
            else []
        )
        include_role_card = bool(self.game_state) and (resync or not seat.role_card_acked)
        private_role_card = self.get_private_brief(seat_id) if include_role_card else None
        mask_hidden = self._is_hidden_phase_locked() and not is_your_turn

        return TurnPacket(
            match_id=self.match.match_id,
            seat_id=seat_id,
            match_status=self.match.status,
            round_no=phase.round_no if phase else 0,
            phase_id=_HIDDEN_PHASE_ID if mask_hidden else (phase.phase_id if phase else "lobby"),
            phase_label=(
                _HIDDEN_PHASE_LABEL if mask_hidden else (phase.phase_label if phase else "Lobby")
            ),
            turn_seq=self.match.turn_seq,
            window_id=phase.window_id if phase else "w_0000",
            turn_token=turn_token,
            turn_policy_mode=phase.policy.mode if phase else TurnMode.SIMULTANEOUS,
            is_your_turn=is_your_turn,
            waiting_for_seats=self._build_waiting_seats_locked(for_viewer=seat_id),
            cursor_seq=self.match.event_seq,
            delta_events=delta_events,
            view=self._render_seat_view_locked(seat_id),
            legal_actions=legal_actions,
            deadline_at=phase.deadline_at if phase else None,
            require_inner_thought=False,
            private_role_card=private_role_card,
            role_brief_seq=seat.role_brief_seq if include_role_card else None,
        )

    def _build_poll_response_locked(
        self,
        *,
        seat_id: str,
        since_seq: int | None = None,
        resync: bool = False,
        include_rules_static: str | None = None,
        accepted: bool | None = None,
        idempotent_replay: bool | None = None,
    ) -> SeatPollResponse:
        seat = self._require_seat(seat_id)
        phase = self.match.current_phase
        effective_since = 0 if resync else (since_seq if since_seq is not None else seat.last_acked_event_seq)
        raw_events = self.event_log.read_events(self.match.match_id, since_seq=effective_since)
        delta_events = VisibilityFilter.filter_events(raw_events, seat_id)
        waiting = self._build_waiting_seats_locked(for_viewer=seat_id)
        cursor = self.match.event_seq
        include_role_card = bool(self.game_state) and (resync or not seat.role_card_acked)
        private_role_card = self.get_private_brief(seat_id) if include_role_card else None
        is_seat_turn = self._is_seat_turn_locked(seat_id)
        mask_hidden = self._is_hidden_phase_locked() and not is_seat_turn

        base = dict(
            match_id=self.match.match_id,
            seat_id=seat_id,
            match_status=self.match.status,
            round_no=phase.round_no if phase else 0,
            phase_id=_HIDDEN_PHASE_ID if mask_hidden else (phase.phase_id if phase else "lobby"),
            phase_label=(
                _HIDDEN_PHASE_LABEL if mask_hidden else (phase.phase_label if phase else "Lobby")
            ),
            turn_seq=self.match.turn_seq,
            cursor_seq=cursor,
            waiting_for_seats=waiting,
            delta_events=delta_events,
            game_rules_static=include_rules_static,
            private_role_card=private_role_card,
            role_brief_seq=seat.role_brief_seq if include_role_card else None,
            accepted=accepted,
            idempotent_replay=idempotent_replay,
        )

        if self.match.status in (MatchStatus.FINISHED, MatchStatus.ABORTED):
            return SeatPollResponse(
                status=PollStatus.MATCH_ENDED,
                outcome=self.match.outcome,
                summary={
                    "match_status": self.match.status.value,
                    "reason": self.match.outcome.reason if self.match.outcome else "Match aborted.",
                },
                next_hint="Match has ended. Summarize briefly and stop calling tools.",
                **base,
            )

        if seat_id in self.exited_seats:
            return SeatPollResponse(
                status=PollStatus.ELIMINATED_EXIT,
                summary={"seat_id": seat_id, "reason": "Permanently exited from match."},
                next_hint="You have exited this match. Give a brief farewell and stop calling tools.",
                **base,
            )

        if self.match.status == MatchStatus.PAUSED:
            return SeatPollResponse(
                status=PollStatus.PAUSED,
                next_hint=f"Match is paused. Immediately call `wait --since-seq {cursor}`.",
                **base,
            )

        if self._is_seat_turn_locked(seat_id):
            pkt = self._build_turn_packet_locked(seat_id, since_seq=since_seq, resync=resync)
            return SeatPollResponse(
                status=PollStatus.YOUR_TURN,
                turn_packet=pkt,
                next_hint=f"It is your turn. Call `act` with turn_token={pkt.turn_token} and ack_seq={cursor}.",
                **base,
            )

        return SeatPollResponse(
            status=PollStatus.WAITING,
            next_hint=f"Still waiting for other players. Do NOT write analysis. Immediately call `wait --since-seq {cursor}`.",
            **base,
        )

    def _make_ctx(self, *, round_no: int, turn_seq: int) -> StepContext:
        return StepContext(
            match_id=self.match.match_id,
            round_no=round_no,
            turn_seq=turn_seq,
            rng=self.rng,
        )

    def _make_event(
        self,
        *,
        event_type: str,
        visibility: VisibilityScope,
        actor_seat_id: str | None = None,
        payload: dict[str, Any] | None = None,
        summary_text: str = "",
        round_no: int | None = None,
        phase_id: str | None = None,
        hidden_phase: bool | None = None,
    ) -> DomainEvent:
        self.match.event_seq += 1
        cur_phase = self.match.current_phase
        resolved_phase_id = (
            phase_id if phase_id is not None else (cur_phase.phase_id if cur_phase else "lobby")
        )
        resolved_hidden = (
            bool(hidden_phase) if hidden_phase is not None else self._is_hidden_phase_locked()
        )
        return DomainEvent(
            event_seq=self.match.event_seq,
            match_id=self.match.match_id,
            round_no=round_no if round_no is not None else (cur_phase.round_no if cur_phase else 0),
            phase_id=resolved_phase_id,
            turn_seq=self.match.turn_seq,
            timestamp=utc_now(),
            event_type=event_type,
            visibility=visibility,
            actor_seat_id=actor_seat_id,
            payload=dict(payload or {}),
            summary_text=summary_text,
            hidden_phase=resolved_hidden,
        )

    def _append_and_queue_events(
        self,
        events: list[DomainEvent],
        post_lock: list[PostLockFn],
    ) -> None:
        if not events:
            return
        self.event_log.append_events(self.match.match_id, events)
        captured = list(events)

        async def _broadcast(_evs: list[DomainEvent] = captured) -> None:
            await self.ws_hub.broadcast_events(self.match.match_id, _evs)

        post_lock.append(_broadcast)

    def _queue_match_state_changed(self, post_lock: list[PostLockFn], *, reason: str = "") -> None:
        cap_status = self.match.status
        cap_outcome = self.match.outcome
        cap_phase_obj = (
            self.match.current_phase.model_copy(deep=True)
            if self.match.current_phase is not None
            else None
        )
        cap_round = cap_phase_obj.round_no if cap_phase_obj else 0
        cap_phase = cap_phase_obj.phase_id if cap_phase_obj else "lobby"
        cap_turn = self.match.turn_seq
        cap_ev = self.match.event_seq
        cap_god_view = self._render_god_view_locked().model_dump(mode="json")

        async def _b() -> None:
            await self.ws_hub.broadcast_match_state_changed(
                self.match.match_id,
                status=cap_status,
                reason=reason,
                outcome=cap_outcome,
                round_no=cap_round,
                phase_id=cap_phase,
                turn_seq=cap_turn,
                event_seq=cap_ev,
                current_phase=cap_phase_obj,
                god_view=cap_god_view,
            )

        post_lock.append(_b)

    def _seat_presence_snapshot(self, seat: Seat) -> SeatPresenceSnapshot:
        existing = self.seat_manager.get_presence(self.match.match_id, seat.seat_id)
        if existing is not None:
            return existing.model_copy(update={"state": seat.presence_state})
        return SeatPresenceSnapshot(
            seat_id=seat.seat_id,
            adapter_type=seat.adapter_type,
            state=seat.presence_state,
            last_heartbeat_ms=_now_ms(),
        )

    def _compute_effective_timeout_sec(
        self,
        policy: Any,
        *,
        pending_seats: list[str] | None = None,
    ) -> int:
        seat_ids = list(pending_seats) if pending_seats is not None else list(policy.expected_seats or [])
        seats = [s for sid in seat_ids if (s := self.match.get_seat(sid)) is not None]
        # Pure human turns never time out (per 02 section 5.2)
        if seats and all(s.adapter_type == AdapterType.HUMAN_WEB for s in seats):
            return 0
        if policy.timeout_sec is not None:
            return int(policy.timeout_sec)
        configured = int(self.match.limits.default_turn_timeout_sec)
        if configured > 0:
            return configured
        # When default_turn_timeout_sec == 0 (unlimited for API / Human / RuleBot),
        # keep a finite safety cap on external CLI / MCP seats so hung processes cannot stall the match forever.
        if seats and any(s.adapter_type in (AdapterType.CLI, AdapterType.MCP) for s in seats):
            return max(0, int(self.match.limits.external_turn_timeout_sec))
        return 0

    def _schedule_turn_timer(self, expected_turn_seq: int, deadline_at: Any) -> None:
        self._cancel_timer()
        if deadline_at is None:
            return
        delay = max(0.05, (deadline_at - utc_now()).total_seconds())
        self._turn_timer_task = asyncio.create_task(
            self._turn_timer_watchdog(expected_turn_seq, delay)
        )

    def _cancel_timer(self) -> None:
        task = self._turn_timer_task
        self._turn_timer_task = None
        if task is None or task.done():
            return
        try:
            if task is asyncio.current_task():
                return
        except RuntimeError:
            pass
        task.cancel()

    async def _turn_timer_watchdog(self, expected_turn_seq: int, delay_sec: float) -> None:
        try:
            await asyncio.sleep(delay_sec)
        except asyncio.CancelledError:
            return
        post_lock: list[PostLockFn] = []
        auto_fallback_seats: list[str] = []
        try:
            async with self._lock:
                if self.match.status != MatchStatus.RUNNING or self.match.turn_seq != expected_turn_seq:
                    return
                phase = self.match.current_phase
                if phase is None:
                    return
                missing = [s for s in phase.policy.expected_seats if s not in phase.submitted_seats]
                if not missing:
                    return
                for sid in missing:
                    seat = self.match.get_seat(sid)
                    if seat is not None:
                        seat.stats.timeouts += 1
                        await self.store.save_seat(self.match.match_id, seat)
                if phase.policy.timeout_behavior == TimeoutBehavior.PAUSE_FOR_GOD:
                    await self._pause_locked(
                        f"Turn timeout reached for seats: {', '.join(missing)}.",
                        post_lock,
                    )
                else:
                    auto_fallback_seats = missing
        finally:
            if post_lock:
                await self._flush_post_lock(post_lock)
        for sid in auto_fallback_seats:
            try:
                await self.force_skip_seat(sid)
            except Exception as exc:
                logger.warning("Auto-fallback skip failed for %s: %s", sid, exc)

    @staticmethod
    def _serialize_snapshot_event_for_god(ev: DomainEvent) -> dict[str, Any]:
        """Serialize DomainEvent for `snapshot.full` without duplicating raw `reasoning_text`."""
        data = ev.model_dump(mode="json")
        if ev.event_type == "core.thought_recorded" and isinstance(data.get("payload"), dict):
            if "reasoning_text" in data["payload"]:
                payload = dict(data["payload"])
                payload.pop("reasoning_text", None)
                data["payload"] = payload
        return data

    def _retire_window_tokens(self, phase: PhaseState) -> None:
        for tok in phase.active_turn_tokens.values():
            self._retired_turn_tokens.add(tok)

    def _looks_like_stale_token(self, token: str) -> bool:
        if token in self._retired_turn_tokens:
            return True
        return token.startswith("tt_")

    def _find_god_card(self, card_id: str) -> GodCardSpec | None:
        for card in self.plugin.manifest.god_cards:
            if card.card_id == card_id:
                return card
        return None

    @staticmethod
    def _is_phase_allowed(card: GodCardSpec, phase_id: str) -> bool:
        return "*" in card.allowed_phases or phase_id in card.allowed_phases

    def _compute_match_cost_totals(self) -> dict[str, Any]:
        prompt_t = sum(s.stats.est_prompt_tokens for s in self.match.seats)
        comp_t = sum(s.stats.est_completion_tokens for s in self.match.seats)
        cached_t = sum(s.stats.cached_tokens for s in self.match.seats)
        reason_t = sum(s.stats.reasoning_tokens for s in self.match.seats)
        cost_usd = round(sum(s.stats.est_cost_usd for s in self.match.seats), 6)
        hit_rate = round((cached_t / prompt_t), 4) if prompt_t > 0 else 0.0
        return {
            "est_prompt_tokens": prompt_t,
            "est_completion_tokens": comp_t,
            "cached_tokens": cached_t,
            "reasoning_tokens": reason_t,
            "cache_hit_rate": hit_rate,
            "est_cost_usd": cost_usd,
        }

    @staticmethod
    async def _flush_post_lock(callbacks: list[PostLockFn]) -> None:
        for fn in callbacks:
            try:
                await fn()
            except Exception as exc:
                logger.exception("Error in MatchActor post-lock callback: %s", exc)
