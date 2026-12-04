import type { DomainEvent, SeatInfo, ViewProjection } from "../../shell/api/types";
import type { EventCue, SeatTag } from "../../shell/stage/registry";

export const GAME_ID = "werewolf";

export interface RoleMeta {
  zh: string;
  short: string;
  faction: "villager" | "werewolf";
  tone: SeatTag["tone"];
  color: string;
}

export const ROLE: Record<string, RoleMeta> = {
  werewolf: { zh: "狼人", short: "狼", faction: "werewolf", tone: "danger", color: "#b5453a" },
  villager: { zh: "平民", short: "民", faction: "villager", tone: "live", color: "#5e7a3e" },
  seer: { zh: "预言家", short: "预", faction: "villager", tone: "info", color: "#3e6a99" },
  witch: { zh: "女巫", short: "女", faction: "villager", tone: "vio", color: "#7b6ba8" },
  hunter: { zh: "猎人", short: "猎", faction: "villager", tone: "warn", color: "#b7791f" },
  guard: { zh: "守卫", short: "守", faction: "villager", tone: "live", color: "#4a7873" },
  idiot: { zh: "白痴", short: "白", faction: "villager", tone: "warn", color: "#8c6d53" },
};

export const FACTION_ZH: Record<string, string> = {
  villager: "好人阵营",
  werewolf: "狼人阵营",
};

export const PRESET_ZH: Record<string, string> = {
  auto: "自动配板",
  "6p_classic": "6人经典（预女）",
  "6p_guard": "6人守卫（预守）",
  "7p_standard": "7人标准（预女）",
  "8p_hunter": "8人猎人（预女猎）",
  "9p_standard": "9人标准警长局",
  "10p_guard": "10人预女猎守",
  "12p_classic": "12人预女猎白",
  "12p_guard": "12人预女猎守",
};

export const WIN_COND_ZH: Record<string, string> = {
  slaughter_side: "屠边局",
  slaughter_all: "屠城局",
};

export const CAUSE_ZH: Record<string, string> = {
  night_death: "昨夜倒牌",
  exiled: "放逐出局",
  hunter_shot: "猎枪带走",
  wolf_exploded: "自爆掀桌",
  wolf_kill: "狼刀袭击",
  killed_by_wolves: "狼刀袭击",
  witch_poison: "毒药毒杀",
  poisoned: "毒药毒杀",
  milk_pierce: "同守同救奶穿",
};

export const ACTION_ZH: Record<string, string> = {
  wolf_discuss: "狼队密谋",
  wolf_kill: "狼刀表决",
  guard_protect: "守卫守护",
  seer_check: "预言查验",
  witch_act: "女巫用药",
  sheriff_enroll: "警长竞选报名",
  sheriff_speech: "竞选演说",
  sheriff_vote: "警长投票",
  hunter_shoot: "猎人发动技能",
  sheriff_transfer: "移交警徽",
  leave_last_words: "发表遗言",
  day_speak: "白天发言",
  wolf_explode: "狼人自爆",
  day_vote: "放逐投票",
  post_game_comment: "赛后感言",
};

export const VOTE_KIND_ZH: Record<string, string> = {
  sheriff: "警长竞选投票",
  sheriff_pk: "警长 PK 投票",
  exile: "放逐公投",
  exile_pk: "放逐 PK 投票",
};

export const LABELS = {
  actions: ACTION_ZH,
  fields: {
    message: "密谋内容",
    suggest_target: "建议刀口",
    target: "目标席位",
    action: "用药动作",
    run: "是否上警",
    speech: "公开发言",
    quit_campaign: "中途退水",
    words: "遗言 / 宣言",
    call_vote_target: "号召归票",
    comment: "赛后感言",
  },
  enums: {
    save: "使用解药救人",
    poison: "使用毒药毒人",
    pass: "今夜不用药",
    good: "金水（好人）",
    werewolf: "查杀（狼人）",
    slaughter_side: "屠边",
    slaughter_all: "屠城",
    first_night_only: "仅首夜可自救",
    always: "始终可自救",
    never: "不可自救",
    first_night_and_exile: "首夜与放逐有遗言",
    all_deaths: "所有出局均有遗言",
    exile_only: "仅放逐有遗言",
  } as Record<string, string>,
};

/** Return 1-based table number for a seat_id ("seat_1" / seat_order index -> 1..12) */
export function seatNo(view: ViewProjection | null, seats: SeatInfo[], sid: string | null | undefined): number {
  if (!sid) return 0;
  const order: string[] = view?.public_board?.seat_order ?? [];
  const idx = order.indexOf(sid);
  if (idx >= 0) return idx + 1;
  const sIdx = seats.findIndex((s) => s.seat_id === sid);
  if (sIdx >= 0) return sIdx + 1;
  const m = sid.match(/(\d+)$/);
  return m ? Number(m[1]) : 0;
}

export function fmtSeat(view: ViewProjection | null, seats: SeatInfo[], sid: string | null | undefined): string {
  if (!sid) return "";
  const n = seatNo(view, seats, sid);
  const s = seats.find((x) => x.seat_id === sid);
  const name = s?.display_name ?? sid;
  return n > 0 ? `${n}号 ${name}` : name;
}

export function seatRole(view: ViewProjection | null, sid: string): string | undefined {
  if (!view) return undefined;
  const ps = view.private_state ?? {};
  const pb = view.public_board ?? {};
  if (ps.all_seats?.[sid]?.role) return ps.all_seats[sid].role;
  if (pb.final_roles?.[sid]?.role) return pb.final_roles[sid].role;
  if (view.viewer === sid && ps.role) return ps.role;
  if (Array.isArray(ps.teammates) && ps.teammates.includes(sid)) return "werewolf";
  if (Array.isArray(pb.revealed_idiots) && pb.revealed_idiots.includes(sid)) return "idiot";
  return undefined;
}

export function isDead(view: ViewProjection | null, sid: string): boolean {
  if (!view) return false;
  const ps = view.private_state ?? {};
  if (ps.all_seats?.[sid]) return !ps.all_seats[sid].alive;
  if (view.viewer === sid && typeof ps.alive === "boolean") return !ps.alive;
  const pb = view.public_board ?? {};
  if (Array.isArray(pb.dead_seats)) {
    if (pb.dead_seats.some((d: any) => (typeof d === "string" ? d === sid : d?.seat_id === sid))) return true;
  }
  if (Array.isArray(pb.alive_seats) && pb.alive_seats.length > 0 && Array.isArray(pb.seat_order) && pb.seat_order.includes(sid)) {
    return !pb.alive_seats.includes(sid);
  }
  return Array.isArray(pb.deaths_log) && pb.deaths_log.some((d: any) => d?.seat_id === sid);
}

export function deathRecord(view: ViewProjection | null, sid: string): { round?: number; cause?: string; trueCause?: string } | null {
  if (!view) return null;
  const pb = view.public_board ?? {};
  const log = Array.isArray(pb.deaths_log) ? pb.deaths_log.find((d: any) => d?.seat_id === sid) : null;
  const trueCause = view.private_state?.true_death_causes?.[sid];
  if (!log && !trueCause && !isDead(view, sid)) return null;
  return {
    round: log?.round,
    cause: log?.cause,
    trueCause,
  };
}

export function seatTags(view: ViewProjection | null, sid: string, viewer: string): SeatTag[] {
  if (!view) return [];
  const pb = view.public_board ?? {};
  const out: SeatTag[] = [];
  const role = seatRole(view, sid);
  const dead = isDead(view, sid);
  const idiotRevealed = Array.isArray(pb.revealed_idiots) && pb.revealed_idiots.includes(sid);
  const isWolfMate = Array.isArray(view.private_state?.teammates) && view.private_state.teammates.includes(sid);
  const showRole = viewer === "god" || viewer === sid || isWolfMate || idiotRevealed || !!pb.final_roles;

  if (role && showRole && ROLE[role]) {
    out.push({ label: ROLE[role].zh, tone: ROLE[role].tone });
  }
  if (pb.sheriff_seat === sid && !dead) {
    out.push({ label: "警长", tone: "warn" });
  } else if (
    !dead &&
    /sheriff_/.test(view.phase_id ?? "") &&
    Array.isArray(pb.sheriff_candidates) &&
    pb.sheriff_candidates.includes(sid)
  ) {
    out.push({ label: "上警", tone: "info" });
  }
  if (idiotRevealed && !dead) {
    out.push({ label: "翻牌无票", tone: "vio" });
  }
  if (dead) {
    out.push({ label: "出局", tone: "muted" });
  }
  return out;
}

export function seatMeta(view: ViewProjection | null, sid: string, viewer: string): string[] {
  if (!view) return [];
  const pb = view.public_board ?? {};
  const ps = view.private_state ?? {};
  const order: string[] = pb.seat_order ?? [];
  const idx = order.indexOf(sid);
  const out: string[] = [];
  if (idx >= 0) out.push(`${idx + 1}号席`);

  const dead = isDead(view, sid);
  if (dead) {
    const rec = deathRecord(view, sid);
    if (rec?.cause) out.push(CAUSE_ZH[rec.cause] ?? rec.cause);
    if (viewer === "god" && rec?.trueCause && rec.trueCause !== rec.cause) {
      out.push(CAUSE_ZH[rec.trueCause] ?? rec.trueCause);
    }
    return out;
  }

  if (viewer === "god") {
    const pot = ps.potions?.[sid];
    if (pot) {
      out.push(`解${pot.has_antidote ? "在" : "无"}·毒${pot.has_poison ? "在" : "无"}`);
    }
    const lastG = ps.guard_history?.[sid];
    if (typeof lastG === "string" && lastG) {
      const gIdx = order.indexOf(lastG);
      out.push(`昨守 ${gIdx >= 0 ? `${gIdx + 1}号` : lastG}`);
    }
    if (ps.all_seats?.[sid]?.can_vote === false) {
      out.push("已失投票权");
    }
  } else if (viewer === sid) {
    if (ps.witch_state) {
      out.push(`解药${ps.witch_state.has_antidote ? "在" : "已用"} · 毒药${ps.witch_state.has_poison ? "在" : "已用"}`);
    }
    if (ps.guard_state?.last_guarded) {
      const gIdx = order.indexOf(ps.guard_state.last_guarded);
      out.push(`昨守 ${gIdx >= 0 ? `${gIdx + 1}号` : ps.guard_state.last_guarded}`);
    }
    if (ps.can_vote === false) {
      out.push("无投票权");
    }
  }
  return out;
}

export function formatRoleRecipe(roleCounts: Record<string, number> | undefined): string {
  if (!roleCounts) return "";
  const order = ["werewolf", "villager", "seer", "witch", "hunter", "guard", "idiot"];
  const parts: string[] = [];
  const gods: string[] = [];
  for (const r of order) {
    const n = roleCounts[r] ?? 0;
    if (n <= 0) continue;
    const meta = ROLE[r];
    if (!meta) continue;
    if (r === "werewolf" || r === "villager") {
      parts.push(`${n}${meta.short}`);
    } else {
      gods.push(n > 1 ? `${n}${meta.short}` : meta.short);
    }
  }
  if (gods.length) parts.push(gods.join(""));
  return parts.join(" · ");
}

export function eventCue(e: DomainEvent): EventCue | undefined {
  const t = e.event_type;
  const p = e.payload ?? {};
  const actor = p.seat_id ?? e.actor_seat_id ?? "";
  switch (t) {
    // Choreographed by werewolf/director.ts with Moderator Curtain Beats + moderator TTS (avoid double cues):
    case "werewolf.night_started":
    case "werewolf.dawn_announced":
    case "werewolf.sheriff_elected":
    case "werewolf.idiot_revealed":
      return undefined;
    case "werewolf.sheriff_speech": {
      const txt = String(p.speech ?? "").trim();
      return {
        sfx: "stamp",
        line: txt ? { seatId: actor, text: txt, kind: "sheriff_speech" } : undefined,
      };
    }
    case "werewolf.day_speech": {
      const txt = String(p.speech ?? "").trim();
      return {
        sfx: "stamp",
        line: txt ? { seatId: actor, text: txt, kind: "speech" } : undefined,
      };
    }
    case "werewolf.last_words": {
      const txt = String(p.words ?? p.speech ?? "").trim();
      return txt ? { line: { seatId: actor, text: txt, kind: "last_words" } } : undefined;
    }
    case "werewolf.hunter_shot": {
      // SFX + announcement handled by director.ts; only read the hunter's spoken words if any
      const txt = String(p.words ?? "").trim();
      return txt ? { line: { seatId: actor, text: txt, kind: "hunter" } } : undefined;
    }
    case "werewolf.wolf_exploded": {
      // SFX + announcement handled by director.ts; only read the wolf's parting words if any
      const txt = String(p.words ?? "").trim();
      return txt ? { line: { seatId: actor, text: txt, kind: "explode" } } : undefined;
    }
    case "werewolf.sheriff_transferred":
      return { sfx: "stamp" };
    case "werewolf.vote_resolved":
      // SFX + ballot tally curtain + moderator TTS handled by director.ts
      return undefined;
    case "werewolf.god_card":
      return { sfx: "klaxon" };
    case "werewolf.post_game_comment": {
      const txt = String(p.comment ?? "").trim();
      return txt ? { line: { seatId: actor, text: txt, kind: "comment" } } : undefined;
    }
    case "core.match_finished":
      return { sfx: "chord" };
    default:
      return undefined;
  }
}

export function eventStyle(e: DomainEvent): { icon?: string; tone?: SeatTag["tone"] } | undefined {
  const t = e.event_type;
  if (t === "werewolf.wolf_chat" || t === "werewolf.wolf_kill_locked" || t === "werewolf.wolf_exploded" || t === "werewolf.hunter_shot") {
    return { tone: "danger" };
  }
  if (t === "werewolf.dawn_announced") {
    const deaths = e.payload?.deaths ?? e.payload?.dead_seats ?? [];
    return { tone: Array.isArray(deaths) && deaths.length > 0 ? "danger" : "live" };
  }
  if (t === "werewolf.guard_protected") return { tone: "live" };
  if (t === "werewolf.seer_result" || t === "werewolf.day_speech" || t === "werewolf.sheriff_speech" || t === "werewolf.post_game_comment") {
    return { tone: "info" };
  }
  if (t === "werewolf.witch_acted" || t === "werewolf.god_card" || t === "werewolf.idiot_revealed") {
    return { tone: "vio" };
  }
  if (
    t === "werewolf.sheriff_signup_resolved" ||
    t === "werewolf.sheriff_elected" ||
    t === "werewolf.sheriff_transferred" ||
    t === "werewolf.vote_resolved" ||
    t === "werewolf.last_words" ||
    t === "core.match_finished"
  ) {
    return { tone: "warn" };
  }
  return undefined;
}
