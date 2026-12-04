import { AnimatePresence, motion } from "motion/react";
import { useEffect, useMemo, useState } from "react";
import { api, errorText } from "../api/client";
import { useManifest } from "../api/hooks";
import type { AdapterType, MatchSummary, SeatInfo, SeatPromptBundle } from "../api/types";
import { ADAPTERS, BRAND_PRESETS, PALETTE, SEAT_NAMES, adapterMeta, botDelay, brandNameFromModel, isPlaceholderName, uniqueName, type BrandPreset } from "../constants";
import { PromptsDialog } from "../panels/PromptsDialog";
import { useVaultKeys } from "../panels/KeysDialog";
import { go, rememberSeatTokens } from "../router";
import { getStage } from "../stage/registry";
import { Avatar, useToast } from "../ui/kit";
import { ApiModelFields, rememberApiEndpoint, type ReasoningEffort } from "../ui/ApiModelFields";
import { Btn, Cascade, CascadeItem, Odometer, Segmented, Toggle, spring } from "../ui/motion";
import { SchemaForm } from "../ui/SchemaForm";

interface SeatDraft {
  key: number;
  display_name: string;
  avatar_color: string;
  adapter_type: AdapterType;
  model_label: string;
  provider: "openai_compatible" | "anthropic" | "gemini";
  model: string;
  base_url: string;
  key_ref: string;
  inline_key: string;
  reasoning_effort: ReasoningEffort;
  /** brand chip currently applied (visual only) */
  brand: string | null;
  /** name was set automatically → keep following the model as it is typed */
  autoName: boolean;
}

let seatKey = 1;
const draft = (i: number, t: AdapterType = "rule_bot"): SeatDraft => ({
  key: seatKey++,
  brand: null,
  autoName: true,
  display_name: SEAT_NAMES[i % SEAT_NAMES.length],
  avatar_color: PALETTE[i % PALETTE.length],
  adapter_type: t,
  model_label: "",
  provider: "openai_compatible",
  model: "",
  base_url: "",
  key_ref: "",
  inline_key: "",
  reasoning_effort: "default",
});

export function GameSetup({ gameId }: { gameId: string }) {
  const m = useManifest(gameId);
  const stage = getStage(gameId);
  const toast = useToast();
  const { keys } = useVaultKeys();

  const [presetId, setPresetId] = useState<string | null>(null);
  const [seats, setSeats] = useState<SeatDraft[]>(() => Array.from({ length: 6 }, (_, i) => draft(i)));
  const [overrides, setOverrides] = useState<Record<string, unknown>>({});
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [timeout, setTimeoutSec] = useState(300);
  const [pace, setPace] = useState<"watch" | "fast">("watch");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<{ match: MatchSummary; prompts: Record<string, SeatPromptBundle>; tokens: Record<string, string> } | null>(null);

  // the game's recommended live defaults, limited to keys this manifest really declares
  const liveDefaults = (presetConfig: Record<string, unknown>) => {
    const props = m?.config_schema?.properties ?? {};
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(stage?.setupDefaults ?? {})) if (k in props && presetConfig[k] !== v) out[k] = v;
    return out;
  };

  // first manifest arrival → pick a preset matching seat count
  useEffect(() => {
    if (!m || presetId) return;
    const p = m.presets.find((x) => x.recommended_players === seats.length) ?? m.presets[0];
    if (p) setPresetId(p.id);
    setOverrides(liveDefaults(p?.config ?? {}));
    if (seats.length < m.min_players || seats.length > m.max_players) resize(Math.min(m.max_players, Math.max(m.min_players, seats.length)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [m]);

  const preset = m?.presets.find((p) => p.id === presetId) ?? null;
  const config = useMemo(() => ({ ...(preset?.config ?? {}), ...overrides }), [preset, overrides]);

  /** model / label typed while the name is still a placeholder (or auto-set) → follow it */
  const patchModel = (k: number, v: Partial<SeatDraft>) =>
    setSeats((cur) =>
      cur.map((s) => {
        if (s.key !== k) return s;
        const next = { ...s, ...v };
        if (next.autoName || isPlaceholderName(next.display_name)) {
          const brand = brandNameFromModel(next.model || next.model_label);
          if (brand) {
            const taken = cur.filter((x) => x.key !== k).map((x) => x.display_name);
            next.display_name = uniqueName(brand, taken);
            next.autoName = true;
          }
        }
        return next;
      }),
    );

  const applyBrand = (k: number, b: BrandPreset) =>
    setSeats((cur) =>
      cur.map((s) => {
        if (s.key !== k) return s;
        const taken = cur.filter((x) => x.key !== k).map((x) => x.display_name);
        return {
          ...s,
          brand: b.id,
          autoName: true,
          display_name: uniqueName(b.display_name, taken),
          avatar_color: b.color,
          adapter_type: b.adapter_type,
          model_label: b.model_label ?? (s.brand === b.id ? s.model_label : ""),
          provider: b.provider ?? s.provider,
          base_url: b.base_url ?? "",
          model: s.brand === b.id ? s.model : "",
        };
      }),
    );

  function resize(n: number) {
    setSeats((cur) => (n > cur.length ? [...cur, ...Array.from({ length: n - cur.length }, (_, i) => draft(cur.length + i))] : cur.slice(0, n)));
    const p = m?.presets.find((x) => x.recommended_players === n);
    if (p) setPresetId(p.id);
  }
  const patch = (k: number, v: Partial<SeatDraft>) => setSeats((cur) => cur.map((s) => (s.key === k ? { ...s, ...v } : s)));

  const external = seats.some((s) => s.adapter_type === "cli" || s.adapter_type === "mcp" || s.adapter_type === "human_web");

  const create = async () => {
    if (!m) return;
    setBusy(true);
    try {
      const body = {
        game_id: m.game_id,
        title: title.trim() || `${m.name} · ${preset?.name ?? seats.length + " 人局"}`,
        config,
        limits: { default_turn_timeout_sec: timeout },
        auto_start: !external,
        seats: seats.map((s) => {
          const adapter_config: Record<string, unknown> = {};
          if (s.adapter_type === "rule_bot" && pace === "watch") adapter_config.think_delay_ms = botDelay();
          if (s.adapter_type === "api_hosted") {
            adapter_config.provider = s.provider;
            if (s.model) adapter_config.model = s.model;
            if (s.base_url) adapter_config.base_url = s.base_url;
            if (s.key_ref) adapter_config.api_key_ref = s.key_ref;
            if (s.inline_key) adapter_config.inline_api_key = s.inline_key;
            if (s.reasoning_effort && s.reasoning_effort !== "default") adapter_config.reasoning_effort = s.reasoning_effort;
            rememberApiEndpoint({ provider: s.provider, base_url: s.base_url, key_ref: s.key_ref });
          }
          return {
            display_name: s.display_name || "无名",
            avatar_color: s.avatar_color,
            adapter_type: s.adapter_type,
            model_label: s.model_label || (s.adapter_type === "api_hosted" ? s.model || null : null),
            adapter_config,
          };
        }),
      };
      const r = await api.god<{ match: MatchSummary; seat_tokens: Record<string, string>; prompts: Record<string, SeatPromptBundle> }>("POST", "/api/v1/matches", body);
      rememberSeatTokens(r.match.match_id, r.seat_tokens);
      if (!external) {
        go({ name: "match", matchId: r.match.match_id });
        return;
      }
      setCreated({ match: r.match, prompts: r.prompts, tokens: r.seat_tokens });
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setBusy(false);
    }
  };

  const Emblem = stage?.Emblem;

  return (
    <motion.div
      layoutId={`game-${gameId}`}
      transition={spring.page}
      style={{
        position: "fixed",
        inset: 12,
        zIndex: 40,
        borderRadius: 18,
        overflow: "hidden",
        background: "var(--bg-0)",
        border: "1px solid var(--line)",
        boxShadow: "0 40px 120px -30px rgba(15,23,42,0.35)",
      }}
    >
      {Emblem && (
        <motion.div
          initial={{ opacity: 0, scale: 0.9 }}
          animate={{ opacity: 0.55, scale: 1 }}
          exit={{ opacity: 0 }}
          transition={{ ...spring.page, delay: 0.05 }}
          style={{ position: "absolute", right: -60, top: -60, pointerEvents: "none" }}
        >
          <Emblem size={520} />
        </motion.div>
      )}
      <motion.div
        className="scroll"
        style={{ position: "absolute", inset: "0 0 76px 0" }}
        initial={{ opacity: 0 }}
        animate={{ opacity: 1, transition: { delay: 0.12, duration: 0.3 } }}
        exit={{ opacity: 0, transition: { duration: 0.1 } }}
      >
        <div style={{ maxWidth: 1180, margin: "0 auto", padding: "22px 28px 40px", position: "relative" }}>
          <div className="row between" style={{ marginBottom: 30 }}>
            <Btn onClick={() => go({ name: "lobby" })}>← 返回大厅</Btn>
            <span className="pill mono">
              {gameId} · v{m?.version}
            </span>
          </div>

          <motion.h1 layoutId={`game-title-${gameId}`} style={{ fontSize: "clamp(32px,4.4vw,52px)", margin: 0, fontWeight: 740, letterSpacing: "-0.02em", display: "inline-block" }}>
            {m?.name ?? gameId}
          </motion.h1>
          <p className="dim" style={{ maxWidth: 720, fontSize: 14.5, marginTop: 12 }}>
            {m?.description}
          </p>

          {m && (
            <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1.05fr) minmax(0,1fr)", gap: 26, marginTop: 30 }} className="setup-grid">
              {/* left: presets & rules */}
              <div className="col" style={{ gap: 22 }}>
                <Block title="平衡预设" note="选一个，人数会跟着变">
                  <Cascade style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(230px,1fr))", gap: 10 }}>
                    {m.presets.map((p) => {
                      const on = p.id === presetId;
                      return (
                        <CascadeItem key={p.id}>
                          <motion.button
                            onClick={() => {
                              setPresetId(p.id);
                              setOverrides(liveDefaults(p.config));
                              if (p.recommended_players !== seats.length) resize(p.recommended_players);
                            }}
                            whileTap={{ scale: 0.97 }}
                            transition={spring.bouncy}
                            className="panel"
                            style={{
                              textAlign: "left",
                              padding: 14,
                              cursor: "pointer",
                              width: "100%",
                              height: "100%",
                              borderRadius: 18,
                              position: "relative",
                              outline: on ? "2px solid var(--accent)" : undefined,
                              background: on ? "#fbf3ee" : undefined,
                            }}
                          >
                            <div className="row between">
                              <b>{p.name}</b>
                              <span className="pill num">{p.recommended_players} 人</span>
                            </div>
                            <div className="muted" style={{ fontSize: 12, marginTop: 6, lineHeight: 1.55 }}>
                              {p.description}
                            </div>
                            {on && <motion.i layoutId="preset-on" className="dot" style={{ position: "absolute", left: -4, top: 18, color: "var(--accent)", width: 8, height: 8 }} transition={spring.snappy} />}
                          </motion.button>
                        </CascadeItem>
                      );
                    })}
                  </Cascade>
                </Block>

                <Block
                  title="规则微调"
                  note="基于预设覆盖"
                  right={
                    <label className="row" style={{ gap: 8, fontSize: 12.5 }}>
                      <Toggle checked={showAdvanced} onChange={setShowAdvanced} /> 展开
                    </label>
                  }
                >
                  <AnimatePresence initial={false}>
                    {showAdvanced && (
                      <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={spring.fluid} style={{ overflow: "hidden" }}>
                        <div className="panel" style={{ padding: 16 }}>
                          <SchemaForm schema={m.config_schema} value={config} hidden={["preset"]} onChange={(v) => setOverrides(diff(preset?.config ?? {}, v))} idPrefix="cfg" dense />
                        </div>
                      </motion.div>
                    )}
                  </AnimatePresence>
                  {!showAdvanced && Object.keys(overrides).length > 0 && (
                    <div className="row wrap" style={{ gap: 6 }}>
                      {Object.entries(overrides).map(([k, v]) => (
                        <span key={k} className="pill info mono">
                          {k}={String(v)}
                        </span>
                      ))}
                    </div>
                  )}
                </Block>

                <Block title="单步超时" note="0 = 无限等待（慢思考模型友好）">
                  <div className="row" style={{ gap: 14 }}>
                    <input className="range" type="range" min={0} max={900} step={30} value={timeout} onChange={(e) => setTimeoutSec(+e.target.value)} />
                    <Odometer value={timeout} size={20} suffix="秒" style={{ minWidth: 70 }} />
                  </div>
                </Block>

                <Block title="规则 Bot 节奏" note="观赏 = 每步思考 1.5–4 秒，方便看清过程">
                  <Segmented
                    id="pace"
                    value={pace}
                    onChange={setPace}
                    options={[
                      { value: "watch", label: "观赏" },
                      { value: "fast", label: "极速" },
                    ]}
                  />
                </Block>
              </div>

              {/* right: seats */}
              <div className="col" style={{ gap: 14 }}>
                <Block
                  title="座位编排"
                  note="混坐：Bot / API / CLI / MCP / 真人"
                  right={
                    <div className="row" style={{ gap: 6 }}>
                      <Btn size="sm" icon disabled={seats.length <= m.min_players} onClick={() => resize(seats.length - 1)}>
                        −
                      </Btn>
                      <Odometer value={seats.length} size={18} style={{ minWidth: 22, justifyContent: "center", fontWeight: 650 }} />
                      <Btn size="sm" icon disabled={seats.length >= m.max_players} onClick={() => resize(seats.length + 1)}>
                        ＋
                      </Btn>
                    </div>
                  }
                >
                  <div className="col" style={{ gap: 8 }}>
                    <AnimatePresence initial={false}>
                      {seats.map((s, i) => (
                        <motion.div
                          key={s.key}
                          layout
                          initial={{ opacity: 0, y: 14, scale: 0.97 }}
                          animate={{ opacity: 1, y: 0, scale: 1 }}
                          exit={{ opacity: 0, x: 30, transition: { duration: 0.16 } }}
                          transition={spring.cascade}
                        >
                          <SeatEditor s={s} index={i} patch={(v) => patch(s.key, v)} patchModel={(v) => patchModel(s.key, v)} onBrand={(b) => applyBrand(s.key, b)} vaultKeys={keys.map((k) => k.key_ref)} />
                        </motion.div>
                      ))}
                    </AnimatePresence>
                  </div>
                </Block>
              </div>
            </div>
          )}
        </div>
      </motion.div>

      {/* footer bar: outside the scroll area, so it never covers content */}
      <motion.div
        initial={{ opacity: 0 }}
        animate={{ opacity: 1, transition: { delay: 0.12, duration: 0.3 } }}
        exit={{ opacity: 0, transition: { duration: 0.1 } }}
        style={{ position: "absolute", left: 0, right: 0, bottom: 0, height: 76, padding: "0 28px", display: "flex", alignItems: "center", background: "var(--bg-0)", borderTop: "1px solid var(--line)" }}
      >
        <div className="row" style={{ maxWidth: 1180, width: "100%", margin: "0 auto", gap: 12 }}>
          <input className="input" style={{ width: 300 }} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="对局标题（可空）" title={`留空时默认：${m?.name ?? ""} · ${preset?.name ?? ""}`} />
          <span className="grow" />
          <span className="muted" style={{ fontSize: 12.5 }}>
            {external ? "有外部座位：创建后先给它们发进场指令，再开始" : "全部后端托管：创建即开局"}
          </span>
          <Btn variant="primary" disabled={!m || busy} onClick={create} style={{ height: 42, padding: "0 24px" }}>
            {busy ? "创建中…" : external ? "创建对局" : "创建并开局"}
          </Btn>
        </div>
      </motion.div>

      {created && (
        <PromptsDialog
          open
          onClose={() => go({ name: "match", matchId: created.match.match_id })}
          matchId={created.match.match_id}
          seats={created.match.seats as SeatInfo[]}
          initial={created.prompts}
          tokens={created.tokens}
          footer={
            <div className="row between">
              <span className="muted" style={{ fontSize: 12.5 }}>
                外部座位可以先开局再入座 —— 没交动作的座位会等待（或按超时规则处理）。
              </span>
              <Btn
                variant="primary"
                onClick={async () => {
                  try {
                    await api.god("POST", `/api/v1/matches/${created.match.match_id}/start`);
                  } catch (e) {
                    toast(errorText(e), "err");
                  }
                  go({ name: "match", matchId: created.match.match_id });
                }}
              >
                开始对局 →
              </Btn>
            </div>
          }
        />
      )}
    </motion.div>
  );
}

function diff(base: Record<string, unknown>, v: Record<string, unknown>) {
  const out: Record<string, unknown> = {};
  for (const [k, x] of Object.entries(v)) if (base[k] !== x && k !== "preset") out[k] = x;
  return out;
}

function Block({ title, note, right, children }: { title: string; note?: string; right?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="col" style={{ gap: 12 }}>
      <div className="row between">
        <div className="row" style={{ gap: 10, alignItems: "baseline" }}>
          <h3 style={{ margin: 0, fontSize: 19, color: "var(--tx-0)" }}>{title}</h3>
          {note && (
            <span className="muted" style={{ fontSize: 12 }}>
              {note}
            </span>
          )}
        </div>
        {right}
      </div>
      {children}
    </section>
  );
}

function SeatEditor({
  s,
  index,
  patch,
  patchModel,
  onBrand,
  vaultKeys,
}: {
  s: SeatDraft;
  index: number;
  patch: (v: Partial<SeatDraft>) => void;
  patchModel: (v: Partial<SeatDraft>) => void;
  onBrand: (b: BrandPreset) => void;
  vaultKeys: string[];
}) {
  const brand = BRAND_PRESETS.find((b) => b.id === s.brand);
  return (
    <motion.div layout className="panel" style={{ padding: 12, borderRadius: 18 }} transition={spring.fluid}>
      <div className="row" style={{ gap: 10 }}>
        <motion.button
          whileTap={{ scale: 0.85, rotate: -10 }}
          transition={spring.bouncy}
          onClick={() => patch({ avatar_color: PALETTE[(PALETTE.indexOf(s.avatar_color) + 1) % PALETTE.length] })}
          style={{ background: "none", border: 0, padding: 0, cursor: "pointer" }}
          title="换颜色"
        >
          <Avatar name={s.display_name} color={s.avatar_color} />
        </motion.button>
        <input className="input" style={{ width: 120, padding: "7px 10px" }} value={s.display_name} onChange={(e) => patch({ display_name: e.target.value, autoName: false })} />
        <div className="grow" style={{ overflowX: "auto" }}>
          <Segmented
            id={`ad-${s.key}`}
            value={s.adapter_type}
            onChange={(v) => patch({ adapter_type: v })}
            options={ADAPTERS.map((a) => ({ value: a.id, label: a.short }))}
          />
        </div>
        <span className="muted mono num" style={{ fontSize: 11 }}>
          #{index + 1}
        </span>
      </div>
      {/* one-click real names: binds name, colour and controller in one go */}
      <div className="row wrap" style={{ gap: 5, marginTop: 10 }}>
        {BRAND_PRESETS.map((b) => {
          const on = s.brand === b.id;
          return (
            <motion.button
              key={b.id}
              whileTap={{ scale: 0.94 }}
              transition={spring.bouncy}
              onClick={() => onBrand(b)}
              title={`${b.display_name} · ${adapterMeta(b.adapter_type).label}${b.model_label ? ` · ${b.model_label}` : ""}`}
              className="row"
              style={{
                gap: 5,
                height: 24,
                padding: "0 9px 0 7px",
                borderRadius: 999,
                cursor: "pointer",
                fontSize: 11.5,
                border: `1px solid ${on ? b.color : "var(--line)"}`,
                background: on ? `${b.color}14` : "var(--surface)",
                color: "var(--tx-0)",
                fontWeight: on ? 600 : 450,
              }}
            >
              <i className="dot" style={{ color: b.color, width: 7, height: 7 }} />
              {b.display_name}
            </motion.button>
          );
        })}
      </div>
      <AnimatePresence initial={false} mode="popLayout">
        {s.adapter_type === "api_hosted" && (
          <motion.div key="api" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} transition={spring.fluid} style={{ overflow: "hidden" }}>
            <ApiModelFields
              uid={s.key}
              value={{
                provider: s.provider,
                model: s.model,
                base_url: s.base_url,
                key_ref: s.key_ref,
                inline_key: s.inline_key,
                reasoning_effort: s.reasoning_effort,
              }}
              vaultKeys={vaultKeys}
              modelHint={brand?.model_hint}
              onChange={(v) => patch(v)}
              onModelChange={(model) => patchModel({ model })}
            />
          </motion.div>
        )}
        {(s.adapter_type === "cli" || s.adapter_type === "mcp") && (
          <motion.div key="cli" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} transition={spring.fluid} style={{ overflow: "hidden" }}>
            <div className="row" style={{ gap: 8, paddingTop: 12 }}>
              <input className="input" placeholder="标注模型（显示用），如 Claude Code · Opus" value={s.model_label} onChange={(e) => patchModel({ model_label: e.target.value })} />
            </div>
            <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
              {adapterMeta(s.adapter_type).desc}
            </div>
          </motion.div>
        )}
        {s.adapter_type === "human_web" && (
          <motion.div key="hum" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} transition={spring.fluid} style={{ overflow: "hidden" }}>
            <div className="muted" style={{ fontSize: 12, paddingTop: 10 }}>
              创建后会给出这个座位的专属链接，打开即可下场（只能看到自己的迷雾视野）。
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}
