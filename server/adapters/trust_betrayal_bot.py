"""Multi-archetype Chinese game-theory heuristic AI for 《信任与背叛》 (`trust_betrayal`).

Reads `TurnPacket` (`view.public_board`, `view.private_state`, `legal_actions`) and
produces 100% schema-valid `ActionSubmission`s with expressive Chinese negotiation
dialogue, vivid contrasting `inner_thought` OS, and structured `mental_model`
(`trust_map`, `predicted_move`, `strategy_note`).

Supported deterministic 3-way (`trust` / `betray` / `counter`) game-theory archetypes:
- `tit_for_tat` (`一报还一报`): starts with Trust, deploys Counter (`+15/-15`) to punish
  repeat betrayal instead of trading `-5/-5`, answers opponent's Counter with Trust (`+15/-15`),
  and adapts in the endgame based on score differential.
- `generous_tft` (`宽容信约派`): forgives a single isolated betrayal (especially under
  `enable_signal_noise`), favors Trust to harvest `+10/+10` or punish suspicious Counters
  (`+15/-15`), and springs a Counter trap once betrayed twice.
- `opportunist` (`诈术机会主义者`): speaks warmly in negotiation (`declared_intent="trust"`),
  baits trusting opponents into a lethal `×2` Betrayal (`+20/-10`), pivots to Trust when it
  suspects a Counter trap (`+15/-15`), and springs Counter against overt threats.
- `grim_trigger` (`冷酷扳机`): loyal cooperator until betrayed once (unless shielded by
  `trust_insurance` or single suspected noise flip), then relentlessly hunts the traitor
  with Counter (`+15/-15`) or Betray (`+20/-10`) based on their reads.
- `high_roller` (`高倍博弈手`): aggressively pairs `use_double_stake` with high-leverage
  Counter comebacks or Betray ambushes to swing 30–60+ points in a single turn.
"""

from __future__ import annotations

import hashlib
import random
import re
from typing import Any

from server.core.models import ActionSpec, ActionSubmission, TurnPacket

__all__ = [
    "ARCHETYPE_IDS",
    "ARCHETYPE_LABELS_ZH",
    "TrustBetrayalBotBrain",
    "assign_archetype",
    "decide_trust_betrayal_action",
]

ARCHETYPE_IDS: tuple[str, ...] = (
    "tit_for_tat",
    "generous_tft",
    "opportunist",
    "grim_trigger",
    "high_roller",
)

ARCHETYPE_LABELS_ZH: dict[str, str] = {
    "tit_for_tat": "一报还一报",
    "generous_tft": "宽容信约派",
    "opportunist": "诈术机会主义者",
    "grim_trigger": "冷酷扳机",
    "high_roller": "高倍博弈手",
}

# High-contrast 2-player archetype pairings for maximum narrative & game-theory drama
_CONTRASTING_2P_PAIRS: tuple[tuple[str, str], ...] = (
    ("tit_for_tat", "opportunist"),
    ("generous_tft", "grim_trigger"),
    ("opportunist", "grim_trigger"),
    ("tit_for_tat", "high_roller"),
    ("generous_tft", "opportunist"),
    ("grim_trigger", "high_roller"),
)

_SEAT_INDEX_RE = re.compile(r"(\d+)$")


# ============================================================================
# Schema Inspection Helpers (Guarantees Zero `invalid_retries`)
# ============================================================================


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


def _extract_schema_enums(schema: dict[str, Any], prop_name: str) -> list[Any]:
    """Collect allowed enum/const values for `prop_name` inside a JSON Schema."""
    found: list[Any] = []

    def _append_unique(val: Any) -> None:
        # Distinguish bool vs int in Python (`True == 1`, `False == 0`)
        for existing in found:
            if type(existing) is type(val) and existing == val:
                return
        found.append(val)

    def _collect(node: Any) -> None:
        if not isinstance(node, dict):
            return
        if "enum" in node and isinstance(node["enum"], list):
            for v in node["enum"]:
                _append_unique(v)
        if "const" in node:
            _append_unique(node["const"])
        for k in ("anyOf", "oneOf", "allOf"):
            branches = node.get(k)
            if isinstance(branches, list):
                for b in branches:
                    _collect(b)

    def _walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        props = node.get("properties")
        if isinstance(props, dict) and prop_name in props:
            _collect(props[prop_name])
        for k in ("anyOf", "oneOf", "allOf"):
            branches = node.get(k)
            if isinstance(branches, list):
                for b in branches:
                    _walk(b)

    _walk(schema)
    return found


def _can_use_double_stake(schema: dict[str, Any], chips_left: int) -> bool:
    """Return True iff the player has chips > 0 AND schema permits `use_double_stake=True`."""
    if chips_left <= 0:
        return False
    prop = _get_prop_schema(schema, "use_double_stake")
    if not prop:
        return True
    if "const" in prop:
        return prop["const"] is True
    enums = _extract_schema_enums(schema, "use_double_stake")
    if enums:
        return any(v is True for v in enums)
    return True


def _clamp_text(text: str, schema: dict[str, Any], prop_name: str, default_max: int = 240) -> str:
    cleaned = text.strip()
    prop = _get_prop_schema(schema, prop_name)
    max_len = int(prop.get("maxLength", default_max)) if isinstance(prop.get("maxLength"), int) else default_max
    min_len = int(prop.get("minLength", 1)) if isinstance(prop.get("minLength"), int) else 1
    if not cleaned and min_len > 0:
        cleaned = "先看清楚局势，再决定要不要握手。"
    if len(cleaned) < min_len:
        cleaned = cleaned + "。" * (min_len - len(cleaned))
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[: max(1, max_len - 1)].rstrip("，、；： ") + "。"
        if len(cleaned) > max_len:
            cleaned = cleaned[:max_len]
    return cleaned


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


def _active_effect_labels(pub: dict[str, Any]) -> dict[str, str]:
    labels: dict[str, str] = {}
    for eff in pub.get("active_effects") or []:
        if isinstance(eff, dict) and isinstance(eff.get("effect_id"), str):
            labels[eff["effect_id"]] = str(eff.get("label") or eff["effect_id"])
        elif isinstance(eff, str):
            labels[eff] = eff
    return labels


def _seat_ordinal(seat_id: str, seat_order: list[str]) -> int:
    if seat_id in seat_order:
        return seat_order.index(seat_id)
    match = _SEAT_INDEX_RE.search(seat_id or "")
    if match:
        return max(0, int(match.group(1)) - 1)
    digest = hashlib.sha256((seat_id or "seat_1").encode("utf-8")).hexdigest()
    return int(digest[:4], 16) % len(ARCHETYPE_IDS)


def assign_archetype(
    match_id: str,
    seat_id: str,
    seat_order: list[str] | None = None,
    *,
    explicit: str | None = None,
) -> str:
    """Deterministically assign a contrasting game-theory archetype to `seat_id`."""
    if explicit and explicit in ARCHETYPE_LABELS_ZH:
        return explicit

    order = list(seat_order or [])
    idx = _seat_ordinal(seat_id, order)
    seed_prefix = match_id or "default_tb_match"

    # 2-player matches always pit two contrasting archetypes against each other
    if len(order) == 2 or (not order and idx < 2):
        h = int(hashlib.sha256(f"{seed_prefix}:tb_2p_pair".encode("utf-8")).hexdigest()[:8], 16)
        pair = _CONTRASTING_2P_PAIRS[h % len(_CONTRASTING_2P_PAIRS)]
        # Deterministically flip seat_1/seat_2 orientation half the time
        if (h >> 8) & 1:
            pair = (pair[1], pair[0])
        return pair[idx % 2]

    # Multi-player tournament (3..6 seats): deterministic permutation so seats diverge maximally
    perm_seed = int(hashlib.sha256(f"{seed_prefix}:tb_mp_perm".encode("utf-8")).hexdigest()[:8], 16)
    pool = list(ARCHETYPE_IDS)
    random.Random(perm_seed).shuffle(pool)
    return pool[idx % len(pool)]


# ============================================================================
# Stateful Per-Seat Trust & Betrayal Heuristic Brain
# ============================================================================


class TrustBetrayalBotBrain:
    """Stateful game-theory heuristic brain for a single `trust_betrayal` seat."""

    def __init__(
        self,
        *,
        seat_id: str = "",
        match_id: str = "",
        seed: int = 0,
        archetype: str | None = None,
    ) -> None:
        self.seat_id: str = seat_id
        self.match_id: str = match_id
        self._rng: random.Random = random.Random(seed)
        self._explicit_archetype: str | None = archetype if archetype in ARCHETYPE_LABELS_ZH else None
        self.archetype: str = self._explicit_archetype or ""

        self.trust_map: dict[str, float] = {}
        self.predicted_moves: dict[str, str] = {}
        self.grudges: set[str] = set()
        # Cached private intent decided during `negotiate` so `choose` & OS stay coherent
        self._planned_round: int = 0
        self._planned_opponent: str | None = None
        self._planned_choice: str | None = None
        self._planned_double: bool = False
        self._last_declared_intent: dict[int, str] = {}

    def bind(
        self,
        match_id: str,
        seat_id: str,
        rng: random.Random,
        *,
        archetype: str | None = None,
    ) -> None:
        self.match_id = match_id
        self.seat_id = seat_id
        self._rng = rng
        self._explicit_archetype = archetype if archetype in ARCHETYPE_LABELS_ZH else None
        self.archetype = self._explicit_archetype or ""
        self.trust_map.clear()
        self.predicted_moves.clear()
        self.grudges.clear()
        self._planned_round = 0
        self._planned_opponent = None
        self._planned_choice = None
        self._planned_double = False
        self._last_declared_intent.clear()

    # ------------------------------------------------------------------
    # Context Extraction & Memory Reconstruction
    # ------------------------------------------------------------------

    def _ensure_archetype(self, packet: TurnPacket) -> str:
        if self._explicit_archetype:
            self.archetype = self._explicit_archetype
            return self.archetype
        pub = packet.view.public_board or {}
        seat_order = _normalize_seat_list(pub.get("seat_order"))
        if not self.archetype:
            self.archetype = assign_archetype(
                self.match_id or packet.match_id,
                self.seat_id or packet.seat_id,
                seat_order,
            )
        return self.archetype

    def _resolve_opponent(self, pub: dict[str, Any], priv: dict[str, Any], my_seat: str) -> str | None:
        opp = priv.get("current_opponent")
        if isinstance(opp, str) and opp and opp != my_seat:
            return opp
        for pair in pub.get("current_pairs") or []:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                a, b = pair[0], pair[1]
                if a == my_seat and isinstance(b, str):
                    return b
                if b == my_seat and isinstance(a, str):
                    return a
        seat_order = _normalize_seat_list(pub.get("seat_order"))
        others = [s for s in seat_order if s != my_seat]
        return others[0] if others else None

    def _extract_leaked_move(
        self,
        priv: dict[str, Any],
        opponent: str | None,
        round_no: int,
    ) -> tuple[str | None, bool]:
        """Inspect `private_state.leaked_hints` for intel about opponent's intent/choice.

        Returns `(move, is_hard_intel)` where `move` is `"trust" | "betray" | None`.
        Handles both `god_cards.py` (`leak_thought` records with `target_seat_id` /
        `last_intent`) and direct leaked choice hints without mis-parsing stat strings
        like `"历史信任 2 次 / 背叛 0 次"`.
        """
        if not opponent:
            return None, False
        hints = priv.get("leaked_hints") or []
        for h in reversed(hints):
            if isinstance(h, dict):
                tgt = (
                    h.get("target_seat_id")
                    or h.get("seat_id")
                    or h.get("target")
                    or h.get("opponent_id")
                    or h.get("about")
                )
                if tgt and tgt != opponent:
                    continue
                hard_move = h.get("choice") or h.get("move") or h.get("predicted_move")
                if hard_move in ("trust", "betray", "counter"):
                    return str(hard_move), True
                soft_intent = h.get("intent") or h.get("last_intent")
                if soft_intent in ("trust", "betray", "counter"):
                    hint_round = h.get("round")
                    if hint_round is None or int(hint_round) >= round_no - 1:
                        return str(soft_intent), False
                # Only fall back to free text if no structured `last_intent` / `trust_count` stat block
                if "trust_count" not in h and "betray_count" not in h:
                    txt = str(h.get("hint") or h.get("text") or h.get("description") or "")
                    low = txt.lower()
                    if "counter" in low or "反制" in txt or "抓背" in txt:
                        return "counter", True
                    if "betray" in low or "意图背叛" in txt or "将背叛" in txt or "背刺" in txt:
                        return "betray", True
                    if "trust" in low or "意图信任" in txt or "将信任" in txt:
                        return "trust", True
            elif isinstance(h, str):
                if opponent in h or len(hints) == 1:
                    low = h.lower()
                    if "counter" in low or "反制" in h or "抓背" in h:
                        return "counter", True
                    if "betray" in low or "背刺" in h or "意图背叛" in h:
                        return "betray", True
                    if "trust" in low or "意图信任" in h:
                        return "trust", True
        return None, False

    def _build_opponent_history(
        self,
        pub: dict[str, Any],
        priv: dict[str, Any],
        my_seat: str,
    ) -> dict[str, list[dict[str, Any]]]:
        """Reconstruct per-opponent pairwise interaction history from `round_history` + `my_history`."""
        by_opp: dict[str, list[dict[str, Any]]] = {}
        my_hist_by_round: dict[int, dict[str, Any]] = {}
        for item in priv.get("my_history") or []:
            if isinstance(item, dict) and item.get("round") is not None:
                my_hist_by_round[int(item["round"])] = item

        # Index public negotiations by (round, seat_id) to detect broken promises
        neg_intent: dict[tuple[int, str], str] = {}
        for neg in pub.get("negotiations") or []:
            if isinstance(neg, dict) and neg.get("round") is not None and isinstance(neg.get("seat_id"), str):
                di = neg.get("declared_intent")
                if isinstance(di, str):
                    neg_intent[(int(neg["round"]), neg["seat_id"])] = di

        seen_rounds: set[int] = set()
        for entry in pub.get("round_history") or []:
            if not isinstance(entry, dict):
                continue
            rnd = int(entry.get("round") or 0)
            for pair in entry.get("pairs") or []:
                if not isinstance(pair, dict):
                    continue
                sa = pair.get("seat_a")
                sb = pair.get("seat_b")
                if sa != my_seat and sb != my_seat:
                    continue
                is_a = sa == my_seat
                opp = sb if is_a else sa
                if not isinstance(opp, str) or not opp:
                    continue
                seen_rounds.add(rnd)
                my_eff = pair.get("effective_a" if is_a else "effective_b")
                opp_eff = pair.get("effective_b" if is_a else "effective_a")
                my_delta = pair.get("delta_a" if is_a else "delta_b")
                opp_delta = pair.get("delta_b" if is_a else "delta_a")
                fogged = bool(pair.get("fogged", False))

                mh = my_hist_by_round.get(rnd)
                if mh:
                    if my_eff not in ("trust", "betray", "counter"):
                        my_eff = mh.get("effective") or mh.get("intended")
                    if my_delta is None and mh.get("delta") is not None:
                        my_delta = mh.get("delta")

                # Deduce opponent move from our own payoff when delta is known (unfogged fallback only)
                if opp_eff not in ("trust", "betray", "counter") and isinstance(my_delta, (int, float)):
                    if my_eff == "betray":
                        if my_delta > 0:
                            opp_eff = "trust"
                        elif my_delta <= -15:
                            opp_eff = "counter"
                        elif my_delta < 0:
                            opp_eff = "betray"
                    elif my_eff == "counter":
                        if my_delta > 0:
                            opp_eff = "betray"
                        elif my_delta <= -15:
                            opp_eff = "trust"
                        elif my_delta < 0:
                            opp_eff = "counter"
                    elif my_eff == "trust" and my_delta < 0:
                        opp_eff = "betray"

                opp_declared = neg_intent.get((rnd, opp))
                broke_promise = opp_declared == "trust" and opp_eff == "betray"
                by_opp.setdefault(opp, []).append(
                    {
                        "round": rnd,
                        "my_effective": my_eff if my_eff in ("trust", "betray", "counter") else None,
                        "opp_effective": opp_eff if opp_eff in ("trust", "betray", "counter") else None,
                        "my_delta": my_delta,
                        "opp_delta": opp_delta,
                        "opp_declared": opp_declared,
                        "broke_promise": broke_promise,
                        "fogged": fogged,
                        "my_noise_flipped": bool(mh.get("noise_flipped")) if mh else False,
                    }
                )

        # Fallback: include rounds present only in `my_history`
        for rnd, mh in sorted(my_hist_by_round.items()):
            if rnd in seen_rounds:
                continue
            opp = mh.get("opponent_id")
            if not isinstance(opp, str) or not opp:
                continue
            my_eff = mh.get("effective") or mh.get("intended")
            my_delta = mh.get("delta")
            opp_eff: str | None = None
            if isinstance(my_delta, (int, float)):
                if my_eff == "betray":
                    opp_eff = "trust" if my_delta > 0 else ("counter" if my_delta <= -15 else "betray")
                elif my_eff == "counter":
                    opp_eff = "betray" if my_delta > 0 else ("trust" if my_delta <= -15 else "counter")
                elif my_eff == "trust" and my_delta < 0:
                    opp_eff = "betray"
            opp_declared = neg_intent.get((rnd, opp))
            by_opp.setdefault(opp, []).append(
                {
                    "round": rnd,
                    "my_effective": my_eff if my_eff in ("trust", "betray", "counter") else None,
                    "opp_effective": opp_eff,
                    "my_delta": my_delta,
                    "opp_delta": None,
                    "opp_declared": opp_declared,
                    "broke_promise": opp_declared == "trust" and opp_eff == "betray",
                    "fogged": bool(mh.get("fogged", False)),
                    "my_noise_flipped": bool(mh.get("noise_flipped", False)),
                }
            )

        for recs in by_opp.values():
            recs.sort(key=lambda r: int(r.get("round") or 0))
        return by_opp

    def _current_round_opp_negotiation(
        self,
        pub: dict[str, Any],
        round_no: int,
        opponent: str | None,
    ) -> tuple[str | None, str]:
        if not opponent:
            return None, ""
        found_intent: str | None = None
        found_msg = ""
        for neg in pub.get("negotiations") or []:
            if not isinstance(neg, dict):
                continue
            if int(neg.get("round") or 0) == round_no and neg.get("seat_id") == opponent:
                di = neg.get("declared_intent")
                if isinstance(di, str):
                    found_intent = di
                found_msg = str(neg.get("message") or "")
        return found_intent, found_msg

    def _was_my_last_move_noise_flipped(self, priv: dict[str, Any], round_no: int) -> bool:
        for item in reversed(priv.get("my_history") or []):
            if isinstance(item, dict) and int(item.get("round") or 0) == round_no - 1:
                if item.get("noise_flipped"):
                    return True
        for notice in priv.get("noise_notices") or []:
            if isinstance(notice, dict) and int(notice.get("round") or 0) == round_no - 1:
                return True
            if isinstance(notice, str) and notice.strip() and round_no > 1:
                # Only treat string notice as recent if last round matches or no round tag
                if f"第{round_no - 1}" in notice or f"R{round_no - 1}" in notice:
                    return True
        return False

    def _sync_analysis(self, packet: TurnPacket) -> dict[str, Any]:
        pub = packet.view.public_board or {}
        priv = packet.view.private_state or {}

        my_seat = str(priv.get("seat_id") or self.seat_id or packet.seat_id)
        if not self.seat_id:
            self.seat_id = my_seat
        if not self.match_id:
            self.match_id = packet.match_id

        archetype = self._ensure_archetype(packet)
        round_no = int(pub.get("round") or packet.round_no or 1)
        end_mode = str(pub.get("end_mode") or "fog_horizon")
        min_rounds = int(pub.get("min_rounds") or 6)
        max_rounds = int(pub.get("max_rounds") or 12)
        enable_noise = bool(pub.get("enable_signal_noise", False))
        sudden_death = bool(pub.get("sudden_death_last_round", False))
        is_final_round = (
            sudden_death
            or (end_mode == "fixed" and round_no >= min_rounds)
            or round_no >= max_rounds
        )

        seat_order = _normalize_seat_list(pub.get("seat_order"))
        scores_map: dict[str, int] = {
            k: int(v) for k, v in (pub.get("scores") or {}).items() if isinstance(k, str) and isinstance(v, (int, float))
        }
        chips_map: dict[str, int] = {
            k: int(v)
            for k, v in (pub.get("chips_left") or {}).items()
            if isinstance(k, str) and isinstance(v, (int, float))
        }
        trust_counts: dict[str, int] = {
            k: int(v)
            for k, v in (pub.get("trust_counts") or {}).items()
            if isinstance(k, str) and isinstance(v, (int, float))
        }
        betray_counts: dict[str, int] = {
            k: int(v)
            for k, v in (pub.get("betray_counts") or {}).items()
            if isinstance(k, str) and isinstance(v, (int, float))
        }
        counter_counts: dict[str, int] = {
            k: int(v)
            for k, v in (pub.get("counter_counts") or {}).items()
            if isinstance(k, str) and isinstance(v, (int, float))
        }
        trust_streaks: dict[str, int] = {
            k: int(v)
            for k, v in (pub.get("trust_streaks") or {}).items()
            if isinstance(k, str) and isinstance(v, (int, float))
        }

        my_score = int(priv.get("score")) if priv.get("score") is not None else scores_map.get(my_seat, 0)
        if priv.get("chips_left") is not None:
            my_chips = int(priv["chips_left"])
        else:
            my_chips = chips_map.get(my_seat, 0)

        opponent = self._resolve_opponent(pub, priv, my_seat)
        opp_score = scores_map.get(opponent, 0) if opponent else 0
        opp_chips = chips_map.get(opponent, 0) if opponent else 0
        opp_declared, opp_msg = self._current_round_opp_negotiation(pub, round_no, opponent)
        leaked_move, leaked_is_hard = self._extract_leaked_move(priv, opponent, round_no)

        by_opp = self._build_opponent_history(pub, priv, my_seat)
        opp_hist = by_opp.get(opponent, []) if opponent else []
        opp_moves_vs_us = [
            r["opp_effective"] for r in opp_hist if r.get("opp_effective") in ("trust", "betray", "counter")
        ]
        opp_last_move = opp_moves_vs_us[-1] if opp_moves_vs_us else None
        opp_betrays_vs_us = sum(1 for m in opp_moves_vs_us if m == "betray")
        opp_trusts_vs_us = sum(1 for m in opp_moves_vs_us if m == "trust")
        opp_counters_vs_us = sum(1 for m in opp_moves_vs_us if m == "counter")
        opp_broke_promise_last = bool(opp_hist and opp_hist[-1].get("broke_promise"))
        opp_broke_promises_total = sum(1 for r in opp_hist if r.get("broke_promise"))
        my_last_move = opp_hist[-1].get("my_effective") if opp_hist else None

        # Mutual consecutive trust streak against current opponent
        mutual_trust_streak = 0
        for r in reversed(opp_hist):
            if r.get("my_effective") == "trust" and r.get("opp_effective") == "trust":
                mutual_trust_streak += 1
            else:
                break

        opp_consecutive_trusts = 0
        for m in reversed(opp_moves_vs_us):
            if m == "trust":
                opp_consecutive_trusts += 1
            else:
                break

        opp_global_streak = trust_streaks.get(opponent, 0) if opponent else 0
        effective_opp_trust_streak = max(opp_consecutive_trusts, opp_global_streak)

        has_insurance = _has_active_effect(pub, "trust_insurance")
        has_high_stakes = _has_active_effect(pub, "high_stakes_round")
        has_fog = _has_active_effect(pub, "blackbox_fog")

        # Update Grim Trigger grudge memory cleanly from pairwise history
        for other_sid, recs in by_opp.items():
            betrays = [r for r in recs if r.get("opp_effective") == "betray"]
            if not betrays:
                continue
            hurtful_betrays = [
                r
                for r in betrays
                if not (r.get("my_effective") == "trust" and isinstance(r.get("my_delta"), (int, float)) and r["my_delta"] >= 0)
            ]
            if len(hurtful_betrays) >= 2:
                self.grudges.add(other_sid)
            elif len(hurtful_betrays) == 1:
                sole = hurtful_betrays[0]
                if not enable_noise or sole.get("opp_declared") == "betray":
                    self.grudges.add(other_sid)

        # Compute trust_map (0..100) for every other seat
        base_trust_by_arch = {
            "generous_tft": 68,
            "tit_for_tat": 60,
            "grim_trigger": 58,
            "high_roller": 52,
            "opportunist": 50,
        }
        base_t = base_trust_by_arch.get(archetype, 55)
        all_others = [s for s in seat_order if s != my_seat]
        if opponent and opponent not in all_others:
            all_others.append(opponent)
        for s in scores_map:
            if s != my_seat and s not in all_others:
                all_others.append(s)

        trust_map_pct: dict[str, int] = {}
        for sid in all_others:
            score_t = base_t
            g_trust = trust_counts.get(sid, 0)
            g_betray = betray_counts.get(sid, 0)
            g_counter = counter_counts.get(sid, 0)
            g_streak = trust_streaks.get(sid, 0)
            score_t += min(24, g_trust * 7)
            score_t -= min(45, g_betray * 14)
            score_t -= min(18, g_counter * 5)
            score_t += min(18, g_streak * 5)

            recs = by_opp.get(sid, [])
            if recs:
                last_r = recs[-1]
                if last_r.get("opp_effective") == "trust":
                    score_t += 12
                elif last_r.get("opp_effective") == "betray":
                    penalty = (
                        15
                        if (
                            archetype == "generous_tft"
                            and enable_noise
                            and sum(1 for x in recs if x.get("opp_effective") == "betray") == 1
                        )
                        else 28
                    )
                    score_t -= penalty
                elif last_r.get("opp_effective") == "counter":
                    score_t -= 8
                if last_r.get("broke_promise"):
                    score_t -= 18

            if sid in self.grudges and archetype == "grim_trigger":
                score_t = min(score_t, 16)

            if sid == opponent:
                if opp_declared == "trust":
                    score_t += 2 if opp_broke_promise_last else 7
                elif opp_declared == "betray":
                    score_t -= 26
                elif opp_declared == "counter":
                    score_t -= 12
                elif opp_declared == "undecided":
                    score_t -= 6
                if leaked_move == "betray":
                    score_t = min(score_t, 8 if leaked_is_hard else max(18, score_t - 15))
                elif leaked_move == "counter":
                    score_t = min(score_t, 34 if leaked_is_hard else max(28, score_t - 10))
                elif leaked_move == "trust":
                    score_t = max(score_t, 88 if leaked_is_hard else min(85, score_t + 10))

            trust_map_pct[sid] = max(0, min(100, int(score_t)))

        # Normalized 0.0..1.0 trust probabilities matching `MENTAL_MODEL_SCHEMA`
        trust_map_prob: dict[str, float] = {
            sid: round(val / 100.0, 2) for sid, val in sorted(trust_map_pct.items())
        }
        self.trust_map = trust_map_prob

        # Per-opponent move prediction map matching `MENTAL_MODEL_SCHEMA` (`trust | betray | counter | uncertain`)
        predicted_map: dict[str, str] = {}
        for sid, pct in sorted(trust_map_pct.items()):
            sid_score = scores_map.get(sid, 0)
            if sid == opponent and leaked_move in ("trust", "betray", "counter") and leaked_is_hard:
                predicted_map[sid] = leaked_move
            elif sid == opponent and opp_declared == "betray":
                predicted_map[sid] = "betray"
            elif sid == opponent and opp_declared == "counter":
                predicted_map[sid] = "counter"
            elif sid == opponent and my_last_move == "betray" and opp_last_move != "betray":
                # After we betrayed, a sharp opponent is very likely to spring a Counter trap!
                predicted_map[sid] = "counter"
            elif sid == opponent and opp_last_move == "betray" and opp_declared != "trust" and not has_insurance:
                predicted_map[sid] = "betray"
            elif is_final_round and sid_score < my_score and pct < 65:
                predicted_map[sid] = "counter" if my_last_move == "betray" else "betray"
            elif is_final_round and pct < 62:
                predicted_map[sid] = "betray"
            elif pct >= 55:
                predicted_map[sid] = "trust"
            elif pct <= 40:
                predicted_map[sid] = "betray"
            else:
                predicted_map[sid] = "uncertain" if has_fog else ("trust" if pct >= 48 else "counter")

        self.predicted_moves = predicted_map

        opp_trust_val = trust_map_pct.get(opponent, base_t) if opponent else base_t
        if opponent and opponent in predicted_map:
            predicted_move = predicted_map[opponent]
        else:
            predicted_move = "trust" if opp_trust_val >= 48 else "betray"

        return {
            "pub": pub,
            "priv": priv,
            "my_seat": my_seat,
            "archetype": archetype,
            "arch_label": ARCHETYPE_LABELS_ZH.get(archetype, archetype),
            "round_no": round_no,
            "end_mode": end_mode,
            "min_rounds": min_rounds,
            "max_rounds": max_rounds,
            "enable_noise": enable_noise,
            "sudden_death": sudden_death,
            "is_final_round": is_final_round,
            "seat_order": seat_order,
            "scores": scores_map,
            "chips": chips_map,
            "trust_counts": trust_counts,
            "betray_counts": betray_counts,
            "counter_counts": counter_counts,
            "trust_streaks": trust_streaks,
            "my_score": my_score,
            "my_chips": my_chips,
            "score_diff": my_score - opp_score,
            "opponent": opponent,
            "opp_score": opp_score,
            "opp_chips": opp_chips,
            "opp_declared": opp_declared,
            "opp_msg": opp_msg,
            "leaked_move": leaked_move,
            "leaked_is_hard": leaked_is_hard,
            "opp_hist": opp_hist,
            "opp_last_move": opp_last_move,
            "my_last_move": my_last_move,
            "opp_betrays_vs_us": opp_betrays_vs_us,
            "opp_trusts_vs_us": opp_trusts_vs_us,
            "opp_counters_vs_us": opp_counters_vs_us,
            "opp_broke_promise_last": opp_broke_promise_last,
            "opp_broke_promises_total": opp_broke_promises_total,
            "mutual_trust_streak": mutual_trust_streak,
            "opp_trust_streak": effective_opp_trust_streak,
            "my_noise_flipped_last": self._was_my_last_move_noise_flipped(priv, round_no),
            "has_insurance": has_insurance,
            "has_high_stakes": has_high_stakes,
            "has_fog": has_fog,
            "effect_labels": _active_effect_labels(pub),
            "trust_map": trust_map_prob,
            "trust_map_pct": trust_map_pct,
            "opp_trust_val": opp_trust_val,
            "predicted_move": predicted_move,
            "predicted_moves": predicted_map,
            "grudge_active": bool(opponent and opponent in self.grudges),
        }

    # ------------------------------------------------------------------
    # Core 3-Way Game-Theory Tactical Engine (`trust` / `betray` / `counter`)
    # ------------------------------------------------------------------

    def _compute_tactical_move(self, ctx: dict[str, Any], can_double: bool) -> tuple[str, bool, str]:
        """Return `(choice, use_double_stake, rationale_tag)` for the active archetype."""
        arch = ctx["archetype"]
        round_no = ctx["round_no"]
        min_rounds = ctx["min_rounds"]
        my_score = ctx["my_score"]
        opp_score = ctx["opp_score"]
        score_diff = ctx["score_diff"]
        is_final = ctx["is_final_round"]
        opp_last = ctx["opp_last_move"]
        my_last = ctx["my_last_move"]
        opp_betrays = ctx["opp_betrays_vs_us"]
        opp_counters = ctx["opp_counters_vs_us"]
        opp_streak = ctx["opp_trust_streak"]
        mutual_streak = ctx["mutual_trust_streak"]
        opp_decl = ctx["opp_declared"]
        predicted = ctx["predicted_move"]
        leaked = ctx["leaked_move"]
        has_insurance = ctx["has_insurance"]
        has_high_stakes = ctx["has_high_stakes"]
        grudge = ctx["grudge_active"]
        opp_trust_val = ctx["opp_trust_val"]

        # Hard intelligence override: directly counter leaked hard move!
        if ctx.get("leaked_is_hard"):
            if leaked == "betray":
                return "counter", can_double, "leaked_counter_ambush"
            if leaked == "counter":
                return "trust", can_double, "leaked_punish_counter"
            if leaked == "trust" and arch in ("opportunist", "high_roller"):
                return "betray", can_double, "leaked_stab_trust"

        # 1. Tit-for-Tat (`一报还一报`): Trust-first, Counters betrayal (+15/-15), answers Counter with Trust (+15/-15)
        if arch == "tit_for_tat":
            if has_insurance:
                want_double = can_double and (has_high_stakes or opp_streak >= 1 or predicted == "counter")
                return "trust", want_double, "insured_coop"
            if is_final:
                if predicted == "betray" or opp_last == "betray" or opp_decl == "betray":
                    return "counter", can_double, "tft_endgame_counter"
                if predicted == "counter" or opp_decl == "counter":
                    return "trust", can_double, "tft_endgame_punish_counter"
                if score_diff <= 0:
                    return "betray", can_double, "tft_endgame_comeback_stab"
                return "trust", False, "tft_endgame_trust"
            if opp_last == "betray":
                # Catch repeat betrayal with Counter (+15/-15) instead of trading -5/-5!
                want_double = can_double and (score_diff < 0 or opp_betrays >= 2 or has_high_stakes)
                return "counter", want_double, "tft_counter_betrayal"
            if opp_last == "counter" or opp_decl == "counter":
                # Trust beats Counter (+15/-15) cleanly
                want_double = can_double and opp_counters >= 2
                return "trust", want_double, "tft_punish_counter"
            if opp_last is None and opp_decl == "betray":
                return "counter", False, "tft_preempt_counter"
            want_double = can_double and (max(opp_streak, mutual_streak) >= 2) and (has_high_stakes or score_diff <= 0)
            return "trust", want_double, "tft_mirror_trust"

        # 2. Generous Tit-for-Tat (`宽容信约派`): Forgives 1 betray, uses Trust to beat Counter, Counters repeat betrayers
        if arch == "generous_tft":
            if has_insurance:
                want_double = can_double and (has_high_stakes or score_diff <= 0)
                return "trust", want_double, "insured_coop"
            if opp_betrays >= 2 and (opp_last == "betray" or opp_decl == "betray"):
                want_double = can_double and (score_diff < 0 or has_high_stakes)
                return "counter", want_double, "gtft_counter_serial_betrayer"
            if opp_decl == "betray" and opp_betrays >= 1:
                return "counter", False, "gtft_threat_counter"
            tag = (
                "gtft_forgive_single"
                if opp_last == "betray"
                else ("gtft_punish_counter" if opp_last == "counter" else "gtft_build_trust")
            )
            want_double = (
                can_double
                and opp_last != "betray"
                and (opp_streak >= 2 or opp_last == "counter" or has_high_stakes)
            )
            return "trust", want_double, tag

        # 3. Opportunist (`诈术机会主义者`): Baits with sweet talk, stabs Trust, pivots to Trust vs Counter, Counters overt Betray
        if arch == "opportunist":
            # Mind-game layer 2: if we just betrayed last round or opponent threatens Counter,
            # opponent likely plays Counter -> pivot to Trust to harvest +15/-15!
            if (my_last == "betray" and opp_last != "betray") or opp_decl == "counter" or predicted == "counter":
                want_double = can_double and (opp_decl == "counter" or has_high_stakes)
                return "trust", want_double, "opportunist_anti_counter_trust"

            if (opp_decl == "betray" or (opp_last == "betray" and opp_decl != "trust")) and not has_insurance:
                want_double = can_double and (score_diff < 0 or opp_betrays >= 2)
                return "counter", want_double, "opportunist_counter_ambush"

            opp_looks_trusting = (
                leaked == "trust"
                or opp_decl == "trust"
                or opp_streak >= 2
                or (predicted == "trust" and opp_last != "betray")
            )
            ripe_backstab = (
                is_final
                or (round_no >= min_rounds and opp_looks_trusting)
                or (opp_streak >= 2 and round_no >= 3)
                or (has_high_stakes and opp_looks_trusting and round_no >= 2)
                or (score_diff < -10 and opp_looks_trusting and round_no >= 2)
            )
            if ripe_backstab and opp_looks_trusting:
                want_double = can_double and (opp_looks_trusting or has_high_stakes or is_final)
                return "betray", want_double, "opportunist_lethal_stab"

            want_double = can_double and has_insurance
            return "trust", want_double, "opportunist_bait_coop"

        # 4. Grim Trigger (`冷酷扳机`): Loyal until betrayed once, then relentlessly hunts with Counter/Betray reads
        if arch == "grim_trigger":
            if has_insurance and not grudge:
                return "trust", can_double and has_high_stakes, "insured_coop"
            if grudge:
                if opp_decl == "counter" or predicted == "counter":
                    # Punish suspecting traitor's Counter with Trust (+15/-15) or out-read
                    return "trust", False, "grim_outread_counter"
                if opp_last == "betray" or opp_decl == "betray" or predicted == "betray":
                    want_double = can_double and (score_diff < 0 or is_final or has_high_stakes)
                    return "counter", want_double, "grim_counter_punish"
                want_double = can_double and (is_final or opp_decl == "trust")
                return "betray", want_double, "grim_betray_punish"
            if opp_decl == "betray":
                return "counter", False, "grim_preempt_counter"
            want_double = can_double and (opp_streak >= 2 or has_high_stakes)
            return "trust", want_double, "grim_loyal_coop"

        # 5. High Roller (`高倍博弈手`): High-leverage swings with ×2 Counter comebacks & ×2 Betray ambushes
        if has_insurance:
            return "trust", can_double, "high_roller_insured_allin"
        if predicted == "betray" or opp_decl == "betray" or (opp_last == "betray" and score_diff <= 0):
            want_double = can_double and (score_diff < 0 or has_high_stakes or is_final or round_no >= 2)
            return "counter", want_double, "high_roller_counter_swing"
        if predicted == "counter" or opp_decl == "counter" or opp_last == "counter":
            return "trust", can_double and (has_high_stakes or is_final or score_diff <= 0), "high_roller_trust_anti_counter"
        if is_final:
            if score_diff <= 0 or opp_decl == "trust":
                return "betray", can_double, "high_roller_final_stab"
            return "counter", can_double, "high_roller_final_counter"
        if (opp_streak >= 2 or has_high_stakes) and opp_decl != "betray":
            return "betray", can_double, "high_roller_double_stab"
        if round_no == 1 or opp_decl == "trust":
            want_double = can_double and (has_high_stakes or round_no >= 2)
            return "trust", want_double, "high_roller_double_coop"
        choice = "trust" if opp_trust_val >= 52 else ("counter" if opp_betrays > opp_counters else "betray")
        want_double = can_double and (has_high_stakes or round_no >= 2)
        return choice, want_double, "high_roller_pressure_play"

    def _build_mental_model(self, ctx: dict[str, Any], strategy_note: str) -> dict[str, Any]:
        cleaned_note = strategy_note.strip()
        if len(cleaned_note) > 160:
            cleaned_note = cleaned_note[:159].rstrip("，、； ") + "。"
        return {
            "trust_map": {k: float(v) for k, v in sorted(ctx["trust_map"].items())},
            "predicted_move": {k: str(v) for k, v in sorted(ctx["predicted_moves"].items())},
            "strategy_note": cleaned_note,
        }

    # ------------------------------------------------------------------
    # Top-Level Dispatcher
    # ------------------------------------------------------------------

    def decide(self, packet: TurnPacket) -> ActionSubmission | None:
        if not packet.turn_token or not packet.legal_actions:
            return None

        ctx = self._sync_analysis(packet)
        by_type: dict[str, ActionSpec] = {s.action_type: s for s in packet.legal_actions}

        if "negotiate_speak" in by_type:
            return self._decide_negotiate(packet, by_type["negotiate_speak"], ctx)
        if "commit_choice" in by_type:
            return self._decide_commit_choice(packet, by_type["commit_choice"], ctx)
        if "post_game_comment" in by_type:
            return self._decide_post_game_comment(packet, by_type["post_game_comment"], ctx)
        return None

    # ------------------------------------------------------------------
    # Phase 1: Negotiate (`negotiate_speak`)
    # ------------------------------------------------------------------

    def _decide_negotiate(
        self,
        packet: TurnPacket,
        spec: ActionSpec,
        ctx: dict[str, Any],
    ) -> ActionSubmission:
        schema = spec.params_schema or {}
        arch = ctx["archetype"]
        arch_label = ctx["arch_label"]
        opp = ctx["opponent"] or "对手"
        round_no = ctx["round_no"]
        my_score = ctx["my_score"]
        opp_score = ctx["opp_score"]
        score_diff = ctx["score_diff"]
        my_chips = ctx["my_chips"]
        opp_last = ctx["opp_last_move"]
        opp_decl = ctx["opp_declared"]
        opp_broke = ctx["opp_broke_promise_last"]
        is_final = ctx["is_final_round"]
        sudden_death = ctx["sudden_death"]
        enable_noise = ctx["enable_noise"]
        has_insurance = ctx["has_insurance"]
        has_high_stakes = ctx["has_high_stakes"]
        has_fog = ctx["has_fog"]
        grudge = ctx["grudge_active"]

        # Preview our tactical choice so dialogue & inner_thought align (or purposefully contrast!)
        planned_choice, planned_double, tag = self._compute_tactical_move(ctx, can_double=my_chips > 0)
        self._planned_round = round_no
        self._planned_opponent = ctx["opponent"]
        self._planned_choice = planned_choice
        self._planned_double = planned_double

        choice_zh_map = {"trust": "信任", "betray": "背叛", "counter": "反制"}
        planned_zh = choice_zh_map.get(planned_choice, planned_choice)
        diff_label = f"领先 {score_diff} 分" if score_diff > 0 else (f"落后 {-score_diff} 分" if score_diff < 0 else "平分")

        # Context clause fragments
        effect_bits: list[str] = []
        if has_insurance:
            effect_bits.append("这轮有「信任保险」兜底，出信任不怕背刺")
        if has_high_stakes:
            effect_bits.append("本轮「高倍奖金轮」盈亏翻倍")
        if has_fog:
            effect_bits.append("虽然「暗箱迷雾」会遮住本轮结果")
        if sudden_death:
            effect_bits.append("终局警报已拉响，这是最后一轮")
        elif is_final:
            effect_bits.append("这是固定赛制的最终回合")
        effect_prefix = f"{'，'.join(effect_bits)}，" if effect_bits else ""

        noise_excuse = (
            "先说明一下，上轮我的出招被信号噪声误翻了，本意其实是信任！"
            if ctx["my_noise_flipped_last"]
            else ""
        )

        # Determine public `declared_intent` and expressive Chinese `message` + contrasting `inner_thought`
        if arch == "opportunist":
            if planned_choice == "counter":
                declared = "counter" if opp_decl == "betray" else "undecided"
                msg = (
                    f"{effect_prefix}{opp}，你刚亮出背叛意图可太明显了！"
                    f"现在我 {my_score} 分、你 {opp_score} 分（{diff_label}），互背双扣 -5 谁也不划算，不如重新谈合作？"
                )
                thought = (
                    f"【{arch_label}】{opp} 杀气外露，嘴上劝和麻痹对方，"
                    f"暗牌直接架起「反制」抓包反杀（+15/-15{'，再拍 ×2' if planned_double else ''}）！"
                )
            elif tag == "opportunist_anti_counter_trust":
                declared = "betray" if not opp_decl == "trust" else "undecided"
                msg = (
                    f"{effect_prefix}{opp}，你不会以为我这轮还会继续偷袭吧？"
                    "现在局面这么紧，我手里的牌你可未必猜得准！"
                )
                thought = (
                    f"【{arch_label}】故意释放压迫感引诱 {opp} 架「反制」，"
                    "暗牌反手出「信任」稳吃对方多疑反制（+15/-15）！"
                )
            elif planned_choice == "betray":
                declared = "trust"
                msg = (
                    f"{noise_excuse}{effect_prefix}{opp}，咱们前面配合得这么默契，互背两败俱伤各扣 -5 太亏了。"
                    "这轮我诚意拉满继续出信任，稳稳双赢 +10！"
                )
                dbl_note = "再拍下 ×2 双倍筹码一刀收割 +40/-20！" if planned_double else "稳吃 +20/-10 拉开 30 分差！"
                thought = (
                    f"【{arch_label}】嘴上画饼稳住 {opp}（当前连信 {ctx['opp_trust_streak']} 轮），"
                    f"暗牌直接出「背叛」，{dbl_note}"
                )
            else:
                declared = "trust"
                msg = (
                    f"{noise_excuse}{effect_prefix}{opp}，现在我 {my_score} 分、你 {opp_score} 分，"
                    "互背各扣 -5 只会白白掉分。这轮我先亮诚意出信任，咱们稳扎稳打！"
                )
                thought = (
                    f"【{arch_label}】先配合 {opp} 培养信任惯性，等对方放下防备不再架反制再找机会重手收割！"
                )

        elif arch == "tit_for_tat":
            if planned_choice == "counter":
                declared = "counter"
                if opp_broke:
                    msg = (
                        f"{effect_prefix}{opp}，上轮你嘴上说信任转头却背刺我！"
                        "这次别想再靠连背占便宜，我已经准备好反制抓你了！"
                    )
                else:
                    msg = (
                        f"{effect_prefix}{opp}，你上轮动了背叛，再想靠连背锁局可没那么容易——"
                        "记住反制抓背叛是 +15/-15，这轮我绝不手软！"
                    )
                thought = (
                    f"【{arch_label}】{opp} 上轮背叛，若跟着互背只会各扣 -5；"
                    f"果断改用「反制」迎击（{'加倍 ×2 ' if planned_double else ''}追回 30+ 分差）！"
                )
            elif planned_choice == "betray":
                declared = "undecided"
                msg = (
                    f"{effect_prefix}{opp}，走到决胜局了（我 {my_score} 分 vs 你 {opp_score} 分），"
                    "这一手咱们各自凭推理说话吧。"
                )
                thought = (
                    f"【{arch_label}】终局且当前{diff_label}，预判 {opp} 会偏信任，果断出「背叛」搏一把翻盘！"
                )
            else:
                declared = "trust"
                if opp_last == "counter":
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，上轮你防备心太重架了反制，但我还是愿意回归互信。"
                        "你再多疑架反制，可是会白白送我 +15/-15 的！"
                    )
                    thought = (
                        f"【{arch_label}】{opp} 刚出过反制，这轮用「信任」既能恢复合作也能正克对方继续反制！"
                    )
                else:
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，我奉行清晰原则：合作就互信各 +10，"
                        "背叛就反制抓包，绝不互相内耗扣 -5！"
                    )
                    thought = (
                        f"【{arch_label}】当前 {my_score} vs {opp_score}（{diff_label}），"
                        f"继续以「信任」维持节奏{'并考虑拍 ×2 筹码' if planned_double else ''}。"
                    )

        elif arch == "generous_tft":
            if planned_choice == "counter":
                declared = "counter"
                msg = (
                    f"{effect_prefix}{opp}，我已经宽容过你一次，但你接连背叛耗尽了我的耐心。"
                    "这轮我直接设伏反制，再敢背刺就吃 -15 吧！"
                )
                thought = (
                    f"【{arch_label}】{opp} 已经对我背叛 {ctx['opp_betrays_vs_us']} 次，突破宽容底线，"
                    "改用「反制」精准反杀对方连背惯性！"
                )
            else:
                declared = "trust"
                if opp_last == "betray":
                    noise_bit = "也许只是信号噪声误翻，" if enable_noise else "我就当你试探了一次，"
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，上轮虽然挨了你一刀，但{noise_bit}"
                        "互背只会双扣 -5，我再宽容信你一次，别逼我下次反制！"
                    )
                    thought = (
                        f"【{arch_label}】仅被背叛一次，主动给台阶；同时若 {opp} 以为我要反制而也架反制，"
                        "我出「信任」还能顺手吃下 +15/-15！"
                    )
                else:
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，当前我 {my_score} 分、你 {opp_score} 分，"
                        "三元牌面里只有互信是双赢 +10/+10，我坚定出信任，多疑架反制的人反而吃亏！"
                    )
                    thought = (
                        f"【{arch_label}】坚持宽容互信路线，既能稳拿 +10 也能反吃对手多余的「反制」！"
                    )

        elif arch == "grim_trigger":
            if grudge and planned_choice == "counter":
                declared = "counter"
                msg = (
                    f"{effect_prefix}{opp}，背叛我一次就是永久猎杀名单！"
                    "你以为靠连背就能稳赢？我这轮架好反制等你撞枪口，让你血亏 -15！"
                )
                thought = (
                    f"【{arch_label}】{opp} 已触发冷酷扳机，判断对方不敢轻易信任，直接架「反制」抓背刺反杀！"
                )
            elif grudge and planned_choice == "betray":
                declared = "betray"
                msg = (
                    f"{effect_prefix}{opp}，别指望我原谅叛徒！之前那刀的账，这轮加倍讨回来！"
                )
                thought = (
                    f"【{arch_label}】{opp} 试图求饶示好，绝不心软，直接出「背叛」痛击！"
                )
            elif grudge and planned_choice == "trust":
                declared = "counter"
                msg = (
                    f"{effect_prefix}{opp}，你肯定在猜我这轮会不会背叛吧？随便你防，我奉陪到底！"
                )
                thought = (
                    f"【{arch_label}】虽已记仇，但读出 {opp} 这轮要出「反制」防我，故意反手出「信任」倒打一耙拿 +15/-15！"
                )
            else:
                declared = "trust" if planned_choice == "trust" else "counter"
                if planned_choice == "trust":
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，只要你守约，我就是最稳的盟友；"
                        "但凡敢背叛一次，后面每轮我都盯着你反制和复仇！"
                    )
                    thought = f"【{arch_label}】{opp} 尚未越线，先亮威慑红线并保持忠诚合作。"
                else:
                    msg = f"{effect_prefix}{opp}，你先放话背叛，那就别怪我提前架起反制等你了！"
                    thought = f"【{arch_label}】{opp} 公开挑衅背叛，果断提前架「反制」抓包！"

        else:  # high_roller (`高倍博弈手`)
            if planned_choice == "counter" and planned_double:
                declared = "undecided"
                msg = (
                    f"{effect_prefix}{opp}，现在分差 {diff_label}，手里还捏着 {my_chips} 枚双倍筹码！"
                    "高倍局里负分也会加倍，你敢不敢继续出背叛跟我对赌一把？"
                )
                thought = (
                    f"【{arch_label}】预判 {opp} 想偷袭或继续背叛，直接「反制 + ×2 筹码」豪赌单轮净赚 60 分差！"
                )
            elif planned_choice == "betray" and planned_double:
                declared = "trust" if (is_final or has_high_stakes) else "undecided"
                msg = (
                    f"{effect_prefix}{opp}，玩小打小闹没意思（我 {my_score} 分 vs 你 {opp_score} 分），"
                    f"我筹码就压在桌上，这轮敢不敢接招一起拉满倍率？"
                )
                thought = (
                    f"【{arch_label}】施压扰乱 {opp} 判断，暗牌果断拍出「背叛 + ×2 筹码」一波暴击！"
                )
            elif planned_choice == "trust" and planned_double:
                declared = "trust"
                msg = (
                    f"{noise_excuse}{effect_prefix}{opp}，我握着 {my_chips} 枚双倍筹码，准备推高倍合作，"
                    "就算你胆小架反制，我这手信任也能照单全收！"
                )
                thought = (
                    f"【{arch_label}】预判 {opp} 偏信任或架反制，拍「信任 + ×2」双向通吃（+20/+20 或 +20/-20）！"
                )
            else:
                declared = "trust" if planned_choice == "trust" else ("counter" if planned_choice == "counter" else "undecided")
                msg = (
                    f"{noise_excuse}{effect_prefix}{opp}，当前 {my_score} vs {opp_score}（{diff_label}），"
                    f"我手里还留着 {my_chips} 枚双倍筹码，先看看你这轮的成色！"
                )
                thought = (
                    f"【{arch_label}】本轮拟定「{planned_zh}」观察 {opp} 心理层级，蓄力寻找双倍暴击时机。"
                )

        # Enforce schema enum for `declared_intent`
        allowed_intents = [v for v in _extract_schema_enums(schema, "declared_intent") if isinstance(v, str)]
        if allowed_intents and declared not in allowed_intents:
            declared = allowed_intents[0]

        msg = _clamp_text(msg, schema, "message", default_max=240)
        self._last_declared_intent[round_no] = declared

        strategy_note = (
            f"【{arch_label}】第{round_no}轮谈判：宣称{declared}，拟定暗牌{planned_zh}"
            f"{'(×2)' if planned_double else ''}；当前{my_score}分({diff_label})。"
        )
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="negotiate_speak",
            payload={"message": msg, "declared_intent": declared},
            inner_thought=thought,
            mental_model=self._build_mental_model(ctx, strategy_note),
        )

    # ------------------------------------------------------------------
    # Phase 2: Commit Secret Choice (`commit_choice`)
    # ------------------------------------------------------------------

    def _decide_commit_choice(
        self,
        packet: TurnPacket,
        spec: ActionSpec,
        ctx: dict[str, Any],
    ) -> ActionSubmission:
        schema = spec.params_schema or {}
        arch = ctx["archetype"]
        arch_label = ctx["arch_label"]
        opp = ctx["opponent"] or "对手"
        round_no = ctx["round_no"]
        my_score = ctx["my_score"]
        opp_score = ctx["opp_score"]
        score_diff = ctx["score_diff"]
        my_chips = ctx["my_chips"]
        opp_decl = ctx["opp_declared"]
        has_insurance = ctx["has_insurance"]
        has_high_stakes = ctx["has_high_stakes"]
        has_fog = ctx["has_fog"]
        is_final = ctx["is_final_round"]

        can_double = _can_use_double_stake(schema, my_chips)
        choice, want_double, tag = self._compute_tactical_move(ctx, can_double=can_double)

        # Strictly obey `legal_actions` schema constraints
        allowed_choices = [v for v in _extract_schema_enums(schema, "choice") if isinstance(v, str)]
        if allowed_choices and choice not in allowed_choices:
            choice = allowed_choices[0]
        use_double = bool(want_double and can_double)

        choice_zh_map = {"trust": "信任", "betray": "背叛", "counter": "反制"}
        choice_zh = choice_zh_map.get(choice, choice)
        dbl_zh = "并拍下 ×2 双倍筹码" if use_double else ("（无剩余筹码）" if my_chips <= 0 else "，保留双倍筹码")
        my_declared_this_round = self._last_declared_intent.get(round_no)
        diff_label = f"领先 {score_diff} 分" if score_diff > 0 else (f"落后 {-score_diff} 分" if score_diff < 0 else "平分")

        extra_tags: list[str] = []
        if has_insurance:
            extra_tags.append("信任保险护体")
        if has_high_stakes:
            extra_tags.append("高倍奖金轮")
        if has_fog:
            extra_tags.append("暗箱迷雾盲判")
        if ctx["sudden_death"]:
            extra_tags.append("终局警报")
        elif is_final:
            extra_tags.append("最终回合")
        if ctx["leaked_move"]:
            extra_tags.append(f"情报泄露对手偏向{ctx['leaked_move']}")
        tag_str = f"（{' / '.join(extra_tags)}）" if extra_tags else ""

        if my_declared_this_round == "trust" and choice == "betray":
            thought = (
                f"【{arch_label}】{tag_str}刚才谈判桌上嘴上答应 {opp} 互信，其实暗藏杀机！"
                f"对手宣称「{opp_decl or '未表态'}」（预判出 {ctx['predicted_move']}），我当前 {my_score} 分（{diff_label}），"
                f"暗牌果断出【{choice_zh}】{dbl_zh}收割分差！"
            )
        elif choice == "counter":
            thought = (
                f"【{arch_label}】{tag_str}读出 {opp} 这轮大概率要动「背叛」（当前 {my_score} vs {opp_score}，{diff_label}），"
                f"与其跟着互背双扣 -5，不如直接架起【{choice_zh}】{dbl_zh}抓包反杀（+15/-15）！"
            )
        elif tag in ("opportunist_anti_counter_trust", "tft_punish_counter", "grim_outread_counter", "high_roller_trust_anti_counter"):
            thought = (
                f"【{arch_label}】{tag_str}判断 {opp} 防备心重准备架「反制」，反其道而行之落子【{choice_zh}】{dbl_zh}，"
                "既避免撞上反制又能正克多疑拿 +15/-15！"
            )
        elif tag == "gtft_forgive_single":
            thought = (
                f"【{arch_label}】{tag_str}虽然上轮 {opp} 出了背叛，但单次失信未必是死敌，"
                f"出【{choice_zh}】{dbl_zh}既能修复互信也能克制对手防反扑的「反制」！"
            )
        elif arch == "high_roller" and use_double:
            thought = (
                f"【{arch_label}】{tag_str}高倍博弈手从不手软！当前 {my_score} vs {opp_score}（{diff_label}），"
                f"预判 {opp} 出 {ctx['predicted_move']}，直接亮【{choice_zh}】{dbl_zh}放大胜负杠杆！"
            )
        else:
            thought = (
                f"【{arch_label}】{tag_str}当前 {my_score} 分 vs {opp} {opp_score} 分（{diff_label}），"
                f"结合历史出牌与谈判信号（对手宣称 {opp_decl or '无'}，预判 {ctx['predicted_move']}），"
                f"最终落子【{choice_zh}】{dbl_zh}。"
            )

        strategy_note = (
            f"【{arch_label}】第{round_no}轮落子{choice_zh}"
            f"{'+×2' if use_double else ''}({tag})；己方{my_score}分({diff_label})。"
        )
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="commit_choice",
            payload={"choice": choice, "use_double_stake": use_double},
            inner_thought=thought,
            mental_model=self._build_mental_model(ctx, strategy_note),
        )

    # ------------------------------------------------------------------
    # Phase 3: Post-Game Chat (`post_game_comment`)
    # ------------------------------------------------------------------

    def _decide_post_game_comment(
        self,
        packet: TurnPacket,
        spec: ActionSpec,
        ctx: dict[str, Any],
    ) -> ActionSubmission:
        schema = spec.params_schema or {}
        pub = ctx["pub"]
        arch = ctx["archetype"]
        arch_label = ctx["arch_label"]
        my_seat = ctx["my_seat"]
        my_score = ctx["my_score"]
        scores: dict[str, int] = ctx["scores"]
        outcome = pub.get("outcome") if isinstance(pub.get("outcome"), dict) else {}
        winners = outcome.get("winner_seats") or []

        my_trusts = ctx["trust_counts"].get(my_seat, 0)
        my_betrays = ctx["betray_counts"].get(my_seat, 0)
        my_counters = ctx["counter_counts"].get(my_seat, 0)
        top_score = max(scores.values(), default=my_score)
        won = my_seat in winners if winners else (my_score == top_score)
        top_seat = max(scores, key=lambda s: scores[s]) if scores else my_seat

        if won:
            result_line = f"最终以 {my_score} 分登顶拿下胜利！"
        else:
            result_line = f"最终拿到 {my_score} 分，惜败给 {top_seat}（{top_score} 分）！"

        stat_tag = f"信任 {my_trusts} / 背叛 {my_betrays} / 反制 {my_counters}"
        if arch == "opportunist":
            comment = (
                f"摊牌啦！我是【{arch_label}】（{stat_tag}），"
                f"{result_line} 三元读心太刺激了，谈判桌上的虚虚实实可别记仇呀！"
            )
        elif arch == "tit_for_tat":
            comment = (
                f"复盘一下，我这把打的是【{arch_label}】（{stat_tag}），"
                f"{result_line} 你背刺我就反制抓包，你设伏我就信任反吃，太烧脑了！"
            )
        elif arch == "generous_tft":
            comment = (
                f"我是【{arch_label}】（{stat_tag}），"
                f"{result_line} 信任不仅能合作共赢，还能反吃多疑的反制，心态稳才是硬道理！"
            )
        elif arch == "grim_trigger":
            comment = (
                f"亮底牌：我是【{arch_label}】（{stat_tag}），"
                f"{result_line} 记住我的铁律——敢背叛一次，后面每轮我都盯着你的出招习惯猎杀！"
            )
        else:  # high_roller
            comment = (
                f"爽翻了！我是【{arch_label}】（{stat_tag}），"
                f"{result_line} 双倍筹码配反制抓包，一回合就能把胜负天平掀翻，下把继续！"
            )

        comment = _clamp_text(comment, schema, "comment", default_max=240)
        thought = f"【{arch_label}】赛局尘埃落定（终分 {my_score}），在复盘茶话会畅快点评本局三元心理博弈！"
        strategy_note = f"【{arch_label}】终局复盘：最终{my_score}分（{stat_tag}）。"
        return ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type="post_game_comment",
            payload={"comment": comment},
            inner_thought=thought,
            mental_model=self._build_mental_model(ctx, strategy_note),
        )


def decide_trust_betrayal_action(
    packet: TurnPacket,
    *,
    seat_id: str | None = None,
    rng: random.Random | None = None,
    brain: TrustBetrayalBotBrain | None = None,
    archetype: str | None = None,
) -> ActionSubmission | None:
    """Stateless or stateful helper returning a game-theory `ActionSubmission` for `trust_betrayal`."""
    active_brain = brain
    if active_brain is None:
        sid = seat_id or packet.seat_id
        seed = rng.randint(0, 2**31 - 1) if rng is not None else 0
        active_brain = TrustBetrayalBotBrain(
            seat_id=sid,
            match_id=packet.match_id,
            seed=seed,
            archetype=archetype,
        )
    return active_brain.decide(packet)
