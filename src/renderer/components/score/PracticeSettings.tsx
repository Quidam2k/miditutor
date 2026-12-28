// The practice preferences that don't earn a toolbar slot of their own: the graze filter
// (#5516), keep awake (#5522), clean-run celebrations (#5521). All persist.
import { PianoPicker } from '../midi/PianoPicker';
import { useState } from 'react';
import { useSettingsStore, type PrefKey } from '../../store/useSettingsStore';
import type { SwingMode } from '../../engine/Swing';
import { LessonNotes } from './LessonNotes';

type Toggle = Exclude<PrefKey, 'grazeMs' | 'minVelocity' | 'trainingWheels' | 'eyesUp' | 'eyesUpMs' | 'missVolume' | 'missKind' | 'playOn' | 'soundKeys' | 'pianoSound' | 'spotClean' | 'climbReaction'>; // #6047, #5799

function Check({ k, label, title }: { k: Toggle; label: string; title: string }) {
  const on = useSettingsStore((s) => s[k]);
  return (
    <label className="flex items-center gap-1.5" title={title}>
      <input type="checkbox" checked={on} onChange={(e) => useSettingsStore.getState().setPrefs({ [k]: e.target.checked })} data-testid={k} />
      {label}
    </label>
  );
}

function Num({ label, title, value, max, onChange, testId }: {
  label: string; title: string; value: number; max: number; onChange: (n: number) => void; testId: string;
}) {
  return (
    <label className="flex items-center justify-between gap-3" title={title}>
      {label}
      <input
        type="number"
        min={0}
        max={max}
        value={value}
        onChange={(e) => {
          const n = Math.trunc(Number(e.target.value));
          if (Number.isFinite(n)) onChange(Math.max(0, Math.min(max, n)));
        }}
        className="w-16 rounded bg-gray-800 px-1 text-right font-mono text-gray-100"
        data-testid={testId}
      />
    </label>
  );
}

export function PracticeSettings({ btn, piece, swingMark }: { btn: string; piece: string; swingMark: boolean }) {
  const [open, setOpen] = useState(false);
  const [notes, setNotes] = useState(false); // #6112
  const s = useSettingsStore();
  return (
    <div className="relative">
      <button title="Open or close the practice settings." onClick={() => setOpen(!open)} className={btn} data-testid="practice-settings">
        ⚙ Practice
      </button>
      {notes && <LessonNotes onClose={() => setNotes(false)} />}
      {open && (
        <div className="absolute right-0 top-full z-40 mt-1 flex w-64 flex-col gap-2 rounded-md border border-gray-700 bg-gray-900 p-3 text-sm text-gray-300 shadow-lg">
          <Num
            label="Graze window (ms)"
            title="A key struck this soon after you finish a note, that isn't part of it, is a graze: it doesn't count and the lap isn't clean. 0 = off."
            value={s.grazeMs}
            max={300}
            onChange={(n) => s.setPrefs({ grazeMs: n })}
            testId="graze-ms"
          />
          <Num
            label="Min velocity"
            title="Keys struck softer than this don't count and spoil a clean lap. 0 = off."
            value={s.minVelocity}
            max={127}
            onChange={(n) => s.setPrefs({ minVelocity: n })}
            testId="min-velocity"
          />
          <Check
            k="keepAwake"
            label="Keep screen awake while playing"
            title="Keep the screen from going dark while you play (your piano's keys don't count as activity to the Mac). Lets go 15 minutes after your last note."
          />
          <Check
            k="hintsOffNew"
            label="Hints off for new pieces"
            title="Fresh tunes and Sight-read pieces start with no green keys, little staff or note names. A wrong note (or, with Training wheels on, a long pause) brings them back until your next right one."
          />
          <Check
            k="keyFirst"
            label="Key first"
            title="Before a fresh tune or Sight-read piece starts, play the key signature's sharps or flats (any octave, any order), so you've worked out the key before the first note. Also in Practice > Notes with Keys on."
          />
          <Check
            k="wristReminder"
            label="Wrist reminder"
            title="Off by default. When on, one quiet line on screen reminds you to check your wrists and hand position: at the start of a rep (a lap of your loop, or the piece once), at its end after your hands are still for 2 seconds, or after a minute with no notes. One line per pause. Never while you are playing; no sound."
          />
          <button
            onClick={() => { setNotes(true); setOpen(false); }}
            className="rounded bg-gray-800 px-2 py-1 text-left hover:bg-gray-700"
            title="Read what each piano lesson covered (read only)"
            data-testid="lesson-notes-open"
          >
            Lesson notes…
          </button>
          {/* #8586 */}
          <label
            className="flex items-center justify-between gap-3"
            title="How this piece's eighth notes go. Auto: as the score is marked. Swing: long, short. Straight: even, and nothing is said about swing. Keep going and Play it for me follow it from their next start."
          >
            Eighths, this piece
            <select
              value={s.swingMode[piece] ?? 'auto'}
              onChange={(e) => s.setSwingMode(piece, e.target.value as SwingMode)}
              className="rounded bg-gray-800 px-1 text-gray-100"
              data-testid="swingMode"
            >
              <option value="auto">{swingMark ? 'Auto: swing' : 'Auto: straight'}</option>
              <option value="swing">Swing</option>
              <option value="straight">Straight</option>
            </select>
          </label>
          <div className="mt-1 border-t border-gray-700 pt-2 text-xs uppercase tracking-wide text-gray-500">Play it for me</div>
          <label
            className="flex items-center justify-between gap-3"
            title="Where Play it for me sounds. App: a sampled grand piano from the computer. Your piano: the Roland plays the notes itself over the USB cable (if it isn't connected, the app plays instead and says so). Stop lets go of every note and the sustain pedal."
          >
            Plays on
            <select
              value={s.playOn}
              onChange={(e) => s.setPrefs({ playOn: e.target.value as typeof s.playOn })}
              className="rounded bg-gray-800 px-1 text-gray-100"
              data-testid="playOn"
            >
              <option value="app">App</option>
              <option value="piano">Your piano</option>
            </select>
          </label>
          <PianoPicker />
          <div className="mt-1 border-t border-gray-700 pt-2 text-xs uppercase tracking-wide text-gray-500">Keep going</div>
          <Check k="keepClick" label="Click on the beat" title="Keep going plays a click on every beat (higher on the first beat of the bar), like a metronome at your back" />
          <Check
            k="keepStepUp"
            label="Speed up 4 after a good lap"
            title="After a Keep going lap with 9 in 10 notes right and few wrong ones, the next lap goes 4 clicks faster (JP: go up in 4s), never past the piece's target tempo"
          />
          <label
            className="flex items-center justify-between gap-3"
            title="Tempo climb: how quickly the tempo moves. Gentle: up 2 after 3 clean laps and a minute, down after 4+ misses. Normal: up 4 after 2 clean laps and 45 s, down after 3+ misses. Quick: up 6 after 1 clean lap and 30 s, down after 2+ misses."
          >
            Climb reacts
            <select
              value={s.climbReaction}
              onChange={(e) => s.setPrefs({ climbReaction: e.target.value as typeof s.climbReaction })}
              className="rounded bg-gray-800 px-1 text-gray-100"
              data-testid="climbReaction"
            >
              <option value="gentle">Gentle</option>
              <option value="normal">Normal</option>
              <option value="quick">Quick</option>
            </select>
          </label>
          <Check
            k="rolandClick"
            label="Roland's own metronome (not tested on your piano yet)"
            title="Off by default, and not tested on your piano yet: it may not start. Keep going sets your Roland's built-in metronome to the lap's tempo over USB and turns it on, instead of the app's click (the app still counts you in). Only the metronome's on/off and tempo are ever sent. Only for 4/4 pieces. If no Roland is found, it doesn't start, or the piece isn't 4/4, the app's click plays."
          />
          <div className="mt-1 border-t border-gray-700 pt-2 text-xs uppercase tracking-wide text-gray-500">Trouble spots</div>
          <Num
            label="Clean times to clear a spot"
            title="A trouble spot comes off your list after this many clean loops of the spot alone AND this many passes through a bigger range where the spot was clean"
            value={s.spotClean}
            max={50}
            onChange={(n) => s.setPrefs({ spotClean: Math.max(1, n) })}
            testId="spot-clean"
          />
          <Check
            k="adviceOn"
            label="Tutor advice"
            title="The tutor suggests things from your own playing, such as a slower tempo when you miss more at speed. At most one suggestion every 5 minutes, only when you pause, and 'Not today' quiets that one until tomorrow"
          />
          {/* #7229 */}
          <Check
            k="glideHeld"
            label="Green column glides through held notes"
            title="When you play a note that is held for more than a beat, the green column moves across the held beats at your own pace instead of jumping straight to the next note. Letting go, or playing any key, puts it on the next note at once"
          />
          {/* #7230 */}
          <Check
            k="wrapAtEnd"
            label="Wrap to the start when I finish"
            title="With no loop set: when you play the last notes of the piece and lift your fingers off the keys, it goes back to bar 1 by itself after a beat. The pedal can stay down"
          />
          <div className="mt-1 border-t border-gray-700 pt-2 text-xs uppercase tracking-wide text-gray-500">Clean laps</div>
          <Check k="celebrateChime" label="Chime" title="A soft ding from the computer when you finish a lap with no wrong notes" />
          <Check k="celebrateWave" label="Glow wave" title="The notes of the loop glow softly, left to right, after a clean lap" />
          <Check
            k="celebrateFinale"
            label="Finale"
            title="When Build backwards reaches its target: a fanfare that grows with how many bars you built"
          />
        </div>
      )}
    </div>
  );
}
