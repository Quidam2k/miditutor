import { describe, it, expect } from 'vitest';
import { addedAt, compareTitles, homeworkFiles, matchesSearch } from '../src/shared/pieceList';

describe('matchesSearch', () => {
  const yes: [string, string][] = [
    ['The Saint Louis Blues', 'blues'], ['The Saint Louis Blues', 'st louis'], ['The Saint Louis Blues', 'St. Louis'],
    ['The Saint Louis Blues', 'sain'], ['The Saint Louis Blues', 'louis the'], ['Für Elise', 'fur el'], ['Fur Elise', 'für'],
    ["She'll Be Coming 'Round the Mountain", 'shell'], ['She’ll Be Coming', "she'll"], ['Symphony No. 40', '40'], ['Anything', '  '],
  ];
  it.each(yes)('%s is found by "%s"', (title, query) => expect(matchesSearch(title, query)).toBe(true));
  it.each([['The Stormy Sea', 'blues'], ['The Stormy Sea', 'stormy blues'], ['Ode To Joy', 'saint']])(
    '%s is not found by "%s"', (title, query) => expect(matchesSearch(title, query)).toBe(false));
});

it('titles sort as the Score list always has: case and leading punctuation ignored, "The" under T', () => {
  expect(['The Swan', "'O Sole Mio", 'can-can', 'Aura Lee', 'Symphony 10', 'Symphony 9'].sort(compareTitles)).toEqual(
    ['Aura Lee', 'can-can', "'O Sole Mio", 'Symphony 9', 'Symphony 10', 'The Swan']);
});

it('reads the homework pieces and the added dates, and survives a missing or odd file', () => {
  const hw = { items: [{ kind: 'piece', file: 'a.musicxml' }, { kind: 'scale', file: 'x' }, { kind: 'piece', file: null }, null] };
  expect([...homeworkFiles(hw)]).toEqual(['a.musicxml']);
  expect(homeworkFiles(null).size + homeworkFiles({ items: 3 }).size).toBe(0);
  expect(addedAt({ 'a.musicxml': '2026-12-17' }, 'a.musicxml')).toBe(Date.UTC(2026, 11, 17));
  expect(addedAt({ 'a.musicxml': 'soon' }, 'a.musicxml')).toBeNull();
  expect(addedAt(null, 'a.musicxml')).toBeNull();
});
