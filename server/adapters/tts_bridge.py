"""Pluggable Voice-Cloning & OpenAI-Compatible TTS Bridge for TableZero.

Persists non-secret configuration atomically at `settings.resolved_data_dir / "tts_config.json"`.
Supports three modes:
- `browser`: Frontend handles speech locally via Web Speech API (server returns HTTP 400 on /speak).
- `openai_compatible`: Proxies to `{base_url}/v1/audio/speech` (OpenAI, Kokoro-FastAPI, Edge-TTS bridges).
- `custom_clone`: Proxies to `{base_url}` with clone-friendly JSON payload (IndexTTS-2.5, Qwen3-TTS,
  CosyVoice, GPT-SoVITS HTTP wrappers).

Security invariants:
- Raw API keys are NEVER persisted to `tts_config.json`.
- `api_key_ref` is resolved on-demand via `KeyVault` (`*_API_KEY` env restriction + memory vault).
- Loopback URLs (`127.0.0.1`, `localhost`, `::1`) strictly bypass system proxies (`trust_env=False`);
  remote URLs honor `settings.upstream_proxy`.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from server.adapters.api_hosted import _is_allowed_env_key_name, _is_loopback_url
from server.core.adapter_api import KeyVaultProtocol
from server.core.errors import ArenaError, ErrorCode, UpstreamTimeoutError

if TYPE_CHECKING:
    from server.config import Settings


_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[str, threading.Lock] = {}


def _get_path_lock(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PATH_LOCKS[key] = lock
        return lock


class TtsBrowserModeError(Exception):
    """Raised when `/speak` is invoked while TTS is in browser mode or unconfigured."""


class TtsConfig(BaseModel):
    """Non-secret persisted configuration for the pluggable TTS bridge."""

    model_config = ConfigDict(extra="ignore")

    mode: Literal["browser", "openai_compatible", "custom_clone"] = "browser"
    base_url: str = ""
    api_key_ref: str = ""
    model: str = "tts-1"
    moderator_voice: str = "zh-narrator"
    default_voice: str = "alloy"
    seat_voices: dict[str, str] = Field(default_factory=dict)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    timeout_sec: float = Field(default=20.0, ge=1.0, le=120.0)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            return ""
        parsed = urlparse(cleaned)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise ValueError("TTS 'base_url' must be a valid http:// or https:// URL.")
        return cleaned

    @field_validator("api_key_ref")
    @classmethod
    def _clean_key_ref(cls, value: str) -> str:
        return (value or "").strip()

    @field_validator("model")
    @classmethod
    def _clean_model(cls, value: str) -> str:
        return (value or "").strip() or "tts-1"

    @field_validator("moderator_voice")
    @classmethod
    def _clean_moderator_voice(cls, value: str) -> str:
        return (value or "").strip() or "zh-narrator"

    @field_validator("default_voice")
    @classmethod
    def _clean_default_voice(cls, value: str) -> str:
        return (value or "").strip() or "alloy"

    @field_validator("seat_voices")
    @classmethod
    def _clean_seat_voices(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for k, v in (value or {}).items():
            ck = str(k).strip()
            cv = str(v).strip()
            if ck and cv:
                cleaned[ck] = cv
        return cleaned


def _resolve_openai_tts_url(base_url: str) -> str:
    """Resolve `{base_url}/v1/audio/speech` without doubling `/v1/audio/speech` or `/v1`."""
    cleaned = base_url.strip().rstrip("/")
    low = cleaned.lower()
    if low.endswith("/v1/audio/speech") or low.endswith("/audio/speech"):
        return cleaned
    if low.endswith("/v1"):
        return f"{cleaned}/audio/speech"
    return f"{cleaned}/v1/audio/speech"


def _resolve_audio_content_type(
    header_val: str | None,
    audio_bytes: bytes,
    default_media_type: str,
) -> str:
    raw = (header_val or "").split(";", 1)[0].strip().lower()
    if raw and raw != "application/octet-stream":
        return raw
    # Magic byte sniffing fallback for local clone servers omitting Content-Type
    if audio_bytes.startswith(b"RIFF") and audio_bytes[8:12] == b"WAVE":
        return "audio/wav"
    if audio_bytes.startswith(b"OggS"):
        return "audio/ogg"
    if audio_bytes.startswith(b"fLaC"):
        return "audio/flac"
    if audio_bytes.startswith(b"ID3") or (len(audio_bytes) >= 2 and audio_bytes[0] == 0xFF and (audio_bytes[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    return default_media_type


class TtsBridge:
    """Manages TTS configuration persistence and upstream audio synthesis requests."""

    def __init__(
        self,
        *,
        config_path: Path,
        settings: Settings | None = None,
        key_vault: KeyVaultProtocol | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config_path = config_path
        self._settings = settings
        self._key_vault = key_vault
        self._http_transport = http_transport
        self._lock = _get_path_lock(config_path)

    def load_config(self) -> TtsConfig:
        with self._lock:
            if not self.config_path.is_file():
                return TtsConfig()
            try:
                raw_text = self.config_path.read_text(encoding="utf-8")
                if not raw_text.strip():
                    return TtsConfig()
                data = json.loads(raw_text)
                if not isinstance(data, dict):
                    return TtsConfig()
                return TtsConfig.model_validate(data)
            except Exception:
                return TtsConfig()

    def save_config(self, raw: TtsConfig | dict[str, Any]) -> TtsConfig:
        cfg = raw if isinstance(raw, TtsConfig) else TtsConfig.model_validate(raw)
        # Re-dump strictly via TtsConfig schema so raw `api_key`/`inline_api_key` can NEVER reach disk
        payload = cfg.model_dump(mode="json")
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

        with self._lock:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self.config_path.parent),
                prefix=".tts_config.",
                suffix=".tmp",
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(serialized)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_name, self.config_path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        return cfg

    @staticmethod
    def resolve_voice(
        cfg: TtsConfig,
        *,
        seat_id: str | None = None,
        seat_name: str | None = None,
        kind: str | None = None,
        voice_id: str | None = None,
    ) -> str:
        """Resolve voice with precedence: voice_id -> moderator -> seat_id -> seat_name -> default."""
        if voice_id and voice_id.strip():
            return voice_id.strip()
        is_moderator = (
            (kind or "").strip().lower() == "moderator"
            or (seat_id or "").strip().lower() == "moderator"
        )
        if is_moderator and cfg.moderator_voice and cfg.moderator_voice.strip():
            return cfg.moderator_voice.strip()
        if seat_id and seat_id.strip():
            mapped = cfg.seat_voices.get(seat_id.strip())
            if mapped and mapped.strip():
                return mapped.strip()
        if seat_name and seat_name.strip():
            mapped = cfg.seat_voices.get(seat_name.strip())
            if mapped and mapped.strip():
                return mapped.strip()
        return (cfg.default_voice or "alloy").strip() or "alloy"

    def _resolve_api_key(self, cfg: TtsConfig) -> str | None:
        ref = (cfg.api_key_ref or "").strip()
        if not ref:
            return None
        resolved: str | None = None
        if self._key_vault is not None:
            resolved = self._key_vault.get_key(ref)
        else:
            raw_name = ref.split(":", 1)[1].strip() if ":" in ref else ref
            if _is_allowed_env_key_name(raw_name):
                resolved = os.environ.get(raw_name) or os.environ.get(raw_name.upper())
        if not resolved:
            raise ArenaError(
                ErrorCode.ERR_UNAUTHORIZED,
                f"TTS API key not found for ref '{ref}' (environment refs must end with _API_KEY).",
            )
        return resolved

    def _build_httpx_client(self, target_url: str, timeout_sec: float) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(
                connect=10.0,
                read=max(1.0, float(timeout_sec)),
                write=10.0,
                pool=10.0,
            ),
        }
        if self._http_transport is not None:
            kwargs["transport"] = self._http_transport

        if _is_loopback_url(target_url):
            kwargs["trust_env"] = False
        else:
            upstream = self._settings.upstream_proxy if self._settings else None
            if upstream:
                kwargs["trust_env"] = False
                kwargs["proxy"] = upstream
            else:
                kwargs["trust_env"] = True

        return httpx.AsyncClient(**kwargs)

    async def synthesize(
        self,
        *,
        text: str,
        seat_id: str | None = None,
        seat_name: str | None = None,
        kind: str = "speech",
        voice_id: str | None = None,
    ) -> tuple[bytes, str]:
        """Synthesize audio bytes from the configured remote/local TTS backend."""
        cfg = self.load_config()
        if cfg.mode == "browser" or not cfg.base_url.strip():
            raise TtsBrowserModeError("TTS backend is set to browser mode")

        clipped_text = (text or "").strip()[:500]
        if not clipped_text:
            raise TtsBrowserModeError("TTS text must not be empty")

        voice = self.resolve_voice(
            cfg,
            seat_id=seat_id,
            seat_name=seat_name,
            kind=kind,
            voice_id=voice_id,
        )
        api_key = self._resolve_api_key(cfg)

        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "audio/*, application/octet-stream",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        clean_kind = (kind or "speech").strip() or "speech"
        if cfg.mode == "openai_compatible":
            target_url = _resolve_openai_tts_url(cfg.base_url)
            body: dict[str, Any] = {
                "model": cfg.model,
                "input": clipped_text,
                "voice": voice,
                "speed": cfg.speed,
                "response_format": "mp3",
            }
            default_media_type = "audio/mpeg"
        else:
            target_url = cfg.base_url.strip()
            body = {
                "text": clipped_text,
                "voice": voice,
                "voice_id": voice,
                "seat_id": seat_id or "",
                "kind": clean_kind,
                "speed": cfg.speed,
            }
            default_media_type = "audio/wav"

        try:
            async with self._build_httpx_client(target_url, cfg.timeout_sec) as client:
                resp = await client.post(target_url, headers=headers, json=body)
        except httpx.TimeoutException:
            raise UpstreamTimeoutError(
                f"Upstream TTS timed out after {cfg.timeout_sec:.1f}s ({target_url})."
            ) from None
        except httpx.HTTPError as exc:
            raise ArenaError(
                ErrorCode.ERR_UPSTREAM_TIMEOUT,
                f"Upstream TTS request failed ({target_url}): {exc}",
                http_status=502,
            ) from exc

        if resp.status_code in (401, 403):
            raise ArenaError(
                ErrorCode.ERR_UPSTREAM_AUTH_FAILED,
                f"Upstream TTS auth failed (HTTP {resp.status_code}).",
                http_status=502,
            )
        if resp.status_code >= 400:
            err_preview = resp.text[:300]
            raise ArenaError(
                ErrorCode.ERR_UPSTREAM_TIMEOUT,
                f"Upstream TTS failed (HTTP {resp.status_code}): {err_preview}",
                http_status=502,
            )

        audio_bytes = resp.content
        if not audio_bytes:
            raise ArenaError(
                ErrorCode.ERR_UPSTREAM_TIMEOUT,
                "Upstream TTS returned empty audio payload.",
                http_status=502,
            )

        content_type = _resolve_audio_content_type(
            resp.headers.get("content-type"),
            audio_bytes,
            default_media_type,
        )
        return audio_bytes, content_type
