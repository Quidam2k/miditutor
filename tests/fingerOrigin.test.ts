import { describe, expect, it } from 'vitest';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import { ghostFingersOf, holdsOf, ownFingersOf, scoreFingerOf, setFingering, setHold, spreadFingering, type Digit, type FingerTarget, type XmlImpl } from '../src/shared/fingering';

const impl: XmlImpl = {
  parse: (s) => new DOMParser().parseFromString(s, 'text/xml') as unknown as Document,
  serialize: (d) => new XMLSerializer().serializeToString(d as never),
};
const note = (step: string, finger = '') =>
  `<note><pitch><step>${step}</step><octave>4</octave></pitch><duration>1</duration>${finger ? `<notations><technical><fingering>${finger}</fingering></technical></notations>` : ''}</note>`;
const score = (notes: string) =>
  `<score-partwise><part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes>${notes}</measure></part></score-partwise>`;

const C: FingerTarget = { measure: 1, staff: 1, onset: 0, midi: 60 };
const D: FingerTarget = { measure: 1, staff: 1, onset: 1, midi: 62 };
const set = (xml: string, at: FingerTarget, digit: Digit | null) => {
  const r = setFingering(xml, at, digit, impl);
  if (!r.ok) throw new Error(r.reason);
  return r.xml;
};
const origins = (xml: string) => ownFingersOf(xml, impl).map((o) => [o.midi, o.origin]);
const start = score(note('C', '3') + note('D'));

describe('whose finger is it (#9068)', () => {
  it('a score finger is the score\'s; one he adds is added; one he changes is replaced', () => {
    expect(origins(start)).toEqual([]);
    expect(origins(set(set(start, C, '4'), D, '2'))).toEqual([[60, 'replaced'], [62, 'added']]);
  });

  it('changing twice keeps the score\'s original, and setting it back drops the record', () => {
    const twice = set(set(start, C, '4'), C, '5');
    expect(twice).toContain('>was 3<');
    expect(twice).not.toContain('>was 4<');
    const back = set(twice, C, '3');
    expect(back).not.toContain('was ');
    expect(back).not.toContain('<play');
  });

  it('removing a score finger remembers it, so putting another on is a change', () => {
    const gone = set(start, C, null);
    expect(origins(gone)).toEqual([]);
    expect(origins(set(gone, C, '1'))).toEqual([[60, 'replaced']]);
  });

  it('a mark left under the score\'s own finger counts as the score\'s', () => {
    expect(origins(set(start, C, '4').replace('<fingering>4<', '<fingering>3<'))).toEqual([]);
  });

  it('removing an added finger leaves nothing behind', () => {
    expect(set(set(start, D, '2'), D, null)).not.toContain('was ');
  });

  it('leaves the tie mark alone, and the tie mark leaves it alone', () => {
    const held = setHold(start, C, true, impl);
    if (!held.ok) throw new Error(held.reason);
    const both = set(held.xml, C, '4');
    expect(holdsOf(both, impl)).toHaveLength(1);
    expect(set(both, C, '3')).toContain('>hold<');
    const untied = setHold(both, C, false, impl);
    if (!untied.ok) throw new Error(untied.reason);
    expect(origins(untied.xml)).toEqual([[60, 'replaced']]);
    expect(holdsOf(untied.xml, impl)).toEqual([]);
  });

  it('"same fingering on the others" marks them as added', () => {
    const r = spreadFingering(score(note('C', '3') + note('C')), C, impl);
    if (!r.ok) throw new Error(r.reason);
    expect(origins(r.xml)).toEqual([[60, 'added']]);
  });
});

describe('seeing and putting back the score\'s finger (#9146)', () => {
  const ghosts = (xml: string) => ghostFingersOf(xml, impl).map((g) => [g.midi, g.was]);

  it('knows the score\'s finger whatever he did to the note', () => {
    expect(scoreFingerOf(start, C, impl)).toEqual({ score: '3', now: '3' });
    expect(scoreFingerOf(set(start, C, '4'), C, impl)).toEqual({ score: '3', now: '4' });
    expect(scoreFingerOf(set(set(start, C, '4'), C, null), C, impl)).toEqual({ score: '3', now: '' });
    expect(scoreFingerOf(set(start, D, '2'), D, impl)).toEqual({ score: null, now: '2' });
    expect(scoreFingerOf(start, { ...D, midi: 61 }, impl)).toBeNull();
  });

  it('a score finger he cleared is a ghost; one he changed or added is not', () => {
    expect(ghosts(set(start, C, null))).toEqual([[60, '3']]);
    expect(ghosts(set(start, C, '4'))).toEqual([]);
    expect(ghosts(set(set(start, D, '2'), D, null))).toEqual([]);
  });

  it('"Clear override" (set the score\'s number) makes it the score\'s again: black, no record, no ghost', () => {
    for (const changed of [set(start, C, '4'), set(set(start, C, '4'), C, null)]) {
      const back = set(changed, C, scoreFingerOf(changed, C, impl)!.score);
      expect(origins(back)).toEqual([]);
      expect(ghosts(back)).toEqual([]);
      expect(back).not.toContain('was ');
    }
  });

  it('"Clear completely" keeps the record so it can still be put back', () => {
    const cleared = set(set(start, C, '4'), C, null);
    expect(cleared).toContain('>was 3<');
    expect(ownFingersOf(set(cleared, C, '5'), impl)).toMatchObject([{ midi: 60, origin: 'replaced', was: '3' }]);
  });
});
