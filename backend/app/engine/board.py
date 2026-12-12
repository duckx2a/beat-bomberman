from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from .models import MapParams, Tile


def _coerce_tile(value: Tile | str) -> Tile:
    return value if isinstance(value, Tile) else Tile(value)


class Board:
    """2D square arena grid indexed by (x, y) with origin at top-left."""

    def __init__(
        self,
        width: int,
        height: int,
        grid: Optional[Sequence[Sequence[Tile | str]]] = None,
    ) -> None:
        self.width = width
        self.height = height
        if grid is not None:
            if len(grid) != height or any(len(row) != width for row in grid):
                raise ValueError("Grid dimensions do not match width x height")
            self.grid: list[list[Tile]] = [[_coerce_tile(cell) for cell in row] for row in grid]
        else:
            self.grid = [[Tile.FLOOR for _ in range(width)] for _ in range(height)]

    @classmethod
    def from_string_rows(cls, rows: Sequence[str]) -> Board:
        """Construct a Board from a list of equal-length row strings."""
        height = len(rows)
        if height == 0:
            raise ValueError("Board rows cannot be empty")
        width = len(rows[0])
        return cls(width=width, height=height, grid=rows)

    def in_bounds(self, x: int, y: int) -> bool:
        """Return True iff (x, y) lies inside the board."""
        return 0 <= x < self.width and 0 <= y < self.height

    def get_tile(self, x: int, y: int) -> Tile:
        """Return the Tile at (x, y)."""
        return self.grid[y][x]

    def set_tile(self, x: int, y: int, tile: Tile | str) -> None:
        """Set the Tile at (x, y)."""
        self.grid[y][x] = _coerce_tile(tile)

    def snapshot_grid(self) -> list[list[Tile]]:
        """Return a deep copy of the 2D Tile grid."""
        return [list(row) for row in self.grid]

    def to_string_rows(self) -> list[str]:
        """Serialize the grid into a list of row strings."""
        return ["".join(row) for row in self.grid]

    def clone(self) -> Board:
        """Return an independent deep copy of this Board."""
        return Board(self.width, self.height, self.snapshot_grid())

    @staticmethod
    def shrink_layer_at_turn(turn: int, params: MapParams) -> Optional[int]:
        """Return shrink layer thickness k if `turn` is a shrink turn, else None."""
        if (
            turn >= params.first_shrink_turn
            and (turn - params.first_shrink_turn) % params.shrink_interval == 0
        ):
            return 1 + (turn - params.first_shrink_turn) // params.shrink_interval
        return None

    def is_in_shrink_ring(self, x: int, y: int, layer: int) -> bool:
        """Return True if (x, y) is within `layer` tiles of the outer border."""
        dist = min(x, y, self.width - 1 - x, self.height - 1 - y)
        return dist <= layer

    @staticmethod
    def is_static_permanent_wall(x: int, y: int, size: int) -> bool:
        """Return True if (x, y) is an initial permanent wall on a size x size board."""
        if x == 0 or y == 0 or x == size - 1 or y == size - 1:
            return True
        return x % 2 == 0 and y % 2 == 0

    def permanent_wall_rows(self) -> list[str]:
        """Return grid rows showing only permanent walls '#' and floor '.' (no crates)."""
        return ["".join(Tile.WALL if tile is Tile.WALL else Tile.FLOOR for tile in row) for row in self.grid]
