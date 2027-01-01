// #9068: finger numbers in three colours: the score's black, ones he added blue, ones he changed orange.
import { OpenSheetMusicDisplay, TechnicalInstructionType } from 'opensheetmusicdisplay';
import { FINGER_COLOURS, ownFingersOf, type FingerOrigin } from '../../../shared/fingering';

interface SourceNote {
  halfTone: number;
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
      notes: { sourceNote: SourceNote }[];
    }[];
  }[];
}
type Entry = NonNullable<Measure['staffEntries']>[number];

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
    return own.find((o) => o.measure === bar && o.staff === staff && o.midi === n.halfTone + 12 && Math.abs(o.onset - onset) < 1e-4);
  };
}

/** Where an OSMD note's finger comes from, by the score as it now stands. `bar` counts from 1. */
export function originLookup(xml: string) {
  const ownOf = ownLookup(xml);
  return (n: SourceNote | undefined, bar: number): FingerOrigin => ownOf(n, bar)?.origin ?? 'score';
}

/** Colour every drawn finger number by where it came from. */
export function paintFingerOrigins(osmd: OpenSheetMusicDisplay, xml: string) {
  const ownOf = ownLookup(xml);
  const list = osmd.GraphicSheet.MeasureList as unknown as (Measure | undefined)[][];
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
          // #9146: hovering one of his says what the score had, so he can tell what "put back" gives.
          node.querySelector(':scope > title.miditutor-finger-was')?.remove();
          if (own) {
            const title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
            title.setAttribute('class', 'miditutor-finger-was');
            title.textContent = own.was === '-' ? 'Yours; the score had no finger here' : `Yours; the score had ${own.was}`;
            node.appendChild(title);
          }
        });
      }
    }
  });
}
