// Game-agnostic wire types mirroring server/core/models.py and plugin_api.py.
// Nothing in here may name a specific game.

export type MatchStatus = "lobby" | "running" | "paused" | "finished" | "aborted";
export type AdapterType = "cli" | "mcp" | "api_hosted" | "human_web" | "rule_bot";
export type PresenceState =
  | "unclaimed"
  | "ready"
  | "waiting_action"
  | "thinking"
  | "submitted"
  | "paused"
  | "disconnected"
  | "eliminated";
export type StreamStage = "idle" | "waiting_ttft" | "reasoning" | "generating";

export type JsonSchema = {
  type?: string | string[];
  title?: string;
  description?: string;
  enum?: unknown[];
  default?: unknown;
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  items?: JsonSchema;
  anyOf?: JsonSchema[];
  $ref?: string;
  $defs?: Record<string, JsonSchema>;
  additionalProperties?: boolean | JsonSchema;
  x_hints?: Record<string, unknown>;
  [k: string]: unknown;
};

export interface GodCardSpec {
  card_id: string;
  name: string;
  description: string;
  allowed_phases: string[];
  default_timing: "immediate" | "next_turn_boundary" | "next_phase_boundary";
  params_schema: JsonSchema;
  public_announcement: boolean;
}

export interface GamePreset {
  id: string;
  name: string;
  description: string;
  recommended_players: number;
  config: Record<string, unknown>;
}

export interface GameManifest {
  game_id: string;
  name: string;
  version: string;
  description: string;
  min_players: number;
  max_players: number;
  tags: string[];
  factions: { id: string; label: string }[];
  presets: GamePreset[];
  config_schema: JsonSchema;
  god_cards: GodCardSpec[];
  ui_bundle_id: string;
  supports_mental_model: boolean;
  mental_model_schema: JsonSchema;
}

export interface SeatStats {
  actions_submitted: number;
  timeouts: number;
  invalid_retries: number;
  wait_polls: number;
  total_think_ms: number;
  est_prompt_tokens: number;
  est_completion_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  est_cost_usd: number;
}

export interface SeatInfo {
  seat_id: string;
  display_name: string;
  avatar_color: string;
  adapter_type: AdapterType;
  model_label: string | null;
  presence_state: PresenceState;
  last_seen_at: string | null;
  stats: SeatStats;
  seat_token?: string;
}

export interface TurnPolicy {
  mode: "simultaneous" | "sequential" | "system_auto";
  expected_seats: string[];
  pending_visibility: string;
  timeout_sec: number | null;
  timeout_behavior: string;
  allow_early_resolve: boolean;
}

export interface PhaseState {
  round_no: number;
  phase_id: string;
  phase_label: string;
  window_id: string;
  policy: TurnPolicy;
  opened_at: string;
  deadline_at: string | null;
  submitted_seats: string[];
}

export interface GameOutcome {
  winner_seats: string[];
  winner_factions: string[];
  reason: string;
  scores: Record<string, number>;
  summary_stats: Record<string, unknown>;
}

export interface QueuedIntervention {
  intervention_id: string;
  card_id: string;
  params: Record<string, unknown>;
  timing: string;
  announcement: string | null;
  queued_at: string;
}

export interface MatchSummary {
  match_id: string;
  game_id: string;
  game_version: string;
  title: string;
  status: MatchStatus;
  seed: number;
  config: Record<string, unknown>;
  seats: SeatInfo[];
  current_phase: PhaseState | null;
  turn_seq: number;
  event_seq: number;
  limits: Record<string, unknown> & {
    default_turn_timeout_sec?: number;
    external_turn_timeout_sec?: number;
  };
  queued_interventions?: QueuedIntervention[];
  outcome: GameOutcome | null;
  parent_match_id: string | null;
  forked_from_seq: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  seat_count?: number;
  current_round_no?: number;
  current_phase_label?: string | null;
}

export interface VisibilityScope {
  scope: "public" | "seats" | "god_only";
  seat_ids: string[];
}

export interface DomainEvent {
  event_seq: number;
  match_id: string;
  round_no: number;
  phase_id: string;
  turn_seq: number;
  timestamp: string;
  event_type: string;
  visibility: VisibilityScope;
  actor_seat_id: string | null;
  payload: Record<string, any>;
  summary_text: string;
  hidden_phase?: boolean;
}

export interface ViewProjection {
  viewer: string;
  game_id: string;
  round_no: number;
  phase_id: string;
  phase_label: string;
  public_board: Record<string, any>;
  private_state: Record<string, any>;
  ui_hints: Record<string, any>;
}

export interface ActionSpec {
  action_type: string;
  label: string;
  description: string;
  params_schema: JsonSchema;
  examples: Record<string, unknown>[];
}

export interface TurnPacket {
  match_id: string;
  seat_id: string;
  match_status: MatchStatus;
  round_no: number;
  phase_id: string;
  phase_label: string;
  turn_seq: number;
  window_id: string;
  turn_token: string | null;
  turn_policy_mode: string;
  is_your_turn: boolean;
  cursor_seq: number;
  view: ViewProjection;
  legal_actions: ActionSpec[];
  deadline_at: string | null;
  require_inner_thought: boolean;
  private_role_card: string | null;
}

export interface Presence {
  seat_id: string;
  adapter_type: AdapterType;
  state: PresenceState;
  thinking_since_ms?: number | null;
  last_heartbeat_ms?: number | null;
  stream_stage?: StreamStage;
  stream_chars?: number;
  estimated_tps?: number | null;
  error_message?: string | null;
  elapsed_sec?: number;
}

export interface Thought {
  id?: string;
  event_seq: number;
  round_no: number;
  phase_id: string;
  turn_seq: number;
  seat_id: string;
  inner_thought: string;
  reasoning_text?: string | null;
  mental_model?: MentalModel | null;
  timestamp: string;
}

export interface MentalModel {
  suspicion_map?: Record<string, number>;
  confidence?: number;
  [k: string]: unknown;
}

export interface CostTotals {
  est_prompt_tokens: number;
  est_completion_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  cache_hit_rate?: number;
  est_cost_usd: number;
}

export interface Bookmark {
  bookmark_id: string;
  match_id: string;
  event_seq: number;
  turn_seq: number;
  tag: string;
  note: string;
  created_at: string;
}

export interface SeatPromptBundle {
  seat_id: string;
  display_name: string;
  token_available: boolean;
  needs_rotate: boolean;
  seat_token?: string;
  powershell?: string;
  bash?: string;
  mcp?: string;
  join_command_ps?: string;
  join_command_bash?: string;
  nudge_command_ps?: string;
  [k: string]: unknown;
}

export type ApiProviderKind = "openai_compatible" | "anthropic" | "gemini";
export type ReasoningEffortKind = "default" | "none" | "low" | "medium" | "high";

export interface VaultKey {
  key_ref: string;
  name: string;
  masked: string;
  source: string;
  provider?: ApiProviderKind | "";
  base_url?: string;
}

export interface LineupSeatTemplate {
  display_name: string;
  avatar_color: string;
  adapter_type: AdapterType;
  model_label?: string | null;
  provider?: ApiProviderKind;
  model?: string;
  base_url?: string;
  api_key_ref?: string;
  reasoning_effort?: ReasoningEffortKind;
  proxy_mode?: string;
  total_turn_timeout_sec?: number;
  archetype?: string;
  voice_id?: string | null;
  brand?: string | null;
}

export interface LineupPreset {
  id: string;
  name: string;
  description?: string;
  updated_at?: string;
  seats: LineupSeatTemplate[];
}

export interface ModelPreset {
  id: string;
  brand: string;
  name: string;
  description?: string;
  updated_at?: string;
  seat: LineupSeatTemplate;
}

export interface WsFrame<P = any> {
  frame_type:
    | "snapshot.full"
    | "event.appended"
    | "thought.emitted"
    | "turn.opened"
    | "seat.presence"
    | "seat.thinking_progress"
    | "match.state_changed"
    | "cost.updated"
    | "pong";
  match_id: string;
  seq?: number;
  timestamp: string;
  payload: P;
}
