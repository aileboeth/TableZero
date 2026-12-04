import { AnimatePresence, motion } from "motion/react";
import { useEffect, useMemo, useState } from "react";
import type { ActionSpec, SeatInfo, ViewProjection } from "../../shell/api/types";
import { GenericComposer } from "../../shell/stage/GenericStage";
import type { ComposerProps } from "../../shell/stage/registry";
import { Avatar } from "../../shell/ui/kit";
import { Btn, Chip, Segmented, spring } from "../../shell/ui/motion";
import { ACTION_ZH, LABELS, fmtSeat, seatNo } from "./labels";
import { RoleGlyph, SheriffBadgeIcon } from "./VillageTable";

function propSchema(spec: ActionSpec, field: string): Record<string, any> | undefined {
  return spec.params_schema?.properties?.[field] as Record<string, any> | undefined;
}

function enumOf(spec: ActionSpec, field: string): string[] {
  const p = propSchema(spec, field);
  if (!p) return [];
  const out: string[] = [];
  const collect = (arr?: unknown[]) => {
    for (const v of arr ?? []) {
      if (typeof v === "string" && !out.includes(v)) out.push(v);
    }
  };
  collect(p.enum as unknown[] | undefined);
  for (const branch of (p.anyOf ?? p.oneOf ?? []) as Record<string, any>[]) {
    collect(branch?.enum as unknown[] | undefined);
  }
  return out;
}

function allowsNull(spec: ActionSpec, field: string): boolean {
  const p = propSchema(spec, field);
  if (!p) return true;
  if (p.type === "null" || (Array.isArray(p.type) && p.type.includes("null"))) return true;
  if (Array.isArray(p.enum) && p.enum.includes(null)) return true;
  for (const branch of (p.anyOf ?? p.oneOf ?? []) as Record<string, any>[]) {
    if (branch?.type === "null" || (Array.isArray(branch?.enum) && branch.enum.includes(null))) return true;
  }
  return false;
}

function maxLenOf(spec: ActionSpec, field: string, fallback: number): number {
  const p = propSchema(spec, field);
  if (typeof p?.maxLength === "number") return p.maxLength;
  for (const branch of (p?.anyOf ?? p?.oneOf ?? []) as Record<string, any>[]) {
    if (typeof branch?.maxLength === "number") return branch.maxLength;
  }
  return fallback;
}

function resolveSeatOptions(
  spec: ActionSpec,
  field: string,
  view: ViewProjection | null,
  seats: SeatInfo[],
  filterFn?: (sid: string) => boolean,
): string[] {
  const explicit = enumOf(spec, field);
  if (explicit.length > 0) return filterFn ? explicit.filter(filterFn) : explicit;
  const alive: string[] = view?.public_board?.alive_seats ?? seats.map((s) => s.seat_id);
  return filterFn ? alive.filter(filterFn) : alive;
}

export function WerewolfComposer(props: ComposerProps) {
  const { legalActions } = props;
  const [type, setType] = useState(legalActions[0]?.action_type ?? "");
  useEffect(() => {
    if (!legalActions.some((a) => a.action_type === type)) {
      setType(legalActions[0]?.action_type ?? "");
    }
  }, [legalActions, type]);

  const spec = legalActions.find((a) => a.action_type === type);
  if (!spec) return <div className="empty">当前没有可执行的动作</div>;

  let body: React.ReactNode;
  switch (spec.action_type) {
    case "wolf_discuss":
      body = <WolfDiscussForm spec={spec} {...props} />;
      break;
    case "wolf_kill":
    case "guard_protect":
    case "seer_check":
    case "sheriff_vote":
    case "day_vote":
    case "sheriff_transfer":
      body = <TargetChoiceForm spec={spec} {...props} />;
      break;
    case "witch_act":
      body = <WitchActForm spec={spec} {...props} />;
      break;
    case "sheriff_enroll":
      body = <SheriffEnrollForm spec={spec} {...props} />;
      break;
    case "sheriff_speech":
      body = <SheriffSpeechForm spec={spec} {...props} />;
      break;
    case "day_speak":
      body = <DaySpeakForm spec={spec} {...props} />;
      break;
    case "wolf_explode":
      body = <WolfExplodeForm spec={spec} {...props} />;
      break;
    case "hunter_shoot":
      body = <HunterShootForm spec={spec} {...props} />;
      break;
    case "leave_last_words":
      body = <LastWordsForm spec={spec} {...props} />;
      break;
    case "post_game_comment":
      body = <PostGameForm spec={spec} {...props} />;
      break;
    default:
      body = <GenericComposer {...props} legalActions={[spec]} labels={LABELS} />;
      break;
  }

  return (
    <div className="col" style={{ gap: 14 }}>
      {legalActions.length > 1 && (
        <Segmented
          id="ww-act-switch"
          value={spec.action_type}
          onChange={setType}
          options={legalActions.map((a) => ({
            value: a.action_type,
            label: ACTION_ZH[a.action_type] ?? a.label,
          }))}
        />
      )}
      {body}
    </div>
  );
}

function ThoughtField({ v, set }: { v: string; set: (s: string) => void }) {
  return (
    <div className="field">
      <div className="field-label">
        内心 OS <span className="hint">仅上帝复盘可见，绝不公开</span>
      </div>
      <textarea
        className="textarea"
        rows={2}
        value={v}
        onChange={(e) => set(e.target.value)}
        placeholder="记下你的真实推理或战术意图…"
      />
    </div>
  );
}

function ErrorBanner({ error }: { error: string | null }) {
  return (
    <AnimatePresence>
      {error && (
        <motion.div
          initial={{ opacity: 0, height: 0 }}
          animate={{ opacity: 1, height: "auto" }}
          exit={{ opacity: 0, height: 0 }}
          className="pill danger"
          style={{ height: "auto", padding: "8px 12px", whiteSpace: "normal", lineHeight: 1.5 }}
        >
          {error}
        </motion.div>
      )}
    </AnimatePresence>
  );
}

function SeatGridPicker({
  options,
  value,
  onSelect,
  view,
  seats,
  nullOption,
  badges,
}: {
  options: string[];
  value: string | null | undefined;
  onSelect: (v: string | null) => void;
  view: ViewProjection | null;
  seats: SeatInfo[];
  nullOption?: { label: string; sub?: string };
  badges?: Record<string, { text: string; tone?: string }>;
}) {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(104px, 1fr))", gap: 8 }}>
      {options.map((sid) => {
        const s = seats.find((x) => x.seat_id === sid);
        const on = value === sid;
        const no = seatNo(view, seats, sid);
        const badge = badges?.[sid];
        return (
          <motion.button
            key={sid}
            type="button"
            onClick={() => onSelect(sid)}
            whileTap={{ scale: 0.95 }}
            transition={spring.bouncy}
            className="col"
            style={{
              alignItems: "center",
              gap: 5,
              padding: "10px 6px",
              borderRadius: 14,
              cursor: "pointer",
              border: `1.5px solid ${on ? (s?.avatar_color ?? "var(--accent)") : "var(--line-2)"}`,
              background: on ? "#fbf3ee" : "#ffffff",
              color: "var(--tx-0)",
            }}
          >
            {s ? <Avatar name={s.display_name} color={s.avatar_color} /> : null}
            <span style={{ fontSize: 12.5, fontWeight: 600 }} className="ellipsis">
              <span className="mono">{no > 0 ? `${no}号 ` : ""}</span>
              {s?.display_name ?? sid}
            </span>
            {badge && (
              <span className={`pill ${badge.tone ?? ""}`} style={{ height: 17, fontSize: 10 }}>
                {badge.text}
              </span>
            )}
          </motion.button>
        );
      })}
      {nullOption && (
        <motion.button
          type="button"
          onClick={() => onSelect(null)}
          whileTap={{ scale: 0.95 }}
          transition={spring.bouncy}
          className="col"
          style={{
            alignItems: "center",
            justifyContent: "center",
            gap: 4,
            padding: "10px 8px",
            borderRadius: 14,
            cursor: "pointer",
            border: `1.5px dashed ${value === null ? "var(--ink)" : "var(--line-2)"}`,
            background: value === null ? "var(--bg-1)" : "#ffffff",
            color: "var(--tx-0)",
          }}
        >
          <span
            className="serif"
            style={{
              width: 34,
              height: 34,
              borderRadius: "50%",
              border: "1px solid var(--line-2)",
              display: "grid",
              placeItems: "center",
              fontSize: 16,
              color: "var(--tx-2)",
            }}
          >
            —
          </span>
          <span style={{ fontSize: 12.5, fontWeight: 600 }}>{nullOption.label}</span>
          {nullOption.sub && (
            <span className="muted" style={{ fontSize: 10.5 }}>
              {nullOption.sub}
            </span>
          )}
        </motion.button>
      )}
    </div>
  );
}

/* 1. Wolf Night Conspiracy */
function WolfDiscussForm({ spec, view, seats, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const max = maxLenOf(spec, "message", 180);
  const targets = resolveSeatOptions(spec, "suggest_target", view, seats);
  const mates = new Set<string>(view?.private_state?.teammates ?? []);
  const [msg, setMsg] = useState("");
  const [suggest, setSuggest] = useState<string | null>(null);
  const [thought, setThought] = useState("");

  return (
    <div className="col" style={{ gap: 13 }}>
      <div className="field">
        <div className="field-label">
          狼频密谋发言 <span className="hint">仅狼队友可见</span>
        </div>
        <textarea
          className="textarea"
          rows={3}
          maxLength={max}
          value={msg}
          onChange={(e) => setMsg(e.target.value)}
          placeholder="和队友商量今夜刀口与明天白天的战术分工（如谁悍跳预言家、谁倒钩）…"
        />
        <div className="counter num">
          {msg.length}/{max}
        </div>
      </div>

      {targets.length > 0 && (
        <div className="field">
          <div className="field-label">
            建议今夜刀口 <span className="hint">可选，再点一次取消</span>
          </div>
          <div className="row wrap" style={{ gap: 6 }}>
            {targets.map((sid) => (
              <Chip key={sid} active={suggest === sid} layoutGroup="ww-wsug" onClick={() => setSuggest(suggest === sid ? null : sid)}>
                {fmtSeat(view, seats, sid)}
                {mates.has(sid) ? " (队友)" : ""}
              </Chip>
            ))}
          </div>
        </div>
      )}

      <ThoughtField v={thought} set={setThought} />
      <ErrorBanner error={error} />
      <Btn
        variant="danger"
        style={{ height: 42 }}
        disabled={submitting || !msg.trim()}
        onClick={() =>
          onSubmit(
            "wolf_discuss",
            { message: msg.trim().slice(0, max), suggest_target: suggest },
            thought.trim() || undefined,
          )
        }
      >
        {submitting ? "发送中…" : "发送狼频密谋"}
      </Btn>
    </div>
  );
}

/* 2. Target Selection Forms: wolf_kill, guard_protect, seer_check, sheriff_vote, day_vote, sheriff_transfer */
function TargetChoiceForm({
  spec,
  view,
  seats,
  selfSeatId,
  submitting,
  error,
  onSubmit,
}: ComposerProps & { spec: ActionSpec }) {
  const act = spec.action_type;
  const ps = view?.private_state ?? {};
  const pb = view?.public_board ?? {};
  const canNull = allowsNull(spec, "target");

  const options = useMemo(
    () =>
      resolveSeatOptions(spec, "target", view, seats, (sid) => {
        if (act === "seer_check" && sid === selfSeatId) return false;
        if (act === "guard_protect" && ps.guard_state?.last_guarded === sid) return false;
        return true;
      }),
    [spec, view, seats, act, selfSeatId, ps.guard_state?.last_guarded],
  );

  // Undefined = nothing picked yet; null = explicit null option picked
  const [selected, setSelected] = useState<string | null | undefined>(undefined);
  const [thought, setThought] = useState("");

  useEffect(() => {
    setSelected(undefined);
  }, [act, spec]);

  const badges = useMemo(() => {
    const m: Record<string, { text: string; tone?: string }> = {};
    if (act === "wolf_kill") {
      for (const tid of ps.teammates ?? []) m[tid] = { text: "自刀队友", tone: "danger" };
      if (tidSelf(selfSeatId)) m[selfSeatId] = { text: "自刀", tone: "warn" };
    }
    if (act === "seer_check") {
      for (const c of ps.seer_checks ?? []) {
        m[c.target] = {
          text: c.result === "werewolf" ? "已查·查杀" : "已查·金水",
          tone: c.result === "werewolf" ? "danger" : "live",
        };
      }
    }
    if (act === "guard_protect") {
      m[selfSeatId] = { text: "自守", tone: "info" };
    }
    if (pb.sheriff_seat) {
      m[pb.sheriff_seat] = m[pb.sheriff_seat] ?? { text: "警长", tone: "warn" };
    }
    return m;
  }, [act, ps.teammates, ps.seer_checks, selfSeatId, pb.sheriff_seat]);

  const nullOption = canNull
    ? act === "wolf_kill"
      ? { label: "空刀", sub: "今夜不袭击" }
      : act === "guard_protect"
        ? { label: "空守", sub: "今夜不守护" }
        : act === "sheriff_transfer"
          ? { label: "撕毁警徽", sub: "本局不再有警长" }
          : { label: "弃票", sub: "不投给任何人" }
    : undefined;

  const isSheriffVoter = act === "day_vote" && pb.sheriff_seat === selfSeatId;
  const ready = selected !== undefined && (selected !== null || canNull);

  const btnText = () => {
    if (submitting) return "提交中…";
    if (selected === undefined) return "请选择目标席位";
    if (selected === null) return `确认：${nullOption?.label ?? "跳过"}`;
    const who = fmtSeat(view, seats, selected);
    if (act === "wolf_kill") return `确认落刀：${who}`;
    if (act === "guard_protect") return `确认守护：${who}`;
    if (act === "seer_check") return `确认查验：${who}`;
    if (act === "sheriff_transfer") return `移交警徽给 ${who}`;
    return `确认投给 ${who}`;
  };

  return (
    <div className="col" style={{ gap: 13 }}>
      <div className="row between" style={{ fontSize: 12.5 }}>
        <span className="muted">{spec.description}</span>
        {isSheriffVoter && (
          <span className="row pill warn" style={{ gap: 4 }}>
            <SheriffBadgeIcon size={12} /> 警长 1.5 票
          </span>
        )}
      </div>

      {act === "guard_protect" && ps.guard_state?.last_guarded && (
        <div className="muted" style={{ fontSize: 12 }}>
          昨夜已守护 <b>{fmtSeat(view, seats, ps.guard_state.last_guarded)}</b>，今夜不可连续守护同一人。
        </div>
      )}

      <SeatGridPicker
        options={options}
        value={selected}
        onSelect={setSelected}
        view={view}
        seats={seats}
        nullOption={nullOption}
        badges={badges}
      />

      <ThoughtField v={thought} set={setThought} />
      <ErrorBanner error={error} />
      <Btn
        variant={act === "wolf_kill" || (act === "day_vote" && selected) ? "danger" : "primary"}
        style={{ height: 42 }}
        disabled={!ready || submitting}
        onClick={() => onSubmit(act, { target: selected ?? null }, thought.trim() || undefined)}
      >
        {btnText()}
      </Btn>
    </div>
  );
}

function tidSelf(sid: string) {
  return Boolean(sid);
}

/* 3. Witch Apothecary Console */
function WitchActForm({ spec, view, seats, selfSeatId, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const ws = view?.private_state?.witch_state ?? {};
  const allowedActions = enumOf(spec, "action");
  const canSave =
    (allowedActions.length ? allowedActions.includes("save") : !!ws.has_antidote && !!ws.tonight_wolf_target) &&
    !!ws.tonight_wolf_target &&
    (ws.tonight_wolf_target !== selfSeatId || ws.can_self_save !== false);
  const canPoison = allowedActions.length ? allowedActions.includes("poison") : !!ws.has_poison;
  const poisonTargets = useMemo(
    () => resolveSeatOptions(spec, "target", view, seats, (sid) => sid !== selfSeatId),
    [spec, view, seats, selfSeatId],
  );

  const [mode, setMode] = useState<"save" | "poison" | "pass">(canSave ? "save" : "pass");
  const [poisonTarget, setPoisonTarget] = useState<string | null>(null);
  const [thought, setThought] = useState("");

  useEffect(() => {
    if (mode === "save" && !canSave) setMode("pass");
    if (mode === "poison" && !canPoison) setMode("pass");
  }, [canSave, canPoison, mode]);

  const ready = mode === "pass" || (mode === "save" && canSave) || (mode === "poison" && canPoison && !!poisonTarget);

  const handleSubmit = () => {
    let target: string | null = null;
    if (mode === "save") {
      const saveEx = spec.examples?.find((ex) => ex.action === "save");
      target = saveEx && "target" in saveEx ? ((saveEx.target as string | null) ?? null) : (ws.tonight_wolf_target ?? null);
    } else if (mode === "poison") {
      target = poisonTarget;
    }
    onSubmit("witch_act", { action: mode, target }, thought.trim() || undefined);
  };

  return (
    <div className="col" style={{ gap: 13 }}>
      {/* Tonight's victim banner */}
      <div
        style={{
          padding: "10px 13px",
          borderRadius: 12,
          background: "var(--bg-0)",
          border: "1px solid var(--line)",
          fontSize: 12.8,
        }}
      >
        <div className="row between">
          <span className="row" style={{ gap: 6, fontWeight: 600 }}>
            <RoleGlyph role="witch" size={15} color="#7b6ba8" />
            女巫魔药台
          </span>
          <span className="muted" style={{ fontSize: 11.5 }}>
            每夜最多使用一瓶药水
          </span>
        </div>
        <div style={{ marginTop: 6 }}>
          {ws.has_antidote ? (
            ws.tonight_wolf_target ? (
              <span>
                今夜被狼人袭击的是：<b style={{ color: "var(--danger)" }}>{fmtSeat(view, seats, ws.tonight_wolf_target)}</b>
                {ws.tonight_wolf_target === selfSeatId && ws.can_self_save === false && (
                  <span className="muted">（本局规则今夜不可自救）</span>
                )}
              </span>
            ) : (
              <span className="dim">今夜狼人选择空刀，无人遇袭。</span>
            )
          ) : (
            <span className="muted">解药已用尽，无法感知今夜刀口。</span>
          )}
        </div>
      </div>

      {/* Mode selector */}
      <div className="row wrap" style={{ gap: 6 }}>
        {canSave && (
          <Chip active={mode === "save"} layoutGroup="ww-witch" onClick={() => setMode("save")}>
            解药救起 {fmtSeat(view, seats, ws.tonight_wolf_target)}
          </Chip>
        )}
        {canPoison && (
          <Chip active={mode === "poison"} layoutGroup="ww-witch" onClick={() => setMode("poison")}>
            使用毒药毒人
          </Chip>
        )}
        <Chip active={mode === "pass"} layoutGroup="ww-witch" onClick={() => setMode("pass")}>
          今夜不用药
        </Chip>
      </div>

      {mode === "poison" && (
        <div className="field">
          <div className="field-label">
            选择毒杀目标 <span className="hint">毒药无视守卫且封锁猎人枪口</span>
          </div>
          <SeatGridPicker
            options={poisonTargets}
            value={poisonTarget}
            onSelect={setPoisonTarget}
            view={view}
            seats={seats}
          />
        </div>
      )}

      <ThoughtField v={thought} set={setThought} />
      <ErrorBanner error={error} />
      <Btn variant={mode === "poison" ? "danger" : "primary"} style={{ height: 42 }} disabled={!ready || submitting} onClick={handleSubmit}>
        {submitting
          ? "提交中…"
          : mode === "save"
            ? `使用解药救起 ${fmtSeat(view, seats, ws.tonight_wolf_target)}`
            : mode === "poison"
              ? poisonTarget
                ? `使用毒药毒杀 ${fmtSeat(view, seats, poisonTarget)}`
                : "请选择毒杀目标"
              : "确认今夜不用药"}
      </Btn>
    </div>
  );
}

/* 4. Sheriff Campaign Enrollment */
function SheriffEnrollForm({ submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const [run, setRun] = useState<boolean>(true);
  const [thought, setThought] = useState("");

  return (
    <div className="col" style={{ gap: 13 }}>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
        <button
          type="button"
          onClick={() => setRun(true)}
          style={{
            padding: "14px 12px",
            borderRadius: 14,
            textAlign: "left",
            cursor: "pointer",
            border: `1.5px solid ${run ? "#b7791f" : "var(--line-2)"}`,
            background: run ? "#fdf8ec" : "#ffffff",
          }}
        >
          <div className="row" style={{ gap: 6, fontWeight: 700, fontSize: 14 }}>
            <SheriffBadgeIcon size={16} />
            举手上警
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 4, lineHeight: 1.5 }}>
            参与警长竞选演说（当选获 1.5 票放逐权重与末置归票位，但失去本轮警长投票权）
          </div>
        </button>

        <button
          type="button"
          onClick={() => setRun(false)}
          style={{
            padding: "14px 12px",
            borderRadius: 14,
            textAlign: "left",
            cursor: "pointer",
            border: `1.5px solid ${!run ? "var(--ink)" : "var(--line-2)"}`,
            background: !run ? "var(--bg-1)" : "#ffffff",
          }}
        >
          <div style={{ fontWeight: 700, fontSize: 14 }}>留在警下</div>
          <div className="muted" style={{ fontSize: 12, marginTop: 4, lineHeight: 1.5 }}>
            不参与竞选，保留警下投票权，听完候选人演说后投票选出警长
          </div>
        </button>
      </div>

      <ThoughtField v={thought} set={setThought} />
      <ErrorBanner error={error} />
      <Btn
        variant="primary"
        style={{ height: 42 }}
        disabled={submitting}
        onClick={() => onSubmit("sheriff_enroll", { run }, thought.trim() || undefined)}
      >
        {submitting ? "提交中…" : run ? "确认上警竞选" : "确认留在警下"}
      </Btn>
    </div>
  );
}

/* 5. Sheriff Campaign Speech / Quit */
function SheriffSpeechForm({ spec, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const max = maxLenOf(spec, "speech", 450);
  const [quit, setQuit] = useState(false);
  const [speech, setSpeech] = useState("");
  const [thought, setThought] = useState("");

  const effectiveSpeech = speech.trim() || (quit ? "我选择退水，把警徽让给真预言家。" : "");

  return (
    <div className="col" style={{ gap: 13 }}>
      <div className="row" style={{ gap: 6 }}>
        <Chip active={!quit} layoutGroup="ww-shsp" onClick={() => setQuit(false)}>
          发表竞选演说
        </Chip>
        <Chip active={quit} layoutGroup="ww-shsp" onClick={() => setQuit(true)}>
          宣布退水（退出竞选）
        </Chip>
      </div>

      <div className="field">
        <div className="field-label">
          {quit ? "退水表态" : "竞选演说"} <span className="hint">全员公开可见</span>
        </div>
        <textarea
          className="textarea"
          rows={4}
          maxLength={max}
          value={speech}
          onChange={(e) => setSpeech(e.target.value)}
          placeholder={quit ? "可留空（默认发送标准退水声明）或简述退水理由…" : "报查验、聊心路历程、争取警下好人选票…"}
        />
        <div className="counter num">
          {speech.length}/{max}
        </div>
      </div>

      <ThoughtField v={thought} set={setThought} />
      <ErrorBanner error={error} />
      <Btn
        variant="primary"
        style={{ height: 42 }}
        disabled={submitting || !effectiveSpeech}
        onClick={() =>
          onSubmit(
            "sheriff_speech",
            { speech: effectiveSpeech.slice(0, max), quit_campaign: quit },
            thought.trim() || undefined,
          )
        }
      >
        {submitting ? "提交中…" : quit ? "确认退水并发言" : "发表竞选演说"}
      </Btn>
    </div>
  );
}

/* 6. Daytime Speech + Call Vote Target */
function DaySpeakForm({ spec, view, seats, selfSeatId, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const max = maxLenOf(spec, "speech", 450);
  const callTargets = useMemo(
    () => resolveSeatOptions(spec, "call_vote_target", view, seats, (sid) => sid !== selfSeatId),
    [spec, view, seats, selfSeatId],
  );
  const [speech, setSpeech] = useState("");
  const [callTarget, setCallTarget] = useState<string | null>(null);
  const [thought, setThought] = useState("");
  const isSheriff = view?.public_board?.sheriff_seat === selfSeatId;

  return (
    <div className="col" style={{ gap: 13 }}>
      <div className="field">
        <div className="field-label">
          公开发言 {isSheriff && <span className="hint">你是警长（末置归票位）</span>}
        </div>
        <textarea
          className="textarea"
          rows={4}
          maxLength={max}
          value={speech}
          onChange={(e) => setSpeech(e.target.value)}
          placeholder="盘逻辑、点狼坑、表水自证或号召全村归票…"
        />
        <div className="counter num">
          {speech.length}/{max}
        </div>
      </div>

      {callTargets.length > 0 && (
        <div className="field">
          <div className="field-label">
            号召归票对象 <span className="hint">可选，再点一次取消</span>
          </div>
          <div className="row wrap" style={{ gap: 6 }}>
            {callTargets.map((sid) => (
              <Chip
                key={sid}
                active={callTarget === sid}
                layoutGroup="ww-call"
                onClick={() => setCallTarget(callTarget === sid ? null : sid)}
              >
                {fmtSeat(view, seats, sid)}
              </Chip>
            ))}
          </div>
        </div>
      )}

      <ThoughtField v={thought} set={setThought} />
      <ErrorBanner error={error} />
      <Btn
        variant="primary"
        style={{ height: 42 }}
        disabled={submitting || !speech.trim()}
        onClick={() =>
          onSubmit(
            "day_speak",
            { speech: speech.trim().slice(0, max), call_vote_target: callTarget },
            thought.trim() || undefined,
          )
        }
      >
        {submitting ? "提交中…" : callTarget ? `发言并号票 ${fmtSeat(view, seats, callTarget)}` : "提交公开发言"}
      </Btn>
    </div>
  );
}

/* 7. Wolf Daytime Self-Explode */
function WolfExplodeForm({ spec, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const max = maxLenOf(spec, "words", 240);
  const [words, setWords] = useState("");
  const [thought, setThought] = useState("");

  return (
    <div className="col" style={{ gap: 13 }}>
      <div
        style={{
          padding: "10px 12px",
          borderRadius: 12,
          background: "#fdf5f4",
          border: "1px solid #e7c1bc",
          fontSize: 12.5,
          lineHeight: 1.55,
          color: "var(--danger)",
        }}
      >
        <b>狼人自爆警告：</b>自爆后你将立即出局，同时强行中止今日剩余所有玩家发言与放逐投票，直接进入黑夜！
      </div>

      <div className="field">
        <div className="field-label">
          自爆宣言 <span className="hint">可留空</span>
        </div>
        <textarea
          className="textarea"
          rows={2}
          maxLength={max}
          value={words}
          onChange={(e) => setWords(e.target.value)}
          placeholder="例如：不装了，直接自爆天黑见！"
        />
      </div>

      <ThoughtField v={thought} set={setThought} />
      <ErrorBanner error={error} />
      <Btn
        variant="danger"
        style={{ height: 42 }}
        disabled={submitting}
        onClick={() => onSubmit("wolf_explode", { words: words.trim().slice(0, max) }, thought.trim() || undefined)}
      >
        {submitting ? "自爆中…" : "确认翻牌自爆 · 立即入夜"}
      </Btn>
    </div>
  );
}

/* 8. Hunter Death Shot */
function HunterShootForm({ spec, view, seats, selfSeatId, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const max = maxLenOf(spec, "words", 240);
  const targets = useMemo(
    () => resolveSeatOptions(spec, "target", view, seats, (sid) => sid !== selfSeatId),
    [spec, view, seats, selfSeatId],
  );
  const canPass = allowsNull(spec, "target");
  const [target, setTarget] = useState<string | null | undefined>(undefined);
  const [words, setWords] = useState("");
  const [thought, setThought] = useState("");

  const ready = target !== undefined && (target !== null || canPass);

  return (
    <div className="col" style={{ gap: 13 }}>
      <div className="field">
        <div className="field-label">猎人枪口指向</div>
        <SeatGridPicker
          options={targets}
          value={target}
          onSelect={setTarget}
          view={view}
          seats={seats}
          nullOption={canPass ? { label: "压枪不开枪", sub: "稳健保留好人轮次" } : undefined}
        />
      </div>

      <div className="field">
        <div className="field-label">
          开枪宣言 / 遗言 <span className="hint">可空</span>
        </div>
        <textarea
          className="textarea"
          rows={2}
          maxLength={max}
          value={words}
          onChange={(e) => setWords(e.target.value)}
          placeholder="亮明猎人身份并交代开枪或压枪的理由…"
        />
      </div>

      <ThoughtField v={thought} set={setThought} />
      <ErrorBanner error={error} />
      <Btn
        variant={target ? "danger" : "primary"}
        style={{ height: 42 }}
        disabled={!ready || submitting}
        onClick={() =>
          onSubmit(
            "hunter_shoot",
            { target: target ?? null, words: words.trim().slice(0, max) },
            thought.trim() || undefined,
          )
        }
      >
        {submitting
          ? "提交中…"
          : target === undefined
            ? "请选择开枪目标或压枪"
            : target === null
              ? "确认压枪不开枪"
              : `开枪带走 ${fmtSeat(view, seats, target)}`}
      </Btn>
    </div>
  );
}

/* 9. Leave Last Words */
function LastWordsForm({ spec, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const max = maxLenOf(spec, "words", 240);
  const [words, setWords] = useState("");
  const [thought, setThought] = useState("");

  return (
    <div className="col" style={{ gap: 13 }}>
      <div className="field">
        <div className="field-label">临终遗言</div>
        <textarea
          className="textarea"
          rows={3}
          maxLength={max}
          value={words}
          onChange={(e) => setWords(e.target.value)}
          placeholder="留下你最后的身份信息、查验或归票嘱托…"
        />
        <div className="counter num">
          {words.length}/{max}
        </div>
      </div>

      <ThoughtField v={thought} set={setThought} />
      <ErrorBanner error={error} />
      <Btn
        variant="primary"
        style={{ height: 42 }}
        disabled={submitting || !words.trim()}
        onClick={() =>
          onSubmit("leave_last_words", { words: words.trim().slice(0, max) }, thought.trim() || undefined)
        }
      >
        {submitting ? "提交中…" : "发表遗言"}
      </Btn>
    </div>
  );
}

/* 10. Post-Game Tea Party Comment */
function PostGameForm({ spec, submitting, error, onSubmit }: ComposerProps & { spec: ActionSpec }) {
  const max = maxLenOf(spec, "comment", 280);
  const [comment, setComment] = useState("");

  return (
    <div className="col" style={{ gap: 13 }}>
      <div className="field">
        <div className="field-label">
          赛后感言 <span className="hint">底牌已全亮，全员可见</span>
        </div>
        <textarea
          className="textarea"
          rows={3}
          maxLength={max}
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          placeholder="复盘精彩刀法、悍跳演技或锐评本局转折点…"
        />
        <div className="counter num">
          {comment.length}/{max}
        </div>
      </div>
      <ErrorBanner error={error} />
      <Btn
        variant="primary"
        style={{ height: 42 }}
        disabled={submitting || !comment.trim()}
        onClick={() => onSubmit("post_game_comment", { comment: comment.trim().slice(0, max) })}
      >
        {submitting ? "发送中…" : "发送赛后感言"}
      </Btn>
    </div>
  );
}
