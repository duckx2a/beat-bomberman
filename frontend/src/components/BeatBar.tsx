import React, { useEffect, useRef } from "react";
import { BeatClock } from "../services/BeatClock";
import { BeatStatePacket, InitPacket, NextBeatBuffer, QueuedIntent } from "../types/protocol";

interface BeatBarProps {
  initConfig: InitPacket;
  beatState: BeatStatePacket;
  queuedIntent: QueuedIntent;
  nextBuffer: NextBeatBuffer;
  countdown: number | null;
  beatClock: BeatClock;
  muted: boolean;
  subdivisionEnabled: boolean;
  onToggleMute: () => void;
  onToggleSubdivision: () => void;
}

export const BeatBar: React.FC<BeatBarProps> = ({
  initConfig,
  beatState,
  queuedIntent,
  nextBuffer,
  countdown,
  beatClock,
  muted,
  subdivisionEnabled,
  onToggleMute,
  onToggleSubdivision,
}) => {
  const fillRef = useRef<HTMLDivElement | null>(null);
  const pulseDotRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let rafId = 0;
    const tick = (now: number) => {
      const progress = beatClock.getPhaseProgress(now);
      const inputRatio = beatClock.getInputWindowMs() / beatClock.getBeatPeriodMs();
      if (fillRef.current) {
        fillRef.current.style.width = `${(progress * 100).toFixed(1)}%`;
        fillRef.current.dataset.phase = progress >= inputRatio ? "cutoff" : "open";
      }
      if (pulseDotRef.current) {
        const scale = 1 + 0.38 * Math.max(0, 1 - progress * 2.5);
        pulseDotRef.current.style.transform = `scale(${scale.toFixed(2)})`;
      }
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [beatClock]);

  const inputPct = Math.round((beatClock.getInputWindowMs() / beatClock.getBeatPeriodMs()) * 100);
  const turnsToShrink =
    beatState.turn < initConfig.first_shrink_turn
      ? initConfig.first_shrink_turn - beatState.turn
      : initConfig.shrink_interval -
        ((beatState.turn - initConfig.first_shrink_turn) % initConfig.shrink_interval ||
          initConfig.shrink_interval);

  const hasNextBuffered = nextBuffer.move !== null || nextBuffer.bomb === 1;
  const nextLabel = `${nextBuffer.move ?? "S"}${nextBuffer.bomb === 1 ? " + BOMB" : ""}`;

  return (
    <div className="beat-hud card">
      <div className="beat-hud-top">
        <div className="hud-stat">
          <span className="hud-label">TURN</span>
          <span className="hud-value">
            {countdown !== null && countdown > 0
              ? `READY (${countdown})`
              : `${beatState.turn} / ${initConfig.max_turns}`}
          </span>
        </div>

        <div className="hud-stat">
          <span className="hud-label">TEMPO</span>
          <span className="hud-value">{initConfig.bpm} BPM</span>
        </div>

        <div className="hud-stat">
          <span className="hud-label">NEXT SHRINK</span>
          <span className={`hud-value ${turnsToShrink <= 5 ? "text-danger" : ""}`}>
            {turnsToShrink} beats
          </span>
        </div>

        <div className="hud-stat">
          <span className="hud-label">QUEUED GHOST</span>
          <div className="intent-pill-row">
            <span className={`intent-pill ${queuedIntent.locked ? "locked" : "open"}`}>
              {queuedIntent.move}
              {queuedIntent.bomb === 1 ? " + BOMB" : ""} ({queuedIntent.locked ? "LOCKED" : "OPEN"})
            </span>
            {hasNextBuffered && (
              <span className="intent-pill next-buffered" title="Buffered for next beat">
                NEXT: {nextLabel}
              </span>
            )}
          </div>
        </div>

        <div className="intent-pill-row">
          <button type="button" className="btn btn-ghost btn-sm" onClick={onToggleSubdivision}>
            半拍伴奏: {subdivisionEnabled ? "ON" : "OFF"}
          </button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onToggleMute}>
            {muted ? "Unmute SFX" : "Mute SFX"}
          </button>
        </div>
      </div>

      <div className="beat-bar-track">
        <div ref={pulseDotRef} className="beat-pulse-core" />
        <div className="beat-bar-zones">
          <div className="beat-bar-fill" ref={fillRef} data-phase="open" />
          <div className="cutoff-marker" style={{ left: `${inputPct}%` }} title="Cutoff Lock" />
          <div className="cutoff-zone" style={{ left: `${inputPct}%`, width: `${100 - inputPct}%` }} />
        </div>
        <div className="beat-bar-labels">
          <span>Input Preview Window</span>
          <span>Cutoff ({initConfig.cutoff_ms}ms · Pre-buffer Active)</span>
        </div>
      </div>
    </div>
  );
};
