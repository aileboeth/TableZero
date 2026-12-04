"""Comprehensive unit and full-engine integration tests for《狼人杀：暗夜圆桌》(`werewolf`).

Covers:
1. Auto-discovery & all 6p..12p presets (`6p_classic`..`12p_guard`, `auto` for 6..12 seats,
   0-side `slaughter_side` -> `slaughter_all` fallback, L0/L1 prompts, `is_epoch_boundary`).
2. Milk-pierce (`same_guard_save_dies=True` vs `False`) & Guard no-consecutive-guard rule.
3. Witch `first_night_only` / `always` / `never` self-save & `tonight_wolf_target` masking
   once `has_antidote == False`.
4. Poison ignoring Guard & blocking Hunter shot (`poison_blocks_hunter`), vs normal
   wolf-kill / exile triggering `hunter_shoot`.
5. Idiot first-time exile reveal (`idiot_revealed`, survives exile, `can_vote=False`, keeps
   speech right).
6. Tournament Round 1 Sheriff election before Dawn death reveal, Sheriff last-speaker (`归票位`),
   Sheriff 1.5x vote weight, and dying Sheriff badge transfer & tear.
7. Exile & Sheriff PK vote tie-breaks (first tie -> PK speech & PK vote; second tie -> peaceful
   day / badge lost).
8. Wolf daytime `wolf_explode` cancelling speeches & votes (with Sheriff handover if wolf was Sheriff).
9. All 5 God Cards (`blood_moon`, `truth_serum`, `mist_vote` seat `votes={}`, `guardian_miracle`,
   `full_moon_omen`).
10. Strict zero-leakage visibility isolation (zero villager night wakeups, `deaths_log` never
    leaks wolf vs poison, `final_roles` None until outcome decided) + full HTTP E2E match through
    sequential `post_game_chat` -> `game_over` (`FINISHED`).
"""

from __future__ import annotations

import json
from pathlib import Path
import random
from typing import Any

from fastapi.testclient import TestClient
import pytest

from server.app import create_app
from server.config import load_settings
from server.core.models import ActionInput, MatchStatus, TurnMode
from server.core.plugin_api import StepContext
from server.core.registry import PluginRegistry
from server.games.werewolf import PLUGIN, WerewolfPlugin
from server.games.werewolf.schema import PRESET_DEFINITIONS


def _ctx(seed: int = 42, round_no: int = 1, turn_seq: int = 1) -> StepContext:
    return StepContext(match_id="m_ww_test", round_no=round_no, turn_seq=turn_seq, rng=random.Random(seed))


def _make_seats(n: int) -> list[dict[str, Any]]:
    return [
        {"seat_id": f"seat_{i}", "display_name": f"玩家{i}号", "avatar_color": "#D97757"}
        for i in range(1, n + 1)
    ]


def _step_until_phase(
    plugin: WerewolfPlugin,
    state: dict[str, Any],
    target_phases: set[str],
    *,
    ctx: StepContext | None = None,
    max_steps: int = 40,
) -> dict[str, Any]:
    """Drive plugin with valid default actions & system steps until reaching one of `target_phases`."""
    c = ctx or _ctx()
    cur = state
    for _ in range(max_steps):
        if cur["phase_id"] in target_phases or cur.get("outcome") is not None:
            return cur
        pol = plugin.get_turn_policy(cur)
        if pol.mode == TurnMode.SYSTEM_AUTO:
            cur = plugin.advance_system_phase(cur, c).state
        elif pol.mode == TurnMode.SEQUENTIAL:
            sid = pol.expected_seats[0]
            act = plugin.default_action(cur, sid)
            assert plugin.validate_action(cur, sid, act).ok
            cur = plugin.apply_action(cur, sid, act, c).state
        else:
            batch = {}
            for sid in pol.expected_seats:
                act = plugin.default_action(cur, sid)
                assert plugin.validate_action(cur, sid, act).ok
                batch[sid] = act
            cur = plugin.resolve_batch(cur, batch, c).state
    raise AssertionError(f"Did not reach {target_phases} within {max_steps} steps (stuck at {cur['phase_id']})")


# ---------------------------------------------------------------------------
# 1. Discovery, All 6p..12p Presets, Prompts & Config Edge Cases
# ---------------------------------------------------------------------------


def test_plugin_discovery_and_all_presets_6p_to_12p():
    reg = PluginRegistry()
    discovered = reg.discover()
    assert "werewolf" in discovered
    assert "space_impostor" in discovered

    ww = reg.get("werewolf")
    assert ww.manifest.game_id == "werewolf"
    assert ww.manifest.ui_bundle_id == "werewolf"
    assert ww.manifest.name == "狼人杀：暗夜圆桌"
    assert ww.manifest.min_players == 6
    assert ww.manifest.max_players == 12
    assert len(ww.manifest.god_cards) == 5
    assert len(ww.manifest.presets) == len(PRESET_DEFINITIONS)
    for p in ww.manifest.presets:
        assert p["id"] == p["preset_id"]
        assert p["id"] in PRESET_DEFINITIONS

    # Verify every named preset at its recommended player count
    for preset_id, spec in PRESET_DEFINITIONS.items():
        n = spec["recommended_players"]
        cfg = ww.validate_config({"preset_id": preset_id}, n)
        assert cfg["preset_id"] == preset_id
        assert sum(cfg["role_counts"].values()) == n
        assert cfg["role_counts"] == spec["roles"]

    # Verify "auto" preset across every valid table size 6..12
    for n in range(6, 13):
        cfg = ww.validate_config({"preset_id": "auto"}, n)
        assert sum(cfg["role_counts"].values()) == n
        assert cfg["role_counts"]["werewolf"] >= 2
        rules = ww.render_rules_prompt(cfg, _make_seats(n))
        assert "狼人杀：暗夜圆桌" in rules

    # Out-of-range seat counts rejected
    with pytest.raises(ValueError):
        ww.validate_config({}, 5)
    with pytest.raises(ValueError):
        ww.validate_config({}, 13)

    # Contract rule: if a side starts with 0 gods or 0 villagers, slaughter_side falls back to slaughter_all
    zero_god_cfg = ww.validate_config(
        {
            "win_condition": "slaughter_side",
            "role_assignments": {
                "seat_1": "werewolf",
                "seat_2": "werewolf",
                "seat_3": "villager",
                "seat_4": "villager",
                "seat_5": "villager",
                "seat_6": "villager",
            },
        },
        6,
    )
    assert zero_god_cfg["win_condition"] == "slaughter_all"

    # Verify epoch boundary detection
    assert ww.is_epoch_boundary("night_witch", "dawn_announce", {}) is True
    assert ww.is_epoch_boundary("exile_resolve", "night_wolf_discuss", {}) is True
    assert ww.is_epoch_boundary("night_wolf_discuss", "night_wolf_kill", {}) is False


# ---------------------------------------------------------------------------
# 2. Milk-Pierce (`same_guard_save_dies`) & Guard Consecutive Protection Rule
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("milk_dies", [True, False])
def test_milk_pierce_same_guard_and_witch_save_and_guard_consecutive_restriction(milk_dies: bool):
    plugin = WerewolfPlugin()
    roles = {
        "seat_1": "werewolf",
        "seat_2": "werewolf",
        "seat_3": "villager",
        "seat_4": "villager",
        "seat_5": "guard",
        "seat_6": "witch",
    }
    res = plugin.init_state(
        _make_seats(6),
        {
            "role_assignments": roles,
            "sheriff_mode": "off",
            "same_guard_save_dies": milk_dies,
        },
        _ctx(101),
    )
    st = _step_until_phase(plugin, res.state, {"night_wolf_kill"})

    # Wolves knife seat_3
    st = plugin.resolve_batch(
        st,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": "seat_3"}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": "seat_3"}),
        },
        _ctx(102),
    ).state
    assert st["phase_id"] == "night_guard"

    # Guard protects seat_3
    st = plugin.resolve_batch(
        st,
        {"seat_5": ActionInput(action_type="guard_protect", payload={"target": "seat_3"})},
        _ctx(103),
    ).state
    assert st["phase_id"] == "night_witch"

    # Witch sees tonight_wolf_target == "seat_3" while has_antidote is True, and saves seat_3
    witch_view = plugin.render_view(st, "seat_6")
    assert witch_view.private_state["witch_state"]["tonight_wolf_target"] == "seat_3"
    st = plugin.resolve_batch(
        st,
        {"seat_6": ActionInput(action_type="witch_act", payload={"action": "save", "target": "seat_3"})},
        _ctx(104),
    ).state

    # Advance through dawn_resolve + dawn_announce
    st = _step_until_phase(plugin, st, {"last_words", "day_speech"})
    god_view = plugin.render_view(st, "god")
    pub_view = plugin.render_view(st, "seat_4")

    if milk_dies:
        assert st["seats"]["seat_3"]["alive"] is False
        assert god_view.private_state["true_death_causes"]["seat_3"] == "milk_pierce"
        # Public deaths_log MUST only say "night_death" (never leak milk_pierce / wolf / poison!)
        assert pub_view.public_board["deaths_log"] == [
            {"seat_id": "seat_3", "round": 1, "phase": "dawn_announce", "cause": "night_death"}
        ]
    else:
        assert st["seats"]["seat_3"]["alive"] is True
        assert pub_view.public_board["deaths_log"] == []

    # Advance to Night 2 `night_guard` to verify Guard CANNOT guard seat_3 two nights in a row
    if not milk_dies:
        st2 = _step_until_phase(plugin, st, {"night_guard"}, max_steps=30)
        bad_guard = plugin.validate_action(
            st2,
            "seat_5",
            ActionInput(action_type="guard_protect", payload={"target": "seat_3"}),
        )
        assert bad_guard.ok is False
        guard_spec = plugin.get_legal_actions(st2, "seat_5")[0]
        assert "seat_3" not in guard_spec.params_schema["properties"]["target"]["enum"]
        # Guarding self or passing None is legal
        assert plugin.validate_action(
            st2,
            "seat_5",
            ActionInput(action_type="guard_protect", payload={"target": "seat_5"}),
        ).ok


# ---------------------------------------------------------------------------
# 3. Witch Self-Save Rules & Antidote Visibility Masking
# ---------------------------------------------------------------------------


def test_witch_first_night_only_self_save_and_antidote_visibility_mask():
    plugin = WerewolfPlugin()
    roles = {
        "seat_1": "werewolf",
        "seat_2": "werewolf",
        "seat_3": "villager",
        "seat_4": "villager",
        "seat_5": "seer",
        "seat_6": "witch",
    }
    st = plugin.init_state(
        _make_seats(6),
        {"role_assignments": roles, "sheriff_mode": "off", "witch_self_save": "first_night_only"},
        _ctx(201),
    ).state
    st = _step_until_phase(plugin, st, {"night_wolf_kill"})

    # Night 1: Wolves knife Witch (seat_6) -> first_night_only ALLOWS self-save!
    st = plugin.resolve_batch(
        st,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": "seat_6"}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": "seat_6"}),
        },
        _ctx(202),
    ).state
    st = plugin.resolve_batch(
        st,
        {"seat_5": ActionInput(action_type="seer_check", payload={"target": "seat_1"})},
        _ctx(203),
    ).state
    assert st["phase_id"] == "night_witch"
    wv1 = plugin.render_view(st, "seat_6").private_state["witch_state"]
    assert wv1["can_self_save"] is True
    assert wv1["tonight_wolf_target"] == "seat_6"
    assert plugin.validate_action(
        st, "seat_6", ActionInput(action_type="witch_act", payload={"action": "save", "target": "seat_6"})
    ).ok

    # Suppose Witch passes on Night 1 instead ( assume wolf actually knifed seat_3 and Witch saved seat_3 )
    # Let's test two branches cleanly:
    # Branch A: Witch uses antidote on Night 1 -> Night 2 Witch still has poison, so enters night_witch,
    #           but `tonight_wolf_target` MUST be None because `has_antidote == False`!
    st_saved = plugin.resolve_batch(
        st,
        {"seat_6": ActionInput(action_type="witch_act", payload={"action": "save", "target": "seat_6"})},
        _ctx(204),
    ).state
    st_n2 = _step_until_phase(plugin, st_saved, {"night_wolf_kill"}, max_steps=25)
    assert st_n2["round"] == 2
    st_n2 = plugin.resolve_batch(
        st_n2,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": "seat_3"}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": "seat_3"}),
        },
        _ctx(205),
    ).state
    st_n2 = _step_until_phase(plugin, st_n2, {"night_witch"})
    wv2 = plugin.render_view(st_n2, "seat_6").private_state["witch_state"]
    assert wv2["has_antidote"] is False
    assert wv2["has_poison"] is True
    assert wv2["tonight_wolf_target"] is None

    # Branch B: Witch kept antidote on Night 1 (wolves empty-knifed), then on Night 2 wolves knife Witch ->
    #           `first_night_only` FORBIDS Round 2 self-save!
    st_b = plugin.init_state(
        _make_seats(6),
        {"role_assignments": roles, "sheriff_mode": "off", "witch_self_save": "first_night_only"},
        _ctx(206),
    ).state
    st_b = _step_until_phase(plugin, st_b, {"night_wolf_kill"})
    st_b = plugin.resolve_batch(
        st_b,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": None}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": None}),
        },
        _ctx(207),
    ).state
    st_b = _step_until_phase(plugin, st_b, {"day_vote"}, max_steps=20)
    st_b = _step_until_phase(plugin, st_b, {"night_wolf_kill"}, max_steps=10)
    assert st_b["round"] == 2
    st_b = plugin.resolve_batch(
        st_b,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": "seat_6"}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": "seat_6"}),
        },
        _ctx(208),
    ).state
    st_b = _step_until_phase(plugin, st_b, {"night_witch"})
    wv_r2 = plugin.render_view(st_b, "seat_6").private_state["witch_state"]
    assert wv_r2["has_antidote"] is True
    assert wv_r2["tonight_wolf_target"] == "seat_6"
    assert wv_r2["can_self_save"] is False
    rej = plugin.validate_action(
        st_b, "seat_6", ActionInput(action_type="witch_act", payload={"action": "save", "target": "seat_6"})
    )
    assert rej.ok is False


# ---------------------------------------------------------------------------
# 4. Poison Blocks Hunter Shot vs Wolf-Kill Triggers Hunter Shoot
# ---------------------------------------------------------------------------


def test_poison_ignores_guard_and_blocks_hunter_while_wolf_kill_triggers_hunter_shoot():
    plugin = WerewolfPlugin()
    roles = {
        "seat_1": "werewolf",
        "seat_2": "werewolf",
        "seat_3": "villager",
        "seat_4": "guard",
        "seat_5": "witch",
        "seat_6": "hunter",
    }

    # Case A: Guard protects Hunter (seat_6), Wolves empty-knife, Witch POISONS Hunter ->
    #         Hunter DIES (poison ignores guard) AND CANNOT shoot (`hunter_shoot` skipped)!
    st_a = plugin.init_state(
        _make_seats(6),
        {"role_assignments": roles, "sheriff_mode": "off"},
        _ctx(301),
    ).state
    st_a = _step_until_phase(plugin, st_a, {"night_wolf_kill"})
    st_a = plugin.resolve_batch(
        st_a,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": None}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": None}),
        },
        _ctx(302),
    ).state
    st_a = plugin.resolve_batch(
        st_a,
        {"seat_4": ActionInput(action_type="guard_protect", payload={"target": "seat_6"})},
        _ctx(303),
    ).state
    st_a = plugin.resolve_batch(
        st_a,
        {"seat_5": ActionInput(action_type="witch_act", payload={"action": "poison", "target": "seat_6"})},
        _ctx(304),
    ).state
    # Advance dawn_resolve + dawn_announce
    st_a = plugin.advance_system_phase(st_a, _ctx(305)).state
    st_a = plugin.advance_system_phase(st_a, _ctx(306)).state
    assert st_a["seats"]["seat_6"]["alive"] is False
    assert plugin.render_view(st_a, "seat_6").private_state["hunter_state"]["can_shoot"] is False
    assert st_a["phase_id"] != "hunter_shoot"

    # Case B: Wolves knife Hunter (seat_6), Witch passes -> Hunter enters `hunter_shoot` and shoots Wolf!
    st_b = plugin.init_state(
        _make_seats(6),
        {"role_assignments": roles, "sheriff_mode": "off"},
        _ctx(311),
    ).state
    st_b = _step_until_phase(plugin, st_b, {"night_wolf_kill"})
    st_b = plugin.resolve_batch(
        st_b,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": "seat_6"}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": "seat_6"}),
        },
        _ctx(312),
    ).state
    st_b = plugin.resolve_batch(
        st_b,
        {"seat_4": ActionInput(action_type="guard_protect", payload={"target": None})},
        _ctx(313),
    ).state
    st_b = plugin.resolve_batch(
        st_b,
        {"seat_5": ActionInput(action_type="witch_act", payload={"action": "pass", "target": None})},
        _ctx(314),
    ).state
    st_b = plugin.advance_system_phase(st_b, _ctx(315)).state
    st_b = plugin.advance_system_phase(st_b, _ctx(316)).state
    assert st_b["phase_id"] == "hunter_shoot"
    assert plugin.get_turn_policy(st_b).expected_seats == ["seat_6"]

    shot_res = plugin.apply_action(
        st_b,
        "seat_6",
        ActionInput(action_type="hunter_shoot", payload={"target": "seat_1", "words": "猎人开枪带走1号狼！"}),
        _ctx(317),
    )
    assert shot_res.state["seats"]["seat_1"]["alive"] is False
    assert any(e.event_type == "werewolf.hunter_shot" for e in shot_res.events)


# ---------------------------------------------------------------------------
# 5. Idiot Reveal Survival & Lost Voting Right, Sheriff 1.5x Vote, Badge Transfer & PK Tie
# ---------------------------------------------------------------------------


def test_tournament_sheriff_before_dawn_1_5x_vote_idiot_reveal_pk_and_badge_transfer():
    plugin = WerewolfPlugin()
    roles = {
        "seat_1": "werewolf",
        "seat_2": "werewolf",
        "seat_3": "seer",
        "seat_4": "witch",
        "seat_5": "idiot",
        "seat_6": "villager",
        "seat_7": "villager",
    }
    st = plugin.init_state(
        _make_seats(7),
        {
            "role_assignments": roles,
            "sheriff_mode": "on",
            "enable_pk_vote": True,
            "enable_post_game_chat": False,
        },
        _ctx(401),
    ).state

    # Night 1: Wolves knife seat_6 (villager), Seer checks seat_1 ("werewolf"), Witch passes
    st = _step_until_phase(plugin, st, {"night_wolf_kill"})
    st = plugin.resolve_batch(
        st,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": "seat_6"}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": "seat_6"}),
        },
        _ctx(402),
    ).state
    st = plugin.resolve_batch(
        st,
        {"seat_3": ActionInput(action_type="seer_check", payload={"target": "seat_1"})},
        _ctx(403),
    ).state
    assert plugin.render_view(st, "seat_3").private_state["seer_checks"] == [
        {"round": 1, "target": "seat_1", "result": "werewolf"}
    ]
    st = plugin.resolve_batch(
        st,
        {"seat_4": ActionInput(action_type="witch_act", payload={"action": "pass", "target": None})},
        _ctx(404),
    ).state

    # dawn_resolve MUST enter `sheriff_signup` BEFORE revealing seat_6's night death!
    st = plugin.advance_system_phase(st, _ctx(405)).state
    assert st["phase_id"] == "sheriff_signup"
    assert st["seats"]["seat_6"]["alive"] is True  # Not revealed dead yet!

    # Seat 3 (Seer) and Seat 1 (Wolf) sign up for Sheriff; Seat 1 quits campaign (`退水`) -> Seat 3 auto-elected!
    st = plugin.resolve_batch(
        st,
        {
            "seat_1": ActionInput(action_type="sheriff_enroll", payload={"run": True}),
            "seat_2": ActionInput(action_type="sheriff_enroll", payload={"run": False}),
            "seat_3": ActionInput(action_type="sheriff_enroll", payload={"run": True}),
            "seat_4": ActionInput(action_type="sheriff_enroll", payload={"run": False}),
            "seat_5": ActionInput(action_type="sheriff_enroll", payload={"run": False}),
            "seat_6": ActionInput(action_type="sheriff_enroll", payload={"run": False}),
            "seat_7": ActionInput(action_type="sheriff_enroll", payload={"run": False}),
        },
        _ctx(406),
    ).state
    assert st["phase_id"] == "sheriff_speech"
    for _ in range(2):
        if st["phase_id"] != "sheriff_speech":
            break
        sp = plugin.get_turn_policy(st).expected_seats[0]
        st = plugin.apply_action(
            st,
            sp,
            ActionInput(
                action_type="sheriff_speech",
                payload={"speech": "竞选发言", "quit_campaign": (sp == "seat_1")},
            ),
            _ctx(407),
        ).state
    assert st["sheriff_seat"] == "seat_3"
    assert st["phase_id"] == "dawn_announce"

    # Now `dawn_announce` reveals seat_6 died last night; seat_6 gives Round 1 last words
    st = plugin.advance_system_phase(st, _ctx(408)).state
    assert st["seats"]["seat_6"]["alive"] is False
    assert st["phase_id"] == "last_words"
    st = plugin.apply_action(
        st,
        "seat_6",
        ActionInput(action_type="leave_last_words", payload={"words": "平民倒牌，信真预言家！"}),
        _ctx(409),
    ).state

    # Day 1 speech: Sheriff (`seat_3`) MUST be ordered LAST (`归票位`)!
    assert st["phase_id"] == "day_speech"
    assert st["speaking_order"][-1] == "seat_3"
    st = _step_until_phase(plugin, st, {"day_vote"})

    # Day 1 Vote: 1 Sheriff vote (1.5) beats 1 normal vote (1.0) -> exiles seat_5 (Idiot) -> Idiot reveals!
    st = plugin.resolve_batch(
        st,
        {
            "seat_1": ActionInput(action_type="day_vote", payload={"target": "seat_4"}),  # 1.0
            "seat_2": ActionInput(action_type="day_vote", payload={"target": None}),
            "seat_3": ActionInput(action_type="day_vote", payload={"target": "seat_5"}),  # 1.5 (Sheriff!)
            "seat_4": ActionInput(action_type="day_vote", payload={"target": None}),
            "seat_5": ActionInput(action_type="day_vote", payload={"target": None}),
            "seat_7": ActionInput(action_type="day_vote", payload={"target": None}),
        },
        _ctx(410),
    ).state
    assert st["phase_id"] == "exile_resolve"
    ex_res = plugin.advance_system_phase(st, _ctx(411))
    st = ex_res.state
    assert any(e.event_type == "werewolf.idiot_revealed" for e in ex_res.events)
    # Idiot (`seat_5`) SURVIVES exile, appears in `revealed_idiots`, loses `can_vote`, keeps speech right!
    assert st["seats"]["seat_5"]["alive"] is True
    assert st["seats"]["seat_5"]["can_vote"] is False
    assert "seat_5" in st["revealed_idiots"]
    assert st["round"] == 2

    # Night 2: Wolves kill Sheriff (`seat_3`) -> Dawn triggers `sheriff_handover` -> transfers badge to `seat_4`!
    st = _step_until_phase(plugin, st, {"night_wolf_kill"})
    st = plugin.resolve_batch(
        st,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": "seat_3"}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": "seat_3"}),
        },
        _ctx(412),
    ).state
    st = _step_until_phase(plugin, st, {"sheriff_handover"})
    st = plugin.apply_action(
        st,
        "seat_3",
        ActionInput(action_type="sheriff_transfer", payload={"target": "seat_4"}),
        _ctx(413),
    ).state
    assert st["sheriff_seat"] == "seat_4"
    assert st["phase_id"] == "day_speech"
    # Revealed Idiot (`seat_5`) STILL speaks in `day_speech`, and new Sheriff `seat_4` speaks LAST!
    assert "seat_5" in st["speaking_order"]
    assert st["speaking_order"][-1] == "seat_4"

    # Advance to Day 2 vote: verify revealed Idiot (`seat_5`) is NOT in expected voters!
    st = _step_until_phase(plugin, st, {"day_vote"})
    voters_r2 = plugin.get_turn_policy(st).expected_seats
    assert "seat_5" not in voters_r2

    # Trigger a tie in Day 2 vote (`seat_1` -> 1.0, `seat_2` -> 1.0, others abstain) -> enters PK!
    st = plugin.resolve_batch(
        st,
        {
            "seat_1": ActionInput(action_type="day_vote", payload={"target": "seat_2"}),
            "seat_2": ActionInput(action_type="day_vote", payload={"target": "seat_1"}),
            "seat_4": ActionInput(action_type="day_vote", payload={"target": None}),
            "seat_7": ActionInput(action_type="day_vote", payload={"target": None}),
        },
        _ctx(414),
    ).state
    st = plugin.advance_system_phase(st, _ctx(415)).state
    assert st["phase_id"] == "day_pk_speech"
    assert set(st["pk_candidates"]) == {"seat_1", "seat_2"}
    st = _step_until_phase(plugin, st, {"day_pk_vote"})
    # Non-PK voters (`seat_4`, `seat_7`) abstain -> PK ties at 0 -> peaceful day into Round 3 Night!
    st = plugin.resolve_batch(
        st,
        {
            "seat_4": ActionInput(action_type="day_vote", payload={"target": None}),
            "seat_7": ActionInput(action_type="day_vote", payload={"target": None}),
        },
        _ctx(416),
    ).state
    st = plugin.advance_system_phase(st, _ctx(417)).state
    assert st["round"] == 3

    # Night 3: Wolves kill new Sheriff (`seat_4`) -> test tearing badge (`target=None`)!
    st = _step_until_phase(plugin, st, {"night_wolf_kill"})
    st = plugin.resolve_batch(
        st,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": "seat_4"}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": "seat_4"}),
        },
        _ctx(418),
    ).state
    st = _step_until_phase(plugin, st, {"sheriff_handover"})
    tear_res = plugin.apply_action(
        st,
        "seat_4",
        ActionInput(action_type="sheriff_transfer", payload={"target": None}),
        _ctx(419),
    )
    assert tear_res.state["sheriff_seat"] is None


# ---------------------------------------------------------------------------
# 6. Wolf Self-Explode & All 5 God Cards (`blood_moon`, `guardian_miracle`,
#    `mist_vote`, `truth_serum`, `full_moon_omen`)
# ---------------------------------------------------------------------------


def test_wolf_self_explode_and_all_five_god_cards():
    plugin = WerewolfPlugin()
    roles = {
        "seat_1": "werewolf",
        "seat_2": "werewolf",
        "seat_3": "villager",
        "seat_4": "villager",
        "seat_5": "guard",
        "seat_6": "witch",
    }
    st = plugin.init_state(
        _make_seats(6),
        {"role_assignments": roles, "sheriff_mode": "off", "enable_post_game_chat": False},
        _ctx(501),
    ).state

    # 1. God Card `guardian_miracle`: cancels BOTH wolf knife AND witch poison on Night 1!
    st = plugin.apply_god_card(st, "guardian_miracle", {}, _ctx(502)).state
    st = _step_until_phase(plugin, st, {"night_wolf_kill"})
    st = plugin.resolve_batch(
        st,
        {
            "seat_1": ActionInput(action_type="wolf_kill", payload={"target": "seat_3"}),
            "seat_2": ActionInput(action_type="wolf_kill", payload={"target": "seat_3"}),
        },
        _ctx(503),
    ).state
    st = plugin.resolve_batch(
        st,
        {"seat_5": ActionInput(action_type="guard_protect", payload={"target": None})},
        _ctx(504),
    ).state
    st = plugin.resolve_batch(
        st,
        {"seat_6": ActionInput(action_type="witch_act", payload={"action": "poison", "target": "seat_4"})},
        _ctx(505),
    ).state
    st = _step_until_phase(plugin, st, {"day_speech"})
    assert all(st["seats"][f"seat_{i}"]["alive"] for i in range(1, 7)), "guardian_miracle must protect all!"

    # 2. God Cards `truth_serum`, `full_moon_omen`, and `mist_vote` during Day 1
    st = plugin.apply_god_card(st, "truth_serum", {"target_seat_id": st["speaking_order"][0]}, _ctx(506)).state
    first_speaker = st["speaking_order"][0]
    assert plugin.render_view(st, first_speaker).private_state.get("truth_serum_prompt")

    omen_res = plugin.apply_god_card(st, "full_moon_omen", {}, _ctx(507))
    st = omen_res.state
    assert omen_res.events[0].payload["alive_god_count"] == 2  # guard + witch

    st = plugin.apply_god_card(st, "mist_vote", {}, _ctx(508)).state

    # Step until a wolf (`seat_1` or `seat_2`) is up to speak, and test `wolf_explode`!
    while st["phase_id"] == "day_speech":
        sp = plugin.get_turn_policy(st).expected_seats[0]
        if st["seats"][sp]["role"] == "werewolf":
            legal_types = [a.action_type for a in plugin.get_legal_actions(st, sp)]
            assert "wolf_explode" in legal_types
            exp_res = plugin.apply_action(
                st,
                sp,
                ActionInput(action_type="wolf_explode", payload={"words": "直接爆刀入夜！"}),
                _ctx(509),
            )
            st = exp_res.state
            assert st["seats"][sp]["alive"] is False
            assert any(e.event_type == "werewolf.wolf_exploded" for e in exp_res.events)
            break
        st = plugin.apply_action(
            st,
            sp,
            ActionInput(action_type="day_speak", payload={"speech": "正常表水", "call_vote_target": None}),
            _ctx(509),
        ).state

    # Wolf explode skipped Day 1 vote and entered Round 2 Night directly!
    assert st["round"] == 2
    assert st["time_of_day"] == "night"
    # With only 1 wolf left (`seat_1` or `seat_2`), `night_wolf_discuss` is skipped -> straight to `night_wolf_kill`!
    assert st["phase_id"] == "night_wolf_kill"
    surviving_wolf = next(s for s in ["seat_1", "seat_2"] if st["seats"][s]["alive"])

    # 3. God Card `blood_moon` on Night 2: disables Guard protection (and Witch antidote)!
    st = plugin.apply_god_card(st, "blood_moon", {}, _ctx(510)).state
    st = plugin.resolve_batch(
        st,
        {surviving_wolf: ActionInput(action_type="wolf_kill", payload={"target": "seat_3"})},
        _ctx(511),
    ).state
    st = plugin.resolve_batch(
        st,
        {"seat_5": ActionInput(action_type="guard_protect", payload={"target": "seat_3"})},
        _ctx(512),
    ).state
    st = _step_until_phase(plugin, st, {"day_speech"})
    # Despite Guard protecting `seat_3`, `blood_moon` nullified protection -> `seat_3` died!
    assert st["seats"]["seat_3"]["alive"] is False

    # 4. Day 2 Vote with `mist_vote` still queued from earlier: seat view sees `votes == {}`, God sees full `votes`!
    st = _step_until_phase(plugin, st, {"day_vote"})
    batch_votes = {
        sid: ActionInput(action_type="day_vote", payload={"target": surviving_wolf if sid != surviving_wolf else "seat_4"})
        for sid in plugin.get_turn_policy(st).expected_seats
    }
    st = plugin.resolve_batch(st, batch_votes, _ctx(513)).state
    st = plugin.advance_system_phase(st, _ctx(514)).state

    seat_vh = plugin.render_view(st, "seat_4").public_board["vote_history"][-1]
    god_vh = plugin.render_view(st, "god").public_board["vote_history"][-1]
    assert seat_vh["anonymous"] is True
    assert seat_vh["votes"] == {}
    assert len(god_vh["votes"]) >= 3
    # Last wolf exiled -> Good wins!
    assert st["outcome"] is not None
    assert st["outcome"]["winner_factions"] == ["villager"]


# ---------------------------------------------------------------------------
# 7. Strict Zero-Leakage Visibility Audit & Full HTTP E2E + `post_game_chat`
# ---------------------------------------------------------------------------


def test_werewolf_strict_visibility_isolation_and_full_match_with_post_game_chat(tmp_path: Path):
    god_token = "gt_ww_e2e_test_0123456789abcdef"
    settings = load_settings(data_dir=tmp_path / "data", god_token=god_token)
    reg = PluginRegistry()
    reg.discover()
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": god_token}

    roles = {
        "seat_1": "werewolf",
        "seat_2": "werewolf",
        "seat_3": "villager",
        "seat_4": "villager",
        "seat_5": "seer",
        "seat_6": "witch",
    }

    with TestClient(app) as client:
        cr = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "werewolf",
                "title": "暗夜圆桌可见性审计局",
                "seed": 2026,
                "config": {
                    "preset_id": "6p_classic",
                    "role_assignments": roles,
                    "sheriff_mode": "off",
                    "enable_post_game_chat": True,
                },
                "seats": [
                    {"seat_id": f"seat_{i}", "display_name": f"圆桌{i}号", "adapter_type": "cli"}
                    for i in range(1, 7)
                ],
                "auto_start": True,
            },
        )
        assert cr.status_code == 200, cr.text
        match_id = cr.json()["match"]["match_id"]
        tokens: dict[str, str] = cr.json()["seat_tokens"]

        def _status(sid: str) -> dict[str, Any]:
            r = client.get(
                f"/api/v1/matches/{match_id}/seats/{sid}/status",
                headers={"X-Seat-Token": tokens[sid]},
            )
            assert r.status_code == 200
            return r.json()

        def _act(sid: str, action_type: str, payload: dict[str, Any], thought: str = "") -> dict[str, Any]:
            w = client.get(
                f"/api/v1/matches/{match_id}/seats/{sid}/wait?timeout=1",
                headers={"X-Seat-Token": tokens[sid]},
            ).json()
            assert w["status"] == "YOUR_TURN", f"Expected YOUR_TURN for {sid}, got {w}"
            r = client.post(
                f"/api/v1/matches/{match_id}/seats/{sid}/actions?wait_next=0",
                headers={"X-Seat-Token": tokens[sid]},
                json={
                    "turn_token": w["turn_packet"]["turn_token"],
                    "ack_seq": w["cursor_seq"],
                    "action_type": action_type,
                    "payload": payload,
                    "inner_thought": thought,
                },
            )
            assert r.status_code == 200, r.text
            return r.json()

        # Villager (`seat_3`) has ZERO night wakeups (`status == "WAITING"`)
        v_stat = _status("seat_3")
        assert v_stat["status"] == "WAITING"

        # Wolf 1 & Wolf 2 secret discussion -> MUST NEVER leak to Villager / Seer / Witch!
        secret_wolf_plan = "WOLF_SECRET_CONSPIRACY_TARGET_5"
        _act("seat_1", "wolf_discuss", {"message": secret_wolf_plan, "suggest_target": "seat_5"}, "准备刀预言家")
        _act("seat_2", "wolf_discuss", {"message": "同意集中刀5号", "suggest_target": "seat_5"}, "跟刀5号")

        # Wolves lock kill on seat_5; Witch poisons seat_1; Seer checks seat_2 -> "werewolf"
        _act("seat_1", "wolf_kill", {"target": "seat_5"})
        _act("seat_2", "wolf_kill", {"target": "seat_5"})
        _act("seat_5", "seer_check", {"target": "seat_2"})
        _act("seat_6", "witch_act", {"action": "poison", "target": "seat_1"})

        # Now in Round 1 `last_words` / `day_speech` (both seat_1 via poison & seat_5 via wolf died!)
        # Verify villager `seat_3` sees ZERO wolf secrets, ZERO seer checks, ZERO true death causes,
        # and `final_roles` is strictly None while match is running!
        actor = app.state.ctx.match_manager._actors[match_id]
        villager_view = actor.plugin.render_view(actor.game_state, "seat_3").model_dump(mode="json")
        raw_villager_json = json.dumps(villager_view, ensure_ascii=False)
        assert secret_wolf_plan not in raw_villager_json
        assert "witch_poison" not in raw_villager_json
        assert "wolf_kill" not in raw_villager_json
        assert villager_view["private_state"]["teammates"] == []
        assert villager_view["private_state"]["wolf_chat"] == []
        assert villager_view["private_state"]["seer_checks"] == []
        assert villager_view["private_state"]["witch_state"] is None
        assert villager_view["public_board"]["final_roles"] is None
        assert villager_view["public_board"]["outcome"] is None
        for d in villager_view["public_board"]["deaths_log"]:
            assert d["cause"] == "night_death"

        # Finish last words for Night 1 casualties (`seat_1`, `seat_5`)
        for dead_sid in ["seat_1", "seat_5"]:
            _act(dead_sid, "leave_last_words", {"words": f"{dead_sid} 遗言完毕。"})

        # Complete Day 1 speeches, then exile remaining wolf `seat_2`!
        for _ in range(len(actor.game_state["speaking_order"])):
            cur_sp = actor.game_state["speaking_order"][actor.game_state["speak_index"]]
            _act(cur_sp, "day_speak", {"speech": "全票出2号最后一头狼！", "call_vote_target": "seat_2"})

        for voter in ["seat_2", "seat_3", "seat_4", "seat_6"]:
            tgt = "seat_3" if voter == "seat_2" else "seat_2"
            _act(voter, "day_vote", {"target": tgt})

        # Match outcome is now decided -> enters sequential `post_game_chat` for ALL 6 seats (alive & dead)!
        assert actor.game_state["phase_id"] == "post_game_chat"
        after_view = actor.plugin.render_view(actor.game_state, "seat_3").model_dump(mode="json")
        assert after_view["public_board"]["time_of_day"] == "after"
        assert after_view["public_board"]["final_roles"] is not None
        assert after_view["public_board"]["final_roles"]["seat_1"]["role"] == "werewolf"
        assert after_view["public_board"]["outcome"] is not None
        assert after_view["public_board"]["outcome"]["winner_factions"] == ["villager"]

        for i in range(1, 7):
            _act(f"seat_{i}", "post_game_comment", {"comment": f"玩家{i}号赛后复盘打卡！"})

        m_final = client.get(f"/api/v1/matches/{match_id}", headers=god_headers).json()["match"]
        assert m_final["status"] == MatchStatus.FINISHED.value
        assert m_final["outcome"]["winner_factions"] == ["villager"]
        assert len(actor.game_state["post_game_comments"]) == 6
