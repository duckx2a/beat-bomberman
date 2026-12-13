from __future__ import annotations

import random
from abc import ABC, abstractmethod
from collections import deque
from enum import StrEnum
from typing import Optional

from .board import Board
from .models import MapParams, Tile

CRATE_SPAWN_PROBABILITY = 0.36


class MapPreset(StrEnum):
    """Selectable arena wall layout strategies."""

    CLASSIC = "classic"
    LABYRINTH = "labyrinth"
    FORTRESS = "fortress"


VALID_MAP_PRESETS: tuple[str, ...] = tuple(p.value for p in MapPreset)


def normalize_map_preset(value: Optional[str | MapPreset]) -> MapPreset:
    """Validate and normalize a map preset (defaults to CLASSIC when None)."""
    if value is None:
        return MapPreset.CLASSIC
    if isinstance(value, MapPreset):
        return value
    cleaned = str(value).strip().lower()
    try:
        return MapPreset(cleaned)
    except ValueError as exc:
        raise ValueError(
            f"Invalid map_preset {value!r}; expected one of {', '.join(VALID_MAP_PRESETS)}"
        ) from exc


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
    """Standard Bomberman map generator with uniform even-coordinate pillars."""

    crate_probability: float = CRATE_SPAWN_PROBABILITY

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
            board = self._build_base_board(size, num_players, spawns, rng)
            self._populate_crates(board, num_players, spawns, rng)
            if self._validate_board(board, spawns):
                return board, spawns

        raise RuntimeError(f"Failed to generate valid connected map for {num_players} players")

    def _build_base_board(
        self,
        size: int,
        num_players: int = 2,
        spawns: Optional[list[tuple[int, int]]] = None,
        rng: Optional[random.Random] = None,
    ) -> Board:
        board = Board(size, size)
        for y in range(size):
            for x in range(size):
                if Board.is_static_permanent_wall(x, y, size):
                    board.set_tile(x, y, Tile.WALL)
                else:
                    board.set_tile(x, y, Tile.FLOOR)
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

    @classmethod
    def _symmetry_orbit(cls, x: int, y: int, size: int, num_players: int) -> list[tuple[int, int]]:
        if num_players == 2:
            return cls._orbit_180(x, y, size)
        if num_players == 4:
            return cls._orbit_90(x, y, size)
        return [(x, y)]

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
                if (x, y) in visited or board.get_tile(x, y) is not Tile.FLOOR:
                    continue

                orbit = self._symmetry_orbit(x, y, size, num_players)
                for ox, oy in orbit:
                    visited.add((ox, oy))

                # If any cell in the symmetry orbit lies inside a spawn safe zone, skip crate placement
                # for the entire orbit so symmetry is strictly preserved.
                if any(self._is_in_safe_zone(ox, oy, spawns) for ox, oy in orbit):
                    continue

                if rng.random() < self.crate_probability:
                    for ox, oy in orbit:
                        if board.get_tile(ox, oy) is Tile.FLOOR:
                            board.set_tile(ox, oy, Tile.CRATE)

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
    def _is_non_wall_connected(board: Board, start: tuple[int, int]) -> bool:
        if board.get_tile(start[0], start[1]) is Tile.WALL:
            return False
        non_wall_cells = [
            (x, y)
            for y in range(board.height)
            for x in range(board.width)
            if board.get_tile(x, y) is not Tile.WALL
        ]
        if not non_wall_cells:
            return False

        seen: set[tuple[int, int]] = {start}
        q = deque([start])
        while q:
            cx, cy = q.popleft()
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                nx, ny = cx + dx, cy + dy
                if (
                    board.in_bounds(nx, ny)
                    and (nx, ny) not in seen
                    and board.get_tile(nx, ny) is not Tile.WALL
                ):
                    seen.add((nx, ny))
                    q.append((nx, ny))
        return len(seen) == len(non_wall_cells)

    @classmethod
    def _validate_board(cls, board: Board, spawns: list[tuple[int, int]]) -> bool:
        # 1. Each spawn must have >= 2 passable '.' cardinal exits
        for sx, sy in spawns:
            if not board.get_tile(sx, sy).is_walkable:
                return False
            exits = 0
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                nx, ny = sx + dx, sy + dy
                if board.in_bounds(nx, ny) and board.get_tile(nx, ny).is_walkable:
                    exits += 1
            if exits < 2:
                return False

        # 2. Removing all crates '+', every non-'#' cell must be connected
        return cls._is_non_wall_connected(board, spawns[0])


class LabyrinthMapGenerator(StandardMapGenerator):
    """Asymmetric-feeling yet fair symmetric labyrinth with dead-end alcoves and choke corridors."""

    crate_probability: float = 0.34

    def _build_base_board(
        self,
        size: int,
        num_players: int = 2,
        spawns: Optional[list[tuple[int, int]]] = None,
        rng: Optional[random.Random] = None,
    ) -> Board:
        spawns = spawns or self._compute_spawns(num_players, size)
        rng = rng or random.Random()
        board = super()._build_base_board(size, num_players, spawns, rng)
        center = size // 2

        # 1. Open ~32% of interior pillars symmetrically to break uniform checkerboard monotony
        visited_pillars: set[tuple[int, int]] = set()
        for y in range(2, size - 2, 2):
            for x in range(2, size - 2, 2):
                if (x, y) in visited_pillars:
                    continue
                orbit = self._symmetry_orbit(x, y, size, num_players)
                visited_pillars.update(orbit)
                # Keep central 3x3 partially open so late shrink always has a fightable arena
                in_core = any(abs(ox - center) <= 1 and abs(oy - center) <= 1 for ox, oy in orbit)
                if in_core or rng.random() < 0.32:
                    for ox, oy in orbit:
                        if 1 < ox < size - 2 and 1 < oy < size - 2:
                            board.set_tile(ox, oy, Tile.FLOOR)

        # 2. Add symmetric permanent wall bars on corridor connectors to form dead-ends & L-corners
        candidate_orbits: list[list[tuple[int, int]]] = []
        visited_edges: set[tuple[int, int]] = set()
        for y in range(1, size - 1):
            for x in range(1, size - 1):
                if (x, y) in visited_edges or board.get_tile(x, y) is not Tile.FLOOR:
                    continue
                # Prefer corridor connector tiles (one even, one odd coordinate)
                if (x % 2) == (y % 2):
                    continue
                orbit = self._symmetry_orbit(x, y, size, num_players)
                visited_edges.update(orbit)
                if any(self._is_in_safe_zone(ox, oy, spawns) for ox, oy in orbit):
                    continue
                # Keep center 3x3 accessible for endgame shrink
                if any(abs(ox - center) <= 1 and abs(oy - center) <= 1 for ox, oy in orbit):
                    continue
                candidate_orbits.append(orbit)

        rng.shuffle(candidate_orbits)
        target_walls = max(4, int(len(candidate_orbits) * 0.28))
        placed_orbits = 0

        for orbit in candidate_orbits:
            if placed_orbits >= target_walls:
                break
            # Tentatively place permanent walls along this orbit and keep iff connectivity holds
            prev_tiles = [(ox, oy, board.get_tile(ox, oy)) for ox, oy in orbit]
            for ox, oy in orbit:
                board.set_tile(ox, oy, Tile.WALL)

            if self._is_non_wall_connected(board, spawns[0]) and self._spawns_keep_two_exits(board, spawns):
                placed_orbits += 1
            else:
                for ox, oy, tile in prev_tiles:
                    board.set_tile(ox, oy, tile)

        return board

    @staticmethod
    def _spawns_keep_two_exits(board: Board, spawns: list[tuple[int, int]]) -> bool:
        for sx, sy in spawns:
            exits = 0
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                nx, ny = sx + dx, sy + dy
                if board.in_bounds(nx, ny) and board.get_tile(nx, ny) is not Tile.WALL:
                    exits += 1
            if exits < 2:
                return False
        return True


class FortressMapGenerator(StandardMapGenerator):
    """Central walled fortress with 4 narrow 1-tile gates plus outer corner dead-end alcoves."""

    crate_probability: float = 0.36

    def _build_base_board(
        self,
        size: int,
        num_players: int = 2,
        spawns: Optional[list[tuple[int, int]]] = None,
        rng: Optional[random.Random] = None,
    ) -> Board:
        spawns = spawns or self._compute_spawns(num_players, size)
        rng = rng or random.Random()
        board = Board(size, size)

        # Outer border walls only
        for y in range(size):
            for x in range(size):
                if x == 0 or y == 0 or x == size - 1 or y == size - 1:
                    board.set_tile(x, y, Tile.WALL)
                else:
                    board.set_tile(x, y, Tile.FLOOR)

        c = size // 2
        r_fort = max(2, c - 3)
        lo, hi = c - r_fort, c + r_fort

        # 1. Central fortress perimeter wall with 4 symmetric 1-tile gates at cardinal midpoints
        for x in range(lo, hi + 1):
            if x != c:
                board.set_tile(x, lo, Tile.WALL)
                board.set_tile(x, hi, Tile.WALL)
        for y in range(lo, hi + 1):
            if y != c:
                board.set_tile(lo, y, Tile.WALL)
                board.set_tile(hi, y, Tile.WALL)

        # 2. Inner fortress tactical pillars (symmetric diagonals inside the chamber)
        if r_fort >= 3:
            for dx in (-2, 2):
                for dy in (-2, 2):
                    if lo < c + dx < hi and lo < c + dy < hi:
                        board.set_tile(c + dx, c + dy, Tile.WALL)
        if r_fort >= 4:
            for dx, dy in ((0, -2), (0, 2), (-2, 0), (2, 0)):
                board.set_tile(c + dx, c + dy, Tile.WALL)

        # 3. Outer ring bastions & L-alcoves (creating real dead-end pockets around the perimeter)
        # Keep safe zones completely clear
        outer_candidates: list[tuple[int, int]] = []
        for y in range(2, size - 2):
            for x in range(2, size - 2):
                if lo - 1 <= x <= hi + 1 and lo - 1 <= y <= hi + 1:
                    continue
                if (x % 2 == 0 and y % 2 == 0) or (x in (2, size - 3) and y in (3, size - 4)):
                    outer_candidates.append((x, y))

        # Deterministic symmetric bastions around the outer ring
        for x, y in outer_candidates:
            orbit = self._symmetry_orbit(x, y, size, num_players)
            if any(self._is_in_safe_zone(ox, oy, spawns) for ox, oy in orbit):
                continue
            prev_tiles = [(ox, oy, board.get_tile(ox, oy)) for ox, oy in orbit]
            for ox, oy in orbit:
                board.set_tile(ox, oy, Tile.WALL)
            if not (self._is_non_wall_connected(board, spawns[0]) and LabyrinthMapGenerator._spawns_keep_two_exits(board, spawns)):
                for ox, oy, tile in prev_tiles:
                    board.set_tile(ox, oy, tile)

        # 4. Add a couple of random symmetric dead-end spurs in the outer corridor for map variety
        spurs: list[list[tuple[int, int]]] = []
        seen: set[tuple[int, int]] = set()
        for y in range(1, size - 1):
            for x in range(1, size - 1):
                if (x, y) in seen or board.get_tile(x, y) is not Tile.FLOOR:
                    continue
                if lo <= x <= hi and lo <= y <= hi:
                    continue
                # Avoid blocking the 4 fortress gates directly
                if (x == c and y in (lo - 1, hi + 1)) or (y == c and x in (lo - 1, hi + 1)):
                    continue
                orbit = self._symmetry_orbit(x, y, size, num_players)
                seen.update(orbit)
                if any(self._is_in_safe_zone(ox, oy, spawns) for ox, oy in orbit):
                    continue
                spurs.append(orbit)

        rng.shuffle(spurs)
        placed = 0
        target_spurs = max(2, size // 4)
        for orbit in spurs:
            if placed >= target_spurs:
                break
            prev_tiles = [(ox, oy, board.get_tile(ox, oy)) for ox, oy in orbit]
            for ox, oy in orbit:
                board.set_tile(ox, oy, Tile.WALL)
            if self._is_non_wall_connected(board, spawns[0]) and LabyrinthMapGenerator._spawns_keep_two_exits(board, spawns):
                placed += 1
            else:
                for ox, oy, tile in prev_tiles:
                    board.set_tile(ox, oy, tile)

        return board


def create_map_generator(preset: Optional[str | MapPreset] = None) -> IMapGenerator:
    """Factory creating the concrete IMapGenerator strategy for the given preset."""
    resolved = normalize_map_preset(preset)
    if resolved is MapPreset.LABYRINTH:
        return LabyrinthMapGenerator()
    if resolved is MapPreset.FORTRESS:
        return FortressMapGenerator()
    return StandardMapGenerator()
