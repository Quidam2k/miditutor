import { useEffect, useState } from 'react';
import { useMidiStore } from '../../store/useMidiStore';
import { pianoProblem, useKeySound } from '../../audio/keySound';
import { PIANO_IDS, PIANO_LABEL, pianoShortName, type PianoId } from '../../audio/pianoPacks';
import { pianoChoice, soundsKeys, useSettingsStore } from '../../store/useSettingsStore';

const NO_SOUND = import.meta.env.MODE === 'web'; // the tablet copy never makes piano sound (#7132)

/**
 * #6294: which piano, and whether the tutor sounds his keys. In Practice settings both; in the
 * header the piano alone, and only while his keys sound, so he can change it from any screen.
 */
export function PianoPicker({ inHeader = false }: { inHeader?: boolean }) {
  const s = useSettingsStore();
  const { status } = useKeySound();
  const keys = soundsKeys(s);
  if (NO_SOUND || (inHeader && !keys)) return null;
  const pick = (
    <label className="flex shrink-0 items-center justify-between gap-3 text-sm" title="Which piano you hear: for your keys when Sound my keys is on, and for Play it for me in the app. Your last pick is remembered on this computer.">
      {!inHeader && 'Piano'}
      {status === 'loading' && <span className="text-xs text-gray-400" data-testid="piano-loading">loading…</span>}
      <select
        value={pianoChoice(s)}
        onChange={(e) => {
          s.setPrefs({ pianoSound: e.target.value as PianoId });
          e.target.blur(); // or the next letter key changes the piano
        }}
        aria-label="Piano"
        className="min-w-0 rounded bg-gray-800 px-1 text-gray-100"
        data-testid={inHeader ? 'pianoSound-header' : 'pianoSound'}
      >
        {PIANO_IDS.map((id) => (
          <option key={id} value={id}>{inHeader ? pianoShortName(id) : PIANO_LABEL[id]}</option>
        ))}
      </select>
    </label>
  );
  if (inHeader) return pick;
  return (
    <>
      {pick}
      <label className="flex items-center gap-2" title="For a keyboard with no sound of its own, like the Akai: the tutor plays each key you press. It never does this for the Roland, which plays itself.">
        <input type="checkbox" checked={keys} onChange={(e) => s.setPrefs({ soundKeys: e.target.checked })} data-testid="soundKeys" />
        Sound my keys
      </label>
    </>
  );
}

/** #6294: his keys can't reach the tutor. Only where the tutor makes the sound; null when all is well. */
export function keyboardProblem(devices: number, error: string | null): string | null {
  if (error) return `The tutor can't use the keyboard (${error}). If Akai's own program is open, close it, then close the tutor and open it again.`;
  if (devices > 0) return null;
  return "The tutor can't hear a keyboard. Check that it is plugged in. If Akai's own program is open, close it, then unplug the keyboard and plug it in again.";
}

/** The piano he picked, or his keyboard, can't be heard: say so in plain words, on every screen. */
export function PianoNotice() {
  const { status, piano } = useKeySound();
  const keys = useSettingsStore(soundsKeys);
  const { devices, error } = useMidiStore();
  // The keyboard takes a moment to show up when the tutor opens.
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(true), 3000);
    return () => window.clearTimeout(timer);
  }, []);
  const picked = useSettingsStore(pianoChoice);
  const problem = (piano === picked ? pianoProblem(status, piano) : null) // not about one he has moved on from
    ?? (keys && settled && !NO_SOUND ? keyboardProblem(devices.length, error) : null);
  if (!problem) return null;
  return (
    <div className="bg-amber-900/60 px-6 py-2 text-center text-sm text-amber-100" role="status" data-testid="piano-notice">
      {problem}
    </div>
  );
}
