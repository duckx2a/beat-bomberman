from __future__ import annotations

import asyncio
import random
import threading
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Optional

from app.engine import ActionCmd, Board, GameState, InitConfig, Move, Tile

from .base import IPlayer

if TYPE_CHECKING:
    from app.engine import GameEngine

try:
    import beat_bomberman_cpp  # type: ignore  # Phase 4 native C++17 pybind11 extension
except ImportError:
    beat_bomberman_cpp = None

_BOT_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="beatbot")


class BotDifficulty(StrEnum):
    """Selectable AI difficulty tiers mapped to C++ ISearchStrategy implementations."""

    EASY = "easy"
    NORMAL = "normal"
    HARD = "hard"
    MASTER = "master"


VALID_DIFFICULTIES: tuple[str, ...] = tuple(d.value for d in BotDifficulty)


def normalize_difficulty(value: Optional[str | BotDifficulty]) -> BotDifficulty:
    """Validate and normalize a bot difficulty value (defaults to NORMAL when None)."""
    if value is None:
        return BotDifficulty.NORMAL
    if isinstance(value, BotDifficulty):
        return value
    cleaned = str(value).strip().lower()
    aliases = {
        "novice": BotDifficulty.EASY,
        "medium": BotDifficulty.NORMAL,
        "tactical": BotDifficulty.NORMAL,
        "advanced": BotDifficulty.HARD,
        "nightmare": BotDifficulty.MASTER,
        "insane": BotDifficulty.MASTER,
    }
    if cleaned in aliases:
        return aliases[cleaned]
    try:
        return BotDifficulty(cleaned)
    except ValueError as exc:
        raise ValueError(
            f"Invalid bot difficulty {value!r}; expected one of {', '.join(VALID_DIFFICULTIES)}"
        ) from exc


def is_native_cpp_available() -> bool:
    """Return True if the compiled C++17 beat_bomberman_cpp pybind11 module is loaded."""
    return beat_bomberman_cpp is not None


class CppBotClient(IPlayer):
    """Async adapter for AI bots (uses native C++17 pybind11 core when compiled, else Python fallback)."""

    def __init__(
        self,
        player_id: int,
        name: str = "Bot",
        difficulty: str | BotDifficulty = BotDifficulty.NORMAL,
        shared_topology: Any = None,
        seed: int = 0,
    ) -> None:
        self.player_id = player_id
        self.name = name
        self.difficulty: BotDifficulty = normalize_difficulty(difficulty)
        self._shared_topology = shared_topology
        self._seed = seed if seed else (0x517CC1B727220A95 ^ (player_id + 1))
        self._init_config: Optional[InitConfig] = None
        self._cpp_agent: Any = None
        self._cpp_searching: bool = False
        self._current_turn: int = 0

        # Fallback Python heuristic state
        self._stop_flag = threading.Event()
        self._search_future: Optional[Future[ActionCmd]] = None
        self._best_cmd: ActionCmd = ActionCmd(move=Move.STAY, bomb=0)
        self._best_lock = threading.Lock()
        self._rng = random.Random(1000 + player_id)

    def get_id(self) -> int:
        return self.player_id

    @property
    def using_native_cpp(self) -> bool:
        return self._cpp_agent is not None

    @staticmethod
    def build_shared_topology(init_config: InitConfig) -> Any:
        """Construct a single immutable Flyweight ArenaTopology shared by all bots in a match."""
        if beat_bomberman_cpp is None:
            return None
        p = init_config.params
        return beat_bomberman_cpp.ArenaTopology(
            width=p.board_size,
            height=p.board_size,
            player_count=p.player_count,
            max_turns=p.max_turns,
            bomb_fuse=p.bomb_fuse,
            bomb_range=p.bomb_range,
            bomb_capacity=p.bomb_capacity,
            flame_duration=p.flame_duration,
            first_shrink_turn=p.first_shrink_turn,
            shrink_interval=p.shrink_interval,
            permanent_wall_rows=list(init_config.permanent_walls_grid),
        )

    async def on_game_init(self, init_config: InitConfig) -> None:
        self._init_config = init_config
        self.close()
        if beat_bomberman_cpp is not None:
            topo = self._shared_topology or self.build_shared_topology(init_config)
            self._shared_topology = topo
            self._cpp_agent = beat_bomberman_cpp.CppBotAgent(
                agent_id=self.player_id,
                topology=topo,
                difficulty=self.difficulty.value,
                seed=self._seed,
            )

    def close(self) -> None:
        """Deterministically release the C++ RAII agent (joins its background worker thread)."""
        self._cpp_searching = False
        if self._cpp_agent is not None:
            self._cpp_agent = None

    @staticmethod
    def build_cpp_snapshot(state: GameState) -> Any:
        """Convert authoritative Python GameState into a flat C++ DynamicState snapshot."""
        ds = beat_bomberman_cpp.DynamicState()
        ds.turn = state.turn
        ds.crates_grid = [1 if tile is Tile.CRATE else 0 for row in state.board.grid for tile in row]
        ds.players = [
            beat_bomberman_cpp.PlayerInfo(p.id, p.x, p.y, p.alive, float(p.kill_share))
            for p in state.players
        ]
        ds.bombs = [
            beat_bomberman_cpp.BombInfo(b.owner, b.x, b.y, b.explode_at)
            for b in state.bombs
        ]
        ds.flames = [
            beat_bomberman_cpp.FlameInfo(f.x, f.y, f.owner, f.last_lethal_turn)
            for f in state.flames
            if f.last_lethal_turn >= state.turn
        ]
        return ds

    async def on_beat_start(
        self,
        engine: "GameEngine",
        beat_packet: dict[str, Any],
    ) -> None:
        state = engine.state
        self._current_turn = state.turn
        me = state.get_player(self.player_id)

        if not me.alive:
            self._cpp_searching = False
            with self._best_lock:
                self._best_cmd = ActionCmd(move=Move.STAY, bomb=0, turn=state.turn)
            self._search_future = None
            return

        if self._cpp_agent is not None:
            ds = self.build_cpp_snapshot(state)
            self._cpp_searching = True
            # Non-blocking enqueue into C++ worker thread (GIL released inside binding)
            self._cpp_agent.start_async_search(ds)
            return

        # Fallback path when C++ extension is unavailable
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
        if self._cpp_agent is not None:
            if not self._cpp_searching:
                return ActionCmd(move=Move.STAY, bomb=0, turn=self._current_turn)
            self._cpp_searching = False
            loop = asyncio.get_running_loop()
            try:
                move_ch, bomb_flag = await asyncio.wait_for(
                    loop.run_in_executor(_BOT_EXECUTOR, self._cpp_agent.stop_and_get_best_action),
                    timeout=max(0.05, timeout_ms / 1000.0 + 0.05),
                )
                return ActionCmd(
                    move=Move(move_ch),
                    bomb=1 if bomb_flag else 0,
                    turn=self._current_turn,
                )
            except Exception:
                return ActionCmd(move=Move.STAY, bomb=0, turn=self._current_turn)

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

        candidate_moves = [m for m in Move if valid_mask.get(m, m is Move.STAY)]
        if not candidate_moves:
            candidate_moves = [Move.STAY]

        best_move = Move.STAY
        best_score = -1e9
        best_bomb = 0
        noise_amp = 4.0 if self.difficulty is BotDifficulty.EASY else 0.02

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
                score -= 0.05
            score += self._rng.uniform(0.0, noise_amp)

            if score > best_score:
                best_score = score
                best_move = move
                with self._best_lock:
                    self._best_cmd = ActionCmd(move=best_move, bomb=0, turn=turn)

        if not stop_flag.is_set() and valid_mask.get("BOMB", False) and best_move is not Move.STAY:
            hypothetical_bombs = list(bombs) + [(self.player_id, mx, my, turn + params.bomb_fuse)]
            hypo_danger = self._compute_danger_map(board, params, turn, hypothetical_bombs, flames)
            dx, dy = best_move.delta
            tx, ty = mx + dx, my + dy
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
