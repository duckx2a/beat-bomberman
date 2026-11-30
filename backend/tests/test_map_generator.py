from __future__ import annotations

from collections import deque
import pytest

from app.engine import MapParams, StandardMapGenerator, TILE_CRATE, TILE_FLOOR, TILE_WALL


EXPECTED_TABLE = {
    2: (13, 300, 150, 20),
    3: (15, 340, 175, 20),
    4: (17, 450, 250, 25),
    5: (19, 475, 225, 25),
    6: (21, 525, 250, 25),
    7: (21, 550, 275, 25),
    8: (23, 600, 300, 25),
    9: (25, 650, 325, 25),
    10: (25, 675, 350, 25),
}


@pytest.mark.parametrize("p,expected", EXPECTED_TABLE.items())
def test_map_params_table(p: int, expected: tuple[int, int, int, int]) -> None:
    params = MapParams.for_player_count(p)
    assert (params.board_size, params.max_turns, params.first_shrink_turn, params.shrink_interval) == expected


def test_two_player_180_symmetry() -> None:
    gen = StandardMapGenerator()
    board, spawns = gen.generate(2, seed=42)
    size = board.width
    assert size == 13
    assert spawns == [(1, 1), (11, 11)]
    for y in range(size):
        for x in range(size):
            assert board.get_tile(x, y) == board.get_tile(size - 1 - x, size - 1 - y)


def test_four_player_90_rotational_symmetry() -> None:
    gen = StandardMapGenerator()
    board, spawns = gen.generate(4, seed=99)
    size = board.width
    assert size == 17
    assert spawns == [(1, 1), (15, 1), (15, 15), (1, 15)]
    for y in range(size):
        for x in range(size):
            t = board.get_tile(x, y)
            assert board.get_tile(size - 1 - y, x) == t
            assert board.get_tile(size - 1 - x, size - 1 - y) == t
            assert board.get_tile(y, size - 1 - x) == t


@pytest.mark.parametrize("p", list(range(2, 11)))
def test_spawns_safe_zone_exits_and_connectivity(p: int) -> None:
    gen = StandardMapGenerator()
    board, spawns = gen.generate(p, seed=100 + p)
    size = board.width
    assert len(spawns) == p
    assert len(set(spawns)) == p

    # Outer border & even-even permanent walls
    for y in range(size):
        for x in range(size):
            if x == 0 or y == 0 or x == size - 1 or y == size - 1 or (x % 2 == 0 and y % 2 == 0):
                assert board.get_tile(x, y) == TILE_WALL

    # Safe zone Manhattan <= 2 has no crates and >= 2 exits per spawn
    for sx, sy in spawns:
        assert board.get_tile(sx, sy) == TILE_FLOOR
        exits = 0
        for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
            nx, ny = sx + dx, sy + dy
            if board.in_bounds(nx, ny) and board.get_tile(nx, ny) == TILE_FLOOR:
                exits += 1
        assert exits >= 2

    for y in range(size):
        for x in range(size):
            if any(abs(x - sx) + abs(y - sy) <= 2 for sx, sy in spawns):
                assert board.get_tile(x, y) != TILE_CRATE

    # Full connectivity ignoring crates
    non_walls = {
        (x, y) for y in range(size) for x in range(size) if board.get_tile(x, y) != TILE_WALL
    }
    seen = {spawns[0]}
    q = deque([spawns[0]])
    while q:
        cx, cy = q.popleft()
        for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
            nx, ny = cx + dx, cy + dy
            if (nx, ny) in non_walls and (nx, ny) not in seen:
                seen.add((nx, ny))
                q.append((nx, ny))
    assert seen == non_walls
