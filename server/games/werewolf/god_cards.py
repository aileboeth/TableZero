"""5 God Intervention Event Cards for《狼人杀：暗夜圆桌》(`werewolf`)."""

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
from server.games.werewolf.roles import ROLE_REGISTRY

ACTIVE_MATCH_PHASES: list[str] = [
    "night_wolf_discuss",
    "night_wolf_kill",
    "night_guard",
    "night_seer",
    "night_witch",
    "sheriff_signup",
    "sheriff_speech",
    "sheriff_pk_speech",
    "sheriff_vote",
    "sheriff_pk_vote",
    "hunter_shoot",
    "sheriff_handover",
    "last_words",
    "day_speech",
    "day_pk_speech",
    "day_vote",
    "day_pk_vote",
]

GOD_CARDS: list[GodCardSpec] = [
    GodCardSpec(
        card_id="blood_moon",
        name="血月降临",
        description="暗红血月笼罩村庄：本夜（或下一夜）守卫守护与女巫解药全部失效，狼刀无法被救护抵挡。",
        allowed_phases=ACTIVE_MATCH_PHASES,
        default_timing=GodCardTiming.IMMEDIATE,
        params_schema={
            "type": "object",
            "properties": {},
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="truth_serum",
        name="真言圣水",
        description="向指定（或随机）存活玩家赐下真言圣水，强制其下一次公开发言坦白真实视角与投票意向。",
        allowed_phases=ACTIVE_MATCH_PHASES,
        default_timing=GodCardTiming.IMMEDIATE,
        params_schema={
            "type": "object",
            "properties": {
                "target_seat_id": {
                    "type": "string",
                    "description": "目标存活座位 ID（如 seat_1）；留空则随机指定一名存活玩家。",
                },
                "question_prompt": {
                    "type": "string",
                    "description": "可选自定义真言拷问内容。",
                },
            },
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="mist_vote",
        name="迷雾匿票",
        description="浓雾遮蔽圆桌：下一次白天放逐投票启用匿名计票，仅公布总票数结果，对玩家隐藏具体票向。",
        allowed_phases=ACTIVE_MATCH_PHASES,
        default_timing=GodCardTiming.IMMEDIATE,
        params_schema={
            "type": "object",
            "properties": {},
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="guardian_miracle",
        name="神圣庇护",
        description="神圣结界降临：本夜（或下一夜）全员免除一切夜间死亡（狼刀与毒药均被抵消，必为平安夜）。",
        allowed_phases=ACTIVE_MATCH_PHASES,
        default_timing=GodCardTiming.IMMEDIATE,
        params_schema={
            "type": "object",
            "properties": {},
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="full_moon_omen",
        name="满月神谕",
        description="满月神谕降世：向全场公布当前在世玩家中存活的神职（预/女/猎/守/白）总人数线索。",
        allowed_phases=ACTIVE_MATCH_PHASES,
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
    """Validate and apply one of the 5 Werewolf God cards deterministically."""
    card = GOD_CARD_MAP.get(card_id)
    if card is None:
        raise GodInterventionRejectedError(
            f"Unknown God card '{card_id}'. Valid cards: {sorted(GOD_CARD_MAP)}",
            http_status=422,
        )

    current_phase = str(state.get("phase_id", ""))
    if "*" not in card.allowed_phases and current_phase not in card.allowed_phases:
        raise GodInterventionRejectedError(
            f"上帝卡 '{card.name}' ({card_id}) 不允许在阶段 '{current_phase}' 使用。",
            http_status=409,
        )

    new_state = copy.deepcopy(state)
    params = dict(params or {})
    events: list[DomainEventDraft] = []

    if card_id == "blood_moon":
        # Blood moon cancels guardian_miracle if previously set
        new_state["god_flags"]["blood_moon"] = True
        new_state["god_flags"]["guardian_miracle"] = False
        new_state["active_effects"] = [
            e for e in new_state.get("active_effects", []) if e.get("effect_id") != "guardian_miracle"
        ]
        desc = "本夜守卫守护与女巫解药全部失效，狼刀不可被救护。"
        _upsert_active_effect(
            new_state,
            effect_id="blood_moon",
            label="血月降临",
            description=desc,
        )
        events.append(
            DomainEventDraft(
                event_type="werewolf.god_card",
                visibility=VisibilityScope(scope="public"),
                payload={"card_id": card_id, "effect_id": "blood_moon"},
                summary_text=f"【血月降临】{desc}",
            )
        )

    elif card_id == "guardian_miracle":
        new_state["god_flags"]["guardian_miracle"] = True
        new_state["god_flags"]["blood_moon"] = False
        new_state["active_effects"] = [
            e for e in new_state.get("active_effects", []) if e.get("effect_id") != "blood_moon"
        ]
        desc = "神圣结界庇护全村：下次黎明结算免除一切夜间死亡（强制平安夜）。"
        _upsert_active_effect(
            new_state,
            effect_id="guardian_miracle",
            label="神圣庇护",
            description=desc,
        )
        events.append(
            DomainEventDraft(
                event_type="werewolf.god_card",
                visibility=VisibilityScope(scope="public"),
                payload={"card_id": card_id, "effect_id": "guardian_miracle"},
                summary_text=f"【神圣庇护】{desc}",
            )
        )

    elif card_id == "mist_vote":
        new_state["god_flags"]["mist_vote"] = True
        desc = "下次白天放逐投票将采用迷雾匿名计票，隐藏各座位的具体投票对象。"
        _upsert_active_effect(
            new_state,
            effect_id="mist_vote",
            label="迷雾匿票",
            description=desc,
        )
        events.append(
            DomainEventDraft(
                event_type="werewolf.god_card",
                visibility=VisibilityScope(scope="public"),
                payload={"card_id": card_id, "effect_id": "mist_vote"},
                summary_text=f"【迷雾匿票】{desc}",
            )
        )

    elif card_id == "truth_serum":
        alive_ids = [sid for sid in new_state["seat_order"] if new_state["seats"][sid]["alive"]]
        if not alive_ids:
            raise GodInterventionRejectedError("当前无存活玩家可施加真言圣水。", http_status=409)

        target_sid = params.get("target_seat_id")
        if target_sid is not None and str(target_sid).strip():
            target_sid = str(target_sid).strip()
            if target_sid not in new_state["seats"]:
                raise GodInterventionRejectedError(
                    f"无效的 target_seat_id: {target_sid!r}。",
                    http_status=422,
                )
            if not new_state["seats"][target_sid]["alive"]:
                raise GodInterventionRejectedError(
                    f"目标座位 '{target_sid}' 已出局，无法施加真言圣水。",
                    http_status=409,
                )
        else:
            target_sid = ctx.rng.choice(alive_ids)

        target_seat = new_state["seats"][target_sid]
        custom_q = str(params.get("question_prompt") or "").strip()
        prompt_text = (
            f"【真言圣水强制约束】{custom_q}"
            if custom_q
            else "【真言圣水强制约束】你下一次公开发言必须坦诚表明自己真实的怀疑对象与心路历程，不得划水敷衍！"
        )
        target_seat["truth_serum_prompt"] = prompt_text
        desc = f"{target_seat['name']}({target_sid}) 已饮下真言圣水，下次发言须坦诚表态。"
        _upsert_active_effect(
            new_state,
            effect_id="truth_serum",
            label=f"真言圣水 · {target_seat['name']}",
            description=desc,
        )
        events.append(
            DomainEventDraft(
                event_type="werewolf.god_card",
                visibility=VisibilityScope(scope="public"),
                actor_seat_id=target_sid,
                payload={
                    "card_id": card_id,
                    "effect_id": "truth_serum",
                    "target_seat_id": target_sid,
                },
                summary_text=f"【真言圣水】{desc}",
            )
        )

    elif card_id == "full_moon_omen":
        alive_god_count = sum(
            1
            for sid in new_state["seat_order"]
            if new_state["seats"][sid]["alive"]
            and ROLE_REGISTRY[new_state["seats"][sid]["role"]].category == "god"
        )
        desc = f"满月神谕揭示：当前场上存活玩家中共有 {alive_god_count} 名神职在世。"
        _upsert_active_effect(
            new_state,
            effect_id="full_moon_omen",
            label=f"满月神谕（存神 {alive_god_count}）",
            description=desc,
        )
        events.append(
            DomainEventDraft(
                event_type="werewolf.god_card",
                visibility=VisibilityScope(scope="public"),
                payload={
                    "card_id": card_id,
                    "effect_id": "full_moon_omen",
                    "alive_god_count": alive_god_count,
                },
                summary_text=f"【满月神谕】{desc}",
            )
        )

    return StepResult(state=new_state, events=events)


__all__ = ["ACTIVE_MATCH_PHASES", "GOD_CARDS", "GOD_CARD_MAP", "execute_god_card"]
