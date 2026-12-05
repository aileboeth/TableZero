"""TableZero FastAPI application assembly, WebSocket endpoint, log redaction, SPA hosting & CLI launch."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, IO

import uvicorn
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from server.api.deps import (
    AppContext,
    is_loopback_host,
    is_token_handout_allowed,
    is_valid_host_header,
    is_valid_ws_origin,
    resolve_request_base_url,
)
from server.api.routes_god import router as god_router
from server.api.routes_lobby import router as lobby_router
from server.api.routes_replay import router as replay_router
from server.api.routes_seat import router as seat_router
from server.api.ws_hub import WsHub
from server.config import Settings, load_settings
from server.core._fallback_adapters import load_adapter_factories
from server.core.errors import ArenaError
from server.core.match_manager import MatchManager
from server.core.models import DomainEvent, WsFrameType
from server.core.registry import PluginRegistry
from server.core.replay import ReplayEngine
from server.storage.event_log import EventLogStore
from server.storage.sqlite_store import SqliteStore

logger = logging.getLogger("tablezero.server")

# Secret / token redaction patterns (P1-5: masks token=, Authorization, sk-, xai-, AIza, gt_, st_)
_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(token=)[^&\s\"'<>]+", re.IGNORECASE), r"\1***"),
    (
        re.compile(
            r"((?:authorization|x-api-key|x-god-token|x-seat-token)\s*[:=]\s*(?:bearer\s+)?)\S+",
            re.IGNORECASE,
        ),
        r"\1***",
    ),
    (re.compile(r"\b(?:sk|xai)-[A-Za-z0-9_\-]{8,}\b"), "***"),
    (re.compile(r"\bAIza[A-Za-z0-9_\-]{12,}\b"), "***"),
    (re.compile(r"\b(?:gt|st)_[0-9a-fA-F]{12,}\b"), "***"),
]


def redact_secrets(text: str) -> str:
    """Mask query tokens, API keys, and auth headers before logging."""
    result = text
    for pattern, repl in _SECRET_PATTERNS:
        result = pattern.sub(repl, result)
    return result


class SecretRedactingLogFilter(logging.Filter):
    """Logging filter attached to uvicorn & app loggers to guarantee zero secret leakage."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = redact_secrets(rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


class RedactingFormatter(logging.Formatter):
    """Formatter that guarantees secrets are redacted across message and exception tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record))


_REDACT_LOGGERS = (
    "tablezero",
    "server",
    "uvicorn",
    "uvicorn.access",
    "uvicorn.error",
)

# uvicorn.error propagates to uvicorn by default, so attaching only to uvicorn avoids duplicate lines.
_FILE_LOGGERS = (
    "tablezero",
    "server",
    "uvicorn",
    "uvicorn.access",
)


def install_log_redaction() -> None:
    filt = SecretRedactingLogFilter()
    for logger_name in ("", *_REDACT_LOGGERS):
        lg = logging.getLogger(logger_name)
        if not any(isinstance(f, SecretRedactingLogFilter) for f in lg.filters):
            lg.addFilter(filt)


def attach_file_logging(log_path: Path) -> RotatingFileHandler:
    """Attach a UTF-8 rotating file handler (5MB x 5) with secret redaction."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        filename=str(log_path),
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
        delay=True,
    )
    handler.setLevel(logging.INFO)
    handler.setFormatter(
        RedactingFormatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    handler.addFilter(SecretRedactingLogFilter())

    for logger_name in _FILE_LOGGERS:
        lg = logging.getLogger(logger_name)
        if lg.level == logging.NOTSET or lg.level > logging.INFO:
            lg.setLevel(logging.INFO)
        lg.addHandler(handler)
    return handler


def detach_file_logging(handler: RotatingFileHandler | None) -> None:
    """Cleanly detach and close a rotating file handler (prevents Windows file locks)."""
    if handler is None:
        return
    for logger_name in _FILE_LOGGERS:
        logging.getLogger(logger_name).removeHandler(handler)
    try:
        handler.flush()
    except Exception:
        pass
    try:
        handler.close()
    except Exception:
        pass


class InstanceLockError(RuntimeError):
    """Raised when another TableZero server already owns the same data directory."""


class DataDirInstanceLock:
    """OS-level non-blocking exclusive lock preventing two servers from sharing one data_dir."""

    def __init__(self, lock_path: Path, meta_path: Path, *, host: str, port: int) -> None:
        self.lock_path = lock_path
        self.meta_path = meta_path
        self.host = host
        self.port = port
        self._fh: IO[bytes] | None = None

    def acquire(self) -> None:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.lock_path, "a+b")
        try:
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            fh.close()
            detail = self._describe_existing_owner()
            raise InstanceLockError(
                f"Another TableZero server is already running for data directory '{self.lock_path.parent}'{detail}. "
                "Stop the existing server first (or run scripts/start.ps1 -Restart), "
                "or set TABLEZERO_DATA_DIR to a separate directory."
            ) from exc

        self._fh = fh
        meta = {
            "pid": os.getpid(),
            "host": self.host,
            "port": self.port,
            "url": f"http://{self.host}:{self.port}",
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            self.meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        except OSError:
            pass

    def release(self) -> None:
        if self._fh is None:
            return
        fh = self._fh
        self._fh = None
        try:
            self.meta_path.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                fh.close()
            except OSError:
                pass

    def _describe_existing_owner(self) -> str:
        if not self.meta_path.is_file():
            return ""
        try:
            meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
            pid = meta.get("pid")
            url = meta.get("url")
            parts = []
            if pid:
                parts.append(f"PID {pid}")
            if url:
                parts.append(str(url))
            return f" ({', '.join(parts)})" if parts else ""
        except Exception:
            return ""


def find_available_port(
    host: str = "127.0.0.1",
    start: int = 8765,
    end: int = 8775,
) -> int:
    """Probe TCP ports in [start, end] and return the first bindable port."""
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No available port found in range {host}:{start}-{end}.")


class _LoopbackHostGuardMiddleware:
    """Outermost ASGI guard blocking DNS-rebinding Host headers & cross-origin WS upgrades."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        scope_type = scope.get("type")
        if scope_type not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        client_tuple = scope.get("client")
        client_host = str(client_tuple[0]) if client_tuple else None
        raw_headers: list[tuple[bytes, bytes]] = scope.get("headers") or []

        host_values: list[str] = []
        origin_values: list[str] = []
        decode_error = False
        for k, v in raw_headers:
            k_low = k.lower()
            if k_low == b"host":
                try:
                    host_values.append(v.decode("latin-1"))
                except UnicodeDecodeError:
                    decode_error = True
            elif k_low == b"origin":
                try:
                    origin_values.append(v.decode("latin-1"))
                except UnicodeDecodeError:
                    decode_error = True

        host_ok = (
            not decode_error
            and len(host_values) == 1
            and is_valid_host_header(host_values[0], client_host=client_host)
        )
        if not host_ok:
            if scope_type == "http":
                resp = JSONResponse(
                    status_code=400,
                    content={
                        "error_code": "ERR_INVALID_HOST",
                        "message": "Invalid Host header: only local loopback (127.0.0.1, localhost, [::1]) is allowed.",
                    },
                )
                await resp(scope, receive, send)
                return
            ws = WebSocket(scope, receive, send)
            await ws.close(code=4003, reason="Invalid Host header")
            return

        if scope_type == "websocket" and origin_values:
            origin_ok = len(origin_values) == 1 and is_valid_ws_origin(
                origin_values[0],
                client_host=client_host,
            )
            if not origin_ok:
                ws = WebSocket(scope, receive, send)
                await ws.close(code=4003, reason="Invalid WebSocket Origin")
                return

        await self.app(scope, receive, send)


def create_app(
    settings: Settings | None = None,
    *,
    registry: PluginRegistry | None = None,
) -> FastAPI:
    """Build and wire the full TableZero FastAPI application."""
    cfg = settings or load_settings()
    cfg.ensure_directories()
    install_log_redaction()

    plugin_registry = registry or PluginRegistry()
    if not plugin_registry.list_game_ids():
        plugin_registry.discover()

    store = SqliteStore(cfg.db_path)
    event_log = EventLogStore(cfg.matches_dir)
    ws_hub = WsHub()
    key_vault, prompt_generator, seat_manager = load_adapter_factories(cfg)

    match_manager = MatchManager(
        registry=plugin_registry,
        store=store,
        event_log=event_log,
        seat_manager=seat_manager,
        ws_hub=ws_hub,
        settings=cfg,
        prompt_generator=prompt_generator,
    )
    replay_engine = ReplayEngine(
        registry=plugin_registry,
        store=store,
        event_log=event_log,
        settings=cfg,
    )

    ctx = AppContext(
        settings=cfg,
        registry=plugin_registry,
        store=store,
        event_log=event_log,
        key_vault=key_vault,
        prompt_generator=prompt_generator,
        seat_manager=seat_manager,
        ws_hub=ws_hub,
        match_manager=match_manager,
        replay_engine=replay_engine,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        file_handler = attach_file_logging(cfg.server_log_path)
        instance_lock = DataDirInstanceLock(
            cfg.instance_lock_path,
            cfg.instance_meta_path,
            host=cfg.host,
            port=cfg.port,
        )
        connected = False
        try:
            instance_lock.acquire()
            logger.info("TableZero server starting (log=%s)", cfg.server_log_path)
            await store.connect()
            connected = True
            recovered = await match_manager.startup_recover()
            if recovered:
                logger.info("Crash recovery safely paused %d match(es).", len(recovered))
            yield
        finally:
            logger.info("TableZero server shutting down.")
            await match_manager.shutdown()
            if connected:
                await store.close()
            instance_lock.release()
            detach_file_logging(file_handler)

    app = FastAPI(
        title="TableZero Arena",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.ctx = ctx

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.dev_cors_origins,
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def redacting_access_middleware(request: Request, call_next: Any) -> Response:
        raw_target = str(request.url.path)
        if request.url.query:
            raw_target = f"{raw_target}?{request.url.query}"
        safe_target = redact_secrets(raw_target)
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled error on %s %s", request.method, safe_target)
            raise
        if response.status_code >= 500:
            logger.error("%s %s -> %d", request.method, safe_target, response.status_code)
        else:
            logger.info("%s %s -> %d", request.method, safe_target, response.status_code)
        return response

    # Registered after CORSMiddleware & redacting_access_middleware so it wraps outermost
    app.add_middleware(_LoopbackHostGuardMiddleware)

    @app.exception_handler(ArenaError)
    async def arena_error_handler(_request: Request, exc: ArenaError) -> JSONResponse:
        if exc.http_status >= 500:
            logger.error("ArenaError %s (%d): %s", exc.error_code.value, exc.http_status, exc.message)
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())

    # Health check (clean, zero secrets leaked)
    @app.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        return {
            "ok": True,
            "status": "ok",
            "version": "0.1.0",
            "base_url": resolve_request_base_url(request, cfg),
            "cli_path": str(cfg.cli_script_path),
            "log_file": str(cfg.server_log_path),
            "games_count": len(plugin_registry.list_game_ids()),
            "games": plugin_registry.list_game_ids(),
        }

    # REST routers
    app.include_router(lobby_router)
    app.include_router(seat_router)
    app.include_router(god_router)
    app.include_router(replay_router)

    # WebSocket live/spectator/human endpoint
    @app.websocket("/ws/matches/{match_id}")
    async def match_ws_endpoint(
        websocket: WebSocket,
        match_id: str,
        role: str = "god",
        token: str = "",
        last_seq: int = 0,
    ) -> None:
        client_host = websocket.client.host if websocket.client else None
        if not is_valid_host_header(websocket.headers.get("host"), client_host=client_host):
            await websocket.close(code=4003, reason="Invalid Host header")
            return
        if not is_valid_ws_origin(websocket.headers.get("origin"), client_host=client_host):
            await websocket.close(code=4003, reason="Invalid WebSocket Origin")
            return

        if role not in ("god", "seat"):
            await websocket.close(code=4003, reason="Invalid role")
            return

        if role == "god":
            if not is_loopback_host(client_host):
                await websocket.close(code=4003, reason="God WS restricted to 127.0.0.1")
                return
            if not token or token != cfg.god_token:
                code = 4003 if token.startswith("st_") else 4001
                await websocket.close(code=code, reason="Invalid god_token")
                return
            try:
                actor = await match_manager.get_actor(match_id)
            except ArenaError:
                await websocket.close(code=4004, reason="Match not found")
                return
            seat_id: str | None = None
        else:
            if not token:
                await websocket.close(code=4001, reason="Missing seat_token")
                return
            try:
                actor = await match_manager.get_actor(match_id)
            except ArenaError:
                await websocket.close(code=4004, reason="Match not found")
                return
            seat = actor.resolve_seat_by_token(token)
            if seat is None:
                await websocket.close(code=4001, reason="Invalid seat_token")
                return
            seat_id = seat.seat_id

        await websocket.accept()
        client = ws_hub.register(websocket, match_id, role=role, seat_id=seat_id)  # type: ignore[arg-type]
        try:
            snap_payload, missed_events, missed_thoughts = await actor.build_ws_snapshot(
                role=role,
                seat_id=seat_id,
                last_seq=max(0, int(last_seq)),
            )
            await ws_hub.send_snapshot_full(
                client,
                snap_payload,
                seq=int(snap_payload.get("last_event_seq", 0)),
            )

            # Catch-up missed events after last_seq
            for ev in missed_events:
                if isinstance(ev, DomainEvent):
                    frame = ws_hub._build_frame(
                        WsFrameType.EVENT_APPENDED,
                        match_id,
                        {"event": ev.model_dump(mode="json")},
                        seq=ev.event_seq,
                    )
                    await ws_hub.send_to_client(client, frame)

            if role == "god":
                for th in missed_thoughts:
                    frame = ws_hub._build_frame(
                        WsFrameType.THOUGHT_EMITTED,
                        match_id,
                        {
                            "event_seq": th.get("event_seq", 0),
                            "round_no": th.get("round_no", 0),
                            "phase_id": th.get("phase_id", ""),
                            "turn_seq": th.get("turn_seq", 0),
                            "seat_id": th.get("seat_id", ""),
                            "inner_thought": th.get("inner_thought", ""),
                            "thought": th.get("thought", th.get("inner_thought", "")),
                            "reasoning_text": th.get("reasoning_text"),
                            "mental_model": th.get("mental_model"),
                            "timestamp": th.get("timestamp", ""),
                        },
                        seq=int(th.get("event_seq", 0)),
                    )
                    await ws_hub.send_to_client(client, frame)

            # Keepalive receive loop
            while True:
                raw_msg = await websocket.receive_text()
                try:
                    msg = json.loads(raw_msg)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and msg.get("type") == "ping":
                    await ws_hub.send_to_client(client, {"frame_type": "pong", "type": "pong"})
        except WebSocketDisconnect:
            pass
        finally:
            ws_hub.unregister(client)

    # Single-port SPA static hosting (`web/dist`) with loopback god_token injection
    _mount_spa_routes(app, cfg)

    return app


def _mount_spa_routes(app: FastAPI, cfg: Settings) -> None:
    dist_dir = cfg.web_dist_dir
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

    def _render_index_html(request: Request) -> Response:
        index_file = dist_dir / "index.html"
        if not index_file.is_file():
            return HTMLResponse(
                content=(
                    "<html><body style='background:#FAF9F5;color:#141413;font-family:system-ui,sans-serif;padding:40px;line-height:1.6;'>"
                    "<h2>TableZero Backend Online (Headless API Mode)</h2>"
                    "<p>Frontend bundle is detached (not found at <code>web/dist/index.html</code> or <code>TABLEZERO_WEB_DIST</code>).</p>"
                    "<ul>"
                    "<li>Interactive API Docs: <a style='color:#C6613F' href='/docs'>/docs</a></li>"
                    "<li>OpenAPI Schema: <a style='color:#C6613F' href='/openapi.json'>/openapi.json</a></li>"
                    "<li>Health Check: <a style='color:#C6613F' href='/health'>/health</a></li>"
                    "<li>Local Bootstrap (<code>god_token</code>): <a style='color:#C6613F' href='/api/v1/bootstrap'>/api/v1/bootstrap</a></li>"
                    "<li>Registered Games: <a style='color:#C6613F' href='/api/v1/games'>/api/v1/games</a></li>"
                    "</ul>"
                    "<p>Other local pages may call the public API via CORS, but the god token is only handed to this server's own pages (and the Vite dev server on :5173). "
                    "Build your frontend into <code>web/dist/</code> (or set <code>TABLEZERO_WEB_DIST</code>) for single-port hosting.</p>"
                    "</body></html>"
                ),
                status_code=200,
            )
        html_text = index_file.read_text(encoding="utf-8")
        client_host = request.client.host if request.client else None
        if (
            is_loopback_host(client_host)
            and is_valid_host_header(request.headers.get("host"), client_host=client_host)
            and is_token_handout_allowed(request, cfg)
        ):
            token_js = json.dumps(cfg.god_token)
            inject = f"<script>window.__TABLEZERO_GOD_TOKEN__={token_js};</script>"
            if "</head>" in html_text:
                html_text = html_text.replace("</head>", f"{inject}</head>", 1)
            else:
                html_text = inject + html_text
        return HTMLResponse(
            content=html_text,
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/", include_in_schema=False)
    async def spa_root(request: Request) -> Response:
        return _render_index_html(request)

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str, request: Request) -> Response:
        if full_path.startswith(("api/", "ws/", "health", "docs", "openapi.json", "redoc")):
            return JSONResponse(status_code=404, content={"error_code": "ERR_NOT_FOUND", "message": "Not found."})
        candidate = (dist_dir / full_path).resolve()
        if dist_dir.is_dir() and candidate.is_file():
            try:
                candidate.relative_to(dist_dir.resolve())
                return Response(content=candidate.read_bytes(), media_type=_guess_media_type(candidate))
            except ValueError:
                pass
        return _render_index_html(request)


def _guess_media_type(path: Path) -> str:
    ext = path.suffix.lower()
    mapping = {
        ".js": "application/javascript; charset=utf-8",
        ".mjs": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".ico": "image/x-icon",
        ".json": "application/json; charset=utf-8",
        ".woff2": "font/woff2",
        ".html": "text/html; charset=utf-8",
    }
    return mapping.get(ext, "application/octet-stream")


def main(argv: list[str] | None = None) -> None:
    """Launch TableZero local server with automatic port probing (8765-8775)."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = argparse.ArgumentParser(description="TableZero Local Arena Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--strict-port", action="store_true", help="Fail if --port is busy instead of probing 8765-8775.")
    parser.add_argument("--reload", action="store_true")
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args(argv)

    port = args.port
    if not args.strict_port:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind((args.host, port))
        except OSError:
            port = find_available_port(args.host, start=8765, end=8775)

    os.environ["TABLEZERO_HOST"] = args.host
    os.environ["TABLEZERO_PORT"] = str(port)
    settings = load_settings(host=args.host, port=port)
    install_log_redaction()
    print(f"[TableZero] Starting on http://{settings.host}:{settings.port}")
    print(f"[TableZero] Server log: {settings.server_log_path}")

    if args.reload:
        uvicorn.run(
            "server.app:create_app",
            factory=True,
            host=settings.host,
            port=settings.port,
            reload=True,
            log_level=args.log_level,
        )
    else:
        app = create_app(settings=settings)
        uvicorn.run(
            app,
            host=settings.host,
            port=settings.port,
            log_level=args.log_level,
        )


if __name__ == "__main__":
    main()
