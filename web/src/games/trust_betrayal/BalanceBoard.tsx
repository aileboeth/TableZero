import { motion } from "motion/react";
import { useMemo, useState } from "react";
import type { Presence, SeatInfo, ViewProjection } from "../../shell/api/types";
import type { StageProps } from "../../shell/stage/registry";
import { useSpeakingSeat } from "../../shell/ui/audio";
import { Avatar, SpeakingWave } from "../../shell/ui/kit";
import { Odometer, spring } from "../../shell/ui/motion";
import {
  CHOICE_META,
  INTENT_ZH,
  TB_COLORS,
  fmtDelta,
  getChipsLeft,
  getPassThreshold,
  getScore,
  readPayoff,
  seatNo,
  seatShortName,
} from "./labels";

/* ─────────────── Crisp Geometric Hairline SVG Glyphs (Zero Emojis / Zero Gradients) ─────────────── */

/** Editorial Balance Scale geometric mark */
export function BalanceScaleGlyph({ size = 16, color = "#141413" }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path d="M10 3V16.5M6.5 16.5H13.5" stroke={color} strokeWidth="1.5" strokeLinecap="round" />
      <path d="M3.5 6.5H16.5" stroke={color} strokeWidth="1.5" strokeLinecap="round" />
      <circle cx="10" cy="4.2" r="1.3" stroke={color} strokeWidth="1.3" />
      <path d="M4.8 6.5L2.8 11.4H6.8L4.8 6.5Z" stroke={color} strokeWidth="1.3" strokeLinejoin="round" />
      <path d="M15.2 6.5L13.2 11.4H17.2L15.2 6.5Z" stroke={color} strokeWidth="1.3" strokeLinejoin="round" />
    </svg>
  );
}

/** Trust geometric shield-clasp emblem (Sage Green #4E7A51) */
export function TrustGlyph({ size = 16, color = TB_COLORS.trust }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path
        d="M9 2.2L14.8 4.6V9.2C14.8 12.6 12.2 14.9 9 16C5.8 14.9 3.2 12.6 3.2 9.2V4.6L9 2.2Z"
        stroke={color}
        strokeWidth="1.5"
        strokeLinejoin="round"
      />
      <path d="M6.4 9.1L8.2 10.9L11.8 7.1" stroke={color} strokeWidth="1.55" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** Betray geometric split-diamond / crossed-blade emblem (Muted Crimson #B5453A) */
export function BetrayGlyph({ size = 16, color = TB_COLORS.betray }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path d="M7.8 2.6L2.8 9L7.8 15.4" stroke={color} strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M10.2 2.6L15.2 9L10.2 15.4" stroke={color} strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M11.6 4.2L6.4 13.8" stroke={color} strokeWidth="1.55" strokeLinecap="round" />
    </svg>
  );
}

/** Double-Stake chip token mark (Warm Amber #B7791F) */
export function DoubleChipGlyph({ size = 15, color = TB_COLORS.amber, faded = false }: { size?: number; color?: string; faded?: boolean }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 18 18"
      fill="none"
      aria-hidden="true"
      style={{ flexShrink: 0, opacity: faded ? 0.28 : 1 }}
    >
      <circle cx="9" cy="9" r="7.1" stroke={color} strokeWidth="1.45" />
      <circle cx="9" cy="9" r="4.6" stroke={color} strokeWidth="1.1" strokeDasharray="2.1 1.6" />
      <path d="M7.3 7.3L10.7 10.7M10.7 7.3L7.3 10.7" stroke={color} strokeWidth="1.35" strokeLinecap="round" />
    </svg>
  );
}

/** Signal Noise geometric wave-glitch mark (Slate Violet #7B6BA8) */
export function SignalNoiseGlyph({ size = 15, color = TB_COLORS.noise }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path
        d="M1.8 9.2H4.2L5.8 4.4L8.2 13.6L10.4 6.2L12.1 11.4L13.7 9.2H16.2"
        stroke={color}
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** Sudden Death / Last Round alarm mark */
export function SuddenDeathGlyph({ size = 16, color = TB_COLORS.amber }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path d="M9 2.4L15.6 14.4H2.4L9 2.4Z" stroke={color} strokeWidth="1.5" strokeLinejoin="round" />
      <path d="M9 6.8V10.4" stroke={color} strokeWidth="1.55" strokeLinecap="round" />
      <circle cx="9" cy="12.5" r="0.9" fill={color} />
    </svg>
  );
}

/** Editorial Trophy / Outcome chalice mark */
export function TrophyGlyph({ size = 16, color = TB_COLORS.clay }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path d="M5.2 3.2H12.8V7.2C12.8 9.5 11.1 11.2 9 11.2C6.9 11.2 5.2 9.5 5.2 7.2V3.2Z" stroke={color} strokeWidth="1.45" strokeLinejoin="round" />
      <path d="M5.2 4.6H3.2V6.4C3.2 7.6 4.1 8.4 5.2 8.4M12.8 4.6H14.8V6.4C14.8 7.6 13.9 8.4 12.8 8.4" stroke={color} strokeWidth="1.3" strokeLinejoin="round" />
      <path d="M9 11.2V14.8M6.2 14.8H11.8" stroke={color} strokeWidth="1.45" strokeLinecap="round" />
    </svg>
  );
}

/** Face-down Sealed Card / Lock mark */
export function LockCardGlyph({ size = 15, color = "#6B6A64" }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <rect x="4" y="8" width="10" height="7.4" rx="1.6" stroke={color} strokeWidth="1.45" />
      <path d="M6.3 8V5.8C6.3 4.3 7.5 3.1 9 3.1C10.5 3.1 11.7 4.3 11.7 5.8V8" stroke={color} strokeWidth="1.45" strokeLinecap="round" />
      <circle cx="9" cy="11.6" r="1.1" fill={color} />
    </svg>
  );
}

/** Negotiation Dialogue mark */
export function NegotiateGlyph({ size = 15, color = TB_COLORS.info }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path
        d="M3 4.2H12.4V10.4H7.2L4.2 12.8V10.4H3V4.2Z"
        stroke={color}
        strokeWidth="1.4"
        strokeLinejoin="round"
      />
      <path d="M12.4 7H15V12.6H13.4V14.6L11 12.6H8.5" stroke={color} strokeWidth="1.3" strokeLinejoin="round" />
    </svg>
  );
}

/** Insurance Shield ring mark */
export function InsuranceGlyph({ size = 14, color = TB_COLORS.info }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
      <circle cx="9" cy="9" r="6.5" stroke={color} strokeWidth="1.4" />
      <circle cx="9" cy="9" r="3.2" stroke={color} strokeWidth="1.3" />
    </svg>
  );
}

/* ─────────────── Shared Helpers ─────────────── */

interface HistoryPairEntry {
  seat_a: string;
  seat_b: string;
  effective_a?: string;
  effective_b?: string;
  intended_a?: string;
  intended_b?: string;
  delta_a: number | null;
  delta_b: number | null;
  multiplier: number | null;
  double_a?: boolean;
  double_b?: boolean;
  insurance_a?: boolean;
  insurance_b?: boolean;
  fogged?: boolean;
  noise_a?: boolean;
  noise_b?: boolean;
}

interface HistoryRoundEntry {
  round: number;
  pairs: HistoryPairEntry[];
  bye_seat?: string | null;
  bye_delta?: number;
}

function buildMergedHistory(view: ViewProjection, god: boolean): HistoryRoundEntry[] {
  const pb = view.public_board ?? {};
  const ps = view.private_state ?? {};
  const pubHist: any[] = Array.isArray(pb.round_history) ? pb.round_history : [];
  const trueHist: any[] = god && Array.isArray(ps.true_round_history) ? ps.true_round_history : [];
  const selfNoiseRounds = new Set<number>(
    Array.isArray(ps.noise_notices) ? ps.noise_notices.map((n: any) => Number(n?.round ?? 0)) : [],
  );

  return pubHist.map((rh, idx) => {
    const rNo = Number(rh?.round ?? idx + 1);
    const tr = trueHist.find((x) => Number(x?.round) === rNo);
    const rawPairs: any[] = Array.isArray(rh?.pairs) ? rh.pairs : [];
    const trPairs: any[] = Array.isArray(tr?.pairs) ? tr.pairs : [];

    const pairs: HistoryPairEntry[] = rawPairs.map((pr, pIdx) => {
      const tp = trPairs.find((x) => x.seat_a === pr.seat_a && x.seat_b === pr.seat_b) ?? trPairs[pIdx];
      const selfIsA = view.viewer === pr.seat_a;
      const selfIsB = view.viewer === pr.seat_b;
      const fogged = Boolean(pr.fogged) && !tp;
      const srcDeltaA = tp?.delta_a ?? pr.delta_a;
      const srcDeltaB = tp?.delta_b ?? pr.delta_b;
      const srcMult = tp?.multiplier ?? pr.multiplier;
      return {
        seat_a: String(pr.seat_a ?? ""),
        seat_b: String(pr.seat_b ?? ""),
        effective_a: tp?.effective_a ?? pr.effective_a,
        effective_b: tp?.effective_b ?? pr.effective_b,
        intended_a: tp?.intended_a ?? pr.intended_a,
        intended_b: tp?.intended_b ?? pr.intended_b,
        delta_a: fogged || srcDeltaA == null ? null : Number(srcDeltaA),
        delta_b: fogged || srcDeltaB == null ? null : Number(srcDeltaB),
        multiplier: fogged || srcMult == null ? null : Number(srcMult) || 1,
        double_a: fogged ? false : Boolean(tp?.double_a ?? pr.double_a),
        double_b: fogged ? false : Boolean(tp?.double_b ?? pr.double_b),
        insurance_a: fogged ? false : Boolean(tp?.insurance_a ?? pr.insurance_a),
        insurance_b: fogged ? false : Boolean(tp?.insurance_b ?? pr.insurance_b),
        fogged,
        noise_a: Boolean(tp?.noise_a ?? pr.noise_a ?? (selfIsA && selfNoiseRounds.has(rNo))),
        noise_b: Boolean(tp?.noise_b ?? pr.noise_b ?? (selfIsB && selfNoiseRounds.has(rNo))),
      };
    });

    return {
      round: rNo,
      pairs,
      bye_seat: rh?.bye_seat ?? null,
      bye_delta: Number(rh?.bye_delta ?? 0),
    };
  });
}

function getLatestDeltaForSeat(history: HistoryRoundEntry[], sid: string): number | null {
  if (history.length === 0) return null;
  const last = history[history.length - 1];
  if (last.bye_seat === sid) return last.bye_delta ?? 0;
  for (const pr of last.pairs) {
    if (pr.seat_a === sid) return pr.delta_a;
    if (pr.seat_b === sid) return pr.delta_b;
  }
  return null;
}

/* ─────────────── Main BalanceBoard Entry ─────────────── */

export interface BalanceBoardProps {
  view: ViewProjection;
  viewer: string;
  seats: SeatInfo[];
  presences: Record<string, Presence>;
  pendingActions: StageProps["pendingActions"];
  focusSeat: string | null;
  onFocusSeat: (seatId: string | null) => void;
  reveal: boolean;
  spotlightSeats: string[];
  compact?: boolean;
}

export function BalanceBoard(props: BalanceBoardProps) {
  const { view, seats, viewer } = props;
  const pb = view.public_board ?? {};
  const god = viewer === "god" && Boolean(view.private_state?.all_seats);

  const orderedSeats = useMemo(() => {
    const order: string[] = Array.isArray(pb.seat_order) ? pb.seat_order : [];
    const byId = new Map(seats.map((s) => [s.seat_id, s]));
    const out: SeatInfo[] = [];
    for (const sid of order) {
      const s = byId.get(sid);
      if (s) out.push(s);
    }
    for (const s of seats) {
      if (!out.some((x) => x.seat_id === s.seat_id)) out.push(s);
    }
    return out;
  }, [pb.seat_order, seats]);

  const history = useMemo(() => buildMergedHistory(view, god), [view, god]);

  if (orderedSeats.length <= 2) {
    return <DuelBoard {...props} orderedSeats={orderedSeats} history={history} god={god} />;
  }

  return <TournamentBoard {...props} orderedSeats={orderedSeats} history={history} god={god} />;
}

/* ═══════════════════════════════════════════════════════════════════════════
 * 2-PLAYER 1v1 DUEL MODE
 * ═══════════════════════════════════════════════════════════════════════════ */

function DuelBoard({
  view,
  seats,
  orderedSeats,
  history,
  god,
  reveal,
  presences,
  pendingActions,
  focusSeat,
  onFocusSeat,
  spotlightSeats,
  compact,
}: BalanceBoardProps & { orderedSeats: SeatInfo[]; history: HistoryRoundEntry[]; god: boolean }) {
  const speakingSeat = useSpeakingSeat();
  const pb = view.public_board ?? {};
  const phase = String(view.phase_id ?? pb.phase_id ?? "");
  const round = Number(pb.round ?? view.round_no ?? 1) || 1;
  const threshold = getPassThreshold(view);
  const payoff = readPayoff(view);

  const seatA = orderedSeats[0];
  const seatB = orderedSeats[1];
  const scoreA = seatA ? getScore(view, seatA.seat_id) : 0;
  const scoreB = seatB ? getScore(view, seatB.seat_id) : 0;

  // Balance scale tilt: tilts slightly toward the leader (positive = right pan dips down)
  const rawDiff = scoreB - scoreA;
  const tiltDeg = Math.max(-13, Math.min(13, rawDiff * 0.35));

  // Initial chips max estimate so we can display crisp total-chip slots
  const maxChipsInit = useMemo(() => {
    let maxSeen = 0;
    for (const s of orderedSeats) {
      const left = getChipsLeft(view, s.seat_id);
      let used = 0;
      for (const h of history) {
        for (const pr of h.pairs) {
          if (pr.seat_a === s.seat_id && pr.double_a) used += 1;
          if (pr.seat_b === s.seat_id && pr.double_b) used += 1;
        }
      }
      maxSeen = Math.max(maxSeen, left + used);
    }
    return Math.min(6, Math.max(maxSeen, 0));
  }, [orderedSeats, view, history]);

  const latestNegBySeat = useMemo(() => {
    const m = new Map<string, { declared_intent?: string; message?: string }>();
    const negs: any[] = Array.isArray(pb.negotiations) ? pb.negotiations : [];
    for (const n of negs) {
      if (Number(n?.round ?? round) === round && n?.seat_id) {
        m.set(String(n.seat_id), n);
      }
    }
    return m;
  }, [pb.negotiations, round]);

  const winners = new Set<string>(Array.isArray(pb.outcome?.winner_seats) ? pb.outcome.winner_seats : []);

  return (
    <div
      className="col"
      style={{
        height: "100%",
        minHeight: 0,
        gap: compact ? 8 : 10,
        padding: compact ? "6px 6px 4px" : "8px 10px 6px",
      }}
    >
      {/* Top Tier: Left Duel Card | Animated Balance Scale Centerpiece | Right Duel Card */}
      <div
        style={{
          flex: "none",
          display: "grid",
          gridTemplateColumns: compact ? "minmax(0, 1fr) 98px minmax(0, 1fr)" : "minmax(0, 1fr) 142px minmax(0, 1fr)",
          gap: compact ? 6 : 10,
          alignItems: "stretch",
        }}
      >
        {seatA && (
          <DuelSeatCard
            seat={seatA}
            side="left"
            view={view}
            seats={seats}
            god={god}
            reveal={reveal}
            threshold={threshold}
            maxChips={maxChipsInit}
            lastDelta={getLatestDeltaForSeat(history, seatA.seat_id)}
            presence={presences[seatA.seat_id]}
            pending={pendingActions[seatA.seat_id]}
            latestNeg={latestNegBySeat.get(seatA.seat_id)}
            isFocused={focusSeat === seatA.seat_id}
            isSpotlight={spotlightSeats.includes(seatA.seat_id)}
            isSpeaking={speakingSeat === seatA.seat_id}
            isWinner={winners.has(seatA.seat_id)}
            phase={phase}
            onToggleFocus={() => onFocusSeat(focusSeat === seatA.seat_id ? null : seatA.seat_id)}
            compact={compact}
          />
        )}

        {/* Center Geometric Animated Balance Scale */}
        <div
          className="col"
          style={{
            alignItems: "center",
            justifyContent: "center",
            gap: 4,
            padding: compact ? "6px 4px" : "8px 6px",
            borderRadius: 14,
            background: "#FFFFFF",
            border: "1px solid var(--line)",
            textAlign: "center",
          }}
        >
          <div className="serif" style={{ fontSize: 12, fontWeight: 600, color: "var(--tx-1)" }}>
            {phase === "game_over" || phase === "post_game_chat" ? "终局天平" : `第 ${round} 轮`}
          </div>

          <AnimatedBalanceScaleSvg
            tiltDeg={tiltDeg}
            leftColor={seatA?.avatar_color ?? TB_COLORS.trust}
            rightColor={seatB?.avatar_color ?? TB_COLORS.betray}
            compact={compact}
          />

          {threshold > 0 && (
            <div
              className="mono"
              style={{
                padding: "1px 7px",
                borderRadius: 999,
                background: TB_COLORS.amberBg,
                border: `1px solid ${TB_COLORS.amberBorder}`,
                color: TB_COLORS.amber,
                fontSize: 10.5,
                fontWeight: 600,
                whiteSpace: "nowrap",
              }}
            >
              及格线 {threshold}分
            </div>
          )}

          {!compact && (
            <div
              className="mono muted"
              style={{
                fontSize: 9.8,
                lineHeight: 1.4,
                letterSpacing: "-0.01em",
                marginTop: 1,
              }}
              title="互信 / 单背 / 互背 基础分值"
            >
              <span style={{ color: TB_COLORS.trust }}>
                +{payoff.mutualTrust}/+{payoff.mutualTrust}
              </span>
              {" · "}
              <span style={{ color: TB_COLORS.betray }}>
                +{payoff.betrayWin}/{payoff.trustLose}
              </span>
              {" · "}
              <span>
                {payoff.mutualBetray}/{payoff.mutualBetray}
              </span>
            </div>
          )}
        </div>

        {seatB && (
          <DuelSeatCard
            seat={seatB}
            side="right"
            view={view}
            seats={seats}
            god={god}
            reveal={reveal}
            threshold={threshold}
            maxChips={maxChipsInit}
            lastDelta={getLatestDeltaForSeat(history, seatB.seat_id)}
            presence={presences[seatB.seat_id]}
            pending={pendingActions[seatB.seat_id]}
            latestNeg={latestNegBySeat.get(seatB.seat_id)}
            isFocused={focusSeat === seatB.seat_id}
            isSpotlight={spotlightSeats.includes(seatB.seat_id)}
            isSpeaking={speakingSeat === seatB.seat_id}
            isWinner={winners.has(seatB.seat_id)}
            phase={phase}
            onToggleFocus={() => onFocusSeat(focusSeat === seatB.seat_id ? null : seatB.seat_id)}
            compact={compact}
          />
        )}
      </div>

      {/* Middle Tier: Interactive SVG Score Trajectory Chart */}
      <div
        style={{
          flex: "1 1 0",
          minHeight: 138,
          borderRadius: 14,
          background: "#FFFFFF",
          border: "1px solid var(--line)",
          padding: compact ? "8px 10px" : "10px 14px",
          display: "flex",
          flexDirection: "column",
        }}
      >
        <DuelTrajectoryChart
          seatA={seatA}
          seatB={seatB}
          history={history}
          threshold={threshold}
          minRounds={Number(pb.min_rounds ?? 0)}
          maxRounds={Number(pb.max_rounds ?? 0)}
          endMode={String(pb.end_mode ?? "fog_horizon")}
          suddenDeath={Boolean(pb.sudden_death_last_round)}
        />
      </div>

      {/* Bottom Tier: Compact Round-by-Round Choice Strip */}
      <div
        style={{
          flex: "none",
          borderRadius: 12,
          background: "#FFFFFF",
          border: "1px solid var(--line)",
          padding: "7px 10px",
        }}
      >
        <DuelChoiceStrip seatA={seatA} seatB={seatB} history={history} currentRound={round} />
      </div>
    </div>
  );
}

function AnimatedBalanceScaleSvg({
  tiltDeg,
  leftColor,
  rightColor,
  compact,
}: {
  tiltDeg: number;
  leftColor: string;
  rightColor: string;
  compact?: boolean;
}) {
  const w = compact ? 86 : 118;
  const h = compact ? 64 : 84;
  return (
    <svg width={w} height={h} viewBox="0 0 120 86" fill="none" aria-hidden="true">
      {/* Base & Pillar */}
      <path d="M36 78H84" stroke="#141413" strokeWidth="1.6" strokeLinecap="round" />
      <path d="M46 78L52 72H68L74 78" stroke="#141413" strokeWidth="1.3" strokeLinejoin="round" fill="#FAF9F5" />
      <path d="M60 16V72" stroke="#141413" strokeWidth="1.5" strokeLinecap="round" />
      {/* Top finial */}
      <circle cx="60" cy="14" r="3" fill="#FAF9F5" stroke="#D97757" strokeWidth="1.5" />

      {/* Pivoting Crossbeam */}
      <motion.g
        style={{ transformOrigin: "60px 24px" }}
        animate={{ rotate: tiltDeg }}
        transition={{ type: "spring", stiffness: 135, damping: 16, mass: 0.9 }}
      >
        <path d="M18 24H102" stroke="#141413" strokeWidth="1.7" strokeLinecap="round" />
        <circle cx="60" cy="24" r="2.6" fill="#141413" />
        <circle cx="22" cy="24" r="2" fill="#FFFFFF" stroke="#141413" strokeWidth="1.3" />
        <circle cx="98" cy="24" r="2" fill="#FFFFFF" stroke="#141413" strokeWidth="1.3" />

        {/* Left Pan (counter-rotates so tray stays level) */}
        <motion.g
          style={{ transformOrigin: "22px 24px" }}
          animate={{ rotate: -tiltDeg }}
          transition={{ type: "spring", stiffness: 135, damping: 16, mass: 0.9 }}
        >
          <path d="M22 26L11 50M22 26L33 50" stroke="#6B6A64" strokeWidth="1.15" />
          <path d="M8 50H36C34.5 55.5 29.2 58.5 22 58.5C14.8 58.5 9.5 55.5 8 50Z" fill="#FAF9F5" stroke={leftColor} strokeWidth="1.5" strokeLinejoin="round" />
          <circle cx="22" cy="46" r="3.4" fill={leftColor} />
        </motion.g>

        {/* Right Pan (counter-rotates so tray stays level) */}
        <motion.g
          style={{ transformOrigin: "98px 24px" }}
          animate={{ rotate: -tiltDeg }}
          transition={{ type: "spring", stiffness: 135, damping: 16, mass: 0.9 }}
        >
          <path d="M98 26L87 50M98 26L109 50" stroke="#6B6A64" strokeWidth="1.15" />
          <path d="M84 50H112C110.5 55.5 105.2 58.5 98 58.5C90.8 58.5 85.5 55.5 84 50Z" fill="#FAF9F5" stroke={rightColor} strokeWidth="1.5" strokeLinejoin="round" />
          <circle cx="98" cy="46" r="3.4" fill={rightColor} />
        </motion.g>
      </motion.g>
    </svg>
  );
}

function DuelSeatCard({
  seat,
  side,
  view,
  seats,
  god,
  reveal,
  threshold,
  maxChips,
  lastDelta,
  presence,
  pending,
  latestNeg,
  isFocused,
  isSpotlight,
  isSpeaking,
  isWinner,
  phase,
  onToggleFocus,
  compact,
}: {
  seat: SeatInfo;
  side: "left" | "right";
  view: ViewProjection;
  seats: SeatInfo[];
  god: boolean;
  reveal: boolean;
  threshold: number;
  maxChips: number;
  lastDelta: number | null;
  presence?: Presence;
  pending: { action_type: string; payload: Record<string, unknown> } | null | undefined;
  latestNeg?: { declared_intent?: string; message?: string };
  isFocused: boolean;
  isSpotlight: boolean;
  isSpeaking: boolean;
  isWinner: boolean;
  phase: string;
  onToggleFocus: () => void;
  compact?: boolean;
}) {
  const pb = view.public_board ?? {};
  const score = getScore(view, seat.seat_id);
  const chips = getChipsLeft(view, seat.seat_id);
  const trustCnt = Number(pb.trust_counts?.[seat.seat_id] ?? 0);
  const betrayCnt = Number(pb.betray_counts?.[seat.seat_id] ?? 0);
  const streak = Number(pb.trust_streaks?.[seat.seat_id] ?? 0);
  const passed = threshold > 0 && score >= threshold;
  const progressRatio = threshold > 0 ? Math.max(0, Math.min(1, score / threshold)) : 0;
  const over = phase === "game_over" || phase === "post_game_chat";

  const isThinking = presence?.state === "thinking";
  const isLockedChoose = phase === "choose" && (Boolean(pending) || presence?.state === "submitted");
  const pendingChoice =
    god && reveal && pending?.action_type === "commit_choice" ? String(pending.payload?.choice ?? "") : null;
  const pendingDouble =
    god && reveal && pending?.action_type === "commit_choice" ? Boolean(pending.payload?.use_double_stake) : false;

  const borderColor = isFocused
    ? TB_COLORS.clay
    : isWinner
      ? TB_COLORS.amber
      : isSpotlight
        ? seat.avatar_color
        : "var(--line)";

  return (
    <motion.button
      type="button"
      onClick={onToggleFocus}
      whileTap={{ scale: 0.99 }}
      transition={spring.snappy}
      style={{
        textAlign: "left",
        cursor: "pointer",
        borderRadius: 14,
        background: isFocused ? "#FBF6F2" : "#FFFFFF",
        border: `1.5px solid ${borderColor}`,
        padding: compact ? "9px 10px" : "11px 13px",
        display: "flex",
        flexDirection: "column",
        gap: 7,
        position: "relative",
        minWidth: 0,
      }}
      title="点击锁定/取消聚焦该席位"
    >
      {/* Header Row: Avatar + Name + Pass Badge */}
      <div className="row between" style={{ gap: 6, minWidth: 0 }}>
        <div className="row" style={{ gap: 7, minWidth: 0 }}>
          <Avatar
            name={seat.display_name}
            color={seat.avatar_color}
            size={compact ? "sm" : undefined}
            ring={isSpotlight ? seat.avatar_color : undefined}
          />
          <div className="col" style={{ gap: 1, minWidth: 0 }}>
            <div className="row" style={{ gap: 4, minWidth: 0 }}>
              <span className="mono muted" style={{ fontSize: 10.5, fontWeight: 700 }}>
                {seatNo(view, seats, seat.seat_id)}号
              </span>
              <b className="ellipsis" style={{ fontSize: compact ? 12.5 : 13.5, color: "var(--tx-0)" }}>
                {seat.display_name}
              </b>
              {isSpeaking && <SpeakingWave color={seat.avatar_color} />}
            </div>
            {seat.model_label && (
              <span className="muted ellipsis" style={{ fontSize: 10.5 }}>
                {seat.model_label}
              </span>
            )}
          </div>
        </div>

        {passed ? (
          <span
            style={{
              padding: "1px 7px",
              borderRadius: 999,
              background: TB_COLORS.trustBg,
              border: `1px solid ${TB_COLORS.trustBorder}`,
              color: TB_COLORS.trust,
              fontSize: 10.5,
              fontWeight: 600,
              whiteSpace: "nowrap",
              flex: "none",
            }}
          >
            已过线
          </span>
        ) : isWinner ? (
          <span
            style={{
              padding: "1px 7px",
              borderRadius: 999,
              background: TB_COLORS.clayBg,
              border: `1px solid ${TB_COLORS.clayBorder}`,
              color: TB_COLORS.clayDeep,
              fontSize: 10.5,
              fontWeight: 700,
              whiteSpace: "nowrap",
              flex: "none",
            }}
          >
            胜出
          </span>
        ) : null}
      </div>

      {/* Big Animated Score Row */}
      <div className="row between" style={{ alignItems: "baseline", gap: 6 }}>
        <div className="row" style={{ alignItems: "baseline", gap: 6 }}>
          <Odometer
            value={score}
            size={compact ? 24 : 30}
            suffix="分"
            style={{
              fontWeight: 700,
              color: passed ? TB_COLORS.trust : score < 0 ? TB_COLORS.betray : "var(--tx-0)",
            }}
          />
          {lastDelta !== null && (
            <span
              className="mono"
              style={{
                fontSize: 11.5,
                fontWeight: 700,
                padding: "1px 6px",
                borderRadius: 6,
                background:
                  lastDelta > 0 ? TB_COLORS.trustBg : lastDelta < 0 ? TB_COLORS.betrayBg : "var(--bg-1)",
                color:
                  lastDelta > 0 ? TB_COLORS.trust : lastDelta < 0 ? TB_COLORS.betray : "var(--tx-2)",
              }}
            >
              {fmtDelta(lastDelta)}
            </span>
          )}
        </div>

        <span className="mono muted" style={{ fontSize: 11 }}>
          <span style={{ color: TB_COLORS.trust, fontWeight: 600 }}>信 {trustCnt}</span>
          {" · "}
          <span style={{ color: TB_COLORS.betray, fontWeight: 600 }}>背 {betrayCnt}</span>
        </span>
      </div>

      {/* Threshold Progress Bar */}
      {threshold > 0 && (
        <div className="col" style={{ gap: 3 }}>
          <div style={{ height: 5, borderRadius: 4, background: "var(--bg-1)", overflow: "hidden", position: "relative" }}>
            <motion.div
              style={{
                height: "100%",
                borderRadius: 4,
                background: passed ? TB_COLORS.trust : seat.avatar_color,
                transformOrigin: side === "left" ? "0 50%" : "0 50%",
              }}
              initial={{ width: "0%" }}
              animate={{ width: `${Math.round(progressRatio * 100)}%` }}
              transition={spring.fluid}
            />
          </div>
          <div className="row between mono muted" style={{ fontSize: 10 }}>
            <span>{passed ? "生存线达成" : `距及格线 ${Math.max(0, threshold - score)} 分`}</span>
            <span>
              {score}/{threshold}
            </span>
          </div>
        </div>
      )}

      {/* Chips & Live Status Footer */}
      <div
        className="row between wrap"
        style={{
          gap: 6,
          paddingTop: 6,
          borderTop: "1px solid var(--line)",
          marginTop: "auto",
          fontSize: 11,
        }}
      >
        {/* Remaining ×2 Chips */}
        <div className="row" style={{ gap: 3 }} title={`剩余双倍筹码 ${chips} 枚`}>
          {maxChips > 0 ? (
            <>
              {Array.from({ length: maxChips }, (_, i) => (
                <DoubleChipGlyph key={i} size={13} faded={i >= chips} />
              ))}
              <span className="mono muted" style={{ fontSize: 10.5, marginLeft: 2 }}>
                ×2 ({chips})
              </span>
            </>
          ) : (
            <span className="muted" style={{ fontSize: 10.5 }}>
              无双倍筹码
            </span>
          )}
          {streak >= 2 && (
            <span
              className="mono"
              style={{
                marginLeft: 3,
                padding: "0 5px",
                borderRadius: 4,
                background: TB_COLORS.trustBg,
                color: TB_COLORS.trust,
                fontSize: 10,
                fontWeight: 600,
              }}
            >
              连信 {streak}
            </span>
          )}
        </div>

        {/* Phase-Aware Live Status / God Pending Choice Preview */}
        <div className="row" style={{ gap: 4 }}>
          {over ? (
            <span style={{ color: passed || isWinner ? TB_COLORS.trust : "var(--tx-2)", fontWeight: 600 }}>
              {isWinner ? "终局胜者" : passed ? "已过生存线" : threshold > 0 ? "未达及格线" : "已完赛"}
            </span>
          ) : phase === "choose" ? (
            pendingChoice ? (
              <span
                className="row"
                style={{
                  gap: 4,
                  padding: "1px 7px",
                  borderRadius: 6,
                  background: pendingChoice === "trust" ? TB_COLORS.trustBg : TB_COLORS.betrayBg,
                  border: `1px solid ${pendingChoice === "trust" ? TB_COLORS.trustBorder : TB_COLORS.betrayBorder}`,
                  color: pendingChoice === "trust" ? TB_COLORS.trust : TB_COLORS.betray,
                  fontWeight: 700,
                  fontSize: 11,
                }}
              >
                {pendingChoice === "trust" ? <TrustGlyph size={12} /> : <BetrayGlyph size={12} />}
                <span>暗牌：{CHOICE_META[pendingChoice]?.zh ?? pendingChoice}</span>
                {pendingDouble && (
                  <span style={{ color: TB_COLORS.amber, marginLeft: 2 }}>×2</span>
                )}
              </span>
            ) : isLockedChoose ? (
              <span className="row muted" style={{ gap: 4, fontWeight: 600 }}>
                <LockCardGlyph size={12} /> 暗牌已锁
              </span>
            ) : isThinking ? (
              <span className="row" style={{ gap: 4, color: TB_COLORS.amber, fontWeight: 600 }}>
                <i className="dot pulse" /> 权衡暗牌…
              </span>
            ) : (
              <span className="muted">待落暗牌</span>
            )
          ) : phase === "negotiate" ? (
            pb.current_speaker === seat.seat_id ? (
              <span className="row" style={{ gap: 4, color: TB_COLORS.clayDeep, fontWeight: 600 }}>
                <i className="dot pulse" /> 谈判发言中
              </span>
            ) : latestNeg?.declared_intent ? (
              <span
                style={{
                  padding: "1px 6px",
                  borderRadius: 6,
                  background: CHOICE_META[latestNeg.declared_intent]?.bg ?? "var(--bg-1)",
                  color: CHOICE_META[latestNeg.declared_intent]?.color ?? "var(--tx-1)",
                  fontWeight: 600,
                }}
              >
                {INTENT_ZH[latestNeg.declared_intent] ?? latestNeg.declared_intent}
              </span>
            ) : (
              <span className="muted">待谈判</span>
            )
          ) : null}
        </div>
      </div>
    </motion.button>
  );
}

/* ─────────────── Interactive SVG Score Trajectory Chart (2-Player) ─────────────── */

function DuelTrajectoryChart({
  seatA,
  seatB,
  history,
  threshold,
  minRounds,
  maxRounds,
  endMode,
  suddenDeath,
}: {
  seatA?: SeatInfo;
  seatB?: SeatInfo;
  history: HistoryRoundEntry[];
  threshold: number;
  minRounds: number;
  maxRounds: number;
  endMode: string;
  suddenDeath: boolean;
}) {
  const [hoverRound, setHoverRound] = useState<number | null>(null);

  const series = useMemo(() => {
    const ptsA: { round: number; score: number; delta: number }[] = [{ round: 0, score: 0, delta: 0 }];
    const ptsB: { round: number; score: number; delta: number }[] = [{ round: 0, score: 0, delta: 0 }];
    let accA = 0;
    let accB = 0;
    for (const h of history) {
      let dA = 0;
      let dB = 0;
      for (const pr of h.pairs) {
        if (seatA && pr.seat_a === seatA.seat_id) dA += pr.delta_a ?? 0;
        else if (seatA && pr.seat_b === seatA.seat_id) dA += pr.delta_b ?? 0;
        if (seatB && pr.seat_a === seatB.seat_id) dB += pr.delta_a ?? 0;
        else if (seatB && pr.seat_b === seatB.seat_id) dB += pr.delta_b ?? 0;
      }
      accA += dA;
      accB += dB;
      ptsA.push({ round: h.round, score: accA, delta: dA });
      ptsB.push({ round: h.round, score: accB, delta: dB });
    }
    return { ptsA, ptsB };
  }, [history, seatA, seatB]);

  const W = 540;
  const H = 166;
  const padL = 36;
  const padR = 20;
  const padT = 16;
  const padB = 24;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const maxX = Math.max(
    history.length,
    maxRounds > 0 ? maxRounds : minRounds > 0 ? minRounds + 2 : 6,
    4,
  );

  const allVals = [
    0,
    threshold > 0 ? threshold : 20,
    ...series.ptsA.map((p) => p.score),
    ...series.ptsB.map((p) => p.score),
  ];
  const rawMin = Math.min(...allVals);
  const rawMax = Math.max(...allVals);
  const minY = Math.min(0, Math.floor((rawMin - 10) / 10) * 10);
  const maxY = Math.max(20, Math.ceil((rawMax + 15) / 10) * 10);
  const spanY = Math.max(10, maxY - minY);

  const xOf = (r: number) => padL + (r / maxX) * plotW;
  const yOf = (v: number) => padT + ((maxY - v) / spanY) * plotH;

  const pathA = series.ptsA.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(p.round).toFixed(1)},${yOf(p.score).toFixed(1)}`).join(" ");
  const pathB = series.ptsB.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(p.round).toFixed(1)},${yOf(p.score).toFixed(1)}`).join(" ");

  const yTicks = useMemo(() => {
    const step = spanY <= 50 ? 10 : spanY <= 120 ? 20 : spanY <= 240 ? 40 : 50;
    const ticks: number[] = [];
    for (let v = Math.ceil(minY / step) * step; v <= maxY; v += step) {
      ticks.push(v);
    }
    if (!ticks.includes(0)) ticks.push(0);
    return ticks.sort((a, b) => a - b);
  }, [minY, maxY, spanY]);

  const activeHover = hoverRound !== null && hoverRound >= 1 && hoverRound <= history.length ? hoverRound : null;
  const hoverA = activeHover !== null ? series.ptsA.find((p) => p.round === activeHover) : null;
  const hoverB = activeHover !== null ? series.ptsB.find((p) => p.round === activeHover) : null;

  const colorA = seatA?.avatar_color ?? TB_COLORS.trust;
  const colorB = seatB?.avatar_color ?? TB_COLORS.betray;

  return (
    <div className="col" style={{ flex: 1, minHeight: 0, gap: 4 }}>
      {/* Chart Header / Hover Readout */}
      <div className="row between wrap" style={{ gap: 6, fontSize: 11.5, flex: "none" }}>
        <div className="row" style={{ gap: 10 }}>
          <span className="serif" style={{ fontWeight: 600, color: "var(--tx-0)", fontSize: 12.5 }}>
            累计得分曲线
          </span>
          {seatA && (
            <span className="row" style={{ gap: 4, fontSize: 11 }}>
              <i style={{ width: 9, height: 2.5, borderRadius: 2, background: colorA, display: "inline-block" }} />
              <span className="dim">{seatA.display_name}</span>
            </span>
          )}
          {seatB && (
            <span className="row" style={{ gap: 4, fontSize: 11 }}>
              <i style={{ width: 9, height: 2.5, borderRadius: 2, background: colorB, display: "inline-block" }} />
              <span className="dim">{seatB.display_name}</span>
            </span>
          )}
        </div>

        <div className="mono" style={{ fontSize: 11, color: "var(--tx-1)" }}>
          {activeHover !== null && hoverA && hoverB ? (
            <span>
              第 {activeHover} 轮：
              <b style={{ color: colorA }}>
                {fmtDelta(hoverA.delta)} ({hoverA.score})
              </b>
              {" vs "}
              <b style={{ color: colorB }}>
                {fmtDelta(hoverB.delta)} ({hoverB.score})
              </b>
            </span>
          ) : suddenDeath ? (
            <span style={{ color: TB_COLORS.betray, fontWeight: 600 }}>终局最后一轮</span>
          ) : endMode === "fog_horizon" && minRounds > 0 ? (
            <span className="muted">
              阴影区为迷雾终局区间（第 {minRounds}~{maxRounds} 轮）
            </span>
          ) : (
            <span className="muted">悬停任意回合查看得分明细</span>
          )}
        </div>
      </div>

      {/* Responsive SVG Plot */}
      <div style={{ flex: 1, minHeight: 0, width: "100%" }}>
        <svg
          viewBox={`0 0 ${W} ${H}`}
          style={{ width: "100%", height: "100%", display: "block", overflow: "visible" }}
          onMouseLeave={() => setHoverRound(null)}
        >
          {/* Fog Horizon Shaded Zone (flat warm oat tint — zero gradient) */}
          {endMode === "fog_horizon" && minRounds > 0 && maxRounds >= minRounds && (
            <rect
              x={xOf(Math.min(minRounds, maxX))}
              y={padT}
              width={Math.max(0, xOf(Math.min(maxRounds, maxX)) - xOf(Math.min(minRounds, maxX)))}
              height={plotH}
              fill="#F0EEE6"
              opacity={0.75}
            />
          )}

          {/* Horizontal Y Gridlines & Labels */}
          {yTicks.map((v) => {
            const y = yOf(v);
            const isZero = v === 0;
            return (
              <g key={v}>
                <line
                  x1={padL}
                  y1={y}
                  x2={W - padR}
                  y2={y}
                  stroke={isZero ? "#CFCBBF" : "#ECEAE0"}
                  strokeWidth={isZero ? 1.1 : 0.9}
                />
                <text
                  x={padL - 6}
                  y={y + 3.5}
                  textAnchor="end"
                  fontSize="9.5"
                  fill="#9C9A92"
                  className="mono"
                >
                  {v}
                </text>
              </g>
            );
          })}

          {/* Survival Pass Threshold Dashed Line */}
          {threshold > 0 && (
            <g>
              <line
                x1={padL}
                y1={yOf(threshold)}
                x2={W - padR}
                y2={yOf(threshold)}
                stroke={TB_COLORS.amber}
                strokeWidth="1.4"
                strokeDasharray="4 3"
              />
              <rect
                x={W - padR - 64}
                y={yOf(threshold) - 14}
                width="64"
                height="13"
                rx="3"
                fill={TB_COLORS.amberBg}
                stroke={TB_COLORS.amberBorder}
                strokeWidth="0.8"
              />
              <text
                x={W - padR - 32}
                y={yOf(threshold) - 4.8}
                textAnchor="middle"
                fontSize="8.8"
                fontWeight="600"
                fill={TB_COLORS.amber}
                className="mono"
              >
                及格线 {threshold}
              </text>
            </g>
          )}

          {/* X-Axis Round Ticks */}
          {Array.from({ length: maxX + 1 }, (_, r) => {
            if (maxX > 12 && r % 2 !== 0 && r !== maxX) return null;
            const x = xOf(r);
            return (
              <text
                key={r}
                x={x}
                y={H - 6}
                textAnchor="middle"
                fontSize="9.5"
                fill={activeHover === r ? "#141413" : "#9C9A92"}
                fontWeight={activeHover === r ? "700" : "400"}
                className="mono"
              >
                {r === 0 ? "0" : `R${r}`}
              </text>
            );
          })}

          {/* Vertical Hover Hairline */}
          {activeHover !== null && (
            <line
              x1={xOf(activeHover)}
              y1={padT}
              x2={xOf(activeHover)}
              y2={H - padB}
              stroke="#C9C5B8"
              strokeWidth="1"
              strokeDasharray="2 2"
            />
          )}

          {/* Player A Score Curve */}
          {series.ptsA.length > 1 && (
            <motion.path
              d={pathA}
              fill="none"
              stroke={colorA}
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
              initial={{ pathLength: 0.4, opacity: 0.6 }}
              animate={{ pathLength: 1, opacity: 1 }}
              transition={spring.fluid}
            />
          )}

          {/* Player B Score Curve */}
          {series.ptsB.length > 1 && (
            <motion.path
              d={pathB}
              fill="none"
              stroke={colorB}
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
              initial={{ pathLength: 0.4, opacity: 0.6 }}
              animate={{ pathLength: 1, opacity: 1 }}
              transition={spring.fluid}
            />
          )}

          {/* Data Points */}
          {series.ptsA.map((p) => {
            const isLast = p.round === history.length && p.round > 0;
            const isHot = activeHover === p.round;
            return (
              <circle
                key={`a-${p.round}`}
                cx={xOf(p.round)}
                cy={yOf(p.score)}
                r={isHot ? 4.8 : isLast ? 4 : 2.8}
                fill="#FFFFFF"
                stroke={colorA}
                strokeWidth={isHot || isLast ? 2.2 : 1.7}
              />
            );
          })}
          {series.ptsB.map((p) => {
            const isLast = p.round === history.length && p.round > 0;
            const isHot = activeHover === p.round;
            return (
              <circle
                key={`b-${p.round}`}
                cx={xOf(p.round)}
                cy={yOf(p.score)}
                r={isHot ? 4.8 : isLast ? 4 : 2.8}
                fill="#FFFFFF"
                stroke={colorB}
                strokeWidth={isHot || isLast ? 2.2 : 1.7}
              />
            );
          })}

          {/* Interactive Invisible Hover Columns per Resolved Round */}
          {history.map((h) => {
            const colW = plotW / Math.max(1, maxX);
            const cx = xOf(h.round);
            return (
              <rect
                key={`hit-${h.round}`}
                x={cx - colW / 2}
                y={padT}
                width={colW}
                height={plotH}
                fill="transparent"
                style={{ cursor: "crosshair" }}
                onMouseEnter={() => setHoverRound(h.round)}
              />
            );
          })}
        </svg>
      </div>
    </div>
  );
}

/* ─────────────── Round-by-Round Choice Strip (2-Player) ─────────────── */

function DuelChoiceStrip({
  seatA,
  seatB,
  history,
  currentRound,
}: {
  seatA?: SeatInfo;
  seatB?: SeatInfo;
  history: HistoryRoundEntry[];
  currentRound: number;
}) {
  if (history.length === 0) {
    return (
      <div className="row between" style={{ fontSize: 11.5, color: "var(--tx-2)", minHeight: 38 }}>
        <span>第 {currentRound} 轮正在进行，首轮开牌后将在此记录每轮「信 / 背 / ×2 / 噪」轨迹。</span>
        <span className="row" style={{ gap: 8, flex: "none" }}>
          <TokenChip choice="trust" />
          <TokenChip choice="betray" />
        </span>
      </div>
    );
  }

  return (
    <div className="row" style={{ gap: 10, alignItems: "center" }}>
      {/* Row labels */}
      <div className="col" style={{ gap: 4, flex: "none", width: 58 }}>
        <span className="muted" style={{ fontSize: 10 }}>
          轮次
        </span>
        <span className="ellipsis" style={{ fontSize: 11, fontWeight: 600, color: seatA?.avatar_color ?? "var(--tx-0)" }}>
          {seatA?.display_name ?? "A"}
        </span>
        <span className="ellipsis" style={{ fontSize: 11, fontWeight: 600, color: seatB?.avatar_color ?? "var(--tx-0)" }}>
          {seatB?.display_name ?? "B"}
        </span>
      </div>

      {/* Horizontal scrollable round tokens */}
      <div className="row scroll" style={{ gap: 5, flex: 1, paddingBottom: 2 }}>
        {history.map((h) => {
          const pr = h.pairs[0];
          if (!pr) return null;
          const flip = seatA && pr.seat_b === seatA.seat_id;
          const effA = flip ? pr.effective_b : pr.effective_a;
          const effB = flip ? pr.effective_a : pr.effective_b;
          const dblA = flip ? pr.double_b : pr.double_a;
          const dblB = flip ? pr.double_a : pr.double_b;
          const noiseA = flip ? pr.noise_b : pr.noise_a;
          const noiseB = flip ? pr.noise_a : pr.noise_b;
          const dA = flip ? pr.delta_b : pr.delta_a;
          const dB = flip ? pr.delta_a : pr.delta_b;
          const mult = pr.multiplier ?? 1;

          return (
            <div
              key={h.round}
              className="col"
              title={
                pr.fogged
                  ? `第 ${h.round} 轮：暗箱迷雾（动作与得分变化暂不公开）`
                  : `第 ${h.round} 轮：${seatA?.display_name ?? "A"} ${fmtDelta(dA ?? 0)} / ${seatB?.display_name ?? "B"} ${fmtDelta(dB ?? 0)}${mult > 1 ? ` (×${mult})` : ""}`
              }
              style={{
                flex: "none",
                alignItems: "center",
                gap: 3,
                padding: "3px 6px",
                borderRadius: 8,
                background: "var(--bg-0)",
                border: `1px solid ${!pr.fogged && mult > 1 ? TB_COLORS.amberBorder : "var(--line)"}`,
              }}
            >
              <span className="mono muted" style={{ fontSize: 9.5, fontWeight: 600 }}>
                R{h.round}
                {!pr.fogged && mult > 1 ? (
                  <span style={{ color: TB_COLORS.amber, marginLeft: 2 }}>×{mult}</span>
                ) : null}
              </span>
              <TokenChip choice={pr.fogged ? "fogged" : effA} doubled={pr.fogged ? false : dblA} noisy={noiseA} />
              <TokenChip choice={pr.fogged ? "fogged" : effB} doubled={pr.fogged ? false : dblB} noisy={noiseB} />
            </div>
          );
        })}
      </div>
    </div>
  );
}

function TokenChip({
  choice,
  doubled,
  noisy,
}: {
  choice?: string;
  doubled?: boolean;
  noisy?: boolean;
}) {
  const isTrust = choice === "trust";
  const isBetray = choice === "betray";
  const bg = isTrust ? TB_COLORS.trustBg : isBetray ? TB_COLORS.betrayBg : "var(--bg-1)";
  const bd = isTrust ? TB_COLORS.trustBorder : isBetray ? TB_COLORS.betrayBorder : "var(--line-2)";
  const fg = isTrust ? TB_COLORS.trust : isBetray ? TB_COLORS.betray : "var(--tx-2)";
  const label = isTrust ? "信" : isBetray ? "背" : "?";

  return (
    <span
      className="row"
      style={{
        gap: 2,
        height: 19,
        padding: "0 5px",
        borderRadius: 5,
        background: bg,
        border: `1px solid ${bd}`,
        color: fg,
        fontSize: 10.5,
        fontWeight: 700,
        lineHeight: 1,
      }}
    >
      <span>{label}</span>
      {doubled && (
        <span className="mono" style={{ fontSize: 9, color: TB_COLORS.amber }}>
          ×2
        </span>
      )}
      {noisy && (
        <span
          title="信号噪声翻转"
          style={{
            fontSize: 9,
            color: TB_COLORS.noise,
            fontWeight: 700,
          }}
        >
          噪
        </span>
      )}
    </span>
  );
}

/* ═══════════════════════════════════════════════════════════════════════════
 * 3–6 PLAYER ROUND-ROBIN TOURNAMENT MODE
 * ═══════════════════════════════════════════════════════════════════════════ */

function TournamentBoard({
  view,
  seats,
  orderedSeats,
  history,
  god,
  reveal,
  presences,
  pendingActions,
  focusSeat,
  onFocusSeat,
  spotlightSeats,
  compact,
}: BalanceBoardProps & { orderedSeats: SeatInfo[]; history: HistoryRoundEntry[]; god: boolean }) {
  const speakingSeat = useSpeakingSeat();
  const pb = view.public_board ?? {};
  const phase = String(view.phase_id ?? pb.phase_id ?? "");
  const round = Number(pb.round ?? view.round_no ?? 1) || 1;
  const threshold = getPassThreshold(view);
  const currentPairs: [string, string][] = Array.isArray(pb.current_pairs) ? pb.current_pairs : [];
  const byeSeat: string | null = pb.bye_seat ?? null;
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);
  const winners = new Set<string>(Array.isArray(pb.outcome?.winner_seats) ? pb.outcome.winner_seats : []);

  const rankedSeats = useMemo(() => {
    return [...orderedSeats].sort((a, b) => {
      const diff = getScore(view, b.seat_id) - getScore(view, a.seat_id);
      if (diff !== 0) return diff;
      return orderedSeats.indexOf(a) - orderedSeats.indexOf(b);
    });
  }, [orderedSeats, view]);

  const maxBarScore = useMemo(() => {
    const scores = rankedSeats.map((s) => getScore(view, s.seat_id));
    return Math.max(threshold > 0 ? Math.round(threshold * 1.25) : 30, ...scores, 20);
  }, [rankedSeats, view, threshold]);

  const thresholdPct = threshold > 0 ? Math.min(92, Math.max(12, (threshold / maxBarScore) * 100)) : 0;

  return (
    <div
      className="col"
      style={{
        height: "100%",
        minHeight: 0,
        gap: 9,
        padding: compact ? "6px 6px 4px" : "8px 10px 6px",
      }}
    >
      {/* Top Tier: Ranked Leaderboard with Shared Survival Threshold Line */}
      <div
        style={{
          flex: "none",
          borderRadius: 14,
          background: "#FFFFFF",
          border: "1px solid var(--line)",
          padding: "10px 12px",
        }}
      >
        <div className="row between" style={{ marginBottom: 8 }}>
          <span className="serif" style={{ fontSize: 13, fontWeight: 600 }}>
            积分排行榜
          </span>
          {threshold > 0 && (
            <span
              className="mono"
              style={{
                fontSize: 10.5,
                fontWeight: 600,
                color: TB_COLORS.amber,
                padding: "1px 7px",
                borderRadius: 999,
                background: TB_COLORS.amberBg,
                border: `1px solid ${TB_COLORS.amberBorder}`,
              }}
            >
              及格生存线 {threshold} 分
            </span>
          )}
        </div>

        <div className="col" style={{ gap: 6 }}>
          {rankedSeats.map((s, idx) => {
            const sc = getScore(view, s.seat_id);
            const chips = getChipsLeft(view, s.seat_id);
            const passed = threshold > 0 && sc >= threshold;
            const trustCnt = Number(pb.trust_counts?.[s.seat_id] ?? 0);
            const betrayCnt = Number(pb.betray_counts?.[s.seat_id] ?? 0);
            const barPct = Math.max(0, Math.min(100, (Math.max(0, sc) / maxBarScore) * 100));
            const isPinned = focusSeat === s.seat_id;
            const isSpot = spotlightSeats.includes(s.seat_id);
            const win = winners.has(s.seat_id);

            return (
              <button
                key={s.seat_id}
                type="button"
                onClick={() => onFocusSeat(isPinned ? null : s.seat_id)}
                style={{
                  border: `1px solid ${isPinned ? TB_COLORS.clay : isSpot ? s.avatar_color : "transparent"}`,
                  background: isPinned ? "#FBF6F2" : "var(--bg-0)",
                  borderRadius: 10,
                  padding: "5px 8px",
                  cursor: "pointer",
                  display: "grid",
                  gridTemplateColumns: "20px minmax(88px, 128px) minmax(0, 1fr) 56px 52px",
                  alignItems: "center",
                  gap: 8,
                  textAlign: "left",
                }}
              >
                <span
                  className="mono"
                  style={{
                    fontSize: 11,
                    fontWeight: 700,
                    color: idx === 0 ? TB_COLORS.clayDeep : "var(--tx-2)",
                  }}
                >
                  #{idx + 1}
                </span>

                <div className="row" style={{ gap: 6, minWidth: 0 }}>
                  <Avatar name={s.display_name} color={s.avatar_color} size="sm" />
                  <span className="ellipsis" style={{ fontSize: 12, fontWeight: 600, color: "var(--tx-0)" }}>
                    {s.display_name}
                  </span>
                  {speakingSeat === s.seat_id && <SpeakingWave color={s.avatar_color} />}
                </div>

                {/* Horizontal Bar with Shared Vertical Dashed Threshold Marker */}
                <div style={{ position: "relative", height: 14, display: "flex", alignItems: "center" }}>
                  <div style={{ width: "100%", height: 6, borderRadius: 4, background: "var(--bg-2)", overflow: "hidden" }}>
                    <motion.div
                      style={{
                        height: "100%",
                        borderRadius: 4,
                        background: passed ? TB_COLORS.trust : s.avatar_color,
                      }}
                      initial={{ width: "0%" }}
                      animate={{ width: `${barPct}%` }}
                      transition={spring.fluid}
                    />
                  </div>
                  {threshold > 0 && (
                    <div
                      title={`及格线 ${threshold} 分`}
                      style={{
                        position: "absolute",
                        left: `${thresholdPct}%`,
                        top: 0,
                        bottom: 0,
                        width: 0,
                        borderLeft: `1.5px dashed ${TB_COLORS.amber}`,
                        pointerEvents: "none",
                      }}
                    />
                  )}
                </div>

                <div className="row" style={{ justifyContent: "flex-end", gap: 3 }}>
                  <Odometer
                    value={sc}
                    size={14}
                    style={{
                      fontWeight: 700,
                      color: passed ? TB_COLORS.trust : sc < 0 ? TB_COLORS.betray : "var(--tx-0)",
                    }}
                  />
                  {win ? (
                    <span style={{ fontSize: 10, color: TB_COLORS.clayDeep, fontWeight: 700 }}>胜</span>
                  ) : passed ? (
                    <span style={{ fontSize: 10, color: TB_COLORS.trust, fontWeight: 700 }}>过</span>
                  ) : null}
                </div>

                <div className="row mono muted" style={{ justifyContent: "flex-end", gap: 4, fontSize: 10 }}>
                  <span>
                    {trustCnt}/{betrayCnt}
                  </span>
                  {chips > 0 && (
                    <span style={{ color: TB_COLORS.amber, fontWeight: 700 }}>×{chips}</span>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Middle Tier: Active Round Matchup Cards */}
      <div
        style={{
          flex: "none",
          borderRadius: 14,
          background: "#FFFFFF",
          border: "1px solid var(--line)",
          padding: "10px 12px",
        }}
      >
        <div className="row between" style={{ marginBottom: 8 }}>
          <span className="serif" style={{ fontSize: 13, fontWeight: 600 }}>
            第 {round} 轮循环对阵
          </span>
          {byeSeat && (
            <span
              className="row"
              style={{
                gap: 5,
                padding: "2px 9px",
                borderRadius: 999,
                background: TB_COLORS.infoBg,
                border: `1px solid ${TB_COLORS.infoBorder}`,
                color: TB_COLORS.info,
                fontSize: 11,
                fontWeight: 600,
              }}
            >
              轮空 +5 · {seatShortName(seats, byeSeat)}
            </span>
          )}
        </div>

        {currentPairs.length === 0 ? (
          <div className="muted" style={{ fontSize: 12 }}>
            当前暂无进行中的对阵桌。
          </div>
        ) : (
          <div
            style={{
              display: "grid",
              gridTemplateColumns:
                currentPairs.length === 1 ? "1fr" : "repeat(auto-fit, minmax(220px, 1fr))",
              gap: 8,
            }}
          >
            {currentPairs.map(([sidA, sidB], idx) => {
              const sA = seatMap.get(sidA);
              const sB = seatMap.get(sidB);
              const renderMiniStatus = (sid: string) => {
                const p = pendingActions[sid];
                const pr = presences[sid];
                if (phase === "choose") {
                  if (god && reveal && p?.action_type === "commit_choice") {
                    const ch = String(p.payload?.choice ?? "");
                    const dbl = Boolean(p.payload?.use_double_stake);
                    return (
                      <span
                        style={{
                          fontSize: 10.5,
                          fontWeight: 700,
                          color: ch === "trust" ? TB_COLORS.trust : TB_COLORS.betray,
                        }}
                      >
                        {CHOICE_META[ch]?.zh ?? ch}
                        {dbl ? " ×2" : ""}
                      </span>
                    );
                  }
                  if (p || pr?.state === "submitted") {
                    return <span className="muted" style={{ fontSize: 10.5 }}>已锁牌</span>;
                  }
                  if (pr?.state === "thinking") {
                    return <span style={{ fontSize: 10.5, color: TB_COLORS.amber }}>思考中</span>;
                  }
                  return <span className="muted" style={{ fontSize: 10.5 }}>待选</span>;
                }
                if (phase === "negotiate" && pb.current_speaker === sid) {
                  return <span style={{ fontSize: 10.5, color: TB_COLORS.clayDeep, fontWeight: 600 }}>发言中</span>;
                }
                return (
                  <span className="mono muted" style={{ fontSize: 10.5 }}>
                    {getScore(view, sid)}分
                  </span>
                );
              };

              return (
                <div
                  key={`${sidA}-${sidB}-${idx}`}
                  style={{
                    padding: "8px 10px",
                    borderRadius: 11,
                    background: "var(--bg-0)",
                    border: "1px solid var(--line)",
                    display: "grid",
                    gridTemplateColumns: "minmax(0, 1fr) 26px minmax(0, 1fr)",
                    alignItems: "center",
                    gap: 6,
                  }}
                >
                  <div
                    className="col"
                    style={{ gap: 2, minWidth: 0, cursor: "pointer" }}
                    onClick={() => onFocusSeat(focusSeat === sidA ? null : sidA)}
                  >
                    <div className="row" style={{ gap: 5, minWidth: 0 }}>
                      <Avatar name={sA?.display_name ?? sidA} color={sA?.avatar_color ?? "#888"} size="sm" />
                      <b className="ellipsis" style={{ fontSize: 12 }}>
                        {sA?.display_name ?? sidA}
                      </b>
                    </div>
                    <div style={{ paddingLeft: 29 }}>{renderMiniStatus(sidA)}</div>
                  </div>

                  <div className="col" style={{ alignItems: "center", gap: 2 }}>
                    <BalanceScaleGlyph size={14} color="#6B6A64" />
                    <span className="mono muted" style={{ fontSize: 9.5 }}>
                      T{idx + 1}
                    </span>
                  </div>

                  <div
                    className="col"
                    style={{ gap: 2, minWidth: 0, alignItems: "flex-end", cursor: "pointer" }}
                    onClick={() => onFocusSeat(focusSeat === sidB ? null : sidB)}
                  >
                    <div className="row" style={{ gap: 5, minWidth: 0 }}>
                      <b className="ellipsis" style={{ fontSize: 12 }}>
                        {sB?.display_name ?? sidB}
                      </b>
                      <Avatar name={sB?.display_name ?? sidB} color={sB?.avatar_color ?? "#888"} size="sm" />
                    </div>
                    <div style={{ paddingRight: 29 }}>{renderMiniStatus(sidB)}</div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Bottom Tier: Compact Round History Matrix */}
      <div
        className="col"
        style={{
          flex: "1 1 0",
          minHeight: 100,
          borderRadius: 14,
          background: "#FFFFFF",
          border: "1px solid var(--line)",
          padding: "9px 12px",
          overflow: "hidden",
        }}
      >
        <div className="row between" style={{ marginBottom: 6, flex: "none" }}>
          <span className="serif" style={{ fontSize: 12.5, fontWeight: 600 }}>
            历史循环战绩矩阵
          </span>
          <span className="mono muted" style={{ fontSize: 10.5 }}>
            已结算 {history.length} 轮
          </span>
        </div>

        <div className="scroll col" style={{ gap: 5, flex: 1, minHeight: 0 }}>
          {history.length === 0 ? (
            <div className="muted" style={{ fontSize: 12, padding: "8px 0" }}>
              首轮暗牌开牌后，各桌交锋记录将按轮次沉淀于此。
            </div>
          ) : (
            [...history].reverse().map((h) => (
              <div
                key={h.round}
                className="row wrap"
                style={{
                  gap: 6,
                  padding: "6px 8px",
                  borderRadius: 9,
                  background: "var(--bg-0)",
                  border: "1px solid var(--line)",
                  fontSize: 11.5,
                  alignItems: "center",
                }}
              >
                <span className="mono" style={{ fontWeight: 700, color: "var(--tx-1)", minWidth: 30 }}>
                  R{h.round}
                </span>
                {h.pairs.map((pr, pIdx) => (
                  <div
                    key={pIdx}
                    className="row"
                    style={{
                      gap: 4,
                      padding: "2px 7px",
                      borderRadius: 7,
                      background: "#FFFFFF",
                      border: `1px solid ${!pr.fogged && (pr.multiplier ?? 1) > 1 ? TB_COLORS.amberBorder : "var(--line)"}`,
                    }}
                  >
                    <span className="ellipsis" style={{ maxWidth: 68, fontWeight: 600 }}>
                      {seatShortName(seats, pr.seat_a)}
                    </span>
                    <TokenChip choice={pr.fogged ? "fogged" : pr.effective_a} doubled={pr.fogged ? false : pr.double_a} noisy={pr.noise_a} />
                    <span className="mono muted" style={{ fontSize: 10 }}>
                      {pr.fogged || pr.delta_a == null || pr.delta_b == null
                        ? "迷雾"
                        : `${fmtDelta(pr.delta_a)}/${fmtDelta(pr.delta_b)}`}
                    </span>
                    <TokenChip choice={pr.fogged ? "fogged" : pr.effective_b} doubled={pr.fogged ? false : pr.double_b} noisy={pr.noise_b} />
                    <span className="ellipsis" style={{ maxWidth: 68, fontWeight: 600 }}>
                      {seatShortName(seats, pr.seat_b)}
                    </span>
                  </div>
                ))}
                {h.bye_seat && (
                  <span className="mono muted" style={{ fontSize: 10.5 }}>
                    轮空：{seatShortName(seats, h.bye_seat)} ({fmtDelta(h.bye_delta ?? 5)})
                  </span>
                )}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
