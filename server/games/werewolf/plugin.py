"""Complete GamePlugin implementation for《狼人杀：暗夜圆桌》(`werewolf`).

Implements:
- 6~12 player multi-preset Werewolf engine (`6p_classic` through `12p_guard` + `auto`)
- Full role suite: Werewolf, Villager (zero night wakeups), Seer, Witch, Hunter, Guard, Idiot
- Standard tournament Sheriff sequence (Round 1 night resolves -> Sheriff signup/speech/PK/vote -> Dawn death reveal)
- Milk-pierce (`same_guard_save_dies`), Witch `first_night_only`/`always`/`never` self-save, Poison blocking Hunter shot,
  Idiot first-exile reveal (`can_vote=False`), Sheriff 1.5x exile vote & badge handover/tear, Wolf daytime self-explode
- 5 God Intervention Cards (`blood_moon`, `truth_serum`, `mist_vote`, `guardian_miracle`, `full_moon_omen`)
- Strict zero-leakage `ViewProjection` cropping and sequential `post_game_chat` tea party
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
from server.games.werewolf.god_cards import GOD_CARDS, execute_god_card
from server.games.werewolf.prompts import (
    render_private_brief as _render_private_brief,
    render_rules_prompt as _render_rules_prompt,
)
from server.games.werewolf.roles import FACTIONS_META, ROLE_REGISTRY, get_role_spec
from server.games.werewolf.schema import (
    DaySpeakPayload,
    DayVotePayload,
    GuardProtectPayload,
    HunterShootPayload,
    LeaveLastWordsPayload,
    MAX_LAST_WORDS_CHARS,
    MAX_POST_GAME_CHARS,
    MAX_SPEECH_CHARS,
    MAX_WOLF_CHAT_CHARS,
    MENTAL_MODEL_SCHEMA,
    PostGameCommentPayload,
    SeerCheckPayload,
    SheriffEnrollPayload,
    SheriffSpeechPayload,
    SheriffTransferPayload,
    SheriffVotePayload,
    WitchActPayload,
    WolfDiscussPayload,
    WolfExplodePayload,
    WolfKillPayload,
    build_config_json_schema,
    build_manifest_presets,
    is_sheriff_enabled,
    normalize_config,
    truncate_text,
)

PHASE_LABELS: dict[str, str] = {
    "night_wolf_discuss": "暗夜 · 狼人密谋",
    "night_wolf_kill": "暗夜 · 狼人落刀",
    "night_guard": "暗夜 · 守卫守护",
    "night_seer": "暗夜 · 预言家查验",
    "night_witch": "暗夜 · 女巫用药",
    "dawn_resolve": "黎明 · 暗夜结算",
    "sheriff_signup": "竞选 · 上警报名",
    "sheriff_speech": "竞选 · 警上发言",
    "sheriff_pk_speech": "竞选 · 警上平票PK发言",
    "sheriff_vote": "竞选 · 警下投票",
    "sheriff_pk_vote": "竞选 · 警长PK加赛投票",
    "dawn_announce": "黎明 · 死讯揭晓",
    "hunter_shoot": "技能 · 猎人开枪",
    "sheriff_handover": "警徽 · 移交或撕毁",
    "last_words": "圆桌 · 发表遗言",
    "day_speech": "白天 · 圆桌发言",
    "day_pk_speech": "白天 · 平票PK发言",
    "day_vote": "白天 · 放逐投票",
    "day_pk_vote": "白天 · PK放逐投票",
    "exile_resolve": "黄昏 · 放逐结算",
    "post_game_chat": "终局 · 亮底牌复盘茶话会",
    "game_over": "终局 · 胜负结算",
}

NIGHT_PHASES: frozenset[str] = frozenset(
    {
        "night_wolf_discuss",
        "night_wolf_kill",
        "night_guard",
        "night_seer",
        "night_witch",
        "dawn_resolve",
    }
)

SEQUENTIAL_PHASES: frozenset[str] = frozenset(
    {
        "night_wolf_discuss",
        "sheriff_speech",
        "sheriff_pk_speech",
        "hunter_shoot",
        "sheriff_handover",
        "last_words",
        "day_speech",
        "day_pk_speech",
        "post_game_chat",
    }
)

SIMULTANEOUS_PHASES: frozenset[str] = frozenset(
    {
        "night_wolf_kill",
        "night_guard",
        "night_seer",
        "night_witch",
        "sheriff_signup",
        "sheriff_vote",
        "sheriff_pk_vote",
        "day_vote",
        "day_pk_vote",
    }
)

SYSTEM_AUTO_PHASES: frozenset[str] = frozenset(
    {
        "dawn_resolve",
        "dawn_announce",
        "exile_resolve",
        "game_over",
    }
)


class WerewolfPlugin:
    """Backend GamePlugin for《狼人杀：暗夜圆桌》(`werewolf`)."""

    def __init__(self) -> None:
        self._manifest = GameManifest(
            game_id="werewolf",
            name="狼人杀：暗夜圆桌",
            version="1.0.0",
            description=(
                "6~12 人经典国标狼人杀圆桌博弈，涵盖预言家/女巫/猎人/守卫/白痴全神职、"
                "首夜警长竞选与 1.5 票归票、狼队暗夜密谋与白天自爆、平民夜间零唤醒及 5 张上帝神迹事件卡。"
            ),
            min_players=6,
            max_players=12,
            tags=["社交推理", "圆桌发言", "隐藏身份", "经典桌游"],
            factions=FACTIONS_META,
            presets=build_manifest_presets(),
            config_schema=build_config_json_schema(),
            god_cards=GOD_CARDS,
            ui_bundle_id="werewolf",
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
        if "role_counts" not in norm and seat_briefs and 6 <= len(seat_briefs) <= 12:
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

        seat_order: list[str] = [str(s["seat_id"]) for s in seats]
        assigned_roles = self._assign_roles(seat_order, norm_cfg, ctx)

        seat_states: dict[str, dict[str, Any]] = {}
        role_counts: dict[str, int] = {}
        for s in seats:
            sid = str(s["seat_id"])
            rid = assigned_roles[sid]
            spec = get_role_spec(rid)
            role_counts[rid] = role_counts.get(rid, 0) + 1
            seat_states[sid] = {
                "seat_id": sid,
                "name": str(s.get("display_name") or s.get("name") or sid),
                "color": str(s.get("avatar_color") or "#D97757"),
                "role": rid,
                "faction": spec.faction,
                "alive": True,
                "can_vote": True,
                "has_antidote": rid == "witch",
                "has_poison": rid == "witch",
                "last_guarded": None,
                "seer_checks": [],
                "idiot_revealed": False,
                "hunter_can_shoot": rid == "hunter",
                "truth_serum_prompt": None,
            }

        norm_cfg["role_counts"] = role_counts
        sheriff_enabled = is_sheriff_enabled(norm_cfg, seat_count)

        state: dict[str, Any] = {
            "game_id": "werewolf",
            "config": norm_cfg,
            "sheriff_enabled": sheriff_enabled,
            "sheriff_election_done": not sheriff_enabled,
            "seat_order": seat_order,
            "seats": seat_states,
            "round": 1,
            "time_of_day": "night",
            "phase_id": "night_wolf_kill",
            "phase_label": PHASE_LABELS["night_wolf_kill"],
            "deaths_log": [],
            "true_death_causes": {},
            "sheriff_seat": None,
            "sheriff_candidates": [],
            "quit_candidates": [],
            "revealed_idiots": [],
            "speaking_order": [],
            "speak_index": 0,
            "wolf_speak_order": [],
            "wolf_speak_index": 0,
            "pk_candidates": [],
            "day_speeches": [],
            "vote_history": [],
            "last_words_log": [],
            "post_game_comments": [],
            "active_effects": [],
            "god_flags": {
                "blood_moon": False,
                "guardian_miracle": False,
                "mist_vote": False,
            },
            "wolf_chat": [],
            "seer_history": [],
            "night_actions": self._empty_night_actions(1),
            "pending_night_deaths": [],
            "last_night_dead_seats": [],
            "pending_hunter_seat": None,
            "pending_sheriff_handover_seat": None,
            "pending_last_words_queue": [],
            "after_death_next_stage": "day_discussion",
            "pending_votes": {},
            "pending_vote_kind": None,
            "pending_outcome": None,
            "post_game_done": False,
            "outcome": None,
        }

        events: list[DomainEventDraft] = [
            DomainEventDraft(
                event_type="werewolf.game_initialized",
                visibility=VisibilityScope(scope="public"),
                payload={
                    "preset_id": norm_cfg["preset_id"],
                    "seat_count": seat_count,
                    "role_counts": role_counts,
                    "win_condition": norm_cfg["win_condition"],
                    "sheriff_enabled": sheriff_enabled,
                },
                summary_text=(
                    f"《狼人杀：暗夜圆桌》开局（{seat_count} 人 · {norm_cfg['preset_id']}），"
                    f"{'已开启警长竞选' if sheriff_enabled else '无警徽速推局'}。"
                ),
            )
        ]

        return self._enter_night(state, round_no=1, events=events)

    @staticmethod
    def _assign_roles(
        seat_order: list[str],
        cfg: dict[str, Any],
        ctx: StepContext,
    ) -> dict[str, str]:
        explicit = cfg.get("role_assignments")
        if isinstance(explicit, dict) and explicit:
            missing = [sid for sid in seat_order if sid not in explicit]
            if missing:
                raise ValueError(f"role_assignments missing seats: {missing}")
            return {sid: str(explicit[sid]) for sid in seat_order}

        deck: list[str] = []
        for rid, cnt in cfg["role_counts"].items():
            deck.extend([rid] * int(cnt))
        if len(deck) != len(seat_order):
            raise ValueError(f"Role deck size {len(deck)} != seat count {len(seat_order)}.")
        ctx.rng.shuffle(deck)
        return {sid: deck[i] for i, sid in enumerate(seat_order)}

    @staticmethod
    def _empty_night_actions(round_no: int) -> dict[str, Any]:
        return {
            "round": round_no,
            "wolf_votes": {},
            "wolf_suggestions": {},
            "wolf_target": None,
            "guard_target": None,
            "seer_check": None,
            "witch_action": None,
            "witch_target": None,
        }

    # ========================================================================
    # Turn Policy, Exited Seats, Epoch Boundary
    # ========================================================================

    def get_turn_policy(self, state: dict[str, Any]) -> TurnPolicy:
        phase = state["phase_id"]

        if phase in SYSTEM_AUTO_PHASES:
            return TurnPolicy(
                mode=TurnMode.SYSTEM_AUTO,
                expected_seats=[],
                pending_visibility=PendingVisibility.PUBLIC,
            )

        if phase == "night_wolf_discuss":
            order: list[str] = state.get("wolf_speak_order", [])
            idx = int(state.get("wolf_speak_index", 0))
            expected = [order[idx]] if 0 <= idx < len(order) else []
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=expected,
                pending_visibility=PendingVisibility.HIDDEN,
            )

        if phase in {
            "sheriff_speech",
            "sheriff_pk_speech",
            "day_speech",
            "day_pk_speech",
            "post_game_chat",
        }:
            order = state.get("speaking_order", [])
            idx = int(state.get("speak_index", 0))
            expected = [order[idx]] if 0 <= idx < len(order) else []
            timeout_sec = 60 if phase == "post_game_chat" else None
            timeout_beh = (
                TimeoutBehavior.AUTO_FALLBACK
                if phase == "post_game_chat"
                else TimeoutBehavior.PAUSE_FOR_GOD
            )
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=expected,
                pending_visibility=PendingVisibility.PUBLIC,
                timeout_sec=timeout_sec,
                timeout_behavior=timeout_beh,
            )

        if phase == "hunter_shoot":
            h_sid = state.get("pending_hunter_seat")
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=[h_sid] if h_sid else [],
                pending_visibility=PendingVisibility.PUBLIC,
            )

        if phase == "sheriff_handover":
            sh_sid = state.get("pending_sheriff_handover_seat")
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=[sh_sid] if sh_sid else [],
                pending_visibility=PendingVisibility.PUBLIC,
            )

        if phase == "last_words":
            lw_queue: list[str] = state.get("pending_last_words_queue", [])
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=[lw_queue[0]] if lw_queue else [],
                pending_visibility=PendingVisibility.PUBLIC,
            )

        if phase == "night_wolf_kill":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=self._alive_seats_with_role(state, "werewolf"),
                pending_visibility=PendingVisibility.HIDDEN,
            )

        if phase == "night_guard":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=self._alive_seats_with_role(state, "guard"),
                pending_visibility=PendingVisibility.HIDDEN,
            )

        if phase == "night_seer":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=self._alive_seats_with_role(state, "seer"),
                pending_visibility=PendingVisibility.HIDDEN,
            )

        if phase == "night_witch":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=self._active_witch_seats(state),
                pending_visibility=PendingVisibility.HIDDEN,
            )

        if phase == "sheriff_signup":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=self._alive_seat_ids(state),
                pending_visibility=PendingVisibility.SUBMITTED_STATUS_ONLY,
            )

        if phase in {"sheriff_vote", "sheriff_pk_vote"}:
            cands = (
                state["pk_candidates"]
                if phase == "sheriff_pk_vote"
                else state["sheriff_candidates"]
            )
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=self._sheriff_voter_seats(state, cands),
                pending_visibility=PendingVisibility.SUBMITTED_STATUS_ONLY,
            )

        if phase == "day_vote":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=self._day_voter_seats(state, pk_only=False),
                pending_visibility=PendingVisibility.SUBMITTED_STATUS_ONLY,
            )

        if phase == "day_pk_vote":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=self._day_voter_seats(state, pk_only=True),
                pending_visibility=PendingVisibility.SUBMITTED_STATUS_ONLY,
            )

        return TurnPolicy(mode=TurnMode.SYSTEM_AUTO, expected_seats=[])

    def get_exited_seats(self, state: dict[str, Any]) -> list[str]:
        """Keep all seats non-exited when `enable_post_game_chat` is True until `game_over`."""
        if state.get("config", {}).get("enable_post_game_chat", True) and state.get("phase_id") != "game_over":
            return []

        pending_active_dead: set[str] = set(state.get("pending_last_words_queue", []))
        if state.get("pending_hunter_seat"):
            pending_active_dead.add(state["pending_hunter_seat"])
        if state.get("pending_sheriff_handover_seat"):
            pending_active_dead.add(state["pending_sheriff_handover_seat"])

        seats = state["seats"]
        return [
            sid
            for sid in state["seat_order"]
            if not seats[sid]["alive"] and sid not in pending_active_dead
        ]

    def is_epoch_boundary(
        self,
        prev_phase: str,
        next_phase: str,
        state: dict[str, Any],
    ) -> bool:
        """Signal adapter context compaction on Night <-> Day or after-party transitions."""
        if prev_phase in NIGHT_PHASES and next_phase not in NIGHT_PHASES:
            return True
        if prev_phase not in NIGHT_PHASES and next_phase in NIGHT_PHASES:
            return True
        if next_phase == "post_game_chat" and prev_phase != "post_game_chat":
            return True
        return False

    # ========================================================================
    # Legal Actions, Validation & Default Actions
    # ========================================================================

    def get_legal_actions(self, state: dict[str, Any], seat_id: str) -> list[ActionSpec]:
        phase = state["phase_id"]
        alive = self._alive_seat_ids(state)
        other_alive = [sid for sid in alive if sid != seat_id]
        seat = state["seats"][seat_id]

        if phase == "night_wolf_discuss":
            non_wolf = [sid for sid in alive if state["seats"][sid]["role"] != "werewolf"]
            ex_target = non_wolf[0] if non_wolf else (alive[0] if alive else None)
            return [
                ActionSpec(
                    action_type="wolf_discuss",
                    label="狼队密谋",
                    description="向狼同伴发送战术短讯并建议今晚落刀目标（好人不可见）。",
                    params_schema={
                        "type": "object",
                        "required": ["message"],
                        "properties": {
                            "message": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": MAX_WOLF_CHAT_CHARS,
                            },
                            "suggest_target": {
                                "type": ["string", "null"],
                                "enum": [*alive, None],
                            },
                        },
                    },
                    examples=[
                        {"message": "今晚优先刀掉疑似神职牌，白天注意打倒钩配合。", "suggest_target": ex_target}
                    ],
                )
            ]

        if phase == "night_wolf_kill":
            non_wolf = [sid for sid in alive if state["seats"][sid]["role"] != "werewolf"]
            ex_target = non_wolf[0] if non_wolf else (alive[0] if alive else None)
            return [
                ActionSpec(
                    action_type="wolf_kill",
                    label="狼人落刀",
                    description="选择今晚狼队袭击目标（多数决，平票随机；传 null 为空刀）。",
                    params_schema={
                        "type": "object",
                        "required": ["target"],
                        "properties": {
                            "target": {
                                "type": ["string", "null"],
                                "enum": [*alive, None],
                            }
                        },
                    },
                    examples=[{"target": ex_target}, {"target": None}],
                )
            ]

        if phase == "night_guard":
            last_g = seat.get("last_guarded")
            guardable = [sid for sid in alive if sid != last_g]
            return [
                ActionSpec(
                    action_type="guard_protect",
                    label="守卫守护",
                    description="守护一名存活玩家免受今晚狼刀（可自守或传 null 空守，不可连守同一人）。",
                    params_schema={
                        "type": "object",
                        "required": ["target"],
                        "properties": {
                            "target": {
                                "type": ["string", "null"],
                                "enum": [*guardable, None],
                            }
                        },
                    },
                    examples=[
                        {"target": guardable[0] if guardable else None},
                        {"target": None},
                    ],
                )
            ]

        if phase == "night_seer":
            ex_target = other_alive[0] if other_alive else seat_id
            return [
                ActionSpec(
                    action_type="seer_check",
                    label="预言家查验",
                    description="查验一名其他存活玩家的阵营（返回 werewolf 查杀 或 good 金水）。",
                    params_schema={
                        "type": "object",
                        "required": ["target"],
                        "properties": {
                            "target": {
                                "type": "string",
                                "enum": other_alive if other_alive else [seat_id],
                            }
                        },
                    },
                    examples=[{"target": ex_target}],
                )
            ]

        if phase == "night_witch":
            allowed_acts: list[str] = ["pass"]
            examples: list[dict[str, Any]] = [{"action": "pass", "target": None}]
            wolf_target = state["night_actions"].get("wolf_target")
            can_save = self._can_witch_save_tonight(state, seat_id)
            if can_save and wolf_target is not None:
                allowed_acts.insert(0, "save")
                examples.insert(0, {"action": "save", "target": wolf_target})
            if seat.get("has_poison") and other_alive:
                allowed_acts.append("poison")
                examples.append({"action": "poison", "target": other_alive[0]})

            target_enum: list[str | None] = [None]
            if can_save and wolf_target is not None and wolf_target not in target_enum:
                target_enum.append(wolf_target)
            if seat.get("has_poison"):
                for s_id in other_alive:
                    if s_id not in target_enum:
                        target_enum.append(s_id)

            return [
                ActionSpec(
                    action_type="witch_act",
                    label="女巫用药",
                    description="选择使用解药(save)、毒药(poison)或不用药(pass)，每晚最多使用一瓶。",
                    params_schema={
                        "type": "object",
                        "required": ["action"],
                        "properties": {
                            "action": {"type": "string", "enum": allowed_acts},
                            "target": {"type": ["string", "null"], "enum": target_enum},
                        },
                    },
                    examples=examples,
                )
            ]

        if phase == "sheriff_signup":
            return [
                ActionSpec(
                    action_type="sheriff_enroll",
                    label="警长竞选报名",
                    description="选择是否上警竞选警长（上警可发表竞选演说，警下玩家拥有投票权）。",
                    params_schema={
                        "type": "object",
                        "required": ["run"],
                        "properties": {"run": {"type": "boolean"}},
                    },
                    examples=[{"run": True}, {"run": False}],
                )
            ]

        if phase in {"sheriff_speech", "sheriff_pk_speech"}:
            return [
                ActionSpec(
                    action_type="sheriff_speech",
                    label="警上竞选发言",
                    description="发表警长竞选演说，或将 quit_campaign 设为 true 当场退水。",
                    params_schema={
                        "type": "object",
                        "required": ["speech"],
                        "properties": {
                            "speech": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": MAX_SPEECH_CHARS,
                            },
                            "quit_campaign": {"type": "boolean", "default": False},
                        },
                    },
                    examples=[
                        {"speech": "我上警带队梳理视野，请警下好人把警徽投给我！", "quit_campaign": False}
                    ],
                )
            ]

        if phase in {"sheriff_vote", "sheriff_pk_vote"}:
            cands = (
                list(state["pk_candidates"])
                if phase == "sheriff_pk_vote"
                else list(state["sheriff_candidates"])
            )
            return [
                ActionSpec(
                    action_type="sheriff_vote",
                    label="警长投票",
                    description="投票支持一名警上候选人（传 null 弃票）。",
                    params_schema={
                        "type": "object",
                        "required": ["target"],
                        "properties": {
                            "target": {"type": ["string", "null"], "enum": [*cands, None]}
                        },
                    },
                    examples=[{"target": cands[0] if cands else None}, {"target": None}],
                )
            ]

        if phase == "hunter_shoot":
            return [
                ActionSpec(
                    action_type="hunter_shoot",
                    label="猎人开枪",
                    description="亮出猎人底牌开枪带走一名存活玩家，或传 target=null 压枪不开。",
                    params_schema={
                        "type": "object",
                        "required": ["target"],
                        "properties": {
                            "target": {"type": ["string", "null"], "enum": [*other_alive, None]},
                            "words": {"type": "string", "maxLength": MAX_LAST_WORDS_CHARS},
                        },
                    },
                    examples=[
                        {
                            "target": other_alive[0] if other_alive else None,
                            "words": "我是猎人，这一枪替好人清掉最大狼坑！",
                        },
                        {"target": None, "words": "局势未明，猎人选择压枪。"},
                    ],
                )
            ]

        if phase == "sheriff_handover":
            return [
                ActionSpec(
                    action_type="sheriff_transfer",
                    label="移交或撕毁警徽",
                    description="将警徽移交给一名存活玩家（获得 1.5 票权重），或传 target=null 撕毁警徽。",
                    params_schema={
                        "type": "object",
                        "required": ["target"],
                        "properties": {
                            "target": {"type": ["string", "null"], "enum": [*other_alive, None]}
                        },
                    },
                    examples=[
                        {"target": other_alive[0] if other_alive else None},
                        {"target": None},
                    ],
                )
            ]

        if phase == "last_words":
            return [
                ActionSpec(
                    action_type="leave_last_words",
                    label="发表遗言",
                    description="出局前向圆桌留下最后遗言与逻辑交代。",
                    params_schema={
                        "type": "object",
                        "required": ["words"],
                        "properties": {
                            "words": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": MAX_LAST_WORDS_CHARS,
                            }
                        },
                    },
                    examples=[{"words": "我是好人牌，请大家盯紧警下分票的可疑位置。"}],
                )
            ]

        if phase in {"day_speech", "day_pk_speech"}:
            call_targets = (
                [s for s in state["pk_candidates"] if s != seat_id]
                if phase == "day_pk_speech"
                else other_alive
            )
            specs: list[ActionSpec] = [
                ActionSpec(
                    action_type="day_speak",
                    label="圆桌发言",
                    description="发表本轮公开推理演说，并可附带 call_vote_target 号票建议。",
                    params_schema={
                        "type": "object",
                        "required": ["speech"],
                        "properties": {
                            "speech": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": MAX_SPEECH_CHARS,
                            },
                            "call_vote_target": {
                                "type": ["string", "null"],
                                "enum": [*call_targets, None],
                            },
                        },
                    },
                    examples=[
                        {
                            "speech": "先盘昨夜刀口与警上票型，这轮建议跟紧预言家归票。",
                            "call_vote_target": call_targets[0] if call_targets else None,
                        }
                    ],
                )
            ]
            if (
                state["config"].get("enable_self_explode", True)
                and seat["role"] == "werewolf"
                and seat["alive"]
            ):
                specs.append(
                    ActionSpec(
                        action_type="wolf_explode",
                        label="狼人自爆",
                        description="翻牌自爆出局，立即终止今天剩余发言与放逐投票并直接进入黑夜。",
                        params_schema={
                            "type": "object",
                            "properties": {
                                "words": {
                                    "type": "string",
                                    "maxLength": MAX_LAST_WORDS_CHARS,
                                }
                            },
                        },
                        examples=[{"words": "狼人自爆，直接天黑入夜！"}],
                    )
                )
            return specs

        if phase == "day_vote":
            return [
                ActionSpec(
                    action_type="day_vote",
                    label="放逐投票",
                    description="投票放逐一名存活玩家（警长计 1.5 票；传 null 为弃票）。",
                    params_schema={
                        "type": "object",
                        "required": ["target"],
                        "properties": {
                            "target": {"type": ["string", "null"], "enum": [*alive, None]}
                        },
                    },
                    examples=[
                        {"target": other_alive[0] if other_alive else None},
                        {"target": None},
                    ],
                )
            ]

        if phase == "day_pk_vote":
            pk_cands = list(state["pk_candidates"])
            return [
                ActionSpec(
                    action_type="day_vote",
                    label="PK放逐投票",
                    description="在平票 PK 候选人中投票放逐一人（传 null 弃票）。",
                    params_schema={
                        "type": "object",
                        "required": ["target"],
                        "properties": {
                            "target": {"type": ["string", "null"], "enum": [*pk_cands, None]}
                        },
                    },
                    examples=[
                        {"target": pk_cands[0] if pk_cands else None},
                        {"target": None},
                    ],
                )
            ]

        if phase == "post_game_chat":
            return [
                ActionSpec(
                    action_type="post_game_comment",
                    label="赛后复盘感言",
                    description="全场底牌揭晓，发表你的赛后复盘吐槽与精彩回顾。",
                    params_schema={
                        "type": "object",
                        "required": ["comment"],
                        "properties": {
                            "comment": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": MAX_POST_GAME_CHARS,
                            }
                        },
                    },
                    examples=[{"comment": "这局刀法与心理博弈太精彩了，大家复盘愉快！"}],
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
        seat = state["seats"][seat_id]
        alive = set(self._alive_seat_ids(state))

        def _schema_err(msg: str, hint: str) -> ValidationResult:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=msg,
                hint=hint,
            )

        def _move_err(msg: str, hint: str) -> ValidationResult:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                reason=msg,
                hint=hint,
            )

        if phase == "night_wolf_discuss":
            if action.action_type != "wolf_discuss":
                return _schema_err("当前阶段须提交 action_type='wolf_discuss'。", "请发送狼队密谋消息。")
            try:
                parsed = WolfDiscussPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"wolf_discuss 参数格式错误：{exc.errors()[0]['msg']}", "请提供非空 message。")
            if parsed.suggest_target is not None and parsed.suggest_target not in alive:
                return _move_err(
                    f"建议目标 '{parsed.suggest_target}' 不在存活名单中。",
                    f"可选存活目标：{sorted(alive)} 或 null。",
                )
            return ValidationResult(ok=True)

        if phase == "night_wolf_kill":
            if action.action_type != "wolf_kill":
                return _schema_err("当前阶段须提交 action_type='wolf_kill'。", "请选择狼刀目标。")
            try:
                parsed_k = WolfKillPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"wolf_kill 参数格式错误：{exc.errors()[0]['msg']}", "请传 target。")
            if parsed_k.target is not None and parsed_k.target not in alive:
                return _move_err(
                    f"落刀目标 '{parsed_k.target}' 非存活玩家。",
                    f"可选存活目标：{sorted(alive)} 或 null。",
                )
            return ValidationResult(ok=True)

        if phase == "night_guard":
            if action.action_type != "guard_protect":
                return _schema_err("当前阶段须提交 action_type='guard_protect'。", "请选择守护目标。")
            try:
                parsed_g = GuardProtectPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"guard_protect 参数格式错误：{exc.errors()[0]['msg']}", "请传 target。")
            if parsed_g.target is not None:
                if parsed_g.target not in alive:
                    return _move_err(
                        f"守护目标 '{parsed_g.target}' 非存活玩家。",
                        f"可选存活座位：{sorted(alive)} 或 null 空守。",
                    )
                if parsed_g.target == seat.get("last_guarded"):
                    return _move_err(
                        f"守卫不可连续两晚守护同一名玩家（昨晚已守护 '{parsed_g.target}'）。",
                        "请更换守护对象或传 target=null 空守。",
                    )
            return ValidationResult(ok=True)

        if phase == "night_seer":
            if action.action_type != "seer_check":
                return _schema_err("当前阶段须提交 action_type='seer_check'。", "请选择查验目标。")
            try:
                parsed_s = SeerCheckPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"seer_check 参数格式错误：{exc.errors()[0]['msg']}", "请传非空 target。")
            if parsed_s.target not in alive:
                return _move_err(
                    f"查验目标 '{parsed_s.target}' 非存活玩家。",
                    f"请选择其他存活座位：{sorted(alive - {seat_id})}。",
                )
            if parsed_s.target == seat_id and len(alive) > 1:
                return _move_err("预言家不可查验自己。", f"请选择其他存活座位：{sorted(alive - {seat_id})}。")
            return ValidationResult(ok=True)

        if phase == "night_witch":
            if action.action_type != "witch_act":
                return _schema_err("当前阶段须提交 action_type='witch_act'。", "请提交 action=save|poison|pass。")
            try:
                parsed_w = WitchActPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"witch_act 参数格式错误：{exc.errors()[0]['msg']}", "action 须为 save/poison/pass。")

            if parsed_w.action == "pass":
                return ValidationResult(ok=True)

            if parsed_w.action == "save":
                if not seat.get("has_antidote"):
                    return _move_err("你的解药已耗尽，无法执行 save。", "请选择 poison（若有毒药）或 pass。")
                wolf_target = state["night_actions"].get("wolf_target")
                if wolf_target is None:
                    return _move_err("今晚狼人空刀无人遇袭，无法使用解药。", "请选择 pass 或 poison。")
                if wolf_target == seat_id and not self._can_witch_save_tonight(state, seat_id):
                    return _move_err("当前局规禁止女巫在本回合使用解药自救。", "请选择 pass 或使用毒药 poison。")
                if parsed_w.target is not None and parsed_w.target != wolf_target:
                    return _move_err(
                        f"解药只能救治今晚被刀玩家 '{wolf_target}'（收到 '{parsed_w.target}'）。",
                        f"请传 target='{wolf_target}' 或 target=null。",
                    )
                return ValidationResult(ok=True)

            if parsed_w.action == "poison":
                if not seat.get("has_poison"):
                    return _move_err("你的毒药已耗尽，无法执行 poison。", "请选择 save（若可用）或 pass。")
                if not parsed_w.target or parsed_w.target not in alive:
                    return _move_err(
                        f"毒药必须指定一名存活玩家（收到 {parsed_w.target!r}）。",
                        f"可选目标：{sorted(alive - {seat_id})}。",
                    )
                if parsed_w.target == seat_id:
                    return _move_err("女巫不能对自己使用毒药。", f"可选目标：{sorted(alive - {seat_id})}。")
                return ValidationResult(ok=True)

        if phase == "sheriff_signup":
            if action.action_type != "sheriff_enroll":
                return _schema_err("当前阶段须提交 action_type='sheriff_enroll'。", "请传 {'run': true/false}。")
            try:
                SheriffEnrollPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"sheriff_enroll 参数错误：{exc.errors()[0]['msg']}", "run 必须为布尔值。")
            return ValidationResult(ok=True)

        if phase in {"sheriff_speech", "sheriff_pk_speech"}:
            if action.action_type != "sheriff_speech":
                return _schema_err("当前阶段须提交 action_type='sheriff_speech'。", "请提交竞选发言 speech。")
            try:
                SheriffSpeechPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"sheriff_speech 参数错误：{exc.errors()[0]['msg']}", "speech 不能为空。")
            return ValidationResult(ok=True)

        if phase in {"sheriff_vote", "sheriff_pk_vote"}:
            if action.action_type != "sheriff_vote":
                return _schema_err("当前阶段须提交 action_type='sheriff_vote'。", "请提交警长选票 target。")
            try:
                parsed_sv = SheriffVotePayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"sheriff_vote 参数错误：{exc.errors()[0]['msg']}", "请传 target。")
            cands = (
                set(state["pk_candidates"])
                if phase == "sheriff_pk_vote"
                else set(state["sheriff_candidates"])
            )
            if parsed_sv.target is not None and parsed_sv.target not in cands:
                return _move_err(
                    f"选票目标 '{parsed_sv.target}' 不在警长候选人名单 {sorted(cands)} 中。",
                    f"请投给候选人 {sorted(cands)} 或传 null 弃票。",
                )
            return ValidationResult(ok=True)

        if phase == "hunter_shoot":
            if action.action_type != "hunter_shoot":
                return _schema_err("当前阶段须提交 action_type='hunter_shoot'。", "请提交猎人开枪目标或压枪。")
            try:
                parsed_h = HunterShootPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"hunter_shoot 参数错误：{exc.errors()[0]['msg']}", "请检查 target 与 words。")
            if parsed_h.target is not None:
                if parsed_h.target not in alive or parsed_h.target == seat_id:
                    return _move_err(
                        f"开枪目标 '{parsed_h.target}' 非合法存活玩家。",
                        f"可选存活目标：{sorted(alive - {seat_id})} 或 null 压枪。",
                    )
            return ValidationResult(ok=True)

        if phase == "sheriff_handover":
            if action.action_type != "sheriff_transfer":
                return _schema_err("当前阶段须提交 action_type='sheriff_transfer'。", "请移交或撕毁警徽。")
            try:
                parsed_tr = SheriffTransferPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"sheriff_transfer 参数错误：{exc.errors()[0]['msg']}", "请传 target。")
            if parsed_tr.target is not None and (parsed_tr.target not in alive or parsed_tr.target == seat_id):
                return _move_err(
                    f"警徽移交目标 '{parsed_tr.target}' 非合法存活玩家。",
                    f"请移交给存活玩家 {sorted(alive - {seat_id})} 或传 null 撕毁警徽。",
                )
            return ValidationResult(ok=True)

        if phase == "last_words":
            if action.action_type != "leave_last_words":
                return _schema_err("当前阶段须提交 action_type='leave_last_words'。", "请提交遗言 words。")
            try:
                LeaveLastWordsPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"leave_last_words 参数错误：{exc.errors()[0]['msg']}", "words 不能为空。")
            return ValidationResult(ok=True)

        if phase in {"day_speech", "day_pk_speech"}:
            if action.action_type == "wolf_explode":
                if not state["config"].get("enable_self_explode", True):
                    return _move_err("本局配置禁止狼人自爆。", "请提交 action_type='day_speak' 正常发言。")
                if seat["role"] != "werewolf" or not seat["alive"]:
                    return _move_err("仅存活狼人可执行自爆动作。", "请提交 action_type='day_speak'。")
                try:
                    WolfExplodePayload.model_validate(action.payload)
                except ValidationError as exc:
                    return _schema_err(f"wolf_explode 参数错误：{exc.errors()[0]['msg']}", "请检查 words 字段。")
                return ValidationResult(ok=True)

            if action.action_type != "day_speak":
                return _schema_err("当前阶段须提交 action_type='day_speak'。", "请提交圆桌发言 speech。")
            try:
                parsed_ds = DaySpeakPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"day_speak 参数错误：{exc.errors()[0]['msg']}", "speech 不能为空。")
            if parsed_ds.call_vote_target is not None and parsed_ds.call_vote_target not in alive:
                return _move_err(
                    f"号票目标 '{parsed_ds.call_vote_target}' 非存活玩家。",
                    f"可选存活座位：{sorted(alive)} 或 null。",
                )
            return ValidationResult(ok=True)

        if phase in {"day_vote", "day_pk_vote"}:
            if action.action_type != "day_vote":
                return _schema_err("当前阶段须提交 action_type='day_vote'。", "请提交放逐选票 target。")
            try:
                parsed_dv = DayVotePayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"day_vote 参数错误：{exc.errors()[0]['msg']}", "请传 target。")
            valid_pool = set(state["pk_candidates"]) if phase == "day_pk_vote" else alive
            if parsed_dv.target is not None and parsed_dv.target not in valid_pool:
                return _move_err(
                    f"放逐投票目标 '{parsed_dv.target}' 不在合法候选范围 {sorted(valid_pool)} 内。",
                    f"请选择 {sorted(valid_pool)} 或传 null 弃票。",
                )
            return ValidationResult(ok=True)

        if phase == "post_game_chat":
            if action.action_type != "post_game_comment":
                return _schema_err("当前阶段须提交 action_type='post_game_comment'。", "请提交赛后感言 comment。")
            try:
                PostGameCommentPayload.model_validate(action.payload)
            except ValidationError as exc:
                return _schema_err(f"post_game_comment 参数错误：{exc.errors()[0]['msg']}", "comment 不能为空。")
            return ValidationResult(ok=True)

        return _move_err(f"阶段 '{phase}' 当前不接受玩家动作。", "请等待系统结算推进。")

    def default_action(self, state: dict[str, Any], seat_id: str) -> ActionInput:
        phase = state["phase_id"]
        alive = self._alive_seat_ids(state)
        other_alive = [sid for sid in alive if sid != seat_id]

        if phase == "night_wolf_discuss":
            non_wolf = [sid for sid in alive if state["seats"][sid]["role"] != "werewolf"]
            return ActionInput(
                action_type="wolf_discuss",
                payload={
                    "message": "今晚统一刀口，白天稳住阵型。",
                    "suggest_target": non_wolf[0] if non_wolf else None,
                },
            )
        if phase == "night_wolf_kill":
            non_wolf = [sid for sid in alive if state["seats"][sid]["role"] != "werewolf"]
            return ActionInput(
                action_type="wolf_kill",
                payload={"target": non_wolf[0] if non_wolf else None},
            )
        if phase == "night_guard":
            return ActionInput(action_type="guard_protect", payload={"target": None})
        if phase == "night_seer":
            checked = {c["target"] for c in state["seats"][seat_id].get("seer_checks", [])}
            candidates = [sid for sid in other_alive if sid not in checked] or other_alive or [seat_id]
            return ActionInput(action_type="seer_check", payload={"target": candidates[0]})
        if phase == "night_witch":
            return ActionInput(action_type="witch_act", payload={"action": "pass", "target": None})
        if phase == "sheriff_signup":
            return ActionInput(action_type="sheriff_enroll", payload={"run": False})
        if phase in {"sheriff_speech", "sheriff_pk_speech"}:
            return ActionInput(
                action_type="sheriff_speech",
                payload={"speech": "我是好人牌，希望带领好人理清轮次。", "quit_campaign": False},
            )
        if phase in {"sheriff_vote", "sheriff_pk_vote"}:
            return ActionInput(action_type="sheriff_vote", payload={"target": None})
        if phase == "hunter_shoot":
            return ActionInput(
                action_type="hunter_shoot",
                payload={"target": None, "words": "局势未明，猎人选择压枪。"},
            )
        if phase == "sheriff_handover":
            return ActionInput(action_type="sheriff_transfer", payload={"target": None})
        if phase == "last_words":
            return ActionInput(
                action_type="leave_last_words",
                payload={"words": "好人请复盘票型与前后置位逻辑，稳住轮次。"},
            )
        if phase in {"day_speech", "day_pk_speech"}:
            return ActionInput(
                action_type="day_speak",
                payload={"speech": "暂时过麦，重点听后置位与归票位表态。", "call_vote_target": None},
            )
        if phase in {"day_vote", "day_pk_vote"}:
            return ActionInput(action_type="day_vote", payload={"target": None})
        return ActionInput(
            action_type="post_game_comment",
            payload={"comment": "很精彩的一局推理较量，感谢各位同桌博弈！"},
        )

    # ========================================================================
    # Step Execution: SEQUENTIAL (`apply_action`), SIMULTANEOUS (`resolve_batch`),
    # and SYSTEM_AUTO (`advance_system_phase`)
    # ========================================================================

    def apply_action(
        self,
        state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
        ctx: StepContext,
    ) -> StepResult:
        new_state = copy.deepcopy(state)
        phase = new_state["phase_id"]
        round_no = int(new_state["round"])
        seat = new_state["seats"][seat_id]
        events: list[DomainEventDraft] = []

        if phase == "night_wolf_discuss":
            msg = truncate_text(action.payload.get("message"), MAX_WOLF_CHAT_CHARS)
            sug = action.payload.get("suggest_target")
            chat_item = {
                "round": round_no,
                "seat_id": seat_id,
                "message": msg,
                "suggest_target": sug,
            }
            new_state["wolf_chat"].append(chat_item)
            new_state["night_actions"]["wolf_suggestions"][seat_id] = sug
            wolf_ids = self._all_wolf_seats(new_state)
            sug_note = f"（建议刀 {new_state['seats'][sug]['name']}({sug})）" if sug else ""
            events.append(
                DomainEventDraft(
                    event_type="werewolf.wolf_chat",
                    visibility=VisibilityScope(scope="seats", seat_ids=wolf_ids),
                    actor_seat_id=seat_id,
                    payload=chat_item,
                    summary_text=f"【狼队密谋】{seat['name']}({seat_id})：「{msg}」{sug_note}",
                )
            )
            new_state["wolf_speak_index"] = int(new_state["wolf_speak_index"]) + 1
            if new_state["wolf_speak_index"] < len(new_state["wolf_speak_order"]):
                return self._transition(new_state, "night_wolf_discuss", events)
            return self._transition(new_state, "night_wolf_kill", events)

        if phase in {"sheriff_speech", "sheriff_pk_speech"}:
            speech = truncate_text(action.payload.get("speech"), MAX_SPEECH_CHARS)
            quit_flag = bool(action.payload.get("quit_campaign", False))
            self._consume_truth_serum_if_any(new_state, seat_id)

            if quit_flag:
                if seat_id in new_state["sheriff_candidates"]:
                    new_state["sheriff_candidates"].remove(seat_id)
                if seat_id in new_state["pk_candidates"]:
                    new_state["pk_candidates"].remove(seat_id)
                if seat_id not in new_state["quit_candidates"]:
                    new_state["quit_candidates"].append(seat_id)

            new_state["day_speeches"].append(
                {
                    "round": round_no,
                    "phase_id": phase,
                    "seat_id": seat_id,
                    "speech": speech,
                    "call_vote_target": None,
                }
            )
            quit_tag = "（宣布退水）" if quit_flag else ""
            events.append(
                DomainEventDraft(
                    event_type="werewolf.sheriff_speech",
                    visibility=VisibilityScope(scope="public"),
                    actor_seat_id=seat_id,
                    payload={
                        "round": round_no,
                        "phase_id": phase,
                        "seat_id": seat_id,
                        "speech": speech,
                        "quit_campaign": quit_flag,
                    },
                    summary_text=f"【警上发言】{seat['name']}({seat_id}){quit_tag}：「{speech}」",
                )
            )

            active_cands = (
                new_state["pk_candidates"]
                if phase == "sheriff_pk_speech"
                else new_state["sheriff_candidates"]
            )
            if len(active_cands) == 0:
                new_state["sheriff_election_done"] = True
                new_state["speaking_order"] = []
                new_state["pk_candidates"] = []
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.sheriff_elected",
                        visibility=VisibilityScope(scope="public"),
                        payload={"sheriff_seat": None, "reason": "all_candidates_quit"},
                        summary_text="警上候选人全部退水，本局警徽流失。",
                    )
                )
                return self._transition(new_state, "dawn_announce", events)

            new_state["speak_index"] = int(new_state["speak_index"]) + 1
            # Filter out candidates who already quit if somehow queued later
            while new_state["speak_index"] < len(new_state["speaking_order"]):
                nxt = new_state["speaking_order"][new_state["speak_index"]]
                if nxt in active_cands:
                    break
                new_state["speak_index"] += 1

            if new_state["speak_index"] < len(new_state["speaking_order"]):
                return self._transition(new_state, phase, events)

            # All sheriff speeches completed
            new_state["speaking_order"] = []
            if len(active_cands) == 1:
                winner = active_cands[0]
                new_state["sheriff_seat"] = winner
                new_state["sheriff_election_done"] = True
                new_state["pk_candidates"] = []
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.sheriff_elected",
                        visibility=VisibilityScope(scope="public"),
                        actor_seat_id=winner,
                        payload={"sheriff_seat": winner, "reason": "sole_remaining_candidate"},
                        summary_text=f"{new_state['seats'][winner]['name']}({winner}) 成为唯一警上候选人，自动当选警长！",
                    )
                )
                return self._transition(new_state, "dawn_announce", events)

            voters = self._sheriff_voter_seats(new_state, active_cands)
            if not voters:
                # Everyone is still on stage -> standard tournament rule: badge lost!
                new_state["sheriff_seat"] = None
                new_state["sheriff_election_done"] = True
                new_state["pk_candidates"] = []
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.sheriff_elected",
                        visibility=VisibilityScope(scope="public"),
                        payload={"sheriff_seat": None, "reason": "all_players_on_stage"},
                        summary_text="全员上警无人警下投票，本局警徽流失。",
                    )
                )
                return self._transition(new_state, "dawn_announce", events)

            next_vote_phase = "sheriff_pk_vote" if phase == "sheriff_pk_speech" else "sheriff_vote"
            return self._transition(new_state, next_vote_phase, events)

        if phase == "hunter_shoot":
            target = action.payload.get("target")
            words = truncate_text(action.payload.get("words"), MAX_LAST_WORDS_CHARS)
            new_state["pending_hunter_seat"] = None
            seat["hunter_can_shoot"] = False

            if words:
                new_state["last_words_log"].append(
                    {"round": round_no, "seat_id": seat_id, "words": words}
                )
                new_state["pending_last_words_queue"] = [
                    s for s in new_state["pending_last_words_queue"] if s != seat_id
                ]

            if target is not None:
                t_seat = new_state["seats"][target]
                t_seat["alive"] = False
                t_seat["can_vote"] = False
                t_seat["hunter_can_shoot"] = False
                new_state["true_death_causes"][target] = "hunter_shot"
                new_state["deaths_log"].append(
                    {
                        "seat_id": target,
                        "round": round_no,
                        "phase": "hunter_shoot",
                        "cause": "hunter_shot",
                    }
                )
                words_part = f"：「{words}」" if words else ""
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.hunter_shot",
                        visibility=VisibilityScope(scope="public"),
                        actor_seat_id=seat_id,
                        payload={"hunter": seat_id, "target": target, "words": words},
                        summary_text=(
                            f"【猎人开枪】{seat['name']}({seat_id}) 亮出猎人牌，"
                            f"开枪带走了 {t_seat['name']}({target}){words_part}！"
                        ),
                    )
                )
                raw_out = self._compute_raw_outcome(new_state)
                if raw_out is not None:
                    return self._enter_post_game_or_finish(new_state, raw_out, events)

                if new_state["sheriff_seat"] == target:
                    new_state["pending_sheriff_handover_seat"] = target
                lw_mode = new_state["config"]["last_words_mode"]
                if lw_mode == "all_deaths" or (
                    lw_mode == "first_night_and_exile"
                    and (round_no == 1 or new_state["after_death_next_stage"] == "next_night")
                ):
                    if target not in new_state["pending_last_words_queue"]:
                        new_state["pending_last_words_queue"].append(target)
            else:
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.hunter_shot",
                        visibility=VisibilityScope(scope="public"),
                        actor_seat_id=seat_id,
                        payload={"hunter": seat_id, "target": None, "words": words},
                        summary_text=f"【猎人压枪】{seat['name']}({seat_id}) 选择压枪不发动技能。",
                    )
                )

            return self._advance_post_death_pipeline(new_state, ctx, events)

        if phase == "sheriff_handover":
            target = action.payload.get("target")
            new_state["pending_sheriff_handover_seat"] = None
            new_state["sheriff_seat"] = target
            if target is not None:
                t_name = new_state["seats"][target]["name"]
                summary = f"【警徽移交】{seat['name']}({seat_id}) 将警徽移交给 {t_name}({target})！"
            else:
                summary = f"【撕毁警徽】{seat['name']}({seat_id}) 选择撕毁警徽，本局后续无警长。"
            events.append(
                DomainEventDraft(
                    event_type="werewolf.sheriff_transferred",
                    visibility=VisibilityScope(scope="public"),
                    actor_seat_id=seat_id,
                    payload={"from_seat": seat_id, "to_seat": target},
                    summary_text=summary,
                )
            )
            return self._advance_post_death_pipeline(new_state, ctx, events)

        if phase == "last_words":
            words = truncate_text(action.payload.get("words"), MAX_LAST_WORDS_CHARS)
            if new_state["pending_last_words_queue"] and new_state["pending_last_words_queue"][0] == seat_id:
                new_state["pending_last_words_queue"].pop(0)
            else:
                new_state["pending_last_words_queue"] = [
                    s for s in new_state["pending_last_words_queue"] if s != seat_id
                ]
            new_state["last_words_log"].append(
                {"round": round_no, "seat_id": seat_id, "words": words}
            )
            events.append(
                DomainEventDraft(
                    event_type="werewolf.last_words",
                    visibility=VisibilityScope(scope="public"),
                    actor_seat_id=seat_id,
                    payload={"round": round_no, "seat_id": seat_id, "words": words},
                    summary_text=f"【遗言】{seat['name']}({seat_id})：「{words}」",
                )
            )
            return self._advance_post_death_pipeline(new_state, ctx, events)

        if phase in {"day_speech", "day_pk_speech"}:
            self._consume_truth_serum_if_any(new_state, seat_id)

            if action.action_type == "wolf_explode":
                words = truncate_text(action.payload.get("words"), MAX_LAST_WORDS_CHARS)
                seat["alive"] = False
                seat["can_vote"] = False
                new_state["true_death_causes"][seat_id] = "wolf_exploded"
                new_state["deaths_log"].append(
                    {
                        "seat_id": seat_id,
                        "round": round_no,
                        "phase": phase,
                        "cause": "wolf_exploded",
                    }
                )
                if words:
                    new_state["last_words_log"].append(
                        {"round": round_no, "seat_id": seat_id, "words": words}
                    )
                new_state["speaking_order"] = []
                new_state["speak_index"] = 0
                new_state["pk_candidates"] = []
                words_str = f"：「{words}」" if words else ""
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.wolf_exploded",
                        visibility=VisibilityScope(scope="public"),
                        actor_seat_id=seat_id,
                        payload={"round": round_no, "seat_id": seat_id, "words": words},
                        summary_text=(
                            f"【狼人自爆】{seat['name']}({seat_id}) 突然翻牌自爆{words_str}！"
                            "今日剩余发言与放逐投票全部作废，立即入夜！"
                        ),
                    )
                )
                raw_out = self._compute_raw_outcome(new_state)
                if raw_out is not None:
                    return self._enter_post_game_or_finish(new_state, raw_out, events)
                new_state["after_death_next_stage"] = "next_night"
                if new_state["sheriff_seat"] == seat_id:
                    new_state["pending_sheriff_handover_seat"] = seat_id
                return self._advance_post_death_pipeline(new_state, ctx, events)

            speech = truncate_text(action.payload.get("speech"), MAX_SPEECH_CHARS)
            call_target = action.payload.get("call_vote_target")
            speech_item = {
                "round": round_no,
                "phase_id": phase,
                "seat_id": seat_id,
                "speech": speech,
                "call_vote_target": call_target,
            }
            new_state["day_speeches"].append(speech_item)
            call_str = (
                f"（号票归向 {new_state['seats'][call_target]['name']}({call_target})）"
                if call_target
                else ""
            )
            events.append(
                DomainEventDraft(
                    event_type="werewolf.day_speech",
                    visibility=VisibilityScope(scope="public"),
                    actor_seat_id=seat_id,
                    payload=speech_item,
                    summary_text=f"【圆桌发言】{seat['name']}({seat_id}){call_str}：「{speech}」",
                )
            )
            new_state["speak_index"] = int(new_state["speak_index"]) + 1
            if new_state["speak_index"] < len(new_state["speaking_order"]):
                return self._transition(new_state, phase, events)

            new_state["speaking_order"] = []
            new_state["speak_index"] = 0
            next_v = "day_pk_vote" if phase == "day_pk_speech" else "day_vote"
            return self._transition(new_state, next_v, events)

        if phase == "post_game_chat":
            comment = truncate_text(action.payload.get("comment"), MAX_POST_GAME_CHARS)
            role_zh = get_role_spec(seat["role"]).display_name
            item = {
                "seat_id": seat_id,
                "name": seat["name"],
                "role": seat["role"],
                "role_name": role_zh,
                "faction": seat["faction"],
                "comment": comment,
            }
            new_state["post_game_comments"].append(item)
            events.append(
                DomainEventDraft(
                    event_type="werewolf.post_game_comment",
                    visibility=VisibilityScope(scope="public"),
                    actor_seat_id=seat_id,
                    payload=item,
                    summary_text=f"【赛后复盘】{seat['name']}（{role_zh}）：「{comment}」",
                )
            )
            new_state["speak_index"] = int(new_state["speak_index"]) + 1
            if new_state["speak_index"] < len(new_state["speaking_order"]):
                return self._transition(new_state, "post_game_chat", events)

            new_state["speaking_order"] = []
            new_state["post_game_done"] = True
            pending_raw = new_state.get("pending_outcome")
            outcome = (
                GameOutcome.model_validate(pending_raw)
                if pending_raw is not None
                else (self._compute_raw_outcome(new_state) or self._draw_outcome(new_state))
            )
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

        raise ValueError(f"apply_action is not supported in phase '{phase}'.")

    def resolve_batch(
        self,
        state: dict[str, Any],
        actions: dict[str, ActionInput],
        ctx: StepContext,
    ) -> StepResult:
        new_state = copy.deepcopy(state)
        phase = new_state["phase_id"]
        round_no = int(new_state["round"])
        events: list[DomainEventDraft] = []

        if phase == "night_wolf_kill":
            wolf_votes: dict[str, str | None] = {}
            counts: dict[str, int] = {}
            for sid in self._alive_seats_with_role(new_state, "werewolf"):
                act = actions.get(sid)
                tgt = act.payload.get("target") if act is not None else None
                wolf_votes[sid] = tgt
                if tgt is not None:
                    counts[tgt] = counts.get(tgt, 0) + 1

            if counts:
                top_n = max(counts.values())
                tied = sorted(t for t, n in counts.items() if n == top_n)
                chosen = tied[0] if len(tied) == 1 else ctx.rng.choice(tied)
            else:
                chosen = None

            new_state["night_actions"]["wolf_votes"] = wolf_votes
            new_state["night_actions"]["wolf_target"] = chosen
            wolf_ids = self._all_wolf_seats(new_state)
            target_desc = (
                f"锁定袭击 {new_state['seats'][chosen]['name']}({chosen})"
                if chosen
                else "选择全员空刀"
            )
            events.append(
                DomainEventDraft(
                    event_type="werewolf.wolf_kill_locked",
                    visibility=VisibilityScope(scope="seats", seat_ids=wolf_ids),
                    payload={"round": round_no, "votes": wolf_votes, "target": chosen},
                    summary_text=f"【狼刀锁定】狼队今晚{target_desc}。",
                )
            )
            return self._advance_night_after(new_state, "night_wolf_kill", events)

        if phase == "night_guard":
            guards = self._alive_seats_with_role(new_state, "guard")
            for g_sid in guards:
                act = actions.get(g_sid)
                tgt = act.payload.get("target") if act is not None else None
                new_state["night_actions"]["guard_target"] = tgt
                new_state["seats"][g_sid]["last_guarded"] = tgt
                msg = (
                    f"今晚守护了 {new_state['seats'][tgt]['name']}({tgt})。"
                    if tgt
                    else "今晚选择空守。"
                )
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.guard_protected",
                        visibility=VisibilityScope(scope="seats", seat_ids=[g_sid]),
                        actor_seat_id=g_sid,
                        payload={"round": round_no, "target": tgt},
                        summary_text=f"【守卫守护】你{msg}",
                    )
                )
            return self._advance_night_after(new_state, "night_guard", events)

        if phase == "night_seer":
            seers = self._alive_seats_with_role(new_state, "seer")
            for s_sid in seers:
                act = actions.get(s_sid) or self.default_action(new_state, s_sid)
                tgt = str(act.payload["target"])
                res = (
                    "werewolf"
                    if new_state["seats"][tgt]["faction"] == "werewolf"
                    else "good"
                )
                rec = {"round": round_no, "target": tgt, "result": res}
                new_state["seats"][s_sid]["seer_checks"].append(rec)
                new_state["seer_history"].append(
                    {"round": round_no, "seer": s_sid, "target": tgt, "result": res}
                )
                new_state["night_actions"]["seer_check"] = rec
                label_zh = "查杀（狼人阵营）" if res == "werewolf" else "金水（好人阵营）"
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.seer_result",
                        visibility=VisibilityScope(scope="seats", seat_ids=[s_sid]),
                        actor_seat_id=s_sid,
                        payload=rec,
                        summary_text=(
                            f"【预言家查验】第 {round_no} 夜查验 "
                            f"{new_state['seats'][tgt]['name']}({tgt})：{label_zh}。"
                        ),
                    )
                )
            return self._advance_night_after(new_state, "night_seer", events)

        if phase == "night_witch":
            witches = self._active_witch_seats(new_state)
            for w_sid in witches:
                act = actions.get(w_sid) or self.default_action(new_state, w_sid)
                w_act = str(act.payload.get("action", "pass"))
                w_tgt = act.payload.get("target")
                w_seat = new_state["seats"][w_sid]

                if w_act == "save":
                    w_tgt = new_state["night_actions"].get("wolf_target")
                    w_seat["has_antidote"] = False
                    summary = f"【女巫解药】你使用解药救治了 {new_state['seats'][w_tgt]['name']}({w_tgt})。"
                elif w_act == "poison" and w_tgt:
                    w_seat["has_poison"] = False
                    summary = f"【女巫毒药】你对 {new_state['seats'][w_tgt]['name']}({w_tgt}) 洒下了毒药。"
                else:
                    w_act = "pass"
                    w_tgt = None
                    summary = "【女巫闭眼】你今晚选择保留药水不用。"

                new_state["night_actions"]["witch_action"] = w_act
                new_state["night_actions"]["witch_target"] = w_tgt
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.witch_acted",
                        visibility=VisibilityScope(scope="seats", seat_ids=[w_sid]),
                        actor_seat_id=w_sid,
                        payload={"round": round_no, "action": w_act, "target": w_tgt},
                        summary_text=summary,
                    )
                )
            return self._advance_night_after(new_state, "night_witch", events)

        if phase == "sheriff_signup":
            cands: list[str] = []
            for sid in self._alive_seat_ids(new_state):
                act = actions.get(sid)
                if act is not None and bool(act.payload.get("run")):
                    cands.append(sid)

            new_state["sheriff_candidates"] = cands
            new_state["quit_candidates"] = []
            new_state["pk_candidates"] = []
            cand_names = (
                "、".join(f"{new_state['seats'][c]['name']}({c})" for c in cands)
                if cands
                else "无人上警"
            )
            events.append(
                DomainEventDraft(
                    event_type="werewolf.sheriff_signup_resolved",
                    visibility=VisibilityScope(scope="public"),
                    payload={"candidates": cands},
                    summary_text=f"【上警结果】本局上警竞选玩家：{cand_names}。",
                )
            )

            if len(cands) == 0:
                new_state["sheriff_seat"] = None
                new_state["sheriff_election_done"] = True
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.sheriff_elected",
                        visibility=VisibilityScope(scope="public"),
                        payload={"sheriff_seat": None, "reason": "no_candidates"},
                        summary_text="无人报名上警，本局警徽流失。",
                    )
                )
                return self._transition(new_state, "dawn_announce", events)

            if len(cands) == 1:
                winner = cands[0]
                new_state["sheriff_seat"] = winner
                new_state["sheriff_election_done"] = True
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.sheriff_elected",
                        visibility=VisibilityScope(scope="public"),
                        actor_seat_id=winner,
                        payload={"sheriff_seat": winner, "reason": "single_candidate"},
                        summary_text=f"仅 {new_state['seats'][winner]['name']}({winner}) 一人上警，直接当选警长！",
                    )
                )
                return self._transition(new_state, "dawn_announce", events)

            start_idx = ctx.rng.randrange(len(cands))
            ordered = cands[start_idx:] + cands[:start_idx]
            new_state["speaking_order"] = ordered
            new_state["speak_index"] = 0
            return self._transition(new_state, "sheriff_speech", events)

        if phase in {"sheriff_vote", "sheriff_pk_vote"}:
            is_pk = phase == "sheriff_pk_vote"
            cands = (
                list(new_state["pk_candidates"])
                if is_pk
                else list(new_state["sheriff_candidates"])
            )
            voters = self._sheriff_voter_seats(new_state, cands)
            votes: dict[str, str | None] = {}
            tallies: dict[str, float] = {}
            for sid in voters:
                act = actions.get(sid)
                tgt = act.payload.get("target") if act is not None else None
                if tgt not in cands:
                    tgt = None
                votes[sid] = tgt
                if tgt is not None:
                    tallies[tgt] = tallies.get(tgt, 0.0) + 1.0

            top_targets: list[str] = []
            if tallies:
                max_v = max(tallies.values())
                top_targets = [c for c in cands if abs(tallies.get(c, 0.0) - max_v) < 1e-6]
            else:
                top_targets = list(cands)

            winner_sid = top_targets[0] if len(top_targets) == 1 and tallies else None
            kind = "sheriff_pk" if is_pk else "sheriff"
            vote_rec = {
                "round": round_no,
                "kind": kind,
                "votes": votes,
                "sheriff_seat": None,
                "tallies": tallies,
                "result": winner_sid,
                "anonymous": False,
            }
            new_state["vote_history"].append(vote_rec)
            events.append(
                DomainEventDraft(
                    event_type="werewolf.vote_resolved",
                    visibility=VisibilityScope(scope="public"),
                    payload=vote_rec,
                    summary_text=(
                        f"【警长投票】计票完成："
                        + (
                            f"{new_state['seats'][winner_sid]['name']}({winner_sid}) 胜出！"
                            if winner_sid
                            else f"{'、'.join(top_targets)} 平票！"
                        )
                    ),
                )
            )

            if winner_sid is not None:
                new_state["sheriff_seat"] = winner_sid
                new_state["sheriff_election_done"] = True
                new_state["pk_candidates"] = []
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.sheriff_elected",
                        visibility=VisibilityScope(scope="public"),
                        actor_seat_id=winner_sid,
                        payload={"sheriff_seat": winner_sid, "tallies": tallies},
                        summary_text=f"【警长当选】{new_state['seats'][winner_sid]['name']}({winner_sid}) 正式当选本局警长（拥有 1.5 票放逐权重）！",
                    )
                )
                return self._transition(new_state, "dawn_announce", events)

            if not is_pk and new_state["config"].get("enable_pk_vote", True) and len(top_targets) >= 2:
                new_state["pk_candidates"] = top_targets
                new_state["speaking_order"] = list(top_targets)
                new_state["speak_index"] = 0
                return self._transition(new_state, "sheriff_pk_speech", events)

            new_state["sheriff_seat"] = None
            new_state["sheriff_election_done"] = True
            new_state["pk_candidates"] = []
            events.append(
                DomainEventDraft(
                    event_type="werewolf.sheriff_elected",
                    visibility=VisibilityScope(scope="public"),
                    payload={"sheriff_seat": None, "reason": "pk_tie_badge_lost"},
                    summary_text="警长竞选再度平票，本局警徽流失。",
                )
            )
            return self._transition(new_state, "dawn_announce", events)

        if phase in {"day_vote", "day_pk_vote"}:
            is_pk = phase == "day_pk_vote"
            voters = self._day_voter_seats(new_state, pk_only=is_pk)
            valid_targets = (
                set(new_state["pk_candidates"]) if is_pk else set(self._alive_seat_ids(new_state))
            )
            collected: dict[str, str | None] = {}
            for sid in voters:
                act = actions.get(sid)
                tgt = act.payload.get("target") if act is not None else None
                if tgt not in valid_targets:
                    tgt = None
                collected[sid] = tgt

            new_state["pending_votes"] = collected
            new_state["pending_vote_kind"] = "exile_pk" if is_pk else "exile"
            return self._transition(new_state, "exile_resolve", events)

        raise ValueError(f"resolve_batch is not supported in phase '{phase}'.")

    def advance_system_phase(self, state: dict[str, Any], ctx: StepContext) -> StepResult:
        new_state = copy.deepcopy(state)
        phase = new_state["phase_id"]
        round_no = int(new_state["round"])
        events: list[DomainEventDraft] = []

        if phase == "dawn_resolve":
            night = new_state["night_actions"]
            blood_moon = bool(new_state["god_flags"].get("blood_moon", False))
            miracle = bool(new_state["god_flags"].get("guardian_miracle", False))

            # Consume tonight's night-scoped God flags & effects
            new_state["god_flags"]["blood_moon"] = False
            new_state["god_flags"]["guardian_miracle"] = False
            new_state["active_effects"] = [
                e
                for e in new_state.get("active_effects", [])
                if e.get("effect_id") not in {"blood_moon", "guardian_miracle"}
            ]

            deaths_by_seat: dict[str, str] = {}
            if not miracle:
                w_target = night.get("wolf_target")
                if w_target is not None and new_state["seats"][w_target]["alive"]:
                    is_guarded = (not blood_moon) and (night.get("guard_target") == w_target)
                    is_saved = (not blood_moon) and (night.get("witch_action") == "save")
                    if is_guarded and is_saved:
                        if new_state["config"].get("same_guard_save_dies", True):
                            deaths_by_seat[w_target] = "milk_pierce"
                    elif not is_guarded and not is_saved:
                        deaths_by_seat[w_target] = "wolf_kill"

                if night.get("witch_action") == "poison":
                    p_target = night.get("witch_target")
                    if p_target is not None and new_state["seats"][p_target]["alive"]:
                        # Poison ignores guard and overrides cause so poison_blocks_hunter holds!
                        deaths_by_seat[p_target] = "witch_poison"

            ordered_deaths = [
                {"seat_id": sid, "true_cause": deaths_by_seat[sid]}
                for sid in new_state["seat_order"]
                if sid in deaths_by_seat
            ]
            new_state["pending_night_deaths"] = ordered_deaths
            new_state["time_of_day"] = "day"

            # Standard tournament order: Round 1 Sheriff election runs BEFORE revealing night deaths!
            if round_no == 1 and new_state["sheriff_enabled"] and not new_state["sheriff_election_done"]:
                return self._transition(new_state, "sheriff_signup", events)

            return self._transition(new_state, "dawn_announce", events)

        if phase == "dawn_announce":
            new_state["time_of_day"] = "day"
            pending_deaths: list[dict[str, str]] = list(new_state.get("pending_night_deaths", []))
            new_state["pending_night_deaths"] = []
            dead_sids: list[str] = []

            for item in pending_deaths:
                sid = item["seat_id"]
                cause = item["true_cause"]
                seat = new_state["seats"][sid]
                if not seat["alive"]:
                    continue
                seat["alive"] = False
                seat["can_vote"] = False
                if cause == "witch_poison":
                    seat["hunter_can_shoot"] = False
                new_state["true_death_causes"][sid] = cause
                new_state["deaths_log"].append(
                    {
                        "seat_id": sid,
                        "round": round_no,
                        "phase": "dawn_announce",
                        "cause": "night_death",
                    }
                )
                dead_sids.append(sid)
                # If an elected Round 1 sheriff died on Night 1, trigger badge handover!
                if sid in new_state["sheriff_candidates"]:
                    new_state["sheriff_candidates"].remove(sid)

            new_state["last_night_dead_seats"] = list(dead_sids)
            if dead_sids:
                names = "、".join(f"{new_state['seats'][s]['name']}({s})" for s in dead_sids)
                summary = f"【黎明死讯】天亮了，昨夜倒牌出局的是：{names}。"
            else:
                summary = "【平安夜】天亮了，昨夜无人倒牌，全员平安！"

            events.append(
                DomainEventDraft(
                    event_type="werewolf.dawn_announced",
                    visibility=VisibilityScope(scope="public"),
                    payload={"round": round_no, "dead_seats": dead_sids, "peaceful": not dead_sids},
                    summary_text=summary,
                )
            )

            raw_out = self._compute_raw_outcome(new_state)
            if raw_out is not None:
                return self._enter_post_game_or_finish(new_state, raw_out, events)

            new_state["after_death_next_stage"] = "day_discussion"
            lw_mode = new_state["config"]["last_words_mode"]
            for item in pending_deaths:
                sid = item["seat_id"]
                cause = item["true_cause"]
                seat = new_state["seats"][sid]
                if seat["role"] == "hunter" and cause != "witch_poison":
                    seat["hunter_can_shoot"] = True
                    new_state["pending_hunter_seat"] = sid
                if new_state["sheriff_seat"] == sid:
                    new_state["pending_sheriff_handover_seat"] = sid
                if lw_mode == "all_deaths" or (lw_mode == "first_night_and_exile" and round_no == 1):
                    if sid not in new_state["pending_last_words_queue"]:
                        new_state["pending_last_words_queue"].append(sid)

            return self._advance_post_death_pipeline(new_state, ctx, events)

        if phase == "exile_resolve":
            votes: dict[str, str | None] = dict(new_state.get("pending_votes", {}))
            kind = str(new_state.get("pending_vote_kind") or "exile")
            is_pk = kind == "exile_pk"
            new_state["pending_votes"] = {}
            new_state["pending_vote_kind"] = None

            sheriff_sid = new_state.get("sheriff_seat")
            anonymous = bool(new_state["god_flags"].get("mist_vote", False))
            if anonymous:
                new_state["god_flags"]["mist_vote"] = False
                new_state["active_effects"] = [
                    e for e in new_state.get("active_effects", []) if e.get("effect_id") != "mist_vote"
                ]

            tallies: dict[str, float] = {}
            for voter, tgt in votes.items():
                if tgt is None:
                    continue
                weight = 1.5 if voter == sheriff_sid else 1.0
                tallies[tgt] = round(tallies.get(tgt, 0.0) + weight, 2)

            top_targets: list[str] = []
            if tallies:
                max_v = max(tallies.values())
                top_targets = [
                    sid for sid in new_state["seat_order"] if sid in tallies and abs(tallies[sid] - max_v) < 1e-6
                ]

            exiled_sid = top_targets[0] if len(top_targets) == 1 else None
            stored_rec = {
                "round": round_no,
                "kind": kind,
                "votes": votes,
                "sheriff_seat": sheriff_sid,
                "tallies": tallies,
                "result": exiled_sid,
                "anonymous": anonymous,
            }
            new_state["vote_history"].append(stored_rec)

            public_event_payload = {
                **stored_rec,
                "votes": {} if anonymous else votes,
            }
            if exiled_sid is not None:
                ex_name = new_state["seats"][exiled_sid]["name"]
                v_summary = f"【放逐计票】{'（迷雾匿票）' if anonymous else ''}{ex_name}({exiled_sid}) 以 {tallies[exiled_sid]:g} 票被放逐！"
            elif len(top_targets) >= 2:
                tied_names = "、".join(f"{new_state['seats'][s]['name']}({s})" for s in top_targets)
                v_summary = f"【放逐平票】{tied_names} 票数持平（{max(tallies.values()):g} 票）！"
            else:
                v_summary = "【全员弃票】今日无人得票，平安日直接入夜。"

            events.append(
                DomainEventDraft(
                    event_type="werewolf.vote_resolved",
                    visibility=VisibilityScope(scope="public"),
                    payload=public_event_payload,
                    summary_text=v_summary,
                )
            )

            # Tie handling -> PK or peaceful day
            if exiled_sid is None:
                if (
                    not is_pk
                    and len(top_targets) >= 2
                    and new_state["config"].get("enable_pk_vote", True)
                ):
                    new_state["pk_candidates"] = top_targets
                    new_state["speaking_order"] = list(top_targets)
                    new_state["speak_index"] = 0
                    return self._transition(new_state, "day_pk_speech", events)

                new_state["pk_candidates"] = []
                return self._enter_night(new_state, round_no=round_no + 1, events=events)

            new_state["pk_candidates"] = []
            ex_seat = new_state["seats"][exiled_sid]

            # Idiot first-time exile reveal!
            if ex_seat["role"] == "idiot" and not ex_seat["idiot_revealed"]:
                ex_seat["idiot_revealed"] = True
                ex_seat["can_vote"] = False
                if exiled_sid not in new_state["revealed_idiots"]:
                    new_state["revealed_idiots"].append(exiled_sid)
                events.append(
                    DomainEventDraft(
                        event_type="werewolf.idiot_revealed",
                        visibility=VisibilityScope(scope="public"),
                        actor_seat_id=exiled_sid,
                        payload={"round": round_no, "seat_id": exiled_sid},
                        summary_text=(
                            f"【白痴翻牌】{ex_seat['name']}({exiled_sid}) 翻开底牌亮明【白痴】身份，"
                            "免于放逐死亡！后续失去投票权，保留发言权。"
                        ),
                    )
                )
                return self._enter_night(new_state, round_no=round_no + 1, events=events)

            # Standard exile death
            ex_seat["alive"] = False
            ex_seat["can_vote"] = False
            new_state["true_death_causes"][exiled_sid] = "exiled"
            new_state["deaths_log"].append(
                {
                    "seat_id": exiled_sid,
                    "round": round_no,
                    "phase": phase,
                    "cause": "exiled",
                }
            )

            raw_out = self._compute_raw_outcome(new_state)
            if raw_out is not None:
                return self._enter_post_game_or_finish(new_state, raw_out, events)

            new_state["after_death_next_stage"] = "next_night"
            if ex_seat["role"] == "hunter":
                ex_seat["hunter_can_shoot"] = True
                new_state["pending_hunter_seat"] = exiled_sid
            if new_state["sheriff_seat"] == exiled_sid:
                new_state["pending_sheriff_handover_seat"] = exiled_sid
            if exiled_sid not in new_state["pending_last_words_queue"]:
                new_state["pending_last_words_queue"].append(exiled_sid)

            return self._advance_post_death_pipeline(new_state, ctx, events)

        if phase == "game_over":
            out = self.check_outcome(new_state) or self._draw_outcome(new_state)
            return StepResult(state=new_state, events=events, outcome=out)

        raise ValueError(f"advance_system_phase is not supported in phase '{phase}'.")

    # ========================================================================
    # God Cards, Views & Outcome Evaluation
    # ========================================================================

    def apply_god_card(
        self,
        state: dict[str, Any],
        card_id: str,
        params: dict[str, Any],
        ctx: StepContext,
    ) -> StepResult:
        return execute_god_card(state, card_id, params, ctx)

    def render_view(self, state: dict[str, Any], viewer: str) -> ViewProjection:
        round_no = int(state["round"])
        phase_id = str(state["phase_id"])
        phase_label = str(state.get("phase_label") or PHASE_LABELS.get(phase_id, phase_id))
        seat_order: list[str] = list(state["seat_order"])
        seats = state["seats"]

        # Do not leak pending Round 1 night deaths before dawn_announce!
        alive_seats = [sid for sid in seat_order if seats[sid]["alive"]]
        dead_seats = [sid for sid in seat_order if not seats[sid]["alive"]]

        outcome_decided = (
            state.get("pending_outcome") is not None or state.get("outcome") is not None
        )
        final_roles: dict[str, dict[str, str]] | None = None
        public_outcome: dict[str, Any] | None = None
        if outcome_decided:
            final_roles = {
                sid: {
                    "role": seats[sid]["role"],
                    "role_name": get_role_spec(seats[sid]["role"]).display_name,
                    "faction": seats[sid]["faction"],
                }
                for sid in seat_order
            }
            public_outcome = copy.deepcopy(state.get("outcome") or state.get("pending_outcome"))

        # Never expose wolf speaking order on public_board during night_wolf_discuss!
        if phase_id in {
            "sheriff_speech",
            "sheriff_pk_speech",
            "day_speech",
            "day_pk_speech",
            "post_game_chat",
        }:
            pub_speaking_order = list(state.get("speaking_order", []))
            idx = int(state.get("speak_index", 0))
            pub_current_speaker = (
                pub_speaking_order[idx] if 0 <= idx < len(pub_speaking_order) else None
            )
        elif phase_id == "hunter_shoot":
            h_sid = state.get("pending_hunter_seat")
            pub_speaking_order = [h_sid] if h_sid else []
            pub_current_speaker = h_sid
        elif phase_id == "sheriff_handover":
            sh_sid = state.get("pending_sheriff_handover_seat")
            pub_speaking_order = [sh_sid] if sh_sid else []
            pub_current_speaker = sh_sid
        elif phase_id == "last_words":
            lw_q = list(state.get("pending_last_words_queue", []))
            pub_speaking_order = lw_q
            pub_current_speaker = lw_q[0] if lw_q else None
        else:
            pub_speaking_order = []
            pub_current_speaker = None

        is_god = viewer == "god"
        vote_history_view: list[dict[str, Any]] = []
        for vh in state.get("vote_history", []):
            if vh.get("anonymous") and not is_god:
                vote_history_view.append({**copy.deepcopy(vh), "votes": {}})
            else:
                vote_history_view.append(copy.deepcopy(vh))

        public_board: dict[str, Any] = {
            "round": round_no,
            "time_of_day": state["time_of_day"],
            "phase_id": phase_id,
            "phase_label": phase_label,
            "preset_id": state["config"]["preset_id"],
            "win_condition": state["config"]["win_condition"],
            "role_counts": dict(state["config"]["role_counts"]),
            "seat_order": seat_order,
            "alive_seats": alive_seats,
            "dead_seats": dead_seats,
            "deaths_log": copy.deepcopy(state["deaths_log"]),
            "sheriff_seat": state["sheriff_seat"],
            "sheriff_candidates": list(state["sheriff_candidates"]),
            "quit_candidates": list(state["quit_candidates"]),
            "revealed_idiots": list(state["revealed_idiots"]),
            "speaking_order": pub_speaking_order,
            "current_speaker": pub_current_speaker,
            "pk_candidates": list(state["pk_candidates"]),
            "day_speeches": copy.deepcopy(state["day_speeches"]),
            "vote_history": vote_history_view,
            "last_words_log": copy.deepcopy(state["last_words_log"]),
            "post_game_comments": [
                {
                    "seat_id": c["seat_id"],
                    "role": c["role"],
                    "faction": c["faction"],
                    "comment": c["comment"],
                }
                for c in state.get("post_game_comments", [])
            ],
            "active_effects": copy.deepcopy(state["active_effects"]),
            "final_roles": final_roles,
            "outcome": public_outcome,
        }

        if is_god:
            night = state["night_actions"]
            god_private: dict[str, Any] = {
                "all_seats": {
                    sid: {
                        "role": seats[sid]["role"],
                        "role_name": get_role_spec(seats[sid]["role"]).display_name,
                        "faction": seats[sid]["faction"],
                        "alive": seats[sid]["alive"],
                        "can_vote": seats[sid]["can_vote"],
                    }
                    for sid in seat_order
                },
                "wolf_chat": copy.deepcopy(state["wolf_chat"]),
                "night_intentions": {
                    "round": night.get("round", round_no),
                    "wolf_votes": dict(night.get("wolf_votes") or night.get("wolf_suggestions") or {}),
                    "wolf_target": night.get("wolf_target"),
                    "guard_target": night.get("guard_target"),
                    "seer_check": copy.deepcopy(night.get("seer_check")),
                    "witch_action": night.get("witch_action"),
                    "witch_target": night.get("witch_target"),
                },
                "potions": {
                    sid: {
                        "has_antidote": bool(seats[sid]["has_antidote"]),
                        "has_poison": bool(seats[sid]["has_poison"]),
                    }
                    for sid in seat_order
                    if seats[sid]["role"] == "witch"
                },
                "guard_history": {
                    sid: seats[sid]["last_guarded"]
                    for sid in seat_order
                    if seats[sid]["role"] == "guard"
                },
                "seer_history": copy.deepcopy(state["seer_history"]),
                "true_death_causes": dict(state["true_death_causes"]),
            }
            return ViewProjection(
                viewer="god",
                game_id="werewolf",
                round_no=round_no,
                phase_id=phase_id,
                phase_label=phase_label,
                public_board=public_board,
                private_state=god_private,
            )

        # Strictly isolated per-seat private view
        seat = seats[viewer]
        role_id = seat["role"]
        spec = get_role_spec(role_id)

        teammates = (
            [sid for sid in seat_order if sid != viewer and seats[sid]["role"] == "werewolf"]
            if role_id == "werewolf"
            else []
        )
        wolf_chat = copy.deepcopy(state["wolf_chat"]) if role_id == "werewolf" else []
        if role_id == "werewolf" and state["time_of_day"] == "night":
            raw_wv = state["night_actions"].get("wolf_votes") or state["night_actions"].get("wolf_suggestions") or {}
            wolf_votes_tonight: dict[str, str | None] = dict(raw_wv)
        else:
            wolf_votes_tonight = {}

        seer_checks = copy.deepcopy(seat["seer_checks"]) if role_id == "seer" else []

        witch_state: dict[str, Any] | None = None
        if role_id == "witch":
            has_anti = bool(seat["has_antidote"])
            tonight_target = (
                state["night_actions"].get("wolf_target")
                if (phase_id == "night_witch" and has_anti)
                else None
            )
            witch_state = {
                "has_antidote": has_anti,
                "has_poison": bool(seat["has_poison"]),
                "tonight_wolf_target": tonight_target,
                "can_self_save": self._can_witch_save_tonight(state, viewer),
            }

        guard_state: dict[str, Any] | None = (
            {"last_guarded": seat["last_guarded"]} if role_id == "guard" else None
        )
        hunter_state: dict[str, Any] | None = (
            {"can_shoot": bool(seat["hunter_can_shoot"])} if role_id == "hunter" else None
        )

        seat_private: dict[str, Any] = {
            "role": role_id,
            "role_name": spec.display_name,
            "faction": spec.faction,
            "alive": bool(seat["alive"]),
            "can_vote": bool(seat["can_vote"]),
            "teammates": teammates,
            "wolf_chat": wolf_chat,
            "wolf_votes_tonight": wolf_votes_tonight,
            "seer_checks": seer_checks,
            "witch_state": witch_state,
            "guard_state": guard_state,
            "hunter_state": hunter_state,
        }
        if seat.get("truth_serum_prompt"):
            seat_private["truth_serum_prompt"] = seat["truth_serum_prompt"]

        view_phase_id = phase_id
        view_phase_label = phase_label
        if state.get("time_of_day") == "night":
            policy = self.get_turn_policy(state)
            if viewer not in policy.expected_seats:
                view_phase_id = "night"
                view_phase_label = "暗夜降临（请闭眼）"
                public_board["phase_id"] = view_phase_id
                public_board["phase_label"] = view_phase_label
                public_board["speaking_order"] = []
                public_board["current_speaker"] = None

        return ViewProjection(
            viewer=viewer,
            game_id="werewolf",
            round_no=round_no,
            phase_id=view_phase_id,
            phase_label=view_phase_label,
            public_board=public_board,
            private_state=seat_private,
        )

    def check_outcome(self, state: dict[str, Any]) -> GameOutcome | None:
        if state.get("outcome") is not None:
            return GameOutcome.model_validate(state["outcome"])
        if state.get("phase_id") == "post_game_chat":
            return None
        # Never prematurely end during unannounced Night / Sheriff Round 1 before dawn_announce!
        if state.get("pending_night_deaths"):
            return None
        return self._compute_raw_outcome(state)

    # ========================================================================
    # Internal Helpers & State Transitions
    # ========================================================================

    def _enter_night(
        self,
        state: dict[str, Any],
        *,
        round_no: int,
        events: list[DomainEventDraft],
    ) -> StepResult:
        max_rounds = int(state["config"].get("max_rounds", 20))
        if round_no > max_rounds:
            draw = self._draw_outcome(state)
            return self._enter_post_game_or_finish(state, draw, events)

        state["round"] = round_no
        state["time_of_day"] = "night"
        state["speaking_order"] = []
        state["speak_index"] = 0
        state["pk_candidates"] = []
        state["night_actions"] = self._empty_night_actions(round_no)

        events.append(
            DomainEventDraft(
                event_type="werewolf.night_started",
                visibility=VisibilityScope(scope="public"),
                payload={"round": round_no},
                summary_text=f"第 {round_no} 夜降临，天黑请闭眼。",
            )
        )

        alive_wolves = self._alive_seats_with_role(state, "werewolf")
        if len(alive_wolves) >= 2:
            state["wolf_speak_order"] = list(alive_wolves)
            state["wolf_speak_index"] = 0
            return self._transition(state, "night_wolf_discuss", events)

        state["wolf_speak_order"] = []
        state["wolf_speak_index"] = 0
        return self._transition(state, "night_wolf_kill", events)

    def _advance_night_after(
        self,
        state: dict[str, Any],
        completed_phase: str,
        events: list[DomainEventDraft],
    ) -> StepResult:
        order = ["night_wolf_kill", "night_guard", "night_seer", "night_witch", "dawn_resolve"]
        start_idx = order.index(completed_phase) + 1
        for candidate in order[start_idx:]:
            if candidate == "night_guard" and not self._alive_seats_with_role(state, "guard"):
                continue
            if candidate == "night_seer" and not self._alive_seats_with_role(state, "seer"):
                continue
            if candidate == "night_witch" and not self._active_witch_seats(state):
                continue
            return self._transition(state, candidate, events)
        return self._transition(state, "dawn_resolve", events)

    def _advance_post_death_pipeline(
        self,
        state: dict[str, Any],
        ctx: StepContext,
        events: list[DomainEventDraft],
    ) -> StepResult:
        raw_out = self._compute_raw_outcome(state)
        if raw_out is not None:
            return self._enter_post_game_or_finish(state, raw_out, events)

        if state.get("pending_hunter_seat"):
            return self._transition(state, "hunter_shoot", events)

        if state.get("pending_sheriff_handover_seat"):
            return self._transition(state, "sheriff_handover", events)

        if state.get("pending_last_words_queue"):
            return self._transition(state, "last_words", events)

        if state.get("after_death_next_stage") == "next_night":
            return self._enter_night(state, round_no=int(state["round"]) + 1, events=events)

        return self._enter_day_speech(state, ctx, events)

    def _enter_day_speech(
        self,
        state: dict[str, Any],
        ctx: StepContext,
        events: list[DomainEventDraft],
    ) -> StepResult:
        state["time_of_day"] = "day"
        state["pk_candidates"] = []
        order = self._compute_day_speaking_order(state, ctx)
        state["speaking_order"] = order
        state["speak_index"] = 0
        return self._transition(state, "day_speech", events)

    def _compute_day_speaking_order(self, state: dict[str, Any], ctx: StepContext) -> list[str]:
        """Order alive speakers around the circle; if Sheriff is alive, Sheriff ALWAYS speaks LAST (归票位)."""
        seat_order: list[str] = state["seat_order"]
        alive_set = set(self._alive_seat_ids(state))
        n = len(seat_order)
        sheriff = state.get("sheriff_seat")

        if sheriff and sheriff in alive_set:
            sh_idx = seat_order.index(sheriff)
            # Alternate clockwise on odd rounds and counter-clockwise on even rounds, Sheriff always last!
            step = 1 if int(state["round"]) % 2 == 1 else -1
            ordered: list[str] = []
            for offset in range(1, n):
                sid = seat_order[(sh_idx + step * offset) % n]
                if sid in alive_set and sid != sheriff:
                    ordered.append(sid)
            ordered.append(sheriff)
            return ordered

        last_dead: list[str] = state.get("last_night_dead_seats", [])
        if last_dead and last_dead[0] in seat_order:
            start_idx = (seat_order.index(last_dead[0]) + 1) % n
        else:
            start_idx = ctx.rng.randrange(n)

        return [
            seat_order[(start_idx + offset) % n]
            for offset in range(n)
            if seat_order[(start_idx + offset) % n] in alive_set
        ]

    def _enter_post_game_or_finish(
        self,
        state: dict[str, Any],
        outcome: GameOutcome,
        events: list[DomainEventDraft],
    ) -> StepResult:
        state["pending_hunter_seat"] = None
        state["pending_sheriff_handover_seat"] = None
        state["pending_last_words_queue"] = []
        state["pk_candidates"] = []
        state["time_of_day"] = "after"

        if state["config"].get("enable_post_game_chat", True) and not state.get("post_game_done", False):
            state["pending_outcome"] = outcome.model_dump(mode="json")
            state["speaking_order"] = list(state["seat_order"])
            state["speak_index"] = 0
            return self._transition(state, "post_game_chat", events)

        state["outcome"] = outcome.model_dump(mode="json")
        state["speaking_order"] = []
        state["phase_id"] = "game_over"
        state["phase_label"] = PHASE_LABELS["game_over"]
        return StepResult(
            state=state,
            events=events,
            next_phase=PhaseTransition(
                round_no=int(state["round"]),
                phase_id="game_over",
                phase_label=PHASE_LABELS["game_over"],
            ),
            outcome=outcome,
        )

    def _compute_raw_outcome(self, state: dict[str, Any]) -> GameOutcome | None:
        seats = state["seats"]
        seat_order: list[str] = state["seat_order"]
        wolves_all = [sid for sid in seat_order if seats[sid]["faction"] == "werewolf"]
        good_all = [sid for sid in seat_order if seats[sid]["faction"] == "villager"]

        alive_wolves = [sid for sid in wolves_all if seats[sid]["alive"]]
        alive_gods = [
            sid
            for sid in good_all
            if seats[sid]["alive"] and ROLE_REGISTRY[seats[sid]["role"]].category == "god"
        ]
        alive_villagers = [
            sid
            for sid in good_all
            if seats[sid]["alive"] and seats[sid]["role"] == "villager"
        ]
        alive_good = [sid for sid in good_all if seats[sid]["alive"]]

        if len(alive_wolves) == 0:
            return self._build_outcome(
                state=state,
                winner_seats=good_all,
                winner_factions=["villager"],
                win_code="VILLAGER_WIN_ALL_WOLVES_OUT",
                reason="全部狼人已出局，好人阵营获胜！",
            )

        win_cond = state["config"].get("win_condition", "slaughter_side")
        if win_cond == "slaughter_side":
            if len(alive_gods) == 0:
                return self._build_outcome(
                    state=state,
                    winner_seats=wolves_all,
                    winner_factions=["werewolf"],
                    win_code="WEREWOLF_WIN_SLAUGHTER_GODS",
                    reason="好人神职阵营全部倒牌（屠神达成），狼人阵营获胜！",
                )
            if len(alive_villagers) == 0:
                return self._build_outcome(
                    state=state,
                    winner_seats=wolves_all,
                    winner_factions=["werewolf"],
                    win_code="WEREWOLF_WIN_SLAUGHTER_VILLAGERS",
                    reason="平民阵营全部倒牌（屠民达成），狼人阵营获胜！",
                )

        if len(alive_good) == 0:
            return self._build_outcome(
                state=state,
                winner_seats=wolves_all,
                winner_factions=["werewolf"],
                win_code="WEREWOLF_WIN_SLAUGHTER_ALL",
                reason="全部好人已出局（屠城达成），狼人阵营获胜！",
            )

        return None

    def _build_outcome(
        self,
        *,
        state: dict[str, Any],
        winner_seats: list[str],
        winner_factions: list[str],
        win_code: str,
        reason: str,
    ) -> GameOutcome:
        winner_set = set(winner_seats)
        scores = {sid: (1.0 if sid in winner_set else 0.0) for sid in state["seat_order"]}
        seats = state["seats"]
        return GameOutcome(
            winner_seats=winner_seats,
            winner_factions=winner_factions,
            reason=reason,
            scores=scores,
            summary_stats={
                "win_code": win_code,
                "rounds_played": int(state["round"]),
                "preset_id": state["config"]["preset_id"],
                "win_condition": state["config"]["win_condition"],
                "sheriff_seat": state["sheriff_seat"],
                "roles": {
                    sid: {
                        "role": seats[sid]["role"],
                        "role_name": get_role_spec(seats[sid]["role"]).display_name,
                        "faction": seats[sid]["faction"],
                        "alive": seats[sid]["alive"],
                    }
                    for sid in state["seat_order"]
                },
            },
        )

    def _draw_outcome(self, state: dict[str, Any]) -> GameOutcome:
        return self._build_outcome(
            state=state,
            winner_seats=[],
            winner_factions=[],
            win_code="MAX_ROUNDS_DRAW",
            reason="达到最大回合上限，本局判定平局。",
        )

    @staticmethod
    def _transition(
        state: dict[str, Any],
        next_phase_id: str,
        events: list[DomainEventDraft],
    ) -> StepResult:
        label = PHASE_LABELS.get(next_phase_id, next_phase_id)
        state["phase_id"] = next_phase_id
        state["phase_label"] = label
        return StepResult(
            state=state,
            events=events,
            next_phase=PhaseTransition(
                round_no=int(state["round"]),
                phase_id=next_phase_id,
                phase_label=label,
            ),
        )

    @staticmethod
    def _consume_truth_serum_if_any(state: dict[str, Any], seat_id: str) -> None:
        seat = state["seats"][seat_id]
        if seat.get("truth_serum_prompt"):
            seat["truth_serum_prompt"] = None
            still_any = any(
                s.get("truth_serum_prompt") for s in state["seats"].values()
            )
            if not still_any:
                state["active_effects"] = [
                    e
                    for e in state.get("active_effects", [])
                    if e.get("effect_id") != "truth_serum"
                ]

    @staticmethod
    def _alive_seat_ids(state: dict[str, Any]) -> list[str]:
        seats = state["seats"]
        return [sid for sid in state["seat_order"] if seats[sid]["alive"]]

    @staticmethod
    def _all_wolf_seats(state: dict[str, Any]) -> list[str]:
        seats = state["seats"]
        return [sid for sid in state["seat_order"] if seats[sid]["role"] == "werewolf"]

    @staticmethod
    def _alive_seats_with_role(state: dict[str, Any], role_id: str) -> list[str]:
        seats = state["seats"]
        return [
            sid
            for sid in state["seat_order"]
            if seats[sid]["alive"] and seats[sid]["role"] == role_id
        ]

    @classmethod
    def _active_witch_seats(cls, state: dict[str, Any]) -> list[str]:
        seats = state["seats"]
        return [
            sid
            for sid in cls._alive_seats_with_role(state, "witch")
            if seats[sid]["has_antidote"] or seats[sid]["has_poison"]
        ]

    @staticmethod
    def _can_witch_save_tonight(state: dict[str, Any], witch_sid: str) -> bool:
        seat = state["seats"][witch_sid]
        if not seat.get("has_antidote"):
            return False
        wolf_target = state["night_actions"].get("wolf_target")
        if wolf_target is None:
            return False
        if wolf_target != witch_sid:
            return True
        rule = state["config"].get("witch_self_save", "first_night_only")
        if rule == "always":
            return True
        if rule == "first_night_only":
            return int(state["round"]) == 1
        return False

    @classmethod
    def _sheriff_voter_seats(cls, state: dict[str, Any], candidates: list[str]) -> list[str]:
        alive = cls._alive_seat_ids(state)
        cand_set = set(candidates)
        quit_set = set(state.get("quit_candidates", []))
        seats = state["seats"]
        off_stage = [
            sid
            for sid in alive
            if sid not in cand_set and sid not in quit_set and seats[sid]["can_vote"]
        ]
        if off_stage:
            return off_stage
        # Fallback if everyone signed up and someone quit: allow non-active-candidates to vote
        return [sid for sid in alive if sid not in cand_set and seats[sid]["can_vote"]]

    @classmethod
    def _day_voter_seats(cls, state: dict[str, Any], *, pk_only: bool) -> list[str]:
        alive = cls._alive_seat_ids(state)
        seats = state["seats"]
        eligible = [sid for sid in alive if seats[sid]["can_vote"]]
        if not pk_only:
            return eligible
        pk_set = set(state.get("pk_candidates", []))
        non_pk = [sid for sid in eligible if sid not in pk_set]
        return non_pk if non_pk else eligible


PLUGIN = WerewolfPlugin()

__all__ = ["PHASE_LABELS", "PLUGIN", "WerewolfPlugin"]
