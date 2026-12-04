import { motion } from "motion/react";
import type { ViewProjection } from "../../shell/api/types";
import type { StagePlugin } from "../../shell/stage/registry";
import { ImpostorComposer } from "./Composer";
import { GAME_ID, LABELS, ROLE, eventCue, eventStyle, isDead, seatMeta, seatRole } from "./labels";
import { H, ROOMS, ShipOutline, W } from "./ShipMap";
import { ImpostorStage } from "./Stage";

const DEMO = ["#D97757", "#6A9BCC", "#788C5D", "#C9A04E", "#8E7CC3", "#C46A7E"];
const DEMO_ROOMS = ["cafeteria", "cafeteria", "storage", "medbay", "electrical", "navigation"];

function Emblem({ size = 240 }: { size?: number }) {
  return (
    <svg width={size} height={(size * H) / W} viewBox={`0 0 ${W} ${H}`} style={{ opacity: 0.95 }}>
      <ShipOutline />
      {DEMO_ROOMS.map((r, i) => {
        const room = ROOMS[r];
        const k = DEMO_ROOMS.slice(0, i).filter((x) => x === r).length;
        return (
          <motion.circle
            key={i}
            r="15"
            fill={DEMO[i]}
            initial={{ cx: ROOMS.cafeteria.x, cy: ROOMS.cafeteria.y }}
            animate={{ cx: room.x - 18 + k * 36, cy: room.y + 14 }}
            transition={{ type: "spring", stiffness: 40, damping: 9, delay: 0.3 + i * 0.12 }}
          />
        );
      })}
    </svg>
  );
}

function tags(view: ViewProjection | null, sid: string, viewer: string) {
  const out: { label: string; tone: "danger" | "warn" | "info" | "live" | "vio" | "muted" }[] = [];
  const role = seatRole(view, sid);
  const dead = isDead(view, sid);
  const showRole = viewer === "god" || viewer === sid || dead || !!view?.public_board?.final_roles;
  if (role && showRole && ROLE[role]) out.push({ label: ROLE[role].zh, tone: ROLE[role].tone });
  if (dead) out.push({ label: "出局", tone: "muted" });
  return out;
}

export const spaceImpostorStage: StagePlugin = {
  gameId: GAME_ID,
  Stage: ImpostorStage,
  Composer: ImpostorComposer,
  seatTags: tags,
  seatMeta,
  // meetings pair each speech with its inner thought on the board itself
  muteDanmaku: (view) => (!!view?.public_board?.meeting_public && /meeting|last_words/.test(view?.phase_id ?? "")) || view?.phase_id === "post_game_chat",
  seatFaction: (view, sid) => view?.private_state?.all_seats?.[sid]?.faction ?? view?.public_board?.final_roles?.[sid]?.faction,
  seatOut: (view, sid) => isDead(view, sid),
  eventStyle,
  eventCue,
  // live-show defaults: blackout freezes personal tasks (no 3-round task rush) + after-party chat
  setupDefaults: { blackout_blocks_tasks: true, enable_post_game_chat: true },
  labels: LABELS,
  tagline: "7 房间飞船跑图 · 管道 · 监控红灯 · 关灯与熔毁。谁在撒谎，上帝都看得见。",
  Emblem,
};
