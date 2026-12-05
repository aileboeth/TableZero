"""Shared FastAPI dependencies, auth guards, and AppContext for TableZero API."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request

from server.api.ws_hub import WsHub
from server.config import Settings
from server.core.adapter_api import (
    KeyVaultProtocol,
    PromptGeneratorProtocol,
    SeatManagerProtocol,
)
from server.core.errors import ForbiddenSeatError, UnauthorizedError
from server.core.match_actor import MatchActor
from server.core.match_manager import MatchManager
from server.core.registry import PluginRegistry
from server.core.replay import ReplayEngine
from server.storage.event_log import EventLogStore
from server.storage.sqlite_store import SqliteStore

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})
ALLOWED_HOST_HEADER_NAMES: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
TESTCLIENT_HOST_HEADER_NAMES: frozenset[str] = frozenset({"testserver", "testclient"})


@dataclass
class AppContext:
    settings: Settings
    registry: PluginRegistry
    store: SqliteStore
    event_log: EventLogStore
    key_vault: KeyVaultProtocol
    prompt_generator: PromptGeneratorProtocol
    seat_manager: SeatManagerProtocol
    ws_hub: WsHub
    match_manager: MatchManager
    replay_engine: ReplayEngine


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def isolate_inline_key(ctx: AppContext, adapter_config: dict[str, Any] | None, slot_hint: str) -> dict[str, Any]:
    """Move a pasted raw key out of a seat config into its own in-memory vault slot.

    Every route that accepts seat configs (create, handoff, generic command, fork) must use
    this, so a raw key never sits in seat config and never overwrites a shared named key.
    The slot lives in memory only: after a restart the seat must be handed a key again.
    """
    cfg = dict(adapter_config or {})
    inline_key = cfg.pop("inline_api_key", None)
    alt_key = cfg.pop("api_key", None)
    raw = inline_key if isinstance(inline_key, str) and inline_key.strip() else alt_key
    if isinstance(raw, str) and raw.strip():
        safe_hint = "".join(ch for ch in slot_hint if ch.isalnum() or ch in "_-")[:48] or "seat"
        name = f"_inline_{safe_hint}_{secrets.token_hex(3)}"
        ctx.key_vault.set_key(name, raw.strip(), persist_local=False)
        cfg["api_key_ref"] = f"vault:{name}"
    return cfg


def is_token_handout_allowed(request: Request, settings: Settings) -> bool:
    """Only hand the god token to this server's own pages.

    Browsers send `Origin` on every cross-origin fetch. Without this check any other page on
    localhost (another dev server, another local tool) could read the token through the
    permissive loopback CORS rule and then use the stored keys.
    """
    origin = request.headers.get("origin")
    if origin is None:
        return True
    value = origin.strip().rstrip("/")
    if not value or value.lower() == "null":
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    own_host = (request.headers.get("host") or "").strip().lower()
    if parts.netloc.lower() == own_host and parts.scheme.lower() in ("http", "https"):
        return True
    allowed = {o.strip().rstrip("/").lower() for o in settings.dev_cors_origins}
    return value.lower() in allowed


def is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    return host.lower() in LOOPBACK_HOSTS


def parse_host_header(raw_host: str | None) -> tuple[str, int | None] | None:
    """Safely parse an HTTP/WS `Host` header into `(hostname, optional_port)`.

    Supports `host`, `host:port`, `[::1]`, `[::1]:port`, and bare `::1`.
    Returns `None` on empty, malformed, or ambiguous authority strings.
    """
    if not raw_host:
        return None
    value = raw_host.strip()
    if not value:
        return None
    if any(ch.isspace() or ord(ch) < 0x20 or ch in ",@/\\?#" for ch in value):
        return None

    if value.startswith("["):
        close_idx = value.find("]")
        if close_idx <= 1:
            return None
        ipv6_host = value[1:close_idx].lower()
        rest = value[close_idx + 1 :]
        if not rest:
            return (ipv6_host, None)
        if not rest.startswith(":"):
            return None
        port_str = rest[1:]
        if not (port_str.isascii() and port_str.isdigit()):
            return None
        port = int(port_str)
        if not (1 <= port <= 65535):
            return None
        return (ipv6_host, port)

    if value == "::1":
        return ("::1", None)

    if value.count(":") > 1:
        return None

    if ":" in value:
        host_part, port_str = value.split(":", 1)
        if not host_part or not (port_str.isascii() and port_str.isdigit()):
            return None
        port = int(port_str)
        if not (1 <= port <= 65535):
            return None
        return (host_part.lower(), port)

    return (value.lower(), None)


def is_valid_host_header(raw_host: str | None, *, client_host: str | None = None) -> bool:
    """Validate HTTP/WS `Host` header against DNS-rebinding attacks.

    Allows `127.0.0.1`, `localhost`, `[::1]`/`::1`, and allows `testserver`/`testclient`
    ONLY when the ASGI client address is Starlette's in-process `"testclient"`.
    """
    parsed = parse_host_header(raw_host)
    if parsed is None:
        return False
    hostname, _port = parsed
    if hostname in ALLOWED_HOST_HEADER_NAMES:
        return True
    if (client_host or "").lower() == "testclient" and hostname in TESTCLIENT_HOST_HEADER_NAMES:
        return True
    return False


def is_valid_ws_origin(raw_origin: str | None, *, client_host: str | None = None) -> bool:
    """Validate optional WebSocket `Origin` header (when present, must be local loopback)."""
    if raw_origin is None:
        return True
    value = raw_origin.strip()
    if not value or value.lower() == "null":
        return False
    if any(ch.isspace() or ord(ch) < 0x20 or ch in ",@" for ch in value):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return False
    return is_valid_host_header(parts.netloc, client_host=client_host)


def extract_bearer_or_header(
    request: Request,
    *,
    header_name: str,
    allow_query_param: bool = False,
) -> str:
    val = request.headers.get(header_name, "").strip()
    if val:
        return val
    auth = request.headers.get("authorization", "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    if allow_query_param:
        q = request.query_params.get("token", "").strip()
        if q:
            return q
    return ""


def require_god(request: Request) -> AppContext:
    """Enforce dual check for all God endpoints: loopback origin + valid Host + god_token."""
    ctx = get_ctx(request)
    client_host = request.client.host if request.client else None
    if not is_loopback_host(client_host):
        raise ForbiddenSeatError(
            f"God endpoints are restricted to local loopback (127.0.0.1); got '{client_host}'."
        )
    if not is_valid_host_header(request.headers.get("host"), client_host=client_host):
        raise ForbiddenSeatError("God endpoints reject non-loopback Host headers.")

    token = extract_bearer_or_header(request, header_name="x-god-token", allow_query_param=True)
    if not token:
        # Check if caller sent X-Seat-Token trying to access a God endpoint -> 403
        seat_hdr = request.headers.get("x-seat-token", "").strip()
        if seat_hdr:
            raise ForbiddenSeatError("Seat tokens cannot access God endpoints.")
        raise UnauthorizedError("Missing god_token.")

    if token.startswith("st_"):
        raise ForbiddenSeatError("Seat tokens cannot access God endpoints.")

    if token != ctx.settings.god_token:
        raise UnauthorizedError("Invalid god_token.")
    return ctx


def extract_seat_token(request: Request) -> str:
    token = extract_bearer_or_header(request, header_name="x-seat-token", allow_query_param=True)
    if not token:
        raise UnauthorizedError("Missing seat_token.")
    return token


def format_seat_prompt_bundle(
    actor: MatchActor,
    seat_id: str,
    *,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Build SeatPromptBundle compatible with both cli/arena.py and web/src/core/types.ts."""
    seat = actor.match.get_seat(seat_id)
    info = actor.get_join_prompts_for_seat(seat_id, base_url=base_url)
    prompts = info.get("prompts") or {}
    return {
        "seat_id": seat_id,
        "display_name": seat.display_name if seat else seat_id,
        "token_available": info.get("token_available", False),
        "needs_rotate": info.get("needs_rotate", False),
        "seat_token": info.get("seat_token"),
        "powershell": prompts.get("powershell", ""),
        "powershell_file": prompts.get("powershell", ""),
        "powershell_b64": prompts.get("powershell_b64") or prompts.get("powershell", ""),
        "bash": prompts.get("bash", ""),
        "mcp": prompts.get("mcp", ""),
        "join_command": prompts.get("join_command_ps", ""),
        "join_command_ps": prompts.get("join_command_ps", ""),
        "join_command_bash": prompts.get("join_command_bash", ""),
        "nudge_command": prompts.get("nudge_command_ps", ""),
        "nudge_command_ps": prompts.get("nudge_command_ps", ""),
        "prompts": prompts,
    }


def resolve_request_base_url(request: Request, settings: Settings) -> str:
    """Derive actual local loopback base_url from validated incoming Host/port."""
    client_host = request.client.host if request.client else None
    raw_host = request.headers.get("host")
    scheme = request.url.scheme or "http"
    parsed = parse_host_header(raw_host)
    if parsed is not None and is_valid_host_header(raw_host, client_host=client_host):
        hostname, port_from_hdr = parsed
        port = port_from_hdr or request.url.port or settings.port
    else:
        hostname = settings.host
        port = settings.port
    host_fmt = f"[{hostname}]" if ":" in hostname and not hostname.startswith("[") else hostname
    return f"{scheme}://{host_fmt}:{port}"
