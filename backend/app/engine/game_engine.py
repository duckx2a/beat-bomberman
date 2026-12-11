from __future__ import annotations

from collections import Counter
import time
from typing import Optional

from .board import Board
from .map_generator import IMapGenerator, StandardMapGenerator
from .models import (
    ActionCmd,
    GameState,
    InitConfig,
    MOVE_DELTAS,
    MapParams,
    PlayerRanking,
    PlayerState,
    TILE_CRATE,
    TILE_FLOOR,
    TILE_WALL,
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
        player_specs: list[tuple[str, bool]],
        map_generator: Optional[IMapGenerator] = None,
        seed: Optional[int] = None,
    ) -> GameEngine:
        """Create a new match from a list of (name, is_bot) tuples."""
        num_players = len(player_specs)
        params = MapParams.for_player_count(num_players)
        generator = map_generator or StandardMapGenerator()
        board, spawns = generator.generate(num_players, seed=seed)

        players = [
            PlayerState(id=i, x=spawns[i][0], y=spawns[i][1], name=name, is_bot=is_bot)
            for i, (name, is_bot) in enumerate(player_specs)
        ]
        state = GameState(board=board, params=params, players=players, turn=0)
        return cls(state=state)

    def build_init_config(self, bpm: int, cutoff_ms: int) -> InitConfig:
        """Build an InitConfig object for initializing clients and C++ bots."""
        p = self.state.params
        return InitConfig(
            bpm=bpm,
            cutoff_ms=cutoff_ms,
            board_size=p.board_size,
            max_turns=p.max_turns,
            bomb_fuse=p.bomb_fuse,
            bomb_range=p.bomb_range,
            bomb_capacity=p.bomb_capacity,
            first_shrink_turn=p.first_shrink_turn,
            shrink_interval=p.shrink_interval,
            player_count=p.player_count,
            permanent_walls_grid=self.state.board.permanent_wall_rows(),
        )

    def step_turn(self, actions: dict[int, ActionCmd]) -> GameState:
        """Execute all 5 phases strictly in order for the current turn."""
        if self.is_game_over():
            return self.state
        for phase in self.phases:
            phase.execute(self.state, actions)
        return self.state

    def is_game_over(self) -> bool:
        """Return True when <= 1 player remains alive or turn reaches max_turns."""
        alive_count = sum(1 for p in self.state.players if p.alive)
        return alive_count <= 1 or self.state.turn >= self.state.params.max_turns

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
                masks[p.id] = {
                    "U": False,
                    "D": False,
                    "L": False,
                    "R": False,
                    "S": False,
                    "BOMB": False,
                }
                continue

            mask: dict[str, bool] = {}
            for move_key in ("U", "D", "L", "R"):
                dx, dy = MOVE_DELTAS[move_key]
                nx, ny = p.x + dx, p.y + dy
                can_move = (
                    board.in_bounds(nx, ny)
                    and board.get_tile(nx, ny) == TILE_FLOOR
                    and (nx, ny) not in bomb_coords
                    and (shrink_layer is None or not board.is_in_shrink_ring(nx, ny, shrink_layer))
                )
                mask[move_key] = can_move

            mask["S"] = True
            mask["BOMB"] = (
                (p.x, p.y) not in bomb_coords
                and owner_counts[p.id] < state.params.bomb_capacity
            )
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
                    if tile == TILE_WALL:
                        break
                    danger_cells.add((nx, ny))
                    if tile == TILE_CRATE or (nx, ny) in bomb_coords:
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
            if not p.alive or not p_valid.get("S", False):
                danger_masks[p.id] = {
                    "U": False,
                    "D": False,
                    "L": False,
                    "R": False,
                    "S": False,
                }
                continue

            d_mask: dict[str, bool] = {}
            for move_key in ("U", "D", "L", "R", "S"):
                if move_key == "S" or not p_valid.get(move_key, False):
                    tx, ty = p.x, p.y
                else:
                    dx, dy = MOVE_DELTAS[move_key]
                    tx, ty = p.x + dx, p.y + dy
                d_mask[move_key] = (tx, ty) in danger_cells
            danger_masks[p.id] = d_mask

        return danger_masks

    def serialize_beat_state(
        self,
        player_id: int,
        valid_masks: Optional[dict[int, dict[str, bool]]] = None,
        timestamp_ms: Optional[int] = None,
        danger_masks: Optional[dict[int, dict[str, bool]]] = None,
    ) -> dict:
        """Serialize BEAT_STATE JSON packet for a specific player (Section 4.2)."""
        masks = valid_masks if valid_masks is not None else self.compute_valid_masks()
        d_masks = (
            danger_masks
            if danger_masks is not None
            else self.compute_danger_masks(valid_masks=masks)
        )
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
            "valid_actions": masks.get(
                player_id,
                {"U": False, "D": False, "L": False, "R": False, "S": False, "BOMB": False},
            ),
            "danger_actions": d_masks.get(
                player_id,
                {"U": False, "D": False, "L": False, "R": False, "S": False},
            ),
        }
