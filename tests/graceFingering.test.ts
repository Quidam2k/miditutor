// #9102: a grace note can be fingered like any other, and never in place of the note it leads to.
import { describe, expect, it } from 'vitest';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import { hasNote, marksOf, noteKey, ownFingersOf, sameNote, scoreFingerOf, setFingering, setHold, type XmlImpl } from '../src/shared/fingering';
import { applyQueued } from '../src/renderer/components/score/unsavedEdits';

const impl: XmlImpl = {
  parse: (x) => new DOMParser().parseFromString(x, 'text/xml') as unknown as Document,
  serialize: (d) => new XMLSerializer().serializeToString(d as never),
};

const note = (step: string, octave: number, finger: string | null, grace = false) =>
  `<note>${grace ? '<grace slash="yes"/>' : ''}<pitch><step>${step}</step><octave>${octave}</octave></pitch>` +
  `${grace ? '' : '<duration>2</duration>'}` +
  `${finger ? `<notations><technical><fingering>${finger}</fingering></technical></notations>` : ''}</note>`;

// Bar 1: a grace D5 (finger 2) before E5 (finger 3). Bar 2: a grace E5 (no finger) before E5 (finger 4).
const SCORE = `<?xml version="1.0"?><score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>1</divisions></attributes>${note('D', 5, '2', true)}${note('E', 5, '3')}</measure>
<measure number="2">${note('E', 5, null, true)}${note('E', 5, '4')}</measure>
</part></score-partwise>`;

const D5 = 74;
const E5 = 76;
const fingers = (xml: string) => [...xml.matchAll(/<fingering>(\d)<\/fingering>/g)].map((m) => m[1]);

describe('grace note fingering (#9102)', () => {
  it('a grace note is found only as a grace note', () => {
    expect(hasNote(SCORE, { measure: 1, staff: 1, onset: 0, midi: D5, grace: true }, impl)).toBe(true);
    expect(hasNote(SCORE, { measure: 1, staff: 1, onset: 0, midi: D5 }, impl)).toBe(false);
    const r = setFingering(SCORE, { measure: 1, staff: 1, onset: 0, midi: D5 }, '1', impl);
    expect(r).toEqual({ ok: false, reason: 'no such note' });
  });

  it('sets, changes and removes a grace finger, leaving the main note alone', () => {
    const grace = { measure: 1, staff: 1, onset: 0, midi: D5, grace: true as const };
    const set = setFingering(SCORE, grace, '1', impl);
    if (!set.ok) throw new Error(set.reason);
    expect(fingers(set.xml)).toEqual(['1', '3', '4']);
    expect(scoreFingerOf(set.xml, grace, impl)).toEqual({ score: '2', now: '1' });
    expect(ownFingersOf(set.xml, impl)).toEqual([{ ...grace, was: '2', origin: 'replaced' }]);
    const gone = setFingering(set.xml, grace, null, impl);
    if (!gone.ok) throw new Error(gone.reason);
    expect(fingers(gone.xml)).toEqual(['3', '4']);
    const back = setFingering(gone.xml, grace, '2', impl);
    if (!back.ok) throw new Error(back.reason);
    expect(fingers(back.xml)).toEqual(['2', '3', '4']);
    expect(back.xml).not.toContain('was ');
  });

  it('a grace and its main note of the same pitch are told apart both ways', () => {
    const main = { measure: 2, staff: 1, onset: 0, midi: E5 };
    const grace = { ...main, grace: true as const };
    const onMain = setFingering(SCORE, main, '5', impl);
    if (!onMain.ok) throw new Error(onMain.reason);
    expect(fingers(onMain.xml)).toEqual(['2', '3', '5']);
    expect(scoreFingerOf(onMain.xml, grace, impl)).toEqual({ score: null, now: '' });
    const onGrace = setFingering(SCORE, grace, '1', impl);
    if (!onGrace.ok) throw new Error(onGrace.reason);
    // The grace comes first in the bar: its new 1 is before the main note's untouched 4.
    expect(fingers(onGrace.xml)).toEqual(['2', '3', '1', '4']);
    expect(scoreFingerOf(onGrace.xml, main, impl)).toEqual({ score: '4', now: '4' });
    const held = setHold(SCORE, grace, true, impl);
    if (!held.ok) throw new Error(held.reason);
    expect(held.xml.match(/<note>.*?<\/note>/gs)![2]).toContain('hold');
    expect(held.xml.match(/<note>.*?<\/note>/gs)![3]).not.toContain('hold');
  });

  it('marks keep a grace and its main note apart', () => {
    const marks = marksOf(SCORE, impl);
    const d = marks.get(noteKey({ measure: 1, staff: 1, onset: 0, midi: D5, grace: true }));
    expect(d?.finger).toBe('2');
    expect(d?.at.grace).toBe(true);
    expect(marks.get(noteKey({ measure: 2, staff: 1, onset: 0, midi: E5 }))?.finger).toBe('4');
    expect(marks.get(noteKey({ measure: 2, staff: 1, onset: 0, midi: E5, grace: true }))).toBeUndefined();
    expect(marks.get(noteKey({ measure: 1, staff: 1, onset: 0, midi: E5 }))?.at.grace).toBeUndefined();
  });

  it('sameNote never matches a grace with an ordinary note', () => {
    const at = { measure: 2, staff: 1, onset: 0, midi: E5 };
    expect(sameNote(at, { ...at })).toBe(true);
    expect(sameNote(at, { ...at, grace: true })).toBe(false);
    expect(sameNote({ ...at, grace: true }, { ...at, grace: true })).toBe(true);
  });

  it('a kept (unsaved) grace edit goes back on the grace note', () => {
    const r = applyQueued(SCORE, [
      { stem: 's', measure: 2, staff: 1, onset: 0, midi: E5, grace: true, digit: '2', at: 0 },
      { stem: 's', measure: 2, staff: 1, onset: 0, midi: E5, digit: '5', at: 1 },
    ], impl);
    expect(r.dropped).toEqual([]);
    expect(fingers(r.xml)).toEqual(['2', '3', '2', '5']);
  });
});
