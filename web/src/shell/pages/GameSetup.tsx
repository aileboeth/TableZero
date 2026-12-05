import { AnimatePresence, motion } from "motion/react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, errorText } from "../api/client";
import { useManifest } from "../api/hooks";
import type { AdapterType, LineupPreset, LineupSeatTemplate, MatchSummary, ModelPreset, SeatInfo, SeatPromptBundle, VaultKey } from "../api/types";
import { brandMeta, CUSTOM_BRAND_ID, useModelPresets } from "../api/modelPresets";
import { ADAPTERS, BRAND_PRESETS, PALETTE, SEAT_NAMES, adapterMeta, botDelay, brandNameFromModel, isPlaceholderName, uniqueName, type BrandPreset } from "../constants";
import { PromptsDialog } from "../panels/PromptsDialog";
import { depositInlineKeyToVault, KeysDialog, LINEUPS_SYNC_EVENT, notifyLineupsChanged, useVaultKeys, type VaultDialogTab } from "../panels/KeysDialog";
import { go, rememberSeatTokens } from "../router";
import { getStage, type BotArchetypeOption } from "../stage/registry";
import { Avatar, useToast } from "../ui/kit";
import { ApiModelFields, findVaultKey, rememberApiEndpoint, type ApiProvider, type ReasoningEffort } from "../ui/ApiModelFields";
import { Btn, Cascade, CascadeItem, Chip, Odometer, Segmented, Toggle, spring } from "../ui/motion";
import { describeSetting, SchemaForm } from "../ui/SchemaForm";

const LINEUP_CACHE_KEY = "tz.lineups.cache.v1";
const LAST_LINEUP_KEY = "tz.lastLineup.v1";

const VALID_ADAPTERS: AdapterType[] = ["rule_bot", "api_hosted", "cli", "mcp", "human_web"];
const VALID_PROVIDERS: ApiProvider[] = ["openai_compatible", "anthropic", "gemini"];
const VALID_EFFORTS: ReasoningEffort[] = ["default", "none", "low", "medium", "high"];

const MATCH_TIMEOUT_CHIPS: { value: number; label: string }[] = [
  { value: 0, label: "不限" },
  { value: 300, label: "5 分钟" },
  { value: 600, label: "10 分钟" },
];

interface LastLineupRecord {
  updated_at: string;
  seats: LineupSeatTemplate[];
}

interface SeatDraft {
  key: number;
  display_name: string;
  avatar_color: string;
  adapter_type: AdapterType;
  model_label: string;
  provider: ApiProvider;
  model: string;
  base_url: string;
  key_ref: string;
  inline_key: string;
  reasoning_effort: ReasoningEffort;
  total_turn_timeout_sec: number;
  archetype: string;
  voice_id: string | null;
  /** brand chip currently applied (visual + per-model preset group) */
  brand: string | null;
  /** per-model saved template currently selected on this seat */
  model_preset_id: string | null;
  /** name was set automatically → keep following the model as it is typed */
  autoName: boolean;
}

let seatKey = 1;
const draft = (i: number, t: AdapterType = "rule_bot"): SeatDraft => ({
  key: seatKey++,
  brand: null,
  model_preset_id: null,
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
  total_turn_timeout_sec: 0,
  archetype: "",
  voice_id: null,
});

/** Whitelist-only serializer: NEVER persists raw inline_key / api_key. */
function draftToTemplate(s: SeatDraft): LineupSeatTemplate {
  const out: LineupSeatTemplate = {
    display_name: s.display_name.trim() || "无名",
    avatar_color: s.avatar_color,
    adapter_type: s.adapter_type,
    brand: s.brand ?? null,
  };
  if (s.model_label.trim()) out.model_label = s.model_label.trim();
  if (s.voice_id) out.voice_id = s.voice_id;
  if (s.adapter_type === "rule_bot" && s.archetype.trim()) {
    out.archetype = s.archetype.trim();
  }
  if (s.adapter_type === "api_hosted") {
    out.provider = s.provider;
    out.model = s.model.trim();
    out.base_url = s.base_url.trim();
    out.api_key_ref = s.key_ref.trim();
    out.reasoning_effort = s.reasoning_effort ?? "default";
    out.total_turn_timeout_sec =
      typeof s.total_turn_timeout_sec === "number" && Number.isFinite(s.total_turn_timeout_sec) && s.total_turn_timeout_sec >= 0
        ? s.total_turn_timeout_sec
        : 0;
  }
  return out;
}

function sanitizeTemplateSeat(raw: unknown, idx: number): LineupSeatTemplate {
  const r = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const adapter_type: AdapterType =
    typeof r.adapter_type === "string" && VALID_ADAPTERS.includes(r.adapter_type as AdapterType)
      ? (r.adapter_type as AdapterType)
      : "rule_bot";
  const out: LineupSeatTemplate = {
    display_name: typeof r.display_name === "string" && r.display_name.trim() ? r.display_name.trim() : SEAT_NAMES[idx % SEAT_NAMES.length],
    avatar_color: typeof r.avatar_color === "string" && r.avatar_color.trim() ? r.avatar_color.trim() : PALETTE[idx % PALETTE.length],
    adapter_type,
    brand: typeof r.brand === "string" && r.brand.trim() ? r.brand.trim() : null,
  };
  if (typeof r.model_label === "string" && r.model_label.trim()) out.model_label = r.model_label.trim();
  if (typeof r.voice_id === "string" && r.voice_id.trim()) out.voice_id = r.voice_id.trim();
  if (typeof r.provider === "string" && VALID_PROVIDERS.includes(r.provider as ApiProvider)) {
    out.provider = r.provider as ApiProvider;
  }
  if (typeof r.model === "string") out.model = r.model.trim();
  if (typeof r.base_url === "string") out.base_url = r.base_url.trim();
  if (typeof r.api_key_ref === "string") out.api_key_ref = r.api_key_ref.trim();
  if (typeof r.reasoning_effort === "string" && VALID_EFFORTS.includes(r.reasoning_effort as ReasoningEffort)) {
    out.reasoning_effort = r.reasoning_effort as ReasoningEffort;
  }
  if (typeof r.proxy_mode === "string" && r.proxy_mode.trim()) out.proxy_mode = r.proxy_mode.trim();
  if (typeof r.total_turn_timeout_sec === "number" && Number.isFinite(r.total_turn_timeout_sec) && r.total_turn_timeout_sec >= 0) {
    out.total_turn_timeout_sec = r.total_turn_timeout_sec;
  }
  if (typeof r.archetype === "string" && r.archetype.trim()) {
    out.archetype = r.archetype.trim().slice(0, 64);
  }
  return out;
}

function sanitizeLineupPreset(raw: unknown): LineupPreset | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const id = typeof r.id === "string" ? r.id.trim() : "";
  const name = typeof r.name === "string" ? r.name.trim() : "";
  if (!id || !name || !Array.isArray(r.seats) || r.seats.length === 0) return null;
  return {
    id,
    name,
    description: typeof r.description === "string" ? r.description.trim() : "",
    updated_at: typeof r.updated_at === "string" ? r.updated_at : undefined,
    seats: r.seats.map((s, i) => sanitizeTemplateSeat(s, i)),
  };
}

function templateToDraft(t: LineupSeatTemplate, idx: number): SeatDraft {
  const adapter: AdapterType = VALID_ADAPTERS.includes(t.adapter_type) ? t.adapter_type : "rule_bot";
  const provider: ApiProvider = t.provider && VALID_PROVIDERS.includes(t.provider) ? t.provider : "openai_compatible";
  const effort: ReasoningEffort = t.reasoning_effort && VALID_EFFORTS.includes(t.reasoning_effort) ? t.reasoning_effort : "default";
  const timeoutSec =
    typeof t.total_turn_timeout_sec === "number" && Number.isFinite(t.total_turn_timeout_sec) && t.total_turn_timeout_sec >= 0
      ? t.total_turn_timeout_sec
      : 0;
  return {
    key: seatKey++,
    display_name: (t.display_name ?? "").trim() || SEAT_NAMES[idx % SEAT_NAMES.length],
    avatar_color: t.avatar_color || PALETTE[idx % PALETTE.length],
    adapter_type: adapter,
    model_label: t.model_label ?? "",
    provider,
    model: t.model ?? "",
    base_url: t.base_url ?? "",
    key_ref: t.api_key_ref ?? "",
    inline_key: "",
    reasoning_effort: effort,
    total_turn_timeout_sec: timeoutSec,
    archetype: (t.archetype ?? "").trim(),
    voice_id: t.voice_id ?? null,
    brand: t.brand ?? null,
    model_preset_id: null,
    autoName: false,
  };
}

function loadCachedLineups(): LineupPreset[] {
  try {
    const raw = localStorage.getItem(LINEUP_CACHE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.map(sanitizeLineupPreset).filter((x): x is LineupPreset => x !== null);
  } catch {
    return [];
  }
}

function saveCachedLineups(list: LineupPreset[]) {
  try {
    const clean = list.map(sanitizeLineupPreset).filter((x): x is LineupPreset => x !== null);
    localStorage.setItem(LINEUP_CACHE_KEY, JSON.stringify(clean));
  } catch {
    /* ignore storage quota */
  }
}

function loadLastLineup(): LastLineupRecord | null {
  try {
    const raw = localStorage.getItem(LAST_LINEUP_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || !Array.isArray(parsed.seats) || parsed.seats.length === 0) return null;
    return {
      updated_at: typeof parsed.updated_at === "string" ? parsed.updated_at : "",
      seats: parsed.seats.map((s: unknown, i: number) => sanitizeTemplateSeat(s, i)),
    };
  } catch {
    return null;
  }
}

function saveLastLineup(seats: LineupSeatTemplate[]): LastLineupRecord {
  const rec: LastLineupRecord = {
    updated_at: new Date().toISOString(),
    seats: seats.map((s, i) => sanitizeTemplateSeat(s, i)),
  };
  try {
    localStorage.setItem(LAST_LINEUP_KEY, JSON.stringify(rec));
  } catch {
    /* ignore storage quota */
  }
  return rec;
}

/** "2026-12-04T09:31:00Z" → "12-04 17:31" (local time) */
function fmtUpdated(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

const cardIconBtn: React.CSSProperties = {
  width: 28,
  flexShrink: 0,
  border: 0,
  borderLeft: "1px solid var(--line)",
  background: "transparent",
  color: "var(--tx-3)",
  cursor: "pointer",
  display: "grid",
  placeItems: "center",
  padding: 0,
  transition: "width 0.15s, background 0.15s, color 0.15s",
};

function PencilIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M16.5 3.5l4 4L8 20H4v-4L16.5 3.5z" />
    </svg>
  );
}

function summarizeLineupSeats(seats: Pick<LineupSeatTemplate, "adapter_type">[]): string {
  const counts: Record<AdapterType, number> = {
    cli: 0,
    api_hosted: 0,
    mcp: 0,
    human_web: 0,
    rule_bot: 0,
  };
  for (const s of seats) counts[s.adapter_type] = (counts[s.adapter_type] ?? 0) + 1;
  const order: { id: AdapterType; label: string }[] = [
    { id: "cli", label: "CLI" },
    { id: "api_hosted", label: "API" },
    { id: "mcp", label: "MCP" },
    { id: "human_web", label: "人类" },
    { id: "rule_bot", label: "BOT" },
  ];
  return order
    .filter((o) => counts[o.id] > 0)
    .map((o) => `${counts[o.id]} ${o.label}`)
    .join(" · ");
}

export function GameSetup({ gameId }: { gameId: string }) {
  const m = useManifest(gameId);
  const stage = getStage(gameId);
  const toast = useToast();
  const { keys } = useVaultKeys();
  const { presets: modelPresets, byBrand: modelPresetsByBrand, savePreset: saveModelPreset, deletePreset: deleteModelPreset } = useModelPresets();

  const [presetId, setPresetId] = useState<string | null>(null);
  const [seats, setSeats] = useState<SeatDraft[]>(() => Array.from({ length: 6 }, (_, i) => draft(i)));
  const [overrides, setOverrides] = useState<Record<string, unknown>>({});
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [timeout, setTimeoutSec] = useState(0);
  const [pace, setPace] = useState<"watch" | "fast">("watch");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<{ match: MatchSummary; prompts: Record<string, SeatPromptBundle>; tokens: Record<string, string> } | null>(null);

  // Lineup preset templates (server-persisted with localStorage cache fallback)
  const [lineups, setLineups] = useState<LineupPreset[]>(() => loadCachedLineups());
  const [lastLineup, setLastLineup] = useState<LastLineupRecord | null>(() => loadLastLineup());
  const [activeLineupId, setActiveLineupId] = useState<string | null>(null);
  const [saveOpen, setSaveOpen] = useState(false);
  const [tplName, setTplName] = useState("");
  const [tplNote, setTplNote] = useState("");
  const [savingTpl, setSavingTpl] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  // delete is two-step: the first click arms the button for a few seconds
  const [confirmDelId, setConfirmDelId] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null);
  const [vaultModal, setVaultModal] = useState<{ tab: VaultDialogTab; brand?: string } | null>(null);
  const renameCancelRef = useRef(false);
  useEffect(() => {
    if (!confirmDelId) return;
    const t = setTimeout(() => setConfirmDelId(null), 3200);
    return () => clearTimeout(t);
  }, [confirmDelId]);

  // Fetch server-persisted lineup templates on mount + stay synced with KeysDialog
  useEffect(() => {
    let alive = true;
    const loadLineups = () => {
      api
        .god<{ lineups: LineupPreset[] }>("GET", "/api/v1/god/lineups")
        .then((res) => {
          if (!alive) return;
          const clean = (res.lineups ?? []).map(sanitizeLineupPreset).filter((x): x is LineupPreset => x !== null);
          setLineups(clean);
          saveCachedLineups(clean);
        })
        .catch(() => {
          /* graceful fallback to tz.lineups.cache.v1 */
        });
    };
    loadLineups();
    window.addEventListener(LINEUPS_SYNC_EVENT, loadLineups);
    return () => {
      alive = false;
      window.removeEventListener(LINEUPS_SYNC_EVENT, loadLineups);
    };
  }, []);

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
  const patchModel = (k: number, v: Partial<SeatDraft>) => {
    setActiveLineupId(null);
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
  };

  const applyModelPresetToSeat = (k: number, mp: ModelPreset, silent = false) => {
    setActiveLineupId(null);
    setSeats((cur) =>
      cur.map((s) => {
        if (s.key !== k) return s;
        const t = mp.seat;
        const taken = cur.filter((x) => x.key !== k).map((x) => x.display_name);
        const bm = brandMeta(mp.brand);
        const desiredName = (t.display_name ?? "").trim() || bm.display_name;
        const adapter: AdapterType = VALID_ADAPTERS.includes(t.adapter_type) ? t.adapter_type : "rule_bot";
        const provider: ApiProvider = t.provider && VALID_PROVIDERS.includes(t.provider) ? t.provider : "openai_compatible";
        const effort: ReasoningEffort = t.reasoning_effort && VALID_EFFORTS.includes(t.reasoning_effort) ? t.reasoning_effort : "default";
        const timeoutSec =
          typeof t.total_turn_timeout_sec === "number" && Number.isFinite(t.total_turn_timeout_sec) && t.total_turn_timeout_sec >= 0
            ? t.total_turn_timeout_sec
            : 0;
        const boundKey = findVaultKey(keys, t.api_key_ref);
        return {
          ...s,
          brand: mp.brand,
          model_preset_id: mp.id,
          autoName: false,
          display_name: uniqueName(desiredName, taken),
          avatar_color: t.avatar_color || bm.color || s.avatar_color,
          adapter_type: adapter,
          model_label: t.model_label ?? "",
          provider,
          model: t.model ?? "",
          base_url: boundKey?.base_url?.trim() || t.base_url || "",
          key_ref: boundKey?.key_ref ?? t.api_key_ref ?? "",
          inline_key: "",
          reasoning_effort: effort,
          total_turn_timeout_sec: timeoutSec,
          archetype: (t.archetype ?? "").trim(),
          voice_id: t.voice_id ?? s.voice_id,
        };
      }),
    );
    if (!silent) {
      toast(`已切换 ${brandMeta(mp.brand).display_name} 模板「${mp.name}」`);
    }
  };

  const applyBrand = (k: number, b: BrandPreset) => {
    const saved = modelPresetsByBrand(b.id);
    if (saved.length > 0) {
      applyModelPresetToSeat(k, saved[0]);
      return;
    }
    setActiveLineupId(null);
    setSeats((cur) =>
      cur.map((s) => {
        if (s.key !== k) return s;
        const taken = cur.filter((x) => x.key !== k).map((x) => x.display_name);
        return {
          ...s,
          brand: b.id,
          model_preset_id: null,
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
  };

  const selectCustomBrand = (k: number) => {
    setActiveLineupId(null);
    setSeats((cur) => cur.map((s) => (s.key === k ? { ...s, brand: CUSTOM_BRAND_ID, model_preset_id: null } : s)));
  };

  function resize(n: number) {
    setActiveLineupId(null);
    setSeats((cur) => (n > cur.length ? [...cur, ...Array.from({ length: n - cur.length }, (_, i) => draft(cur.length + i))] : cur.slice(0, n)));
    const p = m?.presets.find((x) => x.recommended_players === n);
    if (p) setPresetId(p.id);
  }
  const patch = (k: number, v: Partial<SeatDraft>) => {
    const keysOnlyBaseUrl = Object.keys(v).length === 1 && "base_url" in v;
    const curSeat = keysOnlyBaseUrl ? seats.find((s) => s.key === k) : undefined;
    const bound = curSeat?.key_ref ? findVaultKey(keys, curSeat.key_ref)?.base_url?.trim().replace(/\/+$/, "") : "";
    const isAutoBoundSync = Boolean(bound && (v.base_url ?? "").trim().replace(/\/+$/, "") === bound);
    if (!isAutoBoundSync) setActiveLineupId(null);
    setSeats((cur) => cur.map((s) => (s.key === k ? { ...s, ...v } : s)));
  };

  const applyLineupSeats = (tplSeats: LineupSeatTemplate[], label: string, lineupId: string | null = null) => {
    if (!tplSeats.length) return;
    const prevCount = seats.length;
    const minP = m?.min_players ?? 1;
    const maxP = m?.max_players ?? Math.max(tplSeats.length, 16);
    const targetCount = Math.min(maxP, Math.max(minP, tplSeats.length));

    const nextSeats: SeatDraft[] = tplSeats.slice(0, targetCount).map((t, i) => {
      const d = templateToDraft(t, i);
      const bound = findVaultKey(keys, d.key_ref);
      if (bound) {
        d.key_ref = bound.key_ref;
        if (bound.base_url?.trim()) d.base_url = bound.base_url.trim().replace(/\/+$/, "");
      }
      return d;
    });
    while (nextSeats.length < targetCount) {
      nextSeats.push(draft(nextSeats.length));
    }

    setSeats(nextSeats);
    setActiveLineupId(lineupId);

    if (m && targetCount !== prevCount) {
      const matched = m.presets.find((x) => x.recommended_players === targetCount);
      if (matched) {
        setPresetId(matched.id);
        setOverrides(liveDefaults(matched.config));
      }
    }

    if (tplSeats.length > targetCount) {
      toast(`已套用「${label}」（按本游戏上限截取前 ${targetCount} 座）`);
    } else if (tplSeats.length < targetCount) {
      toast(`已套用「${label}」（已补足至 ${targetCount} 座）`);
    } else {
      toast(`已套用「${label}」（${targetCount} 座）`);
    }
  };

  const hasInlineKey = useMemo(() => seats.some((s) => s.adapter_type === "api_hosted" && s.inline_key.trim().length > 0), [seats]);
  const existingByName = useMemo(() => {
    const q = tplName.trim();
    if (!q) return null;
    return lineups.find((x) => x.name === q) ?? null;
  }, [lineups, tplName]);

  const saveLineupTemplate = async () => {
    const name = tplName.trim();
    if (!name) return;
    setSavingTpl(true);
    const desc = tplNote.trim();
    let seatTemplates = seats.map(draftToTemplate);

    try {
      const workingKeys = [...keys];
      const batchDeposited = new Map<string, string>();
      const updatedSeats = [...seats];
      let depositedCount = 0;

      for (let i = 0; i < updatedSeats.length; i++) {
        const s = updatedSeats[i];
        if (s.adapter_type !== "api_hosted" || s.key_ref.trim() || !s.inline_key.trim()) continue;
        const fp = `${s.provider}|${s.base_url.trim().replace(/\/+$/, "").toLowerCase()}|${s.inline_key.trim()}`;
        let ref = batchDeposited.get(fp);
        if (!ref) {
          ref = await depositInlineKeyToVault({
            inlineKey: s.inline_key,
            provider: s.provider,
            baseUrl: s.base_url,
            existingKeys: workingKeys,
            fallbackBrand: s.brand ?? undefined,
          });
          batchDeposited.set(fp, ref);
          const namePart = ref.replace(/^(?:vault|env|mem):/i, "");
          workingKeys.push({
            key_ref: ref,
            name: namePart,
            masked: "****",
            source: "local",
            provider: s.provider,
            base_url: s.base_url.trim(),
          });
          depositedCount++;
        }
        updatedSeats[i] = { ...s, key_ref: ref, inline_key: "" };
      }
      if (depositedCount > 0) {
        setSeats(updatedSeats);
      }
      seatTemplates = updatedSeats.map(draftToTemplate);

      const payload: { id?: string; name: string; description?: string; seats: LineupSeatTemplate[] } = {
        name,
        description: desc,
        seats: seatTemplates,
      };
      if (existingByName && !existingByName.id.startsWith("local_")) {
        payload.id = existingByName.id;
      }

      const res = await api.god<{ lineup: LineupPreset }>("POST", "/api/v1/god/lineups", payload);
      const saved = sanitizeLineupPreset(res.lineup);
      if (saved) {
        setLineups((cur) => {
          const next = [saved, ...cur.filter((x) => x.id !== saved.id)];
          saveCachedLineups(next);
          return next;
        });
        setActiveLineupId(saved.id);
      }
      setTplName("");
      setTplNote("");
      setSaveOpen(false);
      notifyLineupsChanged();
      toast(
        depositedCount > 0
          ? `已自动安全保存 ${depositedCount} 把 Key 并存入方案「${name}」`
          : `已保存方案模板「${name}」`,
      );
    } catch (e) {
      if (e instanceof ApiError && e.status !== 404) {
        toast(errorText(e), "err");
      } else {
        const localSaved: LineupPreset = {
          id: existingByName?.id ?? `local_${Date.now().toString(36)}`,
          name,
          description: desc,
          updated_at: new Date().toISOString(),
          seats: seatTemplates,
        };
        setLineups((cur) => {
          const next = [localSaved, ...cur.filter((x) => x.id !== localSaved.id)];
          saveCachedLineups(next);
          return next;
        });
        setActiveLineupId(localSaved.id);
        setTplName("");
        setTplNote("");
        setSaveOpen(false);
        toast(`已缓存方案模板「${name}」（本地）`);
      }
    } finally {
      setSavingTpl(false);
    }
  };

  const renameLineupTemplate = async (lp: LineupPreset, rawName: string) => {
    setRenaming(null);
    const name = rawName.trim().slice(0, 60);
    if (!name || name === lp.name) return;
    if (lineups.some((x) => x.id !== lp.id && x.name === name)) {
      toast(`已有名为「${name}」的方案，换个名字吧`, "err");
      return;
    }
    const putLocal = (next: LineupPreset) =>
      setLineups((cur) => {
        const list = cur.map((x) => (x.id === next.id ? next : x));
        saveCachedLineups(list);
        return list;
      });
    if (lp.id.startsWith("local_")) {
      putLocal({ ...lp, name, updated_at: new Date().toISOString() });
      toast(`已改名为「${name}」`);
      return;
    }
    try {
      const res = await api.god<{ lineup: LineupPreset }>("POST", "/api/v1/god/lineups", {
        id: lp.id,
        name,
        description: lp.description ?? "",
        seats: lp.seats,
      });
      const saved = sanitizeLineupPreset(res.lineup);
      if (saved) putLocal(saved);
      toast(`已改名为「${name}」`);
    } catch (e) {
      toast(errorText(e), "err");
    }
  };

  const deleteLineupTemplate = async (lp: LineupPreset) => {
    setConfirmDelId(null);
    setDeletingId(lp.id);
    try {
      if (!lp.id.startsWith("local_")) {
        await api.god<{ deleted: boolean; id: string }>("DELETE", `/api/v1/god/lineups/${encodeURIComponent(lp.id)}`);
      }
      setLineups((cur) => {
        const next = cur.filter((x) => x.id !== lp.id);
        saveCachedLineups(next);
        return next;
      });
      if (activeLineupId === lp.id) setActiveLineupId(null);
      notifyLineupsChanged();
      toast(`已删除方案「${lp.name}」`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setLineups((cur) => {
          const next = cur.filter((x) => x.id !== lp.id);
          saveCachedLineups(next);
          return next;
        });
        if (activeLineupId === lp.id) setActiveLineupId(null);
      } else {
        toast(errorText(e), "err");
      }
    } finally {
      setDeletingId(null);
    }
  };

  const external = seats.some((s) => s.adapter_type === "cli" || s.adapter_type === "mcp" || s.adapter_type === "human_web");

  const create = async () => {
    if (!m) return;
    setBusy(true);
    try {
      // Auto-remember last match lineup (zero raw keys)
      setLastLineup(saveLastLineup(seats.map(draftToTemplate)));

      const body = {
        game_id: m.game_id,
        title: title.trim() || `${m.name} · ${preset?.name ?? seats.length + " 人局"}`,
        config,
        limits: { default_turn_timeout_sec: timeout },
        auto_start: !external,
        seats: seats.map((s) => {
          const adapter_config: Record<string, unknown> = {};
          if (s.adapter_type === "rule_bot") {
            if (pace === "watch") adapter_config.think_delay_ms = botDelay();
            const arch = s.archetype.trim();
            if (arch && (!stage?.botArchetypes || stage.botArchetypes.some((a) => a.id === arch))) {
              adapter_config.archetype = arch;
            }
          }
          if (s.adapter_type === "api_hosted") {
            const seatTimeout =
              typeof s.total_turn_timeout_sec === "number" && Number.isFinite(s.total_turn_timeout_sec) && s.total_turn_timeout_sec >= 0
                ? s.total_turn_timeout_sec
                : 0;
            adapter_config.provider = s.provider;
            if (s.model) adapter_config.model = s.model;
            if (s.base_url) adapter_config.base_url = s.base_url;
            if (s.key_ref) adapter_config.api_key_ref = s.key_ref;
            if (s.inline_key) adapter_config.inline_api_key = s.inline_key;
            if (s.reasoning_effort && s.reasoning_effort !== "default") adapter_config.reasoning_effort = s.reasoning_effort;
            adapter_config.total_turn_timeout_sec = seatTimeout;
            rememberApiEndpoint({
              provider: s.provider,
              base_url: s.base_url,
              key_ref: s.key_ref,
              model: s.model,
              reasoning_effort: s.reasoning_effort,
              total_turn_timeout_sec: seatTimeout,
            });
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
      <motion.div
        className="scroll"
        style={{ position: "absolute", inset: "0 0 76px 0" }}
        initial={{ opacity: 0 }}
        animate={{ opacity: 1, transition: { delay: 0.12, duration: 0.3 } }}
        exit={{ opacity: 0, transition: { duration: 0.1 } }}
      >
        <div style={{ maxWidth: 1180, margin: "0 auto", padding: "22px 28px 40px", position: "relative" }}>
          {Emblem && (
            // Hero art sits in the free space right of the description, below the toolbar,
            // and never under buttons or the right-hand column.
            <motion.div
              className="setup-hero-art"
              initial={{ opacity: 0, scale: 0.94 }}
              animate={{ opacity: 0.6, scale: 1 }}
              exit={{ opacity: 0 }}
              transition={{ ...spring.page, delay: 0.05 }}
              style={{
                position: "absolute",
                right: 28,
                top: 84,
                width: 300,
                height: 190,
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                overflow: "hidden",
                pointerEvents: "none",
                zIndex: 0,
              }}
            >
              <Emblem size={270} />
            </motion.div>
          )}
          <div className="row between" style={{ marginBottom: 30, position: "relative", zIndex: 1 }}>
            <Btn onClick={() => go({ name: "lobby" })}>← 返回大厅</Btn>
            <div className="row" style={{ gap: 10 }}>
              <Btn size="sm" onClick={() => setVaultModal({ tab: "models" })}>
                模型模板
              </Btn>
              <span className="pill mono">
                {gameId} · v{m?.version}
              </span>
            </div>
          </div>

          <motion.h1 layoutId={`game-title-${gameId}`} style={{ fontSize: "clamp(32px,4.4vw,52px)", margin: 0, fontWeight: 740, letterSpacing: "-0.02em", display: "inline-block" }}>
            {m?.name ?? gameId}
          </motion.h1>
          <p className={Emblem ? "dim setup-hero-desc" : "dim"} style={{ maxWidth: Emblem ? undefined : 720, fontSize: 14.5, marginTop: 12, position: "relative", zIndex: 1 }}>
            {m?.description}
          </p>

          {m && (
            <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1.05fr) minmax(0,1fr)", gap: 26, marginTop: 30, position: "relative", zIndex: 1 }} className="setup-grid">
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
                              background: on ? "var(--accent-wash)" : undefined,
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
                          <SchemaForm schema={m.config_schema} value={config} labels={stage?.labels} hidden={["preset"]} onChange={(v) => setOverrides(diff(preset?.config ?? {}, v))} idPrefix="cfg" dense />
                        </div>
                      </motion.div>
                    )}
                  </AnimatePresence>
                  {!showAdvanced && Object.keys(overrides).length > 0 && (
                    <div className="row wrap" style={{ gap: 6 }}>
                      {Object.entries(overrides).map(([k, v]) => (
                        <span key={k} className="pill info" title={`${k}=${String(v)}`}>
                          {describeSetting(m.config_schema, k, v, stage?.labels)}
                        </span>
                      ))}
                    </div>
                  )}
                </Block>

                <Block title="单步超时" note="不限仅对 API / 真人生效（断流由适配器守护）；CLI / MCP 兜底 5 分钟防卡死">
                  <div className="col" style={{ gap: 10 }}>
                    <div className="row wrap" style={{ gap: 6 }}>
                      {MATCH_TIMEOUT_CHIPS.map((opt) => (
                        <Chip
                          key={opt.value}
                          active={timeout === opt.value}
                          layoutGroup="match-timeout"
                          onClick={() => setTimeoutSec(opt.value)}
                        >
                          {opt.label}
                        </Chip>
                      ))}
                    </div>
                    <div className="row" style={{ gap: 14 }}>
                      <input className="range" type="range" min={0} max={900} step={30} value={timeout} onChange={(e) => setTimeoutSec(+e.target.value)} />
                      {timeout === 0 ? (
                        <span className="pill live" style={{ minWidth: 70, justifyContent: "center" }}>
                          不限
                        </span>
                      ) : (
                        <Odometer value={timeout} size={20} suffix="秒" style={{ minWidth: 70 }} />
                      )}
                    </div>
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

              {/* right: lineup presets & seats */}
              <div className="col" style={{ gap: 18 }}>
                <Block
                  title="阵容方案模板"
                  note="可存多套整桌阵容；下方每个模型也可单独存多套模板"
                  right={
                    <div className="row" style={{ gap: 6 }}>
                      {lastLineup && lastLineup.seats.length > 0 && (
                        <Btn
                          size="xs"
                          onClick={() => applyLineupSeats(lastLineup.seats, "上次阵容", null)}
                          title={`一键恢复上次开局阵容（${lastLineup.seats.length} 座 · ${summarizeLineupSeats(lastLineup.seats)}）`}
                        >
                          载入上次阵容
                        </Btn>
                      )}
                      <Btn
                        size="xs"
                        variant={saveOpen ? "primary" : "default"}
                        onClick={() => setSaveOpen((v) => !v)}
                      >
                        {saveOpen ? "收起" : "＋ 存为方案模板"}
                      </Btn>
                    </div>
                  }
                >
                  <div
                    className="panel col"
                    style={{
                      padding: 12,
                      borderRadius: 16,
                      background: "var(--surface-2)",
                      gap: 10,
                    }}
                  >
                    <AnimatePresence initial={false}>
                      {saveOpen && (
                        <motion.div
                          key="save-bar"
                          initial={{ height: 0, opacity: 0 }}
                          animate={{ height: "auto", opacity: 1 }}
                          exit={{ height: 0, opacity: 0 }}
                          transition={spring.fluid}
                          style={{ overflow: "hidden" }}
                        >
                          <div
                            className="col"
                            style={{
                              gap: 8,
                              padding: 10,
                              borderRadius: 12,
                              background: "var(--bg-0)",
                              border: "1px solid var(--line)",
                            }}
                          >
                            <div className="row" style={{ gap: 8 }}>
                              <input
                                className="input"
                                style={{ flex: 1.1, padding: "7px 10px", fontSize: 13 }}
                                maxLength={60}
                                value={tplName}
                                onChange={(e) => setTplName(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter" && tplName.trim() && !savingTpl) {
                                    e.preventDefault();
                                    void saveLineupTemplate();
                                  }
                                }}
                                placeholder="方案名称，如：六巨头混战"
                                autoFocus
                              />
                              <input
                                className="input"
                                style={{ flex: 1, padding: "7px 10px", fontSize: 13 }}
                                maxLength={200}
                                value={tplNote}
                                onChange={(e) => setTplNote(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter" && tplName.trim() && !savingTpl) {
                                    e.preventDefault();
                                    void saveLineupTemplate();
                                  }
                                }}
                                placeholder="备注（可选）"
                              />
                              <Btn
                                size="sm"
                                variant="primary"
                                disabled={!tplName.trim() || savingTpl}
                                onClick={() => void saveLineupTemplate()}
                                style={{ flexShrink: 0 }}
                              >
                                {savingTpl ? "保存中…" : existingByName ? "覆盖保存" : "保存模板"}
                              </Btn>
                            </div>
                            <div className="row wrap between" style={{ gap: 6, fontSize: 11.5 }}>
                              {existingByName ? (
                                <span style={{ color: "var(--warn)" }}>
                                  已有同名方案「{existingByName.name}」（{existingByName.seats.length} 座
                                  {existingByName.updated_at ? ` · ${fmtUpdated(existingByName.updated_at)} 保存` : ""}），保存会用当前{" "}
                                  {seats.length} 座覆盖它
                                </span>
                              ) : (
                                <span className="muted">
                                  将保存当前 {seats.length} 座（{summarizeLineupSeats(seats)}）的 URL、模型、思考强度与超时设置
                                </span>
                              )}
                              {hasInlineKey && (
                                <span style={{ color: "var(--accent-deep)" }}>
                                  粘贴的 Key 会在保存方案时自动隔离存本机并绑定，模板本身不含明文 Key
                                </span>
                              )}
                            </div>
                          </div>
                        </motion.div>
                      )}
                    </AnimatePresence>

                    {lineups.length > 0 ? (
                      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(210px, 1fr))", gap: 8 }}>
                        {lineups.map((lp) => {
                          const active = activeLineupId === lp.id;
                          const summary = summarizeLineupSeats(lp.seats);
                          const armed = confirmDelId === lp.id;
                          const isRenaming = renaming?.id === lp.id;
                          return (
                            <div
                              key={lp.id}
                              style={{
                                display: "flex",
                                alignItems: "stretch",
                                borderRadius: 10,
                                border: `1px solid ${armed ? "var(--danger-line)" : active ? "var(--accent)" : "var(--line)"}`,
                                background: active ? "var(--accent-wash)" : "var(--surface)",
                                overflow: "hidden",
                                transition: "border-color 0.15s, background 0.15s",
                              }}
                            >
                              {isRenaming ? (
                                <div style={{ flex: 1, minWidth: 0, padding: "7px 8px", display: "flex", alignItems: "center" }}>
                                  <input
                                    className="input"
                                    autoFocus
                                    maxLength={60}
                                    value={renaming.name}
                                    onChange={(e) => setRenaming({ id: lp.id, name: e.target.value })}
                                    onFocus={(e) => e.currentTarget.select()}
                                    onKeyDown={(e) => {
                                      // Enter commits through blur, so a rename is sent exactly once
                                      if (e.key === "Enter") e.currentTarget.blur();
                                      if (e.key === "Escape") {
                                        renameCancelRef.current = true;
                                        e.currentTarget.blur();
                                      }
                                    }}
                                    onBlur={() => {
                                      if (renameCancelRef.current) {
                                        renameCancelRef.current = false;
                                        setRenaming(null);
                                        return;
                                      }
                                      void renameLineupTemplate(lp, renaming.name);
                                    }}
                                    aria-label={`重命名方案 ${lp.name}`}
                                    style={{ padding: "5px 8px", fontSize: 12.5 }}
                                  />
                                </div>
                              ) : (
                                <button
                                  type="button"
                                  onClick={() => applyLineupSeats(lp.seats, lp.name, lp.id)}
                                  title={`一键套用「${lp.name}」：${lp.seats.length} 座（${summary}）${lp.description ? ` — ${lp.description}` : ""}${lp.updated_at ? `\n${fmtUpdated(lp.updated_at)} 保存` : ""}`}
                                  style={{
                                    flex: 1,
                                    minWidth: 0,
                                    border: 0,
                                    background: "transparent",
                                    textAlign: "left",
                                    padding: "8px 10px",
                                    cursor: "pointer",
                                    display: "flex",
                                    flexDirection: "column",
                                    gap: 3,
                                  }}
                                >
                                  <div className="row" style={{ gap: 6, width: "100%" }}>
                                    <span className="ellipsis" style={{ fontWeight: 600, fontSize: 13, color: "var(--tx-0)" }}>
                                      {lp.name}
                                    </span>
                                    {active && (
                                      <span style={{ fontSize: 10.5, color: "var(--accent-deep)", fontWeight: 600, flexShrink: 0 }}>
                                        使用中
                                      </span>
                                    )}
                                  </div>
                                  <div className="row" style={{ gap: 6, width: "100%" }}>
                                    <span className="row" style={{ gap: 2.5, flexShrink: 0 }}>
                                      {lp.seats.slice(0, 8).map((s, idx) => (
                                        <i key={idx} className="dot" style={{ color: s.avatar_color, width: 6, height: 6 }} />
                                      ))}
                                    </span>
                                    <span className="muted ellipsis num" style={{ fontSize: 11.5 }}>
                                      {lp.seats.length} 座 · {summary}
                                    </span>
                                  </div>
                                  {lp.description && (
                                    <div className="ellipsis" style={{ fontSize: 11, color: "var(--tx-3)", width: "100%" }}>
                                      {lp.description}
                                    </div>
                                  )}
                                </button>
                              )}
                              {!isRenaming && !armed && (
                                <button
                                  type="button"
                                  onClick={() => setRenaming({ id: lp.id, name: lp.name })}
                                  aria-label={`重命名方案 ${lp.name}`}
                                  title="重命名"
                                  style={cardIconBtn}
                                >
                                  <PencilIcon />
                                </button>
                              )}
                              {!isRenaming && (
                                <button
                                  type="button"
                                  disabled={deletingId === lp.id}
                                  onClick={() => (armed ? void deleteLineupTemplate(lp) : setConfirmDelId(lp.id))}
                                  aria-label={armed ? `确认删除方案 ${lp.name}` : `删除方案 ${lp.name}`}
                                  title={armed ? "再点一次确认删除" : "删除方案模板"}
                                  style={{
                                    ...cardIconBtn,
                                    width: armed ? 44 : 28,
                                    color: armed ? "var(--danger)" : "var(--tx-3)",
                                    background: armed ? "var(--danger-soft)" : "transparent",
                                    fontSize: armed ? 11.5 : 14,
                                    fontWeight: armed ? 600 : 400,
                                    cursor: deletingId === lp.id ? "not-allowed" : "pointer",
                                  }}
                                >
                                  {armed ? "删除" : "×"}
                                </button>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      !saveOpen && (
                        <div className="muted" style={{ fontSize: 12.5, padding: "4px 2px", lineHeight: 1.55 }}>
                          暂无已保存方案。配好下方座位后点击右上角「存为方案模板」，下次开局即可一键套用所有 URL、模型与密钥绑定。
                        </div>
                      )
                    )}
                  </div>
                </Block>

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
                          <SeatEditor
                            s={s}
                            index={i}
                            patch={(v) => patch(s.key, v)}
                            patchModel={(v) => patchModel(s.key, v)}
                            onBrand={(b) => applyBrand(s.key, b)}
                            onCustomBrand={() => selectCustomBrand(s.key)}
                            modelPresets={modelPresets}
                            onApplyModelPreset={(mp) => applyModelPresetToSeat(s.key, mp)}
                            onSaveModelPreset={async (args) => {
                              const saved = await saveModelPreset(args);
                              setSeats((cur) =>
                                cur.map((seat) => (seat.key === s.key ? { ...seat, brand: saved.brand, model_preset_id: saved.id } : seat)),
                              );
                              return saved;
                            }}
                            onDeleteModelPreset={async (id) => {
                              await deleteModelPreset(id);
                              setSeats((cur) => cur.map((seat) => (seat.model_preset_id === id ? { ...seat, model_preset_id: null } : seat)));
                            }}
                            onManageBrand={(brandId) => setVaultModal({ tab: "models", brand: brandId })}
                            vaultKeys={keys.map((k) => k.key_ref)}
                            vaultKeyEntries={keys}
                            botArchetypes={stage?.botArchetypes}
                          />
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

      <KeysDialog
        open={!!vaultModal}
        onClose={() => setVaultModal(null)}
        initialTab={vaultModal?.tab ?? "models"}
        initialBrand={vaultModal?.brand}
      />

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
  onCustomBrand,
  modelPresets,
  onApplyModelPreset,
  onSaveModelPreset,
  onDeleteModelPreset,
  onManageBrand,
  vaultKeys,
  vaultKeyEntries,
  botArchetypes,
}: {
  s: SeatDraft;
  index: number;
  patch: (v: Partial<SeatDraft>) => void;
  patchModel: (v: Partial<SeatDraft>) => void;
  onBrand: (b: BrandPreset) => void;
  onCustomBrand: () => void;
  modelPresets: ModelPreset[];
  onApplyModelPreset: (mp: ModelPreset) => void;
  onSaveModelPreset: (payload: { id?: string; brand: string; name: string; description?: string; seat: LineupSeatTemplate }) => Promise<ModelPreset>;
  onDeleteModelPreset: (id: string) => Promise<void>;
  onManageBrand: (brandId: string) => void;
  vaultKeys: string[];
  vaultKeyEntries: VaultKey[];
  botArchetypes?: readonly BotArchetypeOption[];
}) {
  const toast = useToast();
  const brand = BRAND_PRESETS.find((b) => b.id === s.brand);
  const effectiveBrand = s.brand ?? CUSTOM_BRAND_ID;
  const effectiveBrandMeta = brandMeta(effectiveBrand);
  const brandPresets = useMemo(
    () => modelPresets.filter((p) => p.brand === effectiveBrand),
    [modelPresets, effectiveBrand],
  );
  const presetCounts = useMemo(() => {
    const map: Record<string, number> = {};
    for (const p of modelPresets) {
      map[p.brand] = (map[p.brand] ?? 0) + 1;
    }
    return map;
  }, [modelPresets]);
  const activeModelPreset = brandPresets.find((p) => p.id === s.model_preset_id) ?? null;

  const [saveSlotOpen, setSaveSlotOpen] = useState(false);
  const [slotName, setSlotName] = useState("");
  const [savingSlot, setSavingSlot] = useState(false);
  const [confirmDelSlotId, setConfirmDelSlotId] = useState<string | null>(null);
  const [renamingSlot, setRenamingSlot] = useState<{ id: string; name: string } | null>(null);
  const slotRenameCancelRef = useRef(false);

  useEffect(() => {
    if (!confirmDelSlotId) return;
    const t = setTimeout(() => setConfirmDelSlotId(null), 3200);
    return () => clearTimeout(t);
  }, [confirmDelSlotId]);

  const existingSlotByName = useMemo(() => {
    const q = slotName.trim();
    if (!q) return null;
    return brandPresets.find((x) => x.name === q) ?? null;
  }, [brandPresets, slotName]);

  const defaultSlotSuggestion = () => {
    if (s.adapter_type === "api_hosted" && s.model.trim()) return s.model.trim().slice(0, 40);
    if ((s.adapter_type === "cli" || s.adapter_type === "mcp") && s.model_label.trim()) return s.model_label.trim().slice(0, 40);
    return `${effectiveBrandMeta.display_name} 方案 ${brandPresets.length + 1}`;
  };

  const commitSaveSlot = async (overwritePreset?: ModelPreset) => {
    const targetName = overwritePreset ? overwritePreset.name : slotName.trim();
    if (!targetName || savingSlot) return;
    setSavingSlot(true);
    try {
      let effectiveKeyRef = s.key_ref.trim();
      let autoDeposited = false;
      if (s.adapter_type === "api_hosted" && !effectiveKeyRef && s.inline_key.trim()) {
        effectiveKeyRef = await depositInlineKeyToVault({
          inlineKey: s.inline_key,
          provider: s.provider,
          baseUrl: s.base_url,
          existingKeys: vaultKeyEntries,
          fallbackBrand: effectiveBrand,
        });
        patch({ key_ref: effectiveKeyRef, inline_key: "" });
        autoDeposited = true;
      }
      const seatTpl = draftToTemplate({ ...s, brand: effectiveBrand, key_ref: effectiveKeyRef });
      const targetId = overwritePreset ? overwritePreset.id : existingSlotByName?.id;
      const saved = await onSaveModelPreset({
        id: targetId,
        brand: effectiveBrand,
        name: targetName,
        description: overwritePreset?.description ?? "",
        seat: seatTpl,
      });
      setSlotName("");
      setSaveSlotOpen(false);
      toast(
        autoDeposited
          ? `已自动存入密钥 ${effectiveKeyRef} 并保存 ${effectiveBrandMeta.display_name} 模板「${saved.name}」`
          : targetId
            ? `已更新 ${effectiveBrandMeta.display_name} 模板「${saved.name}」`
            : `已存入 ${effectiveBrandMeta.display_name} 模板「${saved.name}」`,
      );
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setSavingSlot(false);
    }
  };

  const commitRenameSlot = async (mp: ModelPreset, rawName: string) => {
    setRenamingSlot(null);
    const nextName = rawName.trim().slice(0, 60);
    if (!nextName || nextName === mp.name) return;
    if (brandPresets.some((x) => x.id !== mp.id && x.name === nextName)) {
      toast(`该模型下已有名为「${nextName}」的模板`, "err");
      return;
    }
    try {
      await onSaveModelPreset({
        id: mp.id,
        brand: mp.brand,
        name: nextName,
        description: mp.description ?? "",
        seat: mp.seat,
      });
      toast(`已改名为「${nextName}」`);
    } catch (e) {
      toast(errorText(e), "err");
    }
  };

  const selectedArchetype = botArchetypes?.find((a) => a.id === s.archetype) ?? null;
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
      {/* one-click model brands: binds model family + opens its independent multi-template slots */}
      <div className="row wrap" style={{ gap: 5, marginTop: 10 }}>
        {BRAND_PRESETS.map((b) => {
          const on = s.brand === b.id;
          const cnt = presetCounts[b.id] ?? 0;
          return (
            <motion.button
              key={b.id}
              whileTap={{ scale: 0.94 }}
              transition={spring.bouncy}
              onClick={() => onBrand(b)}
              title={`${b.display_name}${cnt > 0 ? ` · 已存 ${cnt} 套模板（点击载入最新模板）` : ` · ${adapterMeta(b.adapter_type).label}`}`}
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
              {cnt > 0 && (
                <span className="num" style={{ fontSize: 10, opacity: 0.72, fontWeight: 600 }}>
                  {cnt}
                </span>
              )}
            </motion.button>
          );
        })}
        <motion.button
          whileTap={{ scale: 0.94 }}
          transition={spring.bouncy}
          onClick={onCustomBrand}
          title={`其他自定义模型${(presetCounts[CUSTOM_BRAND_ID] ?? 0) > 0 ? ` · 已存 ${presetCounts[CUSTOM_BRAND_ID]} 套模板` : ""}`}
          className="row"
          style={{
            gap: 5,
            height: 24,
            padding: "0 9px 0 7px",
            borderRadius: 999,
            cursor: "pointer",
            fontSize: 11.5,
            border: `1px solid ${s.brand === CUSTOM_BRAND_ID ? "#5F7182" : "var(--line)"}`,
            background: s.brand === CUSTOM_BRAND_ID ? "#5F718214" : "var(--surface)",
            color: "var(--tx-1)",
            fontWeight: s.brand === CUSTOM_BRAND_ID ? 600 : 450,
          }}
        >
          <i className="dot" style={{ color: "#5F7182", width: 7, height: 7 }} />
          其他
          {(presetCounts[CUSTOM_BRAND_ID] ?? 0) > 0 && (
            <span className="num" style={{ fontSize: 10, opacity: 0.72, fontWeight: 600 }}>
              {presetCounts[CUSTOM_BRAND_ID]}
            </span>
          )}
        </motion.button>
      </div>

      {/* Per-model multi-template switcher bar */}
      <div
        className="col"
        style={{
          gap: 6,
          marginTop: 8,
          padding: "7px 9px",
          borderRadius: 11,
          background: "var(--surface-2)",
          border: "1px solid var(--line)",
        }}
      >
        <div className="row wrap" style={{ gap: 5, alignItems: "center" }}>
          <span className="muted" style={{ fontSize: 11, fontWeight: 600, flexShrink: 0, marginRight: 2 }}>
            {effectiveBrandMeta.display_name} 模板
          </span>
          {brandPresets.map((mp) => {
            const on = s.model_preset_id === mp.id;
            const armed = confirmDelSlotId === mp.id;
            const isRenaming = renamingSlot?.id === mp.id;
            const tipParts = [
              mp.seat.adapter_type === "api_hosted" ? mp.seat.model || "API" : adapterMeta(mp.seat.adapter_type).short,
              mp.seat.api_key_ref || null,
              mp.seat.base_url || null,
            ].filter(Boolean);
            return (
              <div
                key={mp.id}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  borderRadius: 8,
                  border: `1px solid ${armed ? "var(--danger-line)" : on ? effectiveBrandMeta.color : "var(--line)"}`,
                  background: armed ? "var(--danger-soft)" : on ? `${effectiveBrandMeta.color}16` : "var(--surface)",
                  overflow: "hidden",
                  maxWidth: 230,
                }}
              >
                {isRenaming ? (
                  <input
                    className="input"
                    autoFocus
                    maxLength={60}
                    value={renamingSlot.name}
                    onChange={(e) => setRenamingSlot({ id: mp.id, name: e.target.value })}
                    onFocus={(e) => e.currentTarget.select()}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") e.currentTarget.blur();
                      if (e.key === "Escape") {
                        slotRenameCancelRef.current = true;
                        e.currentTarget.blur();
                      }
                    }}
                    onBlur={() => {
                      if (slotRenameCancelRef.current) {
                        slotRenameCancelRef.current = false;
                        setRenamingSlot(null);
                        return;
                      }
                      void commitRenameSlot(mp, renamingSlot.name);
                    }}
                    aria-label={`重命名模板 ${mp.name}`}
                    style={{ width: 115, height: 22, padding: "2px 6px", fontSize: 11.5, border: 0 }}
                  />
                ) : (
                  <button
                    type="button"
                    onClick={() => onApplyModelPreset(mp)}
                    title={`切换至「${mp.name}」${tipParts.length ? `（${tipParts.join(" · ")}）` : ""}`}
                    className="ellipsis"
                    style={{
                      border: 0,
                      background: "transparent",
                      color: "var(--tx-0)",
                      fontSize: 11.5,
                      fontWeight: on ? 600 : 450,
                      padding: "2px 7px",
                      height: 22,
                      cursor: "pointer",
                      maxWidth: 150,
                    }}
                  >
                    {mp.name}
                  </button>
                )}
                {!isRenaming && !armed && on && (
                  <button
                    type="button"
                    onClick={() => setRenamingSlot({ id: mp.id, name: mp.name })}
                    aria-label={`重命名模板 ${mp.name}`}
                    title="重命名此模板"
                    style={{
                      border: 0,
                      borderLeft: "1px solid var(--line)",
                      background: "transparent",
                      color: "var(--tx-3)",
                      width: 20,
                      height: 22,
                      padding: 0,
                      cursor: "pointer",
                      display: "grid",
                      placeItems: "center",
                    }}
                  >
                    <PencilIcon />
                  </button>
                )}
                {!isRenaming && (
                  <button
                    type="button"
                    onClick={async () => {
                      if (!armed) {
                        setConfirmDelSlotId(mp.id);
                        return;
                      }
                      setConfirmDelSlotId(null);
                      try {
                        await onDeleteModelPreset(mp.id);
                        toast(`已删除模板「${mp.name}」`);
                      } catch (e) {
                        toast(errorText(e), "err");
                      }
                    }}
                    aria-label={armed ? `确认删除模板 ${mp.name}` : `删除模板 ${mp.name}`}
                    title={armed ? "再点一次确认删除" : "删除此模板"}
                    style={{
                      border: 0,
                      borderLeft: "1px solid var(--line)",
                      background: "transparent",
                      color: armed ? "var(--danger)" : "var(--tx-3)",
                      fontSize: armed ? 10.5 : 12.5,
                      fontWeight: armed ? 600 : 400,
                      padding: armed ? "0 5px" : 0,
                      width: armed ? "auto" : 20,
                      height: 22,
                      cursor: "pointer",
                      display: "grid",
                      placeItems: "center",
                    }}
                  >
                    {armed ? "删?" : "×"}
                  </button>
                )}
              </div>
            );
          })}
          {brandPresets.length === 0 && !saveSlotOpen && (
            <span className="muted" style={{ fontSize: 11 }}>
              暂无模板，可存多个配置随时切换
            </span>
          )}
          <span className="grow" />
          {activeModelPreset && !saveSlotOpen && (
            <button
              type="button"
              disabled={savingSlot}
              onClick={() => void commitSaveSlot(activeModelPreset)}
              title={`用当前参数覆盖保存「${activeModelPreset.name}」`}
              style={{
                border: "1px solid var(--line)",
                background: "var(--surface)",
                color: "var(--tx-1)",
                borderRadius: 7,
                height: 22,
                padding: "0 7px",
                fontSize: 11,
                cursor: "pointer",
              }}
            >
              覆盖更新
            </button>
          )}
          <button
            type="button"
            onClick={() => onManageBrand(effectiveBrand)}
            title={`在模型模板库中查看/管理「${effectiveBrandMeta.display_name}」的全部模板`}
            style={{
              border: "1px solid var(--line)",
              background: "var(--surface)",
              color: "var(--tx-2)",
              borderRadius: 7,
              height: 22,
              padding: "0 7px",
              fontSize: 11,
              cursor: "pointer",
            }}
          >
            管理
          </button>
          <button
            type="button"
            onClick={() => {
              setSaveSlotOpen((v) => {
                const next = !v;
                if (next && !slotName.trim()) setSlotName(defaultSlotSuggestion());
                return next;
              });
            }}
            style={{
              border: `1px solid ${saveSlotOpen ? "var(--accent)" : "var(--line)"}`,
              background: saveSlotOpen ? "var(--accent-wash)" : "var(--surface)",
              color: saveSlotOpen ? "var(--accent-deep)" : "var(--tx-1)",
              borderRadius: 7,
              height: 22,
              padding: "0 7px",
              fontSize: 11,
              fontWeight: 550,
              cursor: "pointer",
            }}
          >
            {saveSlotOpen ? "收起" : "＋ 存模板"}
          </button>
        </div>

        <AnimatePresence initial={false}>
          {saveSlotOpen && (
            <motion.div
              key="slot-save"
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: "auto", opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              transition={spring.fluid}
              style={{ overflow: "hidden" }}
            >
              <div className="row" style={{ gap: 6, paddingTop: 2 }}>
                <input
                  className="input"
                  style={{ flex: 1, height: 28, padding: "4px 8px", fontSize: 12 }}
                  maxLength={60}
                  value={slotName}
                  onChange={(e) => setSlotName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && slotName.trim() && !savingSlot) {
                      e.preventDefault();
                      void commitSaveSlot();
                    }
                    if (e.key === "Escape") setSaveSlotOpen(false);
                  }}
                  placeholder={`存入「${effectiveBrandMeta.display_name}」的模板名，如：中转站·高思考`}
                  autoFocus
                />
                <Btn
                  size="xs"
                  variant="primary"
                  disabled={!slotName.trim() || savingSlot}
                  onClick={() => void commitSaveSlot()}
                  style={{ height: 28, padding: "0 10px", fontSize: 11.5 }}
                >
                  {savingSlot ? "保存中…" : existingSlotByName ? "覆盖" : "保存"}
                </Btn>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
      <AnimatePresence initial={false} mode="popLayout">
        {s.adapter_type === "rule_bot" && botArchetypes && botArchetypes.length > 0 && (
          <motion.div key="bot-arch" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} transition={spring.fluid} style={{ overflow: "hidden" }}>
            <div className="row wrap" style={{ gap: 8, paddingTop: 10, alignItems: "center" }}>
              <span className="muted" style={{ fontSize: 12, flexShrink: 0 }}>
                博弈人格
              </span>
              <select
                className="select"
                style={{ width: 170, padding: "5px 9px", fontSize: 12.5 }}
                value={selectedArchetype ? selectedArchetype.id : ""}
                onChange={(e) => patch({ archetype: e.target.value })}
                aria-label={`座位 #${index + 1} 博弈人格`}
              >
                <option value="">自动匹配（反差配对）</option>
                {botArchetypes.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.label}
                  </option>
                ))}
              </select>
              {selectedArchetype?.hint && (
                <span className="muted ellipsis" style={{ fontSize: 11.5, flex: 1, minWidth: 140 }}>
                  {selectedArchetype.hint}
                </span>
              )}
            </div>
          </motion.div>
        )}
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
                total_turn_timeout_sec: s.total_turn_timeout_sec,
              }}
              vaultKeys={vaultKeys}
              vaultKeyEntries={vaultKeyEntries}
              hideLocalPresets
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
