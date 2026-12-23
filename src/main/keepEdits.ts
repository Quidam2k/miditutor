// #8535: is everything on the Mac's copy of a score already in the desk's? Asked before the desk
// replaces that copy. His finger and tie edits reach the desk through the outbox; one that was
// refused, never sent, or made a moment ago is only in the Mac's file, and a plain copy would wipe it.
// The Mac's copy should be what it was when the two last agreed (`base`) plus the edits it told us
// about since. Anything else on it is his, and only there.
import { DOMParser } from '@xmldom/xmldom';
import { FingerTarget, NoteMarks, XmlImpl, marksOf } from '../shared/fingering';
import { ReviewEvent } from '../shared/review';
import { contentSha256 } from './contentSha';

export type FingeringEvent = Extract<ReviewEvent, { kind: 'fingering' }>;

const XML: XmlImpl = {
  parse: (xml) => new DOMParser({ errorHandler: { warning: () => undefined } }).parseFromString(xml, 'text/xml') as unknown as Document,
  serialize: () => { throw new Error('read only'); },
};

/** Two edits from different boxes closer than this, by those boxes' clocks: which was last is not known. */
const CLOCK_SLACK_MS = 5 * 60_000;

const fromMac = (e: ReviewEvent) => e.origin === 'pinocchio';
/** When the desk had it, by the desk's clock. */
const arrived = (e: ReviewEvent) => e.received ?? e.ts;
const isTie = (e: FingeringEvent) => e.digit === 'hold' || e.digit === 'unhold';
const valueOf = (e: FingeringEvent) => (e.digit === 'unhold' ? '' : e.digit ?? '');
const noteKey = (t: FingerTarget) => `${t.measure}/${t.staff}/${Math.round(t.onset * 1e4)}/${t.midi}`;
/** A note's finger and its tie mark are separate: one edit never answers for the other. */
const editKey = (e: FingeringEvent) => `${noteKey(e)}/${isTie(e) ? 'tie' : 'finger'}`;

const NAMES = ['C', 'C#', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B'];
const where = (t: FingerTarget) => `the ${NAMES[((t.midi % 12) + 12) % 12]}${Math.floor(t.midi / 12) - 1} in bar ${t.measure}`;

interface Mark {
  edits: FingeringEvent[];
  /** The last one: what the score should say. */
  stands: FingeringEvent;
  /** Set on the Mac at about the same time as `stands` was here, to something else: he has to say which. */
  clash: FingeringEvent | null;
}

/**
 * Each mark's edits. The log's own order is the order they were made in, whatever the clocks say,
 * except for one from the Mac logged after one made here: it may have waited there. It is the later
 * one if we had read the Mac's edits in between, without it; else only the two clocks can tell.
 */
function marksInLog(events: ReviewEvent[]): Map<string, Mark> {
  const marks = new Map<string, Mark>();
  for (const e of events) {
    if (e.kind !== 'fingering') continue;
    const mark = marks.get(editKey(e));
    if (!mark) {
      marks.set(editKey(e), { edits: [e], stands: e, clash: null });
      continue;
    }
    mark.edits.push(e);
    const was = mark.stands;
    if (fromMac(e) && !fromMac(was) && valueOf(e) !== valueOf(was)) {
      const readBetween = events.some((x) => fromMac(x) && arrived(x) > was.ts && arrived(x) < arrived(e));
      if (!readBetween && e.ts < was.ts - CLOCK_SLACK_MS) continue;
      if (!readBetween && e.ts <= was.ts + CLOCK_SLACK_MS) {
        mark.clash = e;
        continue;
      }
    }
    mark.stands = e;
    mark.clash = null;
  }
  return marks;
}

/** What to do with an edit from the log: put it in the score, count it as done (a later one stands), or wait for him. */
export function todo(edit: FingeringEvent, events: ReviewEvent[]): 'apply' | 'settled' | 'wait' {
  const { stands, clash } = marksInLog(events).get(editKey(edit))!;
  if (clash?.id === edit.id) return 'wait';
  return stands.id === edit.id ? 'apply' : 'settled';
}

/** Why his edits on the Mac are not all in the desk's score, in plain words with what to do; null = they are. */
export function notApplied(events: ReviewEvent[]): string | null {
  const applied = new Set(events.flatMap((e) => (e.kind === 'fingered' ? [e.request] : [])));
  const errors = new Map(events.flatMap((e) => (e.kind === 'request_failed' ? [[e.request, e.error] as const] : [])));
  const marks = [...marksInLog(events).values()];
  const say = (e: FingeringEvent) => (isTie(e) ? (valueOf(e) ? 'tied' : 'not tied') : valueOf(e) || 'no finger');
  const clash = marks.find((m) => m.clash);
  if (clash) {
    return `You set ${where(clash.stands)} on both computers at about the same time (${say(clash.stands)} here, ${say(clash.clash!)} on the Mac), ` +
      'and their clocks can\'t say which was last. Set it once more, on either one.';
  }
  const left = marks.map((m) => m.stands).filter((e) => fromMac(e) && !applied.has(e.id));
  if (!left.length) return null;
  const what = some(left.map((e) => `${isTie(e) ? 'a tie' : 'a finger'} on ${where(e)}`));
  const noNote = left.some((e) => /no such note|ambiguous|out of range/.test(errors.get(e.id) ?? ''));
  return `A change you made on the Mac could not be added here: ${what}. ` + (noNote
    ? "This copy doesn't have that note, or has it twice: this one needs us, to merge it by hand."
    : 'Review tries again every 2 minutes. If this stays, it needs us.');
}

/**
 * What the Mac's score has that the desk's lacks, in plain words; [] = the desk's may replace it.
 * `base` is the Mac's copy when the two last agreed, and when that was. Only before there is one do
 * the desk's `older` versions count (a repair keeps the one it started from), and then only one that
 * the Mac's copy matches throughout.
 */
export function onlyOnMac(mac: string, desk: string, base: { xml: string; at: number } | null, older: string[], events: ReviewEvent[]): string[] {
  const log = marksInLog(events);

  const against = (from: string | null): string[] => {
    const notes = contentSha256(mac);
    if (!notes || ![from, desk].some((x) => x !== null && contentSha256(x) === notes)) return ['notes that match no version here'];
    const [there, here, was] = [mac, desk, from].map((x) => (x === null ? null : marksOf(x, XML))) as [NoteMarks, NoteMarks, NoteMarks | null];
    const all = new Map([...here, ...there, ...(was ?? [])].map(([key, m]) => [key, m.at]));
    return [...all].flatMap(([key, at]) => (['finger', 'tie'] as const).flatMap((kind) => {
      const value = (m: NoteMarks | null) => m?.get(key)?.[kind] ?? '';
      const [onMac, onDesk] = [value(there), value(here)];
      const mark = log.get(`${key}/${kind}`);
      const told = mark?.edits.filter((e) => fromMac(e) && (!base || arrived(e) > base.at)).pop();
      const deskIsLast = !!mark && valueOf(mark.stands) === onDesk;
      const known = () => {
        // An old version must match the whole copy; the last agreed one only where the copies differ.
        if (onMac === onDesk) return !!base || !was || !!mark || onMac === value(was);
        if (told && onMac === valueOf(told)) return deskIsLast;
        if (!told && was && onMac === value(was)) return true;
        // Never copied by this version: a mark the log has and the Mac lacks was wiped by an old one (12/17).
        return !base && !onMac && deskIsLast;
      };
      if (known()) return [];
      const what = kind === 'tie' ? 'tie' : onMac ? `finger ${onMac}` : 'finger';
      return [`${onMac ? 'a' : 'a removed'} ${what} on ${where(at)}`];
    }));
  };
  let least: string[] = [];
  for (const from of base ? [base.xml] : [null, ...older]) {
    let found: string[];
    try {
      found = against(from);
    } catch {
      found = ['a score file that could not be read'];
    }
    if (!found.length) return [];
    if (!least.length || found.length < least.length) least = found; // the version it differs from least says it best
  }
  return least;
}

/** The first few of a list, for one line on screen. */
export const some = (items: string[]) => items.slice(0, 3).join(', ') + (items.length > 3 ? ` and ${items.length - 3} more` : '');
