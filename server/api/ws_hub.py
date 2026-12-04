"""WebSocket broadcast hub implementing the 8 canonical downstream frames & last_seq catch-up.

Endpoint:
  ws://127.0.0.1:<port>/ws/matches/{match_id}?role=god|seat&token=<token>&last_seq=<int>

8 Canonical Frames (WsFrameType):
  1. snapshot.full
  2. event.appended
  3. thought.emitted          (God ONLY)
  4. turn.opened              (God + targeted seat)
  5. seat.presence            (God gets full snapshot; seat gets sanitized state)
  6. seat.thinking_progress   (God ONLY)
  7. match.state_changed
  8. cost.updated             (God ONLY)
"""

from __future__ import annotations

import asyncio
import copy
import logging
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import WebSocket

from server.core.models import (
    DomainEvent,
    GameOutcome,
    MatchStatus,
    PendingVisibility,
    PhaseState,
    SeatPresenceSnapshot,
    SeatPresenceState,
    ThinkingProgressEvent,
    TurnPacket,
    WsFrameType,
    utc_now,
)
from server.core.visibility import VisibilityFilter

logger = logging.getLogger(__name__)

_HIDDEN_PHASE_ID = "hidden_phase"
_HIDDEN_PHASE_LABEL = "暗夜/隐蔽阶段（请等待）"
_HIDDEN_MASKED_STATES: frozenset[SeatPresenceState] = frozenset(
    {
        SeatPresenceState.WAITING_ACTION,
        SeatPresenceState.THINKING,
        SeatPresenceState.SUBMITTED,
    }
)


def _is_hidden_visibility(pending_visibility: PendingVisibility | str | None) -> bool:
    if isinstance(pending_visibility, PendingVisibility):
        return pending_visibility == PendingVisibility.HIDDEN
    return str(pending_visibility or "").lower() == PendingVisibility.HIDDEN.value


@dataclass(eq=False)
class WsClient:
    websocket: WebSocket
    match_id: str
    role: Literal["god", "seat"]
    seat_id: str | None = None
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class WsHub:
    """Manages active WebSocket subscriptions per match with strict role isolation."""

    def __init__(self) -> None:
        self._clients: dict[str, set[WsClient]] = {}

    def register(
        self,
        websocket: WebSocket,
        match_id: str,
        role: Literal["god", "seat"],
        seat_id: str | None = None,
    ) -> WsClient:
        client = WsClient(websocket=websocket, match_id=match_id, role=role, seat_id=seat_id)
        self._clients.setdefault(match_id, set()).add(client)
        return client

    def unregister(self, client: WsClient) -> None:
        bucket = self._clients.get(client.match_id)
        if bucket is not None:
            bucket.discard(client)
            if not bucket:
                self._clients.pop(client.match_id, None)

    def connection_count(self, match_id: str | None = None) -> int:
        if match_id is not None:
            return len(self._clients.get(match_id, ()))
        return sum(len(b) for b in self._clients.values())

    @staticmethod
    def _build_frame(
        frame_type: WsFrameType,
        match_id: str,
        payload: dict[str, Any],
        *,
        seq: int | None = None,
    ) -> dict[str, Any]:
        frame: dict[str, Any] = {
            "frame_type": frame_type.value,
            "match_id": match_id,
            "timestamp": utc_now().isoformat(),
            "payload": payload,
        }
        if seq is not None:
            frame["seq"] = seq
        return frame

    async def send_to_client(self, client: WsClient, frame: dict[str, Any]) -> bool:
        try:
            async with client.send_lock:
                await client.websocket.send_json(frame)
            return True
        except Exception as exc:
            logger.debug("WS send failed for match=%s role=%s: %s", client.match_id, client.role, exc)
            self.unregister(client)
            return False

    async def send_snapshot_full(
        self,
        client: WsClient,
        payload: dict[str, Any],
        *,
        seq: int | None = None,
    ) -> None:
        frame = self._build_frame(WsFrameType.SNAPSHOT_FULL, client.match_id, payload, seq=seq)
        await self.send_to_client(client, frame)

    async def broadcast_events(
        self,
        match_id: str,
        events: list[DomainEvent],
        *,
        god_view: dict[str, Any] | None = None,
    ) -> None:
        clients = list(self._clients.get(match_id, ()))
        if not clients or not events:
            return
        for client in clients:
            viewer = "god" if client.role == "god" else (client.seat_id or "")
            visible = VisibilityFilter.filter_events(events, viewer)
            for idx, ev in enumerate(visible):
                payload: dict[str, Any] = {"event": ev.model_dump(mode="json")}
                if client.role == "god" and god_view is not None and idx == len(visible) - 1:
                    payload["view"] = god_view
                frame = self._build_frame(
                    WsFrameType.EVENT_APPENDED,
                    match_id,
                    payload,
                    seq=ev.event_seq,
                )
                await self.send_to_client(client, frame)

    async def broadcast_thought(
        self,
        match_id: str,
        *,
        event_seq: int,
        round_no: int,
        phase_id: str,
        turn_seq: int,
        seat_id: str,
        inner_thought: str,
        reasoning_text: str | None = None,
        mental_model: dict[str, Any] | None = None,
    ) -> None:
        """Broadcast thought.emitted strictly to God subscribers."""
        clients = [c for c in self._clients.get(match_id, ()) if c.role == "god"]
        if not clients:
            return
        frame = self._build_frame(
            WsFrameType.THOUGHT_EMITTED,
            match_id,
            {
                "event_seq": event_seq,
                "round_no": round_no,
                "phase_id": phase_id,
                "turn_seq": turn_seq,
                "seat_id": seat_id,
                "inner_thought": inner_thought,
                "thought": inner_thought,
                "reasoning_text": reasoning_text,
                "mental_model": mental_model,
                "timestamp": utc_now().isoformat(),
            },
            seq=event_seq,
        )
        await asyncio.gather(*(self.send_to_client(c, frame) for c in clients))

    async def broadcast_turn_opened(
        self,
        match_id: str,
        *,
        round_no: int,
        phase_id: str,
        phase_label: str,
        turn_seq: int,
        window_id: str,
        expected_seats: list[str],
        turn_policy_mode: str = "simultaneous",
        deadline_at: str | None = None,
        god_view: dict[str, Any] | None = None,
        seat_packets: dict[str, TurnPacket] | None = None,
        seat_views: dict[str, dict[str, Any]] | None = None,
        event_seq: int | None = None,
        pending_visibility: PendingVisibility | str = PendingVisibility.SUBMITTED_STATUS_ONLY,
    ) -> None:
        clients = list(self._clients.get(match_id, ()))
        if not clients:
            return
        packets = seat_packets or {}
        sviews = seat_views or {}
        is_hidden = _is_hidden_visibility(pending_visibility)
        tasks = []
        for client in clients:
            if client.role == "god":
                data: dict[str, Any] = {
                    "round_no": round_no,
                    "phase_id": phase_id,
                    "phase_label": phase_label,
                    "turn_seq": turn_seq,
                    "window_id": window_id,
                    "expected_seats": expected_seats,
                    "turn_policy_mode": turn_policy_mode,
                    "deadline_at": deadline_at,
                }
                if god_view is not None:
                    data["view"] = god_view
                frame = self._build_frame(WsFrameType.TURN_OPENED, match_id, data, seq=event_seq)
                tasks.append(self.send_to_client(client, frame))
            elif client.seat_id is not None:
                is_expected = client.seat_id in expected_seats
                pkt = packets.get(client.seat_id)
                seat_expected = (
                    ([client.seat_id] if is_expected else [])
                    if is_hidden
                    else expected_seats
                )
                seat_phase_id = (
                    phase_id if (not is_hidden or is_expected) else _HIDDEN_PHASE_ID
                )
                seat_phase_label = (
                    phase_label if (not is_hidden or is_expected) else _HIDDEN_PHASE_LABEL
                )
                seat_data: dict[str, Any] = {
                    "round_no": round_no,
                    "phase_id": seat_phase_id,
                    "phase_label": seat_phase_label,
                    "turn_seq": turn_seq,
                    "window_id": window_id,
                    "expected_seats": seat_expected,
                    "turn_policy_mode": turn_policy_mode,
                    "is_your_turn": is_expected,
                    "deadline_at": deadline_at,
                }
                if pkt is not None:
                    pkt_dict = pkt.model_dump(mode="json")
                    seat_data["turn_packet"] = pkt_dict
                    seat_data["turn_token"] = pkt.turn_token
                    seat_data["legal_actions"] = pkt_dict.get("legal_actions", [])
                    seat_data["view"] = pkt_dict.get("view")
                elif client.seat_id in sviews:
                    seat_data["view"] = sviews[client.seat_id]
                frame = self._build_frame(WsFrameType.TURN_OPENED, match_id, seat_data, seq=event_seq)
                tasks.append(self.send_to_client(client, frame))
        if tasks:
            await asyncio.gather(*tasks)

    async def broadcast_seat_presence(
        self,
        match_id: str,
        presence: SeatPresenceSnapshot,
        *,
        submitted_seats: list[str] | None = None,
        god_pending_action: dict[str, Any] | None = None,
        hide_active_from_seats: bool = False,
    ) -> None:
        clients = list(self._clients.get(match_id, ()))
        if not clients:
            return
        god_payload: dict[str, Any] = {
            "seat_id": presence.seat_id,
            "presence_state": presence.state.value,
            "state": presence.state.value,
            "adapter_type": presence.adapter_type.value,
            "thinking_since_ms": presence.thinking_since_ms,
            "last_heartbeat_ms": presence.last_heartbeat_ms,
            "stream_stage": presence.stream_stage,
            "stream_chars": presence.stream_chars,
            "estimated_tps": presence.estimated_tps,
            "error_message": presence.error_message,
        }
        if submitted_seats is not None:
            god_payload["submitted_seats"] = list(submitted_seats)
        if god_pending_action is not None:
            god_payload["pending_action"] = god_pending_action

        # Seats receive strictly sanitized presence (no stream_chars/tps/error_message/pending_action)
        seat_payload: dict[str, Any] = {
            "seat_id": presence.seat_id,
            "presence_state": presence.state.value,
            "state": presence.state.value,
            "adapter_type": presence.adapter_type.value,
            "thinking_since_ms": presence.thinking_since_ms,
            "last_heartbeat_ms": presence.last_heartbeat_ms,
        }
        if submitted_seats is not None:
            seat_payload["submitted_seats"] = list(submitted_seats)

        god_frame = self._build_frame(WsFrameType.SEAT_PRESENCE, match_id, god_payload)
        seat_frame = self._build_frame(WsFrameType.SEAT_PRESENCE, match_id, seat_payload)

        hidden_other_frame: dict[str, Any] | None = None
        if hide_active_from_seats:
            masked_state = (
                SeatPresenceState.READY
                if presence.state in _HIDDEN_MASKED_STATES
                else presence.state
            )
            hidden_other_payload: dict[str, Any] = {
                "seat_id": presence.seat_id,
                "presence_state": masked_state.value,
                "state": masked_state.value,
                "adapter_type": presence.adapter_type.value,
                "thinking_since_ms": None,
                "last_heartbeat_ms": presence.last_heartbeat_ms,
            }
            hidden_other_frame = self._build_frame(
                WsFrameType.SEAT_PRESENCE,
                match_id,
                hidden_other_payload,
            )

        tasks = []
        for c in clients:
            if c.role == "god":
                tasks.append(self.send_to_client(c, god_frame))
            elif hide_active_from_seats:
                if c.seat_id == presence.seat_id:
                    own_payload = dict(seat_payload)
                    if submitted_seats is not None:
                        own_payload["submitted_seats"] = (
                            [c.seat_id] if c.seat_id in submitted_seats else []
                        )
                    own_frame = self._build_frame(
                        WsFrameType.SEAT_PRESENCE,
                        match_id,
                        own_payload,
                    )
                    tasks.append(self.send_to_client(c, own_frame))
                else:
                    assert hidden_other_frame is not None
                    tasks.append(self.send_to_client(c, hidden_other_frame))
            else:
                tasks.append(self.send_to_client(c, seat_frame))
        await asyncio.gather(*tasks)

    async def broadcast_thinking_progress(
        self,
        match_id: str,
        progress: ThinkingProgressEvent,
    ) -> None:
        """Broadcast seat.thinking_progress strictly to God subscribers."""
        clients = [c for c in self._clients.get(match_id, ()) if c.role == "god"]
        if not clients:
            return
        frame = self._build_frame(
            WsFrameType.SEAT_THINKING_PROGRESS,
            match_id,
            progress.model_dump(mode="json"),
        )
        await asyncio.gather(*(self.send_to_client(c, frame) for c in clients))

    async def broadcast_match_state_changed(
        self,
        match_id: str,
        *,
        status: MatchStatus,
        reason: str = "",
        outcome: GameOutcome | None = None,
        round_no: int = 0,
        phase_id: str = "",
        turn_seq: int = 0,
        event_seq: int = 0,
        current_phase: PhaseState | None = None,
        god_view: dict[str, Any] | None = None,
    ) -> None:
        clients = list(self._clients.get(match_id, ()))
        if not clients:
            return
        phase_dict = (
            current_phase.model_dump(mode="json", exclude={"active_turn_tokens"})
            if current_phase is not None
            else None
        )
        is_hidden = (
            current_phase is not None
            and current_phase.policy.pending_visibility == PendingVisibility.HIDDEN
        )
        base_payload: dict[str, Any] = {
            "status": status.value,
            "reason": reason,
            "round_no": round_no,
            "phase_id": phase_id,
            "turn_seq": turn_seq,
            "event_seq": event_seq,
            "current_phase": phase_dict,
            "outcome": outcome.model_dump(mode="json") if outcome else None,
        }
        tasks = []
        for client in clients:
            payload = dict(base_payload)
            if client.role == "god":
                if god_view is not None:
                    payload["view"] = god_view
            elif is_hidden and current_phase is not None and phase_dict is not None:
                is_expected = bool(
                    client.seat_id and client.seat_id in current_phase.policy.expected_seats
                )
                is_submitted = bool(
                    client.seat_id and client.seat_id in current_phase.submitted_seats
                )
                seat_phase = copy.deepcopy(phase_dict)
                if isinstance(seat_phase.get("policy"), dict):
                    seat_phase["policy"]["expected_seats"] = (
                        [client.seat_id] if (is_expected and client.seat_id) else []
                    )
                seat_phase["submitted_seats"] = (
                    [client.seat_id] if (is_submitted and client.seat_id) else []
                )
                is_turn = status == MatchStatus.RUNNING and is_expected and not is_submitted
                if not is_turn:
                    seat_phase["phase_id"] = _HIDDEN_PHASE_ID
                    seat_phase["phase_label"] = _HIDDEN_PHASE_LABEL
                    payload["phase_id"] = _HIDDEN_PHASE_ID
                payload["current_phase"] = seat_phase
            frame = self._build_frame(
                WsFrameType.MATCH_STATE_CHANGED,
                match_id,
                payload,
                seq=event_seq if event_seq > 0 else None,
            )
            tasks.append(self.send_to_client(client, frame))
        await asyncio.gather(*tasks)

    async def broadcast_cost_updated(
        self,
        match_id: str,
        *,
        seat_id: str,
        seat_stats: dict[str, Any],
        match_totals: dict[str, Any],
        all_seat_stats: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        """Broadcast cost.updated strictly to God subscribers."""
        clients = [c for c in self._clients.get(match_id, ()) if c.role == "god"]
        if not clients:
            return
        frame = self._build_frame(
            WsFrameType.COST_UPDATED,
            match_id,
            {
                "seat_id": seat_id,
                "stats": seat_stats,
                "seat_stats": all_seat_stats or {seat_id: seat_stats},
                "match_totals": match_totals,
                "total_prompt_tokens": match_totals.get("est_prompt_tokens", 0),
                "total_completion_tokens": match_totals.get("est_completion_tokens", 0),
                "total_cached_tokens": match_totals.get("cached_tokens", 0),
                "total_cost_usd": match_totals.get("est_cost_usd", 0.0),
            },
        )
        await asyncio.gather(*(self.send_to_client(c, frame) for c in clients))
