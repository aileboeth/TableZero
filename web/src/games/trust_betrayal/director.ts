// Cinematic Card-Flip Reveal & Pacing Director for Trust & Betrayal (trust_betrayal).
// Stages beat-by-beat reveal curtains (face-down -> card-flip -> delta stamp) with
// synchronized SFX, moderator TTS narration, and smart auto-camera spotlighting.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SeatProgress } from "../../shell/api/matchFeed";
import type { DomainEvent, Presence, SeatInfo, ViewProjection } from "../../shell/api/types";
import { playSfx, speakLine, type SfxName } from "../../shell/ui/audio";
import { hasDraft } from "../../shell/ui/LiveDraft";
import { GOD_CARD_ZH, fmtDelta, fmtSeat, seatNo, seatShortName } from "./labels";

export type DirectorPace = "slow" | "normal" | "fast" | "off";

export interface PaceOption {
  value: DirectorPace;
  label: string;
  short: string;
  mult: number;
}

export const PACE_OPTIONS: readonly PaceOption[] = [
  { value: "slow", label: "舒缓 0.8x", short: "舒缓", mult: 1.25 },
  { value: "normal", label: "标准 1x", short: "标准", mult: 1.0 },
  { value: "fast", label: "紧凑 1.5x", short: "紧凑", mult: 0.67 },
  { value: "off", label: "跳过幕间", short: "跳过", mult: 0 },
] as const;

export type BeatIcon = "cards" | "trust" | "betray" | "counter" | "mutual_betray" | "siren" | "god_card" | "trophy";

export type BeatTone = "trust" | "betray" | "amber" | "clay" | "vio" | "info";

export interface RevealPair {
  seat_a: string;
  seat_b: string;
  effective_a: string;
  effective_b: string;
  intended_a?: string;
  intended_b?: string;
  delta_a: number | null;
  delta_b: number | null;
  multiplier: number | null;
  double_a: boolean;
  double_b: boolean;
  insurance_a?: boolean;
  insurance_b?: boolean;
  fogged?: boolean;
  noise_a?: boolean;
  noise_b?: boolean;
}

export interface DirectorBeat {
  id: number;
  kind: string;
  kicker: string;
  title: string;
  subtitle: string;
  icon: BeatIcon;
  tone: BeatTone;
  /** Base hold duration at 1x pace in milliseconds. */
  durationMs: number;
  sfx?: SfxName;
  /** Spoken via speakLine({ seatId: "moderator", text, kind: "moderator" }). */
  tts?: string;
  focusSeats?: string[];
  round?: number;
  revealPairs?: RevealPair[];
  byeSeat?: string | null;
  byeDelta?: number;
}

export interface SpeakerRibbon {
  id: number;
  seatId: string | null;
  label: string;
  detail?: string;
  tone: "clay" | "info" | "amber" | "trust" | "betray";
}

export interface TrustBetrayalDirectorState {
  pace: DirectorPace;
  setPace: (p: DirectorPace) => void;
  paceMult: number;
  currentBeat: DirectorBeat | null;
  queueLength: number;
  curtainPaused: boolean;
  toggleCurtainPause: () => void;
  skipCurrent: () => void;
  skipAll: () => void;
  ribbon: SpeakerRibbon | null;
  spotlightSeats: string[];
  spotlightLabel: string;
}

const PACE_STORAGE_KEY = "tz.tb.director.pace.v1";

function loadPace(): DirectorPace {
  try {
    const raw = localStorage.getItem(PACE_STORAGE_KEY);
    if (raw === "slow" || raw === "normal" || raw === "fast" || raw === "off") return raw;
  } catch {
    /* ignore storage restrictions */
  }
  return "normal";
}

function paceMultiplier(pace: DirectorPace): number {
  return PACE_OPTIONS.find((o) => o.value === pace)?.mult ?? 1.0;
}

/** Critical dramatic announcements that must NEVER be dropped during backlog trimming. */
const MAJOR_BEATS = new Set(["round_reveal", "sudden_death", "god_card", "game_outcome"]);

function trimBacklog(queue: DirectorBeat[]): DirectorBeat[] {
  if (queue.length <= 3) return queue;
  const [head, ...rest] = queue;
  const kept = rest.filter((b, i) => MAJOR_BEATS.has(b.kind) || i === rest.length - 1);
  return [head, ...kept.slice(-5)];
}

function deltaTts(n: number): string {
  if (n > 0) return `加 ${n} 分`;
  if (n < 0) return `扣 ${Math.abs(n)} 分`;
  return "得 0 分";
}

function normalizeRevealPair(raw: any, trueRec?: any): RevealPair {
  const fogged = Boolean(raw?.fogged) && !trueRec;
  const srcDeltaA = trueRec?.delta_a ?? raw?.delta_a;
  const srcDeltaB = trueRec?.delta_b ?? raw?.delta_b;
  const srcMult = trueRec?.multiplier ?? raw?.multiplier;
  return {
    seat_a: String(raw?.seat_a ?? ""),
    seat_b: String(raw?.seat_b ?? ""),
    effective_a: String(trueRec?.effective_a ?? raw?.effective_a ?? (fogged ? "fogged" : "?")),
    effective_b: String(trueRec?.effective_b ?? raw?.effective_b ?? (fogged ? "fogged" : "?")),
    intended_a: trueRec?.intended_a ?? raw?.intended_a,
    intended_b: trueRec?.intended_b ?? raw?.intended_b,
    delta_a: fogged || srcDeltaA == null ? null : Number(srcDeltaA),
    delta_b: fogged || srcDeltaB == null ? null : Number(srcDeltaB),
    multiplier: fogged || srcMult == null ? null : Number(srcMult) || 1,
    double_a: fogged ? false : Boolean(trueRec?.double_a ?? raw?.double_a),
    double_b: fogged ? false : Boolean(trueRec?.double_b ?? raw?.double_b),
    insurance_a: fogged ? false : Boolean(trueRec?.insurance_a ?? raw?.insurance_a),
    insurance_b: fogged ? false : Boolean(trueRec?.insurance_b ?? raw?.insurance_b),
    fogged,
    noise_a: Boolean(trueRec?.noise_a ?? raw?.noise_a),
    noise_b: Boolean(trueRec?.noise_b ?? raw?.noise_b),
  };
}

function buildRoundRevealBeat(
  evRound: number,
  rawPairs: any[],
  byeSeat: string | null,
  byeDelta: number,
  view: ViewProjection,
  seats: SeatInfo[],
  god: boolean,
  nextId: () => number,
): DirectorBeat | null {
  const trueHist: any[] = god && Array.isArray(view.private_state?.true_round_history)
    ? view.private_state.true_round_history
    : [];
  const trueRound = trueHist.find((h) => Number(h?.round) === evRound);
  const truePairs: any[] = Array.isArray(trueRound?.pairs) ? trueRound.pairs : [];

  const pairs: RevealPair[] = rawPairs
    .filter((pr) => pr && (pr.seat_a || pr.seat_b))
    .map((pr, idx) => {
      const tr =
        truePairs.find((tp) => tp.seat_a === pr.seat_a && tp.seat_b === pr.seat_b) ??
        truePairs[idx];
      return normalizeRevealPair(pr, tr);
    });

  if (pairs.length === 0) return null;

  const focusSeats = Array.from(
    new Set(pairs.flatMap((pr) => [pr.seat_a, pr.seat_b]).filter(Boolean)),
  );

  // 1v1 Single-Pair Theatrical Narration
  if (pairs.length === 1) {
    const pr = pairs[0];
    const nameA = seatShortName(seats, pr.seat_a);
    const nameB = seatShortName(seats, pr.seat_b);
    const mult = pr.multiplier ?? 1;
    const multTag = !pr.fogged && mult > 1 ? ` · ×${mult} 加注` : "";

    if (pr.fogged) {
      return {
        id: nextId(),
        kind: "round_reveal",
        kicker: `第 ${evRound} 轮 · 暗箱迷雾`,
        title: "暗箱迷雾 · 暂不揭晓",
        subtitle: "本轮选择、加倍与得分变化均隐藏，终局复盘统一公布",
        icon: "cards",
        tone: "info",
        durationMs: 4200,
        sfx: "whoosh",
        tts: `第 ${evRound} 轮暗箱迷雾生效，双方动作与分差暂不公开。`,
        focusSeats,
        round: evRound,
        revealPairs: pairs,
        byeSeat,
        byeDelta,
      };
    }

    const dA = pr.delta_a ?? 0;
    const dB = pr.delta_b ?? 0;
    const aTrust = pr.effective_a === "trust";
    const bTrust = pr.effective_b === "trust";
    const aBetray = pr.effective_a === "betray";
    const bBetray = pr.effective_b === "betray";
    const aCounter = pr.effective_a === "counter";
    const bCounter = pr.effective_b === "counter";

    if (aTrust && bTrust) {
      const sameDelta = dA === dB;
      return {
        id: nextId(),
        kind: "round_reveal",
        kicker: `第 ${evRound} 轮 · 同步开牌${multTag}`,
        title: mult > 1 ? `双方互信 · ×${mult} 共赢` : "双方互信 · 携手共赢",
        subtitle: `${nameA} ${fmtDelta(dA)} 分 · ${nameB} ${fmtDelta(dB)} 分`,
        icon: "trust",
        tone: "trust",
        durationMs: 4200,
        sfx: "chord",
        tts: sameDelta
          ? `第 ${evRound} 轮开牌！双方互信，各${deltaTts(dA)}。`
          : `第 ${evRound} 轮开牌！双方互信，${nameA}${deltaTts(dA)}，${nameB}${deltaTts(dB)}。`,
        focusSeats,
        round: evRound,
        revealPairs: pairs,
        byeSeat,
        byeDelta,
      };
    }

    if ((aCounter && bBetray) || (bCounter && aBetray)) {
      const counterName = aCounter ? nameA : nameB;
      const betrayerName = aCounter ? nameB : nameA;
      const counterDelta = aCounter ? dA : dB;
      const betrayerDelta = aCounter ? dB : dA;
      return {
        id: nextId(),
        kind: "round_reveal",
        kicker: `第 ${evRound} 轮 · 同步开牌${multTag}`,
        title: `${counterName} 精准反制了 ${betrayerName}`,
        subtitle: `${counterName} ${fmtDelta(counterDelta)} 分 · ${betrayerName} ${fmtDelta(betrayerDelta)} 分`,
        icon: "counter",
        tone: "info",
        durationMs: 4200,
        sfx: "slash",
        tts: `第 ${evRound} 轮开牌！${counterName}精准反制抓住了${betrayerName}的背叛，${counterName}${deltaTts(counterDelta)}，${betrayerName}${deltaTts(betrayerDelta)}！`,
        focusSeats,
        round: evRound,
        revealPairs: pairs,
        byeSeat,
        byeDelta,
      };
    }

    if ((aBetray && bTrust) || (bBetray && aTrust)) {
      const betrayerName = aBetray ? nameA : nameB;
      const victimName = aBetray ? nameB : nameA;
      const betrayerDelta = aBetray ? dA : dB;
      const victimDelta = aBetray ? dB : dA;
      return {
        id: nextId(),
        kind: "round_reveal",
        kicker: `第 ${evRound} 轮 · 同步开牌${multTag}`,
        title: `${betrayerName} 背叛了 ${victimName}`,
        subtitle: `${betrayerName} ${fmtDelta(betrayerDelta)} 分 · ${victimName} ${fmtDelta(victimDelta)} 分`,
        icon: "betray",
        tone: "betray",
        durationMs: 4200,
        sfx: "slash",
        tts: `第 ${evRound} 轮开牌！${betrayerName}背叛了${victimName}，${betrayerName}${deltaTts(betrayerDelta)}，${victimName}${deltaTts(victimDelta)}！`,
        focusSeats,
        round: evRound,
        revealPairs: pairs,
        byeSeat,
        byeDelta,
      };
    }

    if ((aTrust && bCounter) || (bTrust && aCounter)) {
      const trustName = aTrust ? nameA : nameB;
      const counterName = aTrust ? nameB : nameA;
      const trustDelta = aTrust ? dA : dB;
      const counterDelta = aTrust ? dB : dA;
      return {
        id: nextId(),
        kind: "round_reveal",
        kicker: `第 ${evRound} 轮 · 同步开牌${multTag}`,
        title: `${trustName} 诚意反吃 ${counterName}`,
        subtitle: `${trustName} ${fmtDelta(trustDelta)} 分 · ${counterName} ${fmtDelta(counterDelta)} 分`,
        icon: "trust",
        tone: "trust",
        durationMs: 4200,
        sfx: "chord",
        tts: `第 ${evRound} 轮开牌！${trustName}以诚意信任反吃了${counterName}的多疑反制，${trustName}${deltaTts(trustDelta)}，${counterName}${deltaTts(counterDelta)}！`,
        focusSeats,
        round: evRound,
        revealPairs: pairs,
        byeSeat,
        byeDelta,
      };
    }

    if (aCounter && bCounter) {
      const sameDelta = dA === dB;
      return {
        id: nextId(),
        kind: "round_reveal",
        kicker: `第 ${evRound} 轮 · 同步开牌${multTag}`,
        title: "双方互防 · 反制扑空",
        subtitle: `${nameA} ${fmtDelta(dA)} 分 · ${nameB} ${fmtDelta(dB)} 分`,
        icon: "counter",
        tone: "amber",
        durationMs: 4200,
        sfx: "powerDown",
        tts: sameDelta
          ? `第 ${evRound} 轮开牌！双方同时出反制扑空，均${deltaTts(dA)}。`
          : `第 ${evRound} 轮开牌！双方同时出反制扑空，${nameA}${deltaTts(dA)}，${nameB}${deltaTts(dB)}。`,
        focusSeats,
        round: evRound,
        revealPairs: pairs,
        byeSeat,
        byeDelta,
      };
    }

    // Mutual betrayal
    const sameDelta = dA === dB;
    return {
      id: nextId(),
      kind: "round_reveal",
      kicker: `第 ${evRound} 轮 · 同步开牌${multTag}`,
      title: "互相背叛 · 两败俱伤",
      subtitle: `${nameA} ${fmtDelta(dA)} 分 · ${nameB} ${fmtDelta(dB)} 分`,
      icon: "mutual_betray",
      tone: "amber",
      durationMs: 4200,
      sfx: "powerDown",
      tts: sameDelta
        ? `第 ${evRound} 轮开牌！双方互相背叛，均${deltaTts(dA)}。`
        : `第 ${evRound} 轮开牌！双方互相背叛，${nameA}${deltaTts(dA)}，${nameB}${deltaTts(dB)}。`,
      focusSeats,
      round: evRound,
      revealPairs: pairs,
      byeSeat,
      byeDelta,
    };
  }

  // Multi-Pair Tournament Narration (3-6 players)
  if (pairs.every((pr) => pr.fogged)) {
    return {
      id: nextId(),
      kind: "round_reveal",
      kicker: `第 ${evRound} 轮 · 暗箱迷雾`,
      title: "暗箱迷雾 · 全场暂不揭晓",
      subtitle: `本轮 ${pairs.length} 桌选择与得分变化均已隐藏，终局复盘统一公布`,
      icon: "cards",
      tone: "info",
      durationMs: 4200,
      sfx: "whoosh",
      tts: `第 ${evRound} 轮暗箱迷雾生效，各桌动作与得分变化暂不公开。`,
      focusSeats,
      round: evRound,
      revealPairs: pairs,
      byeSeat,
      byeDelta,
    };
  }
  let mutualTrust = 0;
  let unilateral = 0;
  let counterKill = 0;
  let trustOverCounter = 0;
  let mutualBetray = 0;
  let mutualCounter = 0;
  for (const pr of pairs) {
    const a = pr.effective_a;
    const b = pr.effective_b;
    if (a === "trust" && b === "trust") mutualTrust += 1;
    else if (a === "betray" && b === "betray") mutualBetray += 1;
    else if (a === "counter" && b === "counter") mutualCounter += 1;
    else if ((a === "counter" && b === "betray") || (a === "betray" && b === "counter")) counterKill += 1;
    else if ((a === "trust" && b === "counter") || (a === "counter" && b === "trust")) trustOverCounter += 1;
    else if ((a === "betray" && b === "trust") || (a === "trust" && b === "betray")) unilateral += 1;
  }

  const parts: string[] = [];
  if (counterKill > 0) parts.push(`反制反杀 ${counterKill} 桌`);
  if (unilateral > 0) parts.push(`单方背叛 ${unilateral} 桌`);
  if (trustOverCounter > 0) parts.push(`信任反吃 ${trustOverCounter} 桌`);
  if (mutualTrust > 0) parts.push(`互信 ${mutualTrust} 桌`);
  if (mutualBetray > 0) parts.push(`互背 ${mutualBetray} 桌`);
  if (mutualCounter > 0) parts.push(`互防扑空 ${mutualCounter} 桌`);
  const summary = parts.length > 0 ? parts.join(" · ") : `共 ${pairs.length} 桌结算完成`;

  const sfx: SfxName =
    counterKill > 0 || unilateral > 0
      ? "slash"
      : mutualTrust + trustOverCounter > 0 && mutualBetray + mutualCounter === 0
        ? "chord"
        : "powerDown";
  const tone: BeatTone =
    counterKill > 0
      ? "info"
      : unilateral > 0
        ? "betray"
        : mutualTrust + trustOverCounter > 0 && mutualBetray + mutualCounter === 0
          ? "trust"
          : "amber";
  const icon: BeatIcon =
    counterKill > 0
      ? "counter"
      : unilateral > 0
        ? "betray"
        : mutualTrust + trustOverCounter > 0 && mutualBetray + mutualCounter === 0
          ? "trust"
          : "mutual_betray";

  return {
    id: nextId(),
    kind: "round_reveal",
    kicker: `第 ${evRound} 轮 · 全场同步开牌`,
    title: `第 ${evRound} 轮开牌结算`,
    subtitle: summary,
    icon,
    tone,
    durationMs: 4200,
    sfx,
    tts: `第 ${evRound} 轮全场开牌！${parts.join("，") || `共${pairs.length}桌完成结算`}。`,
    focusSeats,
    round: evRound,
    revealPairs: pairs,
    byeSeat,
    byeDelta,
  };
}

function buildOutcomeBeat(
  view: ViewProjection,
  seats: SeatInfo[],
  round: number,
  nextId: () => number,
): DirectorBeat {
  const pb = view.public_board ?? {};
  const winners: string[] = Array.isArray(pb.outcome?.winner_seats) ? pb.outcome.winner_seats : [];
  const reason = String(pb.outcome?.reason ?? "所有回合已结算，终局胜负已分");
  const winnerNames = winners.map((sid) => seatShortName(seats, sid)).filter(Boolean);

  let title = "终局裁定";
  let tone: BeatTone = "clay";
  if (winners.length === 0) {
    title = "平局收场";
    tone = "info";
  } else if (winners.length === 1) {
    title = `${winnerNames[0]} 赢得对局`;
    tone = "clay";
  } else {
    title = `并列胜出 · ${winnerNames.join(" / ")}`;
    tone = "trust";
  }

  return {
    id: nextId(),
    kind: "game_outcome",
    kicker: "终局裁定 · 胜负揭晓",
    title,
    subtitle: reason,
    icon: "trophy",
    tone,
    durationMs: 3200,
    sfx: "chord",
    tts: `终局裁定！${title}。${reason}`,
    focusSeats: winners,
    round,
  };
}

interface SnapshotCursor {
  phase: string;
  round: number;
  speaker: string | null;
  lastSeq: number;
}

/**
 * Live choreography & card-flip reveal director for Trust & Betrayal.
 * Only queues curtains when `live === true` (never spams on replay scrub or finished matches).
 */
export function useTrustBetrayalDirector({
  view,
  events,
  seats,
  presences,
  progress,
  live,
  god,
  viewer = "god",
}: {
  view: ViewProjection | null;
  events: DomainEvent[];
  seats: SeatInfo[];
  presences: Record<string, Presence>;
  progress: Record<string, SeatProgress>;
  live: boolean;
  god: boolean;
  viewer?: string;
}): TrustBetrayalDirectorState {
  const [pace, setPaceState] = useState<DirectorPace>(loadPace);
  const [queue, setQueue] = useState<DirectorBeat[]>([]);
  const [ribbon, setRibbon] = useState<SpeakerRibbon | null>(null);
  const [curtainPaused, setCurtainPaused] = useState(false);

  const beatIdRef = useRef(0);
  const nextId = useCallback(() => {
    beatIdRef.current += 1;
    return beatIdRef.current;
  }, []);

  const prevRef = useRef<SnapshotCursor | null>(null);
  const lastFiredBeatIdRef = useRef<number>(0);
  const announcedResolveRoundRef = useRef<number>(0);
  const announcedOutcomeRef = useRef<boolean>(false);

  const setPace = useCallback((p: DirectorPace) => {
    setPaceState(p);
    try {
      localStorage.setItem(PACE_STORAGE_KEY, p);
    } catch {
      /* ignore */
    }
    if (p === "off") {
      setQueue([]);
    }
  }, []);

  const toggleCurtainPause = useCallback(() => {
    setCurtainPaused((p) => !p);
  }, []);

  const skipCurrent = useCallback(() => {
    setCurtainPaused(false);
    setQueue((q) => (q.length > 0 ? q.slice(1) : q));
  }, []);

  const skipAll = useCallback(() => {
    setCurtainPaused(false);
    setQueue([]);
  }, []);

  // Reset cleanly whenever leaving live mode or switching spectator perspective.
  useEffect(() => {
    setCurtainPaused(false);
    setQueue([]);
    setRibbon(null);
    prevRef.current = null;
    announcedResolveRoundRef.current = 0;
    announcedOutcomeRef.current = false;
  }, [live, viewer]);

  useEffect(() => {
    if (!view || !live) return;

    const pb = view.public_board ?? {};
    const phase = String(view.phase_id ?? pb.phase_id ?? "");
    const round = Number(pb.round ?? view.round_no ?? 0) || 0;
    const speaker: string | null = pb.current_speaker ?? null;
    const lastSeq = events.length > 0 ? events[events.length - 1].event_seq : 0;
    const isOver = phase === "post_game_chat" || phase === "game_over" || Boolean(pb.outcome);

    const prev = prevRef.current;
    prevRef.current = { phase, round, speaker, lastSeq };

    // Anchor on the first live snapshot: never replay old history.
    if (!prev) {
      const histLen = Array.isArray(pb.round_history) ? pb.round_history.length : 0;
      const lastHistRound = histLen > 0 ? Number(pb.round_history[histLen - 1]?.round ?? histLen) : 0;
      announcedResolveRoundRef.current = lastHistRound;
      announcedOutcomeRef.current = isOver;
      return;
    }

    const fresh = lastSeq > prev.lastSeq ? events.filter((e) => e.event_seq > prev.lastSeq) : [];
    const incoming: DirectorBeat[] = [];
    let newRibbon: SpeakerRibbon | null = null;

    // 1. Chronological event-driven beats
    for (const ev of fresh) {
      const p = ev.payload ?? {};
      switch (ev.event_type) {
        case "tb.round_resolved": {
          const evRound = Number(p.round ?? ev.round_no ?? round) || round || 1;
          if (evRound <= announcedResolveRoundRef.current) break;
          announcedResolveRoundRef.current = evRound;

          const histEntry = Array.isArray(pb.round_history)
            ? pb.round_history.find((h: any) => Number(h?.round) === evRound)
            : null;
          const rawPairs = Array.isArray(p.pairs)
            ? p.pairs
            : Array.isArray(histEntry?.pairs)
              ? histEntry.pairs
              : [];
          const byeSeat = (p.bye_seat ?? histEntry?.bye_seat ?? null) as string | null;
          const byeDelta = Number(p.bye_delta ?? histEntry?.bye_delta ?? 0);

          const beat = buildRoundRevealBeat(evRound, rawPairs, byeSeat, byeDelta, view, seats, god, nextId);
          if (beat) incoming.push(beat);
          break;
        }
        case "tb.sudden_death": {
          const evRound = Number(p.round ?? ev.round_no ?? round) || round;
          incoming.push({
            id: nextId(),
            kind: "sudden_death",
            kicker: `第 ${evRound} 轮 · 迷雾散尽`,
            title: "终局警报 · 最后一轮",
            subtitle: String(
              p.message ?? ev.summary_text ?? "本轮为最终回合，暗牌结算后将立即按最高分判定胜负",
            ),
            icon: "siren",
            tone: "amber",
            durationMs: 3000,
            sfx: "siren",
            tts: "终局警报！本轮是最后一轮，结算后将立刻判定胜负！",
            focusSeats: [],
            round: evRound,
          });
          break;
        }
        case "tb.god_card": {
          const cid = String(p.card_id ?? p.effect_id ?? "");
          const evRound = Number(p.round ?? ev.round_no ?? round) || round;
          if (cid === "sudden_death_alarm") {
            incoming.push({
              id: nextId(),
              kind: "sudden_death",
              kicker: `第 ${evRound} 轮 · 终局警报`,
              title: "终局警报 · 最后一轮",
              subtitle: String(
                ev.summary_text ?? "本轮即为最终决胜轮，暗牌结算后将立即按最高分判定胜负",
              ),
              icon: "siren",
              tone: "amber",
              durationMs: 3000,
              sfx: "siren",
              tts: "终局警报！本轮是最后一轮，结算后将立刻判定胜负！",
              focusSeats: [],
              round: evRound,
            });
            break;
          }
          const cardTitle = String(
            p.label ?? p.card_name ?? p.name ?? GOD_CARD_ZH[cid] ?? (cid || "神谕降临"),
          );
          const cardDesc = String(
            p.hint_text ?? p.description ?? p.announcement ?? ev.summary_text ?? "牌桌规则已发生变动",
          );
          incoming.push({
            id: nextId(),
            kind: "god_card",
            kicker: "上帝介入 · 命运改写",
            title: cardTitle,
            subtitle: cardDesc,
            icon: "god_card",
            tone: "vio",
            durationMs: 2800,
            sfx: "klaxon",
            tts: `神谕降临！${cardTitle}。`,
            focusSeats: p.target_seat_id ? [String(p.target_seat_id)] : [],
            round: evRound,
          });
          break;
        }
        case "tb.match_decided":
        case "core.match_finished": {
          if (!announcedOutcomeRef.current) {
            announcedOutcomeRef.current = true;
            incoming.push(buildOutcomeBeat(view, seats, round, nextId));
          }
          break;
        }
        default:
          break;
      }
    }

    // Fallback: if round_history grew without a matching event frame, still trigger the reveal!
    const hist: any[] = Array.isArray(pb.round_history) ? pb.round_history : [];
    if (hist.length > 0) {
      const latest = hist[hist.length - 1];
      const latestRound = Number(latest?.round ?? hist.length) || 0;
      if (latestRound > announcedResolveRoundRef.current) {
        announcedResolveRoundRef.current = latestRound;
        const beat = buildRoundRevealBeat(
          latestRound,
          Array.isArray(latest?.pairs) ? latest.pairs : [],
          (latest?.bye_seat ?? null) as string | null,
          Number(latest?.bye_delta ?? 0),
          view,
          seats,
          god,
          nextId,
        );
        if (beat) incoming.push(beat);
      }
    }

    // Fallback outcome beat on phase transition into post_game_chat / game_over
    if (isOver && !announcedOutcomeRef.current && prev.phase !== "post_game_chat" && prev.phase !== "game_over") {
      announcedOutcomeRef.current = true;
      incoming.push(buildOutcomeBeat(view, seats, round, nextId));
    }

    // Subtle non-blocking ribbon when negotiation speaker shifts or choosing begins
    const phaseChanged = phase !== prev.phase || round !== prev.round;
    if (phase === "negotiate" && speaker && (speaker !== prev.speaker || (phaseChanged && incoming.length === 0))) {
      const no = seatNo(view, seats, speaker);
      const name = seatShortName(seats, speaker);
      newRibbon = {
        id: nextId(),
        seatId: speaker,
        label: `请谈判发言 · ${no > 0 ? `${no}号 ` : ""}${name}`,
        tone: "clay",
      };
    } else if (phase === "choose" && phaseChanged && prev.phase === "negotiate") {
      newRibbon = {
        id: nextId(),
        seatId: null,
        label: `第 ${round} 轮 · 全员同步暗牌`,
        detail: "全员同时锁定信任 / 背叛 / 反制",
        tone: "amber",
      };
    }

    if (newRibbon) setRibbon(newRibbon);

    if (incoming.length > 0) {
      if (pace === "off") {
        const lastSfx = [...incoming].reverse().find((b) => b.sfx)?.sfx;
        if (lastSfx) playSfx(lastSfx);
      } else {
        setQueue((cur) => trimBacklog([...cur, ...incoming]));
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, events, live, god, viewer]);

  const currentBeat = queue.length > 0 ? queue[0] : null;
  const paceMult = paceMultiplier(pace);

  // Fire SFX + Moderator TTS exactly once per dequeued beat (StrictMode-safe).
  useEffect(() => {
    if (!currentBeat || !live || pace === "off") return;
    if (lastFiredBeatIdRef.current === currentBeat.id) return;
    lastFiredBeatIdRef.current = currentBeat.id;
    if (currentBeat.sfx) playSfx(currentBeat.sfx);
    if (currentBeat.tts) {
      speakLine({ seatId: "moderator", text: currentBeat.tts, kind: "moderator" });
    }
  }, [currentBeat, live, pace]);

  // Reset pause state whenever the active beat advances.
  useEffect(() => {
    setCurtainPaused(false);
  }, [currentBeat?.id]);

  // Hold each beat for its scaled duration unless paused, then advance queue.
  useEffect(() => {
    if (!currentBeat || paceMult <= 0 || curtainPaused) return;
    const ms = Math.max(1000, Math.round(currentBeat.durationMs * paceMult));
    const timer = window.setTimeout(() => {
      setQueue((q) => (q[0]?.id === currentBeat.id ? q.slice(1) : q));
    }, ms);
    return () => window.clearTimeout(timer);
  }, [currentBeat, paceMult, curtainPaused]);

  // Auto-dismiss non-blocking speaker ribbon after 2.3s.
  useEffect(() => {
    if (!ribbon) return;
    const timer = window.setTimeout(() => {
      setRibbon((cur) => (cur?.id === ribbon.id ? null : cur));
    }, 2300);
    return () => window.clearTimeout(timer);
  }, [ribbon]);

  // Smart auto-camera spotlight seats
  const { spotlightSeats, spotlightLabel } = useMemo(() => {
    if (!view) return { spotlightSeats: [] as string[], spotlightLabel: "" };
    if (currentBeat?.focusSeats && currentBeat.focusSeats.length > 0) {
      return { spotlightSeats: currentBeat.focusSeats, spotlightLabel: currentBeat.title };
    }
    const pb = view.public_board ?? {};
    const speaker: string | null = pb.current_speaker ?? null;
    if (speaker) {
      return { spotlightSeats: [speaker], spotlightLabel: `${fmtSeat(view, seats, speaker)} 谈判中` };
    }
    const thinking = seats
      .map((s) => s.seat_id)
      .filter((sid) => presences[sid]?.state === "thinking" || hasDraft(progress[sid]));
    if (thinking.length > 0) {
      return {
        spotlightSeats: thinking,
        spotlightLabel: view.phase_label ?? pb.phase_label ?? "抉择中",
      };
    }
    return {
      spotlightSeats: [] as string[],
      spotlightLabel: view.phase_label ?? pb.phase_label ?? "",
    };
  }, [view, seats, currentBeat, presences, progress]);

  return {
    pace,
    setPace,
    paceMult,
    currentBeat,
    queueLength: queue.length,
    curtainPaused,
    toggleCurtainPause,
    skipCurrent,
    skipAll,
    ribbon,
    spotlightSeats,
    spotlightLabel,
  };
}
