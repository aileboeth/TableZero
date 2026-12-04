// Procedural sound effects (pure Web Audio, no asset files) + an ordered speech queue.
// Generic on purpose: sound names describe the sound, never a game concept. Games decide
// which sound fits which of their events (StagePlugin.eventCue, or their own stage code).
import { useSyncExternalStore } from "react";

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
type Prefs = { sfx: boolean; voice: boolean };
const PREF_KEY = "tz.audio.v1";
function loadPrefs(): Prefs {
  const def: Prefs = { sfx: true, voice: false };
  try {
    const raw = localStorage.getItem(PREF_KEY);
    if (raw) return { ...def, ...JSON.parse(raw) };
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
  /** free-form tag from the game, e.g. "speech" / "last_words" / "comment" */
  kind: string;
}
/** Reads one line aloud and resolves when it is done (or aborted). */
export type SpeechBackend = (line: SpeakLine, signal: AbortSignal) => Promise<void>;

/*
 * Swap in a remote TTS later in a few lines, e.g.:
 *   setSpeechBackend(async (line, signal) => {
 *     const r = await fetch("/api/v1/tts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(line), signal });
 *     const a = new Audio(URL.createObjectURL(await r.blob()));
 *     signal.addEventListener("abort", () => a.pause());
 *     await a.play();
 *     await new Promise((res) => (a.onended = res));
 *   });
 */
let backend: SpeechBackend = browserSpeech;
export function setSpeechBackend(b: SpeechBackend) {
  backend = b;
}

const queue: SpeakLine[] = [];
let speaking: SpeakLine | null = null;
let abort: AbortController | null = null;

export function speakLine(line: SpeakLine) {
  if (!prefs.voice || !line.text.trim()) return;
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

/* default backend: the browser's own zh-CN voices, a distinct pitch/rate per seat */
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
    const synth = window.speechSynthesis;
    if (!synth) return resolve();
    const u = new SpeechSynthesisUtterance(line.text.slice(0, 400));
    const vs = zhVoices();
    const h = hash(line.seatId);
    if (vs.length) u.voice = vs[h % Math.min(vs.length, 4)];
    u.lang = u.voice?.lang ?? "zh-CN";
    u.pitch = 0.8 + ((h >> 3) % 9) * 0.06; // 0.80 – 1.28
    u.rate = 1.02 + ((h >> 7) % 5) * 0.05; // 1.02 – 1.22
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(guard);
      resolve();
    };
    // some engines never fire onend: give up after a generous estimate
    const guard = setTimeout(finish, 4000 + line.text.length * 320);
    u.onend = finish;
    u.onerror = finish;
    signal.addEventListener("abort", () => {
      synth.cancel();
      finish();
    });
    synth.speak(u);
  });
}
