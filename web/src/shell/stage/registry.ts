// Game stage plugin contract. The shell only knows this interface; games register
// themselves from src/games/* at startup. Nothing in src/shell may name a game.
import type React from "react";
import type {
  ActionSpec,
  DomainEvent,
  GameManifest,
  MentalModel,
  Presence,
  SeatInfo,
  Thought,
  ViewProjection,
} from "../api/types";
import type { SeatProgress } from "../api/matchFeed";
import type { SfxName, SpeakLine } from "../ui/audio";

export interface StageProps {
  manifest: GameManifest | null;
  view: ViewProjection | null;
  /** "god" or a seat_id */
  viewer: string;
  seats: SeatInfo[];
  presences: Record<string, Presence>;
  /** god-only platform channels (empty for seats) */
  mentalModels: Record<string, MentalModel>;
  pendingActions: Record<string, { action_type: string; payload: Record<string, unknown> } | null>;
  /** god-only inner thoughts (empty for seats) */
  thoughts: Thought[];
  events: DomainEvent[];
  focusSeat: string | null;
  onFocusSeat: (seatId: string | null) => void;
  /** revealed identities overlay toggle (god) */
  reveal: boolean;
  compact?: boolean;
  /**
   * true while the viewer watches the live feed as it happens (not a replay scrub, not an
   * old finished match): the stage may choreograph freshly resolved turns and play sounds.
   */
  live?: boolean;
  /** god-only live streaming telemetry per thinking seat (drafts, reasoning preview, timer) */
  progress?: Record<string, SeatProgress>;
}

/** what the shell should do when a fresh live event arrives */
export interface EventCue {
  sfx?: SfxName;
  /** a line for the ordered speech queue (only read when the viewer enabled voice) */
  line?: SpeakLine;
}

export interface ComposerProps {
  legalActions: ActionSpec[];
  view: ViewProjection | null;
  seats: SeatInfo[];
  selfSeatId: string;
  requireThought: boolean;
  submitting: boolean;
  error: string | null;
  onSubmit: (action_type: string, payload: Record<string, unknown>, inner_thought?: string) => void;
}

export interface SeatTag {
  label: string;
  tone: "danger" | "warn" | "info" | "live" | "vio" | "muted";
}

export interface BotArchetypeOption {
  id: string;
  label: string;
  hint?: string;
}

export interface StagePlugin {
  gameId: string;
  /**
   * Main board. It is given a box of fixed size (the shell never scrolls it):
   * fill 100% height and fit the board inside; scroll internally only for secondary lists.
   */
  Stage: React.ComponentType<StageProps>;
  /** optional rich action composer for human seats; shell falls back to schema forms */
  Composer?: React.ComponentType<ComposerProps>;
  /** optional short tags rendered on seat cards (role, dead, etc.) */
  seatTags?: (view: ViewProjection | null, seatId: string, viewer: string) => SeatTag[];
  /** optional one-line facts for a seat card (location, progress, cooldowns…), shown muted in the seat rail */
  seatMeta?: (view: ViewProjection | null, seatId: string, viewer: string) => string[];
  /** faction id of a seat if visible (powers faction filters in the thought stream) */
  seatFaction?: (view: ViewProjection | null, seatId: string) => string | undefined;
  /** return true while the board itself shows inner thoughts (the shell then pauses its thought danmaku) */
  muteDanmaku?: (view: ViewProjection | null) => boolean;
  /** is this seat out of the game */
  seatOut?: (view: ViewProjection | null, seatId: string) => boolean;
  /** icon/tone for a domain event in the feed */
  eventStyle?: (e: DomainEvent) => { icon?: string; tone?: SeatTag["tone"] } | undefined;
  /**
   * sound / voice for a fresh live event (never called for snapshot catch-up or replay).
   * Events the stage choreographs itself should return undefined here to avoid double cues.
   */
  eventCue?: (e: DomainEvent) => EventCue | undefined;
  /**
   * recommended config overrides for new matches; the setup page applies each key only
   * when the manifest's config_schema actually declares it
   */
  setupDefaults?: Record<string, unknown>;
  /** optional game-specific RuleBot personality/archetype choices shown on the setup page */
  botArchetypes?: readonly BotArchetypeOption[];
  /** human labels for action_type / field names / enum values */
  labels?: { actions?: Record<string, string>; fields?: Record<string, string>; enums?: Record<string, string> };
  /** stage-specific hero accent for lobby cards */
  accent?: string;
  /** short tagline shown on the lobby card */
  tagline?: string;
  /** decorative emblem for lobby card / setup hero */
  Emblem?: React.ComponentType<{ size?: number }>;
}

const registry = new Map<string, StagePlugin>();

export function registerStage(p: StagePlugin) {
  registry.set(p.gameId, p);
}

export function getStage(gameId: string | null | undefined): StagePlugin | undefined {
  return gameId ? registry.get(gameId) : undefined;
}
