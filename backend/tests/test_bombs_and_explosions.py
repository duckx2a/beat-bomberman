from __future__ import annotations

from app.engine import ActionCmd, Board, Bomb, FlameRecord, GameEngine, GameState, MapParams, PlayerState


def _open_engine(
    player_positions: list[tuple[int, int]],
    crates: list[tuple[int, int]] | None = None,
    walls: list[tuple[int, int]] | None = None,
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
    for wx, wy in walls or []:
        board.set_tile(wx, wy, "#")
    for cx, cy in crates or []:
        board.set_tile(cx, cy, "+")
    params = MapParams.for_player_count(max(2, len(player_positions)))
    players = [PlayerState(id=i, x=x, y=y, name=f"P{i}") for i, (x, y) in enumerate(player_positions)]
    return GameEngine(GameState(board=board, params=params, players=players, turn=0))


def test_bomb_capacity_includes_bomb_exploding_this_turn() -> None:
    engine = _open_engine([(1, 1), (10, 10)])
    # P0 already has 2 bombs: one exploding at turn 4 at (8,1), one at turn 6 at (9,8)
    engine.state.turn = 4
    engine.state.bombs = [
        Bomb(owner=0, x=8, y=1, explode_at=4),
        Bomb(owner=0, x=9, y=8, explode_at=6),
    ]
    # At turn 4, P0 tries to place a 3rd bomb at (1,1) -> denied in Phase 2 because explode_at=4 still counts
    engine.step_turn({0: ActionCmd("S", 1), 1: ActionCmd("S", 0)})
    # Bomb at (8,1) exploded at turn 4, leaving only bomb at (9,8); no bomb was placed at (1,1)
    assert [(b.x, b.y) for b in engine.state.bombs] == [(9, 8)]


def test_same_cell_bomb_conflict_eligible_vs_ineligible() -> None:
    # Case 1: Two eligible players at (5,5) request bomb -> BOTH fail, movement unaffected
    engine = _open_engine([(5, 5), (5, 5)])
    engine.step_turn({0: ActionCmd("L", 1), 1: ActionCmd("R", 1)})
    assert len(engine.state.bombs) == 0
    assert (engine.state.players[0].x, engine.state.players[0].y) == (4, 5)
    assert (engine.state.players[1].x, engine.state.players[1].y) == (6, 5)

    # Case 2: P0 at (5,5) is at capacity (2 bombs), P1 at (5,5) is eligible -> P1 succeeds!
    engine2 = _open_engine([(5, 5), (5, 5)])
    engine2.state.bombs = [
        Bomb(owner=0, x=1, y=1, explode_at=10),
        Bomb(owner=0, x=1, y=2, explode_at=10),
    ]
    engine2.step_turn({0: ActionCmd("L", 1), 1: ActionCmd("R", 1)})
    assert len(engine2.state.bombs) == 3
    new_bomb = engine2.state.bombs[-1]
    assert (new_bomb.owner, new_bomb.x, new_bomb.y) == (1, 5, 5)


def test_fuse_and_two_turn_flame_duration() -> None:
    engine = _open_engine([(1, 1), (10, 10)])
    # Turn 0: P0 places bomb at (1,1) and moves away to (1,2)->(1,3)...
    engine.step_turn({0: ActionCmd("D", 1), 1: ActionCmd("S", 0)})
    assert engine.state.bombs[0].explode_at == 4
    for _ in range(3):  # turns 1, 2, 3 -> P0 moves out of range
        engine.step_turn({0: ActionCmd("D", 0), 1: ActionCmd("S", 0)})
    assert engine.state.turn == 4
    assert len(engine.state.bombs) == 1

    # Turn 4: bomb explodes, flames lethal at turn 4 and 5
    engine.step_turn({0: ActionCmd("S", 0), 1: ActionCmd("S", 0)})
    assert len(engine.state.bombs) == 0
    assert len(engine.state.flames) > 0
    assert all(f.last_lethal_turn == 5 for f in engine.state.flames)

    # Turn 5: P0 walks onto flame at (1,4) -> wait, bomb at (1,1) reaches (1,4). P0 is at (1,5)!
    # Move P0 up onto (1,4) on turn 5 -> should die from lingering flame!
    engine.step_turn({0: ActionCmd("U", 0), 1: ActionCmd("S", 0)})
    assert not engine.state.players[0].alive
    assert engine.state.players[0].death_turn == 5


def test_explosion_snapshot_blocks_simultaneous_rays_on_same_crate() -> None:
    # Two bombs on opposite sides of a crate at (5,5): (4,5) and (6,5) both explode at turn 0.
    # Because Phase 4 uses a snapshot at phase start, neither ray penetrates past (5,5)!
    engine = _open_engine([(1, 1), (11, 11)], crates=[(5, 5)])
    engine.state.bombs = [
        Bomb(owner=0, x=4, y=5, explode_at=0),
        Bomb(owner=1, x=6, y=5, explode_at=0),
    ]
    engine.step_turn({0: ActionCmd("S", 0), 1: ActionCmd("S", 0)})
    assert engine.state.board.get_tile(5, 5) == "."
    # Check owners of flames at (6,5) and (4,5): (4,5) should NOT have owner=1, (6,5) should NOT have owner=0
    owners_at_6_5 = {f.owner for f in engine.state.flames if (f.x, f.y) == (6, 5)}
    owners_at_4_5 = {f.owner for f in engine.state.flames if (f.x, f.y) == (4, 5)}
    assert owners_at_6_5 == {1}
    assert owners_at_4_5 == {0}


def test_chain_detonation_stops_ray_and_preserves_downstream_owner() -> None:
    # Bomb0 (owner=0) at (3,5) explodes at turn 0.
    # Bomb1 (owner=1) at (5,5) has explode_at=10 -> triggered by Bomb0's ray.
    # Ray of Bomb0 stops at (5,5) and does NOT reach (6,5); Bomb1's own ray reaches (8,5) with owner=1.
    engine = _open_engine([(1, 1), (11, 11)])
    engine.state.bombs = [
        Bomb(owner=0, x=3, y=5, explode_at=0),
        Bomb(owner=1, x=5, y=5, explode_at=10),
    ]
    engine.step_turn({0: ActionCmd("S", 0), 1: ActionCmd("S", 0)})
    assert len(engine.state.bombs) == 0
    owners_at_5_5 = {f.owner for f in engine.state.flames if (f.x, f.y) == (5, 5)}
    owners_at_6_5 = {f.owner for f in engine.state.flames if (f.x, f.y) == (6, 5)}
    owners_at_8_5 = {f.owner for f in engine.state.flames if (f.x, f.y) == (8, 5)}
    assert owners_at_5_5 == {0, 1}
    assert owners_at_6_5 == {1}
    assert owners_at_8_5 == {1}


def test_bomb_on_existing_flame_detonates_immediately() -> None:
    engine = _open_engine([(1, 1), (11, 11)])
    engine.state.turn = 5
    engine.state.bombs = [Bomb(owner=1, x=5, y=5, explode_at=9)]
    engine.state.flames = [FlameRecord(x=5, y=5, owner=0, last_lethal_turn=5)]
    engine.step_turn({0: ActionCmd("S", 0), 1: ActionCmd("S", 0)})
    assert len(engine.state.bombs) == 0
    assert any((f.x, f.y) == (5, 8) and f.owner == 1 for f in engine.state.flames)


def test_compute_valid_masks() -> None:
    engine = _open_engine([(1, 1), (11, 11)], crates=[(1, 2)])
    engine.state.bombs = [Bomb(owner=0, x=2, y=1, explode_at=4)]
    masks = engine.compute_valid_masks()
    assert masks[0] == {
        "U": False,  # outer wall (1,0)
        "D": False,  # crate (1,2)
        "L": False,  # outer wall (0,1)
        "R": False,  # bomb at (2,1)
        "S": True,
        "BOMB": True,
    }
    # If P0 stands on a bomb, BOMB becomes False
    engine.state.bombs.append(Bomb(owner=0, x=1, y=1, explode_at=5))
    masks2 = engine.compute_valid_masks()
    assert masks2[0]["BOMB"] is False


def test_compute_danger_masks_and_serialization() -> None:
    # P0 at (4, 5). Wall at (4, 4), crate at (2, 5).
    # Bomb at (1, 5) with explode_at=4: ray right hits crate (2, 5) and stops!
    # Bomb at (6, 5) with explode_at=3: ray left covers (5, 5), (4, 5), (3, 5) -> caution (rem=3)!
    # Active flame at (4, 6) -> lethal (rem=0, in_active_flame=True)!
    engine = _open_engine([(4, 5), (10, 10)], crates=[(2, 5)], walls=[(4, 4)])
    engine.state.bombs = [
        Bomb(owner=1, x=1, y=5, explode_at=4),
        Bomb(owner=1, x=6, y=5, explode_at=3),
    ]
    engine.state.flames = [
        FlameRecord(x=4, y=6, owner=1, last_lethal_turn=0),
        FlameRecord(x=10, y=9, owner=1, last_lethal_turn=-1),  # expired
    ]

    safe = {"level": "safe", "rem": None, "in_active_flame": False}
    caution3 = {"level": "caution", "rem": 3, "in_active_flame": False}
    lethal_flame = {"level": "lethal", "rem": 0, "in_active_flame": True}

    danger = engine.compute_danger_masks()
    assert danger[0] == {
        "U": caution3,      # blocked by wall (4,4), stays at (4,5) in bomb (6,5) range
        "D": lethal_flame,  # (4,6) has active flame
        "L": caution3,      # (3,5) is in bomb (6,5) range (distance 3)
        "R": caution3,      # (5,5) is in bomb (6,5) range (distance 1)
        "S": caution3,      # (4,5) is in bomb (6,5) range (distance 2)
    }
    assert danger[1] == {m: safe for m in ("U", "D", "L", "R", "S")}

    # Move P0 to (3, 4) where (3, 5) is in bomb (6,5) range, while U/L/R/S are safe
    engine.state.players[0].x, engine.state.players[0].y = 3, 4
    packet = engine.serialize_beat_state(player_id=0, timestamp_ms=123456)
    assert packet["danger_actions"] == {
        "U": safe,
        "D": caution3,  # stepping down onto (3,5) enters bomb (6,5) blast range
        "L": safe,
        "R": safe,      # blocked by wall (4,4), stays at safe (3,4)
        "S": safe,
    }
    # Queued bomb preview for P0 at (3, 4) stops before wall (4, 4)
    preview_coords = {(pt["x"], pt["y"]) for pt in packet["bomb_preview_cells"]}
    assert (3, 4) in preview_coords
    assert (4, 4) not in preview_coords
    assert (3, 1) in preview_coords

    all_packets = engine.serialize_all_beat_states(timestamp_ms=123456)
    assert set(all_packets.keys()) == {0, 1}
    assert all_packets[0] == packet
    assert all_packets[0]["board"] is all_packets[1]["board"]
    assert all_packets[0]["players"] is all_packets[1]["players"]
    assert all_packets[0]["blast_cells"] is all_packets[1]["blast_cells"]
    assert all_packets[0]["danger_actions"] != all_packets[1]["danger_actions"]


def test_chain_reaction_blast_preview_and_lethal_danger_mask() -> None:
    # Turn 10: Bomb A at (1, 1) explodes now (explode_at=10), chaining Bomb B at (4, 1) (explode_at=13)!
    # P0 stands at (6, 1): moving right to (7, 1) enters Bomb B's chained ray -> must be LETHAL (rem=0)!
    # Bomb C at (1, 5) (explode_at=12, dist 4 from A -> NOT chained) threatens (3, 5) as CAUTION (rem=2),
    # while crate at (4, 5) shields (5, 5) as SAFE.
    engine = _open_engine([(6, 1), (3, 5)], crates=[(4, 5)])
    engine.state.turn = 10
    engine.state.bombs = [
        Bomb(owner=0, x=1, y=1, explode_at=10),
        Bomb(owner=1, x=4, y=1, explode_at=13),
        Bomb(owner=0, x=1, y=5, explode_at=12),
    ]

    packets = engine.serialize_all_beat_states(timestamp_ms=999)
    p0_pkt = packets[0]
    p1_pkt = packets[1]

    bomb_b = next(b for b in p0_pkt["bombs"] if (b["x"], b["y"]) == (4, 1))
    assert bomb_b["effective_explode_at"] == 10
    assert bomb_b["effective_rem"] == 0
    assert bomb_b["chained"] is True

    bomb_c = next(b for b in p0_pkt["bombs"] if (b["x"], b["y"]) == (1, 5))
    assert bomb_c["effective_explode_at"] == 12
    assert bomb_c["effective_rem"] == 2
    assert bomb_c["chained"] is False

    # P0 at (6, 1): S/L/R are all on chained Bomb B's ray (rem=0 -> lethal), while D=(6,2) is safe!
    assert p0_pkt["danger_actions"]["R"] == {"level": "lethal", "rem": 0, "in_active_flame": False}
    assert p0_pkt["danger_actions"]["S"] == {"level": "lethal", "rem": 0, "in_active_flame": False}
    assert p0_pkt["danger_actions"]["D"] == {"level": "safe", "rem": None, "in_active_flame": False}

    # P1 at (3, 5): S is caution (rem=2 from unchained Bomb C)
    assert p1_pkt["danger_actions"]["S"] == {"level": "caution", "rem": 2, "in_active_flame": False}

    blast_map = {(c["x"], c["y"]): c["min_rem"] for c in p0_pkt["blast_cells"]}
    assert blast_map[(7, 1)] == 0
    assert blast_map[(4, 5)] == 2
    assert (5, 5) not in blast_map
