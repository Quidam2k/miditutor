import { existsSync, readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { DOMParser } from '@xmldom/xmldom';
import { libraryDir } from './libraryDir';

// #5056: on "O (from O)" the tutor asked for E6 in bar 5; the page (and bar 1, the same phrase) says E5.
// The scanner had read the repeated theme an octave high in bars 5, 6, 8, 13 and 18. The library copy was
// corrected by hand; this pins it. o-from-o.pre-annotate.musicxml is the raw OMR copy, the "old" side.
const LIBRARY = libraryDir();
const CURRENT = `${LIBRARY}o-from-o.musicxml`;
const RAW = `${LIBRARY}o-from-o.pre-annotate.musicxml`;

/** Right-hand (staff 1) notes of each bar as "E5" strings, keyed by bar number; rests skipped. */
function rightHand(file: string): Map<number, string[]> {
  const doc = new DOMParser().parseFromString(readFileSync(file, 'utf8'), 'application/xml') as unknown as Document;
  const bars = new Map<number, string[]>();
  for (const m of Array.from(doc.getElementsByTagName('measure'))) {
    const notes: string[] = [];
    for (const note of Array.from(m.getElementsByTagName('note'))) {
      const pitch = note.getElementsByTagName('pitch')[0];
      const staff = note.getElementsByTagName('staff')[0]?.textContent ?? '1';
      if (!pitch || staff !== '1') continue;
      const alter = pitch.getElementsByTagName('alter')[0]?.textContent;
      const sign = alter === '1' ? '#' : alter === '-1' ? 'b' : '';
      notes.push(`${pitch.getElementsByTagName('step')[0].textContent}${sign}${pitch.getElementsByTagName('octave')[0].textContent}`);
    }
    bars.set(Number(m.getAttribute('number')), notes);
  }
  return bars;
}

/** Bars whose right hand has a note in octave 6 or higher. */
const highBars = (bars: Map<number, string[]>) =>
  [...bars].filter(([, notes]) => notes.some((p) => Number(p.slice(-1)) >= 6)).map(([n]) => n);

describe('O (from O) octaves (#5056)', () => {
  it.skipIf(!existsSync(CURRENT))('has no right-hand note above octave 5', () => {
    expect(highBars(rightHand(CURRENT))).toEqual([]);
  });

  it.skipIf(!existsSync(CURRENT))('repeats of the opening theme match it note for note', () => {
    const bars = rightHand(CURRENT);
    expect(bars.get(1)).toEqual(['E5', 'G4', 'D5', 'G4']);
    expect(bars.get(5)).toEqual(bars.get(1));
    expect(bars.get(13)).toEqual(bars.get(1));
    expect(bars.get(6)).toEqual(bars.get(2));
  });

  // Red on the old data: the same check must catch the raw scan.
  it.skipIf(!existsSync(RAW))('the raw OMR copy trips the check in bars 5, 6, 8, 13, 18', () => {
    expect(highBars(rightHand(RAW))).toEqual([5, 6, 8, 13, 18]);
  });
});
