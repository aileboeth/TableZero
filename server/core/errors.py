"""Unified error codes (15 ERR_* codes) and structured exception hierarchy for TableZero."""

from __future__ import annotations

from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    """Canonical 15 error codes aligned across 01/02/03/04 specifications."""

    ERR_UNAUTHORIZED = "ERR_UNAUTHORIZED"
    ERR_FORBIDDEN_SEAT = "ERR_FORBIDDEN_SEAT"
    ERR_MATCH_NOT_FOUND = "ERR_MATCH_NOT_FOUND"
    ERR_SEAT_NOT_FOUND = "ERR_SEAT_NOT_FOUND"
    ERR_PLUGIN_NOT_FOUND = "ERR_PLUGIN_NOT_FOUND"
    ERR_MATCH_NOT_RUNNING = "ERR_MATCH_NOT_RUNNING"
    ERR_MATCH_PAUSED = "ERR_MATCH_PAUSED"
    ERR_NOT_YOUR_TURN = "ERR_NOT_YOUR_TURN"
    ERR_STALE_TURN_TOKEN = "ERR_STALE_TURN_TOKEN"
    ERR_ALREADY_SUBMITTED = "ERR_ALREADY_SUBMITTED"
    ERR_INVALID_ACTION_SCHEMA = "ERR_INVALID_ACTION_SCHEMA"
    ERR_ILLEGAL_GAME_MOVE = "ERR_ILLEGAL_GAME_MOVE"
    ERR_GOD_INTERVENTION_REJECTED = "ERR_GOD_INTERVENTION_REJECTED"
    ERR_UPSTREAM_TIMEOUT = "ERR_UPSTREAM_TIMEOUT"
    ERR_UPSTREAM_AUTH_FAILED = "ERR_UPSTREAM_AUTH_FAILED"
    ERR_BUDGET_EXCEEDED = "ERR_BUDGET_EXCEEDED"


ERROR_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.ERR_UNAUTHORIZED: 401,
    ErrorCode.ERR_FORBIDDEN_SEAT: 403,
    ErrorCode.ERR_MATCH_NOT_FOUND: 404,
    ErrorCode.ERR_SEAT_NOT_FOUND: 404,
    ErrorCode.ERR_PLUGIN_NOT_FOUND: 404,
    ErrorCode.ERR_MATCH_NOT_RUNNING: 409,
    ErrorCode.ERR_MATCH_PAUSED: 423,
    ErrorCode.ERR_NOT_YOUR_TURN: 409,
    ErrorCode.ERR_STALE_TURN_TOKEN: 409,
    ErrorCode.ERR_ALREADY_SUBMITTED: 409,
    ErrorCode.ERR_INVALID_ACTION_SCHEMA: 422,
    ErrorCode.ERR_ILLEGAL_GAME_MOVE: 422,
    ErrorCode.ERR_GOD_INTERVENTION_REJECTED: 409,
    ErrorCode.ERR_UPSTREAM_TIMEOUT: 504,
    ErrorCode.ERR_UPSTREAM_AUTH_FAILED: 502,
    ErrorCode.ERR_BUDGET_EXCEEDED: 429,
}


class ArenaError(Exception):
    """Structured domain/transport error serialized cleanly over HTTP/JSON."""

    def __init__(
        self,
        error_code: ErrorCode | str,
        message: str = "",
        *,
        http_status: int | None = None,
        reason: str = "",
        hint: str = "",
        extra: dict[str, Any] | None = None,
    ) -> None:
        code = ErrorCode(error_code) if isinstance(error_code, str) else error_code
        self.error_code: ErrorCode = code
        self.message: str = message or reason or code.value
        self.http_status: int = http_status if http_status is not None else ERROR_HTTP_STATUS[code]
        self.reason: str = reason or self.message
        self.hint: str = hint
        self.extra: dict[str, Any] = dict(extra or {})
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error_code": self.error_code.value,
            "message": self.message,
            "reason": self.reason,
        }
        if self.hint:
            payload["hint"] = self.hint
        if self.extra:
            payload.update(self.extra)
        return payload


class UnauthorizedError(ArenaError):
    def __init__(self, message: str = "Missing or invalid token.", **kwargs: Any) -> None:
        super().__init__(ErrorCode.ERR_UNAUTHORIZED, message, **kwargs)


class ForbiddenSeatError(ArenaError):
    def __init__(self, message: str = "Access forbidden for this seat or origin.", **kwargs: Any) -> None:
        super().__init__(ErrorCode.ERR_FORBIDDEN_SEAT, message, **kwargs)


class MatchNotFoundError(ArenaError):
    def __init__(self, match_id: str, **kwargs: Any) -> None:
        super().__init__(
            ErrorCode.ERR_MATCH_NOT_FOUND,
            f"Match '{match_id}' not found.",
            extra={"match_id": match_id, **(kwargs.pop("extra", None) or {})},
            **kwargs,
        )


class SeatNotFoundError(ArenaError):
    def __init__(self, seat_id: str, match_id: str = "", **kwargs: Any) -> None:
        extra = {"seat_id": seat_id}
        if match_id:
            extra["match_id"] = match_id
        extra.update(kwargs.pop("extra", None) or {})
        super().__init__(
            ErrorCode.ERR_SEAT_NOT_FOUND,
            f"Seat '{seat_id}' not found.",
            extra=extra,
            **kwargs,
        )


class PluginNotFoundError(ArenaError):
    def __init__(self, game_id: str, available: list[str] | None = None, **kwargs: Any) -> None:
        extra: dict[str, Any] = {"game_id": game_id}
        if available is not None:
            extra["available_games"] = available
        extra.update(kwargs.pop("extra", None) or {})
        super().__init__(
            ErrorCode.ERR_PLUGIN_NOT_FOUND,
            f"Game plugin '{game_id}' is not registered.",
            extra=extra,
            **kwargs,
        )


class MatchNotRunningError(ArenaError):
    def __init__(self, match_status: str, message: str = "", **kwargs: Any) -> None:
        extra = {"match_status": match_status, **(kwargs.pop("extra", None) or {})}
        super().__init__(
            ErrorCode.ERR_MATCH_NOT_RUNNING,
            message or f"Match is not running (current status: {match_status}).",
            extra=extra,
            **kwargs,
        )


class MatchPausedError(ArenaError):
    def __init__(self, message: str = "Match is currently paused by God.", **kwargs: Any) -> None:
        super().__init__(
            ErrorCode.ERR_MATCH_PAUSED,
            message,
            hint=kwargs.pop("hint", "Switch to `wait` and resume when the match unpauses."),
            **kwargs,
        )


class NotYourTurnError(ArenaError):
    def __init__(self, seat_id: str, **kwargs: Any) -> None:
        super().__init__(
            ErrorCode.ERR_NOT_YOUR_TURN,
            f"It is not currently seat '{seat_id}'s turn.",
            hint=kwargs.pop("hint", "Call `wait` to block until your next turn."),
            **kwargs,
        )


class StaleTurnTokenError(ArenaError):
    def __init__(
        self,
        message: str = "turn_token is expired or does not match the current window.",
        *,
        turn_packet: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        merged = dict(extra or {})
        merged.setdefault("status", "TURN_EXPIRED")
        if turn_packet is not None:
            merged["turn_packet"] = turn_packet
        super().__init__(
            ErrorCode.ERR_STALE_TURN_TOKEN,
            message,
            hint=kwargs.pop("hint", "Read the attached latest turn_packet or call `wait`."),
            extra=merged,
            **kwargs,
        )


class AlreadySubmittedError(ArenaError):
    def __init__(
        self,
        message: str = "An action with a different payload was already accepted for this turn_token.",
        **kwargs: Any,
    ) -> None:
        super().__init__(
            ErrorCode.ERR_ALREADY_SUBMITTED,
            message,
            hint=kwargs.pop("hint", "Your action for this window is locked. Wait for the next turn."),
            **kwargs,
        )


class InvalidActionSchemaError(ArenaError):
    def __init__(
        self,
        reason: str,
        *,
        hint: str = "",
        legal_actions: list[dict[str, Any]] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        merged = dict(extra or {})
        merged.setdefault("status", "INVALID_ACTION")
        if legal_actions is not None:
            merged["legal_actions"] = legal_actions
        super().__init__(
            ErrorCode.ERR_INVALID_ACTION_SCHEMA,
            reason,
            reason=reason,
            hint=hint,
            extra=merged,
        )


class IllegalGameMoveError(ArenaError):
    def __init__(
        self,
        reason: str,
        *,
        hint: str = "",
        legal_actions: list[dict[str, Any]] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        merged = dict(extra or {})
        merged.setdefault("status", "INVALID_ACTION")
        if legal_actions is not None:
            merged["legal_actions"] = legal_actions
        super().__init__(
            ErrorCode.ERR_ILLEGAL_GAME_MOVE,
            reason,
            reason=reason,
            hint=hint,
            extra=merged,
        )


class GodInterventionRejectedError(ArenaError):
    def __init__(self, reason: str, *, http_status: int = 409, **kwargs: Any) -> None:
        super().__init__(
            ErrorCode.ERR_GOD_INTERVENTION_REJECTED,
            reason,
            http_status=http_status,
            reason=reason,
            **kwargs,
        )


class UpstreamTimeoutError(ArenaError):
    def __init__(self, message: str = "Upstream hosted model timed out.", **kwargs: Any) -> None:
        super().__init__(ErrorCode.ERR_UPSTREAM_TIMEOUT, message, **kwargs)


class BudgetExceededError(ArenaError):
    def __init__(self, message: str = "Match or seat token/cost budget exceeded.", **kwargs: Any) -> None:
        super().__init__(ErrorCode.ERR_BUDGET_EXCEEDED, message, **kwargs)
