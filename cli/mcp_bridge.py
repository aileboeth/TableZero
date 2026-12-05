#!/usr/bin/env python3
"""TableZero lightweight stdio MCP bridge (pure Python 3.11+ stdlib).

Reuses cli/arena.py's zero-proxy LocalArenaClient so MCP-capable clients
(Claude Code, Antigravity, Codex, Cursor, etc.) can join and play TableZero
matches via native MCP tools without repeated shell command approvals or
Windows PowerShell encoding issues.

Exposed tools:
- arena_join
- arena_act_and_wait
- arena_wait
- arena_status

Multi-seat safety: every tool call explicitly accepts match_id, seat_id, and
seat_token — zero shared mutable seat state.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# Ensure sibling cli/arena.py is importable whether run as script or module
_CLI_DIR = Path(__file__).resolve().parent
if str(_CLI_DIR) not in sys.path:
    sys.path.insert(0, str(_CLI_DIR))

from arena import (  # noqa: E402
    DEFAULT_TIMEOUT_SEC,
    EXIT_OK,
    LocalArenaClient,
    configure_utf8_stdio,
)

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {
    "name": "tablezero-arena-bridge",
    "version": "1.0.0",
}

DEFAULT_BASE_URL = "http://127.0.0.1:8765"

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "arena_join",
        "description": (
            "Claim a TableZero match seat and wait for match start / first turn. "
            "Returns game_rules_static (L0 static rules) and current TurnPacket or WAITING status."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Local TableZero server URL (default: bridge default http://127.0.0.1:8765)",
                },
                "match_id": {"type": "string", "description": "Target match ID"},
                "seat_id": {"type": "string", "description": "Target seat ID (e.g. seat_1)"},
                "seat_token": {"type": "string", "description": "Seat authentication token (st_...)"},
                "client_label": {"type": "string", "description": "Optional agent display label"},
                "wait": {
                    "type": "boolean",
                    "default": True,
                    "description": "Block up to timeout seconds for first turn (default true)",
                },
                "timeout": {
                    "type": "integer",
                    "default": DEFAULT_TIMEOUT_SEC,
                    "minimum": 1,
                    "maximum": 50,
                    "description": "Soft-timeout seconds (default 45, max 50)",
                },
            },
            "required": ["match_id", "seat_id", "seat_token"],
        },
    },
    {
        "name": "arena_act_and_wait",
        "description": (
            "Submit an ActionSubmission for your current turn and (by default) block on the same "
            "request until your next turn, soft-timeout WAITING, ELIMINATED_EXIT, or MATCH_ENDED."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Local TableZero server URL"},
                "match_id": {"type": "string"},
                "seat_id": {"type": "string"},
                "seat_token": {"type": "string"},
                "turn_token": {"type": "string", "description": "Active turn_token from TurnPacket"},
                "ack_seq": {
                    "type": "integer",
                    "description": "Explicitly ACK events up to received cursor_seq",
                },
                "action_type": {"type": "string", "description": "Chosen action_type from legal_actions"},
                "payload": {
                    "type": "object",
                    "default": {},
                    "description": "Action parameters matching ActionSpec.params_schema",
                },
                "spectator_note": {
                    "type": "string",
                    "description": "Optional brief in-character tabletop broadcast commentary shown only to spectators (not a request for model reasoning)",
                },
                "inner_thought": {
                    "type": "string",
                    "description": "Legacy alias for spectator_note (optional in-character spectator commentary)",
                },
                "mental_model": {
                    "type": "object",
                    "description": "Optional structured mental model (e.g. suspicion_map), God-only",
                },
                "wait_next": {
                    "type": "boolean",
                    "default": True,
                    "description": "Wait for next turn after submitting (default true)",
                },
                "timeout": {
                    "type": "integer",
                    "default": DEFAULT_TIMEOUT_SEC,
                    "minimum": 1,
                    "maximum": 50,
                },
            },
            "required": ["match_id", "seat_id", "seat_token", "turn_token", "action_type"],
        },
    },
    {
        "name": "arena_wait",
        "description": (
            "Long-poll for your next turn after receiving WAITING or PAUSED, or resync after reconnect. "
            "Always pass since_seq = last received cursor_seq to ACK events."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "match_id": {"type": "string"},
                "seat_id": {"type": "string"},
                "seat_token": {"type": "string"},
                "since_seq": {"type": "integer", "description": "Explicitly ACK events up to this seq"},
                "timeout": {
                    "type": "integer",
                    "default": DEFAULT_TIMEOUT_SEC,
                    "minimum": 1,
                    "maximum": 50,
                },
                "resync": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, request full view + static rules + private role card",
                },
            },
            "required": ["match_id", "seat_id", "seat_token"],
        },
    },
    {
        "name": "arena_status",
        "description": (
            "Non-blocking diagnostic snapshot of your seat state. "
            "Do NOT call in a polling loop; use arena_wait or arena_act_and_wait instead."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "match_id": {"type": "string"},
                "seat_id": {"type": "string"},
                "seat_token": {"type": "string"},
            },
            "required": ["match_id", "seat_id", "seat_token"],
        },
    },
]


class ArenaMcpBridge:
    """Minimal JSON-RPC 2.0 stdio MCP server backed by LocalArenaClient."""

    def __init__(self, default_url: str = DEFAULT_BASE_URL) -> None:
        self.default_url = default_url

    def _client_for(self, args: dict[str, Any]) -> LocalArenaClient:
        url = str(args.get("url") or self.default_url)
        return LocalArenaClient(url)

    def _call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}

        def _req_str(key: str) -> str:
            val = args.get(key)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"Missing required string argument: {key}")
            return val.strip()

        client = self._client_for(args)
        match_id = _req_str("match_id")
        seat_id = _req_str("seat_id")
        seat_token = _req_str("seat_token")

        if name == "arena_join":
            res = client.join(
                match_id=match_id,
                seat_id=seat_id,
                seat_token=seat_token,
                client_label=args.get("client_label"),
                wait=bool(args.get("wait", True)),
                timeout=int(args.get("timeout", DEFAULT_TIMEOUT_SEC)),
                adapter_type="mcp",
            )
        elif name == "arena_act_and_wait":
            turn_token = _req_str("turn_token")
            action_type = _req_str("action_type")
            payload = args.get("payload")
            if payload is None:
                payload = {}
            if not isinstance(payload, dict):
                raise ValueError("Argument 'payload' must be a JSON object")
            submission: dict[str, Any] = {
                "turn_token": turn_token,
                "action_type": action_type,
                "payload": payload,
            }
            if args.get("ack_seq") is not None:
                submission["ack_seq"] = int(args["ack_seq"])
            if args.get("spectator_note") is not None:
                submission["spectator_note"] = str(args["spectator_note"])
            if args.get("inner_thought") is not None:
                submission["inner_thought"] = str(args["inner_thought"])
            if args.get("mental_model") is not None:
                if not isinstance(args["mental_model"], dict):
                    raise ValueError("Argument 'mental_model' must be a JSON object")
                submission["mental_model"] = args["mental_model"]
            res = client.act(
                match_id=match_id,
                seat_id=seat_id,
                seat_token=seat_token,
                submission=submission,
                wait_next=bool(args.get("wait_next", True)),
                timeout=int(args.get("timeout", DEFAULT_TIMEOUT_SEC)),
            )
        elif name == "arena_wait":
            since_seq = args.get("since_seq")
            res = client.wait(
                match_id=match_id,
                seat_id=seat_id,
                seat_token=seat_token,
                since_seq=int(since_seq) if since_seq is not None else None,
                timeout=int(args.get("timeout", DEFAULT_TIMEOUT_SEC)),
                resync=bool(args.get("resync", False)),
            )
        elif name == "arena_status":
            res = client.status(
                match_id=match_id,
                seat_id=seat_id,
                seat_token=seat_token,
            )
        else:
            raise KeyError(f"Unknown tool: {name}")

        text = json.dumps(res.body, ensure_ascii=False, separators=(",", ":"))
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": res.body,
            "isError": res.exit_code != EXIT_OK,
        }

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 request/notification. Returns response or None."""
        msg_id = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}

        # Notifications have no id and must not receive a response
        if msg_id is None:
            return None

        if method == "initialize":
            client_version = params.get("protocolVersion") if isinstance(params, dict) else None
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": client_version or MCP_PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {"listChanged": False},
                    },
                    "serverInfo": SERVER_INFO,
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"tools": TOOLS_SPEC},
            }

        if method == "tools/call":
            if not isinstance(params, dict):
                return self._error_response(msg_id, -32602, "Invalid params: expected object")
            tool_name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(tool_name, str):
                return self._error_response(msg_id, -32602, "Invalid params: missing tool name")
            try:
                result = self._call_tool(tool_name, arguments)
                return {"jsonrpc": "2.0", "id": msg_id, "result": result}
            except KeyError as exc:
                return self._error_response(msg_id, -32602, str(exc))
            except ValueError as exc:
                err_body = {
                    "status": "INVALID_ACTION",
                    "error_code": "ERR_INVALID_ACTION_SCHEMA",
                    "reason": str(exc),
                }
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(err_body, ensure_ascii=False)}],
                        "structuredContent": err_body,
                        "isError": True,
                    },
                }
            except Exception as exc:
                return self._error_response(msg_id, -32603, f"Internal error: {exc}")

        return self._error_response(msg_id, -32601, f"Method not found: {method}")

    @staticmethod
    def _error_response(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": code, "message": message},
        }


def run_stdio_loop(default_url: str = DEFAULT_BASE_URL) -> int:
    configure_utf8_stdio()
    bridge = ArenaMcpBridge(default_url=default_url)

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        if not isinstance(msg, dict):
            continue

        resp = bridge.handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False, separators=(",", ":")) + "\n")
            sys.stdout.flush()

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mcp_bridge.py",
        description="TableZero lightweight stdio MCP bridge (stdlib-only, zero-proxy).",
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_BASE_URL,
        help=f"Default local TableZero server URL (default: {DEFAULT_BASE_URL})",
    )
    args = parser.parse_args(argv)
    return run_stdio_loop(default_url=args.url)


if __name__ == "__main__":
    raise SystemExit(main())
