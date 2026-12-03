import { useEffect, useCallback, useRef } from 'react';
import { WebMidi, Input, NoteMessageEvent, ControlChangeMessageEvent } from 'webmidi';
import { useMidiStore } from '../../store/useMidiStore';
import { MidiDevice } from '../../types/midi';
import { isPianoEcho } from '../../audio/MidiPlayback';

const MIDI_EVENTS = ['noteon', 'noteoff', 'controlchange'] as const;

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
        // #5381: while Play it for me plays on his piano, a key it just struck can come back here.
        if (isPianoEcho(e.note.number, Date.now())) return;
        ingestNote({
          kind: 'noteon',
          note: e.note.number,
          velocity: Math.round((e.note.attack ?? 0.5) * 127),
          channel: e.message?.channel ?? 0,
          source: 'hardware',
          timestamp: Date.now(),
        });
      });
      input.addListener('noteoff', (e: NoteMessageEvent) => {
        if (isPianoEcho(e.note.number, Date.now())) return;
        ingestNote({
          kind: 'noteoff',
          note: e.note.number,
          velocity: 0,
          channel: e.message?.channel ?? 0,
          source: 'hardware',
          timestamp: Date.now(),
        });
      });
      // Sustain pedal: notes released while it is down keep ringing (#9480).
      input.addListener('controlchange', (e: ControlChangeMessageEvent) => {
        if (e.controller.number === 64) setPedal((e.rawValue ?? 0) >= 64);
      });
    },
    [ingestNote, setPedal],
  );

  const connectFirstInput = useCallback(() => {
    setDevices(WebMidi.inputs.map(toDevice));
    if (WebMidi.inputs.length > 0 && !useMidiStore.getState().activeDevice) {
      const firstInput = WebMidi.inputs[0];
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
      WebMidi.addListener('disconnected', () => {
        setDevices(WebMidi.inputs.map(toDevice));
        if (WebMidi.inputs.length === 0) {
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
