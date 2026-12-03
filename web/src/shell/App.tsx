import { AnimatePresence, LayoutGroup, MotionConfig, motion } from "motion/react";
import { GameSetup } from "./pages/GameSetup";
import { Lobby } from "./pages/Lobby";
import { MatchRoom } from "./pages/MatchRoom";
import { SeatRoom } from "./pages/SeatRoom";
import { useRoute } from "./router";
import { ToastHost } from "./ui/kit";
import { spring } from "./ui/motion";

export function App() {
  const r = useRoute();
  const lobbyLayer = r.name === "lobby" || r.name === "setup";
  const overlay = r.name === "setup";

  return (
    <MotionConfig reducedMotion="user">
      <ToastHost>
        <div className="tz-backdrop" />
        <LayoutGroup>
          <AnimatePresence mode="popLayout" initial={false}>
            {lobbyLayer ? (
              <motion.div
                key="lobby-layer"
                style={{ position: "fixed", inset: 0, transformOrigin: "50% 20%" }}
                initial={{ opacity: 0, scale: 0.98 }}
                // background recedes continuously while the card grows into the detail page
                animate={{ opacity: 1, scale: overlay ? 0.93 : 1, filter: overlay ? "brightness(0.9) saturate(0.8) blur(4px)" : "brightness(1) saturate(1) blur(0px)" }}
                exit={{ opacity: 0, scale: 0.98 }}
                transition={spring.page}
              >
                <Lobby hiddenGameId={overlay ? r.gameId : null} />
              </motion.div>
            ) : (
              <motion.div
                key={r.name === "match" ? `m-${r.matchId}` : r.name === "seat" ? `s-${r.matchId}-${r.seatId}` : "x"}
                style={{ position: "fixed", inset: 0 }}
                initial={{ opacity: 0, scale: 1.02 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.98 }}
                transition={spring.page}
              >
                {r.name === "match" && <MatchRoom matchId={r.matchId} />}
                {r.name === "seat" && <SeatRoom matchId={r.matchId} seatId={r.seatId} token={r.token} />}
              </motion.div>
            )}
          </AnimatePresence>
          <AnimatePresence>{overlay && <GameSetup key={r.gameId} gameId={r.gameId} />}</AnimatePresence>
        </LayoutGroup>
      </ToastHost>
    </MotionConfig>
  );
}
