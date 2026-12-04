"""Strict visibility & information isolation engine (Defense in Depth).

Enforces core red line #3:
- `public` / `seats` / `god_only` scope filtering.
- Hard interception/stripping of `inner_thought`, `mental_model`, `pending_actions`,
  and secret tokens on every non-God boundary.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from server.core.models import (
    ActionInput,
    DomainEvent,
    PendingVisibility,
    ViewProjection,
)

# Sentinel phase_id projected to non-God seats for public events emitted during HIDDEN phases.
HIDDEN_PHASE_ID: str = "hidden_phase"

# Events that MUST NEVER be visible to ordinary seats regardless of declared scope.
GOD_ONLY_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "core.thought_recorded",
        "core.mental_model_updated",
        "core.seat_adapter_swapped",
    }
)

# Keys stripped recursively from any payload / view projection delivered to a seat.
FORBIDDEN_SEAT_KEYS: frozenset[str] = frozenset(
    {
        "inner_thought",
        "mental_model",
        "mental_models",
        "pending_actions",
        "seat_token",
        "seat_token_hash",
        "god_token",
        "api_key",
        "raw_api_key",
    }
)

# Keys stripped from plugin render_view output even for God (platform owns these channels).
PLATFORM_OWNED_GOD_ONLY_KEYS: frozenset[str] = frozenset(
    {
        "inner_thought",
        "mental_model",
        "mental_models",
        "pending_actions",
        "seat_token",
        "seat_token_hash",
        "god_token",
    }
)


def _strip_keys_recursive(obj: Any, forbidden: frozenset[str]) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_keys_recursive(v, forbidden)
            for k, v in obj.items()
            if k not in forbidden
        }
    if isinstance(obj, list):
        return [_strip_keys_recursive(item, forbidden) for item in obj]
    return obj


class VisibilityFilter:
    """Stateless permission & sanitization filter for events, views, and pending state."""

    @staticmethod
    def can_see_event(event: DomainEvent, viewer: str) -> bool:
        """Return True iff `viewer` ('god' or specific seat_id) is authorized to see `event`."""
        if viewer == "god":
            return True
        if event.event_type in GOD_ONLY_EVENT_TYPES:
            return False
        scope = event.visibility.scope
        if scope == "god_only":
            return False
        if scope == "public":
            return True
        if scope == "seats":
            return viewer in event.visibility.seat_ids
        return False

    @classmethod
    def filter_events(
        cls,
        events: Iterable[DomainEvent],
        viewer: str,
    ) -> list[DomainEvent]:
        """Filter and deep-sanitize events for `viewer`."""
        result: list[DomainEvent] = []
        is_god = viewer == "god"
        for event in events:
            if not cls.can_see_event(event, viewer):
                continue
            if is_god:
                result.append(event)
            else:
                clean_payload = _strip_keys_recursive(event.payload, FORBIDDEN_SEAT_KEYS)
                updates: dict[str, Any] = {"payload": clean_payload}
                if event.hidden_phase and event.visibility.scope == "public":
                    updates["phase_id"] = HIDDEN_PHASE_ID
                result.append(event.model_copy(update=updates))
        return result

    @staticmethod
    def sanitize_view_for_seat(view: ViewProjection, seat_id: str) -> ViewProjection:
        """Defense-in-depth enforcement that a seat view never carries God-only data."""
        if view.viewer != seat_id:
            raise PermissionError(
                f"ViewProjection viewer mismatch: expected '{seat_id}', got '{view.viewer}'."
            )
        return ViewProjection(
            viewer=seat_id,
            game_id=view.game_id,
            round_no=view.round_no,
            phase_id=view.phase_id,
            phase_label=view.phase_label,
            public_board=_strip_keys_recursive(view.public_board, FORBIDDEN_SEAT_KEYS),
            private_state=_strip_keys_recursive(view.private_state, FORBIDDEN_SEAT_KEYS),
            ui_hints=_strip_keys_recursive(view.ui_hints, FORBIDDEN_SEAT_KEYS),
        )

    @staticmethod
    def sanitize_god_view(view: ViewProjection) -> ViewProjection:
        """Keep plugin God view pure: strip platform-exclusive keys if accidentally leaked."""
        return ViewProjection(
            viewer="god",
            game_id=view.game_id,
            round_no=view.round_no,
            phase_id=view.phase_id,
            phase_label=view.phase_label,
            public_board=_strip_keys_recursive(view.public_board, PLATFORM_OWNED_GOD_ONLY_KEYS),
            private_state=_strip_keys_recursive(view.private_state, PLATFORM_OWNED_GOD_ONLY_KEYS),
            ui_hints=_strip_keys_recursive(view.ui_hints, PLATFORM_OWNED_GOD_ONLY_KEYS),
        )

    @staticmethod
    def filter_pending_actions_for_viewer(
        pending_actions: dict[str, ActionInput],
        pending_visibility: PendingVisibility,
        viewer: str,
    ) -> dict[str, dict[str, Any]]:
        """Expose unresolved pending actions ONLY to God (never to seats during simultaneous windows)."""
        if viewer != "god":
            return {}
        return {
            seat_id: action.model_dump(mode="json")
            for seat_id, action in pending_actions.items()
        }
