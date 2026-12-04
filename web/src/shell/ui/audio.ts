// Procedural sound effects (pure Web Audio, no asset files) + an ordered speech queue
// supporting both browser Web Speech and remote/voice-cloning TTS via the God TTS bridge.
// Generic on purpose: sound names describe the sound, never a game concept. Games decide
// which sound fits which of their events (StagePlugin.eventCue, or their own stage code).
import { useSyncExternalStore } from "react";
import { API_BASE, api, godToken } from "../api/client";

export type SfxName =
  | "step" // soft wooden footstep tick
  | "powerDown" // low power-down thrum
  | "klaxon" // rising alarm pulse
  | "slash" // sharp metallic slash + low thud
  | "siren" // emergency chime / siren
  | "stamp" // paper / stamp click
  | "whoosh" // airlock whoosh
  | "chord"; // celebratory chord

/* ─────────────── preferences (persisted per browser) ─────────────── */
export type VoiceScope = "highlights" | "all";
type Prefs = { sfx: boolean; voice: boolean; voiceScope: VoiceScope };
const PREF_KEY = "tz.audio.v1";
const HIGHLIGHT_SPEECH_KINDS = new Set(["moderator", "announcement", "system"]);
function loadPrefs(): Prefs {
  const def: Prefs = { sfx: true, voice: false, voiceScope: "highlights" };
  try {
    const raw = localStorage.getItem(PREF_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      return {
        ...def,
        ...parsed,
        voiceScope: parsed?.voiceScope === "all" ? "all" : "highlights",
      };
    }
  } catch {
    /* private mode / blocked storage */
  }
  return def;
}
let prefs = loadPrefs();
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export function setAudioPrefs(p: Partial<Prefs>) {
  prefs = { ...prefs, ...p };
  try {
    localStorage.setItem(PREF_KEY, JSON.stringify(prefs));
  } catch {
    /* ignore */
  }
  if (!prefs.voice) stopSpeech();
  if (p.sfx || p.voice) unlockAudio();
  emit();
}
export function useAudioPrefs(): Prefs {
  return useSyncExternalStore(subscribe, () => prefs);
}

/* ─────────────── TTS configuration (synced with backend God bridge) ─────────────── */
export type TtsMode = "browser" | "openai_compatible" | "custom_clone";

export interface TtsConfig {
  mode: TtsMode;
  base_url: string;
  api_key_ref: string;
  model: string;
  moderator_voice: string;
  default_voice: string;
  seat_voices: Record<string, string>;
  speed: number;
  timeout_sec: number;
}

export const DEFAULT_TTS_CONFIG: TtsConfig = {
  mode: "browser",
  base_url: "",
  api_key_ref: "",
  model: "tts-1",
  moderator_voice: "zh-narrator",
  default_voice: "alloy",
  seat_voices: {},
  speed: 1.0,
  timeout_sec: 20.0,
};

function normalizeTtsConfig(raw?: Partial<TtsConfig> | null): TtsConfig {
  const mode: TtsMode =
    raw?.mode === "openai_compatible" || raw?.mode === "custom_clone" || raw?.mode === "browser"
      ? raw.mode
      : DEFAULT_TTS_CONFIG.mode;
  const speedNum = typeof raw?.speed === "number" && Number.isFinite(raw.speed) ? raw.speed : DEFAULT_TTS_CONFIG.speed;
  const timeoutNum =
    typeof raw?.timeout_sec === "number" && Number.isFinite(raw.timeout_sec) ? raw.timeout_sec : DEFAULT_TTS_CONFIG.timeout_sec;
  const seatVoices: Record<string, string> = {};
  if (raw?.seat_voices && typeof raw.seat_voices === "object") {
    for (const [k, v] of Object.entries(raw.seat_voices)) {
      if (typeof v === "string" && v.trim()) seatVoices[k] = v.trim();
    }
  }
  return {
    mode,
    base_url: typeof raw?.base_url === "string" ? raw.base_url.trim() : "",
    api_key_ref: typeof raw?.api_key_ref === "string" ? raw.api_key_ref.trim() : "",
    model: typeof raw?.model === "string" && raw.model.trim() ? raw.model.trim() : DEFAULT_TTS_CONFIG.model,
    moderator_voice:
      typeof raw?.moderator_voice === "string" && raw.moderator_voice.trim()
        ? raw.moderator_voice.trim()
        : DEFAULT_TTS_CONFIG.moderator_voice,
    default_voice:
      typeof raw?.default_voice === "string" && raw.default_voice.trim()
        ? raw.default_voice.trim()
        : DEFAULT_TTS_CONFIG.default_voice,
    seat_voices: seatVoices,
    speed: Math.min(2.0, Math.max(0.5, speedNum)),
    timeout_sec: Math.min(120, Math.max(3, timeoutNum)),
  };
}

let ttsConfig: TtsConfig = { ...DEFAULT_TTS_CONFIG };
let customBackendOverride = false;

// Circuit breaker for remote TTS: after consecutive failures, temporarily bypass remote fetches
// and go straight to browser speech instead of stalling every line for the full HTTP timeout.
const REMOTE_TTS_FAIL_THRESHOLD = 2;
const REMOTE_TTS_BASE_COOLDOWN_MS = 60_000;
const REMOTE_TTS_MAX_COOLDOWN_MS = 300_000;
let remoteConsecutiveFailures = 0;
let remoteBypassUntil = 0;

export function resetRemoteTtsCircuit() {
  remoteConsecutiveFailures = 0;
  remoteBypassUntil = 0;
}

function isRemoteTtsEnabled(cfg: TtsConfig): boolean {
  return (cfg.mode === "openai_compatible" || cfg.mode === "custom_clone") && cfg.base_url.trim().length > 0;
}

function applyTtsBackend(cfg: TtsConfig) {
  if (customBackendOverride) return;
  backend = isRemoteTtsEnabled(cfg) ? remoteSpeechWithFallback : browserSpeech;
}

export function getTtsConfig(): TtsConfig {
  return ttsConfig;
}

export function useTtsConfig(): TtsConfig {
  return useSyncExternalStore(subscribe, () => ttsConfig);
}

/** Loads persisted TTS settings from the backend God bridge (silently ignores offline/unauth errors). */
export async function syncTtsConfig(): Promise<TtsConfig> {
  try {
    const res = await api.god<{ config?: Partial<TtsConfig> }>("GET", "/api/v1/god/tts/config");
    if (res?.config) {
      const prev = ttsConfig;
      ttsConfig = normalizeTtsConfig(res.config);
      if (
        prev.mode !== ttsConfig.mode ||
        prev.base_url !== ttsConfig.base_url ||
        prev.api_key_ref !== ttsConfig.api_key_ref
      ) {
        resetRemoteTtsCircuit();
      }
      applyTtsBackend(ttsConfig);
      emit();
    }
  } catch {
    /* offline, seat view without god token, or backend unavailable: stay on current backend */
  }
  return ttsConfig;
}

/** Persists TTS settings to the backend God bridge and immediately updates the active speech backend. */
export async function saveTtsConfig(cfg: TtsConfig): Promise<TtsConfig> {
  const payload = normalizeTtsConfig(cfg);
  const res = await api.god<{ config?: Partial<TtsConfig> }>("PUT", "/api/v1/god/tts/config", payload);
  ttsConfig = normalizeTtsConfig(res?.config ?? payload);
  customBackendOverride = false;
  resetRemoteTtsCircuit();
  applyTtsBackend(ttsConfig);
  emit();
  return ttsConfig;
}

/* ─────────────── AudioContext (unlocked on the first user gesture) ─────────────── */
let ctx: AudioContext | null = null;
let master: GainNode | null = null;
let noiseBuf: AudioBuffer | null = null;

function unlockAudio() {
  try {
    if (!ctx) {
      const AC: typeof AudioContext | undefined = (window as any).AudioContext ?? (window as any).webkitAudioContext;
      if (!AC) return;
      ctx = new AC();
      master = ctx.createGain();
      master.gain.value = 0.55;
      master.connect(ctx.destination);
      noiseBuf = ctx.createBuffer(1, ctx.sampleRate, ctx.sampleRate);
      const d = noiseBuf.getChannelData(0);
      for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    }
    if (ctx.state === "suspended") void ctx.resume();
  } catch {
    /* audio unavailable */
  }
}

let armed = false;
/** call once from a page that plays sounds: the context is created on the first click / key */
export function armAudio() {
  if (armed) return;
  armed = true;
  const go = () => {
    unlockAudio();
    window.removeEventListener("pointerdown", go);
    window.removeEventListener("keydown", go);
  };
  window.addEventListener("pointerdown", go);
  window.addEventListener("keydown", go);
  if ("speechSynthesis" in window) {
    window.speechSynthesis.getVoices();
    window.speechSynthesis.addEventListener?.("voiceschanged", () => (voices = null));
  }
  void syncTtsConfig();
}

function env(g: GainNode, t: number, peak: number, attack: number, release: number) {
  g.gain.setValueAtTime(0.0001, t);
  g.gain.exponentialRampToValueAtTime(peak, t + attack);
  g.gain.exponentialRampToValueAtTime(0.0001, t + attack + release);
}

function tone(freq: number, opts: { at?: number; type?: OscillatorType; dur?: number; peak?: number; attack?: number; to?: number; filter?: number }) {
  if (!ctx || !master) return;
  const t = ctx.currentTime + (opts.at ?? 0);
  const dur = opts.dur ?? 0.2;
  const o = ctx.createOscillator();
  o.type = opts.type ?? "sine";
  o.frequency.setValueAtTime(freq, t);
  if (opts.to) o.frequency.exponentialRampToValueAtTime(opts.to, t + dur);
  const g = ctx.createGain();
  env(g, t, opts.peak ?? 0.2, opts.attack ?? 0.008, dur);
  let node: AudioNode = o;
  if (opts.filter) {
    const f = ctx.createBiquadFilter();
    f.type = "lowpass";
    f.frequency.value = opts.filter;
    o.connect(f);
    node = f;
  }
  node.connect(g).connect(master);
  o.start(t);
  o.stop(t + dur + (opts.attack ?? 0.008) + 0.05);
}

function noise(opts: { at?: number; dur?: number; peak?: number; type?: BiquadFilterType; freq?: number; to?: number; q?: number; attack?: number }) {
  if (!ctx || !master || !noiseBuf) return;
  const t = ctx.currentTime + (opts.at ?? 0);
  const dur = opts.dur ?? 0.1;
  const src = ctx.createBufferSource();
  src.buffer = noiseBuf;
  const f = ctx.createBiquadFilter();
  f.type = opts.type ?? "bandpass";
  f.frequency.setValueAtTime(opts.freq ?? 1000, t);
  if (opts.to) f.frequency.exponentialRampToValueAtTime(opts.to, t + dur);
  f.Q.value = opts.q ?? 1;
  const g = ctx.createGain();
  env(g, t, opts.peak ?? 0.2, opts.attack ?? 0.004, dur);
  src.connect(f).connect(g).connect(master);
  src.start(t, Math.random() * 0.5);
  src.stop(t + dur + 0.1);
}

const SOUNDS: Record<SfxName, () => void> = {
  step: () => {
    for (const at of [0, 0.16]) {
      noise({ at, dur: 0.05, peak: 0.22, type: "lowpass", freq: 900 });
      tone(140, { at, dur: 0.06, peak: 0.12, to: 90 });
    }
  },
  powerDown: () => {
    tone(220, { dur: 1.0, type: "sawtooth", peak: 0.12, to: 38, filter: 700, attack: 0.02 });
    tone(62, { dur: 1.1, peak: 0.18, to: 40, attack: 0.05 });
  },
  klaxon: () => {
    for (let i = 0; i < 3; i++) {
      tone(430, { at: i * 0.32, dur: 0.22, type: "square", peak: 0.06, to: 620, filter: 1800, attack: 0.02 });
    }
  },
  slash: () => {
    noise({ dur: 0.14, peak: 0.25, type: "highpass", freq: 2600, to: 6000 });
    tone(1900, { dur: 0.12, type: "triangle", peak: 0.08, to: 700 });
    tone(95, { at: 0.08, dur: 0.32, peak: 0.3, to: 42 });
  },
  siren: () => {
    tone(880, { dur: 0.18, peak: 0.12, type: "triangle" });
    tone(1175, { at: 0.18, dur: 0.3, peak: 0.12, type: "triangle" });
    tone(560, { at: 0.42, dur: 0.55, type: "sawtooth", peak: 0.05, to: 980, filter: 1600, attack: 0.04 });
    tone(980, { at: 0.97, dur: 0.5, type: "sawtooth", peak: 0.05, to: 560, filter: 1600, attack: 0.02 });
  },
  stamp: () => {
    noise({ dur: 0.035, peak: 0.18, type: "bandpass", freq: 2200, q: 0.8 });
    tone(320, { dur: 0.05, peak: 0.08, to: 180 });
  },
  whoosh: () => {
    noise({ dur: 0.9, peak: 0.2, type: "bandpass", freq: 260, to: 3200, q: 1.4, attack: 0.25 });
    tone(70, { dur: 0.8, peak: 0.1, to: 45, attack: 0.2 });
  },
  chord: () => {
    [523.25, 659.25, 783.99, 1046.5].forEach((f, i) => tone(f, { at: i * 0.07, dur: 1.6, peak: 0.07, type: i % 2 ? "sine" : "triangle", attack: 0.02 }));
  },
};

const lastPlayed: Partial<Record<SfxName, number>> = {};
export function playSfx(name: SfxName) {
  if (!prefs.sfx) return;
  unlockAudio();
  if (!ctx || ctx.state !== "running") return;
  const now = performance.now();
  if (now - (lastPlayed[name] ?? 0) < 90) return; // a burst of the same event plays once
  lastPlayed[name] = now;
  try {
    SOUNDS[name]();
  } catch {
    /* ignore */
  }
}

/* ─────────────── ordered speech queue ─────────────── */
export interface SpeakLine {
  seatId: string;
  text: string;
  /** free-form tag from the game, e.g. "moderator" / "speech" / "last_words" / "comment" */
  kind: string;
  /** optional human-readable seat label for remote TTS voice lookup */
  seatName?: string;
  /** optional explicit voice id override */
  voiceId?: string;
}
/** Reads one line aloud and resolves when it is done (or aborted). */
export type SpeechBackend = (line: SpeakLine, signal: AbortSignal) => Promise<void>;

let backend: SpeechBackend = browserSpeech;
export function setSpeechBackend(b: SpeechBackend) {
  customBackendOverride = true;
  backend = b;
}

const queue: SpeakLine[] = [];
let speaking: SpeakLine | null = null;
let abort: AbortController | null = null;

export function speakLine(line: SpeakLine, opts?: { force?: boolean }) {
  if (!line.text.trim()) return;
  if (!opts?.force) {
    if (!prefs.voice) return;
    if (prefs.voiceScope === "highlights" && !HIGHLIGHT_SPEECH_KINDS.has(line.kind)) return;
  }
  if (opts?.force) {
    resetRemoteTtsCircuit();
    unlockAudio();
    stopSpeech();
  }
  queue.push(line);
  if (queue.length > 12) queue.splice(0, queue.length - 12); // never fall minutes behind
  void pump();
}

async function pump() {
  if (speaking) return;
  const next = queue.shift();
  if (!next) return;
  speaking = next;
  abort = new AbortController();
  emit();
  try {
    await backend(next, abort.signal);
  } catch {
    /* a failed line never blocks the queue */
  }
  speaking = null;
  abort = null;
  emit();
  void pump();
}

export function stopSpeech() {
  queue.length = 0;
  abort?.abort();
  try {
    window.speechSynthesis?.cancel();
  } catch {
    /* ignore */
  }
}

/** seat currently being read aloud, or null */
export function useSpeakingSeat(): string | null {
  return useSyncExternalStore(subscribe, () => speaking?.seatId ?? null);
}

/* ─────────────── remote TTS backend with automatic browser fallback ─────────────── */
async function remoteSpeechWithFallback(line: SpeakLine, signal: AbortSignal): Promise<void> {
  if (signal.aborted) return;
  if (!isRemoteTtsEnabled(ttsConfig)) {
    return browserSpeech(line, signal);
  }
  if (remoteBypassUntil > Date.now()) {
    return browserSpeech(line, signal);
  }

  const reqCtrl = new AbortController();
  const timeoutMs = Math.max(4000, Math.round((ttsConfig.timeout_sec || 20) * 1000) + 2000);
  const timer = window.setTimeout(() => reqCtrl.abort(), timeoutMs);
  const onParentAbort = () => reqCtrl.abort();
  signal.addEventListener("abort", onParentAbort, { once: true });

  try {
    const tok = await godToken();
    const res = await fetch(API_BASE + "/api/v1/god/tts/speak", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-God-Token": tok,
      },
      body: JSON.stringify({
        text: line.text.slice(0, 500),
        seat_id: line.seatId,
        seat_name: line.seatName,
        kind: line.kind,
        voice_id: line.voiceId,
      }),
      signal: reqCtrl.signal,
    });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }
    const blob = await res.blob();
    if (!blob || blob.size === 0) {
      throw new Error("Empty audio payload");
    }
    window.clearTimeout(timer);
    remoteConsecutiveFailures = 0;
    remoteBypassUntil = 0;
    if (signal.aborted) return;
    await playAudioBlob(blob, line.text.length, signal);
  } catch (err) {
    window.clearTimeout(timer);
    if (signal.aborted) return;
    remoteConsecutiveFailures += 1;
    if (remoteConsecutiveFailures >= REMOTE_TTS_FAIL_THRESHOLD) {
      const backoffFactor = Math.min(8, 2 ** (remoteConsecutiveFailures - REMOTE_TTS_FAIL_THRESHOLD));
      const cooldownMs = Math.min(REMOTE_TTS_MAX_COOLDOWN_MS, REMOTE_TTS_BASE_COOLDOWN_MS * backoffFactor);
      remoteBypassUntil = Date.now() + cooldownMs;
      console.warn(
        `[TableZero TTS] Remote TTS failed ${remoteConsecutiveFailures}x in a row; bypassing remote TTS for ${Math.round(cooldownMs / 1000)}s and using browser speech:`,
        err,
      );
    } else {
      console.warn("[TableZero TTS] Remote TTS failed, falling back to browser speech:", err);
    }
    await browserSpeech(line, signal);
  } finally {
    window.clearTimeout(timer);
    signal.removeEventListener("abort", onParentAbort);
  }
}

function playAudioBlob(blob: Blob, textLen: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    let settled = false;

    const cleanup = () => {
      window.clearTimeout(watchdog);
      signal.removeEventListener("abort", onAbort);
      audio.onended = null;
      audio.onerror = null;
      try {
        audio.pause();
        audio.src = "";
      } catch {
        /* ignore */
      }
      URL.revokeObjectURL(url);
    };

    const done = () => {
      if (settled) return;
      settled = true;
      cleanup();
      resolve();
    };

    const fail = (err: unknown) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(err instanceof Error ? err : new Error(String(err)));
    };

    const onAbort = () => {
      done();
    };

    // Timeout fallback if browser fails to fire onended
    const watchdog = window.setTimeout(done, 6000 + Math.max(textLen, 10) * 420);
    audio.onended = done;
    audio.onerror = () => fail(new Error("Audio element playback error"));
    signal.addEventListener("abort", onAbort, { once: true });

    if (signal.aborted) {
      done();
      return;
    }

    audio.play().catch(fail);
  });
}

/* ─────────────── default backend: browser zh-CN voices ─────────────── */
let voices: SpeechSynthesisVoice[] | null = null;
function zhVoices(): SpeechSynthesisVoice[] {
  if (voices && voices.length) return voices;
  const all = window.speechSynthesis?.getVoices() ?? [];
  const zh = all.filter((v) => /^zh[-_](CN|Hans)/i.test(v.lang) || /chinese|中文|普通话/i.test(v.name));
  // natural / online voices first
  zh.sort((a, b) => score(b) - score(a));
  voices = zh;
  return zh;
}
const score = (v: SpeechSynthesisVoice) => (/natural|online|neural/i.test(v.name) ? 2 : 0) + (/zh-CN/i.test(v.lang) ? 1 : 0);

function hash(s: string) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return h >>> 0;
}

function browserSpeech(line: SpeakLine, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const synth = window.speechSynthesis;
    if (!synth) return resolve();
    const u = new SpeechSynthesisUtterance(line.text.slice(0, 400));
    const vs = zhVoices();
    const speedScale = Math.min(1.5, Math.max(0.7, ttsConfig.speed || 1.0));
    const isModerator = line.seatId === "moderator" || line.kind === "moderator";

    if (isModerator) {
      // Calm, deeper narrator cadence clearly distinct from player seats
      if (vs.length) u.voice = vs[0];
      u.lang = u.voice?.lang ?? "zh-CN";
      u.pitch = 0.9;
      u.rate = Math.min(2.0, Math.max(0.5, 1.02 * speedScale));
    } else {
      const h = hash(line.seatId);
      if (vs.length) u.voice = vs[h % Math.min(vs.length, 4)];
      u.lang = u.voice?.lang ?? "zh-CN";
      u.pitch = 0.8 + ((h >> 3) % 9) * 0.06; // 0.80 – 1.28
      u.rate = Math.min(2.0, Math.max(0.5, (1.02 + ((h >> 7) % 5) * 0.05) * speedScale));
    }

    let done = false;
    const onAbort = () => {
      try {
        synth.cancel();
      } catch {
        /* ignore */
      }
      finish();
    };
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(watchdog);
      signal.removeEventListener("abort", onAbort);
      resolve();
    };
    // some engines never fire onend: give up after a generous estimate
    const watchdog = setTimeout(finish, 4000 + line.text.length * 320);
    u.onend = finish;
    u.onerror = finish;
    signal.addEventListener("abort", onAbort, { once: true });
    synth.speak(u);
  });
}
