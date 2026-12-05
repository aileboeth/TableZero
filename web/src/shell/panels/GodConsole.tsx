import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import { useState } from "react";
import { createPortal } from "react-dom";
import { api, errorText } from "../api/client";
import type { GameManifest, GodCardSpec, MatchSummary, QueuedIntervention, SeatInfo } from "../api/types";
import { TIMING_LABEL } from "../constants";
import { go, rememberSeatTokens } from "../router";
import { useToast } from "../ui/kit";
import { Btn, Odometer, Segmented, spring } from "../ui/motion";
import { SchemaForm, missingRequired, schemaDefaults, type SeatOption } from "../ui/SchemaForm";

export function GodQuickBar({ match, queued, onExpand }: { match: MatchSummary; queued: number; onExpand: () => void }) {
  const toast = useToast();
  const mid = match.match_id;
  const call = async (path: string, body?: unknown, ok?: string) => {
    try {
      await api.god("POST", `/api/v1/matches/${mid}/god/${path}`, body ?? {});
      if (ok) toast(ok);
    } catch (e) {
      toast(errorText(e), "err");
    }
  };
  const running = match.status === "running";
  const paused = match.status === "paused";
  const over = match.status === "finished" || match.status === "aborted";
  return (
    <div className="row" style={{ gap: 8 }}>
      <span className="serif" style={{ fontSize: 14.5 }}>上帝控制台</span>
      {queued > 0 && <span className="pill vio">{queued} 张卡排队中</span>}
      <span className="grow" />
      {match.status === "lobby" && (
        <Btn size="xs" variant="primary" onClick={() => api.god("POST", `/api/v1/matches/${mid}/start`).catch((e) => toast(errorText(e), "err"))}>
          开始对局
        </Btn>
      )}
      {running && (
        <Btn size="xs" onClick={() => call("pause", { reason: "god" }, "已暂停")}>
          暂停
        </Btn>
      )}
      {paused && (
        <Btn size="xs" variant="primary" onClick={() => call("resume", {}, "已继续")}>
          继续
        </Btn>
      )}
      {!over && match.status !== "lobby" && (
        <Btn size="xs" onClick={() => call("phase/force-advance", {}, "已强制推进")} title="跳过所有未交座位，直接结算当前窗口">
          强推阶段
        </Btn>
      )}
      <Btn size="xs" onClick={onExpand}>
        事件卡
      </Btn>
    </div>
  );
}

export function GodConsole({
  match,
  manifest,
  seats,
  queued,
  aliveSeatIds,
  focusSeq,
}: {
  match: MatchSummary;
  manifest: GameManifest | null;
  seats: SeatInfo[];
  queued: QueuedIntervention[];
  aliveSeatIds: string[] | null;
  focusSeq: number;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const toast = useToast();
  const mid = match.match_id;
  const phase = match.current_phase?.phase_id ?? "";
  const cards = manifest?.god_cards ?? [];
  const over = match.status === "finished" || match.status === "aborted";
  const seatOpts: SeatOption[] = seats.map((s) => ({ seat_id: s.seat_id, display_name: s.display_name, avatar_color: s.avatar_color, disabled: aliveSeatIds ? !aliveSeatIds.includes(s.seat_id) : false }));
  const [timeout, setTimeoutSec] = useState<number>(Number(match.limits?.default_turn_timeout_sec ?? 300));
  const [tag, setTag] = useState("");

  return (
    <div className="col" style={{ gap: 26, paddingTop: 6 }}>
      <section>
        <H title="上帝事件卡" note={`由游戏插件声明 · 当前阶段 ${match.current_phase?.phase_label ?? "—"}`} />
        <LayoutGroup id="godcards">
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(210px, 1fr))", gap: 10 }}>
            {cards.map((c) => (
              <CardTile key={c.card_id} c={c} phase={phase} active={open === c.card_id} onOpen={() => setOpen(c.card_id)} disabled={over} />
            ))}
          </div>
          <AnimatePresence>
            {open && (
              <CardForm
                key={open}
                card={cards.find((c) => c.card_id === open)!}
                seats={seatOpts}
                onClose={() => setOpen(null)}
                onFire={async (body) => {
                  try {
                    await api.god("POST", `/api/v1/matches/${mid}/god/interventions`, body);
                    toast("事件卡已投放");
                    setOpen(null);
                  } catch (e) {
                    toast(errorText(e), "err");
                  }
                }}
              />
            )}
          </AnimatePresence>
        </LayoutGroup>
        {!cards.length && <div className="empty">这个游戏没有声明上帝卡</div>}
      </section>

      <section>
        <H title="排队中" note="尚未生效的卡可以撤回" />
        <div className="col" style={{ gap: 6 }}>
          <AnimatePresence initial={false}>
            {queued.map((q) => (
              <motion.div key={q.intervention_id} layout initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, x: 30 }} transition={spring.cascade} className="glass row" style={{ padding: "10px 14px", borderRadius: 14 }}>
                <b>{cards.find((c) => c.card_id === q.card_id)?.name ?? q.card_id}</b>
                <span className="pill">{TIMING_LABEL[q.timing] ?? q.timing}</span>
                <span className="muted mono ellipsis grow" style={{ fontSize: 11.5 }}>
                  {JSON.stringify(q.params)}
                </span>
                <Btn size="xs" variant="danger" onClick={() => api.god("DELETE", `/api/v1/matches/${mid}/god/interventions/${q.intervention_id}`).then(() => toast("已撤回")).catch((e) => toast(errorText(e), "err"))}>
                  撤回
                </Btn>
              </motion.div>
            ))}
          </AnimatePresence>
          {!queued.length && <div className="muted" style={{ fontSize: 12.5 }}>没有排队中的卡</div>}
        </div>
      </section>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 16 }}>
        <section className="panel" style={{ padding: 16 }}>
          <H title="逻辑超时" note="0 = 无限等待" />
          <div className="row" style={{ gap: 12 }}>
            <input className="range" type="range" min={0} max={900} step={15} value={timeout} onChange={(e) => setTimeoutSec(+e.target.value)} />
            <Odometer value={timeout} size={18} suffix="秒" style={{ minWidth: 64 }} />
          </div>
          <Btn size="sm" style={{ marginTop: 12 }} disabled={over} onClick={() => api.god("POST", `/api/v1/matches/${mid}/god/timeout`, { timeout_sec: timeout }).then(() => toast("超时已调整")).catch((e) => toast(errorText(e), "err"))}>
            应用
          </Btn>
        </section>

        <section className="panel" style={{ padding: 16 }}>
          <H title="书签 & 分叉" note={`锚点：事件 #${focusSeq}`} />
          <div className="row" style={{ gap: 8 }}>
            <input className="input" value={tag} onChange={(e) => setTag(e.target.value)} placeholder="高光标签，如「神级甩锅」" />
            <Btn
              size="sm"
              disabled={!tag.trim()}
              onClick={() =>
                api
                  .god("POST", `/api/v1/matches/${mid}/god/bookmarks`, { event_seq: focusSeq, tag: tag.trim() })
                  .then(() => (setTag(""), toast("书签已打")))
                  .catch((e) => toast(errorText(e), "err"))
              }
            >
              打点
            </Btn>
          </div>
          <Btn
            size="sm"
            style={{ marginTop: 10 }}
            onClick={async () => {
              try {
                const r = await api.god<any>("POST", `/api/v1/matches/${mid}/god/fork`, { from_event_seq: focusSeq, title: `${match.title} · What-If @${focusSeq}` });
                const nid = r.match?.match_id ?? r.match_id ?? r.new_match_id;
                if (nid && r.seat_tokens) rememberSeatTokens(nid, r.seat_tokens);
                toast("平行宇宙已分叉");
                if (nid) go({ name: "match", matchId: nid });
              } catch (e) {
                toast(errorText(e), "err");
              }
            }}
          >
            从此处分叉（What-If）
          </Btn>
        </section>

        <section className="panel" style={{ padding: 16 }}>
          <H title="导出复盘" />
          <div className="row wrap" style={{ gap: 8 }}>
            {[
              ["markdown", "剧本 .md", "md"],
              ["html", "离线 .html", "html"],
              ["json", "脱敏 .json", "json"],
            ].map(([f, l, ext]) => (
              <Btn key={f} size="sm" onClick={() => api.download(`/api/v1/matches/${mid}/replay/export?format=${f}`, `${mid}.${ext}`).catch((e) => toast(errorText(e), "err"))}>
                {l}
              </Btn>
            ))}
          </div>
          {!over && (
            <Btn
              size="sm"
              variant="danger"
              style={{ marginTop: 12 }}
              onClick={() => {
                if (confirm("确定中止这局？无法恢复。")) api.god("POST", `/api/v1/matches/${mid}/god/abort`, { reason: "god_abort" }).catch((e) => toast(errorText(e), "err"));
              }}
            >
              中止对局
            </Btn>
          )}
        </section>
      </div>
    </div>
  );
}

function H({ title, note }: { title: string; note?: string }) {
  return (
    <div className="row" style={{ gap: 10, marginBottom: 12, alignItems: "baseline" }}>
      <h4 className="serif" style={{ margin: 0, fontSize: 18, color: "var(--tx-0)", fontWeight: 500 }}>{title}</h4>
      {note && (
        <span className="muted" style={{ fontSize: 12 }}>
          {note}
        </span>
      )}
    </div>
  );
}

function allowed(c: GodCardSpec, phase: string) {
  return c.allowed_phases.includes("*") || c.allowed_phases.includes(phase);
}

function CardTile({ c, phase, active, onOpen, disabled }: { c: GodCardSpec; phase: string; active: boolean; onOpen: () => void; disabled: boolean }) {
  const ok = allowed(c, phase);
  return (
    <motion.button
      layoutId={`gc-${c.card_id}`}
      onClick={onOpen}
      disabled={disabled}
      className="panel"
      whileHover={{ y: -3 }}
      whileTap={{ scale: 0.97 }}
      transition={spring.fluid}
      style={{
        textAlign: "left",
        padding: 14,
        borderRadius: 18,
        cursor: disabled ? "not-allowed" : "pointer",
        visibility: active ? "hidden" : "visible",
        opacity: ok && !disabled ? 1 : 0.55,
        minHeight: 118,
        background: "var(--bg-0)",
      }}
    >
      <motion.div layout="position" className="row between">
        <b style={{ fontSize: 14 }}>{c.name}</b>
        <span className={`pill ${ok && !disabled ? "live" : ""}`} style={{ height: 18, fontSize: 10 }}>
          {disabled ? "已结束" : ok ? "可用" : "阶段外"}
        </span>
      </motion.div>
      <motion.div layout="position" className="muted" style={{ fontSize: 12, marginTop: 6, lineHeight: 1.5, display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical", overflow: "hidden" }}>
        {c.description}
      </motion.div>
    </motion.button>
  );
}

function CardForm({ card, seats, onClose, onFire }: { card: GodCardSpec; seats: SeatOption[]; onClose: () => void; onFire: (body: Record<string, unknown>) => Promise<void> }) {
  const [params, setParams] = useState<Record<string, unknown>>(() => schemaDefaults(card.params_schema));
  const [timing, setTiming] = useState<string>(card.default_timing);
  const [ann, setAnn] = useState("");
  const [busy, setBusy] = useState(false);
  const missing = missingRequired(card.params_schema, params);
  // portal out of the bottom sheet: its transform would otherwise trap position:fixed
  return createPortal(
    <>
      <motion.div className="scrim" style={{ position: "fixed", zIndex: 74 }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose} />
      <div style={{ position: "fixed", inset: 0, display: "grid", placeItems: "center", zIndex: 75, pointerEvents: "none" }}>
        <motion.div
          layoutId={`gc-${card.card_id}`}
          className="panel"
          transition={spring.fluid}
          style={{ width: "min(560px, calc(100vw - 32px))", borderRadius: 18, padding: 22, pointerEvents: "auto", background: "var(--surface)", boxShadow: "var(--shadow-2)", maxHeight: "86vh", overflow: "auto" }}
        >
          <motion.div layout="position" className="row between">
            <b style={{ fontSize: 18 }}>{card.name}</b>
            <button className="btn ghost sm icon" onClick={onClose}>
              ✕
            </button>
          </motion.div>
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1, transition: { delay: 0.12 } }}>
            <p className="dim" style={{ fontSize: 13, marginTop: 6 }}>
              {card.description}
            </p>
            <div className="muted" style={{ fontSize: 12, marginBottom: 14 }}>
              允许阶段：{card.allowed_phases.join(" / ")} · {card.public_announcement ? "全场广播" : "不公开广播"}
            </div>
            <SchemaForm schema={card.params_schema} value={params} onChange={setParams} seats={seats} idPrefix={`gc-${card.card_id}`} />
            <div className="field" style={{ marginTop: 16 }}>
              <div className="field-label">生效时机</div>
              <Segmented id={`tm-${card.card_id}`} value={timing} onChange={setTiming} options={Object.entries(TIMING_LABEL).map(([value, label]) => ({ value, label }))} />
            </div>
            {card.public_announcement && (
              <div className="field" style={{ marginTop: 14 }}>
                <div className="field-label">自定义播报（可空）</div>
                <input className="input" value={ann} onChange={(e) => setAnn(e.target.value)} placeholder="留空用默认播报" />
              </div>
            )}
            <Btn
              variant="primary"
              style={{ marginTop: 18, width: "100%", height: 44 }}
              disabled={busy || missing.length > 0}
              onClick={async () => {
                setBusy(true);
                await onFire({ card_id: card.card_id, params, timing, announcement: ann.trim() || undefined });
                setBusy(false);
              }}
            >
              {missing.length ? `还差：${missing.join("、")}` : busy ? "投放中…" : "空投这张卡"}
            </Btn>
          </motion.div>
        </motion.div>
      </div>
    </>,
    document.body,
  );
}
