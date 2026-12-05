import { animate, motion, useMotionValue, useTransform } from "motion/react";
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Odometer } from "./motion";

export interface Series {
  id: string;
  label: string;
  color: string;
  values: (number | null)[];
}

/**
 * Line chart with horizontal scrubbing. The cursor magnetically snaps to the nearest
 * data column (spring), and the header odometer rolls to the value under the cursor.
 */
export function ScrubChart({
  series,
  xLabels,
  focusId,
  onFocus,
  height = 168,
  yMax = 100,
  unit = "",
}: {
  series: Series[];
  xLabels: string[];
  focusId: string | null;
  onFocus?: (id: string) => void;
  height?: number;
  yMax?: number;
  unit?: string;
}) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(320);
  useLayoutEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(160, e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const n = xLabels.length;
  const padL = 8;
  const padR = 8;
  const padT = 8;
  const padB = 18;
  const innerW = w - padL - padR;
  const innerH = height - padT - padB;
  const xAt = (i: number) => padL + (n <= 1 ? innerW / 2 : (i / (n - 1)) * innerW);
  const yAt = (v: number) => padT + innerH - (Math.max(0, Math.min(yMax, v)) / yMax) * innerH;

  const [idx, setIdx] = useState(Math.max(0, n - 1));
  const [pinned, setPinned] = useState(false);
  useEffect(() => {
    if (!pinned) setIdx(Math.max(0, n - 1));
  }, [n, pinned]);

  const cx = useMotionValue(xAt(idx));
  useEffect(() => {
    const c = animate(cx, xAt(idx), { type: "spring", stiffness: 420, damping: 30 });
    return () => c.stop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [idx, w, n]);
  const cxLabel = useTransform(cx, (v) => Math.min(Math.max(v, 30), w - 30));

  const focus = series.find((s) => s.id === focusId) ?? series[0];
  const fv = focus ? focus.values[Math.min(idx, focus.values.length - 1)] ?? 0 : 0;

  const paths = useMemo(
    () =>
      series.map((s) => {
        let d = "";
        let pen = false;
        s.values.forEach((v, i) => {
          if (v == null) {
            pen = false;
            return;
          }
          // smooth via midpoint cubic
          const x = xAt(i);
          const y = yAt(v);
          if (!pen) {
            d += `M${x},${y}`;
            pen = true;
          } else {
            const px = xAt(i - 1);
            const py = yAt(s.values[i - 1] ?? v);
            const mx = (px + x) / 2;
            d += ` C${mx},${py} ${mx},${y} ${x},${y}`;
          }
        });
        return { id: s.id, color: s.color, d };
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [series, w, height, n],
  );

  const pick = (clientX: number) => {
    const el = boxRef.current;
    if (!el || n === 0) return;
    const r = el.getBoundingClientRect();
    const t = (clientX - r.left - padL) / innerW;
    const i = Math.round(Math.max(0, Math.min(1, t)) * (n - 1));
    if (i !== idx) setIdx(i);
  };

  if (!n || !series.length) return <div className="empty">暂无心智数据</div>;

  return (
    <div>
      <div className="row between" style={{ padding: "0 2px 8px", alignItems: "flex-end" }}>
        <div className="col" style={{ gap: 2 }}>
          <span className="muted" style={{ fontSize: 11.5 }}>
            {focus?.label} · {xLabels[idx]}
          </span>
          <Odometer value={Math.round(fv)} size={30} suffix={unit} style={{ fontWeight: 650, color: focus?.color }} />
        </div>
        {pinned && (
          <button className="btn xs ghost" onClick={() => setPinned(false)}>
            跟随最新
          </button>
        )}
      </div>
      <div
        ref={boxRef}
        style={{ position: "relative", height, touchAction: "pan-y", cursor: "ew-resize" }}
        onPointerDown={(e) => {
          (e.target as Element).setPointerCapture?.(e.pointerId);
          setPinned(true);
          pick(e.clientX);
        }}
        onPointerMove={(e) => {
          if (e.buttons || e.pointerType === "mouse") {
            if (e.buttons) setPinned(true);
            if (e.buttons || pinned) pick(e.clientX);
          }
        }}
      >
        <svg width={w} height={height} style={{ display: "block", overflow: "visible" }}>
          {[0, 0.25, 0.5, 0.75, 1].map((g) => (
            <line key={g} x1={padL} x2={w - padR} y1={yAt(g * yMax)} y2={yAt(g * yMax)} stroke="rgba(15,23,42,0.06)" />
          ))}
          {paths.map((p) => (
            <motion.path
              key={p.id}
              d={p.d}
              fill="none"
              stroke={p.color}
              strokeWidth={p.id === focus?.id ? 2.6 : 1.2}
              strokeLinecap="round"
              initial={false}
              animate={{ opacity: p.id === focus?.id ? 1 : 0.28 }}
              style={{ cursor: "pointer", filter: p.id === focus?.id ? `drop-shadow(0 0 6px ${p.color}66)` : undefined }}
              onClick={() => onFocus?.(p.id)}
            />
          ))}
          <motion.line x1={cx} x2={cx} y1={padT} y2={padT + innerH} stroke="rgba(15,23,42,0.3)" strokeDasharray="3 4" />
          {series.map((s) => {
            const v = s.values[idx];
            if (v == null) return null;
            const isF = s.id === focus?.id;
            return (
              <motion.circle
                key={s.id}
                cx={cx}
                r={isF ? 5 : 3}
                fill={isF ? s.color : "var(--surface)"}
                stroke={s.color}
                strokeWidth={2}
                initial={false}
                animate={{ cy: yAt(v), opacity: isF ? 1 : 0.6 }}
                transition={{ type: "spring", stiffness: 380, damping: 26 }}
              />
            );
          })}
        </svg>
        {n > 1 && idx > Math.min(2, n - 1) && (
          <div className="mono" style={{ position: "absolute", bottom: 0, left: padL, fontSize: 10.5, color: "var(--tx-3)", pointerEvents: "none" }}>
            {xLabels[0]}
          </div>
        )}
        {n > 1 && idx < n - 3 && (
          <div className="mono" style={{ position: "absolute", bottom: 0, right: padR, fontSize: 10.5, color: "var(--tx-3)", pointerEvents: "none" }}>
            {xLabels[n - 1]}
          </div>
        )}
        <motion.div
          className="mono"
          style={{
            position: "absolute",
            bottom: 0,
            x: cxLabel,
            translateX: "-50%",
            fontSize: 10.5,
            color: "var(--tx-2)",
            pointerEvents: "none",
            whiteSpace: "nowrap",
          }}
        >
          {xLabels[idx]}
        </motion.div>
      </div>
    </div>
  );
}

export function Legend({ series, focusId, onFocus }: { series: Series[]; focusId: string | null; onFocus: (id: string) => void }) {
  return (
    <div className="row wrap" style={{ gap: 6, marginTop: 10 }}>
      {series.map((s) => (
        <button
          key={s.id}
          className="pill"
          onClick={() => onFocus(s.id)}
          style={{
            cursor: "pointer",
            borderColor: s.id === focusId ? s.color : undefined,
            color: s.id === focusId ? "var(--tx-0)" : undefined,
          }}
        >
          <i className="dot" style={{ color: s.color }} />
          {s.label}
        </button>
      ))}
    </div>
  );
}

export type { Series as ChartSeries };
export default React.memo(ScrubChart);
