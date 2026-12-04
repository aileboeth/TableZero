"""Presets, config normalization, action payloads, and mental model schema for `trust_betrayal`."""

from __future__ import annotations

import copy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PresetId = Literal[
    "auto",
    "duel_1v1_classic",
    "duel_1v1_fixed10",
    "duel_1v1_noisy",
    "arena_4p_robin",
    "arena_6p_robin",
]

EndMode = Literal["fog_horizon", "fixed"]
ChoiceMove = Literal["trust", "betray"]
DeclaredIntent = Literal["trust", "betray", "undecided"]

TrustBetrayalActionType = Literal[
    "negotiate_speak",
    "commit_choice",
    "post_game_comment",
]

MAX_NEGOTIATE_CHARS = 240
MAX_POST_GAME_CHARS = 280
BYE_ROUND_POINTS = 5

PAYOFF_MATRIX: dict[tuple[str, str], tuple[int, int]] = {
    ("trust", "trust"): (10, 10),
    ("betray", "trust"): (20, -10),
    ("trust", "betray"): (-10, 20),
    ("betray", "betray"): (0, 0),
}

PAYOFF_MATRIX_SUMMARY: dict[str, list[int]] = {
    "TT": [10, 10],
    "BT": [20, -10],
    "TB": [-10, 20],
    "BB": [0, 0],
}

FACTIONS_META: list[dict[str, str]] = [
    {"id": "solo", "label": "博弈席位"},
]


PRESET_DEFINITIONS: dict[str, dict[str, Any]] = {
    "duel_1v1_classic": {
        "id": "duel_1v1_classic",
        "preset_id": "duel_1v1_classic",
        "name": "2人标准迷雾局",
        "description": "经典双人重复囚徒困境：8~12轮迷雾终局防倒推背刺，55分及格线防互背双输，配2枚双倍筹码与战前谈判。",
        "recommended_players": 2,
        "config": {
            "preset_id": "duel_1v1_classic",
            "end_mode": "fog_horizon",
            "min_rounds": 8,
            "max_rounds": 12,
            "end_chance_after_min": 0.35,
            "pass_threshold": 55,
            "double_stake_chips": 2,
            "enable_negotiation": True,
            "enable_signal_noise": False,
            "noise_probability": 0.12,
            "enable_post_game_chat": True,
        },
    },
    "duel_1v1_fixed10": {
        "id": "duel_1v1_fixed10",
        "preset_id": "duel_1v1_fixed10",
        "name": "2人十轮定局",
        "description": "固定10轮公开终局、60分及格线，考验精确收官倒推、承诺博弈与双倍筹码爆发时机。",
        "recommended_players": 2,
        "config": {
            "preset_id": "duel_1v1_fixed10",
            "end_mode": "fixed",
            "min_rounds": 10,
            "max_rounds": 10,
            "end_chance_after_min": 0.0,
            "pass_threshold": 60,
            "double_stake_chips": 2,
            "enable_negotiation": True,
            "enable_signal_noise": False,
            "noise_probability": 0.12,
            "enable_post_game_chat": True,
        },
    },
    "duel_1v1_noisy": {
        "id": "duel_1v1_noisy",
        "preset_id": "duel_1v1_noisy",
        "name": "2人迷雾噪声局",
        "description": "开启15%信号噪声扰动！选择可能意外翻转且对手不知情，50分及格线考验宽容机制与真假背叛辨识。",
        "recommended_players": 2,
        "config": {
            "preset_id": "duel_1v1_noisy",
            "end_mode": "fog_horizon",
            "min_rounds": 8,
            "max_rounds": 12,
            "end_chance_after_min": 0.35,
            "pass_threshold": 50,
            "double_stake_chips": 2,
            "enable_negotiation": True,
            "enable_signal_noise": True,
            "noise_probability": 0.15,
            "enable_post_game_chat": True,
        },
    },
    "arena_4p_robin": {
        "id": "arena_4p_robin",
        "preset_id": "arena_4p_robin",
        "name": "4人循环锦标赛",
        "description": "4人贝格尔循环两两配对，6~9轮迷雾终局与45分及格线，声誉传播与多方外交心理战全面拉满。",
        "recommended_players": 4,
        "config": {
            "preset_id": "arena_4p_robin",
            "end_mode": "fog_horizon",
            "min_rounds": 6,
            "max_rounds": 9,
            "end_chance_after_min": 0.40,
            "pass_threshold": 45,
            "double_stake_chips": 2,
            "enable_negotiation": True,
            "enable_signal_noise": False,
            "noise_probability": 0.12,
            "enable_post_game_chat": True,
        },
    },
    "arena_6p_robin": {
        "id": "arena_6p_robin",
        "preset_id": "arena_6p_robin",
        "name": "6人巨头锦标赛",
        "description": "6人全循环巅峰锦标赛，5~10轮迷雾终局与40分及格线，多席位结盟、互信刷分与精准收割并存。",
        "recommended_players": 6,
        "config": {
            "preset_id": "arena_6p_robin",
            "end_mode": "fog_horizon",
            "min_rounds": 5,
            "max_rounds": 10,
            "end_chance_after_min": 0.40,
            "pass_threshold": 40,
            "double_stake_chips": 2,
            "enable_negotiation": True,
            "enable_signal_noise": False,
            "noise_probability": 0.12,
            "enable_post_game_chat": True,
        },
    },
}

DEFAULT_PRESET_BY_COUNT: dict[int, str] = {
    2: "duel_1v1_classic",
    3: "arena_4p_robin",
    4: "arena_4p_robin",
    5: "arena_6p_robin",
    6: "arena_6p_robin",
}


class TrustBetrayalConfig(BaseModel):
    """Normalized configuration for a `trust_betrayal` match."""

    model_config = ConfigDict(extra="ignore")

    preset_id: PresetId = "duel_1v1_classic"
    end_mode: EndMode = "fog_horizon"
    min_rounds: int = Field(default=8, ge=3, le=20)
    max_rounds: int = Field(default=12, ge=3, le=24)
    end_chance_after_min: float = Field(default=0.35, ge=0.0, le=1.0)
    pass_threshold: int = Field(default=55, ge=0, le=200)
    double_stake_chips: int = Field(default=2, ge=0, le=5)
    enable_negotiation: bool = True
    enable_signal_noise: bool = False
    noise_probability: float = Field(default=0.12, ge=0.0, le=0.4)
    enable_post_game_chat: bool = True


def normalize_config(raw_config: dict[str, Any], seat_count: int) -> dict[str, Any]:
    """Validate seat_count (2..6), resolve preset defaults, and merge overrides."""
    if seat_count < 2 or seat_count > 6:
        raise ValueError(
            f"trust_betrayal requires 2 to 6 players (got seat_count={seat_count})."
        )

    cfg_in = dict(raw_config or {})
    raw_preset = cfg_in.get("preset_id") or cfg_in.get("preset") or "auto"
    if raw_preset != "auto" and raw_preset not in PRESET_DEFINITIONS:
        raise ValueError(
            f"Unknown preset_id '{raw_preset}'. Valid presets: ['auto', {', '.join(sorted(PRESET_DEFINITIONS))}]"
        )

    effective_preset_id = (
        DEFAULT_PRESET_BY_COUNT[seat_count] if raw_preset == "auto" else str(raw_preset)
    )
    merged: dict[str, Any] = dict(PRESET_DEFINITIONS[effective_preset_id]["config"])

    explicit_min = "min_rounds" in cfg_in and cfg_in["min_rounds"] is not None
    explicit_max = "max_rounds" in cfg_in and cfg_in["max_rounds"] is not None

    for key, val in cfg_in.items():
        if key in {"preset", "preset_id"}:
            continue
        if val is not None:
            merged[key] = val

    merged["preset_id"] = effective_preset_id

    # Harmonize min_rounds / max_rounds cleanly when caller only overrides one bound.
    if explicit_min and explicit_max:
        if int(merged["max_rounds"]) < int(merged["min_rounds"]):
            raise ValueError(
                f"max_rounds ({merged['max_rounds']}) must be >= min_rounds ({merged['min_rounds']})."
            )
    elif explicit_min and not explicit_max:
        if merged.get("end_mode") == "fixed" or int(merged["max_rounds"]) < int(merged["min_rounds"]):
            merged["max_rounds"] = int(merged["min_rounds"])
    elif explicit_max and not explicit_min:
        if merged.get("end_mode") == "fixed" or int(merged["min_rounds"]) > int(merged["max_rounds"]):
            merged["min_rounds"] = int(merged["max_rounds"])

    if merged.get("end_mode") == "fixed" and not explicit_max and not explicit_min:
        merged["max_rounds"] = int(merged["min_rounds"])

    model = TrustBetrayalConfig.model_validate(merged)
    if model.max_rounds < model.min_rounds:
        raise ValueError(
            f"max_rounds ({model.max_rounds}) must be >= min_rounds ({model.min_rounds})."
        )

    out = model.model_dump(mode="json")
    out["preset_id"] = effective_preset_id
    return out


def build_config_json_schema() -> dict[str, Any]:
    """UI-friendly JSON schema with Chinese titles & descriptions for Lobby setup."""
    return {
        "type": "object",
        "properties": {
            "preset_id": {
                "type": "string",
                "title": "对局预设模板",
                "description": "选择预设规则模板；auto 按人数自动匹配（2人标准迷雾 / 3-4人循环赛 / 5-6人巨头赛）。",
                "default": "auto",
                "enum": ["auto", *PRESET_DEFINITIONS.keys()],
            },
            "end_mode": {
                "type": "string",
                "title": "终局模式",
                "description": "fog_horizon=迷雾终局（达到最小轮数后每轮按概率突然结束，防倒推背刺）；fixed=固定轮数定局。",
                "default": "fog_horizon",
                "enum": ["fog_horizon", "fixed"],
            },
            "min_rounds": {
                "type": "integer",
                "title": "最小轮数（固定模式下即总轮数）",
                "description": "对局至少进行的轮数（3~20）；在 fixed 模式下到达该轮数立即结算终局。",
                "minimum": 3,
                "maximum": 20,
                "default": 8,
            },
            "max_rounds": {
                "type": "integer",
                "title": "最大轮数上限",
                "description": "迷雾终局模式下的强制封顶轮数（3~24，须大于等于最小轮数）。",
                "minimum": 3,
                "maximum": 24,
                "default": 12,
            },
            "end_chance_after_min": {
                "type": "number",
                "title": "迷雾终局触发概率",
                "description": "fog_horizon 模式下，自最小轮数结算起每轮结束后突然终局的概率（0.0~1.0）。",
                "minimum": 0.0,
                "maximum": 1.0,
                "default": 0.35,
            },
            "pass_threshold": {
                "type": "integer",
                "title": "生存及格线分数",
                "description": "终局夺冠最低分数门槛（0~200）；若全员未达标则共同失败双输，设为 0 可关闭及格线机制。",
                "minimum": 0,
                "maximum": 200,
                "default": 55,
            },
            "double_stake_chips": {
                "type": "integer",
                "title": "每人双倍筹码数",
                "description": "每位玩家开局持有的加倍筹码数量（0~5）；单方押注本桌收益 ×2，双方同时押注 ×4。",
                "minimum": 0,
                "maximum": 5,
                "default": 2,
            },
            "enable_negotiation": {
                "type": "boolean",
                "title": "开启战前谈判环节",
                "description": "开启后每轮抉择前先进行顺序公开喊话与口头表态（口头承诺不强制绑定真实动作）。",
                "default": True,
            },
            "enable_signal_noise": {
                "type": "boolean",
                "title": "开启信号噪声扰动",
                "description": "开启后玩家提交的选择可能按概率意外翻转（信任↔背叛），且仅私密通知当事人本人。",
                "default": False,
            },
            "noise_probability": {
                "type": "number",
                "title": "信号噪声翻转概率",
                "description": "开启信号噪声时，每位玩家每轮动作发生意外翻转的独立概率（0.0~0.4）。",
                "minimum": 0.0,
                "maximum": 0.4,
                "default": 0.12,
            },
            "enable_post_game_chat": {
                "type": "boolean",
                "title": "开启赛后复盘茶话会",
                "description": "终局胜负揭晓并公开全部暗箱与噪声真相后，全员依次发表复盘感言。",
                "default": True,
            },
        },
    }


def build_manifest_presets() -> list[dict[str, Any]]:
    """Preset list exposed in GameManifest.presets (includes both `id` and `preset_id`)."""
    return [copy.deepcopy(spec) for spec in PRESET_DEFINITIONS.values()]


# ============================================================================
# Action Payload Models
# ============================================================================


class NegotiateSpeakPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=MAX_NEGOTIATE_CHARS)
    declared_intent: DeclaredIntent


class CommitChoicePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    choice: ChoiceMove
    use_double_stake: bool = False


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
    "description": "可选心智模型：记录对各对手的信任概率估计(0~1)、本轮动作预测及策略备注。",
    "properties": {
        "trust_map": {
            "type": "object",
            "additionalProperties": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "description": "键为对手 seat_id，值为 0.0~1.0 的信任概率（0=必然背叛，1=完全可信）。",
        },
        "predicted_move": {
            "type": "object",
            "additionalProperties": {
                "type": "string",
                "enum": ["trust", "betray", "uncertain"],
            },
            "description": "键为对手 seat_id，值为预测其下步选择（trust / betray / uncertain）。",
        },
        "strategy_note": {
            "type": "string",
            "description": "简短的博弈策略笔记（如合作刷分、惩戒报复或筹码留用计划）。",
        },
    },
}


__all__ = [
    "BYE_ROUND_POINTS",
    "ChoiceMove",
    "CommitChoicePayload",
    "DEFAULT_PRESET_BY_COUNT",
    "DeclaredIntent",
    "EndMode",
    "FACTIONS_META",
    "MAX_NEGOTIATE_CHARS",
    "MAX_POST_GAME_CHARS",
    "MENTAL_MODEL_SCHEMA",
    "NegotiateSpeakPayload",
    "PAYOFF_MATRIX",
    "PAYOFF_MATRIX_SUMMARY",
    "PRESET_DEFINITIONS",
    "PostGameCommentPayload",
    "PresetId",
    "TrustBetrayalActionType",
    "TrustBetrayalConfig",
    "build_config_json_schema",
    "build_manifest_presets",
    "normalize_config",
    "truncate_text",
]
