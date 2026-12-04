"""Presets, config validation, action payload models, and mental model schema for `werewolf`."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from server.games.werewolf.roles import ROLE_REGISTRY

PresetId = Literal[
    "auto",
    "6p_classic",
    "6p_guard",
    "7p_standard",
    "8p_hunter",
    "9p_standard",
    "10p_guard",
    "12p_classic",
    "12p_guard",
]

WinCondition = Literal["slaughter_side", "slaughter_all"]
SheriffMode = Literal["auto", "on", "off"]
WitchSelfSave = Literal["first_night_only", "always", "never"]
LastWordsMode = Literal["first_night_and_exile", "all_deaths", "exile_only"]

WerewolfActionType = Literal[
    "wolf_discuss",
    "wolf_kill",
    "guard_protect",
    "seer_check",
    "witch_act",
    "sheriff_enroll",
    "sheriff_speech",
    "sheriff_vote",
    "hunter_shoot",
    "sheriff_transfer",
    "leave_last_words",
    "day_speak",
    "wolf_explode",
    "day_vote",
    "post_game_comment",
]

MAX_WOLF_CHAT_CHARS = 180
MAX_SPEECH_CHARS = 450
MAX_LAST_WORDS_CHARS = 240
MAX_POST_GAME_CHARS = 280


PRESET_DEFINITIONS: dict[str, dict[str, Any]] = {
    "6p_classic": {
        "preset_id": "6p_classic",
        "name": "6人经典暗夜局（2狼2民·预女）",
        "description": "2狼人 + 2平民 + 预言家 + 女巫，节奏紧凑、双药与查验高频博弈。",
        "recommended_players": 6,
        "roles": {"werewolf": 2, "villager": 2, "seer": 1, "witch": 1},
        "default_sheriff": False,
    },
    "6p_guard": {
        "preset_id": "6p_guard",
        "name": "6人守卫博弈局（2狼2民·预守）",
        "description": "2狼人 + 2平民 + 预言家 + 守卫，纯刀法与空守/自守心理战。",
        "recommended_players": 6,
        "roles": {"werewolf": 2, "villager": 2, "seer": 1, "guard": 1},
        "default_sheriff": False,
    },
    "7p_standard": {
        "preset_id": "7p_standard",
        "name": "7人标准进阶局（2狼3民·预女）",
        "description": "2狼人 + 3平民 + 预言家 + 女巫，好人容错更稳、适合逻辑推演。",
        "recommended_players": 7,
        "roles": {"werewolf": 2, "villager": 3, "seer": 1, "witch": 1},
        "default_sheriff": False,
    },
    "8p_hunter": {
        "preset_id": "8p_hunter",
        "name": "8人预女猎快节奏局（3狼2民·预女猎）",
        "description": "3狼人 + 2平民 + 预言家 + 女巫 + 猎人，三狼冲锋与猎人枪口威慑并存。",
        "recommended_players": 8,
        "roles": {"werewolf": 3, "villager": 2, "seer": 1, "witch": 1, "hunter": 1},
        "default_sheriff": False,
    },
    "9p_standard": {
        "preset_id": "9p_standard",
        "name": "9人标准预女猎警徽局（3狼3民·预女猎）",
        "description": "3狼人 + 3平民 + 预言家 + 女巫 + 猎人，默认开启警长竞选与1.5票归票。",
        "recommended_players": 9,
        "roles": {"werewolf": 3, "villager": 3, "seer": 1, "witch": 1, "hunter": 1},
        "default_sheriff": True,
    },
    "10p_guard": {
        "preset_id": "10p_guard",
        "name": "10人预女猎守警徽局（3狼3民·预女猎守）",
        "description": "3狼人 + 3平民 + 预言家 + 女巫 + 猎人 + 守卫，含同守同救奶穿博弈。",
        "recommended_players": 10,
        "roles": {"werewolf": 3, "villager": 3, "seer": 1, "witch": 1, "hunter": 1, "guard": 1},
        "default_sheriff": True,
    },
    "12p_classic": {
        "preset_id": "12p_classic",
        "name": "12人预女猎白国标局（4狼4民·预女猎白）",
        "description": "4狼人 + 4平民 + 预言家 + 女巫 + 猎人 + 白痴，经典锦标赛满配圆桌。",
        "recommended_players": 12,
        "roles": {"werewolf": 4, "villager": 4, "seer": 1, "witch": 1, "hunter": 1, "idiot": 1},
        "default_sheriff": True,
    },
    "12p_guard": {
        "preset_id": "12p_guard",
        "name": "12人预女猎守巅峰局（4狼4民·预女猎守）",
        "description": "4狼人 + 4平民 + 预言家 + 女巫 + 猎人 + 守卫，盾药交错的高阶赛事板子。",
        "recommended_players": 12,
        "roles": {"werewolf": 4, "villager": 4, "seer": 1, "witch": 1, "hunter": 1, "guard": 1},
        "default_sheriff": True,
    },
}

DEFAULT_PRESET_BY_COUNT: dict[int, str] = {
    6: "6p_classic",
    7: "7p_standard",
    8: "8p_hunter",
    9: "9p_standard",
    10: "10p_guard",
    11: "10p_guard",  # 11p auto-scales cleanly to 3狼4民+预女猎守
    12: "12p_classic",
}


class WerewolfConfig(BaseModel):
    """Normalized configuration for a `werewolf` match."""

    model_config = ConfigDict(extra="ignore")

    preset_id: PresetId = "auto"
    win_condition: WinCondition = "slaughter_side"
    sheriff_mode: SheriffMode = "auto"
    witch_self_save: WitchSelfSave = "first_night_only"
    same_guard_save_dies: bool = True
    enable_self_explode: bool = True
    enable_pk_vote: bool = True
    last_words_mode: LastWordsMode = "first_night_and_exile"
    enable_post_game_chat: bool = True
    max_rounds: int = Field(default=20, ge=4, le=40)
    # Computed / optional deterministic fields
    role_counts: dict[str, int] = Field(default_factory=dict)
    role_assignments: dict[str, str] | None = None


def _adapt_role_counts_to_seat_count(base_roles: dict[str, int], seat_count: int) -> dict[str, int]:
    """Ensure role_counts sums to exact seat_count while keeping balanced wolves/gods/villagers."""
    counts = {r: int(c) for r, c in base_roles.items() if int(c) > 0}
    total = sum(counts.values())
    if total == seat_count:
        return counts

    # Target wolf count by table size
    if seat_count <= 7:
        target_wolves = 2
    elif seat_count <= 10:
        target_wolves = 3
    elif seat_count == 11:
        target_wolves = max(3, min(4, counts.get("werewolf", 3)))
    else:
        target_wolves = 4

    counts["werewolf"] = target_wolves
    god_order = ["seer", "witch", "hunter", "guard", "idiot"]
    present_gods = [g for g in god_order if counts.get(g, 0) > 0]
    max_gods = max(1, seat_count - target_wolves - 1)
    while len(present_gods) > max_gods:
        dropped = present_gods.pop()
        counts.pop(dropped, None)

    remaining_villagers = seat_count - target_wolves - len(present_gods)
    if remaining_villagers < 1:
        remaining_villagers = 1
    counts["villager"] = remaining_villagers
    # Final exact adjustment on villagers if needed
    diff = seat_count - sum(counts.values())
    if diff != 0:
        counts["villager"] = max(0, counts.get("villager", 0) + diff)
    return {r: c for r, c in counts.items() if c > 0}


def normalize_config(raw_config: dict[str, Any], seat_count: int) -> dict[str, Any]:
    """Validate seat_count (6..12), resolve preset recipe, and normalize options."""
    if seat_count < 6 or seat_count > 12:
        raise ValueError(f"werewolf requires 6 to 12 players (got seat_count={seat_count}).")

    cfg_in = dict(raw_config or {})
    raw_preset = cfg_in.get("preset_id") or cfg_in.get("preset") or "auto"
    if raw_preset != "auto" and raw_preset not in PRESET_DEFINITIONS:
        raise ValueError(
            f"Unknown preset_id '{raw_preset}'. Valid presets: ['auto', {', '.join(sorted(PRESET_DEFINITIONS))}]"
        )

    effective_preset_id = (
        DEFAULT_PRESET_BY_COUNT[seat_count] if raw_preset == "auto" else str(raw_preset)
    )
    preset_spec = PRESET_DEFINITIONS[effective_preset_id]

    merged: dict[str, Any] = {
        k: v for k, v in cfg_in.items() if v is not None and k not in {"preset", "role_counts"}
    }
    merged["preset_id"] = effective_preset_id

    model = WerewolfConfig.model_validate(merged)

    if model.role_assignments is not None:
        if len(model.role_assignments) != seat_count:
            raise ValueError(
                f"role_assignments length ({len(model.role_assignments)}) must equal seat_count ({seat_count})."
            )
        computed_counts: dict[str, int] = {}
        for sid, rid in model.role_assignments.items():
            if rid not in ROLE_REGISTRY:
                raise ValueError(f"Unknown role '{rid}' in role_assignments for '{sid}'.")
            computed_counts[rid] = computed_counts.get(rid, 0) + 1
        if computed_counts.get("werewolf", 0) < 1:
            raise ValueError("role_assignments must include at least 1 werewolf.")
        if computed_counts.get("werewolf", 0) >= seat_count:
            raise ValueError("role_assignments must include at least 1 good player.")
        role_counts = computed_counts
    elif isinstance(cfg_in.get("role_counts"), dict) and cfg_in["role_counts"]:
        custom_counts = {str(k): int(v) for k, v in cfg_in["role_counts"].items() if int(v) > 0}
        for rid in custom_counts:
            if rid not in ROLE_REGISTRY:
                raise ValueError(f"Unknown role '{rid}' in role_counts.")
        if sum(custom_counts.values()) != seat_count:
            raise ValueError(
                f"Custom role_counts sum ({sum(custom_counts.values())}) must equal seat_count ({seat_count})."
            )
        role_counts = custom_counts
    else:
        role_counts = _adapt_role_counts_to_seat_count(preset_spec["roles"], seat_count)

    # Contract rule: if a side starts with 0 roles (e.g. 0 gods or 0 villagers), fall back to slaughter_all!
    god_count = sum(
        c for r, c in role_counts.items() if ROLE_REGISTRY[r].category == "god"
    )
    villager_count = role_counts.get("villager", 0)
    win_cond = model.win_condition
    if win_cond == "slaughter_side" and (god_count == 0 or villager_count == 0):
        win_cond = "slaughter_all"

    out = model.model_dump(mode="json")
    out["preset_id"] = effective_preset_id
    out["win_condition"] = win_cond
    out["role_counts"] = role_counts
    return out


def is_sheriff_enabled(norm_cfg: dict[str, Any], seat_count: int) -> bool:
    mode = norm_cfg.get("sheriff_mode", "auto")
    if mode == "on":
        return True
    if mode == "off":
        return False
    return seat_count >= 9


def build_config_json_schema() -> dict[str, Any]:
    """UI-friendly JSON schema for GameSetup configuration panel."""
    return {
        "type": "object",
        "properties": {
            "preset_id": {
                "type": "string",
                "title": "板子预设",
                "default": "auto",
                "enum": ["auto", *PRESET_DEFINITIONS.keys()],
            },
            "win_condition": {
                "type": "string",
                "title": "狼人获胜条件（屠边 / 屠城）",
                "default": "slaughter_side",
                "enum": ["slaughter_side", "slaughter_all"],
            },
            "sheriff_mode": {
                "type": "string",
                "title": "警长竞选（自动≥9人开 / 开启 / 关闭）",
                "default": "auto",
                "enum": ["auto", "on", "off"],
            },
            "witch_self_save": {
                "type": "string",
                "title": "女巫解药自救规则",
                "default": "first_night_only",
                "enum": ["first_night_only", "always", "never"],
            },
            "same_guard_save_dies": {
                "type": "boolean",
                "title": "同守同救奶穿出局（守卫与女巫救同一人反致死）",
                "default": True,
            },
            "enable_self_explode": {
                "type": "boolean",
                "title": "允许狼人白天发言阶段自爆吞轮次入夜",
                "default": True,
            },
            "enable_pk_vote": {
                "type": "boolean",
                "title": "平票进入 PK 加赛发言与投票",
                "default": True,
            },
            "last_words_mode": {
                "type": "string",
                "title": "遗言规则",
                "default": "first_night_and_exile",
                "enum": ["first_night_and_exile", "all_deaths", "exile_only"],
            },
            "enable_post_game_chat": {
                "type": "boolean",
                "title": "终局全员亮底牌赛后复盘茶话会",
                "default": True,
            },
        },
    }


def build_manifest_presets() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for pid, spec in PRESET_DEFINITIONS.items():
        result.append(
            {
                "id": pid,
                "preset_id": pid,
                "name": spec["name"],
                "description": spec["description"],
                "recommended_players": spec["recommended_players"],
                "config": {
                    "preset_id": pid,
                    "win_condition": "slaughter_side",
                    "sheriff_mode": "on" if spec["default_sheriff"] else "off",
                    "witch_self_save": "first_night_only",
                    "same_guard_save_dies": True,
                    "enable_self_explode": True,
                    "enable_pk_vote": True,
                    "last_words_mode": "first_night_and_exile",
                    "enable_post_game_chat": True,
                },
            }
        )
    return result


# ============================================================================
# Action Payload Models
# ============================================================================


class WolfDiscussPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=MAX_WOLF_CHAT_CHARS)
    suggest_target: str | None = None


class WolfKillPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str | None = None


class GuardProtectPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str | None = None


class SeerCheckPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str = Field(min_length=1)


class WitchActPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["save", "poison", "pass"]
    target: str | None = None


class SheriffEnrollPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run: bool


class SheriffSpeechPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speech: str = Field(min_length=1, max_length=MAX_SPEECH_CHARS)
    quit_campaign: bool = False


class SheriffVotePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str | None = None


class HunterShootPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str | None = None
    words: str = Field(default="", max_length=MAX_LAST_WORDS_CHARS)


class SheriffTransferPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str | None = None


class LeaveLastWordsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    words: str = Field(min_length=1, max_length=MAX_LAST_WORDS_CHARS)


class DaySpeakPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speech: str = Field(min_length=1, max_length=MAX_SPEECH_CHARS)
    call_vote_target: str | None = None


class WolfExplodePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    words: str = Field(default="", max_length=MAX_LAST_WORDS_CHARS)


class DayVotePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str | None = None


class PostGameCommentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str = Field(min_length=1, max_length=MAX_POST_GAME_CHARS)


def truncate_text(text: str | None, limit: int) -> str:
    if not text:
        return ""
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)] + "…"


MENTAL_MODEL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": "可选心智模型：记录对各座位狼人嫌疑度(0=铁好人, 100=铁狼)与身份猜测。",
    "properties": {
        "suspicion_map": {
            "type": "object",
            "additionalProperties": {"type": "number", "minimum": 0, "maximum": 100},
            "description": "键为 seat_id，值为 0~100 的狼人嫌疑度评分。",
        },
        "role_guesses": {
            "type": "object",
            "additionalProperties": {
                "type": "string",
                "enum": [*ROLE_REGISTRY.keys(), "unknown", "good"],
            },
            "description": "键为 seat_id，值为推测身份（如 seer / witch / werewolf / villager）。",
        },
        "confidence": {
            "type": "number",
            "minimum": 0,
            "maximum": 100,
        },
    },
}


__all__ = [
    "DEFAULT_PRESET_BY_COUNT",
    "DaySpeakPayload",
    "DayVotePayload",
    "GuardProtectPayload",
    "HunterShootPayload",
    "LastWordsMode",
    "LeaveLastWordsPayload",
    "MAX_LAST_WORDS_CHARS",
    "MAX_POST_GAME_CHARS",
    "MAX_SPEECH_CHARS",
    "MAX_WOLF_CHAT_CHARS",
    "MENTAL_MODEL_SCHEMA",
    "PRESET_DEFINITIONS",
    "PostGameCommentPayload",
    "PresetId",
    "SeerCheckPayload",
    "SheriffEnrollPayload",
    "SheriffMode",
    "SheriffSpeechPayload",
    "SheriffTransferPayload",
    "SheriffVotePayload",
    "WerewolfActionType",
    "WerewolfConfig",
    "WinCondition",
    "WitchActPayload",
    "WitchSelfSave",
    "WolfDiscussPayload",
    "WolfExplodePayload",
    "WolfKillPayload",
    "build_config_json_schema",
    "build_manifest_presets",
    "is_sheriff_enabled",
    "normalize_config",
    "truncate_text",
]
