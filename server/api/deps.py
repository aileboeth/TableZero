"""Shared FastAPI dependencies, auth guards, and AppContext for TableZero API."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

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


def is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    return host.lower() in LOOPBACK_HOSTS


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
    """Enforce dual check for all God endpoints: loopback origin (127.0.0.1/::1) + god_token."""
    ctx = get_ctx(request)
    client_host = request.client.host if request.client else None
    if not is_loopback_host(client_host):
        raise ForbiddenSeatError(
            f"God endpoints are restricted to local loopback (127.0.0.1); got '{client_host}'."
        )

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
    """Derive actual local base_url from incoming request host/port (supports auto-probed ports)."""
    host = request.url.hostname or settings.host
    port = request.url.port or settings.port
    scheme = request.url.scheme or "http"
    return f"{scheme}://{host}:{port}"
