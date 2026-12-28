// #6294: a sampled piano for keys played live, with the least delay we can get. Raw Web Audio, not
// Tone.js, and no compressor (its look-ahead adds 6 ms). Works on an OfflineAudioContext too, so tests
// can render and measure it without a speaker.

export interface PianoZone {
  lo: number;
  hi: number;
  /** The note the recording is. */
  key: number;
  file: string;
  /** Cents to add. */
  tune?: number;
  /** dB. */
  gain?: number;
}

export interface PianoLayer {
  /** The highest velocity this loudness level serves. */
  top: number;
  zones: PianoZone[];
}

export interface PianoPack {
  id: string;
  name: string;
  credit: string;
  /** dB, so the pianos are equally loud. */
  gain?: number;
  /** Velocity to loudness: dB = track * log10(velocity / 127). */
  track: number;
  /** Seconds a note takes to die once the key is up. */
  release: number;
  /** Recorded at one loudness only: soft notes are made darker as well as quieter. */
  dull?: boolean;
  /** By `top`, lowest first; the last one is 127. */
  layers: PianoLayer[];
  /** The hammer falling back when a key comes up. */
  keyUp?: { track: number; gain: number; zones: PianoZone[] };
}

export const MAX_SOURCES = 48;
const ROOM_DB = -17;
const HEADROOM = 0.5;

const clampVelocity = (v: number) => Math.max(1, Math.min(127, v));
const db = (x: number) => 10 ** (x / 20);

export function packFiles(pack: PianoPack): string[] {
  const zones = [...pack.layers.flatMap((l) => l.zones), ...(pack.keyUp?.zones ?? [])];
  return [...new Set(zones.map((z) => z.file))];
}

function nearestZone(zones: PianoZone[], note: number): PianoZone | null {
  const away = (z: PianoZone) => (note < z.lo ? z.lo - note : note > z.hi ? note - z.hi : 0);
  return zones.reduce<PianoZone | null>((best, z) => (best && away(best) <= away(z) ? best : z), null);
}

export function pickZone(pack: PianoPack, note: number, velocity: number): PianoZone | null {
  const v = clampVelocity(velocity);
  const layer = pack.layers.find((l) => v <= l.top) ?? pack.layers[pack.layers.length - 1];
  return layer ? nearestZone(layer.zones, note) : null;
}

export const zoneRate = (zone: PianoZone, note: number) => 2 ** ((note - zone.key + (zone.tune ?? 0) / 100) / 12);

export const velocityDb = (track: number, velocity: number) => track * Math.log10(clampVelocity(velocity) / 127);

/** Straight up to 0.7, then bends smoothly and never passes 1. */
export function softClip(x: number): number {
  const a = Math.abs(x);
  return a <= 0.7 ? x : Math.sign(x) * (0.7 + 0.3 * Math.tanh((a - 0.7) / 0.3));
}

/** A small room: the same noise every time, dying away, with the lows and the hiss taken off. */
export function roomImpulse(sampleRate: number, seconds = 1.2): [Float32Array<ArrayBuffer>, Float32Array<ArrayBuffer>] {
  const n = Math.floor(sampleRate * seconds);
  let seed = 6294;
  const random = () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 2 ** 31 - 1;
  };
  const lowPass = 1 - Math.exp((-2 * Math.PI * 5000) / sampleRate);
  const lowCut = 1 - Math.exp((-2 * Math.PI * 180) / sampleRate);
  const quiet = Math.floor(0.012 * sampleRate);
  const channel = () => {
    const out = new Float32Array(n);
    let smooth = 0;
    let low = 0;
    let energy = 0;
    for (let i = 0; i < n; i++) {
      const x = i < quiet ? 0 : random() * Math.exp((-6.9 * i) / n);
      smooth += lowPass * (x - smooth);
      low += lowCut * (smooth - low);
      out[i] = smooth - low;
      energy += out[i] ** 2;
    }
    const scale = energy > 0 ? 1 / Math.sqrt(energy) : 0;
    for (let i = 0; i < n; i++) out[i] *= scale;
    return out;
  };
  return [channel(), channel()];
}

interface Voice {
  note: number;
  velocity: number;
  source: AudioBufferSourceNode;
  gain: GainNode;
  nodes: AudioNode[];
  /** held: key down; ringing: key up, pedal down; dying: fading out. */
  state: 'held' | 'ringing' | 'dying';
}

export class LivePiano {
  private readonly master: GainNode;
  private readonly graph: AudioNode[];
  /** Every source still alive, oldest first. */
  private alive: Voice[] = [];
  private pedalDown = false;
  private gone = false;

  constructor(
    private readonly ctx: BaseAudioContext,
    readonly pack: PianoPack,
    private buffers: Map<string, AudioBuffer>,
    out: AudioNode = ctx.destination,
  ) {
    this.master = ctx.createGain();
    this.master.gain.value = db(pack.gain ?? 0) * HEADROOM;
    const room = ctx.createConvolver();
    room.normalize = false; // before the buffer, or it is ignored
    const [left, right] = roomImpulse(ctx.sampleRate);
    const impulse = ctx.createBuffer(2, left.length, ctx.sampleRate);
    impulse.copyToChannel(left, 0);
    impulse.copyToChannel(right, 1);
    room.buffer = impulse;
    const wet = ctx.createGain();
    wet.gain.value = db(ROOM_DB);
    const clip = ctx.createWaveShaper();
    // The curve only covers -1..1, so squeeze -4..4 into it.
    const span = 4;
    const into = ctx.createGain();
    into.gain.value = 1 / span;
    const points = 8193;
    clip.curve = Float32Array.from({ length: points }, (_, i) => softClip(((i / (points - 1)) * 2 - 1) * span));
    this.master.connect(into);
    this.master.connect(room);
    room.connect(wet);
    wet.connect(into);
    into.connect(clip);
    clip.connect(out);
    this.graph = [this.master, room, wet, into, clip];
  }

  /** Notes held or ringing under the pedal (not the ones fading out). */
  get voices(): number {
    return this.alive.filter((v) => v.state !== 'dying').length;
  }

  /** Strikes a note; returns when it starts, or null when there is no recording for it. */
  noteOn(note: number, velocity: number, at = this.ctx.currentTime): number | null {
    if (this.gone) return null;
    const zone = pickZone(this.pack, note, velocity);
    const buffer = zone && this.buffers.get(zone.file);
    if (!zone || !buffer) return null;
    for (const v of this.alive) if (v.note === note && v.state !== 'dying') this.fade(v, at, 0.03);
    this.makeRoom(at);
    const level = db(velocityDb(this.pack.track, velocity) + (zone.gain ?? 0));
    const cutoff = this.pack.dull ? Math.min(20000, 1500 * 2 ** ((clampVelocity(velocity) / 127) * 4)) : null;
    const voice = this.start(buffer, zoneRate(zone, note), level, at, cutoff);
    this.alive.push(voice);
    voice.note = note;
    voice.velocity = velocity;
    return at;
  }

  noteOff(note: number, at = this.ctx.currentTime): void {
    for (const v of this.alive) {
      if (v.note !== note || v.state !== 'held') continue;
      this.hammer(v, at);
      if (this.pedalDown) v.state = 'ringing';
      else this.fade(v, at, this.pack.release / 5);
    }
  }

  pedal(down: boolean, at = this.ctx.currentTime): void {
    this.pedalDown = down;
    if (down) return;
    for (const v of this.alive) if (v.state === 'ringing') this.fade(v, at, this.pack.release / 5);
  }

  allOff(at = this.ctx.currentTime): void {
    this.pedalDown = false;
    for (const v of this.alive) if (v.state !== 'dying') this.fade(v, at, 0.05);
  }

  /** Silence and let go of everything, so the recordings' memory can be freed. */
  dispose(): void {
    this.gone = true;
    for (const v of [...this.alive]) {
      v.source.onended = null;
      v.source.stop();
      this.drop(v);
    }
    for (const node of this.graph) node.disconnect();
    this.buffers = new Map();
  }

  private start(buffer: AudioBuffer, rate: number, level: number, at: number, cutoff: number | null): Voice {
    const source = this.ctx.createBufferSource();
    source.buffer = buffer;
    source.playbackRate.value = rate;
    const gain = this.ctx.createGain();
    gain.gain.setValueAtTime(level, at);
    const nodes: AudioNode[] = [source, gain];
    if (cutoff === null) {
      source.connect(gain);
    } else {
      const filter = this.ctx.createBiquadFilter();
      filter.type = 'lowpass';
      filter.frequency.value = cutoff;
      filter.Q.value = -3; // dB for a low-pass: no bump at the cutoff
      source.connect(filter);
      filter.connect(gain);
      nodes.push(filter);
    }
    gain.connect(this.master);
    const voice: Voice = { note: -1, velocity: 0, source, gain, nodes, state: 'held' };
    source.onended = () => this.drop(voice);
    source.start(at);
    return voice;
  }

  private hammer(v: Voice, at: number): void {
    const up = this.pack.keyUp;
    const zone = up && nearestZone(up.zones, v.note);
    const buffer = zone && this.buffers.get(zone.file);
    if (!up || !zone || !buffer) return;
    this.start(buffer, zoneRate(zone, v.note), db(up.gain + velocityDb(up.track, v.velocity) + (zone.gain ?? 0)), at, null);
  }

  private fade(v: Voice, at: number, timeConstant: number): void {
    v.state = 'dying';
    v.gain.gain.setTargetAtTime(0, at, timeConstant);
    v.source.stop(at + timeConstant * 7.5);
  }

  private makeRoom(at: number): void {
    if (this.alive.length < MAX_SOURCES) return;
    const oldest = (state: Voice['state']) => this.alive.find((v) => v.state === state);
    const v = oldest('dying') ?? oldest('ringing') ?? oldest('held');
    if (!v) return;
    this.fade(v, at, 0.01);
    this.alive = this.alive.filter((x) => x !== v); // still heard for a moment, no longer counted
  }

  private drop(v: Voice): void {
    for (const node of v.nodes) node.disconnect();
    this.alive = this.alive.filter((x) => x !== v);
  }
}
