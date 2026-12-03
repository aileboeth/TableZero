import { motion } from "motion/react";
import { useMemo } from "react";
import type { Presence, SeatInfo, ViewProjection } from "../../shell/api/types";
import { ACTION_TAG, ROLE, ROOM_ZH, roomName } from "./labels";

export const W = 1000;
export const H = 620;

export const ROOMS: Record<string, { x: number; y: number; w: number; h: number }> = {
  reactor: { x: 150, y: 310, w: 160, h: 118 },
  medbay: { x: 335, y: 148, w: 160, h: 112 },
  electrical: { x: 335, y: 472, w: 160, h: 112 },
  security: { x: 488, y: 310, w: 150, h: 112 },
  cafeteria: { x: 690, y: 148, w: 210, h: 124 },
  storage: { x: 690, y: 472, w: 190, h: 118 },
  navigation: { x: 878, y: 310, w: 150, h: 112 },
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

function ventCurve(a: string, b: string, bend = 46) {
  const A = ROOMS[a];
  const B = ROOMS[b];
  const mx = (A.x + B.x) / 2;
  const my = (A.y + B.y) / 2;
  const dx = B.x - A.x;
  const dy = B.y - A.y;
  const len = Math.hypot(dx, dy) || 1;
  const cx = mx + (-dy / len) * bend;
  const cy = my + (dx / len) * bend;
  return `M ${A.x} ${A.y} Q ${cx} ${cy} ${B.x} ${B.y}`;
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
        <radialGradient id="engine" cx="0.5" cy="0.5" r="0.5">
          <stop offset="0" stopColor="rgba(217,119,87,0.45)" />
          <stop offset="1" stopColor="rgba(217,119,87,0)" />
        </radialGradient>
        <filter id="roomShadow" x="-20%" y="-20%" width="140%" height="150%">
          <feDropShadow dx="0" dy="2" stdDeviation="3" floodColor="#141413" floodOpacity="0.06" />
        </filter>
      </defs>
      <ellipse cx="34" cy="230" rx="38" ry="22" fill="url(#engine)" />
      <ellipse cx="34" cy="390" rx="38" ry="22" fill="url(#engine)" />
      <path d={HULL} fill="url(#hullG)" stroke="#d2cec1" strokeWidth="1.5" />
      {topo.corridors.map(([a, b]) => (
        <g key={`${a}-${b}`}>
          <line x1={ROOMS[a].x} y1={ROOMS[a].y} x2={ROOMS[b].x} y2={ROOMS[b].y} stroke="#f5f3ec" strokeWidth="22" strokeLinecap="round" />
          <line x1={ROOMS[a].x} y1={ROOMS[a].y} x2={ROOMS[b].x} y2={ROOMS[b].y} stroke="#c9c5b7" strokeWidth="1.2" strokeDasharray="2 6" />
        </g>
      ))}
      {Object.entries(topo.vents).flatMap(([net, rooms]) =>
        rooms.flatMap((a, i) =>
          rooms.slice(i + 1).map((b) => (
            <path key={`${net}-${a}-${b}`} d={ventCurve(a, b, net === "west_a" ? -42 : 42)} fill="none" stroke="rgba(123,107,168,0.45)" strokeWidth="1.4" strokeDasharray="5 6" />
          )),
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

export function ShipMap({
  view,
  viewer,
  seats,
  presences,
  pendingActions,
  focusSeat,
  onFocusSeat,
  reveal,
}: {
  view: ViewProjection | null;
  viewer: string;
  seats: SeatInfo[];
  presences: Record<string, Presence>;
  pendingActions: Record<string, { action_type: string; payload: Record<string, any> } | null>;
  focusSeat: string | null;
  onFocusSeat: (s: string | null) => void;
  reveal: boolean;
}) {
  const ps = view?.private_state ?? {};
  const pb = view?.public_board ?? {};
  const god = viewer === "god" || !!ps.all_seats;
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);
  const topo = topology(view);

  // ── who is where ──
  const { tokens, bodies, visibleRooms, silhouettes } = useMemo(() => {
    const tokens: Token[] = [];
    const bodies: { victim: string; room: string; reported?: boolean }[] = [];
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
    return { tokens, bodies, visibleRooms: visible, silhouettes };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, god]);

  const slots = useMemo(() => {
    const byRoom = new Map<string, Token[]>();
    for (const t of tokens) {
      if (!ROOMS[t.room]) continue;
      byRoom.set(t.room, [...(byRoom.get(t.room) ?? []), t]);
    }
    const pos = new Map<string, { x: number; y: number }>();
    for (const [room, list] of byRoom) {
      const r = ROOMS[room];
      const cols = Math.min(list.length, room === "cafeteria" || room === "storage" ? 5 : 4);
      list.forEach((t, i) => {
        const row = Math.floor(i / cols);
        const inRow = Math.min(cols, list.length - row * cols);
        const col = i % cols;
        pos.set(t.sid, { x: r.x + (col - (inRow - 1) / 2) * 34, y: r.y + 12 + row * 32 });
      });
    }
    return pos;
  }, [tokens]);

  const sab = pb.active_sabotage as { type?: string } | null;
  const lightsOut = !!view?.ui_hints?.lights_out || sab?.type === "lights_out";
  const meltdown = sab?.type === "reactor_meltdown";
  const overflow: Record<string, number> = pb.shared_overflow_tasks_by_room ?? {};
  const camWatchers: string[] = ps.active_cam_watchers ?? [];
  const camRed = camWatchers.length > 0 || !!ps.local_perception?.cam_red_light;
  const monitored: string[] = view?.ui_hints?.map?.monitored_rooms ?? ["cafeteria", "storage", "reactor"];
  const myRoom = ps.self?.room as string | undefined;
  const dim = god ? new Set<string>() : new Set(Object.keys(ROOMS).filter((r) => !visibleRooms.has(r)));

  const trails: { sid: string; from: string; to: string; mode: string }[] = god ? ps.move_trails_last_round ?? [] : [];

  return (
    <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" style={{ width: "100%", height: "100%", display: "block" }} role="img" aria-label="飞船地图">
      <ShipOutline view={view} dimRooms={dim} roomFill={(id) => (id === myRoom ? "#fbefe8" : undefined)} />

      {/* last-round trails */}
      {trails.map((t, i) =>
        ROOMS[t.from] && ROOMS[t.to] && t.from !== t.to ? (
          <motion.path
            key={`tr-${t.sid}-${i}`}
            d={t.mode === "vent" ? ventCurve(t.from, t.to, 30) : `M ${ROOMS[t.from].x} ${ROOMS[t.from].y} L ${ROOMS[t.to].x} ${ROOMS[t.to].y}`}
            fill="none"
            stroke={t.mode === "vent" ? "#7b6ba8" : seatMap.get(t.sid)?.avatar_color ?? "#6b6a64"}
            strokeWidth="2.5"
            strokeDasharray={t.mode === "vent" ? "4 5" : undefined}
            initial={{ pathLength: 0, opacity: 0.8 }}
            animate={{ pathLength: 1, opacity: 0.35 }}
            transition={{ duration: 1.1, ease: "easeOut" }}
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

      {/* room labels & fixtures */}
      {Object.entries(ROOMS).map(([id, r]) => {
        const meta = topo.rooms[id] ?? {};
        const left = r.x - r.w / 2;
        const top = r.y - r.h / 2;
        return (
          <g key={`l-${id}`} opacity={dim.has(id) ? 0.5 : 1}>
            <text x={left + 16} y={top + 26} fill="#141413" fontSize="16" fontWeight="500" fontFamily="var(--serif)">
              {roomName(view, id)}
            </text>
            <text x={left + 16} y={top + 42} fill="#9c9a92" fontSize="9.5" fontFamily="var(--mono)" letterSpacing="0.08em">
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
              <text key={k} x={left + r.w - 14} y={top + 42 + k * 12} textAnchor="end" fontSize="10" fill="#6b6a64">
                {tag as string}
              </text>
            ))}
            {meta.vent_net && (
              <g transform={`translate(${left + 18}, ${top + r.h - 18})`}>
                <rect x="-7" y="-5" width="14" height="10" rx="2.5" fill="none" stroke="rgba(123,107,168,0.7)" />
                <line x1="-4" x2="-4" y1="-3" y2="3" stroke="rgba(123,107,168,0.7)" />
                <line x1="0" x2="0" y1="-3" y2="3" stroke="rgba(123,107,168,0.7)" />
                <line x1="4" x2="4" y1="-3" y2="3" stroke="rgba(123,107,168,0.7)" />
              </g>
            )}
            {overflow[id] ? (
              <g transform={`translate(${left + r.w - 18}, ${top + r.h - 16})`}>
                <rect x="-36" y="-10" width="40" height="18" rx="5" fill="#eaeedf" />
                <text x="-16" y="3" textAnchor="middle" fontSize="10.5" fill="#4f6b33">
                  +{overflow[id]} 应急
                </text>
              </g>
            ) : null}
          </g>
        );
      })}

      {/* bodies */}
      {bodies.map((b, i) => {
        const r = ROOMS[b.room];
        if (!r) return null;
        const s = seatMap.get(b.victim);
        const x = r.x + r.w / 2 - 30 - i * 4;
        const y = r.y - r.h / 2 + 52;
        return (
          <motion.g key={`b-${b.victim}`} initial={{ scale: 0, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} transition={{ type: "spring", stiffness: 300, damping: 14 }} style={{ originX: `${x}px`, originY: `${y}px` }}>
            <circle cx={x} cy={y} r="11" fill="#f6e2dd" stroke={s?.avatar_color ?? "#999"} strokeWidth="1.5" strokeDasharray="3 3" />
            <text x={x} y={y + 4} textAnchor="middle" fontSize="11" fill="#b5453a" fontWeight="700">
              ✕
            </text>
            {b.reported && (
              <text x={x} y={y + 24} textAnchor="middle" fontSize="9" fill="#b5453a">
                已报告
              </text>
            )}
          </motion.g>
        );
      })}

      {/* pending plans (god) */}
      {god &&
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
              {ACTION_TAG[p.room_action] ? (
                // centred just below the acting token; the arrow already shows the destination
                <g transform={`translate(${from.x}, ${from.y + 26})`}>
                  <rect x={-(ACTION_TAG[p.room_action].length * 10 + 8) / 2} y="-7" width={ACTION_TAG[p.room_action].length * 10 + 8} height="14" rx="3.5" fill={p.room_action === "kill" || p.room_action === "sheriff_shoot" ? "#b5453a" : "#141413"} />
                  <text x="0" y="3.2" textAnchor="middle" fontSize="9.5" fill="#faf9f5">
                    {ACTION_TAG[p.room_action]}
                  </text>
                </g>
              ) : null}
            </g>
          );
        })}

      {/* blinded silhouettes */}
      {silhouettes && (
        <text x={ROOMS[silhouettes.room].x} y={ROOMS[silhouettes.room].y + 50} textAnchor="middle" fill="#6b6a64" fontSize="12">
          黑暗中有 {silhouettes.n} 个人影
        </text>
      )}

      {/* tokens */}
      {tokens.map((t) => {
        const pos = slots.get(t.sid);
        const s = seatMap.get(t.sid);
        if (!pos || !s) return null;
        const role = ps.all_seats?.[t.sid]?.role as string | undefined;
        const pres = presences[t.sid]?.state;
        const isFocus = focusSeat === t.sid;
        const isMe = ps.self?.seat_id === t.sid;
        return (
          <motion.g
            key={`tk-${t.sid}`}
            initial={false}
            animate={{ x: pos.x, y: pos.y }}
            transition={{ type: "spring", stiffness: 90, damping: 16, mass: 1 }}
            style={{ cursor: "pointer" }}
            onClick={() => onFocusSeat(isFocus ? null : t.sid)}
          >
            {pres === "thinking" && (
              <motion.circle r="15" fill="none" stroke={s.avatar_color} strokeWidth="2" initial={{ r: 15, opacity: 0.8 }} animate={{ r: 24, opacity: 0 }} transition={{ duration: 1.4, repeat: Infinity, ease: "easeOut" }} />
            )}
            {reveal && role && <circle r="19" fill="none" stroke={ROLE[role]?.color ?? "#fff"} strokeWidth={role === "impostor" ? 2.5 : 1.5} strokeDasharray={role === "impostor" ? "4 3" : undefined} opacity="0.95" />}
            {(isFocus || isMe) && <circle r="22" fill="none" stroke={isMe ? "#d97757" : "#141413"} strokeWidth="1.6" opacity="0.8" />}
            <circle r="14.5" fill={s.avatar_color} opacity={t.ghost ? 0.5 : 1} stroke="#ffffff" strokeWidth="2.5" style={{ filter: "drop-shadow(0 2px 3px rgba(20,20,19,0.18))" }} />
            <text y="4.5" textAnchor="middle" fontSize="12.5" fontWeight="600" fill="#ffffff">
              {s.display_name.charAt(0).toUpperCase()}
            </text>
          </motion.g>
        );
      })}
      <defs>
        <radialGradient id="tokSheen" cx="0.35" cy="0.3" r="0.7">
          <stop offset="0" stopColor="rgba(255,255,255,0.55)" />
          <stop offset="0.6" stopColor="rgba(255,255,255,0)" />
        </radialGradient>
        <radialGradient id="darkness" cx="0.5" cy="0.5" r="0.75">
          <stop offset="0.25" stopColor="rgba(20,20,19,0)" />
          <stop offset="1" stopColor="rgba(20,20,19,0.5)" />
        </radialGradient>
      </defs>
      {lightsOut && <path d={HULL} fill="url(#darkness)" pointerEvents="none" />}
    </svg>
  );
}

export { ROOM_ZH };
