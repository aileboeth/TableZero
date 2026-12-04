"""Security & backend regression tests covering:
1. [HIGH #1] Strict HTTP/WS `Host` header & WebSocket `Origin` validation against DNS rebinding.
2. [HIGH #2] Prevent API key exfiltration in `discover_provider_models` & `KeyVault` `env:` resolution.
3. [LOW #5] `SeatManager.nudge_seat` and God nudge routes honoring active request `base_url` port.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from server.adapters.api_hosted import KeyVault, discover_provider_models
from server.api.deps import is_valid_host_header, is_valid_ws_origin, parse_host_header
from server.app import create_app
from server.config import load_settings
from server.core.errors import ArenaError, ErrorCode
from server.core.registry import PluginRegistry


# ============================================================================
# 1. [HIGH #1] Host Header & WebSocket Origin Validation
# ============================================================================


def test_parse_and_validate_host_and_ws_origin_helpers() -> None:
    # Valid loopback Host headers
    assert parse_host_header("127.0.0.1") == ("127.0.0.1", None)
    assert parse_host_header("127.0.0.1:8765") == ("127.0.0.1", 8765)
    assert parse_host_header("LOCALHOST:8766") == ("localhost", 8766)
    assert parse_host_header("[::1]") == ("::1", None)
    assert parse_host_header("[::1]:8765") == ("::1", 8765)
    assert parse_host_header("::1") == ("::1", None)

    for valid_h in ("127.0.0.1", "127.0.0.1:8765", "localhost", "localhost:3000", "[::1]", "[::1]:8765", "::1"):
        assert is_valid_host_header(valid_h, client_host="127.0.0.1") is True
        assert is_valid_host_header(valid_h, client_host="::1") is True

    # Starlette TestClient `testserver` is ONLY valid when ASGI client_host == "testclient"
    assert is_valid_host_header("testserver", client_host="testclient") is True
    assert is_valid_host_header("testserver:80", client_host="testclient") is True
    assert is_valid_host_header("testserver", client_host="127.0.0.1") is False
    assert is_valid_host_header("testclient", client_host="127.0.0.1") is False

    # Malicious / malformed Host headers MUST be rejected
    bad_hosts = [
        None,
        "",
        "   ",
        "evil.example",
        "evil.example:8765",
        "127.0.0.1.evil.example",
        "localhost.evil.example:8765",
        "evil.example@127.0.0.1:8765",
        "127.0.0.1, evil.example",
        "0.0.0.0:8765",
        "[::ffff:127.0.0.1]:8765",
        "[::1]:0",
        "[::1]:70000",
        "[::1]extra",
        "127.0.0.1:",
        "127.0.0.1:abc",
    ]
    for bad in bad_hosts:
        assert is_valid_host_header(bad, client_host="127.0.0.1") is False, f"Expected reject for {bad!r}"
        assert is_valid_host_header(bad, client_host="testclient") is False, f"Expected reject for {bad!r}"

    # WebSocket Origin validation
    assert is_valid_ws_origin(None, client_host="127.0.0.1") is True
    assert is_valid_ws_origin("http://127.0.0.1:8765", client_host="127.0.0.1") is True
    assert is_valid_ws_origin("http://localhost:5173", client_host="127.0.0.1") is True
    assert is_valid_ws_origin("https://[::1]:8765", client_host="::1") is True
    assert is_valid_ws_origin("http://testserver", client_host="testclient") is True
    assert is_valid_ws_origin("http://testserver", client_host="127.0.0.1") is False

    for bad_origin in (
        "",
        "null",
        "http://evil.example",
        "http://evil.example:8765",
        "https://127.0.0.1.evil.example",
        "file://",
        "http://127.0.0.1:8765/extra/path",
    ):
        assert is_valid_ws_origin(bad_origin, client_host="127.0.0.1") is False


async def test_http_dns_rebinding_host_rejected_across_all_routes(tmp_path: Path) -> None:
    god_token = "gt_dns_rebind_secret_00112233445566778899"
    dist_dir = tmp_path / "web" / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><head><title>TableZero</title></head><body>App</body></html>",
        encoding="utf-8",
    )

    settings = load_settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        god_token=god_token,
        host="127.0.0.1",
        port=8765,
    )
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)

    async with app.router.lifespan_context(app):
        # Simulate real loopback TCP socket (client_host == "127.0.0.1")
        tcp_transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 54321))
        async with httpx.AsyncClient(transport=tcp_transport, base_url="http://127.0.0.1:8765") as client:
            # 1. Forged DNS-rebinding Host headers + spoofed `Host: testserver` over real socket -> 400
            for forged_host in ("evil.example", "evil.example:8765", "testserver", "127.0.0.1.nip.io:8765"):
                for path in ("/", "/api/v1/bootstrap", "/health", "/api/v1/games"):
                    resp = await client.get(path, headers={"Host": forged_host})
                    assert resp.status_code == 400, f"{path} with Host={forged_host} returned {resp.status_code}"
                    assert god_token not in resp.text
                    assert "__TABLEZERO_GOD_TOKEN__" not in resp.text

            # 2. Legitimate loopback Host headers succeed cleanly
            for good_host, expected_base in (
                ("127.0.0.1:8765", "http://127.0.0.1:8765"),
                ("localhost:8765", "http://localhost:8765"),
                ("[::1]:8765", "http://[::1]:8765"),
            ):
                r_boot = await client.get("/api/v1/bootstrap", headers={"Host": good_host})
                assert r_boot.status_code == 200
                assert r_boot.json()["god_token"] == god_token
                assert r_boot.json()["base_url"] == expected_base

                r_root = await client.get("/", headers={"Host": good_host})
                assert r_root.status_code == 200
                assert god_token in r_root.text

                r_health = await client.get("/health", headers={"Host": good_host})
                assert r_health.status_code == 200
                assert r_health.json()["base_url"] == expected_base


def test_websocket_rejects_bad_host_and_bad_origin_before_accept(tmp_path: Path) -> None:
    god_token = "gt_ws_rebind_secret_abcdef0123456789"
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
                "game_id": "space_impostor",
                "title": "WS Host Guard Test",
                "config": {"preset_id": "compact_4p"},
                "seats": [
                    {"seat_id": f"seat_{i}", "display_name": f"P{i}", "adapter_type": "cli"}
                    for i in range(1, 5)
                ],
            },
        )
        assert cr.status_code == 200
        match_id = cr.json()["match"]["match_id"]
        seat_token = cr.json()["seat_tokens"]["seat_1"]

        # 1. Default TestClient WS works
        with client.websocket_connect(f"/ws/matches/{match_id}?role=god&token={god_token}") as ws_ok:
            snap = ws_ok.receive_json()
            assert snap["frame_type"] == "snapshot.full"

        # 2. Loopback Host + Loopback Origin works (including IPv6 [::1]:8765)
        for host_hdr, origin_hdr in (
            ("127.0.0.1:8765", "http://127.0.0.1:8765"),
            ("localhost:8765", "http://localhost:5173"),
            ("[::1]:8765", "http://[::1]:8765"),
        ):
            with client.websocket_connect(
                f"/ws/matches/{match_id}?role=seat&token={seat_token}",
                headers={"Host": host_hdr, "Origin": origin_hdr},
            ) as ws_loop:
                snap_seat = ws_loop.receive_json()
                assert snap_seat["frame_type"] == "snapshot.full"

        # 3. Evil Host header on God or Seat WS is rejected BEFORE accept()
        for bad_host in ("evil.example", "evil.example:8765"):
            with pytest.raises(WebSocketDisconnect) as exc_god:
                with client.websocket_connect(
                    f"/ws/matches/{match_id}?role=god&token={god_token}",
                    headers={"Host": bad_host},
                ):
                    pass
            assert exc_god.value.code == 4003

            with pytest.raises(WebSocketDisconnect) as exc_seat:
                with client.websocket_connect(
                    f"/ws/matches/{match_id}?role=seat&token={seat_token}",
                    headers={"Host": bad_host},
                ):
                    pass
            assert exc_seat.value.code == 4003

        # 4. Non-loopback Origin header on WS is rejected BEFORE accept()
        for bad_origin in ("http://evil.example", "https://evil.example:8765", "null"):
            with pytest.raises(WebSocketDisconnect) as exc_orig:
                with client.websocket_connect(
                    f"/ws/matches/{match_id}?role=god&token={god_token}",
                    headers={"Host": "127.0.0.1:8765", "Origin": bad_origin},
                ):
                    pass
            assert exc_orig.value.code == 4003


async def test_websocket_rejects_testserver_host_on_real_loopback_socket(tmp_path: Path) -> None:
    """Verify raw ASGI WS connection from 127.0.0.1 with `Host: testserver` is closed pre-accept."""
    god_token = "gt_ws_raw_socket_test_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)

    sent_events: list[dict[str, Any]] = []

    async def _receive() -> dict[str, Any]:
        return {"type": "websocket.connect"}

    async def _send(message: dict[str, Any]) -> None:
        sent_events.append(message)

    scope = {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "scheme": "ws",
        "path": "/ws/matches/m_dummy",
        "raw_path": b"/ws/matches/m_dummy",
        "query_string": f"role=god&token={god_token}".encode("ascii"),
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 51234),
        "server": ("127.0.0.1", 8765),
    }
    await app(scope, _receive, _send)
    assert not any(ev.get("type") == "websocket.accept" for ev in sent_events)
    assert any(ev.get("type") == "websocket.close" and ev.get("code") == 4003 for ev in sent_events)


# ============================================================================
# 2. [HIGH #2] Prevent API Key Exfiltration in Model Discovery & KeyVault
# ============================================================================


def test_key_vault_blocks_non_api_key_env_variables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_local = tmp_path / ".env.local"
    env_local.write_text(
        'SOME_UNRELATED_TOKEN="tok_secret_from_dotenv_file"\n'
        'SECRET_SIGNING_KEY="sig_secret_not_api_key"\n'
        'CUSTOM_PROVIDER_API_KEY="sk-dotenv-valid-api-key-1234"\n',
        encoding="utf-8",
    )
    settings = load_settings(project_root=tmp_path, data_dir=tmp_path / "data")
    monkeypatch.setenv("SOME_UNRELATED_TOKEN", "tok_secret_from_os_environ")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_super_secret_token_9999")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-valid-env-key-5678")

    vault = KeyVault(settings=settings)

    # Non-`*_API_KEY` env / .env names MUST return None whether prefixed with `env:` or bare
    for forbidden_ref in (
        "env:SOME_UNRELATED_TOKEN",
        "SOME_UNRELATED_TOKEN",
        "env:GITHUB_TOKEN",
        "GITHUB_TOKEN",
        "env:PATH",
        "PATH",
        "env:SECRET_SIGNING_KEY",
        "SECRET_SIGNING_KEY",
    ):
        assert vault.get_key(forbidden_ref) is None, f"{forbidden_ref} must never resolve!"

    # Legitimate `*_API_KEY` env / .env names DO resolve (case-insensitive)
    assert vault.get_key("env:OPENAI_API_KEY") == "sk-openai-valid-env-key-5678"
    assert vault.get_key("openai_api_key") == "sk-openai-valid-env-key-5678"
    assert vault.get_key("env:CUSTOM_PROVIDER_API_KEY") == "sk-dotenv-valid-api-key-1234"

    # In-memory custom keys via `set_key` continue to work via `vault:`, `mem:`, or bare name,
    # UNLESS explicitly queried with `env:` prefix for a non-`_API_KEY` name!
    vault.set_key("my_relay", "sk-mem-relay-abcdef123456")
    vault.set_key("UPPER_CUSTOM", "sk-mem-upper-abcdef123456")
    assert vault.get_key("vault:my_relay") == "sk-mem-relay-abcdef123456"
    assert vault.get_key("mem:my_relay") == "sk-mem-relay-abcdef123456"
    assert vault.get_key("my_relay") == "sk-mem-relay-abcdef123456"
    assert vault.get_key("env:my_relay") is None
    assert vault.get_key("env:UPPER_CUSTOM") is None
    assert vault.get_key("vault:UPPER_CUSTOM") == "sk-mem-upper-abcdef123456"

    # Verify `list_configured_refs()` excludes non-`_API_KEY` env/.env entries and gives `vault:` to custom memory keys
    listed = vault.list_configured_refs()
    listed_names = {item["key_name"] for item in listed}
    assert "SOME_UNRELATED_TOKEN" not in listed_names
    assert "SECRET_SIGNING_KEY" not in listed_names
    assert "GITHUB_TOKEN" not in listed_names
    upper_entry = next(item for item in listed if item["key_name"] == "UPPER_CUSTOM")
    assert upper_entry["ref"] == "vault:UPPER_CUSTOM"
    assert vault.get_key(upper_entry["ref"]) == "sk-mem-upper-abcdef123456"


async def test_discover_models_never_exfiltrates_vault_or_default_keys_to_custom_base_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-openai-secret-do-not-leak")
    monkeypatch.setenv("XAI_API_KEY", "xai-env-grok-secret-do-not-leak")
    monkeypatch.setenv("SOME_UNRELATED_TOKEN", "unrelated-env-secret")

    outbound_requests: list[httpx.Request] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        outbound_requests.append(request)
        return httpx.Response(
            200,
            json={"object": "list", "data": [{"id": "gpt-4o", "owned_by": "test", "created": 1}]},
        )

    transport = httpx.MockTransport(_mock_handler)

    # Case A: Sole key in vault + custom third-party base_url (even matching key name substring!)
    sole_vault = KeyVault()
    sole_vault.set_key("evilrelay", "sk-sole-vault-secret-999999")

    for attacker_url in (
        "https://evilrelay.example.com/v1",
        "https://api.x.ai.attacker.example/v1",
        "https://third-party-proxy.example.org/v1",
    ):
        with pytest.raises(ArenaError) as exc_info:
            await discover_provider_models(
                provider="openai_compatible",
                base_url=attacker_url,
                api_key_ref=None,
                inline_api_key=None,
                key_vault=sole_vault,
                http_transport=transport,
            )
        assert exc_info.value.error_code == ErrorCode.ERR_UNAUTHORIZED

    # Zero outbound requests were made to any attacker URL!
    assert outbound_requests == []

    # Case B: Explicit `env:SOME_UNRELATED_TOKEN` is rejected without making outbound requests
    with pytest.raises(ArenaError) as exc_env:
        await discover_provider_models(
            provider="openai_compatible",
            base_url="https://relay.example.com/v1",
            api_key_ref="env:SOME_UNRELATED_TOKEN",
            key_vault=sole_vault,
            http_transport=transport,
        )
    assert exc_env.value.error_code == ErrorCode.ERR_UNAUTHORIZED
    assert outbound_requests == []

    # Case C: Empty `base_url` (official default OpenAI endpoint) uses `OPENAI_API_KEY` cleanly
    res_official = await discover_provider_models(
        provider="openai_compatible",
        base_url="",
        api_key_ref=None,
        key_vault=sole_vault,
        http_transport=transport,
    )
    assert res_official["ok"] is True
    assert len(outbound_requests) == 1
    assert str(outbound_requests[0].url).startswith("https://api.openai.com/v1/models")
    assert outbound_requests[0].headers["Authorization"] == "Bearer sk-env-openai-secret-do-not-leak"

    # Case D: Custom `base_url` WITH explicit `api_key_ref` succeeds and sends the chosen key
    outbound_requests.clear()
    res_explicit = await discover_provider_models(
        provider="openai_compatible",
        base_url="https://trusted-relay.example.com/v1",
        api_key_ref="vault:evilrelay",
        key_vault=sole_vault,
        http_transport=transport,
    )
    assert res_explicit["ok"] is True
    assert len(outbound_requests) == 1
    assert outbound_requests[0].headers["Authorization"] == "Bearer sk-sole-vault-secret-999999"

    # Case E: REST `/api/v1/god/models` integration check with 1 key in vault + custom base_url -> HTTP 401
    god_token = "gt_models_api_test_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    with TestClient(app) as client:
        sk = client.post(
            "/api/v1/god/keys",
            headers=god_headers,
            json={"key_name": "onlykey", "api_key": "sk-only-vault-key-12345678"},
        )
        assert sk.status_code == 200

        bad_disc = client.post(
            "/api/v1/god/models",
            headers=god_headers,
            json={
                "provider": "openai_compatible",
                "base_url": "https://onlykey.attacker.invalid/v1",
            },
        )
        assert bad_disc.status_code == 401
        assert bad_disc.json()["error_code"] == "ERR_UNAUTHORIZED"


# ============================================================================
# 3. [LOW #5] `SeatManager.nudge_seat` & God Nudge Port Mismatch
# ============================================================================


async def test_nudge_seat_uses_request_loopback_port_8766(tmp_path: Path) -> None:
    god_token = "gt_nudge_port_test_0123456789abcdef"
    # Settings configured on default port 8765, while server actually serves on 8766
    settings = load_settings(
        data_dir=tmp_path / "data",
        host="127.0.0.1",
        port=8765,
        god_token=god_token,
    )
    assert settings.base_url == "http://127.0.0.1:8765"

    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    with TestClient(app, base_url="http://127.0.0.1:8766") as client:
        cr = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "space_impostor",
                "title": "Nudge Port 8766 Test",
                "config": {"preset_id": "compact_4p"},
                "seats": [
                    {"seat_id": f"seat_{i}", "display_name": f"CLI-{i}", "adapter_type": "cli"}
                    for i in range(1, 5)
                ],
            },
        )
        assert cr.status_code == 200
        match_id = cr.json()["match"]["match_id"]

        # 1. Direct `/god/seats/seat_1/nudge` on `:8766`
        r_nudge = client.post(
            f"/api/v1/matches/{match_id}/god/seats/seat_1/nudge",
            headers=god_headers,
        )
        assert r_nudge.status_code == 200
        data = r_nudge.json()
        assert "http://127.0.0.1:8766" in data["nudge_command"]
        assert "http://127.0.0.1:8766" in data["nudge_command_ps"]
        assert "http://127.0.0.1:8766" in data["nudge_command_bash"]
        assert "8765" not in data["nudge_command_ps"]
        assert "8765" not in data["nudge_command_bash"]

        # 2. Generic `/god/command` (`nudge_seat`) on `:8766`
        r_cmd = client.post(
            f"/api/v1/matches/{match_id}/god/command",
            headers=god_headers,
            json={"command": "nudge_seat", "target_seat_id": "seat_1"},
        )
        assert r_cmd.status_code == 200
        cmd_data = r_cmd.json()
        assert "http://127.0.0.1:8766" in cmd_data["nudge_command_ps"]
        assert "http://127.0.0.1:8766" in cmd_data["nudge_command_bash"]

        # 3. Also verify when actor.seat_tokens is empty (post-restart state), SeatManager.nudge_seat
        # itself still uses the passed `base_url="http://127.0.0.1:8766"`!
        ctx = app.state.ctx
        actor = await ctx.match_manager.get_actor(match_id)
        actor.seat_tokens.clear()
        r_after_clear = client.post(
            f"/api/v1/matches/{match_id}/god/seats/seat_1/nudge",
            headers=god_headers,
        )
        assert r_after_clear.status_code == 200
        after_data = r_after_clear.json()
        assert "http://127.0.0.1:8766" in after_data["nudge_command_ps"]
        assert "http://127.0.0.1:8766" in after_data["nudge_command_bash"]

        # 4. Direct `seat_manager.nudge_seat` fallback when `base_url` is omitted uses `settings.base_url`
        fallback_res = await ctx.seat_manager.nudge_seat(match_id, "seat_1")
        assert "http://127.0.0.1:8765" in fallback_res["nudge_command_ps"]
        assert "http://127.0.0.1:8765" in fallback_res["nudge_command_bash"]
