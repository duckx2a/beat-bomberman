import React, { useState } from "react";
import { BotDifficulty, MapPreset, RoomStatePacket, ShrinkPace } from "../types/protocol";

interface RoomWaitingViewProps {
  roomState: RoomStatePacket;
  mySlotId: string | null;
  error: string | null;
  onToggleReady: (ready: boolean) => void;
  onAddBot: (difficulty: BotDifficulty) => void;
  onSetBotDifficulty: (slotId: string, difficulty: BotDifficulty) => void;
  onRemoveBot: (slotId: string) => void;
  onUpdateConfig: (patch: {
    bpm?: number;
    cutoff_ms?: number;
    map_preset?: MapPreset;
    shrink_pace?: ShrinkPace;
  }) => void;
  onStartGame: () => void;
  onLeaveRoom: () => void;
}

const QUICK_BPMS = [50, 70, 100] as const;

const MAP_PRESET_OPTIONS: ReadonlyArray<{ value: MapPreset; label: string }> = [
  { value: "classic", label: "Classic · 經典" },
  { value: "labyrinth", label: "Labyrinth · 迷宮死巷" },
  { value: "fortress", label: "Fortress · 堡壘窄口" },
];

const SHRINK_PACE_OPTIONS: ReadonlyArray<{ value: ShrinkPace; label: string }> = [
  { value: "fast", label: "Fast · 快縮圈" },
  { value: "standard", label: "Standard · 中速" },
  { value: "arena", label: "Endurance · 持久戰" },
];

const SHRINK_PACE_BADGE: Record<ShrinkPace, string> = {
  fast: "FAST",
  standard: "STANDARD",
  arena: "ENDURANCE",
};

const DIFFICULTY_OPTIONS: ReadonlyArray<{
  value: BotDifficulty;
  label: string;
  hint: string;
}> = [
  { value: "easy", label: "Easy · 新手", hint: "短視野＋反應延遲，適合休閒練習" },
  { value: "normal", label: "Normal · 標準", hint: "平衡戰術，推薦與真人對戰" },
  { value: "hard", label: "Hard · 困難", hint: "多回合威脅推演與隧道防禦" },
  { value: "master", label: "Master · 大師", hint: "完整碰撞博弈＋64格殘局求解" },
];

export const RoomWaitingView: React.FC<RoomWaitingViewProps> = ({
  roomState,
  mySlotId,
  error,
  onToggleReady,
  onAddBot,
  onSetBotDifficulty,
  onRemoveBot,
  onUpdateConfig,
  onStartGame,
  onLeaveRoom,
}) => {
  const [customBpm, setCustomBpm] = useState("");
  const [newBotDifficulty, setNewBotDifficulty] = useState<BotDifficulty>("normal");
  const me = roomState.participants.find((p) => p.slot_id === mySlotId);
  const allHumansReady = roomState.participants
    .filter((p) => !p.is_bot)
    .every((p) => p.ready);
  const canStart = roomState.participants.length >= 2 && allHumansReady;
  const isFull = roomState.participants.length >= roomState.max_players;
  const selectedHint =
    DIFFICULTY_OPTIONS.find((d) => d.value === newBotDifficulty)?.hint ?? "";

  const handleApplyCustom = (e: React.FormEvent) => {
    e.preventDefault();
    const val = Number(customBpm);
    if (!Number.isFinite(val) || customBpm.trim() === "") return;
    const clamped = Math.max(30, Math.min(240, Math.round(val)));
    onUpdateConfig({ bpm: clamped, cutoff_ms: roomState.cutoff_ms });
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
            {roomState.cutoff_ms} ms · Map {(roomState.map_preset ?? "classic").toUpperCase()} ·
            Shrink {SHRINK_PACE_BADGE[roomState.shrink_pace ?? "fast"]} · Capacity{" "}
            {roomState.participants.length}/{roomState.max_players}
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
              onClick={() => onUpdateConfig({ bpm, cutoff_ms: bpm >= 100 ? 150 : 120 })}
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

      <div className="room-tempo-bar">
        <span className="hud-label">地圖類型：</span>
        <div className="tempo-quick-btns">
          {MAP_PRESET_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              className={`btn btn-sm ${(roomState.map_preset ?? "classic") === opt.value ? "btn-primary" : "btn-secondary"}`}
              onClick={() => onUpdateConfig({ map_preset: opt.value })}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>

      <div className="room-tempo-bar">
        <span className="hud-label">縮圈節奏：</span>
        <div className="tempo-quick-btns">
          {SHRINK_PACE_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              className={`btn btn-sm ${(roomState.shrink_pace ?? "fast") === opt.value ? "btn-primary" : "btn-secondary"}`}
              onClick={() => onUpdateConfig({ shrink_pace: opt.value })}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>

      <div className="participants-grid">
        {roomState.participants.map((p, idx) => {
          const diff: BotDifficulty = p.bot_difficulty ?? "normal";
          return (
            <div key={p.slot_id} className={`participant-card ${p.slot_id === mySlotId ? "is-me" : ""}`}>
              <div className="participant-info">
                <span className="slot-index">#{idx + 1}</span>
                <div>
                  <div className="participant-name">
                    {p.name} {p.slot_id === mySlotId && <span className="tag-you">YOU</span>}
                  </div>
                  <div className="participant-kind">
                    {p.is_bot ? "C++ AI Bot" : "Human Player"}
                  </div>
                </div>
              </div>

              <div className="participant-actions">
                {p.is_bot ? (
                  <select
                    aria-label={`${p.name} difficulty`}
                    className={`bot-difficulty-select diff-${diff}`}
                    value={diff}
                    onChange={(e) =>
                      onSetBotDifficulty(p.slot_id, e.target.value as BotDifficulty)
                    }
                  >
                    {DIFFICULTY_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                ) : (
                  <span className={`ready-pill ${p.ready ? "ready" : "not-ready"}`}>
                    {p.ready ? "READY" : "WAITING"}
                  </span>
                )}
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
          );
        })}
      </div>

      <div className="waiting-controls">
        <div className="waiting-left-actions">
          <div className="add-bot-group">
            <select
              aria-label="New bot difficulty"
              className={`bot-difficulty-select diff-${newBotDifficulty}`}
              value={newBotDifficulty}
              onChange={(e) => setNewBotDifficulty(e.target.value as BotDifficulty)}
              title={selectedHint}
            >
              {DIFFICULTY_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => onAddBot(newBotDifficulty)}
              disabled={isFull}
            >
              + Add AI Bot
            </button>
          </div>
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
      <p className="bot-difficulty-hint">{selectedHint}</p>
    </div>
  );
};
