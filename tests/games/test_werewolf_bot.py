"""Unit & full-match simulation tests for `server/adapters/werewolf_bot.py` and `RuleBotSeatAdapter`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from server.adapters.werewolf_bot import WerewolfBotBrain, decide_werewolf_action
from server.core.models import (
    ActionSpec as _RawActionSpec,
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
from server.games.werewolf.schema import (
    DaySpeakPayload,
    DayVotePayload,
    GuardProtectPayload,
    HunterShootPayload,
    LeaveLastWordsPayload,
    PostGameCommentPayload,
    SeerCheckPayload,
    SheriffEnrollPayload,
    SheriffSpeechPayload,
    SheriffTransferPayload,
    SheriffVotePayload,
    WitchActPayload,
    WolfDiscussPayload,
    WolfExplodePayload,
    WolfKillPayload,
)


def _make_packet(
    *,
    seat_id: str,
    phase_id: str,
    round_no: int = 1,
    public_board: dict[str, Any] | None = None,
    private_state: dict[str, Any] | None = None,
    legal_actions: list[ActionSpec],
    match_id: str = "m_ww_bot_test_02",
) -> TurnPacket:
    base_pub: dict[str, Any] = {
        "round": round_no,
        "time_of_day": "night" if phase_id.startswith("night_") else "day",
        "phase_id": phase_id,
        "phase_label": phase_id,
        "preset_id": "9p_standard",
        "win_condition": "slaughter_side",
        "role_counts": {"werewolf": 3, "villager": 3, "seer": 1, "witch": 1, "hunter": 1},
        "seat_order": [f"seat_{i}" for i in range(1, 10)],
        "alive_seats": [f"seat_{i}" for i in range(1, 10)],
        "dead_seats": [],
        "deaths_log": [],
        "sheriff_seat": None,
        "sheriff_candidates": [],
        "quit_candidates": [],
        "revealed_idiots": [],
        "speaking_order": [],
        "current_speaker": seat_id,
        "pk_candidates": [],
        "day_speeches": [],
        "vote_history": [],
        "last_words_log": [],
        "post_game_comments": [],
        "active_effects": [],
        "final_roles": None,
    }
    if public_board:
        base_pub.update(public_board)

    base_priv: dict[str, Any] = {
        "role": "villager",
        "role_name": "平民",
        "faction": "villager",
        "alive": True,
        "can_vote": True,
        "teammates": [],
        "wolf_chat": [],
        "wolf_votes_tonight": {},
        "seer_checks": [],
        "witch_state": None,
        "guard_state": None,
        "hunter_state": None,
    }
    if private_state:
        base_priv.update(private_state)

    return TurnPacket(
        match_id=match_id,
        seat_id=seat_id,
        match_status=MatchStatus.RUNNING,
        round_no=round_no,
        phase_id=phase_id,
        phase_label=phase_id,
        turn_seq=1,
        window_id="w_0001",
        turn_token=f"tt_{phase_id}_{seat_id}",
        turn_policy_mode=TurnMode.SEQUENTIAL,
        is_your_turn=True,
        cursor_seq=1,
        view=ViewProjection(
            viewer=seat_id,
            game_id="werewolf",
            round_no=round_no,
            phase_id=phase_id,
            phase_label=phase_id,
            public_board=base_pub,
            private_state=base_priv,
        ),
        legal_actions=legal_actions,
    )


# ============================================================================
# Role Strategy Unit Tests Against Constructed TurnPackets
# ============================================================================


def test_wolves_coordinate_knife_never_stab_teammates_and_avoid_double_seer_jump() -> None:
    wolves = ["seat_1", "seat_4", "seat_7"]
    non_wolves = ["seat_2", "seat_3", "seat_5", "seat_6", "seat_8", "seat_9"]
    brain1 = WerewolfBotBrain(seat_id="seat_1", match_id="m_jump_1")

    # 1. Wolf discuss proposes a non-wolf target
    pkt_discuss = _make_packet(
        match_id="m_jump_1",
        seat_id="seat_1",
        phase_id="night_wolf_discuss",
        private_state={
            "role": "werewolf",
            "role_name": "狼人",
            "faction": "werewolf",
            "teammates": wolves,
        },
        legal_actions=[
            ActionSpec(
                action_type="wolf_discuss",
                label="狼队密谋",
                params_schema=WolfDiscussPayload.model_json_schema(),
            )
        ],
    )
    sub_disc = brain1.decide(pkt_discuss)
    assert sub_disc is not None
    parsed_disc = WolfDiscussPayload.model_validate(sub_disc.payload)
    assert parsed_disc.suggest_target in non_wolves
    assert parsed_disc.suggest_target not in wolves
    assert sub_disc.inner_thought

    # 2. Second wolf follows teammate's `wolf_chat` target in `wolf_kill`
    pkt_kill = _make_packet(
        match_id="m_jump_1",
        seat_id="seat_4",
        phase_id="night_wolf_kill",
        private_state={
            "role": "werewolf",
            "role_name": "狼人",
            "faction": "werewolf",
            "teammates": wolves,
            "wolf_chat": [
                {"round": 1, "seat_id": "seat_1", "message": "集火刀 seat_5！", "suggest_target": "seat_5"}
            ],
        },
        legal_actions=[
            ActionSpec(
                action_type="wolf_kill",
                label="落刀",
                params_schema={
                    "type": "object",
                    "properties": {"target": {"enum": non_wolves + [None]}},
                },
            )
        ],
    )
    sub_kill = decide_werewolf_action(pkt_kill, seat_id="seat_4")
    assert sub_kill is not None
    parsed_kill = WolfKillPayload.model_validate(sub_kill.payload)
    assert parsed_kill.target == "seat_5"
    assert parsed_kill.target not in wolves

    # 3. If a fellow wolf (`seat_1`) already claimed Seer in sheriff_speech, `seat_4` quits (`退水`)!
    pkt_sh_speech = _make_packet(
        match_id="m_jump_1",
        seat_id="seat_4",
        phase_id="sheriff_speech",
        public_board={
            "sheriff_candidates": ["seat_1", "seat_3", "seat_4"],
            "day_speeches": [
                {
                    "round": 1,
                    "phase_id": "sheriff_speech",
                    "seat_id": "seat_1",
                    "speech": "我是真预言家！昨晚查验 seat_2 是【金水】！",
                    "call_vote_target": None,
                }
            ],
        },
        private_state={
            "role": "werewolf",
            "role_name": "狼人",
            "faction": "werewolf",
            "teammates": wolves,
        },
        legal_actions=[
            ActionSpec(
                action_type="sheriff_speech",
                label="竞选发言",
                params_schema=SheriffSpeechPayload.model_json_schema(),
            )
        ],
    )
    sub_sh = decide_werewolf_action(pkt_sh_speech, seat_id="seat_4")
    assert sub_sh is not None
    parsed_sh = SheriffSpeechPayload.model_validate(sub_sh.payload)
    assert parsed_sh.quit_campaign is True


def test_seer_runs_for_sheriff_announces_checks_and_transfers_or_tears_badge() -> None:
    brain = WerewolfBotBrain(seat_id="seat_3", match_id="m_seer_test")

    # 1. Seer always runs for Sheriff
    pkt_enroll = _make_packet(
        seat_id="seat_3",
        phase_id="sheriff_enroll",
        private_state={"role": "seer", "role_name": "预言家", "faction": "villager"},
        legal_actions=[
            ActionSpec(action_type="sheriff_enroll", label="竞选", params_schema=SheriffEnrollPayload.model_json_schema())
        ],
    )
    sub_enroll = brain.decide(pkt_enroll)
    assert sub_enroll is not None
    assert SheriffEnrollPayload.model_validate(sub_enroll.payload).run is True

    # 2. Seer announces real `查杀` in `sheriff_speech` and `day_speak`
    checks = [{"round": 1, "target": "seat_7", "result": "werewolf"}]
    pkt_speak = _make_packet(
        seat_id="seat_3",
        phase_id="day_speech",
        public_board={"sheriff_seat": "seat_3"},
        private_state={"role": "seer", "role_name": "预言家", "faction": "villager", "seer_checks": checks},
        legal_actions=[
            ActionSpec(action_type="day_speak", label="发言", params_schema=DaySpeakPayload.model_json_schema())
        ],
    )
    sub_speak = brain.decide(pkt_speak)
    assert sub_speak is not None
    parsed_speak = DaySpeakPayload.model_validate(sub_speak.payload)
    assert "预言家" in parsed_speak.speech
    assert "seat_7" in parsed_speak.speech
    assert "查杀" in parsed_speak.speech
    assert parsed_speak.call_vote_target == "seat_7"
    assert sub_speak.mental_model["suspicion_map"]["seat_7"] == 100
    assert sub_speak.mental_model["role_guesses"]["seat_7"] == "werewolf"

    # 3a. Badge transfer WITH alive 金水 -> hands badge to 金水 (`seat_2`)
    pkt_transfer_gold = _make_packet(
        seat_id="seat_3",
        phase_id="sheriff_handover",
        public_board={"alive_seats": ["seat_2", "seat_5", "seat_7"]},
        private_state={
            "role": "seer",
            "role_name": "预言家",
            "faction": "villager",
            "alive": False,
            "seer_checks": [
                {"round": 1, "target": "seat_7", "result": "werewolf"},
                {"round": 2, "target": "seat_2", "result": "good"},
            ],
        },
        legal_actions=[
            ActionSpec(action_type="sheriff_transfer", label="移交警徽", params_schema=SheriffTransferPayload.model_json_schema())
        ],
    )
    sub_gold = brain.decide(pkt_transfer_gold)
    assert sub_gold is not None
    assert SheriffTransferPayload.model_validate(sub_gold.payload).target == "seat_2"

    # 3b. Badge transfer WITHOUT any alive 金水 or trusted good -> TEARS badge (`target=None`)!
    brain_tear = WerewolfBotBrain(seat_id="seat_3", match_id="m_seer_tear")
    pkt_transfer_tear = _make_packet(
        seat_id="seat_3",
        phase_id="sheriff_handover",
        public_board={"alive_seats": ["seat_5", "seat_6", "seat_7"]},
        private_state={
            "role": "seer",
            "role_name": "预言家",
            "faction": "villager",
            "alive": False,
            "seer_checks": [{"round": 1, "target": "seat_7", "result": "werewolf"}],
        },
        legal_actions=[
            ActionSpec(action_type="sheriff_transfer", label="移交警徽", params_schema=SheriffTransferPayload.model_json_schema())
        ],
    )
    sub_tear = brain_tear.decide(pkt_transfer_tear)
    assert sub_tear is not None
    assert SheriffTransferPayload.model_validate(sub_tear.payload).target is None


def test_witch_respects_self_save_blood_moon_and_poisons_exposed_wolf() -> None:
    witch_spec = ActionSpec(
        action_type="witch_act",
        label="女巫用药",
        params_schema=WitchActPayload.model_json_schema(),
    )

    # 1. Round 1 victim is another player -> Witch saves!
    pkt_save = _make_packet(
        seat_id="seat_6",
        phase_id="night_witch",
        round_no=1,
        private_state={
            "role": "witch",
            "role_name": "女巫",
            "faction": "villager",
            "witch_state": {
                "has_antidote": True,
                "has_poison": True,
                "tonight_wolf_target": "seat_2",
                "can_self_save": True,
            },
        },
        legal_actions=[witch_spec],
    )
    sub_save = decide_werewolf_action(pkt_save)
    assert sub_save is not None
    parsed_save = WitchActPayload.model_validate(sub_save.payload)
    assert parsed_save.action == "save"

    # 2. Victim is Witch herself when `can_self_save == False` -> MUST NOT save!
    pkt_no_self = _make_packet(
        seat_id="seat_6",
        phase_id="night_witch",
        round_no=2,
        private_state={
            "role": "witch",
            "role_name": "女巫",
            "faction": "villager",
            "witch_state": {
                "has_antidote": True,
                "has_poison": False,
                "tonight_wolf_target": "seat_6",
                "can_self_save": False,
            },
        },
        legal_actions=[witch_spec],
    )
    sub_no_self = decide_werewolf_action(pkt_no_self)
    assert sub_no_self is not None
    assert WitchActPayload.model_validate(sub_no_self.payload).action == "pass"

    # 3. Round 2 with exposed wolf (`查杀` from sole Seer) -> Witch poisons exposed wolf!
    pkt_poison = _make_packet(
        seat_id="seat_6",
        phase_id="night_witch",
        round_no=2,
        public_board={
            "day_speeches": [
                {
                    "round": 1,
                    "phase_id": "day_speech",
                    "seat_id": "seat_3",
                    "speech": "我是真预言家！昨晚查验 seat_8 是【查杀】！",
                    "call_vote_target": "seat_8",
                }
            ]
        },
        private_state={
            "role": "witch",
            "role_name": "女巫",
            "faction": "villager",
            "witch_state": {
                "has_antidote": False,
                "has_poison": True,
                "tonight_wolf_target": None,
                "can_self_save": False,
            },
        },
        legal_actions=[witch_spec],
    )
    sub_poison = decide_werewolf_action(pkt_poison)
    assert sub_poison is not None
    parsed_poison = WitchActPayload.model_validate(sub_poison.payload)
    assert parsed_poison.action == "poison"
    assert parsed_poison.target == "seat_8"


def test_guard_avoids_round1_milk_pierce_and_never_repeats_last_guarded() -> None:
    guard_spec = ActionSpec(
        action_type="guard_protect",
        label="守卫守护",
        params_schema=GuardProtectPayload.model_json_schema(),
    )

    # 1. Round 1 when Witch is in `role_counts` -> empty guard (`target=None`) to prevent 奶穿!
    pkt_r1 = _make_packet(
        seat_id="seat_5",
        phase_id="night_guard",
        round_no=1,
        public_board={
            "role_counts": {"werewolf": 3, "villager": 3, "seer": 1, "witch": 1, "hunter": 1, "guard": 1},
        },
        private_state={
            "role": "guard",
            "role_name": "守卫",
            "faction": "villager",
            "guard_state": {"last_guarded": None},
        },
        legal_actions=[guard_spec],
    )
    sub_r1 = decide_werewolf_action(pkt_r1)
    assert sub_r1 is not None
    assert GuardProtectPayload.model_validate(sub_r1.payload).target is None

    # 2. Round 2 when `last_guarded == "seat_3"` (Seer) -> rotates to Sheriff / self, NEVER `seat_3`!
    pkt_r2 = _make_packet(
        seat_id="seat_5",
        phase_id="night_guard",
        round_no=2,
        public_board={
            "sheriff_seat": "seat_3",
            "day_speeches": [
                {
                    "round": 1,
                    "phase_id": "day_speech",
                    "seat_id": "seat_3",
                    "speech": "我是真预言家！昨晚查验 seat_2 是【金水】！",
                    "call_vote_target": None,
                }
            ],
        },
        private_state={
            "role": "guard",
            "role_name": "守卫",
            "faction": "villager",
            "guard_state": {"last_guarded": "seat_3"},
        },
        legal_actions=[guard_spec],
    )
    sub_r2 = decide_werewolf_action(pkt_r2)
    assert sub_r2 is not None
    parsed_r2 = GuardProtectPayload.model_validate(sub_r2.payload)
    assert parsed_r2.target is not None
    assert parsed_r2.target != "seat_3"


def test_hunter_shoots_highest_suspicion_and_villager_catches_false_seer_check() -> None:
    # Villager / Hunter receives a FALSE `查杀` against themselves from `seat_1` -> locks `seat_1` as 99 wolf!
    speeches = [
        {
            "round": 1,
            "phase_id": "sheriff_speech",
            "seat_id": "seat_1",
            "speech": "我是真预言家！昨晚查验 seat_8 是【查杀】（铁狼）！",
            "call_vote_target": "seat_8",
        },
        {
            "round": 1,
            "phase_id": "sheriff_speech",
            "seat_id": "seat_3",
            "speech": "我是真预言家！昨晚查验 seat_2 是【金水】！seat_1 是悍跳狼！",
            "call_vote_target": "seat_1",
        },
    ]

    pkt_hunter = _make_packet(
        seat_id="seat_8",
        phase_id="hunter_shoot",
        round_no=1,
        public_board={
            "alive_seats": ["seat_1", "seat_2", "seat_3", "seat_4"],
            "dead_seats": ["seat_8"],
            "day_speeches": speeches,
        },
        private_state={
            "role": "hunter",
            "role_name": "猎人",
            "faction": "villager",
            "alive": False,
            "hunter_state": {"can_shoot": True},
        },
        legal_actions=[
            ActionSpec(
                action_type="hunter_shoot",
                label="猎人开枪",
                params_schema=HunterShootPayload.model_json_schema(),
            )
        ],
    )
    sub_shot = decide_werewolf_action(pkt_hunter)
    assert sub_shot is not None
    parsed_shot = HunterShootPayload.model_validate(sub_shot.payload)
    assert parsed_shot.target == "seat_1"
    assert sub_shot.mental_model["suspicion_map"]["seat_1"] == 99
    assert sub_shot.mental_model["role_guesses"]["seat_1"] == "werewolf"
    assert sub_shot.mental_model["role_guesses"]["seat_3"] == "seer"

    # Also verify `leave_last_words`, `day_vote`, `sheriff_vote`, `wolf_explode`, and `post_game_comment` schemas
    pkt_vote = _make_packet(
        seat_id="seat_2",
        phase_id="day_vote",
        public_board={"day_speeches": speeches, "sheriff_seat": "seat_3"},
        private_state={"role": "villager", "role_name": "平民", "faction": "villager"},
        legal_actions=[ActionSpec(action_type="day_vote", label="投票", params_schema=DayVotePayload.model_json_schema())],
    )
    sub_vote = decide_werewolf_action(pkt_vote)
    assert sub_vote is not None
    assert DayVotePayload.model_validate(sub_vote.payload).target == "seat_1"

    pkt_sh_vote = _make_packet(
        seat_id="seat_8",
        phase_id="sheriff_vote",
        public_board={"sheriff_candidates": ["seat_1", "seat_3"], "day_speeches": speeches},
        private_state={"role": "villager", "role_name": "平民", "faction": "villager"},
        legal_actions=[
            ActionSpec(action_type="sheriff_vote", label="选警长", params_schema=SheriffVotePayload.model_json_schema())
        ],
    )
    sub_sh_vote = decide_werewolf_action(pkt_sh_vote)
    assert sub_sh_vote is not None
    assert SheriffVotePayload.model_validate(sub_sh_vote.payload).target == "seat_3"

    pkt_lw = _make_packet(
        seat_id="seat_2",
        phase_id="last_words",
        public_board={"day_speeches": speeches},
        private_state={"role": "idiot", "role_name": "白痴", "faction": "villager", "alive": False},
        legal_actions=[
            ActionSpec(action_type="leave_last_words", label="遗言", params_schema=LeaveLastWordsPayload.model_json_schema())
        ],
    )
    sub_lw = decide_werewolf_action(pkt_lw)
    assert sub_lw is not None
    assert LeaveLastWordsPayload.model_validate(sub_lw.payload).words

    pkt_pg = _make_packet(
        seat_id="seat_1",
        phase_id="post_game_chat",
        public_board={"final_roles": {"seat_1": {"role": "werewolf", "role_name": "狼人", "faction": "werewolf"}}},
        private_state={"role": "werewolf", "role_name": "狼人", "faction": "werewolf"},
        legal_actions=[
            ActionSpec(
                action_type="post_game_comment",
                label="赛后感言",
                params_schema=PostGameCommentPayload.model_json_schema(),
            )
        ],
    )
    sub_pg = decide_werewolf_action(pkt_pg)
    assert sub_pg is not None
    assert "狼人" in PostGameCommentPayload.model_validate(sub_pg.payload).comment

    pkt_exp = _make_packet(
        seat_id="seat_1",
        phase_id="day_speech",
        private_state={"role": "werewolf", "role_name": "狼人", "faction": "werewolf", "teammates": ["seat_1", "seat_4"]},
        legal_actions=[
            ActionSpec(action_type="wolf_explode", label="狼人自爆", params_schema=WolfExplodePayload.model_json_schema())
        ],
    )
    sub_exp = decide_werewolf_action(pkt_exp)
    assert sub_exp is not None
    assert WolfExplodePayload.model_validate(sub_exp.payload).words


async def test_wolf_fake_jump_consistency_smart_bus_and_rulebot_adapter_hook() -> None:
    import asyncio
    from server.adapters.rule_bot import RuleBotSeatAdapter
    from server.core.adapter_api import AdapterCallbacks
    from server.core.models import ActionInput, ActionSubmission

    # 1. Fake-jumping wolf keeps consistent fake check across sheriff_speech -> day_speak
    jumper_brain = WerewolfBotBrain(seat_id="seat_1", match_id="m_fake_jump_consistent")
    jumper_brain.fake_jumping_seer = True
    pkt_sh = _make_packet(
        match_id="m_fake_jump_consistent",
        seat_id="seat_1",
        phase_id="sheriff_speech",
        private_state={"role": "werewolf", "role_name": "狼人", "faction": "werewolf", "teammates": ["seat_1", "seat_4"]},
        legal_actions=[
            ActionSpec(action_type="sheriff_speech", label="竞选", params_schema=SheriffSpeechPayload.model_json_schema())
        ],
    )
    sub_sh = jumper_brain.decide(pkt_sh)
    assert sub_sh is not None
    sh_payload = SheriffSpeechPayload.model_validate(sub_sh.payload)
    assert sh_payload.quit_campaign is False
    assert "我是真预言家" in sh_payload.speech
    assert len(jumper_brain.fake_checks) == 1
    _, faked_tgt, _ = jumper_brain.fake_checks[0]
    assert faked_tgt not in ("seat_1", "seat_4")

    pkt_day = _make_packet(
        match_id="m_fake_jump_consistent",
        seat_id="seat_1",
        phase_id="day_speech",
        private_state={"role": "werewolf", "role_name": "狼人", "faction": "werewolf", "teammates": ["seat_1", "seat_4"]},
        legal_actions=[
            ActionSpec(action_type="day_speak", label="发言", params_schema=DaySpeakPayload.model_json_schema())
        ],
    )
    sub_day = jumper_brain.decide(pkt_day)
    assert sub_day is not None
    assert faked_tgt in DaySpeakPayload.model_validate(sub_day.payload).speech

    # 2. Non-jumper wolf smartly buses (`卖狼踩队友`) an exposed teammate in Round 2
    bus_brain = WerewolfBotBrain(seat_id="seat_7", match_id="m_smart_bus")
    pkt_bus = _make_packet(
        match_id="m_smart_bus",
        seat_id="seat_7",
        phase_id="day_speech",
        round_no=2,
        public_board={
            "day_speeches": [
                {"round": 2, "phase_id": "day_speech", "seat_id": "seat_3", "speech": "我是真预言家！seat_4 是【查杀】！", "call_vote_target": "seat_4"},
                {"round": 2, "phase_id": "day_speech", "seat_id": "seat_5", "speech": "跟预言家出 seat_4！", "call_vote_target": "seat_4"},
            ]
        },
        private_state={"role": "werewolf", "role_name": "狼人", "faction": "werewolf", "teammates": ["seat_4", "seat_7"]},
        legal_actions=[
            ActionSpec(action_type="day_speak", label="发言", params_schema=DaySpeakPayload.model_json_schema())
        ],
    )
    sub_bus = bus_brain.decide(pkt_bus)
    assert sub_bus is not None
    bus_payload = DaySpeakPayload.model_validate(sub_bus.payload)
    assert bus_payload.call_vote_target == "seat_4"
    assert "不保" in bus_payload.speech or "seat_4" in bus_payload.speech

    # 3. Witch holds antidote under `blood_moon` active effect
    pkt_blood = _make_packet(
        seat_id="seat_6",
        phase_id="night_witch",
        round_no=1,
        public_board={"active_effects": [{"effect_id": "blood_moon", "label": "血月降临", "description": "禁救"}]},
        private_state={
            "role": "witch",
            "role_name": "女巫",
            "faction": "villager",
            "witch_state": {"has_antidote": True, "has_poison": True, "tonight_wolf_target": "seat_2", "can_self_save": True},
        },
        legal_actions=[ActionSpec(action_type="witch_act", label="用药", params_schema=WitchActPayload.model_json_schema())],
    )
    sub_blood = decide_werewolf_action(pkt_blood)
    assert sub_blood is not None
    assert WitchActPayload.model_validate(sub_blood.payload).action == "pass"

    # 4. Verify `RuleBotSeatAdapter` delegates `game_id == "werewolf"` to `WerewolfBotBrain`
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
        get_default_action=lambda sid: ActionInput(action_type="seer_check", payload={"target": "seat_2"}),
    )
    bot = RuleBotSeatAdapter(callbacks=cbs)
    await bot.bind("m_adapter_hook", "seat_3", "st_tok", {"delay_ms": 0})
    pkt_seer = _make_packet(
        match_id="m_adapter_hook",
        seat_id="seat_3",
        phase_id="night_seer",
        private_state={"role": "seer", "role_name": "预言家", "faction": "villager", "seer_checks": [{"round": 1, "target": "seat_2", "result": "good"}]},
        legal_actions=[
            ActionSpec(
                action_type="seer_check",
                label="查验",
                params_schema={"type": "object", "properties": {"target": {"enum": ["seat_2", "seat_5"]}}},
            )
        ],
    )
    await bot.on_turn_open(pkt_seer)
    await asyncio.wait_for(done.wait(), timeout=3.0)
    await bot.unbind()
    assert len(submitted) == 1
    # Must pick unchecked `seat_5` (NOT `seat_2` which was already checked in round 1!)
    assert SeerCheckPayload.model_validate(submitted[0].payload).target == "seat_5"


# ============================================================================
# Full E2E RuleBot Match Simulations Against `WerewolfPlugin`
# ============================================================================


@pytest.mark.parametrize(
    ("preset_id", "seat_count"),
    [
        ("6p_classic", 6),
        ("9p_standard", 9),
        ("10p_guard", 10),
        ("12p_classic", 12),
    ],
)
async def test_rule_bot_full_werewolf_matches_zero_invalid_retries(
    tmp_path: Path,
    preset_id: str,
    seat_count: int,
) -> None:
    pytest.importorskip("server.games.werewolf.plugin")
    import asyncio
    from server.app import create_app
    from server.config import load_settings
    from server.core.registry import PluginRegistry

    settings = load_settings(data_dir=tmp_path / f"data_{preset_id}", god_token="gt_ww_bot_sim_0123456789abcdef")
    reg = PluginRegistry()
    reg.discover()
    assert "werewolf" in reg.list_game_ids()

    app = create_app(settings=settings, registry=reg)
    async with app.router.lifespan_context(app):
        ctx = app.state.ctx
        actor, _ = await ctx.match_manager.create_match(
            game_id="werewolf",
            title=f"Werewolf RuleBot {preset_id}",
            config={"preset_id": preset_id, "enable_post_game_chat": True},
            seats_spec=[
                {
                    "seat_id": f"seat_{i}",
                    "display_name": f"圆桌玩家{i}",
                    "adapter_type": "rule_bot",
                    "adapter_config": {"delay_ms": 0, "seed": 100 + i},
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

        assert actor.match.status == MatchStatus.FINISHED, f"{preset_id} match ended in {actor.match.status}"
        assert actor.match.outcome is not None
        assert actor.match.outcome.winner_factions in (["villager"], ["werewolf"])
        for seat in actor.match.seats:
            assert seat.stats.invalid_retries == 0, (
                f"{seat.seat_id} incurred {seat.stats.invalid_retries} invalid_retries in {preset_id}!"
            )
        assert len(actor.inner_thoughts) >= seat_count
