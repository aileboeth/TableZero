"""Minimal runnable GamePlugin skeleton demonstrating 0-core-change onboarding.

Example game: 《骗子酒馆》(Liar's Bar) minimal rule skeleton.
Copy this folder to `server/games/<your_game_id>/`, rename this file to `plugin.py`,
and PluginRegistry will auto-discover `PLUGIN` with zero changes to `server/core/`.
"""

from __future__ import annotations

import copy
from typing import Any

from server.core.errors import ErrorCode, GodInterventionRejectedError
from server.core.models import (
    ActionInput,
    ActionSpec,
    DomainEventDraft,
    GameOutcome,
    GodCardSpec,
    GodCardTiming,
    PendingVisibility,
    PhaseTransition,
    TurnMode,
    TurnPolicy,
    ValidationResult,
    ViewProjection,
    VisibilityScope,
)
from server.core.plugin_api import GameManifest, StepContext, StepResult

CARD_TYPES: tuple[str, ...] = ("A", "K", "Q")


class LiarsBarSkeletonPlugin:
    """Example GamePlugin skeleton (copy & rename file to `plugin.py` to activate)."""

    def __init__(self) -> None:
        self._manifest = GameManifest(
            game_id="liars_bar_template",
            name="骗子酒馆（插件脚手架示例）",
            version="0.1.0",
            description="示范如何使用 SYSTEM_AUTO + SEQUENTIAL + 私有手牌隔离零核心改动接入一款新游戏。",
            min_players=2,
            max_players=4,
            tags=["卡牌", "吹牛", "模板示例"],
            factions=[{"id": "player", "label": "酒馆赌徒"}],
            presets=[
                {
                    "id": "standard_4p",
                    "name": "4人标准左轮局",
                    "recommended_players": 4,
                    "config": {"hand_size": 5, "revolver_chambers": 6},
                }
            ],
            config_schema={
                "type": "object",
                "properties": {
                    "hand_size": {"type": "integer", "minimum": 3, "maximum": 6, "default": 5},
                    "revolver_chambers": {"type": "integer", "minimum": 4, "maximum": 6, "default": 6},
                },
            },
            god_cards=[
                GodCardSpec(
                    card_id="peek_table_cards",
                    name="酒保掀开一张底牌",
                    description="随机公开桌面上刚打出的一张扣牌真伪，制造全场轰动。",
                    allowed_phases=["play_turn"],
                    default_timing=GodCardTiming.IMMEDIATE,
                    params_schema={"type": "object", "properties": {}},
                )
            ],
            ui_bundle_id="liars_bar_template",
            supports_mental_model=True,
            mental_model_schema={
                "type": "object",
                "properties": {
                    "bluff_prob": {
                        "type": "number",
                        "minimum": 0,
                        "maximum": 100,
                        "description": "你猜测上家本次出牌撒谎的概率(0~100)。",
                    }
                },
            },
        )

    @property
    def manifest(self) -> GameManifest:
        return self._manifest

    def validate_config(self, config: dict[str, Any], seat_count: int) -> dict[str, Any]:
        if seat_count < 2 or seat_count > 4:
            raise ValueError(f"liars_bar_template supports 2..4 players, got {seat_count}.")
        return {
            "hand_size": int(config.get("hand_size", 5)),
            "revolver_chambers": int(config.get("revolver_chambers", 6)),
        }

    def render_rules_prompt(
        self,
        config: dict[str, Any],
        seat_briefs: list[dict[str, Any]] | None = None,
    ) -> str:
        return (
            "你是《骗子酒馆》参赛玩家。每手公布一张目标牌(A/K/Q)，"
            "轮到你时可选择打出 1~3 张暗牌并宣称全为目标牌(play_cards)，"
            "或质疑上家撒谎(call_liar)。质疑成立上家扣动左轮扳机，否则质疑者扣动扳机。"
        )

    def render_private_brief(self, state: dict[str, Any], seat_id: str) -> str:
        s = state["seats"][seat_id]
        return f"你是酒馆赌徒 {s['name']}({seat_id})，存活到最后即可获胜。"

    def init_state(
        self,
        seats: list[dict[str, Any]],
        config: dict[str, Any],
        ctx: StepContext,
    ) -> StepResult:
        cfg = self.validate_config(config, len(seats))
        seat_order = [str(s["seat_id"]) for s in seats]
        seat_states: dict[str, dict[str, Any]] = {}
        for s in seats:
            sid = str(s["seat_id"])
            seat_states[sid] = {
                "seat_id": sid,
                "name": str(s.get("display_name") or s.get("name") or sid),
                "alive": True,
                "hand": [],
                "bullet_slot": ctx.rng.randint(1, cfg["revolver_chambers"]),
                "triggers_pulled": 0,
            }
        state: dict[str, Any] = {
            "config": cfg,
            "seat_order": seat_order,
            "seats": seat_states,
            "round_no": 0,
            "phase_id": "deal_hand",
            "phase_label": "发牌定目标",
            "target_card": "A",
            "current_turn_seat": seat_order[0],
            "last_play": None,  # {"seat_id": str, "cards": list[str]}
            "outcome": None,
        }
        return StepResult(
            state=state,
            events=[
                DomainEventDraft(
                    event_type="game.match_initialized",
                    visibility=VisibilityScope(scope="public"),
                    summary_text="《骗子酒馆》开桌！准备发牌。",
                )
            ],
            next_phase=PhaseTransition(round_no=0, phase_id="deal_hand", phase_label="发牌定目标"),
        )

    def get_turn_policy(self, state: dict[str, Any]) -> TurnPolicy:
        phase = state["phase_id"]
        if phase == "play_turn":
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=[state["current_turn_seat"]],
                pending_visibility=PendingVisibility.PUBLIC,
            )
        return TurnPolicy(
            mode=TurnMode.SYSTEM_AUTO,
            expected_seats=[],
            pending_visibility=PendingVisibility.PUBLIC,
        )

    def get_exited_seats(self, state: dict[str, Any]) -> list[str]:
        return [sid for sid in state["seat_order"] if not state["seats"][sid]["alive"]]

    def is_epoch_boundary(self, prev_phase: str, next_phase: str, state: dict[str, Any]) -> bool:
        return prev_phase == "deal_hand" and next_phase == "play_turn"

    def get_legal_actions(self, state: dict[str, Any], seat_id: str) -> list[ActionSpec]:
        if state["phase_id"] != "play_turn" or state["current_turn_seat"] != seat_id:
            return []
        hand: list[str] = state["seats"][seat_id]["hand"]
        specs: list[ActionSpec] = []
        if hand:
            specs.append(
                ActionSpec(
                    action_type="play_cards",
                    label="暗扣出牌",
                    description=f"从当前手牌 {hand} 中选择 1~3 张索引扣放桌面。",
                    params_schema={
                        "type": "object",
                        "required": ["card_indices"],
                        "properties": {
                            "card_indices": {
                                "type": "array",
                                "items": {"type": "integer", "minimum": 0, "maximum": len(hand) - 1},
                                "minItems": 1,
                                "maxItems": min(3, len(hand)),
                            }
                        },
                    },
                    examples=[{"card_indices": [0]}],
                )
            )
        if state.get("last_play") is not None:
            specs.append(
                ActionSpec(
                    action_type="call_liar",
                    label="掀桌质疑",
                    description="质疑上家刚扣下的牌不全是目标牌。",
                    params_schema={"type": "object", "properties": {}},
                    examples=[{}],
                )
            )
        return specs

    def validate_action(
        self,
        state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
    ) -> ValidationResult:
        if state["phase_id"] != "play_turn" or state["current_turn_seat"] != seat_id:
            return ValidationResult(
                ok=False,
                error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                reason="当前未轮到你行动。",
            )
        if action.action_type == "call_liar":
            if state.get("last_play") is None:
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="首家出牌前无法质疑。",
                    hint="请使用 play_cards 出牌。",
                )
            return ValidationResult(ok=True)
        if action.action_type == "play_cards":
            indices = action.payload.get("card_indices")
            hand = state["seats"][seat_id]["hand"]
            if (
                not isinstance(indices, list)
                or not (1 <= len(indices) <= min(3, len(hand)))
                or len(set(indices)) != len(indices)
                or not all(isinstance(i, int) and 0 <= i < len(hand) for i in indices)
            ):
                return ValidationResult(
                    ok=False,
                    error_code=ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    reason="card_indices 必须是 1~3 个互异的合法手牌下标。",
                    hint=f"合法下标范围：0..{len(hand) - 1}。",
                )
            return ValidationResult(ok=True)
        return ValidationResult(
            ok=False,
            error_code=ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
            reason=f"未知动作类型 '{action.action_type}'。",
        )

    def default_action(self, state: dict[str, Any], seat_id: str) -> ActionInput:
        hand = state["seats"][seat_id]["hand"]
        if hand:
            return ActionInput(action_type="play_cards", payload={"card_indices": [0]})
        return ActionInput(action_type="call_liar", payload={})

    def advance_system_phase(self, state: dict[str, Any], ctx: StepContext) -> StepResult:
        new_state = copy.deepcopy(state)
        if new_state["phase_id"] != "deal_hand":
            return StepResult(state=new_state, outcome=self.check_outcome(new_state))

        new_state["round_no"] = int(new_state["round_no"]) + 1
        new_state["target_card"] = ctx.rng.choice(CARD_TYPES)
        new_state["last_play"] = None
        deck = ["A"] * 6 + ["K"] * 6 + ["Q"] * 6 + ["JOKER"] * 2
        ctx.rng.shuffle(deck)

        alive = [sid for sid in new_state["seat_order"] if new_state["seats"][sid]["alive"]]
        hand_size = int(new_state["config"]["hand_size"])
        for sid in alive:
            new_state["seats"][sid]["hand"] = [deck.pop() for _ in range(min(hand_size, len(deck)))]

        new_state["current_turn_seat"] = alive[0]
        new_state["phase_id"] = "play_turn"
        new_state["phase_label"] = f"第 {new_state['round_no']} 手出牌（目标牌：{new_state['target_card']}）"
        return StepResult(
            state=new_state,
            events=[
                DomainEventDraft(
                    event_type="game.hand_dealt",
                    visibility=VisibilityScope(scope="public"),
                    payload={"target_card": new_state["target_card"]},
                    summary_text=f"第 {new_state['round_no']} 手发牌完毕，本手目标牌为【{new_state['target_card']}】。",
                )
            ],
            next_phase=PhaseTransition(
                round_no=new_state["round_no"],
                phase_id="play_turn",
                phase_label=new_state["phase_label"],
            ),
        )

    def apply_action(
        self,
        state: dict[str, Any],
        seat_id: str,
        action: ActionInput,
        ctx: StepContext,
    ) -> StepResult:
        new_state = copy.deepcopy(state)
        alive = [sid for sid in new_state["seat_order"] if new_state["seats"][sid]["alive"]]
        events: list[DomainEventDraft] = []

        if action.action_type == "play_cards":
            indices = sorted(action.payload["card_indices"], reverse=True)
            played = [new_state["seats"][seat_id]["hand"].pop(i) for i in indices]
            new_state["last_play"] = {"seat_id": seat_id, "cards": played}
            next_idx = (alive.index(seat_id) + 1) % len(alive)
            new_state["current_turn_seat"] = alive[next_idx]
            events.append(
                DomainEventDraft(
                    event_type="game.cards_played",
                    visibility=VisibilityScope(scope="public"),
                    actor_seat_id=seat_id,
                    payload={"count": len(played), "claimed": new_state["target_card"]},
                    summary_text=f"{new_state['seats'][seat_id]['name']} 暗扣打出 {len(played)} 张【{new_state['target_card']}】。",
                )
            )
            return StepResult(state=new_state, events=events)

        # call_liar -> reveal last_play and pull revolver trigger
        lp = new_state["last_play"]
        target = new_state["target_card"]
        was_lying = any(c not in {target, "JOKER"} for c in lp["cards"])
        loser_id = lp["seat_id"] if was_lying else seat_id
        loser = new_state["seats"][loser_id]
        loser["triggers_pulled"] += 1
        fired = loser["triggers_pulled"] >= loser["bullet_slot"]
        if fired:
            loser["alive"] = False

        events.append(
            DomainEventDraft(
                event_type="game.liar_resolved",
                visibility=VisibilityScope(scope="public"),
                actor_seat_id=seat_id,
                payload={"was_lying": was_lying, "loser_seat_id": loser_id, "fired": fired},
                summary_text=(
                    f"掀桌开牌：{lp['cards']}！{'抓包撒谎成功' if was_lying else '质疑失败'}，"
                    f"{loser['name']} 扣动扳机——{'💥 中弹出局！' if fired else '咔哒，空膛逃生！'}"
                ),
            )
        )

        outcome = self.check_outcome(new_state)
        if outcome is not None:
            new_state["outcome"] = outcome.model_dump(mode="json")
            new_state["phase_id"] = "game_over"
            new_state["phase_label"] = "对局结算"
            return StepResult(
                state=new_state,
                events=events,
                next_phase=PhaseTransition(round_no=new_state["round_no"], phase_id="game_over", phase_label="对局结算"),
                outcome=outcome,
            )

        new_state["phase_id"] = "deal_hand"
        new_state["phase_label"] = "新一手发牌"
        return StepResult(
            state=new_state,
            events=events,
            next_phase=PhaseTransition(round_no=new_state["round_no"], phase_id="deal_hand", phase_label="新一手发牌"),
        )

    def resolve_batch(
        self,
        state: dict[str, Any],
        actions: dict[str, ActionInput],
        ctx: StepContext,
    ) -> StepResult:
        raise NotImplementedError("liars_bar_template uses SEQUENTIAL + SYSTEM_AUTO only.")

    def on_phase_enter(
        self, state: dict[str, Any], phase_id: str, ctx: StepContext
    ) -> StepResult | None:
        return None

    def on_phase_exit(
        self, state: dict[str, Any], phase_id: str, ctx: StepContext
    ) -> StepResult | None:
        return None

    def apply_god_card(
        self,
        state: dict[str, Any],
        card_id: str,
        params: dict[str, Any],
        ctx: StepContext,
    ) -> StepResult:
        if card_id != "peek_table_cards" or state["phase_id"] != "play_turn":
            raise GodInterventionRejectedError("该事件卡仅可在出牌阶段生效。")
        lp = state.get("last_play")
        if not lp or not lp["cards"]:
            raise GodInterventionRejectedError("当前桌面上尚无扣放的牌。")
        revealed = ctx.rng.choice(lp["cards"])
        return StepResult(
            state=copy.deepcopy(state),
            events=[
                DomainEventDraft(
                    event_type="game.god_card_revealed",
                    visibility=VisibilityScope(scope="public"),
                    payload={"revealed_card": revealed},
                    summary_text=f"🃏 酒保顺手掀开了桌上一张暗牌——赫然是一张【{revealed}】！",
                )
            ],
        )

    def render_view(self, state: dict[str, Any], viewer: str) -> ViewProjection:
        public_board = {
            "target_card": state["target_card"],
            "current_turn_seat": state["current_turn_seat"],
            "last_play_summary": (
                {"seat_id": state["last_play"]["seat_id"], "count": len(state["last_play"]["cards"])}
                if state.get("last_play")
                else None
            ),
            "seats": [
                {
                    "seat_id": sid,
                    "name": state["seats"][sid]["name"],
                    "alive": state["seats"][sid]["alive"],
                    "hand_count": len(state["seats"][sid]["hand"]),
                    "triggers_pulled": state["seats"][sid]["triggers_pulled"],
                }
                for sid in state["seat_order"]
            ],
        }
        if viewer == "god":
            private_state = {
                "all_hands": {sid: list(state["seats"][sid]["hand"]) for sid in state["seat_order"]},
                "last_play_true_cards": copy.deepcopy(state.get("last_play")),
            }
        else:
            private_state = {
                "my_hand": list(state["seats"][viewer]["hand"]),
                "alive": state["seats"][viewer]["alive"],
            }
        return ViewProjection(
            viewer=viewer,
            game_id=self._manifest.game_id,
            round_no=int(state["round_no"]),
            phase_id=state["phase_id"],
            phase_label=state["phase_label"],
            public_board=public_board,
            private_state=private_state,
        )

    def check_outcome(self, state: dict[str, Any]) -> GameOutcome | None:
        if state.get("outcome") is not None:
            return GameOutcome.model_validate(state["outcome"])
        alive = [sid for sid in state["seat_order"] if state["seats"][sid]["alive"]]
        if len(alive) == 1:
            winner = alive[0]
            return GameOutcome(
                winner_seats=[winner],
                winner_factions=["player"],
                reason=f"{state['seats'][winner]['name']}({winner}) 成为酒馆最后幸存者，赢得胜利！",
                scores={sid: (1.0 if sid == winner else 0.0) for sid in state["seat_order"]},
            )
        return None


PLUGIN = LiarsBarSkeletonPlugin()
