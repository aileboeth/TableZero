import { AnimatePresence, motion } from "motion/react";
import { useMemo } from "react";
import type { Presence, SeatInfo, ViewProjection } from "../../shell/api/types";
import type { Show } from "./director";
import { ACTION_TAG, ROLE, ROOM_ZH, roomName } from "./labels";

export const W = 1000;
export const H = 620;

// rooms are sized so a 3-4 wide grid of tokens with name pills fits inside
export const ROOMS: Record<string, { x: number; y: number; w: number; h: number }> = {
  reactor: { x: 158, y: 310, w: 176, h: 140 },
  medbay: { x: 335, y: 148, w: 176, h: 140 },
  electrical: { x: 335, y: 472, w: 176, h: 140 },
  security: { x: 488, y: 310, w: 176, h: 140 },
  cafeteria: { x: 690, y: 148, w: 270, h: 140 },
  storage: { x: 690, y: 472, w: 236, h: 140 },
  navigation: { x: 872, y: 310, w: 176, h: 140 },
};
const DEFAULT_CORRIDORS: [string, string][] = [
  ["cafeteria", "medbay"],
  ["cafeteria", "security"],
  ["cafeteria", "storage"],
  ["cafeteria", "navigation"],
  ["medbay", "reactor"],
  ["reactor", "security"],
  ["reactor", "electrical"],
  ["security", "storage"],
  ["electrical", "storage"],
  ["storage", "navigation"],
];
const DEFAULT_VENTS: Record<string, string[]> = {
  west_a: ["reactor", "electrical", "medbay"],
  east_b: ["navigation", "storage", "security"],
};

const HULL = "M 52 310 C 52 150 175 58 330 58 L 772 58 C 900 58 985 200 985 310 C 985 420 900 562 772 562 L 330 562 C 175 562 52 470 52 310 Z";

// token grid inside a room
const TOKEN_R = 14;
const COL_PITCH = 64;
const ROW_PITCH = 48;
const HEAD = 40; // room title area
const PILL_FONT = 11;

function topology(view: ViewProjection | null) {
  const map = view?.ui_hints?.map;
  const corridors: [string, string][] = [];
  if (map?.rooms) {
    const seen = new Set<string>();
    for (const [a, r] of Object.entries<any>(map.rooms)) {
      for (const b of r.corridors ?? []) {
        const k = [a, b].sort().join("|");
        if (!seen.has(k) && ROOMS[a] && ROOMS[b]) {
          seen.add(k);
          corridors.push([a, b]);
        }
      }
    }
  }
  return {
    corridors: corridors.length ? corridors : DEFAULT_CORRIDORS,
    vents: (map?.vent_networks as Record<string, string[]>) ?? DEFAULT_VENTS,
    rooms: (map?.rooms ?? {}) as Record<string, any>,
  };
}

function ventCtrl(a: string, b: string, bend = 46) {
  const A = ROOMS[a];
  const B = ROOMS[b];
  const dx = B.x - A.x;
  const dy = B.y - A.y;
  const len = Math.hypot(dx, dy) || 1;
  return { x: (A.x + B.x) / 2 + (-dy / len) * bend, y: (A.y + B.y) / 2 + (dx / len) * bend };
}
function ventCurve(a: string, b: string, bend = 46) {
  const A = ROOMS[a];
  const B = ROOMS[b];
  const c = ventCtrl(a, b, bend);
  return `M ${A.x} ${A.y} Q ${c.x} ${c.y} ${B.x} ${B.y}`;
}

/** static hull + rooms + corridors (also used for the lobby emblem) */
export function ShipOutline({ view, dimRooms, roomFill }: { view?: ViewProjection | null; dimRooms?: Set<string>; roomFill?: (id: string) => string | undefined }) {
  const topo = topology(view ?? null);
  return (
    <g>
      <defs>
        <linearGradient id="hullG" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#ebe8dd" />
          <stop offset="1" stopColor="#e6e2d5" />
        </linearGradient>
        <filter id="roomShadow" x="-20%" y="-20%" width="140%" height="150%">
          <feDropShadow dx="0" dy="2" stdDeviation="3" floodColor="#141413" floodOpacity="0.06" />
        </filter>
      </defs>
      {/* flat hairline thrusters (no glow) */}
      {[230, 390].map((cy) => (
        <g key={cy}>
          <rect x="14" y={cy - 13} width="34" height="26" rx="7" fill="#f0eee6" stroke="#d2cec1" strokeWidth="1.2" />
          <line x1="2" y1={cy} x2="12" y2={cy} stroke="#d97757" strokeWidth="2" strokeLinecap="round" opacity="0.7" />
        </g>
      ))}
      <path d={HULL} fill="url(#hullG)" stroke="#d2cec1" strokeWidth="1.5" />
      {topo.corridors.map(([a, b]) => (
        <g key={`${a}-${b}`}>
          <line x1={ROOMS[a].x} y1={ROOMS[a].y} x2={ROOMS[b].x} y2={ROOMS[b].y} stroke="#f5f3ec" strokeWidth="22" strokeLinecap="round" />
          <line x1={ROOMS[a].x} y1={ROOMS[a].y} x2={ROOMS[b].x} y2={ROOMS[b].y} stroke="#c9c5b7" strokeWidth="1.2" strokeDasharray="2 6" />
        </g>
      ))}
      {Object.entries(topo.vents).flatMap(([net, rooms]) =>
        rooms.flatMap((a, i) =>
          rooms.slice(i + 1).map((b) => (ROOMS[a] && ROOMS[b] ? <path key={`${net}-${a}-${b}`} d={ventCurve(a, b, net === "west_a" ? -42 : 42)} fill="none" stroke="rgba(123,107,168,0.45)" strokeWidth="1.4" strokeDasharray="5 6" /> : null)),
        ),
      )}
      {Object.entries(ROOMS).map(([id, r]) => (
        <rect
          key={id}
          x={r.x - r.w / 2}
          y={r.y - r.h / 2}
          width={r.w}
          height={r.h}
          rx="22"
          fill={roomFill?.(id) ?? "#ffffff"}
          stroke="#ddd9cc"
          filter="url(#roomShadow)"
          opacity={dimRooms?.has(id) ? 0.5 : 1}
        />
      ))}
    </g>
  );
}

interface Token {
  sid: string;
  room: string;
  ghost?: boolean;
}
interface Body {
  victim: string;
  room: string;
  reported?: boolean;
}

/** who stands where (and which bodies lie where) as far as this view can see */
function whoIsWhere(view: ViewProjection | null, god: boolean) {
  const ps = view?.private_state ?? {};
  const tokens: Token[] = [];
  const bodies: Body[] = [];
  const visible = new Set<string>();
  let silhouettes: { room: string; n: number } | null = null;
  if (god && ps.all_seats) {
    for (const [sid, s] of Object.entries<any>(ps.all_seats)) if (s.alive && s.room) tokens.push({ sid, room: s.room });
    for (const b of ps.all_bodies ?? []) bodies.push({ victim: b.victim_seat_id, room: b.room, reported: b.reported });
    Object.keys(ROOMS).forEach((r) => visible.add(r));
  } else if (ps.self) {
    const me = ps.self;
    const lp = ps.local_perception ?? {};
    if (me.room) {
      visible.add(me.room);
      if (me.alive !== false) tokens.push({ sid: me.seat_id, room: me.room });
      if (lp.lights_blinded) {
        if (lp.room_silhouettes_count) silhouettes = { room: me.room, n: lp.room_silhouettes_count };
      } else {
        for (const sid of lp.room_occupants ?? []) if (sid !== me.seat_id) tokens.push({ sid, room: me.room });
      }
      for (const b of lp.bodies_here ?? []) bodies.push({ victim: typeof b === "string" ? b : b.victim_seat_id ?? b.seat_id, room: me.room });
    }
    const cam = lp.cam_snapshot;
    if (cam && !cam.signal_lost && cam.rooms) {
      for (const [room, r] of Object.entries<any>(cam.rooms)) {
        visible.add(room);
        for (const sid of r.occupants_end ?? []) if (!tokens.some((t) => t.sid === sid)) tokens.push({ sid, room, ghost: true });
        for (const b of r.bodies ?? []) bodies.push({ victim: b.victim_seat_id ?? b.seat_id ?? b, room });
      }
    }
  }
  return { tokens, bodies, visible, silhouettes };
}

/** grid slots for tokens then bodies, per room; keys are sid and "body:<sid>" */
function layoutSlots(tokens: Token[], bodies: Body[]) {
  const byRoom = new Map<string, string[]>();
  const add = (room: string, key: string) => {
    if (!ROOMS[room]) return;
    byRoom.set(room, [...(byRoom.get(room) ?? []), key]);
  };
  for (const t of tokens) add(t.room, t.sid);
  for (const b of bodies) add(b.room, `body:${b.victim}`);
  const pos = new Map<string, { x: number; y: number }>();
  for (const [room, list] of byRoom) {
    const r = ROOMS[room];
    const maxCols = Math.max(1, Math.floor((r.w - 12) / COL_PITCH));
    const cols = Math.min(list.length, maxCols);
    const rows = Math.ceil(list.length / cols);
    const top = r.y - r.h / 2 + HEAD + TOKEN_R;
    // squeeze rows when a crowd would spill out of the room
    const room4rows = r.h - HEAD - TOKEN_R - 28;
    const pitch = rows > 1 ? Math.min(ROW_PITCH, room4rows / (rows - 1)) : ROW_PITCH;
    list.forEach((k, i) => {
      const row = Math.floor(i / cols);
      const inRow = Math.min(cols, list.length - row * cols);
      const col = i % cols;
      const stagger = pitch < ROW_PITCH && row % 2 ? COL_PITCH / 4 : 0;
      pos.set(k, { x: r.x + (col - (inRow - 1) / 2) * COL_PITCH + stagger, y: top + row * pitch });
    });
  }
  return pos;
}

/** rough rendered width of a label at a given font size (CJK ≈ 1em, latin ≈ 0.58em) */
function textW(s: string, size: number) {
  let w = 0;
  for (const ch of s) w += /[⺀-￿]/.test(ch) ? size : size * 0.6;
  return w;
}
function shortName(n: string) {
  let out = "";
  let w = 0;
  for (const ch of n) {
    w += /[⺀-￿]/.test(ch) ? 2 : 1;
    if (w > 9) return out + "…";
    out += ch;
  }
  return out;
}

function NamePill({ name, y = TOKEN_R + 10, color = "#141413", dashed }: { name: string; y?: number; color?: string; dashed?: boolean }) {
  const label = shortName(name);
  const w = Math.max(26, textW(label, PILL_FONT) + 10);
  return (
    <g transform={`translate(0, ${y})`} pointerEvents="none">
      <rect x={-w / 2} y={-7.5} width={w} height={15} rx={7.5} fill="rgba(255,255,255,0.92)" stroke="#ddd9cc" strokeDasharray={dashed ? "2 2" : undefined} />
      <text y={3.9} textAnchor="middle" fontSize={PILL_FONT} fontWeight="600" fill={color} fontFamily="var(--font)">
        {label}
      </text>
    </g>
  );
}

/** points along the path a token takes: corridor = straight, vent = the purple arc */
function glidePoints(m: { from: string; to: string; mode: string }, a: { x: number; y: number }, b: { x: number; y: number }) {
  const A = ROOMS[m.from];
  const B = ROOMS[m.to];
  if (!A || !B) return [a, b];
  if (m.mode === "vent") {
    const c = ventCtrl(m.from, m.to, 30);
    const pts = [a];
    for (const t of [0.2, 0.4, 0.6, 0.8]) pts.push({ x: (1 - t) ** 2 * A.x + 2 * (1 - t) * t * c.x + t * t * B.x, y: (1 - t) ** 2 * A.y + 2 * (1 - t) * t * c.y + t * t * B.y });
    pts.push(b);
    return pts;
  }
  return [a, { x: A.x, y: A.y }, { x: B.x, y: B.y }, b];
}

export function ShipMap({
  view,
  viewer,
  seats,
  presences,
  pendingActions,
  focusSeat,
  onFocusSeat,
  reveal,
  show,
}: {
  view: ViewProjection | null;
  viewer: string;
  seats: SeatInfo[];
  presences: Record<string, Presence>;
  pendingActions: Record<string, { action_type: string; payload: Record<string, any> } | null>;
  focusSeat: string | null;
  onFocusSeat: (s: string | null) => void;
  reveal: boolean;
  /** turn director: while set, the map plays that beat */
  show?: Show | null;
}) {
  const ps = view?.private_state ?? {};
  const god = viewer === "god" || !!ps.all_seats;
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);
  const topo = topology(view);
  const beat = show?.beat ?? 0;
  // board state: before the moves the pre-round board, from beat 2 on the resolved one
  const boardView = show ? (beat <= 1 ? show.from : show.mid) : view;
  // sabotage overlays switch on in beat 3, not while people are still walking
  const sabView = show && beat < 3 ? show.from : boardView;

  const { tokens, bodies, visible: visibleRooms, silhouettes } = useMemo(() => whoIsWhere(boardView, god), [boardView, god]);
  const slots = useMemo(() => layoutSlots(tokens, bodies), [tokens, bodies]);
  const fromSlots = useMemo(() => {
    if (!show) return null;
    const w = whoIsWhere(show.from, god);
    return layoutSlots(w.tokens, w.bodies);
  }, [show?.id, god]); // eslint-disable-line react-hooks/exhaustive-deps

  // beat 2: each mover glides along its corridor / vent
  const glides = useMemo(() => {
    const out = new Map<string, { x: number[]; y: number[]; times: number[] }>();
    if (!show || beat !== 2 || !fromSlots) return out;
    for (const m of show.moves) {
      const a = fromSlots.get(m.sid);
      const b = slots.get(m.sid);
      if (!a || !b) continue;
      const pts = glidePoints(m, a, b);
      // keyframe times proportional to distance → even speed along the whole path
      const cum = [0];
      for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + Math.hypot(pts[i].x - pts[i - 1].x, pts[i].y - pts[i - 1].y));
      const total = cum[cum.length - 1] || 1;
      out.set(m.sid, { x: pts.map((p) => p.x), y: pts.map((p) => p.y), times: cum.map((d) => d / total) });
    }
    return out;
  }, [show?.id, beat, fromSlots, slots]); // eslint-disable-line react-hooks/exhaustive-deps

  const pb = sabView?.public_board ?? {};
  const sab = pb.active_sabotage as { type?: string } | null;
  const lightsOut = !!sabView?.ui_hints?.lights_out || sab?.type === "lights_out";
  const meltdown = sab?.type === "reactor_meltdown";
  const overflow: Record<string, number> = (boardView?.public_board ?? {}).shared_overflow_tasks_by_room ?? {};
  const camWatchers: string[] = ps.active_cam_watchers ?? [];
  const camRed = camWatchers.length > 0 || !!ps.local_perception?.cam_red_light;
  const monitored: string[] = view?.ui_hints?.map?.monitored_rooms ?? ["cafeteria", "storage", "reactor"];
  const myRoom = ps.self?.room as string | undefined;
  const dim = god ? new Set<string>() : new Set(Object.keys(ROOMS).filter((r) => !visibleRooms.has(r)));
  const rate = show?.rate ?? 1;

  // last-round trails (god): bright while the director walks them, faint afterwards
  const trailSrc = show ? (beat >= 2 ? show.moves : []) : ((god ? ps.move_trails_last_round ?? [] : []) as any[]).map((t) => ({ sid: t.seat_id, from: t.from_room, to: t.to_room, mode: t.move_mode ?? t.mode ?? "walk" }));
  const trailKey = show ? `s${show.id}` : `r${view?.public_board?.action_round ?? 0}`;
  const killRooms = show && beat === 1 ? show.kills : [];
  const actBadges = show && beat === 3 ? show.acts : [];
  const bubbles = show && beat === 1 ? show.bubbles : [];

  return (
    <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" style={{ width: "100%", height: "100%", display: "block" }} role="img" aria-label="飞船地图">
      <ShipOutline view={view} dimRooms={dim} roomFill={(id) => (id === myRoom ? "#fbefe8" : undefined)} />

      {/* trails */}
      {trailSrc.map((t, i) =>
        ROOMS[t.from] && ROOMS[t.to] && t.from !== t.to ? (
          <motion.path
            key={`tr-${trailKey}-${t.sid}-${i}`}
            d={t.mode === "vent" ? ventCurve(t.from, t.to, 30) : `M ${ROOMS[t.from].x} ${ROOMS[t.from].y} L ${ROOMS[t.to].x} ${ROOMS[t.to].y}`}
            fill="none"
            stroke={t.mode === "vent" ? "#7b6ba8" : seatMap.get(t.sid)?.avatar_color ?? "#6b6a64"}
            strokeWidth={show ? 3.2 : 2.5}
            strokeLinecap="round"
            strokeDasharray={t.mode === "vent" ? "4 5" : undefined}
            initial={{ pathLength: 0, opacity: 0.9 }}
            animate={{ pathLength: 1, opacity: show ? 0.85 : 0.3 }}
            transition={{ pathLength: { duration: 1.1 / rate, ease: "easeInOut" }, opacity: { duration: show ? 0.3 : 1.5, delay: show ? 0 : 1.1 } }}
          />
        ) : null,
      )}

      {/* alarm overlays */}
      {meltdown &&
        ["reactor", ...(topo.rooms.navigation && seats.length >= 6 ? ["navigation"] : [])].map((r) => (
          <rect key={`m-${r}`} x={ROOMS[r].x - ROOMS[r].w / 2 - 6} y={ROOMS[r].y - ROOMS[r].h / 2 - 6} width={ROOMS[r].w + 12} height={ROOMS[r].h + 12} rx="26" fill="rgba(181,69,58,0.06)" stroke="#b5453a" strokeWidth="2" style={{ animation: "tz-alarm 1s ease-in-out infinite" }} />
        ))}
      {lightsOut && (
        <rect x={ROOMS.electrical.x - ROOMS.electrical.w / 2 - 6} y={ROOMS.electrical.y - ROOMS.electrical.h / 2 - 6} width={ROOMS.electrical.w + 12} height={ROOMS.electrical.h + 12} rx="26" fill="rgba(183,121,31,0.07)" stroke="#b7791f" strokeWidth="2" style={{ animation: "tz-alarm 1.2s ease-in-out infinite" }} />
      )}

      {/* beat 1: crimson pulse where an ambush happens */}
      {killRooms.map((k, i) =>
        ROOMS[k.room] ? (
          <motion.rect
            key={`kill-${show?.id}-${i}`}
            x={ROOMS[k.room].x - ROOMS[k.room].w / 2 - 8}
            y={ROOMS[k.room].y - ROOMS[k.room].h / 2 - 8}
            width={ROOMS[k.room].w + 16}
            height={ROOMS[k.room].h + 16}
            rx="28"
            fill="rgba(181,69,58,0.12)"
            stroke="#b5453a"
            strokeWidth="3"
            initial={{ opacity: 0 }}
            animate={{ opacity: [0, 1, 0.45, 1, 0.6] }}
            transition={{ duration: 1 / rate, times: [0, 0.15, 0.45, 0.7, 1] }}
            pointerEvents="none"
          />
        ) : null,
      )}

      {/* room labels & fixtures */}
      {Object.entries(ROOMS).map(([id, r]) => {
        const meta = topo.rooms[id] ?? {};
        const left = r.x - r.w / 2;
        const top = r.y - r.h / 2;
        return (
          <g key={`l-${id}`} opacity={dim.has(id) ? 0.5 : 1}>
            <text x={left + 16} y={top + 23} fill="#141413" fontSize="16" fontWeight="500" fontFamily="var(--serif)">
              {roomName(view, id)}
            </text>
            <text x={left + 16} y={top + 35} fill="#9c9a92" fontSize="9" fontFamily="var(--mono)" letterSpacing="0.08em">
              {id.toUpperCase()}
            </text>
            {(meta.monitored ?? monitored.includes(id)) && (
              <g transform={`translate(${left + r.w - 30}, ${top + 18})`}>
                <circle r="3.5" cx="0" cy="0" fill={camRed ? "#b5453a" : "rgba(181,69,58,0.4)"} style={camRed ? { animation: "tz-alarm 1s infinite" } : undefined} />
                <text x="7" y="3.5" fontSize="9" fill="rgba(181,69,58,0.8)" fontFamily="var(--mono)">
                  REC
                </text>
              </g>
            )}
            {[meta.has_cams && "监控台", meta.has_emergency_button && "紧急按钮", meta.has_medbay_scan && "生物扫描"].filter(Boolean).map((tag, k) => (
              <text key={k} x={left + r.w - 14} y={top + 35 + k * 12} textAnchor="end" fontSize="10" fill="#6b6a64">
                {tag as string}
              </text>
            ))}
            {meta.vent_net && (
              <g transform={`translate(${left + 16}, ${top + r.h - 14})`}>
                <rect x="-7" y="-5" width="14" height="10" rx="2.5" fill="none" stroke="rgba(123,107,168,0.7)" />
                <line x1="-4" x2="-4" y1="-3" y2="3" stroke="rgba(123,107,168,0.7)" />
                <line x1="0" x2="0" y1="-3" y2="3" stroke="rgba(123,107,168,0.7)" />
                <line x1="4" x2="4" y1="-3" y2="3" stroke="rgba(123,107,168,0.7)" />
              </g>
            )}
            {overflow[id] ? (
              <g transform={`translate(${left + r.w - 14}, ${top + r.h - 14})`}>
                <rect x="-40" y="-9" width="40" height="17" rx="5" fill="#eaeedf" />
                <text x="-20" y="3.5" textAnchor="middle" fontSize="10.5" fill="#4f6b33">
                  +{overflow[id]} 应急
                </text>
              </g>
            ) : null}
          </g>
        );
      })}

      {/* bodies: part of the room grid, with the victim's name */}
      {bodies.map((b) => {
        const pos = slots.get(`body:${b.victim}`);
        if (!pos) return null;
        const s = seatMap.get(b.victim);
        return (
          <motion.g key={`b-${b.victim}`} initial={{ scale: 0, opacity: 0, x: pos.x, y: pos.y }} animate={{ scale: 1, opacity: 1, x: pos.x, y: pos.y }} transition={{ type: "spring", stiffness: 300, damping: 16 }}>
            <circle r={TOKEN_R - 1} fill="#f6e2dd" stroke={s?.avatar_color ?? "#999"} strokeWidth="1.5" strokeDasharray="3 3" />
            <text y="4" textAnchor="middle" fontSize="11" fill="#b5453a" fontWeight="700">
              ✕
            </text>
            <NamePill name={`${s?.display_name ?? b.victim}${b.reported ? " · 已报" : ""}`} color="#b5453a" dashed />
          </motion.g>
        );
      })}

      {/* pending plans (god, live only — never during a replayed beat) */}
      {god &&
        !show &&
        Object.entries(pendingActions ?? {}).map(([sid, act]) => {
          const p = act?.payload;
          const from = slots.get(sid);
          if (!p || !from || act?.action_type !== "action_turn") return null;
          const to = ROOMS[p.move_to];
          const s = seatMap.get(sid);
          const moving = p.move_mode && p.move_mode !== "stay" && to;
          return (
            <g key={`pa-${sid}`} pointerEvents="none">
              {moving && (
                <path
                  d={p.move_mode === "vent" ? `M ${from.x} ${from.y} Q ${(from.x + to.x) / 2} ${(from.y + to.y) / 2 + 50} ${to.x} ${to.y}` : `M ${from.x} ${from.y} L ${to.x} ${to.y}`}
                  fill="none"
                  stroke={p.move_mode === "vent" ? "#7b6ba8" : s?.avatar_color ?? "#6b6a64"}
                  strokeWidth="2.2"
                  strokeDasharray="6 6"
                  opacity="0.85"
                  style={{ animation: "tz-dash 0.8s linear infinite" }}
                />
              )}
            </g>
          );
        })}

      {/* blinded silhouettes */}
      {silhouettes && ROOMS[silhouettes.room] && (
        <text x={ROOMS[silhouettes.room].x} y={ROOMS[silhouettes.room].y + 50} textAnchor="middle" fill="#6b6a64" fontSize="12">
          黑暗中有 {silhouettes.n} 个人影
        </text>
      )}

      {/* tokens */}
      {tokens.map((t) => {
        const pos = slots.get(t.sid);
        const s = seatMap.get(t.sid);
        if (!pos || !s) return null;
        const role = boardView?.private_state?.all_seats?.[t.sid]?.role as string | undefined;
        const pres = presences[t.sid]?.state;
        const isFocus = focusSeat === t.sid;
        const isMe = ps.self?.seat_id === t.sid;
        const glide = glides.get(t.sid);
        const victim = killRooms.some((k) => k.victim === t.sid);
        const plan = god && !show ? pendingActions?.[t.sid] : null;
        const tag = plan?.action_type === "action_turn" ? ACTION_TAG[plan.payload?.room_action] : "";
        return (
          <motion.g
            key={`tk-${t.sid}`}
            initial={false}
            animate={glide ? { x: glide.x, y: glide.y } : { x: pos.x, y: pos.y }}
            transition={glide ? { duration: 1.2 / rate, times: glide.times, ease: "linear" } : { type: "spring", stiffness: 90, damping: 16, mass: 1 }}
            style={{ cursor: "pointer" }}
            onClick={() => onFocusSeat(isFocus ? null : t.sid)}
          >
            <motion.g animate={victim ? { x: [0, -3, 3, -2, 2, 0], opacity: [1, 1, 1, 0.8, 0.5, 0.35] } : { x: 0, opacity: 1 }} transition={{ duration: 0.9 / rate }}>
              {pres === "thinking" && !show && (
                <motion.circle r="14" fill="none" stroke={s.avatar_color} strokeWidth="2" initial={{ r: 14, opacity: 0.8 }} animate={{ r: 23, opacity: 0 }} transition={{ duration: 1.4, repeat: Infinity, ease: "easeOut" }} />
              )}
              {reveal && role && <circle r="17.5" fill="none" stroke={ROLE[role]?.color ?? "#fff"} strokeWidth={role === "impostor" ? 2.5 : 1.5} strokeDasharray={role === "impostor" ? "4 3" : undefined} opacity="0.95" />}
              {(isFocus || isMe) && <circle r="20.5" fill="none" stroke={isMe ? "#d97757" : "#141413"} strokeWidth="1.6" opacity="0.8" />}
              {victim && <circle r="19" fill="none" stroke="#b5453a" strokeWidth="2.5" />}
              <circle r={TOKEN_R} fill={s.avatar_color} opacity={t.ghost ? 0.5 : 1} stroke="#ffffff" strokeWidth="2.5" style={{ filter: "drop-shadow(0 2px 3px rgba(20,20,19,0.18))" }} />
              <text y="4.5" textAnchor="middle" fontSize="12.5" fontWeight="600" fill="#ffffff" pointerEvents="none">
                {s.display_name.charAt(0).toUpperCase()}
              </text>
              <NamePill name={s.display_name} />
              {tag ? (
                // planned room action (submitted, not yet resolved): a small badge on the token
                <g transform={`translate(${TOKEN_R - 2}, ${-TOKEN_R + 1})`} pointerEvents="none">
                  <rect x={0} y={-7} width={textW(tag, 9) + 8} height={13} rx={3.5} fill={plan?.payload?.room_action === "kill" || plan?.payload?.room_action === "sheriff_shoot" ? "#b5453a" : "#141413"} />
                  <text x={(textW(tag, 9) + 8) / 2} y={2.8} textAnchor="middle" fontSize="9" fill="#faf9f5">
                    {tag}
                  </text>
                </g>
              ) : null}
            </motion.g>
          </motion.g>
        );
      })}

      {/* beat 1: whisper / secret-chat bubbles over the speakers */}
      <AnimatePresence>
        {bubbles.map((b, i) => {
          const pos = slots.get(b.sid);
          const room = boardView?.private_state?.all_seats?.[b.sid]?.room;
          if (!pos) return null;
          const text = b.text.length > 18 ? b.text.slice(0, 17) + "…" : b.text;
          const w = textW(text, 11) + 18;
          // several speakers in one room: stack their bubbles instead of overlapping them
          const k = bubbles.slice(0, i).filter((o) => boardView?.private_state?.all_seats?.[o.sid]?.room === room).length;
          const y = pos.y - TOKEN_R - 22 - k * 27;
          return (
            <motion.g key={`bub-${show?.id}-${i}`} initial={{ opacity: 0, scale: 0.6, x: pos.x, y: y + 8 }} animate={{ opacity: 1, scale: 1, x: pos.x, y }} exit={{ opacity: 0, y: y - 6 }} transition={{ type: "spring", stiffness: 380, damping: 22, delay: (i * 0.12) / rate }} pointerEvents="none">
              <rect x={-w / 2} y={-11} width={w} height={22} rx={11} fill={b.secret ? "#fbeae7" : "#ffffff"} stroke={b.secret ? "#b5453a" : "#7b6ba8"} strokeWidth="1.2" />
              <path d="M -4 10.5 L 0 16 L 4 10.5 Z" fill={b.secret ? "#fbeae7" : "#ffffff"} stroke={b.secret ? "#b5453a" : "#7b6ba8"} strokeWidth="1.2" />
              <rect x={-5} y={8} width={10} height={4} fill={b.secret ? "#fbeae7" : "#ffffff"} />
              <text y={4} textAnchor="middle" fontSize="11" fill={b.secret ? "#b5453a" : "#141413"}>
                {text}
              </text>
            </motion.g>
          );
        })}
      </AnimatePresence>

      {/* beat 3: what each seat did in its room */}
      {actBadges.map((a, i) => {
        const pos = slots.get(a.sid);
        if (!pos) return null;
        const w = textW(a.label, 10.5) + 14;
        const fill = a.tone === "live" ? "#5e7a3e" : a.tone === "info" ? "#3e6a99" : "#6b6a64";
        return (
          <motion.g key={`act-${show?.id}-${i}`} initial={{ opacity: 0, x: pos.x, y: pos.y - 14 }} animate={{ opacity: [0, 1, 1, 0], x: pos.x, y: pos.y - 40 }} transition={{ duration: 0.9 / rate, times: [0, 0.2, 0.75, 1], ease: "easeOut" }} pointerEvents="none">
            <rect x={-w / 2} y={-9} width={w} height={18} rx={9} fill={fill} />
            <text y={4} textAnchor="middle" fontSize="10.5" fontWeight="600" fill="#faf9f5">
              {a.label}
            </text>
          </motion.g>
        );
      })}

      <defs>
        <radialGradient id="darkness" cx="0.5" cy="0.5" r="0.75">
          <stop offset="0.25" stopColor="rgba(20,20,19,0)" />
          <stop offset="1" stopColor="rgba(20,20,19,0.5)" />
        </radialGradient>
      </defs>
      <AnimatePresence>{lightsOut && <motion.path key="dark" d={HULL} fill="url(#darkness)" pointerEvents="none" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.8 }} />}</AnimatePresence>
    </svg>
  );
}

export { ROOM_ZH };
