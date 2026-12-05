import { AnimatePresence, motion } from "motion/react";
import { useState } from "react";
import type { FeedState } from "../api/matchFeed";
import type { SeatInfo, ViewProjection } from "../api/types";
import { PRESENCE, STREAM_STAGE, adapterMeta } from "../constants";
import type { StagePlugin } from "../stage/registry";
import { useSpeakingSeat } from "../ui/audio";
import { Avatar, SpeakingWave, fmtDuration, fmtTokens, useNow } from "../ui/kit";
import { spring } from "../ui/motion";

export function SeatRail({
  feed,
  seats,
  view,
  plugin,
  focus,
  onFocus,
  onMenu,
  viewer,
}: {
  feed: FeedState;
  seats: SeatInfo[];
  view: ViewProjection | null;
  plugin?: StagePlugin;
  focus: string | null;
  onFocus: (id: string | null) => void;
  onMenu: (seat: SeatInfo, anchor: DOMRect) => void;
  viewer: string;
}) {
  const now = useNow(500);
  const speakingSeat = useSpeakingSeat();
  const hideOtherActivity =
    viewer !== "god" && feed.match?.current_phase?.policy?.pending_visibility === "hidden";
  return (
    <div className="col" style={{ gap: 7 }}>
      {seats.map((s) => {
        const maskThisSeat = hideOtherActivity && s.seat_id !== viewer;
        const pr = feed.presences[s.seat_id];
        const rawState = pr?.state ?? s.presence_state;
        const state =
          maskThisSeat && (rawState === "thinking" || rawState === "waiting_action" || rawState === "submitted")
            ? "ready"
            : rawState;
        const meta = PRESENCE[state] ?? PRESENCE.ready;
        const out = plugin?.seatOut?.(view, s.seat_id) || state === "eliminated";
        const expected = maskThisSeat ? false : feed.turn?.expected_seats.includes(s.seat_id);
        const submitted = maskThisSeat ? false : feed.submitted.includes(s.seat_id);
        const prog = maskThisSeat || viewer !== "god" ? undefined : feed.progress[s.seat_id];
        const stats = feed.seatStats[s.seat_id] ?? s.stats;
        const since = maskThisSeat ? null : (pr?.thinking_since_ms ?? (expected && !submitted ? feed.turn?.opened_at_ms : null));
        const busy = state === "thinking" || state === "waiting_action";
        // prefer the server's own stopwatch (keeps ticking between frames), else our clock
        const elapsed = !busy
          ? null
          : prog
            ? prog.elapsed_sec + Math.max(0, now - prog.at_ms) / 1000
            : since
              ? Math.max(0, now - since) / 1000
              : null;
        const isSpeaking = speakingSeat === s.seat_id;
        const tags = plugin?.seatTags?.(view, s.seat_id, viewer) ?? [];
        const facts = plugin?.seatMeta?.(view, s.seat_id, viewer) ?? [];
        const isFocus = focus === s.seat_id;

        // Keep at most ONE primary role/status badge on the header line; fold extras into the single meta line.
        const primaryTag = tags[0] ?? null;
        const extraTagLabels = tags.slice(1).map((t) => t.label);

        // Concise status text: e.g. "思考中 18s" when active
        const statusText = busy
          ? elapsed != null
            ? `${meta.label} ${fmtDuration(elapsed)}`
            : meta.label
          : expected && !submitted
            ? "待交"
            : meta.label;
        const statusColor = busy
          ? meta.color
          : expected && !submitted
            ? "var(--warn)"
            : state === "disconnected" || state === "submitted"
              ? meta.color
              : "var(--tx-2)";

        // Build at most ONE crisp muted metadata line (stream telemetry when thinking, else secondary tags & facts)
        const streamChars = prog?.stream_chars ?? pr?.stream_chars ?? 0;
        const streamStage = prog?.stage ?? pr?.stream_stage;
        const metaParts: string[] = [];
        if (state === "thinking" && streamStage && streamStage !== "idle") {
          const stLabel = STREAM_STAGE[streamStage] ?? streamStage;
          metaParts.push(streamChars > 0 ? `${stLabel} ${fmtTokens(streamChars)}字` : stLabel);
        }
        for (const l of extraTagLabels) metaParts.push(l);
        for (const f of facts) if (f.trim()) metaParts.push(f.trim());
        const metaLine = metaParts.join(" · ");

        const modelCaption = s.model_label || adapterMeta(s.adapter_type).short;
        const statsTip =
          stats && (stats.est_prompt_tokens > 0 || stats.est_cost_usd > 0)
            ? `输入 ${fmtTokens(stats.est_prompt_tokens)} · 输出 ${fmtTokens(stats.est_completion_tokens)} · 花费 $${stats.est_cost_usd.toFixed(3)}`
            : undefined;

        return (
          <motion.div
            key={s.seat_id}
            layout="position"
            transition={spring.fluid}
            onClick={() => onFocus(isFocus ? null : s.seat_id)}
            className="panel"
            title={statsTip}
            style={{
              padding: "9px 11px",
              borderRadius: 12,
              cursor: "pointer",
              opacity: out ? 0.52 : 1,
              background: isFocus ? "#fdf8f4" : busy ? "var(--surface-2)" : "var(--surface)",
              borderColor: isFocus ? s.avatar_color : busy ? "var(--accent)" : "var(--line)",
              borderLeft: isFocus || busy || isSpeaking ? `3px solid ${isFocus ? s.avatar_color : "var(--accent)"}` : undefined,
              position: "relative",
              overflow: "hidden",
            }}
            whileHover={{ x: 2 }}
          >
            {/* Row 1: Avatar + Name + single primary badge + speaking wave + menu */}
            <div className="row" style={{ gap: 9 }}>
              <Avatar name={s.display_name} color={s.avatar_color} size="sm" dead={out} />
              <div className="row grow" style={{ gap: 6, minWidth: 0 }}>
                <b className="ellipsis" style={{ fontSize: 13.5, color: "var(--tx-0)" }}>
                  {s.display_name}
                </b>
                {primaryTag && (
                  <span
                    className={`pill ${primaryTag.tone === "muted" ? "" : primaryTag.tone}`}
                    style={{ height: 20, fontSize: 10.5, padding: "0 7px", flex: "none" }}
                  >
                    {primaryTag.label}
                  </span>
                )}
              </div>
              {isSpeaking && <SpeakingWave color={s.avatar_color} />}
              <button
                type="button"
                className="btn ghost xs icon"
                style={{ width: 24, height: 24, flex: "none" }}
                onClick={(e) => {
                  e.stopPropagation();
                  onMenu(s, (e.currentTarget as HTMLElement).getBoundingClientRect());
                }}
                aria-label="座位操作"
              >
                ⋯
              </button>
            </div>

            {/* Row 2: Calm status + active timer (left) and concise model caption (right) */}
            <div className="row between" style={{ gap: 8, marginTop: 6, fontSize: 11.5 }}>
              <span className="row" style={{ gap: 6, color: statusColor, fontWeight: busy ? 600 : 500, flex: "none" }}>
                <i className={`dot ${meta.pulse || (expected && !submitted) ? "pulse" : ""}`} style={{ width: 6, height: 6 }} />
                <span className="num">{statusText}</span>
              </span>
              <span
                className="muted ellipsis"
                style={{ fontSize: 11, textAlign: "right", minWidth: 0 }}
                title={`${adapterMeta(s.adapter_type).label} · ${modelCaption}`}
              >
                {modelCaption}
              </span>
            </div>

            {/* Row 3 (optional): at most ONE crisp truncated muted metadata line */}
            {metaLine && (
              <div
                className="muted ellipsis"
                style={{ fontSize: 11, marginTop: 4, lineHeight: 1.4 }}
                title={metaLine}
              >
                {metaLine}
              </div>
            )}

            {/* Error notice only when an actual runtime error happened */}
            {pr?.error_message && (
              <div
                className="ellipsis"
                style={{
                  marginTop: 5,
                  fontSize: 11,
                  color: "var(--danger)",
                  background: "var(--danger-soft)",
                  border: "1px solid var(--danger-line)",
                  borderRadius: 6,
                  padding: "2px 7px",
                }}
                title={pr.error_message}
              >
                {pr.error_message}
              </div>
            )}
          </motion.div>
        );
      })}
    </div>
  );
}

export function SeatMenu({
  seat,
  anchor,
  onClose,
  actions,
}: {
  seat: SeatInfo | null;
  anchor: DOMRect | null;
  onClose: () => void;
  actions: { label: string; onClick: () => void; danger?: boolean; disabled?: boolean }[];
}) {
  const [hover, setHover] = useState<number | null>(null);
  return (
    <AnimatePresence>
      {seat && anchor && (
        <>
          <div style={{ position: "fixed", inset: 0, zIndex: 95 }} onClick={onClose} />
          <motion.div
            className="panel"
            initial={{ opacity: 0, scale: 0.85, y: -6 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.92, transition: { duration: 0.1 } }}
            transition={spring.bouncy}
            style={{
              position: "fixed",
              left: Math.min(anchor.left, window.innerWidth - 230),
              top: anchor.bottom + 6,
              zIndex: 96,
              width: 210,
              padding: 6,
              borderRadius: 14,
              transformOrigin: "top left",
              background: "var(--elev)",
              boxShadow: "var(--shadow-2)",
            }}
          >
            <div className="muted" style={{ fontSize: 11.5, padding: "6px 10px" }}>
              {seat.display_name} · {seat.seat_id}
            </div>
            {actions.map((a, i) => (
              <button
                key={a.label}
                disabled={a.disabled}
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover(null)}
                onClick={() => {
                  a.onClick();
                  onClose();
                }}
                style={{
                  position: "relative",
                  display: "block",
                  width: "100%",
                  textAlign: "left",
                  padding: "8px 10px",
                  border: 0,
                  background: "none",
                  cursor: a.disabled ? "not-allowed" : "pointer",
                  color: a.danger ? "var(--danger)" : "var(--tx-0)",
                  opacity: a.disabled ? 0.4 : 1,
                  fontSize: 13,
                  borderRadius: 9,
                }}
              >
                {hover === i && !a.disabled && (
                  <motion.i
                    layoutId="menu-hover"
                    style={{ position: "absolute", inset: 0, borderRadius: 9, background: "var(--bg-1)" }}
                    transition={spring.snappy}
                  />
                )}
                <span style={{ position: "relative" }}>{a.label}</span>
              </button>
            ))}
          </motion.div>
        </>
      )}
    </AnimatePresence>
  );
}
