import { motion } from "motion/react";
import React, { useEffect, useState } from "react";
import { Btn, Cascade, CascadeItem, Segmented } from "../ui/motion";
import { Avatar } from "../ui/kit";
import { SchemaForm, missingRequired, schemaDefaults } from "../ui/SchemaForm";
import type { ComposerProps, StageProps } from "./registry";

/* Fallback board for games that have a backend plugin but no front-end stage yet. */
export function GenericStage({ view, seats, presences }: StageProps) {
  if (!view) return <div className="empty">等待对局视图…</div>;
  // (fills the stage box; scrolls itself)
  const board = view.public_board ?? {};
  return (
    <div className="col scroll" style={{ gap: 14, padding: 18, height: "100%" }}>
      <div className="row wrap" style={{ gap: 10 }}>
        {seats.map((s) => (
          <div key={s.seat_id} className="glass row" style={{ padding: "8px 12px", borderRadius: 14, gap: 8 }}>
            <Avatar name={s.display_name} color={s.avatar_color} size="sm" />
            <span>{s.display_name}</span>
            <span className="pill">{presences[s.seat_id]?.state ?? s.presence_state}</span>
          </div>
        ))}
      </div>
      <Cascade className="col" style={{ gap: 10 }}>
        {Object.entries(board).map(([k, v]) => (
          <CascadeItem key={k} className="panel" style={{ padding: "12px 14px" }}>
            <div className="muted mono" style={{ fontSize: 11.5, marginBottom: 6 }}>
              {k}
            </div>
            <JsonTree value={v} />
          </CascadeItem>
        ))}
      </Cascade>
      {view.private_state && Object.keys(view.private_state).length > 0 && (
        <details className="panel" style={{ padding: "12px 14px" }}>
          <summary className="muted" style={{ cursor: "pointer" }}>
            私有状态（{view.viewer === "god" ? "上帝视角" : "本座"}）
          </summary>
          <div style={{ marginTop: 10 }}>
            <JsonTree value={view.private_state} />
          </div>
        </details>
      )}
    </div>
  );
}

export function JsonTree({ value, depth = 0 }: { value: unknown; depth?: number }): React.ReactElement {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  if (typeof value !== "object") return <span className="mono" style={{ fontSize: 12.5 }}>{String(value)}</span>;
  if (Array.isArray(value)) {
    if (!value.length) return <span className="muted">[]</span>;
    if (value.every((x) => typeof x !== "object")) return <span className="mono" style={{ fontSize: 12.5 }}>{value.join(", ")}</span>;
    return (
      <div className="col" style={{ gap: 4, paddingLeft: depth ? 10 : 0 }}>
        {value.slice(0, 40).map((x, i) => (
          <JsonTree key={i} value={x} depth={depth + 1} />
        ))}
      </div>
    );
  }
  const entries = Object.entries(value as Record<string, unknown>);
  if (!entries.length) return <span className="muted">{"{}"}</span>;
  return (
    <div style={{ display: "grid", gridTemplateColumns: "max-content 1fr", gap: "3px 12px", paddingLeft: depth ? 10 : 0 }}>
      {entries.map(([k, v]) => (
        <React.Fragment key={k}>
          <span className="muted mono" style={{ fontSize: 12 }}>
            {k}
          </span>
          <JsonTree value={v} depth={depth + 1} />
        </React.Fragment>
      ))}
    </div>
  );
}

/* Fallback composer: one tab per legal action, form generated from params_schema. */
export function GenericComposer({ legalActions, seats, requireThought, submitting, error, onSubmit, labels }: ComposerProps & { labels?: { actions?: Record<string, string>; fields?: Record<string, string>; enums?: Record<string, string> } }) {
  const [type, setType] = useState(legalActions[0]?.action_type ?? "");
  const spec = legalActions.find((a) => a.action_type === type) ?? legalActions[0];
  const [payload, setPayload] = useState<Record<string, unknown>>({});
  const [thought, setThought] = useState("");

  useEffect(() => {
    if (!legalActions.some((a) => a.action_type === type)) setType(legalActions[0]?.action_type ?? "");
  }, [legalActions, type]);
  useEffect(() => {
    if (spec) setPayload({ ...schemaDefaults(spec.params_schema), ...(spec.examples?.[0] ?? {}) });
  }, [spec?.action_type, spec?.params_schema]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!spec) return <div className="empty">当前没有可执行的动作</div>;
  const missing = missingRequired(spec.params_schema, payload);
  return (
    <div className="col" style={{ gap: 14 }}>
      {legalActions.length > 1 && (
        <Segmented
          id="gen-action"
          value={spec.action_type}
          options={legalActions.map((a) => ({ value: a.action_type, label: labels?.actions?.[a.action_type] ?? a.label }))}
          onChange={setType}
        />
      )}
      <div className="muted" style={{ fontSize: 12.5 }}>
        {spec.description}
      </div>
      <SchemaForm schema={spec.params_schema} value={payload} onChange={setPayload} seats={seats} labels={labels} idPrefix={`g-${spec.action_type}`} />
      <div className="field">
        <div className="field-label">
          内心 OS <span className="hint">仅上帝可见{requireThought ? "（必填）" : ""}</span>
        </div>
        <textarea className="textarea" rows={2} value={thought} onChange={(e) => setThought(e.target.value)} placeholder="写给上帝看的真实想法…" />
      </div>
      {error && (
        <motion.div initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} className="pill danger" style={{ height: "auto", padding: "8px 12px", whiteSpace: "normal" }}>
          {error}
        </motion.div>
      )}
      <Btn variant="primary" disabled={submitting || missing.length > 0 || (requireThought && !thought.trim())} onClick={() => onSubmit(spec.action_type, payload, thought.trim() || undefined)}>
        {submitting ? "提交中…" : missing.length ? `还差：${missing.join("、")}` : "提交行动"}
      </Btn>
    </div>
  );
}
