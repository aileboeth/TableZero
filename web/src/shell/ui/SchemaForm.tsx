import { AnimatePresence, motion } from "motion/react";
import React from "react";
import type { JsonSchema } from "../api/types";
import { Chip, Toggle, spring } from "./motion";

export interface SeatOption {
  seat_id: string;
  display_name: string;
  avatar_color: string;
  disabled?: boolean;
}

export interface FormLabels {
  fields?: Record<string, string>;
  enums?: Record<string, string>;
  placeholders?: Record<string, string>;
}

export interface SchemaFormProps {
  schema: JsonSchema;
  value: Record<string, unknown>;
  onChange: (v: Record<string, unknown>) => void;
  seats?: SeatOption[];
  labels?: FormLabels;
  hidden?: string[];
  order?: string[];
  /** narrow enum options for a field given current values */
  enumFilter?: (field: string, options: unknown[], values: Record<string, unknown>) => unknown[];
  visibleIf?: (field: string, values: Record<string, unknown>) => boolean;
  renderField?: (field: string, ctx: { value: unknown; set: (v: unknown) => void; schema: JsonSchema; values: Record<string, unknown> }) => React.ReactNode | undefined;
  idPrefix?: string;
  dense?: boolean;
}

function types(s: JsonSchema): string[] {
  if (Array.isArray(s.type)) return s.type;
  if (s.type) return [s.type];
  if (s.anyOf) return s.anyOf.flatMap((x) => types(x));
  if (s.enum) return [typeof s.enum.find((x) => x !== null)];
  return ["string"];
}

function enumOf(s: JsonSchema): unknown[] | undefined {
  if (s.enum) return s.enum;
  if (s.anyOf) {
    const all = s.anyOf.flatMap((x) => x.enum ?? (types(x).includes("null") ? [null] : []));
    return all.length ? all : undefined;
  }
  return undefined;
}

function resolveRef(root: JsonSchema, s: JsonSchema): JsonSchema {
  if (s.$ref && root.$defs) {
    const key = s.$ref.split("/").pop()!;
    return { ...root.$defs[key], ...s, $ref: undefined };
  }
  return s;
}

export function schemaDefaults(schema: JsonSchema): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, raw] of Object.entries(schema.properties ?? {})) {
    const s = resolveRef(schema, raw);
    if (s.default !== undefined) out[k] = s.default;
  }
  return out;
}

const shortDesc = (d?: string) => (d ? d.replace(/[（(].*?[)）]/g, "").split(/[。.;；]/)[0] : "");

/** Human label for a config field and value, e.g. "停电冻结任务：开" (for summaries of overrides). */
export function describeSetting(schema: JsonSchema, key: string, value: unknown, labels?: FormLabels): string {
  const raw = schema.properties?.[key];
  const s = raw ? resolveRef(schema, raw) : ({} as JsonSchema);
  const label = labels?.fields?.[key] ?? s.title ?? (shortDesc(s.description) || key);
  let shown: string;
  if (typeof value === "boolean") shown = value ? "开" : "关";
  else if (value === null || value === undefined) shown = "无";
  else shown = labels?.enums?.[`${key}.${String(value)}`] ?? labels?.enums?.[String(value)] ?? String(value);
  return `${label}：${shown}`;
}

export function isSeatField(name: string) {
  return /(^|_)seat(_|$)|seat_id|target|^seat_[ab]$|audience|vote/.test(name);
}

export function SchemaForm({
  schema,
  value,
  onChange,
  seats = [],
  labels,
  hidden = [],
  order,
  enumFilter,
  visibleIf,
  renderField,
  idPrefix = "f",
  dense,
}: SchemaFormProps) {
  const props = schema.properties ?? {};
  const keys = Object.keys(props)
    .filter((k) => !hidden.includes(k))
    .sort((a, b) => {
      if (!order) return 0;
      const ia = order.indexOf(a);
      const ib = order.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
    });
  const req = new Set(schema.required ?? []);
  const set = (k: string, v: unknown) => {
    const next = { ...value };
    if (v === undefined || v === "") delete next[k];
    else next[k] = v;
    onChange(next);
  };

  return (
    <div className="col" style={{ gap: dense ? 12 : 16 }}>
      <AnimatePresence initial={false}>
        {keys.map((k) => {
          if (visibleIf && !visibleIf(k, value)) return null;
          const s = resolveRef(schema, props[k]);
          const label = labels?.fields?.[k] ?? s.title ?? (shortDesc(s.description) || k);
          const custom = renderField?.(k, { value: value[k], set: (v) => set(k, v), schema: s, values: value });
          return (
            <motion.div
              key={k}
              layout="position"
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: "auto" }}
              exit={{ opacity: 0, height: 0 }}
              transition={spring.fluid}
              style={{ overflow: "visible" }}
            >
              <div className="field">
                <div className="field-label">
                  {label}
                  {req.has(k) && <span style={{ color: "var(--danger)" }}>*</span>}
                  {s.description && !s.description.startsWith(label) && s.description.length <= 46 && (
                    <span className="hint ellipsis" title={s.description} style={{ maxWidth: 360 }}>
                      {s.description}
                    </span>
                  )}
                </div>
                {custom !== undefined ? custom : <FieldInput name={k} s={s} value={value[k]} set={(v) => set(k, v)} seats={seats} labels={labels} enumFilter={enumFilter} values={value} gid={`${idPrefix}-${k}`} />}
              </div>
            </motion.div>
          );
        })}
      </AnimatePresence>
    </div>
  );
}

function FieldInput({
  name,
  s,
  value,
  set,
  seats,
  labels,
  enumFilter,
  values,
  gid,
}: {
  name: string;
  s: JsonSchema;
  value: unknown;
  set: (v: unknown) => void;
  seats: SeatOption[];
  labels?: FormLabels;
  enumFilter?: SchemaFormProps["enumFilter"];
  values: Record<string, unknown>;
  gid: string;
}) {
  const t = types(s);
  let en = enumOf(s);
  if (en && enumFilter) en = enumFilter(name, en, values);
  const seatMap = new Map(seats.map((x) => [x.seat_id, x]));
  const enumLabel = (o: unknown) => {
    if (o === null) return "不选";
    const str = String(o);
    if (seatMap.has(str)) return null;
    return labels?.enums?.[`${name}.${str}`] ?? labels?.enums?.[str] ?? str;
  };

  if (en) {
    const opts = en;
    if (opts.length > 10) {
      return (
        <select className="select" value={value == null ? "" : String(value)} onChange={(e) => set(e.target.value || undefined)}>
          <option value="">—</option>
          {opts.filter((o) => o !== null).map((o) => (
            <option key={String(o)} value={String(o)}>
              {seatMap.get(String(o))?.display_name ?? enumLabel(o)}
            </option>
          ))}
        </select>
      );
    }
    return (
      <div className="row wrap" style={{ gap: 6 }}>
        {opts.map((o) => {
          const seat = o != null ? seatMap.get(String(o)) : undefined;
          const active = (value ?? null) === o;
          return (
            <Chip key={String(o)} active={active} layoutGroup={gid} onClick={() => set(o === null ? undefined : o)} disabled={seat?.disabled}>
              {seat ? (
                <>
                  <i className="dot" style={{ color: seat.avatar_color }} />
                  {seat.display_name}
                </>
              ) : (
                enumLabel(o)
              )}
            </Chip>
          );
        })}
      </div>
    );
  }

  if (t.includes("boolean")) {
    return <Toggle checked={!!value} onChange={(v) => set(v)} />;
  }

  if (t.includes("integer") || t.includes("number")) {
    const isInt = t.includes("integer");
    const min = s.minimum;
    const max = s.maximum;
    const v = typeof value === "number" ? value : (s.default as number | undefined);
    if (min !== undefined && max !== undefined && max - min <= 100) {
      return (
        <div className="row" style={{ gap: 12 }}>
          <input
            className="range"
            type="range"
            min={min}
            max={max}
            step={isInt ? 1 : (max - min) / 100}
            value={v ?? min}
            onChange={(e) => set(isInt ? parseInt(e.target.value) : parseFloat(e.target.value))}
          />
          <span className="num mono" style={{ minWidth: 36, textAlign: "right" }}>
            {v ?? "—"}
          </span>
        </div>
      );
    }
    return (
      <input
        className="input"
        type="number"
        value={v ?? ""}
        min={min}
        max={max}
        onChange={(e) => set(e.target.value === "" ? undefined : isInt ? parseInt(e.target.value) : parseFloat(e.target.value))}
      />
    );
  }

  // seat-like free string → seat chips + free text fallback
  if (seats.length && isSeatField(name)) {
    const cur = value == null ? null : String(value);
    return (
      <div className="row wrap" style={{ gap: 6 }}>
        {(name === "audience" ? [{ seat_id: "all", display_name: "全体", avatar_color: "#141413" } as SeatOption] : []).concat(seats).map((x) => (
          <Chip key={x.seat_id} active={cur === x.seat_id} layoutGroup={gid} disabled={x.disabled} onClick={() => set(cur === x.seat_id ? undefined : x.seat_id)}>
            <i className="dot" style={{ color: x.avatar_color }} />
            {x.display_name}
          </Chip>
        ))}
      </div>
    );
  }

  const max = s.maxLength;
  const str = value == null ? "" : String(value);
  const long = (max ?? 0) > 100 || /speech|message|prompt|text|words|announcement|note/.test(name);
  const ph = labels?.placeholders?.[name] ?? (s.default ? String(s.default) : s.description ?? "");
  return (
    <div className="col" style={{ gap: 4 }}>
      {long ? (
        <textarea className="textarea" value={str} maxLength={max} placeholder={ph} onChange={(e) => set(e.target.value)} rows={3} />
      ) : (
        <input className="input" value={str} maxLength={max} placeholder={ph} onChange={(e) => set(e.target.value)} />
      )}
      {max ? (
        <div className="counter num" style={{ color: str.length > max * 0.9 ? "var(--warn)" : undefined }}>
          {str.length}/{max}
        </div>
      ) : null}
    </div>
  );
}

/** Light client-side validation: required fields present. */
export function missingRequired(schema: JsonSchema, value: Record<string, unknown>): string[] {
  return (schema.required ?? []).filter((k) => value[k] === undefined || value[k] === null || value[k] === "");
}
