from __future__ import annotations

import time
from collections import Counter
from collections.abc import Sequence
from typing import Any, Optional

from .map_generator import IMapGenerator, StandardMapGenerator
from .models import (
    ActionCmd,
    GameState,
    InitConfig,
    MapParams,
    Move,
    PlayerRanking,
    PlayerState,
    ShrinkPace,
    Tile,
)
from .phases import (
    BombPlacementPhase,
    ExplosionPhase,
    FireAndEliminationPhase,
    IPhaseProcessor,
    MovementResolutionPhase,
    ShrinkAndCleanupPhase,
)
from .scoring import calculate_rankings_and_scores


class GameEngine:
    """Authoritative BeatBomberman engine orchestrating the 5-phase turn pipeline."""

    def __init__(
        self,
        state: GameState,
        phases: Optional[list[IPhaseProcessor]] = None,
    ) -> None:
        self.state = state
        self.phases: list[IPhaseProcessor] = phases or [
            ShrinkAndCleanupPhase(),
            BombPlacementPhase(),
            MovementResolutionPhase(),
            ExplosionPhase(),
            FireAndEliminationPhase(),
        ]

    @classmethod
    def create_match(
        cls,
        player_specs: Sequence[tuple[str, bool] | tuple[str, bool, Optional[str]]],
        map_generator: Optional[IMapGenerator] = None,
        seed: Optional[int] = None,
        shrink_pace: str | ShrinkPace = ShrinkPace.ARENA,
    ) -> GameEngine:
        """Create a new match from a list of (name, is_bot[, bot_difficulty]) tuples."""
        num_players = len(player_specs)
        params = MapParams.for_player_count(num_players, shrink_pace=shrink_pace)
        generator = map_generator or StandardMapGenerator()
        board, spawns = generator.generate(num_players, seed=seed)

        players: list[PlayerState] = []
        for i, spec in enumerate(player_specs):
            if len(spec) == 3:
                name, is_bot, bot_difficulty = spec
            else:
                name, is_bot = spec
                bot_difficulty = None
            players.append(
                PlayerState(
                    id=i,
                    x=spawns[i][0],
                    y=spawns[i][1],
                    name=name,
                    is_bot=is_bot,
                    bot_difficulty=bot_difficulty,
                )
            )
        state = GameState(board=board, params=params, players=players, turn=0)
        return cls(state=state)

    def build_init_config(self, bpm: int, cutoff_ms: int) -> InitConfig:
        """Build an InitConfig object for initializing clients and C++ bots."""
        return InitConfig(
            params=self.state.params,
            bpm=bpm,
            cutoff_ms=cutoff_ms,
            permanent_walls_grid=tuple(self.state.board.permanent_wall_rows()),
        )

    def step_turn(self, actions: dict[int, ActionCmd]) -> GameState:
        """Execute all 5 phases strictly in order for the current turn."""
        if self.is_game_over():
            return self.state

        for phase in self.phases:
            phase.execute(self.state, actions)
        return self.state

    def is_game_over(self) -> bool:
        """Return True when the game is over."""
        return self.state.is_game_over()

    def get_rankings(self) -> list[PlayerRanking]:
        """Compute current/final rankings and scores."""
        return calculate_rankings_and_scores(self.state)

    def compute_valid_masks(self) -> dict[int, dict[str, bool]]:
        """Compute valid movement & bomb masks per player for the upcoming turn."""
        state = self.state
        board = state.board
        bomb_coords = {(b.x, b.y) for b in state.bombs}
        owner_counts = Counter(b.owner for b in state.bombs)
        shrink_layer = board.shrink_layer_at_turn(state.turn, state.params)

        masks: dict[int, dict[str, bool]] = {}
        for p in state.players:
            if not p.alive or (shrink_layer is not None and board.is_in_shrink_ring(p.x, p.y, shrink_layer)):
                masks[p.id] = {m: False for m in Move} | {"BOMB": False}
                continue

            mask: dict[str, bool] = {}
            for move in Move.cardinals():
                dx, dy = move.delta
                nx, ny = p.x + dx, p.y + dy
                can_move = (
                    board.in_bounds(nx, ny)
                    and board.get_tile(nx, ny).is_walkable
                    and (nx, ny) not in bomb_coords
                    and (shrink_layer is None or not board.is_in_shrink_ring(nx, ny, shrink_layer))
                )
                mask[move] = can_move

            mask[Move.STAY] = True
            mask["BOMB"] = (p.x, p.y) not in bomb_coords and owner_counts[p.id] < state.params.bomb_capacity
            masks[p.id] = mask

        return masks

    def compute_danger_cells(self) -> set[tuple[int, int]]:
        """Return all cells covered by active flames or any placed bomb's blast range."""
        state = self.state
        board = state.board
        bomb_coords = {(b.x, b.y) for b in state.bombs}
        danger_cells: set[tuple[int, int]] = {
            (f.x, f.y) for f in state.flames if f.last_lethal_turn >= state.turn
        }

        for b in state.bombs:
            danger_cells.add((b.x, b.y))
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                for step in range(1, state.params.bomb_range + 1):
                    nx = b.x + dx * step
                    ny = b.y + dy * step
                    if not board.in_bounds(nx, ny):
                        break
                    tile = board.get_tile(nx, ny)
                    if tile is Tile.WALL:
                        break
                    danger_cells.add((nx, ny))
                    if tile.is_destructible or (nx, ny) in bomb_coords:
                        break

        return danger_cells

    def compute_danger_masks(
        self,
        valid_masks: Optional[dict[int, dict[str, bool]]] = None,
    ) -> dict[int, dict[str, bool]]:
        """Compute per-player danger flags for each move (U/D/L/R/S) for the upcoming turn."""
        state = self.state
        masks = valid_masks if valid_masks is not None else self.compute_valid_masks()
        danger_cells = self.compute_danger_cells()

        danger_masks: dict[int, dict[str, bool]] = {}
        for p in state.players:
            p_valid = masks.get(p.id, {})
            if not p.alive or not p_valid.get(Move.STAY, False):
                danger_masks[p.id] = {m: False for m in Move}
                continue

            d_mask: dict[str, bool] = {}
            for move in Move:
                if move is Move.STAY or not p_valid.get(move, False):
                    tx, ty = p.x, p.y
                else:
                    dx, dy = move.delta
                    tx, ty = p.x + dx, p.y + dy
                d_mask[move] = (tx, ty) in danger_cells
            danger_masks[p.id] = d_mask

        return danger_masks

    def _build_base_beat_packet(self, timestamp_ms: Optional[int] = None) -> dict[str, Any]:
        """Build the player-independent portion of a BEAT_STATE packet."""
        ts = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)

        # Collapse per-owner FlameRecords into one record per cell with max last_lethal_turn
        flame_cells: dict[tuple[int, int], int] = {}
        for f in self.state.flames:
            if f.last_lethal_turn >= self.state.turn:
                pos = (f.x, f.y)
                if pos not in flame_cells or f.last_lethal_turn > flame_cells[pos]:
                    flame_cells[pos] = f.last_lethal_turn

        return {
            "type": "BEAT_STATE",
            "turn": self.state.turn,
            "server_timestamp": ts,
            "board": self.state.board.to_string_rows(),
            "players": [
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
                for p in self.state.players
            ],
            "bombs": [
                {
                    "owner": b.owner,
                    "x": b.x,
                    "y": b.y,
                    "explode_at": b.explode_at,
                }
                for b in self.state.bombs
            ],
            "flames": [
                {
                    "x": x,
                    "y": y,
                    "last_lethal_turn": lethal_turn,
                }
                for (x, y), lethal_turn in sorted(flame_cells.items(), key=lambda kv: (kv[0][1], kv[0][0]))
            ],
        }

    def serialize_all_beat_states(self, timestamp_ms: Optional[int] = None) -> dict[int, dict[str, Any]]:
        """Serialize BEAT_STATE JSON packets for all players, computing shared state once."""
        v_masks = self.compute_valid_masks()
        d_masks = self.compute_danger_masks(valid_masks=v_masks)
        base_packet = self._build_base_beat_packet(timestamp_ms=timestamp_ms)

        return {
            p.id: {
                **base_packet,
                "valid_actions": v_masks[p.id],
                "danger_actions": d_masks[p.id],
            }
            for p in self.state.players
        }

    def serialize_beat_state(
        self,
        player_id: int,
        timestamp_ms: Optional[int] = None,
        valid_masks: Optional[dict[int, dict[str, bool]]] = None,  # mask cache
        danger_masks: Optional[dict[int, dict[str, bool]]] = None,  # mask cache
    ) -> dict[str, Any]:
        """Serialize BEAT_STATE JSON packet for a specific player."""
        v_masks = valid_masks or self.compute_valid_masks()
        d_masks = danger_masks or self.compute_danger_masks(valid_masks=v_masks)
        base_packet = self._build_base_beat_packet(timestamp_ms=timestamp_ms)

        return {
            **base_packet,
            "valid_actions": v_masks.get(
                player_id,
                {m: False for m in Move} | {"BOMB": False},
            ),
            "danger_actions": d_masks.get(
                player_id,
                {m: False for m in Move},
            ),
        }
