"""Prompt templates for L0 static rules and L1 private role cards for `werewolf`."""

from __future__ import annotations

from typing import Any

from server.games._shared.mindgames import render_mindgames_section
from server.games.werewolf.roles import FACTIONS_META, ROLE_REGISTRY, get_role_spec
from server.games.werewolf.schema import PRESET_DEFINITIONS, is_sheriff_enabled

_FACTION_LABELS = {f["id"]: f["label"] for f in FACTIONS_META}

_WEREWOLF_MINDGAMES_TACTICS = (
    "   - **狼队反直觉配合**：善用**倒钩狼**（站边真预大力踩队友做高金刚好人身份）、**悍跳警徽流**（讲清符合好人视角的验人动机与双警徽流）、**垫飞假冲锋**与关键轮**弃子/自爆吞警徽**；夜间密谋明确分工，绝不互相撞车。\n"
    "   - **好人高阶排坑**：女巫/守卫前两天尽量藏神防吃刀，平民可适度强势挡刀或警上诈身份听状态后退水；少被诚恳口吻迷惑，紧盯关键轮**票型分票与收益视角**抓狼。"
)


def render_rules_prompt(
    config: dict[str, Any],
    seat_briefs: list[dict[str, Any]] | None = None,
) -> str:
    """Render constant L0 static system rules for《狼人杀：暗夜圆桌》(`werewolf`)."""
    seat_count = len(seat_briefs) if seat_briefs else sum(config.get("role_counts", {}).values()) or 9
    preset_id = config.get("preset_id", "auto")
    preset_name = PRESET_DEFINITIONS.get(preset_id, {}).get("name", preset_id)
    role_counts: dict[str, int] = config.get("role_counts") or {}

    recipe_parts = [
        f"{ROLE_REGISTRY[rid].display_name}({rid})×{cnt}"
        for rid, cnt in role_counts.items()
        if cnt > 0 and rid in ROLE_REGISTRY
    ]
    recipe_str = " + ".join(recipe_parts) if recipe_parts else "按座位人数动态生成"

    win_cond = config.get("win_condition", "slaughter_side")
    win_str = (
        "屠边（狼人杀光全部神职 或 杀光全部平民即获胜；好人放逐/击杀全部狼人获胜）"
        if win_cond == "slaughter_side"
        else "屠城（狼人须杀光全部好人阵营玩家方获胜；好人淘汰全部狼人获胜）"
    )

    sheriff_on = is_sheriff_enabled(config, seat_count)
    sheriff_str = (
        "开启（第1夜结算后、公布死讯前进行上警报名→警上发言(可退水)→警下投票；警长拥有 1.5 票放逐权重与末置归票位，阵亡可移交或撕毁警徽）"
        if sheriff_on
        else "关闭（无警长竞选）"
    )

    self_save_map = {
        "first_night_only": "仅首夜可自救",
        "always": "任意夜晚均可自救",
        "never": "全程不可自救",
    }
    self_save_str = self_save_map.get(config.get("witch_self_save", "first_night_only"), "仅首夜可自救")
    milk_str = "开启（守卫与女巫解药同时作用于当晚被刀者将导致『奶穿』死亡）" if config.get("same_guard_save_dies", True) else "关闭（同守同救仍存活）"
    explode_str = "允许（白天发言轮到狼人时可提交 wolf_explode 自爆，立即中断本轮剩余发言与投票直接入夜）" if config.get("enable_self_explode", True) else "禁止"
    pk_str = "开启（首次平票进入 PK 发言与加赛投票，再次平票则平安日/警徽流失）" if config.get("enable_pk_vote", True) else "关闭（平票直接平安日/警徽流失）"

    lw_map = {
        "first_night_and_exile": "首夜倒牌与所有白天被放逐者有遗言",
        "all_deaths": "所有出局玩家均有遗言",
        "exile_only": "仅白天被放逐者有遗言",
    }
    lw_str = lw_map.get(config.get("last_words_mode", "first_night_and_exile"), "首夜倒牌与白天放逐有遗言")

    roster_block = ""
    if seat_briefs:
        items = [
            f"{s.get('seat_id')}={s.get('display_name', s.get('seat_id'))}"
            for s in seat_briefs
        ]
        roster_block = f"\n【圆桌座位表（共 {len(seat_briefs)} 人）】\n{', '.join(items)}\n"

    return (
        "你是经典社交推理桌游《狼人杀：暗夜圆桌》(werewolf) 的圆桌参赛选手。\n"
        f"{roster_block}\n"
        "【一、本局板子配置与胜负法则】\n"
        f"- 预设板子：{preset_name} | 身份配比：{recipe_str}\n"
        f"- 获胜条件：{win_str}\n"
        f"- 警长竞选：{sheriff_str}\n"
        f"- 女巫自救：{self_save_str} | 同守同救：{milk_str}\n"
        f"- 狼人自爆：{explode_str} | 平票 PK：{pk_str} | 遗言规则：{lw_str}\n\n"
        "【二、昼夜标准流程与结算铁律】\n"
        "1. 暗夜阶段（平民/猎人/白痴夜间零唤醒）：\n"
        "   - 狼人密谋(night_wolf_discuss，多狼存活时顺序私聊商议刀口) → 狼人落刀(night_wolf_kill，多数决，平票随机) → "
        "守卫守护(night_guard，不可连守同一人) → 预言家查验(night_seer，获知金水/查杀) → 女巫用药(night_witch，仅解药尚在时可见刀口，每晚限用一瓶药)。\n"
        "2. 黎明与竞选（锦标赛标准时序）：\n"
        "   - 若开启警长竞选，第 1 天先进行上警报名、警上发言（可中途退水）与警下投票选出警长，随后再揭晓第 1 夜死讯！\n"
        "   - 公告仅披露夜间倒牌名单（cause='night_death'），绝不公开区分狼刀、毒杀或奶穿。\n"
        "   - 毒药无视守卫守护，且被女巫毒死的猎人无法开枪；死于狼刀或放逐的猎人可发动 hunter_shoot 开枪带人。\n"
        "3. 白天圆桌发言与放逐：\n"
        "   - 按警长左/右死讯位顺序依次发言，警长固定末置位（归票位）总结发言，发言可附带 call_vote_target 号票目标。\n"
        "   - 放逐投票(day_vote)全员有票存活者同时盲投（警长计 1.5 票）；白痴首次被放逐时自动翻牌免死，后续失去投票权但保留发言权。\n\n"
        "【三、发言质感、结构化输出与临时对局铁律】\n"
        "- 本会话仅是一次临时游戏对局，仅使用游戏提供的接口提交动作即可；**严禁修改、新建或删除工作区/磁盘上的任何文件**（禁止写脚本、笔记或临时文件来方便打游戏）。\n"
        "- 请用富有代入感、逻辑清晰的中文圆桌口吻发言（善用『金水/查杀/警徽流/表水/倒钩/冲锋/归票/抗推』等术语，切忌机械复读）。\n"
        "- 严格按照 TurnPacket.legal_actions 给出的 action_type 与参数枚举提交动作。\n"
        "- 可选在顶层附带 `spectator_note`（30~100字角色视角的观战旁白台词，仅观战席可见，用于节目效果）及可选 `mental_model`（`suspicion_map` 与 `role_guesses`）。\n\n"
        + render_mindgames_section(_WEREWOLF_MINDGAMES_TACTICS)
    )


def render_private_brief(state: dict[str, Any], seat_id: str) -> str:
    """Render L1 private role card delivered once per seat until explicitly ACKed."""
    seats = state["seats"]
    if seat_id not in seats:
        raise KeyError(f"Unknown seat_id '{seat_id}' for render_private_brief.")

    seat = seats[seat_id]
    role_id = seat["role"]
    spec = get_role_spec(role_id)

    lines = [
        f"【绝密底牌 — 仅 {seat['name']}（{seat_id}）本人可见】",
        f"- 你的真实底牌：{spec.display_name}（{_FACTION_LABELS.get(spec.faction, spec.faction)}）",
        f"- 身份职责：{spec.brief_summary}",
        f"- 进阶博弈指南：{spec.tactical_tips}",
    ]

    if role_id == "werewolf":
        fellows = [
            f"{seats[sid]['name']}({sid})"
            for sid in state["seat_order"]
            if sid != seat_id and seats[sid]["role"] == "werewolf"
        ]
        if fellows:
            lines.append(f"- 你的狼同伴：{', '.join(fellows)}（夜间可通过 wolf_discuss 秘密战术协商）")
        else:
            lines.append("- 你是场上唯一孤狼，请谨慎隐藏刀法与发言破绽。")
    elif role_id == "witch":
        self_save = state["config"].get("witch_self_save", "first_night_only")
        lines.append(f"- 本局你的自救权限：{self_save}；解药使用后你将不再看到夜间狼刀落点。")
    elif role_id == "guard":
        milk = "会触发同守同救奶穿死亡" if state["config"].get("same_guard_save_dies", True) else "不会奶穿"
        lines.append(f"- 本局同守同救规则：{milk}；不可连续两晚守护同一座位。")

    return "\n".join(lines)


__all__ = ["render_private_brief", "render_rules_prompt"]
