import React, { useEffect, useRef } from "react";
import { BeatClock } from "../services/BeatClock";
import { BeatStatePacket, InitPacket, MoveDir, QueuedIntent } from "../types/protocol";

interface ArenaCanvasProps {
  initConfig: InitPacket;
  beatState: BeatStatePacket;
  queuedIntent: QueuedIntent;
  beatClock: BeatClock;
  countdown?: number | null;
}

const PLAYER_COLORS = [
  "#38bdf8", // cyan
  "#f43f5e", // rose
  "#34d399", // emerald
  "#facc15", // yellow
  "#c084fc", // purple
  "#fb923c", // orange
  "#2dd4bf", // teal
  "#f472b6", // pink
  "#a3e635", // lime
  "#818cf8", // indigo
];

const MOVE_DELTA: Record<MoveDir, [number, number]> = {
  U: [0, -1],
  D: [0, 1],
  L: [-1, 0],
  R: [1, 0],
  S: [0, 0],
};

function easeOutCubic(t: number): number {
  const clamped = Math.max(0, Math.min(1, t));
  return 1 - Math.pow(1 - clamped, 3);
}

function nextShrinkLayer(turn: number, init: InitPacket): { layer: number; turnsUntil: number } | null {
  if (turn < init.first_shrink_turn) {
    return { layer: 1, turnsUntil: init.first_shrink_turn - turn };
  }
  const since = turn - init.first_shrink_turn;
  const rem = since % init.shrink_interval;
  const turnsUntil = rem === 0 ? 0 : init.shrink_interval - rem;
  const layer = 1 + Math.floor((since + turnsUntil) / init.shrink_interval);
  return { layer, turnsUntil };
}

export const ArenaCanvas: React.FC<ArenaCanvasProps> = ({
  initConfig,
  beatState,
  queuedIntent,
  beatClock,
  countdown = null,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const prevPosRef = useRef<Map<number, { x: number; y: number }>>(new Map());
  const transitionStartRef = useRef<number>(performance.now());
  const latestBeatRef = useRef<BeatStatePacket>(beatState);
  const latestIntentRef = useRef<QueuedIntent>(queuedIntent);

  // Track previous coordinates whenever turn changes for smooth interpolation
  const lastTurnRef = useRef<number>(-1);
  if (beatState.turn !== lastTurnRef.current) {
    if (lastTurnRef.current !== -1) {
      const prevMap = new Map<number, { x: number; y: number }>();
      for (const p of latestBeatRef.current.players) {
        prevMap.set(p.id, { x: p.x, y: p.y });
      }
      prevPosRef.current = prevMap;
    } else {
      const initMap = new Map<number, { x: number; y: number }>();
      for (const p of beatState.players) {
        initMap.set(p.id, { x: p.x, y: p.y });
      }
      prevPosRef.current = initMap;
    }
    lastTurnRef.current = beatState.turn;
    transitionStartRef.current = performance.now();
  }

  latestBeatRef.current = beatState;
  latestIntentRef.current = queuedIntent;

  useEffect(() => {
    let rafId = 0;

    const renderFrame = (now: number) => {
      const canvas = canvasRef.current;
      if (!canvas) {
        rafId = requestAnimationFrame(renderFrame);
        return;
      }
      const ctx = canvas.getContext("2d");
      if (!ctx) {
        rafId = requestAnimationFrame(renderFrame);
        return;
      }

      const state = latestBeatRef.current;
      const intent = latestIntentRef.current;
      const gridSize = state.board.length || initConfig.board_size;
      const cssSize = Math.min(624, Math.max(420, gridSize * 34));
      const dpr = window.devicePixelRatio || 1;
      const targetPx = Math.floor(cssSize * dpr);

      if (canvas.width !== targetPx || canvas.height !== targetPx) {
        canvas.width = targetPx;
        canvas.height = targetPx;
        canvas.style.width = `${cssSize}px`;
        canvas.style.height = `${cssSize}px`;
      }

      ctx.save();
      ctx.scale(dpr, dpr);

      const cell = cssSize / gridSize;
      const beatPhase = beatClock.getPhaseProgress(now);
      const pulse = Math.sin(beatPhase * Math.PI);

      // Interpolation progress (snappy slide capped at 220ms so slow BPMs still feel crisp)
      const interpDuration = Math.min(220, Math.max(90, beatClock.getBeatPeriodMs() * 0.28));
      const interpT = easeOutCubic((now - transitionStartRef.current) / interpDuration);

      // Background
      ctx.fillStyle = "#0b1120";
      ctx.fillRect(0, 0, cssSize, cssSize);

      const shrinkPreview = nextShrinkLayer(state.turn, initConfig);

      // 1. Tiles
      for (let y = 0; y < gridSize; y++) {
        const row = state.board[y] ?? "";
        for (let x = 0; x < gridSize; x++) {
          const ch = row[x] ?? ".";
          const px = x * cell;
          const py = y * cell;

          if (ch === "#") {
            ctx.fillStyle = "#1e293b";
            ctx.fillRect(px, py, cell, cell);
            ctx.fillStyle = "#334155";
            ctx.fillRect(px + 2, py + 2, cell - 4, cell - 4);
            ctx.strokeStyle = "#0f172a";
            ctx.lineWidth = 1;
            ctx.strokeRect(px + 0.5, py + 0.5, cell - 1, cell - 1);
          } else {
            // Subtle beat-reactive checkerboard floor
            const isAlt = (x + y) % 2 === 0;
            ctx.fillStyle = isAlt ? "#111a2e" : "#15213a";
            ctx.fillRect(px, py, cell, cell);

            if (ch === "+") {
              const pad = cell * 0.1;
              ctx.fillStyle = "#92400e";
              ctx.fillRect(px + pad, py + pad, cell - pad * 2, cell - pad * 2);
              ctx.fillStyle = "#d97706";
              ctx.fillRect(px + pad + 2, py + pad + 2, cell - pad * 2 - 4, cell - pad * 2 - 4);
              ctx.strokeStyle = "#78350f";
              ctx.lineWidth = 1.5;
              ctx.beginPath();
              ctx.moveTo(px + pad + 2, py + pad + 2);
              ctx.lineTo(px + cell - pad - 2, py + cell - pad - 2);
              ctx.moveTo(px + cell - pad - 2, py + pad + 2);
              ctx.lineTo(px + pad + 2, py + cell - pad - 2);
              ctx.stroke();
            }
          }

          // Shrink warning overlay within 5 turns
          if (shrinkPreview && shrinkPreview.turnsUntil <= 5 && ch !== "#") {
            const dist = Math.min(x, y, gridSize - 1 - x, gridSize - 1 - y);
            if (dist <= shrinkPreview.layer) {
              ctx.fillStyle = `rgba(239, 68, 68, ${0.14 + 0.14 * pulse})`;
              ctx.fillRect(px, py, cell, cell);
              ctx.strokeStyle = "rgba(248, 113, 113, 0.55)";
              ctx.lineWidth = 1;
              ctx.strokeRect(px + 1, py + 1, cell - 2, cell - 2);
            }
          }
        }
      }

      // 2. Bombs
      for (const bomb of state.bombs) {
        const cx = (bomb.x + 0.5) * cell;
        const cy = (bomb.y + 0.5) * cell;
        const rem = Math.max(0, bomb.explode_at - state.turn);
        const radius = cell * (0.31 + 0.05 * pulse);
        const ownerColor = PLAYER_COLORS[bomb.owner % PLAYER_COLORS.length];

        ctx.save();
        ctx.beginPath();
        ctx.arc(cx, cy, radius, 0, Math.PI * 2);
        ctx.fillStyle = rem <= 1 ? "#dc2626" : "#0f172a";
        ctx.fill();
        ctx.lineWidth = 2.5;
        ctx.strokeStyle = ownerColor;
        ctx.stroke();

        // Fuse spark
        ctx.beginPath();
        ctx.arc(cx + radius * 0.45, cy - radius * 0.45, cell * 0.08, 0, Math.PI * 2);
        ctx.fillStyle = "#fde047";
        ctx.fill();

        // Countdown label
        ctx.fillStyle = "#f8fafc";
        ctx.font = `700 ${Math.max(10, Math.floor(cell * 0.36))}px ui-monospace, monospace`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(String(rem), cx, cy + 1);
        ctx.restore();
      }

      // 3. Flames
      for (const flame of state.flames) {
        const px = flame.x * cell;
        const py = flame.y * cell;
        const cx = px + cell * 0.5;
        const cy = py + cell * 0.5;
        const grad = ctx.createRadialGradient(cx, cy, cell * 0.05, cx, cy, cell * 0.52);
        grad.addColorStop(0, "rgba(254, 249, 195, 0.96)");
        grad.addColorStop(0.45, "rgba(251, 146, 60, 0.9)");
        grad.addColorStop(1, "rgba(220, 38, 38, 0.72)");
        ctx.fillStyle = grad;
        ctx.fillRect(px + 1, py + 1, cell - 2, cell - 2);
      }

      // 4. Local Ghost Preview (drawn before players so solid player sits cleanly, or after for visibility)
      const localPlayer = state.players.find((p) => p.id === initConfig.player_id);
      if (localPlayer && localPlayer.alive) {
        const [dx, dy] = MOVE_DELTA[intent.move];
        const gx = localPlayer.x + dx;
        const gy = localPlayer.y + dy;
        const localColor = PLAYER_COLORS[localPlayer.id % PLAYER_COLORS.length];

        // Ghost Bomb ring at current cell if bomb queued
        if (intent.bomb === 1 && state.valid_actions.BOMB) {
          const bx = (localPlayer.x + 0.5) * cell;
          const by = (localPlayer.y + 0.5) * cell;
          ctx.save();
          ctx.globalAlpha = 0.55;
          ctx.setLineDash([4, 3]);
          ctx.strokeStyle = intent.locked ? "#f59e0b" : "#fde047";
          ctx.lineWidth = 2.5;
          ctx.beginPath();
          ctx.arc(bx, by, cell * 0.36, 0, Math.PI * 2);
          ctx.stroke();
          ctx.fillStyle = "rgba(250, 204, 21, 0.18)";
          ctx.fill();
          ctx.restore();
        }

        // Directional connector + Ghost Avatar
        const fromX = (localPlayer.x + 0.5) * cell;
        const fromY = (localPlayer.y + 0.5) * cell;
        const toX = (gx + 0.5) * cell;
        const toY = (gy + 0.5) * cell;

        if (intent.move !== "S") {
          ctx.save();
          ctx.strokeStyle = intent.locked ? "rgba(245, 158, 11, 0.85)" : "rgba(56, 189, 248, 0.85)";
          ctx.lineWidth = 2.5;
          ctx.setLineDash([5, 4]);
          ctx.beginPath();
          ctx.moveTo(fromX, fromY);
          ctx.lineTo(toX, toY);
          ctx.stroke();
          ctx.restore();
        }

        ctx.save();
        ctx.globalAlpha = 0.45;
        ctx.beginPath();
        ctx.arc(toX, toY, cell * 0.34, 0, Math.PI * 2);
        ctx.fillStyle = localColor;
        ctx.fill();
        ctx.globalAlpha = 0.9;
        ctx.setLineDash([4, 3]);
        ctx.lineWidth = 2.5;
        ctx.strokeStyle = intent.locked ? "#f59e0b" : "#e2e8f0";
        ctx.stroke();
        ctx.restore();
      }

      // 5. Players (smoothly interpolated)
      for (const p of state.players) {
        if (!p.alive) continue;
        const prev = prevPosRef.current.get(p.id) ?? { x: p.x, y: p.y };
        const dist = Math.abs(p.x - prev.x) + Math.abs(p.y - prev.y);
        const drawX = dist <= 1.5 ? prev.x + (p.x - prev.x) * interpT : p.x;
        const drawY = dist <= 1.5 ? prev.y + (p.y - prev.y) * interpT : p.y;

        const cx = (drawX + 0.5) * cell;
        const cy = (drawY + 0.5) * cell;
        const color = PLAYER_COLORS[p.id % PLAYER_COLORS.length];
        const isMe = p.id === initConfig.player_id;

        ctx.save();
        // Drop shadow
        ctx.beginPath();
        ctx.arc(cx, cy + 2, cell * 0.35, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(0, 0, 0, 0.45)";
        ctx.fill();

        // Body
        ctx.beginPath();
        ctx.arc(cx, cy, cell * 0.34, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
        ctx.lineWidth = isMe ? 3 : 2;
        ctx.strokeStyle = isMe ? "#ffffff" : "#0f172a";
        ctx.stroke();

        // Label
        ctx.fillStyle = "#0f172a";
        ctx.font = `800 ${Math.max(10, Math.floor(cell * 0.32))}px ui-sans-serif, system-ui, sans-serif`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(isMe ? "YOU" : p.is_bot ? `B${p.id}` : `P${p.id}`, cx, cy + 0.5);
        ctx.restore();
      }

      ctx.restore();
      rafId = requestAnimationFrame(renderFrame);
    };

    rafId = requestAnimationFrame(renderFrame);
    return () => cancelAnimationFrame(rafId);
  }, [beatClock, initConfig]);

  return (
    <div className="canvas-frame">
      <canvas ref={canvasRef} className="arena-canvas" />
      {countdown !== null && (
        <div className={`countdown-overlay ${countdown === 0 ? "go" : ""}`}>
          <div className="countdown-badge">
            <span className="countdown-number">{countdown === 0 ? "FIGHT!" : countdown}</span>
            <span className="countdown-hint">
              {countdown > 0 ? "聽節拍準備（可先預按方向）" : "節奏開始！"}
            </span>
          </div>
        </div>
      )}
    </div>
  );
};
