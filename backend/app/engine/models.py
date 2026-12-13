from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    # Avoid circular import issues by only importing Board for type checking
    from .board import Board


class Tile(StrEnum):
    """Arena terrain tile types matching spec Section 3.1 symbols."""

    WALL = "#"
    CRATE = "+"
    FLOOR = "."

    @property
    def is_walkable(self) -> bool:
        """Return True iff players can enter this terrain tile."""
        return self is Tile.FLOOR

    @property
    def is_destructible(self) -> bool:
        """Return True iff explosions can destroy this terrain tile."""
        return self is Tile.CRATE

    @property
    def blocks_blast(self) -> bool:
        """Return True iff explosion rays stop upon reaching this tile."""
        return self is not Tile.FLOOR


BOMB_CAPACITY = 2
BOMB_RANGE = 3
BOMB_FUSE = 4
FLAME_DURATION = 2  # Lethal on explosion turn t and t + 1


class ShrinkPace(StrEnum):
    """Configurable shrink-ring pacing presets."""

    FAST = "fast"
    STANDARD = "standard"
    ARENA = "arena"


VALID_SHRINK_PACES: tuple[str, ...] = tuple(p.value for p in ShrinkPace)


def normalize_shrink_pace(value: Optional[str | ShrinkPace]) -> ShrinkPace:
    """Validate and normalize a shrink pace preset (defaults to FAST when None)."""
    if value is None:
        return ShrinkPace.FAST
    if isinstance(value, ShrinkPace):
        return value
    cleaned = str(value).strip().lower()
    try:
        return ShrinkPace(cleaned)
    except ValueError as exc:
        raise ValueError(
            f"Invalid shrink_pace {value!r}; expected one of {', '.join(VALID_SHRINK_PACES)}"
        ) from exc


class Move(StrEnum):
    """Player movement directions matching spec Section 3.1."""

    UP = "U"
    DOWN = "D"
    LEFT = "L"
    RIGHT = "R"
    STAY = "S"

    @property
    def delta(self) -> tuple[int, int]:
        """Return (dx, dy) grid displacement for this move."""
        return _MOVE_DELTAS[self]

    @classmethod
    def cardinals(cls):
        """Return the four directional moves (excluding STAY)."""
        return (cls.UP, cls.DOWN, cls.LEFT, cls.RIGHT)


_MOVE_DELTAS: dict[Move, tuple[int, int]] = {
    Move.UP: (0, -1),
    Move.DOWN: (0, 1),
    Move.LEFT: (-1, 0),
    Move.RIGHT: (1, 0),
    Move.STAY: (0, 0),
}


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
    def for_player_count(
        cls,
        p: int,
        shrink_pace: str | ShrinkPace = ShrinkPace.ARENA,
    ) -> MapParams:
        """Compute board size and turn parameters according to Section 3.2 and shrink pace."""
        if p < 2:
            raise ValueError(f"player_count must be >= 2, got {p}")
        if p == 2:
            board_size, max_turns, first_shrink_turn, shrink_interval = 13, 300, 150, 20
        elif p == 4:
            board_size, max_turns, first_shrink_turn, shrink_interval = 17, 450, 250, 25
        else:
            board_size = 2 * math.ceil(math.sqrt(14 * p)) + 1
            first_shrink_turn = 150 + 25 * (p - 2)
            shrink_interval = 20 if p == 3 else 25
            max_turns = first_shrink_turn + shrink_interval * (board_size // 2) + 25

        pace = normalize_shrink_pace(shrink_pace)
        if pace is ShrinkPace.FAST:
            first_shrink_turn = max(35, round(first_shrink_turn * 0.30))
            shrink_interval = max(8, round(shrink_interval * 0.50))
            max_turns = first_shrink_turn + shrink_interval * (board_size // 2) + 25
        elif pace is ShrinkPace.STANDARD:
            first_shrink_turn = max(60, round(first_shrink_turn * 0.55))
            shrink_interval = max(12, round(shrink_interval * 0.70))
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
    """Player action command for a single turn (always syntactically valid)."""

    move: Move = Move.STAY
    bomb: int = 0
    turn: Optional[int] = None
    disconnected: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.move, Move):
            object.__setattr__(self, "move", Move(self.move))
        if isinstance(self.bomb, bool) or self.bomb not in (0, 1):
            raise ValueError(f"bomb must be 0 or 1, got {self.bomb!r}")


@dataclass
class PlayerState:
    """Mutable per-player state tracked by the authoritative GameEngine."""

    id: int
    x: int
    y: int
    name: str = ""
    is_bot: bool = False
    bot_difficulty: Optional[str] = None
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

    params: MapParams
    bpm: int
    cutoff_ms: int
    permanent_walls_grid: tuple[str, ...] = ()

    def to_packet(self, player_id: int) -> dict:
        """Serialize the INIT packet matching spec Section 4.2."""
        p = self.params
        return {
            "type": "INIT",
            "player_id": player_id,
            "bpm": self.bpm,
            "cutoff_ms": self.cutoff_ms,
            "board_size": p.board_size,
            "max_turns": p.max_turns,
            "bomb_fuse": p.bomb_fuse,
            "bomb_range": p.bomb_range,
            "bomb_capacity": p.bomb_capacity,
            "first_shrink_turn": p.first_shrink_turn,
            "shrink_interval": p.shrink_interval,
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
    bot_difficulty: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "rank": self.rank,
            "player_id": self.player_id,
            "name": self.name,
            "is_bot": self.is_bot,
            "bot_difficulty": self.bot_difficulty,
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

    def alive_players(self) -> Iterator[PlayerState]:
        """Yield all currently alive players lazily."""
        for p in self.players:
            if p.alive:
                yield p

    def is_game_over(self) -> bool:
        """Return True when <= 1 player remains alive or turn reaches max_turns."""
        return sum(1 for _ in self.alive_players()) <= 1 or self.turn >= self.params.max_turns
