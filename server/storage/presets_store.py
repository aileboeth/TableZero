"""Server-persisted seat lineup / roster template store (atomic JSON, zero secret persistence).

Stores reusable match seat configurations at `settings.resolved_data_dir / "lineup_presets.json"`.
Security invariant: raw API keys (`api_key`, `inline_api_key`, `raw_api_key`, `inline_key`, etc.)
are ALWAYS stripped recursively before anything touches disk.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import tempfile
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from server.core.models import utc_now

logger = logging.getLogger(__name__)

# Strict allowlist of safe, non-secret seat template fields persisted to disk.
SAFE_SEAT_TEMPLATE_FIELDS: tuple[str, ...] = (
    "display_name",
    "avatar_color",
    "adapter_type",
    "model_label",
    "provider",
    "model",
    "base_url",
    "api_key_ref",
    "reasoning_effort",
    "proxy_mode",
    "total_turn_timeout_sec",
    "archetype",
    "voice_id",
    "brand",
)

# Secret keys stripped recursively at every nesting depth before persistence.
FORBIDDEN_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "inline_api_key",
        "raw_api_key",
        "inline_key",
        "secret_key",
        "access_token",
        "seat_token",
        "god_token",
        "authorization",
        "x-api-key",
        "x-goog-api-key",
    }
)

_LINEUP_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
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


def strip_secret_keys_recursive(value: Any) -> Any:
    """Recursively remove raw secret keys from arbitrarily nested dicts/lists."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_low = str(k).strip().lower()
            if key_low in FORBIDDEN_SECRET_KEYS:
                continue
            cleaned[k] = strip_secret_keys_recursive(v)
        return cleaned
    if isinstance(value, list):
        return [strip_secret_keys_recursive(item) for item in value]
    return value


def sanitize_seat_template(raw_seat: dict[str, Any]) -> dict[str, Any]:
    """Strip secrets recursively and keep ONLY allowlisted safe seat fields."""
    if not isinstance(raw_seat, dict):
        raise ValueError("Each seat template must be a JSON object.")

    cleaned = strip_secret_keys_recursive(raw_seat)
    nested_cfg = cleaned.get("adapter_config")
    nested_dict = nested_cfg if isinstance(nested_cfg, dict) else {}

    out: dict[str, Any] = {}
    for field in SAFE_SEAT_TEMPLATE_FIELDS:
        val = cleaned.get(field)
        if val is None and field == "api_key_ref":
            val = cleaned.get("key_ref") or cleaned.get("api_key_env_ref")
        if val is None and nested_dict:
            val = nested_dict.get(field)
            if val is None and field == "api_key_ref":
                val = nested_dict.get("key_ref") or nested_dict.get("api_key_env_ref")
        if val is None:
            continue

        if field == "total_turn_timeout_sec":
            try:
                num = float(val)
            except (TypeError, ValueError):
                continue
            if num < 0:
                num = 0.0
            out[field] = int(num) if num.is_integer() else round(num, 2)
        elif field == "archetype" and isinstance(val, str):
            clean_arch = val.strip()[:64]
            if clean_arch:
                out[field] = clean_arch
        elif isinstance(val, str):
            out[field] = val.strip()
        elif isinstance(val, (int, float, bool)):
            out[field] = val

    return strip_secret_keys_recursive(out)


class LineupPreset(BaseModel):
    """Canonical schema of a saved lineup preset."""

    id: str
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=200)
    updated_at: str
    seats: list[dict[str, Any]] = Field(default_factory=list)


class LineupPresetsStore:
    """Thread-safe, atomically persisted JSON store for reusable seat lineup presets."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = _get_path_lock(path)

    def _backup_corrupt_unlocked(self, reason: str) -> Path | None:
        """Preserve a corrupt lineup file as `.corrupt` (never silently clobber user data)."""
        if not self.path.is_file():
            return None
        candidate = self.path.with_name(f"{self.path.name}.corrupt")
        if candidate.exists():
            stamp = utc_now().strftime("%Y%m%d-%H%M%S")
            candidate = self.path.with_name(
                f"{self.path.name}.corrupt.{stamp}-{secrets.token_hex(2)}"
            )
        os.replace(self.path, candidate)
        logger.warning(
            "Corrupt lineup presets file '%s' (%s); backed up to '%s'.",
            self.path,
            reason,
            candidate,
        )
        return candidate

    def _read_unlocked(self, *, for_write: bool = False) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            raw_text = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            logger.warning("Failed to read lineup presets file '%s': %s", self.path, exc)
            if for_write:
                raise
            return []

        if not raw_text.strip():
            return []

        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            self._backup_corrupt_unlocked(f"invalid JSON: {exc}")
            return []

        items: list[Any]
        if isinstance(data, dict) and isinstance(data.get("lineups"), list):
            items = data["lineups"]
        elif isinstance(data, list):
            items = data
        else:
            self._backup_corrupt_unlocked(f"unexpected root type {type(data).__name__}")
            return []

        normalized: list[dict[str, Any]] = []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            lid = str(entry.get("id") or "").strip()
            name = str(entry.get("name") or "").strip()
            if not lid or not name:
                continue
            desc = str(entry.get("description") or "").strip()[:200]
            updated_at = str(entry.get("updated_at") or utc_now().isoformat())
            raw_seats = entry.get("seats")
            safe_seats = (
                [sanitize_seat_template(s) for s in raw_seats if isinstance(s, dict)]
                if isinstance(raw_seats, list)
                else []
            )
            normalized.append(
                {
                    "id": lid,
                    "name": name[:60],
                    "description": desc,
                    "updated_at": updated_at,
                    "seats": safe_seats,
                }
            )
        return normalized

    def _write_atomic_unlocked(self, lineups: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Final defense-in-depth strip before serialization
        safe_payload = strip_secret_keys_recursive(
            {
                "version": 1,
                "lineups": lineups,
            }
        )
        serialized = json.dumps(safe_payload, ensure_ascii=False, indent=2) + "\n"

        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent),
            prefix=".lineup_presets.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def list_lineups(self) -> list[dict[str, Any]]:
        with self._lock:
            items = self._read_unlocked()
        items.sort(key=lambda item: str(item.get("updated_at", "")), reverse=True)
        return items

    def get_lineup(self, lineup_id: str) -> dict[str, Any] | None:
        target = lineup_id.strip()
        if not target:
            return None
        with self._lock:
            for item in self._read_unlocked():
                if item.get("id") == target:
                    return item
        return None

    def upsert_lineup(
        self,
        *,
        name: str,
        seats: list[dict[str, Any]],
        description: str = "",
        lineup_id: str | None = None,
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 60:
            raise ValueError("Lineup preset 'name' must be 1..60 characters.")
        clean_desc = (description or "").strip()
        if len(clean_desc) > 200:
            raise ValueError("Lineup preset 'description' must be at most 200 characters.")

        if lineup_id is not None and lineup_id.strip():
            clean_id = lineup_id.strip()
            if not _LINEUP_ID_RE.match(clean_id):
                raise ValueError("Invalid lineup preset 'id' format.")
        else:
            clean_id = f"lp_{secrets.token_hex(4)}"

        if not isinstance(seats, list):
            raise ValueError("Lineup preset 'seats' must be a list.")
        safe_seats = [sanitize_seat_template(seat) for seat in seats]

        preset = LineupPreset(
            id=clean_id,
            name=clean_name,
            description=clean_desc,
            updated_at=utc_now().isoformat(),
            seats=safe_seats,
        ).model_dump(mode="json")

        with self._lock:
            items = self._read_unlocked(for_write=True)
            updated = False
            for idx, existing in enumerate(items):
                if existing.get("id") == clean_id:
                    items[idx] = preset
                    updated = True
                    break
            if not updated:
                items.append(preset)
            self._write_atomic_unlocked(items)
        return preset

    def delete_lineup(self, lineup_id: str) -> bool:
        target = lineup_id.strip()
        if not target:
            return False
        with self._lock:
            items = self._read_unlocked(for_write=True)
            kept = [item for item in items if item.get("id") != target]
            if len(kept) == len(items):
                return False
            self._write_atomic_unlocked(kept)
            return True


# ---------------------------------------------------------------------------
# Per-Model Single-Seat Preset Store (`data/model_presets.json`)
# ---------------------------------------------------------------------------

_BRAND_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


class ModelPreset(BaseModel):
    """Canonical schema of a saved single-seat model template grouped by brand/model family."""

    id: str
    brand: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=200)
    updated_at: str
    seat: dict[str, Any] = Field(default_factory=dict)


class ModelPresetsStore:
    """Thread-safe, atomically persisted JSON store for per-model multi-slot seat templates.

    Each model brand (e.g. `gpt`, `grok`, `deepseek`, `qwen`, `claude`, `gemini`, `codex`,
    `custom`) can store multiple named templates and switch freely between them.
    Raw API keys are ALWAYS stripped recursively before anything touches disk.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = _get_path_lock(path)

    def _backup_corrupt_unlocked(self, reason: str) -> Path | None:
        if not self.path.is_file():
            return None
        candidate = self.path.with_name(f"{self.path.name}.corrupt")
        if candidate.exists():
            stamp = utc_now().strftime("%Y%m%d-%H%M%S")
            candidate = self.path.with_name(
                f"{self.path.name}.corrupt.{stamp}-{secrets.token_hex(2)}"
            )
        os.replace(self.path, candidate)
        logger.warning(
            "Corrupt model presets file '%s' (%s); backed up to '%s'.",
            self.path,
            reason,
            candidate,
        )
        return candidate

    def _read_unlocked(self, *, for_write: bool = False) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            raw_text = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            logger.warning("Failed to read model presets file '%s': %s", self.path, exc)
            if for_write:
                raise
            return []

        if not raw_text.strip():
            return []

        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            self._backup_corrupt_unlocked(f"invalid JSON: {exc}")
            return []

        items: list[Any]
        if isinstance(data, dict) and isinstance(data.get("presets"), list):
            items = data["presets"]
        elif isinstance(data, list):
            items = data
        else:
            self._backup_corrupt_unlocked(f"unexpected root type {type(data).__name__}")
            return []

        normalized: list[dict[str, Any]] = []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            pid = str(entry.get("id") or "").strip()
            brand = str(entry.get("brand") or "").strip().lower()
            name = str(entry.get("name") or "").strip()
            if not pid or not brand or not name:
                continue
            desc = str(entry.get("description") or "").strip()[:200]
            updated_at = str(entry.get("updated_at") or utc_now().isoformat())
            raw_seat = entry.get("seat")
            safe_seat = sanitize_seat_template(raw_seat) if isinstance(raw_seat, dict) else {}
            safe_seat["brand"] = brand
            normalized.append(
                {
                    "id": pid,
                    "brand": brand[:32],
                    "name": name[:60],
                    "description": desc,
                    "updated_at": updated_at,
                    "seat": safe_seat,
                }
            )
        return normalized

    def _write_atomic_unlocked(self, presets: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        safe_payload = strip_secret_keys_recursive(
            {
                "version": 1,
                "presets": presets,
            }
        )
        serialized = json.dumps(safe_payload, ensure_ascii=False, indent=2) + "\n"

        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent),
            prefix=".model_presets.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def list_presets(self, *, brand: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = self._read_unlocked()
        if brand is not None and brand.strip():
            target_brand = brand.strip().lower()
            items = [item for item in items if str(item.get("brand", "")).lower() == target_brand]
        items.sort(key=lambda item: str(item.get("updated_at", "")), reverse=True)
        return items

    def get_preset(self, preset_id: str) -> dict[str, Any] | None:
        target = preset_id.strip()
        if not target:
            return None
        with self._lock:
            for item in self._read_unlocked():
                if item.get("id") == target:
                    return item
        return None

    def upsert_preset(
        self,
        *,
        brand: str,
        name: str,
        seat: dict[str, Any],
        description: str = "",
        preset_id: str | None = None,
    ) -> dict[str, Any]:
        clean_brand = brand.strip().lower()
        if not clean_brand or not _BRAND_KEY_RE.match(clean_brand):
            raise ValueError("Model preset 'brand' must be 1..32 alphanumeric/dash/underscore characters.")
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 60:
            raise ValueError("Model preset 'name' must be 1..60 characters.")
        clean_desc = (description or "").strip()
        if len(clean_desc) > 200:
            raise ValueError("Model preset 'description' must be at most 200 characters.")

        if preset_id is not None and preset_id.strip():
            clean_id = preset_id.strip()
            if not _LINEUP_ID_RE.match(clean_id):
                raise ValueError("Invalid model preset 'id' format.")
        else:
            clean_id = f"mp_{secrets.token_hex(4)}"

        if not isinstance(seat, dict):
            raise ValueError("Model preset 'seat' must be a JSON object.")
        safe_seat = sanitize_seat_template(seat)
        safe_seat["brand"] = clean_brand

        preset = ModelPreset(
            id=clean_id,
            brand=clean_brand,
            name=clean_name,
            description=clean_desc,
            updated_at=utc_now().isoformat(),
            seat=safe_seat,
        ).model_dump(mode="json")

        with self._lock:
            items = self._read_unlocked(for_write=True)
            updated = False
            for idx, existing in enumerate(items):
                if existing.get("id") == clean_id:
                    items[idx] = preset
                    updated = True
                    break
            if not updated:
                items.append(preset)
            self._write_atomic_unlocked(items)
        return preset

    def delete_preset(self, preset_id: str) -> bool:
        target = preset_id.strip()
        if not target:
            return False
        with self._lock:
            items = self._read_unlocked(for_write=True)
            kept = [item for item in items if item.get("id") != target]
            if len(kept) == len(items):
                return False
            self._write_atomic_unlocked(kept)
            return True
