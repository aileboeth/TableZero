import { AnimatePresence, motion } from "motion/react";
import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { spring } from "./motion";

/* ─────────────── Fluid-morph capsule → panel ─────────────── */
export function MorphCapsule({
  id,
  label,
  open,
  onOpenChange,
  children,
  align = "right",
  panelWidth = 420,
  className = "",
}: {
  id: string;
  label: React.ReactNode;
  open: boolean;
  onOpenChange: (v: boolean) => void;
  children: React.ReactNode;
  align?: "left" | "right";
  panelWidth?: number;
  className?: string;
}) {
  useEffect(() => {
    if (!open) return;
    const on = (e: KeyboardEvent) => e.key === "Escape" && onOpenChange(false);
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [open, onOpenChange]);

  return (
    <div style={{ position: "relative", display: "inline-block" }} className={className}>
      <AnimatePresence>
        {open && (
          <motion.div
            key="scrim"
            className="scrim"
            style={{ zIndex: 90 }}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => onOpenChange(false)}
          />
        )}
      </AnimatePresence>
      {/* placeholder keeps layout stable while the capsule is morphed away */}
      <div style={{ visibility: open ? "hidden" : "visible" }}>
        {!open && (
          <motion.button
            layoutId={`morph-${id}`}
            className="btn primary"
            style={{ borderRadius: 10, height: 38, padding: "0 16px" }}
            transition={spring.fluid}
            whileTap={{ scale: 0.96 }}
            onClick={() => onOpenChange(true)}
          >
            <motion.span layout="position" className="row" style={{ gap: 8 }}>
              {label}
            </motion.span>
          </motion.button>
        )}
        {open && <div className="btn" style={{ height: 38, padding: "0 16px", opacity: 0 }}>{label}</div>}
      </div>
      <AnimatePresence>
        {open && (
          <motion.div
            layoutId={`morph-${id}`}
            className="panel"
            transition={spring.fluid}
            style={{
              position: "absolute",
              top: 0,
              [align]: 0,
              width: panelWidth,
              maxWidth: "calc(100vw - 32px)",
              borderRadius: 18,
              zIndex: 100,
              overflow: "hidden",
              background: "var(--elev-tint)",
              boxShadow: "var(--shadow-2)",
            }}
          >
            <motion.div
              initial={{ opacity: 0, y: 6, filter: "blur(4px)" }}
              animate={{ opacity: 1, y: 0, filter: "blur(0px)", transition: { delay: 0.12, duration: 0.25 } }}
              exit={{ opacity: 0, transition: { duration: 0.08 } }}
            >
              {children}
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/* ─────────────── Modal (spring pop) ─────────────── */
export function Modal({
  open,
  onClose,
  children,
  width = 720,
  title,
}: {
  open: boolean;
  onClose: () => void;
  children: React.ReactNode;
  width?: number;
  title?: React.ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const on = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [open, onClose]);
  return (
    <AnimatePresence>
      {open && (
        <>
          <motion.div className="scrim" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose} />
          <div style={{ position: "fixed", inset: 0, display: "grid", placeItems: "center", zIndex: 81, pointerEvents: "none" }}>
            <motion.div
              className="panel"
              role="dialog"
              initial={{ opacity: 0, scale: 0.92, y: 20 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.96, y: 10, transition: { duration: 0.15 } }}
              transition={spring.bouncy}
              style={{
                width: `min(${width}px, calc(100vw - 32px))`,
                maxHeight: "calc(100vh - 48px)",
                display: "flex",
                flexDirection: "column",
                pointerEvents: "auto",
                background: "var(--elev-tint)",
                boxShadow: "var(--shadow-2)",
              }}
            >
              {title && (
                <div className="row between" style={{ padding: "18px 20px 6px" }}>
                  <div style={{ fontSize: 17, fontWeight: 650 }}>{title}</div>
                  <button className="btn ghost sm icon" onClick={onClose} aria-label="关闭">
                    ✕
                  </button>
                </div>
              )}
              <div className="scroll" style={{ padding: "8px 20px 20px" }}>
                {children}
              </div>
            </motion.div>
          </div>
        </>
      )}
    </AnimatePresence>
  );
}

/* ─────────────── Toasts ─────────────── */
type ToastT = { id: number; text: string; kind: "ok" | "err" };
const ToastCtx = createContext<(text: string, kind?: "ok" | "err") => void>(() => undefined);
export const useToast = () => useContext(ToastCtx);

export function ToastHost({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<ToastT[]>([]);
  const push = useCallback((text: string, kind: "ok" | "err" = "ok") => {
    const id = Date.now() + Math.random();
    setItems((x) => [...x.slice(-3), { id, text, kind }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), kind === "err" ? 5200 : 2600);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toast-host">
        <AnimatePresence>
          {items.map((t) => (
            <motion.div
              key={t.id}
              layout
              className={`toast glass ${t.kind === "err" ? "err" : ""}`}
              initial={{ opacity: 0, y: -16, scale: 0.9 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -10, scale: 0.95 }}
              transition={spring.bouncy}
            >
              {t.text}
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
    </ToastCtx.Provider>
  );
}

/* ─────────────── Avatar ─────────────── */
export function Avatar({
  name,
  color,
  size,
  dead,
  title,
  ring,
}: {
  name: string;
  color: string;
  size?: "sm" | "lg";
  dead?: boolean;
  title?: string;
  ring?: string;
}) {
  const ch = (name || "?").trim().charAt(0).toUpperCase();
  return (
    <span
      className={`avatar ${size ?? ""} ${dead ? "dead" : ""}`}
      style={{ ["--c" as any]: color, outline: ring ? `2px solid ${ring}` : undefined, outlineOffset: ring ? 2 : undefined }}
      title={title ?? name}
    >
      {ch}
    </span>
  );
}

/** three animated bars: "this seat is being read aloud right now" */
export function SpeakingWave({ color, title = "正在播报" }: { color?: string; title?: string }) {
  return (
    <span className="tz-wave" style={{ color: color ?? "var(--accent)" }} title={title} aria-label={title}>
      <i />
      <i />
      <i />
    </span>
  );
}

/* ─────────────── Copy block ─────────────── */
export function CopyBlock({ text, label, compact }: { text: string; label?: string; compact?: boolean }) {
  const toast = useToast();
  const [done, setDone] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    setDone(true);
    toast("已复制到剪贴板");
    setTimeout(() => setDone(false), 1400);
  };
  return (
    <div style={{ position: "relative" }}>
      {label && <div className="field-label" style={{ marginBottom: 6 }}>{label}</div>}
      <div className="code" style={compact ? { maxHeight: 90 } : undefined}>
        {text}
      </div>
      <motion.button
        className="btn sm"
        style={{ position: "absolute", right: 8, top: label ? 30 : 8 }}
        whileTap={{ scale: 0.94 }}
        onClick={copy}
      >
        <AnimatePresence mode="wait" initial={false}>
          <motion.span
            key={done ? "y" : "n"}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.14 }}
          >
            {done ? "✓ 已复制" : "复制"}
          </motion.span>
        </AnimatePresence>
      </motion.button>
    </div>
  );
}

/* ─────────────── media query hook ─────────────── */
export function useMediaQuery(q: string) {
  const [m, setM] = useState(() => window.matchMedia(q).matches);
  useEffect(() => {
    const mq = window.matchMedia(q);
    const on = () => setM(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [q]);
  return m;
}

/* ─────────────── tick hook for live timers ─────────────── */
export function useNow(intervalMs = 1000) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}

export function fmtDuration(sec: number) {
  if (!Number.isFinite(sec) || sec < 0) return "—";
  const s = Math.floor(sec);
  const m = Math.floor(s / 60);
  if (m >= 60) return `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}m`;
  return m ? `${m}:${String(s % 60).padStart(2, "0")}` : `${s}s`;
}

export function fmtTokens(n: number) {
  if (!n) return "0";
  if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
  return String(n);
}

export function relTime(iso: string | null | undefined) {
  if (!iso) return "";
  const d = (Date.now() - Date.parse(iso)) / 1000;
  if (d < 60) return "刚刚";
  if (d < 3600) return `${Math.floor(d / 60)} 分钟前`;
  if (d < 86400) return `${Math.floor(d / 3600)} 小时前`;
  return `${Math.floor(d / 86400)} 天前`;
}
