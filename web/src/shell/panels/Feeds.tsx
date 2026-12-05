import { AnimatePresence, motion } from "motion/react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { SeatProgress } from "../api/matchFeed";
import type { DomainEvent, GameManifest, MentalModel, SeatInfo, Thought, ViewProjection } from "../api/types";
import type { StagePlugin } from "../stage/registry";
import { LiveDraft, hasDraft } from "../ui/LiveDraft";
import { Legend, ScrubChart, type ChartSeries } from "../ui/ScrubChart";
import { Avatar } from "../ui/kit";
import { Chip, Odometer, Segmented, spring } from "../ui/motion";

/* ─────────────── inner-thought stream (god only) ─────────────── */
export function ThoughtStream({
  thoughts,
  seats,
  manifest,
  plugin,
  view,
  focus,
  onFocus,
  progress = {},
  hideLiveDraft = false,
}: {
  thoughts: Thought[];
  seats: SeatInfo[];
  manifest: GameManifest | null;
  plugin?: StagePlugin;
  view: ViewProjection | null;
  focus: string | null;
  onFocus?: (id: string | null) => void;
  progress?: Record<string, SeatProgress>;
  hideLiveDraft?: boolean;
}) {
  const [faction, setFaction] = useState<string | null>(null);
  const [seatF, setSeatF] = useState<string | null>(null);
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);
  const factionOf = (sid: string) => plugin?.seatFaction?.(view, sid);
  const canFaction = !!plugin?.seatFaction && seats.some((s) => factionOf(s.seat_id));
  const activeSeat = seatF ?? focus;

  const list = useMemo(() => {
    let l = thoughts;
    if (activeSeat) l = l.filter((t) => t.seat_id === activeSeat);
    if (faction) l = l.filter((t) => factionOf(t.seat_id) === faction);
    return l.slice(-120).reverse();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [thoughts, activeSeat, faction, view]);

  const activeDraftSeats = useMemo(() => {
    if (hideLiveDraft) return [];
    return seats.filter(
      (s) =>
        hasDraft(progress[s.seat_id]) &&
        (!activeSeat || activeSeat === s.seat_id) &&
        (!faction || factionOf(s.seat_id) === faction),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hideLiveDraft, seats, progress, activeSeat, faction, view]);

  return (
    <div className="col" style={{ gap: 10, height: "100%", minHeight: 0 }}>
      <div className="row wrap" style={{ gap: 6 }}>
        <Chip
          active={!faction && !activeSeat}
          layoutGroup="th-f"
          onClick={() => {
            setFaction(null);
            setSeatF(null);
            onFocus?.(null);
          }}
        >
          全部
        </Chip>
        {canFaction &&
          manifest?.factions.map((f) => (
            <Chip
              key={f.id}
              active={faction === f.id}
              layoutGroup="th-f"
              onClick={() => {
                setFaction(faction === f.id ? null : f.id);
                setSeatF(null);
                onFocus?.(null);
              }}
            >
              {f.label}
            </Chip>
          ))}
        <select
          className="select"
          style={{ width: 118, height: 30, padding: "0 26px 0 10px", borderRadius: 8, fontSize: 12 }}
          value={activeSeat ?? ""}
          onChange={(e) => {
            const v = e.target.value || null;
            setSeatF(v);
            setFaction(null);
            onFocus?.(v);
          }}
        >
          <option value="">全部座位</option>
          {seats.map((s) => (
            <option key={s.seat_id} value={s.seat_id}>
              {s.display_name}
            </option>
          ))}
        </select>
      </div>
      <div className="scroll col grow" style={{ gap: 8, paddingRight: 2 }}>
        <AnimatePresence initial={false}>
          {activeDraftSeats.map((s) => (
            <LiveDraft key={`draft-${s.seat_id}`} seat={s} progress={progress[s.seat_id]} compact />
          ))}
          {list.map((t) => {
            const s = seatMap.get(t.seat_id);
            const top = topSuspect(t.mental_model);
            const ts = top ? seatMap.get(top[0]) : undefined;
            return (
              <motion.div
                key={`${t.event_seq}-${t.seat_id}`}
                layout="position"
                initial={{ opacity: 0, y: -10 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0 }}
                transition={spring.cascade}
                style={{
                  borderRadius: 12,
                  padding: "10px 12px",
                  background: "var(--surface)",
                  border: "1px solid var(--line)",
                  borderLeft: `2.5px solid ${s?.avatar_color ?? "var(--line-2)"}`,
                }}
              >
                <div className="row between" style={{ gap: 8, marginBottom: 5 }}>
                  <div className="row" style={{ gap: 7, minWidth: 0 }}>
                    <Avatar name={s?.display_name ?? t.seat_id} color={s?.avatar_color ?? "#666"} size="sm" />
                    <b className="ellipsis" style={{ fontSize: 12.5, color: "var(--tx-0)" }}>
                      {s?.display_name ?? t.seat_id}
                    </b>
                  </div>
                  <span className="muted mono num" style={{ fontSize: 10.5, flex: "none" }}>
                    R{t.round_no} · #{t.event_seq}
                  </span>
                </div>
                <div style={{ fontSize: 13, lineHeight: 1.65, color: "var(--tx-1)" }}>{t.inner_thought}</div>
                <ReasoningTrace text={t.reasoning_text} />
                {top && ts && (
                  <div
                    className="row"
                    style={{
                      gap: 6,
                      marginTop: 8,
                      paddingTop: 6,
                      borderTop: "1px solid var(--line)",
                      fontSize: 11.5,
                    }}
                  >
                    <span className="muted">最怀疑</span>
                    <i className="dot" style={{ width: 6, height: 6, color: ts.avatar_color }} />
                    <span style={{ color: "var(--tx-0)", fontWeight: 500 }}>{ts.display_name}</span>
                    <span className="num mono" style={{ color: top[1] >= 70 ? "var(--danger)" : "var(--tx-2)" }}>
                      {Math.round(top[1])}%
                    </span>
                  </div>
                )}
              </motion.div>
            );
          })}
        </AnimatePresence>
        {!list.length && !activeDraftSeats.length && <div className="empty">还没有内心 OS</div>}
      </div>
    </div>
  );
}

function topSuspect(m?: MentalModel | null): [string, number] | null {
  const sm = m?.suspicion_map;
  if (!sm) return null;
  let best: [string, number] | null = null;
  for (const [k, v] of Object.entries(sm)) if (!best || v > best[1]) best = [k, v];
  return best;
}

function ReasoningTrace({ text }: { text?: string | null }) {
  const [open, setOpen] = useState(false);
  const clean = (text ?? "").trim();
  if (!clean) return null;
  return (
    <div style={{ marginTop: 6 }}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        style={{
          border: "1px solid var(--line)",
          background: "var(--bg-0)",
          color: "var(--tx-2)",
          borderRadius: 6,
          fontSize: 11,
          padding: "2px 8px",
          cursor: "pointer",
        }}
      >
        {open ? "▾ 收起思考过程" : `▸ 思考过程 (${clean.length}字)`}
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
              onWheel={(e) => e.stopPropagation()}
              className="scroll"
              style={{
                marginTop: 6,
                maxHeight: 220,
                overflowY: "auto",
                padding: "8px 10px",
                borderRadius: 8,
                background: "var(--bg-0)",
                border: "1px solid var(--line)",
                fontSize: 12,
                lineHeight: 1.62,
                color: "var(--tx-2)",
                fontStyle: "italic",
                whiteSpace: "pre-wrap",
                wordBreak: "break-word",
              }}
            >
              {clean}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/* ─────────────── event feed ─────────────── */
export const NOISY_CORE_EVENTS = new Set([
  "core.seat_submitted",
  "core.phase_changed",
  "core.mental_model_updated",
  "core.thought_recorded",
]);

export function EventFeed({
  events,
  seats,
  plugin,
  showGod = true,
}: {
  events: DomainEvent[];
  seats: SeatInfo[];
  plugin?: StagePlugin;
  showGod?: boolean;
}) {
  const [showSystem, setShowSystem] = useState(false);
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);
  const visibleEvents = useMemo(
    () => events.filter((e) => showGod || e.visibility.scope !== "god_only"),
    [events, showGod],
  );
  const list = useMemo(
    () =>
      visibleEvents
        .filter((e) => showSystem || !NOISY_CORE_EVENTS.has(e.event_type))
        .slice(-200)
        .reverse(),
    [visibleEvents, showSystem],
  );
  const hiddenCount = useMemo(
    () => visibleEvents.reduce((n, e) => n + (NOISY_CORE_EVENTS.has(e.event_type) ? 1 : 0), 0),
    [visibleEvents],
  );

  return (
    <div className="col" style={{ gap: 8, height: "100%", minHeight: 0 }}>
      <div className="row" style={{ gap: 8 }}>
        <Chip
          active={showSystem}
          onClick={() => setShowSystem((v) => !v)}
          title={hiddenCount > 0 ? `切换是否显示底层状态/提交等系统事件（共 ${hiddenCount} 条）` : "切换是否显示系统底层事件"}
          style={{ height: 26, padding: "0 10px", fontSize: 11.5 }}
        >
          显示系统事件
        </Chip>
        <span className="grow" />
        <span
          className="muted num mono"
          style={{ fontSize: 11 }}
          title={!showSystem && hiddenCount > 0 ? `已过滤 ${hiddenCount} 条系统事件` : undefined}
        >
          {list.length} 条
        </span>
      </div>
      <div className="scroll col grow" style={{ gap: 0, paddingRight: 2 }}>
        <AnimatePresence initial={false}>
          {list.map((e) => {
            const st = plugin?.eventStyle?.(e);
            const actor = e.actor_seat_id ? seatMap.get(e.actor_seat_id) : undefined;
            const tone = st?.tone;
            const color =
              tone === "danger"
                ? "var(--danger)"
                : tone === "warn"
                  ? "var(--warn)"
                  : tone === "vio"
                    ? "var(--vent)"
                    : tone === "info"
                      ? "var(--info)"
                      : tone === "live"
                        ? "var(--live)"
                        : undefined;
            const isSystem = NOISY_CORE_EVENTS.has(e.event_type);
            const text = stripLeadingPictographs(e.summary_text) || e.event_type;
            return (
              <motion.div
                key={e.event_seq}
                layout="position"
                initial={{ opacity: 0, x: -8 }}
                animate={{ opacity: 1, x: 0 }}
                transition={spring.cascade}
                className="row"
                style={{
                  gap: 9,
                  padding: "8px 4px",
                  alignItems: "flex-start",
                  borderBottom: "1px solid var(--line)",
                  opacity: isSystem ? 0.68 : 1,
                }}
              >
                <span className="mono muted num" style={{ fontSize: 10.5, minWidth: 28, paddingTop: 2 }}>
                  {e.event_seq}
                </span>
                <span
                  style={{
                    width: 8,
                    flex: "none",
                    paddingTop: 7,
                    color: color ?? (actor ? actor.avatar_color : "var(--line-2)"),
                  }}
                >
                  <i className="dot" style={{ width: 5.5, height: 5.5, display: "block" }} />
                </span>
                <div
                  className="grow"
                  style={{
                    fontSize: isSystem ? 12 : 13,
                    lineHeight: 1.62,
                    color: color ?? (isSystem ? "var(--tx-2)" : "var(--tx-1)"),
                  }}
                >
                  {text}
                  {e.visibility.scope !== "public" && (
                    <span
                      style={{
                        marginLeft: 6,
                        fontSize: 10.5,
                        color: e.visibility.scope === "god_only" ? "var(--vent)" : "var(--info)",
                        background: "var(--bg-1)",
                        border: "1px solid var(--line)",
                        borderRadius: 4,
                        padding: "0 5px",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {e.visibility.scope === "god_only"
                        ? "上帝"
                        : `仅 ${e.visibility.seat_ids.map((x) => seatMap.get(x)?.display_name ?? x).join("、")}`}
                    </span>
                  )}
                </div>
              </motion.div>
            );
          })}
        </AnimatePresence>
        {!list.length && <div className="empty">暂无剧情事件</div>}
      </div>
    </div>
  );
}

/** backend summaries often start with an emoji; the feed shows a tone dot instead */
export function stripLeadingPictographs(s: string) {
  return s.replace(/^[\p{Extended_Pictographic}\u{FE0F}\u{200D}\s]+/u, "");
}

/* ─────────────── mind panel: suspicion trend + matrix ─────────────── */
export function MindPanel({
  thoughts,
  mentalModels,
  seats,
  focus,
  onFocus,
}: {
  thoughts: Thought[];
  mentalModels: Record<string, MentalModel>;
  seats: SeatInfo[];
  focus: string | null;
  onFocus: (id: string) => void;
}) {
  const { series, labels } = useMemo(() => buildSuspicionSeries(thoughts, seats), [thoughts, seats]);
  const [chartFocus, setChartFocus] = useState<string | null>(null);
  const fid = chartFocus ?? focus ?? mostSuspected(series);
  const hasAny = Object.values(mentalModels).some((m) => m?.suspicion_map && Object.keys(m.suspicion_map).length);

  return (
    <div className="col" style={{ gap: 18 }}>
      <div>
        <div className="muted" style={{ fontSize: 12, marginBottom: 8 }}>
          全场对每个人的平均怀疑度 · 横向拖动查看任意时刻
        </div>
        <ScrubChart series={series} xLabels={labels} focusId={fid} onFocus={(id) => setChartFocus(id)} unit="%" />
        <Legend series={series} focusId={fid} onFocus={(id) => setChartFocus(id)} />
      </div>
      {hasAny && (
        <div>
          <div className="muted" style={{ fontSize: 12, marginBottom: 8 }}>
            怀疑度矩阵（行 = 谁在怀疑，列 = 被怀疑的人）
          </div>
          <Matrix models={mentalModels} seats={seats} onFocus={onFocus} />
        </div>
      )}
    </div>
  );
}

function mostSuspected(series: ChartSeries[]): string | null {
  let best: string | null = null;
  let bv = -1;
  for (const s of series) {
    const v = s.values[s.values.length - 1] ?? -1;
    if (v > bv) {
      bv = v;
      best = s.id;
    }
  }
  return best;
}

function buildSuspicionSeries(thoughts: Thought[], seats: SeatInfo[]) {
  // bucket by turn_seq; carry each observer's latest map forward
  const latest = new Map<string, Record<string, number>>();
  const buckets: { label: string; avg: Record<string, number | null> }[] = [];
  let cur: number | null = null;
  const flush = (turn: number, round: number) => {
    const avg: Record<string, number | null> = {};
    for (const t of seats) {
      let sum = 0;
      let n = 0;
      for (const [obs, map] of latest) {
        if (obs === t.seat_id) continue;
        const v = map[t.seat_id];
        if (typeof v === "number") {
          sum += v;
          n++;
        }
      }
      avg[t.seat_id] = n ? sum / n : null;
    }
    buckets.push({ label: `R${round}·T${turn}`, avg });
  };
  let lastRound = 0;
  for (const th of thoughts) {
    if (cur !== null && th.turn_seq !== cur) flush(cur, lastRound);
    cur = th.turn_seq;
    lastRound = th.round_no;
    const sm = th.mental_model?.suspicion_map;
    if (sm) latest.set(th.seat_id, sm);
  }
  if (cur !== null) flush(cur, lastRound);
  const series: ChartSeries[] = seats.map((s) => ({
    id: s.seat_id,
    label: s.display_name,
    color: s.avatar_color,
    values: buckets.map((b) => b.avg[s.seat_id]),
  }));
  return { series: series.filter((s) => s.values.some((v) => v != null)), labels: buckets.map((b) => b.label) };
}

function Matrix({
  models,
  seats,
  onFocus,
}: {
  models: Record<string, MentalModel>;
  seats: SeatInfo[];
  onFocus: (id: string) => void;
}) {
  const n = seats.length;
  return (
    <div style={{ display: "grid", gridTemplateColumns: `28px repeat(${n}, 1fr)`, gap: 3 }}>
      <span />
      {seats.map((s) => (
        <button
          key={s.seat_id}
          onClick={() => onFocus(s.seat_id)}
          style={{ background: "none", border: 0, padding: 0, display: "grid", placeItems: "center", cursor: "pointer" }}
          title={s.display_name}
        >
          <Avatar name={s.display_name} color={s.avatar_color} size="sm" />
        </button>
      ))}
      {seats.map((row) => (
        <MatrixRow key={row.seat_id} row={row} seats={seats} map={models[row.seat_id]?.suspicion_map} />
      ))}
    </div>
  );
}

function MatrixRow({ row, seats, map }: { row: SeatInfo; seats: SeatInfo[]; map?: Record<string, number> }) {
  return (
    <>
      <span style={{ display: "grid", placeItems: "center" }}>
        <Avatar name={row.display_name} color={row.avatar_color} size="sm" />
      </span>
      {seats.map((col) => {
        const v = col.seat_id === row.seat_id ? null : map?.[col.seat_id];
        const a = v == null ? 0 : v / 100;
        return (
          <motion.div
            key={col.seat_id}
            title={v == null ? "" : `${row.display_name} → ${col.display_name}: ${Math.round(v)}`}
            initial={false}
            animate={{ backgroundColor: v == null ? "rgba(20,20,19,0.03)" : `rgba(217,119,87,${0.06 + a * 0.85})` }}
            transition={{ duration: 0.5 }}
            style={{
              height: 26,
              borderRadius: 6,
              display: "grid",
              placeItems: "center",
              fontSize: 10.5,
              color: a > 0.55 ? "#fff" : "var(--tx-2)",
            }}
            className="num mono"
          >
            {v == null ? "" : Math.round(v)}
          </motion.div>
        );
      })}
    </>
  );
}

/* ─────────────── live danmaku overlay ─────────────── */
const LANES = 2;
export function Danmaku({ thoughts, seats }: { thoughts: Thought[]; seats: SeatInfo[] }) {
  const [items, setItems] = useState<{ key: string; t: Thought; lane: number }[]>([]);
  const seen = useRef(new Set<string>());
  const queue = useRef<Thought[]>([]);
  const lane = useRef(0);
  const primed = useRef(false);
  useEffect(() => {
    if (!primed.current) {
      thoughts.forEach((t) => seen.current.add(`${t.event_seq}-${t.seat_id}`));
      primed.current = true;
      return;
    }
    const fresh = thoughts.filter((t) => !seen.current.has(`${t.event_seq}-${t.seat_id}`));
    fresh.forEach((t) => seen.current.add(`${t.event_seq}-${t.seat_id}`));
    // keep the backlog short: drop the oldest when a burst arrives
    queue.current = [...queue.current, ...fresh].slice(-8);
  }, [thoughts]);
  // release one bullet at a time so bursts never pile up
  useEffect(() => {
    const t = setInterval(() => {
      const next = queue.current.shift();
      if (!next) return;
      setItems((cur) =>
        cur.length >= LANES * 2
          ? cur
          : [...cur, { key: `${next.event_seq}-${next.seat_id}`, t: next, lane: lane.current++ % LANES }],
      );
    }, 1700);
    return () => clearInterval(t);
  }, []);
  const seatMap = new Map(seats.map((s) => [s.seat_id, s]));
  return (
    // bottom band of the board: stages keep their own HUD (progress, banners, seat strips) at the top
    <div
      style={{
        position: "absolute",
        left: 0,
        right: 0,
        bottom: 40,
        height: LANES * 36,
        overflow: "hidden",
        pointerEvents: "none",
        zIndex: 5,
        opacity: 0.94,
      }}
    >
      {items.map(({ key, t, lane: ln }) => {
        const s = seatMap.get(t.seat_id);
        return (
          <motion.div
            key={key}
            initial={{ x: "105vw" }}
            animate={{ x: "-110%" }}
            transition={{ duration: 14, ease: "linear" }}
            onAnimationComplete={() => setItems((cur) => cur.filter((x) => x.key !== key))}
            className="row"
            style={{
              position: "absolute",
              top: ln * 36,
              left: 0,
              gap: 8,
              padding: "4px 12px 4px 5px",
              borderRadius: 999,
              background: "var(--surface)",
              border: `1px solid ${s?.avatar_color ?? "var(--line-2)"}`,
              boxShadow: "var(--shadow-1)",
              whiteSpace: "nowrap",
              fontSize: 13,
              maxWidth: "none",
            }}
          >
            <Avatar name={s?.display_name ?? "?"} color={s?.avatar_color ?? "#666"} size="sm" />
            <span style={{ color: s?.avatar_color, fontWeight: 600 }}>{s?.display_name}</span>
            <span style={{ color: "var(--tx-0)" }}>{t.inner_thought}</span>
          </motion.div>
        );
      })}
    </div>
  );
}

/* ─────────────── cost telemetry ─────────────── */
export function CostStrip({
  totals,
}: {
  totals: { est_prompt_tokens: number; est_completion_tokens: number; cached_tokens: number; est_cost_usd: number; cache_hit_rate?: number } | null;
}) {
  const t = totals ?? { est_prompt_tokens: 0, est_completion_tokens: 0, cached_tokens: 0, est_cost_usd: 0, cache_hit_rate: 0 };
  const hit = t.cache_hit_rate ?? (t.est_prompt_tokens ? t.cached_tokens / t.est_prompt_tokens : 0);
  // one compact line (~34px): label + rolling number, separated by hairlines
  return (
    <div
      className="glass row"
      style={{ height: 34, borderRadius: 10, padding: "0 10px", gap: 0, flex: "none", overflow: "hidden" }}
    >
      <Metric label="输入" value={t.est_prompt_tokens} />
      <Metric label="输出" value={t.est_completion_tokens} />
      <Metric label="缓存" value={Math.round(hit * 100)} suffix="%" />
      <Metric label="花费" value={t.est_cost_usd} decimals={3} prefix="$" last />
    </div>
  );
}
function Metric({
  label,
  value,
  suffix,
  prefix,
  decimals = 0,
  last,
}: {
  label: string;
  value: number;
  suffix?: string;
  prefix?: string;
  decimals?: number;
  last?: boolean;
}) {
  return (
    <div
      className="row grow"
      style={{
        gap: 5,
        justifyContent: "center",
        whiteSpace: "nowrap",
        borderRight: last ? undefined : "1px solid var(--line)",
        height: 18,
      }}
    >
      <span className="muted" style={{ fontSize: 11 }}>
        {label}
      </span>
      <Odometer value={value} size={12.5} decimals={decimals} suffix={suffix} prefix={prefix} group style={{ fontWeight: 600 }} />
    </div>
  );
}

/* ─────────────── merged "表/里" stream: actions + inner thoughts, grouped by round ─────────────── */
type MergedItem =
  | { kind: "event"; seq: number; round: number; e: DomainEvent }
  | { kind: "thought"; seq: number; round: number; t: Thought };

export function MergedFeed({
  events,
  thoughts,
  seats,
  plugin,
  focus,
  onFocus,
  progress = {},
  hideLiveDraft = false,
}: {
  events: DomainEvent[];
  thoughts: Thought[];
  seats: SeatInfo[];
  plugin?: StagePlugin;
  focus: string | null;
  onFocus?: (id: string | null) => void;
  progress?: Record<string, SeatProgress>;
  hideLiveDraft?: boolean;
}) {
  const [seatF, setSeatF] = useState<string | null>(null);
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);
  const active = seatF ?? focus;
  const groups = useMemo(() => {
    const items: MergedItem[] = [];
    for (const e of events) {
      if (NOISY_CORE_EVENTS.has(e.event_type)) continue;
      if (active && e.actor_seat_id !== active && !JSON.stringify(e.payload ?? {}).includes(`"${active}"`)) continue;
      items.push({ kind: "event", seq: e.event_seq, round: e.round_no, e });
    }
    for (const t of thoughts) {
      if (active && t.seat_id !== active) continue;
      items.push({ kind: "thought", seq: t.event_seq, round: t.round_no, t });
    }
    items.sort((a, b) => b.seq - a.seq);
    const out: { round: number; items: MergedItem[] }[] = [];
    for (const it of items.slice(0, 260)) {
      const g = out[out.length - 1];
      if (g && g.round === it.round) g.items.push(it);
      else out.push({ round: it.round, items: [it] });
    }
    return out;
  }, [events, thoughts, active]);

  return (
    <div className="col" style={{ gap: 10, height: "100%", minHeight: 0 }}>
      <div className="row" style={{ gap: 6 }}>
        <span className="muted" style={{ fontSize: 12 }}>
          剧情与内心按时间穿插
        </span>
        <span className="grow" />
        <select
          className="select"
          style={{ width: 118, height: 28, padding: "0 26px 0 10px", fontSize: 12 }}
          value={active ?? ""}
          onChange={(e) => {
            const v = e.target.value || null;
            setSeatF(v);
            onFocus?.(v);
          }}
        >
          <option value="">全部座位</option>
          {seats.map((s) => (
            <option key={s.seat_id} value={s.seat_id}>
              {s.display_name}
            </option>
          ))}
        </select>
      </div>
      <div className="scroll grow" style={{ minHeight: 0, paddingRight: 2 }}>
        {!hideLiveDraft && (
          <div className="col" style={{ gap: 6, marginBottom: 6 }}>
            <AnimatePresence initial={false}>
              {seats
                .filter((s) => hasDraft(progress[s.seat_id]) && (!active || active === s.seat_id))
                .map((s) => (
                  <LiveDraft key={`draft-${s.seat_id}`} seat={s} progress={progress[s.seat_id]} compact />
                ))}
            </AnimatePresence>
          </div>
        )}
        {groups.map((g) => (
          <div key={`r${g.round}-${g.items[0].seq}`}>
            <div
              className="serif"
              style={{
                position: "sticky",
                top: 0,
                zIndex: 1,
                background: "var(--surface)",
                padding: "6px 2px",
                fontSize: 13.5,
                color: "var(--tx-1)",
                borderBottom: "1px solid var(--line)",
              }}
            >
              第 {g.round} 回合
            </div>
            <AnimatePresence initial={false}>
              {g.items.map((it) =>
                it.kind === "thought" ? (
                  <motion.div
                    key={`t${it.seq}-${it.t.seat_id}`}
                    layout="position"
                    initial={{ opacity: 0, y: -8 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={spring.cascade}
                    style={{ padding: "6px 2px" }}
                  >
                    <div
                      style={{
                        borderLeft: "2px solid var(--accent)",
                        background: "var(--bg-0)",
                        borderRadius: "0 8px 8px 0",
                        padding: "6px 10px",
                        fontSize: 12.8,
                        lineHeight: 1.62,
                        color: "var(--tx-1)",
                      }}
                    >
                      <span className="row" style={{ gap: 6, display: "inline-flex", marginRight: 6, verticalAlign: "-2px" }}>
                        <i className="dot" style={{ color: seatMap.get(it.t.seat_id)?.avatar_color }} />
                        <b style={{ color: "var(--tx-0)", fontWeight: 600 }}>
                          {seatMap.get(it.t.seat_id)?.display_name ?? it.t.seat_id}
                        </b>
                        <span className="serif" style={{ color: "var(--accent-deep)" }}>
                          心里
                        </span>
                      </span>
                      {it.t.inner_thought}
                      <ReasoningTrace text={it.t.reasoning_text} />
                    </div>
                  </motion.div>
                ) : (
                  <motion.div
                    key={`e${it.seq}`}
                    layout="position"
                    initial={{ opacity: 0, x: -6 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={spring.cascade}
                  >
                    <EventLine e={it.e} plugin={plugin} seatMap={seatMap} />
                  </motion.div>
                ),
              )}
            </AnimatePresence>
          </div>
        ))}
        {!groups.length && <div className="empty">还没有动静</div>}
      </div>
    </div>
  );
}

function EventLine({ e, plugin, seatMap }: { e: DomainEvent; plugin?: StagePlugin; seatMap: Map<string, SeatInfo> }) {
  const st = plugin?.eventStyle?.(e);
  const tone = st?.tone;
  const color =
    tone === "danger"
      ? "var(--danger)"
      : tone === "warn"
        ? "var(--warn)"
        : tone === "vio"
          ? "var(--vent)"
          : tone === "info"
            ? "var(--info)"
            : tone === "live"
              ? "var(--live)"
              : undefined;
  return (
    <div className="row" style={{ gap: 8, padding: "7px 2px", alignItems: "flex-start", borderBottom: "1px solid var(--line)" }}>
      <span style={{ width: 8, flex: "none", paddingTop: 7, color: color ?? "var(--tx-3)" }}>
        <i className="dot" style={{ width: 5.5, height: 5.5, display: "block" }} />
      </span>
      <div className="grow" style={{ fontSize: 13, lineHeight: 1.62, color: color ?? "var(--tx-1)" }}>
        {stripLeadingPictographs(e.summary_text) || e.event_type}
        {e.visibility.scope !== "public" && (
          <span
            style={{
              marginLeft: 6,
              fontSize: 10.5,
              color: e.visibility.scope === "god_only" ? "var(--vent)" : "var(--info)",
              background: "var(--bg-1)",
              border: "1px solid var(--line)",
              borderRadius: 4,
              padding: "0 5px",
              whiteSpace: "nowrap",
            }}
          >
            {e.visibility.scope === "god_only"
              ? "上帝"
              : `仅 ${e.visibility.seat_ids.map((x) => seatMap.get(x)?.display_name ?? x).join("、")}`}
          </span>
        )}
      </div>
    </div>
  );
}

/* ─────────────── right pane: sleek single tabbed column when theater active, else responsive ─────────────── */
type PaneMode = "split" | "merged" | "events" | "thoughts" | "mind";

export function ObservePane(props: {
  wide: boolean;
  compact?: boolean;
  hideLiveDraft?: boolean;
  fogOnly?: boolean;
  events: DomainEvent[];
  thoughts: Thought[];
  seats: SeatInfo[];
  manifest: GameManifest | null;
  plugin?: StagePlugin;
  view: ViewProjection | null;
  focus: string | null;
  mentalModels: Record<string, MentalModel>;
  onFocus: (id: string | null) => void;
  progress?: Record<string, SeatProgress>;
}) {
  const { wide, compact = false, fogOnly = false } = props;
  const effectiveHideDraft = props.hideLiveDraft ?? compact;
  const allowSplit = wide && !compact && !fogOnly;

  const [mode, setMode] = useState<PaneMode>(() => (fogOnly || compact ? "events" : allowSplit ? "split" : "merged"));

  useEffect(() => {
    setMode((m) => {
      if (fogOnly) return "events";
      if (compact) {
        return m === "events" || m === "thoughts" || m === "mind" ? m : "events";
      }
      if (allowSplit) {
        return m === "events" || m === "thoughts" ? "split" : m;
      }
      return m === "split" ? "merged" : m;
    });
  }, [compact, allowSplit, fogOnly]);

  const thoughtBadge = props.thoughts.length ? (
    <span className="muted num" style={{ fontSize: 11, marginLeft: 4 }}>
      {props.thoughts.length}
    </span>
  ) : null;

  const options: { value: PaneMode; label: React.ReactNode }[] = compact
    ? [
        { value: "events", label: "剧情" },
        { value: "thoughts", label: <>内心{thoughtBadge}</> },
        { value: "mind", label: "怀疑" },
      ]
    : allowSplit
      ? [
          { value: "split", label: "并排" },
          { value: "merged", label: "合流" },
          { value: "mind", label: "怀疑" },
        ]
      : [
          { value: "merged", label: "合流" },
          { value: "events", label: "剧情" },
          { value: "thoughts", label: <>内心{thoughtBadge}</> },
          { value: "mind", label: "怀疑" },
        ];

  const focusedSeat = props.focus ? props.seats.find((s) => s.seat_id === props.focus) : null;

  return (
    <div
      className="panel"
      style={{
        flex: 1,
        minHeight: 0,
        display: "flex",
        flexDirection: "column",
        padding: 12,
        borderRadius: 16,
      }}
    >
      <div className="row wrap between" style={{ marginBottom: 10, gap: 8 }}>
        {fogOnly ? (
          <div className="row" style={{ gap: 8, minHeight: 28 }}>
            <span className="serif" style={{ fontSize: 14, color: "var(--tx-0)" }}>
              迷雾记录
            </span>
            <span className="muted" style={{ fontSize: 11.5 }}>
              仅显示该视野可见事件
            </span>
          </div>
        ) : (
          <Segmented id="obs-mode" value={mode} onChange={setMode} options={options} />
        )}
        {focusedSeat && (
          <button
            type="button"
            onClick={() => props.onFocus(null)}
            className="pill warn"
            style={{ cursor: "pointer", border: 0, gap: 5, padding: "0 10px", height: 26 }}
            title="点击取消单人聚焦，恢复显示全员"
          >
            只看 {focusedSeat.display_name} ×
          </button>
        )}
      </div>
      <div style={{ flex: 1, minHeight: 0 }} className={mode === "mind" ? "scroll" : ""}>
        {mode === "split" && allowSplit && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 14, height: "100%" }}>
            <div className="col" style={{ minHeight: 0, minWidth: 0 }}>
              <div className="serif" style={{ fontSize: 14.5, marginBottom: 2, color: "var(--tx-0)" }}>
                剧情实况
              </div>
              <div className="grow" style={{ minHeight: 0 }}>
                <EventFeed events={props.events} seats={props.seats} plugin={props.plugin} />
              </div>
            </div>
            <div className="col" style={{ minHeight: 0, minWidth: 0, borderLeft: "1px solid var(--line)", paddingLeft: 14 }}>
              <div className="serif" style={{ fontSize: 14.5, marginBottom: 2, color: "var(--tx-0)" }}>
                内心 OS{" "}
                <span className="muted num" style={{ fontSize: 11.5, fontFamily: "var(--font)" }}>
                  {props.thoughts.length || ""}
                </span>
              </div>
              <div className="grow" style={{ minHeight: 0 }}>
                <ThoughtStream
                  thoughts={props.thoughts}
                  seats={props.seats}
                  manifest={props.manifest}
                  plugin={props.plugin}
                  view={props.view}
                  focus={props.focus}
                  onFocus={props.onFocus}
                  progress={props.progress}
                  hideLiveDraft={effectiveHideDraft}
                />
              </div>
            </div>
          </div>
        )}
        {mode === "merged" && (
          <MergedFeed
            events={props.events}
            thoughts={props.thoughts}
            seats={props.seats}
            plugin={props.plugin}
            focus={props.focus}
            onFocus={props.onFocus}
            progress={props.progress}
            hideLiveDraft={effectiveHideDraft}
          />
        )}
        {mode === "events" && <EventFeed events={props.events} seats={props.seats} plugin={props.plugin} />}
        {mode === "thoughts" && (
          <ThoughtStream
            thoughts={props.thoughts}
            seats={props.seats}
            manifest={props.manifest}
            plugin={props.plugin}
            view={props.view}
            focus={props.focus}
            onFocus={props.onFocus}
            progress={props.progress}
            hideLiveDraft={effectiveHideDraft}
          />
        )}
        {mode === "mind" && (
          <MindPanel
            thoughts={props.thoughts}
            mentalModels={props.mentalModels}
            seats={props.seats}
            focus={props.focus}
            onFocus={(id) => props.onFocus(id)}
          />
        )}
      </div>
    </div>
  );
}
