import type { ScoreStep } from './ScoreFollower';

/**
 * #8380 (Todd msg 80314): why the cursor is waiting somewhere other than the very start of the piece.
 * With one hand chosen, The Stormy Sea waits halfway through bar 2, because the other hand plays the
 * opening; Restart goes back to the same place, and nothing on screen said why.
 */
export interface StartNote {
  text: string;
  /** What one tap can change: play both hands, drop the loop, or nothing. */
  offer: 'both' | 'whole' | null;
}

export function startNote(
  steps: readonly ScoreStep[],
  at: { index: number; range: { first: number; last: number } | null; lap: number },
  hand: 'both' | 'right' | 'left',
  loopBars: { first: number; last: number } | null,
): StartNote | null {
  // On a later lap he has already been round: he knows where the loop starts.
  if (at.range && at.lap > 1) return null;
  const from = at.range?.first ?? 0;
  const last = at.range?.last ?? steps.length - 1;
  let start = from;
  while (start <= last && !steps[start].notes.length) start++;
  if (start > last || at.index !== start) return null;

  const loop = at.range ? loopBars : null;
  if (start > from) {
    const opens = steps[from].measure;
    const bar = steps[start].measure;
    const barStart = steps[start].bar?.start ?? steps.find((s) => s.measure === bar)?.beat ?? 0;
    const where = `${steps[start].beat > barStart + 1e-6 ? 'partway through' : 'at the start of'} bar ${bar}`;
    // `ringing` holds the other hand's notes, so an empty one all the way is silence, not the other hand.
    const otherPlays = steps.slice(from, start).some((s) => s.ringing?.length);
    if (hand !== 'both' && otherPlays) {
      const other = hand === 'right' ? 'left' : 'right';
      return {
        text: `${hand === 'right' ? 'Right' : 'Left'} hand only: its first note${loop ? ' in this loop' : ''} is ${where}. The ${other} hand plays before that.`,
        offer: 'both',
      };
    }
    if (!loop) return { text: `The music opens with a rest${bar === opens ? '' : ` in bar ${opens}`}: the first note is ${where}.`, offer: null };
  }
  if (loop && steps[from].measure > steps[0].measure) {
    return { text: `Looping bars ${loop.first}–${loop.last}, so it starts at bar ${loop.first}.`, offer: 'whole' };
  }
  return null;
}
