import { useEffect, useCallback, useRef } from 'react';
import { WebMidi, Input, NoteMessageEvent, ControlChangeMessageEvent } from 'webmidi';
import { useMidiStore } from '../../store/useMidiStore';
import { MidiDevice } from '../../types/midi';
import { isPianoEcho } from '../../audio/MidiPlayback';
import { keyDown, keyPedal, keyUp } from '../../audio/keySound';
import { isTabletUsbPiano, isTabletPiano, closeTabletUsbInputs } from '../../webTablet';

const MIDI_EVENTS = ['noteon', 'noteoff', 'controlchange'] as const;

// #8212: when the key was struck, not when the page got round to it. After a busy moment (a score
// re-layout froze the Fire tablet for 2 s) the queued notes arrive together, and stamped on arrival
// they read as grazes of one another, so the cursor fell bars behind him. Web MIDI's own event time
// says how long each one waited; take that off the wall clock (other code compares with Date.now).
function struckAt(eventMs: number | undefined): number {
  const now = Date.now();
  if (typeof eventMs !== 'number' || !Number.isFinite(eventMs)) return now;
  const waited = performance.now() - eventMs;
  return waited > 0 && waited < 10_000 ? Math.round(now - waited) : now;
}

// On the Fire tablet the piano's USB link hangs Chrome on the first note (#7132), so the
// tablet copy never listens to it; it hears the piano over Bluetooth. Desk app: every input.
// #8256: the tablet listens to the piano first: any other input it sees comes after it.
const usableInputs = () =>
  WebMidi.inputs
    .filter((i) => !isTabletUsbPiano(i.name) && i.state !== 'disconnected')
    .sort((a, b) => Number(isTabletPiano(b.name)) - Number(isTabletPiano(a.name)));

/** #8256: notes from a port that says its keyboard is gone. Counted, never judged (window.__MIDI_DROPPED__). */
function dropped(input: Input): boolean {
  if (input.state !== 'disconnected') return false;
  const w = window as unknown as { __MIDI_DROPPED__?: Record<string, number> };
  const counts = (w.__MIDI_DROPPED__ ??= {});
  counts[input.name ?? '?'] = (counts[input.name ?? '?'] ?? 0) + 1;
  return true;
}

function toDevice(input: Input): MidiDevice {
  return {
    id: input.id,
    name: input.name ?? 'Unknown Device',
    manufacturer: input.manufacturer ?? 'Unknown',
  };
}

export function useMidi() {
  const { setDevices, setActiveDevice, ingestNote, setPedal, setEnabled, setError, setConnected } =
    useMidiStore();

  // The one input we listen to. WebMidi keeps an unplugged Input and hands the same object
  // back when it returns, with its old listeners still on it, so attaching again without
  // taking them off plays every note twice (#5412).
  const attachedRef = useRef<Input | null>(null);

  // Attach note-on / note-off listeners that funnel through the store's single
  // ingestion path — the same path the virtual dev keyboard uses.
  const attachListeners = useCallback(
    (input: Input) => {
      const old = attachedRef.current;
      if (old) for (const event of MIDI_EVENTS) old.removeListener(event);
      attachedRef.current = input;
      input.addListener('noteon', (e: NoteMessageEvent) => {
        if (dropped(input)) return;
        // #5381: while Play it for me plays on his piano, a key it just struck can come back here.
        if (isPianoEcho(e.note.number, Date.now())) return;
        keyDown(input.name ?? '', e.note.number, Math.round((e.note.attack ?? 0.5) * 127), e.timestamp); // #6294: first, before any drawing
        ingestNote({
          kind: 'noteon',
          note: e.note.number,
          velocity: Math.round((e.note.attack ?? 0.5) * 127),
          channel: e.message?.channel ?? 0,
          source: 'hardware',
          timestamp: struckAt(e.timestamp),
        });
      });
      input.addListener('noteoff', (e: NoteMessageEvent) => {
        if (dropped(input)) return;
        if (isPianoEcho(e.note.number, Date.now())) return;
        keyUp(input.name ?? '', e.note.number);
        ingestNote({
          kind: 'noteoff',
          note: e.note.number,
          velocity: 0,
          channel: e.message?.channel ?? 0,
          source: 'hardware',
          timestamp: struckAt(e.timestamp),
        });
      });
      // Sustain pedal: notes released while it is down keep ringing (#9480).
      input.addListener('controlchange', (e: ControlChangeMessageEvent) => {
        if (e.controller.number !== 64) return;
        const down = (e.rawValue ?? 0) >= 64;
        keyPedal(input.name ?? '', down);
        setPedal(down);
      });
    },
    [ingestNote, setPedal],
  );

  const connectFirstInput = useCallback(() => {
    closeTabletUsbInputs(); // tablet copy only; a no-op on the desk
    const inputs = usableInputs();
    setDevices(inputs.map(toDevice));
    // #8256: the input we hold went away (piano switched off, Bluetooth dropped): let go of it, so
    // the next one to show up is taken and its notes are the only ones heard.
    const cur = attachedRef.current;
    if (cur && cur.state === 'disconnected') {
      for (const event of MIDI_EVENTS) cur.removeListener(event);
      attachedRef.current = null;
      useMidiStore.getState().releaseAll();
      setActiveDevice(null);
    }
    if (inputs.length > 0 && !useMidiStore.getState().activeDevice) {
      const firstInput = inputs[0];
      setActiveDevice(toDevice(firstInput));
      attachListeners(firstInput);
    }
  }, [setDevices, setActiveDevice, attachListeners]);

  const enable = useCallback(async () => {
    try {
      await WebMidi.enable({ sysex: false });
      setEnabled(true);
      setError(null);

      connectFirstInput();

      WebMidi.addListener('connected', connectFirstInput);
      // #8256: the same check as a connect: a held input that went away is let go, and another taken.
      WebMidi.addListener('disconnected', () => {
        connectFirstInput();
        if (usableInputs().length === 0) {
          setActiveDevice(null);
          setConnected(false);
        }
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to enable MIDI');
      setEnabled(false);
    }
  }, [connectFirstInput, setDevices, setActiveDevice, setEnabled, setError, setConnected]);

  useEffect(() => {
    enable();
    return () => {
      if (WebMidi.enabled) {
        WebMidi.disable();
      }
    };
  }, [enable]);
}
