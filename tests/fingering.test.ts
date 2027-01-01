import { describe, expect, it } from 'vitest';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import {
  holdsOf,
  planSpread,
  setFingering,
  spreadFingering,
  setHold,
  type Digit,
  type FingerTarget,
  type XmlImpl,
} from '../src/shared/fingering';
import {
  fingersLowToHigh, nextFinger, passLoopEdge, prevPlayable, stepBar, stepForWheel, stepOfBar, wheelNotch, wheelZone, type WheelHit, type WheelRun,
} from '../src/renderer/components/score/noteEdit';

describe('wheelNotch (#10259)', () => {
  const run = (events: [number, number][]) => {
    const w: WheelRun = { at: -Infinity, delta: 0, dir: 0 };
    return events.map(([delta, at]) => wheelNotch(w, delta, at));
  };

  it('one mouse notch moves once, however small or large', () => {
    for (const d of [1, 4, 100, 120, 500]) {
      expect(run([[d, 0]])).toEqual([1]);
      expect(run([[-d, 0]])).toEqual([-1]);
    }
  });

  it('separate slow notches each move', () => {
    expect(run([[4, 0], [4, 200], [4, 400]])).toEqual([1, 1, 1]);
  });

  it('a fast spin moves per notch', () => {
    expect(run([[100, 0], [100, 20], [100, 40]])).toEqual([1, 1, 1]);
  });

  it("a trackpad's stream of small deltas moves once per 100, not per event", () => {
    const moved = run(Array.from({ length: 61 }, (_, i): [number, number] => [5, i * 16])).filter(Boolean);
    expect(moved.length).toBe(4);
  });

  it('a burst from one notch does not overshoot', () => {
    expect(run([[10, 0], [10, 8], [10, 16]])).toEqual([1, 0, 0]);
  });

  it('turning around moves at once', () => {
    expect(run([[100, 0], [-1, 10]])).toEqual([1, -1]);
  });

  it('a zero delta moves nothing', () => {
    expect(run([[0, 0]])).toEqual([0]);
  });
});

describe('stepBar (#10254)', () => {
  it('goes higher on the way up, lower on the way down', () => {
    expect(stepBar(20, -1)).toBe(21);
    expect(stepBar(20, 1)).toBe(19);
  });
  it('stops at the first and last bars', () => {
    expect(stepBar(1, 1, 30)).toBe(1);
    expect(stepBar(30, -1, 30)).toBe(30);
  });
  it('has nothing to step from an empty box', () => {
    expect(stepBar(null, -1, 30)).toBeNull();
  });
});

describe('stepForWheel (#10259)', () => {
  const n = (...keys: number[]) => ({ notes: keys });
  const steps = [n(60), n(), n(62), n(64), n()];

  it('moves one playable note each way, skipping a tie-only step', () => {
    expect(stepForWheel(steps, 2, 1, null)).toBe(3);
    expect(stepForWheel(steps, 2, -1, null)).toBe(0);
    expect(stepForWheel(steps, 0, 1, null)).toBe(2);
  });

  it('stays put at the ends', () => {
    expect(stepForWheel(steps, 0, -1, null)).toBeNull();
    expect(stepForWheel(steps, 3, 1, null)).toBeNull();
  });

  it('comes back from past the end of the piece', () => {
    expect(stepForWheel(steps, 5, -1, null)).toBe(3);
  });

  it('stops at the edges of a loop', () => {
    const loop = { first: 2, last: 3 };
    expect(stepForWheel(steps, 2, -1, loop)).toBeNull();
    expect(stepForWheel(steps, 3, 1, loop)).toBeNull();
    expect(stepForWheel(steps, 2, 1, loop)).toBe(3);
  });

  it('moves freely once outside the loop', () => {
    expect(stepForWheel(steps, 0, 1, { first: 2, last: 3 })).toBe(2);
    expect(stepForWheel([...steps, n(65), n(67)], 5, 1, { first: 2, last: 3 })).toBe(6);
  });
});

describe('fingersLowToHigh (#10256)', () => {
  type Mark = { finger: boolean; pitch?: number; label: string };
  const sort = (marks: Mark[]) => {
    fingersLowToHigh(marks, (m) => m.finger, (m) => m.pitch);
    return marks.map((m) => m.label);
  };
  const f = (label: string, pitch?: number): Mark => ({ finger: true, pitch, label });

  it('puts a chord written high first low to high', () => {
    expect(sort([f('D3=2', 50), f('B2=4', 47)])).toEqual(['B2=4', 'D3=2']);
  });

  it('leaves a chord already low to high, and doing it twice changes nothing', () => {
    const marks = [f('B2=4', 47), f('D3=2', 50)];
    expect(sort(marks)).toEqual(['B2=4', 'D3=2']);
    expect(sort(marks)).toEqual(['B2=4', 'D3=2']);
  });

  it('keeps non-finger marks in their slots', () => {
    const string: Mark = { finger: false, label: 'string' };
    expect(sort([f('high', 60), string, f('low', 40)])).toEqual(['low', 'string', 'high']);
  });

  it('keeps the file order for marks of equal or unknown pitch', () => {
    expect(sort([f('a'), f('b')])).toEqual(['a', 'b']);
  });
});

const impl: XmlImpl = {
  parse: s => new DOMParser().parseFromString(s, 'text/xml') as unknown as Document,
  serialize: d => new XMLSerializer().serializeToString(d as never),
};

const target: FingerTarget = { measure: 1, staff: 1, onset: 0, midi: 60 };

function note(
  step = 'C',
  octave = 4,
  extra = '',
  prefix = '',
  alter = '',
): string {
  return `<note>${prefix}<pitch><step>${step}</step>${alter}<octave>${octave}</octave></pitch><duration>4</duration>${extra}</note>`;
}

function score(body: string): string {
  return `<score-partwise><part id="P1"><measure number="99"><attributes><divisions>4</divisions></attributes>${body}</measure></part></score-partwise>`;
}

function edited(
  xml: string,
  selected: FingerTarget = target,
  digit: Digit | null = '3',
): Document {
  const result = setFingering(xml, selected, digit, impl);
  expect(result.ok).toBe(true);
  if (!result.ok) {
    throw new Error(result.reason);
  }
  return impl.parse(result.xml);
}

function fingerings(element: Document | Element): string[] {
  const found = element.getElementsByTagName('fingering');
  const result: string[] = [];
  for (let i = 0; i < found.length; i += 1) {
    result.push(found.item(i)?.textContent || '');
  }
  return result;
}

describe('setFingering', () => {
  it('adds fingering to a single note by measure position', () => {
    expect(fingerings(edited(score(note())))).toEqual(['3']);
  });

  it('replaces every existing fingering and keeps other technique marks', () => {
    const marks = '<notations><technical><fingering>1</fingering><up-bow/></technical><technical><fingering>2</fingering></technical></notations>';
    const doc = edited(score(note('C', 4, marks)));
    expect(fingerings(doc)).toEqual(['3']);
    expect(doc.getElementsByTagName('up-bow').length).toBe(1);
    expect(doc.getElementsByTagName('notations').length).toBe(1);
  });

  it('removes fingering and drops empty technical and notations', () => {
    const marks = '<notations>\n<technical>\n<fingering>1</fingering>\n</technical>\n</notations>';
    const doc = edited(score(note('C', 4, marks)), target, null);
    expect(fingerings(doc)).toEqual([]);
    expect(doc.getElementsByTagName('technical').length).toBe(0);
    expect(doc.getElementsByTagName('notations').length).toBe(0);
  });

  it('keeps other notation content when removing fingering', () => {
    const marks = '<notations><technical><fingering>1</fingering><up-bow/></technical><slur type="start"/></notations>';
    const doc = edited(score(note('C', 4, marks)), target, null);
    expect(fingerings(doc)).toEqual([]);
    expect(doc.getElementsByTagName('technical').length).toBe(1);
    expect(doc.getElementsByTagName('slur').length).toBe(1);
  });

  it('selects a chord note by midi at the shared onset', () => {
    const doc = edited(
      score(note() + note('E', 4, '', '<chord/>')),
      { ...target, midi: 64 },
    );
    const notes = doc.getElementsByTagName('note');
    expect(fingerings(notes.item(0)!)).toEqual([]);
    expect(fingerings(notes.item(1)!)).toEqual(['3']);
  });

  it('selects staff 2 after backup at onset zero', () => {
    const body = note('C', 4, '<staff>1</staff>') +
      '<backup><duration>4</duration></backup>' +
      note('C', 4, '<staff>2</staff>');
    const doc = edited(score(body), { ...target, staff: 2 });
    const notes = doc.getElementsByTagName('note');
    expect(fingerings(notes.item(0)!)).toEqual([]);
    expect(fingerings(notes.item(1)!)).toEqual(['3']);
  });

  it('uses the cursor after a forward', () => {
    const body = '<forward><duration>6</duration></forward>' + note();
    expect(fingerings(edited(score(body), { ...target, onset: 1.5 })))
      .toEqual(['3']);
  });

  it('rejects ambiguous notes in different voices', () => {
    const body = note('C', 4, '<voice>1</voice>') +
      '<backup><duration>4</duration></backup>' +
      note('C', 4, '<voice>2</voice>');
    const result = setFingering(score(body), target, '3', impl);
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.reason).toContain('ambiguous');
      expect(result.reason).toBe('ambiguous: 2 notes');
    }
  });

  it('rejects a missing match', () => {
    expect(setFingering(score(note()), { ...target, midi: 61 }, '3', impl))
      .toEqual({ ok: false, reason: 'no such note' });
  });

  it('rejects an out of range measure', () => {
    expect(setFingering(score(note()), { ...target, measure: 2 }, '3', impl))
      .toEqual({ ok: false, reason: 'measure out of range' });
  });

  it('matches B flat with alter -1', () => {
    const xml = score(note('B', 4, '', '', '<alter>-1</alter>'));
    expect(fingerings(edited(xml, { ...target, midi: 70 }))).toEqual(['3']);
  });

  it('inserts notations before the first lyric', () => {
    const doc = edited(score(note('C', 4, '<lyric><text>la</text></lyric>')));
    const selected = doc.getElementsByTagName('note').item(0)!;
    const tags: string[] = [];
    for (let i = 0; i < selected.childNodes.length; i += 1) {
      const node = selected.childNodes.item(i);
      if (node?.nodeType === 1) {
        tags.push((node as Element).localName);
      }
    }
    expect(tags).toEqual(['pitch', 'duration', 'notations', 'lyric', 'play']); // #9068: <play> keeps "was -"
  });

  it('carries divisions across measures and only uses the first part', () => {
    const xml = `<score-partwise><part id="P1">
      <measure number="12"><attributes><divisions>4</divisions></attributes></measure>
      <measure number="42"><forward><duration>6</duration></forward>${note()}</measure>
      </part><part id="P2"><measure>${note()}</measure></part></score-partwise>`;
    const doc = edited(xml, { ...target, measure: 2, onset: 1.5 });
    const parts = doc.getElementsByTagName('part');
    expect(fingerings(parts.item(0)!)).toEqual(['3']);
    expect(fingerings(parts.item(1)!)).toEqual([]);
  });

  it('does not advance for a grace note and skips rests and unpitched notes', () => {
    const body = '<note><grace/><pitch><step>D</step><octave>4</octave></pitch></note>' +
      note() +
      '<note><rest/><duration>0</duration></note>' +
      '<note><unpitched/><duration>0</duration></note>';
    const doc = edited(score(body));
    expect(fingerings(doc.getElementsByTagName('note').item(1)!)).toEqual(['3']);
  });

  it('creates elements in the parent namespace', () => {
    const xml = score(note()).replace(
      '<score-partwise>',
      '<score-partwise xmlns="urn:test:musicxml">',
    );
    const doc = edited(xml);
    expect(doc.getElementsByTagName('fingering').item(0)?.namespaceURI)
      .toBe('urn:test:musicxml');
  });

  it('rejects a score without a part', () => {
    expect(setFingering('<score-partwise/>', target, '3', impl))
      .toEqual({ ok: false, reason: 'no <part>' });
  });

  it('returns a failure when the parser throws', () => {
    const broken: XmlImpl = {
      parse: () => {
        throw new Error('parse error');
      },
      serialize: impl.serialize,
    };
    expect(setFingering('<', target, '3', broken))
      .toEqual({ ok: false, reason: 'parse error' });
  });
});

// #10146: Sorcerer's Apprentice bar 3, the 8va A-flat JP has him hold on the pedal.
describe('setHold / holdsOf', () => {
  const ab6 = { measure: 2, staff: 1, onset: 3, midi: 92 };
  const twoBars = `<score-partwise><part id="P1">
    <measure number="2"><attributes><divisions>2</divisions></attributes>${note('C', 4).replace('<duration>4', '<duration>18')}</measure>
    <measure number="3">${note('A', 5, '', '', '<alter>-1</alter>').replace('<duration>4', '<duration>6')}${note('A', 6, '<voice>1</voice><notations><slur type="start"/></notations><lyric><text>la</text></lyric>', '', '<alter>-1</alter>').replace('<duration>4', '<duration>3')}</measure>
  </part></score-partwise>`;

  it('adds a hold that holdsOf finds, after the lyric, keeping the slur', () => {
    const result = setHold(twoBars, ab6, true, impl);
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(holdsOf(result.xml, impl)).toEqual([ab6]);
    expect(result.xml).toContain('<lyric><text>la</text></lyric><play><other-play type="miditutor">hold</other-play></play>');
    expect(result.xml).toContain('<slur type="start"/>');
  });

  it('is idempotent and removes cleanly', () => {
    const once = setHold(twoBars, ab6, true, impl);
    if (!once.ok) throw new Error(once.reason);
    const twice = setHold(once.xml, ab6, true, impl);
    if (!twice.ok) throw new Error(twice.reason);
    expect(twice.xml.match(/other-play/g)?.length).toBe(2); // open + close tag: one mark
    const off = setHold(twice.xml, ab6, false, impl);
    if (!off.ok) throw new Error(off.reason);
    expect(off.xml).not.toContain('<play');
    expect(holdsOf(off.xml, impl)).toEqual([]);
  });

  it('refuses a note that is not there', () => {
    expect(setHold(twoBars, { ...ab6, midi: 80 }, true, impl)).toEqual({ ok: false, reason: 'no such note' });
  });

  it('keeps a play element that holds other things', () => {
    const withPlay = twoBars.replace('<lyric>', '<play><mute>straight</mute></play><lyric>');
    const on = setHold(withPlay, ab6, true, impl);
    if (!on.ok) throw new Error(on.reason);
    const off = setHold(on.xml, ab6, false, impl);
    if (!off.ok) throw new Error(off.reason);
    expect(off.xml).toContain('<play><mute>straight</mute></play>');
  });
});

describe('wheel steps (#10237)', () => {
  it('counts up from 1 and down from 5 on an empty note', () => {
    expect(nextFinger(null, true)).toBe('1');
    expect(nextFinger(undefined, false)).toBe('5');
  });
  it('steps a marked note and comes off past either end', () => {
    expect(nextFinger('3', true)).toBe('4');
    expect(nextFinger('3', false)).toBe('2');
    expect(nextFinger('5', true)).toBeNull();
    expect(nextFinger('1', false)).toBeNull();
  });
  it('finds the first step of the next or previous bar, not past the ends', () => {
    const steps = [{ measure: 1 }, { measure: 1 }, { measure: 2 }, { measure: 3 }];
    expect(stepOfBar(steps, 1, 1)).toBe(2);
    expect(stepOfBar(steps, 3, -1)).toBe(2);
    expect(stepOfBar(steps, 3, 1)).toBeNull();
    expect(stepOfBar(steps, 1, -1)).toBeNull();
  });
  it('Prev steps over a tie-only step instead of landing on it (#10245)', () => {
    const steps = [{ notes: [47, 49] }, { notes: [] }, { notes: [60] }, { notes: [] }, { notes: [62] }];
    expect(prevPlayable(steps, 2)).toBe(0);
    expect(prevPlayable(steps, 4)).toBe(2);
    expect(prevPlayable(steps, 1)).toBe(0);
    expect(prevPlayable(steps, 0)).toBeNull();
    expect(prevPlayable([{ notes: [] }, { notes: [60] }], 1)).toBeNull();
    expect(prevPlayable(steps, 99)).toBe(4);
  });
});

describe('passLoopEdge (#5560)', () => {
  const fresh = () => ({ from: -1, dir: 0, at: 0 });
  it('stops at the first notch into the edge, passes the next one after a pause', () => {
    const e = fresh();
    expect(passLoopEdge(e, 7, 1, 1000)).toBe(false);
    expect(passLoopEdge(e, 7, 1, 1700)).toBe(true);
  });
  it('fast notches keep stopping, however many', () => {
    const e = fresh();
    const hits = [1000, 1200, 1400, 1600, 1800, 2000].map((t) => passLoopEdge(e, 7, 1, t));
    expect(hits.every((h) => !h)).toBe(true);
    expect(passLoopEdge(e, 7, 1, 2700)).toBe(true);
  });
  it('a different note or the other edge starts over', () => {
    const e = fresh();
    passLoopEdge(e, 7, 1, 1000);
    expect(passLoopEdge(e, 3, 1, 5000)).toBe(false);
    expect(passLoopEdge(e, 3, -1, 9000)).toBe(false);
    expect(passLoopEdge(e, 3, -1, 9700)).toBe(true);
  });
  it('after passing, coming back to the edge stops again', () => {
    const e = fresh();
    passLoopEdge(e, 7, 1, 1000);
    passLoopEdge(e, 7, 1, 2000);
    expect(passLoopEdge(e, 7, 1, 9000)).toBe(false);
  });
});

describe('spreadFingering (#5947)', () => {
  const mark = (digit: string) =>
    `<notations><technical><fingering>${digit}</fingering></technical></notations>`;

  const bars = (...bodies: string[]) =>
    `<score-partwise><part id="P1">${bodies.map((body, i) =>
      `<measure number="${i + 1}"><attributes><divisions>4</divisions></attributes>${body}</measure>`,
    ).join('')}</part></score-partwise>`;

  const byNote = (xml: string) => {
    const notes = impl.parse(xml).getElementsByTagName('note');
    return Array.from({ length: notes.length }, (_, i) => fingerings(notes.item(i)!));
  };

  const apply = (xml: string, selected: FingerTarget = target) => {
    const result = spreadFingering(xml, selected, impl);
    expect(result.ok).toBe(true);
    if (!result.ok) throw new Error(result.reason);
    return result;
  };

  it('spreads a single note across bars and onsets, leaving the picked spot alone', () => {
    const xml = bars(note('C', 4, mark('3')), note() + note());
    const preview = planSpread(xml, target, impl);
    expect(preview).toEqual({
      ok: true,
      plan: {
        pattern: [60],
        fingers: { 60: '3' },
        matches: [
          [{ ...target, measure: 2 }],
          [{ ...target, measure: 2, onset: 1 }],
        ],
      },
      spots: 2,
      applicable: 2,
      skipped: 0,
    });
    const result = apply(xml);
    expect(result).toMatchObject({ spots: 2, applied: 2, skipped: 0 });
    expect(byNote(result.xml)).toEqual([['3'], ['3'], ['3']]);
    expect(byNote(xml)).toEqual([['3'], [], []]);
  });

  it('spreads both interval digits by pitch when the note order is reversed', () => {
    const xml = bars(
      note('C', 4, mark('1')) + note('E', 4, mark('3'), '<chord/>'),
      note('E') + note('C', 4, '', '<chord/>'),
    );
    const result = apply(xml, { ...target, midi: 64 });
    expect(result).toMatchObject({ spots: 1, applied: 2, skipped: 0 });
    expect(byNote(result.xml)).toEqual([['1'], ['3'], ['3'], ['1']]);
  });

  it('spreads all three chord digits to their own pitches', () => {
    const xml = bars(
      note('C', 4, mark('1')) +
        note('E', 4, mark('3'), '<chord/>') +
        note('G', 4, mark('5'), '<chord/>'),
      note('G') + note('C', 4, '', '<chord/>') + note('E', 4, '', '<chord/>'),
    );
    const result = apply(xml);
    expect(result).toMatchObject({ spots: 1, applied: 3, skipped: 0 });
    expect(byNote(result.xml)).toEqual([['1'], ['3'], ['5'], ['5'], ['1'], ['3']]);
  });

  it('leaves the same pitches on another staff untouched', () => {
    const xml = bars(
      note('C', 4, mark('2')),
      note('C', 4, '<staff>1</staff>') +
        '<backup><duration>4</duration></backup>' +
        note('C', 4, '<staff>2</staff>'),
    );
    const result = apply(xml);
    expect(result).toMatchObject({ spots: 1, applied: 1, skipped: 0 });
    expect(byNote(result.xml)).toEqual([['2'], ['2'], []]);
  });

  it('counts a different existing digit as skipped and preserves it', () => {
    const xml = bars(note('C', 4, mark('2')), note('C', 4, mark('4')), note());
    const preview = planSpread(xml, target, impl);
    expect(preview).toMatchObject({ ok: true, spots: 2, applicable: 1, skipped: 1 });
    const result = apply(xml);
    expect(result).toMatchObject({ spots: 1, applied: 1, skipped: 1 });
    expect(byNote(result.xml)).toEqual([['2'], ['4'], ['2']]);
  });

  it('treats the same existing digit as a no-op', () => {
    const xml = bars(note('C', 4, mark('2')), note('C', 4, mark('2')));
    expect(planSpread(xml, target, impl))
      .toMatchObject({ ok: true, spots: 1, applicable: 0, skipped: 0 });
    const result = apply(xml);
    expect(result).toMatchObject({ spots: 0, applied: 0, skipped: 0 });
    expect(byNote(result.xml)).toEqual([['2'], ['2']]);
  });

  it('does not match the same pitch classes in another octave', () => {
    const xml = bars(
      note('C', 4, mark('1')) + note('E', 4, mark('3'), '<chord/>'),
      note('C', 5) + note('E', 5, '', '<chord/>'),
    );
    for (const run of [planSpread, spreadFingering]) {
      expect(run(xml, target, impl)).toEqual({ ok: false, reason: 'no matching spots' });
    }
  });

  it('excludes tie stops, including a stop that also starts a tie', () => {
    const xml = bars(
      note('C', 4, mark('2')),
      note('C', 4, '', '<tie type="stop"/><tie type="start"/>'),
      note('C', 4, '', '<tie type="start"/>'),
    );
    const result = apply(xml);
    expect(result).toMatchObject({ spots: 1, applied: 1, skipped: 0 });
    expect(byNote(result.xml)).toEqual([['2'], [], ['2']]);
  });

  it('excludes grace notes from both the picked pattern and matching spots', () => {
    const grace = note('D', 4, mark('4'), '<grace/>').replace('<duration>4</duration>', '');
    const xml = bars(
      grace + note('C', 4, mark('2')),
      grace + note(),
      note('C', 4, '', '<grace/>').replace('<duration>4</duration>', ''),
    );
    expect(planSpread(xml, target, impl))
      .toMatchObject({ ok: true, plan: { pattern: [60], fingers: { 60: '2' } }, spots: 1 });
    const result = apply(xml);
    expect(result).toMatchObject({ spots: 1, applied: 1, skipped: 0 });
    expect(byNote(result.xml)).toEqual([['4'], ['2'], ['4'], ['2'], []]);
  });

  it('previews exactly the number applied and leaves unassigned pitches alone', () => {
    const interval = (extra = '') =>
      note('C', 4, extra) + note('E', 4, '', '<chord/>');
    const xml = bars(interval(mark('1')), interval(), interval(mark('4')), interval(mark('1')));
    const preview = planSpread(xml, target, impl);
    expect(preview.ok).toBe(true);
    if (!preview.ok) throw new Error(preview.reason);
    const result = apply(xml);
    expect(preview).toMatchObject({ spots: 3, applicable: 1, skipped: 1 });
    expect(preview.applicable).toBe(result.applied);
    expect(result).toMatchObject({ spots: 1, skipped: 1 });
    expect(byNote(result.xml)).toEqual([['1'], [], ['1'], [], ['4'], [], ['1'], []]);
  });

  it('reads the first fingering across technical and notations elements', () => {
    const marks = '<notations><technical><up-bow/></technical></notations>' +
      `<notations><technical><fingering>3</fingering><fingering>5</fingering></technical></notations>`;
    const result = apply(bars(note('C', 4, marks), note()));
    expect(byNote(result.xml)).toEqual([['3', '5'], ['3']]);
  });

  it('rejects an unfingered picked spot and does not use a later digit', () => {
    for (const extra of ['', mark('0'), mark('x') + mark('3')]) {
      const xml = bars(note('C', 4, extra), note());
      for (const run of [planSpread, spreadFingering]) {
        expect(run(xml, target, impl))
          .toEqual({ ok: false, reason: 'nothing fingered on that spot' });
      }
    }
  });

  it('returns failures for a missing target and parser errors without throwing', () => {
    const broken: XmlImpl = {
      parse: () => { throw new Error('parse error'); },
      serialize: impl.serialize,
    };
    for (const run of [planSpread, spreadFingering]) {
      expect(run(bars(note()), { ...target, midi: 61 }, impl))
        .toEqual({ ok: false, reason: 'no such note' });
      expect(run('<', target, broken)).toEqual({ ok: false, reason: 'parse error' });
      expect(run('<parsererror/>', target, impl)).toEqual({ ok: false, reason: 'parse error' });
    }
  });

  it('parses one document and serializes once when applying multiple digits', () => {
    const xml = bars(
      note('C', 4, mark('1')) + note('E', 4, mark('3'), '<chord/>'),
      note() + note('E', 4, '', '<chord/>'),
    );
    let parses = 0;
    let serializations = 0;
    const counted: XmlImpl = {
      parse: source => { parses += 1; return impl.parse(source); },
      serialize: doc => { serializations += 1; return impl.serialize(doc); },
    };
    expect(planSpread(xml, target, counted)).toMatchObject({ ok: true, applicable: 2 });
    expect(parses).toBe(1);
    expect(serializations).toBe(0);
    parses = 0;
    expect(spreadFingering(xml, target, counted)).toMatchObject({ ok: true, applied: 2 });
    expect(parses).toBe(1);
    expect(serializations).toBe(1);
  });
});

describe('wheel by where the pointer is (#9103)', () => {
  const el = (tag: string, more: Partial<WheelHit> = {}): WheelHit => ({ tag, ...more });
  const panel = el('div', { testid: 'score-panel' });
  const strip = el('div', { testid: 'keyboard-strip' });

  it('a key sets fingers, the mini staff steps, the score keeps its rules', () => {
    expect(wheelZone([el('rect', { midi: true }), el('svg'), strip])).toBe('keys');
    expect(wheelZone([el('path'), el('svg'), el('div', { testid: 'mini-staff-band' }), strip])).toBe('mini');
    expect(wheelZone([el('path'), el('svg'), el('div'), panel, el('main')])).toBe('score');
  });

  it('anywhere else is previous/next', () => {
    expect(wheelZone([el('span'), el('div'), el('main')])).toBe('else');
    expect(wheelZone([strip])).toBe('else'); // between the keys
    expect(wheelZone([])).toBe('else');
  });

  it('a box, menu or list with a wheel of its own is left alone', () => {
    expect(wheelZone([el('input'), el('label')])).toBe('none');
    expect(wheelZone([el('select')])).toBe('none');
    expect(wheelZone([el('button'), el('div', { fixed: true })])).toBe('none'); // the More menu, the finger box
    expect(wheelZone([el('li'), el('ul', { scrolls: true })])).toBe('none');
    expect(wheelZone([el('div', { role: 'dialog' })])).toBe('none');
  });

  it('the innermost answer wins', () => {
    expect(wheelZone([el('rect', { midi: true }), el('div', { fixed: true })])).toBe('keys');
    expect(wheelZone([el('input'), panel])).toBe('none');
  });
});

describe('the wheel skips fingers the chord already has (#9101)', () => {
  const used = (...d: string[]) => new Set(d);
  it('an empty key starts at the first free finger, either way', () => {
    expect(nextFinger(null, true, used('1'))).toBe('2');
    expect(nextFinger(null, true, used('1', '2', '3'))).toBe('4');
    expect(nextFinger(null, false, used('5'))).toBe('4');
  });
  it('steps past used fingers, both ways, and goes empty past the last free one', () => {
    expect(nextFinger('2', true, used('3', '4'))).toBe('5');
    expect(nextFinger('4', false, used('3', '2'))).toBe('1');
    expect(nextFinger('4', true, used('5'))).toBeNull();
    expect(nextFinger('2', false, used('1'))).toBeNull();
  });
  it('all used: nothing to give', () => {
    expect(nextFinger(null, true, used('1', '2', '3', '4', '5'))).toBeNull();
  });
  it('no chord: as before', () => {
    expect(nextFinger('3', true)).toBe('4');
    expect(nextFinger('5', true)).toBeNull();
  });
});
