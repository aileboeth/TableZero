"""Lobby, game catalog, match creation, start, and prompt routes (`/api/v1/...`)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from server.api.deps import (
    AppContext,
    extract_bearer_or_header,
    format_seat_prompt_bundle,
    get_ctx,
    is_loopback_host,
    is_token_handout_allowed,
    isolate_inline_key,
    require_god,
    resolve_request_base_url,
)
from server.core.errors import ForbiddenSeatError, UnauthorizedError
from server.core.models import AdapterType, MatchLimits, MatchStatus

router = APIRouter(prefix="/api/v1", tags=["lobby"])


class CreateSeatBody(BaseModel):
    seat_id: str | None = None
    display_name: str
    avatar_color: str | None = None
    adapter_type: AdapterType = AdapterType.RULE_BOT
    model_label: str | None = None
    adapter_config: dict[str, Any] = Field(default_factory=dict)


class CreateMatchBody(BaseModel):
    game_id: str
    title: str | None = None
    seed: int | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    seats: list[CreateSeatBody]
    limits: MatchLimits | None = None
    auto_start: bool = False


@router.get("/bootstrap")
async def get_bootstrap(request: Request, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Localhost-only bootstrap endpoint providing god_token and runtime metadata to Web UI."""
    client_host = request.client.host if request.client else None
    if not is_loopback_host(client_host):
        raise ForbiddenSeatError("Bootstrap endpoint is restricted to local loopback.")
    if not is_token_handout_allowed(request, ctx.settings):
        raise ForbiddenSeatError("Bootstrap only answers this server's own pages (cross-origin request refused).")
    return {
        "ok": True,
        "god_token": ctx.settings.god_token,
        "base_url": resolve_request_base_url(request, ctx.settings),
        "cli_path": str(ctx.settings.cli_script_path),
        "mcp_path": str(ctx.settings.mcp_script_path),
        "version": "0.1.0",
    }


@router.get("/games")
async def list_games(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    manifests = [m.model_dump(mode="json") for m in ctx.registry.list_manifests()]
    return {"games": manifests}


@router.get("/games/{game_id}")
async def get_game(game_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    plugin = ctx.registry.get(game_id)
    return plugin.manifest.model_dump(mode="json")


@router.get("/matches")
async def list_matches(
    status: MatchStatus | None = Query(default=None),
    game_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    items = await ctx.match_manager.list_matches(status=status, game_id=game_id, limit=limit)
    enriched: list[dict[str, Any]] = []
    for item in items:
        cur_phase = item.get("current_phase") or {}
        enriched.append(
            {
                **item,
                "seat_count": len(item.get("seats") or []),
                "current_round_no": int(cur_phase.get("round_no", 0)),
                "current_phase_id": cur_phase.get("phase_id"),
                "current_phase_label": cur_phase.get("phase_label"),
                "current_turn_seq": int(item.get("turn_seq", 0)),
                "last_event_seq": int(item.get("event_seq", 0)),
            }
        )
    return {"matches": enriched}


@router.post("/matches")
async def create_match(
    body: CreateMatchBody,
    request: Request,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    # Pasted runtime API keys go to their own in-memory vault slots, never into seat config
    seats_payload: list[dict[str, Any]] = []
    for idx, s in enumerate(body.seats, start=1):
        seat_dict = s.model_dump(mode="python")
        seat_dict["adapter_config"] = isolate_inline_key(ctx, seat_dict.get("adapter_config"), f"create_{idx}")
        seats_payload.append(seat_dict)

    actor, plain_tokens = await ctx.match_manager.create_match(
        game_id=body.game_id,
        title=body.title,
        config=body.config,
        seats_spec=seats_payload,
        seed=body.seed,
        limits=body.limits,
        auto_start=body.auto_start,
    )

    base_url = resolve_request_base_url(request, ctx.settings)
    prompts = {
        s.seat_id: format_seat_prompt_bundle(actor, s.seat_id, base_url=base_url)
        for s in actor.match.seats
    }
    match_dict = actor.build_match_summary_locked()
    # Attach plaintext seat_token only in local God creation response
    for seat_entry in match_dict["seats"]:
        sid = seat_entry["seat_id"]
        if sid in plain_tokens:
            seat_entry["seat_token"] = plain_tokens[sid]

    return {
        "match": match_dict,
        "seat_tokens": plain_tokens,
        "prompts": prompts,
    }


@router.get("/matches/{match_id}")
async def get_match(
    match_id: str,
    request: Request,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)

    # Allow God (loopback + god_token) or a valid seat_token of this match (sanitized)
    god_tok = extract_bearer_or_header(request, header_name="x-god-token", allow_query_param=True)
    client_host = request.client.host if request.client else None
    if god_tok and god_tok == ctx.settings.god_token and is_loopback_host(client_host):
        return {"match": actor.build_match_summary_locked()}

    seat_tok = extract_bearer_or_header(request, header_name="x-seat-token", allow_query_param=True)
    if seat_tok:
        seat = actor.resolve_seat_by_token(seat_tok)
        if seat is not None:
            summary = await actor.get_match_summary_for_seat(seat.seat_id)
            return {"match": summary}

    raise UnauthorizedError("Valid god_token or seat_token required.")


@router.post("/matches/{match_id}/start")
async def start_match(
    match_id: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    await actor.start_match()
    return {"match": actor.build_match_summary_locked()}


@router.get("/matches/{match_id}/prompts")
async def get_match_prompts(
    match_id: str,
    request: Request,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    base_url = resolve_request_base_url(request, ctx.settings)
    prompts = {
        s.seat_id: format_seat_prompt_bundle(actor, s.seat_id, base_url=base_url)
        for s in actor.match.seats
    }
    return {"match_id": match_id, "prompts": prompts}
