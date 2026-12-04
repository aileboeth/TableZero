import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import type { SeatProgress } from "../../shell/api/matchFeed";
import type { Presence, SeatInfo, ViewProjection } from "../../shell/api/types";
import type { StageProps } from "../../shell/stage/registry";
import { useSpeakingSeat } from "../../shell/ui/audio";
import { Avatar, SpeakingWave } from "../../shell/ui/kit";
import { LiveDraft, hasDraft } from "../../shell/ui/LiveDraft";
import { Bar, Cascade, CascadeItem, Odometer, Toggle, spring } from "../../shell/ui/motion";
import { BEAT_LABEL, useTurnDirector, type Show, type Speed } from "./director";
import { CD_ZH, ROLE, isDead, roomName } from "./labels";
import { ShipMap } from "./ShipMap";

function useBoxWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(1200);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return { ref, w };
}

export function ImpostorStage(props: StageProps) {
  const { seats, viewer } = props;
  const liveView = props.view;
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);
  const { ref: boxRef, w: boxW } = useBoxWidth();
  const god = !!liveView?.private_state?.all_seats;
  // turn director: holds the pre-round board and replays a fresh resolution in beats
  const dir = useTurnDirector(liveView, props.events, !!props.live, god);
  const show = dir.show;
  if (!liveView) return <div className="empty">等待星舟号启航…</div>;

  // while a show plays, the layout stays on the pre-round board (no meeting / ending yet)
  const view = show ? show.from : liveView;
  const boardView = show ? (show.beat <= 1 ? show.from : show.mid) : liveView;
  const pb = view.public_board ?? {};
  const bpb = boardView.public_board ?? {};
  const phase = view.phase_id;
  const inMeeting = !!pb.meeting_public && /meeting|last_words/.test(phase);
  const over = phase === "game_over" || phase === "post_game_chat" || !!pb.outcome;
  const comments: any[] = pb.post_game_comments ?? props.events.filter((e) => e.event_type === "game.post_game_comment").map((e) => e.payload);
  const afterParty = phase === "post_game_chat" || comments.length > 0;
  const tp = bpb.task_progress ?? { completed: 0, total: 0 };
  const sab = (show && show.beat < 3 ? show.from : boardView).public_board?.active_sabotage;
  // narrow stage box → stack map above the side panel instead of side by side
  const stacked = boxW < 860;
  const hasPending = god && !show && Object.keys(props.pendingActions ?? {}).length > 0;
  const killing = show?.beat === 1 && show.kills.length > 0;

  const mapBox = (flex: string, compact = false) => (
    <motion.div
      layout
      transition={spring.fluid}
      className="panel"
      style={{ flex, minHeight: 0, minWidth: 0, borderRadius: 16, padding: compact ? 4 : 8, position: "relative", overflow: "hidden", background: "var(--bg-0)", boxShadow: "none" }}
    >
      <motion.div
        key={killing ? `shake-${show?.id}` : "still"}
        animate={killing ? { x: [0, -7, 6, -4, 3, 0] } : { x: 0 }}
        transition={{ duration: 0.45, delay: 0.15 }}
        style={{ width: "100%", height: "100%" }}
      >
        <ShipMap view={liveView} viewer={viewer} seats={seats} presences={props.presences} pendingActions={props.pendingActions} focusSeat={props.focusSeat} onFocusSeat={props.onFocusSeat} reveal={props.reveal} show={show} />
      </motion.div>
      {!god && <UnknownTray view={view} seats={seats} />}
      {god && !show && <WhisperCorner view={view} seatMap={seatMap} />}
      {god && props.live && <DirectorPill dir={dir} compact={compact} />}
      <ShowBanner show={show} seatMap={seatMap} />
      {hasPending && !compact && (
        <div className="muted" style={{ position: "absolute", right: 14, bottom: 10, fontSize: 11 }}>
          虚线 = 已提交、未结算的行动
        </div>
      )}
    </motion.div>
  );

  return (
    <div ref={boxRef} style={{ height: "100%", minHeight: 0, display: "flex", flexDirection: "column", gap: 10, padding: "12px 14px" }}>
      {/* status strip */}
      <div className="row wrap" style={{ gap: 8, flex: "none" }}>
        <div className="glass row" style={{ padding: "8px 14px", borderRadius: 16, gap: 12, minWidth: 260, flex: "1 1 260px" }}>
          <span className="muted" style={{ fontSize: 12 }}>
            任务进度
          </span>
          <div className="grow">
            <Bar value={tp.total ? tp.completed / tp.total : 0} color="var(--live)" />
          </div>
          <span className="row num" style={{ gap: 2, alignItems: "baseline" }}>
            <Odometer value={tp.completed} size={17} style={{ fontWeight: 700 }} />
            <span className="muted" style={{ fontSize: 12 }}>
              /{tp.total}
            </span>
          </span>
        </div>
        <Chip2 label="行动回合" value={bpb.action_round ?? 0} />
        <Chip2 label="会议" value={pb.meeting_number ?? 0} />
        <Chip2 label="存活" value={(bpb.alive_seats ?? []).length} />
        <AnimatePresence>
          {sab && (
            <motion.div
              key={sab.type}
              initial={{ opacity: 0, scale: 0.8 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.9 }}
              transition={spring.bouncy}
              className={`pill ${sab.type === "reactor_meltdown" ? "danger" : "warn"}`}
              style={{ height: 34, padding: "0 14px", fontSize: 12.5 }}
            >
              <i className="dot pulse" />
              {sab.type === "reactor_meltdown" ? "反应堆熔毁" : "全船断电"}
              {sab.countdown != null && ` · 剩 ${sab.countdown} 回合`}
              {sab.fix_progress && <span style={{ opacity: 0.8 }}> · {fixProgressZh(view, sab.fix_progress)}</span>}
            </motion.div>
          )}
        </AnimatePresence>
        {(bpb.god_active_effects ?? []).map((e: string) => (
          <span key={e} className="pill vio" title={e} style={{ height: 34, maxWidth: 340, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", display: "inline-block", lineHeight: "32px" }}>
            上帝效果 · {e.replace(/^[\p{Extended_Pictographic}️\s]+/u, "")}
          </span>
        ))}
      </div>

      {over && <FinalStrip view={view} seats={seats} />}

      {/* body: always exactly the remaining height — the ship is never cropped or scrolled away */}
      <LayoutGroup>
        <div style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: stacked ? "column" : "row", gap: 12 }}>
          {afterParty ? (
            <>
              {mapBox(stacked ? "0 0 30%" : "0 0 36%", true)}
              <AfterParty view={view} seats={seats} comments={comments} pending={props.pendingActions} presences={props.presences} progress={props.progress ?? {}} />
            </>
          ) : inMeeting ? (
            <>
              {mapBox(stacked ? "0 0 34%" : "0 0 40%", true)}
              <MeetingPanel view={view} seatMap={seatMap} pending={props.pendingActions} god={god} thoughts={props.thoughts ?? []} events={props.events} progress={props.progress ?? {}} />
            </>
          ) : (
            <>
              {mapBox("1 1 0")}
              {!god && (
                <div className="scroll" style={{ flex: stacked ? "0 0 36%" : "0 0 300px", minHeight: 0 }}>
                  <PlayerIntel view={view} seatMap={seatMap} />
                </div>
              )}
            </>
          )}
        </div>
      </LayoutGroup>
    </div>
  );
}

/* playback control for the turn director: 1x / 2x / off, plus "skip this one" while playing */
function DirectorPill({ dir, compact }: { dir: ReturnType<typeof useTurnDirector>; compact?: boolean }) {
  const { show, speed, setSpeed, skip } = dir;
  const opts: { v: Speed; label: string }[] = [
    { v: "1x", label: "1x" },
    { v: "2x", label: "2x" },
    { v: "off", label: "关" },
  ];
  return (
    <div className="row" style={{ position: "absolute", right: 10, top: 10, zIndex: 6, gap: 6 }}>
      <AnimatePresence initial={false}>
        {show && (
          <motion.button
            key="skip"
            initial={{ opacity: 0, x: 10 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: 10 }}
            transition={spring.snappy}
            className="btn xs"
            onClick={skip}
            title="直接显示结算后的局面"
            style={{ height: 26 }}
          >
            {!compact && (
              <span className="muted" style={{ marginRight: 6 }}>
                第 {show.round} 回合结算 · {BEAT_LABEL[show.beat]}
              </span>
            )}
            跳过演出
          </motion.button>
        )}
      </AnimatePresence>
      <div className="row glass" style={{ gap: 2, height: 26, padding: "0 3px 0 9px", borderRadius: 999, fontSize: 11.5 }} title="行动回合结算时的分拍演出（只在直播时生效）">
        {!compact && (
          <span className="muted" style={{ marginRight: 4 }}>
            演出
          </span>
        )}
        {opts.map((o) => (
          <button
            key={o.v}
            onClick={() => setSpeed(o.v)}
            style={{ position: "relative", border: 0, background: "none", cursor: "pointer", height: 20, minWidth: 26, padding: "0 6px", borderRadius: 999, fontSize: 11.5, color: speed === o.v ? "#faf9f5" : "var(--tx-1)" }}
          >
            {speed === o.v && <motion.i layoutId="dir-speed" style={{ position: "absolute", inset: 0, borderRadius: 999, background: "var(--ink)" }} transition={spring.snappy} />}
            <span style={{ position: "relative" }}>{o.label}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

const nameOf = (m: Map<string, SeatInfo>, sid: string | null | undefined) => (sid ? m.get(sid)?.display_name ?? sid : "");

/* the caption of each beat: ambush (1), sabotage (3), alarm curtain / ending (4) */
function ShowBanner({ show, seatMap }: { show: Show | null; seatMap: Map<string, SeatInfo> }) {
  let node: React.ReactNode = null;
  let key = "none";
  if (show?.beat === 1 && show.kills.length) {
    key = `k-${show.id}`;
    node = (
      <div className="col" style={{ gap: 4 }}>
        {show.kills.map((k, i) => (
          <div key={i} style={{ fontSize: 14.5, fontWeight: 600 }}>
            {k.cause === "sheriff_shot"
              ? `警长 ${nameOf(seatMap, k.killer)} 在${roomName(show.from, k.room)}击毙了 ${nameOf(seatMap, k.victim)}`
              : k.cause === "sheriff_misfire"
                ? `警长 ${nameOf(seatMap, k.victim)} 在${roomName(show.from, k.room)}开枪走火，倒地身亡`
                : `${nameOf(seatMap, k.killer)} 在${roomName(show.from, k.room)}伏击击杀了 ${nameOf(seatMap, k.victim)}`}
          </div>
        ))}
      </div>
    );
  } else if (show?.beat === 3 && (show.sabotage || show.fixed)) {
    key = `s-${show.id}`;
    node = (
      <div style={{ fontSize: 14, fontWeight: 600, color: show.sabotage ? "var(--warn)" : "var(--live)" }}>
        {show.sabotage === "lights_out" ? "全船断电" : show.sabotage === "reactor_meltdown" ? "反应堆熔毁警报拉响" : show.fixed === "lights_out" ? "电力恢复" : "熔毁危机解除"}
      </div>
    );
  }
  const curtain = show?.beat === 4 ? show : null;
  const a = curtain?.alarm;
  return (
    <>
      <AnimatePresence>
        {node && (
          <motion.div
            key={key}
            initial={{ opacity: 0, y: -14, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8 }}
            transition={spring.bouncy}
            className="panel"
            style={{ position: "absolute", left: "50%", top: 46, translateX: "-50%", zIndex: 7, padding: "9px 16px", borderRadius: 12, background: "#ffffff", borderTop: `3px solid ${key.startsWith("k") ? "var(--danger)" : "var(--warn)"}`, boxShadow: "var(--shadow-2)", maxWidth: "80%", textAlign: "center", color: key.startsWith("k") ? "var(--danger)" : undefined }}
          >
            {node}
          </motion.div>
        )}
      </AnimatePresence>
      <AnimatePresence>
        {curtain && (
          <motion.div
            key={`c-${curtain.id}`}
            initial={{ opacity: 0, scaleY: 0.3 }}
            animate={{ opacity: 1, scaleY: 1 }}
            exit={{ opacity: 0 }}
            transition={spring.snappy}
            style={{ position: "absolute", left: 0, right: 0, top: "50%", translateY: "-50%", zIndex: 8, background: "rgba(20,20,19,0.92)", color: "#faf9f5", padding: "16px 24px", textAlign: "center", borderTop: `3px solid ${a ? "var(--danger)" : "var(--accent)"}`, borderBottom: `3px solid ${a ? "var(--danger)" : "var(--accent)"}` }}
          >
            <div className="serif" style={{ fontSize: 26, fontWeight: 500, letterSpacing: "0.04em" }}>
              {a ? (a.trigger === "report_body" ? "发现遗体" : a.caller === "god" ? "上帝拉铃" : "紧急会议") : "胜负已分"}
            </div>
            <div style={{ fontSize: 13.5, marginTop: 4, opacity: 0.85 }}>
              {a
                ? a.trigger === "report_body"
                  ? `${nameOf(seatMap, a.caller)} 在${a.room ? roomName(curtain.to, a.room) : "船上"}发现了 ${nameOf(seatMap, a.victim)} 的遗体`
                  : a.caller === "god"
                    ? "全员立刻到餐厅集合"
                    : `${nameOf(seatMap, a.caller)} 拉响了紧急会议`
                : curtain.over}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </>
  );
}

/* ───────────── after-party: everyone unmasked, one comment each ───────────── */
function AfterParty({
  view,
  seats,
  comments,
  pending,
  presences,
  progress,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  comments: any[];
  pending: StageProps["pendingActions"];
  presences: Record<string, Presence>;
  progress: Record<string, SeatProgress>;
}) {
  const roles = view.public_board.final_roles ?? {};
  const winners: string[] = view.public_board.outcome?.winner_seats ?? [];
  const speaking = useSpeakingSeat();
  const writing = view.phase_id === "post_game_chat";
  return (
    <motion.div
      layout
      initial={{ opacity: 0, x: 24, scale: 0.98 }}
      animate={{ opacity: 1, x: 0, scale: 1 }}
      transition={spring.fluid}
      className="panel"
      style={{ flex: "1 1 0", minWidth: 0, minHeight: 0, display: "flex", flexDirection: "column", borderRadius: 16, padding: "16px 18px", background: "#ffffff", borderTop: "3px solid var(--accent)" }}
    >
      <div className="row wrap" style={{ gap: 10, marginBottom: 12, flex: "none", alignItems: "baseline" }}>
        <span className="serif" style={{ fontSize: 22, fontWeight: 500 }}>
          赛后摊牌茶话会
        </span>
        <span className="dim" style={{ fontSize: 13 }}>
          底牌全亮，复盘吐槽
        </span>
        <span className="grow" />
        <span className={`pill ${writing ? "warn" : ""}`}>
          {writing && <i className="dot pulse" />}
          {writing ? `感言收集中 ${comments.length}/${seats.length}` : "已散场"}
        </span>
      </div>
      <div className="scroll" style={{ flex: 1, minHeight: 0 }}>
        <Cascade style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(250px, 1fr))", gap: 10 }}>
          {seats.map((s) => {
            const c = comments.find((x) => x.seat_id === s.seat_id);
            const role = c?.role ?? roles[s.seat_id]?.role;
            const r = ROLE[role];
            const alive = c ? !!c.alive_at_end : !isDead(view, s.seat_id);
            const win = winners.includes(s.seat_id);
            const planned = pending?.[s.seat_id]?.action_type === "post_game_chat" ? String(pending[s.seat_id]?.payload?.comment ?? "") : "";
            const prog = progress[s.seat_id];
            const busy = ["thinking", "waiting_action"].includes(presences[s.seat_id]?.state ?? "");
            return (
              <CascadeItem key={s.seat_id}>
                <div style={{ height: "100%", borderRadius: 12, border: "1px solid var(--line)", borderLeft: `3px solid ${s.avatar_color}`, padding: "10px 12px", background: win ? "#fdf7f3" : "var(--surface)" }}>
                  <div className="row" style={{ gap: 8, marginBottom: 8 }}>
                    <Avatar name={s.display_name} color={s.avatar_color} size="sm" dead={!alive} />
                    <b className="ellipsis" style={{ fontSize: 13.5 }}>
                      {s.display_name}
                    </b>
                    {r && (
                      <span className={`pill ${r.tone}`} style={{ height: 19 }}>
                        {r.zh}
                      </span>
                    )}
                    <span className="muted" style={{ fontSize: 11.5 }}>
                      {alive ? "存活" : "阵亡"}
                    </span>
                    <span className="grow" />
                    {speaking === s.seat_id && <SpeakingWave color={s.avatar_color} />}
                    {win && <span style={{ fontSize: 11.5, color: "var(--accent-deep)", fontWeight: 600 }}>胜</span>}
                  </div>
                  {c ? (
                    <div style={{ fontSize: 13.5, lineHeight: 1.65, color: "var(--tx-0)" }}>「{c.comment}」</div>
                  ) : planned ? (
                    <div style={{ fontSize: 13, lineHeight: 1.6, color: "var(--tx-2)" }}>
                      <span className="pill" style={{ height: 18, fontSize: 10, marginRight: 6 }}>
                        已写好
                      </span>
                      {planned}
                    </div>
                  ) : prog && hasDraft(prog) ? (
                    <LiveDraft seat={s} progress={prog} compact label="正在写感言" />
                  ) : writing && busy ? (
                    <div className="muted row" style={{ gap: 6, fontSize: 12.5 }}>
                      <i className="dot pulse" style={{ color: "var(--accent)" }} />
                      正在酝酿感言…
                    </div>
                  ) : (
                    <div className="muted" style={{ fontSize: 12.5 }}>
                      {writing ? "等待入场" : "没有留下感言"}
                    </div>
                  )}
                </div>
              </CascadeItem>
            );
          })}
        </Cascade>
      </div>
    </motion.div>
  );
}

/* last-round whispers / impostor chats: a pill in the map corner that morphs open */
function WhisperCorner({ view, seatMap }: { view: ViewProjection; seatMap: Map<string, SeatInfo> }) {
  const ps = view.private_state;
  const chats: any[] = ps.all_impostor_chats_last_round ?? [];
  const whispers: any[] = ps.all_whispers_last_round ?? [];
  const [open, setOpen] = useState(false);
  const n = chats.length + whispers.length;
  if (!n) return null;
  return (
    <div style={{ position: "absolute", left: 12, bottom: 12, zIndex: 4, maxWidth: "min(360px, 60%)" }}>
      <AnimatePresence mode="popLayout" initial={false}>
        {open ? (
          <motion.div key="open" layoutId="whisper-corner" transition={spring.fluid} className="panel" style={{ borderRadius: 14, padding: 12, maxHeight: 220, overflow: "auto", boxShadow: "var(--shadow-2)" }}>
            <div className="row between" style={{ marginBottom: 8 }}>
              <span className="serif" style={{ fontSize: 14 }}>
                上回合的悄悄话
              </span>
              <button className="btn ghost xs icon" style={{ width: 24 }} onClick={() => setOpen(false)} aria-label="收起">
                ✕
              </button>
            </div>
            <div className="col" style={{ gap: 6 }}>
              {chats.map((c, i) => (
                <Line key={`c${i}`} icon="密聊" tone="danger" who={seatMap.get(c.from_seat_id)} text={c.text} />
              ))}
              {whispers.map((w, i) => (
                <Line key={`w${i}`} icon="低语" who={seatMap.get(w.from_seat_id)} text={w.text} extra={w.room ? roomName(view, w.room) : undefined} />
              ))}
            </div>
          </motion.div>
        ) : (
          <motion.button key="closed" layoutId="whisper-corner" transition={spring.fluid} className="btn sm" onClick={() => setOpen(true)} whileTap={{ scale: 0.96 }}>
            上回合悄悄话 <span className="num">{n}</span>
            {chats.length > 0 && <span className="pill danger" style={{ height: 18, fontSize: 10 }}>含密聊</span>}
          </motion.button>
        )}
      </AnimatePresence>
    </div>
  );
}

/** backend sends "reactor:pending, navigation:ok", "1/2" or "前往 electrical 修复" */
function fixProgressZh(view: ViewProjection, raw: string): string {
  const pairs = [...raw.matchAll(/([a-z_]+)\s*:\s*(ok|pending)/g)];
  if (pairs.length) return pairs.map(([, room, st]) => `${roomName(view, room)}${st === "ok" ? "已修" : "未修"}`).join(" · ");
  const frac = raw.match(/^(\d+)\s*\/\s*(\d+)$/);
  if (frac) return `已修复 ${frac[1]}/${frac[2]} 处`;
  return raw.replace(/\b([a-z_]+)\b/g, (w) => roomName(view, w));
}

function Chip2({ label, value }: { label: string; value: number }) {
  return (
    <div className="glass row" style={{ padding: "6px 14px", borderRadius: 16, gap: 8 }}>
      <span className="muted" style={{ fontSize: 12 }}>
        {label}
      </span>
      <Odometer value={value} size={17} style={{ fontWeight: 700 }} />
    </div>
  );
}

function SeatName({ s, sid }: { s?: SeatInfo; sid: string }) {
  return (
    <span className="row" style={{ gap: 5, display: "inline-flex" }}>
      <i className="dot" style={{ color: s?.avatar_color ?? "#888" }} />
      <b style={{ fontWeight: 600 }}>{s?.display_name ?? sid}</b>
    </span>
  );
}

/* ───────────── meeting ───────────── */
function MeetingPanel({
  view,
  seatMap,
  pending,
  god,
  thoughts,
  events,
  progress,
}: {
  view: ViewProjection;
  seatMap: Map<string, SeatInfo>;
  pending: StageProps["pendingActions"];
  god: boolean;
  thoughts: StageProps["thoughts"];
  events: StageProps["events"];
  progress: Record<string, SeatProgress>;
}) {
  const m = view.public_board.meeting_public;
  const speeches: any[] = m.speeches ?? [];
  const [showOS, setShowOS] = useState(true);
  const speaking = useSpeakingSeat();
  // newest speech per seat: where the "being read aloud" wave goes
  const latestOf = new Map<string, number>();
  speeches.forEach((sp, i) => latestOf.set(sp.seat_id, i));
  // Pair every public speech with the inner thought its seat submitted alongside it:
  // same seat, same phase, after this meeting started, in order.
  const innerOf = useMemo(() => {
    const out = new Map<number, string>();
    if (!thoughts.length) return out;
    let start = 0;
    for (const e of events) if (e.event_type === "game.meeting_started") start = e.event_seq;
    const used = new Set<number>();
    speeches.forEach((sp, i) => {
      const t = thoughts.find((x) => x.seat_id === sp.seat_id && x.phase_id === sp.phase_id && x.event_seq > start && !used.has(x.event_seq));
      if (t) {
        used.add(t.event_seq);
        out.set(i, t.inner_thought);
      }
    });
    return out;
  }, [thoughts, events, speeches]);
  const hasOS = god && innerOf.size > 0;
  const order: string[] = m.speaking_order ?? [];
  const cur = m.current_speaker_seat_id;
  const tally = m.last_round_tally;
  const isVote = view.phase_id === "meeting_vote";
  const trigger = m.trigger_type === "report_body" ? "发现尸体" : m.caller_seat_id === "god" ? "上帝拉铃" : "紧急会议";

  return (
    <motion.div
      layout
      initial={{ opacity: 0, x: 24, scale: 0.98 }}
      animate={{ opacity: 1, x: 0, scale: 1 }}
      exit={{ opacity: 0, x: 16, scale: 0.98 }}
      transition={spring.fluid}
      className="panel"
      style={{ flex: "1 1 0", minWidth: 0, minHeight: 0, display: "flex", flexDirection: "column", borderRadius: 16, padding: "16px 18px", background: "#ffffff", borderTop: "3px solid var(--accent)" }}
    >
      <div className="row wrap" style={{ gap: 10, marginBottom: 12, flex: "none" }}>
        <span className="serif" style={{ fontSize: 22, fontWeight: 500 }}>
          {trigger}
        </span>
        {m.caller_seat_id && m.caller_seat_id !== "god" && (
          <span className="dim" style={{ fontSize: 13 }}>
            召集人 <SeatName s={seatMap.get(m.caller_seat_id)} sid={m.caller_seat_id} />
          </span>
        )}
        {m.body_victim_seat_id && (
          <span className="pill danger">
            死者 {seatMap.get(m.body_victim_seat_id)?.display_name} · {roomName(view, m.body_room)}
          </span>
        )}
        <span className="grow" />
        {hasOS && (
          <label className="row" style={{ gap: 8, fontSize: 12.5 }} title="在每句公开发言下面显示 TA 同时写下的内心 OS（仅上帝可见）">
            <Toggle checked={showOS} onChange={setShowOS} /> 对照内心 OS
          </label>
        )}
        <span className="pill warn">{view.phase_label}</span>
      </div>

      {/* speaking order */}
      <div className="row wrap" style={{ gap: 8, marginBottom: 12, flex: "none" }}>
        {order.map((sid) => {
          const s = seatMap.get(sid);
          const spoke = speeches.some((x) => x.seat_id === sid && x.speak_round === m.speak_round);
          const voted = isVote && god && pending?.[sid];
          return (
            <div key={sid} style={{ position: "relative", padding: 3 }}>
              {cur === sid && <motion.i layoutId="speaker-ring" style={{ position: "absolute", inset: -2, borderRadius: 999, border: "2px solid var(--accent)" }} transition={spring.bouncy} />}
              <motion.div animate={{ opacity: spoke || cur === sid ? 1 : 0.5 }}>
                <Avatar name={s?.display_name ?? sid} color={s?.avatar_color ?? "#888"} ring={voted ? "#5e7a3e" : undefined} />
              </motion.div>
            </div>
          );
        })}
        {m.cross_exam_queue?.length > 0 && <span className="pill vio">质询队列 {m.cross_exam_queue.length}</span>}
      </div>

      {/* tally (when present) + speeches: the only part of the meeting that scrolls */}
      <div className="col scroll" style={{ gap: 8, flex: 1, minHeight: 0 }}>
        {tally && (
          <div style={{ marginBottom: 6, paddingBottom: 12, borderBottom: "1px solid var(--line)" }}>
            <Tally tally={tally} seatMap={seatMap} view={view} />
          </div>
        )}
        {/* whoever is still writing: live draft with a ticking timer (god only) */}
        <AnimatePresence initial={false}>
          {order
            .filter((sid) => hasDraft(progress[sid]))
            .sort((a, b) => (a === cur ? -1 : b === cur ? 1 : 0))
            .map((sid) => (
              <LiveDraft key={`draft-${sid}`} seat={seatMap.get(sid)} progress={progress[sid]} compact={sid !== cur} />
            ))}
        </AnimatePresence>
        <AnimatePresence initial={false}>
          {speeches
            .slice()
            .reverse()
            .map((sp, i) => {
              const s = seatMap.get(sp.seat_id);
              return (
                <motion.div
                  key={`${sp.seat_id}-${sp.phase_id}-${speeches.length - i}`}
                  layout="position"
                  initial={{ opacity: 0, y: -10, scale: 0.97 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  transition={spring.cascade}
                  className="row"
                  style={{ gap: 10, alignItems: "flex-start" }}
                >
                  <Avatar name={s?.display_name ?? sp.name} color={s?.avatar_color ?? "#888"} size="sm" />
                  <div className="glass" style={{ borderRadius: "4px 16px 16px 16px", padding: "8px 12px", flex: 1 }}>
                    <div className="row" style={{ gap: 8, fontSize: 11.5 }}>
                      <b style={{ color: s?.avatar_color }}>{s?.display_name ?? sp.name}</b>
                      <span className="muted">{sp.phase_id === "meeting_cross_exam" ? "质询答辩" : sp.phase_id === "last_words" ? "遗言" : `第 ${sp.speak_round} 轮`}</span>
                      {speaking === sp.seat_id && latestOf.get(sp.seat_id) === speeches.length - 1 - i && <SpeakingWave color={s?.avatar_color} />}
                      {sp.truth_serum_active && <span className="pill vio" style={{ height: 18 }}>真话药水</span>}
                      {sp.challenge_target && (
                        <span className="pill danger" style={{ height: 18 }}>
                          质询 → {seatMap.get(sp.challenge_target)?.display_name}
                        </span>
                      )}
                    </div>
                    <div style={{ fontSize: 13.5, marginTop: 3, lineHeight: 1.6 }}>{sp.public_speech}</div>
                    <AnimatePresence initial={false}>
                      {hasOS && showOS && innerOf.get(speeches.length - 1 - i) && (
                        <motion.div
                          initial={{ opacity: 0, height: 0 }}
                          animate={{ opacity: 1, height: "auto" }}
                          exit={{ opacity: 0, height: 0 }}
                          transition={spring.fluid}
                          style={{ overflow: "hidden" }}
                        >
                          <div style={{ marginTop: 8, padding: "6px 10px", borderLeft: "2px solid var(--accent)", background: "var(--bg-1)", borderRadius: "0 8px 8px 0", fontSize: 12.8, lineHeight: 1.6, color: "var(--tx-1)" }}>
                            <span className="serif" style={{ color: "var(--accent-deep)", marginRight: 6 }}>
                              心里
                            </span>
                            {innerOf.get(speeches.length - 1 - i)}
                          </div>
                        </motion.div>
                      )}
                    </AnimatePresence>
                  </div>
                </motion.div>
              );
            })}
        </AnimatePresence>
        {!speeches.length && <div className="muted" style={{ fontSize: 13 }}>等待第一位发言…</div>}
      </div>
    </motion.div>
  );
}

function Tally({ tally, seatMap, view }: { tally: any; seatMap: Map<string, SeatInfo>; view: ViewProjection }) {
  const counts: Record<string, number> = tally.vote_counts ?? tally.counts ?? {};
  const total = Object.values(counts).reduce((a, b) => a + b, 0) || 1;
  const rows = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  const votes: Record<string, string> = tally.votes ?? {};
  return (
    <div style={{ marginTop: 16 }}>
      <div className="row" style={{ gap: 8, marginBottom: 10 }}>
        <span className="serif" style={{ fontSize: 17, fontWeight: 500 }}>唱票</span>
        {tally.ejected_seat_id ? (
          <span className="pill danger">
            {seatMap.get(tally.ejected_seat_id)?.display_name} 被弹出气闸
            {tally.ejected_role && ` · ${ROLE[tally.ejected_role]?.zh ?? tally.ejected_role}`}
          </span>
        ) : (
          <span className="pill">无人出局</span>
        )}
      </div>
      <Cascade className="col" style={{ gap: 8 }}>
        {rows.map(([target, n]) => {
          const s = seatMap.get(target);
          const voters = Object.entries(votes)
            .filter(([, t]) => t === target)
            .map(([v]) => v);
          return (
            <CascadeItem key={target} className="row" style={{ gap: 10 }}>
              <span style={{ width: 96 }} className="ellipsis">
                {target === "skip" ? <span className="muted">弃票</span> : <SeatName s={s} sid={target} />}
              </span>
              <div className="grow">
                <Bar value={n / total} height={10} color={target === tally.ejected_seat_id ? "#b5453a" : s?.avatar_color ?? "#9c9a92"} />
              </div>
              <span className="avatar-stack">
                {voters.map((v) => (
                  <Avatar key={v} name={seatMap.get(v)?.display_name ?? v} color={seatMap.get(v)?.avatar_color ?? "#888"} size="sm" />
                ))}
              </span>
              <span className="num mono" style={{ width: 20, textAlign: "right" }}>
                {n}
              </span>
            </CascadeItem>
          );
        })}
      </Cascade>
      {view.public_board.meeting_public?.last_words_seat_id && <div className="muted" style={{ marginTop: 8, fontSize: 12.5 }}>等待出局者留下遗言…</div>}
    </div>
  );
}

/* ───────────── player intel (seat view side column) ───────────── */
function PlayerIntel({ view, seatMap }: { view: ViewProjection; seatMap: Map<string, SeatInfo> }) {
  const me = view.private_state.self ?? {};
  const lp = view.private_state.local_perception ?? {};
  const r = ROLE[me.role];
  const tasks: any[] = [...(me.personal_tasks ?? []), ...(me.shared_tasks_here ?? [])];
  const clues: any[] = lp.last_round_clues ?? [];
  const heard: any[] = lp.heard_whispers ?? [];
  const tips: any[] = lp.anonymous_tips ?? [];
  const inbox: any[] = lp.impostor_chat_inbox ?? [];
  const extras = Object.entries(me).filter(([k]) => /bullets_left|vents_left|emergency_meetings_left/.test(k));
  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(240px,1fr))", gap: 12 }}>
      <Card title="我" note={me.alive === false ? "你已出局" : roomName(view, me.room)}>
        <div className="row wrap" style={{ gap: 6, marginBottom: 10 }}>
          {r && <span className={`pill ${r.tone}`}>{r.zh}</span>}
          {extras.map(([k, v]) => (
            <span key={k} className="pill">
              {k.includes("bullets") ? "子弹" : k.includes("vents") ? "管道次数" : "紧急会议"} {String(v)}
            </span>
          ))}
          {Object.entries<number>(me.cooldowns ?? {})
            .filter(([k, v]) => v > 0 && k !== "emergency_meeting_global")
            .map(([k, v]) => (
              <span key={k} className="pill warn">
                {CD_ZH[k] ?? k} 冷却 {v}
              </span>
            ))}
        </div>
        <div className="col" style={{ gap: 5 }}>
          {tasks.map((t) => (
            <div key={t.task_id} className="row" style={{ gap: 8, fontSize: 12.5, opacity: t.completed ? 0.45 : 1 }}>
              <span style={{ width: 14, height: 14, borderRadius: 4, border: `1.5px solid ${t.completed ? "var(--live)" : "var(--line-2)"}`, background: t.completed ? "var(--live)" : "transparent", color: "#fff", fontSize: 10, display: "grid", placeItems: "center", flex: "none" }}>{t.completed ? "✓" : ""}</span>
              <span className="grow" style={{ textDecoration: t.completed ? "line-through" : undefined }}>
                {t.name}
              </span>
              <span className="muted">{roomName(view, t.room)}</span>
              {t.is_fake && <span className="pill" style={{ height: 18, fontSize: 10 }}>伪装</span>}
              {t.is_visual_scan && <span className="pill info" style={{ height: 18, fontSize: 10 }}>自证</span>}
            </div>
          ))}
        </div>
      </Card>
      <Card title="见闻" note="只有你知道">
        <div className="col" style={{ gap: 8 }}>
          {clues.map((c, i) => (
            <Line key={`cl${i}`} icon="目击" text={c.text} />
          ))}
          {heard.map((w, i) => (
            <Line key={`h${i}`} icon="低语" who={seatMap.get(w.from_seat_id)} text={w.text} />
          ))}
          {inbox.map((w, i) => (
            <Line key={`i${i}`} icon="密聊" tone="danger" who={seatMap.get(w.from_seat_id)} text={w.text} />
          ))}
          {tips.map((t, i) => (
            <Line key={`t${i}`} icon="匿名" tone="vio" text={typeof t === "string" ? t : t.message ?? t.text} />
          ))}
          {lp.lights_blinded && <Line icon="断电" text="灯灭了，你只能看到人影。" />}
          {!clues.length && !heard.length && !inbox.length && !tips.length && !lp.lights_blinded && <span className="muted" style={{ fontSize: 12.5 }}>暂时没什么发现</span>}
        </div>
      </Card>
    </div>
  );
}

function Card({ title, note, children }: { title: string; note?: string; children: React.ReactNode }) {
  return (
    <div className="panel" style={{ borderRadius: 20, padding: 14 }}>
      <div className="row between" style={{ marginBottom: 10 }}>
        <b style={{ fontSize: 13 }}>{title}</b>
        {note && (
          <span className="muted" style={{ fontSize: 11.5 }}>
            {note}
          </span>
        )}
      </div>
      {children}
    </div>
  );
}

function Line({ icon, who, text, tone, extra }: { icon: string; who?: SeatInfo; text: string; tone?: string; extra?: string }) {
  return (
    <div className="row" style={{ gap: 8, alignItems: "flex-start", fontSize: 12.8, lineHeight: 1.55 }}>
      <span className={`pill ${tone ?? ""}`} style={{ height: 19, fontSize: 10.5, flex: "none", marginTop: 1 }}>
        {icon}
      </span>
      <div className="grow" style={{ color: tone === "danger" ? "var(--danger)" : tone === "vio" ? "var(--vent)" : undefined }}>
        {who && <b style={{ color: who.avatar_color, marginRight: 6 }}>{who.display_name}</b>}
        {text}
        {extra && <span className="muted"> · {extra}</span>}
      </div>
    </div>
  );
}

function UnknownTray({ view, seats }: { view: ViewProjection; seats: SeatInfo[] }) {
  const me = view.private_state.self?.seat_id;
  const lp = view.private_state.local_perception ?? {};
  const seen = new Set<string>([me, ...(lp.room_occupants ?? [])]);
  for (const r of Object.values<any>(lp.cam_snapshot?.rooms ?? {})) for (const s of r.occupants_end ?? []) seen.add(s);
  const unknown = seats.filter((s) => !seen.has(s.seat_id) && !isDead(view, s.seat_id));
  if (!unknown.length) return null;
  return (
    <div className="row glass" style={{ position: "absolute", right: 16, bottom: 14, gap: 8, padding: "6px 12px 6px 10px", borderRadius: 999 }}>
      <span className="muted" style={{ fontSize: 11.5 }}>
        位置未知
      </span>
      <span className="avatar-stack">
        {unknown.map((s) => (
          <span key={s.seat_id} style={{ opacity: 0.6 }}>
            <Avatar name={s.display_name} color={s.avatar_color} size="sm" />
          </span>
        ))}
      </span>
    </div>
  );
}

/* game over: one collapsible strip above the board, so the ship stays fully visible */
function FinalStrip({ view, seats }: { view: ViewProjection; seats: SeatInfo[] }) {
  const roles = view.public_board.final_roles ?? {};
  const winners: string[] = view.public_board.outcome?.winner_seats ?? [];
  const [open, setOpen] = useState(true);
  return (
    <motion.div layout transition={spring.fluid} className="panel" style={{ flex: "none", borderRadius: 14, padding: "10px 14px", borderTop: "3px solid var(--accent)" }}>
      <div className="row" style={{ gap: 12 }}>
        <span className="serif" style={{ fontSize: 17, fontWeight: 500, flex: "none" }}>
          身份揭晓
        </span>
        <span className="dim ellipsis grow" style={{ fontSize: 12.5 }} title={view.public_board.outcome?.reason}>
          {view.public_board.outcome?.reason}
        </span>
        <button className="btn ghost xs" onClick={() => setOpen(!open)}>
          {open ? "收起" : "展开"}
        </button>
      </div>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={spring.fluid} style={{ overflow: "hidden" }}>
            <Cascade className="row" style={{ gap: 8, paddingTop: 10, overflowX: "auto" }}>
              {seats.map((s) => {
                const r = ROLE[roles[s.seat_id]?.role];
                const win = winners.includes(s.seat_id);
                return (
                  <CascadeItem key={s.seat_id}>
                    <motion.div
                      initial={{ rotateX: 90 }}
                      animate={{ rotateX: 0 }}
                      transition={{ ...spring.bouncy, delay: 0.1 }}
                      className="row"
                      style={{ gap: 7, padding: "5px 10px 5px 5px", borderRadius: 999, border: `1px solid ${win ? "var(--accent)" : "var(--line)"}`, background: win ? "#fbf3ee" : "#fff", whiteSpace: "nowrap", transformPerspective: 500 }}
                    >
                      <Avatar name={s.display_name} color={s.avatar_color} size="sm" dead={isDead(view, s.seat_id)} />
                      <span style={{ fontSize: 12.5, fontWeight: 500 }}>{s.display_name}</span>
                      <span className={`pill ${r?.tone ?? ""}`} style={{ height: 19 }}>
                        {r?.zh ?? roles[s.seat_id]?.role ?? "?"}
                      </span>
                      {win && <span style={{ fontSize: 11, color: "var(--accent-deep)" }}>胜</span>}
                    </motion.div>
                  </CascadeItem>
                );
              })}
            </Cascade>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}
