import {
  animate,
  motion,
  useMotionTemplate,
  useMotionValue,
  useSpring,
  useTransform,
  type HTMLMotionProps,
  type Transition,
  type Variants,
} from "motion/react";
import React, { forwardRef, useEffect, useRef, useState } from "react";

/* ─────────────── spring vocabulary ─────────────── */
export const spring = {
  /** snappy UI response */
  snappy: { type: "spring", stiffness: 520, damping: 34, mass: 0.8 } as Transition,
  /** soft settle with slight overshoot (release / pop) */
  bouncy: { type: "spring", stiffness: 420, damping: 14, mass: 0.7 } as Transition,
  /** heavily-damped fluid curve for size/radius morphs */
  fluid: { type: "spring", stiffness: 190, damping: 30, mass: 1.05 } as Transition,
  /** shared-element / page container */
  page: { type: "spring", stiffness: 210, damping: 32, mass: 1 } as Transition,
  /** gentle cascade item */
  cascade: { type: "spring", stiffness: 340, damping: 22, mass: 0.75 } as Transition,
};

/* ─────────────── 1. Press button: scale(.96) + inner shadow, overshoot on release ─────────────── */
type BtnProps = HTMLMotionProps<"button"> & {
  variant?: "primary" | "danger" | "ghost" | "default";
  size?: "xs" | "sm" | "md";
  icon?: boolean;
};
export const Btn = forwardRef<HTMLButtonElement, BtnProps>(function Btn(
  { variant = "default", size = "md", icon, className = "", children, disabled, ...rest },
  ref,
) {
  const [pressed, setPressed] = useState(false);
  const cls = ["btn", variant !== "default" ? variant : "", size !== "md" ? size : "", icon ? "icon" : "", className]
    .filter(Boolean)
    .join(" ");
  return (
    <motion.button
      ref={ref}
      className={cls}
      disabled={disabled}
      data-pressed={pressed}
      onTapStart={() => !disabled && setPressed(true)}
      onTap={() => setPressed(false)}
      onTapCancel={() => setPressed(false)}
      whileTap={disabled ? undefined : { scale: 0.96, transition: { type: "spring", stiffness: 900, damping: 40 } }}
      // release goes back through a low-damping spring → slight overshoot
      transition={{ type: "spring", stiffness: 520, damping: 11, mass: 0.6 }}
      {...rest}
    >
      {children}
    </motion.button>
  );
});

/* ─────────────── 2. Tilt card: 3D perspective follow + radial sheen, spring return ─────────────── */
export function TiltCard({
  children,
  className = "",
  style,
  max = 9,
  glare = true,
  onClick,
  layoutId,
  ...rest
}: {
  children: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
  max?: number;
  glare?: boolean;
  onClick?: () => void;
  layoutId?: string;
} & Omit<HTMLMotionProps<"div">, "children" | "style" | "onClick">) {
  const ref = useRef<HTMLDivElement>(null);
  const px = useMotionValue(0.5);
  const py = useMotionValue(0.5);
  const hover = useMotionValue(0);
  const sp = { stiffness: 260, damping: 18, mass: 0.6 };
  const rx = useSpring(useTransform(py, [0, 1], [max, -max]), sp);
  const ry = useSpring(useTransform(px, [0, 1], [-max, max]), sp);
  const gx = useSpring(useTransform(px, (v) => v * 100), { stiffness: 300, damping: 30 });
  const gy = useSpring(useTransform(py, (v) => v * 100), { stiffness: 300, damping: 30 });
  const hv = useSpring(hover, { stiffness: 200, damping: 24 });
  const sheen = useMotionTemplate`radial-gradient(520px circle at ${gx}% ${gy}%, rgba(255,255,255,0.95), rgba(255,255,255,0.25) 30%, transparent 55%)`;
  const glareBg = useMotionTemplate`radial-gradient(280px circle at ${gx}% ${gy}%, rgba(255,255,255,0.7), rgba(217,119,87,0.06) 50%, transparent 72%)`;
  const reflectAngle = useTransform(px, [0, 1], [100, 160]);
  const reflect = useMotionTemplate`linear-gradient(${reflectAngle}deg, transparent 32%, rgba(255,255,255,0.45) 46%, rgba(245,227,218,0.35) 50%, transparent 64%)`;
  const sheenOpacity = useTransform(hv, [0, 1], [0, 0.55]);

  const set = (clientX: number, clientY: number) => {
    const el = ref.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    px.set(Math.min(1, Math.max(0, (clientX - r.left) / r.width)));
    py.set(Math.min(1, Math.max(0, (clientY - r.top) / r.height)));
  };
  const reset = () => {
    px.set(0.5);
    py.set(0.5);
    hover.set(0);
  };

  return (
    <motion.div
      ref={ref}
      layoutId={layoutId}
      className={className}
      onPointerMove={(e) => {
        hover.set(1);
        set(e.clientX, e.clientY);
      }}
      onPointerDown={(e) => set(e.clientX, e.clientY)}
      onPointerLeave={reset}
      onPointerCancel={reset}
      onPointerUp={(e) => e.pointerType !== "mouse" && reset()}
      onClick={onClick}
      style={{ ...style, rotateX: rx, rotateY: ry, transformPerspective: 900, transformStyle: "preserve-3d" }}
      {...rest}
    >
      {children}
      {glare && (
        <>
          <motion.div className="tilt-sheen" style={{ background: sheen, opacity: sheenOpacity }} />
          <motion.div className="tilt-glare" style={{ background: glareBg, opacity: hv }} />
          <motion.div className="tilt-glare" style={{ background: reflect, opacity: hv }} />
        </>
      )}
    </motion.div>
  );
}

/* ─────────────── 3. Odometer / ticker: each digit rolls on a spring ─────────────── */
function Digit({ d, h }: { d: number; h: number }) {
  const y = useSpring(-d * h, { stiffness: 210, damping: 24, mass: 0.7 });
  useEffect(() => {
    y.set(-d * h);
  }, [d, h, y]);
  return (
    <span aria-hidden style={{ display: "inline-block", height: h, overflow: "hidden", position: "relative", width: "0.62em" }}>
      <motion.span style={{ y, display: "flex", flexDirection: "column", position: "absolute", left: 0, right: 0 }}>
        {Array.from({ length: 10 }, (_, i) => (
          <span key={i} style={{ height: h, lineHeight: `${h}px`, textAlign: "center" }}>
            {i}
          </span>
        ))}
      </motion.span>
    </span>
  );
}

export function Odometer({
  value,
  decimals = 0,
  size = 28,
  prefix,
  suffix,
  className = "",
  style,
  group = false,
}: {
  value: number;
  decimals?: number;
  size?: number;
  prefix?: string;
  suffix?: string;
  className?: string;
  style?: React.CSSProperties;
  group?: boolean;
}) {
  const safe = Number.isFinite(value) ? value : 0;
  let str = Math.abs(safe).toFixed(decimals);
  if (group) {
    const [i, f] = str.split(".");
    str = i.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (f !== undefined ? "." + f : "");
  }
  const h = Math.round(size * 1.12);
  return (
    <span
      className={"num " + className}
      style={{ display: "inline-flex", alignItems: "center", fontSize: size, height: h, lineHeight: `${h}px`, ...style }}
      aria-label={`${prefix ?? ""}${safe.toFixed(decimals)}${suffix ?? ""}`}
    >
      {safe < 0 && "-"}
      {prefix}
      {str.split("").map((ch, i) =>
        /\d/.test(ch) ? (
          <Digit key={str.length - i} d={Number(ch)} h={h} />
        ) : (
          <span key={`s${str.length - i}`} style={{ display: "inline-block", width: ch === "." || ch === "," ? "0.3em" : undefined }}>
            {ch}
          </span>
        ),
      )}
      {suffix && <span style={{ marginLeft: "0.15em", fontSize: "0.55em", opacity: 0.6 }}>{suffix}</span>}
    </span>
  );
}

/* ─────────────── 4. Stagger cascade list ─────────────── */
export const cascadeParent: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.045, delayChildren: 0.04 } },
};
export const cascadeChild: Variants = {
  hidden: { opacity: 0, y: 18, scale: 0.985 },
  show: { opacity: 1, y: 0, scale: 1, transition: spring.cascade },
};
export function Cascade({
  children,
  className,
  style,
  as = "div",
}: {
  children: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
  as?: "div" | "ul";
}) {
  const C = as === "ul" ? motion.ul : motion.div;
  return (
    <C className={className} style={style} variants={cascadeParent} initial="hidden" animate="show">
      {children}
    </C>
  );
}
export function CascadeItem({
  children,
  className,
  style,
  ...rest
}: { children: React.ReactNode; className?: string; style?: React.CSSProperties } & HTMLMotionProps<"div">) {
  return (
    <motion.div className={className} style={style} variants={cascadeChild} {...rest}>
      {children}
    </motion.div>
  );
}

/* ─────────────── 5. Conic gradient border with breathing backlight ─────────────── */
export function ConicFrame({
  children,
  className = "",
  style,
  quiet,
  radius = 24,
}: {
  children: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
  quiet?: boolean;
  radius?: number;
}) {
  return (
    <div className={`conic-wrap ${quiet ? "quiet" : ""} ${className}`} style={{ borderRadius: radius, ...style }}>
      <div className="backlight" />
      {children}
    </div>
  );
}

/* ─────────────── chips & segmented control with sliding fill ─────────────── */
export function Chip({
  active,
  onClick,
  children,
  disabled,
  layoutGroup,
  title,
  style,
}: {
  active?: boolean;
  onClick?: () => void;
  children: React.ReactNode;
  disabled?: boolean;
  layoutGroup?: string;
  title?: string;
  style?: React.CSSProperties;
}) {
  return (
    <motion.button
      type="button"
      className="chip"
      aria-pressed={!!active}
      onClick={onClick}
      disabled={disabled}
      title={title}
      style={style}
      whileTap={{ scale: 0.95 }}
      transition={spring.bouncy}
    >
      {active && (
        <motion.i
          className="chip-bg"
          layoutId={layoutGroup ? `chip-${layoutGroup}` : undefined}
          transition={spring.snappy}
          initial={layoutGroup ? false : { opacity: 0, scale: 0.8 }}
          animate={{ opacity: 1, scale: 1 }}
        />
      )}
      <span>{children}</span>
    </motion.button>
  );
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  id,
}: {
  value: T;
  options: { value: T; label: React.ReactNode }[];
  onChange: (v: T) => void;
  id: string;
}) {
  return (
    <div className="seg" role="group">
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={value === o.value} onClick={() => onChange(o.value)}>
          {value === o.value && <motion.i className="seg-bg" layoutId={`seg-${id}`} transition={spring.snappy} />}
          <span>{o.label}</span>
        </button>
      ))}
    </div>
  );
}

export function Toggle({ checked, onChange }: { checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <button type="button" className="toggle" role="switch" aria-checked={checked} onClick={() => onChange(!checked)}>
      <motion.i className="knob" animate={{ x: checked ? 16 : 0 }} transition={spring.bouncy} />
    </button>
  );
}

/* ─────────────── animated number helper for bars ─────────────── */
export function useSpringValue(target: number, cfg = { stiffness: 180, damping: 26 }) {
  const mv = useMotionValue(target);
  useEffect(() => {
    const c = animate(mv, target, { type: "spring", ...cfg });
    return () => c.stop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target]);
  return mv;
}

export function Bar({ value, color = "var(--accent)", height = 6, track = "var(--track)" }: { value: number; color?: string; height?: number; track?: string }) {
  const v = Math.max(0, Math.min(1, value));
  return (
    <div style={{ height, borderRadius: height, background: track, overflow: "hidden" }}>
      <motion.div
        style={{ height: "100%", borderRadius: height, background: color, transformOrigin: "0 50%" }}
        initial={{ scaleX: 0 }}
        animate={{ scaleX: v }}
        transition={spring.fluid}
      />
    </div>
  );
}
