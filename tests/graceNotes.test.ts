import { describe, expect, it } from 'vitest';
import { graceGroups, heldOverNotes, ScoreFollower, type ScoreStep } from '../src/renderer/engine/ScoreFollower';
import { keepNote, type KeepRun } from '../src/renderer/engine/KeepGoing';
import { overrunNote, startOverrun } from '../src/renderer/engine/Overrun';

// #8892: Saint Louis Blues. Printed bars 20/24: C5 E5 G5 A5 as grace notes into C6, over a bass C.
// Printed bar 17: a single Eb5 grace.
const run = (graceWith = [48]): ScoreStep => ({
  notes: [...graceWith.length ? [84, 48] : [84]], grace: [[72], [76], [79], [81]], graceWith, beat: 1, measure: 21,
});
const before: ScoreStep = { notes: [62], beat: 0, measure: 20 };
const after: ScoreStep = { notes: [64], beat: 2, measure: 22 };
const slow = (f: ScoreFollower, midis: number[], from = 10_000) => midis.map((m, i) => f.noteOn(m, from + i * 1000));
const at = (step = run()) => new ScoreFollower([step, after]);

describe('keys still held from a tie (#8893)', () => {
  it('keeps a tie that is still sounding and a tied-over note, not a plain long note', () => {
    const tied = { id: 'G6', NoteTie: {} };
    const long = { id: 'C2' };
    const over = { id: 'E5', NoteTie: {} };
    expect(heldOverNotes<{ id: string; NoteTie?: unknown }>([tied, long], [over])).toEqual([tied, over]);
  });
});

describe('grace runs (#8892)', () => {
  it('waits for each little note in turn at any speed, then the main notes', () => {
    const f = at();
    for (const [i, midi] of [72, 76, 79, 81].entries()) {
      expect([f.graceIndex, f.expected]).toEqual([i, [midi]]);
      expect(f.noteOn(midi, 1000 * (i + 1))).toMatchObject({ kind: 'partial', grace: true });
    }
    expect([f.graceIndex, f.expected]).toEqual([null, [84, 48]]);
    expect(slow(f, [84, 48]).map((r) => r.kind)).toEqual(['partial', 'advance']);
  });

  it('asks for a single grace note first', () => {
    const f = at({ notes: [76, 36], grace: [[75]], graceWith: [36], beat: 0, measure: 18 });
    expect(f.expected).toEqual([75]);
    expect(slow(f, [75, 76, 36]).map((r) => r.kind)).toEqual(['partial', 'partial', 'advance']);
  });

  it('counts the bass struck before or during a slow run', () => {
    const f = at();
    expect(slow(f, [48, 72, 76, 79, 81]).every((r) => r.kind === 'partial')).toBe(true);
    expect(f.noteOn(84, 20_000)).toMatchObject({ kind: 'advance' });
  });

  it('works with the right hand alone, and the left hand has no run', () => {
    const right = at(run([]));
    expect(slow(right, [72, 76, 79, 81, 84]).at(-1)).toMatchObject({ kind: 'advance' });
    const left = at({ notes: [48], beat: 1, measure: 21 });
    expect(left.noteOn(48, 1000)).toMatchObject({ kind: 'advance' });
  });

  it('takes a smudged fast roll in any order, main note and all', () => {
    const f = at();
    const got = [76, 72, 79, 84, 48, 81].map((m, i) => f.noteOn(m, 1000 + i * 60));
    expect(got.map((r) => r.kind)).toEqual(['partial', 'partial', 'partial', 'partial', 'partial', 'advance']);
  });

  it('holds a slow run to its order without restarting it', () => {
    const f = at();
    slow(f, [72]);
    expect(f.noteOn(79, 12_000)).toMatchObject({ kind: 'wrong', grace: true, expected: [76] });
    expect(f.expected).toEqual([76]);
  });

  it('drops a lone early note that no roll followed', () => {
    const f = at();
    expect(f.noteOn(79, 1000).kind).toBe('partial');
    expect(slow(f, [72, 76]).map((r) => r.kind)).toEqual(['partial', 'partial']);
    expect(f.expected).toEqual([79]);
  });

  it('calls skipping the run a miss', () => {
    expect(at().noteOn(84, 1000)).toMatchObject({ kind: 'wrong', grace: true });
  });

  it('asks for the run again on each lap of a loop that starts on its bar', () => {
    const f = new ScoreFollower([before, run(), after]);
    f.setRange(1, 2);
    expect(f.expected).toEqual([72]);
    slow(f, [72, 76, 79, 81, 84, 48]);
    expect(f.noteOn(64, 30_000)).toMatchObject({ kind: 'loop', to: 1 });
    expect(f.expected).toEqual([72]);
  });

  it('wraps a loop that ends on its bar after the main notes', () => {
    const f = new ScoreFollower([before, run()]);
    f.setRange(0, 1);
    slow(f, [62]);
    expect(slow(f, [72, 76, 79, 81, 84, 48], 20_000).at(-1)).toMatchObject({ kind: 'loop', to: 0 });
  });

  it('wants a grace note struck even when its key is ringing, and never calls it a graze', () => {
    const f = new ScoreFollower([{ notes: [72], beat: 0, measure: 1 }, { ...run(), ringing: [72] }]);
    f.noteOn(72, 1000);
    expect(f.expected).toEqual([72]);
    expect(f.noteOn(72, 1300, new Set([72]))).toMatchObject({ kind: 'partial', grace: true });
    const g = new ScoreFollower([before, run()]);
    g.noteOn(62, 1000);
    expect(g.noteOn(72, 1020)).toMatchObject({ kind: 'partial' });
  });

  it('lets him step past a run he cannot play, and starts it over on the way back', () => {
    const f = at();
    slow(f, [72, 76]);
    f.seek(1);
    expect(f.expected).toEqual([64]);
    f.seek(0);
    expect(f.expected).toEqual([72]);
  });

  it('never marks a grace note wrong in Keep going', () => {
    const steps = [before, run()];
    const k = {
      first: 0, last: 1, bpm: 60, startMs: 0, struck: new Map(), wrong: 0, wrongBars: new Map(), over: null,
    } as unknown as KeepRun;
    expect(keepNote(k, steps, 72, 500)).toBe('ignored');
    expect(k.wrong).toBe(0);
  });

  it('groups grace notes by written chord, two hands lining up on their last', () => {
    const e = [{}, {}, {}];
    expect(graceGroups([
      { midi: 72, staff: 0, entry: e[0] }, { midi: 76, staff: 0, entry: e[0] }, { midi: 79, staff: 0, entry: e[1] },
      { midi: 48, staff: 1, entry: e[2] },
    ])).toEqual([[72, 76], [79, 48]]);
  });
});

describe('a loop ending just before a grace run (#8892)', () => {
  it('carrying on into the little notes is an overrun, not a wrong note', () => {
    const steps = [before, run(), after];
    const o = startOverrun(steps, 0, 1000);
    for (const midi of run().grace!.flat()) expect(overrunNote(o, steps, midi, 1100)).toBe(true);
    for (const midi of run().notes) expect(overrunNote(o, steps, midi, 1200)).toBe(true);
    expect(overrunNote(o, steps, after.notes[0], 1300)).toBe(true);
  });
});
