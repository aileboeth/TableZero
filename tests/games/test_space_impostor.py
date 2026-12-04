"""Comprehensive unit & simulation test suite for `space_impostor` plugin and `_template`."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import pytest

from server.core.errors import ErrorCode, GodInterventionRejectedError
from server.core.models import ActionInput, GameOutcome, TurnMode
from server.core.plugin_api import GamePlugin, StepContext
from server.core.registry import PluginRegistry
from server.core.visibility import PLATFORM_OWNED_GOD_ONLY_KEYS, VisibilityFilter
from server.games._template.plugin_skeleton import PLUGIN as TEMPLATE_PLUGIN
from server.games.space_impostor.god_cards import GOD_CARDS
from server.games.space_impostor.map_graph import (
    MONITORED_ROOMS,
    ROOM_IDS,
    ROOMS,
    VENT_NETWORKS,
    can_vent,
    can_walk,
)
from server.games.space_impostor.plugin import PLUGIN, SpaceImpostorPlugin
from server.games.space_impostor.schema import PRESET_DEFINITIONS


# ============================================================================
# Test Helpers
# ============================================================================


def make_seats(n: int) -> list[dict[str, Any]]:
    names = ["Red", "Blue", "Green", "Pink", "Orange", "Yellow", "Cyan", "Purple"]
    return [
        {
            "seat_id": f"seat_{i + 1}",
            "display_name": f"Agent-{names[i]}",
            "avatar_color": f"#00000{i}",
        }
        for i in range(n)
    ]


def make_ctx(seed: int = 42, round_no: int = 0, turn_seq: int = 0) -> StepContext:
    return StepContext(
        match_id="m_test_impostor",
        round_no=round_no,
        turn_seq=turn_seq,
        rng=random.Random(seed),
    )


def start_action_phase(
    plugin: SpaceImpostorPlugin,
    n: int,
    config: dict[str, Any] | None = None,
    seed: int = 101,
) -> tuple[dict[str, Any], StepContext]:
    ctx = make_ctx(seed=seed)
    res0 = plugin.init_state(make_seats(n), config or {}, ctx)
    assert res0.state["phase_id"] == "game_setup"
    res1 = plugin.advance_system_phase(res0.state, ctx)
    assert res1.state["phase_id"] == "action_phase"
    assert res1.state["action_round"] == 1
    return res1.state, ctx


def stay_idle(state: dict[str, Any], sid: str) -> ActionInput:
    return ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "stay",
            "move_to": state["seats"][sid]["room"],
            "room_action": "idle",
        },
    )


def walk_action(
    room: str,
    room_action: str = "idle",
    *,
    whisper: str | None = None,
    impostor_chat: str | None = None,
    sabotage_type: str | None = None,
) -> ActionInput:
    payload: dict[str, Any] = {
        "move_mode": "walk",
        "move_to": room,
        "room_action": room_action,
    }
    if whisper is not None:
        payload["whisper"] = whisper
    if impostor_chat is not None:
        payload["impostor_chat"] = impostor_chat
    if sabotage_type is not None:
        payload["sabotage_type"] = sabotage_type
    return ActionInput(action_type="action_turn", payload=payload)


def assert_no_forbidden_keys(obj: Any, forbidden: frozenset[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert k not in forbidden, f"Forbidden key leaked: {k}"
            assert_no_forbidden_keys(v, forbidden)
    elif isinstance(obj, list):
        for item in obj:
            assert_no_forbidden_keys(item, forbidden)


def run_full_simulation(
    plugin: SpaceImpostorPlugin,
    seat_count: int,
    preset: str,
    seed: int = 2026,
    max_steps: int = 260,
) -> tuple[dict[str, Any], GameOutcome, int]:
    """Drive a complete match from init_state to game_over verifying all invariants each step."""
    ctx = make_ctx(seed=seed)
    res = plugin.init_state(make_seats(seat_count), {"preset": preset}, ctx)
    state = res.state
    outcome = res.outcome
    steps = 0

    while outcome is None and steps < max_steps:
        steps += 1
        # Must always be strictly JSON serializable
        json.dumps(state, ensure_ascii=False)

        # God view purity assertion (zero platform-owned keys)
        god_view = plugin.render_view(state, "god")
        assert_no_forbidden_keys(god_view.model_dump(mode="json"), PLATFORM_OWNED_GOD_ONLY_KEYS)
        assert god_view.public_board["outcome"] is None

        # Player view isolation sanity check
        for sid in state["seat_order"]:
            p_view = plugin.render_view(state, sid)
            VisibilityFilter.sanitize_view_for_seat(p_view, sid)
            assert_no_forbidden_keys(p_view.model_dump(mode="json"), PLATFORM_OWNED_GOD_ONLY_KEYS)

        policy = plugin.get_turn_policy(state)
        prev_phase = state["phase_id"]

        if policy.mode == TurnMode.SYSTEM_AUTO:
            assert policy.expected_seats == []
            step_res = plugin.advance_system_phase(state, ctx)
        elif policy.mode == TurnMode.SEQUENTIAL:
            assert len(policy.expected_seats) == 1
            sid = policy.expected_seats[0]
            legal = plugin.get_legal_actions(state, sid)
            assert len(legal) >= 1
            # Validate default_action and every example
            assert plugin.validate_action(state, sid, plugin.default_action(state, sid)).ok
            for spec in legal:
                for ex in spec.examples:
                    assert plugin.validate_action(
                        state, sid, ActionInput(action_type=spec.action_type, payload=ex)
                    ).ok
            chosen = ActionInput(action_type=legal[0].action_type, payload=legal[0].examples[0])
            step_res = plugin.apply_action(state, sid, chosen, ctx)
        else:
            assert policy.mode == TurnMode.SIMULTANEOUS
            assert len(policy.expected_seats) >= 1
            batch: dict[str, ActionInput] = {}
            for sid in policy.expected_seats:
                legal = plugin.get_legal_actions(state, sid)
                assert len(legal) >= 1
                assert plugin.validate_action(state, sid, plugin.default_action(state, sid)).ok
                for spec in legal:
                    for ex in spec.examples:
                        assert plugin.validate_action(
                            state, sid, ActionInput(action_type=spec.action_type, payload=ex)
                        ).ok
                # Vote deterministically on meeting_vote to avoid endless skips when simulating
                if state["phase_id"] == "meeting_vote":
                    other_alive = [s for s in policy.expected_seats if s != sid]
                    target = other_alive[0] if (ctx.rng.random() < 0.7 and other_alive) else "skip"
                    batch[sid] = ActionInput(
                        action_type="meeting_vote", payload={"vote_target": target}
                    )
                else:
                    batch[sid] = ActionInput(
                        action_type=legal[0].action_type, payload=legal[0].examples[0]
                    )
                assert plugin.validate_action(state, sid, batch[sid]).ok
            step_res = plugin.resolve_batch(state, batch, ctx)

        state = step_res.state
        outcome = step_res.outcome or plugin.check_outcome(state)

        if step_res.next_phase is not None:
            is_ep = plugin.is_epoch_boundary(prev_phase, step_res.next_phase.phase_id, state)
            if prev_phase in {"meeting_tally", "last_words"} and step_res.next_phase.phase_id == "action_phase":
                assert is_ep is True
            else:
                assert is_ep is False

    assert outcome is not None, f"Simulation did not reach outcome within {max_steps} steps."
    assert state["phase_id"] == "game_over"
    return state, outcome, steps


# ============================================================================
# 1. Discovery, Contract, Topology & Presets
# ============================================================================


def test_registry_discovers_space_impostor_and_skips_template() -> None:
    registry = PluginRegistry()
    discovered = registry.discover()
    assert "space_impostor" in discovered
    assert "_template" not in discovered
    assert "liars_bar_template" not in discovered

    loaded = registry.get("space_impostor")
    assert isinstance(loaded, GamePlugin)
    assert loaded.manifest.game_id == "space_impostor"
    assert loaded.manifest.min_players == 4
    assert loaded.manifest.max_players == 8
    assert len(loaded.manifest.presets) == 6
    assert len(loaded.manifest.god_cards) == 5
    assert [f["id"] for f in loaded.manifest.factions] == ["crew", "impostor", "neutral"]
    for card in loaded.manifest.god_cards:
        assert len(card.allowed_phases) >= 1


def test_map_topology_symmetry_vents_and_cameras() -> None:
    assert len(ROOM_IDS) == 7
    # Undirected symmetry
    for rid, spec in ROOMS.items():
        for neighbor in spec.corridors:
            assert can_walk(rid, neighbor)
            assert can_walk(neighbor, rid)
            assert rid in ROOMS[neighbor].corridors

    # Dual independent vent networks & cafeteria has no vent
    assert ROOMS["cafeteria"].vent_net is None
    for other in ROOM_IDS:
        assert not can_vent("cafeteria", other)
        assert not can_vent(other, "cafeteria")

    west = set(VENT_NETWORKS["west_a"])
    east = set(VENT_NETWORKS["east_b"])
    assert west == {"reactor", "electrical", "medbay"}
    assert east == {"navigation", "storage", "security"}
    assert west.isdisjoint(east)
    for w1 in west:
        for w2 in west:
            assert can_vent(w1, w2) == (w1 != w2)
        for e in east:
            assert not can_vent(w1, e)

    assert set(MONITORED_ROOMS) == {"cafeteria", "storage", "reactor"}


def test_presets_and_config_validation() -> None:
    assert set(PRESET_DEFINITIONS.keys()) == {
        "compact_4p",
        "standard_5p",
        "tactical_6p_1imp",
        "tactical_6p_2imp",
        "classic_7p",
        "party_8p",
    }

    cfg4 = PLUGIN.validate_config({"preset": "compact_4p"}, 4)
    assert cfg4["tasks_per_crew"] == 3
    assert cfg4["kill_cooldown_initial"] == 1
    assert cfg4["kill_cooldown"] == 2
    assert cfg4["post_meeting_kill_cd"] == 2
    assert cfg4["enable_sheriff"] is False
    assert cfg4["enable_jester"] is False

    # Verify 4p total tasks == 3 * 3 == 9
    state4, _ = start_action_phase(PLUGIN, 4, {"preset": "compact_4p"})
    assert state4["total_tasks"] == 9

    with pytest.raises(ValueError):
        PLUGIN.validate_config({}, 3)
    with pytest.raises(ValueError):
        PLUGIN.validate_config({}, 9)
    with pytest.raises(ValueError):
        PLUGIN.validate_config({"impostor_count": 2}, 4)


# ============================================================================
# 2. Full Automated Simulations Across 4/5/6/7/8 Players (All 6 Presets)
# ============================================================================


@pytest.mark.parametrize(
    ("seat_count", "preset", "seed"),
    [
        (4, "compact_4p", 1001),
        (5, "standard_5p", 1002),
        (6, "tactical_6p_1imp", 1003),
        (6, "tactical_6p_2imp", 1004),
        (7, "classic_7p", 1005),
        (8, "party_8p", 1006),
    ],
)
def test_full_automated_simulations_4p_to_8p(seat_count: int, preset: str, seed: int) -> None:
    state_a, outcome_a, steps_a = run_full_simulation(PLUGIN, seat_count, preset, seed=seed)
    state_b, outcome_b, steps_b = run_full_simulation(PLUGIN, seat_count, preset, seed=seed)

    # Strict determinism for identical seed
    assert steps_a == steps_b
    assert outcome_a.model_dump(mode="json") == outcome_b.model_dump(mode="json")
    assert state_a["completed_tasks"] == state_b["completed_tasks"]
    assert state_a["phase_id"] == "game_over"
    # Final roles & outcome revealed at game_over in both player and god views
    p_view = PLUGIN.render_view(state_a, "seat_1")
    g_view = PLUGIN.render_view(state_a, "god")
    assert p_view.public_board["final_roles"] is not None
    assert len(p_view.public_board["final_roles"]) == seat_count
    assert p_view.public_board["outcome"] is not None
    assert g_view.public_board["outcome"] is not None
    assert p_view.public_board["outcome"]["winner_factions"] == outcome_a.winner_factions
    assert p_view.public_board["outcome"]["winner_seats"] == outcome_a.winner_seats
    assert p_view.public_board["outcome"]["reason"] == outcome_a.reason
    assert g_view.public_board["outcome"] == p_view.public_board["outcome"]


# ============================================================================
# 3. Starting-Room Ambush Kill (Fixes Infinite Kiting) & Task Overflow
# ============================================================================


def test_starting_room_ambush_intercepts_walk_and_engineer_vent() -> None:
    cfg = {
        "preset": "compact_4p",
        "enable_engineer": True,
        "kill_cooldown_initial": 0,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "engineer",
            "seat_3": "crewmate",
            "seat_4": "crewmate",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 4, cfg)
    # Place impostor + engineer together in electrical; crewmates in cafeteria & storage
    state["seats"]["seat_1"]["room"] = "electrical"
    state["seats"]["seat_2"]["room"] = "electrical"
    state["seats"]["seat_3"]["room"] = "cafeteria"
    state["seats"]["seat_4"]["room"] = "storage"

    # Reject kill with walk move_mode or non-same-room target
    bad_walk_kill = ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "walk",
            "move_to": "storage",
            "room_action": "kill",
            "target_seat_id": "seat_4",
        },
    )
    res_bad = PLUGIN.validate_action(state, "seat_1", bad_walk_kill)
    assert not res_bad.ok
    assert res_bad.error_code == ErrorCode.ERR_ILLEGAL_GAME_MOVE.value

    bad_far_target = ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "stay",
            "move_to": "electrical",
            "room_action": "kill",
            "target_seat_id": "seat_4",
        },
    )
    assert not PLUGIN.validate_action(state, "seat_1", bad_far_target).ok

    # Engineer tries to vent away from electrical -> medbay, while impostor ambushes with stay+kill
    engineer_unfinished_before = [
        t["room"] for t in state["seats"]["seat_2"]["personal_tasks"] if not t["completed"]
    ]
    assert len(engineer_unfinished_before) == 3

    actions = {
        "seat_1": ActionInput(
            action_type="action_turn",
            payload={
                "move_mode": "stay",
                "move_to": "electrical",
                "room_action": "kill",
                "target_seat_id": "seat_2",
            },
        ),
        "seat_2": ActionInput(
            action_type="action_turn",
            payload={
                "move_mode": "vent",
                "move_to": "medbay",
                "room_action": "idle",
            },
        ),
        "seat_3": stay_idle(state, "seat_3"),
        "seat_4": stay_idle(state, "seat_4"),
    }
    for sid, act in actions.items():
        assert PLUGIN.validate_action(state, sid, act).ok

    res = PLUGIN.resolve_batch(state, actions, ctx)
    new_state = res.state

    # Step 2 intercepted engineer BEFORE vent!
    assert new_state["seats"]["seat_2"]["alive"] is False
    assert new_state["seats"]["seat_2"]["room"] == "electrical"
    assert len(new_state["vent_events_last_round"]) == 0
    assert any(
        b["victim_seat_id"] == "seat_2" and b["room"] == "electrical"
        for b in new_state["bodies"]
    )
    # Action-phase victim immediately exits to save tokens
    assert "seat_2" in PLUGIN.get_exited_seats(new_state)
    # Impostor kill_cd reset to config.kill_cooldown (2)
    assert new_state["seats"]["seat_1"]["kill_cd"] == 2
    # Dead engineer's 3 unfinished tasks overflowed into shared_overflow_tasks!
    overflow_total = sum(len(v) for v in new_state["shared_overflow_tasks"].values())
    assert overflow_total == 3

    # Verify a surviving crewmate entering one of those rooms sees shared_tasks_here & can complete it
    overflow_room = engineer_unfinished_before[0]
    new_state["seats"]["seat_3"]["room"] = overflow_room
    crew_view = PLUGIN.render_view(new_state, "seat_3")
    assert len(crew_view.private_state["self"]["shared_tasks_here"]) >= 1


# ============================================================================
# 4. Dual Impostor Team Kill Cap Per Round (team_kills_per_round_cap = 1)
# ============================================================================


def test_dual_impostor_team_kill_cap_enforced_with_bystander_priority() -> None:
    cfg = {
        "preset": "tactical_6p_2imp",
        "kill_cooldown_initial": 0,
        "team_kills_per_round_cap": 1,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "impostor",
            "seat_3": "crewmate",
            "seat_4": "crewmate",
            "seat_5": "crewmate",
            "seat_6": "engineer",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 6, cfg)
    # Room A (cafeteria): imp seat_1 + victim seat_3 + bystander seat_4 (1 bystander)
    state["seats"]["seat_1"]["room"] = "cafeteria"
    state["seats"]["seat_3"]["room"] = "cafeteria"
    state["seats"]["seat_4"]["room"] = "cafeteria"
    # Room B (electrical): imp seat_2 + victim seat_5 (0 bystanders -> MUST win priority!)
    state["seats"]["seat_2"]["room"] = "electrical"
    state["seats"]["seat_5"]["room"] = "electrical"
    state["seats"]["seat_6"]["room"] = "navigation"

    actions = {
        "seat_1": ActionInput(
            action_type="action_turn",
            payload={
                "move_mode": "stay",
                "move_to": "cafeteria",
                "room_action": "kill",
                "target_seat_id": "seat_3",
            },
        ),
        "seat_2": ActionInput(
            action_type="action_turn",
            payload={
                "move_mode": "stay",
                "move_to": "electrical",
                "room_action": "kill",
                "target_seat_id": "seat_5",
            },
        ),
        "seat_3": stay_idle(state, "seat_3"),
        "seat_4": stay_idle(state, "seat_4"),
        "seat_5": stay_idle(state, "seat_5"),
        "seat_6": stay_idle(state, "seat_6"),
    }
    res = PLUGIN.resolve_batch(state, actions, ctx)
    ns = res.state

    # Exactly 1 kill succeeded: seat_2's clean room beat seat_1's witnessed room
    assert ns["seats"]["seat_5"]["alive"] is False
    assert ns["seats"]["seat_3"]["alive"] is True
    assert ns["seats"]["seat_2"]["kill_cd"] == 3  # tactical_6p_2imp kill_cooldown == 3
    # Blocked impostor does NOT consume cooldown and gets private notification
    assert ns["seats"]["seat_1"]["kill_cd"] == 0
    s1_view = PLUGIN.render_view(ns, "seat_1")
    assert any(
        c["type"] == "kill_blocked_team_cap"
        for c in s1_view.private_state["local_perception"]["last_round_clues"]
    )


# ============================================================================
# 5. Sheriff Misfire Suicide, Accurate Shot & Mutual Kill
# ============================================================================


def test_sheriff_misfire_kills_self_and_leaves_innocent_unharmed() -> None:
    cfg = {
        "preset": "standard_5p",
        "kill_cooldown_initial": 0,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "sheriff",
            "seat_3": "crewmate",
            "seat_4": "engineer",
            "seat_5": "crewmate",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 5, cfg)
    state["seats"]["seat_2"]["room"] = "medbay"
    state["seats"]["seat_3"]["room"] = "medbay"
    state["seats"]["seat_1"]["room"] = "navigation"
    state["seats"]["seat_4"]["room"] = "storage"
    state["seats"]["seat_5"]["room"] = "cafeteria"

    # Sheriff shoots innocent seat_3 while seat_3 walks to cafeteria
    actions = {
        "seat_1": stay_idle(state, "seat_1"),
        "seat_2": ActionInput(
            action_type="action_turn",
            payload={
                "move_mode": "stay",
                "move_to": "medbay",
                "room_action": "sheriff_shoot",
                "target_seat_id": "seat_3",
            },
        ),
        "seat_3": walk_action("cafeteria", "idle"),
        "seat_4": stay_idle(state, "seat_4"),
        "seat_5": stay_idle(state, "seat_5"),
    }
    res = PLUGIN.resolve_batch(state, actions, ctx)
    ns = res.state

    # Sheriff died by misfire; innocent seat_3 survived AND finished walking to cafeteria!
    assert ns["seats"]["seat_2"]["alive"] is False
    assert ns["seats"]["seat_2"]["death_cause"] == "sheriff_misfire"
    assert ns["seats"]["seat_3"]["alive"] is True
    assert ns["seats"]["seat_3"]["room"] == "cafeteria"
    assert "seat_2" in PLUGIN.get_exited_seats(ns)
    s3_clues = PLUGIN.render_view(ns, "seat_3").private_state["local_perception"]["last_round_clues"]
    assert any(c["type"] == "witnessed_sheriff_misfire" for c in s3_clues)


def test_sheriff_accurate_shot_and_mutual_kill() -> None:
    cfg = {
        "preset": "classic_7p",
        "kill_cooldown_initial": 0,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "impostor",
            "seat_3": "sheriff",
            "seat_4": "crewmate",
            "seat_5": "crewmate",
            "seat_6": "engineer",
            "seat_7": "jester",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 7, cfg)
    state["seats"]["seat_1"]["room"] = "reactor"
    state["seats"]["seat_3"]["room"] = "reactor"

    # Simultaneous impostor kill on sheriff + sheriff shot on impostor -> mutual kill!
    actions = {sid: stay_idle(state, sid) for sid in state["seat_order"]}
    actions["seat_1"] = ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "stay",
            "move_to": "reactor",
            "room_action": "kill",
            "target_seat_id": "seat_3",
        },
    )
    actions["seat_3"] = ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "stay",
            "move_to": "reactor",
            "room_action": "sheriff_shoot",
            "target_seat_id": "seat_1",
        },
    )
    res = PLUGIN.resolve_batch(state, actions, ctx)
    ns = res.state
    assert ns["seats"]["seat_1"]["alive"] is False
    assert ns["seats"]["seat_3"]["alive"] is False
    assert len(ns["bodies"]) == 2


# ============================================================================
# 6. Jester Ejection Win, Skipping last_words, & Cross-Exam Auto-Skip
# ============================================================================


def test_jester_ejected_wins_immediately_and_skips_last_words() -> None:
    cfg = {
        "preset": "tactical_6p_1imp",
        "speak_rounds": 1,
        "enable_cross_exam": True,
        "enable_last_words": True,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "jester",
            "seat_3": "sheriff",
            "seat_4": "engineer",
            "seat_5": "crewmate",
            "seat_6": "crewmate",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 6, cfg)

    # Trigger emergency meeting via seat_3
    actions = {sid: stay_idle(state, sid) for sid in state["seat_order"]}
    actions["seat_3"] = ActionInput(
        action_type="action_turn",
        payload={"move_mode": "stay", "move_to": "cafeteria", "room_action": "call_meeting"},
    )
    state = PLUGIN.resolve_batch(state, actions, ctx).state
    assert state["phase_id"] == "meeting_briefing"

    state = PLUGIN.advance_system_phase(state, ctx).state
    assert state["phase_id"] == "meeting_speak_r1"

    # All 6 speak WITHOUT @challenge -> must AUTO-SKIP meeting_cross_exam directly to meeting_vote!
    for _ in range(6):
        speaker = PLUGIN.get_turn_policy(state).expected_seats[0]
        res = PLUGIN.apply_action(
            state,
            speaker,
            ActionInput(
                action_type="meeting_speech",
                payload={"public_speech": "我怀疑 2 号行为很怪！", "challenge_target": None},
            ),
            ctx,
        )
        state = res.state

    assert state["phase_id"] == "meeting_vote"  # skipped meeting_cross_exam!

    # Majority votes out jester (seat_2)
    votes = {
        "seat_1": ActionInput(action_type="meeting_vote", payload={"vote_target": "seat_2"}),
        "seat_2": ActionInput(action_type="meeting_vote", payload={"vote_target": "skip"}),
        "seat_3": ActionInput(action_type="meeting_vote", payload={"vote_target": "seat_2"}),
        "seat_4": ActionInput(action_type="meeting_vote", payload={"vote_target": "seat_2"}),
        "seat_5": ActionInput(action_type="meeting_vote", payload={"vote_target": "seat_2"}),
        "seat_6": ActionInput(action_type="meeting_vote", payload={"vote_target": "skip"}),
    }
    state = PLUGIN.resolve_batch(state, votes, ctx).state
    assert state["phase_id"] == "meeting_tally"

    tally_res = PLUGIN.advance_system_phase(state, ctx)
    assert tally_res.outcome is not None
    assert tally_res.outcome.winner_seats == ["seat_2"]
    assert tally_res.outcome.winner_factions == ["neutral"]
    assert tally_res.outcome.summary_stats["win_code"] == "JESTER_WIN"
    # Game over directly — MUST skip last_words!
    assert tally_res.state["phase_id"] == "game_over"


def test_jester_killed_by_impostor_does_not_win() -> None:
    cfg = {
        "preset": "tactical_6p_1imp",
        "kill_cooldown_initial": 0,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "jester",
            "seat_3": "sheriff",
            "seat_4": "engineer",
            "seat_5": "crewmate",
            "seat_6": "crewmate",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 6, cfg)
    actions = {sid: stay_idle(state, sid) for sid in state["seat_order"]}
    actions["seat_1"] = ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "stay",
            "move_to": "cafeteria",
            "room_action": "kill",
            "target_seat_id": "seat_2",
        },
    )
    res = PLUGIN.resolve_batch(state, actions, ctx)
    assert res.state["seats"]["seat_2"]["alive"] is False
    assert res.outcome is None
    assert PLUGIN.check_outcome(res.state) is None


def test_cross_exam_runs_for_challenged_and_last_words_defers_exit() -> None:
    cfg = {
        "preset": "standard_5p",
        "speak_rounds": 1,
        "enable_cross_exam": True,
        "enable_last_words": True,
        "post_meeting_kill_cd": 2,
        "emergency_meeting_cooldown": 1,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "crewmate",
            "seat_3": "crewmate",
            "seat_4": "engineer",
            "seat_5": "sheriff",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 5, cfg)
    actions = {sid: stay_idle(state, sid) for sid in state["seat_order"]}
    actions["seat_2"] = ActionInput(
        action_type="action_turn",
        payload={"move_mode": "stay", "move_to": "cafeteria", "room_action": "call_meeting"},
    )
    state = PLUGIN.resolve_batch(state, actions, ctx).state
    state = PLUGIN.advance_system_phase(state, ctx).state

    # 3 distinct seats get challenged; top 2 by count/order enter meeting_cross_exam
    challenge_plan = {
        "seat_2": "seat_3",
        "seat_3": "seat_1",
        "seat_4": "seat_3",
        "seat_5": "seat_1",
        "seat_1": "seat_4",
    }
    for _ in range(5):
        sp = PLUGIN.get_turn_policy(state).expected_seats[0]
        state = PLUGIN.apply_action(
            state,
            sp,
            ActionInput(
                action_type="meeting_speech",
                payload={"public_speech": f"{sp} 质询发言", "challenge_target": challenge_plan[sp]},
            ),
            ctx,
        ).state

    assert state["phase_id"] == "meeting_cross_exam"
    # seat_1 (2) and seat_3 (2) win top-2 over seat_4 (1)
    assert state["meeting"]["cross_exam_queue"] == ["seat_1", "seat_3"]

    for expected_target in ["seat_1", "seat_3"]:
        assert PLUGIN.get_turn_policy(state).expected_seats == [expected_target]
        view = PLUGIN.render_view(state, expected_target)
        assert len(view.private_state["meeting_private"]["challenges_against_you"]) == 2
        state = PLUGIN.apply_action(
            state,
            expected_target,
            ActionInput(
                action_type="meeting_speech",
                payload={"public_speech": "我澄清我的路线。", "challenge_target": None},
            ),
            ctx,
        ).state

    assert state["phase_id"] == "meeting_vote"

    # Vote out innocent seat_2 (leaves 3 crew vs 1 imp -> game continues, enters last_words)
    votes = {
        sid: ActionInput(
            action_type="meeting_vote",
            payload={"vote_target": "skip" if sid == "seat_2" else "seat_2"},
        )
        for sid in state["seat_order"]
    }
    state = PLUGIN.resolve_batch(state, votes, ctx).state
    state = PLUGIN.advance_system_phase(state, ctx).state
    assert state["phase_id"] == "last_words"
    assert PLUGIN.get_turn_policy(state).expected_seats == ["seat_2"]
    # While speaking last words, seat_2 must NOT yet be in get_exited_seats!
    assert "seat_2" not in PLUGIN.get_exited_seats(state)

    lw_res = PLUGIN.apply_action(
        state,
        "seat_2",
        ActionInput(action_type="last_words", payload={"public_speech": "我是好人，小心1号！"}),
        ctx,
    )
    ns = lw_res.state
    assert ns["phase_id"] == "action_phase"
    assert PLUGIN.is_epoch_boundary("last_words", "action_phase", ns) is True
    assert "seat_2" in PLUGIN.get_exited_seats(ns)
    assert ns["seats"]["seat_1"]["kill_cd"] == 2
    assert ns["emergency_meeting_global_cd"] == 1


# ============================================================================
# 7. Blackout Blinding Zero-Leakage Guarantee & Cameras Snow
# ============================================================================


def test_blackout_blinding_zero_leakage_for_crew_and_night_vision_for_impostor() -> None:
    cfg = {
        "preset": "standard_5p",
        "kill_cooldown_initial": 0,
        "sabotage_cooldown_initial": 0,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "crewmate",
            "seat_3": "crewmate",
            "seat_4": "engineer",
            "seat_5": "sheriff",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 5, cfg)

    # Round 1: impostor triggers lights_out; takes effect at end of Round 1
    r1_actions = {sid: stay_idle(state, sid) for sid in state["seat_order"]}
    r1_actions["seat_1"] = ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "stay",
            "move_to": "cafeteria",
            "room_action": "sabotage",
            "sabotage_type": "lights_out",
        },
    )
    r1_actions["seat_4"] = walk_action("security", "idle")
    state = PLUGIN.resolve_batch(state, r1_actions, ctx).state
    assert state["active_sabotage"]["type"] == "lights_out"

    # Verify view BEFORE round 2 actions: crew blinded, impostor has night vision
    crew_view = PLUGIN.render_view(state, "seat_2")
    lp_crew = crew_view.private_state["local_perception"]
    assert lp_crew["lights_blinded"] is True
    assert lp_crew["room_occupants"] is None
    assert lp_crew["room_silhouettes_count"] == 3  # seat_1, seat_3, seat_5 in cafeteria

    imp_view = PLUGIN.render_view(state, "seat_1")
    lp_imp = imp_view.private_state["local_perception"]
    assert lp_imp["lights_blinded"] is False
    assert set(lp_imp["room_occupants"]) == {"seat_2", "seat_3", "seat_5"}
    assert lp_imp["room_silhouettes_count"] is None

    # Round 2 (in blackout): seat_1 kills seat_5 right in front of seat_2;
    # seat_3 walks to medbay; seat_4 watches cams in security (gets snow!)
    r2_actions = {
        "seat_1": ActionInput(
            action_type="action_turn",
            payload={
                "move_mode": "stay",
                "move_to": "cafeteria",
                "room_action": "kill",
                "target_seat_id": "seat_5",
            },
        ),
        "seat_2": stay_idle(state, "seat_2"),
        "seat_3": walk_action("medbay", "idle"),
        "seat_4": ActionInput(
            action_type="action_turn",
            payload={"move_mode": "stay", "move_to": "security", "room_action": "watch_cams"},
        ),
        "seat_5": stay_idle(state, "seat_5"),
    }
    res2 = PLUGIN.resolve_batch(state, r2_actions, ctx)
    ns = res2.state

    # Crew bystander seat_2 witnessed kill & departure in blackout -> ZERO name/seat_id leak!
    s2_view = PLUGIN.render_view(ns, "seat_2")
    s2_lp = s2_view.private_state["local_perception"]
    assert s2_lp["lights_blinded"] is True
    assert s2_lp["room_occupants"] is None
    clues = s2_lp["last_round_clues"]
    assert any(c["type"] == "witnessed_kill" and c["blinded"] is True for c in clues)
    assert any(c["type"] == "saw_leave" and c["blinded"] is True for c in clues)
    for clue in clues:
        assert clue["actor_seat_id"] is None
        assert "seat_1" not in clue["text"]
        assert "Agent-Red" not in clue["text"]
        assert "seat_3" not in clue["text"]
        assert "Agent-Green" not in clue["text"]

    # Security cameras return signal_lost snow in blackout
    s4_view = PLUGIN.render_view(ns, "seat_4")
    cam_snap = s4_view.private_state["local_perception"]["cam_snapshot"]
    assert cam_snap is not None
    assert cam_snap["signal_lost"] is True
    assert cam_snap["rooms"] == {}

    # Repair lights in electrical restores lighting
    ns["seats"]["seat_2"]["room"] = "electrical"
    r3_actions = {sid: stay_idle(ns, sid) for sid in PLUGIN._alive_seat_ids(ns)}
    r3_actions["seat_2"] = ActionInput(
        action_type="action_turn",
        payload={"move_mode": "stay", "move_to": "electrical", "room_action": "fix_sabotage"},
    )
    ns = PLUGIN.resolve_batch(ns, r3_actions, ctx).state
    assert ns["active_sabotage"] is None
    assert PLUGIN.render_view(ns, "seat_2").private_state["local_perception"]["lights_blinded"] is False


# ============================================================================
# 8. Medbay Bio-Scan Unified Witness, Cameras Red Light, Report Body & Reactor
# ============================================================================


def test_medbay_scan_witness_and_cameras_red_light() -> None:
    cfg = {
        "preset": "compact_4p",
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "crewmate",
            "seat_3": "crewmate",
            "seat_4": "crewmate",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 4, cfg)
    # Give seat_2 explicit medbay visual scan task
    state["seats"]["seat_2"]["personal_tasks"][0] = {
        "task_id": "t_scan_1",
        "task_key": "medbay_scan",
        "room": "medbay",
        "name": "生物特征扫描",
        "completed": False,
        "is_visual_scan": True,
        "is_shared": False,
        "is_fake": False,
    }
    # seat_2 & seat_3 walk to medbay (seat_2 scans, seat_3 idles); seat_4 watches cams in security; seat_1 stays in cafeteria
    actions = {
        "seat_1": stay_idle(state, "seat_1"),
        "seat_2": walk_action("medbay", "do_task"),
        "seat_3": walk_action("medbay", "idle"),
        "seat_4": walk_action("security", "watch_cams"),
    }
    res = PLUGIN.resolve_batch(state, actions, ctx)
    ns = res.state

    # seat_3 in medbay at Step 4 receives witnessed_medbay_scan!
    s3_clues = PLUGIN.render_view(ns, "seat_3").private_state["local_perception"]["last_round_clues"]
    assert any(
        c["type"] == "witnessed_medbay_scan" and c["actor_seat_id"] == "seat_2"
        for c in s3_clues
    )
    # seat_1 stayed in monitored cafeteria -> receives cam_red_light == True!
    assert PLUGIN.render_view(ns, "seat_1").private_state["local_perception"]["cam_red_light"] is True
    # seat_2 in unmonitored medbay -> cam_red_light == False
    assert PLUGIN.render_view(ns, "seat_2").private_state["local_perception"]["cam_red_light"] is False
    # seat_4 gets 3-room camera snapshot showing seat_1 in cafeteria
    cam = PLUGIN.render_view(ns, "seat_4").private_state["local_perception"]["cam_snapshot"]
    assert cam["signal_lost"] is False
    assert "seat_1" in cam["rooms"]["cafeteria"]["occupants_end"]


def test_report_body_reachability_and_reactor_meltdown_dual_modes() -> None:
    # A. Report body requires body already present at round start + stay
    cfg4 = {
        "preset": "compact_4p",
        "kill_cooldown_initial": 0,
        "reactor_countdown_rounds": 2,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "crewmate",
            "seat_3": "crewmate",
            "seat_4": "crewmate",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 4, cfg4)
    state["seats"]["seat_1"]["room"] = "electrical"
    state["seats"]["seat_2"]["room"] = "electrical"
    state["seats"]["seat_3"]["room"] = "storage"
    state["seats"]["seat_4"]["room"] = "cafeteria"

    # Seat 3 cannot walk into electrical and report_body on the same turn
    bad_report = ActionInput(
        action_type="action_turn",
        payload={"move_mode": "walk", "move_to": "electrical", "room_action": "report_body"},
    )
    assert not PLUGIN.validate_action(state, "seat_3", bad_report).ok

    # Round 1: seat_1 kills seat_2 in electrical; seat_3 walks into electrical
    r1 = {
        "seat_1": ActionInput(
            action_type="action_turn",
            payload={
                "move_mode": "stay",
                "move_to": "electrical",
                "room_action": "kill",
                "target_seat_id": "seat_2",
            },
        ),
        "seat_2": stay_idle(state, "seat_2"),
        "seat_3": walk_action("electrical", "idle"),
        "seat_4": stay_idle(state, "seat_4"),
    }
    state = PLUGIN.resolve_batch(state, r1, ctx).state
    # Now seat_3 sees body in electrical and can stay + report_body!
    s3_view = PLUGIN.render_view(state, "seat_3")
    assert s3_view.private_state["local_perception"]["bodies_here"] == [{"victim_seat_id": "seat_2"}]
    report_act = ActionInput(
        action_type="action_turn",
        payload={"move_mode": "stay", "move_to": "electrical", "room_action": "report_body"},
    )
    assert PLUGIN.validate_action(state, "seat_3", report_act).ok

    # B. Reactor meltdown countdown to 0 triggers IMPOSTOR_WIN_SABOTAGE
    state2, ctx2 = start_action_phase(PLUGIN, 4, cfg4)
    r1_sab = {sid: stay_idle(state2, sid) for sid in state2["seat_order"]}
    r1_sab["seat_1"] = ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "stay",
            "move_to": "cafeteria",
            "room_action": "sabotage",
            "sabotage_type": "reactor_meltdown",
        },
    )
    state2 = PLUGIN.resolve_batch(state2, r1_sab, ctx2).state
    assert state2["active_sabotage"]["countdown"] == 2
    # Ignore reactor for 2 rounds -> countdown reaches 0 -> IMPOSTOR_WIN_SABOTAGE
    state2 = PLUGIN.resolve_batch(
        state2, {sid: stay_idle(state2, sid) for sid in state2["seat_order"]}, ctx2
    ).state
    assert state2["active_sabotage"]["countdown"] == 1
    final_res = PLUGIN.resolve_batch(
        state2, {sid: stay_idle(state2, sid) for sid in state2["seat_order"]}, ctx2
    )
    assert final_res.outcome is not None
    assert final_res.outcome.summary_stats["win_code"] == "IMPOSTOR_WIN_SABOTAGE"
    assert final_res.outcome.winner_factions == ["impostor"]

    # C. 6p reactor requires BOTH reactor and navigation fixes
    state6, ctx6 = start_action_phase(PLUGIN, 6, {"preset": "tactical_6p_1imp", "sabotage_cooldown_initial": 0})
    imp6 = [sid for sid in state6["seat_order"] if state6["seats"][sid]["role"] == "impostor"][0]
    others6 = [sid for sid in state6["seat_order"] if sid != imp6]
    a6 = {sid: stay_idle(state6, sid) for sid in state6["seat_order"]}
    a6[imp6] = ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "stay",
            "move_to": "cafeteria",
            "room_action": "sabotage",
            "sabotage_type": "reactor_meltdown",
        },
    )
    state6 = PLUGIN.resolve_batch(state6, a6, ctx6).state
    assert state6["active_sabotage"]["dual_point"] is True

    # Fix only reactor -> still active
    state6["seats"][others6[0]]["room"] = "reactor"
    a6_r = {sid: stay_idle(state6, sid) for sid in state6["seat_order"]}
    a6_r[others6[0]] = ActionInput(
        action_type="action_turn",
        payload={"move_mode": "stay", "move_to": "reactor", "room_action": "fix_sabotage"},
    )
    state6 = PLUGIN.resolve_batch(state6, a6_r, ctx6).state
    assert state6["active_sabotage"] is not None
    assert state6["active_sabotage"]["fixed_reactor"] is True

    # Fix navigation -> resolved!
    state6["seats"][others6[1]]["room"] = "navigation"
    a6_n = {sid: stay_idle(state6, sid) for sid in state6["seat_order"]}
    a6_n[others6[1]] = ActionInput(
        action_type="action_turn",
        payload={"move_mode": "stay", "move_to": "navigation", "room_action": "fix_sabotage"},
    )
    state6 = PLUGIN.resolve_batch(state6, a6_n, ctx6).state
    assert state6["active_sabotage"] is None


# ============================================================================
# 9. All 5 God Event Cards & allowed_phases Boundary Enforcement
# ============================================================================


def test_all_five_god_cards_and_phase_boundaries() -> None:
    assert {c.card_id for c in GOD_CARDS} == {
        "blackout_surge",
        "truth_serum",
        "wormhole_swap",
        "anonymous_tip",
        "force_meeting",
    }

    state, ctx = start_action_phase(PLUGIN, 4, {"preset": "compact_4p"})
    state["seats"]["seat_1"]["room"] = "medbay"
    state["seats"]["seat_2"]["room"] = "navigation"
    state["seats"]["seat_3"]["room"] = "electrical"
    state["seats"]["seat_4"]["room"] = "cafeteria"

    # 1. blackout_surge (action_phase allowed, doesn't consume sabotage_cd)
    res_b = PLUGIN.apply_god_card(state, "blackout_surge", {"duration_rounds": 1}, ctx)
    assert res_b.state["active_sabotage"]["type"] == "lights_out"
    assert res_b.state["active_sabotage"]["god_surge"] is True
    assert res_b.state["sabotage_cd"] == 0
    # After 1 round passes, blackout_surge auto-expires
    res_b_next = PLUGIN.resolve_batch(
        res_b.state,
        {sid: stay_idle(res_b.state, sid) for sid in res_b.state["seat_order"]},
        ctx,
    )
    assert res_b_next.state["active_sabotage"] is None

    # 2. wormhole_swap (swaps two seats, zero leak to bystanders)
    res_w = PLUGIN.apply_god_card(
        state, "wormhole_swap", {"seat_a": "seat_1", "seat_b": "seat_2"}, ctx
    )
    assert res_w.state["seats"]["seat_1"]["room"] == "navigation"
    assert res_w.state["seats"]["seat_2"]["room"] == "medbay"
    pub_ev = [e for e in res_w.events if e.visibility.scope == "public"][0]
    assert "seat_1" not in pub_ev.summary_text and "seat_2" not in pub_ev.summary_text

    # 3. anonymous_tip (private audience only visible to target seat)
    res_t = PLUGIN.apply_god_card(
        state,
        "anonymous_tip",
        {"audience": "seat_3", "message": "雷达探测到西翼管道刚被开启"},
        ctx,
    )
    assert "雷达探测到西翼管道刚被开启" in PLUGIN.render_view(res_t.state, "seat_3").private_state["local_perception"]["anonymous_tips"]
    assert PLUGIN.render_view(res_t.state, "seat_1").private_state["local_perception"]["anonymous_tips"] == []

    # 4. truth_serum (visible to target & god, hidden from other players)
    res_ts = PLUGIN.apply_god_card(
        state,
        "truth_serum",
        {"target_seat_id": "seat_1", "question_prompt": "必须如实说出上回合所在房间"},
        ctx,
    )
    assert "truth_serum_prompt" in PLUGIN.render_view(res_ts.state, "seat_1").private_state["self"]
    assert "truth_serum_prompt" not in PLUGIN.render_view(res_ts.state, "seat_2").private_state["self"]
    assert PLUGIN.render_view(res_ts.state, "god").private_state["all_seats"]["seat_1"]["truth_serum_active"] is True

    # 5. force_meeting (enters meeting_briefing without consuming any seat's emergency_meetings_left)
    before_meetings_left = {
        sid: state["seats"][sid]["emergency_meetings_left"] for sid in state["seat_order"]
    }
    res_fm = PLUGIN.apply_god_card(
        state, "force_meeting", {"announcement": "上帝强制全员开会！"}, ctx
    )
    assert res_fm.state["phase_id"] == "meeting_briefing"
    for sid, left in before_meetings_left.items():
        assert res_fm.state["seats"][sid]["emergency_meetings_left"] == left

    # Verify allowed_phases boundary enforcement during meeting_vote
    meeting_state = PLUGIN.advance_system_phase(res_fm.state, ctx).state
    meeting_state["phase_id"] = "meeting_vote"
    for forbidden_in_vote in ("blackout_surge", "wormhole_swap", "force_meeting", "truth_serum"):
        with pytest.raises(GodInterventionRejectedError):
            PLUGIN.apply_god_card(
                meeting_state,
                forbidden_in_vote,
                {"target_seat_id": "seat_1"} if forbidden_in_vote == "truth_serum" else {},
                ctx,
            )
    # anonymous_tip has allowed_phases=["*"] so it IS allowed during meeting_vote!
    tip_in_vote = PLUGIN.apply_god_card(
        meeting_state, "anonymous_tip", {"audience": "all", "message": "投票前最后线索"}, ctx
    )
    assert "投票前最后线索" in PLUGIN.render_view(tip_in_vote.state, "seat_1").private_state["local_perception"]["anonymous_tips"]


# ============================================================================
# 10. Prompts L0 Stability, Private Brief Zero-Leak, & _template Verification
# ============================================================================


def test_prompts_l0_stability_and_private_brief_isolation() -> None:
    seats = make_seats(6)
    cfg = PLUGIN.validate_config({"preset": "tactical_6p_2imp"}, 6)
    p1 = PLUGIN.render_rules_prompt(cfg, seats)
    p2 = PLUGIN.render_rules_prompt(cfg, seats)
    assert p1 == p2  # Byte-identical for L0 Prompt Cache
    assert "move_to" in p1
    assert "cafeteria" in p1

    state, _ = start_action_phase(PLUGIN, 6, cfg)
    imps = [sid for sid in state["seat_order"] if state["seats"][sid]["role"] == "impostor"]
    crews = [sid for sid in state["seat_order"] if state["seats"][sid]["faction"] == "crew"]

    # Crew brief MUST NOT leak any impostor seat_id
    crew_brief = PLUGIN.render_private_brief(state, crews[0])
    for imp_id in imps:
        assert imp_id not in crew_brief

    # Impostor brief MUST mention fellow impostor in 2-impostor game
    imp_brief = PLUGIN.render_private_brief(state, imps[0])
    assert imps[1] in imp_brief


# ============================================================================
# 11. Deep Edge Cases: Whispers/ImpostorChat, Vents/Crossings, 4p Shared Pool Win,
#     Hidden Ejects, Blackout Medbay Suppression, & Game-Over Skip Last Words
# ============================================================================


def test_whisper_impostor_chat_isolation_and_truncation() -> None:
    cfg = {
        "preset": "tactical_6p_2imp",
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "impostor",
            "seat_3": "crewmate",
            "seat_4": "crewmate",
            "seat_5": "crewmate",
            "seat_6": "engineer",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 6, cfg)
    state["seats"]["seat_1"]["room"] = "electrical"
    state["seats"]["seat_3"]["room"] = "electrical"
    state["seats"]["seat_2"]["room"] = "navigation"
    state["seats"]["seat_4"]["room"] = "cafeteria"
    state["seats"]["seat_5"]["room"] = "storage"
    state["seats"]["seat_6"]["room"] = "medbay"

    long_whisper = "甲" * 120
    long_imp_chat = "密" * 110
    actions = {sid: stay_idle(state, sid) for sid in state["seat_order"]}
    actions["seat_1"] = ActionInput(
        action_type="action_turn",
        payload={
            "whisper": long_whisper,
            "impostor_chat": long_imp_chat,
            "move_mode": "stay",
            "move_to": "electrical",
            "room_action": "idle",
        },
    )
    res = PLUGIN.resolve_batch(state, actions, ctx)
    ns = res.state

    # Only seat_3 (same room at start) heard whisper, safely truncated to <= 80 chars
    s3_whispers = PLUGIN.render_view(ns, "seat_3").private_state["local_perception"]["heard_whispers"]
    assert len(s3_whispers) == 1
    assert s3_whispers[0]["from_seat_id"] == "seat_1"
    assert len(s3_whispers[0]["text"]) == 80
    assert s3_whispers[0]["text"].endswith("…")
    assert PLUGIN.render_view(ns, "seat_4").private_state["local_perception"]["heard_whispers"] == []

    # Only fellow impostor seat_2 received impostor_chat; crew views don't even have the inbox key
    s2_inbox = PLUGIN.render_view(ns, "seat_2").private_state["local_perception"]["impostor_chat_inbox"]
    assert len(s2_inbox) == 1
    assert len(s2_inbox[0]["text"]) == 80
    assert "impostor_chat_inbox" not in PLUGIN.render_view(ns, "seat_3").private_state["local_perception"]
    assert "fellow_impostors" not in PLUGIN.render_view(ns, "seat_3").private_state["self"]


def test_4p_endgame_2v1_shared_overflow_tasks_crew_win() -> None:
    cfg = {
        "preset": "compact_4p",
        "kill_cooldown_initial": 0,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "crewmate",
            "seat_3": "crewmate",
            "seat_4": "crewmate",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 4, cfg)
    assert state["total_tasks"] == 9
    # Mark 7 of 9 tasks already done, leaving 1 on seat_2 (in electrical) and 1 on seat_3 (in storage)
    for sid in ("seat_2", "seat_3", "seat_4"):
        for t in state["seats"][sid]["personal_tasks"]:
            t["completed"] = True
    state["seats"]["seat_2"]["personal_tasks"][0]["completed"] = False
    state["seats"]["seat_2"]["personal_tasks"][0]["room"] = "electrical"
    state["seats"]["seat_3"]["personal_tasks"][0]["completed"] = False
    state["seats"]["seat_3"]["personal_tasks"][0]["room"] = "storage"
    state["completed_tasks"] = 7

    # Round 1: seat_1 kills seat_2 in electrical -> enters 2v1, seat_2's task overflows to electrical
    state["seats"]["seat_1"]["room"] = "electrical"
    state["seats"]["seat_2"]["room"] = "electrical"
    state["seats"]["seat_3"]["room"] = "storage"
    state["seats"]["seat_4"]["room"] = "storage"

    r1 = {
        "seat_1": ActionInput(
            action_type="action_turn",
            payload={
                "move_mode": "stay",
                "move_to": "electrical",
                "room_action": "kill",
                "target_seat_id": "seat_2",
            },
        ),
        "seat_2": stay_idle(state, "seat_2"),
        "seat_3": ActionInput(
            action_type="action_turn",
            payload={"move_mode": "stay", "move_to": "storage", "room_action": "do_task"},
        ),
        "seat_4": walk_action("electrical", "idle"),
    }
    state = PLUGIN.resolve_batch(state, r1, ctx).state
    assert state["completed_tasks"] == 8
    assert state["seats"]["seat_2"]["alive"] is False
    assert len(state["shared_overflow_tasks"]["electrical"]) == 1

    # Round 2: surviving seat_4 completes seat_2's overflowed task in electrical -> 9/9 CREW_WIN_TASKS!
    r2 = {
        "seat_1": stay_idle(state, "seat_1"),
        "seat_3": stay_idle(state, "seat_3"),
        "seat_4": ActionInput(
            action_type="action_turn",
            payload={"move_mode": "stay", "move_to": "electrical", "room_action": "do_task"},
        ),
    }
    res2 = PLUGIN.resolve_batch(state, r2, ctx)
    assert res2.outcome is not None
    assert res2.outcome.summary_stats["win_code"] == "CREW_WIN_TASKS"
    assert res2.outcome.winner_factions == ["crew"]
    assert res2.state["completed_tasks"] == 9


def test_corridor_crossing_vent_witness_and_blackout_medbay_suppression() -> None:
    cfg = {
        "preset": "standard_5p",
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "crewmate",
            "seat_3": "crewmate",
            "seat_4": "engineer",
            "seat_5": "sheriff",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 5, cfg)
    # Setup: seat_2 & seat_3 cross corridor cafeteria <-> storage;
    # seat_4 (engineer) vents reactor -> electrical while seat_1 stays in reactor & seat_5 stays in electrical
    state["seats"]["seat_1"]["room"] = "reactor"
    state["seats"]["seat_4"]["room"] = "reactor"
    state["seats"]["seat_5"]["room"] = "electrical"
    state["seats"]["seat_2"]["room"] = "cafeteria"
    state["seats"]["seat_3"]["room"] = "storage"

    r1 = {
        "seat_1": stay_idle(state, "seat_1"),
        "seat_2": walk_action("storage", "idle"),
        "seat_3": walk_action("cafeteria", "idle"),
        "seat_4": ActionInput(
            action_type="action_turn",
            payload={"move_mode": "vent", "move_to": "electrical", "room_action": "idle"},
        ),
        "seat_5": stay_idle(state, "seat_5"),
    }
    ns = PLUGIN.resolve_batch(state, r1, ctx).state

    s2_clues = PLUGIN.render_view(ns, "seat_2").private_state["local_perception"]["last_round_clues"]
    s3_clues = PLUGIN.render_view(ns, "seat_3").private_state["local_perception"]["last_round_clues"]
    assert any(c["type"] == "corridor_crossing" and c["actor_seat_id"] == "seat_3" for c in s2_clues)
    assert any(c["type"] == "corridor_crossing" and c["actor_seat_id"] == "seat_2" for c in s3_clues)

    s1_clues = PLUGIN.render_view(ns, "seat_1").private_state["local_perception"]["last_round_clues"]
    s5_clues = PLUGIN.render_view(ns, "seat_5").private_state["local_perception"]["last_round_clues"]
    assert any(c["type"] == "saw_vent_enter" and c["actor_seat_id"] == "seat_4" for c in s1_clues)
    assert any(c["type"] == "saw_vent_exit" and c["actor_seat_id"] == "seat_4" for c in s5_clues)
    assert ns["seats"]["seat_4"]["engineer_vents_left"] == 2
    assert ns["seats"]["seat_4"]["vent_cd"] == 2

    # Verify medbay bio-scan produces NO witness clue during blackout
    ns["active_sabotage"] = {"type": "lights_out", "god_surge": False}
    ns["seats"]["seat_2"]["room"] = "medbay"
    ns["seats"]["seat_3"]["room"] = "medbay"
    ns["seats"]["seat_2"]["personal_tasks"][0] = {
        "task_id": "t_blackout_scan",
        "task_key": "medbay_scan",
        "room": "medbay",
        "name": "生物特征扫描",
        "completed": False,
        "is_visual_scan": True,
        "is_shared": False,
        "is_fake": False,
    }
    r2 = {sid: stay_idle(ns, sid) for sid in PLUGIN._alive_seat_ids(ns)}
    r2["seat_2"] = ActionInput(
        action_type="action_turn",
        payload={"move_mode": "stay", "move_to": "medbay", "room_action": "do_task"},
    )
    ns2 = PLUGIN.resolve_batch(ns, r2, ctx).state
    s3_clues_dark = PLUGIN.render_view(ns2, "seat_3").private_state["local_perception"]["last_round_clues"]
    assert not any(c["type"] == "witnessed_medbay_scan" for c in s3_clues_dark)


def test_hidden_confirm_ejects_and_impostor_eliminated_skips_last_words() -> None:
    cfg = {
        "preset": "compact_4p",
        "confirm_ejects": False,
        "speak_rounds": 1,
        "enable_cross_exam": False,
        "enable_last_words": True,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "crewmate",
            "seat_3": "crewmate",
            "seat_4": "crewmate",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 4, cfg)
    # Trigger meeting via seat_2
    a = {sid: stay_idle(state, sid) for sid in state["seat_order"]}
    a["seat_2"] = ActionInput(
        action_type="action_turn",
        payload={"move_mode": "stay", "move_to": "cafeteria", "room_action": "call_meeting"},
    )
    state = PLUGIN.resolve_batch(state, a, ctx).state
    state = PLUGIN.advance_system_phase(state, ctx).state
    for _ in range(4):
        sp = PLUGIN.get_turn_policy(state).expected_seats[0]
        state = PLUGIN.apply_action(
            state,
            sp,
            ActionInput(action_type="meeting_speech", payload={"public_speech": "投1号！"}),
            ctx,
        ).state

    # Vote out sole impostor seat_1 -> CREW_WIN_ELIMINATION skips last_words immediately!
    votes = {
        "seat_1": ActionInput(action_type="meeting_vote", payload={"vote_target": "skip"}),
        "seat_2": ActionInput(action_type="meeting_vote", payload={"vote_target": "seat_1"}),
        "seat_3": ActionInput(action_type="meeting_vote", payload={"vote_target": "seat_1"}),
        "seat_4": ActionInput(action_type="meeting_vote", payload={"vote_target": "seat_1"}),
    }
    state = PLUGIN.resolve_batch(state, votes, ctx).state
    tally_res = PLUGIN.advance_system_phase(state, ctx)
    assert tally_res.outcome is not None
    assert tally_res.outcome.summary_stats["win_code"] == "CREW_WIN_ELIMINATION"
    assert tally_res.state["phase_id"] == "game_over"
    # Check tally event had confirmed_role=None since confirm_ejects=False
    tally_ev = [e for e in tally_res.events if e.event_type == "game.meeting_tally"][0]
    assert tally_ev.payload["confirmed_role"] is None


def test_blackout_surge_rejected_during_reactor_meltdown() -> None:
    state, ctx = start_action_phase(PLUGIN, 4, {"preset": "compact_4p"})
    state["active_sabotage"] = {
        "type": "reactor_meltdown",
        "countdown": 3,
        "dual_point": False,
        "fix_points": 0,
        "required_points": 2,
    }
    with pytest.raises(GodInterventionRejectedError):
        PLUGIN.apply_god_card(state, "blackout_surge", {"duration_rounds": 1}, ctx)


def test_template_skeleton_conforms_to_protocol_and_runs() -> None:
    PluginRegistry._validate_plugin(TEMPLATE_PLUGIN)
    assert isinstance(TEMPLATE_PLUGIN, GamePlugin)

    ctx = make_ctx(seed=77)
    res = TEMPLATE_PLUGIN.init_state(make_seats(3), {}, ctx)
    state = TEMPLATE_PLUGIN.advance_system_phase(res.state, ctx).state
    assert state["phase_id"] == "play_turn"

    # Run a few turns until game_over
    outcome = None
    for _ in range(100):
        pol = TEMPLATE_PLUGIN.get_turn_policy(state)
        if pol.mode == TurnMode.SYSTEM_AUTO:
            r = TEMPLATE_PLUGIN.advance_system_phase(state, ctx)
        else:
            sid = pol.expected_seats[0]
            legal = TEMPLATE_PLUGIN.get_legal_actions(state, sid)
            # Call liar if available to progress revolver quickly
            call_spec = [a for a in legal if a.action_type == "call_liar"]
            spec = call_spec[0] if call_spec else legal[0]
            act = ActionInput(action_type=spec.action_type, payload=spec.examples[0])
            assert TEMPLATE_PLUGIN.validate_action(state, sid, act).ok
            r = TEMPLATE_PLUGIN.apply_action(state, sid, act, ctx)
        state = r.state
        outcome = r.outcome or TEMPLATE_PLUGIN.check_outcome(state)
        if outcome is not None:
            break
    assert outcome is not None
    assert len(outcome.winner_seats) == 1


def test_blackout_blocks_personal_tasks_until_fixed() -> None:
    cfg = {
        "preset": "compact_4p",
        "blackout_blocks_tasks": True,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "crewmate",
            "seat_3": "crewmate",
            "seat_4": "crewmate",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 4, cfg)
    # Give seat_2 an unfinished personal task in cafeteria
    state["seats"]["seat_2"]["room"] = "cafeteria"
    state["seats"]["seat_2"]["personal_tasks"][0] = {
        "task_id": "t_cafe_1",
        "task_key": "cafe_dispense",
        "room": "cafeteria",
        "name": "校准饮食分发器",
        "completed": False,
        "is_visual_scan": False,
        "is_shared": False,
        "is_fake": False,
    }
    state["active_sabotage"] = {"type": "lights_out", "god_surge": False}

    # Personal task must be rejected during lights_out with clear electrical fix hint
    bad_task = ActionInput(
        action_type="action_turn",
        payload={"move_mode": "stay", "move_to": "cafeteria", "room_action": "do_task"},
    )
    vr = PLUGIN.validate_action(state, "seat_2", bad_task)
    assert not vr.ok
    assert "断电" in (vr.reason or "")
    assert "electrical" in (vr.hint or "")

    # Shared emergency overflow tasks remain doable even during lights_out
    state["shared_overflow_tasks"]["cafeteria"].append(
        {
            "task_id": "t_shared_1",
            "task_key": "shared_emg",
            "room": "cafeteria",
            "name": "应急共享任务",
            "completed": False,
            "is_visual_scan": False,
            "is_shared": True,
            "is_fake": False,
        }
    )
    assert PLUGIN.validate_action(state, "seat_2", bad_task).ok

    # Once lights_out is cleared, personal task is doable again
    state["shared_overflow_tasks"]["cafeteria"].clear()
    state["active_sabotage"] = None
    assert PLUGIN.validate_action(state, "seat_2", bad_task).ok


def test_post_game_chat_after_party_includes_dead_and_ejected_players() -> None:
    cfg = {
        "preset": "compact_4p",
        "kill_cooldown_initial": 0,
        "enable_post_game_chat": True,
        "role_assignments": {
            "seat_1": "impostor",
            "seat_2": "crewmate",
            "seat_3": "crewmate",
            "seat_4": "crewmate",
        },
    }
    state, ctx = start_action_phase(PLUGIN, 4, cfg)

    # Round 1: seat_1 kills seat_2 in cafeteria; seat_2 stays un-exited for After-Party!
    r1 = {sid: stay_idle(state, sid) for sid in state["seat_order"]}
    r1["seat_1"] = ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "stay",
            "move_to": "cafeteria",
            "room_action": "kill",
            "target_seat_id": "seat_2",
        },
    )
    res1 = PLUGIN.resolve_batch(state, r1, ctx)
    state = res1.state
    assert not state["seats"]["seat_2"]["alive"]
    assert PLUGIN.get_exited_seats(state) == []

    # Round 2: seat_1 kills seat_3 -> 1 impostor vs 1 crewmate triggers IMPOSTOR_WIN_PARITY,
    # which must enter post_game_chat BEFORE finalizing outcome!
    state["seats"]["seat_1"]["kill_cd"] = 0
    r2 = {sid: stay_idle(state, sid) for sid in PLUGIN._alive_seat_ids(state)}
    r2["seat_1"] = ActionInput(
        action_type="action_turn",
        payload={
            "move_mode": "stay",
            "move_to": "cafeteria",
            "room_action": "kill",
            "target_seat_id": "seat_3",
        },
    )
    res2 = PLUGIN.resolve_batch(state, r2, ctx)
    assert res2.outcome is None
    state = res2.state
    assert state["phase_id"] == "post_game_chat"
    assert PLUGIN.check_outcome(state) is None
    assert any(e.event_type == "game.after_party_started" for e in res2.events)

    # All 4 seats (including assassinated seat_2 & seat_3) see final_roles and submit post-game comments
    pol = PLUGIN.get_turn_policy(state)
    assert pol.expected_seats == ["seat_1", "seat_2", "seat_3", "seat_4"]
    dead_view = PLUGIN.render_view(state, "seat_2")
    assert dead_view.public_board["final_roles"]["seat_1"]["role"] == "impostor"
    assert dead_view.public_board["outcome"]["winner_factions"] == ["impostor"]

    chat_actions = {
        "seat_1": ActionInput(action_type="post_game_chat", payload={"comment": "不装了，两刀收工！"}),
        "seat_2": ActionInput(action_type="post_game_chat", payload={"comment": "第一刀就砍我，太狠了！"}),
        "seat_3": ActionInput(action_type="post_game_chat", payload={"comment": "大意了没闪！"}),
        "seat_4": ActionInput(action_type="post_game_chat", payload={"comment": "还没反应过来队友就没了。"}),
    }
    res_final = PLUGIN.resolve_batch(state, chat_actions, ctx)
    assert res_final.outcome is not None
    assert res_final.outcome.winner_factions == ["impostor"]
    assert res_final.state["phase_id"] == "game_over"
    comments = res_final.state["post_game_comments"]
    assert len(comments) == 4
    assert comments[1]["seat_id"] == "seat_2" and comments[1]["alive_at_end"] is False
    assert any(e.event_type == "game.post_game_comment" for e in res_final.events)
