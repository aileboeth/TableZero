"""Crash recovery, safe PAUSED freeze, active_turn_tokens preservation,
turn_receipts idempotency, anti-tamper 409 ERR_ALREADY_SUBMITTED, and JSONL tail repair tests.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import load_settings
from server.core.models import MatchStatus, PollStatus
from server.core.registry import PluginRegistry


def test_crash_restart_safe_freeze_active_tokens_idempotency_and_anti_tamper(tmp_path: Path):
    data_dir = tmp_path / "data"
    god_token = "gt_crash_recovery_test_0123456789abcdef"

    # =========================================================================
    # Phase 1: Start Server Instance #1, open simultaneous round, partial submit
    # =========================================================================
    settings1 = load_settings(data_dir=data_dir, god_token=god_token)
    reg1 = PluginRegistry()
    reg1.discover()
    app1 = create_app(settings=settings1, registry=reg1)
    god_headers = {"X-God-Token": god_token}

    with TestClient(app1) as client1:
        r = client1.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "space_impostor",
                "title": "Crash Recovery Stress Test",
                "seed": 777,
                "config": {"preset_id": "compact_4p"},
                "seats": [
                    {"seat_id": f"seat_{i}", "display_name": f"Model-{i}", "adapter_type": "cli"}
                    for i in range(1, 5)
                ],
                "auto_start": True,
            },
        )
        assert r.status_code == 200, r.text
        created = r.json()
        match_id = created["match"]["match_id"]
        tokens: dict[str, str] = created["seat_tokens"]

        # Every seat fetches its active turn_token BEFORE crash (simulating slow-thinking models mid-thought)
        pre_crash_packets = {}
        for sid in ["seat_1", "seat_2", "seat_3", "seat_4"]:
            wp = client1.get(
                f"/api/v1/matches/{match_id}/seats/{sid}/wait?timeout=1",
                headers={"X-Seat-Token": tokens[sid]},
            )
            assert wp.status_code == 200
            body = wp.json()
            assert body["status"] == PollStatus.YOUR_TURN.value
            pre_crash_packets[sid] = body

        # Seat 1 submits its action BEFORE the crash; Seats 2, 3, 4 are still "thinking"
        s1_tt = pre_crash_packets["seat_1"]["turn_packet"]["turn_token"]
        s1_ack = pre_crash_packets["seat_1"]["cursor_seq"]
        s1_payload = {"move_mode": "walk", "move_to": "medbay", "room_action": "idle"}

        sub1 = client1.post(
            f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=0",
            headers={"X-Seat-Token": tokens["seat_1"]},
            json={
                "turn_token": s1_tt,
                "ack_seq": s1_ack,
                "action_type": "action_turn",
                "payload": s1_payload,
                "inner_thought": "先去医疗室探测情况，希望服务器不会中途断电！",
                "mental_model": {"suspicion_map": {"seat_2": 45}},
            },
        )
        assert sub1.status_code == 200
        assert sub1.json()["accepted"] is True
        assert sub1.json()["idempotent_replay"] is False
        pre_turn_seq = sub1.json()["turn_seq"]

    # =========================================================================
    # Simulate Power Loss: append a corrupted half-written trailing JSONL line
    # =========================================================================
    events_file = data_dir / "matches" / match_id / "events.jsonl"
    assert events_file.is_file()
    with events_file.open("ab") as fh:
        fh.write(b'{"record_type": "event", "event_seq": 9999, "corrupted_half_line": ')

    # =========================================================================
    # Phase 2: Boot Fresh Server Instance #2 on the SAME data_dir
    # =========================================================================
    settings2 = load_settings(data_dir=data_dir, god_token=god_token)
    reg2 = PluginRegistry()
    reg2.discover()
    app2 = create_app(settings=settings2, registry=reg2)

    with TestClient(app2) as client2:
        # 1. Torn JSONL tail MUST have been cleanly truncated/repaired on startup
        for raw_line in events_file.read_text(encoding="utf-8").splitlines():
            if raw_line.strip():
                parsed = json.loads(raw_line)
                assert parsed.get("event_seq") != 9999

        # 2. Match MUST be safely frozen in PAUSED state on restart (no timeout casualties!)
        m_resp = client2.get(f"/api/v1/matches/{match_id}", headers=god_headers)
        assert m_resp.status_code == 200
        match_after = m_resp.json()["match"]
        assert match_after["status"] == MatchStatus.PAUSED.value
        for s in match_after["seats"]:
            assert s["presence_state"] == "paused"

        # 3. While PAUSED: active POST /actions -> 423 ERR_MATCH_PAUSED; GET /wait -> 200 PAUSED
        s2_tt = pre_crash_packets["seat_2"]["turn_packet"]["turn_token"]
        r_paused_act = client2.post(
            f"/api/v1/matches/{match_id}/seats/seat_2/actions?wait_next=0",
            headers={"X-Seat-Token": tokens["seat_2"]},
            json={
                "turn_token": s2_tt,
                "action_type": "action_turn",
                "payload": {"move_mode": "stay", "move_to": "cafeteria", "room_action": "idle"},
            },
        )
        assert r_paused_act.status_code == 423
        assert r_paused_act.json()["error_code"] == "ERR_MATCH_PAUSED"

        r_paused_wait = client2.get(
            f"/api/v1/matches/{match_id}/seats/seat_2/wait?timeout=1",
            headers={"X-Seat-Token": tokens["seat_2"]},
        )
        assert r_paused_wait.status_code == 200
        assert r_paused_wait.json()["status"] == PollStatus.PAUSED.value

        # 4. God clicks Resume
        res_resp = client2.post(f"/api/v1/matches/{match_id}/god/resume", headers=god_headers)
        assert res_resp.status_code == 200
        assert res_resp.json()["match"]["status"] == MatchStatus.RUNNING.value

        # 5. Seat 1 replays IDENTICAL payload with pre-crash turn_token -> 200 idempotent_replay=True
        replay_ok = client2.post(
            f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=0",
            headers={"X-Seat-Token": tokens["seat_1"]},
            json={
                "turn_token": s1_tt,
                "action_type": "action_turn",
                "payload": s1_payload,
            },
        )
        assert replay_ok.status_code == 200, replay_ok.text
        assert replay_ok.json()["accepted"] is True
        assert replay_ok.json()["idempotent_replay"] is True
        assert replay_ok.json()["turn_seq"] == pre_turn_seq

        # 6. Seat 1 attempts to REGRET / TAMPER with same turn_token but DIFFERENT payload -> 409 ERR_ALREADY_SUBMITTED
        tamper = client2.post(
            f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=0",
            headers={"X-Seat-Token": tokens["seat_1"]},
            json={
                "turn_token": s1_tt,
                "action_type": "action_turn",
                "payload": {"move_mode": "walk", "move_to": "storage", "room_action": "idle"},
            },
        )
        assert tamper.status_code == 409
        assert tamper.json()["error_code"] == "ERR_ALREADY_SUBMITTED"

        # 7. Seats 2, 3, 4 submit using their PRE-CRASH `active_turn_tokens` -> ALL ACCEPTED cleanly!
        for sid in ["seat_2", "seat_3", "seat_4"]:
            old_tt = pre_crash_packets[sid]["turn_packet"]["turn_token"]
            old_ack = pre_crash_packets[sid]["cursor_seq"]
            sub_rest = client2.post(
                f"/api/v1/matches/{match_id}/seats/{sid}/actions?wait_next=0",
                headers={"X-Seat-Token": tokens[sid]},
                json={
                    "turn_token": old_tt,
                    "ack_seq": old_ack,
                    "action_type": "action_turn",
                    "payload": {"move_mode": "stay", "move_to": "cafeteria", "room_action": "idle"},
                    "inner_thought": f"{sid} 重启恢复后无缝续交",
                },
            )
            assert sub_rest.status_code == 200, f"{sid} failed with pre-crash token: {sub_rest.text}"
            assert sub_rest.json()["accepted"] is True

        # 8. Simultaneous barrier resolved cleanly and advanced to Round 2!
        m_after_r1 = client2.get(f"/api/v1/matches/{match_id}", headers=god_headers).json()["match"]
        assert m_after_r1["turn_seq"] > pre_turn_seq
        assert m_after_r1["current_phase"]["round_no"] >= 2

        # 9. Verify Seat 1's pre-crash move to medbay actually survived and resolved!
        tl = client2.get(f"/api/v1/matches/{match_id}/replay/timeline", headers=god_headers).json()
        latest_seq = tl["events"][-1]["event_seq"]
        snap = client2.get(
            f"/api/v1/matches/{match_id}/replay/snapshot?event_seq={latest_seq}&viewer=god",
            headers=god_headers,
        ).json()
        assert snap["view"]["private_state"]["all_seats"]["seat_1"]["room"] == "medbay"
        assert any("先去医疗室探测情况" in t.get("inner_thought", "") for t in tl["inner_thoughts"])
