"""Canonical game-agnostic domain models and enums for TableZero.

Single Source of Truth aligned with the TableZero platform specifications
(01/02/03/04, including all 4 Phase 0 freeze adjustments in section 4).

All core enum values are strictly lowercase (except wire PollStatus literals).
Zero game-specific concepts are permitted in this module.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field, model_validator


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def hash_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of a seat/god token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_seat_token() -> str:
    """Generate a fresh seat_token in canonical st_<24hex> format."""
    return f"st_{secrets.token_hex(12)}"


def generate_turn_token(match_id: str, turn_seq: int, seat_id: str) -> str:
    """Generate a unique turn_token in canonical tt_<m>_t<tseq>_<seat>_<8hex> format."""
    short_m = match_id[-6:] if len(match_id) > 6 else match_id
    return f"tt_{short_m}_t{turn_seq}_{seat_id}_{secrets.token_hex(4)}"


def canonical_action_hash(action_type: str, payload: dict[str, Any]) -> str:
    """Compute canonical SHA-256 fingerprint of {action_type, payload} for idempotency & anti-tamper."""
    blob = json.dumps(
        {"action_type": action_type, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ============================================================================
# Core Enums (all lowercase)
# ============================================================================


class MatchStatus(str, Enum):
    LOBBY = "lobby"
    RUNNING = "running"
    PAUSED = "paused"
    FINISHED = "finished"
    ABORTED = "aborted"


class AdapterType(str, Enum):
    CLI = "cli"
    MCP = "mcp"
    API_HOSTED = "api_hosted"
    HUMAN_WEB = "human_web"
    RULE_BOT = "rule_bot"


class SeatPresenceState(str, Enum):
    UNCLAIMED = "unclaimed"
    READY = "ready"
    WAITING_ACTION = "waiting_action"
    THINKING = "thinking"
    SUBMITTED = "submitted"
    PAUSED = "paused"
    DISCONNECTED = "disconnected"
    ELIMINATED = "eliminated"


class TurnMode(str, Enum):
    SIMULTANEOUS = "simultaneous"
    SEQUENTIAL = "sequential"
    SYSTEM_AUTO = "system_auto"


class PendingVisibility(str, Enum):
    HIDDEN = "hidden"
    SUBMITTED_STATUS_ONLY = "submitted_status_only"
    PUBLIC = "public"


class TimeoutBehavior(str, Enum):
    PAUSE_FOR_GOD = "pause_for_god"
    AUTO_FALLBACK = "auto_fallback"


class GodCardTiming(str, Enum):
    """Frozen per 04 section 4 adjustment #4."""

    IMMEDIATE = "immediate"
    NEXT_TURN_BOUNDARY = "next_turn_boundary"
    NEXT_PHASE_BOUNDARY = "next_phase_boundary"


class WsFrameType(str, Enum):
    """Canonical 8 downstream WebSocket frame types."""

    SNAPSHOT_FULL = "snapshot.full"
    EVENT_APPENDED = "event.appended"
    THOUGHT_EMITTED = "thought.emitted"
    TURN_OPENED = "turn.opened"
    SEAT_PRESENCE = "seat.presence"
    SEAT_THINKING_PROGRESS = "seat.thinking_progress"
    MATCH_STATE_CHANGED = "match.state_changed"
    COST_UPDATED = "cost.updated"


class PollStatus(str, Enum):
    """Canonical CLI / Long-Poll status literals (04 section 4 adjustment #1: MATCH_ENDED)."""

    YOUR_TURN = "YOUR_TURN"
    WAITING = "WAITING"
    PAUSED = "PAUSED"
    INVALID_ACTION = "INVALID_ACTION"
    TURN_EXPIRED = "TURN_EXPIRED"
    ELIMINATED_EXIT = "ELIMINATED_EXIT"
    MATCH_ENDED = "MATCH_ENDED"


# ============================================================================
# Match, Limits, and Seat Models
# ============================================================================


class MatchLimits(BaseModel):
    max_rounds: int = 30
    max_total_turns: int = 300
    max_consecutive_system_steps: int = 16
    default_turn_timeout_sec: int = 0  # 0 = unlimited for API/Human/Bot; CLI/MCP use external_turn_timeout_sec
    external_turn_timeout_sec: int = 300  # safety timeout for CLI/MCP seats when default_turn_timeout_sec == 0
    poll_timeout_sec: int = 45
    max_consecutive_invalid_actions_cli: int = 5
    max_consecutive_invalid_actions_api: int = 3
    stall_warning_sec: int = 300
    cost_guard_usd: float | None = None
    token_budget: int | None = None


class SeatStats(BaseModel):
    actions_submitted: int = 0
    timeouts: int = 0
    invalid_retries: int = 0
    wait_polls: int = 0
    total_think_ms: int = 0
    est_prompt_tokens: int = 0
    est_completion_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    est_cost_usd: float = 0.0


class Seat(BaseModel):
    seat_id: str
    display_name: str
    avatar_color: str
    adapter_type: AdapterType
    model_label: str | None = None
    adapter_config: dict[str, Any] = Field(default_factory=dict)
    presence_state: SeatPresenceState = SeatPresenceState.UNCLAIMED
    seat_token_hash: str = ""
    last_seen_at: datetime | None = None
    last_acked_event_seq: int = 0
    role_card_acked: bool = False
    role_brief_seq: int = 0
    stats: SeatStats = Field(default_factory=SeatStats)

    def to_public_info(self) -> SeatPublicInfo:
        """Return safe seat metadata without seat_token_hash or secret fields."""
        return SeatPublicInfo(
            seat_id=self.seat_id,
            display_name=self.display_name,
            avatar_color=self.avatar_color,
            adapter_type=self.adapter_type,
            model_label=self.model_label,
            presence_state=self.presence_state,
            last_seen_at=self.last_seen_at,
            stats=self.stats,
        )


class SeatPublicInfo(BaseModel):
    seat_id: str
    display_name: str
    avatar_color: str
    adapter_type: AdapterType
    model_label: str | None = None
    presence_state: SeatPresenceState = SeatPresenceState.UNCLAIMED
    last_seen_at: datetime | None = None
    stats: SeatStats = Field(default_factory=SeatStats)


class SeatPresenceSnapshot(BaseModel):
    seat_id: str
    adapter_type: AdapterType
    state: SeatPresenceState
    thinking_since_ms: int | None = None
    last_heartbeat_ms: int | None = None
    stream_stage: Literal["idle", "waiting_ttft", "reasoning", "generating"] = "idle"
    stream_chars: int = 0
    estimated_tps: float | None = None
    error_message: str | None = None


class ThinkingProgressEvent(BaseModel):
    """Throttled streaming telemetry emitted by BYOK hosted adapters (God-only)."""

    seat_id: str
    turn_token: str | None = None
    stage: Literal["idle", "waiting_ttft", "reasoning", "generating"] = "waiting_ttft"
    elapsed_sec: float = 0.0
    stream_chars: int = 0
    estimated_tps: float | None = None
    preview_text: str | None = None
    reasoning_preview: str | None = None


class SeatUsageDelta(BaseModel):
    """Incremental token / timing / cost update reported by an adapter."""

    seat_id: str
    think_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    est_cost_usd: float = 0.0
    wait_polls: int = 0


# ============================================================================
# Phase & Turn Scheduling Primitives
# ============================================================================


class TurnPolicy(BaseModel):
    mode: TurnMode
    expected_seats: list[str] = Field(default_factory=list)
    pending_visibility: PendingVisibility = PendingVisibility.SUBMITTED_STATUS_ONLY
    timeout_sec: int | None = None
    timeout_behavior: TimeoutBehavior = TimeoutBehavior.PAUSE_FOR_GOD
    allow_early_resolve: bool = True


class PhaseTransition(BaseModel):
    round_no: int
    phase_id: str
    phase_label: str


class PhaseState(BaseModel):
    round_no: int
    phase_id: str
    phase_label: str
    window_id: str
    policy: TurnPolicy
    active_turn_tokens: dict[str, str] = Field(default_factory=dict)
    opened_at: datetime
    deadline_at: datetime | None = None
    submitted_seats: list[str] = Field(default_factory=list)


# ============================================================================
# Action Input / Submission / Envelope Models
# ============================================================================


class ActionInput(BaseModel):
    """Pure game-rule input passed into GamePlugin.validate_action / apply_action / resolve_batch."""

    action_type: str
    payload: dict[str, Any] = Field(default_factory=dict)


class ActionSubmission(BaseModel):
    """Flat wire payload submitted by CLI / MCP / API / Human clients."""

    turn_token: str
    ack_seq: int | None = None
    action_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    inner_thought: str | None = None
    spectator_note: str | None = Field(
        default=None,
        description="Optional in-character tabletop broadcast line shown only to spectators (alias for inner_thought).",
    )
    mental_model: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _sync_spectator_note(self) -> ActionSubmission:
        if not (self.inner_thought or "").strip() and (self.spectator_note or "").strip():
            self.inner_thought = self.spectator_note
        return self


class ActionEnvelope(BaseModel):
    """Authoritative server-enriched audit envelope stored in EventLog & receipts."""

    match_id: str
    seat_id: str
    turn_seq: int
    window_id: str
    turn_token: str
    action_hash: str
    ack_seq: int | None = None
    action_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    inner_thought: str = ""
    mental_model: dict[str, Any] | None = None
    client_meta: dict[str, Any] = Field(default_factory=dict)


class ActionSpec(BaseModel):
    """Frozen per 04 section 4 adjustment #3: includes label + examples list."""

    action_type: str
    label: str
    description: str
    params_schema: dict[str, Any] = Field(default_factory=dict)
    examples: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def example(self) -> dict[str, Any] | None:
        return self.examples[0] if self.examples else None


class ValidationResult(BaseModel):
    ok: bool
    error_code: str | None = None
    reason: str = ""
    hint: str = ""


class GameOutcome(BaseModel):
    winner_seats: list[str] = Field(default_factory=list)
    winner_factions: list[str] = Field(default_factory=list)
    reason: str
    scores: dict[str, float] = Field(default_factory=dict)
    summary_stats: dict[str, Any] = Field(default_factory=dict)


# ============================================================================
# Domain Events & Visibility
# ============================================================================


class VisibilityScope(BaseModel):
    scope: Literal["public", "seats", "god_only"]
    seat_ids: list[str] = Field(default_factory=list)


class DomainEventDraft(BaseModel):
    """Event emitted by a GamePlugin before MatchActor assigns seq & timestamp."""

    event_type: str
    visibility: VisibilityScope
    actor_seat_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    summary_text: str = ""


class DomainEvent(BaseModel):
    """Immutable sequenced event persisted in events.jsonl."""

    event_seq: int
    match_id: str
    round_no: int
    phase_id: str
    turn_seq: int
    timestamp: datetime
    event_type: str
    visibility: VisibilityScope
    actor_seat_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    summary_text: str = ""
    hidden_phase: bool = False


# ============================================================================
# ViewProjection, WaitingSeatInfo, TurnPacket & Poll Response
# ============================================================================


class ViewProjection(BaseModel):
    """Strictly cropped state snapshot returned by GamePlugin.render_view(state, viewer).

    Must NEVER include mental_model or unresolved pending_actions.
    """

    viewer: str  # seat_id or "god"
    game_id: str
    round_no: int
    phase_id: str
    phase_label: str
    public_board: dict[str, Any] = Field(default_factory=dict)
    private_state: dict[str, Any] = Field(default_factory=dict)
    ui_hints: dict[str, Any] = Field(default_factory=dict)


class WaitingSeatInfo(BaseModel):
    """Frozen per 04 section 4 adjustment #2: structured waiting_for_seats element."""

    seat_id: str
    label: str
    state: SeatPresenceState
    elapsed_sec: int | float = 0


class TurnPacket(BaseModel):
    """Unified observation packet sent to an individual seat (CLI / MCP / API / Human)."""

    match_id: str
    seat_id: str
    match_status: MatchStatus
    round_no: int
    phase_id: str
    phase_label: str
    turn_seq: int
    window_id: str
    turn_token: str | None = None
    turn_policy_mode: TurnMode
    is_your_turn: bool
    waiting_for_seats: list[WaitingSeatInfo] = Field(default_factory=list)
    cursor_seq: int
    delta_events: list[DomainEvent] = Field(default_factory=list)
    view: ViewProjection
    legal_actions: list[ActionSpec] = Field(default_factory=list)
    deadline_at: datetime | None = None
    require_inner_thought: bool = False
    private_role_card: str | None = None
    role_brief_seq: int | None = None


class SeatPollResponse(BaseModel):
    """Unified response envelope for POST /join, POST /actions?wait_next=1, and GET /wait."""

    status: PollStatus
    match_id: str
    seat_id: str
    match_status: MatchStatus
    round_no: int = 0
    phase_id: str = ""
    phase_label: str = ""
    turn_seq: int = 0
    cursor_seq: int = 0
    waiting_for_seats: list[WaitingSeatInfo] = Field(default_factory=list)
    delta_events: list[DomainEvent] = Field(default_factory=list)
    turn_packet: TurnPacket | None = None
    game_rules_static: str | None = None
    private_role_card: str | None = None
    role_brief_seq: int | None = None
    outcome: GameOutcome | None = None
    summary: dict[str, Any] | None = None
    accepted: bool | None = None
    idempotent_replay: bool | None = None
    next_hint: str = ""


# ============================================================================
# God Interventions, Bookmarks & Match Container
# ============================================================================


class GodControlCommand(BaseModel):
    command: Literal[
        "pause",
        "resume",
        "nudge_seat",
        "force_skip_seat",
        "override_action",
        "adjust_timeout",
        "swap_seat_adapter",
        "abort",
    ]
    target_seat_id: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class GodCardSpec(BaseModel):
    card_id: str
    name: str
    description: str
    allowed_phases: list[str] = Field(default_factory=lambda: ["*"])
    default_timing: GodCardTiming = GodCardTiming.NEXT_TURN_BOUNDARY
    params_schema: dict[str, Any] = Field(default_factory=dict)
    public_announcement: bool = True


class GodInterventionRequest(BaseModel):
    """Payload accepted by POST /api/v1/matches/{match_id}/god/interventions."""

    intervention_id: str | None = None
    card_id: str
    params: dict[str, Any] = Field(default_factory=dict)
    timing: GodCardTiming | None = Field(
        default=None,
        validation_alias=AliasChoices("timing", "apply_timing"),
    )
    announcement: str | None = None


class QueuedGodIntervention(BaseModel):
    intervention_id: str
    card_id: str
    params: dict[str, Any] = Field(default_factory=dict)
    timing: GodCardTiming = GodCardTiming.NEXT_TURN_BOUNDARY
    announcement: str | None = None
    queued_at: datetime


class Bookmark(BaseModel):
    bookmark_id: str
    match_id: str
    event_seq: int
    turn_seq: int
    tag: str
    note: str = ""
    created_at: datetime


class Match(BaseModel):
    match_id: str
    game_id: str
    game_version: str
    title: str
    status: MatchStatus
    seed: int
    config: dict[str, Any] = Field(default_factory=dict)
    seats: list[Seat] = Field(default_factory=list)
    current_phase: PhaseState | None = None
    turn_seq: int = 0
    event_seq: int = 0
    limits: MatchLimits = Field(default_factory=MatchLimits)
    queued_interventions: list[QueuedGodIntervention] = Field(default_factory=list)
    outcome: GameOutcome | None = None
    parent_match_id: str | None = None
    forked_from_seq: int | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def get_seat(self, seat_id: str) -> Seat | None:
        for seat in self.seats:
            if seat.seat_id == seat_id:
                return seat
        return None
