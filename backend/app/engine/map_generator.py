from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
import random
from typing import Optional

from .board import Board
from .models import MapParams, TILE_CRATE, TILE_FLOOR, TILE_WALL

CRATE_SPAWN_PROBABILITY = 0.42


class IMapGenerator(ABC):
    """Strategy interface for generating deterministic/symmetric Bomberman arenas."""

    @abstractmethod
    def generate(
        self,
        num_players: int,
        seed: Optional[int] = None,
    ) -> tuple[Board, list[tuple[int, int]]]:
        """Return (Board, spawn_positions) for `num_players` players."""
        raise NotImplementedError


class StandardMapGenerator(IMapGenerator):
    """Standard Bomberman map generator following spec Section 3.3."""

    def generate(
        self,
        num_players: int,
        seed: Optional[int] = None,
    ) -> tuple[Board, list[tuple[int, int]]]:
        params = MapParams.for_player_count(num_players)
        size = params.board_size
        rng = random.Random(seed)
        spawns = self._compute_spawns(num_players, size)

        for _ in range(100):
            board = self._build_base_board(size)
            self._populate_crates(board, num_players, spawns, rng)
            if self._validate_board(board, spawns):
                return board, spawns

        raise RuntimeError(f"Failed to generate valid connected map for {num_players} players")

    @staticmethod
    def _build_base_board(size: int) -> Board:
        board = Board(size, size)
        for y in range(size):
            for x in range(size):
                if Board.is_static_permanent_wall(x, y, size):
                    board.set_tile(x, y, TILE_WALL)
                else:
                    board.set_tile(x, y, TILE_FLOOR)
        return board

    @staticmethod
    def _compute_spawns(num_players: int, size: int) -> list[tuple[int, int]]:
        if num_players == 2:
            return [(1, 1), (size - 2, size - 2)]
        if num_players == 4:
            return [(1, 1), (size - 2, 1), (size - 2, size - 2), (1, size - 2)]

        # Clockwise odd-coordinate ring along inner border (x in {1, size-2} or y in {1, size-2})
        ring: list[tuple[int, int]] = []
        # Top edge: x = 1 .. size-2, y = 1
        for x in range(1, size - 1, 2):
            ring.append((x, 1))
        # Right edge: x = size-2, y = 3 .. size-2
        for y in range(3, size - 1, 2):
            ring.append((size - 2, y))
        # Bottom edge: x = size-4 .. 1, y = size-2
        for x in range(size - 4, 0, -2):
            ring.append((x, size - 2))
        # Left edge: x = 1, y = size-4 .. 3
        for y in range(size - 4, 1, -2):
            ring.append((1, y))

        if len(ring) < num_players:
            raise ValueError(f"Inner odd ring capacity {len(ring)} < num_players {num_players}")

        return [ring[(i * len(ring)) // num_players] for i in range(num_players)]

    @staticmethod
    def _is_in_safe_zone(x: int, y: int, spawns: list[tuple[int, int]]) -> bool:
        return any(abs(x - sx) + abs(y - sy) <= 2 for sx, sy in spawns)

    def _populate_crates(
        self,
        board: Board,
        num_players: int,
        spawns: list[tuple[int, int]],
        rng: random.Random,
    ) -> None:
        size = board.width
        visited: set[tuple[int, int]] = set()

        for y in range(1, size - 1):
            for x in range(1, size - 1):
                if (x, y) in visited or board.get_tile(x, y) != TILE_FLOOR:
                    continue

                if num_players == 2:
                    orbit = self._orbit_180(x, y, size)
                elif num_players == 4:
                    orbit = self._orbit_90(x, y, size)
                else:
                    orbit = [(x, y)]

                for ox, oy in orbit:
                    visited.add((ox, oy))

                # If any cell in the symmetry orbit lies inside a spawn safe zone, skip crate placement
                # for the entire orbit so symmetry is strictly preserved.
                if any(self._is_in_safe_zone(ox, oy, spawns) for ox, oy in orbit):
                    continue

                if rng.random() < CRATE_SPAWN_PROBABILITY:
                    for ox, oy in orbit:
                        if board.get_tile(ox, oy) == TILE_FLOOR:
                            board.set_tile(ox, oy, TILE_CRATE)

    @staticmethod
    def _orbit_180(x: int, y: int, size: int) -> list[tuple[int, int]]:
        pts = [(x, y), (size - 1 - x, size - 1 - y)]
        return list(dict.fromkeys(pts))

    @staticmethod
    def _orbit_90(x: int, y: int, size: int) -> list[tuple[int, int]]:
        pts = [
            (x, y),
            (size - 1 - y, x),
            (size - 1 - x, size - 1 - y),
            (y, size - 1 - x),
        ]
        return list(dict.fromkeys(pts))

    @staticmethod
    def _validate_board(board: Board, spawns: list[tuple[int, int]]) -> bool:
        # 1. Each spawn must have >= 2 passable '.' cardinal exits
        for sx, sy in spawns:
            if board.get_tile(sx, sy) != TILE_FLOOR:
                return False
            exits = 0
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                nx, ny = sx + dx, sy + dy
                if board.in_bounds(nx, ny) and board.get_tile(nx, ny) == TILE_FLOOR:
                    exits += 1
            if exits < 2:
                return False

        # 2. Removing all crates '+', every non-'#' cell must be connected
        non_wall_cells = [
            (x, y)
            for y in range(board.height)
            for x in range(board.width)
            if board.get_tile(x, y) != TILE_WALL
        ]
        if not non_wall_cells:
            return False

        start = spawns[0]
        seen: set[tuple[int, int]] = {start}
        q = deque([start])
        while q:
            cx, cy = q.popleft()
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                nx, ny = cx + dx, cy + dy
                if (
                    board.in_bounds(nx, ny)
                    and (nx, ny) not in seen
                    and board.get_tile(nx, ny) != TILE_WALL
                ):
                    seen.add((nx, ny))
                    q.append((nx, ny))

        return len(seen) == len(non_wall_cells)
