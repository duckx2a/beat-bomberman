from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

from app.network import RoomManager
from app.players import VALID_DIFFICULTIES, is_native_cpp_available
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field


class CreateRoomRequest(BaseModel):
    name: str = Field(default="Beat Arena", max_length=32)
    bpm: int = Field(default=70, ge=30, le=1200)
    cutoff_ms: int = Field(default=120, ge=20, le=400)
    max_players: int = Field(default=4, ge=2, le=10)
    map_preset: str = Field(default="classic", max_length=16)
    shrink_pace: str = Field(default="fast", max_length=16)


class AddBotRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=24)
    difficulty: str = Field(default="normal", max_length=16)


class UpdateBotDifficultyRequest(BaseModel):
    difficulty: str = Field(max_length=16)


def create_app() -> FastAPI:
    room_manager = RoomManager()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        await room_manager.shutdown_all()

    app = FastAPI(title="BeatBomberman Server", version="0.1.0", lifespan=lifespan)
    app.state.room_manager = room_manager

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/ai/status")
    async def ai_status() -> dict[str, object]:
        return {
            "cpp_ai_enabled": is_native_cpp_available(),
            "difficulties": list(VALID_DIFFICULTIES),
        }

    @app.get("/api/rooms")
    async def list_rooms() -> dict[str, list[dict]]:
        return {"rooms": room_manager.list_rooms()}

    @app.post("/api/rooms")
    async def create_room(req: CreateRoomRequest) -> dict:
        try:
            room = room_manager.create_room(
                name=req.name,
                bpm=req.bpm,
                cutoff_ms=req.cutoff_ms,
                max_players=req.max_players,
                map_preset=req.map_preset,
                shrink_pace=req.shrink_pace,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return room.to_room_state_packet()

    @app.get("/api/rooms/{room_id}")
    async def get_room(room_id: str) -> dict:
        room = room_manager.get_room(room_id)
        if room is None:
            raise HTTPException(status_code=404, detail="Room not found")
        return room.to_room_state_packet()

    @app.post("/api/rooms/{room_id}/bots")
    async def add_bot(room_id: str, req: AddBotRequest | None = None) -> dict:
        room = room_manager.get_room(room_id)
        if room is None:
            raise HTTPException(status_code=404, detail="Room not found")
        try:
            bot = room.add_bot(
                name=req.name if req else None,
                difficulty=req.difficulty if req else "normal",
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if bot is None:
            raise HTTPException(status_code=400, detail="Cannot add bot (room full or already playing)")
        await room.broadcast_room_state()
        return room.to_room_state_packet()

    @app.patch("/api/rooms/{room_id}/bots/{slot_id}")
    async def update_bot_difficulty(
        room_id: str,
        slot_id: str,
        req: UpdateBotDifficultyRequest,
    ) -> dict:
        room = room_manager.get_room(room_id)
        if room is None:
            raise HTTPException(status_code=404, detail="Room not found")
        try:
            updated = room.set_bot_difficulty(slot_id, req.difficulty)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Bot not found or room already playing")
        await room.broadcast_room_state()
        return room.to_room_state_packet()

    @app.delete("/api/rooms/{room_id}/bots/{slot_id}")
    async def remove_bot(room_id: str, slot_id: str) -> dict:
        room = room_manager.get_room(room_id)
        if room is None:
            raise HTTPException(status_code=404, detail="Room not found")
        if not room.remove_bot(slot_id):
            raise HTTPException(status_code=404, detail="Bot not found or room already playing")
        await room.broadcast_room_state()
        return room.to_room_state_packet()

    @app.websocket("/ws/{room_id}")
    async def websocket_endpoint(
        websocket: WebSocket,
        room_id: str,
        name: str = Query(default="Player"),
    ) -> None:
        await websocket.accept()
        room = room_manager.get_room(room_id)
        if room is None:
            await websocket.send_json({"type": "ERROR", "message": "Room not found"})
            await websocket.close(code=4004)
            return

        participant = room.add_human(name=name, websocket=websocket)
        if participant is None:
            await websocket.send_json(
                {"type": "ERROR", "message": "Room is full or match already in progress"}
            )
            await websocket.close(code=4003)
            return

        await room.send_to_participant(
            participant,
            {
                "type": "WELCOME",
                "slot_id": participant.slot_id,
                "room_id": room.room_id,
                "name": participant.name,
            },
        )
        await room.broadcast_room_state()

        try:
            while True:
                payload = await websocket.receive_json()
                if isinstance(payload, dict):
                    await room.state.handle_message(room, participant, payload)
        except WebSocketDisconnect:
            await room.state.handle_disconnect(room, participant)
            await room_manager.cleanup_if_empty(room.room_id)
        except Exception:
            await room.state.handle_disconnect(room, participant)
            await room_manager.cleanup_if_empty(room.room_id)

    return app


app = create_app()
