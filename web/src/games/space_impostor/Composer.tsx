import { AnimatePresence, motion } from "motion/react";
import { useEffect, useMemo, useState } from "react";
import type { ActionSpec } from "../../shell/api/types";
import { GenericComposer } from "../../shell/stage/GenericStage";
import type { ComposerProps } from "../../shell/stage/registry";
import { Avatar } from "../../shell/ui/kit";
import { Btn, Chip, Segmented, spring } from "../../shell/ui/motion";
import { ACTION_ZH, LABELS, roomName } from "./labels";

export function ImpostorComposer(props: ComposerProps) {
  const { legalActions } = props;
  const [type, setType] = useState(legalActions[0]?.action_type ?? "");
  useEffect(() => {
    if (!legalActions.some((a) => a.action_type === type)) setType(legalActions[0]?.action_type ?? "");
  }, [legalActions, type]);
  const spec = legalActions.find((a) => a.action_type === type);
  if (!spec) return <div className="empty">没有可执行的动作</div>;

  let body: React.ReactNode;
  if (spec.action_type === "action_turn") body = <TurnForm spec={spec} {...props} />;
  else if (spec.action_type === "meeting_vote") body = <VoteForm spec={spec} {...props} />;
  else if (spec.action_type === "meeting_speech" || spec.action_type === "last_words") body = <SpeechForm spec={spec} {...props} />;
  else if (spec.action_type === "post_game_chat") body = <AfterPartyForm spec={spec} {...props} />;
  else body = <GenericComposer {...props} legalActions={[spec]} labels={LABELS} />;

  return (
    <div className="col" style={{ gap: 14 }}>
      {legalActions.length > 1 && (
        <Segmented id="si-act" value={spec.action_type} onChange={setType} options={legalActions.map((a) => ({ value: a.action_type, label: (LABELS.actions as Record<string, string>)[a.action_type] ?? a.label }))} />
      )}
      {body}
    </div>
  );
}

const enumOf = (spec: ActionSpec, f: string): any[] => ((spec.params_schema.properties?.[f]?.enum as any[]) ?? []).filter((x) => x !== null);

function Thought({ v, set }: { v: string; set: (s: string) => void }) {
  return (
    <div className="field">
      <div className="field-label">
        内心 OS <span className="hint">只有上帝看得到</span>
      </div>
      <textarea className="textarea" rows={2} value={v} onChange={(e) => set(e.target.value)} placeholder="比如：Rigel 在货舱停太久了，有点可疑…" />
    </div>
  );
}

function ErrorLine({ error }: { error: string | null }) {
  return (
    <AnimatePresence>
      {error && (
        <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} className="pill danger" style={{ height: "auto", padding: "8px 12px", whiteSpace: "normal", lineHeight: 1.5 }}>
          {error}
        </motion.div>
      )}
    </AnimatePresence>
  );
}

function TurnForm({ spec, view, seats, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const hints = (spec.params_schema.x_hints ?? {}) as Record<string, any>;
  const here: string = hints.current_room ?? view?.private_state?.self?.room ?? "";
  const walk: string[] = hints.walk_rooms ?? [];
  const vent: string[] = hints.vent_rooms ?? [];
  const taskRooms: string[] = hints.task_rooms ?? [];
  const fixRooms: string[] = hints.fix_rooms ?? [];
  const actions = enumOf(spec, "room_action");
  const sabTypes = enumOf(spec, "sabotage_type");
  const killT: string[] = hints.killable_targets ?? enumOf(spec, "target_seat_id");
  const shootT: string[] = hints.shootable_targets ?? [];
  const props = spec.params_schema.properties ?? {};

  const [dest, setDest] = useState<{ mode: string; room: string }>({ mode: "stay", room: here });
  const [act, setAct] = useState<string>(actions.includes("do_task") && taskRooms.includes(here) ? "do_task" : "idle");
  const [target, setTarget] = useState<string | null>(null);
  const [sab, setSab] = useState<string | null>(sabTypes[0] ?? null);
  const [whisper, setWhisper] = useState("");
  const [chat, setChat] = useState("");
  const [thought, setThought] = useState("");

  const needsTarget = act === "kill" || act === "sheriff_shoot";
  const targets = act === "kill" ? killT : act === "sheriff_shoot" ? shootT : [];
  const stayOnly = needsTarget || act === "report_body" || act === "call_meeting";
  useEffect(() => {
    if (stayOnly && dest.mode !== "stay") setDest({ mode: "stay", room: here });
  }, [stayOnly]); // eslint-disable-line react-hooks/exhaustive-deps

  const options = useMemo(
    () => [{ mode: "stay", room: here }, ...walk.map((r) => ({ mode: "walk", room: r })), ...vent.map((r) => ({ mode: "vent", room: r }))],
    [here, walk.join(), vent.join()], // eslint-disable-line react-hooks/exhaustive-deps
  );

  const ready = !!dest.room && !!act && (!needsTarget || !!target) && (act !== "sabotage" || !!sab);
  const submit = () => {
    const payload: Record<string, unknown> = { move_mode: dest.mode, move_to: dest.room, room_action: act };
    if (needsTarget) payload.target_seat_id = target;
    if (act === "sabotage") payload.sabotage_type = sab;
    if (whisper.trim()) payload.whisper = whisper.trim();
    if (chat.trim()) payload.impostor_chat = chat.trim();
    onSubmit("action_turn", payload, thought.trim() || undefined);
  };

  return (
    <div className="col" style={{ gap: 14 }}>
      <div className="field">
        <div className="field-label">
          去哪 <span className="hint">当前在 {roomName(view, here)}</span>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(118px,1fr))", gap: 6 }}>
          {options.map((o) => {
            const on = dest.mode === o.mode && dest.room === o.room;
            const dis = stayOnly && o.mode !== "stay";
            return (
              <motion.button
                key={`${o.mode}-${o.room}`}
                disabled={dis}
                onClick={() => setDest(o)}
                whileTap={{ scale: 0.95 }}
                transition={spring.bouncy}
                style={{
                  position: "relative",
                  textAlign: "left",
                  padding: "9px 10px",
                  borderRadius: 10,
                  border: `1px solid ${o.mode === "vent" ? "rgba(192,132,252,0.35)" : "var(--line-2)"}`,
                  background: "#fff",
                  cursor: dis ? "not-allowed" : "pointer",
                  opacity: dis ? 0.35 : 1,
                  color: on ? "#fff" : "var(--tx-0)",
                }}
              >
                {on && <motion.i layoutId="dest-on" style={{ position: "absolute", inset: -1, borderRadius: 10, background: o.mode === "vent" ? "var(--vent)" : "var(--ink)" }} transition={spring.snappy} />}
                <span style={{ position: "relative", display: "block", fontWeight: 600, fontSize: 13 }}>{roomName(view, o.room)}</span>
                <span style={{ position: "relative", display: "block", fontSize: 11, opacity: 0.65 }}>
                  {o.mode === "stay" ? "原地不动" : o.mode === "vent" ? "钻管道" : "走廊"}
                  {taskRooms.includes(o.room) && " · 有任务"}
                  {fixRooms.includes(o.room) && " · 可修复"}
                </span>
              </motion.button>
            );
          })}
        </div>
      </div>

      <div className="field">
        <div className="field-label">做什么</div>
        <div className="row wrap" style={{ gap: 6 }}>
          {actions.map((a) => (
            <Chip key={a} active={act === a} layoutGroup="si-ra" onClick={() => setAct(a)}>
              {ACTION_ZH[a] ?? a}
            </Chip>
          ))}
        </div>
      </div>

      <AnimatePresence initial={false}>
        {needsTarget && (
          <motion.div key="tg" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} transition={spring.fluid} className="field" style={{ overflow: "hidden" }}>
            <div className="field-label">对谁下手 <span className="hint">必须回合初同房且原地不动</span></div>
            <div className="row wrap" style={{ gap: 6 }}>
              {targets.map((sid) => {
                const s = seats.find((x) => x.seat_id === sid);
                return (
                  <Chip key={sid} active={target === sid} layoutGroup="si-tg" onClick={() => setTarget(sid)}>
                    <i className="dot" style={{ color: s?.avatar_color }} />
                    {s?.display_name ?? sid}
                  </Chip>
                );
              })}
              {!targets.length && <span className="muted" style={{ fontSize: 12.5 }}>这里没有可选目标</span>}
            </div>
          </motion.div>
        )}
        {act === "sabotage" && (
          <motion.div key="sb" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }} transition={spring.fluid} className="field" style={{ overflow: "hidden" }}>
            <div className="field-label">破坏类型</div>
            <div className="row wrap" style={{ gap: 6 }}>
              {sabTypes.map((t) => (
                <Chip key={t} active={sab === t} layoutGroup="si-sb" onClick={() => setSab(t)}>
                  {LABELS.enums[t] ?? t}
                </Chip>
              ))}
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {"whisper" in props && (
        <div className="field">
          <div className="field-label">
            低语 <span className="hint">离开前对同房的人说（≤80 字）</span>
          </div>
          <input className="input" maxLength={80} value={whisper} onChange={(e) => setWhisper(e.target.value)} placeholder="可空" />
        </div>
      )}
      {"impostor_chat" in props && (
        <div className="field">
          <div className="field-label">
            内鬼密聊 <span className="hint">只有同伙看得到</span>
          </div>
          <input className="input" maxLength={80} value={chat} onChange={(e) => setChat(e.target.value)} placeholder="可空" />
        </div>
      )}
      <Thought v={thought} set={setThought} />
      <ErrorLine error={error} />
      <Btn variant="primary" disabled={!ready || submitting} onClick={submit} style={{ height: 44 }}>
        {submitting ? "提交中…" : `确认：${dest.mode === "stay" ? "留在" : dest.mode === "vent" ? "钻到" : "前往"}${roomName(view, dest.room)} · ${ACTION_ZH[act] ?? act}`}
      </Btn>
    </div>
  );
}

function SpeechForm({ spec, seats, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const p = spec.params_schema.properties ?? {};
  const max = (p.public_speech?.maxLength as number) ?? 350;
  const challenge = enumOf(spec, "challenge_target");
  const [text, setText] = useState("");
  const [tgt, setTgt] = useState<string | null>(null);
  const [thought, setThought] = useState("");
  return (
    <div className="col" style={{ gap: 14 }}>
      <div className="muted" style={{ fontSize: 12.5 }}>
        {spec.description}
      </div>
      <div className="field">
        <div className="field-label">{spec.action_type === "last_words" ? "遗言" : "公开发言"}</div>
        <textarea className="textarea" rows={4} maxLength={max} value={text} onChange={(e) => setText(e.target.value)} placeholder="摆证据、甩锅、或者保持沉默…" />
        <div className="counter num">
          {text.length}/{max}
        </div>
      </div>
      {challenge.length > 0 && (
        <div className="field">
          <div className="field-label">
            点名质询 <span className="hint">可选，被点名的人要答辩</span>
          </div>
          <div className="row wrap" style={{ gap: 6 }}>
            {challenge.map((sid) => {
              const s = seats.find((x) => x.seat_id === sid);
              return (
                <Chip key={sid} active={tgt === sid} layoutGroup="si-ch" onClick={() => setTgt(tgt === sid ? null : sid)}>
                  <i className="dot" style={{ color: s?.avatar_color }} />
                  {s?.display_name ?? sid}
                </Chip>
              );
            })}
          </div>
        </div>
      )}
      <Thought v={thought} set={setThought} />
      <ErrorLine error={error} />
      <Btn variant="primary" style={{ height: 44 }} disabled={submitting || !text.trim()} onClick={() => onSubmit(spec.action_type, { public_speech: text.trim(), ...(tgt ? { challenge_target: tgt } : {}) }, thought.trim() || undefined)}>
        {submitting ? "提交中…" : "发言"}
      </Btn>
    </div>
  );
}

function AfterPartyForm({ spec, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const max = (spec.params_schema.properties?.comment?.maxLength as number) ?? 180;
  const [text, setText] = useState("");
  return (
    <div className="col" style={{ gap: 14 }}>
      <div className="muted" style={{ fontSize: 12.5, lineHeight: 1.6 }}>
        {spec.description}
      </div>
      <div className="field">
        <div className="field-label">
          赛后感言 <span className="hint">所有人都能看到，身份已经全部公开</span>
        </div>
        <textarea className="textarea" rows={4} maxLength={max} value={text} onChange={(e) => setText(e.target.value)} placeholder="复盘、锐评、吐槽刚才的操作…" />
        <div className="counter num">
          {text.length}/{max}
        </div>
      </div>
      <ErrorLine error={error} />
      <Btn variant="primary" style={{ height: 44 }} disabled={submitting || !text.trim()} onClick={() => onSubmit("post_game_chat", { comment: text.trim().slice(0, max) })}>
        {submitting ? "提交中…" : "发送赛后感言"}
      </Btn>
    </div>
  );
}

function VoteForm({ spec, seats, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const opts = enumOf(spec, "vote_target");
  const [v, setV] = useState<string | null>(null);
  const [thought, setThought] = useState("");
  return (
    <div className="col" style={{ gap: 14 }}>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(92px,1fr))", gap: 8 }}>
        {opts.map((sid) => {
          const s = seats.find((x) => x.seat_id === sid);
          const on = v === sid;
          return (
            <motion.button
              key={sid}
              onClick={() => setV(sid)}
              whileTap={{ scale: 0.93 }}
              animate={{ scale: on ? 1.04 : 1 }}
              transition={spring.bouncy}
              className="col"
              style={{
                alignItems: "center",
                gap: 6,
                padding: "12px 6px",
                borderRadius: 16,
                cursor: "pointer",
                border: `1.5px solid ${on ? (s?.avatar_color ?? "var(--accent)") : "var(--line-2)"}`,
                background: on ? `${s?.avatar_color ?? "#141413"}14` : "#fff",
                color: "var(--tx-0)",
              }}
            >
              {s ? <Avatar name={s.display_name} color={s.avatar_color} size="lg" /> : <span className="serif" style={{ fontSize: 22, lineHeight: "44px", width: 44, height: 44, borderRadius: "50%", border: "1.5px dashed var(--line-2)", display: "grid", placeItems: "center", color: "var(--tx-2)" }}>–</span>}
              <span style={{ fontSize: 12.5, fontWeight: 600 }}>{s?.display_name ?? (sid === "skip" ? "弃票" : sid)}</span>
            </motion.button>
          );
        })}
      </div>
      <Thought v={thought} set={setThought} />
      <ErrorLine error={error} />
      <Btn variant={v && v !== "skip" ? "danger" : "primary"} style={{ height: 44 }} disabled={!v || submitting} onClick={() => onSubmit("meeting_vote", { vote_target: v }, thought.trim() || undefined)}>
        {submitting ? "提交中…" : v ? (v === "skip" ? "确认弃票" : `投给 ${seats.find((s) => s.seat_id === v)?.display_name}`) : "选一个人"}
      </Btn>
    </div>
  );
}
