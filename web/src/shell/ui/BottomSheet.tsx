import { animate, motion, useDragControls, useMotionValue, useTransform } from "motion/react";
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

/** collapsed height: grab handle + one row of compact controls */
export const SHEET_PEEK = 46;

/**
 * Bottom sheet with rubber-band overscroll and velocity-projected snapping.
 * `snaps` are visible heights (px or fraction of viewport height), ascending.
 */
export function BottomSheet({
  snaps = [SHEET_PEEK, 0.46, 0.88],
  index,
  onIndexChange,
  header,
  children,
  maxWidth = 1120,
}: {
  snaps?: number[];
  index: number;
  onIndexChange: (i: number) => void;
  header: React.ReactNode;
  children: React.ReactNode;
  maxWidth?: number;
}) {
  const [vh, setVh] = useState(() => window.innerHeight);
  useLayoutEffect(() => {
    const on = () => setVh(window.innerHeight);
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  const heights = snaps.map((s) => (s <= 1 ? Math.round(s * vh) : s));
  const full = heights[heights.length - 1];
  const yFor = useCallback((i: number) => full - heights[Math.max(0, Math.min(heights.length - 1, i))], [full, heights]);

  const y = useMotionValue(yFor(index));
  const controls = useDragControls();
  const dragging = useRef(false);

  useEffect(() => {
    if (dragging.current) return;
    const c = animate(y, yFor(index), { type: "spring", stiffness: 300, damping: 34, mass: 0.9 });
    return () => c.stop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [index, full]);

  const scrimOpacity = useTransform(y, [0, full - heights[0]], [0.7, 0]);
  const radius = useTransform(y, [0, 40], [20, 28]);

  return (
    <>
      <motion.div
        className="scrim"
        style={{ opacity: scrimOpacity, pointerEvents: index > 0 ? "auto" : "none", zIndex: 60 }}
        onClick={() => onIndexChange(0)}
      />
      <motion.div
        className="panel"
        drag="y"
        dragListener={false}
        dragControls={controls}
        dragConstraints={{ top: 0, bottom: full - heights[0] }}
        dragElastic={{ top: 0.12, bottom: 0.25 }}
        dragMomentum={false}
        onDragStart={() => (dragging.current = true)}
        onDragEnd={(_, info) => {
          dragging.current = false;
          // project the release point forward along its velocity, then snap to nearest anchor
          const projected = y.get() + info.velocity.y * 0.2;
          let best = 0;
          let bestD = Infinity;
          heights.forEach((_, i) => {
            const d = Math.abs(yFor(i) - projected);
            if (d < bestD) {
              bestD = d;
              best = i;
            }
          });
          animate(y, yFor(best), { type: "spring", stiffness: 300, damping: 30, velocity: info.velocity.y });
          if (best !== index) onIndexChange(best);
        }}
        style={{
          y,
          position: "fixed",
          left: 0,
          right: 0,
          bottom: 0,
          margin: "0 auto",
          width: `min(${maxWidth}px, calc(100vw - 24px))`,
          height: full,
          zIndex: 70,
          borderBottomLeftRadius: 0,
          borderBottomRightRadius: 0,
          borderTopLeftRadius: radius,
          borderTopRightRadius: radius,
          display: "flex",
          flexDirection: "column",
          background: "linear-gradient(180deg, #ffffff, #f6f8fd)",
          boxShadow: "0 -12px 50px -18px rgba(15,23,42,0.28)",
          touchAction: "none",
        }}
      >
        <div
          onPointerDown={(e) => controls.start(e)}
          style={{ cursor: "grab", padding: "5px 16px 6px", flex: "none", touchAction: "none" }}
          onDoubleClick={() => onIndexChange(index === heights.length - 1 ? 0 : heights.length - 1)}
        >
          <div style={{ width: 40, height: 4, borderRadius: 4, background: "rgba(20,20,19,0.18)", margin: "0 auto 5px" }} />
          {header}
        </div>
        <div className="scroll" style={{ flex: 1, padding: "0 18px 24px", touchAction: "pan-y" }}>
          {children}
        </div>
      </motion.div>
    </>
  );
}
