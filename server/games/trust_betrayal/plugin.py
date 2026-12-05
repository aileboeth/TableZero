"""Complete GamePlugin implementation for《信任与背叛》(`trust_betrayal`).

Implements:
- 2~6 player 3-way psychological mind-game (`trust` / `betray` / `counter`) with Berger round-robin pairing & odd-seat BYE (+5)
- Exact 3x3 payoff matrix (+10/+10, +20/-10, -5/-5, counter vs betray +15/-15, trust vs counter +15/-15, counter vs counter -5/-5)
- Double-stake chips (×2 / ×4 / ×8 with God card; scales both positive and negative deltas)
- No pass threshold: negative scores allowed, highest score wins (ties share co-victory)
- Deterministic `fixed` vs `fog_horizon` end condition via `StepContext.rng`
- Optional independent Signal Noise (trust<->betray, counter->trust) with strict private `tb.noise_notice` isolation
- `negotiate` (SEQUENTIAL, PUBLIC) -> `choose` (SIMULTANEOUS, HIDDEN) -> `resolve_round` (SYSTEM_AUTO)
  -> `post_game_chat` (SEQUENTIAL) -> `game_over`
- 5 God Event Cards (`high_stakes_round`, `leak_thought`, `trust_insurance`, `blackbox_fog`, `sudden_death_alarm`)
"""

from __future__ import annotations

import copy
from typing import Any

from pydantic import ValidationError

from server.core.errors import ErrorCode
from server.core.models import (
    ActionInput,
    ActionSpec,
    DomainEventDraft,
    GameOutcome,
    PendingVisibility,
    PhaseTransition,
    TimeoutBehavior,
    TurnMode,
    TurnPolicy,
    ValidationResult,
    ViewProjection,
    VisibilityScope,
)
from server.core.plugin_api import GameManifest, StepContext, StepResult
from server.games.trust_betrayal.god_cards import GOD_CARDS, execute_god_card
from server.games.trust_betrayal.prompts import (
    render_private_brief as _render_private_brief,
    render_rules_prompt as _render_rules_prompt,
)
from server.games.trust_betrayal.schema import (
    BYE_ROUND_POINTS,
    CommitChoicePayload,
    FACTIONS_META,
    MAX_NEGOTIATE_CHARS,
    MAX_POST_GAME_CHARS,
    MENTAL_MODEL_SCHEMA,
    NegotiateSpeakPayload,
    PAYOFF_MATRIX,
    PAYOFF_MATRIX_SUMMARY,
    PostGameCommentPayload,
    build_config_json_schema,
    build_manifest_presets,
    normalize_config,
    truncate_text,
)

PHASE_LABELS: dict[str, str] = {
    "negotiate": "战前谈判",
    "choose": "密室抉择",
    "resolve_round": "回合结算",
    "post_game_chat": "赛后复盘茶话会",
    "game_over": "终局结算",
}

_CHOICE_ZH: dict[str, str] = {
    "trust": "信任",
    "betray": "背叛",
    "counter": "反制",
    "undecided": "未定",
}

_NOISE_FLIP_MAP: dict[str, str] = {
    "trust": "betray",
    "betray": "trust",
    "counter": "trust",
}

DEFAULT_AVATAR_COLORS: tuple[str, ...] = (
    "#3B82F6",
    "#E5484D",
    "#10B981",
    "#F59E0B",
    "#8B5CF6",
    "#EC4899",
)


def compute_round_pairs(
    seat_order: list[str],
    round_no: int,
) -> tuple[list[list[str]], str | None]:
    """Deterministically pair seats using Berger circle rotation for 2..6 players.

    - 2 seats: always `[[seat_order[0], seat_order[1]]]`, `bye_seat = None`.
    - 3..6 seats: Berger circle rotation; odd seat counts rotate 1 `bye_seat` per round.
    """
    n = len(seat_order)
    if n < 2:
        return [], seat_order[0] if n == 1 else None
    if n == 2:
        return [[seat_order[0], seat_order[1]]], None

    order_index = {sid: idx for idx, sid in enumerate(seat_order)}
    if n % 2 == 1:
        ring: list[str | None] = [None, *seat_order]
    else:
        ring = list(seat_order)

    m = len(ring)
    k = (max(1, round_no) - 1) % (m - 1)
    tail = ring[1:]
    rotated_tail = tail[-k:] + tail[:-k] if k > 0 else list(tail)
    arranged = [ring[0], *rotated_tail]

    pairs: list[list[str]] = []
    bye_seat: str | None = None
    for i in range(m // 2):
        left = arranged[i]
        right = arranged[m - 1 - i]
        if left is None:
            bye_seat = right
        elif right is None:
            bye_seat = left
        else:
            pair = [left, right] if order_index[left] < order_index[right] else [right, left]
            pairs.append(pair)

    return pairs, bye_seat


def build_speaking_order(pairs: list[list[str]], round_no: int) -> list[str]:
    """Flatten paired seats into speaking order, alternating first speaker on odd/even rounds."""
    order: list[str] = []
    reverse_pair = (round_no % 2) == 0
    for pair in pairs:
        if reverse_pair:
            order.append(pair[1])
            order.append(pair[0])
        else:
            order.append(pair[0])
            order.append(pair[1])
    return order


class TrustBetrayalPlugin:
    """Backend GamePlugin for《信任与背叛》(`trust_betrayal`)."""

    def __init__(self) -> None:
        self._manifest = GameManifest(
            game_id="trust_betrayal",
            name="信任与背叛",
            version="1.0.0",
            description=(
                "2~6 人三元心理推理对战（信任 / 背叛 / 反制）：互信 +10/+10、单背 +20/-10、互背 -5/-5、"
                "反制抓背 +15/-15、信任反吃反制 +15/-15、双反制 -5/-5；允许负分、无及格线高分获胜，"
                "配双倍筹码加注、迷雾终局/固定轮次、可选信号噪声、多人贝格尔循环赛与 5 张上帝卡。"
            ),
            min_players=2,
            max_players=6,
            tags=["博弈论", "囚徒困境", "心理谈判", "1v1/锦标赛"],
            factions=FACTIONS_META,
            presets=build_manifest_presets(),
            config_schema=build_config_json_schema(),
            god_cards=GOD_CARDS,
            ui_bundle_id="trust_betrayal",
            supports_mental_model=True,
            mental_model_schema=MENTAL_MODEL_SCHEMA,
        )

    @property
    def manifest(self) -> GameManifest:
        return self._manifest

    # ========================================================================
    # Configuration & Prompts
    # ========================================================================

    def validate_config(self, config: dict[str, Any], seat_count: int) -> dict[str, Any]:
        return normalize_config(config, seat_count)

    def render_rules_prompt(
        self,
        config: dict[str, Any],
        seat_briefs: list[dict[str, Any]] | None = None,
    ) -> str:
        norm = dict(config or {})
        if seat_briefs and 2 <= len(seat_briefs) <= 6 and "end_mode" not in norm:
            norm = normalize_config(norm, len(seat_briefs))
        return _render_rules_prompt(norm, seat_briefs)

    def render_private_brief(self, state: dict[str, Any], seat_id: str) -> str:
        return _render_private_brief(state, seat_id)

    # ========================================================================
    # Initialization
    # ========================================================================

    def init_state(
        self,
        seats: list[dict[str, Any]],
        config: dict[str, Any],
        ctx: StepContext,
    ) -> StepResult:
        seat_count = len(seats)
        norm_cfg = self.validate_config(config, seat_count)

        seat_order: list[str] = []
        seat_states: dict[str, dict[str, Any]] = {}
        for idx, s in enumerate(seats):
            sid = str(s["seat_id"])
            seat_order.append(sid)
            seat_states[sid] = {
                "seat_id": sid,
                "name": str(s.get("display_name") or s.get("name") or sid),
                "color": str(
                    s.get("avatar_color")
                    or s.get("color")
                    or DEFAULT_AVATAR_COLORS[idx % len(DEFAULT_AVATAR_COLORS)]
                ),
                "my_history": [],
                "noise_notices": [],
            }

        init_chips = int(norm_cfg["double_stake_chips"])
        pairs_r1, bye_r1 = compute_round_pairs(seat_order, 1)
        enable_neg = bool(norm_cfg["enable_negotiation"])
        first_phase = "negotiate" if enable_neg else "choose"
        speaking_order = build_speaking_order(pairs_r1, 1) if enable_neg else []

        state: dict[str, Any] = {
            "game_id": "trust_betrayal",
            "config": norm_cfg,
            "seat_order": seat_order,
            "seats": seat_states,
            "round": 1,
            "phase_id": first_phase,
            "phase_label": PHASE_LABELS[first_phase],
            "scores": {sid: 0 for sid in seat_order},
            "chips_left": {sid: init_chips for sid in seat_order},
            "trust_counts": {sid: 0 for sid in seat_order},
            "betray_counts": {sid: 0 for sid in seat_order},
            "counter_counts": {sid: 0 for sid in seat_order},
            "trust_streaks": {sid: 0 for sid in seat_order},
            "current_pairs": pairs_r1,
            "bye_seat": bye_r1,
            "speaking_order": speaking_order,
            "speak_index": 0,
            "negotiations": [],
            "round_choices": {},
            "true_round_history": [],
            "active_effects": [],
            "leaked_hints": [],
            "god_flags": {
                "high_stakes_round": False,
                "trust_insurance": False,
                "blackbox_fog": False,
            },
            "sudden_death_last_round": False,
            "post_game_comments": [],
            "pending_outcome": None,
            "post_game_done": False,
            "outcome": None,
        }

        events: list[DomainEventDraft] = [
            DomainEventDraft(
                event_type="tb.game_initialized",
                visibility=VisibilityScope(scope="public"),
                payload={
                    "preset_id": norm_cfg["preset_id"],
                    "seat_count": seat_count,
                    "end_mode": norm_cfg["end_mode"],
                    "min_rounds": norm_cfg["min_rounds"],
                    "max_rounds": norm_cfg["max_rounds"],
                    "double_stake_chips": init_chips,
                    "enable_negotiation": enable_neg,
                    "enable_signal_noise": norm_cfg["enable_signal_noise"],
                    "noise_probability": norm_cfg["noise_probability"],
                },
                summary_text=(
                    f"《信任与背叛》开局（{seat_count} 人 · {norm_cfg['preset_id']}），"
                    f"三元暗牌（信任/背叛/反制），无及格线高分胜，每人 {init_chips} 枚双倍筹码。"
                ),
            ),
            self._make_round_started_event(state, 1, pairs_r1, bye_r1),
        ]

        return StepResult(
            state=state,
            events=events,
            next_phase=PhaseTransition(
                round_no=1,
                phase_id=first_phase,
                phase_label=PHASE_LABELS[first_phase],
            ),
        )

    # ========================================================================
    # Turn Policy, Exited Seats, Epoch Boundary
    # ========================================================================

    def get_turn_policy(self, state: dict[str, Any]) -> TurnPolicy:
        phase = state["phase_id"]

        if phase in {"resolve_round", "game_over"}:
            return TurnPolicy(
                mode=TurnMode.SYSTEM_AUTO,
                expected_seats=[],
                pending_visibility=PendingVisibility.PUBLIC,
            )

        if phase == "negotiate":
            order: list[str] = state.get("speaking_order", [])
            idx = int(state.get("speak_index", 0))
            expected = [order[idx]] if 0 <= idx < len(order) else []
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=expected,
                pending_visibility=PendingVisibility.PUBLIC,
            )

        if phase == "choose":
            active_seats = self._paired_seats(state)
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=active_seats,
                pending_visibility=PendingVisibility.HIDDEN,
            )

        if phase == "post_game_chat":
            order = state.get("speaking_order", [])
            idx = int(state.get("speak_index", 0))
            expected = [order[idx]] if 0 <= idx < len(order) else []
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=expected,
                pending_visibility=PendingVisibility.PUBLIC,
                timeout_sec=60,
                timeout_behavior=TimeoutBehavior.AUTO_FALLBACK,
            )

        return TurnPolicy(
            mode=TurnMode.SYSTEM_AUTO,
            expected_seats=[],
            pending_visibility=PendingVisibility.PUBLIC,
        )

    def get_exited_seats(self, state: dict[str, Any]) -> list[str]:
        """All seats remain active through the entire match and post-game chat."""
        return []

    def is_epoch_boundary(
        self,
        prev_phase: str,
        next_phase: str,
        state: dict[str, Any],
    ) -> bool:
        """Signal L2 Prompt Cache compaction when advancing from resolve_round into a new round."""
        return prev_phase == "resolve_round" and next_phase in {"negotiate", "choose"}

    # ========================================================================
    # Legal Actions, Validation & Safe Default Fallback
    # ========================================================================

    def get_legal_actions(self, state: dict[str, Any], seat_id: str) -> list[ActionSpec]:
        policy = self.get_turn_policy(state)
        if seat_id not in policy.expected_seats:
            return []

        phase = state["phase_id"]
        round_no = int(state["round"])

        if phase == "negotiate":
            opp_id = self._opponent_of(state, seat_id)
            opp_label = (
                f"{state['seats'][opp_id]['name']}({opp_id})"
                if opp_id and opp_id in state["seats"]
                else "对手"
            )
            return [
                ActionSpec(
                    action_type="negotiate_speak",
                    label="战前谈判发言",
                    description=(
                        f"第 {round_no} 轮面对 {opp_label} 发表战前喊话并声明公开意向"
                        "（口头表态不具系统强制力，密室抉择时仍可自由选择信任/背叛/反制）。"
                    ),
                    params_schema={
                        "type": "object",
                        "required": ["message", "declared_intent"],
                        "additionalProperties": False,
                        "properties": {
                            "message": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": MAX_NEGOTIATE_CHARS,
                                "description": f"谈判发言内容（1~{MAX_NEGOTIATE_CHARS}字）。",
                            },
                            "declared_intent": {
                                "type": "string",
                                "enum": ["trust", "betray", "counter", "undecided"],
                                "description": "公开表态意向：trust(信任) / betray(背叛) / counter(反制) / undecided(未定)。",
                            },
                        },
                    },
                    examples=[
                        {
                            "message": "这一轮我愿意先释出诚意选择信任，稳稳互信各拿 +10。",
                            "declared_intent": "trust",
                        },
                        {
                            "message": "你上轮已经动过刀了，这轮再敢偷袭我就直接反制抓包！",
                            "declared_intent": "counter",
                        },
                        {
                            "message": "我对局势还有顾虑，先听听你的态度再决定。",
                            "declared_intent": "undecided",
                        },
                        {
                            "message": "如果你准备靠反制吓唬我，我可不会惯着你。",
                            "declared_intent": "betray",
                        },
                    ],
                )
            ]

        if phase == "choose":
            chips = int(state["chips_left"][seat_id])
            opp_id = self._opponent_of(state, seat_id)
            opp_label = (
                f"{state['seats'][opp_id]['name']}({opp_id})"
                if opp_id and opp_id in state["seats"]
                else "对手"
            )
            if chips > 0:
                double_prop: dict[str, Any] = {
                    "type": "boolean",
                    "enum": [False, True],
                    "default": False,
                    "description": (
                        f"是否消耗 1 枚双倍筹码使本桌收益 ×2（当前剩余 {chips} 枚；"
                        "双方同时使用则 ×4）。"
                    ),
                }
                examples = [
                    {"choice": "trust", "use_double_stake": False},
                    {"choice": "betray", "use_double_stake": False},
                    {"choice": "counter", "use_double_stake": False},
                    {"choice": "counter", "use_double_stake": True},
                ]
            else:
                double_prop = {
                    "type": "boolean",
                    "enum": [False],
                    "default": False,
                    "description": "剩余双倍筹码为 0，本轮不可加倍，必须为 false。",
                }
                examples = [
                    {"choice": "trust", "use_double_stake": False},
                    {"choice": "betray", "use_double_stake": False},
                    {"choice": "counter", "use_double_stake": False},
                ]

            return [
                ActionSpec(
                    action_type="commit_choice",
                    label="密室抉择",
                    description=(
                        f"第 {round_no} 轮对阵 {opp_label}：秘密锁定「信任(trust)」「背叛(betray)」或「反制(counter)」，"
                        f"并决定是否使用双倍筹码（当前剩余 {chips} 枚，负分也会同步放大）。"
                    ),
                    params_schema={
                        "type": "object",
                        "required": ["choice", "use_double_stake"],
                        "additionalProperties": False,
                        "properties": {
                            "choice": {
                                "type": "string",
                                "enum": ["trust", "betray", "counter"],
                                "description": "本轮秘密选择：trust(信任) / betray(背叛) / counter(反制抓背叛)。",
                            },
                            "use_double_stake": double_prop,
                        },
                    },
                    examples=examples,
                )
            ]

        if phase == "post_game_chat":
            return [
                ActionSpec(
                    action_type="post_game_comment",
                    label="赛后复盘发言",
                    description="本局胜负与全部暗箱/噪声真相已揭晓，请发表你的赛后复盘感言。",
                    params_schema={
                        "type": "object",
                        "required": ["comment"],
                        "additionalProperties": False,
                        "properties": {
                            "comment": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": MAX_POST_GAME_CHARS,
                                "description": f"赛后感言（1~{MAX_POST_GAME_CHARS}字）。",
                            }
                        },
                    },
                    examples=[
                        {"comment": "这场信任与背叛的拉锯太精彩了，每一轮都在猜你的底牌！"}
                    ],
                )
            ]

        return []

    def validate_action(
        self,
        state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
    ) -> ValidationResult:
        if seat_id not in state["seats"]:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                reason=f"未知座位 '{seat_id}'。",
            )

        phase = state["phase_id"]

        def _schema_err(reason: str, hint: str) -> ValidationResult:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=reason,
                hint=hint,
            )

        def _move_err(reason: str, hint: str) -> ValidationResult:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                reason=reason,
                hint=hint,
            )

        if phase == "negotiate":
            if seat_id == state.get("bye_seat"):
                return _move_err("你本轮轮空，无需参与战前谈判。", "请等待下一轮配对。")
            if action.action_type != "negotiate_speak":
                return _schema_err(
                    "当前阶段须提交 action_type='negotiate_speak'。",
                    "请提交 message（1~240字）与 declared_intent（trust/betray/counter/undecided）。",
                )
            try:
                parsed_neg = NegotiateSpeakPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(
                    f"negotiate_speak 参数格式错误：{exc.errors()[0]['msg']}",
                    "请提供 1~240 字非空 message，以及 declared_intent（trust / betray / counter / undecided）。",
                )
            if not parsed_neg.message.strip():
                return _schema_err(
                    "谈判发言 message 不能为空白字符串。",
                    "请输入至少 1 个有效字符的谈判内容。",
                )
            return ValidationResult(ok=True)

        if phase == "choose":
            if seat_id == state.get("bye_seat"):
                return _move_err("你本轮轮空，无需提交秘密抉择。", "请等待下一轮配对。")
            if action.action_type != "commit_choice":
                return _schema_err(
                    "当前阶段须提交 action_type='commit_choice'。",
                    "请提交 choice（trust/betray/counter）与 use_double_stake（true/false）。",
                )
            try:
                parsed_c = CommitChoicePayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(
                    f"commit_choice 参数格式错误：{exc.errors()[0]['msg']}",
                    "choice 只能为 'trust'、'betray' 或 'counter'，use_double_stake 为布尔值。",
                )
            if parsed_c.use_double_stake and int(state["chips_left"][seat_id]) <= 0:
                return _move_err(
                    "你的双倍筹码已用完（剩余 0 枚），本轮无法使用双倍加注。",
                    "请将 use_double_stake 设为 false 后重新提交。",
                )
            return ValidationResult(ok=True)

        if phase == "post_game_chat":
            if action.action_type != "post_game_comment":
                return _schema_err(
                    "赛后复盘阶段须提交 action_type='post_game_comment'。",
                    "请提供非空 comment 字符串。",
                )
            try:
                parsed_pg = PostGameCommentPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(
                    f"post_game_comment 参数格式错误：{exc.errors()[0]['msg']}",
                    f"请提供 1~{MAX_POST_GAME_CHARS} 字的赛后感言 comment。",
                )
            if not parsed_pg.comment.strip():
                return _schema_err(
                    "赛后感言 comment 不能为空白字符串。",
                    "请输入至少 1 个有效字符的复盘感言。",
                )
            return ValidationResult(ok=True)

        return _move_err(
            f"阶段 '{phase}' 不接受玩家行动。",
            "请等待系统结算进入下一阶段。",
        )

    def default_action(self, state: dict[str, Any], seat_id: str) -> ActionInput:
        phase = state["phase_id"]
        if phase == "negotiate":
            return ActionInput(
                action_type="negotiate_speak",
                payload={
                    "message": "本轮我倾向于建立互信，共同争取更高分数。",
                    "declared_intent": "trust",
                },
            )
        if phase == "choose":
            return ActionInput(
                action_type="commit_choice",
                payload={"choice": "trust", "use_double_stake": False},
            )
        if phase == "post_game_chat":
            return ActionInput(
                action_type="post_game_comment",
                payload={"comment": "非常精彩的博弈对局，感谢各位对手！"},
            )
        return ActionInput(
            action_type="commit_choice",
            payload={"choice": "trust", "use_double_stake": False},
        )

    # ========================================================================
    # State Transitions: SEQUENTIAL / SIMULTANEOUS / SYSTEM_AUTO
    # ========================================================================

    def apply_action(
        self,
        state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
        ctx: StepContext,
    ) -> StepResult:
        """Apply sequential actions (`negotiate` and `post_game_chat`)."""
        new_state = copy.deepcopy(state)
        phase = new_state["phase_id"]
        round_no = int(new_state["round"])
        events: list[DomainEventDraft] = []

        if phase == "negotiate":
            parsed = NegotiateSpeakPayload.model_validate(action.payload)
            msg = truncate_text(parsed.message, MAX_NEGOTIATE_CHARS)
            intent = parsed.declared_intent
            pair_idx, opp_id = self._pair_info_of(new_state, seat_id)
            seat_name = new_state["seats"][seat_id]["name"]
            opp_name = (
                new_state["seats"][opp_id]["name"]
                if opp_id and opp_id in new_state["seats"]
                else ""
            )

            neg_record = {
                "round": round_no,
                "pair_idx": pair_idx,
                "seat_id": seat_id,
                "opponent_id": opp_id,
                "message": msg,
                "declared_intent": intent,
            }
            new_state["negotiations"].append(neg_record)

            events.append(
                DomainEventDraft(
                    event_type="tb.negotiate_speech",
                    visibility=VisibilityScope(scope="public"),
                    actor_seat_id=seat_id,
                    payload=dict(neg_record),
                    summary_text=(
                        f"第 {round_no} 轮谈判 · {seat_name} 对 {opp_name} "
                        f"表态【{_CHOICE_ZH[intent]}】：{msg}"
                    ),
                )
            )

            new_state["speak_index"] = int(new_state.get("speak_index", 0)) + 1
            order = new_state.get("speaking_order", [])
            if new_state["speak_index"] < len(order):
                return StepResult(
                    state=new_state,
                    events=events,
                    next_phase=PhaseTransition(
                        round_no=round_no,
                        phase_id="negotiate",
                        phase_label=PHASE_LABELS["negotiate"],
                    ),
                )

            # All speakers finished -> enter secret simultaneous `choose`
            new_state["speaking_order"] = []
            new_state["speak_index"] = 0
            new_state["phase_id"] = "choose"
            new_state["phase_label"] = PHASE_LABELS["choose"]
            return StepResult(
                state=new_state,
                events=events,
                next_phase=PhaseTransition(
                    round_no=round_no,
                    phase_id="choose",
                    phase_label=PHASE_LABELS["choose"],
                ),
            )

        if phase == "post_game_chat":
            parsed_pg = PostGameCommentPayload.model_validate(action.payload)
            comment = truncate_text(parsed_pg.comment, MAX_POST_GAME_CHARS)
            seat_name = new_state["seats"][seat_id]["name"]
            entry = {
                "seat_id": seat_id,
                "name": seat_name,
                "comment": comment,
            }
            new_state["post_game_comments"].append(entry)
            events.append(
                DomainEventDraft(
                    event_type="tb.post_game_comment",
                    visibility=VisibilityScope(scope="public"),
                    actor_seat_id=seat_id,
                    payload=dict(entry),
                    summary_text=f"【赛后复盘】{seat_name}：{comment}",
                )
            )

            new_state["speak_index"] = int(new_state.get("speak_index", 0)) + 1
            order = new_state.get("speaking_order", [])
            if new_state["speak_index"] < len(order):
                return StepResult(
                    state=new_state,
                    events=events,
                    next_phase=PhaseTransition(
                        round_no=round_no,
                        phase_id="post_game_chat",
                        phase_label=PHASE_LABELS["post_game_chat"],
                    ),
                )

            new_state["post_game_done"] = True
            new_state["speaking_order"] = []
            new_state["speak_index"] = 0
            outcome = GameOutcome.model_validate(new_state["pending_outcome"])
            new_state["outcome"] = outcome.model_dump(mode="json")
            new_state["phase_id"] = "game_over"
            new_state["phase_label"] = PHASE_LABELS["game_over"]
            return StepResult(
                state=new_state,
                events=events,
                next_phase=PhaseTransition(
                    round_no=round_no,
                    phase_id="game_over",
                    phase_label=PHASE_LABELS["game_over"],
                ),
                outcome=outcome,
            )

        raise ValueError(f"apply_action called in non-sequential phase '{phase}'.")

    def resolve_batch(
        self,
        state: dict[str, Any],
        actions: dict[str, ActionInput],
        ctx: StepContext,
    ) -> StepResult:
        """Atomically latch simultaneous `choose` submissions and hand off to `resolve_round`."""
        new_state = copy.deepcopy(state)
        if new_state["phase_id"] != "choose":
            raise ValueError(
                f"resolve_batch called in non-simultaneous phase '{new_state['phase_id']}'."
            )

        round_no = int(new_state["round"])
        latched: dict[str, dict[str, Any]] = {}
        for sid in self._paired_seats(new_state):
            act = actions.get(sid) or self.default_action(new_state, sid)
            parsed = CommitChoicePayload.model_validate(act.payload)
            latched[sid] = {
                "choice": parsed.choice,
                "use_double_stake": bool(parsed.use_double_stake),
            }

        new_state["round_choices"] = latched
        new_state["phase_id"] = "resolve_round"
        new_state["phase_label"] = PHASE_LABELS["resolve_round"]

        return StepResult(
            state=new_state,
            events=[],
            next_phase=PhaseTransition(
                round_no=round_no,
                phase_id="resolve_round",
                phase_label=PHASE_LABELS["resolve_round"],
            ),
        )

    def advance_system_phase(
        self,
        state: dict[str, Any],
        ctx: StepContext,
    ) -> StepResult:
        """Execute SYSTEM_AUTO phase `resolve_round` deterministically."""
        new_state = copy.deepcopy(state)
        phase = new_state["phase_id"]
        if phase == "game_over":
            out = (
                GameOutcome.model_validate(new_state["outcome"])
                if new_state.get("outcome") is not None
                else None
            )
            return StepResult(state=new_state, events=[], outcome=out)

        if phase != "resolve_round":
            raise ValueError(f"advance_system_phase called in unexpected phase '{phase}'.")

        round_no = int(new_state["round"])
        cfg = new_state["config"]
        pairs: list[list[str]] = [list(p) for p in new_state["current_pairs"]]
        bye_seat: str | None = new_state.get("bye_seat")
        choices: dict[str, dict[str, Any]] = new_state.get("round_choices") or {}

        god_flags = new_state["god_flags"]
        high_stakes = bool(god_flags.get("high_stakes_round", False))
        trust_insurance = bool(god_flags.get("trust_insurance", False))
        blackbox_fog = bool(god_flags.get("blackbox_fog", False))
        sudden_death = bool(new_state.get("sudden_death_last_round", False))

        enable_noise = bool(cfg.get("enable_signal_noise", False))
        noise_prob = float(cfg.get("noise_probability", 0.0))

        events: list[DomainEventDraft] = []
        true_pairs: list[dict[str, Any]] = []
        public_pairs: list[dict[str, Any]] = []
        summary_segments: list[str] = []

        for pair in pairs:
            seat_a, seat_b = pair[0], pair[1]
            raw_a = choices.get(seat_a) or {"choice": "trust", "use_double_stake": False}
            raw_b = choices.get(seat_b) or {"choice": "trust", "use_double_stake": False}

            intended_a = str(raw_a["choice"])
            intended_b = str(raw_b["choice"])

            double_a = bool(raw_a.get("use_double_stake", False)) and int(new_state["chips_left"][seat_a]) > 0
            double_b = bool(raw_b.get("use_double_stake", False)) and int(new_state["chips_left"][seat_b]) > 0
            if double_a:
                new_state["chips_left"][seat_a] -= 1
            if double_b:
                new_state["chips_left"][seat_b] -= 1

            # Signal Noise: independent roll per seat using ctx.rng (1 draw per seat)
            noise_a = bool(enable_noise and noise_prob > 0.0 and ctx.rng.random() < noise_prob)
            eff_a = _NOISE_FLIP_MAP.get(intended_a, "trust") if noise_a else intended_a
            noise_b = bool(enable_noise and noise_prob > 0.0 and ctx.rng.random() < noise_prob)
            eff_b = _NOISE_FLIP_MAP.get(intended_b, "trust") if noise_b else intended_b

            base_mult = (2 if double_a else 1) * (2 if double_b else 1)
            multiplier = base_mult * (2 if high_stakes else 1)

            base_a, base_b = PAYOFF_MATRIX[(eff_a, eff_b)]
            delta_a = base_a * multiplier
            delta_b = base_b * multiplier

            insurance_a = False
            insurance_b = False
            if trust_insurance:
                if eff_a == "trust" and eff_b == "betray":
                    delta_a = 0
                    insurance_a = True
                if eff_b == "trust" and eff_a == "betray":
                    delta_b = 0
                    insurance_b = True

            new_state["scores"][seat_a] = int(new_state["scores"][seat_a]) + delta_a
            new_state["scores"][seat_b] = int(new_state["scores"][seat_b]) + delta_b

            for sid, eff in ((seat_a, eff_a), (seat_b, eff_b)):
                if eff == "trust":
                    new_state["trust_counts"][sid] += 1
                    new_state["trust_streaks"][sid] += 1
                elif eff == "betray":
                    new_state["betray_counts"][sid] += 1
                    new_state["trust_streaks"][sid] = 0
                else:
                    new_state.setdefault("counter_counts", {s: 0 for s in new_state["seat_order"]})[sid] += 1
                    new_state["trust_streaks"][sid] = 0

            new_state["seats"][seat_a]["my_history"].append(
                {
                    "round": round_no,
                    "opponent_id": seat_b,
                    "intended": intended_a,
                    "effective": eff_a,
                    "noise_flipped": noise_a,
                    "used_double": double_a,
                    "delta": delta_a,
                    "fogged": blackbox_fog,
                }
            )
            new_state["seats"][seat_b]["my_history"].append(
                {
                    "round": round_no,
                    "opponent_id": seat_a,
                    "intended": intended_b,
                    "effective": eff_b,
                    "noise_flipped": noise_b,
                    "used_double": double_b,
                    "delta": delta_b,
                    "fogged": blackbox_fog,
                }
            )

            # Strictly private noise notice ONLY to the affected player!
            for sid, opp_sid, intended, eff, flipped in (
                (seat_a, seat_b, intended_a, eff_a, noise_a),
                (seat_b, seat_a, intended_b, eff_b, noise_b),
            ):
                if flipped:
                    notice_text = (
                        f"【信号噪声干扰】第 {round_no} 轮你原本提交「{_CHOICE_ZH[intended]}」，"
                        f"但传输发生意外翻转，实际以「{_CHOICE_ZH[eff]}」生效！（对手并不知情）"
                    )
                    notice_entry = {
                        "round": round_no,
                        "opponent_id": opp_sid,
                        "intended": intended,
                        "effective": eff,
                        "text": notice_text,
                    }
                    new_state["seats"][sid]["noise_notices"].append(notice_entry)
                    events.append(
                        DomainEventDraft(
                            event_type="tb.noise_notice",
                            visibility=VisibilityScope(scope="seats", seat_ids=[sid]),
                            actor_seat_id=sid,
                            payload={
                                "round": round_no,
                                "seat_id": sid,
                                "opponent_id": opp_sid,
                                "intended": intended,
                                "effective": eff,
                            },
                            summary_text=notice_text,
                        )
                    )

            true_pairs.append(
                {
                    "seat_a": seat_a,
                    "seat_b": seat_b,
                    "intended_a": intended_a,
                    "intended_b": intended_b,
                    "effective_a": eff_a,
                    "effective_b": eff_b,
                    "noise_a": noise_a,
                    "noise_b": noise_b,
                    "delta_a": delta_a,
                    "delta_b": delta_b,
                    "multiplier": multiplier,
                    "double_a": double_a,
                    "double_b": double_b,
                    "insurance_a": insurance_a,
                    "insurance_b": insurance_b,
                    "fogged": blackbox_fog,
                }
            )
            public_pairs.append(
                {
                    "seat_a": seat_a,
                    "seat_b": seat_b,
                    "effective_a": None if blackbox_fog else eff_a,
                    "effective_b": None if blackbox_fog else eff_b,
                    "delta_a": None if blackbox_fog else delta_a,
                    "delta_b": None if blackbox_fog else delta_b,
                    "multiplier": None if blackbox_fog else multiplier,
                    "double_a": None if blackbox_fog else double_a,
                    "double_b": None if blackbox_fog else double_b,
                    "insurance_a": None if blackbox_fog else insurance_a,
                    "insurance_b": None if blackbox_fog else insurance_b,
                    "fogged": blackbox_fog,
                }
            )

            name_a = new_state["seats"][seat_a]["name"]
            name_b = new_state["seats"][seat_b]["name"]
            mult_tag = f" [×{multiplier}]" if multiplier > 1 else ""
            if blackbox_fog:
                summary_segments.append(
                    f"{name_a} vs {name_b} [暗箱迷雾·选择与分差隐藏]"
                )
            else:
                summary_segments.append(
                    f"{name_a}[{_CHOICE_ZH[eff_a]}]({delta_a:+d}) vs "
                    f"{name_b}[{_CHOICE_ZH[eff_b]}]({delta_b:+d}){mult_tag}"
                )

        bye_delta = 0
        if bye_seat is not None:
            bye_delta = BYE_ROUND_POINTS
            new_state["scores"][bye_seat] = int(new_state["scores"][bye_seat]) + bye_delta
            bye_name = new_state["seats"][bye_seat]["name"]
            summary_segments.append(f"{bye_name}轮空(+{bye_delta})")

        new_state["true_round_history"].append(
            {
                "round": round_no,
                "pairs": true_pairs,
                "bye_seat": bye_seat,
                "bye_delta": bye_delta,
            }
        )

        # Clear round-scoped transient state
        new_state["round_choices"] = {}
        new_state["god_flags"] = {
            "high_stakes_round": False,
            "trust_insurance": False,
            "blackbox_fog": False,
        }
        new_state["active_effects"] = [
            e
            for e in new_state.get("active_effects", [])
            if e.get("effect_id") not in {"high_stakes_round", "trust_insurance", "blackbox_fog", "leak_thought"}
        ]

        public_stats = self._compute_public_visible_stats(new_state)

        events.append(
            DomainEventDraft(
                event_type="tb.round_resolved",
                visibility=VisibilityScope(scope="public"),
                payload={
                    "round": round_no,
                    "pairs": public_pairs,
                    "bye_seat": bye_seat,
                    "bye_delta": bye_delta,
                    "scores": dict(public_stats["scores"]),
                    "fogged_rounds": list(public_stats["fogged_rounds"]),
                    "sudden_death_triggered": sudden_death,
                },
                summary_text=f"第 {round_no} 轮结算：" + "；".join(summary_segments) + "。",
            )
        )

        ended, end_reason_code = self._check_end_condition(
            state=new_state,
            round_no=round_no,
            sudden_death=sudden_death,
            ctx=ctx,
        )
        if ended:
            outcome = self._compute_outcome(new_state, end_reason_code=end_reason_code)
            return self._enter_post_game_or_finish(new_state, outcome, events)

        # Advance to next round
        next_round = round_no + 1
        next_pairs, next_bye = compute_round_pairs(new_state["seat_order"], next_round)
        enable_neg = bool(cfg.get("enable_negotiation", True))
        next_phase_id = "negotiate" if enable_neg else "choose"

        new_state["round"] = next_round
        new_state["current_pairs"] = next_pairs
        new_state["bye_seat"] = next_bye
        new_state["speaking_order"] = (
            build_speaking_order(next_pairs, next_round) if enable_neg else []
        )
        new_state["speak_index"] = 0
        new_state["phase_id"] = next_phase_id
        new_state["phase_label"] = PHASE_LABELS[next_phase_id]

        events.append(self._make_round_started_event(new_state, next_round, next_pairs, next_bye))

        return StepResult(
            state=new_state,
            events=events,
            next_phase=PhaseTransition(
                round_no=next_round,
                phase_id=next_phase_id,
                phase_label=PHASE_LABELS[next_phase_id],
            ),
        )

    def on_phase_enter(
        self,
        state: dict[str, Any],
        phase_id: str,
        ctx: StepContext,
    ) -> StepResult | None:
        return None

    def on_phase_exit(
        self,
        state: dict[str, Any],
        phase_id: str,
        ctx: StepContext,
    ) -> StepResult | None:
        return None

    def apply_god_card(
        self,
        state: dict[str, Any],
        card_id: str,
        params: dict[str, Any],
        ctx: StepContext,
    ) -> StepResult:
        return execute_god_card(state, card_id, params, ctx)

    # ========================================================================
    # View Projection & Outcome Check
    # ========================================================================

    def render_view(
        self,
        state: dict[str, Any],
        viewer: str,
    ) -> ViewProjection:
        if viewer != "god" and viewer not in state["seats"]:
            raise KeyError(f"Unknown viewer '{viewer}' in trust_betrayal.render_view.")

        cfg = state["config"]
        round_no = int(state["round"])
        phase_id = str(state["phase_id"])
        phase_label = str(state["phase_label"])
        outcome_decided = bool(
            state.get("outcome") is not None
            or state.get("pending_outcome") is not None
            or phase_id in {"post_game_chat", "game_over"}
        )
        unmasked_history = (viewer == "god") or outcome_decided

        projected_history: list[dict[str, Any]] = []
        for entry in state.get("true_round_history", []):
            pair_views: list[dict[str, Any]] = []
            for p in entry["pairs"]:
                fogged = bool(p["fogged"])
                masked = fogged and not unmasked_history
                pv: dict[str, Any] = {
                    "seat_a": p["seat_a"],
                    "seat_b": p["seat_b"],
                    "effective_a": None if masked else p["effective_a"],
                    "effective_b": None if masked else p["effective_b"],
                    "delta_a": None if masked else int(p["delta_a"]),
                    "delta_b": None if masked else int(p["delta_b"]),
                    "multiplier": None if masked else int(p["multiplier"]),
                    "double_a": None if masked else bool(p["double_a"]),
                    "double_b": None if masked else bool(p["double_b"]),
                    "insurance_a": None if masked else bool(p["insurance_a"]),
                    "insurance_b": None if masked else bool(p["insurance_b"]),
                    "fogged": fogged,
                }
                if unmasked_history:
                    pv["noise_a"] = bool(p["noise_a"])
                    pv["noise_b"] = bool(p["noise_b"])
                pair_views.append(pv)
            projected_history.append(
                {
                    "round": int(entry["round"]),
                    "pairs": pair_views,
                    "bye_seat": entry["bye_seat"],
                    "bye_delta": int(entry["bye_delta"]),
                }
            )

        speaking_order = list(state.get("speaking_order", []))
        speak_idx = int(state.get("speak_index", 0))
        current_speaker = (
            speaking_order[speak_idx]
            if phase_id in {"negotiate", "post_game_chat"} and 0 <= speak_idx < len(speaking_order)
            else None
        )

        outcome_payload = (
            copy.deepcopy(state["outcome"] or state["pending_outcome"])
            if outcome_decided
            else None
        )

        if unmasked_history:
            board_scores = {sid: int(val) for sid, val in state["scores"].items()}
            board_chips = {sid: int(val) for sid, val in state["chips_left"].items()}
            board_trust_counts = {sid: int(val) for sid, val in state["trust_counts"].items()}
            board_betray_counts = {sid: int(val) for sid, val in state["betray_counts"].items()}
            raw_counters = state.get("counter_counts") or {}
            board_counter_counts = {sid: int(raw_counters.get(sid, 0)) for sid in state["seat_order"]}
            board_trust_streaks = {sid: int(val) for sid, val in state["trust_streaks"].items()}
            fogged_rounds: list[int] = [
                int(entry["round"])
                for entry in state.get("true_round_history", [])
                if any(bool(p.get("fogged")) for p in entry.get("pairs", []))
            ]
        else:
            pub_stats = self._compute_public_visible_stats(state)
            board_scores = pub_stats["scores"]
            board_chips = pub_stats["chips_left"]
            board_trust_counts = pub_stats["trust_counts"]
            board_betray_counts = pub_stats["betray_counts"]
            board_counter_counts = pub_stats["counter_counts"]
            board_trust_streaks = pub_stats["trust_streaks"]
            fogged_rounds = pub_stats["fogged_rounds"]

        public_board: dict[str, Any] = {
            "round": round_no,
            "phase_id": phase_id,
            "phase_label": phase_label,
            "preset_id": str(cfg["preset_id"]),
            "end_mode": str(cfg["end_mode"]),
            "min_rounds": int(cfg["min_rounds"]),
            "max_rounds": int(cfg["max_rounds"]),
            "enable_negotiation": bool(cfg["enable_negotiation"]),
            "enable_signal_noise": bool(cfg["enable_signal_noise"]),
            "noise_probability": float(cfg["noise_probability"]),
            "sudden_death_last_round": bool(state.get("sudden_death_last_round", False)),
            "seat_order": list(state["seat_order"]),
            "scores": board_scores,
            "chips_left": board_chips,
            "trust_counts": board_trust_counts,
            "betray_counts": board_betray_counts,
            "counter_counts": board_counter_counts,
            "trust_streaks": board_trust_streaks,
            "fogged_rounds": fogged_rounds,
            "current_pairs": [list(p) for p in state["current_pairs"]],
            "bye_seat": state.get("bye_seat"),
            "speaking_order": speaking_order,
            "current_speaker": current_speaker,
            "negotiations": copy.deepcopy(state.get("negotiations", [])),
            "round_history": projected_history,
            "active_effects": copy.deepcopy(state.get("active_effects", [])),
            "post_game_comments": copy.deepcopy(state.get("post_game_comments", [])),
            "outcome": outcome_payload,
        }

        if viewer == "god":
            raw_counters = state.get("counter_counts") or {}
            all_seats = {
                sid: {
                    "score": int(state["scores"][sid]),
                    "chips_left": int(state["chips_left"][sid]),
                    "trust_count": int(state["trust_counts"][sid]),
                    "betray_count": int(state["betray_counts"][sid]),
                    "counter_count": int(raw_counters.get(sid, 0)),
                    "trust_streak": int(state["trust_streaks"][sid]),
                }
                for sid in state["seat_order"]
            }
            god_private: dict[str, Any] = {
                "all_seats": all_seats,
                "true_round_history": copy.deepcopy(state.get("true_round_history", [])),
                "payoff_matrix": copy.deepcopy(PAYOFF_MATRIX_SUMMARY),
            }
            return ViewProjection(
                viewer="god",
                game_id="trust_betrayal",
                round_no=round_no,
                phase_id=phase_id,
                phase_label=phase_label,
                public_board=public_board,
                private_state=god_private,
            )

        seat = state["seats"][viewer]
        fogged_round_set = set(fogged_rounds)
        seat_history: list[dict[str, Any]] = []
        for rec in seat.get("my_history", []):
            item = copy.deepcopy(rec)
            is_rec_fogged = bool(item.get("fogged")) or (int(item.get("round", 0)) in fogged_round_set)
            if is_rec_fogged and not unmasked_history:
                item["delta"] = None
                item["fogged"] = True
            seat_history.append(item)

        seat_private: dict[str, Any] = {
            "seat_id": viewer,
            "score": int(state["scores"][viewer]) if unmasked_history else int(board_scores[viewer]),
            "chips_left": int(state["chips_left"][viewer]),
            "current_opponent": self._opponent_of(state, viewer),
            "my_history": seat_history,
            "noise_notices": copy.deepcopy(seat.get("noise_notices", [])),
            "leaked_hints": copy.deepcopy(state.get("leaked_hints", [])),
        }
        return ViewProjection(
            viewer=viewer,
            game_id="trust_betrayal",
            round_no=round_no,
            phase_id=phase_id,
            phase_label=phase_label,
            public_board=public_board,
            private_state=seat_private,
        )

    def check_outcome(self, state: dict[str, Any]) -> GameOutcome | None:
        if state.get("outcome") is not None:
            return GameOutcome.model_validate(state["outcome"])
        return None

    # ========================================================================
    # Internal Helpers
    # ========================================================================

    @staticmethod
    def _compute_public_visible_stats(state: dict[str, Any]) -> dict[str, Any]:
        """Compute non-fogged public aggregates so `blackbox_fog` rounds leak zero bits mid-game."""
        seat_order: list[str] = list(state["seat_order"])
        init_chips = int(state["config"].get("double_stake_chips", 0))
        scores: dict[str, int] = {sid: 0 for sid in seat_order}
        chips_left: dict[str, int] = {sid: init_chips for sid in seat_order}
        trust_counts: dict[str, int] = {sid: 0 for sid in seat_order}
        betray_counts: dict[str, int] = {sid: 0 for sid in seat_order}
        counter_counts: dict[str, int] = {sid: 0 for sid in seat_order}
        trust_streaks: dict[str, int] = {sid: 0 for sid in seat_order}
        fogged_rounds: list[int] = []

        for entry in state.get("true_round_history", []):
            round_no = int(entry.get("round", 0))
            bye_seat = entry.get("bye_seat")
            if bye_seat is not None and bye_seat in scores:
                scores[bye_seat] += int(entry.get("bye_delta", 0))
            round_had_fog = False
            for p in entry.get("pairs", []):
                if bool(p.get("fogged")):
                    round_had_fog = True
                    continue
                sa = p["seat_a"]
                sb = p["seat_b"]
                if sa in scores:
                    scores[sa] += int(p["delta_a"])
                if sb in scores:
                    scores[sb] += int(p["delta_b"])
                if bool(p.get("double_a")) and sa in chips_left:
                    chips_left[sa] = max(0, chips_left[sa] - 1)
                if bool(p.get("double_b")) and sb in chips_left:
                    chips_left[sb] = max(0, chips_left[sb] - 1)
                for sid, eff in ((sa, p["effective_a"]), (sb, p["effective_b"])):
                    if sid not in trust_counts:
                        continue
                    if eff == "trust":
                        trust_counts[sid] += 1
                        trust_streaks[sid] += 1
                    elif eff == "betray":
                        betray_counts[sid] += 1
                        trust_streaks[sid] = 0
                    else:
                        counter_counts[sid] += 1
                        trust_streaks[sid] = 0
            if round_had_fog:
                fogged_rounds.append(round_no)

        return {
            "scores": scores,
            "chips_left": chips_left,
            "trust_counts": trust_counts,
            "betray_counts": betray_counts,
            "counter_counts": counter_counts,
            "trust_streaks": trust_streaks,
            "fogged_rounds": fogged_rounds,
        }

    @staticmethod
    def _paired_seats(state: dict[str, Any]) -> list[str]:
        seats: list[str] = []
        for pair in state.get("current_pairs", []):
            seats.append(pair[0])
            seats.append(pair[1])
        return seats

    @staticmethod
    def _pair_info_of(state: dict[str, Any], seat_id: str) -> tuple[int, str | None]:
        for idx, pair in enumerate(state.get("current_pairs", [])):
            if pair[0] == seat_id:
                return idx, pair[1]
            if pair[1] == seat_id:
                return idx, pair[0]
        return -1, None

    @classmethod
    def _opponent_of(cls, state: dict[str, Any], seat_id: str) -> str | None:
        if state.get("phase_id") in {"post_game_chat", "game_over"}:
            return None
        _, opp = cls._pair_info_of(state, seat_id)
        return opp

    @staticmethod
    def _make_round_started_event(
        state: dict[str, Any],
        round_no: int,
        pairs: list[list[str]],
        bye_seat: str | None,
    ) -> DomainEventDraft:
        seats = state["seats"]
        pair_strs = [
            f"{seats[p[0]]['name']} vs {seats[p[1]]['name']}" for p in pairs
        ]
        bye_str = f"（轮空：{seats[bye_seat]['name']} +{BYE_ROUND_POINTS} 分）" if bye_seat else ""
        return DomainEventDraft(
            event_type="tb.round_started",
            visibility=VisibilityScope(scope="public"),
            payload={
                "round": round_no,
                "pairs": [list(p) for p in pairs],
                "bye_seat": bye_seat,
            },
            summary_text=f"第 {round_no} 轮开始：{'，'.join(pair_strs)}{bye_str}。",
        )

    @staticmethod
    def _check_end_condition(
        *,
        state: dict[str, Any],
        round_no: int,
        sudden_death: bool,
        ctx: StepContext,
    ) -> tuple[bool, str]:
        if sudden_death:
            return True, "SUDDEN_DEATH"

        cfg = state["config"]
        end_mode = str(cfg["end_mode"])
        min_rounds = int(cfg["min_rounds"])
        max_rounds = int(cfg["max_rounds"])
        end_chance = float(cfg["end_chance_after_min"])

        if end_mode == "fixed":
            if round_no >= min_rounds:
                return True, "FIXED_HORIZON"
            return False, ""

        # fog_horizon
        if round_no >= max_rounds:
            return True, "MAX_ROUNDS_REACHED"
        if round_no >= min_rounds and ctx.rng.random() < end_chance:
            return True, "FOG_HORIZON_TRIGGERED"
        return False, ""

    @staticmethod
    def _compute_outcome(
        state: dict[str, Any],
        *,
        end_reason_code: str,
    ) -> GameOutcome:
        cfg = state["config"]
        seat_order: list[str] = list(state["seat_order"])
        scores: dict[str, int] = {sid: int(state["scores"][sid]) for sid in seat_order}
        seats = state["seats"]

        top_score = max(scores[sid] for sid in seat_order)
        top_seats = [sid for sid in seat_order if scores[sid] == top_score]
        winner_seats = top_seats
        winner_factions = ["solo"]

        if len(top_seats) == 1:
            w_sid = top_seats[0]
            w_name = seats[w_sid]["name"]
            win_code = "SOLO_VICTORY"
            reason = f"{w_name}（{w_sid}）以 {top_score} 分夺得本局胜利！"
        else:
            names = "、".join(f"{seats[sid]['name']}({sid})" for sid in top_seats)
            win_code = "CO_VICTORY"
            reason = f"{names} 同以 {top_score} 分并列榜首，共享本局胜利！"

        raw_counters = state.get("counter_counts") or {sid: 0 for sid in seat_order}
        return GameOutcome(
            winner_seats=winner_seats,
            winner_factions=winner_factions,
            reason=reason,
            scores={sid: float(scores[sid]) for sid in seat_order},
            summary_stats={
                "win_code": win_code,
                "end_reason_code": end_reason_code,
                "rounds_played": int(state["round"]),
                "preset_id": str(cfg["preset_id"]),
                "end_mode": str(cfg["end_mode"]),
                "trust_counts": dict(state["trust_counts"]),
                "betray_counts": dict(state["betray_counts"]),
                "counter_counts": {sid: int(raw_counters.get(sid, 0)) for sid in seat_order},
                "chips_left": dict(state["chips_left"]),
            },
        )

    @staticmethod
    def _enter_post_game_or_finish(
        state: dict[str, Any],
        outcome: GameOutcome,
        events: list[DomainEventDraft],
    ) -> StepResult:
        round_no = int(state["round"])
        if state["config"].get("enable_post_game_chat", True) and not state.get("post_game_done", False):
            state["pending_outcome"] = outcome.model_dump(mode="json")
            state["speaking_order"] = list(state["seat_order"])
            state["speak_index"] = 0
            state["phase_id"] = "post_game_chat"
            state["phase_label"] = PHASE_LABELS["post_game_chat"]
            events.append(
                DomainEventDraft(
                    event_type="tb.match_decided",
                    visibility=VisibilityScope(scope="public"),
                    payload={"outcome": outcome.model_dump(mode="json")},
                    summary_text=f"对局结算完成：{outcome.reason} 进入赛后复盘茶话会。",
                )
            )
            return StepResult(
                state=state,
                events=events,
                next_phase=PhaseTransition(
                    round_no=round_no,
                    phase_id="post_game_chat",
                    phase_label=PHASE_LABELS["post_game_chat"],
                ),
            )

        state["outcome"] = outcome.model_dump(mode="json")
        state["speaking_order"] = []
        state["speak_index"] = 0
        state["phase_id"] = "game_over"
        state["phase_label"] = PHASE_LABELS["game_over"]
        return StepResult(
            state=state,
            events=events,
            next_phase=PhaseTransition(
                round_no=round_no,
                phase_id="game_over",
                phase_label=PHASE_LABELS["game_over"],
            ),
            outcome=outcome,
        )


PLUGIN = TrustBetrayalPlugin()

__all__ = [
    "PHASE_LABELS",
    "PLUGIN",
    "TrustBetrayalPlugin",
    "build_speaking_order",
    "compute_round_pairs",
]
