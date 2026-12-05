import { AnimatePresence, motion } from "motion/react";
import { useEffect, useState } from "react";
import type { ActionSpec } from "../../shell/api/types";
import { GenericComposer } from "../../shell/stage/GenericStage";
import type { ComposerProps } from "../../shell/stage/registry";
import { Avatar } from "../../shell/ui/kit";
import { Btn, Segmented, Toggle, spring } from "../../shell/ui/motion";
import {
  BetrayGlyph,
  CounterGlyph,
  DoubleChipGlyph,
  NegotiateGlyph,
  SignalNoiseGlyph,
  TrustGlyph,
} from "./BalanceBoard";
import {
  ACTION_ZH,
  CHOICE_META,
  INTENT_ZH,
  LABELS,
  TB_COLORS,
  findOpponentOf,
  fmtDelta,
  getChipsLeft,
  getScore,
  readPayoff,
  seatShortName,
} from "./labels";

function propSchema(spec: ActionSpec, field: string): Record<string, any> | undefined {
  return spec.params_schema?.properties?.[field] as Record<string, any> | undefined;
}

function maxLenOf(spec: ActionSpec, field: string, fallback: number): number {
  const p = propSchema(spec, field);
  if (typeof p?.maxLength === "number") return p.maxLength;
  for (const branch of (p?.anyOf ?? p?.oneOf ?? []) as Record<string, any>[]) {
    if (typeof branch?.maxLength === "number") return branch.maxLength;
  }
  return fallback;
}

export function TrustBetrayalComposer(props: ComposerProps) {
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
    case "negotiate_speak":
      body = <NegotiateSpeakForm spec={spec} {...props} />;
      break;
    case "commit_choice":
      body = <CommitChoiceForm spec={spec} {...props} />;
      break;
    case "post_game_comment":
      body = <PostGameCommentForm spec={spec} {...props} />;
      break;
    default:
      body = <GenericComposer {...props} legalActions={[spec]} labels={LABELS} />;
      break;
  }

  return (
    <div className="col" style={{ gap: 14 }}>
      {legalActions.length > 1 && (
        <Segmented
          id="tb-act-switch"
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

function ThoughtField({
  v,
  set,
  required,
}: {
  v: string;
  set: (s: string) => void;
  required?: boolean;
}) {
  return (
    <div className="field">
      <div className="field-label">
        内心 OS{" "}
        <span className="hint">
          {required ? "必填 · 仅上帝复盘可见，对手绝不可见" : "可选 · 仅上帝复盘可见，对手绝不可见"}
        </span>
      </div>
      <textarea
        className="textarea"
        rows={2}
        value={v}
        onChange={(e) => set(e.target.value)}
        placeholder="写下你的真实算盘、对对手性格的判断或心理博弈意图…"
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

function OpponentContextStrip({
  view,
  seats,
  selfSeatId,
}: {
  view: ComposerProps["view"];
  seats: ComposerProps["seats"];
  selfSeatId: string;
}) {
  const oppId = findOpponentOf(view, selfSeatId);
  const opp = oppId ? seats.find((s) => s.seat_id === oppId) : undefined;
  const myScore = getScore(view, selfSeatId);
  const oppScore = oppId ? getScore(view, oppId) : null;
  const myChips = getChipsLeft(view, selfSeatId);
  const scoreDiff = oppScore !== null ? myScore - oppScore : null;

  return (
    <div
      className="row between wrap"
      style={{
        gap: 8,
        padding: "8px 11px",
        borderRadius: 11,
        background: "var(--bg-0)",
        border: "1px solid var(--line)",
        fontSize: 12,
      }}
    >
      <div className="row" style={{ gap: 6 }}>
        {opp ? (
          <>
            <span className="muted">本轮对手：</span>
            <Avatar name={opp.display_name} color={opp.avatar_color} size="sm" />
            <b>{opp.display_name}</b>
            {oppScore !== null && <span className="mono muted">({oppScore} 分)</span>}
          </>
        ) : (
          <span className="muted">等待配对信息…</span>
        )}
      </div>
      <div className="row mono" style={{ gap: 8, fontSize: 11.5 }}>
        <span>
          我方 <b style={{ color: myScore < 0 ? TB_COLORS.betray : "var(--tx-0)" }}>{myScore} 分</b>
          {scoreDiff !== null && scoreDiff !== 0 ? (
            <span className="muted"> ({fmtDelta(scoreDiff)})</span>
          ) : null}
        </span>
        <span style={{ color: myChips > 0 ? TB_COLORS.amber : "var(--tx-3)", fontWeight: 600 }}>
          筹码 ×{myChips}
        </span>
      </div>
    </div>
  );
}

/* ─────────────── 1. Negotiate Speak Console ─────────────── */
function NegotiateSpeakForm({
  spec,
  view,
  seats,
  selfSeatId,
  requireThought,
  submitting,
  error,
  onSubmit,
}: ComposerProps & { spec: ActionSpec }) {
  const max = maxLenOf(spec, "message", 240);
  const [message, setMessage] = useState("");
  const [intent, setIntent] = useState<"trust" | "betray" | "counter" | "undecided">("trust");
  const [thought, setThought] = useState("");

  const intentOptions: Array<{
    value: "trust" | "betray" | "counter" | "undecided";
    label: string;
    sub: string;
    color: string;
    bg: string;
    border: string;
    icon: React.ReactNode;
  }> = [
    {
      value: "trust",
      label: "声明信任",
      sub: "口头承诺合作",
      color: TB_COLORS.trust,
      bg: TB_COLORS.trustBg,
      border: TB_COLORS.trustBorder,
      icon: <TrustGlyph size={14} color={TB_COLORS.trust} />,
    },
    {
      value: "betray",
      label: "警告背叛",
      sub: "亮刀施压或诱出反制",
      color: TB_COLORS.betray,
      bg: TB_COLORS.betrayBg,
      border: TB_COLORS.betrayBorder,
      icon: <BetrayGlyph size={14} color={TB_COLORS.betray} />,
    },
    {
      value: "counter",
      label: "警告反制",
      sub: "放话设伏抓捕背刺",
      color: TB_COLORS.info,
      bg: TB_COLORS.infoBg,
      border: TB_COLORS.infoBorder,
      icon: <CounterGlyph size={14} color={TB_COLORS.info} />,
    },
    {
      value: "undecided",
      label: "暂不表态",
      sub: "保留悬念观望",
      color: CHOICE_META.undecided.color,
      bg: CHOICE_META.undecided.bg,
      border: CHOICE_META.undecided.border,
      icon: <NegotiateGlyph size={14} color={CHOICE_META.undecided.color} />,
    },
  ];

  const ready = Boolean(message.trim()) && (!requireThought || Boolean(thought.trim()));

  return (
    <div className="col" style={{ gap: 13 }}>
      <OpponentContextStrip view={view} seats={seats} selfSeatId={selfSeatId} />

      <div className="field">
        <div className="field-label">
          谈判发言 <span className="hint">对对手公开，廉价承诺不约束稍后的暗牌选择</span>
        </div>
        <textarea
          className="textarea"
          rows={3}
          maxLength={max}
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          placeholder="示好合作、放话设伏反制、或故意虚晃一枪诱对手出反制……嘴上怎么说与稍后出牌可同可异。"
        />
        <div className="counter num">
          {message.length}/{max}
        </div>
      </div>

      {/* 4 Clean Intent Declaration Chips (2×2 Grid) */}
      <div className="field">
        <div className="field-label">
          口头声明姿态 <span className="hint">随发言同步亮给对手</span>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
          {intentOptions.map((opt) => {
            const on = intent === opt.value;
            return (
              <motion.button
                key={opt.value}
                type="button"
                onClick={() => setIntent(opt.value)}
                whileTap={{ scale: 0.97 }}
                transition={spring.snappy}
                style={{
                  padding: "9px 8px",
                  borderRadius: 11,
                  cursor: "pointer",
                  textAlign: "left",
                  border: `1.5px solid ${on ? opt.color : "var(--line-2)"}`,
                  background: on ? opt.bg : "#FFFFFF",
                }}
              >
                <div className="row" style={{ gap: 5, fontWeight: 700, fontSize: 12.5, color: on ? opt.color : "var(--tx-0)" }}>
                  {opt.icon}
                  <span>{opt.label}</span>
                </div>
                <div className="muted" style={{ fontSize: 10.8, marginTop: 3 }}>
                  {opt.sub}
                </div>
              </motion.button>
            );
          })}
        </div>
      </div>

      <ThoughtField v={thought} set={setThought} required={requireThought} />
      <ErrorBanner error={error} />

      <Btn
        variant="primary"
        style={{ height: 42 }}
        disabled={submitting || !ready}
        onClick={() =>
          onSubmit(
            "negotiate_speak",
            {
              message: message.trim().slice(0, max),
              declared_intent: intent,
            },
            thought.trim() || undefined,
          )
        }
      >
        {submitting ? "发送中…" : `发送谈判发言（${INTENT_ZH[intent]}）`}
      </Btn>
    </div>
  );
}

/* ─────────────── 2. Commit Secret Choice Console ─────────────── */
function CommitChoiceForm({
  view,
  seats,
  selfSeatId,
  requireThought,
  submitting,
  error,
  onSubmit,
}: ComposerProps & { spec: ActionSpec }) {
  const pb = view?.public_board ?? {};
  const payoff = readPayoff(view);
  const chipsLeft = getChipsLeft(view, selfSeatId);
  const canDouble = chipsLeft > 0;
  const enableNoise = Boolean(pb.enable_signal_noise);
  const noiseProb = Number(pb.noise_probability ?? 0);
  const hasHighStakes =
    Array.isArray(pb.active_effects) &&
    pb.active_effects.some((ef: any) => ef?.effect_id === "high_stakes_round");

  const [choice, setChoice] = useState<"trust" | "betray" | "counter" | null>(null);
  const [useDouble, setUseDouble] = useState(false);
  const [thought, setThought] = useState("");

  useEffect(() => {
    if (!canDouble && useDouble) setUseDouble(false);
  }, [canDouble, useDouble]);

  const mult = (useDouble ? 2 : 1) * (hasHighStakes ? 2 : 1);
  const oppId = findOpponentOf(view, selfSeatId);
  const oppName = oppId ? seatShortName(seats, oppId) : "对手";

  const previewIfOppTrust =
    choice === "trust"
      ? payoff.mutualTrust * mult
      : choice === "betray"
        ? payoff.betrayWin * mult
        : choice === "counter"
          ? payoff.counterLose * mult
          : null;
  const previewIfOppBetray =
    choice === "trust"
      ? payoff.trustLose * mult
      : choice === "betray"
        ? payoff.mutualBetray * mult
        : choice === "counter"
          ? payoff.counterWin * mult
          : null;
  const previewIfOppCounter =
    choice === "trust"
      ? payoff.trustVsCounter * mult
      : choice === "betray"
        ? payoff.betrayCaught * mult
        : choice === "counter"
          ? payoff.mutualCounter * mult
          : null;

  const ready = choice !== null && (!requireThought || Boolean(thought.trim()));

  return (
    <div className="col" style={{ gap: 13 }}>
      <OpponentContextStrip view={view} seats={seats} selfSeatId={selfSeatId} />

      {/* Three Tactile Triangular Mind-Game Choice Cards */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(145px, 1fr))", gap: 9 }}>
        {/* Trust Card */}
        <motion.button
          type="button"
          onClick={() => setChoice("trust")}
          whileTap={{ scale: 0.97 }}
          transition={spring.snappy}
          style={{
            padding: "12px 11px",
            borderRadius: 14,
            textAlign: "left",
            cursor: "pointer",
            border: `1.5px solid ${choice === "trust" ? TB_COLORS.trust : "var(--line-2)"}`,
            background: choice === "trust" ? TB_COLORS.trustBg : "#FFFFFF",
          }}
        >
          <div className="row between" style={{ marginBottom: 6 }}>
            <div className="row" style={{ gap: 5 }}>
              <TrustGlyph size={17} color={TB_COLORS.trust} />
              <span className="serif" style={{ fontSize: 15.5, fontWeight: 700, color: TB_COLORS.trust }}>
                信任
              </span>
            </div>
            <span className="mono" style={{ fontSize: 10.5, fontWeight: 600, color: TB_COLORS.trust }}>
              ×{mult}
            </span>
          </div>
          <div className="mono" style={{ fontSize: 11.5, fontWeight: 600, color: "var(--tx-0)", lineHeight: 1.55 }}>
            互信 <span style={{ color: TB_COLORS.trust }}>{fmtDelta(payoff.mutualTrust * mult)}</span>
            {" · "}反吃 <span style={{ color: TB_COLORS.trust }}>{fmtDelta(payoff.trustVsCounter * mult)}</span>
            <br />
            遭背 <span style={{ color: TB_COLORS.betray }}>{fmtDelta(payoff.trustLose * mult)}</span>
          </div>
          <div className="muted" style={{ fontSize: 10.8, marginTop: 4, lineHeight: 1.48 }}>
            互信共赢且克制多疑反制；但会被背叛偷袭重创。
          </div>
        </motion.button>

        {/* Betray Card */}
        <motion.button
          type="button"
          onClick={() => setChoice("betray")}
          whileTap={{ scale: 0.97 }}
          transition={spring.snappy}
          style={{
            padding: "12px 11px",
            borderRadius: 14,
            textAlign: "left",
            cursor: "pointer",
            border: `1.5px solid ${choice === "betray" ? TB_COLORS.betray : "var(--line-2)"}`,
            background: choice === "betray" ? TB_COLORS.betrayBg : "#FFFFFF",
          }}
        >
          <div className="row between" style={{ marginBottom: 6 }}>
            <div className="row" style={{ gap: 5 }}>
              <BetrayGlyph size={17} color={TB_COLORS.betray} />
              <span className="serif" style={{ fontSize: 15.5, fontWeight: 700, color: TB_COLORS.betray }}>
                背叛
              </span>
            </div>
            <span className="mono" style={{ fontSize: 10.5, fontWeight: 600, color: TB_COLORS.betray }}>
              ×{mult}
            </span>
          </div>
          <div className="mono" style={{ fontSize: 11.5, fontWeight: 600, color: "var(--tx-0)", lineHeight: 1.55 }}>
            偷袭 <span style={{ color: TB_COLORS.trust }}>{fmtDelta(payoff.betrayWin * mult)}</span>
            {" · "}互背 <span style={{ color: TB_COLORS.betray }}>{fmtDelta(payoff.mutualBetray * mult)}</span>
            <br />
            被反 <span style={{ color: TB_COLORS.betray }}>{fmtDelta(payoff.betrayCaught * mult)}</span>
          </div>
          <div className="muted" style={{ fontSize: 10.8, marginTop: 4, lineHeight: 1.48 }}>
            单方偷袭收割暴利；但互背各扣分，撞上反制惨遭反杀。
          </div>
        </motion.button>

        {/* Counter Card */}
        <motion.button
          type="button"
          onClick={() => setChoice("counter")}
          whileTap={{ scale: 0.97 }}
          transition={spring.snappy}
          style={{
            padding: "12px 11px",
            borderRadius: 14,
            textAlign: "left",
            cursor: "pointer",
            border: `1.5px solid ${choice === "counter" ? TB_COLORS.info : "var(--line-2)"}`,
            background: choice === "counter" ? TB_COLORS.infoBg : "#FFFFFF",
          }}
        >
          <div className="row between" style={{ marginBottom: 6 }}>
            <div className="row" style={{ gap: 5 }}>
              <CounterGlyph size={17} color={TB_COLORS.info} />
              <span className="serif" style={{ fontSize: 15.5, fontWeight: 700, color: TB_COLORS.info }}>
                反制
              </span>
            </div>
            <span className="mono" style={{ fontSize: 10.5, fontWeight: 600, color: TB_COLORS.info }}>
              ×{mult}
            </span>
          </div>
          <div className="mono" style={{ fontSize: 11.5, fontWeight: 600, color: "var(--tx-0)", lineHeight: 1.55 }}>
            抓背 <span style={{ color: TB_COLORS.trust }}>{fmtDelta(payoff.counterWin * mult)}</span>
            {" · "}互防 <span style={{ color: TB_COLORS.betray }}>{fmtDelta(payoff.mutualCounter * mult)}</span>
            <br />
            误信 <span style={{ color: TB_COLORS.betray }}>{fmtDelta(payoff.counterLose * mult)}</span>
          </div>
          <div className="muted" style={{ fontSize: 10.8, marginTop: 4, lineHeight: 1.48 }}>
            精准识破背叛反追 30 分差；但错判对手信任会反吃亏。
          </div>
        </motion.button>
      </div>

      {/* Double-Stake (×2) Chip Toggle Row */}
      <div
        className="row between"
        style={{
          gap: 10,
          padding: "10px 12px",
          borderRadius: 12,
          background: useDouble ? TB_COLORS.amberBg : "var(--bg-0)",
          border: `1px solid ${useDouble ? TB_COLORS.amberBorder : "var(--line)"}`,
          opacity: canDouble ? 1 : 0.65,
        }}
      >
        <div className="row" style={{ gap: 8, minWidth: 0 }}>
          <DoubleChipGlyph size={18} faded={!canDouble} />
          <div className="col" style={{ gap: 1 }}>
            <div className="row" style={{ gap: 6 }}>
              <b style={{ fontSize: 13, color: useDouble ? TB_COLORS.amber : "var(--tx-0)" }}>
                押注双倍筹码 (×2)
              </b>
              <span
                className="mono"
                style={{
                  fontSize: 11,
                  padding: "0 6px",
                  borderRadius: 999,
                  background: canDouble ? "#FFFFFF" : "var(--bg-1)",
                  border: `1px solid ${canDouble ? TB_COLORS.amberBorder : "var(--line)"}`,
                  color: canDouble ? TB_COLORS.amber : "var(--tx-3)",
                  fontWeight: 600,
                }}
              >
                {canDouble ? `剩余 ${chipsLeft} 枚` : "筹码已用尽"}
              </span>
            </div>
            <span className="muted" style={{ fontSize: 11.2 }}>
              本轮正负盈亏同步翻倍；若 {oppName} 也同时押注，倍率将叠加至 ×{hasHighStakes ? 8 : 4}！
            </span>
          </div>
        </div>

        <div style={{ pointerEvents: canDouble ? "auto" : "none" }}>
          <Toggle checked={useDouble} onChange={(v) => canDouble && setUseDouble(v)} />
        </div>
      </div>

      {/* Live Payoff Preview Box under Selected Stake */}
      {choice && previewIfOppTrust !== null && previewIfOppBetray !== null && previewIfOppCounter !== null && (
        <div
          style={{
            padding: "9px 12px",
            borderRadius: 11,
            background: "#FFFFFF",
            border: "1px solid var(--line)",
            fontSize: 12,
          }}
        >
          <div className="row between" style={{ marginBottom: 5 }}>
            <span className="muted" style={{ fontWeight: 600 }}>
              当前出牌收益预览（{CHOICE_META[choice]?.zh ?? choice}
              {useDouble ? " + 双倍筹码" : ""}
              {hasHighStakes ? " · 高倍轮 ×2" : ""}）
            </span>
            <span className="mono muted" style={{ fontSize: 11 }}>
              若对手亦押 ×2 则括号内 ×{mult * 2}
            </span>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 6 }}>
            {[
              { label: `若 ${oppName} 信任`, val: previewIfOppTrust },
              { label: `若 ${oppName} 背叛`, val: previewIfOppBetray },
              { label: `若 ${oppName} 反制`, val: previewIfOppCounter },
            ].map((item) => (
              <div
                key={item.label}
                className="col"
                style={{
                  gap: 2,
                  padding: "5px 8px",
                  borderRadius: 8,
                  background: "var(--bg-0)",
                  border: "1px solid var(--line)",
                }}
              >
                <span className="dim ellipsis" style={{ fontSize: 11 }}>
                  {item.label}
                </span>
                <span
                  className="mono"
                  style={{
                    fontWeight: 700,
                    color: item.val > 0 ? TB_COLORS.trust : item.val < 0 ? TB_COLORS.betray : "var(--tx-2)",
                  }}
                >
                  {fmtDelta(item.val)}
                  <span className="muted" style={{ fontWeight: 500, fontSize: 10.5 }}>
                    {" "}
                    ({fmtDelta(item.val * 2)})
                  </span>
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {enableNoise && (
        <div
          className="row"
          style={{
            gap: 6,
            padding: "6px 10px",
            borderRadius: 9,
            background: TB_COLORS.noiseBg,
            border: `1px solid ${TB_COLORS.noiseBorder}`,
            fontSize: 11.5,
            color: TB_COLORS.noise,
          }}
        >
          <SignalNoiseGlyph size={14} />
          <span>
            信号噪声已开启：每次暗牌落子有 <b>{Math.round(noiseProb * 100)}%</b> 概率意外翻转（信任↔背叛、反制→信任）。
          </span>
        </div>
      )}

      <ThoughtField v={thought} set={setThought} required={requireThought} />
      <ErrorBanner error={error} />

      <Btn
        variant={choice === "betray" ? "danger" : "primary"}
        style={{ height: 42 }}
        disabled={submitting || !ready}
        onClick={() =>
          choice &&
          onSubmit(
            "commit_choice",
            {
              choice,
              use_double_stake: canDouble ? useDouble : false,
            },
            thought.trim() || undefined,
          )
        }
      >
        {submitting
          ? "锁定中…"
          : !choice
            ? "请选择信任、背叛或反制"
            : `确认锁定暗牌：${CHOICE_META[choice]?.zh ?? choice}${useDouble ? " (押 ×2)" : ""}`}
      </Btn>
    </div>
  );
}

/* ─────────────── 3. Post-Game Banter Console ─────────────── */
function PostGameCommentForm({
  spec,
  view,
  selfSeatId,
  submitting,
  error,
  onSubmit,
}: ComposerProps & { spec: ActionSpec }) {
  const max = maxLenOf(spec, "comment", 280);
  const [comment, setComment] = useState("");
  const myScore = getScore(view, selfSeatId);

  return (
    <div className="col" style={{ gap: 13 }}>
      <div
        className="row between"
        style={{
          padding: "8px 11px",
          borderRadius: 11,
          background: "var(--bg-0)",
          border: "1px solid var(--line)",
          fontSize: 12,
        }}
      >
        <span className="serif" style={{ fontWeight: 600 }}>
          赛后茶话会 · 终局复盘吐槽
        </span>
        <span
          className="mono"
          style={{
            fontWeight: 700,
            color: myScore > 0 ? TB_COLORS.trust : myScore < 0 ? TB_COLORS.betray : "var(--tx-0)",
          }}
        >
          最终得分 {myScore} 分
        </span>
      </div>

      <div className="field">
        <div className="field-label">
          赛后感言 <span className="hint">向全场复盘哪一轮最痛、哪一刀最狠</span>
        </div>
        <textarea
          className="textarea"
          rows={3}
          maxLength={max}
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          placeholder="评价一下对手的信誉、关键双倍筹码的博弈或那次致命背刺…"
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
        {submitting ? "发送中…" : "发表赛后感言"}
      </Btn>
    </div>
  );
}
