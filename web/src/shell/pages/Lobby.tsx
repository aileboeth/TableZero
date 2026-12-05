import { AnimatePresence, motion } from "motion/react";
import { useMemo, useState } from "react";
import { api, errorText } from "../api/client";
import { useGames, useMatches } from "../api/hooks";
import type { GameManifest, MatchSummary } from "../api/types";
import { PALETTE, SEAT_NAMES, STATUS, botDelay } from "../constants";
import { go, rememberSeatTokens } from "../router";
import { getStage } from "../stage/registry";
import { Avatar, MorphCapsule, relTime, useToast } from "../ui/kit";
import { Btn, Cascade, CascadeItem, ConicFrame, Odometer, Segmented, TiltCard, spring } from "../ui/motion";
import { KeysButton } from "../panels/KeysDialog";

export function Lobby({ hiddenGameId }: { hiddenGameId: string | null }) {
  const { games, error: gErr } = useGames();
  const { matches, error: mErr, refresh } = useMatches();
  const [filter, setFilter] = useState<"all" | "live" | "done">("all");
  const [quickOpen, setQuickOpen] = useState(false);

  const live = matches?.filter((m) => m.status === "running" || m.status === "paused" || m.status === "lobby") ?? [];
  const shown = useMemo(() => {
    if (!matches) return [];
    if (filter === "live") return live;
    if (filter === "done") return matches.filter((m) => m.status === "finished" || m.status === "aborted");
    return matches;
  }, [matches, filter, live]);

  return (
    <div className="scroll" style={{ height: "100%" }}>
      <div style={{ maxWidth: 1180, margin: "0 auto", padding: "22px 28px 80px" }}>
        {/* top bar */}
        <header className="row between" style={{ marginBottom: 44, paddingBottom: 18, borderBottom: "1px solid var(--line)" }}>
          <div className="row" style={{ gap: 10 }}>
            <Logo size={26} />
            <span className="serif" style={{ fontSize: 19, fontWeight: 600 }}>
              TableZero
            </span>
            <span className="muted" style={{ fontSize: 13, marginLeft: 6 }}>
              零号牌桌
            </span>
          </div>
          <div className="row" style={{ gap: 10 }}>
            <KeysButton />
            {games && games.length > 0 && (
              <MorphCapsule
                id="quick"
                open={quickOpen}
                onOpenChange={setQuickOpen}
                label={
                  <>
                    <span style={{ fontSize: 16, lineHeight: 0 }}>＋</span>快速开局
                  </>
                }
                panelWidth={400}
              >
                <QuickStart games={games} onDone={() => setQuickOpen(false)} onCreated={refresh} />
              </MorphCapsule>
            )}
          </div>
        </header>

        {/* hero */}
        <section className="row between wrap" style={{ alignItems: "flex-end", gap: 28, marginBottom: 44 }}>
          <div style={{ maxWidth: 680 }}>
            <motion.h1
              initial={{ opacity: 0, y: 14 }}
              animate={{ opacity: 1, y: 0 }}
              transition={spring.cascade}
              style={{ fontSize: "clamp(34px, 4.4vw, 54px)", lineHeight: 1.12, margin: 0, fontWeight: 500, letterSpacing: "-0.02em" }}
            >
              让模型们坐上
              <br />
              同一张牌桌。
            </motion.h1>
            <motion.p
              className="dim"
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ ...spring.cascade, delay: 0.06 }}
              style={{ fontSize: 16, lineHeight: 1.7, marginTop: 18, maxWidth: 560 }}
            >
              CLI 智能体、自带密钥的 API 模型、规则机器人和真人混坐一桌。你在上帝视角看每一句发言背后的真实想法，也可以随时介入、或者从任何一刻分出另一个结局。
            </motion.p>
          </div>
          <div className="row" style={{ gap: 36 }}>
            <Stat label="进行中" value={matches ? matches.filter((m) => m.status === "running").length : 0} />
            <Stat label="全部对局" value={matches?.length ?? 0} />
            <Stat label="已注册游戏" value={games?.length ?? 0} />
          </div>
        </section>

        {(gErr || mErr) && (
          <div className="panel" style={{ padding: 16, marginBottom: 24, background: "var(--danger-soft)", borderColor: "var(--danger-line)" }}>
            <b>连不上后端</b>
            <div className="muted" style={{ marginTop: 4, fontSize: 13 }}>
              {gErr || mErr}。请先启动：<span className="kbd">.\scripts\start.ps1 -NoBrowser</span>
            </div>
          </div>
        )}

        {/* games */}
        <SectionTitle title="游戏" note="每个游戏自带舞台；还没有舞台的新游戏会用通用视图" />
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(340px, 1fr))", gap: 22, marginBottom: 72 }}>
          {games?.map((g) => (
            <GameCard key={g.game_id} g={g} hidden={hiddenGameId === g.game_id} />
          ))}
          {!games && !gErr && <div className="panel" style={{ height: 260, opacity: 0.4 }} />}
        </div>

        {/* matches */}
        <div className="row between" style={{ marginBottom: 16 }}>
          <SectionTitle title="对局" inline />
          <Segmented
            id="mfilter"
            value={filter}
            onChange={setFilter}
            options={[
              { value: "all", label: "全部" },
              { value: "live", label: `未结束 ${live.length || ""}` },
              { value: "done", label: "已结束" },
            ]}
          />
        </div>
        {matches && shown.length === 0 && <div className="empty" style={{ borderTop: "1px solid var(--line)" }}>还没有对局，从上面选个游戏开一局吧</div>}
        <Cascade key={filter + (matches ? "1" : "0")} className="col" style={{ gap: 0, borderTop: shown.length ? "1px solid var(--line)" : undefined }}>
          {shown.map((m) => (
            <CascadeItem key={m.match_id}>
              <MatchRow m={m} game={games?.find((g) => g.game_id === m.game_id)} />
            </CascadeItem>
          ))}
        </Cascade>
      </div>
    </div>
  );
}

function SectionTitle({ title, note, inline }: { title: string; note?: string; inline?: boolean }) {
  return (
    <div className="row" style={{ gap: 14, marginBottom: inline ? 0 : 20, alignItems: "baseline" }}>
      <h2 style={{ margin: 0, fontSize: 26, color: "var(--tx-0)" }}>{title}</h2>
      {note && (
        <span className="muted" style={{ fontSize: 12 }}>
          {note}
        </span>
      )}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className="col" style={{ gap: 2, alignItems: "flex-end" }}>
      <Odometer value={value} size={36} className="serif" style={{ fontWeight: 500 }} />
      <span className="muted" style={{ fontSize: 12 }}>
        {label}
      </span>
    </div>
  );
}

export function Logo({ size = 34 }: { size?: number }) {
  return (
    <motion.svg width={size} height={size} viewBox="0 0 34 34" whileHover={{ rotate: 90 }} transition={spring.bouncy}>
      <circle cx="17" cy="17" r="12" fill="none" stroke="#141413" strokeWidth="2.6" />
      <path d="M9.5 24.5 24.5 9.5" stroke="#d97757" strokeWidth="2.6" strokeLinecap="round" />
    </motion.svg>
  );
}

function GameCard({ g, hidden }: { g: GameManifest; hidden: boolean }) {
  const stage = getStage(g.game_id);
  const Emblem = stage?.Emblem;
  return (
    <div style={{ minHeight: 300, position: "relative" }}>
      {!hidden && (
        <ConicFrame radius={20} style={{ height: "100%", animation: "tz-fadein 0.5s 0.25s both" }}>
          <TiltCard
            layoutId={`game-${g.game_id}`}
            className="panel"
            onClick={() => go({ name: "setup", gameId: g.game_id })}
            style={{ borderRadius: 20, cursor: "pointer", height: "100%", overflow: "hidden", position: "relative", background: "var(--bg-1)", border: "none" }}
            transition={spring.page}
          >
            {/* art band: its own space above the text, faded out at the bottom edge */}
            <div
              style={{
                height: 150,
                display: "flex",
                justifyContent: "center",
                alignItems: "flex-start",
                paddingTop: 14,
                overflow: "hidden",
                pointerEvents: "none",
                maskImage: "linear-gradient(180deg,#000 62%,transparent 100%)",
                WebkitMaskImage: "linear-gradient(180deg,#000 62%,transparent 100%)",
              }}
            >
              {Emblem ? <Emblem size={210} /> : <Monogram text={g.name} />}
            </div>
            <div className="col" style={{ padding: "6px 24px 24px", gap: 10, position: "relative", zIndex: 2, animation: "tz-fadein 0.35s 0.22s both" }}>
              <div className="muted" style={{ fontSize: 12.5 }}>
                {g.tags.slice(0, 4).join(" · ")}
              </div>
              <motion.div layoutId={`game-title-${g.game_id}`} className="serif" style={{ fontSize: 28, fontWeight: 500, letterSpacing: "-0.01em" }}>
                {g.name}
              </motion.div>
              <div className="dim" style={{ fontSize: 13.5, lineHeight: 1.65, display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}>
                {stage?.tagline ?? g.description}
              </div>
              <div className="row" style={{ gap: 16, marginTop: 10, paddingTop: 14, borderTop: "1px solid var(--line-2)", fontSize: 12.5 }}>
                <span className="muted">
                  <b className="num" style={{ color: "var(--tx-0)" }}>
                    {g.min_players}–{g.max_players}
                  </b>{" "}
                  人
                </span>
                <span className="muted">
                  <b className="num" style={{ color: "var(--tx-0)" }}>
                    {g.presets.length}
                  </b>{" "}
                  套预设
                </span>
                <span className="muted">
                  <b className="num" style={{ color: "var(--tx-0)" }}>
                    {g.god_cards.length}
                  </b>{" "}
                  张上帝卡
                </span>
                <span className="grow" />
                <span className="row" style={{ gap: 4, color: "var(--accent-deep)", fontWeight: 500 }}>
                  开局 <span style={{ fontSize: 16 }}>→</span>
                </span>
              </div>
            </div>
          </TiltCard>
        </ConicFrame>
      )}
    </div>
  );
}

function Monogram({ text }: { text: string }) {
  return (
    <div style={{ width: 136, height: 136, borderRadius: "50%", display: "grid", placeItems: "center", fontSize: 88, fontFamily: "var(--serif)", color: "rgba(20,20,19,0.08)" }}>
      {text.charAt(0)}
    </div>
  );
}

function MatchRow({ m, game }: { m: MatchSummary; game?: GameManifest }) {
  const st = STATUS[m.status];
  const toast = useToast();
  const winners = m.outcome?.winner_seats ?? [];
  return (
    <motion.div
      className="row"
      style={{ padding: "16px 14px", gap: 16, cursor: "pointer", borderBottom: "1px solid var(--line)", borderRadius: 0 }}
      whileHover={{ backgroundColor: "rgba(240,238,230,0.7)" }}
      whileTap={{ scale: 0.995 }}
      transition={spring.snappy}
      onClick={() => go({ name: "match", matchId: m.match_id })}
    >
      <span className={`pill ${st.tone}`} style={{ minWidth: 64, justifyContent: "center" }}>
        {m.status === "running" && <i className="dot pulse" />}
        {st.label}
      </span>
      <div className="col grow" style={{ gap: 2 }}>
        <div className="row" style={{ gap: 10 }}>
          <span className="ellipsis serif" style={{ fontSize: 16, fontWeight: 500 }}>
            {m.title}
          </span>
          {m.parent_match_id && <span className="pill vio">分叉</span>}
        </div>
        <div className="muted ellipsis" style={{ fontSize: 12 }}>
          {game?.name ?? m.game_id} · {m.current_phase_label ?? m.current_phase?.phase_label ?? "—"} · {relTime(m.created_at)}
          <span className="mono" style={{ marginLeft: 8, opacity: 0.6 }}>
            {m.match_id}
          </span>
        </div>
      </div>
      <div className="avatar-stack">
        {m.seats.slice(0, 8).map((s) => (
          <Avatar key={s.seat_id} name={s.display_name} color={s.avatar_color} size="sm" ring={winners.includes(s.seat_id) ? "#d97757" : undefined} />
        ))}
      </div>
      {m.status === "lobby" && (
        <Btn
          size="sm"
          variant="primary"
          onClick={async (e) => {
            e.stopPropagation();
            try {
              await api.god("POST", `/api/v1/matches/${m.match_id}/start`);
              go({ name: "match", matchId: m.match_id });
            } catch (err) {
              toast(errorText(err), "err");
            }
          }}
        >
          开始
        </Btn>
      )}
    </motion.div>
  );
}

/* quick start panel inside the morphing capsule */
function QuickStart({ games, onDone, onCreated }: { games: GameManifest[]; onDone: () => void; onCreated: () => void }) {
  const [gid, setGid] = useState(games[0].game_id);
  const g = games.find((x) => x.game_id === gid)!;
  const [n, setN] = useState(Math.min(g.max_players, Math.max(g.min_players, 6)));
  const [mode, setMode] = useState<"bots" | "me">("bots");
  const [pace, setPace] = useState<"watch" | "fast">("watch");
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  const create = async () => {
    setBusy(true);
    try {
      const seats = Array.from({ length: n }, (_, i) => ({
        display_name: mode === "me" && i === 0 ? "我" : SEAT_NAMES[i % SEAT_NAMES.length],
        avatar_color: PALETTE[i % PALETTE.length],
        adapter_type: mode === "me" && i === 0 ? "human_web" : "rule_bot",
        adapter_config: pace === "watch" ? { think_delay_ms: botDelay() } : {},
      }));
      const preset = g.presets.find((p) => p.recommended_players === n);
      const r = await api.god<{ match: MatchSummary; seat_tokens: Record<string, string> }>("POST", "/api/v1/matches", {
        game_id: g.game_id,
        title: `${g.name} · ${n} 人快速局`,
        config: preset ? { preset: preset.id } : {},
        seats,
        auto_start: true,
      });
      rememberSeatTokens(r.match.match_id, r.seat_tokens);
      onCreated();
      onDone();
      if (mode === "me") {
        const sid = r.match.seats[0].seat_id;
        go({ name: "seat", matchId: r.match.match_id, seatId: sid, token: r.seat_tokens[sid] });
      } else go({ name: "match", matchId: r.match.match_id });
    } catch (e) {
      toast(errorText(e), "err");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="col" style={{ padding: 20, gap: 16 }}>
      <div className="row between">
        <b style={{ fontSize: 16 }}>快速开局</b>
        <button className="btn ghost sm icon" onClick={onDone} aria-label="关闭">
          ✕
        </button>
      </div>
      {games.length > 1 && (
        <Segmented id="qs-game" value={gid} onChange={(v) => setGid(v)} options={games.map((x) => ({ value: x.game_id, label: x.name }))} />
      )}
      <div className="field">
        <div className="field-label">
          人数 <span className="hint">{g.name}</span>
        </div>
        <div className="row" style={{ gap: 12 }}>
          <input className="range" type="range" min={g.min_players} max={g.max_players} value={n} onChange={(e) => setN(+e.target.value)} />
          <Odometer value={n} size={22} style={{ fontWeight: 650, minWidth: 28 }} />
        </div>
        <div className="row" style={{ gap: 4, marginTop: 4 }}>
          <AnimatePresence initial={false}>
            {Array.from({ length: n }, (_, i) => (
              <motion.span key={i} initial={{ scale: 0, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0, opacity: 0 }} transition={spring.bouncy}>
                <Avatar name={mode === "me" && i === 0 ? "我" : SEAT_NAMES[i]} color={PALETTE[i % PALETTE.length]} size="sm" />
              </motion.span>
            ))}
          </AnimatePresence>
        </div>
      </div>
      <div className="field">
        <div className="field-label">座位</div>
        <Segmented
          id="qs-mode"
          value={mode}
          onChange={setMode}
          options={[
            { value: "bots", label: "全 Bot 观战" },
            { value: "me", label: "我也下场" },
          ]}
        />
      </div>
      <div className="field">
        <div className="field-label">
          Bot 节奏 <span className="hint">观赏 = 每步思考 1.5–4 秒</span>
        </div>
        <Segmented
          id="qs-pace"
          value={pace}
          onChange={setPace}
          options={[
            { value: "watch", label: "观赏" },
            { value: "fast", label: "极速" },
          ]}
        />
      </div>
      <div className="row" style={{ gap: 8 }}>
        <Btn variant="primary" className="grow" disabled={busy} onClick={create}>
          {busy ? "创建中…" : "立即开局"}
        </Btn>
        <Btn
          onClick={() => {
            onDone();
            go({ name: "setup", gameId: gid });
          }}
        >
          详细配置
        </Btn>
      </div>
    </div>
  );
}
