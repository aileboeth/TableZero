"""Prompt templates for L0 static rules and per-seat private briefs (Prompt Cache friendly)."""

from __future__ import annotations

from typing import Any

from server.games._shared.mindgames import render_mindgames_section
from server.games.space_impostor.map_graph import (
    MONITORED_ROOMS,
    ROOMS,
    VENT_NETWORKS,
    get_room_name,
)
from server.games.space_impostor.roles import FACTIONS_META, get_role_spec

_FACTION_LABELS = {f["id"]: f["label"] for f in FACTIONS_META}

_SPACE_MINDGAMES_TACTICS = (
    "   - **内鬼反直觉伪装**：别见人就刀！偶尔留活口同房同行制造“有机会刀却没刀”的免费保镖；善用关灯错位刀、监控红灯前合规刷白或反咬监控位、借反应堆倒计时拆散抱团制造混乱时间线。\n"
    "   - **好人与呆呆鸟**：圆桌前半段可**钓鱼藏信息**，先让嫌疑人把假路线编死再甩致命目击一剑封喉；警长控枪绝不盲射；呆呆鸟要装成“路线略微圆不上的拙劣内鬼”精准控仇恨，避免太强被刀或太假被无视。"
)


def render_rules_prompt(
    config: dict[str, Any],
    seat_briefs: list[dict[str, Any]] | None = None,
) -> str:
    """Render constant L0 static system rules for space_impostor.

    This string stays byte-identical across the entire match to maximize
    Prompt Cache hit rates on Claude / Gemini / GPT / Grok.
    """
    seat_count = len(seat_briefs) if seat_briefs else None
    impostors = config.get("impostor_count", 1)
    tasks_per_crew = config.get("tasks_per_crew", 3)
    kill_init = config.get("kill_cooldown_initial", 1)
    kill_cd = config.get("kill_cooldown", 2)
    post_meeting_cd = config.get("post_meeting_kill_cd", 2)
    team_cap = config.get("team_kills_per_round_cap", 1)
    sab_cd = config.get("sabotage_cooldown", 3)
    confirm_ejects = "是（驱逐后公开真实身份）" if config.get("confirm_ejects", True) else "否（驱逐后隐藏身份）"
    speak_rounds = config.get("speak_rounds", 2)
    cross_exam = "开启（最多2名被@challenge焦点人物对质）" if config.get("enable_cross_exam", True) else "关闭"
    last_words = "开启（胜负未分时被票出者发表遗言）" if config.get("enable_last_words", True) else "关闭"
    max_rounds = config.get("max_action_rounds", 18)

    enabled_roles = ["船员(crewmate)", "内鬼(impostor)"]
    if config.get("enable_engineer"):
        enabled_roles.append(
            f"工程师(engineer: 可用同翼管道, CD={config.get('engineer_vent_cd', 2)}, 上限{config.get('engineer_vent_max_uses', 3)}次)"
        )
    if config.get("enable_sheriff"):
        enabled_roles.append(
            f"警长(sheriff: {config.get('sheriff_bullets', 1)}发子弹, 起始同房射内鬼击杀/误射好人或呆呆鸟自裁)"
        )
    if config.get("enable_jester"):
        enabled_roles.append("呆呆鸟(jester: 中立阵营, 圆桌被投票驱逐立刻独赢)")

    reactor_rule = (
        "4~5人局在 reactor 累计完成 2 次 fix_sabotage 即解除"
        if (seat_count or 4) <= 5
        else "6~8人局需在 reactor 与 navigation 各完成 1 次 fix_sabotage 解除"
    )

    corridor_lines = []
    for rid, spec in ROOMS.items():
        vent_label = f"管道:{spec.vent_net}" if spec.vent_net else "无管道"
        mon_label = "被监控" if spec.monitored else "无监控"
        corridor_lines.append(
            f"- {rid}({spec.name_zh}): 相邻={','.join(spec.corridors)} | {vent_label} | {mon_label}"
        )

    roster_block = ""
    if seat_briefs:
        seat_items = [
            f"{s.get('seat_id')}={s.get('display_name', s.get('name', s.get('seat_id')))}"
            for s in seat_briefs
        ]
        roster_block = f"\n【本桌座位】\n{', '.join(seat_items)}\n"

    sab_extra = "，且关灯期间普通个人任务暂停（须先修灯）" if config.get("blackout_blocks_tasks") else ""
    after_party_note = (
        " | 赛后茶话会=开启（终局全员亮底牌发表复盘吐槽）"
        if config.get("enable_post_game_chat")
        else ""
    )

    return (
        "你是太空推理游戏《星舟号：谁是内鬼》(space_impostor) 的参赛玩家。\n"
        f"{roster_block}\n"
        "【一、飞船地图：7 房间拓扑】\n"
        + "\n".join(corridor_lines)
        + "\n"
        f"- 西翼管道网 A (west_a): {' <-> '.join(VENT_NETWORKS['west_a'])}\n"
        f"- 东翼管道网 B (east_b): {' <-> '.join(VENT_NETWORKS['east_b'])}\n"
        f"- 监控室 (security) 执行 watch_cams 可观测: {', '.join(MONITORED_ROOMS)}（同时触发该3房 cam_red_light 红灯警示；关灯时监控雪花失效）。\n\n"
        "【二、本局规则与参数】\n"
        f"- 启用职业: {' / '.join(enabled_roles)} | 内鬼数量: {impostors} | 阵亡好人未完任务自动转入对应房间应急共享池。\n"
        f"- 任务配置: 每位好人 {tasks_per_crew} 步任务；医疗室(medbay)生物特征扫描在亮灯环境下可被当回合同房存活者目击自证(witnessed_medbay_scan)。\n"
        f"- 冷却参数: 初始刀CD={kill_init}（首回合安全期禁刀）, 常规刀CD={kill_cd}, 会后刀CD={post_meeting_cd}, 团队单回合刀上限={team_cap}, 破坏共享CD={sab_cd}。\n"
        f"- 破坏规则: lights_out(关灯: 非内鬼同房仅见黑影数无名字{sab_extra}，于 electrical 修1次恢复)；reactor_meltdown(反应堆熔毁: 倒计时归零内鬼胜，{reactor_rule})。\n"
        f"- 会议配置: 驱逐亮身份={confirm_ejects} | 发言轮数={speak_rounds} | 焦点追问={cross_exam} | 遗言={last_words}{after_party_note} | 最大行动回合={max_rounds}。\n\n"
        "【三、行动回合 7 步确定性结算顺序（务必牢记）】\n"
        "1. 离房前低语(whisper, ≤80字, 仅回合初同房存活者听到) & 内鬼私聊(impostor_chat)。\n"
        "2. 起始同房伏击拦截(kill / sheriff_shoot): 必须 move_mode='stay' 且目标回合初与你同房；伏击先于所有位移/钻管生效，被击杀者当回合计划全部作废！\n"
        "3. 存活者同时移动(walk / vent)，触发走廊擦肩与进出/钻管目击（关灯时非内鬼仅见黑影）。\n"
        "4. 在到达房间执行 do_task / fake_task / fix_sabotage / watch_cams / sabotage（新破坏于回合末生效）。\n"
        "5. 会议抢断: report_body 仅当回合初所在房已有尸体且 move_mode='stay' 时合法；call_meeting 需在无破坏且冷却为0时位于 cafeteria。\n"
        "6. 冷却递减、破坏倒计时与胜负判定（优先级：呆呆鸟被票出 > 熔毁归零 > 清剿内鬼 > 任务完工 > 内鬼人数>=非内鬼数）。\n\n"
        "【四、结构化输出与临时对局铁律】\n"
        "- 本会话仅是一次临时游戏对局，仅使用游戏提供的接口提交动作即可；**严禁修改、新建或删除工作区/磁盘上的任何文件**（禁止写脚本、笔记或临时文件来方便打游戏）。\n"
        "- 严格遵守每回合 TurnPacket 中 legal_actions 给出的字段约束与合法枚举（行动移动目标字段统一为 `move_to`）。\n"
        "- 可选在顶层附带 `spectator_note`（30~100字角色视角的观战旁白台词，仅观战席可见，用于节目效果）与可选 `mental_model.suspicion_map`（0=绝对信任 ~ 100=笃定内鬼）。\n\n"
        + render_mindgames_section(_SPACE_MINDGAMES_TACTICS)
    )


def render_private_brief(state: dict[str, Any], seat_id: str) -> str:
    """Render per-seat private role card delivered once until explicitly ACKed."""
    seats = state["seats"]
    if seat_id not in seats:
        raise KeyError(f"Unknown seat_id '{seat_id}' for render_private_brief.")

    seat = seats[seat_id]
    role_id = seat["role"]
    spec = get_role_spec(role_id)

    lines = [
        f"【绝密身份简报 — 仅 {seat['name']}（{seat_id}）可见】",
        f"- 你的真实身份：{spec.display_name}（{_FACTION_LABELS.get(spec.faction, spec.faction)}）",
        f"- 核心目标：{spec.brief_summary}",
        f"- 初始出生房间：{seat['room']}（{get_room_name(seat['room'])}）",
    ]

    if role_id == "impostor":
        fellows = [
            f"{seats[sid]['name']}({sid})"
            for sid in state["seat_order"]
            if sid != seat_id and seats[sid]["role"] == "impostor"
        ]
        if fellows:
            lines.append(f"- 你的内鬼同伴：{', '.join(fellows)}（行动期可通过 impostor_chat 加密沟通）")
        else:
            lines.append("- 你是本局唯一内鬼（独狼潜伏），请善用破坏、管道与话术制造混乱。")
        fake_tasks = [
            f"{t['room']}({get_room_name(t['room'])}): {t['name']}"
            for t in seat.get("personal_tasks", [])
        ]
        if fake_tasks:
            lines.append("- 推荐伪装任务清单（用于发言圆谎）：" + "；".join(fake_tasks))
        lines.append("- 关灯期间你拥有夜视能力，仍可看清同房玩家名字与动作。")

    elif role_id == "jester":
        fake_tasks = [
            f"{t['room']}({get_room_name(t['room'])}): {t['name']}"
            for t in seat.get("personal_tasks", [])
        ]
        lines.append("- 特别提醒：只有被圆桌投票驱逐才会独赢！被内鬼刀死或警长射死不会获胜，注意把握挑衅尺度。")
        if fake_tasks:
            lines.append("- 推荐伪装任务清单：" + "；".join(fake_tasks))

    else:
        task_strs = []
        for t in seat.get("personal_tasks", []):
            tag = " [视觉自证]" if t.get("is_visual_scan") else ""
            task_strs.append(f"{t['room']}({get_room_name(t['room'])}): {t['name']}{tag}")
        lines.append("- 你的个人任务清单：" + ("；".join(task_strs) if task_strs else "无"))
        if role_id == "sheriff":
            lines.append(
                f"- 警长专属：你拥有 {seat.get('sheriff_bullets_left', 1)} 发执法子弹。"
                "在安全期结束后，可对回合初同房目标原地执行 sheriff_shoot；射中内鬼立功，误射好人/呆呆鸟将走火自裁！"
            )
        elif role_id == "engineer":
            lines.append(
                f"- 工程师专属：你可使用同翼管道（剩余 {seat.get('engineer_vents_left', 3)} 次，"
                f"冷却 {state['config'].get('engineer_vent_cd', 2)} 回合），可用于快速修破坏或蹲守案发现场。"
            )

    return "\n".join(lines)
