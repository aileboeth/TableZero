import { AnimatePresence, motion } from "motion/react";
import { useMemo } from "react";
import type { Presence, SeatInfo, ViewProjection } from "../../shell/api/types";
import { useSpeakingSeat } from "../../shell/ui/audio";
import { spring } from "../../shell/ui/motion";
import { CAUSE_ZH, ROLE, WIN_COND_ZH, deathRecord, formatRoleRecipe, isDead, seatRole } from "./labels";

export const TABLE_W = 880;
export const TABLE_H = 620;
const CX = 440;
const CY = 310;

/** Crisp geometric role glyph — strictly flat hairline SVG, zero emojis or gradients. */
export function RoleGlyph({ role, size = 14, color = "currentColor" }: { role?: string; size?: number; color?: string }) {
  const stroke = color;
  switch (role) {
    case "werewolf":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true">
          <path d="M3.5 14.5L4.8 4L8.2 8.2L9 7.4L9.8 8.2L13.2 4L14.5 14.5L9 16L3.5 14.5Z" stroke={stroke} strokeWidth="1.5" strokeLinejoin="round" />
          <path d="M6.6 10.8L8 12.1M11.4 10.8L10 12.1" stroke={stroke} strokeWidth="1.4" strokeLinecap="round" />
        </svg>
      );
    case "seer":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true">
          <path d="M2 9C4.2 5.6 6.7 4.2 9 4.2C11.3 4.2 13.8 5.6 16 9C13.8 12.4 11.3 13.8 9 13.8C6.7 13.8 4.2 12.4 2 9Z" stroke={stroke} strokeWidth="1.5" />
          <circle cx="9" cy="9" r="2.2" stroke={stroke} strokeWidth="1.5" />
        </svg>
      );
    case "witch":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true">
          <path d="M7 3H11M8 3V6.4L4.4 12.2C3.8 13.2 4.5 14.6 5.7 14.6H12.3C13.5 14.6 14.2 13.2 13.6 12.2L10 6.4V3" stroke={stroke} strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M5.6 11.2H12.4" stroke={stroke} strokeWidth="1.3" strokeLinecap="round" />
        </svg>
      );
    case "hunter":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true">
          <circle cx="9" cy="9" r="5.5" stroke={stroke} strokeWidth="1.4" />
          <path d="M9 1.8V5.2M9 12.8V16.2M1.8 9H5.2M12.8 9H16.2" stroke={stroke} strokeWidth="1.4" strokeLinecap="round" />
          <circle cx="9" cy="9" r="1.2" fill={stroke} />
        </svg>
      );
    case "guard":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true">
          <path d="M9 2.5L14.5 4.8V9.4C14.5 12.6 12.1 14.9 9 16C5.9 14.9 3.5 12.6 3.5 9.4V4.8L9 2.5Z" stroke={stroke} strokeWidth="1.5" strokeLinejoin="round" />
          <path d="M9 5.6V12.6M6.4 8.8H11.6" stroke={stroke} strokeWidth="1.3" strokeLinecap="round" />
        </svg>
      );
    case "idiot":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true">
          <path d="M9 2.6L14.6 9L9 15.4L3.4 9L9 2.6Z" stroke={stroke} strokeWidth="1.5" strokeLinejoin="round" />
          <circle cx="9" cy="9" r="1.7" stroke={stroke} strokeWidth="1.3" />
        </svg>
      );
    default:
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true">
          <circle cx="9" cy="9" r="5.6" stroke={stroke} strokeWidth="1.5" />
          <circle cx="9" cy="9" r="1.8" fill={stroke} />
        </svg>
      );
  }
}

/** Sheriff five-point seal icon (inline HTML or SVG compatible) */
export function SheriffBadgeIcon({ size = 14 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <circle cx="9" cy="9" r="7.5" fill="#fdf6e7" stroke="#b7791f" strokeWidth="1.3" />
      <path
        d="M9 3.4L10.45 6.85L14.15 7.15L11.35 9.6L12.2 13.25L9 11.3L5.8 13.25L6.65 9.6L3.85 7.15L7.55 6.85L9 3.4Z"
        fill="#b7791f"
      />
    </svg>
  );
}

interface SeatCoord {
  sid: string;
  no: number;
  x: number;
  y: number;
  angle: number;
}

function computeSeatCoords(order: string[], rx = 286, ry = 216): SeatCoord[] {
  const n = Math.max(1, order.length);
  return order.map((sid, i) => {
    // Start at top-left / 12 o'clock clockwise so 1号 sits at top
    const angle = -Math.PI / 2 + (i * 2 * Math.PI) / n;
    return {
      sid,
      no: i + 1,
      x: CX + Math.cos(angle) * rx,
      y: CY + Math.sin(angle) * ry,
      angle,
    };
  });
}

function shortLabel(s: string, maxUnits = 11): string {
  let w = 0;
  let out = "";
  for (const ch of s) {
    w += ch.charCodeAt(0) > 255 ? 2 : 1.1;
    if (w > maxUnits) return `${out}…`;
    out += ch;
  }
  return out;
}

interface TableArc {
  key: string;
  from: string | null; // null = from center dial (e.g. collective wolf target)
  to: string;
  color: string;
  dashed?: boolean;
  label?: string;
  bend?: number;
}

function arcPath(a: { x: number; y: number }, b: { x: number; y: number }, bend = 28) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const dist = Math.hypot(dx, dy) || 1;
  // Pull slightly inward toward table center for clean readability
  const mx = (a.x + b.x) / 2;
  const my = (a.y + b.y) / 2;
  const pullX = (CX - mx) * 0.24 + (-dy / dist) * bend;
  const pullY = (CY - my) * 0.24 + (dx / dist) * bend;
  const qx = mx + pullX;
  const qy = my + pullY;

  // Trim start & end so arrowheads sit cleanly outside avatar rings
  const trimStart = a.x === CX && a.y === CY ? 58 : 30;
  const trimEnd = 34;
  const sDx = qx - a.x;
  const sDy = qy - a.y;
  const sLen = Math.hypot(sDx, sDy) || 1;
  const sx = a.x + (sDx / sLen) * trimStart;
  const sy = a.y + (sDy / sLen) * trimStart;

  const eDx = b.x - qx;
  const eDy = b.y - qy;
  const eLen = Math.hypot(eDx, eDy) || 1;
  const ex = b.x - (eDx / eLen) * trimEnd;
  const ey = b.y - (eDy / eLen) * trimEnd;

  // Midpoint on quadratic bezier t=0.5
  const lx = 0.25 * sx + 0.5 * qx + 0.25 * ex;
  const ly = 0.25 * sy + 0.5 * qy + 0.25 * ey;
  return { d: `M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${qx.toFixed(1)} ${qy.toFixed(1)} ${ex.toFixed(1)} ${ey.toFixed(1)}`, lx, ly };
}

/** Decorative static council table outline (also used by Lobby Emblem) */
export function CouncilOutline({ isNight = false }: { isNight?: boolean }) {
  const matFill = isNight ? "#edebe1" : "#faf9f5";
  const outerRing = isNight ? "#e3e0d3" : "#f2efe7";
  const surface = isNight ? "#f6f4ec" : "#ffffff";
  const line = isNight ? "#d1cec0" : "#dedad0";
  const accentStroke = isNight ? "#5d6a78" : "#d97757";

  return (
    <g>
      <rect x="16" y="14" width={TABLE_W - 32} height={TABLE_H - 28} rx="24" fill={matFill} stroke={line} strokeWidth="1" />
      {/* Corner editorial registration marks */}
      <path d="M 38 50 V 34 H 54 M 842 50 V 34 H 826 M 38 570 V 586 H 54 M 842 570 V 586 H 826" stroke={line} strokeWidth="1.2" fill="none" />
      {/* Outer seating track */}
      <ellipse cx={CX} cy={CY} rx="292" ry="220" fill="none" stroke={line} strokeWidth="1" strokeDasharray="3 6" />
      {/* Council oak & linen table */}
      <ellipse cx={CX} cy={CY} rx="212" ry="156" fill={outerRing} stroke={line} strokeWidth="1.4" />
      <ellipse cx={CX} cy={CY} rx="194" ry="140" fill={surface} stroke={line} strokeWidth="1" />
      {/* Compass cardinal ticks */}
      {[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11].map((i) => {
        const a = (i * Math.PI) / 6;
        const major = i % 3 === 0;
        const r1 = major ? 178 : 185;
        const r2 = 193;
        return (
          <line
            key={i}
            x1={CX + Math.cos(a) * r1}
            y1={CY + Math.sin(a) * (r1 * 0.72)}
            x2={CX + Math.cos(a) * r2}
            y2={CY + Math.sin(a) * (r2 * 0.72)}
            stroke={major ? accentStroke : line}
            strokeWidth={major ? "1.5" : "1"}
            opacity={major ? 0.65 : 0.8}
          />
        );
      })}
      {/* Inner astrolabe ring */}
      <circle cx={CX} cy={CY} r="68" fill={matFill} stroke={line} strokeWidth="1.2" />
      <circle cx={CX} cy={CY} r="62" fill="none" stroke={accentStroke} strokeWidth="0.9" strokeDasharray="2 4" opacity="0.55" />
    </g>
  );
}

export function VillageTable({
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
  pendingActions: Record<string, { action_type: string; payload: Record<string, unknown> } | null>;
  focusSeat: string | null;
  onFocusSeat: (sid: string | null) => void;
  reveal: boolean;
}) {
  const speakingSeat = useSpeakingSeat();
  const pb = view?.public_board ?? {};
  const ps = view?.private_state ?? {};
  const god = viewer === "god" && !!ps.all_seats;
  const isNight = pb.time_of_day === "night";
  const isAfter = pb.time_of_day === "after" || view?.phase_id === "post_game_chat" || view?.phase_id === "game_over";

  const order: string[] = useMemo(() => {
    if (Array.isArray(pb.seat_order) && pb.seat_order.length > 0) return pb.seat_order;
    return seats.map((s) => s.seat_id);
  }, [pb.seat_order, seats]);

  const coords = useMemo(() => computeSeatCoords(order, order.length >= 10 ? 302 : 286, order.length >= 10 ? 226 : 214), [order]);
  const coordMap = useMemo(() => new Map(coords.map((c) => [c.sid, c])), [coords]);
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);

  const arcs: TableArc[] = useMemo(() => {
    const list: TableArc[] = [];
    if (!view) return list;
    const phase = view.phase_id ?? "";

    // 1. Night intentions in God view (or Wolf votes in Wolf view)
    if (isNight) {
      if (god && ps.night_intentions) {
        const ni = ps.night_intentions;
        const wVotes: Record<string, string | null> = ni.wolf_votes ?? {};
        for (const [wolfSid, tgt] of Object.entries(wVotes)) {
          if (tgt && coordMap.has(wolfSid) && coordMap.has(tgt)) {
            list.push({ key: `wv-${wolfSid}-${tgt}`, from: wolfSid, to: tgt, color: "#b5453a", dashed: true, bend: 18 });
          }
        }
        if (ni.wolf_target && coordMap.has(ni.wolf_target)) {
          list.push({ key: `wk-${ni.wolf_target}`, from: null, to: ni.wolf_target, color: "#b5453a", label: "狼刀", bend: -16 });
        }
        if (ni.guard_target && coordMap.has(ni.guard_target)) {
          const guardSid = Object.entries<any>(ps.all_seats ?? {}).find(([, v]) => v?.role === "guard")?.[0] ?? null;
          list.push({ key: `gd-${ni.guard_target}`, from: guardSid, to: ni.guard_target, color: "#4a7873", label: "守护", bend: 24 });
        }
        const seerTgt = typeof ni.seer_check === "string" ? ni.seer_check : ni.seer_check?.target;
        if (seerTgt && coordMap.has(seerTgt)) {
          const seerSid =
            (typeof ni.seer_check === "object" ? ni.seer_check?.seer : null) ??
            Object.entries<any>(ps.all_seats ?? {}).find(([, v]) => v?.role === "seer")?.[0] ??
            null;
          list.push({ key: `sr-${seerTgt}`, from: seerSid, to: seerTgt, color: "#3e6a99", dashed: true, label: "查验", bend: -26 });
        }
        if (ni.witch_action === "save" && (ni.witch_target || ni.wolf_target)) {
          const savedTgt = ni.witch_target ?? ni.wolf_target;
          if (savedTgt && coordMap.has(savedTgt)) {
            const witchSid = Object.entries<any>(ps.all_seats ?? {}).find(([, v]) => v?.role === "witch")?.[0] ?? null;
            list.push({ key: `ws-${savedTgt}`, from: witchSid, to: savedTgt, color: "#5e7a3e", label: "解药", bend: 30 });
          }
        } else if (ni.witch_action === "poison" && ni.witch_target && coordMap.has(ni.witch_target)) {
          const witchSid = Object.entries<any>(ps.all_seats ?? {}).find(([, v]) => v?.role === "witch")?.[0] ?? null;
          list.push({ key: `wp-${ni.witch_target}`, from: witchSid, to: ni.witch_target, color: "#7b6ba8", label: "毒药", bend: -30 });
        }
      } else if (!god && ps.wolf_votes_tonight) {
        for (const [wolfSid, tgt] of Object.entries<string | null>(ps.wolf_votes_tonight)) {
          if (tgt && coordMap.has(wolfSid) && coordMap.has(tgt)) {
            list.push({ key: `swv-${wolfSid}-${tgt}`, from: wolfSid, to: tgt, color: "#b5453a", dashed: true, label: "刀票", bend: 18 });
          }
        }
      }
    }

    // 2. Live pending actions in God view (unsettled simultaneous votes/targets)
    if (god && pendingActions) {
      for (const [sid, act] of Object.entries(pendingActions)) {
        if (!act || !coordMap.has(sid)) continue;
        const p = act.payload ?? {};
        const tgt = (p.target ?? p.suggest_target ?? p.call_vote_target) as string | undefined | null;
        if (tgt && coordMap.has(tgt) && !list.some((a) => a.from === sid && a.to === tgt)) {
          const isKill = act.action_type === "wolf_kill" || act.action_type === "wolf_discuss";
          list.push({
            key: `pend-${sid}-${tgt}`,
            from: sid,
            to: tgt,
            color: isKill ? "#b5453a" : "#d97757",
            dashed: true,
            bend: 14,
          });
        }
      }
    }

    // 3. During speech phases, highlight latest call_vote_target ("归票")
    if (/day_speech|day_pk_speech/.test(phase) && Array.isArray(pb.day_speeches) && pb.day_speeches.length > 0) {
      const curRoundSpeeches = pb.day_speeches.filter((sp: any) => sp.round === pb.round && sp.call_vote_target);
      const latest = curRoundSpeeches[curRoundSpeeches.length - 1];
      if (latest?.seat_id && latest?.call_vote_target && coordMap.has(latest.seat_id) && coordMap.has(latest.call_vote_target)) {
        list.push({
          key: `call-${latest.seat_id}-${latest.call_vote_target}`,
          from: latest.seat_id,
          to: latest.call_vote_target,
          color: "#d97757",
          dashed: true,
          label: "号票",
          bend: 20,
        });
      }
    }

    // 4. During PK speech or right after a vote in the same round, show latest non-anonymous vote arrows if in vote/pk phase
    if (/sheriff_pk_speech|day_pk_speech/.test(phase) && Array.isArray(pb.vote_history) && pb.vote_history.length > 0) {
      const lastVote = pb.vote_history[pb.vote_history.length - 1];
      if (lastVote && lastVote.round === pb.round && !lastVote.anonymous && lastVote.votes) {
        for (const [voter, tgt] of Object.entries<string | null>(lastVote.votes)) {
          if (tgt && coordMap.has(voter) && coordMap.has(tgt)) {
            list.push({
              key: `vh-${voter}-${tgt}`,
              from: voter,
              to: tgt,
              color: voter === lastVote.sheriff_seat ? "#b7791f" : "#9c9a92",
              dashed: true,
              bend: 12,
            });
          }
        }
      }
    }

    return list;
  }, [view, isNight, god, ps, pendingActions, pb.day_speeches, pb.round, pb.vote_history, coordMap]);

  const aliveCount = Array.isArray(pb.alive_seats) ? pb.alive_seats.length : seats.filter((s) => !isDead(view, s.seat_id)).length;
  const recipe = formatRoleRecipe(pb.role_counts);
  const winZh = WIN_COND_ZH[pb.win_condition] ?? "";
  const sheriffSeat: string | null = pb.sheriff_seat ?? null;
  const curSpeaker: string | null = pb.current_speaker ?? null;
  const pkSet = new Set<string>(pb.pk_candidates ?? []);
  const candSet = new Set<string>(pb.sheriff_candidates ?? []);
  const quitSet = new Set<string>(pb.quit_candidates ?? []);
  const idiotSet = new Set<string>(pb.revealed_idiots ?? []);

  return (
    <svg
      viewBox={`0 0 ${TABLE_W} ${TABLE_H}`}
      style={{ width: "100%", height: "100%", display: "block", userSelect: "none" }}
      onClick={() => focusSeat && onFocusSeat(null)}
    >
      <defs>
        {[
          { id: "ww-arr-red", c: "#b5453a" },
          { id: "ww-arr-clay", c: "#d97757" },
          { id: "ww-arr-teal", c: "#4a7873" },
          { id: "ww-arr-blue", c: "#3e6a99" },
          { id: "ww-arr-olive", c: "#5e7a3e" },
          { id: "ww-arr-vio", c: "#7b6ba8" },
          { id: "ww-arr-gold", c: "#b7791f" },
          { id: "ww-arr-muted", c: "#9c9a92" },
        ].map((m) => (
          <marker key={m.id} id={m.id} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
            <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill={m.c} />
          </marker>
        ))}
      </defs>

      <CouncilOutline isNight={isNight} />

      {/* Center sun/moon dial + round summary */}
      <g>
        {/* Celestial geometric emblem */}
        {isNight ? (
          <g transform={`translate(${CX}, ${CY - 36})`}>
            <path
              d="M 4 -9 A 9.5 9.5 0 1 0 11 4 A 7.5 7.5 0 1 1 4 -9 Z"
              fill="none"
              stroke="#5d6a78"
              strokeWidth="1.5"
              strokeLinejoin="round"
            />
            <circle cx="-8" cy="-5" r="1" fill="#5d6a78" />
            <circle cx="9" cy="-6" r="1.1" fill="#5d6a78" />
          </g>
        ) : isAfter ? (
          <g transform={`translate(${CX}, ${CY - 36})`}>
            <polygon points="0,-9 2.4,-2.6 9.2,-2.2 3.8,2.1 5.6,8.8 0,4.9 -5.6,8.8 -3.8,2.1 -9.2,-2.2 -2.4,-2.6" fill="none" stroke="#d97757" strokeWidth="1.4" />
          </g>
        ) : (
          <g transform={`translate(${CX}, ${CY - 36})`}>
            <circle cx="0" cy="0" r="5.5" fill="none" stroke="#d97757" strokeWidth="1.5" />
            {[0, 45, 90, 135, 180, 225, 270, 315].map((deg) => {
              const rad = (deg * Math.PI) / 180;
              return (
                <line
                  key={deg}
                  x1={Math.cos(rad) * 8}
                  y1={Math.sin(rad) * 8}
                  x2={Math.cos(rad) * 11}
                  y2={Math.sin(rad) * 11}
                  stroke="#d97757"
                  strokeWidth="1.3"
                  strokeLinecap="round"
                />
              );
            })}
          </g>
        )}

        <text
          x={CX}
          y={CY - 8}
          textAnchor="middle"
          style={{ fontFamily: "var(--serif)", fontSize: 19, fontWeight: 600, fill: "#141413", letterSpacing: "0.02em" }}
        >
          {pb.round ? `第 ${pb.round} ${isNight ? "夜" : isAfter ? "局·终章" : "天"}` : "暗夜圆桌"}
        </text>
        <text x={CX} y={CY + 13} textAnchor="middle" style={{ fontSize: 12, fontWeight: 600, fill: isNight ? "#5d6a78" : "#c6613f" }}>
          {view?.phase_label ?? pb.phase_label ?? "等待入座"}
        </text>
        <text x={CX} y={CY + 32} textAnchor="middle" style={{ fontFamily: "var(--mono)", fontSize: 11, fill: "#6b6a64" }}>
          存活 {aliveCount}/{order.length || seats.length}
          {winZh ? ` · ${winZh}` : ""}
        </text>
        {recipe && (
          <text x={CX} y={CY + 88} textAnchor="middle" style={{ fontSize: 11, fill: "#6b6a64", letterSpacing: "0.02em" }}>
            板子：{recipe}
          </text>
        )}
      </g>

      {/* Action / Vote Bezier Arcs */}
      <AnimatePresence>
        {arcs.map((a) => {
          const fromPt = a.from ? coordMap.get(a.from) : { x: CX, y: CY };
          const toPt = coordMap.get(a.to);
          if (!fromPt || !toPt) return null;
          const { d, lx, ly } = arcPath(fromPt, toPt, a.bend ?? 22);
          const markerId =
            a.color === "#b5453a"
              ? "ww-arr-red"
              : a.color === "#4a7873"
                ? "ww-arr-teal"
                : a.color === "#3e6a99"
                  ? "ww-arr-blue"
                  : a.color === "#5e7a3e"
                    ? "ww-arr-olive"
                    : a.color === "#7b6ba8"
                      ? "ww-arr-vio"
                      : a.color === "#b7791f"
                        ? "ww-arr-gold"
                        : a.color === "#9c9a92"
                          ? "ww-arr-muted"
                          : "ww-arr-clay";
          return (
            <motion.g key={a.key} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
              <path
                d={d}
                fill="none"
                stroke={a.color}
                strokeWidth={a.label ? 1.8 : 1.35}
                strokeDasharray={a.dashed ? "5 5" : undefined}
                markerEnd={`url(#${markerId})`}
                opacity={0.86}
              />
              {a.label && (
                <g transform={`translate(${lx.toFixed(1)}, ${ly.toFixed(1)})`}>
                  <rect x="-18" y="-9" width="36" height="18" rx="9" fill="#ffffff" stroke={a.color} strokeWidth="1" />
                  <text x="0" y="3.8" textAnchor="middle" style={{ fontSize: 10, fontWeight: 600, fill: a.color }}>
                    {a.label}
                  </text>
                </g>
              )}
            </motion.g>
          );
        })}
      </AnimatePresence>

      {/* Circular Seats (6..12) */}
      {coords.map((c) => {
        const seat = seatMap.get(c.sid);
        const dead = isDead(view, c.sid);
        const rec = dead ? deathRecord(view, c.sid) : null;
        const role = seatRole(view, c.sid);
        const isWolfMate = Array.isArray(ps.teammates) && ps.teammates.includes(c.sid);
        const isIdiotFlip = idiotSet.has(c.sid);
        const canSeeRole =
          (god && reveal) ||
          viewer === c.sid ||
          isWolfMate ||
          isIdiotFlip ||
          !!pb.final_roles;
        const roleMeta = role && canSeeRole ? ROLE[role] : undefined;
        const isSheriff = sheriffSeat === c.sid && !dead;
        const isSpeaker = curSpeaker === c.sid;
        const isSpeakingVoice = speakingSeat === c.sid;
        const isFocused = focusSeat === c.sid;
        const isPk = pkSet.has(c.sid);
        const isCand = /sheriff_/.test(view?.phase_id ?? "") && candSet.has(c.sid) && !quitSet.has(c.sid);
        const isThinking = presences[c.sid]?.state === "thinking";
        const avatarColor = seat?.avatar_color ?? "#8c8980";
        const initial = (seat?.display_name ?? c.sid).trim().slice(0, 1).toUpperCase();

        return (
          <g
            key={c.sid}
            transform={`translate(${c.x.toFixed(1)}, ${c.y.toFixed(1)})`}
            style={{ cursor: "pointer" }}
            onClick={(ev) => {
              ev.stopPropagation();
              onFocusSeat(isFocused ? null : c.sid);
            }}
          >
            {/* Active Speaker / Focus / PK halo */}
            {(isSpeaker || isFocused || isPk) && (
              <motion.circle
                r="31"
                fill="none"
                stroke={isSpeaker ? "#d97757" : isPk ? "#b7791f" : "#141413"}
                strokeWidth={isSpeaker ? 2.2 : 1.5}
                strokeDasharray={isFocused && !isSpeaker ? "4 3" : undefined}
                initial={{ scale: 0.9, opacity: 0 }}
                animate={{ scale: isSpeaker ? [1, 1.06, 1] : 1, opacity: 1 }}
                transition={isSpeaker ? { duration: 1.8, repeat: Infinity, ease: "easeInOut" } : spring.snappy}
              />
            )}

            {/* Main seat token circle */}
            <circle
              r="24"
              fill={dead ? "#ebe9e0" : "#ffffff"}
              stroke={dead ? "#cdc9bc" : roleMeta ? roleMeta.color : avatarColor}
              strokeWidth={viewer === c.sid ? 2.4 : 1.8}
            />
            <circle r="19.5" fill={dead ? "#dad7cc" : avatarColor} opacity={dead ? 0.55 : 0.92} />

            {/* Initial or dead cross hairline */}
            <text
              x="0"
              y="5.5"
              textAnchor="middle"
              style={{
                fontSize: 15,
                fontWeight: 700,
                fill: dead ? "#6b6a64" : "#ffffff",
                pointerEvents: "none",
              }}
            >
              {initial}
            </text>
            {dead && (
              <path d="M -13 -13 L 13 13 M 13 -13 L -13 13" stroke="#b5453a" strokeWidth="1.6" strokeLinecap="round" opacity="0.75" />
            )}

            {/* Top-left Seat Number Medallion (1..12) */}
            <g transform="translate(-21, -19)">
              <circle r="10" fill={viewer === c.sid ? "#141413" : "#faf9f5"} stroke="#cfc9bb" strokeWidth="1.1" />
              <text
                x="0"
                y="3.6"
                textAnchor="middle"
                style={{
                  fontFamily: "var(--mono)",
                  fontSize: 10.5,
                  fontWeight: 700,
                  fill: viewer === c.sid ? "#faf9f5" : "#141413",
                }}
              >
                {c.no}
              </text>
            </g>

            {/* Top-right Sheriff Star Seal */}
            {isSheriff && (
              <g transform="translate(20, -20)">
                <circle r="11" fill="#fdf6e7" stroke="#b7791f" strokeWidth="1.3" />
                <path
                  d="M0 -6.2L1.6 -2.2L5.9 -1.9L2.6 0.9L3.6 5.1L0 2.8L-3.6 5.1L-2.6 0.9L-5.9 -1.9L-1.6 -2.2Z"
                  fill="#b7791f"
                />
              </g>
            )}

            {/* Sheriff Candidate / PK / Thinking / Voice badge at top-right if not sheriff */}
            {!isSheriff && (isCand || isPk || isThinking || isSpeakingVoice) && (
              <g transform="translate(22, -20)">
                <rect x="-15" y="-8.5" width="30" height="17" rx="8.5" fill="#ffffff" stroke={isPk ? "#b7791f" : isCand ? "#3e6a99" : "#d97757"} strokeWidth="1.1" />
                <text
                  x="0"
                  y="3.5"
                  textAnchor="middle"
                  style={{ fontSize: 9.5, fontWeight: 700, fill: isPk ? "#b7791f" : isCand ? "#3e6a99" : "#c6613f" }}
                >
                  {isSpeakingVoice ? "朗读" : isPk ? "PK" : isCand ? "上警" : "思考"}
                </text>
              </g>
            )}

            {/* Nameplate below token */}
            <g transform="translate(0, 36)">
              <rect x="-48" y="-10" width="96" height="20" rx="10" fill="#ffffff" stroke="#e2dfd4" strokeWidth="1" />
              <text
                x="0"
                y="3.8"
                textAnchor="middle"
                style={{
                  fontSize: 11,
                  fontWeight: viewer === c.sid ? 700 : 600,
                  fill: dead ? "#8c8980" : "#141413",
                }}
              >
                {shortLabel(seat?.display_name ?? c.sid, 11)}
              </text>
            </g>

            {/* Role / Status sub-pill below nameplate */}
            {(roleMeta || dead || isIdiotFlip) && (
              <g transform="translate(0, 56)">
                <rect
                  x="-38"
                  y="-8.5"
                  width="76"
                  height="17"
                  rx="8.5"
                  fill={dead ? "#f0eee6" : "#fdfcf9"}
                  stroke={roleMeta ? roleMeta.color : "#d9d6ca"}
                  strokeWidth="1"
                />
                <text
                  x="0"
                  y="3.5"
                  textAnchor="middle"
                  style={{
                    fontSize: 9.8,
                    fontWeight: 600,
                    fill: roleMeta ? roleMeta.color : "#6b6a64",
                  }}
                >
                  {dead
                    ? `${roleMeta ? `${roleMeta.short}·` : ""}${CAUSE_ZH[(god && reveal && rec?.trueCause) || rec?.cause || ""]?.slice(0, 4) ?? "已出局"}`
                    : isIdiotFlip
                      ? "白痴·免死"
                      : roleMeta?.zh ?? ""}
                </text>
              </g>
            )}
          </g>
        );
      })}
    </svg>
  );
}
