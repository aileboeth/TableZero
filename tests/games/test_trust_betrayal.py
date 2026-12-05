"""Comprehensive unit and full-engine HTTP/WS tests for《信任与背叛》(`trust_betrayal`).

Covers:
1. Auto-discovery, GamePlugin protocol compliance, all 5 presets + `auto` (2p..6p),
   `p["id"] == p["preset_id"]`, config validation, L0/L1 prompts, `is_epoch_boundary`, `get_exited_seats`.
2. Berger round-robin pairing for 2p, 3p (odd bye +5 & zero wakeup), 4p, 5p, 6p,
   and odd/even alternating speaking order inside each pair.
3. Exact 3x3 payoff matrix (`TT=+10/+10`, `BT=+20/-10`, `TB=-10/+20`, `BB=-5/-5`,
   `CB=+15/-15`, `BC=-15/+15`, `CT=-15/+15`, `TC=+15/-15`, `CC=-5/-5`), single `×2`
   and dual `×4` double-stake chips (scaling negative scores too), rejecting `use_double_stake=True`
   when `chips_left == 0`, narrowed schema & 100%-valid `ActionSpec.examples`, and deep-copy state purity.
4. No-threshold highest-score-wins outcomes: negative-score winners, negative-score ties,
   counter comeback victories, and mutual-trust ties.
5. Fixed vs `fog_horizon` deterministic RNG end.
6. Signal Noise independent flipping (trust<->betray, counter->trust) + strict private
   `tb.noise_notice` isolation mid-game and reveal at `post_game_chat` / `game_over`.
7. All 5 God cards (`high_stakes_round`, `leak_thought`, `trust_insurance`,
   `blackbox_fog`, `sudden_death_alarm`) & phase rejection rules.
8. `PendingVisibility.HIDDEN` on `"choose"` + full MatchActor HTTP/WS zero-leakage audit
   + `post_game_chat` -> `game_over` (`FINISHED`).
"""

from __future__ import annotations

import copy
import json
import random
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import load_settings
from server.core.errors import GodInterventionRejectedError
from server.core.models import ActionInput, MatchStatus, PendingVisibility, TurnMode
from server.core.plugin_api import GamePlugin, StepContext
from server.core.registry import PluginRegistry
from server.games.trust_betrayal import PLUGIN, TrustBetrayalPlugin
from server.games.trust_betrayal.plugin import build_speaking_order, compute_round_pairs
from server.games.trust_betrayal.schema import PRESET_DEFINITIONS


def _ctx(seed: int = 42, round_no: int = 1, turn_seq: int = 1) -> StepContext:
    return StepContext(
        match_id="m_tb_test",
        round_no=round_no,
        turn_seq=turn_seq,
        rng=random.Random(seed),
    )


def _make_seats(n: int) -> list[dict[str, Any]]:
    return [
        {"seat_id": f"seat_{i}", "display_name": f"博弈者{i}号", "avatar_color": "#3B82F6"}
        for i in range(1, n + 1)
    ]


def _drain_ws_frames(ws: Any) -> list[dict[str, Any]]:
    ws.send_json({"type": "ping"})
    collected: list[dict[str, Any]] = []
    while True:
        frame = ws.receive_json()
        if frame.get("frame_type") == "pong" or frame.get("type") == "pong":
            break
        collected.append(frame)
    return collected


def _play_one_round(
    plugin: TrustBetrayalPlugin,
    state: dict[str, Any],
    choices: dict[str, tuple[str, bool]],
    *,
    ctx: StepContext,
    intents: dict[str, str] | None = None,
) -> tuple[dict[str, Any], list[Any]]:
    """Run negotiate (if enabled) -> choose -> resolve_round and return (new_state, resolve_events)."""
    cur = state
    if cur["phase_id"] == "negotiate":
        while cur["phase_id"] == "negotiate":
            pol = plugin.get_turn_policy(cur)
            assert pol.mode == TurnMode.SEQUENTIAL
            assert pol.pending_visibility == PendingVisibility.PUBLIC
            sid = pol.expected_seats[0]
            intent = (intents or {}).get(sid, "trust")
            act = ActionInput(
                action_type="negotiate_speak",
                payload={"message": f"{sid} 第{cur['round']}轮表态", "declared_intent": intent},
            )
            assert plugin.validate_action(cur, sid, act).ok
            cur = plugin.apply_action(cur, sid, act, ctx).state

    assert cur["phase_id"] == "choose"
    pol = plugin.get_turn_policy(cur)
    assert pol.mode == TurnMode.SIMULTANEOUS
    assert pol.pending_visibility == PendingVisibility.HIDDEN
    batch: dict[str, ActionInput] = {}
    for sid in pol.expected_seats:
        choice, use_double = choices.get(sid, ("trust", False))
        act = ActionInput(
            action_type="commit_choice",
            payload={"choice": choice, "use_double_stake": use_double},
        )
        assert plugin.validate_action(cur, sid, act).ok
        batch[sid] = act

    cur = plugin.resolve_batch(cur, batch, ctx).state
    assert cur["phase_id"] == "resolve_round"
    assert plugin.get_turn_policy(cur).mode == TurnMode.SYSTEM_AUTO
    res = plugin.advance_system_phase(cur, ctx)
    return res.state, res.events


# ---------------------------------------------------------------------------
# 1. Discovery, Manifest, All 5 Presets + Auto, Prompts & Protocol Hooks
# ---------------------------------------------------------------------------


def test_discovery_manifest_presets_auto_and_prompts() -> None:
    assert isinstance(PLUGIN, GamePlugin)
    reg = PluginRegistry()
    discovered = reg.discover()
    assert "trust_betrayal" in discovered

    tb = reg.get("trust_betrayal")
    m = tb.manifest
    assert m.game_id == "trust_betrayal"
    assert m.ui_bundle_id == "trust_betrayal"
    assert m.name == "信任与背叛"
    assert m.version == "1.0.0"
    assert m.min_players == 2
    assert m.max_players == 6
    assert m.tags == ["博弈论", "囚徒困境", "心理谈判", "1v1/锦标赛"]
    assert m.factions == [{"id": "solo", "label": "博弈席位"}]
    assert m.supports_mental_model is True
    assert set(m.mental_model_schema["properties"].keys()) == {
        "trust_map",
        "predicted_move",
        "strategy_note",
    }
    assert len(m.god_cards) == 5
    assert {c.card_id for c in m.god_cards} == {
        "high_stakes_round",
        "leak_thought",
        "trust_insurance",
        "blackbox_fog",
        "sudden_death_alarm",
    }

    # Verify all 5 presets and id == preset_id
    assert len(m.presets) == 5
    preset_ids = [p["id"] for p in m.presets]
    assert preset_ids == [
        "duel_1v1_classic",
        "duel_1v1_fixed10",
        "duel_1v1_noisy",
        "arena_4p_robin",
        "arena_6p_robin",
    ]
    for p in m.presets:
        assert p["id"] == p["preset_id"]
        assert p["config"]["preset_id"] == p["id"]
        n = p["recommended_players"]
        cfg = tb.validate_config({"preset_id": p["id"]}, n)
        assert cfg == p["config"]

    # Verify "auto" mapping for 2p, 3p, 4p, 5p, 6p
    assert tb.validate_config({"preset_id": "auto"}, 2)["preset_id"] == "duel_1v1_classic"
    assert tb.validate_config({"preset_id": "auto"}, 3)["preset_id"] == "arena_4p_robin"
    assert tb.validate_config({"preset_id": "auto"}, 4)["preset_id"] == "arena_4p_robin"
    assert tb.validate_config({"preset_id": "auto"}, 5)["preset_id"] == "arena_6p_robin"
    assert tb.validate_config({"preset_id": "auto"}, 6)["preset_id"] == "arena_6p_robin"

    # Config schema exposes all 10 fields with Chinese titles & descriptions (no pass_threshold)
    schema_props = m.config_schema["properties"]
    expected_cfg_keys = {
        "preset_id",
        "end_mode",
        "min_rounds",
        "max_rounds",
        "end_chance_after_min",
        "double_stake_chips",
        "enable_negotiation",
        "enable_signal_noise",
        "noise_probability",
        "enable_post_game_chat",
    }
    assert expected_cfg_keys.issubset(schema_props.keys())
    assert "pass_threshold" not in schema_props
    for k in expected_cfg_keys:
        assert schema_props[k].get("title")
        assert schema_props[k].get("description")

    # Legacy `pass_threshold` passed by old callers is safely ignored without failing validation
    legacy_cfg = tb.validate_config({"preset_id": "duel_1v1_classic", "pass_threshold": 55}, 2)
    assert "pass_threshold" not in legacy_cfg

    # Invalid configs rejected
    with pytest.raises(ValueError):
        tb.validate_config({}, 1)
    with pytest.raises(ValueError):
        tb.validate_config({}, 7)
    with pytest.raises(ValueError):
        tb.validate_config({"preset_id": "nonexistent"}, 2)
    with pytest.raises(ValueError):
        tb.validate_config({"min_rounds": 10, "max_rounds": 5}, 2)

    # L0 rules prompt & L1 private brief
    cfg_noisy = tb.validate_config({"preset_id": "duel_1v1_noisy"}, 2)
    rules = tb.render_rules_prompt(cfg_noisy, _make_seats(2))
    assert "+10 / +10" in rules
    assert "+20 / -10" in rules
    assert "-5 / -5" in rules
    assert "+15 / -15" in rules
    assert "反制" in rules
    assert "无及格线" in rules
    assert "严禁修改" in rules
    assert "信号噪声" in rules
    assert "15%" in rules

    st = tb.init_state(_make_seats(2), cfg_noisy, _ctx(1)).state
    brief = tb.render_private_brief(st, "seat_1")
    assert "seat_1" in brief
    assert "无及格线" in brief
    assert "反制" in brief
    assert "噪声提醒" in brief

    # Check exact ViewProjection field contracts for seat & god
    v1_init = tb.render_view(st, "seat_1")
    vg_init = tb.render_view(st, "god")
    expected_public_keys = {
        "round",
        "phase_id",
        "phase_label",
        "preset_id",
        "end_mode",
        "min_rounds",
        "max_rounds",
        "enable_negotiation",
        "enable_signal_noise",
        "noise_probability",
        "sudden_death_last_round",
        "seat_order",
        "scores",
        "chips_left",
        "trust_counts",
        "betray_counts",
        "counter_counts",
        "trust_streaks",
        "fogged_rounds",
        "current_pairs",
        "bye_seat",
        "speaking_order",
        "current_speaker",
        "negotiations",
        "round_history",
        "active_effects",
        "post_game_comments",
        "outcome",
    }
    assert set(v1_init.public_board.keys()) == expected_public_keys
    assert set(vg_init.public_board.keys()) == expected_public_keys
    assert set(v1_init.private_state.keys()) == {
        "seat_id",
        "score",
        "chips_left",
        "current_opponent",
        "my_history",
        "noise_notices",
        "leaked_hints",
    }
    assert set(vg_init.private_state.keys()) == {
        "all_seats",
        "true_round_history",
        "payoff_matrix",
    }
    assert set(vg_init.private_state["all_seats"]["seat_1"].keys()) == {
        "score",
        "chips_left",
        "trust_count",
        "betray_count",
        "counter_count",
        "trust_streak",
    }
    assert vg_init.private_state["payoff_matrix"] == {
        "TT": [10, 10],
        "BT": [20, -10],
        "TB": [-10, 20],
        "BB": [-5, -5],
        "CB": [15, -15],
        "BC": [-15, 15],
        "CT": [-15, 15],
        "TC": [15, -15],
        "CC": [-5, -5],
    }

    # Epoch boundary & exited seats
    assert tb.is_epoch_boundary("resolve_round", "negotiate", st) is True
    assert tb.is_epoch_boundary("resolve_round", "choose", st) is True
    assert tb.is_epoch_boundary("negotiate", "choose", st) is False
    assert tb.is_epoch_boundary("resolve_round", "post_game_chat", st) is False
    assert tb.get_exited_seats(st) == []


# ---------------------------------------------------------------------------
# 2. Berger Round-Robin Pairing (2p..6p), Odd BYE +5, & Alternating Order
# ---------------------------------------------------------------------------


def test_berger_round_robin_2p_3p_4p_5p_6p_and_odd_bye_zero_wakeup() -> None:
    plugin = TrustBetrayalPlugin()

    # 2p: always [[seat_1, seat_2]], alternating speaking order on odd/even rounds
    s2 = ["seat_1", "seat_2"]
    p1, b1 = compute_round_pairs(s2, 1)
    p2, b2 = compute_round_pairs(s2, 2)
    assert p1 == [["seat_1", "seat_2"]] and b1 is None
    assert p2 == [["seat_1", "seat_2"]] and b2 is None
    assert build_speaking_order(p1, 1) == ["seat_1", "seat_2"]
    assert build_speaking_order(p2, 2) == ["seat_2", "seat_1"]

    # 4p: 3 rounds cover all C(4,2) = 6 distinct pairs, zero byes
    s4 = [f"seat_{i}" for i in range(1, 5)]
    seen_4: set[tuple[str, str]] = set()
    for r in range(1, 4):
        pairs, bye = compute_round_pairs(s4, r)
        assert bye is None
        assert len(pairs) == 2
        for a, b in pairs:
            seen_4.add((a, b))
    assert len(seen_4) == 6

    # 6p: 5 rounds cover all C(6,2) = 15 distinct pairs, zero byes
    s6 = [f"seat_{i}" for i in range(1, 7)]
    seen_6: set[tuple[str, str]] = set()
    for r in range(1, 6):
        pairs, bye = compute_round_pairs(s6, r)
        assert bye is None
        assert len(pairs) == 3
        for a, b in pairs:
            seen_6.add((a, b))
    assert len(seen_6) == 15

    # 5p: 5 rounds cover all C(5,2) = 10 pairs and every seat gets exactly 1 bye
    s5 = [f"seat_{i}" for i in range(1, 6)]
    seen_5: set[tuple[str, str]] = set()
    byes_5: list[str] = []
    for r in range(1, 6):
        pairs, bye = compute_round_pairs(s5, r)
        assert bye is not None
        byes_5.append(bye)
        assert len(pairs) == 2
        for a, b in pairs:
            assert bye not in (a, b)
            seen_5.add((a, b))
    assert sorted(byes_5) == sorted(s5)
    assert len(seen_5) == 10

    # 3p full gameplay test: bye seat is NEVER woken in negotiate or choose and gets +5 each bye round!
    st = plugin.init_state(
        _make_seats(3),
        {
            "preset_id": "auto",
            "end_mode": "fixed",
            "min_rounds": 3,
            "max_rounds": 3,
            "enable_negotiation": True,
            "enable_post_game_chat": False,
        },
        _ctx(11),
    ).state

    observed_byes: list[str] = []
    ctx = _ctx(12)
    for r in range(1, 4):
        bye = st["bye_seat"]
        assert bye is not None
        observed_byes.append(bye)
        # Bye seat NOT in speaking_order and has no legal actions during negotiate
        assert bye not in st["speaking_order"]
        assert plugin.get_legal_actions(st, bye) == []
        # Bye seat's private_state.current_opponent is None
        assert plugin.render_view(st, bye).private_state["current_opponent"] is None

        # Finish negotiate for the 2 active seats
        while st["phase_id"] == "negotiate":
            sp = plugin.get_turn_policy(st).expected_seats[0]
            assert sp != bye
            st = plugin.apply_action(
                st,
                sp,
                ActionInput(
                    action_type="negotiate_speak",
                    payload={"message": "合作共赢", "declared_intent": "trust"},
                ),
                ctx,
            ).state

        # In choose, bye seat is NOT in expected_seats and gets rejected if trying to act
        choose_pol = plugin.get_turn_policy(st)
        assert bye not in choose_pol.expected_seats
        assert len(choose_pol.expected_seats) == 2
        assert plugin.get_legal_actions(st, bye) == []
        assert plugin.validate_action(
            st,
            bye,
            ActionInput(action_type="commit_choice", payload={"choice": "trust", "use_double_stake": False}),
        ).ok is False

        batch = {
            sid: ActionInput(action_type="commit_choice", payload={"choice": "trust", "use_double_stake": False})
            for sid in choose_pol.expected_seats
        }
        st = plugin.resolve_batch(st, batch, ctx).state
        res = plugin.advance_system_phase(st, ctx)
        st = res.state
        resolved_ev = next(e for e in res.events if e.event_type == "tb.round_resolved")
        assert resolved_ev.payload["bye_seat"] == bye
        assert resolved_ev.payload["bye_delta"] == 5

    # After 3 rounds of mutual trust + 1 bye each: every seat played 2 TT (+20) + 1 bye (+5) = 25!
    assert sorted(observed_byes) == ["seat_1", "seat_2", "seat_3"]
    assert st["scores"] == {"seat_1": 25, "seat_2": 25, "seat_3": 25}
    assert st["phase_id"] == "game_over"


# ---------------------------------------------------------------------------
# 3. Exact Payoff Math, Double-Stake Chips (×2 / ×4), Schema Narrowing & Purity
# ---------------------------------------------------------------------------


def test_payoff_matrix_double_stake_chips_validation_and_purity() -> None:
    plugin = TrustBetrayalPlugin()
    st = plugin.init_state(
        _make_seats(2),
        {
            "preset_id": "duel_1v1_fixed10",
            "end_mode": "fixed",
            "min_rounds": 9,
            "max_rounds": 9,
            "double_stake_chips": 2,
            "enable_negotiation": False,
            "enable_post_game_chat": False,
        },
        _ctx(21),
    ).state

    ctx = _ctx(22)

    # Verify purity, 3-move choice enum & 100% legal examples while chips_left == 2
    specs = plugin.get_legal_actions(st, "seat_1")
    assert len(specs) == 1
    assert specs[0].params_schema["properties"]["choice"]["enum"] == ["trust", "betray", "counter"]
    assert True in specs[0].params_schema["properties"]["use_double_stake"]["enum"]
    for ex in specs[0].examples:
        assert plugin.validate_action(
            st, "seat_1", ActionInput(action_type=specs[0].action_type, payload=ex)
        ).ok

    # Round 1: TT (1x) -> (+10, +10) => (10, 10)
    snap_before = copy.deepcopy(st)
    st, _ = _play_one_round(plugin, st, {"seat_1": ("trust", False), "seat_2": ("trust", False)}, ctx=ctx)
    assert snap_before["round"] == 1 and snap_before["scores"] == {"seat_1": 0, "seat_2": 0}
    assert st["scores"] == {"seat_1": 10, "seat_2": 10}
    assert st["trust_counts"] == {"seat_1": 1, "seat_2": 1}
    assert st["trust_streaks"] == {"seat_1": 1, "seat_2": 1}

    # Round 2: BT (1x) -> (+20, -10) => (30, 0)
    st, _ = _play_one_round(plugin, st, {"seat_1": ("betray", False), "seat_2": ("trust", False)}, ctx=ctx)
    assert st["scores"] == {"seat_1": 30, "seat_2": 0}
    assert st["trust_streaks"] == {"seat_1": 0, "seat_2": 2}

    # Round 3: TB with seat_2 single double-stake (×2) -> (-20, +40) => (10, 40)
    st, ev3 = _play_one_round(plugin, st, {"seat_1": ("trust", False), "seat_2": ("betray", True)}, ctx=ctx)
    assert st["scores"] == {"seat_1": 10, "seat_2": 40}
    assert st["chips_left"] == {"seat_1": 2, "seat_2": 1}
    r3_pair = next(e for e in ev3 if e.event_type == "tb.round_resolved").payload["pairs"][0]
    assert r3_pair["multiplier"] == 2
    assert r3_pair["double_a"] is False and r3_pair["double_b"] is True

    # Round 4: BB (1x) -> (-5, -5) => (5, 35)
    st, _ = _play_one_round(plugin, st, {"seat_1": ("betray", False), "seat_2": ("betray", False)}, ctx=ctx)
    assert st["scores"] == {"seat_1": 5, "seat_2": 35}

    # Round 5: CB with BOTH using double-stake (×4) -> (+60, -60) => (65, -25) (negative score + scaling!)
    st, ev5 = _play_one_round(plugin, st, {"seat_1": ("counter", True), "seat_2": ("betray", True)}, ctx=ctx)
    assert st["scores"] == {"seat_1": 65, "seat_2": -25}
    assert st["chips_left"] == {"seat_1": 1, "seat_2": 0}
    assert st["counter_counts"] == {"seat_1": 1, "seat_2": 0}
    r5_pair = next(e for e in ev5 if e.event_type == "tb.round_resolved").payload["pairs"][0]
    assert r5_pair["multiplier"] == 4

    # Round 6: seat_2 has chips_left == 0 -> schema narrowed to [False] and use_double_stake=True REJECTED!
    s2_spec = plugin.get_legal_actions(st, "seat_2")[0]
    assert s2_spec.params_schema["properties"]["use_double_stake"]["enum"] == [False]
    for ex in s2_spec.examples:
        assert plugin.validate_action(
            st, "seat_2", ActionInput(action_type=s2_spec.action_type, payload=ex)
        ).ok

    rej = plugin.validate_action(
        st,
        "seat_2",
        ActionInput(action_type="commit_choice", payload={"choice": "counter", "use_double_stake": True}),
    )
    assert rej.ok is False
    assert "筹码" in rej.reason
    assert "false" in rej.hint.lower()

    # Round 6: BC (1x) -> (-15, +15) => (50, -10)
    st, _ = _play_one_round(plugin, st, {"seat_1": ("betray", False), "seat_2": ("counter", False)}, ctx=ctx)
    assert st["scores"] == {"seat_1": 50, "seat_2": -10}

    # Round 7: CT (1x) -> (-15, +15) => (35, 5)
    st, _ = _play_one_round(plugin, st, {"seat_1": ("counter", False), "seat_2": ("trust", False)}, ctx=ctx)
    assert st["scores"] == {"seat_1": 35, "seat_2": 5}

    # Round 8: TC (1x) -> (+15, -15) => (50, -10)
    st, _ = _play_one_round(plugin, st, {"seat_1": ("trust", False), "seat_2": ("counter", False)}, ctx=ctx)
    assert st["scores"] == {"seat_1": 50, "seat_2": -10}

    # Round 9: CC with seat_1 double-stake (×2) -> (-10, -10) => (40, -20) (negative mutual counter scales!)
    st, _ = _play_one_round(plugin, st, {"seat_1": ("counter", True), "seat_2": ("counter", False)}, ctx=ctx)
    assert st["scores"] == {"seat_1": 40, "seat_2": -20}
    assert st["counter_counts"] == {"seat_1": 3, "seat_2": 3}
    assert st["phase_id"] == "game_over"


# ---------------------------------------------------------------------------
# 4. No-Threshold Highest-Score-Wins Outcomes (Including Negative Scores & Ties)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "round_moves,expected_scores,expected_winners",
    [
        # Mutual betrayal 3 rounds -> (-15, -15): negative scores allowed, tie shares co-victory!
        (
            [("betray", "betray"), ("betray", "betray"), ("betray", "betray")],
            {"seat_1": -15, "seat_2": -15},
            ["seat_1", "seat_2"],
        ),
        # Both end strictly negative (-5 vs -35): higher negative score (-5) wins cleanly!
        (
            [
                ("betray", "betray"),
                ("counter", "counter"),
                ("betray", "betray"),
                ("betray", "betray"),
                ("trust", "counter"),
            ],
            {"seat_1": -5, "seat_2": -35},
            ["seat_1"],
        ),
        # Counter comeback against repeat betrayer: R1 BT (+20,-10), R2 BC (+5,+5), R3 BC (-10,+20)
        (
            [("betray", "trust"), ("betray", "counter"), ("betray", "counter")],
            {"seat_1": -10, "seat_2": 20},
            ["seat_2"],
        ),
        # Mutual trust tie (+30, +30) -> co-win!
        (
            [("trust", "trust"), ("trust", "trust"), ("trust", "trust")],
            {"seat_1": 30, "seat_2": 30},
            ["seat_1", "seat_2"],
        ),
    ],
)
def test_highest_score_wins_including_negative_scores_and_ties(
    round_moves: list[tuple[str, str]],
    expected_scores: dict[str, int],
    expected_winners: list[str],
) -> None:
    plugin = TrustBetrayalPlugin()
    n_rounds = len(round_moves)
    st = plugin.init_state(
        _make_seats(2),
        {
            "preset_id": "duel_1v1_fixed10",
            "end_mode": "fixed",
            "min_rounds": n_rounds,
            "max_rounds": n_rounds,
            "enable_negotiation": False,
            "enable_post_game_chat": False,
        },
        _ctx(31),
    ).state

    ctx = _ctx(32)
    for m1, m2 in round_moves:
        st, _ = _play_one_round(plugin, st, {"seat_1": (m1, False), "seat_2": (m2, False)}, ctx=ctx)

    assert st["phase_id"] == "game_over"
    assert st["scores"] == expected_scores
    outcome = plugin.check_outcome(st)
    assert outcome is not None
    assert outcome.winner_seats == expected_winners
    assert outcome.winner_factions == ["solo"]
    assert outcome.summary_stats["counter_counts"] == st["counter_counts"]


# ---------------------------------------------------------------------------
# 5. Fixed vs Fog Horizon Deterministic RNG End
# ---------------------------------------------------------------------------


def test_fixed_vs_fog_horizon_deterministic_rng() -> None:
    plugin = TrustBetrayalPlugin()

    def _run_fog(seed: int, end_chance: float = 0.5) -> int:
        st = plugin.init_state(
            _make_seats(2),
            {
                "preset_id": "duel_1v1_classic",
                "end_mode": "fog_horizon",
                "min_rounds": 4,
                "max_rounds": 9,
                "end_chance_after_min": end_chance,
                "enable_negotiation": False,
                "enable_post_game_chat": False,
            },
            _ctx(seed),
        ).state
        ctx = _ctx(seed)
        while st["phase_id"] != "game_over":
            st, _ = _play_one_round(
                plugin,
                st,
                {"seat_1": ("trust", False), "seat_2": ("trust", False)},
                ctx=ctx,
            )
        return int(st["round"])

    # Identical seed produces byte-identical end round
    r_a = _run_fog(seed=777)
    r_b = _run_fog(seed=777)
    assert r_a == r_b
    assert 4 <= r_a <= 9

    # Zero chance always reaches exact max_rounds ceiling (9)
    assert _run_fog(seed=100, end_chance=0.0) == 9
    # 1.0 chance always terminates immediately on min_rounds (4)
    assert _run_fog(seed=100, end_chance=1.0) == 4


# ---------------------------------------------------------------------------
# 6. Signal Noise Flipping & Strict Private `tb.noise_notice` Isolation
# ---------------------------------------------------------------------------


def test_signal_noise_private_notice_isolation_and_post_game_reveal() -> None:
    plugin = TrustBetrayalPlugin()

    # Pick a deterministic RNG seed where seat_1 flips on Round 1 and seat_2 does NOT flip!
    # At noise_probability=0.4, find seed where first random() < 0.4 and second random() >= 0.4.
    chosen_seed = None
    for candidate in range(1, 500):
        rng = random.Random(candidate)
        if rng.random() < 0.4 and rng.random() >= 0.4:
            chosen_seed = candidate
            break
    assert chosen_seed is not None

    st = plugin.init_state(
        _make_seats(2),
        {
            "preset_id": "duel_1v1_noisy",
            "end_mode": "fixed",
            "min_rounds": 3,
            "max_rounds": 3,
            "enable_negotiation": False,
            "enable_signal_noise": True,
            "noise_probability": 0.4,
            "enable_post_game_chat": True,
        },
        _ctx(1),
    ).state

    # Round 1: Both intend "trust", but seat_1 flips to "betray" due to noise!
    st, r1_events = _play_one_round(
        plugin,
        st,
        {"seat_1": ("trust", False), "seat_2": ("trust", False)},
        ctx=_ctx(chosen_seed),
    )

    # seat_1 flipped trust -> betray, so effective is (betray, trust) -> (+20, -10)
    assert st["scores"] == {"seat_1": 20, "seat_2": -10}

    # Verify private tb.noise_notice emitted ONLY to seat_1!
    noise_evs = [e for e in r1_events if e.event_type == "tb.noise_notice"]
    assert len(noise_evs) == 1
    assert noise_evs[0].visibility.scope == "seats"
    assert noise_evs[0].visibility.seat_ids == ["seat_1"]
    assert noise_evs[0].payload["intended"] == "trust"
    assert noise_evs[0].payload["effective"] == "betray"

    # Verify public tb.round_resolved NEVER mentions noise_a / noise_b / intended
    pub_ev = next(e for e in r1_events if e.event_type == "tb.round_resolved")
    pair0 = pub_ev.payload["pairs"][0]
    assert "noise_a" not in pair0 and "noise_b" not in pair0
    assert "intended_a" not in pair0 and "intended_b" not in pair0

    # Verify mid-game views:
    # - seat_1 sees its own noise_notice and my_history[0].noise_flipped == True,
    #   but public_board.round_history omits noise_a/noise_b!
    v1 = plugin.render_view(st, "seat_1")
    assert len(v1.private_state["noise_notices"]) == 1
    assert v1.private_state["my_history"][0]["intended"] == "trust"
    assert v1.private_state["my_history"][0]["effective"] == "betray"
    assert v1.private_state["my_history"][0]["noise_flipped"] is True
    assert "noise_a" not in v1.public_board["round_history"][0]["pairs"][0]

    # - seat_2 (opponent) sees ZERO noise_notices and ZERO indication seat_1 flipped!
    v2 = plugin.render_view(st, "seat_2")
    assert v2.private_state["noise_notices"] == []
    assert v2.private_state["my_history"][0]["noise_flipped"] is False
    assert "noise_a" not in v2.public_board["round_history"][0]["pairs"][0]
    assert "noise_b" not in v2.public_board["round_history"][0]["pairs"][0]

    # - God sees full true_round_history AND unmasked noise_a/noise_b!
    vg = plugin.render_view(st, "god")
    assert vg.private_state["true_round_history"][0]["pairs"][0]["intended_a"] == "trust"
    assert vg.private_state["true_round_history"][0]["pairs"][0]["effective_a"] == "betray"
    assert vg.private_state["true_round_history"][0]["pairs"][0]["noise_a"] is True
    assert vg.private_state["true_round_history"][0]["pairs"][0]["noise_b"] is False
    assert vg.public_board["round_history"][0]["pairs"][0]["noise_a"] is True

    # Round 2: seat_1 intends "counter" and flips to "trust" under same deterministic seed!
    st, r2_events = _play_one_round(
        plugin,
        st,
        {"seat_1": ("counter", False), "seat_2": ("betray", False)},
        ctx=_ctx(chosen_seed),
    )
    r2_noise = [e for e in r2_events if e.event_type == "tb.noise_notice"]
    assert len(r2_noise) == 1
    assert r2_noise[0].payload["intended"] == "counter"
    assert r2_noise[0].payload["effective"] == "trust"

    # Finish Round 3 -> enters `post_game_chat`: noise_a/noise_b NOW revealed to seat_2!
    ctx_rest = _ctx(999)
    st, _ = _play_one_round(plugin, st, {"seat_1": ("trust", False), "seat_2": ("trust", False)}, ctx=ctx_rest)
    assert st["phase_id"] == "post_game_chat"
    v2_after = plugin.render_view(st, "seat_2")
    assert v2_after.public_board["round_history"][0]["pairs"][0]["noise_a"] is True
    assert v2_after.public_board["round_history"][0]["pairs"][0]["noise_b"] is False


# ---------------------------------------------------------------------------
# 7. All 5 God Event Cards & Phase Guards
# ---------------------------------------------------------------------------


def test_all_five_god_cards_and_phase_validation() -> None:
    plugin = TrustBetrayalPlugin()
    st = plugin.init_state(
        _make_seats(2),
        {
            "preset_id": "duel_1v1_fixed10",
            "end_mode": "fixed",
            "min_rounds": 8,
            "max_rounds": 8,
            "double_stake_chips": 2,
            "enable_negotiation": True,
            "enable_post_game_chat": True,
        },
        _ctx(51),
    ).state
    ctx = _ctx(52)

    # Card 1: `high_stakes_round` (×2) stacked with dual double-stake (×4) = ×8!
    snap_before = copy.deepcopy(st)
    res_hs = plugin.apply_god_card(st, "high_stakes_round", {}, ctx)
    assert st == snap_before  # deep-copy purity
    st = res_hs.state
    st, ev1 = _play_one_round(
        plugin,
        st,
        {"seat_1": ("trust", True), "seat_2": ("trust", True)},
        ctx=ctx,
    )
    assert st["scores"] == {"seat_1": 80, "seat_2": 80}
    assert next(e for e in ev1 if e.event_type == "tb.round_resolved").payload["pairs"][0]["multiplier"] == 8

    # Card 2: `leak_thought` (explicit seat_1 + random seat) populates `leaked_hints` in seat private_state
    st = plugin.apply_god_card(st, "leak_thought", {"target_seat_id": "seat_1"}, ctx).state
    st = plugin.apply_god_card(st, "leak_thought", {}, ctx).state
    v2 = plugin.render_view(st, "seat_2")
    assert len(v2.private_state["leaked_hints"]) == 2
    assert v2.private_state["leaked_hints"][0]["target_seat_id"] == "seat_1"
    assert v2.private_state["leaked_hints"][0]["trust_count"] == 1
    assert v2.private_state["leaked_hints"][0]["betray_count"] == 0
    assert v2.private_state["leaked_hints"][0]["counter_count"] == 0

    # Card 3: `trust_insurance` protects betrayed trust victim from -10 (sets delta to 0)
    # Card 4: `blackbox_fog` hides effective_a/effective_b, deltas, multiplier, double, insurance,
    # AND keeps public_board scores/counts/streaks/chips + seat my_history delta un-leaked mid-game!
    st = plugin.apply_god_card(st, "trust_insurance", {}, ctx).state
    st = plugin.apply_god_card(st, "blackbox_fog", {}, ctx).state
    st, ev2 = _play_one_round(
        plugin,
        st,
        {"seat_1": ("trust", True), "seat_2": ("betray", False)},
        ctx=ctx,
    )
    # seat_1 was betrayed while trusting (with double ×2) -> insured (delta=0); seat_2 gets +20*2 = +40!
    assert st["scores"] == {"seat_1": 80, "seat_2": 120}
    pub_r2 = next(e for e in ev2 if e.event_type == "tb.round_resolved")
    pair_r2 = pub_r2.payload["pairs"][0]
    assert pair_r2["fogged"] is True
    assert pair_r2["effective_a"] is None and pair_r2["effective_b"] is None
    assert pair_r2["delta_a"] is None and pair_r2["delta_b"] is None
    assert pair_r2["multiplier"] is None
    assert pair_r2["double_a"] is None and pair_r2["double_b"] is None
    assert pair_r2["insurance_a"] is None and pair_r2["insurance_b"] is None
    # Public scores in event exclude fogged Round 2 (still Round 1's 80/80!)
    assert pub_r2.payload["scores"] == {"seat_1": 80, "seat_2": 80}
    assert pub_r2.payload["fogged_rounds"] == [2]
    # Public summary text must NOT leak move labels, deltas, or multipliers under fog
    assert "信任" not in pub_r2.summary_text and "背叛" not in pub_r2.summary_text
    assert "+40" not in pub_r2.summary_text and "×2" not in pub_r2.summary_text

    # Mid-game seat views mask Round 2 choices, deltas, counts, streaks, scores, and my_history delta!
    v1_r2 = plugin.render_view(st, "seat_1")
    v2_r2 = plugin.render_view(st, "seat_2")
    vg_r2 = plugin.render_view(st, "god")
    for sv, sid in ((v1_r2, "seat_1"), (v2_r2, "seat_2")):
        pb_s = sv.public_board
        assert pb_s["scores"] == {"seat_1": 80, "seat_2": 80}
        assert pb_s["trust_counts"] == {"seat_1": 1, "seat_2": 1}
        assert pb_s["betray_counts"] == {"seat_1": 0, "seat_2": 0}
        assert pb_s["counter_counts"] == {"seat_1": 0, "seat_2": 0}
        assert pb_s["trust_streaks"] == {"seat_1": 1, "seat_2": 1}
        assert pb_s["chips_left"] == {"seat_1": 1, "seat_2": 1}  # excludes fogged R2 double chip!
        assert pb_s["fogged_rounds"] == [2]
        assert sv.private_state["score"] == 80
        assert sv.private_state["my_history"][1]["fogged"] is True
        assert sv.private_state["my_history"][1]["delta"] is None
        seat_r2_hist = pb_s["round_history"][1]["pairs"][0]
        assert seat_r2_hist["effective_a"] is None and seat_r2_hist["effective_b"] is None
        assert seat_r2_hist["delta_a"] is None and seat_r2_hist["delta_b"] is None
        assert seat_r2_hist["multiplier"] is None
        assert seat_r2_hist["double_a"] is None and seat_r2_hist["double_b"] is None
        assert seat_r2_hist["insurance_a"] is None and seat_r2_hist["insurance_b"] is None
    # Each seat's OWN private chips_left remains authoritative so legal_actions stays accurate
    assert v1_r2.private_state["chips_left"] == 0
    assert v2_r2.private_state["chips_left"] == 1

    # God view keeps 100% unmasked choices, deltas, multiplier, insurance, scores & counts!
    assert vg_r2.public_board["scores"] == {"seat_1": 80, "seat_2": 120}
    assert vg_r2.public_board["trust_counts"] == {"seat_1": 2, "seat_2": 1}
    assert vg_r2.public_board["betray_counts"] == {"seat_1": 0, "seat_2": 1}
    god_r2_hist = vg_r2.public_board["round_history"][1]["pairs"][0]
    god_r2_true = vg_r2.private_state["true_round_history"][1]["pairs"][0]
    assert god_r2_hist["effective_a"] == "trust" and god_r2_hist["effective_b"] == "betray"
    assert god_r2_hist["delta_a"] == 0 and god_r2_hist["delta_b"] == 40
    assert god_r2_hist["multiplier"] == 2
    assert god_r2_hist["double_a"] is True and god_r2_hist["double_b"] is False
    assert god_r2_hist["insurance_a"] is True and god_r2_hist["insurance_b"] is False
    assert god_r2_true["intended_a"] == "trust" and god_r2_true["intended_b"] == "betray"

    # Subsequent unfogged Round 3 (before match end) must STILL not leak fogged Round 2 via scores!
    st, ev3_mid = _play_one_round(
        plugin,
        st,
        {"seat_1": ("trust", False), "seat_2": ("trust", False)},
        ctx=ctx,
    )
    assert st["round"] == 4
    pub_r3 = next(e for e in ev3_mid if e.event_type == "tb.round_resolved")
    assert pub_r3.payload["scores"] == {"seat_1": 90, "seat_2": 90}  # R1(+80) + R3(+10), R2 still hidden
    v1_r3 = plugin.render_view(st, "seat_1")
    assert v1_r3.public_board["scores"] == {"seat_1": 90, "seat_2": 90}
    assert v1_r3.private_state["score"] == 90
    assert v1_r3.public_board["betray_counts"] == {"seat_1": 0, "seat_2": 0}

    # Card 5: `sudden_death_alarm` forces immediate end on Round 4 (far before fixed min_rounds=8!)
    st = plugin.apply_god_card(st, "sudden_death_alarm", {}, ctx).state
    assert st["sudden_death_last_round"] is True
    st, ev4 = _play_one_round(
        plugin,
        st,
        {"seat_1": ("trust", False), "seat_2": ("trust", False)},
        ctx=ctx,
    )
    assert next(e for e in ev4 if e.event_type == "tb.round_resolved").payload["sudden_death_triggered"] is True
    assert st["phase_id"] == "post_game_chat"

    # In `post_game_chat`, outcome is computed from TRUE scores AND Round 2 fogged details are fully revealed!
    seat_after = plugin.render_view(st, "seat_1")
    assert seat_after.public_board["outcome"] is not None
    assert seat_after.public_board["outcome"]["winner_seats"] == ["seat_2"]
    assert seat_after.public_board["scores"] == {"seat_1": 100, "seat_2": 140}
    assert seat_after.private_state["score"] == 100
    assert seat_after.private_state["my_history"][1]["delta"] == 0
    assert seat_after.public_board["round_history"][1]["pairs"][0]["effective_a"] == "trust"
    assert seat_after.public_board["round_history"][1]["pairs"][0]["effective_b"] == "betray"
    assert seat_after.public_board["round_history"][1]["pairs"][0]["delta_a"] == 0
    assert seat_after.public_board["round_history"][1]["pairs"][0]["delta_b"] == 40
    assert seat_after.public_board["round_history"][1]["pairs"][0]["insurance_a"] is True

    # God cards are REJECTED during `post_game_chat`, and unknown card / bad target rejected
    with pytest.raises(GodInterventionRejectedError):
        plugin.apply_god_card(st, "high_stakes_round", {}, ctx)
    with pytest.raises(GodInterventionRejectedError):
        plugin.apply_god_card(st, "unknown_card", {}, ctx)


# ---------------------------------------------------------------------------
# 8. Full MatchActor HTTP + WS Zero-Leakage Audit + `post_game_chat` -> `game_over`
# ---------------------------------------------------------------------------


def test_match_actor_hidden_choose_zero_leakage_ws_http_and_post_game_chat(tmp_path: Path) -> None:
    god_token = "gt_tb_e2e_audit_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    # Find a deterministic match seed where seat_1 flips on Round 1 noise and seat_2 does not!
    noise_seed = next(
        s for s in range(1, 500) if random.Random(s).random() < 0.4 and (lambda r: (r.random(), r.random())[1] >= 0.4)(random.Random(s))
    )

    with TestClient(app) as client:
        # Create match in LOBBY first so we can attach live WS clients BEFORE start
        cr = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "trust_betrayal",
                "title": "信任与背叛零泄露审计局",
                "seed": noise_seed,
                "config": {
                    "preset_id": "duel_1v1_noisy",
                    "end_mode": "fixed",
                    "min_rounds": 4,
                    "max_rounds": 4,
                    "double_stake_chips": 2,
                    "enable_negotiation": True,
                    "enable_signal_noise": True,
                    "noise_probability": 0.4,
                    "enable_post_game_chat": True,
                },
                "seats": [
                    {"seat_id": "seat_1", "display_name": "博弈者甲", "adapter_type": "cli"},
                    {"seat_id": "seat_2", "display_name": "博弈者乙", "adapter_type": "cli"},
                ],
                "auto_start": False,
            },
        )
        assert cr.status_code == 200, cr.text
        match_id = cr.json()["match"]["match_id"]
        tokens: dict[str, str] = cr.json()["seat_tokens"]

        def _status(sid: str, since_seq: int | None = None) -> dict[str, Any]:
            qs = f"?since_seq={since_seq}" if since_seq is not None else ""
            r = client.get(
                f"/api/v1/matches/{match_id}/seats/{sid}/status{qs}",
                headers={"X-Seat-Token": tokens[sid]},
            )
            assert r.status_code == 200, r.text
            return r.json()

        def _wait(sid: str) -> dict[str, Any]:
            r = client.get(
                f"/api/v1/matches/{match_id}/seats/{sid}/wait?timeout=1",
                headers={"X-Seat-Token": tokens[sid]},
            )
            assert r.status_code == 200, r.text
            return r.json()

        def _act(
            sid: str,
            action_type: str,
            payload: dict[str, Any],
            *,
            thought: str = "",
            mental_model: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            w = _wait(sid)
            assert w["status"] == "YOUR_TURN", f"Expected YOUR_TURN for {sid}, got {w}"
            body: dict[str, Any] = {
                "turn_token": w["turn_packet"]["turn_token"],
                "ack_seq": w["cursor_seq"],
                "action_type": action_type,
                "payload": payload,
                "inner_thought": thought,
            }
            if mental_model is not None:
                body["mental_model"] = mental_model
            r = client.post(
                f"/api/v1/matches/{match_id}/seats/{sid}/actions?wait_next=0",
                headers={"X-Seat-Token": tokens[sid]},
                json=body,
            )
            assert r.status_code == 200, r.text
            return r.json()

        with (
            client.websocket_connect(f"/ws/matches/{match_id}?role=seat&token={tokens['seat_2']}&last_seq=0") as ws_s2,
            client.websocket_connect(f"/ws/matches/{match_id}?role=god&token={god_token}&last_seq=0") as ws_god,
        ):
            assert ws_s2.receive_json()["frame_type"] == "snapshot.full"
            assert ws_god.receive_json()["frame_type"] == "snapshot.full"

            # Start match -> Round 1 `negotiate`
            st_r = client.post(f"/api/v1/matches/{match_id}/start", headers=god_headers)
            assert st_r.status_code == 200
            _drain_ws_frames(ws_s2)
            _drain_ws_frames(ws_god)

            # Both seats negotiate
            _act(
                "seat_1",
                "negotiate_speak",
                {"message": "这轮我绝对选信任，咱俩合作冲及格线！", "declared_intent": "trust"},
                thought="表面示好，实则准备背刺",
            )
            _act(
                "seat_2",
                "negotiate_speak",
                {"message": "好，我也选信任。", "declared_intent": "trust"},
                thought="先试试对手诚意",
            )
            _drain_ws_frames(ws_s2)
            _drain_ws_frames(ws_god)
            choose_start_seq = client.get(
                f"/api/v1/matches/{match_id}",
                headers=god_headers,
            ).json()["match"]["event_seq"]

            # Now in `choose` (`PendingVisibility.HIDDEN`)!
            # Seat 1 submits secret betrayal + double stake + inner_thought + mental_model BEFORE Seat 2 acts!
            secret_thought = "TOP_SECRET_BACKSTAB_PLAN_TB99"
            secret_note = "SECRET_STRATEGY_NOTE_X88"
            _act(
                "seat_1",
                "commit_choice",
                {"choice": "betray", "use_double_stake": True},
                thought=secret_thought,
                mental_model={
                    "trust_map": {"seat_2": 0.9},
                    "predicted_move": {"seat_2": "trust"},
                    "strategy_note": secret_note,
                },
            )

            s2_choose_frames = _drain_ws_frames(ws_s2)
            god_choose_frames = _drain_ws_frames(ws_god)

            # Audit Seat 2's live WS frames during HIDDEN `choose` mid-barrier!
            for frame in s2_choose_frames:
                ftype = frame["frame_type"]
                payload = frame["payload"]
                assert ftype not in ("thought.emitted", "seat.thinking_progress", "cost.updated")
                raw = json.dumps(frame, ensure_ascii=False)
                assert secret_thought not in raw
                assert secret_note not in raw
                assert '"betray"' not in raw
                if ftype == "event.appended":
                    assert payload["event"]["event_type"] != "core.seat_submitted"
                elif ftype == "seat.presence" and payload["seat_id"] == "seat_1":
                    assert payload["state"] not in {"waiting_action", "thinking", "submitted"}
                    assert payload["thinking_since_ms"] is None
                    assert "seat_1" not in (payload.get("submitted_seats") or [])

            # Audit Seat 2's REST /status and fresh WS snapshot.full mid-barrier!
            s2_stat = _status("seat_2", since_seq=0)
            assert s2_stat["status"] == "YOUR_TURN"
            assert s2_stat["waiting_for_seats"] == []
            assert all(
                not (e["event_type"] == "core.seat_submitted" and e["phase_id"] == "choose")
                for e in s2_stat["delta_events"]
            )
            s2_since_choose = _status("seat_2", since_seq=choose_start_seq)
            assert all(e["event_type"] != "core.seat_submitted" for e in s2_since_choose["delta_events"])
            raw_s2_stat = json.dumps(s2_stat, ensure_ascii=False)
            assert secret_thought not in raw_s2_stat
            assert secret_note not in raw_s2_stat

            with client.websocket_connect(
                f"/ws/matches/{match_id}?role=seat&token={tokens['seat_2']}&last_seq=0"
            ) as ws_probe:
                snap_s2 = ws_probe.receive_json()
                assert snap_s2["frame_type"] == "snapshot.full"
                p_s2 = snap_s2["payload"]
                assert "seat_1" not in p_s2["match"]["current_phase"]["submitted_seats"]
                assert p_s2["presences"]["seat_1"]["state"] not in {"waiting_action", "thinking", "submitted"}
                assert secret_thought not in json.dumps(snap_s2, ensure_ascii=False)

            # Meanwhile God sees seat_1's pending_action, thought, mental_model, and core.seat_submitted!
            assert any(
                f["frame_type"] == "thought.emitted" and f["payload"]["inner_thought"] == secret_thought
                for f in god_choose_frames
            )
            assert any(
                f["frame_type"] == "event.appended" and f["payload"]["event"]["event_type"] == "core.seat_submitted"
                for f in god_choose_frames
            )
            with client.websocket_connect(
                f"/ws/matches/{match_id}?role=god&token={god_token}&last_seq=0"
            ) as ws_gprobe:
                g_snap = ws_gprobe.receive_json()
                assert g_snap["payload"]["pending_actions"]["seat_1"]["payload"] == {
                    "choice": "betray",
                    "use_double_stake": True,
                }
                assert g_snap["payload"]["mental_models"]["seat_1"]["strategy_note"] == secret_note
                assert g_snap["payload"]["view"]["private_state"]["payoff_matrix"] == {
                    "TT": [10, 10],
                    "BT": [20, -10],
                    "TB": [-10, 20],
                    "BB": [-5, -5],
                    "CB": [15, -15],
                    "BC": [-15, 15],
                    "CT": [-15, 15],
                    "TC": [15, -15],
                    "CC": [-5, -5],
                }

            # Inject `sudden_death_alarm` via HTTP God intervention during Round 1 `choose`!
            gi = client.post(
                f"/api/v1/matches/{match_id}/god/interventions",
                headers=god_headers,
                json={"card_id": "sudden_death_alarm", "timing": "immediate", "params": {}},
            )
            assert gi.status_code == 200, gi.text
            assert gi.json()["status"] == "applied"

            # Seat 2 submits choice -> Round 1 resolves -> sudden death triggers -> enters `post_game_chat`!
            _act("seat_2", "commit_choice", {"choice": "trust", "use_double_stake": False})
            s2_resolve_frames = _drain_ws_frames(ws_s2)
            _drain_ws_frames(ws_god)

            # Verify private `tb.noise_notice` was delivered ONLY to seat_1 (flipped) and NEVER to seat_2!
            assert all(
                not (f["frame_type"] == "event.appended" and f["payload"]["event"]["event_type"] == "tb.noise_notice")
                for f in s2_resolve_frames
            )
            s1_events = _status("seat_1", since_seq=0)["delta_events"]
            s2_events = _status("seat_2", since_seq=0)["delta_events"]
            s1_noise = [e for e in s1_events if e["event_type"] == "tb.noise_notice"]
            s2_noise = [e for e in s2_events if e["event_type"] == "tb.noise_notice"]
            assert len(s1_noise) == 1 and s1_noise[0]["payload"]["seat_id"] == "seat_1"
            assert len(s2_noise) == 0

            # Complete sequential `post_game_chat` -> `game_over` (`FINISHED`)
            actor = app.state.ctx.match_manager._actors[match_id]
            assert actor.game_state["phase_id"] == "post_game_chat"
            _act("seat_1", "post_game_comment", {"comment": "哈哈终局警报来得太突然了，复盘愉快！"})
            _act("seat_2", "post_game_comment", {"comment": "下次我一定看穿你的谈判套路！"})

            m_final = client.get(f"/api/v1/matches/{match_id}", headers=god_headers).json()["match"]
            assert m_final["status"] == MatchStatus.FINISHED.value
            assert m_final["outcome"] is not None
            assert len(actor.game_state["post_game_comments"]) == 2
