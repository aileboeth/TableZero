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
  return (
    <div className="col" style={{ gap: 8 }}>
      {seats.map((s) => {
        const pr = feed.presences[s.seat_id];
        const state = pr?.state ?? s.presence_state;
        const meta = PRESENCE[state] ?? PRESENCE.ready;
        const out = plugin?.seatOut?.(view, s.seat_id) || state === "eliminated";
        const expected = feed.turn?.expected_seats.includes(s.seat_id);
        const submitted = feed.submitted.includes(s.seat_id);
        const prog = feed.progress[s.seat_id];
        const stats = feed.seatStats[s.seat_id] ?? s.stats;
        const since = pr?.thinking_since_ms ?? (expected && !submitted ? feed.turn?.opened_at_ms : null);
        const busy = state === "thinking" || state === "waiting_action";
        // prefer the server's own stopwatch (keeps ticking between frames), else our clock
        const elapsed = !busy ? null : prog ? prog.elapsed_sec + Math.max(0, now - prog.at_ms) / 1000 : since ? Math.max(0, now - since) / 1000 : null;
        const tps = prog?.estimated_tps ?? pr?.estimated_tps ?? null;
        const isSpeaking = speakingSeat === s.seat_id;
        const tags = plugin?.seatTags?.(view, s.seat_id, viewer) ?? [];
        const facts = plugin?.seatMeta?.(view, s.seat_id, viewer) ?? [];
        const isFocus = focus === s.seat_id;
        return (
          <motion.div
            key={s.seat_id}
            layout
            transition={spring.fluid}
            onClick={() => onFocus(isFocus ? null : s.seat_id)}
            className="panel"
            style={{
              padding: "10px 12px",
              borderRadius: 18,
              cursor: "pointer",
              opacity: out ? 0.55 : 1,
              outline: isFocus ? `2px solid ${s.avatar_color}` : undefined,
              boxShadow: isFocus ? `0 12px 30px -14px ${s.avatar_color}` : undefined,
              position: "relative",
              overflow: "hidden",
            }}
            whileHover={{ x: 2 }}
          >
            {/* thinking shimmer */}
            <AnimatePresence>
              {state === "thinking" && (
                <motion.div
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  exit={{ opacity: 0 }}
                  style={{
                    position: "absolute",
                    inset: 0,
                    background: `linear-gradient(100deg, transparent 20%, ${s.avatar_color}18 45%, transparent 70%)`,
                    backgroundSize: "220% 100%",
                    animation: "tz-shimmer 1.8s linear infinite",
                    pointerEvents: "none",
                  }}
                />
              )}
            </AnimatePresence>
            <div className="row" style={{ gap: 10, position: "relative" }}>
              <Avatar name={s.display_name} color={s.avatar_color} dead={out} />
              <div className="col grow" style={{ gap: 1 }}>
                <div className="row" style={{ gap: 6 }}>
                  <b className="ellipsis" style={{ fontSize: 13.5 }}>
                    {s.display_name}
                  </b>
                  <span className="pill" style={{ height: 18, fontSize: 10, padding: "0 6px" }}>
                    {adapterMeta(s.adapter_type).short}
                  </span>
                </div>
                <div className="muted ellipsis" style={{ fontSize: 11.5 }}>
                  {s.model_label || s.seat_id}
                </div>
              </div>
              <button
                className="btn ghost xs icon"
                style={{ width: 26 }}
                onClick={(e) => {
                  e.stopPropagation();
                  onMenu(s, (e.currentTarget as HTMLElement).getBoundingClientRect());
                }}
                aria-label="座位操作"
              >
                ⋯
              </button>
            </div>
            <div className="row" style={{ gap: 6, marginTop: 8, position: "relative", flexWrap: "wrap" }}>
              <span className="pill" style={{ color: meta.color, borderColor: `${meta.color}44`, background: `${meta.color}14` }}>
                <i className={`dot ${meta.pulse ? "pulse" : ""}`} />
                {meta.label}
                {elapsed != null && <span className="num mono" style={{ opacity: 0.85 }}>· {fmtDuration(elapsed)}</span>}
                {state === "thinking" && tps ? <span className="num mono" style={{ opacity: 0.65 }}>· {tps.toFixed(0)} tok/s</span> : null}
              </span>
              {isSpeaking && (
                <span className="pill" style={{ gap: 6 }}>
                  <SpeakingWave color={s.avatar_color} /> 播报中
                </span>
              )}
              {expected && !submitted && state !== "thinking" && state !== "waiting_action" && <span className="pill warn">待交</span>}
              {tags.map((t, i) => (
                <span key={i} className={`pill ${t.tone === "muted" ? "" : t.tone}`}>
                  {t.label}
                </span>
              ))}
            </div>
            {facts.length > 0 && (
              <div className="muted" style={{ fontSize: 11.5, marginTop: 6, lineHeight: 1.5, position: "relative" }}>
                {facts.join(" · ")}
              </div>
            )}
            {(prog || pr?.stream_stage && pr.stream_stage !== "idle") && state === "thinking" && (
              <div className="row mono" style={{ gap: 10, marginTop: 6, fontSize: 11, color: "var(--tx-2)" }}>
                <span>{STREAM_STAGE[prog?.stage ?? pr?.stream_stage ?? "idle"]}</span>
                <span>{fmtTokens(prog?.stream_chars ?? pr?.stream_chars ?? 0)} 字</span>
              </div>
            )}
            {pr?.error_message && (
              <div className="pill danger" style={{ marginTop: 6, height: "auto", padding: "4px 8px", whiteSpace: "normal", fontSize: 11 }}>
                {pr.error_message}
              </div>
            )}
            {stats && (stats.est_prompt_tokens > 0 || stats.est_cost_usd > 0) && (
              <div className="row mono" style={{ gap: 10, marginTop: 6, fontSize: 11, color: "var(--tx-3)" }}>
                <span>↑{fmtTokens(stats.est_prompt_tokens)}</span>
                <span>↓{fmtTokens(stats.est_completion_tokens)}</span>
                <span>缓存 {fmtTokens(stats.cached_tokens)}</span>
                <span>${stats.est_cost_usd.toFixed(3)}</span>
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
              borderRadius: 16,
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
                  borderRadius: 10,
                }}
              >
                {hover === i && !a.disabled && <motion.i layoutId="menu-hover" style={{ position: "absolute", inset: 0, borderRadius: 10, background: "var(--bg-1)" }} transition={spring.snappy} />}
                <span style={{ position: "relative" }}>{a.label}</span>
              </button>
            ))}
          </motion.div>
        </>
      )}
    </AnimatePresence>
  );
}
