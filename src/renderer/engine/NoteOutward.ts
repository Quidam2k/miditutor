// #8585 Build outward, note by note (lesson 12/17). For one hard spot, such as a big leap, a bar at a
// time is too coarse: loop just the two notes of the leap and, after enough clean laps, take in one more
// note before and one after, up to the bars he picks. The bar-by-bar drill (OutwardChunk.ts) is separate.
// One "note" is one place the cursor stops with something to play in the hand he practises; a chord is one.
import { loopEnd, type ChunkState } from './BackwardChunk';
import type { ScoreStep } from './ScoreFollower';

type Span = { first: number; last: number };
type Steps = readonly Pick<ScoreStep, 'notes' | 'measure' | 'beat'>[];
/** Each step's struck notes per hand (MIDI). */
export type HandNotes = readonly { R: number[]; L: number[] }[];

/** A drill that grows by notes: the steps it loops now, and the pair it began with. */
export interface NoteChunk extends ChunkState {
  notes: NonNullable<ChunkState['notes']>;
  beats: NonNullable<ChunkState['beats']>;
}

/** Clean laps before the loop grows by a note, unless he changes it. */
export const NOTE_CLEAN = 3;
/** Bars taken in around a loop of one or two bars (JP: from 41 into 42, build to 40 through 44). */
const BEFORE = 1;
const AFTER = 2;

export const byNote = (c: ChunkState | null): c is NoteChunk => c?.notes !== undefined;

/** The steps with something to play in bars first..last, in order. */
export function playable(steps: Steps, bars: Span): number[] {
  const out: number[] = [];
  steps.forEach((s, i) => {
    if (s.notes.length > 0 && s.measure >= bars.first && s.measure <= bars.last) out.push(i);
  });
  return out;
}

const middle = (notes: number[]) => (Math.min(...notes) + Math.max(...notes)) / 2;

/** The widest jump of one hand within `bars` (the first of equals): where it starts and lands. Null with under two notes. */
export function widestLeap(steps: Steps, hands: HandNotes, bars: Span): { start: number; land: number } | null {
  const at = playable(steps, bars);
  let best: { start: number; land: number; size: number } | null = null;
  for (const h of ['R', 'L'] as const) {
    let prev: { i: number; at: number } | null = null;
    for (const i of at) {
      const notes = hands[i]?.[h] ?? [];
      if (notes.length === 0) continue;
      const here = middle(notes);
      const size = prev ? Math.abs(here - prev.at) : 0;
      if (prev && (!best || size > best.size || (size === best.size && i < best.land))) best = { start: prev.i, land: i, size };
      prev = { i, at: here };
    }
  }
  // Each hand has one note only: from the first to the second.
  return best ? { start: best.start, land: best.land } : at.length > 1 ? { start: at[0], land: at[1] } : null;
}

/** How far it may grow: a longer loop is its own limit; a loop of a bar or two gets a little music around it. */
export function stopRange(loop: Span, whole: Span): Span {
  const first = Math.min(loop.first, loop.last);
  const last = Math.max(loop.first, loop.last);
  if (last - first >= 2) return { first, last };
  return { first: Math.max(whole.first, first - BEFORE), last: Math.min(whole.last, last + AFTER) };
}

/** Its bars, lowest to highest (across a repeat sign the music jumps back), and where its ends fall. */
function placeOf(steps: Steps, from: number, to: number) {
  const bars = steps.slice(from, to + 1).map((s) => s.measure);
  return { start: Math.min(...bars), end: Math.max(...bars), beats: { from: steps[from].beat, to: steps[to].beat } };
}

/**
 * The loop that lands on step `land`, from the note before it (or from `start`: with both hands, the other hand may
 * play in the middle of a leap). Null when nothing is played before it in the range.
 */
export function startNotes(steps: Steps, stop: Span, land: number, need: number, start?: number): NoteChunk | null {
  const at = playable(steps, stop);
  const k = at.indexOf(land);
  if (k < 1) return null;
  const from = start ?? at[k - 1];
  return {
    first: stop.first, last: stop.last, ...placeOf(steps, from, land),
    clean: 0, need, done: false, out: true, grown: 0, notes: { from, to: land, start: from, land },
  };
}

/** "Start earlier" (-1) / "Start later" (1): the same drill from the pair one note along, or null at the edge. */
export function moveStart(c: NoteChunk, steps: Steps, by: -1 | 1): NoteChunk | null {
  const at = playable(steps, c);
  const land = at[at.indexOf(c.notes.land) + by];
  return land === undefined ? null : startNotes(steps, c, land, c.need);
}

export function noteLapDone(
  c: NoteChunk, wrongInLap: number, steps: Steps, need: number,
): { state: NoteChunk; grew: boolean; reached: boolean } {
  if (wrongInLap > 0) return { state: c, grew: false, reached: false };
  const clean = c.clean + 1;
  if (c.done || clean < need) return { state: { ...c, clean, need }, grew: false, reached: false };
  const at = playable(steps, c);
  const from = at.filter((i) => i < c.notes.from).pop() ?? c.notes.from;
  const to = at.find((i) => i > c.notes.to) ?? c.notes.to;
  if (from === c.notes.from && to === c.notes.to) {
    return { state: { ...c, clean, need, done: true }, grew: false, reached: true };
  }
  return {
    state: { ...c, ...placeOf(steps, from, to), clean: 0, need, grown: (c.grown ?? 0) + 1, notes: { ...c.notes, from, to } },
    grew: true,
    reached: false,
  };
}

/** He changed the bars it may grow to. What it loops now stays if it still fits; otherwise it starts again on a pair inside. */
export function noteRangeEdited(c: NoteChunk, bars: Span, steps: Steps): NoteChunk | null {
  if (bars.first <= c.start && bars.last >= loopEnd(c)) {
    const at = playable(steps, bars);
    const full = at[0] === c.notes.from && at[at.length - 1] === c.notes.to;
    return { ...c, ...bars, done: c.done && full };
  }
  return startNotes(steps, bars, c.notes.land, c.need)
    ?? startNotes(steps, bars, playable(steps, bars)[1] ?? -1, c.need);
}

/** Does a saved drill still fit this score? (A corrected score can have other steps.) */
export function notesFit(c: NoteChunk, steps: Steps): boolean {
  const { from, to } = c.notes;
  if (from >= to || !steps[from] || !steps[to]) return false;
  const now = placeOf(steps, from, to);
  return now.start === c.start && now.end === loopEnd(c) && now.beats.from === c.beats?.from && now.beats.to === c.beats.to;
}

const barWord = (a: number, b: number) => (a === b ? `bar ${a}` : `bars ${a}–${b}`);

const noteCount = (c: NoteChunk, steps: Steps) =>
  playable(steps, { first: c.start, last: loopEnd(c) }).filter((i) => i >= c.notes.from && i <= c.notes.to).length;

/** "Note by note: 4 notes, bars 41–42 · clean ●○○ 1 of 3 · up to bars 40–44". */
export function noteLabel(c: NoteChunk, steps: Steps): string {
  if (c.done) return `Note by note: all of ${barWord(c.first, c.last)} · ${c.clean} clean laps`;
  const dots = '●'.repeat(Math.min(c.clean, c.need)) + '○'.repeat(Math.max(0, c.need - c.clean));
  return `Note by note: ${noteCount(c, steps)} notes, ${barWord(c.start, loopEnd(c))} · clean ${dots} ${c.clean} of ${c.need} · up to ${barWord(c.first, c.last)}`;
}

/** What the loop took in, from `was` to `c`; at a limit it grows on one side only. */
export function noteGrewLabel(was: NoteChunk, c: NoteChunk, steps: Steps): string {
  const side = c.notes.from === was.notes.from ? 'after' : c.notes.to === was.notes.to ? 'before' : 'each side';
  return `Added a note ${side}: now ${noteCount(c, steps)} notes, ${barWord(c.start, loopEnd(c))}`;
}
