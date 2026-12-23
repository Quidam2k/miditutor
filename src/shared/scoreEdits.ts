// #8543: his fingers and ties as edits. The app writes one small file per tap and never a score; the one list on
// Solace (scripts/score_master.py) builds the scores. What he sees = the score as built + this device's own taps
// that are not in it yet, laid on again every time.
import { FingerTarget, NoteMark, XmlImpl, setMarks } from './fingering';

export interface TapMark extends FingerTarget {
  id: string;
  kind: 'finger' | 'tie';
  /** '1'..'5' or 'hold'; '' = he took it away, which is a mark too. */
  value: string;
}

/** What the score on screen was built from: said with each tap, so the list knows what he had seen. */
export interface BuiltFrom {
  master: string;
  number: number;
  /** contentSha256 of the score. */
  notes: string;
}

/** One tap: a finger, a tie, or "apply to all like this". Written once, never changed. */
export interface Tap {
  id: string;
  piece: string;
  /** "mac-1a2b3c4d": which copy of the app, made up again when its folder of taps is new. */
  device: string;
  counter: number;
  made: number;
  master: string;
  seen: number;
  notes: string;
  marks: TapMark[];
}

/** Two of his own edits that crossed: the newer one stands, and he is told once. */
export interface Crossed extends FingerTarget {
  kind: 'finger' | 'tie';
  kept: { value: string; device: string };
  other: { value: string; device: string };
}

/** Pushed before each score, and found by that score's own bytes: what is in it. */
export interface Manifest extends BuiltFrom {
  piece: string;
  /** sha256 of the score file. */
  score: string;
  /** Ids of the marks the list has taken in. */
  got: string[];
  /** Taken in, but their note isn't known for certain. */
  waiting: { id: string; measure: number; midi: number; kind: 'finger' | 'tie'; value: string }[];
  crossed: Crossed[];
}

/** What the Score tab gets with a piece whose scores come from the list. */
export interface PieceEdits extends BuiltFrom {
  /** His changes that are kept but have no place in this score yet. */
  waiting: Manifest['waiting'];
  crossed: Crossed[];
  /** This file isn't one the list built, though it has the piece: his taps from other computers may be missing here. */
  foreign?: boolean;
}

export const FOREIGN_LINE = "This copy of the score didn't come from Solace, so fingers you changed on another computer may not show here.";

export const markOf = (m: Pick<TapMark, 'kind' | 'value'>): NoteMark =>
  m.kind === 'tie' ? (m.value ? 'hold' : 'unhold') : ((m.value || null) as NoteMark);

export const tapMark = (target: FingerTarget, mark: NoteMark): Omit<TapMark, 'id'> => ({
  measure: target.measure, staff: target.staff, onset: target.onset, midi: target.midi,
  ...(mark === 'hold' || mark === 'unhold' ? { kind: 'tie', value: mark === 'hold' ? 'hold' : '' } : { kind: 'finger', value: mark ?? '' }),
});

/** A tap file as read back, or null: one that can't be read never holds up the others. */
export function parseTap(text: string): Tap | null {
  try {
    const t = JSON.parse(text) as Tap;
    const whole = [t.id, t.piece, t.device, t.master, t.notes].every((s) => typeof s === 'string') &&
      [t.counter, t.made, t.seen].every(Number.isFinite) && Array.isArray(t.marks) && t.marks.length > 0 &&
      t.marks.every((m) => typeof m.id === 'string' && (m.kind === 'finger' ? /^[1-5]?$/ : /^(hold)?$/).test(m.value) &&
        [m.measure, m.staff, m.onset, m.midi].every(Number.isFinite));
    return whole ? t : null;
  } catch {
    return null;
  }
}

/** A tap as it is written down. Throws for what isn't a finger or a tie, before he is told it is saved. */
export function newTap(who: Pick<Tap, 'id' | 'piece' | 'device' | 'counter' | 'made'>, on: BuiltFrom, marks: Omit<TapMark, 'id'>[]): Tap {
  const tap: Tap = {
    ...who, master: on.master, seen: on.number, notes: on.notes,
    marks: marks.map((m, i) => ({ id: `${who.id}/${i}`, kind: m.kind, value: m.value, measure: m.measure, staff: m.staff, onset: m.onset, midi: m.midi })),
  };
  if (!parseTap(JSON.stringify(tap))) throw new Error('not a finger or a tie');
  return tap;
}

/** What makes a tap the same tap when it is tried again: settled once, as he taps. */
export interface TapName {
  id: string;
  made: number;
}

/** Tries until the tap is kept. Always as the same tap, or an older one would pass for newer than what he set since. */
export function keepTap(keep: (as: TapName) => Promise<void>, saved: () => void, failed: (why: string) => void): void {
  const as = { id: crypto.randomUUID(), made: Date.now() };
  const go = (): Promise<void> => keep(as).then(saved, (err: unknown) => {
    failed(err instanceof Error ? err.message : String(err));
    setTimeout(() => void go(), 5000);
  });
  void go();
}

/** The place of each tap in his order, by when it first came: a tap that couldn't be written yet keeps its place. */
export class TapOrder {
  private readonly waiting = new Map<string, { at: number; counter?: number }>();

  /** Call this the moment a tap comes, before anything that can fail. */
  came(id: string): void {
    if (!this.waiting.has(id)) this.waiting.set(id, { at: Date.now() });
  }

  /** `last`: the highest counter kept so far. At least the time: were that put back from a backup, a new tap still counts as the newest. */
  counter(id: string, last: number): number {
    for (const w of this.waiting.values()) last = Math.max(last, w.counter ??= Math.max(w.at, last + 1));
    return this.waiting.get(id)?.counter ?? last + 1;
  }

  kept(id: string): void {
    this.waiting.delete(id);
  }
}

export const isTaken = (tap: Tap, got: ReadonlySet<string>) => tap.marks.every((m) => got.has(m.id));

/** The score he sees: as built, plus his own taps the list hasn't put in it. */
export function withOwnTaps(xml: string, notes: string, built: Manifest | null, taps: readonly Tap[], impl?: XmlImpl): { xml: string; edits: PieceEdits } {
  const got = new Set(built?.got);
  const note = (t: Tap, m: TapMark) => [t.device, t.notes, m.kind, m.measure, m.staff, Math.round(m.onset * 1e4), m.midi].join();
  // One that was only written at a later try may still be on its way when the score already has what he set after it.
  const newest = new Map<string, number>();
  for (const t of taps) for (const m of t.marks) if (got.has(m.id)) newest.set(note(t, m), Math.max(t.counter, newest.get(note(t, m)) ?? 0));
  const own = taps.filter((t) => !isTaken(t, got)).sort((a, b) => a.counter - b.counter)
    .flatMap((t) => t.marks.filter((m) => t.counter >= (newest.get(note(t, m)) ?? 0)).map((m) => ({ ...m, on: t.notes })));
  const edits: PieceEdits = {
    master: built?.master ?? '', number: built?.number ?? 0, notes, waiting: [...(built?.waiting ?? [])], crossed: built?.crossed ?? [],
  };
  const keep = ({ id, measure, midi, kind, value }: TapMark) => edits.waiting.push({ id, measure, midi, kind, value });
  // Made on other notes than these: the list finds its place, never a guess here.
  own.filter((m) => m.on !== notes).forEach(keep);
  const here = own.filter((m) => m.on === notes);
  if (!here.length) return { xml, edits };
  const done = setMarks(xml, here.map((m) => ({ target: m, mark: markOf(m) })), impl);
  done.missed.forEach((i) => keep(here[i]));
  return { xml: done.xml, edits };
}

const NAMES = ['C', 'C sharp', 'D', 'E flat', 'E', 'F', 'F sharp', 'G', 'A flat', 'A', 'B flat', 'B'];
const DEVICES: Record<string, string> = { mac: 'Mac', tablet: 'tablet', pc: 'PC' };
const deviceName = (device: string) => DEVICES[device.split('-')[0]] ?? 'other computer';
const says = (kind: 'finger' | 'tie', value: string) => (kind === 'tie' ? (value ? 'the tie' : 'no tie') : value ? `the ${value}` : 'no finger');

/** "Bar 12: kept the 3 you put in on the Mac, not the 2 from the tablet." */
export const crossedLine = (c: Crossed) =>
  `Bar ${c.measure}: kept ${says(c.kind, c.kept.value)} you put in on the ${deviceName(c.kept.device)}, not ${says(c.kind, c.other.value)} from the ${deviceName(c.other.device)}.`;

export function waitingLine(waiting: PieceEdits['waiting']): string {
  if (!waiting.length) return '';
  const what = waiting.slice(0, 3).map((w) => `${says(w.kind, w.value)} on the ${NAMES[((w.midi % 12) + 12) % 12]} in bar ${w.measure}`).join(', ');
  const more = waiting.length > 3 ? ` and ${waiting.length - 3} more` : '';
  return `Kept, but not in the score yet, because the notes were corrected: ${what}${more}. We'll put ${waiting.length === 1 ? 'it' : 'them'} in.`;
}

/** Where his changes stand, across all pieces. */
export interface CopyState {
  device: string;
  /** Changes not copied to Solace yet, and when the first of them was made. */
  unsent: number;
  oldest: number | null;
  /** When Solace last reached this device; null = never. */
  contact: number | null;
  /** Every waiting change was read back from the disk just now. False with none waiting: we can't tell what there is. */
  readBack: boolean;
}

const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;

/** The line under the toolbar; '' when all is well. Seconds of waiting are normal, so it stays quiet for a minute. */
export function copyLine(s: CopyState, now: number): string {
  const here = `this ${deviceName(s.device)}`;
  const waits = s.unsent > 0 && s.oldest !== null && now - s.oldest > MINUTE;
  const quietSince = s.contact ?? s.oldest;
  const quiet = quietSince !== null && now - quietSince > DAY;
  const parts = [];
  if (waits) parts.push(`${s.unsent} change${s.unsent === 1 ? '' : 's'} saved on ${here}, not copied to Solace yet.`);
  if (quiet && quietSince !== null) {
    const days = now - quietSince;
    const when = new Date(quietSince).toLocaleDateString('en-US', days < 6 * DAY ? { weekday: 'long' } : { month: 'long', day: 'numeric' });
    parts.push(`Nothing has been copied since ${when}.${s.unsent && s.readBack ? ' Your changes are safe here.' : ''}`);
  }
  if (!s.readBack) {
    parts.push(s.unsent
      ? `One of the changes saved on ${here} can't be read back: this needs us.`
      : `The changes you made on ${here} can't be read just now, so some may not show. Trying again.`);
  }
  return parts.join(' ');
}
