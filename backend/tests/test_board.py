from __future__ import annotations

import pytest
from app.engine import ActionCmd, Board, Move, Tile
from app.players import WebSocketHumanPlayer


def test_tile_enum_values_and_properties() -> None:
    assert Tile.WALL == "#"
    assert Tile.CRATE == "+"
    assert Tile.FLOOR == "."

    assert Tile.FLOOR.is_walkable is True
    assert Tile.WALL.is_walkable is False
    assert Tile.CRATE.is_walkable is False

    assert Tile.CRATE.is_destructible is True
    assert Tile.WALL.is_destructible is False
    assert Tile.FLOOR.is_destructible is False

    assert Tile.FLOOR.blocks_blast is False
    assert Tile.WALL.blocks_blast is True
    assert Tile.CRATE.blocks_blast is True


def test_board_stores_tile_enum_and_serializes_to_strings() -> None:
    rows = [
        "###",
        "#.+",
        "###",
    ]
    board = Board.from_string_rows(rows)

    assert board.get_tile(0, 0) is Tile.WALL
    assert board.get_tile(1, 1) is Tile.FLOOR
    assert board.get_tile(2, 1) is Tile.CRATE
    assert board.to_string_rows() == rows
    assert board.permanent_wall_rows() == [
        "###",
        "#..",
        "###",
    ]

    board.set_tile(2, 1, ".")
    assert board.get_tile(2, 1) is Tile.FLOOR
    board.set_tile(1, 1, Tile.CRATE)
    assert board.get_tile(1, 1) is Tile.CRATE


def test_board_rejects_invalid_tile_values() -> None:
    with pytest.raises(ValueError):
        Board.from_string_rows(["###", "#X#", "###"])

    board = Board(3, 3)
    with pytest.raises(ValueError):
        board.set_tile(1, 1, "?")


def test_move_enum_and_action_cmd_validation() -> None:
    assert Move.UP.delta == (0, -1)
    assert Move.DOWN.delta == (0, 1)
    assert Move.LEFT.delta == (-1, 0)
    assert Move.RIGHT.delta == (1, 0)
    assert Move.STAY.delta == (0, 0)
    assert Move.cardinals() == (Move.UP, Move.DOWN, Move.LEFT, Move.RIGHT)

    cmd = ActionCmd("R", 1)
    assert cmd.move is Move.RIGHT
    assert cmd.bomb == 1

    with pytest.raises(ValueError):
        ActionCmd("INVALID", 0)
    with pytest.raises(ValueError):
        ActionCmd(Move.STAY, 2)
    with pytest.raises(ValueError):
        ActionCmd(Move.STAY, True)  # type: ignore[arg-type]


def test_human_player_ignores_malformed_action_packets() -> None:
    human = WebSocketHumanPlayer(player_id=0, name="Alice", websocket=None)  # type: ignore[arg-type]
    human.receive_action_packet({"move": "R", "bomb": 1, "turn": 0, "locked": False})
    assert human._buffered_cmd == ActionCmd(move=Move.RIGHT, bomb=1, turn=0)

    # Malformed move or bomb should be silently ignored, keeping last valid command
    human.receive_action_packet({"move": "INVALID", "bomb": 0, "turn": 0})
    human.receive_action_packet({"move": "U", "bomb": 99, "turn": 0})
    human.receive_action_packet({"move": "U", "bomb": True, "turn": 0})
    assert human._buffered_cmd == ActionCmd(move=Move.RIGHT, bomb=1, turn=0)
    assert not human._locked_event.is_set()
