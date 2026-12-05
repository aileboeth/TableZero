import { AnimatePresence, motion } from "motion/react";
import { useEffect, useState } from "react";
import { api, errorText } from "../api/client";
import { useManifest } from "../api/hooks";
import { useMatchFeed } from "../api/matchFeed";
import { EventFeed } from "../panels/Feeds";
import { go, rememberSeatTokens, seatTokenFor } from "../router";
import { GenericComposer, GenericStage } from "../stage/GenericStage";
import { getStage } from "../stage/registry";
import { armAudio, stopSpeech } from "../ui/audio";
import { Avatar, Modal } from "../ui/kit";
import { Btn, ConicFrame, spring } from "../ui/motion";
import { PhaseClock } from "./MatchRoom";

export function SeatRoom({ matchId, seatId, token: urlToken }: { matchId: string; seatId: string; token: string | null }) {
  const [token, setToken] = useState<string | null>(() => (urlToken || seatTokenFor(matchId, seatId)) || null);
  const [paste, setPaste] = useState("");
  useEffect(() => {
    if (urlToken) {
      setToken(urlToken);
      rememberSeatTokens(matchId, { [seatId]: urlToken });
    }
  }, [urlToken, matchId, seatId]);

  const { state: feed, markSubmitted } = useMatchFeed(matchId, "seat", token, seatId);
  const match = feed.match;
  const manifest = useManifest(match?.game_id);
  const plugin = getStage(match?.game_id);
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [roleCard, setRoleCard] = useState<string | null>(null);
  const [roleOpen, setRoleOpen] = useState(false);
  const [focus, setFocus] = useState<string | null>(null);

  useEffect(() => {
    const rc = feed.turnPacket?.private_role_card;
    if (rc && rc !== roleCard) {
      setRoleCard(rc);
      setRoleOpen(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [feed.turnPacket?.private_role_card]);
  useEffect(() => {
    armAudio();
    return () => stopSpeech();
  }, []);
  useEffect(() => setErr(null), [feed.turnToken]);

  const clearSavedToken = () => {
    try {
      rememberSeatTokens(matchId, { [seatId]: "" });
    } catch {
      /* ignore storage errors */
    }
    try {
      sessionStorage.removeItem("tz.seatTokens");
    } catch {
      /* ignore storage errors */
    }
    setToken(null);
    setPaste("");
    if (urlToken) {
      go({ name: "seat", matchId, seatId, token: null });
    }
  };

  const applyPastedToken = () => {
    const next = paste.trim();
    if (!next.startsWith("st_")) return;
    try {
      rememberSeatTokens(matchId, { [seatId]: next });
    } catch {
      /* ignore storage errors */
    }
    setToken(next);
    setPaste("");
    if (urlToken && urlToken !== next) {
      go({ name: "seat", matchId, seatId, token: null });
    }
  };

  if (!token) {
    return (
      <div style={{ height: "100%", display: "grid", placeItems: "center", padding: 16, background: "var(--bg-0)" }}>
        <div className="panel col" style={{ padding: 24, gap: 12, width: "min(440px, 100%)" }}>
          <b>需要座位令牌</b>
          <span className="muted" style={{ fontSize: 13 }}>
            这个浏览器里没有 {seatId} 的令牌。去上帝视角的「进场指令」里拿链接，或直接粘贴 st_ 开头的令牌：
          </span>
          <input className="input mono" value={paste} onChange={(e) => setPaste(e.target.value)} placeholder="st_…" />
          <Btn variant="primary" disabled={!paste.trim().startsWith("st_")} onClick={applyPastedToken}>
            入座
          </Btn>
        </div>
      </div>
    );
  }

  if (feed.conn === "auth_failed") {
    return (
      <div style={{ height: "100%", display: "grid", placeItems: "center", padding: 16, background: "var(--bg-0)" }}>
        <div className="panel col" style={{ padding: 26, gap: 14, width: "min(460px, 100%)" }}>
          <div className="row between" style={{ alignItems: "center" }}>
            <span className="mono muted" style={{ fontSize: 12 }}>
              {matchId} / {seatId}
            </span>
            <span
              className="pill"
              style={{
                background: "var(--bg-1)",
                border: "1px solid var(--line-2)",
                color: "var(--danger)",
                fontSize: 11.5,
              }}
            >
              令牌失效
            </span>
          </div>
          <b style={{ fontSize: 17, color: "var(--tx-0)" }}>座位令牌已失效或已被轮换</b>
          <span className="muted" style={{ fontSize: 13, lineHeight: 1.65 }}>
            当前保存的席位令牌未能通过校验（可能已被主持人重签令牌或热切换控制器）。你可以清除旧令牌，或直接粘贴新的{" "}
            <span className="mono">st_</span> 令牌重新入座：
          </span>
          <input
            className="input mono"
            value={paste}
            onChange={(e) => setPaste(e.target.value)}
            placeholder="粘贴新的 st_…"
            autoComplete="off"
          />
          <div className="row wrap" style={{ gap: 8, marginTop: 2 }}>
            <Btn variant="primary" disabled={!paste.trim().startsWith("st_")} onClick={applyPastedToken}>
              使用新令牌入座
            </Btn>
            <Btn onClick={clearSavedToken}>清除已存令牌</Btn>
            <span className="grow" />
            <Btn variant="ghost" onClick={() => go({ name: "lobby" })}>
              返回大厅
            </Btn>
          </div>
        </div>
      </div>
    );
  }

  if (feed.conn === "not_found") {
    return (
      <div style={{ height: "100%", display: "grid", placeItems: "center", padding: 16, background: "var(--bg-0)" }}>
        <div className="panel col" style={{ padding: 26, gap: 12, width: "min(440px, 100%)" }}>
          <b style={{ fontSize: 17, color: "var(--tx-0)" }}>找不到该对局或席位</b>
          <span className="muted" style={{ fontSize: 13, lineHeight: 1.65 }}>
            对局 <span className="mono">{matchId}</span>（席位 <span className="mono">{seatId}</span>）不存在，可能尚未创建或已被清理。
          </span>
          <div className="row" style={{ gap: 8, marginTop: 4 }}>
            <Btn variant="primary" onClick={() => go({ name: "lobby" })}>
              返回大厅
            </Btn>
          </div>
        </div>
      </div>
    );
  }

  if (!match) {
    return (
      <div style={{ height: "100%", display: "grid", placeItems: "center" }} className="muted">
        {feed.conn === "reconnecting" ? "连接中断，正在重连…" : "正在入座…"}
      </div>
    );
  }

  const me = match.seats.find((s) => s.seat_id === seatId);
  const Stage = plugin?.Stage ?? GenericStage;
  const Composer = plugin?.Composer;
  const over = match.status === "finished" || match.status === "aborted";

  const submit = async (action_type: string, payload: Record<string, unknown>, inner_thought?: string) => {
    if (!feed.turnToken || match.status !== "running") return;
    setSubmitting(true);
    setErr(null);
    try {
      await api.seat(token, "POST", `/api/v1/matches/${matchId}/seats/${seatId}/actions?wait_next=0`, {
        turn_token: feed.turnToken,
        ack_seq: feed.turnPacket?.cursor_seq ?? feed.lastSeq,
        action_type,
        payload,
        inner_thought: inner_thought ?? "",
      });
      markSubmitted();
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setSubmitting(false);
    }
  };

  const composerProps = {
    legalActions: feed.legalActions,
    view: feed.view,
    seats: match.seats,
    selfSeatId: seatId,
    requireThought: false,
    submitting,
    error: err,
    onSubmit: submit,
  };

  return (
    <div style={{ height: "100%", display: "grid", gridTemplateRows: "auto 1fr" }}>
      <header className="row" style={{ gap: 12, padding: "12px 18px", borderBottom: "1px solid var(--line)", background: "var(--bg-0)" }}>
        <Btn size="sm" icon onClick={() => go({ name: "lobby" })} aria-label="返回">
          ←
        </Btn>
        {me && <Avatar name={me.display_name} color={me.avatar_color} />}
        <div className="col" style={{ gap: 0 }}>
          <b style={{ fontSize: 15 }}>{me?.display_name ?? seatId}</b>
          <span className="muted" style={{ fontSize: 12 }}>
            {match.title.includes(manifest?.name ?? "\u0000") ? match.title : `${manifest?.name ?? match.game_id} · ${match.title}`}
          </span>
        </div>
        <span className="grow" />
        <PhaseClock feed={feed} />
        {roleCard && (
          <Btn size="sm" onClick={() => setRoleOpen(true)}>
            我的身份
          </Btn>
        )}
      </header>

      <div className="seat-grid" style={{ minHeight: 0 }}>
        <main style={{ padding: 14, minHeight: 0, minWidth: 0 }}>
          <div className="panel" style={{ height: "100%", position: "relative", overflow: "hidden", borderRadius: 18 }}>
            <div style={{ position: "absolute", inset: 0, display: "flex", flexDirection: "column" }}>
              <Stage
                manifest={manifest}
                view={feed.view}
                viewer={seatId}
                seats={match.seats}
                presences={feed.presences}
                mentalModels={{}}
                pendingActions={{}}
                thoughts={[]}
                events={feed.events}
                focusSeat={focus}
                onFocusSeat={setFocus}
                reveal={false}
                live={!over}
              />
            </div>
          </div>
        </main>
        <aside style={{ padding: "14px 16px 14px 4px", minHeight: 0, display: "flex", flexDirection: "column", gap: 12 }}>
          <AnimatePresence mode="wait" initial={false}>
            {feed.isMyTurn && match.status === "running" ? (
              <motion.div key={`turn-${feed.turnToken}`} initial={{ opacity: 0, y: 20, scale: 0.97 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: -10, scale: 0.98 }} transition={spring.bouncy} style={{ maxHeight: "68%", display: "flex", minHeight: 0 }}>
                <ConicFrame radius={24} style={{ width: "100%", display: "flex" }}>
                  <div className="panel scroll" style={{ padding: 20, borderRadius: 18, width: "100%", background: "var(--surface)", border: "none" }}>
                    <div className="row between" style={{ marginBottom: 12 }}>
                      <b style={{ fontSize: 16 }}>轮到你了</b>
                      <span className="pill live">
                        <i className="dot pulse" />
                        {feed.turnPacket?.phase_label ?? feed.turn?.phase_label}
                      </span>
                    </div>
                    {Composer ? <Composer {...composerProps} /> : <GenericComposer {...composerProps} labels={plugin?.labels} />}
                  </div>
                </ConicFrame>
              </motion.div>
            ) : (
              <motion.div key="wait" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={spring.cascade} className="panel" style={{ padding: 18, borderRadius: 16 }}>
                <b>{over ? "对局已结束" : match.status === "lobby" ? "等待开局" : match.status === "paused" ? "对局已暂停，等待恢复…" : "等待其他玩家"}</b>
                <div className="muted" style={{ fontSize: 13, marginTop: 6 }}>
                  {over
                    ? match.outcome?.reason
                    : match.status === "paused"
                      ? feed.turnToken
                        ? "主持人已暂停对局，恢复后可继续提交你的本回合行动。"
                        : "主持人已暂停对局，恢复后将继续进行。"
                      : match.status === "lobby"
                        ? "主持人开始对局后将自动进入首回合。"
                        : "轮到你时这里会弹出行动面板。"}
                </div>
                {!over && feed.turn && (
                  <div className="row wrap" style={{ gap: 6, marginTop: 12 }}>
                    {feed.turn.expected_seats.map((sid) => {
                      const s = match.seats.find((x) => x.seat_id === sid);
                      const done = feed.submitted.includes(sid);
                      return s ? (
                        <motion.span key={sid} animate={{ opacity: done ? 1 : 0.45, scale: done ? 1 : 0.94 }} transition={spring.bouncy} title={`${s.display_name}${done ? " 已提交" : " 思考中"}`}>
                          <Avatar name={s.display_name} color={s.avatar_color} size="sm" ring={done ? "var(--live)" : undefined} />
                        </motion.span>
                      ) : null;
                    })}
                  </div>
                )}
              </motion.div>
            )}
          </AnimatePresence>
          <div className="panel" style={{ flex: 1, minHeight: 0, padding: 12, borderRadius: 16, display: "flex", flexDirection: "column" }}>
            <EventFeed events={feed.events} seats={match.seats} plugin={plugin} showGod={false} />
          </div>
        </aside>
      </div>

      <Modal open={roleOpen && !!roleCard} onClose={() => setRoleOpen(false)} title="绝密身份简报" width={560}>
        <div style={{ whiteSpace: "pre-wrap", fontSize: 14, lineHeight: 1.75 }}>{roleCard}</div>
        <Btn variant="primary" style={{ marginTop: 16 }} onClick={() => setRoleOpen(false)}>
          记住了
        </Btn>
      </Modal>
    </div>
  );
}
