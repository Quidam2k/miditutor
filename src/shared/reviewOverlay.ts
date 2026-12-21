import type { LayoutSystem } from './review';

export interface DigitalBar {
  measure: number;
  x: number;
  w: number;
  staves: { y0: number; y1: number }[];
  /** #5729: width of the clef / key / time at the bar's start (a line's first bar). */
  head?: number;
  /** #5729: left edge of the bar's first note or rest. */
  note?: number;
  /** #8341: centre of each notehead the score drew in this bar (staff 1-based, y in score px). */
  notes?: { staff: number; y: number }[];
}

/**
 * #5729: the first column with ink at or after `from`, once at least `gap` empty columns have gone
 * by: the first note after the key's last accidental. `ink` counts dark pixels per crop column,
 * staff lines left out; a column with under 2 is empty (specks).
 */
export function firstInkAfterGap(ink: ArrayLike<number>, from: number, to: number, gap: number): number | null {
  let empty = 0;
  for (let x = Math.max(0, Math.round(from)); x < Math.min(ink.length, to); x++) {
    if (ink[x] < 2) empty++;
    else if (empty >= gap) return x;
    else empty = 0;
  }
  return null;
}

export interface StaffFit {
  staff: number; // 1-based
  clip: { x: number; y: number; w: number; h: number }; // Crop px
  sx: number;
  sy: number;
  tx: number;
  ty: number;
}

export type BarFit =
  /** check (#8341): why the overlay may still put some notes wrong in this bar; absent = none. */
  | { measure: number; ok: true; fits: StaffFit[]; check?: string }
  | { measure: number; ok: false; reason: string };

export function alignBar(
  system: LayoutSystem,
  cropScale: number,
  cropHeight: number,
  measure: number,
  digital: DigitalBar | undefined,
  ink?: ArrayLike<number>,
): BarFit {
  const fail = (reason: string): BarFit => ({ measure, ok: false, reason });

  if (system.measures === null) {
    return fail('this line isn\'t matched to the score');
  }

  const i = measure - system.measures[0];
  if (i < 0 || i >= system.bars || system.barlines.length !== system.bars + 1) {
    return fail('the scan\'s bar lines don\'t match the score here');
  }

  if (digital === undefined || digital.w <= 0) {
    return fail('the score didn\'t draw this bar');
  }

  if (digital.staves.length !== system.staves.length) {
    return fail('the scan and the score have a different number of staves here');
  }

  const scanStaves = system.staves.map((lines) => ({
    top: (Math.min(...lines) - system.y0) * cropScale,
    bottom: (Math.max(...lines) - system.y0) * cropScale,
  }));

  // Check every staff before considering the scale limits.
  const missingLines = scanStaves.some((scan, k) =>
    system.staves[k].length < 2 ||
    scan.bottom === scan.top ||
    digital.staves[k].y1 === digital.staves[k].y0,
  );
  if (missingLines) {
    return fail('a staff\'s lines are missing in the scan');
  }

  const x0 = system.barlines[i] * cropScale;
  const x1 = system.barlines[i + 1] * cropScale;
  const sx = (x1 - x0) / digital.w;

  // Each staff is fitted on its own lines, then shown through a window that stops between staves.
  const vfit = scanStaves.map((scan, k) => {
    const staff = digital.staves[k];
    const sy = (scan.bottom - scan.top) / (staff.y1 - staff.y0);
    return { sy, ty: scan.top - staff.y0 * sy };
  });
  // #8341: where to cut between staff k and k+1, in score px. The middle of the gap, unless a note
  // sits past it (a treble note low on ledger lines, the score drawing its staves closer than the
  // print): then the middle of the room left between the two staves' notes. Never past either
  // staff's own lines, so a neighbour's lines can't show through.
  const half = (k: number) => 0.55 * ((digital.staves[k].y1 - digital.staves[k].y0) / 4);
  const ys = (k: number) => (digital.notes ?? []).filter((n) => n.staff === k + 1).map((n) => n.y);
  const cuts = digital.staves.slice(0, -1).map((staff, k) => {
    const next = digital.staves[k + 1];
    const mid = (staff.y1 + next.y0) / 2;
    const low = Math.max(staff.y1, ...ys(k).map((y) => y + half(k)));
    const high = Math.min(next.y0, ...ys(k + 1).map((y) => y - half(k + 1)));
    if (low <= mid && mid <= high) return mid;
    return low <= high ? (low + high) / 2 : mid; // crossing notes: no cut works; the check says so
  });
  // The cut, mapped by each staff's own fit; where those two overlap on the scan, split them at
  // the scan's own gap middle (kept inside the overlap).
  const scanCuts = cuts.map((c, k) => {
    const a = c * vfit[k].sy + vfit[k].ty;
    const b = c * vfit[k + 1].sy + vfit[k + 1].ty;
    if (a <= b) return { above: a, below: b };
    const split = Math.min(a, Math.max(b, (scanStaves[k].bottom + scanStaves[k + 1].top) / 2));
    return { above: split, below: split };
  });

  const fits: StaffFit[] = scanStaves.flatMap((scan, k) => {
    const staff = digital.staves[k];
    const { sy, ty } = vfit[k];
    const top = k === 0 ? 0 : scanCuts[k - 1].below;
    const bottom = k === scanStaves.length - 1 ? cropHeight : scanCuts[k].above;

    const whole = { staff: k + 1, clip: { x: x0, y: top, w: x1 - x0, h: bottom - top }, sx, sy, tx: x0 - digital.x * sx, ty };
    // #5729: a line's first bar opens with clef and key. Their size follows the staff, not the
    // bar's width, so they're fitted at the staff's scale; only the notes after them stretch. The
    // print leaves its own room before the first note, so that note goes on the scan's first ink
    // after the key, looked for within 4 spaces; where the scan is too busy to tell, 1.7 spaces
    // later than the score's own spacing (what the clear lines of Sorcerer's Apprentice show).
    const space = (staff.y1 - staff.y0) / 4;
    const scanSpace = (scan.bottom - scan.top) / 4;
    const head = digital.head ?? 0;
    const note = digital.note;
    if (head < 2 * space || note === undefined || note <= digital.x || note >= digital.x + digital.w) return [whole];
    const lead = (note - digital.x) * sy;
    if (lead >= (x1 - x0) * 0.75) return [whole];
    const found = ink ? firstInkAfterGap(ink, x0 + lead * 0.85, x0 + lead + 4 * scanSpace, 0.5 * scanSpace) : null;
    const scanNote = found ?? x0 + lead + 1.7 * scanSpace;
    const split = Math.min(x0 + lead, scanNote);
    const bodySx = (x1 - scanNote) / (digital.x + digital.w - note);
    if (!(bodySx >= 0.33 && bodySx <= 3)) return [whole];
    return [
      { ...whole, clip: { ...whole.clip, w: split - x0 }, sx: sy, tx: x0 - digital.x * sy },
      { ...whole, clip: { ...whole.clip, x: split, w: x1 - split }, sx: bodySx, tx: scanNote - note * bodySx },
    ];
  });

  if (fits.some((fit) => !(fit.sx >= 0.33 && fit.sx <= 3 && fit.sy >= 0.33 && fit.sy <= 3))) {
    return fail('the bar is too differently shaped to lay one over the other');
  }

  // #8341 self-check: every notehead must show whole in its own staff's window, and in no other
  // (there it would be drawn by the wrong staff's fit, in the wrong place).
  const window = (k: number) => {
    const top = k === 0 ? -Infinity : (scanCuts[k - 1].below - vfit[k].ty) / vfit[k].sy;
    const bottom = k === scanStaves.length - 1 ? Infinity : (scanCuts[k].above - vfit[k].ty) / vfit[k].sy;
    return { top, bottom };
  };
  const wrong = (digital.notes ?? []).some((n) => {
    const own = n.staff - 1;
    if (own < 0 || own >= scanStaves.length) return false;
    const w = window(own);
    if (n.y - half(own) < w.top - 0.5 || n.y + half(own) > w.bottom + 0.5) return true;
    return scanStaves.some((_, k) => k !== own && n.y > window(k).top && n.y < window(k).bottom);
  });
  return wrong
    ? { measure, ok: true, fits, check: 'the blue notes near the gap between the two staves may be drawn in the wrong place' }
    : { measure, ok: true, fits };
}

function ordinal(value: number): string {
  const lastTwo = value % 100;
  if (lastTwo >= 11 && lastTwo <= 13) return `${value}th`;

  switch (value % 10) {
    case 1:
      return `${value}st`;
    case 2:
      return `${value}nd`;
    case 3:
      return `${value}rd`;
    default:
      return `${value}th`;
  }
}

export function pageLineBar(
  layout: { systems: LayoutSystem[]; pages?: { file: string }[] },
  systemIndex: number,
  measure: number,
): { page: number; line: number; bar: number; label: string } | null {
  const pos = layout.systems.findIndex((system) => system.index === systemIndex);
  if (pos < 0) return null;

  const system = layout.systems[pos];
  if (system.measures === null || measure < system.measures[0] || measure > system.measures[1]) {
    return null;
  }

  const pagePos = layout.pages?.findIndex((page) => page.file === system.page) ?? -1;
  const page = pagePos >= 0
    ? pagePos + 1
    : [...new Set(layout.systems.map((entry) => entry.page))].indexOf(system.page) + 1;
  const line = layout.systems.slice(0, pos + 1).filter((entry) => entry.page === system.page).length;
  const bar = measure - system.measures[0] + 1;

  return {
    page,
    line,
    bar,
    label: `Page ${page}, line ${line}, ${ordinal(bar)} bar`,
  };
}

export function stepBar(
  systems: LayoutSystem[],
  linePos: number,
  barPos: number,
  dir: 1 | -1,
): { linePos: number; barPos: number } | null {
  if (!Number.isInteger(linePos) || linePos < 0 || linePos >= systems.length) {
    return null;
  }

  const nextBar = barPos + dir;
  if (nextBar >= 0 && nextBar < systems[linePos].bars) {
    return { linePos, barPos: nextBar };
  }

  for (let nextLine = linePos + dir; nextLine >= 0 && nextLine < systems.length; nextLine += dir) {
    const bars = systems[nextLine].bars;
    if (bars < 1) continue;

    return {
      linePos: nextLine,
      barPos: dir === 1 ? 0 : bars - 1,
    };
  }

  return null;
}
