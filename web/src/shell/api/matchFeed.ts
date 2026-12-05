import { useEffect, useReducer, useRef } from "react";
import { ApiError, api, wsUrl } from "./client";
import { humanizeDeep, seatNamesFrom, type SeatNames } from "./seatText";
import type {
  ActionSpec,
  Bookmark,
  CostTotals,
  DomainEvent,
  MatchSummary,
  MentalModel,
  Presence,
  QueuedIntervention,
  SeatStats,
  Thought,
  TurnPacket,
  ViewProjection,
  WsFrame,
} from "./types";

export type ConnState = "connecting" | "live" | "reconnecting" | "auth_failed" | "not_found" | "closed";

export interface TurnInfo {
  round_no: number;
  phase_id: string;
  phase_label: string;
  turn_seq: number;
  expected_seats: string[];
  mode: string;
  deadline_at: string | null;
  opened_at_ms: number;
}

/** live streaming telemetry for a seat that is thinking (god only) */
export interface SeatProgress {
  stage: string;
  elapsed_sec: number;
  stream_chars: number;
  estimated_tps: number | null;
  /** latest slice of the visible draft, e.g. "[发言草稿] …" */
  preview_text?: string | null;
  /** latest ~220 chars of chain-of-thought while stage === "reasoning" */
  reasoning_preview?: string | null;
  /** client clock when this frame arrived (lets the UI keep ticking between frames) */
  at_ms: number;
}

export interface FeedState {
  conn: ConnState;
  match: MatchSummary | null;
  view: ViewProjection | null;
  events: DomainEvent[];
  thoughts: Thought[];
  mentalModels: Record<string, MentalModel>;
  pendingActions: Record<string, { action_type: string; payload: Record<string, unknown> } | null>;
  presences: Record<string, Presence>;
  progress: Record<string, SeatProgress>;
  bookmarks: Bookmark[];
  queued: QueuedIntervention[];
  costTotals: CostTotals | null;
  seatStats: Record<string, SeatStats>;
  turn: TurnInfo | null;
  submitted: string[];
  lastSeq: number;
  // seat-only
  turnPacket: TurnPacket | null;
  legalActions: ActionSpec[];
  turnToken: string | null;
  isMyTurn: boolean;
  lastFrameAt: number;
}

const initial: FeedState = {
  conn: "connecting",
  match: null,
  view: null,
  events: [],
  thoughts: [],
  mentalModels: {},
  pendingActions: {},
  presences: {},
  progress: {},
  bookmarks: [],
  queued: [],
  costTotals: null,
  seatStats: {},
  turn: null,
  submitted: [],
  lastSeq: 0,
  turnPacket: null,
  legalActions: [],
  turnToken: null,
  isMyTurn: false,
  lastFrameAt: 0,
};

type Action =
  | { t: "frame"; f: WsFrame }
  | { t: "conn"; c: ConnState }
  | { t: "reset" }
  | { t: "submittedLocally" }
  | { t: "hydrateTurnPacket"; tp: TurnPacket };

function mergeEvents(prev: DomainEvent[], incoming: DomainEvent[]): DomainEvent[] {
  if (!incoming.length) return prev;
  const last = prev.length ? prev[prev.length - 1].event_seq : 0;
  const fresh = incoming.filter((e) => e.event_seq > last);
  if (fresh.length === incoming.length && fresh.length && (!prev.length || fresh[0].event_seq > last)) {
    return prev.concat(fresh);
  }
  const map = new Map<number, DomainEvent>();
  for (const e of prev) map.set(e.event_seq, e);
  for (const e of incoming) map.set(e.event_seq, e);
  return [...map.values()].sort((a, b) => a.event_seq - b.event_seq);
}

function normThought(t: any): Thought {
  return {
    id: t.id,
    event_seq: t.event_seq,
    round_no: t.round_no,
    phase_id: t.phase_id,
    turn_seq: t.turn_seq,
    seat_id: t.seat_id,
    inner_thought: t.inner_thought ?? t.thought ?? "",
    reasoning_text: t.reasoning_text ?? null,
    mental_model: t.mental_model ?? null,
    timestamp: t.timestamp,
  };
}

function presenceFrom(p: any): Presence {
  return {
    seat_id: p.seat_id,
    adapter_type: p.adapter_type,
    state: p.state ?? p.presence_state,
    thinking_since_ms: p.thinking_since_ms,
    last_heartbeat_ms: p.last_heartbeat_ms,
    stream_stage: p.stream_stage,
    stream_chars: p.stream_chars,
    estimated_tps: p.estimated_tps,
    error_message: p.error_message,
  };
}

function withSeatPresence(match: MatchSummary | null, seatId: string, state: Presence["state"]): MatchSummary | null {
  if (!match) return match;
  return {
    ...match,
    seats: match.seats.map((s) => (s.seat_id === seatId ? { ...s, presence_state: state } : s)),
  };
}

function withoutKey<T>(rec: Record<string, T>, k: string): Record<string, T> {
  if (!(k in rec)) return rec;
  const next = { ...rec };
  delete next[k];
  return next;
}

function reduce(s: FeedState, a: Action): FeedState {
  if (a.t === "conn") return { ...s, conn: a.c };
  if (a.t === "reset") return initial;
  if (a.t === "submittedLocally") return { ...s, isMyTurn: false, turnToken: null, legalActions: [] };
  if (a.t === "hydrateTurnPacket") {
    const tp = a.tp;
    const active = (!s.match || s.match.status === "running") && !!tp.is_your_turn && !!tp.turn_token;
    return {
      ...s,
      view: tp.view ?? s.view,
      turnPacket: tp,
      legalActions: active ? tp.legal_actions ?? [] : [],
      turnToken: active ? tp.turn_token : null,
      isMyTurn: active,
      lastSeq: Math.max(s.lastSeq, tp.cursor_seq ?? 0),
    };
  }
  const f = a.f;
  const p = f.payload ?? {};
  const now = Date.now();
  switch (f.frame_type) {
    case "snapshot.full": {
      const presences: Record<string, Presence> = {};
      for (const [k, v] of Object.entries<any>(p.presences ?? {})) presences[k] = presenceFrom({ seat_id: k, ...v });
      const thoughts = ((p.thoughts ?? p.inner_thoughts ?? []) as any[]).map(normThought);
      const events = mergeEvents(s.events, p.events ?? []);
      const tp: TurnPacket | null = p.turn_packet ?? p.active_turn_packet ?? null;
      const phase = p.match?.current_phase;
      const matchStatus = p.match?.status ?? s.match?.status;
      return {
        ...s,
        conn: "live",
        match: p.match ?? s.match,
        view: p.view ?? tp?.view ?? s.view,
        events,
        thoughts: thoughts.length ? thoughts : s.thoughts,
        mentalModels: p.mental_models ?? s.mentalModels,
        pendingActions: p.pending_actions ?? s.pendingActions,
        presences,
        bookmarks: p.bookmarks ?? s.bookmarks,
        queued: p.queued_interventions ?? p.match?.queued_interventions ?? s.queued,
        costTotals: p.cost_totals ?? s.costTotals,
        seatStats: Object.fromEntries((p.match?.seats ?? []).map((x: any) => [x.seat_id, x.stats])),
        turn: phase
          ? {
              round_no: phase.round_no,
              phase_id: phase.phase_id,
              phase_label: phase.phase_label,
              turn_seq: p.match.turn_seq,
              expected_seats: phase.policy?.expected_seats ?? [],
              mode: phase.policy?.mode ?? "",
              deadline_at: phase.deadline_at,
              opened_at_ms: Date.parse(phase.opened_at) || now,
            }
          : null,
        submitted: phase?.submitted_seats ?? [],
        lastSeq: Math.max(s.lastSeq, p.last_event_seq ?? 0, events.length ? events[events.length - 1].event_seq : 0),
        turnPacket: tp,
        legalActions: tp?.is_your_turn ? tp.legal_actions ?? [] : [],
        turnToken: tp?.is_your_turn ? tp.turn_token : null,
        isMyTurn: matchStatus === "running" && !!tp?.is_your_turn && !!tp?.turn_token,
        lastFrameAt: now,
      };
    }
    case "event.appended": {
      const ev: DomainEvent = p.event;
      const next: FeedState = {
        ...s,
        events: mergeEvents(s.events, [ev]),
        view: p.view ?? s.view,
        lastSeq: Math.max(s.lastSeq, ev.event_seq),
        lastFrameAt: now,
      };
      if (ev.event_type === "core.mental_model_updated" && ev.payload?.seat_id && ev.payload?.mental_model) {
        next.mentalModels = { ...s.mentalModels, [ev.payload.seat_id]: ev.payload.mental_model };
      }
      if (ev.event_type === "core.seat_submitted" && ev.payload?.seat_id) {
        next.submitted = s.submitted.includes(ev.payload.seat_id) ? s.submitted : [...s.submitted, ev.payload.seat_id];
        next.progress = withoutKey(s.progress, ev.payload.seat_id);
        if (s.turnPacket?.seat_id && ev.payload.seat_id === s.turnPacket.seat_id) {
          next.isMyTurn = false;
          next.turnToken = null;
          next.legalActions = [];
        }
      }
      return next;
    }
    case "thought.emitted": {
      const t = normThought(p);
      if (s.thoughts.some((x) => x.event_seq === t.event_seq && x.seat_id === t.seat_id)) return s;
      return {
        ...s,
        thoughts: [...s.thoughts, t],
        mentalModels: t.mental_model ? { ...s.mentalModels, [t.seat_id]: t.mental_model } : s.mentalModels,
        lastFrameAt: now,
      };
    }
    case "turn.opened": {
      const isMine = !!p.is_your_turn && !!p.turn_token;
      const effStatus = s.match?.status === "lobby" ? "running" : s.match?.status;
      return {
        ...s,
        view: p.view ?? s.view,
        turn: {
          round_no: p.round_no,
          phase_id: p.phase_id,
          phase_label: p.phase_label,
          turn_seq: p.turn_seq,
          expected_seats: p.expected_seats ?? [],
          mode: p.turn_policy_mode,
          deadline_at: p.deadline_at ?? null,
          opened_at_ms: now,
        },
        submitted: [],
        pendingActions: {},
        progress: {},
        match: s.match
          ? {
              ...s.match,
              status: effStatus ?? s.match.status,
              turn_seq: p.turn_seq,
              current_phase: s.match.current_phase
                ? { ...s.match.current_phase, round_no: p.round_no, phase_id: p.phase_id, phase_label: p.phase_label }
                : s.match.current_phase,
            }
          : s.match,
        turnPacket: p.turn_packet ?? (isMine ? s.turnPacket : null),
        legalActions: isMine ? p.legal_actions ?? [] : [],
        turnToken: isMine ? p.turn_token : null,
        isMyTurn: isMine && (!effStatus || effStatus === "running"),
        lastFrameAt: now,
      };
    }
    case "seat.presence": {
      const pr = presenceFrom(p);
      const next: FeedState = {
        ...s,
        presences: { ...s.presences, [pr.seat_id]: { ...s.presences[pr.seat_id], ...pr } },
        match: withSeatPresence(s.match, pr.seat_id, pr.state),
        lastFrameAt: now,
      };
      if (Array.isArray(p.submitted_seats)) next.submitted = p.submitted_seats;
      if ("pending_action" in p) next.pendingActions = { ...s.pendingActions, [pr.seat_id]: p.pending_action };
      if (pr.state && pr.state !== "thinking") next.progress = withoutKey(s.progress, pr.seat_id);
      return next;
    }
    case "seat.thinking_progress": {
      // a late frame for a seat that already settled must not resurrect its draft
      if (s.submitted.includes(p.seat_id) || p.stage === "idle") return { ...s, progress: withoutKey(s.progress, p.seat_id), lastFrameAt: now };
      const prev = s.progress[p.seat_id];
      return {
        ...s,
        progress: {
          ...s.progress,
          [p.seat_id]: {
            stage: p.stage,
            elapsed_sec: p.elapsed_sec,
            stream_chars: p.stream_chars,
            estimated_tps: p.estimated_tps,
            // keep the last non-empty preview: frames without text should not blank the card
            preview_text: p.preview_text ?? prev?.preview_text ?? null,
            reasoning_preview: p.reasoning_preview ?? prev?.reasoning_preview ?? null,
            at_ms: now,
          },
        },
        lastFrameAt: now,
      };
    }
    case "match.state_changed": {
      const nextTurnSeq = p.turn_seq ?? s.match?.turn_seq ?? s.turn?.turn_seq ?? 0;
      const m = s.match
        ? {
            ...s.match,
            status: p.status,
            outcome: p.outcome ?? s.match.outcome,
            current_phase: p.current_phase ?? s.match.current_phase,
            turn_seq: p.turn_seq ?? s.match.turn_seq,
            event_seq: p.event_seq ?? s.match.event_seq,
          }
        : s.match;
      const nextSubmitted: string[] = Array.isArray(p.current_phase?.submitted_seats)
        ? p.current_phase.submitted_seats
        : s.submitted;
      const nextTurn: TurnInfo | null = p.current_phase
        ? {
            round_no: p.current_phase.round_no,
            phase_id: p.current_phase.phase_id,
            phase_label: p.current_phase.phase_label,
            turn_seq: nextTurnSeq,
            expected_seats: p.current_phase.policy?.expected_seats ?? s.turn?.expected_seats ?? [],
            mode: p.current_phase.policy?.mode ?? s.turn?.mode ?? "",
            deadline_at: p.current_phase.deadline_at ?? null,
            opened_at_ms: Date.parse(p.current_phase.opened_at) || s.turn?.opened_at_ms || now,
          }
        : s.turn;

      const finished = p.status === "finished" || p.status === "aborted";
      const paused = p.status === "paused";
      let nextIsMyTurn = s.isMyTurn;
      let nextTurnToken = s.turnToken;
      let nextTurnPacket = s.turnPacket;
      let nextLegalActions = s.legalActions;

      if (finished) {
        nextIsMyTurn = false;
        nextTurnToken = null;
        nextTurnPacket = null;
        nextLegalActions = [];
      } else if (paused) {
        // Clear active turn flag while paused, preserving turnToken/turnPacket so resume on the same turn_seq restores cleanly
        nextIsMyTurn = false;
      } else if (p.status === "running" && s.turnToken) {
        const mySeat = s.turnPacket?.seat_id;
        const expected: string[] | undefined = p.current_phase?.policy?.expected_seats;
        const sameTurn = !s.turnPacket || s.turnPacket.turn_seq === nextTurnSeq;
        const stillExpected = !mySeat || !expected || expected.includes(mySeat);
        const alreadySubmitted = !!mySeat && nextSubmitted.includes(mySeat);
        if (sameTurn && stillExpected && !alreadySubmitted) {
          nextIsMyTurn = true;
        } else {
          nextIsMyTurn = false;
          nextTurnToken = null;
          nextLegalActions = [];
        }
      }

      return {
        ...s,
        match: m,
        view: p.view ?? s.view,
        turn: nextTurn,
        submitted: nextSubmitted,
        turnToken: nextTurnToken,
        turnPacket: nextTurnPacket,
        legalActions: nextLegalActions,
        isMyTurn: nextIsMyTurn,
        lastFrameAt: now,
      };
    }
    case "cost.updated":
      return {
        ...s,
        seatStats: { ...s.seatStats, ...(p.seat_stats ?? {}) },
        costTotals: p.match_totals ?? s.costTotals,
        lastFrameAt: now,
      };
    default:
      return s;
  }
}

/** Live match subscription with last_seq catch-up and exponential reconnect. */
export function useMatchFeed(
  matchId: string | null,
  role: "god" | "seat",
  token: string | null,
  seatId?: string | null,
) {
  const [state, dispatch] = useReducer(reduce, initial);
  const lastSeqRef = useRef(0);
  lastSeqRef.current = state.lastSeq;
  const turnTokenRef = useRef<string | null>(null);
  turnTokenRef.current = state.turnToken;

  useEffect(() => {
    if (!matchId || !token) return;
    dispatch({ t: "reset" });
    lastSeqRef.current = 0;
    turnTokenRef.current = null;
    let ws: WebSocket | null = null;
    let closed = false;
    let retry = 0;
    let ping: number | undefined;
    let timer: number | undefined;
    let seatNames: SeatNames = new Map();

    const scheduleReconnect = () => {
      if (closed) return;
      dispatch({ t: "conn", c: "reconnecting" });
      retry = Math.min(retry + 1, 6);
      timer = window.setTimeout(connect, 400 * 2 ** retry);
    };

    const probeTerminalFailure = async (): Promise<"auth_failed" | "not_found" | null> => {
      try {
        if (role === "god") {
          await api.god("GET", `/api/v1/matches/${encodeURIComponent(matchId)}`, undefined, token);
        } else if (seatId) {
          await api.seat(
            token,
            "GET",
            `/api/v1/matches/${encodeURIComponent(matchId)}/seats/${encodeURIComponent(seatId)}/status`,
          );
        } else {
          await api.seat(token, "GET", `/api/v1/matches/${encodeURIComponent(matchId)}`);
        }
        return null;
      } catch (err) {
        if (err instanceof ApiError) {
          if (err.status === 401 || err.status === 403) return "auth_failed";
          if (err.status === 404) return "not_found";
        }
        return null;
      }
    };

    const hydrateSeatTurnOnResume = async () => {
      if (role !== "seat" || !seatId || closed) return;
      try {
        const res = await api.seat<{ turn_packet?: TurnPacket | null }>(
          token,
          "GET",
          `/api/v1/matches/${encodeURIComponent(matchId)}/seats/${encodeURIComponent(seatId)}/status`,
        );
        if (!closed && res?.turn_packet?.is_your_turn && res.turn_packet.turn_token) {
          dispatch({ t: "hydrateTurnPacket", tp: res.turn_packet });
        }
      } catch {
        /* ignore transient status fetch error */
      }
    };

    const connect = () => {
      if (closed) return;
      let opened = false;
      const url = wsUrl(
        `/ws/matches/${encodeURIComponent(matchId)}?role=${role}&token=${encodeURIComponent(token)}&last_seq=${lastSeqRef.current}`,
      );
      const sock = new WebSocket(url);
      ws = sock;
      sock.onopen = () => {
        opened = true;
        retry = 0;
        ping = window.setInterval(() => sock.readyState === 1 && sock.send(JSON.stringify({ type: "ping" })), 20000);
      };
      sock.onmessage = (msg) => {
        try {
          const raw = JSON.parse(msg.data) as WsFrame;
          if (raw.frame_type === "pong") return;
          const seats = raw.payload?.match?.seats;
          if (Array.isArray(seats) && seats.length) seatNames = seatNamesFrom(seats);
          const f = humanizeDeep(raw, seatNames);
          dispatch({ t: "frame", f });
          if (
            role === "seat" &&
            seatId &&
            f.frame_type === "match.state_changed" &&
            f.payload?.status === "running" &&
            !turnTokenRef.current
          ) {
            const exp: string[] | undefined = f.payload?.current_phase?.policy?.expected_seats;
            const sub: string[] | undefined = f.payload?.current_phase?.submitted_seats;
            if ((!exp || exp.includes(seatId)) && (!sub || !sub.includes(seatId))) {
              void hydrateSeatTurnOnResume();
            }
          }
        } catch {
          /* ignore malformed */
        }
      };
      sock.onclose = (ev) => {
        window.clearInterval(ping);
        if (closed) return;
        if (ev.code === 4001 || ev.code === 4003 || ev.code === 1008) {
          closed = true;
          dispatch({ t: "conn", c: "auth_failed" });
          return;
        }
        if (ev.code === 4004) {
          closed = true;
          dispatch({ t: "conn", c: "not_found" });
          return;
        }
        if (!opened) {
          void probeTerminalFailure().then((terminal) => {
            if (closed) return;
            if (terminal) {
              closed = true;
              dispatch({ t: "conn", c: terminal });
              return;
            }
            scheduleReconnect();
          });
          return;
        }
        scheduleReconnect();
      };
    };
    connect();
    return () => {
      closed = true;
      window.clearInterval(ping);
      window.clearTimeout(timer);
      ws?.close();
    };
  }, [matchId, role, seatId, token]);

  return {
    state,
    markSubmitted: () => dispatch({ t: "submittedLocally" }),
  };
}
