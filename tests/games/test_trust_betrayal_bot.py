"""Unit & optional E2E simulation tests for `server/adapters/trust_betrayal_bot.py`."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from server.adapters.rule_bot import RuleBotSeatAdapter
from server.adapters.trust_betrayal_bot import (
    ARCHETYPE_IDS,
    ARCHETYPE_LABELS_ZH,
    TrustBetrayalBotBrain,
    assign_archetype,
    decide_trust_betrayal_action,
)
from server.core.adapter_api import AdapterCallbacks
from server.core.models import (
    ActionInput,
    ActionSpec as _RawActionSpec,
    ActionSubmission,
    MatchStatus,
    TurnMode,
    TurnPacket,
    ViewProjection,
)


def ActionSpec(  # noqa: N802
    *,
    action_type: str,
    label: str,
    params_schema: dict[str, Any],
    description: str | None = None,
) -> _RawActionSpec:
    return _RawActionSpec(
        action_type=action_type,
        label=label,
        description=description or label,
        params_schema=params_schema,
    )


NEGOTIATE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["message", "declared_intent"],
    "properties": {
        "message": {"type": "string", "minLength": 1, "maxLength": 240},
        "declared_intent": {"type": "string", "enum": ["trust", "betray", "counter", "undecided"]},
    },
}

CHOOSE_SCHEMA_WITH_CHIP: dict[str, Any] = {
    "type": "object",
    "required": ["choice", "use_double_stake"],
    "properties": {
        "choice": {"type": "string", "enum": ["trust", "betray", "counter"]},
        "use_double_stake": {"type": "boolean"},
    },
}

CHOOSE_SCHEMA_NO_CHIP: dict[str, Any] = {
    "type": "object",
    "required": ["choice", "use_double_stake"],
    "properties": {
        "choice": {"type": "string", "enum": ["trust", "betray", "counter"]},
        "use_double_stake": {"type": "boolean", "const": False},
    },
}

POST_GAME_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["comment"],
    "properties": {
        "comment": {"type": "string", "minLength": 1, "maxLength": 240},
    },
}


def _make_packet(
    *,
    seat_id: str = "seat_1",
    phase_id: str = "negotiate",
    round_no: int = 1,
    public_board: dict[str, Any] | None = None,
    private_state: dict[str, Any] | None = None,
    legal_actions: list[_RawActionSpec] | None = None,
    match_id: str = "m_tb_bot_test_01",
) -> TurnPacket:
    base_pub: dict[str, Any] = {
        "round": round_no,
        "phase_id": phase_id,
        "end_mode": "fog_horizon",
        "min_rounds": 6,
        "max_rounds": 12,
        "enable_signal_noise": False,
        "sudden_death_last_round": False,
        "seat_order": ["seat_1", "seat_2"],
        "scores": {"seat_1": 0, "seat_2": 0},
        "chips_left": {"seat_1": 2, "seat_2": 2},
        "trust_counts": {"seat_1": 0, "seat_2": 0},
        "betray_counts": {"seat_1": 0, "seat_2": 0},
        "counter_counts": {"seat_1": 0, "seat_2": 0},
        "trust_streaks": {"seat_1": 0, "seat_2": 0},
        "current_pairs": [["seat_1", "seat_2"]],
        "negotiations": [],
        "round_history": [],
        "active_effects": [],
        "outcome": None,
    }
    if public_board:
        base_pub.update(public_board)

    other = "seat_2" if seat_id == "seat_1" else "seat_1"
    base_priv: dict[str, Any] = {
        "seat_id": seat_id,
        "score": base_pub["scores"].get(seat_id, 0),
        "chips_left": base_pub["chips_left"].get(seat_id, 2),
        "current_opponent": other,
        "my_history": [],
        "noise_notices": [],
        "leaked_hints": [],
    }
    if private_state:
        base_priv.update(private_state)

    if legal_actions is None:
        if phase_id == "negotiate":
            legal_actions = [ActionSpec(action_type="negotiate_speak", label="谈判发言", params_schema=NEGOTIATE_SCHEMA)]
        elif phase_id == "choose":
            can_chip = base_priv["chips_left"] > 0
            legal_actions = [
                ActionSpec(
                    action_type="commit_choice",
                    label="暗牌出招",
                    params_schema=CHOOSE_SCHEMA_WITH_CHIP if can_chip else CHOOSE_SCHEMA_NO_CHIP,
                )
            ]
        else:
            legal_actions = [
                ActionSpec(action_type="post_game_comment", label="赛后感言", params_schema=POST_GAME_SCHEMA)
            ]

    return TurnPacket(
        match_id=match_id,
        seat_id=seat_id,
        match_status=MatchStatus.RUNNING,
        round_no=round_no,
        phase_id=phase_id,
        phase_label=phase_id,
        turn_seq=1,
        window_id="w_0001",
        turn_token=f"tt_{phase_id}_{seat_id}_r{round_no}",
        turn_policy_mode=TurnMode.SIMULTANEOUS if phase_id == "choose" else TurnMode.SEQUENTIAL,
        is_your_turn=True,
        cursor_seq=1,
        view=ViewProjection(
            viewer=seat_id,
            game_id="trust_betrayal",
            round_no=round_no,
            phase_id=phase_id,
            phase_label=phase_id,
            public_board=base_pub,
            private_state=base_priv,
        ),
        legal_actions=legal_actions,
    )


def _assert_valid_mental_model(mm: dict[str, Any] | None, expected_other: str = "seat_2") -> None:
    assert isinstance(mm, dict)
    assert "trust_map" in mm and isinstance(mm["trust_map"], dict)
    assert expected_other in mm["trust_map"]
    for sid, val in mm["trust_map"].items():
        assert isinstance(sid, str)
        assert isinstance(val, (int, float))
        assert 0.0 <= float(val) <= 1.0
    pred = mm.get("predicted_move")
    assert isinstance(pred, dict)
    assert expected_other in pred
    for sid, mv in pred.items():
        assert isinstance(sid, str)
        assert mv in ("trust", "betray", "counter", "uncertain")
    assert isinstance(mm.get("strategy_note"), str) and len(mm["strategy_note"].strip()) > 0
    assert set(mm.keys()) <= {"trust_map", "predicted_move", "strategy_note"}


# ============================================================================
# Archetype Assignment & Contract Validation Across All 5 Archetypes
# ============================================================================


def test_archetype_assignment_is_deterministic_and_contrasting() -> None:
    # 2-player matches must always pit two DISTINCT contrasting archetypes against each other
    for idx in range(20):
        mid = f"m_2p_contrast_{idx}"
        a1 = assign_archetype(mid, "seat_1", ["seat_1", "seat_2"])
        a2 = assign_archetype(mid, "seat_2", ["seat_1", "seat_2"])
        assert a1 in ARCHETYPE_LABELS_ZH
        assert a2 in ARCHETYPE_LABELS_ZH
        assert a1 != a2, f"2p match {mid} produced identical archetypes: {a1}"
        # Determinism check
        assert assign_archetype(mid, "seat_1", ["seat_1", "seat_2"]) == a1
        assert assign_archetype(mid, "seat_2", ["seat_1", "seat_2"]) == a2

    # 4p and 5p tournaments maximize archetype diversity
    seats_4 = [f"seat_{i}" for i in range(1, 5)]
    assigned_4 = [assign_archetype("m_4p_tourney", s, seats_4) for s in seats_4]
    assert len(set(assigned_4)) == 4

    seats_5 = [f"seat_{i}" for i in range(1, 6)]
    assigned_5 = [assign_archetype("m_5p_tourney", s, seats_5) for s in seats_5]
    assert set(assigned_5) == set(ARCHETYPE_IDS)


@pytest.mark.parametrize("archetype", ARCHETYPE_IDS)
def test_all_five_archetypes_valid_across_phases_chips_and_effects(archetype: str) -> None:
    brain = TrustBetrayalBotBrain(seat_id="seat_1", match_id=f"m_contract_{archetype}", archetype=archetype)

    # 1. Negotiate phase
    pkt_neg = _make_packet(
        seat_id="seat_1",
        phase_id="negotiate",
        round_no=2,
        public_board={"scores": {"seat_1": 10, "seat_2": 10}, "trust_streaks": {"seat_1": 1, "seat_2": 1}},
    )
    sub_neg = brain.decide(pkt_neg)
    assert sub_neg is not None
    assert sub_neg.action_type == "negotiate_speak"
    msg = sub_neg.payload["message"]
    assert isinstance(msg, str) and 1 <= len(msg) <= 240
    assert sub_neg.payload["declared_intent"] in ("trust", "betray", "counter", "undecided")
    assert sub_neg.inner_thought and ARCHETYPE_LABELS_ZH[archetype] in sub_neg.inner_thought
    _assert_valid_mental_model(sub_neg.mental_model)

    # 2. Choose phase with chips > 0
    pkt_choose_chips = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=3,
        public_board={
            "scores": {"seat_1": 20, "seat_2": 20},
            "chips_left": {"seat_1": 2, "seat_2": 2},
            "trust_streaks": {"seat_1": 2, "seat_2": 2},
        },
        private_state={"score": 20, "chips_left": 2},
    )
    sub_c1 = brain.decide(pkt_choose_chips)
    assert sub_c1 is not None
    assert sub_c1.action_type == "commit_choice"
    assert sub_c1.payload["choice"] in ("trust", "betray", "counter")
    assert isinstance(sub_c1.payload["use_double_stake"], bool)
    assert sub_c1.inner_thought
    _assert_valid_mental_model(sub_c1.mental_model)

    # 3. Choose phase with chips == 0 MUST NEVER set use_double_stake=True
    pkt_choose_zero = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=4,
        public_board={
            "scores": {"seat_1": 30, "seat_2": 30},
            "chips_left": {"seat_1": 0, "seat_2": 1},
            "trust_streaks": {"seat_1": 3, "seat_2": 3},
            "active_effects": [{"effect_id": "high_stakes_round", "label": "高倍对赌", "description": "收益翻倍"}],
        },
        private_state={"score": 30, "chips_left": 0},
        legal_actions=[
            ActionSpec(action_type="commit_choice", label="暗牌出招", params_schema=CHOOSE_SCHEMA_WITH_CHIP)
        ],
    )
    sub_c0 = brain.decide(pkt_choose_zero)
    assert sub_c0 is not None
    assert sub_c0.payload["choice"] in ("trust", "betray", "counter")
    assert sub_c0.payload["use_double_stake"] is False

    # 4. Choose phase when schema restricts `use_double_stake` to `const: False` even with chips > 0
    pkt_schema_lock = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=4,
        public_board={
            "scores": {"seat_1": 30, "seat_2": 30},
            "chips_left": {"seat_1": 2, "seat_2": 2},
            "trust_streaks": {"seat_1": 3, "seat_2": 3},
            "active_effects": [{"effect_id": "trust_insurance", "label": "信任保险", "description": "合作保底"}],
        },
        private_state={"score": 30, "chips_left": 2},
        legal_actions=[
            ActionSpec(action_type="commit_choice", label="暗牌出招", params_schema=CHOOSE_SCHEMA_NO_CHIP)
        ],
    )
    sub_lock = brain.decide(pkt_schema_lock)
    assert sub_lock is not None
    assert sub_lock.payload["use_double_stake"] is False

    # 5. Sudden-death round
    pkt_sd = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=7,
        public_board={
            "sudden_death_last_round": True,
            "scores": {"seat_1": 65, "seat_2": 60},
            "chips_left": {"seat_1": 1, "seat_2": 1},
            "trust_streaks": {"seat_1": 2, "seat_2": 2},
        },
        private_state={"score": 65, "chips_left": 1},
    )
    sub_sd = brain.decide(pkt_sd)
    assert sub_sd is not None
    assert sub_sd.payload["choice"] in ("trust", "betray", "counter")
    assert sub_sd.inner_thought and ("终局" in sub_sd.inner_thought or "最后" in sub_sd.inner_thought)
    _assert_valid_mental_model(sub_sd.mental_model)

    # 6. Trust insurance active effect
    pkt_ins = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=3,
        public_board={
            "scores": {"seat_1": 20, "seat_2": 20},
            "chips_left": {"seat_1": 2, "seat_2": 2},
            "active_effects": [{"effect_id": "trust_insurance", "label": "信任保险", "description": "选信任免扣分"}],
        },
        private_state={"score": 20, "chips_left": 2},
    )
    sub_ins = brain.decide(pkt_ins)
    assert sub_ins is not None
    assert sub_ins.inner_thought and "信任保险" in sub_ins.inner_thought
    _assert_valid_mental_model(sub_ins.mental_model)

    # 7. Post-game chat references score & persona
    pkt_pg = _make_packet(
        seat_id="seat_1",
        phase_id="post_game_chat",
        round_no=8,
        public_board={
            "scores": {"seat_1": 70, "seat_2": 60},
            "trust_counts": {"seat_1": 5, "seat_2": 4},
            "betray_counts": {"seat_1": 2, "seat_2": 3},
            "outcome": {"winner_seats": ["seat_1"], "reason": "超越及格线且总分最高"},
        },
        private_state={"score": 70, "chips_left": 0},
    )
    sub_pg = brain.decide(pkt_pg)
    assert sub_pg is not None
    assert sub_pg.action_type == "post_game_comment"
    comment = sub_pg.payload["comment"]
    assert isinstance(comment, str) and 1 <= len(comment) <= 240
    assert "70" in comment
    assert ARCHETYPE_LABELS_ZH[archetype] in comment
    _assert_valid_mental_model(sub_pg.mental_model)


# ============================================================================
# Archetype-Specific Game-Theory Behavior Tests
# ============================================================================


def test_tit_for_tat_counters_betrayal_punishes_counter_and_adapts_at_sudden_death() -> None:
    brain = TrustBetrayalBotBrain(seat_id="seat_1", match_id="m_tft_logic", archetype="tit_for_tat")

    # Round 1: starts with Trust, holds chip
    pkt_r1 = _make_packet(seat_id="seat_1", phase_id="choose", round_no=1)
    s1 = brain.decide(pkt_r1)
    assert s1 is not None
    assert s1.payload == {"choice": "trust", "use_double_stake": False}

    # Round 3: opponent trusted twice (streak >= 2) while tied -> Trust + x2 chip!
    hist_2_trusts = [
        {
            "round": 1,
            "pairs": [{"seat_a": "seat_1", "seat_b": "seat_2", "effective_a": "trust", "effective_b": "trust", "delta_a": 10, "delta_b": 10, "multiplier": 1, "double_a": False, "double_b": False, "fogged": False}],
        },
        {
            "round": 2,
            "pairs": [{"seat_a": "seat_1", "seat_b": "seat_2", "effective_a": "trust", "effective_b": "trust", "delta_a": 10, "delta_b": 10, "multiplier": 1, "double_a": False, "double_b": False, "fogged": False}],
        },
    ]
    pkt_r3 = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=3,
        public_board={
            "scores": {"seat_1": 20, "seat_2": 20},
            "trust_streaks": {"seat_1": 2, "seat_2": 2},
            "round_history": hist_2_trusts,
        },
        private_state={"score": 20, "chips_left": 2},
    )
    s3 = brain.decide(pkt_r3)
    assert s3 is not None
    assert s3.payload == {"choice": "trust", "use_double_stake": True}

    # Round 4: opponent betrayed in Round 3 and leads -> springs Counter (+15/-15) + x2 comeback!
    hist_betrayed = hist_2_trusts + [
        {
            "round": 3,
            "pairs": [{"seat_a": "seat_1", "seat_b": "seat_2", "effective_a": "trust", "effective_b": "betray", "delta_a": -20, "delta_b": 40, "multiplier": 2, "double_a": True, "double_b": False, "fogged": False}],
        }
    ]
    pkt_r4 = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=4,
        public_board={"scores": {"seat_1": 0, "seat_2": 60}, "round_history": hist_betrayed},
        private_state={"score": 0, "chips_left": 1},
    )
    s4 = brain.decide(pkt_r4)
    assert s4 is not None
    assert s4.payload == {"choice": "counter", "use_double_stake": True}

    # Opponent played counter last round -> Trust cleanly beats Counter (+10/-10)!
    hist_countered = hist_2_trusts + [
        {
            "round": 3,
            "pairs": [{"seat_a": "seat_1", "seat_b": "seat_2", "effective_a": "trust", "effective_b": "counter", "delta_a": 10, "delta_b": -10, "multiplier": 1, "double_a": False, "double_b": False, "fogged": False}],
        }
    ]
    pkt_vs_counter = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=4,
        public_board={"scores": {"seat_1": 30, "seat_2": 10}, "round_history": hist_countered},
        private_state={"score": 30, "chips_left": 1},
    )
    s_vc = brain.decide(pkt_vs_counter)
    assert s_vc is not None
    assert s_vc.payload["choice"] == "trust"

    # Sudden death last round when trailing vs trusting opponent -> comeback Betray!
    pkt_sd = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=7,
        public_board={
            "sudden_death_last_round": True,
            "scores": {"seat_1": 55, "seat_2": 60},
            "trust_streaks": {"seat_1": 2, "seat_2": 2},
            "round_history": hist_2_trusts,
        },
        private_state={"score": 55, "chips_left": 1},
    )
    s_sd = brain.decide(pkt_sd)
    assert s_sd is not None
    assert s_sd.payload["choice"] == "betray"


def test_generous_tft_forgives_single_betrayal_under_noise_and_counters_on_second() -> None:
    brain = TrustBetrayalBotBrain(seat_id="seat_1", match_id="m_gtft_logic", archetype="generous_tft")

    one_betray = [
        {
            "round": 1,
            "pairs": [{"seat_a": "seat_1", "seat_b": "seat_2", "effective_a": "trust", "effective_b": "betray", "delta_a": -10, "delta_b": 20, "multiplier": 1, "double_a": False, "double_b": False, "fogged": False}],
        }
    ]
    pkt_forgive_neg = _make_packet(
        seat_id="seat_1",
        phase_id="negotiate",
        round_no=2,
        public_board={"enable_signal_noise": True, "scores": {"seat_1": -10, "seat_2": 20}, "round_history": one_betray},
        private_state={"score": -10, "chips_left": 2},
    )
    sub_neg = brain.decide(pkt_forgive_neg)
    assert sub_neg is not None
    assert sub_neg.payload["declared_intent"] == "trust"
    assert "噪声" in sub_neg.payload["message"]

    pkt_forgive_choose = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=2,
        public_board={"enable_signal_noise": True, "scores": {"seat_1": -10, "seat_2": 20}, "round_history": one_betray},
        private_state={"score": -10, "chips_left": 2},
    )
    sub_c1 = brain.decide(pkt_forgive_choose)
    assert sub_c1 is not None
    assert sub_c1.payload["choice"] == "trust"

    # Betrayed a SECOND time -> springs Counter (+15/-15) instead of trading -5/-5!
    two_betrays = one_betray + [
        {
            "round": 2,
            "pairs": [{"seat_a": "seat_1", "seat_b": "seat_2", "effective_a": "trust", "effective_b": "betray", "delta_a": -10, "delta_b": 20, "multiplier": 1, "double_a": False, "double_b": False, "fogged": False}],
        }
    ]
    pkt_retaliate = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=3,
        public_board={"enable_signal_noise": True, "scores": {"seat_1": -20, "seat_2": 40}, "round_history": two_betrays},
        private_state={"score": -20, "chips_left": 2},
    )
    sub_c2 = brain.decide(pkt_retaliate)
    assert sub_c2 is not None
    assert sub_c2.payload["choice"] == "counter"


def test_opportunist_sweet_talks_backstabs_then_pivots_to_trust_vs_expected_counter() -> None:
    brain = TrustBetrayalBotBrain(seat_id="seat_1", match_id="m_opp_logic", archetype="opportunist")

    # Round 1: cooperates early to build trust
    pkt_r1 = _make_packet(seat_id="seat_1", phase_id="choose", round_no=1)
    s1 = brain.decide(pkt_r1)
    assert s1 is not None
    assert s1.payload["choice"] == "trust"

    # Round 4: opponent has trust streak >= 3 & declared trust -> sweet talks in negotiate, then x2 backstab in choose!
    hist_3 = [
        {
            "round": r,
            "pairs": [{"seat_a": "seat_1", "seat_b": "seat_2", "effective_a": "trust", "effective_b": "trust", "delta_a": 10, "delta_b": 10, "multiplier": 1, "double_a": False, "double_b": False, "fogged": False}],
        }
        for r in (1, 2, 3)
    ]
    common_pub = {
        "scores": {"seat_1": 30, "seat_2": 30},
        "trust_counts": {"seat_1": 3, "seat_2": 3},
        "trust_streaks": {"seat_1": 3, "seat_2": 3},
        "round_history": hist_3,
        "negotiations": [
            {"round": 4, "pair_idx": 0, "seat_id": "seat_2", "opponent_id": "seat_1", "message": "继续互信共赢！", "declared_intent": "trust"}
        ],
    }

    pkt_neg = _make_packet(seat_id="seat_1", phase_id="negotiate", round_no=4, public_board=common_pub, private_state={"score": 30, "chips_left": 2})
    sub_neg = brain.decide(pkt_neg)
    assert sub_neg is not None
    assert sub_neg.payload["declared_intent"] == "trust"
    assert sub_neg.inner_thought and "背叛" in sub_neg.inner_thought

    pkt_choose = _make_packet(seat_id="seat_1", phase_id="choose", round_no=4, public_board=common_pub, private_state={"score": 30, "chips_left": 2})
    sub_choose = brain.decide(pkt_choose)
    assert sub_choose is not None
    assert sub_choose.payload == {"choice": "betray", "use_double_stake": True}
    assert sub_choose.inner_thought and "暗藏杀机" in sub_choose.inner_thought

    # Round 5: right after betraying seat_2, predicts seat_2 will spring Counter -> pivots to Trust (+10/-10)!
    hist_4 = hist_3 + [
        {
            "round": 4,
            "pairs": [{"seat_a": "seat_1", "seat_b": "seat_2", "effective_a": "betray", "effective_b": "trust", "delta_a": 40, "delta_b": -20, "multiplier": 2, "double_a": True, "double_b": False, "fogged": False}],
        }
    ]
    pkt_r5 = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=5,
        public_board={"scores": {"seat_1": 70, "seat_2": 10}, "round_history": hist_4},
        private_state={"score": 70, "chips_left": 1},
    )
    sub_r5 = brain.decide(pkt_r5)
    assert sub_r5 is not None
    assert sub_r5.payload["choice"] == "trust"
    assert sub_r5.mental_model["predicted_move"]["seat_2"] == "counter"


def test_grim_trigger_holds_grudge_with_counter_and_outreads_counter_threat() -> None:
    brain = TrustBetrayalBotBrain(seat_id="seat_1", match_id="m_grim_logic", archetype="grim_trigger")

    # Loyal cooperator initially
    pkt_r1 = _make_packet(seat_id="seat_1", phase_id="choose", round_no=1)
    assert brain.decide(pkt_r1).payload["choice"] == "trust"  # type: ignore[union-attr]

    # Triggered by a single non-noise betrayal -> sets grudge & springs Counter vs betrayer!
    betrayed_hist = [
        {
            "round": 1,
            "pairs": [{"seat_a": "seat_1", "seat_b": "seat_2", "effective_a": "trust", "effective_b": "betray", "delta_a": -10, "delta_b": 20, "multiplier": 1, "double_a": False, "double_b": False, "fogged": False}],
        }
    ]
    pkt_punish = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=2,
        public_board={"scores": {"seat_1": -10, "seat_2": 20}, "round_history": betrayed_hist},
        private_state={"score": -10, "chips_left": 2},
    )
    sub_punish = brain.decide(pkt_punish)
    assert sub_punish is not None
    assert sub_punish.payload["choice"] == "counter"
    assert "seat_2" in brain.grudges

    # If the traitor openly threatens Counter -> out-reads Counter with Trust (+10/-10)!
    pkt_outread = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=3,
        public_board={
            "scores": {"seat_1": 5, "seat_2": 5},
            "round_history": betrayed_hist,
            "negotiations": [
                {"round": 3, "pair_idx": 0, "seat_id": "seat_2", "opponent_id": "seat_1", "message": "这轮我架反制抓你！", "declared_intent": "counter"}
            ],
        },
        private_state={"score": 5, "chips_left": 1},
    )
    sub_outread = brain.decide(pkt_outread)
    assert sub_outread is not None
    assert sub_outread.payload == {"choice": "trust", "use_double_stake": False}


def test_high_roller_aggressively_uses_double_stake_and_counters_leaked_betrayal() -> None:
    # 1. High roller slams double stake on trust_insurance
    pkt_hr = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=2,
        public_board={
            "scores": {"seat_1": 10, "seat_2": 10},
            "trust_streaks": {"seat_1": 1, "seat_2": 1},
            "active_effects": [{"effect_id": "trust_insurance", "label": "信任保险", "description": "信任保底"}],
        },
        private_state={"score": 10, "chips_left": 2},
    )
    sub_hr = decide_trust_betrayal_action(pkt_hr, archetype="high_roller")
    assert sub_hr is not None
    assert sub_hr.payload == {"choice": "trust", "use_double_stake": True}

    # 2. Hard leaked hint revealing opponent betrayal triggers Counter + ×2 ambush (+30/-30)!
    pkt_leak = _make_packet(
        seat_id="seat_1",
        phase_id="choose",
        round_no=3,
        public_board={
            "scores": {"seat_1": 20, "seat_2": 20},
            "active_effects": [{"effect_id": "blackbox_fog", "label": "黑匣迷雾", "description": "遮蔽历史"}],
        },
        private_state={
            "score": 20,
            "chips_left": 2,
            "leaked_hints": [{"target": "seat_2", "choice": "betray", "text": "线报显示 seat_2 本轮意图背叛"}],
        },
    )
    sub_leak = decide_trust_betrayal_action(pkt_leak, archetype="high_roller")
    assert sub_leak is not None
    assert sub_leak.payload == {"choice": "counter", "use_double_stake": True}
    assert sub_leak.mental_model["predicted_move"]["seat_2"] == "betray"


# ============================================================================
# RuleBotSeatAdapter Hook Verification
# ============================================================================


async def test_rule_bot_seat_adapter_delegates_trust_betrayal_cleanly() -> None:
    submitted: list[ActionSubmission] = []
    done = asyncio.Event()

    async def _submit(sid: str, sub: ActionSubmission, meta: dict[str, Any]) -> dict[str, Any]:
        assert meta.get("is_fallback") is False
        submitted.append(sub)
        done.set()
        return {"accepted": True}

    async def _noop(*args: Any, **kwargs: Any) -> None:
        return None

    cbs = AdapterCallbacks(
        submit_action=_submit,
        on_presence_changed=_noop,
        on_thinking_progress=_noop,
        on_usage_recorded=_noop,
        on_adapter_error=_noop,
        get_rules_prompt=lambda: "RULES",
        get_private_brief=lambda sid: "BRIEF",
        get_default_action=lambda sid: ActionInput(action_type="commit_choice", payload={"choice": "trust", "use_double_stake": False}),
    )

    bot = RuleBotSeatAdapter(callbacks=cbs)
    await bot.bind("m_tb_hook", "seat_1", "st_tok", {"delay_ms": 0, "archetype": "opportunist"})
    pkt = _make_packet(
        match_id="m_tb_hook",
        seat_id="seat_1",
        phase_id="negotiate",
        round_no=1,
    )
    await bot.on_turn_open(pkt)
    await asyncio.wait_for(done.wait(), timeout=3.0)
    await bot.unbind()

    assert len(submitted) == 1
    assert submitted[0].action_type == "negotiate_speak"
    assert submitted[0].payload["declared_intent"] == "trust"
    assert submitted[0].inner_thought and "诈术机会主义者" in submitted[0].inner_thought
    _assert_valid_mental_model(submitted[0].mental_model)


# ============================================================================
# Full E2E RuleBot Match Simulations (Auto-runs once `trust_betrayal` plugin exists)
# ============================================================================


@pytest.mark.parametrize("seat_count", [2, 4])
async def test_rule_bot_full_trust_betrayal_matches_zero_invalid_retries(
    tmp_path: Path,
    seat_count: int,
) -> None:
    pytest.importorskip("server.games.trust_betrayal.plugin")
    from server.app import create_app
    from server.config import load_settings
    from server.core.registry import PluginRegistry

    settings = load_settings(
        data_dir=tmp_path / f"data_tb_{seat_count}p",
        god_token="gt_tb_bot_sim_0123456789abcdef",
    )
    reg = PluginRegistry()
    reg.discover()
    assert "trust_betrayal" in reg.list_game_ids()

    app = create_app(settings=settings, registry=reg)
    async with app.router.lifespan_context(app):
        ctx = app.state.ctx
        actor, _ = await ctx.match_manager.create_match(
            game_id="trust_betrayal",
            title=f"TrustBetrayal RuleBot {seat_count}p",
            config={"enable_post_game_chat": True},
            seats_spec=[
                {
                    "seat_id": f"seat_{i}",
                    "display_name": f"博弈手{i}",
                    "adapter_type": "rule_bot",
                    "adapter_config": {"delay_ms": 0, "seed": 200 + i},
                }
                for i in range(1, seat_count + 1)
            ],
            seed=20261204,
            auto_start=True,
        )

        for _ in range(400):
            if actor.match.status == MatchStatus.FINISHED:
                break
            await asyncio.sleep(0.02)

        assert actor.match.status == MatchStatus.FINISHED, f"{seat_count}p match ended in {actor.match.status}"
        assert actor.match.outcome is not None
        for seat in actor.match.seats:
            assert seat.stats.invalid_retries == 0, (
                f"{seat.seat_id} incurred {seat.stats.invalid_retries} invalid_retries in {seat_count}p!"
            )
            mm = actor.mental_models.get(seat.seat_id)
            other_seat = "seat_2" if seat.seat_id == "seat_1" else "seat_1"
            _assert_valid_mental_model(mm, expected_other=other_seat)
        assert len(actor.inner_thoughts) >= seat_count
