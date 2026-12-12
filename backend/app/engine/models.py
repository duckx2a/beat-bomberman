from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    # Avoid circular import issues by only importing Board for type checking
    from .board import Board

TILE_WALL = "#"
TILE_CRATE = "+"
TILE_FLOOR = "."

BOMB_CAPACITY = 2
BOMB_RANGE = 3
BOMB_FUSE = 4
FLAME_DURATION = 2  # Lethal on explosion turn t and t + 1

MOVE_DELTAS: dict[str, tuple[int, int]] = {
    "U": (0, -1),
    "D": (0, 1),
    "L": (-1, 0),
    "R": (1, 0),
    "S": (0, 0),
}
VALID_MOVES: frozenset[str] = frozenset(MOVE_DELTAS.keys())


@dataclass(frozen=True)
class MapParams:
    """Deterministic arena and match rule parameters for a player count."""

    player_count: int
    board_size: int
    max_turns: int
    first_shrink_turn: int
    shrink_interval: int
    bomb_capacity: int = BOMB_CAPACITY
    bomb_range: int = BOMB_RANGE
    bomb_fuse: int = BOMB_FUSE
    flame_duration: int = FLAME_DURATION

    @classmethod
    def for_player_count(cls, p: int) -> MapParams:
        """Compute board size and turn parameters according to Section 3.2."""
        if p < 2:
            raise ValueError(f"player_count must be >= 2, got {p}")
        if p == 2:
            return cls(
                player_count=2,
                board_size=13,
                max_turns=300,
                first_shrink_turn=150,
                shrink_interval=20,
            )
        if p == 4:
            return cls(
                player_count=4,
                board_size=17,
                max_turns=450,
                first_shrink_turn=250,
                shrink_interval=25,
            )
        board_size = 2 * math.ceil(math.sqrt(14 * p)) + 1
        first_shrink_turn = 150 + 25 * (p - 2)
        shrink_interval = 20 if p == 3 else 25
        max_turns = first_shrink_turn + shrink_interval * (board_size // 2) + 25
        return cls(
            player_count=p,
            board_size=board_size,
            max_turns=max_turns,
            first_shrink_turn=first_shrink_turn,
            shrink_interval=shrink_interval,
        )


@dataclass(frozen=True)
class ActionCmd:
    """Player action command for a single turn."""

    move: str = "S"
    bomb: int = 0
    turn: Optional[int] = None
    disconnected: bool = False

    def is_syntactically_valid(self) -> bool:
        """Return True iff the command is connected and uses legal move/bomb symbols."""
        if self.disconnected:
            return False
        if self.move not in VALID_MOVES:
            return False
        if isinstance(self.bomb, bool) or self.bomb not in (0, 1):
            return False
        return True


@dataclass
class PlayerState:
    """Mutable per-player state tracked by the authoritative GameEngine."""

    id: int
    x: int
    y: int
    name: str = ""
    is_bot: bool = False
    alive: bool = True
    death_turn: Optional[int] = None
    death_cause: Optional[str] = None  # "flame" | "shrink" | "disconnect"
    kill_share: float = 0.0
    score: float = 0.0


@dataclass
class Bomb:
    """Active bomb placed on the arena grid."""

    owner: int
    x: int
    y: int
    explode_at: int


@dataclass
class FlameRecord:
    """Active flame on a cell attributed to a specific bomb owner."""

    x: int
    y: int
    owner: int
    last_lethal_turn: int


@dataclass
class PendingExplosion:
    """Transient explosion output computed in Phase 4 and applied in Phase 5."""

    exploded_bomb_indices: set[int] = field(default_factory=set)
    destroyed_crates: set[tuple[int, int]] = field(default_factory=set)
    emitted_flames: list[FlameRecord] = field(default_factory=list)


@dataclass(frozen=True)
class InitConfig:
    """Match initialization payload sent to players before beat 0."""

    bpm: int
    cutoff_ms: int
    board_size: int
    max_turns: int
    bomb_fuse: int
    bomb_range: int
    bomb_capacity: int
    first_shrink_turn: int
    shrink_interval: int
    player_count: int
    permanent_walls_grid: list[str] = field(default_factory=list)

    def to_packet(self, player_id: int) -> dict:
        """Serialize the INIT packet matching spec Section 4.2."""
        return {
            "type": "INIT",
            "player_id": player_id,
            "bpm": self.bpm,
            "cutoff_ms": self.cutoff_ms,
            "board_size": self.board_size,
            "max_turns": self.max_turns,
            "bomb_fuse": self.bomb_fuse,
            "bomb_range": self.bomb_range,
            "bomb_capacity": self.bomb_capacity,
            "first_shrink_turn": self.first_shrink_turn,
            "shrink_interval": self.shrink_interval,
        }


@dataclass(frozen=True)
class PlayerRanking:
    """Endgame ranking entry for a single player."""

    rank: int
    player_id: int
    name: str
    is_bot: bool
    alive: bool
    death_turn: Optional[int]
    death_cause: Optional[str]
    survival_score: float
    kill_share: float
    total_score: float

    def to_dict(self) -> dict:
        return {
            "rank": self.rank,
            "player_id": self.player_id,
            "name": self.name,
            "is_bot": self.is_bot,
            "alive": self.alive,
            "death_turn": self.death_turn,
            "death_cause": self.death_cause,
            "survival_score": round(self.survival_score, 4),
            "kill_share": round(self.kill_share, 4),
            "total_score": round(self.total_score, 4),
        }


@dataclass
class GameState:
    """Complete authoritative game state passed through the 5-phase pipeline."""

    board: "Board"
    params: MapParams
    players: list[PlayerState]
    bombs: list[Bomb] = field(default_factory=list)
    flames: list[FlameRecord] = field(default_factory=list)
    turn: int = 0
    pending_explosion: Optional[PendingExplosion] = None

    def get_player(self, player_id: int) -> PlayerState:
        """Return player by ID (fast index lookup when contiguous, fallback scan)."""
        if 0 <= player_id < len(self.players) and self.players[player_id].id == player_id:
            return self.players[player_id]
        for p in self.players:
            if p.id == player_id:
                return p
        raise KeyError(f"Unknown player_id: {player_id}")

    def alive_players(self) -> list[PlayerState]:
        """Return all currently alive players."""
        return [p for p in self.players if p.alive]
