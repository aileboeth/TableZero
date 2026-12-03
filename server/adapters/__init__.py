"""TableZero hybrid seat adapters package (`server/adapters/`).

Exposes canonical factory entrypoints required by `server/core/adapter_api.py`:
- `create_key_vault(settings: Settings) -> KeyVaultProtocol`
- `create_prompt_generator(settings: Settings) -> PromptGeneratorProtocol`
- `create_seat_manager(settings: Settings, key_vault: KeyVaultProtocol | None = None) -> SeatManagerProtocol`
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from server.adapters.api_hosted import (
    ApiHostedSeatAdapter,
    ApiSeatProfile,
    KeyVault,
    clean_and_parse_action_json,
    estimate_api_cost_usd,
)
from server.adapters.cli_pull import CliPullSeatAdapter, TurnMailbox
from server.adapters.human_web import HumanWebSeatAdapter
from server.adapters.manager import SeatManager
from server.adapters.prompt_templates import PromptGenerator
from server.adapters.rule_bot import RuleBotSeatAdapter
from server.core.adapter_api import (
    KeyVaultProtocol,
    PromptGeneratorProtocol,
    SeatManagerProtocol,
)

if TYPE_CHECKING:
    from server.config import Settings

__all__ = [
    "ApiHostedSeatAdapter",
    "ApiSeatProfile",
    "CliPullSeatAdapter",
    "HumanWebSeatAdapter",
    "KeyVault",
    "PromptGenerator",
    "RuleBotSeatAdapter",
    "SeatManager",
    "TurnMailbox",
    "clean_and_parse_action_json",
    "create_key_vault",
    "create_prompt_generator",
    "create_seat_manager",
    "estimate_api_cost_usd",
]


def create_key_vault(settings: Settings) -> KeyVaultProtocol:
    """Create the in-memory + .env.local/.env BYOK KeyVault."""
    return KeyVault(settings=settings)


def create_prompt_generator(settings: Settings) -> PromptGeneratorProtocol:
    """Create the PowerShell / Bash / MCP join & nudge prompt generator."""
    return PromptGenerator(settings=settings)


def create_seat_manager(
    settings: Settings,
    key_vault: KeyVaultProtocol | None = None,
) -> SeatManagerProtocol:
    """Create the unified SeatManager orchestrating all Pull and Push seat adapters."""
    vault = key_vault if key_vault is not None else create_key_vault(settings)
    prompt_gen = PromptGenerator(settings=settings)
    return SeatManager(settings=settings, key_vault=vault, prompt_generator=prompt_gen)
