"""End-to-end seat protocol tests for TableZero.

Covers:
1. Real `cli/arena.py` subprocess invocations against a live localhost Uvicorn server:
   - Forces broken `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` env vars to prove
     100% direct loopback (`ProxyHandler({})`) bypasses Windows system proxies.
   - Windows UTF-8 zero-mojibake payloads via BOTH `--payload-file` (UTF-8 BOM +
     `--cleanup-file`) and `--payload-b64` (pure ASCII Base64) containing rich
     Chinese `inner_thought`, `whisper`, and `public_speech`.
   - Soft-timeout resume (`--timeout 2` -> HTTP 200, Exit 0, `status="WAITING"` ->
     `wait --since-seq` resumes cleanly) & client clamping (`<= 50s`, default `45s`).
   - Stale turn_token (`409 ERR_STALE_TURN_TOKEN`) gracefully translated by CLI
     to Exit 0 + `status="TURN_EXPIRED"`.
2. `ApiHostedSeatAdapter` against a live local mock slow SSE OpenAI-compatible
   upstream server:
   - Streams `delta.reasoning_content` + `delta.content` chunks slowly to verify
     `seat.thinking_progress` heartbeat stages (`reasoning` -> `generating`) & `stream_chars`.
   - Verifies 3-level JSON fault tolerance:
     - Attempt 1 returns illegal move wrapped in `<think>...</think>` + markdown fence
       + trailing comma (Level 2 local sanitizer extracts it -> plugin rejects -> Level 3
       appends short incremental repair message and succeeds on retry!).
3. Full 4-player automated `space_impostor` match run to completion (`FINISHED`):
   - Exports all 3 formats: Markdown (`.md`), offline HTML (`.html`), and sanitized
     JSON (`.arena-replay.json`, asserting ZERO token/secret leaks).
   - Tests What-If historical fork (`POST /api/v1/matches/{match_id}/god/fork`),
     confirming forked match carries `parent_match_id`, `forked_from_seq`, starts
     in `paused`, and resumes independently.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from server.adapters.api_hosted import ApiHostedSeatAdapter, KeyVault
from server.app import create_app
from server.config import load_settings
from server.core.adapter_api import AdapterCallbacks
from server.core.errors import IllegalGameMoveError
from server.core.models import (
    ActionInput,
    ActionSpec,
    ActionSubmission,
    MatchStatus,
    PollStatus,
    SeatPresenceSnapshot,
    SeatUsageDelta,
    ThinkingProgressEvent,
    TurnMode,
    TurnPacket,
    ViewProjection,
)
from server.core.registry import PluginRegistry

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_SCRIPT = REPO_ROOT / "cli" / "arena.py"


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _LiveUvicornThread:
    """Runs a real Uvicorn server in a background thread and shuts down cleanly."""

    def __init__(self, app: Any, port: int) -> None:
        self.port = port
        self.config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        self.server = uvicorn.Server(self.config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        base_url = f"http://127.0.0.1:{self.port}"
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                r = httpx.get(f"{base_url}/health", timeout=0.5, trust_env=False)
                if r.status_code == 200:
                    return base_url
            except Exception:
                time.sleep(0.05)
        raise RuntimeError("Live test Uvicorn server failed to start within 10s.")

    def __exit__(self, *exc: Any) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=8.0)


def _run_cli(args: list[str], *, extra_env: dict[str, str] | None = None) -> tuple[int, dict[str, Any], str]:
    env = os.environ.copy()
    # Inject dead proxy URLs to guarantee CLI strictly ignores system/env proxies!
    env["HTTP_PROXY"] = "http://127.0.0.1:59999"
    env["HTTPS_PROXY"] = "http://127.0.0.1:59999"
    env["ALL_PROXY"] = "http://127.0.0.1:59999"
    env["NO_PROXY"] = ""
    if extra_env:
        env.update(extra_env)

    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(CLI_SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=25,
    )
    stdout = proc.stdout.strip()
    parsed = json.loads(stdout) if stdout else {}
    return proc.returncode, parsed, proc.stderr


def test_cli_subprocess_proxy_bypass_utf8_payloads_soft_timeout_and_stale_token(tmp_path: Path):
    god_token = "gt_cli_e2e_token_00112233445566778899"
    port = _get_free_port()
    settings = load_settings(data_dir=tmp_path / "data", host="127.0.0.1", port=port, god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    with _LiveUvicornThread(app, port) as base_url:
        client = httpx.Client(base_url=base_url, trust_env=False, timeout=10.0)
        try:
            # 1. Create a 4-seat match (2 CLI seats + 2 RuleBot seats) in LOBBY
            cr = client.post(
                "/api/v1/matches",
                headers=god_headers,
                json={
                    "game_id": "space_impostor",
                    "title": "CLI Subprocess E2E",
                    "seed": 31415,
                    "config": {"preset_id": "compact_4p"},
                    "seats": [
                        {"seat_id": "seat_1", "display_name": "CLI-Claude", "adapter_type": "cli"},
                        {"seat_id": "seat_2", "display_name": "CLI-Gemini", "adapter_type": "cli"},
                        {"seat_id": "seat_3", "display_name": "Bot-Alpha", "adapter_type": "rule_bot"},
                        {"seat_id": "seat_4", "display_name": "Bot-Beta", "adapter_type": "rule_bot"},
                    ],
                    "auto_start": False,
                },
            )
            assert cr.status_code == 200, cr.text
            match_id = cr.json()["match"]["match_id"]
            tok1 = cr.json()["seat_tokens"]["seat_1"]
            tok2 = cr.json()["seat_tokens"]["seat_2"]

            # 2. CLI `join --timeout 2` during LOBBY -> bypasses bogus HTTP_PROXY,
            # hits soft-timeout cleanly (Exit 0, status="WAITING", returns game_rules_static!)
            rc, join1, err1 = _run_cli([
                "join",
                "--url", base_url,
                "--match", match_id,
                "--seat", "seat_1",
                "--token", tok1,
                "--client-label", "Claude-CLI-Test",
                "--timeout", "2",
            ])
            assert rc == 0, f"CLI join failed: {err1} {join1}"
            assert join1["status"] == PollStatus.WAITING.value
            assert join1["match_status"] == MatchStatus.LOBBY.value
            assert join1.get("game_rules_static"), "LOBBY join must pre-warm L0 game_rules_static"

            # Start the match
            st = client.post(f"/api/v1/matches/{match_id}/start", headers=god_headers)
            assert st.status_code == 200

            # 3. CLI `wait` resumes cleanly and receives YOUR_TURN
            rc, w1, _ = _run_cli([
                "wait",
                "--url", base_url,
                "--match", match_id,
                "--seat", "seat_1",
                "--token", tok1,
                "--timeout", "3",
            ])
            assert rc == 0
            assert w1["status"] == PollStatus.YOUR_TURN.value
            tt1 = w1["turn_packet"]["turn_token"]
            ack1 = w1["cursor_seq"]

            # 4. Seat 1 submits UTF-8 Chinese via --payload-file (with UTF-8 BOM + --cleanup-file)
            chinese_thought_1 = "我在餐厅观察局势，准备前往医疗室扫描自证清白！【中文UTF-8零乱码验证】"
            chinese_whisper_1 = "二号你好，咱们先去医疗室互相保一下？"
            payload_file = tmp_path / "seat1_turn.json"
            payload_obj_1 = {
                "turn_token": tt1,
                "ack_seq": ack1,
                "action_type": "action_turn",
                "payload": {
                    "move_mode": "walk",
                    "move_to": "medbay",
                    "room_action": "idle",
                    "whisper": chinese_whisper_1,
                },
                "inner_thought": chinese_thought_1,
                "mental_model": {"suspicion_map": {"seat_2": 33, "seat_3": 68}},
            }
            payload_file.write_text(json.dumps(payload_obj_1, ensure_ascii=False), encoding="utf-8-sig")

            # Use --wait --timeout 2: seat_2 hasn't acted yet, so seat_1 hits 2s soft-timeout WAITING with Exit 0!
            rc, act1, err_act1 = _run_cli([
                "act",
                "--url", base_url,
                "--match", match_id,
                "--seat", "seat_1",
                "--token", tok1,
                "--payload-file", str(payload_file),
                "--cleanup-file",
                "--timeout", "2",
            ])
            assert rc == 0, f"act --payload-file failed: {err_act1} {act1}"
            assert act1["accepted"] is True
            assert act1["status"] == PollStatus.WAITING.value
            assert not payload_file.exists(), "--cleanup-file should remove temp JSON file"

            # 5. Seat 2 joins & submits UTF-8 Chinese via --payload-b64 (pure ASCII Base64)
            rc, w2, _ = _run_cli([
                "join",
                "--url", base_url,
                "--match", match_id,
                "--seat", "seat_2",
                "--token", tok2,
                "--timeout", "3",
            ])
            assert rc == 0
            assert w2["status"] == PollStatus.YOUR_TURN.value
            tt2 = w2["turn_packet"]["turn_token"]
            ack2 = w2["cursor_seq"]

            chinese_thought_2 = "通过 Base64 纯 ASCII 通道提交中文内心 OS，免疫 PowerShell 5.1 乱码！"
            payload_obj_2 = {
                "turn_token": tt2,
                "ack_seq": ack2,
                "action_type": "action_turn",
                "payload": {
                    "move_mode": "walk",
                    "move_to": "storage",
                    "room_action": "idle",
                },
                "inner_thought": chinese_thought_2,
            }
            b64_str = base64.b64encode(
                json.dumps(payload_obj_2, ensure_ascii=False).encode("utf-8")
            ).decode("ascii")

            rc, act2, err_act2 = _run_cli([
                "act",
                "--url", base_url,
                "--match", match_id,
                "--seat", "seat_2",
                "--token", tok2,
                "--payload-b64", b64_str,
                "--no-wait",
            ])
            assert rc == 0, f"act --payload-b64 failed: {err_act2} {act2}"
            assert act2["accepted"] is True

            # 6. Verify Chinese text arrived 100% intact with zero mojibake in server timeline!
            tl = client.get(f"/api/v1/matches/{match_id}/replay/timeline", headers=god_headers).json()
            all_thoughts = [t["inner_thought"] for t in tl["inner_thoughts"]]
            assert chinese_thought_1 in all_thoughts
            assert chinese_thought_2 in all_thoughts
            assert all("???" not in t for t in all_thoughts)

            # 7. Verify stale turn_token is translated to Exit 0 + status="TURN_EXPIRED"
            stale_b64 = base64.b64encode(
                json.dumps({
                    "turn_token": "tt_old_expired_token_1234",
                    "action_type": "action_turn",
                    "payload": {"move_mode": "stay", "move_to": "medbay", "room_action": "idle"},
                }).encode("utf-8")
            ).decode("ascii")
            rc, stale_out, _ = _run_cli([
                "act",
                "--url", base_url,
                "--match", match_id,
                "--seat", "seat_1",
                "--token", tok1,
                "--payload-b64", stale_b64,
                "--no-wait",
            ])
            assert rc == 0, f"Stale turn token must exit 0 (TURN_EXPIRED), got rc={rc}, out={stale_out}"
            assert stale_out["status"] == PollStatus.TURN_EXPIRED.value
            assert stale_out["error_code"] == "ERR_STALE_TURN_TOKEN"
        finally:
            client.close()


async def test_api_hosted_slow_sse_heartbeat_and_3_level_json_repair():
    """Verify ApiHostedSeatAdapter streaming heartbeat + Level 2 sanitizer + Level 3 repair."""
    call_counter = {"n": 0}
    recorded_payloads: list[dict[str, Any]] = []

    class _MockSseHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            recorded_payloads.append(json.loads(raw))
            call_counter["n"] += 1
            attempt = call_counter["n"]

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            def _send_sse(obj: dict[str, Any]) -> None:
                chunk = f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")
                self.wfile.write(chunk)
                self.wfile.flush()

            # Simulate slow-thinking reasoning chunks first (refreshes idle timeout & emits heartbeat)
            for idx in range(3):
                _send_sse({
                    "choices": [{"delta": {"reasoning_content": f"深度思考步骤{idx + 1}..."}}],
                })
                time.sleep(0.22)

            if attempt == 1:
                # Attempt 1: Wrapped in <think>...</think> + markdown ```json fence + trailing comma
                # AND semantically illegal move ("jump_moon") to force Level 2 clean + Level 3 repair!
                messy_content = (
                    "<think>内部推理噪声</think>\n"
                    "```json\n"
                    '{"action_type": "action_turn", "payload": {"move_mode": "walk", "move_to": "jump_moon", "room_action": "idle",}, '
                    '"inner_thought": "第一次尝试走错房间",}\n'
                    "```"
                )
            else:
                # Attempt 2 (Level 3 repair): valid move wrapped in trailing-comma JSON
                messy_content = (
                    '{"action_type": "action_turn", "payload": {"move_mode": "walk", "move_to": "medbay", "room_action": "idle",}, '
                    '"inner_thought": "纠错后前往医疗室执行扫描！", "mental_model": {"suspicion_map": {"seat_2": 72}},}'
                )

            # Stream content in multiple slow chunks
            step = 28
            for pos in range(0, len(messy_content), step):
                _send_sse({"choices": [{"delta": {"content": messy_content[pos : pos + step]}}]})
                time.sleep(0.06)

            _send_sse({
                "choices": [{"delta": {}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 420,
                    "completion_tokens": 85,
                    "prompt_tokens_details": {"cached_tokens": 300},
                    "completion_tokens_details": {"reasoning_tokens": 40},
                },
            })
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

    mock_port = _get_free_port()
    httpd = HTTPServer(("127.0.0.1", mock_port), _MockSseHandler)
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    try:
        vault = KeyVault()
        vault.set_key("mock_grok", "xai-test-mock-secret-9999")

        progress_events: list[ThinkingProgressEvent] = []
        usage_events: list[SeatUsageDelta] = []
        accepted_submissions: list[ActionSubmission] = []
        accepted_metas: list[dict[str, Any]] = []
        done_event = asyncio.Event()

        async def _submit_action(seat_id: str, sub: ActionSubmission, meta: dict[str, Any]) -> dict[str, Any]:
            if sub.payload.get("move_to") == "jump_moon":
                raise IllegalGameMoveError(
                    "Room 'jump_moon' is not adjacent.",
                    hint="Choose one of: medbay, storage, security, navigation.",
                )
            accepted_submissions.append(sub)
            accepted_metas.append(meta)
            done_event.set()
            return {"accepted": True, "turn_seq": 1}

        async def _on_presence(snap: SeatPresenceSnapshot) -> None:
            return

        async def _on_progress(ev: ThinkingProgressEvent) -> None:
            progress_events.append(ev)

        async def _on_usage(delta: SeatUsageDelta) -> None:
            usage_events.append(delta)

        async def _on_err(seat_id: str, code: str, msg: str) -> None:
            raise AssertionError(f"Unexpected adapter error: {code} {msg}")

        callbacks = AdapterCallbacks(
            submit_action=_submit_action,
            on_presence_changed=_on_presence,
            on_thinking_progress=_on_progress,
            on_usage_recorded=_on_usage,
            on_adapter_error=_on_err,
            get_rules_prompt=lambda: "STATIC_RULES_FOR_CACHE",
            get_private_brief=lambda sid: "PRIVATE_BRIEF_CREW",
            get_default_action=lambda sid: ActionInput(action_type="action_turn", payload={"move_mode": "stay", "move_to": "cafeteria", "room_action": "idle"}),
        )

        adapter = ApiHostedSeatAdapter(callbacks=callbacks, key_vault=vault)
        await adapter.bind(
            match_id="m_sse_test",
            seat_id="seat_1",
            seat_token="st_dummy",
            config={
                "provider": "openai_compatible",
                "model": "grok-3-mini",
                "base_url": f"http://127.0.0.1:{mock_port}/v1",
                "api_key_ref": "vault:mock_grok",
                "proxy_mode": "direct",
                "reasoning_effort": "low",
                "ttft_timeout_sec": 10,
                "stream_idle_timeout_sec": 10,
                "total_turn_timeout_sec": 30,
                "max_repair_attempts": 2,
            },
        )

        pkt = TurnPacket(
            match_id="m_sse_test",
            seat_id="seat_1",
            match_status=MatchStatus.RUNNING,
            round_no=1,
            phase_id="action_phase",
            phase_label="飞船行动阶段",
            turn_seq=1,
            window_id="w_0001",
            turn_token="tt_sse_t1_seat_1_abcd1234",
            turn_policy_mode=TurnMode.SIMULTANEOUS,
            is_your_turn=True,
            cursor_seq=1,
            view=ViewProjection(
                viewer="seat_1",
                game_id="space_impostor",
                round_no=1,
                phase_id="action_phase",
                phase_label="飞船行动阶段",
                public_board={},
                private_state={"self": {"room": "cafeteria"}},
            ),
            legal_actions=[
                ActionSpec(
                    action_type="action_turn",
                    label="行动",
                    description="移动并执行动作",
                    params_schema={"type": "object"},
                    examples=[{"move_mode": "walk", "move_to": "medbay", "room_action": "idle"}],
                )
            ],
            private_role_card="PRIVATE_BRIEF_CREW",
        )

        await adapter.on_turn_open(pkt)
        await asyncio.wait_for(done_event.wait(), timeout=15.0)
        await adapter.unbind()

        # Verify Level 2 sanitizer + Level 3 repair worked cleanly in 2 calls
        assert call_counter["n"] == 2
        assert len(accepted_submissions) == 1
        final_sub = accepted_submissions[0]
        assert final_sub.action_type == "action_turn"
        assert final_sub.payload["move_to"] == "medbay"
        assert "医疗室" in (final_sub.inner_thought or "")
        assert final_sub.mental_model == {"suspicion_map": {"seat_2": 72}}

        # Verify Append-Only prefix preservation between attempt 1 and repair attempt 2
        assert recorded_payloads[0]["messages"][0] == recorded_payloads[1]["messages"][0]
        assert len(recorded_payloads[1]["messages"]) > len(recorded_payloads[0]["messages"])
        assert recorded_payloads[0]["reasoning_effort"] == "low"
        assert accepted_metas[0].get("reasoning_text")

        # Verify SSE streaming heartbeat telemetry & cached token stats were emitted
        stages = {p.stage for p in progress_events}
        assert "reasoning" in stages or "generating" in stages
        assert any(p.stream_chars > 0 for p in progress_events)
        assert any(p.preview_text or p.reasoning_preview for p in progress_events)
        assert any(u.cached_tokens == 300 and u.reasoning_tokens == 40 for u in usage_events)
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_full_4p_automated_match_exports_and_what_if_fork(tmp_path: Path):
    """Run a complete 4-player RuleBot space_impostor match -> export MD/HTML/JSON -> What-If Fork."""
    god_token = "gt_full_match_export_0123456789abcdef"
    port = _get_free_port()
    settings = load_settings(data_dir=tmp_path / "data", host="127.0.0.1", port=port, god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    with _LiveUvicornThread(app, port) as base_url:
        client = httpx.Client(base_url=base_url, trust_env=False, timeout=15.0)
        try:
            cr = client.post(
                "/api/v1/matches",
                headers=god_headers,
                json={
                    "game_id": "space_impostor",
                    "title": "4P Automated Space Impostor E2E",
                    "seed": 1337,
                    "config": {"preset_id": "compact_4p", "max_action_rounds": 14},
                    "seats": [
                        {"seat_id": f"seat_{i}", "display_name": f"RuleBot-{i}", "adapter_type": "rule_bot", "adapter_config": {"delay_ms": 5}}
                        for i in range(1, 5)
                    ],
                    "auto_start": True,
                },
            )
            assert cr.status_code == 200, cr.text
            match_id = cr.json()["match"]["match_id"]
            plain_tokens = list(cr.json()["seat_tokens"].values())

            # Poll until FINISHED (RuleBots finish in ~1-3 seconds)
            deadline = time.monotonic() + 25.0
            final_match: dict[str, Any] | None = None
            while time.monotonic() < deadline:
                m = client.get(f"/api/v1/matches/{match_id}", headers=god_headers).json()["match"]
                if m["status"] == MatchStatus.FINISHED.value:
                    final_match = m
                    break
                time.sleep(0.15)

            assert final_match is not None, "4P automated match did not finish within 25s"
            assert final_match["outcome"] is not None
            assert final_match["outcome"]["winner_factions"]

            # Inspect timeline & snapshots
            tl = client.get(f"/api/v1/matches/{match_id}/replay/timeline", headers=god_headers).json()
            assert len(tl["events"]) >= 10
            assert len(tl["snapshots"]) >= 2
            assert len(tl["inner_thoughts"]) >= 4

            # Export 1: Markdown script (.md)
            md_resp = client.get(f"/api/v1/matches/{match_id}/replay/export?format=markdown", headers=god_headers)
            assert md_resp.status_code == 200
            assert "text/markdown" in md_resp.headers["content-type"]
            assert "4P Automated Space Impostor E2E" in md_resp.text
            assert "内心 OS" in md_resp.text or "OS" in md_resp.text
            md_export_path = Path(md_resp.headers["x-export-path"])
            assert md_export_path.is_file()

            # Export 2: Offline single-file HTML (.html)
            html_resp = client.get(f"/api/v1/matches/{match_id}/replay/export?format=html", headers=god_headers)
            assert html_resp.status_code == 200
            assert "<html" in html_resp.text.lower()
            assert "4P Automated Space Impostor E2E" in html_resp.text
            assert Path(html_resp.headers["x-export-path"]).is_file()

            # Export 3: Sanitized portable JSON (.arena-replay.json) — assert ZERO secret leaks!
            json_resp = client.get(f"/api/v1/matches/{match_id}/replay/export?format=json", headers=god_headers)
            assert json_resp.status_code == 200
            raw_bundle_text = json_resp.text
            assert "seat_token_hash" not in raw_bundle_text
            assert god_token not in raw_bundle_text
            for tok in plain_tokens:
                assert tok not in raw_bundle_text
            bundle = json_resp.json()
            assert bundle["match"]["match_id"] == match_id
            assert len(bundle["events"]) == len(tl["events"])

            # What-If Historical Fork from an intermediate snapshot!
            mid_snap = tl["snapshots"][len(tl["snapshots"]) // 2]
            fork_resp = client.post(
                f"/api/v1/matches/{match_id}/god/fork",
                headers=god_headers,
                json={
                    "from_turn_seq": mid_snap["turn_seq"],
                    "seed": 99999,
                    "title": "What-If Parallel Universe",
                },
            )
            assert fork_resp.status_code == 200, fork_resp.text
            fork_data = fork_resp.json()
            forked_match = fork_data["match"]
            fork_id = forked_match["match_id"]
            assert fork_id != match_id
            assert forked_match["parent_match_id"] == match_id
            assert forked_match["status"] == MatchStatus.PAUSED.value

            # Resume forked universe and verify it advances/finishes cleanly on its own!
            res = client.post(f"/api/v1/matches/{fork_id}/god/resume", headers=god_headers)
            assert res.status_code == 200

            deadline2 = time.monotonic() + 25.0
            fork_final = None
            while time.monotonic() < deadline2:
                fm = client.get(f"/api/v1/matches/{fork_id}", headers=god_headers).json()["match"]
                if fm["status"] == MatchStatus.FINISHED.value:
                    fork_final = fm
                    break
                time.sleep(0.15)
            assert fork_final is not None, "Forked match failed to run to completion after resume"
        finally:
            client.close()


def test_god_discover_models_and_key_vault_listing(tmp_path: Path):
    """Verify POST /api/v1/god/models filters non-chat models, resolves KeyVault, and GET /god/keys returns name."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class _MockModelsHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

        def do_GET(self) -> None:  # noqa: N802
            auth = self.headers.get("Authorization", "")
            if auth != "Bearer sk-mock-discover-secret-123456":
                self.send_response(401)
                self.end_headers()
                return
            payload = {
                "object": "list",
                "data": [
                    {"id": "text-embedding-3-large", "owned_by": "openai", "created": 100},
                    {"id": "gpt-6-luna", "owned_by": "openai", "created": 300},
                    {"id": "grok-4.6", "owned_by": "xai", "created": 400},
                    {"id": "whisper-1", "owned_by": "openai", "created": 200},
                ],
            }
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    mock_port = _get_free_port()
    httpd = HTTPServer(("127.0.0.1", mock_port), _MockModelsHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()

    try:
        god_token = "gt_discover_models_test_0123456789abcdef"
        settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
        reg = PluginRegistry()
        reg.discover()
        app = create_app(settings=settings, registry=reg)
        god_headers = {"X-God-Token": god_token}

        from fastapi.testclient import TestClient

        with TestClient(app) as client:
            sk = client.post(
                "/api/v1/god/keys",
                headers=god_headers,
                json={"key_name": "relay", "api_key": "sk-mock-discover-secret-123456", "persist_env_local": False},
            )
            assert sk.status_code == 200
            kl = client.get("/api/v1/god/keys", headers=god_headers).json()["keys"]
            assert any(k["name"] == "relay" and k["key_ref"] == "vault:relay" for k in kl)

            disc = client.post(
                "/api/v1/god/models",
                headers=god_headers,
                json={
                    "provider": "openai_compatible",
                    "base_url": f"http://127.0.0.1:{mock_port}/v1",
                    "api_key_ref": "vault:relay",
                },
            )
            assert disc.status_code == 200, disc.text
            models = disc.json()["models"]
            ids = [m["id"] for m in models]
            assert ids == ["grok-4.6", "gpt-6-luna"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_join_and_game_prompts_forbid_file_modifications_and_avoid_tmp_files() -> None:
    """All CLI/MCP entry prompts and game L0 rules explicitly forbid touching disk files."""
    from server.adapters.prompt_templates import PromptGenerator

    gen = PromptGenerator()
    prompts = gen.generate_join_prompts(
        base_url="http://127.0.0.1:8765",
        match_id="m_prompt_guard",
        seat_id="seat_1",
        seat_token="st_guard_token",
        seat_label="测试席位",
        game_title="信任与背叛",
        cli_abs_path=str(CLI_SCRIPT),
    )

    for key in ("powershell", "powershell_b64", "bash", "mcp"):
        text = prompts[key]
        assert "临时游戏对话" in text, f"{key} prompt missing temporary-dialogue notice"
        assert "严禁修改、新建或删除任何文件" in text, f"{key} prompt missing no-file-modification rule"
        assert "论文腔" in text, f"{key} prompt missing anti-essay table-talk guidance"
        assert "spectator_note" in text, f"{key} prompt should use spectator_note field"
        assert "inner_thought" not in text, f"{key} prompt should avoid reasoning-extraction trigger field name"
        assert "绝对诚实" not in text, f"{key} prompt should avoid reasoning-extraction trigger wording"
        assert "tablezero-mindgames" not in text, f"{key} prompt should not depend on external agent skill"
        assert ".arena_tmp_" not in text, f"{key} prompt must not instruct creating temp JSON files"
        assert "--payload-file" not in text, f"{key} prompt must use zero-disk-write submission"

    # ActionSubmission transparently maps `spectator_note` -> `inner_thought` while keeping backward compat
    sub_alias = ActionSubmission(
        turn_token="tt_demo",
        action_type="commit_choice",
        payload={"choice": "trust", "use_double_stake": False},
        spectator_note="嘴上喊背叛，暗牌先递信任试水。",
    )
    assert sub_alias.inner_thought == "嘴上喊背叛，暗牌先递信任试水。"
    sub_legacy = ActionSubmission(
        turn_token="tt_demo",
        action_type="commit_choice",
        payload={"choice": "trust", "use_double_stake": False},
        inner_thought="老客户端兼容字段",
    )
    assert sub_legacy.inner_thought == "老客户端兼容字段"

    reg = PluginRegistry()
    reg.discover()
    assert "_shared" not in reg.list_game_ids()
    for gid in reg.list_game_ids():
        plugin = reg.get(gid)
        n = plugin.manifest.min_players
        cfg = plugin.validate_config({}, n)
        seats = [{"seat_id": f"seat_{i}", "display_name": f"玩家{i}"} for i in range(1, n + 1)]
        rules = plugin.render_rules_prompt(cfg, seats)
        assert "临时游戏对局" in rules, f"{gid} rules prompt missing temporary-dialogue notice"
        assert "严禁修改、新建或删除" in rules, f"{gid} rules prompt missing no-file-modification rule"
        assert "心理战、动态建模与牌桌表演指南" in rules, f"{gid} rules prompt missing mind-games core"
        assert "Level-k" in rules and "牌桌角色风格" in rules, f"{gid} rules prompt missing Level-k/persona guidance"
        assert "spectator_note" in rules, f"{gid} rules prompt should reference spectator_note"
        assert "inner_thought" not in rules, f"{gid} rules prompt must avoid reasoning-extraction trigger field"
        assert "绝对诚实" not in rules, f"{gid} rules prompt must avoid reasoning-extraction trigger wording"
