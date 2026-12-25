// #6294: a copy of the tutor in a folder of its own (the one on Athena, for the Akai) says what it is
// in `copy.json` beside the program. No file = the ordinary app, unchanged.
export interface CopyInfo {
  /** The computer's name in the practice history. */
  machine?: string;
  /** Scores can be played, not changed: finger and tie edits belong on the Mac. */
  practiceOnly?: boolean;
  /** Defaults until he picks: the tutor sounds the keys, on this piano. */
  soundKeys?: boolean;
  piano?: string;
  /** A short keyboard: scales start at one octave. */
  oneOctave?: boolean;
}

export const PRACTICE_ONLY = 'Fingers and ties are changed on the Mac. This copy is for practice only.';
