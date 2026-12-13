from __future__ import annotations

from collections import deque

import pytest
from app.engine import (
    FortressMapGenerator,
    GameEngine,
    LabyrinthMapGenerator,
    MapParams,
    MapPreset,
    StandardMapGenerator,
    Tile,
    create_map_generator,
)
from app.main import create_app
from app.players import CppBotClient
from fastapi.testclient import TestClient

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
                assert board.get_tile(x, y) is Tile.WALL

    # Safe zone Manhattan <= 2 has no crates and >= 2 exits per spawn
    for sx, sy in spawns:
        assert board.get_tile(sx, sy) is Tile.FLOOR
        exits = 0
        for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
            nx, ny = sx + dx, sy + dy
            if board.in_bounds(nx, ny) and board.get_tile(nx, ny) is Tile.FLOOR:
                exits += 1
        assert exits >= 2

    for y in range(size):
        for x in range(size):
            if any(abs(x - sx) + abs(y - sy) <= 2 for sx, sy in spawns):
                assert board.get_tile(x, y) is not Tile.CRATE

    # Full connectivity ignoring crates
    non_walls = {(x, y) for y in range(size) for x in range(size) if board.get_tile(x, y) is not Tile.WALL}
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


@pytest.mark.parametrize("preset", [MapPreset.LABYRINTH, MapPreset.FORTRESS])
def test_custom_map_presets_symmetry_on_2p_and_4p(preset: MapPreset) -> None:
    gen = create_map_generator(preset)

    board2, spawns2 = gen.generate(2, seed=42)
    s2 = board2.width
    assert spawns2 == [(1, 1), (s2 - 2, s2 - 2)]
    for y in range(s2):
        for x in range(s2):
            assert board2.get_tile(x, y) == board2.get_tile(s2 - 1 - x, s2 - 1 - y)

    board4, spawns4 = gen.generate(4, seed=77)
    s4 = board4.width
    assert spawns4 == [(1, 1), (s4 - 2, 1), (s4 - 2, s4 - 2), (1, s4 - 2)]
    for y in range(s4):
        for x in range(s4):
            t = board4.get_tile(x, y)
            assert board4.get_tile(s4 - 1 - y, x) == t
            assert board4.get_tile(s4 - 1 - x, s4 - 1 - y) == t
            assert board4.get_tile(y, s4 - 1 - x) == t


@pytest.mark.parametrize("preset", [MapPreset.LABYRINTH, MapPreset.FORTRESS])
@pytest.mark.parametrize("p", list(range(2, 11)))
def test_custom_map_presets_connectivity_and_exits(preset: MapPreset, p: int) -> None:
    gen = create_map_generator(preset)
    board, spawns = gen.generate(p, seed=200 + p)
    size = board.width
    assert len(spawns) == p
    assert len(set(spawns)) == p

    # Outer border must remain permanent wall
    for i in range(size):
        assert board.get_tile(i, 0) is Tile.WALL
        assert board.get_tile(i, size - 1) is Tile.WALL
        assert board.get_tile(0, i) is Tile.WALL
        assert board.get_tile(size - 1, i) is Tile.WALL

    # Spawns stay floor with >= 2 walkable exits & no crates within Manhattan <= 2
    for sx, sy in spawns:
        assert board.get_tile(sx, sy) is Tile.FLOOR
        exits = sum(
            1
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0))
            if board.in_bounds(sx + dx, sy + dy) and board.get_tile(sx + dx, sy + dy) is Tile.FLOOR
        )
        assert exits >= 2
    for y in range(size):
        for x in range(size):
            if any(abs(x - sx) + abs(y - sy) <= 2 for sx, sy in spawns):
                assert board.get_tile(x, y) is not Tile.CRATE

    # Full non-wall connectivity
    non_walls = {(x, y) for y in range(size) for x in range(size) if board.get_tile(x, y) is not Tile.WALL}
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


def test_labyrinth_and_fortress_differ_from_classic_and_work_with_cpp_topology() -> None:
    classic_rows = StandardMapGenerator().generate(2, seed=7)[0].permanent_wall_rows()
    lab_board, _ = LabyrinthMapGenerator().generate(2, seed=7)
    fort_board, _ = FortressMapGenerator().generate(2, seed=7)

    assert lab_board.permanent_wall_rows() != classic_rows
    assert fort_board.permanent_wall_rows() != classic_rows

    # Verify C++ ArenaTopology ingests custom permanent walls cleanly
    for preset in (MapPreset.LABYRINTH, MapPreset.FORTRESS):
        engine = GameEngine.create_match(
            [("BotA", True, "normal"), ("BotB", True, "hard")],
            map_generator=create_map_generator(preset),
            seed=11,
        )
        topo = CppBotClient.build_shared_topology(engine.build_init_config(bpm=70, cutoff_ms=120))
        if topo is not None:
            for y in range(engine.state.board.height):
                for x in range(engine.state.board.width):
                    expected_wall = engine.state.board.get_tile(x, y) is Tile.WALL
                    assert topo.is_shrink_wall(x, y, 0) is expected_wall


def test_room_map_preset_rest_and_ws_config() -> None:
    app = create_app()
    with TestClient(app) as client:
        res = client.post("/api/rooms", json={"name": "Maze Room", "map_preset": "labyrinth"})
        assert res.status_code == 200
        room = res.json()
        assert room["map_preset"] == "labyrinth"
        room_id = room["room_id"]

        bad = client.post("/api/rooms", json={"name": "Bad Map", "map_preset": "invalid"})
        assert bad.status_code == 422

        with client.websocket_connect(f"/ws/{room_id}?name=Alice") as ws:
            assert ws.receive_json()["type"] == "WELCOME"
            assert ws.receive_json()["map_preset"] == "labyrinth"
            ws.send_json({"type": "UPDATE_CONFIG", "map_preset": "fortress"})
            updated = ws.receive_json()
            assert updated["type"] == "ROOM_STATE"
            assert updated["map_preset"] == "fortress"
