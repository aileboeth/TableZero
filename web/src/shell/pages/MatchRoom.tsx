import { AnimatePresence, motion } from "motion/react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, errorText, godToken } from "../api/client";
import { useManifest } from "../api/hooks";
import { useMatchFeed } from "../api/matchFeed";
import { humanizeDeep, seatNamesFrom } from "../api/seatText";
import type { AdapterType, DomainEvent, MentalModel, Presence, SeatInfo, Thought, ViewProjection } from "../api/types";
import { ADAPTERS, STATUS } from "../constants";
import { CostStrip, Danmaku, ObservePane } from "../panels/Feeds";
import { GodConsole, GodQuickBar } from "../panels/GodConsole";
import { KeysButton, useVaultKeys } from "../panels/KeysDialog";
import { brandMeta, useModelPresets } from "../api/modelPresets";
import { PromptsDialog } from "../panels/PromptsDialog";
import { SeatMenu, SeatRail } from "../panels/SeatRail";
import { Timeline } from "../panels/Timeline";
import { TtsDialog } from "../panels/TtsDialog";
import { go, rememberSeatTokens, seatTokenFor } from "../router";
import { GenericStage } from "../stage/GenericStage";
import { getStage } from "../stage/registry";
import { ApiModelFields, rememberApiEndpoint, type ApiModelFieldsValue } from "../ui/ApiModelFields";
import { BottomSheet, SHEET_PEEK } from "../ui/BottomSheet";
import {
  armAudio,
  playSfx,
  setAudioPrefs,
  speakLine,
  stopSpeech,
  syncTtsConfig,
  useAudioPrefs,
  useTtsConfig,
} from "../ui/audio";
import { Avatar, CopyBlock, Modal, fmtDuration, useMediaQuery, useNow, useToast } from "../ui/kit";
import { Btn, Chip, Odometer, Toggle, spring } from "../ui/motion";

function SidebarIcon({ open }: { open: boolean }) {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <line x1="15" y1="4" x2="15" y2="20" />
      {open && <rect x="15.5" y="4.5" width="5" height="15" fill="currentColor" opacity="0.2" stroke="none" />}
    </svg>
  );
}

function VoiceConfigIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z" />
      <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
      <line x1="12" y1="19" x2="12" y2="22" />
    </svg>
  );
}

const GOD_ONLY_EVENT_TYPES = new Set([
  "core.thought_recorded",
  "core.mental_model_updated",
  "core.seat_adapter_swapped",
]);

function canViewerSeeEvent(e: DomainEvent, viewer: string): boolean {
  if (viewer === "god") return true;
  if (GOD_ONLY_EVENT_TYPES.has(e.event_type)) return false;
  const scope = e.visibility?.scope;
  if (scope === "god_only") return false;
  if (scope === "public") return true;
  if (scope === "seats") {
    return Array.isArray(e.visibility?.seat_ids) && e.visibility.seat_ids.includes(viewer);
  }
  return false;
}

export function MatchRoom({ matchId }: { matchId: string }) {
  const [tok, setTok] = useState<string | null>(null);
  const [authErr, setAuthErr] = useState<string | null>(null);
  useEffect(() => {
    godToken().then(setTok).catch((e) => setAuthErr(errorText(e)));
  }, []);
  const { state: feed } = useMatchFeed(matchId, "god", tok);
  const match = feed.match;
  const manifest = useManifest(match?.game_id);
  const plugin = getStage(match?.game_id);
  const toast = useToast();

  const [viewer, setViewer] = useState<string>("god");
  const [reveal, setReveal] = useState(true);
  const [focus, setFocus] = useState<string | null>(null);
  const [replaySeq, setReplaySeq] = useState<number | null>(null);
  const [sheet, setSheet] = useState(0);
  const wide = useMediaQuery("(min-width: 1500px)");
  const [danmaku, setDanmaku] = useState(true);
  const [observeOpen, setObserveOpen] = useState(true);
  const [ttsOpen, setTtsOpen] = useState(false);
  const [menu, setMenu] = useState<{ seat: SeatInfo; rect: DOMRect } | null>(null);
  const [prompts, setPrompts] = useState(false);
  const [handoff, setHandoff] = useState<SeatInfo | null>(null);
  const [nudgeCmd, setNudgeCmd] = useState<string | null>(null);
  const [outcomeOpen, setOutcomeOpen] = useState(true);
  // only celebrate a finish that happens while we watch (not when opening an old match)
  const [sawLive, setSawLive] = useState(false);
  const liveNow = feed.match && !["finished", "aborted"].includes(feed.match.status);
  useEffect(() => {
    if (liveNow) setSawLive(true);
  }, [liveNow]);
  // the win card is a toast-like celebration: fold it away so the board's own ending shows
  const finishedLive = sawLive && !liveNow && !!feed.match?.outcome;
  useEffect(() => {
    if (!finishedLive) return;
    const t = setTimeout(() => setOutcomeOpen(false), 7000);
    return () => clearTimeout(t);
  }, [finishedLive]);

  // ── sound & voice: only for events that arrive while we watch live ──
  const audio = useAudioPrefs();
  const ttsConfig = useTtsConfig();
  useEffect(() => {
    armAudio();
    void syncTtsConfig();
    return () => stopSpeech();
  }, []);
  const cueSeq = useRef<number | null>(null);
  useEffect(() => {
    const last = feed.events.length ? feed.events[feed.events.length - 1].event_seq : 0;
    // the first snapshot (catch-up history) never plays anything
    if (cueSeq.current == null) {
      if (feed.conn === "live") cueSeq.current = last;
      return;
    }
    const from = cueSeq.current;
    cueSeq.current = Math.max(from, last);
    if (replaySeq != null || !plugin?.eventCue || last <= from) return;
    const seatList = feed.match?.seats ?? [];
    for (const e of feed.events) {
      if (e.event_seq <= from) continue;
      if (!canViewerSeeEvent(e, viewer)) continue;
      const cue = plugin.eventCue(e);
      if (cue?.sfx) playSfx(cue.sfx);
      if (cue?.line) {
        const seat = seatList.find((s) => s.seat_id === cue.line!.seatId);
        speakLine({ ...cue.line, seatName: cue.line.seatName ?? seat?.display_name });
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [feed.events, feed.conn, viewer]);

  // ── derived view (live god / seat fog / replay) ──
  const [altView, setAltView] = useState<ViewProjection | null>(null);
  useEffect(() => {
    if (viewer === "god" && replaySeq == null) {
      setAltView(null);
      return;
    }
    let alive = true;
    const t = setTimeout(async () => {
      try {
        const r =
          replaySeq != null
            ? await api.god<{ view: ViewProjection }>(
                "GET",
                `/api/v1/matches/${matchId}/replay/snapshot?event_seq=${replaySeq}&viewer=${encodeURIComponent(viewer)}`,
              )
            : await api.god<{ view: ViewProjection }>(
                "GET",
                `/api/v1/matches/${matchId}/god/views/${encodeURIComponent(viewer)}`,
              );
        if (alive) setAltView(humanizeDeep(r.view, seatNamesFrom(feed.match?.seats)));
      } catch (e) {
        if (alive) toast(errorText(e), "err");
      }
    }, replaySeq != null ? 120 : 60);
    return () => {
      alive = false;
      clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewer, replaySeq, viewer === "god" ? 0 : feed.lastSeq, matchId]);

  const matchedAlt = altView && (viewer === "god" ? altView.viewer === "god" : altView.viewer === viewer) ? altView : null;
  const view = viewer === "god" && replaySeq == null ? feed.view : matchedAlt ?? (viewer === "god" ? feed.view : null);

  // A stage with its own theater (live drafts, speeches, ledgers) needs the width more than the
  // record pane does: below 1600px start with the pane folded, until the user picks for themselves.
  const theaterStage = !!plugin?.muteDanmaku?.(view);
  const roomy = useMediaQuery("(min-width: 1600px)");
  const observeTouched = useRef(false);
  useEffect(() => {
    if (!observeTouched.current && view) setObserveOpen(roomy || !theaterStage);
  }, [roomy, theaterStage, !!view]); // eslint-disable-line react-hooks/exhaustive-deps
  const midHeader = useMediaQuery("(max-width: 1439px)");

  const events: DomainEvent[] = useMemo(
    () => (replaySeq == null ? feed.events : feed.events.filter((e) => e.event_seq <= replaySeq)),
    [feed.events, replaySeq],
  );
  const visibleEvents: DomainEvent[] = useMemo(() => {
    if (viewer === "god") return events;
    return events
      .filter((e) => canViewerSeeEvent(e, viewer))
      .map((e) =>
        e.hidden_phase && e.visibility?.scope === "public"
          ? { ...e, phase_id: "hidden_phase" }
          : e,
      );
  }, [events, viewer]);
  const thoughts: Thought[] = useMemo(
    () => (replaySeq == null ? feed.thoughts : feed.thoughts.filter((t) => t.event_seq <= replaySeq)),
    [feed.thoughts, replaySeq],
  );
  const mentalModels: Record<string, MentalModel> = useMemo(() => {
    if (replaySeq == null) return feed.mentalModels;
    const m: Record<string, MentalModel> = {};
    for (const e of events) {
      if (e.event_type === "core.mental_model_updated" && e.payload?.seat_id) m[e.payload.seat_id] = e.payload.mental_model;
    }
    return m;
  }, [replaySeq, events, feed.mentalModels]);
  const hideHiddenActivity =
    viewer !== "god" && feed.match?.current_phase?.policy?.pending_visibility === "hidden";
  const visiblePresences: Record<string, Presence> = useMemo(() => {
    if (!hideHiddenActivity) return feed.presences;
    const out: Record<string, Presence> = {};
    for (const [sid, pr] of Object.entries(feed.presences)) {
      if (sid === viewer) {
        out[sid] = pr;
      } else {
        const maskedState =
          pr.state === "thinking" || pr.state === "waiting_action" || pr.state === "submitted"
            ? "ready"
            : pr.state;
        out[sid] = {
          ...pr,
          state: maskedState,
          thinking_since_ms: null,
          stream_stage: undefined,
          stream_chars: undefined,
          estimated_tps: undefined,
        };
      }
    }
    return out;
  }, [feed.presences, hideHiddenActivity, viewer]);

  if (authErr) return <Center>拿不到上帝令牌：{authErr}（上帝视角只允许本机 127.0.0.1 访问）</Center>;
  if (feed.conn === "auth_failed") return <Center>上帝令牌已失效或无权访问，请刷新页面重新获取本机令牌。</Center>;
  if (feed.conn === "not_found") return <Center>找不到对局 <span className="mono">{matchId}</span>，可能尚未创建或已被移除。</Center>;
  if (!match) return <Center>{feed.conn === "reconnecting" ? "连接中断，正在重连…" : "正在接入对局…"}</Center>;

  const seats = match.seats;
  const Stage = plugin?.Stage ?? GenericStage;
  const st = STATUS[match.status];
  const alive = seats.filter((s) => !plugin?.seatOut?.(feed.view, s.seat_id)).map((s) => s.seat_id);
  const over = match.status === "finished" || match.status === "aborted";
  const godView = viewer === "god";
  const stageShowsTheater = theaterStage;
  const remoteTtsActive = ttsConfig.mode !== "browser" && Boolean(ttsConfig.base_url.trim());

  // view toggles first, then sound; a theater stage shows thoughts itself, so no danmaku switch there
  const viewItems: ViewAudioItem[] = [
    ...(godView
      ? [{ key: "reveal", label: "身份", title: "在舞台上显示真实身份信息", checked: reveal, onChange: setReveal }]
      : []),
    ...(!stageShowsTheater
      ? [{ key: "danmaku", label: "弹幕", title: "在舞台上方漂浮内心 OS 弹幕", checked: danmaku, onChange: setDanmaku }]
      : []),
  ];
  const viewAudioSplit = viewItems.length;
  const viewAudioItems: ViewAudioItem[] = [
    ...viewItems,
    {
      key: "sfx",
      label: "音效",
      title: "程序合成提示音效，首次点击页面后激活",
      checked: audio.sfx,
      onChange: (v: boolean) => setAudioPrefs({ sfx: v }),
    },
    {
      key: "voice",
      label: "配音",
      title: "按顺序朗读旁白与玩家发言（支持浏览器及克隆 TTS）",
      checked: audio.voice,
      onChange: (v: boolean) => setAudioPrefs({ voice: v }),
    },
  ];

  const roomGridClass = [
    "room-grid",
    !observeOpen ? "observe-collapsed" : stageShowsTheater ? "observe-compact" : "",
  ]
    .filter(Boolean)
    .join(" ");

  const seatActions = (s: SeatInfo) => [
    { label: "以 TA 的迷雾视角观看", onClick: () => setViewer(s.seat_id) },
    {
      label: "催促",
      disabled: over,
      onClick: () =>
        api
          .god<any>("POST", `/api/v1/matches/${matchId}/god/seats/${s.seat_id}/nudge`)
          .then((r) => (r?.nudge_command ? setNudgeCmd(r.nudge_command) : toast("已催促")))
          .catch((e) => toast(errorText(e), "err")),
    },
    {
      label: "跳过（执行默认动作）",
      disabled: over,
      onClick: () =>
        api
          .god("POST", `/api/v1/matches/${matchId}/god/seats/${s.seat_id}/skip`, { fallback_mode: "plugin_default" })
          .then(() => toast("已跳过"))
          .catch((e) => toast(errorText(e), "err")),
    },
    { label: "热切换控制器", disabled: over, onClick: () => setHandoff(s) },
    { label: "进场指令 / 重签令牌", onClick: () => setPrompts(true) },
    ...(s.adapter_type === "human_web"
      ? [
          {
            label: "打开真人席位",
            onClick: () => {
              const t = seatTokenFor(matchId, s.seat_id);
              if (t) go({ name: "seat", matchId, seatId: s.seat_id, token: t });
              else setPrompts(true);
            },
          },
        ]
      : []),
  ];

  return (
    <div style={{ height: "100%", display: "grid", gridTemplateRows: "auto 1fr", paddingBottom: SHEET_PEEK + 4 }}>
      {/* ── top bar: Navigation/Title | Controls | View/Audio ── */}
      <header className="room-header">
        {/* Group 1: Navigation & Title */}
        <div className="header-group" style={{ gap: 10 }}>
          <Btn size="sm" icon onClick={() => go({ name: "lobby" })} aria-label="返回">
            ←
          </Btn>
          <div className="col" style={{ gap: 0, minWidth: 0 }}>
            <div className="row" style={{ gap: 8 }}>
              <b className="ellipsis" style={{ fontSize: 15, maxWidth: 280 }}>
                {match.title}
              </b>
              <span className={`pill ${st.tone}`}>
                {match.status === "running" && <i className="dot pulse" />}
                {st.label}
              </span>
              {match.parent_match_id && (
                <span
                  className="pill vio"
                  style={{ cursor: "pointer" }}
                  onClick={() => go({ name: "match", matchId: match.parent_match_id! })}
                >
                  分叉自 #{match.forked_from_seq}
                </span>
              )}
            </div>
            <span className="muted ellipsis" style={{ fontSize: 11.5 }}>
              {manifest?.name ?? match.game_id} · <span className="mono">{match.match_id}</span>
            </span>
          </div>
        </div>

        <span className="grow" />

        {/* Group 2: Live Phase & Connection Controls */}
        <div className="header-group" style={{ gap: 10 }}>
          <PhaseClock
            feed={feed}
            maskedLabel={hideHiddenActivity ? view?.phase_label || "隐蔽阶段" : undefined}
            hideCounts={hideHiddenActivity}
          />
          <div className="row" style={{ gap: 2, alignItems: "baseline" }}>
            <span className="muted" style={{ fontSize: 11.5, marginRight: 3 }}>
              回合
            </span>
            <Odometer value={match.current_phase?.round_no ?? feed.turn?.round_no ?? 0} size={19} style={{ fontWeight: 650 }} />
          </div>
          <ConnDot conn={feed.conn} />
        </div>

        <span className="header-sep" aria-hidden="true" />

        {/* Group 3: View, Audio & Sidebar Actions */}
        <div className="header-group" style={{ gap: 10 }}>
          <select
            className="select"
            style={{ width: 138, height: 30, padding: "0 26px 0 10px", borderRadius: 8, fontSize: 12 }}
            value={viewer}
            onChange={(e) => setViewer(e.target.value)}
            aria-label="切换观战视角"
          >
            <option value="god">上帝视角</option>
            {seats.map((s) => (
              <option key={s.seat_id} value={s.seat_id}>
                {s.display_name} 的视野
              </option>
            ))}
          </select>

          {midHeader ? (
            <ViewAudioMenu
              items={viewAudioItems}
              remoteTtsActive={remoteTtsActive}
              onOpenTts={() => setTtsOpen(true)}
            />
          ) : (
            <>
              {viewAudioItems.slice(0, viewAudioSplit).map((it) => (
                <label key={it.key} className="row" style={{ gap: 5, fontSize: 12 }} title={it.title}>
                  <Toggle checked={it.checked} onChange={it.onChange} /> {it.label}
                </label>
              ))}
              {viewAudioSplit > 0 && <span className="header-sep" aria-hidden="true" />}
              {viewAudioItems.slice(viewAudioSplit).map((it) => (
                <label key={it.key} className="row" style={{ gap: 5, fontSize: 12 }} title={it.title}>
                  <Toggle checked={it.checked} onChange={it.onChange} /> {it.label}
                </label>
              ))}
              <Btn
                size="xs"
                onClick={() => setTtsOpen(true)}
                title="配置旁白与玩家语音引擎（浏览器 / OpenAI 兼容 / 本地克隆 TTS）"
                style={{ gap: 5 }}
              >
                <VoiceConfigIcon />
                配音设置
                {remoteTtsActive && <i className="dot" style={{ width: 6, height: 6, color: "var(--accent)" }} />}
              </Btn>
            </>
          )}

          <span className="header-sep" aria-hidden="true" />

          <Btn
            size="sm"
            aria-pressed={observeOpen}
            onClick={() => {
              observeTouched.current = true;
              setObserveOpen((v) => !v);
            }}
            title={observeOpen ? "收起右侧记录栏，放大主舞台视野" : "展开右侧剧情、内心与怀疑记录栏"}
            style={{
              gap: 6,
              background: observeOpen ? "var(--bg-1)" : "var(--surface)",
              borderColor: observeOpen ? "var(--line-2)" : "var(--line-2)",
            }}
          >
            <SidebarIcon open={observeOpen} />
            记录栏
          </Btn>
          <Btn size="sm" onClick={() => setPrompts(true)}>
            进场指令
          </Btn>
        </div>
      </header>

      {/* ── body ── */}
      <div className={roomGridClass} style={{ minHeight: 0 }}>
        <aside className="scroll" style={{ padding: "14px 10px 14px 16px", minHeight: 0 }}>
          <SeatRail
            feed={feed}
            seats={seats}
            view={view}
            plugin={plugin}
            focus={focus}
            onFocus={setFocus}
            onMenu={(seat, rect) => setMenu({ seat, rect })}
            viewer={viewer}
          />
        </aside>

        <main
          style={{
            display: "flex",
            flexDirection: "column",
            minHeight: 0,
            minWidth: 0,
            padding: observeOpen ? "14px 6px" : "14px 16px 14px 6px",
          }}
        >
          {/* in-flow banner: takes its own row, never covers the board */}
          <AnimatePresence initial={false}>
            {(!godView || replaySeq != null) && (
              <motion.div
                key="viewbanner"
                initial={{ height: 0, opacity: 0 }}
                animate={{ height: "auto", opacity: 1 }}
                exit={{ height: 0, opacity: 0 }}
                transition={spring.fluid}
                style={{ overflow: "hidden", flex: "none" }}
              >
                <div className="row" style={{ gap: 10, padding: "0 4px 10px", fontSize: 13 }}>
                  {!godView && (
                    <>
                      <span className="pill info" style={{ height: 26 }}>
                        迷雾视野 · {seats.find((s) => s.seat_id === viewer)?.display_name}
                      </span>
                      <span className="muted">只显示这个座位当时能看到的东西</span>
                    </>
                  )}
                  {replaySeq != null && (
                    <span className="pill warn" style={{ height: 26 }}>
                      回放中 · 事件 #{replaySeq}
                    </span>
                  )}
                  <span className="grow" />
                  {!godView && (
                    <Btn size="xs" onClick={() => setViewer("god")}>
                      回到上帝视角
                    </Btn>
                  )}
                  {replaySeq != null && (
                    <Btn size="xs" onClick={() => setReplaySeq(null)}>
                      回到直播
                    </Btn>
                  )}
                </div>
              </motion.div>
            )}
          </AnimatePresence>
          <div className="panel" style={{ flex: 1, minHeight: 0, position: "relative", overflow: "hidden", borderRadius: 18 }}>
            {/* inner thoughts are god-only: never float them over a seat's fog view */}
            {danmaku && godView && replaySeq == null && !stageShowsTheater && <Danmaku thoughts={feed.thoughts} seats={seats} />}
            {/* fixed box: the stage fits itself inside, the shell never scrolls it */}
            <div style={{ position: "absolute", inset: 0, display: "flex", flexDirection: "column" }}>
              <Stage
                manifest={manifest}
                view={view}
                viewer={viewer}
                seats={seats}
                presences={visiblePresences}
                mentalModels={godView ? mentalModels : {}}
                pendingActions={godView && replaySeq == null ? feed.pendingActions : {}}
                thoughts={godView ? thoughts : []}
                events={visibleEvents}
                focusSeat={focus}
                onFocusSeat={setFocus}
                reveal={godView && reveal}
                live={replaySeq == null && !over}
                progress={godView && replaySeq == null ? feed.progress : {}}
              />
            </div>
          </div>
          <div className="panel" style={{ marginTop: 10, borderRadius: 18 }}>
            <Timeline
              events={visibleEvents}
              bookmarks={feed.bookmarks}
              lastSeq={feed.lastSeq}
              replaySeq={replaySeq}
              onScrub={setReplaySeq}
              plugin={plugin}
            />
          </div>
        </main>

        {observeOpen && (
          <aside className="room-observe-aside">
            {godView && <CostStrip totals={feed.costTotals} />}
            <ObservePane
              wide={wide}
              compact={stageShowsTheater}
              hideLiveDraft={stageShowsTheater || !godView}
              fogOnly={!godView}
              events={visibleEvents}
              thoughts={godView ? thoughts : []}
              seats={seats}
              manifest={manifest}
              plugin={plugin}
              view={view}
              focus={focus}
              mentalModels={godView ? mentalModels : {}}
              onFocus={setFocus}
              progress={godView && replaySeq == null ? feed.progress : {}}
            />
          </aside>
        )}
      </div>

      {/* ── god console bottom sheet ── */}
      <BottomSheet
        snaps={[SHEET_PEEK, 0.46, 0.88]}
        index={sheet}
        onIndexChange={setSheet}
        header={
          <GodQuickBar
            match={match}
            queued={feed.queued.length}
            onExpand={() => setSheet(sheet === 0 ? 1 : 0)}
          />
        }
      >
        <GodConsole
          match={match}
          manifest={manifest}
          seats={seats}
          queued={feed.queued}
          aliveSeatIds={alive}
          focusSeq={replaySeq ?? feed.lastSeq}
        />
      </BottomSheet>

      <SeatMenu
        seat={menu?.seat ?? null}
        anchor={menu?.rect ?? null}
        onClose={() => setMenu(null)}
        actions={menu ? seatActions(menu.seat) : []}
      />
      {prompts && <PromptsDialog open onClose={() => setPrompts(false)} matchId={matchId} seats={seats} />}
      <TtsDialog open={ttsOpen} onClose={() => setTtsOpen(false)} seats={seats} />
      <HandoffDialog seat={handoff} matchId={matchId} onClose={() => setHandoff(null)} />
      <Modal open={!!nudgeCmd} onClose={() => setNudgeCmd(null)} title="唤醒命令" width={640}>
        <p className="muted" style={{ marginTop: 0, fontSize: 13 }}>
          CLI 座位不能被后端直接唤醒。把这条命令发给那个智能体，让它重新进入等待循环：
        </p>
        {nudgeCmd && <CopyBlock text={nudgeCmd} />}
      </Modal>
      <OutcomeCard
        open={over && sawLive && outcomeOpen && !!match.outcome}
        onClose={() => setOutcomeOpen(false)}
        match={match}
        manifest={manifest}
      />
    </div>
  );
}

interface ViewAudioItem {
  key: string;
  label: string;
  title: string;
  checked: boolean;
  onChange: (v: boolean) => void;
}

/** Mid-width header: the view & sound switches fold into one quiet popover. */
function ViewAudioMenu({
  items,
  remoteTtsActive,
  onOpenTts,
}: {
  items: ViewAudioItem[];
  remoteTtsActive: boolean;
  onOpenTts: () => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    const onDown = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown);
    };
  }, [open]);
  const onCount = items.filter((i) => i.checked).length;
  return (
    <div ref={ref} style={{ position: "relative" }}>
      <Btn size="sm" aria-expanded={open} onClick={() => setOpen((v) => !v)} style={{ gap: 6 }} title="显示与声音">
        <VoiceConfigIcon />
        视听
        <span className="muted num" style={{ fontSize: 11 }}>
          {onCount}/{items.length}
        </span>
        {remoteTtsActive && <i className="dot" style={{ width: 6, height: 6, color: "var(--accent)" }} />}
      </Btn>
      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: -6, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -4, scale: 0.98 }}
            transition={spring.snappy}
            style={{
              position: "absolute",
              right: 0,
              top: 36,
              zIndex: 60,
              width: 220,
              padding: 6,
              borderRadius: 12,
              background: "var(--surface)",
              border: "1px solid var(--line-2)",
              boxShadow: "var(--shadow-2)",
              transformOrigin: "top right",
            }}
          >
            {items.map((it) => (
              <label
                key={it.key}
                className="row between"
                title={it.title}
                style={{ gap: 10, padding: "7px 8px", borderRadius: 8, fontSize: 12.5, cursor: "pointer" }}
              >
                <span>{it.label}</span>
                <Toggle checked={it.checked} onChange={it.onChange} />
              </label>
            ))}
            <div className="divider" />
            <button
              type="button"
              className="btn ghost sm"
              style={{ width: "100%", justifyContent: "flex-start", gap: 6 }}
              onClick={() => {
                setOpen(false);
                onOpenTts();
              }}
            >
              配音设置…
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function Center({ children }: { children: React.ReactNode }) {
  return (
    <div style={{ height: "100%", display: "grid", placeItems: "center" }}>
      <motion.div
        className="panel"
        initial={{ opacity: 0, scale: 0.95 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={spring.bouncy}
        style={{ padding: "20px 26px", maxWidth: 520, textAlign: "center" }}
      >
        {children}
        <div style={{ marginTop: 14 }}>
          <Btn size="sm" onClick={() => go({ name: "lobby" })}>
            返回大厅
          </Btn>
        </div>
      </motion.div>
    </div>
  );
}

function ConnDot({ conn }: { conn: string }) {
  const failed = conn === "auth_failed" || conn === "not_found";
  const c = conn === "live" ? "var(--live)" : failed ? "var(--danger)" : conn === "reconnecting" ? "var(--warn)" : "var(--tx-3)";
  const label =
    conn === "live"
      ? "实时"
      : conn === "auth_failed"
        ? "鉴权失败"
        : conn === "not_found"
          ? "未找到"
          : conn === "reconnecting"
            ? "重连中"
            : conn === "closed"
              ? "已断开"
              : "连接中";
  return (
    <span className="pill" style={{ color: c }} title={`WebSocket：${conn}`}>
      <i className={`dot ${conn === "connecting" || conn === "reconnecting" ? "pulse" : ""}`} />
      {label}
    </span>
  );
}

export function PhaseClock({
  feed,
  maskedLabel,
  hideCounts = false,
}: {
  feed: ReturnType<typeof useMatchFeed>["state"];
  maskedLabel?: string;
  hideCounts?: boolean;
}) {
  const now = useNow(500);
  const label = maskedLabel ?? (feed.match?.current_phase?.phase_label ?? feed.turn?.phase_label);
  const dl = hideCounts ? null : (feed.turn?.deadline_at ?? feed.match?.current_phase?.deadline_at);
  const left = dl ? (Date.parse(dl) - now) / 1000 : null;
  const exp = hideCounts ? 0 : (feed.turn?.expected_seats.length ?? 0);
  const sub = hideCounts ? 0 : feed.submitted.filter((s) => feed.turn?.expected_seats.includes(s)).length;
  if (!label) return null;
  return (
    <div className="row glass" style={{ gap: 10, padding: "4px 12px", borderRadius: 999 }}>
      <AnimatePresence mode="popLayout" initial={false}>
        <motion.span
          key={label}
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -10 }}
          transition={spring.snappy}
          style={{ fontSize: 12.5, fontWeight: 600 }}
        >
          {label}
        </motion.span>
      </AnimatePresence>
      {exp > 0 && (
        <span className="pill num" title="已提交 / 应提交">
          {sub}/{exp}
        </span>
      )}
      {left != null && feed.match?.status === "running" && (
        <span className="mono num" style={{ fontSize: 12, color: left < 15 ? "var(--danger)" : "var(--tx-1)" }}>
          {left > 0 ? fmtDuration(left) : "超时"}
        </span>
      )}
    </div>
  );
}

function HandoffDialog({ seat, matchId, onClose }: { seat: SeatInfo | null; matchId: string; onClose: () => void }) {
  const [type, setType] = useState<AdapterType>("cli");
  const [label, setLabel] = useState("");
  const [apiCfg, setApiCfg] = useState<ApiModelFieldsValue>({
    provider: "openai_compatible",
    model: "",
    base_url: "",
    key_ref: "",
    inline_key: "",
    reasoning_effort: "default",
    total_turn_timeout_sec: 0,
  });
  const { keys } = useVaultKeys(!!seat);
  const { presets: modelPresets } = useModelPresets(!!seat);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ text: string; link?: string } | null>(null);
  const toast = useToast();
  useEffect(() => {
    setResult(null);
    setLabel(seat?.model_label ?? "");
  }, [seat]);
  return (
    <Modal open={!!seat} onClose={onClose} title={`热切换 · ${seat?.display_name ?? ""}`} width={620}>
      <div className="row between" style={{ marginBottom: 10, gap: 8 }}>
        <p className="muted" style={{ margin: 0, fontSize: 13 }}>
          局中把这个座位交给另一种控制器，身份与局面保持不变。
        </p>
        <KeysButton size="xs" />
      </div>
      {modelPresets.length > 0 && (
        <div className="row wrap" style={{ gap: 5, marginBottom: 12, padding: "7px 9px", borderRadius: 10, background: "var(--surface-2)", border: "1px solid var(--line)" }}>
          <span className="muted" style={{ fontSize: 11, fontWeight: 600, marginRight: 2 }}>
            已存模型模板
          </span>
          {modelPresets.map((mp) => {
            const bm = brandMeta(mp.brand);
            return (
              <button
                key={mp.id}
                type="button"
                onClick={() => {
                  const t = mp.seat;
                  setType(t.adapter_type);
                  setLabel(t.model_label ?? t.model ?? "");
                  if (t.adapter_type === "api_hosted") {
                    setApiCfg({
                      provider: t.provider ?? "openai_compatible",
                      model: t.model ?? "",
                      base_url: t.base_url ?? "",
                      key_ref: t.api_key_ref ?? "",
                      inline_key: "",
                      reasoning_effort: t.reasoning_effort ?? "default",
                      total_turn_timeout_sec: t.total_turn_timeout_sec ?? 0,
                    });
                  }
                  toast(`已填入 ${bm.display_name} 模板「${mp.name}」`);
                }}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 4,
                  border: "1px solid var(--line)",
                  background: "var(--surface)",
                  borderRadius: 7,
                  height: 22,
                  padding: "0 7px",
                  fontSize: 11.5,
                  cursor: "pointer",
                  color: "var(--tx-0)",
                }}
              >
                <i className="dot" style={{ color: bm.color, width: 6, height: 6 }} />
                {bm.display_name} · {mp.name}
              </button>
            );
          })}
        </div>
      )}
      <div className="row wrap" style={{ gap: 6, marginBottom: 14 }}>
        {ADAPTERS.map((a) => (
          <Chip key={a.id} active={type === a.id} layoutGroup="handoff" onClick={() => setType(a.id)}>
            {a.label}
          </Chip>
        ))}
      </div>
      {type === "api_hosted" ? (
        <ApiModelFields
          uid="handoff"
          value={apiCfg}
          vaultKeys={keys.map((k) => k.key_ref)}
          vaultKeyEntries={keys}
          onChange={(p) => setApiCfg((c) => ({ ...c, ...p }))}
          onModelChange={(model) => {
            setApiCfg((c) => ({ ...c, model }));
            setLabel(model);
          }}
        />
      ) : (
        <input className="input" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="模型标注（可空）" />
      )}
      <Btn
        variant="primary"
        style={{ marginTop: 14 }}
        disabled={busy || !seat || (type === "api_hosted" && !apiCfg.model.trim())}
        onClick={async () => {
          if (!seat) return;
          setBusy(true);
          try {
            const adapter_config: Record<string, unknown> = {};
            if (type === "api_hosted") {
              adapter_config.provider = apiCfg.provider;
              if (apiCfg.model.trim()) adapter_config.model = apiCfg.model.trim();
              if (apiCfg.base_url.trim()) adapter_config.base_url = apiCfg.base_url.trim();
              if (apiCfg.inline_key.trim()) {
                adapter_config.inline_api_key = apiCfg.inline_key.trim();
              } else if (apiCfg.key_ref) {
                adapter_config.api_key_ref = apiCfg.key_ref;
              }
              if (apiCfg.reasoning_effort && apiCfg.reasoning_effort !== "default") {
                adapter_config.reasoning_effort = apiCfg.reasoning_effort;
              }
              if (apiCfg.total_turn_timeout_sec !== undefined) {
                adapter_config.total_turn_timeout_sec = apiCfg.total_turn_timeout_sec;
              }
              rememberApiEndpoint({
                provider: apiCfg.provider,
                base_url: apiCfg.base_url,
                key_ref: apiCfg.key_ref,
                model: apiCfg.model,
                reasoning_effort: apiCfg.reasoning_effort,
                total_turn_timeout_sec: apiCfg.total_turn_timeout_sec,
              });
            }
            const effLabel = type === "api_hosted" ? label || apiCfg.model.trim() || null : label || null;
            const r = await api.god<any>("POST", `/api/v1/matches/${matchId}/god/seats/${seat.seat_id}/handoff`, {
              adapter_type: type,
              model_label: effLabel,
              adapter_config,
            });
            const p = r.prompts ?? {};
            if (p.seat_token) rememberSeatTokens(matchId, { [seat.seat_id]: p.seat_token });
            toast("已切换");
            if (type === "cli" || type === "mcp") setResult({ text: type === "mcp" ? p.mcp : p.powershell });
            else if (type === "human_web" && p.seat_token) {
              setResult({ text: "", link: `${location.origin}${location.pathname}#/seat/${matchId}/${seat.seat_id}?t=${p.seat_token}` });
            } else onClose();
          } catch (e) {
            toast(errorText(e), "err");
          } finally {
            setBusy(false);
          }
        }}
      >
        确认切换
      </Btn>
      {result?.text && (
        <div style={{ marginTop: 16 }}>
          <CopyBlock label="把这段提示词发给接手的智能体" text={result.text} />
        </div>
      )}
      {result?.link && (
        <div style={{ marginTop: 16 }}>
          <CopyBlock label="真人席位链接" text={result.link} compact />
        </div>
      )}
    </Modal>
  );
}

function OutcomeCard({
  open,
  onClose,
  match,
  manifest,
}: {
  open: boolean;
  onClose: () => void;
  match: NonNullable<ReturnType<typeof useMatchFeed>["state"]["match"]>;
  manifest: ReturnType<typeof useManifest>;
}) {
  const o = match.outcome;
  const factionLabel = (id: string) => manifest?.factions.find((f) => f.id === id)?.label ?? id;
  return (
    <AnimatePresence>
      {open && o && (
        <motion.div
          className="panel"
          initial={{ opacity: 0, y: 40, scale: 0.9 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: 30, scale: 0.95 }}
          transition={spring.bouncy}
          style={{
            position: "fixed",
            left: "50%",
            top: 84,
            translateX: "-50%",
            zIndex: 50,
            width: "min(480px, calc(100vw - 32px))",
            padding: 22,
            borderRadius: 16,
            background: "var(--surface)",
            borderTop: "3px solid var(--accent)",
            boxShadow: "var(--shadow-2)",
          }}
        >
          <div className="row between">
            <span className="pill">终局</span>
            <button className="btn ghost sm icon" onClick={onClose} aria-label="关闭">
              ×
            </button>
          </div>
          <div style={{ fontSize: 22, fontWeight: 720, margin: "12px 0 6px" }}>
            {o.winner_factions.map(factionLabel).join("、") || "对局结束"} 获胜
          </div>
          <div className="dim" style={{ fontSize: 13.5 }}>
            {o.reason}
          </div>
          <div className="row wrap" style={{ gap: 10, marginTop: 16 }}>
            {match.seats
              .filter((s) => o.winner_seats.includes(s.seat_id))
              .map((s, i) => (
                <motion.div
                  key={s.seat_id}
                  className="row glass"
                  style={{ gap: 8, padding: "6px 12px 6px 6px", borderRadius: 999 }}
                  initial={{ scale: 0 }}
                  animate={{ scale: 1 }}
                  transition={{ ...spring.bouncy, delay: 0.15 + i * 0.07 }}
                >
                  <Avatar name={s.display_name} color={s.avatar_color} size="sm" ring="#d97757" />
                  {s.display_name}
                </motion.div>
              ))}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
