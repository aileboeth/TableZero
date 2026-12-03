"""Replay timeline, snapshot reconstruction, and Markdown/HTML/JSON export routes."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse, Response

from server.api.deps import AppContext, require_god

router = APIRouter(prefix="/api/v1/matches/{match_id}/replay", tags=["replay"])


@router.get("/timeline")
async def get_replay_timeline(
    match_id: str,
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    return await ctx.replay_engine.get_timeline(match_id)


@router.get("/snapshot")
async def get_replay_snapshot(
    match_id: str,
    event_seq: int = Query(default=0, ge=0),
    viewer: str = Query(default="god"),
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    snap = await ctx.replay_engine.get_state_at_event(
        match_id,
        event_seq=event_seq,
        viewer=viewer,
    )
    # Include `turn_seq` alias expected by web/src/core/apiClient.ts
    snap["turn_seq"] = snap.get("snapshot_turn_seq", 0)
    return snap


@router.get("/export")
async def export_replay_get(
    match_id: str,
    format: Literal["markdown", "md", "html", "json"] = Query(default="markdown"),
    ctx: AppContext = Depends(require_god),
) -> Response:
    if format in ("markdown", "md"):
        content, out_path = await ctx.replay_engine.export_markdown(match_id, write_file=True)
        headers = {
            "Content-Disposition": f'attachment; filename="{match_id}.md"',
        }
        if out_path is not None:
            headers["X-Export-Path"] = str(out_path)
        return PlainTextResponse(
            content=content,
            media_type="text/markdown; charset=utf-8",
            headers=headers,
        )

    if format == "html":
        content, out_path = await ctx.replay_engine.export_offline_html(match_id, write_file=True)
        headers = {
            "Content-Disposition": f'attachment; filename="{match_id}.html"',
        }
        if out_path is not None:
            headers["X-Export-Path"] = str(out_path)
        return Response(
            content=content.encode("utf-8"),
            media_type="text/html; charset=utf-8",
            headers=headers,
        )

    bundle, out_path = await ctx.replay_engine.export_sanitized_json(match_id, write_file=True)
    headers = {
        "Content-Disposition": f'attachment; filename="{match_id}.arena-replay.json"',
    }
    if out_path is not None:
        headers["X-Export-Path"] = str(out_path)
    return Response(
        content=json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers=headers,
    )


@router.post("/export")
async def export_replay_post(
    match_id: str,
    format: Literal["markdown", "md", "html", "json"] = Query(default="markdown"),
    ctx: AppContext = Depends(require_god),
) -> dict[str, Any]:
    if format in ("markdown", "md"):
        content, out_path = await ctx.replay_engine.export_markdown(match_id, write_file=True)
        return {
            "format": "markdown",
            "filename": f"{match_id}.md",
            "path": str(out_path) if out_path else None,
            "content": content,
        }
    if format == "html":
        content, out_path = await ctx.replay_engine.export_offline_html(match_id, write_file=True)
        return {
            "format": "html",
            "filename": f"{match_id}.html",
            "path": str(out_path) if out_path else None,
            "content": content,
        }
    bundle, out_path = await ctx.replay_engine.export_sanitized_json(match_id, write_file=True)
    return {
        "format": "json",
        "filename": f"{match_id}.arena-replay.json",
        "path": str(out_path) if out_path else None,
        "bundle": bundle,
    }
