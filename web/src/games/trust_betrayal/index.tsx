import { motion } from "motion/react";
import type { StagePlugin } from "../../shell/stage/registry";
import { TrustBetrayalComposer } from "./Composer";
import { GAME_ID, LABELS, TB_BOT_ARCHETYPES, TB_COLORS, eventCue, eventStyle, seatMeta, seatTags } from "./labels";
import { TrustBetrayalStage } from "./Stage";

const EMBLEM_W = 360;
const EMBLEM_H = 246;

/** Animated Editorial Balance Scale Emblem for Lobby Card & Setup Hero (flat hairline SVG). */
function BalanceScaleEmblem({ size = 240 }: { size?: number }) {
  const cx = EMBLEM_W / 2;
  return (
    <svg
      width={size}
      height={(size * EMBLEM_H) / EMBLEM_W}
      viewBox={`0 0 ${EMBLEM_W} ${EMBLEM_H}`}
      fill="none"
      aria-hidden="true"
      style={{ opacity: 0.96 }}
    >
      {/* Warm Editorial Arch Frame */}
      <rect
        x="18"
        y="16"
        width={EMBLEM_W - 36}
        height={EMBLEM_H - 32}
        rx="24"
        fill="#FAF9F5"
        stroke="#E8E6DC"
        strokeWidth="1.6"
      />
      <rect
        x="28"
        y="26"
        width={EMBLEM_W - 56}
        height={EMBLEM_H - 52}
        rx="16"
        fill="none"
        stroke="#E8E6DC"
        strokeWidth="1"
        strokeDasharray="4 4"
      />

      {/* Horizontal Dashed Survival Threshold Reference */}
      <line
        x1="48"
        y1="112"
        x2={EMBLEM_W - 48}
        y2="112"
        stroke={TB_COLORS.amber}
        strokeWidth="1.2"
        strokeDasharray="5 4"
        opacity="0.55"
      />

      {/* Central Fulcrum Base & Pillar */}
      <path d="M126 202H234" stroke="#141413" strokeWidth="2.2" strokeLinecap="round" />
      <path d="M144 202L156 188H204L216 202" fill="#F0EEE6" stroke="#141413" strokeWidth="1.6" strokeLinejoin="round" />
      <path d={`M${cx} 54V188`} stroke="#141413" strokeWidth="2" strokeLinecap="round" />

      {/* Top Amber ×2 Finial Medallion */}
      <circle cx={cx} cy="46" r="11" fill={TB_COLORS.amberBg} stroke={TB_COLORS.amber} strokeWidth="1.5" />
      <circle cx={cx} cy="46" r="7" fill="none" stroke={TB_COLORS.amber} strokeWidth="1" strokeDasharray="2.4 2" />
      <path d="M177 43L183 49M183 43L177 49" stroke={TB_COLORS.amber} strokeWidth="1.5" strokeLinecap="round" />

      {/* Gently Rocking Crossbeam & Counter-Leveled Pans */}
      <motion.g
        style={{ transformOrigin: `${cx}px 74px` }}
        initial={{ rotate: -6 }}
        animate={{ rotate: [-5, 5, -5] }}
        transition={{ duration: 6.4, ease: "easeInOut", repeat: Infinity }}
      >
        <path d="M74 74H286" stroke="#141413" strokeWidth="2.4" strokeLinecap="round" />
        <circle cx={cx} cy="74" r="5" fill="#141413" />
        <circle cx={cx} cy="74" r="2" fill="#FAF9F5" />
        <circle cx="86" cy="74" r="3.5" fill="#FFFFFF" stroke="#141413" strokeWidth="1.6" />
        <circle cx="274" cy="74" r="3.5" fill="#FFFFFF" stroke="#141413" strokeWidth="1.6" />

        {/* Left Pan: Trust (Sage Green #4E7A51) */}
        <motion.g
          style={{ transformOrigin: "86px 74px" }}
          initial={{ rotate: 6 }}
          animate={{ rotate: [5, -5, 5] }}
          transition={{ duration: 6.4, ease: "easeInOut", repeat: Infinity }}
        >
          <path d="M86 78L60 138M86 78L112 138" stroke="#6B6A64" strokeWidth="1.3" />
          <path
            d="M52 138H120C116 151 103 158 86 158C69 158 56 151 52 138Z"
            fill={TB_COLORS.trustBg}
            stroke={TB_COLORS.trust}
            strokeWidth="1.8"
            strokeLinejoin="round"
          />
          {/* Geometric Trust Shield sitting on left pan */}
          <path
            d="M86 105L101 111.5V123C101 131.5 94.5 136.8 86 139.2C77.5 136.8 71 131.5 71 123V111.5L86 105Z"
            fill="#FFFFFF"
            stroke={TB_COLORS.trust}
            strokeWidth="1.8"
            strokeLinejoin="round"
          />
          <path
            d="M79.8 122.4L84.2 126.8L92.8 117.6"
            stroke={TB_COLORS.trust}
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </motion.g>

        {/* Right Pan: Betray (Muted Crimson #B5453A) */}
        <motion.g
          style={{ transformOrigin: "274px 74px" }}
          initial={{ rotate: 6 }}
          animate={{ rotate: [5, -5, 5] }}
          transition={{ duration: 6.4, ease: "easeInOut", repeat: Infinity }}
        >
          <path d="M274 78L248 138M274 78L300 138" stroke="#6B6A64" strokeWidth="1.3" />
          <path
            d="M240 138H308C304 151 291 158 274 158C257 158 244 151 240 138Z"
            fill={TB_COLORS.betrayBg}
            stroke={TB_COLORS.betray}
            strokeWidth="1.8"
            strokeLinejoin="round"
          />
          {/* Geometric Split-Diamond Betray Emblem sitting on right pan */}
          <path
            d="M271 106L258 122.5L271 139"
            fill="#FFFFFF"
            stroke={TB_COLORS.betray}
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path
            d="M277 106L290 122.5L277 139"
            fill="#FFFFFF"
            stroke={TB_COLORS.betray}
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <path
            d="M281 109.5L267 135.5"
            stroke={TB_COLORS.betray}
            strokeWidth="2"
            strokeLinecap="round"
          />
        </motion.g>
      </motion.g>
    </svg>
  );
}

export const trustBetrayalStage: StagePlugin = {
  gameId: GAME_ID,
  Stage: TrustBetrayalStage,
  Composer: TrustBetrayalComposer,
  seatTags,
  seatMeta,
  muteDanmaku: (view) => Boolean(view?.phase_id),
  eventStyle,
  eventCue,
  setupDefaults: { enable_post_game_chat: true, enable_negotiation: true },
  botArchetypes: TB_BOT_ARCHETYPES,
  labels: LABELS,
  accent: TB_COLORS.clay,
  tagline: "先谈判再暗牌 · 互信 +10 · 背叛 +20/-10 · 及格线破死局。嘴上表忠心，心里磨刀子。",
  Emblem: BalanceScaleEmblem,
};
