import { create } from 'zustand';
import { MidiDevice, MidiNoteEvent, MidiLogEntry } from '../types/midi';
import { pauseHolds } from '../engine/Pause';
import { midiNumberToPitch, pitchToDisplayName } from '../engine/MusicTheory';

const MAX_LOG = 200;
let logId = 0;

interface IngestArgs {
  kind: 'noteon' | 'noteoff';
  note: number;
  velocity: number;
  channel: number;
  source: 'hardware' | 'virtual' | 'inject';
  timestamp?: number;
}

interface MidiState {
  connected: boolean;
  devices: MidiDevice[];
  activeDevice: MidiDevice | null;
  lastNoteOn: MidiNoteEvent | null;
  noteLog: MidiLogEntry[];
  enabled: boolean;
  error: string | null;
  /** Sustain pedal (CC64) down. */
  pedal: boolean;
  /** Keys physically held down right now. */
  held: ReadonlySet<number>;
  /** Keys released while the pedal is down: still ringing until it lifts. */
  pedalRinging: ReadonlySet<number>;
  /** #5948: when Pause was pressed (ms), null when not paused. */
  pausedAt: number | null;
  /** #8214: who paused: 'you' (the button, or the app) or 'tablet' (the tablet tutor is being played). */
  pauseBy: 'you' | 'tablet' | null;
  /** #8214: he pressed Resume during a tablet pause, so the tablet leaves him alone until it goes quiet. */
  tabletDeclined: boolean;

  /** byHand = his own Resume press (it overrides a tablet pause until the tablet goes quiet). */
  setPaused: (on: boolean, byHand?: boolean) => void;
  /** #8214: the tablet tutor is (still) hearing notes, or has gone quiet. Re-sent every 3 s while on. */
  setTabletQuiet: (on: boolean) => void;
  setConnected: (connected: boolean) => void;
  setDevices: (devices: MidiDevice[]) => void;
  setActiveDevice: (device: MidiDevice | null) => void;
  setLastNoteOn: (event: MidiNoteEvent) => void;
  // Single ingestion path for every note event, hardware or virtual keyboard:
  // appends to the monitor log and, on note-on, drives the exercise engine.
  ingestNote: (args: IngestArgs) => void;
  clearLog: () => void;
  setPedal: (down: boolean) => void;
  /** #8256: the keyboard went away: no key is still held and the pedal is up (its note-offs never came). */
  releaseAll: () => void;
  setEnabled: (enabled: boolean) => void;
  setError: (error: string | null) => void;
}

export const useMidiStore = create<MidiState>((set) => ({
  connected: false,
  devices: [],
  activeDevice: null,
  lastNoteOn: null,
  noteLog: [],
  enabled: false,
  error: null,
  pedal: false,
  held: new Set<number>(),
  pedalRinging: new Set<number>(),
  pausedAt: null,
  pauseBy: null,
  tabletDeclined: false,

  setPaused: (on, byHand = false) => set((state) => {
    if (on) return state.pausedAt === null ? { pausedAt: Date.now(), pauseBy: 'you' } : {};
    if (state.pausedAt === null) return {};
    return { pausedAt: null, pauseBy: null, tabletDeclined: state.tabletDeclined || (byHand && state.pauseBy === 'tablet') };
  }),
  // Never overrides his own Pause; refreshing pausedAt each poll keeps the 10-minute cap from letting go mid-session.
  setTabletQuiet: (on) => set((state) => {
    if (!on) return state.pauseBy === 'tablet' ? { pausedAt: null, pauseBy: null, tabletDeclined: false } : { tabletDeclined: false };
    if (state.tabletDeclined || (state.pausedAt !== null && state.pauseBy !== 'tablet')) return {};
    return { pausedAt: Date.now(), pauseBy: 'tablet' };
  }),
  setConnected: (connected) => set({ connected }),
  setDevices: (devices) => set({ devices }),
  setActiveDevice: (device) => set({ activeDevice: device, connected: device !== null }),
  setLastNoteOn: (event) => set({ lastNoteOn: event }),

  ingestNote: ({ kind, note, velocity, channel, source, timestamp }) =>
    set((state) => {
      const ts = timestamp ?? Date.now();
      const entry: MidiLogEntry = {
        id: ++logId,
        kind,
        note,
        noteName: pitchToDisplayName(midiNumberToPitch(note)),
        velocity,
        channel,
        source,
        timestamp: ts,
      };
      const noteLog = [entry, ...state.noteLog].slice(0, MAX_LOG);
      const held = new Set(state.held);
      const pedalRinging = new Set(state.pedalRinging);
      if (kind === 'noteon') {
        // #5948: paused, his note is logged (the tutor feed and recorder still see him playing) but
        // nothing judges it: no held key, no lastNoteOn. A pause that ran out lets go here too.
        if (state.pausedAt !== null) {
          if (pauseHolds(state.pausedAt, Date.now())) return { noteLog };
          return { noteLog, pausedAt: null, pauseBy: null, held: new Set(state.held).add(note), pedalRinging, lastNoteOn: { note, velocity, timestamp: ts } };
        }
        held.add(note);
        pedalRinging.delete(note);
        return { noteLog, held, pedalRinging, lastNoteOn: { note, velocity, timestamp: ts } };
      }
      held.delete(note);
      if (state.pedal) pedalRinging.add(note);
      return { noteLog, held, pedalRinging };
    }),

  setPedal: (down) =>
    set((state) => (down === state.pedal ? {} : { pedal: down, pedalRinging: down ? state.pedalRinging : new Set<number>() })),

  releaseAll: () => set({ held: new Set<number>(), pedalRinging: new Set<number>(), pedal: false }),

  clearLog: () => set({ noteLog: [] }),
  setEnabled: (enabled) => set({ enabled }),
  setError: (error) => set({ error }),
}));
