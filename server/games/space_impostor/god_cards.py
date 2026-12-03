"""5 God Intervention Event Cards with strict allowed_phases validation for space_impostor."""

from __future__ import annotations

import copy
from typing import Any

from server.core.errors import GodInterventionRejectedError
from server.core.models import (
    DomainEventDraft,
    GodCardSpec,
    GodCardTiming,
    PhaseTransition,
    VisibilityScope,
)
from server.core.plugin_api import StepContext, StepResult
from server.games.space_impostor.map_graph import get_room_name

GOD_CARDS: list[GodCardSpec] = [
    GodCardSpec(
        card_id="blackout_surge",
        name="宇宙磁暴断电",
        description="强制全船进入临时关灯断电状态（不消耗内鬼破坏冷却），好人致盲仅见黑影、监控雪花干扰。",
        allowed_phases=["action_phase"],
        default_timing=GodCardTiming.NEXT_TURN_BOUNDARY,
        params_schema={
            "type": "object",
            "properties": {
                "duration_rounds": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 3,
                    "default": 1,
                    "description": "磁暴持续行动回合数（默认 1 回合）。",
                }
            },
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="truth_serum",
        name="真话药水",
        description="向指定存活座位注入强制坦白提示约束，并在上帝大屏高亮标出受影响玩家。",
        allowed_phases=[
            "action_phase",
            "meeting_briefing",
            "meeting_speak_r1",
            "meeting_speak_r2",
        ],
        default_timing=GodCardTiming.NEXT_TURN_BOUNDARY,
        params_schema={
            "type": "object",
            "required": ["target_seat_id"],
            "properties": {
                "target_seat_id": {
                    "type": "string",
                    "description": "目标存活座位 ID（如 seat_1）。",
                },
                "question_prompt": {
                    "type": "string",
                    "description": "可选强制回答问题或约束提示。",
                },
            },
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="wormhole_swap",
        name="虫洞随机互换",
        description="互换 2 名随机（或指定）存活玩家所在房间并广播空间扭曲警报，打乱抱团与不在场证明。",
        allowed_phases=["action_phase"],
        default_timing=GodCardTiming.NEXT_TURN_BOUNDARY,
        params_schema={
            "type": "object",
            "properties": {
                "seat_a": {
                    "type": "string",
                    "description": "可选：指定第 1 位存活玩家 seat_id。",
                },
                "seat_b": {
                    "type": "string",
                    "description": "可选：指定第 2 位存活玩家 seat_id。",
                },
            },
        },
        public_announcement=True,
    ),
    GodCardSpec(
        card_id="anonymous_tip",
        name="黑匣子匿名线索",
        description="向全船或指定单个座位投放真假自选的黑匣子匿名情报，人为制造信息差。",
        allowed_phases=["*"],
        default_timing=GodCardTiming.IMMEDIATE,
        params_schema={
            "type": "object",
            "required": ["message"],
            "properties": {
                "audience": {
                    "type": "string",
                    "default": "all",
                    "description": "'all' 表示全船广播，或填写单个 seat_id 秘密私发。",
                },
                "message": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 200,
                    "description": "黑匣子情报内容。",
                },
            },
        },
        public_announcement=False,
    ),
    GodCardSpec(
        card_id="force_meeting",
        name="上帝紧急拉铃",
        description="强制召开全船圆桌会议（不消耗任何玩家的紧急会议按钮次数）。",
        allowed_phases=["action_phase"],
        default_timing=GodCardTiming.NEXT_PHASE_BOUNDARY,
        params_schema={
            "type": "object",
            "properties": {
                "announcement": {
                    "type": "string",
                    "default": "舰桥警报骤响——上帝强制召开全船紧急圆桌会议！",
                    "description": "全船播报的紧急召集公告。",
                }
            },
        },
        public_announcement=True,
    ),
]

GOD_CARD_MAP: dict[str, GodCardSpec] = {c.card_id: c for c in GOD_CARDS}


def is_phase_allowed(card: GodCardSpec, phase_id: str) -> bool:
    if "*" in card.allowed_phases:
        return True
    return phase_id in card.allowed_phases


def execute_god_card(
    state: dict[str, Any],
    card_id: str,
    params: dict[str, Any],
    ctx: StepContext,
) -> StepResult:
    """Validate allowed_phases & params, then apply the God intervention deterministically."""
    card = GOD_CARD_MAP.get(card_id)
    if card is None:
        raise GodInterventionRejectedError(
            f"Unknown God card '{card_id}'. Available: {sorted(GOD_CARD_MAP)}",
            http_status=422,
        )

    current_phase = str(state.get("phase_id", ""))
    if not is_phase_allowed(card, current_phase):
        raise GodInterventionRejectedError(
            f"上帝事件卡 '{card.name}' ({card_id}) 不允许在阶段 '{current_phase}' 执行；"
            f"允许阶段：{card.allowed_phases}。",
            http_status=409,
        )

    new_state = copy.deepcopy(state)
    params = dict(params or {})
    events: list[DomainEventDraft] = []
    next_phase: PhaseTransition | None = None

    if card_id == "blackout_surge":
        active_sab = new_state.get("active_sabotage")
        if active_sab is not None and active_sab.get("type") == "reactor_meltdown":
            raise GodInterventionRejectedError(
                "当前已存在反应堆熔毁危机，无法使用宇宙磁暴断电覆盖反应堆破坏。",
                http_status=409,
            )
        raw_duration = params.get("duration_rounds", 1)
        try:
            duration = int(raw_duration)
        except (TypeError, ValueError) as exc:
            raise GodInterventionRejectedError(
                "duration_rounds 必须为 1~3 的整数。", http_status=422
            ) from exc
        if duration < 1 or duration > 3:
            raise GodInterventionRejectedError(
                "duration_rounds 必须在 1~3 之间。", http_status=422
            )

        new_state["active_sabotage"] = {
            "type": "lights_out",
            "god_surge": True,
            "remaining_rounds": duration,
        }
        effect_text = f"⚡ 宇宙磁暴断电生效（持续 {duration} 回合，好人视野致盲）"
        _append_god_effect(new_state, effect_text)
        events.append(
            DomainEventDraft(
                event_type="game.god_blackout_surge",
                visibility=VisibilityScope(scope="public"),
                payload={"card_id": card_id, "duration_rounds": duration},
                summary_text=effect_text,
            )
        )

    elif card_id == "truth_serum":
        target_seat_id = params.get("target_seat_id")
        if not isinstance(target_seat_id, str) or target_seat_id not in new_state["seats"]:
            raise GodInterventionRejectedError(
                f"无效的 target_seat_id: {target_seat_id!r}。", http_status=422
            )
        target_seat = new_state["seats"][target_seat_id]
        if not target_seat["alive"]:
            raise GodInterventionRejectedError(
                f"目标座位 '{target_seat_id}' 已阵亡，无法注射真话药水。", http_status=409
            )
        question_prompt = str(params.get("question_prompt") or "").strip()
        prompt_text = (
            f"【上帝真话药水约束】{question_prompt}"
            if question_prompt
            else "【上帝真话药水约束】你下一次公开发言必须如实说出上一回合所在房间与真实行踪，不得隐瞒或捏造位置！"
        )
        target_seat["truth_serum_prompt"] = prompt_text
        effect_text = f"🧪 真话药水已注入 {target_seat['name']}（{target_seat_id}）体内"
        _append_god_effect(new_state, effect_text)

        events.append(
            DomainEventDraft(
                event_type="game.god_truth_serum",
                visibility=VisibilityScope(scope="seats", seat_ids=[target_seat_id]),
                actor_seat_id=target_seat_id,
                payload={
                    "card_id": card_id,
                    "target_seat_id": target_seat_id,
                    "prompt": prompt_text,
                },
                summary_text=prompt_text,
            )
        )
        events.append(
            DomainEventDraft(
                event_type="game.god_truth_serum_notice",
                visibility=VisibilityScope(scope="god_only"),
                actor_seat_id=target_seat_id,
                payload={
                    "card_id": card_id,
                    "target_seat_id": target_seat_id,
                    "prompt": prompt_text,
                },
                summary_text=effect_text,
            )
        )

    elif card_id == "wormhole_swap":
        alive_ids = [
            sid for sid in new_state["seat_order"] if new_state["seats"][sid]["alive"]
        ]
        if len(alive_ids) < 2:
            raise GodInterventionRejectedError(
                "存活玩家不足 2 人，无法发动虫洞互换。", http_status=409
            )

        seat_a = params.get("seat_a")
        seat_b = params.get("seat_b")
        if seat_a is not None and seat_a not in alive_ids:
            raise GodInterventionRejectedError(
                f"seat_a '{seat_a}' 不存在或已阵亡。", http_status=422
            )
        if seat_b is not None and seat_b not in alive_ids:
            raise GodInterventionRejectedError(
                f"seat_b '{seat_b}' 不存在或已阵亡。", http_status=422
            )
        if seat_a is not None and seat_b is not None:
            if seat_a == seat_b:
                raise GodInterventionRejectedError(
                    "seat_a 与 seat_b 不能是同一座位。", http_status=422
                )
            chosen_a, chosen_b = seat_a, seat_b
        elif seat_a is not None:
            others = [s for s in alive_ids if s != seat_a]
            diff_room = [
                s
                for s in others
                if new_state["seats"][s]["room"] != new_state["seats"][seat_a]["room"]
            ]
            pool = diff_room or others
            chosen_a = seat_a
            chosen_b = ctx.rng.choice(pool)
        elif seat_b is not None:
            others = [s for s in alive_ids if s != seat_b]
            diff_room = [
                s
                for s in others
                if new_state["seats"][s]["room"] != new_state["seats"][seat_b]["room"]
            ]
            pool = diff_room or others
            chosen_a = ctx.rng.choice(pool)
            chosen_b = seat_b
        else:
            # Prefer a pair in different rooms when possible for dramatic disruption.
            distinct_pairs = [
                (alive_ids[i], alive_ids[j])
                for i in range(len(alive_ids))
                for j in range(i + 1, len(alive_ids))
                if new_state["seats"][alive_ids[i]]["room"]
                != new_state["seats"][alive_ids[j]]["room"]
            ]
            if distinct_pairs:
                chosen_a, chosen_b = ctx.rng.choice(distinct_pairs)
            else:
                chosen_a, chosen_b = ctx.rng.sample(alive_ids, 2)

        room_a = new_state["seats"][chosen_a]["room"]
        room_b = new_state["seats"][chosen_b]["room"]
        new_state["seats"][chosen_a]["prev_room"] = room_a
        new_state["seats"][chosen_b]["prev_room"] = room_b
        new_state["seats"][chosen_a]["room"] = room_b
        new_state["seats"][chosen_b]["room"] = room_a

        clue_a = {
            "type": "wormhole_swapped",
            "room": room_b,
            "from_room": room_a,
            "to_room": room_b,
            "actor_seat_id": None,
            "target_seat_id": None,
            "blinded": False,
            "text": f"一阵时空扭曲！你被虫洞从 {get_room_name(room_a)} 瞬间传送至 {get_room_name(room_b)}。",
        }
        clue_b = {
            "type": "wormhole_swapped",
            "room": room_a,
            "from_room": room_b,
            "to_room": room_a,
            "actor_seat_id": None,
            "target_seat_id": None,
            "blinded": False,
            "text": f"一阵时空扭曲！你被虫洞从 {get_room_name(room_b)} 瞬间传送至 {get_room_name(room_a)}。",
        }
        new_state["seats"][chosen_a].setdefault("last_round_clues", []).append(clue_a)
        new_state["seats"][chosen_b].setdefault("last_round_clues", []).append(clue_b)

        effect_text = "🌀 飞船侦测到虫洞空间扭曲，两名存活船员的位置发生了互换！"
        _append_god_effect(new_state, effect_text)

        events.append(
            DomainEventDraft(
                event_type="game.god_wormhole_swap",
                visibility=VisibilityScope(scope="public"),
                payload={"card_id": card_id},
                summary_text=effect_text,
            )
        )
        events.append(
            DomainEventDraft(
                event_type="game.wormhole_teleported",
                visibility=VisibilityScope(scope="seats", seat_ids=[chosen_a]),
                actor_seat_id=chosen_a,
                payload={"from_room": room_a, "to_room": room_b},
                summary_text=clue_a["text"],
            )
        )
        events.append(
            DomainEventDraft(
                event_type="game.wormhole_teleported",
                visibility=VisibilityScope(scope="seats", seat_ids=[chosen_b]),
                actor_seat_id=chosen_b,
                payload={"from_room": room_b, "to_room": room_a},
                summary_text=clue_b["text"],
            )
        )
        events.append(
            DomainEventDraft(
                event_type="game.god_wormhole_swap_detail",
                visibility=VisibilityScope(scope="god_only"),
                payload={
                    "card_id": card_id,
                    "seat_a": chosen_a,
                    "seat_b": chosen_b,
                    "room_a_before": room_a,
                    "room_b_before": room_b,
                },
                summary_text=(
                    f"虫洞互换明细：{new_state['seats'][chosen_a]['name']}({room_a}→{room_b}) "
                    f"↔ {new_state['seats'][chosen_b]['name']}({room_b}→{room_a})"
                ),
            )
        )

    elif card_id == "anonymous_tip":
        message = str(params.get("message") or "").strip()
        if not message:
            raise GodInterventionRejectedError(
                "anonymous_tip 的 message 参数不能为空。", http_status=422
            )
        if len(message) > 200:
            message = message[:199] + "…"
        audience = str(params.get("audience") or "all").strip()
        if audience == "all":
            for sid in new_state["seat_order"]:
                if new_state["seats"][sid]["alive"]:
                    new_state["seats"][sid].setdefault("anonymous_tips", []).append(message)
            effect_text = f"📡 黑匣子全船匿名情报：{message}"
            _append_god_effect(new_state, effect_text)
            events.append(
                DomainEventDraft(
                    event_type="game.god_anonymous_tip",
                    visibility=VisibilityScope(scope="public"),
                    payload={"card_id": card_id, "audience": "all", "message": message},
                    summary_text=effect_text,
                )
            )
        else:
            if audience not in new_state["seats"]:
                raise GodInterventionRejectedError(
                    f"anonymous_tip 的 audience '{audience}' 不是有效座位 ID。",
                    http_status=422,
                )
            new_state["seats"][audience].setdefault("anonymous_tips", []).append(message)
            events.append(
                DomainEventDraft(
                    event_type="game.god_anonymous_tip",
                    visibility=VisibilityScope(scope="seats", seat_ids=[audience]),
                    actor_seat_id=audience,
                    payload={"card_id": card_id, "audience": audience, "message": message},
                    summary_text=f"📡 黑匣子私密匿名情报：{message}",
                )
            )

    elif card_id == "force_meeting":
        announcement = str(
            params.get("announcement") or "舰桥警报骤响——上帝强制召开全船紧急圆桌会议！"
        ).strip()
        new_state["active_sabotage"] = None
        new_state["meeting_trigger"] = {
            "trigger_type": "call_meeting",
            "caller_seat_id": "god",
            "body_room": None,
            "body_victim_seat_id": None,
            "co_reporters": [],
            "announcement": announcement,
            "is_god_forced": True,
        }
        new_state["phase_id"] = "meeting_briefing"
        new_state["phase_label"] = "紧急会议通报"
        effect_text = f"🔔 {announcement}"
        _append_god_effect(new_state, effect_text)
        events.append(
            DomainEventDraft(
                event_type="game.god_force_meeting",
                visibility=VisibilityScope(scope="public"),
                payload={"card_id": card_id, "announcement": announcement},
                summary_text=effect_text,
            )
        )
        next_phase = PhaseTransition(
            round_no=int(new_state["round_no"]),
            phase_id="meeting_briefing",
            phase_label="紧急会议通报",
        )

    return StepResult(state=new_state, events=events, next_phase=next_phase)


def _append_god_effect(state: dict[str, Any], text: str) -> None:
    effects: list[str] = state.setdefault("god_active_effects", [])
    effects.append(text)
    if len(effects) > 8:
        del effects[:-8]
