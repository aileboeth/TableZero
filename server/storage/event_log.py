"""Per-match append-only JSONL event log with tail corruption auto-repair."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from server.core.models import DomainEvent, Match

logger = logging.getLogger(__name__)


class EventLogStore:
    """Manages `data/matches/<match_id>/events.jsonl` append-only event streams."""

    def __init__(self, matches_dir: Path) -> None:
        self.matches_dir = matches_dir
        self.matches_dir.mkdir(parents=True, exist_ok=True)

    def match_dir(self, match_id: str) -> Path:
        return self.matches_dir / match_id

    def log_path(self, match_id: str) -> Path:
        return self.match_dir(match_id) / "events.jsonl"

    def init_match_log(self, match: Match) -> Path:
        """Create match directory and write line 1 match_meta header (sanitized seats)."""
        mdir = self.match_dir(match.match_id)
        mdir.mkdir(parents=True, exist_ok=True)
        path = self.log_path(match.match_id)
        meta_record = {
            "record_type": "match_meta",
            "schema_version": 1,
            "match_id": match.match_id,
            "game_id": match.game_id,
            "game_version": match.game_version,
            "title": match.title,
            "seed": match.seed,
            "parent_match_id": match.parent_match_id,
            "forked_from_seq": match.forked_from_seq,
            "created_at": match.created_at.isoformat(),
            "seats": [
                {
                    "seat_id": s.seat_id,
                    "display_name": s.display_name,
                    "avatar_color": s.avatar_color,
                    "adapter_type": s.adapter_type.value,
                    "model_label": s.model_label,
                }
                for s in match.seats
            ],
        }
        line = json.dumps(meta_record, ensure_ascii=False) + "\n"
        with path.open("w", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
        return path

    def append_event(self, match_id: str, event: DomainEvent) -> None:
        self.append_events(match_id, [event])

    def append_events(self, match_id: str, events: list[DomainEvent]) -> None:
        if not events:
            return
        path = self.log_path(match_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            for event in events:
                payload = event.model_dump(mode="json")
                payload["record_type"] = "event"
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
            fh.flush()

    def read_meta(self, match_id: str) -> dict[str, Any] | None:
        path = self.log_path(match_id)
        if not path.is_file():
            return None
        with path.open("r", encoding="utf-8") as fh:
            for raw_line in fh:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    obj = json.loads(stripped)
                except json.JSONDecodeError:
                    return None
                if isinstance(obj, dict) and obj.get("record_type") == "match_meta":
                    return obj
                return None
        return None

    def read_events(
        self,
        match_id: str,
        *,
        since_seq: int = 0,
        up_to_seq: int | None = None,
    ) -> list[DomainEvent]:
        path = self.log_path(match_id)
        if not path.is_file():
            return []
        events: list[DomainEvent] = []
        with path.open("r", encoding="utf-8") as fh:
            for raw_line in fh:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    obj = json.loads(stripped)
                except json.JSONDecodeError:
                    # Tail repair is expected on startup; tolerate partial trailing line on reads.
                    logger.warning("Skipping corrupt JSONL line in %s", path)
                    continue
                if not isinstance(obj, dict) or obj.get("record_type") == "match_meta":
                    continue
                obj.pop("record_type", None)
                event = DomainEvent.model_validate(obj)
                if event.event_seq <= since_seq:
                    continue
                if up_to_seq is not None and event.event_seq > up_to_seq:
                    break
                events.append(event)
        return events

    def repair_tail(self, match_id: str) -> tuple[bool, int]:
        """Verify JSONL integrity and truncate any torn trailing line after crash.

        Returns `(was_repaired, last_valid_event_seq)`.
        """
        path = self.log_path(match_id)
        if not path.is_file():
            return False, 0

        raw_bytes = path.read_bytes()
        if not raw_bytes:
            return False, 0

        valid_lines: list[bytes] = []
        last_valid_seq = 0
        was_repaired = False

        lines = raw_bytes.splitlines(keepends=True)
        for idx, raw_line in enumerate(lines):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                text = stripped.decode("utf-8")
                obj = json.loads(text)
                if not isinstance(obj, dict):
                    raise ValueError("JSONL line must be an object")
                if obj.get("record_type") == "match_meta":
                    valid_lines.append(stripped + b"\n")
                else:
                    copy_obj = dict(obj)
                    copy_obj.pop("record_type", None)
                    ev = DomainEvent.model_validate(copy_obj)
                    last_valid_seq = max(last_valid_seq, ev.event_seq)
                    valid_lines.append(stripped + b"\n")
            except Exception as exc:
                was_repaired = True
                logger.warning(
                    "Repairing torn JSONL line %d in %s (%s); truncating trailing %d line(s).",
                    idx + 1,
                    path,
                    exc,
                    len(lines) - idx,
                )
                break

        if was_repaired:
            with path.open("wb") as fh:
                for line in valid_lines:
                    fh.write(line)
                fh.flush()

        return was_repaired, last_valid_seq

    def copy_prefix_for_fork(
        self,
        src_match_id: str,
        dst_match: Match,
        *,
        up_to_seq: int,
    ) -> int:
        """Initialize forked match JSONL with events <= up_to_seq rewritten to dst_match.match_id."""
        self.init_match_log(dst_match)
        src_events = self.read_events(src_match_id, since_seq=0, up_to_seq=up_to_seq)
        cloned: list[DomainEvent] = []
        for ev in src_events:
            cloned.append(ev.model_copy(update={"match_id": dst_match.match_id}))
        self.append_events(dst_match.match_id, cloned)
        return cloned[-1].event_seq if cloned else 0
