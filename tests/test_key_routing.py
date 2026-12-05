"""Where stored API keys may be sent, and who may read the god token.

1. A vault key bound to a Base URL is only ever sent to that URL (seat copies / stale
   template URLs are ignored), so editing the URL once in the vault updates every template.
2. A seat without an explicit key never sends the implicit default env key to a third party.
3. Pasted keys are isolated on every route that accepts seat configs.
4. The god token is never handed to other local origins.
5. Deleting keys never edits the user's own `.env` files.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from server.adapters.api_hosted import ApiHostedSeatAdapter, KeyVault, discover_provider_models
from server.app import create_app
from server.config import load_settings
from server.core.errors import ArenaError, ErrorCode
from server.core.registry import PluginRegistry


async def _bound_adapter(vault: KeyVault, config: dict) -> ApiHostedSeatAdapter:
    adapter = ApiHostedSeatAdapter(key_vault=vault)
    await adapter.bind("m_test", "s1", "st_test", config)
    return adapter


async def test_vault_bound_url_wins_over_seat_copy() -> None:
    vault = KeyVault()
    vault.set_key("yp-gpt", "sk-yp-secret-111111", base_url="https://ai.yp.mk/v1")

    stale = await _bound_adapter(
        vault,
        {"provider": "openai_compatible", "model": "gpt-5", "api_key_ref": "vault:yp-gpt",
         "base_url": "https://old-relay.example.com/v1"},
    )
    assert stale._effective_base_url() == "https://ai.yp.mk/v1"
    assert stale._resolve_api_key() == "sk-yp-secret-111111"

    # Editing the URL in the vault moves every seat using that key
    vault.set_key("yp-gpt", "", base_url="https://new.yp.mk/v1")
    assert stale._effective_base_url() == "https://new.yp.mk/v1"

    # A key without a bound URL keeps using the seat's URL
    vault.set_key("plain", "sk-plain-222222")
    plain = await _bound_adapter(
        vault,
        {"model": "gpt-5", "api_key_ref": "vault:plain", "base_url": "https://relay.example.com/v1"},
    )
    assert plain._effective_base_url() == "https://relay.example.com/v1"

    # A pasted inline key follows the seat URL, never a vault binding
    inline = await _bound_adapter(
        vault,
        {"model": "gpt-5", "api_key": "sk-inline-333333", "api_key_ref": "vault:yp-gpt",
         "base_url": "https://relay.example.com/v1"},
    )
    assert inline._effective_base_url() == "https://relay.example.com/v1"


async def test_implicit_env_key_never_goes_to_third_party(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-openai-do-not-leak")
    monkeypatch.setenv("XAI_API_KEY", "xai-env-do-not-leak")
    vault = KeyVault()

    relay = await _bound_adapter(vault, {"model": "gpt-5", "base_url": "https://relay.example.com/v1"})
    with pytest.raises(ArenaError) as exc:
        relay._resolve_api_key()
    assert exc.value.error_code == ErrorCode.ERR_UNAUTHORIZED

    lookalike = await _bound_adapter(vault, {"model": "grok-4", "base_url": "https://api.x.ai.attacker.example/v1"})
    with pytest.raises(ArenaError):
        lookalike._resolve_api_key()

    official = await _bound_adapter(vault, {"model": "gpt-5"})
    assert official._resolve_api_key() == "sk-env-openai-do-not-leak"
    grok = await _bound_adapter(vault, {"model": "grok-4", "base_url": "https://api.x.ai/v1"})
    assert grok._resolve_api_key() == "xai-env-do-not-leak"


async def test_expired_inline_key_explains_itself() -> None:
    adapter = await _bound_adapter(KeyVault(), {"model": "gpt-5", "api_key_ref": "vault:_inline_create_1_abc123"})
    with pytest.raises(ArenaError) as exc:
        adapter._resolve_api_key()
    assert "重启" in exc.value.message


async def test_discover_uses_vault_bound_url_not_request_url() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "gpt-5"}]})

    vault = KeyVault()
    vault.set_key("yp-gpt", "sk-yp-secret-111111", base_url="https://ai.yp.mk/v1")
    res = await discover_provider_models(
        base_url="https://other-relay.example.com/v1",
        api_key_ref="vault:yp-gpt",
        key_vault=vault,
        http_transport=httpx.MockTransport(handler),
    )
    assert res["base_url"] == "https://ai.yp.mk/v1"
    assert [r.url.host for r in seen] == ["ai.yp.mk"]


def _app(tmp_path: Path, god_token: str):
    dist = tmp_path / "web" / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<html><head></head><body>App</body></html>", encoding="utf-8")
    settings = load_settings(project_root=tmp_path, data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    return create_app(settings=settings, registry=reg)


async def test_god_token_not_handed_to_other_local_origins(tmp_path: Path) -> None:
    god_token = "gt_origin_test_0123456789abcdef"
    app = _app(tmp_path, god_token)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as client:
            for evil in ("http://localhost:3000", "http://127.0.0.1:9999", "null", "https://evil.example"):
                r = await client.get("/api/v1/bootstrap", headers={"Origin": evil})
                assert r.status_code in (400, 403), evil
                assert god_token not in r.text
                page = await client.get("/", headers={"Origin": evil})
                assert god_token not in page.text

            same = await client.get("/api/v1/bootstrap", headers={"Origin": "http://127.0.0.1:8765"})
            assert same.json()["god_token"] == god_token
            plain = await client.get("/api/v1/bootstrap")
            assert plain.json()["god_token"] == god_token
            dev = await client.get("/api/v1/bootstrap", headers={"Origin": "http://localhost:5173"})
            assert dev.json()["god_token"] == god_token


def test_key_routes_names_delete_and_inline_isolation(tmp_path: Path) -> None:
    god_token = "gt_keys_routes_0123456789abcdef"
    (tmp_path / ".env.local").write_text('RELAY_API_KEY="sk-from-env-local-444444"\n', encoding="utf-8")
    app = _app(tmp_path, god_token)
    h = {"X-God-Token": god_token}
    with TestClient(app) as client:
        assert client.post("/api/v1/god/keys", headers=h, json={"key_name": "a/b", "api_key": "sk-x-555555"}).status_code == 422
        assert client.post("/api/v1/god/keys", headers=h, json={"key_name": "_inline_x", "api_key": "sk-x-555555"}).status_code == 422

        # .env.local keys: deleting from the web UI never edits the user's file
        r = client.delete("/api/v1/god/keys/RELAY_API_KEY", headers=h)
        assert r.json()["deleted"] is False and r.json().get("reason")
        assert "RELAY_API_KEY" in (tmp_path / ".env.local").read_text(encoding="utf-8")

        # ...but its URL can be edited without re-pasting the key, and POST returns the same
        # canonical key_ref (`env:RELAY_API_KEY`) as GET /god/keys
        r = client.post("/api/v1/god/keys", headers=h,
                        json={"key_name": "RELAY_API_KEY", "api_key": "", "base_url": "https://relay.example.com/v1"})
        assert r.status_code == 200, r.text
        assert r.json()["key_ref"] == "env:RELAY_API_KEY"
        listed = {k["name"]: k for k in client.get("/api/v1/god/keys", headers=h).json()["keys"]}
        assert listed["RELAY_API_KEY"]["key_ref"] == "env:RELAY_API_KEY"
        assert app.state.ctx.key_vault.get_key("env:RELAY_API_KEY") == "sk-from-env-local-444444"
        assert app.state.ctx.key_vault.get_key_meta("RELAY_API_KEY")["base_url"] == "https://relay.example.com/v1"

        # Deleting the edited override must STILL leave the user's .env.local untouched
        d = client.delete("/api/v1/god/keys/RELAY_API_KEY", headers=h)
        assert d.status_code == 200 and d.json()["deleted"] is True and d.json().get("fallback_env") is True
        assert 'RELAY_API_KEY="sk-from-env-local-444444"' in (tmp_path / ".env.local").read_text(encoding="utf-8")
        assert app.state.ctx.key_vault.get_key("env:RELAY_API_KEY") == "sk-from-env-local-444444"
        assert app.state.ctx.key_vault.get_key_meta("RELAY_API_KEY") == {}

        cr = client.post("/api/v1/matches", headers=h, json={
            "game_id": "trust_betrayal",
            "seats": [
                {"display_name": "A", "adapter_type": "rule_bot"},
                {"display_name": "B", "adapter_type": "rule_bot"},
            ],
        })
        assert cr.status_code == 200, cr.text
        mid = cr.json()["match"]["match_id"]
        sid = cr.json()["match"]["seats"][0]["seat_id"]

        # The generic command route isolates pasted keys like the handoff route does
        r = client.post(f"/api/v1/matches/{mid}/god/command", headers=h, json={
            "command": "swap_seat_adapter",
            "target_seat_id": sid,
            "params": {"adapter_type": "api_hosted",
                       "adapter_config": {"model": "gpt-5", "inline_api_key": "sk-pasted-666666"}},
        })
        assert r.status_code == 200, r.text
        actor = client.portal.call(app.state.ctx.match_manager.get_actor, mid)
        seat_cfg = actor.match.get_seat(sid).adapter_config
        assert "inline_api_key" not in seat_cfg and "api_key" not in seat_cfg
        assert seat_cfg["api_key_ref"].startswith("vault:_inline_")
        assert app.state.ctx.key_vault.get_key(seat_cfg["api_key_ref"]) == "sk-pasted-666666"


async def test_implicit_default_key_bound_url_never_leaks_to_official_host() -> None:
    vault = KeyVault()
    vault.set_key("OPENAI_API_KEY", "sk-relay-only-777777", base_url="https://my-relay.example.com/v1")

    # Implicit seat with no URL follows the bound URL of OPENAI_API_KEY instead of api.openai.com
    implicit_default = await _bound_adapter(vault, {"provider": "openai_compatible", "model": "gpt-5"})
    assert implicit_default._effective_base_url() == "https://my-relay.example.com/v1"
    assert implicit_default._resolve_api_key() == "sk-relay-only-777777"

    # Seat pinned to api.openai.com must NOT receive a key bound to my-relay.example.com
    pinned_official = await _bound_adapter(
        vault,
        {"provider": "openai_compatible", "model": "gpt-5", "base_url": "https://api.openai.com/v1"},
    )
    with pytest.raises(ArenaError) as exc:
        pinned_official._resolve_api_key()
    assert exc.value.error_code == ErrorCode.ERR_UNAUTHORIZED

    # Keyless local loopback must NOT receive a key bound to a remote relay
    local_ollama = await _bound_adapter(
        vault,
        {"provider": "openai_compatible", "model": "llama3", "base_url": "http://127.0.0.1:11434/v1"},
    )
    assert local_ollama._resolve_api_key() == "local-no-key"

    # Model discovery without explicit api_key_ref follows the same rule
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "gpt-5"}]})

    res = await discover_provider_models(
        provider="openai_compatible",
        key_vault=vault,
        http_transport=httpx.MockTransport(handler),
    )
    assert res["base_url"] == "https://my-relay.example.com/v1"
    assert [r.url.host for r in seen] == ["my-relay.example.com"]

    with pytest.raises(ArenaError) as exc2:
        await discover_provider_models(
            provider="openai_compatible",
            base_url="https://api.openai.com/v1",
            key_vault=vault,
            http_transport=httpx.MockTransport(handler),
        )
    assert exc2.value.error_code == ErrorCode.ERR_UNAUTHORIZED


async def test_god_token_not_handed_to_8765_when_running_on_8766(tmp_path: Path) -> None:
    god_token = "gt_port_shift_0123456789abcdef"
    app = _app(tmp_path, god_token)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8766") as client:
            other_port = await client.get("/api/v1/bootstrap", headers={"Origin": "http://127.0.0.1:8765"})
            assert other_port.status_code == 403
            assert god_token not in other_port.text
            same_port = await client.get("/api/v1/bootstrap", headers={"Origin": "http://127.0.0.1:8766"})
            assert same_port.json()["god_token"] == god_token
