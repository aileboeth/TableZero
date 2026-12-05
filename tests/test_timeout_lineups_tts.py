"""Regression & integration tests for:
1. Slow-thinker API timeout accuracy (`total_turn_timeout_sec` vs `stream_idle_timeout_sec` vs `ttft_timeout_sec`)
   and `total_turn_timeout_sec=0` unlimited active streaming.
2. Server-persisted Lineup / Roster Templates (`GET/POST/DELETE /api/v1/god/lineups`) + strict secret stripping.
3. Pluggable Voice-Cloning & OpenAI-Compatible TTS Bridge (`GET/PUT /api/v1/god/tts/config`, `POST /api/v1/god/tts/speak`).
4. `docs/openapi.json` schema snapshot parity with `create_app().openapi()`.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
import pytest
from fastapi.testclient import TestClient

from server.adapters.api_hosted import ApiHostedSeatAdapter, ApiSeatProfile, KeyVault
from server.adapters.tts_bridge import TtsBridge, TtsConfig
from server.app import create_app
from server.config import Settings, load_settings
from server.core.adapter_api import AdapterCallbacks
from server.core.errors import ErrorCode
from server.core.models import (
    ActionInput,
    ActionSpec,
    ActionSubmission,
    MatchStatus,
    SeatPresenceSnapshot,
    SeatUsageDelta,
    ThinkingProgressEvent,
    TurnMode,
    TurnPacket,
    ViewProjection,
)
from server.core.registry import PluginRegistry

REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Helpers for ApiHostedSeatAdapter async streaming tests
# ---------------------------------------------------------------------------


class _AsyncChunkStream(httpx.AsyncByteStream):
    """Deterministic async SSE byte stream yielding chunks with controlled delays."""

    def __init__(
        self,
        chunks: list[tuple[float, bytes]],
        *,
        stall_forever_after: bool = False,
    ) -> None:
        self._chunks = chunks
        self._stall_forever_after = stall_forever_after

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for delay, data in self._chunks:
            if delay > 0:
                await asyncio.sleep(delay)
            yield data
        if self._stall_forever_after:
            await asyncio.sleep(30.0)

    async def aclose(self) -> None:
        return


def _sse_line(obj: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")


def _make_turn_packet(turn_token: str = "tt_timeout_test_1") -> TurnPacket:
    return TurnPacket(
        match_id="m_timeout_test",
        seat_id="seat_1",
        match_status=MatchStatus.RUNNING,
        round_no=1,
        phase_id="day_speech",
        phase_label="测试阶段",
        turn_seq=1,
        window_id="w_0001",
        turn_token=turn_token,
        turn_policy_mode=TurnMode.SEQUENTIAL,
        is_your_turn=True,
        cursor_seq=1,
        view=ViewProjection(
            viewer="seat_1",
            game_id="dummy",
            round_no=1,
            phase_id="day_speech",
            phase_label="测试阶段",
            public_board={},
            private_state={},
        ),
        legal_actions=[
            ActionSpec(
                action_type="speak",
                label="发言",
                description="发表观点",
                params_schema={"type": "object", "properties": {"text": {"type": "string"}}},
                examples=[{"text": "ok"}],
            )
        ],
    )


def _make_callbacks() -> tuple[
    AdapterCallbacks,
    list[ActionSubmission],
    list[tuple[str, str, str]],
    asyncio.Event,
]:
    submissions: list[ActionSubmission] = []
    errors: list[tuple[str, str, str]] = []
    done = asyncio.Event()

    async def _submit(seat_id: str, sub: ActionSubmission, meta: dict[str, Any]) -> dict[str, Any]:
        submissions.append(sub)
        done.set()
        return {"accepted": True}

    async def _presence(_snap: SeatPresenceSnapshot) -> None:
        return

    async def _progress(_ev: ThinkingProgressEvent) -> None:
        return

    async def _usage(_delta: SeatUsageDelta) -> None:
        return

    async def _err(seat_id: str, code: str, msg: str) -> None:
        errors.append((seat_id, code, msg))
        done.set()

    cbs = AdapterCallbacks(
        submit_action=_submit,
        on_presence_changed=_presence,
        on_thinking_progress=_progress,
        on_usage_recorded=_usage,
        on_adapter_error=_err,
        get_rules_prompt=lambda: "RULES",
        get_private_brief=lambda _sid: "BRIEF",
        get_default_action=lambda _sid: ActionInput(action_type="speak", payload={"text": "pass"}),
    )
    return cbs, submissions, errors, done


# ============================================================================
# 1. Slow-Thinker API Timeout Tests
# ============================================================================


def test_slow_thinker_defaults_and_httpx_read_timeout_buffer() -> None:
    profile = ApiSeatProfile()
    assert profile.ttft_timeout_sec == 150.0
    assert profile.stream_idle_timeout_sec == 90.0
    assert profile.total_turn_timeout_sec == 0.0

    cfg = Settings()
    assert cfg.default_api_timeout_sec == 0
    assert cfg.default_turn_timeout_sec == 0
    assert cfg.default_external_turn_timeout_sec == 300

    adapter = ApiHostedSeatAdapter()
    adapter.profile = profile
    client = adapter._build_httpx_client()
    assert client.timeout.read == max(profile.ttft_timeout_sec, profile.stream_idle_timeout_sec) + 15.0


async def test_total_turn_timeout_never_misreports_stream_idle_timeout() -> None:
    """Reproduces the qwen3.8-max-0902 bug: active streaming hits total_turn_timeout_sec cleanly."""
    # Emit reasoning tokens every 0.10s (far below stream_idle_timeout_sec=5.0s)
    # so `remaining_total` shrinks below `base_step_timeout` and triggers `capped_by_total=True`.
    chunks = [
        (0.02, _sse_line({"choices": [{"delta": {"reasoning_content": "step 1"}}]})),
        (0.10, _sse_line({"choices": [{"delta": {"reasoning_content": "step 2"}}]})),
        (0.10, _sse_line({"choices": [{"delta": {"reasoning_content": "step 3"}}]})),
        (0.10, _sse_line({"choices": [{"delta": {"reasoning_content": "step 4"}}]})),
        (0.10, _sse_line({"choices": [{"delta": {"reasoning_content": "step 5"}}]})),
        (0.10, _sse_line({"choices": [{"delta": {"reasoning_content": "step 6"}}]})),
    ]

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_AsyncChunkStream(chunks, stall_forever_after=True),
        )

    vault = KeyVault()
    vault.set_key("qwen", "sk-test-qwen-key-123456")
    callbacks, submissions, errors, done = _make_callbacks()

    adapter = ApiHostedSeatAdapter(
        callbacks=callbacks,
        key_vault=vault,
        http_transport=httpx.MockTransport(_handler),
    )
    await adapter.bind(
        match_id="m_timeout_test",
        seat_id="seat_1",
        seat_token="st_dummy",
        config={
            "provider": "openai_compatible",
            "model": "qwen3.8-max-0902",
            "base_url": "http://127.0.0.1:19999/v1",
            "api_key_ref": "vault:qwen",
            "proxy_mode": "direct",
            "ttft_timeout_sec": 5.0,
            "stream_idle_timeout_sec": 5.0,
            "total_turn_timeout_sec": 0.3,
            "max_retries": 0,
        },
    )

    await adapter.on_turn_open(_make_turn_packet("tt_total_cap"))
    await asyncio.wait_for(done.wait(), timeout=5.0)
    await adapter.unbind()

    assert submissions == []
    assert len(errors) == 1
    _sid, code, message = errors[0]
    assert code == ErrorCode.ERR_UPSTREAM_TIMEOUT.value
    assert "Exceeded total_turn_timeout_sec" in message
    assert "qwen3.8-max-0902" in message
    assert "stream_idle_timeout_sec" not in message
    assert "ttft_timeout_sec" not in message


async def test_stream_idle_and_ttft_timeouts_trigger_accurately_when_total_unlimited() -> None:
    """When total_turn_timeout_sec=0, true TTFT or stream idle stalls report the exact phase."""
    vault = KeyVault()
    vault.set_key("slow", "sk-test-slow-key-123456")

    # Case A: First reasoning token arrives immediately, then stream stalls -> stream_idle_timeout_sec
    def _idle_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_AsyncChunkStream(
                [(0.01, _sse_line({"choices": [{"delta": {"reasoning_content": "thinking..."}}]}))],
                stall_forever_after=True,
            ),
        )

    callbacks_a, subs_a, errs_a, done_a = _make_callbacks()
    adapter_a = ApiHostedSeatAdapter(
        callbacks=callbacks_a,
        key_vault=vault,
        http_transport=httpx.MockTransport(_idle_handler),
    )
    await adapter_a.bind(
        match_id="m_timeout_test",
        seat_id="seat_1",
        seat_token="st_dummy",
        config={
            "provider": "openai_compatible",
            "model": "deepseek-r1",
            "base_url": "http://127.0.0.1:19999/v1",
            "api_key_ref": "vault:slow",
            "ttft_timeout_sec": 5.0,
            "stream_idle_timeout_sec": 0.2,
            "total_turn_timeout_sec": 0.0,
            "max_retries": 0,
        },
    )
    await adapter_a.on_turn_open(_make_turn_packet("tt_idle"))
    await asyncio.wait_for(done_a.wait(), timeout=5.0)
    await adapter_a.unbind()

    assert subs_a == []
    assert len(errs_a) == 1
    assert "stream_idle_timeout_sec (0.2s)" in errs_a[0][2]
    assert "total_turn_timeout_sec" not in errs_a[0][2]

    # Case B: No token ever arrives -> ttft_timeout_sec
    def _ttft_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_AsyncChunkStream([], stall_forever_after=True),
        )

    callbacks_b, subs_b, errs_b, done_b = _make_callbacks()
    adapter_b = ApiHostedSeatAdapter(
        callbacks=callbacks_b,
        key_vault=vault,
        http_transport=httpx.MockTransport(_ttft_handler),
    )
    await adapter_b.bind(
        match_id="m_timeout_test",
        seat_id="seat_1",
        seat_token="st_dummy",
        config={
            "provider": "openai_compatible",
            "model": "deepseek-r1",
            "base_url": "http://127.0.0.1:19999/v1",
            "api_key_ref": "vault:slow",
            "ttft_timeout_sec": 0.2,
            "stream_idle_timeout_sec": 5.0,
            "total_turn_timeout_sec": 0.0,
            "max_retries": 0,
        },
    )
    await adapter_b.on_turn_open(_make_turn_packet("tt_ttft"))
    await asyncio.wait_for(done_b.wait(), timeout=5.0)
    await adapter_b.unbind()

    assert subs_b == []
    assert len(errs_b) == 1
    assert "ttft_timeout_sec (0.2s)" in errs_b[0][2]
    assert "total_turn_timeout_sec" not in errs_b[0][2]


async def test_unlimited_total_turn_allows_long_active_streaming() -> None:
    """With total_turn_timeout_sec=0, active streaming exceeding stream_idle_timeout_sec succeeds."""
    action_json = json.dumps(
        {
            "action_type": "speak",
            "payload": {"text": "深度推理完成后顺利发言"},
            "inner_thought": "慢慢想，不断流就能想完",
        },
        ensure_ascii=False,
    )
    chunks: list[tuple[float, bytes]] = [
        (0.08, _sse_line({"choices": [{"delta": {"reasoning_content": f"推理片段{i} "}}]}))
        for i in range(6)
    ]
    # Total duration ~0.64s, well above stream_idle_timeout_sec=0.25s and ttft_timeout_sec=0.25s
    chunks.append((0.08, _sse_line({"choices": [{"delta": {"content": action_json}}]})))
    chunks.append((0.04, b"data: [DONE]\n\n"))

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_AsyncChunkStream(chunks),
        )

    vault = KeyVault()
    vault.set_key("long_thinker", "sk-test-long-thinker-123456")
    callbacks, submissions, errors, done = _make_callbacks()

    adapter = ApiHostedSeatAdapter(
        callbacks=callbacks,
        key_vault=vault,
        http_transport=httpx.MockTransport(_handler),
    )
    await adapter.bind(
        match_id="m_timeout_test",
        seat_id="seat_1",
        seat_token="st_dummy",
        config={
            "provider": "openai_compatible",
            "model": "qwen3.8-max-0902",
            "base_url": "http://127.0.0.1:19999/v1",
            "api_key_ref": "vault:long_thinker",
            "ttft_timeout_sec": 0.25,
            "stream_idle_timeout_sec": 0.25,
            "total_turn_timeout_sec": 0.0,
            "max_retries": 0,
        },
    )

    await adapter.on_turn_open(_make_turn_packet("tt_long_active"))
    await asyncio.wait_for(done.wait(), timeout=5.0)
    await adapter.unbind()

    assert errors == []
    assert len(submissions) == 1
    assert submissions[0].action_type == "speak"
    assert submissions[0].payload == {"text": "深度推理完成后顺利发言"}


def test_external_cli_mcp_turn_timeout_cap_when_default_unlimited(tmp_path: Path) -> None:
    """When default_turn_timeout_sec=0, API/Human/RuleBot stay unlimited while CLI/MCP keep 300s cap."""
    from server.core.models import AdapterType, TurnPolicy

    god_token = "gt_ext_timeout_test_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    with TestClient(app) as client:
        cr = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "trust_betrayal",
                "title": "按适配器区分超时测试",
                "config": {
                    "preset_id": "duel_1v1_fixed10",
                    "end_mode": "fixed",
                    "min_rounds": 4,
                    "max_rounds": 4,
                    "enable_negotiation": True,
                    "enable_post_game_chat": False,
                },
                "limits": {"default_turn_timeout_sec": 0},
                "seats": [
                    {"seat_id": "seat_1", "display_name": "CLI选手", "adapter_type": "cli"},
                    {"seat_id": "seat_2", "display_name": "真人选手", "adapter_type": "human_web"},
                ],
                "auto_start": False,
            },
        )
        assert cr.status_code == 200, cr.text
        match_id = cr.json()["match"]["match_id"]
        tokens = cr.json()["seat_tokens"]
        actor = app.state.ctx.match_manager._actors[match_id]

        # Direct unit checks on _compute_effective_timeout_sec across adapter types
        orig_adapters = {s.seat_id: s.adapter_type for s in actor.match.seats}
        try:
            actor.match.get_seat("seat_1").adapter_type = AdapterType.API_HOSTED  # type: ignore[union-attr]
            actor.match.get_seat("seat_2").adapter_type = AdapterType.RULE_BOT  # type: ignore[union-attr]
            assert actor._compute_effective_timeout_sec(
                TurnPolicy(mode=TurnMode.SEQUENTIAL, expected_seats=["seat_1"])
            ) == 0
            assert actor._compute_effective_timeout_sec(
                TurnPolicy(mode=TurnMode.SEQUENTIAL, expected_seats=["seat_2"])
            ) == 0
            assert actor._compute_effective_timeout_sec(
                TurnPolicy(mode=TurnMode.SIMULTANEOUS, expected_seats=["seat_1", "seat_2"])
            ) == 0

            actor.match.get_seat("seat_1").adapter_type = AdapterType.CLI  # type: ignore[union-attr]
            actor.match.get_seat("seat_2").adapter_type = AdapterType.MCP  # type: ignore[union-attr]
            assert actor._compute_effective_timeout_sec(
                TurnPolicy(mode=TurnMode.SEQUENTIAL, expected_seats=["seat_1"])
            ) == 300
            assert actor._compute_effective_timeout_sec(
                TurnPolicy(mode=TurnMode.SEQUENTIAL, expected_seats=["seat_2"])
            ) == 300

            # Explicit match-level timeout > 0 applies to CLI/MCP/API, while pure human stays 0
            actor.match.limits.default_turn_timeout_sec = 180
            assert actor._compute_effective_timeout_sec(
                TurnPolicy(mode=TurnMode.SEQUENTIAL, expected_seats=["seat_1"])
            ) == 180
            actor.match.get_seat("seat_2").adapter_type = AdapterType.HUMAN_WEB  # type: ignore[union-attr]
            assert actor._compute_effective_timeout_sec(
                TurnPolicy(mode=TurnMode.SEQUENTIAL, expected_seats=["seat_2"])
            ) == 0
            actor.match.limits.default_turn_timeout_sec = 0
        finally:
            for sid, atype in orig_adapters.items():
                actor.match.get_seat(sid).adapter_type = atype  # type: ignore[union-attr]

        # Live runtime check: Start match -> Round 1 negotiate seat_1 (CLI) gets a 300s deadline!
        assert client.post(f"/api/v1/matches/{match_id}/start", headers=god_headers).status_code == 200
        m1 = client.get(f"/api/v1/matches/{match_id}", headers=god_headers).json()["match"]
        assert m1["current_phase"]["phase_id"] == "negotiate"
        assert m1["current_phase"]["policy"]["expected_seats"] == ["seat_1"]
        assert m1["current_phase"]["deadline_at"] is not None

        # God can still explicitly remove timeout with adjust_timeout(0)
        adj = client.post(
            f"/api/v1/matches/{match_id}/god/timeout",
            headers=god_headers,
            json={"timeout_sec": 0},
        )
        assert adj.status_code == 200
        m1_adj = client.get(f"/api/v1/matches/{match_id}", headers=god_headers).json()["match"]
        assert m1_adj["current_phase"]["deadline_at"] is None

        # seat_1 submits negotiate -> seat_2 (HUMAN_WEB) gets NO deadline!
        w1 = client.get(
            f"/api/v1/matches/{match_id}/seats/seat_1/wait?timeout=1",
            headers={"X-Seat-Token": tokens["seat_1"]},
        ).json()
        assert client.post(
            f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=0",
            headers={"X-Seat-Token": tokens["seat_1"]},
            json={
                "turn_token": w1["turn_packet"]["turn_token"],
                "ack_seq": w1["cursor_seq"],
                "action_type": "negotiate_speak",
                "payload": {"message": "合作愉快", "declared_intent": "trust"},
            },
        ).status_code == 200
        m2 = client.get(f"/api/v1/matches/{match_id}", headers=god_headers).json()["match"]
        assert m2["current_phase"]["policy"]["expected_seats"] == ["seat_2"]
        assert m2["current_phase"]["deadline_at"] is None

        # seat_2 submits negotiate -> simultaneous `choose` with [CLI, HUMAN_WEB] starts with 300s deadline
        w2 = client.get(
            f"/api/v1/matches/{match_id}/seats/seat_2/wait?timeout=1",
            headers={"X-Seat-Token": tokens["seat_2"]},
        ).json()
        assert client.post(
            f"/api/v1/matches/{match_id}/seats/seat_2/actions?wait_next=0",
            headers={"X-Seat-Token": tokens["seat_2"]},
            json={
                "turn_token": w2["turn_packet"]["turn_token"],
                "ack_seq": w2["cursor_seq"],
                "action_type": "negotiate_speak",
                "payload": {"message": "好", "declared_intent": "trust"},
            },
        ).status_code == 200
        m3 = client.get(f"/api/v1/matches/{match_id}", headers=god_headers).json()["match"]
        assert m3["current_phase"]["phase_id"] == "choose"
        assert m3["current_phase"]["deadline_at"] is not None

        # Once CLI seat_1 submits in simultaneous `choose`, only HUMAN_WEB seat_2 remains -> deadline clears!
        w1_ch = client.get(
            f"/api/v1/matches/{match_id}/seats/seat_1/wait?timeout=1",
            headers={"X-Seat-Token": tokens["seat_1"]},
        ).json()
        assert client.post(
            f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=0",
            headers={"X-Seat-Token": tokens["seat_1"]},
            json={
                "turn_token": w1_ch["turn_packet"]["turn_token"],
                "ack_seq": w1_ch["cursor_seq"],
                "action_type": "commit_choice",
                "payload": {"choice": "trust", "use_double_stake": False},
            },
        ).status_code == 200
        m3_after = client.get(f"/api/v1/matches/{match_id}", headers=god_headers).json()["match"]
        assert m3_after["current_phase"]["phase_id"] == "choose"
        assert m3_after["current_phase"]["deadline_at"] is None


# ============================================================================
# 2. Server-Persisted Lineup / Roster Templates Tests
# ============================================================================


def test_lineup_presets_crud_auth_and_zero_secret_persistence(tmp_path: Path) -> None:
    god_token = "gt_lineup_presets_test_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    with TestClient(app) as client:
        # Unauthenticated / seat-token calls are rejected
        assert client.get("/api/v1/god/lineups").status_code == 401
        assert client.get("/api/v1/god/lineups", headers={"X-Seat-Token": "st_fake1234"}).status_code == 403

        # Initially empty
        r0 = client.get("/api/v1/god/lineups", headers=god_headers)
        assert r0.status_code == 200
        assert r0.json() == {"lineups": []}

        # Create preset while attempting to smuggle raw API keys at multiple nesting depths
        create_payload = {
            "name": "六巨头混战",
            "description": "4 API + 2 CLI 常用阵容",
            "seats": [
                {
                    "display_name": "Qwen-Max",
                    "avatar_color": "#D97757",
                    "adapter_type": "api_hosted",
                    "model_label": "qwen3.8-max-0902",
                    "provider": "openai_compatible",
                    "model": "qwen3.8-max-0902",
                    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                    "api_key_ref": "vault:dashscope",
                    "reasoning_effort": "high",
                    "proxy_mode": "direct",
                    "total_turn_timeout_sec": 0,
                    "voice_id": "zh-qwen-clone",
                    "brand": "qwen",
                    "api_key": "sk-top-secret-must-never-save-1111",
                    "inline_api_key": "sk-inline-secret-must-never-save-2222",
                    "raw_api_key": "sk-raw-secret-must-never-save-3333",
                    "inline_key": "sk-short-inline-must-never-save-4444",
                    "adapter_config": {
                        "api_key": "sk-nested-secret-must-never-save-5555",
                        "inline_api_key": "xai-nested-secret-must-never-save-6666",
                    },
                },
                {
                    "display_name": "Grok-4",
                    "adapter_type": "api_hosted",
                    "provider": "openai_compatible",
                    "model": "grok-4",
                    "key_ref": "vault:xai",
                    "adapter_config": {
                        "base_url": "https://api.x.ai/v1",
                        "raw_api_key": "xai-nested-raw-secret-7777",
                    },
                },
            ],
        }
        r_create = client.post("/api/v1/god/lineups", headers=god_headers, json=create_payload)
        assert r_create.status_code == 200, r_create.text
        created = r_create.json()["lineup"]
        lid = created["id"]
        assert lid.startswith("lp_") and len(lid) == 11
        assert created["name"] == "六巨头混战"
        assert created["description"] == "4 API + 2 CLI 常用阵容"
        assert created["updated_at"]
        assert len(created["seats"]) == 2

        seat0 = created["seats"][0]
        assert seat0["display_name"] == "Qwen-Max"
        assert seat0["api_key_ref"] == "vault:dashscope"
        assert seat0["reasoning_effort"] == "high"
        assert seat0["total_turn_timeout_sec"] == 0
        assert seat0["voice_id"] == "zh-qwen-clone"
        assert seat0["brand"] == "qwen"
        for forbidden in ("api_key", "inline_api_key", "raw_api_key", "inline_key", "adapter_config"):
            assert forbidden not in seat0

        # Fallback extraction of key_ref + safe nested base_url works without leaking nested secrets
        seat1 = created["seats"][1]
        assert seat1["api_key_ref"] == "vault:xai"
        assert seat1["base_url"] == "https://api.x.ai/v1"
        assert "raw_api_key" not in seat1

        # Verify raw JSON on disk has ZERO secrets
        disk_path = settings.resolved_data_dir / "lineup_presets.json"
        assert disk_path.is_file()
        disk_text = disk_path.read_text(encoding="utf-8")
        for leaked in (
            "sk-top-secret-must-never-save-1111",
            "sk-inline-secret-must-never-save-2222",
            "sk-raw-secret-must-never-save-3333",
            "sk-short-inline-must-never-save-4444",
            "sk-nested-secret-must-never-save-5555",
            "xai-nested-secret-must-never-save-6666",
            "xai-nested-raw-secret-7777",
            '"api_key"',
            '"inline_api_key"',
            '"raw_api_key"',
            '"inline_key"',
        ):
            assert leaked not in disk_text

        # Upsert existing id updates in place
        r_upd = client.post(
            "/api/v1/god/lineups",
            headers=god_headers,
            json={
                "id": lid,
                "name": "六巨头混战 v2",
                "description": "更新后说明",
                "seats": [
                    {
                        "display_name": "Claude-Opus",
                        "adapter_type": "cli",
                        "brand": "claude",
                        "api_key": "sk-ant-never-persist-9999",
                    }
                ],
            },
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["lineup"]["id"] == lid
        assert r_upd.json()["lineup"]["name"] == "六巨头混战 v2"
        assert "sk-ant-never-persist-9999" not in disk_path.read_text(encoding="utf-8")

        # GET lists exactly 1 updated preset
        r_list = client.get("/api/v1/god/lineups", headers=god_headers)
        assert r_list.status_code == 200
        assert len(r_list.json()["lineups"]) == 1
        assert r_list.json()["lineups"][0]["name"] == "六巨头混战 v2"

        # Validation rejects blank name
        r_bad = client.post(
            "/api/v1/god/lineups",
            headers=god_headers,
            json={"name": "   ", "seats": []},
        )
        assert r_bad.status_code == 422

        # DELETE removes preset; second DELETE returns 404
        r_del = client.delete(f"/api/v1/god/lineups/{lid}", headers=god_headers)
        assert r_del.status_code == 200
        assert r_del.json() == {"deleted": True, "id": lid}

        r_del_404 = client.delete(f"/api/v1/god/lineups/{lid}", headers=god_headers)
        assert r_del_404.status_code == 404


def test_lineup_presets_corrupt_json_backup_and_archetype_allowlist(tmp_path: Path) -> None:
    """Corrupt lineup_presets.json is backed up to `.corrupt` (never silently wiped) and `archetype` persists."""
    from server.storage.presets_store import LineupPresetsStore

    path = tmp_path / "data" / "lineup_presets.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    corrupt_v1 = '{"version": 1, "lineups": [ {BROKEN JSON'
    path.write_text(corrupt_v1, encoding="utf-8")

    store = LineupPresetsStore(path)
    saved = store.upsert_lineup(
        name="博弈论双雄",
        description="固定博弈人格测试",
        seats=[
            {
                "display_name": "扳机手",
                "avatar_color": "#B5453A",
                "adapter_type": "rule_bot",
                "archetype": "grim_trigger",
                "api_key": "sk-must-not-save",
            },
            {
                "display_name": "宽容派",
                "avatar_color": "#4E7A51",
                "adapter_type": "rule_bot",
                "adapter_config": {"archetype": "generous_tft"},
            },
        ],
    )

    # First corrupt file was backed up intact as `.corrupt`
    backup1 = path.with_name("lineup_presets.json.corrupt")
    assert backup1.is_file()
    assert backup1.read_text(encoding="utf-8") == corrupt_v1

    # Saved preset preserves `archetype` and strips raw secrets
    assert saved["seats"][0]["archetype"] == "grim_trigger"
    assert saved["seats"][1]["archetype"] == "generous_tft"
    assert "api_key" not in saved["seats"][0]
    reloaded = store.list_lineups()
    assert len(reloaded) == 1
    assert reloaded[0]["seats"][0]["archetype"] == "grim_trigger"

    # A second corruption creates a timestamped `.corrupt.*` backup without clobbering the first backup!
    corrupt_v2 = "NOT VALID JSON #2"
    path.write_text(corrupt_v2, encoding="utf-8")
    assert store.list_lineups() == []
    assert backup1.read_text(encoding="utf-8") == corrupt_v1
    extra_backups = [p for p in path.parent.glob("lineup_presets.json.corrupt.*")]
    assert len(extra_backups) == 1
    assert extra_backups[0].read_text(encoding="utf-8") == corrupt_v2


# ============================================================================
# 3. Pluggable Voice-Cloning & OpenAI-Compatible TTS Bridge Tests
# ============================================================================


def test_tts_config_browser_fallback_and_openai_compatible_and_custom_clone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    god_token = "gt_tts_bridge_test_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    recorded_requests: list[tuple[str, dict[str, str], dict[str, Any]]] = []

    def _mock_tts_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        recorded_requests.append((str(request.url), dict(request.headers), body))
        if "/v1/audio/speech" in str(request.url):
            return httpx.Response(
                200,
                headers={"Content-Type": "audio/mpeg"},
                content=b"ID3\x04\x00mock-mp3-audio-bytes",
            )
        return httpx.Response(
            200,
            headers={"Content-Type": "audio/wav"},
            content=b"RIFF\x24\x00\x00\x00WAVEfmt mock-wav-clone",
        )

    app.state.tts_http_transport = httpx.MockTransport(_mock_tts_handler)

    with TestClient(app) as client:
        # Auth guard enforced
        assert client.get("/api/v1/god/tts/config").status_code == 401
        assert client.post("/api/v1/god/tts/speak", json={"text": "hi"}).status_code == 401

        # Default config is browser mode
        r_def = client.get("/api/v1/god/tts/config", headers=god_headers)
        assert r_def.status_code == 200
        cfg0 = r_def.json()["config"]
        assert cfg0["mode"] == "browser"
        assert cfg0["moderator_voice"] == "zh-narrator"
        assert cfg0["default_voice"] == "alloy"
        assert cfg0["speed"] == 1.0

        # Browser mode /speak returns HTTP 400 so frontend falls back to Web Speech
        r_browser = client.post(
            "/api/v1/god/tts/speak",
            headers=god_headers,
            json={"text": "天黑请闭眼", "kind": "moderator"},
        )
        assert r_browser.status_code == 400
        assert "browser" in r_browser.json()["error"].lower()
        assert recorded_requests == []

        # Invalid URL scheme rejected
        r_bad_url = client.put(
            "/api/v1/god/tts/config",
            headers=god_headers,
            json={"mode": "custom_clone", "base_url": "file:///etc/passwd"},
        )
        assert r_bad_url.status_code == 422

        # Store API key in KeyVault
        r_key = client.post(
            "/api/v1/god/keys",
            headers=god_headers,
            json={"key_name": "tts_openai", "api_key": "sk-tts-vault-secret-998877"},
        )
        assert r_key.status_code == 200

        # --- Mode A: openai_compatible (with secret smuggling attempt in PUT body) ---
        r_put_oai = client.put(
            "/api/v1/god/tts/config",
            headers=god_headers,
            json={
                "mode": "openai_compatible",
                "base_url": "http://127.0.0.1:8880",
                "api_key_ref": "vault:tts_openai",
                "api_key": "sk-raw-tts-must-not-persist",
                "inline_api_key": "sk-inline-tts-must-not-persist",
                "model": "tts-1-hd",
                "moderator_voice": "zh-narrator-pro",
                "default_voice": "alloy",
                "seat_voices": {"seat_1": "nova", "Grok-4": "onyx"},
                "speed": 1.15,
                "timeout_sec": 15.0,
            },
        )
        assert r_put_oai.status_code == 200, r_put_oai.text
        tts_disk = (settings.resolved_data_dir / "tts_config.json").read_text(encoding="utf-8")
        assert "sk-raw-tts-must-not-persist" not in tts_disk
        assert "sk-inline-tts-must-not-persist" not in tts_disk
        assert '"api_key"' not in tts_disk

        # 1) Moderator narration uses moderator_voice and clips text to 500 chars
        long_text = "天黑请闭眼。" * 120
        r_mod = client.post(
            "/api/v1/god/tts/speak",
            headers=god_headers,
            json={"text": long_text, "seat_id": "moderator", "kind": "moderator"},
        )
        assert r_mod.status_code == 200, r_mod.text
        assert r_mod.headers["content-type"].startswith("audio/mpeg")
        assert r_mod.content.startswith(b"ID3")
        url_1, hdrs_1, body_1 = recorded_requests[-1]
        assert url_1 == "http://127.0.0.1:8880/v1/audio/speech"
        assert hdrs_1["authorization"] == "Bearer sk-tts-vault-secret-998877"
        assert body_1["model"] == "tts-1-hd"
        assert body_1["voice"] == "zh-narrator-pro"
        assert body_1["speed"] == 1.15
        assert body_1["response_format"] == "mp3"
        assert len(body_1["input"]) == 500

        # 2) Explicit voice_id overrides moderator/seat voice
        r_explicit = client.post(
            "/api/v1/god/tts/speak",
            headers=god_headers,
            json={"text": "测试覆盖音色", "seat_id": "moderator", "kind": "moderator", "voice_id": "shimmer"},
        )
        assert r_explicit.status_code == 200
        assert recorded_requests[-1][2]["voice"] == "shimmer"

        # 3) seat_id lookup -> seat_name lookup -> default_voice fallback
        assert client.post(
            "/api/v1/god/tts/speak",
            headers=god_headers,
            json={"text": "一号发言", "seat_id": "seat_1", "seat_name": "Grok-4"},
        ).status_code == 200
        assert recorded_requests[-1][2]["voice"] == "nova"

        assert client.post(
            "/api/v1/god/tts/speak",
            headers=god_headers,
            json={"text": "二号发言", "seat_id": "seat_2", "seat_name": "Grok-4"},
        ).status_code == 200
        assert recorded_requests[-1][2]["voice"] == "onyx"

        assert client.post(
            "/api/v1/god/tts/speak",
            headers=god_headers,
            json={"text": "三号发言", "seat_id": "seat_3", "seat_name": "Unknown"},
        ).status_code == 200
        assert recorded_requests[-1][2]["voice"] == "alloy"

        # 4) Avoid double `/v1/audio/speech` when user already pasted full endpoint path
        assert client.put(
            "/api/v1/god/tts/config",
            headers=god_headers,
            json={
                "mode": "openai_compatible",
                "base_url": "http://127.0.0.1:8880/v1/audio/speech",
                "api_key_ref": "vault:tts_openai",
            },
        ).status_code == 200
        assert client.post(
            "/api/v1/god/tts/speak",
            headers=god_headers,
            json={"text": "不重复拼接路径"},
        ).status_code == 200
        assert recorded_requests[-1][0] == "http://127.0.0.1:8880/v1/audio/speech"

        # 5) Non-`*_API_KEY` env ref is blocked by KeyVault security rule (401, no outbound request)
        monkeypatch.setenv("GITHUB_TOKEN", "ghp_forbidden_tts_secret")
        before_count = len(recorded_requests)
        assert client.put(
            "/api/v1/god/tts/config",
            headers=god_headers,
            json={
                "mode": "openai_compatible",
                "base_url": "http://127.0.0.1:8880",
                "api_key_ref": "env:GITHUB_TOKEN",
            },
        ).status_code == 200
        r_forbid = client.post(
            "/api/v1/god/tts/speak",
            headers=god_headers,
            json={"text": "拒绝泄漏环境变量"},
        )
        assert r_forbid.status_code == 401
        assert len(recorded_requests) == before_count

        # --- Mode B: custom_clone (IndexTTS-2.5 / Qwen3-TTS / CosyVoice / GPT-SoVITS) ---
        r_put_clone = client.put(
            "/api/v1/god/tts/config",
            headers=god_headers,
            json={
                "mode": "custom_clone",
                "base_url": "http://127.0.0.1:9880/tts",
                "api_key_ref": "",
                "moderator_voice": "clone_narrator_zh",
                "default_voice": "clone_default",
                "seat_voices": {"seat_4": "clone_wolf_voice"},
                "speed": 0.95,
            },
        )
        assert r_put_clone.status_code == 200

        r_clone_mod = client.post(
            "/api/v1/god/tts/speak",
            headers=god_headers,
            json={"text": "狼人请睁眼，商议今晚的刀口。", "seat_id": "moderator", "kind": "moderator"},
        )
        assert r_clone_mod.status_code == 200, r_clone_mod.text
        assert r_clone_mod.headers["content-type"].startswith("audio/wav")
        assert r_clone_mod.content.startswith(b"RIFF")
        url_c, hdrs_c, body_c = recorded_requests[-1]
        assert url_c == "http://127.0.0.1:9880/tts"
        assert "authorization" not in hdrs_c
        assert body_c == {
            "text": "狼人请睁眼，商议今晚的刀口。",
            "voice": "clone_narrator_zh",
            "voice_id": "clone_narrator_zh",
            "seat_id": "moderator",
            "kind": "moderator",
            "speed": 0.95,
        }


def test_tts_upstream_401_and_403_return_502_with_dedicated_error_code(tmp_path: Path) -> None:
    """Upstream TTS 401/403 must map to HTTP 502 + ERR_UPSTREAM_AUTH_FAILED (never 401 ERR_UNAUTHORIZED)."""
    god_token = "gt_tts_upstream_auth_0123456789ab"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    status_to_return = {"code": 401}

    def _auth_fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_to_return["code"], json={"error": "invalid upstream key"})

    app.state.tts_http_transport = httpx.MockTransport(_auth_fail_handler)

    with TestClient(app) as client:
        assert client.put(
            "/api/v1/god/tts/config",
            headers=god_headers,
            json={
                "mode": "openai_compatible",
                "base_url": "http://127.0.0.1:8880",
            },
        ).status_code == 200

        for upstream_code in (401, 403):
            status_to_return["code"] = upstream_code
            resp = client.post(
                "/api/v1/god/tts/speak",
                headers=god_headers,
                json={"text": "测试上游鉴权失败"},
            )
            assert resp.status_code == 502, resp.text
            body = resp.json()
            assert body["error_code"] == ErrorCode.ERR_UPSTREAM_AUTH_FAILED.value
            assert str(upstream_code) in body["message"]

        # Contrast: invalid God token still returns HTTP 401 ERR_UNAUTHORIZED
        bad_god = client.post(
            "/api/v1/god/tts/speak",
            headers={"X-God-Token": "gt_wrong_token"},
            json={"text": "无效上帝令牌"},
        )
        assert bad_god.status_code == 401
        assert bad_god.json()["error_code"] == ErrorCode.ERR_UNAUTHORIZED.value


def test_tts_bridge_loopback_bypass_and_upstream_proxy(tmp_path: Path) -> None:
    cfg_settings = Settings(data_dir=tmp_path / "data", upstream_proxy="http://127.0.0.1:7890")
    bridge = TtsBridge(config_path=cfg_settings.tts_config_path, settings=cfg_settings)

    # Loopback targets strictly bypass proxy (`trust_env=False`, no proxy attached)
    loop_client = bridge._build_httpx_client("http://127.0.0.1:9880/tts", 10.0)
    assert loop_client._trust_env is False
    assert loop_client._mounts == {}

    local_client = bridge._build_httpx_client("http://localhost:8880/v1/audio/speech", 10.0)
    assert local_client._trust_env is False
    assert local_client._mounts == {}

    # Non-loopback targets honor `settings.upstream_proxy`
    remote_client = bridge._build_httpx_client("https://api.openai.com/v1/audio/speech", 10.0)
    assert remote_client._trust_env is False
    assert getattr(remote_client._transport, "_pool", None) is not None


# ============================================================================
# 4. OpenAPI Snapshot Parity Test
# ============================================================================


def test_openapi_json_matches_live_app_schema(tmp_path: Path) -> None:
    settings = load_settings(data_dir=tmp_path / "data")
    reg = PluginRegistry()
    reg.discover()
    live_schema = create_app(settings=settings, registry=reg).openapi()
    snapshot_path = REPO_ROOT / "docs" / "openapi.json"
    assert snapshot_path.is_file()
    snapshot_schema = json.loads(snapshot_path.read_text(encoding="utf-8"))

    assert snapshot_schema == live_schema
    for expected_path in (
        "/api/v1/god/lineups",
        "/api/v1/god/lineups/{lineup_id}",
        "/api/v1/god/model-presets",
        "/api/v1/god/model-presets/{preset_id}",
        "/api/v1/god/tts/config",
        "/api/v1/god/tts/speak",
    ):
        assert expected_path in snapshot_schema["paths"]


# ============================================================================
# 5. Permanent Local KeyVault & Per-Model Multi-Slot Presets
# ============================================================================


def test_key_vault_persists_locally_across_restarts_for_arbitrary_names(tmp_path: Path) -> None:
    """Keys stored via POST /api/v1/god/keys persist by default to data/key_vault.json,
    survive server restarts even for non-*_API_KEY names (e.g. 'yp', '中转站'),
    while inline_api_key stays memory-only and env: non-*_API_KEY remains blocked.
    """
    god_token = "gt_keyvault_persist_test_0123456789abcdef"
    data_dir = tmp_path / "data"
    god_headers = {"X-God-Token": god_token}

    # Session 1: store keys via REST API (default persist_local=True)
    settings1 = load_settings(project_root=tmp_path, data_dir=data_dir, god_token=god_token)
    reg1 = PluginRegistry()
    reg1.discover()
    app1 = create_app(settings=settings1, registry=reg1)

    with TestClient(app1) as client1:
        # New key with empty api_key MUST be rejected with 422
        r_empty = client1.post(
            "/api/v1/god/keys",
            headers=god_headers,
            json={"key_name": "no_secret", "api_key": "", "base_url": "https://ai.yp.mk/v1"},
        )
        assert r_empty.status_code == 422

        r1 = client1.post(
            "/api/v1/god/keys",
            headers=god_headers,
            json={
                "key_name": "yp",
                "api_key": "sk-yp-permanent-secret-9988",
                "provider": "openai_compatible",
                "base_url": "https://ai.yp.mk/v1/chat/completions",
            },
        )
        assert r1.status_code == 200, r1.text
        assert r1.json()["key_ref"] == "vault:yp"
        assert r1.json()["persisted"] is True
        assert r1.json()["provider"] == "openai_compatible"
        assert r1.json()["base_url"] == "https://ai.yp.mk/v1"

        # Update base_url/provider WITHOUT re-pasting api_key preserves original secret!
        r1_upd = client1.post(
            "/api/v1/god/keys",
            headers=god_headers,
            json={
                "key_name": "yp",
                "api_key": "",
                "provider": "openai_compatible",
                "base_url": "https://ai.yp.mk/v1/",
            },
        )
        assert r1_upd.status_code == 200, r1_upd.text
        assert r1_upd.json()["base_url"] == "https://ai.yp.mk/v1"

        r2 = client1.post(
            "/api/v1/god/keys",
            headers=god_headers,
            json={
                "key_name": "百炼",
                "api_key": "sk-bailian-permanent-secret-7766",
                "provider": "openai_compatible",
                "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            },
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["key_ref"] == "vault:百炼"

        # Inline key passed during match creation MUST remain memory-only (never written to key_vault.json)
        cr = client1.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "trust_betrayal",
                "seats": [
                    {
                        "display_name": "A",
                        "adapter_type": "api_hosted",
                        "adapter_config": {
                            "provider": "openai_compatible",
                            "model": "gpt-test",
                            "base_url": "https://example.invalid/v1",
                            "inline_api_key": "sk-transient-inline-only-1122",
                        },
                    },
                    {"display_name": "B", "adapter_type": "rule_bot"},
                ],
                "auto_start": False,
            },
        )
        assert cr.status_code == 200, cr.text

    vault_file = data_dir / "key_vault.json"
    assert vault_file.is_file()
    raw_vault = vault_file.read_text(encoding="utf-8")
    assert "sk-yp-permanent-secret-9988" in raw_vault
    assert "sk-bailian-permanent-secret-7766" in raw_vault
    assert "sk-transient-inline-only-1122" not in raw_vault

    # Session 2 (simulated server restart): keys auto-load from data/key_vault.json
    settings2 = load_settings(project_root=tmp_path, data_dir=data_dir, god_token=god_token)
    vault2 = KeyVault(settings=settings2)
    assert vault2.get_key("vault:yp") == "sk-yp-permanent-secret-9988"
    assert vault2.get_key("vault:百炼") == "sk-bailian-permanent-secret-7766"
    # Security boundary still blocks env: prefix for non-*_API_KEY names!
    assert vault2.get_key("env:yp") is None
    assert vault2.get_key("vault:seat_1_inline") is None

    reg2 = PluginRegistry()
    reg2.discover()
    app2 = create_app(settings=settings2, registry=reg2)
    with TestClient(app2) as client2:
        listed = client2.get("/api/v1/god/keys", headers=god_headers).json()["keys"]
        by_ref = {item["key_ref"]: item for item in listed}
        assert "vault:yp" in by_ref
        assert by_ref["vault:yp"]["source"] == "local"
        assert by_ref["vault:yp"]["provider"] == "openai_compatible"
        assert by_ref["vault:yp"]["base_url"] == "https://ai.yp.mk/v1"
        assert "sk-yp-permanent-secret-9988" not in json.dumps(listed)
        assert "vault:百炼" in by_ref
        assert by_ref["vault:百炼"]["source"] == "local"
        assert by_ref["vault:百炼"]["base_url"] == "https://dashscope.aliyuncs.com/compatible-mode/v1"

        # Deleting removes from memory AND data/key_vault.json
        d1 = client2.delete("/api/v1/god/keys/yp", headers=god_headers)
        assert d1.status_code == 200 and d1.json()["deleted"] is True

    # Session 3: deleted key stays gone, remaining key still present
    vault3 = KeyVault(settings=load_settings(project_root=tmp_path, data_dir=data_dir))
    assert vault3.get_key("vault:yp") is None
    assert vault3.get_key("vault:百炼") == "sk-bailian-permanent-secret-7766"

    # Regression: pasting inline_api_key during create_match OR handoff MUST NEVER overwrite a shared named vault key!
    settings4 = load_settings(project_root=tmp_path, data_dir=data_dir, god_token=god_token)
    reg4 = PluginRegistry()
    reg4.discover()
    app4 = create_app(settings=settings4, registry=reg4)
    with TestClient(app4) as client4:
        r_shared = client4.post(
            "/api/v1/god/keys",
            headers=god_headers,
            json={
                "key_name": "shared_relay",
                "api_key": "sk-original-grok-key-288e",
                "provider": "openai_compatible",
                "base_url": "https://relay.example.invalid/v1",
            },
        )
        assert r_shared.status_code == 200

        # Create match with seat_1 passing BOTH api_key_ref='vault:shared_relay' AND inline_api_key='sk-other-gpt-key-b0cc'
        m_res = client4.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "trust_betrayal",
                "seats": [
                    {
                        "display_name": "GPT",
                        "adapter_type": "api_hosted",
                        "adapter_config": {
                            "provider": "openai_compatible",
                            "model": "gpt-6-luna",
                            "base_url": "https://relay.example.invalid/v1",
                            "api_key_ref": "vault:shared_relay",
                            "inline_api_key": "sk-other-gpt-key-b0cc",
                        },
                    },
                    {
                        "display_name": "Grok",
                        "adapter_type": "api_hosted",
                        "adapter_config": {
                            "provider": "openai_compatible",
                            "model": "grok-4.6",
                            "base_url": "https://relay.example.invalid/v1",
                            "api_key_ref": "vault:shared_relay",
                        },
                    },
                ],
                "auto_start": False,
            },
        )
        assert m_res.status_code == 200, m_res.text
        mid = m_res.json()["match"]["match_id"]

        # Handoff seat_1 passing BOTH api_key_ref='vault:shared_relay' AND inline_api_key='sk-third-key-9999'
        h_res = client4.post(
            f"/api/v1/matches/{mid}/god/seats/seat_1/handoff",
            headers=god_headers,
            json={
                "adapter_type": "api_hosted",
                "adapter_config": {
                    "provider": "openai_compatible",
                    "model": "gpt-6-luna",
                    "base_url": "https://relay.example.invalid/v1",
                    "api_key_ref": "vault:shared_relay",
                    "inline_api_key": "sk-third-key-9999",
                },
            },
        )
        assert h_res.status_code == 200, h_res.text

        # `vault:shared_relay` MUST remain untouched (still Grok's key) and ephemeral _inline_* keys hidden from /god/keys!
        listed4 = client4.get("/api/v1/god/keys", headers=god_headers).json()["keys"]
        assert not any(k["name"].startswith("_inline_") for k in listed4)
        assert app4.state.ctx.key_vault.get_key("vault:shared_relay") == "sk-original-grok-key-288e"

    vault5 = KeyVault(settings=load_settings(project_root=tmp_path, data_dir=data_dir))
    assert vault5.get_key("vault:shared_relay") == "sk-original-grok-key-288e"


def test_model_presets_per_brand_crud_secret_stripping_and_corrupt_backup(tmp_path: Path) -> None:
    """Per-model multi-slot templates persist under data/model_presets.json, group cleanly
    by brand, allow multiple templates per brand, strip all raw secrets, and back up corrupt files.
    """
    from server.storage.presets_store import ModelPresetsStore

    god_token = "gt_model_presets_test_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    with TestClient(app) as client:
        assert client.get("/api/v1/god/model-presets").status_code == 401
        assert client.get("/api/v1/god/model-presets", headers={"X-Seat-Token": "st_fake"}).status_code == 403
        assert client.get("/api/v1/god/model-presets", headers=god_headers).json() == {"presets": []}

        # Save TWO templates under 'gpt' and ONE under 'deepseek' (including forbidden raw secrets!)
        r_gpt1 = client.post(
            "/api/v1/god/model-presets",
            headers=god_headers,
            json={
                "brand": "GPT",
                "name": "中转·高思考",
                "seat": {
                    "display_name": "GPT",
                    "avatar_color": "#10A37F",
                    "adapter_type": "api_hosted",
                    "provider": "openai_compatible",
                    "model": "gpt-6-luna",
                    "base_url": "https://ai.yp.mk/v1",
                    "api_key_ref": "vault:yp",
                    "reasoning_effort": "high",
                    "total_turn_timeout_sec": 0,
                    "api_key": "sk-MUST-NOT-BE-SAVED-1111",
                    "inline_api_key": "sk-MUST-NOT-BE-SAVED-2222",
                },
            },
        )
        assert r_gpt1.status_code == 200, r_gpt1.text
        gpt1 = r_gpt1.json()["preset"]
        assert gpt1["brand"] == "gpt"
        assert gpt1["seat"]["api_key_ref"] == "vault:yp"
        assert "api_key" not in gpt1["seat"]
        assert "inline_api_key" not in gpt1["seat"]

        r_gpt2 = client.post(
            "/api/v1/god/model-presets",
            headers=god_headers,
            json={
                "brand": "gpt",
                "name": "官方·极速",
                "seat": {
                    "display_name": "GPT",
                    "avatar_color": "#10A37F",
                    "adapter_type": "api_hosted",
                    "provider": "openai_compatible",
                    "model": "gpt-5-mini",
                    "base_url": "",
                    "api_key_ref": "vault:openai",
                    "reasoning_effort": "none",
                },
            },
        )
        assert r_gpt2.status_code == 200, r_gpt2.text

        r_ds = client.post(
            "/api/v1/god/model-presets",
            headers=god_headers,
            json={
                "brand": "deepseek",
                "name": "百炼·Flash",
                "seat": {
                    "display_name": "DeepSeek",
                    "avatar_color": "#4D6BFE",
                    "adapter_type": "api_hosted",
                    "provider": "openai_compatible",
                    "model": "deepseek-v4.1-flash-1017",
                    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                    "api_key_ref": "vault:bailian",
                    "reasoning_effort": "high",
                },
            },
        )
        assert r_ds.status_code == 200, r_ds.text

        # All 3 listed; brand filter returns exact group
        all_items = client.get("/api/v1/god/model-presets", headers=god_headers).json()["presets"]
        assert len(all_items) == 3
        gpt_items = client.get("/api/v1/god/model-presets?brand=gpt", headers=god_headers).json()["presets"]
        assert len(gpt_items) == 2
        assert {x["name"] for x in gpt_items} == {"中转·高思考", "官方·极速"}

        # Disk file contains zero raw secrets
        disk_raw = settings.model_presets_path.read_text(encoding="utf-8")
        assert "sk-MUST-NOT-BE-SAVED-1111" not in disk_raw
        assert "sk-MUST-NOT-BE-SAVED-2222" not in disk_raw
        assert "vault:yp" in disk_raw

        # Overwrite existing preset by id
        r_upd = client.post(
            "/api/v1/god/model-presets",
            headers=god_headers,
            json={
                "id": gpt1["id"],
                "brand": "gpt",
                "name": "中转·高思考 v2",
                "seat": {**gpt1["seat"], "reasoning_effort": "medium"},
            },
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["preset"]["id"] == gpt1["id"]
        assert r_upd.json()["preset"]["seat"]["reasoning_effort"] == "medium"

        # Delete preset -> 200, second delete -> 404
        assert client.delete(f"/api/v1/god/model-presets/{gpt1['id']}", headers=god_headers).status_code == 200
        assert client.delete(f"/api/v1/god/model-presets/{gpt1['id']}", headers=god_headers).status_code == 404

    # Corrupt file backup safety check
    corrupt_path = tmp_path / "data" / "model_presets_corrupt.json"
    corrupt_path.write_text("{BROKEN JSON", encoding="utf-8")
    store = ModelPresetsStore(corrupt_path)
    assert store.list_presets() == []
    assert corrupt_path.with_name("model_presets_corrupt.json.corrupt").is_file()
