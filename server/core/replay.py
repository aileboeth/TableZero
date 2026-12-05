"""Replay engine: timeline reconstruction, multi-perspective fog replay, highlights & exports.

Supports three portable export formats landed in `data/exports/`:
1. Markdown drama script (`.md`)
2. Sanitized portable replay bundle (`.arena-replay.json`)
3. Self-contained offline single-file HTML report (`.html`)
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from server.config import Settings
from server.core.errors import MatchNotFoundError, SeatNotFoundError
from server.core.models import Bookmark, DomainEvent, Match, ViewProjection
from server.core.registry import PluginRegistry
from server.core.visibility import VisibilityFilter
from server.storage.event_log import EventLogStore
from server.storage.sqlite_store import SqliteStore

_HIGHLIGHT_KEYWORDS = (
    "kill",
    "elim",
    "eject",
    "shoot",
    "death",
    "crisis",
    "emergency",
    "alert",
    "report",
    "victory",
    "win",
    "challenge",
    "betray",
    "fire",
    "god_intervention",
    "match_finished",
)


class ReplayEngine:
    """Stateless timeline query, view reconstruction, highlight extraction, and export builder."""

    def __init__(
        self,
        *,
        registry: PluginRegistry,
        store: SqliteStore,
        event_log: EventLogStore,
        settings: Settings,
    ) -> None:
        self.registry = registry
        self.store = store
        self.event_log = event_log
        self.settings = settings

    async def get_timeline(self, match_id: str) -> dict[str, Any]:
        match = await self._require_match(match_id)
        events = self.event_log.read_events(match_id, since_seq=0)
        snapshots = await self.store.list_snapshot_summaries(match_id)
        bookmarks = await self.store.list_bookmarks(match_id)
        highlights = self.extract_highlights(events, bookmarks)

        # Build mental model evolution series (generic, game-agnostic)
        mental_series: list[dict[str, Any]] = []
        thoughts: list[dict[str, Any]] = []
        for ev in events:
            if ev.event_type == "core.mental_model_updated":
                mental_series.append(
                    {
                        "event_seq": ev.event_seq,
                        "round_no": ev.round_no,
                        "turn_seq": ev.turn_seq,
                        "seat_id": ev.actor_seat_id or ev.payload.get("seat_id"),
                        "mental_model": ev.payload.get("mental_model"),
                        "timestamp": ev.timestamp.isoformat(),
                    }
                )
            elif ev.event_type == "core.thought_recorded":
                thoughts.append(
                    {
                        "event_seq": ev.event_seq,
                        "round_no": ev.round_no,
                        "phase_id": ev.phase_id,
                        "turn_seq": ev.turn_seq,
                        "seat_id": ev.actor_seat_id or ev.payload.get("seat_id"),
                        "inner_thought": ev.payload.get("inner_thought", ""),
                        "reasoning_text": ev.payload.get("reasoning_text"),
                        "timestamp": ev.timestamp.isoformat(),
                    }
                )

        return {
            "match": self._sanitize_match_dict(match),
            "snapshots": snapshots,
            "bookmarks": [b.model_dump(mode="json") for b in bookmarks],
            "highlights": highlights,
            "events": [e.model_dump(mode="json") for e in events],
            "inner_thoughts": thoughts,
            "mental_model_series": mental_series,
        }

    async def get_state_at_event(
        self,
        match_id: str,
        *,
        event_seq: int,
        viewer: str = "god",
    ) -> dict[str, Any]:
        match = await self._require_match(match_id)
        if viewer != "god" and match.get_seat(viewer) is None:
            raise SeatNotFoundError(viewer, match_id)

        snap = await self.store.get_snapshot_at_or_before_event(match_id, event_seq)
        events_up_to = self.event_log.read_events(match_id, since_seq=0, up_to_seq=event_seq)

        view_dict: dict[str, Any]
        if snap is None:
            view_dict = ViewProjection(
                viewer=viewer,
                game_id=match.game_id,
                round_no=0,
                phase_id="lobby",
                phase_label="Lobby",
                public_board={"match_status": match.status.value},
                private_state={},
            ).model_dump(mode="json")
        else:
            plugin = self.registry.get(match.game_id) if self.registry.has(match.game_id) else None
            if viewer == "god":
                if plugin is not None:
                    try:
                        gv = VisibilityFilter.sanitize_god_view(plugin.render_view(snap.game_state, "god"))
                        view_dict = gv.model_dump(mode="json")
                    except Exception:
                        view_dict = snap.god_view_cache or {}
                else:
                    view_dict = snap.god_view_cache or {}
            else:
                if plugin is not None:
                    sv = VisibilityFilter.sanitize_view_for_seat(
                        plugin.render_view(snap.game_state, viewer),
                        viewer,
                    )
                    view_dict = sv.model_dump(mode="json")
                else:
                    view_dict = {
                        "viewer": viewer,
                        "game_id": match.game_id,
                        "round_no": snap.round_no,
                        "phase_id": snap.phase_id,
                        "phase_label": snap.phase_state.phase_label,
                        "public_board": {},
                        "private_state": {},
                        "ui_hints": {},
                    }

        visible_events = VisibilityFilter.filter_events(events_up_to, viewer)
        result: dict[str, Any] = {
            "match_id": match_id,
            "event_seq": event_seq,
            "snapshot_turn_seq": snap.turn_seq if snap else 0,
            "snapshot_event_seq": snap.event_seq if snap else 0,
            "viewer": viewer,
            "view": view_dict,
            "events_count": len(visible_events),
        }

        if viewer == "god":
            mental_models: dict[str, dict[str, Any]] = {}
            thoughts: list[dict[str, Any]] = []
            for ev in events_up_to:
                if ev.event_type == "core.mental_model_updated":
                    sid = ev.payload.get("seat_id") or ev.actor_seat_id
                    mm = ev.payload.get("mental_model")
                    if isinstance(sid, str) and isinstance(mm, dict):
                        mental_models[sid] = mm
                elif ev.event_type == "core.thought_recorded":
                    thoughts.append(
                        {
                            "event_seq": ev.event_seq,
                            "round_no": ev.round_no,
                            "phase_id": ev.phase_id,
                            "turn_seq": ev.turn_seq,
                            "seat_id": ev.actor_seat_id or ev.payload.get("seat_id"),
                            "inner_thought": ev.payload.get("inner_thought", ""),
                            "timestamp": ev.timestamp.isoformat(),
                        }
                    )
            result["mental_models"] = mental_models
            result["inner_thoughts"] = thoughts
            result["pending_actions"] = (
                {k: v.model_dump(mode="json") for k, v in snap.pending_actions.items()}
                if snap
                else {}
            )

        return result

    @staticmethod
    def extract_highlights(
        events: list[DomainEvent],
        bookmarks: list[Bookmark],
    ) -> list[dict[str, Any]]:
        highlights: list[dict[str, Any]] = []
        seen_seqs: set[int] = set()

        for bm in bookmarks:
            seen_seqs.add(bm.event_seq)
            highlights.append(
                {
                    "source": "bookmark",
                    "event_seq": bm.event_seq,
                    "turn_seq": bm.turn_seq,
                    "tag": bm.tag,
                    "summary": bm.note or f"上帝书签：{bm.tag}",
                }
            )

        for ev in events:
            if ev.event_seq in seen_seqs:
                continue
            ev_lower = ev.event_type.lower()
            if ev.event_type == "core.god_intervention":
                seen_seqs.add(ev.event_seq)
                highlights.append(
                    {
                        "source": "auto_god_card",
                        "event_seq": ev.event_seq,
                        "turn_seq": ev.turn_seq,
                        "tag": "上帝空投",
                        "summary": ev.summary_text or ev.event_type,
                    }
                )
            elif any(k in ev_lower for k in _HIGHLIGHT_KEYWORDS):
                seen_seqs.add(ev.event_seq)
                highlights.append(
                    {
                        "source": "auto_dramatic",
                        "event_seq": ev.event_seq,
                        "turn_seq": ev.turn_seq,
                        "tag": "关键节点",
                        "summary": ev.summary_text or ev.event_type,
                    }
                )

        highlights.sort(key=lambda h: int(h["event_seq"]))
        return highlights

    # ------------------------------------------------------------------
    # Exports: Markdown Script, Sanitized JSON, Self-Contained HTML
    # ------------------------------------------------------------------

    async def export_markdown(self, match_id: str, *, write_file: bool = True) -> tuple[str, Path | None]:
        match = await self._require_match(match_id)
        events = self.event_log.read_events(match_id, since_seq=0)
        bookmarks = await self.store.list_bookmarks(match_id)
        highlights = self.extract_highlights(events, bookmarks)
        seat_names = {s.seat_id: s.display_name for s in match.seats}

        lines: list[str] = [
            f"# TableZero 战局戏剧剧本 · {match.title}",
            "",
            f"- **对局 ID**：`{match.match_id}`",
            f"- **游戏插件**：`{match.game_id}` v{match.game_version}",
            f"- **对局状态**：`{match.status.value}`",
            f"- **随机种子**：`{match.seed}`",
            f"- **创建时间**：{match.created_at.isoformat()}",
        ]
        if match.outcome:
            winners = ", ".join(seat_names.get(w, w) for w in match.outcome.winner_seats) or "无"
            lines.append(f"- **终局结果**：{match.outcome.reason}（胜者：{winners}）")
        lines.append("")
        lines.append("## 参战选手")
        lines.append("")
        lines.append("| 座位 | 选手 | 接入类型 | 模型标签 | 动作数 | 估算 Token | 缓存命中 |")
        lines.append("| :--- | :--- | :--- | :--- | ---: | ---: | ---: |")
        for s in match.seats:
            tot_tok = s.stats.est_prompt_tokens + s.stats.est_completion_tokens
            hit = (
                f"{(s.stats.cached_tokens / s.stats.est_prompt_tokens) * 100:.1f}%"
                if s.stats.est_prompt_tokens > 0
                else "—"
            )
            lines.append(
                f"| `{s.seat_id}` | **{s.display_name}** | `{s.adapter_type.value}` | "
                f"{s.model_label or '—'} | {s.stats.actions_submitted} | {tot_tok} | {hit} |"
            )

        if highlights:
            lines.extend(["", "## 高光时刻", ""])
            for h in highlights[:25]:
                lines.append(f"- **#{h['event_seq']} [{h['tag']}]** {h['summary']}")

        lines.extend(["", "## 完整时间轴剧本", ""])
        cur_group: tuple[int, str] | None = None
        for ev in events:
            grp = (ev.round_no, ev.phase_id)
            if grp != cur_group:
                cur_group = grp
                lines.append(f"### 第 {ev.round_no} 回合 · `{ev.phase_id}`")
                lines.append("")

            actor_name = seat_names.get(ev.actor_seat_id or "", ev.actor_seat_id or "系统")
            if ev.event_type == "core.thought_recorded":
                thought = ev.payload.get("inner_thought", "").replace("\n", " ")
                lines.append(f"> **[内心 OS · {actor_name}]** (#{ev.event_seq}) {thought}")
                lines.append("")
            elif ev.event_type == "core.mental_model_updated":
                continue
            else:
                text = ev.summary_text or json.dumps(ev.payload, ensure_ascii=False)
                lines.append(f"- `#{ev.event_seq}` **{actor_name}** (`{ev.event_type}`): {text}")

        content = "\n".join(lines).rstrip() + "\n"
        out_path: Path | None = None
        if write_file:
            self.settings.exports_dir.mkdir(parents=True, exist_ok=True)
            out_path = self.settings.exports_dir / f"{match_id}.md"
            out_path.write_text(content, encoding="utf-8")
        return content, out_path

    async def export_sanitized_json(
        self,
        match_id: str,
        *,
        write_file: bool = True,
    ) -> tuple[dict[str, Any], Path | None]:
        """Export portable sanitized `.arena-replay.json` with zero tokens/keys/local paths."""
        match = await self._require_match(match_id)
        events = self.event_log.read_events(match_id, since_seq=0)
        snapshots = await self.store.list_snapshot_summaries(match_id)
        bookmarks = await self.store.list_bookmarks(match_id)
        highlights = self.extract_highlights(events, bookmarks)

        bundle: dict[str, Any] = {
            "format": "tablezero.replay.v1",
            "match": self._sanitize_match_dict(match),
            "snapshots": snapshots,
            "bookmarks": [b.model_dump(mode="json") for b in bookmarks],
            "highlights": highlights,
            "events": [ev.model_dump(mode="json") for ev in events],
        }
        out_path: Path | None = None
        if write_file:
            self.settings.exports_dir.mkdir(parents=True, exist_ok=True)
            out_path = self.settings.exports_dir / f"{match_id}.arena-replay.json"
            out_path.write_text(
                json.dumps(bundle, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return bundle, out_path

    async def export_offline_html(
        self,
        match_id: str,
        *,
        write_file: bool = True,
    ) -> tuple[str, Path | None]:
        """Export standalone offline HTML report with collapsible rounds & inner-thought toggle."""
        match = await self._require_match(match_id)
        events = self.event_log.read_events(match_id, since_seq=0)
        bookmarks = await self.store.list_bookmarks(match_id)
        highlights = self.extract_highlights(events, bookmarks)
        seat_map = {s.seat_id: s for s in match.seats}

        seat_cards = []
        for s in match.seats:
            seat_cards.append(
                f'<div class="seat-chip"><span class="dot" style="background:{html.escape(s.avatar_color)}"></span>'
                f'<strong>{html.escape(s.display_name)}</strong> '
                f'<span class="meta">{html.escape(s.adapter_type.value)}'
                f'{(" · " + html.escape(s.model_label)) if s.model_label else ""}</span></div>'
            )

        # Group events by (round_no, phase_id)
        groups: list[tuple[int, str, list[DomainEvent]]] = []
        for ev in events:
            if ev.event_type == "core.mental_model_updated":
                continue
            if not groups or (groups[-1][0], groups[-1][1]) != (ev.round_no, ev.phase_id):
                groups.append((ev.round_no, ev.phase_id, [ev]))
            else:
                groups[-1][2].append(ev)

        sections_html: list[str] = []
        for round_no, phase_id, grp_events in groups:
            items_html: list[str] = []
            for ev in grp_events:
                seat = seat_map.get(ev.actor_seat_id or "")
                actor = html.escape(seat.display_name if seat else (ev.actor_seat_id or "系统"))
                color = html.escape(seat.avatar_color if seat else "#6B6A64")
                if ev.event_type == "core.thought_recorded":
                    txt = html.escape(str(ev.payload.get("inner_thought", "")))
                    items_html.append(
                        f'<div class="event thought"><span class="seq">#{ev.event_seq}</span>'
                        f'<span class="badge" style="border-color:{color};color:{color}">内心 OS · {actor}</span>'
                        f'<span class="body">{txt}</span></div>'
                    )
                else:
                    txt = html.escape(ev.summary_text or json.dumps(ev.payload, ensure_ascii=False))
                    items_html.append(
                        f'<div class="event"><span class="seq">#{ev.event_seq}</span>'
                        f'<span class="badge" style="border-color:{color};color:{color}">{actor}</span>'
                        f'<span class="etype">{html.escape(ev.event_type)}</span>'
                        f'<span class="body">{txt}</span></div>'
                    )
            sections_html.append(
                f'<details open><summary>第 {round_no} 回合 · {html.escape(phase_id)} ({len(grp_events)} 条)</summary>'
                f'<div class="events-list">{"".join(items_html)}</div></details>'
            )

        hl_html = "".join(
            f'<li><span class="seq">#{h["event_seq"]}</span> <strong>[{html.escape(str(h["tag"]))}]</strong> '
            f'{html.escape(str(h["summary"]))}</li>'
            for h in highlights[:25]
        )
        outcome_html = (
            f'<div class="outcome">终局：{html.escape(match.outcome.reason)}</div>'
            if match.outcome
            else ""
        )

        page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>TableZero 离线战报 · {html.escape(match.title)}</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ margin:0; font-family: "MiSans", "PingFang SC", "Microsoft YaHei UI", system-ui, sans-serif; background:#FAF9F5; color:#141413; line-height:1.6; }}
  .wrap {{ max-width:980px; margin:0 auto; padding:36px 20px 60px; }}
  header {{ background:#FFFFFF; border:1px solid #E8E6DC; border-radius:18px; padding:22px 26px; margin-bottom:20px; }}
  h1, h3 {{ font-family: "Noto Serif SC", "Source Han Serif SC", "Songti SC", Georgia, serif; font-weight:500; letter-spacing:-0.01em; }}
  h1 {{ margin:0 0 8px; font-size:26px; }}
  .sub {{ font-size:13px; color:#6B6A64; display:flex; gap:14px; flex-wrap:wrap; }}
  .seats {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:14px; }}
  .seat-chip {{ display:inline-flex; align-items:center; gap:6px; background:#FAF9F5; border:1px solid #E8E6DC; border-radius:999px; padding:4px 12px; font-size:13px; }}
  .dot {{ width:9px; height:9px; border-radius:50%; display:inline-block; }}
  .meta {{ color:#6B6A64; font-size:12px; }}
  .outcome {{ margin-top:14px; padding:10px 14px; border-radius:10px; background:#F0EEE6; border:1px solid #D9D6CA; color:#141413; font-weight:600; }}
  .toolbar {{ display:flex; gap:10px; align-items:center; margin-bottom:16px; }}
  button {{ background:#FFFFFF; color:#141413; border:1px solid #D9D6CA; border-radius:8px; padding:6px 14px; cursor:pointer; font-size:13px; }}
  button:hover {{ background:#F0EEE6; }}
  .card {{ background:#FFFFFF; border:1px solid #E8E6DC; border-radius:14px; padding:14px 18px; margin-bottom:16px; }}
  details {{ background:#FFFFFF; border:1px solid #E8E6DC; border-radius:12px; margin-bottom:12px; overflow:hidden; }}
  summary {{ padding:12px 16px; cursor:pointer; font-weight:600; color:#C6613F; background:#FDFCF9; }}
  .events-list {{ padding:10px 16px 14px; display:flex; flex-direction:column; gap:8px; }}
  .event {{ display:flex; flex-wrap:wrap; gap:8px; align-items:baseline; padding:8px 10px; border-radius:8px; background:#FAF9F5; font-size:14px; }}
  .event.thought {{ background:#FDF6EC; border-left:3px solid #D97757; font-style:italic; }}
  .hide-thoughts .event.thought {{ display:none; }}
  .seq {{ font-family:ui-monospace, monospace; font-size:12px; color:#9C9A92; }}
  .badge {{ font-size:12px; padding:1px 8px; border-radius:999px; border:1px solid; font-weight:600; background:#FFFFFF; }}
  .etype {{ font-family:ui-monospace, monospace; font-size:11px; color:#9C9A92; }}
  .body {{ color:#3D3D3A; flex:1; min-width:200px; }}
</style>
</head>
<body>
<div class="wrap" id="root">
  <header>
    <h1>TableZero 离线战报 · {html.escape(match.title)}</h1>
    <div class="sub">
      <span>对局: {html.escape(match.match_id)}</span>
      <span>游戏: {html.escape(match.game_id)} v{html.escape(match.game_version)}</span>
      <span>状态: {html.escape(match.status.value)}</span>
      <span>种子: {match.seed}</span>
    </div>
    <div class="seats">{"".join(seat_cards)}</div>
    {outcome_html}
  </header>
  <div class="toolbar">
    <button onclick="document.getElementById('root').classList.toggle('hide-thoughts')">切换显示/隐藏内心 OS</button>
    <button onclick="document.querySelectorAll('details').forEach(d=>d.open=true)">全部展开</button>
    <button onclick="document.querySelectorAll('details').forEach(d=>d.open=false)">全部折叠</button>
  </div>
  {f'<div class="card"><h3 style="margin:0 0 8px;color:#C6613F;">高光时刻</h3><ul style="margin:0;padding-left:20px;">{hl_html}</ul></div>' if hl_html else ''}
  {"".join(sections_html)}
</div>
</body>
</html>
"""
        out_path: Path | None = None
        if write_file:
            self.settings.exports_dir.mkdir(parents=True, exist_ok=True)
            out_path = self.settings.exports_dir / f"{match_id}.html"
            out_path.write_text(page, encoding="utf-8")
        return page, out_path

    async def _require_match(self, match_id: str) -> Match:
        match = await self.store.load_match(match_id)
        if match is None:
            raise MatchNotFoundError(match_id)
        return match

    @staticmethod
    def _sanitize_match_dict(match: Match) -> dict[str, Any]:
        """Produce portable match dictionary with zero tokens, hashes, or secret config."""
        return {
            "match_id": match.match_id,
            "game_id": match.game_id,
            "game_version": match.game_version,
            "title": match.title,
            "status": match.status.value,
            "seed": match.seed,
            "config": match.config,
            "seats": [
                {
                    "seat_id": s.seat_id,
                    "display_name": s.display_name,
                    "avatar_color": s.avatar_color,
                    "adapter_type": s.adapter_type.value,
                    "model_label": s.model_label,
                    "stats": s.stats.model_dump(mode="json"),
                }
                for s in match.seats
            ],
            "turn_seq": match.turn_seq,
            "event_seq": match.event_seq,
            "outcome": match.outcome.model_dump(mode="json") if match.outcome else None,
            "parent_match_id": match.parent_match_id,
            "forked_from_seq": match.forked_from_seq,
            "created_at": match.created_at.isoformat(),
            "started_at": match.started_at.isoformat() if match.started_at else None,
            "finished_at": match.finished_at.isoformat() if match.finished_at else None,
        }
