from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter, defaultdict, deque

from .models import (
    MOVE_DELTAS,
    TILE_CRATE,
    TILE_FLOOR,
    TILE_WALL,
    ActionCmd,
    Bomb,
    FlameRecord,
    GameState,
    PendingExplosion,
)
from .scoring import apply_final_scores


class IPhaseProcessor(ABC):
    """Single stage in the deterministic 5-phase turn pipeline."""

    @abstractmethod
    def execute(self, state: GameState, actions: dict[int, ActionCmd]) -> None:
        """Mutate `state` in place for this phase."""
        raise NotImplementedError


class ShrinkAndCleanupPhase(IPhaseProcessor):
    """Phase 1: Expire old flames, eliminate invalid/disconnected players, apply shrink ring."""

    def execute(self, state: GameState, actions: dict[int, ActionCmd]) -> None:
        turn = state.turn
        state.flames = [f for f in state.flames if f.last_lethal_turn >= turn]

        for p in state.players:
            if not p.alive:
                continue
            cmd = actions.get(p.id)
            if cmd is None or not cmd.is_syntactically_valid():
                p.alive = False
                p.death_turn = turn
                p.death_cause = "disconnect"

        layer = state.board.shrink_layer_at_turn(turn, state.params)
        if layer is None:
            return

        board = state.board
        for y in range(board.height):
            for x in range(board.width):
                if board.is_in_shrink_ring(x, y, layer):
                    board.set_tile(x, y, TILE_WALL)

        for p in state.players:
            if p.alive and board.is_in_shrink_ring(p.x, p.y, layer):
                p.alive = False
                p.death_turn = turn
                p.death_cause = "shrink"

        state.bombs = [b for b in state.bombs if not board.is_in_shrink_ring(b.x, b.y, layer)]
        state.flames = [f for f in state.flames if not board.is_in_shrink_ring(f.x, f.y, layer)]


class BombPlacementPhase(IPhaseProcessor):
    """Phase 2: Validate bomb placement before movement with fair same-cell conflict rejection."""

    def execute(self, state: GameState, actions: dict[int, ActionCmd]) -> None:
        owner_counts: Counter[int] = Counter(b.owner for b in state.bombs)
        bomb_coords: set[tuple[int, int]] = {(b.x, b.y) for b in state.bombs}

        eligible_by_cell: dict[tuple[int, int], list[int]] = defaultdict(list)
        for p in state.players:
            if not p.alive:
                continue
            cmd = actions.get(p.id)
            if cmd is None or cmd.bomb != 1:
                continue
            pos = (p.x, p.y)
            if pos in bomb_coords:
                continue
            if owner_counts[p.id] >= state.params.bomb_capacity:
                continue
            eligible_by_cell[pos].append(p.id)

        for (x, y), pids in eligible_by_cell.items():
            if len(pids) == 1:
                state.bombs.append(
                    Bomb(
                        owner=pids[0],
                        x=x,
                        y=y,
                        explode_at=state.turn + state.params.bomb_fuse,
                    )
                )


class MovementResolutionPhase(IPhaseProcessor):
    """Phase 3: Simultaneous movement with target conflict and blocking chain propagation."""

    def execute(self, state: GameState, actions: dict[int, ActionCmd]) -> None:
        alive_players = state.alive_players()
        if not alive_players:
            return

        board = state.board
        bomb_coords: set[tuple[int, int]] = {(b.x, b.y) for b in state.bombs}

        desired: dict[int, tuple[int, int]] = {}
        staying: dict[int, bool] = {}

        for p in alive_players:
            cmd = actions.get(p.id)
            move = cmd.move if cmd is not None else "S"
            if move == "S":
                desired[p.id] = (p.x, p.y)
                staying[p.id] = True
                continue

            dx, dy = MOVE_DELTAS[move]
            tx, ty = p.x + dx, p.y + dy
            if (
                board.in_bounds(tx, ty)
                and board.get_tile(tx, ty) == TILE_FLOOR
                and (tx, ty) not in bomb_coords
            ):
                desired[p.id] = (tx, ty)
                staying[p.id] = False
            else:
                desired[p.id] = (p.x, p.y)
                staying[p.id] = True

        # Multi-party target conflict among moving players
        target_counts: Counter[tuple[int, int]] = Counter(
            desired[p.id] for p in alive_players if not staying[p.id]
        )
        for p in alive_players:
            if not staying[p.id] and target_counts[desired[p.id]] >= 2:
                staying[p.id] = True

        # Blocking chain propagation until fixed point
        changed = True
        while changed:
            changed = False
            occupied_by_staying = {(p.x, p.y) for p in alive_players if staying[p.id]}
            for p in alive_players:
                if not staying[p.id] and desired[p.id] in occupied_by_staying:
                    staying[p.id] = True
                    changed = True

        # Apply simultaneous moves
        for p in alive_players:
            if not staying[p.id]:
                p.x, p.y = desired[p.id]


class ExplosionPhase(IPhaseProcessor):
    """Phase 4: Detonate due/flame-touched bombs with BFS chain reactions on start snapshot."""

    def execute(self, state: GameState, actions: dict[int, ActionCmd]) -> None:
        turn = state.turn
        board = state.board
        grid_snap = board.snapshot_grid()
        bombs_by_pos: dict[tuple[int, int], list[int]] = defaultdict(list)
        for idx, b in enumerate(state.bombs):
            bombs_by_pos[(b.x, b.y)].append(idx)

        active_flame_coords: set[tuple[int, int]] = {
            (f.x, f.y) for f in state.flames if f.last_lethal_turn >= turn
        }

        exploded: set[int] = set()
        queue: deque[int] = deque()

        for idx, b in enumerate(state.bombs):
            if b.explode_at <= turn or (b.x, b.y) in active_flame_coords:
                exploded.add(idx)
                queue.append(idx)

        destroyed_crates: set[tuple[int, int]] = set()
        emitted_flames: list[FlameRecord] = []
        last_lethal = turn + state.params.flame_duration - 1  # turn + 1

        while queue:
            idx = queue.popleft()
            bomb = state.bombs[idx]

            emitted_flames.append(
                FlameRecord(x=bomb.x, y=bomb.y, owner=bomb.owner, last_lethal_turn=last_lethal)
            )
            for same_idx in bombs_by_pos.get((bomb.x, bomb.y), ()):
                if same_idx not in exploded:
                    exploded.add(same_idx)
                    queue.append(same_idx)

            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                for step in range(1, state.params.bomb_range + 1):
                    nx = bomb.x + dx * step
                    ny = bomb.y + dy * step
                    if not board.in_bounds(nx, ny):
                        break
                    tile = grid_snap[ny][nx]
                    if tile == TILE_WALL:
                        break
                    if tile == TILE_CRATE:
                        emitted_flames.append(
                            FlameRecord(x=nx, y=ny, owner=bomb.owner, last_lethal_turn=last_lethal)
                        )
                        destroyed_crates.add((nx, ny))
                        break
                    if (nx, ny) in bombs_by_pos:
                        emitted_flames.append(
                            FlameRecord(x=nx, y=ny, owner=bomb.owner, last_lethal_turn=last_lethal)
                        )
                        for hit_idx in bombs_by_pos[(nx, ny)]:
                            if hit_idx not in exploded:
                                exploded.add(hit_idx)
                                queue.append(hit_idx)
                        break
                    emitted_flames.append(
                        FlameRecord(x=nx, y=ny, owner=bomb.owner, last_lethal_turn=last_lethal)
                    )

        state.pending_explosion = PendingExplosion(
            exploded_bomb_indices=exploded,
            destroyed_crates=destroyed_crates,
            emitted_flames=emitted_flames,
        )


class FireAndEliminationPhase(IPhaseProcessor):
    """Phase 5: Commit crater destruction & flames, eliminate players, credit KillShare, advance turn."""

    def execute(self, state: GameState, actions: dict[int, ActionCmd]) -> None:
        turn = state.turn
        pending = state.pending_explosion or PendingExplosion()
        state.pending_explosion = None

        if pending.exploded_bomb_indices:
            state.bombs = [b for idx, b in enumerate(state.bombs) if idx not in pending.exploded_bomb_indices]

        for cx, cy in pending.destroyed_crates:
            state.board.set_tile(cx, cy, TILE_FLOOR)

        # Merge existing and emitted flames, deduplicated by (x, y, owner)
        merged: dict[tuple[int, int, int], FlameRecord] = {}
        for f in state.flames:
            key = (f.x, f.y, f.owner)
            existing = merged.get(key)
            if existing is None or f.last_lethal_turn > existing.last_lethal_turn:
                merged[key] = f
        for f in pending.emitted_flames:
            key = (f.x, f.y, f.owner)
            existing = merged.get(key)
            if existing is None or f.last_lethal_turn > existing.last_lethal_turn:
                merged[key] = f
        state.flames = list(merged.values())

        # Group currently active flames by cell
        active_by_cell: dict[tuple[int, int], list[FlameRecord]] = defaultdict(list)
        for f in state.flames:
            if f.last_lethal_turn >= turn:
                active_by_cell[(f.x, f.y)].append(f)

        for p in state.players:
            if not p.alive:
                continue
            cell_flames = active_by_cell.get((p.x, p.y))
            if not cell_flames:
                continue

            p.alive = False
            p.death_turn = turn
            p.death_cause = "flame"

            killers = {f.owner for f in cell_flames if f.owner != p.id}
            if killers:
                share = 1.0 / len(killers)
                for killer_id in killers:
                    state.get_player(killer_id).kill_share += share

        for p in state.players:
            p.score = round(0.5 * p.kill_share, 4)

        state.turn += 1

        alive_count = sum(1 for p in state.players if p.alive)
        if alive_count <= 1 or state.turn >= state.params.max_turns:
            apply_final_scores(state)
