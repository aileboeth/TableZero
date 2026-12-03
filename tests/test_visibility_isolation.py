"""Strict visibility & authorization isolation security audit tests for TableZero.

Asserts:
1. No ordinary `seat_token` can EVER obtain:
   - another seat's `inner_thought` or `mental_model` (REST or WS),
   - another seat's hidden role (except fellow impostor list for impostors),
   - unsettled `pending_actions` during `simultaneous` windows (`action_phase` / `meeting_vote`),
   - `god_only` domain events or `thought.emitted` / `cost.updated` WS frames.
2. Cross-seat access returns `403 ERR_FORBIDDEN_SEAT`.
3. `/god/*` HTTP routes and `role=god` WebSockets enforce BOTH:
   - valid `god_token` (missing/wrong -> `401 ERR_UNAUTHORIZED`; seat_token -> `403 ERR_FORBIDDEN_SEAT`),
   - strict loopback client origin `127.0.0.1` / `::1` (non-loopback -> `403 ERR_FORBIDDEN_SEAT`).
4. `GET /api/v1/matches/{match_id}/god/views/{seat_id}` returns exact fog-of-war view
   (including `lights_out` blackout blinding: `lights_blinded=True`, `room_silhouettes_count`,
   zero `room_occupants` names for non-impostors).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import load_settings
from server.core.registry import PluginRegistry


def _recursive_find_keys_or_substrings(obj: Any, *, forbidden_keys: set[str], forbidden_substrings: list[str]) -> list[str]:
    hits: list[str] = []

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k in forbidden_keys and v not in (None, "", {}, []):
                    hits.append(f"key {path}.{k}={v!r}")
                _walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")
        elif isinstance(node, str):
            for sub in forbidden_substrings:
                if sub and sub in node:
                    hits.append(f"substr {sub!r} at {path}")

    _walk(obj, "$")
    return hits


def test_seat_token_zero_leakage_rest_and_ws_and_god_auth(tmp_path: Path):
    settings = load_settings(
        data_dir=tmp_path / "data",
        god_token="gt_sec_audit_11223344556677889900aabbccdd",
    )
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": settings.god_token}

    with TestClient(app) as client:
        # Create 4-player space_impostor match with all CLI seats so we control every step
        create_resp = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "space_impostor",
                "title": "Security Audit Match",
                "seed": 2026,
                "config": {"preset_id": "compact_4p"},
                "seats": [
                    {"seat_id": f"seat_{i}", "display_name": f"Agent-{i}", "adapter_type": "cli"}
                    for i in range(1, 5)
                ],
                "auto_start": True,
            },
        )
        assert create_resp.status_code == 200, create_resp.text
        body = create_resp.json()
        match_id = body["match"]["match_id"]
        tokens: dict[str, str] = body["seat_tokens"]

        # --- Auth Gate Checks on /god/* ---
        # Missing token -> 401 ERR_UNAUTHORIZED
        r_no_auth = client.get(f"/api/v1/matches/{match_id}/god/views/seat_1")
        assert r_no_auth.status_code == 401
        assert r_no_auth.json()["error_code"] == "ERR_UNAUTHORIZED"

        # Wrong god_token -> 401 ERR_UNAUTHORIZED
        r_bad_god = client.get(
            f"/api/v1/matches/{match_id}/god/views/seat_1",
            headers={"X-God-Token": "gt_wrong_token_0000000000"},
        )
        assert r_bad_god.status_code == 401
        assert r_bad_god.json()["error_code"] == "ERR_UNAUTHORIZED"

        # Seat token trying to access /god/* -> 403 ERR_FORBIDDEN_SEAT
        r_seat_to_god = client.get(
            f"/api/v1/matches/{match_id}/god/views/seat_1",
            headers={"X-Seat-Token": tokens["seat_1"]},
        )
        assert r_seat_to_god.status_code == 403
        assert r_seat_to_god.json()["error_code"] == "ERR_FORBIDDEN_SEAT"

        r_seat_as_god_hdr = client.get(
            f"/api/v1/matches/{match_id}/god/views/seat_1",
            headers={"X-God-Token": tokens["seat_1"]},
        )
        assert r_seat_as_god_hdr.status_code == 403
        assert r_seat_as_god_hdr.json()["error_code"] == "ERR_FORBIDDEN_SEAT"

        # Cross-seat access (seat_1 token accessing seat_2) -> 403 ERR_FORBIDDEN_SEAT
        r_cross = client.get(
            f"/api/v1/matches/{match_id}/seats/seat_2/status",
            headers={"X-Seat-Token": tokens["seat_1"]},
        )
        assert r_cross.status_code == 403
        assert r_cross.json()["error_code"] == "ERR_FORBIDDEN_SEAT"

        # --- Fetch God view to know ground-truth roles ---
        tl0 = client.get(f"/api/v1/matches/{match_id}/replay/timeline", headers=god_headers).json()
        snap0 = client.get(
            f"/api/v1/matches/{match_id}/replay/snapshot?event_seq={tl0['events'][-1]['event_seq']}&viewer=god",
            headers=god_headers,
        ).json()
        all_seats_truth = snap0["view"]["private_state"]["all_seats"]
        impostor_sid = next(sid for sid, info in all_seats_truth.items() if info["role"] == "impostor")
        crew_sids = [sid for sid, info in all_seats_truth.items() if info["role"] != "impostor"]
        crew_a, crew_b = crew_sids[0], crew_sids[1]

        # --- Open simultaneous action_phase: impostor submits secret thought, mental_model, and pending move ---
        imp_poll = client.get(
            f"/api/v1/matches/{match_id}/seats/{impostor_sid}/wait?timeout=1",
            headers={"X-Seat-Token": tokens[impostor_sid]},
        ).json()
        assert imp_poll["status"] == "YOUR_TURN"
        imp_tt = imp_poll["turn_packet"]["turn_token"]

        secret_thought = "TOP_SECRET_IMPOSTOR_THOUGHT_PLAN_X99"
        secret_whisper_marker = "SECRET_UNSETTLED_WHISPER_Z77"
        sub_imp = client.post(
            f"/api/v1/matches/{match_id}/seats/{impostor_sid}/actions?wait_next=0",
            headers={"X-Seat-Token": tokens[impostor_sid]},
            json={
                "turn_token": imp_tt,
                "ack_seq": imp_poll["cursor_seq"],
                "action_type": "action_turn",
                "payload": {
                    "move_mode": "walk",
                    "move_to": "medbay",
                    "room_action": "fake_task",
                    "whisper": secret_whisper_marker,
                },
                "inner_thought": secret_thought,
                "mental_model": {"suspicion_map": {crew_a: 99, crew_b: 12}},
            },
        )
        assert sub_imp.status_code == 200, sub_imp.text

        # --- While window is STILL OPEN (unsettled pending_actions), inspect crew_a via REST ---
        crew_status = client.get(
            f"/api/v1/matches/{match_id}/seats/{crew_a}/status",
            headers={"X-Seat-Token": tokens[crew_a]},
        ).json()
        crew_wait = client.get(
            f"/api/v1/matches/{match_id}/seats/{crew_a}/wait?timeout=1",
            headers={"X-Seat-Token": tokens[crew_a]},
        ).json()

        for payload_label, data in [("status", crew_status), ("wait", crew_wait)]:
            leaks = _recursive_find_keys_or_substrings(
                data,
                forbidden_keys={"inner_thought", "mental_model", "mental_models", "pending_actions", "all_seats", "seat_token_hash"},
                forbidden_substrings=[secret_thought, secret_whisper_marker, "fake_task", "suspicion_map"],
            )
            assert not leaks, f"Leak detected in seat REST {payload_label}: {leaks}"
            # Verify crew_a cannot see impostor's role anywhere in view
            view_json = json.dumps(data.get("turn_packet", {}).get("view", {}), ensure_ascii=False)
            assert '"role": "impostor"' not in view_json
            assert "core.thought_recorded" not in json.dumps(data)
            assert "core.mental_model_updated" not in json.dumps(data)

        # --- Inspect WebSocket isolation: role=seat vs role=god ---
        # Non-god token on role=god WS MUST be rejected
        with pytest.raises(Exception):
            with client.websocket_connect(f"/ws/matches/{match_id}?role=god&token={tokens[crew_a]}") as ws:
                ws.receive_json()

        # role=seat WS receives snapshot.full with ZERO leaks; role=god WS receives thoughts + mental_models!
        with client.websocket_connect(f"/ws/matches/{match_id}?role=seat&token={tokens[crew_a]}&last_seq=0") as ws_seat:
            seat_snap = ws_seat.receive_json()
            assert seat_snap["frame_type"] == "snapshot.full"
            ws_leaks = _recursive_find_keys_or_substrings(
                seat_snap,
                forbidden_keys={"inner_thought", "mental_model", "mental_models", "pending_actions", "all_seats", "inner_thoughts"},
                forbidden_substrings=[secret_thought, secret_whisper_marker, "fake_task"],
            )
            assert not ws_leaks, f"Leak in seat WS snapshot.full: {ws_leaks}"

        with client.websocket_connect(f"/ws/matches/{match_id}?role=god&token={settings.god_token}&last_seq=0") as ws_god:
            god_snap = ws_god.receive_json()
            assert god_snap["frame_type"] == "snapshot.full"
            assert god_snap["payload"]["mental_models"][impostor_sid]["suspicion_map"][crew_a] == 99
            assert any(t.get("inner_thought") == secret_thought for t in god_snap["payload"]["inner_thoughts"])
            assert impostor_sid in god_snap["payload"]["pending_actions"]

        # --- Verify God fog-of-war view endpoint matches seat's own cropped view ---
        fog_resp = client.get(
            f"/api/v1/matches/{match_id}/god/views/{crew_a}",
            headers=god_headers,
        )
        assert fog_resp.status_code == 200
        fog_view = fog_resp.json()["view"]
        assert fog_view["viewer"] == crew_a
        assert fog_view["private_state"]["self"]["seat_id"] == crew_a
        assert "all_seats" not in fog_view["private_state"]

        # --- Verify Blackout (`lights_out`) isolation via God Card `blackout_surge` ---
        # Complete Round 1 first (queue blackout_surge for next_turn_boundary)
        bo = client.post(
            f"/api/v1/matches/{match_id}/god/interventions",
            headers=god_headers,
            json={"card_id": "blackout_surge", "timing": "next_turn_boundary", "params": {"duration_rounds": 1}},
        )
        assert bo.status_code == 200

        for sid in crew_sids:
            wp = client.get(f"/api/v1/matches/{match_id}/seats/{sid}/wait?timeout=1", headers={"X-Seat-Token": tokens[sid]}).json()
            client.post(
                f"/api/v1/matches/{match_id}/seats/{sid}/actions?wait_next=0",
                headers={"X-Seat-Token": tokens[sid]},
                json={
                    "turn_token": wp["turn_packet"]["turn_token"],
                    "ack_seq": wp["cursor_seq"],
                    "action_type": "action_turn",
                    "payload": {"move_mode": "stay", "move_to": "cafeteria", "room_action": "idle"},
                },
            )

        # Now Round 2 is active with lights_out! Check crew_a vs impostor view:
        crew_r2 = client.get(
            f"/api/v1/matches/{match_id}/god/views/{crew_a}",
            headers=god_headers,
        ).json()["view"]
        imp_r2 = client.get(
            f"/api/v1/matches/{match_id}/god/views/{impostor_sid}",
            headers=god_headers,
        ).json()["view"]

        assert crew_r2["public_board"]["active_sabotage"]["type"] == "lights_out"
        assert crew_r2["private_state"]["local_perception"]["lights_blinded"] is True
        # Non-impostor must NOT see room_occupants names while blinded!
        assert not crew_r2["private_state"]["local_perception"].get("room_occupants")
        assert crew_r2["private_state"]["local_perception"]["room_silhouettes_count"] >= 1
        # Impostor has night vision immunity!
        assert imp_r2["private_state"]["local_perception"]["lights_blinded"] is False


async def test_god_endpoints_reject_non_loopback_origin(tmp_path: Path):
    """Enforce 127.0.0.1 / ::1 origin check on /god/* even with valid god_token."""
    settings = load_settings(data_dir=tmp_path / "data", god_token="gt_loopback_check_1234567890abcdef")
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)

    async with app.router.lifespan_context(app):
        # Use httpx ASGITransport with a forged external client IP (192.168.1.99)
        transport = httpx.ASGITransport(app=app, client=("192.168.1.99", 54321))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as ac:
            r_boot = await ac.get("/api/v1/bootstrap")
            assert r_boot.status_code == 403
            assert r_boot.json()["error_code"] == "ERR_FORBIDDEN_SEAT"

            r_list = await ac.get("/api/v1/matches", headers={"X-God-Token": settings.god_token})
            assert r_list.status_code == 403
            assert r_list.json()["error_code"] == "ERR_FORBIDDEN_SEAT"

        # Loopback client 127.0.0.1 with valid god_token succeeds
        ok_transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 54321))
        async with httpx.AsyncClient(transport=ok_transport, base_url="http://127.0.0.1:8765") as ac_ok:
            r_ok = await ac_ok.get("/api/v1/matches", headers={"X-God-Token": settings.god_token})
            assert r_ok.status_code == 200
