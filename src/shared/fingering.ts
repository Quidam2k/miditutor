// #9988: set or remove one fingering in a MusicXML score. The note is found by measure
// position, staff, onset (quarters from the bar start) and sounding MIDI pitch. An
// ambiguous match is refused, never guessed. scripts/set_fingering.py applies the same
// rule to the desk library copy.

export interface FingerTarget {
  measure: number;
  staff: number;
  onset: number;
  midi: number;
  /**
   * #9102: a grace note. It has no time of its own, so it shares the onset of the note it leads
   * to; this flag is what tells the two apart. Absent = an ordinary note, never a grace one.
   */
  grace?: true;
}

/** The same written note: a grace note and an ordinary one never match (#9102). */
export const sameNote = (a: FingerTarget, b: FingerTarget, tolerance = 1e-6) =>
  a.measure === b.measure && a.staff === b.staff && a.midi === b.midi &&
  Math.abs(a.onset - b.onset) < tolerance && !a.grace === !b.grace;

/** One key per written note, for maps; a grace note's ends in /g (#9102). */
export const noteKey = (t: FingerTarget) =>
  `${t.measure}/${t.staff}/${Math.round(t.onset * 1e4)}/${t.midi}${t.grace ? '/g' : ''}`;

export type Digit = '1' | '2' | '3' | '4' | '5';
export type FingerResult = { ok: true; xml: string } | { ok: false; reason: string };

export interface XmlImpl {
  parse(xml: string): Document;
  serialize(doc: Document): string;
}

function name(element: Element): string {
  return element.localName || element.nodeName.split(':').pop() || '';
}

function children(parent: Element, wanted?: string): Element[] {
  const result: Element[] = [];
  for (let i = 0; i < parent.childNodes.length; i += 1) {
    const node = parent.childNodes.item(i);
    if (node && node.nodeType === 1) {
      const element = node as Element;
      if (wanted === undefined || name(element) === wanted) {
        result.push(element);
      }
    }
  }
  return result;
}

function child(parent: Element, wanted: string): Element | undefined {
  return children(parent, wanted)[0];
}

function value(parent: Element, wanted: string, fallback: number): number {
  const element = child(parent, wanted);
  if (!element) {
    return fallback;
  }
  const text = (element.textContent || '').trim();
  const number = Number(text);
  if (text === '' || !Number.isFinite(number)) {
    throw new Error('parse error');
  }
  return number;
}

function create(doc: Document, parent: Element, tag: string): Element {
  return parent.namespaceURI !== null
    ? doc.createElementNS(parent.namespaceURI, tag)
    : doc.createElement(tag);
}

function empty(element: Element): boolean {
  for (let i = 0; i < element.childNodes.length; i += 1) {
    const node = element.childNodes.item(i);
    if (
      node &&
      ((node.nodeType !== 3 && node.nodeType !== 4) ||
        (node.nodeValue || '').trim() !== '')
    ) {
      return false;
    }
  }
  return true;
}

function noteMidi(note: Element): number | null {
  if (child(note, 'rest') || child(note, 'unpitched')) {
    return null;
  }
  const pitch = child(note, 'pitch');
  if (!pitch) {
    return null;
  }
  const offsets: Record<string, number> = {
    C: 0,
    D: 2,
    E: 4,
    F: 5,
    G: 7,
    A: 9,
    B: 11,
  };
  const step = (child(pitch, 'step')?.textContent || '').trim();
  const offset = offsets[step];
  const octave = value(pitch, 'octave', NaN);
  if (offset === undefined || !Number.isInteger(octave)) {
    return null;
  }
  return (octave + 1) * 12 + offset + value(pitch, 'alter', 0);
}

// #9068: when he changes a note's finger, the note keeps what the score said before, so the screen
// can tell the score's fingering from his. Stored like the hold mark below, never drawn:
// <play><other-play type="miditutor">was 3</other-play></play>; "was -" = the score had none.
function wasMarks(note: Element): Element[] {
  return children(note, 'play').flatMap((play) =>
    children(play, 'other-play').filter(
      (o) => o.getAttribute('type') === HOLD_TYPE && (o.textContent || '').trim().startsWith('was '),
    ),
  );
}

function fingerText(note: Element): string {
  return children(note, 'notations')
    .flatMap((n) => children(n, 'technical'))
    .flatMap((t) => children(t, 'fingering'))
    .map((f) => (f.textContent || '').trim())
    .join(' ');
}

/** Set or remove the finger, keeping the score's own one on record. Setting it back drops the record. */
function edit(doc: Document, note: Element, digit: Digit | null): void {
  const mark = wasMarks(note)[0];
  const original = mark ? (mark.textContent || '').trim().slice(4) : fingerText(note) || '-';
  writeDigit(doc, note, digit);
  for (const old of wasMarks(note)) removePlayMark(note, old);
  if ((digit ?? '-') !== original) addPlayMark(doc, note, `was ${original}`);
}

function writeDigit(doc: Document, note: Element, digit: Digit | null): void {
  const notations = children(note, 'notations');

  // Remove fingerings from every technical element.
  for (const notation of notations) {
    for (const technical of children(notation, 'technical')) {
      for (const fingering of children(technical, 'fingering')) {
        technical.removeChild(fingering);
      }
    }
  }

  if (digit === null) {
    for (const notation of notations) {
      for (const technical of children(notation, 'technical')) {
        if (empty(technical)) {
          notation.removeChild(technical);
        }
      }
      if (empty(notation)) {
        note.removeChild(notation);
      }
    }
    return;
  }

  let technical: Element | undefined;
  for (const notation of notations) {
    technical = child(notation, 'technical');
    if (technical) {
      break;
    }
  }

  if (!technical) {
    let notation = notations[0];
    if (!notation) {
      notation = create(doc, note, 'notations');
      const lyric = child(note, 'lyric');
      if (lyric) {
        note.insertBefore(notation, lyric);
      } else {
        note.appendChild(notation);
      }
    }
    technical = create(doc, notation, 'technical');
    notation.appendChild(technical);
  }

  const fingering = create(doc, technical, 'fingering');
  fingering.textContent = digit;
  technical.appendChild(fingering);
}

// #10146: "hold, don't re-strike" on one note (JP: the bar-3 A-flat of Sorcerer's
// Apprentice rings on the pedal). Stored as MusicXML's own playback element, never
// drawn: <play><other-play type="miditutor">hold</other-play></play>.
const HOLD_TYPE = 'miditutor';

function holdMarks(note: Element): Element[] {
  return children(note, 'play').flatMap((play) =>
    children(play, 'other-play').filter(
      (o) => o.getAttribute('type') === HOLD_TYPE && (o.textContent || '').trim() === 'hold',
    ),
  );
}

function removePlayMark(note: Element, mark: Element): void {
  const play = mark.parentNode as Element;
  play.removeChild(mark);
  if (empty(play)) note.removeChild(play);
}

function addPlayMark(doc: Document, note: Element, text: string): void {
  let play = child(note, 'play');
  if (!play) {
    play = create(doc, note, 'play');
    const listen = child(note, 'listen');
    if (listen) note.insertBefore(play, listen);
    else note.appendChild(play);
  }
  const mark = create(doc, play, 'other-play');
  mark.setAttribute('type', HOLD_TYPE);
  mark.textContent = text;
  play.appendChild(mark);
}

function editHold(doc: Document, note: Element, on: boolean): void {
  for (const mark of holdMarks(note)) removePlayMark(note, mark);
  if (on) addPlayMark(doc, note, 'hold');
}

function parseScore(xml: string, impl?: XmlImpl): { doc: Document; part: Element; impl: XmlImpl } | string {
  const implementation: XmlImpl = impl || {
    parse: source => new globalThis.DOMParser().parseFromString(source, 'text/xml'),
    serialize: doc => new globalThis.XMLSerializer().serializeToString(doc),
  };
  const doc = implementation.parse(xml);
  const root = doc.documentElement;
  if (!root) {
    return 'parse error';
  }
  const elements = doc.getElementsByTagName('*');
  for (let i = 0; i < elements.length; i += 1) {
    const element = elements.item(i);
    if (element && name(element) === 'parsererror') {
      return 'parse error';
    }
  }
  if (name(root) !== 'score-partwise') {
    return 'expected score-partwise';
  }
  const part = child(root, 'part');
  if (!part) {
    return 'no <part>';
  }
  return { doc, part, impl: implementation };
}

/** Every pitched note of the part in bars 1..lastMeasure, with where it sits. */
function walkNotes(part: Element, lastMeasure: number, visit: (note: Element, at: FingerTarget) => void): void {
  const measures = children(part, 'measure');
  let divisions = 1;
  for (let index = 0; index < Math.min(lastMeasure, measures.length); index += 1) {
    let cursor = 0;
    let previousStart = 0;
    for (const element of children(measures[index])) {
      const tag = name(element);
      if (tag === 'attributes') {
        divisions = value(element, 'divisions', divisions);
        if (divisions <= 0) {
          throw new Error('divisions must be positive');
        }
      } else if (tag === 'backup' || tag === 'forward') {
        const duration = value(element, 'duration', 0);
        cursor += tag === 'backup' ? -duration : duration;
      } else if (tag === 'note') {
        const chord = child(element, 'chord') !== undefined;
        const start = chord ? previousStart : cursor;
        previousStart = start;
        if (!chord) {
          cursor += value(element, 'duration', 0);
        }
        const midi = noteMidi(element);
        const staff = value(element, 'staff', 1);
        if (midi !== null && Number.isInteger(staff)) {
          const at: FingerTarget = { measure: index + 1, staff, onset: start / divisions, midi };
          if (child(element, 'grace')) at.grace = true;
          visit(element, at);
        }
      }
    }
  }
}

/** Edit the one note at `target`; an ambiguous or missing match is refused. */
function editAt(
  xml: string,
  target: FingerTarget,
  change: (doc: Document, note: Element) => void,
  impl?: XmlImpl,
): FingerResult {
  try {
    const parsed = parseScore(xml, impl);
    if (typeof parsed === 'string') {
      return { ok: false, reason: parsed };
    }
    const count = children(parsed.part, 'measure').length;
    if (!Number.isInteger(target.measure) || target.measure < 1 || target.measure > count) {
      return { ok: false, reason: 'measure out of range' };
    }
    const candidates: Element[] = [];
    walkNotes(parsed.part, target.measure, (note, at) => {
      if (sameNote(at, target)) {
        candidates.push(note);
      }
    });
    if (candidates.length === 0) {
      return { ok: false, reason: 'no such note' };
    }
    if (candidates.length > 1) {
      return { ok: false, reason: `ambiguous: ${candidates.length} notes` };
    }
    change(parsed.doc, candidates[0]);
    return { ok: true, xml: parsed.impl.serialize(parsed.doc) };
  } catch (error: unknown) {
    return {
      ok: false,
      reason: error instanceof Error ? error.message : 'parse error',
    };
  }
}

/** Browser default uses globalThis DOMParser/XMLSerializer. */
export function setFingering(
  xml: string,
  target: FingerTarget,
  digit: Digit | null,
  impl?: XmlImpl,
): FingerResult {
  if (digit !== null && !['1', '2', '3', '4', '5'].includes(digit)) {
    return { ok: false, reason: 'digit must be 1-5 or null' };
  }
  return editAt(xml, target, (doc, note) => edit(doc, note, digit), impl);
}

/** #10146: mark one note "hold, don't re-strike" (on) or remove the mark. */
export function setHold(xml: string, target: FingerTarget, on: boolean, impl?: XmlImpl): FingerResult {
  return editAt(xml, target, (doc, note) => editHold(doc, note, on), impl);
}

/**
 * #6661: one edit he can make from the note picker, as saved in the unsaved queue and sent to
 * the desk: a finger (null removes it), or the "hold" (tie to previous) mark on or off. Kept to
 * one value so the queue and the review event carry both; an older build refuses hold/unhold.
 */
export type NoteMark = Digit | null | 'hold' | 'unhold';

export const isNoteMark = (m: unknown): m is NoteMark => m === null || (typeof m === 'string' && /^([1-5]|hold|unhold)$/.test(m));

export function setMark(xml: string, target: FingerTarget, mark: NoteMark, impl?: XmlImpl): FingerResult {
  if (mark === 'hold' || mark === 'unhold') return setHold(xml, target, mark === 'hold', impl);
  return setFingering(xml, target, mark, impl);
}

/**
 * #6661 "Tie to next": the next note of the same pitch on the same staff, after this one, in
 * print order, that he would strike (rests and other notes between are fine; grace and cue notes
 * and the far ends of printed ties are skipped). null if none.
 */
export function nextSamePitch(xml: string, target: FingerTarget, impl?: XmlImpl): FingerTarget | null {
  try {
    const parsed = parseScore(xml, impl);
    if (typeof parsed === 'string') return null;
    let found: FingerTarget | null = null;
    const later = (a: FingerTarget, b: FingerTarget) => a.measure > b.measure || (a.measure === b.measure && a.onset > b.onset + 1e-6);
    walkNotes(parsed.part, Infinity, (note, at) => {
      if (at.staff !== target.staff || at.midi !== target.midi || child(note, 'grace') || child(note, 'cue') || !later(at, target)) return;
      // The far end of a printed tie is already held: the next note he strikes is after it.
      if (children(note, 'tie').some((t) => t.getAttribute('type') === 'stop')) return;
      if (!found || later(found, at)) found = at;
    });
    return found;
  } catch {
    return null;
  }
}

/** Is there a note (or two, in two voices) at `target`? Throws when the score can't be read: that is not a no. */
export function hasNote(xml: string, target: FingerTarget, impl?: XmlImpl): boolean {
  const parsed = parseScore(xml, impl);
  if (typeof parsed === 'string') throw new Error(parsed);
  let found = false;
  walkNotes(parsed.part, target.measure, (_note, at) => {
    found ||= sameNote(at, target, 1e-4);
  });
  return found;
}

/** Where each fingered or tied note sits, and its marks (#8535). */
export type NoteMarks = Map<string, { at: FingerTarget; finger: string; tie: string }>;

/** Every finger and "hold" (tie) mark in the score; throws when it can't be read. */
export function marksOf(xml: string, impl?: XmlImpl): NoteMarks {
  const parsed = parseScore(xml, impl);
  if (typeof parsed === 'string') throw new Error(parsed);
  const out: NoteMarks = new Map();
  walkNotes(parsed.part, Infinity, (note, at) => {
    const finger = fingerText(note);
    const tie = holdMarks(note).length ? 'hold' : '';
    if (!finger && !tie) return;
    const key = noteKey(at);
    const had = out.get(key); // two voices can share a note: keep both notes' marks
    out.set(key, { at, finger: [had?.finger, finger].filter(Boolean).join(' '), tie: had?.tie || tie });
  });
  return out;
}

/** #10146: every note marked "hold"; [] when the score can't be read. */
export function holdsOf(xml: string, impl?: XmlImpl): FingerTarget[] {
  if (!xml.includes('other-play')) return [];
  try {
    const parsed = parseScore(xml, impl);
    if (typeof parsed === 'string') return [];
    const out: FingerTarget[] = [];
    walkNotes(parsed.part, Infinity, (note, at) => {
      if (holdMarks(note).length) out.push(at);
    });
    return out;
  } catch {
    return [];
  }
}

/** #9068: where a finger on screen comes from. "score" came with the piece; the others are his. */
export type FingerOrigin = 'score' | 'added' | 'replaced';

/** Colour-blind safe (black, blue, orange), on screen and on paper. */
export const FINGER_COLOURS: Record<FingerOrigin, string> = { score: '#000000', added: '#0057b8', replaced: '#c25700' };

/** #9146: every note he changed, with the score's own finger (`was`, '-' for none) and what it has now ('' for none). */
function changedFingersOf(xml: string, impl?: XmlImpl): (FingerTarget & { was: string; finger: string })[] {
  if (!xml.includes('>was ')) return [];
  try {
    const parsed = parseScore(xml, impl);
    if (typeof parsed === 'string') return [];
    const out: (FingerTarget & { was: string; finger: string })[] = [];
    walkNotes(parsed.part, Infinity, (note, at) => {
      const mark = wasMarks(note)[0];
      if (mark) out.push({ ...at, was: (mark.textContent || '').trim().slice(4), finger: fingerText(note) });
    });
    return out;
  } catch {
    return [];
  }
}

/** Every fingered note that is his, not the score's; [] when the score can't be read. */
export function ownFingersOf(xml: string, impl?: XmlImpl): (FingerTarget & { origin: 'added' | 'replaced'; was: string })[] {
  // A tool may have put the score's own finger back under an old mark: that is the score's again.
  return changedFingersOf(xml, impl)
    .filter((c) => c.finger && c.finger !== c.was)
    .map(({ finger: _f, ...c }) => ({ ...c, origin: c.was === '-' ? ('added' as const) : ('replaced' as const) }));
}

/** #9146: the notes whose score finger he removed and left empty: drawn as a faint "ghost" of the score's number. */
export function ghostFingersOf(xml: string, impl?: XmlImpl): (FingerTarget & { was: string })[] {
  return changedFingersOf(xml, impl)
    .filter((c) => !c.finger && /^[1-5]$/.test(c.was))
    .map(({ finger: _f, ...c }) => c);
}

/**
 * #9146: the score's own finger for one note, whatever he has done to it (the kept record if he
 * changed it, else the finger it has; null = the score gives it none), and the finger it has now
 * ('' for none). null when the note isn't there.
 */
export function scoreFingerOf(xml: string, target: FingerTarget, impl?: XmlImpl): { score: Digit | null; now: string } | null {
  try {
    const parsed = parseScore(xml, impl);
    if (typeof parsed === 'string') return null;
    let found: { score: Digit | null; now: string } | null = null;
    walkNotes(parsed.part, target.measure, (note, at) => {
      if (found || !sameNote(at, target)) return;
      const mark = wasMarks(note)[0];
      const now = fingerText(note);
      const score = mark ? (mark.textContent || '').trim().slice(4) : now;
      found = { score: /^[1-5]$/.test(score) ? (score as Digit) : null, now };
    });
    return found;
  } catch {
    return null;
  }
}

// #5947: apply the fingering of one spot (a note, interval or chord) to every other spot on the same
// staff with exactly the same pitches. A note that already has a different finger is left alone.
export interface SpreadPlan {
  pattern: number[];
  fingers: Record<number, Digit>;
  matches: FingerTarget[][];
}

export type SpreadResult =
  | { ok: true; xml: string; spots: number; applied: number; skipped: number; changes: (FingerTarget & { digit: Digit })[] }
  | { ok: false; reason: string };

function spreadDigit(note: Element): string | undefined {
  for (const notation of children(note, 'notations')) {
    for (const technical of children(notation, 'technical')) {
      const fingering = child(technical, 'fingering');
      if (fingering) return (fingering.textContent || '').trim();
    }
  }
  return undefined;
}

function prepareSpread(xml: string, target: FingerTarget, impl?: XmlImpl) {
  const parsed = parseScore(xml, impl);
  if (typeof parsed === 'string') throw new Error(parsed);
  const spots: { note: Element; at: FingerTarget }[][] = [];
  walkNotes(parsed.part, Infinity, (note, at) => {
    if (at.staff !== target.staff || child(note, 'grace') ||
        children(note, 'tie').some(t => t.getAttribute('type') === 'stop')) return;
    const spot = spots.find(s => s[0].at.measure === at.measure &&
      Math.abs(s[0].at.onset - at.onset) < 1e-6);
    if (spot) spot.push({ note, at });
    else spots.push([{ note, at }]);
  });
  const picked = spots.find(s => s.some(({ at }) => at.measure === target.measure &&
    Math.abs(at.onset - target.onset) < 1e-6 && at.midi === target.midi));
  if (!picked) throw new Error('no such note');
  const fingers: Record<number, Digit> = {};
  for (const { note, at } of picked) {
    const digit = spreadDigit(note);
    if (digit !== undefined && /^[1-5]$/.test(digit)) fingers[at.midi] = digit as Digit;
  }
  if (!Object.keys(fingers).length) throw new Error('nothing fingered on that spot');
  const pitches = (spot: typeof picked) => spot.map(n => n.at.midi).sort((a, b) => a - b);
  const pattern = pitches(picked);
  const matches = spots.filter(s => s !== picked && s.length === pattern.length &&
    pitches(s).every((pitch, i) => pitch === pattern[i]));
  if (!matches.length) throw new Error('no matching spots');
  let skipped = 0;
  const updates = matches.map(spot => {
    const changes: { note: Element; at: FingerTarget; digit: Digit }[] = [];
    for (const { note, at } of spot) {
      const digit = fingers[at.midi];
      if (digit === undefined) continue;
      const existing = spreadDigit(note);
      if (existing === undefined) changes.push({ note, at, digit });
      else if (existing !== digit) skipped += 1;
    }
    return changes;
  });
  const plan: SpreadPlan = { pattern, fingers, matches: matches.map(s => s.map(n => n.at)) };
  return { parsed, plan, updates, skipped };
}

/** Preview matching spots and newly applicable fingerings without changing the score. */
export function planSpread(xml: string, target: FingerTarget, impl?: XmlImpl):
  { ok: true; plan: SpreadPlan; spots: number; applicable: number; skipped: number } |
  { ok: false; reason: string } {
  try {
    const { plan, updates, skipped } = prepareSpread(xml, target, impl);
    return { ok: true, plan, spots: plan.matches.length,
      applicable: updates.reduce((sum, changes) => sum + changes.length, 0), skipped };
  } catch (error: unknown) {
    return { ok: false, reason: error instanceof Error ? error.message : 'parse error' };
  }
}

export function spreadFingering(xml: string, target: FingerTarget, impl?: XmlImpl): SpreadResult {
  try {
    const { parsed, updates, skipped } = prepareSpread(xml, target, impl);
    let spots = 0;
    let applied = 0;
    const done: (FingerTarget & { digit: Digit })[] = [];
    for (const changes of updates) {
      if (changes.length) spots += 1;
      for (const { note, at, digit } of changes) {
        edit(parsed.doc, note, digit);
        applied += 1;
        done.push({ ...at, digit });
      }
    }
    return { ok: true, xml: parsed.impl.serialize(parsed.doc), spots, applied, skipped, changes: done };
  } catch (error: unknown) {
    return { ok: false, reason: error instanceof Error ? error.message : 'parse error' };
  }
}
