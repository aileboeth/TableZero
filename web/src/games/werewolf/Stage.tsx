import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { SeatProgress } from "../../shell/api/matchFeed";
import type { DomainEvent, Presence, SeatInfo, Thought, ViewProjection } from "../../shell/api/types";
import type { StageProps } from "../../shell/stage/registry";
import { useSpeakingSeat } from "../../shell/ui/audio";
import { Avatar, SpeakingWave } from "../../shell/ui/kit";
import { LiveDraft, hasDraft } from "../../shell/ui/LiveDraft";
import { Bar, Cascade, CascadeItem, Odometer, Toggle, spring } from "../../shell/ui/motion";
import {
  CAUSE_ZH,
  PRESET_ZH,
  ROLE,
  VOTE_KIND_ZH,
  WIN_COND_ZH,
  fmtSeat,
  formatRoleRecipe,
  isDead,
  seatNo,
  seatRole,
} from "./labels";
import { RoleGlyph, SheriffBadgeIcon, VillageTable } from "./VillageTable";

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

interface CurtainNotice {
  seq: number;
  title: string;
  detail: string;
  tone: "danger" | "warn" | "live" | "vio";
}

function deriveCurtain(e: DomainEvent, view: ViewProjection | null, seats: SeatInfo[]): CurtainNotice | null {
  const p = e.payload ?? {};
  switch (e.event_type) {
    case "werewolf.dawn_announced": {
      const deaths: string[] = p.deaths ?? p.dead_seats ?? p.night_deaths ?? [];
      if (Array.isArray(deaths) && deaths.length > 0) {
        return {
          seq: e.event_seq,
          title: "天亮了 · 昨夜倒牌",
          detail: `${deaths.map((sid) => fmtSeat(view, seats, sid)).join("、")} 倒在了夜里`,
          tone: "danger",
        };
      }
      return {
        seq: e.event_seq,
        title: "天亮了 · 昨夜平安夜",
        detail: "黎明破晓，昨夜无人阵亡",
        tone: "live",
      };
    }
    case "werewolf.wolf_exploded": {
      const who = fmtSeat(view, seats, p.seat_id ?? e.actor_seat_id);
      return {
        seq: e.event_seq,
        title: "狼人自爆掀桌",
        detail: `${who} 翻牌自爆，今日发言与公投立即中止，直接入夜`,
        tone: "danger",
      };
    }
    case "werewolf.hunter_shot": {
      if (!p.target) return null;
      return {
        seq: e.event_seq,
        title: "猎人发动技能",
        detail: `${fmtSeat(view, seats, p.seat_id ?? e.actor_seat_id)} 开枪带走了 ${fmtSeat(view, seats, p.target)}`,
        tone: "warn",
      };
    }
    case "werewolf.idiot_revealed": {
      return {
        seq: e.event_seq,
        title: "白痴翻牌免死",
        detail: `${fmtSeat(view, seats, p.seat_id ?? e.actor_seat_id)} 亮出白痴身份免于放逐，后续失去投票权`,
        tone: "vio",
      };
    }
    case "werewolf.sheriff_elected": {
      if (!p.sheriff_seat && !p.winner) return null;
      return {
        seq: e.event_seq,
        title: "警长诞生",
        detail: `${fmtSeat(view, seats, p.sheriff_seat ?? p.winner)} 当选警长（拥有 1.5 票放逐权重与归票位）`,
        tone: "warn",
      };
    }
    default:
      return null;
  }
}

export function WerewolfStage(props: StageProps) {
  const { view, seats, viewer } = props;
  const { ref: boxRef, w: boxW } = useBoxWidth();
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);
  const god = viewer === "god" && !!view?.private_state?.all_seats;

  // Ephemeral dramatic curtain banner on live key transitions
  const [curtain, setCurtain] = useState<CurtainNotice | null>(null);
  const lastSeenSeq = useRef<number | null>(null);
  useEffect(() => {
    const last = props.events.length ? props.events[props.events.length - 1].event_seq : 0;
    if (lastSeenSeq.current === null) {
      lastSeenSeq.current = last;
      return;
    }
    const prev = lastSeenSeq.current;
    lastSeenSeq.current = Math.max(prev, last);
    if (!props.live || last <= prev) return;
    const fresh = props.events.filter((e) => e.event_seq > prev);
    for (let i = fresh.length - 1; i >= 0; i--) {
      const notice = deriveCurtain(fresh[i], view, seats);
      if (notice) {
        setCurtain(notice);
        const timer = window.setTimeout(() => {
          setCurtain((cur) => (cur?.seq === notice.seq ? null : cur));
        }, 3400);
        return () => window.clearTimeout(timer);
      }
    }
  }, [props.events, props.live, seats, view]);

  if (!view) return <div className="empty">等待暗夜圆桌落座…</div>;

  const pb = view.public_board ?? {};
  const phase = view.phase_id ?? "";
  const isNight = pb.time_of_day === "night";
  const over = phase === "game_over" || phase === "post_game_chat" || !!pb.final_roles || !!pb.outcome;
  const comments: any[] =
    pb.post_game_comments ??
    props.events.filter((e) => e.event_type === "werewolf.post_game_comment").map((e) => e.payload);
  const afterParty = phase === "post_game_chat" || comments.length > 0;
  const stacked = boxW < 920;

  const aliveCount = Array.isArray(pb.alive_seats)
    ? pb.alive_seats.length
    : seats.filter((s) => !isDead(view, s.seat_id)).length;
  const presetLabel = PRESET_ZH[pb.preset_id] ?? pb.preset_id ?? "标准圆桌";
  const winLabel = WIN_COND_ZH[pb.win_condition] ?? "";
  const recipe = formatRoleRecipe(pb.role_counts);
  const effects: Array<{ key: string; label: string; desc?: string }> = (pb.active_effects ?? []).map((ef: any, i: number) =>
    typeof ef === "string"
      ? { key: `ef-${i}`, label: ef }
      : { key: ef.effect_id ?? `ef-${i}`, label: ef.label ?? ef.effect_id ?? "神谕效果", desc: ef.description },
  );

  const tableBox = (flex: string, compact = false) => (
    <motion.div
      layout
      transition={spring.fluid}
      className="panel"
      style={{
        flex,
        minHeight: 0,
        minWidth: 0,
        borderRadius: 16,
        padding: compact ? 4 : 8,
        position: "relative",
        overflow: "hidden",
        background: isNight ? "#edebe1" : "var(--bg-0)",
        borderColor: isNight ? "#d5d2c4" : "var(--line)",
        boxShadow: "none",
      }}
    >
      <VillageTable
        view={view}
        viewer={viewer}
        seats={seats}
        presences={props.presences}
        pendingActions={props.pendingActions}
        focusSeat={props.focusSeat}
        onFocusSeat={props.onFocusSeat}
        reveal={props.reveal}
      />

      {/* Live curtain toast */}
      <AnimatePresence>
        {curtain && (
          <motion.div
            key={curtain.seq}
            initial={{ opacity: 0, y: -14, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -10 }}
            transition={spring.bouncy}
            className="panel"
            style={{
              position: "absolute",
              left: "50%",
              top: 16,
              translateX: "-50%",
              zIndex: 7,
              padding: "10px 16px",
              borderRadius: 12,
              background: "#ffffff",
              borderTop: `3px solid ${
                curtain.tone === "danger"
                  ? "var(--danger)"
                  : curtain.tone === "live"
                    ? "var(--live)"
                    : curtain.tone === "vio"
                      ? "var(--vent)"
                      : "var(--accent)"
              }`,
              boxShadow: "var(--shadow-2)",
              maxWidth: "86%",
              textAlign: "center",
            }}
          >
            <div className="serif" style={{ fontSize: 15, fontWeight: 600, color: "var(--tx-0)" }}>
              {curtain.title}
            </div>
            <div className="dim" style={{ fontSize: 12.5, marginTop: 2 }}>
              {curtain.detail}
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {god && Object.keys(props.pendingActions ?? {}).length > 0 && !compact && (
        <div className="muted" style={{ position: "absolute", right: 14, bottom: 10, fontSize: 11 }}>
          虚线箭头 = 已提交待结算意向
        </div>
      )}
    </motion.div>
  );

  return (
    <div
      ref={boxRef}
      style={{
        height: "100%",
        minHeight: 0,
        display: "flex",
        flexDirection: "column",
        gap: 10,
        padding: "12px 14px",
        background: isNight ? "#f4f2ea" : "transparent",
        transition: "background-color 0.35s ease",
      }}
    >
      {/* Editorial Top Status Strip */}
      <div className="row wrap" style={{ gap: 8, flex: "none", alignItems: "center" }}>
        <div
          className="glass row"
          style={{
            padding: "6px 14px",
            borderRadius: 16,
            gap: 8,
            background: isNight ? "#ebe8dc" : "var(--surface)",
            borderColor: isNight ? "#d5d2c4" : "var(--line)",
          }}
        >
          <span
            style={{
              width: 8,
              height: 8,
              borderRadius: "50%",
              background: isNight ? "#5d6a78" : over ? "var(--accent)" : "#d97757",
              display: "inline-block",
            }}
          />
          <span className="serif" style={{ fontSize: 13.5, fontWeight: 600 }}>
            {pb.round ? `第 ${pb.round} ${isNight ? "夜" : over ? "局" : "天"}` : "开局准备"}
          </span>
          <span className="muted" style={{ fontSize: 12 }}>
            · {view.phase_label ?? pb.phase_label}
          </span>
        </div>

        <div className="glass row" style={{ padding: "6px 13px", borderRadius: 16, gap: 8 }}>
          <span className="muted" style={{ fontSize: 12 }}>
            配板
          </span>
          <span style={{ fontSize: 12.5, fontWeight: 600 }}>{presetLabel}</span>
          {recipe && (
            <span className="muted" style={{ fontSize: 11.5 }}>
              ({recipe})
            </span>
          )}
          {winLabel && (
            <span className="pill" style={{ height: 20, fontSize: 11 }}>
              {winLabel}
            </span>
          )}
        </div>

        <div className="glass row" style={{ padding: "6px 13px", borderRadius: 16, gap: 7 }}>
          <span className="muted" style={{ fontSize: 12 }}>
            存活
          </span>
          <Odometer value={aliveCount} size={16} style={{ fontWeight: 700 }} />
          <span className="muted num" style={{ fontSize: 12 }}>
            /{seats.length}
          </span>
        </div>

        {pb.sheriff_seat && (
          <div className="glass row" style={{ padding: "5px 12px", borderRadius: 16, gap: 6, borderColor: "#e2cfa5", background: "#fdfaf2" }}>
            <SheriffBadgeIcon size={15} />
            <span style={{ fontSize: 12, fontWeight: 600, color: "#8a5a14" }}>
              警长：{fmtSeat(view, seats, pb.sheriff_seat)}
            </span>
          </div>
        )}

        {effects.map((ef) => (
          <span
            key={ef.key}
            className="pill vio"
            title={ef.desc ?? ef.label}
            style={{ height: 30, padding: "0 12px", fontSize: 12 }}
          >
            神谕 · {ef.label}
          </span>
        ))}
      </div>

      {over && <FinalStrip view={view} seats={seats} />}

      {/* Main Split Stage: Council Round Table + Dynamic Theater Panel */}
      <LayoutGroup>
        <div style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: stacked ? "column" : "row", gap: 12 }}>
          {afterParty ? (
            <>
              {tableBox(stacked ? "0 0 36%" : "0 0 42%", true)}
              <AfterPartyPanel
                view={view}
                seats={seats}
                comments={comments}
                pending={props.pendingActions}
                presences={props.presences}
                progress={props.progress ?? {}}
              />
            </>
          ) : isNight ? (
            <>
              {tableBox(stacked ? "0 0 42%" : "0 0 46%", stacked)}
              <NightTheater
                view={view}
                seats={seats}
                seatMap={seatMap}
                god={god}
                reveal={props.reveal}
                thoughts={props.thoughts ?? []}
                events={props.events}
                progress={props.progress ?? {}}
                presences={props.presences}
              />
            </>
          ) : (
            <>
              {tableBox(stacked ? "0 0 40%" : "0 0 45%", stacked)}
              <DayCouncilTheater
                view={view}
                seats={seats}
                seatMap={seatMap}
                god={god}
                reveal={props.reveal}
                pending={props.pendingActions}
                thoughts={props.thoughts ?? []}
                events={props.events}
                progress={props.progress ?? {}}
              />
            </>
          )}
        </div>
      </LayoutGroup>
    </div>
  );
}

/* ───────────── Night Theater (God full omniscience OR Seat private dossier) ───────────── */
function NightTheater({
  view,
  seats,
  seatMap,
  god,
  reveal,
  thoughts,
  events,
  progress,
  presences,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
  god: boolean;
  reveal: boolean;
  thoughts: Thought[];
  events: DomainEvent[];
  progress: Record<string, SeatProgress>;
  presences: Record<string, Presence>;
}) {
  const pb = view.public_board ?? {};
  const ps = view.private_state ?? {};
  const [tab, setTab] = useState<"night" | "history">("night");
  const [showOS, setShowOS] = useState(true);

  const wolfChats: any[] = useMemo(() => {
    const raw = ps.wolf_chat ?? [];
    return raw.filter((c: any) => !c.round || c.round === pb.round);
  }, [ps.wolf_chat, pb.round]);

  // Pair wolf_chat messages with thoughts submitted in night_wolf_discuss
  const wolfThoughtMap = useMemo(() => {
    const out = new Map<number, string>();
    if (!god || !thoughts.length) return out;
    const used = new Set<number>();
    wolfChats.forEach((c, idx) => {
      const t = thoughts.find(
        (x) =>
          x.seat_id === c.seat_id &&
          x.round_no === (c.round ?? pb.round) &&
          /wolf_discuss/.test(x.phase_id) &&
          !used.has(x.event_seq),
      );
      if (t) {
        used.add(t.event_seq);
        out.set(idx, t.inner_thought);
      }
    });
    return out;
  }, [god, thoughts, wolfChats, pb.round]);

  const nightThoughts = useMemo(
    () =>
      god
        ? thoughts
            .filter((t) => t.round_no === pb.round && /night_/.test(t.phase_id) && !/wolf_discuss/.test(t.phase_id))
            .slice()
            .reverse()
        : [],
    [god, thoughts, pb.round],
  );

  const thinkingSeats = seats.filter((s) => hasDraft(progress[s.seat_id]));
  const ni = ps.night_intentions ?? {};

  return (
    <motion.div
      layout
      initial={{ opacity: 0, x: 20 }}
      animate={{ opacity: 1, x: 0 }}
      transition={spring.fluid}
      className="panel"
      style={{
        flex: "1 1 0",
        minWidth: 0,
        minHeight: 0,
        display: "flex",
        flexDirection: "column",
        borderRadius: 16,
        padding: "15px 18px",
        background: "#fbfaf6",
        borderTop: "3px solid #5d6a78",
      }}
    >
      <div className="row wrap" style={{ gap: 10, marginBottom: 12, flex: "none", alignItems: "center" }}>
        <span className="serif" style={{ fontSize: 20, fontWeight: 600 }}>
          {god ? "暗夜帷幕 · 上帝全知台" : "暗夜帷幕 · 席位手札"}
        </span>
        <span className="grow" />
        {god && tab === "night" && (wolfThoughtMap.size > 0 || nightThoughts.length > 0) && (
          <label className="row" style={{ gap: 6, fontSize: 12 }}>
            <Toggle checked={showOS} onChange={setShowOS} /> 内心 OS
          </label>
        )}
        <div className="row glass" style={{ padding: 2, borderRadius: 999, gap: 2 }}>
          <TabPill active={tab === "night"} onClick={() => setTab("night")}>
            {god ? "今夜行动" : "我的底牌"}
          </TabPill>
          <TabPill active={tab === "history"} onClick={() => setTab("history")}>
            白天记录
          </TabPill>
        </div>
      </div>

      {tab === "history" ? (
        <div className="scroll" style={{ flex: 1, minHeight: 0 }}>
          <CouncilStream
            view={view}
            seats={seats}
            seatMap={seatMap}
            god={god}
            reveal={reveal}
            showOS={showOS}
            thoughts={thoughts}
            events={events}
          />
          <VoteHistoryList view={view} seats={seats} seatMap={seatMap} />
        </div>
      ) : god ? (
        <div className="col scroll" style={{ gap: 12, flex: 1, minHeight: 0 }}>
          {/* God Night Operations Summary Grid */}
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(175px, 1fr))", gap: 8 }}>
            <NightOpCard
              title="狼队刀口"
              color="#b5453a"
              role="werewolf"
              value={
                ni.wolf_target
                  ? fmtSeat(view, seats, ni.wolf_target)
                  : Object.keys(ni.wolf_votes ?? {}).length > 0
                    ? Object.entries<string | null>(ni.wolf_votes)
                        .map(([w, t]) => `${seatNo(view, seats, w)}→${t ? `${seatNo(view, seats, t)}号` : "空"}`)
                        .join(" ")
                    : "商议 / 待落刀"
              }
            />
            <NightOpCard
              title="守卫守护"
              color="#4a7873"
              role="guard"
              value={ni.guard_target ? fmtSeat(view, seats, ni.guard_target) : ni.guard_target === null && pb.phase_id !== "night_guard" ? "未守护 / 无守卫" : "待行动"}
            />
            <NightOpCard
              title="预言家查验"
              color="#3e6a99"
              role="seer"
              value={(() => {
                const sc = ni.seer_check;
                if (!sc) {
                  const last = (ps.seer_history ?? []).find((h: any) => h.round === pb.round);
                  if (last) return `${fmtSeat(view, seats, last.target)} (${last.result === "werewolf" ? "查杀" : "金水"})`;
                  return "待查验";
                }
                if (typeof sc === "string") return fmtSeat(view, seats, sc);
                return `${fmtSeat(view, seats, sc.target)}${sc.result ? ` · ${sc.result === "werewolf" ? "查杀" : "金水"}` : ""}`;
              })()}
            />
            <NightOpCard
              title="女巫用药"
              color="#7b6ba8"
              role="witch"
              value={
                ni.witch_action === "save"
                  ? `解药救 ${fmtSeat(view, seats, ni.witch_target ?? ni.wolf_target)}`
                  : ni.witch_action === "poison"
                    ? `毒药毒 ${fmtSeat(view, seats, ni.witch_target)}`
                    : ni.witch_action === "pass"
                      ? "今夜不用药"
                      : (() => {
                          const pots = Object.values<any>(ps.potions ?? {});
                          if (!pots.length) return "无女巫";
                          const p0 = pots[0];
                          return `解${p0.has_antidote ? "在" : "无"} · 毒${p0.has_poison ? "在" : "无"}`;
                        })()
              }
            />
          </div>

          {/* Live streaming reasoning / drafts */}
          <AnimatePresence initial={false}>
            {thinkingSeats.map((s) => (
              <LiveDraft key={`ndraft-${s.seat_id}`} seat={s} progress={progress[s.seat_id]} />
            ))}
          </AnimatePresence>

          {/* Wolf Conspiracy Channel */}
          <div className="panel" style={{ padding: "12px 14px", borderRadius: 14, background: "#ffffff" }}>
            <div className="row between" style={{ marginBottom: 8 }}>
              <span className="row" style={{ gap: 6, fontWeight: 600, fontSize: 13, color: "#b5453a" }}>
                <RoleGlyph role="werewolf" size={15} color="#b5453a" />
                狼频夜间密谋（第 {pb.round} 夜）
              </span>
              <span className="muted" style={{ fontSize: 11.5 }}>
                仅狼队与上帝可见
              </span>
            </div>
            {wolfChats.length > 0 ? (
              <div className="col" style={{ gap: 8 }}>
                {wolfChats.map((c, idx) => {
                  const s = seatMap.get(c.seat_id);
                  const inner = wolfThoughtMap.get(idx);
                  return (
                    <div key={`${c.seat_id}-${idx}`} className="row" style={{ gap: 9, alignItems: "flex-start" }}>
                      <Avatar name={s?.display_name ?? c.seat_id} color={s?.avatar_color ?? "#b5453a"} size="sm" />
                      <div style={{ flex: 1, background: "#fdf7f6", border: "1px solid #eedad6", borderRadius: "4px 12px 12px 12px", padding: "7px 11px" }}>
                        <div className="row wrap" style={{ gap: 6, fontSize: 11.5 }}>
                          <b style={{ color: "var(--tx-0)" }}>{fmtSeat(view, seats, c.seat_id)}</b>
                          {c.suggest_target && (
                            <span className="pill danger" style={{ height: 18, fontSize: 10.5 }}>
                              建议刀 → {fmtSeat(view, seats, c.suggest_target)}
                            </span>
                          )}
                        </div>
                        <div style={{ fontSize: 13, marginTop: 3, lineHeight: 1.55 }}>{c.message}</div>
                        {showOS && inner && (
                          <div
                            style={{
                              marginTop: 6,
                              padding: "5px 9px",
                              borderLeft: "2px solid var(--accent)",
                              background: "var(--bg-1)",
                              borderRadius: "0 7px 7px 0",
                              fontSize: 12,
                              color: "var(--tx-1)",
                            }}
                          >
                            <span className="serif" style={{ color: "var(--accent-deep)", marginRight: 6 }}>
                              心里
                            </span>
                            {inner}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="muted" style={{ fontSize: 12.5 }}>
                {Object.values(presences).some((p) => p.state === "thinking") ? "暗夜行动进行中…" : "今夜暂无狼队密聊记录（单狼或直接落刀）"}
              </div>
            )}
          </div>

          {/* Night God-only inner thoughts from Seer / Witch / Guard / Wolf kill */}
          {showOS && nightThoughts.length > 0 && (
            <div className="panel" style={{ padding: "12px 14px", borderRadius: 14, background: "#ffffff" }}>
              <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 8, color: "var(--tx-1)" }}>夜间神狼独白（内心 OS）</div>
              <div className="col" style={{ gap: 7 }}>
                {nightThoughts.map((t) => {
                  const r = seatRole(view, t.seat_id);
                  const rm = r ? ROLE[r] : undefined;
                  return (
                    <div
                      key={t.event_seq}
                      style={{
                        padding: "7px 10px",
                        borderRadius: 10,
                        background: "var(--bg-0)",
                        border: "1px solid var(--line)",
                        fontSize: 12.5,
                        lineHeight: 1.55,
                      }}
                    >
                      <div className="row" style={{ gap: 6, marginBottom: 3, fontSize: 11.5 }}>
                        <b>{fmtSeat(view, seats, t.seat_id)}</b>
                        {rm && reveal && (
                          <span className={`pill ${rm.tone}`} style={{ height: 18, fontSize: 10 }}>
                            {rm.zh}
                          </span>
                        )}
                      </div>
                      <div className="dim">{t.inner_thought}</div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="col scroll" style={{ gap: 12, flex: 1, minHeight: 0 }}>
          <SeatPrivateDossier view={view} seats={seats} seatMap={seatMap} />
        </div>
      )}
    </motion.div>
  );
}

function NightOpCard({ title, value, color, role }: { title: string; value: string; color: string; role: string }) {
  return (
    <div style={{ padding: "9px 11px", borderRadius: 12, background: "#ffffff", border: "1px solid var(--line)", borderLeft: `3px solid ${color}` }}>
      <div className="row" style={{ gap: 5, fontSize: 11.5, color: "var(--tx-2)", marginBottom: 4 }}>
        <RoleGlyph role={role} size={13} color={color} />
        <span>{title}</span>
      </div>
      <div style={{ fontSize: 13, fontWeight: 600, color: "var(--tx-0)" }} className="ellipsis" title={value}>
        {value}
      </div>
    </div>
  );
}

/* ───────────── Day / Sheriff / Last Words Council Theater ───────────── */
function DayCouncilTheater({
  view,
  seats,
  seatMap,
  god,
  reveal,
  pending,
  thoughts,
  events,
  progress,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
  god: boolean;
  reveal: boolean;
  pending: StageProps["pendingActions"];
  thoughts: Thought[];
  events: DomainEvent[];
  progress: Record<string, SeatProgress>;
}) {
  const pb = view.public_board ?? {};
  const phase = view.phase_id ?? "";
  const isVotePhase = /vote/.test(phase);
  const [tab, setTab] = useState<"speeches" | "votes" | "me">("speeches");
  const [showOS, setShowOS] = useState(true);

  const order: string[] = pb.speaking_order ?? [];
  const cur: string | null = pb.current_speaker ?? null;
  const quitSet = new Set<string>(pb.quit_candidates ?? []);

  // Any seat currently streaming a live draft (God view)
  const activeDraftSeats = useMemo(() => {
    return seats
      .map((s) => s.seat_id)
      .filter((sid) => hasDraft(progress[sid]))
      .sort((a, b) => (a === cur ? -1 : b === cur ? 1 : 0));
  }, [seats, progress, cur]);

  const latestVote = useMemo(() => {
    const vh: any[] = pb.vote_history ?? [];
    if (!vh.length) return null;
    const last = vh[vh.length - 1];
    return last?.round === pb.round ? last : null;
  }, [pb.vote_history, pb.round]);

  return (
    <motion.div
      layout
      initial={{ opacity: 0, x: 20 }}
      animate={{ opacity: 1, x: 0 }}
      transition={spring.fluid}
      className="panel"
      style={{
        flex: "1 1 0",
        minWidth: 0,
        minHeight: 0,
        display: "flex",
        flexDirection: "column",
        borderRadius: 16,
        padding: "15px 18px",
        background: "#ffffff",
        borderTop: "3px solid var(--accent)",
      }}
    >
      {/* Theater Header */}
      <div className="row wrap" style={{ gap: 10, marginBottom: 10, flex: "none", alignItems: "center" }}>
        <span className="serif" style={{ fontSize: 20, fontWeight: 600 }}>
          {view.phase_label ?? pb.phase_label ?? "圆桌议事"}
        </span>
        {pb.pk_candidates?.length > 0 && (
          <span className="pill warn">
            PK 台：{pb.pk_candidates.map((sid: string) => `${seatNo(view, seats, sid)}号`).join("、")}
          </span>
        )}
        <span className="grow" />
        {god && tab === "speeches" && thoughts.length > 0 && (
          <label className="row" style={{ gap: 6, fontSize: 12 }} title="在公开发言下方同步展示该玩家的内心 OS">
            <Toggle checked={showOS} onChange={setShowOS} /> 对照内心 OS
          </label>
        )}
        <div className="row glass" style={{ padding: 2, borderRadius: 999, gap: 2 }}>
          <TabPill active={tab === "speeches"} onClick={() => setTab("speeches")}>
            发言剧场
          </TabPill>
          <TabPill active={tab === "votes"} onClick={() => setTab("votes")}>
            唱票记录 {(pb.vote_history?.length ?? 0) > 0 ? `(${pb.vote_history.length})` : ""}
          </TabPill>
          {!god && (
            <TabPill active={tab === "me"} onClick={() => setTab("me")}>
              我的手札
            </TabPill>
          )}
        </div>
      </div>

      {/* Speaking Order Strip */}
      {order.length > 0 && tab === "speeches" && (
        <div className="row wrap" style={{ gap: 7, marginBottom: 10, paddingBottom: 10, borderBottom: "1px solid var(--line)", flex: "none" }}>
          <span className="muted" style={{ fontSize: 11.5, marginRight: 2 }}>
            发言序
          </span>
          {order.map((sid, idx) => {
            const s = seatMap.get(sid);
            const isCur = cur === sid;
            const hasQuit = quitSet.has(sid);
            const isSheriffTail = idx === order.length - 1 && pb.sheriff_seat === sid && /day_speech/.test(phase);
            return (
              <div
                key={`${sid}-${idx}`}
                className="row"
                style={{
                  position: "relative",
                  gap: 4,
                  padding: "3px 8px 3px 4px",
                  borderRadius: 999,
                  border: `1px solid ${isCur ? "var(--accent)" : "var(--line)"}`,
                  background: isCur ? "#fbf3ee" : "var(--bg-0)",
                  opacity: hasQuit ? 0.45 : 1,
                }}
              >
                <Avatar name={s?.display_name ?? sid} color={s?.avatar_color ?? "#888"} size="sm" />
                <span className="mono" style={{ fontSize: 11, fontWeight: isCur ? 700 : 500 }}>
                  {seatNo(view, seats, sid)}号
                </span>
                {isSheriffTail && (
                  <span style={{ fontSize: 10, color: "#8a5a14", fontWeight: 600 }}>归票</span>
                )}
                {hasQuit && <span style={{ fontSize: 10, color: "var(--tx-2)" }}>退水</span>}
              </div>
            );
          })}
        </div>
      )}

      {/* Vote submission progress in God view during vote phases */}
      {isVotePhase && god && Object.keys(pending ?? {}).length > 0 && (
        <div className="row wrap" style={{ gap: 6, marginBottom: 10, fontSize: 12, flex: "none" }}>
          <span className="muted">已落票（待开票）：</span>
          {Object.entries(pending ?? {}).map(([sid, act]) => {
            if (!act) return null;
            const tgt = act.payload?.target as string | null | undefined;
            return (
              <span key={sid} className="pill" style={{ height: 22, fontSize: 11 }}>
                {seatNo(view, seats, sid)}号 → {tgt ? `${seatNo(view, seats, tgt)}号` : "弃票"}
              </span>
            );
          })}
        </div>
      )}

      {/* Scrollable Theater Content */}
      <div className="col scroll" style={{ gap: 10, flex: 1, minHeight: 0 }}>
        {tab === "me" && !god ? (
          <SeatPrivateDossier view={view} seats={seats} seatMap={seatMap} />
        ) : tab === "votes" ? (
          <VoteHistoryList view={view} seats={seats} seatMap={seatMap} emptyHint="本局尚未产生唱票结果" />
        ) : (
          <>
            {/* Live drafts while thinking (God only) */}
            <AnimatePresence initial={false}>
              {activeDraftSeats.map((sid) => (
                <LiveDraft key={`cdraft-${sid}`} seat={seatMap.get(sid)} progress={progress[sid]} compact={sid !== cur} />
              ))}
            </AnimatePresence>

            {/* Show latest round tally inline when in vote/PK/exile context */}
            {latestVote && /pk|vote|last_words|hunter|handover/.test(phase) && (
              <div style={{ paddingBottom: 10, borderBottom: "1px solid var(--line)" }}>
                <SingleVoteCard item={latestVote} view={view} seats={seats} seatMap={seatMap} />
              </div>
            )}

            <CouncilStream
              view={view}
              seats={seats}
              seatMap={seatMap}
              god={god}
              reveal={reveal}
              showOS={showOS}
              thoughts={thoughts}
              events={events}
            />
          </>
        )}
      </div>
    </motion.div>
  );
}

interface UtteranceItem {
  key: string;
  round: number;
  phase_id: string;
  tagLabel: string;
  tagTone?: string;
  seat_id: string;
  text: string;
  callVoteTarget?: string | null;
  quitCampaign?: boolean;
  shotTarget?: string | null;
  exploded?: boolean;
  seqHint: number;
}

function CouncilStream({
  view,
  seats,
  seatMap,
  god,
  reveal,
  showOS,
  thoughts,
  events,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
  god: boolean;
  reveal: boolean;
  showOS: boolean;
  thoughts: Thought[];
  events: DomainEvent[];
}) {
  const speaking = useSpeakingSeat();
  const pb = view.public_board ?? {};

  // Build chronological list of public utterances from public_board + domain events
  const items: UtteranceItem[] = useMemo(() => {
    const out: UtteranceItem[] = [];
    const seen = new Set<string>();

    // Prefer rich event stream when available so sheriff_speech, day_speech, last_words, hunter_shot, wolf_exploded stay in exact event_seq order
    for (const e of events) {
      const p = e.payload ?? {};
      const sid = p.seat_id ?? e.actor_seat_id;
      if (!sid) continue;
      if (e.event_type === "werewolf.sheriff_speech") {
        const txt = String(p.speech ?? "").trim();
        if (!txt && !p.quit_campaign) continue;
        const sig = `sp|${e.round_no}|${e.phase_id}|${sid}|${txt}`;
        seen.add(sig);
        out.push({
          key: `ev-${e.event_seq}`,
          round: e.round_no,
          phase_id: e.phase_id,
          tagLabel: e.phase_id === "sheriff_pk_speech" ? "警长 PK 演说" : "竞选演说",
          tagTone: "info",
          seat_id: sid,
          text: txt || "（宣布退水）",
          quitCampaign: !!p.quit_campaign,
          seqHint: e.event_seq,
        });
      } else if (e.event_type === "werewolf.day_speech") {
        const txt = String(p.speech ?? "").trim();
        if (!txt) continue;
        const sig = `sp|${e.round_no}|${e.phase_id}|${sid}|${txt}`;
        seen.add(sig);
        out.push({
          key: `ev-${e.event_seq}`,
          round: e.round_no,
          phase_id: e.phase_id,
          tagLabel: e.phase_id === "day_pk_speech" ? "PK 台答辩" : `第 ${e.round_no} 天发言`,
          seat_id: sid,
          text: txt,
          callVoteTarget: p.call_vote_target ?? null,
          seqHint: e.event_seq,
        });
      } else if (e.event_type === "werewolf.last_words") {
        const txt = String(p.words ?? p.speech ?? "").trim();
        if (!txt) continue;
        const sig = `lw|${e.round_no}|${sid}|${txt}`;
        seen.add(sig);
        out.push({
          key: `ev-${e.event_seq}`,
          round: e.round_no,
          phase_id: e.phase_id,
          tagLabel: "临终遗言",
          tagTone: "warn",
          seat_id: sid,
          text: txt,
          seqHint: e.event_seq,
        });
      } else if (e.event_type === "werewolf.hunter_shot") {
        const txt = String(p.words ?? "").trim();
        if (!txt && !p.target) continue;
        out.push({
          key: `ev-${e.event_seq}`,
          round: e.round_no,
          phase_id: e.phase_id,
          tagLabel: "猎枪发动",
          tagTone: "warn",
          seat_id: sid,
          text: txt || (p.target ? `开枪带走 ${fmtSeat(view, seats, p.target)}。` : "选择压枪不开枪。"),
          shotTarget: p.target ?? null,
          seqHint: e.event_seq,
        });
      } else if (e.event_type === "werewolf.wolf_exploded") {
        const txt = String(p.words ?? "").trim();
        out.push({
          key: `ev-${e.event_seq}`,
          round: e.round_no,
          phase_id: e.phase_id,
          tagLabel: "狼人自爆",
          tagTone: "danger",
          seat_id: sid,
          text: txt || "翻牌自爆，强行入夜！",
          exploded: true,
          seqHint: e.event_seq,
        });
      }
    }

    // Fallback/supplement from public_board.day_speeches & last_words_log (e.g. replay snapshot when events aren't all loaded)
    (pb.day_speeches ?? []).forEach((sp: any, i: number) => {
      const txt = String(sp.speech ?? "").trim();
      const sig = `sp|${sp.round}|${sp.phase_id}|${sp.seat_id}|${txt}`;
      if (seen.has(sig) || (!txt && !sp.quit_campaign)) return;
      seen.add(sig);
      const isSheriffSp = /sheriff/.test(sp.phase_id ?? "");
      out.push({
        key: `pb-sp-${i}`,
        round: sp.round ?? 1,
        phase_id: sp.phase_id ?? "day_speech",
        tagLabel: isSheriffSp ? "竞选演说" : sp.phase_id === "day_pk_speech" ? "PK 答辩" : `第 ${sp.round ?? 1} 天发言`,
        tagTone: isSheriffSp ? "info" : undefined,
        seat_id: sp.seat_id,
        text: txt || "（宣布退水）",
        callVoteTarget: sp.call_vote_target ?? null,
        quitCampaign: !!sp.quit_campaign,
        seqHint: 10000 + i,
      });
    });

    (pb.last_words_log ?? []).forEach((lw: any, i: number) => {
      const txt = String(lw.words ?? "").trim();
      const sig = `lw|${lw.round}|${lw.seat_id}|${txt}`;
      if (seen.has(sig) || !txt) return;
      seen.add(sig);
      out.push({
        key: `pb-lw-${i}`,
        round: lw.round ?? 1,
        phase_id: "last_words",
        tagLabel: "临终遗言",
        tagTone: "warn",
        seat_id: lw.seat_id,
        text: txt,
        seqHint: 20000 + i,
      });
    });

    return out.sort((a, b) => a.seqHint - b.seqHint);
  }, [events, pb.day_speeches, pb.last_words_log, seats, view]);

  // Pair each utterance with its corresponding God-only inner_thought
  const thoughtByKey = useMemo(() => {
    const map = new Map<string, string>();
    if (!god || !thoughts.length) return map;
    const used = new Set<number>();
    for (const item of items) {
      const match =
        thoughts.find(
          (t) =>
            !used.has(t.event_seq) &&
            t.seat_id === item.seat_id &&
            t.round_no === item.round &&
            t.phase_id === item.phase_id,
        ) ??
        thoughts.find(
          (t) =>
            !used.has(t.event_seq) &&
            t.seat_id === item.seat_id &&
            t.round_no === item.round &&
            !/night_|vote/.test(t.phase_id),
        );
      if (match && match.inner_thought) {
        used.add(match.event_seq);
        map.set(item.key, match.inner_thought);
      }
    }
    return map;
  }, [god, items, thoughts]);

  const latestKeyBySeat = useMemo(() => {
    const m = new Map<string, string>();
    for (const item of items) m.set(item.seat_id, item.key);
    return m;
  }, [items]);

  if (!items.length) {
    return (
      <div className="muted" style={{ fontSize: 13, padding: "12px 2px" }}>
        等待第一位玩家公开发言…
      </div>
    );
  }

  return (
    <div className="col" style={{ gap: 9 }}>
      <AnimatePresence initial={false}>
        {items
          .slice()
          .reverse()
          .map((item) => {
            const s = seatMap.get(item.seat_id);
            const role = seatRole(view, item.seat_id);
            const canSeeRole = (god && reveal) || view.viewer === item.seat_id || !!pb.final_roles || (pb.revealed_idiots ?? []).includes(item.seat_id);
            const rm = role && canSeeRole ? ROLE[role] : undefined;
            const inner = thoughtByKey.get(item.key);
            const isSheriff = pb.sheriff_seat === item.seat_id;

            return (
              <motion.div
                key={item.key}
                layout="position"
                initial={{ opacity: 0, y: -8, scale: 0.98 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                transition={spring.cascade}
                className="row"
                style={{ gap: 10, alignItems: "flex-start" }}
              >
                <Avatar name={s?.display_name ?? item.seat_id} color={s?.avatar_color ?? "#888"} size="sm" />
                <div
                  className="glass"
                  style={{
                    borderRadius: "4px 16px 16px 16px",
                    padding: "9px 13px",
                    flex: 1,
                    background: item.exploded ? "#fdf5f4" : "var(--surface)",
                    borderColor: item.exploded ? "#e7c1bc" : "var(--line)",
                  }}
                >
                  <div className="row wrap" style={{ gap: 6, fontSize: 11.5, alignItems: "center" }}>
                    <span className="mono" style={{ fontWeight: 700, color: "var(--tx-1)" }}>
                      {seatNo(view, seats, item.seat_id)}号
                    </span>
                    <b style={{ color: s?.avatar_color ?? "var(--tx-0)" }}>{s?.display_name ?? item.seat_id}</b>
                    {isSheriff && <SheriffBadgeIcon size={13} />}
                    {rm && (
                      <span className={`pill ${rm.tone}`} style={{ height: 18, fontSize: 10 }}>
                        {rm.zh}
                      </span>
                    )}
                    <span className={`pill ${item.tagTone ?? ""}`} style={{ height: 18, fontSize: 10.5 }}>
                      {item.tagLabel}
                    </span>
                    {item.quitCampaign && (
                      <span className="pill muted" style={{ height: 18, fontSize: 10.5 }}>
                        宣布退水
                      </span>
                    )}
                    {item.callVoteTarget && (
                      <span className="pill danger" style={{ height: 18, fontSize: 10.5 }}>
                        号票 → {fmtSeat(view, seats, item.callVoteTarget)}
                      </span>
                    )}
                    {item.shotTarget && (
                      <span className="pill warn" style={{ height: 18, fontSize: 10.5 }}>
                        枪指 → {fmtSeat(view, seats, item.shotTarget)}
                      </span>
                    )}
                    {speaking === item.seat_id && latestKeyBySeat.get(item.seat_id) === item.key && (
                      <SpeakingWave color={s?.avatar_color} />
                    )}
                  </div>

                  <div style={{ fontSize: 13.5, marginTop: 5, lineHeight: 1.65, color: "var(--tx-0)", whiteSpace: "pre-wrap" }}>
                    {item.text}
                  </div>

                  <AnimatePresence initial={false}>
                    {god && showOS && inner && (
                      <motion.div
                        initial={{ opacity: 0, height: 0 }}
                        animate={{ opacity: 1, height: "auto" }}
                        exit={{ opacity: 0, height: 0 }}
                        transition={spring.fluid}
                        style={{ overflow: "hidden" }}
                      >
                        <div
                          style={{
                            marginTop: 8,
                            padding: "6px 10px",
                            borderLeft: "2px solid var(--accent)",
                            background: "var(--bg-1)",
                            borderRadius: "0 8px 8px 0",
                            fontSize: 12.5,
                            lineHeight: 1.58,
                            color: "var(--tx-1)",
                          }}
                        >
                          <span className="serif" style={{ color: "var(--accent-deep)", marginRight: 6, fontWeight: 600 }}>
                            心里
                          </span>
                          {inner}
                        </div>
                      </motion.div>
                    )}
                  </AnimatePresence>
                </div>
              </motion.div>
            );
          })}
      </AnimatePresence>
    </div>
  );
}

/* ───────────── Vote History Ledger ───────────── */
function VoteHistoryList({
  view,
  seats,
  seatMap,
  emptyHint,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
  emptyHint?: string;
}) {
  const vh: any[] = view.public_board?.vote_history ?? [];
  if (!vh.length) {
    return emptyHint ? <div className="muted" style={{ fontSize: 13 }}>{emptyHint}</div> : null;
  }
  return (
    <div className="col" style={{ gap: 12, marginTop: emptyHint ? 0 : 12 }}>
      {vh
        .slice()
        .reverse()
        .map((item, idx) => (
          <SingleVoteCard key={`vh-${vh.length - idx}`} item={item} view={view} seats={seats} seatMap={seatMap} />
        ))}
    </div>
  );
}

function SingleVoteCard({
  item,
  view,
  seats,
  seatMap,
}: {
  item: any;
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
}) {
  const tallies: Record<string, number> = item.tallies ?? {};
  const votes: Record<string, string | null> = item.votes ?? {};
  const entries = Object.entries(tallies).sort((a, b) => b[1] - a[1]);
  const maxVotes = Math.max(1, ...entries.map(([, v]) => v));
  const abstainers = Object.entries(votes)
    .filter(([, t]) => t === null || t === "skip" || t === "")
    .map(([v]) => v);
  const kindZh = VOTE_KIND_ZH[item.kind] ?? item.kind ?? "投票结果";
  const isSheriffKind = /sheriff/.test(item.kind ?? "");

  return (
    <div className="panel" style={{ padding: "12px 14px", borderRadius: 14, background: "var(--surface-2)" }}>
      <div className="row wrap" style={{ gap: 8, marginBottom: 10, alignItems: "center" }}>
        <span className="serif" style={{ fontSize: 15.5, fontWeight: 600 }}>
          第 {item.round} 天 · {kindZh}
        </span>
        {item.anonymous && <span className="pill vio">迷雾匿票</span>}
        <span className="grow" />
        {item.result && item.result !== "tie" && seats.some((s) => s.seat_id === item.result) ? (
          <span className={`pill ${isSheriffKind ? "warn" : "danger"}`}>
            {isSheriffKind ? `当选警长：${fmtSeat(view, seats, item.result)}` : `放逐：${fmtSeat(view, seats, item.result)}`}
          </span>
        ) : (
          <span className="pill">{item.result === "tie" ? "平票待决" : "无人当选 / 平安日"}</span>
        )}
      </div>

      {entries.length > 0 ? (
        <div className="col" style={{ gap: 7 }}>
          {entries.map(([target, count]) => {
            const s = seatMap.get(target);
            const voters = item.anonymous
              ? []
              : Object.entries(votes)
                  .filter(([, t]) => t === target)
                  .map(([v]) => v);
            const formatted = Number.isInteger(count) ? String(count) : count.toFixed(1);
            return (
              <div key={target} className="row" style={{ gap: 8, alignItems: "center" }}>
                <span className="ellipsis" style={{ width: 108, fontSize: 12.5, fontWeight: 600 }}>
                  {fmtSeat(view, seats, target)}
                </span>
                <div className="grow">
                  <Bar
                    value={count / maxVotes}
                    height={9}
                    color={target === item.result ? (isSheriffKind ? "#b7791f" : "#b5453a") : s?.avatar_color ?? "#9c9a92"}
                  />
                </div>
                {!item.anonymous && voters.length > 0 && (
                  <span className="row wrap" style={{ gap: 3 }}>
                    {voters.map((v) => (
                      <span
                        key={v}
                        className="mono"
                        title={fmtSeat(view, seats, v)}
                        style={{
                          fontSize: 10.5,
                          padding: "1px 5px",
                          borderRadius: 999,
                          background: v === item.sheriff_seat ? "#fdf6e7" : "#ffffff",
                          border: `1px solid ${v === item.sheriff_seat ? "#d8b36a" : "var(--line)"}`,
                          color: v === item.sheriff_seat ? "#8a5a14" : "var(--tx-1)",
                        }}
                      >
                        {seatNo(view, seats, v)}号{v === item.sheriff_seat ? "·1.5" : ""}
                      </span>
                    ))}
                  </span>
                )}
                <span className="mono num" style={{ width: 32, textAlign: "right", fontSize: 12, fontWeight: 700 }}>
                  {formatted}
                </span>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="muted" style={{ fontSize: 12.5 }}>
          全员弃票
        </div>
      )}

      {!item.anonymous && abstainers.length > 0 && (
        <div className="muted" style={{ fontSize: 11.5, marginTop: 8 }}>
          弃票：{abstainers.map((v) => `${seatNo(view, seats, v)}号`).join("、")}
        </div>
      )}
    </div>
  );
}

/* ───────────── Seat Private Dossier (Human / Fog-of-War Seat View) ───────────── */
function SeatPrivateDossier({
  view,
  seats,
  seatMap,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
}) {
  const ps = view.private_state ?? {};
  const pb = view.public_board ?? {};
  const role = ps.role as string | undefined;
  const rm = role ? ROLE[role] : undefined;
  const teammates: string[] = ps.teammates ?? [];
  const seerChecks: any[] = ps.seer_checks ?? [];
  const witch = ps.witch_state;
  const guard = ps.guard_state;
  const hunter = ps.hunter_state;
  const wolfChat: any[] = ps.wolf_chat ?? [];

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="panel" style={{ padding: "14px 16px", borderRadius: 14, background: "#ffffff" }}>
        <div className="row between" style={{ marginBottom: 8 }}>
          <div className="row" style={{ gap: 8 }}>
            {rm && <RoleGlyph role={role} size={18} color={rm.color} />}
            <b style={{ fontSize: 15 }}>{ps.role_name ?? rm?.zh ?? "未知身份"}</b>
            {rm && <span className={`pill ${rm.tone}`}>{rm.faction === "werewolf" ? "狼人阵营" : "好人阵营"}</span>}
          </div>
          <span className="muted" style={{ fontSize: 12 }}>
            {ps.alive === false ? "已出局" : ps.can_vote === false ? "存活 · 已失投票权" : "存活 · 拥有投票权"}
          </span>
        </div>

        {/* Wolf Teammates */}
        {role === "werewolf" && (
          <div style={{ marginTop: 8, fontSize: 12.5 }}>
            <span className="muted">狼同伴：</span>
            {teammates.length > 0 ? (
              teammates.map((tid) => (
                <span key={tid} className="pill danger" style={{ marginLeft: 6 }}>
                  {fmtSeat(view, seats, tid)}
                </span>
              ))
            ) : (
              <span className="dim">独狼作战</span>
            )}
          </div>
        )}

        {/* Witch Apothecary Status */}
        {witch && (
          <div className="row wrap" style={{ gap: 8, marginTop: 10 }}>
            <span className={`pill ${witch.has_antidote ? "live" : "muted"}`}>
              解药：{witch.has_antidote ? "可用 (1)" : "已耗尽"}
            </span>
            <span className={`pill ${witch.has_poison ? "vio" : "muted"}`}>
              毒药：{witch.has_poison ? "可用 (1)" : "已耗尽"}
            </span>
            {witch.has_antidote && pb.phase_id === "night_witch" && (
              <span className="pill danger">
                {witch.tonight_wolf_target
                  ? `今夜刀口：${fmtSeat(view, seats, witch.tonight_wolf_target)}`
                  : "今夜狼队空刀"}
              </span>
            )}
          </div>
        )}

        {/* Guard Status */}
        {guard && (
          <div style={{ marginTop: 8, fontSize: 12.5 }}>
            <span className="muted">上一夜守护：</span>
            <b>{guard.last_guarded ? fmtSeat(view, seats, guard.last_guarded) : "无（空守或首夜）"}</b>
            <span className="muted">（不可连续两夜守护同一人）</span>
          </div>
        )}

        {/* Hunter Status */}
        {hunter && (
          <div style={{ marginTop: 8, fontSize: 12.5 }}>
            <span className="muted">猎枪状态：</span>
            <b>{hunter.can_shoot ? "弹药就绪（夜间被刀或白天被放逐可开枪，被毒除外）" : "当前无法开枪"}</b>
          </div>
        )}
      </div>

      {/* Seer Notebook */}
      {seerChecks.length > 0 && (
        <div className="panel" style={{ padding: "12px 15px", borderRadius: 14, background: "#ffffff" }}>
          <b style={{ fontSize: 13.5, display: "block", marginBottom: 8 }}>预言家查验手札</b>
          <div className="col" style={{ gap: 6 }}>
            {seerChecks.map((c, i) => (
              <div key={i} className="row between" style={{ padding: "6px 10px", borderRadius: 9, background: "var(--bg-0)", fontSize: 12.5 }}>
                <span>
                  第 {c.round} 夜 · <b>{fmtSeat(view, seats, c.target)}</b>
                </span>
                <span className={`pill ${c.result === "werewolf" ? "danger" : "live"}`}>
                  {c.result === "werewolf" ? "查杀（狼人）" : "金水（好人）"}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Wolf Private Chat Log */}
      {wolfChat.length > 0 && (
        <div className="panel" style={{ padding: "12px 15px", borderRadius: 14, background: "#ffffff" }}>
          <b style={{ fontSize: 13.5, display: "block", marginBottom: 8, color: "#b5453a" }}>狼队密谋记录</b>
          <div className="col" style={{ gap: 7 }}>
            {wolfChat.map((c, i) => {
              const s = seatMap.get(c.seat_id);
              return (
                <div key={i} className="row" style={{ gap: 8, alignItems: "flex-start", fontSize: 12.5 }}>
                  <Avatar name={s?.display_name ?? c.seat_id} color={s?.avatar_color ?? "#b5453a"} size="sm" />
                  <div style={{ flex: 1 }}>
                    <div className="row" style={{ gap: 6 }}>
                      <b>{fmtSeat(view, seats, c.seat_id)}</b>
                      <span className="muted">第 {c.round} 夜</span>
                      {c.suggest_target && (
                        <span className="pill danger" style={{ height: 18, fontSize: 10 }}>
                          建议刀 {fmtSeat(view, seats, c.suggest_target)}
                        </span>
                      )}
                    </div>
                    <div style={{ marginTop: 2 }}>{c.message}</div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Public Deaths Ledger */}
      {(pb.deaths_log?.length ?? 0) > 0 && (
        <div className="panel" style={{ padding: "12px 15px", borderRadius: 14, background: "#ffffff" }}>
          <b style={{ fontSize: 13.5, display: "block", marginBottom: 8 }}>出局名录</b>
          <div className="row wrap" style={{ gap: 6 }}>
            {(pb.deaths_log ?? []).map((d: any, i: number) => (
              <span key={i} className="pill muted">
                第{d.round}轮 · {fmtSeat(view, seats, d.seat_id)} · {CAUSE_ZH[d.cause] ?? d.cause}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/* ───────────── Post-Game Tea Party ───────────── */
function AfterPartyPanel({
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
  const pb = view.public_board ?? {};
  const roles = pb.final_roles ?? {};
  const winners: string[] = pb.outcome?.winner_seats ?? [];
  const speaking = useSpeakingSeat();
  const writing = view.phase_id === "post_game_chat";

  return (
    <motion.div
      layout
      initial={{ opacity: 0, x: 24, scale: 0.98 }}
      animate={{ opacity: 1, x: 0, scale: 1 }}
      transition={spring.fluid}
      className="panel"
      style={{
        flex: "1 1 0",
        minWidth: 0,
        minHeight: 0,
        display: "flex",
        flexDirection: "column",
        borderRadius: 16,
        padding: "16px 18px",
        background: "#ffffff",
        borderTop: "3px solid var(--accent)",
      }}
    >
      <div className="row wrap" style={{ gap: 10, marginBottom: 12, flex: "none", alignItems: "baseline" }}>
        <span className="serif" style={{ fontSize: 21, fontWeight: 600 }}>
          赛后圆桌茶话会
        </span>
        <span className="dim" style={{ fontSize: 13 }}>
          底牌尽数翻开 · 复盘本局博弈
        </span>
        <span className="grow" />
        <span className={`pill ${writing ? "warn" : ""}`}>
          {writing && <i className="dot pulse" />}
          {writing ? `感言收集中 ${comments.length}/${seats.length}` : "已散场"}
        </span>
      </div>

      <div className="scroll" style={{ flex: 1, minHeight: 0 }}>
        <Cascade style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(245px, 1fr))", gap: 10 }}>
          {seats.map((s) => {
            const c = comments.find((x) => x.seat_id === s.seat_id);
            const roleKey = c?.role ?? roles[s.seat_id]?.role ?? seatRole(view, s.seat_id);
            const r = roleKey ? ROLE[roleKey] : undefined;
            const dead = isDead(view, s.seat_id);
            const win = winners.includes(s.seat_id);
            const planned =
              pending?.[s.seat_id]?.action_type === "post_game_comment"
                ? String(pending[s.seat_id]?.payload?.comment ?? "")
                : "";
            const prog = progress[s.seat_id];
            const busy = ["thinking", "waiting_action"].includes(presences[s.seat_id]?.state ?? "");

            return (
              <CascadeItem key={s.seat_id}>
                <div
                  style={{
                    height: "100%",
                    borderRadius: 12,
                    border: "1px solid var(--line)",
                    borderLeft: `3px solid ${r?.color ?? s.avatar_color}`,
                    padding: "10px 12px",
                    background: win ? "#fdf7f3" : "var(--surface)",
                  }}
                >
                  <div className="row" style={{ gap: 7, marginBottom: 8 }}>
                    <Avatar name={s.display_name} color={s.avatar_color} size="sm" dead={dead} />
                    <span className="mono" style={{ fontSize: 11.5, fontWeight: 700 }}>
                      {seatNo(view, seats, s.seat_id)}号
                    </span>
                    <b className="ellipsis" style={{ fontSize: 13 }}>
                      {s.display_name}
                    </b>
                    {r && (
                      <span className={`pill ${r.tone}`} style={{ height: 19 }}>
                        {r.zh}
                      </span>
                    )}
                    <span className="grow" />
                    {speaking === s.seat_id && <SpeakingWave color={s.avatar_color} />}
                    {win && <span style={{ fontSize: 11.5, color: "var(--accent-deep)", fontWeight: 700 }}>胜</span>}
                  </div>
                  {c ? (
                    <div style={{ fontSize: 13.5, lineHeight: 1.62, color: "var(--tx-0)" }}>「{c.comment}」</div>
                  ) : planned ? (
                    <div style={{ fontSize: 13, lineHeight: 1.6, color: "var(--tx-2)" }}>{planned}</div>
                  ) : prog && hasDraft(prog) ? (
                    <LiveDraft seat={s} progress={prog} compact label="正在写感言" />
                  ) : writing && busy ? (
                    <div className="muted row" style={{ gap: 6, fontSize: 12.5 }}>
                      <i className="dot pulse" style={{ color: "var(--accent)" }} />
                      正在复盘构思…
                    </div>
                  ) : (
                    <div className="muted" style={{ fontSize: 12.5 }}>
                      {writing ? "等待发言" : "未留感言"}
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

/* ───────────── Final Identity Unmasking Strip ───────────── */
function FinalStrip({ view, seats }: { view: ViewProjection; seats: SeatInfo[] }) {
  const pb = view.public_board ?? {};
  const roles = pb.final_roles ?? {};
  const winners: string[] = pb.outcome?.winner_seats ?? [];
  const [open, setOpen] = useState(true);
  if (!Object.keys(roles).length && !pb.outcome) return null;

  return (
    <motion.div
      layout
      transition={spring.fluid}
      className="panel"
      style={{ flex: "none", borderRadius: 14, padding: "10px 14px", borderTop: "3px solid var(--accent)", background: "#ffffff" }}
    >
      <div className="row" style={{ gap: 12 }}>
        <span className="serif" style={{ fontSize: 16.5, fontWeight: 600, flex: "none" }}>
          终局身份揭晓
        </span>
        <span className="dim ellipsis grow" style={{ fontSize: 12.5 }} title={pb.outcome?.reason}>
          {pb.outcome?.reason}
        </span>
        <button className="btn ghost xs" onClick={() => setOpen(!open)}>
          {open ? "收起" : "展开"}
        </button>
      </div>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={spring.fluid}
            style={{ overflow: "hidden" }}
          >
            <Cascade className="row" style={{ gap: 8, paddingTop: 10, overflowX: "auto" }}>
              {seats.map((s) => {
                const rKey = roles[s.seat_id]?.role ?? seatRole(view, s.seat_id);
                const r = rKey ? ROLE[rKey] : undefined;
                const win = winners.includes(s.seat_id);
                return (
                  <CascadeItem key={s.seat_id}>
                    <div
                      className="row"
                      style={{
                        gap: 6,
                        padding: "5px 10px 5px 6px",
                        borderRadius: 999,
                        border: `1px solid ${win ? "var(--accent)" : "var(--line)"}`,
                        background: win ? "#fbf3ee" : "#ffffff",
                        whiteSpace: "nowrap",
                      }}
                    >
                      <Avatar name={s.display_name} color={s.avatar_color} size="sm" dead={isDead(view, s.seat_id)} />
                      <span className="mono" style={{ fontSize: 11.5, fontWeight: 700 }}>
                        {seatNo(view, seats, s.seat_id)}号
                      </span>
                      <span style={{ fontSize: 12.5, fontWeight: 500 }}>{s.display_name}</span>
                      {r && (
                        <span className={`pill ${r.tone}`} style={{ height: 19 }}>
                          {r.zh}
                        </span>
                      )}
                      {win && <span style={{ fontSize: 11, color: "var(--accent-deep)", fontWeight: 700 }}>胜</span>}
                    </div>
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

function TabPill({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        border: 0,
        borderRadius: 999,
        padding: "4px 11px",
        fontSize: 12,
        fontWeight: active ? 600 : 500,
        cursor: "pointer",
        background: active ? "var(--ink)" : "transparent",
        color: active ? "var(--on-ink)" : "var(--tx-1)",
        transition: "background-color 0.15s ease, color 0.15s ease",
      }}
    >
      {children}
    </button>
  );
}
