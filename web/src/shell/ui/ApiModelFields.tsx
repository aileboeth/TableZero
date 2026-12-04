import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, errorText } from "../api/client";
import { useToast } from "./kit";
import { Btn, Chip, spring } from "./motion";

export type ApiProvider = "openai_compatible" | "anthropic" | "gemini";
export type ReasoningEffort = "default" | "none" | "low" | "medium" | "high";

const EFFORT_OPTIONS: { value: ReasoningEffort; label: string; tip: string }[] = [
  { value: "default", label: "默认", tip: "使用模型原始默认推理设置" },
  { value: "none", label: "关·极速", tip: "关闭深度思考（适合嫌太慢或快节奏局）" },
  { value: "low", label: "低", tip: "轻量推理（约 1k 思考预算，快且准）" },
  { value: "medium", label: "中", tip: "均衡推理（约 4k 思考预算，推荐）" },
  { value: "high", label: "高", tip: "深度长考（高推理开销，逻辑最细）" },
];

export interface DiscoveredModel {
  id: string;
  label: string;
  owned_by?: string;
}

export interface SavedEndpoint {
  id: string;
  label: string;
  provider: ApiProvider;
  base_url: string;
  key_ref: string;
}

const EP_STORAGE_KEY = "tz.api.endpoints.v1";
const MODEL_CACHE = new Map<string, DiscoveredModel[]>();

export function loadSavedEndpoints(): SavedEndpoint[] {
  try {
    const raw = localStorage.getItem(EP_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.slice(0, 8) : [];
  } catch {
    return [];
  }
}

export function rememberApiEndpoint(ep: { provider: ApiProvider; base_url: string; key_ref: string }) {
  const base = ep.base_url.trim().replace(/\/+$/, "");
  if (!base && !ep.key_ref) return;
  const id = `${ep.provider}|${base}|${ep.key_ref}`;
  let hostLabel = ep.provider === "anthropic" ? "Anthropic" : ep.provider === "gemini" ? "Gemini" : "OpenAI";
  if (base) {
    try {
      hostLabel = new URL(base).host.replace(/^api\./, "");
    } catch {
      hostLabel = base.slice(0, 24);
    }
  }
  const label = ep.key_ref ? `${hostLabel} (${ep.key_ref.replace(/^(vault|env):/, "")})` : hostLabel;
  const cur = loadSavedEndpoints().filter((x) => x.id !== id);
  const next: SavedEndpoint[] = [{ id, label, provider: ep.provider, base_url: base, key_ref: ep.key_ref }, ...cur].slice(0, 6);
  try {
    localStorage.setItem(EP_STORAGE_KEY, JSON.stringify(next));
  } catch {
    /* ignore storage quota */
  }
}

function isLoopbackBaseUrl(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed) return false;
  try {
    const url = new URL(trimmed);
    return (
      (url.protocol === "http:" || url.protocol === "https:") &&
      url.username === "" &&
      url.password === "" &&
      ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname.toLowerCase())
    );
  } catch {
    return false;
  }
}

export interface ApiModelFieldsValue {
  provider: ApiProvider;
  model: string;
  base_url: string;
  key_ref: string;
  inline_key: string;
  reasoning_effort?: ReasoningEffort;
}

export function ApiModelFields({
  uid,
  value,
  vaultKeys,
  modelHint,
  onChange,
  onModelChange,
}: {
  uid: string | number;
  value: ApiModelFieldsValue;
  vaultKeys: string[];
  modelHint?: string;
  onChange: (patch: Partial<ApiModelFieldsValue>) => void;
  onModelChange: (model: string) => void;
}) {
  const toast = useToast();
  const [models, setModels] = useState<DiscoveredModel[]>([]);
  const [loading, setLoading] = useState(false);
  const [openList, setOpenList] = useState(false);
  const [savedEps, setSavedEps] = useState<SavedEndpoint[]>(() => loadSavedEndpoints());
  const boxRef = useRef<HTMLDivElement>(null);

  const cacheKey = `${value.provider}|${value.base_url.trim().replace(/\/+$/, "")}|${value.key_ref}|${value.inline_key ? "inline" : ""}`;

  const fetchModels = useCallback(
    async (silent = false, force = false) => {
      if (!force && MODEL_CACHE.has(cacheKey)) {
        setModels(MODEL_CACHE.get(cacheKey)!);
        return;
      }
      setLoading(true);
      try {
        const res = await api.god<{ models: DiscoveredModel[]; base_url: string }>("POST", "/api/v1/god/models", {
          provider: value.provider,
          base_url: value.base_url.trim() || null,
          api_key_ref: value.key_ref || null,
          inline_api_key: value.inline_key.trim() || null,
        });
        const list = res.models ?? [];
        MODEL_CACHE.set(cacheKey, list);
        setModels(list);
        if (value.base_url.trim() || value.key_ref) {
          rememberApiEndpoint({ provider: value.provider, base_url: value.base_url, key_ref: value.key_ref });
          setSavedEps(loadSavedEndpoints());
        }
        if (!silent) {
          if (list.length) {
            setOpenList(true);
            toast(`已获取 ${list.length} 个可用模型`);
          } else {
            toast("接口返回了空模型列表", "err");
          }
        }
      } catch (e) {
        if (!silent) toast(errorText(e), "err");
      } finally {
        setLoading(false);
      }
    },
    [cacheKey, toast, value.base_url, value.inline_key, value.key_ref, value.provider],
  );

  // Auto-fetch models silently only when explicit credentials exist (key_ref chosen, inline_key typed) or loopback base_url
  useEffect(() => {
    if (MODEL_CACHE.has(cacheKey)) {
      setModels(MODEL_CACHE.get(cacheKey)!);
      return;
    }
    const isLocal = isLoopbackBaseUrl(value.base_url);
    const canTryAuto = Boolean(value.inline_key.trim() || value.key_ref || isLocal);
    if (!canTryAuto) {
      setModels([]);
      return;
    }
    const timer = window.setTimeout(() => {
      void fetchModels(true, false);
    }, 480);
    return () => window.clearTimeout(timer);
  }, [cacheKey, fetchModels, value.base_url, value.inline_key, value.key_ref]);

  // Close dropdown when clicking outside
  useEffect(() => {
    if (!openList) return;
    const onDown = (ev: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(ev.target as Node)) setOpenList(false);
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [openList]);

  const filtered = useMemo(() => {
    const q = value.model.trim().toLowerCase();
    if (!q) return models;
    // If exact match is already selected, still show all models if user opens dropdown, with matches prioritized
    const exact = models.some((m) => m.id.toLowerCase() === q);
    if (exact) return models;
    return models.filter((m) => m.id.toLowerCase().includes(q) || m.label.toLowerCase().includes(q));
  }, [models, value.model]);

  return (
    <div className="col" style={{ gap: 10, paddingTop: 12 }}>
      <div className="row wrap" style={{ gap: 6, alignItems: "center" }}>
        {(["openai_compatible", "anthropic", "gemini"] as const).map((p) => (
          <Chip key={p} active={value.provider === p} layoutGroup={`prov-${uid}`} onClick={() => onChange({ provider: p })}>
            {p === "openai_compatible" ? "OpenAI 兼容" : p === "anthropic" ? "Anthropic" : "Gemini"}
          </Chip>
        ))}
        {savedEps.length > 0 && (
          <select
            className="select"
            value=""
            onChange={(e) => {
              const picked = savedEps.find((x) => x.id === e.target.value);
              if (picked) {
                onChange({ provider: picked.provider, base_url: picked.base_url, key_ref: picked.key_ref });
              }
            }}
            style={{ maxWidth: 190, height: 28, fontSize: 11.5, padding: "0 24px 0 9px", marginLeft: "auto" }}
            title="一键填入最近用过的接口地址与密钥"
          >
            <option value="">常用接口预设…</option>
            {savedEps.map((ep) => (
              <option key={ep.id} value={ep.id}>
                {ep.label}
              </option>
            ))}
          </select>
        )}
      </div>

      <div className="row" style={{ gap: 8 }}>
        <select className="select" value={value.key_ref} onChange={(e) => onChange({ key_ref: e.target.value })} style={{ maxWidth: 220 }}>
          <option value="">密钥：自动 / 环境变量</option>
          {vaultKeys.map((k) => (
            <option key={k} value={k}>
              {k}
            </option>
          ))}
        </select>
        <input
          className="input mono"
          type="password"
          placeholder="或直接粘贴 Key（只进内存）"
          value={value.inline_key}
          onChange={(e) => onChange({ inline_key: e.target.value })}
          autoComplete="off"
        />
      </div>

      <div className="row" style={{ gap: 8 }}>
        <input
          className="input"
          placeholder="Base URL（可空，默认按服务商识别）"
          value={value.base_url}
          onChange={(e) => onChange({ base_url: e.target.value })}
        />
      </div>

      <div ref={boxRef} style={{ position: "relative" }}>
        <div className="row" style={{ gap: 8 }}>
          <div style={{ position: "relative", flex: 1, minWidth: 0 }}>
            <input
              className="input mono"
              placeholder={models.length ? `搜索或点选模型（已载入 ${models.length} 个）` : `模型 ID，${modelHint ?? "如 grok-4"}`}
              value={value.model}
              onFocus={() => models.length > 0 && setOpenList(true)}
              onChange={(e) => {
                onModelChange(e.target.value);
                if (models.length > 0) setOpenList(true);
              }}
            />
            {models.length > 0 && (
              <button
                type="button"
                onClick={() => setOpenList((v) => !v)}
                aria-label="展开模型列表"
                style={{
                  position: "absolute",
                  right: 8,
                  top: "50%",
                  transform: "translateY(-50%)",
                  border: 0,
                  background: "transparent",
                  color: "var(--tx-2)",
                  cursor: "pointer",
                  fontSize: 11,
                  padding: "2px 6px",
                }}
              >
                {openList ? "▲" : `▼ ${models.length}`}
              </button>
            )}
          </div>
          <Btn
            size="sm"
            disabled={loading}
            onClick={() => void fetchModels(false, true)}
            title="从当前接口实时拉取可用模型列表"
            style={{ flexShrink: 0 }}
          >
            {loading ? "获取中…" : models.length ? "↻ 刷新模型" : "↻ 获取模型"}
          </Btn>
        </div>

        <AnimatePresence initial={false}>
          {openList && filtered.length > 0 && (
            <motion.div
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: "auto" }}
              exit={{ opacity: 0, height: 0 }}
              transition={spring.fluid}
              style={{ overflow: "hidden", marginTop: 6 }}
            >
              <div
                className="panel scroll"
                style={{
                  maxHeight: 196,
                  padding: 6,
                  borderRadius: 12,
                  background: "#ffffff",
                }}
              >
                <div className="col" style={{ gap: 2 }}>
                  {filtered.map((m) => {
                    const selected = m.id === value.model;
                    return (
                      <button
                        key={m.id}
                        type="button"
                        onClick={() => {
                          onModelChange(m.id);
                          setOpenList(false);
                        }}
                        className="row between"
                        style={{
                          width: "100%",
                          textAlign: "left",
                          padding: "7px 10px",
                          borderRadius: 9,
                          border: 0,
                          cursor: "pointer",
                          background: selected ? "#fbf3ee" : "transparent",
                          color: "var(--tx-0)",
                          fontSize: 12.5,
                        }}
                      >
                        <span className="mono ellipsis" style={{ fontWeight: selected ? 650 : 450 }}>
                          {m.id}
                        </span>
                        {m.owned_by && (
                          <span className="muted" style={{ fontSize: 11, flexShrink: 0, marginLeft: 8 }}>
                            {m.owned_by}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      <div className="row wrap" style={{ gap: 5, alignItems: "center" }}>
        <span className="muted" style={{ fontSize: 11.5, marginRight: 2 }}>
          思考强度
        </span>
        {EFFORT_OPTIONS.map((opt) => {
          const cur = value.reasoning_effort ?? "default";
          return (
            <Chip
              key={opt.value}
              active={cur === opt.value}
              layoutGroup={`eff-${uid}`}
              onClick={() => onChange({ reasoning_effort: opt.value })}
            >
              <span title={opt.tip} style={{ fontSize: 11.5 }}>
                {opt.label}
              </span>
            </Chip>
          );
        })}
      </div>
    </div>
  );
}
