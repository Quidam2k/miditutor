// #5381: "Play it for me" through his piano itself, over USB MIDI, instead of the app's sound.
// Sends are just in time: each chord's note-ons go out when its step starts (the ScoreView step
// timer), and each note-off is a plain timer we can clear. Nothing is sent ahead with a MIDI
// timestamp, because Stop could not take back a send the port already holds (Karen, asg 15873).
// Stop clears the timers, lets go of every note we hold, then All Notes Off and sustain off.

/** The one thing we need from a Web MIDI output, so tests can hand in a fake. */
export interface MidiOut {
  send(data: number[]): void;
}

/** How hard our notes strike: a mid mezzo-forte, so the piano doesn't shout over him. */
export const PLAY_VELOCITY = 80;
/** A note-on from his piano this soon after we sent the same note is our own note coming back. */
export const ECHO_MS = 40;

const NOTE_ON = 0x90;
const NOTE_OFF = 0x80;
const CONTROL = 0xb0;
const ALL_NOTES_OFF = 123;
const SUSTAIN = 64;

export class MidiPlayer {
  /** note -> which strike is sounding, so an old note-off can't cut a newer strike of the same key. */
  private sounding = new Map<number, number>();
  private timers = new Set<ReturnType<typeof setTimeout>>();
  private strike = 0;
  /** note -> when we last sent it (Date.now() ms, the clock useMidi stamps input with). */
  readonly sent = new Map<number, number>();
  playing = false;

  constructor(private out: MidiOut, private now: () => number = Date.now) {}

  /** Strike these notes now and let go after `seconds`. False if the port is gone. */
  chord(notes: number[], seconds: number): boolean {
    try {
      this.playing = true;
      for (const note of notes) {
        // A key still down from before has to come up before it can strike again.
        if (this.sounding.has(note)) this.send([NOTE_OFF, note, 0]);
        const mine = ++this.strike;
        this.sounding.set(note, mine);
        this.send([NOTE_ON, note, PLAY_VELOCITY]);
        const timer = setTimeout(() => {
          this.timers.delete(timer);
          if (this.sounding.get(note) !== mine) return;
          this.sounding.delete(note);
          try {
            this.send([NOTE_OFF, note, 0]);
          } catch {
            /* the piano went away; stop() will try again */
          }
        }, Math.max(0, seconds * 1000));
        this.timers.add(timer);
      }
      return true;
    } catch (err) {
      console.warn('[piano out] send failed:', err);
      return false;
    }
  }

  /** Every held note up, All Notes Off, sustain pedal off. Safe to call twice. */
  stop(): void {
    for (const timer of this.timers) clearTimeout(timer);
    this.timers.clear();
    try {
      for (const note of this.sounding.keys()) this.send([NOTE_OFF, note, 0]);
      this.send([CONTROL, ALL_NOTES_OFF, 0]);
      this.send([CONTROL, SUSTAIN, 0]);
    } catch {
      /* the piano went away: nothing is sounding on it */
    }
    this.sounding.clear();
    this.playing = false;
  }

  private send(bytes: number[]): void {
    this.out.send(bytes);
    const kind = bytes[0] & 0xf0;
    if (kind === NOTE_ON || kind === NOTE_OFF) this.sent.set(bytes[1], this.now());
  }
}

/**
 * The echo guard: true when a note from his keyboard is only our own note coming back, i.e. we
 * are playing and sent that very key within ECHO_MS. When we are not playing, nothing is an echo.
 */
export function isEcho(player: Pick<MidiPlayer, 'playing' | 'sent'> | null, note: number, at: number, windowMs = ECHO_MS): boolean {
  if (!player?.playing) return false;
  const sentAt = player.sent.get(note);
  return sentAt !== undefined && at - sentAt >= 0 && at - sentAt <= windowMs;
}

/** His piano's USB MIDI output, by name (the same rule as RolandMetronome). */
export const PIANO_NAME = /roland|fp-?\d0/i;

let access: Promise<MIDIAccess> | null = null;
let current: MidiPlayer | null = null;

/** A player on his piano, or null (and the port names we saw) when it isn't connected. */
export async function openPiano(): Promise<{ player: MidiPlayer | null; ports: string[] }> {
  try {
    access ??= navigator.requestMIDIAccess();
    const midi = await access;
    const outs = [...midi.outputs.values()];
    const out = outs.find((o) => PIANO_NAME.test(o.name ?? ''));
    current?.stop();
    current = out ? new MidiPlayer({ send: (data) => out.send(data) }) : null;
    return { player: current, ports: outs.map((o) => o.name ?? '?') };
  } catch (err) {
    access = null;
    console.warn('[piano out] MIDI access failed:', err);
    return { player: null, ports: [] };
  }
}

/** Stop whatever we are playing on the piano (Stop, restart, piece change, unload). */
export function stopPiano(): void {
  current?.stop();
}

/** useMidi's guard: drop his piano's copy of a note we just sent. */
export const isPianoEcho = (note: number, at: number): boolean => isEcho(current, note, at);

if (typeof window !== 'undefined') window.addEventListener('beforeunload', stopPiano);
