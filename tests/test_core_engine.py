"""Core platform engine & architecture invariant tests for TableZero.

Covers:
1. Plugin auto-discovery (ignores `_template`, loads `space_impostor`).
2. Core zero-coupling static audit (`server/core/` & `web/src/shell/` contain zero
   game-specific concepts/imports).
3. All 3 orthogonal TurnModes (`simultaneous`, `sequential`, `system_auto`) +
   Same-Seat Fast-Path (`POST /actions?wait_next=1`).
4. `SYSTEM_AUTO` spin circuit breaker (`max_consecutive_system_steps = 16`).
5. Explicit client ACK (`ack_seq` / `since_seq` & `role_card_acked` never
   optimistically advanced on send; `?resync=1` resends full card).
6. Plugin-driven permanent exit (`get_exited_seats` -> `ELIMINATED_EXIT` &
   `SeatPresenceState.ELIMINATED`).
7. Queued `GodCard` double-validation of `allowed_phases` on enqueue AND dequeue
   (expired queued card rejected cleanly without corrupting state).
8. Seat token rotation (`POST /god/seats/{seat_id}/rotate-token`) and secret
   redaction middleware (`token=`, `Authorization`, `sk-`, `xai-`, `gt_`, `st_`).
"""

from __future__ import annotations

import asyncio
import copy
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from server.app import create_app, redact_secrets
from server.config import load_settings
from server.core.models import (
    ActionInput,
    ActionSpec,
    AdapterType,
    DomainEventDraft,
    GameOutcome,
    GodCardSpec,
    GodCardTiming,
    MatchLimits,
    MatchStatus,
    PendingVisibility,
    PhaseTransition,
    PollStatus,
    SeatPresenceState,
    TurnMode,
    TurnPolicy,
    ValidationResult,
    ViewProjection,
    VisibilityScope,
)
from server.core.plugin_api import GameManifest, StepContext, StepResult
from server.core.registry import PluginRegistry

REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Minimal game-agnostic dummy plugins for pure core-engine testing
# ---------------------------------------------------------------------------


class MultiModeDummyPlugin:
    """Covers simultaneous -> sequential (same-seat 2 AP fast-path) -> exit -> GodCard."""

    @property
    def manifest(self) -> GameManifest:
        return GameManifest(
            game_id="dummy_tactics",
            name="Dummy Tactics",
            version="1.0.0",
            description="Deterministic core-engine test plugin",
            min_players=2,
            max_players=4,
            tags=["test"],
            factions=[{"id": "alpha", "label": "Alpha"}, {"id": "beta", "label": "Beta"}],
            config_schema={},
            god_cards=[
                GodCardSpec(
                    card_id="only_sim_card",
                    name="Sim-Only Boost",
                    description="Only valid during sim_phase",
                    allowed_phases=["sim_phase"],
                    default_timing=GodCardTiming.NEXT_PHASE_BOUNDARY,
                    public_announcement=True,
                ),
                GodCardSpec(
                    card_id="any_phase_ping",
                    name="Global Ping",
                    description="Valid in any phase",
                    allowed_phases=["*"],
                    default_timing=GodCardTiming.IMMEDIATE,
                    public_announcement=True,
                ),
            ],
            ui_bundle_id="dummy_tactics",
            supports_mental_model=True,
        )

    def validate_config(self, config: dict[str, Any], seat_count: int) -> dict[str, Any]:
        return dict(config)

    def render_rules_prompt(self, config: dict[str, Any], seat_briefs: list[dict[str, Any]] | None = None) -> str:
        return "STATIC_RULES_DUMMY_V1"

    def render_private_brief(self, state: dict[str, Any], seat_id: str) -> str:
        return f"SECRET_BRIEF_FOR_{seat_id}_CODE_{state['secrets'][seat_id]}"

    def init_state(self, seats: list[dict[str, Any]], config: dict[str, Any], ctx: StepContext) -> StepResult:
        seat_ids = [s["seat_id"] for s in seats]
        state = {
            "round": 1,
            "phase": "sim_phase",
            "seat_ids": seat_ids,
            "secrets": {sid: f"secret_{idx}" for idx, sid in enumerate(seat_ids, 1)},
            "ap_left": {sid: 2 for sid in seat_ids},
            "seq_idx": 0,
            "exited": [],
            "god_cards_applied": [],
            "moves": [],
            "done": False,
        }
        return StepResult(
            state=state,
            events=[
                DomainEventDraft(
                    event_type="game.started",
                    visibility=VisibilityScope(scope="public"),
                    summary_text="Dummy game started",
                )
            ],
            next_phase=PhaseTransition(round_no=1, phase_id="sim_phase", phase_label="Simultaneous Phase"),
        )

    def get_turn_policy(self, state: dict[str, Any]) -> TurnPolicy:
        phase = state["phase"]
        alive = [s for s in state["seat_ids"] if s not in state["exited"]]
        if phase == "sim_phase":
            return TurnPolicy(
                mode=TurnMode.SIMULTANEOUS,
                expected_seats=alive,
                pending_visibility=PendingVisibility.SUBMITTED_STATUS_ONLY,
            )
        if phase == "seq_ap_phase":
            cur = alive[state["seq_idx"] % len(alive)]
            return TurnPolicy(
                mode=TurnMode.SEQUENTIAL,
                expected_seats=[cur],
                pending_visibility=PendingVisibility.PUBLIC,
            )
        return TurnPolicy(mode=TurnMode.SYSTEM_AUTO, expected_seats=[])

    def get_exited_seats(self, state: dict[str, Any]) -> list[str]:
        return list(state["exited"])

    def get_legal_actions(self, state: dict[str, Any], seat_id: str) -> list[ActionSpec]:
        if state["phase"] == "sim_phase":
            return [
                ActionSpec(
                    action_type="commit",
                    label="Commit",
                    description="Submit simultaneous move",
                    params_schema={"type": "object", "properties": {"choice": {"type": "string"}}},
                    examples=[{"choice": "alpha"}],
                )
            ]
        return [
            ActionSpec(
                action_type="step_ap",
                label="Step AP",
                description="Spend 1 AP",
                params_schema={"type": "object", "properties": {"eliminate": {"type": "string"}}},
                examples=[{}],
            )
        ]

    def validate_action(self, state: dict[str, Any], seat_id: str, action: ActionInput) -> ValidationResult:
        if state["phase"] == "sim_phase":
            if action.action_type != "commit":
                return ValidationResult(ok=False, reason="Must use action_type='commit'", hint="Use commit")
            if action.payload.get("choice") == "forbidden":
                return ValidationResult(ok=False, reason="choice=forbidden is illegal", hint="Pick alpha/beta")
            return ValidationResult(ok=True)
        if state["phase"] == "seq_ap_phase":
            if action.action_type != "step_ap":
                return ValidationResult(ok=False, reason="Must use step_ap", hint="Use step_ap")
            return ValidationResult(ok=True)
        return ValidationResult(ok=False, reason="No actions allowed in this phase")

    def default_action(self, state: dict[str, Any], seat_id: str) -> ActionInput:
        if state["phase"] == "sim_phase":
            return ActionInput(action_type="commit", payload={"choice": "default"})
        return ActionInput(action_type="step_ap", payload={})

    def apply_action(self, state: dict[str, Any], seat_id: str, action: ActionInput, ctx: StepContext) -> StepResult:
        st = copy.deepcopy(state)
        st["moves"].append((seat_id, action.action_type, action.payload))
        elim = action.payload.get("eliminate")
        if elim and elim in st["seat_ids"] and elim not in st["exited"]:
            st["exited"].append(elim)
        st["ap_left"][seat_id] = max(0, st["ap_left"].get(seat_id, 1) - 1)

        events = [
            DomainEventDraft(
                event_type="game.ap_spent",
                visibility=VisibilityScope(scope="public"),
                actor_seat_id=seat_id,
                payload={"remaining_ap": st["ap_left"][seat_id]},
                summary_text=f"{seat_id} spent AP (left={st['ap_left'][seat_id]})",
            )
        ]

        if st["ap_left"][seat_id] > 0:
            # Same seat acts again immediately -> exercises Same-Seat Fast-Path!
            return StepResult(
                state=st,
                events=events,
                next_phase=PhaseTransition(
                    round_no=st["round"],
                    phase_id="seq_ap_phase",
                    phase_label="Sequential AP Phase",
                ),
            )

        # Advance back to sim_phase or finish if requested
        if action.payload.get("finish"):
            st["done"] = True
            return StepResult(
                state=st,
                events=events,
                outcome=GameOutcome(
                    winner_seats=[seat_id],
                    winner_factions=["alpha"],
                    reason="Test completion",
                ),
            )

        st["round"] += 1
        st["phase"] = "sim_phase"
        for sid in st["seat_ids"]:
            st["ap_left"][sid] = 2
        return StepResult(
            state=st,
            events=events,
            next_phase=PhaseTransition(
                round_no=st["round"],
                phase_id="sim_phase",
                phase_label="Simultaneous Phase",
            ),
        )

    def resolve_batch(self, state: dict[str, Any], actions: dict[str, ActionInput], ctx: StepContext) -> StepResult:
        st = copy.deepcopy(state)
        for sid, act in sorted(actions.items()):
            st["moves"].append((sid, act.action_type, act.payload))
        st["phase"] = "seq_ap_phase"
        st["seq_idx"] = 0
        return StepResult(
            state=st,
            events=[
                DomainEventDraft(
                    event_type="game.batch_resolved",
                    visibility=VisibilityScope(scope="public"),
                    payload={"count": len(actions)},
                    summary_text=f"Resolved {len(actions)} simultaneous actions",
                )
            ],
            next_phase=PhaseTransition(
                round_no=st["round"],
                phase_id="seq_ap_phase",
                phase_label="Sequential AP Phase",
            ),
        )

    def advance_system_phase(self, state: dict[str, Any], ctx: StepContext) -> StepResult:
        return StepResult(state=state, events=[])

    def on_phase_enter(self, state: dict[str, Any], phase_id: str, ctx: StepContext) -> StepResult | None:
        return None

    def on_phase_exit(self, state: dict[str, Any], phase_id: str, ctx: StepContext) -> StepResult | None:
        return None

    def apply_god_card(self, state: dict[str, Any], card_id: str, params: dict[str, Any], ctx: StepContext) -> StepResult:
        st = copy.deepcopy(state)
        st["god_cards_applied"].append({"card_id": card_id, "phase": st["phase"], "params": params})
        return StepResult(
            state=st,
            events=[
                DomainEventDraft(
                    event_type="game.god_card_effect",
                    visibility=VisibilityScope(scope="public"),
                    payload={"card_id": card_id},
                    summary_text=f"God card {card_id} applied",
                )
            ],
        )

    def render_view(self, state: dict[str, Any], viewer: str) -> ViewProjection:
        public_board = {"round": state["round"], "phase": state["phase"], "exited": list(state["exited"])}
        if viewer == "god":
            private_state = {"all_secrets": dict(state["secrets"]), "god_cards": list(state["god_cards_applied"])}
        else:
            private_state = {"my_secret": state["secrets"].get(viewer)}
        return ViewProjection(
            viewer=viewer,
            game_id="dummy_tactics",
            round_no=state["round"],
            phase_id=state["phase"],
            phase_label=state["phase"],
            public_board=public_board,
            private_state=private_state,
        )

    def check_outcome(self, state: dict[str, Any]) -> GameOutcome | None:
        if state.get("done"):
            return GameOutcome(winner_seats=["seat_1"], winner_factions=["alpha"], reason="Done")
        return None

    def is_epoch_boundary(self, prev_phase: str, next_phase: str, state: dict[str, Any]) -> bool:
        return prev_phase == "seq_ap_phase" and next_phase == "sim_phase"


class InfiniteSystemSpinPlugin(MultiModeDummyPlugin):
    """Plugin whose SYSTEM_AUTO phase spins forever to verify 16-step circuit breaker."""

    @property
    def manifest(self) -> GameManifest:
        m = super().manifest
        return m.model_copy(update={"game_id": "spin_breaker_test", "ui_bundle_id": "spin_breaker_test"})

    def init_state(self, seats: list[dict[str, Any]], config: dict[str, Any], ctx: StepContext) -> StepResult:
        return StepResult(
            state={
                "ticks": 0,
                "seat_ids": [s["seat_id"] for s in seats],
                "secrets": {},
                "exited": [],
                "god_cards_applied": [],
                "phase": "auto_loop",
                "round": 1,
            },
            events=[],
            next_phase=PhaseTransition(round_no=1, phase_id="auto_loop", phase_label="Auto Loop"),
        )

    def get_turn_policy(self, state: dict[str, Any]) -> TurnPolicy:
        return TurnPolicy(mode=TurnMode.SYSTEM_AUTO, expected_seats=[])

    def advance_system_phase(self, state: dict[str, Any], ctx: StepContext) -> StepResult:
        st = copy.deepcopy(state)
        st["ticks"] += 1
        return StepResult(
            state=st,
            events=[],
            next_phase=PhaseTransition(round_no=1, phase_id="auto_loop", phase_label="Auto Loop"),
        )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_plugin_auto_discovery_ignores_template():
    reg = PluginRegistry()
    discovered = reg.discover()
    assert "space_impostor" in discovered
    assert "_template" not in discovered
    plugin = reg.get("space_impostor")
    assert plugin.manifest.game_id == "space_impostor"
    assert len(plugin.manifest.factions) >= 2
    assert len(plugin.manifest.god_cards) >= 5


def test_core_and_web_shell_zero_game_coupling():
    """Architectural red line #1: zero `space_impostor` concepts hardcoded in core or shell."""
    forbidden_core_terms = [
        r"\bspace_impostor\b",
        r"\bcafeteria\b",
        r"\bmedbay\b",
        r"\bvent_move\b",
        r"\bsheriff_shoot\b",
        r"\blights_out\b",
        r"\breactor_meltdown\b",
    ]
    core_dir = REPO_ROOT / "server" / "core"
    for py_file in core_dir.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        for pat in forbidden_core_terms:
            assert re.search(pat, text) is None, f"Game-specific term {pat} leaked into {py_file}"

    shell_dir = REPO_ROOT / "web" / "src" / "shell"
    if shell_dir.is_dir():
        for ts_file in shell_dir.rglob("*.ts*"):
            text = ts_file.read_text(encoding="utf-8")
            assert "games/space_impostor" not in text, f"web/src/shell must never import space_impostor ({ts_file})"
            assert "space_impostor" not in text, f"web/src/shell must not hardcode space_impostor ({ts_file})"


def test_log_redaction_masks_all_sensitive_patterns():
    raw = (
        "GET /ws/matches/m1?role=god&token=gt_abcdef1234567890abcdef1234567890 "
        "Authorization: Bearer sk-1234567890abcdef x-api-key: xai-secret987654321 "
        "AIzaSyD1234567890abcdef st_00112233445566778899aabb"
    )
    redacted = redact_secrets(raw)
    assert "gt_abcdef1234567890abcdef1234567890" not in redacted
    assert "sk-1234567890abcdef" not in redacted
    assert "xai-secret987654321" not in redacted
    assert "AIzaSyD1234567890abcdef" not in redacted
    assert "st_00112233445566778899aabb" not in redacted
    assert "token=***" in redacted


def test_same_seat_fast_path_explicit_ack_exit_and_god_card_double_validation(tmp_path: Path):
    settings = load_settings(data_dir=tmp_path / "data", god_token="gt_test_core_00112233445566778899")
    reg = PluginRegistry()
    reg.register(MultiModeDummyPlugin())
    app = create_app(settings=settings, registry=reg)

    god_headers = {"X-God-Token": settings.god_token}

    with TestClient(app) as client:
        # 1. Create match with 2 CLI seats
        r = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "dummy_tactics",
                "title": "Core Engine Verification",
                "seed": 42,
                "seats": [
                    {"seat_id": "seat_1", "display_name": "Agent-1", "adapter_type": "cli"},
                    {"seat_id": "seat_2", "display_name": "Agent-2", "adapter_type": "cli"},
                ],
            },
        )
        assert r.status_code == 200, r.text
        created = r.json()
        match_id = created["match"]["match_id"]
        tok1 = created["seat_tokens"]["seat_1"]
        tok2 = created["seat_tokens"]["seat_2"]
        h1 = {"X-Seat-Token": tok1}
        h2 = {"X-Seat-Token": tok2}

        # 2. Join during LOBBY with wait=false returns static rules prompt (L0 pre-warm)
        j1 = client.post(f"/api/v1/matches/{match_id}/seats/seat_1/join", headers=h1, json={"wait": False})
        assert j1.status_code == 200
        assert j1.json()["game_rules_static"] == "STATIC_RULES_DUMMY_V1"
        assert j1.json()["status"] == PollStatus.WAITING.value

        # Submitting during LOBBY -> 409 ERR_MATCH_NOT_RUNNING
        bad_lobby = client.post(
            f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=0",
            headers=h1,
            json={"turn_token": "tt_fake", "action_type": "commit", "payload": {}},
        )
        assert bad_lobby.status_code == 409
        assert bad_lobby.json()["error_code"] == "ERR_MATCH_NOT_RUNNING"

        # 3. Start match -> enters sim_phase
        st = client.post(f"/api/v1/matches/{match_id}/start", headers=god_headers)
        assert st.status_code == 200
        assert st.json()["match"]["status"] == "running"

        # 4. Explicit ACK check: polling WITHOUT ack_seq/since_seq must NOT advance role_card_acked or cursor!
        w1a = client.get(f"/api/v1/matches/{match_id}/seats/seat_1/wait?timeout=1", headers=h1)
        assert w1a.status_code == 200
        d1a = w1a.json()
        assert d1a["status"] == PollStatus.YOUR_TURN.value
        assert d1a["turn_packet"]["private_role_card"] == "SECRET_BRIEF_FOR_seat_1_CODE_secret_1"
        cursor1 = d1a["cursor_seq"]
        tt1 = d1a["turn_packet"]["turn_token"]

        # Second poll without since_seq MUST STILL include private_role_card & same delta_events (no optimistic ACK!)
        w1b = client.get(f"/api/v1/matches/{match_id}/seats/seat_1/wait?timeout=1", headers=h1)
        assert w1b.status_code == 200
        d1b = w1b.json()
        assert d1b["turn_packet"]["private_role_card"] == "SECRET_BRIEF_FOR_seat_1_CODE_secret_1"
        assert len(d1b["delta_events"]) == len(d1a["delta_events"])

        # Now explicitly ACK via since_seq -> role_card_acked flips True, no longer re-sent
        w1c = client.get(f"/api/v1/matches/{match_id}/seats/seat_1/wait?since_seq={cursor1}&timeout=1", headers=h1)
        assert w1c.status_code == 200
        assert w1c.json()["turn_packet"]["private_role_card"] is None

        # ?resync=1 MUST resend game_rules_static + private_role_card
        w1_resync = client.get(f"/api/v1/matches/{match_id}/seats/seat_1/wait?resync=1&timeout=1", headers=h1)
        assert w1_resync.status_code == 200
        assert w1_resync.json()["game_rules_static"] == "STATIC_RULES_DUMMY_V1"
        assert w1_resync.json()["turn_packet"]["private_role_card"] == "SECRET_BRIEF_FOR_seat_1_CODE_secret_1"

        # 5. Illegal game move returns 422 ERR_ILLEGAL_GAME_MOVE and preserves turn_token validity
        bad_move = client.post(
            f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=0",
            headers=h1,
            json={"turn_token": tt1, "ack_seq": cursor1, "action_type": "commit", "payload": {"choice": "forbidden"}},
        )
        assert bad_move.status_code == 422
        assert bad_move.json()["error_code"] == "ERR_ILLEGAL_GAME_MOVE"

        # 6. Queue a sim-only GodCard for NEXT_PHASE_BOUNDARY: when sim_phase transitions to seq_ap_phase,
        # double-validation on dequeue MUST reject it cleanly (since target phase is seq_ap_phase, not sim_phase)!
        q_card = client.post(
            f"/api/v1/matches/{match_id}/god/interventions",
            headers=god_headers,
            json={"card_id": "only_sim_card", "timing": "next_phase_boundary", "params": {"note": "test"}},
        )
        assert q_card.status_code == 200
        assert q_card.json()["status"] == "queued"

        # Seat 1 submits valid simultaneous action (wait_next=0)
        a1 = client.post(
            f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=0",
            headers=h1,
            json={
                "turn_token": tt1,
                "ack_seq": cursor1,
                "action_type": "commit",
                "payload": {"choice": "alpha"},
                "inner_thought": "秘密心理活动1",
                "mental_model": {"trust": {"seat_2": 10}},
            },
        )
        assert a1.status_code == 200
        assert a1.json()["accepted"] is True

        # Seat 2 fetches turn and submits -> resolves batch -> transitions to seq_ap_phase (expected=[seat_1])
        w2 = client.get(f"/api/v1/matches/{match_id}/seats/seat_2/wait?timeout=1", headers=h2)
        tt2 = w2.json()["turn_packet"]["turn_token"]
        a2 = client.post(
            f"/api/v1/matches/{match_id}/seats/seat_2/actions?wait_next=0",
            headers=h2,
            json={"turn_token": tt2, "ack_seq": w2.json()["cursor_seq"], "action_type": "commit", "payload": {"choice": "beta"}},
        )
        assert a2.status_code == 200

        # Verify queued `only_sim_card` was rejected on phase boundary (NOT applied to seq_ap_phase!)
        tl = client.get(f"/api/v1/matches/{match_id}/replay/timeline", headers=god_headers).json()
        rejected_events = [
            e for e in tl["events"]
            if e["event_type"] == "core.god_intervention" and e["payload"].get("status") == "expired_rejected"
        ]
        assert len(rejected_events) == 1
        god_view_after = client.get(f"/api/v1/matches/{match_id}/replay/snapshot?event_seq={tl['events'][-1]['event_seq']}&viewer=god", headers=god_headers).json()
        assert god_view_after["view"]["private_state"]["god_cards"] == []

        # Also test direct enqueue rejection when already in seq_ap_phase -> 409 ERR_GOD_INTERVENTION_REJECTED
        rej_now = client.post(
            f"/api/v1/matches/{match_id}/god/interventions",
            headers=god_headers,
            json={"card_id": "only_sim_card", "timing": "immediate", "params": {}},
        )
        assert rej_now.status_code == 409
        assert rej_now.json()["error_code"] == "ERR_GOD_INTERVENTION_REJECTED"

        # 7. Same-Seat Fast-Path + Plugin-driven ELIMINATED_EXIT!
        # In seq_ap_phase, seat_1 has 2 AP. When seat_1 submits 1st AP with wait_next=1 (and eliminates seat_2),
        # server MUST immediately return YOUR_TURN with a NEW turn_token on the same HTTP call (no blocking!)
        w1_seq = client.get(f"/api/v1/matches/{match_id}/seats/seat_1/wait?timeout=1", headers=h1).json()
        assert w1_seq["status"] == PollStatus.YOUR_TURN.value
        assert w1_seq["phase_id"] == "seq_ap_phase"
        tt1_ap1 = w1_seq["turn_packet"]["turn_token"]

        fast_resp = client.post(
            f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=1&timeout=5",
            headers=h1,
            json={
                "turn_token": tt1_ap1,
                "ack_seq": w1_seq["cursor_seq"],
                "action_type": "step_ap",
                "payload": {"eliminate": "seat_2"},
            },
        )
        assert fast_resp.status_code == 200
        fd = fast_resp.json()
        assert fd["status"] == PollStatus.YOUR_TURN.value
        assert fd["accepted"] is True
        tt1_ap2 = fd["turn_packet"]["turn_token"]
        assert tt1_ap2 and tt1_ap2 != tt1_ap1

        # Seat 2 is now in plugin.get_exited_seats -> wait MUST immediately return ELIMINATED_EXIT!
        w2_exit = client.get(f"/api/v1/matches/{match_id}/seats/seat_2/wait?timeout=2", headers=h2)
        assert w2_exit.status_code == 200
        assert w2_exit.json()["status"] == PollStatus.ELIMINATED_EXIT.value

        # 8. Token rotation invalidates old seat_token and accepts rotated token
        rot = client.post(f"/api/v1/matches/{match_id}/god/seats/seat_1/rotate-token", headers=god_headers)
        assert rot.status_code == 200
        new_tok1 = rot.json()["seat_token"]
        assert new_tok1 != tok1

        old_try = client.get(f"/api/v1/matches/{match_id}/seats/seat_1/status", headers=h1)
        assert old_try.status_code == 401
        assert old_try.json()["error_code"] == "ERR_UNAUTHORIZED"

        new_try = client.get(f"/api/v1/matches/{match_id}/seats/seat_1/status", headers={"X-Seat-Token": new_tok1})
        assert new_try.status_code == 200

        # Finish match via seat_1's 2nd AP -> poll returns MATCH_ENDED (per 04 section 4 #1)
        fin = client.post(
            f"/api/v1/matches/{match_id}/seats/seat_1/actions?wait_next=1&timeout=2",
            headers={"X-Seat-Token": new_tok1},
            json={"turn_token": tt1_ap2, "action_type": "step_ap", "payload": {"finish": True}},
        )
        assert fin.status_code == 200
        assert fin.json()["status"] == PollStatus.MATCH_ENDED.value
        assert fin.json()["match_status"] == MatchStatus.FINISHED.value


def test_system_auto_spin_circuit_breaker_pauses_match(tmp_path: Path):
    settings = load_settings(data_dir=tmp_path / "data", god_token="gt_spin_breaker_001122334455")
    reg = PluginRegistry()
    reg.register(InfiniteSystemSpinPlugin())
    app = create_app(settings=settings, registry=reg)
    god_headers = {"X-God-Token": settings.god_token}

    with TestClient(app) as client:
        r = client.post(
            "/api/v1/matches",
            headers=god_headers,
            json={
                "game_id": "spin_breaker_test",
                "seats": [
                    {"seat_id": "seat_1", "display_name": "P1", "adapter_type": "cli"},
                    {"seat_id": "seat_2", "display_name": "P2", "adapter_type": "cli"},
                ],
                "limits": {"max_consecutive_system_steps": 16},
            },
        )
        match_id = r.json()["match"]["match_id"]

        st = client.post(f"/api/v1/matches/{match_id}/start", headers=god_headers)
        assert st.status_code == 200
        # Circuit breaker MUST safely pause the match after > 16 consecutive system_auto steps
        assert st.json()["match"]["status"] == MatchStatus.PAUSED.value

        tl = client.get(f"/api/v1/matches/{match_id}/replay/timeline", headers=god_headers).json()
        pause_evs = [
            e for e in tl["events"]
            if e["event_type"] == "core.match_paused" and "circuit breaker" in str(e["payload"].get("reason", "")).lower()
        ]
        assert len(pause_evs) == 1


def test_file_logging_writes_redacted_server_log(tmp_path: Path):
    import logging

    settings = load_settings(data_dir=tmp_path / "data", god_token="gt_filelog_secret_0011223344556677")
    reg = PluginRegistry()
    reg.register(MultiModeDummyPlugin())
    app = create_app(settings=settings, registry=reg)

    with TestClient(app) as client:
        r = client.get("/health?token=st_aabbccddeeff001122334455")
        assert r.status_code == 200
        assert r.json()["log_file"] == str(settings.server_log_path)
        logging.getLogger("server.adapters.api_hosted").warning(
            "Upstream test failed with key sk-1234567890abcdef and xai-secret987654321"
        )
        logging.getLogger("uvicorn.error").error("single-uvicorn-error-marker")

    assert settings.server_log_path.is_file()
    log_text = settings.server_log_path.read_text(encoding="utf-8")
    assert "TableZero server starting" in log_text
    assert "GET /health?token=*** -> 200" in log_text
    assert "st_aabbccddeeff001122334455" not in log_text
    assert "gt_filelog_secret_0011223344556677" not in log_text
    assert "sk-1234567890abcdef" not in log_text
    assert "xai-secret987654321" not in log_text
    # Ensure no duplicate propagation lines for tablezero.server or uvicorn.error
    assert log_text.count("GET /health?token=*** -> 200") == 1
    assert log_text.count("single-uvicorn-error-marker") == 1
