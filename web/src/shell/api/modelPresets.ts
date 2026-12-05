import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./client";
import type { AdapterType, ApiProviderKind, LineupSeatTemplate, ModelPreset, ReasoningEffortKind } from "./types";
import { BRAND_PRESETS, PALETTE, SEAT_NAMES } from "../constants";

const MODEL_PRESETS_CACHE_KEY = "tz.modelPresets.cache.v1";
const MODEL_PRESETS_SYNC_EVENT = "tz:model-presets-changed";

const VALID_ADAPTERS: AdapterType[] = ["rule_bot", "api_hosted", "cli", "mcp", "human_web"];
const VALID_PROVIDERS: ApiProviderKind[] = ["openai_compatible", "anthropic", "gemini"];
const VALID_EFFORTS: ReasoningEffortKind[] = ["default", "none", "low", "medium", "high"];

export interface ModelBrandOption {
  id: string;
  display_name: string;
  color: string;
}

export const CUSTOM_BRAND_ID = "custom";

export const MODEL_BRAND_OPTIONS: ModelBrandOption[] = [
  ...BRAND_PRESETS.map((b) => ({ id: b.id, display_name: b.display_name, color: b.color })),
  { id: CUSTOM_BRAND_ID, display_name: "其他", color: "#5F7182" },
];

export function brandMeta(brandId: string | null | undefined): ModelBrandOption {
  const key = (brandId ?? "").trim().toLowerCase();
  return MODEL_BRAND_OPTIONS.find((b) => b.id === key) ?? MODEL_BRAND_OPTIONS[MODEL_BRAND_OPTIONS.length - 1];
}

export function sanitizeSeatTemplate(raw: unknown, idx = 0): LineupSeatTemplate {
  const r = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const adapter_type: AdapterType =
    typeof r.adapter_type === "string" && VALID_ADAPTERS.includes(r.adapter_type as AdapterType)
      ? (r.adapter_type as AdapterType)
      : "rule_bot";
  const out: LineupSeatTemplate = {
    display_name: typeof r.display_name === "string" && r.display_name.trim() ? r.display_name.trim() : SEAT_NAMES[idx % SEAT_NAMES.length],
    avatar_color: typeof r.avatar_color === "string" && r.avatar_color.trim() ? r.avatar_color.trim() : PALETTE[idx % PALETTE.length],
    adapter_type,
    brand: typeof r.brand === "string" && r.brand.trim() ? r.brand.trim().toLowerCase() : null,
  };
  if (typeof r.model_label === "string" && r.model_label.trim()) out.model_label = r.model_label.trim();
  if (typeof r.voice_id === "string" && r.voice_id.trim()) out.voice_id = r.voice_id.trim();
  if (typeof r.provider === "string" && VALID_PROVIDERS.includes(r.provider as ApiProviderKind)) {
    out.provider = r.provider as ApiProviderKind;
  }
  if (typeof r.model === "string") out.model = r.model.trim();
  if (typeof r.base_url === "string") out.base_url = r.base_url.trim();
  if (typeof r.api_key_ref === "string") out.api_key_ref = r.api_key_ref.trim();
  if (typeof r.reasoning_effort === "string" && VALID_EFFORTS.includes(r.reasoning_effort as ReasoningEffortKind)) {
    out.reasoning_effort = r.reasoning_effort as ReasoningEffortKind;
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

export function sanitizeModelPreset(raw: unknown): ModelPreset | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const id = typeof r.id === "string" ? r.id.trim() : "";
  const brand = typeof r.brand === "string" ? r.brand.trim().toLowerCase() : "";
  const name = typeof r.name === "string" ? r.name.trim() : "";
  if (!id || !brand || !name) return null;
  const seat = sanitizeSeatTemplate(r.seat, 0);
  seat.brand = brand;
  return {
    id,
    brand,
    name,
    description: typeof r.description === "string" ? r.description.trim() : "",
    updated_at: typeof r.updated_at === "string" ? r.updated_at : undefined,
    seat,
  };
}

function loadCachedModelPresets(): ModelPreset[] {
  try {
    const raw = localStorage.getItem(MODEL_PRESETS_CACHE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.map(sanitizeModelPreset).filter((x): x is ModelPreset => x !== null);
  } catch {
    return [];
  }
}

function saveCachedModelPresets(list: ModelPreset[]) {
  try {
    const clean = list.map(sanitizeModelPreset).filter((x): x is ModelPreset => x !== null);
    localStorage.setItem(MODEL_PRESETS_CACHE_KEY, JSON.stringify(clean));
  } catch {
    /* ignore storage quota */
  }
}

function broadcastModelPresetsChanged() {
  window.dispatchEvent(new Event(MODEL_PRESETS_SYNC_EVENT));
}

export function useModelPresets(enabled = true) {
  const [presets, setPresets] = useState<ModelPreset[]>(() => loadCachedModelPresets());

  const refresh = useCallback(async () => {
    try {
      const res = await api.god<{ presets: ModelPreset[] }>("GET", "/api/v1/god/model-presets");
      const clean = (res.presets ?? []).map(sanitizeModelPreset).filter((x): x is ModelPreset => x !== null);
      setPresets(clean);
      saveCachedModelPresets(clean);
    } catch {
      /* graceful fallback to cached presets */
    }
  }, []);

  useEffect(() => {
    if (enabled) void refresh();
  }, [enabled, refresh]);

  useEffect(() => {
    const onSync = () => setPresets(loadCachedModelPresets());
    window.addEventListener(MODEL_PRESETS_SYNC_EVENT, onSync);
    window.addEventListener("storage", onSync);
    return () => {
      window.removeEventListener(MODEL_PRESETS_SYNC_EVENT, onSync);
      window.removeEventListener("storage", onSync);
    };
  }, []);

  const savePreset = useCallback(
    async (payload: { id?: string; brand: string; name: string; description?: string; seat: LineupSeatTemplate }): Promise<ModelPreset> => {
      const brand = payload.brand.trim().toLowerCase() || CUSTOM_BRAND_ID;
      const name = payload.name.trim().slice(0, 60);
      const description = (payload.description ?? "").trim().slice(0, 200);
      const seat = sanitizeSeatTemplate({ ...payload.seat, brand }, 0);
      const reqBody: { id?: string; brand: string; name: string; description: string; seat: LineupSeatTemplate } = {
        brand,
        name,
        description,
        seat,
      };
      if (payload.id && !payload.id.startsWith("local_mp_")) {
        reqBody.id = payload.id;
      }
      try {
        const res = await api.god<{ preset: ModelPreset }>("POST", "/api/v1/god/model-presets", reqBody);
        const saved = sanitizeModelPreset(res.preset);
        if (!saved) throw new Error("Invalid model preset returned by server.");
        const next = [saved, ...loadCachedModelPresets().filter((x) => x.id !== saved.id)];
        saveCachedModelPresets(next);
        setPresets(next);
        broadcastModelPresetsChanged();
        return saved;
      } catch (e) {
        if (e instanceof ApiError && e.status !== 404) throw e;
        const localSaved: ModelPreset = {
          id: payload.id ?? `local_mp_${Date.now().toString(36)}`,
          brand,
          name,
          description,
          updated_at: new Date().toISOString(),
          seat,
        };
        const next = [localSaved, ...loadCachedModelPresets().filter((x) => x.id !== localSaved.id)];
        saveCachedModelPresets(next);
        setPresets(next);
        broadcastModelPresetsChanged();
        return localSaved;
      }
    },
    [],
  );

  const deletePreset = useCallback(async (id: string) => {
    try {
      if (!id.startsWith("local_mp_")) {
        await api.god<{ deleted: boolean; id: string }>("DELETE", `/api/v1/god/model-presets/${encodeURIComponent(id)}`);
      }
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) throw e;
    }
    const next = loadCachedModelPresets().filter((x) => x.id !== id);
    saveCachedModelPresets(next);
    setPresets(next);
    broadcastModelPresetsChanged();
  }, []);

  const byBrand = useCallback(
    (brand: string | null | undefined) => {
      const key = (brand ?? "").trim().toLowerCase() || CUSTOM_BRAND_ID;
      return presets.filter((p) => p.brand === key);
    },
    [presets],
  );

  return { presets, byBrand, refresh, savePreset, deletePreset };
}
