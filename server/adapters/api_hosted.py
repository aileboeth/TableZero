"""BYOK Official API Hosted Seat Adapter & KeyVault (Push Mode).

Supports three native streaming drivers over `httpx.AsyncClient` (`stream=True`):
- `openai_compatible` (xAI Grok `https://api.x.ai/v1`, OpenAI, DeepSeek, OpenRouter, Ollama/vLLM)
- `anthropic` (Claude Messages API with explicit ephemeral Prompt Cache breakpoints)
- `gemini` (Google Gemini Developer API with system_instruction + JSON mime type)

Key guarantees (02-seat-and-protocol.md sections 3 & 4):
- Isolated `proxy_mode` ("system" | "custom" | "direct"), auto-direct on loopback.
- Slow-thinker timeouts: ttft=150s, stream_idle=90s (refreshed on reasoning &
  content tokens), total_turn=0 (unlimited while streaming; >0 enforced cleanly).
- 500ms throttled `seat.thinking_progress` telemetry (never leaks partial text).
- Per-(provider, base_url) concurrency semaphores + jittered backoff on 429/5xx.
- L0 (static rules + private role card) + L1 (append-only delta) + L2 (plugin
  `is_epoch_boundary` deterministic compaction) for maximal Prompt Cache hits.
- 3-level JSON fault tolerance: native JSON mode -> deterministic local sanitizer
  -> up to 2 incremental repair retries preserving full prefix cache.
- In-memory KeyVault + `.env.local`/`.env` resolution; secrets NEVER touch SQLite/JSONL.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import secrets
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlparse

import httpx
from pydantic import AliasChoices, BaseModel, Field

from server.core.adapter_api import AdapterCallbacks, KeyVaultProtocol
from server.core.errors import ArenaError, ErrorCode, UpstreamTimeoutError
from server.core.models import (
    ActionSubmission,
    AdapterType,
    SeatPresenceSnapshot,
    SeatPresenceState,
    SeatUsageDelta,
    ThinkingProgressEvent,
    TurnPacket,
)

if TYPE_CHECKING:
    from server.config import Settings


def _now_ms() -> int:
    return int(time.time() * 1000)


_PREVIEW_FIELD_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("发言草稿", re.compile(r'"(?:public_speech|message|comment)"\s*:\s*"((?:[^"\\]|\\.)*)')),
    ("角色旁白", re.compile(r'"(?:spectator_note|inner_thought)"\s*:\s*"((?:[^"\\]|\\.)*)')),
    ("低语", re.compile(r'"whisper"\s*:\s*"((?:[^"\\]|\\.)*)')),
)


def _extract_stream_preview(raw_content: str, limit: int = 240) -> str | None:
    """Extract clean human-readable Chinese text from a partially streamed JSON response."""
    if not raw_content:
        return None
    parts: list[str] = []
    for label, pat in _PREVIEW_FIELD_RES:
        m = pat.search(raw_content)
        if m:
            txt = (
                m.group(1)
                .replace("\\n", " ")
                .replace('\\"', '"')
                .replace("\\\\", "\\")
                .strip()
            )
            if txt:
                parts.append(f"[{label}] {txt}")
    if parts:
        joined = " · ".join(parts)
        return joined[-limit:] if len(joined) > limit else joined
    return None


def _is_loopback_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host in ("127.0.0.1", "localhost", "::1")


def _is_allowed_env_key_name(name: str) -> bool:
    """Only allow environment/.env variable names ending with `_API_KEY`."""
    return bool(name) and name.strip().upper().endswith("_API_KEY")


# Vendor hosts each *implicit* default env key may be sent to. A seat that names no key
# explicitly falls back to e.g. `env:OPENAI_API_KEY`; that fallback must never carry an
# official key to a third-party relay just because the seat has a custom Base URL.
_IMPLICIT_ENV_KEY_HOSTS: dict[str, tuple[str, ...]] = {
    "OPENAI_API_KEY": ("openai.com",),
    "ANTHROPIC_API_KEY": ("anthropic.com",),
    "GEMINI_API_KEY": ("googleapis.com",),
    "GOOGLE_API_KEY": ("googleapis.com",),
    "XAI_API_KEY": ("x.ai",),
    "DEEPSEEK_API_KEY": ("deepseek.com",),
    "OPENROUTER_API_KEY": ("openrouter.ai",),
}


def _url_host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def _implicit_env_ref_allowed(ref: str, url: str) -> bool:
    """True when an implicit default env key `ref` may be sent to `url`."""
    if _is_loopback_url(url):
        return True
    name = ref.split(":", 1)[-1].strip().upper()
    suffixes = _IMPLICIT_ENV_KEY_HOSTS.get(name)
    host = _url_host(url)
    if not suffixes or not host:
        return False
    return any(host == s or host.endswith("." + s) for s in suffixes)


def _vault_bound_base_url(key_vault: Any, key_ref: str | None) -> str:
    """Base URL a vault key is bound to ("" when the key carries no URL).

    A key's bound URL is authoritative: requests made with that key always go there,
    whatever Base URL a seat or template copied earlier. Editing the URL once in the
    vault therefore updates every template, and a key never leaks to another relay.
    """
    if key_vault is None or not key_ref or not key_ref.strip():
        return ""
    meta_fn = getattr(key_vault, "get_key_meta", None)
    if not callable(meta_fn):
        return ""
    meta = meta_fn(key_ref)
    if isinstance(meta, dict) and isinstance(meta.get("base_url"), str):
        return meta["base_url"].strip().rstrip("/")
    return ""


EPHEMERAL_KEY_PREFIX = "_inline_"
# Any letters (incl. Chinese such as 百炼), digits, `.`, `_`, `-`; no `/`, spaces or other URL-breaking chars.
KEY_NAME_RE = re.compile(r"^[\w.\-]{1,64}$")


# ============================================================================
# KeyVault (In-Memory + .env.local / .env / os.environ, never SQLite/JSONL)
# ============================================================================

KNOWN_ENV_KEY_NAMES: tuple[str, ...] = (
    "XAI_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
)


def _mask_secret(raw_key: str) -> str:
    cleaned = raw_key.strip()
    if not cleaned:
        return ""
    for prefix in ("sk-ant-", "sk-proj-", "xai-", "sk-", "AIza"):
        if cleaned.startswith(prefix) and len(cleaned) >= len(prefix) + 6:
            return f"{prefix}****{cleaned[-4:]}"
    if len(cleaned) > 8:
        return f"{cleaned[:3]}****{cleaned[-4:]}"
    return "****"


def _parse_env_file_simple(path: Path) -> dict[str, str]:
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
        k, v = stripped.split("=", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        if k:
            values[k] = v
    return values


class KeyVault:
    """Persistent local (`data/key_vault.json`) + in-memory + `.env.local`/`.env` API key vault.

    Secrets NEVER touch SQLite, JSONL event logs, or lineup/model template JSON files.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._memory_keys: dict[str, str] = {}
        self._persisted_keys: dict[str, str] = {}
        self._key_meta: dict[str, dict[str, str]] = {}
        self._env_file_cache: dict[str, str] = {}
        if settings is not None:
            self._env_file_cache.update(settings.env_file_values)
            loaded_keys, loaded_meta = self._load_local_vault_unlocked()
            self._persisted_keys.update(loaded_keys)
            self._key_meta.update(loaded_meta)

    def __repr__(self) -> str:
        return f"KeyVault(persisted={len(self._persisted_keys)}, in_memory={len(self._memory_keys)})"

    def _vault_file_path(self) -> Path | None:
        if self._settings is None:
            return None
        return self._settings.key_vault_path

    def _backup_corrupt_vault_unlocked(self, path: Path, reason: str) -> None:
        if not path.is_file():
            return
        candidate = path.with_name(f"{path.name}.corrupt")
        if candidate.exists():
            candidate = path.with_name(f"{path.name}.corrupt.{secrets.token_hex(3)}")
        try:
            os.replace(path, candidate)
            logging.getLogger(__name__).warning(
                "Corrupt key vault file '%s' (%s); backed up to '%s'.",
                path,
                reason,
                candidate,
            )
        except OSError:
            pass

    @staticmethod
    def _clean_base_url(raw: str | None) -> str:
        val = (raw or "").strip().replace("\r", "").replace("\n", "").rstrip("/")
        for suffix in ("/chat/completions", "/v1/messages", "/messages"):
            if val.lower().endswith(suffix):
                val = val[: -len(suffix)].rstrip("/")
        return val

    @staticmethod
    def _clean_provider(raw: str | None) -> str:
        val = (raw or "").strip().lower()
        return val if val in ("openai_compatible", "anthropic", "gemini") else ""

    def _load_local_vault_unlocked(self) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
        path = self._vault_file_path()
        if path is None or not path.is_file():
            return {}, {}
        try:
            raw_text = path.read_text(encoding="utf-8")
        except OSError:
            return {}, {}
        if not raw_text.strip():
            return {}, {}
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            self._backup_corrupt_vault_unlocked(path, f"invalid JSON: {exc}")
            return {}, {}
        raw_map = data.get("keys") if isinstance(data, dict) else None
        if not isinstance(raw_map, dict):
            self._backup_corrupt_vault_unlocked(path, "missing 'keys' object")
            return {}, {}
        keys_out: dict[str, str] = {}
        meta_out: dict[str, dict[str, str]] = {}
        for k, v in raw_map.items():
            if not isinstance(k, str):
                continue
            ck = k.strip()
            if not ck:
                continue
            if isinstance(v, str):
                cv = v.strip().replace("\r", "").replace("\n", "")
                if cv:
                    keys_out[ck] = cv
            elif isinstance(v, dict):
                raw_secret = v.get("api_key")
                if isinstance(raw_secret, str):
                    cv = raw_secret.strip().replace("\r", "").replace("\n", "")
                    if cv:
                        keys_out[ck] = cv
                        prov = self._clean_provider(v.get("provider") if isinstance(v.get("provider"), str) else "")
                        burl = self._clean_base_url(v.get("base_url") if isinstance(v.get("base_url"), str) else "")
                        if prov or burl:
                            meta_out[ck] = {"provider": prov, "base_url": burl}
        return keys_out, meta_out

    def _save_local_vault_unlocked(self) -> None:
        path = self._vault_file_path()
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        entries: dict[str, dict[str, str]] = {}
        for k, secret in self._persisted_keys.items():
            meta = self._key_meta.get(k) or {}
            entry: dict[str, str] = {"api_key": secret}
            if meta.get("provider"):
                entry["provider"] = meta["provider"]
            if meta.get("base_url"):
                entry["base_url"] = meta["base_url"]
            entries[k] = entry
        payload = {
            "version": 2,
            "keys": entries,
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(
            dir=str(path.parent),
            prefix=".key_vault.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
                fh.flush()
                os.fsync(fh.fileno())
            if os.name != "nt":
                try:
                    os.chmod(tmp_name, 0o600)
                except OSError:
                    pass
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    @staticmethod
    def _strip_ref_prefix(key_ref: str) -> tuple[str, str]:
        raw = key_ref.strip()
        low = raw.lower()
        if low.startswith("vault:"):
            return "vault", raw[len("vault:") :].strip()
        if low.startswith("mem:"):
            return "vault", raw[len("mem:") :].strip()
        if low.startswith("env:"):
            return "env", raw[len("env:") :].strip()
        return "auto", raw

    @staticmethod
    def canonical_ref(key_name: str) -> str:
        """Canonical ref string (`env:FOO_API_KEY` for uppercase `*_API_KEY`, else `vault:<name>`)."""
        _, name = KeyVault._strip_ref_prefix(key_name)
        prefix = "env" if (_is_allowed_env_key_name(name) and name.isupper()) else "vault"
        return f"{prefix}:{name}"

    def mask_key(self, raw_key: str) -> str:
        return _mask_secret(raw_key)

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
        _, normalized = self._strip_ref_prefix(key_name)
        if not normalized:
            raise ValueError("key_name must not be empty")
        clean_secret = (api_key or "").strip().replace("\r", "").replace("\n", "")
        # Editing only URL/provider of a key that lives in `.env` / environment: adopt its
        # current secret so the entry becomes a normal local vault key carrying the new meta.
        env_secret = ""
        if not clean_secret and _is_allowed_env_key_name(normalized):
            env_secret = self._lookup_env_files(normalized) or os.environ.get(normalized) or ""
        with self._lock:
            if not clean_secret:
                existing = (
                    self._memory_keys.get(normalized)
                    or self._persisted_keys.get(normalized)
                    or env_secret
                )
                if not existing:
                    raise ValueError("api_key must not be empty")
                clean_secret = existing
            self._memory_keys[normalized] = clean_secret
            if provider is not None or base_url is not None:
                cur_meta = dict(self._key_meta.get(normalized) or {})
                if provider is not None:
                    cur_meta["provider"] = self._clean_provider(provider)
                if base_url is not None:
                    cur_meta["base_url"] = self._clean_base_url(base_url)
                if cur_meta.get("provider") or cur_meta.get("base_url"):
                    self._key_meta[normalized] = cur_meta
                else:
                    self._key_meta.pop(normalized, None)
            if (persist_local or persist_env_local) and self._settings is not None:
                self._persisted_keys[normalized] = clean_secret
                self._save_local_vault_unlocked()
            if persist_env_local and self._settings is not None:
                self._write_env_local_entry(normalized, clean_secret)
                self._env_file_cache[normalized] = clean_secret
        return self.mask_key(clean_secret)

    def get_key_meta(self, key_ref: str) -> dict[str, str]:
        if not key_ref or not key_ref.strip():
            return {}
        _, name = self._strip_ref_prefix(key_ref)
        if not name:
            return {}
        upper = name.upper()
        with self._lock:
            meta = self._key_meta.get(name) or self._key_meta.get(upper)
            return dict(meta) if meta else {}

    def _write_env_local_entry(self, key_name: str, value: str) -> None:
        assert self._settings is not None
        path = self._settings.env_local_path
        lines: list[str] = []
        if path.is_file():
            try:
                lines = path.read_text(encoding="utf-8-sig").splitlines()
            except OSError:
                lines = []

        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        new_line = f'{key_name}="{escaped}"'
        replaced = False
        updated_lines: list[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                existing_k = stripped.split("=", 1)[0].strip()
                if existing_k == key_name:
                    updated_lines.append(new_line)
                    replaced = True
                    continue
            updated_lines.append(line)
        if not replaced:
            updated_lines.append(new_line)
        path.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")

    def _remove_env_local_entry(self, key_name: str) -> bool:
        if self._settings is None:
            return False
        path = self._settings.env_local_path
        if not path.is_file():
            return False
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            return False
        kept: list[str] = []
        removed = False
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                existing_k = stripped.split("=", 1)[0].strip()
                if existing_k == key_name:
                    removed = True
                    continue
            kept.append(line)
        if removed:
            path.write_text(("\n".join(kept) + "\n") if kept else "", encoding="utf-8")
        return removed

    def _lookup_env_files(self, name: str) -> str | None:
        if name in self._env_file_cache and self._env_file_cache[name]:
            return self._env_file_cache[name]
        if self._settings is not None:
            fresh = _parse_env_file_simple(self._settings.env_local_path)
            if name in fresh and fresh[name]:
                self._env_file_cache[name] = fresh[name]
                return fresh[name]
            val = self._settings.get_env_value(name)
            if val:
                return val
        return None

    def get_key(self, key_ref: str) -> str | None:
        """Resolve key with priority: memory KeyVault > persisted local vault > .env.local/.env > os.environ.

        Environment and `.env` resolution strictly requires names ending with `_API_KEY`
        to prevent arbitrary environment variable exfiltration.
        """
        if not key_ref or not key_ref.strip():
            return None
        prefix, name = self._strip_ref_prefix(key_ref)
        if not name:
            return None
        upper = name.upper()

        if prefix == "env" and not upper.endswith("_API_KEY"):
            return None

        with self._lock:
            # 1. In-memory vault (exact or case-insensitive)
            if name in self._memory_keys and self._memory_keys[name]:
                return self._memory_keys[name]
            if upper in self._memory_keys and self._memory_keys[upper]:
                return self._memory_keys[upper]

            # 2. Locally persisted vault (`data/key_vault.json`, survives restart for any key name)
            if name in self._persisted_keys and self._persisted_keys[name]:
                return self._persisted_keys[name]
            if upper in self._persisted_keys and self._persisted_keys[upper]:
                return self._persisted_keys[upper]

        # 3 & 4. .env.local / .env / os.environ strictly restricted to *_API_KEY
        if not upper.endswith("_API_KEY"):
            return None

        from_file = self._lookup_env_files(name) or self._lookup_env_files(upper)
        if from_file:
            return from_file

        from_env = os.environ.get(name) or os.environ.get(upper)
        return from_env if from_env else None

    def has_key(self, key_ref: str) -> bool:
        return bool(self.get_key(key_ref))

    def list_configured_refs(self) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}

        # Lowest priority first, then override with higher priority
        for env_name in KNOWN_ENV_KEY_NAMES:
            val = os.environ.get(env_name)
            if val and _is_allowed_env_key_name(env_name):
                seen[env_name] = {
                    "ref": f"env:{env_name}",
                    "key_name": env_name,
                    "source": "env",
                    "masked": self.mask_key(val),
                }

        with self._lock:
            env_cache = dict(self._env_file_cache)
            persisted = dict(self._persisted_keys)
            mem_keys = dict(self._memory_keys)
            key_meta = {k: dict(v) for k, v in self._key_meta.items()}

        for k, val in env_cache.items():
            if val and _is_allowed_env_key_name(k):
                meta = key_meta.get(k) or {}
                seen[k] = {
                    "ref": f"env:{k}",
                    "key_name": k,
                    "source": "env_file",
                    "masked": self.mask_key(val),
                    "provider": meta.get("provider", ""),
                    "base_url": meta.get("base_url", ""),
                }

        for k, val in persisted.items():
            if val:
                meta = key_meta.get(k) or {}
                seen[k] = {
                    "ref": self.canonical_ref(k),
                    "key_name": k,
                    "source": "local",
                    "masked": self.mask_key(val),
                    "provider": meta.get("provider", ""),
                    "base_url": meta.get("base_url", ""),
                }

        for k, val in mem_keys.items():
            if val and not k.startswith("_inline_"):
                src = "local" if k in persisted else "vault"
                meta = key_meta.get(k) or {}
                seen[k] = {
                    "ref": self.canonical_ref(k),
                    "key_name": k,
                    "source": src,
                    "masked": self.mask_key(val),
                    "provider": meta.get("provider", ""),
                    "base_url": meta.get("base_url", ""),
                }

        for item in seen.values():
            item.setdefault("provider", "")
            item.setdefault("base_url", "")

        return list(seen.values())

    def delete_key(self, key_name: str) -> bool:
        """Delete a vault key (memory + `data/key_vault.json`).

        Never edits the user's `.env` / `.env.local` files or process environment:
        deleting an entry whose name also exists in `.env` only removes the local vault
        override so lookup falls back to `.env`.
        """
        _, name = self._strip_ref_prefix(key_name)
        existed = False
        with self._lock:
            was_persisted = name in self._persisted_keys
            if name in self._memory_keys:
                del self._memory_keys[name]
                existed = True
            if name in self._key_meta:
                del self._key_meta[name]
            if was_persisted:
                del self._persisted_keys[name]
                self._save_local_vault_unlocked()
                existed = True
        return existed


# ============================================================================
# Profile & Pricing Estimation
# ============================================================================

# Conservative indicative pricing (USD per 1M tokens: input, cached_input, output)
_DEFAULT_MODEL_PRICING: list[tuple[str, tuple[float, float, float]]] = [
    ("grok-4", (3.0, 0.75, 15.0)),
    ("grok-3-mini", (0.30, 0.075, 0.50)),
    ("grok-3", (3.0, 0.75, 15.0)),
    ("grok", (2.0, 0.50, 10.0)),
    ("claude-opus", (15.0, 1.50, 75.0)),
    ("claude-sonnet", (3.0, 0.30, 15.0)),
    ("claude-haiku", (0.80, 0.08, 4.0)),
    ("gpt-4o-mini", (0.15, 0.075, 0.60)),
    ("gpt-4o", (2.50, 1.25, 10.0)),
    ("o3-mini", (1.10, 0.55, 4.40)),
    ("deepseek-reasoner", (0.55, 0.14, 2.19)),
    ("deepseek", (0.27, 0.07, 1.10)),
    ("gemini-2.5-pro", (1.25, 0.31, 10.0)),
    ("gemini-2.5-flash", (0.15, 0.04, 0.60)),
    ("gemini", (0.50, 0.125, 1.50)),
]


def estimate_api_cost_usd(
    model: str,
    prompt_tokens: int,
    cached_tokens: int,
    completion_tokens: int,
    *,
    input_price: float | None = None,
    cached_price: float | None = None,
    output_price: float | None = None,
) -> float:
    low = model.lower()
    in_p, c_p, out_p = (1.0, 0.25, 4.0)
    for prefix, rates in _DEFAULT_MODEL_PRICING:
        if prefix in low:
            in_p, c_p, out_p = rates
            break
    if input_price is not None:
        in_p = input_price
    if cached_price is not None:
        c_p = cached_price
    if output_price is not None:
        out_p = output_price

    cached = min(max(0, cached_tokens), max(0, prompt_tokens))
    uncached = max(0, prompt_tokens - cached)
    cost = (uncached * in_p + cached * c_p + max(0, completion_tokens) * out_p) / 1_000_000.0
    return round(cost, 6)


def estimate_tokens_from_text(text: str) -> int:
    """Rough bilingual (CJK + ASCII) token estimator without external tokenizers."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk * 1.15 + other / 3.8))


class ApiSeatProfile(BaseModel):
    """Normalized BYOK hosted seat configuration parsed from Seat.adapter_config."""

    provider: Literal["openai_compatible", "anthropic", "gemini"] = "openai_compatible"
    model: str = Field(
        default="grok-3-mini",
        validation_alias=AliasChoices("model", "model_name", "model_id"),
    )
    base_url: str | None = None
    api_key_ref: str | None = Field(
        default=None,
        validation_alias=AliasChoices("api_key_ref", "api_key_env_ref", "key_ref"),
    )
    api_key: str | None = Field(
        default=None,
        repr=False,
        validation_alias=AliasChoices("api_key", "inline_api_key"),
    )
    proxy_mode: Literal["system", "custom", "direct"] = "system"
    proxy_url: str | None = None

    temperature: float | None = 0.7
    max_tokens: int = 2048
    reasoning_effort: Literal["default", "none", "low", "medium", "high"] = "default"

    # Slow-thinker timeouts (0 = unlimited for total_turn_timeout_sec while tokens keep streaming)
    ttft_timeout_sec: float = 150.0
    stream_idle_timeout_sec: float = 90.0
    total_turn_timeout_sec: float = 0.0

    max_retries: int = 3
    max_repair_attempts: int = 2
    fallback_on_exhausted: Literal["pause", "default_action"] = "pause"
    concurrency_limit: int = 4
    epoch_compaction_token_threshold: int = 24000
    use_json_mode: bool = True

    extra_headers: dict[str, str] = Field(default_factory=dict)
    extra_body: dict[str, Any] = Field(default_factory=dict)
    input_price_per_mtok: float | None = None
    cached_input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None

    def resolved_base_url(self) -> str:
        if self.base_url and self.base_url.strip():
            return self.base_url.strip().rstrip("/")
        if self.provider == "anthropic":
            return "https://api.anthropic.com"
        if self.provider == "gemini":
            return "https://generativelanguage.googleapis.com"
        # openai_compatible default: xAI Grok when model starts with grok, else OpenAI
        if self.model.lower().startswith("grok"):
            return "https://api.x.ai/v1"
        if self.model.lower().startswith("deepseek"):
            return "https://api.deepseek.com/v1"
        return "https://api.openai.com/v1"

    def resolved_api_key_ref(self) -> str:
        if self.api_key_ref and self.api_key_ref.strip():
            return self.api_key_ref.strip()
        url = self.resolved_base_url().lower()
        if self.provider == "anthropic":
            return "env:ANTHROPIC_API_KEY"
        if self.provider == "gemini":
            return "env:GEMINI_API_KEY"
        if "x.ai" in url or self.model.lower().startswith("grok"):
            return "env:XAI_API_KEY"
        if "deepseek" in url:
            return "env:DEEPSEEK_API_KEY"
        if "openrouter" in url:
            return "env:OPENROUTER_API_KEY"
        return "env:OPENAI_API_KEY"


# ============================================================================
# Level 2 Deterministic Local JSON Sanitizer
# ============================================================================

_THINK_BLOCK_RE = re.compile(r"<(?:think|thinking|thought)>.*?</(?:think|thinking|thought)>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"^.*?</(?:think|thinking|thought)>", re.IGNORECASE | re.DOTALL)
_CODE_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def _extract_balanced_json_object(text: str) -> str | None:
    """Find the first balanced top-level `{...}` JSON object in arbitrary text."""
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : idx + 1]
    return None


def _try_parse_json_lenient(candidate: str) -> dict[str, Any] | None:
    s = candidate.strip()
    if not s:
        return None
    attempts = [
        s,
        _TRAILING_COMMA_RE.sub(r"\1", s),
        _TRAILING_COMMA_RE.sub(r"\1", s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")),
    ]
    for attempt in attempts:
        try:
            parsed = json.loads(attempt)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def clean_and_parse_action_json(
    raw_text: str,
    packet: TurnPacket,
) -> tuple[ActionSubmission | None, str | None]:
    """Level 2 deterministic sanitizer: strip <think>/fences/trailing commas and align ActionSubmission."""
    text = raw_text.strip()
    if not text:
        return None, "Model returned empty output."

    # 1. Strip <think>...</think> tags
    cleaned = _THINK_BLOCK_RE.sub("", text).strip()
    if "</think>" in cleaned.lower() or "</thinking>" in cleaned.lower():
        cleaned = _UNCLOSED_THINK_RE.sub("", cleaned).strip()

    # 2. Extract from Markdown code fence if present
    candidates: list[str] = []
    fences = _CODE_FENCE_RE.findall(cleaned)
    for block in reversed(fences):
        candidates.append(block.strip())
    candidates.append(cleaned)
    extracted = _extract_balanced_json_object(cleaned)
    if extracted:
        candidates.append(extracted)

    obj: dict[str, Any] | None = None
    for cand in candidates:
        obj = _try_parse_json_lenient(cand)
        if obj is not None:
            break
        sub = _extract_balanced_json_object(cand)
        if sub:
            obj = _try_parse_json_lenient(sub)
            if obj is not None:
                break

    if obj is None:
        return None, "Could not parse a valid JSON object from model response."

    # 3. Normalize common LLM nesting / alias quirks into flat ActionSubmission
    action_type = obj.get("action_type")
    payload = obj.get("payload")
    inner_thought = obj.get("inner_thought")
    if not inner_thought and obj.get("spectator_note") is not None:
        inner_thought = obj.get("spectator_note")
    mental_model = obj.get("mental_model")

    # Handle legacy nested {"action": {"type": ..., "params": ...}}
    if not action_type and isinstance(obj.get("action"), dict):
        nested = obj["action"]
        action_type = nested.get("action_type") or nested.get("type")
        if payload is None:
            payload = nested.get("payload") or nested.get("params") or {}

    if not action_type and isinstance(obj.get("type"), str):
        action_type = obj.get("type")

    if payload is None and isinstance(obj.get("params"), dict):
        payload = obj.get("params")

    legal_types = [spec.action_type for spec in packet.legal_actions]

    # If model omitted action_type wrapper and only one legal action exists, infer it
    if not action_type and len(legal_types) == 1:
        action_type = legal_types[0]
        if payload is None:
            reserved = {"turn_token", "ack_seq", "action_type", "payload", "inner_thought", "spectator_note", "mental_model"}
            inferred = {k: v for k, v in obj.items() if k not in reserved}
            payload = inferred

    if not isinstance(action_type, str) or not action_type.strip():
        return None, f"Missing 'action_type'. Legal action_types: {legal_types}"

    if payload is None:
        reserved = {"turn_token", "ack_seq", "action_type", "payload", "inner_thought", "spectator_note", "mental_model", "action", "type"}
        extra_fields = {k: v for k, v in obj.items() if k not in reserved}
        payload = extra_fields if extra_fields else {}
    elif not isinstance(payload, dict):
        return None, "'payload' must be a JSON object."

    if inner_thought is None:
        inner_thought = ""
    elif not isinstance(inner_thought, str):
        inner_thought = json.dumps(inner_thought, ensure_ascii=False)

    if mental_model is not None and not isinstance(mental_model, dict):
        mental_model = None

    if not packet.turn_token:
        return None, "Active turn_token is missing on TurnPacket."

    submission = ActionSubmission(
        turn_token=packet.turn_token,
        ack_seq=packet.cursor_seq,
        action_type=action_type.strip(),
        payload=payload,
        inner_thought=inner_thought,
        mental_model=mental_model,
    )
    return submission, None


# ============================================================================
# Streaming Call Result & Per-Endpoint Concurrency Semaphores
# ============================================================================


@dataclass
class StreamCallResult:
    content_text: str
    reasoning_text: str
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    reasoning_tokens: int
    elapsed_ms: int


_ENDPOINT_SEMAPHORES: dict[tuple[int, str, str], asyncio.Semaphore] = {}


def _get_endpoint_semaphore(provider: str, base_url: str, limit: int) -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    key = (loop_id, provider, base_url.rstrip("/").lower())
    sem = _ENDPOINT_SEMAPHORES.get(key)
    if sem is None:
        sem = asyncio.Semaphore(max(1, int(limit)))
        _ENDPOINT_SEMAPHORES[key] = sem
    return sem


# ============================================================================
# ApiHostedSeatAdapter
# ============================================================================


class ApiHostedSeatAdapter:
    """BYOK official API streaming seat adapter (Push Mode)."""

    adapter_type: AdapterType = AdapterType.API_HOSTED

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        key_vault: KeyVaultProtocol | None = None,
        callbacks: AdapterCallbacks | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._key_vault = key_vault
        self._callbacks = callbacks
        self._http_transport = http_transport

        self.match_id: str = ""
        self.seat_id: str = ""
        self.seat_token: str = ""
        self.config: dict[str, Any] = {}
        self.profile: ApiSeatProfile = ApiSeatProfile()

        self._state: SeatPresenceState = SeatPresenceState.READY
        self._thinking_since_ms: int | None = None
        self._last_heartbeat_ms: int | None = None
        self._stream_stage: Literal["idle", "waiting_ttft", "reasoning", "generating"] = "idle"
        self._stream_chars: int = 0
        self._estimated_tps: float | None = None
        self._error_message: str | None = None

        self._active_task: asyncio.Task[None] | None = None
        self._active_turn_token: str | None = None
        self._in_submit_action: bool = False
        self._last_open_packet: TurnPacket | None = None
        self._paused_packet: TurnPacket | None = None
        self._exited: bool = False

        # L0 / L1 / L2 Prompt Cache state
        self._l0_system_prompt: str | None = None
        self._history: list[dict[str, str]] = []  # Append-Only [{"role": "user"|"assistant", "content": "..."}]
        self._pending_epoch_compaction: bool = False
        self._last_round_no: int | None = None

    async def bind(
        self,
        match_id: str,
        seat_id: str,
        seat_token: str,
        config: dict[str, Any],
    ) -> None:
        self.match_id = match_id
        self.seat_id = seat_id
        self.seat_token = seat_token
        self.config = dict(config or {})
        self.profile = ApiSeatProfile.model_validate(self.config)
        self._state = SeatPresenceState.READY
        self._thinking_since_ms = None
        self._last_heartbeat_ms = _now_ms()
        self._stream_stage = "idle"
        self._stream_chars = 0
        self._estimated_tps = None
        self._error_message = None
        self._exited = False
        self._l0_system_prompt = None
        self._history.clear()
        self._pending_epoch_compaction = False
        self._last_round_no = None

    async def unbind(self) -> None:
        await self._cancel_active_task("unbound")
        self._last_open_packet = None
        self._paused_packet = None

    async def _cancel_active_task(self, reason: str) -> None:
        task = self._active_task
        self._active_task = None
        self._active_turn_token = None
        current = asyncio.current_task()
        # Never cancel/await ourselves or a task currently inside MatchActor callbacks (submit_action / on_adapter_error)!
        if task is not None and task is not current and not self._in_submit_action and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        self._reset_stream_metrics()

    def _reset_stream_metrics(self) -> None:
        self._thinking_since_ms = None
        self._stream_stage = "idle"
        self._stream_chars = 0
        self._estimated_tps = None

    async def _emit_presence(self) -> None:
        if self._callbacks is not None:
            await self._callbacks.on_presence_changed(self.get_presence())

    def get_presence(self) -> SeatPresenceSnapshot:
        return SeatPresenceSnapshot(
            seat_id=self.seat_id,
            adapter_type=self.adapter_type,
            state=self._state,
            thinking_since_ms=self._thinking_since_ms,
            last_heartbeat_ms=self._last_heartbeat_ms,
            stream_stage=self._stream_stage,
            stream_chars=self._stream_chars,
            estimated_tps=self._estimated_tps,
            error_message=self._error_message,
        )

    def on_epoch_boundary(self, prev_phase: str, next_phase: str) -> None:
        """Called by SeatManager when plugin.is_epoch_boundary returns True."""
        self._pending_epoch_compaction = True

    async def on_turn_open(self, packet: TurnPacket) -> None:
        if self._exited or self._state == SeatPresenceState.ELIMINATED:
            return
        if not packet.is_your_turn or not packet.turn_token:
            return

        # Deduplicate duplicate dispatches of the same turn_token while already running
        if (
            self._active_turn_token == packet.turn_token
            and self._active_task is not None
            and not self._active_task.done()
        ):
            return

        await self._cancel_active_task("superseded_by_new_turn")

        # Fallback epoch hint on round change if plugin didn't emit explicit boundary
        if self._last_round_no is not None and packet.round_no > self._last_round_no:
            self._pending_epoch_compaction = True
        self._last_round_no = packet.round_no

        self._last_open_packet = packet
        self._paused_packet = None
        self._active_turn_token = packet.turn_token
        self._error_message = None
        self._state = SeatPresenceState.THINKING
        self._thinking_since_ms = _now_ms()
        self._last_heartbeat_ms = self._thinking_since_ms
        self._stream_stage = "waiting_ttft"
        self._stream_chars = 0
        self._estimated_tps = None
        await self._emit_presence()

        self._active_task = asyncio.create_task(
            self._run_turn(packet),
            name=f"api-seat-{self.match_id}-{self.seat_id}-{packet.turn_seq}",
        )

    async def on_turn_cancelled(self, turn_token: str, reason: str) -> None:
        if self._active_turn_token == turn_token or not turn_token:
            await self._cancel_active_task(reason)
        if self._last_open_packet is not None and self._last_open_packet.turn_token == turn_token:
            self._last_open_packet = None
        if self._paused_packet is not None and self._paused_packet.turn_token == turn_token:
            self._paused_packet = None
        if self._state in (SeatPresenceState.THINKING, SeatPresenceState.WAITING_ACTION):
            self._state = SeatPresenceState.READY
        await self._emit_presence()

    async def on_match_paused(self, reason: str = "") -> None:
        if self._exited or self._state == SeatPresenceState.ELIMINATED:
            return
        if self._last_open_packet is not None:
            self._paused_packet = self._last_open_packet
        await self._cancel_active_task(reason or "match_paused")
        self._state = SeatPresenceState.PAUSED
        await self._emit_presence()

    async def on_match_resumed(self) -> None:
        if self._exited or self._state == SeatPresenceState.ELIMINATED:
            return
        # Clear stale paused packet; MatchActor.resume() dispatches fresh TurnPackets via dispatch_turn_open().
        self._paused_packet = None
        if self._state == SeatPresenceState.PAUSED:
            self._state = SeatPresenceState.READY
            await self._emit_presence()

    async def on_seat_exited(self, summary: dict[str, Any]) -> None:
        self._exited = True
        self._last_open_packet = None
        self._paused_packet = None
        await self._cancel_active_task("seat_exited")
        self._state = SeatPresenceState.ELIMINATED
        await self._emit_presence()

    async def on_match_ended(self, summary: dict[str, Any]) -> None:
        self._last_open_packet = None
        self._paused_packet = None
        await self._cancel_active_task("match_ended")
        if self._state != SeatPresenceState.ELIMINATED:
            self._state = SeatPresenceState.READY
        await self._emit_presence()

    async def nudge(self, current_packet: TurnPacket | None = None) -> dict[str, Any]:
        pkt = current_packet or self._paused_packet or self._last_open_packet
        if pkt is None:
            return {"action": "api_nudge_noop", "seat_id": self.seat_id, "reason": "no_active_turn"}
        await self._cancel_active_task("god_nudge_retry")
        await self.on_turn_open(pkt)
        return {"action": "api_retry_triggered", "seat_id": self.seat_id, "turn_token": pkt.turn_token}

    # ------------------------------------------------------------------
    # L0 / L1 / L2 Prompt Construction (Prompt Cache Maximal Hit)
    # ------------------------------------------------------------------

    def _ensure_l0_system_prompt(self, packet: TurnPacket) -> str:
        """Freeze static L0 system prompt once per match (0 bytes changed afterward)."""
        if self._l0_system_prompt is not None:
            return self._l0_system_prompt

        rules_text = ""
        private_brief = packet.private_role_card
        if self._callbacks is not None:
            try:
                rules_text = self._callbacks.get_rules_prompt() or ""
            except Exception:
                rules_text = ""
            if not private_brief:
                try:
                    private_brief = self._callbacks.get_private_brief(self.seat_id)
                except Exception:
                    private_brief = None

        parts = [
            "你正在参加一场 TableZero 多 AI 桌游博弈对局。",
            f"你的座位 ID：{self.seat_id}（对局 ID：{self.match_id}）。",
            "你必须严格输出**单个合法 JSON 对象**（不要输出多余解释或 Markdown 围栏），结构如下：",
            '{"action_type":"<合法动作名>","payload":{...},"spectator_note":"<可选，30~100字角色视角的观战旁白台词，仅用于节目效果，其他玩家不可见>","mental_model":{...可选结构化心智模型...}}',
            "规则红线：本会话仅是临时游戏对话，仅通过游戏提供的 JSON 响应参与对局，严禁修改、新建或删除任何文件；只能根据你收到的信息判断；所有发言与角色旁白使用精炼自然的中文。",
        ]
        if rules_text:
            parts.append("\n=== 公开游戏规则（L0 静态规则卡） ===\n" + rules_text.strip())
        if private_brief:
            parts.append("\n=== 你的私密身份与目标（L0 身份卡） ===\n" + private_brief.strip())

        self._l0_system_prompt = "\n".join(parts)
        return self._l0_system_prompt

    def _format_turn_user_message(self, packet: TurnPacket) -> str:
        compact_events = [
            {
                "seq": ev.event_seq,
                "type": ev.event_type,
                "actor": ev.actor_seat_id,
                "text": ev.summary_text,
                "payload": ev.payload,
            }
            for ev in packet.delta_events
        ]
        compact_actions = [
            {
                "action_type": spec.action_type,
                "label": spec.label,
                "description": spec.description,
                "params_schema": spec.params_schema,
                "example": spec.examples[0] if spec.examples else {},
            }
            for spec in packet.legal_actions
        ]
        turn_obj = {
            "round_no": packet.round_no,
            "phase_id": packet.phase_id,
            "phase_label": packet.phase_label,
            "turn_seq": packet.turn_seq,
            "cursor_seq": packet.cursor_seq,
            "delta_events": compact_events,
            "view": {
                "public_board": packet.view.public_board,
                "private_state": packet.view.private_state,
            },
            "legal_actions": compact_actions,
        }
        return (
            "当前回合观测包（请仅返回符合 `legal_actions` 的单个 JSON 对象）：\n"
            + json.dumps(turn_obj, ensure_ascii=False, separators=(",", ":"))
        )

    def _maybe_compact_epoch_history(self) -> None:
        """L2 deterministic epoch-boundary compaction (never sliding-window per turn)."""
        if not self._pending_epoch_compaction:
            return
        total_est = sum(estimate_tokens_from_text(m["content"]) for m in self._history)
        if total_est < self.profile.epoch_compaction_token_threshold:
            self._pending_epoch_compaction = False
            return
        # Keep the most recent 2 exchanges (4 messages) verbatim; deterministically summarize older turns
        if len(self._history) <= 6:
            self._pending_epoch_compaction = False
            return

        older = self._history[:-4]
        recent = self._history[-4:]
        summary_lines: list[str] = ["[EPOCH_SUMMARY 历史阶段锚点压缩摘要]"]
        for msg in older:
            role = msg["role"]
            snippet = msg["content"].replace("\n", " ")
            if len(snippet) > 260:
                snippet = snippet[:260] + "..."
            summary_lines.append(f"- {role}: {snippet}")

        compacted_user = "\n".join(summary_lines)
        self._history = [
            {"role": "user", "content": compacted_user},
            {"role": "assistant", "content": '{"ack":"epoch_summary_received"}'},
            *recent,
        ]
        self._pending_epoch_compaction = False

    # ------------------------------------------------------------------
    # HTTP Client & Key Resolution
    # ------------------------------------------------------------------

    def _has_inline_key(self) -> bool:
        return bool(self.profile.api_key and self.profile.api_key.strip())

    def _effective_base_url(self) -> str:
        """Where requests go: a vault key's bound URL wins over seat/default URL copies."""
        if not self._has_inline_key():
            explicit_ref = (self.profile.api_key_ref or "").strip()
            if explicit_ref:
                bound = _vault_bound_base_url(self._key_vault, explicit_ref)
                if bound:
                    return bound
            elif not (self.profile.base_url and self.profile.base_url.strip()):
                bound = _vault_bound_base_url(self._key_vault, self.profile.resolved_api_key_ref())
                if bound:
                    return bound
        return self.profile.resolved_base_url()

    def _resolve_api_key(self) -> str:
        if self._has_inline_key():
            return str(self.profile.api_key).strip()
        explicit_ref = (self.profile.api_key_ref or "").strip()
        ref = self.profile.resolved_api_key_ref()
        base_url = self._effective_base_url()
        if not explicit_ref:
            bound = _vault_bound_base_url(self._key_vault, ref)
            if bound:
                if base_url.rstrip("/").lower() != bound.rstrip("/").lower():
                    if _is_loopback_url(base_url):
                        return "local-no-key"
                    raise ArenaError(
                        ErrorCode.ERR_UNAUTHORIZED,
                        f"默认密钥 {ref.split(':', 1)[-1]} 已在密钥库绑定到 {_url_host(bound) or bound}，"
                        f"不会发送到 {_url_host(base_url) or base_url}。请在座位上显式选择对应密钥或粘贴 Key。",
                    )
            elif not _implicit_env_ref_allowed(ref, base_url):
                raise ArenaError(
                    ErrorCode.ERR_UNAUTHORIZED,
                    f"座位接口 {_url_host(base_url) or base_url} 没有绑定密钥。为防止把默认环境变量 "
                    f"{ref.split(':', 1)[-1]} 里的官方 Key 发给第三方地址，请在座位上选择密钥库里的密钥或粘贴 Key。",
                )
        if self._key_vault is not None:
            val = self._key_vault.get_key(ref)
            if val:
                return val
        else:
            raw_name = ref.split(":", 1)[1].strip() if ":" in ref else ref.strip()
            if _is_allowed_env_key_name(raw_name):
                val = os.environ.get(raw_name) or os.environ.get(raw_name.upper())
                if val:
                    return val
        # Allow keyless local OpenAI-compatible servers (Ollama / llama.cpp / local mock tests)
        if not explicit_ref and _is_loopback_url(base_url):
            return "local-no-key"
        if ref.split(":", 1)[-1].strip().startswith(EPHEMERAL_KEY_PREFIX):
            raise ArenaError(
                ErrorCode.ERR_UNAUTHORIZED,
                "这个座位用的是开局时临时粘贴的 Key，服务重启后它已失效（临时 Key 只存在内存里）。"
                "请在上帝面板对该座位「接管 / 换控制器」，重新选择密钥库里的密钥或再粘贴一次。",
            )
        raise ArenaError(
            ErrorCode.ERR_UNAUTHORIZED,
            f"API key not found for ref '{ref}'. Configure it via KeyVault or .env.",
        )

    def _build_httpx_client(self) -> httpx.AsyncClient:
        base_url = self._effective_base_url()
        mode = self.profile.proxy_mode
        if _is_loopback_url(base_url) and mode != "custom":
            mode = "direct"

        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(
                connect=30.0,
                read=max(self.profile.ttft_timeout_sec, self.profile.stream_idle_timeout_sec) + 15.0,
                write=30.0,
                pool=30.0,
            ),
        }
        if self._http_transport is not None:
            kwargs["transport"] = self._http_transport

        if mode == "direct":
            kwargs["trust_env"] = False
        elif mode == "custom":
            proxy = self.profile.proxy_url or (self._settings.upstream_proxy if self._settings else None)
            kwargs["trust_env"] = False
            if proxy:
                kwargs["proxy"] = proxy
        else:  # "system"
            upstream = self._settings.upstream_proxy if self._settings else None
            if upstream:
                kwargs["trust_env"] = False
                kwargs["proxy"] = upstream
            else:
                kwargs["trust_env"] = True

        return httpx.AsyncClient(**kwargs)

    # ------------------------------------------------------------------
    # Core Turn Execution + 3-Level Repair Pipeline
    # ------------------------------------------------------------------

    async def _run_turn(self, packet: TurnPacket) -> None:
        turn_start_ms = _now_ms()
        my_token = packet.turn_token
        try:
            system_prompt = self._ensure_l0_system_prompt(packet)
            self._maybe_compact_epoch_history()
            user_msg = self._format_turn_user_message(packet)
            self._history.append({"role": "user", "content": user_msg})

            max_attempts = 1 + max(0, int(self.profile.max_repair_attempts))
            last_error_code = ErrorCode.ERR_INVALID_ACTION_SCHEMA.value
            last_error_reason = "Failed to produce a valid action."

            for attempt in range(max_attempts):
                call_res = await self._invoke_with_retries(system_prompt, self._history, packet)
                raw_text = call_res.content_text.strip()

                # Report usage for every API call (including repair calls)
                await self._report_usage(call_res)

                # Record assistant response in append-only history
                self._history.append({"role": "assistant", "content": raw_text or "{}"})

                # Level 2 deterministic sanitize & parse
                submission, parse_err = clean_and_parse_action_json(raw_text, packet)
                if submission is None:
                    last_error_code = ErrorCode.ERR_INVALID_ACTION_SCHEMA.value
                    last_error_reason = parse_err or "Invalid JSON."
                    if attempt + 1 < max_attempts:
                        self._append_repair_prompt(packet, last_error_reason, "")
                        continue
                    break

                # Submit to MatchActor via callback
                think_ms = _now_ms() - turn_start_ms
                client_meta = {
                    "adapter_type": self.adapter_type.value,
                    "provider": self.profile.provider,
                    "model": self.profile.model,
                    "think_ms": think_ms,
                    "repair_attempts": attempt,
                    "token_usage": {
                        "prompt_tokens": call_res.prompt_tokens,
                        "completion_tokens": call_res.completion_tokens,
                        "cached_tokens": call_res.cached_tokens,
                        "reasoning_tokens": call_res.reasoning_tokens,
                    },
                    "reasoning_text": (call_res.reasoning_text.strip()[:12000] if call_res.reasoning_text else None),
                }

                assert self._callbacks is not None
                try:
                    self._in_submit_action = True
                    try:
                        result = await self._callbacks.submit_action(self.seat_id, submission, client_meta)
                    finally:
                        self._in_submit_action = False
                except ArenaError as err:
                    # Non-retryable state transitions (stale token, paused, ended, already submitted)
                    if err.error_code in (
                        ErrorCode.ERR_STALE_TURN_TOKEN,
                        ErrorCode.ERR_ALREADY_SUBMITTED,
                        ErrorCode.ERR_NOT_YOUR_TURN,
                        ErrorCode.ERR_MATCH_NOT_RUNNING,
                        ErrorCode.ERR_MATCH_PAUSED,
                    ):
                        if self._active_turn_token == my_token:
                            self._active_turn_token = None
                            if self._active_task is asyncio.current_task():
                                self._active_task = None
                            self._reset_stream_metrics()
                            if err.error_code == ErrorCode.ERR_MATCH_PAUSED:
                                self._state = SeatPresenceState.PAUSED
                            elif self._state != SeatPresenceState.ELIMINATED:
                                self._state = SeatPresenceState.READY
                            await self._emit_presence()
                        return

                    if err.error_code in (
                        ErrorCode.ERR_INVALID_ACTION_SCHEMA,
                        ErrorCode.ERR_ILLEGAL_GAME_MOVE,
                    ):
                        last_error_code = err.error_code.value
                        last_error_reason = err.reason or err.message
                        if attempt + 1 < max_attempts:
                            self._append_repair_prompt(packet, last_error_reason, err.hint)
                            continue
                        break
                    raise

                # Also handle dict-based rejection if a callback returns {"accepted": False}
                if isinstance(result, dict) and result.get("accepted") is False:
                    err_code = str(result.get("error_code") or ErrorCode.ERR_ILLEGAL_GAME_MOVE.value)
                    reason = str(result.get("reason") or result.get("message") or "Action rejected.")
                    hint = str(result.get("hint") or "")
                    if err_code in (
                        ErrorCode.ERR_INVALID_ACTION_SCHEMA.value,
                        ErrorCode.ERR_ILLEGAL_GAME_MOVE.value,
                    ):
                        last_error_code = err_code
                        last_error_reason = reason
                        if attempt + 1 < max_attempts:
                            self._append_repair_prompt(packet, reason, hint)
                            continue
                        break
                    last_error_code = err_code
                    last_error_reason = reason
                    break

                # Success! Only update state if a new turn/exit/end did NOT already supersede my_token
                if self._active_turn_token == my_token:
                    self._last_open_packet = None
                    self._active_turn_token = None
                    if self._active_task is asyncio.current_task():
                        self._active_task = None
                    self._reset_stream_metrics()
                    self._error_message = None
                    if self._state != SeatPresenceState.ELIMINATED:
                        self._state = SeatPresenceState.SUBMITTED
                    await self._emit_presence()
                return

            # Repair attempts exhausted
            await self._handle_exhausted(packet, last_error_code, last_error_reason, turn_start_ms)

        except asyncio.CancelledError:
            if self._active_turn_token == my_token:
                self._reset_stream_metrics()
            raise
        except UpstreamTimeoutError as exc:
            if self._active_turn_token == my_token:
                await self._handle_fatal_error(packet, ErrorCode.ERR_UPSTREAM_TIMEOUT.value, str(exc))
        except ArenaError as exc:
            if self._active_turn_token == my_token:
                await self._handle_fatal_error(packet, exc.error_code.value, exc.message)
        except Exception as exc:
            if self._active_turn_token == my_token:
                await self._handle_fatal_error(packet, ErrorCode.ERR_UPSTREAM_TIMEOUT.value, f"API error: {exc}")

    def _append_repair_prompt(self, packet: TurnPacket, reason: str, hint: str) -> None:
        legal_types = [spec.action_type for spec in packet.legal_actions]
        parts = [f"上一次提交未通过规则校验：{reason}"]
        if hint:
            parts.append(f"修复提示：{hint}")
        parts.append(f"当前合法 action_type：{json.dumps(legal_types, ensure_ascii=False)}")
        parts.append("请严格按合法字段修正并仅输出单个 JSON 对象。")
        self._history.append({"role": "user", "content": "\n".join(parts)})

    async def _handle_exhausted(
        self,
        packet: TurnPacket,
        error_code: str,
        reason: str,
        turn_start_ms: int,
    ) -> None:
        if self.profile.fallback_on_exhausted == "default_action" and self._callbacks is not None:
            default_input = self._callbacks.get_default_action(self.seat_id)
            if default_input is not None and packet.turn_token:
                fallback_sub = ActionSubmission(
                    turn_token=packet.turn_token,
                    ack_seq=packet.cursor_seq,
                    action_type=default_input.action_type,
                    payload=default_input.payload,
                    inner_thought=f"[系统安全兜底] 多次格式修复未通过（{reason}），执行默认合法动作。",
                )
                try:
                    self._in_submit_action = True
                    try:
                        await self._callbacks.submit_action(
                            self.seat_id,
                            fallback_sub,
                            {
                                "adapter_type": self.adapter_type.value,
                                "model": self.profile.model,
                                "think_ms": _now_ms() - turn_start_ms,
                                "is_fallback": True,
                                "fallback_reason": reason,
                            },
                        )
                    finally:
                        self._in_submit_action = False
                    if self._active_turn_token == packet.turn_token:
                        self._last_open_packet = None
                        self._active_turn_token = None
                        if self._active_task is asyncio.current_task():
                            self._active_task = None
                        self._reset_stream_metrics()
                        if self._state != SeatPresenceState.ELIMINATED:
                            self._state = SeatPresenceState.SUBMITTED
                        await self._emit_presence()
                    return
                except Exception:
                    pass
        await self._handle_fatal_error(packet, error_code, f"Repair attempts exhausted: {reason}")

    async def _handle_fatal_error(self, packet: TurnPacket, error_code: str, message: str) -> None:
        self._paused_packet = packet
        self._active_turn_token = None
        if self._active_task is asyncio.current_task():
            self._active_task = None
        self._reset_stream_metrics()
        self._error_message = message
        if self._state != SeatPresenceState.ELIMINATED:
            self._state = SeatPresenceState.PAUSED
        await self._emit_presence()
        if self._callbacks is not None:
            self._in_submit_action = True
            try:
                await self._callbacks.on_adapter_error(self.seat_id, error_code, message)
            finally:
                self._in_submit_action = False

    async def _report_usage(self, call_res: StreamCallResult) -> None:
        if self._callbacks is None:
            return
        cost = estimate_api_cost_usd(
            self.profile.model,
            call_res.prompt_tokens,
            call_res.cached_tokens,
            call_res.completion_tokens,
            input_price=self.profile.input_price_per_mtok,
            cached_price=self.profile.cached_input_price_per_mtok,
            output_price=self.profile.output_price_per_mtok,
        )
        delta = SeatUsageDelta(
            seat_id=self.seat_id,
            think_ms=call_res.elapsed_ms,
            prompt_tokens=call_res.prompt_tokens,
            completion_tokens=call_res.completion_tokens,
            cached_tokens=call_res.cached_tokens,
            reasoning_tokens=call_res.reasoning_tokens,
            est_cost_usd=cost,
        )
        await self._callbacks.on_usage_recorded(delta)

    # ------------------------------------------------------------------
    # Retry + Concurrency Semaphore Wrapper
    # ------------------------------------------------------------------

    async def _invoke_with_retries(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        packet: TurnPacket,
    ) -> StreamCallResult:
        api_key = self._resolve_api_key()
        base_url = self._effective_base_url()
        sem = _get_endpoint_semaphore(self.profile.provider, base_url, self.profile.concurrency_limit)
        backoff_schedule = (2.0, 5.0, 12.0)
        max_retries = max(0, int(self.profile.max_retries))

        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                async with sem:
                    return await self._stream_once(api_key, base_url, system_prompt, messages, packet)
            except asyncio.CancelledError:
                raise
            except _RetryableApiError as exc:
                last_exc = exc
                if attempt >= max_retries:
                    break
                delay = exc.retry_after if exc.retry_after is not None else backoff_schedule[min(attempt, len(backoff_schedule) - 1)]
                jitter = random.uniform(0.0, 0.5)
                await asyncio.sleep(min(delay + jitter, 30.0))
            except (httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError, httpx.PoolTimeout) as exc:
                last_exc = exc
                if attempt >= max_retries:
                    break
                delay = backoff_schedule[min(attempt, len(backoff_schedule) - 1)] + random.uniform(0.0, 0.5)
                await asyncio.sleep(delay)

        raise UpstreamTimeoutError(f"Upstream API retries exhausted ({self.profile.provider}/{self.profile.model}): {last_exc}")

    # ------------------------------------------------------------------
    # Provider SSE Streaming Dispatch + 500ms Throttled Telemetry
    # ------------------------------------------------------------------

    async def _stream_once(
        self,
        api_key: str,
        base_url: str,
        system_prompt: str,
        messages: list[dict[str, str]],
        packet: TurnPacket,
        *,
        skip_reasoning_params: bool = False,
    ) -> StreamCallResult:
        eff_skip = skip_reasoning_params or getattr(self, "_reasoning_params_unsupported", False)
        if self.profile.provider == "anthropic":
            url, headers, body = self._build_anthropic_request(
                api_key, base_url, system_prompt, messages, skip_reasoning=eff_skip
            )
        elif self.profile.provider == "gemini":
            url, headers, body = self._build_gemini_request(
                api_key, base_url, system_prompt, messages, skip_reasoning=eff_skip
            )
        else:
            url, headers, body = self._build_openai_request(
                api_key, base_url, system_prompt, messages, skip_reasoning=eff_skip
            )

        start_mono = time.monotonic()
        last_progress_mono = start_mono
        first_token_seen = False
        content_chunks: list[str] = []
        reasoning_chunks: list[str] = []
        total_chars = 0
        prompt_tokens = 0
        completion_tokens = 0
        cached_tokens = 0
        reasoning_tokens = 0

        self._stream_stage = "waiting_ttft"
        self._stream_chars = 0
        self._estimated_tps = None

        async def _emit_progress(force: bool = False) -> None:
            nonlocal last_progress_mono
            now = time.monotonic()
            if not force and (now - last_progress_mono) < 0.35:
                return
            last_progress_mono = now
            elapsed = max(0.001, now - start_mono)
            est_tokens = max(0.0, total_chars / 3.5)
            tps = round(est_tokens / elapsed, 2) if first_token_seen and total_chars > 0 else None
            self._stream_chars = total_chars
            self._estimated_tps = tps
            self._last_heartbeat_ms = _now_ms()
            if self._callbacks is not None:
                cur_content = "".join(content_chunks) if content_chunks else ""
                cur_reasoning = "".join(reasoning_chunks).strip() if reasoning_chunks else ""
                r_prev = (cur_reasoning[-8000:] if len(cur_reasoning) > 8000 else cur_reasoning) or None
                c_prev = _extract_stream_preview(cur_content, limit=2000)
                await self._callbacks.on_thinking_progress(
                    ThinkingProgressEvent(
                        seat_id=self.seat_id,
                        turn_token=packet.turn_token,
                        stage=self._stream_stage,
                        elapsed_sec=round(elapsed, 2),
                        stream_chars=total_chars,
                        estimated_tps=tps,
                        preview_text=c_prev,
                        reasoning_preview=r_prev,
                    )
                )

        await _emit_progress(force=True)

        fallback_without_reasoning = False
        async with self._build_httpx_client() as client:
            async with client.stream("POST", url, headers=headers, json=body) as resp:
                if resp.status_code == 429 or resp.status_code >= 500:
                    err_body = (await resp.aread()).decode("utf-8", errors="replace")[:300]
                    retry_after = _parse_retry_after(resp.headers.get("retry-after"))
                    raise _RetryableApiError(
                        f"HTTP {resp.status_code}: {err_body}",
                        retry_after=retry_after,
                    )
                if resp.status_code == 401 or resp.status_code == 403:
                    err_body = (await resp.aread()).decode("utf-8", errors="replace")[:300]
                    raise ArenaError(ErrorCode.ERR_UNAUTHORIZED, f"Upstream auth failed ({resp.status_code}): {err_body}")
                if resp.status_code == 400 and not eff_skip and self.profile.reasoning_effort != "default":
                    await resp.aread()
                    self._reasoning_params_unsupported = True
                    fallback_without_reasoning = True
                elif resp.status_code >= 400:
                    err_body = (await resp.aread()).decode("utf-8", errors="replace")[:400]
                    raise ArenaError(ErrorCode.ERR_UPSTREAM_TIMEOUT, f"Upstream HTTP {resp.status_code}: {err_body}")

                if not fallback_without_reasoning:
                    line_iter = resp.aiter_lines()
                    while True:
                        now = time.monotonic()
                        elapsed = now - start_mono
                        total_limit = self.profile.total_turn_timeout_sec
                        remaining_total = (total_limit - elapsed) if total_limit > 0 else None
                        if remaining_total is not None and remaining_total <= 0:
                            limit_label = (
                                f"{total_limit:.0f}"
                                if total_limit >= 1.0 and float(total_limit).is_integer()
                                else f"{total_limit:.1f}"
                            )
                            raise UpstreamTimeoutError(
                                f"Exceeded total_turn_timeout_sec ({limit_label}s) on {self.profile.model}."
                            )

                        base_step_timeout = (
                            self.profile.stream_idle_timeout_sec
                            if first_token_seen
                            else self.profile.ttft_timeout_sec
                        )
                        capped_by_total = (
                            remaining_total is not None and remaining_total <= base_step_timeout
                        )
                        step_timeout = (
                            remaining_total
                            if capped_by_total and remaining_total is not None
                            else base_step_timeout
                        )

                        try:
                            raw_line = await asyncio.wait_for(
                                line_iter.__anext__(),
                                timeout=max(0.05, step_timeout),
                            )
                        except StopAsyncIteration:
                            break
                        except asyncio.TimeoutError:
                            if capped_by_total or (
                                total_limit > 0 and (time.monotonic() - start_mono) >= total_limit
                            ):
                                limit_label = (
                                    f"{total_limit:.0f}"
                                    if total_limit >= 1.0 and float(total_limit).is_integer()
                                    else f"{total_limit:.1f}"
                                )
                                raise UpstreamTimeoutError(
                                    f"Exceeded total_turn_timeout_sec ({limit_label}s) on {self.profile.model}."
                                ) from None
                            phase_name = "stream_idle_timeout_sec" if first_token_seen else "ttft_timeout_sec"
                            raise UpstreamTimeoutError(
                                f"Upstream {phase_name} ({base_step_timeout:.1f}s) exceeded on {self.profile.model}."
                            ) from None

                        line = raw_line.strip()
                        if not line or line.startswith(":") or line.startswith("event:"):
                            await _emit_progress(force=False)
                            continue

                        if line.startswith("data:"):
                            data_str = line[5:].strip()
                        else:
                            data_str = line

                        if not data_str or data_str == "[DONE]":
                            if data_str == "[DONE]":
                                break
                            continue

                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue

                        if not isinstance(chunk, dict):
                            continue

                        c_delta, r_delta, usage_update = self._extract_stream_chunk(chunk)
                        if r_delta:
                            first_token_seen = True
                            self._stream_stage = "reasoning"
                            reasoning_chunks.append(r_delta)
                            total_chars += len(r_delta)
                        if c_delta:
                            first_token_seen = True
                            self._stream_stage = "generating"
                            content_chunks.append(c_delta)
                            total_chars += len(c_delta)

                        if usage_update:
                            prompt_tokens = usage_update.get("prompt_tokens", prompt_tokens)
                            completion_tokens = usage_update.get("completion_tokens", completion_tokens)
                            cached_tokens = usage_update.get("cached_tokens", cached_tokens)
                            reasoning_tokens = usage_update.get("reasoning_tokens", reasoning_tokens)

                        await _emit_progress(force=False)

        if fallback_without_reasoning:
            return await self._stream_once(
                api_key,
                base_url,
                system_prompt,
                messages,
                packet,
                skip_reasoning_params=True,
            )

        await _emit_progress(force=True)

        content_text = "".join(content_chunks)
        reasoning_text = "".join(reasoning_chunks)
        elapsed_ms = max(1, int((time.monotonic() - start_mono) * 1000))

        # Fallback token estimates if provider didn't return usage chunk
        if prompt_tokens <= 0:
            all_in = system_prompt + "\n" + "\n".join(m["content"] for m in messages)
            prompt_tokens = estimate_tokens_from_text(all_in)
        if completion_tokens <= 0:
            completion_tokens = estimate_tokens_from_text(content_text + reasoning_text)
        if reasoning_tokens <= 0 and reasoning_text:
            reasoning_tokens = estimate_tokens_from_text(reasoning_text)

        return StreamCallResult(
            content_text=content_text,
            reasoning_text=reasoning_text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=cached_tokens,
            reasoning_tokens=reasoning_tokens,
            elapsed_ms=elapsed_ms,
        )

    def _build_openai_request(
        self,
        api_key: str,
        base_url: str,
        system_prompt: str,
        messages: list[dict[str, str]],
        *,
        skip_reasoning: bool = False,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            **self.profile.extra_headers,
        }
        effort = "default" if skip_reasoning else self.profile.reasoning_effort
        eff_max_tokens = self.profile.max_tokens
        if effort == "low":
            eff_max_tokens = max(eff_max_tokens, 3072)
        elif effort == "medium":
            eff_max_tokens = max(eff_max_tokens, 6144)
        elif effort == "high":
            eff_max_tokens = max(eff_max_tokens, 16384)

        wire_messages = [{"role": "system", "content": system_prompt}, *messages]
        body: dict[str, Any] = {
            "model": self.profile.model,
            "messages": wire_messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": eff_max_tokens,
        }
        if self.profile.temperature is not None:
            body["temperature"] = self.profile.temperature
        if self.profile.use_json_mode:
            body["response_format"] = {"type": "json_object"}

        if effort != "default":
            low_url = base_url.lower()
            low_model = self.profile.model.lower()
            is_dashscope = "dashscope.aliyuncs.com" in low_url
            if is_dashscope or ("qwen" in low_model and effort == "none"):
                if effort == "none":
                    body["enable_thinking"] = False
                else:
                    budgets = {"low": 1024, "medium": 4096, "high": 16384}
                    body["enable_thinking"] = True
                    body["thinking_budget"] = budgets[effort]
            elif effort == "none":
                body["reasoning_effort"] = "minimal"
            else:
                body["reasoning_effort"] = effort
                # o-series models reject non-1.0 temperature when reasoning_effort is set
                if low_model.startswith(("o1", "o3", "o4")):
                    body.pop("temperature", None)

        if self.profile.extra_body:
            body.update(self.profile.extra_body)
        return url, headers, body

    def _build_anthropic_request(
        self,
        api_key: str,
        base_url: str,
        system_prompt: str,
        messages: list[dict[str, str]],
        *,
        skip_reasoning: bool = False,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        url = base_url if base_url.endswith("/v1/messages") else f"{base_url}/v1/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            **self.profile.extra_headers,
        }
        # Inject explicit Anthropic ephemeral Prompt Cache breakpoints on L0 system
        # and the latest checkpoint user turn before the newest turn
        wire_messages: list[dict[str, Any]] = []
        last_checkpoint_idx = len(messages) - 3 if len(messages) >= 3 else -1
        for idx, msg in enumerate(messages):
            if idx == last_checkpoint_idx:
                wire_messages.append(
                    {
                        "role": msg["role"],
                        "content": [
                            {
                                "type": "text",
                                "text": msg["content"],
                                "cache_control": {"type": "ephemeral"},
                            }
                        ],
                    }
                )
            else:
                wire_messages.append({"role": msg["role"], "content": msg["content"]})

        effort = "default" if skip_reasoning else self.profile.reasoning_effort
        eff_max_tokens = self.profile.max_tokens
        thinking_cfg: dict[str, Any] | None = None
        if effort in ("low", "medium", "high"):
            budgets = {"low": 1536, "medium": 4096, "high": 12000}
            budget = budgets[effort]
            thinking_cfg = {"type": "enabled", "budget_tokens": budget}
            eff_max_tokens = max(eff_max_tokens, budget + 2048)

        body: dict[str, Any] = {
            "model": self.profile.model,
            "max_tokens": eff_max_tokens,
            "stream": True,
            "system": [
                {
                    "type": "text",
                    "text": system_prompt,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": wire_messages,
        }
        if thinking_cfg is not None:
            body["thinking"] = thinking_cfg
        elif self.profile.temperature is not None:
            body["temperature"] = self.profile.temperature
        if self.profile.extra_body:
            body.update(self.profile.extra_body)
        return url, headers, body

    def _build_gemini_request(
        self,
        api_key: str,
        base_url: str,
        system_prompt: str,
        messages: list[dict[str, str]],
        *,
        skip_reasoning: bool = False,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        if ":streamGenerateContent" in base_url:
            url = base_url
        else:
            url = f"{base_url}/v1beta/models/{self.profile.model}:streamGenerateContent?alt=sse"
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            **self.profile.extra_headers,
        }
        contents: list[dict[str, Any]] = []
        for msg in messages:
            g_role = "model" if msg["role"] == "assistant" else "user"
            contents.append({"role": g_role, "parts": [{"text": msg["content"]}]})

        effort = "default" if skip_reasoning else self.profile.reasoning_effort
        eff_max_tokens = self.profile.max_tokens
        if effort == "medium":
            eff_max_tokens = max(eff_max_tokens, 6144)
        elif effort == "high":
            eff_max_tokens = max(eff_max_tokens, 16384)

        gen_cfg: dict[str, Any] = {"maxOutputTokens": eff_max_tokens}
        if self.profile.temperature is not None:
            gen_cfg["temperature"] = self.profile.temperature
        if self.profile.use_json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        if effort != "default":
            budgets = {"none": 0, "low": 1024, "medium": 4096, "high": 16384}
            gen_cfg["thinkingConfig"] = {"thinkingBudget": budgets[effort]}

        body: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": gen_cfg,
        }
        if self.profile.extra_body:
            body.update(self.profile.extra_body)
        return url, headers, body

    def _extract_stream_chunk(
        self,
        chunk: dict[str, Any],
    ) -> tuple[str, str, dict[str, int]]:
        """Extract (content_delta, reasoning_delta, usage_dict) for each provider."""
        if self.profile.provider == "anthropic":
            return self._extract_anthropic_chunk(chunk)
        if self.profile.provider == "gemini":
            return self._extract_gemini_chunk(chunk)
        return self._extract_openai_chunk(chunk)

    @staticmethod
    def _extract_openai_chunk(chunk: dict[str, Any]) -> tuple[str, str, dict[str, int]]:
        c_delta = ""
        r_delta = ""
        usage_out: dict[str, int] = {}

        choices = chunk.get("choices")
        if isinstance(choices, list) and choices:
            delta = choices[0].get("delta") or choices[0].get("message") or {}
            if isinstance(delta, dict):
                c = delta.get("content")
                if isinstance(c, str):
                    c_delta = c
                r = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(r, str):
                    r_delta = r

        usage = chunk.get("usage")
        if isinstance(usage, dict):
            if "prompt_tokens" in usage:
                usage_out["prompt_tokens"] = int(usage["prompt_tokens"] or 0)
            if "completion_tokens" in usage:
                usage_out["completion_tokens"] = int(usage["completion_tokens"] or 0)
            ptd = usage.get("prompt_tokens_details")
            if isinstance(ptd, dict) and "cached_tokens" in ptd:
                usage_out["cached_tokens"] = int(ptd["cached_tokens"] or 0)
            elif "prompt_cache_hit_tokens" in usage:
                usage_out["cached_tokens"] = int(usage["prompt_cache_hit_tokens"] or 0)
            ctd = usage.get("completion_tokens_details")
            if isinstance(ctd, dict) and "reasoning_tokens" in ctd:
                usage_out["reasoning_tokens"] = int(ctd["reasoning_tokens"] or 0)

        return c_delta, r_delta, usage_out

    @staticmethod
    def _extract_anthropic_chunk(chunk: dict[str, Any]) -> tuple[str, str, dict[str, int]]:
        c_delta = ""
        r_delta = ""
        usage_out: dict[str, int] = {}

        ev_type = chunk.get("type")
        if ev_type == "content_block_delta":
            delta = chunk.get("delta") or {}
            if isinstance(delta, dict):
                d_type = delta.get("type")
                if d_type == "text_delta":
                    c_delta = str(delta.get("text") or "")
                elif d_type == "thinking_delta":
                    r_delta = str(delta.get("thinking") or "")
        elif ev_type == "message_start":
            msg = chunk.get("message") or {}
            usage = msg.get("usage") if isinstance(msg, dict) else None
            if isinstance(usage, dict):
                inp = int(usage.get("input_tokens") or 0)
                cache_read = int(usage.get("cache_read_input_tokens") or 0)
                cache_create = int(usage.get("cache_creation_input_tokens") or 0)
                usage_out["prompt_tokens"] = inp + cache_read + cache_create
                usage_out["cached_tokens"] = cache_read
        elif ev_type == "message_delta":
            usage = chunk.get("usage")
            if isinstance(usage, dict) and "output_tokens" in usage:
                usage_out["completion_tokens"] = int(usage["output_tokens"] or 0)

        return c_delta, r_delta, usage_out

    @staticmethod
    def _extract_gemini_chunk(chunk: dict[str, Any]) -> tuple[str, str, dict[str, int]]:
        c_delta = ""
        r_delta = ""
        usage_out: dict[str, int] = {}

        candidates = chunk.get("candidates")
        if isinstance(candidates, list) and candidates:
            content = candidates[0].get("content") or {}
            parts = content.get("parts") if isinstance(content, dict) else None
            if isinstance(parts, list):
                for part in parts:
                    if not isinstance(part, dict):
                        continue
                    text = part.get("text")
                    if not isinstance(text, str) or not text:
                        continue
                    if part.get("thought"):
                        r_delta += text
                    else:
                        c_delta += text

        meta = chunk.get("usageMetadata")
        if isinstance(meta, dict):
            if "promptTokenCount" in meta:
                usage_out["prompt_tokens"] = int(meta["promptTokenCount"] or 0)
            if "cachedContentTokenCount" in meta:
                usage_out["cached_tokens"] = int(meta["cachedContentTokenCount"] or 0)
            if "candidatesTokenCount" in meta:
                usage_out["completion_tokens"] = int(meta["candidatesTokenCount"] or 0)
            if "thoughtsTokenCount" in meta:
                usage_out["reasoning_tokens"] = int(meta["thoughtsTokenCount"] or 0)

        return c_delta, r_delta, usage_out


class _RetryableApiError(Exception):
    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def _parse_retry_after(header_val: str | None) -> float | None:
    if not header_val:
        return None
    try:
        val = float(header_val.strip())
        return max(0.5, min(val, 30.0))
    except ValueError:
        return None


_NON_CHAT_MODEL_SUBSTRINGS: tuple[str, ...] = (
    "embedding",
    "text-embedding",
    "whisper",
    "tts",
    "dall-e",
    "moderation",
    "omni-moderation",
    "rerank",
    "babbage",
    "davinci",
    "imagen",
    "veo-",
    "aqa",
)


def _is_probable_chat_model(model_id: str) -> bool:
    low = model_id.lower().strip()
    if not low:
        return False
    return not any(tok in low for tok in _NON_CHAT_MODEL_SUBSTRINGS)



async def discover_provider_models(
    *,
    provider: Literal["openai_compatible", "anthropic", "gemini"] = "openai_compatible",
    base_url: str | None = None,
    api_key_ref: str | None = None,
    inline_api_key: str | None = None,
    proxy_mode: Literal["system", "custom", "direct"] = "system",
    include_all: bool = False,
    key_vault: KeyVault | None = None,
    settings: Settings | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Query an upstream provider's /models endpoint and return clean selectable model IDs."""
    # Strip accidental trailing endpoint suffixes if user pasted full chat URL
    cleaned_base = (base_url or "").strip().rstrip("/")
    for suffix in ("/chat/completions", "/v1/messages", "/messages"):
        if cleaned_base.lower().endswith(suffix):
            cleaned_base = cleaned_base[: -len(suffix)].rstrip("/")

    explicit_ref = (api_key_ref or "").strip() or None
    explicit_inline = (inline_api_key or "").strip() or None

    # A vault key bound to a URL is only ever sent to that URL.
    if explicit_ref and not explicit_inline:
        bound = _vault_bound_base_url(key_vault, explicit_ref)
        if bound:
            cleaned_base = bound

    profile = ApiSeatProfile(
        provider=provider,
        model="gpt-4o",
        base_url=cleaned_base or None,
        api_key_ref=explicit_ref,
        api_key=explicit_inline,
        proxy_mode=proxy_mode,
    )
    resolved_base = profile.resolved_base_url()

    # Strict key selection: never guess keys from URL substrings or sole-vault-key fallback
    resolved_key: str | None = None
    if explicit_inline:
        resolved_key = explicit_inline
    elif explicit_ref:
        if key_vault is not None:
            resolved_key = key_vault.get_key(explicit_ref)
        else:
            _, raw_name = KeyVault._strip_ref_prefix(explicit_ref)
            if _is_allowed_env_key_name(raw_name):
                resolved_key = os.environ.get(raw_name) or os.environ.get(raw_name.upper())
        if not resolved_key:
            raise ArenaError(
                ErrorCode.ERR_UNAUTHORIZED,
                f"所选密钥引用 '{explicit_ref}' 未找到或不受支持（环境变量引用必须以 _API_KEY 结尾）。",
            )
    else:
        default_ref = profile.resolved_api_key_ref()
        bound = _vault_bound_base_url(key_vault, default_ref)
        if bound:
            if not cleaned_base or resolved_base.rstrip("/").lower() == bound.rstrip("/").lower():
                resolved_base = bound
                if key_vault is not None:
                    resolved_key = key_vault.get_key(default_ref)
            elif _is_loopback_url(resolved_base):
                resolved_key = "local-no-key"
            else:
                raise ArenaError(
                    ErrorCode.ERR_UNAUTHORIZED,
                    f"默认密钥 {default_ref.split(':', 1)[-1]} 已在密钥库绑定到 {_url_host(bound) or bound}，"
                    f"不会发送到 {_url_host(resolved_base) or resolved_base}。请显式选择对应密钥或直接粘贴 API Key。",
                )
        elif _implicit_env_ref_allowed(default_ref, resolved_base):
            if key_vault is not None:
                resolved_key = key_vault.get_key(default_ref)
            else:
                _, raw_name = KeyVault._strip_ref_prefix(default_ref)
                if _is_allowed_env_key_name(raw_name):
                    resolved_key = os.environ.get(raw_name) or os.environ.get(raw_name.upper())
        elif _is_loopback_url(resolved_base):
            resolved_key = "local-no-key"
        else:
            raise ArenaError(
                ErrorCode.ERR_UNAUTHORIZED,
                "使用自定义 Base URL 获取模型列表时，必须显式选择密钥或直接粘贴 API Key。",
            )

    if not resolved_key:
        if _is_loopback_url(resolved_base):
            resolved_key = "local-no-key"
        else:
            raise ArenaError(
                ErrorCode.ERR_UNAUTHORIZED,
                "未找到可用 API Key（请先在「密钥库」存入、下拉选择密钥，或直接粘贴 Key）。",
            )

    # Build httpx client honoring UPSTREAM_PROXY & loopback direct bypass
    eff_mode = proxy_mode
    if _is_loopback_url(resolved_base) and eff_mode != "custom":
        eff_mode = "direct"

    client_kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(connect=10.0, read=15.0, write=10.0, pool=10.0),
    }
    if http_transport is not None:
        client_kwargs["transport"] = http_transport
    if eff_mode == "direct":
        client_kwargs["trust_env"] = False
    elif eff_mode == "custom":
        client_kwargs["trust_env"] = False
        if settings and settings.upstream_proxy:
            client_kwargs["proxy"] = settings.upstream_proxy
    else:
        if settings and settings.upstream_proxy:
            client_kwargs["trust_env"] = False
            client_kwargs["proxy"] = settings.upstream_proxy
        else:
            client_kwargs["trust_env"] = True

    raw_models: list[dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            if provider == "gemini":
                root = resolved_base[:-7] if resolved_base.endswith("/v1beta") else resolved_base
                url = f"{root}/v1beta/models?pageSize=100"
                resp = await client.get(url, headers={"x-goog-api-key": resolved_key})
                if resp.status_code in (401, 403):
                    raise ArenaError(ErrorCode.ERR_UNAUTHORIZED, f"Gemini 密钥鉴权失败 ({resp.status_code})。")
                if resp.status_code >= 400:
                    raise ArenaError(ErrorCode.ERR_UPSTREAM_TIMEOUT, f"获取 Gemini 模型列表失败 ({resp.status_code})。")
                data = resp.json()
                for m in data.get("models", []):
                    if not isinstance(m, dict):
                        continue
                    methods = m.get("supportedGenerationMethods")
                    if isinstance(methods, list) and "generateContent" not in methods:
                        continue
                    mid = str(m.get("name", "")).removeprefix("models/").strip()
                    if mid:
                        raw_models.append(
                            {
                                "id": mid,
                                "label": str(m.get("displayName") or mid),
                                "owned_by": "google",
                                "created": 0,
                            }
                        )
            elif provider == "anthropic":
                url = f"{resolved_base}/models" if resolved_base.endswith("/v1") else f"{resolved_base}/v1/models"
                resp = await client.get(
                    url,
                    headers={
                        "x-api-key": resolved_key,
                        "anthropic-version": "2023-06-01",
                    },
                )
                if resp.status_code in (401, 403):
                    raise ArenaError(ErrorCode.ERR_UNAUTHORIZED, f"Anthropic 密钥鉴权失败 ({resp.status_code})。")
                if resp.status_code >= 400:
                    raise ArenaError(ErrorCode.ERR_UPSTREAM_TIMEOUT, f"获取 Anthropic 模型列表失败 ({resp.status_code})。")
                data = resp.json()
                items = data.get("data") if isinstance(data, dict) else []
                for m in items or []:
                    if isinstance(m, dict) and m.get("id"):
                        mid = str(m["id"]).strip()
                        raw_models.append(
                            {
                                "id": mid,
                                "label": str(m.get("display_name") or mid),
                                "owned_by": "anthropic",
                                "created": 0,
                            }
                        )
            else:
                candidate_urls = [f"{resolved_base}/models"]
                if not resolved_base.endswith("/v1"):
                    candidate_urls.append(f"{resolved_base}/v1/models")
                resp = None
                for idx, u in enumerate(candidate_urls):
                    resp = await client.get(u, headers={"Authorization": f"Bearer {resolved_key}"})
                    if resp.status_code == 404 and idx + 1 < len(candidate_urls):
                        continue
                    break
                assert resp is not None
                if resp.status_code in (401, 403):
                    raise ArenaError(ErrorCode.ERR_UNAUTHORIZED, f"API 密钥鉴权失败 ({resp.status_code})。")
                if resp.status_code >= 400:
                    raise ArenaError(
                        ErrorCode.ERR_UPSTREAM_TIMEOUT,
                        f"从 {resolved_base} 获取模型列表失败 (HTTP {resp.status_code})。",
                    )
                data = resp.json()
                items: list[Any] = []
                if isinstance(data, dict):
                    items = data.get("data") or data.get("models") or []
                elif isinstance(data, list):
                    items = data
                for m in items:
                    if isinstance(m, str) and m.strip():
                        raw_models.append({"id": m.strip(), "label": m.strip(), "owned_by": "", "created": 0})
                    elif isinstance(m, dict):
                        mid = str(m.get("id") or m.get("name") or "").removeprefix("models/").strip()
                        if mid:
                            created_val = m.get("created")
                            created_int = int(created_val) if isinstance(created_val, (int, float)) else 0
                            raw_models.append(
                                {
                                    "id": mid,
                                    "label": str(m.get("display_name") or m.get("name") or mid),
                                    "owned_by": str(m.get("owned_by") or ""),
                                    "created": created_int,
                                }
                            )
    except ArenaError:
        raise
    except httpx.HTTPError as exc:
        raise ArenaError(
            ErrorCode.ERR_UPSTREAM_TIMEOUT,
            f"连接模型服务商失败 ({resolved_base})：{exc}",
        ) from exc

    # Deduplicate and filter out obvious embedding/audio/image models unless include_all
    seen_ids: set[str] = set()
    filtered: list[dict[str, Any]] = []
    all_dedup: list[dict[str, Any]] = []
    for item in raw_models:
        mid = item["id"]
        if mid in seen_ids:
            continue
        seen_ids.add(mid)
        all_dedup.append(item)
        if include_all or _is_probable_chat_model(mid):
            filtered.append(item)

    # If filtering removed everything (unusual custom naming), keep all
    final_list = filtered if filtered else all_dedup
    final_list.sort(key=lambda x: (-int(x.get("created") or 0), str(x["id"]).lower()))
    clean_models = [
        {"id": m["id"], "label": m["label"], "owned_by": m["owned_by"]}
        for m in final_list
    ]
    return {
        "ok": True,
        "provider": provider,
        "base_url": resolved_base,
        "count": len(clean_models),
        "models": clean_models,
    }
