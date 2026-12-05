#!/usr/bin/env python3
"""TableZero zero-dependency local CLI client for autonomous AI agents.

Design invariants:
- 100% Python 3.11+ standard library (zero third-party dependencies).
- Direct loopback HTTP via urllib.request.ProxyHandler({}) — completely bypasses
  Windows system proxy (Clash/v2rayN) and HTTP_PROXY/ALL_PROXY env vars.
- Full UTF-8 I/O on stdin/stdout/stderr and JSON (ensure_ascii=False).
- Safe Windows PowerShell 5.1 payload inputs: --payload-file (utf-8-sig +
  optional --cleanup-file), --payload-b64 (pure ASCII Base64), --payload-stdin.
- Explicit credentials only (--url, --match, --seat, --token); never reads or
  writes any global ~/.arena_seat file so multiple seats run concurrently
  without cross-talk.
- Graceful handling of soft timeouts (HTTP 200 WAITING -> Exit 0), stale turn
  tokens (HTTP 409 ERR_STALE_TURN_TOKEN -> Exit 0 status="TURN_EXPIRED"),
  paused matches (HTTP 423 ERR_MATCH_PAUSED -> Exit 0 status="PAUSED"), and
  invalid actions (HTTP 422 -> Exit 2 status="INVALID_ACTION").
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT_SEC = 45
MAX_SERVER_POLL_TIMEOUT_SEC = 50
MIN_SERVER_POLL_TIMEOUT_SEC = 1
SOCKET_TIMEOUT_GRACE_SEC = 20

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INVALID_ACTION = 2


def configure_utf8_stdio() -> None:
    """Force UTF-8 encoding on stdio streams (critical on Windows)."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def build_direct_opener() -> urllib.request.OpenerDirector:
    """Create a urllib opener that ignores all system and environment proxies."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def clamp_poll_timeout(timeout: int) -> int:
    """Clamp client poll timeout into the server-accepted soft-timeout range."""
    return max(MIN_SERVER_POLL_TIMEOUT_SEC, min(int(timeout), MAX_SERVER_POLL_TIMEOUT_SEC))


def _unwrap_error_payload(raw_data: Any) -> dict[str, Any]:
    """Normalize both flat error payloads and FastAPI {'detail': ...} envelopes."""
    if not isinstance(raw_data, dict):
        return {"message": str(raw_data)}
    detail = raw_data.get("detail")
    if isinstance(detail, dict):
        merged = dict(raw_data)
        merged.pop("detail", None)
        merged.update(detail)
        return merged
    if isinstance(detail, str) and "message" not in raw_data:
        merged = dict(raw_data)
        merged["message"] = detail
        return merged
    return dict(raw_data)


def _decode_json_bytes(raw: bytes) -> Any:
    if not raw:
        return {}
    text = raw.decode("utf-8-sig", errors="replace").strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw_text": text}


@dataclass(frozen=True)
class ArenaCallResult:
    http_status: int
    exit_code: int
    body: dict[str, Any]


class LocalArenaClient:
    """Zero-proxy local HTTP client shared by cli/arena.py and cli/mcp_bridge.py."""

    def __init__(self, base_url: str) -> None:
        cleaned = base_url.strip().rstrip("/")
        if not cleaned:
            raise ValueError("base_url must not be empty")
        if not cleaned.startswith(("http://", "https://")):
            cleaned = f"http://{cleaned}"
        self.base_url = cleaned
        self._opener = build_direct_opener()

    def _seat_endpoint(self, match_id: str, seat_id: str, suffix: str) -> str:
        m = urllib.parse.quote(match_id, safe="")
        s = urllib.parse.quote(seat_id, safe="")
        return f"{self.base_url}/api/v1/matches/{m}/seats/{s}/{suffix.lstrip('/')}"

    def _request(
        self,
        method: str,
        url: str,
        seat_token: str,
        json_body: dict[str, Any] | None = None,
        socket_timeout: float = 65.0,
    ) -> ArenaCallResult:
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Authorization": f"Bearer {seat_token}",
            "X-Seat-Token": seat_token,
        }
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"

        req = urllib.request.Request(url=url, data=data, headers=headers, method=method)

        try:
            with self._opener.open(req, timeout=socket_timeout) as resp:
                status_code = int(getattr(resp, "status", 200))
                parsed = _decode_json_bytes(resp.read())
                if not isinstance(parsed, dict):
                    parsed = {"data": parsed}
                return ArenaCallResult(http_status=status_code, exit_code=EXIT_OK, body=parsed)

        except urllib.error.HTTPError as exc:
            status_code = int(exc.code)
            try:
                raw_err = exc.read()
            except Exception:
                raw_err = b""
            parsed_err = _unwrap_error_payload(_decode_json_bytes(raw_err))
            return self._translate_http_error(status_code, parsed_err)

        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            return ArenaCallResult(
                http_status=0,
                exit_code=EXIT_ERROR,
                body={
                    "status": "ERROR",
                    "error_code": "ERR_CONNECTION_FAILED",
                    "message": f"Failed to reach local TableZero server at {self.base_url}: {reason}",
                    "hint": "Verify TableZero server is running on 127.0.0.1 and the --url port is correct.",
                },
            )

    @staticmethod
    def _translate_http_error(status_code: int, payload: dict[str, Any]) -> ArenaCallResult:
        error_code = str(payload.get("error_code") or "")

        # 409 ERR_STALE_TURN_TOKEN -> gracefully translate to Exit 0 TURN_EXPIRED
        if status_code == 409 and error_code == "ERR_STALE_TURN_TOKEN":
            translated: dict[str, Any] = {
                "status": "TURN_EXPIRED",
                "error_code": "ERR_STALE_TURN_TOKEN",
                "message": payload.get("message") or payload.get("reason") or "Turn token has expired.",
            }
            for key in (
                "turn_packet",
                "latest_turn_packet",
                "match_status",
                "round_no",
                "phase_id",
                "turn_seq",
                "cursor_seq",
                "waiting_for_seats",
                "delta_events",
            ):
                if key in payload and payload[key] is not None:
                    translated[key] = payload[key]
            if "turn_packet" not in translated and "latest_turn_packet" in translated:
                translated["turn_packet"] = translated["latest_turn_packet"]
            translated.setdefault(
                "next_hint",
                "Previous turn_token expired. Inspect the latest state/turn_packet and call `act` or `wait`.",
            )
            return ArenaCallResult(http_status=status_code, exit_code=EXIT_OK, body=translated)

        # 423 ERR_MATCH_PAUSED -> do not crash the agent; instruct it to wait
        if status_code == 423 or error_code == "ERR_MATCH_PAUSED":
            translated = dict(payload)
            translated["status"] = "PAUSED"
            translated["error_code"] = error_code or "ERR_MATCH_PAUSED"
            translated.setdefault("match_status", "paused")
            translated.setdefault(
                "next_hint",
                "Match is currently paused by God controller. Call `wait` to resume waiting.",
            )
            return ArenaCallResult(http_status=status_code, exit_code=EXIT_OK, body=translated)

        # 422 Invalid action schema or illegal move -> Exit 2 INVALID_ACTION (same turn_token stays valid)
        if status_code == 422 or error_code in ("ERR_INVALID_ACTION_SCHEMA", "ERR_ILLEGAL_GAME_MOVE"):
            translated = dict(payload)
            translated["status"] = "INVALID_ACTION"
            translated["error_code"] = error_code or "ERR_ILLEGAL_GAME_MOVE"
            translated.setdefault(
                "next_hint",
                "Fix the JSON action according to reason/hint/legal_actions and retry `act` with the SAME turn_token.",
            )
            return ArenaCallResult(http_status=status_code, exit_code=EXIT_INVALID_ACTION, body=translated)

        # Other 4xx/5xx errors
        out = dict(payload)
        out.setdefault("status", "ERROR")
        out["http_status"] = status_code
        if error_code:
            out["error_code"] = error_code
        return ArenaCallResult(http_status=status_code, exit_code=EXIT_ERROR, body=out)

    def join(
        self,
        *,
        match_id: str,
        seat_id: str,
        seat_token: str,
        client_label: str | None = None,
        wait: bool = True,
        timeout: int = DEFAULT_TIMEOUT_SEC,
        adapter_type: str | None = None,
    ) -> ArenaCallResult:
        clamped = clamp_poll_timeout(timeout)
        url = self._seat_endpoint(match_id, seat_id, "join")
        body: dict[str, Any] = {
            "wait": bool(wait),
            "timeout": clamped,
        }
        if client_label:
            body["client_label"] = client_label
        if adapter_type:
            body["adapter_type"] = adapter_type
        sock_timeout = (clamped + SOCKET_TIMEOUT_GRACE_SEC) if wait else 30.0
        return self._request("POST", url, seat_token, json_body=body, socket_timeout=sock_timeout)

    def act(
        self,
        *,
        match_id: str,
        seat_id: str,
        seat_token: str,
        submission: dict[str, Any],
        wait_next: bool = True,
        timeout: int = DEFAULT_TIMEOUT_SEC,
    ) -> ArenaCallResult:
        clamped = clamp_poll_timeout(timeout)
        params = urllib.parse.urlencode(
            {
                "wait_next": "1" if wait_next else "0",
                "timeout": str(clamped),
            }
        )
        url = f"{self._seat_endpoint(match_id, seat_id, 'actions')}?{params}"
        sock_timeout = (clamped + SOCKET_TIMEOUT_GRACE_SEC) if wait_next else 30.0
        return self._request("POST", url, seat_token, json_body=submission, socket_timeout=sock_timeout)

    def wait(
        self,
        *,
        match_id: str,
        seat_id: str,
        seat_token: str,
        since_seq: int | None = None,
        timeout: int = DEFAULT_TIMEOUT_SEC,
        resync: bool = False,
    ) -> ArenaCallResult:
        clamped = clamp_poll_timeout(timeout)
        query: dict[str, str] = {"timeout": str(clamped)}
        if since_seq is not None:
            query["since_seq"] = str(int(since_seq))
        if resync:
            query["resync"] = "1"
        url = f"{self._seat_endpoint(match_id, seat_id, 'wait')}?{urllib.parse.urlencode(query)}"
        return self._request("GET", url, seat_token, socket_timeout=clamped + SOCKET_TIMEOUT_GRACE_SEC)

    def status(
        self,
        *,
        match_id: str,
        seat_id: str,
        seat_token: str,
        timeout: int = 15,
    ) -> ArenaCallResult:
        url = self._seat_endpoint(match_id, seat_id, "status")
        return self._request("GET", url, seat_token, socket_timeout=max(5.0, float(timeout)))


def _parse_json_object(raw_text: str, source_desc: str) -> dict[str, Any]:
    try:
        obj = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON from {source_desc}: {exc}") from exc
    if not isinstance(obj, dict):
        raise ValueError(f"Expected a JSON object from {source_desc}, got {type(obj).__name__}")
    return obj


def _load_submission_payload(args: argparse.Namespace) -> tuple[dict[str, Any], Path | None]:
    """Read ActionSubmission JSON from --payload-file, --payload-b64, --payload-stdin, or --payload-json."""
    cleanup_target: Path | None = None
    sources_used = sum(
        bool(x)
        for x in (
            args.payload_file,
            args.payload_b64,
            args.payload_stdin,
            args.payload_json,
        )
    )
    if sources_used > 1:
        raise ValueError(
            "Specify only one of --payload-file, --payload-b64, --payload-stdin, or --payload-json."
        )

    submission: dict[str, Any]
    if args.payload_file:
        path = Path(args.payload_file)
        if not path.is_file():
            raise ValueError(f"Payload file does not exist: {path}")
        raw_text = path.read_text(encoding="utf-8-sig")
        submission = _parse_json_object(raw_text, f"--payload-file ({path})")
        if args.cleanup_file:
            cleanup_target = path
    elif args.payload_b64:
        b64_clean = "".join(args.payload_b64.split())
        pad = (-len(b64_clean)) % 4
        if pad:
            b64_clean += "=" * pad
        try:
            decoded_bytes = base64.b64decode(b64_clean.encode("ascii"), validate=False)
        except Exception as exc:
            raise ValueError(f"Invalid Base64 in --payload-b64: {exc}") from exc
        raw_text = decoded_bytes.decode("utf-8-sig")
        submission = _parse_json_object(raw_text, "--payload-b64")
    elif args.payload_stdin:
        buf = getattr(sys.stdin, "buffer", None)
        if buf is not None:
            raw_text = buf.read().decode("utf-8-sig", errors="replace")
        else:
            raw_text = sys.stdin.read()
        submission = _parse_json_object(raw_text, "--payload-stdin")
    elif args.payload_json:
        submission = _parse_json_object(args.payload_json, "--payload-json")
    else:
        submission = {}

    # Optional CLI field overrides (handy for scripted usage or quick recovery)
    if args.turn_token is not None:
        submission["turn_token"] = args.turn_token
    if args.ack_seq is not None:
        submission["ack_seq"] = args.ack_seq
    if args.action_type is not None:
        submission["action_type"] = args.action_type
    if args.inner_thought is not None:
        submission["inner_thought"] = args.inner_thought
    if args.spectator_note is not None:
        submission["spectator_note"] = args.spectator_note

    # Validate minimal required ActionSubmission fields before hitting the server
    if not submission.get("turn_token"):
        raise ValueError("ActionSubmission requires non-empty 'turn_token'.")
    if not submission.get("action_type"):
        raise ValueError("ActionSubmission requires non-empty 'action_type'.")
    if "payload" not in submission or submission["payload"] is None:
        submission["payload"] = {}
    elif not isinstance(submission["payload"], dict):
        raise ValueError("ActionSubmission 'payload' must be a JSON object.")

    return submission, cleanup_target


def _add_common_auth_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--url",
        required=True,
        help="Local TableZero server URL, e.g. http://127.0.0.1:8765",
    )
    parser.add_argument("--match", required=True, dest="match_id", help="Match ID")
    parser.add_argument("--seat", required=True, dest="seat_id", help="Seat ID (e.g. seat_1)")
    parser.add_argument("--token", required=True, dest="seat_token", help="Seat token (st_...)")
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output with indentation (default is compact UTF-8 JSON to save tokens)",
    )


def _parse_bool_flag(value: str | int | bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    lowered = str(value).strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise argparse.ArgumentTypeError(f"Expected boolean or 0/1, got: {value!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arena.py",
        description="TableZero local CLI client (stdlib-only, zero-proxy, full UTF-8).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # join
    p_join = sub.add_parser("join", help="Claim a seat and wait for match start / first turn.")
    _add_common_auth_args(p_join)
    p_join.add_argument("--client-label", default=None, help="Client display label, e.g. Claude-Code")
    p_join.add_argument("--adapter-type", default=None, help="Optional adapter tag (default: cli)")
    p_join.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SEC,
        help=f"Soft-timeout seconds (1..{MAX_SERVER_POLL_TIMEOUT_SEC}, default: {DEFAULT_TIMEOUT_SEC})",
    )
    wait_grp = p_join.add_mutually_exclusive_group()
    wait_grp.add_argument("--wait", dest="wait", action="store_true", default=True, help="Wait for first turn (default)")
    wait_grp.add_argument("--no-wait", dest="wait", action="store_false", help="Return immediately after joining")

    # act (alias: play)
    p_act = sub.add_parser(
        "act",
        aliases=["play"],
        help="Submit an ActionSubmission JSON and wait for the next turn.",
    )
    _add_common_auth_args(p_act)
    p_act.add_argument(
        "--payload-file",
        default=None,
        help="UTF-8 JSON file containing ActionSubmission (Windows PowerShell zero-mojibake preferred)",
    )
    p_act.add_argument(
        "--cleanup-file",
        action="store_true",
        help="Delete --payload-file after reading and submitting",
    )
    p_act.add_argument(
        "--payload-b64",
        default=None,
        help="Base64-encoded UTF-8 JSON ActionSubmission (pure ASCII, immune to PowerShell codepage)",
    )
    p_act.add_argument(
        "--payload-stdin",
        action="store_true",
        help="Read UTF-8 JSON ActionSubmission from stdin",
    )
    p_act.add_argument(
        "--payload-json",
        default=None,
        help="Inline JSON string (recommended for ASCII or Bash only)",
    )
    p_act.add_argument("--turn-token", default=None, help="Override turn_token in payload")
    p_act.add_argument("--ack-seq", type=int, default=None, help="Override ack_seq in payload")
    p_act.add_argument("--action-type", default=None, help="Override action_type in payload")
    p_act.add_argument("--inner-thought", default=None, help="Override inner_thought in payload")
    p_act.add_argument("--spectator-note", default=None, help="Override spectator_note (in-character spectator commentary)")
    p_act.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SEC,
        help=f"Soft-timeout seconds when waiting (1..{MAX_SERVER_POLL_TIMEOUT_SEC}, default: {DEFAULT_TIMEOUT_SEC})",
    )
    act_wait_grp = p_act.add_mutually_exclusive_group()
    act_wait_grp.add_argument(
        "--wait",
        dest="wait_next",
        action="store_true",
        default=True,
        help="Wait for next turn on the same HTTP call (default)",
    )
    act_wait_grp.add_argument(
        "--no-wait",
        dest="wait_next",
        action="store_false",
        help="Submit action and return immediately without waiting",
    )

    # wait
    p_wait = sub.add_parser("wait", help="Long-poll until your turn, soft-timeout WAITING, or match end.")
    _add_common_auth_args(p_wait)
    p_wait.add_argument(
        "--since-seq",
        type=int,
        default=None,
        help="Explicitly ACK all events up to this cursor_seq",
    )
    p_wait.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SEC,
        help=f"Soft-timeout seconds (1..{MAX_SERVER_POLL_TIMEOUT_SEC}, default: {DEFAULT_TIMEOUT_SEC})",
    )
    p_wait.add_argument(
        "--resync",
        nargs="?",
        const=True,
        default=False,
        type=_parse_bool_flag,
        help="Request full state + rules + role card resync (supports `--resync` or `--resync 1`)",
    )

    # status
    p_status = sub.add_parser(
        "status",
        help="Non-blocking seat status snapshot (diagnostics only; never use in a polling loop).",
    )
    _add_common_auth_args(p_status)
    p_status.add_argument("--timeout", type=int, default=15, help="HTTP timeout in seconds (default: 15)")

    return parser


def _emit_json(data: dict[str, Any], *, pretty: bool = False) -> None:
    if pretty:
        text = json.dumps(data, ensure_ascii=False, indent=2)
    else:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    pretty = bool(getattr(args, "pretty", False))

    try:
        client = LocalArenaClient(args.url)
    except ValueError as exc:
        _emit_json({"status": "ERROR", "error_code": "ERR_INVALID_ARGS", "message": str(exc)}, pretty=pretty)
        return EXIT_ERROR

    if args.command == "join":
        res = client.join(
            match_id=args.match_id,
            seat_id=args.seat_id,
            seat_token=args.seat_token,
            client_label=args.client_label,
            wait=args.wait,
            timeout=args.timeout,
            adapter_type=args.adapter_type,
        )
        _emit_json(res.body, pretty=pretty)
        return res.exit_code

    if args.command in ("act", "play"):
        cleanup_target: Path | None = None
        try:
            submission, cleanup_target = _load_submission_payload(args)
        except ValueError as exc:
            _emit_json(
                {
                    "status": "INVALID_ACTION",
                    "error_code": "ERR_INVALID_ACTION_SCHEMA",
                    "reason": str(exc),
                    "next_hint": "Provide valid ActionSubmission UTF-8 JSON via --payload-file, --payload-b64, or --payload-stdin.",
                },
                pretty=pretty,
            )
            return EXIT_INVALID_ACTION

        try:
            res = client.act(
                match_id=args.match_id,
                seat_id=args.seat_id,
                seat_token=args.seat_token,
                submission=submission,
                wait_next=args.wait_next,
                timeout=args.timeout,
            )
        finally:
            if cleanup_target is not None:
                try:
                    os.unlink(cleanup_target)
                except OSError:
                    pass

        _emit_json(res.body, pretty=pretty)
        return res.exit_code

    if args.command == "wait":
        res = client.wait(
            match_id=args.match_id,
            seat_id=args.seat_id,
            seat_token=args.seat_token,
            since_seq=args.since_seq,
            timeout=args.timeout,
            resync=bool(args.resync),
        )
        _emit_json(res.body, pretty=pretty)
        return res.exit_code

    if args.command == "status":
        res = client.status(
            match_id=args.match_id,
            seat_id=args.seat_id,
            seat_token=args.seat_token,
            timeout=args.timeout,
        )
        _emit_json(res.body, pretty=pretty)
        return res.exit_code

    _emit_json({"status": "ERROR", "message": f"Unknown command: {args.command}"}, pretty=pretty)
    return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
