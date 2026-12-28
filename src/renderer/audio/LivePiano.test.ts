import { beforeEach, describe, expect, it } from 'vitest';
import { LivePiano, MAX_SOURCES, packFiles, pickZone, roomImpulse, softClip, zoneRate, type PianoPack } from './LivePiano';

const zone = (file: string, lo: number, hi: number, key = lo) => ({ file, lo, hi, key });
const PACK: PianoPack = {
  id: 'test', name: 'Test', credit: '', track: 40, release: 0.5,
  layers: [
    { top: 60, zones: [zone('soft-low', 21, 59, 48), zone('soft-high', 60, 100, 72)] },
    { top: 127, zones: [zone('loud-low', 21, 59, 48), zone('loud-high', 60, 100, 72)] },
  ],
};

interface FakeSource { buffer: { name: string }; started: number | null; stopped: number | null; onended: (() => void) | null }

/** Just enough of an AudioContext to record what was scheduled. */
function fakeContext() {
  const sources: FakeSource[] = [];
  const filters: { frequency: { value: number } }[] = [];
  const node = (extra = {}) => ({ connect: () => undefined, disconnect: () => undefined, ...extra });
  const ctx = {
    currentTime: 0,
    sampleRate: 48000,
    destination: node(),
    createGain: () => node({ gain: { value: 1, setValueAtTime: () => undefined, setTargetAtTime: () => undefined } }),
    createConvolver: () => node({ normalize: true, buffer: null }),
    createWaveShaper: () => node({ curve: null }),
    createBuffer: () => ({ copyToChannel: () => undefined }),
    createBiquadFilter: () => {
      const f = node({ type: '', frequency: { value: 0 }, Q: { value: 0 } }) as unknown as { frequency: { value: number } };
      filters.push(f);
      return f;
    },
    createBufferSource: () => {
      const s = node({
        buffer: null, playbackRate: { value: 1 }, onended: null, started: null, stopped: null,
      }) as unknown as FakeSource & { start: (at: number) => void; stop: (at?: number) => void };
      s.start = (at) => { s.started = at; };
      s.stop = (at = 0) => { s.stopped = at; };
      sources.push(s);
      return s;
    },
  };
  return { ctx: ctx as unknown as BaseAudioContext, sources, filters, setTime: (t: number) => { ctx.currentTime = t; } };
}

const buffers = (pack: PianoPack) =>
  new Map(packFiles(pack).map((f) => [f, { name: f } as unknown as AudioBuffer]));

describe('choosing a recording', () => {
  it('takes the loudness level by velocity, edges included', () => {
    expect(pickZone(PACK, 48, 60)?.file).toBe('soft-low');
    expect(pickZone(PACK, 48, 61)?.file).toBe('loud-low');
    expect(pickZone(PACK, 48, 0)?.file).toBe('soft-low');
    expect(pickZone(PACK, 48, 200)?.file).toBe('loud-low');
  });
  it('takes the nearest recording for a note outside every range, and null with none', () => {
    expect(pickZone(PACK, 108, 100)?.file).toBe('loud-high');
    expect(pickZone(PACK, 5, 100)?.file).toBe('loud-low');
    expect(pickZone({ ...PACK, layers: [{ top: 127, zones: [] }] }, 60, 100)).toBeNull();
  });
  it('shifts pitch by key and cents', () => {
    expect(zoneRate(zone('a', 0, 127, 60), 72)).toBeCloseTo(2);
    expect(zoneRate({ ...zone('a', 0, 127, 60), tune: -100 }, 61)).toBeCloseTo(1);
  });
});

describe('sound shaping', () => {
  it('soft clip is straight to 0.7, always rises, never passes 1', () => {
    expect(softClip(0.7)).toBe(0.7);
    expect(softClip(-0.5)).toBe(-0.5);
    let last = -1.01;
    for (let x = -4; x <= 4; x += 0.05) {
      const y = softClip(x);
      expect(y).toBeGreaterThanOrEqual(last);
      expect(Math.abs(y)).toBeLessThanOrEqual(1);
      last = y;
    }
  });
  it('the room is the same every time, with unit energy and a silent start', () => {
    const [l, r] = roomImpulse(8000);
    expect(roomImpulse(8000)[0]).toEqual(l);
    expect(l.reduce((s, x) => s + x * x, 0)).toBeCloseTo(1, 3);
    expect(r.slice(0, 90).every((x) => x === 0)).toBe(true);
  });
});

describe('playing', () => {
  let fake: ReturnType<typeof fakeContext>;
  let piano: LivePiano;
  beforeEach(() => {
    fake = fakeContext();
    piano = new LivePiano(fake.ctx, PACK, buffers(PACK));
  });

  it('starts at once and stops after the key comes up', () => {
    expect(piano.noteOn(60, 100)).toBe(0);
    expect(fake.sources[0]).toMatchObject({ buffer: { name: 'loud-high' }, started: 0, stopped: null });
    fake.setTime(1);
    piano.noteOff(60);
    expect(piano.voices).toBe(0);
    expect(fake.sources[0].stopped).toBeCloseTo(1.75);
  });
  it('the pedal keeps a note until it lifts; a key still down keeps sounding', () => {
    piano.pedal(true);
    piano.noteOn(60, 100);
    piano.noteOn(64, 100);
    piano.noteOff(60);
    expect(piano.voices).toBe(2);
    piano.pedal(false);
    expect(fake.sources.map((s) => s.stopped !== null)).toEqual([true, false]);
    expect(piano.voices).toBe(1);
  });
  it('a second strike fades the first instead of doubling, also under the pedal', () => {
    piano.pedal(true);
    piano.noteOn(60, 100);
    piano.noteOff(60);
    piano.noteOn(60, 50, 2);
    expect(fake.sources[0].stopped).toBeGreaterThan(2);
    expect(piano.voices).toBe(1);
  });
  it('the hammer noise comes with the key, not with the pedal', () => {
    const pack = { ...PACK, keyUp: { track: 30, gain: -30, zones: [zone('up', 0, 127, 60)] } };
    const p = new LivePiano(fake.ctx, pack, buffers(pack));
    p.pedal(true);
    p.noteOn(60, 100);
    p.noteOff(60);
    expect(fake.sources.map((s) => s.buffer.name)).toEqual(['loud-high', 'up']);
    p.pedal(false);
    expect(fake.sources).toHaveLength(2);
  });
  it('past the cap it fades a note that is already dying before one he holds', () => {
    for (let i = 0; i < MAX_SOURCES; i++) piano.noteOn(21 + i, 100);
    piano.noteOff(40);
    const releasedStop = fake.sources[19].stopped;
    piano.noteOn(90, 100, 0.1);
    expect(fake.sources[19].stopped).not.toBe(releasedStop);
    expect(fake.sources[0].stopped).toBeNull();
  });
  it('everything off, and a finished source is forgotten', () => {
    piano.noteOn(60, 100);
    piano.noteOn(62, 100);
    fake.sources[0].onended?.();
    expect(piano.voices).toBe(1);
    piano.allOff();
    expect(piano.voices).toBe(0);
  });
  it('makes no sound without a recording, or once put away', () => {
    expect(new LivePiano(fake.ctx, PACK, new Map()).noteOn(60, 100)).toBeNull();
    piano.noteOn(60, 100);
    piano.dispose();
    expect(fake.sources[0].stopped).not.toBeNull();
    expect(piano.noteOn(60, 100)).toBeNull();
  });
  it('darkens soft notes only on a piano recorded at one loudness', () => {
    piano.noteOn(60, 30);
    expect(fake.filters).toHaveLength(0);
    const dull = new LivePiano(fake.ctx, { ...PACK, dull: true }, buffers(PACK));
    dull.noteOn(60, 30);
    dull.noteOn(62, 110);
    expect(fake.filters[0].frequency.value).toBeLessThan(fake.filters[1].frequency.value);
  });
});
