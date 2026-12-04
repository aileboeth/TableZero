"""Complete GamePlugin implementation for《星舟号：谁是内鬼》(`space_impostor`).

Implements:
- 10-phase deterministic state machine (game_setup -> action_phase <-> meeting_* -> last_words -> game_over)
- 7-step deterministic action resolution pipeline (Step 2 starting-room ambush kills before movement)
- Strict zero-leakage ViewProjection cropping (including blackout silhouette blinding & camera snow)
- Declarative RoleSpec hooks, 6 presets (4-8 players), and 5 God Event Cards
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
from server.games.space_impostor.god_cards import GOD_CARDS, execute_god_card
from server.games.space_impostor.map_graph import (
    MONITORED_ROOMS,
    ROOM_ID_SET,
    ROOM_IDS,
    ROOM_TASK_TEMPLATES,
    ROOMS,
    can_vent,
    can_walk,
    export_map_metadata,
    get_reactor_fix_rooms,
    get_room_name,
    get_vent_neighbors,
    get_walk_neighbors,
)
from server.games.space_impostor.prompts import (
    render_private_brief as _render_private_brief,
    render_rules_prompt as _render_rules_prompt,
)
from server.games.space_impostor.roles import (
    FACTIONS_META,
    RoleHookContext,
    get_role_spec,
)
from server.games.space_impostor.schema import (
    ActionTurnPayload,
    ImpostorGodPrivateState,
    ImpostorPlayerPrivateState,
    ImpostorPublicBoard,
    LastWordsPayload,
    MAX_IMPOSTOR_CHAT_CHARS,
    MAX_LAST_WORDS_CHARS,
    MAX_POST_GAME_COMMENT_CHARS,
    MAX_PUBLIC_SPEECH_CHARS,
    MAX_WHISPER_CHARS,
    MENTAL_MODEL_SCHEMA,
    MeetingSpeechPayload,
    MeetingVotePayload,
    PostGameChatPayload,
    build_config_json_schema,
    build_manifest_presets,
    normalize_config,
    truncate_text,
)

DEFAULT_AVATAR_COLORS: tuple[str, ...] = (
    "#E5484D",
    "#3B82F6",
    "#10B981",
    "#EC4899",
    "#F97316",
    "#EAB308",
    "#06B6D4",
    "#8B5CF6",
)


class SpaceImpostorPlugin:
    """Flagship backend GamePlugin for《星舟号：谁是内鬼》(`space_impostor`)."""

    def __init__(self) -> None:
        self._manifest = GameManifest(
            game_id="space_impostor",
            name="星舟号：谁是内鬼",
            version="1.0.0",
            description=(
                "7 房间太空船跑图社交推理旗舰游戏（4~8 人平衡预设），支持起始同房伏击拦截、"
                "双独立管道网、3 路监控与红灯反制、医疗室生物扫描自证、警长/工程师/呆呆鸟及 5 张上帝空投事件卡。"
            ),
            min_players=4,
            max_players=8,
            tags=["社交推理", "跑图", "隐藏身份", "多阵营"],
            factions=FACTIONS_META,
            presets=build_manifest_presets(),
            config_schema=build_config_json_schema(),
            god_cards=GOD_CARDS,
            ui_bundle_id="space_impostor",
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
        return _render_rules_prompt(config, seat_briefs)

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
        seat_meta: dict[str, dict[str, str]] = {}
        for idx, s in enumerate(seats):
            sid = str(s["seat_id"])
            seat_order.append(sid)
            seat_meta[sid] = {
                "name": str(s.get("display_name") or s.get("name") or sid),
                "color": str(
                    s.get("avatar_color")
                    or s.get("color")
                    or DEFAULT_AVATAR_COLORS[idx % len(DEFAULT_AVATAR_COLORS)]
                ),
            }

        assigned_roles = self._assign_roles(seat_order, norm_cfg, ctx)

        # Build seat state & task assignments.
        seat_states: dict[str, dict[str, Any]] = {}
        tasks_per_crew = int(norm_cfg["tasks_per_crew"])
        total_tasks = 0
        task_seq = 0
        crew_seat_ids: list[str] = []

        for sid in seat_order:
            role_id = assigned_roles[sid]
            spec = get_role_spec(role_id)
            if spec.counts_toward_tasks:
                crew_seat_ids.append(sid)

            tasks_list: list[dict[str, Any]] = []
            chosen_rooms = self._pick_task_rooms(tasks_per_crew, ctx)
            for room_id in chosen_rooms:
                task_seq += 1
                templates = ROOM_TASK_TEMPLATES[room_id]
                # Always pick medbay_scan (first entry) when medbay is assigned so visual scan exists.
                tmpl = templates[0] if room_id == "medbay" else ctx.rng.choice(templates)
                tasks_list.append(
                    {
                        "task_id": f"t_{sid}_{task_seq}",
                        "task_key": tmpl.task_key,
                        "room": room_id,
                        "name": tmpl.name_zh,
                        "completed": False,
                        "is_visual_scan": tmpl.is_visual_scan,
                        "is_shared": False,
                        "is_fake": not spec.counts_toward_tasks,
                    }
                )

            if spec.counts_toward_tasks:
                total_tasks += len(tasks_list)

            seat_states[sid] = {
                "seat_id": sid,
                "name": seat_meta[sid]["name"],
                "color": seat_meta[sid]["color"],
                "role": role_id,
                "faction": spec.faction,
                "alive": True,
                "ejected": False,
                "role_confirmed": False,
                "died_round": None,
                "death_cause": None,
                "room": "cafeteria",
                "prev_room": "cafeteria",
                "kill_cd": int(norm_cfg["kill_cooldown_initial"]) if role_id == "impostor" else 0,
                "sheriff_shoot_cd": int(norm_cfg["kill_cooldown_initial"]) if role_id == "sheriff" else 0,
                "sheriff_bullets_left": int(norm_cfg["sheriff_bullets"]) if role_id == "sheriff" else 0,
                "vent_cd": 0,
                "engineer_vents_left": (
                    int(norm_cfg["engineer_vent_max_uses"]) if role_id == "engineer" else 0
                ),
                "emergency_meetings_left": int(norm_cfg["emergency_meetings_per_seat"]),
                "personal_tasks": tasks_list,
                "last_round_clues": [],
                "heard_whispers": [],
                "impostor_chat_inbox": [],
                "cam_snapshot": None,
                "cam_red_light": False,
                "truth_serum_prompt": None,
                "anonymous_tips": [],
                "kills_count": 0,
                "tasks_completed_count": 0,
            }

        # Ensure at least one crewmate has the medbay bio-scan task if crew exists.
        if crew_seat_ids:
            has_medbay = any(
                t["is_visual_scan"]
                for sid in crew_seat_ids
                for t in seat_states[sid]["personal_tasks"]
            )
            if not has_medbay:
                lucky = crew_seat_ids[0]
                med_tmpl = ROOM_TASK_TEMPLATES["medbay"][0]
                seat_states[lucky]["personal_tasks"][-1] = {
                    "task_id": seat_states[lucky]["personal_tasks"][-1]["task_id"],
                    "task_key": med_tmpl.task_key,
                    "room": "medbay",
                    "name": med_tmpl.name_zh,
                    "completed": False,
                    "is_visual_scan": True,
                    "is_shared": False,
                    "is_fake": False,
                }

        impostor_ids = [sid for sid in seat_order if seat_states[sid]["role"] == "impostor"]

        state: dict[str, Any] = {
            "game_id": "space_impostor",
            "config": norm_cfg,
            "seat_order": seat_order,
            "seats": seat_states,
            "phase_id": "game_setup",
            "phase_label": "对局初始化",
            "round_no": 0,
            "action_round": 0,
            "meeting_number": 0,
            "completed_tasks": 0,
            "total_tasks": total_tasks,
            "shared_overflow_tasks": {rid: [] for rid in ROOM_IDS},
            "bodies": [],
            "active_sabotage": None,
            "sabotage_cd": int(norm_cfg["sabotage_cooldown_initial"]),
            "emergency_meeting_global_cd": 0,
            "active_cam_watchers": [],
            "all_whispers_last_round": [],
            "all_impostor_chats_last_round": [],
            "move_trails_last_round": [],
            "vent_events_last_round": [],
            "god_active_effects": [],
            "meeting_trigger": None,
            "meeting": None,
            "pending_last_words_seat_id": None,
            "jester_winner_seat_id": None,
            "max_round_reached": False,
            "pending_outcome": None,
            "post_game_comments": [],
            "post_game_done": False,
            "outcome": None,
        }

        events: list[DomainEventDraft] = [
            DomainEventDraft(
                event_type="game.match_initialized",
                visibility=VisibilityScope(scope="public"),
                payload={
                    "preset": norm_cfg["preset"],
                    "player_count": seat_count,
                    "impostor_count": len(impostor_ids),
                    "total_tasks": total_tasks,
                },
                summary_text=(
                    f"《星舟号：谁是内鬼》启航！{seat_count} 名宇航员集结餐厅中枢，"
                    f"潜伏着 {len(impostor_ids)} 名内鬼，飞船共需完成 {total_tasks} 项任务。"
                ),
            )
        ]

        for sid in seat_order:
            s = seat_states[sid]
            spec = get_role_spec(s["role"])
            events.append(
                DomainEventDraft(
                    event_type="game.role_assigned",
                    visibility=VisibilityScope(scope="seats", seat_ids=[sid]),
                    actor_seat_id=sid,
                    payload={
                        "role": s["role"],
                        "faction": s["faction"],
                        "personal_tasks": s["personal_tasks"],
                    },
                    summary_text=f"你的绝密身份已分配：{spec.display_name}（{s['faction']}）。",
                )
            )

        if len(impostor_ids) >= 2:
            names = ", ".join(f"{seat_states[i]['name']}({i})" for i in impostor_ids)
            events.append(
                DomainEventDraft(
                    event_type="game.impostor_team_revealed",
                    visibility=VisibilityScope(scope="seats", seat_ids=impostor_ids),
                    payload={"impostor_seats": impostor_ids},
                    summary_text=f"内鬼加密频道建立——本局内鬼阵营成员：{names}。",
                )
            )

        return StepResult(
            state=state,
            events=events,
            next_phase=PhaseTransition(
                round_no=0,
                phase_id="game_setup",
                phase_label="对局初始化",
            ),
        )

    @staticmethod
    def _assign_roles(
        seat_order: list[str],
        cfg: dict[str, Any],
        ctx: StepContext,
    ) -> dict[str, str]:
        override = cfg.get("role_assignments")
        if override:
            missing = [sid for sid in seat_order if sid not in override]
            if missing:
                raise ValueError(f"role_assignments missing seats: {missing}")
            return {sid: str(override[sid]) for sid in seat_order}

        seat_count = len(seat_order)
        pool: list[str] = ["impostor"] * int(cfg["impostor_count"])
        if cfg.get("enable_jester"):
            pool.append("jester")
        if cfg.get("enable_sheriff"):
            pool.append("sheriff")
        if cfg.get("enable_engineer"):
            pool.append("engineer")
        remaining = seat_count - len(pool)
        if remaining < 0:
            raise ValueError("Role pool exceeds seat_count.")
        pool.extend(["crewmate"] * remaining)
        ctx.rng.shuffle(pool)
        return {sid: pool[i] for i, sid in enumerate(seat_order)}

    @staticmethod
    def _pick_task_rooms(count: int, ctx: StepContext) -> list[str]:
        all_rooms = list(ROOM_IDS)
        if count <= len(all_rooms):
            return list(ctx.rng.sample(all_rooms, count))
        picked = list(all_rooms)
        ctx.rng.shuffle(picked)
        while len(picked) < count:
            picked.append(ctx.rng.choice(all_rooms))
        return picked[:count]

    # ========================================================================
    # Turn Policy, Exited Seats, Epoch Boundary
    # ========================================================================

    def get_turn_policy(self, state: dict[str, Any]) -> TurnPolicy:
        phase = state["phase_id"]
        alive = self._alive_seat_ids(state)

        if phase in {"game_setup", "meeting_briefing", "meeting_tally", "game_over"}:
            return TurnPolicy(
                mode=TurnMode.SYSTEM_AUTO,
                expected_seats=[],
                pending_visibility=PendingVisibility.PUBLIC,
            )

        if phase == "action_phase":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=alive,
                pending_visibility=PendingVisibility.SUBMITTED_STATUS_ONLY,
            )

        if phase in {"meeting_speak_r1", "meeting_speak_r2"}:
            meeting = state.get("meeting") or {}
            order: list[str] = meeting.get("speak_order", [])
            idx: int = int(meeting.get("speak_index", 0))
            expected = [order[idx]] if 0 <= idx < len(order) else []
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=expected,
                pending_visibility=PendingVisibility.PUBLIC,
            )

        if phase == "meeting_cross_exam":
            meeting = state.get("meeting") or {}
            queue: list[str] = meeting.get("cross_exam_queue", [])
            idx = int(meeting.get("speak_index", 0))
            expected = [queue[idx]] if 0 <= idx < len(queue) else []
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=expected,
                pending_visibility=PendingVisibility.PUBLIC,
            )

        if phase == "meeting_vote":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=alive,
                pending_visibility=PendingVisibility.SUBMITTED_STATUS_ONLY,
            )

        if phase == "last_words":
            lw_seat = state.get("pending_last_words_seat_id")
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=[lw_seat] if lw_seat else [],
                pending_visibility=PendingVisibility.PUBLIC,
            )

        if phase == "post_game_chat":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=list(state["seat_order"]),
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
        """Dead seats with no pending last_words exit permanently to save tokens (unless After-Party is enabled)."""
        if state.get("config", {}).get("enable_post_game_chat", False) and state.get("phase_id") != "game_over":
            return []
        pending_lw = state.get("pending_last_words_seat_id")
        seats = state["seats"]
        return [
            sid
            for sid in state["seat_order"]
            if (not seats[sid]["alive"]) and (sid != pending_lw)
        ]

    def is_epoch_boundary(
        self,
        prev_phase: str,
        next_phase: str,
        state: dict[str, Any],
    ) -> bool:
        """Signal L2 Prompt Cache compaction when returning to action_phase after a meeting."""
        return prev_phase in {"meeting_tally", "last_words"} and next_phase == "action_phase"

    # ========================================================================
    # Legal Actions, Validation & Default Fallback
    # ========================================================================

    def get_legal_actions(self, state: dict[str, Any], seat_id: str) -> list[ActionSpec]:
        policy = self.get_turn_policy(state)
        if seat_id not in policy.expected_seats:
            return []

        phase = state["phase_id"]
        if phase == "action_phase":
            return [self._build_action_phase_spec(state, seat_id)]
        if phase in {"meeting_speak_r1", "meeting_speak_r2", "meeting_cross_exam"}:
            return [self._build_meeting_speech_spec(state, seat_id)]
        if phase == "meeting_vote":
            return [self._build_meeting_vote_spec(state, seat_id)]
        if phase == "last_words":
            return [self._build_last_words_spec(state, seat_id)]
        if phase == "post_game_chat":
            return [self._build_post_game_chat_spec(state, seat_id)]
        return []

    def _build_action_phase_spec(self, state: dict[str, Any], seat_id: str) -> ActionSpec:
        seat = state["seats"][seat_id]
        role_id = seat["role"]
        spec = get_role_spec(role_id)
        cur_room: str = seat["room"]
        walk_rooms = get_walk_neighbors(cur_room)

        can_vent_now = self._can_seat_vent_now(state, seat_id)
        vent_rooms = get_vent_neighbors(cur_room) if can_vent_now else []

        move_modes: list[str] = ["stay", "walk"]
        if vent_rooms:
            move_modes.append("vent")

        reachable_rooms = list(dict.fromkeys([cur_room, *walk_rooms, *vent_rooms]))

        same_room_alive = [
            sid
            for sid in self._alive_seat_ids(state)
            if sid != seat_id and state["seats"][sid]["room"] == cur_room
        ]

        killable_targets: list[str] = []
        if role_id == "impostor" and seat["kill_cd"] == 0:
            killable_targets = [
                sid for sid in same_room_alive if state["seats"][sid]["role"] != "impostor"
            ]

        shootable_targets: list[str] = []
        if (
            role_id == "sheriff"
            and seat["sheriff_bullets_left"] > 0
            and seat["sheriff_shoot_cd"] == 0
        ):
            shootable_targets = list(same_room_alive)

        bodies_in_cur = self._unreported_bodies_in_room(state, cur_room)
        can_report_body = len(bodies_in_cur) > 0

        active_sab = state.get("active_sabotage")
        can_call_meeting = (
            active_sab is None
            and state["emergency_meeting_global_cd"] == 0
            and seat["emergency_meetings_left"] > 0
            and ("cafeteria" in [cur_room, *walk_rooms])
        )

        can_sabotage = (
            role_id == "impostor"
            and active_sab is None
            and state["sabotage_cd"] == 0
        )

        task_rooms: list[str] = []
        if spec.counts_toward_tasks:
            for r in reachable_rooms:
                if self._has_doable_task_in_room(state, seat_id, r):
                    task_rooms.append(r)

        fix_rooms: list[str] = []
        if active_sab is not None:
            for r in reachable_rooms:
                if self._can_fix_sabotage_in_room(state, r):
                    fix_rooms.append(r)

        allowed_room_actions: list[str] = ["idle"]
        if task_rooms and "do_task" in spec.allowed_room_actions:
            allowed_room_actions.append("do_task")
        if "fake_task" in spec.allowed_room_actions:
            allowed_room_actions.append("fake_task")
        if "security" in reachable_rooms and "watch_cams" in spec.allowed_room_actions:
            allowed_room_actions.append("watch_cams")
        if fix_rooms and "fix_sabotage" in spec.allowed_room_actions:
            allowed_room_actions.append("fix_sabotage")
        if killable_targets and "kill" in spec.allowed_room_actions:
            allowed_room_actions.append("kill")
        if shootable_targets and "sheriff_shoot" in spec.allowed_room_actions:
            allowed_room_actions.append("sheriff_shoot")
        if can_sabotage and "sabotage" in spec.allowed_room_actions:
            allowed_room_actions.append("sabotage")
        if can_report_body and "report_body" in spec.allowed_room_actions:
            allowed_room_actions.append("report_body")
        if can_call_meeting and "call_meeting" in spec.allowed_room_actions:
            allowed_room_actions.append("call_meeting")

        # Build prioritized, 100%-legal concrete examples (first example is an intelligent move).
        examples = self._build_action_examples(
            state=state,
            seat_id=seat_id,
            cur_room=cur_room,
            walk_rooms=walk_rooms,
            vent_rooms=vent_rooms,
            task_rooms=task_rooms,
            fix_rooms=fix_rooms,
            killable_targets=killable_targets,
            can_report_body=can_report_body,
        )

        all_targets = list(dict.fromkeys([*killable_targets, *shootable_targets]))
        props: dict[str, Any] = {
            "whisper": {
                "type": ["string", "null"],
                "maxLength": MAX_WHISPER_CHARS,
                "description": "可选：离房前向回合初同房存活者低语（≤80字）。",
            },
            "move_mode": {
                "type": "string",
                "enum": move_modes,
                "description": "移动方式：stay(原地) / walk(走廊相邻房) / vent(同翼管道)。",
            },
            "move_to": {
                "type": "string",
                "enum": reachable_rooms,
                "description": f"目标房间（stay 必须为 '{cur_room}'；walk 可选 {walk_rooms}；vent 可选 {vent_rooms}）。",
            },
            "room_action": {
                "type": "string",
                "enum": allowed_room_actions,
                "description": "本回合执行的房间动作。",
            },
            "target_seat_id": {
                "type": ["string", "null"],
                "enum": [*all_targets, None] if all_targets else [None],
                "description": "仅 kill / sheriff_shoot 时必填，要求 move_mode='stay' 且目标回合初同房。",
            },
            "sabotage_type": {
                "type": ["string", "null"],
                "enum": ["lights_out", "reactor_meltdown", None] if can_sabotage else [None],
                "description": "仅 sabotage 时必填（lights_out 关灯 / reactor_meltdown 反应堆熔毁）。",
            },
        }
        if role_id == "impostor":
            props["impostor_chat"] = {
                "type": ["string", "null"],
                "maxLength": MAX_IMPOSTOR_CHAT_CHARS,
                "description": "可选：仅内鬼同伴可见的加密私聊（≤80字）。",
            }

        desc_parts = [
            f"当前位于 {cur_room}({get_room_name(cur_room)})。",
            f"走廊相邻={walk_rooms}。",
        ]
        if vent_rooms:
            desc_parts.append(f"可用管道目标={vent_rooms}。")
        if task_rooms:
            desc_parts.append(f"可达任务房={task_rooms}。")
        if fix_rooms:
            desc_parts.append(f"可修复破坏房={fix_rooms}。")
        if killable_targets:
            desc_parts.append(f"可原地伏击目标(kill, 需 stay)={killable_targets}。")
        if shootable_targets:
            desc_parts.append(f"可原地执法目标(sheriff_shoot, 需 stay)={shootable_targets}。")
        if can_report_body:
            desc_parts.append("当前房发现未报告尸体，可原地 stay + report_body 立即报警！")

        params_schema: dict[str, Any] = {
            "type": "object",
            "required": ["move_mode", "move_to", "room_action"],
            "additionalProperties": False,
            "properties": props,
            "x_hints": {
                "current_room": cur_room,
                "walk_rooms": walk_rooms,
                "vent_rooms": vent_rooms,
                "task_rooms": task_rooms,
                "fix_rooms": fix_rooms,
                "killable_targets": killable_targets,
                "shootable_targets": shootable_targets,
                "can_report_body": can_report_body,
                "can_call_meeting": can_call_meeting,
                "can_sabotage": can_sabotage,
            },
        }

        return ActionSpec(
            action_type="action_turn",
            label="行动回合操作",
            description=" ".join(desc_parts),
            params_schema=params_schema,
            examples=examples,
        )

    def _build_action_examples(
        self,
        *,
        state: dict[str, Any],
        seat_id: str,
        cur_room: str,
        walk_rooms: list[str],
        vent_rooms: list[str],
        task_rooms: list[str],
        fix_rooms: list[str],
        killable_targets: list[str],
        can_report_body: bool,
    ) -> list[dict[str, Any]]:
        examples: list[dict[str, Any]] = []
        seat = state["seats"][seat_id]
        role_id = seat["role"]

        # 1. Body in room -> report_body (non-impostor high priority)
        if can_report_body and role_id != "impostor":
            examples.append(
                {
                    "move_mode": "stay",
                    "move_to": cur_room,
                    "room_action": "report_body",
                }
            )

        # 2. Sabotage fix reachable
        if fix_rooms:
            target_r = cur_room if cur_room in fix_rooms else fix_rooms[0]
            mode = (
                "stay"
                if target_r == cur_room
                else ("walk" if target_r in walk_rooms else "vent")
            )
            examples.append(
                {
                    "move_mode": mode,
                    "move_to": target_r,
                    "room_action": "fix_sabotage",
                }
            )

        # 3. Crew task reachable
        if task_rooms:
            target_r = cur_room if cur_room in task_rooms else task_rooms[0]
            mode = (
                "stay"
                if target_r == cur_room
                else ("walk" if target_r in walk_rooms else "vent")
            )
            examples.append(
                {
                    "move_mode": mode,
                    "move_to": target_r,
                    "room_action": "do_task",
                }
            )

        # 4. Impostor kill opportunity (when alone with target or general example)
        if killable_targets:
            examples.append(
                {
                    "move_mode": "stay",
                    "move_to": cur_room,
                    "room_action": "kill",
                    "target_seat_id": killable_targets[0],
                }
            )

        # 5. Walk toward an unfinished task or neighboring room
        if walk_rooms:
            next_room = self._pick_helpful_walk_room(state, seat_id, walk_rooms)
            examples.append(
                {
                    "move_mode": "walk",
                    "move_to": next_room,
                    "room_action": "fake_task" if role_id in {"impostor", "jester"} else "idle",
                }
            )

        # 6. Always keep a stay-idle fallback example if examples is empty
        if not examples:
            examples.append(
                {
                    "move_mode": "stay",
                    "move_to": cur_room,
                    "room_action": "idle",
                }
            )

        # Deduplicate while keeping order, max 3 examples
        unique: list[dict[str, Any]] = []
        for ex in examples:
            if ex not in unique:
                unique.append(ex)
            if len(unique) >= 3:
                break
        return unique

    def _pick_helpful_walk_room(
        self, state: dict[str, Any], seat_id: str, walk_rooms: list[str]
    ) -> str:
        """Choose a corridor neighbor that progresses toward an unfinished task when possible."""
        seat = state["seats"][seat_id]
        goal_rooms: set[str] = {
            t["room"] for t in seat["personal_tasks"] if not t["completed"]
        }
        if get_role_spec(seat["role"]).counts_toward_tasks:
            for r, tasks in state["shared_overflow_tasks"].items():
                if tasks:
                    goal_rooms.add(r)

        active_sab = state.get("active_sabotage")
        if active_sab is not None:
            if active_sab["type"] == "lights_out":
                goal_rooms = {"electrical"}
            elif active_sab["type"] == "reactor_meltdown":
                goal_rooms = set(get_reactor_fix_rooms(len(state["seat_order"])))

        if goal_rooms:
            for wr in walk_rooms:
                if wr in goal_rooms:
                    return wr
            # One hop lookahead
            for wr in walk_rooms:
                if any(nxt in goal_rooms for nxt in get_walk_neighbors(wr)):
                    return wr

        idx = (int(state["action_round"]) + state["seat_order"].index(seat_id)) % len(walk_rooms)
        return walk_rooms[idx]

    def _build_meeting_speech_spec(self, state: dict[str, Any], seat_id: str) -> ActionSpec:
        other_alive = [sid for sid in self._alive_seat_ids(state) if sid != seat_id]
        phase = state["phase_id"]
        is_cross = phase == "meeting_cross_exam"
        label = "焦点追问回应" if is_cross else "圆桌公开发言"
        desc = (
            "你被点名质询，请给出有针对性的辩护与时间线说明（≤350字）。"
            if is_cross
            else "发表本轮圆桌陈述、分享走位与目击线索（≤350字），可选点名 1 位存活玩家质询(challenge_target)。"
        )
        return ActionSpec(
            action_type="meeting_speech",
            label=label,
            description=desc,
            params_schema={
                "type": "object",
                "required": ["public_speech"],
                "additionalProperties": False,
                "properties": {
                    "public_speech": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_PUBLIC_SPEECH_CHARS,
                        "description": "公开发言内容（建议 60~180 字，硬上限 350 字）。",
                    },
                    "challenge_target": {
                        "type": ["string", "null"],
                        "enum": [*other_alive, None],
                        "description": "可选：点名质询 1 位其他存活玩家，触发高亮/焦点追问。",
                    },
                },
            },
            examples=[
                {
                    "public_speech": "我上回合一直在按路线推进任务，没有看到异常钻管道行为，大家先汇报各自位置再决定投票。",
                    "challenge_target": None,
                }
            ],
        )

    def _build_meeting_vote_spec(self, state: dict[str, Any], seat_id: str) -> ActionSpec:
        other_alive = [sid for sid in self._alive_seat_ids(state) if sid != seat_id]
        vote_enum = ["skip", *other_alive]
        return ActionSpec(
            action_type="meeting_vote",
            label="圆桌秘密投票",
            description=f"秘密投票驱逐 1 位其他存活玩家，或选择 'skip' 弃票。合法选项：{vote_enum}",
            params_schema={
                "type": "object",
                "required": ["vote_target"],
                "additionalProperties": False,
                "properties": {
                    "vote_target": {
                        "type": "string",
                        "enum": vote_enum,
                        "description": "投票目标 seat_id 或 'skip'（禁止投给自己）。",
                    }
                },
            },
            examples=[{"vote_target": "skip"}],
        )

    def _build_last_words_spec(self, state: dict[str, Any], seat_id: str) -> ActionSpec:
        return ActionSpec(
            action_type="last_words",
            label="被驱逐者遗言",
            description="你已被圆桌投票驱逐，胜负尚未分出，发表最后遗言（≤150字）后将正式退场。",
            params_schema={
                "type": "object",
                "required": ["public_speech"],
                "additionalProperties": False,
                "properties": {
                    "public_speech": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_LAST_WORDS_CHARS,
                        "description": "遗言内容（≤150字）。",
                    }
                },
            },
            examples=[{"public_speech": "你们投错人了，仔细复盘刚才是谁一直在带节奏！"}],
        )

    def _build_post_game_chat_spec(self, state: dict[str, Any], seat_id: str) -> ActionSpec:
        seat = state["seats"][seat_id]
        role_zh = get_role_spec(seat["role"]).display_name
        return ActionSpec(
            action_type="post_game_chat",
            label="赛后摊牌茶话会感言",
            description=(
                f"胜负已分，全员真实身份已揭晓（你是【{role_zh}】）。"
                "请用 40~160 字卸下伪装，真实复盘、锐评或吐槽刚才对手与队友的操作！"
            ),
            params_schema={
                "type": "object",
                "required": ["comment"],
                "additionalProperties": False,
                "properties": {
                    "comment": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_POST_GAME_COMMENT_CHARS,
                        "description": "赛后摊牌复盘或吐槽发言（≤180字）。",
                    }
                },
            },
            examples=[{"comment": f"不装了摊牌了！这局我是{role_zh}，刚才那波博弈太刺激了，大家打得漂亮！"}],
        )

    def validate_action(
        self,
        state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
    ) -> ValidationResult:
        policy = self.get_turn_policy(state)
        if seat_id not in policy.expected_seats:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                reason=f"当前阶段 '{state['phase_id']}' 不需要座位 '{seat_id}' 行动。",
                hint="等待轮到你的行动窗口再提交。",
            )

        phase = state["phase_id"]
        if phase == "action_phase":
            return self._validate_action_turn(state, seat_id, action)
        if phase in {"meeting_speak_r1", "meeting_speak_r2", "meeting_cross_exam"}:
            return self._validate_meeting_speech(state, seat_id, action)
        if phase == "meeting_vote":
            return self._validate_meeting_vote(state, seat_id, action)
        if phase == "last_words":
            return self._validate_last_words(state, seat_id, action)
        if phase == "post_game_chat":
            return self._validate_post_game_chat(action)

        return ValidationResult(
            ok=False,
            error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
            reason=f"阶段 '{phase}' 不接受玩家动作提交。",
        )

    def _validate_action_turn(
        self, state: dict[str, Any], seat_id: str, action: ActionInput
    ) -> ValidationResult:
        if action.action_type != "action_turn":
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"action_phase 仅接受 action_type='action_turn'，收到 '{action.action_type}'。",
                hint="请将 action_type 设为 'action_turn'。",
            )
        try:
            payload = ActionTurnPayload.model_validate(action.payload)
        except ValidationError as exc:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"action_turn payload 格式非法：{exc.errors()[0]['msg']}",
                hint="确认包含 move_mode ('stay'|'walk'|'vent')、move_to (7房间之一) 与 room_action。",
            )

        seat = state["seats"][seat_id]
        role_id = seat["role"]
        spec = get_role_spec(role_id)
        cur_room: str = seat["room"]
        move_mode = payload.move_mode
        move_to = payload.move_to
        room_action = payload.room_action

        if move_to not in ROOM_ID_SET:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                reason=f"未知目标房间 '{move_to}'。",
                hint=f"合法房间：{list(ROOM_IDS)}。",
            )

        # 1. Movement validation
        if move_mode == "stay":
            if move_to != cur_room:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"move_mode='stay' 时 move_to 必须等于当前房 '{cur_room}'，收到 '{move_to}'。",
                    hint=f"保持原地请填 move_to='{cur_room}'，或改用 move_mode='walk'。",
                )
        elif move_mode == "walk":
            if not can_walk(cur_room, move_to):
                neighbors = get_walk_neighbors(cur_room)
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"从 '{cur_room}' 无法经走廊一步走到 '{move_to}'。",
                    hint=f"'{cur_room}' 相邻走廊房间为：{neighbors}。",
                )
        elif move_mode == "vent":
            if not spec.can_use_vents:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"你的职业 '{role_id}' 无法使用管道。",
                    hint="请改用 move_mode='stay' 或 'walk'。",
                )
            if role_id == "engineer":
                if seat["vent_cd"] > 0:
                    return ValidationResult(
                        ok=False,
                        error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                        reason=f"工程师管道仍在冷却中（剩余 {seat['vent_cd']} 回合）。",
                        hint="请改用 walk 或 stay。",
                    )
                if seat["engineer_vents_left"] <= 0:
                    return ValidationResult(
                        ok=False,
                        error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                        reason="工程师本局管道使用次数已耗尽。",
                        hint="请改用 walk 或 stay。",
                    )
            if not can_vent(cur_room, move_to):
                vent_targets = get_vent_neighbors(cur_room)
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"从 '{cur_room}' 无法通过同翼管道到达 '{move_to}'。",
                    hint=(
                        f"'{cur_room}' 可达管道房为：{vent_targets}。"
                        if vent_targets
                        else f"'{cur_room}' 没有管道口，无法钻管。"
                    ),
                )

        # 2. Role room_action whitelist
        if room_action not in spec.allowed_room_actions:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                reason=f"职业 '{role_id}' 不能执行房间动作 '{room_action}'。",
                hint=f"该职业允许的动作：{list(spec.allowed_room_actions)}。",
            )

        # 3. Action-specific semantic rules
        active_sab = state.get("active_sabotage")

        if room_action == "do_task":
            if not self._has_doable_task_in_room(state, seat_id, move_to):
                if self._personal_tasks_blocked_by_blackout(state):
                    return ValidationResult(
                        ok=False,
                        error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                        reason="当前全船断电(lights_out)，普通个人任务已冻结，无法执行 do_task。",
                        hint="请先前往电力室 'electrical' 执行 fix_sabotage 修复照明，或改为 room_action='idle'。",
                    )
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"你在目标房间 '{move_to}' 没有可完成的个人任务或应急共享任务。",
                    hint="请前往有待办任务的房间执行 do_task，或改为 room_action='idle'。",
                )

        elif room_action == "watch_cams":
            if move_to != "security":
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"只能在监控室 'security' 执行 watch_cams，当前目标为 '{move_to}'。",
                    hint="请先移动到 'security' 或改为其他动作。",
                )

        elif room_action == "fix_sabotage":
            if active_sab is None:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="当前飞船没有需要修复的破坏危机。",
                    hint="请改为 do_task / idle 等动作。",
                )
            if not self._can_fix_sabotage_in_room(state, move_to):
                needed = self._needed_fix_rooms_desc(state)
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"在房间 '{move_to}' 无法修复当前破坏 '{active_sab['type']}'。",
                    hint=f"请前往 {needed} 执行 fix_sabotage。",
                )

        elif room_action == "kill":
            if seat["kill_cd"] > 0:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"击杀冷却尚未结束（剩余 {seat['kill_cd']} 回合）。",
                    hint="冷却归零前请改为 fake_task / sabotage / idle。",
                )
            if move_mode != "stay":
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="起始同房伏击击杀(kill)必须保持 move_mode='stay'。",
                    hint=f"请设 move_mode='stay', move_to='{cur_room}' 对回合初同房目标出手。",
                )
            target = payload.target_seat_id
            if not target or target not in state["seats"]:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="kill 必须指定合法的 target_seat_id。",
                    hint="从回合初同房存活非内鬼玩家中选择 target_seat_id。",
                )
            t_seat = state["seats"][target]
            if target == seat_id or not t_seat["alive"] or t_seat["role"] == "impostor":
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"无法击杀目标 '{target}'（非存活非内鬼目标）。",
                    hint="请选择同房存活的非内鬼玩家。",
                )
            if t_seat["room"] != cur_room:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"目标 '{target}' 回合初不在你的当前房间 '{cur_room}'（起始同房伏击规则）。",
                    hint="仅可击杀回合初与你同房的目标；请先走去埋伏或改选其他动作。",
                )

        elif room_action == "sheriff_shoot":
            if seat["sheriff_bullets_left"] <= 0:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="警长执法子弹已用尽。",
                    hint="请改为其他船员动作。",
                )
            if seat["sheriff_shoot_cd"] > 0:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"首回合安全期或射击冷却未结束（剩余 {seat['sheriff_shoot_cd']} 回合）。",
                    hint="等待冷却归零后再开枪。",
                )
            if move_mode != "stay":
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="警长执法射击(sheriff_shoot)必须保持 move_mode='stay'。",
                    hint=f"请设 move_mode='stay', move_to='{cur_room}' 对回合初同房目标开枪。",
                )
            target = payload.target_seat_id
            if not target or target not in state["seats"] or target == seat_id:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="sheriff_shoot 必须指定其他存活座位的 target_seat_id。",
                    hint="选择回合初与你同房的其他存活座位。",
                )
            t_seat = state["seats"][target]
            if not t_seat["alive"] or t_seat["room"] != cur_room:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"目标 '{target}' 未存活或回合初不在 '{cur_room}'。",
                    hint="只能对回合初同房的其他存活玩家开枪。",
                )

        elif room_action == "sabotage":
            if active_sab is not None:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="当前已有破坏正在进行，无法叠加新破坏。",
                    hint="请改为其他动作。",
                )
            if state["sabotage_cd"] > 0:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"破坏共享冷却尚未结束（剩余 {state['sabotage_cd']} 回合）。",
                    hint="请改为 fake_task / idle 等动作。",
                )
            if payload.sabotage_type not in {"lights_out", "reactor_meltdown"}:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                    reason="sabotage 必须指定 sabotage_type ('lights_out' 或 'reactor_meltdown')。",
                    hint="填入 sabotage_type: 'lights_out' 或 'reactor_meltdown'。",
                )

        elif room_action == "report_body":
            if move_mode != "stay":
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="报告尸体(report_body)必须保持 move_mode='stay' 在发现尸体的当前房间。",
                    hint=f"请设 move_mode='stay', move_to='{cur_room}'。",
                )
            if not self._unreported_bodies_in_room(state, cur_room):
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"回合初房间 '{cur_room}' 中不存在未报告的尸体。",
                    hint="只有回合初脚下已有尸体时才可执行 report_body。",
                )

        elif room_action == "call_meeting":
            if move_to != "cafeteria":
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="只有在餐厅中枢 'cafeteria' 才能按下紧急会议按钮(call_meeting)。",
                    hint="请设 move_to='cafeteria'（stay 或 walk 抵达）。",
                )
            if active_sab is not None:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="破坏危机生效期间无法召开紧急会议。",
                    hint="请先前往修复破坏。",
                )
            if state["emergency_meeting_global_cd"] > 0:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"紧急会议全局冷却尚未结束（剩余 {state['emergency_meeting_global_cd']} 回合）。",
                    hint="等待冷却结束后再按紧急按钮。",
                )
            if seat["emergency_meetings_left"] <= 0:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="你的个人紧急会议次数已用完。",
                    hint="请改为其他动作。",
                )

        # 4. Custom role validation hook
        if spec.hooks.on_validate_action is not None:
            hook_res = spec.hooks.on_validate_action(
                RoleHookContext(state=state, seat_id=seat_id, role_id=role_id),
                payload.model_dump(mode="json"),
            )
            if hook_res is not None and not hook_res.ok:
                return hook_res

        return ValidationResult(ok=True)

    def _validate_meeting_speech(
        self, state: dict[str, Any], seat_id: str, action: ActionInput
    ) -> ValidationResult:
        if action.action_type != "meeting_speech":
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"会议发言阶段仅接受 action_type='meeting_speech'，收到 '{action.action_type}'。",
                hint="请将 action_type 设为 'meeting_speech'。",
            )
        try:
            payload = MeetingSpeechPayload.model_validate(action.payload)
        except ValidationError as exc:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"meeting_speech payload 格式非法：{exc.errors()[0]['msg']}",
                hint="确认包含非空字符串字段 public_speech，以及可选的 challenge_target。",
            )
        if not payload.public_speech.strip():
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason="public_speech 不能为空白字符串。",
                hint="请写下至少一句话的圆桌发言。",
            )
        if payload.challenge_target is not None:
            alive = self._alive_seat_ids(state)
            if payload.challenge_target == seat_id or payload.challenge_target not in alive:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"challenge_target '{payload.challenge_target}' 必须是除自己外的存活座位。",
                    hint=f"可选质询对象：{[s for s in alive if s != seat_id]}，或传 null。",
                )
        return ValidationResult(ok=True)

    def _validate_meeting_vote(
        self, state: dict[str, Any], seat_id: str, action: ActionInput
    ) -> ValidationResult:
        if action.action_type != "meeting_vote":
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"投票阶段仅接受 action_type='meeting_vote'，收到 '{action.action_type}'。",
                hint="请将 action_type 设为 'meeting_vote'。",
            )
        try:
            payload = MeetingVotePayload.model_validate(action.payload)
        except ValidationError as exc:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"meeting_vote payload 格式非法：{exc.errors()[0]['msg']}",
                hint="确认包含字符串字段 vote_target（其他存活 seat_id 或 'skip'）。",
            )
        alive = self._alive_seat_ids(state)
        if payload.vote_target != "skip":
            if payload.vote_target == seat_id:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="不允许投票给自己。",
                    hint=f"请从 {[s for s in alive if s != seat_id]} 中选择，或投 'skip'。",
                )
            if payload.vote_target not in alive:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason=f"投票目标 '{payload.vote_target}' 不是存活玩家。",
                    hint=f"合法选项：['skip', *{[s for s in alive if s != seat_id]}]。",
                )
        return ValidationResult(ok=True)

    def _validate_last_words(
        self, state: dict[str, Any], seat_id: str, action: ActionInput
    ) -> ValidationResult:
        if action.action_type != "last_words":
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"遗言阶段仅接受 action_type='last_words'，收到 '{action.action_type}'。",
                hint="请将 action_type 设为 'last_words'。",
            )
        try:
            payload = LastWordsPayload.model_validate(action.payload)
        except ValidationError as exc:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"last_words payload 格式非法：{exc.errors()[0]['msg']}",
                hint="确认包含非空字符串字段 public_speech。",
            )
        if not payload.public_speech.strip():
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason="遗言 public_speech 不能为空。",
                hint="请输入简短遗言。",
            )
        return ValidationResult(ok=True)

    def _validate_post_game_chat(self, action: ActionInput) -> ValidationResult:
        if action.action_type != "post_game_chat":
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"post_game_chat 阶段仅接受 action_type='post_game_chat'，收到 '{action.action_type}'。",
                hint="请提交 action_type='post_game_chat' 与 comment。",
            )
        try:
            payload = PostGameChatPayload.model_validate(action.payload)
        except ValidationError as exc:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason=f"post_game_chat payload 格式非法：{exc.errors()[0]['msg']}",
                hint="请提供非空 comment 字符串。",
            )
        if not payload.comment.strip():
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                reason="赛后感言 comment 不能为空。",
                hint="请输入简短赛后复盘或吐槽。",
            )
        return ValidationResult(ok=True)

    def default_action(self, state: dict[str, Any], seat_id: str) -> ActionInput:
        phase = state["phase_id"]
        if phase == "action_phase":
            cur_room = state["seats"][seat_id]["room"]
            return ActionInput(
                action_type="action_turn",
                payload={
                    "whisper": None,
                    "move_mode": "stay",
                    "move_to": cur_room,
                    "room_action": "idle",
                },
            )
        if phase in {"meeting_speak_r1", "meeting_speak_r2", "meeting_cross_exam"}:
            return ActionInput(
                action_type="meeting_speech",
                payload={
                    "public_speech": "（本轮选择保持沉默，先听大家的推理。）",
                    "challenge_target": None,
                },
            )
        if phase == "meeting_vote":
            return ActionInput(
                action_type="meeting_vote",
                payload={"vote_target": "skip"},
            )
        if phase == "last_words":
            return ActionInput(
                action_type="last_words",
                payload={"public_speech": "（沉默地被弹出气闸。）"},
            )
        if phase == "post_game_chat":
            role_zh = get_role_spec(state["seats"][seat_id]["role"]).display_name
            return ActionInput(
                action_type="post_game_chat",
                payload={"comment": f"这局我是【{role_zh}】，节奏很紧凑，下局再来较量！"},
            )
        return ActionInput(action_type="noop", payload={})

    # ========================================================================
    # State Transitions: SYSTEM_AUTO / SEQUENTIAL / SIMULTANEOUS
    # ========================================================================

    def advance_system_phase(
        self,
        state: dict[str, Any],
        ctx: StepContext,
    ) -> StepResult:
        new_state = copy.deepcopy(state)
        phase = new_state["phase_id"]

        if phase == "game_setup":
            return self._advance_game_setup(new_state)
        if phase == "meeting_briefing":
            return self._advance_meeting_briefing(new_state)
        if phase == "meeting_tally":
            return self._advance_meeting_tally(new_state)
        if phase == "game_over":
            outcome = self.check_outcome(new_state)
            return StepResult(state=new_state, events=[], outcome=outcome)

        return StepResult(state=new_state, events=[])

    def _advance_game_setup(self, new_state: dict[str, Any]) -> StepResult:
        new_state["action_round"] = 1
        new_state["round_no"] = 1
        new_state["phase_id"] = "action_phase"
        new_state["phase_label"] = "飞船行动阶段（第 1 回合）"

        # Invoke optional on_round_start role hooks.
        for sid in self._alive_seat_ids(new_state):
            spec = get_role_spec(new_state["seats"][sid]["role"])
            if spec.hooks.on_round_start is not None:
                spec.hooks.on_round_start(
                    RoleHookContext(state=new_state, seat_id=sid, role_id=spec.role_id)
                )

        events = [
            DomainEventDraft(
                event_type="game.action_round_started",
                visibility=VisibilityScope(scope="public"),
                payload={"action_round": 1},
                summary_text="第 1 行动回合开始（首回合安全探索期，禁止击杀）。",
            )
        ]
        return StepResult(
            state=new_state,
            events=events,
            next_phase=PhaseTransition(
                round_no=1,
                phase_id="action_phase",
                phase_label=new_state["phase_label"],
            ),
        )

    def _advance_meeting_briefing(self, new_state: dict[str, Any]) -> StepResult:
        new_state["meeting_number"] = int(new_state["meeting_number"]) + 1
        m_num = new_state["meeting_number"]
        trigger = dict(new_state.get("meeting_trigger") or {})
        trigger_type = trigger.get("trigger_type", "call_meeting")
        caller = trigger.get("caller_seat_id", "god")
        body_room = trigger.get("body_room")
        body_victim = trigger.get("body_victim_seat_id")
        announcement = trigger.get("announcement")

        # Snapshot pre-meeting locations for UI mini-map, then gather all alive seats in cafeteria.
        pre_meeting_rooms: dict[str, str] = {}
        alive_ids = self._alive_seat_ids(new_state)
        for sid in new_state["seat_order"]:
            s = new_state["seats"][sid]
            pre_meeting_rooms[sid] = s["room"]
            if s["alive"]:
                s["prev_room"] = s["room"]
                s["room"] = "cafeteria"
            s["cam_red_light"] = False

        # Clear all ground bodies & active sabotages upon convening a meeting.
        new_state["bodies"] = []
        new_state["active_sabotage"] = None
        new_state["active_cam_watchers"] = []

        # Clockwise speak order starting from caller (if alive seat).
        if caller in alive_ids:
            start_idx = alive_ids.index(caller)
            speak_order = alive_ids[start_idx:] + alive_ids[:start_idx]
        else:
            speak_order = list(alive_ids)

        new_state["meeting"] = {
            "meeting_number": m_num,
            "trigger_type": trigger_type,
            "caller_seat_id": caller,
            "co_reporters": list(trigger.get("co_reporters") or []),
            "body_room": body_room,
            "body_victim_seat_id": body_victim,
            "announcement": announcement,
            "pre_meeting_rooms": pre_meeting_rooms,
            "speak_order": speak_order,
            "speak_round": 1,
            "speak_index": 0,
            "speeches": [],
            "challenges": {},  # target_seat_id -> list[{from_seat_id, reason_excerpt}]
            "cross_exam_queue": [],
            "votes": {},
            "last_round_tally": None,
        }
        new_state["meeting_trigger"] = None
        new_state["phase_id"] = "meeting_speak_r1"
        new_state["phase_label"] = f"圆桌辩论第 1 轮（第 {m_num} 次会议）"

        if trigger_type == "report_body" and body_victim and body_room:
            caller_name = (
                new_state["seats"][caller]["name"]
                if caller in new_state["seats"]
                else str(caller)
            )
            victim_name = new_state["seats"][body_victim]["name"]
            summary = (
                f"🚨 {caller_name}({caller}) 在 {get_room_name(body_room)} 发现了 "
                f"{victim_name}({body_victim}) 的尸体！全员归位餐厅中枢，召开第 {m_num} 次圆桌会议。"
            )
        elif caller == "god":
            summary = (
                f"🔔 {announcement or '上帝强制召开紧急圆桌会议！'} "
                f"全员归位餐厅中枢，进入第 {m_num} 次会议。"
            )
        else:
            caller_name = (
                new_state["seats"][caller]["name"]
                if caller in new_state["seats"]
                else str(caller)
            )
            summary = (
                f"🔔 {caller_name}({caller}) 按下了餐厅紧急会议按钮！"
                f"全员归位餐厅中枢，召开第 {m_num} 次圆桌会议。"
            )

        events = [
            DomainEventDraft(
                event_type="game.meeting_started",
                visibility=VisibilityScope(scope="public"),
                actor_seat_id=caller if caller in new_state["seats"] else None,
                payload={
                    "meeting_number": m_num,
                    "trigger_type": trigger_type,
                    "caller_seat_id": caller,
                    "body_room": body_room,
                    "body_victim_seat_id": body_victim,
                    "speak_order": speak_order,
                },
                summary_text=summary,
            )
        ]

        return StepResult(
            state=new_state,
            events=events,
            next_phase=PhaseTransition(
                round_no=int(new_state["round_no"]),
                phase_id="meeting_speak_r1",
                phase_label=new_state["phase_label"],
            ),
        )

    def apply_action(
        self,
        state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
        ctx: StepContext,
    ) -> StepResult:
        new_state = copy.deepcopy(state)
        phase = new_state["phase_id"]

        if phase in {"meeting_speak_r1", "meeting_speak_r2", "meeting_cross_exam"}:
            return self._apply_meeting_speech(new_state, seat_id, action)
        if phase == "last_words":
            return self._apply_last_words(new_state, seat_id, action)

        raise ValueError(f"apply_action is not supported in phase '{phase}'.")

    def _apply_meeting_speech(
        self,
        new_state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
    ) -> StepResult:
        phase = new_state["phase_id"]
        meeting = new_state["meeting"]
        seat = new_state["seats"][seat_id]
        cfg = new_state["config"]

        speech_text = truncate_text(
            str(action.payload.get("public_speech", "")), MAX_PUBLIC_SPEECH_CHARS
        ) or "（沉默）"
        challenge_target = action.payload.get("challenge_target")
        if phase == "meeting_cross_exam":
            challenge_target = None

        used_truth_serum = bool(seat.get("truth_serum_prompt"))
        if used_truth_serum:
            seat["truth_serum_prompt"] = None

        record = {
            "phase_id": phase,
            "speak_round": int(meeting["speak_round"]),
            "seat_id": seat_id,
            "name": seat["name"],
            "public_speech": speech_text,
            "challenge_target": challenge_target,
            "truth_serum_active": used_truth_serum,
        }
        meeting["speeches"].append(record)

        if challenge_target:
            excerpt = speech_text[:60] + ("…" if len(speech_text) > 60 else "")
            meeting["challenges"].setdefault(challenge_target, []).append(
                {"from_seat_id": seat_id, "reason_excerpt": excerpt}
            )

        tag_suffix = f" [点名质询 → {new_state['seats'][challenge_target]['name']}({challenge_target})]" if challenge_target else ""
        serum_prefix = "🧪[真话药水] " if used_truth_serum else ""
        events: list[DomainEventDraft] = [
            DomainEventDraft(
                event_type="game.meeting_speech",
                visibility=VisibilityScope(scope="public"),
                actor_seat_id=seat_id,
                payload=record,
                summary_text=f"{serum_prefix}{seat['name']}({seat_id})：{speech_text}{tag_suffix}",
            )
        ]

        meeting["speak_index"] = int(meeting["speak_index"]) + 1
        m_num = meeting["meeting_number"]

        if phase == "meeting_speak_r1":
            if meeting["speak_index"] < len(meeting["speak_order"]):
                return StepResult(state=new_state, events=events, next_phase=None)
            # R1 complete -> R2 if speak_rounds >= 2, else check cross_exam or jump to vote
            if int(cfg["speak_rounds"]) >= 2:
                meeting["speak_round"] = 2
                meeting["speak_index"] = 0
                new_state["phase_id"] = "meeting_speak_r2"
                new_state["phase_label"] = f"圆桌辩论第 2 轮（第 {m_num} 次会议）"
                return StepResult(
                    state=new_state,
                    events=events,
                    next_phase=PhaseTransition(
                        round_no=int(new_state["round_no"]),
                        phase_id="meeting_speak_r2",
                        phase_label=new_state["phase_label"],
                    ),
                )
            return self._transition_after_speeches(new_state, events)

        if phase == "meeting_speak_r2":
            if meeting["speak_index"] < len(meeting["speak_order"]):
                return StepResult(state=new_state, events=events, next_phase=None)
            return self._transition_after_speeches(new_state, events)

        # phase == "meeting_cross_exam"
        if meeting["speak_index"] < len(meeting["cross_exam_queue"]):
            return StepResult(state=new_state, events=events, next_phase=None)

        new_state["phase_id"] = "meeting_vote"
        new_state["phase_label"] = f"圆桌秘密投票（第 {m_num} 次会议）"
        return StepResult(
            state=new_state,
            events=events,
            next_phase=PhaseTransition(
                round_no=int(new_state["round_no"]),
                phase_id="meeting_vote",
                phase_label=new_state["phase_label"],
            ),
        )

    def _transition_after_speeches(
        self, new_state: dict[str, Any], events: list[DomainEventDraft]
    ) -> StepResult:
        """Auto-skip meeting_cross_exam when nobody was @challenged or cross-exam is disabled."""
        meeting = new_state["meeting"]
        cfg = new_state["config"]
        m_num = meeting["meeting_number"]
        alive_set = set(self._alive_seat_ids(new_state))

        cross_queue: list[str] = []
        if cfg.get("enable_cross_exam", True):
            challenged_counts = [
                (
                    -len(items),
                    new_state["seat_order"].index(target_sid),
                    target_sid,
                )
                for target_sid, items in meeting["challenges"].items()
                if items and target_sid in alive_set
            ]
            challenged_counts.sort()
            cross_queue = [entry[2] for entry in challenged_counts[:2]]

        if cross_queue:
            meeting["cross_exam_queue"] = cross_queue
            meeting["speak_index"] = 0
            new_state["phase_id"] = "meeting_cross_exam"
            new_state["phase_label"] = f"焦点人物对质（第 {m_num} 次会议）"
            names = ", ".join(f"{new_state['seats'][s]['name']}({s})" for s in cross_queue)
            events.append(
                DomainEventDraft(
                    event_type="game.cross_exam_started",
                    visibility=VisibilityScope(scope="public"),
                    payload={"targets": cross_queue},
                    summary_text=f"进入焦点追问环节，请被点名质疑的 {names} 依次回应。",
                )
            )
            return StepResult(
                state=new_state,
                events=events,
                next_phase=PhaseTransition(
                    round_no=int(new_state["round_no"]),
                    phase_id="meeting_cross_exam",
                    phase_label=new_state["phase_label"],
                ),
            )

        # Auto-skip cross-exam directly to secret voting (never empty expected_seats!)
        meeting["cross_exam_queue"] = []
        new_state["phase_id"] = "meeting_vote"
        new_state["phase_label"] = f"圆桌秘密投票（第 {m_num} 次会议）"
        return StepResult(
            state=new_state,
            events=events,
            next_phase=PhaseTransition(
                round_no=int(new_state["round_no"]),
                phase_id="meeting_vote",
                phase_label=new_state["phase_label"],
            ),
        )

    def _apply_last_words(
        self,
        new_state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
    ) -> StepResult:
        seat = new_state["seats"][seat_id]
        speech = truncate_text(
            str(action.payload.get("public_speech", "")), MAX_LAST_WORDS_CHARS
        ) or "（沉默地离开飞船。）"

        events: list[DomainEventDraft] = [
            DomainEventDraft(
                event_type="game.last_words",
                visibility=VisibilityScope(scope="public"),
                actor_seat_id=seat_id,
                payload={"seat_id": seat_id, "public_speech": speech},
                summary_text=f"💬 {seat['name']}({seat_id}) 遗言：{speech}",
            )
        ]

        # Exited permanently now that last_words is complete.
        new_state["pending_last_words_seat_id"] = None
        return self._resume_action_phase_after_meeting(new_state, events)

    def resolve_batch(
        self,
        state: dict[str, Any],
        actions: dict[str, ActionInput],
        ctx: StepContext,
    ) -> StepResult:
        phase = state["phase_id"]
        if phase == "action_phase":
            return self._resolve_action_phase(state, actions, ctx)
        if phase == "meeting_vote":
            return self._resolve_meeting_vote(state, actions)
        if phase == "post_game_chat":
            return self._resolve_post_game_chat(state, actions)
        raise ValueError(f"resolve_batch is not supported in phase '{phase}'.")

    def _resolve_post_game_chat(
        self,
        state: dict[str, Any],
        actions: dict[str, ActionInput],
    ) -> StepResult:
        new_state = copy.deepcopy(state)
        events: list[DomainEventDraft] = []
        comments: list[dict[str, Any]] = []

        for sid in new_state["seat_order"]:
            act = actions.get(sid)
            if act is None or not self.validate_action(state, sid, act).ok:
                act = self.default_action(state, sid)
            raw_comment = truncate_text(str(act.payload.get("comment", "")), MAX_POST_GAME_COMMENT_CHARS) or "（微笑点头致意）"
            seat_obj = new_state["seats"][sid]
            role_id = seat_obj["role"]
            role_zh = get_role_spec(role_id).display_name
            entry = {
                "seat_id": sid,
                "name": seat_obj["name"],
                "role": role_id,
                "role_name": role_zh,
                "faction": seat_obj["faction"],
                "alive_at_end": bool(seat_obj["alive"]),
                "comment": raw_comment,
            }
            comments.append(entry)
            status_tag = "存活" if seat_obj["alive"] else "阵亡"
            events.append(
                DomainEventDraft(
                    event_type="game.post_game_comment",
                    visibility=VisibilityScope(scope="public"),
                    actor_seat_id=sid,
                    payload=entry,
                    summary_text=f"🎤 {seat_obj['name']}【{role_zh}·{status_tag}】：「{raw_comment}」",
                )
            )

        new_state["post_game_comments"] = comments
        new_state["post_game_done"] = True
        pending_raw = new_state.get("pending_outcome")
        if pending_raw is not None:
            outcome = GameOutcome.model_validate(pending_raw)
        else:
            outcome = self._compute_raw_outcome(new_state) or GameOutcome(
                winner_seats=[],
                winner_factions=[],
                reason="对局结束。",
                scores={sid: 0.0 for sid in new_state["seat_order"]},
                summary_stats={},
            )
        return self._finalize_game_over(new_state, outcome, events)

    def _resolve_meeting_vote(
        self,
        state: dict[str, Any],
        actions: dict[str, ActionInput],
    ) -> StepResult:
        new_state = copy.deepcopy(state)
        meeting = new_state["meeting"]
        alive_ids = self._alive_seat_ids(new_state)

        votes: dict[str, str] = {}
        for sid in alive_ids:
            act = actions.get(sid)
            if act is None or not self.validate_action(state, sid, act).ok:
                act = self.default_action(state, sid)
            votes[sid] = str(act.payload.get("vote_target", "skip"))

        meeting["votes"] = votes
        m_num = meeting["meeting_number"]
        new_state["phase_id"] = "meeting_tally"
        new_state["phase_label"] = f"圆桌唱票结算（第 {m_num} 次会议）"

        return StepResult(
            state=new_state,
            events=[],
            next_phase=PhaseTransition(
                round_no=int(new_state["round_no"]),
                phase_id="meeting_tally",
                phase_label=new_state["phase_label"],
            ),
        )

    def _advance_meeting_tally(self, new_state: dict[str, Any]) -> StepResult:
        meeting = new_state["meeting"]
        cfg = new_state["config"]
        votes: dict[str, str] = dict(meeting.get("votes") or {})

        # Tally with role vote_weight (supports future Mayor role with vote_weight=2).
        counts: dict[str, int] = {}
        for voter_sid, target in votes.items():
            voter = new_state["seats"][voter_sid]
            weight = int(get_role_spec(voter["role"]).vote_weight)
            counts[target] = counts.get(target, 0) + weight

        skip_votes = counts.get("skip", 0)
        candidate_counts = [(cnt, sid) for sid, cnt in counts.items() if sid != "skip"]
        candidate_counts.sort(key=lambda item: (-item[0], item[1]))

        ejected_seat_id: str | None = None
        if candidate_counts:
            top_cnt, top_sid = candidate_counts[0]
            tied_top = len(candidate_counts) >= 2 and candidate_counts[1][0] == top_cnt
            if (not tied_top) and top_cnt > skip_votes:
                ejected_seat_id = top_sid

        confirmed_role: str | None = None
        events: list[DomainEventDraft] = []

        if ejected_seat_id is not None:
            ejected = new_state["seats"][ejected_seat_id]
            ejected["alive"] = False
            ejected["ejected"] = True
            ejected["died_round"] = new_state["action_round"]
            ejected["death_cause"] = "ejected"
            if cfg.get("confirm_ejects", True):
                ejected["role_confirmed"] = True
                confirmed_role = ejected["role"]

            # Transfer any unfinished personal tasks of crew roles to shared_overflow_tasks.
            self._overflow_seat_tasks(new_state, ejected_seat_id)

            # Check role ejection hook (e.g. Jester immediate win override).
            ejected_spec = get_role_spec(ejected["role"])
            if ejected_spec.hooks.on_ejected is not None:
                win_override = ejected_spec.hooks.on_ejected(
                    RoleHookContext(
                        state=new_state,
                        seat_id=ejected_seat_id,
                        role_id=ejected["role"],
                    )
                )
                if win_override is not None and win_override.win_code == "JESTER_WIN":
                    new_state["jester_winner_seat_id"] = ejected_seat_id

        tally_record = {
            "votes": votes,
            "counts": counts,
            "vote_counts": counts,
            "ejected_seat_id": ejected_seat_id,
            "confirmed_role": confirmed_role,
            "ejected_role": confirmed_role,
        }
        meeting["last_round_tally"] = tally_record

        if ejected_seat_id is not None:
            ejected_name = new_state["seats"][ejected_seat_id]["name"]
            role_note = (
                f" 真实身份揭晓：【{get_role_spec(confirmed_role).display_name}】！"
                if confirmed_role
                else "（本局已关闭出局亮身份）"
            )
            tally_text = (
                f"🗳 唱票结束：{ejected_name}({ejected_seat_id}) 得票最高被弹出气闸！{role_note}"
            )
        else:
            tally_text = "🗳 唱票结束：平票或弃票占优，本轮无人被驱逐。"

        events.append(
            DomainEventDraft(
                event_type="game.meeting_tally",
                visibility=VisibilityScope(scope="public"),
                actor_seat_id=ejected_seat_id,
                payload=tally_record,
                summary_text=tally_text,
            )
        )

        # Strictly check outcome BEFORE entering last_words (04 P0-6: skip last_words if game ended).
        outcome = self.check_outcome(new_state)
        if outcome is not None:
            return self._finalize_game_over(new_state, outcome, events)

        if ejected_seat_id is not None and cfg.get("enable_last_words", True):
            new_state["pending_last_words_seat_id"] = ejected_seat_id
            new_state["phase_id"] = "last_words"
            new_state["phase_label"] = f"被驱逐者遗言（{new_state['seats'][ejected_seat_id]['name']}）"
            return StepResult(
                state=new_state,
                events=events,
                next_phase=PhaseTransition(
                    round_no=int(new_state["round_no"]),
                    phase_id="last_words",
                    phase_label=new_state["phase_label"],
                ),
            )

        return self._resume_action_phase_after_meeting(new_state, events)

    def _resume_action_phase_after_meeting(
        self,
        new_state: dict[str, Any],
        events: list[DomainEventDraft],
    ) -> StepResult:
        cfg = new_state["config"]
        # Post-meeting kill cooldown & global emergency cooldown.
        for sid in self._alive_seat_ids(new_state):
            s = new_state["seats"][sid]
            if s["role"] == "impostor":
                s["kill_cd"] = int(cfg["post_meeting_kill_cd"])
        new_state["emergency_meeting_global_cd"] = int(cfg["emergency_meeting_cooldown"])
        new_state["meeting"] = None

        next_round = int(new_state["action_round"]) + 1
        new_state["action_round"] = next_round
        new_state["round_no"] = next_round
        new_state["phase_id"] = "action_phase"
        new_state["phase_label"] = f"飞船行动阶段（第 {next_round} 回合）"

        for sid in self._alive_seat_ids(new_state):
            spec = get_role_spec(new_state["seats"][sid]["role"])
            if spec.hooks.on_round_start is not None:
                spec.hooks.on_round_start(
                    RoleHookContext(state=new_state, seat_id=sid, role_id=spec.role_id)
                )

        events.append(
            DomainEventDraft(
                event_type="game.action_round_started",
                visibility=VisibilityScope(scope="public"),
                payload={"action_round": next_round},
                summary_text=f"会议结束，进入第 {next_round} 行动回合。",
            )
        )
        return StepResult(
            state=new_state,
            events=events,
            next_phase=PhaseTransition(
                round_no=next_round,
                phase_id="action_phase",
                phase_label=new_state["phase_label"],
            ),
        )

    # ========================================================================
    # 7-Step Deterministic Action Resolution Pipeline (03 §1.4 & 04 P0-5)
    # ========================================================================

    def _resolve_action_phase(
        self,
        state: dict[str, Any],
        actions: dict[str, ActionInput],
        ctx: StepContext,
    ) -> StepResult:
        new_state = copy.deepcopy(state)
        cfg = new_state["config"]
        action_round = int(new_state["action_round"])
        alive_start = self._alive_seat_ids(new_state)
        events: list[DomainEventDraft] = []

        # --------------------------------------------------------------------
        # Step 0 — Normalize/Fallback actions & snapshot round-start state
        # --------------------------------------------------------------------
        normalized_actions: dict[str, ActionTurnPayload] = {}
        for sid in alive_start:
            act = actions.get(sid)
            if act is None or not self.validate_action(state, sid, act).ok:
                act = self.default_action(state, sid)
            normalized_actions[sid] = ActionTurnPayload.model_validate(act.payload)

        start_rooms: dict[str, str] = {
            sid: new_state["seats"][sid]["room"] for sid in alive_start
        }
        sabotage_at_start = copy.deepcopy(new_state.get("active_sabotage"))
        lights_out_at_start = (
            sabotage_at_start is not None and sabotage_at_start.get("type") == "lights_out"
        )
        unreported_bodies_at_start_by_room: dict[str, list[dict[str, Any]]] = {}
        for body in new_state["bodies"]:
            if not body.get("reported", False):
                unreported_bodies_at_start_by_room.setdefault(body["room"], []).append(body)

        # Clear last-round perception buffers for all seats & global god logs.
        for sid in new_state["seat_order"]:
            s = new_state["seats"][sid]
            s["last_round_clues"] = []
            s["heard_whispers"] = []
            s["impostor_chat_inbox"] = []
            s["cam_snapshot"] = None
            s["cam_red_light"] = False
            if s["alive"]:
                s["prev_room"] = start_rooms[sid]
        new_state["active_cam_watchers"] = []
        new_state["all_whispers_last_round"] = []
        new_state["all_impostor_chats_last_round"] = []
        new_state["move_trails_last_round"] = []
        new_state["vent_events_last_round"] = []

        # --------------------------------------------------------------------
        # Step 1 — Pre-departure communication (whisper & impostor_chat)
        # --------------------------------------------------------------------
        alive_impostors_start = [
            sid for sid in alive_start if new_state["seats"][sid]["role"] == "impostor"
        ]
        for sid in alive_start:
            payload = normalized_actions[sid]
            whisper_text = truncate_text(payload.whisper, MAX_WHISPER_CHARS)
            if whisper_text:
                room = start_rooms[sid]
                listeners = [
                    other for other in alive_start if other != sid and start_rooms[other] == room
                ]
                for listener in listeners:
                    new_state["seats"][listener]["heard_whispers"].append(
                        {"from_seat_id": sid, "text": whisper_text}
                    )
                new_state["all_whispers_last_round"].append(
                    {"room": room, "from_seat_id": sid, "text": whisper_text}
                )
                events.append(
                    DomainEventDraft(
                        event_type="game.whisper",
                        visibility=VisibilityScope(
                            scope="seats", seat_ids=sorted([sid, *listeners])
                        ),
                        actor_seat_id=sid,
                        payload={"room": room, "from_seat_id": sid, "text": whisper_text},
                        summary_text=(
                            f"🤫 {new_state['seats'][sid]['name']}({sid}) 在 "
                            f"{get_room_name(room)} 低语：「{whisper_text}」"
                        ),
                    )
                )

            if new_state["seats"][sid]["role"] == "impostor":
                imp_chat = truncate_text(payload.impostor_chat, MAX_IMPOSTOR_CHAT_CHARS)
                if imp_chat:
                    for fellow in alive_impostors_start:
                        if fellow != sid:
                            new_state["seats"][fellow]["impostor_chat_inbox"].append(
                                {"from_seat_id": sid, "text": imp_chat}
                            )
                    new_state["all_impostor_chats_last_round"].append(
                        {"from_seat_id": sid, "text": imp_chat}
                    )
                    events.append(
                        DomainEventDraft(
                            event_type="game.impostor_chat",
                            visibility=VisibilityScope(
                                scope="seats", seat_ids=list(alive_impostors_start)
                            ),
                            actor_seat_id=sid,
                            payload={"from_seat_id": sid, "text": imp_chat},
                            summary_text=(
                                f"🕶 内鬼密聊 {new_state['seats'][sid]['name']}({sid})：「{imp_chat}」"
                            ),
                        )
                    )

        # --------------------------------------------------------------------
        # Step 2 — Starting-room ambush kills & sheriff shots (BEFORE movement!)
        # --------------------------------------------------------------------
        kill_attempts: list[tuple[str, str, str]] = []  # (attacker, target, room)
        sheriff_attempts: list[tuple[str, str, str]] = []  # (sheriff, target, room)

        for sid in alive_start:
            p = normalized_actions[sid]
            s = new_state["seats"][sid]
            if (
                p.room_action == "kill"
                and s["role"] == "impostor"
                and s["kill_cd"] == 0
                and p.move_mode == "stay"
                and p.target_seat_id in alive_start
                and start_rooms[p.target_seat_id] == start_rooms[sid]
                and new_state["seats"][p.target_seat_id]["role"] != "impostor"
            ):
                kill_attempts.append((sid, p.target_seat_id, start_rooms[sid]))
            elif (
                p.room_action == "sheriff_shoot"
                and s["role"] == "sheriff"
                and s["sheriff_bullets_left"] > 0
                and s["sheriff_shoot_cd"] == 0
                and p.move_mode == "stay"
                and p.target_seat_id in alive_start
                and p.target_seat_id != sid
                and start_rooms[p.target_seat_id] == start_rooms[sid]
            ):
                sheriff_attempts.append((sid, p.target_seat_id, start_rooms[sid]))

        # Enforce team_kills_per_round_cap deterministically (no-bystander rooms win priority).
        team_cap = int(cfg["team_kills_per_round_cap"])
        active_kills = list(kill_attempts)
        if len(active_kills) > team_cap:
            scored: list[tuple[int, str, float, tuple[str, str, str]]] = []
            for att in active_kills:
                attacker, target, room = att
                bystanders = [
                    other
                    for other in alive_start
                    if start_rooms[other] == room and other not in {attacker, target}
                ]
                scored.append((len(bystanders), room, ctx.rng.random(), att))
            scored.sort(key=lambda x: (x[0], x[1], x[2]))
            active_kills = [item[3] for item in scored[:team_cap]]
            blocked_kills = [item[3] for item in scored[team_cap:]]
            for attacker, target, room in blocked_kills:
                clue = {
                    "type": "kill_blocked_team_cap",
                    "room": room,
                    "actor_seat_id": attacker,
                    "target_seat_id": target,
                    "from_room": None,
                    "to_room": None,
                    "blinded": False,
                    "text": "内鬼阵营本回合已达击杀上限，你的出手被取消（未消耗击杀冷却）。",
                }
                new_state["seats"][attacker]["last_round_clues"].append(clue)
                events.append(
                    DomainEventDraft(
                        event_type="game.kill_blocked_team_cap",
                        visibility=VisibilityScope(scope="seats", seat_ids=[attacker]),
                        actor_seat_id=attacker,
                        payload={"target_seat_id": target, "room": room},
                        summary_text=clue["text"],
                    )
                )

        # Simultaneous combat resolution (supports mutual kill between impostor & sheriff).
        # Map victim_id -> (killer_id, room, cause)
        deaths_this_step: dict[str, tuple[str, str, str]] = {}
        impostors_who_killed: set[str] = set()
        misfire_records: list[tuple[str, str, str]] = []  # (sheriff, intended_target, room)

        for attacker, target, room in active_kills:
            impostors_who_killed.add(attacker)
            new_state["seats"][attacker]["kill_cd"] = int(cfg["kill_cooldown"])
            new_state["seats"][attacker]["kills_count"] += 1
            deaths_this_step.setdefault(target, (attacker, room, "killed"))

        for sheriff, target, room in sheriff_attempts:
            new_state["seats"][sheriff]["sheriff_bullets_left"] -= 1
            if new_state["seats"][target]["role"] == "impostor":
                new_state["seats"][sheriff]["kills_count"] += 1
                deaths_this_step.setdefault(target, (sheriff, room, "sheriff_shot"))
            else:
                # Sheriff misfired on crew or jester -> sheriff dies, target is unharmed by shot!
                deaths_this_step.setdefault(sheriff, (sheriff, room, "sheriff_misfire"))
                misfire_records.append((sheriff, target, room))

        # Apply Step 2 deaths, spawn bodies, overflow crew tasks, emit god_only & witness clues.
        for victim_id, (killer_id, room, cause) in deaths_this_step.items():
            v_seat = new_state["seats"][victim_id]
            v_seat["alive"] = False
            v_seat["died_round"] = action_round
            v_seat["death_cause"] = cause
            self._overflow_seat_tasks(new_state, victim_id)
            new_state["bodies"].append(
                {
                    "victim_seat_id": victim_id,
                    "room": room,
                    "killed_round": action_round,
                    "killer_seat_id": killer_id,
                    "cause": cause,
                    "reported": False,
                }
            )
            k_name = new_state["seats"][killer_id]["name"]
            v_name = v_seat["name"]
            if cause == "sheriff_misfire":
                god_summary = (
                    f"💥 警长 {v_name}({victim_id}) 在 {get_room_name(room)} 误射好人/中立，走火自裁倒地！"
                )
            elif cause == "sheriff_shot":
                god_summary = (
                    f"🔫 警长 {k_name}({killer_id}) 在 {get_room_name(room)} 精准击毙内鬼 {v_name}({victim_id})！"
                )
            else:
                god_summary = (
                    f"🔪 {k_name}({killer_id}) 在 {get_room_name(room)} 伏击击杀了 {v_name}({victim_id})！"
                )
            events.append(
                DomainEventDraft(
                    event_type="game.player_killed",
                    visibility=VisibilityScope(scope="god_only"),
                    actor_seat_id=killer_id,
                    payload={
                        "killer_seat_id": killer_id,
                        "victim_seat_id": victim_id,
                        "room": room,
                        "cause": cause,
                    },
                    summary_text=god_summary,
                )
            )

        alive_after_combat = [sid for sid in alive_start if new_state["seats"][sid]["alive"]]

        # Deliver Step 2 witness clues to surviving bystanders in the starting room.
        for victim_id, (killer_id, room, cause) in deaths_this_step.items():
            if cause == "sheriff_misfire":
                continue
            v_name = new_state["seats"][victim_id]["name"]
            k_name = new_state["seats"][killer_id]["name"]
            for bystander in alive_after_combat:
                if start_rooms[bystander] != room or bystander == killer_id:
                    continue
                blinded = self._is_seat_blinded(new_state, bystander, lights_out_at_start)
                if blinded:
                    clue = {
                        "type": "witnessed_kill",
                        "room": room,
                        "actor_seat_id": None,
                        "target_seat_id": victim_id,
                        "from_room": None,
                        "to_room": None,
                        "blinded": True,
                        "text": f"黑暗中你在 {get_room_name(room)} 目击一道黑影袭击并放倒了 {v_name}({victim_id})！",
                    }
                else:
                    clue = {
                        "type": "witnessed_kill",
                        "room": room,
                        "actor_seat_id": killer_id,
                        "target_seat_id": victim_id,
                        "from_room": None,
                        "to_room": None,
                        "blinded": False,
                        "text": f"你在 {get_room_name(room)} 亲眼目击 {k_name}({killer_id}) 击倒了 {v_name}({victim_id})！",
                    }
                new_state["seats"][bystander]["last_round_clues"].append(clue)
                events.append(
                    DomainEventDraft(
                        event_type="game.witness_clue",
                        visibility=VisibilityScope(scope="seats", seat_ids=[bystander]),
                        actor_seat_id=None if blinded else killer_id,
                        payload=clue,
                        summary_text=clue["text"],
                    )
                )

        for sheriff, intended_target, room in misfire_records:
            sh_name = new_state["seats"][sheriff]["name"]
            for bystander in alive_after_combat:
                if start_rooms[bystander] != room:
                    continue
                blinded = self._is_seat_blinded(new_state, bystander, lights_out_at_start)
                if blinded:
                    text = f"黑暗中 {get_room_name(room)} 传来一声走火枪响，有人倒在了地上！"
                else:
                    if bystander == intended_target:
                        text = f"警长 {sh_name}({sheriff}) 在 {get_room_name(room)} 朝你开枪却因误射走火自裁倒地（你安然无恙）！"
                    else:
                        text = f"你在 {get_room_name(room)} 目击警长 {sh_name}({sheriff}) 开枪误射导致走火自裁！"
                clue = {
                    "type": "witnessed_sheriff_misfire",
                    "room": room,
                    "actor_seat_id": None if blinded else sheriff,
                    "target_seat_id": intended_target if bystander == intended_target else None,
                    "from_room": None,
                    "to_room": None,
                    "blinded": blinded,
                    "text": text,
                }
                new_state["seats"][bystander]["last_round_clues"].append(clue)
                events.append(
                    DomainEventDraft(
                        event_type="game.witness_clue",
                        visibility=VisibilityScope(scope="seats", seat_ids=[bystander]),
                        actor_seat_id=None if blinded else sheriff,
                        payload=clue,
                        summary_text=clue["text"],
                    )
                )

        # --------------------------------------------------------------------
        # Step 3 — Surviving players move simultaneously & generate sight clues
        # --------------------------------------------------------------------
        end_rooms: dict[str, str] = {}
        move_modes_used: dict[str, str] = {}
        engineers_who_vented: set[str] = set()

        for sid in alive_after_combat:
            p = normalized_actions[sid]
            src = start_rooms[sid]
            dst = p.move_to
            mode = p.move_mode
            end_rooms[sid] = dst
            move_modes_used[sid] = mode
            new_state["seats"][sid]["room"] = dst

            if mode == "vent":
                if new_state["seats"][sid]["role"] == "engineer":
                    new_state["seats"][sid]["engineer_vents_left"] -= 1
                    new_state["seats"][sid]["vent_cd"] = int(cfg["engineer_vent_cd"])
                    engineers_who_vented.add(sid)
                new_state["vent_events_last_round"].append(
                    {"seat_id": sid, "from_room": src, "to_room": dst}
                )

            if src != dst:
                trail = {
                    "seat_id": sid,
                    "from_room": src,
                    "to_room": dst,
                    "move_mode": mode,
                }
                new_state["move_trails_last_round"].append(trail)
                events.append(
                    DomainEventDraft(
                        event_type="game.player_moved",
                        visibility=VisibilityScope(scope="god_only"),
                        actor_seat_id=sid,
                        payload=trail,
                        summary_text=(
                            f"{new_state['seats'][sid]['name']}({sid}) "
                            f"通过 {'管道' if mode == 'vent' else '走廊'} "
                            f"{get_room_name(src)} → {get_room_name(dst)}"
                        ),
                    )
                )

        # 3a. Corridor crossings (A: R1->R2 and B: R2->R1 via walk)
        for i, a in enumerate(alive_after_combat):
            if move_modes_used[a] != "walk":
                continue
            for b in alive_after_combat[i + 1 :]:
                if move_modes_used[b] != "walk":
                    continue
                if start_rooms[a] == end_rooms[b] and end_rooms[a] == start_rooms[b]:
                    for viewer_id, other_id in ((a, b), (b, a)):
                        blinded = self._is_seat_blinded(new_state, viewer_id, lights_out_at_start)
                        if blinded:
                            text = (
                                f"黑暗中你在 {get_room_name(start_rooms[viewer_id])}↔"
                                f"{get_room_name(end_rooms[viewer_id])} 走廊与一道黑影擦肩而过。"
                            )
                        else:
                            o_name = new_state["seats"][other_id]["name"]
                            text = (
                                f"你在走廊与 {o_name}({other_id}) 擦肩而过（对方正前往 "
                                f"{get_room_name(end_rooms[other_id])}）。"
                            )
                        clue = {
                            "type": "corridor_crossing",
                            "room": end_rooms[viewer_id],
                            "actor_seat_id": None if blinded else other_id,
                            "target_seat_id": None,
                            "from_room": start_rooms[other_id],
                            "to_room": end_rooms[other_id],
                            "blinded": blinded,
                            "text": text,
                        }
                        new_state["seats"][viewer_id]["last_round_clues"].append(clue)

        # 3b. Departure witnesses (stayed in R1, saw mover leave via walk or vent)
        for watcher in alive_after_combat:
            if move_modes_used[watcher] != "stay":
                continue
            w_room = start_rooms[watcher]
            blinded = self._is_seat_blinded(new_state, watcher, lights_out_at_start)
            for mover in alive_after_combat:
                if mover == watcher or start_rooms[mover] != w_room or end_rooms[mover] == w_room:
                    continue
                m_mode = move_modes_used[mover]
                m_name = new_state["seats"][mover]["name"]
                if m_mode == "vent":
                    clue_type = "saw_vent_enter"
                    if blinded:
                        text = f"黑暗中你在 {get_room_name(w_room)} 听到舱盖声，一道黑影钻入了管道！"
                    else:
                        text = f"你在 {get_room_name(w_room)} 亲眼目击 {m_name}({mover}) 钻入了管道！"
                else:
                    clue_type = "saw_leave"
                    if blinded:
                        text = f"黑暗中一道黑影离开了 {get_room_name(w_room)}。"
                    else:
                        text = f"你看到 {m_name}({mover}) 从 {get_room_name(w_room)} 走向 {get_room_name(end_rooms[mover])}。"
                clue = {
                    "type": clue_type,
                    "room": w_room,
                    "actor_seat_id": None if blinded else mover,
                    "target_seat_id": None,
                    "from_room": w_room,
                    "to_room": None if (blinded or m_mode == "vent") else end_rooms[mover],
                    "blinded": blinded,
                    "text": text,
                }
                new_state["seats"][watcher]["last_round_clues"].append(clue)

        # 3c. Arrival witnesses (ended in R2, saw mover arrive via walk or vent)
        for watcher in alive_after_combat:
            w_room = end_rooms[watcher]
            blinded = self._is_seat_blinded(new_state, watcher, lights_out_at_start)
            for mover in alive_after_combat:
                if mover == watcher or end_rooms[mover] != w_room or start_rooms[mover] == w_room:
                    continue
                m_mode = move_modes_used[mover]
                m_name = new_state["seats"][mover]["name"]
                if m_mode == "vent":
                    clue_type = "saw_vent_exit"
                    if blinded:
                        text = f"黑暗中 {get_room_name(w_room)} 的管道舱盖弹开，一道黑影从中钻出！"
                    else:
                        text = f"你在 {get_room_name(w_room)} 亲眼目击 {m_name}({mover}) 从管道中钻出！"
                else:
                    clue_type = "saw_enter"
                    if blinded:
                        text = f"黑暗中一道黑影进入了 {get_room_name(w_room)}。"
                    else:
                        text = f"你看到 {m_name}({mover}) 从 {get_room_name(start_rooms[mover])} 走进了 {get_room_name(w_room)}。"
                clue = {
                    "type": clue_type,
                    "room": w_room,
                    "actor_seat_id": None if blinded else mover,
                    "target_seat_id": None,
                    "from_room": None if (blinded or m_mode == "vent") else start_rooms[mover],
                    "to_room": w_room,
                    "blinded": blinded,
                    "text": text,
                }
                new_state["seats"][watcher]["last_round_clues"].append(clue)

        # --------------------------------------------------------------------
        # Step 4 — Non-combat room actions (do_task / fake_task / fix / cams / sabotage)
        # --------------------------------------------------------------------
        sabotage_fixed_this_round = False
        pending_sabotage: str | None = None
        pending_sabotage_actor: str | None = None
        cam_watchers: list[str] = []

        for sid in alive_after_combat:
            p = normalized_actions[sid]
            s = new_state["seats"][sid]
            room = end_rooms[sid]
            spec = get_role_spec(s["role"])

            if p.room_action == "do_task" and spec.counts_toward_tasks:
                completed_task = self._consume_one_task(new_state, sid, room)
                if completed_task is not None:
                    new_state["completed_tasks"] = int(new_state["completed_tasks"]) + 1
                    s["tasks_completed_count"] += 1
                    events.append(
                        DomainEventDraft(
                            event_type="game.task_completed_private",
                            visibility=VisibilityScope(scope="seats", seat_ids=[sid]),
                            actor_seat_id=sid,
                            payload={
                                "room": room,
                                "task_name": completed_task["name"],
                                "is_shared": completed_task.get("is_shared", False),
                                "is_visual_scan": completed_task.get("is_visual_scan", False),
                            },
                            summary_text=f"✅ 你在 {get_room_name(room)} 完成了任务：{completed_task['name']}。",
                        )
                    )
                    events.append(
                        DomainEventDraft(
                            event_type="game.task_progress_updated",
                            visibility=VisibilityScope(scope="public"),
                            payload={
                                "completed": new_state["completed_tasks"],
                                "total": new_state["total_tasks"],
                            },
                            summary_text=(
                                f"🔧 飞船总任务进度推进至 "
                                f"{new_state['completed_tasks']}/{new_state['total_tasks']}。"
                            ),
                        )
                    )
                    # Unified medbay bio-scan visual self-clearing witness rule (03 §1.1 & §1.4)
                    if (
                        room == "medbay"
                        and completed_task.get("is_visual_scan", False)
                        and not lights_out_at_start
                    ):
                        medbay_witnesses = [
                            other
                            for other in alive_after_combat
                            if other != sid and end_rooms[other] == "medbay"
                        ]
                        for w in medbay_witnesses:
                            scan_clue = {
                                "type": "witnessed_medbay_scan",
                                "room": "medbay",
                                "actor_seat_id": sid,
                                "target_seat_id": None,
                                "from_room": None,
                                "to_room": None,
                                "blinded": False,
                                "text": (
                                    f"你在医疗室亲眼目击 {s['name']}({sid}) 完成了生物特征扫描（铁好人视觉自证）！"
                                ),
                            }
                            new_state["seats"][w]["last_round_clues"].append(scan_clue)
                        if medbay_witnesses:
                            events.append(
                                DomainEventDraft(
                                    event_type="game.medbay_scan_witnessed",
                                    visibility=VisibilityScope(
                                        scope="seats",
                                        seat_ids=sorted([sid, *medbay_witnesses]),
                                    ),
                                    actor_seat_id=sid,
                                    payload={
                                        "scanner_seat_id": sid,
                                        "witnesses": medbay_witnesses,
                                        "room": "medbay",
                                    },
                                    summary_text=(
                                        f"🧬 {s['name']}({sid}) 在医疗室完成生物特征扫描，被同房存活者目击自证！"
                                    ),
                                )
                            )

            elif p.room_action == "fake_task":
                events.append(
                    DomainEventDraft(
                        event_type="game.fake_task",
                        visibility=VisibilityScope(scope="god_only"),
                        actor_seat_id=sid,
                        payload={"seat_id": sid, "room": room},
                        summary_text=f"🎭 {s['name']}({sid}) 在 {get_room_name(room)} 假装做任务。",
                    )
                )

            elif p.room_action == "fix_sabotage" and sabotage_at_start is not None:
                active_sab = new_state.get("active_sabotage")
                if active_sab is not None:
                    if active_sab["type"] == "lights_out" and room == "electrical":
                        new_state["active_sabotage"] = None
                        sabotage_fixed_this_round = True
                        if not active_sab.get("god_surge", False):
                            new_state["sabotage_cd"] = int(cfg["sabotage_cooldown"])
                        events.append(
                            DomainEventDraft(
                                event_type="game.sabotage_fixed",
                                visibility=VisibilityScope(scope="public"),
                                actor_seat_id=sid,
                                payload={"sabotage_type": "lights_out", "room": room},
                                summary_text="💡 电力室配电箱修复完毕，全船照明与监控恢复正常！",
                            )
                        )
                    elif active_sab["type"] == "reactor_meltdown":
                        if active_sab.get("dual_point", False):
                            if room == "reactor":
                                active_sab["fixed_reactor"] = True
                            elif room == "navigation":
                                active_sab["fixed_navigation"] = True
                            if active_sab["fixed_reactor"] and active_sab["fixed_navigation"]:
                                new_state["active_sabotage"] = None
                                sabotage_fixed_this_round = True
                                new_state["sabotage_cd"] = int(cfg["sabotage_cooldown"])
                                events.append(
                                    DomainEventDraft(
                                        event_type="game.sabotage_fixed",
                                        visibility=VisibilityScope(scope="public"),
                                        actor_seat_id=sid,
                                        payload={"sabotage_type": "reactor_meltdown", "room": room},
                                        summary_text="✅ 反应堆与导航室双点稳压完成，反应堆熔毁危机解除！",
                                    )
                                )
                        else:
                            if room == "reactor":
                                active_sab["fix_points"] = int(active_sab.get("fix_points", 0)) + 1
                                if active_sab["fix_points"] >= int(active_sab.get("required_points", 2)):
                                    new_state["active_sabotage"] = None
                                    sabotage_fixed_this_round = True
                                    new_state["sabotage_cd"] = int(cfg["sabotage_cooldown"])
                                    events.append(
                                        DomainEventDraft(
                                            event_type="game.sabotage_fixed",
                                            visibility=VisibilityScope(scope="public"),
                                            actor_seat_id=sid,
                                            payload={"sabotage_type": "reactor_meltdown", "room": room},
                                            summary_text="✅ 反应堆修复点达标，熔毁危机成功解除！",
                                        )
                                    )

            elif p.room_action == "watch_cams" and room == "security":
                cam_watchers.append(sid)

            elif (
                p.room_action == "sabotage"
                and s["role"] == "impostor"
                and sabotage_at_start is None
                and new_state["sabotage_cd"] == 0
                and pending_sabotage is None
                and p.sabotage_type in {"lights_out", "reactor_meltdown"}
            ):
                pending_sabotage = p.sabotage_type
                pending_sabotage_actor = sid

            # Invoke custom role action hook if defined.
            if spec.hooks.on_resolve_custom_action is not None:
                spec.hooks.on_resolve_custom_action(
                    RoleHookContext(state=new_state, seat_id=sid, role_id=s["role"]),
                    p.model_dump(mode="json"),
                )

        # Deliver camera snapshots & cam_red_light counterplay.
        new_state["active_cam_watchers"] = list(cam_watchers)
        if cam_watchers:
            if lights_out_at_start:
                snow = {
                    "signal_lost": True,
                    "reason": "电力中断，监控画面受干扰呈现雪花信号。",
                    "rooms": {},
                }
                for watcher in cam_watchers:
                    new_state["seats"][watcher]["cam_snapshot"] = copy.deepcopy(snow)
            else:
                cam_rooms_data: dict[str, dict[str, Any]] = {}
                for m_room in MONITORED_ROOMS:
                    occupants = [
                        sid for sid in alive_after_combat if end_rooms[sid] == m_room
                    ]
                    bodies_in_m = [
                        {"victim_seat_id": b["victim_seat_id"]}
                        for b in new_state["bodies"]
                        if b["room"] == m_room and not b.get("reported", False)
                    ]
                    movements: list[dict[str, Any]] = []
                    for sid in alive_after_combat:
                        src, dst, mode = start_rooms[sid], end_rooms[sid], move_modes_used[sid]
                        if src == dst:
                            continue
                        if dst == m_room:
                            movements.append(
                                {
                                    "seat_id": sid,
                                    "direction": "enter",
                                    "via": mode,
                                    "from_room": None if mode == "vent" else src,
                                }
                            )
                        elif src == m_room:
                            movements.append(
                                {
                                    "seat_id": sid,
                                    "direction": "leave",
                                    "via": mode,
                                    "to_room": None if mode == "vent" else dst,
                                }
                            )
                    cam_rooms_data[m_room] = {
                        "room": m_room,
                        "occupants_end": occupants,
                        "bodies": bodies_in_m,
                        "movements": movements,
                    }
                    # Counterplay: light up cam_red_light for everyone currently inside monitored rooms.
                    for occ in occupants:
                        new_state["seats"][occ]["cam_red_light"] = True

                snapshot_payload = {
                    "signal_lost": False,
                    "reason": "",
                    "rooms": cam_rooms_data,
                }
                for watcher in cam_watchers:
                    new_state["seats"][watcher]["cam_snapshot"] = copy.deepcopy(snapshot_payload)
                    events.append(
                        DomainEventDraft(
                            event_type="game.cam_snapshot",
                            visibility=VisibilityScope(scope="seats", seat_ids=[watcher]),
                            actor_seat_id=watcher,
                            payload=snapshot_payload,
                            summary_text="📹 你查看了监控室 3 路实时画面（餐厅/货舱/反应堆）。",
                        )
                    )

        # Check immediate win conditions (tasks completed / all impostors killed / parity) BEFORE meeting!
        pre_meeting_outcome = self.check_outcome(new_state)
        if pre_meeting_outcome is not None:
            return self._finalize_game_over(new_state, pre_meeting_outcome, events)

        # --------------------------------------------------------------------
        # Step 5 — Meeting interrupt arbitration (report_body > call_meeting)
        # --------------------------------------------------------------------
        report_candidates: list[tuple[str, str, str]] = []  # (reporter, room, victim_id)
        call_candidates: list[str] = []

        for sid in alive_after_combat:
            p = normalized_actions[sid]
            if (
                p.room_action == "report_body"
                and p.move_mode == "stay"
                and start_rooms[sid] in unreported_bodies_at_start_by_room
            ):
                bodies_here = unreported_bodies_at_start_by_room[start_rooms[sid]]
                report_candidates.append(
                    (sid, start_rooms[sid], bodies_here[0]["victim_seat_id"])
                )
            elif (
                p.room_action == "call_meeting"
                and end_rooms[sid] == "cafeteria"
                and sabotage_at_start is None
                and new_state["emergency_meeting_global_cd"] == 0
                and new_state["seats"][sid]["emergency_meetings_left"] > 0
            ):
                call_candidates.append(sid)

        if report_candidates:
            main_reporter, body_room, victim_id = report_candidates[0]
            co_reporters = [r[0] for r in report_candidates[1:]]
            for b in new_state["bodies"]:
                if b["room"] == body_room:
                    b["reported"] = True
            new_state["active_sabotage"] = None
            new_state["meeting_trigger"] = {
                "trigger_type": "report_body",
                "caller_seat_id": main_reporter,
                "co_reporters": co_reporters,
                "body_room": body_room,
                "body_victim_seat_id": victim_id,
                "announcement": None,
            }
            new_state["phase_id"] = "meeting_briefing"
            new_state["phase_label"] = "紧急会议通报"
            return StepResult(
                state=new_state,
                events=events,
                next_phase=PhaseTransition(
                    round_no=int(new_state["round_no"]),
                    phase_id="meeting_briefing",
                    phase_label="紧急会议通报",
                ),
            )

        if call_candidates:
            caller = call_candidates[0]
            new_state["seats"][caller]["emergency_meetings_left"] -= 1
            new_state["active_sabotage"] = None
            new_state["meeting_trigger"] = {
                "trigger_type": "call_meeting",
                "caller_seat_id": caller,
                "co_reporters": call_candidates[1:],
                "body_room": None,
                "body_victim_seat_id": None,
                "announcement": None,
            }
            new_state["phase_id"] = "meeting_briefing"
            new_state["phase_label"] = "紧急会议通报"
            return StepResult(
                state=new_state,
                events=events,
                next_phase=PhaseTransition(
                    round_no=int(new_state["round_no"]),
                    phase_id="meeting_briefing",
                    phase_label="紧急会议通报",
                ),
            )

        # --------------------------------------------------------------------
        # Step 6 & 7 — Cooldown tick, sabotage countdown/activation, outcome check
        # --------------------------------------------------------------------
        for sid in alive_after_combat:
            s = new_state["seats"][sid]
            if s["role"] == "impostor" and sid not in impostors_who_killed and s["kill_cd"] > 0:
                s["kill_cd"] -= 1
            if s["role"] == "sheriff" and s["sheriff_shoot_cd"] > 0:
                s["sheriff_shoot_cd"] -= 1
            if s["role"] == "engineer" and sid not in engineers_who_vented and s["vent_cd"] > 0:
                s["vent_cd"] -= 1

        if not sabotage_fixed_this_round and new_state["sabotage_cd"] > 0:
            new_state["sabotage_cd"] -= 1
        if new_state["emergency_meeting_global_cd"] > 0:
            new_state["emergency_meeting_global_cd"] -= 1

        # Tick existing active sabotage (reactor countdown or god blackout surge expiry).
        cur_sab = new_state.get("active_sabotage")
        if cur_sab is not None:
            if cur_sab["type"] == "reactor_meltdown":
                cur_sab["countdown"] = int(cur_sab["countdown"]) - 1
            elif cur_sab["type"] == "lights_out" and cur_sab.get("god_surge", False):
                rem = int(cur_sab.get("remaining_rounds", 1)) - 1
                if rem <= 0:
                    new_state["active_sabotage"] = None
                    events.append(
                        DomainEventDraft(
                            event_type="game.sabotage_fixed",
                            visibility=VisibilityScope(scope="public"),
                            payload={"sabotage_type": "lights_out", "god_surge_expired": True},
                            summary_text="💡 宇宙磁暴消退，飞船照明自动恢复。",
                        )
                    )
                else:
                    cur_sab["remaining_rounds"] = rem

        # Activate newly queued sabotage at round end (never retroactively corrupts this round's witnesses).
        if pending_sabotage is not None and new_state.get("active_sabotage") is None:
            if pending_sabotage == "lights_out":
                new_state["active_sabotage"] = {
                    "type": "lights_out",
                    "god_surge": False,
                }
                sab_text = "⚡ 警报！电力室线路遭破坏，全船陷入关灯断电状态（请前往 electrical 修复）！"
            else:
                dual = len(new_state["seat_order"]) >= 6
                countdown = int(cfg["reactor_countdown_rounds"])
                new_state["active_sabotage"] = {
                    "type": "reactor_meltdown",
                    "countdown": countdown,
                    "dual_point": dual,
                    "fix_points": 0,
                    "required_points": 2,
                    "fixed_reactor": False,
                    "fixed_navigation": False,
                }
                fix_hint = (
                    "请前往 reactor 与 navigation 各修复 1 次"
                    if dual
                    else "请前往 reactor 累计修复 2 次"
                )
                sab_text = f"☢ 危急！反应堆核心过载，将在 {countdown} 回合后熔毁（{fix_hint}）！"
            events.append(
                DomainEventDraft(
                    event_type="game.sabotage_triggered",
                    visibility=VisibilityScope(scope="public"),
                    actor_seat_id=None,  # NEVER reveal which impostor triggered sabotage!
                    payload={"sabotage_type": pending_sabotage},
                    summary_text=sab_text,
                )
            )
            events.append(
                DomainEventDraft(
                    event_type="game.sabotage_triggered_god",
                    visibility=VisibilityScope(scope="god_only"),
                    actor_seat_id=pending_sabotage_actor,
                    payload={
                        "sabotage_type": pending_sabotage,
                        "actor_seat_id": pending_sabotage_actor,
                    },
                    summary_text=(
                        f"🕶 {new_state['seats'][pending_sabotage_actor]['name']}({pending_sabotage_actor}) "
                        f"发动了破坏：{pending_sabotage}"
                    ),
                )
            )

        # Check if max action round limit has been reached after completing this round.
        if action_round >= int(cfg["max_action_rounds"]):
            new_state["max_round_reached"] = True

        outcome = self.check_outcome(new_state)
        if outcome is not None:
            return self._finalize_game_over(new_state, outcome, events)

        # Advance to next action round.
        next_round = action_round + 1
        new_state["action_round"] = next_round
        new_state["round_no"] = next_round
        new_state["phase_id"] = "action_phase"
        new_state["phase_label"] = f"飞船行动阶段（第 {next_round} 回合）"

        for sid in alive_after_combat:
            spec = get_role_spec(new_state["seats"][sid]["role"])
            if spec.hooks.on_round_start is not None:
                spec.hooks.on_round_start(
                    RoleHookContext(state=new_state, seat_id=sid, role_id=spec.role_id)
                )

        return StepResult(
            state=new_state,
            events=events,
            next_phase=PhaseTransition(
                round_no=next_round,
                phase_id="action_phase",
                phase_label=new_state["phase_label"],
            ),
        )

    # ========================================================================
    # Optional Phase Hooks & God Cards
    # ========================================================================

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
    # Strict Zero-Leakage View Projection (03 §2.1 & §2.2)
    # ========================================================================

    def render_view(self, state: dict[str, Any], viewer: str) -> ViewProjection:
        is_game_over = (
            state["phase_id"] in {"game_over", "post_game_chat"}
            or state.get("outcome") is not None
            or state.get("pending_outcome") is not None
        )
        seats = state["seats"]
        seat_order = state["seat_order"]

        alive_seats_pub = [
            {
                "seat_id": sid,
                "name": seats[sid]["name"],
                "color": seats[sid]["color"],
            }
            for sid in seat_order
            if seats[sid]["alive"]
        ]
        dead_seats_pub = []
        for sid in seat_order:
            if not seats[sid]["alive"]:
                entry: dict[str, Any] = {
                    "seat_id": sid,
                    "name": seats[sid]["name"],
                    "color": seats[sid]["color"],
                }
                if is_game_over or seats[sid].get("role_confirmed", False):
                    entry["confirmed_role"] = seats[sid]["role"]
                dead_seats_pub.append(entry)

        active_sab_pub = self._format_public_sabotage(state.get("active_sabotage"))

        meeting_pub: dict[str, Any] | None = None
        if state.get("meeting") is not None:
            m = state["meeting"]
            current_speaker: str | None = None
            if state["phase_id"] in {"meeting_speak_r1", "meeting_speak_r2"}:
                idx = int(m.get("speak_index", 0))
                order = m.get("speak_order", [])
                if 0 <= idx < len(order):
                    current_speaker = order[idx]
            elif state["phase_id"] == "meeting_cross_exam":
                idx = int(m.get("speak_index", 0))
                queue = m.get("cross_exam_queue", [])
                if 0 <= idx < len(queue):
                    current_speaker = queue[idx]

            meeting_pub = {
                "trigger_type": m["trigger_type"],
                "caller_seat_id": m["caller_seat_id"],
                "co_reporters": list(m.get("co_reporters", [])),
                "body_room": m.get("body_room"),
                "body_victim_seat_id": m.get("body_victim_seat_id"),
                "speak_round": m.get("speak_round", 1),
                "current_speaker_seat_id": current_speaker,
                "speaking_order": list(m.get("speak_order", [])),
                "speeches": list(m.get("speeches", [])),
                "cross_exam_targets": list(m.get("cross_exam_queue", [])),
                "cross_exam_queue": list(m.get("cross_exam_queue", [])),
                "pre_meeting_rooms": dict(m.get("pre_meeting_rooms", {})) if viewer == "god" else None,
                "last_round_tally": m.get("last_round_tally"),
                "last_words_seat_id": state.get("pending_last_words_seat_id"),
            }

        final_roles: dict[str, dict[str, str]] | None = None
        public_outcome: dict[str, Any] | None = None
        if is_game_over:
            final_roles = {
                sid: {"role": seats[sid]["role"], "faction": seats[sid]["faction"]}
                for sid in seat_order
            }
            raw_outcome = state.get("outcome") or state.get("pending_outcome")
            if raw_outcome is not None:
                public_outcome = copy.deepcopy(raw_outcome)
            else:
                computed = self._compute_raw_outcome(state)
                if computed is not None:
                    public_outcome = computed.model_dump(mode="json")

        overflow_counts = {
            r: len(tasks)
            for r, tasks in state.get("shared_overflow_tasks", {}).items()
            if tasks
        }

        public_board = ImpostorPublicBoard(
            action_round=int(state["action_round"]),
            meeting_number=int(state["meeting_number"]),
            alive_seats=alive_seats_pub,
            dead_seats=dead_seats_pub,
            task_progress={
                "completed": int(state["completed_tasks"]),
                "total": int(state["total_tasks"]),
            },
            active_sabotage=active_sab_pub,
            god_active_effects=list(state.get("god_active_effects", [])),
            shared_overflow_tasks_by_room=overflow_counts,
            meeting_public=meeting_pub,
            final_roles=final_roles,
            outcome=public_outcome,
            post_game_comments=list(state.get("post_game_comments", [])) or None,
        ).model_dump(mode="json")

        if viewer == "god":
            private_state = self._build_god_private_state(state)
            ui_hints = {
                "map": export_map_metadata(),
                "lights_out": bool(
                    state.get("active_sabotage")
                    and state["active_sabotage"]["type"] == "lights_out"
                ),
            }
            return ViewProjection(
                viewer="god",
                game_id="space_impostor",
                round_no=int(state["round_no"]),
                phase_id=str(state["phase_id"]),
                phase_label=str(state["phase_label"]),
                public_board=public_board,
                private_state=private_state,
                ui_hints=ui_hints,
            )

        if viewer not in seats:
            raise KeyError(f"Unknown viewer '{viewer}' in space_impostor.render_view.")

        private_state = self._build_player_private_state(state, viewer, is_game_over)
        ui_hints = {
            "current_room": seats[viewer]["room"],
            "lights_blinded": bool(private_state["local_perception"]["lights_blinded"]),
        }
        return ViewProjection(
            viewer=viewer,
            game_id="space_impostor",
            round_no=int(state["round_no"]),
            phase_id=str(state["phase_id"]),
            phase_label=str(state["phase_label"]),
            public_board=public_board,
            private_state=private_state,
            ui_hints=ui_hints,
        )

    def _build_god_private_state(self, state: dict[str, Any]) -> dict[str, Any]:
        """Strictly pure plugin omniscient state (NO mental_model / pending_actions / inner_thought)."""
        seats = state["seats"]
        all_seats: dict[str, dict[str, Any]] = {}
        for sid in state["seat_order"]:
            s = seats[sid]
            spec = get_role_spec(s["role"])
            tasks_done = sum(1 for t in s["personal_tasks"] if t["completed"]) if spec.counts_toward_tasks else 0
            tasks_total = len(s["personal_tasks"]) if spec.counts_toward_tasks else 0
            cooldowns: dict[str, int] = {
                "emergency_meeting_global": int(state["emergency_meeting_global_cd"]),
            }
            if s["role"] == "impostor":
                cooldowns["kill"] = int(s["kill_cd"])
                cooldowns["sabotage"] = int(state["sabotage_cd"])
            elif s["role"] == "sheriff":
                cooldowns["sheriff_shoot"] = int(s["sheriff_shoot_cd"])
            elif s["role"] == "engineer":
                cooldowns["vent"] = int(s["vent_cd"])

            all_seats[sid] = {
                "room": s["room"],
                "prev_room": s["prev_room"],
                "role": s["role"],
                "faction": s["faction"],
                "alive": s["alive"],
                "cooldowns": cooldowns,
                "tasks_completed": tasks_done,
                "tasks_total": tasks_total,
                "truth_serum_active": bool(s.get("truth_serum_prompt")),
            }

        god_priv = ImpostorGodPrivateState(
            all_seats=all_seats,
            all_bodies=[copy.deepcopy(b) for b in state.get("bodies", [])],
            active_cam_watchers=list(state.get("active_cam_watchers", [])),
            all_whispers_last_round=[
                copy.deepcopy(w) for w in state.get("all_whispers_last_round", [])
            ],
            all_impostor_chats_last_round=[
                copy.deepcopy(c) for c in state.get("all_impostor_chats_last_round", [])
            ],
            shared_overflow_tasks={
                r: copy.deepcopy(ts)
                for r, ts in state.get("shared_overflow_tasks", {}).items()
                if ts
            },
            move_trails_last_round=[
                copy.deepcopy(m) for m in state.get("move_trails_last_round", [])
            ],
            vent_events_last_round=[
                copy.deepcopy(v) for v in state.get("vent_events_last_round", [])
            ],
        )
        return god_priv.model_dump(mode="json")

    def _build_player_private_state(
        self,
        state: dict[str, Any],
        seat_id: str,
        is_game_over: bool,
    ) -> dict[str, Any]:
        seats = state["seats"]
        s = seats[seat_id]
        role_id = s["role"]
        spec = get_role_spec(role_id)
        cur_room = s["room"]

        cooldowns: dict[str, int] = {
            "emergency_meeting_global": int(state["emergency_meeting_global_cd"]),
        }
        if role_id == "impostor":
            cooldowns["kill"] = int(s["kill_cd"])
            cooldowns["sabotage"] = int(state["sabotage_cd"])
        elif role_id == "sheriff":
            cooldowns["sheriff_shoot"] = int(s["sheriff_shoot_cd"])
        elif role_id == "engineer":
            cooldowns["vent"] = int(s["vent_cd"])

        self_dict: dict[str, Any] = {
            "seat_id": seat_id,
            "role": role_id,
            "faction": s["faction"],
            "alive": s["alive"],
            "room": cur_room,
            "cooldowns": cooldowns,
            "emergency_meetings_left": int(s["emergency_meetings_left"]),
            "personal_tasks": copy.deepcopy(s["personal_tasks"]),
            "shared_tasks_here": (
                copy.deepcopy(state["shared_overflow_tasks"].get(cur_room, []))
                if (s["alive"] and spec.counts_toward_tasks)
                else []
            ),
        }

        if role_id == "impostor":
            self_dict["fellow_impostors"] = [
                sid
                for sid in state["seat_order"]
                if sid != seat_id and seats[sid]["role"] == "impostor"
            ]

        if s.get("truth_serum_prompt"):
            self_dict["truth_serum_prompt"] = s["truth_serum_prompt"]

        # Role hook private data (e.g. sheriff_bullets_left, engineer_vents_left)
        if spec.hooks.on_build_private_view is not None:
            extra_priv = spec.hooks.on_build_private_view(
                RoleHookContext(state=state, seat_id=seat_id, role_id=role_id)
            )
            if extra_priv:
                self_dict.update(extra_priv)

        # Dead seats receive frozen local perception until game_over (zero spoiler leak!).
        if (not s["alive"]) and (not is_game_over):
            local_perception: dict[str, Any] = {
                "lights_blinded": False,
                "room_occupants": [],
                "room_silhouettes_count": None,
                "bodies_here": [],
                "cam_red_light": False,
                "last_round_clues": [],
                "heard_whispers": [],
                "cam_snapshot": None,
                "anonymous_tips": [],
            }
        else:
            active_sab = state.get("active_sabotage")
            lights_out_now = (
                active_sab is not None and active_sab.get("type") == "lights_out"
            )
            lights_blinded = lights_out_now and (not spec.night_vision_in_blackout)

            other_same_room = [
                sid
                for sid in self._alive_seat_ids(state)
                if sid != seat_id and seats[sid]["room"] == cur_room
            ]

            bodies_here = [
                {"victim_seat_id": b["victim_seat_id"]}
                for b in state.get("bodies", [])
                if b["room"] == cur_room and not b.get("reported", False)
            ]

            local_perception = {
                "lights_blinded": lights_blinded,
                "room_occupants": None if lights_blinded else other_same_room,
                "room_silhouettes_count": len(other_same_room) if lights_blinded else None,
                "bodies_here": bodies_here,
                "cam_red_light": bool(s.get("cam_red_light", False)),
                "last_round_clues": copy.deepcopy(s.get("last_round_clues", [])),
                "heard_whispers": copy.deepcopy(s.get("heard_whispers", [])),
                "cam_snapshot": copy.deepcopy(s.get("cam_snapshot")),
                "anonymous_tips": list(s.get("anonymous_tips", [])),
            }
            if role_id == "impostor":
                local_perception["impostor_chat_inbox"] = copy.deepcopy(
                    s.get("impostor_chat_inbox", [])
                )

        meeting_priv: dict[str, Any] | None = None
        if state.get("meeting") is not None:
            challenges = state["meeting"].get("challenges", {}).get(seat_id, [])
            meeting_priv = {
                "challenges_against_you": copy.deepcopy(challenges),
            }

        player_priv = ImpostorPlayerPrivateState(
            self=self_dict,
            local_perception=local_perception,
            meeting_private=meeting_priv,
        )
        return player_priv.model_dump(mode="json")

    # ========================================================================
    # Outcome Evaluation (Strict 6-Tier Priority per 03 §1.2)
    # ========================================================================

    def check_outcome(self, state: dict[str, Any]) -> GameOutcome | None:
        if state.get("outcome") is not None:
            return GameOutcome.model_validate(state["outcome"])
        if state.get("phase_id") == "post_game_chat":
            return None
        return self._compute_raw_outcome(state)

    def _compute_raw_outcome(self, state: dict[str, Any]) -> GameOutcome | None:
        seats = state["seats"]
        seat_order = state["seat_order"]
        impostors_all = [sid for sid in seat_order if seats[sid]["role"] == "impostor"]
        crew_all = [sid for sid in seat_order if seats[sid]["faction"] == "crew"]

        alive_impostors = [sid for sid in impostors_all if seats[sid]["alive"]]
        alive_non_impostors = [
            sid for sid in seat_order if seats[sid]["alive"] and seats[sid]["role"] != "impostor"
        ]

        # Priority 1: Jester ejected win override
        jester_winner = state.get("jester_winner_seat_id")
        if jester_winner is not None:
            j_name = seats[jester_winner]["name"]
            return self._build_outcome(
                state=state,
                winner_seats=[jester_winner],
                winner_factions=["neutral"],
                win_code="JESTER_WIN",
                reason=f"呆呆鸟 {j_name}({jester_winner}) 在圆桌投票中被驱逐，触发抢断独赢！",
            )

        # Priority 2: Reactor meltdown countdown <= 0
        sab = state.get("active_sabotage")
        if (
            sab is not None
            and sab.get("type") == "reactor_meltdown"
            and int(sab.get("countdown", 1)) <= 0
        ):
            return self._build_outcome(
                state=state,
                winner_seats=impostors_all,
                winner_factions=["impostor"],
                win_code="IMPOSTOR_WIN_SABOTAGE",
                reason="反应堆熔毁倒计时归零，星舟号解体，内鬼阵营获胜！",
            )

        # Priority 3: All impostors eliminated
        if len(alive_impostors) == 0:
            return self._build_outcome(
                state=state,
                winner_seats=crew_all,
                winner_factions=["crew"],
                win_code="CREW_WIN_ELIMINATION",
                reason="所有内鬼均已出局，好人阵营清剿成功获胜！",
            )

        # Priority 4: All crew tasks completed
        total_tasks = int(state.get("total_tasks", 0))
        completed_tasks = int(state.get("completed_tasks", 0))
        if total_tasks > 0 and completed_tasks >= total_tasks:
            return self._build_outcome(
                state=state,
                winner_seats=crew_all,
                winner_factions=["crew"],
                win_code="CREW_WIN_TASKS",
                reason=f"全船任务全部完工（{completed_tasks}/{total_tasks}），好人阵营获胜！",
            )

        # Priority 5: Impostor parity (alive_impostors >= alive_non_impostors)
        if len(alive_impostors) >= len(alive_non_impostors):
            return self._build_outcome(
                state=state,
                winner_seats=impostors_all,
                winner_factions=["impostor"],
                win_code="IMPOSTOR_WIN_PARITY",
                reason=(
                    f"内鬼人数已追平或压制非内鬼（{len(alive_impostors)} vs {len(alive_non_impostors)}），"
                    "内鬼阵营接管星舟号获胜！"
                ),
            )

        # Priority 6: Max action round fallback
        if state.get("max_round_reached", False):
            ratio = (completed_tasks / total_tasks) if total_tasks > 0 else 0.0
            threshold = float(state["config"].get("max_round_crew_win_ratio", 0.75))
            if ratio >= threshold:
                return self._build_outcome(
                    state=state,
                    winner_seats=crew_all,
                    winner_factions=["crew"],
                    win_code="MAX_ROUND_LIMIT",
                    reason=(
                        f"已达最大行动回合上限，任务完成率 {ratio:.0%} ≥ {threshold:.0%}，判好人阵营获胜。"
                    ),
                )
            return self._build_outcome(
                state=state,
                winner_seats=[],
                winner_factions=[],
                win_code="MAX_ROUND_LIMIT",
                reason=(
                    f"已达最大行动回合上限，任务完成率 {ratio:.0%} < {threshold:.0%}，本局判定平局。"
                ),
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
        summary_stats = {
            "win_code": win_code,
            "action_rounds_played": int(state["action_round"]),
            "meetings_held": int(state["meeting_number"]),
            "tasks_completed": int(state["completed_tasks"]),
            "tasks_total": int(state["total_tasks"]),
            "roles": {
                sid: {"role": seats[sid]["role"], "faction": seats[sid]["faction"], "alive": seats[sid]["alive"]}
                for sid in state["seat_order"]
            },
            "kills_by_seat": {
                sid: int(seats[sid].get("kills_count", 0)) for sid in state["seat_order"]
            },
            "tasks_by_seat": {
                sid: int(seats[sid].get("tasks_completed_count", 0)) for sid in state["seat_order"]
            },
        }
        return GameOutcome(
            winner_seats=winner_seats,
            winner_factions=winner_factions,
            reason=reason,
            scores=scores,
            summary_stats=summary_stats,
        )

    def _finalize_game_over(
        self,
        new_state: dict[str, Any],
        outcome: GameOutcome,
        events: list[DomainEventDraft],
    ) -> StepResult:
        new_state["pending_last_words_seat_id"] = None
        for sid in new_state["seat_order"]:
            new_state["seats"][sid]["role_confirmed"] = True

        if new_state.get("config", {}).get("enable_post_game_chat", False) and not new_state.get("post_game_done", False):
            new_state["pending_outcome"] = outcome.model_dump(mode="json")
            new_state["phase_id"] = "post_game_chat"
            new_state["phase_label"] = "赛后全员摊牌茶话会"
            events.append(
                DomainEventDraft(
                    event_type="game.after_party_started",
                    visibility=VisibilityScope(scope="public"),
                    payload={
                        "win_code": outcome.summary_stats.get("win_code"),
                        "winner_seats": outcome.winner_seats,
                        "winner_factions": outcome.winner_factions,
                        "reason": outcome.reason,
                        "roles": outcome.summary_stats.get("roles", {}),
                    },
                    summary_text=f"🎉 胜负已分：{outcome.reason} —— 全员真实身份揭晓，开启赛后摊牌茶话会！",
                )
            )
            return StepResult(
                state=new_state,
                events=events,
                next_phase=PhaseTransition(
                    round_no=int(new_state["round_no"]),
                    phase_id="post_game_chat",
                    phase_label="赛后全员摊牌茶话会",
                ),
                outcome=None,
            )

        new_state["outcome"] = outcome.model_dump(mode="json")
        new_state["phase_id"] = "game_over"
        new_state["phase_label"] = "对局结算"

        events.append(
            DomainEventDraft(
                event_type="game.game_over",
                visibility=VisibilityScope(scope="public"),
                payload={
                    "win_code": outcome.summary_stats.get("win_code"),
                    "winner_seats": outcome.winner_seats,
                    "winner_factions": outcome.winner_factions,
                    "reason": outcome.reason,
                    "roles": outcome.summary_stats.get("roles", {}),
                },
                summary_text=f"🏁 终局结算：{outcome.reason}",
            )
        )
        return StepResult(
            state=new_state,
            events=events,
            next_phase=PhaseTransition(
                round_no=int(new_state["round_no"]),
                phase_id="game_over",
                phase_label="对局结算",
            ),
            outcome=outcome,
        )

    # ========================================================================
    # Internal Helpers
    # ========================================================================

    @staticmethod
    def _alive_seat_ids(state: dict[str, Any]) -> list[str]:
        seats = state["seats"]
        return [sid for sid in state["seat_order"] if seats[sid]["alive"]]

    @staticmethod
    def _unreported_bodies_in_room(state: dict[str, Any], room_id: str) -> list[dict[str, Any]]:
        return [
            b
            for b in state.get("bodies", [])
            if b["room"] == room_id and not b.get("reported", False)
        ]

    @staticmethod
    def _can_seat_vent_now(state: dict[str, Any], seat_id: str) -> bool:
        seat = state["seats"][seat_id]
        spec = get_role_spec(seat["role"])
        if not spec.can_use_vents:
            return False
        if seat["role"] == "engineer":
            if seat["vent_cd"] > 0 or seat["engineer_vents_left"] <= 0:
                return False
        return ROOMS[seat["room"]].vent_net is not None

    @staticmethod
    def _personal_tasks_blocked_by_blackout(state: dict[str, Any]) -> bool:
        sab = state.get("active_sabotage")
        return bool(
            state.get("config", {}).get("blackout_blocks_tasks", False)
            and sab is not None
            and sab.get("type") == "lights_out"
        )

    @classmethod
    def _has_doable_task_in_room(cls, state: dict[str, Any], seat_id: str, room_id: str) -> bool:
        seat = state["seats"][seat_id]
        if not get_role_spec(seat["role"]).counts_toward_tasks:
            return False
        if not cls._personal_tasks_blocked_by_blackout(state):
            for t in seat["personal_tasks"]:
                if not t["completed"] and t["room"] == room_id:
                    return True
        return len(state["shared_overflow_tasks"].get(room_id, [])) > 0

    @classmethod
    def _consume_one_task(
        cls, state: dict[str, Any], seat_id: str, room_id: str
    ) -> dict[str, Any] | None:
        seat = state["seats"][seat_id]
        # 1. Prefer personal task in room (unless frozen by blackout_blocks_tasks)
        if not cls._personal_tasks_blocked_by_blackout(state):
            for t in seat["personal_tasks"]:
                if not t["completed"] and t["room"] == room_id:
                    t["completed"] = True
                    return t
        # 2. Fallback to shared emergency overflow pool in room
        pool: list[dict[str, Any]] = state["shared_overflow_tasks"].get(room_id, [])
        if pool:
            task = pool.pop(0)
            task["completed"] = True
            return task
        return None

    @staticmethod
    def _overflow_seat_tasks(state: dict[str, Any], seat_id: str) -> None:
        """Transfer unfinished personal tasks of an eliminated crewmate to shared_overflow_tasks."""
        seat = state["seats"][seat_id]
        if not get_role_spec(seat["role"]).counts_toward_tasks:
            return
        for t in seat["personal_tasks"]:
            if not t["completed"]:
                overflow_copy = copy.deepcopy(t)
                overflow_copy["is_shared"] = True
                state["shared_overflow_tasks"][t["room"]].append(overflow_copy)
                # Mark on dead seat so tasks are never double-counted or double-overflowed
                t["completed"] = True

    @staticmethod
    def _can_fix_sabotage_in_room(state: dict[str, Any], room_id: str) -> bool:
        sab = state.get("active_sabotage")
        if sab is None:
            return False
        if sab["type"] == "lights_out":
            return room_id == "electrical"
        if sab["type"] == "reactor_meltdown":
            if sab.get("dual_point", False):
                if room_id == "reactor":
                    return not sab.get("fixed_reactor", False)
                if room_id == "navigation":
                    return not sab.get("fixed_navigation", False)
                return False
            return room_id == "reactor"
        return False

    @staticmethod
    def _needed_fix_rooms_desc(state: dict[str, Any]) -> str:
        sab = state.get("active_sabotage")
        if sab is None:
            return ""
        if sab["type"] == "lights_out":
            return "electrical(电力室)"
        if sab.get("dual_point", False):
            need = []
            if not sab.get("fixed_reactor", False):
                need.append("reactor(反应堆)")
            if not sab.get("fixed_navigation", False):
                need.append("navigation(导航室)")
            return " 或 ".join(need)
        return "reactor(反应堆)"

    @staticmethod
    def _is_seat_blinded(state: dict[str, Any], seat_id: str, lights_out: bool) -> bool:
        if not lights_out:
            return False
        spec = get_role_spec(state["seats"][seat_id]["role"])
        return not spec.night_vision_in_blackout

    @staticmethod
    def _format_public_sabotage(sab: dict[str, Any] | None) -> dict[str, Any] | None:
        if sab is None:
            return None
        if sab["type"] == "lights_out":
            res: dict[str, Any] = {
                "type": "lights_out",
                "fix_progress": "前往 electrical 修复",
            }
            if sab.get("god_surge"):
                res["countdown"] = int(sab.get("remaining_rounds", 1))
            return res
        if sab["type"] == "reactor_meltdown":
            if sab.get("dual_point", False):
                r_stat = "ok" if sab.get("fixed_reactor") else "pending"
                n_stat = "ok" if sab.get("fixed_navigation") else "pending"
                prog = f"reactor:{r_stat}, navigation:{n_stat}"
            else:
                prog = f"{sab.get('fix_points', 0)}/{sab.get('required_points', 2)}"
            return {
                "type": "reactor_meltdown",
                "countdown": int(sab.get("countdown", 0)),
                "fix_progress": prog,
            }
        return None


PLUGIN = SpaceImpostorPlugin()

__all__ = ["PLUGIN", "SpaceImpostorPlugin"]
