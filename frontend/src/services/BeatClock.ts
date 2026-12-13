export interface BeatAudioCues {
  explosion?: boolean;
  imminentBomb?: boolean;
}

export class BeatClock {
  private audioCtx: AudioContext | null = null;
  private hatNoiseBuffer: AudioBuffer | null = null;
  private scheduledHatSource: AudioBufferSourceNode | null = null;
  private muted = false;
  private subdivisionEnabled = true;
  private volume = 0.5;
  private bpm = 70;
  private cutoffMs = 120;
  private beatStartPerfMs = 0;
  private lastDangerWarningPerfMs = 0;
  private cutoffTimer: number | null = null;

  configure(bpm: number, cutoffMs: number): void {
    this.bpm = Math.max(30, bpm);
    this.cutoffMs = Math.max(20, cutoffMs);
  }

  unlockAudio(): void {
    if (typeof window === "undefined") return;
    if (!this.audioCtx) {
      const Ctx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (Ctx) {
        this.audioCtx = new Ctx();
      }
    }
    if (this.audioCtx && this.audioCtx.state === "suspended") {
      this.audioCtx.resume().catch(() => {});
    }
  }

  setMuted(muted: boolean): void {
    this.muted = muted;
  }

  isMuted(): boolean {
    return this.muted;
  }

  setSubdivisionEnabled(enabled: boolean): void {
    this.subdivisionEnabled = enabled;
    if (!enabled) {
      this.cancelScheduledHat();
    }
  }

  isSubdivisionEnabled(): boolean {
    return this.subdivisionEnabled;
  }

  setVolume(volume: number): void {
    this.volume = Math.max(0, Math.min(1, volume));
  }

  getBeatPeriodMs(): number {
    return 60000 / this.bpm;
  }

  getInputWindowMs(): number {
    const period = this.getBeatPeriodMs();
    return Math.max(40, period - Math.min(period * 0.5, this.cutoffMs));
  }

  getPhaseProgress(nowPerfMs: number = performance.now()): number {
    if (this.beatStartPerfMs <= 0) return 0;
    const elapsed = nowPerfMs - this.beatStartPerfMs;
    return Math.max(0, Math.min(1, elapsed / this.getBeatPeriodMs()));
  }

  onCountdownBeat(count: number): void {
    this.clearCutoffTimer();
    this.beatStartPerfMs = performance.now();
    this.playCountdownBeep(count);
    this.scheduleSubdivisionHat();
  }

  onBeatReceived(
    turn: number,
    onCutoffLock: (lockedTurn: number) => void,
    cues?: BeatAudioCues
  ): void {
    this.clearCutoffTimer();
    this.beatStartPerfMs = performance.now();
    this.playDownbeatAudio(cues);
    this.scheduleSubdivisionHat();

    const inputWindowMs = this.getInputWindowMs();
    this.cutoffTimer = window.setTimeout(() => {
      this.cutoffTimer = null;
      onCutoffLock(turn);
    }, inputWindowMs);
  }

  onSpectatorBeat(cues?: BeatAudioCues): void {
    this.clearCutoffTimer();
    this.beatStartPerfMs = performance.now();
    this.playDownbeatAudio(cues);
    this.scheduleSubdivisionHat();
  }

  private playDownbeatAudio(cues?: BeatAudioCues): void {
    const hasExplosion = Boolean(cues?.explosion);
    const hasImminent = Boolean(cues?.imminentBomb);
    this.playBeatPulse(hasExplosion);
    if (hasExplosion) {
      this.playExplosion();
    }
    if (hasImminent) {
      this.playFuseWarning();
    }
  }

  private getOrCreateHatBuffer(ctx: AudioContext): AudioBuffer {
    if (this.hatNoiseBuffer && this.hatNoiseBuffer.sampleRate === ctx.sampleRate) {
      return this.hatNoiseBuffer;
    }
    const duration = 0.04;
    const length = Math.floor(ctx.sampleRate * duration);
    const buffer = ctx.createBuffer(1, length, ctx.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < length; i++) {
      data[i] = Math.random() * 2 - 1;
    }
    this.hatNoiseBuffer = buffer;
    return buffer;
  }

  private cancelScheduledHat(): void {
    if (this.scheduledHatSource) {
      try {
        this.scheduledHatSource.stop();
      } catch {
        // Ignore if already stopped
      }
      try {
        this.scheduledHatSource.disconnect();
      } catch {
        // Ignore disconnect error
      }
      this.scheduledHatSource = null;
    }
  }

  private scheduleSubdivisionHat(): void {
    this.cancelScheduledHat();
    if (!this.subdivisionEnabled || this.muted || !this.audioCtx || this.audioCtx.state !== "running") {
      return;
    }

    const ctx = this.audioCtx;
    const halfBeatSec = (this.getBeatPeriodMs() * 0.5) / 1000;
    const targetTime = ctx.currentTime + halfBeatSec;

    const source = ctx.createBufferSource();
    source.buffer = this.getOrCreateHatBuffer(ctx);

    const filter = ctx.createBiquadFilter();
    filter.type = "highpass";
    filter.frequency.setValueAtTime(7500, targetTime);

    const gain = ctx.createGain();
    gain.gain.setValueAtTime(0.0001, targetTime);
    gain.gain.linearRampToValueAtTime(0.08 * this.volume, targetTime + 0.003);
    gain.gain.exponentialRampToValueAtTime(0.0001, targetTime + 0.032);

    source.connect(filter);
    filter.connect(gain);
    gain.connect(ctx.destination);

    source.onended = () => {
      if (this.scheduledHatSource === source) {
        this.scheduledHatSource = null;
      }
    };

    source.start(targetTime);
    source.stop(targetTime + 0.035);
    this.scheduledHatSource = source;
  }

  clearCutoffTimer(): void {
    if (this.cutoffTimer !== null) {
      window.clearTimeout(this.cutoffTimer);
      this.cutoffTimer = null;
    }
    this.cancelScheduledHat();
  }

  playBeatPulse(isExplosionBeat: boolean): void {
    if (this.muted || !this.audioCtx || this.audioCtx.state !== "running") return;
    const ctx = this.audioCtx;
    const now = ctx.currentTime;

    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(isExplosionBeat ? 175 : 340, now);
    osc.frequency.exponentialRampToValueAtTime(isExplosionBeat ? 48 : 140, now + 0.085);

    const peak = (isExplosionBeat ? 0.4 : 0.22) * this.volume;
    gain.gain.setValueAtTime(peak, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.095);

    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.1);
  }

  playFuseWarning(): void {
    if (this.muted || !this.audioCtx || this.audioCtx.state !== "running") return;
    const ctx = this.audioCtx;
    const now = ctx.currentTime;
    [0, 0.07].forEach((offset, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      const t0 = now + offset;
      osc.frequency.setValueAtTime(idx === 0 ? 980 : 1240, t0);
      gain.gain.setValueAtTime(0.11 * this.volume, t0);
      gain.gain.exponentialRampToValueAtTime(0.001, t0 + 0.055);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(t0);
      osc.stop(t0 + 0.06);
    });
  }

  playCautionWarning(): void {
    if (this.muted || !this.audioCtx || this.audioCtx.state !== "running") return;
    const nowPerf = performance.now();
    if (nowPerf - this.lastDangerWarningPerfMs < 140) return;
    this.lastDangerWarningPerfMs = nowPerf;

    const ctx = this.audioCtx;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(560, now);
    osc.frequency.exponentialRampToValueAtTime(480, now + 0.065);
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.linearRampToValueAtTime(0.11 * this.volume, now + 0.006);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.07);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.075);
  }

  playDangerWarning(): void {
    if (this.muted || !this.audioCtx || this.audioCtx.state !== "running") return;
    const nowPerf = performance.now();
    if (nowPerf - this.lastDangerWarningPerfMs < 110) return;
    this.lastDangerWarningPerfMs = nowPerf;

    const ctx = this.audioCtx;
    const now = ctx.currentTime;
    [0, 0.085].forEach((offset, idx) => {
      const osc = ctx.createOscillator();
      const filter = ctx.createBiquadFilter();
      const gain = ctx.createGain();
      const t0 = now + offset;

      osc.type = "sawtooth";
      osc.frequency.setValueAtTime(idx === 0 ? 860 : 640, t0);
      osc.frequency.exponentialRampToValueAtTime(idx === 0 ? 740 : 540, t0 + 0.065);

      filter.type = "lowpass";
      filter.frequency.setValueAtTime(2200, t0);

      gain.gain.setValueAtTime(0.0001, t0);
      gain.gain.linearRampToValueAtTime(0.24 * this.volume, t0 + 0.006);
      gain.gain.exponentialRampToValueAtTime(0.001, t0 + 0.07);

      osc.connect(filter);
      filter.connect(gain);
      gain.connect(ctx.destination);
      osc.start(t0);
      osc.stop(t0 + 0.075);
    });
  }

  playCountdownBeep(count: number): void {
    if (this.muted || !this.audioCtx || this.audioCtx.state !== "running") return;
    const ctx = this.audioCtx;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "triangle";
    const freq = count <= 1 ? 660 : 440;
    osc.frequency.setValueAtTime(freq, now);
    gain.gain.setValueAtTime(0.24 * this.volume, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.14);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.15);
  }

  playFightCue(): void {
    if (this.muted || !this.audioCtx || this.audioCtx.state !== "running") return;
    const ctx = this.audioCtx;
    const now = ctx.currentTime;
    [523.25, 659.25, 783.99].forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "triangle";
      const t0 = now + idx * 0.035;
      osc.frequency.setValueAtTime(freq, t0);
      gain.gain.setValueAtTime(0.16 * this.volume, t0);
      gain.gain.exponentialRampToValueAtTime(0.001, t0 + 0.14);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(t0);
      osc.stop(t0 + 0.15);
    });
  }

  playBombPlant(): void {
    if (this.muted || !this.audioCtx || this.audioCtx.state !== "running") return;
    const ctx = this.audioCtx;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(240, now);
    osc.frequency.exponentialRampToValueAtTime(120, now + 0.08);
    gain.gain.setValueAtTime(0.18 * this.volume, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.09);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.095);
  }

  playExplosion(): void {
    if (this.muted || !this.audioCtx || this.audioCtx.state !== "running") return;
    const ctx = this.audioCtx;
    const now = ctx.currentTime;
    const duration = 0.22;
    const bufferSize = Math.floor(ctx.sampleRate * duration);
    const buffer = ctx.createBuffer(1, bufferSize, ctx.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < bufferSize; i++) {
      data[i] = (Math.random() * 2 - 1) * (1 - i / bufferSize);
    }

    const noise = ctx.createBufferSource();
    noise.buffer = buffer;

    const filter = ctx.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.setValueAtTime(750, now);
    filter.frequency.exponentialRampToValueAtTime(120, now + duration);

    const gain = ctx.createGain();
    gain.gain.setValueAtTime(0.32 * this.volume, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + duration);

    noise.connect(filter);
    filter.connect(gain);
    gain.connect(ctx.destination);
    noise.start(now);
  }
}
