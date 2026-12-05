import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, errorText } from "../api/client";
import type { ApiProviderKind, ReasoningEffortKind, VaultKey } from "../api/types";
import { useToast } from "./kit";
import { Btn, Chip, spring } from "./motion";

export type ApiProvider = ApiProviderKind;
export type ReasoningEffort = ReasoningEffortKind;

const VALID_PROVIDERS: ApiProvider[] = ["openai_compatible", "anthropic", "gemini"];
const VALID_EFFORTS: ReasoningEffort[] = ["default", "none", "low", "medium", "high"];

const EFFORT_OPTIONS: { value: ReasoningEffort; label: string; tip: string }[] = [
  { value: "default", label: "默认", tip: "使用模型原始默认推理设置" },
  { value: "none", label: "关·极速", tip: "关闭深度思考（适合嫌太慢或快节奏局）" },
  { value: "low", label: "低", tip: "轻量推理（约 1k 思考预算，快且准）" },
  { value: "medium", label: "中", tip: "均衡推理（约 4k 思考预算，推荐）" },
  { value: "high", label: "高", tip: "深度长考（高推理开销，逻辑最细）" },
];

const EFFORT_SHORT: Record<ReasoningEffort, string> = {
  default: "",
  none: "极速",
  low: "低",
  medium: "中",
  high: "高",
};

const TURN_TIMEOUT_OPTIONS: { value: number; label: string }[] = [
  { value: 0, label: "不限（防断流 90s）" },
  { value: 240, label: "4 分钟" },
  { value: 600, label: "10 分钟" },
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
  model?: string;
  reasoning_effort?: ReasoningEffort;
  total_turn_timeout_sec?: number;
}

const EP_STORAGE_KEY = "tz.api.endpoints.v1";
const EP_SYNC_EVENT = "tz:api-endpoints-changed";
const VAULT_KEYS_SYNC_EVENT = "tz:vault-keys-changed";
const MAX_SAVED_ENDPOINTS = 12;
const MODEL_CACHE = new Map<string, DiscoveredModel[]>();

function sanitizeSavedEndpoint(raw: unknown): SavedEndpoint | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const provider: ApiProvider =
    typeof r.provider === "string" && VALID_PROVIDERS.includes(r.provider as ApiProvider)
      ? (r.provider as ApiProvider)
      : "openai_compatible";
  const base_url = typeof r.base_url === "string" ? r.base_url.trim().replace(/\/+$/, "") : "";
  const key_ref = typeof r.key_ref === "string" ? r.key_ref.trim() : "";
  const model = typeof r.model === "string" ? r.model.trim() : undefined;
  const reasoning_effort: ReasoningEffort | undefined =
    typeof r.reasoning_effort === "string" && VALID_EFFORTS.includes(r.reasoning_effort as ReasoningEffort)
      ? (r.reasoning_effort as ReasoningEffort)
      : undefined;
  const total_turn_timeout_sec =
    typeof r.total_turn_timeout_sec === "number" && Number.isFinite(r.total_turn_timeout_sec) && r.total_turn_timeout_sec >= 0
      ? r.total_turn_timeout_sec
      : undefined;
  const id = typeof r.id === "string" && r.id ? r.id : `${provider}|${base_url}|${key_ref}|${model ?? ""}`;
  const label = typeof r.label === "string" && r.label.trim() ? r.label.trim() : base_url || key_ref || model || provider;
  const out: SavedEndpoint = { id, label, provider, base_url, key_ref };
  if (model) out.model = model;
  if (reasoning_effort !== undefined) out.reasoning_effort = reasoning_effort;
  if (total_turn_timeout_sec !== undefined) out.total_turn_timeout_sec = total_turn_timeout_sec;
  return out;
}

export function loadSavedEndpoints(): SavedEndpoint[] {
  try {
    const raw = localStorage.getItem(EP_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .map(sanitizeSavedEndpoint)
      .filter((x): x is SavedEndpoint => x !== null)
      .slice(0, MAX_SAVED_ENDPOINTS);
  } catch {
    return [];
  }
}

export function rememberApiEndpoint(ep: {
  provider: ApiProvider;
  base_url: string;
  key_ref: string;
  model?: string;
  reasoning_effort?: ReasoningEffort;
  total_turn_timeout_sec?: number;
  label?: string;
}) {
  const base = ep.base_url.trim().replace(/\/+$/, "");
  const keyRef = ep.key_ref.trim();
  const model = (ep.model ?? "").trim();
  if (!base && !keyRef && !model) return;

  const stubIdLegacy = `${ep.provider}|${base}|${keyRef}`;
  const stubIdEmptyModel = `${ep.provider}|${base}|${keyRef}|`;
  const id = `${ep.provider}|${base}|${keyRef}|${model}`;

  let hostLabel = ep.provider === "anthropic" ? "Anthropic" : ep.provider === "gemini" ? "Gemini" : "OpenAI";
  if (base) {
    try {
      hostLabel = new URL(base).host.replace(/^api\./, "");
    } catch {
      hostLabel = base.slice(0, 24);
    }
  }
  const keyShort = keyRef ? keyRef.replace(/^(vault|env):/, "") : "";
  const effortShort = ep.reasoning_effort ? EFFORT_SHORT[ep.reasoning_effort] : "";
  const baseLabel = keyShort ? `${hostLabel} (${keyShort})` : hostLabel;
  const autoLabel = model ? `${model} · ${baseLabel}${effortShort ? ` · ${effortShort}` : ""}` : baseLabel;
  const label = ep.label?.trim() || autoLabel;

  const entry: SavedEndpoint = {
    id,
    label,
    provider: ep.provider,
    base_url: base,
    key_ref: keyRef,
  };
  if (model) entry.model = model;
  if (ep.reasoning_effort !== undefined) entry.reasoning_effort = ep.reasoning_effort;
  if (typeof ep.total_turn_timeout_sec === "number" && Number.isFinite(ep.total_turn_timeout_sec) && ep.total_turn_timeout_sec >= 0) {
    entry.total_turn_timeout_sec = ep.total_turn_timeout_sec;
  }

  const cur = loadSavedEndpoints().filter((x) => {
    if (x.id === id) return false;
    // Drop legacy/empty-model stubs for the exact same endpoint once a model profile is stored
    if (x.id === stubIdLegacy || x.id === stubIdEmptyModel) return false;
    return true;
  });
  const next: SavedEndpoint[] = [entry, ...cur].slice(0, MAX_SAVED_ENDPOINTS);
  try {
    localStorage.setItem(EP_STORAGE_KEY, JSON.stringify(next));
    window.dispatchEvent(new Event(EP_SYNC_EVENT));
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

/** Mirrors the backend rule: a seat without an explicit key may only fall back to the default
 * env key of the vendor matching its provider & host (never a third-party relay or mismatched vendor). */
const IMPLICIT_KEY_HOSTS_BY_PROVIDER: Record<ApiProvider, string[]> = {
  openai_compatible: ["openai.com", "x.ai", "deepseek.com", "openrouter.ai"],
  anthropic: ["anthropic.com"],
  gemini: ["googleapis.com"],
};

export function implicitKeyAllowed(provider: ApiProvider, raw: string | undefined | null): boolean {
  const trimmed = (raw ?? "").trim();
  if (!trimmed || isLoopbackBaseUrl(trimmed)) return true;
  try {
    const host = new URL(trimmed).hostname.toLowerCase();
    const suffixes = IMPLICIT_KEY_HOSTS_BY_PROVIDER[provider] ?? IMPLICIT_KEY_HOSTS_BY_PROVIDER.openai_compatible;
    return suffixes.some((s) => host === s || host.endsWith(`.${s}`));
  } catch {
    return false;
  }
}

export function keyRefName(raw: string | undefined | null): string {
  return (raw ?? "").trim().replace(/^(?:vault|env|mem):/i, "").trim();
}

export function findVaultKey(entries: VaultKey[] | undefined, ref: string | undefined | null): VaultKey | undefined {
  if (!entries?.length || !ref?.trim()) return undefined;
  const exact = entries.find((k) => k.key_ref === ref);
  if (exact) return exact;
  const name = keyRefName(ref);
  return name ? entries.find((k) => k.name === name) : undefined;
}

const cleanUrl = (raw: string | undefined | null) => (raw ?? "").trim().replace(/\/+$/, "");

export interface ApiModelFieldsValue {
  provider: ApiProvider;
  model: string;
  base_url: string;
  key_ref: string;
  inline_key: string;
  reasoning_effort?: ReasoningEffort;
  total_turn_timeout_sec?: number;
}

export function ApiModelFields({
  uid,
  value,
  vaultKeys,
  vaultKeyEntries,
  modelHint,
  inlineKeyPlaceholder,
  hideLocalPresets = false,
  onChange,
  onModelChange,
}: {
  uid: string | number;
  value: ApiModelFieldsValue;
  vaultKeys: string[];
  vaultKeyEntries?: VaultKey[];
  modelHint?: string;
  inlineKeyPlaceholder?: string;
  hideLocalPresets?: boolean;
  onChange: (patch: Partial<ApiModelFieldsValue>) => void;
  onModelChange: (model: string) => void;
}) {
  const toast = useToast();
  const [models, setModels] = useState<DiscoveredModel[]>([]);
  const [loading, setLoading] = useState(false);
  const [openList, setOpenList] = useState(false);
  const [typingFilter, setTypingFilter] = useState(false);
  const [savedEps, setSavedEps] = useState<SavedEndpoint[]>(() => loadSavedEndpoints());
  const [editingBoundUrl, setEditingBoundUrl] = useState(false);
  const [boundUrlDraft, setBoundUrlDraft] = useState("");
  const [savingBoundUrl, setSavingBoundUrl] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);

  // A vault key bound to a URL decides where requests go (the backend enforces the same).
  const boundEntry = findVaultKey(vaultKeyEntries, value.key_ref);
  const boundUrl = cleanUrl(boundEntry?.base_url);
  useEffect(() => {
    if (boundUrl && cleanUrl(value.base_url) !== boundUrl) onChange({ base_url: boundUrl });
  }, [boundUrl, value.base_url, onChange]);
  useEffect(() => {
    setEditingBoundUrl(false);
  }, [value.key_ref]);

  const saveBoundUrl = async () => {
    if (!boundEntry || savingBoundUrl) return;
    const nextUrl = cleanUrl(boundUrlDraft);
    setSavingBoundUrl(true);
    try {
      await api.god("POST", "/api/v1/god/keys", {
        key_name: boundEntry.name,
        api_key: "",
        provider: value.provider,
        base_url: nextUrl,
        persist_local: true,
      });
      onChange({ base_url: nextUrl });
      MODEL_CACHE.clear();
      window.dispatchEvent(new Event(VAULT_KEYS_SYNC_EVENT));
      setEditingBoundUrl(false);
      toast(nextUrl ? `已更新密钥 ${boundEntry.key_ref} 的地址（共用模板已同步）` : `已取消密钥 ${boundEntry.key_ref} 的固定地址`);
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setSavingBoundUrl(false);
    }
  };

  const effBaseUrl = boundUrl || cleanUrl(value.base_url);
  const inlineTrim = value.inline_key.trim();
  const inlineFp = inlineTrim ? `inline:${inlineTrim.length}:${inlineTrim.slice(-4)}` : "";
  const cacheKey = `${value.provider}|${effBaseUrl}|${value.key_ref}|${inlineFp}`;

  // Clear model cache whenever vault keys are added/edited/deleted
  useEffect(() => {
    const onVaultChange = () => {
      MODEL_CACHE.clear();
    };
    window.addEventListener(VAULT_KEYS_SYNC_EVENT, onVaultChange);
    return () => window.removeEventListener(VAULT_KEYS_SYNC_EVENT, onVaultChange);
  }, []);

  // Keep saved profile list synced across multiple seat editors on the same page
  useEffect(() => {
    const sync = () => setSavedEps(loadSavedEndpoints());
    window.addEventListener(EP_SYNC_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(EP_SYNC_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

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
          base_url: effBaseUrl || null,
          api_key_ref: value.key_ref || null,
          inline_api_key: value.inline_key.trim() || null,
        });
        const list = res.models ?? [];
        MODEL_CACHE.set(cacheKey, list);
        setModels(list);
        if (effBaseUrl || value.key_ref) {
          rememberApiEndpoint({
            provider: value.provider,
            base_url: effBaseUrl,
            key_ref: boundEntry?.key_ref ?? value.key_ref,
            model: value.model,
            reasoning_effort: value.reasoning_effort,
            total_turn_timeout_sec: value.total_turn_timeout_sec,
          });
          setSavedEps(loadSavedEndpoints());
        }
        if (!silent) {
          if (list.length) {
            setTypingFilter(false);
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
    [boundEntry?.key_ref, cacheKey, effBaseUrl, toast, value.inline_key, value.key_ref, value.model, value.provider, value.reasoning_effort, value.total_turn_timeout_sec],
  );

  // Auto-fetch models silently only when explicit credentials exist (key_ref chosen, inline_key typed) or loopback base_url
  useEffect(() => {
    if (MODEL_CACHE.has(cacheKey)) {
      setModels(MODEL_CACHE.get(cacheKey)!);
      return;
    }
    const isLocal = isLoopbackBaseUrl(effBaseUrl);
    const canTryAuto = Boolean(value.inline_key.trim() || value.key_ref || isLocal);
    if (!canTryAuto) {
      setModels([]);
      return;
    }
    const timer = window.setTimeout(() => {
      void fetchModels(true, false);
    }, 480);
    return () => window.clearTimeout(timer);
  }, [cacheKey, effBaseUrl, fetchModels, value.inline_key, value.key_ref]);

  // Close dropdown when clicking outside
  useEffect(() => {
    if (!openList) return;
    const onDown = (ev: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(ev.target as Node)) setOpenList(false);
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [openList]);

  const currentModelInList = useMemo(() => {
    const q = value.model.trim().toLowerCase();
    if (!q || !models.length) return true;
    return models.some((m) => m.id.toLowerCase() === q);
  }, [models, value.model]);

  const filtered = useMemo(() => {
    if (!typingFilter) return models;
    const q = value.model.trim().toLowerCase();
    if (!q) return models;
    const exact = models.some((m) => m.id.toLowerCase() === q);
    if (exact) return models;
    return models.filter((m) => m.id.toLowerCase().includes(q) || m.label.toLowerCase().includes(q));
  }, [models, typingFilter, value.model]);

  const canSaveProfile = Boolean(value.base_url.trim() || value.key_ref || value.model.trim());
  const curTimeout = typeof value.total_turn_timeout_sec === "number" && Number.isFinite(value.total_turn_timeout_sec) ? value.total_turn_timeout_sec : 0;
  const hasCustomTimeout = !TURN_TIMEOUT_OPTIONS.some((o) => o.value === curTimeout);

  const saveCurrentProfile = () => {
    if (!canSaveProfile) return;
    rememberApiEndpoint({
      provider: value.provider,
      base_url: value.base_url,
      key_ref: value.key_ref,
      model: value.model,
      reasoning_effort: value.reasoning_effort ?? "default",
      total_turn_timeout_sec: curTimeout,
    });
    setSavedEps(loadSavedEndpoints());
    if (value.inline_key.trim()) {
      toast("已存为常用配置（临时粘贴的 Key 不会写入；存为模型模板会自动安全保存 Key）");
    } else {
      toast("已存为常用 API 配置");
    }
  };

  return (
    <div className="col" style={{ gap: 10, paddingTop: 12 }}>
      <div className="row wrap" style={{ gap: 6, alignItems: "center" }}>
        {(["openai_compatible", "anthropic", "gemini"] as const).map((p) => (
          <Chip key={p} active={value.provider === p} layoutGroup={`prov-${uid}`} onClick={() => onChange({ provider: p })}>
            {p === "openai_compatible" ? "OpenAI 兼容" : p === "anthropic" ? "Anthropic" : "Gemini"}
          </Chip>
        ))}
        {!hideLocalPresets && (
          <div className="row" style={{ gap: 5, marginLeft: "auto", minWidth: 0 }}>
            {savedEps.length > 0 && (
              <select
                className="select"
                value=""
                onChange={(e) => {
                  const picked = savedEps.find((x) => x.id === e.target.value);
                  if (!picked) return;
                  const pickedEntry = findVaultKey(vaultKeyEntries, picked.key_ref);
                  const patch: Partial<ApiModelFieldsValue> = {
                    provider: picked.provider,
                    base_url: cleanUrl(pickedEntry?.base_url) || picked.base_url,
                    key_ref: pickedEntry?.key_ref ?? picked.key_ref,
                    ...(picked.key_ref ? { inline_key: "" } : {}),
                  };
                  if (picked.reasoning_effort !== undefined) patch.reasoning_effort = picked.reasoning_effort;
                  if (picked.total_turn_timeout_sec !== undefined) patch.total_turn_timeout_sec = picked.total_turn_timeout_sec;
                  onChange(patch);
                  if (picked.model) {
                    onModelChange(picked.model);
                  }
                  toast(`已填入配置：${picked.label}`);
                }}
                style={{ maxWidth: 210, height: 28, fontSize: 11.5, padding: "0 24px 0 9px" }}
                title="一键填入完整单座 API 配置（含服务商、地址、密钥绑定、模型、思考强度与超时）"
              >
                <option value="">常用 API 配置…</option>
                {savedEps.map((ep) => (
                  <option key={ep.id} value={ep.id}>
                    {ep.label}
                  </option>
                ))}
              </select>
            )}
            {canSaveProfile && (
              <Btn
                size="xs"
                onClick={saveCurrentProfile}
                title="将当前单座服务商、URL、密钥引用、模型与推理设置存为常用配置"
                style={{ height: 28, padding: "0 9px", fontSize: 11.5 }}
              >
                存配置
              </Btn>
            )}
          </div>
        )}
      </div>

      <div className="row" style={{ gap: 8 }}>
        <select
          className="select"
          value={boundEntry?.key_ref ?? value.key_ref}
          onChange={(e) => {
            const nextRef = e.target.value;
            const entry = findVaultKey(vaultKeyEntries, nextRef);
            // Always replace the URL: keeping the previous key's relay URL would send the
            // newly chosen key (e.g. an official one) to that relay.
            const nextPatch: Partial<ApiModelFieldsValue> = { key_ref: nextRef, base_url: cleanUrl(entry?.base_url) };
            if (nextRef) {
              nextPatch.inline_key = "";
            }
            if (entry?.provider && VALID_PROVIDERS.includes(entry.provider as ApiProvider)) {
              nextPatch.provider = entry.provider as ApiProvider;
            }
            onChange(nextPatch);
          }}
          style={{ maxWidth: 250 }}
        >
          <option value="">密钥：自动 / 环境变量</option>
          {value.key_ref && !boundEntry && !vaultKeys.includes(value.key_ref) && (
            <option value={value.key_ref}>{value.key_ref}（未找到，请重贴 Key）</option>
          )}
          {vaultKeys.map((k) => {
            const entry = vaultKeyEntries?.find((x) => x.key_ref === k);
            let hostTag = "";
            if (entry?.base_url) {
              try {
                hostTag = ` · ${new URL(entry.base_url).host.replace(/^api\./, "")}`;
              } catch {
                hostTag = ` · ${entry.base_url.slice(0, 22)}`;
              }
            }
            return (
              <option key={k} value={k}>
                {k}
                {hostTag}
              </option>
            );
          })}
        </select>
        <input
          className="input mono"
          type="password"
          placeholder={inlineKeyPlaceholder ?? "或直接粘贴 Key（仅本次有效；存模板会自动入库）"}
          value={value.inline_key}
          onChange={(e) => {
            const nextInline = e.target.value;
            onChange({
              inline_key: nextInline,
              ...(nextInline.trim() ? { key_ref: "" } : {}),
            });
          }}
          autoComplete="off"
        />
      </div>
      {!value.key_ref && !value.inline_key.trim() && !implicitKeyAllowed(value.provider, value.base_url) && (
        <div style={{ fontSize: 11.5, color: "var(--warn)", lineHeight: 1.45 }}>
          这个接口地址没有绑定密钥，开局会被拒绝（不会把环境变量里的官方 Key 发给第三方）。请在上方选择已存密钥，或直接粘贴 Key。
        </div>
      )}

      <div className="col" style={{ gap: 4 }}>
        <div className="row" style={{ gap: 6 }}>
          <input
            className="input"
            placeholder="Base URL（可空，默认按服务商识别）"
            value={editingBoundUrl ? boundUrlDraft : (boundUrl || value.base_url)}
            disabled={Boolean(boundUrl) && !editingBoundUrl}
            title={boundUrl && !editingBoundUrl ? "地址跟随当前密钥；点右侧「改地址」可直接更新" : undefined}
            onChange={(e) => {
              if (editingBoundUrl) setBoundUrlDraft(e.target.value);
              else onChange({ base_url: e.target.value });
            }}
            onKeyDown={(e) => {
              if (editingBoundUrl && e.key === "Enter") {
                e.preventDefault();
                void saveBoundUrl();
              }
              if (editingBoundUrl && e.key === "Escape") {
                setEditingBoundUrl(false);
              }
            }}
          />
          {boundEntry && boundUrl && !value.inline_key.trim() && (
            editingBoundUrl ? (
              <>
                <Btn size="xs" variant="primary" disabled={savingBoundUrl} onClick={() => void saveBoundUrl()} style={{ flexShrink: 0 }}>
                  {savingBoundUrl ? "保存中…" : "保存"}
                </Btn>
                <Btn size="xs" disabled={savingBoundUrl} onClick={() => setEditingBoundUrl(false)} style={{ flexShrink: 0 }}>
                  取消
                </Btn>
              </>
            ) : (
              <Btn
                size="xs"
                onClick={() => {
                  setBoundUrlDraft(boundUrl);
                  setEditingBoundUrl(true);
                }}
                title="修改这把已存密钥的接口地址（所有共用它的模板会自动同步）"
                style={{ flexShrink: 0 }}
              >
                改地址
              </Btn>
            )
          )}
        </div>
        {boundUrl && (
          <span className="muted" style={{ fontSize: 11.5 }}>
            {editingBoundUrl
              ? `保存后将同步更新已存密钥 ${boundEntry?.key_ref ?? value.key_ref} 的地址（共用模板一起生效）`
              : `地址跟随已存密钥 ${boundEntry?.key_ref ?? value.key_ref}；要换 Key 直接在上方粘贴即可。`}
          </span>
        )}
      </div>

      <div ref={boxRef} style={{ position: "relative" }}>
        <div className="row" style={{ gap: 8 }}>
          <div style={{ position: "relative", flex: 1, minWidth: 0 }}>
            <input
              className="input mono"
              placeholder={models.length ? `搜索或点选模型（已载入 ${models.length} 个）` : `模型 ID，${modelHint ?? "如 grok-4"}`}
              value={value.model}
              onFocus={() => {
                if (models.length > 0) {
                  setTypingFilter(false);
                  setOpenList(true);
                }
              }}
              onChange={(e) => {
                onModelChange(e.target.value);
                if (models.length > 0) {
                  setTypingFilter(true);
                  setOpenList(true);
                }
              }}
            />
            {models.length > 0 && (
              <button
                type="button"
                onClick={() => {
                  setTypingFilter(false);
                  setOpenList((v) => !v);
                }}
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
          {openList && models.length > 0 && (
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
                  maxHeight: 220,
                  padding: 6,
                  borderRadius: 12,
                  background: "var(--surface)",
                }}
              >
                {!currentModelInList && value.model.trim() && (
                  <div
                    style={{
                      padding: "5px 8px",
                      marginBottom: 4,
                      borderRadius: 8,
                      background: "var(--warn-soft)",
                      color: "var(--warn)",
                      fontSize: 11.5,
                      lineHeight: 1.45,
                    }}
                  >
                    当前填写的 <span className="mono">{value.model.trim()}</span> 不在该密钥返回的 {models.length} 个模型里（同中转站多个 Key 请核对上方所选密钥）
                  </div>
                )}
                <div className="col" style={{ gap: 2 }}>
                  {filtered.length > 0 ? (
                    filtered.map((m) => {
                      const selected = m.id === value.model;
                      return (
                        <button
                          key={m.id}
                          type="button"
                          onClick={() => {
                            onModelChange(m.id);
                            setTypingFilter(false);
                            setOpenList(false);
                            if (value.base_url.trim() || value.key_ref) {
                              rememberApiEndpoint({
                                provider: value.provider,
                                base_url: value.base_url,
                                key_ref: value.key_ref,
                                model: m.id,
                                reasoning_effort: value.reasoning_effort ?? "default",
                                total_turn_timeout_sec: curTimeout,
                              });
                            }
                          }}
                          className="row between"
                          style={{
                            width: "100%",
                            textAlign: "left",
                            padding: "7px 10px",
                            borderRadius: 9,
                            border: 0,
                            cursor: "pointer",
                            background: selected ? "var(--accent-wash)" : "transparent",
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
                    })
                  ) : (
                    <div className="row between" style={{ padding: "6px 8px", fontSize: 12 }}>
                      <span className="muted">没有匹配「{value.model.trim()}」的模型</span>
                      <button
                        type="button"
                        onClick={() => setTypingFilter(false)}
                        style={{ border: 0, background: "transparent", color: "var(--accent-deep)", cursor: "pointer", fontSize: 12 }}
                      >
                        显示全部 {models.length} 个
                      </button>
                    </div>
                  )}
                </div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      <div className="row wrap between" style={{ gap: "8px 12px", alignItems: "center" }}>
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

        <label className="row" style={{ gap: 6, alignItems: "center" }}>
          <span className="muted" style={{ fontSize: 11.5, whiteSpace: "nowrap" }}>
            单轮总超时
          </span>
          <select
            className="select"
            value={String(curTimeout)}
            onChange={(e) => onChange({ total_turn_timeout_sec: Number(e.target.value) })}
            style={{ width: "auto", minWidth: 140, height: 28, fontSize: 11.5, padding: "0 24px 0 9px" }}
            title="单轮模型总耗时上限：0 = 只要流式仍在持续输出就不强杀，仅由 90s 无输出防断流守护"
          >
            {TURN_TIMEOUT_OPTIONS.map((opt) => (
              <option key={opt.value} value={String(opt.value)}>
                {opt.label}
              </option>
            ))}
            {hasCustomTimeout && (
              <option value={String(curTimeout)}>{curTimeout} 秒</option>
            )}
          </select>
        </label>
      </div>
    </div>
  );
}
