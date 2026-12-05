"""Regression & integration tests for MatchActor and MatchManager core fixes.

Covers:
1. [MEDIUM #4] Auto-pause on consecutive invalid actions flushes `post_lock` outside
   `actor._lock` even though `submit_action` raises `IllegalGameMoveError` /
   `InvalidActionSchemaError`:
   - Emits `match.state_changed` (`status == "paused"`), `event.appended`
     (`core.match_paused`), and `seat.presence` (`state == "paused"`) over WebSocket.
   - Invokes `seat_manager.dispatch_match_paused` so waiting pull seats wake immediately
     with `PollStatus.PAUSED` (`"PAUSED"`), with `actor._lock` already released (no deadlock).
   - Still returns HTTP 422 invalid-action error to the submitting caller.
2. [MEDIUM #5] `MatchManager.get_actor` per-`match_id` `asyncio.Lock`:
   - Concurrent `asyncio.gather(mm.get_actor(mid), ...)` on cold cache instantiates,
     restores, and registers adapters for ONLY ONE `MatchActor` (`actor1 is actor2`).
   - Synchronizes safely with `delete_match` and `shutdown` without leaking `_actor_locks`.
3. [LOW #1] Bounded `inner_thoughts` (`reasoning_text`) in RAM & `snapshot.full` +
   safe eviction and reload of idle `FINISHED` / `ABORTED` actors in `MatchManager`:
   - Recording >50 huge 12,000-char `reasoning_text` thoughts keeps `snapshot.full` and
     in-memory `actor.inner_thoughts` bounded (full reasoning on latest N thoughts, short
     preview on older ones, all `inner_thought` summaries preserved, full 12k reasoning
     preserved in `events.jsonl` / `replay/timeline`).
   - Idle `FINISHED` / `ABORTED` actors with `ws_hub.connection_count(mid) == 0` are
     evicted cleanly (unregistering adapters), NEVER evicted while `LOBBY`/`RUNNING`/`PAUSED`
     or while `ws_hub.connection_count(mid) > 0`, and reload seamlessly via `get_actor(mid)`.
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

from server.adapters import create_prompt_generator, create_seat_manager
from server.api.ws_hub import WsHub
from server.app import create_app
from server.config import load_settings
from server.core.errors import (
    ErrorCode,
    IllegalGameMoveError,
    InvalidActionSchemaError,
    MatchNotFoundError,
)
from server.core.match_actor import MatchActor
from server.core.match_manager import MatchManager
from server.core.models import (
    ActionInput,
    ActionSpec,
    ActionSubmission,
    DomainEventDraft,
    GameOutcome,
    MatchLimits,
    MatchStatus,
    PendingVisibility,
    PhaseTransition,
    PollStatus,
    SeatPresenceState,
    TurnMode,
    TurnPolicy,
    ValidationResult,
    ViewProjection,
    VisibilityScope,
)
from server.core.plugin_api import GameManifest, StepContext, StepResult
from server.core.registry import PluginRegistry
from server.storage.event_log import EventLogStore
from server.storage.sqlite_store import SqliteStore


class _ActorFixesDummyPlugin:
    """Deterministic game-agnostic plugin for exercising invalid actions, many turns, and finish."""

    @property
    def manifest(self) -> GameManifest:
        return GameManifest(
            game_id="actor_fixes_dummy",
            name="Actor Fixes Dummy",
            version="1.0.0",
            description="Deterministic plugin for MatchActor/MatchManager regression tests",
            min_players=2,
            max_players=4,
            tags=["test"],
            factions=[{"id": "team_a", "label": "Team A"}],
            config_schema={},
            god_cards=[],
            ui_bundle_id="actor_fixes_dummy",
            supports_mental_model=True,
        )

    def validate_config(self, config: dict[str, Any], seat_count: int) -> dict[str, Any]:
        return dict(config)

    def render_rules_prompt(self, config: dict[str, Any], seat_briefs: list[dict[str, Any]] | None = None) -> str:
        return "DUMMY_RULES"

    def render_private_brief(self, state: dict[str, Any], seat_id: str) -> str:
        return f"BRIEF_{seat_id}"

    def init_state(self, seats: list[dict[str, Any]], config: dict[str, Any], ctx: StepContext) -> StepResult:
        mode = config.get("mode", "simultaneous")
        seat_ids = [s["seat_id"] for s in seats]
        return StepResult(
            state={
                "round": 1,
                "step": 0,
                "mode": mode,
                "seat_ids": seat_ids,
                "done": False,
            },
            events=[
                DomainEventDraft(
                    event_type="dummy.init",
                    visibility=VisibilityScope(scope="public"),
                    summary_text="Initialized",
                )
            ],
            next_phase=PhaseTransition(round_no=1, phase_id="main", phase_label="Main"),
        )

    def get_turn_policy(self, state: dict[str, Any]) -> TurnPolicy:
        if state["mode"] == "sequential":
            active_sid = state["seat_ids"][state["step"] % len(state["seat_ids"])]
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=[active_sid],
                pending_visibility=PendingVisibility.PUBLIC,
            )
        return TurnPolicy(
            mode=TurnMode.SIMULTANEOUS,
            expected_seats=list(state["seat_ids"]),
            pending_visibility=PendingVisibility.SUBMITTED_STATUS_ONLY,
        )

    def get_exited_seats(self, state: dict[str, Any]) -> list[str]:
        return []

    def get_legal_actions(self, state: dict[str, Any], seat_id: str) -> list[ActionSpec]:
        return [
            ActionSpec(
                action_type="play",
                label="Play",
                description="Submit move",
                params_schema={"type": "object"},
                examples=[{"move": "ok"}],
            )
        ]

    def validate_action(self, state: dict[str, Any], seat_id: str, action: ActionInput) -> ValidationResult:
        if action.action_type != "play":
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"Unknown action_type '{action.action_type}'",
                hint="Use action_type='play'",
            )
        if action.payload.get("move") == "illegal":
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                reason="Move 'illegal' is forbidden",
                hint="Use move='ok'",
            )
        return ValidationResult(ok=True)

    def default_action(self, state: dict[str, Any], seat_id: str) -> ActionInput:
        return ActionInput(action_type="play", payload={"move": "ok"})

    def apply_action(self, state: dict[str, Any], seat_id: str, action: ActionInput, ctx: StepContext) -> StepResult:
        st = copy.deepcopy(state)
        st["step"] += 1
        if st["step"] % len(st["seat_ids"]) == 0:
            st["round"] += 1
        if action.payload.get("finish"):
            st["done"] = True
            return StepResult(
                state=st,
                events=[],
                outcome=GameOutcome(
                    winner_seats=[seat_id],
                    winner_factions=["team_a"],
                    reason="Completed by finish action",
                ),
            )
        return StepResult(
            state=st,
            events=[],
            next_phase=PhaseTransition(round_no=st["round"], phase_id="main", phase_label="Main"),
        )

    def resolve_batch(self, state: dict[str, Any], actions: dict[str, ActionInput], ctx: StepContext) -> StepResult:
        st = copy.deepcopy(state)
        st["round"] += 1
        finish_requested = any(a.payload.get("finish") for a in actions.values())
        if finish_requested:
            st["done"] = True
            return StepResult(
                state=st,
                events=[],
                outcome=GameOutcome(
                    winner_seats=[st["seat_ids"][0]],
                    winner_factions=["team_a"],
                    reason="Batch finished",
                ),
            )
        return StepResult(
            state=st,
            events=[],
            next_phase=PhaseTransition(round_no=st["round"], phase_id="main", phase_label="Main"),
        )

    def advance_system_phase(self, state: dict[str, Any], ctx: StepContext) -> StepResult:
        return StepResult(state=state, events=[])

    def apply_god_card(self, state: dict[str, Any], card_id: str, params: dict[str, Any], ctx: StepContext) -> StepResult:
        return StepResult(state=state, events=[])

    def render_view(self, state: dict[str, Any], viewer: str) -> ViewProjection:
        return ViewProjection(
            viewer=viewer,
            game_id="actor_fixes_dummy",
            round_no=state["round"],
            phase_id="main",
            phase_label="Main",
            public_board={"round": state["round"], "step": state["step"]},
            private_state={"viewer": viewer},
        )

    def check_outcome(self, state: dict[str, Any]) -> GameOutcome | None:
        if state.get("done"):
            return GameOutcome(winner_seats=["seat_1"], winner_factions=["team_a"], reason="Done")
        return None


def _drain_ws_frames_until(ws: Any, predicate: Any, *, max_frames: int = 20) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    for _ in range(max_frames):
        frame = ws.receive_json()
        frames.append(frame)
        if predicate(frames):
            return frames
    return frames


# ---------------------------------------------------------------------------
# 1. [MEDIUM #4] Auto-pause on consecutive invalid actions flushes post_lock
# ---------------------------------------------------------------------------


def test_auto_pause_on_consecutive_invalid_moves_emits_ws_and_adapter_pause_over_http(tmp_path: Path):
    """HTTP E2E: reaching consecutive invalid limit returns 422 AND broadcasts WS + seat pause."""
    god_token = "gt_autopause_ws_test_0011223344556677"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.register(_ActorFixesDummyPlugin())
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    with TestClient(app) as client:
        cr = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "actor_fixes_dummy",
                "title": "Auto-Pause Notification Test",
                "seats": [
                    {"seat_id": "seat_1", "display_name": "Agent-1", "adapter_type": "cli"},
                    {"seat_id": "seat_2", "display_name": "Agent-2", "adapter_type": "cli"},
                ],
                "limits": {"max_consecutive_invalid_actions_cli": 2},
                "auto_start": True,
            },
        )
        assert cr.status_code == 200, cr.text
        match_id = cr.json()["match"]["match_id"]
        tok1 = cr.json()["seat_tokens"]["seat_1"]
        tok2 = cr.json()["seat_tokens"]["seat_2"]

        w1 = client.get(
            f"/api/v1/matches/{match_id}/seats/seat_1/wait?timeout=1",
            headers={"X-Seat-Token": tok1},
        ).json()
        assert w1["status"] == PollStatus.YOUR_TURN.value
        tt1 = w1["turn_packet"]["turn_token"]

        with (
            client.websocket_connect(f"/ws/matches/{match_id}?role=god&token={god_token}&last_seq=0") as ws_god,
            client.websocket_connect(f"/ws/matches/{match_id}?role=seat&token={tok2}&last_seq=0") as ws_seat2,
        ):
            assert ws_god.receive_json()["frame_type"] == "snapshot.full"
            assert ws_seat2.receive_json()["frame_type"] == "snapshot.full"

            # Invalid move #1 (below limit=2): returns 422 ERR_ILLEGAL_GAME_MOVE, match stays RUNNING
            bad1 = client.post(
                f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=0",
                headers={"X-Seat-Token": tok1},
                json={"turn_token": tt1, "action_type": "play", "payload": {"move": "illegal"}},
            )
            assert bad1.status_code == 422
            assert bad1.json()["error_code"] == ErrorCode.ERR_ILLEGAL_GAME_MOVE.value

            # Invalid move #2 (hits limit=2): MUST still return 422 ERR_ILLEGAL_GAME_MOVE to caller
            # AND flush `post_lock` (WS match.state_changed + core.match_paused + dispatch_match_paused)!
            bad2 = client.post(
                f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=0",
                headers={"X-Seat-Token": tok1},
                json={"turn_token": tt1, "action_type": "play", "payload": {"move": "illegal"}},
            )
            assert bad2.status_code == 422
            assert bad2.json()["error_code"] == ErrorCode.ERR_ILLEGAL_GAME_MOVE.value

            god_frames = _drain_ws_frames_until(
                ws_god,
                lambda fs: (
                    any(
                        f["frame_type"] == "match.state_changed"
                        and f["payload"].get("status") == "paused"
                        for f in fs
                    )
                    and any(
                        f["frame_type"] == "seat.presence"
                        and f["payload"].get("seat_id") == "seat_2"
                        and f["payload"].get("state") == "paused"
                        for f in fs
                    )
                ),
            )
            seat2_frames = _drain_ws_frames_until(
                ws_seat2,
                lambda fs: any(
                    f["frame_type"] == "match.state_changed"
                    and f["payload"].get("status") == "paused"
                    for f in fs
                ),
            )

            assert any(
                f["frame_type"] == "event.appended"
                and f["payload"]["event"]["event_type"] == "core.match_paused"
                for f in god_frames
            )
            assert any(
                f["frame_type"] == "match.state_changed"
                and f["payload"]["status"] == "paused"
                and "consecutive invalid actions" in f["payload"].get("reason", "")
                for f in god_frames
            )
            assert any(
                f["frame_type"] == "match.state_changed"
                and f["payload"]["status"] == "paused"
                for f in seat2_frames
            )

            # Seat 2 polling /wait immediately gets PAUSED (`PollStatus.PAUSED`)
            w2 = client.get(
                f"/api/v1/matches/{match_id}/seats/seat_2/wait?timeout=1",
                headers={"X-Seat-Token": tok2},
            )
            assert w2.status_code == 200
            assert w2.json()["status"] == PollStatus.PAUSED.value


async def test_auto_pause_flushes_outside_actor_lock_and_wakes_blocked_waiter(tmp_path: Path):
    """Async unit verification: `post_lock` runs OUTSIDE `actor._lock` and wakes blocked `wait_for_turn`."""
    settings = load_settings(data_dir=tmp_path / "data", god_token="gt_lock_order_0123456789abcdef")
    reg = PluginRegistry()
    reg.register(_ActorFixesDummyPlugin())
    store = SqliteStore(settings.db_path)
    await store.connect()
    try:
        event_log = EventLogStore(settings.matches_dir)
        ws_hub = WsHub()
        seat_manager = create_seat_manager(settings)
        prompt_gen = create_prompt_generator(settings)
        mm = MatchManager(
            registry=reg,
            store=store,
            event_log=event_log,
            seat_manager=seat_manager,
            ws_hub=ws_hub,
            settings=settings,
            prompt_generator=prompt_gen,
        )

        actor, _ = await mm.create_match(
            game_id="actor_fixes_dummy",
            seats_spec=[
                {"seat_id": "seat_1", "display_name": "S1", "adapter_type": "cli"},
                {"seat_id": "seat_2", "display_name": "S2", "adapter_type": "cli"},
            ],
            limits=MatchLimits(max_consecutive_invalid_actions_cli=1),
            auto_start=True,
        )
        mid = actor.match.match_id

        # Seat 1 submits valid simultaneous action so Seat 1 can block in wait_for_turn
        # while Seat 2 triggers InvalidActionSchemaError auto-pause!
        p1 = await actor.wait_for_turn("seat_1", timeout_sec=1)
        assert p1.status == PollStatus.YOUR_TURN
        await actor.submit_action(
            "seat_1",
            ActionSubmission(
                turn_token=p1.turn_packet.turn_token or "",
                ack_seq=p1.cursor_seq,
                action_type="play",
                payload={"move": "ok"},
            ),
        )

        # Start Seat 1 blocking in `wait_for_turn` (45s timeout) — it must wake immediately when paused!
        wait_task = asyncio.create_task(actor.wait_for_turn("seat_1", timeout_sec=30))
        await asyncio.sleep(0.05)
        assert not wait_task.done()

        # Spy on dispatch_match_paused and broadcast_match_state_changed to assert actor._lock is NOT held!
        lock_states_during_flush: list[bool] = []
        orig_dispatch_paused = seat_manager.dispatch_match_paused
        orig_broadcast_state = ws_hub.broadcast_match_state_changed

        async def _spy_dispatch_paused(match_id: str, reason: str = "") -> None:
            lock_states_during_flush.append(actor._lock.locked())
            await orig_dispatch_paused(match_id, reason)

        async def _spy_broadcast_state(match_id: str, **kwargs: Any) -> None:
            lock_states_during_flush.append(actor._lock.locked())
            await orig_broadcast_state(match_id, **kwargs)

        seat_manager.dispatch_match_paused = _spy_dispatch_paused  # type: ignore[method-assign]
        ws_hub.broadcast_match_state_changed = _spy_broadcast_state  # type: ignore[method-assign]

        p2 = await actor.wait_for_turn("seat_2", timeout_sec=1)
        assert p2.status == PollStatus.YOUR_TURN

        with pytest.raises(InvalidActionSchemaError):
            await actor.submit_action(
                "seat_2",
                ActionSubmission(
                    turn_token=p2.turn_packet.turn_token or "",
                    action_type="wrong_schema_type",
                    payload={},
                ),
            )

        assert actor.match.status == MatchStatus.PAUSED
        assert len(lock_states_during_flush) == 2
        assert all(locked is False for locked in lock_states_during_flush), (
            "post_lock callbacks MUST execute outside actor._lock!"
        )

        # Blocked waiter on seat_1 MUST wake up right away with PollStatus.PAUSED (not 30s timeout!)
        woken_resp = await asyncio.wait_for(wait_task, timeout=2.0)
        assert woken_resp.status == PollStatus.PAUSED
        assert seat_manager.get_presence(mid, "seat_2").state == SeatPresenceState.PAUSED

        await mm.shutdown()
    finally:
        await store.close()


# ---------------------------------------------------------------------------
# 2. [MEDIUM #5] MatchManager.get_actor concurrency lock & lifecycle races
# ---------------------------------------------------------------------------


async def test_match_manager_get_actor_concurrent_cold_load_single_instance(tmp_path: Path):
    """Concurrent `get_actor(mid)` calls on cold cache create & register ONLY ONE `MatchActor`."""
    settings = load_settings(data_dir=tmp_path / "data", god_token="gt_conc_actor_0123456789abcdef")
    reg = PluginRegistry()
    reg.register(_ActorFixesDummyPlugin())
    store = SqliteStore(settings.db_path)
    await store.connect()
    try:
        event_log = EventLogStore(settings.matches_dir)
        ws_hub = WsHub()
        seat_manager = create_seat_manager(settings)
        prompt_gen = create_prompt_generator(settings)
        mm = MatchManager(
            registry=reg,
            store=store,
            event_log=event_log,
            seat_manager=seat_manager,
            ws_hub=ws_hub,
            settings=settings,
            prompt_generator=prompt_gen,
        )

        created_actor, _ = await mm.create_match(
            game_id="actor_fixes_dummy",
            seats_spec=[
                {"seat_id": "seat_1", "display_name": "S1", "adapter_type": "cli"},
                {"seat_id": "seat_2", "display_name": "S2", "adapter_type": "cli"},
            ],
            auto_start=True,
        )
        mid = created_actor.match.match_id

        # Simulate cold cache (unload in-memory actor & adapters)
        await mm.unload_actor(mid)
        assert mid not in mm._actors
        assert mid not in mm._actor_locks

        # Count register_seat calls and force an async yield inside load_match to widen the race window
        register_calls = 0
        orig_register_seat = seat_manager.register_seat
        orig_load_match = store.load_match

        async def _counted_register_seat(*args: Any, **kwargs: Any) -> Any:
            nonlocal register_calls
            await asyncio.sleep(0.01)
            register_calls += 1
            return await orig_register_seat(*args, **kwargs)

        async def _slow_load_match(match_id: str) -> Any:
            await asyncio.sleep(0.02)
            return await orig_load_match(match_id)

        seat_manager.register_seat = _counted_register_seat  # type: ignore[method-assign]
        store.load_match = _slow_load_match  # type: ignore[method-assign]

        results = await asyncio.gather(*(mm.get_actor(mid) for _ in range(12)))
        first = results[0]
        assert all(a is first for a in results), "All concurrent callers must receive the exact same MatchActor!"
        assert register_calls == 2, f"Expected 2 seats registered once total, got {register_calls}"

        # Nonexistent match raises MatchNotFoundError and does NOT leak `_actor_locks`
        missing_results = await asyncio.gather(
            mm.get_actor("m_missing_1"),
            mm.get_actor("m_missing_1"),
            return_exceptions=True,
        )
        assert all(isinstance(exc, MatchNotFoundError) for exc in missing_results)
        assert "m_missing_1" not in mm._actor_locks

        # Concurrent delete_match vs get_actor never leaves zombie actor in `_actors`
        await mm.delete_match(mid)
        assert mid not in mm._actors
        assert mid not in mm._actor_locks
        with pytest.raises(MatchNotFoundError):
            await mm.get_actor(mid)

        await mm.shutdown()
    finally:
        await store.close()


# ---------------------------------------------------------------------------
# 3. [LOW #1] Bounded inner_thoughts reasoning_text & idle terminal eviction
# ---------------------------------------------------------------------------


def test_snapshot_full_bounds_huge_inner_thoughts_while_preserving_summaries_and_replay(tmp_path: Path):
    """60 x 12k-char `reasoning_text` thoughts stay bounded in RAM & `snapshot.full`, full on disk."""
    god_token = "gt_bounded_thoughts_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.register(_ActorFixesDummyPlugin())
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    with TestClient(app) as client:
        cr = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "actor_fixes_dummy",
                "title": "Bounded Thoughts Stress Match",
                "config": {"mode": "sequential"},
                "seats": [
                    {"seat_id": "seat_1", "display_name": "Reasoner-1", "adapter_type": "cli"},
                    {"seat_id": "seat_2", "display_name": "Reasoner-2", "adapter_type": "cli"},
                ],
                "auto_start": True,
            },
        )
        assert cr.status_code == 200, cr.text
        match_id = cr.json()["match"]["match_id"]

        actor: MatchActor = app.state.ctx.match_manager._actors[match_id]
        total_turns = 60
        huge_block = "思" * 11990  # ~12,000 chars per turn

        async def _submit_60_huge_thoughts() -> None:
            for i in range(total_turns):
                phase = actor.match.current_phase
                assert phase is not None
                sid = phase.policy.expected_seats[0]
                tt = phase.active_turn_tokens[sid]
                await actor.submit_action(
                    sid,
                    ActionSubmission(
                        turn_token=tt,
                        action_type="play",
                        payload={"move": "ok"},
                        inner_thought=f"INNER_SUMMARY_{i:03d}",
                    ),
                    client_meta={"reasoning_text": f"TRACE_{i:03d}_{huge_block}"},
                )

        client.portal.call(_submit_60_huge_thoughts)

        # 1. Inspect in-memory `actor.inner_thoughts`
        assert len(actor.inner_thoughts) == total_turns
        keep_full = MatchActor.MAX_FULL_REASONING_THOUGHTS
        preview_cap = MatchActor.OLDER_REASONING_PREVIEW_CHARS + 1

        for idx, entry in enumerate(actor.inner_thoughts):
            assert entry["inner_thought"] == f"INNER_SUMMARY_{idx:03d}"
            r_txt = entry["reasoning_text"]
            assert isinstance(r_txt, str)
            if idx < total_turns - keep_full:
                assert len(r_txt) <= preview_cap
                assert r_txt.startswith(f"TRACE_{idx:03d}_")
            else:
                assert len(r_txt) == 12000

        # 2. Inspect live God WebSocket `snapshot.full` payload & wire size
        with client.websocket_connect(f"/ws/matches/{match_id}?role=god&token={god_token}&last_seq=0") as ws_god:
            god_snap = ws_god.receive_json()
            assert god_snap["frame_type"] == "snapshot.full"
            snap_thoughts = god_snap["payload"]["inner_thoughts"]
            assert len(snap_thoughts) == total_turns
            assert [t["inner_thought"] for t in snap_thoughts] == [
                f"INNER_SUMMARY_{i:03d}" for i in range(total_turns)
            ]
            # Unbounded 60 x 12k UTF-8 Chinese thoughts across thoughts + inner_thoughts + events
            # previously exceeded 6.0 MB in JSON; bounded snapshot must stay compact!
            wire_json = json.dumps(god_snap, ensure_ascii=False)
            raw_unbounded_chars = total_turns * 12000
            assert len(wire_json) < raw_unbounded_chars, (
                f"snapshot.full wire chars ({len(wire_json)}) exceeded bounded threshold ({raw_unbounded_chars})"
            )
            # Verify `core.thought_recorded` events inside snapshot.full do not duplicate reasoning_text
            for ev in god_snap["payload"]["events"]:
                if ev["event_type"] == "core.thought_recorded":
                    assert "reasoning_text" not in ev["payload"]

        # 3. Verify full 12,000-char reasoning_text is STILL preserved on disk in `/replay/timeline`!
        tl = client.get(f"/api/v1/matches/{match_id}/replay/timeline", headers=god_headers).json()
        assert len(tl["inner_thoughts"]) == total_turns
        assert len(tl["inner_thoughts"][0]["reasoning_text"]) == 12000
        assert len(tl["inner_thoughts"][-1]["reasoning_text"]) == 12000


async def test_match_manager_evicts_idle_terminal_actors_safely_and_reloads_cleanly(tmp_path: Path):
    """Verify idle FINISHED/ABORTED actors evict safely, active/WS-watched actors never evict, and reload works."""
    settings = load_settings(data_dir=tmp_path / "data", god_token="gt_evict_reload_0123456789abcdef")
    reg = PluginRegistry()
    reg.register(_ActorFixesDummyPlugin())
    store = SqliteStore(settings.db_path)
    await store.connect()
    try:
        event_log = EventLogStore(settings.matches_dir)
        ws_hub = WsHub()
        seat_manager = create_seat_manager(settings)
        prompt_gen = create_prompt_generator(settings)
        mm = MatchManager(
            registry=reg,
            store=store,
            event_log=event_log,
            seat_manager=seat_manager,
            ws_hub=ws_hub,
            settings=settings,
            prompt_generator=prompt_gen,
            max_idle_terminal_actors=2,
            idle_terminal_ttl_sec=300.0,
        )

        async def _make_finished_match(title: str) -> MatchActor:
            act, _ = await mm.create_match(
                game_id="actor_fixes_dummy",
                title=title,
                config={"mode": "sequential"},
                seats_spec=[
                    {"seat_id": "seat_1", "display_name": "S1", "adapter_type": "cli"},
                    {"seat_id": "seat_2", "display_name": "S2", "adapter_type": "cli"},
                ],
                auto_start=True,
            )
            phase = act.match.current_phase
            assert phase is not None
            sid = phase.policy.expected_seats[0]
            await act.submit_action(
                sid,
                ActionSubmission(
                    turn_token=phase.active_turn_tokens[sid],
                    action_type="play",
                    payload={"move": "ok", "finish": True},
                    inner_thought=f"Finishing {title}",
                ),
            )
            assert act.match.status == MatchStatus.FINISHED
            return act

        # Create active matches in LOBBY, RUNNING, PAUSED -> MUST NEVER be evicted!
        lobby_actor, _ = await mm.create_match(
            game_id="actor_fixes_dummy",
            title="Stay Lobby",
            seats_spec=[
                {"seat_id": "seat_1", "display_name": "S1", "adapter_type": "cli"},
                {"seat_id": "seat_2", "display_name": "S2", "adapter_type": "cli"},
            ],
            auto_start=False,
        )
        running_actor, _ = await mm.create_match(
            game_id="actor_fixes_dummy",
            title="Stay Running",
            seats_spec=[
                {"seat_id": "seat_1", "display_name": "S1", "adapter_type": "cli"},
                {"seat_id": "seat_2", "display_name": "S2", "adapter_type": "cli"},
            ],
            auto_start=True,
        )
        paused_actor, _ = await mm.create_match(
            game_id="actor_fixes_dummy",
            title="Stay Paused",
            seats_spec=[
                {"seat_id": "seat_1", "display_name": "S1", "adapter_type": "cli"},
                {"seat_id": "seat_2", "display_name": "S2", "adapter_type": "cli"},
            ],
            auto_start=True,
        )
        await paused_actor.pause("hold")

        # Create a FINISHED match that has an active WS spectator -> MUST NOT be evicted while watched!
        watched_fin = await _make_finished_match("Watched Finished")
        fake_ws_client = ws_hub.register(MagicMock(), watched_fin.match.match_id, role="god")
        assert ws_hub.connection_count(watched_fin.match.match_id) == 1

        # Create 3 idle terminal matches (2 FINISHED + 1 ABORTED) -> exceeds max_idle_terminal_actors=2!
        fin_1 = await _make_finished_match("Idle Finished 1")
        fin_1_summary_before = fin_1.build_match_summary_locked()
        fin_2 = await _make_finished_match("Idle Finished 2")
        aborted_3, _ = await mm.create_match(
            game_id="actor_fixes_dummy",
            title="Idle Aborted 3",
            seats_spec=[
                {"seat_id": "seat_1", "display_name": "S1", "adapter_type": "cli"},
                {"seat_id": "seat_2", "display_name": "S2", "adapter_type": "cli"},
            ],
            auto_start=True,
        )
        await aborted_3.abort("aborted test")

        # Trigger list_matches sweep -> oldest idle terminal (`fin_1`) MUST be evicted!
        await mm.list_matches()
        assert fin_1.match.match_id not in mm._actors
        assert fin_1.match.match_id not in mm._actor_locks
        assert seat_manager.get_adapter(fin_1.match.match_id, "seat_1") is None

        # Active LOBBY / RUNNING / PAUSED and WS-watched FINISHED MUST still be in `_actors`!
        assert lobby_actor.match.match_id in mm._actors
        assert running_actor.match.match_id in mm._actors
        assert paused_actor.match.match_id in mm._actors
        assert watched_fin.match.match_id in mm._actors

        # Even aggressive sweep (`max_retained=0`) MUST NOT evict LOBBY, RUNNING, PAUSED, or WS-watched!
        await mm.evict_idle_actors(max_retained=0)
        assert lobby_actor.match.match_id in mm._actors
        assert running_actor.match.match_id in mm._actors
        assert paused_actor.match.match_id in mm._actors
        assert watched_fin.match.match_id in mm._actors
        assert fin_2.match.match_id not in mm._actors
        assert aborted_3.match.match_id not in mm._actors

        # Once WS spectator disconnects from `watched_fin`, `max_retained=0` evicts it cleanly!
        ws_hub.unregister(fake_ws_client)
        assert ws_hub.connection_count(watched_fin.match.match_id) == 0
        evicted_now = await mm.evict_idle_actors(max_retained=0)
        assert watched_fin.match.match_id in evicted_now
        assert watched_fin.match.match_id not in mm._actors

        # Reloading evicted `fin_1` via `get_actor` restores identical summary, outcome, turn_seq & thoughts!
        reloaded_fin_1 = await mm.get_actor(fin_1.match.match_id)
        assert reloaded_fin_1 is not fin_1
        assert reloaded_fin_1.match.status == MatchStatus.FINISHED
        reloaded_summary = reloaded_fin_1.build_match_summary_locked()
        for key in (
            "match_id",
            "game_id",
            "title",
            "status",
            "seed",
            "config",
            "current_phase",
            "turn_seq",
            "event_seq",
            "outcome",
            "created_at",
            "started_at",
            "finished_at",
        ):
            assert reloaded_summary[key] == fin_1_summary_before[key]
        assert [s["stats"] for s in reloaded_summary["seats"]] == [
            s["stats"] for s in fin_1_summary_before["seats"]
        ]
        assert any("Finishing Idle Finished 1" in t["inner_thought"] for t in reloaded_fin_1.inner_thoughts)

        await mm.shutdown()
    finally:
        await store.close()


# ---------------------------------------------------------------------------
# 4. API-hosted adapter error on start/resume never cancels SQLite save_match
#    or drops `match.state_changed(paused)`, and idempotent pause self-heals WS
# ---------------------------------------------------------------------------


def test_api_hosted_missing_key_resume_repause_no_rollback_and_idempotent_pause(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Regression: resuming a match whose api_hosted seats immediately fail with ERR_UNAUTHORIZED
    must NOT double-dispatch on_turn_open, must NOT cancel `_pause_locked -> save_match()`,
    must keep SQLite + events.jsonl + WS `match.state_changed` strictly in sync, and an
    idempotent POST /god/pause while already paused must re-emit `match.state_changed(paused)`
    without duplicating `core.match_paused` events.
    """
    import sqlite3

    monkeypatch.delenv("TABLEZERO_MISSING_KEY_REGRESSION_TEST", raising=False)
    god_token = "gt_resume_repause_race_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.register(_ActorFixesDummyPlugin())
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    def _read_db_status_and_seq(match_id: str) -> tuple[str, int]:
        conn = sqlite3.connect(settings.db_path)
        try:
            row = conn.execute(
                "SELECT status, last_event_seq FROM matches WHERE match_id = ?",
                (match_id,),
            ).fetchone()
            assert row is not None
            return str(row[0]), int(row[1])
        finally:
            conn.close()

    def _read_jsonl_events(match_id: str) -> list[Any]:
        return EventLogStore(settings.matches_dir).read_events(match_id, since_seq=0)

    with TestClient(app) as client:
        cr = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "actor_fixes_dummy",
                "title": "API Resume Re-Pause Race Regression",
                "seats": [
                    {
                        "seat_id": "seat_1",
                        "display_name": "GPT",
                        "adapter_type": "api_hosted",
                        "api_profile": {
                            "provider": "openai",
                            "model": "gpt-test",
                            "base_url": "https://example.invalid/v1",
                            "api_key_ref": "env:TABLEZERO_MISSING_KEY_REGRESSION_TEST",
                        },
                    },
                    {
                        "seat_id": "seat_2",
                        "display_name": "Qwen",
                        "adapter_type": "api_hosted",
                        "api_profile": {
                            "provider": "openai",
                            "model": "qwen-test",
                            "base_url": "https://example.invalid/v1",
                            "api_key_ref": "env:TABLEZERO_MISSING_KEY_REGRESSION_TEST",
                        },
                    },
                ],
                "auto_start": False,
            },
        )
        assert cr.status_code == 200, cr.text
        match_id = cr.json()["match"]["match_id"]

        with client.websocket_connect(
            f"/ws/matches/{match_id}?role=god&token={god_token}&last_seq=0"
        ) as ws_god:
            assert ws_god.receive_json()["frame_type"] == "snapshot.full"

            # 1. Start match -> missing API key triggers immediate ERR_UNAUTHORIZED auto-pause
            st = client.post(f"/api/v1/matches/{match_id}/start", headers=god_headers)
            assert st.status_code == 200, st.text

            start_frames = _drain_ws_frames_until(
                ws_god,
                lambda fs: any(
                    f["frame_type"] == "match.state_changed"
                    and f["payload"].get("status") == "paused"
                    for f in fs
                ),
            )
            assert any(
                f["frame_type"] == "event.appended"
                and f["payload"]["event"]["event_type"] == "core.match_paused"
                for f in start_frames
            )

            events_after_start = _read_jsonl_events(match_id)
            paused_count_after_start = sum(
                1 for e in events_after_start if e.event_type == "core.match_paused"
            )
            assert paused_count_after_start == 1
            db_status, db_seq = _read_db_status_and_seq(match_id)
            assert db_status == "paused"
            assert db_seq == events_after_start[-1].event_seq

            # 2. Resume match -> must re-pause cleanly without double-dispatch cancellation!
            res = client.post(f"/api/v1/matches/{match_id}/god/resume", headers=god_headers)
            assert res.status_code == 200, res.text

            resume_frames = _drain_ws_frames_until(
                ws_god,
                lambda fs: (
                    any(
                        f["frame_type"] == "match.state_changed"
                        and f["payload"].get("status") == "running"
                        for f in fs
                    )
                    and any(
                        f["frame_type"] == "match.state_changed"
                        and f["payload"].get("status") == "paused"
                        for f in fs
                    )
                ),
            )
            state_statuses = [
                f["payload"].get("status")
                for f in resume_frames
                if f["frame_type"] == "match.state_changed"
            ]
            assert state_statuses[0] == "running"
            assert state_statuses[-1] == "paused"

            events_after_resume = _read_jsonl_events(match_id)
            paused_count_after_resume = sum(
                1 for e in events_after_resume if e.event_type == "core.match_paused"
            )
            assert paused_count_after_resume == 2
            db_status2, db_seq2 = _read_db_status_and_seq(match_id)
            assert db_status2 == "paused"
            assert db_seq2 == events_after_resume[-1].event_seq

            # 3. Idempotent pause while already paused -> re-broadcasts paused state, no duplicate event
            p2 = client.post(
                f"/api/v1/matches/{match_id}/god/pause",
                headers=god_headers,
                json={"reason": "god"},
            )
            assert p2.status_code == 200, p2.text
            assert p2.json()["match"]["status"] == "paused"

            idempotent_frames = _drain_ws_frames_until(
                ws_god,
                lambda fs: any(
                    f["frame_type"] == "match.state_changed"
                    and f["payload"].get("status") == "paused"
                    and f["payload"].get("reason") == "already_paused"
                    for f in fs
                ),
            )
            assert any(
                f["frame_type"] == "match.state_changed"
                and f["payload"].get("status") == "paused"
                for f in idempotent_frames
            )
            events_after_idempotent = _read_jsonl_events(match_id)
            assert len(events_after_idempotent) == len(events_after_resume)
