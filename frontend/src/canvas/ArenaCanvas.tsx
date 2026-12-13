import React, { useEffect, useLayoutEffect, useRef } from "react";
import { BeatClock } from "../services/BeatClock";
import {
  BeatStatePacket,
  DangerActionInfo,
  InitPacket,
  MoveDir,
  QueuedIntent,
} from "../types/protocol";

const SAFE_DANGER: DangerActionInfo = { level: "safe", rem: null, in_active_flame: false };

interface ArenaCanvasProps {
  initConfig: InitPacket;
  beatState: BeatStatePacket;
  queuedIntent: QueuedIntent;
  beatClock: BeatClock;
  countdown?: number | null;
  targetDanger?: DangerActionInfo;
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
  targetDanger = SAFE_DANGER,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const prevPosRef = useRef<Map<number, { x: number; y: number }>>(new Map());
  const fadingFlamesRef = useRef<Array<{ x: number; y: number; startPerfMs: number }>>([]);
  const transitionStartRef = useRef<number>(performance.now());
  const latestBeatRef = useRef<BeatStatePacket>(beatState);
  const latestIntentRef = useRef<QueuedIntent>(queuedIntent);
  const latestDangerRef = useRef<DangerActionInfo>(targetDanger);

  // Track previous coordinates & expiring flames safely on commit whenever beatState changes
  const lastTurnRef = useRef<number>(-1);
  useLayoutEffect(() => {
    if (beatState.turn !== lastTurnRef.current) {
      const nowPerf = performance.now();
      if (lastTurnRef.current !== -1 && beatState.turn === lastTurnRef.current + 1) {
        const prevMap = new Map<number, { x: number; y: number }>();
        for (const p of latestBeatRef.current.players) {
          prevMap.set(p.id, { x: p.x, y: p.y });
        }
        prevPosRef.current = prevMap;

        // Flames that were active on the previous beat and just expired on this beat
        // render as a slow lingering ember -> smoke dissipation effect across Beat 6.
        const currentFlameKeys = new Set(beatState.flames.map((f) => `${f.x},${f.y}`));
        const fadingByKey = new Map<string, { x: number; y: number; startPerfMs: number }>();
        for (const existing of fadingFlamesRef.current) {
          const key = `${existing.x},${existing.y}`;
          if (currentFlameKeys.has(key)) continue;
          if (beatState.board[existing.y]?.[existing.x] === "#") continue;
          if (nowPerf - existing.startPerfMs > Math.max(3000, beatClock.getBeatPeriodMs() * 2)) continue;
          fadingByKey.set(key, existing);
        }
        for (const f of latestBeatRef.current.flames) {
          const key = `${f.x},${f.y}`;
          if (currentFlameKeys.has(key)) continue;
          if (beatState.board[f.y]?.[f.x] === "#") continue;
          fadingByKey.set(key, { x: f.x, y: f.y, startPerfMs: nowPerf });
        }
        fadingFlamesRef.current = Array.from(fadingByKey.values());
      } else {
        const initMap = new Map<number, { x: number; y: number }>();
        for (const p of beatState.players) {
          initMap.set(p.id, { x: p.x, y: p.y });
        }
        prevPosRef.current = initMap;
        fadingFlamesRef.current = [];
      }
      lastTurnRef.current = beatState.turn;
      transitionStartRef.current = nowPerf;
    }

    latestBeatRef.current = beatState;
  }, [beatState, beatClock]);

  latestIntentRef.current = queuedIntent;
  latestDangerRef.current = targetDanger;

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

      // 1b. Authoritative Backend Blast Cross Telegraphing (exact Phase 4 rays & chain timing)
      for (const bc of state.blast_cells ?? []) {
        const px = bc.x * cell;
        const py = bc.y * cell;
        if (bc.min_rem === 0) {
          ctx.fillStyle = `rgba(239, 68, 68, ${(0.28 + 0.18 * pulse).toFixed(3)})`;
          ctx.fillRect(px + 1, py + 1, cell - 2, cell - 2);
          ctx.strokeStyle = `rgba(252, 165, 165, ${(0.72 + 0.25 * pulse).toFixed(3)})`;
          ctx.lineWidth = 1.75;
          ctx.strokeRect(px + 1.5, py + 1.5, cell - 3, cell - 3);
        } else if (bc.min_rem === 1) {
          ctx.fillStyle = `rgba(249, 115, 22, ${(0.17 + 0.08 * pulse).toFixed(3)})`;
          ctx.fillRect(px + 1, py + 1, cell - 2, cell - 2);
          ctx.strokeStyle = "rgba(251, 146, 60, 0.55)";
          ctx.lineWidth = 1;
          ctx.strokeRect(px + 1.5, py + 1.5, cell - 3, cell - 3);
        } else {
          ctx.fillStyle = "rgba(245, 158, 11, 0.10)";
          ctx.fillRect(px + 1, py + 1, cell - 2, cell - 2);
          ctx.strokeStyle = "rgba(251, 191, 36, 0.28)";
          ctx.lineWidth = 1;
          ctx.strokeRect(px + 1.5, py + 1.5, cell - 3, cell - 3);
        }
      }

      // 2. Bombs (displaying authoritative effective chained countdown from server)
      for (const bomb of state.bombs) {
        const cx = (bomb.x + 0.5) * cell;
        const cy = (bomb.y + 0.5) * cell;
        const effectiveRem = bomb.effective_rem ?? Math.max(0, bomb.explode_at - state.turn);
        const chained = Boolean(bomb.chained);
        const radius = cell * (0.31 + (effectiveRem === 0 ? 0.07 : 0.04) * pulse);
        const ownerColor = PLAYER_COLORS[bomb.owner % PLAYER_COLORS.length];

        ctx.save();
        ctx.beginPath();
        ctx.arc(cx, cy, radius, 0, Math.PI * 2);
        ctx.fillStyle =
          effectiveRem === 0 ? "#dc2626" : effectiveRem === 1 ? "#b45309" : "#0f172a";
        ctx.fill();
        ctx.lineWidth = chained && effectiveRem <= 1 ? 3 : 2.5;
        ctx.strokeStyle = chained && effectiveRem === 0 ? "#fef08a" : ownerColor;
        ctx.stroke();

        // Fuse spark
        ctx.beginPath();
        ctx.arc(cx + radius * 0.45, cy - radius * 0.45, cell * 0.08, 0, Math.PI * 2);
        ctx.fillStyle = effectiveRem === 0 ? "#ffffff" : "#fde047";
        ctx.fill();

        // Effective countdown label (highlights chain-accelerated bombs with "!")
        ctx.fillStyle = "#f8fafc";
        ctx.font = `700 ${Math.max(10, Math.floor(cell * 0.36))}px ui-monospace, monospace`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(chained ? `${effectiveRem}!` : String(effectiveRem), cx, cy + 1);
        ctx.restore();
      }

      // 3a. Expiring Flames — cool neutral gray smoke only (safe to walk on immediately!)
      const beatMs = beatClock.getBeatPeriodMs();
      const totalFadeMs = Math.min(650, beatMs * 0.65);

      if (fadingFlamesRef.current.length > 0) {
        const stillFading: Array<{ x: number; y: number; startPerfMs: number }> = [];
        for (const fading of fadingFlamesRef.current) {
          const rawElapsed = now - fading.startPerfMs;
          if (rawElapsed >= totalFadeMs) continue;
          stillFading.push(fading);
          const u = Math.max(0, rawElapsed / totalFadeMs);
          const easedU = easeOutCubic(u);
          const smokeAlpha = Math.pow(Math.max(0, 1 - u), 1.35) * 0.65;

          if (smokeAlpha > 0.02) {
            const cx = (fading.x + 0.5) * cell;
            const cy = (fading.y + 0.5) * cell;
            const seed = (fading.x * 31 + fading.y * 17) % 11;

            ctx.save();
            for (let i = 0; i < 3; i++) {
              const angle = ((seed + i * 3.7) % 6.283) + easedU * 0.35;
              const spread = cell * (0.08 + 0.14 * easedU);
              const sx = cx + Math.cos(angle) * spread;
              const sy =
                cy +
                Math.sin(angle) * (spread * 0.45) -
                cell * (0.04 + 0.24 * easedU) -
                i * 1.4;
              const r = cell * (0.14 + 0.15 * easedU + (i === 1 ? 0.03 : 0));
              const puffGrad = ctx.createRadialGradient(sx, sy, r * 0.1, sx, sy, r);
              puffGrad.addColorStop(0, `rgba(203, 213, 225, ${(0.34 * smokeAlpha).toFixed(3)})`);
              puffGrad.addColorStop(0.6, `rgba(148, 163, 184, ${(0.18 * smokeAlpha).toFixed(3)})`);
              puffGrad.addColorStop(1, "rgba(100, 116, 139, 0)");
              ctx.fillStyle = puffGrad;
              ctx.beginPath();
              ctx.arc(sx, sy, r, 0, Math.PI * 2);
              ctx.fill();
            }
            ctx.restore();
          }
        }
        fadingFlamesRef.current = stillFading;
      }

      // 3b. Active Lethal Flames (still lethal during this turn!)
      const flameFlicker = 0.5 + 0.5 * Math.sin(now * 0.024);
      for (const flame of state.flames) {
        const px = flame.x * cell;
        const py = flame.y * cell;
        const cx = px + cell * 0.5;
        const cy = py + cell * 0.5;
        const grad = ctx.createRadialGradient(
          cx,
          cy,
          cell * (0.04 + 0.03 * flameFlicker),
          cx,
          cy,
          cell * (0.52 + 0.04 * pulse)
        );
        grad.addColorStop(0, "rgba(254, 249, 195, 0.98)");
        grad.addColorStop(0.45, "rgba(251, 146, 60, 0.92)");
        grad.addColorStop(1, "rgba(220, 38, 38, 0.78)");
        ctx.fillStyle = grad;
        ctx.fillRect(px + 1, py + 1, cell - 2, cell - 2);

        // Hot outer rim to distinguish active lethal blaze from dissipating smoke
        ctx.strokeStyle = `rgba(254, 215, 170, ${(0.45 + 0.35 * flameFlicker).toFixed(2)})`;
        ctx.lineWidth = 1.5;
        ctx.strokeRect(px + 2, py + 2, cell - 4, cell - 4);
      }

      // 4. Local Ghost Preview + Server-Computed Queued Bomb Range Preview
      const localPlayer = state.players.find((p) => p.id === initConfig.player_id);
      const curDanger = latestDangerRef.current;
      const targetIsLethal = curDanger.level === "lethal";
      const targetIsCaution = curDanger.level === "caution";

      if (localPlayer && localPlayer.alive) {
        const [dx, dy] = MOVE_DELTA[intent.move];
        const gx = localPlayer.x + dx;
        const gy = localPlayer.y + dy;
        const localColor = PLAYER_COLORS[localPlayer.id % PLAYER_COLORS.length];

        // Server-computed blast cross + ring at current cell if bomb queued
        if (intent.bomb === 1 && state.valid_actions.BOMB) {
          const previewCells = state.bomb_preview_cells ?? [];
          if (previewCells.length > 0) {
            ctx.save();
            ctx.setLineDash([4, 3]);
            ctx.lineWidth = 1.5;
            ctx.strokeStyle = intent.locked
              ? "rgba(245, 158, 11, 0.72)"
              : "rgba(250, 204, 21, 0.65)";
            ctx.fillStyle = "rgba(250, 204, 21, 0.11)";
            for (const pt of previewCells) {
              const ppx = pt.x * cell;
              const ppy = pt.y * cell;
              ctx.fillRect(ppx + 2, ppy + 2, cell - 4, cell - 4);
              ctx.strokeRect(ppx + 2.5, ppy + 2.5, cell - 5, cell - 5);
            }
            ctx.restore();
          }

          const bx = (localPlayer.x + 0.5) * cell;
          const by = (localPlayer.y + 0.5) * cell;
          ctx.save();
          ctx.globalAlpha = 0.6;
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
          ctx.strokeStyle = targetIsLethal
            ? "rgba(239, 68, 68, 0.95)"
            : targetIsCaution
              ? "rgba(245, 158, 11, 0.9)"
              : intent.locked
                ? "rgba(245, 158, 11, 0.85)"
                : "rgba(56, 189, 248, 0.85)";
          ctx.lineWidth = targetIsLethal ? 3 : 2.5;
          ctx.setLineDash([5, 4]);
          ctx.beginPath();
          ctx.moveTo(fromX, fromY);
          ctx.lineTo(toX, toY);
          ctx.stroke();
          ctx.restore();
        }

        ctx.save();
        ctx.globalAlpha = targetIsLethal ? 0.68 : targetIsCaution ? 0.55 : 0.45;
        ctx.beginPath();
        ctx.arc(toX, toY, cell * 0.34, 0, Math.PI * 2);
        ctx.fillStyle = targetIsLethal
          ? "#ef4444"
          : targetIsCaution
            ? "#f59e0b"
            : localColor;
        ctx.fill();
        ctx.globalAlpha = 0.95;
        ctx.setLineDash([4, 3]);
        ctx.lineWidth = targetIsLethal ? 3 : 2.5;
        ctx.strokeStyle = targetIsLethal
          ? "#fef08a"
          : targetIsCaution
            ? "#fde68a"
            : intent.locked
              ? "#f59e0b"
              : "#e2e8f0";
        ctx.stroke();
        if (targetIsLethal || targetIsCaution) {
          ctx.setLineDash([]);
          ctx.fillStyle = "#ffffff";
          ctx.font = `900 ${Math.max(11, Math.floor(cell * 0.38))}px ui-sans-serif, system-ui, sans-serif`;
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(
            targetIsLethal ? "!" : curDanger.rem !== null ? String(curDanger.rem) : "?",
            toX,
            toY + 0.5
          );
        }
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

        // Pulsing danger ring around local player when staying in place ("S") is inside blast/flame
        if (isMe && (targetIsLethal || targetIsCaution) && intent.move === "S") {
          const dangerPulse = 0.5 + 0.5 * Math.sin(now * 0.02);
          ctx.beginPath();
          ctx.arc(cx, cy, cell * (0.43 + 0.05 * dangerPulse), 0, Math.PI * 2);
          ctx.strokeStyle = targetIsLethal
            ? `rgba(239, 68, 68, ${(0.75 + 0.25 * dangerPulse).toFixed(2)})`
            : `rgba(245, 158, 11, ${(0.55 + 0.25 * dangerPulse).toFixed(2)})`;
          ctx.lineWidth = targetIsLethal ? 3 : 2.2;
          ctx.stroke();
        }
        ctx.restore();
      }

      ctx.restore();
      rafId = requestAnimationFrame(renderFrame);
    };

    rafId = requestAnimationFrame(renderFrame);
    return () => cancelAnimationFrame(rafId);
  }, [beatClock, initConfig]);

  const frameDangerClass =
    targetDanger.level === "lethal"
      ? "in-danger"
      : targetDanger.level === "caution"
        ? "in-caution"
        : "";

  return (
    <div className={`canvas-frame ${frameDangerClass}`}>
      <canvas ref={canvasRef} className="arena-canvas" />
      {targetDanger.level === "lethal" && (
        <div className="danger-hud-banner" aria-live="polite">
          {targetDanger.in_active_flame
            ? "⚠ 致命危險 · 下一步位於燃燒火焰中！"
            : "⚠ 致命危險 · 本拍即將爆炸，快移開！"}
        </div>
      )}
      {targetDanger.level === "caution" && (
        <div className="caution-hud-banner" aria-live="polite">
          ⚡ 爆炸警戒 · 位於爆炸範圍（剩 {targetDanger.rem ?? "?"} 拍引爆，請提早離開）
        </div>
      )}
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
