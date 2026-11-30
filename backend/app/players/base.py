from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from app.engine import ActionCmd, GameState, InitConfig

if TYPE_CHECKING:
    from app.engine import GameEngine


class IPlayer(ABC):
    """Unified asynchronous interface for human WebSocket players and native/AI bots."""

    @abstractmethod
    def get_id(self) -> int:
        """Return the player's integer ID (0 .. p-1) within the match."""
        raise NotImplementedError

    @abstractmethod
    async def on_game_init(self, init_config: InitConfig) -> None:
        """Initialize player with static match parameters before beat 0."""
        raise NotImplementedError

    @abstractmethod
    async def on_beat_start(
        self,
        engine: "GameEngine",
        valid_masks: dict[int, dict[str, bool]],
        timestamp_ms: int,
    ) -> None:
        """Notify player of the new beat's state without blocking the beat loop."""
        raise NotImplementedError

    @abstractmethod
    async def harvest_action(self, timeout_ms: float) -> ActionCmd:
        """Collect the player's committed ActionCmd at Cutoff within `timeout_ms`."""
        raise NotImplementedError
