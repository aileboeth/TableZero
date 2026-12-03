import type { AdapterType, MatchStatus, PresenceState } from "./api/types";

// muted, earthy seat colours (clay, sky, olive, ochre, heather, rose, slate, teal)
export const PALETTE = ["#D97757", "#6A9BCC", "#788C5D", "#C9A04E", "#8E7CC3", "#C46A7E", "#5F7182", "#4E9A8C"];
export const SEAT_NAMES = ["Nova", "Orbit", "Pulse", "Quasar", "Rigel", "Sirius", "Tycho", "Vega"];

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
