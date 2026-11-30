import React, { useState } from "react";
import { RoomStatePacket } from "../types/protocol";

interface RoomWaitingViewProps {
  roomState: RoomStatePacket;
  mySlotId: string | null;
  error: string | null;
  onToggleReady: (ready: boolean) => void;
  onAddBot: () => void;
  onRemoveBot: (slotId: string) => void;
  onUpdateConfig: (bpm: number, cutoffMs: number) => void;
  onStartGame: () => void;
  onLeaveRoom: () => void;
}

const QUICK_BPMS = [50, 70, 100] as const;

export const RoomWaitingView: React.FC<RoomWaitingViewProps> = ({
  roomState,
  mySlotId,
  error,
  onToggleReady,
  onAddBot,
  onRemoveBot,
  onUpdateConfig,
  onStartGame,
  onLeaveRoom,
}) => {
  const [customBpm, setCustomBpm] = useState("");
  const me = roomState.participants.find((p) => p.slot_id === mySlotId);
  const allHumansReady = roomState.participants
    .filter((p) => !p.is_bot)
    .every((p) => p.ready);
  const canStart = roomState.participants.length >= 2 && allHumansReady;
  const isFull = roomState.participants.length >= roomState.max_players;

  const handleApplyCustom = (e: React.FormEvent) => {
    e.preventDefault();
    const val = Number(customBpm);
    if (!Number.isFinite(val) || customBpm.trim() === "") return;
    const clamped = Math.max(30, Math.min(240, Math.round(val)));
    onUpdateConfig(clamped, roomState.cutoff_ms);
    setCustomBpm("");
  };

  return (
    <div className="waiting-container card">
      <div className="card-header">
        <div>
          <h2>
            {roomState.name} <span className="room-code">#{roomState.room_id}</span>
          </h2>
          <p className="room-meta">
            {roomState.bpm} BPM ({Math.round(60000 / roomState.bpm)} ms/beat) · Cutoff{" "}
            {roomState.cutoff_ms} ms · Capacity {roomState.participants.length}/{roomState.max_players}
          </p>
        </div>
        <button type="button" className="btn btn-ghost" onClick={onLeaveRoom}>
          Leave Room
        </button>
      </div>

      {error && <div className="alert-error">{error}</div>}

      <div className="room-tempo-bar">
        <span className="hud-label">節奏切換：</span>
        <div className="tempo-quick-btns">
          {QUICK_BPMS.map((bpm) => (
            <button
              key={bpm}
              type="button"
              className={`btn btn-sm ${roomState.bpm === bpm ? "btn-primary" : "btn-secondary"}`}
              onClick={() => onUpdateConfig(bpm, bpm >= 100 ? 150 : 120)}
            >
              {bpm} BPM
            </button>
          ))}
        </div>
        <form className="custom-bpm-inline" onSubmit={handleApplyCustom}>
          <input
            type="number"
            min={30}
            max={240}
            value={customBpm}
            onChange={(e) => setCustomBpm(e.target.value)}
            placeholder="自訂 BPM (30~240)"
          />
          <button type="submit" className="btn btn-secondary btn-sm" disabled={!customBpm.trim()}>
            套用
          </button>
        </form>
      </div>

      <div className="participants-grid">
        {roomState.participants.map((p, idx) => (
          <div key={p.slot_id} className={`participant-card ${p.slot_id === mySlotId ? "is-me" : ""}`}>
            <div className="participant-info">
              <span className="slot-index">#{idx + 1}</span>
              <div>
                <div className="participant-name">
                  {p.name} {p.slot_id === mySlotId && <span className="tag-you">YOU</span>}
                </div>
                <div className="participant-kind">{p.is_bot ? "AI Bot" : "Human Player"}</div>
              </div>
            </div>

            <div className="participant-actions">
              <span className={`ready-pill ${p.ready ? "ready" : "not-ready"}`}>
                {p.ready ? "READY" : "WAITING"}
              </span>
              {p.is_bot && (
                <button
                  type="button"
                  className="btn-icon-remove"
                  title="Remove Bot"
                  onClick={() => onRemoveBot(p.slot_id)}
                >
                  ✕
                </button>
              )}
            </div>
          </div>
        ))}
      </div>

      <div className="waiting-controls">
        <div className="waiting-left-actions">
          <button type="button" className="btn btn-secondary" onClick={onAddBot} disabled={isFull}>
            + Add AI Bot
          </button>
          {me && (
            <button
              type="button"
              className={`btn ${me.ready ? "btn-ghost" : "btn-emerald"}`}
              onClick={() => onToggleReady(!me.ready)}
            >
              {me.ready ? "Cancel Ready" : "Ready Up"}
            </button>
          )}
        </div>

        <button
          type="button"
          className="btn btn-primary"
          disabled={!canStart}
          onClick={onStartGame}
        >
          Start Match ({roomState.participants.length} Players)
        </button>
      </div>
    </div>
  );
};
