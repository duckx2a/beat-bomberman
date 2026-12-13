from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .game_room import GameRoom, RoomParticipant


class IRoomState(ABC):
    """State pattern interface governing room behavior across lifecycle phases."""

    phase_name: str

    @abstractmethod
    async def handle_message(
        self,
        room: "GameRoom",
        participant: "RoomParticipant",
        payload: dict[str, Any],
    ) -> None:
        """Handle an incoming WebSocket JSON command from a connected human participant."""
        raise NotImplementedError

    @abstractmethod
    async def handle_disconnect(
        self,
        room: "GameRoom",
        participant: "RoomParticipant",
    ) -> None:
        """Handle WebSocket disconnection of a human participant."""
        raise NotImplementedError


class WaitingState(IRoomState):
    """Lobby waiting room state: manage ready checks, bots, config, and match start."""

    phase_name = "waiting"

    async def handle_message(
        self,
        room: "GameRoom",
        participant: "RoomParticipant",
        payload: dict[str, Any],
    ) -> None:
        msg_type = payload.get("type")
        if msg_type == "SET_READY":
            participant.ready = bool(payload.get("ready", not participant.ready))
            await room.broadcast_room_state()
        elif msg_type == "ADD_BOT":
            try:
                room.add_bot(
                    name=payload.get("name"),
                    difficulty=payload.get("difficulty"),
                )
            except ValueError as exc:
                await room.send_to_participant(participant, {"type": "ERROR", "message": str(exc)})
                return
            await room.broadcast_room_state()
        elif msg_type == "SET_BOT_DIFFICULTY":
            slot_id = payload.get("slot_id")
            difficulty = payload.get("difficulty")
            if not isinstance(slot_id, str) or not isinstance(difficulty, str):
                await room.send_to_participant(
                    participant,
                    {"type": "ERROR", "message": "SET_BOT_DIFFICULTY requires string slot_id and difficulty"},
                )
                return
            try:
                updated = room.set_bot_difficulty(slot_id, difficulty)
            except ValueError as exc:
                await room.send_to_participant(participant, {"type": "ERROR", "message": str(exc)})
                return
            if not updated:
                await room.send_to_participant(
                    participant,
                    {"type": "ERROR", "message": f"Bot slot not found: {slot_id}"},
                )
                return
            await room.broadcast_room_state()
        elif msg_type == "REMOVE_BOT":
            room.remove_bot(payload.get("slot_id"))
            await room.broadcast_room_state()
        elif msg_type == "UPDATE_CONFIG":
            try:
                room.update_config(
                    bpm=payload.get("bpm"),
                    cutoff_ms=payload.get("cutoff_ms"),
                    max_players=payload.get("max_players"),
                    map_preset=payload.get("map_preset"),
                    shrink_pace=payload.get("shrink_pace"),
                )
            except ValueError as exc:
                await room.send_to_participant(participant, {"type": "ERROR", "message": str(exc)})
                return
            await room.broadcast_room_state()
        elif msg_type == "START_GAME":
            ok, reason = room.can_start()
            if not ok:
                await room.send_to_participant(participant, {"type": "ERROR", "message": reason})
                return
            await room.start_match()
        else:
            await room.send_to_participant(
                participant,
                {"type": "ERROR", "message": f"Unsupported command in waiting state: {msg_type}"},
            )

    async def handle_disconnect(
        self,
        room: "GameRoom",
        participant: "RoomParticipant",
    ) -> None:
        room.remove_participant(participant.slot_id)
        await room.broadcast_room_state()


class PlayingState(IRoomState):
    """Active match state: route ACTION_CMD packets and mark disconnects for engine elimination."""

    phase_name = "playing"

    async def handle_message(
        self,
        room: "GameRoom",
        participant: "RoomParticipant",
        payload: dict[str, Any],
    ) -> None:
        if payload.get("type") == "ACTION_CMD":
            room.route_action_cmd(participant, payload)

    async def handle_disconnect(
        self,
        room: "GameRoom",
        participant: "RoomParticipant",
    ) -> None:
        room.mark_playing_disconnect(participant)


class FinishedState(IRoomState):
    """Post-match state: display rankings and optionally return to lobby for rematch."""

    phase_name = "finished"

    async def handle_message(
        self,
        room: "GameRoom",
        participant: "RoomParticipant",
        payload: dict[str, Any],
    ) -> None:
        msg_type = payload.get("type")
        if msg_type == "RETURN_TO_LOBBY":
            await room.reset_to_lobby()

    async def handle_disconnect(
        self,
        room: "GameRoom",
        participant: "RoomParticipant",
    ) -> None:
        room.remove_participant(participant.slot_id)
        await room.broadcast_room_state()
