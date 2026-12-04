// Turn director: when a simultaneous action round resolves while watching live, the backend
// applies whispers, ambushes, movement, tasks and the meeting call in one instant. Instead of
// snapping, hold the previous board and replay the batch in up to 4 short beats.
import { useEffect, useRef, useState } from "react";
import type { DomainEvent, ViewProjection } from "../../shell/api/types";
import { playSfx } from "../../shell/ui/audio";

export type Speed = "1x" | "2x" | "off";

export interface Kill {
  killer: string;
  victim: string;
  room: string;
  cause: string;
}
export interface Move {
  sid: string;
  from: string;
  to: string;
  mode: string;
}
export interface Bubble {
  sid: string;
  text: string;
  secret?: boolean;
}
export interface ActBadge {
  sid: string;
  label: string;
  tone: "live" | "muted" | "info";
}
export interface Alarm {
  trigger: string;
  caller: string | null;
  victim: string | null;
  room: string | null;
}

export interface Show {
  id: number;
  beat: 1 | 2 | 3 | 4;
  from: ViewProjection;
  to: ViewProjection;
  /** the board after this round's moves (what the map shows from beat 2 on) */
  mid: ViewProjection;
  round: number;
  kills: Kill[];
  bubbles: Bubble[];
  moves: Move[];
  acts: ActBadge[];
  sabotage: string | null;
  fixed: string | null;
  alarm: Alarm | null;
  over: string | null;
  /** 1 at 1x, 2 at 2x */
  rate: number;
  /** beat -> duration in ms at 1x (0 = skipped) */
  plan: Record<1 | 2 | 3 | 4, number>;
}

export const BEAT_LABEL: Record<1 | 2 | 3 | 4, string> = {
  1: "低语与伏击",
  2: "移动",
  3: "房间行动",
  4: "警报",
};

const SPEED_KEY = "tz.si.director";
function loadSpeed(): Speed {
  try {
    const v = localStorage.getItem(SPEED_KEY);
    if (v === "1x" || v === "2x" || v === "off") return v;
  } catch {
    /* ignore */
  }
  return "1x";
}

/** an action round just resolved: action_phase → next round, a meeting, the after-party or the end */
function isResolution(a: ViewProjection, b: ViewProjection) {
  if (a.phase_id !== "action_phase") return false;
  const ra = a.public_board?.action_round ?? 0;
  const rb = b.public_board?.action_round ?? 0;
  return rb > ra || b.phase_id !== "action_phase";
}

function buildShow(from: ViewProjection, to: ViewProjection, batch: DomainEvent[]): Omit<Show, "id" | "beat" | "rate"> | null {
  const kills: Kill[] = [];
  const bubbles: Bubble[] = [];
  const moves: Move[] = [];
  const acts: ActBadge[] = [];
  let sabotage: string | null = null;
  let fixed: string | null = null;
  let alarm: Alarm | null = null;
  let over: string | null = null;
  for (const e of batch) {
    const p = e.payload ?? {};
    switch (e.event_type) {
      case "game.player_killed":
        kills.push({ killer: p.killer_seat_id, victim: p.victim_seat_id, room: p.room, cause: p.cause ?? "killed" });
        break;
      case "game.whisper":
        if (p.from_seat_id && p.text) bubbles.push({ sid: p.from_seat_id, text: p.text });
        break;
      case "game.impostor_chat":
        if (p.from_seat_id && p.text) bubbles.push({ sid: p.from_seat_id, text: p.text, secret: true });
        break;
      case "game.player_moved":
        if (p.seat_id && p.from_room && p.to_room && p.from_room !== p.to_room) moves.push({ sid: p.seat_id, from: p.from_room, to: p.to_room, mode: p.move_mode ?? p.mode ?? "walk" });
        break;
      case "game.task_completed_private":
        if (e.actor_seat_id && !acts.some((a) => a.sid === e.actor_seat_id && a.label === "任务 +1")) acts.push({ sid: e.actor_seat_id, label: "任务 +1", tone: "live" });
        break;
      case "game.fake_task":
        if (p.seat_id) acts.push({ sid: p.seat_id, label: "假任务", tone: "muted" });
        break;
      case "game.sabotage_fixed":
        fixed = p.sabotage_type ?? "lights_out";
        if (e.actor_seat_id) acts.push({ sid: e.actor_seat_id, label: p.sabotage_type === "reactor_meltdown" ? "稳压修复" : "电力修复", tone: "info" });
        break;
      case "game.sabotage_triggered":
        sabotage = p.sabotage_type ?? null;
        break;
      case "game.meeting_started":
        alarm = { trigger: p.trigger_type ?? "", caller: p.caller_seat_id ?? null, victim: p.body_victim_seat_id ?? null, room: p.body_room ?? null };
        break;
      case "game.game_over":
      case "game.after_party_started":
        over = p.reason ?? "胜负已分";
        break;
    }
  }
  // god views also carry last-round trails: use them if move events were filtered out
  if (!moves.length) {
    for (const t of to.private_state?.move_trails_last_round ?? []) {
      if (t.seat_id && t.from_room !== t.to_room) moves.push({ sid: t.seat_id, from: t.from_room, to: t.to_room, mode: t.move_mode ?? t.mode ?? "walk" });
    }
  }
  if (!kills.length && !bubbles.length && !moves.length && !acts.length && !sabotage && !fixed && !alarm && !over) return null;
  const mid = boardAfterMoves(from, to, moves, kills);
  const plan = {
    1: kills.length ? 1100 : bubbles.length ? 900 : 0,
    2: moves.length ? 1400 : 300,
    3: acts.length || sabotage || fixed ? 900 : 0,
    4: alarm || over ? 1100 : 0,
  } as Record<1 | 2 | 3 | 4, number>;
  return { from, to, mid, round: from.public_board?.action_round ?? 0, kills, bubbles, moves, acts, sabotage, fixed, alarm, over, plan };
}

/**
 * The board right after this round's moves. When the round ends in a meeting the resolved
 * view has already gathered everyone in the meeting room, so rebuild positions from the
 * moves themselves: each seat where it actually walked to, the round's victims as bodies.
 */
function boardAfterMoves(from: ViewProjection, to: ViewProjection, moves: Move[], kills: Kill[]): ViewProjection {
  if (to.phase_id === "action_phase") return to;
  const fromSeats: Record<string, any> = from.private_state?.all_seats ?? {};
  const toSeats: Record<string, any> = to.private_state?.all_seats ?? {};
  const seats: Record<string, any> = {};
  for (const [sid, s] of Object.entries(fromSeats)) {
    const mv = moves.find((m) => m.sid === sid);
    const died = kills.some((k) => k.victim === sid);
    seats[sid] = { ...s, ...(toSeats[sid] ?? {}), room: mv ? mv.to : s.room, alive: s.alive && !died };
  }
  const bodies = [...(from.private_state?.all_bodies ?? [])];
  for (const k of kills) if (!bodies.some((b: any) => b.victim_seat_id === k.victim)) bodies.push({ victim_seat_id: k.victim, room: k.room, reported: false });
  return {
    ...to,
    phase_id: from.phase_id,
    phase_label: from.phase_label,
    public_board: { ...to.public_board, meeting_public: null },
    private_state: { ...to.private_state, all_seats: seats, all_bodies: bodies },
  };
}

function beatSounds(s: Show, beat: 1 | 2 | 3 | 4) {
  if (beat === 1) {
    if (s.kills.length) playSfx("slash");
    else if (s.bubbles.length) playSfx("stamp");
  } else if (beat === 2) {
    if (s.moves.length) playSfx("step");
  } else if (beat === 3) {
    if (s.sabotage === "lights_out") playSfx("powerDown");
    else if (s.sabotage === "reactor_meltdown") playSfx("klaxon");
    else if (s.fixed || s.acts.length) playSfx("stamp");
  } else if (beat === 4) {
    if (s.alarm) playSfx("siren");
    else if (s.over) playSfx("chord");
  }
}

function nextBeat(s: Show, after: number): 1 | 2 | 3 | 4 | null {
  for (let b = after + 1; b <= 4; b++) if (s.plan[b as 1 | 2 | 3 | 4] > 0) return b as 1 | 2 | 3 | 4;
  return null;
}

/**
 * Feed it the live view and events. Returns the show currently playing (or null) — while it
 * plays, render `show.from` for layout and the map's pre-move state, `show.to` from beat 2 on.
 */
export function useTurnDirector(view: ViewProjection | null, events: DomainEvent[], live: boolean, god: boolean) {
  const [speed, setSpeedState] = useState<Speed>(loadSpeed);
  const [show, setShow] = useState<Show | null>(null);
  const prev = useRef<{ view: ViewProjection; seq: number } | null>(null);
  const ids = useRef(0);

  const setSpeed = (v: Speed) => {
    setSpeedState(v);
    try {
      localStorage.setItem(SPEED_KEY, v);
    } catch {
      /* ignore */
    }
    if (v === "off") setShow(null);
  };

  useEffect(() => {
    if (!view) return;
    const seq = events.length ? events[events.length - 1].event_seq : 0;
    const p = prev.current;
    prev.current = { view, seq };
    if (!p || !live || !god || p.view === view || !isResolution(p.view, view)) return;
    const built = buildShow(
      p.view,
      view,
      events.filter((e) => e.event_seq > p.seq && e.event_seq <= seq),
    );
    if (!built) return;
    const s: Show = { ...built, id: ++ids.current, beat: 1, rate: speed === "2x" ? 2 : 1 };
    if (speed === "off") {
      // no choreography: the essential cues, all at once
      if (s.kills.length) playSfx("slash");
      if (s.sabotage === "lights_out") playSfx("powerDown");
      if (s.sabotage === "reactor_meltdown") playSfx("klaxon");
      if (s.alarm) playSfx("siren");
      else if (s.over) playSfx("chord");
      return;
    }
    const first = nextBeat(s, 0);
    if (!first) return;
    s.beat = first;
    beatSounds(s, first);
    setShow(s);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view]);

  // advance beats
  useEffect(() => {
    if (!show) return;
    const t = setTimeout(() => {
      const nb = nextBeat(show, show.beat);
      if (!nb) {
        setShow(null);
        return;
      }
      beatSounds(show, nb);
      setShow({ ...show, beat: nb });
    }, show.plan[show.beat] / show.rate);
    return () => clearTimeout(t);
  }, [show]);

  // leaving live (replay scrub / other viewer) cancels the show
  useEffect(() => {
    if (!live || !god) setShow(null);
  }, [live, god]);

  return { show, speed, setSpeed, skip: () => setShow(null) };
}
