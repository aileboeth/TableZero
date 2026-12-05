import { AnimatePresence, motion } from "motion/react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, errorText } from "../api/client";
import {
  brandMeta,
  CUSTOM_BRAND_ID,
  MODEL_BRAND_OPTIONS,
  sanitizeSeatTemplate,
  useModelPresets,
} from "../api/modelPresets";
import type {
  AdapterType,
  ApiProviderKind,
  LineupPreset,
  LineupSeatTemplate,
  ModelPreset,
  ReasoningEffortKind,
  VaultKey,
} from "../api/types";
import { ADAPTERS, BRAND_PRESETS, adapterMeta } from "../constants";
import { ApiModelFields, findVaultKey, implicitKeyAllowed, keyRefName, type ApiModelFieldsValue } from "../ui/ApiModelFields";
import { Modal, useToast } from "../ui/kit";
import { Btn, Chip, Segmented, spring } from "../ui/motion";

export type { VaultKey };

const VAULT_KEYS_SYNC_EVENT = "tz:vault-keys-changed";
export const LINEUPS_SYNC_EVENT = "tz:lineups-changed";

const SOURCE_LABEL: Record<string, string> = {
  local: "本地永久",
  env_file: ".env",
  env: "环境变量",
  vault: "仅内存",
};

const PROVIDER_LABEL: Record<string, string> = {
  openai_compatible: "OpenAI 兼容",
  anthropic: "Anthropic",
  gemini: "Gemini",
};

const EFFORT_LABEL: Record<string, string> = {
  default: "默认思考",
  none: "关·极速",
  low: "低思考",
  medium: "中思考",
  high: "高思考",
};

export function notifyVaultKeysChanged() {
  window.dispatchEvent(new Event(VAULT_KEYS_SYNC_EVENT));
}

export function notifyLineupsChanged() {
  window.dispatchEvent(new Event(LINEUPS_SYNC_EVENT));
}

export function useVaultKeys(open = true) {
  const [keys, setKeys] = useState<VaultKey[]>([]);
  const refresh = useCallback(async () => {
    try {
      const r = await api.god<{ keys: VaultKey[] }>("GET", "/api/v1/god/keys");
      setKeys(r.keys ?? []);
    } catch {
      /* ignore */
    }
  }, []);
  useEffect(() => {
    if (open) void refresh();
  }, [open, refresh]);
  useEffect(() => {
    const sync = () => {
      if (open) void refresh();
    };
    window.addEventListener(VAULT_KEYS_SYNC_EVENT, sync);
    return () => window.removeEventListener(VAULT_KEYS_SYNC_EVENT, sync);
  }, [open, refresh]);
  return { keys, refresh };
}

export type VaultDialogTab = "keys" | "models" | "lineups";

export function KeysButton({
  size,
  label = "密钥与模板",
  initialTab = "keys",
  initialBrand,
}: {
  size?: "xs" | "sm" | "md";
  label?: string;
  initialTab?: VaultDialogTab;
  initialBrand?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Btn size={size} onClick={() => setOpen(true)}>
        <KeyIcon /> {label}
      </Btn>
      <KeysDialog open={open} onClose={() => setOpen(false)} initialTab={initialTab} initialBrand={initialBrand} />
    </>
  );
}

function KeyIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
      <circle cx="8" cy="15" r="4" />
      <path d="M10.8 12.2 20 3m-3 3 3 3m-6 0 2 2" />
    </svg>
  );
}

/** Same rule as the backend: letters (incl. Chinese), digits, `.`, `_`, `-`; max 64. */
const KEY_NAME_RE = /^[\p{L}\p{N}_.-]{1,64}$/u;

function normalizeUrlForMatch(raw: string | undefined | null): string {
  return (raw ?? "").trim().replace(/\/+$/, "").toLowerCase();
}

export function deriveVaultKeyName(provider: ApiProviderKind, baseUrl: string, fallbackBrand?: string): string {
  const clean = baseUrl.trim();
  if (clean) {
    try {
      const host = new URL(clean).hostname.toLowerCase().replace(/^www\./, "").replace(/^api\./, "");
      if (host.includes("dashscope")) return "bailian";
      if (host === "x.ai") return "xai";
      if (host.includes("deepseek")) return "deepseek";
      if (host.includes("openrouter")) return "openrouter";
      if (host.includes("openai.com")) return "openai";
      if (host.includes("anthropic.com")) return "anthropic";
      if (host.includes("googleapis.com")) return "gemini";
      const slug = host
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-+|-+$/g, "")
        .slice(0, 24);
      if (slug) return slug;
    } catch {
      /* ignore invalid URL */
    }
  }
  if (fallbackBrand && fallbackBrand !== CUSTOM_BRAND_ID) return fallbackBrand.toLowerCase();
  return provider === "anthropic" ? "anthropic" : provider === "gemini" ? "gemini" : "openai";
}

/** Auto-deposit a pasted inline API key + URL into permanent local KeyVault WITHOUT overwriting existing keys.
 * A single relay URL often hosts multiple distinct API keys (e.g., separate GPT & Grok keys on the same relay),
 * so we include the brand suffix and guarantee a unique key name rather than clobbering by base_url.
 */
export async function depositInlineKeyToVault(opts: {
  inlineKey: string;
  provider: ApiProviderKind;
  baseUrl: string;
  existingKeys: VaultKey[];
  fallbackBrand?: string;
}): Promise<string> {
  const hostBase = deriveVaultKeyName(opts.provider, opts.baseUrl, opts.fallbackBrand);
  const brandSlug =
    opts.fallbackBrand && opts.fallbackBrand !== CUSTOM_BRAND_ID
      ? opts.fallbackBrand
          .trim()
          .toLowerCase()
          .replace(/[^a-z0-9_-]+/g, "")
      : "";
  const preferred = brandSlug && !hostBase.includes(brandSlug) ? `${hostBase}-${brandSlug}` : hostBase;
  const taken = new Set(opts.existingKeys.map((k) => k.name.toLowerCase()));
  let keyName = preferred;
  if (taken.has(keyName.toLowerCase())) {
    for (let i = 2; i < 99; i++) {
      const candidate = `${preferred}-${i}`;
      if (!taken.has(candidate.toLowerCase())) {
        keyName = candidate;
        break;
      }
    }
  }
  const res = await api.god<{ key_ref: string }>("POST", "/api/v1/god/keys", {
    key_name: keyName,
    api_key: opts.inlineKey.trim(),
    provider: opts.provider,
    base_url: opts.baseUrl.trim(),
    persist_local: true,
  });
  notifyVaultKeysChanged();
  return res.key_ref;
}

interface ModelEditorDraft {
  id?: string;
  brand: string;
  name: string;
  display_name: string;
  avatar_color: string;
  adapter_type: AdapterType;
  model_label: string;
  apiCfg: ApiModelFieldsValue;
}

function blankModelDraft(brandId: string): ModelEditorDraft {
  const builtin = BRAND_PRESETS.find((b) => b.id === brandId);
  const bm = brandMeta(brandId);
  return {
    brand: bm.id,
    name: "",
    display_name: bm.id === CUSTOM_BRAND_ID ? "" : bm.display_name,
    avatar_color: bm.color,
    adapter_type: builtin?.adapter_type ?? "api_hosted",
    model_label: builtin?.model_label ?? "",
    apiCfg: {
      provider: builtin?.provider ?? "openai_compatible",
      model: "",
      base_url: builtin?.base_url ?? "",
      key_ref: "",
      inline_key: "",
      reasoning_effort: "default",
      total_turn_timeout_sec: 0,
    },
  };
}

function presetToEditorDraft(mp: ModelPreset, asCopy = false): ModelEditorDraft {
  const t = mp.seat;
  const bm = brandMeta(mp.brand);
  return {
    id: asCopy ? undefined : mp.id,
    brand: mp.brand,
    name: asCopy ? `${mp.name} 副本` : mp.name,
    display_name: t.display_name || bm.display_name,
    avatar_color: t.avatar_color || bm.color,
    adapter_type: t.adapter_type ?? "api_hosted",
    model_label: t.model_label ?? "",
    apiCfg: {
      provider: t.provider ?? "openai_compatible",
      model: t.model ?? "",
      base_url: t.base_url ?? "",
      key_ref: t.api_key_ref ?? "",
      inline_key: "",
      reasoning_effort: (t.reasoning_effort ?? "default") as ReasoningEffortKind,
      total_turn_timeout_sec: typeof t.total_turn_timeout_sec === "number" ? t.total_turn_timeout_sec : 0,
    },
  };
}

export function KeysDialog({
  open,
  onClose,
  initialTab = "keys",
  initialBrand,
}: {
  open: boolean;
  onClose: () => void;
  initialTab?: VaultDialogTab;
  initialBrand?: string;
}) {
  const toast = useToast();
  const { keys, refresh: refreshKeys } = useVaultKeys(open);
  const { presets: modelPresets, savePreset, deletePreset, refresh: refreshModelPresets } = useModelPresets(open);
  const [lineups, setLineups] = useState<LineupPreset[]>([]);

  const [tab, setTab] = useState<VaultDialogTab>(initialTab);
  const [brandFilter, setBrandFilter] = useState<string>(initialBrand || "all");

  // Key editor state
  const [editingKeyName, setEditingKeyName] = useState<string | null>(null);
  const [editingKeyRef, setEditingKeyRef] = useState<string | null>(null);
  const [keyName, setKeyName] = useState("");
  const [keyProvider, setKeyProvider] = useState<ApiProviderKind>("openai_compatible");
  const [keyBaseUrl, setKeyBaseUrl] = useState("");
  const [keySecret, setKeySecret] = useState("");
  const [savingKey, setSavingKey] = useState(false);
  const [testingKeyRef, setTestingKeyRef] = useState<string | null>(null);
  const [confirmDelKey, setConfirmDelKey] = useState<string | null>(null);

  // Model template editor state
  const [modelDraft, setModelDraft] = useState<ModelEditorDraft | null>(null);
  const [savingModel, setSavingModel] = useState(false);
  const [confirmDelPreset, setConfirmDelPreset] = useState<string | null>(null);

  // Lineup action state
  const [confirmDelLineup, setConfirmDelLineup] = useState<string | null>(null);
  const [busyLineupId, setBusyLineupId] = useState<string | null>(null);

  const refreshLineups = useCallback(async () => {
    try {
      const r = await api.god<{ lineups: LineupPreset[] }>("GET", "/api/v1/god/lineups");
      setLineups(r.lineups ?? []);
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    setTab(initialTab);
    if (initialBrand) setBrandFilter(initialBrand);
    void refreshLineups();
    void refreshModelPresets();
  }, [open, initialTab, initialBrand, refreshLineups, refreshModelPresets]);

  useEffect(() => {
    const sync = () => {
      if (open) void refreshLineups();
    };
    window.addEventListener(LINEUPS_SYNC_EVENT, sync);
    return () => window.removeEventListener(LINEUPS_SYNC_EVENT, sync);
  }, [open, refreshLineups]);

  useEffect(() => {
    if (!confirmDelKey) return;
    const t = setTimeout(() => setConfirmDelKey(null), 3200);
    return () => clearTimeout(t);
  }, [confirmDelKey]);

  useEffect(() => {
    if (!confirmDelPreset) return;
    const t = setTimeout(() => setConfirmDelPreset(null), 3200);
    return () => clearTimeout(t);
  }, [confirmDelPreset]);

  useEffect(() => {
    if (!confirmDelLineup) return;
    const t = setTimeout(() => setConfirmDelLineup(null), 3200);
    return () => clearTimeout(t);
  }, [confirmDelLineup]);

  const resetKeyForm = () => {
    setEditingKeyName(null);
    setEditingKeyRef(null);
    setKeyName("");
    setKeyProvider("openai_compatible");
    setKeyBaseUrl("");
    setKeySecret("");
  };

  const saveKey = async () => {
    const finalName = (editingKeyName ?? keyName).trim() || "default";
    if (!editingKeyName && !keySecret.trim()) {
      toast("新增密钥必须填写 API Key", "err");
      return;
    }
    if (!editingKeyName && !KEY_NAME_RE.test(finalName)) {
      toast("名称只能用字母（含中文）、数字、点、下划线和连字符，不能有空格或 /", "err");
      return;
    }
    setSavingKey(true);
    try {
      const saved = await api.god<{ key_ref?: string }>("POST", "/api/v1/god/keys", {
        key_name: finalName,
        api_key: keySecret.trim(),
        provider: keyProvider,
        base_url: keyBaseUrl.trim(),
        persist_local: true,
      });
      const shownRef = saved?.key_ref || editingKeyRef || `vault:${finalName}`;
      toast(editingKeyName ? `已更新接口「${shownRef}」` : `已永久存入「${shownRef}」`);
      resetKeyForm();
      await refreshKeys();
      notifyVaultKeysChanged();
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setSavingKey(false);
    }
  };

  const testKeyModels = async (k: VaultKey) => {
    setTestingKeyRef(k.key_ref);
    try {
      const res = await api.god<{ models: { id: string }[]; base_url: string }>("POST", "/api/v1/god/models", {
        provider: (k.provider || "openai_compatible") as ApiProviderKind,
        base_url: k.base_url || null,
        api_key_ref: k.key_ref,
      });
      const count = res.models?.length ?? 0;
      toast(`连通成功：${k.key_ref} 拉取到 ${count} 个可用模型`);
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setTestingKeyRef(null);
    }
  };

  const keyUsageCount = useMemo(() => {
    const map: Record<string, number> = {};
    for (const mp of modelPresets) {
      const norm = keyRefName(mp.seat.api_key_ref);
      if (norm) map[norm] = (map[norm] ?? 0) + 1;
    }
    return map;
  }, [modelPresets]);

  const brandCounts = useMemo(() => {
    const map: Record<string, number> = {};
    for (const mp of modelPresets) {
      map[mp.brand] = (map[mp.brand] ?? 0) + 1;
    }
    return map;
  }, [modelPresets]);

  const visiblePresets = useMemo(() => {
    if (brandFilter === "all") return modelPresets;
    return modelPresets.filter((p) => p.brand === brandFilter);
  }, [modelPresets, brandFilter]);

  const commitModelDraft = async () => {
    if (!modelDraft || savingModel) return;
    const cleanName = modelDraft.name.trim();
    if (!cleanName) {
      toast("请填写模板名称", "err");
      return;
    }
    setSavingModel(true);
    try {
      const bm = brandMeta(modelDraft.brand);
      const seat: LineupSeatTemplate = {
        display_name: modelDraft.display_name.trim() || bm.display_name,
        avatar_color: modelDraft.avatar_color || bm.color,
        adapter_type: modelDraft.adapter_type,
        brand: modelDraft.brand,
      };
      if (modelDraft.adapter_type === "api_hosted") {
        let resolvedKeyRef = modelDraft.apiCfg.key_ref.trim();
        let autoDeposited = false;
        if (!resolvedKeyRef && modelDraft.apiCfg.inline_key.trim()) {
          resolvedKeyRef = await depositInlineKeyToVault({
            inlineKey: modelDraft.apiCfg.inline_key,
            provider: modelDraft.apiCfg.provider,
            baseUrl: modelDraft.apiCfg.base_url,
            existingKeys: keys,
            fallbackBrand: modelDraft.brand,
          });
          await refreshKeys();
          autoDeposited = true;
        }
        seat.provider = modelDraft.apiCfg.provider;
        seat.model = modelDraft.apiCfg.model.trim();
        seat.base_url = modelDraft.apiCfg.base_url.trim();
        seat.api_key_ref = resolvedKeyRef;
        seat.reasoning_effort = modelDraft.apiCfg.reasoning_effort ?? "default";
        seat.total_turn_timeout_sec = modelDraft.apiCfg.total_turn_timeout_sec ?? 0;
        const saved = await savePreset({
          id: modelDraft.id,
          brand: modelDraft.brand,
          name: cleanName,
          seat: sanitizeSeatTemplate(seat, 0),
        });
        setModelDraft(null);
        setBrandFilter(saved.brand);
        toast(
          autoDeposited
            ? `已自动存入密钥 ${resolvedKeyRef} 并保存 ${bm.display_name} 模板「${saved.name}」`
            : modelDraft.id
              ? `已更新 ${bm.display_name} 模板「${saved.name}」`
              : `已保存 ${bm.display_name} 模板「${saved.name}」`,
        );
        return;
      } else if (modelDraft.model_label.trim()) {
        seat.model_label = modelDraft.model_label.trim();
      }
      const saved = await savePreset({
        id: modelDraft.id,
        brand: modelDraft.brand,
        name: cleanName,
        seat: sanitizeSeatTemplate(seat, 0),
      });
      setModelDraft(null);
      setBrandFilter(saved.brand);
      toast(modelDraft.id ? `已更新 ${bm.display_name} 模板「${saved.name}」` : `已保存 ${bm.display_name} 模板「${saved.name}」`);
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setSavingModel(false);
    }
  };

  // Helper: only auto-match a vault key when EXACTLY ONE saved key uses that base_url
  // (never guess between multiple distinct API keys on the same relay!).
  const findMatchingKeyForUrl = useCallback(
    (baseUrl: string | undefined): VaultKey | null => {
      const norm = normalizeUrlForMatch(baseUrl);
      if (!norm) return null;
      const hits = keys.filter((k) => normalizeUrlForMatch(k.base_url) === norm);
      return hits.length === 1 ? hits[0] : null;
    },
    [keys],
  );

  const matchableModelPresets = useMemo(
    () =>
      modelPresets.filter(
        (mp) =>
          mp.seat.adapter_type === "api_hosted" &&
          !mp.seat.api_key_ref?.trim() &&
          findMatchingKeyForUrl(mp.seat.base_url) !== null,
      ),
    [modelPresets, findMatchingKeyForUrl],
  );

  const autoBindModelPresetKeys = async () => {
    if (!matchableModelPresets.length) return;
    setSavingModel(true);
    try {
      let count = 0;
      for (const mp of matchableModelPresets) {
        const matched = findMatchingKeyForUrl(mp.seat.base_url);
        if (!matched) continue;
        await savePreset({
          id: mp.id,
          brand: mp.brand,
          name: mp.name,
          description: mp.description ?? "",
          seat: {
            ...mp.seat,
            api_key_ref: matched.key_ref,
            provider: (matched.provider || mp.seat.provider || "openai_compatible") as ApiProviderKind,
          },
        });
        count++;
      }
      toast(`已按 Base URL 为 ${count} 个模型模板自动补绑密钥`);
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setSavingModel(false);
    }
  };

  const autoBindLineupKeys = async (lp: LineupPreset) => {
    setBusyLineupId(lp.id);
    try {
      let boundCount = 0;
      const nextSeats = lp.seats.map((s) => {
        if (s.adapter_type !== "api_hosted" || (s.api_key_ref && s.api_key_ref.trim())) return s;
        const matched = findMatchingKeyForUrl(s.base_url);
        if (!matched) return s;
        boundCount++;
        return {
          ...s,
          api_key_ref: matched.key_ref,
          provider: (matched.provider || s.provider || "openai_compatible") as ApiProviderKind,
        };
      });
      if (boundCount === 0) {
        toast("未找到同 Base URL 的已存密钥，请先在「接口与密钥」存入对应地址的 Key", "err");
        return;
      }
      await api.god("POST", "/api/v1/god/lineups", {
        id: lp.id,
        name: lp.name,
        description: lp.description ?? "",
        seats: nextSeats,
      });
      await refreshLineups();
      notifyLineupsChanged();
      toast(`已为「${lp.name}」自动补绑 ${boundCount} 个席位的密钥`);
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setBusyLineupId(null);
    }
  };

  const splitLineupToModelPresets = async (lp: LineupPreset) => {
    setBusyLineupId(lp.id);
    try {
      let created = 0;
      for (const s of lp.seats) {
        const brand = (s.brand || CUSTOM_BRAND_ID).toLowerCase();
        const matchedKey = s.adapter_type === "api_hosted" && !s.api_key_ref ? findMatchingKeyForUrl(s.base_url) : null;
        const enrichedSeat: LineupSeatTemplate = matchedKey
          ? { ...s, api_key_ref: matchedKey.key_ref, brand }
          : { ...s, brand };
        const tplName =
          s.adapter_type === "api_hosted" && s.model
            ? s.model.slice(0, 48)
            : s.model_label?.trim() || `${s.display_name || brandMeta(brand).display_name}（${lp.name}）`;
        const alreadyExists = modelPresets.some((p) => p.brand === brand && p.name === tplName);
        if (alreadyExists) continue;
        await savePreset({
          brand,
          name: tplName,
          description: `拆自整桌阵容「${lp.name}」`,
          seat: enrichedSeat,
        });
        created++;
      }
      if (created > 0) {
        toast(`已从「${lp.name}」拆出 ${created} 个单模型模板`);
        setTab("models");
        setBrandFilter("all");
      } else {
        toast("该阵容里的模型模板都已存在，无需重复拆出");
      }
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setBusyLineupId(null);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="密钥与模板库" width={780}>
      <div className="row between wrap" style={{ gap: 10, marginBottom: 14 }}>
        <Segmented
          id="vault-hub-tabs"
          value={tab}
          onChange={setTab}
          options={[
            { value: "keys", label: `接口与密钥 (${keys.length})` },
            { value: "models", label: `模型模板 (${modelPresets.length})` },
            { value: "lineups", label: `整桌阵容 (${lineups.length})` },
          ]}
        />
        <span className="muted" style={{ fontSize: 12 }}>
          全部永久保存在本机 <span className="kbd">data/</span>，与建房页实时互通
        </span>
      </div>

      {/* ─────────────── TAB 1: API Providers & Keys ─────────────── */}
      {tab === "keys" && (
        <div className="col" style={{ gap: 14 }}>
          <div className="col" style={{ gap: 8 }}>
            <AnimatePresence initial={false}>
              {keys.map((k) => {
                const refs = keyUsageCount[k.name] ?? 0;
                const armed = confirmDelKey === k.key_ref;
                const isEditing = editingKeyName === k.name;
                return (
                  <motion.div
                    key={k.key_ref}
                    layout
                    initial={{ opacity: 0, y: 6 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, x: -16 }}
                    transition={spring.cascade}
                    className="glass col"
                    style={{
                      padding: "10px 14px",
                      borderRadius: 14,
                      gap: 6,
                      outline: isEditing ? "2px solid var(--accent)" : undefined,
                    }}
                  >
                    <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
                      <b className="mono" style={{ fontSize: 13 }}>
                        {k.key_ref}
                      </b>
                      {k.provider && (
                        <span className="pill info" style={{ fontSize: 11 }}>
                          {PROVIDER_LABEL[k.provider] ?? k.provider}
                        </span>
                      )}
                      <span className="mono muted" style={{ fontSize: 12 }}>
                        {k.masked}
                      </span>
                      <span className="pill" style={{ fontSize: 11 }}>
                        {SOURCE_LABEL[k.source] ?? k.source}
                      </span>
                      <span className="grow" />
                      <Btn
                        size="xs"
                        disabled={testingKeyRef === k.key_ref}
                        onClick={() => void testKeyModels(k)}
                        title="用该密钥与 Base URL 实时拉取一次模型列表验证连通性"
                      >
                        {testingKeyRef === k.key_ref ? "测试中…" : "测连通"}
                      </Btn>
                      <Btn
                        size="xs"
                        onClick={() => {
                          setEditingKeyName(k.name);
                          setEditingKeyRef(k.key_ref);
                          setKeyName(k.name);
                          setKeyProvider((k.provider || "openai_compatible") as ApiProviderKind);
                          setKeyBaseUrl(k.base_url || "");
                          setKeySecret("");
                        }}
                      >
                        编辑
                      </Btn>
                      {k.source === "env" || k.source === "env_file" ? (
                        <span
                          className="muted"
                          style={{ fontSize: 11 }}
                          title="网页不会改你的 .env 文件或系统环境变量；要删除请手动去掉那一行"
                        >
                          在 .env 里删
                        </span>
                      ) : (
                        <Btn
                          size="xs"
                          variant="danger"
                          onClick={async () => {
                            if (!armed) {
                              setConfirmDelKey(k.key_ref);
                              return;
                            }
                            setConfirmDelKey(null);
                            try {
                              const r = await api.god<{ deleted: boolean; reason?: string }>(
                                "DELETE",
                                `/api/v1/god/keys/${encodeURIComponent(k.name)}`,
                              );
                              if (editingKeyName === k.name) resetKeyForm();
                              await refreshKeys();
                              notifyVaultKeysChanged();
                              if (r.deleted) toast(r.reason || `已删除 ${k.key_ref}`);
                              else toast(r.reason || `${k.key_ref} 没有删掉`, "err");
                            } catch (e) {
                              toast(errorText(e), "err");
                            }
                          }}
                        >
                          {armed ? "确认删?" : "删除"}
                        </Btn>
                      )}
                    </div>
                    <div className="row between wrap" style={{ gap: 8, fontSize: 12 }}>
                      <span className="mono muted ellipsis" style={{ maxWidth: 480 }} title={k.base_url || "官方默认地址"}>
                        URL：{k.base_url || "官方默认地址（按协议自动匹配）"}
                      </span>
                      {refs > 0 && (
                        <button
                          type="button"
                          onClick={() => {
                            setTab("models");
                            setBrandFilter("all");
                          }}
                          style={{
                            border: 0,
                            background: "transparent",
                            color: "var(--accent-deep)",
                            fontSize: 11.5,
                            cursor: "pointer",
                            padding: 0,
                          }}
                        >
                          被 {refs} 个模型模板引用 →
                        </button>
                      )}
                    </div>
                  </motion.div>
                );
              })}
            </AnimatePresence>
            {!keys.length && (
              <div className="empty" style={{ padding: 14 }}>
                还没有保存的接口密钥。在下方存入「名称 + 协议 + Base URL + Key」后，建房选密钥会自动带出地址并拉模型。
              </div>
            )}
          </div>

          <div
            className="panel col"
            style={{ padding: 14, borderRadius: 14, background: "var(--surface-2)", gap: 10 }}
          >
            <div className="row between">
              <b style={{ fontSize: 13 }}>
                {editingKeyName ? `编辑接口 · ${editingKeyRef || `vault:${editingKeyName}`}` : "新增接口与密钥（永久存本机）"}
              </b>
              {editingKeyName && (
                <Btn size="xs" onClick={resetKeyForm}>
                  取消编辑
                </Btn>
              )}
            </div>
            <div className="row wrap" style={{ gap: 10, alignItems: "flex-end" }}>
              <div className="field" style={{ width: 195 }}>
                <label>名称（同中转多 Key 请分别起名）</label>
                <input
                  className="input"
                  disabled={!!editingKeyName}
                  value={keyName}
                  onChange={(e) => setKeyName(e.target.value)}
                  placeholder="如 yp-gpt / yp-grok / bailian"
                />
                {!editingKeyName && keyName.trim() && !KEY_NAME_RE.test(keyName.trim()) && (
                  <span style={{ fontSize: 11, color: "var(--danger)" }}>只能用字母（含中文）、数字、. _ -，不能有空格或 /</span>
                )}
                {!editingKeyName && keyName.trim() && keys.some((k) => k.name.toLowerCase() === keyName.trim().toLowerCase()) && (
                  <span style={{ fontSize: 11, color: "var(--warn)" }}>
                    已存在同名密钥，存入将覆盖它（不同 Key 请换个名字）
                  </span>
                )}
              </div>
              <div className="field grow">
                <label>接口协议</label>
                <div className="row wrap" style={{ gap: 6, height: 36, alignItems: "center" }}>
                  {(["openai_compatible", "anthropic", "gemini"] as const).map((p) => (
                    <Chip
                      key={p}
                      active={keyProvider === p}
                      layoutGroup="vault-prov"
                      onClick={() => setKeyProvider(p)}
                    >
                      {PROVIDER_LABEL[p]}
                    </Chip>
                  ))}
                </div>
              </div>
            </div>
            <div className="field">
              <label>Base URL（中转站或兼容接口地址，留空走官方默认）</label>
              <input
                className="input mono"
                value={keyBaseUrl}
                onChange={(e) => setKeyBaseUrl(e.target.value)}
                placeholder="如 https://ai.yp.mk/v1 或 https://dashscope.aliyuncs.com/compatible-mode/v1"
              />
            </div>
            <div className="row" style={{ gap: 10, alignItems: "flex-end" }}>
              <div className="field grow">
                <label>API Key（前端永不回显明文）</label>
                <input
                  className="input mono"
                  type="password"
                  value={keySecret}
                  onChange={(e) => setKeySecret(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && (editingKeyName || keySecret.trim())) {
                      e.preventDefault();
                      void saveKey();
                    }
                  }}
                  placeholder={editingKeyName ? "留空保持原密钥不变，填写则更新" : "sk-…"}
                  autoComplete="off"
                />
              </div>
              <Btn
                variant="primary"
                disabled={savingKey || (!editingKeyName && !keySecret.trim())}
                onClick={() => void saveKey()}
                style={{ height: 38, padding: "0 18px" }}
              >
                {savingKey ? "保存中…" : editingKeyName ? "保存修改" : "永久存入"}
              </Btn>
            </div>
          </div>
        </div>
      )}

      {/* ─────────────── TAB 2: Per-Model Multi-Slot Presets ─────────────── */}
      {tab === "models" && (
        <div className="col" style={{ gap: 12 }}>
          <div className="row between wrap" style={{ gap: 8 }}>
            <div className="row wrap" style={{ gap: 5 }}>
              <button
                type="button"
                onClick={() => {
                  setBrandFilter("all");
                  setModelDraft(null);
                }}
                className="row"
                style={{
                  gap: 4,
                  height: 26,
                  padding: "0 10px",
                  borderRadius: 999,
                  cursor: "pointer",
                  fontSize: 12,
                  border: `1px solid ${brandFilter === "all" ? "var(--accent)" : "var(--line)"}`,
                  background: brandFilter === "all" ? "var(--accent-wash)" : "var(--surface)",
                  color: "var(--tx-0)",
                  fontWeight: brandFilter === "all" ? 600 : 450,
                }}
              >
                全部 <span className="num muted">{modelPresets.length}</span>
              </button>
              {MODEL_BRAND_OPTIONS.map((b) => {
                const on = brandFilter === b.id;
                const cnt = brandCounts[b.id] ?? 0;
                return (
                  <button
                    key={b.id}
                    type="button"
                    onClick={() => {
                      setBrandFilter(b.id);
                      setModelDraft(null);
                    }}
                    className="row"
                    style={{
                      gap: 5,
                      height: 26,
                      padding: "0 9px 0 7px",
                      borderRadius: 999,
                      cursor: "pointer",
                      fontSize: 12,
                      border: `1px solid ${on ? b.color : "var(--line)"}`,
                      background: on ? `${b.color}16` : "var(--surface)",
                      color: "var(--tx-0)",
                      fontWeight: on ? 600 : 450,
                    }}
                  >
                    <i className="dot" style={{ color: b.color, width: 7, height: 7 }} />
                    {b.display_name}
                    {cnt > 0 && <span className="num muted">{cnt}</span>}
                  </button>
                );
              })}
            </div>
            <div className="row" style={{ gap: 6 }}>
              {matchableModelPresets.length > 0 && (
                <Btn
                  size="sm"
                  disabled={savingModel}
                  onClick={() => void autoBindModelPresetKeys()}
                  title="按相同 Base URL 将「接口与密钥」里已存的 Key 自动绑定到未绑密钥的模型模板"
                >
                  一键补绑密钥 ({matchableModelPresets.length})
                </Btn>
              )}
              <Btn
                size="sm"
                variant="primary"
                onClick={() => setModelDraft(blankModelDraft(brandFilter === "all" ? "gpt" : brandFilter))}
              >
                ＋ 新建模型模板
              </Btn>
            </div>
          </div>

          <AnimatePresence initial={false}>
            {modelDraft && (
              <motion.div
                key="model-editor"
                initial={{ opacity: 0, y: -6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -6 }}
                transition={spring.fluid}
                className="panel col"
                style={{ padding: 14, borderRadius: 14, background: "var(--surface-2)", gap: 10 }}
              >
                <div className="row between">
                  <b style={{ fontSize: 13 }}>
                    {modelDraft.id ? `编辑模板 · ${modelDraft.name}` : "新建模型模板（选接口自动带出 URL）"}
                  </b>
                  <Btn size="xs" onClick={() => setModelDraft(null)}>
                    取消
                  </Btn>
                </div>
                <div className="row wrap" style={{ gap: 8, alignItems: "flex-end" }}>
                  <div className="field" style={{ width: 120 }}>
                    <label>归属模型</label>
                    <select
                      className="select"
                      value={modelDraft.brand}
                      onChange={(e) => {
                        const nextBrand = e.target.value;
                        const bm = brandMeta(nextBrand);
                        const builtin = BRAND_PRESETS.find((x) => x.id === nextBrand);
                        setModelDraft((cur) =>
                          cur
                            ? {
                                ...cur,
                                brand: nextBrand,
                                avatar_color: bm.color,
                                display_name: cur.id ? cur.display_name : (nextBrand === CUSTOM_BRAND_ID ? "" : bm.display_name),
                                adapter_type: cur.id ? cur.adapter_type : (builtin?.adapter_type ?? cur.adapter_type),
                              }
                            : cur,
                        );
                      }}
                    >
                      {MODEL_BRAND_OPTIONS.map((b) => (
                        <option key={b.id} value={b.id}>
                          {b.display_name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field" style={{ flex: 1.2, minWidth: 160 }}>
                    <label>模板名称</label>
                    <input
                      className="input"
                      maxLength={60}
                      value={modelDraft.name}
                      onChange={(e) => setModelDraft((c) => (c ? { ...c, name: e.target.value } : c))}
                      placeholder="如：中转·高思考 / 官转·极速"
                    />
                  </div>
                  <div className="field" style={{ width: 115 }}>
                    <label>座位昵称</label>
                    <input
                      className="input"
                      value={modelDraft.display_name}
                      onChange={(e) => setModelDraft((c) => (c ? { ...c, display_name: e.target.value } : c))}
                      placeholder="显示昵称"
                    />
                  </div>
                  <div className="field">
                    <label>控制器</label>
                    <Segmented
                      id="vault-model-adapter"
                      value={modelDraft.adapter_type}
                      onChange={(v) => setModelDraft((c) => (c ? { ...c, adapter_type: v } : c))}
                      options={ADAPTERS.map((a) => ({ value: a.id, label: a.short }))}
                    />
                  </div>
                </div>
                {modelDraft.adapter_type === "api_hosted" ? (
                  <ApiModelFields
                    uid="vault-model-editor"
                    value={modelDraft.apiCfg}
                    vaultKeys={keys.map((k) => k.key_ref)}
                    vaultKeyEntries={keys}
                    hideLocalPresets
                    inlineKeyPlaceholder="或直接粘贴 Key（保存模板时自动存入密钥库并绑定）"
                    onChange={(p) => setModelDraft((c) => (c ? { ...c, apiCfg: { ...c.apiCfg, ...p } } : c))}
                    onModelChange={(model) =>
                      setModelDraft((c) =>
                        c ? { ...c, name: c.name || model.slice(0, 48), apiCfg: { ...c.apiCfg, model } } : c,
                      )
                    }
                  />
                ) : (modelDraft.adapter_type === "cli" || modelDraft.adapter_type === "mcp") ? (
                  <input
                    className="input"
                    value={modelDraft.model_label}
                    onChange={(e) => setModelDraft((c) => (c ? { ...c, model_label: e.target.value } : c))}
                    placeholder="标注模型（显示用），如 Claude Code · Opus"
                  />
                ) : null}
                <div className="row between">
                  <span className="muted" style={{ fontSize: 11.5 }}>
                    模板只保存接口引用（如 <span className="kbd">vault:yp</span>），绝不保存明文 Key
                  </span>
                  <Btn variant="primary" size="sm" disabled={savingModel || !modelDraft.name.trim()} onClick={() => void commitModelDraft()}>
                    {savingModel ? "保存中…" : modelDraft.id ? "覆盖保存" : "保存模板"}
                  </Btn>
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          <div className="col" style={{ gap: 8 }}>
            {visiblePresets.map((mp) => {
              const bm = brandMeta(mp.brand);
              const t = mp.seat;
              const armed = confirmDelPreset === mp.id;
              const boundVault = findVaultKey(keys, t.api_key_ref);
              // The bound key's URL is what the backend actually uses
              const effUrl = boundVault?.base_url || t.base_url || "";
              const missingKey =
                t.adapter_type === "api_hosted" &&
                !t.api_key_ref?.trim() &&
                !implicitKeyAllowed((t.provider ?? "openai_compatible") as ApiProviderKind, effUrl);
              return (
                <div
                  key={mp.id}
                  className="glass col"
                  style={{ padding: "10px 14px", borderRadius: 14, gap: 6 }}
                >
                  <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
                    <i className="dot" style={{ color: bm.color, width: 8, height: 8 }} />
                    <span className="muted" style={{ fontSize: 12, fontWeight: 600 }}>
                      {bm.display_name}
                    </span>
                    <b style={{ fontSize: 13.5 }}>{mp.name}</b>
                    <span className="pill" style={{ fontSize: 11 }}>
                      {adapterMeta(t.adapter_type).short}
                    </span>
                    {t.adapter_type === "api_hosted" && t.model && (
                      <span className="pill info mono" style={{ fontSize: 11 }}>
                        {t.model}
                      </span>
                    )}
                    {t.adapter_type === "api_hosted" && t.reasoning_effort && t.reasoning_effort !== "default" && (
                      <span className="pill" style={{ fontSize: 11 }}>
                        {EFFORT_LABEL[t.reasoning_effort] ?? t.reasoning_effort}
                      </span>
                    )}
                    {(t.adapter_type === "cli" || t.adapter_type === "mcp") && t.model_label && (
                      <span className="pill mono" style={{ fontSize: 11 }}>
                        {t.model_label}
                      </span>
                    )}
                    <span className="grow" />
                    <Btn size="xs" onClick={() => setModelDraft(presetToEditorDraft(mp, false))}>
                      编辑
                    </Btn>
                    <Btn size="xs" onClick={() => setModelDraft(presetToEditorDraft(mp, true))} title="以此为蓝本快速另存一套模板">
                      复制
                    </Btn>
                    <Btn
                      size="xs"
                      variant="danger"
                      onClick={async () => {
                        if (!armed) {
                          setConfirmDelPreset(mp.id);
                          return;
                        }
                        setConfirmDelPreset(null);
                        try {
                          await deletePreset(mp.id);
                          toast(`已删除模板「${mp.name}」`);
                        } catch (e) {
                          toast(errorText(e), "err");
                        }
                      }}
                    >
                      {armed ? "确认删?" : "删除"}
                    </Btn>
                  </div>
                  {t.adapter_type === "api_hosted" && (
                    <div className="row wrap" style={{ gap: 10, fontSize: 12 }}>
                      <span className="mono" style={{ color: missingKey ? "var(--danger)" : "var(--tx-1)" }}>
                        密钥：{t.api_key_ref || (missingKey ? "未绑定密钥（开局会报错）" : "环境变量默认")}
                      </span>
                      <span className="mono muted ellipsis" style={{ maxWidth: 420 }}>
                        URL：{effUrl || "官方默认地址"}
                      </span>
                    </div>
                  )}
                </div>
              );
            })}
            {!visiblePresets.length && !modelDraft && (
              <div className="empty" style={{ padding: 16 }}>
                当前分类暂无模型模板。可点右上角「＋ 新建模型模板」，或在「整桌阵容」里把已有整桌一键拆成单模型模板。
              </div>
            )}
          </div>
        </div>
      )}

      {/* ─────────────── TAB 3: Whole-Table Lineups (Inspect / Split / Auto-Bind Keys) ─────────────── */}
      {tab === "lineups" && (
        <div className="col" style={{ gap: 10 }}>
          {lineups.map((lp) => {
            const armed = confirmDelLineup === lp.id;
            const busy = busyLineupId === lp.id;
            const unboundCount = lp.seats.filter(
              (s) =>
                s.adapter_type === "api_hosted" &&
                !s.api_key_ref?.trim() &&
                !implicitKeyAllowed((s.provider ?? "openai_compatible") as ApiProviderKind, s.base_url),
            ).length;
            const matchableCount = lp.seats.filter(
              (s) => s.adapter_type === "api_hosted" && !s.api_key_ref?.trim() && findMatchingKeyForUrl(s.base_url) !== null,
            ).length;
            return (
              <div key={lp.id} className="glass col" style={{ padding: "12px 14px", borderRadius: 14, gap: 8 }}>
                <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
                  <b style={{ fontSize: 14 }}>{lp.name}</b>
                  <span className="pill num" style={{ fontSize: 11 }}>
                    {lp.seats.length} 座
                  </span>
                  {unboundCount > 0 && (
                    <span className="pill" style={{ fontSize: 11, color: "var(--warn)", borderColor: "var(--warn-line)", background: "var(--warn-soft)" }}>
                      {unboundCount} 席未绑密钥
                    </span>
                  )}
                  <span className="grow" />
                  {matchableCount > 0 && (
                    <Btn
                      size="xs"
                      variant="primary"
                      disabled={busy}
                      onClick={() => void autoBindLineupKeys(lp)}
                      title="按相同 Base URL 将「接口与密钥」里已存的 Key 自动绑定到未绑密钥的席位"
                    >
                      一键补绑密钥 ({matchableCount})
                    </Btn>
                  )}
                  <Btn
                    size="xs"
                    disabled={busy}
                    onClick={() => void splitLineupToModelPresets(lp)}
                    title="把这套整桌方案里的每个座位拆出来，分别存成对应模型下的单模型模板"
                  >
                    拆成单模型模板
                  </Btn>
                  <Btn
                    size="xs"
                    variant="danger"
                    disabled={busy}
                    onClick={async () => {
                      if (!armed) {
                        setConfirmDelLineup(lp.id);
                        return;
                      }
                      setConfirmDelLineup(null);
                      try {
                        await api.god("DELETE", `/api/v1/god/lineups/${encodeURIComponent(lp.id)}`);
                        await refreshLineups();
                        notifyLineupsChanged();
                        toast(`已删除整桌方案「${lp.name}」`);
                      } catch (e) {
                        toast(errorText(e), "err");
                      }
                    }}
                  >
                    {armed ? "确认删?" : "删除"}
                  </Btn>
                </div>
                <div className="col" style={{ gap: 4 }}>
                  {lp.seats.map((s, idx) => {
                    const boundVault = findVaultKey(keys, s.api_key_ref);
                    const effUrl = boundVault?.base_url || s.base_url || "";
                    const missing =
                      s.adapter_type === "api_hosted" &&
                      !s.api_key_ref?.trim() &&
                      !implicitKeyAllowed((s.provider ?? "openai_compatible") as ApiProviderKind, effUrl);
                    return (
                      <div
                        key={idx}
                        className="row wrap"
                        style={{
                          gap: 8,
                          fontSize: 12,
                          padding: "5px 8px",
                          borderRadius: 8,
                          background: "var(--surface-2)",
                        }}
                      >
                        <span className="mono muted" style={{ width: 22 }}>
                          #{idx + 1}
                        </span>
                        <i className="dot" style={{ color: s.avatar_color, width: 7, height: 7 }} />
                        <b style={{ minWidth: 72 }}>{s.display_name}</b>
                        <span className="pill" style={{ fontSize: 10.5 }}>
                          {adapterMeta(s.adapter_type).short}
                        </span>
                        {s.adapter_type === "api_hosted" ? (
                          <>
                            <span className="mono" style={{ color: "var(--tx-0)" }}>
                              {s.model || "未填模型"}
                            </span>
                            <span className="mono" style={{ color: missing ? "var(--danger)" : "var(--tx-1)" }}>
                              {s.api_key_ref || (missing ? "未绑密钥" : "环境变量")}
                            </span>
                            <span className="mono muted ellipsis" style={{ maxWidth: 260 }} title={effUrl || "官方默认"}>
                              {effUrl || "官方默认"}
                            </span>
                          </>
                        ) : (
                          <span className="muted">{s.model_label || adapterMeta(s.adapter_type).label}</span>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })}
          {!lineups.length && (
            <div className="empty" style={{ padding: 16 }}>
              暂无已保存的整桌阵容方案。在任意游戏建房页点「＋ 存为方案模板」即可保存。
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}
