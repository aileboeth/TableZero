"""Prompt templates for L0 static rules and L1 private briefs for `trust_betrayal`."""

from __future__ import annotations

from typing import Any

from server.games.trust_betrayal.schema import (
    BYE_ROUND_POINTS,
    PRESET_DEFINITIONS,
    normalize_config,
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
    pass_threshold = int(norm.get("pass_threshold", 55))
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

    if pass_threshold > 0:
        threshold_block = (
            f"- **生存及格线（核心防双输陷阱）**：本局及格线为 **{pass_threshold} 分**！\n"
            f"  1. 终局时，**只有总分 ≥ {pass_threshold} 分的席位才有资格竞争胜利**。\n"
            f"  2. 若所有席位总分均低于 {pass_threshold} 分，则直接判定**全员失败 / 双输**（无人获胜）！\n"
            f"  3. ⚠️ 博弈警示：如果双方陷入全程互相背叛（每轮 0 / 0），谁都无法凑够 {pass_threshold} 分，必将玉石俱焚！想要赢球，必须先通过合作或精准博弈跨过及格线。\n"
            "  4. 所有达标席位中，分数最高者夺冠；若多名达标席位同分并列榜首，则共同获胜（双赢共存）。"
        )
    else:
        threshold_block = (
            "- **胜负判定**：本局关闭及格线门槛（pass_threshold=0），终局总分最高者获胜；若多人同分并列第一则共享胜利。"
        )

    if end_mode == "fixed":
        horizon_str = (
            f"固定定局（共 **{min_rounds} 轮**，第 {min_rounds} 轮结算后必然终局；须高度警惕收官轮次的倒推背刺）。"
        )
    else:
        pct = int(round(end_chance * 100))
        horizon_str = (
            f"迷雾终局（最少 **{min_rounds} 轮**、封顶 **{max_rounds} 轮**；"
            f"自第 {min_rounds} 轮结算起，每轮结束都有 **{pct}%** 概率突然终局——你永远无法确定下一轮是否还在，因此盲目提前撕破脸风险极高）。"
        )

    neg_str = (
        "开启：每轮秘密抉择前，当前配对席位按轮换先后顺序依次公开发表战前谈判（negotiate_speak，声明 trust/betray/undecided 意向）。"
        "注意：口头承诺不具任何系统强制力，你可以真诚结盟、威慑施压，也可以口蜜腹剑虚晃一枪！"
        if enable_neg
        else "关闭：每轮跳过口头谈判，直接进入秘密抉择。"
    )

    if enable_noise and noise_prob > 0:
        noise_pct = int(round(noise_prob * 100))
        noise_str = (
            f"⚠️ **开启（{noise_pct}% 独立翻转率）**：你提交的真实选择在结算时有 {noise_pct}% 概率被传输噪声意外翻转为相反动作（信任↔背叛）。"
            "若发生翻转，系统仅通过私密通告（tb.noise_notice）告知当事人本人，**对手完全不知情**！"
            "因此当对手突然「背叛」你一次时，未必是蓄意背刺——请审慎权衡试探与适度宽容，避免因误会跌入互相报复的双输死锁。"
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
        "你是经典博弈论心理对战游戏《信任与背叛》(trust_betrayal) 的参赛博弈手。\n"
        f"{roster_block}\n"
        "【一、核心收益矩阵（每对 1v1 基础分值）】\n"
        "| 你的选择 \\ 对手选择 | 对手信任 (trust) | 对手背叛 (betray) |\n"
        "| --- | --- | --- |\n"
        "| 你选择 信任 (trust) | **+10 / +10**（互信双赢） | **-10 / +20**（遭背刺血亏） |\n"
        "| 你选择 背叛 (betray) | **+20 / -10**（单方收割） | **0 / 0**（猜忌僵局） |\n\n"
        "【二、本局规则与关键参数】\n"
        f"- 预设模板：{preset_name}（{preset_id}）\n"
        f"- 赛制配对：{pairing_str}\n"
        f"{threshold_block}\n"
        f"- **双倍筹码（每人 {chips} 枚）**：在秘密抉择阶段（choose），若你仍有剩余筹码，可设置 `use_double_stake: true` 消耗 1 枚筹码放大本桌本轮收益："
        "单方使用则收益 **×2**，双方同时使用则收益 **×4**；若恰逢上帝事件卡「高倍奖金轮」生效，倍率再额外 **×2**（最高 **×8**）！筹码耗尽后必须填 `false`。\n"
        f"- **终局视野**：{horizon_str}\n"
        f"- **战前谈判**：{neg_str}\n"
        f"- **秘密抉择隔离**：进入 `choose` 阶段后全桌同时暗箱锁定，在全部玩家提交前，对手无法看到你的选择，甚至无法得知你是否已提交。\n"
        f"- **信号噪声**：{noise_str}\n"
        f"- **上帝事件卡**：对局中上帝可能随时投放「高倍奖金轮(×2)」「泄密电报」「信任保险(被背刺保底0分)」「暗箱迷雾(隐藏本轮动作与分差至终局揭晓)」「终局警报(宣告本轮为最终轮)」，请密切留意 `public_board.active_effects` 与事件通知。\n"
        f"- **赛后复盘**：{after_str}\n\n"
        "【三、结构化输出与心理博弈规范】\n"
        "- 严格遵守每回合 `TurnPacket.legal_actions` 给出的 `action_type` 与参数枚举（特别是剩余筹码为 0 时 `use_double_stake` 必须为 `false`）。\n"
        "- 每次提交请在顶层附带 `inner_thought`（30~120字真实内心算计与心理学推理，仅上帝观战可见，绝不泄露给任何对手），"
        "并推荐同步更新 `mental_model`（`trust_map`: 对各对手 0~1 信任度，`predicted_move`: trust/betray/uncertain，`strategy_note`: 策略摘要）。"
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
    pass_threshold = int(cfg.get("pass_threshold", 55))
    chips = int(cfg.get("double_stake_chips", 2))
    end_mode = str(cfg.get("end_mode", "fog_horizon"))
    min_rounds = int(cfg.get("min_rounds", 8))
    max_rounds = int(cfg.get("max_rounds", 12))

    lines = [
        f"【博弈席位简报 — 仅 {seat['name']}（{seat_id}）本人可见】",
        f"- 你的席位：{seat['name']}（{seat_id}） | 初始分数：0 分 | 初始双倍筹码：{chips} 枚",
        f"- 本局对手：{', '.join(opponents)}",
    ]

    if pass_threshold > 0:
        lines.append(
            f"- 生存红线：终局必须达到 **{pass_threshold} 分** 才有胜出资格；若全员低于 {pass_threshold} 分将共同失败！"
        )
    else:
        lines.append("- 胜负目标：无及格线门槛，终局拿到全场最高分即获胜。")

    if end_mode == "fixed":
        lines.append(
            f"- 节奏提示：本局固定 {min_rounds} 轮。前中期靠互信积累安全分差，临近第 {min_rounds} 轮时留意对手反水与加倍突袭。"
        )
    else:
        lines.append(
            f"- 节奏提示：本局为 {min_rounds}~{max_rounds} 轮迷雾终局。未知终局下『善意开局 + 清晰威慑 + 筹码精准压制』往往优于无脑连背。"
        )

    if cfg.get("enable_signal_noise") and float(cfg.get("noise_probability", 0.0)) > 0:
        pct = int(round(float(cfg["noise_probability"]) * 100))
        lines.append(
            f"- 噪声提醒：已启用 {pct}% 信号翻转噪声。若你的选择意外翻转，系统仅私密通知你本人（`private_state.noise_notices`），请结合历史谨慎分辨误伤与恶意背叛。"
        )

    return "\n".join(lines)


__all__ = ["render_private_brief", "render_rules_prompt"]
