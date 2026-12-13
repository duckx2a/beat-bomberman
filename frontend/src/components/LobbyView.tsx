import React, { useState } from "react";
import { CreateRoomPayload } from "../services/WebSocketClient";
import { MapPreset, RoomSummary, ShrinkPace } from "../types/protocol";

interface LobbyViewProps {
  playerName: string;
  onPlayerNameChange: (name: string) => void;
  rooms: RoomSummary[];
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
  onCreateAndJoin: (payload: CreateRoomPayload) => void;
  onJoinRoom: (roomId: string) => void;
}

const BPM_PRESETS: Array<{ bpm: 50 | 70 | 100; label: string; desc: string; cutoff: number }> = [
  { bpm: 50, label: "50 BPM", desc: "慢速策略", cutoff: 120 },
  { bpm: 70, label: "70 BPM", desc: "標準推薦", cutoff: 120 },
  { bpm: 100, label: "100 BPM", desc: "高速街機", cutoff: 150 },
];

const MAP_PRESETS: Array<{ id: MapPreset; label: string; desc: string }> = [
  { id: "classic", label: "Classic", desc: "經典柱陣" },
  { id: "labyrinth", label: "Labyrinth", desc: "迷宮死巷" },
  { id: "fortress", label: "Fortress", desc: "堡壘窄口" },
];

const SHRINK_PACES: Array<{ id: ShrinkPace; label: string; desc: string }> = [
  { id: "fast", label: "Fast", desc: "快節奏 (T45起)" },
  { id: "standard", label: "Standard", desc: "中速 (T82起)" },
  { id: "arena", label: "Endurance", desc: "持久戰 (T150起)" },
];

const SHRINK_PACE_BADGE: Record<ShrinkPace, string> = {
  fast: "FAST",
  standard: "STANDARD",
  arena: "ENDURANCE",
};

export const LobbyView: React.FC<LobbyViewProps> = ({
  playerName,
  onPlayerNameChange,
  rooms,
  loading,
  error,
  onRefresh,
  onCreateAndJoin,
  onJoinRoom,
}) => {
  const [roomName, setRoomName] = useState("Neon Beat Arena");
  const [presetBpm, setPresetBpm] = useState<50 | 70 | 100>(70);
  const [customBpmInput, setCustomBpmInput] = useState("");
  const [cutoffMs, setCutoffMs] = useState(120);
  const [cutoffTouched, setCutoffTouched] = useState(false);
  const [maxPlayers, setMaxPlayers] = useState(4);
  const [mapPreset, setMapPreset] = useState<MapPreset>("labyrinth");
  const [shrinkPace, setShrinkPace] = useState<ShrinkPace>("fast");

  const hasCustom = customBpmInput.trim() !== "";
  const parsedCustom = Number(customBpmInput);
  const effectiveBpm =
    hasCustom && Number.isFinite(parsedCustom)
      ? Math.max(30, Math.min(240, Math.round(parsedCustom)))
      : presetBpm;

  const handleSelectPreset = (preset: (typeof BPM_PRESETS)[number]) => {
    setPresetBpm(preset.bpm);
    setCustomBpmInput("");
    if (!cutoffTouched) {
      setCutoffMs(preset.cutoff);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    onCreateAndJoin({
      name: roomName.trim() || "Beat Arena",
      bpm: effectiveBpm,
      cutoff_ms: Math.max(40, Math.min(350, cutoffMs || 120)),
      max_players: maxPlayers,
      map_preset: mapPreset,
      shrink_pace: shrinkPace,
    });
  };

  return (
    <div className="lobby-grid">
      <section className="card">
        <div className="card-header">
          <h2>Create Arena Room</h2>
          <span className="badge">Rhythm Sync</span>
        </div>

        <form onSubmit={handleSubmit} className="form-stack">
          <label className="field">
            <span>Your Callsign</span>
            <input
              type="text"
              maxLength={24}
              value={playerName}
              onChange={(e) => onPlayerNameChange(e.target.value)}
              placeholder="Player name"
              required
            />
          </label>

          <label className="field">
            <span>Room Name</span>
            <input
              type="text"
              maxLength={32}
              value={roomName}
              onChange={(e) => setRoomName(e.target.value)}
              placeholder="Room name"
              required
            />
          </label>

          <div className="field">
            <span>節奏檔位（Tempo Preset）</span>
            <div className="preset-group">
              {BPM_PRESETS.map((p) => {
                const active = !hasCustom && presetBpm === p.bpm;
                return (
                  <button
                    key={p.bpm}
                    type="button"
                    className={`preset-btn ${active ? "active" : ""}`}
                    onClick={() => handleSelectPreset(p)}
                  >
                    <strong>{p.label}</strong>
                    <span>{p.desc}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="form-row-3">
            <label className="field">
              <span>自訂 BPM（選填）</span>
              <input
                type="number"
                min={30}
                max={240}
                value={customBpmInput}
                onChange={(e) => setCustomBpmInput(e.target.value)}
                placeholder="30 ~ 240"
              />
            </label>

            <label className="field">
              <span>Cutoff (ms)</span>
              <input
                type="number"
                min={40}
                max={350}
                value={cutoffMs}
                onChange={(e) => {
                  setCutoffTouched(true);
                  setCutoffMs(Number(e.target.value) || 120);
                }}
              />
            </label>

            <label className="field">
              <span>Max Players</span>
              <select value={maxPlayers} onChange={(e) => setMaxPlayers(Number(e.target.value))}>
                {[2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => (
                  <option key={n} value={n}>
                    {n} Players
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="field">
            <span>地圖類型（Map Type）</span>
            <div className="preset-group">
              {MAP_PRESETS.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  className={`preset-btn ${mapPreset === m.id ? "active" : ""}`}
                  onClick={() => setMapPreset(m.id)}
                >
                  <strong>{m.label}</strong>
                  <span>{m.desc}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="field">
            <span>縮圈速度（Shrink Pace）</span>
            <div className="preset-group">
              {SHRINK_PACES.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  className={`preset-btn ${shrinkPace === s.id ? "active" : ""}`}
                  onClick={() => setShrinkPace(s.id)}
                >
                  <strong>{s.label}</strong>
                  <span>{s.desc}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="tempo-summary">
            目前生效：<strong>{effectiveBpm} BPM</strong>（每拍{" "}
            {Math.round(60000 / effectiveBpm)} ms，可輸入窗口{" "}
            {Math.max(40, Math.round(60000 / effectiveBpm) - cutoffMs)} ms）
          </div>

          <button type="submit" className="btn btn-primary">
            Create &amp; Enter Room
          </button>
        </form>
      </section>

      <section className="card">
        <div className="card-header">
          <h2>Active Rooms</h2>
          <button type="button" className="btn btn-ghost" onClick={onRefresh} disabled={loading}>
            {loading ? "Refreshing..." : "Refresh"}
          </button>
        </div>

        {error && <div className="alert-error">{error}</div>}

        {rooms.length === 0 ? (
          <div className="empty-state">
            No active rooms yet. Create one on the left and add Bots or invite friends!
          </div>
        ) : (
          <ul className="room-list">
            {rooms.map((room) => {
              const joinable = room.phase === "waiting" && room.player_count < room.max_players;
              return (
                <li key={room.room_id} className="room-item">
                  <div>
                    <div className="room-title">
                      {room.name} <span className="room-code">#{room.room_id}</span>
                    </div>
                    <div className="room-meta">
                      {room.player_count}/{room.max_players} players · {room.bpm} BPM ·{" "}
                      {(room.map_preset ?? "classic").toUpperCase()} · Shrink{" "}
                      {SHRINK_PACE_BADGE[room.shrink_pace ?? "fast"]} ·{" "}
                      <strong className={`phase-${room.phase}`}>{room.phase}</strong>
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    disabled={!joinable}
                    onClick={() => onJoinRoom(room.room_id)}
                  >
                    {joinable ? "Join" : room.phase !== "waiting" ? "In Match" : "Full"}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
};
