import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { SeatProgress } from "../../shell/api/matchFeed";
import type { Presence, SeatInfo, Thought, ViewProjection } from "../../shell/api/types";
import type { StageProps } from "../../shell/stage/registry";
import { useSpeakingSeat } from "../../shell/ui/audio";
import { Avatar, SpeakingWave } from "../../shell/ui/kit";
import { LiveDraft, hasDraft } from "../../shell/ui/LiveDraft";
import { Cascade, CascadeItem, Toggle, spring } from "../../shell/ui/motion";
import {
  BalanceBoard,
  BalanceScaleGlyph,
  BetrayGlyph,
  CounterGlyph,
  DoubleChipGlyph,
  InsuranceGlyph,
  LockCardGlyph,
  NegotiateGlyph,
  SignalNoiseGlyph,
  SuddenDeathGlyph,
  TrophyGlyph,
  TrustGlyph,
} from "./BalanceBoard";
import {
  PACE_OPTIONS,
  useTrustBetrayalDirector,
  type BeatIcon,
  type BeatTone,
  type DirectorBeat,
  type DirectorPace,
  type RevealPair,
  type SpeakerRibbon,
} from "./director";
import {
  CHOICE_META,
  INTENT_ZH,
  PHASE_ZH,
  PRESET_ZH,
  TB_COLORS,
  TB_GLOSSARY,
  fmtDelta,
  fmtSeat,
  getChipsLeft,
  getScore,
  readPayoff,
  seatNo,
  seatShortName,
} from "./labels";

function useBoxWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(1200);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return { ref, w };
}

type LowerTab = "negotiate" | "history" | "after";

interface NegotiationItem {
  key: string;
  round: number;
  pair_idx: number;
  seat_id: string;
  opponent_id?: string | null;
  message: string;
  declared_intent: string;
  seqHint: number;
}

const BEAT_ACCENT: Record<BeatTone, string> = {
  trust: TB_COLORS.trust,
  betray: TB_COLORS.betray,
  amber: TB_COLORS.amber,
  clay: TB_COLORS.clay,
  vio: TB_COLORS.noise,
  info: TB_COLORS.info,
};

function BeatGlyph({ icon, color, size = 24 }: { icon: BeatIcon; color: string; size?: number }) {
  switch (icon) {
    case "trust":
      return <TrustGlyph size={size} color={color} />;
    case "counter":
      return <CounterGlyph size={size} color={color} />;
    case "betray":
    case "mutual_betray":
      return <BetrayGlyph size={size} color={color} />;
    case "siren":
      return <SuddenDeathGlyph size={size} color={color} />;
    case "god_card":
      return <SignalNoiseGlyph size={size} color={color} />;
    case "trophy":
      return <TrophyGlyph size={size} color={color} />;
    case "cards":
    default:
      return <BalanceScaleGlyph size={size} color={color} />;
  }
}

export function TrustBetrayalStage(props: StageProps) {
  const { view, seats, viewer, focusSeat, onFocusSeat } = props;
  const { ref: boxRef, w: boxW } = useBoxWidth();
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);
  const god = viewer === "god" && Boolean(view?.private_state?.all_seats);
  const progress = props.progress ?? {};
  const thoughts = props.thoughts ?? [];

  const director = useTrustBetrayalDirector({
    view,
    events: props.events,
    seats,
    presences: props.presences,
    progress,
    live: Boolean(props.live),
    god,
    viewer,
  });

  const [rulesOpen, setRulesOpen] = useState(false);
  const [glossaryOpen, setGlossaryOpen] = useState(false);
  const [showOS, setShowOS] = useState(true);
  const [heroOsOpen, setHeroOsOpen] = useState(false);
  const [roundFilter, setRoundFilter] = useState<"current" | "all">("current");
  const [lowerTab, setLowerTab] = useState<LowerTab>("negotiate");

  const pb = view?.public_board ?? {};
  const ps = view?.private_state ?? {};
  const phase = String(view?.phase_id ?? pb.phase_id ?? "");
  const round = Number(pb.round ?? view?.round_no ?? 0) || 0;
  const over = phase === "game_over" || phase === "post_game_chat" || Boolean(pb.outcome);
  const comments: any[] = useMemo(
    () =>
      pb.post_game_comments ??
      props.events.filter((e) => e.event_type === "tb.post_game_comment").map((e) => e.payload),
    [pb.post_game_comments, props.events],
  );
  const afterParty = phase === "post_game_chat" || comments.length > 0;

  // Auto-surface Tea Party tab when after-party opens, reset gracefully if scrubbing earlier.
  const prevAfterRef = useRef(false);
  useEffect(() => {
    if (afterParty && !prevAfterRef.current) {
      setLowerTab("after");
    } else if (!afterParty && prevAfterRef.current && lowerTab === "after") {
      setLowerTab("negotiate");
    }
    prevAfterRef.current = afterParty;
  }, [afterParty, lowerTab]);

  // If negotiation is disabled, default the lower tab to history cleanly on initial mount.
  const initTabRef = useRef(false);
  useEffect(() => {
    if (!view || initTabRef.current) return;
    initTabRef.current = true;
    if (pb.enable_negotiation === false && !afterParty) {
      setLowerTab("history");
    }
  }, [view, pb.enable_negotiation, afterParty]);

  // Close Rules & Glossary popovers on Escape or outside click.
  const rulesRef = useRef<HTMLDivElement>(null);
  const glossaryRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!rulesOpen && !glossaryOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setRulesOpen(false);
        setGlossaryOpen(false);
      }
    };
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (rulesOpen && rulesRef.current && !rulesRef.current.contains(target)) {
        setRulesOpen(false);
      }
      if (glossaryOpen && glossaryRef.current && !glossaryRef.current.contains(target)) {
        setGlossaryOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown);
    };
  }, [rulesOpen, glossaryOpen]);

  // Build unified chronological negotiations list (deduping events + public_board.negotiations)
  const negotiations: NegotiationItem[] = useMemo(() => {
    if (!view) return [];
    const out: NegotiationItem[] = [];
    const seen = new Set<string>();

    for (const e of props.events) {
      if (e.event_type !== "tb.negotiate_speech") continue;
      const p = e.payload ?? {};
      const sid = String(p.seat_id ?? e.actor_seat_id ?? "");
      const msg = String(p.message ?? "").trim();
      if (!sid || !msg) continue;
      const rNo = Number(p.round ?? e.round_no ?? 1) || 1;
      const sig = `${rNo}|${sid}|${msg}`;
      if (seen.has(sig)) continue;
      seen.add(sig);
      out.push({
        key: `ev-${e.event_seq}`,
        round: rNo,
        pair_idx: Number(p.pair_idx ?? 0),
        seat_id: sid,
        opponent_id: p.opponent_id ?? null,
        message: msg,
        declared_intent: String(p.declared_intent ?? "undecided"),
        seqHint: e.event_seq,
      });
    }

    (Array.isArray(pb.negotiations) ? pb.negotiations : []).forEach((n: any, idx: number) => {
      const sid = String(n?.seat_id ?? "");
      const msg = String(n?.message ?? "").trim();
      if (!sid || !msg) return;
      const rNo = Number(n?.round ?? 1) || 1;
      const sig = `${rNo}|${sid}|${msg}`;
      if (seen.has(sig)) return;
      seen.add(sig);
      out.push({
        key: `pb-neg-${idx}`,
        round: rNo,
        pair_idx: Number(n?.pair_idx ?? 0),
        seat_id: sid,
        opponent_id: n?.opponent_id ?? null,
        message: msg,
        declared_intent: String(n?.declared_intent ?? "undecided"),
        seqHint: 10000 + idx,
      });
    });

    return out.sort((a, b) => a.seqHint - b.seqHint);
  }, [view, props.events, pb.negotiations]);

  // Pair each negotiation speech with God-only inner_thought
  const thoughtByNegKey = useMemo(() => {
    const map = new Map<string, string>();
    if (!god || !thoughts.length) return map;
    const used = new Set<number>();
    for (const item of negotiations) {
      const match =
        thoughts.find(
          (t) =>
            !used.has(t.event_seq) &&
            t.seat_id === item.seat_id &&
            t.round_no === item.round &&
            t.phase_id === "negotiate",
        ) ??
        thoughts.find(
          (t) =>
            !used.has(t.event_seq) &&
            t.seat_id === item.seat_id &&
            t.round_no === item.round &&
            t.phase_id !== "choose",
        );
      if (match?.inner_thought) {
        used.add(match.event_seq);
        map.set(item.key, match.inner_thought);
      }
    }
    return map;
  }, [god, negotiations, thoughts]);

  // Map `${round}|${seat_id}` -> declared_intent so History tab can spot hypocrisy!
  const intentByRoundSeat = useMemo(() => {
    const m = new Map<string, string>();
    for (const n of negotiations) {
      m.set(`${n.round}|${n.seat_id}`, n.declared_intent);
    }
    return m;
  }, [negotiations]);

  if (!view) return <div className="empty">等待信任天平就位…</div>;

  const stacked = boxW < 760;
  const payoff = readPayoff(view);
  const endMode = String(pb.end_mode ?? "fog_horizon");
  const minRounds = Number(pb.min_rounds ?? 0);
  const maxRounds = Number(pb.max_rounds ?? 0);
  const suddenDeath = Boolean(pb.sudden_death_last_round);
  const enableNoise = Boolean(pb.enable_signal_noise);
  const noiseProb = Number(pb.noise_probability ?? 0);
  const presetLabel = PRESET_ZH[String(pb.preset_id ?? "")] ?? String(pb.preset_id ?? "标准对局");
  const phaseLabel = PHASE_ZH[phase] ?? String(view.phase_label ?? pb.phase_label ?? "准备中").replace(/^.*?·\s*/, "");

  const effects: Array<{ key: string; label: string; desc?: string }> = (pb.active_effects ?? []).map(
    (ef: any, i: number) =>
      typeof ef === "string"
        ? { key: `ef-${i}`, label: ef }
        : { key: ef.effect_id ?? `ef-${i}`, label: ef.label ?? ef.effect_id ?? "神谕效果", desc: ef.description },
  );

  const historyCount = Array.isArray(pb.round_history) ? pb.round_history.length : 0;
  const effectiveSpotlight = focusSeat ? [focusSeat] : director.spotlightSeats;

  return (
    <div
      ref={boxRef}
      style={{
        height: "100%",
        minHeight: 0,
        display: "flex",
        flexDirection: "column",
        gap: 10,
        padding: "10px 14px 12px",
      }}
    >
      {/* ───────── Compact 36px Single-Row Top Ribbon ───────── */}
      <div
        className="row"
        style={{
          flex: "none",
          height: 36,
          gap: 8,
          padding: "0 12px",
          borderRadius: 12,
          background: "#FFFFFF",
          border: `1px solid ${suddenDeath ? TB_COLORS.betrayBorder : "var(--line)"}`,
          alignItems: "center",
          position: "relative",
        }}
      >
        {/* Balance Scale & Round */}
        <div className="row" style={{ gap: 6, minWidth: 0 }}>
          <BalanceScaleGlyph size={15} color={suddenDeath ? TB_COLORS.betray : TB_COLORS.clay} />
          <span className="serif" style={{ fontSize: 13.5, fontWeight: 600, whiteSpace: "nowrap" }}>
            {over ? "终局" : round > 0 ? `第 ${round} 轮` : "准备"}
          </span>
          <span className="muted ellipsis" style={{ fontSize: 12 }}>
            · {phaseLabel}
          </span>
        </div>

        <i style={{ width: 1, height: 14, background: "var(--line)", flex: "none" }} />

        {/* Horizon / Sudden Death Pill */}
        {suddenDeath ? (
          <span
            className="row"
            style={{
              gap: 4,
              height: 22,
              padding: "0 8px",
              borderRadius: 999,
              background: TB_COLORS.betrayBg,
              border: `1px solid ${TB_COLORS.betrayBorder}`,
              color: TB_COLORS.betray,
              fontSize: 11,
              fontWeight: 700,
              flex: "none",
              whiteSpace: "nowrap",
            }}
          >
            <SuddenDeathGlyph size={12} color={TB_COLORS.betray} />
            终局警报 · 最后一轮
          </span>
        ) : endMode === "fog_horizon" && minRounds > 0 ? (
          <span
            className="mono"
            style={{
              height: 22,
              padding: "0 8px",
              borderRadius: 999,
              background: "var(--bg-1)",
              border: "1px solid var(--line)",
              color: "var(--tx-1)",
              fontSize: 11,
              display: "inline-flex",
              alignItems: "center",
              flex: "none",
              whiteSpace: "nowrap",
            }}
            title={`第 ${minRounds} 轮后每轮有概率触发终局，至多 ${maxRounds} 轮`}
          >
            迷雾区间 {minRounds}~{maxRounds}
          </span>
        ) : maxRounds > 0 ? (
          <span
            className="mono muted"
            style={{ fontSize: 11, flex: "none", whiteSpace: "nowrap" }}
          >
            共 {maxRounds} 轮
          </span>
        ) : null}

        {/* Signal Noise Indicator (compact) */}
        {enableNoise && boxW >= 860 && (
          <span
            className="row mono"
            style={{
              gap: 4,
              height: 22,
              padding: "0 8px",
              borderRadius: 999,
              background: TB_COLORS.noiseBg,
              border: `1px solid ${TB_COLORS.noiseBorder}`,
              color: TB_COLORS.noise,
              fontSize: 11,
              fontWeight: 600,
              flex: "none",
              whiteSpace: "nowrap",
            }}
            title={`信号噪声已开启：每次行动有 ${Math.round(noiseProb * 100)}% 概率发生翻转`}
          >
            <SignalNoiseGlyph size={12} color={TB_COLORS.noise} />
            噪声 {Math.round(noiseProb * 100)}%
          </span>
        )}

        {/* Active God Effects Pill */}
        {effects.length > 0 && (
          <span
            className="pill vio"
            title={effects.map((e) => `${e.label}${e.desc ? `：${e.desc}` : ""}`).join("\n")}
            style={{ height: 22, padding: "0 9px", fontSize: 11, flex: "none" }}
          >
            神谕 · {effects[0].label}
            {effects.length > 1 ? ` +${effects.length - 1}` : ""}
          </span>
        )}

        <span className="grow" />

        {/* Unpin manual focus */}
        <AnimatePresence initial={false}>
          {focusSeat && (
            <motion.button
              key="unpin"
              type="button"
              initial={{ opacity: 0, scale: 0.92 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.92 }}
              transition={spring.snappy}
              onClick={() => onFocusSeat(null)}
              style={{
                border: `1px solid ${TB_COLORS.clay}`,
                background: TB_COLORS.clayBg,
                color: TB_COLORS.clayDeep,
                borderRadius: 999,
                height: 24,
                padding: "0 10px",
                fontSize: 11.5,
                fontWeight: 600,
                cursor: "pointer",
                whiteSpace: "nowrap",
              }}
            >
              恢复自动跟拍
            </motion.button>
          )}
        </AnimatePresence>

        {/* Compact Rules & Payoff Matrix Popover */}
        <div ref={rulesRef} style={{ position: "relative", flex: "none" }}>
          <button
            type="button"
            onClick={() => {
              setGlossaryOpen(false);
              setRulesOpen((v) => !v);
            }}
            style={{
              border: `1px solid ${rulesOpen ? "var(--ink)" : "var(--line-2)"}`,
              background: rulesOpen ? "var(--ink)" : "#FFFFFF",
              color: rulesOpen ? "var(--on-ink)" : "var(--tx-1)",
              borderRadius: 999,
              height: 24,
              padding: "0 10px",
              fontSize: 11.5,
              fontWeight: 500,
              cursor: "pointer",
              whiteSpace: "nowrap",
            }}
            title="查看收益矩阵与本局参数"
          >
            规则
          </button>

          <AnimatePresence>
            {rulesOpen && (
              <motion.div
                initial={{ opacity: 0, y: 6, scale: 0.97 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 4, scale: 0.97 }}
                transition={spring.snappy}
                style={{
                  position: "absolute",
                  right: 0,
                  top: 32,
                  zIndex: 25,
                  width: 356,
                  padding: "13px 15px",
                  borderRadius: 14,
                  background: "#FFFFFF",
                  border: "1px solid var(--line-2)",
                  boxShadow: "var(--shadow-2)",
                }}
              >
                <div className="row between" style={{ marginBottom: 9 }}>
                  <span className="serif" style={{ fontSize: 14, fontWeight: 600 }}>
                    {presetLabel}
                  </span>
                  <span className="pill" style={{ height: 20, fontSize: 10.5 }}>
                    {endMode === "fog_horizon" ? `迷雾 ${minRounds}~${maxRounds} 轮` : `固定 ${maxRounds} 轮`}
                  </span>
                </div>

                {/* 3×3 Payoff Matrix Table */}
                <div
                  style={{
                    borderRadius: 10,
                    border: "1px solid var(--line)",
                    overflow: "hidden",
                    marginBottom: 10,
                    fontSize: 11.5,
                  }}
                >
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "68px 1fr 1fr 1fr",
                      background: "var(--bg-1)",
                      padding: "5px 7px",
                      fontWeight: 600,
                      color: "var(--tx-1)",
                      fontSize: 10.8,
                    }}
                  >
                    <span>我 \ 对手</span>
                    <span style={{ textAlign: "center", color: TB_COLORS.trust }}>信任</span>
                    <span style={{ textAlign: "center", color: TB_COLORS.betray }}>背叛</span>
                    <span style={{ textAlign: "center", color: TB_COLORS.info }}>反制</span>
                  </div>
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "68px 1fr 1fr 1fr",
                      padding: "6px 7px",
                      borderTop: "1px solid var(--line)",
                      background: "#FFFFFF",
                    }}
                  >
                    <span style={{ fontWeight: 600, color: TB_COLORS.trust }}>信任</span>
                    <span className="mono" style={{ textAlign: "center", fontWeight: 700, color: TB_COLORS.trust }}>
                      {fmtDelta(payoff.mutualTrust)}/{fmtDelta(payoff.mutualTrust)}
                    </span>
                    <span className="mono" style={{ textAlign: "center", fontWeight: 700, color: TB_COLORS.betray }}>
                      {fmtDelta(payoff.trustLose)}/{fmtDelta(payoff.betrayWin)}
                    </span>
                    <span className="mono" style={{ textAlign: "center", fontWeight: 700, color: TB_COLORS.trust }}>
                      {fmtDelta(payoff.trustVsCounter)}/{fmtDelta(payoff.counterLose)}
                    </span>
                  </div>
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "68px 1fr 1fr 1fr",
                      padding: "6px 7px",
                      borderTop: "1px solid var(--line)",
                      background: "var(--bg-0)",
                    }}
                  >
                    <span style={{ fontWeight: 600, color: TB_COLORS.betray }}>背叛</span>
                    <span className="mono" style={{ textAlign: "center", fontWeight: 700, color: TB_COLORS.trust }}>
                      {fmtDelta(payoff.betrayWin)}/{fmtDelta(payoff.trustLose)}
                    </span>
                    <span className="mono" style={{ textAlign: "center", fontWeight: 700, color: TB_COLORS.betray }}>
                      {fmtDelta(payoff.mutualBetray)}/{fmtDelta(payoff.mutualBetray)}
                    </span>
                    <span className="mono" style={{ textAlign: "center", fontWeight: 700, color: TB_COLORS.betray }}>
                      {fmtDelta(payoff.betrayCaught)}/{fmtDelta(payoff.counterWin)}
                    </span>
                  </div>
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "68px 1fr 1fr 1fr",
                      padding: "6px 7px",
                      borderTop: "1px solid var(--line)",
                      background: "#FFFFFF",
                    }}
                  >
                    <span style={{ fontWeight: 600, color: TB_COLORS.info }}>反制</span>
                    <span className="mono" style={{ textAlign: "center", fontWeight: 700, color: TB_COLORS.betray }}>
                      {fmtDelta(payoff.counterLose)}/{fmtDelta(payoff.trustVsCounter)}
                    </span>
                    <span className="mono" style={{ textAlign: "center", fontWeight: 700, color: TB_COLORS.info }}>
                      {fmtDelta(payoff.counterWin)}/{fmtDelta(payoff.betrayCaught)}
                    </span>
                    <span className="mono" style={{ textAlign: "center", fontWeight: 700, color: TB_COLORS.betray }}>
                      {fmtDelta(payoff.mutualCounter)}/{fmtDelta(payoff.mutualCounter)}
                    </span>
                  </div>
                </div>

                {/* Match Switches */}
                <div className="col" style={{ gap: 5, fontSize: 11.8 }}>
                  <div className="row between">
                    <span className="muted">胜负判定</span>
                    <b style={{ color: TB_COLORS.clayDeep }}>无及格线 · 允许负分 · 最高分胜</b>
                  </div>
                  <div className="row between">
                    <span className="muted">暗牌前公开谈判</span>
                    <b>{pb.enable_negotiation === false ? "关闭" : "开启（廉价承诺）"}</b>
                  </div>
                  <div className="row between">
                    <span className="muted">信号噪声翻转</span>
                    <b style={{ color: enableNoise ? TB_COLORS.noise : "var(--tx-2)" }}>
                      {enableNoise ? `开启（${Math.round(noiseProb * 100)}% 概率）` : "关闭"}
                    </b>
                  </div>
                  <div className="row between">
                    <span className="muted">双倍筹码规则</span>
                    <b style={{ color: TB_COLORS.amber }}>单方 ×2 · 双方 ×4（正负同倍）</b>
                  </div>
                </div>

                {effects.length > 0 && (
                  <div style={{ marginTop: 9, paddingTop: 8, borderTop: "1px solid var(--line)" }}>
                    <div className="muted" style={{ fontSize: 11, fontWeight: 600, marginBottom: 4 }}>
                      当前生效神谕
                    </div>
                    <div className="col" style={{ gap: 4 }}>
                      {effects.map((ef) => (
                        <div
                          key={ef.key}
                          style={{
                            padding: "5px 8px",
                            borderRadius: 8,
                            background: TB_COLORS.noiseBg,
                            border: `1px solid ${TB_COLORS.noiseBorder}`,
                            fontSize: 11.5,
                          }}
                        >
                          <b style={{ color: TB_COLORS.noise }}>{ef.label}</b>
                          {ef.desc ? <div className="dim">{ef.desc}</div> : null}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* Zero-Footprint Game Theory Glossary Popover */}
        <div ref={glossaryRef} style={{ position: "relative", flex: "none" }}>
          <button
            type="button"
            onClick={() => {
              setRulesOpen(false);
              setGlossaryOpen((v) => !v);
            }}
            style={{
              border: `1px solid ${glossaryOpen ? "var(--ink)" : "var(--line-2)"}`,
              background: glossaryOpen ? "var(--ink)" : "#FFFFFF",
              color: glossaryOpen ? "var(--on-ink)" : "var(--tx-1)",
              borderRadius: 999,
              height: 24,
              padding: "0 10px",
              fontSize: 11.5,
              fontWeight: 500,
              cursor: "pointer",
              whiteSpace: "nowrap",
            }}
            title="博弈论与本局机制术语速查"
          >
            术语
          </button>

          <AnimatePresence>
            {glossaryOpen && (
              <motion.div
                initial={{ opacity: 0, y: 6, scale: 0.97 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 4, scale: 0.97 }}
                transition={spring.snappy}
                style={{
                  position: "absolute",
                  right: 0,
                  top: 32,
                  zIndex: 25,
                  width: 324,
                  maxHeight: 380,
                  display: "flex",
                  flexDirection: "column",
                  padding: "12px 14px",
                  borderRadius: 14,
                  background: "#FFFFFF",
                  border: "1px solid var(--line-2)",
                  boxShadow: "var(--shadow-2)",
                }}
              >
                <div className="row between" style={{ marginBottom: 8, flex: "none" }}>
                  <span className="serif" style={{ fontSize: 14, fontWeight: 600 }}>
                    博弈术语速查
                  </span>
                  <span className="muted" style={{ fontSize: 11 }}>
                    共 {TB_GLOSSARY.length} 条
                  </span>
                </div>
                <div className="scroll col" style={{ gap: 6, paddingRight: 2 }}>
                  {TB_GLOSSARY.map((g) => (
                    <div
                      key={g.term}
                      style={{
                        padding: "6px 9px",
                        borderRadius: 9,
                        background: "var(--bg-0)",
                        border: "1px solid var(--line)",
                        fontSize: 12,
                        lineHeight: 1.55,
                      }}
                    >
                      <b style={{ color: "var(--tx-0)", marginRight: 6 }}>{g.term}</b>
                      <span className="dim">{g.desc}</span>
                    </div>
                  ))}
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* Director Pace Control */}
        {props.live && (
          <PaceSelector pace={director.pace} onChange={director.setPace} compact={boxW < 820} />
        )}
      </div>

      {/* ───────── Calm Editorial 2-Zone Theater (56% Arena | 44% Focus Theater) ───────── */}
      <LayoutGroup>
        <div
          style={{
            flex: 1,
            minHeight: 0,
            display: "flex",
            flexDirection: stacked ? "column" : "row",
            gap: 12,
          }}
        >
          {/* Left Zone (~56%): BalanceBoard Arena + Dramatic Card-Flip Curtain */}
          <motion.div
            layout
            transition={spring.fluid}
            className="panel"
            style={{
              flex: stacked ? "0 0 48%" : "0 0 56%",
              minHeight: 0,
              minWidth: 0,
              borderRadius: 16,
              padding: stacked ? 4 : 6,
              position: "relative",
              overflow: "hidden",
              background: "#FAF9F5",
              borderColor: "#E8E6DC",
              boxShadow: "none",
            }}
          >
            <BalanceBoard
              view={view}
              viewer={viewer}
              seats={seats}
              presences={props.presences}
              pendingActions={props.pendingActions}
              focusSeat={focusSeat}
              onFocusSeat={onFocusSeat}
              reveal={props.reveal}
              spotlightSeats={effectiveSpotlight}
              compact={boxW < 980}
            />

            {/* Non-blocking Speaker Shift Ribbon */}
            <AnimatePresence>
              {director.ribbon && !director.currentBeat && (
                <SpeakerRibbonBanner ribbon={director.ribbon} seatMap={seatMap} />
              )}
            </AnimatePresence>

            {/* Dramatic Card-Flip Reveal & Milestone Curtain Overlay */}
            <AnimatePresence mode="wait">
              {director.currentBeat && (
                <ModeratorCurtainOverlay
                  key={director.currentBeat.id}
                  beat={director.currentBeat}
                  queueLength={director.queueLength}
                  paceMult={director.paceMult}
                  paused={director.curtainPaused}
                  onTogglePause={director.toggleCurtainPause}
                  view={view}
                  seats={seats}
                  god={god}
                  onSkip={director.skipCurrent}
                  onSkipAll={director.skipAll}
                />
              )}
            </AnimatePresence>
          </motion.div>

          {/* Right Zone (~44%): 焦点剧场 (Hero Card + Single Scrollable Tab Ledger) */}
          <div
            className="panel"
            style={{
              flex: "1 1 0",
              minWidth: 0,
              minHeight: 0,
              display: "flex",
              flexDirection: "column",
              borderRadius: 16,
              background: "#FFFFFF",
              borderColor: "#E8E6DC",
              overflow: "hidden",
            }}
          >
            {/* Tier 1: Top Hero Card */}
            <div
              className="scroll"
              style={{
                flex: "none",
                padding: "13px 15px 12px",
                borderBottom: "1px solid var(--line)",
                background: "#FDFCF9",
                maxHeight: stacked ? "46%" : "50%",
              }}
            >
              <ActiveSpotlightHero
                view={view}
                seats={seats}
                seatMap={seatMap}
                god={god}
                reveal={props.reveal}
                over={over}
                focusSeat={focusSeat}
                onUnpin={() => onFocusSeat(null)}
                presences={props.presences}
                pending={props.pendingActions}
                progress={progress}
                negotiations={negotiations}
                thoughtByNegKey={thoughtByNegKey}
                thoughts={thoughts}
                heroOsOpen={heroOsOpen}
                onToggleHeroOs={() => setHeroOsOpen((v) => !v)}
              />
            </div>

            {/* Tier 2: Clean Segmented Tab Bar */}
            <div
              className="row"
              style={{
                flex: "none",
                padding: "8px 14px",
                gap: 6,
                borderBottom: "1px solid var(--line)",
                background: "#FFFFFF",
                alignItems: "center",
              }}
            >
              <div className="row" style={{ gap: 2, padding: 2, borderRadius: 999, background: "var(--bg-1)" }}>
                {afterParty && (
                  <TabPill active={lowerTab === "after"} onClick={() => setLowerTab("after")}>
                    赛后茶话会 ({comments.length}/{seats.length})
                  </TabPill>
                )}
                <TabPill active={lowerTab === "negotiate"} onClick={() => setLowerTab("negotiate")}>
                  本轮交锋
                </TabPill>
                <TabPill active={lowerTab === "history"} onClick={() => setLowerTab("history")}>
                  历史开牌{historyCount > 0 ? ` (${historyCount})` : ""}
                </TabPill>
              </div>

              <span className="grow" />

              {lowerTab === "negotiate" && round > 1 && (
                <button
                  type="button"
                  onClick={() => setRoundFilter((r) => (r === "current" ? "all" : "current"))}
                  style={{
                    border: "1px solid var(--line)",
                    background: "var(--bg-0)",
                    color: "var(--tx-1)",
                    borderRadius: 999,
                    height: 22,
                    padding: "0 9px",
                    fontSize: 11,
                    cursor: "pointer",
                    whiteSpace: "nowrap",
                    flex: "none",
                  }}
                >
                  {roundFilter === "current" ? `仅第${round}轮` : "全部回合"}
                </button>
              )}

              {god && lowerTab === "negotiate" && (
                <label className="row" style={{ gap: 5, fontSize: 11.5, color: "var(--tx-2)" }}>
                  <Toggle checked={showOS} onChange={setShowOS} /> OS
                </label>
              )}
            </div>

            {/* Active Tab Body (SOLE scrollable list) */}
            <div className="scroll" style={{ flex: 1, minHeight: 0, padding: "11px 15px" }}>
              {lowerTab === "after" && afterParty ? (
                <AfterPartyGrid
                  view={view}
                  seats={seats}
                  comments={comments}
                  pending={props.pendingActions}
                  presences={props.presences}
                  progress={progress}
                />
              ) : lowerTab === "history" ? (
                <RevealHistoryLedger
                  view={view}
                  seats={seats}
                  seatMap={seatMap}
                  god={god}
                  focusSeat={focusSeat}
                  intentByRoundSeat={intentByRoundSeat}
                />
              ) : (
                <NegotiationStream
                  view={view}
                  seats={seats}
                  seatMap={seatMap}
                  god={god}
                  showOS={showOS}
                  negotiations={negotiations}
                  thoughtByKey={thoughtByNegKey}
                  roundFilter={roundFilter}
                  focusSeat={focusSeat}
                  privateState={ps}
                />
              )}
            </div>
          </div>
        </div>
      </LayoutGroup>
    </div>
  );
}

/* ───────────── Pace Selector ───────────── */
function PaceSelector({
  pace,
  onChange,
  compact,
}: {
  pace: DirectorPace;
  onChange: (p: DirectorPace) => void;
  compact?: boolean;
}) {
  return (
    <div
      className="row"
      style={{
        gap: 1,
        height: 24,
        padding: 2,
        borderRadius: 999,
        background: "var(--bg-1)",
        border: "1px solid var(--line)",
        flex: "none",
      }}
      title="幕间开牌节奏（舒缓 0.8x / 标准 1x / 紧凑 1.5x / 跳过幕间）"
    >
      {PACE_OPTIONS.map((o) => {
        const active = pace === o.value;
        return (
          <button
            key={o.value}
            type="button"
            onClick={() => onChange(o.value)}
            title={o.label}
            style={{
              position: "relative",
              border: 0,
              background: "none",
              cursor: "pointer",
              height: 18,
              padding: compact ? "0 6px" : "0 8px",
              borderRadius: 999,
              fontSize: 11,
              fontWeight: active ? 600 : 500,
              color: active ? "var(--on-ink)" : "var(--tx-1)",
              whiteSpace: "nowrap",
            }}
          >
            {active && (
              <motion.i
                layoutId="tb-dir-pace"
                transition={spring.snappy}
                style={{ position: "absolute", inset: 0, borderRadius: 999, background: "var(--ink)" }}
              />
            )}
            <span style={{ position: "relative" }}>{o.short}</span>
          </button>
        );
      })}
    </div>
  );
}

/* ───────────── Dramatic 2-Phase Card-Flip Reveal Curtain Overlay (Ivory Editorial) ───────────── */
function ModeratorCurtainOverlay({
  beat,
  queueLength,
  paceMult,
  paused,
  onTogglePause,
  view,
  seats,
  god,
  onSkip,
  onSkipAll,
}: {
  beat: DirectorBeat;
  queueLength: number;
  paceMult: number;
  paused: boolean;
  onTogglePause: () => void;
  view: ViewProjection;
  seats: SeatInfo[];
  god: boolean;
  onSkip: () => void;
  onSkipAll: () => void;
}) {
  const speakingSeat = useSpeakingSeat();
  const accent = BEAT_ACCENT[beat.tone] ?? TB_COLORS.clay;
  const holdSec = Math.max(1.0, (beat.durationMs * paceMult) / 1000);
  const hasReveal = Boolean(beat.revealPairs && beat.revealPairs.length > 0);
  const settle = { type: "spring", stiffness: 240, damping: 24, mass: 0.85 } as const;

  // 2-Phase Card-Flip choreography: Phase 0 (face-down tension) -> Phase 1 (crisp spring flip reveal!)
  const [flipped, setFlipped] = useState(!hasReveal);
  useEffect(() => {
    if (!hasReveal) {
      setFlipped(true);
      return;
    }
    setFlipped(false);
    const delayMs = Math.max(420, Math.round(760 * Math.min(1.2, paceMult || 1)));
    const t = window.setTimeout(() => setFlipped(true), delayMs);
    return () => window.clearTimeout(t);
  }, [beat.id, hasReveal, paceMult]);

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0, transition: { duration: 0.24, ease: "easeIn" } }}
      transition={{ duration: 0.28, ease: "easeOut" }}
      style={{
        position: "absolute",
        inset: 0,
        zIndex: 12,
        display: "grid",
        placeItems: "center",
        padding: 18,
        // Warm translucent ivory veil — strictly NO backdrop-filter!
        background: "rgba(250, 249, 245, 0.78)",
      }}
    >
      <motion.div
        initial={{ opacity: 0, y: 16, scale: 0.97 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: -10, scale: 0.985, transition: { duration: 0.2 } }}
        transition={settle}
        style={{
          width: hasReveal
            ? beat.revealPairs!.length > 1
              ? "min(490px, 96%)"
              : "min(436px, 94%)"
            : "min(380px, 92%)",
          borderRadius: 16,
          background: "#FFFFFF",
          border: "1px solid var(--line-2)",
          padding: "16px 20px 14px",
          boxShadow: "var(--shadow-2)",
          textAlign: "center",
          position: "relative",
        }}
      >
        {/* Editorial Kicker Flanked by Hairlines */}
        <div className="row" style={{ gap: 10, fontSize: 11, color: "var(--tx-2)", letterSpacing: "0.08em" }}>
          <span style={{ flex: 1, height: 1, background: "var(--line-2)" }} />
          <span className="row" style={{ gap: 6, whiteSpace: "nowrap" }}>
            <span style={{ width: 5, height: 5, borderRadius: "50%", background: accent, display: "inline-block" }} />
            {beat.kicker}
          </span>
          <span style={{ flex: 1, height: 1, background: "var(--line-2)" }} />
        </div>

        {/* If Card-Flip Reveal Beat -> Render 2-Phase Opposing Cards */}
        {hasReveal ? (
          <div className="col" style={{ gap: 12, marginTop: 12 }}>
            <div className="col" style={{ gap: 10 }}>
              {beat.revealPairs!.map((pr, idx) => (
                <RevealPairCardRow
                  key={`${pr.seat_a}-${pr.seat_b}-${idx}`}
                  pair={pr}
                  seats={seats}
                  flipped={flipped}
                  god={god}
                  compact={beat.revealPairs!.length > 1}
                />
              ))}
            </div>

            {beat.byeSeat && (
              <div
                className="mono"
                style={{
                  alignSelf: "center",
                  padding: "2px 10px",
                  borderRadius: 999,
                  background: TB_COLORS.infoBg,
                  border: `1px solid ${TB_COLORS.infoBorder}`,
                  color: TB_COLORS.info,
                  fontSize: 11,
                  fontWeight: 600,
                }}
              >
                本轮轮空：{seatShortName(seats, beat.byeSeat)} ({fmtDelta(beat.byeDelta ?? 5)} 分)
              </div>
            )}

            {/* Reveal Verdict Headline (animates crisply once flipped!) */}
            <motion.div
              animate={{ opacity: flipped ? 1 : 0.35, y: flipped ? 0 : 4 }}
              transition={spring.snappy}
              className="col"
              style={{ gap: 2 }}
            >
              <div
                className="serif"
                style={{
                  fontSize: beat.revealPairs!.length > 1 ? 18 : 21,
                  fontWeight: 600,
                  color: "var(--tx-0)",
                  letterSpacing: "0.06em",
                }}
              >
                {flipped ? beat.title : "双方暗牌揭晓中…"}
              </div>
              <div className="dim" style={{ fontSize: 12.5 }}>
                {flipped ? beat.subtitle : "所有暗牌已同步锁定，即将翻开"}
              </div>
            </motion.div>
          </div>
        ) : (
          /* Standard Editorial Milestone Curtain (Sudden Death / God Card / Outcome) */
          <>
            <motion.div
              initial={{ opacity: 0, scale: 0.78 }}
              animate={{ opacity: 1, scale: 1 }}
              transition={{ ...settle, delay: 0.04 }}
              style={{
                width: 56,
                height: 56,
                borderRadius: "50%",
                margin: "14px auto 11px",
                display: "grid",
                placeItems: "center",
                border: `1px solid ${accent}55`,
              }}
            >
              <div
                style={{
                  width: 46,
                  height: 46,
                  borderRadius: "50%",
                  display: "grid",
                  placeItems: "center",
                  background: "#FAF9F5",
                  border: `1.5px solid ${accent}`,
                }}
              >
                <BeatGlyph icon={beat.icon} color={accent} size={23} />
              </div>
            </motion.div>

            <div
              className="serif"
              style={{
                fontSize: 23,
                fontWeight: 600,
                color: "var(--tx-0)",
                letterSpacing: "0.1em",
                lineHeight: 1.3,
              }}
            >
              {beat.title}
            </div>

            <svg
              width="74"
              height="9"
              viewBox="0 0 74 9"
              style={{ display: "block", margin: "8px auto 6px" }}
              aria-hidden="true"
            >
              <path d="M0 4.5H30M44 4.5H74" stroke={accent} strokeWidth="1" opacity="0.55" />
              <path d="M37 1L40.5 4.5L37 8L33.5 4.5Z" fill="none" stroke={accent} strokeWidth="1" />
            </svg>

            <div className="dim" style={{ fontSize: 13, lineHeight: 1.6 }}>
              {beat.subtitle}
            </div>

            {beat.focusSeats && beat.focusSeats.length > 0 && (
              <div className="row wrap" style={{ justifyContent: "center", gap: 6, marginTop: 11 }}>
                {beat.focusSeats.slice(0, 6).map((sid) => {
                  const s = seats.find((x) => x.seat_id === sid);
                  return (
                    <span
                      key={sid}
                      className="row"
                      style={{
                        gap: 5,
                        padding: "2px 9px 2px 4px",
                        borderRadius: 999,
                        background: "var(--bg-0)",
                        border: `1px solid ${accent}66`,
                        fontSize: 11.5,
                        fontWeight: 600,
                      }}
                    >
                      <Avatar name={s?.display_name ?? sid} color={s?.avatar_color ?? accent} size="sm" />
                      <span>{fmtSeat(view, seats, sid)}</span>
                    </span>
                  );
                })}
              </div>
            )}
          </>
        )}

        {/* Hairline Countdown Bar + Pause / Skip Controls */}
        <div style={{ marginTop: 14 }}>
          <div style={{ height: 1.5, borderRadius: 2, background: "var(--bg-1)", overflow: "hidden", marginBottom: 9 }}>
            {paused ? (
              <div style={{ width: "100%", height: "100%", background: accent, opacity: 0.45 }} />
            ) : (
              <motion.div
                key={`prog-${beat.id}`}
                initial={{ width: "0%" }}
                animate={{ width: "100%" }}
                transition={{ duration: holdSec, ease: "linear" }}
                style={{ height: "100%", background: accent }}
              />
            )}
          </div>

          <div className="row between" style={{ fontSize: 11.5 }}>
            <span className="row muted" style={{ gap: 6 }}>
              {speakingSeat === "moderator" ? <SpeakingWave color={accent} /> : null}
              {paused ? (
                <span style={{ color: accent, fontWeight: 600 }}>已停留查看</span>
              ) : queueLength > 1 ? (
                <span className="mono">余 {queueLength - 1} 幕</span>
              ) : (
                <span>主持人开牌播报</span>
              )}
            </span>

            <div className="row" style={{ gap: 6 }}>
              <button
                type="button"
                onClick={onTogglePause}
                style={{
                  border: `1px solid ${paused ? accent : "var(--line)"}`,
                  background: paused ? TB_COLORS.clayBg : "transparent",
                  color: paused ? accent : "var(--tx-2)",
                  borderRadius: 999,
                  padding: "2px 9px",
                  fontSize: 11,
                  fontWeight: paused ? 600 : 500,
                  cursor: "pointer",
                }}
              >
                {paused ? "继续" : "停留"}
              </button>
              {queueLength > 1 && (
                <button
                  type="button"
                  onClick={onSkipAll}
                  style={{
                    border: "1px solid var(--line)",
                    background: "transparent",
                    color: "var(--tx-2)",
                    borderRadius: 999,
                    padding: "2px 9px",
                    fontSize: 11,
                    cursor: "pointer",
                  }}
                >
                  全部跳过
                </button>
              )}
              <button
                type="button"
                onClick={onSkip}
                style={{
                  border: "1px solid var(--line-2)",
                  background: "var(--bg-0)",
                  color: "var(--tx-0)",
                  borderRadius: 999,
                  padding: "2px 11px",
                  fontSize: 11.5,
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                跳过
              </button>
            </div>
          </div>
        </div>
      </motion.div>
    </motion.div>
  );
}

/* ───────────── 2-Phase 3D Flipping Pair Cards inside Curtain ───────────── */
function RevealPairCardRow({
  pair,
  seats,
  flipped,
  god,
  compact,
}: {
  pair: RevealPair;
  seats: SeatInfo[];
  flipped: boolean;
  god: boolean;
  compact: boolean;
}) {
  const sA = seats.find((x) => x.seat_id === pair.seat_a);
  const sB = seats.find((x) => x.seat_id === pair.seat_b);

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "minmax(0, 1fr) 54px minmax(0, 1fr)",
        gap: compact ? 6 : 10,
        alignItems: "center",
        padding: compact ? "6px 8px" : "4px 2px",
        borderRadius: compact ? 12 : 0,
        background: compact ? "var(--bg-0)" : "transparent",
        border: compact ? "1px solid var(--line)" : "none",
      }}
    >
      <FlippingChoiceCard
        seat={sA}
        seatId={pair.seat_a}
        choice={pair.fogged ? "fogged" : pair.effective_a}
        intended={god ? pair.intended_a : undefined}
        delta={pair.delta_a}
        doubled={pair.double_a}
        insured={pair.insurance_a}
        noisy={pair.noise_a}
        flipped={flipped}
        compact={compact}
      />

      {/* Center VS & Multiplier Column */}
      <div className="col" style={{ alignItems: "center", gap: 4 }}>
        <span className="serif muted" style={{ fontSize: 11, fontWeight: 600 }}>
          VS
        </span>
        {!pair.fogged && (pair.multiplier ?? 1) > 1 ? (
          <motion.span
            initial={{ scale: 0.7, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            transition={spring.bouncy}
            className="row mono"
            style={{
              gap: 3,
              padding: "2px 7px",
              borderRadius: 999,
              background: TB_COLORS.amberBg,
              border: `1px solid ${TB_COLORS.amberBorder}`,
              color: TB_COLORS.amber,
              fontSize: 11,
              fontWeight: 700,
            }}
          >
            <DoubleChipGlyph size={11} />×{pair.multiplier}
          </motion.span>
        ) : (
          <BalanceScaleGlyph size={15} color="#9C9A92" />
        )}
      </div>

      <FlippingChoiceCard
        seat={sB}
        seatId={pair.seat_b}
        choice={pair.fogged ? "fogged" : pair.effective_b}
        intended={god ? pair.intended_b : undefined}
        delta={pair.delta_b}
        doubled={pair.double_b}
        insured={pair.insurance_b}
        noisy={pair.noise_b}
        flipped={flipped}
        compact={compact}
      />
    </div>
  );
}

function FlippingChoiceCard({
  seat,
  seatId,
  choice,
  intended,
  delta,
  doubled,
  insured,
  noisy,
  flipped,
  compact,
}: {
  seat?: SeatInfo;
  seatId: string;
  choice: string;
  intended?: string;
  delta: number | null;
  doubled: boolean;
  insured?: boolean;
  noisy?: boolean;
  flipped: boolean;
  compact: boolean;
}) {
  const isTrust = choice === "trust";
  const isBetray = choice === "betray";
  const isCounter = choice === "counter";
  const accent = isTrust
    ? TB_COLORS.trust
    : isBetray
      ? TB_COLORS.betray
      : isCounter
        ? TB_COLORS.info
        : "#6B6A64";
  const faceBg = isTrust
    ? TB_COLORS.trustBg
    : isBetray
      ? TB_COLORS.betrayBg
      : isCounter
        ? TB_COLORS.infoBg
        : "var(--bg-1)";
  const faceBorder = isTrust
    ? TB_COLORS.trustBorder
    : isBetray
      ? TB_COLORS.betrayBorder
      : isCounter
        ? TB_COLORS.infoBorder
        : "var(--line-2)";
  const cardH = compact ? 86 : 114;

  return (
    <div className="col" style={{ gap: 5, alignItems: "center", minWidth: 0 }}>
      {/* Player Nameplate */}
      <div className="row" style={{ gap: 5, maxWidth: "100%" }}>
        <Avatar name={seat?.display_name ?? seatId} color={seat?.avatar_color ?? "#888"} size="sm" />
        <b className="ellipsis" style={{ fontSize: compact ? 11.5 : 12.5, color: "var(--tx-0)" }}>
          {seat?.display_name ?? seatId}
        </b>
      </div>

      {/* 3D Flip Container */}
      <div style={{ width: "100%", height: cardH, perspective: 900 }}>
        <motion.div
          animate={{ rotateY: flipped ? 180 : 0 }}
          transition={{ type: "spring", stiffness: 250, damping: 23, mass: 0.85 }}
          style={{
            width: "100%",
            height: "100%",
            position: "relative",
            transformStyle: "preserve-3d",
          }}
        >
          {/* Face-Down Card Back (0deg) */}
          <div
            style={{
              position: "absolute",
              inset: 0,
              backfaceVisibility: "hidden",
              borderRadius: 12,
              background: "#F0EEE6",
              border: `1.5px solid ${doubled ? TB_COLORS.amber : "#D4D0C4"}`,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              gap: 5,
            }}
          >
            <LockCardGlyph size={compact ? 18 : 22} color="#6B6A64" />
            <span className="serif muted" style={{ fontSize: 11.5, letterSpacing: "0.08em" }}>
              暗牌封存
            </span>
            {doubled && (
              <span
                className="row mono"
                style={{
                  gap: 3,
                  padding: "1px 6px",
                  borderRadius: 999,
                  background: TB_COLORS.amberBg,
                  border: `1px solid ${TB_COLORS.amberBorder}`,
                  color: TB_COLORS.amber,
                  fontSize: 10,
                  fontWeight: 700,
                }}
              >
                <DoubleChipGlyph size={10} /> 已押 ×2
              </span>
            )}
          </div>

          {/* Face-Up Revealed Card (180deg) */}
          <div
            style={{
              position: "absolute",
              inset: 0,
              backfaceVisibility: "hidden",
              transform: "rotateY(180deg)",
              borderRadius: 12,
              background: faceBg,
              border: `1.5px solid ${faceBorder}`,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              gap: compact ? 3 : 5,
              padding: "6px 8px",
            }}
          >
            {/* Top micro badges: Double / Noise / Insurance */}
            {(doubled || noisy || insured) && (
              <div className="row wrap" style={{ justifyContent: "center", gap: 4 }}>
                {doubled && (
                  <span
                    className="mono"
                    style={{
                      padding: "0 5px",
                      borderRadius: 4,
                      background: TB_COLORS.amberBg,
                      border: `1px solid ${TB_COLORS.amberBorder}`,
                      color: TB_COLORS.amber,
                      fontSize: 9.5,
                      fontWeight: 700,
                    }}
                  >
                    ×2
                  </span>
                )}
                {noisy && (
                  <span
                    className="row"
                    style={{
                      gap: 2,
                      padding: "0 5px",
                      borderRadius: 4,
                      background: TB_COLORS.noiseBg,
                      border: `1px solid ${TB_COLORS.noiseBorder}`,
                      color: TB_COLORS.noise,
                      fontSize: 9.5,
                      fontWeight: 700,
                    }}
                    title={
                      intended && intended !== choice
                        ? `原意 ${CHOICE_META[intended]?.zh ?? intended}，因信号噪声翻转为 ${CHOICE_META[choice]?.zh ?? choice}`
                        : "信号噪声触发行动翻转"
                    }
                  >
                    <SignalNoiseGlyph size={10} /> 噪声翻转
                  </span>
                )}
                {insured && (
                  <span
                    className="row"
                    style={{
                      gap: 2,
                      padding: "0 5px",
                      borderRadius: 4,
                      background: TB_COLORS.infoBg,
                      border: `1px solid ${TB_COLORS.infoBorder}`,
                      color: TB_COLORS.info,
                      fontSize: 9.5,
                      fontWeight: 600,
                    }}
                  >
                    <InsuranceGlyph size={10} /> 保险
                  </span>
                )}
              </div>
            )}

            {/* Main Choice Emblem + Serif Label */}
            <div className="row" style={{ gap: 6 }}>
              {isTrust ? (
                <TrustGlyph size={compact ? 18 : 22} color={accent} />
              ) : isBetray ? (
                <BetrayGlyph size={compact ? 18 : 22} color={accent} />
              ) : isCounter ? (
                <CounterGlyph size={compact ? 18 : 22} color={accent} />
              ) : (
                <LockCardGlyph size={compact ? 16 : 20} color={accent} />
              )}
              <span
                className="serif"
                style={{
                  fontSize: compact ? 16 : 20,
                  fontWeight: 700,
                  color: accent,
                  letterSpacing: "0.08em",
                }}
              >
                {isTrust ? "信任" : isBetray ? "背叛" : isCounter ? "反制" : "迷雾"}
              </span>
            </div>

            {/* Bold Delta Stamp */}
            <motion.span
              initial={false}
              animate={flipped ? { scale: [0.8, 1.08, 1], opacity: 1 } : { scale: 0.8, opacity: 0 }}
              transition={{ duration: 0.35, delay: 0.14 }}
              className="mono"
              style={{
                padding: "1px 9px",
                borderRadius: 999,
                background: "#FFFFFF",
                border: `1px solid ${
                  delta != null && delta > 0
                    ? TB_COLORS.trustBorder
                    : delta != null && delta < 0
                      ? TB_COLORS.betrayBorder
                      : "var(--line)"
                }`,
                color:
                  delta != null && delta > 0
                    ? TB_COLORS.trust
                    : delta != null && delta < 0
                      ? TB_COLORS.betray
                      : "var(--tx-2)",
                fontSize: compact ? 12 : 13.5,
                fontWeight: 700,
              }}
            >
              {delta == null ? "分差隐藏" : `${fmtDelta(delta)} 分`}
            </motion.span>
          </div>
        </motion.div>
      </div>
    </div>
  );
}

/* ───────────── Subtle Non-Blocking Speaker Shift Ribbon ───────────── */
function SpeakerRibbonBanner({
  ribbon,
  seatMap,
}: {
  ribbon: SpeakerRibbon;
  seatMap: Map<string, SeatInfo>;
}) {
  const s = ribbon.seatId ? seatMap.get(ribbon.seatId) : undefined;
  const accent =
    ribbon.tone === "betray"
      ? TB_COLORS.betray
      : ribbon.tone === "trust"
        ? TB_COLORS.trust
        : ribbon.tone === "amber"
          ? TB_COLORS.amber
          : ribbon.tone === "info"
            ? TB_COLORS.info
            : TB_COLORS.clay;

  return (
    <motion.div
      key={ribbon.id}
      initial={{ opacity: 0, y: -10 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -8 }}
      transition={spring.snappy}
      className="row"
      style={{
        position: "absolute",
        top: 12,
        left: "50%",
        translateX: "-50%",
        zIndex: 7,
        gap: 8,
        padding: "5px 13px 5px 8px",
        borderRadius: 999,
        background: "#FFFFFF",
        border: `1px solid ${accent}`,
        boxShadow: "var(--shadow-1)",
        whiteSpace: "nowrap",
        pointerEvents: "none",
      }}
    >
      {s ? (
        <Avatar name={s.display_name} color={s.avatar_color} size="sm" />
      ) : (
        <span style={{ width: 7, height: 7, borderRadius: "50%", background: accent, marginLeft: 2 }} />
      )}
      <span style={{ fontSize: 12, fontWeight: 600, color: "var(--tx-0)" }}>{ribbon.label}</span>
      {ribbon.detail && (
        <span className="muted" style={{ fontSize: 11.5 }}>
          · {ribbon.detail}
        </span>
      )}
    </motion.div>
  );
}

/* ───────────── Tier 1: Right-Zone Active Spotlight Hero ───────────── */
function ActiveSpotlightHero({
  view,
  seats,
  seatMap,
  god,
  reveal,
  over,
  focusSeat,
  onUnpin,
  presences,
  pending,
  progress,
  negotiations,
  thoughtByNegKey,
  thoughts,
  heroOsOpen,
  onToggleHeroOs,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
  god: boolean;
  reveal: boolean;
  over: boolean;
  focusSeat: string | null;
  onUnpin: () => void;
  presences: Record<string, Presence>;
  pending: StageProps["pendingActions"];
  progress: Record<string, SeatProgress>;
  negotiations: NegotiationItem[];
  thoughtByNegKey: Map<string, string>;
  thoughts: Thought[];
  heroOsOpen: boolean;
  onToggleHeroOs: () => void;
}) {
  const speakingSeat = useSpeakingSeat();
  const pb = view.public_board ?? {};
  const phase = String(view.phase_id ?? pb.phase_id ?? "");
  const round = Number(pb.round ?? view.round_no ?? 1) || 1;

  // 0. Manually Pinned Seat Spotlight
  if (focusSeat) {
    const s = seatMap.get(focusSeat);
    const score = getScore(view, focusSeat);
    const chips = getChipsLeft(view, focusSeat);
    const trustCnt = Number(pb.trust_counts?.[focusSeat] ?? 0);
    const betrayCnt = Number(pb.betray_counts?.[focusSeat] ?? 0);
    const counterCnt = Number(pb.counter_counts?.[focusSeat] ?? 0);
    const prog = progress[focusSeat];
    const lastNeg = [...negotiations].reverse().find((n) => n.seat_id === focusSeat);
    const lastThought = god ? [...thoughts].reverse().find((t) => t.seat_id === focusSeat) : undefined;

    return (
      <div className="col" style={{ gap: 9 }}>
        <div className="row between" style={{ gap: 8 }}>
          <div className="row" style={{ gap: 7, minWidth: 0 }}>
            <Avatar name={s?.display_name ?? focusSeat} color={s?.avatar_color ?? "#888"} size="sm" />
            <span className="mono muted" style={{ fontSize: 11.5, fontWeight: 700 }}>
              {seatNo(view, seats, focusSeat)}号
            </span>
            <b className="ellipsis" style={{ fontSize: 14 }}>
              {s?.display_name ?? focusSeat}
            </b>
            <span className={`pill ${score > 0 ? "live" : score < 0 ? "danger" : "info"}`} style={{ height: 20, fontSize: 11 }}>
              {score} 分
            </span>
          </div>
          <button
            type="button"
            onClick={onUnpin}
            style={{
              border: "1px solid var(--line-2)",
              background: "#FFFFFF",
              color: TB_COLORS.clayDeep,
              borderRadius: 999,
              padding: "2px 9px",
              fontSize: 11,
              fontWeight: 600,
              cursor: "pointer",
              flex: "none",
            }}
          >
            恢复跟拍
          </button>
        </div>

        <div className="row wrap muted mono" style={{ gap: 10, fontSize: 11.5 }}>
          <span>
            累计 <b style={{ color: TB_COLORS.trust }}>信任 {trustCnt}</b> ·{" "}
            <b style={{ color: TB_COLORS.betray }}>背叛 {betrayCnt}</b> ·{" "}
            <b style={{ color: TB_COLORS.info }}>反制 {counterCnt}</b>
          </span>
          <span>剩余 ×2 筹码：{chips} 枚</span>
        </div>

        {hasDraft(prog) ? (
          <LiveDraft seat={s} progress={prog} accent={s?.avatar_color} />
        ) : lastNeg ? (
          <div
            style={{
              padding: "9px 12px",
              borderRadius: 11,
              background: "#FFFFFF",
              border: "1px solid var(--line)",
            }}
          >
            <div className="row between muted" style={{ fontSize: 11, marginBottom: 4 }}>
              <span>第 {lastNeg.round} 轮谈判发言</span>
              <IntentPill intent={lastNeg.declared_intent} />
            </div>
            <div style={{ fontSize: 13.2, lineHeight: 1.65, color: "var(--tx-0)", whiteSpace: "pre-wrap" }}>
              {lastNeg.message}
            </div>
          </div>
        ) : (
          <div className="muted" style={{ fontSize: 12.5 }}>
            该席位尚无公开谈判记录。
          </div>
        )}

        {god && lastThought?.inner_thought && (
          <CollapsibleOS text={lastThought.inner_thought} open={heroOsOpen} onToggle={onToggleHeroOs} label="最新内心 OS" />
        )}
      </div>
    );
  }

  // 1. Game Over / Post-Game Editorial Outcome Banner
  if (over) {
    const winners: string[] = Array.isArray(pb.outcome?.winner_seats) ? pb.outcome.winner_seats : [];
    const ranked = [...seats].sort((a, b) => getScore(view, b.seat_id) - getScore(view, a.seat_id));

    return (
      <div className="col" style={{ gap: 9 }}>
        <div className="row between" style={{ gap: 8 }}>
          <div className="row" style={{ gap: 7 }}>
            <TrophyGlyph size={17} color={winners.length > 0 ? TB_COLORS.clay : TB_COLORS.betray} />
            <span className="serif" style={{ fontSize: 17, fontWeight: 600 }}>
              {winners.length === 0
                ? "平局收场"
                : winners.length === 1
                  ? `${seatShortName(seats, winners[0])} 胜出`
                  : `并列胜出（${winners.length}人）`}
            </span>
          </div>
          <span className="pill" style={{ height: 21, fontSize: 11 }}>
            {phase === "post_game_chat" ? "赛后茶话会中" : "已结算"}
          </span>
        </div>

        {pb.outcome?.reason && (
          <div className="dim" style={{ fontSize: 12.8, lineHeight: 1.55 }}>
            {pb.outcome.reason}
          </div>
        )}

        <div className="row wrap" style={{ gap: 6 }}>
          {ranked.map((s) => {
            const sc = getScore(view, s.seat_id);
            const win = winners.includes(s.seat_id);
            return (
              <div
                key={s.seat_id}
                className="row"
                style={{
                  gap: 5,
                  padding: "3px 9px 3px 4px",
                  borderRadius: 999,
                  background: win ? TB_COLORS.clayBg : "#FFFFFF",
                  border: `1px solid ${win ? TB_COLORS.clay : "var(--line)"}`,
                  fontSize: 11.5,
                }}
              >
                <Avatar name={s.display_name} color={s.avatar_color} size="sm" />
                <b>{s.display_name}</b>
                <span
                  className="mono"
                  style={{
                    fontWeight: 700,
                    color: sc > 0 ? TB_COLORS.trust : sc < 0 ? TB_COLORS.betray : "var(--tx-1)",
                  }}
                >
                  {sc}分
                </span>
                {win && <span style={{ color: TB_COLORS.clayDeep, fontWeight: 700 }}>胜</span>}
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  // 2. Simultaneous Choose Phase -> Crisp Lock-In Progress Matrix FIRST (never buried by long reasoning!)
  if (phase === "choose") {
    const activePairSeats = Array.isArray(pb.current_pairs)
      ? Array.from(new Set((pb.current_pairs as [string, string][]).flat()))
      : seats.map((s) => s.seat_id).filter((sid) => sid !== pb.bye_seat);
    const expectedSeats = activePairSeats.length > 0 ? activePairSeats : seats.map((s) => s.seat_id);
    const lockedCount = expectedSeats.filter(
      (sid) => Boolean(pending?.[sid]) || presences[sid]?.state === "submitted",
    ).length;
    const streamingSeats = expectedSeats.filter(
      (sid) => !pending?.[sid] && hasDraft(progress[sid]),
    );

    return (
      <div className="col" style={{ gap: 9 }}>
        {/* Header + Lock Counter */}
        <div className="row between" style={{ gap: 8 }}>
          <div className="row" style={{ gap: 6 }}>
            <LockCardGlyph size={15} color={TB_COLORS.amber} />
            <span className="serif" style={{ fontSize: 15.5, fontWeight: 600 }}>
              全员同步暗牌抉择
            </span>
          </div>
          <span
            className="mono"
            style={{
              padding: "2px 8px",
              borderRadius: 999,
              background: lockedCount === expectedSeats.length ? TB_COLORS.trustBg : TB_COLORS.amberBg,
              border: `1px solid ${lockedCount === expectedSeats.length ? TB_COLORS.trustBorder : TB_COLORS.amberBorder}`,
              color: lockedCount === expectedSeats.length ? TB_COLORS.trust : TB_COLORS.amber,
              fontSize: 11.5,
              fontWeight: 700,
            }}
          >
            已锁定 {lockedCount}/{expectedSeats.length}
          </span>
        </div>

        {/* Hairline Lock Progress Bar */}
        <div style={{ height: 4, borderRadius: 4, background: "var(--bg-1)", overflow: "hidden" }}>
          <motion.div
            style={{ height: "100%", borderRadius: 4, background: TB_COLORS.amber }}
            animate={{ width: `${Math.round((lockedCount / Math.max(1, expectedSeats.length)) * 100)}%` }}
            transition={spring.fluid}
          />
        </div>

        {/* Clean Per-Seat Lock Grid (God sees live pending choices crisply without scroll clutter!) */}
        <div
          style={{
            display: "grid",
            gridTemplateColumns: expectedSeats.length <= 2 ? "1fr 1fr" : "repeat(auto-fill, minmax(156px, 1fr))",
            gap: 6,
          }}
        >
          {expectedSeats.map((sid) => {
            const s = seatMap.get(sid);
            const act = pending?.[sid];
            const isLocked = Boolean(act) || presences[sid]?.state === "submitted";
            const isThinking = !isLocked && (presences[sid]?.state === "thinking" || hasDraft(progress[sid]));
            const godChoice =
              god && reveal && act?.action_type === "commit_choice" ? String(act.payload?.choice ?? "") : null;
            const godDouble =
              god && reveal && act?.action_type === "commit_choice" ? Boolean(act.payload?.use_double_stake) : false;

            return (
              <div
                key={sid}
                className="row between"
                style={{
                  gap: 6,
                  padding: "7px 9px",
                  borderRadius: 10,
                  background: "#FFFFFF",
                  border: `1px solid ${
                    godChoice
                      ? CHOICE_META[godChoice]?.border ?? "var(--line-2)"
                      : isLocked
                        ? "var(--line-2)"
                        : "var(--line)"
                  }`,
                }}
              >
                <div className="row" style={{ gap: 6, minWidth: 0 }}>
                  <Avatar name={s?.display_name ?? sid} color={s?.avatar_color ?? "#888"} size="sm" />
                  <b className="ellipsis" style={{ fontSize: 12 }}>
                    {s?.display_name ?? sid}
                  </b>
                </div>

                {godChoice ? (
                  <span
                    className="row"
                    style={{
                      gap: 3,
                      padding: "1px 7px",
                      borderRadius: 6,
                      background: CHOICE_META[godChoice]?.bg ?? "var(--bg-1)",
                      color: CHOICE_META[godChoice]?.color ?? "var(--tx-1)",
                      fontSize: 11,
                      fontWeight: 700,
                      flex: "none",
                    }}
                  >
                    {godChoice === "trust" ? (
                      <TrustGlyph size={11} />
                    ) : godChoice === "counter" ? (
                      <CounterGlyph size={11} />
                    ) : (
                      <BetrayGlyph size={11} />
                    )}
                    <span>{CHOICE_META[godChoice]?.zh ?? godChoice}</span>
                    {godDouble && <span style={{ color: TB_COLORS.amber }}>×2</span>}
                  </span>
                ) : isLocked ? (
                  <span className="row muted" style={{ gap: 3, fontSize: 11, fontWeight: 600, flex: "none" }}>
                    <LockCardGlyph size={11} /> 已锁
                  </span>
                ) : isThinking ? (
                  <span className="row" style={{ gap: 4, fontSize: 11, color: TB_COLORS.amber, flex: "none" }}>
                    <i className="dot pulse" /> 思考中
                  </span>
                ) : (
                  <span className="muted" style={{ fontSize: 11, flex: "none" }}>
                    等待中
                  </span>
                )}
              </div>
            );
          })}
        </div>

        {/* Compact LiveDraft below the lock status so thinking stream stays readable without burying locks */}
        {streamingSeats.length > 0 && (
          <div className="col" style={{ gap: 5 }}>
            <LiveDraft
              seat={seatMap.get(streamingSeats[0])}
              progress={progress[streamingSeats[0]]}
              compact
              accent={TB_COLORS.amber}
              label={`${seatShortName(seats, streamingSeats[0])} · 权衡暗牌中`}
            />
            {streamingSeats.length > 1 && (
              <div className="muted" style={{ fontSize: 11 }}>
                另有 {streamingSeats.length - 1} 位席位同步权衡中：
                {streamingSeats.slice(1).map((sid) => seatShortName(seats, sid)).join("、")}
              </div>
            )}
          </div>
        )}
      </div>
    );
  }

  // 3. Negotiate Phase (or Lobby): Active Speaker Streaming Draft OR Latest Negotiation Statement + Collapsible OS
  const curSpeaker: string | null = pb.current_speaker ?? null;
  const order: string[] = Array.isArray(pb.speaking_order) ? pb.speaking_order : [];
  const streamingSeats = seats
    .map((s) => s.seat_id)
    .filter((sid) => hasDraft(progress[sid]))
    .sort((a, b) => (a === curSpeaker ? -1 : b === curSpeaker ? 1 : 0));

  const latestRoundNeg =
    [...negotiations].reverse().find((n) => n.round === round) ??
    negotiations[negotiations.length - 1] ??
    null;
  const featuredOs = latestRoundNeg ? thoughtByNegKey.get(latestRoundNeg.key) : undefined;
  const activeSeat = curSpeaker ? seatMap.get(curSpeaker) : undefined;

  return (
    <div className="col" style={{ gap: 9 }}>
      {/* Header + Compact Speaking Order */}
      <div className="row between wrap" style={{ gap: 8 }}>
        <div className="row" style={{ gap: 6 }}>
          <NegotiateGlyph size={15} color={TB_COLORS.clay} />
          <span className="serif" style={{ fontSize: 15.5, fontWeight: 600 }}>
            {curSpeaker ? `${fmtSeat(view, seats, curSpeaker)}` : `第 ${round || 1} 轮 · 公开谈判`}
          </span>
          {curSpeaker && presences[curSpeaker]?.state === "thinking" && (
            <span className="pill warn" style={{ height: 19, fontSize: 10.5 }}>
              <i className="dot pulse" /> 构思中
            </span>
          )}
          {curSpeaker && speakingSeat === curSpeaker && <SpeakingWave color={activeSeat?.avatar_color} />}
        </div>

        {order.length > 0 && (
          <div className="row wrap" style={{ gap: 3 }}>
            {order.map((sid, idx) => {
              const isCur = sid === curSpeaker;
              const isPast = curSpeaker ? order.indexOf(curSpeaker) > idx : false;
              return (
                <span
                  key={`${sid}-${idx}`}
                  title={fmtSeat(view, seats, sid)}
                  className="mono"
                  style={{
                    minWidth: 21,
                    height: 19,
                    padding: "0 5px",
                    borderRadius: 999,
                    display: "inline-grid",
                    placeItems: "center",
                    fontSize: 10.5,
                    fontWeight: isCur ? 700 : 500,
                    background: isCur ? "var(--ink)" : "#FFFFFF",
                    color: isCur ? "var(--on-ink)" : isPast ? "var(--tx-3)" : "var(--tx-1)",
                    border: `1px solid ${isCur ? "var(--ink)" : "var(--line)"}`,
                  }}
                >
                  {seatNo(view, seats, sid)}
                </span>
              );
            })}
          </div>
        )}
      </div>

      {/* Primary Hero Content: Streaming LiveDraft OR Latest Negotiation Statement */}
      {streamingSeats.length > 0 ? (
        <LiveDraft
          seat={seatMap.get(streamingSeats[0])}
          progress={progress[streamingSeats[0]]}
          accent={streamingSeats[0] === curSpeaker ? TB_COLORS.clay : undefined}
          label={
            streamingSeats[0] === curSpeaker
              ? `${seatShortName(seats, streamingSeats[0])} · 正在组织谈判发言`
              : undefined
          }
        />
      ) : latestRoundNeg ? (
        <div
          style={{
            padding: "10px 13px",
            borderRadius: 12,
            background: "#FFFFFF",
            border: "1px solid var(--line)",
          }}
        >
          <div className="row between" style={{ gap: 6, marginBottom: 5, fontSize: 12 }}>
            <div className="row" style={{ gap: 6, minWidth: 0 }}>
              <Avatar
                name={seatMap.get(latestRoundNeg.seat_id)?.display_name ?? latestRoundNeg.seat_id}
                color={seatMap.get(latestRoundNeg.seat_id)?.avatar_color ?? "#888"}
                size="sm"
              />
              <b className="ellipsis">{seatShortName(seats, latestRoundNeg.seat_id)}</b>
              {latestRoundNeg.opponent_id && (
                <span className="muted ellipsis" style={{ fontSize: 11 }}>
                  → {seatShortName(seats, latestRoundNeg.opponent_id)}
                </span>
              )}
            </div>
            <IntentPill intent={latestRoundNeg.declared_intent} />
          </div>

          <div style={{ fontSize: 13.8, lineHeight: 1.68, color: "var(--tx-0)", whiteSpace: "pre-wrap" }}>
            {latestRoundNeg.message}
          </div>

          {god && featuredOs && (
            <CollapsibleOS text={featuredOs} open={heroOsOpen} onToggle={onToggleHeroOs} />
          )}
        </div>
      ) : (
        <div className="muted" style={{ fontSize: 12.8 }}>
          {curSpeaker
            ? `等待 ${fmtSeat(view, seats, curSpeaker)} 展开公开谈判…`
            : "等待双方入场开始谈判与暗牌对决…"}
        </div>
      )}
    </div>
  );
}

/* ───────────── Tab 1: 本轮交锋 (Negotiations + Seat Private Notices) ───────────── */
function NegotiationStream({
  view,
  seats,
  seatMap,
  god,
  showOS,
  negotiations,
  thoughtByKey,
  roundFilter,
  focusSeat,
  privateState,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
  god: boolean;
  showOS: boolean;
  negotiations: NegotiationItem[];
  thoughtByKey: Map<string, string>;
  roundFilter: "current" | "all";
  focusSeat: string | null;
  privateState: Record<string, any>;
}) {
  const speaking = useSpeakingSeat();
  const pb = view.public_board ?? {};
  const curRound = Number(pb.round ?? view.round_no ?? 1) || 1;

  const list = useMemo(() => {
    let items = negotiations;
    if (roundFilter === "current") {
      items = items.filter((n) => n.round === curRound);
    }
    if (focusSeat) {
      items = items.filter((n) => n.seat_id === focusSeat);
    }
    return [...items].reverse();
  }, [negotiations, roundFilter, curRound, focusSeat]);

  const noiseNotices: any[] = !god && Array.isArray(privateState?.noise_notices) ? privateState.noise_notices : [];
  const leakedHints: any[] = !god && Array.isArray(privateState?.leaked_hints) ? privateState.leaked_hints : [];

  return (
    <div className="col" style={{ gap: 8 }}>
      {/* Seat-Private Noise Notices or Leaked Hints (never shown to other seats) */}
      {(noiseNotices.length > 0 || leakedHints.length > 0) && (
        <div className="col" style={{ gap: 5, marginBottom: 4 }}>
          {noiseNotices.slice(-2).map((n, i) => (
            <div
              key={`nn-${i}`}
              className="row"
              style={{
                gap: 7,
                padding: "6px 10px",
                borderRadius: 9,
                background: TB_COLORS.noiseBg,
                border: `1px solid ${TB_COLORS.noiseBorder}`,
                fontSize: 12,
                color: TB_COLORS.noise,
              }}
            >
              <SignalNoiseGlyph size={14} />
              <span>
                {typeof n === "string"
                  ? n
                  : n.text ?? n.message ?? `第 ${n.round ?? "?"} 轮遭遇信号噪声：你的操作发生了翻转。`}
              </span>
            </div>
          ))}
          {leakedHints.slice(-2).map((h, i) => (
            <div
              key={`lh-${i}`}
              style={{
                padding: "6px 10px",
                borderRadius: 9,
                background: TB_COLORS.amberBg,
                border: `1px solid ${TB_COLORS.amberBorder}`,
                fontSize: 12,
                color: TB_COLORS.amber,
              }}
            >
              <b>密报提示：</b>
              {typeof h === "string" ? h : h.hint_text ?? h.message ?? h.hint ?? JSON.stringify(h)}
            </div>
          ))}
        </div>
      )}

      {list.length === 0 ? (
        <div className="muted" style={{ fontSize: 12.8, padding: "14px 2px", textAlign: "center" }}>
          {pb.enable_negotiation === false
            ? "本局关闭了公开谈判阶段，直接进行同步暗牌抉择。"
            : focusSeat
              ? `${fmtSeat(view, seats, focusSeat)} 在当前筛选下暂无谈判发言`
              : "等待本轮谈判发言…"}
        </div>
      ) : (
        <div className="col" style={{ gap: 0 }}>
          {list.map((item, i) => {
            const s = seatMap.get(item.seat_id);
            const inner = thoughtByKey.get(item.key);
            return (
              <div
                key={item.key}
                style={{
                  padding: "9px 2px",
                  borderBottom: i === list.length - 1 ? "none" : "1px solid var(--line)",
                }}
              >
                <div className="row between" style={{ gap: 6, marginBottom: 4, fontSize: 12 }}>
                  <div className="row" style={{ gap: 6, minWidth: 0 }}>
                    <Avatar name={s?.display_name ?? item.seat_id} color={s?.avatar_color ?? "#888"} size="sm" />
                    <b className="ellipsis" style={{ color: "var(--tx-0)" }}>
                      {seatShortName(seats, item.seat_id)}
                    </b>
                    {item.opponent_id && (
                      <span className="muted ellipsis" style={{ fontSize: 11 }}>
                        对 {seatShortName(seats, item.opponent_id)}
                      </span>
                    )}
                    {speaking === item.seat_id && i === 0 && <SpeakingWave color={s?.avatar_color} />}
                  </div>

                  <div className="row" style={{ gap: 5, flex: "none" }}>
                    <IntentPill intent={item.declared_intent} />
                    <span className="mono muted" style={{ fontSize: 10.5 }}>
                      R{item.round}
                    </span>
                  </div>
                </div>

                <div
                  style={{
                    paddingLeft: 30,
                    fontSize: 13.3,
                    lineHeight: 1.65,
                    color: "var(--tx-0)",
                    whiteSpace: "pre-wrap",
                  }}
                >
                  {item.message}
                </div>

                {god && showOS && inner && (
                  <div
                    style={{
                      marginLeft: 30,
                      marginTop: 6,
                      padding: "5px 9px",
                      borderLeft: `2px solid ${TB_COLORS.clay}`,
                      background: "var(--bg-0)",
                      borderRadius: "0 7px 7px 0",
                      fontSize: 12,
                      lineHeight: 1.55,
                      color: "var(--tx-1)",
                      whiteSpace: "pre-wrap",
                    }}
                  >
                    <span className="serif" style={{ color: TB_COLORS.clayDeep, fontWeight: 600, marginRight: 6 }}>
                      内心 OS
                    </span>
                    {inner}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

/* ───────────── Tab 2: 历史开牌 (Full Round-by-Round Audit + Hypocrisy & Noise Diffs) ───────────── */
function RevealHistoryLedger({
  view,
  seats,
  seatMap,
  god,
  focusSeat,
  intentByRoundSeat,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
  god: boolean;
  focusSeat: string | null;
  intentByRoundSeat: Map<string, string>;
}) {
  const pb = view.public_board ?? {};
  const ps = view.private_state ?? {};
  const pubHist: any[] = Array.isArray(pb.round_history) ? pb.round_history : [];
  const trueHist: any[] = god && Array.isArray(ps.true_round_history) ? ps.true_round_history : [];

  const rounds = useMemo(() => {
    return [...pubHist]
      .reverse()
      .map((rh, i) => {
        const rNo = Number(rh?.round ?? pubHist.length - i);
        const tr = trueHist.find((x) => Number(x?.round) === rNo);
        const rawPairs: any[] = Array.isArray(rh?.pairs) ? rh.pairs : [];
        const trPairs: any[] = Array.isArray(tr?.pairs) ? tr.pairs : [];

        const pairs = rawPairs
          .map((pr, pIdx) => {
            const tp = trPairs.find((x) => x.seat_a === pr.seat_a && x.seat_b === pr.seat_b) ?? trPairs[pIdx];
            const fogged = Boolean(pr.fogged) && !tp;
            const srcDeltaA = tp?.delta_a ?? pr.delta_a;
            const srcDeltaB = tp?.delta_b ?? pr.delta_b;
            const srcMult = tp?.multiplier ?? pr.multiplier;
            return {
              seat_a: String(pr.seat_a ?? ""),
              seat_b: String(pr.seat_b ?? ""),
              effective_a: String(tp?.effective_a ?? pr.effective_a ?? "?"),
              effective_b: String(tp?.effective_b ?? pr.effective_b ?? "?"),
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
              noise_a: Boolean(tp?.noise_a ?? pr.noise_a),
              noise_b: Boolean(tp?.noise_b ?? pr.noise_b),
            };
          })
          .filter((pr) => !focusSeat || pr.seat_a === focusSeat || pr.seat_b === focusSeat);

        return {
          round: rNo,
          pairs,
          bye_seat: rh?.bye_seat ?? null,
          bye_delta: Number(rh?.bye_delta ?? 0),
        };
      })
      .filter((r) => r.pairs.length > 0 || (r.bye_seat && (!focusSeat || r.bye_seat === focusSeat)));
  }, [pubHist, trueHist, focusSeat]);

  if (rounds.length === 0) {
    return (
      <div className="muted" style={{ fontSize: 12.8, padding: "14px 2px", textAlign: "center" }}>
        尚未产生开牌记录，完成首轮暗牌后将在此沉淀完整对局账本。
      </div>
    );
  }

  return (
    <div className="col" style={{ gap: 9 }}>
      {rounds.map((r) => (
        <div
          key={r.round}
          style={{
            borderRadius: 12,
            background: "var(--bg-0)",
            border: "1px solid var(--line)",
            padding: "9px 11px",
          }}
        >
          <div className="row between" style={{ marginBottom: 7, fontSize: 11.5 }}>
            <span className="serif" style={{ fontWeight: 600, color: "var(--tx-0)" }}>
              第 {r.round} 轮开牌账本
            </span>
            {r.bye_seat && (
              <span className="mono muted" style={{ fontSize: 11 }}>
                轮空：{seatShortName(seats, r.bye_seat)} ({fmtDelta(r.bye_delta)})
              </span>
            )}
          </div>

          <div className="col" style={{ gap: 6 }}>
            {r.pairs.map((pr, idx) => {
              const renderSide = (
                sid: string,
                eff: string,
                intended: string | undefined,
                delta: number | null,
                doubled: boolean,
                insured: boolean,
                noisy: boolean,
              ) => {
                const s = seatMap.get(sid);
                const declared = intentByRoundSeat.get(`${r.round}|${sid}`);
                const actualForCheck = intended ?? (pr.fogged ? undefined : eff);
                const lied =
                  declared &&
                  declared !== "undecided" &&
                  actualForCheck &&
                  (actualForCheck === "trust" || actualForCheck === "betray" || actualForCheck === "counter") &&
                  declared !== actualForCheck;

                const isTrust = !pr.fogged && eff === "trust";
                const isBetray = !pr.fogged && eff === "betray";
                const isCounter = !pr.fogged && eff === "counter";

                return (
                  <div className="row between" style={{ gap: 6, fontSize: 12 }}>
                    <div className="row wrap" style={{ gap: 5, minWidth: 0 }}>
                      <Avatar name={s?.display_name ?? sid} color={s?.avatar_color ?? "#888"} size="sm" />
                      <b className="ellipsis" style={{ maxWidth: 92 }}>
                        {seatShortName(seats, sid)}
                      </b>

                      <span
                        className="row"
                        style={{
                          gap: 3,
                          padding: "1px 6px",
                          borderRadius: 6,
                          background: isTrust
                            ? TB_COLORS.trustBg
                            : isBetray
                              ? TB_COLORS.betrayBg
                              : isCounter
                                ? TB_COLORS.infoBg
                                : "var(--bg-1)",
                          border: `1px solid ${
                            isTrust
                              ? TB_COLORS.trustBorder
                              : isBetray
                                ? TB_COLORS.betrayBorder
                                : isCounter
                                  ? TB_COLORS.infoBorder
                                  : "var(--line-2)"
                          }`,
                          color: isTrust
                            ? TB_COLORS.trust
                            : isBetray
                              ? TB_COLORS.betray
                              : isCounter
                                ? TB_COLORS.info
                                : "var(--tx-2)",
                          fontSize: 11,
                          fontWeight: 700,
                        }}
                      >
                        {isTrust ? (
                          <TrustGlyph size={11} />
                        ) : isBetray ? (
                          <BetrayGlyph size={11} />
                        ) : isCounter ? (
                          <CounterGlyph size={11} />
                        ) : null}
                        <span>{pr.fogged ? "迷雾" : CHOICE_META[eff]?.zh ?? eff}</span>
                      </span>

                      {doubled && (
                        <span
                          className="mono"
                          style={{
                            padding: "0 5px",
                            borderRadius: 5,
                            background: TB_COLORS.amberBg,
                            border: `1px solid ${TB_COLORS.amberBorder}`,
                            color: TB_COLORS.amber,
                            fontSize: 10,
                            fontWeight: 700,
                          }}
                        >
                          ×2
                        </span>
                      )}

                      {noisy && (
                        <span
                          className="row"
                          style={{
                            gap: 2,
                            padding: "0 5px",
                            borderRadius: 5,
                            background: TB_COLORS.noiseBg,
                            color: TB_COLORS.noise,
                            fontSize: 10,
                            fontWeight: 600,
                          }}
                          title={
                            intended
                              ? `原意「${CHOICE_META[intended]?.zh ?? intended}」→ 噪声翻转为「${CHOICE_META[eff]?.zh ?? eff}」`
                              : "遭遇信号噪声翻转"
                          }
                        >
                          <SignalNoiseGlyph size={10} />
                          {intended ? `原${CHOICE_META[intended]?.short ?? intended}→噪` : "噪声"}
                        </span>
                      )}

                      {insured && (
                        <span
                          style={{
                            padding: "0 5px",
                            borderRadius: 5,
                            background: TB_COLORS.infoBg,
                            color: TB_COLORS.info,
                            fontSize: 10,
                            fontWeight: 600,
                          }}
                        >
                          保险
                        </span>
                      )}

                      {lied && (
                        <span
                          style={{
                            padding: "0 5px",
                            borderRadius: 5,
                            background: TB_COLORS.betrayBg,
                            border: `1px solid ${TB_COLORS.betrayBorder}`,
                            color: TB_COLORS.betray,
                            fontSize: 10,
                            fontWeight: 700,
                          }}
                          title={`谈判时「${INTENT_ZH[declared] ?? declared}」，实际落子「${CHOICE_META[actualForCheck]?.zh ?? actualForCheck}」`}
                        >
                          言行背离
                        </span>
                      )}
                    </div>

                    <span
                      className="mono"
                      style={{
                        fontWeight: 700,
                        fontSize: 12.5,
                        color:
                          delta != null && delta > 0
                            ? TB_COLORS.trust
                            : delta != null && delta < 0
                              ? TB_COLORS.betray
                              : "var(--tx-2)",
                        flex: "none",
                      }}
                    >
                      {delta == null ? "暗箱" : fmtDelta(delta)}
                    </span>
                  </div>
                );
              };

              return (
                <div
                  key={idx}
                  className="col"
                  style={{
                    gap: 5,
                    padding: "7px 9px",
                    borderRadius: 9,
                    background: "#FFFFFF",
                    border: `1px solid ${!pr.fogged && (pr.multiplier ?? 1) > 1 ? TB_COLORS.amberBorder : "var(--line)"}`,
                  }}
                >
                  {!pr.fogged && (pr.multiplier ?? 1) > 1 && (
                    <div className="row" style={{ gap: 4, fontSize: 10.5, color: TB_COLORS.amber, fontWeight: 700 }}>
                      <DoubleChipGlyph size={11} /> 本桌倍率 ×{pr.multiplier}
                    </div>
                  )}
                  {renderSide(
                    pr.seat_a,
                    pr.effective_a,
                    pr.intended_a,
                    pr.delta_a,
                    pr.double_a,
                    pr.insurance_a,
                    pr.noise_a,
                  )}
                  <div style={{ height: 1, background: "var(--line)" }} />
                  {renderSide(
                    pr.seat_b,
                    pr.effective_b,
                    pr.intended_b,
                    pr.delta_b,
                    pr.double_b,
                    pr.insurance_b,
                    pr.noise_b,
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

/* ───────────── Tab 3 (Post-Game): After-Party Banter Grid ───────────── */
function AfterPartyGrid({
  view,
  seats,
  comments,
  pending,
  presences,
  progress,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  comments: any[];
  pending: StageProps["pendingActions"];
  presences: Record<string, Presence>;
  progress: Record<string, SeatProgress>;
}) {
  const pb = view.public_board ?? {};
  const winners: string[] = Array.isArray(pb.outcome?.winner_seats) ? pb.outcome.winner_seats : [];
  const speaking = useSpeakingSeat();
  const writing = view.phase_id === "post_game_chat";

  return (
    <Cascade style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(210px, 1fr))", gap: 10 }}>
      {seats.map((s) => {
        const c = comments.find((x) => x.seat_id === s.seat_id);
        const sc = typeof c?.score === "number" ? c.score : getScore(view, s.seat_id);
        const win = winners.includes(s.seat_id);
        const planned =
          pending?.[s.seat_id]?.action_type === "post_game_comment"
            ? String(pending[s.seat_id]?.payload?.comment ?? "")
            : "";
        const prog = progress[s.seat_id];
        const busy = ["thinking", "waiting_action"].includes(presences[s.seat_id]?.state ?? "");

        return (
          <CascadeItem key={s.seat_id}>
            <div
              style={{
                height: "100%",
                borderRadius: 12,
                border: "1px solid var(--line)",
                borderLeft: `3px solid ${win ? TB_COLORS.clay : s.avatar_color}`,
                padding: "10px 12px",
                background: win ? TB_COLORS.clayBg : "var(--bg-0)",
              }}
            >
              <div className="row" style={{ gap: 6, marginBottom: 7 }}>
                <Avatar name={s.display_name} color={s.avatar_color} size="sm" />
                <b className="ellipsis" style={{ fontSize: 12.5 }}>
                  {s.display_name}
                </b>
                <span
                  className="mono"
                  style={{
                    fontSize: 11.5,
                    fontWeight: 700,
                    color: sc > 0 ? TB_COLORS.trust : sc < 0 ? TB_COLORS.betray : "var(--tx-1)",
                  }}
                >
                  {sc}分
                </span>
                <span className="grow" />
                {speaking === s.seat_id && <SpeakingWave color={s.avatar_color} />}
                {win && <span style={{ fontSize: 11, color: TB_COLORS.clayDeep, fontWeight: 700 }}>胜</span>}
              </div>

              {c ? (
                <div style={{ fontSize: 13, lineHeight: 1.62, color: "var(--tx-0)" }}>「{c.comment}」</div>
              ) : planned ? (
                <div style={{ fontSize: 12.5, lineHeight: 1.58, color: "var(--tx-2)" }}>{planned}</div>
              ) : prog && hasDraft(prog) ? (
                <LiveDraft seat={s} progress={prog} compact label="正在写感言" />
              ) : writing && busy ? (
                <div className="muted row" style={{ gap: 6, fontSize: 12 }}>
                  <i className="dot pulse" style={{ color: TB_COLORS.clay }} />
                  正在复盘构思…
                </div>
              ) : (
                <div className="muted" style={{ fontSize: 12 }}>
                  {writing ? "等待发言" : "未留感言"}
                </div>
              )}
            </div>
          </CascadeItem>
        );
      })}
    </Cascade>
  );
}

/* ───────────── Shared Micro Components ───────────── */
function IntentPill({ intent }: { intent: string }) {
  const m = CHOICE_META[intent];
  const label = INTENT_ZH[intent] ?? m?.zh ?? intent;
  return (
    <span
      className="row"
      style={{
        gap: 3,
        padding: "1px 7px",
        borderRadius: 6,
        background: m?.bg ?? "var(--bg-1)",
        border: `1px solid ${m?.border ?? "var(--line)"}`,
        color: m?.color ?? "var(--tx-1)",
        fontSize: 10.5,
        fontWeight: 600,
        whiteSpace: "nowrap",
      }}
    >
      {intent === "trust" ? (
        <TrustGlyph size={11} color={m.color} />
      ) : intent === "betray" ? (
        <BetrayGlyph size={11} color={m.color} />
      ) : intent === "counter" ? (
        <CounterGlyph size={11} color={m.color} />
      ) : null}
      <span>{label}</span>
    </span>
  );
}

function CollapsibleOS({
  text,
  open,
  onToggle,
  label = "内心 OS",
}: {
  text: string;
  open: boolean;
  onToggle: () => void;
  label?: string;
}) {
  return (
    <div style={{ marginTop: 8 }}>
      <button
        type="button"
        onClick={onToggle}
        style={{
          border: 0,
          background: "transparent",
          padding: 0,
          cursor: "pointer",
          fontSize: 11.5,
          fontWeight: 600,
          color: TB_COLORS.clayDeep,
          display: "inline-flex",
          alignItems: "center",
          gap: 5,
        }}
      >
        <span className="serif">{label}</span>
        <span className="muted" style={{ fontWeight: 400 }}>
          {open ? "收起" : "展开"}
        </span>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={spring.fluid}
            style={{ overflow: "hidden" }}
          >
            <div
              style={{
                marginTop: 5,
                padding: "6px 10px",
                borderLeft: `2px solid ${TB_COLORS.clay}`,
                background: "var(--bg-1)",
                borderRadius: "0 8px 8px 0",
                fontSize: 12.2,
                lineHeight: 1.6,
                color: "var(--tx-1)",
                whiteSpace: "pre-wrap",
              }}
            >
              {text}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function TabPill({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        border: 0,
        borderRadius: 999,
        padding: "4px 10px",
        fontSize: 11.5,
        fontWeight: active ? 600 : 500,
        cursor: "pointer",
        background: active ? "var(--ink)" : "transparent",
        color: active ? "var(--on-ink)" : "var(--tx-1)",
        transition: "background-color 0.15s ease, color 0.15s ease",
        whiteSpace: "nowrap",
      }}
    >
      {children}
    </button>
  );
}
