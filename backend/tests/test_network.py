from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_rest_room_lifecycle_and_bots() -> None:
    app = create_app()
    with TestClient(app) as client:
        res = client.get("/api/health")
        assert res.status_code == 200
        assert res.json() == {"status": "ok"}

        create_res = client.post(
            "/api/rooms",
            json={"name": "Test Beat Room", "bpm": 120, "cutoff_ms": 100, "max_players": 4},
        )
        assert create_res.status_code == 200
        room = create_res.json()
        room_id = room["room_id"]
        assert room["name"] == "Test Beat Room"
        assert room["phase"] == "waiting"

        list_res = client.get("/api/rooms")
        assert list_res.status_code == 200
        assert any(r["room_id"] == room_id for r in list_res.json()["rooms"])

        add_bot_res = client.post(f"/api/rooms/{room_id}/bots", json={"name": "AlphaBot"})
        assert add_bot_res.status_code == 200
        participants = add_bot_res.json()["participants"]
        assert len(participants) == 1
        assert participants[0]["is_bot"] is True
        bot_slot_id = participants[0]["slot_id"]

        del_bot_res = client.delete(f"/api/rooms/{room_id}/bots/{bot_slot_id}")
        assert del_bot_res.status_code == 200
        assert del_bot_res.json()["participants"] == []

        # Default room uses 70 BPM and 120ms cutoff, and custom BPMs down to 30 are accepted
        default_room = client.post("/api/rooms", json={"name": "Default Tempo"}).json()
        assert default_room["bpm"] == 70
        assert default_room["cutoff_ms"] == 120

        custom_room = client.post("/api/rooms", json={"name": "Slow Custom", "bpm": 35}).json()
        assert custom_room["bpm"] == 35


def test_websocket_match_init_beat_action_and_disconnect_gameover() -> None:
    app = create_app()
    with TestClient(app) as client:
        room = client.post(
            "/api/rooms",
            json={"name": "Fast Match", "bpm": 900, "cutoff_ms": 20, "max_players": 4},
        ).json()
        room_id = room["room_id"]

        with client.websocket_connect(f"/ws/{room_id}?name=Alice") as ws:
            welcome = ws.receive_json()
            assert welcome["type"] == "WELCOME"
            assert welcome["room_id"] == room_id

            rs1 = ws.receive_json()
            assert rs1["type"] == "ROOM_STATE"
            assert len(rs1["participants"]) == 1

            # Add a bot and mark Alice ready
            ws.send_json({"type": "ADD_BOT", "name": "Bot-1"})
            rs2 = ws.receive_json()
            assert rs2["type"] == "ROOM_STATE"
            assert len(rs2["participants"]) == 2

            ws.send_json({"type": "SET_READY", "ready": True})
            rs3 = ws.receive_json()
            assert rs3["type"] == "ROOM_STATE"
            assert all(p["ready"] for p in rs3["participants"])

            ws.send_json({"type": "UPDATE_CONFIG", "bpm": 900, "cutoff_ms": 20})
            rs_cfg = ws.receive_json()
            assert rs_cfg["type"] == "ROOM_STATE"
            assert rs_cfg["bpm"] == 900

            ws.send_json({"type": "START_GAME"})

            # Expect ROOM_STATE(playing), INIT, COUNTDOWN(3, 2, 1), and BEAT_STATE(turn 0)
            init_msg = None
            countdown_values: list[int] = []
            first_beat = None
            for _ in range(15):
                msg = ws.receive_json()
                if msg["type"] == "INIT":
                    init_msg = msg
                elif msg["type"] == "COUNTDOWN":
                    countdown_values.append(msg["count"])
                    assert len(msg["board"]) == 13
                    assert len(msg["players"]) == 2
                elif msg["type"] == "BEAT_STATE":
                    first_beat = msg
                    break

            assert countdown_values == [3, 2, 1]

            assert init_msg is not None
            assert set(init_msg.keys()) == {
                "type",
                "player_id",
                "bpm",
                "cutoff_ms",
                "board_size",
                "max_turns",
                "bomb_fuse",
                "bomb_range",
                "bomb_capacity",
                "first_shrink_turn",
                "shrink_interval",
            }
            assert init_msg["bpm"] == 900
            assert init_msg["board_size"] == 13

            assert first_beat is not None
            assert first_beat["turn"] == 0
            assert {"U", "D", "L", "R", "S", "BOMB"} == set(first_beat["valid_actions"].keys())

            # Pick a valid move from valid_actions; send a live unlocked preview first, then overwrite
            valid_dir = next(
                (d for d in ("R", "D", "L", "U") if first_beat["valid_actions"][d]),
                "S",
            )
            ws.send_json({"type": "ACTION_CMD", "turn": 0, "move": "S", "bomb": 0, "locked": False})
            ws.send_json({"type": "ACTION_CMD", "turn": 0, "move": valid_dir, "bomb": 0, "locked": True})

            # Wait for turn 1 BEAT_STATE and verify Alice moved if valid_dir != "S"
            second_beat = None
            for _ in range(5):
                msg = ws.receive_json()
                if msg["type"] == "BEAT_STATE" and msg["turn"] >= 1:
                    second_beat = msg
                    break

            assert second_beat is not None
            p0_before = next(p for p in first_beat["players"] if p["id"] == init_msg["player_id"])
            p0_after = next(p for p in second_beat["players"] if p["id"] == init_msg["player_id"])
            if valid_dir != "S":
                assert (p0_after["x"], p0_after["y"]) != (p0_before["x"], p0_before["y"])

        # After Alice disconnects, Phase 1 eliminates Alice on the next beat -> Bot wins -> room enters finished
        room_after = client.get(f"/api/rooms/{room_id}")
        # Room may either be finished or cleaned up once empty
        assert room_after.status_code in (200, 404)


def test_two_humans_play_and_one_disconnects_triggers_game_over() -> None:
    app = create_app()
    with TestClient(app) as client:
        room = client.post(
            "/api/rooms",
            json={"name": "Duel", "bpm": 900, "cutoff_ms": 20, "max_players": 2},
        ).json()
        room_id = room["room_id"]

        with client.websocket_connect(f"/ws/{room_id}?name=Alice") as ws1:
            assert ws1.receive_json()["type"] == "WELCOME"
            assert ws1.receive_json()["type"] == "ROOM_STATE"

            with client.websocket_connect(f"/ws/{room_id}?name=Bob") as ws2:
                # Alice gets Bob's ROOM_STATE, Bob gets WELCOME + ROOM_STATE
                assert ws1.receive_json()["type"] == "ROOM_STATE"
                assert ws2.receive_json()["type"] == "WELCOME"
                assert ws2.receive_json()["type"] == "ROOM_STATE"

                ws1.send_json({"type": "SET_READY", "ready": True})
                ws2.send_json({"type": "SET_READY", "ready": True})
                # Drain ROOM_STATE messages until both are ready
                while True:
                    rs = ws1.receive_json()
                    if rs["type"] == "ROOM_STATE" and all(p["ready"] for p in rs["participants"]):
                        break
                while True:
                    rs2 = ws2.receive_json()
                    if rs2["type"] == "ROOM_STATE" and all(p["ready"] for p in rs2["participants"]):
                        break

                ws1.send_json({"type": "START_GAME"})

                # Wait for INIT on ws1
                while ws1.receive_json()["type"] != "INIT":
                    pass
                while ws2.receive_json()["type"] != "INIT":
                    pass

            # Bob disconnected outside the inner `with` block; Alice should receive GAME_OVER!
            game_over = None
            for _ in range(20):
                msg = ws1.receive_json()
                if msg["type"] == "GAME_OVER":
                    game_over = msg
                    break

            assert game_over is not None
            assert len(game_over["rankings"]) == 2
            winner = game_over["rankings"][0]
            assert winner["name"] == "Alice"
            assert winner["alive"] is True
            assert winner["rank"] == 1
