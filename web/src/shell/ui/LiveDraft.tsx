import { motion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import type { SeatProgress } from "../api/matchFeed";
import type { SeatInfo } from "../api/types";
import { STREAM_STAGE } from "../constants";
import { Avatar, fmtDuration, useNow } from "./kit";
import { spring } from "./motion";

/** "[发言草稿] 铁锁 Grok…" → { tag: "发言草稿", body: "铁锁 Grok…" } */
export function splitPreview(text: string | null | undefined): { tag: string | null; body: string } {
  const t = (text ?? "").trim();
  const m = t.match(/^[[【]([^\]】]{1,12})[\]】]\s*/);
  return m ? { tag: m[1], body: t.slice(m[0].length) } : { tag: null, body: t };
}

export const hasDraft = (p?: SeatProgress | null) => !!p && !!((p.preview_text ?? "").trim() || (p.reasoning_preview ?? "").trim());

/**
 * Live streaming draft & reasoning box for a thinking seat:
 * - Freely scrollable (`overflowY: auto`) so fast-token models can be read up & down;
 * - Smart sticky auto-scroll: sticks to bottom until the user scrolls up, with a one-click jump-to-bottom pill;
 * - Keeps BOTH reasoning chain and output draft visible instead of wiping reasoning when JSON starts.
 */
export function LiveDraft({
  seat,
  progress,
  compact,
  label,
  accent,
}: {
  seat?: SeatInfo;
  progress: SeatProgress;
  compact?: boolean;
  label?: string;
  /** solid lead rule colour: marks the draft as "the one to read now" in a featured slot */
  accent?: string;
}) {
  const now = useNow(500);
  const elapsed = progress.elapsed_sec + Math.max(0, now - progress.at_ms) / 1000;
  const draft = splitPreview(progress.preview_text);
  const reasoning = (progress.reasoning_preview ?? "").trim();
  const color = seat?.avatar_color ?? "#9c9a92";

  const scrollRef = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true);
  const [expanded, setExpanded] = useState(false);

  const onScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 28;
    setPinned(atBottom);
  };

  useEffect(() => {
    const el = scrollRef.current;
    if (!el || !pinned) return;
    el.scrollTop = el.scrollHeight;
  }, [pinned, reasoning, draft.body]);

  const jumpBottom = () => {
    const el = scrollRef.current;
    setPinned(true);
    if (el) el.scrollTop = el.scrollHeight;
  };

  const maxH = expanded ? 360 : compact ? 150 : accent ? 240 : 210;

  return (
    <motion.div
      layout="position"
      initial={{ opacity: 0, y: -8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, scale: 0.97 }}
      transition={spring.cascade}
      style={{
        position: "relative",
        borderRadius: 12,
        padding: compact ? "7px 10px" : "9px 12px",
        border: accent ? `1px solid ${accent}44` : `1px dashed ${color}88`,
        borderLeft: accent ? `3px solid ${accent}` : undefined,
        background: accent ? "var(--surface)" : "var(--surface-2)",
      }}
    >
      <div className="row" style={{ gap: 8, fontSize: 11.5, marginBottom: 5 }}>
        {!compact && <Avatar name={seat?.display_name ?? "?"} color={color} size="sm" />}
        <b style={{ fontSize: 12.5, color: "var(--tx-0)" }}>{seat?.display_name ?? "?"}</b>
        <span className="muted">{label ?? (draft.tag || (reasoning ? "深度推理中" : STREAM_STAGE[progress.stage] ?? "思考中"))}</span>
        <span className="grow" />
        <span className="mono num" style={{ color: "var(--accent-deep)" }}>{fmtDuration(elapsed)}</span>
        {progress.estimated_tps ? <span className="mono num muted">{progress.estimated_tps.toFixed(0)} tok/s</span> : null}
        {(reasoning.length > 140 || draft.body.length > 140) && (
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            style={{
              border: "1px solid var(--line)",
              background: "var(--surface)",
              color: "var(--tx-1)",
              borderRadius: 999,
              fontSize: 10.5,
              padding: "1px 7px",
              cursor: "pointer",
            }}
          >
            {expanded ? "收起" : "展开"}
          </button>
        )}
      </div>

      <div
        ref={scrollRef}
        onScroll={onScroll}
        onWheel={(e) => e.stopPropagation()}
        className="scroll"
        style={{
          fontSize: accent && !compact ? 13.5 : 12.5,
          lineHeight: accent && !compact ? 1.7 : 1.62,
          maxHeight: maxH,
          overflowY: "auto",
          paddingRight: 4,
          whiteSpace: "pre-wrap",
          wordBreak: "break-word",
        }}
      >
        {reasoning && (
          <div style={{ color: "var(--tx-2)", fontStyle: "italic", marginBottom: draft.body ? 8 : 0 }}>
            {reasoning}
            {!draft.body && <span className="tz-caret">▍</span>}
          </div>
        )}
        {draft.body && (
          <div
            style={{
              color: "var(--tx-0)",
              borderTop: reasoning ? "1px dashed var(--line)" : undefined,
              paddingTop: reasoning ? 6 : 0,
            }}
          >
            {draft.tag && (
              <span className="pill" style={{ height: 18, fontSize: 10, marginRight: 6 }}>
                {draft.tag}
              </span>
            )}
            {draft.body}
            <span className="tz-caret">▍</span>
          </div>
        )}
        {!reasoning && !draft.body && (
          <span className="muted">
            等待首字…<span className="tz-caret">▍</span>
          </span>
        )}
      </div>

      {!pinned && (
        <button
          type="button"
          onClick={jumpBottom}
          style={{
            position: "absolute",
            right: 14,
            bottom: 8,
            border: "1px solid var(--line)",
            borderRadius: 999,
            background: "var(--surface)",
            color: "var(--accent-deep)",
            fontSize: 11,
            padding: "2px 9px",
            cursor: "pointer",
            boxShadow: "0 4px 12px rgba(20,20,19,0.12)",
          }}
        >
          ↓ 跟随最新
        </button>
      )}
    </motion.div>
  );
}
