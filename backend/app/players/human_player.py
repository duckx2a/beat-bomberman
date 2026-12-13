from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from app.engine import ActionCmd, InitConfig, Move
from fastapi import WebSocket

from .base import IPlayer

if TYPE_CHECKING:
    from app.engine import GameEngine

WS_SEND_TIMEOUT_S = 0.5


class WebSocketHumanPlayer(IPlayer):
    """Player proxy bridging a live WebSocket client into the authoritative beat loop."""

    def __init__(self, player_id: int, name: str, websocket: WebSocket) -> None:
        self.player_id = player_id
        self.name = name
        self.websocket = websocket
        self.connected = True
        self._current_turn: int = 0
        self._buffered_cmd: ActionCmd = ActionCmd(move=Move.STAY, bomb=0, turn=0)
        self._locked_event = asyncio.Event()

    def get_id(self) -> int:
        return self.player_id

    def mark_disconnected(self) -> None:
        """Mark the human socket as disconnected so Phase 1 eliminates the player."""
        self.connected = False
        self._buffered_cmd = ActionCmd(move=Move.STAY, bomb=0, turn=self._current_turn, disconnected=True)
        self._locked_event.set()

    async def send_json(self, payload: dict[str, Any], timeout_s: float = WS_SEND_TIMEOUT_S) -> bool:
        """Send JSON packet safely; marks player disconnected on socket failure or timeout."""
        if not self.connected:
            return False
        try:
            await asyncio.wait_for(self.websocket.send_json(payload), timeout=timeout_s)
            return True
        except Exception:
            self.mark_disconnected()
            return False

    async def on_game_init(self, init_config: InitConfig) -> None:
        await self.send_json(init_config.to_packet(self.player_id))

    async def on_beat_start(
        self,
        engine: "GameEngine",
        beat_packet: dict[str, Any],
    ) -> None:
        self._current_turn = engine.state.turn
        if not self.connected:
            self._buffered_cmd = ActionCmd(move=Move.STAY, bomb=0, turn=self._current_turn, disconnected=True)
            self._locked_event.set()
            return

        self._buffered_cmd = ActionCmd(move=Move.STAY, bomb=0, turn=self._current_turn)
        self._locked_event.clear()
        await self.send_json(beat_packet)

    def receive_action_packet(self, payload: dict[str, Any]) -> None:
        """Buffer an incoming ACTION_CMD packet; silently ignore malformed packets."""
        if not self.connected:
            return
        turn = payload.get("turn")
        if turn is not None and turn != self._current_turn:
            return

        raw_move = payload.get("move", Move.STAY)
        try:
            move = raw_move if isinstance(raw_move, Move) else Move(raw_move)
        except ValueError:
            # Malformed move value; ignore packet
            return

        bomb_raw = payload.get("bomb", 0)
        if isinstance(bomb_raw, bool) or bomb_raw not in (0, 1):
            return

        self._buffered_cmd = ActionCmd(move=move, bomb=bomb_raw, turn=self._current_turn)
        if payload.get("locked", True):
            self._locked_event.set()

    async def harvest_action(self, timeout_ms: float) -> ActionCmd:
        if not self.connected:
            return ActionCmd(move=Move.STAY, bomb=0, turn=self._current_turn, disconnected=True)

        if not self._locked_event.is_set() and timeout_ms > 0:
            try:
                await asyncio.wait_for(self._locked_event.wait(), timeout=timeout_ms / 1000.0)
            except asyncio.TimeoutError:
                pass

        if not self.connected:
            return ActionCmd(move=Move.STAY, bomb=0, turn=self._current_turn, disconnected=True)
        return self._buffered_cmd
