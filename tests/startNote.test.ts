import { describe, it, expect } from 'vitest';
import { startNote } from '../src/renderer/engine/StartNote';
import { ScoreFollower, type ScoreStep } from '../src/renderer/engine/ScoreFollower';

// The Stormy Sea's opening (6/8): the left hand has bar 1 and half of bar 2, then the right comes in.
const LEFT = [28, 34, 35, 40, 43, 47, 40, 46, 47];
const RIGHT = [52, 55, 59, 52, 58, 59, 64];
function stormy(hand: 'both' | 'right' | 'left'): ScoreStep[] {
  return [...LEFT.map((m) => [m, 'left'] as const), ...RIGHT.map((m) => [m, 'right'] as const)].map(([midi, h], i) => {
    const mine = hand === 'both' || hand === h;
    const measure = Math.floor(i / 6) + 1;
    return {
      notes: mine ? [midi] : [], ringing: mine ? [] : [midi], beat: i / 2, measure,
      bar: { start: (measure - 1) * 3, beats: 3, len: 3, sig: '6/8' },
    };
  });
}
const at = (f: ScoreFollower) => ({ index: f.index, range: f.range, lap: f.lap });

describe('startNote', () => {
  it('right hand only: says why it waits partway through bar 2, and offers both hands', () => {
    const f = new ScoreFollower(stormy('right'));
    expect(f.steps[f.index]).toMatchObject({ measure: 2, notes: [52] });
    expect(startNote(f.steps, at(f), 'right', null)).toEqual({
      text: 'Right hand only: its first note is partway through bar 2. The left hand plays before that.', offer: 'both',
    });
  });

  it('still says it after Restart, and stops once he has played the first note', () => {
    const f = new ScoreFollower(stormy('right'));
    f.noteOn(52, 1000);
    expect(startNote(f.steps, at(f), 'right', null)).toBeNull();
    f.reset();
    expect(startNote(f.steps, at(f), 'right', null)?.offer).toBe('both');
  });

  it('says nothing when the piece starts at its first note', () => {
    for (const hand of ['both', 'left'] as const) {
      const f = new ScoreFollower(stormy(hand));
      expect(startNote(f.steps, at(f), hand, null)).toBeNull();
    }
  });

  it('a loop: says which bars, offers the whole piece, and only on the first lap', () => {
    const f = new ScoreFollower(stormy('both'));
    f.setRange(6, 11);
    const bars = { first: 2, last: 2 };
    expect(startNote(f.steps, at(f), 'both', bars)).toEqual({ text: 'Looping bars 2–2, so it starts at bar 2.', offer: 'whole' });
    expect(startNote(f.steps, { ...at(f), lap: 2 }, 'both', bars)).toBeNull();
  });

  it('a loop that starts at bar 1 needs no note', () => {
    const f = new ScoreFollower(stormy('both'));
    f.setRange(0, 5);
    expect(startNote(f.steps, at(f), 'both', { first: 1, last: 1 })).toBeNull();
  });

  it('one hand inside a loop: the hand is the reason', () => {
    const f = new ScoreFollower(stormy('right'));
    f.setRange(6, 11);
    expect(startNote(f.steps, at(f), 'right', { first: 2, last: 2 })).toEqual({
      text: 'Right hand only: its first note in this loop is partway through bar 2. The left hand plays before that.', offer: 'both',
    });
  });

  it('a printed opening rest is called a rest, even with one hand chosen', () => {
    const rest: ScoreStep = { notes: [], ringing: [], beat: 0, measure: 1 };
    const f = new ScoreFollower([rest, { notes: [64], ringing: [], beat: 1, measure: 1 }]);
    const want = { text: 'The music opens with a rest: the first note is partway through bar 1.', offer: null };
    expect(startNote(f.steps, at(f), 'both', null)).toEqual(want);
    expect(startNote(f.steps, at(f), 'right', null)).toEqual(want);
  });

  it('a hand with nothing to play says nothing', () => {
    const f = new ScoreFollower([{ notes: [], ringing: [50], beat: 0, measure: 1 }]);
    expect(startNote(f.steps, at(f), 'right', null)).toBeNull();
  });
});
