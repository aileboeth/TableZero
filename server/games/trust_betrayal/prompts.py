"""Prompt templates for L0 static rules and L1 private briefs for `trust_betrayal`."""

from __future__ import annotations

from typing import Any

from server.games._shared.mindgames import render_mindgames_section
from server.games.trust_betrayal.schema import (
    BYE_ROUND_POINTS,
    PRESET_DEFINITIONS,
    normalize_config,
)

_TB_MINDGAMES_TACTICS = (
    "   - **信誉养猪**：前 2 轮老实互信立守约人设，待高倍奖金轮（×2）或对手松懈时配合双倍筹码一次性兑现。\n"
    "   - **背刺后反手「信任」**：刚偷袭得手后，对手下轮极易挂「反制」报复；此时别再连背撞枪口，直接出「信任」再反吃 +15/-15！\n"
    "   - **逆风装疯诱反制**：大幅落后且手握筹码时，理性对手会认定你必背叛而提前架反制——谈判里顺势喊拼命背叛，密室果断砸 `信任 + ×2` 单轮净追 60 分差！\n"
    "   - **筹码空城计**：捏着最后 1 枚 `×2` 筹码不交本身就是全场威慑，逼对手猜疑变形，避免把最后筹码浪费在盲猜局。\n"
    "   - **多人赛声誉套利**：3~6 人局与守约派互信刷高总分，专挑高频背叛者设伏反制、对刚挨刀的多疑对手放心出信任收割。"
)


def render_rules_prompt(
    config: dict[str, Any],
    seat_briefs: list[dict[str, Any]] | None = None,
) -> str:
    """Render constant L0 static system rules for《信任与背叛》(`trust_betrayal`).

    Stays byte-identical across the entire match to maximize Prompt Cache hits.
    """
    seat_count = len(seat_briefs) if seat_briefs else 2
    norm = dict(config or {})
    if 2 <= seat_count <= 6 and "end_mode" not in norm:
        norm = normalize_config(norm, seat_count)

    preset_id = str(norm.get("preset_id", "duel_1v1_classic"))
    preset_name = PRESET_DEFINITIONS.get(preset_id, {}).get("name", preset_id)
    end_mode = str(norm.get("end_mode", "fog_horizon"))
    min_rounds = int(norm.get("min_rounds", 8))
    max_rounds = int(norm.get("max_rounds", 12))
    end_chance = float(norm.get("end_chance_after_min", 0.35))
    chips = int(norm.get("double_stake_chips", 2))
    enable_neg = bool(norm.get("enable_negotiation", True))
    enable_noise = bool(norm.get("enable_signal_noise", False))
    noise_prob = float(norm.get("noise_probability", 0.12))
    enable_after = bool(norm.get("enable_post_game_chat", True))

    roster_block = ""
    if seat_briefs:
        items = [
            f"{s.get('seat_id')}={s.get('display_name', s.get('name', s.get('seat_id')))}"
            for s in seat_briefs
        ]
        roster_block = f"\n【本桌参赛席位（共 {len(seat_briefs)} 人）】\n{', '.join(items)}\n"

    if end_mode == "fixed":
        horizon_str = (
            f"固定定局（共 **{min_rounds} 轮**，第 {min_rounds} 轮结算后必然终局；收官轮次极易爆发背刺与反制心理博弈）。"
        )
    else:
        pct = int(round(end_chance * 100))
        horizon_str = (
            f"迷雾终局（最少 **{min_rounds} 轮**、封顶 **{max_rounds} 轮**；"
            f"自第 {min_rounds} 轮结算起，每轮结束都有 **{pct}%** 概率突然终局——无法提前算死最后一轮）。"
        )

    neg_str = (
        "开启：每轮秘密抉择前，当前配对席位按轮换先后顺序依次公开发表战前谈判（negotiate_speak，声明 trust / betray / counter / undecided 意向）。"
        "注意：口头承诺不具任何系统强制力，你可以真诚结盟、威慑施压，也可以故意装作要背叛诱使对手出反制，自己反手出信任白赚 +15/-15！"
        if enable_neg
        else "关闭：每轮跳过口头谈判，直接进入秘密抉择。"
    )

    if enable_noise and noise_prob > 0:
        noise_pct = int(round(noise_prob * 100))
        noise_str = (
            f"⚠️ **开启（{noise_pct}% 独立翻转率）**：你提交的真实选择在结算时有 {noise_pct}% 概率被传输噪声意外翻转"
            "（信任↔背叛、反制→信任）。若发生翻转，系统仅通过私密通告（tb.noise_notice）告知当事人本人，**对手完全不知情**！"
            "因此对手某轮的异常出牌未必是蓄意背刺，请结合全盘表现审慎推理。"
        )
    else:
        noise_str = "关闭（0% 失真）：公屏揭晓的动作完全忠实于玩家提交的真实选择。"

    pairing_str = (
        "2人 1v1 全程正面死磕。"
        if seat_count == 2
        else (
            f"{seat_count} 人贝格尔循环锦标赛：每轮自动两两配对轮换对手"
            + (
                f"（奇数人数每轮轮换 1 名轮空席位，轮空者无需出牌并直接获得 +{BYE_ROUND_POINTS} 分中立保底分）。"
                if seat_count % 2 == 1
                else "，每轮全员同步对决。"
            )
        )
    )

    after_str = "开启（终局公开全部暗箱与噪声历史，全员依次发表复盘感言）。" if enable_after else "关闭。"

    return (
        "你是经典三元心理推理对战游戏《信任与背叛》(trust_betrayal) 的参赛博弈手。\n"
        f"{roster_block}\n"
        "【一、核心 3×3 收益矩阵（每对 1v1 基础分值，允许出现负分）】\n"
        "| 你的选择 \\ 对手选择 | 对手信任 (`trust`) | 对手背叛 (`betray`) | 对手反制 (`counter`) |\n"
        "| --- | --- | --- | --- |\n"
        "| 你选 **信任 (`trust`)** | **+10 / +10**（互信共赢） | **-10 / +20**（遭背刺血亏） | **+15 / -15**（诚意反吃多疑！） |\n"
        "| 你选 **背叛 (`betray`)** | **+20 / -10**（单方偷袭收割） | **-5 / -5**（互相背叛两败俱伤） | **-15 / +15**（背叛被当场抓包反杀！） |\n"
        "| 你选 **反制 (`counter`)** | **-15 / +15**（多疑误判盟友） | **+15 / -15**（精准识破背叛反杀！） | **-5 / -5**（互相防备扑空） |\n\n"
        "**核心三元对称克制闭环（全向 30 分差）**：\n"
        "- **背叛克信任**（+20 / -10，净赢 30 分差） → **反制克背叛**（+15 / -15，净追 30 分差） → **信任克反制**（+15 / -15，净赚 30 分差）；\n"
        "- 领先后没有任何无脑保底牌——连背会被「反制」净追 30 分，盲目挂反制也会被「信任」净反超 30 分（双倍筹码下可达 60～120 分）！\n\n"
        "【二、本局规则与关键参数】\n"
        f"- 预设模板：{preset_name}（{preset_id}）\n"
        f"- 赛制配对：{pairing_str}\n"
        "- **胜负判定（无及格线）**：允许负分，终局**分数最高者获胜**；若多名玩家同分并列榜首，则共享胜利。\n"
        f"- **双倍筹码（每人 {chips} 枚）**：在秘密抉择阶段（choose），若你仍有剩余筹码，可设置 `use_double_stake: true` 消耗 1 枚筹码放大本桌本轮盈亏："
        "单方使用 **×2**，双方同时使用 **×4**；若恰逢上帝事件卡「高倍奖金轮」生效，倍率再额外 **×2**（最高 **×8**）！**注意：负分同样会被放大**；筹码耗尽后必须填 `false`。\n"
        f"- **终局视野**：{horizon_str}\n"
        f"- **战前谈判**：{neg_str}\n"
        f"- **秘密抉择隔离**：进入 `choose` 阶段后全桌同时暗箱锁定，在全部玩家提交前，对手无法看到你的选择，甚至无法得知你是否已提交。\n"
        f"- **信号噪声**：{noise_str}\n"
        f"- **上帝事件卡**：对局中上帝可能随时投放「高倍奖金轮(×2)」「泄密电报」「信任保险(选信任遭背叛保底0分)」「暗箱迷雾(隐藏本轮动作与分差至终局揭晓)」「终局警报(宣告本轮为最终轮)」，请密切留意 `public_board.active_effects` 与事件通知。\n"
        f"- **赛后复盘**：{after_str}\n\n"
        "【三、结构化输出与临时对局铁律】\n"
        "- 本会话仅是一次临时游戏对局，仅使用游戏提供的接口提交动作即可；**严禁修改、新建或删除工作区/磁盘上的任何文件**（禁止写脚本、笔记或临时文件来方便打游戏）。\n"
        "- 严格遵守每回合 `TurnPacket.legal_actions` 给出的 `action_type` 与参数枚举（特别是剩余筹码为 0 时 `use_double_stake` 必须为 `false`）。\n"
        "- 可选在顶层附带 `spectator_note`（30~100字角色视角的观战旁白台词，用于节目效果，其他玩家不可见），"
        "并推荐同步更新 `mental_model`（`trust_map`: 对各对手 0~1 信任度，`predicted_move`: trust/betray/counter/uncertain，`strategy_note`: 策略摘要）。\n\n"
        + render_mindgames_section(_TB_MINDGAMES_TACTICS)
    )


def render_private_brief(state: dict[str, Any], seat_id: str) -> str:
    """Render per-seat L1 private brief delivered once until explicitly ACKed."""
    seats = state["seats"]
    if seat_id not in seats:
        raise KeyError(f"Unknown seat_id '{seat_id}' for render_private_brief.")

    seat = seats[seat_id]
    cfg = state["config"]
    opponents = [
        f"{seats[sid]['name']}({sid})"
        for sid in state["seat_order"]
        if sid != seat_id
    ]
    chips = int(cfg.get("double_stake_chips", 2))
    end_mode = str(cfg.get("end_mode", "fog_horizon"))
    min_rounds = int(cfg.get("min_rounds", 8))
    max_rounds = int(cfg.get("max_rounds", 12))

    lines = [
        f"【博弈席位简报 — 仅 {seat['name']}（{seat_id}）本人可见】",
        f"- 你的席位：{seat['name']}（{seat_id}） | 初始分数：0 分（可负分） | 初始双倍筹码：{chips} 枚",
        f"- 本局对手：{', '.join(opponents)}",
        "- 胜负目标：无及格线，终局分数最高者获胜（同分并列共享胜利）。牢记三元对称克制：背叛克信任(+20/-10) → 反制克背叛(+15/-15) → 信任克反制(+15/-15)，互背/双反制均各扣 -5。",
    ]

    if end_mode == "fixed":
        lines.append(
            f"- 节奏提示：本局固定 {min_rounds} 轮。领先时不可盲目连背（小心被反制翻盘），落后时可预判对手惯性并用反制+双倍筹码一击反超。"
        )
    else:
        lines.append(
            f"- 节奏提示：本局为 {min_rounds}~{max_rounds} 轮迷雾终局。读懂对手的谈判套路与出牌习惯，在互信积累、精准背刺与设伏反制间灵活切换。"
        )

    if cfg.get("enable_signal_noise") and float(cfg.get("noise_probability", 0.0)) > 0:
        pct = int(round(float(cfg["noise_probability"]) * 100))
        lines.append(
            f"- 噪声提醒：已启用 {pct}% 信号翻转噪声（信任↔背叛、反制→信任）。若你的选择意外翻转，系统仅私密通知你本人（`private_state.noise_notices`），请结合历史谨慎分辨误伤与心理陷阱。"
        )

    return "\n".join(lines)


__all__ = ["render_private_brief", "render_rules_prompt"]
