import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { SeatProgress } from "../../shell/api/matchFeed";
import type { Presence, SeatInfo, Thought, ViewProjection } from "../../shell/api/types";
import type { StageProps } from "../../shell/stage/registry";
import { useSpeakingSeat } from "../../shell/ui/audio";
import { Avatar, SpeakingWave } from "../../shell/ui/kit";
import { LiveDraft, hasDraft } from "../../shell/ui/LiveDraft";
import { Bar, Cascade, CascadeItem, Odometer, Toggle, spring } from "../../shell/ui/motion";
import {
  PACE_OPTIONS,
  useWerewolfDirector,
  type BeatIcon,
  type BeatTone,
  type DirectorPace,
  type ModeratorBeat,
  type SpeakerRibbon,
} from "./director";
import {
  CAUSE_ZH,
  PRESET_ZH,
  ROLE,
  VOTE_KIND_ZH,
  WIN_COND_ZH,
  deathRecord,
  fmtSeat,
  formatRoleRecipe,
  isDead,
  seatNo,
  seatRole,
} from "./labels";
import {
  ClosedEyeGlyph,
  FallenMarkGlyph,
  MoonGlyph,
  RoleGlyph,
  SheriffBadgeIcon,
  SunGlyph,
  TrophyGlyph,
  VillageTable,
  VoteSealGlyph,
} from "./VillageTable";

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

type LowerTab = "live" | "night" | "votes" | "after";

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
  isWolfChat?: boolean;
  suggestTarget?: string | null;
  seqHint: number;
}

const BEAT_ACCENT: Record<BeatTone, string> = {
  night: "#5d6a78",
  wolf: "#b5453a",
  guard: "#4a7873",
  seer: "#3e6a99",
  witch: "#7b6ba8",
  live: "#5e7a3e",
  danger: "#b5453a",
  warn: "#b7791f",
  vio: "#7b6ba8",
  clay: "#d97757",
};

function BeatGlyph({ icon, color, size = 26 }: { icon: BeatIcon; color: string; size?: number }) {
  switch (icon) {
    case "moon":
      return <MoonGlyph size={size} color={color} />;
    case "sun":
      return <SunGlyph size={size} color={color} />;
    case "dawn_death":
      return <FallenMarkGlyph size={size} color={color} />;
    case "sheriff":
      return <SheriffBadgeIcon size={size} />;
    case "vote":
      return <VoteSealGlyph size={size} color={color} />;
    case "trophy":
      return <TrophyGlyph size={size} color={color} />;
    case "werewolf":
    case "guard":
    case "seer":
    case "witch":
    case "hunter":
    case "idiot":
      return <RoleGlyph role={icon} size={size} color={color} />;
    default:
      return <MoonGlyph size={size} color={color} />;
  }
}

const WEREWOLF_GLOSSARY: readonly { term: string; desc: string }[] = [
  { term: "金水", desc: "预言家夜里查验确认的好人（如「3号金水」）。" },
  { term: "查杀", desc: "预言家夜里查验确认的狼人（如「4号查杀」）。" },
  { term: "银水", desc: "女巫用解药救活的玩家，大概率是好人，偶有狼人自刀骗药。" },
  { term: "铜水", desc: "守卫成功守住、替其挡下狼刀的玩家。" },
  { term: "警徽流", desc: "预言家提前约定「明天查谁、用警徽飞向传递查验结果」的暗号。" },
  { term: "首置位", desc: "本轮第一个发言的位置，信息最少但能定调带节奏。" },
  { term: "末置位", desc: "本轮最后一个发言的位置，信息最全，常负责总结归票。" },
  { term: "闭眼民", desc: "没有夜间技能、全程闭眼的普通平民，只能靠听发言推理。" },
  { term: "平安夜", desc: "昨夜无人出局，通常是女巫用解药救人、守卫守中或狼人空刀。" },
  { term: "深水狼", desc: "伪装成好人、低调潜伏在好人阵营里不易被发现的狼人。" },
  { term: "悍跳", desc: "狼人假冒预言家抢身份、发假金水或假查杀搅局。" },
  { term: "裸跳", desc: "在没人逼迫时直接亮出神职身份（如女巫、猎人明牌站台）。" },
  { term: "起跳", desc: "亮明自己是神职身份（多指预言家跳出来报查验）。" },
  { term: "真预", desc: "真正的预言家（相对悍跳假预言家而言）。" },
  { term: "假预", desc: "狼人假扮的悍跳预言家。" },
  { term: "警徽", desc: "警长的身份标志，放逐投票时计 1.5 票并决定发言顺序。" },
  { term: "警上", desc: "报名参与警长竞选的玩家群体。" },
  { term: "警下", desc: "没有上警、握有警长选举投票权的玩家群体。" },
  { term: "反水", desc: "收到某人发的金水但不认他，反手怀疑或投票给他。" },
  { term: "表水", desc: "发言盘逻辑、亮视角自证清白，让好人相信自己。" },
  { term: "划水", desc: "发言空泛、不给视角或回避表态，敷衍过关。" },
  { term: "归票", desc: "号召全场集中把放逐票投给同一目标。" },
  { term: "退水", desc: "警长竞选中途主动退选，回到警下参与投票。" },
  { term: "倒钩", desc: "狼人故意站边真预言家、甚至踩队友，以换取好人信任。" },
  { term: "冲锋", desc: "狼人高调站边悍跳狼队友、猛踩真预言家带节奏。" },
  { term: "抗推", desc: "被狼人借势污蔑、替狼人挡刀被好人误投出局的玩家。" },
  { term: "狼坑", desc: "推理出的狼人席位名单（如「狼坑在 1、4」）。" },
  { term: "排坑", desc: "逐一排除好人身份、锁定剩余狼人位置的推理过程。" },
  { term: "自刀", desc: "狼人故意刀自己人，用来骗女巫解药或博取银水信任。" },
  { term: "自爆", desc: "狼人白天直接亮明狼身份自杀，强行中止发言立即入夜。" },
  { term: "站边", desc: "在两个对跳预言家中表态相信哪一方。" },
  { term: "奶穿", desc: "同守同救：守卫守护与女巫解药同时落在刀口上反而致死。" },
  { term: "双死", desc: "同一夜有两名玩家倒牌（通常是狼刀 + 女巫毒药，或奶穿）。" },
  { term: "屠边", desc: "神职全部出局或平民全部出局即判狼人获胜。" },
  { term: "屠城", desc: "必须所有好人（神职 + 平民）全部出局才判狼人获胜。" },
];

const GLOSSARY_MAP = new Map(WEREWOLF_GLOSSARY.map((g) => [g.term, g.desc]));
const GLOSSARY_TERMS_SORTED = [...WEREWOLF_GLOSSARY]
  .map((g) => g.term)
  .sort((a, b) => b.length - a.length);
const GLOSSARY_REGEX = new RegExp(
  `(${GLOSSARY_TERMS_SORTED.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`,
  "g",
);

function extractJargonMatches(text: string, limit = 6): Array<{ term: string; desc: string }> {
  if (!text) return [];
  const found: Array<{ term: string; desc: string }> = [];
  const seen = new Set<string>();
  GLOSSARY_REGEX.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = GLOSSARY_REGEX.exec(text)) !== null) {
    const term = m[1];
    if (seen.has(term)) continue;
    const desc = GLOSSARY_MAP.get(term);
    if (!desc) continue;
    seen.add(term);
    found.push({ term, desc });
    if (found.length >= limit) break;
  }
  return found;
}

function JargonWord({ term, desc }: { term: string; desc: string }) {
  const [open, setOpen] = useState(false);
  return (
    <span
      style={{ position: "relative", display: "inline" }}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onClick={(e) => {
        e.stopPropagation();
        setOpen((v) => !v);
      }}
    >
      <span
        title={`${term}：${desc}`}
        style={{
          borderBottom: "1.5px dotted #c58b32",
          background: open ? "rgba(217, 119, 87, 0.12)" : "rgba(197, 139, 50, 0.07)",
          borderRadius: 3,
          padding: "0 1px",
          cursor: "help",
          transition: "background 0.15s",
        }}
      >
        {term}
      </span>
      {open && (
        <span
          role="tooltip"
          style={{
            position: "absolute",
            left: "50%",
            bottom: "calc(100% + 6px)",
            transform: "translateX(-50%)",
            zIndex: 35,
            width: "max-content",
            maxWidth: 230,
            padding: "6px 9px",
            borderRadius: 9,
            background: "#262522",
            color: "#faf9f5",
            fontSize: 11.5,
            lineHeight: 1.5,
            boxShadow: "0 8px 24px rgba(0,0,0,0.22)",
            pointerEvents: "none",
            whiteSpace: "normal",
            textAlign: "left",
          }}
        >
          <b style={{ color: "#f3c57b", marginRight: 4 }}>{term}</b>
          {desc}
        </span>
      )}
    </span>
  );
}

function AnnotatedText({ text, enabled = true }: { text: string; enabled?: boolean }) {
  if (!enabled || !text) return <>{text}</>;
  const parts = text.split(GLOSSARY_REGEX);
  if (parts.length <= 1) return <>{text}</>;
  return (
    <>
      {parts.map((part, idx) => {
        const desc = GLOSSARY_MAP.get(part);
        return desc ? <JargonWord key={idx} term={part} desc={desc} /> : <span key={idx}>{part}</span>;
      })}
    </>
  );
}

function JargonFootnote({ text, enabled = true }: { text: string; enabled?: boolean }) {
  const items = useMemo(() => (enabled ? extractJargonMatches(text, 6) : []), [text, enabled]);
  if (!items.length) return null;
  return (
    <div
      style={{
        marginTop: 7,
        padding: "5px 9px",
        borderRadius: 8,
        background: "#faf7f0",
        border: "1px dashed #e2d4b7",
        fontSize: 11.5,
        lineHeight: 1.55,
        color: "var(--tx-2)",
      }}
    >
      <span style={{ color: "#9c6d23", fontWeight: 600, marginRight: 6 }}>术语注</span>
      {items.map((it, idx) => (
        <span key={it.term}>
          {idx > 0 && <span style={{ margin: "0 6px", opacity: 0.45 }}>·</span>}
          <b style={{ color: "var(--tx-0)", fontWeight: 600 }}>{it.term}</b>：{it.desc.replace(/。$/, "")}
        </span>
      ))}
    </div>
  );
}

export function WerewolfStage(props: StageProps) {
  const { view, seats, viewer, focusSeat, onFocusSeat } = props;
  const { ref: boxRef, w: boxW } = useBoxWidth();
  const seatMap = useMemo(() => new Map(seats.map((s) => [s.seat_id, s])), [seats]);
  const god = viewer === "god" && !!view?.private_state?.all_seats;
  const progress = props.progress ?? {};
  const thoughts = props.thoughts ?? [];

  const director = useWerewolfDirector({
    view,
    events: props.events,
    seats,
    presences: props.presences,
    progress,
    live: !!props.live,
    god,
    viewer,
  });

  const [recipeOpen, setRecipeOpen] = useState(false);
  const [glossaryOpen, setGlossaryOpen] = useState(false);
  const [showArcs, setShowArcs] = useState(true);
  const [showOS, setShowOS] = useState(true);
  const [heroOsOpen, setHeroOsOpen] = useState(false);
  const [roundFilter, setRoundFilter] = useState<"current" | "all">("current");
  const [lowerTab, setLowerTab] = useState<LowerTab>("live");

  const pb = view?.public_board ?? {};
  const ps = view?.private_state ?? {};
  const phase = String(view?.phase_id ?? pb.phase_id ?? "");
  const isNight = pb.time_of_day === "night";
  const over = phase === "game_over" || phase === "post_game_chat" || !!pb.final_roles || !!pb.outcome;
  const comments: any[] = useMemo(
    () =>
      pb.post_game_comments ??
      props.events.filter((e) => e.event_type === "werewolf.post_game_comment").map((e) => e.payload),
    [pb.post_game_comments, props.events],
  );
  const afterParty = phase === "post_game_chat" || comments.length > 0;

  // Automatically surface Tea Party tab when after-party starts (also when the match is opened
  // already in it), and reset back to live if scrubbing earlier.
  const prevAfterRef = useRef(false);
  useEffect(() => {
    if (afterParty && !prevAfterRef.current) {
      setLowerTab("after");
    } else if (!afterParty && prevAfterRef.current && lowerTab === "after") {
      setLowerTab("live");
    }
    prevAfterRef.current = afterParty;
  }, [afterParty, lowerTab]);

  // Close recipe & glossary popovers on Escape or outside click
  const popoverRef = useRef<HTMLDivElement>(null);
  const glossaryRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!recipeOpen && !glossaryOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setRecipeOpen(false);
        setGlossaryOpen(false);
      }
    };
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (recipeOpen && popoverRef.current && !popoverRef.current.contains(target)) {
        setRecipeOpen(false);
      }
      if (glossaryOpen && glossaryRef.current && !glossaryRef.current.contains(target)) {
        setGlossaryOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown);
    };
  }, [recipeOpen, glossaryOpen]);

  // Build unified chronological utterances (day speeches, sheriff speeches, last words, hunter shots, wolf explode)
  const utterances: UtteranceItem[] = useMemo(() => {
    if (!view) return [];
    const out: UtteranceItem[] = [];
    const seen = new Set<string>();

    for (const e of props.events) {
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
          tagLabel: e.phase_id === "sheriff_pk_speech" ? "警上 PK" : "竞选演说",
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
          tagLabel: e.phase_id === "day_pk_speech" ? "PK 答辩" : `第${e.round_no}天发言`,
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
          tagLabel: "遗言",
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
          tagLabel: "猎枪",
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
        tagLabel: isSheriffSp ? "竞选演说" : sp.phase_id === "day_pk_speech" ? "PK 答辩" : `第${sp.round ?? 1}天发言`,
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
        tagLabel: "遗言",
        tagTone: "warn",
        seat_id: lw.seat_id,
        text: txt,
        seqHint: 20000 + i,
      });
    });

    return out.sort((a, b) => a.seqHint - b.seqHint);
  }, [props.events, pb.day_speeches, pb.last_words_log, seats, view]);

  // Pair each public utterance with its God-only inner_thought
  const thoughtByUtteranceKey = useMemo(() => {
    const map = new Map<string, string>();
    if (!god || !thoughts.length) return map;
    const used = new Set<number>();
    for (const item of utterances) {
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
      if (match?.inner_thought) {
        used.add(match.event_seq);
        map.set(item.key, match.inner_thought);
      }
    }
    return map;
  }, [god, utterances, thoughts]);

  // Current night wolf chats + their paired inner thoughts
  const tonightWolfChats: any[] = useMemo(() => {
    const raw = ps.wolf_chat ?? [];
    return raw.filter((c: any) => !c.round || c.round === pb.round);
  }, [ps.wolf_chat, pb.round]);

  const wolfThoughtMap = useMemo(() => {
    const out = new Map<number, string>();
    if (!god || !thoughts.length) return out;
    const used = new Set<number>();
    tonightWolfChats.forEach((c, idx) => {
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
  }, [god, thoughts, tonightWolfChats, pb.round]);

  if (!view) return <div className="empty">等待暗夜圆桌落座…</div>;

  // Side-by-side keeps the table readable much longer than a short stacked strip does.
  const stacked = boxW < 760;
  const aliveCount = Array.isArray(pb.alive_seats)
    ? pb.alive_seats.length
    : seats.filter((s) => !isDead(view, s.seat_id)).length;
  const presetLabel = PRESET_ZH[pb.preset_id] ?? pb.preset_id ?? "标准圆桌";
  const winLabel = WIN_COND_ZH[pb.win_condition] ?? "";
  const recipeShort = formatRoleRecipe(pb.role_counts);
  const effects: Array<{ key: string; label: string; desc?: string }> = (pb.active_effects ?? []).map((ef: any, i: number) =>
    typeof ef === "string"
      ? { key: `ef-${i}`, label: ef }
      : { key: ef.effect_id ?? `ef-${i}`, label: ef.label ?? ef.effect_id ?? "神谕效果", desc: ef.description },
  );

  // Effective camera spotlight: manual pin overrides auto-camera!
  const effectiveSpotlight = focusSeat ? [focusSeat] : director.spotlightSeats;
  const spotlightToneColor = director.currentBeat
    ? BEAT_ACCENT[director.currentBeat.tone]
    : director.activeNightRole
      ? ROLE[director.activeNightRole]?.color ?? "#5d6a78"
      : "#d97757";

  const phaseShortLabel = String(view.phase_label ?? pb.phase_label ?? "圆桌准备").replace(/^.*?·\s*/, "");
  const voteCount = (pb.vote_history ?? []).length;
  const hasNightActivity =
    tonightWolfChats.length > 0 ||
    !!ps.night_intentions?.wolf_target ||
    !!ps.night_intentions?.guard_target ||
    !!ps.night_intentions?.seer_check ||
    !!ps.night_intentions?.witch_action ||
    (ps.seer_history?.length ?? 0) > 0;

  return (
    <div
      ref={boxRef}
      style={{
        height: "100%",
        minHeight: 0,
        display: "flex",
        flexDirection: "column",
        gap: 10,
        padding: "10px 14px 12px",
        background: isNight ? "#f3f1e8" : "rgba(243, 241, 232, 0)",
        transition: "background-color 0.9s ease",
      }}
    >
      {/* ───────── Compact Single-Row Top Ribbon (<= 40px) ───────── */}
      <div
        className="row"
        style={{
          flex: "none",
          height: 36,
          gap: 8,
          padding: "0 12px",
          borderRadius: 12,
          background: isNight ? "#eae7dc" : "#ffffff",
          border: `1px solid ${isNight ? "#d4d0c2" : "#e8e6dc"}`,
          alignItems: "center",
          position: "relative",
          transition: "background-color 0.9s ease, border-color 0.9s ease",
        }}
      >
        {/* Round & Phase emblem */}
        <div className="row" style={{ gap: 6, minWidth: 0 }}>
          {isNight ? (
            <MoonGlyph size={14} color="#5d6a78" />
          ) : over ? (
            <TrophyGlyph size={14} color="#d97757" />
          ) : (
            <SunGlyph size={14} color="#d97757" />
          )}
          <span className="serif" style={{ fontSize: 13.5, fontWeight: 600, whiteSpace: "nowrap" }}>
            {over ? "终局" : pb.round ? `第 ${pb.round} ${isNight ? "夜" : "天"}` : "准备"}
          </span>
          <span className="muted ellipsis" style={{ fontSize: 12 }}>
            · {phaseShortLabel}
          </span>
        </div>

        <i style={{ width: 1, height: 14, background: isNight ? "#ccc8b9" : "var(--line)", flex: "none" }} />

        {/* Alive tally */}
        <div className="row" style={{ gap: 4, flex: "none" }}>
          <span className="muted" style={{ fontSize: 11.5 }}>
            存活
          </span>
          <Odometer value={aliveCount} size={14} style={{ fontWeight: 700 }} />
          <span className="muted num" style={{ fontSize: 11.5 }}>
            /{seats.length}
          </span>
        </div>

        {/* Sheriff badge — only if elected */}
        {pb.sheriff_seat && (
          <div
            className="row"
            title={`当前警长：${fmtSeat(view, seats, pb.sheriff_seat)}`}
            style={{
              gap: 4,
              padding: "2px 8px",
              borderRadius: 999,
              background: "#fdf8ec",
              border: "1px solid #e2cfa5",
              fontSize: 11.5,
              fontWeight: 600,
              color: "#8a5a14",
              flex: "none",
            }}
          >
            <SheriffBadgeIcon size={12} />
            <span>{seatNo(view, seats, pb.sheriff_seat)}号警长</span>
          </div>
        )}

        {/* Active God effect — only if active */}
        {effects.length > 0 && (
          <span
            className="pill vio"
            title={effects.map((e) => `${e.label}${e.desc ? `：${e.desc}` : ""}`).join("\n")}
            style={{ height: 22, padding: "0 9px", fontSize: 11, flex: "none" }}
          >
            神谕 · {effects[0].label}
            {effects.length > 1 ? ` +${effects.length - 1}` : ""}
          </span>
        )}

        <span className="grow" />

        {/* Restore auto-camera button when spectator manually focused a seat */}
        <AnimatePresence initial={false}>
          {focusSeat && (
            <motion.button
              key="unpin"
              type="button"
              initial={{ opacity: 0, scale: 0.92 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.92 }}
              transition={spring.snappy}
              onClick={() => onFocusSeat(null)}
              style={{
                border: "1px solid var(--accent)",
                background: "#fbf3ee",
                color: "var(--accent-deep)",
                borderRadius: 999,
                height: 24,
                padding: "0 10px",
                fontSize: 11.5,
                fontWeight: 600,
                cursor: "pointer",
                whiteSpace: "nowrap",
              }}
            >
              恢复自动跟拍
            </motion.button>
          )}
        </AnimatePresence>

        {/* Compact Board Recipe Popover Toggle */}
        <div ref={popoverRef} style={{ position: "relative", flex: "none" }}>
          <button
            type="button"
            onClick={() => {
              setGlossaryOpen(false);
              setRecipeOpen((v) => !v);
            }}
            style={{
              border: `1px solid ${recipeOpen ? "var(--ink)" : isNight ? "#c8c4b5" : "var(--line-2)"}`,
              background: recipeOpen ? "var(--ink)" : "#ffffff",
              color: recipeOpen ? "var(--on-ink)" : "var(--tx-1)",
              borderRadius: 999,
              height: 24,
              padding: "0 10px",
              fontSize: 11.5,
              fontWeight: 500,
              cursor: "pointer",
              whiteSpace: "nowrap",
            }}
            title={recipeShort ? `${presetLabel} · ${recipeShort}` : presetLabel}
          >
            板子
          </button>

          <AnimatePresence>
            {recipeOpen && (
              <motion.div
                initial={{ opacity: 0, y: 6, scale: 0.97 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 4, scale: 0.97 }}
                transition={spring.snappy}
                style={{
                  position: "absolute",
                  right: 0,
                  top: 32,
                  zIndex: 20,
                  width: 264,
                  padding: "12px 14px",
                  borderRadius: 14,
                  background: "#ffffff",
                  border: "1px solid var(--line-2)",
                  boxShadow: "var(--shadow-2)",
                }}
              >
                <div className="row between" style={{ marginBottom: 8 }}>
                  <span className="serif" style={{ fontSize: 14, fontWeight: 600 }}>
                    {presetLabel}
                  </span>
                  {winLabel && (
                    <span className="pill" style={{ height: 20, fontSize: 10.5 }}>
                      {winLabel}
                    </span>
                  )}
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                  {["werewolf", "villager", "seer", "witch", "hunter", "guard", "idiot"].map((rk) => {
                    const cnt = pb.role_counts?.[rk] ?? 0;
                    if (!cnt) return null;
                    const rm = ROLE[rk];
                    return (
                      <div
                        key={rk}
                        className="row between"
                        style={{
                          padding: "4px 8px",
                          borderRadius: 8,
                          background: "var(--bg-0)",
                          border: "1px solid var(--line)",
                          fontSize: 12,
                        }}
                      >
                        <span className="row" style={{ gap: 5 }}>
                          <RoleGlyph role={rk} size={13} color={rm.color} />
                          <span>{rm.zh}</span>
                        </span>
                        <span className="mono" style={{ fontWeight: 700, color: rm.color }}>
                          ×{cnt}
                        </span>
                      </div>
                    );
                  })}
                </div>
                {recipeShort && (
                  <div className="muted" style={{ fontSize: 11, marginTop: 8, paddingTop: 7, borderTop: "1px solid var(--line)" }}>
                    配置摘要：{recipeShort}
                  </div>
                )}
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* Zero-footprint Werewolf Jargon Glossary Popover */}
        <div ref={glossaryRef} style={{ position: "relative", flex: "none" }}>
          <button
            type="button"
            onClick={() => {
              setRecipeOpen(false);
              setGlossaryOpen((v) => !v);
            }}
            style={{
              border: `1px solid ${glossaryOpen ? "var(--ink)" : isNight ? "#c8c4b5" : "var(--line-2)"}`,
              background: glossaryOpen ? "var(--ink)" : "#ffffff",
              color: glossaryOpen ? "var(--on-ink)" : "var(--tx-1)",
              borderRadius: 999,
              height: 24,
              padding: "0 10px",
              fontSize: 11.5,
              fontWeight: 500,
              cursor: "pointer",
              whiteSpace: "nowrap",
            }}
            title="狼人杀常见术语速查（金水、查杀、银水、悍跳、反水…）"
          >
            术语
          </button>

          <AnimatePresence>
            {glossaryOpen && (
              <motion.div
                initial={{ opacity: 0, y: 6, scale: 0.97 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 4, scale: 0.97 }}
                transition={spring.snappy}
                style={{
                  position: "absolute",
                  right: 0,
                  top: 32,
                  zIndex: 20,
                  width: 320,
                  maxHeight: 380,
                  display: "flex",
                  flexDirection: "column",
                  padding: "12px 14px",
                  borderRadius: 14,
                  background: "#ffffff",
                  border: "1px solid var(--line-2)",
                  boxShadow: "var(--shadow-2)",
                }}
              >
                <div className="row between" style={{ marginBottom: 8, flex: "none" }}>
                  <span className="serif" style={{ fontSize: 14, fontWeight: 600 }}>
                    狼人杀术语速查
                  </span>
                  <span className="muted" style={{ fontSize: 11 }}>
                    共 {WEREWOLF_GLOSSARY.length} 条
                  </span>
                </div>
                <div className="scroll col" style={{ gap: 6, paddingRight: 2 }}>
                  {WEREWOLF_GLOSSARY.map((g) => (
                    <div
                      key={g.term}
                      style={{
                        padding: "6px 9px",
                        borderRadius: 9,
                        background: "var(--bg-0)",
                        border: "1px solid var(--line)",
                        fontSize: 12,
                        lineHeight: 1.5,
                      }}
                    >
                      <b style={{ color: "var(--tx-0)", marginRight: 6 }}>{g.term}</b>
                      <span className="dim">{g.desc}</span>
                    </div>
                  ))}
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* Director Pace Control */}
        {props.live && (
          <PaceSelector pace={director.pace} onChange={director.setPace} isNight={isNight} compact={boxW < 760} />
        )}
      </div>

      {/* ───────── Calm Editorial 2-Zone Theater (54% Table | 46% Focus Theater) ───────── */}
      <LayoutGroup>
        <div
          style={{
            flex: 1,
            minHeight: 0,
            display: "flex",
            flexDirection: stacked ? "column" : "row",
            gap: 12,
          }}
        >
          {/* Left Zone (~54%): Council Round Table + Moderator Curtain */}
          <motion.div
            layout
            transition={spring.fluid}
            className="panel"
            style={{
              flex: stacked ? "0 0 44%" : "0 0 54%",
              minHeight: 0,
              minWidth: 0,
              borderRadius: 16,
              padding: stacked ? 4 : 8,
              position: "relative",
              overflow: "hidden",
              background: isNight ? "#eae7dc" : "#faf9f5",
              borderColor: isNight ? "#d4d0c2" : "#e8e6dc",
              boxShadow: "none",
              transition: "background-color 0.9s ease, border-color 0.9s ease",
            }}
          >
            <VillageTable
              view={view}
              viewer={viewer}
              seats={seats}
              presences={props.presences}
              pendingActions={props.pendingActions}
              focusSeat={focusSeat}
              onFocusSeat={onFocusSeat}
              reveal={props.reveal}
              spotlightSeats={effectiveSpotlight}
              awakeSeats={director.awakeSeats}
              showArcs={showArcs}
              spotlightColor={spotlightToneColor}
            />

            {/* Non-blocking Speaker Ribbon at top edge of table (never blocks speech flow) */}
            <AnimatePresence>
              {director.ribbon && !director.currentBeat && (
                <SpeakerRibbonBanner ribbon={director.ribbon} seatMap={seatMap} />
              )}
            </AnimatePresence>

            {/* Cinematic Moderator Curtain Overlay during beat choreography */}
            <AnimatePresence mode="wait">
              {director.currentBeat && (
                <ModeratorCurtainOverlay
                  key={director.currentBeat.id}
                  beat={director.currentBeat}
                  queueLength={director.queueLength}
                  paceMult={director.paceMult}
                  paused={director.curtainPaused}
                  onTogglePause={director.toggleCurtainPause}
                  isNight={isNight}
                  view={view}
                  seats={seats}
                  onSkip={director.skipCurrent}
                  onSkipAll={director.skipAll}
                />
              )}
            </AnimatePresence>

            {/* Quiet bottom bar on table: Night awake indicator & arc visibility toggle */}
            {!director.currentBeat && (
              <div
                className="row between"
                style={{
                  position: "absolute",
                  left: 12,
                  right: 12,
                  bottom: 10,
                  pointerEvents: "none",
                  gap: 8,
                }}
              >
                {isNight && god && director.awakeSeats.length > 0 ? (
                  <div
                    className="row"
                    style={{
                      gap: 6,
                      padding: "3px 10px",
                      borderRadius: 999,
                      background: "#fbfaf5",
                      border: "1px solid #d4d0c2",
                      fontSize: 11,
                      color: "var(--tx-1)",
                      pointerEvents: "auto",
                    }}
                  >
                    {director.activeNightRole && (
                      <RoleGlyph
                        role={director.activeNightRole}
                        size={12}
                        color={ROLE[director.activeNightRole]?.color}
                      />
                    )}
                    <span style={{ fontWeight: 600 }}>
                      {director.activeNightRole ? `${ROLE[director.activeNightRole]?.zh}睁眼` : "夜间行动"}
                    </span>
                    <span className="muted">·</span>
                    <ClosedEyeGlyph size={12} color="#7c7a72" />
                    <span className="muted">其余闭眼</span>
                  </div>
                ) : (
                  <span />
                )}

                {god && (
                  <button
                    type="button"
                    onClick={() => setShowArcs((v) => !v)}
                    style={{
                      pointerEvents: "auto",
                      border: `1px solid ${isNight ? "#cfcbb9" : "var(--line)"}`,
                      background: "#ffffff",
                      color: showArcs ? "var(--tx-1)" : "var(--tx-3)",
                      borderRadius: 999,
                      height: 22,
                      padding: "0 9px",
                      fontSize: 11,
                      cursor: "pointer",
                    }}
                    title="切换桌面上夜间意向与投票轨迹连线"
                  >
                    {showArcs ? "隐藏连线" : "显示连线"}
                  </button>
                )}
              </div>
            )}
          </motion.div>

          {/* Right Zone (~46%): Unified "焦点剧场" (Hero Spotlight + Segmented Tab Ledger) */}
          <div
            className="panel"
            style={{
              flex: "1 1 0",
              minWidth: 0,
              minHeight: 0,
              display: "flex",
              flexDirection: "column",
              borderRadius: 16,
              background: isNight ? "#fcfbf7" : "#ffffff",
              borderColor: isNight ? "#d4d0c2" : "#e8e6dc",
              overflow: "hidden",
              transition: "background-color 0.9s ease, border-color 0.9s ease",
            }}
          >
            {/* Tier 1: Active Spotlight Hero (ONE clear focal point) */}
            <div
              style={{
                flex: "none",
                padding: "14px 16px 12px",
                borderBottom: `1px solid ${isNight ? "#e1ddd0" : "#e8e6dc"}`,
                background: isNight ? "#f7f5ed" : "#fdfcf9",
                maxHeight: stacked ? "48%" : "52%",
                overflowY: "auto",
                transition: "background-color 0.9s ease, border-color 0.9s ease",
              }}
              className="scroll"
            >
              <ActiveSpotlightHero
                view={view}
                seats={seats}
                seatMap={seatMap}
                god={god}
                reveal={props.reveal}
                isNight={isNight}
                over={over}
                focusSeat={focusSeat}
                onUnpin={() => onFocusSeat(null)}
                awakeSeats={director.awakeSeats}
                activeNightRole={director.activeNightRole}
                presences={props.presences}
                pending={props.pendingActions}
                progress={progress}
                utterances={utterances}
                thoughtByUtteranceKey={thoughtByUtteranceKey}
                tonightWolfChats={tonightWolfChats}
                wolfThoughtMap={wolfThoughtMap}
                thoughts={thoughts}
                heroOsOpen={heroOsOpen}
                onToggleHeroOs={() => setHeroOsOpen((v) => !v)}
              />
            </div>

            {/* Tier 2: Clean Segmented Tab Bar (ONE list visible at a time) */}
            <div
              className="row"
              style={{
                flex: "none",
                padding: "8px 14px",
                gap: 6,
                borderBottom: "1px solid var(--line)",
                background: "#ffffff",
                alignItems: "center",
              }}
            >
              <div className="row" style={{ gap: 2, padding: 2, borderRadius: 999, background: "var(--bg-1)" }}>
                {afterParty && (
                  <TabPill active={lowerTab === "after"} onClick={() => setLowerTab("after")}>
                    赛后茶话会 ({comments.length}/{seats.length})
                  </TabPill>
                )}
                <TabPill active={lowerTab === "live"} onClick={() => setLowerTab("live")}>
                  本轮实况
                </TabPill>
                <TabPill active={lowerTab === "night"} onClick={() => setLowerTab("night")}>
                  {god ? "暗夜记录" : "我的手札"}
                  {god && hasNightActivity && lowerTab !== "night" && (
                    <span
                      style={{
                        display: "inline-block",
                        width: 5,
                        height: 5,
                        borderRadius: "50%",
                        background: "#5d6a78",
                        marginLeft: 5,
                        verticalAlign: "middle",
                      }}
                    />
                  )}
                </TabPill>
                <TabPill active={lowerTab === "votes"} onClick={() => setLowerTab("votes")}>
                  投票票型{voteCount > 0 ? ` (${voteCount})` : ""}
                </TabPill>
              </div>

              <span className="grow" />

              {/* Contextual lightweight controls only when on live stream tab */}
              {lowerTab === "live" && (pb.round ?? 1) > 1 && (
                <button
                  type="button"
                  onClick={() => setRoundFilter((r) => (r === "current" ? "all" : "current"))}
                  style={{
                    border: "1px solid var(--line)",
                    background: "var(--bg-0)",
                    color: "var(--tx-1)",
                    borderRadius: 999,
                    height: 22,
                    padding: "0 9px",
                    fontSize: 11,
                    cursor: "pointer",
                    whiteSpace: "nowrap",
                    flex: "none",
                  }}
                  title="切换只看本轮 / 全部回合"
                >
                  {roundFilter === "current" ? `仅第${pb.round}轮` : "全部回合"}
                </button>
              )}

              {god && (lowerTab === "live" || lowerTab === "night") && (
                <label className="row" style={{ gap: 5, fontSize: 11.5, color: "var(--tx-2)" }}>
                  <Toggle checked={showOS} onChange={setShowOS} /> OS
                </label>
              )}
            </div>

            {/* Active Tab Body (sole scrollable list) */}
            <div className="scroll" style={{ flex: 1, minHeight: 0, padding: "12px 16px" }}>
              {lowerTab === "after" && afterParty ? (
                <AfterPartyGrid
                  view={view}
                  seats={seats}
                  comments={comments}
                  pending={props.pendingActions}
                  presences={props.presences}
                  progress={progress}
                />
              ) : lowerTab === "night" ? (
                god ? (
                  <GodNightLedger
                    view={view}
                    seats={seats}
                    seatMap={seatMap}
                    reveal={props.reveal}
                    showOS={showOS}
                    tonightWolfChats={tonightWolfChats}
                    wolfThoughtMap={wolfThoughtMap}
                    thoughts={thoughts}
                  />
                ) : (
                  <SeatPrivateDossier view={view} seats={seats} seatMap={seatMap} />
                )
              ) : lowerTab === "votes" ? (
                <VoteHistoryList view={view} seats={seats} seatMap={seatMap} emptyHint="本局尚未产生投票记录" />
              ) : (
                <LiveRoundStream
                  view={view}
                  events={props.events}
                  seats={seats}
                  seatMap={seatMap}
                  god={god}
                  reveal={props.reveal}
                  showOS={showOS}
                  utterances={utterances}
                  thoughtByKey={thoughtByUtteranceKey}
                  tonightWolfChats={tonightWolfChats}
                  wolfThoughtMap={wolfThoughtMap}
                  thoughts={thoughts}
                  roundFilter={roundFilter}
                  focusSeat={focusSeat}
                  isNight={isNight}
                />
              )}
            </div>
          </div>
        </div>
      </LayoutGroup>
    </div>
  );
}

/* ───────────── Pace Selector (0.8x / 1x / 1.5x / Skip) ───────────── */
function PaceSelector({
  pace,
  onChange,
  isNight,
  compact,
}: {
  pace: DirectorPace;
  onChange: (p: DirectorPace) => void;
  isNight: boolean;
  compact?: boolean;
}) {
  return (
    <div
      className="row"
      style={{
        gap: 1,
        height: 24,
        padding: 2,
        borderRadius: 999,
        background: isNight ? "#dedacf" : "var(--bg-1)",
        border: `1px solid ${isNight ? "#cbc7b8" : "var(--line)"}`,
        flex: "none",
      }}
      title="幕间演出节奏（舒缓 0.8x / 标准 1x / 紧凑 1.5x / 跳过幕间）"
    >
      {PACE_OPTIONS.map((o) => {
        const active = pace === o.value;
        return (
          <button
            key={o.value}
            type="button"
            onClick={() => onChange(o.value)}
            title={o.label}
            style={{
              position: "relative",
              border: 0,
              background: "none",
              cursor: "pointer",
              height: 18,
              padding: compact ? "0 6px" : "0 8px",
              borderRadius: 999,
              fontSize: 11,
              fontWeight: active ? 600 : 500,
              color: active ? "var(--on-ink)" : "var(--tx-1)",
              whiteSpace: "nowrap",
            }}
          >
            {active && (
              <motion.i
                layoutId="ww-dir-pace"
                transition={spring.snappy}
                style={{ position: "absolute", inset: 0, borderRadius: 999, background: "var(--ink)" }}
              />
            )}
            <span style={{ position: "relative" }}>{o.short}</span>
          </button>
        );
      })}
    </div>
  );
}

/* ───────────── Cinematic Moderator Curtain Overlay (Ivory Editorial) ───────────── */
function ModeratorCurtainOverlay({
  beat,
  queueLength,
  paceMult,
  paused,
  onTogglePause,
  isNight,
  view,
  seats,
  onSkip,
  onSkipAll,
}: {
  beat: ModeratorBeat;
  queueLength: number;
  paceMult: number;
  paused: boolean;
  onTogglePause: () => void;
  isNight: boolean;
  view: ViewProjection;
  seats: SeatInfo[];
  onSkip: () => void;
  onSkipAll: () => void;
}) {
  const speakingSeat = useSpeakingSeat();
  const accent = BEAT_ACCENT[beat.tone] ?? "#d97757";
  // must match the director's hold: max(900ms, duration × pace)
  const holdSec = Math.max(0.9, (beat.durationMs * paceMult) / 1000);
  const hasBreakdown = Boolean(beat.voteBreakdown && (beat.voteBreakdown.rows.length > 0 || beat.voteBreakdown.abstainers.length > 0));
  const settle = { type: "spring", stiffness: 230, damping: 26, mass: 0.9 } as const;
  const rise = (delay: number) => ({
    initial: { opacity: 0, y: 8 },
    animate: { opacity: 1, y: 0 },
    transition: { ...settle, delay },
  });

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0, transition: { duration: 0.28, ease: "easeIn" } }}
      transition={{ duration: 0.32, ease: "easeOut" }}
      style={{
        position: "absolute",
        inset: 0,
        zIndex: 10,
        display: "grid",
        placeItems: "center",
        padding: 20,
        // a light veil: the spotlighted seats stay visible around the card
        background: isNight ? "rgba(234, 231, 220, 0.6)" : "rgba(250, 249, 245, 0.64)",
      }}
    >
      <motion.div
        initial={{ opacity: 0, y: 18, scale: 0.975 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: -12, scale: 0.985, transition: { duration: 0.22, ease: [0.4, 0, 1, 1] } }}
        transition={settle}
        style={{
          width: hasBreakdown ? "min(440px, 94%)" : "min(376px, 90%)",
          borderRadius: 14,
          background: isNight ? "#fbfaf6" : "#ffffff",
          border: "1px solid var(--line-2)",
          padding: "16px 22px 13px",
          boxShadow: "var(--shadow-2)",
          textAlign: "center",
          position: "relative",
        }}
      >
        {/* Kicker flanked by hairlines (editorial running head) */}
        <div className="row" style={{ gap: 10, fontSize: 11, color: "var(--tx-2)", letterSpacing: "0.08em" }}>
          <span style={{ flex: 1, height: 1, background: "var(--line-2)" }} />
          <span className="row" style={{ gap: 6, whiteSpace: "nowrap" }}>
            <span style={{ width: 5, height: 5, borderRadius: "50%", background: accent, display: "inline-block" }} />
            {beat.kicker}
          </span>
          <span style={{ flex: 1, height: 1, background: "var(--line-2)" }} />
        </div>

        {/* Double hairline medallion */}
        <motion.div
          initial={{ opacity: 0, scale: 0.72, rotate: -18 }}
          animate={{ opacity: 1, scale: 1, rotate: 0 }}
          transition={{ ...settle, delay: 0.04 }}
          style={{
            width: 58,
            height: 58,
            borderRadius: "50%",
            margin: "14px auto 12px",
            display: "grid",
            placeItems: "center",
            border: `1px solid ${accent}55`,
          }}
        >
          <div
            style={{
              width: 48,
              height: 48,
              borderRadius: "50%",
              display: "grid",
              placeItems: "center",
              background: isNight ? "#f4f2ea" : "#faf9f5",
              border: `1.5px solid ${accent}`,
            }}
          >
            <BeatGlyph icon={beat.icon} color={accent} size={24} />
          </div>
        </motion.div>

        {/* Serif headline */}
        <motion.div
          {...rise(0.08)}
          className="serif"
          style={{
            fontSize: 25,
            fontWeight: 600,
            color: "var(--tx-0)",
            letterSpacing: "0.12em",
            lineHeight: 1.3,
            paddingLeft: "0.12em", // optical centring for the tracking
          }}
        >
          {beat.title}
        </motion.div>

        {/* Hairline ornament: rule · diamond · rule */}
        <motion.svg
          initial={{ opacity: 0, scaleX: 0.3 }}
          animate={{ opacity: 1, scaleX: 1 }}
          transition={{ ...settle, delay: 0.12 }}
          width="76"
          height="9"
          viewBox="0 0 76 9"
          style={{ display: "block", margin: "8px auto 6px" }}
          aria-hidden="true"
        >
          <path d="M0 4.5H31M45 4.5H76" stroke={accent} strokeWidth="1" opacity="0.55" />
          <path d="M38 1L41.5 4.5L38 8L34.5 4.5Z" fill="none" stroke={accent} strokeWidth="1" />
        </motion.svg>

        <motion.div {...rise(0.16)} className="dim" style={{ fontSize: 13, lineHeight: 1.6 }}>
          {beat.subtitle}
        </motion.div>

        {/* Structured Vote Tally Breakdown (for exile / PK / sheriff ballots) */}
        {beat.voteBreakdown && (beat.voteBreakdown.rows.length > 0 || beat.voteBreakdown.abstainers.length > 0) && (
          <div
            className="col"
            style={{
              gap: 6,
              marginTop: 12,
              padding: "10px 12px",
              borderRadius: 11,
              background: "var(--bg-0)",
              border: "1px solid var(--line)",
              textAlign: "left",
            }}
          >
            {(() => {
              const bd = beat.voteBreakdown!;
              const maxVotes = Math.max(1, ...bd.rows.map((r) => r.votes));
              return (
                <>
                  {bd.rows.map((row) => {
                    const isWinner = bd.resultId === row.targetId;
                    const s = seats.find((x) => x.seat_id === row.targetId);
                    const vStr = Number.isInteger(row.votes) ? `${row.votes}` : row.votes.toFixed(1).replace(/\.0$/, "");
                    return (
                      <div key={row.targetId} className="col" style={{ gap: 3 }}>
                        <div className="row between" style={{ gap: 8, fontSize: 12 }}>
                          <div className="row" style={{ gap: 6, minWidth: 0 }}>
                            <Avatar name={s?.display_name ?? row.targetId} color={s?.avatar_color ?? accent} size="sm" />
                            <b style={{ color: isWinner ? accent : "var(--tx-0)" }}>{fmtSeat(view, seats, row.targetId)}</b>
                            {!bd.anonymous && row.voters.length > 0 && (
                              <span className="muted ellipsis" style={{ fontSize: 11 }}>
                                ←{" "}
                                {row.voters
                                  .map((vid) => `${seatNo(view, seats, vid)}号${vid === bd.sheriffSeat ? "(警1.5)" : ""}`)
                                  .join("、")}
                              </span>
                            )}
                            {bd.anonymous && (
                              <span className="muted" style={{ fontSize: 11 }}>
                                迷雾匿票
                              </span>
                            )}
                          </div>
                          <span className="mono" style={{ fontWeight: 700, color: isWinner ? accent : "var(--tx-0)", flex: "none" }}>
                            {vStr} 票
                          </span>
                        </div>
                        <div style={{ height: 4, borderRadius: 2, background: "var(--bg-1)", overflow: "hidden" }}>
                          <div
                            style={{
                              width: `${Math.min(100, (row.votes / maxVotes) * 100)}%`,
                              height: "100%",
                              background: isWinner ? accent : "var(--tx-2)",
                              opacity: isWinner ? 0.9 : 0.4,
                            }}
                          />
                        </div>
                      </div>
                    );
                  })}
                  {bd.abstainers.length > 0 && (
                    <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                      弃票（{bd.abstainers.length}）：
                      {bd.abstainers.map((vid) => `${seatNo(view, seats, vid)}号`).join("、")}
                    </div>
                  )}
                </>
              );
            })()}
          </div>
        )}

        {/* Focused seat chips (awake wolves / role / dawn victims) — skip when breakdown already details targets */}
        {!hasBreakdown && beat.focusSeats && beat.focusSeats.length > 0 && (
          <div className="row wrap" style={{ justifyContent: "center", gap: 6, marginTop: 12 }}>
            {beat.focusSeats.slice(0, 6).map((sid, i) => {
              const s = seats.find((x) => x.seat_id === sid);
              return (
                <motion.span
                  key={sid}
                  initial={{ opacity: 0, y: 6, scale: 0.94 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  transition={{ ...settle, delay: 0.2 + i * 0.05 }}
                  className="row"
                  style={{
                    gap: 5,
                    padding: "2px 9px 2px 4px",
                    borderRadius: 999,
                    background: "var(--bg-0)",
                    border: `1px solid ${accent}66`,
                    fontSize: 11.5,
                    fontWeight: 600,
                  }}
                >
                  <Avatar name={s?.display_name ?? sid} color={s?.avatar_color ?? accent} size="sm" />
                  <span>{fmtSeat(view, seats, sid)}</span>
                </motion.span>
              );
            })}
          </div>
        )}

        {/* Hairline countdown progress bar + Pause / Skip controls */}
        <div style={{ marginTop: 15 }}>
          <div style={{ height: 1.5, borderRadius: 2, background: "var(--bg-1)", overflow: "hidden", marginBottom: 9 }}>
            {paused ? (
              <div style={{ width: "100%", height: "100%", background: accent, opacity: 0.45 }} />
            ) : (
              <motion.div
                key={`prog-${beat.id}`}
                initial={{ width: "0%" }}
                animate={{ width: "100%" }}
                transition={{ duration: holdSec, ease: "linear" }}
                style={{ height: "100%", background: accent }}
              />
            )}
          </div>
          <div className="row between" style={{ fontSize: 11.5 }}>
            <span className="row muted" style={{ gap: 6 }}>
              {speakingSeat === "moderator" ? <SpeakingWave color={accent} /> : null}
              {paused ? (
                <span style={{ color: accent, fontWeight: 600 }}>已停留查看</span>
              ) : queueLength > 1 ? (
                <span className="mono">余 {queueLength - 1} 幕</span>
              ) : (
                <span>主持人播报</span>
              )}
            </span>
            <div className="row" style={{ gap: 6 }}>
              <button
                type="button"
                onClick={onTogglePause}
                style={{
                  border: `1px solid ${paused ? accent : "var(--line)"}`,
                  background: paused ? "#fbf3ee" : "transparent",
                  color: paused ? accent : "var(--tx-2)",
                  borderRadius: 999,
                  padding: "2px 9px",
                  fontSize: 11,
                  fontWeight: paused ? 600 : 500,
                  cursor: "pointer",
                }}
              >
                {paused ? "继续" : "停留"}
              </button>
              {queueLength > 1 && (
                <button
                  type="button"
                  onClick={onSkipAll}
                  style={{
                    border: "1px solid var(--line)",
                    background: "transparent",
                    color: "var(--tx-2)",
                    borderRadius: 999,
                    padding: "2px 9px",
                    fontSize: 11,
                    cursor: "pointer",
                  }}
                >
                  全部跳过
                </button>
              )}
              <button
                type="button"
                onClick={onSkip}
                style={{
                  border: "1px solid var(--line-2)",
                  background: "var(--bg-0)",
                  color: "var(--tx-0)",
                  borderRadius: 999,
                  padding: "2px 11px",
                  fontSize: 11.5,
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                跳过
              </button>
            </div>
          </div>
        </div>
      </motion.div>
    </motion.div>
  );
}

/* ───────────── Subtle Non-Blocking Speaker Shift Ribbon ───────────── */
function SpeakerRibbonBanner({
  ribbon,
  seatMap,
}: {
  ribbon: SpeakerRibbon;
  seatMap: Map<string, SeatInfo>;
}) {
  const s = ribbon.seatId ? seatMap.get(ribbon.seatId) : undefined;
  const accent =
    ribbon.tone === "wolf"
      ? "#b5453a"
      : ribbon.tone === "warn"
        ? "#b7791f"
        : ribbon.tone === "info"
          ? "#3e6a99"
          : "#d97757";

  return (
    <motion.div
      key={ribbon.id}
      initial={{ opacity: 0, y: -10 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -8 }}
      transition={spring.snappy}
      className="row"
      style={{
        position: "absolute",
        top: 12,
        left: "50%",
        translateX: "-50%",
        zIndex: 6,
        gap: 8,
        padding: "5px 13px 5px 7px",
        borderRadius: 999,
        background: "#ffffff",
        border: `1px solid ${accent}`,
        boxShadow: "var(--shadow-1)",
        whiteSpace: "nowrap",
        pointerEvents: "none",
      }}
    >
      {s ? (
        <Avatar name={s.display_name} color={s.avatar_color} size="sm" />
      ) : (
        <span style={{ width: 7, height: 7, borderRadius: "50%", background: accent, marginLeft: 4 }} />
      )}
      <span style={{ fontSize: 12.5, fontWeight: 600, color: "var(--tx-0)" }}>{ribbon.label}</span>
      {ribbon.detail && (
        <span className="muted" style={{ fontSize: 11.5 }}>
          · {ribbon.detail}
        </span>
      )}
    </motion.div>
  );
}

/* ───────────── Tier 1: Unified Active Spotlight Hero ───────────── */
function ActiveSpotlightHero({
  view,
  seats,
  seatMap,
  god,
  reveal,
  isNight,
  over,
  focusSeat,
  onUnpin,
  awakeSeats,
  activeNightRole,
  presences,
  pending,
  progress,
  utterances,
  thoughtByUtteranceKey,
  tonightWolfChats,
  wolfThoughtMap,
  thoughts,
  heroOsOpen,
  onToggleHeroOs,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
  god: boolean;
  reveal: boolean;
  isNight: boolean;
  over: boolean;
  focusSeat: string | null;
  onUnpin: () => void;
  awakeSeats: string[];
  activeNightRole: "werewolf" | "guard" | "seer" | "witch" | null;
  presences: Record<string, Presence>;
  pending: StageProps["pendingActions"];
  progress: Record<string, SeatProgress>;
  utterances: UtteranceItem[];
  thoughtByUtteranceKey: Map<string, string>;
  tonightWolfChats: any[];
  wolfThoughtMap: Map<number, string>;
  thoughts: Thought[];
  heroOsOpen: boolean;
  onToggleHeroOs: () => void;
}) {
  const speakingSeat = useSpeakingSeat();
  const pb = view.public_board ?? {};
  const ps = view.private_state ?? {};
  const phase = String(view.phase_id ?? pb.phase_id ?? "");

  // 0. Spectator manually pinned a seat -> Show calm dedicated Seat Spotlight Card!
  if (focusSeat) {
    const s = seatMap.get(focusSeat);
    const dead = isDead(view, focusSeat);
    const rec = dead ? deathRecord(view, focusSeat) : null;
    const role = seatRole(view, focusSeat);
    const canSeeRole =
      (god && reveal) ||
      view.viewer === focusSeat ||
      !!pb.final_roles ||
      (pb.revealed_idiots ?? []).includes(focusSeat) ||
      (ps.teammates ?? []).includes(focusSeat);
    const rm = role && canSeeRole ? ROLE[role] : undefined;
    const prog = progress[focusSeat];
    const lastSp = [...utterances].reverse().find((u) => u.seat_id === focusSeat);
    const lastThought = god ? [...thoughts].reverse().find((t) => t.seat_id === focusSeat) : undefined;
    const pot = god ? ps.potions?.[focusSeat] : undefined;
    const lastG = god ? ps.guard_history?.[focusSeat] : undefined;

    return (
      <div className="col" style={{ gap: 10 }}>
        <div className="row between" style={{ gap: 8 }}>
          <div className="row" style={{ gap: 8, minWidth: 0 }}>
            <Avatar name={s?.display_name ?? focusSeat} color={s?.avatar_color ?? "#8c8980"} size="sm" dead={dead} />
            <span className="mono" style={{ fontSize: 12, fontWeight: 700 }}>
              {seatNo(view, seats, focusSeat)}号
            </span>
            <b className="ellipsis" style={{ fontSize: 14 }}>
              {s?.display_name ?? focusSeat}
            </b>
            {rm && (
              <span className={`pill ${rm.tone}`} style={{ height: 20, fontSize: 11 }}>
                {rm.zh}
              </span>
            )}
            {dead && (
              <span className="pill muted" style={{ height: 20, fontSize: 11 }}>
                {CAUSE_ZH[(god && reveal && rec?.trueCause) || rec?.cause || ""] ?? "已出局"}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={onUnpin}
            style={{
              border: "1px solid var(--line-2)",
              background: "#ffffff",
              color: "var(--accent-deep)",
              borderRadius: 999,
              padding: "2px 9px",
              fontSize: 11,
              fontWeight: 600,
              cursor: "pointer",
              flex: "none",
            }}
          >
            恢复跟拍
          </button>
        </div>

        {(pot || lastG) && (
          <div className="row wrap muted" style={{ gap: 10, fontSize: 12 }}>
            {pot && (
              <span>
                药水：解药{pot.has_antidote ? "在" : "已用"} · 毒药{pot.has_poison ? "在" : "已用"}
              </span>
            )}
            {lastG && <span>昨夜守护：{fmtSeat(view, seats, lastG)}</span>}
          </div>
        )}

        {hasDraft(prog) ? (
          <LiveDraft seat={s} progress={prog} />
        ) : lastSp ? (
          <div
            style={{
              padding: "10px 12px",
              borderRadius: 12,
              background: "#ffffff",
              border: "1px solid var(--line)",
            }}
          >
            <div className="row between muted" style={{ fontSize: 11.5, marginBottom: 4 }}>
              <span>最近发言 · {lastSp.tagLabel}</span>
              <span>第 {lastSp.round} 轮</span>
            </div>
            <div style={{ fontSize: 13.5, lineHeight: 1.65, color: "var(--tx-0)", whiteSpace: "pre-wrap" }}>
              <AnnotatedText text={lastSp.text} />
            </div>
            <JargonFootnote text={lastSp.text} />
          </div>
        ) : (
          <div className="muted" style={{ fontSize: 12.5 }}>
            该席位尚无公开记录。
          </div>
        )}

        {god && lastThought?.inner_thought && (
          <CollapsibleOS text={lastThought.inner_thought} open={heroOsOpen} onToggle={onToggleHeroOs} label="最新内心 OS" />
        )}
      </div>
    );
  }

  // 1. Game Over / Post-game Victory Editorial Banner
  if (over) {
    const roles = pb.final_roles ?? {};
    const winners: string[] = pb.outcome?.winner_seats ?? [];
    const wolfWin = pb.outcome?.winner_factions?.includes("werewolf");
    return (
      <div className="col" style={{ gap: 10 }}>
        <div className="row between" style={{ gap: 10 }}>
          <div className="row" style={{ gap: 8 }}>
            <TrophyGlyph size={18} color={wolfWin ? "#b5453a" : "#d97757"} />
            <span className="serif" style={{ fontSize: 18, fontWeight: 600 }}>
              {wolfWin ? "狼人阵营获胜" : pb.outcome?.winner_factions?.includes("villager") ? "好人阵营获胜" : "本局终章"}
            </span>
          </div>
          <span className="pill" style={{ height: 22, fontSize: 11 }}>
            {phase === "post_game_chat" ? "赛后茶话会中" : "已结算"}
          </span>
        </div>
        {pb.outcome?.reason && (
          <div className="dim" style={{ fontSize: 13, lineHeight: 1.55 }}>
            {pb.outcome.reason}
          </div>
        )}
        <div className="row wrap" style={{ gap: 6 }}>
          {seats.map((s) => {
            const rKey = roles[s.seat_id]?.role ?? seatRole(view, s.seat_id);
            const r = rKey ? ROLE[rKey] : undefined;
            const win = winners.includes(s.seat_id);
            return (
              <div
                key={s.seat_id}
                className="row"
                style={{
                  gap: 5,
                  padding: "3px 8px 3px 4px",
                  borderRadius: 999,
                  background: win ? "#fbf3ee" : "#ffffff",
                  border: `1px solid ${win ? "var(--accent)" : "var(--line)"}`,
                  whiteSpace: "nowrap",
                  fontSize: 11.5,
                }}
              >
                <Avatar name={s.display_name} color={s.avatar_color} size="sm" dead={isDead(view, s.seat_id)} />
                <span className="mono" style={{ fontWeight: 700 }}>
                  {seatNo(view, seats, s.seat_id)}号
                </span>
                {r && <span style={{ color: r.color, fontWeight: 600 }}>{r.zh}</span>}
                {win && <span style={{ color: "var(--accent-deep)", fontWeight: 700 }}>胜</span>}
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  // 2. Night Phase (God view): Active Role Perspective Hero!
  if (isNight && god) {
    const rm = activeNightRole ? ROLE[activeNightRole] : undefined;
    const ni = ps.night_intentions ?? {};
    const streamingAwake = awakeSeats.filter((sid) => hasDraft(progress[sid]));
    const fallbackStreaming =
      streamingAwake.length > 0
        ? streamingAwake
        : seats.map((s) => s.seat_id).filter((sid) => hasDraft(progress[sid]));
    const thinkingNow = awakeSeats.some((sid) => presences[sid]?.state === "thinking");
    const latestWolfChat = tonightWolfChats.length > 0 ? tonightWolfChats[tonightWolfChats.length - 1] : null;
    const latestWolfInner = latestWolfChat ? wolfThoughtMap.get(tonightWolfChats.length - 1) : undefined;
    const latestRoleThought = activeNightRole
      ? [...thoughts]
          .reverse()
          .find((t) => t.round_no === pb.round && awakeSeats.includes(t.seat_id) && /night_/.test(t.phase_id))
      : undefined;

    return (
      <div className="col" style={{ gap: 10 }}>
        {/* Night Role Spotlight Header */}
        <div className="row between wrap" style={{ gap: 8 }}>
          <div className="row" style={{ gap: 7 }}>
            {activeNightRole ? (
              <RoleGlyph role={activeNightRole} size={17} color={rm?.color ?? "#5d6a78"} />
            ) : (
              <MoonGlyph size={16} color="#5d6a78" />
            )}
            <span className="serif" style={{ fontSize: 16.5, fontWeight: 600, color: "var(--tx-0)" }}>
              {activeNightRole === "werewolf"
                ? "狼人视角 · 暗夜密谋"
                : activeNightRole === "guard"
                  ? "守卫视角 · 守护抉择"
                  : activeNightRole === "seer"
                    ? "预言家视角 · 查验身份"
                    : activeNightRole === "witch"
                      ? "女巫视角 · 魔药抉择"
                      : "暗夜潜行"}
            </span>
          </div>

          <div className="row" style={{ gap: 5 }}>
            {awakeSeats.map((sid) => {
              const s = seatMap.get(sid);
              const busy = presences[sid]?.state === "thinking";
              return (
                <span
                  key={sid}
                  className="row"
                  style={{
                    gap: 4,
                    padding: "2px 8px 2px 4px",
                    borderRadius: 999,
                    background: "#ffffff",
                    border: `1px solid ${busy ? rm?.color ?? "var(--accent)" : "var(--line-2)"}`,
                    fontSize: 11.5,
                    fontWeight: 600,
                  }}
                >
                  <Avatar name={s?.display_name ?? sid} color={s?.avatar_color ?? "#888"} size="sm" />
                  <span>{seatNo(view, seats, sid)}号</span>
                  {busy && <i className="dot pulse" style={{ color: rm?.color ?? "var(--accent)" }} />}
                </span>
              );
            })}
          </div>
        </div>

        {/* Contextual 1-line role brief (Witch knife target / Guard last target / Seer result / Wolf target) */}
        {activeNightRole === "witch" && (
          <div
            className="row wrap"
            style={{
              gap: 8,
              padding: "7px 10px",
              borderRadius: 10,
              background: "#ffffff",
              border: "1px solid var(--line)",
              fontSize: 12.5,
            }}
          >
            <span className="muted">今夜狼刀：</span>
            <b style={{ color: ni.wolf_target ? "var(--danger)" : "var(--tx-1)" }}>
              {ni.wolf_target ? fmtSeat(view, seats, ni.wolf_target) : "空刀"}
            </b>
            <span className="muted">·</span>
            {Object.values<any>(ps.potions ?? {})[0] && (
              <span className="dim">
                解药{Object.values<any>(ps.potions ?? {})[0].has_antidote ? "在" : "已用"} / 毒药
                {Object.values<any>(ps.potions ?? {})[0].has_poison ? "在" : "已用"}
              </span>
            )}
          </div>
        )}

        {activeNightRole === "guard" && (
          <div className="muted" style={{ fontSize: 12.5 }}>
            昨夜守护：
            <b style={{ color: "var(--tx-0)" }}>
              {(() => {
                const prevG = Object.values<string | null>(ps.guard_history ?? {})[0];
                return prevG ? fmtSeat(view, seats, prevG) : "无（首夜或空守）";
              })()}
            </b>
          </div>
        )}

        {/* Live streaming thinking front-and-center! */}
        {fallbackStreaming.length > 0 ? (
          <div className="col" style={{ gap: 8 }}>
            {fallbackStreaming.slice(0, 2).map((sid, i) => (
              <LiveDraft
                key={`hero-nd-${sid}`}
                seat={seatMap.get(sid)}
                progress={progress[sid]}
                compact={i > 0}
                accent={rm?.color}
                label={activeNightRole ? `${seatNo(view, seats, sid)}号 · ${ROLE[activeNightRole]?.zh}思考中` : undefined}
              />
            ))}
          </div>
        ) : activeNightRole === "werewolf" && latestWolfChat ? (
          /* Latest wolf secret message right in the spotlight */
          <div
            style={{
              padding: "10px 13px",
              borderRadius: 12,
              background: "#ffffff",
              border: "1px solid #ead8d4",
              borderLeft: "3px solid #b5453a",
            }}
          >
            <div className="row between" style={{ marginBottom: 5, fontSize: 12 }}>
              <span className="row" style={{ gap: 6 }}>
                <b style={{ color: "var(--tx-0)" }}>{fmtSeat(view, seats, latestWolfChat.seat_id)}</b>
                <span className="muted">狼频密语</span>
              </span>
              {latestWolfChat.suggest_target && (
                <span className="pill danger" style={{ height: 19, fontSize: 10.5 }}>
                  建议刀 → {fmtSeat(view, seats, latestWolfChat.suggest_target)}
                </span>
              )}
            </div>
            <div style={{ fontSize: 13.5, lineHeight: 1.65, color: "var(--tx-0)" }}>
              <AnnotatedText text={latestWolfChat.message} />
            </div>
            <JargonFootnote text={latestWolfChat.message} />
            {latestWolfInner && (
              <CollapsibleOS text={latestWolfInner} open={heroOsOpen} onToggle={onToggleHeroOs} />
            )}
          </div>
        ) : latestRoleThought?.inner_thought ? (
          <div
            style={{
              padding: "10px 13px",
              borderRadius: 12,
              background: "#ffffff",
              border: "1px solid var(--line)",
            }}
          >
            <div className="muted" style={{ fontSize: 11.5, marginBottom: 4 }}>
              {fmtSeat(view, seats, latestRoleThought.seat_id)} · 夜间内心独白
            </div>
            <div style={{ fontSize: 13, lineHeight: 1.6, color: "var(--tx-1)" }}>{latestRoleThought.inner_thought}</div>
          </div>
        ) : (
          <div className="row muted" style={{ gap: 8, fontSize: 13, padding: "4px 2px" }}>
            {thinkingNow && <i className="dot pulse" style={{ color: rm?.color ?? "#5d6a78" }} />}
            <span>
              {thinkingNow
                ? `${rm?.zh ?? "夜间角色"}正在权衡今晚行动…`
                : `等待${rm?.zh ?? "夜间角色"}完成行动…`}
            </span>
          </div>
        )}
      </div>
    );
  }

  // 3. Night Phase (Fog-of-War Seat view)
  if (isNight && !god) {
    const myRole = ps.role as string | undefined;
    const myRm = myRole ? ROLE[myRole] : undefined;
    return (
      <div className="col" style={{ gap: 8 }}>
        <div className="row between">
          <div className="row" style={{ gap: 7 }}>
            {myRm ? <RoleGlyph role={myRole} size={16} color={myRm.color} /> : <MoonGlyph size={15} color="#5d6a78" />}
            <span className="serif" style={{ fontSize: 16, fontWeight: 600 }}>
              {ps.role_name ?? myRm?.zh ?? "暗夜席位"}
            </span>
          </div>
          <span className="muted" style={{ fontSize: 12 }}>
            {awakeSeats.includes(view.viewer) ? "当前轮到你行动" : "暗夜沉睡中"}
          </span>
        </div>
        <div className="dim" style={{ fontSize: 13, lineHeight: 1.6 }}>
          {awakeSeats.includes(view.viewer)
            ? "请在下方操作台完成你的夜间技能行动。"
            : "天黑请闭眼，静待天明破晓…"}
        </div>
      </div>
    );
  }

  // 4. Day / Sheriff / Vote / Last Words / Hunter Spotlight Hero
  const curSpeaker: string | null = pb.current_speaker ?? null;
  const order: string[] = pb.speaking_order ?? [];
  const quitSet = new Set<string>(pb.quit_candidates ?? []);
  const isVotePhase = /vote|sheriff_signup/.test(phase);

  const streamingSeats = seats
    .map((s) => s.seat_id)
    .filter((sid) => hasDraft(progress[sid]))
    .sort((a, b) => (a === curSpeaker ? -1 : b === curSpeaker ? 1 : 0));

  const latestRoundUtterance = [...utterances].reverse().find((u) => u.round === pb.round) ?? utterances[utterances.length - 1] ?? null;
  const featuredSeat = curSpeaker ? seatMap.get(curSpeaker) : latestRoundUtterance ? seatMap.get(latestRoundUtterance.seat_id) : undefined;
  const featuredOs = latestRoundUtterance ? thoughtByUtteranceKey.get(latestRoundUtterance.key) : undefined;

  const pendingEntries = Object.entries(pending ?? {}).filter(([, act]) => Boolean(act));

  return (
    <div className="col" style={{ gap: 10 }}>
      {/* Day Spotlight Header + Compact Speaking Order Strip */}
      <div className="row between wrap" style={{ gap: 8 }}>
        <div className="row" style={{ gap: 7 }}>
          <span className="serif" style={{ fontSize: 16.5, fontWeight: 600, color: "var(--tx-0)" }}>
            {curSpeaker
              ? `${fmtSeat(view, seats, curSpeaker)}`
              : String(view.phase_label ?? pb.phase_label ?? "圆桌议事").replace(/^.*?·\s*/, "")}
          </span>
          {curSpeaker && pb.sheriff_seat === curSpeaker && <SheriffBadgeIcon size={14} />}
          {curSpeaker && presences[curSpeaker]?.state === "thinking" && (
            <span className="pill warn" style={{ height: 20, fontSize: 10.5 }}>
              <i className="dot pulse" /> 构思中
            </span>
          )}
          {curSpeaker && speakingSeat === curSpeaker && <SpeakingWave color={featuredSeat?.avatar_color} />}
        </div>

        {/* Compact inline speaking order numbers */}
        {order.length > 0 && (
          <div className="row wrap" style={{ gap: 3 }}>
            {order.map((sid, idx) => {
              const isCur = sid === curSpeaker;
              const isQuit = quitSet.has(sid);
              const isPast = curSpeaker ? order.indexOf(curSpeaker) > idx : false;
              return (
                <span
                  key={`${sid}-${idx}`}
                  title={fmtSeat(view, seats, sid)}
                  className="mono"
                  style={{
                    minWidth: 22,
                    height: 20,
                    padding: "0 5px",
                    borderRadius: 999,
                    display: "inline-grid",
                    placeItems: "center",
                    fontSize: 10.5,
                    fontWeight: isCur ? 700 : 500,
                    background: isCur ? "var(--ink)" : "#ffffff",
                    color: isCur ? "var(--on-ink)" : isPast || isQuit ? "var(--tx-3)" : "var(--tx-1)",
                    border: `1px solid ${isCur ? "var(--ink)" : "var(--line)"}`,
                    textDecoration: isQuit ? "line-through" : undefined,
                  }}
                >
                  {seatNo(view, seats, sid)}
                </span>
              );
            })}
          </div>
        )}
      </div>

      {/* Primary Hero Content: Simultaneous Vote Board FIRST during vote phases, else Live Draft or Featured Speech */}
      {isVotePhase ? (
        (() => {
          const aliveSeats: string[] = Array.isArray(pb.alive_seats)
            ? pb.alive_seats
            : seats.filter((s) => !isDead(view, s.seat_id)).map((s) => s.seat_id);
          const thinkingVoters = aliveSeats.filter(
            (sid) => !pending?.[sid] && (presences[sid]?.state === "thinking" || presences[sid]?.state === "waiting_action"),
          );
          const sheriffSid: string | null = pb.sheriff_seat ?? null;
          const liveTallies = new Map<string, { votes: number; voters: string[] }>();
          const liveAbstainers: string[] = [];
          if (god && phase !== "sheriff_signup") {
            for (const [sid, act] of pendingEntries) {
              if (!act) continue;
              const tgt = act.payload?.target as string | null | undefined;
              if (!tgt) {
                liveAbstainers.push(sid);
              } else {
                const w = sid === sheriffSid && /day_/.test(phase) ? 1.5 : 1;
                const cur = liveTallies.get(tgt) ?? { votes: 0, voters: [] };
                cur.votes = Math.round((cur.votes + w) * 10) / 10;
                cur.voters.push(sid);
                liveTallies.set(tgt, cur);
              }
            }
          }
          const sortedTallies = [...liveTallies.entries()].sort((a, b) => b[1].votes - a[1].votes);
          const maxLive = Math.max(1, ...sortedTallies.map(([, d]) => d.votes));

          return (
            <div
              className="col"
              style={{
                gap: 8,
                padding: "11px 13px",
                borderRadius: 12,
                background: "#ffffff",
                border: "1px solid var(--line)",
              }}
            >
              <div className="row between" style={{ fontSize: 12.5 }}>
                <span style={{ fontWeight: 600 }}>
                  {phase === "sheriff_signup" ? "全员同步报名上警" : "全员同步投票（收齐后统一开票）"}
                </span>
                {god && (
                  <span className="mono muted" style={{ fontSize: 11.5 }}>
                    已投 {pendingEntries.length}/{aliveSeats.length}
                  </span>
                )}
              </div>

              {god && phase === "sheriff_signup" && pendingEntries.length > 0 ? (
                <div className="row wrap" style={{ gap: 5 }}>
                  {pendingEntries.map(([sid, act]) => {
                    if (!act) return null;
                    const run = Boolean(act.payload?.run);
                    return (
                      <span key={sid} className={`pill ${run ? "warn" : ""}`} style={{ height: 21, fontSize: 11 }}>
                        {seatNo(view, seats, sid)}号 · {run ? "上警" : "警下"}
                      </span>
                    );
                  })}
                </div>
              ) : god && (sortedTallies.length > 0 || liveAbstainers.length > 0) ? (
                <div className="col" style={{ gap: 5 }}>
                  {sortedTallies.map(([tgt, info]) => {
                    const vStr = Number.isInteger(info.votes) ? `${info.votes}` : info.votes.toFixed(1).replace(/\.0$/, "");
                    return (
                      <div key={tgt} className="col" style={{ gap: 2 }}>
                        <div className="row between" style={{ fontSize: 12 }}>
                          <span className="row" style={{ gap: 6, minWidth: 0 }}>
                            <b style={{ color: "var(--tx-0)" }}>{fmtSeat(view, seats, tgt)}</b>
                            <span className="muted ellipsis" style={{ fontSize: 11 }}>
                              ← {info.voters.map((v) => `${seatNo(view, seats, v)}号${v === sheriffSid && /day_/.test(phase) ? "★" : ""}`).join("、")}
                            </span>
                          </span>
                          <span className="mono" style={{ fontWeight: 700, color: "#d97757", flex: "none" }}>
                            {vStr} 票
                          </span>
                        </div>
                        <div style={{ height: 3, borderRadius: 2, background: "var(--bg-1)", overflow: "hidden" }}>
                          <div style={{ width: `${(info.votes / maxLive) * 100}%`, height: "100%", background: "#d97757", opacity: 0.75 }} />
                        </div>
                      </div>
                    );
                  })}
                  {liveAbstainers.length > 0 && (
                    <div className="muted" style={{ fontSize: 11 }}>
                      弃票：{liveAbstainers.map((v) => `${seatNo(view, seats, v)}号`).join("、")}
                    </div>
                  )}
                </div>
              ) : (
                <div className="muted" style={{ fontSize: 12.5 }}>
                  所有有投票权的玩家正在同步表决，收齐后立即公布最终票数…
                </div>
              )}

              {thinkingVoters.length > 0 && (
                <div className="row wrap" style={{ gap: 6, fontSize: 11.5, color: "var(--tx-2)", paddingTop: 4, borderTop: "1px solid var(--line)" }}>
                  <span className="row" style={{ gap: 4 }}>
                    <i className="dot pulse" style={{ color: "var(--warn)" }} />
                    等待投票：
                  </span>
                  <span>{thinkingVoters.map((sid) => `${seatNo(view, seats, sid)}号`).join("、")}</span>
                </div>
              )}
            </div>
          );
        })()
      ) : streamingSeats.length > 0 ? (
        <div className="col" style={{ gap: 6 }}>
          <LiveDraft
            seat={seatMap.get(streamingSeats[0])}
            progress={progress[streamingSeats[0]]}
            accent={streamingSeats[0] === curSpeaker ? "#d97757" : undefined}
            label={streamingSeats[0] === curSpeaker ? `${seatNo(view, seats, streamingSeats[0])}号 · 正在组织发言` : undefined}
          />
          {streamingSeats.length > 1 && (
            <div className="muted" style={{ fontSize: 11.5 }}>
              另有 {streamingSeats.length - 1} 位席位正在同步思考：{streamingSeats.slice(1).map((sid) => `${seatNo(view, seats, sid)}号`).join("、")}
            </div>
          )}
        </div>
      ) : latestRoundUtterance ? (
        <div
          style={{
            padding: "11px 14px",
            borderRadius: 12,
            background: "#ffffff",
            border: `1px solid ${latestRoundUtterance.exploded ? "#e7c1bc" : "var(--line)"}`,
          }}
        >
          <div className="row between" style={{ gap: 8, marginBottom: 6, fontSize: 12 }}>
            <div className="row" style={{ gap: 6, minWidth: 0 }}>
              <Avatar
                name={seatMap.get(latestRoundUtterance.seat_id)?.display_name ?? latestRoundUtterance.seat_id}
                color={seatMap.get(latestRoundUtterance.seat_id)?.avatar_color ?? "#888"}
                size="sm"
              />
              <b style={{ color: "var(--tx-0)" }}>{fmtSeat(view, seats, latestRoundUtterance.seat_id)}</b>
              {(() => {
                const r = seatRole(view, latestRoundUtterance.seat_id);
                const canSee = (god && reveal) || view.viewer === latestRoundUtterance.seat_id || !!pb.final_roles;
                const rm = r && canSee ? ROLE[r] : undefined;
                return rm ? (
                  <span className={`pill ${rm.tone}`} style={{ height: 18, fontSize: 10 }}>
                    {rm.zh}
                  </span>
                ) : null;
              })()}
            </div>
            <div className="row" style={{ gap: 5, flex: "none" }}>
              {latestRoundUtterance.callVoteTarget && (
                <span className="pill danger" style={{ height: 19, fontSize: 10.5 }}>
                  号票 → {seatNo(view, seats, latestRoundUtterance.callVoteTarget)}号
                </span>
              )}
              <span className="muted" style={{ fontSize: 11.5 }}>
                {latestRoundUtterance.tagLabel}
              </span>
            </div>
          </div>
          <div style={{ fontSize: 14, lineHeight: 1.7, color: "var(--tx-0)", whiteSpace: "pre-wrap" }}>
            <AnnotatedText text={latestRoundUtterance.text} />
          </div>
          <JargonFootnote text={latestRoundUtterance.text} />
          {god && featuredOs && (
            <CollapsibleOS text={featuredOs} open={heroOsOpen} onToggle={onToggleHeroOs} />
          )}
        </div>
      ) : (
        <div className="muted" style={{ fontSize: 13 }}>
          {curSpeaker ? `等待 ${fmtSeat(view, seats, curSpeaker)} 发言…` : "等待本阶段进展…"}
        </div>
      )}
    </div>
  );
}

/* ───────────── Single Collapsible Inner OS Strip ───────────── */
function CollapsibleOS({
  text,
  open,
  onToggle,
  label = "内心 OS",
}: {
  text: string;
  open: boolean;
  onToggle: () => void;
  label?: string;
}) {
  return (
    <div style={{ marginTop: 8 }}>
      <button
        type="button"
        onClick={onToggle}
        style={{
          border: 0,
          background: "transparent",
          padding: 0,
          cursor: "pointer",
          fontSize: 11.5,
          fontWeight: 600,
          color: "var(--accent-deep)",
          display: "inline-flex",
          alignItems: "center",
          gap: 5,
        }}
      >
        <span className="serif">{label}</span>
        <span className="muted" style={{ fontWeight: 400 }}>
          {open ? "收起" : "展开"}
        </span>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={spring.fluid}
            style={{ overflow: "hidden" }}
          >
            <div
              style={{
                marginTop: 5,
                padding: "6px 10px",
                borderLeft: "2px solid var(--accent)",
                background: "var(--bg-1)",
                borderRadius: "0 8px 8px 0",
                fontSize: 12.5,
                lineHeight: 1.6,
                color: "var(--tx-1)",
                whiteSpace: "pre-wrap",
              }}
            >
              {text}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/* ───────────── Tab 1: 本轮实况 (Clean Chronological Editorial Feed) ───────────── */
function LiveRoundStream({
  view,
  events,
  seats,
  seatMap,
  god,
  reveal,
  showOS,
  utterances,
  thoughtByKey,
  tonightWolfChats,
  wolfThoughtMap,
  thoughts,
  roundFilter,
  focusSeat,
  isNight,
}: {
  view: ViewProjection;
  events: StageProps["events"];
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
  god: boolean;
  reveal: boolean;
  showOS: boolean;
  utterances: UtteranceItem[];
  thoughtByKey: Map<string, string>;
  tonightWolfChats: any[];
  wolfThoughtMap: Map<number, string>;
  thoughts: Thought[];
  roundFilter: "current" | "all";
  focusSeat: string | null;
  isNight: boolean;
}) {
  const speaking = useSpeakingSeat();
  const pb = view.public_board ?? {};
  const curRound = Number(pb.round ?? 1) || 1;

  const list = useMemo(() => {
    const base: Array<{
      key: string;
      round: number;
      seat_id: string;
      tagLabel: string;
      tagTone?: string;
      text: string;
      meta?: string;
      inner?: string;
      isWolf?: boolean;
      exploded?: boolean;
      orderVal: number;
    }> = [];

    // Include God-view night actions (Wolf kill, Guard protect, Seer check, Witch potion) in the live round feed!
    if (god) {
      for (const ev of events) {
        const evRound = Number(ev.payload?.round ?? ev.round_no ?? 1) || 1;
        if (roundFilter === "current" && evRound !== curRound) continue;
        const p = ev.payload ?? {};
        const actor = String(ev.actor_seat_id ?? p.seat_id ?? "");
        const findNightThought = (sid: string, phasePat: RegExp) =>
          thoughts.find((t) => t.seat_id === sid && t.round_no === evRound && phasePat.test(t.phase_id))?.inner_thought;

        if (ev.event_type === "werewolf.seer_result" && actor) {
          const tgt = p.target ? String(p.target) : "";
          const isWolf = p.result === "werewolf";
          base.push({
            key: `ev-seer-${ev.event_seq}`,
            round: evRound,
            seat_id: actor,
            tagLabel: `第${evRound}夜 · 预言查验`,
            tagTone: isWolf ? "danger" : "info",
            meta: isWolf ? "查杀（狼人）" : "金水（好人）",
            text: `查验了 ${fmtSeat(view, seats, tgt)}，验出身份为：${isWolf ? "查杀（狼人阵营）" : "金水（好人阵营）"}。`,
            inner: findNightThought(actor, /night_seer/),
            orderVal: ev.event_seq,
          });
        } else if (ev.event_type === "werewolf.witch_acted" && actor) {
          const act = String(p.action ?? "pass");
          const tgt = p.target ? String(p.target) : null;
          const meta = act === "save" ? "使用解药" : act === "poison" ? "使用毒药" : "未用药";
          const text =
            act === "save" && tgt
              ? `使用解药救活了今夜被刀的 ${fmtSeat(view, seats, tgt)}（银水）。`
              : act === "poison" && tgt
                ? `对 ${fmtSeat(view, seats, tgt)} 使用了毒药。`
                : "今夜选择保留药水不使用。";
          base.push({
            key: `ev-witch-${ev.event_seq}`,
            round: evRound,
            seat_id: actor,
            tagLabel: `第${evRound}夜 · 女巫用药`,
            tagTone: act === "poison" ? "danger" : "vio",
            meta,
            text,
            inner: findNightThought(actor, /night_witch/),
            orderVal: ev.event_seq,
          });
        } else if (ev.event_type === "werewolf.guard_protected" && actor) {
          const tgt = p.target ? String(p.target) : null;
          base.push({
            key: `ev-guard-${ev.event_seq}`,
            round: evRound,
            seat_id: actor,
            tagLabel: `第${evRound}夜 · 守卫守护`,
            tagTone: "live",
            meta: tgt ? `守护 ${seatNo(view, seats, tgt)}号` : "空守",
            text: tgt ? `今夜举盾守护了 ${fmtSeat(view, seats, tgt)}。` : "今夜选择空守。",
            inner: findNightThought(actor, /night_guard/),
            orderVal: ev.event_seq,
          });
        } else if (ev.event_type === "werewolf.wolf_kill_locked") {
          const tgt = p.target ? String(p.target) : null;
          const firstWolf = Object.keys(p.votes ?? {})[0] ?? actor;
          if (firstWolf) {
            base.push({
              key: `ev-wkill-${ev.event_seq}`,
              round: evRound,
              seat_id: firstWolf,
              tagLabel: `第${evRound}夜 · 狼刀锁定`,
              tagTone: "danger",
              meta: tgt ? `落刀 ${seatNo(view, seats, tgt)}号` : "空刀",
              text: tgt ? `狼队今晚锁定袭击 ${fmtSeat(view, seats, tgt)}。` : "狼队今晚选择空刀。",
              isWolf: true,
              orderVal: ev.event_seq,
            });
          }
        }
      }
    }

    // Include tonight's wolf chats at top when God view is in night (or viewing all)
    if (god && isNight && tonightWolfChats.length > 0) {
      tonightWolfChats.forEach((c, idx) => {
        base.push({
          key: `wc-${curRound}-${idx}`,
          round: c.round ?? curRound,
          seat_id: c.seat_id,
          tagLabel: "狼频密谋",
          tagTone: "danger",
          text: c.message,
          meta: c.suggest_target ? `建议刀 ${seatNo(view, seats, c.suggest_target)}号` : undefined,
          inner: wolfThoughtMap.get(idx),
          isWolf: true,
          orderVal: 1_000_000 + idx,
        });
      });
    }

    for (const u of utterances) {
      if (roundFilter === "current" && u.round !== curRound) continue;
      const meta = u.callVoteTarget
        ? `号票 ${seatNo(view, seats, u.callVoteTarget)}号`
        : u.shotTarget
          ? `枪指 ${seatNo(view, seats, u.shotTarget)}号`
          : u.quitCampaign
            ? "退水"
            : undefined;
      base.push({
        key: u.key,
        round: u.round,
        seat_id: u.seat_id,
        tagLabel: u.tagLabel,
        tagTone: u.tagTone,
        text: u.text,
        meta,
        inner: thoughtByKey.get(u.key),
        exploded: u.exploded,
        orderVal: u.seqHint,
      });
    }

    const filtered = focusSeat ? base.filter((x) => x.seat_id === focusSeat) : base;
    return filtered.sort((a, b) => b.orderVal - a.orderVal);
  }, [god, events, thoughts, isNight, tonightWolfChats, curRound, wolfThoughtMap, utterances, roundFilter, focusSeat, thoughtByKey, view, seats]);

  if (!list.length) {
    return (
      <div className="muted" style={{ fontSize: 13, padding: "14px 2px", textAlign: "center" }}>
        {focusSeat
          ? `${fmtSeat(view, seats, focusSeat)} 在当前筛选下暂无发言记录`
          : isNight
            ? "暗夜进行中，等待狼频密语或黎明发言…"
            : "等待第一位玩家公开发言…"}
      </div>
    );
  }

  return (
    <div className="col" style={{ gap: 0 }}>
      {list.map((item, i) => {
        const s = seatMap.get(item.seat_id);
        const role = seatRole(view, item.seat_id);
        const canSeeRole =
          (god && reveal) ||
          view.viewer === item.seat_id ||
          !!pb.final_roles ||
          (pb.revealed_idiots ?? []).includes(item.seat_id);
        const rm = role && canSeeRole ? ROLE[role] : undefined;

        return (
          <div
            key={item.key}
            style={{
              padding: "10px 2px",
              borderBottom: i === list.length - 1 ? "none" : "1px solid var(--line)",
            }}
          >
            <div className="row between" style={{ gap: 8, marginBottom: 4, fontSize: 12 }}>
              <div className="row" style={{ gap: 6, minWidth: 0 }}>
                <Avatar name={s?.display_name ?? item.seat_id} color={s?.avatar_color ?? "#888"} size="sm" />
                <span className="mono" style={{ fontWeight: 700, color: "var(--tx-1)" }}>
                  {seatNo(view, seats, item.seat_id)}号
                </span>
                <b className="ellipsis" style={{ color: "var(--tx-0)" }}>
                  {s?.display_name ?? item.seat_id}
                </b>
                {rm && (
                  <span style={{ fontSize: 11, fontWeight: 600, color: rm.color }}>
                    · {rm.zh}
                  </span>
                )}
                {speaking === item.seat_id && i === 0 && <SpeakingWave color={s?.avatar_color} />}
              </div>

              <div className="row" style={{ gap: 6, flex: "none", fontSize: 11 }}>
                {item.meta && (
                  <span style={{ color: item.isWolf ? "#b5453a" : "var(--accent-deep)", fontWeight: 600 }}>
                    {item.meta}
                  </span>
                )}
                <span className="muted">{item.tagLabel}</span>
              </div>
            </div>

            <div
              style={{
                paddingLeft: 30,
                fontSize: 13.5,
                lineHeight: 1.65,
                color: item.exploded ? "#b5453a" : "var(--tx-0)",
                whiteSpace: "pre-wrap",
              }}
            >
              <AnnotatedText text={item.text} />
            </div>

            {god && showOS && item.inner && (
              <div
                style={{
                  marginLeft: 30,
                  marginTop: 6,
                  padding: "5px 9px",
                  borderLeft: "2px solid var(--accent)",
                  background: "var(--bg-0)",
                  borderRadius: "0 7px 7px 0",
                  fontSize: 12,
                  lineHeight: 1.55,
                  color: "var(--tx-1)",
                }}
              >
                <span className="serif" style={{ color: "var(--accent-deep)", marginRight: 6, fontWeight: 600 }}>
                  心里
                </span>
                {item.inner}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/* ───────────── Tab 2: 暗夜记录 (God Night Ledger) ───────────── */
function GodNightLedger({
  view,
  seats,
  seatMap,
  reveal,
  showOS,
  tonightWolfChats,
  wolfThoughtMap,
  thoughts,
}: {
  view: ViewProjection;
  seats: SeatInfo[];
  seatMap: Map<string, SeatInfo>;
  reveal: boolean;
  showOS: boolean;
  tonightWolfChats: any[];
  wolfThoughtMap: Map<number, string>;
  thoughts: Thought[];
}) {
  const pb = view.public_board ?? {};
  const ps = view.private_state ?? {};
  const ni = ps.night_intentions ?? {};
  const seerHistory: any[] = ps.seer_history ?? [];
  const deathsLog: any[] = pb.deaths_log ?? [];

  const nightThoughts = useMemo(
    () =>
      thoughts
        .filter((t) => t.round_no === pb.round && /night_/.test(t.phase_id) && !/wolf_discuss/.test(t.phase_id))
        .slice()
        .reverse(),
    [thoughts, pb.round],
  );

  const wolfSummary = ni.wolf_target
    ? fmtSeat(view, seats, ni.wolf_target)
    : Object.keys(ni.wolf_votes ?? {}).length > 0
      ? Object.entries<string | null>(ni.wolf_votes)
          .map(([w, t]) => `${seatNo(view, seats, w)}→${t ? `${seatNo(view, seats, t)}号` : "空"}`)
          .join(" · ")
      : "商议 / 待落刀";

  const guardSummary = ni.guard_target
    ? fmtSeat(view, seats, ni.guard_target)
    : Object.keys(ps.guard_history ?? {}).length === 0
      ? "本板无守卫"
      : "待行动 / 空守";

  const seerSummary = (() => {
    const sc = ni.seer_check;
    if (!sc) {
      const last = seerHistory.find((h) => h.round === pb.round);
      if (last) return `${fmtSeat(view, seats, last.target)} · ${last.result === "werewolf" ? "查杀" : "金水"}`;
      return "待查验";
    }
    if (typeof sc === "string") return fmtSeat(view, seats, sc);
    return `${fmtSeat(view, seats, sc.target)}${sc.result ? ` · ${sc.result === "werewolf" ? "查杀" : "金水"}` : ""}`;
  })();

  const witchSummary =
    ni.witch_action === "save"
      ? `解药救 ${fmtSeat(view, seats, ni.witch_target ?? ni.wolf_target)}`
      : ni.witch_action === "poison"
        ? `毒药毒 ${fmtSeat(view, seats, ni.witch_target)}`
        : ni.witch_action === "pass"
          ? "今夜不用药"
          : (() => {
              const pots = Object.values<any>(ps.potions ?? {});
              if (!pots.length) return "本板无女巫";
              return `解${pots[0].has_antidote ? "在" : "无"} · 毒${pots[0].has_poison ? "在" : "无"}`;
            })();

  const rows = [
    { role: "werewolf", label: "狼队刀口", color: "#b5453a", value: wolfSummary },
    { role: "guard", label: "守卫守护", color: "#4a7873", value: guardSummary },
    { role: "seer", label: "预言查验", color: "#3e6a99", value: seerSummary },
    { role: "witch", label: "女巫用药", color: "#7b6ba8", value: witchSummary },
  ];

  return (
    <div className="col" style={{ gap: 14 }}>
      {/* Clean hairline key-value night ledger table */}
      <div>
        <div className="muted" style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 6 }}>
          第 {pb.round ?? 1} 夜行动总览
        </div>
        <div style={{ borderRadius: 12, border: "1px solid var(--line)", background: "var(--bg-0)", overflow: "hidden" }}>
          {rows.map((r, i) => (
            <div
              key={r.role}
              className="row between"
              style={{
                padding: "8px 12px",
                borderBottom: i === rows.length - 1 ? "none" : "1px solid var(--line)",
                fontSize: 12.5,
              }}
            >
              <span className="row" style={{ gap: 7, color: "var(--tx-1)" }}>
                <RoleGlyph role={r.role} size={14} color={r.color} />
                <span>{r.label}</span>
              </span>
              <span style={{ fontWeight: 600, color: "var(--tx-0)" }}>{r.value}</span>
            </div>
          ))}
        </div>
      </div>

      {/* Wolf Conspiracy Thread */}
      {tonightWolfChats.length > 0 && (
        <div>
          <div className="muted" style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 6 }}>
            狼频密谋记录
          </div>
          <div className="col" style={{ gap: 8 }}>
            {tonightWolfChats.map((c, idx) => {
              const s = seatMap.get(c.seat_id);
              const inner = wolfThoughtMap.get(idx);
              return (
                <div
                  key={`${c.seat_id}-${idx}`}
                  style={{
                    padding: "8px 11px",
                    borderRadius: 10,
                    background: "#fdf8f7",
                    border: "1px solid #eedad6",
                  }}
                >
                  <div className="row between" style={{ fontSize: 12, marginBottom: 3 }}>
                    <span className="row" style={{ gap: 6 }}>
                      <Avatar name={s?.display_name ?? c.seat_id} color={s?.avatar_color ?? "#b5453a"} size="sm" />
                      <b>{fmtSeat(view, seats, c.seat_id)}</b>
                    </span>
                    {c.suggest_target && (
                      <span style={{ fontSize: 11, fontWeight: 600, color: "#b5453a" }}>
                        建议刀 → {seatNo(view, seats, c.suggest_target)}号
                      </span>
                    )}
                  </div>
                  <div style={{ fontSize: 13, lineHeight: 1.6, paddingLeft: 28 }}>{c.message}</div>
                  {showOS && inner && (
                    <div
                      style={{
                        marginLeft: 28,
                        marginTop: 5,
                        padding: "4px 8px",
                        borderLeft: "2px solid var(--accent)",
                        background: "var(--bg-0)",
                        fontSize: 12,
                        color: "var(--tx-1)",
                      }}
                    >
                      <span className="serif" style={{ color: "var(--accent-deep)", marginRight: 5 }}>
                        心里
                      </span>
                      {inner}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Night Role Inner Monologues */}
      {showOS && nightThoughts.length > 0 && (
        <div>
          <div className="muted" style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 6 }}>
            今夜神狼独白
          </div>
          <div className="col" style={{ gap: 6 }}>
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
                  <div className="row" style={{ gap: 6, marginBottom: 2, fontSize: 11.5 }}>
                    <b>{fmtSeat(view, seats, t.seat_id)}</b>
                    {rm && reveal && <span style={{ color: rm.color, fontWeight: 600 }}>· {rm.zh}</span>}
                  </div>
                  <div className="dim">{t.inner_thought}</div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Cumulative Seer Check History */}
      {seerHistory.length > 0 && (
        <div>
          <div className="muted" style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 6 }}>
            预言家查验档案
          </div>
          <div className="col" style={{ gap: 5 }}>
            {seerHistory.map((h, i) => (
              <div
                key={i}
                className="row between"
                style={{ padding: "6px 10px", borderRadius: 9, background: "var(--bg-0)", border: "1px solid var(--line)", fontSize: 12 }}
              >
                <span>
                  第 {h.round} 夜 · 查验 <b>{fmtSeat(view, seats, h.target)}</b>
                </span>
                <span className={`pill ${h.result === "werewolf" ? "danger" : "live"}`} style={{ height: 19, fontSize: 10.5 }}>
                  {h.result === "werewolf" ? "查杀" : "金水"}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Deaths Log (with true cause in God view) */}
      {deathsLog.length > 0 && (
        <div>
          <div className="muted" style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 6 }}>
            出局档案
          </div>
          <div className="col" style={{ gap: 5 }}>
            {deathsLog.map((d, i) => {
              const trueCause = reveal ? ps.true_death_causes?.[d.seat_id] : undefined;
              return (
                <div
                  key={`${d.seat_id}-${i}`}
                  className="row between"
                  style={{ padding: "5px 10px", borderRadius: 9, background: "var(--bg-0)", fontSize: 12 }}
                >
                  <span>
                    第 {d.round} 轮 · <b>{fmtSeat(view, seats, d.seat_id)}</b>
                  </span>
                  <span className="muted">
                    {CAUSE_ZH[trueCause ?? d.cause] ?? d.cause}
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

/* ───────────── Tab 3: 投票票型 (Vote History Ledger) ───────────── */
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
    return emptyHint ? (
      <div className="muted" style={{ fontSize: 13, padding: "14px 2px", textAlign: "center" }}>
        {emptyHint}
      </div>
    ) : null;
  }
  return (
    <div className="col" style={{ gap: 10 }}>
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
    <div style={{ padding: "11px 13px", borderRadius: 12, background: "var(--bg-0)", border: "1px solid var(--line)" }}>
      <div className="row between wrap" style={{ gap: 6, marginBottom: 9, alignItems: "center" }}>
        <div className="row" style={{ gap: 6 }}>
          <span className="serif" style={{ fontSize: 14, fontWeight: 600 }}>
            第 {item.round} 天 · {kindZh}
          </span>
          {item.anonymous && (
            <span className="pill vio" style={{ height: 18, fontSize: 10 }}>
              迷雾匿票
            </span>
          )}
        </div>
        {item.result && item.result !== "tie" && seats.some((s) => s.seat_id === item.result) ? (
          <span className={`pill ${isSheriffKind ? "warn" : "danger"}`} style={{ height: 20, fontSize: 11 }}>
            {isSheriffKind ? `警长：${seatNo(view, seats, item.result)}号` : `放逐：${seatNo(view, seats, item.result)}号`}
          </span>
        ) : (
          <span className="pill" style={{ height: 20, fontSize: 11 }}>
            {item.result === "tie" ? "平票" : "无人出局"}
          </span>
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
                <span className="ellipsis" style={{ width: 96, fontSize: 12, fontWeight: 600 }}>
                  {fmtSeat(view, seats, target)}
                </span>
                <div className="grow">
                  <Bar
                    value={count / maxVotes}
                    height={8}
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
                          fontSize: 10,
                          padding: "1px 5px",
                          borderRadius: 999,
                          background: v === item.sheriff_seat ? "#fdf6e7" : "#ffffff",
                          border: `1px solid ${v === item.sheriff_seat ? "#d8b36a" : "var(--line)"}`,
                          color: v === item.sheriff_seat ? "#8a5a14" : "var(--tx-1)",
                        }}
                      >
                        {seatNo(view, seats, v)}
                        {v === item.sheriff_seat ? "·1.5" : ""}
                      </span>
                    ))}
                  </span>
                )}
                <span className="mono num" style={{ width: 28, textAlign: "right", fontSize: 12, fontWeight: 700 }}>
                  {formatted}
                </span>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="muted" style={{ fontSize: 12 }}>
          全员弃票
        </div>
      )}

      {!item.anonymous && abstainers.length > 0 && (
        <div className="muted" style={{ fontSize: 11, marginTop: 7 }}>
          弃票：{abstainers.map((v) => `${seatNo(view, seats, v)}号`).join("、")}
        </div>
      )}
    </div>
  );
}

/* ───────────── Seat Fog-of-War Private Dossier ───────────── */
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
      <div style={{ padding: "12px 14px", borderRadius: 12, background: "var(--bg-0)", border: "1px solid var(--line)" }}>
        <div className="row between" style={{ marginBottom: 6 }}>
          <div className="row" style={{ gap: 7 }}>
            {rm && <RoleGlyph role={role} size={16} color={rm.color} />}
            <b style={{ fontSize: 14 }}>{ps.role_name ?? rm?.zh ?? "未知身份"}</b>
            {rm && (
              <span className={`pill ${rm.tone}`} style={{ height: 19, fontSize: 10.5 }}>
                {rm.faction === "werewolf" ? "狼人阵营" : "好人阵营"}
              </span>
            )}
          </div>
          <span className="muted" style={{ fontSize: 11.5 }}>
            {ps.alive === false ? "已出局" : ps.can_vote === false ? "存活 · 无投票权" : "存活"}
          </span>
        </div>

        {role === "werewolf" && (
          <div style={{ marginTop: 6, fontSize: 12.5 }}>
            <span className="muted">狼同伴：</span>
            {teammates.length > 0 ? (
              teammates.map((tid) => (
                <span key={tid} className="pill danger" style={{ marginLeft: 5, height: 19, fontSize: 10.5 }}>
                  {fmtSeat(view, seats, tid)}
                </span>
              ))
            ) : (
              <span className="dim">独狼</span>
            )}
          </div>
        )}

        {witch && (
          <div className="row wrap" style={{ gap: 6, marginTop: 8 }}>
            <span className={`pill ${witch.has_antidote ? "live" : "muted"}`} style={{ height: 20, fontSize: 11 }}>
              解药：{witch.has_antidote ? "可用" : "已用"}
            </span>
            <span className={`pill ${witch.has_poison ? "vio" : "muted"}`} style={{ height: 20, fontSize: 11 }}>
              毒药：{witch.has_poison ? "可用" : "已用"}
            </span>
            {witch.has_antidote && pb.phase_id === "night_witch" && (
              <span className="pill danger" style={{ height: 20, fontSize: 11 }}>
                {witch.tonight_wolf_target ? `今夜刀口：${fmtSeat(view, seats, witch.tonight_wolf_target)}` : "今夜空刀"}
              </span>
            )}
          </div>
        )}

        {guard && (
          <div style={{ marginTop: 7, fontSize: 12.5 }}>
            <span className="muted">昨夜守护：</span>
            <b>{guard.last_guarded ? fmtSeat(view, seats, guard.last_guarded) : "无"}</b>
          </div>
        )}

        {hunter && (
          <div style={{ marginTop: 7, fontSize: 12.5 }}>
            <span className="muted">猎枪状态：</span>
            <b>{hunter.can_shoot ? "弹药就绪" : "当前不可开枪"}</b>
          </div>
        )}
      </div>

      {seerChecks.length > 0 && (
        <div>
          <div className="muted" style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 6 }}>
            查验手札
          </div>
          <div className="col" style={{ gap: 5 }}>
            {seerChecks.map((c, i) => (
              <div
                key={i}
                className="row between"
                style={{ padding: "6px 10px", borderRadius: 9, background: "var(--bg-0)", border: "1px solid var(--line)", fontSize: 12 }}
              >
                <span>
                  第 {c.round} 夜 · <b>{fmtSeat(view, seats, c.target)}</b>
                </span>
                <span className={`pill ${c.result === "werewolf" ? "danger" : "live"}`} style={{ height: 19, fontSize: 10.5 }}>
                  {c.result === "werewolf" ? "查杀" : "金水"}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {wolfChat.length > 0 && (
        <div>
          <div className="muted" style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 6 }}>
            狼频密谋记录
          </div>
          <div className="col" style={{ gap: 7 }}>
            {wolfChat.map((c, i) => {
              const s = seatMap.get(c.seat_id);
              return (
                <div key={i} className="row" style={{ gap: 8, alignItems: "flex-start", fontSize: 12.5 }}>
                  <Avatar name={s?.display_name ?? c.seat_id} color={s?.avatar_color ?? "#b5453a"} size="sm" />
                  <div style={{ flex: 1 }}>
                    <div className="row" style={{ gap: 6, fontSize: 11.5 }}>
                      <b>{fmtSeat(view, seats, c.seat_id)}</b>
                      <span className="muted">第{c.round}夜</span>
                    </div>
                    <div style={{ marginTop: 2 }}>{c.message}</div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {(pb.deaths_log?.length ?? 0) > 0 && (
        <div>
          <div className="muted" style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 6 }}>
            出局名录
          </div>
          <div className="row wrap" style={{ gap: 5 }}>
            {(pb.deaths_log ?? []).map((d: any, i: number) => (
              <span key={i} className="pill muted" style={{ height: 21, fontSize: 11 }}>
                第{d.round}轮 · {seatNo(view, seats, d.seat_id)}号 · {CAUSE_ZH[d.cause] ?? d.cause}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/* ───────────── Tab 4 (Post-Game): After-Party Banter Grid ───────────── */
function AfterPartyGrid({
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
    <Cascade style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 10 }}>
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
                background: win ? "#fdf8f4" : "var(--bg-0)",
              }}
            >
              <div className="row" style={{ gap: 6, marginBottom: 7 }}>
                <Avatar name={s.display_name} color={s.avatar_color} size="sm" dead={dead} />
                <span className="mono" style={{ fontSize: 11, fontWeight: 700 }}>
                  {seatNo(view, seats, s.seat_id)}号
                </span>
                <b className="ellipsis" style={{ fontSize: 12.5 }}>
                  {s.display_name}
                </b>
                {r && (
                  <span style={{ fontSize: 11, fontWeight: 600, color: r.color }}>
                    {r.zh}
                  </span>
                )}
                <span className="grow" />
                {speaking === s.seat_id && <SpeakingWave color={s.avatar_color} />}
                {win && <span style={{ fontSize: 11, color: "var(--accent-deep)", fontWeight: 700 }}>胜</span>}
              </div>
              {c ? (
                <div style={{ fontSize: 13, lineHeight: 1.62, color: "var(--tx-0)" }}>「{c.comment}」</div>
              ) : planned ? (
                <div style={{ fontSize: 12.5, lineHeight: 1.58, color: "var(--tx-2)" }}>{planned}</div>
              ) : prog && hasDraft(prog) ? (
                <LiveDraft seat={s} progress={prog} compact label="正在写感言" />
              ) : writing && busy ? (
                <div className="muted row" style={{ gap: 6, fontSize: 12 }}>
                  <i className="dot pulse" style={{ color: "var(--accent)" }} />
                  正在复盘构思…
                </div>
              ) : (
                <div className="muted" style={{ fontSize: 12 }}>
                  {writing ? "等待发言" : "未留感言"}
                </div>
              )}
            </div>
          </CascadeItem>
        );
      })}
    </Cascade>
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
        padding: "4px 10px",
        fontSize: 11.5,
        fontWeight: active ? 600 : 500,
        cursor: "pointer",
        background: active ? "var(--ink)" : "transparent",
        color: active ? "var(--on-ink)" : "var(--tx-1)",
        transition: "background-color 0.15s ease, color 0.15s ease",
        whiteSpace: "nowrap",
      }}
    >
      {children}
    </button>
  );
}
