import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArenaCanvas } from "./canvas/ArenaCanvas";
import { BeatBar } from "./components/BeatBar";
import { LobbyView } from "./components/LobbyView";
import { RoomWaitingView } from "./components/RoomWaitingView";
import { ScoreboardModal } from "./components/ScoreboardModal";
import { BeatClock } from "./services/BeatClock";
import {
  OPPOSITE_DIR,
  canAcceptMoveClick,
  resolveBufferedMoveInput,
  resolveMoveInput,
} from "./services/inputLogic";
import { createRoom, CreateRoomPayload, fetchRooms, GameWebSocketClient } from "./services/WebSocketClient";
import {
  BeatStatePacket,
  DangerActionInfo,
  GameOverPacket,
  InitPacket,
  MoveDir,
  NextBeatBuffer,
  QueuedIntent,
  RoomStatePacket,
  RoomSummary,
  ServerPacket,
} from "./types/protocol";

const INITIAL_INTENT: QueuedIntent = { move: "S", bomb: 0, locked: false };
const EMPTY_BUFFER: NextBeatBuffer = { move: null, bomb: 0 };
const SAFE_DANGER: DangerActionInfo = { level: "safe", rem: null, in_active_flame: false };

function keyToMoveDir(e: KeyboardEvent): MoveDir | "STAY" | "BOMB" | null {
  const key = e.key.toLowerCase();
  if (key === "w" || e.key === "ArrowUp") return "U";
  if (key === "s" || e.key === "ArrowDown") return "D";
  if (key === "a" || e.key === "ArrowLeft") return "L";
  if (key === "d" || e.key === "ArrowRight") return "R";
  if (key === "q" || key === ".") return "STAY";
  if (e.code === "Space" || e.key === "Enter") return "BOMB";
  return null;
}

export const App: React.FC = () => {
  const [playerName, setPlayerName] = useState("Player");
  const [rooms, setRooms] = useState<RoomSummary[]>([]);
  const [loadingRooms, setLoadingRooms] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [mySlotId, setMySlotId] = useState<string | null>(null);
  const [roomState, setRoomState] = useState<RoomStatePacket | null>(null);
  const [initConfig, setInitConfig] = useState<InitPacket | null>(null);
  const [beatState, setBeatState] = useState<BeatStatePacket | null>(null);
  const [countdown, setCountdown] = useState<number | null>(null);
  const [gameOver, setGameOver] = useState<GameOverPacket | null>(null);
  const [queuedIntent, setQueuedIntent] = useState<QueuedIntent>(INITIAL_INTENT);
  const [nextBuffer, setNextBuffer] = useState<NextBeatBuffer>(EMPTY_BUFFER);
  const [muted, setMuted] = useState(false);
  const [subdivisionEnabled, setSubdivisionEnabled] = useState(true);

  const beatClock = useMemo(() => new BeatClock(), []);
  const wsClientRef = useRef<GameWebSocketClient | null>(null);

  const initConfigRef = useRef<InitPacket | null>(null);
  const beatStateRef = useRef<BeatStatePacket | null>(null);
  const countdownRef = useRef<number | null>(null);
  const intentRef = useRef<QueuedIntent>(INITIAL_INTENT);
  const nextBufferRef = useRef<NextBeatBuffer>(EMPTY_BUFFER);
  const heldDirsRef = useRef<MoveDir[]>([]);
  const fightTimerRef = useRef<number | null>(null);
  const prevBombKeysRef = useRef<Set<string>>(new Set());

  initConfigRef.current = initConfig;
  beatStateRef.current = beatState;
  countdownRef.current = countdown;

  const updateIntent = useCallback((next: QueuedIntent) => {
    intentRef.current = next;
    setQueuedIntent(next);
  }, []);

  const updateNextBuffer = useCallback((next: NextBeatBuffer) => {
    nextBufferRef.current = next;
    setNextBuffer(next);
  }, []);

  const clearFightTimer = useCallback(() => {
    if (fightTimerRef.current !== null) {
      window.clearTimeout(fightTimerRef.current);
      fightTimerRef.current = null;
    }
  }, []);

  const refreshRooms = useCallback(async () => {
    setLoadingRooms(true);
    try {
      const list = await fetchRooms();
      setRooms(list);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load rooms");
    } finally {
      setLoadingRooms(false);
    }
  }, []);

  useEffect(() => {
    refreshRooms();
    const timer = window.setInterval(() => {
      if (!roomState) {
        refreshRooms();
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [refreshRooms, roomState]);

  const handleServerPacket = useCallback(
    (packet: ServerPacket) => {
      switch (packet.type) {
        case "WELCOME":
          setMySlotId(packet.slot_id);
          setError(null);
          break;
        case "ROOM_STATE":
          setRoomState(packet);
          if (packet.phase === "waiting") {
            beatClock.clearCutoffTimer();
            clearFightTimer();
            heldDirsRef.current = [];
            prevBombKeysRef.current = new Set();
            setInitConfig(null);
            setBeatState(null);
            setCountdown(null);
            setGameOver(null);
            updateIntent(INITIAL_INTENT);
            updateNextBuffer(EMPTY_BUFFER);
          }
          break;
        case "INIT":
          beatClock.configure(packet.bpm, packet.cutoff_ms);
          clearFightTimer();
          heldDirsRef.current = [];
          prevBombKeysRef.current = new Set();
          setInitConfig(packet);
          setCountdown(null);
          setGameOver(null);
          updateIntent(INITIAL_INTENT);
          updateNextBuffer(EMPTY_BUFFER);
          break;
        case "COUNTDOWN":
          setCountdown(packet.count);
          beatClock.onCountdownBeat(packet.count);
          setBeatState({
            type: "BEAT_STATE",
            turn: 0,
            server_timestamp: Date.now(),
            board: packet.board,
            players: packet.players,
            bombs: [],
            flames: [],
            valid_actions: { U: false, D: false, L: false, R: false, S: true, BOMB: false },
            danger_actions: {
              U: SAFE_DANGER,
              D: SAFE_DANGER,
              L: SAFE_DANGER,
              R: SAFE_DANGER,
              S: SAFE_DANGER,
            },
            blast_cells: [],
            bomb_preview_cells: [],
          });
          break;
        case "BEAT_STATE": {
          if (packet.turn === 0 && countdownRef.current !== null && countdownRef.current > 0) {
            beatClock.playFightCue();
            setCountdown(0);
            clearFightTimer();
            fightTimerRef.current = window.setTimeout(() => {
              fightTimerRef.current = null;
              setCountdown(null);
            }, 450);
          }

          const currentBombKeys = new Set(
            packet.bombs.map((b) => `${b.owner}:${b.x}:${b.y}:${b.explode_at}`)
          );
          const hasNewBomb = Array.from(currentBombKeys).some(
            (key) => !prevBombKeysRef.current.has(key)
          );
          if (hasNewBomb) {
            beatClock.playBombPlant();
          }
          prevBombKeysRef.current = currentBombKeys;

          const hasExplosion = packet.flames.some((f) => f.last_lethal_turn === packet.turn);
          const hasImminentBomb = packet.bombs.some((b) => b.explode_at <= packet.turn);
          const audioCues = { explosion: hasExplosion, imminentBomb: hasImminentBomb };

          setBeatState(packet);

          const buffered = nextBufferRef.current;
          const heldMove = heldDirsRef.current[heldDirsRef.current.length - 1] ?? null;
          const candidateMove: MoveDir = buffered.move ?? heldMove ?? "S";
          const initialMove: MoveDir =
            candidateMove !== "S" && packet.valid_actions[candidateMove] ? candidateMove : "S";
          const initialBomb: 0 | 1 = buffered.bomb === 1 && packet.valid_actions.BOMB ? 1 : 0;

          updateNextBuffer(EMPTY_BUFFER);
          updateIntent({ move: initialMove, bomb: initialBomb, locked: false });

          const cfg = initConfigRef.current;
          const me = cfg ? packet.players.find((p) => p.id === cfg.player_id) : undefined;
          if (me && me.alive) {
            if (initialMove !== "S" || initialBomb !== 0) {
              wsClientRef.current?.send({
                type: "ACTION_CMD",
                turn: packet.turn,
                move: initialMove,
                bomb: initialBomb,
                locked: false,
              });
            }
            beatClock.onBeatReceived(
              packet.turn,
              (lockedTurn) => {
                const current = intentRef.current;
                const locked: QueuedIntent = { ...current, locked: true };
                updateIntent(locked);
                wsClientRef.current?.send({
                  type: "ACTION_CMD",
                  turn: lockedTurn,
                  move: locked.move,
                  bomb: locked.bomb,
                  locked: true,
                });
              },
              audioCues
            );
          } else {
            beatClock.onSpectatorBeat(audioCues);
          }
          break;
        }
        case "GAME_OVER":
          beatClock.clearCutoffTimer();
          clearFightTimer();
          setCountdown(null);
          setGameOver(packet);
          break;
        case "ERROR":
          setError(packet.message);
          break;
      }
    },
    [beatClock, clearFightTimer, updateIntent, updateNextBuffer]
  );

  const ensureWsClient = useCallback(() => {
    if (!wsClientRef.current) {
      wsClientRef.current = new GameWebSocketClient(handleServerPacket, (connected) => {
        if (!connected) {
          beatClock.clearCutoffTimer();
        }
      });
    }
    return wsClientRef.current;
  }, [beatClock, handleServerPacket]);

  useEffect(() => {
    return () => {
      beatClock.clearCutoffTimer();
      clearFightTimer();
      wsClientRef.current?.disconnect();
    };
  }, [beatClock, clearFightTimer]);

  const handleJoinRoom = useCallback(
    (roomId: string) => {
      beatClock.unlockAudio();
      setError(null);
      const client = ensureWsClient();
      client.connect(roomId, playerName.trim() || "Player");
    },
    [beatClock, ensureWsClient, playerName]
  );

  const handleCreateAndJoin = useCallback(
    async (payload: CreateRoomPayload) => {
      beatClock.unlockAudio();
      setError(null);
      try {
        const created = await createRoom(payload);
        const client = ensureWsClient();
        client.connect(created.room_id, playerName.trim() || "Player");
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to create room");
      }
    },
    [beatClock, ensureWsClient, playerName]
  );

  const handleLeaveRoom = useCallback(() => {
    beatClock.clearCutoffTimer();
    clearFightTimer();
    heldDirsRef.current = [];
    wsClientRef.current?.disconnect();
    setRoomState(null);
    setMySlotId(null);
    setInitConfig(null);
    setBeatState(null);
    setCountdown(null);
    setGameOver(null);
    updateIntent(INITIAL_INTENT);
    updateNextBuffer(EMPTY_BUFFER);
    refreshRooms();
  }, [beatClock, clearFightTimer, refreshRooms, updateIntent, updateNextBuffer]);

  const tryQueueMove = useCallback(
    (dir: MoveDir, allowPreBuffer = true): { cancelledToStay: boolean } => {
      const state = beatStateRef.current;
      const cfg = initConfigRef.current;
      if (!state || !cfg) return { cancelledToStay: false };
      const me = state.players.find((p) => p.id === cfg.player_id);
      if (!me || !me.alive) return { cancelledToStay: false };
      beatClock.unlockAudio();

      const inCountdown = countdownRef.current !== null && countdownRef.current > 0;
      if (inCountdown || intentRef.current.locked) {
        if (allowPreBuffer) {
          const bufferedRes = resolveBufferedMoveInput(nextBufferRef.current.move, dir);
          updateNextBuffer({ ...nextBufferRef.current, move: bufferedRes.move });
          return { cancelledToStay: bufferedRes.cancelledToStay };
        }
        return { cancelledToStay: false };
      }

      const resolved = resolveMoveInput(intentRef.current.move, dir, state.valid_actions);
      if (!resolved.accepted) return { cancelledToStay: false };

      const nextIntent: QueuedIntent = { ...intentRef.current, move: resolved.move };
      updateIntent(nextIntent);
      wsClientRef.current?.send({
        type: "ACTION_CMD",
        turn: state.turn,
        move: nextIntent.move,
        bomb: nextIntent.bomb,
        locked: false,
      });
      return { cancelledToStay: resolved.cancelledToStay };
    },
    [beatClock, updateIntent, updateNextBuffer]
  );

  const tryToggleBomb = useCallback((allowPreBuffer = true) => {
    const state = beatStateRef.current;
    const cfg = initConfigRef.current;
    if (!state || !cfg) return;
    const me = state.players.find((p) => p.id === cfg.player_id);
    if (!me || !me.alive) return;
    beatClock.unlockAudio();

    const inCountdown = countdownRef.current !== null && countdownRef.current > 0;
    if (inCountdown || intentRef.current.locked) {
      if (allowPreBuffer) {
        updateNextBuffer({
          ...nextBufferRef.current,
          bomb: nextBufferRef.current.bomb === 1 ? 0 : 1,
        });
      }
      return;
    }

    if (!state.valid_actions.BOMB) return;
    const nextBomb: 0 | 1 = intentRef.current.bomb === 1 ? 0 : 1;
    const nextIntent: QueuedIntent = { ...intentRef.current, bomb: nextBomb };
    updateIntent(nextIntent);
    wsClientRef.current?.send({
      type: "ACTION_CMD",
      turn: state.turn,
      move: nextIntent.move,
      bomb: nextIntent.bomb,
      locked: false,
    });
  }, [beatClock, updateIntent, updateNextBuffer]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!beatStateRef.current || !initConfigRef.current || gameOver) return;
      if (e.repeat) return;
      const mapped = keyToMoveDir(e);
      if (!mapped) return;
      e.preventDefault();
      if (mapped === "STAY") {
        heldDirsRef.current = [];
        tryQueueMove("S");
      } else if (mapped === "BOMB") {
        tryToggleBomb();
      } else {
        const { cancelledToStay } = tryQueueMove(mapped);
        if (cancelledToStay) {
          const opp = OPPOSITE_DIR[mapped as Exclude<MoveDir, "S">];
          heldDirsRef.current = heldDirsRef.current.filter((d) => d !== mapped && d !== opp);
        } else {
          heldDirsRef.current = [...heldDirsRef.current.filter((d) => d !== mapped), mapped];
        }
      }
    };

    const onKeyUp = (e: KeyboardEvent) => {
      const mapped = keyToMoveDir(e);
      if (mapped && mapped !== "STAY" && mapped !== "BOMB") {
        heldDirsRef.current = heldDirsRef.current.filter((d) => d !== mapped);
      }
    };

    const onBlur = () => {
      heldDirsRef.current = [];
    };

    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", onBlur);
    };
  }, [gameOver, tryQueueMove, tryToggleBomb]);

  const handleToggleMute = () => {
    const next = !muted;
    setMuted(next);
    beatClock.setMuted(next);
  };

  const handleToggleSubdivision = () => {
    const next = !subdivisionEnabled;
    setSubdivisionEnabled(next);
    beatClock.setSubdivisionEnabled(next);
  };

  const inMatch = Boolean(initConfig && beatState);
  const localPlayer =
    initConfig && beatState
      ? beatState.players.find((p) => p.id === initConfig.player_id)
      : undefined;
  const controlsDisabled =
    (countdown !== null && countdown > 0) ||
    Boolean(gameOver) ||
    !localPlayer?.alive;

  const targetDanger: DangerActionInfo =
    initConfig &&
    beatState &&
    !gameOver &&
    !(countdown !== null && countdown > 0) &&
    localPlayer?.alive
      ? (beatState.danger_actions?.[queuedIntent.move] ?? SAFE_DANGER)
      : SAFE_DANGER;

  const lastDangerKeyRef = useRef<string | null>(null);
  useEffect(() => {
    if (targetDanger.level === "safe" || !beatState) {
      lastDangerKeyRef.current = null;
      return;
    }
    const key = `${beatState.turn}:${queuedIntent.move}:${targetDanger.level}`;
    if (lastDangerKeyRef.current !== key) {
      lastDangerKeyRef.current = key;
      if (targetDanger.level === "lethal") {
        beatClock.playDangerWarning();
      } else {
        beatClock.playCautionWarning();
      }
    }
  }, [targetDanger.level, beatState, queuedIntent.move, beatClock]);

  return (
    <div className="app-shell">
      {targetDanger.level === "lethal" && (
        <div className="danger-vignette-overlay" aria-hidden="true" />
      )}
      {targetDanger.level === "caution" && (
        <div className="caution-vignette-overlay" aria-hidden="true" />
      )}
      <header className="topbar">
        <div className="brand">
          <span className="brand-dot" />
          <h1>BeatBomberman</h1>
          <span className="brand-sub">Rhythm Sync &amp; Ghost Preview Arena</span>
        </div>
        {roomState && (
          <div className="topbar-room-pill">
            Room <strong>#{roomState.room_id}</strong> · {roomState.phase.toUpperCase()}
          </div>
        )}
      </header>

      <main className="main-content">
        {!roomState && (
          <LobbyView
            playerName={playerName}
            onPlayerNameChange={setPlayerName}
            rooms={rooms}
            loading={loadingRooms}
            error={error}
            onRefresh={refreshRooms}
            onCreateAndJoin={handleCreateAndJoin}
            onJoinRoom={handleJoinRoom}
          />
        )}

        {roomState && !inMatch && (
          <RoomWaitingView
            roomState={roomState}
            mySlotId={mySlotId}
            error={error}
            onToggleReady={(ready) => {
              beatClock.unlockAudio();
              wsClientRef.current?.send({ type: "SET_READY", ready });
            }}
            onAddBot={(difficulty) =>
              wsClientRef.current?.send({ type: "ADD_BOT", difficulty })
            }
            onSetBotDifficulty={(slotId, difficulty) =>
              wsClientRef.current?.send({
                type: "SET_BOT_DIFFICULTY",
                slot_id: slotId,
                difficulty,
              })
            }
            onRemoveBot={(slotId) => wsClientRef.current?.send({ type: "REMOVE_BOT", slot_id: slotId })}
            onUpdateConfig={(patch) =>
              wsClientRef.current?.send({ type: "UPDATE_CONFIG", ...patch })
            }
            onStartGame={() => {
              beatClock.unlockAudio();
              wsClientRef.current?.send({ type: "START_GAME" });
            }}
            onLeaveRoom={handleLeaveRoom}
          />
        )}

        {inMatch && initConfig && beatState && (
          <div className="match-layout">
            <div className="match-main">
              <BeatBar
                initConfig={initConfig}
                beatState={beatState}
                queuedIntent={queuedIntent}
                nextBuffer={nextBuffer}
                countdown={countdown}
                beatClock={beatClock}
                muted={muted}
                subdivisionEnabled={subdivisionEnabled}
                onToggleMute={handleToggleMute}
                onToggleSubdivision={handleToggleSubdivision}
              />
              <ArenaCanvas
                initConfig={initConfig}
                beatState={beatState}
                queuedIntent={queuedIntent}
                beatClock={beatClock}
                countdown={countdown}
                targetDanger={targetDanger}
              />
            </div>

            <aside className="match-sidebar card">
              <h3>Players</h3>
              <ul className="players-status-list">
                {beatState.players.map((p) => (
                  <li
                    key={p.id}
                    className={`player-status-item ${p.alive ? "" : "eliminated"} ${
                      p.id === initConfig.player_id ? "is-me" : ""
                    }`}
                  >
                    <div>
                      <strong>
                        {p.name} {p.id === initConfig.player_id ? "(YOU)" : ""}
                        {p.is_bot && p.bot_difficulty && (
                          <span className={`diff-badge diff-${p.bot_difficulty}`}>
                            {p.bot_difficulty.toUpperCase()}
                          </span>
                        )}
                      </strong>
                      <div className="room-meta">
                        {p.alive ? `(${p.x}, ${p.y})` : "Eliminated"}
                      </div>
                    </div>
                    <span className="score-badge">{p.score.toFixed(1)} pts</span>
                  </li>
                ))}
              </ul>

              <div className="controls-help">
                <h3>Controls</h3>
                <p className="room-meta">
                  <strong>WASD / Arrows</strong>: Move (Hold to keep walking)
                  <br />
                  <strong>Opposite Key</strong>: Pull Ghost back to Stay (even against walls)
                  <br />
                  <strong>Space / Enter</strong>: Toggle Plant Bomb
                  <br />
                  <strong>Q / .</strong>: Stay in Place
                  <br />
                  <strong>Cutoff / Countdown</strong>: Keys pre-buffer to next beat
                </p>
                <div className="dpad-grid">
                  <div />
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={
                      controlsDisabled ||
                      !canAcceptMoveClick(queuedIntent.move, "U", beatState.valid_actions)
                    }
                    onClick={() => tryQueueMove("U", false)}
                  >
                    ▲
                  </button>
                  <div />
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={
                      controlsDisabled ||
                      !canAcceptMoveClick(queuedIntent.move, "L", beatState.valid_actions)
                    }
                    onClick={() => tryQueueMove("L", false)}
                  >
                    ◀
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    disabled={controlsDisabled || !beatState.valid_actions.S}
                    onClick={() => tryQueueMove("S", false)}
                  >
                    ●
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={
                      controlsDisabled ||
                      !canAcceptMoveClick(queuedIntent.move, "R", beatState.valid_actions)
                    }
                    onClick={() => tryQueueMove("R", false)}
                  >
                    ▶
                  </button>
                  <div />
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={
                      controlsDisabled ||
                      !canAcceptMoveClick(queuedIntent.move, "D", beatState.valid_actions)
                    }
                    onClick={() => tryQueueMove("D", false)}
                  >
                    ▼
                  </button>
                  <div />
                </div>
                <button
                  type="button"
                  className={`btn btn-sm ${queuedIntent.bomb === 1 || nextBuffer.bomb === 1 ? "btn-primary" : "btn-secondary"}`}
                  disabled={controlsDisabled || !beatState.valid_actions.BOMB}
                  onClick={() => tryToggleBomb(false)}
                >
                  {queuedIntent.bomb === 1
                    ? "Bomb Queued (Cancel)"
                    : nextBuffer.bomb === 1
                    ? "Next Beat Bomb Queued"
                    : "Plant Bomb (Space)"}
                </button>
              </div>
            </aside>
          </div>
        )}

        {gameOver && (
          <ScoreboardModal
            gameOver={gameOver}
            myPlayerId={initConfig?.player_id ?? null}
            onReturnToLobby={() => wsClientRef.current?.send({ type: "RETURN_TO_LOBBY" })}
            onExitRoom={handleLeaveRoom}
          />
        )}
      </main>
    </div>
  );
};

export default App;
