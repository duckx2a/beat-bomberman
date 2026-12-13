import React from "react";
import { GameOverPacket } from "../types/protocol";

interface ScoreboardModalProps {
  gameOver: GameOverPacket;
  myPlayerId: number | null;
  onReturnToLobby: () => void;
  onExitRoom: () => void;
}

export const ScoreboardModal: React.FC<ScoreboardModalProps> = ({
  gameOver,
  myPlayerId,
  onReturnToLobby,
  onExitRoom,
}) => {
  return (
    <div className="modal-backdrop">
      <div className="modal-card card">
        <div className="card-header">
          <div>
            <h2>Match Complete — Final Standings</h2>
            <p className="room-meta">Ended at Turn {gameOver.turn}</p>
          </div>
          <span className="badge">Total = Survival + 0.5 × KillShare</span>
        </div>

        <table className="scoreboard-table">
          <thead>
            <tr>
              <th>Rank</th>
              <th>Player</th>
              <th>Status</th>
              <th>Survival</th>
              <th>KillShare</th>
              <th>Total</th>
            </tr>
          </thead>
          <tbody>
            {gameOver.rankings.map((row) => (
              <tr key={row.player_id} className={row.player_id === myPlayerId ? "row-me" : ""}>
                <td>#{row.rank}</td>
                <td>
                  {row.name}
                  {row.is_bot && (
                    <span className={`diff-badge diff-${row.bot_difficulty ?? "normal"}`}>
                      {(row.bot_difficulty ?? "bot").toUpperCase()}
                    </span>
                  )}
                  {row.player_id === myPlayerId ? " ★" : ""}
                </td>
                <td>
                  {row.alive ? (
                    <span className="status-alive">Survived</span>
                  ) : (
                    <span className="status-dead">
                      Eliminated T{row.death_turn} ({row.death_cause})
                    </span>
                  )}
                </td>
                <td>{row.survival_score.toFixed(2)}</td>
                <td>{row.kill_share.toFixed(2)}</td>
                <td className="score-total">{row.total_score.toFixed(2)}</td>
              </tr>
            ))}
          </tbody>
        </table>

        <div className="waiting-controls">
          <button type="button" className="btn btn-ghost" onClick={onExitRoom}>
            Back to Main Lobby
          </button>
          <button type="button" className="btn btn-primary" onClick={onReturnToLobby}>
            Play Again (Room Lobby)
          </button>
        </div>
      </div>
    </div>
  );
};
