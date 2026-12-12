from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter, defaultdict, deque
from itertools import chain

from .models import ActionCmd, Bomb, FlameRecord, GameState, Move, PendingExplosion, Tile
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
        # remove expired flames
        state.flames = [f for f in state.flames if f.last_lethal_turn >= turn]

        # eliminate disconnected players
        for p in state.alive_players():
            cmd = actions.get(p.id)
            if cmd is None or cmd.disconnected:
                p.alive = False
                p.death_turn = turn
                p.death_cause = "disconnect"

        # apply shrink ring if applicable
        layer = state.board.shrink_layer_at_turn(turn, state.params)
        if layer is None:
            return
        board = state.board
        for y in range(board.height):
            for x in range(board.width):
                if board.is_in_shrink_ring(x, y, layer):
                    board.set_tile(x, y, Tile.WALL)

        # eliminate players and bombs in the shrink ring
        for p in state.alive_players():
            if board.is_in_shrink_ring(p.x, p.y, layer):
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

        # {(x, y): [player_id, ...]} for all players eligible to place a bomb at (x, y)
        eligible_by_cell: dict[tuple[int, int], list[int]] = defaultdict(list)
        for p in state.alive_players():
            cmd = actions.get(p.id)
            if cmd is None or cmd.bomb != 1:
                continue
            pos = (p.x, p.y)
            if pos in bomb_coords:
                continue
            # each player can only place a bomb if they haven't reached their bomb capacity
            if owner_counts[p.id] >= state.params.bomb_capacity:
                continue
            eligible_by_cell[pos].append(p.id)

        for (x, y), pids in eligible_by_cell.items():
            # if multiple players are eligible to place a bomb at the same cell, reject all placements for fairness.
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
        alive_players = list(state.alive_players())
        if not alive_players:
            return

        board = state.board
        bomb_coords: set[tuple[int, int]] = {(b.x, b.y) for b in state.bombs}

        desired: dict[int, tuple[int, int]] = {}
        staying: dict[int, bool] = {}

        for p in alive_players:
            cmd = actions.get(p.id)
            move = cmd.move if cmd is not None else Move.STAY
            if move is Move.STAY:
                desired[p.id] = (p.x, p.y)
                staying[p.id] = True
                continue

            dx, dy = move.delta
            tx, ty = p.x + dx, p.y + dy
            if board.in_bounds(tx, ty) and board.get_tile(tx, ty).is_walkable and (tx, ty) not in bomb_coords:
                desired[p.id] = (tx, ty)
                staying[p.id] = False
            else:
                desired[p.id] = (p.x, p.y)
                staying[p.id] = True

        # multi-party target conflict among moving players
        target_counts: Counter[tuple[int, int]] = Counter(
            desired[p.id] for p in alive_players if not staying[p.id]
        )
        for p in alive_players:
            # if multiple players are trying to move to the same cell, all of them stay in place for fairness.
            if not staying[p.id] and target_counts[desired[p.id]] >= 2:
                staying[p.id] = True

        # blocking chain propagation until fixed point
        changed = True
        while changed:
            changed = False
            occupied_by_staying = {(p.x, p.y) for p in alive_players if staying[p.id]}
            for p in alive_players:
                if not staying[p.id] and desired[p.id] in occupied_by_staying:
                    staying[p.id] = True
                    changed = True

        # apply simultaneous moves
        for p in alive_players:
            if not staying[p.id]:
                p.x, p.y = desired[p.id]


class ExplosionPhase(IPhaseProcessor):
    """Phase 4: Detonate due/flame-touched bombs with BFS chain reactions on start snapshot."""

    def execute(self, state: GameState, actions: dict[int, ActionCmd]) -> None:
        turn = state.turn
        board = state.board
        # O(1) lookup of bomb index by (x, y) for chain reaction propagation
        bomb_idx_by_pos: dict[tuple[int, int], int] = {(b.x, b.y): idx for idx, b in enumerate(state.bombs)}

        active_flame_coords: set[tuple[int, int]] = {
            (f.x, f.y) for f in state.flames if f.last_lethal_turn >= turn
        }

        exploded: set[int] = set()
        queue: deque[int] = deque()

        for idx, b in enumerate(state.bombs):
            # bomb explodes if its fuse has expired or if it is touched by an active flame
            if b.explode_at <= turn or (b.x, b.y) in active_flame_coords:
                exploded.add(idx)
                queue.append(idx)

        destroyed_crates: set[tuple[int, int]] = set()
        emitted_flames: list[FlameRecord] = []
        last_lethal = turn + state.params.flame_duration - 1  # turn + 1

        # BFS chain reaction propagation of explosions, recording emitted flames and destroyed crates
        while queue:
            idx = queue.popleft()
            bomb = state.bombs[idx]

            emitted_flames.append(
                FlameRecord(x=bomb.x, y=bomb.y, owner=bomb.owner, last_lethal_turn=last_lethal)
            )

            # propagate flames in the four cardinal directions until hitting a wall, crate, or another bomb
            for move in Move.cardinals():
                dx, dy = move.delta
                for step in range(1, state.params.bomb_range + 1):
                    nx = bomb.x + dx * step
                    ny = bomb.y + dy * step
                    if not board.in_bounds(nx, ny):
                        break
                    tile = board.get_tile(nx, ny)
                    if tile is Tile.WALL:
                        break
                    emitted_flames.append(
                        FlameRecord(x=nx, y=ny, owner=bomb.owner, last_lethal_turn=last_lethal)
                    )
                    if tile.is_destructible:
                        destroyed_crates.add((nx, ny))
                        break
                    # if another bomb is in the flame path, trigger it for chain reaction
                    hit_idx = bomb_idx_by_pos.get((nx, ny))
                    if hit_idx is not None:
                        if hit_idx not in exploded:
                            exploded.add(hit_idx)
                            queue.append(hit_idx)
                        break

        state.pending_explosion = PendingExplosion(
            exploded_bomb_indices=exploded,
            destroyed_crates=destroyed_crates,
            emitted_flames=emitted_flames,
        )


class FireAndEliminationPhase(IPhaseProcessor):
    """Phase 5: Commit crate destruction & flames, eliminate players, credit KillShare, advance turn."""

    def execute(self, state: GameState, actions: dict[int, ActionCmd]) -> None:
        turn = state.turn
        pending = state.pending_explosion or PendingExplosion()
        state.pending_explosion = None

        if pending.exploded_bomb_indices:
            # remove exploded bombs from the pervious phase
            state.bombs = [b for idx, b in enumerate(state.bombs) if idx not in pending.exploded_bomb_indices]

        # apply destroyed crates to the board
        for cx, cy in pending.destroyed_crates:
            state.board.set_tile(cx, cy, Tile.FLOOR)

        # merge existing and emitted flames, deduplicated by (x, y, owner)
        # remain the last_lethal_turn of the most recent flame
        merged: dict[tuple[int, int, int], FlameRecord] = {}
        for f in chain(state.flames, pending.emitted_flames):
            key = (f.x, f.y, f.owner)
            existing = merged.get(key)
            if existing is None or f.last_lethal_turn > existing.last_lethal_turn:
                merged[key] = f
        state.flames = list(merged.values())

        # group currently active flames by cell
        active_by_cell: dict[tuple[int, int], list[FlameRecord]] = defaultdict(list)
        for f in state.flames:
            if f.last_lethal_turn >= turn:
                active_by_cell[(f.x, f.y)].append(f)
        # eliminate players in active flames and credit kill share to flame owners
        for p in state.alive_players():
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

        # update scores
        for p in state.players:
            p.score = round(0.5 * p.kill_share, 4)

        state.turn += 1

        # if the game is over after this turn, apply final scores
        if state.is_game_over():
            apply_final_scores(state)
