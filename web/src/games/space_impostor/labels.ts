import type { DomainEvent, ViewProjection } from "../../shell/api/types";
import type { EventCue, SeatTag } from "../../shell/stage/registry";

export const GAME_ID = "space_impostor";

export const ROOM_ZH: Record<string, string> = {
  cafeteria: "餐厅中枢",
  medbay: "医疗室",
  reactor: "反应堆",
  security: "监控室",
  electrical: "电力室",
  storage: "货舱",
  navigation: "导航室",
};

export const ROLE: Record<string, { zh: string; tone: SeatTag["tone"]; color: string }> = {
  crewmate: { zh: "船员", tone: "live", color: "#5e7a3e" },
  impostor: { zh: "内鬼", tone: "danger", color: "#b5453a" },
  sheriff: { zh: "警长", tone: "warn", color: "#b7791f" },
  engineer: { zh: "工程师", tone: "info", color: "#3e6a99" },
  jester: { zh: "呆呆鸟", tone: "vio", color: "#7b6ba8" },
};

export const ACTION_ZH: Record<string, string> = {
  idle: "待机观察",
  do_task: "做任务",
  fake_task: "假装做任务",
  watch_cams: "看监控",
  fix_sabotage: "修复破坏",
  kill: "击杀",
  sheriff_shoot: "警长开枪",
  sabotage: "发动破坏",
  report_body: "报告尸体",
  call_meeting: "拉紧急会议",
};
/** short tags used on the map for planned actions */
export const ACTION_TAG: Record<string, string> = {
  idle: "",
  do_task: "任务",
  fake_task: "假任务",
  watch_cams: "监控",
  fix_sabotage: "修复",
  kill: "击杀",
  sheriff_shoot: "开枪",
  sabotage: "破坏",
  report_body: "报尸",
  call_meeting: "拉铃",
};

export const LABELS = {
  actions: {
    action_turn: "行动回合",
    meeting_speech: "圆桌发言",
    meeting_vote: "投票",
    last_words: "遗言",
    post_game_chat: "赛后感言",
  },
  fields: {
    move_mode: "移动方式",
    move_to: "目的地",
    room_action: "房间动作",
    target_seat_id: "目标",
    sabotage_type: "破坏类型",
    whisper: "低语（同房可闻）",
    impostor_chat: "内鬼密聊",
    public_speech: "公开发言",
    challenge_target: "点名质询",
    vote_target: "投给",
    comment: "赛后感言",
  },
  enums: {
    stay: "原地",
    walk: "走廊",
    vent: "管道",
    lights_out: "关灯",
    reactor_meltdown: "反应堆熔毁",
    skip: "弃票",
    ...ROOM_ZH,
    ...ACTION_ZH,
  } as Record<string, string>,
};

export const CD_ZH: Record<string, string> = { kill: "刀", sabotage: "破坏", vent: "管道", sheriff_shoot: "枪" };

/** compact facts for the shell's seat rail: where, task progress, cooldowns */
export function seatMeta(view: ViewProjection | null, sid: string, viewer: string): string[] {
  const ps = view?.private_state ?? {};
  const s = ps.all_seats?.[sid] ?? (ps.self?.seat_id === sid ? ps.self : null);
  if (!s) return [];
  if (s.alive === false) return [];
  const out: string[] = [];
  if (s.room) out.push(roomName(view, s.room));
  const total = s.tasks_total ?? (s.personal_tasks ? s.personal_tasks.filter((t: any) => !t.is_fake).length : 0);
  const done = s.tasks_completed ?? (s.personal_tasks ? s.personal_tasks.filter((t: any) => t.completed && !t.is_fake).length : 0);
  if (total > 0) out.push(`任务 ${done}/${total}`);
  for (const [k, v] of Object.entries<number>(s.cooldowns ?? {})) if (v > 0 && CD_ZH[k]) out.push(`${CD_ZH[k]}CD ${v}`);
  if (s.truth_serum_active) out.push("真话药水中");
  void viewer;
  return out;
}

export const roomName =(view: ViewProjection | null, id: string) => view?.ui_hints?.map?.rooms?.[id]?.name_zh ?? ROOM_ZH[id] ?? id;

export function seatRole(view: ViewProjection | null, sid: string): string | undefined {
  if (!view) return undefined;
  const ps = view.private_state ?? {};
  const pb = view.public_board ?? {};
  return ps.all_seats?.[sid]?.role ?? pb.final_roles?.[sid]?.role ?? (ps.self?.seat_id === sid ? ps.self?.role : undefined) ?? pb.dead_seats?.find((d: any) => d.seat_id === sid)?.confirmed_role ?? undefined;
}

export function isDead(view: ViewProjection | null, sid: string): boolean {
  if (!view) return false;
  const ps = view.private_state ?? {};
  if (ps.all_seats?.[sid]) return !ps.all_seats[sid].alive;
  return !!view.public_board?.dead_seats?.some((d: any) => d.seat_id === sid);
}

/**
 * Sound / voice for fresh live events. Everything an action round resolves (ambush, moves,
 * sabotage, the meeting alarm, a game decided mid-round) is cued by the turn director in
 * step with its beats, so those return undefined here.
 */
export function eventCue(e: DomainEvent): EventCue | undefined {
  const t = e.event_type;
  const p = e.payload ?? {};
  const fromActionRound = e.phase_id === "action_phase";
  switch (t) {
    case "game.meeting_speech":
      return { sfx: "stamp", line: { seatId: p.seat_id ?? e.actor_seat_id ?? "", text: p.public_speech ?? "", kind: "speech" } };
    case "game.last_words":
      return { line: { seatId: p.seat_id ?? e.actor_seat_id ?? "", text: p.public_speech ?? "", kind: "last_words" } };
    case "game.meeting_tally":
      return { sfx: p.ejected_seat_id ? "whoosh" : "stamp" };
    case "game.meeting_started":
      // Normal report_body / emergency_button transitions come from action_phase (stamped meeting_briefing)
      // and are cued at Beat 4 by the turn director; god_force_meeting has its own cue below.
      return undefined;
    case "game.game_over":
    case "game.after_party_started":
      return fromActionRound ? undefined : { sfx: "chord" };
    case "game.post_game_comment":
      return { line: { seatId: p.seat_id ?? e.actor_seat_id ?? "", text: p.comment ?? "", kind: "comment" } };
    case "game.god_blackout_surge":
      return { sfx: "powerDown" };
    case "game.god_force_meeting":
      return { sfx: "siren" };
    default:
      return undefined;
  }
}

// Tone only — the feed renders a coloured dot; no emoji.
export function eventStyle(e: DomainEvent): { icon?: string; tone?: SeatTag["tone"] } | undefined {
  const t = e.event_type;
  if (t === "game.player_killed") return { tone: "danger" };
  if (t === "game.meeting_started") return { tone: "warn" };
  if (t === "game.meeting_tally") return { tone: /弹出|驱逐/.test(e.summary_text) ? "danger" : "info" };
  if (t === "game.sabotage_triggered") return { tone: "warn" };
  if (t === "game.sabotage_triggered_god") return { tone: "vio" };
  if (t === "game.sabotage_fixed") return { tone: "live" };
  if (t === "game.game_over" || t === "core.match_finished" || t === "game.after_party_started") return { tone: "warn" };
  if (t === "game.post_game_comment") return { tone: "info" };
  if (t.startsWith("game.god_") || t === "game.wormhole_teleported") return { tone: "vio" };
  if (t === "game.whisper") return { tone: "vio" };
  if (t === "game.impostor_chat" || t === "game.impostor_team_revealed") return { tone: "danger" };
  if (t === "game.task_progress_updated" || t === "game.task_completed_private") return { tone: "live" };
  if (t === "game.witness_clue" || t === "game.medbay_scan_witnessed" || t === "game.cam_snapshot") return { tone: "info" };
  return undefined;
}
