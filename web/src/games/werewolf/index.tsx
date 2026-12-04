import { motion } from "motion/react";
import type { StagePlugin } from "../../shell/stage/registry";
import { WerewolfComposer } from "./Composer";
import { GAME_ID, LABELS, eventCue, eventStyle, isDead, seatMeta, seatTags } from "./labels";
import { WerewolfStage } from "./Stage";
import { CouncilOutline, TABLE_H, TABLE_W } from "./VillageTable";

const DEMO_COLORS = ["#B5453A", "#3E6A99", "#7B6BA8", "#5E7A3E", "#B7791F", "#4A7873", "#D97757", "#8C6D53", "#6B6A64"];

function Emblem({ size = 240 }: { size?: number }) {
  const cx = TABLE_W / 2;
  const cy = TABLE_H / 2;
  return (
    <svg width={size} height={(size * TABLE_H) / TABLE_W} viewBox={`0 0 ${TABLE_W} ${TABLE_H}`} style={{ opacity: 0.96 }}>
      <CouncilOutline isNight={false} />
      {/* Center crescent-and-sun seal */}
      <path
        d={`M ${cx + 4} ${cy - 14} A 14 14 0 1 0 ${cx + 15} ${cy + 5} A 11 11 0 1 1 ${cx + 4} ${cy - 14} Z`}
        fill="none"
        stroke="#d97757"
        strokeWidth="2.2"
        strokeLinejoin="round"
      />
      {/* 9 animated council seats */}
      {DEMO_COLORS.map((c, i) => {
        const angle = -Math.PI / 2 + (i * 2 * Math.PI) / DEMO_COLORS.length;
        const tx = cx + Math.cos(angle) * 282;
        const ty = cy + Math.sin(angle) * 212;
        return (
          <motion.circle
            key={i}
            r="18"
            fill={c}
            stroke="#ffffff"
            strokeWidth="2.5"
            initial={{ cx, cy, opacity: 0 }}
            animate={{ cx: tx, cy: ty, opacity: 0.92 }}
            transition={{ type: "spring", stiffness: 52, damping: 11, delay: 0.12 + i * 0.06 }}
          />
        );
      })}
    </svg>
  );
}

export const werewolfStage: StagePlugin = {
  gameId: GAME_ID,
  Stage: WerewolfStage,
  Composer: WerewolfComposer,
  seatTags,
  seatMeta,
  seatFaction: (view, sid) =>
    view?.private_state?.all_seats?.[sid]?.faction ??
    view?.public_board?.final_roles?.[sid]?.faction ??
    (view?.viewer === sid ? view?.private_state?.faction : undefined),
  seatOut: (view, sid) => isDead(view, sid),
  // Pause floating danmaku when speeches / wolf conspiracy / tea party already show thoughts inline
  muteDanmaku: (view) => /speech|discuss|last_words|post_game_chat/.test(view?.phase_id ?? ""),
  eventStyle,
  eventCue,
  setupDefaults: { enable_post_game_chat: true },
  labels: LABELS,
  accent: "#b5453a",
  tagline: "6–12 人暗夜圆桌 · 预女猎守白与警长竞选 · 狼频密谋与心口不一全透视。",
  Emblem,
};
