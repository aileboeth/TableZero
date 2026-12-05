"""Zero-cost deterministic RuleBot SeatAdapter (Push Mode).

Provides:
1. Universal game-agnostic legal-action sampler (reads ActionSpec.params_schema /
   examples and falls back cleanly to plugin.default_action) so ANY future game
   can run instant automated tests & local demos.
2. Smart heuristic strategy specifically tuned for `space_impostor` (task routing,
   sabotage response, ambush kills, sheriff justice, vent escapes, jester baiting,
   evidence-grounded Chinese meeting debates, suspicion map mental_model, and
   expressive Chinese inner_thought for the God spectator danmaku).
"""

from __future__ import annotations

import asyncio
import hashlib
import random
import time
from collections import deque
from typing import Any

from server.adapters.trust_betrayal_bot import TrustBetrayalBotBrain
from server.adapters.werewolf_bot import WerewolfBotBrain
from server.core.adapter_api import AdapterCallbacks
from server.core.errors import ArenaError, ErrorCode
from server.core.models import (
    ActionSpec,
    ActionSubmission,
    AdapterType,
    SeatPresenceSnapshot,
    SeatPresenceState,
    SeatUsageDelta,
    TurnPacket,
)


def _now_ms() -> int:
    return int(time.time() * 1000)


# S.S. Polymath corridor graph (mirrors 03-impostor-and-ui.md section 1.1)
_IMPOSTOR_CORRIDORS: dict[str, tuple[str, ...]] = {
    "cafeteria": ("medbay", "security", "storage", "navigation"),
    "medbay": ("cafeteria", "reactor"),
    "reactor": ("medbay", "security", "electrical"),
    "security": ("cafeteria", "reactor", "storage"),
    "electrical": ("reactor", "storage"),
    "storage": ("cafeteria", "security", "electrical", "navigation"),
    "navigation": ("cafeteria", "storage"),
}

_ROOM_CN: dict[str, str] = {
    "cafeteria": "餐厅中枢",
    "medbay": "医疗室",
    "reactor": "反应堆",
    "security": "监控室",
    "electrical": "电力室",
    "storage": "货舱",
    "navigation": "导航室",
}


def _shortest_next_step(start: str, target: str, allowed_neighbors: list[str] | None = None) -> str | None:
    if start == target:
        return start
    if start not in _IMPOSTOR_CORRIDORS or target not in _IMPOSTOR_CORRIDORS:
        return allowed_neighbors[0] if allowed_neighbors else None
    queue: deque[tuple[str, list[str]]] = deque([(start, [start])])
    visited = {start}
    while queue:
        cur, path = queue.popleft()
        for nxt in _IMPOSTOR_CORRIDORS.get(cur, ()):
            if nxt == target:
                step = path[1] if len(path) > 1 else nxt
                if allowed_neighbors is None or step in allowed_neighbors:
                    return step
            if nxt not in visited:
                visited.add(nxt)
                queue.append((nxt, path + [nxt]))
    return allowed_neighbors[0] if allowed_neighbors else None


def _extract_schema_enums(schema: dict[str, Any], prop_name: str) -> list[Any]:
    """Recursively collect allowed enum/const values for a property inside JSON Schema."""
    found: list[Any] = []

    def _walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        props = node.get("properties")
        if isinstance(props, dict) and prop_name in props:
            sub = props[prop_name]
            if isinstance(sub, dict):
                if "enum" in sub and isinstance(sub["enum"], list):
                    for v in sub["enum"]:
                        if v not in found:
                            found.append(v)
                if "const" in sub and sub["const"] not in found:
                    found.append(sub["const"])
                for key in ("anyOf", "oneOf"):
                    if isinstance(sub.get(key), list):
                        for opt in sub[key]:
                            if isinstance(opt, dict):
                                if "enum" in opt and isinstance(opt["enum"], list):
                                    for v in opt["enum"]:
                                        if v not in found:
                                            found.append(v)
                                if "const" in opt and opt["const"] not in found:
                                    found.append(opt["const"])
        for branch_key in ("anyOf", "oneOf", "allOf"):
            branches = node.get(branch_key)
            if isinstance(branches, list):
                for b in branches:
                    _walk(b)

    _walk(schema)
    return found


def _sample_from_schema(schema: dict[str, Any], rng: random.Random) -> Any:
    """Construct a best-effort JSON value matching a JSON Schema node."""
    if not isinstance(schema, dict):
        return None
    if "const" in schema:
        return schema["const"]
    if "default" in schema:
        return schema["default"]
    if "enum" in schema and isinstance(schema["enum"], list) and schema["enum"]:
        non_null = [v for v in schema["enum"] if v is not None]
        return rng.choice(non_null) if non_null else schema["enum"][0]
    for key in ("anyOf", "oneOf"):
        opts = schema.get(key)
        if isinstance(opts, list) and opts:
            non_null_opts = [o for o in opts if isinstance(o, dict) and o.get("type") != "null"]
            chosen = non_null_opts[0] if non_null_opts else opts[0]
            return _sample_from_schema(chosen, rng)

    s_type = schema.get("type")
    if isinstance(s_type, list):
        non_null_t = [t for t in s_type if t != "null"]
        s_type = non_null_t[0] if non_null_t else "null"

    if s_type == "object" or "properties" in schema:
        props = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        out: dict[str, Any] = {}
        for k, sub in props.items():
            if k in required:
                out[k] = _sample_from_schema(sub, rng)
        return out
    if s_type == "array":
        items = schema.get("items")
        min_items = int(schema.get("minItems") or 0)
        return [_sample_from_schema(items, rng) for _ in range(min_items)] if isinstance(items, dict) else []
    if s_type == "integer":
        lo = int(schema.get("minimum", 0))
        hi = int(schema.get("maximum", lo + 5))
        return rng.randint(lo, max(lo, hi))
    if s_type == "number":
        lo = float(schema.get("minimum", 0.0))
        hi = float(schema.get("maximum", lo + 1.0))
        return round(rng.uniform(lo, max(lo, hi)), 2)
    if s_type == "boolean":
        return False
    if s_type == "string":
        return "我先观察局势，保持谨慎行动。"
    return None


class RuleBotSeatAdapter:
    """Deterministic zero-cost local RuleBot adapter (Push Mode)."""

    adapter_type: AdapterType = AdapterType.RULE_BOT

    def __init__(self, *, callbacks: AdapterCallbacks | None = None) -> None:
        self._callbacks = callbacks
        self.match_id: str = ""
        self.seat_id: str = ""
        self.seat_token: str = ""
        self.config: dict[str, Any] = {}

        self._rng = random.Random(0)
        self._think_delay_ms: int = 0
        self._state: SeatPresenceState = SeatPresenceState.READY
        self._thinking_since_ms: int | None = None
        self._last_heartbeat_ms: int | None = None
        self._error_message: str | None = None

        self._active_task: asyncio.Task[None] | None = None
        self._active_turn_token: str | None = None
        self._in_submit_action: bool = False
        self._last_open_packet: TurnPacket | None = None
        self._paused_packet: TurnPacket | None = None
        self._exited: bool = False

        # Per-seat memory for space_impostor, werewolf & trust_betrayal heuristics
        self._suspicion: dict[str, int] = {}
        self._cleared_seats: set[str] = set()
        self._recent_clues: list[str] = []
        self._visited_rooms: list[str] = []
        self._werewolf_brain: WerewolfBotBrain = WerewolfBotBrain()
        self._trust_betrayal_brain: TrustBetrayalBotBrain = TrustBetrayalBotBrain()

    async def bind(
        self,
        match_id: str,
        seat_id: str,
        seat_token: str,
        config: dict[str, Any],
    ) -> None:
        self.match_id = match_id
        self.seat_id = seat_id
        self.seat_token = seat_token
        self.config = dict(config or {})

        seed_base = f"{match_id}:{seat_id}:{self.config.get('seed', 0)}"
        seed_int = int(hashlib.sha256(seed_base.encode("utf-8")).hexdigest()[:8], 16)
        self._rng = random.Random(seed_int)
        self._think_delay_ms = max(0, int(self.config.get("think_delay_ms", self.config.get("delay_ms", 0))))

        self._state = SeatPresenceState.READY
        self._thinking_since_ms = None
        self._last_heartbeat_ms = _now_ms()
        self._error_message = None
        self._exited = False
        self._suspicion.clear()
        self._cleared_seats.clear()
        self._recent_clues.clear()
        self._visited_rooms.clear()
        self._werewolf_brain.bind(match_id, seat_id, self._rng)
        self._trust_betrayal_brain.bind(
            match_id,
            seat_id,
            self._rng,
            archetype=self.config.get("archetype") if isinstance(self.config.get("archetype"), str) else None,
        )

    async def unbind(self) -> None:
        await self._cancel_active_task()
        self._last_open_packet = None
        self._paused_packet = None

    async def _cancel_active_task(self) -> None:
        task = self._active_task
        self._active_task = None
        self._active_turn_token = None
        current = asyncio.current_task()
        # Never cancel/await ourselves or a task currently inside MatchActor callbacks (submit_action / on_adapter_error)!
        if task is not None and task is not current and not self._in_submit_action and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        self._thinking_since_ms = None

    async def _emit_presence(self) -> None:
        if self._callbacks is not None:
            await self._callbacks.on_presence_changed(self.get_presence())

    def get_presence(self) -> SeatPresenceSnapshot:
        return SeatPresenceSnapshot(
            seat_id=self.seat_id,
            adapter_type=self.adapter_type,
            state=self._state,
            thinking_since_ms=self._thinking_since_ms,
            last_heartbeat_ms=self._last_heartbeat_ms,
            stream_stage="idle",
            stream_chars=0,
            estimated_tps=None,
            error_message=self._error_message,
        )

    async def on_turn_open(self, packet: TurnPacket) -> None:
        if self._exited or self._state == SeatPresenceState.ELIMINATED:
            return
        if not packet.is_your_turn or not packet.turn_token:
            return
        if (
            self._active_turn_token == packet.turn_token
            and self._active_task is not None
            and not self._active_task.done()
        ):
            return

        await self._cancel_active_task()
        self._last_open_packet = packet
        self._paused_packet = None
        self._active_turn_token = packet.turn_token
        self._error_message = None
        self._state = SeatPresenceState.THINKING
        self._thinking_since_ms = _now_ms()
        self._last_heartbeat_ms = self._thinking_since_ms
        await self._emit_presence()

        self._active_task = asyncio.create_task(
            self._execute_turn(packet),
            name=f"rulebot-{self.match_id}-{self.seat_id}-{packet.turn_seq}",
        )

    async def on_turn_cancelled(self, turn_token: str, reason: str) -> None:
        if self._active_turn_token == turn_token or not turn_token:
            await self._cancel_active_task()
        if self._last_open_packet is not None and self._last_open_packet.turn_token == turn_token:
            self._last_open_packet = None
        if self._paused_packet is not None and self._paused_packet.turn_token == turn_token:
            self._paused_packet = None
        if self._state in (SeatPresenceState.THINKING, SeatPresenceState.WAITING_ACTION):
            self._state = SeatPresenceState.READY
        await self._emit_presence()

    async def on_match_paused(self, reason: str = "") -> None:
        if self._exited or self._state == SeatPresenceState.ELIMINATED:
            return
        if self._last_open_packet is not None:
            self._paused_packet = self._last_open_packet
        await self._cancel_active_task()
        self._state = SeatPresenceState.PAUSED
        await self._emit_presence()

    async def on_match_resumed(self) -> None:
        if self._exited or self._state == SeatPresenceState.ELIMINATED:
            return
        # Clear stale paused packet; MatchActor.resume() dispatches fresh TurnPackets via dispatch_turn_open().
        self._paused_packet = None
        if self._state == SeatPresenceState.PAUSED:
            self._state = SeatPresenceState.READY
            await self._emit_presence()

    async def on_seat_exited(self, summary: dict[str, Any]) -> None:
        self._exited = True
        self._last_open_packet = None
        self._paused_packet = None
        await self._cancel_active_task()
        self._state = SeatPresenceState.ELIMINATED
        await self._emit_presence()

    async def on_match_ended(self, summary: dict[str, Any]) -> None:
        self._last_open_packet = None
        self._paused_packet = None
        await self._cancel_active_task()
        if self._state != SeatPresenceState.ELIMINATED:
            self._state = SeatPresenceState.READY
        await self._emit_presence()

    async def nudge(self, current_packet: TurnPacket | None = None) -> dict[str, Any]:
        pkt = current_packet or self._paused_packet or self._last_open_packet
        if pkt is None:
            return {"action": "bot_nudge_noop", "seat_id": self.seat_id}
        await self._cancel_active_task()
        await self.on_turn_open(pkt)
        return {"action": "bot_triggered", "seat_id": self.seat_id, "turn_token": pkt.turn_token}

    # ------------------------------------------------------------------
    # Turn Execution with Guaranteed Safe Fallback
    # ------------------------------------------------------------------

    async def _execute_turn(self, packet: TurnPacket) -> None:
        start_ms = _now_ms()
        my_token = packet.turn_token
        try:
            if self._think_delay_ms > 0:
                await asyncio.sleep(self._think_delay_ms / 1000.0)
            else:
                await asyncio.sleep(0)

            candidates = self._build_candidate_submissions(packet)
            assert self._callbacks is not None

            for idx, sub in enumerate(candidates):
                client_meta = {
                    "adapter_type": self.adapter_type.value,
                    "think_ms": max(1, _now_ms() - start_ms),
                    "is_fallback": idx > 0,
                }
                try:
                    self._in_submit_action = True
                    try:
                        res = await self._callbacks.submit_action(self.seat_id, sub, client_meta)
                    finally:
                        self._in_submit_action = False
                except ArenaError as err:
                    if err.error_code in (
                        ErrorCode.ERR_STALE_TURN_TOKEN,
                        ErrorCode.ERR_ALREADY_SUBMITTED,
                        ErrorCode.ERR_NOT_YOUR_TURN,
                        ErrorCode.ERR_MATCH_NOT_RUNNING,
                        ErrorCode.ERR_MATCH_PAUSED,
                    ):
                        if self._active_turn_token == my_token:
                            self._active_turn_token = None
                            if self._active_task is asyncio.current_task():
                                self._active_task = None
                            self._thinking_since_ms = None
                            self._state = (
                                SeatPresenceState.PAUSED
                                if err.error_code == ErrorCode.ERR_MATCH_PAUSED
                                else SeatPresenceState.READY
                            )
                            await self._emit_presence()
                        return
                    if err.error_code in (
                        ErrorCode.ERR_INVALID_ACTION_SCHEMA,
                        ErrorCode.ERR_ILLEGAL_GAME_MOVE,
                    ):
                        continue
                    raise

                if isinstance(res, dict) and res.get("accepted") is False:
                    continue

                # Accepted! Record usage, and only transition state if my_token was NOT superseded re-entrantly
                await self._callbacks.on_usage_recorded(
                    SeatUsageDelta(seat_id=self.seat_id, think_ms=max(1, _now_ms() - start_ms))
                )
                if self._active_turn_token == my_token:
                    self._last_open_packet = None
                    self._active_turn_token = None
                    if self._active_task is asyncio.current_task():
                        self._active_task = None
                    self._thinking_since_ms = None
                    self._last_heartbeat_ms = _now_ms()
                    if self._state != SeatPresenceState.ELIMINATED:
                        self._state = SeatPresenceState.SUBMITTED
                    await self._emit_presence()
                return

            # Should never reach here because plugin.default_action is in candidates
            if self._active_turn_token == my_token:
                self._active_turn_token = None
                if self._active_task is asyncio.current_task():
                    self._active_task = None
                self._thinking_since_ms = None
                self._error_message = "RuleBot failed to submit any legal action."
                self._state = SeatPresenceState.PAUSED
                await self._emit_presence()
                self._in_submit_action = True
                try:
                    await self._callbacks.on_adapter_error(
                        self.seat_id, ErrorCode.ERR_ILLEGAL_GAME_MOVE.value, self._error_message
                    )
                finally:
                    self._in_submit_action = False
        except asyncio.CancelledError:
            if self._active_turn_token == my_token:
                self._thinking_since_ms = None
            raise
        except Exception as exc:
            if self._active_turn_token == my_token:
                self._active_turn_token = None
                if self._active_task is asyncio.current_task():
                    self._active_task = None
                self._thinking_since_ms = None
                self._error_message = str(exc)
                if self._state != SeatPresenceState.ELIMINATED:
                    self._state = SeatPresenceState.PAUSED
                await self._emit_presence()
                if self._callbacks is not None:
                    self._in_submit_action = True
                    try:
                        await self._callbacks.on_adapter_error(
                            self.seat_id, ErrorCode.ERR_ILLEGAL_GAME_MOVE.value, str(exc)
                        )
                    finally:
                        self._in_submit_action = False

    def _build_candidate_submissions(self, packet: TurnPacket) -> list[ActionSubmission]:
        assert packet.turn_token is not None
        candidates: list[ActionSubmission] = []

        # 1. Game-specific smart strategy
        if packet.view.game_id == "space_impostor":
            primary = self._decide_space_impostor(packet)
            if primary is not None:
                candidates.append(primary)
        elif packet.view.game_id == "werewolf":
            primary = self._werewolf_brain.decide(packet)
            if primary is not None:
                candidates.append(primary)
        elif packet.view.game_id == "trust_betrayal":
            primary = self._trust_betrayal_brain.decide(packet)
            if primary is not None:
                candidates.append(primary)

        # 2. Universal schema/example sampler
        generic = self._decide_generic(packet)
        if generic is not None:
            candidates.append(generic)

        # 3. Plugin authoritative default_action fallback
        if self._callbacks is not None:
            default_in = self._callbacks.get_default_action(self.seat_id)
            if default_in is not None:
                candidates.append(
                    ActionSubmission(
                        turn_token=packet.turn_token,
                        ack_seq=packet.cursor_seq,
                        action_type=default_in.action_type,
                        payload=default_in.payload,
                        inner_thought="按安全保守方案执行本回合默认动作，继续观察场上变化。",
                        mental_model=self._build_mental_model_dict() if self._suspicion else None,
                    )
                )

        return candidates

    def _decide_generic(self, packet: TurnPacket) -> ActionSubmission | None:
        if not packet.legal_actions or not packet.turn_token:
            return None
        spec = self._rng.choice(packet.legal_actions)
        if spec.examples:
            payload = dict(spec.examples[0])
        else:
            sampled = _sample_from_schema(spec.params_schema, self._rng)
            payload = sampled if isinstance(sampled, dict) else {}
        return ActionSubmission(
            turn_token=packet.turn_token,
            ack_seq=packet.cursor_seq,
            action_type=spec.action_type,
            payload=payload,
            inner_thought=f"当前阶段选择合法动作「{spec.label or spec.action_type}」，稳妥推进局势。",
            mental_model=self._build_mental_model_dict() if self._suspicion else None,
        )

    # ------------------------------------------------------------------
    # Space Impostor Heuristic Engine
    # ------------------------------------------------------------------

    def _build_mental_model_dict(self) -> dict[str, Any]:
        return {
            "suspicion_map": {k: int(max(0, min(100, v))) for k, v in self._suspicion.items()},
            "confidence": 70,
        }

    def _update_impostor_memory(self, packet: TurnPacket) -> None:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        self_info = priv.get("self") or {}
        perc = priv.get("local_perception") or {}

        alive_ids = [
            s["seat_id"]
            for s in (pub.get("alive_seats") or [])
            if isinstance(s, dict) and s.get("seat_id") and s.get("seat_id") != self.seat_id
        ]
        fellow = set(self_info.get("fellow_impostors") or [])
        my_faction = self_info.get("faction", "crew")

        for sid in alive_ids:
            if sid not in self._suspicion:
                if my_faction == "impostor" and sid in fellow:
                    self._suspicion[sid] = 5
                else:
                    self._suspicion[sid] = 40 + self._rng.randint(-8, 8)
        # Drop dead seats from active suspicion target weights gently
        dead_ids = {
            s["seat_id"]
            for s in (pub.get("dead_seats") or [])
            if isinstance(s, dict) and s.get("seat_id")
        }
        for d in dead_ids:
            self._suspicion.pop(d, None)

        room = self_info.get("room")
        if isinstance(room, str) and (not self._visited_rooms or self._visited_rooms[-1] != room):
            self._visited_rooms.append(room)

        # Ingest clues from local_perception
        for clue in perc.get("last_round_clues") or []:
            if isinstance(clue, str):
                self._recent_clues.append(clue)
                continue
            if not isinstance(clue, dict):
                continue
            c_type = str(clue.get("type") or clue.get("kind") or "")
            actor = clue.get("actor_seat_id") or clue.get("seat_id") or clue.get("suspect_seat_id")
            summary = str(clue.get("text") or clue.get("summary") or c_type)
            if summary:
                self._recent_clues.append(summary)
            if isinstance(actor, str) and actor != self.seat_id and actor in self._suspicion:
                if c_type == "witnessed_kill":
                    self._suspicion[actor] = 98
                elif c_type in ("saw_vent_enter", "saw_vent_exit"):
                    self._suspicion[actor] = max(self._suspicion[actor], 85)
                elif c_type == "witnessed_medbay_scan":
                    self._suspicion[actor] = 5
                    self._cleared_seats.add(actor)
                elif c_type == "witnessed_sheriff_misfire":
                    self._suspicion[actor] = 15
                    self._cleared_seats.add(actor)

        # Keep recent clues bounded
        if len(self._recent_clues) > 8:
            self._recent_clues = self._recent_clues[-8:]

        # Slight suspicion bump for anyone challenging us in meeting
        m_priv = priv.get("meeting_private") or {}
        for ch in m_priv.get("challenges_against_you") or []:
            if isinstance(ch, dict):
                challenger = ch.get("from_seat_id")
                if isinstance(challenger, str) and challenger in self._suspicion and challenger not in self._cleared_seats:
                    self._suspicion[challenger] = min(95, self._suspicion[challenger] + 12)

    def _find_spec(self, packet: TurnPacket, action_type: str) -> ActionSpec | None:
        for spec in packet.legal_actions:
            if spec.action_type == action_type:
                return spec
        return packet.legal_actions[0] if packet.legal_actions else None

    def _decide_space_impostor(self, packet: TurnPacket) -> ActionSubmission | None:
        self._update_impostor_memory(packet)
        if not packet.legal_actions or not packet.turn_token:
            return None

        action_types = {s.action_type for s in packet.legal_actions}
        if "action_turn" in action_types:
            return self._impostor_action_turn(packet, self._find_spec(packet, "action_turn"))
        if "meeting_speech" in action_types:
            return self._impostor_meeting_speech(packet, self._find_spec(packet, "meeting_speech"))
        if "meeting_vote" in action_types:
            return self._impostor_meeting_vote(packet, self._find_spec(packet, "meeting_vote"))
        if "last_words" in action_types:
            return self._impostor_last_words(packet, self._find_spec(packet, "last_words"))
        return None

    def _impostor_action_turn(self, packet: TurnPacket, spec: ActionSpec | None) -> ActionSubmission | None:
        if spec is None or not packet.turn_token:
            return None
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        self_info = priv.get("self") or {}
        perc = priv.get("local_perception") or {}

        role = str(self_info.get("role") or "crewmate")
        faction = str(self_info.get("faction") or "crew")
        cur_room = str(self_info.get("room") or "cafeteria")
        fellow = set(self_info.get("fellow_impostors") or [])
        occupants = [s for s in (perc.get("room_occupants") or []) if s != self.seat_id]
        bodies_here = perc.get("bodies_here") or []
        sabotage = pub.get("active_sabotage")

        schema = spec.params_schema or {}
        allowed_modes = _extract_schema_enums(schema, "move_mode") or ["stay", "walk"]
        allowed_rooms = _extract_schema_enums(schema, "move_to") or [cur_room, *_IMPOSTOR_CORRIDORS.get(cur_room, ())]
        allowed_room_actions = _extract_schema_enums(schema, "room_action") or ["idle"]
        allowed_targets = [t for t in _extract_schema_enums(schema, "target_seat_id") if isinstance(t, str)]
        allowed_sabotages = [s for s in _extract_schema_enums(schema, "sabotage_type") if isinstance(s, str)]

        walk_neighbors = [r for r in _IMPOSTOR_CORRIDORS.get(cur_room, ()) if r in allowed_rooms]
        vent_rooms = [r for r in allowed_rooms if r != cur_room and r not in _IMPOSTOR_CORRIDORS.get(cur_room, ())]

        move_mode = "stay"
        move_to = cur_room
        room_action = "idle"
        target_seat_id: str | None = None
        sabotage_type: str | None = None
        whisper: str | None = None
        impostor_chat: str | None = None
        thought = ""

        # --- IMPOSTOR STRATEGY ---
        if faction == "impostor":
            target_candidates = allowed_targets if allowed_targets else occupants
            killable = [t for t in target_candidates if t in occupants and t != self.seat_id and t not in fellow]
            # 1. Ambush kill when alone with 1 victim (or high opportunity)
            if "kill" in allowed_room_actions and killable and len(occupants) <= 2:
                chosen_victim = killable[0]
                move_mode = "stay"
                move_to = cur_room
                room_action = "kill"
                target_seat_id = chosen_victim
                thought = (
                    f"现在在{_ROOM_CN.get(cur_room, cur_room)}正好和 {chosen_victim} 同房且旁观者很少，"
                    "直接原地伏击解决掉，下回合再撤离制造不在场证明！"
                )
                if fellow:
                    impostor_chat = f"我在{_ROOM_CN.get(cur_room, cur_room)}准备对{chosen_victim}动手，你帮忙带节奏。"
            # 2. Escape scene via vent if a body is right here
            elif bodies_here and "vent" in allowed_modes and vent_rooms:
                move_mode = "vent"
                move_to = self._rng.choice(vent_rooms)
                room_action = "fake_task" if "fake_task" in allowed_room_actions else "idle"
                thought = (
                    f"{_ROOM_CN.get(cur_room, cur_room)}有尸体不能久留，立刻钻管道转移到"
                    f"{_ROOM_CN.get(move_to, move_to)}伪装做任务！"
                )
            # 3. Trigger sabotage if available and no active sabotage
            elif not sabotage and "sabotage" in allowed_room_actions and allowed_sabotages and self._rng.random() < 0.45:
                sabotage_type = self._rng.choice(allowed_sabotages)
                if walk_neighbors and "walk" in allowed_modes:
                    move_mode = "walk"
                    move_to = self._rng.choice(walk_neighbors)
                room_action = "sabotage"
                thought = (
                    f"趁现在场上平稳，移动到{_ROOM_CN.get(move_to, move_to)}并拉响"
                    f"「{sabotage_type}」破坏，强行拆散好人抱团！"
                )
            # 4. Walk toward rooms or fake task
            else:
                fake_tasks = self_info.get("personal_tasks") or []
                fake_rooms = [t.get("room") for t in fake_tasks if isinstance(t, dict) and t.get("room")]
                if cur_room in fake_rooms and "fake_task" in allowed_room_actions and self._rng.random() < 0.5:
                    move_mode = "stay"
                    move_to = cur_room
                    room_action = "fake_task"
                    thought = f"在{_ROOM_CN.get(cur_room, cur_room)}假装做任务演戏，同时留意有没有落单目标。"
                elif walk_neighbors and "walk" in allowed_modes:
                    move_mode = "walk"
                    move_to = self._rng.choice(walk_neighbors)
                    room_action = "fake_task" if (move_to in fake_rooms and "fake_task" in allowed_room_actions) else "idle"
                    thought = f"从{_ROOM_CN.get(cur_room, cur_room)}走去{_ROOM_CN.get(move_to, move_to)}巡逻找机会，顺便演好人路线。"
                else:
                    thought = "原地观察动静，等待合适时机出手。"
                if occupants and self._rng.random() < 0.45:
                    whisper = f"我刚路过{_ROOM_CN.get(cur_room, cur_room)}，准备去{_ROOM_CN.get(move_to, move_to)}忙任务。"

        # --- JESTER STRATEGY ---
        elif faction == "neutral":
            if walk_neighbors and "walk" in allowed_modes:
                move_mode = "walk"
                move_to = self._rng.choice(walk_neighbors)
                room_action = "fake_task" if "fake_task" in allowed_room_actions and self._rng.random() < 0.4 else "idle"
                thought = f"我是呆呆鸟！刻意在{_ROOM_CN.get(move_to, move_to)}附近晃悠制造可疑路线，吸引大家投我！"
            else:
                thought = "呆在原地装作鬼鬼祟祟，等开会时把票引到自己身上。"
            if occupants and self._rng.random() < 0.5:
                whisper = "别问我在干嘛，我只是路过这里随便看看。"

        # --- CREW / SHERIFF / ENGINEER STRATEGY ---
        else:
            # 1. Report body right here!
            if bodies_here and "report_body" in allowed_room_actions:
                move_mode = "stay"
                move_to = cur_room
                room_action = "report_body"
                thought = f"糟了！在{_ROOM_CN.get(cur_room, cur_room)}发现尸体，立刻原地报警开会锁定凶手！"

            # 2. Sheriff justice shot on high-suspicion suspect in the same room
            elif role == "sheriff" and "sheriff_shoot" in allowed_room_actions and allowed_targets:
                high_suspects = [t for t in allowed_targets if self._suspicion.get(t, 0) >= 80]
                if high_suspects:
                    target_seat_id = max(high_suspects, key=lambda x: self._suspicion.get(x, 0))
                    move_mode = "stay"
                    move_to = cur_room
                    room_action = "sheriff_shoot"
                    thought = f"{target_seat_id} 嫌疑爆表，我身为警长不能手软，直接在{_ROOM_CN.get(cur_room, cur_room)}执法射击！"

            # 3. Fix active sabotage!
            if room_action == "idle" and isinstance(sabotage, dict):
                sab_type = sabotage.get("type")
                if "fix_sabotage" in allowed_room_actions:
                    move_mode = "stay"
                    move_to = cur_room
                    room_action = "fix_sabotage"
                    thought = f"就在破坏修复点{_ROOM_CN.get(cur_room, cur_room)}，优先修复「{sab_type}」危机！"
                else:
                    fix_target = "electrical" if sab_type == "lights_out" else "reactor"
                    step = _shortest_next_step(cur_room, fix_target, walk_neighbors)
                    if step and "walk" in allowed_modes:
                        move_mode = "walk"
                        move_to = step
                        room_action = "fix_sabotage" if (step == fix_target and "fix_sabotage" in allowed_room_actions) else "idle"
                        thought = f"飞船发生「{sab_type}」破坏，火速向{_ROOM_CN.get(fix_target, fix_target)}赶去抢修！"

            # 4. Do task right here if legal
            if room_action == "idle":
                pending_personal = [
                    t
                    for t in (self_info.get("personal_tasks") or [])
                    if isinstance(t, dict) and not t.get("completed") and not t.get("done")
                ]
                shared_here = self_info.get("shared_tasks_here") or []
                has_task_here = any(t.get("room") == cur_room for t in pending_personal) or bool(shared_here)

                if has_task_here and "do_task" in allowed_room_actions:
                    move_mode = "stay"
                    move_to = cur_room
                    room_action = "do_task"
                    thought = f"在{_ROOM_CN.get(cur_room, cur_room)}安心推进任务，同时记好身边人的动向。"
                elif pending_personal and walk_neighbors and "walk" in allowed_modes:
                    target_room = str(pending_personal[0].get("room") or walk_neighbors[0])
                    step = _shortest_next_step(cur_room, target_room, walk_neighbors)
                    if step:
                        move_mode = "walk"
                        move_to = step
                        # Note: if stepping directly into the task room, only set do_task if schema allows it
                        room_action = "idle"
                        thought = f"前往{_ROOM_CN.get(target_room, target_room)}做个人任务，先经由{_ROOM_CN.get(step, step)}移动。"
                elif cur_room == "security" and "watch_cams" in allowed_room_actions:
                    move_mode = "stay"
                    move_to = cur_room
                    room_action = "watch_cams"
                    thought = "任务基本忙完，在监控室看一轮三路摄像头抓内鬼走位破绽！"
                elif walk_neighbors and "walk" in allowed_modes:
                    move_mode = "walk"
                    move_to = self._rng.choice(walk_neighbors)
                    room_action = "idle"
                    thought = f"去{_ROOM_CN.get(move_to, move_to)}巡查一下，顺便看看有没有应急共享任务或异常尸体。"
                else:
                    thought = "原地待命观察周围情况。"

                if occupants and self._rng.random() < 0.35:
                    whisper = f"我在{_ROOM_CN.get(cur_room, cur_room)}碰见你们了，下步去{_ROOM_CN.get(move_to, move_to)}互相保个动线。"

        # Ensure move_mode & room_action conform to schema enums
        if move_mode not in allowed_modes:
            move_mode = "stay" if "stay" in allowed_modes else allowed_modes[0]
            move_to = cur_room if move_mode == "stay" else (allowed_rooms[0] if allowed_rooms else cur_room)
        if move_to not in allowed_rooms and allowed_rooms:
            move_to = cur_room if cur_room in allowed_rooms else allowed_rooms[0]
        if room_action not in allowed_room_actions:
            room_action = "idle" if "idle" in allowed_room_actions else allowed_room_actions[0]

        payload: dict[str, Any] = {
            "move_mode": move_mode,
            "move_to": move_to,
            "room_action": room_action,
        }
        if whisper:
            payload["whisper"] = whisper[:78]
        if impostor_chat and faction == "impostor":
            payload["impostor_chat"] = impostor_chat[:78]
        if target_seat_id and room_action in ("kill", "sheriff_shoot"):
            payload["target_seat_id"] = target_seat_id
        if sabotage_type and room_action == "sabotage":
            payload["sabotage_type"] = sabotage_type

        return ActionSubmission(
            turn_token=packet.turn_token,
            ack_seq=packet.cursor_seq,
            action_type="action_turn",
            payload=payload,
            inner_thought=thought,
            mental_model=self._build_mental_model_dict(),
        )

    def _impostor_meeting_speech(self, packet: TurnPacket, spec: ActionSpec | None) -> ActionSubmission | None:
        if spec is None or not packet.turn_token:
            return None
        priv = packet.view.private_state or {}
        self_info = priv.get("self") or {}
        faction = str(self_info.get("faction") or "crew")
        role = str(self_info.get("role") or "crewmate")
        fellow = set(self_info.get("fellow_impostors") or [])

        allowed_challenges = [
            c
            for c in _extract_schema_enums(spec.params_schema or {}, "challenge_target")
            if isinstance(c, str) and c != self.seat_id
        ]
        # Pick highest-suspicion alive candidate
        suspect_pool = [s for s in self._suspicion if s != self.seat_id and (faction != "impostor" or s not in fellow)]
        top_suspect = max(suspect_pool, key=lambda s: self._suspicion.get(s, 0)) if suspect_pool else None
        top_score = self._suspicion.get(top_suspect, 0) if top_suspect else 0

        route_str = "→".join(_ROOM_CN.get(r, r) for r in self._visited_rooms[-3:]) or "餐厅中枢"
        clue_snippet = f"另外我注意到：{self._recent_clues[-1]}。" if self._recent_clues else ""

        challenge_target: str | None = None
        if faction == "impostor":
            target = top_suspect or (allowed_challenges[0] if allowed_challenges else None)
            if target and target in allowed_challenges and self._rng.random() < 0.6:
                challenge_target = target
            speech = (
                f"我这几轮一直在{route_str}忙任务，路线非常干净。"
                + (f"倒是 {target} 的走位一直很可疑，建议你先交代清楚刚才去过哪！" if target else "目前线索还不够充分，大家先别盲投。")
            )
            thought = f"我得稳住表情装好人，把怀疑火候引到 {target or '别人'} 身上，绝不能暴露内鬼身份。"
        elif faction == "neutral":
            speech = (
                f"诶？我刚刚在{route_str}……不对，好像记混了，你们别盯着我问啊，我才不是内鬼呢！"
            )
            thought = "故意说漏嘴装心虚，希望好人们上钩把我票出去达成呆呆鸟独赢！"
        else:
            if top_suspect and top_score >= 75:
                if top_suspect in allowed_challenges:
                    challenge_target = top_suspect
                speech = (
                    f"我走的是{route_str}，{clue_snippet}"
                    f"我高度怀疑 {top_suspect}，行为特征非常像内鬼，请 {top_suspect} 正面回应！"
                )
                thought = f"{top_suspect} 嫌疑高达 {top_score}，必须在圆桌会上直接点名施压拉票。"
            else:
                role_hint = "我在稳步推进飞船任务，" if role != "sheriff" else "我一直在留意高危区域动向，"
                speech = f"{role_hint}行动轨迹是{route_str}。{clue_snippet}大家把各自碰面时间线对一下再决定出谁。"
                thought = "现在还没抓到铁证，先报清自己的动线，听完其他人的证词矛盾再决定投票。"

        payload: dict[str, Any] = {"public_speech": speech[:300]}
        if challenge_target:
            payload["challenge_target"] = challenge_target

        return ActionSubmission(
            turn_token=packet.turn_token,
            ack_seq=packet.cursor_seq,
            action_type="meeting_speech",
            payload=payload,
            inner_thought=thought,
            mental_model=self._build_mental_model_dict(),
        )

    def _impostor_meeting_vote(self, packet: TurnPacket, spec: ActionSpec | None) -> ActionSubmission | None:
        if spec is None or not packet.turn_token:
            return None
        priv = packet.view.private_state or {}
        pub = packet.view.public_board or {}
        self_info = priv.get("self") or {}
        faction = str(self_info.get("faction") or "crew")
        fellow = set(self_info.get("fellow_impostors") or [])

        allowed_votes = [v for v in _extract_schema_enums(spec.params_schema or {}, "vote_target") if isinstance(v, str)]
        if not allowed_votes:
            alive_ids = [s["seat_id"] for s in (pub.get("alive_seats") or []) if isinstance(s, dict) and s.get("seat_id")]
            allowed_votes = [s for s in alive_ids if s != self.seat_id] + ["skip"]

        candidate_seats = [v for v in allowed_votes if v != "skip" and v != self.seat_id]
        alive_count = len(pub.get("alive_seats") or [])

        vote_target = "skip" if "skip" in allowed_votes else allowed_votes[0]
        if faction == "impostor":
            non_fellow = [s for s in candidate_seats if s not in fellow]
            if non_fellow:
                vote_target = max(non_fellow, key=lambda s: self._suspicion.get(s, 40))
            thought = f"把票投给 {vote_target}，借刀杀人削减好人票数。"
        elif faction == "neutral":
            vote_target = "skip" if "skip" in allowed_votes else (candidate_seats[0] if candidate_seats else allowed_votes[0])
            thought = "我选择观望投票，希望大家的票都集中到我头上！"
        else:
            if candidate_seats:
                top_s = max(candidate_seats, key=lambda s: self._suspicion.get(s, 0))
                top_score = self._suspicion.get(top_s, 0)
                if top_score >= 60 or alive_count <= 4:
                    vote_target = top_s
                    thought = f"综合线索与场上局势，{top_s} 嫌疑最高（{top_score}分），决定把票投给 TA！"
                else:
                    thought = "目前没有足够把握，先投弃票避免冤枉好人。"
            else:
                thought = "没有合适怀疑目标，选择弃票。"

        return ActionSubmission(
            turn_token=packet.turn_token,
            ack_seq=packet.cursor_seq,
            action_type="meeting_vote",
            payload={"vote_target": vote_target},
            inner_thought=thought,
            mental_model=self._build_mental_model_dict(),
        )

    def _impostor_last_words(self, packet: TurnPacket, spec: ActionSpec | None) -> ActionSubmission | None:
        if spec is None or not packet.turn_token:
            return None
        priv = packet.view.private_state or {}
        faction = str((priv.get("self") or {}).get("faction") or "crew")
        top_suspect = max(self._suspicion, key=lambda s: self._suspicion.get(s, 0)) if self._suspicion else None

        if faction == "impostor":
            speech = "行吧，这次被你们抓到破绽了，不过飞船上的危机可还没结束！"
            thought = "遗憾出局，看看场上后续怎么演变吧。"
        elif faction == "neutral":
            speech = "哈哈哈哈！感谢各位送我出气闸，呆呆鸟大胜利！"
            thought = "完美骗票成功！"
        else:
            speech = (
                f"我真是好人！大家下轮一定要盯紧 {top_suspect}，别再被带节奏了！"
                if top_suspect
                else "我是清白船员，剩下的队友一定抓紧做任务找出内鬼！"
            )
            thought = "被冤枉出局太可惜了，临走前最后帮好人指一下方向。"

        return ActionSubmission(
            turn_token=packet.turn_token,
            ack_seq=packet.cursor_seq,
            action_type="last_words",
            payload={"public_speech": speech[:140]},
            inner_thought=thought,
            mental_model=self._build_mental_model_dict(),
        )
