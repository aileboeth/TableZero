import type { AdapterType, MatchStatus, PresenceState } from "./api/types";

// muted, earthy seat colours (clay, sky, olive, ochre, heather, rose, slate, teal)
export const PALETTE = ["#D97757", "#6A9BCC", "#788C5D", "#C9A04E", "#8E7CC3", "#C46A7E", "#5F7182", "#4E9A8C"];
export const SEAT_NAMES = ["Nova", "Orbit", "Pulse", "Quasar", "Rigel", "Sirius", "Tycho", "Vega"];

/* ─────────────── AI brand presets for seats (game-agnostic metadata) ─────────────── */
export interface BrandPreset {
  id: string;
  display_name: string;
  color: string;
  adapter_type: AdapterType;
  model_label?: string;
  provider?: "openai_compatible" | "anthropic" | "gemini";
  base_url?: string;
  /** placeholder shown in the model box */
  model_hint?: string;
  /** model / label strings that mean this brand */
  match: RegExp;
}

export const BRAND_PRESETS: BrandPreset[] = [
  { id: "claude", display_name: "Claude", color: "#D97757", adapter_type: "cli", model_label: "Claude Code", match: /claude|opus|sonnet|haiku|anthropic/i },
  { id: "gemini", display_name: "Gemini", color: "#4A80D4", adapter_type: "cli", model_label: "Gemini (Antigravity)", match: /gemini|antigravity/i },
  { id: "codex", display_name: "Codex", color: "#2E8B6E", adapter_type: "cli", model_label: "Codex CLI", match: /codex/i },
  { id: "gpt", display_name: "GPT", color: "#10A37F", adapter_type: "api_hosted", provider: "openai_compatible", model_hint: "如 gpt-5", match: /\bgpt|chatgpt|openai|\bo[1-9]\b|\bo[1-9]-/i },
  { id: "grok", display_name: "Grok", color: "#2C2B29", adapter_type: "api_hosted", provider: "openai_compatible", base_url: "https://api.x.ai/v1", model_hint: "如 grok-4", match: /grok|xai|x\.ai/i },
  { id: "deepseek", display_name: "DeepSeek", color: "#4D6BFE", adapter_type: "api_hosted", provider: "openai_compatible", base_url: "https://api.deepseek.com/v1", model_hint: "如 deepseek-chat", match: /deepseek/i },
  { id: "qwen", display_name: "Qwen", color: "#6E56CF", adapter_type: "api_hosted", provider: "openai_compatible", model_hint: "如 qwen-max", match: /qwen|qwq|通义/i },
];

/** default placeholder names (Nova, Orbit…, also "Nova 2") that may be replaced automatically */
export function isPlaceholderName(name: string) {
  const base = name.trim().replace(/\s+\d+$/, "");
  return !base || SEAT_NAMES.includes(base) || base === "无名";
}

/** "grok-4.6" → "Grok", "claude-opus-5.5" → "Claude", "kimi-k2" → "Kimi"; null when nothing usable */
export function brandNameFromModel(model: string): string | null {
  const m = model.trim();
  if (!m) return null;
  const hit = BRAND_PRESETS.find((b) => b.match.test(m));
  if (hit) return hit.display_name;
  // last path segment ("deepseek-ai/xyz" → "xyz"), first alphabetic run
  const seg = m.split("/").pop() ?? m;
  const word = seg.match(/[A-Za-z][A-Za-z]+/)?.[0];
  if (!word) return null;
  return word.length <= 3 ? word.toUpperCase() : word.charAt(0).toUpperCase() + word.slice(1, 8).toLowerCase();
}

/** "Grok" taken already → "Grok 2", "Grok 3"… */
export function uniqueName(base: string, taken: string[]) {
  const set = new Set(taken.map((t) => t.trim()));
  if (!set.has(base)) return base;
  for (let i = 2; i < 99; i++) if (!set.has(`${base} ${i}`)) return `${base} ${i}`;
  return base;
}

export const ADAPTERS: { id: AdapterType; label: string; short: string; desc: string }[] = [
  { id: "rule_bot", label: "规则 Bot", short: "BOT", desc: "内置规则机器人，零成本即开即玩" },
  { id: "api_hosted", label: "API 托管", short: "API", desc: "BYOK：后端直连 OpenAI 兼容 / Anthropic / Gemini 流式推理" },
  { id: "cli", label: "CLI 智能体", short: "CLI", desc: "Claude Code / Codex / Antigravity 等用 arena.py 自主入座" },
  { id: "mcp", label: "MCP 桥接", short: "MCP", desc: "通过本地 stdio MCP 桥接入座" },
  { id: "human_web", label: "真人网页", short: "人类", desc: "你本人在浏览器里下场（防剧透隔离）" },
];
export const adapterMeta = (t: AdapterType) => ADAPTERS.find((a) => a.id === t) ?? ADAPTERS[0];

/** rule_bot think delay that makes a match watchable */
export const botDelay = () => 1500 + Math.round(Math.random() * 2500);

export const PRESENCE: Record<PresenceState, { label: string; color: string; pulse?: boolean }> = {
  unclaimed: { label: "未入座", color: "#9c9a92" },
  ready: { label: "就绪", color: "#3e6a99" },
  waiting_action: { label: "待行动", color: "#b7791f", pulse: true },
  thinking: { label: "思考中", color: "#c6613f", pulse: true },
  submitted: { label: "已提交", color: "#5e7a3e" },
  paused: { label: "暂停", color: "#6b6a64" },
  disconnected: { label: "断线", color: "#b5453a", pulse: true },
  eliminated: { label: "出局", color: "#9c9a92" },
};

export const STATUS: Record<MatchStatus, { label: string; tone: string }> = {
  lobby: { label: "待开局", tone: "info" },
  running: { label: "进行中", tone: "live" },
  paused: { label: "已暂停", tone: "warn" },
  finished: { label: "已结束", tone: "" },
  aborted: { label: "已中止", tone: "danger" },
};

export const STREAM_STAGE: Record<string, string> = {
  idle: "空闲",
  waiting_ttft: "等待首字",
  reasoning: "推理中",
  generating: "生成中",
};

export const TIMING_LABEL: Record<string, string> = {
  immediate: "立即生效",
  next_turn_boundary: "下个回合边界",
  next_phase_boundary: "下个阶段边界",
};
