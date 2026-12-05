"""5 God Intervention Event Cards for《信任与背叛》(`trust_betrayal`)."""

from __future__ import annotations

import copy
from typing import Any

from server.core.errors import GodInterventionRejectedError
from server.core.models import (
    DomainEventDraft,
    GodCardSpec,
    GodCardTiming,
    VisibilityScope,
)
from server.core.plugin_api import StepContext, StepResult

ALLOWED_CARD_PHASES: list[str] = ["negotiate", "choose"]

_INTENT_LABELS_ZH: dict[str, str] = {
    "trust": "信任",
    "betray": "背叛",
    "counter": "反制",
    "undecided": "未定",
}

GOD_CARDS: list[GodCardSpec] = [
    GodCardSpec(
        card_id="high_stakes_round",
        name="高倍奖金轮",
        description="本轮全桌对局收益倍率额外 ×2（与双方双倍筹码叠加，最高可达 ×8），胜负天平瞬间倾斜。",
        allowed_phases=ALLOWED_CARD_PHASES,
        default_timing=GodCardTiming.IMMEDIATE,
        params_schema={
            "type": "object",
            "properties": {},
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="leak_thought",
        name="泄密电报",
        description="截获并公开广播指定（或随机）席位的最近表态/动向线索与历史信任/背叛/反制比例统计。",
        allowed_phases=ALLOWED_CARD_PHASES,
        default_timing=GodCardTiming.IMMEDIATE,
        params_schema={
            "type": "object",
            "properties": {
                "target_seat_id": {
                    "type": "string",
                    "description": "目标座位 ID（如 seat_1）；留空则随机指定一名参赛席位。",
                },
            },
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="trust_insurance",
        name="信任保险",
        description="本轮生效：任何选择「信任」却遭对手背叛的受害者免受 -10 负分惩罚（本轮净收益保底为 0）。",
        allowed_phases=ALLOWED_CARD_PHASES,
        default_timing=GodCardTiming.IMMEDIATE,
        params_schema={
            "type": "object",
            "properties": {},
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="blackbox_fog",
        name="暗箱迷雾",
        description="本轮结算隐藏各桌具体的「信任/背叛/反制」选择、加倍、保险与得分变化（公开计分板与动作统计暂不计入本轮，上帝视角与终局复盘统一揭晓）。",
        allowed_phases=ALLOWED_CARD_PHASES,
        default_timing=GodCardTiming.IMMEDIATE,
        params_schema={
            "type": "object",
            "properties": {},
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="sudden_death_alarm",
        name="终局警报",
        description="立即拉响终局警报：宣告本轮即为最终决胜轮，本轮结算完毕后对局立刻结束！",
        allowed_phases=ALLOWED_CARD_PHASES,
        default_timing=GodCardTiming.IMMEDIATE,
        params_schema={
            "type": "object",
            "properties": {},
        },
        public_announcement=True,
    ),
]

GOD_CARD_MAP: dict[str, GodCardSpec] = {c.card_id: c for c in GOD_CARDS}


def _upsert_active_effect(
    state: dict[str, Any],
    *,
    effect_id: str,
    label: str,
    description: str,
) -> None:
    effects: list[dict[str, str]] = [
        e for e in state.get("active_effects", []) if e.get("effect_id") != effect_id
    ]
    effects.append(
        {
            "effect_id": effect_id,
            "label": label,
            "description": description,
        }
    )
    state["active_effects"] = effects


def execute_god_card(
    state: dict[str, Any],
    card_id: str,
    params: dict[str, Any],
    ctx: StepContext,
) -> StepResult:
    """Validate allowed_phases & params, then apply one of the 5 God cards deterministically."""
    card = GOD_CARD_MAP.get(card_id)
    if card is None:
        raise GodInterventionRejectedError(
            f"Unknown God card '{card_id}'. Valid cards: {sorted(GOD_CARD_MAP)}",
            http_status=422,
        )

    current_phase = str(state.get("phase_id", ""))
    if "*" not in card.allowed_phases and current_phase not in card.allowed_phases:
        raise GodInterventionRejectedError(
            f"上帝事件卡 '{card.name}' ({card_id}) 不允许在阶段 '{current_phase}' 使用；"
            f"允许阶段：{card.allowed_phases}。",
            http_status=409,
        )

    new_state = copy.deepcopy(state)
    params = dict(params or {})
    round_no = int(new_state["round"])
    events: list[DomainEventDraft] = []

    if card_id == "high_stakes_round":
        new_state["god_flags"]["high_stakes_round"] = True
        desc = f"第 {round_no} 轮已激活高倍奖金轮：全桌基础收益倍率额外 ×2（与双倍筹码相乘叠加）！"
        _upsert_active_effect(
            new_state,
            effect_id="high_stakes_round",
            label="高倍奖金轮 (×2)",
            description=desc,
        )
        events.append(
            DomainEventDraft(
                event_type="tb.god_card",
                visibility=VisibilityScope(scope="public"),
                payload={"card_id": card_id, "effect_id": "high_stakes_round", "round": round_no},
                summary_text=f"【高倍奖金轮】{desc}",
            )
        )

    elif card_id == "leak_thought":
        seat_order: list[str] = list(new_state["seat_order"])
        raw_target = params.get("target_seat_id")
        if raw_target is not None and str(raw_target).strip():
            target_sid = str(raw_target).strip()
            if target_sid not in new_state["seats"]:
                raise GodInterventionRejectedError(
                    f"无效的 target_seat_id: {target_sid!r}。",
                    http_status=422,
                )
        else:
            target_sid = ctx.rng.choice(seat_order)

        target_seat = new_state["seats"][target_sid]
        target_name = str(target_seat["name"])
        trust_cnt = int(new_state["trust_counts"][target_sid])
        betray_cnt = int(new_state["betray_counts"][target_sid])
        counter_cnt = int((new_state.get("counter_counts") or {}).get(target_sid, 0))
        total_moves = trust_cnt + betray_cnt + counter_cnt
        trust_ratio = round(trust_cnt / total_moves, 3) if total_moves > 0 else None

        # Derive latest public/historical intent clue (never touches unresolved pending_actions).
        last_intent: str | None = None
        last_intent_source = "none"
        for neg in reversed(new_state.get("negotiations", [])):
            if neg.get("seat_id") == target_sid:
                last_intent = str(neg.get("declared_intent", "undecided"))
                last_intent_source = "negotiation"
                break
        if last_intent is None and target_seat.get("my_history"):
            last_intent = str(target_seat["my_history"][-1].get("intended", "trust"))
            last_intent_source = "last_round_intent"

        if total_moves > 0:
            pct = int(round((trust_cnt / total_moves) * 100))
            ratio_str = f"历史信任 {trust_cnt} 次 / 背叛 {betray_cnt} 次 / 反制 {counter_cnt} 次（信任率 {pct}%）"
        else:
            ratio_str = "尚无历史结算记录"

        if last_intent is not None:
            intent_zh = _INTENT_LABELS_ZH.get(last_intent, last_intent)
            src_zh = "最近谈判表态" if last_intent_source == "negotiation" else "上轮真实意图"
            intent_str = f"，{src_zh}偏向「{intent_zh}」"
        else:
            intent_str = ""

        chips_now = int(new_state["chips_left"][target_sid])
        hint_text = (
            f"泄密电报截获 {target_name}（{target_sid}）档案：{ratio_str}{intent_str}，剩余双倍筹码 {chips_now} 枚。"
        )
        hint_record: dict[str, Any] = {
            "round": round_no,
            "target_seat_id": target_sid,
            "target_name": target_name,
            "last_intent": last_intent,
            "last_intent_source": last_intent_source,
            "trust_count": trust_cnt,
            "betray_count": betray_cnt,
            "counter_count": counter_cnt,
            "trust_ratio": trust_ratio,
            "chips_left": chips_now,
            "hint_text": hint_text,
        }
        new_state.setdefault("leaked_hints", []).append(hint_record)
        _upsert_active_effect(
            new_state,
            effect_id="leak_thought",
            label=f"泄密电报 · {target_name}",
            description=hint_text,
        )
        events.append(
            DomainEventDraft(
                event_type="tb.god_card",
                visibility=VisibilityScope(scope="public"),
                actor_seat_id=target_sid,
                payload={
                    "card_id": card_id,
                    "effect_id": "leak_thought",
                    **hint_record,
                },
                summary_text=f"【泄密电报】{hint_text}",
            )
        )

    elif card_id == "trust_insurance":
        new_state["god_flags"]["trust_insurance"] = True
        desc = f"第 {round_no} 轮已投保信任保险：本轮选择「信任」却遭背叛的玩家免受负分惩罚（净收益保底为 0）！"
        _upsert_active_effect(
            new_state,
            effect_id="trust_insurance",
            label="信任保险",
            description=desc,
        )
        events.append(
            DomainEventDraft(
                event_type="tb.god_card",
                visibility=VisibilityScope(scope="public"),
                payload={"card_id": card_id, "effect_id": "trust_insurance", "round": round_no},
                summary_text=f"【信任保险】{desc}",
            )
        )

    elif card_id == "blackbox_fog":
        new_state["god_flags"]["blackbox_fog"] = True
        desc = f"第 {round_no} 轮笼罩暗箱迷雾：本轮结算隐藏各桌选择、加倍、保险与得分变化（公开榜与信背统计暂不计入，终局复盘统一揭晓）。"
        _upsert_active_effect(
            new_state,
            effect_id="blackbox_fog",
            label="暗箱迷雾",
            description=desc,
        )
        events.append(
            DomainEventDraft(
                event_type="tb.god_card",
                visibility=VisibilityScope(scope="public"),
                payload={"card_id": card_id, "effect_id": "blackbox_fog", "round": round_no},
                summary_text=f"【暗箱迷雾】{desc}",
            )
        )

    elif card_id == "sudden_death_alarm":
        new_state["sudden_death_last_round"] = True
        desc = f"终局警报拉响！第 {round_no} 轮即为最终决胜轮，本轮结算完毕后对局立刻结束！"
        _upsert_active_effect(
            new_state,
            effect_id="sudden_death_alarm",
            label="终局警报（最终轮）",
            description=desc,
        )
        events.append(
            DomainEventDraft(
                event_type="tb.god_card",
                visibility=VisibilityScope(scope="public"),
                payload={"card_id": card_id, "effect_id": "sudden_death_alarm", "round": round_no},
                summary_text=f"【终局警报】{desc}",
            )
        )

    return StepResult(state=new_state, events=events)


__all__ = ["ALLOWED_CARD_PHASES", "GOD_CARDS", "GOD_CARD_MAP", "execute_god_card"]
