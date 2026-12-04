# TableZero Frontend UX & Immersion Upgrade Spec (For Claude Code)

> **Context**: Real 4-giant live playtest (`Claude Opus` CLI + `Gemini` CLI + `GPT` API + `Grok` API) succeeded end-to-end with **0 errors / 0 invalid retries**, but surfaced 5 major spectator UX pain points:
> 1. **Instantaneous "teleport" resolution**: Simultaneous `action_phase` resolves whispers, ambush kills, movements, tasks, sabotage, and meeting transitions in 1ms—tokens jump all at once (or `inMeeting` immediately shrinks the map before the user sees who moved/died).
> 2. **Anonymous single-letter tokens & `Nova/Orbit` placeholder names**: `GameSetup` defaults to `Nova / Orbit / Pulse / Quasar` and `ShipMap` only renders `display_name.charAt(0)`—viewers have to mentally translate letters back to `Claude / Gemini / GPT / Grok`.
> 3. **Dead-silent waiting during slow reasoning**: When a model reasons for 30–120s, the UI sits completely still until the full block pops in at once.
> 4. **Zero audio feedback**: Completely silent UI feels like reading a server log instead of watching a live social deduction show.
> 5. **Abrupt ending**: Victory cuts off immediately with no post-game unmasking / banter showcase.

> **Hard Architecture Constraint**: Keep `web/src/shell/` **100% free of game-specific (`space_impostor`) identifiers** (`tests/test_core_engine.py::test_core_and_web_shell_zero_game_coupling` enforces this!). Put game-specific choreography/UI inside `web/src/games/space_impostor/`, and generic shell features inside `web/src/shell/`.
> **Build Command**: `web/` uses **`npm`** (`cd web && npm run build`), NOT `pnpm`.

---

## Backend Capabilities Already Ready (Implemented & Tested)

1. **Live Streaming Draft & Reasoning Preview (`seat.thinking_progress` WS frame, God-only)**
   `frame.payload` on `seat.thinking_progress` now includes two new optional fields emitted every ~350ms by `api_hosted.py`:
   ```ts
   interface ThinkingProgressPayload {
     seat_id: string;
     turn_token?: string | null;
     stage: "idle" | "waiting_ttft" | "reasoning" | "generating";
     elapsed_sec: number;
     stream_chars: number;
     estimated_tps: number | null;
     preview_text?: string | null;       // e.g. "[发言草稿] 铁锁 Grok 自刀自报…" or "[内心OS] 先去货舱…"
     reasoning_preview?: string | null;  // latest ~220 chars of CoT reasoning while stage === "reasoning"
   }
   ```

2. **New `space_impostor` Balance & Finale Config Options (`config_schema`)**
   - `blackout_blocks_tasks: boolean` — freezes personal `do_task` during `lights_out` until `electrical` is fixed (prevents 3-round crew task rush).
   - `enable_post_game_chat: boolean` — enables a 1-round simultaneous **`post_game_chat` ("赛后全员摊牌茶话会")** phase after victory is decided!
     - Transitions to `phase_id === "post_game_chat"` with `game.after_party_started` event;
     - Reveals `public_board.final_roles` and `public_board.outcome` to ALL seats (including assassinated & ejected seats);
     - Each seat submits `action_type: "post_game_chat"`, `payload: { comment: string }`;
     - Emits `game.post_game_comment` events (`payload: { seat_id, name, role, role_name, faction, alive_at_end, comment }`) and populates `public_board.post_game_comments` on `game_over`.

3. **Existing Last-Round Trails in `ImpostorGodPrivateState` (`view.private_state`)**
   - `move_trails_last_round`: `{ seat_id, from_room, to_room, mode: "walk" | "vent" }[]`
   - `vent_events_last_round`: `{ seat_id, from_room, to_room, vent_net }[]`
   - `all_whispers_last_round`: `{ room, from_seat_id, text }[]`
   - `all_impostor_chats_last_round`: `{ from_seat_id, text }[]`

---

## Required Frontend Changes (5 Modules)

### Module 1: Turn Director / Multi-Beat Playback Sequencer (`web/src/games/space_impostor/`)
Eliminate the jarring 1ms simultaneous teleportation when an `action_phase` batch resolves during live viewing:

1. **Buffer `view` transition during live `action_phase` resolution** (only when watching live, NOT when scrubbing the historical replay timeline):
   When `action_round` increments OR `action_phase` transitions into `meeting_*` / `post_game_chat` / `game_over`, hold a short **3.5s–5.0s choreographed sequence** (`1x` / `2x` / `跳过演出` control pill in top bar or map corner) instead of immediately snapping to the meeting layout:
   - **Beat 1 (~0.9s) · Pre-move Whispers & Ambush**: Keep tokens at their *previous* rooms; pop speech bubbles above tokens for `game.whisper`, and if `game.player_killed` / `game.sheriff_shot` happened in this batch, flash crimson pulse in that room + subtle shake + floating banner **`🔪 [Killer] 在 [Room] 伏击击杀了 [Victim]！`** before anyone else moves.
   - **Beat 2 (~1.4s) · Smooth Corridor / Vent Glide + Trail Arrows**: Draw temporary directional path lines (`move_trails_last_round` / `game.player_moved` events) and smoothly animate tokens gliding from `from_room` to `to_room` (purple arc for `vent`, corridor line for `walk`), keeping a faint fading trail for 1.5s so viewers clearly see *who went from where to where*.
   - **Beat 3 (~0.9s) · Room Actions & Sabotage**: Pop floating badges (`🔧 任务 +1`, `💡 电力修复`, `🎭 假任务`) above acting tokens; if `game.sabotage_triggered` occurred, animate the blackout dimming or reactor alarm ring.
   - **Beat 4 (~0.9s, if entering meeting)** · **Alarm Curtain**: Show a crisp **`🚨 [Caller] 发现遗体 / 拉响紧急会议`** overlay banner on the ship map for ~0.9s *before* switching `inMeeting` to the split MeetingPanel view!

---

### Module 2: Model True-Name Presets & Map Name Badges (`GameSetup.tsx` + `ShipMap.tsx`)
Stop hiding famous models behind `Nova / Orbit / Pulse / Quasar` and 1-letter circles:

1. **Quick Brand Preset Chips per Seat in `web/src/shell/pages/GameSetup.tsx`**:
   - Add one-click brand preset chips on each seat card (purely shell-generic AI brand metadata in `constants.ts`):
     - **`Claude`** (`adapter_type: "cli"`, `display_name: "Claude"`, `model_label: "Claude Code"`, color `#D97757`)
     - **`Gemini`** (`adapter_type: "cli"`, `display_name: "Gemini"`, `model_label: "Gemini (Antigravity)"`, color `#4A80D4`)
     - **`Codex`** (`adapter_type: "cli"`, `display_name: "Codex"`, `model_label: "Codex CLI"`, color `#2E8B6E`)
     - **`GPT`** (`adapter_type: "api_hosted"`, `provider: "openai_compatible"`, `display_name: "GPT"`, color `#10A37F`)
     - **`Grok`** (`adapter_type: "api_hosted"`, `provider: "openai_compatible"`, `base_url: "https://api.x.ai/v1"`, `display_name: "Grok"`, color `#2C2B29`)
     - **`DeepSeek`** (`adapter_type: "api_hosted"`, `provider: "openai_compatible"`, `base_url: "https://api.deepseek.com/v1"`, `display_name: "DeepSeek"`, color `#4D6BFE`)
     - **`Qwen`** (`adapter_type: "api_hosted"`, `provider: "openai_compatible"`, `display_name: "Qwen"`, color `#6E56CF`)
   - **Auto-sync `display_name` from `model` / `model_label`**: If `display_name` is still one of the default placeholder `SEAT_NAMES` (`Nova`, `Orbit`, etc.) and the user types a `model` or `model_label` (e.g. `grok-4.6`, `gpt-6-luna`, `claude-opus-5.5`), automatically derive a clean short `display_name` (`Grok`, `GPT`, `Claude`, etc. — deduplicating as `Grok 2` if needed).
   - **Recommended Live Defaults in `GameSetup.tsx`**:
     - Keep 6 seats (`tactical_6p_1imp`) selected by default, and initialize `overrides` with `{ blackout_blocks_tasks: true, enable_post_game_chat: true }` when those properties exist in `manifest.config_schema.properties` (check dynamically via `manifest.config_schema.properties`, keeping `GameSetup.tsx` 100% game-agnostic!).

2. **Readable Name Pills on `ShipMap.tsx` Tokens**:
   - Under every token circle in `ShipMap.tsx` (lines 373–391), render a compact rounded name pill (e.g. max 7–8 chars `Claude`, `Gemini`, `Grok`) with high-contrast background (`rgba(255,255,255,0.92)` border `#ddd9cc`, dark ink `#141413`) so viewers never have to guess who `O` or `Q` is! Adjust slot spacing slightly inside each room so tokens + name pills don't overlap.

---

### Module 3: Live Streaming Draft Preview & Thinking Timer (`matchFeed.ts` + `SeatRail.tsx` + `Feeds.tsx` / `Stage.tsx`)
Turn dead waiting time into live theater:

1. In `web/src/shell/api/matchFeed.ts`: store `preview_text?: string | null` and `reasoning_preview?: string | null` inside `state.progress[seat_id]` (and clear that seat's `progress[seat_id]` when `seat.presence` transitions out of `"thinking"` or when `turn.opened` / `event.appended` settles the seat).
2. In `SeatRail.tsx`: when `presence.state === "thinking"`, display a live ticking elapsed counter (e.g. `思考中 · 14s`, plus `tps` if available).
3. In `Feeds.tsx` (God `内心 OS` stream) & `Stage.tsx` (`MeetingPanel` current speaker card):
   - When a seat is currently `thinking` and `progress[sid]?.preview_text` or `progress[sid]?.reasoning_preview` is non-empty, render a live **streaming draft card** with a subtle pulsing cursor (`▍`) showing `preview_text` (or collapsed/dimmed `reasoning_preview` if still in `"reasoning"` stage before JSON starts)!

---

### Module 4: Procedural Web Audio SFX + Pluggable Speech Queue (`web/src/shell/ui/audio.ts` + Top Bar)
Zero external MP3 assets needed—use clean Web Audio API synthesis + ordered speech queue:

1. **Top-Bar Controls (`MatchRoom.tsx`)**:
   - Add two compact toggles persisted in `localStorage`:
     - **`音效`** (Procedural Web Audio SFX, default **ON**; auto-unlock `AudioContext` on first user click).
     - **`配音`** (Speech playback queue, default **OFF** or **ON**—uses browser `window.speechSynthesis` selecting natural `zh-CN` voices with distinct pitch/rate per `seat_id` for now, structured cleanly behind a `speakLine({ seatId, text, kind })` adapter so a remote GPU TTS endpoint `/api/v1/tts` can replace it in 5 lines later!).
2. **6 Crisp Procedural Sound Effects** (triggered on live `event.appended`, never spam on initial `snapshot.full` or timeline scrub):
   - Soft wooden/footstep tick on movement beat;
   - Low power-down thrum on `lights_out` / rising klaxon pulse on `reactor_meltdown`;
   - Sharp metallic slash + low thud on `kill` / `sheriff_shoot`;
   - Crisp emergency chime / siren on `meeting_started` (`report_body` / `call_meeting`);
   - Subtle paper/stamp click on speech / vote tally;
   - Airlock whoosh on ejection + celebratory chord on `game_over`.
3. **Ordered Speech Queue (When `配音` is ON)**:
   - Queue `game.meeting_speech`, `game.last_words_speech`, and `game.post_game_comment` lines sequentially (never talk over each other), highlighting the currently speaking seat with a subtle audio wave indicator.

---

### Module 5: Post-Game After-Party Showcase & Human Composer (`Stage.tsx` + `Composer.tsx`)
Support the new `post_game_chat` ("赛后全员摊牌茶话会") phase in `web/src/games/space_impostor/`:

1. **`Stage.tsx`**:
   - When `phase === "post_game_chat"` OR `(pb.post_game_comments && pb.post_game_comments.length > 0)` on `game_over`:
     - Show `FinalStrip` (all revealed roles + winner banner) AND render a dedicated **「赛后摊牌茶话会 · 全员复盘吐槽」** card grid/list displaying each seat's avatar, true role badge, `存活 / 阵亡` tag, and their `comment` (`game.post_game_comment` / `pb.post_game_comments`), plus thinking indicators for seats still writing their post-game comment during `post_game_chat`!
2. **`Composer.tsx` (Human Web Seat)**:
   - Handle `action_type === "post_game_chat"` (single text input `comment` ≤ 180 chars + submit button `"发送赛后感言"`), so if the user plays as a human seat they can drop their own post-game banter too!

---

## Verification Checklist Before Finishing
1. Run `cd web && npm run build` — verify **0 TypeScript / Vite errors**.
2. Verify `web/src/shell/` contains **zero** references to `space_impostor`, `impostor`, `cafeteria`, `medbay`, `jester`, `sheriff`, `post_game_chat`, etc. (run `pytest tests/test_core_engine.py -k zero_game_coupling`).
3. Check layout at both `1920×1080` and `1440×900` so nothing overflows or clips the 7-room ship map.
