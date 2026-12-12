from __future__ import annotations

import asyncio
import random
import threading
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, Optional

from app.engine import ActionCmd, Board, GameState, InitConfig, Move, Tile

from .base import IPlayer

if TYPE_CHECKING:
    from app.engine import GameEngine

try:
    import beat_bomberman_cpp  # type: ignore  # Phase 4 optional native extension
except ImportError:
    beat_bomberman_cpp = None

_BOT_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="beatbot")


class CppBotClient(IPlayer):
    """Async adapter for AI bots (uses native C++ pybind11 core when compiled, else Python heuristic)."""

    def __init__(self, player_id: int, name: str = "Bot") -> None:
        self.player_id = player_id
        self.name = name
        self._init_config: Optional[InitConfig] = None
        self._cpp_agent = None
        self._stop_flag = threading.Event()
        self._search_future: Optional[Future[ActionCmd]] = None
        self._best_cmd: ActionCmd = ActionCmd(move=Move.STAY, bomb=0)
        self._best_lock = threading.Lock()
        self._rng = random.Random(1000 + player_id)

    def get_id(self) -> int:
        return self.player_id

    async def on_game_init(self, init_config: InitConfig) -> None:
        self._init_config = init_config
        if beat_bomberman_cpp is not None:
            # Hook reserved for Phase 4 C++ ArenaTopology + CppBotAgent initialization
            pass

    async def on_beat_start(
        self,
        engine: "GameEngine",
        beat_packet: dict[str, Any],
    ) -> None:
        state = engine.state
        me = state.get_player(self.player_id)
        if not me.alive:
            with self._best_lock:
                self._best_cmd = ActionCmd(move=Move.STAY, bomb=0, turn=state.turn)
            self._search_future = None
            return

        snapshot = self._snapshot_state(state)
        self._stop_flag.clear()
        with self._best_lock:
            self._best_cmd = ActionCmd(move=Move.STAY, bomb=0, turn=state.turn)

        self._search_future = _BOT_EXECUTOR.submit(
            self._run_search_sync,
            snapshot,
            beat_packet.get("valid_actions", {}),
            self._stop_flag,
        )

    async def harvest_action(self, timeout_ms: float) -> ActionCmd:
        self._stop_flag.set()
        if self._search_future is not None:
            loop = asyncio.get_running_loop()
            try:
                cmd = await asyncio.wait_for(
                    loop.run_in_executor(None, self._search_future.result, max(0.01, timeout_ms / 1000.0)),
                    timeout=max(0.02, timeout_ms / 1000.0 + 0.01),
                )
                return cmd
            except Exception:
                pass
        with self._best_lock:
            return self._best_cmd

    def _snapshot_state(self, state: GameState) -> dict:
        return {
            "turn": state.turn,
            "params": state.params,
            "grid": state.board.snapshot_grid(),
            "width": state.board.width,
            "height": state.board.height,
            "players": [(p.id, p.x, p.y, p.alive) for p in state.players],
            "bombs": [(b.owner, b.x, b.y, b.explode_at) for b in state.bombs],
            "flames": [(f.x, f.y, f.last_lethal_turn) for f in state.flames],
        }

    def _run_search_sync(
        self,
        snap: dict,
        valid_mask: dict[str, bool],
        stop_flag: threading.Event,
    ) -> ActionCmd:
        turn: int = snap["turn"]
        params = snap["params"]
        board = Board(snap["width"], snap["height"], snap["grid"])
        players = snap["players"]
        bombs = snap["bombs"]
        flames = snap["flames"]

        me = next(p for p in players if p[0] == self.player_id)
        mx, my, alive = me[1], me[2], me[3]
        if not alive:
            return ActionCmd(move=Move.STAY, bomb=0, turn=turn)

        bomb_coords = {(bx, by) for _, bx, by, _ in bombs}
        danger = self._compute_danger_map(board, params, turn, bombs, flames)

        # Candidate moves allowed by valid_mask (always fallback to Move.STAY)
        candidate_moves = [m for m in Move if valid_mask.get(m, m is Move.STAY)]
        if not candidate_moves:
            candidate_moves = [Move.STAY]

        # Score each move by safety, escape reachability, and objective proximity
        best_move = Move.STAY
        best_score = -1e9
        best_bomb = 0

        for move in candidate_moves:
            if stop_flag.is_set():
                break
            dx, dy = move.delta
            nx, ny = mx + dx, my + dy
            cell_danger = danger.get((nx, ny), 0.0)
            escape_space = self._bfs_safe_reach(board, (nx, ny), bomb_coords, danger, max_depth=4)
            crate_dist = self._nearest_crate_dist(board, (nx, ny), bomb_coords)
            center_dist = abs(nx - board.width // 2) + abs(ny - board.height // 2)

            score = -cell_danger * 100.0 + min(escape_space, 8) * 4.0 - crate_dist * 0.8 - center_dist * 0.15
            if move is Move.STAY:
                score -= 0.05  # Slight preference for moving over standing still unless safer
            score += self._rng.uniform(0.0, 0.02)

            if score > best_score:
                best_score = score
                best_move = move
                with self._best_lock:
                    self._best_cmd = ActionCmd(move=best_move, bomb=0, turn=turn)

        # Evaluate placing a bomb if legal and safe escape exists after moving away
        if not stop_flag.is_set() and valid_mask.get("BOMB", False) and best_move is not Move.STAY:
            hypothetical_bombs = list(bombs) + [(self.player_id, mx, my, turn + params.bomb_fuse)]
            hypo_danger = self._compute_danger_map(board, params, turn, hypothetical_bombs, flames)
            dx, dy = best_move.delta
            tx, ty = mx + dx, my + dy
            # Only drop bomb if target move has a genuinely safe tile within 3 steps
            if self._has_completely_safe_escape(
                board, (tx, ty), bomb_coords | {(mx, my)}, hypo_danger, max_depth=4
            ):
                if self._adjacent_to_crate_or_enemy(board, (mx, my), players):
                    best_bomb = 1

        cmd = ActionCmd(move=best_move, bomb=best_bomb, turn=turn)
        with self._best_lock:
            self._best_cmd = cmd
        return cmd

    def _compute_danger_map(
        self,
        board: Board,
        params,
        turn: int,
        bombs: list[tuple[int, int, int, int]],
        flames: list[tuple[int, int, int]],
    ) -> dict[tuple[int, int], float]:
        danger: dict[tuple[int, int], float] = {}
        for fx, fy, last_lethal in flames:
            if last_lethal >= turn:
                danger[(fx, fy)] = max(danger.get((fx, fy), 0.0), 10.0)

        for _, bx, by, explode_at in bombs:
            rem = max(0, explode_at - turn)
            weight = 9.0 if rem <= 1 else (5.0 / (rem + 0.5))
            danger[(bx, by)] = max(danger.get((bx, by), 0.0), weight)
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                for step in range(1, params.bomb_range + 1):
                    nx, ny = bx + dx * step, by + dy * step
                    if not board.in_bounds(nx, ny):
                        break
                    tile = board.get_tile(nx, ny)
                    if tile is Tile.WALL:
                        break
                    danger[(nx, ny)] = max(danger.get((nx, ny), 0.0), weight)
                    if tile.is_destructible:
                        break

        # Upcoming shrink warning
        next_shrink = Board.shrink_layer_at_turn(turn + 1, params)
        if next_shrink is not None:
            for y in range(board.height):
                for x in range(board.width):
                    if board.is_in_shrink_ring(x, y, next_shrink):
                        danger[(x, y)] = max(danger.get((x, y), 0.0), 8.0)

        return danger

    @staticmethod
    def _bfs_safe_reach(
        board: Board,
        start: tuple[int, int],
        bomb_coords: set[tuple[int, int]],
        danger: dict[tuple[int, int], float],
        max_depth: int,
    ) -> int:
        seen = {start}
        q = deque([(start[0], start[1], 0)])
        safe_count = 1 if danger.get(start, 0.0) < 2.0 else 0
        while q:
            cx, cy, d = q.popleft()
            if d >= max_depth:
                continue
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                nx, ny = cx + dx, cy + dy
                if (
                    (nx, ny) not in seen
                    and board.in_bounds(nx, ny)
                    and board.get_tile(nx, ny).is_walkable
                    and (nx, ny) not in bomb_coords
                ):
                    seen.add((nx, ny))
                    if danger.get((nx, ny), 0.0) < 2.0:
                        safe_count += 1
                    q.append((nx, ny, d + 1))
        return safe_count

    @staticmethod
    def _has_completely_safe_escape(
        board: Board,
        start: tuple[int, int],
        bomb_coords: set[tuple[int, int]],
        danger: dict[tuple[int, int], float],
        max_depth: int,
    ) -> bool:
        if danger.get(start, 0.0) == 0.0:
            return True
        seen = {start}
        q = deque([(start[0], start[1], 0)])
        while q:
            cx, cy, d = q.popleft()
            if d >= max_depth:
                continue
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                nx, ny = cx + dx, cy + dy
                if (
                    (nx, ny) not in seen
                    and board.in_bounds(nx, ny)
                    and board.get_tile(nx, ny).is_walkable
                    and (nx, ny) not in bomb_coords
                ):
                    if danger.get((nx, ny), 0.0) == 0.0:
                        return True
                    seen.add((nx, ny))
                    q.append((nx, ny, d + 1))
        return False

    @staticmethod
    def _nearest_crate_dist(
        board: Board,
        start: tuple[int, int],
        bomb_coords: set[tuple[int, int]],
    ) -> int:
        seen = {start}
        q = deque([(start[0], start[1], 0)])
        while q:
            cx, cy, d = q.popleft()
            if d >= 10:
                break
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                nx, ny = cx + dx, cy + dy
                if not board.in_bounds(nx, ny) or (nx, ny) in seen:
                    continue
                tile = board.get_tile(nx, ny)
                if tile is Tile.CRATE:
                    return d + 1
                if tile.is_walkable and (nx, ny) not in bomb_coords:
                    seen.add((nx, ny))
                    q.append((nx, ny, d + 1))
        return 12

    def _adjacent_to_crate_or_enemy(
        self,
        board: Board,
        pos: tuple[int, int],
        players: list[tuple[int, int, int, bool]],
    ) -> bool:
        px, py = pos
        for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
            nx, ny = px + dx, py + dy
            if board.in_bounds(nx, ny) and board.get_tile(nx, ny) is Tile.CRATE:
                return True
        for pid, ex, ey, alive in players:
            if pid != self.player_id and alive and abs(ex - px) + abs(ey - py) <= 3:
                return True
        return False
