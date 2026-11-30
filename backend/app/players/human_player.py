from __future__ import annotations

import asyncio
from typing import Any, Optional, TYPE_CHECKING

from fastapi import WebSocket

from app.engine import ActionCmd, InitConfig, VALID_MOVES
from .base import IPlayer

if TYPE_CHECKING:
    from app.engine import GameEngine


class WebSocketHumanPlayer(IPlayer):
    """Player proxy bridging a live WebSocket client into the authoritative beat loop."""

    def __init__(self, player_id: int, name: str, websocket: WebSocket) -> None:
        self.player_id = player_id
        self.name = name
        self.websocket = websocket
        self.connected = True
        self._current_turn: int = 0
        self._buffered_cmd: ActionCmd = ActionCmd(move="S", bomb=0, turn=0)
        self._locked_event = asyncio.Event()

    def get_id(self) -> int:
        return self.player_id

    def mark_disconnected(self) -> None:
        """Mark the human socket as disconnected so Phase 1 eliminates the player."""
        self.connected = False
        self._buffered_cmd = ActionCmd(move="S", bomb=0, turn=self._current_turn, disconnected=True)
        self._locked_event.set()

    async def send_json(self, payload: dict[str, Any]) -> bool:
        """Send JSON packet safely; marks player disconnected on socket failure."""
        if not self.connected:
            return False
        try:
            await self.websocket.send_json(payload)
            return True
        except Exception:
            self.mark_disconnected()
            return False

    async def on_game_init(self, init_config: InitConfig) -> None:
        await self.send_json(init_config.to_packet(self.player_id))

    async def on_beat_start(
        self,
        engine: "GameEngine",
        valid_masks: dict[int, dict[str, bool]],
        timestamp_ms: int,
    ) -> None:
        self._current_turn = engine.state.turn
        if not self.connected:
            self._buffered_cmd = ActionCmd(move="S", bomb=0, turn=self._current_turn, disconnected=True)
            self._locked_event.set()
            return

        self._buffered_cmd = ActionCmd(move="S", bomb=0, turn=self._current_turn)
        self._locked_event.clear()
        packet = engine.serialize_beat_state(
            player_id=self.player_id,
            valid_masks=valid_masks,
            timestamp_ms=timestamp_ms,
        )
        await self.send_json(packet)

    def receive_action_packet(self, payload: dict[str, Any]) -> None:
        """Buffer an incoming ACTION_CMD packet from the WebSocket receiver."""
        if not self.connected:
            return
        turn = payload.get("turn")
        if turn is not None and turn != self._current_turn:
            return

        move = payload.get("move", "S")
        bomb_raw = payload.get("bomb", 0)
        bomb = bomb_raw if isinstance(bomb_raw, int) and not isinstance(bomb_raw, bool) else 0
        if move not in VALID_MOVES or bomb not in (0, 1):
            self._buffered_cmd = ActionCmd(move=str(move), bomb=bomb, turn=self._current_turn)
            self._locked_event.set()
            return

        self._buffered_cmd = ActionCmd(move=move, bomb=bomb, turn=self._current_turn)
        if payload.get("locked", True):
            self._locked_event.set()

    async def harvest_action(self, timeout_ms: float) -> ActionCmd:
        if not self.connected:
            return ActionCmd(move="S", bomb=0, turn=self._current_turn, disconnected=True)

        if not self._locked_event.is_set() and timeout_ms > 0:
            try:
                await asyncio.wait_for(self._locked_event.wait(), timeout=timeout_ms / 1000.0)
            except asyncio.TimeoutError:
                pass

        if not self.connected:
            return ActionCmd(move="S", bomb=0, turn=self._current_turn, disconnected=True)
        return self._buffered_cmd
