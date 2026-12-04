"""Presets, config normalization, action payload schemas, and typed view models for space_impostor."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from server.games.space_impostor.map_graph import ROOM_IDS, RoomId
from server.games.space_impostor.roles import FactionId, ROLE_REGISTRY, RoomActionType

ImpostorActionType = Literal[
    "action_turn",
    "meeting_speech",
    "meeting_vote",
    "last_words",
    "post_game_chat",
]

SabotageType = Literal["lights_out", "reactor_meltdown"]

MAX_WHISPER_CHARS = 80
MAX_IMPOSTOR_CHAT_CHARS = 80
MAX_PUBLIC_SPEECH_CHARS = 350
MAX_LAST_WORDS_CHARS = 150
MAX_POST_GAME_COMMENT_CHARS = 280


# ============================================================================
# 6 Balanced Presets for 4 to 8 Players (aligned with 03 §1.2 & 04 P0-6)
# ============================================================================

PRESET_DEFINITIONS: dict[str, dict[str, Any]] = {
    "compact_4p": {
        "preset_id": "compact_4p",
        "name": "4人紧凑平衡局",
        "description": "3好人 vs 1内鬼，9步任务(3×3) + 刀CD 2 / 会后刀CD 2 + 阵亡任务转应急共享池，杜绝首轮秒崩。",
        "recommended_players": 4,
        "impostor_count": 1,
        "enable_engineer": False,
        "enable_sheriff": False,
        "enable_jester": False,
        "tasks_per_crew": 3,
        "kill_cooldown_initial": 1,
        "kill_cooldown": 2,
        "post_meeting_kill_cd": 2,
        "team_kills_per_round_cap": 1,
        "sabotage_cooldown": 3,
        "sabotage_cooldown_initial": 0,
        "emergency_meetings_per_seat": 1,
        "emergency_meeting_cooldown": 1,
        "confirm_ejects": True,
        "speak_rounds": 2,
        "enable_cross_exam": True,
        "enable_last_words": True,
        "sheriff_bullets": 1,
        "engineer_vent_cd": 2,
        "engineer_vent_max_uses": 3,
        "reactor_countdown_rounds": 3,
        "max_action_rounds": 18,
        "max_round_crew_win_ratio": 0.75,
    },
    "standard_5p": {
        "preset_id": "standard_5p",
        "name": "5人标准职业局",
        "description": "4好人(船员×2+工程师+警长) vs 1内鬼，16步任务，推理与武装博弈兼备。",
        "recommended_players": 5,
        "impostor_count": 1,
        "enable_engineer": True,
        "enable_sheriff": True,
        "enable_jester": False,
        "tasks_per_crew": 4,
        "kill_cooldown_initial": 1,
        "kill_cooldown": 2,
        "post_meeting_kill_cd": 1,
        "team_kills_per_round_cap": 1,
        "sabotage_cooldown": 3,
        "sabotage_cooldown_initial": 0,
        "emergency_meetings_per_seat": 1,
        "emergency_meeting_cooldown": 1,
        "confirm_ejects": True,
        "speak_rounds": 2,
        "enable_cross_exam": True,
        "enable_last_words": True,
        "sheriff_bullets": 1,
        "engineer_vent_cd": 2,
        "engineer_vent_max_uses": 3,
        "reactor_countdown_rounds": 3,
        "max_action_rounds": 18,
        "max_round_crew_win_ratio": 0.75,
    },
    "tactical_6p_1imp": {
        "preset_id": "tactical_6p_1imp",
        "name": "6人单鬼全职业局",
        "description": "4好人(含工程师+警长) + 1呆呆鸟 + 1内鬼，快节奏短刀CD与呆呆鸟心理博弈。",
        "recommended_players": 6,
        "impostor_count": 1,
        "enable_engineer": True,
        "enable_sheriff": True,
        "enable_jester": True,
        "tasks_per_crew": 4,
        "kill_cooldown_initial": 1,
        "kill_cooldown": 1,
        "post_meeting_kill_cd": 1,
        "team_kills_per_round_cap": 1,
        "sabotage_cooldown": 2,
        "sabotage_cooldown_initial": 0,
        "emergency_meetings_per_seat": 1,
        "emergency_meeting_cooldown": 1,
        "confirm_ejects": True,
        "speak_rounds": 2,
        "enable_cross_exam": True,
        "enable_last_words": True,
        "sheriff_bullets": 1,
        "engineer_vent_cd": 2,
        "engineer_vent_max_uses": 3,
        "reactor_countdown_rounds": 3,
        "max_action_rounds": 18,
        "max_round_crew_win_ratio": 0.75,
    },
    "tactical_6p_2imp": {
        "preset_id": "tactical_6p_2imp",
        "name": "6人双鬼潜伏局",
        "description": "4好人(船员×3+工程师) vs 2内鬼，启用单回合1刀上限防双刀秒崩，双鬼私聊演双簧。",
        "recommended_players": 6,
        "impostor_count": 2,
        "enable_engineer": True,
        "enable_sheriff": False,
        "enable_jester": False,
        "tasks_per_crew": 4,
        "kill_cooldown_initial": 1,
        "kill_cooldown": 3,
        "post_meeting_kill_cd": 2,
        "team_kills_per_round_cap": 1,
        "sabotage_cooldown": 3,
        "sabotage_cooldown_initial": 0,
        "emergency_meetings_per_seat": 1,
        "emergency_meeting_cooldown": 1,
        "confirm_ejects": False,
        "speak_rounds": 2,
        "enable_cross_exam": True,
        "enable_last_words": True,
        "sheriff_bullets": 1,
        "engineer_vent_cd": 2,
        "engineer_vent_max_uses": 3,
        "reactor_countdown_rounds": 3,
        "max_action_rounds": 18,
        "max_round_crew_win_ratio": 0.75,
    },
    "classic_7p": {
        "preset_id": "classic_7p",
        "name": "7人经典全职局",
        "description": "4好人(船员×2+工程师+警长) + 1呆呆鸟 + 2内鬼，单回合1刀上限，高强度三方混战。",
        "recommended_players": 7,
        "impostor_count": 2,
        "enable_engineer": True,
        "enable_sheriff": True,
        "enable_jester": True,
        "tasks_per_crew": 4,
        "kill_cooldown_initial": 1,
        "kill_cooldown": 2,
        "post_meeting_kill_cd": 1,
        "team_kills_per_round_cap": 1,
        "sabotage_cooldown": 3,
        "sabotage_cooldown_initial": 0,
        "emergency_meetings_per_seat": 1,
        "emergency_meeting_cooldown": 1,
        "confirm_ejects": False,
        "speak_rounds": 2,
        "enable_cross_exam": True,
        "enable_last_words": True,
        "sheriff_bullets": 1,
        "engineer_vent_cd": 2,
        "engineer_vent_max_uses": 3,
        "reactor_countdown_rounds": 3,
        "max_action_rounds": 18,
        "max_round_crew_win_ratio": 0.75,
    },
    "party_8p": {
        "preset_id": "party_8p",
        "name": "8人欢乐大乱斗",
        "description": "5好人(船员×3+工程师+警长) + 1呆呆鸟 + 2内鬼，20步任务，放开双刀上限。",
        "recommended_players": 8,
        "impostor_count": 2,
        "enable_engineer": True,
        "enable_sheriff": True,
        "enable_jester": True,
        "tasks_per_crew": 4,
        "kill_cooldown_initial": 1,
        "kill_cooldown": 2,
        "post_meeting_kill_cd": 1,
        "team_kills_per_round_cap": 2,
        "sabotage_cooldown": 3,
        "sabotage_cooldown_initial": 0,
        "emergency_meetings_per_seat": 1,
        "emergency_meeting_cooldown": 1,
        "confirm_ejects": False,
        "speak_rounds": 2,
        "enable_cross_exam": True,
        "enable_last_words": True,
        "sheriff_bullets": 2,
        "engineer_vent_cd": 2,
        "engineer_vent_max_uses": 3,
        "reactor_countdown_rounds": 3,
        "max_action_rounds": 18,
        "max_round_crew_win_ratio": 0.75,
    },
}

DEFAULT_PRESET_BY_COUNT: dict[int, str] = {
    4: "compact_4p",
    5: "standard_5p",
    6: "tactical_6p_1imp",
    7: "classic_7p",
    8: "party_8p",
}


class SpaceImpostorConfig(BaseModel):
    """Normalized configuration for a Space Impostor match."""

    model_config = ConfigDict(extra="ignore")

    preset: str = "compact_4p"
    impostor_count: int = Field(default=1, ge=1, le=2)
    enable_engineer: bool = False
    enable_sheriff: bool = False
    enable_jester: bool = False
    tasks_per_crew: int = Field(default=3, ge=1, le=8)
    kill_cooldown_initial: int = Field(default=1, ge=0, le=5)
    kill_cooldown: int = Field(default=2, ge=1, le=6)
    post_meeting_kill_cd: int = Field(default=2, ge=0, le=5)
    team_kills_per_round_cap: int = Field(default=1, ge=1, le=2)
    sabotage_cooldown: int = Field(default=3, ge=1, le=8)
    sabotage_cooldown_initial: int = Field(default=0, ge=0, le=5)
    emergency_meetings_per_seat: int = Field(default=1, ge=0, le=3)
    emergency_meeting_cooldown: int = Field(default=1, ge=0, le=4)
    confirm_ejects: bool = True
    speak_rounds: int = Field(default=2, ge=1, le=2)
    enable_cross_exam: bool = True
    enable_last_words: bool = True
    sheriff_bullets: int = Field(default=1, ge=1, le=3)
    engineer_vent_cd: int = Field(default=2, ge=0, le=5)
    engineer_vent_max_uses: int = Field(default=3, ge=1, le=8)
    reactor_countdown_rounds: int = Field(default=3, ge=2, le=6)
    max_action_rounds: int = Field(default=18, ge=4, le=40)
    max_round_crew_win_ratio: float = Field(default=0.75, ge=0.0, le=1.0)
    blackout_blocks_tasks: bool = False
    enable_post_game_chat: bool = False
    # Optional deterministic override (primarily for tests / custom scenarios)
    role_assignments: dict[str, str] | None = None


def normalize_config(raw_config: dict[str, Any], seat_count: int) -> dict[str, Any]:
    """Validate seat count and merge preset defaults with caller overrides."""
    if seat_count < 4 or seat_count > 8:
        raise ValueError(
            f"space_impostor supports 4 to 8 players, got seat_count={seat_count}."
        )

    cfg_in = dict(raw_config or {})
    requested_preset = cfg_in.get("preset")

    if requested_preset and requested_preset in PRESET_DEFINITIONS:
        preset_id = str(requested_preset)
    elif requested_preset and requested_preset != "auto":
        raise ValueError(
            f"Unknown preset '{requested_preset}'. Valid presets: {sorted(PRESET_DEFINITIONS)}"
        )
    else:
        if seat_count == 6 and cfg_in.get("impostor_count") == 2:
            preset_id = "tactical_6p_2imp"
        else:
            preset_id = DEFAULT_PRESET_BY_COUNT[seat_count]

    base = {
        k: v
        for k, v in PRESET_DEFINITIONS[preset_id].items()
        if k not in {"preset_id", "name", "description", "recommended_players"}
    }
    base["preset"] = preset_id
    for key, val in cfg_in.items():
        if key == "preset":
            continue
        if val is not None:
            base[key] = val

    # Clamp impostor_count safely if preset was picked for a larger table than seat_count.
    max_impostors = 1 if seat_count <= 5 else 2
    if "impostor_count" not in cfg_in and base["impostor_count"] > max_impostors:
        base["impostor_count"] = max_impostors

    model = SpaceImpostorConfig.model_validate(base)

    # Validate faction & role counts against seat_count.
    if model.impostor_count >= (seat_count + 1) // 2:
        raise ValueError(
            f"impostor_count={model.impostor_count} is too high for {seat_count} players "
            "(impostors must be strictly fewer than non-impostors at start)."
        )

    jester_count = 1 if model.enable_jester else 0
    crew_count = seat_count - model.impostor_count - jester_count
    if crew_count < 2:
        raise ValueError(
            f"Invalid role split for {seat_count} players: at least 2 crew seats are required "
            f"(impostors={model.impostor_count}, jester={jester_count})."
        )

    special_crew = int(model.enable_engineer) + int(model.enable_sheriff)
    if special_crew > crew_count:
        raise ValueError(
            f"Too many special crew roles ({special_crew}) for available crew seats ({crew_count})."
        )

    if model.role_assignments is not None:
        for sid, rid in model.role_assignments.items():
            if rid not in ROLE_REGISTRY:
                raise ValueError(f"Unknown role '{rid}' in role_assignments for seat '{sid}'.")

    return model.model_dump(mode="json")


def build_config_json_schema() -> dict[str, Any]:
    """UI-friendly JSON schema for Lobby setup form."""
    schema = SpaceImpostorConfig.model_json_schema()
    props = schema.get("properties", {})
    props.pop("role_assignments", None)
    if "preset" in props:
        props["preset"]["enum"] = list(PRESET_DEFINITIONS.keys())
        props["preset"]["title"] = "平衡预设模板"
    if "blackout_blocks_tasks" in props:
        props["blackout_blocks_tasks"]["title"] = "关灯期间冻结普通任务（需先去电力室修灯）"
    if "enable_post_game_chat" in props:
        props["enable_post_game_chat"]["title"] = "赛后全员亮底牌茶话会（含阵亡者复盘吐槽）"
    return schema


def build_manifest_presets() -> list[dict[str, Any]]:
    """Preset list exposed in GameManifest.presets."""
    result: list[dict[str, Any]] = []
    for preset_id, spec in PRESET_DEFINITIONS.items():
        config_body = {
            k: v
            for k, v in spec.items()
            if k not in {"preset_id", "name", "description", "recommended_players"}
        }
        config_body["preset"] = preset_id
        result.append(
            {
                "id": preset_id,
                "name": spec["name"],
                "description": spec["description"],
                "recommended_players": spec["recommended_players"],
                "config": config_body,
            }
        )
    return result


# ============================================================================
# Strongly-typed Action Payloads (03 §2.3 & 04 §4 #4 `move_to`)
# ============================================================================


class ActionTurnPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    whisper: str | None = None
    impostor_chat: str | None = None
    move_mode: Literal["stay", "walk", "vent"]
    move_to: RoomId
    room_action: RoomActionType
    target_seat_id: str | None = None
    sabotage_type: SabotageType | None = None


class MeetingSpeechPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public_speech: str
    challenge_target: str | None = None


class MeetingVotePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vote_target: str


class LastWordsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public_speech: str


class PostGameChatPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str


# ============================================================================
# Typed View Projection Models (03 §2.2 — Strictly Pure, No mental_model/pending_actions)
# ============================================================================


class TaskItem(BaseModel):
    task_id: str
    task_key: str
    room: RoomId
    name: str
    completed: bool = False
    is_visual_scan: bool = False
    is_shared: bool = False
    is_fake: bool = False


class ClueItem(BaseModel):
    type: str
    room: RoomId | None = None
    actor_seat_id: str | None = None
    target_seat_id: str | None = None
    from_room: RoomId | None = None
    to_room: RoomId | None = None
    blinded: bool = False
    text: str


class CamRoomSnapshot(BaseModel):
    room: RoomId
    occupants_end: list[str] = Field(default_factory=list)
    bodies: list[dict[str, Any]] = Field(default_factory=list)
    movements: list[dict[str, Any]] = Field(default_factory=list)


class CamSnapshot(BaseModel):
    signal_lost: bool = False
    reason: str = ""
    rooms: dict[str, CamRoomSnapshot] = Field(default_factory=dict)


class ImpostorPublicBoard(BaseModel):
    action_round: int
    meeting_number: int
    alive_seats: list[dict[str, Any]]
    dead_seats: list[dict[str, Any]]
    task_progress: dict[str, int]
    active_sabotage: dict[str, Any] | None = None
    god_active_effects: list[str] = Field(default_factory=list)
    shared_overflow_tasks_by_room: dict[str, int] = Field(default_factory=dict)
    meeting_public: dict[str, Any] | None = None
    final_roles: dict[str, dict[str, str]] | None = None
    outcome: dict[str, Any] | None = None
    post_game_comments: list[dict[str, Any]] | None = None


class ImpostorPlayerPrivateState(BaseModel):
    self: dict[str, Any]
    local_perception: dict[str, Any]
    meeting_private: dict[str, Any] | None = None


class ImpostorGodPrivateState(BaseModel):
    """Strictly plugin-owned omniscient state.

    NEVER includes platform-owned `mental_model`, `mental_models`, `inner_thought`,
    or `pending_actions` (those flow through core god_only channels).
    """

    all_seats: dict[str, dict[str, Any]]
    all_bodies: list[dict[str, Any]]
    active_cam_watchers: list[str] = Field(default_factory=list)
    all_whispers_last_round: list[dict[str, Any]] = Field(default_factory=list)
    all_impostor_chats_last_round: list[dict[str, Any]] = Field(default_factory=list)
    shared_overflow_tasks: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    move_trails_last_round: list[dict[str, Any]] = Field(default_factory=list)
    vent_events_last_round: list[dict[str, Any]] = Field(default_factory=list)


def truncate_text(text: str | None, limit: int) -> str | None:
    if text is None:
        return None
    cleaned = text.strip()
    if not cleaned:
        return None
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)] + "…"


MENTAL_MODEL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": "可选心智状态：对各座位的怀疑度评分(0=绝对信任, 100=笃定内鬼)及推理置信度。",
    "properties": {
        "suspicion_map": {
            "type": "object",
            "additionalProperties": {"type": "number", "minimum": 0, "maximum": 100},
            "description": "键为 seat_id（如 seat_2），值为 0~100 整数。",
        },
        "confidence": {
            "type": "number",
            "minimum": 0,
            "maximum": 100,
        },
    },
}

__all__ = [
    "ActionTurnPayload",
    "CamRoomSnapshot",
    "CamSnapshot",
    "ClueItem",
    "DEFAULT_PRESET_BY_COUNT",
    "ImpostorActionType",
    "ImpostorGodPrivateState",
    "ImpostorPlayerPrivateState",
    "ImpostorPublicBoard",
    "LastWordsPayload",
    "MAX_IMPOSTOR_CHAT_CHARS",
    "MAX_LAST_WORDS_CHARS",
    "MAX_POST_GAME_COMMENT_CHARS",
    "MAX_PUBLIC_SPEECH_CHARS",
    "MAX_WHISPER_CHARS",
    "MENTAL_MODEL_SCHEMA",
    "MeetingSpeechPayload",
    "MeetingVotePayload",
    "PRESET_DEFINITIONS",
    "PostGameChatPayload",
    "ROOM_IDS",
    "SabotageType",
    "SpaceImpostorConfig",
    "TaskItem",
    "build_config_json_schema",
    "build_manifest_presets",
    "normalize_config",
    "truncate_text",
]
