"""Platform configuration for TableZero (local-first, zero external infra)."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from pydantic import BaseModel, Field


def _parse_env_file(path: Path) -> dict[str, str]:
    """Minimal .env parser (no extra dependency required)."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError:
        return values
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def _default_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


class Settings(BaseModel):
    """Runtime settings for the TableZero server."""

    project_root: Path = Field(default_factory=_default_project_root)
    host: str = "127.0.0.1"
    port: int = 8765
    port_scan_min: int = 8765
    port_scan_max: int = 8775

    data_dir: Path | None = None
    web_dist_override: Path | None = None
    god_token: str = Field(default_factory=lambda: f"gt_{secrets.token_hex(16)}")
    upstream_proxy: str | None = None

    # Timeout hierarchy: poll (45s); API/turn defaults 0 = unlimited while actively streaming
    # (API adapter enforces ttft_timeout_sec=150s & stream_idle_timeout_sec=90s; explicit >0 caps apply;
    # CLI / MCP seats fall back to default_external_turn_timeout_sec=300s when default_turn_timeout_sec=0)
    default_poll_timeout_sec: int = 45
    max_poll_timeout_sec: int = 50
    default_api_timeout_sec: int = 0
    default_turn_timeout_sec: int = 0
    default_external_turn_timeout_sec: int = 300
    max_total_turns: int = 300
    max_consecutive_system_steps: int = 16

    dev_cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8765",
            "http://localhost:8765",
        ]
    )

    # Extra env entries loaded from .env and .env.local (never logged or serialized to DB)
    env_file_values: dict[str, str] = Field(default_factory=dict, repr=False, exclude=True)

    @property
    def resolved_data_dir(self) -> Path:
        return self.data_dir if self.data_dir is not None else (self.project_root / "data")

    @property
    def db_path(self) -> Path:
        return self.resolved_data_dir / "arena.db"

    @property
    def matches_dir(self) -> Path:
        return self.resolved_data_dir / "matches"

    @property
    def exports_dir(self) -> Path:
        return self.resolved_data_dir / "exports"

    @property
    def logs_dir(self) -> Path:
        return self.resolved_data_dir / "logs"

    @property
    def server_log_path(self) -> Path:
        return self.logs_dir / "server.log"

    @property
    def instance_lock_path(self) -> Path:
        return self.resolved_data_dir / "server.lock"

    @property
    def instance_meta_path(self) -> Path:
        return self.resolved_data_dir / "server.instance.json"

    @property
    def lineup_presets_path(self) -> Path:
        return self.resolved_data_dir / "lineup_presets.json"

    @property
    def model_presets_path(self) -> Path:
        return self.resolved_data_dir / "model_presets.json"

    @property
    def key_vault_path(self) -> Path:
        return self.resolved_data_dir / "key_vault.json"

    @property
    def tts_config_path(self) -> Path:
        return self.resolved_data_dir / "tts_config.json"

    @property
    def web_dist_dir(self) -> Path:
        return self.web_dist_override if self.web_dist_override is not None else (self.project_root / "web" / "dist")

    @property
    def cli_script_path(self) -> Path:
        return self.project_root / "cli" / "arena.py"

    @property
    def mcp_script_path(self) -> Path:
        return self.project_root / "cli" / "mcp_bridge.py"

    @property
    def env_local_path(self) -> Path:
        return self.project_root / ".env.local"

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def ensure_directories(self) -> None:
        self.resolved_data_dir.mkdir(parents=True, exist_ok=True)
        self.matches_dir.mkdir(parents=True, exist_ok=True)
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    def get_env_value(self, key: str) -> str | None:
        """Resolve an env var with priority: .env.local/.env -> os.environ."""
        val = self.env_file_values.get(key)
        if val:
            return val
        env_val = os.environ.get(key)
        return env_val if env_val else None


def load_settings(
    *,
    project_root: Path | None = None,
    data_dir: Path | None = None,
    host: str | None = None,
    port: int | None = None,
    god_token: str | None = None,
) -> Settings:
    """Load settings from .env, .env.local, and environment variables."""
    root = project_root or _default_project_root()
    env_vals: dict[str, str] = {}
    env_vals.update(_parse_env_file(root / ".env"))
    env_vals.update(_parse_env_file(root / ".env.local"))

    def _get(name: str, default: str | None = None) -> str | None:
        if name in os.environ and os.environ[name] != "":
            return os.environ[name]
        if name in env_vals and env_vals[name] != "":
            return env_vals[name]
        return default

    resolved_host = host or _get("TABLEZERO_HOST", "127.0.0.1") or "127.0.0.1"
    resolved_port = port if port is not None else int(_get("TABLEZERO_PORT", "8765") or "8765")
    resolved_god_token = god_token or _get("TABLEZERO_GOD_TOKEN") or f"gt_{secrets.token_hex(16)}"
    resolved_proxy = _get("UPSTREAM_PROXY")
    resolved_data = data_dir
    if resolved_data is None:
        env_data = _get("TABLEZERO_DATA_DIR")
        if env_data:
            resolved_data = Path(env_data)
    env_web_dist = _get("TABLEZERO_WEB_DIST")
    resolved_web_dist = Path(env_web_dist) if env_web_dist else None

    settings = Settings(
        project_root=root,
        host=resolved_host,
        port=resolved_port,
        data_dir=resolved_data,
        web_dist_override=resolved_web_dist,
        god_token=resolved_god_token,
        upstream_proxy=resolved_proxy,
        env_file_values=env_vals,
    )
    settings.ensure_directories()
    return settings
