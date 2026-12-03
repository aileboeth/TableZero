"""7-room S.S. Polymath spaceship topology, dual vent networks, cameras, and task catalog."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

RoomId = Literal[
    "cafeteria",
    "medbay",
    "reactor",
    "security",
    "electrical",
    "storage",
    "navigation",
]

VentNetId = Literal["west_a", "east_b"]

ROOM_IDS: tuple[RoomId, ...] = (
    "cafeteria",
    "medbay",
    "reactor",
    "security",
    "electrical",
    "storage",
    "navigation",
)

ROOM_ID_SET: frozenset[str] = frozenset(ROOM_IDS)

# Security room cameras observe these three rooms and trigger cam_red_light there.
MONITORED_ROOMS: tuple[RoomId, ...] = ("cafeteria", "storage", "reactor")
MONITORED_ROOM_SET: frozenset[str] = frozenset(MONITORED_ROOMS)

# Dual independent vent loops (3-way fully connected within each wing).
VENT_NETWORKS: dict[VentNetId, tuple[RoomId, ...]] = {
    "west_a": ("reactor", "electrical", "medbay"),
    "east_b": ("navigation", "storage", "security"),
}


@dataclass(frozen=True, slots=True)
class RoomSpec:
    room_id: RoomId
    name_zh: str
    corridors: tuple[RoomId, ...]
    vent_net: VentNetId | None
    monitored: bool
    has_emergency_button: bool = False
    has_cams: bool = False
    has_medbay_scan: bool = False
    description: str = ""


ROOMS: dict[RoomId, RoomSpec] = {
    "cafeteria": RoomSpec(
        room_id="cafeteria",
        name_zh="餐厅中枢",
        corridors=("medbay", "security", "storage", "navigation"),
        vent_net=None,
        monitored=True,
        has_emergency_button=True,
        description="全员出生与开会归位点，含紧急会议按钮，处于监控视野内。",
    ),
    "medbay": RoomSpec(
        room_id="medbay",
        name_zh="医疗室",
        corridors=("cafeteria", "reactor"),
        vent_net="west_a",
        monitored=False,
        has_medbay_scan=True,
        description="含生物扫描视觉自证任务，接入西翼管道网 A。",
    ),
    "reactor": RoomSpec(
        room_id="reactor",
        name_zh="反应堆",
        corridors=("medbay", "security", "electrical"),
        vent_net="west_a",
        monitored=True,
        description="西翼深处高危区，反应堆熔毁修复点 A，处于监控视野内，接入西翼管道网 A。",
    ),
    "security": RoomSpec(
        room_id="security",
        name_zh="监控室",
        corridors=("cafeteria", "reactor", "storage"),
        vent_net="east_b",
        monitored=False,
        has_cams=True,
        description="可执行 watch_cams 查看餐厅/货舱/反应堆动态，接入东翼管道网 B。",
    ),
    "electrical": RoomSpec(
        room_id="electrical",
        name_zh="电力室",
        corridors=("reactor", "storage"),
        vent_net="west_a",
        monitored=False,
        description="无监控死角，关灯破坏唯一修复点，接入西翼管道网 A。",
    ),
    "storage": RoomSpec(
        room_id="storage",
        name_zh="货舱",
        corridors=("cafeteria", "security", "electrical", "navigation"),
        vent_net="east_b",
        monitored=True,
        description="南部交通枢纽，处于监控视野内，接入东翼管道网 B。",
    ),
    "navigation": RoomSpec(
        room_id="navigation",
        name_zh="导航室",
        corridors=("cafeteria", "storage"),
        vent_net="east_b",
        monitored=False,
        description="东翼深处死角，6-8人局反应堆熔毁修复点 B，接入东翼管道网 B。",
    ),
}


@dataclass(frozen=True, slots=True)
class TaskTemplate:
    task_key: str
    room: RoomId
    name_zh: str
    is_visual_scan: bool = False


# Ordered per room; the first entry in `medbay` is the visual self-clearing bio-scan.
ROOM_TASK_TEMPLATES: dict[RoomId, tuple[TaskTemplate, ...]] = {
    "cafeteria": (
        TaskTemplate("cafeteria_trash", "cafeteria", "清理餐厅垃圾"),
        TaskTemplate("cafeteria_dispenser", "cafeteria", "校准饮食分发器"),
    ),
    "medbay": (
        TaskTemplate("medbay_scan", "medbay", "生物特征扫描", is_visual_scan=True),
        TaskTemplate("medbay_sample", "medbay", "样本离心检测"),
    ),
    "reactor": (
        TaskTemplate("reactor_manifold", "reactor", "校准反应堆磁环"),
        TaskTemplate("reactor_coolant", "reactor", "核芯冷却液巡检"),
    ),
    "security": (
        TaskTemplate("security_keys", "security", "校对监控加密密钥"),
        TaskTemplate("security_cache", "security", "清理录像缓存"),
    ),
    "electrical": (
        TaskTemplate("electrical_wiring", "electrical", "重新接线配电箱"),
        TaskTemplate("electrical_calibrate", "electrical", "校准电容稳压器"),
    ),
    "storage": (
        TaskTemplate("storage_fuel", "storage", "补充燃料罐"),
        TaskTemplate("storage_manifest", "storage", "盘点物资清单"),
    ),
    "navigation": (
        TaskTemplate("navigation_chart", "navigation", "修正星图航向"),
        TaskTemplate("navigation_beacon", "navigation", "同步深空信标"),
    ),
}


def get_room_name(room_id: str) -> str:
    spec = ROOMS.get(room_id)  # type: ignore[arg-type]
    return spec.name_zh if spec else room_id


def get_walk_neighbors(room_id: str) -> list[RoomId]:
    spec = ROOMS.get(room_id)  # type: ignore[arg-type]
    return list(spec.corridors) if spec else []


def get_vent_neighbors(room_id: str) -> list[RoomId]:
    spec = ROOMS.get(room_id)  # type: ignore[arg-type]
    if spec is None or spec.vent_net is None:
        return []
    return [r for r in VENT_NETWORKS[spec.vent_net] if r != room_id]


def can_walk(from_room: str, to_room: str) -> bool:
    spec = ROOMS.get(from_room)  # type: ignore[arg-type]
    return spec is not None and to_room in spec.corridors


def can_vent(from_room: str, to_room: str) -> bool:
    if from_room == to_room:
        return False
    spec = ROOMS.get(from_room)  # type: ignore[arg-type]
    if spec is None or spec.vent_net is None:
        return False
    return to_room in VENT_NETWORKS[spec.vent_net]


def is_monitored_room(room_id: str) -> bool:
    return room_id in MONITORED_ROOM_SET


def get_reactor_fix_rooms(seat_count: int) -> tuple[RoomId, ...]:
    """4-5 players fix at reactor (2 total fix points); 6-8 players fix reactor + navigation."""
    if seat_count <= 5:
        return ("reactor",)
    return ("reactor", "navigation")


def export_map_metadata() -> dict[str, object]:
    """Serializable topology summary for prompts or UI hints."""
    return {
        "rooms": {
            rid: {
                "name_zh": spec.name_zh,
                "corridors": list(spec.corridors),
                "vent_net": spec.vent_net,
                "monitored": spec.monitored,
                "has_emergency_button": spec.has_emergency_button,
                "has_cams": spec.has_cams,
                "has_medbay_scan": spec.has_medbay_scan,
            }
            for rid, spec in ROOMS.items()
        },
        "vent_networks": {k: list(v) for k, v in VENT_NETWORKS.items()},
        "monitored_rooms": list(MONITORED_ROOMS),
    }
