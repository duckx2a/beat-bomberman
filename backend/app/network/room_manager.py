from __future__ import annotations

import asyncio
import uuid
from typing import Optional

from .game_room import GameRoom
from .room_state import WaitingState


class RoomManager:
    """In-memory registry for active BeatBomberman game rooms."""

    def __init__(self) -> None:
        self._rooms: dict[str, GameRoom] = {}

    def create_room(
        self,
        name: str = "Beat Arena",
        bpm: int = 70,
        cutoff_ms: int = 120,
        max_players: int = 4,
        map_preset: str = "classic",
        shrink_pace: str = "fast",
    ) -> GameRoom:
        room_id = uuid.uuid4().hex[:6].upper()
        while room_id in self._rooms:
            room_id = uuid.uuid4().hex[:6].upper()
        clean_name = (name or "").strip()[:32] or f"Room {room_id}"
        room = GameRoom(
            room_id=room_id,
            name=clean_name,
            bpm=bpm,
            cutoff_ms=cutoff_ms,
            max_players=max_players,
            map_preset=map_preset,
            shrink_pace=shrink_pace,
        )
        self._rooms[room_id] = room
        return room

    def get_room(self, room_id: str) -> Optional[GameRoom]:
        return self._rooms.get(room_id.upper())

    def list_rooms(self) -> list[dict]:
        return [room.to_summary_dict() for room in self._rooms.values()]

    async def cleanup_if_empty(self, room_id: str) -> None:
        room = self.get_room(room_id)
        if room is None:
            return
        if not room.has_connected_humans():
            # Keep empty rooms only while in WaitingState with bots? No, clean up if 0 humans and not waiting freshly created?
            # Actually allow freshly created rooms (0 participants) to remain listed until someone joins & leaves,
            # or clean up once all humans have left a started/used room.
            if not isinstance(room.state, WaitingState) or any(p.is_bot for p in room.participants):
                await room.shutdown()
                self._rooms.pop(room.room_id, None)

    async def remove_room(self, room_id: str) -> bool:
        room = self._rooms.pop(room_id.upper(), None)
        if room is None:
            return False
        await room.shutdown()
        return True

    async def shutdown_all(self) -> None:
        await asyncio.gather(*(room.shutdown() for room in list(self._rooms.values())))
        self._rooms.clear()
