"""Multi-archetype Chinese game-theory heuristic AI for 《信任与背叛》 (`trust_betrayal`).

Reads `TurnPacket` (`view.public_board`, `view.private_state`, `legal_actions`) and
produces 100% schema-valid `ActionSubmission`s with expressive Chinese negotiation
dialogue, vivid contrasting `inner_thought` OS, and structured `mental_model`
(`trust_map`, `predicted_move`, `strategy_note`).

Supported deterministic game-theory archetypes:
- `tit_for_tat` (`一报还一报`): starts with Trust, mirrors opponent's last move,
  plays ×2 chip when trust streak >= 2 and below `pass_threshold`, may backstab
  on `sudden_death_last_round` or fixed final round if safely above `pass_threshold`.
- `generous_tft` (`宽容信约派`): forgives a single isolated betrayal (especially
  when `enable_signal_noise` is enabled), pushes cooperation to cross `pass_threshold`
  cleanly, and retaliates once betrayed twice.
- `opportunist` (`诈术机会主义者`): speaks warmly in negotiation (`declared_intent="trust"`),
  cooperates early to build trust and climb near `pass_threshold`, then plots a lethal
  ×2 backstab when opponent's trust streak >= 2 or approaching `min_rounds`/`sudden_death`.
- `grim_trigger` (`冷酷扳机`): loyal cooperator until betrayed once (unless shielded
  by `trust_insurance` or single suspected noise flip), then punishes relentlessly—
  unless facing mutual failure `< pass_threshold`, where it grudgingly negotiates a truce.
- `high_roller` (`高倍博弈手`): aggressively deploys `use_double_stake` on pivotal
  rounds and turns up psychological pressure during negotiations.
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
                if hard_move in ("trust", "betray"):
                    return str(hard_move), True
                soft_intent = h.get("intent") or h.get("last_intent")
                if soft_intent in ("trust", "betray"):
                    hint_round = h.get("round")
                    if hint_round is None or int(hint_round) >= round_no - 1:
                        return str(soft_intent), False
                # Only fall back to free text if no structured `last_intent` / `trust_count` stat block
                if "trust_count" not in h and "betray_count" not in h:
                    txt = str(h.get("hint") or h.get("text") or h.get("description") or "")
                    low = txt.lower()
                    if "betray" in low or "意图背叛" in txt or "将背叛" in txt or "背刺" in txt:
                        return "betray", True
                    if "trust" in low or "意图信任" in txt or "将信任" in txt:
                        return "trust", True
            elif isinstance(h, str):
                if opponent in h or len(hints) == 1:
                    low = h.lower()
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
                    if my_eff not in ("trust", "betray"):
                        my_eff = mh.get("effective") or mh.get("intended")
                    if my_delta is None and mh.get("delta") is not None:
                        my_delta = mh.get("delta")

                # Deduce fogged opponent move from our own payoff when delta is known
                if opp_eff not in ("trust", "betray") and isinstance(my_delta, (int, float)):
                    if my_eff == "trust":
                        if my_delta > 0:
                            opp_eff = "trust"
                        elif my_delta < 0:
                            opp_eff = "betray"
                    elif my_eff == "betray":
                        if my_delta > 0:
                            opp_eff = "trust"
                        elif my_delta == 0:
                            opp_eff = "betray"

                opp_declared = neg_intent.get((rnd, opp))
                broke_promise = opp_declared == "trust" and opp_eff == "betray"
                by_opp.setdefault(opp, []).append(
                    {
                        "round": rnd,
                        "my_effective": my_eff if my_eff in ("trust", "betray") else None,
                        "opp_effective": opp_eff if opp_eff in ("trust", "betray") else None,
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
                if my_eff == "trust":
                    opp_eff = "trust" if my_delta > 0 else ("betray" if my_delta < 0 else None)
                elif my_eff == "betray":
                    opp_eff = "trust" if my_delta > 0 else "betray"
            opp_declared = neg_intent.get((rnd, opp))
            by_opp.setdefault(opp, []).append(
                {
                    "round": rnd,
                    "my_effective": my_eff if my_eff in ("trust", "betray") else None,
                    "opp_effective": opp_eff,
                    "my_delta": my_delta,
                    "opp_delta": None,
                    "opp_declared": opp_declared,
                    "broke_promise": opp_declared == "trust" and opp_eff == "betray",
                    "fogged": False,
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
        pass_threshold = int(pub.get("pass_threshold") if pub.get("pass_threshold") is not None else 55)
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
        opp_moves_vs_us = [r["opp_effective"] for r in opp_hist if r.get("opp_effective") in ("trust", "betray")]
        opp_last_move = opp_moves_vs_us[-1] if opp_moves_vs_us else None
        opp_betrays_vs_us = sum(1 for m in opp_moves_vs_us if m == "betray")
        opp_trusts_vs_us = sum(1 for m in opp_moves_vs_us if m == "trust")
        opp_broke_promise_last = bool(opp_hist and opp_hist[-1].get("broke_promise"))
        opp_broke_promises_total = sum(1 for r in opp_hist if r.get("broke_promise"))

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
            # Ignore a single isolated betrayal if signal noise is enabled and opponent didn't openly threaten betray,
            # OR if our delta wasn't negative (e.g., trust_insurance shielded the round).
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
            g_streak = trust_streaks.get(sid, 0)
            score_t += min(24, g_trust * 7)
            score_t -= min(45, g_betray * 14)
            score_t += min(18, g_streak * 5)

            recs = by_opp.get(sid, [])
            if recs:
                last_r = recs[-1]
                if last_r.get("opp_effective") == "trust":
                    score_t += 12
                elif last_r.get("opp_effective") == "betray":
                    penalty = 15 if (archetype == "generous_tft" and enable_noise and sum(1 for x in recs if x.get("opp_effective") == "betray") == 1) else 28
                    score_t -= penalty
                if last_r.get("broke_promise"):
                    score_t -= 18

            if sid in self.grudges and archetype == "grim_trigger":
                score_t = min(score_t, 16)

            if sid == opponent:
                if opp_declared == "trust":
                    score_t += 2 if opp_broke_promise_last else 7
                elif opp_declared == "betray":
                    score_t -= 26
                elif opp_declared == "undecided":
                    score_t -= 6
                if leaked_move == "betray":
                    score_t = min(score_t, 8 if leaked_is_hard else max(18, score_t - 15))
                elif leaked_move == "trust":
                    score_t = max(score_t, 88 if leaked_is_hard else min(85, score_t + 10))

            trust_map_pct[sid] = max(0, min(100, int(score_t)))

        # Normalized 0.0..1.0 trust probabilities matching `MENTAL_MODEL_SCHEMA`
        trust_map_prob: dict[str, float] = {
            sid: round(val / 100.0, 2) for sid, val in sorted(trust_map_pct.items())
        }
        self.trust_map = trust_map_prob

        # Per-opponent move prediction map matching `MENTAL_MODEL_SCHEMA` (`trust | betray | uncertain`)
        predicted_map: dict[str, str] = {}
        for sid, pct in sorted(trust_map_pct.items()):
            sid_score = scores_map.get(sid, 0)
            if sid == opponent and leaked_move in ("trust", "betray") and leaked_is_hard:
                predicted_map[sid] = leaked_move
            elif sid == opponent and opp_declared == "betray":
                predicted_map[sid] = "betray"
            elif is_final_round and sid_score >= pass_threshold and pct < 74:
                predicted_map[sid] = "betray"
            elif sid == opponent and opp_last_move == "betray" and opp_declared != "trust" and not has_insurance:
                predicted_map[sid] = "betray"
            elif pct >= 55:
                predicted_map[sid] = "trust"
            elif pct <= 42:
                predicted_map[sid] = "betray"
            else:
                predicted_map[sid] = "uncertain" if has_fog else ("trust" if pct >= 48 else "betray")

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
            "pass_threshold": pass_threshold,
            "enable_noise": enable_noise,
            "sudden_death": sudden_death,
            "is_final_round": is_final_round,
            "seat_order": seat_order,
            "scores": scores_map,
            "chips": chips_map,
            "trust_counts": trust_counts,
            "betray_counts": betray_counts,
            "trust_streaks": trust_streaks,
            "my_score": my_score,
            "my_chips": my_chips,
            "need_points": max(0, pass_threshold - my_score),
            "opponent": opponent,
            "opp_score": opp_score,
            "opp_chips": opp_chips,
            "opp_need_points": max(0, pass_threshold - opp_score),
            "opp_declared": opp_declared,
            "opp_msg": opp_msg,
            "leaked_move": leaked_move,
            "leaked_is_hard": leaked_is_hard,
            "opp_hist": opp_hist,
            "opp_last_move": opp_last_move,
            "opp_betrays_vs_us": opp_betrays_vs_us,
            "opp_trusts_vs_us": opp_trusts_vs_us,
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
    # Core Game-Theory Tactical Engine (Choice + Double Stake)
    # ------------------------------------------------------------------

    def _compute_tactical_move(self, ctx: dict[str, Any], can_double: bool) -> tuple[str, bool, str]:
        """Return `(choice, use_double_stake, rationale_tag)` for the active archetype."""
        arch = ctx["archetype"]
        round_no = ctx["round_no"]
        min_rounds = ctx["min_rounds"]
        pass_threshold = ctx["pass_threshold"]
        my_score = ctx["my_score"]
        opp_score = ctx["opp_score"]
        need = ctx["need_points"]
        is_final = ctx["is_final_round"]
        opp_last = ctx["opp_last_move"]
        opp_betrays = ctx["opp_betrays_vs_us"]
        opp_streak = ctx["opp_trust_streak"]
        mutual_streak = ctx["mutual_trust_streak"]
        opp_decl = ctx["opp_declared"]
        predicted = ctx["predicted_move"]
        leaked = ctx["leaked_move"]
        has_insurance = ctx["has_insurance"]
        has_high_stakes = ctx["has_high_stakes"]
        grudge = ctx["grudge_active"]
        opp_trust_val = ctx["opp_trust_val"]

        # Hard intelligence override: leaked hint confirms opponent is betraying and no insurance
        if leaked == "betray" and ctx.get("leaked_is_hard") and not has_insurance:
            return "betray", False, "leaked_counter"

        # 1. Tit-for-Tat (`一报还一报`)
        if arch == "tit_for_tat":
            if is_final and my_score >= pass_threshold and not has_insurance:
                want_double = can_double and (predicted == "trust" or opp_decl == "trust")
                return "betray", want_double, "endgame_safe_stab"
            if has_insurance:
                want_double = can_double and (need > 0 or has_high_stakes) and (predicted == "trust" or opp_streak >= 1)
                return "trust", want_double, "insured_coop"
            if opp_last == "betray":
                return "betray", False, "tft_retaliate"
            if opp_last is None and opp_decl == "betray":
                return "betray", False, "tft_preempt_threat"
            # Trust (opening or mirroring opponent's trust)
            want_double = can_double and (max(opp_streak, mutual_streak) >= 2) and my_score < pass_threshold
            return "trust", want_double, "tft_mirror_trust"

        # 2. Generous Tit-for-Tat (`宽容信约派`)
        if arch == "generous_tft":
            if has_insurance:
                want_double = can_double and (need > 0 or has_high_stakes)
                return "trust", want_double, "insured_coop"
            if opp_betrays >= 2 and (opp_last == "betray" or opp_decl == "betray"):
                return "betray", False, "gtft_double_betray_retaliate"
            if opp_decl == "betray" and opp_betrays >= 1:
                return "betray", False, "gtft_threat_defense"
            # Forgive single isolated betrayal (especially under signal noise) and push across pass_threshold
            tag = "gtft_forgive_single" if opp_last == "betray" else "gtft_push_threshold"
            want_double = (
                can_double
                and my_score < pass_threshold
                and opp_last != "betray"
                and (opp_streak >= 1 or round_no >= 3 or has_high_stakes)
            )
            return "trust", want_double, tag

        # 3. Opportunist (`诈术机会主义者`)
        if arch == "opportunist":
            opp_looks_trusting = (
                leaked == "trust"
                or opp_decl == "trust"
                or opp_streak >= 2
                or (predicted == "trust" and opp_last != "betray")
            )
            # Don't get caught trusting into an obvious betrayal unless insured
            if (opp_decl == "betray" or (opp_last == "betray" and opp_decl != "trust")) and not has_insurance:
                return "betray", False, "opp_defend_against_betray"

            ripe_backstab = (
                is_final
                or (round_no >= min_rounds and (my_score >= pass_threshold - 20 or opp_looks_trusting))
                or (opp_streak >= 2 and round_no >= 3 and (my_score >= pass_threshold - 35 or can_double))
                or (has_high_stakes and opp_looks_trusting and round_no >= 2)
            )
            if ripe_backstab and (opp_looks_trusting or is_final):
                want_double = can_double and (opp_looks_trusting or has_high_stakes or is_final)
                return "betray", want_double, "opportunist_lethal_stab"

            # Cooperate early to build trust & climb toward pass_threshold
            want_double = can_double and has_insurance and my_score < pass_threshold
            return "trust", want_double, "opportunist_bait_coop"

        # 4. Grim Trigger (`冷酷扳机`)
        if arch == "grim_trigger":
            if has_insurance:
                want_double = can_double and my_score < pass_threshold and not grudge
                return "trust", want_double, "insured_coop"
            if grudge:
                mutual_failure = (my_score < pass_threshold) and (
                    opp_score < pass_threshold or round_no >= max(2, min_rounds - 1)
                )
                if mutual_failure and opp_decl == "trust" and not is_final:
                    return "trust", False, "grim_grudging_truce"
                want_double = can_double and is_final and opp_decl == "trust"
                return "betray", want_double, "grim_punish"
            if opp_decl == "betray":
                return "betray", False, "grim_preempt_threat"
            want_double = can_double and my_score < pass_threshold and (opp_streak >= 2 or round_no >= 3)
            return "trust", want_double, "grim_loyal_coop"

        # 5. High Roller (`高倍博弈手`)
        if has_insurance:
            return "trust", can_double, "high_roller_insured_allin"
        if is_final:
            if my_score >= pass_threshold or opp_last == "betray" or opp_score >= my_score:
                want_double = can_double and (predicted == "trust" or opp_decl == "trust" or opp_last != "betray")
                return "betray", want_double, "high_roller_final_stab"
            return "trust", can_double, "high_roller_final_coop"
        if opp_last == "betray" and opp_decl != "trust":
            return "betray", False, "high_roller_counter_hold_chip"
        if my_score >= pass_threshold and (opp_streak >= 2 or has_high_stakes) and opp_decl != "betray":
            return "betray", can_double, "high_roller_double_stab"
        if my_score < pass_threshold and (opp_streak >= 1 or opp_decl == "trust" or round_no == 1):
            want_double = can_double and (has_high_stakes or round_no >= 2 or need >= 25 or my_score < pass_threshold)
            return "trust", want_double, "high_roller_double_coop"
        choice = "trust" if opp_trust_val >= 46 else "betray"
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
        threshold = ctx["pass_threshold"]
        need = ctx["need_points"]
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

        # Context clause fragments
        effect_bits: list[str] = []
        if has_insurance:
            effect_bits.append("这轮有「信任保险」兜底，合作零风险")
        if has_high_stakes:
            effect_bits.append("本轮「高倍对赌」收益翻倍")
        if has_fog:
            effect_bits.append("虽然「黑匣迷雾」遮住了底牌细节")
        if sudden_death:
            effect_bits.append("终局决胜的最后一轮已经敲响")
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
            # Talks sweetly (`trust`) unless opponent already overtly declared `betray`
            if opp_decl == "betray" and not has_insurance:
                declared = "undecided"
                msg = (
                    f"{effect_prefix}{opp}，你刚放话要背叛可太伤感情了！"
                    f"现在我 {my_score} 分、你 {opp_score} 分，及格线是 {threshold} 分，互卡 0 分谁也过不了线，不如都退一步谈合作？"
                )
                thought = (
                    f"【{arch_label}】{opp} 公开亮了背叛姿态，先打感情牌试探软化对方；"
                    "如果对方不松口，暗牌阶段直接出背叛防白给！"
                )
            else:
                declared = "trust"
                if planned_choice == "betray":
                    if opp_decl == "trust":
                        msg = (
                            f"{noise_excuse}{effect_prefix}太好了 {opp}！既然你表态互信，我当然全力配合！"
                            f"大家稳拿合作分一起冲过 {threshold} 分及格线，我这轮绝对出信任，放心吧！"
                        )
                    else:
                        msg = (
                            f"{noise_excuse}{effect_prefix}{opp}，咱们前面节奏这么稳，千万别在这时候互相猜忌。"
                            f"离 {threshold} 分生存线就差几步，这轮我稳稳出信任，咱们握手双赢！"
                        )
                    dbl_note = "再拍下 ×2 双倍筹码一刀收割 +40 分！" if planned_double else "稳吃 +20 分落袋为安！"
                    thought = (
                        f"【{arch_label}】嘴上疯狂画饼承诺互信稳住 {opp}（当前连信 {ctx['opp_trust_streak']} 轮），"
                        f"暗牌阶段直接反手出背叛，{dbl_note}"
                    )
                else:
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，开局最重要的是先一起把分数抬向 {threshold} 分及格线。"
                        "我这轮诚意拉满选信任，咱们先建立互信基础，后面收益才大！"
                    )
                    thought = (
                        f"【{arch_label}】当前仅 {my_score}/{threshold} 分，现在动刀太早会毁掉口碑；"
                        f"先配合 {opp} 刷高信任连击并靠近及格线，等肥了再下重手！"
                    )

        elif arch == "tit_for_tat":
            if planned_choice == "betray":
                if tag == "endgame_safe_stab":
                    declared = "trust" if not opp_broke else "undecided"
                    msg = (
                        f"{effect_prefix}{opp}，走到收官局都不容易，我目前 {my_score} 分、你 {opp_score} 分，"
                        f"保持体面合作冲过 {threshold} 分线才是最稳妥的选择。"
                    )
                    thought = (
                        f"【{arch_label}】我已拿到 {my_score} 分稳过 {threshold} 分及格线，且这是终局回合！"
                        f"出背叛最坏也是 +0 不掉线，若 {opp} 出信任就能{'开 ×2 ' if planned_double else ''}一击锁定胜局！"
                    )
                else:
                    declared = "betray" if opp_last == "betray" else "undecided"
                    if opp_broke:
                        msg = (
                            f"{effect_prefix}{opp}，上轮你嘴上说信任转头却背刺我！"
                            "我奉行一报还一报，这轮必须让你付出代价，除非你先证明诚意。"
                        )
                    else:
                        msg = (
                            f"{effect_prefix}{opp}，我的原则很清楚：你上轮出背叛，这轮我就奉陪到底。"
                            f"想重回合作过 {threshold} 分线，得看你接下来怎么收场。"
                        )
                    thought = (
                        f"【{arch_label}】按一报还一报原则，对 {opp} 上轮的背叛必须即时反制，"
                        "绝不惯着对方白嫖 +20 分！"
                    )
            else:
                declared = "trust"
                if opp_last == "trust":
                    chip_hint = "而且我准备加码合作把分数一口气拉过线！" if planned_double else "继续保持互信节拍！"
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，你上轮守约很有格局，我一报还一报也绝不负你！"
                        f"目前还差 {need} 分过 {threshold} 分线，这轮继续握手信任，{chip_hint}"
                    )
                else:
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，我一贯奉行一报还一报：开局先亮善意出信任，"
                        f"只要你守约我就一路合作到过 {threshold} 分线，背刺则必反击！"
                    )
                thought = (
                    f"【{arch_label}】当前 {my_score}/{threshold} 分，{opp} 近期表现可信（信任度 {ctx['opp_trust_val']}），"
                    f"继续镜像合作{'并考虑亮 ×2 筹码加速过线' if planned_double else '稳步积攒 +10 分'}。"
                )

        elif arch == "generous_tft":
            if planned_choice == "betray":
                declared = "betray"
                msg = (
                    f"{effect_prefix}{opp}，我已经给过你一次机会了，可你接连背叛耗尽了我的善意。"
                    "宽容不是任人宰割，这轮我绝不再单方面选信任！"
                )
                thought = (
                    f"【{arch_label}】{opp} 已经对我背叛 {ctx['opp_betrays_vs_us']} 次，突破了宽容底线，"
                    "这轮必须亮背叛止损并立威！"
                )
            else:
                declared = "trust"
                if opp_last == "betray":
                    noise_bit = "很可能是信号噪声导致的误伤，" if enable_noise else "我就当你一时糊涂，"
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，上轮虽然被你扎了一刀，但{noise_bit}"
                        f"现在我 {my_score} 分离 {threshold} 分及格线还差 {need} 分，我再宽容信你一次，别让我失望！"
                    )
                    thought = (
                        f"【{arch_label}】虽然上轮遭 {opp} 背叛，但仅此一次"
                        f"{'且本局开启了信号噪声' if enable_noise else ''}，主动释怀拉回合作轨道才能稳过 {threshold} 分线。"
                    )
                else:
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，这局有 {threshold} 分生存及格线，互撕只会双双出局。"
                        f"我目前 {my_score} 分，这轮坚定出信任，咱们踏实合作双双过线！"
                    )
                    thought = (
                        f"【{arch_label}】坚持宽容合作路线，距离 {threshold} 分及格线还差 {need} 分，"
                        f"{'有筹码可以顺势 ×2 加快冲线！' if planned_double else '稳扎稳打推进互信连击。'}"
                    )

        elif arch == "grim_trigger":
            if grudge and planned_choice == "trust" and not has_insurance:
                declared = "trust"
                msg = (
                    f"{effect_prefix}{opp}，之前那笔背叛账我可一字没忘！但现在咱俩分数（{my_score}/{opp_score}）"
                    f"都在 {threshold} 分生存线之下，再互卡 0 分谁也活不了。这轮勉强临时停火，敢再耍花样必死磕到底！"
                )
                thought = (
                    f"【{arch_label}】本该对叛徒 {opp} 永久拉黑，但双双低于 {threshold} 分会一起判负，"
                    "咬牙接受临时停火先活过生存线，绝不押双倍筹码防再次被坑！"
                )
            elif grudge and not has_insurance:
                declared = "betray"
                msg = (
                    f"{effect_prefix}{opp}，我早就把丑话说在前面——背叛我一次就是永久黑名单！"
                    "复仇扳机已经扣下，这轮别幻想我会心软出信任！"
                )
                thought = (
                    f"【{arch_label}】{opp} 已经触发冷酷扳机，绝不原谅叛徒！"
                    f"坚决出背叛让对方一分都占不到便宜{'，终局顺手开 ×2 重创对方' if planned_double else ''}。"
                )
            else:
                declared = "trust" if planned_choice == "trust" else "betray"
                if planned_choice == "trust":
                    msg = (
                        f"{noise_excuse}{effect_prefix}{opp}，我是最守信的盟友，也是最记仇的敌人："
                        f"只要你一直合作，我就陪你稳拿分过 {threshold} 分线；但凡背叛我一次，后面全盘拉黑！"
                    )
                    thought = (
                        f"【{arch_label}】{opp} 尚未越线，保持绝对忠诚并提前亮明威慑红线，"
                        f"同时冲向 {threshold} 分及格线（当前差 {need} 分）。"
                    )
                else:
                    msg = f"{effect_prefix}{opp}，你先挑衅威胁背叛，就别怪我提前扣下扳机反制了！"
                    thought = f"【{arch_label}】{opp} 在谈判桌上公然放话背叛，立即启动强硬反制！"

        else:  # high_roller (`高倍博弈手`)
            if planned_choice == "trust" and planned_double:
                declared = "trust"
                msg = (
                    f"{noise_excuse}{effect_prefix}{opp}，玩小打小闹太慢了！我手里握着 {my_chips} 枚双倍筹码，"
                    f"这轮准备直接推筹码上桌拉满倍率，敢不敢一起出信任直接冲穿 {threshold} 分线？"
                )
                thought = (
                    f"【{arch_label}】当前 {my_score}/{threshold} 分、余 {my_chips} 筹码，"
                    f"借高倍气势锁定 {opp} 一起出信任，用 ×2 筹码一口气暴涨冲线！"
                )
            elif planned_choice == "betray" and planned_double:
                declared = "trust" if (is_final or has_high_stakes) else "undecided"
                msg = (
                    f"{effect_prefix}{opp}，现在局面已经到了拼胆量的分水岭（我 {my_score} 分 vs 你 {opp_score} 分）！"
                    f"我筹码就捏在手心，高倍博弈局，你想清楚这轮敢不敢接招！"
                )
                thought = (
                    f"【{arch_label}】先用气场和筹码施压扰乱 {opp} 判断，"
                    "暗牌阶段果断拍出「背叛 + ×2 筹码」豪赌一波暴击拉爆分差！"
                )
            else:
                declared = "trust" if planned_choice == "trust" else "undecided"
                msg = (
                    f"{noise_excuse}{effect_prefix}{opp}，这轮我先试探一手节奏（当前 {my_score}/{threshold} 分），"
                    f"手里还留着 {my_chips} 枚双倍筹码，合作痛快的话下轮咱们直接玩大的！"
                )
                thought = (
                    f"【{arch_label}】本轮先按「{planned_choice}」稳住局面并保留筹码威慑，"
                    f"紧盯 {opp} 的反应寻找下一波高倍爆发点。"
                )

        # Enforce schema enum for `declared_intent`
        allowed_intents = [v for v in _extract_schema_enums(schema, "declared_intent") if isinstance(v, str)]
        if allowed_intents and declared not in allowed_intents:
            declared = allowed_intents[0]

        msg = _clamp_text(msg, schema, "message", default_max=240)
        self._last_declared_intent[round_no] = declared

        strategy_note = (
            f"【{arch_label}】第{round_no}轮谈判：宣称{declared}，拟定暗牌{planned_choice}"
            f"{'(×2)' if planned_double else ''}；距及格线差{need}分。"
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
        threshold = ctx["pass_threshold"]
        need = ctx["need_points"]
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

        choice_zh = "信任" if choice == "trust" else "背叛"
        dbl_zh = "并拍下 ×2 双倍筹码" if use_double else ("（无剩余筹码）" if my_chips <= 0 else "，保留双倍筹码")
        my_declared_this_round = self._last_declared_intent.get(round_no)

        # Craft vivid Chinese inner_thought highlighting deception / survival pressure / effects
        extra_tags: list[str] = []
        if has_insurance:
            extra_tags.append("信任保险护体")
        if has_high_stakes:
            extra_tags.append("高倍回合加成")
        if has_fog:
            extra_tags.append("黑匣迷雾盲判")
        if ctx["sudden_death"]:
            extra_tags.append("终局骤死")
        elif is_final:
            extra_tags.append("最终回合")
        if ctx["leaked_move"]:
            extra_tags.append(f"情报泄露对手偏向{ctx['leaked_move']}")
        tag_str = f"（{' / '.join(extra_tags)}）" if extra_tags else ""

        if my_declared_this_round == "trust" and choice == "betray":
            thought = (
                f"【{arch_label}】{tag_str}刚才谈判桌上嘴上答应 {opp} 一起合作，其实暗藏杀机！"
                f"对手宣称「{opp_decl or '未表态'}」（预判出 {ctx['predicted_move']}），我当前 {my_score}/{threshold} 分，"
                f"暗牌果断反手出【{choice_zh}】{dbl_zh}，一举收割超额分差！"
            )
        elif tag == "gtft_forgive_single":
            thought = (
                f"【{arch_label}】{tag_str}虽然上轮 {opp} 出了背叛，但单次失信可能是噪声或误判，"
                f"距离 {threshold} 分及格线还差 {need} 分，选择以宽容出【{choice_zh}】{dbl_zh}拉回双赢！"
            )
        elif tag == "grim_grudging_truce":
            thought = (
                f"【{arch_label}】{tag_str}对 {opp} 仍有前仇，但我 {my_score} 分、对手 {opp_score} 分都没过 {threshold} 分线，"
                f"再互卡 0 分就是双输！忍气吞声出一手【{choice_zh}】临时停火冲线，绝不压双倍筹码！"
            )
        elif tag == "grim_punish":
            thought = (
                f"【{arch_label}】{tag_str}{opp} 早已触怒冷酷扳机，绝不给叛徒任何偷分机会，"
                f"冰冷锁定【{choice_zh}】{dbl_zh}！"
            )
        elif tag == "endgame_safe_stab":
            thought = (
                f"【{arch_label}】{tag_str}已经 {my_score} 分稳稳越过 {threshold} 分及格线，且迎来最后一轮！"
                f"出背叛底线保 0 不掉线、抓到信任暴赚 +20/+40，果断收刀出【{choice_zh}】{dbl_zh}！"
            )
        elif arch == "high_roller" and use_double:
            thought = (
                f"【{arch_label}】{tag_str}高倍博弈手从不手软！当前 {my_score}/{threshold} 分，"
                f"预判 {opp} 出 {ctx['predicted_move']}，直接亮【{choice_zh}】{dbl_zh}把赔率拉满！"
            )
        else:
            thought = (
                f"【{arch_label}】{tag_str}当前 {my_score}/{threshold} 分（差 {need} 分过线，对手 {opp} 为 {opp_score} 分），"
                f"结合历史表现与谈判信号（对手宣称 {opp_decl or '无'}，信任度 {ctx['opp_trust_val']}），"
                f"最终落子【{choice_zh}】{dbl_zh}。"
            )

        strategy_note = (
            f"【{arch_label}】第{round_no}轮落子{choice_zh}"
            f"{'+×2' if use_double else ''}({tag})；己方{my_score}分/及格线{threshold}分。"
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
        threshold = ctx["pass_threshold"]
        scores: dict[str, int] = ctx["scores"]
        outcome = pub.get("outcome") if isinstance(pub.get("outcome"), dict) else {}
        winners = outcome.get("winner_seats") or []

        my_trusts = ctx["trust_counts"].get(my_seat, 0)
        my_betrays = ctx["betray_counts"].get(my_seat, 0)
        passed = my_score >= threshold
        won = my_seat in winners if winners else (passed and my_score == max(scores.values(), default=my_score))

        # Identify highest scorer for fun banter
        top_seat = max(scores, key=lambda s: scores[s]) if scores else my_seat
        top_score = scores.get(top_seat, my_score)

        if won:
            result_line = f"最终砍下 {my_score} 分稳过 {threshold} 分及格线拿下胜利！"
        elif passed:
            result_line = f"虽然拿到了 {my_score} 分顺利越过 {threshold} 分生存线，还是惜败给 {top_seat}（{top_score} 分）！"
        else:
            result_line = f"最后只拿到 {my_score} 分，倒在 {threshold} 分生存线门外，真是又气又服！"

        if arch == "opportunist":
            comment = (
                f"摊牌啦！我是【{arch_label}】，全场合作 {my_trusts} 次、暗下黑手 {my_betrays} 次，"
                f"{result_line} 刚才谈判桌上那些甜言蜜语可别记仇呀，下局再演！"
            )
        elif arch == "tit_for_tat":
            comment = (
                f"复盘一下，我这把打的是【{arch_label}】（信任 {my_trusts} / 背叛 {my_betrays}），"
                f"{result_line} 你敬我一尺我还你一丈，这场心理博弈太有意思了！"
            )
        elif arch == "generous_tft":
            comment = (
                f"我是【{arch_label}】，整局都在努力修补信任（合作 {my_trusts} 次、反击 {my_betrays} 次），"
                f"{result_line} 只要大家肯携手冲线，信任的复利永远最香！"
            )
        elif arch == "grim_trigger":
            comment = (
                f"亮底牌：我是【{arch_label}】（合作 {my_trusts} / 背叛 {my_betrays}），"
                f"{result_line} 记住我的铁律——别背叛我，不然就算玉石俱焚也要扣下扳机！"
            )
        else:  # high_roller
            comment = (
                f"爽翻了！我是【{arch_label}】（合作 {my_trusts} / 背叛 {my_betrays}），"
                f"{result_line} 玩信任与背叛就得敢拍双倍筹码，下把继续加注！"
            )

        comment = _clamp_text(comment, schema, "comment", default_max=240)
        thought = f"【{arch_label}】赛局尘埃落定（终分 {my_score}/{threshold}），在复盘茶话会畅快点评本局博弈！"
        strategy_note = f"【{arch_label}】终局复盘：最终{my_score}分（及格线{threshold}分），合作{my_trusts}次/背叛{my_betrays}次。"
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
