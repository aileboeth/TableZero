import { useEffect, useMemo, useState } from "react";
import { errorText } from "../api/client";
import type { SeatInfo } from "../api/types";
import {
  saveTtsConfig,
  setAudioPrefs,
  speakLine,
  stopSpeech,
  syncTtsConfig,
  useAudioPrefs,
  useSpeakingSeat,
  useTtsConfig,
  type TtsConfig,
  type TtsMode,
  type VoiceScope,
} from "../ui/audio";
import { Avatar, Modal, SpeakingWave, useToast } from "../ui/kit";
import { Btn, Segmented } from "../ui/motion";
import { useVaultKeys } from "./KeysDialog";

const MODE_OPTIONS: { value: TtsMode; label: string }[] = [
  { value: "browser", label: "浏览器语音" },
  { value: "openai_compatible", label: "OpenAI 兼容" },
  { value: "custom_clone", label: "本地克隆语音" },
];

const MODE_HINT: Record<TtsMode, string> = {
  browser: "系统自带中文语音，零配置",
  openai_compatible: "OpenAI / Kokoro-FastAPI / Edge-TTS 网关等 /v1/audio/speech 接口",
  custom_clone: "IndexTTS / Qwen3-TTS / CosyVoice / GPT-SoVITS 等本地克隆服务",
};

const SCOPE_OPTIONS: { value: VoiceScope; label: string }[] = [
  { value: "highlights", label: "仅主持与关键事件" },
  { value: "all", label: "含玩家发言" },
];

const SCOPE_HINT: Record<VoiceScope, string> = {
  highlights: "推荐：只读阶段切换、重要结果与主持旁白，不读长发言与思考",
  all: "除主持旁白外，同时按序朗读玩家公开发言与感言",
};

const PREVIEW_LINE = "夜幕降临，请各位玩家做好准备。";
const seatPreviewLine = (name: string) => `我是${name}，这一局请多指教。`;

function SpeakerIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
      <path d="M15.5 8.5a5 5 0 0 1 0 7" />
      <path d="M18.8 5.8a9 9 0 0 1 0 12.4" />
    </svg>
  );
}

export function TtsDialog({
  open,
  onClose,
  seats = [],
}: {
  open: boolean;
  onClose: () => void;
  seats?: SeatInfo[];
}) {
  const saved = useTtsConfig();
  const audioPrefs = useAudioPrefs();
  const speakingSeat = useSpeakingSeat();
  const { keys } = useVaultKeys(open);
  const toast = useToast();

  const [draft, setDraft] = useState<TtsConfig>(() => ({ ...saved, seat_voices: { ...saved.seat_voices } }));
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);

  // Sync latest persisted config from backend each time the dialog opens
  useEffect(() => {
    if (!open) return;
    let alive = true;
    setDraft({ ...saved, seat_voices: { ...saved.seat_voices } });
    void syncTtsConfig().then((fresh) => {
      if (alive) setDraft({ ...fresh, seat_voices: { ...fresh.seat_voices } });
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const dirty = useMemo(() => JSON.stringify(draft) !== JSON.stringify(saved), [draft, saved]);

  const setField = <K extends keyof TtsConfig>(key: K, val: TtsConfig[K]) => {
    setDraft((cur) => ({ ...cur, [key]: val }));
  };

  const setSeatVoice = (seatId: string, voiceId: string) => {
    setDraft((cur) => {
      const next = { ...cur.seat_voices };
      if (voiceId.trim()) next[seatId] = voiceId;
      else delete next[seatId];
      return { ...cur, seat_voices: next };
    });
  };

  const persistDraft = async (silent = false) => {
    setSaving(true);
    try {
      const cleaned: TtsConfig = {
        ...draft,
        base_url: draft.base_url.trim(),
        api_key_ref: draft.api_key_ref.trim(),
        model: draft.model.trim() || "tts-1",
        moderator_voice: draft.moderator_voice.trim() || "zh-narrator",
        default_voice: draft.default_voice.trim() || "alloy",
        seat_voices: Object.fromEntries(
          Object.entries(draft.seat_voices)
            .map(([k, v]) => [k, v.trim()])
            .filter(([, v]) => Boolean(v)),
        ),
      };
      const updated = await saveTtsConfig(cleaned);
      setDraft({ ...updated, seat_voices: { ...updated.seat_voices } });
      if (!silent) toast("配音配置已保存");
      return true;
    } catch (e) {
      toast(errorText(e), "err");
      return false;
    } finally {
      setSaving(false);
    }
  };

  // Previews always play (force), even with the room's 配音 switch off. Unsaved engine settings are
  // saved first, because the server bridge synthesises from its stored config.
  const preview = async (line: Parameters<typeof speakLine>[0]) => {
    setTesting(true);
    try {
      if (dirty) {
        const ok = await persistDraft(true);
        if (!ok) return;
      }
      speakLine(line, { force: true });
    } finally {
      setTesting(false);
    }
  };
  const handlePreview = () => preview({ seatId: "moderator", text: PREVIEW_LINE, kind: "moderator" });
  const handleSeatPreview = (s: SeatInfo) =>
    preview({
      seatId: s.seat_id,
      seatName: s.display_name,
      text: seatPreviewLine(s.display_name),
      kind: "speech",
      voiceId: isRemote ? draft.seat_voices[s.seat_id]?.trim() || undefined : undefined,
    });

  const handleSave = async () => {
    const ok = await persistDraft(false);
    if (ok) onClose();
  };

  const isRemote = draft.mode !== "browser";
  const hasAnySeatVoices = Object.keys(draft.seat_voices).length > 0;

  return (
    <Modal open={open} onClose={onClose} title="配音与语音引擎设置" width={660}>
      <div className="col" style={{ gap: 16 }}>
        <p className="muted" style={{ margin: 0, fontSize: 13, lineHeight: 1.6 }}>
          为旁白与玩家发言选择语音合成引擎。若远程或本地克隆服务暂时不可用，将自动平滑回退至浏览器内置语音，保证观战播报不中断。
        </p>

        {/* Speech scope selector */}
        <div className="field">
          <label className="field-label">
            <span>播报范围</span>
            <span className="hint">{SCOPE_HINT[audioPrefs.voiceScope]}</span>
          </label>
          <Segmented
            id="tts-scope"
            value={audioPrefs.voiceScope}
            onChange={(v) => setAudioPrefs({ voiceScope: v })}
            options={SCOPE_OPTIONS}
          />
        </div>

        {/* Engine mode selector */}
        <div className="field">
          <label className="field-label">
            <span>语音合成引擎</span>
            <span className="hint">{MODE_HINT[draft.mode]}</span>
          </label>
          <Segmented id="tts-mode" value={draft.mode} onChange={(m) => setField("mode", m)} options={MODE_OPTIONS} />
        </div>

        {/* Remote / local clone settings */}
        {isRemote ? (
          <div
            className="col"
            style={{
              gap: 12,
              padding: "14px 16px",
              borderRadius: 12,
              background: "var(--bg-0)",
              border: "1px solid var(--line)",
            }}
          >
            <div className="field">
              <label className="field-label">
                <span>服务地址 (Base URL)</span>
                <span className="hint">
                  {draft.mode === "openai_compatible"
                    ? "自动请求 /v1/audio/speech"
                    : "POST JSON { text, voice_id, seat_id, kind, speed }"}
                </span>
              </label>
              <input
                className="input mono"
                value={draft.base_url}
                onChange={(e) => setField("base_url", e.target.value)}
                placeholder={
                  draft.mode === "openai_compatible"
                    ? "http://127.0.0.1:8880/v1 或 https://api.openai.com/v1"
                    : "http://127.0.0.1:9880/tts"
                }
              />
            </div>

            <div className="row wrap" style={{ gap: 10 }}>
              <div className="field grow" style={{ minWidth: 200 }}>
                <label>密钥引用（可选）</label>
                <select
                  className="select"
                  value={draft.api_key_ref}
                  onChange={(e) => setField("api_key_ref", e.target.value)}
                >
                  <option value="">无需密钥 / 本地直连</option>
                  {keys.map((k) => (
                    <option key={k.key_ref} value={k.key_ref}>
                      {k.key_ref} ({k.masked})
                    </option>
                  ))}
                  {draft.api_key_ref && !keys.some((k) => k.key_ref === draft.api_key_ref) && (
                    <option value={draft.api_key_ref}>{draft.api_key_ref}</option>
                  )}
                </select>
              </div>

              {draft.mode === "openai_compatible" && (
                <div className="field" style={{ width: 170 }}>
                  <label>TTS 模型</label>
                  <input
                    className="input mono"
                    value={draft.model}
                    onChange={(e) => setField("model", e.target.value)}
                    placeholder="tts-1"
                  />
                </div>
              )}

              <div className="field" style={{ width: 112 }}>
                <label>超时（秒）</label>
                <input
                  className="input mono num"
                  type="number"
                  min={3}
                  max={120}
                  step={1}
                  value={Number.isFinite(draft.timeout_sec) ? draft.timeout_sec : ""}
                  onChange={(e) => setField("timeout_sec", e.target.value === "" ? NaN : Number(e.target.value))}
                  onBlur={() =>
                    setField(
                      "timeout_sec",
                      Number.isFinite(draft.timeout_sec) ? Math.min(120, Math.max(3, draft.timeout_sec)) : 20,
                    )
                  }
                />
              </div>
            </div>

            <div className="row wrap" style={{ gap: 10 }}>
              <div className="field grow" style={{ minWidth: 200 }}>
                <label>主持人 / 旁白音色 ID</label>
                <input
                  className="input mono"
                  value={draft.moderator_voice}
                  onChange={(e) => setField("moderator_voice", e.target.value)}
                  placeholder="zh-narrator"
                />
              </div>
              <div className="field grow" style={{ minWidth: 200 }}>
                <label>默认玩家音色 ID</label>
                <input
                  className="input mono"
                  value={draft.default_voice}
                  onChange={(e) => setField("default_voice", e.target.value)}
                  placeholder="alloy"
                />
              </div>
            </div>
          </div>
        ) : (
          <div
            style={{
              padding: "12px 14px",
              borderRadius: 12,
              background: "var(--bg-0)",
              border: "1px solid var(--line)",
              fontSize: 12.5,
              color: "var(--tx-1)",
              lineHeight: 1.6,
            }}
          >
            当前使用系统浏览器内置中文语音：旁白自动采用低沉稳重音调（pitch 0.90），各座位按席位自动分配差异化声线。如需定制克隆音色，请切换上方引擎。
          </div>
        )}

        {/* Speed slider */}
        <div
          className="col"
          style={{
            gap: 8,
            padding: "12px 14px",
            borderRadius: 12,
            background: "var(--surface)",
            border: "1px solid var(--line)",
          }}
        >
          <div className="row between">
            <span className="field-label" style={{ margin: 0 }}>
              <span>播报语速</span>
              <span className="hint">0.7x – 1.5x</span>
            </span>
            <span className="mono num" style={{ fontSize: 13, fontWeight: 600, color: "var(--accent-deep)" }}>
              {draft.speed.toFixed(2)}x
            </span>
          </div>
          <input
            type="range"
            className="range"
            min={0.7}
            max={1.5}
            step={0.05}
            value={draft.speed}
            onChange={(e) => setField("speed", Number(e.target.value))}
          />
          <div className="row between muted mono" style={{ fontSize: 10.5 }}>
            <span>0.7x 舒缓</span>
            <span>1.0x 标准</span>
            <span>1.5x 紧凑</span>
          </div>
        </div>

        {/* Per-seat voice mapping table */}
        {seats.length > 0 && (
          <div className="col" style={{ gap: 8 }}>
            <div className="row between">
              <span className="field-label">
                <span>各座位专属音色 ID</span>
                <span className="hint">
                  {isRemote ? "留空则使用默认玩家音色 · 右侧可逐座试听" : "音色 ID 在远程 / 本地克隆语音下生效 · 右侧可试听当前声线"}
                </span>
              </span>
              {hasAnySeatVoices && (
                <Btn size="xs" variant="ghost" onClick={() => setField("seat_voices", {})}>
                  清空映射
                </Btn>
              )}
            </div>
            <div
              style={{
                borderRadius: 12,
                border: "1px solid var(--line)",
                background: "var(--surface)",
                overflow: "hidden",
              }}
            >
              {seats.map((s, idx) => (
                <div
                  key={s.seat_id}
                  className="row"
                  style={{
                    gap: 10,
                    padding: "8px 12px",
                    borderTop: idx > 0 ? "1px solid var(--line)" : undefined,
                  }}
                >
                  <Avatar name={s.display_name} color={s.avatar_color} size="sm" />
                  <div className="col" style={{ gap: 0, width: 168, flex: "none", minWidth: 0 }}>
                    <b className="ellipsis" style={{ fontSize: 12.5 }}>
                      {s.display_name}
                    </b>
                    <span className="muted ellipsis mono" style={{ fontSize: 10.5 }}>
                      {s.model_label || s.seat_id}
                    </span>
                  </div>
                  <input
                    className="input mono"
                    style={{ height: 32, padding: "4px 10px", fontSize: 12, opacity: isRemote ? 1 : 0.55 }}
                    value={draft.seat_voices[s.seat_id] ?? ""}
                    onChange={(e) => setSeatVoice(s.seat_id, e.target.value)}
                    disabled={!isRemote}
                    placeholder={isRemote ? `默认（${draft.default_voice || "alloy"}）` : "浏览器语音按席位自动分配"}
                  />
                  <Btn
                    size="xs"
                    variant="ghost"
                    disabled={saving || testing}
                    onClick={() => void handleSeatPreview(s)}
                    title={`试听 ${s.display_name} 的声音`}
                    aria-label={`试听 ${s.display_name} 的声音`}
                    style={{ flex: "none", width: 30, padding: 0 }}
                  >
                    {speakingSeat === s.seat_id ? <SpeakingWave color={s.avatar_color} /> : <SpeakerIcon />}
                  </Btn>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Footer actions */}
        <div
          className="row between wrap"
          style={{ gap: 10, paddingTop: 10, borderTop: "1px solid var(--line)" }}
        >
          <div className="row" style={{ gap: 8 }}>
            <Btn size="sm" disabled={saving || testing} onClick={() => void handlePreview()}>
              {speakingSeat === "moderator" ? <SpeakingWave color="var(--accent)" /> : <SpeakerIcon />}
              试听主持人语音
            </Btn>
            {speakingSeat && (
              <Btn size="sm" variant="ghost" onClick={stopSpeech}>
                停止
              </Btn>
            )}
          </div>
          <div className="row" style={{ gap: 8 }}>
            <Btn size="sm" variant="ghost" onClick={onClose}>
              取消
            </Btn>
            <Btn size="sm" variant="primary" disabled={saving} onClick={() => void handleSave()}>
              {saving ? "保存中…" : "保存设置"}
            </Btn>
          </div>
        </div>
      </div>
    </Modal>
  );
}
