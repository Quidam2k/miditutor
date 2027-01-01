import { compareTitles, matchesSearch } from '../../../shared/pieceList';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { OpenSheetMusicDisplay } from 'opensheetmusicdisplay';
import {
  Circle,
  Layout,
  LayoutSystem,
  MarkCheck,
  MarkState,
  Proposal,
  ReviewEvent,
  ReviewState,
  cropToPage,
  measureAtX,
  staffAtY,
  systemRange,
} from '../../../shared/review';
import { BarSpan, MarkNote, NoteBox, barsUnder, describeNotes, markNotes, notesInCircle, notesInShare, unsavedMarks } from '../../../shared/reviewCircle';
import { BarFit, StaffFit, alignBar, pageLineBar, stepBar } from '../../../shared/reviewOverlay';
import { drawRangeByPosition } from '../score/drawRange';
import { useSettingsStore } from '../../store/useSettingsStore';
import { useTutorStore } from '../../store/useTutorStore';
import { PieceTrust, trustMark } from '../../../shared/trust';
import { forOsmd } from '../../engine/osmdXml';
import { thisCopy } from '../../thisCopy';

// Scan review (#9664): check an OMR'd score against the scan, one printed line at
// a time. Lines are presumed right (#5729): a click on a bar flags it (click again
// to take it back), a circle points at particular notes, and Submit review at the
// end says he's been through it. The app only appends
// events through the bridge; everything shown is the returned state.

interface Summary {
  slug: string;
  file: string;
  title: string;
  trust: { status?: string; note?: string; source?: string } | null;
  match: 'exact' | 'partial' | 'none' | null;
  /** false: no scan pages to compare with (#8266) */
  scan?: boolean;
  systems: number;
  confirmed: number;
  openMarks: number;
  verified: boolean;
  /** Named in the newest homework (#8269). */
  homework?: boolean;
  /** When it joined the library, in ms; null when nobody knows. */
  added?: number | null;
}

interface Piece {
  slug: string;
  title: string;
  musicxml: string;
  sha: string;
  layout: Layout | null;
  events: ReviewEvent[];
  state: ReviewState;
  checks: Record<string, MarkCheck>;
}

type AppendEvent =
  | { kind: 'mark'; system: number; measure: number | null; staff: number | null; note: string; circle?: Circle; notes?: MarkNote[] }
  | { kind: 'review_done' }
  | { kind: 'withdraw'; mark: string }
  | { kind: 'reject'; mark: string; note: string };

interface NotSentScore {
  /** null: not about one piece. */
  title: string | null;
  why: string;
}

interface ReviewBridge {
  reviewList(): Promise<Summary[]>;
  /** Scores held back from the piano Mac, and why (#8535); the tablet has none. */
  reviewNotSent?(): Promise<NotSentScore[]>;
  reviewPiece(slug: string): Promise<Piece>;
  reviewCrop(slug: string, rel: string): Promise<string>;
  reviewAppend(slug: string, event: AppendEvent): Promise<Piece>;
  reviewAccept(slug: string, proposal: string): Promise<Piece>;
  reviewRecheck(slug: string, mark: string): Promise<Piece>;
  reviewProposal(slug: string, proposal: string): Promise<{ crop: string; musicxml: string | null }>;
}

const getBridge = () => (window as unknown as { tutorBridge?: ReviewBridge }).tutorBridge;
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

// The tablet copy (#8260) is tapped, not clicked: its line and bar steppers get 44 px targets.
const TOUCH = import.meta.env.MODE === 'web' ? ' [&_button]:min-h-11 [&_button]:min-w-11' : '';
const NOT_SENT_POLL_MS = 10_000;
const CHECK_POLL_MS = 4000;
const OSMD_OPTIONS = {
  autoResize: false,
  backend: 'svg',
  drawTitle: false,
  drawSubtitle: false,
  drawComposer: false,
  drawLyricist: false,
  drawPartNames: false,
  drawMeasureNumbers: true,
  // Beams come from addBeams (#9764); OSMD's own pass only picks up what that leaves, like tuplets.
  autoBeam: true,
} as const;
const LEARNING = ['o-from-o', 'the-stormy-sea', 'sorcerers-apprentice', 'let-me-fall-from-quidam'];

// ---- list ordering ----

const trustRank = (s: Summary) => (s.trust?.status === 'issues' ? 0 : s.trust?.status === 'checked' || s.trust?.status === 'verified' ? 2 : 1);
const matchRank = (s: Summary) => (s.match === 'exact' ? 2 : s.match === 'partial' ? 1 : 0);
const byTitle = (a: Summary, b: Summary) => compareTitles(a.title, b.title);

function worstFirst(a: Summary, b: Summary): number {
  return (
    Number(a.verified) - Number(b.verified) ||
    trustRank(a) - trustRank(b) ||
    b.openMarks - a.openMarks ||
    matchRank(a) - matchRank(b) ||
    byTitle(a, b)
  );
}

function learningFirst(list: Summary[], favorites: string[]): Summary[] {
  const homework = list.filter((s) => s.homework).sort(byTitle);
  const learning = LEARNING.flatMap((slug) => list.filter((s) => s.slug === slug && !s.homework));
  const rest = list.filter((s) => !s.homework && !LEARNING.includes(s.slug));
  const favs = rest.filter((s) => favorites.includes(s.title)).sort(byTitle);
  const others = rest.filter((s) => !favorites.includes(s.title)).sort(byTitle);
  return [...homework, ...learning, ...favs, ...others];
}

// #8269 (Todd msg 79328: the sorting was "mystifying"): each order says what it does.
const SORTS = {
  learning: { label: 'Learning now', says: 'Your homework and the pieces you are learning, then your starred ones, then the rest A to Z.',
    order: learningFirst },
  worst: { label: 'Needs checking most', says: 'The scores most likely to have mistakes in them come first. The ones you verified are at the end.',
    order: (list: Summary[]) => [...list].sort(worstFirst) },
  recent: { label: 'Recently added', says: 'The newest pieces come first.',
    order: (list: Summary[]) => [...list].sort((a, b) => (b.added ?? 0) - (a.added ?? 0) || byTitle(a, b)) },
  az: { label: 'A to Z', says: 'By title. "The Entertainer" is under T.', order: (list: Summary[]) => [...list].sort(byTitle) },
} satisfies Record<string, { label: string; says: string; order: (list: Summary[], favorites: string[]) => Summary[] }>;
type SortMode = keyof typeof SORTS;

function summaryTrust(s: Summary): PieceTrust | undefined {
  if (s.verified) return { status: 'verified', note: s.trust?.note ?? '' };
  const status = s.trust?.status;
  if (status === 'checked' || status === 'issues' || status === 'unverified' || status === 'verified') {
    return { status, note: s.trust?.note ?? '' };
  }
  return undefined;
}

// ---- OSMD bar boxes ----

interface StaffBand {
  y0: number;
  y1: number;
}
interface BarBox {
  measure: number;
  x: number;
  y: number;
  w: number;
  h: number;
  staves: StaffBand[];
  /** Each staff's top and bottom LINE (its border box can reach past them); for the overlay. */
  lines: StaffBand[];
  /** Width of the clef / key / time at the bar's start (a line's first bar), 0 if none. */
  head: number;
  /** Left edge of its first note or rest, over all staves. */
  note?: number;
}
interface OsmdBox {
  AbsolutePosition: { x: number; y: number };
  BorderLeft: number;
  BorderRight: number;
  BorderTop: number;
  BorderBottom: number;
}

// #5729: left edge of a bar's first note or rest, over all its staves.
function firstEntryX(drawn: ({ staffEntries?: { PositionAndShape?: OsmdBox }[] } | undefined)[], space: number) {
  const xs = drawn.flatMap((m) => {
    const box = m?.staffEntries?.[0]?.PositionAndShape;
    return box ? [(box.AbsolutePosition.x + box.BorderLeft) * space] : [];
  });
  return xs.length ? Math.min(...xs) : undefined;
}

// #5729: dark pixels per column of a line's scan, inside its staves, staff lines left out.
function inkColumns(img: HTMLImageElement, sys: LayoutSystem, cropScale: number): Uint16Array | undefined {
  const w = img.naturalWidth;
  const h = img.naturalHeight;
  const ctx = Object.assign(document.createElement('canvas'), { width: w, height: h }).getContext('2d');
  if (!ctx) return undefined;
  ctx.drawImage(img, 0, 0);
  const px = ctx.getImageData(0, 0, w, h).data;
  const ink = new Uint16Array(w);
  for (const lines of sys.staves) {
    const rows = lines.map((y) => (y - sys.y0) * cropScale);
    const pad = Math.max(1, sys.spacing * cropScale * 0.12);
    for (let y = Math.max(0, Math.floor(rows[0])); y <= Math.min(h - 1, Math.ceil(rows[rows.length - 1])); y++) {
      if (rows.some((r) => Math.abs(r - y) <= pad)) continue;
      for (let x = 0, i = y * w * 4; x < w; x++, i += 4) {
        if (px[i] + px[i + 1] + px[i + 2] < 3 * 110) ink[x]++;
      }
    }
  }
  return ink;
}

type DrawnMeasure = { ParentMusicSystem?: unknown; parentSourceMeasure?: { measureListIndex?: number } };

// The bars from..to that this render drew, as [bar, its measure per staff]. Read from the drawn lines,
// not OSMD's MeasureList (whose measures keep ParentMusicSystem from earlier renders), and named by
// each bar's own source measure (its position in the file), so a bar drawn late can't pass as the
// bar asked for (#5731).
function drawnBars<M extends DrawnMeasure>(osmd: OpenSheetMusicDisplay, from: number, to: number): [number, (M | undefined)[]][] {
  const pages = osmd.GraphicSheet.MusicPages as unknown as { MusicSystems: { GraphicalMeasures: (M | undefined)[][] }[] }[];
  const out: [number, (M | undefined)[]][] = [];
  for (const row of pages.flatMap((p) => p.MusicSystems.flatMap((s) => s.GraphicalMeasures))) {
    const index = row.find((m) => m)?.parentSourceMeasure?.measureListIndex;
    if (index !== undefined && index + 1 >= from && index + 1 <= to) out.push([index + 1, row]);
  }
  return out.sort((a, b) => a[0] - b[0]);
}

// Pixel box of each bar from..to (all staves), in the OSMD <svg> user frame.
function barBoxes(osmd: OpenSheetMusicDisplay, from: number, to: number): BarBox[] {
  const space = 10 * osmd.Zoom;
  const boxes: BarBox[] = [];
  for (const [measure, row] of drawnBars<DrawnMeasure & {
    PositionAndShape?: OsmdBox;
    beginInstructionsWidth?: number;
    staffEntries?: { PositionAndShape?: OsmdBox }[];
  }>(osmd, from, to)) {
    const drawn = row.filter((m) => m?.PositionAndShape && m.ParentMusicSystem);
    const staves = drawn.map((m) => m!.PositionAndShape!);
    if (staves.length === 0) continue;
    const top = staves[0];
    const bottom = staves[staves.length - 1];
    boxes.push({
      measure,
      x: (top.AbsolutePosition.x + top.BorderLeft) * space,
      y: (top.AbsolutePosition.y + top.BorderTop) * space,
      w: (top.BorderRight - top.BorderLeft) * space,
      h: (bottom.AbsolutePosition.y + bottom.BorderBottom - top.AbsolutePosition.y - top.BorderTop) * space,
      staves: staves.map((s) => ({
        y0: (s.AbsolutePosition.y + s.BorderTop) * space,
        y1: (s.AbsolutePosition.y + s.BorderBottom) * space,
      })),
      // OSMD puts a staff's top line at its measure's y; a staff is 4 spaces tall.
      lines: staves.map((s) => ({ y0: s.AbsolutePosition.y * space, y1: (s.AbsolutePosition.y + 4) * space })),
      head: Math.max(0, ...drawn.map((m) => m!.beginInstructionsWidth ?? 0)) * space,
      note: firstEntryX(drawn, space),
    });
  }
  return boxes;
}

interface OsmdNoteShape {
  sourceNote?: { halfTone: number; isRest(): boolean; Pitch?: { FundamentalNote: number; AccidentalHalfTones: number } };
  PositionAndShape?: OsmdBox;
}
interface OsmdStaffEntryShape {
  relInMeasureTimestamp?: { RealValue: number };
  graphicalVoiceEntries?: { notes?: OsmdNoteShape[] }[];
}
const LETTERS: Record<number, string> = { 0: 'C', 2: 'D', 4: 'E', 5: 'F', 7: 'G', 9: 'A', 11: 'B' };

// "F#4" from OSMD's spelling; its halfTone + 12 is the MIDI number (C4 = 60).
function noteName(n: NonNullable<OsmdNoteShape['sourceNote']>): string {
  const midi = n.halfTone + 12;
  const p = n.Pitch;
  if (!p || LETTERS[p.FundamentalNote] === undefined) return String(midi);
  const acc = p.AccidentalHalfTones;
  const octave = Math.floor((midi - p.FundamentalNote - acc) / 12) - 1;
  return `${LETTERS[p.FundamentalNote]}${acc > 0 ? '#'.repeat(acc) : 'b'.repeat(-acc)}${octave}`;
}

// Every drawn note head of bars from..to, in the OSMD <svg> user frame.
function noteBoxes(osmd: OpenSheetMusicDisplay, from: number, to: number): NoteBox[] {
  const space = 10 * osmd.Zoom;
  const out: NoteBox[] = [];
  for (const [measure, row] of drawnBars<{
    staffEntries?: OsmdStaffEntryShape[];
    ParentMusicSystem?: unknown;
    parentSourceMeasure?: { measureListIndex?: number; ActiveTimeSignature?: { Denominator: number } };
  }>(osmd, from, to)) {
    row.forEach((m, staffIdx) => {
      if (!m?.ParentMusicSystem) return;
      const unit = m.parentSourceMeasure?.ActiveTimeSignature?.Denominator ?? 4;
      for (const se of m.staffEntries ?? []) {
        const beat = 1 + Math.round((se.relInMeasureTimestamp?.RealValue ?? 0) * unit * 100) / 100;
        for (const ve of se.graphicalVoiceEntries ?? []) {
          for (const gn of ve.notes ?? []) {
            const src = gn.sourceNote;
            const pos = gn.PositionAndShape?.AbsolutePosition;
            if (!src || src.isRest() || !pos) continue;
            out.push({ measure, staff: staffIdx + 1, x: pos.x * space, y: pos.y * space, name: noteName(src), beat });
          }
        }
      }
    });
  }
  return out;
}

// The bar a score-side circle centre falls in (else the nearest sideways), and the staff.
function scoreHit(boxes: BarBox[], cx: number, cy: number): { measure: number | null; staff: number | null } {
  if (boxes.length === 0) return { measure: null, staff: null };
  const gap = (b: BarBox) => (cx < b.x ? b.x - cx : cx >= b.x + b.w ? cx - (b.x + b.w) : 0);
  const box = boxes.reduce((best, b) => (gap(b) < gap(best) ? b : best));
  const staff = box.staves.findIndex((s) => cy >= s.y0 && cy <= s.y1);
  return { measure: box.measure, staff: staff >= 0 ? staff + 1 : null };
}

// ---- drawing overlay ----

interface Frame {
  w: number;
  h: number;
}
interface Pt {
  x: number;
  y: number;
}
interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}
interface Tint extends Rect {
  tone: 'amber' | 'red';
  /** Just an outline: his circle says what's wrong, the bar is context. */
  outline?: boolean;
}

const TINT = { amber: 'rgba(245, 158, 11, 0.32)', red: 'rgba(239, 68, 68, 0.28)' };
const OUTLINE = { amber: 'rgba(245, 158, 11, 0.9)', red: 'rgba(239, 68, 68, 0.7)' };
const CLICK_PX = 8;
const CLICK_RADIUS_PX = 12;

// An svg laid over a panel whose viewBox is the panel's own frame (OSMD svg size, or
// the crop's natural px), so shapes and pointer positions share one coordinate system.
function DrawOverlay(props: {
  testId: string;
  frame: Frame;
  disabled?: boolean;
  circles: Circle[];
  tints: Tint[];
  onCircle: (c: { cx: number; cy: number; r: number }) => void;
  /** A plain click (no stroke), at frame coordinates: flags or unflags the bar (#5729). */
  onClick?: (p: Pt) => void;
}) {
  const { testId, frame, disabled, circles, tints, onCircle, onClick } = props;
  const [stroke, setStroke] = useState<Pt[] | null>(null);
  const strokeRef = useRef<Pt[] | null>(null);

  const toFrame = (e: React.PointerEvent<SVGSVGElement>): Pt => {
    const rect = e.currentTarget.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) * frame.w) / (rect.width || 1),
      y: ((e.clientY - rect.top) * frame.h) / (rect.height || 1),
    };
  };

  const down = (e: React.PointerEvent<SVGSVGElement>) => {
    if (disabled || e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    strokeRef.current = [toFrame(e)];
    setStroke(strokeRef.current);
  };
  const move = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!strokeRef.current) return;
    strokeRef.current = [...strokeRef.current, toFrame(e)];
    setStroke(strokeRef.current);
  };
  const up = (e: React.PointerEvent<SVGSVGElement>) => {
    const pts = strokeRef.current;
    strokeRef.current = null;
    setStroke(null);
    if (!pts) return;
    const scale = frame.w / (e.currentTarget.getBoundingClientRect().width || 1); // frame units per display px
    const xs = pts.map((p) => p.x);
    const ys = pts.map((p) => p.y);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    if ((x1 - x0) / scale < CLICK_PX && (y1 - y0) / scale < CLICK_PX) {
      if (onClick) onClick(pts[pts.length - 1]);
      else onCircle({ cx: pts[pts.length - 1].x, cy: pts[pts.length - 1].y, r: CLICK_RADIUS_PX * scale });
    } else {
      onCircle({ cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, r: Math.max(x1 - x0, y1 - y0) / 2 });
    }
  };
  const cancel = () => {
    strokeRef.current = null;
    setStroke(null);
  };

  return (
    <svg
      data-testid={testId}
      viewBox={`0 0 ${frame.w} ${frame.h}`}
      preserveAspectRatio="none"
      className={`absolute inset-0 h-full w-full touch-none ${disabled ? '' : 'cursor-crosshair'}`}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={cancel}
    >
      {tints.map((t, i) => (
        <rect
          key={i}
          x={t.x}
          y={t.y}
          width={t.w}
          height={t.h}
          fill={t.outline ? 'none' : TINT[t.tone]}
          stroke={t.outline ? OUTLINE[t.tone] : 'none'}
          strokeWidth={1.5}
          strokeDasharray={t.outline ? '6 4' : undefined}
          vectorEffect="non-scaling-stroke"
          pointerEvents="none"
        />
      ))}
      {circles.map((c, i) => (
        <circle
          key={i}
          cx={c.cx}
          cy={c.cy}
          r={c.r}
          fill="none"
          stroke="#ef4444"
          strokeWidth={2.5}
          vectorEffect="non-scaling-stroke"
          pointerEvents="none"
        />
      ))}
      {stroke && (
        <polyline
          points={stroke.map((p) => `${p.x},${p.y}`).join(' ')}
          fill="none"
          stroke="#ef4444"
          strokeWidth={2.5}
          vectorEffect="non-scaling-stroke"
          pointerEvents="none"
        />
      )}
    </svg>
  );
}

// The score's line laid over the scan (#5721): each bar fitted to its own scan bar, staff by
// staff, recoloured dark blue so it reads against the black print. `wipe` (0..1) clips it at
// the slider's handle, so the scan alone shows to the right of the handle.
const BLUE = '0 0 0 0 0.07  0 0 0 0 0.25  0 0 0 0 0.85  0 0 0 0.9 0';
function DigitalLayer(props: { frame: Frame; svgUrl: string; svgFrame: Frame; fits: StaffFit[]; wipe: number; check: string }) {
  const { frame, svgUrl, svgFrame, fits, wipe, check } = props;
  const edge = frame.w * wipe;
  return (
    <svg
      data-testid="review-digital-layer"
      data-overlay-check={check}
      viewBox={`0 0 ${frame.w} ${frame.h}`}
      preserveAspectRatio="none"
      className="pointer-events-none absolute inset-0 h-full w-full"
    >
      <defs>
        <filter id="review-blue"><feColorMatrix type="matrix" values={BLUE} /></filter>
        <clipPath id="review-wipe"><rect x={0} y={0} width={edge} height={frame.h} /></clipPath>
        {fits.map((f, i) => (
          <clipPath key={i} id={`review-fit-${i}`}>
            <rect x={f.clip.x} y={f.clip.y} width={f.clip.w} height={f.clip.h} />
          </clipPath>
        ))}
      </defs>
      <g clipPath="url(#review-wipe)">
        <g filter="url(#review-blue)">
          {fits.map((f, i) => (
            <g key={i} clipPath={`url(#review-fit-${i})`}>
              <image
                href={svgUrl}
                width={svgFrame.w}
                height={svgFrame.h}
                preserveAspectRatio="none"
                transform={`matrix(${f.sx} 0 0 ${f.sy} ${f.tx} ${f.ty})`}
              />
            </g>
          ))}
        </g>
      </g>
      {wipe < 1 && (
        <line x1={edge} x2={edge} y1={0} y2={frame.h} stroke="#1d4ed8" strokeWidth={2} vectorEffect="non-scaling-stroke" />
      )}
    </svg>
  );
}

// ---- piece view ----

interface Pending {
  /** Keys this pending mark in the list (circles can share a bar). */
  key: number;
  circle: Circle;
  measure: number;
  staff: number | null;
  notes: MarkNote[];
  note: string;
}

interface ScoreData {
  key: string; // "from-to": boxes only count for the range they were measured on
  frame: Frame;
  boxes: BarBox[];
  notes: NoteBox[];
  /** The rendered line as an image, for laying over the scan. */
  svgUrl: string;
}

const STATUS_ORDER: Record<MarkState['status'], number> = { open: 0, applied: 1, withdrawn: 2 };

const staffWords = (staff: number | null) => (staff ? (staff === 1 ? ', upper staff' : ', lower staff') : '');

function isTyping(target: EventTarget | null): boolean {
  return target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement;
}

/** Bars with a lint flag on this line, in order (a bar flagged twice counts once). */
const suspectBars = (s: LayoutSystem | undefined): number[] =>
  [...new Set((s?.suspects ?? []).map((f) => f.measure))].sort((a, b) => a - b);

const KEYS: [string, string][] = [
  ['click a bar', "flag it (click again: take it back)"],
  ['O / middle button', 'score over the scan, on / off'],
  [', / . or mouse back / forward', 'previous / next bar'],
  ['Shift ← / →', 'slide the overlay'],
  ['J / K', 'next / previous suspect bar'],
  ['← / → (Page Down)', 'previous / next line (past the last: Submit)'],
  ['Enter', 'save the circled marks'],
  ['Esc / right-click', 'drop the last circle'],
];

function PieceReview({ slug, onBack }: { slug: string; onBack: () => void }) {
  const [piece, setPiece] = useState<Piece | null>(null);
  const [loadError, setLoadError] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [lineIdx, setLineIdx] = useState(0);
  const [pending, setPending] = useState<Pending[]>([]);
  const [notice, setNotice] = useState('');
  // The suspect bar J/K landed on; it only shows on its own line.
  const [focus, setFocus] = useState<{ system: number; measure: number } | null>(null);
  const pendingKey = useRef(0);
  // Overlay (#5721): the score laid over the scan, a wipe handle, and the bar he's on.
  const [overlay, setOverlay] = useState(true);
  const [wipe, setWipe] = useState(1);
  const [barAt, setBarAt] = useState({ line: 0, i: 0 });

  // Scan side.
  const crops = useRef(new Map<string, string>());
  const [cropUrl, setCropUrl] = useState('');
  const [natural, setNatural] = useState<{ url: string; w: number; h: number; ink?: Uint16Array } | null>(null);

  // Score side.
  const scoreHostRef = useRef<HTMLDivElement>(null);
  const [engine, setEngine] = useState<OpenSheetMusicDisplay | null>(null);
  const [scoreError, setScoreError] = useState('');
  const [scoreData, setScoreData] = useState<ScoreData | null>(null);

  useEffect(() => {
    const bridge = getBridge();
    if (!bridge) {
      setLoadError("Review isn't available here.");
      return;
    }
    let disposed = false;
    setPiece(null);
    setLoadError('');
    bridge
      .reviewPiece(slug)
      .then((p) => {
        if (disposed) return;
        setPiece(p);
        setLineIdx(0);
      })
      .catch((e) => !disposed && setLoadError(errText(e)));
    return () => {
      disposed = true;
    };
  }, [slug]);

  // #8698: the same piece in the Score list, if it is there, so he can play it from here.
  const [scoreFile, setScoreFile] = useState<string | null>(null);
  useEffect(() => {
    let disposed = false;
    setScoreFile(null);
    window.tutorBridge?.listPieces?.().then(
      (files) => !disposed && setScoreFile(files.find((f) => f.file.replace(/\.(musicxml|xml|mxl)$/i, '') === slug)?.file ?? null),
      () => undefined,
    );
    return () => {
      disposed = true;
    };
  }, [slug]);

  const layout = piece?.layout ?? null;
  const systems = useMemo(() => layout?.systems ?? [], [layout]);
  const hasLines = systems.length > 0;
  const sys: LayoutSystem | undefined = systems[Math.min(lineIdx, systems.length - 1)];
  const range = layout && sys ? systemRange(layout, sys.index) : null;
  const rangeKey = range ? `${range.from}-${range.to}` : '';
  const mapped = !!range?.mapped;
  const sha = piece?.sha ?? '';

  const go = useCallback(
    (i: number) => setLineIdx(Math.max(0, Math.min(i, systems.length - 1))),
    [systems.length],
  );

  // Pending marks belong to the line they were drawn on: moving on drops them, and says so.
  const pendingRef = useRef(pending);
  pendingRef.current = pending;
  useEffect(() => {
    const dropped = pendingRef.current.length;
    setPending([]);
    setNotice(dropped ? `${dropped} unsaved circle${dropped > 1 ? 's' : ''} dropped when you left that line.` : '');
  }, [lineIdx, slug]);

  // Keys run whatever this render's handlers are (set below, once they exist).
  const keyRef = useRef<(e: KeyboardEvent) => void>(() => undefined);
  const mouseRef = useRef<(button: number) => void>(() => undefined);
  useEffect(() => {
    if (!hasLines) return;
    const onKey = (e: KeyboardEvent) => keyRef.current(e);
    // #11353: one-handed on his trackball. Mouse back / forward step bars, the middle button
    // toggles the overlay, right-click drops the last circle. Pressing them is swallowed so
    // back does not navigate and middle does not start autoscroll.
    const onMouse = (e: MouseEvent) => {
      if (e.button === 0) return;
      e.preventDefault();
      if (e.type === 'mouseup') mouseRef.current(e.button);
    };
    const noMenu = (e: MouseEvent) => e.preventDefault();
    window.addEventListener('keydown', onKey);
    window.addEventListener('mousedown', onMouse);
    window.addEventListener('mouseup', onMouse);
    window.addEventListener('contextmenu', noMenu);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('mousedown', onMouse);
      window.removeEventListener('mouseup', onMouse);
      window.removeEventListener('contextmenu', noMenu);
    };
  }, [hasLines]);

  // Crop for the current line.
  const cropRel = sys?.crop ?? '';
  useEffect(() => {
    const bridge = getBridge();
    if (!bridge || !cropRel) return;
    const key = `${slug}/${cropRel}`;
    const cached = crops.current.get(key);
    if (cached) {
      setCropUrl(cached);
      return;
    }
    let disposed = false;
    setCropUrl('');
    bridge
      .reviewCrop(slug, cropRel)
      .then((url) => {
        crops.current.set(key, url);
        if (!disposed) setCropUrl(url);
      })
      .catch((e) => !disposed && setError(errText(e)));
    return () => {
      disposed = true;
    };
  }, [slug, cropRel]);

  // One OSMD per opened piece (and per score revision); the XML loads once.
  const xmlRef = useRef('');
  xmlRef.current = piece?.musicxml ?? '';
  useEffect(() => {
    const host = scoreHostRef.current;
    if (!host || !sha) return;
    let disposed = false;
    setEngine(null);
    setScoreData(null);
    setScoreError('');
    const osmd = new OpenSheetMusicDisplay(host, {
      ...OSMD_OPTIONS,
      // Each render is one line, which OSMD would leave unstretched as a "last" line: fill the width like the scan.
      stretchLastSystemLine: true,
    });
    osmd
      .load(forOsmd(xmlRef.current))
      .then(() => !disposed && setEngine(osmd))
      .catch((e) => !disposed && setScoreError(errText(e)));
    return () => {
      disposed = true;
      host.innerHTML = '';
    };
  }, [sha, hasLines]);

  // Render just this line's bars and measure them.
  useEffect(() => {
    const host = scoreHostRef.current;
    if (!engine || !host) return;
    if (!range) {
      engine.clear();
      setScoreData(null);
      return;
    }
    try {
      engine.setOptions({ drawFromMeasureNumber: range.from, drawUpToMeasureNumber: range.to });
      drawRangeByPosition(engine);
      engine.render();
      const svg = host.querySelector('svg');
      if (!svg) throw new Error('The score did not draw.');
      const box = svg.getBoundingClientRect();
      const w = parseFloat(svg.getAttribute('width') ?? '') || box.width;
      const h = parseFloat(svg.getAttribute('height') ?? '') || box.height;
      setScoreData({
        key: `${range.from}-${range.to}`, frame: { w, h },
        boxes: barBoxes(engine, range.from, range.to), notes: noteBoxes(engine, range.from, range.to),
        svgUrl: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(svg))}`,
      });
      setScoreError('');
    } catch (e) {
      setScoreError(errText(e));
    }
    // range is derived from rangeKey
  }, [engine, rangeKey]);

  const score = scoreData && scoreData.key === rangeKey ? scoreData : null;
  const scanFrame = natural && natural.url === cropUrl ? { w: natural.w, h: natural.h } : null;
  const ink = natural?.url === cropUrl ? natural.ink : undefined;

  const barPos = barAt.line === lineIdx ? barAt.i : 0;
  const curBar = sys?.measures ? sys.measures[0] + barPos : null;
  const where = layout && sys && curBar !== null ? pageLineBar(layout, sys.index, curBar) : null;
  const barFits: BarFit[] = useMemo(() => {
    if (!layout || !sys?.measures || !score || !scanFrame) return [];
    return Array.from({ length: sys.bars }, (_, i) => {
      const m = (sys.measures as [number, number])[0] + i;
      const box = score.boxes.find((b) => b.measure === m);
      return alignBar(sys, layout.crop_scale, scanFrame.h, m,
        box && {
          measure: m, x: box.x, w: box.w, staves: box.lines, head: box.head, note: box.note,
          notes: score.notes.filter((n) => n.measure === m).map((n) => ({ staff: n.staff, y: n.y })),
        }, ink);
    });
  }, [layout, sys, score, scanFrame?.h, ink]); // eslint-disable-line react-hooks/exhaustive-deps
  const fits = barFits.flatMap((f) => (f.ok ? f.fits : []));
  const unaligned = barFits.filter((f) => !f.ok) as Extract<BarFit, { ok: false }>[];
  // #8341: bars laid over the scan whose own self-check found notes the overlay may misplace.
  const doubtful = barFits.filter((f) => f.ok && f.check) as Extract<BarFit, { ok: true }>[];
  const moveBar = (dir: 1 | -1) => {
    const to = stepBar(systems, lineIdx, barPos, dir);
    if (!to) return;
    if (to.linePos !== lineIdx) go(to.linePos);
    setBarAt({ line: to.linePos, i: to.barPos });
  };

  // Write path: every change goes through main, and the reply replaces the piece.
  const act = async (call: (bridge: ReviewBridge) => Promise<Piece>): Promise<Piece | null> => {
    const bridge = getBridge();
    if (!bridge) return null;
    setBusy(true);
    try {
      const p = await call(bridge);
      setPiece(p);
      setError('');
      return p;
    } catch (e) {
      setError(errText(e));
      return null;
    } finally {
      setBusy(false);
    }
  };
  const append = (event: AppendEvent) => act((b) => b.reviewAppend(slug, event));

  // A re-check takes a minute or so: look again every few seconds while one is pending.
  const pendingChecks = Object.values(piece?.checks ?? {}).some((c) => c.state === 'checking' || c.state === 'waiting');
  useEffect(() => {
    const bridge = getBridge();
    if (!bridge || !pendingChecks) return;
    const timer = setInterval(() => {
      bridge.reviewPiece(slug).then(setPiece, () => undefined);
    }, CHECK_POLL_MS);
    return () => clearInterval(timer);
  }, [slug, pendingChecks]);

  const scanBar = (m: number | null): Rect | null => {
    if (m === null || !sys?.measures || !layout || !scanFrame) return null;
    const i = m - sys.measures[0];
    if (i < 0 || i >= sys.bars) return null;
    const x0 = sys.barlines[i] * layout.crop_scale;
    const x1 = sys.barlines[i + 1] * layout.crop_scale;
    return { x: x0, y: 0, w: x1 - x0, h: scanFrame.h };
  };
  const scoreBar = (m: number | null): Rect | null =>
    (m === null ? undefined : score?.boxes.find((x) => x.measure === m)) ?? null;
  const tinted = (r: Rect | null, tone: Tint['tone']): Tint[] => (r ? [{ x: r.x, y: r.y, w: r.w, h: r.h, tone }] : []);

  const focusBar = focus && sys && focus.system === sys.index ? focus.measure : null;
  const openHere = (piece?.state.marks ?? []).filter((m) => m.status === 'open' && sys && m.system === sys.index);
  // His circle shows what's wrong; the bar is only outlined (a mark from before circles kept notes is filled).
  const circlesOn = (side: Circle['side']): Circle[] => [
    ...openHere.flatMap((m) => (m.circle?.side === side ? [m.circle] : [])),
    ...pending.flatMap((pm, i) =>
      pm.circle.side === side && pending.findIndex((q) => q.circle === pm.circle) === i ? [pm.circle] : []),
  ];
  const tintsOn = (bar: (m: number | null) => Rect | null): Tint[] => [
    ...openHere.flatMap((m) => tinted(bar(m.measure), 'red').map((t) => ({ ...t, outline: !!m.circle }))),
    ...pending.flatMap((pm) => tinted(bar(pm.measure), 'amber').map((t) => ({ ...t, outline: true }))),
    ...(focusBar !== null ? tinted(bar(focusBar), 'amber').map((t) => ({ ...t, outline: true })) : []),
    ...(overlay && curBar !== null && curBar !== focusBar ? tinted(bar(curBar), 'amber').map((t) => ({ ...t, outline: true })) : []),
  ];
  const suspectHere = focusBar === null ? [] : (sys?.suspects ?? []).filter((f) => f.measure === focusBar);

  // One pending mark per bar the circle covers, each with the notes inside it.
  const addPending = (circle: Circle, perBar: { measure: number; staff: number | null; notes: NoteBox[] }[]) => {
    if (perBar.length === 0) {
      setNotice("That circle isn't on a bar of this line, so it wasn't kept.");
      return;
    }
    setNotice('');
    setPending((list) => [...list, ...perBar.map((b) => ({
      key: ++pendingKey.current, circle, measure: b.measure, staff: b.staff, notes: markNotes(b.notes), note: '',
    }))]);
  };
  const onScanCircle = (c: { cx: number; cy: number; r: number }) => {
    const first = sys?.measures?.[0];
    if (!layout || !sys || first === undefined) return;
    const scale = layout.crop_scale;
    const spans: BarSpan[] = Array.from({ length: sys.bars }, (_, i) => ({
      measure: first + i, x0: sys.barlines[i] * scale, x1: sys.barlines[i + 1] * scale,
    }));
    const staff = staffAtY(sys, cropToPage(layout, sys, c.cx, c.cy).y);
    addPending({ side: 'scan', ...c }, barsUnder(spans, c.cx, c.r).map((measure) => {
      const span = spans.find((b) => b.measure === measure) as BarSpan;
      const box = score?.boxes.find((b) => b.measure === measure);
      const share = (x: number) => (x - span.x0) / (span.x1 - span.x0);
      const notes = box && score ? notesInShare(score.notes, measure, staff, box, share(c.cx - c.r), share(c.cx + c.r)) : [];
      return { measure, staff, notes };
    }));
  };
  const onScoreCircle = (c: { cx: number; cy: number; r: number }) => {
    const boxes = score?.boxes ?? [];
    const spans: BarSpan[] = boxes.map((b) => ({ measure: b.measure, x0: b.x, x1: b.x + b.w }));
    // A note's position is its head's corner: a little slack so a snug circle still catches it.
    const reach = { ...c, r: c.r * 1.15 + 4 };
    addPending({ side: 'score', ...c }, barsUnder(spans, c.cx, c.r).map((measure) => ({
      measure,
      staff: scoreHit(boxes.filter((b) => b.measure === measure), c.cx, c.cy).staff,
      notes: score ? notesInCircle(score.notes, measure, reach) : [],
    })));
  };

  // #5729: a click on a bar flags it at once (red); a click on a flagged bar takes it back.
  // One toggle per bar at a time: a quick double click must not flag it twice.
  const flagging = useRef(new Set<number>());
  const toggleFlag = (measure: number | null, staff: number | null) => {
    if (!sys || measure === null) {
      setNotice("That isn't on a bar of this line.");
      return;
    }
    if (flagging.current.has(measure)) return;
    setNotice('');
    const flags = openHere.filter((m) => m.measure === measure);
    flagging.current.add(measure);
    void (async () => {
      try {
        if (flags.length) {
          for (const m of flags) if (!(await append({ kind: 'withdraw', mark: m.id }))) return;
        } else {
          await append({ kind: 'mark', system: sys.index, measure, staff, note: '' });
        }
      } finally {
        flagging.current.delete(measure);
      }
    })();
  };
  const onScanClick = (pt: { x: number; y: number }) => {
    if (!layout || !sys) return;
    const page = cropToPage(layout, sys, pt.x, pt.y);
    toggleFlag(measureAtX(sys, page.x), staffAtY(sys, page.y));
  };
  const onScoreClick = (pt: { x: number; y: number }) => {
    const boxes = (score?.boxes ?? []).filter((b) => pt.x >= b.x && pt.x < b.x + b.w);
    const measure = boxes[0]?.measure ?? null;
    toggleFlag(measure, measure === null ? null : scoreHit(boxes, pt.x, pt.y).staff);
  };

  // One save at a time (a held Enter or Enter-then-click would save the rest twice).
  const savingRef = useRef(false);
  /** True once every circle is saved. */
  const submitMarks = async (): Promise<boolean> => {
    if (!sys || savingRef.current) return false;
    const saved = new Set<number>();
    savingRef.current = true;
    setNotice('');
    try {
      for (const { key } of pending) {
        // Read it fresh: leaving the line drops what's left, and a note may have been typed meanwhile.
        const pm = pendingRef.current.find((q) => q.key === key);
        if (!pm) return false;
        const p = await append({
          kind: 'mark', system: sys.index, measure: pm.measure, staff: pm.staff,
          note: pm.note.trim(), circle: pm.circle, notes: pm.notes,
        });
        if (!p) return false; // the error shows; what's left stays pending
        saved.add(key);
        setPending((list) => list.filter((q) => q.key !== key));
      }
      return pendingRef.current.every((q) => saved.has(q.key)); // one may have been drawn meanwhile
    } finally {
      savingRef.current = false;
    }
  };
  // #8698: leaving for the Score tab drops unsaved marks, so it asks first.
  const [askLeave, setAskLeave] = useState(false);
  useEffect(() => {
    if (!pending.length) setAskLeave(false);
  }, [pending.length]);
  const playInScore = () => useTutorStore.getState().requestPiece(`file:${scoreFile}`, false);
  const dropLast = () => {
    const last = pending[pending.length - 1];
    if (!last) return;
    setPending(pending.slice(0, -1));
    setNotice(`Dropped the circle on bar ${last.measure}; it wasn't saved.`);
  };

  // #5729 (Todd msg 57828): "Submit review" at the end. Nothing flagged: verified. Flagged bars
  // go to our second look, and it's verified once they're fixed. Only the button submits.
  const submitRef = useRef<HTMLButtonElement>(null);
  const submitNotice = (st: ReviewState) => {
    const open = st.marks.filter((m) => m.status === 'open').length;
    return st.verified || open === 0
      ? 'Submitted. Verified by you.'
      : `Submitted. We're taking a second look at ${open} flagged bar${open === 1 ? '' : 's'}; it's verified once ${open === 1 ? "it's" : "they're"} fixed.`;
  };
  const submitReview = async () => {
    if (!piece || busy) return;
    if (pending.length) {
      setNotice('Save or drop the circled marks first.');
      return;
    }
    if (piece.state.doneAt !== null) {
      setNotice(submitNotice(piece.state));
      return;
    }
    const p = await append({ kind: 'review_done' });
    if (p) setNotice(submitNotice(p.state));
  };
  // Past the last line lands him on Submit; it doesn't submit by itself.
  const forward = () => {
    if (lineIdx < systems.length - 1) {
      go(lineIdx + 1);
      return;
    }
    submitRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    submitRef.current?.focus();
    if (piece?.state.doneAt === null) setNotice("That's the last line. Press Submit review when you're done.");
  };

  // J/K: the next or previous lint-flagged bar, across lines. Only moves; never confirms.
  const jumpSuspect = (dir: 1 | -1) => {
    const all = systems.flatMap((s, i) => suspectBars(s).map((measure) => ({ i, system: s.index, measure })));
    if (all.length === 0) {
      setNotice('No suspect bars in this piece.');
      return;
    }
    const at = focusBar ?? -Infinity;
    const cmp = (a: { i: number; measure: number }) => a.i - lineIdx || a.measure - at;
    const target = dir > 0
      ? all.find((a) => cmp(a) > 0) ?? all[0]
      : [...all].reverse().find((a) => cmp(a) < 0) ?? all[all.length - 1];
    if (target.i !== lineIdx) go(target.i);
    setFocus({ system: target.system, measure: target.measure });
  };

  keyRef.current = (e: KeyboardEvent) => {
    // A circle's note box handles its own Enter / Esc.
    if (isTyping(e.target) || e.ctrlKey || e.altKey || e.metaKey) return;
    // A held key repeats: that may move, never save one after another.
    if (e.repeat && e.key === 'Enter') {
      e.preventDefault();
      return;
    }
    const onButton = e.target instanceof HTMLElement && !!e.target.closest('button, [role="button"]');
    const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    if (e.shiftKey && (key === 'ArrowLeft' || key === 'ArrowRight')) {
      setWipe((w) => Math.max(0, Math.min(1, w + (key === 'ArrowLeft' ? -0.05 : 0.05))));
    } else if (key === 'ArrowLeft') go(lineIdx - 1);
    else if (key === 'ArrowRight' || key === 'PageDown') forward();
    else if (key === 'o') setOverlay((v) => !v);
    else if (key === '.') moveBar(1);
    else if (key === ',') moveBar(-1);
    else if (key === 'j') jumpSuspect(1);
    else if (key === 'k') jumpSuspect(-1);
    else if (key === 'Escape') dropLast();
    else if (key === 'Enter' && !onButton && pending.length) void submitMarks();
    else return;
    e.preventDefault();
  };
  mouseRef.current = (button: number) => {
    // #5729: back / forward step a whole line, like Page Down (bars stay on , and .).
    if (button === 3) go(lineIdx - 1);
    else if (button === 4) forward();
    else if (button === 1) setOverlay((v) => !v);
    else if (button === 2) dropLast();
  };

  if (loadError || !piece) {
    return (
      <div data-testid="review-piece">
        <button title="Go back to the list of pieces." onClick={onBack} className="mb-3 text-sm text-gray-400 hover:text-white">← All pieces</button>
        {loadError
          ? <p className="text-red-400" data-testid="review-error">{loadError}</p>
          : <p className="text-gray-400">Lining up the scan…</p>}
      </div>
    );
  }

  const { state } = piece;
  const openCount = state.marks.filter((m) => m.status === 'open').length;
  // Lines count as looked at once he has finished (or, from before #5729, confirmed them).
  const looked = (index: number) => state.doneAt !== null || state.confirmed[index] !== undefined;

  const jumpToMark = (m: MarkState) => {
    const i = systems.findIndex((s) => s.index === m.system);
    if (i >= 0) go(i);
  };

  return (
    <div className="w-full" data-testid="review-piece">
      <button title="Go back to the list of pieces." onClick={onBack} className="mb-3 text-sm text-gray-400 hover:text-white">← All pieces</button>
      <div className="mb-3 flex flex-wrap items-baseline gap-x-4">
        <h2 className="text-xl font-semibold">{piece.title}</h2>
        {hasLines && (
          <button title="Done checking this score: send your review."
            data-testid="review-submit-top"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => void submitReview()}
            disabled={busy}
            className="rounded bg-green-700 px-3 py-1 text-sm font-medium hover:bg-green-600 disabled:opacity-40"
          >
            {state.doneAt !== null ? '✔ Submitted' : 'Submit review'}
          </button>
        )}
        {scoreFile && (
          <button title="Open this piece in the Score tab, ready to play."
            data-testid="review-play"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => (unsavedMarks(pending.length) ? setAskLeave(true) : playInScore())}
            className="rounded bg-gray-800 px-3 py-1 text-sm hover:bg-gray-700"
          >
            Play it in Score
          </button>
        )}
        {state.verified ? (
          <span className="text-sm text-green-400" data-testid="review-status">Verified by you</span>
        ) : (
          <span className="text-sm text-gray-400" data-testid="review-status">
            {state.doneAt !== null ? 'Submitted' : 'Not submitted yet'}
            {openCount > 0 && ` · ${openCount} flagged bar${openCount === 1 ? '' : 's'}`}
          </span>
        )}
      </div>
      {askLeave && pending.length > 0 && (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded bg-gray-900 p-3" data-testid="review-leave">
          <span className="text-sm text-amber-300">{unsavedMarks(pending.length)}</span>
          <button title="Save what you circled, then open this piece in the Score tab."
            data-testid="review-leave-save"
            onClick={() => void submitMarks().then((ok) => ok && playInScore())}
            disabled={busy}
            className="rounded bg-green-700 px-3 py-1 text-sm hover:bg-green-600 disabled:opacity-40"
          >
            Save and play
          </button>
          <button title="Open this piece in the Score tab without saving what you circled."
            data-testid="review-leave-drop"
            onClick={playInScore}
            disabled={busy}
            className="rounded bg-gray-800 px-3 py-1 text-sm hover:bg-gray-700 disabled:opacity-40"
          >
            Play without saving
          </button>
          <button title="Stay on this page and keep your marks."
            data-testid="review-leave-stay"
            onClick={() => setAskLeave(false)}
            className="rounded bg-gray-800 px-3 py-1 text-sm hover:bg-gray-700"
          >
            Stay here
          </button>
        </div>
      )}
      {state.externalChange && (
        <p className="mb-3 text-sm text-amber-400">
          The score changed since you last went through it; step through it again to verify.
        </p>
      )}
      {error && <p className="mb-3 text-sm text-red-400" data-testid="review-error">{error}</p>}
      {!hasLines && (
        <p className="mb-3 text-gray-300" data-testid="review-no-lines">
          {layout ? 'This scan could not be lined up with the score.' : 'There is no scan of this piece to compare it with.'}
        </p>
      )}

      {hasLines && sys && (
        <>
          <div className={`mb-3 flex flex-wrap items-center gap-2${TOUCH}`}>
            <button title="Go to the previous line of the score."
              data-testid="review-prev"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => go(lineIdx - 1)}
              disabled={lineIdx <= 0}
              className="rounded bg-gray-800 px-3 py-1 text-sm hover:bg-gray-700 disabled:opacity-40"
            >
              Prev
            </button>
            <span data-testid="review-line-label" className="text-sm text-gray-200">
              Line {lineIdx + 1} of {systems.length}
            </span>
            <button title="Go to the next line of the score."
              data-testid="review-next"
              onMouseDown={(e) => e.preventDefault()}
              onClick={forward}
              className="rounded bg-gray-800 px-3 py-1 text-sm hover:bg-gray-700 disabled:opacity-40"
            >
              Next
            </button>
            <div className="ml-2 flex flex-wrap gap-1">
              {systems.map((s, i) => {
                const open = state.marks.some((m) => m.status === 'open' && m.system === s.index);
                const tone = open
                  ? 'bg-red-700 hover:bg-red-600'
                  : looked(s.index)
                    ? 'bg-green-700 hover:bg-green-600'
                    : 'bg-gray-700 hover:bg-gray-600';
                const suspects = suspectBars(s).length;
                return (
                  <button
                    key={s.index}
                    data-testid={`review-line-${s.index}`}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => go(i)}
                    aria-current={i === lineIdx ? 'true' : undefined}
                    title={`Line ${s.index}${i === lineIdx ? ' (you are here)' : ''}${open ? ': you marked a bar here' : ''}${
                      suspects ? `; the automatic checker thinks ${suspects} bar${suspects > 1 ? 's' : ''} here may be misread` : ''}.`}
                    className={`relative h-6 min-w-6 rounded px-1 text-xs ${tone} ${
                      // #8341 (18787 c): the line he is on stands out, not just a thin ring.
                      i === lineIdx ? 'z-10 scale-125 font-bold ring-2 ring-sky-400 ring-offset-2 ring-offset-gray-950' : ''}`}
                  >
                    {s.index}
                    {suspects > 0 && (
                      <span className="absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full bg-amber-400" data-testid="review-suspect-dot" />
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* #8341 (18787 b): say what the colours mean, on screen (a touch screen never shows hover text). */}
          <p className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-400" data-testid="review-line-legend">
            <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-amber-400" />yellow dot: the automatic checker thinks a bar on that line may be misread</span>
            <span><span className="mr-1 inline-block h-2.5 w-2.5 rounded-sm bg-red-700" />red: you marked a bar there</span>
            <span><span className="mr-1 inline-block h-2.5 w-2.5 rounded-sm bg-green-700" />green: you've looked at it</span>
            <span><span className="mr-1 inline-block h-2.5 w-2.5 rounded-sm ring-2 ring-sky-400" />blue ring: the line you're on</span>
          </p>
          <div className={`mb-2 flex flex-wrap items-center gap-2${TOUCH}`} data-testid="review-overlay-bar">
            <button
              data-testid="review-overlay-toggle"
              aria-pressed={overlay}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => setOverlay((v) => !v)}
              className={`rounded px-3 py-1 text-sm ${overlay ? 'bg-blue-700 hover:bg-blue-600' : 'bg-gray-800 hover:bg-gray-700'}`}
              title="Lay the score over the scan (O)"
            >
              Overlay {overlay ? 'on' : 'off'}
            </button>
            <button
              data-testid="review-bar-prev"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => moveBar(-1)}
              className="rounded bg-gray-800 px-2 py-1 text-sm hover:bg-gray-700"
              title="Previous bar (,)"
            >
              ◀ Bar
            </button>
            <span data-testid="review-bar-label" className="text-sm text-gray-200">
              {where ? `${where.label} [bar ${curBar}]` : 'This line has no bars matched to the score'}
            </span>
            <button
              data-testid="review-bar-next"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => moveBar(1)}
              className="rounded bg-gray-800 px-2 py-1 text-sm hover:bg-gray-700"
              title="Next bar (.)"
            >
              Bar ▶
            </button>
          </div>
          <div className="mb-1 text-xs uppercase tracking-wide text-gray-500">Scan</div>
          {!mapped && (
            <p className="mb-1 text-sm text-amber-300">
              This line doesn't line up with the score: circle the bar on the score side.
            </p>
          )}
          <div className="relative mb-3 min-h-16 overflow-hidden rounded bg-white">
            {cropUrl && (
              <img
                src={cropUrl}
                alt={`Scan of line ${sys.index}`}
                draggable={false}
                className="block w-full select-none"
                onLoad={(e) => {
                  const img = e.currentTarget;
                  const ink = layout ? inkColumns(img, sys, layout.crop_scale) : undefined;
                  setNatural({ url: cropUrl, w: img.naturalWidth, h: img.naturalHeight, ink });
                }}
              />
            )}
            {overlay && scanFrame && score && fits.length > 0 && (
              <DigitalLayer frame={scanFrame} svgUrl={score.svgUrl} svgFrame={score.frame} fits={fits} wipe={wipe}
                check={doubtful.map((f) => f.measure).join(',')} />
            )}
            {scanFrame && (
              <DrawOverlay
                testId="review-scan-overlay"
                frame={scanFrame}
                disabled={!mapped}
                circles={circlesOn('scan')}
                tints={tintsOn(scanBar)}
                onCircle={onScanCircle}
                onClick={onScanClick}
              />
            )}
          </div>

          {overlay && (
            <div className="mb-3">
              <input title="Slide to show more or less of the scan under the score."
                type="range"
                data-testid="review-wipe"
                aria-label="Slide the score off the scan"
                min={0}
                max={100}
                value={Math.round(wipe * 100)}
                onChange={(e) => setWipe(Number(e.target.value) / 100)}
                className="w-full accent-blue-600"
              />
              {/* #8341 (18787 a): engraving differences are not note errors. */}
              <p className="text-xs text-gray-400" data-testid="review-overlay-note">
                Blue is the score laid over the scan. Its stems and beams may point or join differently from the
                print; that is only how it is drawn. A note head on a different line or space, or a missing or extra
                note, is a real difference.
              </p>
              {doubtful.length > 0 && (
                <p className="text-sm text-amber-300" data-testid="review-overlay-doubt">
                  {doubtful.map((f) => {
                    const at = layout && sys ? pageLineBar(layout, sys.index, f.measure) : null;
                    return `In ${at ? at.label.replace(/^Page/, 'page') : `bar ${f.measure}`}, ${f.check}.`;
                  }).join(' ')}{' '}
                  Check {doubtful.length > 1 ? 'those bars' : 'that bar'} against the scan by eye.
                </p>
              )}
              {unaligned.length > 0 && (
                <p className="text-sm text-amber-300" data-testid="review-unaligned">
                  {unaligned.map((f) => {
                    const at = layout && sys ? pageLineBar(layout, sys.index, f.measure) : null;
                    return `Can't lay the score over ${at ? at.label.replace(/^Page/, 'page') : `bar ${f.measure}`}: ${f.reason}.`;
                  }).join(' ')}{' '}
                  Compare {unaligned.length > 1 ? 'those bars' : 'that bar'} with the score below.
                </p>
              )}
            </div>
          )}
          <div className="mb-1 text-xs uppercase tracking-wide text-gray-500">Score</div>
          <div
            className="relative mb-3 min-h-16 overflow-hidden rounded bg-white text-black"
            data-testid="review-score"
            data-range={rangeKey}
            data-bars={score ? score.boxes.map((b) => b.measure).join(',') : ''}
          >
            <div ref={scoreHostRef} />
            {score && (
              <DrawOverlay
                testId="review-score-overlay"
                frame={score.frame}
                circles={circlesOn('score')}
                tints={tintsOn(scoreBar)}
                onCircle={onScoreCircle}
                onClick={onScoreClick}
              />
            )}
            {!range && <p className="p-3 text-sm text-gray-600">No score bars for this line.</p>}
            {scoreError && <p className="p-3 text-sm text-red-600">{scoreError}</p>}
          </div>

          {suspectHere.length > 0 && (
            <p className="mb-2 text-sm text-amber-300" data-testid="review-suspect">
              Suspect bar {focusBar}: {suspectHere.map((f) => f.detail).join('; ')}
            </p>
          )}
          {notice && <p className="mb-2 text-sm text-amber-300" data-testid="review-notice">{notice}</p>}

          {pending.length > 0 && (
            <div className="mb-3 space-y-2 rounded bg-gray-900 p-3" data-testid="review-pending">
              {pending.map((pm, i) => (
                <div key={pm.key} className="flex flex-wrap items-center gap-2" data-testid="review-pending-mark">
                  <span className="text-sm text-amber-300">
                    Bar {pm.measure}{staffWords(pm.staff)}
                    {pm.notes.length > 0 && <span className="text-amber-200">: {describeNotes(pm.notes)}</span>}
                  </span>
                  <input title="Type what looks wrong in this bar if you like. Press Enter to save the mark."
                    data-testid="review-mark-input"
                    autoFocus={i === pending.length - 1}
                    placeholder="what's wrong? (optional)"
                    value={pm.note}
                    onChange={(e) => {
                      const note = e.target.value;
                      setPending((list) => list.map((q) => (q.key === pm.key ? { ...q, note } : q)));
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') void submitMarks();
                      else if (e.key === 'Escape') dropLast();
                    }}
                    className="min-w-48 flex-1 rounded border border-gray-700 bg-gray-950 px-2 py-1 text-sm text-white"
                  />
                </div>
              ))}
              <div className="flex gap-2">
                <button title="Save the bar or bars you marked as wrong."
                  data-testid="review-mark-submit"
                  onClick={() => void submitMarks()}
                  disabled={busy}
                  className="rounded bg-red-700 px-3 py-1 text-sm hover:bg-red-600 disabled:opacity-40"
                >
                  Save {pending.length > 1 ? `${pending.length} marks` : 'mark'}
                </button>
                <button title="Remove the most recent mark that you have not saved yet."
                  data-testid="review-mark-drop"
                  onClick={dropLast}
                  className="rounded bg-gray-800 px-3 py-1 text-sm hover:bg-gray-700"
                >
                  Drop last
                </button>
              </div>
            </div>
          )}

          <div className="mb-6 flex flex-wrap items-center gap-x-6 gap-y-2">
            <button title="Done checking this score: send your review."
              ref={submitRef}
              data-testid="review-submit"
              onClick={() => void submitReview()}
              disabled={busy}
              className="rounded bg-green-700 px-4 py-2 font-medium hover:bg-green-600 focus:ring-2 focus:ring-white disabled:opacity-40"
            >
              {state.doneAt !== null ? '✔ Submitted' : 'Submit review'}
            </button>
            <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-400" data-testid="review-keys">
              {KEYS.map(([k, what]) => (
                <div key={k} className="flex gap-1">
                  <dt><kbd className="rounded bg-gray-800 px-1 text-gray-200">{k}</kbd></dt>
                  <dd>{what}</dd>
                </div>
              ))}
            </dl>
          </div>
        </>
      )}

      <MarksList
        slug={slug}
        musicxml={piece.musicxml}
        marks={state.marks}
        checks={piece.checks ?? {}}
        busy={busy}
        onJump={jumpToMark}
        onWithdraw={(id) => void append({ kind: 'withdraw', mark: id })}
        onAccept={(proposal) => void act((b) => b.reviewAccept(slug, proposal))}
        onReject={(mark, text) => void append({ kind: 'reject', mark, note: text })}
        onRecheck={(mark) => void act((b) => b.reviewRecheck(slug, mark))}
      />
    </div>
  );
}

function MarksList(props: {
  slug: string;
  musicxml: string;
  marks: MarkState[];
  checks: Record<string, MarkCheck>;
  busy: boolean;
  onJump: (m: MarkState) => void;
  onWithdraw: (id: string) => void;
  onAccept: (proposal: string) => void;
  onReject: (mark: string, note: string) => void;
  onRecheck: (mark: string) => void;
}) {
  const sorted = [...props.marks].sort((a, b) => STATUS_ORDER[a.status] - STATUS_ORDER[b.status] || a.ts - b.ts);
  return (
    <div data-testid="review-marks">
      <h3 className="mb-2 text-sm font-semibold text-gray-300">Marks</h3>
      {sorted.length === 0 && <p className="text-sm text-gray-500">No marks yet.</p>}
      <ul className="space-y-2">
        {sorted.map((m) => (
          <li
            key={m.id}
            data-testid={`review-mark-${m.id}`}
            role="button"
            tabIndex={0}
            onClick={() => props.onJump(m)}
            onKeyDown={(e) => e.key === 'Enter' && props.onJump(m)}
            className={`cursor-pointer rounded bg-gray-900 px-3 py-2 text-sm hover:bg-gray-800 ${m.status === 'withdrawn' ? 'opacity-50' : ''}`}
          >
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="font-medium">
                Line {m.system}, bar {m.measure ?? '?'}{staffWords(m.staff)}
                {m.notes.length > 0 && <span className="font-normal text-gray-300">: {describeNotes(m.notes)}</span>}
              </span>
              {m.note && <span className="text-gray-300">{m.note}</span>}
              <span className="ml-auto flex items-center gap-2 text-xs">
                {m.status === 'open' && (
                  <>
                    <CheckBadge check={props.checks[m.id]} />
                    <button title="Take back this mark so this bar is no longer reported as wrong."
                      onClick={(e) => {
                        e.stopPropagation();
                        props.onWithdraw(m.id);
                      }}
                      disabled={props.busy}
                      className="rounded bg-gray-800 px-2 py-0.5 text-gray-200 hover:bg-gray-700 disabled:opacity-40"
                    >
                      Withdraw
                    </button>
                  </>
                )}
                {m.status === 'applied' && <span className="text-green-400">fixed</span>}
                {m.status === 'withdrawn' && <span className="text-gray-400">withdrawn</span>}
              </span>
            </div>
            {m.status === 'open' && (
              <CheckDetail
                slug={props.slug}
                musicxml={props.musicxml}
                mark={m}
                check={props.checks[m.id]}
                busy={props.busy}
                onAccept={props.onAccept}
                onReject={props.onReject}
                onRecheck={props.onRecheck}
              />
            )}
            {m.ownRejections.length > 0 && (
              <ul className="mt-1 text-xs text-gray-500">
                {m.ownRejections.map((r, i) => (
                  <li key={i}>Still wrong{r ? `: ${r}` : ''}</li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function CheckBadge({ check }: { check: MarkCheck | undefined }) {
  if (!check || check.state === 'checking' || check.state === 'needed') {
    return (
      <>
        <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-amber-400" />
        <span className="text-amber-300">checking…</span>
      </>
    );
  }
  if (check.state === 'waiting') return <span className="text-amber-300">waiting</span>;
  if (check.state === 'us') return <span className="text-sky-300" data-testid="review-needs-us">we'll fix this one</span>;
  const status = check.proposal.status;
  return status === 'ready'
    ? <span className="text-sky-300">fix proposed</span>
    : <span className="text-gray-300">{status === 'no_change' ? 'no change found' : "couldn't check"}</span>;
}

/** Under an open mark: why a check waits, or its proposal with the scan beside the proposed bar. */
function CheckDetail(props: {
  slug: string;
  musicxml: string;
  mark: MarkState;
  check: MarkCheck | undefined;
  busy: boolean;
  onAccept: (proposal: string) => void;
  onReject: (mark: string, note: string) => void;
  onRecheck: (mark: string) => void;
}) {
  const { check, mark } = props;
  const [view, setView] = useState<{ crop: string; musicxml: string | null } | null>(null);
  const [text, setText] = useState('');
  const proposal: Proposal | null = check?.state === 'done' ? check.proposal : null;
  const proposalId = proposal?.id ?? '';
  useEffect(() => {
    const bridge = getBridge();
    setView(null);
    if (!bridge || !proposalId) return;
    let disposed = false;
    bridge.reviewProposal(props.slug, proposalId).then((v) => !disposed && setView(v), () => undefined);
    return () => {
      disposed = true;
    };
  }, [props.slug, proposalId]);

  // Clicks in here are not "jump to this mark".
  const stop = (e: React.SyntheticEvent) => e.stopPropagation();
  const retry = (
    <button title="Check this mark again."
      onClick={() => props.onRecheck(mark.id)}
      disabled={props.busy}
      className="rounded bg-gray-800 px-2 py-0.5 text-xs text-gray-200 hover:bg-gray-700 disabled:opacity-40"
    >
      Try again
    </button>
  );
  if (check?.state === 'us') {
    return (
      <div className="mt-1 text-xs text-sky-200" onClick={stop}>
        We'll fix this one. Nothing more to do here.
      </div>
    );
  }
  if (check?.state === 'waiting') {
    return (
      <div className="mt-1 flex items-center gap-2 text-xs text-amber-200" onClick={stop}>
        <span>{check.reason}</span>
        {mark.measure !== null && retry}
      </div>
    );
  }
  if (!proposal) return null;
  if (proposal.status === 'failed') {
    return (
      <div className="mt-1 flex items-center gap-2 text-xs text-red-300" onClick={stop}>
        <span>{proposal.reason}</span>
        {retry}
      </div>
    );
  }
  const ready = proposal.status === 'ready';
  return (
    <div className="mt-2 space-y-2 border-t border-gray-800 pt-2" data-testid={`review-proposal-${mark.id}`} onClick={stop} onKeyDown={stop}>
      <p className="text-gray-200">
        {ready ? 'Proposed fix: ' : 'The checker thinks this bar matches the scan: '}
        {proposal.explanation}
      </p>
      {view && <img src={view.crop} alt="The scan around this bar" className="max-h-56 rounded bg-white" />}
      {ready && view?.musicxml && (
        <div className="grid grid-cols-2 gap-2">
          <BarRender label="Now" xml={props.musicxml} measure={proposal.measure} />
          <BarRender label="Proposed" xml={view.musicxml} measure={proposal.measure} />
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {ready && thisCopy().practiceOnly && (
          <span className="text-sm text-gray-400" data-testid="review-accept-elsewhere">Accept it on the desk or Pinocchio.</span>
        )}
        {ready && !thisCopy().practiceOnly && (
          <button title="Accept the proposed fix for this bar."
            data-testid="review-accept"
            onClick={() => props.onAccept(proposal.id)}
            disabled={props.busy || !view?.musicxml}
            className="rounded bg-green-700 px-3 py-1 font-medium hover:bg-green-600 disabled:opacity-40"
          >
            Accept
          </button>
        )}
        <input title="Say what is still wrong with the proposed fix, if you like."
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="What's still wrong? (optional)"
          className="min-w-0 flex-1 rounded bg-gray-800 px-2 py-1 text-sm"
        />
        <button title="Tell us the proposed fix did not solve it. Your note is sent with it."
          data-testid="review-still-wrong"
          onClick={() => {
            props.onReject(mark.id, text.trim());
            setText('');
          }}
          disabled={props.busy}
          className="rounded bg-gray-700 px-3 py-1 hover:bg-gray-600 disabled:opacity-40"
        >
          Still wrong
        </button>
      </div>
    </div>
  );
}

/** One bar of a score, drawn on its own. */
function BarRender({ label, xml, measure }: { label: string; xml: string; measure: number }) {
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState('');
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    let disposed = false;
    setFailed('');
    const osmd = new OpenSheetMusicDisplay(el, {
      ...OSMD_OPTIONS,
      drawFromMeasureNumber: measure,
      drawUpToMeasureNumber: measure,
    });
    osmd
      .load(forOsmd(xml))
      .then(() => {
        if (disposed) return;
        drawRangeByPosition(osmd);
        osmd.render();
      })
      .catch((e) => !disposed && setFailed(errText(e)));
    return () => {
      disposed = true;
      el.innerHTML = '';
    };
  }, [xml, measure]);
  return (
    <div className="rounded bg-white p-1 text-black" data-testid={`review-bar-${label.toLowerCase()}`}>
      <div className="text-xs text-gray-600">{label}</div>
      <div ref={host} />
      {failed && <p className="text-xs text-red-600">{failed}</p>}
    </div>
  );
}

// ---- list view ----

function ReviewList({ sort, onSort, onOpen }: { sort: SortMode; onSort: (s: SortMode) => void; onOpen: (slug: string) => void }) {
  const favorites = useSettingsStore((s) => s.favoritePieces);
  const [list, setList] = useState<Summary[] | null>(null);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');

  // Mounted fresh each time the list is shown, so this reloads every time.
  useEffect(() => {
    const bridge = getBridge();
    if (!bridge) {
      setError("Review isn't available here.");
      return;
    }
    let disposed = false;
    bridge
      .reviewList()
      .then((l) => !disposed && setList(l))
      .catch((e) => !disposed && setError(errText(e)));
    return () => {
      disposed = true;
    };
  }, []);

  const shown = useMemo(
    () => (list ? SORTS[sort].order(list, favorites).filter((s) => matchesSearch(s.title, query)) : []),
    [list, sort, favorites, query],
  );

  const toggle = (mode: SortMode) =>
    `rounded px-3 py-1 text-sm ${sort === mode ? 'bg-blue-700 text-white' : 'bg-gray-800 text-gray-300 hover:bg-gray-700'}`;

  return (
    <div className="mx-auto max-w-3xl" data-testid="review-list">
      <h2 className="mb-3 text-xl font-semibold">Review</h2>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Find a piece"
          aria-label="Find a piece"
          title="Type any part of a title to shorten the list."
          data-testid="review-search"
          className="w-48 rounded-md border border-gray-700 bg-gray-900 px-2 py-1 text-sm text-gray-200"
        />
        {(Object.keys(SORTS) as SortMode[]).map((mode) => (
          <button key={mode} title={SORTS[mode].says} aria-pressed={sort === mode} data-testid={`review-sort-${mode}`} onClick={() => onSort(mode)} className={toggle(mode)}>
            {SORTS[mode].label}
          </button>
        ))}
      </div>
      <p className="mb-4 text-sm text-gray-400" data-testid="review-sort-says">{SORTS[sort].says}</p>
      {error && <p className="text-red-400" data-testid="review-error">{error}</p>}
      {!list && !error && <p className="text-gray-400">Loading…</p>}
      {list && !shown.length && query.trim() && <p className="text-gray-400" data-testid="review-none">No piece has “{query.trim()}” in its title.</p>}
      <div className="space-y-1">
        {shown.map((s) => (
          <button title="Open this score to review it against the scan."
            key={s.slug}
            data-testid={`review-row-${s.slug}`}
            onClick={() => onOpen(s.slug)}
            className="block w-full rounded bg-gray-900 px-3 py-2 text-left hover:bg-gray-800"
          >
            <div>
              <span className="mr-2">{trustMark(summaryTrust(s))}</span>
              {s.title}
            </div>
            <div className="text-xs text-gray-500">
              {s.verified ? (
                <span className="text-green-400">Verified by you</span>
              ) : (
                'Not verified yet'
              )}
              {s.openMarks > 0 && ` · ${s.openMarks} flagged bar${s.openMarks === 1 ? '' : 's'}`}
              {s.match === 'partial' && " · some lines don't line up"}
              {s.scan === false ? ' · no scan to compare' : (s.match === 'none' || s.match === null) && ' · scan not lined up'}
              {sort === 'recent' && (s.added ? ` · added ${new Date(s.added).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' })}` : ' · date not known')}
            </div>
          </button>
        ))}
      </div>
    </div>
  );
}

/** #8535: a score isn't copied to the Mac while that could lose his edits there; both copies stay, and this says so. */
function NotSent() {
  const [items, setItems] = useState<NotSentScore[]>([]);
  useEffect(() => {
    const look = () => void getBridge()?.reviewNotSent?.().then(setItems, () => undefined);
    look();
    const timer = setInterval(look, NOT_SENT_POLL_MS);
    return () => clearInterval(timer);
  }, []);
  if (!items.length) return null;
  return (
    <div className="mx-auto mb-4 max-w-3xl rounded border border-amber-600 bg-gray-900 px-3 py-2 text-sm text-amber-300" data-testid="review-not-sent">
      {items.map(({ title, why }) => (
        <p key={title ?? ''}>{title ? <><b>{title}</b> was not sent to the piano Mac. {why} Both copies are kept as they are.</> : why}</p>
      ))}
    </div>
  );
}

export function ReviewView() {
  const [slug, setSlug] = useState<string | null>(null);
  const [sort, setSort] = useState<SortMode>('learning');
  return (
    <div className="text-white">
      <NotSent />
      {slug ? (
        <PieceReview key={slug} slug={slug} onBack={() => setSlug(null)} />
      ) : (
        <ReviewList sort={sort} onSort={setSort} onOpen={setSlug} />
      )}
    </div>
  );
}
