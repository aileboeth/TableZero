"""Role definitions, faction metadata, and category classification for `werewolf`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FactionId = Literal["villager", "werewolf"]
RoleCategory = Literal["wolf", "villager", "god"]
RoleId = Literal["werewolf", "villager", "seer", "witch", "hunter", "guard", "idiot"]


@dataclass(frozen=True, slots=True)
class RoleSpec:
    role_id: RoleId
    display_name: str
    faction: FactionId
    category: RoleCategory
    has_night_wakeup: bool
    brief_summary: str
    tactical_tips: str


ROLE_REGISTRY: dict[str, RoleSpec] = {
    "werewolf": RoleSpec(
        role_id="werewolf",
        display_name="狼人",
        faction="werewolf",
        category="wolf",
        has_night_wakeup=True,
        brief_summary="夜间与狼同伴密谋并袭击一名目标；白天隐藏身份、悍跳搅局或伺机自爆吞掉发言与投票轮次。",
        tactical_tips=(
            "夜间密谋可商定集火神职或自刀骗药；警长竞选可派一狼悍跳预言家争夺警徽话语权，"
            "其余狼同伴可倒钩或冲锋打配合；被查杀坐实绝境时可考虑自爆强行入夜保护深水狼。"
        ),
    ),
    "villager": RoleSpec(
        role_id="villager",
        display_name="平民",
        faction="villager",
        category="villager",
        has_night_wakeup=False,
        brief_summary="无夜间技能（夜晚全程闭眼零唤醒）；依靠白天发言逻辑、票型复盘与视角差揪出所有狼人。",
        tactical_tips=(
            "表水需干净诚恳，切忌乱穿神职衣服挡刀导致真神迷茫；重点记录警上对跳预言家的查验逻辑、"
            "退水时机以及警下与放逐投票的分票轨迹。"
        ),
    ),
    "seer": RoleSpec(
        role_id="seer",
        display_name="预言家",
        faction="villager",
        category="god",
        has_night_wakeup=True,
        brief_summary="每晚可查验一名其他存活玩家的真实阵营，获知『查杀（狼人）』或『金水（好人）』。",
        tactical_tips=(
            "有警局强烈建议第一天上警起跳报出首夜查验并规划警徽流；若不幸出局或吃刀，"
            "可通过警徽移交（发给金水/铁好人，或撕毁警徽）向全场传递关键遗志。"
        ),
    ),
    "witch": RoleSpec(
        role_id="witch",
        display_name="女巫",
        faction="villager",
        category="god",
        has_night_wakeup=True,
        brief_summary=(
            "拥有一瓶解药与一瓶毒药（每晚最多使用一瓶）：解药尚在时可知晓当晚狼刀目标并救活，"
            "毒药可无视守卫毒杀一名存活玩家并封锁猎人开枪。"
        ),
        tactical_tips=(
            "解药用完后将不再获知夜间刀口；注意同守同救（奶穿）风险以及自救限制规则；"
            "毒药威力极强但切忌盲毒好人，待找出明狼或对跳破绽时果断出手。"
        ),
    ),
    "hunter": RoleSpec(
        role_id="hunter",
        display_name="猎人",
        faction="villager",
        category="god",
        has_night_wakeup=False,
        brief_summary="夜间闭眼；若死于狼刀（未被女巫毒杀）或被白天放逐出局，可亮牌开枪带走一名存活玩家（也可压枪不开）。",
        tactical_tips=(
            "被女巫毒死时枪口被封无法开枪！前期尽量低调藏好猎人身份避免吃毒，"
            "一旦倒牌开枪务必带走逻辑最爆匪的狼人或焊跳狼，切勿情绪化盲狙。"
        ),
    ),
    "guard": RoleSpec(
        role_id="guard",
        display_name="守卫",
        faction="villager",
        category="god",
        has_night_wakeup=True,
        brief_summary="每晚可守护一名存活玩家（可自守，也可空守）免受狼刀伤害，但不可连续两晚守护同一人。",
        tactical_tips=(
            "若板子同时存在女巫且开启『同守同救死亡（奶穿）』，首夜切忌盲守焦点位与女巫解药撞车（建议首夜空守或自守）；"
            "中后期围绕明预言家、明女巫与自己进行错位博弈守护。"
        ),
    ),
    "idiot": RoleSpec(
        role_id="idiot",
        display_name="白痴",
        faction="villager",
        category="god",
        has_night_wakeup=False,
        brief_summary="夜间闭眼；首次在白天放逐投票中被票出时自动翻牌亮明身份免死，失去后续投票权但保留每轮发言权。",
        tactical_tips=(
            "翻牌前你就是一张有神籍抗推垫的强力好人牌；即使被抗推也能翻牌自证成为全场铁好人，"
            "后续利用永久发言权协助好人梳理轮次与归票。"
        ),
    ),
}

FACTIONS_META: list[dict[str, str]] = [
    {"id": "villager", "label": "好人阵营"},
    {"id": "werewolf", "label": "狼人阵营"},
]


def get_role_spec(role_id: str) -> RoleSpec:
    if role_id not in ROLE_REGISTRY:
        raise KeyError(f"Unknown werewolf role_id: {role_id!r}")
    return ROLE_REGISTRY[role_id]


__all__ = [
    "FACTIONS_META",
    "FactionId",
    "ROLE_REGISTRY",
    "RoleCategory",
    "RoleId",
    "RoleSpec",
    "get_role_spec",
]
