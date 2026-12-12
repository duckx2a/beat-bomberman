from __future__ import annotations

import pytest
from app.engine import ActionCmd, Board, Bomb, FlameRecord, GameEngine, GameState, MapParams, PlayerState


def _open_engine(
    player_positions: list[tuple[int, int]], crates: list[tuple[int, int]] | None = None
) -> GameEngine:
    size = 13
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
    params = MapParams.for_player_count(len(player_positions))
    players = [PlayerState(id=i, x=x, y=y, name=f"P{i}") for i, (x, y) in enumerate(player_positions)]
    return GameEngine(GameState(board=board, params=params, players=players, turn=0))


def test_shrink_eliminates_before_movement_and_clears_bombs_silently() -> None:
    # 2 players -> first_shrink_turn = 150, layer k = 1 -> tiles with min(x,y,12-x,12-y) <= 1 become '#'
    engine = _open_engine([(1, 5), (6, 6)], crates=[(1, 1)])
    engine.state.turn = 150
    engine.state.bombs = [Bomb(owner=0, x=1, y=2, explode_at=150)]
    engine.state.flames = [FlameRecord(x=1, y=3, owner=0, last_lethal_turn=151)]

    # P0 tries to move right to escape (2,5), but shrink eliminates P0 before movement!
    engine.step_turn({0: ActionCmd("R", 0), 1: ActionCmd("S", 0)})

    assert not engine.state.players[0].alive
    assert engine.state.players[0].death_turn == 150
    assert engine.state.players[0].death_cause == "shrink"
    assert (engine.state.players[0].x, engine.state.players[0].y) == (1, 5)
    assert engine.state.board.get_tile(1, 1) == "#"
    assert engine.state.board.get_tile(1, 5) == "#"
    assert len(engine.state.bombs) == 0
    assert len(engine.state.flames) == 0
    # Shrink produces no kill_share
    assert engine.state.players[1].kill_share == 0.0
    assert engine.state.players[1].score == 1.0  # 2 - 1 - 0 = 1.0


def test_disconnect_and_missing_cmd_elimination() -> None:
    engine = _open_engine([(2, 2), (6, 6), (8, 8)])
    engine.step_turn(
        {
            0: ActionCmd("S", 0, disconnected=True),
            # Player 1 missing from actions dict -> treated as disconnected
            2: ActionCmd("S", 0),
        }
    )
    assert not engine.state.players[0].alive
    assert not engine.state.players[1].alive
    assert engine.state.players[2].alive
    assert engine.state.players[0].death_cause == "disconnect"
    assert engine.state.players[1].death_cause == "disconnect"
    assert engine.is_game_over()


def test_kill_share_single_duplicate_shared_and_suicide() -> None:
    # 4 players: P0 at (5,5) killed by flames from P1 (two bombs!) and P2 (one bomb) and P0 (own bomb).
    # P0 excluded; P1 counted once; P2 counted once -> each gets 0.5 KillShare.
    engine = _open_engine([(5, 5), (1, 1), (11, 11), (1, 11)])
    engine.state.turn = 10
    engine.state.bombs = [
        Bomb(owner=0, x=5, y=5, explode_at=10),
        Bomb(owner=1, x=4, y=5, explode_at=10),
        Bomb(owner=1, x=6, y=5, explode_at=10),
        Bomb(owner=2, x=5, y=4, explode_at=10),
    ]
    engine.step_turn(
        {
            0: ActionCmd("S", 0),
            1: ActionCmd("S", 0),
            2: ActionCmd("S", 0),
            3: ActionCmd("S", 0),
        }
    )
    assert not engine.state.players[0].alive
    assert engine.state.players[0].kill_share == 0.0
    assert engine.state.players[1].kill_share == pytest.approx(0.5)
    assert engine.state.players[2].kill_share == pytest.approx(0.5)
    assert engine.state.players[3].kill_share == 0.0


def test_suicide_produces_zero_kill_share() -> None:
    engine = _open_engine([(5, 5), (10, 10)])
    engine.state.bombs = [Bomb(owner=0, x=5, y=5, explode_at=0)]
    engine.step_turn({0: ActionCmd("S", 0), 1: ActionCmd("S", 0)})
    assert not engine.state.players[0].alive
    assert engine.state.players[1].alive
    assert engine.state.players[1].kill_share == 0.0
    assert engine.state.players[1].score == pytest.approx(1.0)
    assert engine.state.players[0].score == pytest.approx(0.0)


def test_tied_survival_score_and_total_score_formula() -> None:
    # 4 players:
    # Turn 1: P0 and P1 die simultaneously from P2's bomb -> tied at rank 3 (m=2):
    #   SurvivalScore = 4 - 3 - (2 - 1)/2 = 0.5 each.
    #   P2 gets KillShare = 2.0 (+1.0 from P0, +1.0 from P1).
    # Turn 2: P2 and P3 both survive until max_turns -> tied at rank 1 (m=2):
    #   SurvivalScore = 4 - 1 - (2 - 1)/2 = 2.5 each.
    #   P2 TotalScore = 2.5 + 0.5 * 2.0 = 3.5; P3 TotalScore = 2.5.
    engine = _open_engine([(5, 5), (5, 6), (1, 1), (11, 11)])
    engine.state.params = MapParams(
        player_count=4,
        board_size=13,
        max_turns=2,
        first_shrink_turn=250,
        shrink_interval=25,
    )
    engine.state.bombs = [Bomb(owner=2, x=5, y=5, explode_at=0)]
    engine.step_turn({i: ActionCmd("S", 0) for i in range(4)})  # turn 0 -> 1
    assert not engine.state.players[0].alive
    assert not engine.state.players[1].alive

    engine.step_turn({i: ActionCmd("S", 0) for i in range(4)})  # turn 1 -> 2 (max_turns)
    assert engine.is_game_over()

    rankings = {r.player_id: r for r in engine.get_rankings()}
    assert rankings[0].rank == 3 and rankings[0].survival_score == pytest.approx(0.5)
    assert rankings[1].rank == 3 and rankings[1].survival_score == pytest.approx(0.5)
    assert rankings[2].rank == 1 and rankings[2].survival_score == pytest.approx(2.5)
    assert rankings[2].kill_share == pytest.approx(2.0)
    assert rankings[2].total_score == pytest.approx(3.5)
    assert rankings[3].rank == 1 and rankings[3].total_score == pytest.approx(2.5)
