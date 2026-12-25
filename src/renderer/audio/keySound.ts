// #6294: the tutor sounds the keys itself, for a keyboard that has no sound of its own (the Akai).
// Off unless he turns it on; never for the Roland, which plays itself; never on the tablet copy.
// One piano is in memory at a time: picking another lets the old one go first.
import { create } from 'zustand';
import { LivePiano } from './LivePiano';
import { PIANO_NAME } from './MidiPlayback';
import { loadPiano, pianoShortName, PianoMissing, type PianoId } from './pianoPacks';
import { pianoChoice, soundsKeys, useSettingsStore } from '../store/useSettingsStore';
import { reportEvent } from '../components/tutor/useTutorBridge';

export type KeySoundStatus = 'off' | 'loading' | 'ready' | 'missing' | 'failed';
export const useKeySound = create<{ status: KeySoundStatus; piano: PianoId | null }>(() => ({ status: 'off', piano: null }));

const NO_SOUND = import.meta.env.MODE === 'web'; // #7132: the tablet's Chrome hangs on an AudioContext

let ctx: AudioContext | null = null;
let piano: LivePiano | null = null;
let run = 0;
let loading: Promise<void> | null = null;

/** Loads this piano (or keeps it, when it is the one already in). The status says how it went. */
export function pickPiano(id: PianoId): Promise<void> {
  const now = useKeySound.getState();
  if (NO_SOUND) return Promise.resolve();
  if (now.piano === id && loading && (now.status === 'loading' || now.status === 'ready')) return loading;
  const mine = ++run;
  piano?.dispose();
  piano = null;
  useKeySound.setState({ status: 'loading', piano: id });
  loading = (async () => {
    const began = performance.now();
    try {
      ctx ??= new AudioContext({ latencyHint: 'interactive' });
      const { pack, buffers } = await loadPiano(id, ctx, () => mine !== run);
      if (mine !== run || !ctx) return;
      piano = new LivePiano(ctx, pack, buffers);
      void ctx.resume();
      useKeySound.setState({ status: 'ready' });
      const mb = [...buffers.values()].reduce((sum, b) => sum + b.length * b.numberOfChannels * 4, 0) / 1e6;
      reportEvent('piano-loaded', { piano: id, seconds: Math.round((performance.now() - began) / 100) / 10, memoryMb: Math.round(mb), sampleRate: ctx.sampleRate });
    } catch (err) {
      if (mine !== run) return;
      const status = err instanceof PianoMissing ? 'missing' : 'failed';
      console.warn(`[piano] ${id} ${status}:`, err);
      useKeySound.setState({ status });
      reportEvent('piano-failed', { piano: id, status, why: err instanceof Error ? err.message : String(err) });
    }
  })();
  return loading;
}

/** Frees the piano's memory and closes the sound device. */
export function putPianoAway(): void {
  run++;
  piano?.dispose();
  piano = null;
  loading = null;
  void ctx?.close();
  ctx = null;
  useKeySound.setState({ status: 'off', piano: null });
}

/** What to tell him when the piano he picked can't be heard; null when all is well. */
export function pianoProblem(status: KeySoundStatus, id: PianoId | null): string | null {
  if (!id || (status !== 'missing' && status !== 'failed')) return null;
  const name = pianoShortName(id);
  return status === 'missing'
    ? `The recordings for ${name} are not on this computer, so it makes no sound. Pick another piano.`
    : `${name} would not load, so it makes no sound. Pick another piano, or close the tutor and open it again.`;
}

// Key-to-sound delay: from the key's own MIDI time to when its sound leaves the computer.
let delays: number[] = [];
let flush: ReturnType<typeof setTimeout> | undefined;
function logDelay(startsAt: number, struckMs: number): void {
  const out = ctx?.getOutputTimestamp();
  if (!ctx || !out?.performanceTime || out.contextTime === undefined) return;
  delays.push(Math.round((out.performanceTime + (startsAt - out.contextTime) * 1000 - struckMs) * 10) / 10);
  clearTimeout(flush);
  const write = () => {
    const ms = [...delays].sort((a, b) => a - b);
    reportEvent('key-sound', {
      piano: useKeySound.getState().piano, keys: ms.length, half: ms[Math.floor(ms.length / 2)], most: ms[Math.floor(ms.length * 0.95)], ms: delays,
      deviceMs: Math.round((ctx?.outputLatency ?? 0) * 1000),
    });
    delays = [];
  };
  if (delays.length >= 50) write();
  else flush = setTimeout(write, 3000);
}

const sounding = (from: string) => piano !== null && soundsKeys(useSettingsStore.getState()) && !PIANO_NAME.test(from);

/** `from` is the keyboard's name; `struckMs` its event time (performance.now clock). */
export function keyDown(from: string, note: number, velocity: number, struckMs: number): void {
  if (!piano || !sounding(from)) return;
  if (ctx?.state !== 'running') void ctx?.resume();
  const at = piano.noteOn(note, velocity);
  if (at !== null) logDelay(at, struckMs);
}
export function keyUp(from: string, note: number): void {
  if (sounding(from)) piano?.noteOff(note);
}
export function keyPedal(from: string, down: boolean): void {
  if (sounding(from)) piano?.pedal(down);
}

/** "Play it for me" on the picked piano: MidiPlayer talks to this as if it were a MIDI output. */
export const pianoAsMidi = {
  send([status, note, value]: number[]): void {
    const kind = status & 0xf0;
    if (kind === 0x90 && value > 0) piano?.noteOn(note, value);
    else if (kind === 0x80 || kind === 0x90) piano?.noteOff(note);
    else if (kind === 0xb0 && note === 123) piano?.allOff();
    else if (kind === 0xb0 && note === 64) piano?.pedal(value >= 64);
  },
};

/** Follow the two settings from the start of the app. */
export function followPianoSettings(): () => void {
  if (NO_SOUND) return () => undefined;
  let last = '';
  const apply = () => {
    const s = useSettingsStore.getState();
    const want = soundsKeys(s) ? pianoChoice(s) : '';
    if (want === last) return;
    last = want;
    if (want) void pickPiano(want);
    else putPianoAway();
  };
  apply();
  return useSettingsStore.subscribe(apply);
}

/** Tests: a piano rendered without speakers (strikes = [at, seconds, note, velocity]), as mono samples. */
async function pianoProbe(id: PianoId, strikes: [number, number, number, number][], seconds: number): Promise<{ sampleRate: number; samples: number[] }> {
  const offline = new OfflineAudioContext(2, Math.ceil(seconds * 48000), 48000);
  const { pack, buffers } = await loadPiano(id, offline);
  const p = new LivePiano(offline, pack, buffers);
  const events = strikes.flatMap(([at, long, note, velocity]) => [
    { at, go: () => p.noteOn(note, velocity, at) },
    { at: at + long, go: () => p.noteOff(note, at + long) },
  ]);
  for (const e of events.sort((a, b) => a.at - b.at)) e.go();
  const out = await offline.startRendering();
  const right = out.getChannelData(1);
  return { sampleRate: out.sampleRate, samples: Array.from(out.getChannelData(0), (x, i) => Math.round((x + right[i]) * 5e4) / 1e5) };
}
if (typeof window !== 'undefined') {
  Object.assign(window, { __pianoProbe: pianoProbe, __pianoVoices: () => piano?.voices ?? 0 });
}
