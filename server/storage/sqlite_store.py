"""SQLite WAL persistence store for TableZero (matches, seats, snapshots, turn_receipts, bookmarks)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import random
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator

import aiosqlite

from server.core.models import (
    ActionInput,
    AdapterType,
    Bookmark,
    GameOutcome,
    Match,
    MatchLimits,
    MatchStatus,
    PhaseState,
    QueuedGodIntervention,
    Seat,
    SeatPresenceState,
    SeatStats,
    utc_now,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS matches (
    match_id            TEXT PRIMARY KEY,
    game_id             TEXT NOT NULL,
    game_version        TEXT NOT NULL,
    title               TEXT NOT NULL,
    status              TEXT NOT NULL,
    seed                INTEGER NOT NULL,
    config_json         TEXT NOT NULL,
    limits_json         TEXT NOT NULL,
    outcome_json        TEXT,
    current_round_no    INTEGER NOT NULL DEFAULT 0,
    current_phase_id    TEXT,
    current_turn_seq    INTEGER NOT NULL DEFAULT 0,
    last_event_seq      INTEGER NOT NULL DEFAULT 0,
    parent_match_id     TEXT,
    forked_from_seq     INTEGER,
    created_at          TEXT NOT NULL,
    started_at          TEXT,
    finished_at         TEXT
);

CREATE TABLE IF NOT EXISTS match_seats (
    match_id            TEXT NOT NULL REFERENCES matches(match_id) ON DELETE CASCADE,
    seat_id             TEXT NOT NULL,
    display_name        TEXT NOT NULL,
    avatar_color        TEXT NOT NULL,
    adapter_type        TEXT NOT NULL,
    model_label         TEXT,
    adapter_config_json TEXT NOT NULL,
    seat_token_hash     TEXT NOT NULL,
    last_acked_seq      INTEGER NOT NULL DEFAULT 0,
    role_card_acked     INTEGER NOT NULL DEFAULT 0,
    stats_json          TEXT NOT NULL,
    PRIMARY KEY (match_id, seat_id)
);

CREATE TABLE IF NOT EXISTS snapshots (
    match_id                TEXT NOT NULL REFERENCES matches(match_id) ON DELETE CASCADE,
    turn_seq                INTEGER NOT NULL,
    event_seq               INTEGER NOT NULL,
    round_no                INTEGER NOT NULL,
    phase_id                TEXT NOT NULL,
    phase_state_json        TEXT NOT NULL,
    active_turn_tokens_json TEXT NOT NULL,
    game_state_json         TEXT NOT NULL,
    rng_state_json          TEXT NOT NULL,
    pending_actions_json    TEXT NOT NULL,
    queued_god_json         TEXT NOT NULL,
    god_view_cache_json     TEXT,
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL,
    PRIMARY KEY (match_id, turn_seq)
);

CREATE TABLE IF NOT EXISTS turn_receipts (
    match_id            TEXT NOT NULL REFERENCES matches(match_id) ON DELETE CASCADE,
    turn_token          TEXT NOT NULL,
    seat_id             TEXT NOT NULL,
    turn_seq            INTEGER NOT NULL,
    window_id           TEXT NOT NULL,
    action_hash         TEXT NOT NULL,
    response_json       TEXT NOT NULL,
    accepted_at         TEXT NOT NULL,
    PRIMARY KEY (match_id, turn_token)
);

CREATE TABLE IF NOT EXISTS bookmarks (
    bookmark_id         TEXT PRIMARY KEY,
    match_id            TEXT NOT NULL REFERENCES matches(match_id) ON DELETE CASCADE,
    event_seq           INTEGER NOT NULL,
    turn_seq            INTEGER NOT NULL,
    tag                 TEXT NOT NULL,
    note                TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_snapshots_match_event ON snapshots (match_id, event_seq);
CREATE INDEX IF NOT EXISTS idx_bookmarks_match_seq ON bookmarks (match_id, event_seq);
"""


def serialize_rng_state(rng: random.Random) -> str:
    version, internal, gauss_next = rng.getstate()
    return json.dumps([version, list(internal), gauss_next], separators=(",", ":"))


def deserialize_rng_state(raw_json: str) -> tuple[Any, ...]:
    version, internal, gauss_next = json.loads(raw_json)
    return (int(version), tuple(int(x) for x in internal), gauss_next)


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _parse_dt(val: str | None) -> datetime | None:
    if not val:
        return None
    return datetime.fromisoformat(val)


@dataclass
class SnapshotRecord:
    match_id: str
    turn_seq: int
    event_seq: int
    round_no: int
    phase_id: str
    phase_state: PhaseState
    active_turn_tokens: dict[str, str]
    game_state: dict[str, Any]
    rng_state_json: str
    pending_actions: dict[str, ActionInput]
    queued_god: list[QueuedGodIntervention]
    god_view_cache: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


@dataclass
class TurnReceiptRecord:
    match_id: str
    turn_token: str
    seat_id: str
    turn_seq: int
    window_id: str
    action_hash: str
    response: dict[str, Any]
    accepted_at: datetime


class SqliteStore:
    """Async SQLite WAL persistence engine with serialized writes."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA busy_timeout=15000;")
        await conn.execute("PRAGMA journal_mode=WAL;")
        await conn.execute("PRAGMA synchronous=NORMAL;")
        await conn.execute("PRAGMA foreign_keys=ON;")
        await conn.executescript(SCHEMA_SQL)
        await conn.commit()
        self._conn = conn

    async def close(self) -> None:
        if self._conn is not None:
            try:
                if self._conn.in_transaction:
                    await self._conn.rollback()
            except Exception:
                pass
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("SqliteStore is not connected. Call `await store.connect()` first.")
        return self._conn

    @asynccontextmanager
    async def _write_tx(self) -> AsyncIterator[aiosqlite.Connection]:
        """Serialize writes and guarantee rollback on errors or task cancellation."""
        async with self._lock:
            conn = self.conn
            try:
                yield conn
                await conn.commit()
            except BaseException:
                try:
                    await conn.rollback()
                except Exception:
                    pass
                raise

    # ------------------------------------------------------------------
    # Matches & Seats
    # ------------------------------------------------------------------

    async def save_match(self, match: Match) -> None:
        async with self._write_tx() as conn:
            await conn.execute(
                """
                INSERT INTO matches (
                    match_id, game_id, game_version, title, status, seed,
                    config_json, limits_json, outcome_json,
                    current_round_no, current_phase_id, current_turn_seq, last_event_seq,
                    parent_match_id, forked_from_seq,
                    created_at, started_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    title = excluded.title,
                    status = excluded.status,
                    config_json = excluded.config_json,
                    limits_json = excluded.limits_json,
                    outcome_json = excluded.outcome_json,
                    current_round_no = excluded.current_round_no,
                    current_phase_id = excluded.current_phase_id,
                    current_turn_seq = excluded.current_turn_seq,
                    last_event_seq = excluded.last_event_seq,
                    started_at = excluded.started_at,
                    finished_at = excluded.finished_at
                """,
                (
                    match.match_id,
                    match.game_id,
                    match.game_version,
                    match.title,
                    match.status.value,
                    match.seed,
                    _dumps(match.config),
                    match.limits.model_dump_json(),
                    match.outcome.model_dump_json() if match.outcome else None,
                    match.current_phase.round_no if match.current_phase else 0,
                    match.current_phase.phase_id if match.current_phase else None,
                    match.turn_seq,
                    match.event_seq,
                    match.parent_match_id,
                    match.forked_from_seq,
                    match.created_at.isoformat(),
                    match.started_at.isoformat() if match.started_at else None,
                    match.finished_at.isoformat() if match.finished_at else None,
                ),
            )
            for seat in match.seats:
                await self._upsert_seat_unlocked(match.match_id, seat)

    async def _upsert_seat_unlocked(self, match_id: str, seat: Seat) -> None:
        safe_config = _strip_secret_config_fields(seat.adapter_config)
        await self.conn.execute(
            """
            INSERT INTO match_seats (
                match_id, seat_id, display_name, avatar_color, adapter_type,
                model_label, adapter_config_json, seat_token_hash,
                last_acked_seq, role_card_acked, stats_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(match_id, seat_id) DO UPDATE SET
                display_name = excluded.display_name,
                avatar_color = excluded.avatar_color,
                adapter_type = excluded.adapter_type,
                model_label = excluded.model_label,
                adapter_config_json = excluded.adapter_config_json,
                seat_token_hash = excluded.seat_token_hash,
                last_acked_seq = excluded.last_acked_seq,
                role_card_acked = excluded.role_card_acked,
                stats_json = excluded.stats_json
            """,
            (
                match_id,
                seat.seat_id,
                seat.display_name,
                seat.avatar_color,
                seat.adapter_type.value,
                seat.model_label,
                _dumps(safe_config),
                seat.seat_token_hash,
                seat.last_acked_event_seq,
                1 if seat.role_card_acked else 0,
                seat.stats.model_dump_json(),
            ),
        )

    async def save_seat(self, match_id: str, seat: Seat) -> None:
        async with self._write_tx():
            await self._upsert_seat_unlocked(match_id, seat)

    async def load_match(self, match_id: str) -> Match | None:
        async with self._lock:
            cur = await self.conn.execute("SELECT * FROM matches WHERE match_id = ?", (match_id,))
            row = await cur.fetchone()
            if row is None:
                return None
            return await self._hydrate_match_unlocked(row)

    async def list_matches(
        self,
        *,
        status: MatchStatus | None = None,
        game_id: str | None = None,
        limit: int = 50,
    ) -> list[Match]:
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if game_id is not None:
            clauses.append("game_id = ?")
            params.append(game_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM matches {where_sql} ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        async with self._lock:
            cur = await self.conn.execute(sql, tuple(params))
            rows = await cur.fetchall()
            result: list[Match] = []
            for row in rows:
                result.append(await self._hydrate_match_unlocked(row))
            return result

    async def list_recoverable_matches(self) -> list[Match]:
        async with self._lock:
            cur = await self.conn.execute(
                "SELECT * FROM matches WHERE status IN ('running', 'paused') ORDER BY created_at DESC"
            )
            rows = await cur.fetchall()
            return [await self._hydrate_match_unlocked(r) for r in rows]

    async def _hydrate_match_unlocked(self, row: aiosqlite.Row) -> Match:
        match_id = row["match_id"]
        seat_cur = await self.conn.execute(
            "SELECT * FROM match_seats WHERE match_id = ? ORDER BY seat_id ASC",
            (match_id,),
        )
        seat_rows = await seat_cur.fetchall()
        seats: list[Seat] = []
        for sr in seat_rows:
            seats.append(
                Seat(
                    seat_id=sr["seat_id"],
                    display_name=sr["display_name"],
                    avatar_color=sr["avatar_color"],
                    adapter_type=AdapterType(sr["adapter_type"]),
                    model_label=sr["model_label"],
                    adapter_config=json.loads(sr["adapter_config_json"]),
                    presence_state=SeatPresenceState.UNCLAIMED,
                    seat_token_hash=sr["seat_token_hash"],
                    last_acked_event_seq=int(sr["last_acked_seq"]),
                    role_card_acked=bool(sr["role_card_acked"]),
                    stats=SeatStats.model_validate_json(sr["stats_json"]),
                )
            )

        # Load latest snapshot phase_state & queued_interventions if present
        snap_cur = await self.conn.execute(
            "SELECT phase_state_json, queued_god_json FROM snapshots WHERE match_id = ? ORDER BY turn_seq DESC LIMIT 1",
            (match_id,),
        )
        snap_row = await snap_cur.fetchone()
        current_phase = (
            PhaseState.model_validate_json(snap_row["phase_state_json"])
            if snap_row is not None
            else None
        )
        queued_god = (
            [QueuedGodIntervention.model_validate(item) for item in json.loads(snap_row["queued_god_json"])]
            if snap_row is not None
            else []
        )

        outcome = (
            GameOutcome.model_validate_json(row["outcome_json"])
            if row["outcome_json"]
            else None
        )

        return Match(
            match_id=match_id,
            game_id=row["game_id"],
            game_version=row["game_version"],
            title=row["title"],
            status=MatchStatus(row["status"]),
            seed=int(row["seed"]),
            config=json.loads(row["config_json"]),
            seats=seats,
            current_phase=current_phase,
            turn_seq=int(row["current_turn_seq"]),
            event_seq=int(row["last_event_seq"]),
            limits=MatchLimits.model_validate_json(row["limits_json"]),
            queued_interventions=queued_god,
            outcome=outcome,
            parent_match_id=row["parent_match_id"],
            forked_from_seq=row["forked_from_seq"],
            created_at=_parse_dt(row["created_at"]) or utc_now(),
            started_at=_parse_dt(row["started_at"]),
            finished_at=_parse_dt(row["finished_at"]),
        )

    # ------------------------------------------------------------------
    # Snapshots (PK: match_id, turn_seq — in-place UPDATE for pending)
    # ------------------------------------------------------------------

    async def save_snapshot(
        self,
        *,
        match_id: str,
        turn_seq: int,
        event_seq: int,
        phase_state: PhaseState,
        game_state: dict[str, Any],
        rng_state_json: str,
        pending_actions: dict[str, ActionInput],
        queued_god: list[QueuedGodIntervention],
        god_view_cache: dict[str, Any] | None = None,
    ) -> None:
        now_iso = utc_now().isoformat()
        pending_dict = {k: v.model_dump(mode="json") for k, v in pending_actions.items()}
        queued_list = [q.model_dump(mode="json") for q in queued_god]
        async with self._write_tx() as conn:
            await conn.execute(
                """
                INSERT INTO snapshots (
                    match_id, turn_seq, event_seq, round_no, phase_id,
                    phase_state_json, active_turn_tokens_json, game_state_json,
                    rng_state_json, pending_actions_json, queued_god_json,
                    god_view_cache_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id, turn_seq) DO UPDATE SET
                    event_seq = excluded.event_seq,
                    round_no = excluded.round_no,
                    phase_id = excluded.phase_id,
                    phase_state_json = excluded.phase_state_json,
                    active_turn_tokens_json = excluded.active_turn_tokens_json,
                    game_state_json = excluded.game_state_json,
                    rng_state_json = excluded.rng_state_json,
                    pending_actions_json = excluded.pending_actions_json,
                    queued_god_json = excluded.queued_god_json,
                    god_view_cache_json = excluded.god_view_cache_json,
                    updated_at = excluded.updated_at
                """,
                (
                    match_id,
                    turn_seq,
                    event_seq,
                    phase_state.round_no,
                    phase_state.phase_id,
                    phase_state.model_dump_json(),
                    _dumps(phase_state.active_turn_tokens),
                    _dumps(game_state),
                    rng_state_json,
                    _dumps(pending_dict),
                    _dumps(queued_list),
                    _dumps(god_view_cache) if god_view_cache is not None else None,
                    now_iso,
                    now_iso,
                ),
            )

    async def update_snapshot_pending(
        self,
        *,
        match_id: str,
        turn_seq: int,
        event_seq: int,
        phase_state: PhaseState,
        pending_actions: dict[str, ActionInput],
        queued_god: list[QueuedGodIntervention],
    ) -> None:
        """In-place UPDATE on current (match_id, turn_seq) snapshot during simultaneous window."""
        now_iso = utc_now().isoformat()
        pending_dict = {k: v.model_dump(mode="json") for k, v in pending_actions.items()}
        queued_list = [q.model_dump(mode="json") for q in queued_god]
        async with self._write_tx() as conn:
            await conn.execute(
                """
                UPDATE snapshots
                SET event_seq = ?,
                    phase_state_json = ?,
                    active_turn_tokens_json = ?,
                    pending_actions_json = ?,
                    queued_god_json = ?,
                    updated_at = ?
                WHERE match_id = ? AND turn_seq = ?
                """,
                (
                    event_seq,
                    phase_state.model_dump_json(),
                    _dumps(phase_state.active_turn_tokens),
                    _dumps(pending_dict),
                    _dumps(queued_list),
                    now_iso,
                    match_id,
                    turn_seq,
                ),
            )

    async def get_latest_snapshot(self, match_id: str) -> SnapshotRecord | None:
        async with self._lock:
            cur = await self.conn.execute(
                "SELECT * FROM snapshots WHERE match_id = ? ORDER BY turn_seq DESC LIMIT 1",
                (match_id,),
            )
            row = await cur.fetchone()
            return self._parse_snapshot_row(row) if row is not None else None

    async def get_snapshot_by_turn(self, match_id: str, turn_seq: int) -> SnapshotRecord | None:
        async with self._lock:
            cur = await self.conn.execute(
                "SELECT * FROM snapshots WHERE match_id = ? AND turn_seq = ?",
                (match_id, turn_seq),
            )
            row = await cur.fetchone()
            return self._parse_snapshot_row(row) if row is not None else None

    async def get_snapshot_at_or_before_event(
        self,
        match_id: str,
        event_seq: int,
    ) -> SnapshotRecord | None:
        async with self._lock:
            cur = await self.conn.execute(
                """
                SELECT * FROM snapshots
                WHERE match_id = ? AND event_seq <= ?
                ORDER BY turn_seq DESC LIMIT 1
                """,
                (match_id, event_seq),
            )
            row = await cur.fetchone()
            if row is None:
                cur = await self.conn.execute(
                    "SELECT * FROM snapshots WHERE match_id = ? ORDER BY turn_seq ASC LIMIT 1",
                    (match_id,),
                )
                row = await cur.fetchone()
            return self._parse_snapshot_row(row) if row is not None else None

    async def list_snapshot_summaries(self, match_id: str) -> list[dict[str, Any]]:
        async with self._lock:
            cur = await self.conn.execute(
                """
                SELECT turn_seq, event_seq, round_no, phase_id, created_at, updated_at
                FROM snapshots WHERE match_id = ? ORDER BY turn_seq ASC
                """,
                (match_id,),
            )
            rows = await cur.fetchall()
            return [
                {
                    "turn_seq": int(r["turn_seq"]),
                    "event_seq": int(r["event_seq"]),
                    "round_no": int(r["round_no"]),
                    "phase_id": r["phase_id"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    @staticmethod
    def _parse_snapshot_row(row: aiosqlite.Row) -> SnapshotRecord:
        phase_state = PhaseState.model_validate_json(row["phase_state_json"])
        active_tokens = json.loads(row["active_turn_tokens_json"])
        # Ensure phase_state reflects persisted active_turn_tokens
        if active_tokens and not phase_state.active_turn_tokens:
            phase_state.active_turn_tokens = active_tokens
        pending_raw = json.loads(row["pending_actions_json"])
        pending_actions = {
            seat_id: ActionInput.model_validate(act)
            for seat_id, act in pending_raw.items()
        }
        queued_god = [
            QueuedGodIntervention.model_validate(item)
            for item in json.loads(row["queued_god_json"])
        ]
        god_view_cache = (
            json.loads(row["god_view_cache_json"])
            if row["god_view_cache_json"]
            else None
        )
        return SnapshotRecord(
            match_id=row["match_id"],
            turn_seq=int(row["turn_seq"]),
            event_seq=int(row["event_seq"]),
            round_no=int(row["round_no"]),
            phase_id=row["phase_id"],
            phase_state=phase_state,
            active_turn_tokens=active_tokens,
            game_state=json.loads(row["game_state_json"]),
            rng_state_json=row["rng_state_json"],
            pending_actions=pending_actions,
            queued_god=queued_god,
            god_view_cache=god_view_cache,
            created_at=_parse_dt(row["created_at"]) or utc_now(),
            updated_at=_parse_dt(row["updated_at"]) or utc_now(),
        )

    # ------------------------------------------------------------------
    # Turn Receipts (Idempotency & Anti-Tamper)
    # ------------------------------------------------------------------

    async def get_turn_receipt(
        self,
        match_id: str,
        turn_token: str,
    ) -> TurnReceiptRecord | None:
        async with self._lock:
            cur = await self.conn.execute(
                "SELECT * FROM turn_receipts WHERE match_id = ? AND turn_token = ?",
                (match_id, turn_token),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            return TurnReceiptRecord(
                match_id=row["match_id"],
                turn_token=row["turn_token"],
                seat_id=row["seat_id"],
                turn_seq=int(row["turn_seq"]),
                window_id=row["window_id"],
                action_hash=row["action_hash"],
                response=json.loads(row["response_json"]),
                accepted_at=_parse_dt(row["accepted_at"]) or utc_now(),
            )

    async def save_turn_receipt(
        self,
        *,
        match_id: str,
        turn_token: str,
        seat_id: str,
        turn_seq: int,
        window_id: str,
        action_hash: str,
        response: dict[str, Any],
    ) -> None:
        now_iso = utc_now().isoformat()
        async with self._write_tx() as conn:
            await conn.execute(
                """
                INSERT OR REPLACE INTO turn_receipts (
                    match_id, turn_token, seat_id, turn_seq, window_id,
                    action_hash, response_json, accepted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    match_id,
                    turn_token,
                    seat_id,
                    turn_seq,
                    window_id,
                    action_hash,
                    _dumps(response),
                    now_iso,
                ),
            )

    # ------------------------------------------------------------------
    # Bookmarks
    # ------------------------------------------------------------------

    async def create_bookmark(self, bookmark: Bookmark) -> Bookmark:
        async with self._write_tx() as conn:
            await conn.execute(
                """
                INSERT INTO bookmarks (
                    bookmark_id, match_id, event_seq, turn_seq, tag, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bookmark.bookmark_id,
                    bookmark.match_id,
                    bookmark.event_seq,
                    bookmark.turn_seq,
                    bookmark.tag,
                    bookmark.note,
                    bookmark.created_at.isoformat(),
                ),
            )
            return bookmark

    async def list_bookmarks(self, match_id: str) -> list[Bookmark]:
        async with self._lock:
            cur = await self.conn.execute(
                "SELECT * FROM bookmarks WHERE match_id = ? ORDER BY event_seq ASC",
                (match_id,),
            )
            rows = await cur.fetchall()
            return [
                Bookmark(
                    bookmark_id=r["bookmark_id"],
                    match_id=r["match_id"],
                    event_seq=int(r["event_seq"]),
                    turn_seq=int(r["turn_seq"]),
                    tag=r["tag"],
                    note=r["note"],
                    created_at=_parse_dt(r["created_at"]) or utc_now(),
                )
                for r in rows
            ]

    async def delete_bookmark(self, match_id: str, bookmark_id: str) -> bool:
        async with self._write_tx() as conn:
            cur = await conn.execute(
                "DELETE FROM bookmarks WHERE match_id = ? AND bookmark_id = ?",
                (match_id, bookmark_id),
            )
            return cur.rowcount > 0


def _strip_secret_config_fields(config: dict[str, Any]) -> dict[str, Any]:
    """Never persist raw API keys or tokens into SQLite match_seats.adapter_config_json."""
    forbidden = {
        "api_key",
        "inline_api_key",
        "raw_api_key",
        "secret",
        "seat_token",
        "god_token",
        "authorization",
    }
    cleaned: dict[str, Any] = {}
    for k, v in config.items():
        if k.lower() in forbidden:
            continue
        if isinstance(v, dict):
            cleaned[k] = _strip_secret_config_fields(v)
        else:
            cleaned[k] = v
    return cleaned
