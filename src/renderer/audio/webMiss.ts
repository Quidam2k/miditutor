// Native Web Audio "miss" sound for the tablet web build (no Tone.js).

export type WebMissSpec = {
  db: number; seconds: number;
  noise: { hz: number; q: number; db: number; decay: number } | null;
  tones: readonly { hz: number; endHz: number; db: number; decay: number; at: number; type: 'square' | 'sine' | 'triangle' }[];
  lowCutHz: number;
};

let ctx: AudioContext | null = null;
let failed = false;
let noiseBuf: AudioBuffer | null = null;
let shaperCurve: Float32Array<ArrayBuffer> | null = null;

const dbToGain = (db: number): number => 10 ** (db / 20);

function getCurve(): Float32Array<ArrayBuffer> {
  if (shaperCurve) return shaperCurve;
  const n = 2048;
  const curve = new Float32Array(new ArrayBuffer(n * 4));
  for (let i = 0; i < n; i++) curve[i] = Math.tanh((i / (n - 1)) * 2 - 1);
  shaperCurve = curve;
  return curve;
}

function getNoise(c: AudioContext): AudioBuffer {
  if (noiseBuf) return noiseBuf;
  const len = Math.max(1, Math.floor(c.sampleRate * 0.5));
  const buf = c.createBuffer(1, len, c.sampleRate);
  const data = buf.getChannelData(0);
  for (let i = 0; i < len; i++) data[i] = Math.random() * 2 - 1;
  noiseBuf = buf;
  return buf;
}

function envelope(c: AudioContext, at: number, peakDb: number, decay: number): GainNode {
  const g = c.createGain();
  g.gain.setValueAtTime(0, at);
  g.gain.linearRampToValueAtTime(dbToGain(peakDb), at + 0.001);
  g.gain.exponentialRampToValueAtTime(0.0001, at + decay);
  return g;
}

export function webMissState(): string {
  if (ctx) return ctx.state;
  return failed ? 'failed' : 'none';
}

export async function playWebMiss(
  spec: WebMissSpec,
  volumeDb: number | null,
  blocked: () => boolean,
): Promise<string> {
  if (volumeDb === null) return 'muted';
  if (!ctx) {
    if (failed) return 'error';
    // Must run before construction: a USB audio device can hang `new AudioContext()`.
    if (blocked()) return 'blocked';
    try {
      ctx = new AudioContext({ latencyHint: 'interactive' });
    } catch (err) {
      failed = true;
      console.warn('[miss/web]', err);
      return 'error';
    }
  } else if (blocked()) {
    return 'blocked';
  }
  const c = ctx;
  try {
    if (c.state !== 'running') {
      try {
        await c.resume();
      } catch {
        return c.state;
      }
    }
    const out = c.createGain();
    out.gain.value = dbToGain(spec.db + volumeDb);
    const shaper = c.createWaveShaper();
    shaper.curve = getCurve();
    shaper.oversample = 'none';
    out.connect(shaper);
    shaper.connect(c.destination);

    const now = c.currentTime;
    for (const t of spec.tones) {
      const at0 = now + 0.01 + t.at;
      const osc = c.createOscillator();
      osc.type = t.type;
      osc.frequency.setValueAtTime(t.hz, at0);
      osc.frequency.exponentialRampToValueAtTime(t.endHz, at0 + t.decay);
      const env = envelope(c, at0, t.db, t.decay);
      const hp = c.createBiquadFilter();
      hp.type = 'highpass';
      hp.frequency.value = spec.lowCutHz;
      osc.connect(env);
      env.connect(hp);
      hp.connect(out);
      osc.start(at0);
      osc.stop(at0 + t.decay + 0.05);
    }

    const n = spec.noise;
    if (n) {
      const at0 = now + 0.01;
      const src = c.createBufferSource();
      src.buffer = getNoise(c);
      const env = envelope(c, at0, n.db, n.decay);
      const bp = c.createBiquadFilter();
      bp.type = 'bandpass';
      bp.frequency.value = n.hz;
      bp.Q.value = n.q;
      src.connect(env);
      env.connect(bp);
      bp.connect(out);
      src.start(at0);
      src.stop(at0 + n.decay + 0.05);
    }
    return c.state;
  } catch (err) {
    console.warn('[miss/web]', err);
    return 'error';
  }
}
