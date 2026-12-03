"""Auto-discovery registry for backend GamePlugin implementations."""

from __future__ import annotations

import importlib
import logging
from pathlib import Path

from server.core.errors import PluginNotFoundError
from server.core.plugin_api import GameManifest, GamePlugin

logger = logging.getLogger(__name__)

_REQUIRED_METHODS = (
    "validate_config",
    "render_rules_prompt",
    "render_private_brief",
    "init_state",
    "get_turn_policy",
    "get_exited_seats",
    "get_legal_actions",
    "validate_action",
    "default_action",
    "apply_action",
    "resolve_batch",
    "advance_system_phase",
    "apply_god_card",
    "render_view",
    "check_outcome",
)


class PluginRegistry:
    """Discovers and manages GamePlugins from `server/games/*/plugin.py`."""

    def __init__(self) -> None:
        self._plugins: dict[str, GamePlugin] = {}

    def register(self, plugin: GamePlugin) -> None:
        self._validate_plugin(plugin)
        game_id = plugin.manifest.game_id
        if game_id in self._plugins:
            logger.info("Overwriting registered GamePlugin '%s'", game_id)
        self._plugins[game_id] = plugin
        logger.info(
            "Registered GamePlugin '%s' v%s (%s)",
            game_id,
            plugin.manifest.version,
            plugin.manifest.name,
        )

    def discover(self, games_dir: Path | None = None) -> list[str]:
        """Scan `server/games/*/plugin.py`, skipping `_`-prefixed directories."""
        if games_dir is None:
            games_dir = Path(__file__).resolve().parent.parent / "games"
        if not games_dir.is_dir():
            logger.info("Games directory %s does not exist yet; skipping auto-discovery.", games_dir)
            return []

        discovered: list[str] = []
        for entry in sorted(games_dir.iterdir()):
            if not entry.is_dir() or entry.name.startswith("_"):
                continue
            plugin_file = entry / "plugin.py"
            if not plugin_file.is_file():
                continue
            module_name = f"server.games.{entry.name}.plugin"
            try:
                module = importlib.import_module(module_name)
                plugin = getattr(module, "PLUGIN", None)
                if plugin is None:
                    logger.warning("Module %s does not export PLUGIN; skipped.", module_name)
                    continue
                self.register(plugin)
                discovered.append(plugin.manifest.game_id)
            except Exception as exc:
                logger.exception("Failed loading GamePlugin from %s: %s", module_name, exc)
        return discovered

    def get(self, game_id: str) -> GamePlugin:
        plugin = self._plugins.get(game_id)
        if plugin is None:
            raise PluginNotFoundError(game_id, available=self.list_game_ids())
        return plugin

    def has(self, game_id: str) -> bool:
        return game_id in self._plugins

    def list_game_ids(self) -> list[str]:
        return sorted(self._plugins.keys())

    def list_manifests(self) -> list[GameManifest]:
        return [self._plugins[gid].manifest for gid in self.list_game_ids()]

    @staticmethod
    def _validate_plugin(plugin: object) -> None:
        manifest = getattr(plugin, "manifest", None)
        if not isinstance(manifest, GameManifest):
            raise TypeError(f"Plugin {plugin!r} must expose a GameManifest `manifest` property.")
        missing = [m for m in _REQUIRED_METHODS if not callable(getattr(plugin, m, None))]
        if missing:
            raise TypeError(
                f"Plugin '{manifest.game_id}' is missing required GamePlugin methods: {missing}"
            )
