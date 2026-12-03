"""Authoritative GamePlugin contract for TableZero backend game plugins.

All backend games reside under `server/games/<game_id>/plugin.py` and export
`PLUGIN: GamePlugin`. The core platform interacts ONLY through this protocol.
"""

from __future__ import annotations

import random
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from server.core.models import (
    ActionInput,
    ActionSpec,
    DomainEventDraft,
    GameOutcome,
    GodCardSpec,
    GodCardTiming,
    PhaseTransition,
    TurnMode,
    TurnPolicy,
    ValidationResult,
    ViewProjection,
    VisibilityScope,
)

__all__ = [
    "ActionInput",
    "ActionSpec",
    "DomainEventDraft",
    "GameManifest",
    "GameOutcome",
    "GamePlugin",
    "GodCardSpec",
    "GodCardTiming",
    "PhaseTransition",
    "StepContext",
    "StepResult",
    "TurnMode",
    "TurnPolicy",
    "ValidationResult",
    "ViewProjection",
    "VisibilityScope",
]


class StepContext(BaseModel):
    """Deterministic execution context provided by MatchActor to plugin transitions."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    match_id: str
    round_no: int
    turn_seq: int
    rng: random.Random


class StepResult(BaseModel):
    """Pure result returned by plugin state transitions."""

    state: dict[str, Any]
    events: list[DomainEventDraft] = Field(default_factory=list)
    next_phase: PhaseTransition | None = None
    outcome: GameOutcome | None = None


class GameManifest(BaseModel):
    """Static metadata declared by a GamePlugin (Single Source of Truth for Lobby & Shell)."""

    game_id: str
    name: str
    version: str
    description: str
    min_players: int
    max_players: int
    tags: list[str] = Field(default_factory=list)
    factions: list[dict[str, str]] = Field(default_factory=list)
    presets: list[dict[str, Any]] = Field(default_factory=list)
    config_schema: dict[str, Any] = Field(default_factory=dict)
    god_cards: list[GodCardSpec] = Field(default_factory=list)
    ui_bundle_id: str
    supports_mental_model: bool = True
    mental_model_schema: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class GamePlugin(Protocol):
    """Pure, deterministic game rules & projection plugin protocol."""

    @property
    def manifest(self) -> GameManifest: ...

    def validate_config(self, config: dict[str, Any], seat_count: int) -> dict[str, Any]:
        """Validate seat_count and config; fill defaults; return normalized config."""
        ...

    def render_rules_prompt(
        self,
        config: dict[str, Any],
        seat_briefs: list[dict[str, Any]] | None = None,
    ) -> str:
        """Generate constant L0 static rules prompt (maximizes Prompt Cache across the match)."""
        ...

    def render_private_brief(self, state: dict[str, Any], seat_id: str) -> str:
        """Generate per-seat private role & objective brief (L0 private_role_card)."""
        ...

    def init_state(
        self,
        seats: list[dict[str, Any]],
        config: dict[str, Any],
        ctx: StepContext,
    ) -> StepResult:
        """Initialize game state, initial phase, and opening events."""
        ...

    def get_turn_policy(self, state: dict[str, Any]) -> TurnPolicy:
        """Return scheduling policy (mode, expected_seats, pending_visibility, timeouts)."""
        ...

    def get_exited_seats(self, state: dict[str, Any]) -> list[str]:
        """Authoritative list of seat_ids permanently exited from the match (drives ELIMINATED_EXIT)."""
        ...

    def get_legal_actions(self, state: dict[str, Any], seat_id: str) -> list[ActionSpec]:
        """Compute currently legal actions and dynamic parameter schemas for seat_id."""
        ...

    def validate_action(
        self,
        state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
    ) -> ValidationResult:
        """Validate action; on failure return actionable reason & hint for LLM self-repair."""
        ...

    def default_action(self, state: dict[str, Any], seat_id: str) -> ActionInput:
        """Return a guaranteed-legal safe fallback action for timeout/skip."""
        ...

    def apply_action(
        self,
        state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
        ctx: StepContext,
    ) -> StepResult:
        """SEQUENTIAL mode: apply a single seat's action."""
        ...

    def resolve_batch(
        self,
        state: dict[str, Any],
        actions: dict[str, ActionInput],
        ctx: StepContext,
    ) -> StepResult:
        """SIMULTANEOUS mode: atomically resolve all expected seats' actions."""
        ...

    def advance_system_phase(
        self,
        state: dict[str, Any],
        ctx: StepContext,
    ) -> StepResult:
        """SYSTEM_AUTO mode: advance game state without player input."""
        ...

    def on_phase_enter(
        self,
        state: dict[str, Any],
        phase_id: str,
        ctx: StepContext,
    ) -> StepResult | None:
        """Optional hook executed when entering a new phase."""
        ...

    def on_phase_exit(
        self,
        state: dict[str, Any],
        phase_id: str,
        ctx: StepContext,
    ) -> StepResult | None:
        """Optional hook executed when exiting a phase."""
        ...

    def apply_god_card(
        self,
        state: dict[str, Any],
        card_id: str,
        params: dict[str, Any],
        ctx: StepContext,
    ) -> StepResult:
        """Apply a God intervention card after MatchActor verifies allowed_phases."""
        ...

    def render_view(
        self,
        state: dict[str, Any],
        viewer: str,  # seat_id or "god"
    ) -> ViewProjection:
        """Strictly crop state for viewer ('god' or specific seat_id)."""
        ...

    def check_outcome(self, state: dict[str, Any]) -> GameOutcome | None:
        """Independent outcome check invoked by MatchActor after every step/intervention."""
        ...

    def is_epoch_boundary(
        self,
        prev_phase: str,
        next_phase: str,
        state: dict[str, Any],
    ) -> bool:
        """Optional hook signaling a macro boundary for L2 Prompt Cache compaction."""
        ...
