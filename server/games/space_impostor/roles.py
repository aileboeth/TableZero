"""Declarative RoleSpec registry and extensible lifecycle hooks for space_impostor."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from server.core.models import ValidationResult

FactionId = Literal["crew", "impostor", "neutral"]

RoomActionType = Literal[
    "idle",
    "do_task",
    "fake_task",
    "watch_cams",
    "fix_sabotage",
    "kill",
    "sheriff_shoot",
    "sabotage",
    "report_body",
    "call_meeting",
]


@dataclass(slots=True)
class RoleHookContext:
    """Context passed to optional RoleSpec lifecycle hooks."""

    state: dict[str, Any]
    seat_id: str
    role_id: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class WinOverride:
    """Immediate win condition triggered by a role hook (e.g. jester ejection)."""

    winner_seats: list[str]
    winner_factions: list[str]
    win_code: str
    reason: str


@dataclass(slots=True)
class HookEffect:
    """Generic side-effect descriptor returned by custom role action hooks."""

    effect_type: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RoleHooks:
    """Optional extensibility hooks allowing new roles without editing core loop if/else."""

    on_round_start: Callable[[RoleHookContext], None] | None = None
    on_validate_action: Callable[[RoleHookContext, dict[str, Any]], ValidationResult | None] | None = None
    on_resolve_custom_action: Callable[[RoleHookContext, dict[str, Any]], list[HookEffect]] | None = None
    on_ejected: Callable[[RoleHookContext], WinOverride | None] | None = None
    on_build_private_view: Callable[[RoleHookContext], dict[str, Any]] | None = None


@dataclass(frozen=True, slots=True)
class RoleSpec:
    role_id: str
    display_name: str
    faction: FactionId
    counts_toward_tasks: bool
    night_vision_in_blackout: bool
    allowed_room_actions: tuple[RoomActionType, ...]
    can_use_vents: bool
    vent_cooldown: int = 0
    vent_max_uses: int | None = None
    vote_weight: int = 1
    brief_summary: str = ""
    hooks: RoleHooks = field(default_factory=RoleHooks)


def _jester_on_ejected(ctx: RoleHookContext) -> WinOverride:
    seat_name = ctx.state["seats"][ctx.seat_id]["name"]
    return WinOverride(
        winner_seats=[ctx.seat_id],
        winner_factions=["neutral"],
        win_code="JESTER_WIN",
        reason=f"呆呆鸟 {seat_name}（{ctx.seat_id}）在圆桌投票中被成功驱逐，触发抢断独赢！",
    )


def _sheriff_private_view(ctx: RoleHookContext) -> dict[str, Any]:
    seat = ctx.state["seats"][ctx.seat_id]
    return {"sheriff_bullets_left": seat.get("sheriff_bullets_left", 0)}


def _engineer_private_view(ctx: RoleHookContext) -> dict[str, Any]:
    seat = ctx.state["seats"][ctx.seat_id]
    return {"engineer_vents_left": seat.get("engineer_vents_left", 0)}


CREW_BASE_ACTIONS: tuple[RoomActionType, ...] = (
    "idle",
    "do_task",
    "watch_cams",
    "fix_sabotage",
    "report_body",
    "call_meeting",
)

ROLE_REGISTRY: dict[str, RoleSpec] = {
    "crewmate": RoleSpec(
        role_id="crewmate",
        display_name="船员",
        faction="crew",
        counts_toward_tasks=True,
        night_vision_in_blackout=False,
        allowed_room_actions=CREW_BASE_ACTIONS,
        can_use_vents=False,
        vote_weight=1,
        brief_summary="完成个人及应急共享任务，利用走廊目击、医疗室生物扫描与监控室推理揪出所有内鬼。",
    ),
    "impostor": RoleSpec(
        role_id="impostor",
        display_name="内鬼",
        faction="impostor",
        counts_toward_tasks=False,
        night_vision_in_blackout=True,
        allowed_room_actions=(
            "idle",
            "fake_task",
            "watch_cams",
            "fix_sabotage",
            "kill",
            "sabotage",
            "report_body",
            "call_meeting",
        ),
        can_use_vents=True,
        vent_cooldown=0,
        vent_max_uses=None,
        vote_weight=1,
        brief_summary="伪装成船员并利用关灯/反应堆破坏、管道机动与起始同房伏击削减非内鬼人数，或在熔毁倒计时归零时夺胜。",
    ),
    "sheriff": RoleSpec(
        role_id="sheriff",
        display_name="警长",
        faction="crew",
        counts_toward_tasks=True,
        night_vision_in_blackout=False,
        allowed_room_actions=CREW_BASE_ACTIONS + ("sheriff_shoot",),
        can_use_vents=False,
        vote_weight=1,
        brief_summary="好人阵营武装船员，可对回合初同房目标原地执行 sheriff_shoot；射中内鬼则目标倒地，误射好人或呆呆鸟则自身走火自裁。",
        hooks=RoleHooks(on_build_private_view=_sheriff_private_view),
    ),
    "engineer": RoleSpec(
        role_id="engineer",
        display_name="工程师",
        faction="crew",
        counts_toward_tasks=True,
        night_vision_in_blackout=False,
        allowed_room_actions=CREW_BASE_ACTIONS,
        can_use_vents=True,
        vent_cooldown=2,
        vent_max_uses=3,
        vote_weight=1,
        brief_summary="好人阵营检修专家，可在冷却完毕且有剩余次数时使用同翼管道快速移动支援或蹲守，但被目击钻管时需自证身份。",
        hooks=RoleHooks(on_build_private_view=_engineer_private_view),
    ),
    "jester": RoleSpec(
        role_id="jester",
        display_name="呆呆鸟",
        faction="neutral",
        counts_toward_tasks=False,
        night_vision_in_blackout=False,
        allowed_room_actions=(
            "idle",
            "fake_task",
            "watch_cams",
            "fix_sabotage",
            "report_body",
            "call_meeting",
        ),
        can_use_vents=False,
        vote_weight=1,
        brief_summary="中立搅局者，无真实任务、不能刀人或钻管道；唯一胜利方式是在圆桌会议中被投票驱逐出局（被刀或被射不胜）。",
        hooks=RoleHooks(on_ejected=_jester_on_ejected),
    ),
}

FACTIONS_META: list[dict[str, str]] = [
    {"id": "crew", "label": "好人阵营"},
    {"id": "impostor", "label": "内鬼阵营"},
    {"id": "neutral", "label": "中立阵营"},
]


def register_role(spec: RoleSpec) -> None:
    """Extension API for future roles (e.g. detective, mayor, guardian_angel)."""
    ROLE_REGISTRY[spec.role_id] = spec


def get_role_spec(role_id: str) -> RoleSpec:
    spec = ROLE_REGISTRY.get(role_id)
    if spec is None:
        raise KeyError(f"Unknown role_id '{role_id}'. Registered: {sorted(ROLE_REGISTRY)}")
    return spec
