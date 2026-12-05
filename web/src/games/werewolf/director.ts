// Cinematic Moderator Curtain & Pacing Director for Werewolf (werewolf).
// Stages beat-by-beat moderator announcements ("天黑请闭眼" -> "狼人请睁眼" -> role wakes -> "天亮了")
// with synchronized SFX + moderator TTS narration and smart auto-camera seat spotlighting.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SeatProgress } from "../../shell/api/matchFeed";
import type { DomainEvent, Presence, SeatInfo, ViewProjection } from "../../shell/api/types";
import { playSfx, speakLine, type SfxName } from "../../shell/ui/audio";
import { hasDraft } from "../../shell/ui/LiveDraft";
import { fmtSeat, isDead, seatNo, seatRole } from "./labels";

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

export type BeatIcon =
  | "moon"
  | "werewolf"
  | "guard"
  | "seer"
  | "witch"
  | "sun"
  | "dawn_death"
  | "sheriff"
  | "vote"
  | "hunter"
  | "idiot"
  | "trophy";

export type BeatTone = "night" | "wolf" | "guard" | "seer" | "witch" | "live" | "danger" | "warn" | "vio" | "clay";

export interface VoteTallyRow {
  targetId: string;
  votes: number;
  voters: string[];
}

export interface BeatVoteBreakdown {
  kind: string;
  rows: VoteTallyRow[];
  abstainers: string[];
  sheriffSeat: string | null;
  anonymous: boolean;
  resultId: string | null;
}

export interface ModeratorBeat {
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
  /** Optional structured ballot tally displayed right inside the curtain card. */
  voteBreakdown?: BeatVoteBreakdown;
}

export interface SpeakerRibbon {
  id: number;
  seatId: string | null;
  label: string;
  detail?: string;
  tone: "clay" | "info" | "warn" | "wolf";
}

export interface WerewolfDirectorState {
  pace: DirectorPace;
  setPace: (p: DirectorPace) => void;
  paceMult: number;
  currentBeat: ModeratorBeat | null;
  queueLength: number;
  curtainPaused: boolean;
  toggleCurtainPause: () => void;
  skipCurrent: () => void;
  skipAll: () => void;
  ribbon: SpeakerRibbon | null;
  /** Effective auto-camera spotlight seats (table halo & hero focus when manual focusSeat is null). */
  spotlightSeats: string[];
  /** Human-readable role/context label for the current spotlight. */
  spotlightLabel: string;
  /** Active night role key if currently in a night wake step (God view only). */
  activeNightRole: "werewolf" | "guard" | "seer" | "witch" | null;
  /** Seats currently awake during a night phase (God view only; empty during day or fog view). */
  awakeSeats: string[];
}

const PACE_STORAGE_KEY = "tz.ww.director.pace.v1";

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

const isWolfPhase = (phase: string) => phase === "night_wolf_discuss" || phase === "night_wolf_kill";

const isNightPhase = (phase: string) =>
  phase === "night_wolf_discuss" ||
  phase === "night_wolf_kill" ||
  phase === "night_guard" ||
  phase === "night_seer" ||
  phase === "night_witch" ||
  phase === "dawn_resolve";

const isSpeechPhase = (phase: string) =>
  phase === "day_speech" ||
  phase === "day_pk_speech" ||
  phase === "sheriff_speech" ||
  phase === "sheriff_pk_speech" ||
  phase === "last_words";

function aliveSeatsByRole(view: ViewProjection | null, seats: SeatInfo[], role: string): string[] {
  if (!view?.private_state?.all_seats) return [];
  const order: string[] = Array.isArray(view.public_board?.seat_order)
    ? view.public_board.seat_order
    : seats.map((s) => s.seat_id);
  return order.filter((sid) => {
    const info = view.private_state?.all_seats?.[sid];
    return info?.role === role && info?.alive !== false;
  });
}

function seatNumberTts(view: ViewProjection | null, seats: SeatInfo[], sid: string): string {
  const n = seatNo(view, seats, sid);
  return n > 0 ? `${n}号` : seats.find((s) => s.seat_id === sid)?.display_name ?? sid;
}

function fmtVoteNum(v: number): string {
  return Number.isInteger(v) ? String(v) : v.toFixed(1).replace(/\.0$/, "");
}

function parseVoteBreakdown(p: Record<string, any>): BeatVoteBreakdown {
  const kind = String(p.kind ?? "exile");
  const anonymous = Boolean(p.anonymous);
  const sheriffSeat = p.sheriff_seat ? String(p.sheriff_seat) : null;
  const resultId = p.result ? String(p.result) : null;
  const rawVotes = (p.votes && typeof p.votes === "object" ? p.votes : {}) as Record<string, string | null>;
  const rawTallies = (p.tallies && typeof p.tallies === "object" ? p.tallies : {}) as Record<string, number>;

  const votersByTarget = new Map<string, string[]>();
  const abstainers: string[] = [];
  for (const [voter, tgt] of Object.entries(rawVotes)) {
    if (!tgt) {
      abstainers.push(voter);
    } else {
      const list = votersByTarget.get(tgt) ?? [];
      list.push(voter);
      votersByTarget.set(tgt, list);
    }
  }

  const targetSet = new Set<string>([...Object.keys(rawTallies), ...votersByTarget.keys()]);
  const rows: VoteTallyRow[] = [];
  for (const tid of targetSet) {
    const voters = votersByTarget.get(tid) ?? [];
    const votes =
      typeof rawTallies[tid] === "number"
        ? rawTallies[tid]
        : voters.reduce((acc, v) => acc + (v === sheriffSeat ? 1.5 : 1), 0);
    if (votes > 0 || voters.length > 0) {
      rows.push({ targetId: tid, votes, voters });
    }
  }
  rows.sort((a, b) => b.votes - a.votes || a.targetId.localeCompare(b.targetId));

  return { kind, rows, abstainers, sheriffSeat, anonymous, resultId };
}

function buildNightWakeBeat(
  phase: string,
  round: number,
  view: ViewProjection,
  seats: SeatInfo[],
  god: boolean,
  nextId: () => number,
): ModeratorBeat | null {
  const kicker = `第 ${round} 夜 · 主持人播报`;
  if (isWolfPhase(phase)) {
    const wolves = god ? aliveSeatsByRole(view, seats, "werewolf") : [];
    return {
      id: nextId(),
      kind: "wake_wolf",
      kicker,
      title: "狼人请睁眼",
      subtitle: wolves.length > 1 ? "狼队密谋今晚的猎物与战术分工" : "狼人确认今晚的落刀目标",
      icon: "werewolf",
      tone: "wolf",
      durationMs: 2400,
      sfx: "step",
      tts: "狼人请睁眼，商议今晚的刀口。",
      focusSeats: wolves,
      round,
    };
  }
  if (phase === "night_guard") {
    const guards = god ? aliveSeatsByRole(view, seats, "guard") : [];
    return {
      id: nextId(),
      kind: "wake_guard",
      kicker,
      title: "守卫请睁眼",
      subtitle: "选择今夜要守护的席位（不可连守同一人）",
      icon: "guard",
      tone: "guard",
      durationMs: 2400,
      sfx: "stamp",
      tts: "守卫请睁眼，请选择今晚守护的对象。",
      focusSeats: guards,
      round,
    };
  }
  if (phase === "night_seer") {
    const seers = god ? aliveSeatsByRole(view, seats, "seer") : [];
    return {
      id: nextId(),
      kind: "wake_seer",
      kicker,
      title: "预言家请睁眼",
      subtitle: "查验一名存活玩家的阵营归属",
      icon: "seer",
      tone: "seer",
      durationMs: 2400,
      sfx: "stamp",
      tts: "预言家请睁眼，请选择要查验的玩家。",
      focusSeats: seers,
      round,
    };
  }
  if (phase === "night_witch") {
    const witches = god ? aliveSeatsByRole(view, seats, "witch") : [];
    return {
      id: nextId(),
      kind: "wake_witch",
      kicker,
      title: "女巫请睁眼",
      subtitle: "查看今夜刀口，决定是否使用解药或毒药",
      icon: "witch",
      tone: "witch",
      durationMs: 2400,
      sfx: "stamp",
      tts: "女巫请睁眼，请决定是否使用药水。",
      focusSeats: witches,
      round,
    };
  }
  return null;
}

function buildNightCloseBeat(round: number, nextId: () => number): ModeratorBeat {
  return {
    id: nextId(),
    kind: "night_close",
    kicker: `第 ${round} 夜 · 暗夜降临`,
    title: "天黑请闭眼",
    subtitle: "所有玩家闭眼，村庄沉入静谧",
    icon: "moon",
    tone: "night",
    durationMs: 2400,
    sfx: "powerDown",
    tts: `第${round}夜，天黑请闭眼。`,
    focusSeats: [],
    round,
  };
}

/** Announcements worth seeing even late; the rest (wake calls, vote calls) only matter in the moment. */
const MAJOR_BEATS = new Set([
  "wolf_result",
  "guard_result",
  "seer_result",
  "witch_result",
  "dawn_death",
  "dawn_peace",
  "vote_result",
  "wolf_explode",
  "idiot_revealed",
  "hunter_shot",
  "sheriff_elected",
  "game_outcome",
]);

/**
 * Fast seats can outrun the curtains (each holds ~2s). Once a backlog builds, keep the beat
 * on screen, every major announcement and the newest beat; drop stale minor ones so the
 * stage never shows "女巫请睁眼" while the village is already speaking.
 */
function trimBacklog(queue: ModeratorBeat[]): ModeratorBeat[] {
  if (queue.length <= 3) return queue;
  const [head, ...rest] = queue;
  const kept = rest.filter((b, i) => MAJOR_BEATS.has(b.kind) || i === rest.length - 1);
  return [head, ...kept.slice(-8)];
}

interface SnapshotCursor {
  phase: string;
  round: number;
  speaker: string | null;
  lastSeq: number;
  timeOfDay: string;
}

/**
 * Live choreography & auto-camera director for Werewolf.
 * Only queues moderator curtains when `live === true` (never spams on replay scrub or finished matches).
 */
export function useWerewolfDirector({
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
}): WerewolfDirectorState {
  const [pace, setPaceState] = useState<DirectorPace>(loadPace);
  const [queue, setQueue] = useState<ModeratorBeat[]>([]);
  const [ribbon, setRibbon] = useState<SpeakerRibbon | null>(null);
  const [curtainPaused, setCurtainPaused] = useState(false);

  const beatIdRef = useRef(0);
  const nextId = useCallback(() => {
    beatIdRef.current += 1;
    return beatIdRef.current;
  }, []);

  const prevRef = useRef<SnapshotCursor | null>(null);
  const openingPlayedRef = useRef(false);
  const lastFiredBeatIdRef = useRef<number>(0);
  const announcedNightRoundRef = useRef<number>(0);
  const announcedDawnRoundRef = useRef<number>(0);
  const announcedWakeKeyRef = useRef<string>("");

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

  // Leaving live mode or switching spectator perspective re-anchors cleanly without replaying history.
  useEffect(() => {
    setCurtainPaused(false);
    setQueue([]);
    setRibbon(null);
    prevRef.current = null;
    announcedNightRoundRef.current = 0;
    announcedDawnRoundRef.current = 0;
    announcedWakeKeyRef.current = "";
  }, [live, viewer]);

  // Detect live phase / event transitions and enqueue Moderator Curtain Beats.
  useEffect(() => {
    if (!view || !live) return;

    const pb = view.public_board ?? {};
    const ps = view.private_state ?? {};
    const phase = String(view.phase_id ?? pb.phase_id ?? "");
    const rawRound = Number(pb.round ?? view.round_no ?? 0);
    const isLobby = phase === "lobby" || pb.match_status === "lobby" || rawRound === 0;
    const round = isLobby ? 0 : rawRound || 1;
    const speaker: string | null = pb.current_speaker ?? null;
    const timeOfDay = isLobby ? "lobby" : String(pb.time_of_day ?? (isNightPhase(phase) ? "night" : "day"));
    const lastSeq = events.length > 0 ? events[events.length - 1].event_seq : 0;

    const nightRoleKey = isWolfPhase(phase)
      ? "werewolf"
      : phase === "night_guard"
        ? "guard"
        : phase === "night_seer"
          ? "seer"
          : phase === "night_witch"
            ? "witch"
            : null;

    const prev = prevRef.current;
    prevRef.current = { phase, round, speaker, lastSeq, timeOfDay };

    // First live snapshot: never replay old history, EXCEPT a brand-new Night 1 opening before any action resolved!
    if (!prev) {
      announcedNightRoundRef.current = isLobby ? 0 : round;
      announcedDawnRoundRef.current = isLobby
        ? 0
        : timeOfDay === "night" || /sheriff_/.test(phase)
          ? Math.max(0, round - 1)
          : round;
      announcedWakeKeyRef.current = !isLobby && nightRoleKey ? `${round}:${nightRoleKey}` : "";

      if (!isLobby && !openingPlayedRef.current && round === 1 && timeOfDay === "night" && isNightPhase(phase)) {
        const ni = ps.night_intentions ?? {};
        const isPristineNight1 =
          (ps.wolf_chat?.length ?? 0) === 0 &&
          (pb.day_speeches?.length ?? 0) === 0 &&
          (pb.deaths_log?.length ?? 0) === 0 &&
          !ni.wolf_target &&
          !ni.guard_target &&
          !ni.seer_check &&
          !ni.witch_action;
        if (isPristineNight1) {
          openingPlayedRef.current = true;
          const opening: ModeratorBeat[] = [buildNightCloseBeat(1, nextId)];
          const wake = buildNightWakeBeat(phase, 1, view, seats, god, nextId);
          if (wake) opening.push(wake);
          if (pace === "off") {
            playSfx("powerDown");
          } else {
            setQueue(opening);
          }
        }
      }
      return;
    }

    const fresh = lastSeq > prev.lastSeq ? events.filter((e) => e.event_seq > prev.lastSeq) : [];
    const incoming: ModeratorBeat[] = [];
    let newRibbon: SpeakerRibbon | null = null;

    // 1. Event-driven dramatic milestones (in chronological order, BEFORE subsequent night-fall transitions!)
    let pendingSheriffBreakdown: BeatVoteBreakdown | undefined;
    for (const ev of fresh) {
      const p = ev.payload ?? {};
      switch (ev.event_type) {
        case "werewolf.vote_resolved": {
          const bd = parseVoteBreakdown(p);
          const isSheriffKind = bd.kind === "sheriff" || bd.kind === "sheriff_pk";
          if (isSheriffKind && bd.resultId) {
            // Attach ballot tally directly onto the immediately following sheriff_elected curtain
            pendingSheriffBreakdown = bd;
            break;
          }
          const evRound = Number(p.round ?? ev.round_no ?? round) || round;
          const topVotes = bd.rows[0]?.votes ?? 0;
          const tiedRows = topVotes > 0 ? bd.rows.filter((r) => Math.abs(r.votes - topVotes) < 1e-6) : [];
          let title = "计票完成";
          let subtitle = "";
          let tts = "";
          let tone: BeatTone = "clay";
          let focusSeats: string[] = [];

          if (isSheriffKind) {
            if (tiedRows.length >= 2) {
              const tiedUi = tiedRows.map((r) => fmtSeat(view, seats, r.targetId)).join("、");
              const tiedTts = tiedRows.map((r) => seatNumberTts(view, seats, r.targetId)).join("、");
              title = bd.kind === "sheriff_pk" ? "警长再平 · 警徽流失" : "警长平票 · 进入 PK";
              subtitle = `${tiedUi} 同获 ${fmtVoteNum(topVotes)} 票`;
              tts = bd.kind === "sheriff_pk" ? "警长复投再次平票，本局警徽流失。" : `警长投票平票，${tiedTts}进入 PK。`;
              tone = "warn";
              focusSeats = tiedRows.map((r) => r.targetId);
            } else {
              title = "全员弃票 · 警徽流失";
              subtitle = "警下无人投票，本局无警长";
              tts = "全员弃票，警徽流失。";
              tone = "warn";
            }
          } else if (bd.resultId) {
            const exUi = fmtSeat(view, seats, bd.resultId);
            const exTts = seatNumberTts(view, seats, bd.resultId);
            const vNum = fmtVoteNum(bd.rows.find((r) => r.targetId === bd.resultId)?.votes ?? topVotes);
            title = `放逐 ${exUi}`;
            subtitle = `${bd.anonymous ? "迷雾匿票 · " : ""}以 ${vNum} 票获得最高票`;
            tts = `投票结束，${exTts}以${vNum}票被放逐。`;
            tone = "danger";
            focusSeats = [bd.resultId];
          } else if (tiedRows.length >= 2) {
            const tiedUi = tiedRows.map((r) => fmtSeat(view, seats, r.targetId)).join("、");
            const tiedTts = tiedRows.map((r) => seatNumberTts(view, seats, r.targetId)).join("、");
            const isPk = bd.kind === "exile_pk";
            title = isPk ? "再次平票 · 平安日" : "放逐平票 · 进入 PK";
            subtitle = `${tiedUi} 票数持平（各 ${fmtVoteNum(topVotes)} 票）`;
            tts = isPk
              ? "PK 投票再次平票，今天是平安日。"
              : `放逐投票平票，${tiedTts}票数持平，进入 PK 发言。`;
            tone = "warn";
            focusSeats = tiedRows.map((r) => r.targetId);
          } else {
            title = "全员弃票 · 平安日";
            subtitle = "今日无人得票，即将入夜";
            tts = "全员弃票，今天是平安日。";
            tone = "live";
          }

          incoming.push({
            id: nextId(),
            kind: "vote_result",
            kicker: `第 ${evRound} 天 · ${isSheriffKind ? "警长计票" : bd.kind === "exile_pk" ? "PK 计票结果" : "放逐计票结果"}`,
            title,
            subtitle,
            icon: isSheriffKind ? "sheriff" : "vote",
            tone,
            durationMs: 4600,
            sfx: bd.resultId ? "whoosh" : "stamp",
            tts,
            focusSeats,
            round: evRound,
            voteBreakdown: bd,
          });
          break;
        }
        case "werewolf.wolf_exploded": {
          const sid = String(p.seat_id ?? ev.actor_seat_id ?? "");
          const who = fmtSeat(view, seats, sid);
          const whoTts = seatNumberTts(view, seats, sid);
          incoming.push({
            id: nextId(),
            kind: "wolf_explode",
            kicker: `第 ${ev.round_no || round} 天 · 突发事件`,
            title: "狼人自爆",
            subtitle: `${who} 翻牌自爆，今日发言中止，直接入夜`,
            icon: "werewolf",
            tone: "danger",
            durationMs: 2500,
            sfx: "siren",
            tts: `${whoTts}狼人自爆，直接进入黑夜。`,
            focusSeats: sid ? [sid] : [],
            round: ev.round_no || round,
          });
          break;
        }
        case "werewolf.idiot_revealed": {
          const sid = String(p.seat_id ?? ev.actor_seat_id ?? "");
          const who = fmtSeat(view, seats, sid);
          const whoTts = seatNumberTts(view, seats, sid);
          incoming.push({
            id: nextId(),
            kind: "idiot_revealed",
            kicker: `第 ${ev.round_no || round} 天 · 身份翻牌`,
            title: "白痴翻牌免死",
            subtitle: `${who} 亮出白痴底牌免于放逐，后续失去投票权`,
            icon: "idiot",
            tone: "vio",
            durationMs: 2400,
            sfx: "chord",
            tts: `${whoTts}翻牌亮明白痴身份，免于放逐。`,
            focusSeats: sid ? [sid] : [],
            round: ev.round_no || round,
          });
          break;
        }
        case "werewolf.hunter_shot": {
          const sid = String(p.seat_id ?? ev.actor_seat_id ?? "");
          const tgt = p.target ? String(p.target) : null;
          if (tgt) {
            const hunterLabel = fmtSeat(view, seats, sid);
            const targetLabel = fmtSeat(view, seats, tgt);
            const hunterTts = seatNumberTts(view, seats, sid);
            const targetTts = seatNumberTts(view, seats, tgt);
            incoming.push({
              id: nextId(),
              kind: "hunter_shot",
              kicker: `第 ${ev.round_no || round} 天 · 猎人技能`,
              title: "猎人开枪带走",
              subtitle: `${hunterLabel} 扣动扳机，带走 ${targetLabel}`,
              icon: "hunter",
              tone: "warn",
              durationMs: 2500,
              sfx: "slash",
              tts: `${hunterTts}猎人开枪，带走了${targetTts}。`,
              focusSeats: [sid, tgt].filter(Boolean),
              round: ev.round_no || round,
            });
          } else if (sid) {
            newRibbon = {
              id: nextId(),
              seatId: sid,
              label: `${fmtSeat(view, seats, sid)} 选择压枪`,
              tone: "warn",
            };
          }
          break;
        }
        case "werewolf.sheriff_elected": {
          const winner = p.sheriff_seat ?? p.winner;
          const sheriffBd = pendingSheriffBreakdown;
          pendingSheriffBreakdown = undefined;
          if (winner) {
            const wSid = String(winner);
            const wLabel = fmtSeat(view, seats, wSid);
            const wTts = seatNumberTts(view, seats, wSid);
            incoming.push({
              id: nextId(),
              kind: "sheriff_elected",
              kicker: "警长竞选结果",
              title: "警长诞生",
              subtitle: `${wLabel} 当选警长（1.5 票权重 · 末置归票位）`,
              icon: "sheriff",
              tone: "warn",
              durationMs: sheriffBd ? 3800 : 2400,
              sfx: "stamp",
              tts: `${wTts}当选警长。`,
              focusSeats: [wSid],
              round: ev.round_no || round,
              voteBreakdown: sheriffBd,
            });
          }
          break;
        }
        case "werewolf.wolf_kill_locked": {
          if (!god) break;
          const evRound = Number(p.round ?? ev.round_no ?? round) || round;
          const tgt = p.target ? String(p.target) : null;
          const tgtUi = tgt ? fmtSeat(view, seats, tgt) : "";
          const tgtTts = tgt ? seatNumberTts(view, seats, tgt) : "";
          incoming.push({
            id: nextId(),
            kind: "wolf_result",
            kicker: `第 ${evRound} 夜 · 上帝视角`,
            title: tgt ? `狼刀锁定 ${tgtUi}` : "狼队今夜空刀",
            subtitle: tgt ? `狼人阵营决定今夜袭击 ${tgtUi}` : "狼队商议后决定今夜不落刀",
            icon: "werewolf",
            tone: "wolf",
            durationMs: 2400,
            sfx: "slash",
            tts: tgt ? `狼人锁定今晚袭击${tgtTts}。` : "狼人今晚选择空刀。",
            focusSeats: tgt ? [tgt] : [],
            round: evRound,
          });
          break;
        }
        case "werewolf.guard_protected": {
          if (!god) break;
          const evRound = Number(p.round ?? ev.round_no ?? round) || round;
          const gSid = String(ev.actor_seat_id ?? "");
          const gUi = fmtSeat(view, seats, gSid);
          const tgt = p.target ? String(p.target) : null;
          const tgtUi = tgt ? fmtSeat(view, seats, tgt) : "";
          const tgtTts = tgt ? seatNumberTts(view, seats, tgt) : "";
          incoming.push({
            id: nextId(),
            kind: "guard_result",
            kicker: `第 ${evRound} 夜 · 守卫行动`,
            title: tgt ? `守卫守护 ${tgtUi}` : "守卫今夜空守",
            subtitle: tgt ? `${gUi} 举盾守护了 ${tgtUi}` : `${gUi} 选择今夜不守护任何人`,
            icon: "guard",
            tone: "guard",
            durationMs: 2600,
            sfx: "stamp",
            tts: tgt ? `守卫今晚守护了${tgtTts}。` : "守卫今晚选择空守。",
            focusSeats: [gSid, tgt].filter(Boolean) as string[],
            round: evRound,
          });
          break;
        }
        case "werewolf.seer_result": {
          if (!god) break;
          const evRound = Number(p.round ?? ev.round_no ?? round) || round;
          const sSid = String(ev.actor_seat_id ?? "");
          const sUi = fmtSeat(view, seats, sSid);
          const tgt = p.target ? String(p.target) : "";
          const tgtUi = fmtSeat(view, seats, tgt);
          const tgtTts = seatNumberTts(view, seats, tgt);
          const isWolf = p.result === "werewolf";
          incoming.push({
            id: nextId(),
            kind: "seer_result",
            kicker: `第 ${evRound} 夜 · 预言家查验`,
            title: `查验 ${tgtUi} · ${isWolf ? "查杀（狼人）" : "金水（好人）"}`,
            subtitle: `${sUi} 查验了 ${tgtUi}，结果为${isWolf ? "狼人阵营（查杀）" : "好人阵营（金水）"}`,
            icon: "seer",
            tone: isWolf ? "danger" : "seer",
            durationMs: 3200,
            sfx: isWolf ? "siren" : "chord",
            tts: `预言家查验了${tgtTts}，结果是${isWolf ? "查杀，狼人" : "金水，好人"}。`,
            focusSeats: [sSid, tgt].filter(Boolean),
            round: evRound,
          });
          break;
        }
        case "werewolf.witch_acted": {
          if (!god) break;
          const evRound = Number(p.round ?? ev.round_no ?? round) || round;
          const wSid = String(ev.actor_seat_id ?? "");
          const wUi = fmtSeat(view, seats, wSid);
          const wAct = String(p.action ?? "pass");
          const tgt = p.target ? String(p.target) : null;
          const tgtUi = tgt ? fmtSeat(view, seats, tgt) : "";
          const tgtTts = tgt ? seatNumberTts(view, seats, tgt) : "";
          let title = "女巫今夜未用药";
          let subtitle = `${wUi} 选择保留药水不使用`;
          let tts = "女巫今夜选择不使用药水。";
          let tone: BeatTone = "witch";
          let sfx: SfxName = "step";
          if (wAct === "save" && tgt) {
            title = `女巫解药救下 ${tgtUi}`;
            subtitle = `${wUi} 使用解药救活了今晚被刀的 ${tgtUi}（银水）`;
            tts = `女巫使用解药，救活了${tgtTts}。`;
            tone = "live";
            sfx = "chord";
          } else if (wAct === "poison" && tgt) {
            title = `女巫毒药毒杀 ${tgtUi}`;
            subtitle = `${wUi} 对 ${tgtUi} 洒下了致命毒药`;
            tts = `女巫使用毒药，毒杀了${tgtTts}。`;
            tone = "danger";
            sfx = "slash";
          }
          incoming.push({
            id: nextId(),
            kind: "witch_result",
            kicker: `第 ${evRound} 夜 · 女巫用药`,
            title,
            subtitle,
            icon: "witch",
            tone,
            durationMs: 3200,
            sfx,
            tts,
            focusSeats: [wSid, tgt].filter(Boolean) as string[],
            round: evRound,
          });
          break;
        }
        case "werewolf.dawn_announced": {
          const evRound = Number(p.round ?? ev.round_no ?? round) || round;
          if (evRound > announcedDawnRoundRef.current) {
            announcedDawnRoundRef.current = evRound;
            const rawDeaths: unknown = p.dead_seats ?? p.deaths ?? p.night_deaths ?? [];
            const deaths = Array.isArray(rawDeaths) ? rawDeaths.map((d) => String(d)).filter(Boolean) : [];
            if (deaths.length === 0) {
              incoming.push({
                id: nextId(),
                kind: "dawn_peace",
                kicker: `第 ${evRound} 天 · 黎明破晓`,
                title: "天亮了 · 昨晚是平安夜",
                subtitle: "晨光拂过村庄，昨夜无人倒牌",
                icon: "sun",
                tone: "live",
                durationMs: 2800,
                sfx: "chord",
                tts: "天亮了，昨晚是平安夜。",
                focusSeats: [],
                round: evRound,
              });
            } else {
              const seatListUi = deaths.map((sid) => fmtSeat(view, seats, sid)).join("、");
              const seatListTts = deaths.map((sid) => seatNumberTts(view, seats, sid)).join("、");
              incoming.push({
                id: nextId(),
                kind: "dawn_death",
                kicker: `第 ${evRound} 天 · 黎明死讯`,
                title: `天亮了 · 昨晚倒牌 ${deaths.map((sid) => seatNumberTts(view, seats, sid)).join("、")}`,
                subtitle: `${seatListUi} 倒在了昨夜之中`,
                icon: "dawn_death",
                tone: "danger",
                durationMs: 3200,
                sfx: "slash",
                tts: `天亮了，昨晚倒牌的是${seatListTts}。`,
                focusSeats: deaths,
                round: evRound,
              });
            }
          }
          break;
        }
        case "werewolf.night_started": {
          const evRound = Number(p.round ?? ev.round_no ?? round) || 1;
          if (evRound > announcedNightRoundRef.current) {
            announcedNightRoundRef.current = evRound;
            incoming.push(buildNightCloseBeat(evRound, nextId));
          }
          break;
        }
        default:
          break;
      }
    }

    // 2. Phase transition beats (guarded against split event.appended vs turn.opened WS frames)
    const phaseChanged = !isLobby && (phase !== prev.phase || round !== prev.round);

    if (phaseChanged) {
      const enteredNight =
        timeOfDay === "night" &&
        isNightPhase(phase) &&
        (prev.timeOfDay !== "night" || round > prev.round || !isNightPhase(prev.phase));

      if (enteredNight && round > announcedNightRoundRef.current) {
        announcedNightRoundRef.current = round;
        incoming.push(buildNightCloseBeat(round, nextId));
      }

      if (isNightPhase(phase)) {
        if (nightRoleKey) {
          const wakeKey = `${round}:${nightRoleKey}`;
          if (announcedWakeKeyRef.current !== wakeKey) {
            announcedWakeKeyRef.current = wakeKey;
            const wake = buildNightWakeBeat(phase, round, view, seats, god, nextId);
            if (wake) incoming.push(wake);
          } else if (phase === "night_wolf_kill" && prev.phase === "night_wolf_discuss") {
            // Wolves are already awake; show a quiet non-blocking ribbon for knife lock.
            newRibbon = {
              id: nextId(),
              seatId: null,
              label: "狼队进入落刀表决",
              detail: "多数决锁定今晚袭击目标",
              tone: "wolf",
            };
          }
        }
      } else {
        // Daytime & post-game phase transitions
        if (phase === "sheriff_signup") {
          incoming.push({
            id: nextId(),
            kind: "sheriff_signup",
            kicker: `第 ${round} 天 · 警徽争夺`,
            title: "警长竞选开始",
            subtitle: "有意竞选警长的玩家请举手上警，警下保留投票权",
            icon: "sheriff",
            tone: "warn",
            durationMs: 2100,
            sfx: "siren",
            tts: "警长竞选开始，请想要上警的玩家举手报名。",
            focusSeats: [],
            round,
          });
        } else if (phase === "day_vote" || phase === "day_pk_vote") {
          const isPk = phase === "day_pk_vote";
          const pkSeats: string[] = Array.isArray(pb.pk_candidates) ? pb.pk_candidates : [];
          incoming.push({
            id: nextId(),
            kind: isPk ? "day_pk_vote" : "day_vote",
            kicker: `第 ${round} 天 · 公开裁决`,
            title: isPk ? "PK 放逐投票" : "放逐投票",
            subtitle:
              isPk && pkSeats.length > 0
                ? `平票加赛：${pkSeats.map((sid) => fmtSeat(view, seats, sid)).join(" vs ")}`
                : "发言结束，请所有拥有投票权的玩家投出放逐票",
            icon: "vote",
            tone: "clay",
            durationMs: 2000,
            sfx: "stamp",
            tts: isPk ? "平票答辩结束，现在开始 PK 放逐投票。" : "发言结束，现在开始放逐投票。",
            focusSeats: isPk ? pkSeats : [],
            round,
          });
        } else if (phase === "hunter_shoot") {
          const hSid = speaker ?? pb.current_speaker ?? null;
          incoming.push({
            id: nextId(),
            kind: "hunter_wake",
            kicker: `第 ${round} 天 · 技能触发`,
            title: "猎人发动技能",
            subtitle: hSid ? `请 ${fmtSeat(view, seats, hSid)} 决定是否开枪带走一人` : "猎人出局，决定是否扣动扳机",
            icon: "hunter",
            tone: "warn",
            durationMs: 2100,
            sfx: "klaxon",
            tts: "猎人发动技能，请决定是否开枪。",
            focusSeats: hSid ? [hSid] : [],
            round,
          });
        } else if (
          prev.timeOfDay === "night" &&
          timeOfDay === "day" &&
          phase !== "sheriff_signup" &&
          round > announcedDawnRoundRef.current
        ) {
          announcedDawnRoundRef.current = round;
          incoming.push({
            id: nextId(),
            kind: "dawn_generic",
            kicker: `第 ${round} 天 · 晨光初现`,
            title: "天亮了",
            subtitle: "黑夜散去，圆桌议事即将开始",
            icon: "sun",
            tone: "live",
            durationMs: 1800,
            sfx: "chord",
            tts: "天亮了，请睁眼。",
            focusSeats: [],
            round,
          });
        } else if (phase === "post_game_chat" && prev.phase !== "post_game_chat") {
          const reason = String(pb.outcome?.reason ?? "胜负已分，全场底牌揭晓");
          incoming.push({
            id: nextId(),
            kind: "game_outcome",
            kicker: "终局揭晓 · 茶话会开启",
            title: pb.outcome?.winner_factions?.includes("werewolf")
              ? "狼人阵营获胜"
              : pb.outcome?.winner_factions?.includes("villager")
                ? "好人阵营获胜"
                : "本局终章",
            subtitle: reason,
            icon: "trophy",
            tone: pb.outcome?.winner_factions?.includes("werewolf") ? "danger" : "clay",
            durationMs: 2500,
            sfx: "chord",
            tts: `游戏结束，${reason}`,
            focusSeats: Array.isArray(pb.outcome?.winner_seats) ? pb.outcome.winner_seats : [],
            round,
          });
        }
      }
    }

    // 3. Subtle non-blocking Speaker Ribbon when daytime speaker changes (never blocks speech flow!)
    if (isSpeechPhase(phase) && speaker && (speaker !== prev.speaker || (phaseChanged && incoming.length === 0))) {
      const no = seatNo(view, seats, speaker);
      const seatName = seats.find((s) => s.seat_id === speaker)?.display_name ?? speaker;
      const prefix =
        phase === "last_words"
          ? "请发表遗言"
          : phase === "sheriff_speech" || phase === "sheriff_pk_speech"
            ? "请上警发言"
            : phase === "day_pk_speech"
              ? "请 PK 答辩"
              : "请发言";
      newRibbon = {
        id: nextId(),
        seatId: speaker,
        label: `${prefix} · ${no > 0 ? `${no}号 ` : ""}${seatName}`,
        tone: phase === "last_words" ? "warn" : /sheriff/.test(phase) ? "info" : "clay",
      };
    }

    if (newRibbon) {
      setRibbon(newRibbon);
    }

    if (incoming.length > 0) {
      if (pace === "off") {
        // Still fire the last essential SFX so audio stays responsive when skipping curtains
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

  // Hold each beat for its scaled duration (paused cleanly when curtainPaused is true), then advance queue.
  useEffect(() => {
    if (!currentBeat || paceMult <= 0 || curtainPaused) return;
    const ms = Math.max(900, Math.round(currentBeat.durationMs * paceMult));
    const timer = window.setTimeout(() => {
      setQueue((q) => (q[0]?.id === currentBeat.id ? q.slice(1) : q));
    }, ms);
    return () => window.clearTimeout(timer);
  }, [currentBeat, paceMult, curtainPaused]);

  // Auto-dismiss subtle speaker ribbon after 2.4s.
  useEffect(() => {
    if (!ribbon) return;
    const timer = window.setTimeout(() => {
      setRibbon((cur) => (cur?.id === ribbon.id ? null : cur));
    }, 2400);
    return () => window.clearTimeout(timer);
  }, [ribbon]);

  // Compute smart Auto-Camera Spotlight & Night Awake Seats.
  const { spotlightSeats, spotlightLabel, activeNightRole, awakeSeats } = useMemo(() => {
    const empty = {
      spotlightSeats: [] as string[],
      spotlightLabel: "",
      activeNightRole: null as WerewolfDirectorState["activeNightRole"],
      awakeSeats: [] as string[],
    };
    if (!view) return empty;

    const pb = view.public_board ?? {};
    const phase = String(view.phase_id ?? pb.phase_id ?? "");
    const night = pb.time_of_day === "night" || isNightPhase(phase);

    // Determine awake night seats (strictly God view or self in fog view!)
    let awake: string[] = [];
    let nightRole: WerewolfDirectorState["activeNightRole"] = null;
    if (night) {
      if (isWolfPhase(phase)) nightRole = "werewolf";
      else if (phase === "night_guard") nightRole = "guard";
      else if (phase === "night_seer") nightRole = "seer";
      else if (phase === "night_witch") nightRole = "witch";

      if (god && nightRole) {
        awake = aliveSeatsByRole(view, seats, nightRole);
      } else if (!god && view.viewer !== "god" && nightRole && seatRole(view, view.viewer) === nightRole && !isDead(view, view.viewer)) {
        awake = [view.viewer];
      }
    }

    // During a Moderator Curtain Beat with explicit target seats, lock the camera right onto them!
    if (currentBeat && currentBeat.focusSeats && currentBeat.focusSeats.length > 0) {
      return {
        spotlightSeats: currentBeat.focusSeats,
        spotlightLabel: currentBeat.title,
        activeNightRole: nightRole,
        awakeSeats: awake,
      };
    }

    if (night) {
      const activeThinking = awake.filter((sid) => presences[sid]?.state === "thinking" || hasDraft(progress[sid]));
      const roleTitle =
        nightRole === "werewolf"
          ? "狼人阵营"
          : nightRole === "guard"
            ? "守卫"
            : nightRole === "seer"
              ? "预言家"
              : nightRole === "witch"
                ? "女巫"
                : "暗夜潜行";
      return {
        spotlightSeats: activeThinking.length > 0 ? activeThinking : awake,
        spotlightLabel: awake.length > 0 ? `${roleTitle} · 睁眼行动` : "暗夜降临",
        activeNightRole: nightRole,
        awakeSeats: awake,
      };
    }

    // Daytime / Post-game spotlight
    const curSpeaker: string | null = pb.current_speaker ?? null;
    if (curSpeaker) {
      return {
        spotlightSeats: [curSpeaker],
        spotlightLabel: `${fmtSeat(view, seats, curSpeaker)} 发言中`,
        activeNightRole: null,
        awakeSeats: [],
      };
    }

    const pk: string[] = Array.isArray(pb.pk_candidates) ? pb.pk_candidates : [];
    if (pk.length > 0) {
      return {
        spotlightSeats: pk,
        spotlightLabel: "PK 候选席位",
        activeNightRole: null,
        awakeSeats: [],
      };
    }

    if (phase === "sheriff_vote" && Array.isArray(pb.sheriff_candidates) && pb.sheriff_candidates.length > 0) {
      return {
        spotlightSeats: pb.sheriff_candidates,
        spotlightLabel: "警上候选人",
        activeNightRole: null,
        awakeSeats: [],
      };
    }

    const thinking = seats
      .map((s) => s.seat_id)
      .filter((sid) => !isDead(view, sid) && (presences[sid]?.state === "thinking" || hasDraft(progress[sid])));
    if (thinking.length > 0) {
      return {
        spotlightSeats: thinking,
        spotlightLabel: view.phase_label ?? pb.phase_label ?? "思考中",
        activeNightRole: null,
        awakeSeats: [],
      };
    }

    return {
      spotlightSeats: [],
      spotlightLabel: view.phase_label ?? pb.phase_label ?? "",
      activeNightRole: null,
      awakeSeats: [],
    };
  }, [view, seats, god, currentBeat, presences, progress]);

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
    activeNightRole,
    awakeSeats,
  };
}
