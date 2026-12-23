import { describe, expect, it } from 'vitest';
import {
  byNote, moveStart, noteGrewLabel, noteLabel, noteLapDone, noteRangeEdited, notesFit, playable, startNotes, stopRange, widestLeap,
  type NoteChunk,
} from '../src/renderer/engine/NoteOutward';

// Sorcerer's Apprentice bars 40-44, left hand: a chord, C+E G Bb, the leap down, then the vamp.
const LEFT: [number, number[]][] = [
  [40, [60, 65]], [41, [60, 64]], [41, [67]], [41, [70]], [42, [41, 44]], [42, []], [42, [48]],
  [43, [41, 44]], [43, []], [43, [48]], [44, [41, 46]], [44, []], [44, [48]], [45, [41, 44]],
];
const steps = LEFT.map(([measure, notes], i) => ({ measure, notes, beat: i / 2 }));
const hands = LEFT.map(([, L]) => ({ L, R: [] as number[] }));
const WHOLE = { first: 1, last: 69 };

const start = () => {
  const loop = { first: 41, last: 42 };
  return startNotes(steps, stopRange(loop, WHOLE), widestLeap(steps, hands, loop)?.land ?? -1, 3) as NoteChunk;
};
const clean = (c: NoteChunk, laps: number) => {
  for (let i = 0; i < laps; i++) c = noteLapDone(c, 0, steps, 3).state;
  return c;
};

describe('Build outward note by note (#8585)', () => {
  it("his example: 41-42 starts on the last note of 41 into 42 and may grow to 40-44", () => {
    expect(start()).toEqual({
      first: 40, last: 44, start: 41, end: 42, clean: 0, need: 3, done: false, out: true, grown: 0,
      notes: { from: 3, to: 4, start: 3, land: 4 }, beats: { from: 1.5, to: 2 },
    });
    expect(noteLabel(start(), steps)).toBe('Note by note: 2 notes, bars 41–42 · clean ○○○ 0 of 3 · up to bars 40–44');
  });

  it('three clean laps take in one note before and one after, over rests; a wrong lap changes nothing', () => {
    let c = clean(start(), 2);
    expect(c.clean).toBe(2);
    expect(noteLapDone(c, 1, steps, 3)).toEqual({ state: c, grew: false, reached: false });
    const r = noteLapDone(c, 0, steps, 3);
    expect(r).toMatchObject({ grew: true, reached: false, state: { clean: 0, grown: 1, start: 41, end: 42, notes: { from: 2, to: 6, start: 3, land: 4 } } });
    expect(noteGrewLabel(start(), r.state, steps)).toBe('Added a note each side: now 4 notes, bars 41–42');
    const one = { ...r.state, notes: { ...r.state.notes, from: start().notes.from } }; // no room before
    expect(noteGrewLabel(start(), one, steps)).toBe('Added a note after: now 3 notes, bars 41–42');
    c = clean(r.state, 3);
    expect(c.notes).toEqual({ from: 1, to: 7, start: 3, land: 4 });
    expect([c.start, c.end]).toEqual([41, 43]);
  });

  it('stops at his range, one side at a time, and says it is done once', () => {
    let c = start();
    let reached = 0;
    for (let i = 0; i < 40; i++) {
      const r = noteLapDone(c, 0, steps, 3);
      if (r.reached) reached++;
      c = r.state;
    }
    expect(c).toMatchObject({ done: true, start: 40, end: 44, notes: { from: 0, to: 12 } });
    expect(reached).toBe(1);
    expect(noteLabel(c, steps)).toMatch(/^Note by note: all of bars 40–44 · \d+ clean laps$/);
  });

  it('Start earlier / Start later move the pair one note, and stop at the edges', () => {
    const earlier = moveStart(clean(start(), 4), steps, -1) as NoteChunk;
    expect(earlier).toMatchObject({ clean: 0, grown: 0, notes: { from: 2, to: 3, start: 2, land: 3 }, first: 40, last: 44 });
    expect((moveStart(start(), steps, 1) as NoteChunk).notes).toEqual({ from: 4, to: 6, start: 4, land: 6 });
    let c: NoteChunk | null = start();
    let last = c;
    while (c) { last = c; c = moveStart(c, steps, -1); }
    expect(last.notes).toEqual({ from: 0, to: 1, start: 0, land: 1 });
  });

  it('with both hands it judges each hand by its own jumps, not the gap between the hands', () => {
    // Hands take turns: right hand steps by 2 keys up high, left hand leaps 12 down low.
    const s = [[72], [36], [74], [48], [76]].map((notes, i) => ({ measure: 1 + (i >> 1), notes }));
    const h = [{ R: [72], L: [] }, { R: [], L: [36] }, { R: [74], L: [] }, { R: [], L: [48] }, { R: [76], L: [] }];
    const leap = widestLeap(s, h, WHOLE);
    expect(leap).toEqual({ start: 1, land: 3 });
    // The loop holds the whole leap, with the right hand's note in the middle of it.
    const c = startNotes(s, WHOLE, 3, 3, leap?.start) as NoteChunk;
    expect(c.notes).toEqual({ from: 1, to: 3, start: 1, land: 3 });
    expect(noteLabel(c, s)).toContain('3 notes, bars 1–2');
  });

  it('a longer loop is its own limit; a short one near an end of the piece stays inside it', () => {
    expect(stopRange({ first: 40, last: 44 }, WHOLE)).toEqual({ first: 40, last: 44 });
    expect(stopRange({ first: 1, last: 1 }, WHOLE)).toEqual({ first: 1, last: 3 });
    expect(stopRange({ first: 69, last: 68 }, WHOLE)).toEqual({ first: 67, last: 69 });
  });

  it('nothing to pair up: no drill', () => {
    const one = [{ measure: 1, notes: [60] }, { measure: 2, notes: [] }];
    expect(widestLeap(one, [{ R: [60], L: [] }, { R: [], L: [] }], WHOLE)).toBeNull();
    expect(startNotes(one, WHOLE, 0, 3)).toBeNull();
    expect(playable(one, WHOLE)).toEqual([0]);
  });

  it('changing the stop range keeps what he has built when it still fits', () => {
    const c = clean(start(), 4); // grown once, one clean lap on it
    expect(noteRangeEdited(c, { first: 39, last: 45 }, steps)).toEqual({ ...c, first: 39, last: 45 });
    const cut = noteRangeEdited(c, { first: 42, last: 45 }, steps) as NoteChunk;
    expect(cut).toMatchObject({ first: 42, last: 45, clean: 0, notes: { from: 4, to: 6 } });
    let done = start();
    while (!done.done) done = noteLapDone(done, 0, steps, 3).state;
    expect(noteRangeEdited(done, { first: 40, last: 45 }, steps)?.done).toBe(false);
  });

  it('a saved drill is only put back on a score whose notes still line up', () => {
    const c = start();
    expect(byNote(c)).toBe(true);
    expect(notesFit(c, steps)).toBe(true);
    expect(notesFit(c, steps.slice(0, 4))).toBe(false);
    expect(notesFit(c, [{ measure: 41, notes: [1], beat: 0 }, ...steps])).toBe(false);
    // One more stop earlier in the same bar: both saved steps are still in their bars, but on other notes.
    const inBar = startNotes(steps, { first: 40, last: 44 }, 3, 3)!;
    const corrected = [...steps.slice(0, 2), { measure: 41, notes: [62], beat: 0.75 }, ...steps.slice(2)];
    expect(notesFit(inBar, steps)).toBe(true);
    expect(notesFit(inBar, corrected)).toBe(false);
  });
  it('a leap back at a repeat sign has its bars low to high, and still fits', () => {
    const twice = [1, 2, 3, 4, 1, 2, 3, 4].map((measure) => ({ measure, notes: [measure === 1 ? 40 : 80], beat: (measure - 1) * 4 }));
    const c = startNotes(twice, { first: 1, last: 4 }, 4, 3)!; // bar 4, back to bar 1
    expect(c).toMatchObject({ start: 1, end: 4, notes: { from: 3, to: 4 } });
    expect(notesFit(c, twice)).toBe(true);
    expect(noteLabel(c, twice)).toContain('2 notes, bars 1–4');
  });
});
