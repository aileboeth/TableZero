"""Seat-scoped REST & Long-Polling routes (`/api/v1/matches/{match_id}/seats/{seat_id}/...`)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from server.api.deps import AppContext, extract_seat_token, get_ctx
from server.core.models import ActionSubmission, PollStatus, SeatPollResponse

router = APIRouter(prefix="/api/v1/matches/{match_id}/seats/{seat_id}", tags=["seat"])


class SeatJoinBody(BaseModel):
    client_label: str | None = None
    wait: bool = True
    timeout: int = 45
    adapter_type: str | None = None


def _parse_bool_flag(raw: str | bool | int) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int):
        return raw != 0
    return str(raw).strip().lower() not in ("0", "false", "no", "off", "")


@router.post("/join")
async def seat_join(
    match_id: str,
    seat_id: str,
    request: Request,
    body: SeatJoinBody | None = None,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    raw_token = extract_seat_token(request)
    actor = await ctx.match_manager.get_actor(match_id)
    actor.verify_seat_token(seat_id, raw_token)

    req_body = body or SeatJoinBody()
    resp = await actor.seat_join(
        seat_id=seat_id,
        client_label=req_body.client_label,
        wait=req_body.wait,
        timeout_sec=req_body.timeout,
    )
    return resp.model_dump(mode="json")


@router.post("/actions")
async def submit_seat_action(
    match_id: str,
    seat_id: str,
    submission: ActionSubmission,
    request: Request,
    wait_next: str = Query(default="1"),
    timeout: int = Query(default=45, ge=1, le=50),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    raw_token = extract_seat_token(request)
    actor = await ctx.match_manager.get_actor(match_id)
    actor.verify_seat_token(seat_id, raw_token)

    should_wait = _parse_bool_flag(wait_next)
    res = await actor.submit_action(
        seat_id=seat_id,
        submission=submission,
    )

    if not should_wait:
        return {
            "accepted": res["accepted"],
            "idempotent_replay": res["idempotent_replay"],
            "turn_seq": res["turn_seq"],
            "window_id": res["window_id"],
            "cursor_seq": res["cursor_seq"],
            "same_seat_next_turn": res["same_seat_next_turn"],
            "turn_packet": (
                res["next_turn_packet"].model_dump(mode="json")
                if res.get("next_turn_packet") is not None
                else None
            ),
        }

    # Same-seat fast-path: return next TurnPacket immediately without blocking!
    if res.get("same_seat_next_turn") and res.get("next_turn_packet") is not None:
        pkt = res["next_turn_packet"]
        fast_resp = SeatPollResponse(
            status=PollStatus.YOUR_TURN,
            match_id=match_id,
            seat_id=seat_id,
            match_status=pkt.match_status,
            round_no=pkt.round_no,
            phase_id=pkt.phase_id,
            phase_label=pkt.phase_label,
            turn_seq=pkt.turn_seq,
            cursor_seq=pkt.cursor_seq,
            waiting_for_seats=pkt.waiting_for_seats,
            delta_events=pkt.delta_events,
            turn_packet=pkt,
            private_role_card=pkt.private_role_card,
            role_brief_seq=pkt.role_brief_seq,
            accepted=True,
            idempotent_replay=res["idempotent_replay"],
            next_hint=f"Consecutive turn (fast-path). Call `act` with turn_token={pkt.turn_token} and ack_seq={pkt.cursor_seq}.",
        )
        return fast_resp.model_dump(mode="json")

    # Block until next turn, exit, pause, match end, or 45s soft timeout
    poll_resp = await actor.wait_for_turn(
        seat_id=seat_id,
        since_seq=None,  # ack_seq was already processed in submit_action if provided
        timeout_sec=timeout,
        resync=False,
        accepted=True,
        idempotent_replay=res["idempotent_replay"],
    )
    return poll_resp.model_dump(mode="json")


@router.get("/wait")
async def seat_wait(
    match_id: str,
    seat_id: str,
    request: Request,
    since_seq: int | None = Query(default=None, ge=0),
    timeout: int = Query(default=45, ge=1, le=50),
    resync: str = Query(default="0"),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    raw_token = extract_seat_token(request)
    actor = await ctx.match_manager.get_actor(match_id)
    actor.verify_seat_token(seat_id, raw_token)

    resp = await actor.wait_for_turn(
        seat_id=seat_id,
        since_seq=since_seq,
        timeout_sec=timeout,
        resync=_parse_bool_flag(resync),
    )
    return resp.model_dump(mode="json")


@router.get("/status")
async def seat_status(
    match_id: str,
    seat_id: str,
    request: Request,
    since_seq: int | None = Query(default=None, ge=0),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    raw_token = extract_seat_token(request)
    actor = await ctx.match_manager.get_actor(match_id)
    actor.verify_seat_token(seat_id, raw_token)

    resp = await actor.get_seat_status(seat_id=seat_id, since_seq=since_seq)
    return resp.model_dump(mode="json")
