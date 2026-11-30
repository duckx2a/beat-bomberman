from __future__ import annotations

from app.engine import (
    ActionCmd,
    Board,
    Bomb,
    GameEngine,
    GameState,
    MapParams,
    PlayerState,
)


def _open_engine(player_positions: list[tuple[int, int]], crates: list[tuple[int, int]] | None = None) -> GameEngine:
    size = 9
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            if x == 0 or y == 0 or x == size - 1 or y == size - 1:
                row.append("#")
            else:
                row.append(".")
        rows.append("".join(row))
    board = Board.from_string_rows(rows)
    for cx, cy in crates or []:
        board.set_tile(cx, cy, "+")
    params = MapParams.for_player_count(max(2, len(player_positions)))
    players = [PlayerState(id=i, x=x, y=y, name=f"P{i}") for i, (x, y) in enumerate(player_positions)]
    return GameEngine(GameState(board=board, params=params, players=players, turn=0))


def test_wall_crate_and_bomb_block_entry() -> None:
    engine = _open_engine([(1, 1), (5, 5)], crates=[(2, 1)])
    engine.state.bombs.append(Bomb(owner=1, x=1, y=2, explode_at=10))

    # P0 tries to walk into crate (2, 1) -> stays
    engine.step_turn({0: ActionCmd("R", 0), 1: ActionCmd("S", 0)})
    assert (engine.state.players[0].x, engine.state.players[0].y) == (1, 1)

    # P0 tries to walk into bomb (1, 2) -> stays
    engine.step_turn({0: ActionCmd("D", 0), 1: ActionCmd("S", 0)})
    assert (engine.state.players[0].x, engine.state.players[0].y) == (1, 1)


def test_leave_own_bomb_cannot_walk_back() -> None:
    engine = _open_engine([(2, 2), (6, 6)])
    # Place bomb and move right in same turn
    engine.step_turn({0: ActionCmd("R", 1), 1: ActionCmd("S", 0)})
    assert (engine.state.players[0].x, engine.state.players[0].y) == (3, 2)
    assert len(engine.state.bombs) == 1
    assert (engine.state.bombs[0].x, engine.state.bombs[0].y) == (2, 2)

    # Try moving left back onto bomb -> blocked
    engine.step_turn({0: ActionCmd("L", 0), 1: ActionCmd("S", 0)})
    assert (engine.state.players[0].x, engine.state.players[0].y) == (3, 2)


def test_two_player_adjacent_swap() -> None:
    engine = _open_engine([(2, 2), (3, 2)])
    engine.step_turn({0: ActionCmd("R", 0), 1: ActionCmd("L", 0)})
    assert (engine.state.players[0].x, engine.state.players[0].y) == (3, 2)
    assert (engine.state.players[1].x, engine.state.players[1].y) == (2, 2)


def test_four_player_closed_cycle_movement() -> None:
    # (2,2)->(3,2)->(3,3)->(2,3)->(2,2)
    engine = _open_engine([(2, 2), (3, 2), (3, 3), (2, 3)])
    engine.step_turn(
        {
            0: ActionCmd("R", 0),
            1: ActionCmd("D", 0),
            2: ActionCmd("L", 0),
            3: ActionCmd("U", 0),
        }
    )
    assert [(p.x, p.y) for p in engine.state.players] == [(3, 2), (3, 3), (2, 3), (2, 2)]


def test_follow_leader_and_multi_target_collision_cascade() -> None:
    # P0 at (1,1) moves R to (2,1)
    # P1 at (2,1) moves R to (3,1)
    # P2 at (4,1) moves L to (3,1) -> collision with P1 at (3,1)!
    # Both P1 and P2 stay -> cascades back so P0 also stays at (1,1).
    engine = _open_engine([(1, 1), (2, 1), (4, 1)])
    engine.step_turn(
        {
            0: ActionCmd("R", 0),
            1: ActionCmd("R", 0),
            2: ActionCmd("L", 0),
        }
    )
    assert [(p.x, p.y) for p in engine.state.players] == [(1, 1), (2, 1), (4, 1)]


def test_follow_leader_succeeds_when_leader_moves() -> None:
    # P0 at (1,1)->R(2,1), P1 at (2,1)->R(3,1), P2 at (6,6)->S
    engine = _open_engine([(1, 1), (2, 1), (6, 6)])
    engine.step_turn({0: ActionCmd("R", 0), 1: ActionCmd("R", 0), 2: ActionCmd("S", 0)})
    assert [(p.x, p.y) for p in engine.state.players] == [(2, 1), (3, 1), (6, 6)]


def test_cycle_broken_by_outsider_collision_cascades() -> None:
    # P0(2,2)->R(3,2), P1(3,2)->D(3,3), P2(3,3)->L(2,3), P3(2,3)->U(2,2)
    # Plus P4(4,2)->L(3,2): P0 & P4 both target (3,2) -> P0 and P4 stay -> entire cycle stalls!
    engine = _open_engine([(2, 2), (3, 2), (3, 3), (2, 3), (4, 2)])
    engine.step_turn(
        {
            0: ActionCmd("R", 0),
            1: ActionCmd("D", 0),
            2: ActionCmd("L", 0),
            3: ActionCmd("U", 0),
            4: ActionCmd("L", 0),
        }
    )
    assert [(p.x, p.y) for p in engine.state.players] == [(2, 2), (3, 2), (3, 3), (2, 3), (4, 2)]
