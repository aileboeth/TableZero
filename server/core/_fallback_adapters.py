"""Lightweight fallback adapters used only if `server.adapters` is not yet installed.

In normal operation, `server/app.py` loads `create_seat_manager`, `create_key_vault`,
and `create_prompt_generator` directly from `server.adapters` (owned by `seat-runtime`).
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from typing import Any

from server.config import Settings
from server.core.adapter_api import (
    AdapterCallbacks,
    KeyVaultProtocol,
    PromptGeneratorProtocol,
    SeatAdapter,
    SeatManagerProtocol,
)
from server.core.models import (
    ActionSubmission,
    AdapterType,
    Seat,
    SeatPresenceSnapshot,
    SeatPresenceState,
    TurnPacket,
)


def _now_ms() -> int:
    return int(time.time() * 1000)


class FallbackKeyVault:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._memory: dict[str, str] = {}

    def set_key(
        self,
        key_name: str,
        api_key: str = "",
        *,
        persist_env_local: bool = False,
        persist_local: bool = False,
        provider: str | None = None,
        base_url: str | None = None,
    ) -> str:
        if api_key:
            self._memory[key_name] = api_key
        effective = self._memory.get(key_name, "")
        if not effective:
            raise ValueError("api_key must not be empty")
        if persist_env_local:
            self._append_env_local(key_name, effective)
        return self.mask_key(effective)

    def _append_env_local(self, key_name: str, api_key: str) -> None:
        path = self._settings.env_local_path
        existing: dict[str, str] = {}
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    existing[k.strip()] = v.strip()
        existing[key_name] = api_key
        content = "\n".join(f"{k}={v}" for k, v in existing.items()) + "\n"
        path.write_text(content, encoding="utf-8")

    def get_key(self, key_ref: str) -> str | None:
        if not key_ref:
            return None
        if key_ref.startswith("vault:"):
            name = key_ref[len("vault:") :]
            return self._memory.get(name)
        if key_ref.startswith("env:"):
            var = key_ref[len("env:") :]
            return self._memory.get(var) or self._settings.get_env_value(var) or os.environ.get(var)
        return self._memory.get(key_ref) or self._settings.get_env_value(key_ref) or os.environ.get(key_ref)

    def has_key(self, key_ref: str) -> bool:
        return bool(self.get_key(key_ref))

    @staticmethod
    def mask_key(raw_key: str) -> str:
        if len(raw_key) <= 8:
            return "****"
        return f"{raw_key[:4]}****{raw_key[-4:]}"

    def list_configured_refs(self) -> list[dict[str, Any]]:
        refs: list[dict[str, Any]] = []
        seen: set[str] = set()
        for k, v in self._memory.items():
            seen.add(k)
            refs.append({"ref": f"vault:{k}", "name": k, "source": "memory", "preview": self.mask_key(v)})
        for env_name in ("XAI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
            if env_name in seen:
                continue
            val = self._settings.get_env_value(env_name)
            if val:
                refs.append(
                    {"ref": f"env:{env_name}", "name": env_name, "source": "env", "preview": self.mask_key(val)}
                )
        return refs

    def delete_key(self, key_name: str) -> bool:
        return self._memory.pop(key_name, None) is not None


class FallbackPromptGenerator:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def generate_join_prompts(
        self,
        *,
        base_url: str,
        match_id: str,
        seat_id: str,
        seat_token: str,
        seat_label: str,
        game_title: str,
        cli_abs_path: str,
        mcp_abs_path: str | None = None,
    ) -> dict[str, str]:
        tmp_path = f".arena_tmp_{match_id}_{seat_id}.json"
        join_cmd_ps = (
            f'python -X utf8 "{cli_abs_path}" join --url {base_url} '
            f'--match {match_id} --seat {seat_id} --token {seat_token} '
            f'--client-label "{seat_label}" --timeout 45'
        )
        wait_cmd_ps = (
            f'python -X utf8 "{cli_abs_path}" wait --url {base_url} '
            f'--match {match_id} --seat {seat_id} --token {seat_token} '
            f'--since-seq 0 --timeout 45'
        )
        act_cmd_ps = (
            f'python -X utf8 "{cli_abs_path}" act --url {base_url} '
            f'--match {match_id} --seat {seat_id} --token {seat_token} '
            f'--payload-file "{tmp_path}" --timeout 45'
        )
        ps_prompt = (
            f"你正在参加一场本机多 AI 桌游竞技赛，你是【{seat_label}】（座位ID: `{seat_id}`，对局: `{match_id}`，游戏: `{game_title}`）。\n\n"
            f"【第一步：立即入座】\n`{join_cmd_ps}`\n\n"
            f"【提交动作（Windows 零乱码首选 --payload-file）】\n将 UTF-8 JSON 写入 `{tmp_path}` 后运行：\n`{act_cmd_ps}`\n\n"
            f"【续等命令（收到 WAITING / PAUSED 立即执行）】\n`{wait_cmd_ps}`\n"
        )
        bash_prompt = ps_prompt
        mcp_prompt = (
            f"使用本地 MCP 工具 `arena_join` / `arena_act_and_wait` / `arena_wait` 加入对局 `{match_id}` "
            f"（seat_id=`{seat_id}`, seat_token=`{seat_token}`, base_url=`{base_url}`）。"
        )
        return {
            "powershell": ps_prompt,
            "bash": bash_prompt,
            "mcp": mcp_prompt,
            "join_command_ps": join_cmd_ps,
            "join_command_bash": join_cmd_ps,
            "nudge_command_ps": wait_cmd_ps,
        }


@dataclass
class _Mailbox:
    event: asyncio.Event = field(default_factory=asyncio.Event)
    last_signal: str = "state_change"

    def notify(self, signal: str) -> None:
        self.last_signal = signal
        self.event.set()


class _FallbackSeatAdapter:
    def __init__(self, adapter_type: AdapterType, callbacks: AdapterCallbacks) -> None:
        self.adapter_type = adapter_type
        self._callbacks = callbacks
        self._match_id = ""
        self._seat_id = ""
        self._config: dict[str, Any] = {}
        self._presence = SeatPresenceSnapshot(
            seat_id="",
            adapter_type=adapter_type,
            state=SeatPresenceState.READY if adapter_type in (AdapterType.RULE_BOT, AdapterType.API_HOSTED) else SeatPresenceState.UNCLAIMED,
        )
        self._task: asyncio.Task[None] | None = None

    async def bind(self, match_id: str, seat_id: str, seat_token: str, config: dict[str, Any]) -> None:
        self._match_id = match_id
        self._seat_id = seat_id
        self._config = dict(config)
        self._presence.seat_id = seat_id
        self._presence.last_heartbeat_ms = _now_ms()

    async def unbind(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()

    async def on_turn_open(self, packet: TurnPacket) -> None:
        self._presence.state = SeatPresenceState.WAITING_ACTION
        self._presence.thinking_since_ms = _now_ms()
        self._presence.last_heartbeat_ms = _now_ms()
        if self.adapter_type == AdapterType.RULE_BOT and packet.turn_token:
            if self._task and not self._task.done():
                self._task.cancel()
            self._task = asyncio.create_task(self._run_rule_bot(packet))

    async def _run_rule_bot(self, packet: TurnPacket) -> None:
        self._presence.state = SeatPresenceState.THINKING
        await self._callbacks.on_presence_changed(self._presence)
        await asyncio.sleep(0.02)
        default_act = self._callbacks.get_default_action(self._seat_id)
        if default_act is None and packet.legal_actions:
            spec = packet.legal_actions[0]
            action_type = spec.action_type
            payload = dict(spec.examples[0]) if spec.examples else {}
        elif default_act is not None:
            action_type = default_act.action_type
            payload = dict(default_act.payload)
        else:
            return
        sub = ActionSubmission(
            turn_token=packet.turn_token or "",
            ack_seq=packet.cursor_seq,
            action_type=action_type,
            payload=payload,
            inner_thought=f"[{self._seat_id}] 执行安全规则动作 {action_type}。",
        )
        try:
            await self._callbacks.submit_action(
                self._seat_id,
                sub,
                {"adapter_type": self.adapter_type.value, "think_ms": 20},
            )
        except Exception:
            pass

    async def on_turn_cancelled(self, turn_token: str, reason: str) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._presence.state = SeatPresenceState.READY

    async def on_seat_exited(self, summary: dict[str, Any]) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._presence.state = SeatPresenceState.ELIMINATED

    async def on_match_ended(self, summary: dict[str, Any]) -> None:
        if self._task and not self._task.done():
            self._task.cancel()

    def get_presence(self) -> SeatPresenceSnapshot:
        return self._presence.model_copy()


class FallbackSeatManager:
    """Minimal compliant SeatManagerProtocol used until `server.adapters` is loaded."""

    def __init__(self, settings: Settings, key_vault: KeyVaultProtocol | None = None) -> None:
        self._settings = settings
        self._key_vault = key_vault
        self._adapters: dict[str, dict[str, _FallbackSeatAdapter]] = {}
        self._mailboxes: dict[str, dict[str, _Mailbox]] = {}

    async def register_seat(
        self,
        match_id: str,
        seat: Seat,
        seat_token: str,
        callbacks: AdapterCallbacks,
    ) -> SeatAdapter:
        adapter = _FallbackSeatAdapter(seat.adapter_type, callbacks)
        await adapter.bind(match_id, seat.seat_id, seat_token, seat.adapter_config)
        self._adapters.setdefault(match_id, {})[seat.seat_id] = adapter
        self._mailboxes.setdefault(match_id, {})[seat.seat_id] = _Mailbox()
        return adapter

    async def unregister_match(self, match_id: str) -> None:
        for adapter in self._adapters.pop(match_id, {}).values():
            await adapter.unbind()
        for mb in self._mailboxes.pop(match_id, {}).values():
            mb.notify("cancelled")

    def get_adapter(self, match_id: str, seat_id: str) -> SeatAdapter | None:
        return self._adapters.get(match_id, {}).get(seat_id)

    async def replace_adapter(
        self,
        match_id: str,
        seat_id: str,
        new_adapter_type: AdapterType,
        new_config: dict[str, Any],
        new_seat_token: str,
        callbacks: AdapterCallbacks,
        current_packet: TurnPacket | None = None,
    ) -> SeatAdapter:
        old = self._adapters.get(match_id, {}).get(seat_id)
        if old is not None:
            await old.unbind()
        adapter = _FallbackSeatAdapter(new_adapter_type, callbacks)
        await adapter.bind(match_id, seat_id, new_seat_token, new_config)
        self._adapters.setdefault(match_id, {})[seat_id] = adapter
        self._mailboxes.setdefault(match_id, {})[seat_id] = _Mailbox()
        if current_packet is not None:
            await adapter.on_turn_open(current_packet)
            self.notify_seat(match_id, seat_id, "turn_open")
        return adapter

    async def dispatch_turn_open(self, match_id: str, seat_id: str, packet: TurnPacket) -> None:
        adapter = self._adapters.get(match_id, {}).get(seat_id)
        if adapter is not None:
            await adapter.on_turn_open(packet)
        self.notify_seat(match_id, seat_id, "turn_open")

    async def dispatch_turn_cancelled(self, match_id: str, seat_id: str, turn_token: str, reason: str) -> None:
        adapter = self._adapters.get(match_id, {}).get(seat_id)
        if adapter is not None:
            await adapter.on_turn_cancelled(turn_token, reason)
        self.notify_seat(match_id, seat_id, "state_change")

    async def dispatch_seat_exited(self, match_id: str, seat_id: str, summary: dict[str, Any]) -> None:
        adapter = self._adapters.get(match_id, {}).get(seat_id)
        if adapter is not None:
            await adapter.on_seat_exited(summary)
        self.notify_seat(match_id, seat_id, "exited")

    async def dispatch_match_paused(self, match_id: str, reason: str = "") -> None:
        for adapter in self._adapters.get(match_id, {}).values():
            await adapter.on_turn_cancelled("", reason or "paused")
            if adapter._presence.state != SeatPresenceState.ELIMINATED:
                adapter._presence.state = SeatPresenceState.PAUSED
        self.notify_all_seats(match_id, "paused")

    async def dispatch_match_resumed(self, match_id: str) -> None:
        self.notify_all_seats(match_id, "state_change")

    async def dispatch_match_ended(self, match_id: str, summary: dict[str, Any]) -> None:
        for adapter in self._adapters.get(match_id, {}).values():
            await adapter.on_match_ended(summary)
        self.notify_all_seats(match_id, "match_ended")

    async def dispatch_epoch_boundary(self, match_id: str, prev_phase: str, next_phase: str) -> None:
        return None

    async def nudge_seat(
        self,
        match_id: str,
        seat_id: str,
        current_packet: TurnPacket | None = None,
    ) -> dict[str, Any]:
        adapter = self._adapters.get(match_id, {}).get(seat_id)
        if adapter is not None and current_packet is not None:
            await adapter.on_turn_open(current_packet)
        self.notify_seat(match_id, seat_id, "turn_open")
        return {"nudged": True, "seat_id": seat_id}

    def get_presence(self, match_id: str, seat_id: str) -> SeatPresenceSnapshot | None:
        adapter = self._adapters.get(match_id, {}).get(seat_id)
        return adapter.get_presence() if adapter else None

    def get_all_presences(self, match_id: str) -> dict[str, SeatPresenceSnapshot]:
        return {sid: a.get_presence() for sid, a in self._adapters.get(match_id, {}).items()}

    async def mark_seat_joined(
        self,
        match_id: str,
        seat_id: str,
        client_label: str | None = None,
    ) -> SeatPresenceSnapshot:
        adapter = self._adapters[match_id][seat_id]
        if adapter._presence.state in (SeatPresenceState.UNCLAIMED, SeatPresenceState.DISCONNECTED):
            adapter._presence.state = SeatPresenceState.READY
        adapter._presence.last_heartbeat_ms = _now_ms()
        return adapter.get_presence()

    async def wait_for_signal(self, match_id: str, seat_id: str, timeout_sec: float) -> str:
        mb = self._mailboxes.setdefault(match_id, {}).setdefault(seat_id, _Mailbox())
        mb.event.clear()
        try:
            await asyncio.wait_for(mb.event.wait(), timeout=timeout_sec)
            return mb.last_signal
        except asyncio.TimeoutError:
            return "timeout"

    def notify_seat(self, match_id: str, seat_id: str, signal: str = "state_change") -> None:
        mb = self._mailboxes.get(match_id, {}).get(seat_id)
        if mb is not None:
            mb.notify(signal)

    def notify_all_seats(self, match_id: str, signal: str = "state_change") -> None:
        for mb in self._mailboxes.get(match_id, {}).values():
            mb.notify(signal)

    def mark_seat_thinking(self, match_id: str, seat_id: str) -> None:
        adapter = self._adapters.get(match_id, {}).get(seat_id)
        if adapter is not None:
            adapter._presence.state = SeatPresenceState.THINKING
            adapter._presence.thinking_since_ms = _now_ms()
            adapter._presence.last_heartbeat_ms = _now_ms()

    def mark_seat_submitted(self, match_id: str, seat_id: str) -> None:
        adapter = self._adapters.get(match_id, {}).get(seat_id)
        if adapter is not None:
            adapter._presence.state = SeatPresenceState.SUBMITTED
            adapter._presence.last_heartbeat_ms = _now_ms()

    def mark_seat_disconnected(self, match_id: str, seat_id: str) -> None:
        adapter = self._adapters.get(match_id, {}).get(seat_id)
        if adapter is not None and adapter._presence.state not in (
            SeatPresenceState.ELIMINATED,
            SeatPresenceState.PAUSED,
        ):
            adapter._presence.state = SeatPresenceState.DISCONNECTED


def load_adapter_factories(
    settings: Settings,
) -> tuple[KeyVaultProtocol, PromptGeneratorProtocol, SeatManagerProtocol]:
    """Import real adapter factories from `server.adapters`, falling back cleanly if absent."""
    try:
        import server.adapters as adapters_pkg  # type: ignore[import-not-found]

        kv_fn = getattr(adapters_pkg, "create_key_vault", None)
        pg_fn = getattr(adapters_pkg, "create_prompt_generator", None)
        sm_fn = getattr(adapters_pkg, "create_seat_manager", None)
        if callable(kv_fn) and callable(pg_fn) and callable(sm_fn):
            key_vault = kv_fn(settings)
            prompt_gen = pg_fn(settings)
            seat_mgr = sm_fn(settings, key_vault)
            return key_vault, prompt_gen, seat_mgr
    except ImportError:
        pass
    key_vault = FallbackKeyVault(settings)
    prompt_gen = FallbackPromptGenerator(settings)
    seat_mgr = FallbackSeatManager(settings, key_vault)
    return key_vault, prompt_gen, seat_mgr
