"""God console, fog-of-war view, token rotation, interventions, bookmarks, fork & KeyVault routes.

All endpoints enforce `127.0.0.1` loopback origin + valid `god_token` via `require_god`.
"""

from __future__ import annotations

import secrets
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from server.adapters.api_hosted import KEY_NAME_RE, EPHEMERAL_KEY_PREFIX
from server.adapters.tts_bridge import TtsBridge, TtsBrowserModeError, TtsConfig
from server.api.deps import (
    AppContext,
    format_seat_prompt_bundle,
    isolate_inline_key,
    require_god,
    resolve_request_base_url,
)
from server.core.errors import ErrorCode
from server.core.models import (
    ActionInput,
    AdapterType,
    Bookmark,
    GodControlCommand,
    GodInterventionRequest,
    utc_now,
)
from server.storage.presets_store import LineupPresetsStore, ModelPresetsStore

router = APIRouter(prefix="/api/v1", tags=["god"])


class ReasonBody(BaseModel):
    reason: str = ""


class SkipSeatBody(BaseModel):
    fallback_mode: Literal["plugin_default", "custom_action"] = "plugin_default"
    custom_action: ActionInput | None = None


class OverrideActionBody(BaseModel):
    action_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    inner_thought: str = ""


class AdjustTimeoutBody(BaseModel):
    timeout_sec: int = Field(ge=0)


class HandoffSeatBody(BaseModel):
    adapter_type: AdapterType
    adapter_config: dict[str, Any] = Field(default_factory=dict)
    display_name: str | None = None
    model_label: str | None = None


class CreateBookmarkBody(BaseModel):
    event_seq: int = Field(ge=0)
    turn_seq: int | None = None
    tag: str
    note: str = ""


class ForkMatchBody(BaseModel):
    from_turn_seq: int | None = None
    from_event_seq: int | None = None
    seed: int | None = None
    title: str | None = None
    seat_overrides: dict[str, dict[str, Any]] | None = None


class StoreKeyBody(BaseModel):
    key_ref: str | None = None
    key_name: str | None = None
    api_key: str = Field(default="", repr=False)
    provider: Literal["openai_compatible", "anthropic", "gemini"] | None = None
    base_url: str | None = None
    persist_local: bool = True
    persist_env_local: bool = False


class DiscoverModelsBody(BaseModel):
    provider: Literal["openai_compatible", "anthropic", "gemini"] = "openai_compatible"
    base_url: str | None = None
    api_key_ref: str | None = None
    inline_api_key: str | None = Field(default=None, repr=False)
    proxy_mode: Literal["system", "custom", "direct"] = "system"
    include_all: bool = False


class UpsertLineupBody(BaseModel):
    id: str | None = None
    name: str = Field(min_length=1, max_length=60)
    description: str | None = Field(default="", max_length=200)
    seats: list[dict[str, Any]] = Field(default_factory=list)


class UpsertModelPresetBody(BaseModel):
    id: str | None = None
    brand: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=60)
    description: str | None = Field(default="", max_length=200)
    seat: dict[str, Any] = Field(default_factory=dict)


class TtsSpeakBody(BaseModel):
    text: str
    seat_id: str | None = None
    seat_name: str | None = None
    kind: str | None = "speech"
    voice_id: str | None = None


def _get_lineup_store(ctx: AppContext) -> LineupPresetsStore:
    return LineupPresetsStore(ctx.settings.lineup_presets_path)


def _get_model_preset_store(ctx: AppContext) -> ModelPresetsStore:
    return ModelPresetsStore(ctx.settings.model_presets_path)


def _get_tts_bridge(ctx: AppContext, request: Request | None = None) -> TtsBridge:
    transport = getattr(request.app.state, "tts_http_transport", None) if request is not None else None
    return TtsBridge(
        config_path=ctx.settings.tts_config_path,
        settings=ctx.settings,
        key_vault=ctx.key_vault,
        http_transport=transport,
    )


# ------------------------------------------------------------------
# Runtime BYOK KeyVault (never persisted to SQLite/JSONL)
# ------------------------------------------------------------------


@router.post("/god/keys")
async def store_api_key(
    body: StoreKeyBody,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    raw_name = (body.key_name or body.key_ref or "default").strip()
    if raw_name.lower().startswith(("vault:", "mem:", "env:")):
        raw_name = raw_name.split(":", 1)[1].strip()
    if raw_name.startswith(EPHEMERAL_KEY_PREFIX):
        raise HTTPException(status_code=422, detail="以 _inline_ 开头的名称保留给临时粘贴的 Key，请换个名字。")
    if not KEY_NAME_RE.match(raw_name) and not ctx.key_vault.has_key(raw_name):
        raise HTTPException(
            status_code=422,
            detail="密钥名称只能用字母（含中文）、数字、点、下划线和连字符，不能有空格或 /，最多 64 个字符，如 yp-gpt。",
        )
    try:
        masked = ctx.key_vault.set_key(
            raw_name,
            body.api_key.strip(),
            persist_env_local=body.persist_env_local,
            persist_local=body.persist_local,
            provider=body.provider,
            base_url=body.base_url,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    meta_fn = getattr(ctx.key_vault, "get_key_meta", None)
    meta = meta_fn(raw_name) if callable(meta_fn) else {}
    canonical_fn = getattr(ctx.key_vault, "canonical_ref", None)
    key_ref = canonical_fn(raw_name) if callable(canonical_fn) else f"vault:{raw_name}"
    return {
        "key_ref": key_ref,
        "name": raw_name,
        "masked": masked,
        "provider": meta.get("provider", ""),
        "base_url": meta.get("base_url", ""),
        "persisted": bool(body.persist_local or body.persist_env_local),
    }


@router.get("/god/keys")
async def list_api_keys(ctx: AppContext = Depends(require_god)) -> dict[str, Any]:
    raw_list = ctx.key_vault.list_configured_refs()
    normalized = [
        {
            "key_ref": item.get("ref") or item.get("key_ref") or f"vault:{item.get('key_name') or item.get('name', '')}",
            "name": item.get("key_name") or item.get("name") or "",
            "masked": item.get("preview") or item.get("masked") or "****",
            "source": item.get("source", "memory"),
            "provider": item.get("provider", ""),
            "base_url": item.get("base_url", ""),
        }
        for item in raw_list
    ]
    return {"keys": normalized}


@router.post("/god/models")
async def discover_api_models(
    body: DiscoverModelsBody,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    from server.adapters.api_hosted import discover_provider_models

    return await discover_provider_models(
        provider=body.provider,
        base_url=body.base_url,
        api_key_ref=body.api_key_ref,
        inline_api_key=body.inline_api_key,
        proxy_mode=body.proxy_mode,
        include_all=body.include_all,
        key_vault=ctx.key_vault,
        settings=ctx.settings,
    )


@router.delete("/god/keys/{key_name:path}")
async def delete_api_key(
    key_name: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    deleted = ctx.key_vault.delete_key(key_name)
    out: dict[str, Any] = {"deleted": deleted, "key_name": key_name}
    if not deleted and ctx.key_vault.has_key(key_name):
        out["reason"] = "这个 Key 来自 .env / .env.local 或系统环境变量，网页不会改你的配置文件，请手动删除那一行。"
    elif deleted and ctx.key_vault.has_key(key_name):
        out["fallback_env"] = True
        out["reason"] = "已删除本地密钥库里的覆盖配置；原始 Key 仍在 .env / 环境变量中（网页不会修改 .env 文件）。"
    return out


# ------------------------------------------------------------------
# Server-Persisted Lineup / Roster Templates (zero secret persistence)
# ------------------------------------------------------------------


@router.get("/god/lineups")
async def list_lineup_presets(ctx: AppContext = Depends(require_god)) -> dict[str, Any]:
    store = _get_lineup_store(ctx)
    return {"lineups": store.list_lineups()}


@router.post("/god/lineups")
async def upsert_lineup_preset(
    body: UpsertLineupBody,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    store = _get_lineup_store(ctx)
    try:
        lineup = store.upsert_lineup(
            name=body.name,
            description=body.description or "",
            seats=body.seats,
            lineup_id=body.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"lineup": lineup}


@router.delete("/god/lineups/{lineup_id}")
async def delete_lineup_preset(
    lineup_id: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    store = _get_lineup_store(ctx)
    deleted = store.delete_lineup(lineup_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Lineup preset '{lineup_id}' not found.")
    return {"deleted": True, "id": lineup_id}


# ------------------------------------------------------------------
# Server-Persisted Per-Model Multi-Slot Templates (zero secret persistence)
# ------------------------------------------------------------------


@router.get("/god/model-presets")
async def list_model_presets(
    brand: str | None = Query(default=None),
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    store = _get_model_preset_store(ctx)
    return {"presets": store.list_presets(brand=brand)}


@router.post("/god/model-presets")
async def upsert_model_preset(
    body: UpsertModelPresetBody,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    store = _get_model_preset_store(ctx)
    try:
        preset = store.upsert_preset(
            brand=body.brand,
            name=body.name,
            description=body.description or "",
            seat=body.seat,
            preset_id=body.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"preset": preset}


@router.delete("/god/model-presets/{preset_id}")
async def delete_model_preset(
    preset_id: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    store = _get_model_preset_store(ctx)
    deleted = store.delete_preset(preset_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Model preset '{preset_id}' not found.")
    return {"deleted": True, "id": preset_id}


# ------------------------------------------------------------------
# Pluggable Voice-Cloning / OpenAI-Compatible TTS Bridge
# ------------------------------------------------------------------


@router.get("/god/tts/config")
async def get_tts_config(ctx: AppContext = Depends(require_god)) -> dict[str, Any]:
    bridge = _get_tts_bridge(ctx)
    return {"config": bridge.load_config().model_dump(mode="json")}


@router.put("/god/tts/config")
async def update_tts_config(
    body: TtsConfig,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    bridge = _get_tts_bridge(ctx)
    saved = bridge.save_config(body)
    return {"config": saved.model_dump(mode="json")}


@router.post("/god/tts/speak")
async def tts_speak(
    body: TtsSpeakBody,
    request: Request,
    ctx: AppContext = Depends(require_god),
) -> Response:
    bridge = _get_tts_bridge(ctx, request)
    try:
        audio_bytes, content_type = await bridge.synthesize(
            text=body.text,
            seat_id=body.seat_id,
            seat_name=body.seat_name,
            kind=body.kind or "speech",
            voice_id=body.voice_id,
        )
    except TtsBrowserModeError as exc:
        return JSONResponse(
            status_code=400,
            content={
                "error": str(exc),
                "error_code": ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
            },
        )
    return Response(content=audio_bytes, media_type=content_type)


# ------------------------------------------------------------------
# Per-Match God Controls
# ------------------------------------------------------------------


@router.post("/matches/{match_id}/god/start")
async def god_start_match(
    match_id: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    await actor.start_match()
    return {"match": actor.build_match_summary_locked()}


@router.post("/matches/{match_id}/god/pause")
async def god_pause_match(
    match_id: str,
    body: ReasonBody | None = None,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    reason = body.reason if body and body.reason else "Paused by God"
    await actor.pause(reason=reason)
    return {"match": actor.build_match_summary_locked()}


@router.post("/matches/{match_id}/god/resume")
async def god_resume_match(
    match_id: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    await actor.resume()
    return {"match": actor.build_match_summary_locked()}


@router.post("/matches/{match_id}/god/abort")
async def god_abort_match(
    match_id: str,
    body: ReasonBody | None = None,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    reason = body.reason if body and body.reason else "Aborted by God"
    await actor.abort(reason=reason)
    return {"match": actor.build_match_summary_locked()}


@router.post("/matches/{match_id}/god/timeout")
async def god_adjust_timeout(
    match_id: str,
    body: AdjustTimeoutBody,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    await actor.adjust_timeout(body.timeout_sec)
    return {"match": actor.build_match_summary_locked()}


@router.get("/matches/{match_id}/god/views/{seat_id}")
async def god_get_seat_fog_view(
    match_id: str,
    seat_id: str,
    event_seq: int | None = Query(default=None, ge=0),
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    """Lossless God fog-of-war view for any seat (both live and historical replay)."""
    if event_seq is not None:
        state_snap = await ctx.replay_engine.get_state_at_event(
            match_id,
            event_seq=event_seq,
            viewer=seat_id,
        )
        return {
            "match_id": match_id,
            "seat_id": seat_id,
            "event_seq": event_seq,
            "view": state_snap["view"],
        }
    actor = await ctx.match_manager.get_actor(match_id)
    view = await actor.get_god_fog_view(seat_id)
    return {
        "match_id": match_id,
        "seat_id": seat_id,
        "view": view.model_dump(mode="json"),
    }


@router.post("/matches/{match_id}/god/seats/{seat_id}/rotate-token")
async def god_rotate_seat_token(
    match_id: str,
    seat_id: str,
    request: Request,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    base_url = resolve_request_base_url(request, ctx.settings)
    await actor.rotate_seat_token(seat_id, base_url=base_url)
    bundle = format_seat_prompt_bundle(actor, seat_id, base_url=base_url)
    return {
        "match_id": match_id,
        "seat_id": seat_id,
        "seat_token": bundle["seat_token"],
        "prompts": bundle,
    }


@router.post("/matches/{match_id}/god/seats/{seat_id}/skip")
async def god_skip_seat(
    match_id: str,
    seat_id: str,
    body: SkipSeatBody | None = None,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    custom = (
        body.custom_action
        if body and body.fallback_mode == "custom_action" and body.custom_action is not None
        else None
    )
    res = await actor.force_skip_seat(seat_id, custom_action=custom)
    return {"skipped": True, "seat_id": seat_id, "result": _safe_step_result(res)}


@router.post("/matches/{match_id}/god/seats/{seat_id}/override")
async def god_override_seat(
    match_id: str,
    seat_id: str,
    body: OverrideActionBody,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    res = await actor.force_skip_seat(
        seat_id,
        custom_action=ActionInput(action_type=body.action_type, payload=body.payload),
    )
    return {"overridden": True, "seat_id": seat_id, "result": _safe_step_result(res)}


@router.post("/matches/{match_id}/god/seats/{seat_id}/nudge")
async def god_nudge_seat(
    match_id: str,
    seat_id: str,
    request: Request,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    base_url = resolve_request_base_url(request, ctx.settings)
    return await _nudge_actor_seat(ctx, actor, seat_id, base_url=base_url)


@router.post("/matches/{match_id}/god/seats/{seat_id}/handoff")
@router.post("/matches/{match_id}/god/seats/{seat_id}/swap-adapter")
async def god_handoff_seat(
    match_id: str,
    seat_id: str,
    body: HandoffSeatBody,
    request: Request,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    base_url = resolve_request_base_url(request, ctx.settings)
    cfg = isolate_inline_key(ctx, body.adapter_config, f"{match_id}_{seat_id}")

    res = await actor.swap_seat_adapter(
        seat_id,
        new_adapter_type=body.adapter_type,
        new_config=cfg,
        display_name=body.display_name,
        model_label=body.model_label,
        base_url=base_url,
    )
    res["prompts"] = format_seat_prompt_bundle(actor, seat_id, base_url=base_url)
    return res


@router.post("/matches/{match_id}/god/phase/force-advance")
async def god_force_advance_phase(
    match_id: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    return await actor.force_advance_phase()


@router.post("/matches/{match_id}/god/interventions")
@router.post("/matches/{match_id}/god/god-card")
async def god_inject_intervention(
    match_id: str,
    body: GodInterventionRequest,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    return await actor.inject_god_card(body)


@router.delete("/matches/{match_id}/god/interventions/{intervention_id}")
async def god_cancel_intervention(
    match_id: str,
    intervention_id: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    removed = await actor.cancel_queued_god_card(intervention_id)
    return {"cancelled": removed, "intervention_id": intervention_id}


@router.post("/matches/{match_id}/god/bookmarks")
async def god_create_bookmark(
    match_id: str,
    body: CreateBookmarkBody,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    actor = await ctx.match_manager.get_actor(match_id)
    bm = Bookmark(
        bookmark_id=f"bm_{secrets.token_hex(4)}",
        match_id=match_id,
        event_seq=body.event_seq,
        turn_seq=body.turn_seq if body.turn_seq is not None else actor.match.turn_seq,
        tag=body.tag,
        note=body.note,
        created_at=utc_now(),
    )
    await ctx.store.create_bookmark(bm)
    return bm.model_dump(mode="json")


@router.get("/matches/{match_id}/god/bookmarks")
async def god_list_bookmarks(
    match_id: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    await ctx.match_manager.get_actor(match_id)
    items = await ctx.store.list_bookmarks(match_id)
    return {"bookmarks": [b.model_dump(mode="json") for b in items]}


@router.delete("/matches/{match_id}/god/bookmarks/{bookmark_id}")
async def god_delete_bookmark(
    match_id: str,
    bookmark_id: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    deleted = await ctx.store.delete_bookmark(match_id, bookmark_id)
    return {"deleted": deleted, "bookmark_id": bookmark_id}


@router.post("/matches/{match_id}/god/fork")
async def god_fork_match(
    match_id: str,
    body: ForkMatchBody,
    request: Request,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    overrides: dict[str, dict[str, Any]] | None = None
    if body.seat_overrides:
        overrides = {}
        for sid, ov in body.seat_overrides.items():
            ov2 = dict(ov or {})
            if "adapter_config" in ov2:
                ov2["adapter_config"] = isolate_inline_key(ctx, ov2.get("adapter_config"), f"fork_{sid}")
            overrides[sid] = ov2
    actor, plain_tokens = await ctx.match_manager.fork_match(
        match_id,
        from_turn_seq=body.from_turn_seq,
        from_event_seq=body.from_event_seq,
        new_seed=body.seed,
        seat_overrides=overrides,
        title=body.title,
    )
    base_url = resolve_request_base_url(request, ctx.settings)
    prompts = {
        s.seat_id: format_seat_prompt_bundle(actor, s.seat_id, base_url=base_url)
        for s in actor.match.seats
    }
    return {
        "match": actor.build_match_summary_locked(),
        "seat_tokens": plain_tokens,
        "prompts": prompts,
    }


@router.post("/matches/{match_id}/god/command")
async def god_generic_command(
    match_id: str,
    cmd: GodControlCommand,
    request: Request,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    """Unified dispatcher for GodControlCommand (01 section 3.2.7)."""
    actor = await ctx.match_manager.get_actor(match_id)
    base_url = resolve_request_base_url(request, ctx.settings)
    c = cmd.command
    if c == "pause":
        await actor.pause(reason=str(cmd.params.get("reason") or "Paused by God"))
        return {"match": actor.build_match_summary_locked()}
    if c == "resume":
        await actor.resume()
        return {"match": actor.build_match_summary_locked()}
    if c == "abort":
        await actor.abort(reason=str(cmd.params.get("reason") or "Aborted by God"))
        return {"match": actor.build_match_summary_locked()}
    if c == "nudge_seat" and cmd.target_seat_id:
        return await _nudge_actor_seat(ctx, actor, cmd.target_seat_id, base_url=base_url)
    if c == "force_skip_seat" and cmd.target_seat_id:
        res = await actor.force_skip_seat(cmd.target_seat_id)
        return {"skipped": True, "result": _safe_step_result(res)}
    if c == "override_action" and cmd.target_seat_id:
        act = ActionInput(
            action_type=str(cmd.params["action_type"]),
            payload=dict(cmd.params.get("payload") or {}),
        )
        res = await actor.force_skip_seat(cmd.target_seat_id, custom_action=act)
        return {"overridden": True, "result": _safe_step_result(res)}
    if c == "adjust_timeout":
        await actor.adjust_timeout(int(cmd.params.get("timeout_sec", 0)))
        return {"match": actor.build_match_summary_locked()}
    if c == "swap_seat_adapter" and cmd.target_seat_id:
        return await actor.swap_seat_adapter(
            cmd.target_seat_id,
            new_adapter_type=AdapterType(cmd.params["adapter_type"]),
            new_config=isolate_inline_key(ctx, cmd.params.get("adapter_config"), f"{match_id}_{cmd.target_seat_id}"),
            display_name=cmd.params.get("display_name"),
            model_label=cmd.params.get("model_label"),
            base_url=base_url,
        )
    return {"ok": False, "reason": f"Unsupported or incomplete command: {c}"}


async def _nudge_actor_seat(
    ctx: AppContext,
    actor: Any,
    seat_id: str,
    *,
    base_url: str,
) -> dict[str, Any]:
    async with actor._lock:
        actor._require_seat(seat_id)
        pkt = (
            actor._build_turn_packet_locked(seat_id)
            if actor._is_seat_turn_locked(seat_id)
            else None
        )
        prompt_info = actor.get_join_prompts_for_seat(seat_id, base_url=base_url)
    try:
        nudge_res = await ctx.seat_manager.nudge_seat(
            actor.match.match_id,
            seat_id,
            current_packet=pkt,
            base_url=base_url,
        )
    except TypeError:
        nudge_res = await ctx.seat_manager.nudge_seat(
            actor.match.match_id,
            seat_id,
            current_packet=pkt,
        )
    prompts = prompt_info.get("prompts") or {}
    out = dict(nudge_res)
    if prompts.get("nudge_command_ps"):
        out["nudge_command_ps"] = prompts["nudge_command_ps"]
    if prompts.get("nudge_command_bash"):
        out["nudge_command_bash"] = prompts["nudge_command_bash"]
    out.setdefault("nudge_command", out.get("nudge_command_ps", ""))
    return out


def _safe_step_result(res: dict[str, Any]) -> dict[str, Any]:
    out = dict(res)
    if out.get("next_turn_packet") is not None and hasattr(out["next_turn_packet"], "model_dump"):
        out["next_turn_packet"] = out["next_turn_packet"].model_dump(mode="json")
    return out
