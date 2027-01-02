// #9068: finger numbers in three colours: the score's black, ones he added blue, ones he changed orange.
import { OpenSheetMusicDisplay, TechnicalInstructionType } from 'opensheetmusicdisplay';
import { FINGER_COLOURS, ownFingersOf, type FingerOrigin } from '../../../shared/fingering';

interface SourceNote {
  halfTone: number;
  IsGraceNote?: boolean;
  Fingering?: { value?: string } | null;
  Pitch?: { getHalfTone(): number };
  ParentStaff?: { idInMusicSheet?: number };
  ParentVoiceEntry?: { Timestamp?: { RealValue?: number } };
}
interface Instruction { type: number; value: string; sourceNote?: SourceNote }
interface Measure {
  isUpperStaffOfInstrument?(): boolean;
  staffEntries?: {
    FingeringEntries?: { SVGNode?: unknown; Label?: { text: string } }[];
    graphicalVoiceEntries?: {
      parentVoiceEntry: { IsGrace?: boolean; TechnicalInstructions: Instruction[] };
      notes: GNote[];
    }[];
  }[];
}
type Entry = NonNullable<Measure['staffEntries']>[number];
interface GNote {
  sourceNote: SourceNote;
  vfnote?: [unknown, number];
  getNoteheadSVGs?(): Element[];
}

// OSMD keeps no link from a drawn number to its note, so this repeats the order it makes them in
// (MusicSheetCalculator.calculateFingerings): the staff entry's marks, turned round on the lower
// staff, and on the upper one when the first belongs to the top note.
function marksInLabelOrder(entry: Entry, upper: boolean): Instruction[] {
  const voices = entry.graphicalVoiceEntries ?? [];
  const marks = voices
    .filter((v) => !v.parentVoiceEntry.IsGrace)
    .flatMap((v) => v.parentVoiceEntry.TechnicalInstructions)
    .filter((t) => t.type === TechnicalInstructionType.Fingering);
  const top = voices.flatMap((v) => v.notes).reduce<SourceNote | undefined>(
    // As OSMD compares them: a rest has no Pitch, so nothing counts as above one that came first.
    (best, n) => (!best || (n.sourceNote.Pitch?.getHalfTone() as number) > (best.Pitch?.getHalfTone() as number) ? n.sourceNote : best), undefined);
  if (!upper) marks.reverse();
  if (marks[0]?.sourceNote === top && upper) marks.reverse();
  return marks;
}

type OwnFinger = ReturnType<typeof ownFingersOf>[number];

function ownLookup(xml: string) {
  const own = ownFingersOf(xml);
  return (n: SourceNote | undefined, bar: number): OwnFinger | undefined => {
    if (!n) return undefined;
    const onset = (n.ParentVoiceEntry?.Timestamp?.RealValue ?? NaN) * 4;
    const staff = (n.ParentStaff?.idInMusicSheet ?? 0) + 1;
    return own.find((o) => o.measure === bar && o.staff === staff && o.midi === n.halfTone + 12 && Math.abs(o.onset - onset) < 1e-4 &&
      !o.grace === !n.IsGraceNote);
  };
}

/** Where an OSMD note's finger comes from, by the score as it now stands. `bar` counts from 1. */
export function originLookup(xml: string) {
  const ownOf = ownLookup(xml);
  return (n: SourceNote | undefined, bar: number): FingerOrigin => ownOf(n, bar)?.origin ?? 'score';
}

const SVG_NS = 'http://www.w3.org/2000/svg';
const GRACE_FINGER_CLASS = 'miditutor-grace-finger';

/** #9146: hovering one of his says what the score had, so he can tell what "put back" gives. */
function setWasTitle(node: Element, own: OwnFinger | undefined) {
  node.querySelector(':scope > title.miditutor-finger-was')?.remove();
  if (!own) return;
  const title = document.createElementNS(SVG_NS, 'title');
  title.setAttribute('class', 'miditutor-finger-was');
  title.textContent = own.was === '-' ? 'Yours; the score had no finger here' : `Yours; the score had ${own.was}`;
  node.appendChild(title);
}

/**
 * #9102: OSMD draws a grace note's finger itself, as a small number beside the little note (a VexFlow
 * modifier, not one of the staff entry's FingeringEntries), so the loop below never sees it. Colour it
 * here the same way. A grace chord whose numbers can't be told apart stays the score's black.
 */
function paintGraceFingers(list: (Measure | undefined)[][], ownOf: ReturnType<typeof ownLookup>) {
  list.forEach((staves, i) => {
    for (const m of staves) {
      for (const entry of m?.staffEntries ?? []) {
        for (const voice of entry.graphicalVoiceEntries ?? []) {
          if (!voice.parentVoiceEntry.IsGrace) continue;
          for (const g of voice.notes) {
            const digit = g.sourceNote.Fingering?.value?.trim();
            const group = g.getNoteheadSVGs?.()[g.vfnote?.[1] ?? 0]?.closest('.vf-stavenote');
            if (!digit || !group) continue;
            const texts = [...group.querySelectorAll(':scope > .vf-modifiers text')].filter((t) => t.firstChild?.nodeValue?.trim() === digit);
            if (texts.length !== 1 || !(texts[0] instanceof SVGElement)) continue;
            const node = texts[0];
            const own = ownOf(g.sourceNote, i + 1);
            const origin = own?.origin ?? 'score';
            node.style.fill = FINGER_COLOURS[origin];
            node.style.fontWeight = 'bold';
            node.classList.add(GRACE_FINGER_CLASS);
            node.setAttribute('data-finger-origin', origin);
            node.setAttribute('data-grace-midi', String(g.sourceNote.halfTone + 12));
            setWasTitle(node, own);
          }
        }
      }
    }
  });
}

/** Colour every drawn finger number by where it came from, grace notes' too (#9102). */
export function paintFingerOrigins(osmd: OpenSheetMusicDisplay, xml: string) {
  const ownOf = ownLookup(xml);
  const list = osmd.GraphicSheet.MeasureList as unknown as (Measure | undefined)[][];
  paintGraceFingers(list, ownOf);
  list.forEach((staves, i) => {
    for (const m of staves) {
      const upper = m?.isUpperStaffOfInstrument?.() ?? true;
      for (const entry of m?.staffEntries ?? []) {
        const labels = entry.FingeringEntries ?? [];
        if (!labels.length) continue;
        const marks = marksInLabelOrder(entry, upper);
        labels.forEach((label, k) => {
          const node = label.SVGNode;
          if (!(node instanceof SVGElement)) return;
          // A number that doesn't match its mark stays the score's black rather than guess.
          const own = marks[k] && marks[k].value === label.Label?.text ? ownOf(marks[k].sourceNote, i + 1) : undefined;
          const origin = own?.origin ?? 'score';
          for (const el of [node, ...node.querySelectorAll('*')] as SVGElement[]) {
            el.style.fill = FINGER_COLOURS[origin];
            el.style.fontWeight = 'bold';
          }
          node.setAttribute('data-finger-origin', origin);
          setWasTitle(node, own);
        });
      }
    }
  });
}
