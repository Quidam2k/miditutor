import { describe, expect, it } from 'vitest';
import type { ScoreStep } from '../src/renderer/engine/ScoreFollower';
import { evenBars, measureSwing, newSwingRun, readSwing, swingFigure, swingFor, swingNote, swingSteps, type SwingRun } from '../src/renderer/engine/Swing';
import { swingCard } from '../src/renderer/engine/Advice';
import { closeLap, keepNote, lapBeats, lapClicks, startKeep, stepAt } from '../src/renderer/engine/KeepGoing';

/** Steps from bars of beat offsets, one note each. */
function score(bars: number[][], sig = '4/4', pickup?: number): ScoreStep[] {
  const beats = (Number(sig.split('/')[0]) * 4) / Number(sig.split('/')[1]);
  let start = 0;
  return bars.flatMap((offs, m) => {
    const len = m === 0 && pickup ? pickup : beats;
    const bar = { start, beats, len, sig };
    start += len;
    return offs.map((o) => ({ notes: [60 + m], beat: bar.start + o, measure: m + 1, bar }));
  });
}
const EIGHTHS = [0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5];
const eightBars = score([EIGHTHS, EIGHTHS, EIGHTHS, EIGHTHS]);

/** He plays every step, the off-beat eighths at `share` of the beat. */
function play(steps: ScoreStep[], share: number, bpm = 120, tweak: (i: number, t: number) => number = (_i, t) => t): SwingRun {
  const run = newSwingRun();
  swingSteps(steps, share).forEach((s, i) => { if (s.notes.length) swingNote(run, i, tweak(i, (s.beat * 60000) / bpm), true); });
  return run;
}

describe('readSwing', () => {
  const sound = (inner: string) => `<sound tempo="144"><swing>${inner}</swing></sound>`;
  const words = (w: string) => `<direction-type><words font-size="12">${w}</words></direction-type>`;
  it('reads the mark in the file', () => {
    expect(readSwing(sound('<first>2</first><second>1</second><swing-type>eighth</swing-type>'))).toBeCloseTo(2 / 3);
    expect(readSwing(sound('<first>3</first><second>2</second>'))).toBeCloseTo(0.6);
  });
  it('swung 16ths, straight, and part-straight pieces are none we can follow', () => {
    expect(readSwing(sound('<first>2</first><second>1</second><swing-type>16th</swing-type>'))).toBeNull();
    expect(readSwing(sound('<straight/>'))).toBeNull();
    expect(readSwing(sound('<first>2</first><second>1</second>') + sound('<straight/>'))).toBeNull();
    expect(readSwing(words('Medium swing') + words('straight eighths'))).toBeNull();
  });
  it('reads the words, and only when they are about the feel', () => {
    for (const w of ['Swing', 'Medium swing', 'Easy Shuffle', 'Swing feel', 'swung eighths', 'With a lazy swing.']) expect(readSwing(words(w))).toBeCloseTo(2 / 3);
    for (const w of ['Fast Boogie feel', 'No swing', 'not swung', "Don't swing", 'Swing low, sweet chariot', 'swinging', 'Allegro']) expect(readSwing(words(w))).toBeNull();
    expect(readSwing('<work-title>Swing</work-title>')).toBeNull();
  });
});

describe('swingFor', () => {
  it('Auto follows the mark; Straight always wins; Swing works with no mark', () => {
    expect([swingFor(undefined, null), swingFor('auto', 0.6), swingFor('straight', 0.6), swingFor('swing', 0.6)]).toEqual([null, 0.6, null, 0.6]);
    expect(swingFor('swing', null)).toBeCloseTo(2 / 3);
  });
});

describe('swingSteps', () => {
  const at = (steps: ScoreStep[]) => swingSteps(steps, 2 / 3).map((s) => Math.round(s.beat * 100) / 100);
  it('no swing gives back the very same steps', () => {
    expect(swingSteps(eightBars, null)).toBe(eightBars);
  });
  it('moves the off-beat eighths and nothing else', () => {
    expect(at(score([EIGHTHS]))).toEqual([0, 0.67, 1, 1.67, 2, 2.67, 3, 3.67]);
    expect(eightBars[1].beat).toBe(0.5); // the originals stay
  });
  it('goes by the place in the beat: a rest or a quarter in the way does not turn the pairs around', () => {
    // quarter, two eighths; dotted quarter + eighth; eighth rest (no step) + eighth
    expect(at(score([[0, 1, 1.5, 2, 3.5], [0.5, 1, 2]]))).toEqual([0, 1, 1.67, 2, 3.67, 4.67, 5, 6]);
  });
  it('leaves 16ths, written triplets and eighth-note meters alone', () => {
    const third = 1 / 3;
    const mixed = score([[0, 0.25, 0.5, 0.75, 1, 1 + third, 1 + 2 * third, 2, 2.5, 2 + 2 * third, 3]]);
    expect(swingSteps(mixed, 2 / 3).map((s) => s.beat)).toEqual(mixed.map((s) => s.beat));
    const six = score([[0, 0.5, 1, 1.5, 2, 2.5]], '6/8');
    expect(swingSteps(six, 2 / 3).map((s) => s.beat)).toEqual(six.map((s) => s.beat));
  });
  it('a short bar in the middle of the piece is left as written, and ends a run of bars', () => {
    // 2.5 beats, a repeat sign, then a pickup of three eighths.
    const steps = score([EIGHTHS, EIGHTHS, [0, 1, 2], [0, 0.5, 1], EIGHTHS, EIGHTHS, [0]]);
    let start = 0;
    const bars = [4, 4, 2.5, 1.5, 4, 4, 4].map((len) => ({ start: (start += len) - len, beats: 4, len, sig: '4/4' }));
    const split = steps.map((s) => ({ ...s, beat: s.beat - s.bar!.start + bars[s.measure - 1].start, bar: bars[s.measure - 1] }));
    const swung = swingSteps(split, 2 / 3);
    expect(swung.filter((s) => s.measure === 3 || s.measure === 4)).toEqual(split.filter((s) => s.measure === 3 || s.measure === 4));
    expect(evenBars(split, measureSwing(split, play(split, 0.5)), 2 / 3, null)).toMatchObject({ firstBar: 5, lastBar: 6 });
  });
  it('a short last bar of whole beats swings like the others', () => {
    const steps = score([[0], EIGHTHS, [0, 0.5, 1, 1.5, 2]], '4/4', 1);
    const last = steps.map((s) => (s.measure === 3 ? { ...s, bar: { ...s.bar!, len: 3 } } : s));
    expect(at(last).slice(-5)).toEqual([5, 5.67, 6, 6.67, 7]);
  });
  it('a repeat swings, and is measured, each time through', () => {
    const one = score([EIGHTHS, EIGHTHS, [0]]);
    const twice = [...one.slice(0, 16), ...one]; // bars 1-2, back to bar 1
    const swung = swingSteps(twice, 2 / 3);
    expect(swung.slice(0, 16)).toEqual(swung.slice(16, 32));
    expect(swung.filter((s) => s.swungBy)).toHaveLength(16);
    const run = newSwingRun();
    twice.forEach((s, i) => swingNote(run, i, (s.beat + (i >= 16 ? 8 : 0)) * 500, true));
    expect(measureSwing(twice, run)).toHaveLength(7 + 8); // the beat into the repeat has no next beat to time
  });
  it('a pickup counts back from its end', () => {
    expect(at(score([[0], [0, 0.5]], '4/4', 0.5))).toEqual([0.17, 0.5, 1.17]);
    expect(at(score([[0, 0.5, 1], [0]], '4/4', 1.5))).toEqual([0.17, 0.5, 1.17, 1.5]);
  });
  it('Keep going: same lap length and clicks, the cursor reaches the off-beat later', () => {
    const swung = swingSteps(eightBars, 2 / 3);
    expect(lapBeats(swung, 0, 15)).toBe(lapBeats(eightBars, 0, 15));
    expect(lapClicks(swung, 0, 15)).toEqual(lapClicks(eightBars, 0, 15));
    const run = startKeep(0, 15, 60, 0);
    expect([stepAt(run, eightBars, 600), stepAt(run, swung, 600), stepAt(run, swung, 680)]).toEqual([1, 0, 1]);
  });
});

describe('Keep going in a swing piece', () => {
  // Different notes side by side, so a note can only count for its own step.
  const tune = eightBars.map((s, i) => ({ ...s, notes: [60 + (i % 8)] }));
  const lap = (steps: ScoreStep[], share: number, bpm: number, nudge = 0) => {
    const run = startKeep(0, tune.length - 1, bpm, 0);
    swingSteps(tune, share).forEach((s) => keepNote(run, steps, s.notes[0], (s.beat * 60000) / bpm + nudge));
    const { hit, wrong } = closeLap(run, steps, false);
    return [hit, wrong];
  };
  it('even or swung, slow or fast, right notes are right', () => {
    const swung = swingSteps(tune, 2 / 3);
    for (const bpm of [50, 60, 80, 120, 180]) for (const share of [0.5, 0.54, 0.6, 2 / 3]) for (const nudge of [-40, 0, 40]) {
      expect([bpm, share, nudge, ...lap(swung, share, bpm, nudge)]).toEqual([bpm, share, nudge, 32, 0]);
    }
  });
});

describe('measuring his swing', () => {
  const verdict = (run: SwingRun, steps = eightBars, marked: number | null = 144) => evenBars(steps, measureSwing(steps, run), 2 / 3, marked);
  it('hears what he played', () => {
    for (const share of [0.5, 0.6, 2 / 3]) expect(swingFigure(measureSwing(eightBars, play(eightBars, share)))!.share).toBeCloseTo(share, 2);
    expect(swingFigure(measureSwing(eightBars, play(eightBars, 0.5)))).toMatchObject({ firstBar: 1, lastBar: 4, beats: 15, bpm: 120 });
    expect(swingFigure([])).toBeNull();
  });
  it('even eighths are named with their bars; swung ones are not', () => {
    expect(verdict(play(eightBars, 0.5))).toMatchObject({ firstBar: 1, lastBar: 4 });
    expect(verdict(play(eightBars, 0.62))).toBeNull();
  });
  it('names only the bars that came out even', () => {
    const steps = score([EIGHTHS, EIGHTHS, EIGHTHS, EIGHTHS, EIGHTHS]);
    const swung = swingSteps(steps, 2 / 3);
    const run = play(steps, 0.5, 120, (i, t) => (steps[i].measure <= 2 ? swung[i].beat * 500 : t));
    expect(verdict(run, steps)).toMatchObject({ firstBar: 3, lastBar: 5 });
  });
  it('fast playing may be evener', () => {
    expect(verdict(play(eightBars, 0.55, 120))).not.toBeNull();
    expect(verdict(play(eightBars, 0.55, 190))).toBeNull();
  });
  it('says nothing well under the marked tempo', () => {
    expect(verdict(play(eightBars, 0.5, 80))).toBeNull();
    expect(verdict(play(eightBars, 0.5, 80), eightBars, null)).not.toBeNull();
    expect(verdict(play(eightBars, 0.5, 90))).not.toBeNull();
  });
  it('says nothing about under 8 beats', () => {
    const two = score([EIGHTHS, [0, 1, 2, 3], [0]]);
    expect(measureSwing(two, play(two, 0.5))).toHaveLength(4);
    expect(verdict(play(two, 0.5), two)).toBeNull();
  });
  it('a stop, a wrong note, a missing note or a rolled chord is not measured', () => {
    const count = (run: SwingRun, steps = eightBars) => measureSwing(steps, run).length;
    // He waits half a second before one off-beat: only that beat drops out, the rest carry on.
    const waited = play(eightBars, 0.5, 120, (i, t) => (i >= 9 ? t + 500 : t));
    expect(count(waited)).toBe(14);
    expect(swingFigure(measureSwing(eightBars, waited))!.share).toBeCloseTo(0.5);
    const wrong = play(eightBars, 0.5);
    swingNote(wrong, 9, 2300, false);
    expect(count(wrong)).toBe(14);
    const carried = play(eightBars, 0.5);
    carried.struck.delete(10); // on-beat of one beat, end of the one before
    expect(count(carried)).toBe(13);
    const chords = eightBars.map((s, i) => (i === 9 ? { ...s, notes: [60, 64] } : s));
    const rolled = play(chords, 0.5);
    swingNote(rolled, 9, rolled.struck.get(9)![0] + 100, true);
    expect(count(rolled, chords)).toBe(14);
    const half = play(chords, 0.5); // the other note of the chord was still held, so not struck
    expect(count(half, chords)).toBe(14);
  });
  it('slowing down is not swing', () => {
    // Each beat longer than the last, eighths even within it.
    const slow = play(eightBars, 0.5, 120, (_i, t) => t * (1 + t / 40000));
    for (const b of measureSwing(eightBars, slow)) expect(b.share).toBeLessThan(0.52);
  });
  it('written triplets are never measured', () => {
    const t = score([[0, 1 / 3, 2 / 3, 1, 4 / 3, 5 / 3, 2, 3], [0]]);
    expect(measureSwing(t, play(t, 0.5))).toEqual([]);
  });
  it('a bar with nothing to swing sits inside the run; one we could not measure ends it', () => {
    const steps = score([EIGHTHS, EIGHTHS, [0, 1, 2, 3], EIGHTHS, [0]]);
    expect(verdict(play(steps, 0.5), steps)).toMatchObject({ firstBar: 1, lastBar: 4, beats: 12 });
    const five = score([EIGHTHS, EIGHTHS, EIGHTHS, EIGHTHS, EIGHTHS]);
    const run = play(five, 0.5);
    five.forEach((s, i) => { if (s.measure === 3) run.spoiled.add(i); });
    expect(verdict(run, five)).toBeNull(); // 7 beats before it, 7 after
  });
  it("the line is Karen's, with the bars", () => {
    expect(swingCard(verdict(play(eightBars, 0.5))!).text).toBe('Bars 1-4 came out even. This piece swings: long, short.');
  });
});

describe('a step with a grace run (#8892)', () => {
  it('its beats are not measured: the run takes time of its own', () => {
    const plain = measureSwing(eightBars, play(eightBars, 2 / 3));
    const graced = eightBars.map((s, i) => (i === 8 ? { ...s, grace: [[72]] } : s));
    const beats = measureSwing(graced, play(graced, 2 / 3));
    expect(beats.length).toBe(plain.length - 2);
  });
});
