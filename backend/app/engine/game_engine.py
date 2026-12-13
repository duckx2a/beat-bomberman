from __future__ import annotations

import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Optional

from .map_generator import IMapGenerator, StandardMapGenerator
from .models import (
    ActionCmd,
    Bomb,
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


@dataclass(frozen=True)
class BombEffectiveInfo:
    """Effective detonation timing for a bomb after chain-reaction propagation."""

    bomb: Bomb
    effective_explode_at: int
    effective_rem: int
    chained: bool


@dataclass(frozen=True)
class BlastPreview:
    """Authoritative turn-level blast forecast shared across all players on a beat."""

    bombs: list[BombEffectiveInfo]
    cell_min_rem: dict[tuple[int, int], int]
    active_flame_cells: set[tuple[int, int]]
    bomb_coords: set[tuple[int, int]]


def _safe_danger_info() -> dict[str, Any]:
    return {"level": "safe", "rem": None, "in_active_flame": False}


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

    def trace_blast_cross(
        self,
        ox: int,
        oy: int,
        bomb_coords: Optional[set[tuple[int, int]]] = None,
    ) -> list[tuple[int, int]]:
        """Trace the 4-directional explosion cross using exact Phase 4 wall/crate/bomb blocking."""
        board = self.state.board
        cells: list[tuple[int, int]] = [(ox, oy)]
        for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
            for step in range(1, self.state.params.bomb_range + 1):
                nx = ox + dx * step
                ny = oy + dy * step
                if not board.in_bounds(nx, ny):
                    break
                tile = board.get_tile(nx, ny)
                if tile is Tile.WALL:
                    break
                cells.append((nx, ny))
                if tile.is_destructible or (bomb_coords is not None and (nx, ny) in bomb_coords):
                    break
        return cells

    def compute_blast_preview(self) -> BlastPreview:
        """Compute exact chain-accelerated bomb detonation turns and per-cell minimum turns until lethal."""
        state = self.state
        turn = state.turn
        active_flame_cells: set[tuple[int, int]] = {
            (f.x, f.y) for f in state.flames if f.last_lethal_turn >= turn
        }
        cell_min_rem: dict[tuple[int, int], int] = {pos: 0 for pos in active_flame_cells}

        bomb_idx_by_pos: dict[tuple[int, int], int] = {
            (b.x, b.y): idx for idx, b in enumerate(state.bombs)
        }
        bomb_coords = set(bomb_idx_by_pos.keys())

        # Earliest detonation propagation (Dijkstra over bomb chain graph)
        eff_turn: list[int] = [
            turn if (b.x, b.y) in active_flame_cells else max(turn, b.explode_at)
            for b in state.bombs
        ]
        visited = [False] * len(state.bombs)

        for _ in range(len(state.bombs)):
            best_idx = -1
            best_t = 10**9
            for idx, t_val in enumerate(eff_turn):
                if not visited[idx] and t_val < best_t:
                    best_t = t_val
                    best_idx = idx
            if best_idx == -1:
                break
            visited[best_idx] = True

            b = state.bombs[best_idx]
            for pos in self.trace_blast_cross(b.x, b.y, bomb_coords):
                hit_idx = bomb_idx_by_pos.get(pos)
                if hit_idx is not None and hit_idx != best_idx and best_t < eff_turn[hit_idx]:
                    eff_turn[hit_idx] = best_t

        bomb_infos: list[BombEffectiveInfo] = []
        for idx, b in enumerate(state.bombs):
            e_at = eff_turn[idx]
            e_rem = max(0, e_at - turn)
            raw_rem = max(0, b.explode_at - turn)
            info = BombEffectiveInfo(
                bomb=b,
                effective_explode_at=e_at,
                effective_rem=e_rem,
                chained=e_rem < raw_rem,
            )
            bomb_infos.append(info)
            for pos in self.trace_blast_cross(b.x, b.y, bomb_coords):
                prev = cell_min_rem.get(pos)
                if prev is None or e_rem < prev:
                    cell_min_rem[pos] = e_rem

        return BlastPreview(
            bombs=bomb_infos,
            cell_min_rem=cell_min_rem,
            active_flame_cells=active_flame_cells,
            bomb_coords=bomb_coords,
        )

    def compute_danger_cells(self, blast_preview: Optional[BlastPreview] = None) -> set[tuple[int, int]]:
        """Return all cells covered by active flames or any placed bomb's blast range."""
        preview = blast_preview if blast_preview is not None else self.compute_blast_preview()
        return set(preview.cell_min_rem.keys())

    def compute_danger_masks(
        self,
        valid_masks: Optional[dict[int, dict[str, bool]]] = None,
        blast_preview: Optional[BlastPreview] = None,
    ) -> dict[int, dict[str, dict[str, Any]]]:
        """Compute per-player tiered danger metadata for each move (U/D/L/R/S) for the upcoming turn."""
        state = self.state
        masks = valid_masks if valid_masks is not None else self.compute_valid_masks()
        preview = blast_preview if blast_preview is not None else self.compute_blast_preview()

        danger_masks: dict[int, dict[str, dict[str, Any]]] = {}
        for p in state.players:
            p_valid = masks.get(p.id, {})
            if not p.alive or not p_valid.get(Move.STAY, False):
                danger_masks[p.id] = {m: _safe_danger_info() for m in Move}
                continue

            d_mask: dict[str, dict[str, Any]] = {}
            for move in Move:
                if move is Move.STAY or not p_valid.get(move, False):
                    tx, ty = p.x, p.y
                else:
                    dx, dy = move.delta
                    tx, ty = p.x + dx, p.y + dy
                pos = (tx, ty)
                in_flame = pos in preview.active_flame_cells
                min_rem = preview.cell_min_rem.get(pos)
                if in_flame or min_rem == 0:
                    d_mask[move] = {"level": "lethal", "rem": 0, "in_active_flame": in_flame}
                elif min_rem is not None:
                    d_mask[move] = {"level": "caution", "rem": min_rem, "in_active_flame": False}
                else:
                    d_mask[move] = _safe_danger_info()
            danger_masks[p.id] = d_mask

        return danger_masks

    def _build_base_beat_packet(
        self,
        timestamp_ms: Optional[int] = None,
        blast_preview: Optional[BlastPreview] = None,
    ) -> dict[str, Any]:
        """Build the player-independent portion of a BEAT_STATE packet."""
        ts = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
        preview = blast_preview if blast_preview is not None else self.compute_blast_preview()

        # Collapse per-owner FlameRecords into one record per cell with max last_lethal_turn
        flame_cells: dict[tuple[int, int], int] = {}
        for f in self.state.flames:
            if f.last_lethal_turn >= self.state.turn:
                pos = (f.x, f.y)
                if pos not in flame_cells or f.last_lethal_turn > flame_cells[pos]:
                    flame_cells[pos] = f.last_lethal_turn

        blast_cells = [
            {"x": x, "y": y, "min_rem": min_rem}
            for (x, y), min_rem in sorted(
                preview.cell_min_rem.items(), key=lambda kv: (kv[0][1], kv[0][0])
            )
            if (x, y) not in preview.active_flame_cells
        ]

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
                    "owner": info.bomb.owner,
                    "x": info.bomb.x,
                    "y": info.bomb.y,
                    "explode_at": info.bomb.explode_at,
                    "effective_explode_at": info.effective_explode_at,
                    "effective_rem": info.effective_rem,
                    "chained": info.chained,
                }
                for info in preview.bombs
            ],
            "blast_cells": blast_cells,
            "flames": [
                {
                    "x": x,
                    "y": y,
                    "last_lethal_turn": lethal_turn,
                }
                for (x, y), lethal_turn in sorted(flame_cells.items(), key=lambda kv: (kv[0][1], kv[0][0]))
            ],
        }

    def _compute_bomb_preview_cells(
        self,
        player: PlayerState,
        can_plant: bool,
        bomb_coords: set[tuple[int, int]],
    ) -> list[dict[str, int]]:
        if not player.alive or not can_plant:
            return []
        return [
            {"x": x, "y": y}
            for x, y in self.trace_blast_cross(player.x, player.y, bomb_coords)
        ]

    def serialize_all_beat_states(self, timestamp_ms: Optional[int] = None) -> dict[int, dict[str, Any]]:
        """Serialize BEAT_STATE JSON packets for all players, computing shared state once."""
        v_masks = self.compute_valid_masks()
        preview = self.compute_blast_preview()
        d_masks = self.compute_danger_masks(valid_masks=v_masks, blast_preview=preview)
        base_packet = self._build_base_beat_packet(timestamp_ms=timestamp_ms, blast_preview=preview)

        return {
            p.id: {
                **base_packet,
                "valid_actions": v_masks[p.id],
                "danger_actions": d_masks[p.id],
                "bomb_preview_cells": self._compute_bomb_preview_cells(
                    p, v_masks[p.id].get("BOMB", False), preview.bomb_coords
                ),
            }
            for p in self.state.players
        }

    def serialize_beat_state(
        self,
        player_id: int,
        timestamp_ms: Optional[int] = None,
        valid_masks: Optional[dict[int, dict[str, bool]]] = None,  # mask cache
        danger_masks: Optional[dict[int, dict[str, dict[str, Any]]]] = None,  # mask cache
    ) -> dict[str, Any]:
        """Serialize BEAT_STATE JSON packet for a specific player."""
        v_masks = valid_masks or self.compute_valid_masks()
        preview = self.compute_blast_preview()
        d_masks = danger_masks or self.compute_danger_masks(valid_masks=v_masks, blast_preview=preview)
        base_packet = self._build_base_beat_packet(timestamp_ms=timestamp_ms, blast_preview=preview)

        p_valid = v_masks.get(
            player_id,
            {m: False for m in Move} | {"BOMB": False},
        )
        p_obj = next((p for p in self.state.players if p.id == player_id), None)
        bomb_preview_cells = (
            self._compute_bomb_preview_cells(p_obj, p_valid.get("BOMB", False), preview.bomb_coords)
            if p_obj is not None
            else []
        )

        return {
            **base_packet,
            "valid_actions": p_valid,
            "danger_actions": d_masks.get(
                player_id,
                {m: _safe_danger_info() for m in Move},
            ),
            "bomb_preview_cells": bomb_preview_cells,
        }
