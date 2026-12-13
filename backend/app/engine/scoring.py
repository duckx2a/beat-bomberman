from __future__ import annotations

from .models import GameState, PlayerRanking, PlayerState


def _survival_key(player: PlayerState, max_turns: int) -> tuple[int, int]:
    """Higher tuple means longer survival."""
    if player.alive:
        return (1, max_turns + 1)
    return (0, player.death_turn if player.death_turn is not None else -1)


def calculate_rankings_and_scores(state: GameState) -> list[PlayerRanking]:
    """Compute final rankings, SurvivalScore, KillShare, and TotalScore (Section 3.5)."""
    n = len(state.players)
    keys = {p.id: _survival_key(p, state.params.max_turns) for p in state.players}

    rankings: list[PlayerRanking] = []
    for p in state.players:
        my_key = keys[p.id]
        r = 1 + sum(1 for other in state.players if keys[other.id] > my_key)
        m = sum(1 for other in state.players if keys[other.id] == my_key)
        survival_score = float(n - r) - (m - 1) / 2.0
        total_score = survival_score + 0.5 * p.kill_share
        rankings.append(
            PlayerRanking(
                rank=r,
                player_id=p.id,
                name=p.name or f"Player {p.id}",
                is_bot=p.is_bot,
                alive=p.alive,
                death_turn=p.death_turn,
                death_cause=p.death_cause,
                survival_score=survival_score,
                kill_share=p.kill_share,
                total_score=total_score,
                bot_difficulty=p.bot_difficulty,
            )
        )

    # sorting by (survival rank, total score descending, player_id)
    rankings.sort(key=lambda item: (item.rank, -item.total_score, item.player_id))
    return rankings


def apply_final_scores(state: GameState) -> list[PlayerRanking]:
    """Compute final rankings and write TotalScore back to each PlayerState."""
    rankings = calculate_rankings_and_scores(state)
    by_id = {item.player_id: item for item in rankings}
    for p in state.players:
        p.score = round(by_id[p.id].total_score, 4)
    return rankings
