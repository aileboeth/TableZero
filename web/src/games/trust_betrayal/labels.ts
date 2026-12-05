import type { DomainEvent, SeatInfo, ViewProjection } from "../../shell/api/types";
import type { BotArchetypeOption, EventCue, SeatTag } from "../../shell/stage/registry";

export const GAME_ID = "trust_betrayal";

export const TB_BOT_ARCHETYPES: readonly BotArchetypeOption[] = [
  { id: "tit_for_tat", label: "一报还一报", hint: "开局信任，遇对手背叛先出反制设伏，灵活切换收官" },
  { id: "generous_tft", label: "宽容信约派", hint: "容忍偶发背叛（噪声友好），善用信任反吃多疑反制" },
  { id: "opportunist", label: "诈术机会主义者", hint: "谈判放烟雾弹，抓准时机双倍背刺或预判反制反杀" },
  { id: "grim_trigger", label: "冷酷扳机", hint: "初局守信，一旦遭背叛即切换高频反制与强硬施压" },
  { id: "high_roller", label: "高倍博弈手", hint: "高频押注双倍筹码，放大三元读心博弈心理压迫" },
] as const;

/** Warm Ivory Editorial palette tokens for Trust & Betrayal. */
export const TB_COLORS = {
  trust: "#4E7A51",
  trustBg: "#EDF4EE",
  trustBorder: "#C5D9C7",
  betray: "#B5453A",
  betrayBg: "#FAF0EE",
  betrayBorder: "#E5C1BC",
  amber: "#B7791F",
  amberBg: "#FDF8EC",
  amberBorder: "#E2CFA5",
  clay: "#D97757",
  clayDeep: "#C6613F",
  clayBg: "#FBF3EE",
  clayBorder: "#E8C7B8",
  noise: "#7B6BA8",
  noiseBg: "#F3F0F8",
  noiseBorder: "#D4CBE6",
  info: "#3E6A99",
  infoBg: "#EFF4F9",
  infoBorder: "#C7D8E8",
} as const;

export interface ChoiceMeta {
  zh: string;
  short: string;
  tone: SeatTag["tone"];
  color: string;
  bg: string;
  border: string;
}

export const CHOICE_META: Record<string, ChoiceMeta> = {
  trust: {
    zh: "信任",
    short: "信",
    tone: "live",
    color: TB_COLORS.trust,
    bg: TB_COLORS.trustBg,
    border: TB_COLORS.trustBorder,
  },
  betray: {
    zh: "背叛",
    short: "背",
    tone: "danger",
    color: TB_COLORS.betray,
    bg: TB_COLORS.betrayBg,
    border: TB_COLORS.betrayBorder,
  },
  counter: {
    zh: "反制",
    short: "反",
    tone: "info",
    color: TB_COLORS.info,
    bg: TB_COLORS.infoBg,
    border: TB_COLORS.infoBorder,
  },
  undecided: {
    zh: "暂不表态",
    short: "观",
    tone: "muted",
    color: "#6B6A64",
    bg: "#F3F2EC",
    border: "#D8D5C9",
  },
};

export const INTENT_ZH: Record<string, string> = {
  trust: "声明信任",
  betray: "警告背叛",
  counter: "警告反制",
  undecided: "暂不表态",
};

export const PRESET_ZH: Record<string, string> = {
  auto: "自动配置",
  duel_1v1_classic: "2人标准迷雾局",
  duel_1v1_fixed10: "2人十轮定局",
  duel_1v1_noisy: "2人迷雾噪声局",
  arena_4p_robin: "4人循环锦标赛",
  arena_6p_robin: "6人巨头锦标赛",
};

export const GOD_CARD_ZH: Record<string, string> = {
  high_stakes_round: "高倍奖金轮 (×2)",
  leak_thought: "泄密电报",
  trust_insurance: "信任保险",
  blackbox_fog: "暗箱迷雾",
  sudden_death_alarm: "终局警报 · 最后一轮",
};

export const PHASE_ZH: Record<string, string> = {
  lobby: "入座准备",
  negotiate: "公开谈判",
  choose: "同步暗牌",
  post_game_chat: "赛后茶话会",
  game_over: "终局结算",
};

export const ACTION_ZH: Record<string, string> = {
  negotiate_speak: "公开谈判",
  commit_choice: "锁定暗牌",
  post_game_comment: "赛后感言",
};

export const LABELS = {
  actions: ACTION_ZH,
  fields: {
    message: "谈判发言",
    declared_intent: "口头声明",
    choice: "暗牌选择",
    use_double_stake: "押注双倍筹码 (×2)",
    comment: "赛后感言",
  },
  enums: {
    trust: "信任",
    betray: "背叛",
    counter: "反制",
    undecided: "暂不表态",
    fog_horizon: "迷雾终局",
    fixed: "固定回合",
    true: "是",
    false: "否",
  } as Record<string, string>,
};

export const TB_GLOSSARY: readonly { term: string; desc: string }[] = [
  {
    term: "三元克制闭环",
    desc: "背叛克信任（+20/-10）→ 反制克背叛（+15/-15）→ 信任克反制（+15/-15），全向对称 30 分差；互信共赢 +10/+10，互背或双反制均各扣 -5/-5。",
  },
  {
    term: "反制 / 识破",
    desc: "专门抓捕背叛的防御反杀牌：押中对手背叛净追 30 分差（+15/-15），但若对手出信任则会因多疑惨亏 30 分差（-15/+15）。",
  },
  {
    term: "无及格线 · 可负分",
    desc: "没有及格线门槛，积分可跌入负值；终局分数最高者直接获胜（同分并列共享胜利），领先后也绝不能靠无脑连背锁死胜局。",
  },
  {
    term: "迷雾终局",
    desc: "到达最少轮数后每轮都有概率触发终局，避免玩家算死最后一轮的逆向归纳。",
  },
  {
    term: "双倍筹码",
    desc: "每名玩家持有有限枚 ×2 筹码；单方押注本桌盈亏 ×2，双方同时押注叠加至 ×4（遇高倍轮可达 ×8），负分同样放大！",
  },
  {
    term: "信号噪声",
    desc: "开启后落子有一定概率意外翻转（信任↔背叛、反制→信任），仅当事人私密知晓，考验宽容度与心理辨伪。",
  },
  {
    term: "廉价谈判",
    desc: "Cheap Talk：暗牌前的公开发言与口头声明不具强制约束力——可真诚结盟，也可假意亮刀诱出反制、自己反手出信任白赚。",
  },
];

export interface PayoffValues {
  mutualTrust: number;
  betrayWin: number;
  trustLose: number;
  mutualBetray: number;
  counterWin: number;
  betrayCaught: number;
  counterLose: number;
  trustVsCounter: number;
  mutualCounter: number;
}

export const DEFAULT_PAYOFF: PayoffValues = {
  mutualTrust: 10,
  betrayWin: 20,
  trustLose: -10,
  mutualBetray: -5,
  counterWin: 15,
  betrayCaught: -15,
  counterLose: -15,
  trustVsCounter: 15,
  mutualCounter: -5,
};

export function readPayoff(view: ViewProjection | null): PayoffValues {
  const pm = view?.private_state?.payoff_matrix ?? view?.public_board?.payoff_matrix;
  if (pm && typeof pm === "object") {
    const tt = pm.TT ?? pm.trust_trust ?? pm.mutual_trust ?? pm["trust,trust"];
    const bt = pm.BT ?? pm.betray_trust ?? pm.temptation ?? pm["betray,trust"];
    const tb = pm.TB ?? pm.trust_betray ?? pm.sucker ?? pm["trust,betray"];
    const bb = pm.BB ?? pm.betray_betray ?? pm.mutual_betray ?? pm["betray,betray"];
    const cb = pm.CB ?? pm.counter_betray ?? pm["counter,betray"];
    const bc = pm.BC ?? pm.betray_counter ?? pm["betray,counter"];
    const ct = pm.CT ?? pm.counter_trust ?? pm["counter,trust"];
    const tc = pm.TC ?? pm.trust_counter ?? pm["trust,counter"];
    const cc = pm.CC ?? pm.counter_counter ?? pm["counter,counter"];
    const readFirst = (v: unknown, fallback: number) => {
      if (typeof v === "number" && Number.isFinite(v)) return v;
      if (Array.isArray(v) && typeof v[0] === "number") return v[0];
      return fallback;
    };
    return {
      mutualTrust: readFirst(tt, DEFAULT_PAYOFF.mutualTrust),
      betrayWin: readFirst(bt, DEFAULT_PAYOFF.betrayWin),
      trustLose: readFirst(tb, DEFAULT_PAYOFF.trustLose),
      mutualBetray: readFirst(bb, DEFAULT_PAYOFF.mutualBetray),
      counterWin: readFirst(cb, DEFAULT_PAYOFF.counterWin),
      betrayCaught: readFirst(bc, DEFAULT_PAYOFF.betrayCaught),
      counterLose: readFirst(ct, DEFAULT_PAYOFF.counterLose),
      trustVsCounter: readFirst(tc, DEFAULT_PAYOFF.trustVsCounter),
      mutualCounter: readFirst(cc, DEFAULT_PAYOFF.mutualCounter),
    };
  }
  return DEFAULT_PAYOFF;
}

export function seatNo(view: ViewProjection | null, seats: SeatInfo[], sid: string | null | undefined): number {
  if (!sid) return 0;
  const order: string[] = Array.isArray(view?.public_board?.seat_order) ? view.public_board.seat_order : [];
  const idx = order.indexOf(sid);
  if (idx >= 0) return idx + 1;
  const sIdx = seats.findIndex((s) => s.seat_id === sid);
  if (sIdx >= 0) return sIdx + 1;
  const m = sid.match(/(\d+)$/);
  return m ? Number(m[1]) : 0;
}

export function seatShortName(seats: SeatInfo[], sid: string | null | undefined): string {
  if (!sid) return "";
  return seats.find((x) => x.seat_id === sid)?.display_name ?? sid;
}

export function fmtSeat(view: ViewProjection | null, seats: SeatInfo[], sid: string | null | undefined): string {
  if (!sid) return "";
  const n = seatNo(view, seats, sid);
  const name = seatShortName(seats, sid);
  return n > 0 ? `${n}号 ${name}` : name;
}

export function getScore(view: ViewProjection | null, sid: string): number {
  if (!view) return 0;
  const pb = view.public_board ?? {};
  const ps = view.private_state ?? {};
  if (typeof pb.scores?.[sid] === "number") return pb.scores[sid];
  if (typeof ps.all_seats?.[sid]?.score === "number") return ps.all_seats[sid].score;
  if (view.viewer === sid && typeof ps.score === "number") return ps.score;
  return 0;
}

export function getChipsLeft(view: ViewProjection | null, sid: string): number {
  if (!view) return 0;
  const pb = view.public_board ?? {};
  const ps = view.private_state ?? {};
  if (typeof pb.chips_left?.[sid] === "number") return pb.chips_left[sid];
  if (typeof ps.all_seats?.[sid]?.chips_left === "number") return ps.all_seats[sid].chips_left;
  if (view.viewer === sid && typeof ps.chips_left === "number") return ps.chips_left;
  return 0;
}

export function fmtDelta(n: number): string {
  if (!Number.isFinite(n) || n === 0) return "0";
  return n > 0 ? `+${n}` : `${n}`;
}

export function findOpponentOf(view: ViewProjection | null, sid: string): string | null {
  if (!view) return null;
  if (view.viewer === sid && typeof view.private_state?.current_opponent === "string") {
    return view.private_state.current_opponent;
  }
  const pairs: [string, string][] = Array.isArray(view.public_board?.current_pairs)
    ? view.public_board.current_pairs
    : [];
  for (const pair of pairs) {
    if (!Array.isArray(pair) || pair.length < 2) continue;
    if (pair[0] === sid) return pair[1];
    if (pair[1] === sid) return pair[0];
  }
  return null;
}

export function seatTags(view: ViewProjection | null, sid: string, _viewer: string): SeatTag[] {
  if (!view) return [];
  const pb = view.public_board ?? {};
  const out: SeatTag[] = [];
  const score = getScore(view, sid);
  const chips = getChipsLeft(view, sid);
  const phase = String(view.phase_id ?? pb.phase_id ?? "");
  const winners: string[] = Array.isArray(pb.outcome?.winner_seats) ? pb.outcome.winner_seats : [];

  out.push({
    label: `${score} 分`,
    tone: score > 0 ? "live" : score < 0 ? "danger" : "info",
  });

  if (winners.includes(sid)) {
    out.push({ label: "胜出", tone: "live" });
  }

  if (chips > 0) {
    out.push({ label: `筹码 ×${chips}`, tone: "warn" });
  }

  if (pb.bye_seat === sid && phase !== "game_over" && phase !== "post_game_chat") {
    out.push({ label: "轮空", tone: "muted" });
  }

  return out;
}

export function seatMeta(view: ViewProjection | null, sid: string, _viewer: string): string[] {
  if (!view) return [];
  const pb = view.public_board ?? {};
  const out: string[] = [];
  const order: string[] = Array.isArray(pb.seat_order) ? pb.seat_order : [];
  const idx = order.indexOf(sid);
  if (idx >= 0) out.push(`${idx + 1}号席`);

  const trustCnt = Number(pb.trust_counts?.[sid] ?? 0);
  const betrayCnt = Number(pb.betray_counts?.[sid] ?? 0);
  const counterCnt = Number(pb.counter_counts?.[sid] ?? 0);
  const chips = getChipsLeft(view, sid);
  out.push(`信 ${trustCnt} · 背 ${betrayCnt} · 反 ${counterCnt} · 筹码 ${chips}`);

  const streak = Number(pb.trust_streaks?.[sid] ?? 0);
  if (streak >= 2) {
    out.push(`连信 ${streak}`);
  }
  return out;
}

export function eventStyle(e: DomainEvent): { icon?: string; tone?: SeatTag["tone"] } | undefined {
  const t = e.event_type;
  const p = e.payload ?? {};
  switch (t) {
    case "tb.game_initialized":
    case "tb.round_started":
      return { tone: "info" };
    case "tb.negotiate_speech": {
      const intent = String(p.declared_intent ?? "");
      if (intent === "trust") return { tone: "live" };
      if (intent === "betray") return { tone: "danger" };
      if (intent === "counter") return { tone: "info" };
      return { tone: "muted" };
    }
    case "tb.round_resolved": {
      const pairs: any[] = Array.isArray(p.pairs) ? p.pairs : [];
      if (pairs.length === 0) return { tone: "info" };
      const hasCounterKill = pairs.some(
        (pr) =>
          (pr.effective_a === "counter" && pr.effective_b === "betray") ||
          (pr.effective_a === "betray" && pr.effective_b === "counter"),
      );
      if (hasCounterKill) return { tone: "info" };
      const hasUnilateral = pairs.some(
        (pr) =>
          (pr.effective_a === "betray" && pr.effective_b === "trust") ||
          (pr.effective_a === "trust" && pr.effective_b === "betray"),
      );
      if (hasUnilateral) return { tone: "danger" };
      const allMutualTrust = pairs.every((pr) => pr.effective_a === "trust" && pr.effective_b === "trust");
      if (allMutualTrust) return { tone: "live" };
      return { tone: "warn" };
    }
    case "tb.noise_notice":
    case "tb.god_card":
      return { tone: "vio" };
    case "tb.sudden_death":
    case "tb.match_decided":
    case "core.match_finished":
      return { tone: "warn" };
    case "tb.post_game_comment":
      return { tone: "info" };
    default:
      return undefined;
  }
}

export function eventCue(e: DomainEvent): EventCue | undefined {
  const t = e.event_type;
  const p = e.payload ?? {};
  const actor = String(p.seat_id ?? e.actor_seat_id ?? "");
  switch (t) {
    // Choreographed by trust_betrayal/director.ts with Curtain Beats + Moderator TTS (avoid double cues):
    case "tb.round_resolved":
    case "tb.sudden_death":
    case "tb.god_card":
    case "tb.match_decided":
    case "core.match_finished":
      return undefined;
    case "tb.round_started":
      return { sfx: "step" };
    case "tb.negotiate_speech": {
      const txt = String(p.message ?? "").trim();
      return {
        sfx: "stamp",
        line: txt ? { seatId: actor, text: txt, kind: "speech" } : undefined,
      };
    }
    case "tb.noise_notice":
      return { sfx: "klaxon" };
    case "tb.post_game_comment": {
      const txt = String(p.comment ?? "").trim();
      return txt ? { line: { seatId: actor, text: txt, kind: "comment" } } : undefined;
    }
    default:
      return undefined;
  }
}
