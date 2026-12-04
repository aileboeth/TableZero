"""Role-smart Chinese heuristic AI for 《狼人杀：暗夜圆桌》 (`werewolf`).

Reads `TurnPacket` (`view.public_board`, `view.private_state`, `legal_actions`) and
produces 100% schema-valid `ActionSubmission`s with expressive Chinese speeches,
tactical `inner_thought` OS, and structured `mental_model` (`suspicion_map`,
`role_guesses`).

Key behaviors:
- Werewolves: coordinate knife targets in `wolf_discuss` without stabbing teammates,
  prioritize gods/sheriff (adapting to `slaughter_side`), designate a fake-Seer
  jumper (`悍跳预言家`) during Sheriff elections with consistent fabricated checks,
  defend or smartly bus (`卖狼踩队友`) exposed teammates, and rarely `wolf_explode`
  unless genuinely cornered.
- Seer: always runs for Sheriff, announces real `seer_checks` (`金水` / `查杀`) clearly,
  calls votes on exposed wolves, and transfers the Sheriff badge to `金水`/trusted
  good seats (or tears it when none remain).
- Witch: saves Round 1 night victim (respecting `can_self_save` and `blood_moon`),
  remembers `银水`, and poisons exposed wolves / fake-Seer jumpers.
- Guard: rotates protection across Sheriff/Seer/self without violating `last_guarded`,
  and avoids Round 1 overlap (`奶穿`) when Witch is in `role_counts`.
- Hunter: fires decisively at the highest-suspicion target upon eligible death.
- Villager / Idiot: parse Seer counter-jumps, false `查杀` against self, vote
  alignments, and contradictions into `suspicion_map` and `role_guesses`.
"""

from __future__ import annotations

import hashlib
import random
import re
from typing import Any

from server.core.models import ActionSpec, ActionSubmission, TurnPacket

__all__ = ["WerewolfBotBrain", "decide_werewolf_action"]

_SEAT_TOKEN_RE = re.compile(r"\b(seat_\d+)\b")

_ROLE_LABELS_ZH: dict[str, str] = {
    "werewolf": "狼人",
    "villager": "平民",
    "seer": "预言家",
    "witch": "女巫",
    "hunter": "猎人",
    "guard": "守卫",
    "idiot": "白痴",
    "unknown": "未知",
}


# ============================================================================
# Schema Inspection Helpers (Guarantees Zero `invalid_retries`)
# ============================================================================


def _extract_schema_enums(schema: dict[str, Any], prop_name: str) -> list[Any]:
    """Extract allowed non-boolean enum/const values for `prop_name` in JSON Schema."""
    found: list[Any] = []

    def _collect_from_prop(sub: Any) -> None:
        if not isinstance(sub, dict):
            return
        if "enum" in sub and isinstance(sub["enum"], list):
            for v in sub["enum"]:
                if v not in found:
                    found.append(v)
        if "const" in sub and sub["const"] not in found:
            found.append(sub["const"])
        for k in ("anyOf", "oneOf", "allOf"):
            branches = sub.get(k)
            if isinstance(branches, list):
                for b in branches:
                    _collect_from_prop(b)

    def _walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        props = node.get("properties")
        if isinstance(props, dict) and prop_name in props:
            _collect_from_prop(props[prop_name])
        for k in ("anyOf", "oneOf", "allOf"):
            branches = node.get(k)
            if isinstance(branches, list):
                for b in branches:
                    _walk(b)

    _walk(schema)
    return found


def _get_prop_schema(schema: dict[str, Any], prop_name: str) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {}
    props = schema.get("properties")
    if isinstance(props, dict) and isinstance(props.get(prop_name), dict):
        return props[prop_name]
    for k in ("anyOf", "oneOf", "allOf"):
        branches = schema.get(k)
        if isinstance(branches, list):
            for b in branches:
                found = _get_prop_schema(b, prop_name)
                if found:
                    return found
    return {}


def _allows_null(schema: dict[str, Any], prop_name: str) -> bool:
    """Return True if `prop_name` accepts `None` (`null`) according to `schema`."""
    prop = _get_prop_schema(schema, prop_name)
    if not prop:
        required = set(schema.get("required") or []) if isinstance(schema, dict) else set()
        return prop_name not in required

    def _node_nullable(node: Any) -> bool:
        if not isinstance(node, dict):
            return False
        t = node.get("type")
        if t == "null" or (isinstance(t, list) and "null" in t):
            return True
        if "enum" in node and isinstance(node["enum"], list) and None in node["enum"]:
            return True
        if "const" in node and node["const"] is None:
            return True
        for k in ("anyOf", "oneOf"):
            branches = node.get(k)
            if isinstance(branches, list) and any(_node_nullable(b) for b in branches):
                return True
        return False

    return _node_nullable(prop)


def _clamp_text(text: str, schema: dict[str, Any], prop_name: str, default_max: int = 220) -> str:
    cleaned = text.strip()
    prop = _get_prop_schema(schema, prop_name)
    max_len = int(prop.get("maxLength", default_max)) if isinstance(prop.get("maxLength"), int) else default_max
    min_len = int(prop.get("minLength", 1)) if isinstance(prop.get("minLength"), int) else 1
    if not cleaned and min_len > 0:
        cleaned = "我先结合场上信息继续观察。"
    if len(cleaned) < min_len:
        cleaned = cleaned + "。" * (min_len - len(cleaned))
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[: max(1, max_len - 1)].rstrip("，、； ") + "。"
        if len(cleaned) > max_len:
            cleaned = cleaned[:max_len]
    return cleaned


def _pick_valid_seat_or_none(
    preferred_order: list[str],
    *,
    fallback_pool: list[str],
    schema: dict[str, Any],
    prop_name: str,
    want_none: bool = False,
) -> str | None:
    """Pick the first seat in `preferred_order` allowed by schema, respecting nullability."""
    enums = _extract_schema_enums(schema, prop_name)
    str_enums = [v for v in enums if isinstance(v, str)]
    null_ok = _allows_null(schema, prop_name)

    if want_none and null_ok:
        return None

    allowed_pool = str_enums if str_enums else list(fallback_pool)
    allowed_set = set(allowed_pool)

    for candidate in preferred_order:
        if candidate and candidate in allowed_set:
            return candidate

    if want_none and allowed_pool:
        return allowed_pool[0]
    if allowed_pool and not null_ok:
        return allowed_pool[0]
    if allowed_pool and preferred_order:
        return allowed_pool[0]
    return None if null_ok else (allowed_pool[0] if allowed_pool else None)


def _normalize_seat_list(raw: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, str) and item:
            out.append(item)
        elif isinstance(item, dict) and isinstance(item.get("seat_id"), str):
            out.append(item["seat_id"])
    return out


def _has_active_effect(pub: dict[str, Any], effect_id: str) -> bool:
    for eff in pub.get("active_effects") or []:
        if isinstance(eff, str) and eff == effect_id:
            return True
        if isinstance(eff, dict) and eff.get("effect_id") == effect_id:
            return True
    return False


# ============================================================================
# Stateful Per-Seat Werewolf Heuristic Brain
# ============================================================================


class WerewolfBotBrain:
    """Tracks claims, checks, potion history, and suspicion scores for one seat."""

    def __init__(self, *, seat_id: str = "", match_id: str = "", seed: int = 0) -> None:
        self.seat_id = seat_id
        self.match_id = match_id
        self._rng = random.Random(seed)
        self.suspicion: dict[str, int] = {}
        self.role_guesses: dict[str, str] = {}
        self.claimed_roles: dict[str, str] = {}
        # seer_claimant -> [(target_seat, "good" | "werewolf")]
        self.seer_claims: dict[str, list[tuple[str, str]]] = {}
        self.fake_jumping_seer: bool = False
        # [(round_no, target_seat, "good" | "werewolf")]
        self.fake_checks: list[tuple[int, str, str]] = []
        self.saved_targets: list[tuple[int, str]] = []
        self.poisoned_targets: list[tuple[int, str]] = []
        self.guarded_targets: list[tuple[int, str]] = []
        self._seen_speeches: int = 0
        self._seen_votes: int = 0

    def bind(self, match_id: str, seat_id: str, rng: random.Random) -> None:
        self.match_id = match_id
        self.seat_id = seat_id
        self._rng = rng
        self.suspicion.clear()
        self.role_guesses.clear()
        self.claimed_roles.clear()
        self.seer_claims.clear()
        self.fake_jumping_seer = False
        self.fake_checks.clear()
        self.saved_targets.clear()
        self.poisoned_targets.clear()
        self.guarded_targets.clear()
        self._seen_speeches = 0
        self._seen_votes = 0

    # ------------------------------------------------------------------
    # Observation & Social-Deduction Memory Update
    # ------------------------------------------------------------------

    def _sync_board_memory(self, packet: TurnPacket) -> None:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        if not self.seat_id:
            self.seat_id = packet.seat_id
        if not self.match_id:
            self.match_id = packet.match_id

        my_role = str(priv.get("role") or "villager")
        my_faction = str(priv.get("faction") or ("werewolf" if my_role == "werewolf" else "villager"))
        teammates = set(_normalize_seat_list(priv.get("teammates")))
        seat_order = _normalize_seat_list(pub.get("seat_order"))
        alive_seats = _normalize_seat_list(pub.get("alive_seats"))
        dead_seats = set(_normalize_seat_list(pub.get("dead_seats")))
        revealed_idiots = set(_normalize_seat_list(pub.get("revealed_idiots")))
        all_known_seats = seat_order or alive_seats

        # Initialize baseline suspicion & role guesses
        for sid in all_known_seats:
            if sid == self.seat_id:
                continue
            if sid not in self.suspicion:
                if my_faction == "werewolf" and sid in teammates:
                    self.suspicion[sid] = 5
                    self.role_guesses[sid] = "werewolf"
                else:
                    # Deterministic per-seat slight variance so bots don't tie identically
                    h = int(hashlib.md5(f"{self.match_id}:{self.seat_id}:{sid}".encode("utf-8")).hexdigest()[:4], 16)
                    self.suspicion[sid] = 44 + (h % 13)
                    self.role_guesses.setdefault(sid, "unknown")

        # Knownwolf teammates (only visible to wolves)
        if my_faction == "werewolf":
            for tm in teammates:
                if tm != self.seat_id:
                    self.suspicion[tm] = 5
                    self.role_guesses[tm] = "werewolf"

        # Revealed idiots are 100% confirmed good to everyone
        for idiot_sid in revealed_idiots:
            if idiot_sid != self.seat_id:
                self.suspicion[idiot_sid] = 5
                self.role_guesses[idiot_sid] = "idiot"

        # Real Seer private checks (ground truth for Seer)
        if my_role == "seer":
            for chk in priv.get("seer_checks") or []:
                if not isinstance(chk, dict):
                    continue
                tgt = chk.get("target")
                res = chk.get("result")
                if isinstance(tgt, str) and tgt != self.seat_id:
                    if res == "werewolf":
                        self.suspicion[tgt] = 100
                        self.role_guesses[tgt] = "werewolf"
                    elif res == "good":
                        self.suspicion[tgt] = 5
                        if self.role_guesses.get(tgt) in (None, "unknown", "werewolf"):
                            self.role_guesses[tgt] = "villager"

        # Witch silver-water memory (saved target is usually good, especially Round 1)
        for _rnd, saved_sid in self.saved_targets:
            if saved_sid != self.seat_id and self.suspicion.get(saved_sid, 50) < 85:
                self.suspicion[saved_sid] = min(self.suspicion.get(saved_sid, 45), 22)

        # Parse public speeches incrementally
        speeches = pub.get("day_speeches") or []
        if len(speeches) < self._seen_speeches:
            self._seen_speeches = 0
        for entry in speeches[self._seen_speeches :]:
            if not isinstance(entry, dict):
                continue
            spk = entry.get("seat_id")
            txt = str(entry.get("speech") or "")
            call_tgt = entry.get("call_vote_target")
            if not isinstance(spk, str) or not spk:
                continue
            self._analyze_speech_entry(
                speaker=spk,
                speech=txt,
                call_vote_target=call_tgt if isinstance(call_tgt, str) else None,
                my_role=my_role,
                my_faction=my_faction,
                revealed_idiots=revealed_idiots,
            )
        self._seen_speeches = len(speeches)

        # Reconcile single vs counter-jumped Seer claims for good players
        if my_faction == "villager":
            self._reconcile_seer_claims_for_good(my_role=my_role, dead_seats=dead_seats, revealed_idiots=revealed_idiots)

        # Parse vote history incrementally
        votes_log = pub.get("vote_history") or []
        if len(votes_log) < self._seen_votes:
            self._seen_votes = 0
        for v_entry in votes_log[self._seen_votes :]:
            if not isinstance(v_entry, dict) or v_entry.get("anonymous"):
                continue
            votes_map = v_entry.get("votes")
            if isinstance(votes_map, dict):
                self._analyze_vote_entry(votes_map, my_faction=my_faction, revealed_idiots=revealed_idiots)
        self._seen_votes = len(votes_log)

        # Clamp all suspicion scores to [0, 100]
        for sid in list(self.suspicion.keys()):
            self.suspicion[sid] = max(0, min(100, int(self.suspicion[sid])))

    def _analyze_speech_entry(
        self,
        *,
        speaker: str,
        speech: str,
        call_vote_target: str | None,
        my_role: str,
        my_faction: str,
        revealed_idiots: set[str],
    ) -> None:
        # Role claim extraction
        if ("我是真预言家" in speech or "我是预言家" in speech or "跳预言家" in speech) and "不是预言家" not in speech:
            self.claimed_roles[speaker] = "seer"
            # Extract checked targets mentioned alongside 金水 / 查杀
            for clause in re.split(r"[。！？；\n]", speech):
                seats_in_clause = [m for m in _SEAT_TOKEN_RE.findall(clause) if m != speaker]
                if not seats_in_clause:
                    continue
                if "查杀" in clause:
                    tgt = seats_in_clause[-1]
                    pair = (tgt, "werewolf")
                    bucket = self.seer_claims.setdefault(speaker, [])
                    if pair not in bucket:
                        bucket.append(pair)
                elif "金水" in clause:
                    tgt = seats_in_clause[-1]
                    pair = (tgt, "good")
                    bucket = self.seer_claims.setdefault(speaker, [])
                    if pair not in bucket:
                        bucket.append(pair)
        elif "我是女巫" in speech and "不是女巫" not in speech:
            self.claimed_roles[speaker] = "witch"
        elif "我是守卫" in speech and "不是守卫" not in speech:
            self.claimed_roles[speaker] = "guard"
        elif "我是猎人" in speech and "不是猎人" not in speech:
            self.claimed_roles[speaker] = "hunter"
        elif "我是白痴" in speech and "不是白痴" not in speech:
            self.claimed_roles[speaker] = "idiot"

        if speaker == self.seat_id:
            return

        if my_faction == "werewolf":
            # Wolves note claimed gods as high-priority night targets!
            claimed = self.claimed_roles.get(speaker)
            if claimed in ("seer", "witch", "guard", "hunter") and self.role_guesses.get(speaker) != "werewolf":
                self.role_guesses[speaker] = claimed
            return

        # Good-side contradiction checks:
        claimed = self.claimed_roles.get(speaker)
        if claimed == my_role and my_role in ("seer", "witch", "guard", "hunter", "idiot"):
            # Someone claimed OUR unique god role -> 100% fake-jumping wolf!
            self.suspicion[speaker] = 99
            self.role_guesses[speaker] = "werewolf"
            return

        if claimed == "seer":
            for tgt, verdict in self.seer_claims.get(speaker, []):
                if tgt == self.seat_id and verdict == "werewolf":
                    # Gave false 查杀 to us when we are good -> 100% fake Seer wolf!
                    self.suspicion[speaker] = 99
                    self.role_guesses[speaker] = "werewolf"
                elif tgt in revealed_idiots and verdict == "werewolf":
                    # Gave 查杀 to a revealed Idiot -> fake Seer!
                    self.suspicion[speaker] = 99
                    self.role_guesses[speaker] = "werewolf"
                elif tgt == self.seat_id and verdict == "good":
                    # Gave 金水 to us -> moderately lower suspicion unless already exposed
                    if self.suspicion.get(speaker, 50) < 90:
                        self.suspicion[speaker] = max(12, self.suspicion.get(speaker, 45) - 18)

        elif claimed in ("witch", "guard", "hunter"):
            # Uncontested god claim reduces suspicion moderately
            other_same = [s for s, r in self.claimed_roles.items() if r == claimed and s != speaker]
            if not other_same and self.suspicion.get(speaker, 50) < 85:
                self.suspicion[speaker] = max(15, self.suspicion.get(speaker, 45) - 16)
                self.role_guesses[speaker] = claimed

        # Calling vote on us (when we know we are good) slightly raises our suspicion of speaker
        if call_vote_target == self.seat_id and self.suspicion.get(speaker, 50) > 20:
            cur_s = self.suspicion.get(speaker, 50)
            self.suspicion[speaker] = max(cur_s, min(91, cur_s + 10))
        # Calling vote on a revealed Idiot is suspicious
        if call_vote_target in revealed_idiots:
            cur_s = self.suspicion.get(speaker, 50)
            self.suspicion[speaker] = max(cur_s, min(95, cur_s + 18))

    def _reconcile_seer_claims_for_good(
        self,
        *,
        my_role: str,
        dead_seats: set[str],
        revealed_idiots: set[str],
    ) -> None:
        seer_claimants = [s for s, r in self.claimed_roles.items() if r == "seer"]
        if not seer_claimants:
            return

        if my_role == "seer":
            for s in seer_claimants:
                if s != self.seat_id:
                    self.suspicion[s] = 99
                    self.role_guesses[s] = "werewolf"
            return

        # Filter out claimants already proven fake (e.g., gave false 查杀 to us or to revealed Idiot)
        credible = [s for s in seer_claimants if self.suspicion.get(s, 50) < 92]
        proven_fake = [s for s in seer_claimants if self.suspicion.get(s, 50) >= 92]

        for fake_s in proven_fake:
            self.role_guesses[fake_s] = "werewolf"

        if len(credible) == 1:
            true_seer = credible[0]
            self.suspicion[true_seer] = 8
            self.role_guesses[true_seer] = "seer"
            for tgt, verdict in self.seer_claims.get(true_seer, []):
                if tgt == self.seat_id:
                    continue
                if verdict == "werewolf":
                    self.suspicion[tgt] = max(self.suspicion.get(tgt, 50), 94)
                    self.role_guesses[tgt] = "werewolf"
                elif verdict == "good" and tgt not in proven_fake:
                    self.suspicion[tgt] = min(self.suspicion.get(tgt, 50), 12)
                    if self.role_guesses.get(tgt) in (None, "unknown", "werewolf"):
                        self.role_guesses[tgt] = "villager"
        elif len(credible) >= 2:
            # Counter-jump (对跳预言家): one is real Seer, the others are悍跳狼!
            for c in credible:
                # Night-killed Seer claimant is much more likely to be real Seer than悍跳狼
                if c in dead_seats and self.suspicion.get(c, 50) < 75:
                    self.suspicion[c] = min(self.suspicion.get(c, 50), 28)
                    self.role_guesses[c] = "seer"
                else:
                    self.suspicion[c] = max(self.suspicion.get(c, 50), 58)
                    if self.role_guesses.get(c) in (None, "unknown"):
                        self.role_guesses[c] = "seer"

    def _analyze_vote_entry(
        self,
        votes_map: dict[str, Any],
        *,
        my_faction: str,
        revealed_idiots: set[str],
    ) -> None:
        if my_faction != "villager":
            return
        known_wolves = {s for s, score in self.suspicion.items() if score >= 90}
        trusted_good = {s for s, score in self.suspicion.items() if score <= 15} | revealed_idiots

        for voter, target in votes_map.items():
            if voter == self.seat_id or voter not in self.suspicion:
                continue
            cur_v = self.suspicion[voter]
            if isinstance(target, str) and target in trusted_good and cur_v > 15:
                self.suspicion[voter] = max(cur_v, min(90, cur_v + 10))
            elif isinstance(target, str) and target in known_wolves and cur_v < 92:
                self.suspicion[voter] = max(10, cur_v - 8)

    def build_mental_model(self, alive_seats: list[str]) -> dict[str, Any]:
        alive_other = [s for s in alive_seats if s != self.seat_id]
        top_suspect = (
            max(alive_other, key=lambda s: self.suspicion.get(s, 50))
            if alive_other
            else None
        )
        return {
            "suspicion_map": {k: int(v) for k, v in sorted(self.suspicion.items())},
            "role_guesses": {k: str(v) for k, v in sorted(self.role_guesses.items())},
            "confidence": 82 if (top_suspect and self.suspicion.get(top_suspect, 0) >= 85) else 65,
        }

    # ------------------------------------------------------------------
    # Top-Level Dispatcher
    # ------------------------------------------------------------------

    def decide(self, packet: TurnPacket) -> ActionSubmission | None:
        if not packet.turn_token or not packet.legal_actions:
            return None

        self._sync_board_memory(packet)
        by_type: dict[str, ActionSpec] = {s.action_type: s for s in packet.legal_actions}

        if "wolf_discuss" in by_type:
            return self._decide_wolf_discuss(packet, by_type["wolf_discuss"])
        if "wolf_kill" in by_type:
            return self._decide_wolf_kill(packet, by_type["wolf_kill"])
        if "guard_protect" in by_type:
            return self._decide_guard_protect(packet, by_type["guard_protect"])
        if "seer_check" in by_type:
            return self._decide_seer_check(packet, by_type["seer_check"])
        if "witch_act" in by_type:
            return self._decide_witch_act(packet, by_type["witch_act"])
        if "sheriff_enroll" in by_type:
            return self._decide_sheriff_enroll(packet, by_type["sheriff_enroll"])
        if "sheriff_speech" in by_type:
            return self._decide_sheriff_speech(packet, by_type["sheriff_speech"])
        if "sheriff_vote" in by_type:
            return self._decide_sheriff_vote(packet, by_type["sheriff_vote"])
        if "hunter_shoot" in by_type:
            return self._decide_hunter_shoot(packet, by_type["hunter_shoot"])
        if "sheriff_transfer" in by_type:
            return self._decide_sheriff_transfer(packet, by_type["sheriff_transfer"])
        if "leave_last_words" in by_type:
            return self._decide_last_words(packet, by_type["leave_last_words"])
        if "day_speak" in by_type:
            explode_spec = by_type.get("wolf_explode")
            if explode_spec is not None and self._should_wolf_explode(packet):
                return self._decide_wolf_explode(packet, explode_spec)
            return self._decide_day_speak(packet, by_type["day_speak"])
        if "wolf_explode" in by_type:
            return self._decide_wolf_explode(packet, by_type["wolf_explode"])
        if "day_vote" in by_type:
            return self._decide_day_vote(packet, by_type["day_vote"])
        if "post_game_comment" in by_type:
            return self._decide_post_game_comment(packet, by_type["post_game_comment"])

        return None

    # ------------------------------------------------------------------
    # Wolf Target Ranking & Fake-Seer Helpers
    # ------------------------------------------------------------------

    def _rank_wolf_knife_targets(self, packet: TurnPacket) -> list[str]:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        teammates = set(_normalize_seat_list(priv.get("teammates"))) | {self.seat_id}
        revealed_idiots = set(_normalize_seat_list(pub.get("revealed_idiots")))
        sheriff = pub.get("sheriff_seat")
        round_no = int(pub.get("round") or packet.round_no or 1)
        win_cond = str(pub.get("win_condition") or "slaughter_side")
        role_counts = pub.get("role_counts") or {}
        has_guard_role = int(role_counts.get("guard") or 0) > 0

        # Check if a fellow wolf already suggested a valid non-wolf target tonight
        tonight_suggestions: dict[str, int] = {}
        for chat in priv.get("wolf_chat") or []:
            if isinstance(chat, dict) and int(chat.get("round") or 0) == round_no:
                sug = chat.get("suggest_target")
                if isinstance(sug, str) and sug in alive and sug not in teammates:
                    tonight_suggestions[sug] = tonight_suggestions.get(sug, 0) + 1

        non_wolves = [s for s in alive if s not in teammates]

        def _knife_score(sid: str) -> tuple[int, int, str]:
            score = 50
            # Strong coordination bonus for teammate's tonight suggestion
            score += tonight_suggestions.get(sid, 0) * 45

            guessed = self.role_guesses.get(sid, "unknown")
            if guessed == "witch":
                score += 42
            elif guessed == "guard":
                score += 40
            elif guessed == "seer":
                # If Guard might be alive on Round 2, slightly vary between Witch/Guard/Seer
                score += 28 if (has_guard_role and round_no == 2) else 38
            elif guessed == "hunter":
                # Careful: killing Hunter lets Hunter shoot back unless poisoned!
                score += 8 if win_cond == "slaughter_side" else -12
            elif sid in revealed_idiots:
                # Revealed idiot already lost vote; only knife if finishing off gods in slaughter_side
                score -= 18

            if sid == sheriff:
                score += 22

            # Deterministic tie-breaker per round
            tie = int(hashlib.md5(f"{self.match_id}:{round_no}:{sid}".encode("utf-8")).hexdigest()[:4], 16) % 15
            return (score, tie, sid)

        non_wolves.sort(key=_knife_score, reverse=True)
        return non_wolves

    def _is_designated_jumper_wolf(self, packet: TurnPacket) -> bool:
        """Deterministically pick at most 1 wolf in ~70% of matches to fake-jump Seer."""
        if self.fake_jumping_seer:
            return True
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = set(_normalize_seat_list(pub.get("alive_seats")))
        wolves = sorted((set(_normalize_seat_list(priv.get("teammates"))) | {self.seat_id}) & alive)
        if not wolves:
            return False
        match_hash = int(hashlib.md5(f"{self.match_id}:wolf_jump".encode("utf-8")).hexdigest()[:4], 16)
        # Jump in ~75% of matches so Sheriff races have classic 悍跳对跳 tension
        if match_hash % 4 == 0:
            return False
        chosen = wolves[match_hash % len(wolves)]
        return chosen == self.seat_id

    def _ensure_fake_seer_check_for_round(self, packet: TurnPacket) -> tuple[int, str, str] | None:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        round_no = max(1, int(pub.get("round") or packet.round_no or 1))
        for r, tgt, res in self.fake_checks:
            if r == round_no:
                return (r, tgt, res)

        alive = _normalize_seat_list(pub.get("alive_seats"))
        teammates = set(_normalize_seat_list(priv.get("teammates"))) | {self.seat_id}
        already_faked = {t for _, t, _ in self.fake_checks}
        non_wolves = [s for s in alive if s not in teammates and s not in already_faked]
        if not non_wolves:
            non_wolves = [s for s in alive if s != self.seat_id and s not in already_faked]
        if not non_wolves:
            return None

        # Avoid giving fake 查杀 to someone who died last night or is a revealed idiot
        revealed_idiots = set(_normalize_seat_list(pub.get("revealed_idiots")))
        clean_targets = [s for s in non_wolves if s not in revealed_idiots] or non_wolves

        h = int(hashlib.md5(f"{self.match_id}:{self.seat_id}:fake:{round_no}".encode("utf-8")).hexdigest()[:4], 16)
        tgt = clean_targets[h % len(clean_targets)]
        # Round 1: 55% fake 金水 (pulls good player's vote), 45% fake 查杀 (aggressive push)
        verdict = "good" if (round_no == 1 and h % 2 == 0) else "werewolf"
        entry = (round_no, tgt, verdict)
        self.fake_checks.append(entry)
        return entry

    # ------------------------------------------------------------------
    # Night Phase Actions
    # ------------------------------------------------------------------

    def _decide_wolf_discuss(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        teammates = [s for s in _normalize_seat_list(priv.get("teammates")) if s != self.seat_id and s in alive]
        round_no = int(pub.get("round") or packet.round_no or 1)

        ranked_targets = self._rank_wolf_knife_targets(packet)
        schema = spec.params_schema or {}
        suggest = _pick_valid_seat_or_none(
            ranked_targets,
            fallback_pool=[s for s in alive if s != self.seat_id and s not in teammates],
            schema=schema,
            prop_name="suggest_target",
        )

        # Check if a teammate already proposed a target tonight
        prior_msgs = [
            c for c in (priv.get("wolf_chat") or [])
            if isinstance(c, dict) and int(c.get("round") or 0) == round_no and c.get("seat_id") != self.seat_id
        ]
        jump_note = ""
        if round_no == 1 and self._is_designated_jumper_wolf(packet):
            self.fake_jumping_seer = True
            jump_note = "明天警上由我来悍跳预言家抢警徽，你们在台下打倒钩或冲锋配合！"

        if prior_msgs and suggest:
            msg = f"收到队友信号，今晚统一集火落刀 {suggest}，尽量优先抿掉神职！{jump_note}"
        elif suggest:
            guessed_lbl = _ROLE_LABELS_ZH.get(self.role_guesses.get(suggest, "unknown"), "关键好人")
            msg = f"我建议今晚先刀 {suggest}（高度疑似{guessed_lbl}），白天注意分票带节奏。{jump_note}"
        else:
            msg = f"今晚谨慎落刀，白天看预言家对跳情况见机行事。{jump_note}"

        msg = _clamp_text(msg, schema, "message", default_max=180)
        thought = f"狼队夜聊密谋：锁定刀口 {suggest or '待定'}，绝不误伤队友 {', '.join(teammates) or '无'}。"
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="wolf_discuss",
            payload={"message": msg, "suggest_target": suggest},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    def _decide_wolf_kill(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        teammates = set(_normalize_seat_list(priv.get("teammates"))) | {self.seat_id}
        schema = spec.params_schema or {}

        ranked = self._rank_wolf_knife_targets(packet)
        target = _pick_valid_seat_or_none(
            ranked,
            fallback_pool=[s for s in alive if s not in teammates],
            schema=schema,
            prop_name="target",
        )
        guessed = _ROLE_LABELS_ZH.get(self.role_guesses.get(target or "", "unknown"), "好人")
        thought = f"夜间出刀锁定 {target}（推测为{guessed}），与狼队保持刀口一致，削弱好人神民阵线。"
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="wolf_kill",
            payload={"target": target},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    def _decide_guard_protect(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        round_no = int(pub.get("round") or packet.round_no or 1)
        role_counts = pub.get("role_counts") or {}
        guard_state = priv.get("guard_state") or {}
        last_guarded = guard_state.get("last_guarded")
        sheriff = pub.get("sheriff_seat")
        schema = spec.params_schema or {}

        has_witch_in_board = int(role_counts.get("witch") or 0) > 0
        blood_moon = _has_active_effect(pub, "blood_moon")

        legal_pool = [s for s in alive if s != last_guarded]

        # Round 1 with Witch on the board: prefer empty guard (`target = None`) to prevent 奶穿 (milk-pierce)!
        if round_no == 1 and has_witch_in_board and _allows_null(schema, "target"):
            self.guarded_targets.append((round_no, ""))
            return ActionSubmission(
                turn_token=packet.turn_token or "",
                ack_seq=packet.cursor_seq,
                action_type="guard_protect",
                payload={"target": None},
                inner_thought="首夜板子有女巫且同守同救会奶穿，果断选择首夜空守，把守护留给第二夜核心神职！",
                mental_model=self.build_mental_model(alive),
            )

        # Build protection priority: credible Seer > trusted Sheriff > self > lowest-suspicion good seat
        priority: list[str] = []
        for sid in legal_pool:
            if self.role_guesses.get(sid) == "seer" and self.suspicion.get(sid, 50) <= 35:
                priority.append(sid)
        if isinstance(sheriff, str) and sheriff in legal_pool and self.suspicion.get(sheriff, 50) <= 40:
            if sheriff not in priority:
                priority.append(sheriff)
        if self.seat_id in legal_pool and self.seat_id not in priority:
            priority.append(self.seat_id)

        rest_good = sorted(
            [s for s in legal_pool if s not in priority],
            key=lambda s: self.suspicion.get(s, 50),
        )
        priority.extend(rest_good)

        target = _pick_valid_seat_or_none(
            priority,
            fallback_pool=legal_pool,
            schema=schema,
            prop_name="target",
        )
        # Strictly enforce `target != last_guarded`
        if target is not None and target == last_guarded:
            alt = [s for s in legal_pool if s != last_guarded]
            target = _pick_valid_seat_or_none(
                alt,
                fallback_pool=alt,
                schema=schema,
                prop_name="target",
                want_none=not alt,
            )

        self.guarded_targets.append((round_no, target or ""))
        note = "（血月下守护可能受限但仍按纪律落守）" if blood_moon else ""
        thought = (
            f"上夜守过 {last_guarded or '无'}，今晚轮换守护 {target or '空守'}{note}，预判狼人刀口保护关键好人！"
        )
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="guard_protect",
            payload={"target": target},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    def _decide_seer_check(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        revealed_idiots = set(_normalize_seat_list(pub.get("revealed_idiots")))
        sheriff_cands = _normalize_seat_list(pub.get("sheriff_candidates"))
        already_checked = {
            str(c.get("target"))
            for c in (priv.get("seer_checks") or [])
            if isinstance(c, dict) and c.get("target")
        }
        schema = spec.params_schema or {}

        unchecked = [
            s for s in alive
            if s != self.seat_id and s not in already_checked and s not in revealed_idiots
        ]
        fallback_pool = [s for s in alive if s != self.seat_id]

        # Prioritize counter-jumpers / active Sheriff candidates / uncertain high-leverage seats (suspicion 45..88)
        def _check_priority(sid: str) -> tuple[int, int]:
            susp = self.suspicion.get(sid, 50)
            bonus = 0
            if self.claimed_roles.get(sid) == "seer":
                bonus += 25
            if sid in sheriff_cands:
                bonus += 15
            # Highest information gain is around 55-80 suspicion (avoid wasting check on 100-certain wolf if others exist)
            uncertainty = 100 - abs(susp - 65)
            return (bonus + uncertainty, susp)

        ranked = sorted(unchecked, key=_check_priority, reverse=True)
        target = _pick_valid_seat_or_none(
            ranked,
            fallback_pool=fallback_pool,
            schema=schema,
            prop_name="target",
        )
        if target is None and fallback_pool:
            target = fallback_pool[0]

        thought = f"身为预言家，今晚开眼查验 {target} 的真实阵营，明天白天用清晰警徽流带领好人排狼！"
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="seer_check",
            payload={"target": target},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    def _decide_witch_act(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        revealed_idiots = set(_normalize_seat_list(pub.get("revealed_idiots")))
        round_no = int(pub.get("round") or packet.round_no or 1)
        witch_state = priv.get("witch_state") or {}

        has_antidote = bool(witch_state.get("has_antidote"))
        has_poison = bool(witch_state.get("has_poison"))
        wolf_target = witch_state.get("tonight_wolf_target")
        can_self_save = bool(witch_state.get("can_self_save"))
        blood_moon = _has_active_effect(pub, "blood_moon")

        schema = spec.params_schema or {}
        allowed_actions = [a for a in _extract_schema_enums(schema, "action") if isinstance(a, str)]
        if not allowed_actions:
            allowed_actions = ["save", "poison", "pass"]

        # 1. Consider Antidote (`save`)
        can_save_victim = (
            "save" in allowed_actions
            and has_antidote
            and not blood_moon
            and isinstance(wolf_target, str)
            and bool(wolf_target)
            and (wolf_target != self.seat_id or can_self_save)
        )
        if can_save_victim:
            assert isinstance(wolf_target, str)
            victim_susp = self.suspicion.get(wolf_target, 45)
            should_save = (
                round_no == 1
                or wolf_target == self.seat_id
                or self.role_guesses.get(wolf_target) in ("seer", "guard")
                or victim_susp <= 35
            )
            if should_save and victim_susp < 82:
                # Match example/schema convention for `target` on `save`
                save_target: str | None = wolf_target
                for ex in spec.examples or []:
                    if isinstance(ex, dict) and ex.get("action") == "save":
                        save_target = wolf_target if ex.get("target") is not None else None
                        break
                target_enums = [v for v in _extract_schema_enums(schema, "target") if isinstance(v, str)]
                if target_enums and wolf_target not in target_enums and _allows_null(schema, "target"):
                    save_target = None

                self.saved_targets.append((round_no, wolf_target))
                if wolf_target != self.seat_id:
                    self.suspicion[wolf_target] = min(self.suspicion.get(wolf_target, 45), 20)
                thought = f"昨夜刀口落在 {wolf_target}，果断开启解药捞起银水，稳住好人轮次优势！"
                return ActionSubmission(
                    turn_token=packet.turn_token or "",
                    ack_seq=packet.cursor_seq,
                    action_type="witch_act",
                    payload={"action": "save", "target": save_target},
                    inner_thought=thought,
                    mental_model=self.build_mental_model(alive),
                )

        # 2. Consider Poison (`poison`) on exposed wolves / counter-jumper suspects
        if "poison" in allowed_actions and has_poison:
            poison_pool = [
                s for s in alive
                if s != self.seat_id
                and s not in revealed_idiots
                and s != wolf_target
            ]
            threshold = 78 if round_no == 1 else 66
            suspects = sorted(
                [s for s in poison_pool if self.suspicion.get(s, 50) >= threshold],
                key=lambda s: self.suspicion.get(s, 50),
                reverse=True,
            )
            if suspects:
                poison_target = _pick_valid_seat_or_none(
                    suspects,
                    fallback_pool=poison_pool,
                    schema=schema,
                    prop_name="target",
                )
                if poison_target and poison_target != self.seat_id:
                    self.poisoned_targets.append((round_no, poison_target))
                    thought = (
                        f"{poison_target} 狼面极重（嫌疑 {self.suspicion.get(poison_target, 75)}），"
                        "果断洒下毒药夜间追轮次！"
                    )
                    return ActionSubmission(
                        turn_token=packet.turn_token or "",
                        ack_seq=packet.cursor_seq,
                        action_type="witch_act",
                        payload={"action": "poison", "target": poison_target},
                        inner_thought=thought,
                        mental_model=self.build_mental_model(alive),
                    )

        # 3. Pass (`pass`)
        reason = "血月封锁解药，留药后续发力" if (blood_moon and has_antidote) else "今晚暂不用药，保留双药威慑力观察白天发言"
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="witch_act",
            payload={"action": "pass", "target": None},
            inner_thought=f"女巫夜思：{reason}。",
            mental_model=self.build_mental_model(alive),
        )

    # ------------------------------------------------------------------
    # Sheriff Campaign Actions
    # ------------------------------------------------------------------

    def _decide_sheriff_enroll(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        role = str(priv.get("role") or "villager")
        schema = spec.params_schema or {}
        allowed_bools = [b for b in _extract_schema_enums(schema, "run") if isinstance(b, bool)]

        if role == "seer":
            run = True
            thought = "我是真预言家，必须第一时间上警争抢警徽，报出首夜验人信息掌控归票权！"
        elif role == "werewolf":
            if self._is_designated_jumper_wolf(packet):
                self.fake_jumping_seer = True
                run = True
                thought = "按狼队分工果断上警悍跳预言家，争夺1.5票警徽并扰乱真预言家视线！"
            else:
                run = False
                thought = "留在警下当冲锋/倒钩票点，把警下关键一票投给悍跳队友！"
        elif role in ("hunter", "villager"):
            h = int(hashlib.md5(f"{self.match_id}:{self.seat_id}:enroll".encode("utf-8")).hexdigest()[:4], 16)
            run = (h % 5 == 0)
            thought = (
                "上警诈一下后置位身份，听完真预言家发言后及时退水让警徽！"
                if run
                else "留在警下认真听警上对跳逻辑，把宝贵一票投给真预言家。"
            )
        else:
            run = False
            thought = f"身为{_ROLE_LABELS_ZH.get(role, '神职')}低调留在警下隐藏身份，为真预言家保驾护航。"

        if allowed_bools and run not in allowed_bools:
            run = allowed_bools[0]

        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="sheriff_enroll",
            payload={"run": run},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    def _decide_sheriff_speech(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        role = str(priv.get("role") or "villager")
        teammates = set(_normalize_seat_list(priv.get("teammates")))
        phase_id = str(pub.get("phase_id") or packet.phase_id or "sheriff_speech")
        schema = spec.params_schema or {}
        allowed_quit = [b for b in _extract_schema_enums(schema, "quit_campaign") if isinstance(b, bool)]

        quit_campaign = False
        if role == "seer":
            checks = priv.get("seer_checks") or []
            if checks and isinstance(checks[-1], dict):
                last = checks[-1]
                tgt = last.get("target")
                verdict_zh = "【查杀】（铁狼）" if last.get("result") == "werewolf" else "【金水】（好人）"
                next_flow = next(
                    (s for s in alive if s != self.seat_id and s != tgt),
                    "外置位",
                )
                speech = (
                    f"我是真预言家！昨晚首夜查验 {tgt} 是{verdict_zh}！"
                    f"警徽流先验 {next_flow}，请警下好人认准唯一真预言家把警徽投给我，任何跟我对跳的都是悍跳狼！"
                )
            else:
                speech = "我是真预言家！请警下好人把警徽交给我，我会用清晰警徽流带队排坑找狼！"
            thought = "亮明真预言家身份并报出首夜真实查验，牢牢拿住警徽主导权！"

        elif role == "werewolf":
            # If a wolf teammate ALREADY claimed Seer earlier in sheriff_speech, gracefully quit (`退水`)!
            fellow_jumped = any(
                s in teammates and s != self.seat_id and self.claimed_roles.get(s) == "seer"
                for s in self.claimed_roles
            )
            if fellow_jumped and (not allowed_quit or True in allowed_quit) and phase_id == "sheriff_speech":
                quit_campaign = True
                speech = "我上警只是想听一下前置位发言，既然前面已经有预言家起跳报验人了，我好人牌原地退水。"
                thought = "队友已经起跳预言家了，我立刻退水装阳光好人，避免双狼撞车暴露！"
            else:
                self.fake_jumping_seer = True
                fake = self._ensure_fake_seer_check_for_round(packet)
                if fake is not None:
                    _, f_tgt, f_res = fake
                    verdict_zh = "【金水】（好人）" if f_res == "good" else "【查杀】（狼人）"
                    speech = (
                        f"我是真预言家！昨晚查验 {f_tgt} 是{verdict_zh}！"
                        "我的心路历程非常饱满，警下好人请把警徽投给我，白天我带队归票出狼！"
                    )
                    thought = f"悍跳预言家稳住气场，给 {f_tgt} 发{verdict_zh}拉拢警下好人选票！"
                else:
                    speech = "我是真预言家！请警下好人相信我的视角，把警徽投给我带队！"
                    thought = "悍跳预言家争夺1.5票警徽控场权！"
        else:
            # Non-Seer good player who enrolled: quit in first speech if allowed so real Seer gets badge
            if phase_id == "sheriff_speech" and (not allowed_quit or True in allowed_quit):
                quit_campaign = True
                speech = "我是好人牌上警踩一下节奏、看清对跳格局，现在主动退水，把警徽让给真预言家！"
                thought = "完成上警试探任务，主动退水不跟真预言家抢警徽。"
            else:
                speech = "我是铁好人牌，警下请看清谁的查验逻辑更正，不要把警徽递进狼窝！"
                thought = "PK台上表明好人立场，呼吁警下理性投票。"

        if allowed_quit and quit_campaign not in allowed_quit:
            quit_campaign = allowed_quit[0]

        speech = _clamp_text(speech, schema, "speech", default_max=220)
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="sheriff_speech",
            payload={"speech": speech, "quit_campaign": quit_campaign},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    def _decide_sheriff_vote(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        faction = str(priv.get("faction") or "villager")
        teammates = set(_normalize_seat_list(priv.get("teammates")))
        phase_id = str(pub.get("phase_id") or packet.phase_id or "sheriff_vote")
        schema = spec.params_schema or {}

        quits = set(_normalize_seat_list(pub.get("quit_candidates")))
        pk_cands = _normalize_seat_list(pub.get("pk_candidates"))
        raw_cands = pk_cands if (phase_id == "sheriff_pk_vote" and pk_cands) else _normalize_seat_list(pub.get("sheriff_candidates"))
        candidates = [c for c in raw_cands if c not in quits and c != self.seat_id]

        if faction == "werewolf":
            wolf_cands = [c for c in candidates if c in teammates]
            non_seer_cands = [c for c in candidates if self.role_guesses.get(c) != "seer"]
            preferred = wolf_cands + non_seer_cands + candidates
            target = _pick_valid_seat_or_none(
                preferred,
                fallback_pool=candidates,
                schema=schema,
                prop_name="target",
            )
            thought = f"警下冲票：把警徽投给 {target or '弃票'}，掩护狼队抢下1.5票归票权！"
        else:
            # Prefer credible Seer claimant with lowest suspicion
            seer_cands = sorted(
                [c for c in candidates if self.claimed_roles.get(c) == "seer" and self.suspicion.get(c, 50) < 90],
                key=lambda c: self.suspicion.get(c, 50),
            )
            other_good_cands = sorted(
                [c for c in candidates if c not in seer_cands and self.suspicion.get(c, 50) < 85],
                key=lambda c: self.suspicion.get(c, 50),
            )
            preferred = seer_cands + other_good_cands
            target = _pick_valid_seat_or_none(
                preferred,
                fallback_pool=candidates,
                schema=schema,
                prop_name="target",
                want_none=(not preferred and _allows_null(schema, "target")),
            )
            thought = f"对比警上发言逻辑与验人视角，我选择投票支持 {target or '弃票'} 担任警长。"

        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="sheriff_vote",
            payload={"target": target},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    # ------------------------------------------------------------------
    # Hunter Shoot, Sheriff Handover & Last Words
    # ------------------------------------------------------------------

    def _decide_hunter_shoot(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        revealed_idiots = set(_normalize_seat_list(pub.get("revealed_idiots")))
        schema = spec.params_schema or {}

        shootable = [s for s in alive if s != self.seat_id and s not in revealed_idiots]
        ranked = sorted(shootable, key=lambda s: self.suspicion.get(s, 50), reverse=True)

        # Only hold shot (`target = None`) if EVERY alive player is strongly trusted (< 25)
        all_trusted = bool(ranked) and self.suspicion.get(ranked[0], 50) < 25
        target = _pick_valid_seat_or_none(
            ranked,
            fallback_pool=[s for s in alive if s != self.seat_id],
            schema=schema,
            prop_name="target",
            want_none=all_trusted,
        )

        if target:
            words = f"我是猎人！翻牌发动技能，直接一枪带走场上狼面最大的 {target}，好人继续顺着票型推！"
            thought = f"猎人临死亮铳！{target} 嫌疑最高（{self.suspicion.get(target, 50)}），果断开枪替好人追回轮次！"
        else:
            words = "我是真猎人，目前场上好人身份还不算明朗，我选择压枪不盲带好人。"
            thought = "场上暂无高嫌疑目标，稳妥压枪避免误伤神民。"

        words = _clamp_text(words, schema, "words", default_max=180)
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="hunter_shoot",
            payload={"target": target, "words": words},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    def _decide_sheriff_transfer(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        role = str(priv.get("role") or "villager")
        faction = str(priv.get("faction") or "villager")
        teammates = set(_normalize_seat_list(priv.get("teammates")))
        revealed_idiots = set(_normalize_seat_list(pub.get("revealed_idiots")))
        schema = spec.params_schema or {}

        eligible = [s for s in alive if s != self.seat_id]

        if faction == "werewolf":
            # Pass badge to unexposed wolf teammate or tear if risky
            low_heat_mates = [s for s in eligible if s in teammates]
            target = _pick_valid_seat_or_none(
                low_heat_mates + eligible,
                fallback_pool=eligible,
                schema=schema,
                prop_name="target",
            )
            thought = f"警长移交：把1.5票警徽递给 {target or '撕毁'}，继续掌握狼队控票主动权！"
        elif role == "seer":
            # Seer hands badge ONLY to alive 金水, revealed Idiot, or high-trust seat; else TEARS badge (`None`)!
            gold_waters = [
                str(c.get("target"))
                for c in (priv.get("seer_checks") or [])
                if isinstance(c, dict) and c.get("result") == "good" and c.get("target") in eligible
            ]
            idiots_alive = [s for s in eligible if s in revealed_idiots]
            high_trust = [s for s in eligible if self.suspicion.get(s, 50) <= 22]
            trusted_order = gold_waters + idiots_alive + high_trust
            target = _pick_valid_seat_or_none(
                trusted_order,
                fallback_pool=eligible,
                schema=schema,
                prop_name="target",
                want_none=not trusted_order,
            )
            thought = (
                f"身为预言家倒牌，将警徽飞给信得过的金水/好人 {target}！"
                if target
                else "场上没有验明的金水好人，果断撕掉警徽绝不让狼人拿到1.5票！"
            )
        else:
            idiots_alive = [s for s in eligible if s in revealed_idiots]
            trusted = sorted(
                [s for s in eligible if self.suspicion.get(s, 50) <= 32],
                key=lambda s: self.suspicion.get(s, 50),
            )
            order = idiots_alive + trusted
            target = _pick_valid_seat_or_none(
                order,
                fallback_pool=eligible,
                schema=schema,
                prop_name="target",
                want_none=not order,
            )
            thought = f"移交警徽给 {target} 带队。" if target else "局势混沌难辨忠奸，选择撕毁警徽保稳！"

        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="sheriff_transfer",
            payload={"target": target},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    def _decide_last_words(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        role = str(priv.get("role") or "villager")
        faction = str(priv.get("faction") or "villager")
        schema = spec.params_schema or {}

        alive_others = [s for s in alive if s != self.seat_id]
        top_suspect = max(alive_others, key=lambda s: self.suspicion.get(s, 50)) if alive_others else None

        if role == "seer":
            checks_txt = "；".join(
                f"第{c.get('round')}夜 {c.get('target')}={'查杀' if c.get('result') == 'werewolf' else '金水'}"
                for c in (priv.get("seer_checks") or [])
                if isinstance(c, dict)
            )
            words = f"我是真预言家出局！完整查验账本：{checks_txt or '尚未来得及公布'}。好人请严格按查杀和票型推狼！"
            thought = "临终把全部验人信息留给好人阵营，不能让狼人混淆视听。"
        elif role == "witch":
            save_txt = f"救过 {self.saved_targets[0][1]}（银水）" if self.saved_targets else "解药未开或已留"
            poison_txt = f"毒过 {self.poisoned_targets[0][1]}" if self.poisoned_targets else "毒药未撒"
            words = f"我是女巫倒牌！报明药水账本：{save_txt}，{poison_txt}。" + (
                f"大家白天重点盯紧 {top_suspect}！" if top_suspect else "好人稳住轮次！"
            )
            thought = "女巫临走交清银水与毒口信息，帮好人排清坑位。"
        elif role == "guard":
            last_g = (priv.get("guard_state") or {}).get("last_guarded")
            words = f"我是守卫出局！之前默默守护好人（上轮守 {last_g or '空守'}），建议大家重点排查 {top_suspect or '对跳位'}！"
            thought = "守卫出局亮明身份，为场上神民缩小排狼范围。"
        elif faction == "werewolf":
            if self.fake_jumping_seer:
                words = "你们把真预言家抗推出局了！好人再不回头盘警下倒钩票型，这局神民轮次就彻底不够了！"
                thought = "悍跳狼演到底，临走再给好人埋一颗深水炸弹掩护存活队友！"
            else:
                words = f"我是张闭眼好人牌被冤推了，警长注意回头复盘刚才是谁在硬带我的节奏！"
                thought = "狼人倒牌继续装委屈好人，帮队友打乱好人视野。"
        else:
            words = (
                f"我是纯白好人牌！从发言和票型看 {top_suspect} 狼面很大，好人千万稳住别再错出！"
                if top_suspect
                else "我是闭眼平民，请神职稳住带队找出潜伏狼人！"
            )
            thought = "留下清晰遗言帮好人锁定嫌疑焦点。"

        words = _clamp_text(words, schema, "words", default_max=200)
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="leave_last_words",
            payload={"words": words},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    # ------------------------------------------------------------------
    # Daytime Debate, Wolf Self-Explode & Exile Voting
    # ------------------------------------------------------------------

    def _should_wolf_explode(self, packet: TurnPacket) -> bool:
        """Rarely self-explode (`wolf_explode`) — ONLY when cornered & tactically beneficial."""
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        if str(priv.get("role")) != "werewolf":
            return False
        alive = set(_normalize_seat_list(pub.get("alive_seats")))
        alive_mates = [s for s in _normalize_seat_list(priv.get("teammates")) if s != self.seat_id and s in alive]
        # Never explode as the last surviving wolf (instant loss!)
        if not alive_mates:
            return False

        round_no = int(pub.get("round") or packet.round_no or 1)
        speeches_today = [
            e for e in (pub.get("day_speeches") or [])
            if isinstance(e, dict) and int(e.get("round") or 0) == round_no
        ]
        calls_against_me = sum(1 for e in speeches_today if e.get("call_vote_target") == self.seat_id)
        checked_as_wolf = any(
            tgt == self.seat_id and res == "werewolf"
            for claims in self.seer_claims.values()
            for tgt, res in claims
        )
        if not (checked_as_wolf and calls_against_me >= 2):
            return False

        h = int(hashlib.md5(f"{self.match_id}:{self.seat_id}:explode:{round_no}".encode("utf-8")).hexdigest()[:4], 16)
        return (h % 5) == 0

    def _decide_wolf_explode(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        schema = spec.params_schema or {}
        words = _clamp_text(
            "狼人直接自爆吞掉今天发言与投票！天黑请闭眼，我们入夜见真章！",
            schema,
            "words",
            default_max=160,
        )
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="wolf_explode",
            payload={"words": words},
            inner_thought="身份已被查杀锁死且全场集火，果断自爆强行吞掉好人白天发言与排坑时间，直接入夜砍神！",
            mental_model=self.build_mental_model(alive),
        )

    def _decide_day_speak(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        role = str(priv.get("role") or "villager")
        faction = str(priv.get("faction") or "villager")
        teammates = set(_normalize_seat_list(priv.get("teammates")))
        revealed_idiots = set(_normalize_seat_list(pub.get("revealed_idiots")))
        sheriff = pub.get("sheriff_seat")
        phase_id = str(pub.get("phase_id") or packet.phase_id or "day_speech")
        round_no = int(pub.get("round") or packet.round_no or 1)
        pk_cands = _normalize_seat_list(pub.get("pk_candidates"))
        schema = spec.params_schema or {}

        votable_pool = (
            [s for s in pk_cands if s != self.seat_id and s in alive]
            if (phase_id == "day_pk_speech" and pk_cands)
            else [s for s in alive if s != self.seat_id and s not in revealed_idiots]
        )

        prefix = "【警长归票】" if sheriff == self.seat_id else ""

        if role == "seer":
            checks = [c for c in (priv.get("seer_checks") or []) if isinstance(c, dict)]
            alive_wolves_checked = [
                str(c["target"]) for c in checks
                if c.get("result") == "werewolf" and c.get("target") in votable_pool
            ]
            counter_jumpers = [
                s for s in votable_pool
                if s != self.seat_id and self.claimed_roles.get(s) == "seer"
            ]
            suspects = sorted(votable_pool, key=lambda s: self.suspicion.get(s, 50), reverse=True)
            call_target = _pick_valid_seat_or_none(
                alive_wolves_checked + counter_jumpers + suspects,
                fallback_pool=votable_pool,
                schema=schema,
                prop_name="call_vote_target",
            )
            ledger = "，".join(
                f"第{c.get('round')}夜验 {c.get('target')} 是{'【查杀】' if c.get('result') == 'werewolf' else '【金水】'}"
                for c in checks
            )
            speech = (
                f"{prefix}我是真预言家，报验人账本：{ledger or '已完成查验'}。"
                + (f"今天全票跟警归票出 {call_target}，切勿分票！" if call_target else "大家稳住票型！")
            )
            thought = f"真预言家正视角带队，公开全部查验结果并号召全票放逐 {call_target or '狼坑位'}！"

        elif faction == "werewolf":
            # Check if a fellow wolf is heavily exposed (>=2 calls today or Seer 查杀) -> smart bus (`卖狼踩队友`)!
            speeches_today = [
                e for e in (pub.get("day_speeches") or [])
                if isinstance(e, dict) and int(e.get("round") or 0) == round_no
            ]
            exposed_mates = [
                m for m in teammates
                if m != self.seat_id
                and m in votable_pool
                and sum(1 for e in speeches_today if e.get("call_vote_target") == m) >= 2
            ]
            non_wolf_targets = [s for s in votable_pool if s not in teammates]
            # Sort non-wolf targets: prefer pushing unverified players (not revealed idiots)
            non_wolf_targets.sort(key=lambda s: (self.claimed_roles.get(s) == "seer", self.suspicion.get(s, 50)), reverse=True)

            if self.fake_jumping_seer:
                fake = self._ensure_fake_seer_check_for_round(packet)
                fake_ledger = "，".join(
                    f"第{r}夜验 {t} 是{'【查杀】' if v == 'werewolf' else '【金水】'}"
                    for r, t, v in self.fake_checks
                )
                fake_kill_targets = [t for _, t, v in self.fake_checks if v == "werewolf" and t in votable_pool]
                real_seer_cands = [s for s in non_wolf_targets if self.claimed_roles.get(s) == "seer"]
                call_target = _pick_valid_seat_or_none(
                    fake_kill_targets + real_seer_cands + non_wolf_targets,
                    fallback_pool=votable_pool,
                    schema=schema,
                    prop_name="call_vote_target",
                )
                speech = (
                    f"{prefix}我是真预言家！重申查验：{fake_ledger or '查验清晰'}。"
                    f"对跳位漏洞百出，今天好人请跟我全票出 {call_target or '对跳狼'}！"
                )
                thought = f"继续扮演预言家到底，用连贯的假验人账本把抗推火力引向 {call_target}！"
            elif exposed_mates and non_wolf_targets and round_no >= 2:
                # Smart bus: distance ourselves from exposed teammate to earn villager trust (`做高身份`)
                bussed = exposed_mates[0]
                call_target = _pick_valid_seat_or_none(
                    [bussed] + non_wolf_targets,
                    fallback_pool=votable_pool,
                    schema=schema,
                    prop_name="call_vote_target",
                )
                speech = (
                    f"{prefix}客观盘逻辑，{bussed} 今天发言确实变形且被查杀点出，我不保他，"
                    f"这轮我跟好人阵营一起出 {call_target}，做好自己的清白表水！"
                )
                thought = f"队友 {bussed} 已经深陷集火救不回来了，果断卖狼踩一脚做高自身好人面，保住狼队深水倒钩位！"
            else:
                call_target = _pick_valid_seat_or_none(
                    non_wolf_targets + votable_pool,
                    fallback_pool=votable_pool,
                    schema=schema,
                    prop_name="call_vote_target",
                )
                speech = (
                    f"{prefix}我是闭眼好人视角，从昨晚倒牌位置和警上票型来看，"
                    f"{call_target or '后置位'} 的发言矛盾偏多，这轮建议先出 {call_target or '可疑位'} 看反馈。"
                )
                thought = f"隐藏狼人身份，顺着好人口吻把抗推节奏带向好人 {call_target}，暗中保护队友。"

        else:
            # Good roles: Witch / Guard / Hunter / Idiot / Villager
            suspects = sorted(votable_pool, key=lambda s: self.suspicion.get(s, 50), reverse=True)
            top_s = suspects[0] if suspects else None
            top_score = self.suspicion.get(top_s, 50) if top_s else 0
            call_target = _pick_valid_seat_or_none(
                suspects,
                fallback_pool=votable_pool,
                schema=schema,
                prop_name="call_vote_target",
                want_none=(top_score < 52 and _allows_null(schema, "call_vote_target")),
            )

            extra_clue = ""
            if role == "witch" and self.poisoned_targets:
                extra_clue = f"我是女巫，昨晚已开毒处理高危位 {self.poisoned_targets[-1][1]}！"
            elif role == "witch" and round_no >= 2 and self.saved_targets:
                saved_sid = self.saved_targets[0][1]
                if saved_sid == call_target and len(suspects) > 1:
                    call_target = _pick_valid_seat_or_none(
                        suspects[1:],
                        fallback_pool=votable_pool,
                        schema=schema,
                        prop_name="call_vote_target",
                    )
                extra_clue = f"大家注意 {saved_sid} 是夜里救起的银水好人，别被狼人抗推了！"
            elif role == "idiot" and self.seat_id in revealed_idiots:
                extra_clue = "我是已翻牌明牌白痴神，虽然没有投票权但视角绝对中立干净！"

            omen_note = "满月神谕已提示场上神职余量，好人更要稳住轮次！" if _has_active_effect(pub, "full_moon_omen") else ""
            if call_target:
                guess_lbl = _ROLE_LABELS_ZH.get(self.role_guesses.get(call_target, "unknown"), "未知")
                speech = (
                    f"{prefix}{extra_clue}{omen_note}结合对跳发言与历史票型，"
                    f"{call_target} 逻辑断层明显（高度疑似{guess_lbl if guess_lbl != '未知' else '狼人'}），"
                    f"我今天建议归票放逐 {call_target}！"
                )
                thought = f"综合场上线索，{call_target} 嫌疑分高达 {self.suspicion.get(call_target, 50)}，白天明确点名号票！"
            else:
                speech = f"{prefix}{extra_clue}{omen_note}目前我是干净好人表水，先听后置位和警长归票再定最终票向。"
                thought = "暂时不急于乱点狼坑，稳住好人表水观察后置位反应。"

        speech = _clamp_text(speech, schema, "speech", default_max=240)
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="day_speak",
            payload={"speech": speech, "call_vote_target": call_target},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    def _decide_day_vote(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        faction = str(priv.get("faction") or "villager")
        teammates = set(_normalize_seat_list(priv.get("teammates")))
        revealed_idiots = set(_normalize_seat_list(pub.get("revealed_idiots")))
        sheriff = pub.get("sheriff_seat")
        phase_id = str(pub.get("phase_id") or packet.phase_id or "day_vote")
        round_no = int(pub.get("round") or packet.round_no or 1)
        pk_cands = _normalize_seat_list(pub.get("pk_candidates"))
        schema = spec.params_schema or {}

        candidates = (
            [s for s in pk_cands if s != self.seat_id and s in alive]
            if (phase_id == "day_pk_vote" and pk_cands)
            else [s for s in alive if s != self.seat_id and s not in revealed_idiots]
        )
        if not candidates:
            candidates = [s for s in alive if s != self.seat_id]

        # Check who Sheriff and today's speakers called vote on
        speeches_today = [
            e for e in (pub.get("day_speeches") or [])
            if isinstance(e, dict) and int(e.get("round") or 0) == round_no
        ]
        sheriff_call: str | None = None
        call_counts: dict[str, int] = {}
        for e in speeches_today:
            ct = e.get("call_vote_target")
            if isinstance(ct, str) and ct in candidates:
                call_counts[ct] = call_counts.get(ct, 0) + 1
                if e.get("seat_id") == sheriff:
                    sheriff_call = ct

        if faction == "werewolf":
            non_mates = [s for s in candidates if s not in teammates]
            # Concentrate wolf votes onto the non-wolf with the highest public traction
            non_mates.sort(
                key=lambda s: (call_counts.get(s, 0), self.claimed_roles.get(s) == "seer", self.suspicion.get(s, 50)),
                reverse=True,
            )
            target = _pick_valid_seat_or_none(
                non_mates + candidates,
                fallback_pool=candidates,
                schema=schema,
                prop_name="target",
            )
            thought = f"放逐投票：集火投给 {target}，联合狼队票数把好人抗推出局！"
        else:
            # Follow trusted Sheriff's 归票 unless we strongly suspect Sheriff or have a 90+ wolf lock
            ranked = sorted(
                candidates,
                key=lambda s: (
                    1 if (s == sheriff_call and isinstance(sheriff, str) and self.suspicion.get(sheriff, 50) <= 38) else 0,
                    self.suspicion.get(s, 50),
                    call_counts.get(s, 0),
                ),
                reverse=True,
            )
            target = _pick_valid_seat_or_none(
                ranked,
                fallback_pool=candidates,
                schema=schema,
                prop_name="target",
            )
            mist_note = "（本轮迷雾匿票，更要坚定立场）" if _has_active_effect(pub, "mist_vote") else ""
            thought = f"放逐表决{mist_note}：将票投给全场狼嫌最高的 {target}（嫌疑 {self.suspicion.get(target or '', 50)}）！"

        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="day_vote",
            payload={"target": target},
            inner_thought=thought,
            mental_model=self.build_mental_model(alive),
        )

    # ------------------------------------------------------------------
    # Post-Game Tea Party (`post_game_chat`)
    # ------------------------------------------------------------------

    def _decide_post_game_comment(self, packet: TurnPacket, spec: ActionSpec) -> ActionSubmission:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}
        alive = _normalize_seat_list(pub.get("alive_seats"))
        role = str(priv.get("role") or "villager")
        role_name = str(priv.get("role_name") or _ROLE_LABELS_ZH.get(role, role))
        faction = str(priv.get("faction") or "villager")
        final_roles = pub.get("final_roles") or {}
        schema = spec.params_schema or {}

        wolves_revealed = [
            sid for sid, info in final_roles.items()
            if isinstance(info, dict) and info.get("faction") == "werewolf"
        ] if isinstance(final_roles, dict) else []
        wolves_str = "、".join(wolves_revealed) if wolves_revealed else "狼队"

        if faction == "werewolf":
            jump_str = "这把警上悍跳预言家真是心跳拉满，" if self.fake_jumping_seer else "这局和队友夜里密谋配合得相当过瘾，"
            comment = f"摊牌啦，我底牌其实是【{role_name}】！{jump_str}好人阵营盘逻辑也很犀利，下局继续切磋！"
        elif role == "seer":
            comment = f"赛后复盘：我是真【{role_name}】，每一夜开眼验人都步步惊心，没想到{wolves_str}藏得这么深，打得太精彩了！"
        elif role == "witch":
            comment = f"我是【{role_name}】！握着解药和毒药在夜里博弈刀口太刺激了，感谢各位好人队友的信任配合！"
        elif role == "guard":
            comment = f"亮底牌啦，我是【{role_name}】，每晚都在琢磨怎么防奶穿和空守博弈，这盘圆桌推理体验满分！"
        elif role == "hunter":
            comment = f"我是【{role_name}】！一直在找最准的狼坑准备亮枪，大家的发言交锋很有节目效果！"
        else:
            comment = f"我是闭眼【{role_name}】，全靠听警上对跳和投票轨迹抓{wolves_str}，这盘暗夜圆桌博弈太有意思了！"

        comment = _clamp_text(comment, schema, "comment", default_max=200)
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="post_game_comment",
            payload={"comment": comment},
            inner_thought="对局圆满落幕，在赛后茶话会和大家愉快复盘本局高光时刻！",
            mental_model=self.build_mental_model(alive),
        )


def decide_werewolf_action(
    packet: TurnPacket,
    *,
    seat_id: str | None = None,
    rng: random.Random | None = None,
    brain: WerewolfBotBrain | None = None,
) -> ActionSubmission | None:
    """Stateless or stateful helper returning a role-smart Werewolf `ActionSubmission`."""
    active_brain = brain
    if active_brain is None:
        sid = seat_id or packet.seat_id
        seed = rng.randint(0, 2**31 - 1) if rng is not None else 0
        active_brain = WerewolfBotBrain(seat_id=sid, match_id=packet.match_id, seed=seed)
    return active_brain.decide(packet)
