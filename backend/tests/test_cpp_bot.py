from __future__ import annotations

import asyncio
import time

import pytest
from app.engine import ActionCmd, Board, Bomb, GameEngine, GameState, MapParams, Move, PlayerState, Tile
from app.main import create_app
from app.players import BotDifficulty, CppBotClient, is_native_cpp_available
from fastapi.testclient import TestClient


def test_native_cpp_extension_loaded_and_api_status() -> None:
    assert is_native_cpp_available() is True

    app = create_app()
    with TestClient(app) as client:
        res = client.get("/api/ai/status")
        assert res.status_code == 200
        payload = res.json()
        assert payload["cpp_ai_enabled"] is True
        assert payload["difficulties"] == ["easy", "normal", "hard", "master"]


def test_cpp_forecast_exact_rule_parity_with_python_engine() -> None:
    """Verify C++ FastSimulator Forecast matches Python GameEngine cell-for-cell across chains, crates, flames & shrink."""
    import beat_bomberman_cpp

    size = 13
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            if x == 0 or y == 0 or x == size - 1 or y == size - 1 or (x % 2 == 0 and y % 2 == 0):
                row.append("#")
            else:
                row.append(".")
        rows.append("".join(row))

    board = Board.from_string_rows(rows)
    # Place crates along blast rays to verify ray-blocking and destruction timing
    board.set_tile(5, 3, Tile.CRATE)
    board.set_tile(3, 5, Tile.CRATE)
    board.set_tile(1, 3, Tile.CRATE)  # Will be swallowed by shrink at turn 150

    params = MapParams.for_player_count(2)
    # Place players safely in inner area far from bombs
    players = [
        PlayerState(id=0, x=9, y=9, name="P0", is_bot=True),
        PlayerState(id=1, x=9, y=11, name="P1", is_bot=True),
    ]
    # Turn 147 -> shrink hits layer 1 at turn 150 (k=3)
    bombs = [
        Bomb(owner=0, x=3, y=3, explode_at=148),  # Explodes at k=1
        Bomb(owner=1, x=3, y=1, explode_at=151),  # Chained by (3,3) at k=1!
        Bomb(owner=0, x=1, y=5, explode_at=152),  # Swallowed by shrink at k=3 without exploding!
    ]
    state = GameState(board=board, params=params, players=players, bombs=bombs, turn=147)
    engine = GameEngine(state=state)

    init_cfg = engine.build_init_config(bpm=100, cutoff_ms=150)
    topo = CppBotClient.build_shared_topology(init_cfg)
    snap = CppBotClient.build_cpp_snapshot(engine.state)

    horizon = 8
    cpp_safe_grids = beat_bomberman_cpp.forecast_safe_grids(topo, snap, horizon)
    assert len(cpp_safe_grids) == horizon

    # Step authoritative Python engine forward with all players staying put and compare each turn
    for k in range(horizon):
        cur_turn = engine.state.turn
        engine.step_turn({0: ActionCmd(Move.STAY, 0), 1: ActionCmd(Move.STAY, 0)})
        lethal_cells = {
            (f.x, f.y) for f in engine.state.flames if f.last_lethal_turn >= cur_turn
        }
        expected_safe = []
        for y in range(size):
            for x in range(size):
                is_floor = engine.state.board.get_tile(x, y) is Tile.FLOOR
                is_safe = 1 if (is_floor and (x, y) not in lethal_cells) else 0
                expected_safe.append(is_safe)

        assert list(cpp_safe_grids[k]) == expected_safe, f"Mismatch at forecast step k={k} (turn={cur_turn})"


@pytest.mark.parametrize("difficulty", ["easy", "normal", "hard", "master"])
def test_cpp_bot_escapes_imminent_bomb_all_difficulties(difficulty: str) -> None:
    """Every difficulty tier must step off a bomb exploding on the current turn when a safe exit exists."""
    import beat_bomberman_cpp

    size = 13
    board = Board(size, size)
    for y in range(size):
        for x in range(size):
            if Board.is_static_permanent_wall(x, y, size):
                board.set_tile(x, y, Tile.WALL)

    params = MapParams.for_player_count(2)
    # Bot 0 stands at (3, 3) with a bomb at (3, 3) exploding at turn 5, currently turn 4;
    # Wait: bomb at (3, 3) has blast along row 3 & col 3, so escaping requires moving to e.g. (3, 2) or (2, 3) then turning corner!
    # At turn 4, standing at (3, 2) with bomb at (3, 3) explode_at=4 means (3, 2) IS hit this turn,
    # whereas stepping to (3, 1) -> (2, 1) isn't reachable in 1 step; let's put bot at (2, 3) where (2, 2) is wall,
    # wait: (3, 1) is distance 2 from (3, 3), still in blast range 3!
    # Put bot at (4, 3) (x=4, y=3 -> up/down (4,2)/(4,4) are walls), wait put bot at (5, 3):
    # (5, 2) and (5, 4) are FLOOR (x=5 odd)! Moving U->(5,2) or D->(5,4) immediately leaves the blast line of (3,3)!
    players = [
        PlayerState(id=0, x=5, y=3, name="Bot0", is_bot=True),
        PlayerState(id=1, x=11, y=11, name="Bot1", is_bot=True),
    ]
    bombs = [Bomb(owner=0, x=3, y=3, explode_at=4)]
    engine = GameEngine(GameState(board=board, params=params, players=players, bombs=bombs, turn=4))

    init_cfg = engine.build_init_config(bpm=100, cutoff_ms=150)
    topo = CppBotClient.build_shared_topology(init_cfg)
    agent = beat_bomberman_cpp.CppBotAgent(0, topo, difficulty, 42)
    snap = CppBotClient.build_cpp_snapshot(engine.state)

    move_ch, _ = agent.compute_action_sync(snap, 0)
    assert move_ch in ("U", "D"), f"{difficulty} failed to step off blast ray, chose {move_ch!r}"


def test_cpp_master_endgame_solver_handles_shrunk_2p_board() -> None:
    """Master strategy activates the 64-cell Bitboard EndgameSolver cleanly on shrunk 2-player arenas."""
    import beat_bomberman_cpp

    size = 13
    board = Board(size, size)
    for y in range(size):
        for x in range(size):
            if Board.is_static_permanent_wall(x, y, size) or min(x, y, size - 1 - x, size - 1 - y) <= 2:
                board.set_tile(x, y, Tile.WALL)

    params = MapParams.for_player_count(2)
    # Turn 171: shrink layer 2 already applied -> interior 7x7 minus pillars = 40 non-wall cells (<= 64)
    players = [
        PlayerState(id=0, x=3, y=3, name="Master0", is_bot=True, kill_share=0.5),
        PlayerState(id=1, x=9, y=9, name="Rival1", is_bot=True, kill_share=0.0),
    ]
    engine = GameEngine(GameState(board=board, params=params, players=players, turn=171))

    init_cfg = engine.build_init_config(bpm=100, cutoff_ms=150)
    topo = CppBotClient.build_shared_topology(init_cfg)
    agent = beat_bomberman_cpp.CppBotAgent(0, topo, "master", 12345)
    assert agent.strategy_name == "MasterSearchStrategy"

    t0 = time.perf_counter()
    move_ch, bomb_flag = agent.compute_action_sync(CppBotClient.build_cpp_snapshot(engine.state), 0)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert move_ch in ("U", "D", "L", "R", "S")
    assert bomb_flag in (0, 1)
    assert elapsed_ms < 250.0


async def test_concurrent_10_cpp_bots_flyweight_and_cooperative_cancellation() -> None:
    """10 concurrent CppBotClients sharing 1 Flyweight ArenaTopology survive tight cutoffs with zero races."""
    difficulties = [
        BotDifficulty.EASY,
        BotDifficulty.NORMAL,
        BotDifficulty.HARD,
        BotDifficulty.MASTER,
        BotDifficulty.EASY,
        BotDifficulty.NORMAL,
        BotDifficulty.HARD,
        BotDifficulty.MASTER,
        BotDifficulty.NORMAL,
        BotDifficulty.HARD,
    ]
    specs = [(f"Bot-{i}", True, diff.value) for i, diff in enumerate(difficulties)]
    engine = GameEngine.create_match(specs, seed=77)
    init_cfg = engine.build_init_config(bpm=120, cutoff_ms=100)
    shared_topo = CppBotClient.build_shared_topology(init_cfg)

    bots = [
        CppBotClient(
            player_id=i,
            name=f"Bot-{i}",
            difficulty=diff,
            shared_topology=shared_topo,
            seed=1000 + i,
        )
        for i, diff in enumerate(difficulties)
    ]

    try:
        await asyncio.gather(*(b.on_game_init(init_cfg) for b in bots))
        assert all(b.using_native_cpp for b in bots)

        for _ in range(15):
            if engine.is_game_over():
                break
            packets = engine.serialize_all_beat_states()
            await asyncio.gather(*(b.on_beat_start(engine, packets[b.player_id]) for b in bots))
            # Tight 4ms search window to force cooperative cancellation mid-search
            await asyncio.sleep(0.004)
            t_harvest = time.perf_counter()
            cmds = await asyncio.gather(*(b.harvest_action(timeout_ms=50.0) for b in bots))
            harvest_ms = (time.perf_counter() - t_harvest) * 1000.0
            assert harvest_ms < 150.0

            actions = {b.player_id: cmd for b, cmd in zip(bots, cmds)}
            for cmd in actions.values():
                assert isinstance(cmd, ActionCmd)
                assert cmd.move in Move
                assert cmd.bomb in (0, 1)
            engine.step_turn(actions)
    finally:
        for b in bots:
            b.close()


def test_rest_and_ws_per_bot_difficulty_management() -> None:
    app = create_app()
    with TestClient(app) as client:
        room = client.post(
            "/api/rooms",
            json={"name": "Diff Arena", "bpm": 900, "cutoff_ms": 20, "max_players": 4},
        ).json()
        room_id = room["room_id"]

        # REST add bot with explicit difficulty
        add_res = client.post(
            f"/api/rooms/{room_id}/bots",
            json={"name": "HardBot", "difficulty": "hard"},
        )
        assert add_res.status_code == 200
        bot_slot = add_res.json()["participants"][0]
        assert bot_slot["bot_difficulty"] == "hard"

        # REST invalid difficulty rejected
        bad_res = client.post(
            f"/api/rooms/{room_id}/bots",
            json={"name": "BadBot", "difficulty": "godmode"},
        )
        assert bad_res.status_code == 422

        # REST PATCH difficulty
        patch_res = client.patch(
            f"/api/rooms/{room_id}/bots/{bot_slot['slot_id']}",
            json={"difficulty": "master"},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["participants"][0]["bot_difficulty"] == "master"

        # WebSocket per-bot difficulty add + update + match start propagation
        with client.websocket_connect(f"/ws/{room_id}?name=Alice") as ws:
            assert ws.receive_json()["type"] == "WELCOME"
            rs = ws.receive_json()
            assert rs["type"] == "ROOM_STATE"
            assert len(rs["participants"]) == 2

            ws.send_json({"type": "ADD_BOT", "name": "EasyBot", "difficulty": "easy"})
            rs2 = ws.receive_json()
            assert rs2["type"] == "ROOM_STATE"
            easy_bot = next(p for p in rs2["participants"] if p["name"] == "EasyBot")
            assert easy_bot["bot_difficulty"] == "easy"

            ws.send_json(
                {
                    "type": "SET_BOT_DIFFICULTY",
                    "slot_id": easy_bot["slot_id"],
                    "difficulty": "normal",
                }
            )
            rs3 = ws.receive_json()
            assert rs3["type"] == "ROOM_STATE"
            updated_bot = next(p for p in rs3["participants"] if p["slot_id"] == easy_bot["slot_id"])
            assert updated_bot["bot_difficulty"] == "normal"

            ws.send_json({"type": "SET_READY", "ready": True})
            ws.receive_json()
            ws.send_json({"type": "START_GAME"})

            beat_msg = None
            for _ in range(15):
                msg = ws.receive_json()
                if msg["type"] == "BEAT_STATE":
                    beat_msg = msg
                    break

            assert beat_msg is not None
            diffs_by_name = {p["name"]: p["bot_difficulty"] for p in beat_msg["players"]}
            assert diffs_by_name["HardBot"] == "master"
            assert diffs_by_name["EasyBot"] == "normal"
            assert diffs_by_name["Alice"] is None


def test_master_decisively_outscores_easy_in_duels() -> None:
    """Verify Master strategy measurably outperforms Easy strategy across mirrored 2P matches."""
    import beat_bomberman_cpp

    master_total = 0.0
    easy_total = 0.0
    num_seeds = 6

    for seed in range(1, num_seeds + 1):
        for swap in (False, True):
            specs = (
                [("Easy", True, "easy"), ("Master", True, "master")]
                if swap
                else [("Master", True, "master"), ("Easy", True, "easy")]
            )
            engine = GameEngine.create_match(specs, seed=seed)
            init_cfg = engine.build_init_config(bpm=100, cutoff_ms=150)
            topo = CppBotClient.build_shared_topology(init_cfg)
            agents = [
                beat_bomberman_cpp.CppBotAgent(
                    i, topo, specs[i][2], 10000 + seed * 17 + i
                )
                for i in range(2)
            ]

            while not engine.is_game_over():
                snap = CppBotClient.build_cpp_snapshot(engine.state)
                actions = {}
                for i, agent in enumerate(agents):
                    if engine.state.players[i].alive:
                        mv, bm = agent.compute_action_sync(snap, 0)
                        actions[i] = ActionCmd(Move(mv), bm)
                    else:
                        actions[i] = ActionCmd(Move.STAY, 0)
                engine.step_turn(actions)

            rankings = {r.name: r.total_score for r in engine.get_rankings()}
            master_total += rankings["Master"]
            easy_total += rankings["Easy"]

    assert master_total > easy_total, f"Expected Master ({master_total:.2f}) > Easy ({easy_total:.2f})"
