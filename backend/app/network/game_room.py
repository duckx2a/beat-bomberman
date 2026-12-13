from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from app.engine import (
    ActionCmd,
    GameEngine,
    MapPreset,
    ShrinkPace,
    create_map_generator,
    normalize_map_preset,
    normalize_shrink_pace,
)
from app.players import (
    BotDifficulty,
    CppBotClient,
    IPlayer,
    WebSocketHumanPlayer,
    normalize_difficulty,
)
from fastapi import WebSocket

from .room_state import FinishedState, IRoomState, PlayingState, WaitingState

WS_SEND_TIMEOUT_S = 0.5


@dataclass
class RoomParticipant:
    """Lobby participant (human WebSocket client or AI bot)."""

    slot_id: str
    name: str
    is_bot: bool
    ready: bool = False
    bot_difficulty: Optional[str] = None
    websocket: Optional[WebSocket] = None
    player_id: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_id": self.slot_id,
            "name": self.name,
            "is_bot": self.is_bot,
            "ready": self.ready,
            "bot_difficulty": self.bot_difficulty,
            "player_id": self.player_id,
        }


class GameRoom:
    """Authoritative game room holding IRoomState, players, GameEngine, and BeatClock loop."""

    def __init__(
        self,
        room_id: str,
        name: str,
        bpm: int = 70,
        cutoff_ms: int = 120,
        max_players: int = 4,
        countdown_beats: int = 3,
        map_preset: str | MapPreset = MapPreset.CLASSIC,
        shrink_pace: str | ShrinkPace = ShrinkPace.FAST,
    ) -> None:
        self.room_id = room_id
        self.name = name
        self.bpm = max(30, min(1200, int(bpm)))
        self.cutoff_ms = max(20, min(400, int(cutoff_ms)))
        self.max_players = max(2, min(10, int(max_players)))
        self.countdown_beats = max(0, min(8, int(countdown_beats)))
        self.map_preset: str = normalize_map_preset(map_preset).value
        self.shrink_pace: str = normalize_shrink_pace(shrink_pace).value

        self.state: IRoomState = WaitingState()
        self.participants: list[RoomParticipant] = []
        self.engine: Optional[GameEngine] = None
        self.players: list[IPlayer] = []
        self._human_by_slot: dict[str, WebSocketHumanPlayer] = {}
        self._beat_task: Optional[asyncio.Task[None]] = None
        self._last_rankings: list[dict[str, Any]] = []

    def set_state(self, new_state: IRoomState) -> None:
        self.state = new_state

    def has_connected_humans(self) -> bool:
        return any(not p.is_bot and p.websocket is not None for p in self.participants)

    def human_count(self) -> int:
        return sum(1 for p in self.participants if not p.is_bot)

    def add_human(self, name: str, websocket: WebSocket) -> Optional[RoomParticipant]:
        if not isinstance(self.state, WaitingState):
            return None
        if len(self.participants) >= self.max_players:
            return None
        clean_name = (name or "").strip()[:24] or f"Player {len(self.participants) + 1}"
        participant = RoomParticipant(
            slot_id=f"h-{uuid.uuid4().hex[:8]}",
            name=clean_name,
            is_bot=False,
            ready=False,
            websocket=websocket,
        )
        self.participants.append(participant)
        return participant

    def add_bot(
        self,
        name: Optional[str] = None,
        difficulty: Optional[str | BotDifficulty] = None,
    ) -> Optional[RoomParticipant]:
        if not isinstance(self.state, WaitingState):
            return None
        if len(self.participants) >= self.max_players:
            return None
        resolved_diff = normalize_difficulty(difficulty)
        bot_index = sum(1 for p in self.participants if p.is_bot) + 1
        clean_name = (name or "").strip()[:24] or f"BeatBot-{bot_index}"
        bot = RoomParticipant(
            slot_id=f"b-{uuid.uuid4().hex[:8]}",
            name=clean_name,
            is_bot=True,
            ready=True,
            bot_difficulty=resolved_diff.value,
            websocket=None,
        )
        self.participants.append(bot)
        return bot

    def set_bot_difficulty(
        self,
        slot_id: str,
        difficulty: str | BotDifficulty,
    ) -> bool:
        if not isinstance(self.state, WaitingState):
            return False
        resolved_diff = normalize_difficulty(difficulty)
        for p in self.participants:
            if p.is_bot and p.slot_id == slot_id:
                p.bot_difficulty = resolved_diff.value
                return True
        return False

    def remove_bot(self, slot_id: Optional[str] = None) -> bool:
        if not isinstance(self.state, WaitingState):
            return False
        if slot_id is not None:
            for idx, p in enumerate(self.participants):
                if p.is_bot and p.slot_id == slot_id:
                    self.participants.pop(idx)
                    return True
            return False
        for idx in range(len(self.participants) - 1, -1, -1):
            if self.participants[idx].is_bot:
                self.participants.pop(idx)
                return True
        return False

    def remove_participant(self, slot_id: str) -> None:
        self.participants = [p for p in self.participants if p.slot_id != slot_id]

    def update_config(
        self,
        bpm: Optional[int] = None,
        cutoff_ms: Optional[int] = None,
        max_players: Optional[int] = None,
        map_preset: Optional[str | MapPreset] = None,
        shrink_pace: Optional[str | ShrinkPace] = None,
    ) -> None:
        if not isinstance(self.state, WaitingState):
            return
        if bpm is not None:
            self.bpm = max(30, min(1200, int(bpm)))
        if cutoff_ms is not None:
            self.cutoff_ms = max(20, min(400, int(cutoff_ms)))
        if max_players is not None:
            clamped = max(2, min(10, int(max_players)))
            if clamped >= len(self.participants):
                self.max_players = clamped
        if map_preset is not None:
            self.map_preset = normalize_map_preset(map_preset).value
        if shrink_pace is not None:
            self.shrink_pace = normalize_shrink_pace(shrink_pace).value

    def can_start(self) -> tuple[bool, str]:
        if not isinstance(self.state, WaitingState):
            return False, "Match already started"
        if len(self.participants) < 2:
            return False, "At least 2 players (human or bot) are required"
        if len(self.participants) > 10:
            return False, "Maximum 10 players allowed"
        unready = [p.name for p in self.participants if not p.is_bot and not p.ready]
        if unready:
            return False, f"Waiting for players to ready up: {', '.join(unready)}"
        return True, ""

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "room_id": self.room_id,
            "name": self.name,
            "phase": self.state.phase_name,
            "bpm": self.bpm,
            "cutoff_ms": self.cutoff_ms,
            "max_players": self.max_players,
            "map_preset": self.map_preset,
            "shrink_pace": self.shrink_pace,
            "player_count": len(self.participants),
            "human_count": self.human_count(),
        }

    def to_room_state_packet(self) -> dict[str, Any]:
        return {
            "type": "ROOM_STATE",
            "room_id": self.room_id,
            "name": self.name,
            "phase": self.state.phase_name,
            "bpm": self.bpm,
            "cutoff_ms": self.cutoff_ms,
            "max_players": self.max_players,
            "map_preset": self.map_preset,
            "shrink_pace": self.shrink_pace,
            "participants": [p.to_dict() for p in self.participants],
        }

    async def send_to_participant(
        self,
        participant: RoomParticipant,
        payload: dict[str, Any],
        timeout_s: float = WS_SEND_TIMEOUT_S,
    ) -> None:
        if participant.websocket is None:
            return
        try:
            await asyncio.wait_for(participant.websocket.send_json(payload), timeout=timeout_s)
        except Exception:
            pass

    async def broadcast_json(self, payload: dict[str, Any]) -> None:
        await asyncio.gather(
            *(
                self.send_to_participant(p, payload)
                for p in list(self.participants)
                if p.websocket is not None
            )
        )

    async def broadcast_room_state(self) -> None:
        await self.broadcast_json(self.to_room_state_packet())

    def _close_players(self) -> None:
        for player in self.players:
            if isinstance(player, CppBotClient):
                player.close()

    async def start_match(self) -> None:
        if self._beat_task is not None and not self._beat_task.done():
            self._beat_task.cancel()
        self._close_players()

        player_specs = [
            (p.name, p.is_bot, p.bot_difficulty if p.is_bot else None)
            for p in self.participants
        ]
        self.engine = GameEngine.create_match(
            player_specs,
            map_generator=create_map_generator(self.map_preset),
            shrink_pace=self.shrink_pace,
        )
        init_config = self.engine.build_init_config(bpm=self.bpm, cutoff_ms=self.cutoff_ms)
        shared_topology = CppBotClient.build_shared_topology(init_config)

        self.players = []
        self._human_by_slot.clear()
        self._last_rankings = []

        for pid, participant in enumerate(self.participants):
            participant.player_id = pid
            if participant.is_bot or participant.websocket is None:
                self.players.append(
                    CppBotClient(
                        player_id=pid,
                        name=participant.name,
                        difficulty=participant.bot_difficulty or BotDifficulty.NORMAL,
                        shared_topology=shared_topology,
                        seed=uuid.uuid4().int & ((1 << 63) - 1),
                    )
                )
            else:
                human = WebSocketHumanPlayer(
                    player_id=pid,
                    name=participant.name,
                    websocket=participant.websocket,
                )
                self.players.append(human)
                self._human_by_slot[participant.slot_id] = human

        self.set_state(PlayingState())
        await self.broadcast_room_state()

        await asyncio.gather(*(player.on_game_init(init_config) for player in self.players))
        self._beat_task = asyncio.create_task(self.run_beat_loop(), name=f"beatloop-{self.room_id}")

    def route_action_cmd(self, participant: RoomParticipant, payload: dict[str, Any]) -> None:
        human = self._human_by_slot.get(participant.slot_id)
        if human is not None:
            human.receive_action_packet(payload)

    def mark_playing_disconnect(self, participant: RoomParticipant) -> None:
        human = self._human_by_slot.get(participant.slot_id)
        if human is not None:
            human.mark_disconnected()
        participant.websocket = None

    async def reset_to_lobby(self) -> None:
        if self._beat_task is not None and not self._beat_task.done():
            self._beat_task.cancel()
            try:
                await self._beat_task
            except asyncio.CancelledError:
                pass
        self._close_players()
        self.engine = None
        self.players = []
        self._human_by_slot.clear()
        self.participants = [p for p in self.participants if p.is_bot or p.websocket is not None]
        for p in self.participants:
            p.player_id = None
            p.ready = p.is_bot
        self.set_state(WaitingState())
        await self.broadcast_room_state()

    async def shutdown(self) -> None:
        if self._beat_task is not None and not self._beat_task.done():
            self._beat_task.cancel()
            try:
                await self._beat_task
            except asyncio.CancelledError:
                pass
        self._close_players()
        self.players = []

    async def run_beat_loop(self) -> None:
        """Authoritative BeatClock loop with Cutoff window and deterministic 5-phase step."""
        assert self.engine is not None
        engine = self.engine

        beat_period_s = 60.0 / float(self.bpm)
        cutoff_s = min(beat_period_s * 0.5, self.cutoff_ms / 1000.0)
        input_window_s = max(0.015, beat_period_s - cutoff_s)
        grace_ms = min(50.0, max(10.0, cutoff_s * 1000.0 * 0.4))

        loop_origin = time.monotonic()
        beat_idx = 0

        try:
            if self.countdown_beats > 0:
                board_rows = engine.state.board.to_string_rows()
                preview_players = [
                    {
                        "id": p.id,
                        "name": p.name,
                        "is_bot": p.is_bot,
                        "bot_difficulty": p.bot_difficulty,
                        "x": p.x,
                        "y": p.y,
                        "alive": p.alive,
                        "score": round(p.score, 4),
                    }
                    for p in engine.state.players
                ]
                for c_idx in range(self.countdown_beats):
                    t_count = loop_origin + c_idx * beat_period_s
                    now_c = time.monotonic()
                    if t_count > now_c:
                        await asyncio.sleep(t_count - now_c)
                    count_val = self.countdown_beats - c_idx
                    await self.broadcast_json(
                        {
                            "type": "COUNTDOWN",
                            "count": count_val,
                            "bpm": self.bpm,
                            "board": board_rows,
                            "players": preview_players,
                        }
                    )
                loop_origin = loop_origin + self.countdown_beats * beat_period_s

            while not engine.is_game_over():
                t_beat = loop_origin + beat_idx * beat_period_s
                now = time.monotonic()
                if t_beat > now:
                    await asyncio.sleep(t_beat - now)

                ts_ms = int(time.time() * 1000)
                beat_packets = engine.serialize_all_beat_states(timestamp_ms=ts_ms)
                await asyncio.gather(
                    *(p.on_beat_start(engine, beat_packets[p.get_id()]) for p in self.players)
                )

                t_cutoff = t_beat + input_window_s
                now_after_emit = time.monotonic()
                if t_cutoff > now_after_emit:
                    await asyncio.sleep(t_cutoff - now_after_emit)

                harvested = await asyncio.gather(*(p.harvest_action(grace_ms) for p in self.players))
                actions: dict[int, ActionCmd] = {p.get_id(): cmd for p, cmd in zip(self.players, harvested)}

                engine.step_turn(actions)
                beat_idx += 1

                if engine.is_game_over():
                    break

                # Stop early if all human players disconnected and only bots/empty remain?
                # Keep running if there are still connected humans or test matches with bots only.

            # Broadcast final state snapshot before GAME_OVER so UI renders final blast/positions
            final_ts = int(time.time() * 1000)
            final_packets = engine.serialize_all_beat_states(timestamp_ms=final_ts)
            await asyncio.gather(
                *(
                    human.send_json(final_packets[human.player_id])
                    for human in self._human_by_slot.values()
                    if human.connected
                )
            )

            rankings = [r.to_dict() for r in engine.get_rankings()]
            self._last_rankings = rankings
            self._close_players()
            self.set_state(FinishedState())
            await self.broadcast_json(
                {
                    "type": "GAME_OVER",
                    "room_id": self.room_id,
                    "turn": engine.state.turn,
                    "rankings": rankings,
                }
            )
            await self.broadcast_room_state()
        except asyncio.CancelledError:
            raise
