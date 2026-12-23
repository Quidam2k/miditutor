// #8535: is everything on the Mac's copy of a score already in the desk's? Asked before the desk
// replaces that copy. His finger and tie edits reach the desk through the outbox; one that was
// refused, never sent, or made a moment ago is only in the Mac's file, and a plain copy would wipe it.
import { DOMParser } from '@xmldom/xmldom';
import { FingerTarget, NoteMarks, XmlImpl, marksOf } from '../shared/fingering';
import { ReviewEvent, orderEvents } from '../shared/review';
import { contentSha256 } from './contentSha';

type FingeringEvent = Extract<ReviewEvent, { kind: 'fingering' }>;

const XML: XmlImpl = {
  parse: (xml) => new DOMParser({ errorHandler: { warning: () => undefined } }).parseFromString(xml, 'text/xml') as unknown as Document,
  serialize: () => { throw new Error('read only'); },
};

const isTie = (e: FingeringEvent) => e.digit === 'hold' || e.digit === 'unhold';
const noteKey = (t: FingerTarget) => `${t.measure}/${t.staff}/${Math.round(t.onset * 1e4)}/${t.midi}`;
/** A note's finger and its tie mark are separate: one edit never answers for the other. */
const editKey = (e: FingeringEvent) => `${noteKey(e)}/${isTie(e) ? 'tie' : 'finger'}`;

const NAMES = ['C', 'C#', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B'];
const where = (t: FingerTarget) => `the ${NAMES[((t.midi % 12) + 12) % 12]}${Math.floor(t.midi / 12) - 1} in bar ${t.measure}`;

/** Fingerings in the order he made them, and which of them are in the desk's score. */
function fingerings(events: ReviewEvent[]) {
  const ordered = orderEvents(events);
  const applied = new Set(ordered.flatMap((e) => (e.kind === 'fingered' ? [e.request] : [])));
  return { edits: ordered.filter((e): e is FingeringEvent => e.kind === 'fingering'), applied };
}

/** Is a later edit of the same mark already in the score? Then an older one arriving late must not undo it. */
export function superseded(edit: FingeringEvent, events: ReviewEvent[]): boolean {
  const { edits, applied } = fingerings(events);
  const same = edits.filter((e) => editKey(e) === editKey(edit));
  return same.slice(same.findIndex((e) => e.id === edit.id) + 1).some((e) => applied.has(e.id));
}

/** Edits he made on the Mac that the desk logged but could not put in its score. */
export function notApplied(events: ReviewEvent[]): string[] {
  const { edits, applied } = fingerings(events);
  return edits
    .filter((e) => e.origin === 'pinocchio' && !applied.has(e.id) && !superseded(e, events))
    .map((e) => `${isTie(e) ? 'a tie' : 'a finger'} on ${where(e)}`);
}

/**
 * What the Mac's score has that the desk's lacks, in plain words; [] = the desk's may replace it.
 * `base` is the Mac's copy when the two last agreed, `older` the desk's own earlier versions (a repair
 * keeps the one it started from): a difference from those is a change made on the Mac.
 */
export function onlyOnMac(mac: string, desk: string, base: string | null, older: string[], events: ReviewEvent[]): string[] {
  const { edits } = fingerings(events);
  const log = new Map<string, string[]>();
  for (const e of edits) log.set(editKey(e), [...(log.get(editKey(e)) ?? []), e.digit === 'unhold' ? '' : e.digit ?? '']);

  const against = (from: string | null): string[] => {
    const notes = contentSha256(mac);
    if (!notes || ![from, desk].some((x) => x !== null && contentSha256(x) === notes)) return ['notes that match no version here'];
    const [there, here, was] = [mac, desk, from].map((x) => (x === null ? null : marksOf(x, XML))) as [NoteMarks, NoteMarks, NoteMarks | null];
    const marks = new Map([...here, ...there, ...(was ?? [])].map(([key, m]) => [key, m.at]));
    return [...marks].flatMap(([key, at]) => (['finger', 'tie'] as const).flatMap((kind) => {
      const value = (m: NoteMarks | null) => m?.get(key)?.[kind] ?? '';
      const [onMac, onDesk] = [value(there), value(here)];
      if (onMac === onDesk || (was && onMac === value(was))) return [];
      // He changed it on the Mac, then it was changed again, and the desk has that last change.
      const said = log.get(`${noteKey(at)}/${kind}`) ?? [];
      if (said.length && said[said.length - 1] === onDesk && (said.includes(onMac) || (!was && !onMac))) return [];
      const what = kind === 'tie' ? 'tie' : onMac ? `finger ${onMac}` : 'finger';
      return [`${onMac ? 'a' : 'a removed'} ${what} on ${where(at)}`];
    }));
  };
  let least: string[] | null = null; // the version it differs from least says it best
  for (const from of [base, ...older]) {
    let found: string[];
    try {
      found = against(from);
    } catch {
      found = ['a score file that could not be read'];
    }
    if (!found.length) return [];
    if (!least || found.length < least.length) least = found;
  }
  return least ?? [];
}
