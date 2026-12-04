import { AnimatePresence, motion } from "motion/react";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Presence, SeatInfo, ViewProjection } from "../../shell/api/types";
import { useSpeakingSeat } from "../../shell/ui/audio";
import { spring } from "../../shell/ui/motion";
import { CAUSE_ZH, ROLE, deathRecord, isDead, seatRole } from "./labels";

/** Classic fixed-size geometry (lobby emblem). The live table computes its own, see `tableGeometry`. */
export const TABLE_W = 880;
export const TABLE_H = 600;

/** Day ↔ night palette swaps cross-fade instead of snapping. */
const FADE = { transition: "fill 0.9s ease, stroke 0.9s ease" } as const;

export interface TableGeo {
  W: number;
  H: number;
  CX: number;
  CY: number;
  /** seat orbit radii */
  rx: number;
  ry: number;
  /** text / plate scale that keeps labels readable when the table renders small */
  fs: number;
}

const CLASSIC_GEO: TableGeo = { W: TABLE_W, H: TABLE_H, CX: TABLE_W / 2, CY: TABLE_H / 2, rx: 286, ry: 208, fs: 1 };

const LIVE_W = 780;

/**
 * Fit the table to its box: the viewBox height follows the box's aspect ratio (a tall
 * panel gets a rounder table instead of a thin strip with empty bands), and when the
 * whole drawing ends up rendered small the labels grow so they stay legible.
 */
function tableGeometry(boxW: number, boxH: number, seatCount: number): TableGeo {
  const W = LIVE_W;
  const aspect = boxW > 0 && boxH > 0 ? boxW / boxH : W / 600;
  const H = Math.round(Math.min(1060, Math.max(560, W / aspect)));
  const scale = boxW > 0 && boxH > 0 ? Math.min(boxW / W, boxH / H) : 1;
  const fs = Math.min(1.35, Math.max(1, 0.92 / scale));
  const big = seatCount >= 10;
  const rx = big ? 298 : 282;
  const baseRy = big ? 218 : 206;
  // bottom seats carry nameplate + role pill below the token: keep them inside the mat
  // never taller than a near-circle: a table, not an egg
  const ry = Math.min(baseRy + Math.max(-24, (H - 600) * 0.55), rx * 0.94, H / 2 - (34 + 38 * fs + 14));
  return { W, H, CX: W / 2, CY: H / 2, rx, ry, fs };
}

function useBoxSize<T extends Element>() {
  const ref = useRef<T>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => {
      const w = Math.round(e.contentRect.width);
      const h = Math.round(e.contentRect.height);
      setSize((cur) => (cur.w === w && cur.h === h ? cur : { w, h }));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return { ref, ...size };
}

/** Crisp geometric role glyph — strictly flat hairline SVG, zero emojis or gradients. */
export function RoleGlyph({ role, size = 14, color = "currentColor" }: { role?: string; size?: number; color?: string }) {
  const stroke = color;
  switch (role) {
    case "werewolf":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
          <path
            d="M3.5 14.5L4.8 4L8.2 8.2L9 7.4L9.8 8.2L13.2 4L14.5 14.5L9 16L3.5 14.5Z"
            stroke={stroke}
            strokeWidth="1.5"
            strokeLinejoin="round"
          />
          <path d="M6.6 10.8L8 12.1M11.4 10.8L10 12.1" stroke={stroke} strokeWidth="1.4" strokeLinecap="round" />
        </svg>
      );
    case "seer":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
          <path
            d="M2 9C4.2 5.6 6.7 4.2 9 4.2C11.3 4.2 13.8 5.6 16 9C13.8 12.4 11.3 13.8 9 13.8C6.7 13.8 4.2 12.4 2 9Z"
            stroke={stroke}
            strokeWidth="1.5"
          />
          <circle cx="9" cy="9" r="2.2" stroke={stroke} strokeWidth="1.5" />
        </svg>
      );
    case "witch":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
          <path
            d="M7 3H11M8 3V6.4L4.4 12.2C3.8 13.2 4.5 14.6 5.7 14.6H12.3C13.5 14.6 14.2 13.2 13.6 12.2L10 6.4V3"
            stroke={stroke}
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path d="M5.6 11.2H12.4" stroke={stroke} strokeWidth="1.3" strokeLinecap="round" />
        </svg>
      );
    case "hunter":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
          <circle cx="9" cy="9" r="5.5" stroke={stroke} strokeWidth="1.4" />
          <path d="M9 1.8V5.2M9 12.8V16.2M1.8 9H5.2M12.8 9H16.2" stroke={stroke} strokeWidth="1.4" strokeLinecap="round" />
          <circle cx="9" cy="9" r="1.2" fill={stroke} />
        </svg>
      );
    case "guard":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
          <path
            d="M9 2.5L14.5 4.8V9.4C14.5 12.6 12.1 14.9 9 16C5.9 14.9 3.5 12.6 3.5 9.4V4.8L9 2.5Z"
            stroke={stroke}
            strokeWidth="1.5"
            strokeLinejoin="round"
          />
          <path d="M9 5.6V12.6M6.4 8.8H11.6" stroke={stroke} strokeWidth="1.3" strokeLinecap="round" />
        </svg>
      );
    case "idiot":
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
          <path d="M9 2.6L14.6 9L9 15.4L3.4 9L9 2.6Z" stroke={stroke} strokeWidth="1.5" strokeLinejoin="round" />
          <circle cx="9" cy="9" r="1.7" stroke={stroke} strokeWidth="1.3" />
        </svg>
      );
    default:
      return (
        <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
          <circle cx="9" cy="9" r="5.6" stroke={stroke} strokeWidth="1.5" />
          <circle cx="9" cy="9" r="1.8" fill={stroke} />
        </svg>
      );
  }
}

/** Sheriff five-point seal icon */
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

/** Crescent moon geometric mark (strictly flat hairline SVG) */
export function MoonGlyph({ size = 16, color = "#5d6a78" }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path
        d="M11.6 3.2A6.2 6.2 0 1 0 14.8 11.8A4.9 4.9 0 1 1 11.6 3.2Z"
        stroke={color}
        strokeWidth="1.5"
        strokeLinejoin="round"
      />
      <circle cx="13.8" cy="4.4" r="0.9" fill={color} />
    </svg>
  );
}

/** Sun geometric mark */
export function SunGlyph({ size = 16, color = "#d97757" }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <circle cx="9" cy="9" r="3.4" stroke={color} strokeWidth="1.5" />
      <path
        d="M9 2.2V4M9 14V15.8M2.2 9H4M14 9H15.8M4.2 4.2L5.5 5.5M12.5 12.5L13.8 13.8M13.8 4.2L12.5 5.5M5.5 12.5L4.2 13.8"
        stroke={color}
        strokeWidth="1.35"
        strokeLinecap="round"
      />
    </svg>
  );
}

/** Ballot / vote seal mark */
export function VoteSealGlyph({ size = 16, color = "#d97757" }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <rect x="3" y="8.2" width="12" height="6.8" rx="1.6" stroke={color} strokeWidth="1.45" />
      <path d="M5.6 8.2L7.4 3.2H12.6L10.8 8.2" stroke={color} strokeWidth="1.45" strokeLinejoin="round" />
      <path d="M6.4 11.4H11.6" stroke={color} strokeWidth="1.35" strokeLinecap="round" />
    </svg>
  );
}

/** Dawn death / fallen seal mark */
export function FallenMarkGlyph({ size = 16, color = "#b5453a" }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <circle cx="9" cy="9" r="6.4" stroke={color} strokeWidth="1.45" />
      <path d="M6.2 6.2L11.8 11.8M11.8 6.2L6.2 11.8" stroke={color} strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

/** Editorial victory star mark */
export function TrophyGlyph({ size = 16, color = "#d97757" }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <polygon
        points="9,2.3 10.9,6.6 15.6,7 12,10.1 13.1,14.8 9,12.2 4.9,14.8 6,10.1 2.4,7 7.1,6.6"
        stroke={color}
        strokeWidth="1.45"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** Minimalist closed-eyelid glyph for sleeping seats at night */
export function ClosedEyeGlyph({ size = 14, color = "#7c7a72" }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path d="M3 8.5Q9 13.2 15 8.5" stroke={color} strokeWidth="1.45" strokeLinecap="round" />
      <path d="M6 10.7L4.8 12.6M9 11.4V13.6M12 10.7L13.2 12.6" stroke={color} strokeWidth="1.25" strokeLinecap="round" />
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

function computeSeatCoords(order: string[], geo: TableGeo): SeatCoord[] {
  const n = Math.max(1, order.length);
  return order.map((sid, i) => {
    const angle = -Math.PI / 2 + (i * 2 * Math.PI) / n;
    return {
      sid,
      no: i + 1,
      x: geo.CX + Math.cos(angle) * geo.rx,
      y: geo.CY + Math.sin(angle) * geo.ry,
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
  from: string | null;
  to: string;
  color: string;
  dashed?: boolean;
  label?: string;
  bend?: number;
}

function arcPath(a: { x: number; y: number }, b: { x: number; y: number }, center: { x: number; y: number }, bend = 26) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const dist = Math.hypot(dx, dy) || 1;
  const mx = (a.x + b.x) / 2;
  const my = (a.y + b.y) / 2;
  const fromCenter = a.x === center.x && a.y === center.y;
  // A chord between near-opposite seats would cut straight through the centre medallion
  // (round label + phase): swing it wide so the curve and its label pass beside it.
  const midDist = Math.hypot(center.x - mx, center.y - my);
  const throughMedallion = !fromCenter && midDist < 110;
  const sideBend = throughMedallion ? (bend < 0 ? -1 : 1) * (170 - midDist * 0.6) : bend;
  const pullToCenter = throughMedallion ? 0 : 0.24;
  const pullX = (center.x - mx) * pullToCenter + (-dy / dist) * sideBend;
  const pullY = (center.y - my) * pullToCenter + (dx / dist) * sideBend;
  const qx = mx + pullX;
  const qy = my + pullY;

  const trimStart = fromCenter ? 58 : 32;
  const trimEnd = 36;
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

  const lx = 0.25 * sx + 0.5 * qx + 0.25 * ex;
  const ly = 0.25 * sy + 0.5 * qy + 0.25 * ey;
  return {
    d: `M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${qx.toFixed(1)} ${qy.toFixed(1)} ${ex.toFixed(1)} ${ey.toFixed(1)}`,
    lx,
    ly,
  };
}

/** Decorative static council table outline (also used by Lobby Emblem) */
export function CouncilOutline({ isNight = false, geo = CLASSIC_GEO }: { isNight?: boolean; geo?: TableGeo }) {
  const { W, H, CX, CY, rx, ry } = geo;
  const matFill = isNight ? "#eae7dc" : "#faf9f5";
  const outerRing = isNight ? "#e0ddd0" : "#f0eee6";
  const surface = isNight ? "#f5f3eb" : "#ffffff";
  const line = isNight ? "#cfcbb9" : "#dedad0";
  const accentStroke = isNight ? "#5d6a78" : "#d97757";
  // table surface follows the seat orbit (classic 286×208 orbit → 206×148 table)
  const trx = rx * 0.72;
  const tryy = ry * 0.712;
  const irx = trx - 18;
  const iry = tryy - 16;
  const L = 36;
  const R = W - 36;
  const T = 32;
  const B = H - 32;

  return (
    <g>
      <rect x="14" y="12" width={W - 28} height={H - 24} rx="22" fill={matFill} stroke={line} strokeWidth="1" style={FADE} />
      {/* Corner editorial registration hairlines */}
      <path
        d={`M ${L} ${T + 14} V ${T} H ${L + 14} M ${R} ${T + 14} V ${T} H ${R - 14} M ${L} ${B - 14} V ${B} H ${L + 14} M ${R} ${B - 14} V ${B} H ${R - 14}`}
        stroke={line}
        strokeWidth="1.2"
        fill="none"
        style={FADE}
      />
      {/* Outer seating orbit */}
      <ellipse cx={CX} cy={CY} rx={rx + 6} ry={ry + 6} fill="none" stroke={line} strokeWidth="1" strokeDasharray="3 6" style={FADE} />
      {/* Council table surface */}
      <ellipse cx={CX} cy={CY} rx={trx} ry={tryy} fill={outerRing} stroke={line} strokeWidth="1.3" style={FADE} />
      <ellipse cx={CX} cy={CY} rx={irx} ry={iry} fill={surface} stroke={line} strokeWidth="1" style={FADE} />
      {/* Cardinal ticks */}
      {[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11].map((i) => {
        const a = (i * Math.PI) / 6;
        const major = i % 3 === 0;
        const f1 = major ? 0.915 : 0.952;
        const f2 = 0.995;
        return (
          <line
            key={i}
            x1={CX + Math.cos(a) * irx * f1}
            y1={CY + Math.sin(a) * iry * f1}
            x2={CX + Math.cos(a) * irx * f2}
            y2={CY + Math.sin(a) * iry * f2}
            stroke={major ? accentStroke : line}
            strokeWidth={major ? "1.4" : "1"}
            opacity={major ? 0.65 : 0.75}
            style={FADE}
          />
        );
      })}
      {/* Center astrolabe medallion */}
      <circle cx={CX} cy={CY} r="64" fill={matFill} stroke={line} strokeWidth="1.15" style={FADE} />
      <circle cx={CX} cy={CY} r="58" fill="none" stroke={accentStroke} strokeWidth="0.9" strokeDasharray="2 4" opacity="0.55" style={FADE} />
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
  spotlightSeats = [],
  awakeSeats = [],
  showArcs = true,
  spotlightColor,
}: {
  view: ViewProjection | null;
  viewer: string;
  seats: SeatInfo[];
  presences: Record<string, Presence>;
  pendingActions: Record<string, { action_type: string; payload: Record<string, unknown> } | null>;
  focusSeat: string | null;
  onFocusSeat: (sid: string | null) => void;
  reveal: boolean;
  /** Seats highlighted by the camera spotlight (manual focusSeat or director auto-spotlight). */
  spotlightSeats?: string[];
  /** Seats currently awake during Night (God view or self in fog view). */
  awakeSeats?: string[];
  /** Whether to draw night/vote Bezier action arcs. */
  showArcs?: boolean;
  /** Optional custom ring accent color for the active spotlight. */
  spotlightColor?: string;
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

  const box = useBoxSize<HTMLDivElement>();
  const geo = useMemo(() => tableGeometry(box.w, box.h, order.length), [box.w, box.h, order.length]);
  const { CX, CY, fs } = geo;
  const coords = useMemo(() => computeSeatCoords(order, geo), [order, geo]);
  const coordMap = useMemo(() => new Map(coords.map((c) => [c.sid, c])), [coords]);
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);

  const spotlightSet = useMemo(() => new Set(spotlightSeats), [spotlightSeats]);
  const awakeSet = useMemo(() => new Set(awakeSeats), [awakeSeats]);
  const dimSleepers = isNight && god && awakeSet.size > 0;

  const arcs: TableArc[] = useMemo(() => {
    const list: TableArc[] = [];
    if (!view || !showArcs) return list;
    const phase = view.phase_id ?? "";

    // 1. Night intentions (God view or wolf teammates)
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
          list.push({ key: `sr-${seerTgt}`, from: seerSid, to: seerTgt, color: "#3e6a99", dashed: true, label: "查验", bend: -24 });
        }
        if (ni.witch_action === "save" && (ni.witch_target || ni.wolf_target)) {
          const savedTgt = ni.witch_target ?? ni.wolf_target;
          if (savedTgt && coordMap.has(savedTgt)) {
            const witchSid = Object.entries<any>(ps.all_seats ?? {}).find(([, v]) => v?.role === "witch")?.[0] ?? null;
            list.push({ key: `ws-${savedTgt}`, from: witchSid, to: savedTgt, color: "#5e7a3e", label: "解药", bend: 28 });
          }
        } else if (ni.witch_action === "poison" && ni.witch_target && coordMap.has(ni.witch_target)) {
          const witchSid = Object.entries<any>(ps.all_seats ?? {}).find(([, v]) => v?.role === "witch")?.[0] ?? null;
          list.push({ key: `wp-${ni.witch_target}`, from: witchSid, to: ni.witch_target, color: "#7b6ba8", label: "毒药", bend: -28 });
        }
      } else if (!god && ps.wolf_votes_tonight) {
        for (const [wolfSid, tgt] of Object.entries<string | null>(ps.wolf_votes_tonight)) {
          if (tgt && coordMap.has(wolfSid) && coordMap.has(tgt)) {
            list.push({ key: `swv-${wolfSid}-${tgt}`, from: wolfSid, to: tgt, color: "#b5453a", dashed: true, label: "刀票", bend: 18 });
          }
        }
      }
    }

    // 2. Unsettled pending actions (God view)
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

    // 3. Latest call_vote_target ("号票") during day speech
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

    // 4. Recent non-anonymous PK vote trails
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
  }, [view, showArcs, isNight, god, ps, pendingActions, pb.day_speeches, pb.round, pb.vote_history, coordMap]);

  const aliveCount = Array.isArray(pb.alive_seats)
    ? pb.alive_seats.length
    : seats.filter((s) => !isDead(view, s.seat_id)).length;
  const sheriffSeat: string | null = pb.sheriff_seat ?? null;
  const curSpeaker: string | null = pb.current_speaker ?? null;
  const pkSet = new Set<string>(pb.pk_candidates ?? []);
  const candSet = new Set<string>(pb.sheriff_candidates ?? []);
  const quitSet = new Set<string>(pb.quit_candidates ?? []);
  const idiotSet = new Set<string>(pb.revealed_idiots ?? []);

  // Plate / label metrics grow together with `fs` so small renders stay readable.
  const plateW = Math.round(100 * fs);
  const plateH = 20 * fs;
  const plateY = 26 + plateH / 2 + 1;
  const pillW = Math.round(78 * fs);
  const pillH = 16.4 * fs;
  const pillY = plateY + plateH / 2 + 3 + pillH / 2;

  return (
    <div ref={box.ref} style={{ width: "100%", height: "100%", minHeight: 0 }}>
    <svg
      viewBox={`0 0 ${geo.W} ${geo.H}`}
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
          <marker
            key={m.id}
            id={m.id}
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="6.5"
            markerHeight="6.5"
            orient="auto-start-reverse"
          >
            <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill={m.c} />
          </marker>
        ))}
      </defs>

      <CouncilOutline isNight={isNight} geo={geo} />

      {/* Center celestial astrolabe & concise round indicator (moon / sun / star cross-fade) */}
      <g>
        <g transform={`translate(${CX}, ${CY - 26 - 10 * fs})`}>
          <AnimatePresence initial={false}>
            <motion.g
              key={isNight ? "moon" : isAfter ? "star" : "sun"}
              initial={{ opacity: 0, scale: 0.6, rotate: -40 }}
              animate={{ opacity: 1, scale: fs, rotate: 0 }}
              exit={{ opacity: 0, scale: 0.6, rotate: 40 }}
              transition={{ type: "spring", stiffness: 160, damping: 20 }}
            >
              {isNight ? (
                <>
                  <path
                    d="M 4 -9 A 9.2 9.2 0 1 0 10.6 3.8 A 7.2 7.2 0 1 1 4 -9 Z"
                    fill="none"
                    stroke="#5d6a78"
                    strokeWidth="1.5"
                    strokeLinejoin="round"
                  />
                  <circle cx="-7.5" cy="-4.5" r="1" fill="#5d6a78" />
                  <circle cx="8.5" cy="-5.8" r="1.1" fill="#5d6a78" />
                </>
              ) : isAfter ? (
                <polygon
                  points="0,-9 2.3,-2.5 9,-2.1 3.7,2 5.4,8.6 0,4.8 -5.4,8.6 -3.7,2 -9,-2.1 -2.3,-2.5"
                  fill="none"
                  stroke="#d97757"
                  strokeWidth="1.4"
                />
              ) : (
                <>
                  <circle cx="0" cy="0" r="5.2" fill="none" stroke="#d97757" strokeWidth="1.5" />
                  {[0, 45, 90, 135, 180, 225, 270, 315].map((deg) => {
                    const rad = (deg * Math.PI) / 180;
                    return (
                      <line
                        key={deg}
                        x1={Math.cos(rad) * 7.8}
                        y1={Math.sin(rad) * 7.8}
                        x2={Math.cos(rad) * 10.6}
                        y2={Math.sin(rad) * 10.6}
                        stroke="#d97757"
                        strokeWidth="1.3"
                        strokeLinecap="round"
                      />
                    );
                  })}
                </>
              )}
            </motion.g>
          </AnimatePresence>
        </g>

        <text
          x={CX}
          y={CY - 2 + 2 * fs}
          textAnchor="middle"
          style={{ fontFamily: "var(--serif)", fontSize: 19 * fs, fontWeight: 600, fill: "#141413", letterSpacing: "0.04em" }}
        >
          {isAfter ? "终章" : pb.round ? `第 ${pb.round} ${isNight ? "夜" : "天"}` : "暗夜圆桌"}
        </text>
        <text
          x={CX}
          y={CY + 14 + 6 * fs}
          textAnchor="middle"
          style={{ fontSize: 11.5 * fs, fontWeight: 600, fill: isNight ? "#5d6a78" : "#c6613f", transition: "fill 0.9s ease" }}
        >
          {(view?.phase_label ?? pb.phase_label ?? "等待入座").replace(/^.*?·\s*/, "")}
        </text>
        <text
          x={CX}
          y={CY + 28 + 10 * fs}
          textAnchor="middle"
          style={{ fontFamily: "var(--mono)", fontSize: 10.5 * fs, fill: "#6b6a64" }}
        >
          存活 {aliveCount}/{order.length || seats.length}
        </text>
      </g>

      {/* Action / Vote Bezier Arcs */}
      <AnimatePresence>
        {arcs.map((a) => {
          const center = { x: CX, y: CY };
          const fromPt = a.from ? coordMap.get(a.from) : center;
          const toPt = coordMap.get(a.to);
          if (!fromPt || !toPt) return null;
          const { d, lx, ly } = arcPath(fromPt, toPt, center, a.bend ?? 22);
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
                strokeWidth={a.label ? 1.8 : 1.3}
                strokeDasharray={a.dashed ? "5 5" : undefined}
                markerEnd={`url(#${markerId})`}
                opacity={0.85}
              />
              {a.label && (
                <g transform={`translate(${lx.toFixed(1)}, ${ly.toFixed(1)}) scale(${fs})`}>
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
        const canSeeRole = (god && reveal) || viewer === c.sid || isWolfMate || isIdiotFlip || !!pb.final_roles;
        const roleMeta = role && canSeeRole ? ROLE[role] : undefined;
        const isSheriff = sheriffSeat === c.sid && !dead;
        const isSpeaker = curSpeaker === c.sid;
        const isSpeakingVoice = speakingSeat === c.sid;
        const isFocused = focusSeat === c.sid;
        const isSpotlight = spotlightSet.has(c.sid);
        const isAwake = awakeSet.has(c.sid);
        const isSleeping = dimSleepers && !dead && !isAwake && !isFocused && !isSpotlight;
        const isPk = pkSet.has(c.sid);
        const isCand = /sheriff_/.test(view?.phase_id ?? "") && candSet.has(c.sid) && !quitSet.has(c.sid);
        const isThinking = presences[c.sid]?.state === "thinking";
        const avatarColor = seat?.avatar_color ?? "#8c8980";
        const initial = (seat?.display_name ?? c.sid).trim().slice(0, 1).toUpperCase();

        const haloColor = isFocused
          ? "#141413"
          : isAwake && roleMeta
            ? roleMeta.color
            : isPk
              ? "#b7791f"
              : spotlightColor ?? "#d97757";

        const badgeText = isSpeakingVoice
          ? "朗读"
          : isAwake && isThinking
            ? "睁眼思考"
            : isAwake
              ? "睁眼"
              : isPk
                ? "PK"
                : isCand
                  ? "上警"
                  : isThinking && !isSleeping
                    ? "思考"
                    : null;

        const badgeColor =
          isAwake && roleMeta
            ? roleMeta.color
            : isPk
              ? "#b7791f"
              : isCand
                ? "#3e6a99"
                : "#c6613f";

        return (
          <g
            key={c.sid}
            transform={`translate(${c.x.toFixed(1)}, ${c.y.toFixed(1)})`}
            style={{
              cursor: "pointer",
              opacity: isSleeping ? 0.6 : 1,
              transition: "opacity 0.6s ease",
            }}
            onClick={(ev) => {
              ev.stopPropagation();
              onFocusSeat(isFocused ? null : c.sid);
            }}
          >
            {/* Active Spotlight / Speaker / Manual Pin Orbital Ring */}
            {(isSpotlight || isSpeaker || isFocused || isPk) && (
              <g>
                <motion.circle
                  r="34"
                  fill="none"
                  stroke={haloColor}
                  strokeWidth={isFocused ? 1.5 : 1.35}
                  strokeDasharray={isFocused ? "4 3" : "7 5"}
                  initial={{ opacity: 0, scale: 0.9 }}
                  animate={{ opacity: 0.85, scale: 1, rotate: isSpotlight || isSpeaker ? 360 : 0 }}
                  transition={
                    isSpotlight || isSpeaker
                      ? {
                          opacity: { duration: 0.25 },
                          scale: spring.snappy,
                          rotate: { duration: 18, repeat: Infinity, ease: "linear" },
                        }
                      : spring.snappy
                  }
                  style={{ originX: "0px", originY: "0px" }}
                />
                <motion.circle
                  r="28.5"
                  fill="none"
                  stroke={haloColor}
                  strokeWidth={isSpotlight || isSpeaker ? 2.1 : 1.5}
                  initial={{ scale: 0.92, opacity: 0 }}
                  animate={{
                    scale: isSpotlight || isSpeaker ? [1, 1.045, 1] : 1,
                    opacity: 1,
                  }}
                  transition={
                    isSpotlight || isSpeaker
                      ? { duration: 2.1, repeat: Infinity, ease: "easeInOut" }
                      : spring.snappy
                  }
                />
              </g>
            )}

            {/* Main seat token circle */}
            <circle
              r="24"
              fill={dead ? "#e6e3d8" : isSleeping ? "#f2efe6" : "#ffffff"}
              stroke={dead ? "#c7c3b5" : isSleeping ? "#c7c3b5" : roleMeta ? roleMeta.color : avatarColor}
              strokeWidth={viewer === c.sid || isSpotlight ? 2.3 : 1.75}
              style={FADE}
            />
            <circle
              r="19.5"
              fill={dead ? "#d5d2c6" : avatarColor}
              opacity={dead ? 0.5 : isSleeping ? 0.65 : 0.92}
              style={{ transition: "opacity 0.6s ease, fill 0.9s ease" }}
            />

            {/* Initial or sleeping eyelid arc */}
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
              <path d="M -13 -13 L 13 13 M 13 -13 L -13 13" stroke="#b5453a" strokeWidth="1.6" strokeLinecap="round" opacity="0.78" />
            )}

            {/* Top-left Seat Number Medallion */}
            <g transform={`translate(-21, -19) scale(${Math.min(fs, 1.2)})`}>
              <circle r="10" fill={viewer === c.sid || isSpotlight ? "#141413" : "#faf9f5"} stroke="#cfc9bb" strokeWidth="1.1" />
              <text
                x="0"
                y="3.6"
                textAnchor="middle"
                style={{
                  fontFamily: "var(--mono)",
                  fontSize: 10.5,
                  fontWeight: 700,
                  fill: viewer === c.sid || isSpotlight ? "#faf9f5" : "#141413",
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

            {/* Top-right Active Status Badge (Awake / Thinking / PK / Candidate / Speaking) */}
            {!isSheriff && badgeText && (
              <g transform={`translate(24, -20) scale(${Math.min(fs, 1.2)})`}>
                <rect
                  x={badgeText.length > 2 ? -24 : -16}
                  y="-8.5"
                  width={badgeText.length > 2 ? 48 : 32}
                  height="17"
                  rx="8.5"
                  fill="#ffffff"
                  stroke={badgeColor}
                  strokeWidth="1.15"
                />
                <text
                  x="0"
                  y="3.5"
                  textAnchor="middle"
                  style={{ fontSize: 9.5, fontWeight: 700, fill: badgeColor }}
                >
                  {badgeText}
                </text>
              </g>
            )}

            {/* Sleeping closed-eyelid micro badge at night */}
            {!isSheriff && !badgeText && isSleeping && (
              <g transform="translate(20, -19)">
                <circle r="9.5" fill="#f5f3eb" stroke="#c7c3b5" strokeWidth="1" />
                <path d="M -4.2 -0.5 Q 0 3.2 4.2 -0.5" fill="none" stroke="#7c7a72" strokeWidth="1.3" strokeLinecap="round" />
              </g>
            )}

            {/* Nameplate below token */}
            <g transform={`translate(0, ${plateY.toFixed(1)})`}>
              <rect
                x={-plateW / 2}
                y={-plateH / 2}
                width={plateW}
                height={plateH}
                rx={plateH / 2}
                fill={isSpotlight ? "#fdf8f4" : "#ffffff"}
                stroke={isSpotlight ? haloColor : "#dedad0"}
                strokeWidth={isSpotlight ? "1.25" : "1"}
              />
              <text
                x="0"
                y={3.9 * fs}
                textAnchor="middle"
                style={{
                  fontSize: 11.5 * fs,
                  fontWeight: viewer === c.sid || isSpotlight ? 700 : 600,
                  fill: dead ? "#8c8980" : "#141413",
                }}
              >
                {shortLabel(seat?.display_name ?? c.sid, 11)}
              </text>
            </g>

            {/* Concise Role / Status sub-pill below nameplate */}
            {(roleMeta || dead || isIdiotFlip || isSleeping) && (
              <g transform={`translate(0, ${pillY.toFixed(1)})`}>
                <rect
                  x={-pillW / 2}
                  y={-pillH / 2}
                  width={pillW}
                  height={pillH}
                  rx={pillH / 2}
                  fill={dead ? "#ece9df" : isSleeping ? "#f2efe6" : "#fdfcf9"}
                  stroke={roleMeta && !isSleeping ? roleMeta.color : "#d4d0c3"}
                  strokeWidth="1"
                />
                <text
                  x="0"
                  y={3.4 * fs}
                  textAnchor="middle"
                  style={{
                    fontSize: 9.8 * fs,
                    fontWeight: 600,
                    fill: roleMeta && !isSleeping ? roleMeta.color : "#6b6a64",
                  }}
                >
                  {dead
                    ? `${roleMeta ? `${roleMeta.short}·` : ""}${CAUSE_ZH[(god && reveal && rec?.trueCause) || rec?.cause || ""]?.slice(0, 4) ?? "已出局"}`
                    : isSleeping
                      ? `${roleMeta ? `${roleMeta.short}·` : ""}闭眼`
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
    </div>
  );
}
