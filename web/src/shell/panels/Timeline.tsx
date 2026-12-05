import { animate, motion, useMotionValue } from "motion/react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Bookmark, DomainEvent } from "../api/types";
import type { StagePlugin } from "../stage/registry";
import { spring } from "../ui/motion";

/** Replay scrubber over event_seq. Snaps magnetically to notable events and bookmarks. */
export function Timeline({
  events,
  bookmarks,
  lastSeq,
  replaySeq,
  onScrub,
  plugin,
}: {
  events: DomainEvent[];
  bookmarks: Bookmark[];
  lastSeq: number;
  replaySeq: number | null;
  onScrub: (seq: number | null) => void;
  plugin?: StagePlugin;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(600);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const max = Math.max(1, lastSeq);
  const seq = replaySeq ?? lastSeq;
  const xOf = (s: number) => (s / max) * w;

  const marks = useMemo(() => {
    const out: { seq: number; tone: string; label: string }[] = [];
    for (const e of events) {
      const st = plugin?.eventStyle?.(e);
      if (st?.tone === "danger" || st?.tone === "warn") {
        out.push({ seq: e.event_seq, tone: st?.tone ?? "info", label: e.summary_text });
      }
    }
    return out;
  }, [events, plugin]);
  const phases = useMemo(() => events.filter((e) => e.event_type === "core.phase_changed").map((e) => e.event_seq), [events]);

  const x = useMotionValue(xOf(seq));
  useEffect(() => {
    const c = animate(x, xOf(seq), { type: "spring", stiffness: 500, damping: 36 });
    return () => c.stop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seq, w, max]);

  const pick = (clientX: number) => {
    const r = ref.current!.getBoundingClientRect();
    let s = Math.round(((clientX - r.left) / r.width) * max);
    s = Math.max(0, Math.min(max, s));
    // magnet: snap to a notable mark within 10px
    const snapPx = 10;
    let best: number | null = null;
    let bd = Infinity;
    for (const m of [...marks.map((m) => m.seq), ...bookmarks.map((b) => b.event_seq)]) {
      const d = Math.abs(xOf(m) - xOf(s));
      if (d < snapPx && d < bd) {
        bd = d;
        best = m;
      }
    }
    if (best != null) s = best;
    onScrub(s >= lastSeq ? null : s);
  };

  const [hoverLabel, setHoverLabel] = useState<{ x: number; text: string } | null>(null);

  return (
    <div className="row" style={{ gap: 12, padding: "10px 14px" }}>
      <motion.button
        className={`pill ${replaySeq == null ? "live" : ""}`}
        style={{ cursor: "pointer", height: 26 }}
        onClick={() => onScrub(null)}
        whileTap={{ scale: 0.94 }}
        transition={spring.bouncy}
      >
        <i className={`dot ${replaySeq == null ? "pulse" : ""}`} />
        {replaySeq == null ? "直播" : "回到直播"}
      </motion.button>
      <div
        ref={ref}
        style={{ position: "relative", height: 30, flex: 1, cursor: "pointer", touchAction: "none" }}
        onPointerDown={(e) => {
          (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
          pick(e.clientX);
        }}
        onPointerMove={(e) => e.buttons && pick(e.clientX)}
      >
        <div style={{ position: "absolute", left: 0, right: 0, top: 13, height: 4, borderRadius: 4, background: "var(--track)" }} />
        <motion.div style={{ position: "absolute", left: 0, top: 13, height: 4, borderRadius: 4, width: x, background: "var(--ink)" }} />
        {phases.map((s) => (
          <div key={`p${s}`} style={{ position: "absolute", left: xOf(s), top: 10, width: 1, height: 10, background: "rgba(15,23,42,0.12)" }} />
        ))}
        {marks.map((m) => (
          <div
            key={`m${m.seq}`}
            onMouseEnter={() => setHoverLabel({ x: xOf(m.seq), text: m.label })}
            onMouseLeave={() => setHoverLabel(null)}
            style={{
              position: "absolute",
              left: xOf(m.seq) - 3,
              top: 12,
              width: 6,
              height: 6,
              borderRadius: 6,
              background: m.tone === "danger" ? "var(--danger)" : m.tone === "warn" ? "var(--warn)" : "var(--accent)",
              boxShadow: "0 0 0 2px var(--surface)",
            }}
          />
        ))}
        {bookmarks.map((b) => (
          <div key={b.bookmark_id} title={b.tag} onMouseEnter={() => setHoverLabel({ x: xOf(b.event_seq), text: `书签：${b.tag}` })} onMouseLeave={() => setHoverLabel(null)} style={{ position: "absolute", left: xOf(b.event_seq) - 1, top: 2, width: 2, height: 24, borderRadius: 2, background: "var(--accent)" }} />
        ))}
        <motion.div
          style={{
            position: "absolute",
            top: 6,
            x,
            marginLeft: -9,
            width: 18,
            height: 18,
            borderRadius: 18,
            background: "var(--surface)",
            border: "3px solid var(--ink)",
            boxShadow: "0 2px 6px rgba(20,20,19,0.2)",
          }}
          whileTap={{ scale: 1.25 }}
        />
        {hoverLabel && (
          <div className="glass" style={{ position: "absolute", bottom: 34, left: Math.min(Math.max(hoverLabel.x - 140, 0), w - 280), width: 280, padding: "6px 10px", borderRadius: 10, fontSize: 12, pointerEvents: "none" }}>
            {hoverLabel.text}
          </div>
        )}
      </div>
      <span className="mono num muted" style={{ fontSize: 11.5, minWidth: 70, textAlign: "right" }}>
        #{seq} / {lastSeq}
      </span>
    </div>
  );
}
