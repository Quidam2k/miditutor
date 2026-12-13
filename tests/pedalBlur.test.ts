import { describe, expect, it } from 'vitest';
import { PedalBlur, blurBars, harmonySteps, type PedalBlurHit } from '../src/renderer/engine/PedalBlur';

const C = [0, 4, 7];
const F = [5, 9, 0];
const step = (notes: number[], measure = 1, ringing: number[] = []) => ({ notes, measure, ringing });

describe('harmonySteps (#7840)', () => {
  it('a chord symbol change is a change; the same symbol again is not', () => {
    const h = harmonySteps([step([48]), step([64]), step([53]), step([65])], [C, C, F, F]);
    expect(h.map((x) => x.change)).toEqual([false, false, true, false]);
    expect(h[2].pcs).toEqual([0, 5, 9]);
  });

  it('a symbol appearing where none was is not judged', () => {
    const h = harmonySteps([step([48]), step([53])], [null, F]);
    expect(h[1].change).toBe(false);
  });

  it('without symbols, the bar is the harmony: a broken chord inside a bar is not a change', () => {
    // Bar 1: C2 G2 C3 G2 under E4 (C major broken); bar 2: same bass; bar 3: F2 C3 F3.
    const steps = [
      step([36, 64], 1), step([43], 1), step([48], 1), step([43], 1),
      step([36, 67], 2), step([43], 2),
      step([41, 69], 3), step([48], 3), step([53], 3),
    ];
    const h = harmonySteps(steps, steps.map(() => null));
    expect(h.map((x) => x.change)).toEqual([false, false, false, false, false, false, true, false, false]);
    expect(h[6].pcs).toEqual([0, 5, 9]); // F A C: the whole bar
    expect(h[0].pcs).toEqual([0, 4, 7]);
  });

  it('a step with nothing struck is never a change', () => {
    const h = harmonySteps([step([48]), step([]), step([53])], [C, F, F]);
    expect(h[1].change).toBe(false);
  });
});

describe('PedalBlur (#7840)', () => {
  const at = { step: 4, bar: 9 };

  it('pedal held through C -> F with C E G ringing: one hit, the notes not in F', () => {
    const b = new PedalBlur();
    expect(b.change(1000, at, true, [60, 64, 67], F)).toBeNull();
    const hit = b.noteOn(1600);
    expect(hit).toEqual({ step: 4, bar: 9, heldMs: 600, blurred: [64, 67] });
    expect(b.noteOn(2000)).toBeNull();
  });

  it('lifting 150 ms after the strike is correct pedalling: no hit', () => {
    const b = new PedalBlur();
    b.change(1000, at, true, [64, 67], F);
    expect(b.pedal(false, 1150)).toBeNull();
    expect(b.noteOn(2000)).toBeNull();
  });

  it('lifting 700 ms after is a hit', () => {
    const b = new PedalBlur();
    b.change(1000, at, true, [64], F);
    expect(b.pedal(false, 1700)?.heldMs).toBe(700);
  });

  it('pedal held across a change where every ringing pitch class is in the new chord: silent', () => {
    const b = new PedalBlur();
    expect(b.change(1000, at, true, [48, 60, 69], F)).toBeNull(); // C C A all in F A C
    expect(b.noteOn(3000)).toBeNull();
    expect(b.flush(5000)).toBeNull();
  });

  it('pedal up at the strike: nothing to judge', () => {
    const b = new PedalBlur();
    b.change(1000, at, false, [64, 67], F);
    expect(b.noteOn(3000)).toBeNull();
  });

  it('a next change while one is overdue returns the first hit and arms the new one', () => {
    const b = new PedalBlur();
    b.change(1000, at, true, [64], F);
    const first = b.change(2000, { step: 8, bar: 10 }, true, [65, 69], C);
    expect(first).toMatchObject({ bar: 9, heldMs: 1000 });
    expect(b.flush(2500)).toMatchObject({ bar: 10, blurred: [65, 69] });
  });

  it('a press only resolves an overdue check', () => {
    const b = new PedalBlur();
    b.change(1000, at, true, [64], F);
    expect(b.pedal(true, 1100)).toBeNull();
    expect(b.pedal(true, 1400)).toMatchObject({ heldMs: 400 });
  });
});

describe('blurBars (#7840)', () => {
  const hit = (bar: number): PedalBlurHit => ({ step: 0, bar, heldMs: 500, blurred: [64] });

  it('keeps bars blurred at least twice, most first, at most 3', () => {
    const hits = [9, 9, 13, 13, 13, 5, 2, 2, 7, 7].map(hit);
    expect(blurBars(hits)).toEqual([
      { bar: 13, count: 3 },
      { bar: 2, count: 2 },
      { bar: 7, count: 2 },
    ]);
    expect(blurBars([hit(5)])).toEqual([]);
    expect(blurBars([hit(5)], 1)).toEqual([{ bar: 5, count: 1 }]);
  });
});

describe('harmonySteps: a symbol starting on a rest (#7840)', () => {
  it('is judged at the first struck step under it', () => {
    const h = harmonySteps([step([48]), step([]), step([53])], [C, F, F]);
    expect(h.map((x) => x.change)).toEqual([false, false, true]);
  });
});
