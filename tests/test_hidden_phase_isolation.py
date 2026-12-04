"""Regression tests for generic `PendingVisibility.HIDDEN` phase isolation & Werewolf Night 1 secrecy.

Reproduces and prevents the real playtest leak from match `m_20261204_4c3ff9` where
night `core.phase_changed`, `core.seat_submitted`, `waiting_for_seats`, `render_view`,
WS `snapshot.full` / `turn.opened` / `seat.presence` / `match.state_changed` frames
leaked night actors' `seat_id`s and active night sub-phases to sleeping seats.
"""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.api.ws_hub import WsHub
from server.app import create_app
from server.config import load_settings
from server.core.models import (
    ActionInput,
    AdapterType,
    MatchStatus,
    PendingVisibility,
    PhaseState,
    SeatPresenceSnapshot,
    SeatPresenceState,
    TurnMode,
    TurnPolicy,
    utc_now,
)
from server.core.plugin_api import StepContext
from server.core.registry import PluginRegistry
from server.games.werewolf import WerewolfPlugin

REPO_ROOT = Path(__file__).resolve().parent.parent

HIDDEN_NIGHT_PHASES = (
    "night_wolf_discuss",
    "night_wolf_kill",
    "night_guard",
    "night_seer",
    "night_witch",
)


def _ctx(seed: int = 2026, round_no: int = 1, turn_seq: int = 1) -> StepContext:
    return StepContext(match_id="m_hidden_test", round_no=round_no, turn_seq=turn_seq, rng=random.Random(seed))


def _make_seats(n: int) -> list[dict[str, Any]]:
    return [
        {"seat_id": f"seat_{i}", "display_name": f"圆桌{i}号", "avatar_color": "#D97757"}
        for i in range(1, n + 1)
    ]


class _FakeWebSocket:
    """In-memory WebSocket double for direct unit tests on `WsHub`."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_json(self, data: dict[str, Any]) -> None:
        self.frames.append(data)


def _drain_ws_frames(ws: Any) -> list[dict[str, Any]]:
    """Deterministically drain all queued WS frames using the server's ping/pong barrier."""
    ws.send_json({"type": "ping"})
    collected: list[dict[str, Any]] = []
    while True:
        frame = ws.receive_json()
        if frame.get("frame_type") == "pong" or frame.get("type") == "pong":
            break
        collected.append(frame)
    return collected


# ---------------------------------------------------------------------------
# 1. Werewolf Plugin Unit Tests: PendingVisibility.HIDDEN & Night View Masking
# ---------------------------------------------------------------------------


def test_werewolf_all_night_phases_use_hidden_visibility_and_mask_sleeping_views() -> None:
    plugin = WerewolfPlugin()
    roles = {
        "seat_1": "werewolf",
        "seat_2": "werewolf",
        "seat_3": "villager",
        "seat_4": "villager",
        "seat_5": "guard",
        "seat_6": "seer",
        "seat_7": "witch",
    }
    st = plugin.init_state(
        _make_seats(7),
        {"role_assignments": roles, "sheriff_mode": "off", "enable_post_game_chat": False},
        _ctx(1),
    ).state

    def _assert_night_phase_masking(state: dict[str, Any], expected_phase: str, acting_seats: list[str]) -> None:
        assert state["phase_id"] == expected_phase
        assert state["time_of_day"] == "night"
        policy = plugin.get_turn_policy(state)
        assert policy.pending_visibility == PendingVisibility.HIDDEN
        assert policy.expected_seats == acting_seats

        # God keeps full unmasked phase details
        god_v = plugin.render_view(state, "god")
        assert god_v.phase_id == expected_phase
        assert god_v.public_board["phase_id"] == expected_phase
        assert god_v.phase_label != "暗夜降临（请闭眼）"

        # Acting seats keep real phase_id & phase_label
        for actor_sid in acting_seats:
            av = plugin.render_view(state, actor_sid)
            assert av.phase_id == expected_phase
            assert av.public_board["phase_id"] == expected_phase

        # Sleeping seats see masked "night" / "暗夜降临（请闭眼）" and empty speaking state
        for sid in state["seat_order"]:
            if sid in acting_seats:
                continue
            sv = plugin.render_view(state, sid)
            assert sv.phase_id == "night"
            assert sv.phase_label == "暗夜降临（请闭眼）"
            assert sv.public_board["phase_id"] == "night"
            assert sv.public_board["phase_label"] == "暗夜降临（请闭眼）"
            assert sv.public_board["speaking_order"] == []
            assert sv.public_board["current_speaker"] is None

    # 1. night_wolf_discuss (wolf 1, then wolf 2)
    _assert_night_phase_masking(st, "night_wolf_discuss", ["seat_1"])
    st = plugin.apply_action(
        st,
        "seat_1",
        ActionInput(action_type="wolf_discuss", payload={"message": "刀4号", "suggest_target": "seat_4"}),
        _ctx(2),
    ).state
    _assert_night_phase_masking(st, "night_wolf_discuss", ["seat_2"])
    st = plugin.apply_action(
        st,
        "seat_2",
        ActionInput(action_type="wolf_discuss", payload={"message": "同意", "suggest_target": "seat_4"}),
        _ctx(3),
    ).state

    # 2. night_wolf_kill
    _assert_night_phase_masking(st, "night_wolf_kill", ["seat_1", "seat_2"])
    st = plugin.resolve_batch(
        st,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": "seat_4"}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": "seat_4"}),
        },
        _ctx(4),
    ).state

    # 3. night_guard
    _assert_night_phase_masking(st, "night_guard", ["seat_5"])
    st = plugin.resolve_batch(
        st,
        {"seat_5": ActionInput(action_type="guard_protect", payload={"target": None})},
        _ctx(5),
    ).state

    # 4. night_seer
    _assert_night_phase_masking(st, "night_seer", ["seat_6"])
    st = plugin.resolve_batch(
        st,
        {"seat_6": ActionInput(action_type="seer_check", payload={"target": "seat_3"})},
        _ctx(6),
    ).state

    # 5. night_witch
    _assert_night_phase_masking(st, "night_witch", ["seat_7"])


# ---------------------------------------------------------------------------
# 2. WsHub Direct Unit Tests: Hidden-Phase Frame Sanitization
# ---------------------------------------------------------------------------


async def test_ws_hub_hidden_phase_broadcast_sanitization_and_backward_compat() -> None:
    hub = WsHub()
    ws_god = _FakeWebSocket()
    ws_actor = _FakeWebSocket()
    ws_sleeper = _FakeWebSocket()

    hub.register(ws_god, "m1", role="god")  # type: ignore[arg-type]
    hub.register(ws_actor, "m1", role="seat", seat_id="seat_1")  # type: ignore[arg-type]
    hub.register(ws_sleeper, "m1", role="seat", seat_id="seat_3")  # type: ignore[arg-type]

    # 1. broadcast_turn_opened with PendingVisibility.HIDDEN (and string "hidden")
    for vis in (PendingVisibility.HIDDEN, "hidden"):
        await hub.broadcast_turn_opened(
            "m1",
            round_no=1,
            phase_id="night_wolf_kill",
            phase_label="暗夜 · 狼人落刀",
            turn_seq=3,
            window_id="w_0003",
            expected_seats=["seat_1", "seat_2"],
            turn_policy_mode="simultaneous",
            pending_visibility=vis,
        )
        god_p = ws_god.frames[-1]["payload"]
        actor_p = ws_actor.frames[-1]["payload"]
        sleeper_p = ws_sleeper.frames[-1]["payload"]

        assert god_p["phase_id"] == "night_wolf_kill"
        assert god_p["expected_seats"] == ["seat_1", "seat_2"]

        assert actor_p["phase_id"] == "night_wolf_kill"
        assert actor_p["expected_seats"] == ["seat_1"]
        assert actor_p["is_your_turn"] is True

        assert sleeper_p["phase_id"] == "hidden_phase"
        assert sleeper_p["phase_label"] == "暗夜/隐蔽阶段（请等待）"
        assert sleeper_p["expected_seats"] == []
        assert sleeper_p["is_your_turn"] is False

    # 2. broadcast_seat_presence with hide_active_from_seats=True masks active states for other seats
    for active_state in (
        SeatPresenceState.WAITING_ACTION,
        SeatPresenceState.THINKING,
        SeatPresenceState.SUBMITTED,
    ):
        snap = SeatPresenceSnapshot(
            seat_id="seat_1",
            adapter_type=AdapterType.CLI,
            state=active_state,
            thinking_since_ms=1700000000000,
            last_heartbeat_ms=1700000000100,
        )
        await hub.broadcast_seat_presence(
            "m1",
            snap,
            submitted_seats=["seat_1", "seat_2"],
            hide_active_from_seats=True,
        )
        god_p = ws_god.frames[-1]["payload"]
        actor_p = ws_actor.frames[-1]["payload"]
        sleeper_p = ws_sleeper.frames[-1]["payload"]

        assert god_p["state"] == active_state.value
        assert god_p["thinking_since_ms"] == 1700000000000
        assert god_p["submitted_seats"] == ["seat_1", "seat_2"]

        # Own seat sees its own state, but NOT other seats in submitted_seats
        assert actor_p["state"] == active_state.value
        assert actor_p["submitted_seats"] == ["seat_1"]

        # Other seats see READY, thinking_since_ms=None, and no submitted_seats leak
        assert sleeper_p["state"] == SeatPresenceState.READY.value
        assert sleeper_p["presence_state"] == SeatPresenceState.READY.value
        assert sleeper_p["thinking_since_ms"] is None
        assert not sleeper_p.get("submitted_seats")

    # Non-active states (e.g. ELIMINATED) stay preserved even when hide_active_from_seats=True
    elim_snap = SeatPresenceSnapshot(
        seat_id="seat_2",
        adapter_type=AdapterType.CLI,
        state=SeatPresenceState.ELIMINATED,
    )
    await hub.broadcast_seat_presence("m1", elim_snap, hide_active_from_seats=True)
    assert ws_sleeper.frames[-1]["payload"]["state"] == SeatPresenceState.ELIMINATED.value

    # Default backward-compatible broadcast_seat_presence (hide_active_from_seats=False) stays unmasked
    pub_snap = SeatPresenceSnapshot(
        seat_id="seat_1",
        adapter_type=AdapterType.CLI,
        state=SeatPresenceState.THINKING,
        thinking_since_ms=1700000000555,
    )
    await hub.broadcast_seat_presence("m1", pub_snap, submitted_seats=["seat_1"])
    assert ws_sleeper.frames[-1]["payload"]["state"] == SeatPresenceState.THINKING.value
    assert ws_sleeper.frames[-1]["payload"]["thinking_since_ms"] == 1700000000555
    assert ws_sleeper.frames[-1]["payload"]["submitted_seats"] == ["seat_1"]

    # 3. broadcast_match_state_changed sanitizes hidden current_phase for seat clients
    hidden_phase = PhaseState(
        round_no=1,
        phase_id="night_seer",
        phase_label="暗夜 · 预言家查验",
        window_id="w_0004",
        policy=TurnPolicy(
            mode=TurnMode.SIMULTANEOUS,
            expected_seats=["seat_5"],
            pending_visibility=PendingVisibility.HIDDEN,
        ),
        opened_at=utc_now(),
        submitted_seats=["seat_5"],
    )
    await hub.broadcast_match_state_changed(
        "m1",
        status=MatchStatus.RUNNING,
        reason="resumed",
        round_no=1,
        phase_id="night_seer",
        turn_seq=4,
        event_seq=12,
        current_phase=hidden_phase,
    )
    assert ws_god.frames[-1]["payload"]["phase_id"] == "night_seer"
    assert ws_god.frames[-1]["payload"]["current_phase"]["policy"]["expected_seats"] == ["seat_5"]
    assert ws_sleeper.frames[-1]["payload"]["phase_id"] == "hidden_phase"
    assert ws_sleeper.frames[-1]["payload"]["current_phase"]["phase_id"] == "hidden_phase"
    assert ws_sleeper.frames[-1]["payload"]["current_phase"]["policy"]["expected_seats"] == []
    assert ws_sleeper.frames[-1]["payload"]["current_phase"]["submitted_seats"] == []


# ---------------------------------------------------------------------------
# 3. Full 6p Werewolf E2E Night 1 -> Dawn -> Day 1 Isolation (REST + WS + Replay)
# ---------------------------------------------------------------------------


def test_werewolf_6p_night1_hidden_phase_isolation_rest_ws_and_replay(tmp_path: Path) -> None:
    god_token = "gt_hidden_isolation_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    roles = {
        "seat_1": "werewolf",
        "seat_2": "werewolf",
        "seat_3": "villager",
        "seat_4": "villager",
        "seat_5": "seer",
        "seat_6": "witch",
    }
    night_actor_sids = ("seat_1", "seat_2", "seat_5", "seat_6")
    wolf_and_witch_sids = ("seat_1", "seat_2", "seat_6")

    def _assert_no_night_phase_names(blob: str, *, allow: tuple[str, ...] = ()) -> None:
        for p in HIDDEN_NIGHT_PHASES:
            if p not in allow:
                assert p not in blob, f"Leaked hidden phase_id {p!r} in: {blob}"

    def _assert_events_clean_for_sleeper(
        events: list[dict[str, Any]],
        *,
        forbidden_seats: tuple[str, ...],
        allow_phases: tuple[str, ...] = (),
    ) -> None:
        for ev in events:
            assert ev["event_type"] != "core.seat_submitted", f"Leaked core.seat_submitted: {ev}"
            assert ev["event_type"] != "core.phase_changed", f"Leaked core.phase_changed: {ev}"
            blob = json.dumps(ev, ensure_ascii=False)
            _assert_no_night_phase_names(blob, allow=allow_phases)
            for sid in forbidden_seats:
                assert sid not in blob, f"Leaked night actor {sid!r} in event: {ev}"

    with TestClient(app) as client:
        # Create match in LOBBY first so we can attach live WS clients BEFORE start_match!
        cr = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "werewolf",
                "title": "暗夜隔离回归审计局",
                "seed": 20261204,
                "config": {
                    "preset_id": "6p_classic",
                    "role_assignments": roles,
                    "sheriff_mode": "off",
                    "enable_post_game_chat": False,
                },
                "seats": [
                    {"seat_id": f"seat_{i}", "display_name": f"圆桌{i}号", "adapter_type": "cli"}
                    for i in range(1, 7)
                ],
                "auto_start": False,
            },
        )
        assert cr.status_code == 200, cr.text
        match_id = cr.json()["match"]["match_id"]
        tokens: dict[str, str] = cr.json()["seat_tokens"]

        def _status(sid: str, since_seq: int | None = None) -> dict[str, Any]:
            qs = f"?since_seq={since_seq}" if since_seq is not None else ""
            r = client.get(
                f"/api/v1/matches/{match_id}/seats/{sid}/status{qs}",
                headers={"X-Seat-Token": tokens[sid]},
            )
            assert r.status_code == 200, r.text
            return r.json()

        def _wait(sid: str, since_seq: int | None = None) -> dict[str, Any]:
            qs = f"?timeout=1&since_seq={since_seq}" if since_seq is not None else "?timeout=1"
            r = client.get(
                f"/api/v1/matches/{match_id}/seats/{sid}/wait{qs}",
                headers={"X-Seat-Token": tokens[sid]},
            )
            assert r.status_code == 200, r.text
            return r.json()

        def _act(sid: str, action_type: str, payload: dict[str, Any], thought: str = "") -> dict[str, Any]:
            w = _wait(sid)
            assert w["status"] == "YOUR_TURN", f"Expected YOUR_TURN for {sid}, got {w}"
            r = client.post(
                f"/api/v1/matches/{match_id}/seats/{sid}/actions?wait_next=0",
                headers={"X-Seat-Token": tokens[sid]},
                json={
                    "turn_token": w["turn_packet"]["turn_token"],
                    "ack_seq": w["cursor_seq"],
                    "action_type": action_type,
                    "payload": payload,
                    "inner_thought": thought,
                },
            )
            assert r.status_code == 200, r.text
            return w

        def _assert_villager_snapshot_and_poll_isolated(label: str) -> None:
            # 1. REST status & wait for sleeping Villager (seat_3)
            for poll_label, resp in [("status", _status("seat_3", since_seq=0)), ("wait", _wait("seat_3", since_seq=0))]:
                assert resp["status"] == "WAITING", f"[{label}/{poll_label}] unexpected status {resp}"
                assert resp["phase_id"] == "hidden_phase", f"[{label}/{poll_label}] leaked phase_id: {resp['phase_id']}"
                assert resp["phase_label"] == "暗夜/隐蔽阶段（请等待）"
                assert resp["waiting_for_seats"] == [], f"[{label}/{poll_label}] leaked waiting_for_seats: {resp['waiting_for_seats']}"
                _assert_events_clean_for_sleeper(resp["delta_events"], forbidden_seats=night_actor_sids)
                _assert_no_night_phase_names(json.dumps(resp, ensure_ascii=False))

            # 2. Stale-token TurnPacket for sleeping Villager (seat_3) must ALSO mask hidden phase & waiting_for_seats
            stale_r = client.post(
                f"/api/v1/matches/{match_id}/seats/seat_3/actions?wait_next=0",
                headers={"X-Seat-Token": tokens["seat_3"]},
                json={"turn_token": "tt_stale_probe_0001", "action_type": "day_speak", "payload": {"speech": "probe"}},
            )
            assert stale_r.status_code == 409
            stale_pkt = stale_r.json()["turn_packet"]
            assert stale_pkt["phase_id"] == "hidden_phase"
            assert stale_pkt["phase_label"] == "暗夜/隐蔽阶段（请等待）"
            assert stale_pkt["waiting_for_seats"] == []
            assert stale_pkt["view"]["phase_id"] == "night"
            assert stale_pkt["view"]["phase_label"] == "暗夜降临（请闭眼）"
            assert stale_pkt["view"]["public_board"]["phase_id"] == "night"
            assert stale_pkt["view"]["public_board"]["speaking_order"] == []
            assert stale_pkt["view"]["public_board"]["current_speaker"] is None
            _assert_events_clean_for_sleeper(stale_pkt["delta_events"], forbidden_seats=night_actor_sids)
            _assert_no_night_phase_names(json.dumps(stale_pkt, ensure_ascii=False))

            # 3. Fresh WS snapshot.full for sleeping Villager (seat_3)
            with client.websocket_connect(
                f"/ws/matches/{match_id}?role=seat&token={tokens['seat_3']}&last_seq=0"
            ) as ws_probe:
                snap = ws_probe.receive_json()
                assert snap["frame_type"] == "snapshot.full"
                p = snap["payload"]
                assert p["view"]["phase_id"] == "night"
                assert p["view"]["phase_label"] == "暗夜降临（请闭眼）"
                assert p["view"]["public_board"]["phase_id"] == "night"
                assert p["turn_packet"] is None
                cur_phase = p["match"]["current_phase"]
                assert cur_phase["phase_id"] == "hidden_phase"
                assert cur_phase["phase_label"] == "暗夜/隐蔽阶段（请等待）"
                assert cur_phase["policy"]["expected_seats"] == []
                assert cur_phase["submitted_seats"] == []
                assert "role_assignments" not in p["match"]["config"]

                for other_sid in ("seat_1", "seat_2", "seat_4", "seat_5", "seat_6"):
                    pr = p["presences"][other_sid]
                    assert pr["state"] not in {"waiting_action", "thinking", "submitted"}, (
                        f"[{label}] leaked presence state for {other_sid}: {pr}"
                    )
                    assert pr["thinking_since_ms"] is None
                for seat_info in p["match"]["seats"]:
                    if seat_info["seat_id"] != "seat_3":
                        assert seat_info["presence_state"] not in {"waiting_action", "thinking", "submitted"}, (
                            f"[{label}] leaked match.seats presence_state: {seat_info}"
                        )
                _assert_events_clean_for_sleeper(p["events"], forbidden_seats=night_actor_sids)
                _assert_no_night_phase_names(json.dumps(snap, ensure_ascii=False))

            # 4. REST GET /api/v1/matches/{match_id} authenticated as sleeping Villager (seat_3)
            r_match_seat = client.get(
                f"/api/v1/matches/{match_id}",
                headers={"X-Seat-Token": tokens["seat_3"]},
            )
            assert r_match_seat.status_code == 200, r_match_seat.text
            seat_match_obj = r_match_seat.json()["match"]
            assert "role_assignments" not in seat_match_obj["config"]
            assert "queued_interventions" not in seat_match_obj
            assert seat_match_obj["current_phase"]["phase_id"] == "hidden_phase"
            assert seat_match_obj["current_phase"]["policy"]["expected_seats"] == []
            assert seat_match_obj["current_phase"]["submitted_seats"] == []
            for s_info in seat_match_obj["seats"]:
                if s_info["seat_id"] != "seat_3":
                    assert s_info["presence_state"] not in {"waiting_action", "thinking", "submitted"}
            _assert_no_night_phase_names(json.dumps(seat_match_obj, ensure_ascii=False))

        # Open persistent live WS connections for Villager (seat_3) and God BEFORE starting match!
        villager_night_frames: list[dict[str, Any]] = []
        god_all_frames: list[dict[str, Any]] = []

        with (
            client.websocket_connect(f"/ws/matches/{match_id}?role=seat&token={tokens['seat_3']}&last_seq=0") as ws_v,
            client.websocket_connect(f"/ws/matches/{match_id}?role=god&token={god_token}&last_seq=0") as ws_g,
        ):
            assert ws_v.receive_json()["frame_type"] == "snapshot.full"
            assert ws_g.receive_json()["frame_type"] == "snapshot.full"

            # Start match -> enters Round 1 night_wolf_discuss (seat_1)
            start_r = client.post(f"/api/v1/matches/{match_id}/start", headers=god_headers)
            assert start_r.status_code == 200, start_r.text
            villager_night_frames.extend(_drain_ws_frames(ws_v))
            god_all_frames.extend(_drain_ws_frames(ws_g))

            # Check Villager & Seer during night_wolf_discuss (wolf 1)
            _assert_villager_snapshot_and_poll_isolated("night_wolf_discuss_1")
            seer_before = _status("seat_5", since_seq=0)
            assert seer_before["status"] == "WAITING"
            assert seer_before["phase_id"] == "hidden_phase"
            assert seer_before["waiting_for_seats"] == []
            _assert_events_clean_for_sleeper(seer_before["delta_events"], forbidden_seats=wolf_and_witch_sids)

            # Wolf 1 & Wolf 2 secret discussion
            _act(
                "seat_1",
                "wolf_discuss",
                {"message": "今晚刀4号平民试水", "suggest_target": "seat_4"},
                thought="狼1密谋刀4号",
            )
            villager_night_frames.extend(_drain_ws_frames(ws_v))
            god_all_frames.extend(_drain_ws_frames(ws_g))
            _assert_villager_snapshot_and_poll_isolated("night_wolf_discuss_2")

            _act(
                "seat_2",
                "wolf_discuss",
                {"message": "同意集中落刀4号", "suggest_target": "seat_4"},
                thought="狼2同意刀4号",
            )
            villager_night_frames.extend(_drain_ws_frames(ws_v))
            god_all_frames.extend(_drain_ws_frames(ws_g))

            # Night 1 Wolf Kill (simultaneous): Wolf 1 submits FIRST; verify mid-barrier isolation!
            _act("seat_1", "wolf_kill", {"target": "seat_4"}, thought="落刀4号")
            villager_night_frames.extend(_drain_ws_frames(ws_v))
            god_all_frames.extend(_drain_ws_frames(ws_g))
            _assert_villager_snapshot_and_poll_isolated("night_wolf_kill_mid_barrier")

            # Wolf 2 finishes wolf_kill -> transitions to night_seer (seat_5)
            _act("seat_2", "wolf_kill", {"target": "seat_4"}, thought="跟刀4号")
            villager_night_frames.extend(_drain_ws_frames(ws_v))
            god_all_frames.extend(_drain_ws_frames(ws_g))
            _assert_villager_snapshot_and_poll_isolated("night_seer")

            # Seer (seat_5) wakes up: inspect Seer's TurnPacket & delta_events BEFORE submitting!
            seer_turn_resp = _act("seat_5", "seer_check", {"target": "seat_3"}, thought="首夜验3号")
            assert seer_turn_resp["phase_id"] == "night_seer"
            assert seer_turn_resp["waiting_for_seats"] == []
            assert seer_turn_resp["turn_packet"]["phase_id"] == "night_seer"
            assert seer_turn_resp["turn_packet"]["waiting_for_seats"] == []
            _assert_events_clean_for_sleeper(
                seer_turn_resp["delta_events"],
                forbidden_seats=wolf_and_witch_sids,
            )
            _assert_events_clean_for_sleeper(
                seer_turn_resp["turn_packet"]["delta_events"],
                forbidden_seats=wolf_and_witch_sids,
            )
            villager_night_frames.extend(_drain_ws_frames(ws_v))
            god_all_frames.extend(_drain_ws_frames(ws_g))

            # Now in night_witch (seat_6): capture mid-night seq for Replay audit, AND test pause + resume!
            witch_phase_seq = client.get(
                f"/api/v1/matches/{match_id}",
                headers=god_headers,
            ).json()["match"]["event_seq"]

            _assert_villager_snapshot_and_poll_isolated("night_witch")

            # Pause & Resume during hidden night_witch must NOT leak night_witch or seat_6!
            assert client.post(f"/api/v1/matches/{match_id}/god/pause", headers=god_headers).status_code == 200
            villager_night_frames.extend(_drain_ws_frames(ws_v))
            god_all_frames.extend(_drain_ws_frames(ws_g))
            assert client.post(f"/api/v1/matches/{match_id}/god/resume", headers=god_headers).status_code == 200
            villager_night_frames.extend(_drain_ws_frames(ws_v))
            god_all_frames.extend(_drain_ws_frames(ws_g))

            # Verify Seer AFTER acting (while Witch is awake) has ZERO wolf/witch leaks
            seer_during_witch = _status("seat_5", since_seq=0)
            assert seer_during_witch["status"] == "WAITING"
            assert seer_during_witch["phase_id"] == "hidden_phase"
            assert seer_during_witch["waiting_for_seats"] == []
            _assert_events_clean_for_sleeper(
                seer_during_witch["delta_events"],
                forbidden_seats=wolf_and_witch_sids,
                allow_phases=("night_seer",),
            )
            assert any(e["event_type"] == "werewolf.seer_result" for e in seer_during_witch["delta_events"])

            # Audit EVERY live WS frame pushed to sleeping Villager during the entire Night 1!
            assert len(villager_night_frames) > 0
            for frame in villager_night_frames:
                ftype = frame["frame_type"]
                payload = frame["payload"]
                assert ftype not in ("thought.emitted", "seat.thinking_progress", "cost.updated")
                if ftype == "event.appended":
                    ev = payload["event"]
                    _assert_events_clean_for_sleeper([ev], forbidden_seats=night_actor_sids)
                elif ftype == "turn.opened":
                    assert payload["phase_id"] == "hidden_phase", f"Leaked turn.opened phase_id: {payload}"
                    assert payload["phase_label"] == "暗夜/隐蔽阶段（请等待）"
                    assert payload["expected_seats"] == [], f"Leaked turn.opened expected_seats: {payload}"
                    assert payload["is_your_turn"] is False
                    if "view" in payload and payload["view"] is not None:
                        assert payload["view"]["phase_id"] == "night"
                        assert payload["view"]["phase_label"] == "暗夜降临（请闭眼）"
                    _assert_no_night_phase_names(json.dumps(payload, ensure_ascii=False))
                elif ftype == "seat.presence":
                    if payload["seat_id"] != "seat_3":
                        assert payload["state"] not in {"waiting_action", "thinking", "submitted"}, (
                            f"Leaked seat.presence state during night: {payload}"
                        )
                        assert payload["presence_state"] not in {"waiting_action", "thinking", "submitted"}
                        assert payload["thinking_since_ms"] is None
                        assert not payload.get("submitted_seats"), f"Leaked submitted_seats: {payload}"
                elif ftype == "match.state_changed":
                    assert payload["phase_id"] == "hidden_phase", f"Leaked match.state_changed phase_id: {payload}"
                    cp = payload.get("current_phase")
                    if cp is not None:
                        assert cp["phase_id"] == "hidden_phase"
                        assert cp["policy"]["expected_seats"] == []
                        assert cp["submitted_seats"] == []
                    _assert_no_night_phase_names(json.dumps(payload, ensure_ascii=False))

            # Witch saves seat_4 -> Dawn (peaceful night!) -> Day 1 day_speech
            witch_turn_resp = _act(
                "seat_6",
                "witch_act",
                {"action": "save", "target": "seat_4"},
                thought="首夜银水救4号",
            )
            assert witch_turn_resp["phase_id"] == "night_witch"
            _assert_events_clean_for_sleeper(
                witch_turn_resp["delta_events"],
                forbidden_seats=("seat_1", "seat_2", "seat_5"),
            )
            villager_day_frames = _drain_ws_frames(ws_v)
            god_all_frames.extend(_drain_ws_frames(ws_g))

        # --- Verify Day 1 Transition & Post-Night Delta Events ---
        v_day = _status("seat_3", since_seq=0)
        assert v_day["phase_id"] == "day_speech"
        day_phase_changed = [
            e for e in v_day["delta_events"] if e["event_type"] == "core.phase_changed"
        ]
        # Villager ONLY ever sees Day 1's `day_speech` phase_changed — ZERO night phase_changed!
        assert len(day_phase_changed) == 1
        assert day_phase_changed[0]["phase_id"] == "day_speech"

        pre_day_v_events = [
            e for e in v_day["delta_events"] if e["event_seq"] < day_phase_changed[0]["event_seq"]
        ]
        _assert_events_clean_for_sleeper(pre_day_v_events, forbidden_seats=night_actor_sids)
        assert any(e["event_type"] == "werewolf.dawn_announced" and e["payload"]["peaceful"] for e in pre_day_v_events)
        assert all(e["event_type"] != "core.seat_submitted" for e in v_day["delta_events"])
        _assert_no_night_phase_names(json.dumps(v_day["delta_events"], ensure_ascii=False))
        # Live WS also delivered Day 1 dawn & day_speech cleanly
        assert any(
            f["frame_type"] == "turn.opened" and f["payload"]["phase_id"] == "day_speech"
            for f in villager_day_frames
        )

        # Seer's delta_events after Night 1 (all events before Day 1 `day_speech` phase_changed)
        seer_after = _status("seat_5", since_seq=0)
        assert seer_after["phase_id"] == "day_speech"
        seer_day_pc = [e for e in seer_after["delta_events"] if e["event_type"] == "core.phase_changed"]
        assert len(seer_day_pc) == 1 and seer_day_pc[0]["phase_id"] == "day_speech"
        pre_day_seer_events = [
            e for e in seer_after["delta_events"] if e["event_seq"] < seer_day_pc[0]["event_seq"]
        ]
        _assert_events_clean_for_sleeper(
            pre_day_seer_events,
            forbidden_seats=wolf_and_witch_sids,
            allow_phases=("night_seer",),
        )
        assert any(
            e["event_type"] == "werewolf.seer_result"
            and e["payload"]["target"] == "seat_3"
            and e["payload"]["result"] == "good"
            for e in pre_day_seer_events
        )
        assert all(e["event_type"] != "core.seat_submitted" for e in seer_after["delta_events"])

        # --- Verify God WS, God View, & Replay Keep 100% Full Night Observability ---
        god_events_ws = [
            f["payload"]["event"] for f in god_all_frames if f["frame_type"] == "event.appended"
        ]
        god_phase_changes = [e for e in god_events_ws if e["event_type"] == "core.phase_changed"]
        god_phase_ids = [e["payload"]["phase_id"] for e in god_phase_changes]
        assert god_phase_ids == [
            "night_wolf_discuss",
            "night_wolf_discuss",
            "night_wolf_kill",
            "night_seer",
            "night_witch",
            "day_speech",
        ]
        assert god_phase_changes[0]["payload"]["turn_policy"]["expected_seats"] == ["seat_1"]
        assert god_phase_changes[1]["payload"]["turn_policy"]["expected_seats"] == ["seat_2"]
        assert god_phase_changes[2]["payload"]["turn_policy"]["expected_seats"] == ["seat_1", "seat_2"]
        assert god_phase_changes[3]["payload"]["turn_policy"]["expected_seats"] == ["seat_5"]
        assert god_phase_changes[4]["payload"]["turn_policy"]["expected_seats"] == ["seat_6"]

        god_submitted_sids = [
            e["payload"]["seat_id"] for e in god_events_ws if e["event_type"] == "core.seat_submitted"
        ]
        assert god_submitted_sids == ["seat_1", "seat_2", "seat_1", "seat_2", "seat_5", "seat_6"]
        assert len([e for e in god_events_ws if e["event_type"] == "werewolf.wolf_chat"]) == 2
        assert any(e["event_type"] == "werewolf.wolf_kill_locked" for e in god_events_ws)
        assert any(e["event_type"] == "werewolf.seer_result" for e in god_events_ws)
        assert any(e["event_type"] == "werewolf.witch_acted" for e in god_events_ws)

        god_turn_opened_phases = [
            f["payload"]["phase_id"] for f in god_all_frames if f["frame_type"] == "turn.opened"
        ]
        assert god_turn_opened_phases == [
            "night_wolf_discuss",
            "night_wolf_discuss",
            "night_wolf_kill",
            "night_seer",
            "night_witch",
            "day_speech",
        ]

        # Replay timeline & mid-night snapshot
        tl = client.get(f"/api/v1/matches/{match_id}/replay/timeline", headers=god_headers).json()
        tl_phase_ids = [
            e["payload"]["phase_id"] for e in tl["events"] if e["event_type"] == "core.phase_changed"
        ]
        assert tl_phase_ids == god_phase_ids
        # Public events emitted during hidden phases MUST preserve their REAL phase_id for God & Replay!
        assert all(e["phase_id"] != "hidden_phase" for e in tl["events"]), (
            f"Replay timeline leaked sentinel hidden_phase: {[e for e in tl['events'] if e['phase_id'] == 'hidden_phase']}"
        )
        assert all(e["phase_id"] != "hidden_phase" for e in god_events_ws)
        tl_paused = [e for e in tl["events"] if e["event_type"] == "core.match_paused"]
        tl_resumed = [e for e in tl["events"] if e["event_type"] == "core.match_resumed"]
        assert tl_paused and tl_paused[0]["phase_id"] == "night_witch"
        assert tl_resumed and tl_resumed[0]["phase_id"] == "night_witch"
        tl_night_start = [e for e in tl["events"] if e["event_type"] == "werewolf.night_started"]
        assert tl_night_start and tl_night_start[0]["phase_id"] == "night_wolf_discuss"
        # Meanwhile Villager's view of those same public events still projects phase_id == "hidden_phase"!
        v_paused = [e for e in v_day["delta_events"] if e["event_type"] == "core.match_paused"]
        assert v_paused and v_paused[0]["phase_id"] == "hidden_phase"
        tl_submitted = [
            e["payload"]["seat_id"] for e in tl["events"] if e["event_type"] == "core.seat_submitted"
        ]
        assert tl_submitted == ["seat_1", "seat_2", "seat_1", "seat_2", "seat_5", "seat_6"]
        assert len([e for e in tl["events"] if e["event_type"] == "werewolf.wolf_chat"]) == 2

        god_night_snap = client.get(
            f"/api/v1/matches/{match_id}/replay/snapshot?event_seq={witch_phase_seq}&viewer=god",
            headers=god_headers,
        ).json()
        assert god_night_snap["view"]["phase_id"] == "night_witch"
        assert god_night_snap["view"]["private_state"]["night_intentions"]["wolf_target"] == "seat_4"
        assert len(god_night_snap["view"]["private_state"]["wolf_chat"]) == 2

        seat_night_snap = client.get(
            f"/api/v1/matches/{match_id}/replay/snapshot?event_seq={witch_phase_seq}&viewer=seat_3",
            headers=god_headers,
        ).json()
        assert seat_night_snap["view"]["phase_id"] == "night"
        assert seat_night_snap["view"]["phase_label"] == "暗夜降临（请闭眼）"


# ---------------------------------------------------------------------------
# 4. Architectural Red-Line Audit: Zero Game-Specific Coupling in server/core/
# ---------------------------------------------------------------------------


def test_core_has_zero_game_specific_identifiers() -> None:
    forbidden = [
        r"\bwerewolf\b",
        r"\bspace_impostor\b",
        r"\bnight_wolf\b",
        r"\bnight_seer\b",
        r"\bnight_witch\b",
        r"\bnight_guard\b",
        r"\bwolf_discuss\b",
        r"\bwolf_kill\b",
    ]
    core_dir = REPO_ROOT / "server" / "core"
    for py_file in core_dir.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        for pat in forbidden:
            assert re.search(pat, text) is None, f"Game-specific term {pat} leaked into {py_file}"
