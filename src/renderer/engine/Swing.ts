// Swing (#8586, his 12/17 lesson): a piece marked swing wants its eighths long-short, not even.
// Reads the mark, moves the written off-beat eighths to where they swing (Keep going, Play it for me,
// hesitations), and measures how he plays them. Everything goes by where a note falls in its beat, never
// by its order, so a rest or a quarter note in the way can't turn the pairs around (his teacher's trap).
import type { ScoreStep } from './ScoreFollower';

/** Auto = as the piece is marked. */
export type SwingMode = 'auto' | 'swing' | 'straight';

/** The first eighth's share of the beat: 1/2 is even, 2/3 is a triplet swing. */
export const SWING_SHARE = 2 / 3;
/** Fewest measured beats before we say his eighths came out even. */
export const MIN_BEATS = 8;
/** "Too even": less than this much of the way from even to the piece's swing (.57 of the beat for a 2/3 swing). */
const EVEN_PART = 0.42;
/** Players even out as the tempo rises: from this tempo on, .54. */
const FAST_BPM = 180;
const FAST_EVEN_PART = 0.24;
/** Under this much of the marked tempo he is learning the notes: say nothing (Karen, 81601). */
export const SLOW_PART = 0.6;
/** A beat this far off his beats around it is a stop or a stumble, not a rhythm. */
const BEAT_MIN = 0.75;
const BEAT_MAX = 1.33;
/** Beats either side that make "his beats around it", and the fewest of them. */
const NEAR = 4;
const MIN_NEAR = 3;
/** A chord struck over more than this share of the beat has no one moment to measure. */
const MAX_SPREAD = 0.1;
const EPS = 1e-3;

const median = (xs: number[]) => {
  const s = [...xs].sort((a, b) => a - b);
  const mid = s.length >> 1;
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
};

/** The swing the score asks for, as the first eighth's share of the beat; null = none, or one we can't follow. */
export function readSwing(xml: string): number | null {
  const words = [...xml.matchAll(/<words\b[^>]*>([^<]*)<\/words>/g)].map((m) => m[1].trim().toLowerCase());
  // Straight anywhere: only part of the piece swings, and we don't know which.
  if (/<straight\s*(\/>|><\/straight>)/.test(xml) || words.some((w) => /\bstraight\b/.test(w))) return null;
  const mark = /<swing>([\s\S]*?)<\/swing>/.exec(xml)?.[1];
  if (mark !== undefined) {
    const type = /<swing-type>\s*(\w+)/.exec(mark)?.[1] ?? 'eighth';
    const long = Number(/<first>\s*(\d+)/.exec(mark)?.[1]);
    const short = Number(/<second>\s*(\d+)/.exec(mark)?.[1]);
    const share = long / (long + short);
    return type === 'eighth' && share > 0.5 && share <= 0.8 ? share : null;
  }
  const says = (w: string) => /\b(swing|swung|shuffle)( (feel|eighths|time))?[.!)]*$/.test(w) && !/\b(no|not|don't|without)\b/.test(w);
  return words.some(says) ? SWING_SHARE : null;
}

/** The swing in force for a piece: its own mark, or his choice for it. null = even eighths, as written. */
export function swingFor(mode: SwingMode | undefined, mark: number | null): number | null {
  if (mode === 'straight') return null;
  return mode === 'swing' ? mark ?? SWING_SHARE : mark;
}

/** Which quarter-note beat a step is in (its start), and how far into it (0-1). null = can't be told: left as written. */
function placeOf(step: ScoreStep): { pulse: number; at: number } | null {
  const bar = step.bar;
  if (!bar || !(/\/4$/.test(bar.sig) || bar.sig === '2/2')) return null;
  let origin = bar.start;
  if (bar.len < bar.beats - EPS && Math.abs(bar.len - Math.round(bar.len)) > EPS) {
    // A short bar with half a beat in it. The opening pickup counts back from its end, as the click does (lapClicks).
    // Further on it may be the end of a phrase or a pickup: counted from the wrong side, long and short would change places.
    if (bar.start > EPS) return null;
    origin = bar.len - Math.ceil(bar.len - EPS);
  }
  const pos = step.beat - origin;
  const n = Math.floor(pos + EPS);
  return { pulse: origin + n, at: Math.max(0, pos - n) };
}

/** One beat: the steps on it and on its off-beat eighth. plain = no other division (16ths and written triplets stay as written). */
interface Beat { on?: number; off?: number; plain: boolean }

/** A repeat plays the same beats again: each time through has its own. */
const PASS = 1e9;

/** The beats by their start (in thousandths), in the order they are played. */
function beatsOf(steps: readonly ScoreStep[]): Map<number, Beat> {
  const beats = new Map<number, Beat>();
  let pass = 0;
  steps.forEach((step, i) => {
    if (i > 0 && step.beat < steps[i - 1].beat) pass++;
    const p = placeOf(step);
    if (!p) return;
    const key = pass * PASS + Math.round(p.pulse * 1000);
    const b = beats.get(key) ?? { plain: true };
    if (p.at < EPS) b.on = i;
    else if (Math.abs(p.at - 0.5) < EPS) b.off = i;
    else b.plain = false;
    beats.set(key, b);
  });
  return beats;
}

const memo = new WeakMap<readonly ScoreStep[], Map<number, ScoreStep[]>>();

/** The steps with each off-beat eighth moved to where it swings. No swing: the very same array. */
export function swingSteps(steps: ScoreStep[], share: number | null): ScoreStep[] {
  if (share === null) return steps;
  const known = memo.get(steps) ?? new Map<number, ScoreStep[]>();
  memo.set(steps, known);
  let out = known.get(share);
  if (!out) {
    const offs = new Set([...beatsOf(steps).values()].filter((b) => b.plain).map((b) => b.off));
    out = steps.map((s, i) => (offs.has(i) ? { ...s, beat: s.beat - 0.5 + share, swungBy: share - 0.5 } : s));
    known.set(share, out);
  }
  return out;
}

/** What he struck, step by step, since the lap (or his last pause) began. */
export interface SwingRun {
  /** Step -> when each of its notes was struck. */
  struck: Map<number, number[]>;
  /** Steps with a wrong note or a stray on them: the time around them says nothing. */
  spoiled: Set<number>;
  last: number;
}
export const newSwingRun = (): SwingRun => ({ struck: new Map(), spoiled: new Set(), last: -1 });

export function swingNote(run: SwingRun, step: number, at: number, credited: boolean): void {
  run.last = step;
  if (credited) run.struck.set(step, [...(run.struck.get(step) ?? []), at]);
  else run.spoiled.add(step);
}

export interface SwungBeat { bar: number; share: number; ms: number }

/** Each beat we could measure: the off-beat's place between this beat and the next. The rest are left out. */
export function measureSwing(steps: readonly ScoreStep[], run: SwingRun): SwungBeat[] {
  const when = (i: number | undefined): { at: number; spread: number } | null => {
    // #8892: a grace run takes time of its own, so its step's beats aren't measured.
    if (i === undefined || steps[i].grace || run.spoiled.has(i)) return null;
    const hits = run.struck.get(i);
    // A note carried over from before was not struck here, so the step has no full strike to time.
    if (!hits?.length || hits.length !== new Set(steps[i].notes).size) return null;
    const first = Math.min(...hits);
    const last = Math.max(...hits);
    return { at: (first + last) / 2, spread: last - first };
  };
  // Every beat he struck whose next beat he struck too, eighths or not: his pace around each one.
  const written = beatsOf(steps);
  const beats = [...written].flatMap(([key, b]) => {
    const on = when(b.on);
    const next = when(written.get(key + 1000)?.on);
    return on && next && next.at > on.at ? [{ ...b, start: on, next, ms: next.at - on.at }] : [];
  });
  const out: SwungBeat[] = [];
  beats.forEach((b, n) => {
    const off = b.plain ? when(b.off) : null;
    if (!off || b.off === undefined) return;
    const near = beats.slice(Math.max(0, n - NEAR), n + NEAR + 1).map((x) => x.ms);
    if (near.length < MIN_NEAR) return;
    const usual = median(near);
    if (b.ms < BEAT_MIN * usual || b.ms > BEAT_MAX * usual) return;
    if (Math.max(b.start.spread, off.spread, b.next.spread) > MAX_SPREAD * b.ms) return;
    if (off.at <= b.start.at || off.at >= b.next.at) return;
    out.push({ bar: steps[b.off].measure, share: (off.at - b.start.at) / b.ms, ms: b.ms });
  });
  return out;
}

export interface SwingFigure { firstBar: number; lastBar: number; beats: number; share: number; bpm: number }

/** His swing over these beats, for the log and the practice report. */
export function swingFigure(beats: readonly SwungBeat[]): SwingFigure | null {
  if (!beats.length) return null;
  const bars = beats.map((b) => b.bar);
  return {
    firstBar: Math.min(...bars),
    lastBar: Math.max(...bars),
    beats: beats.length,
    share: Math.round(median(beats.map((b) => b.share)) * 1000) / 1000,
    bpm: Math.round(60000 / median(beats.map((b) => b.ms))),
  };
}

/** The longest run of bars whose eighths came out even; null when it can't be told, or he plays well under tempo. */
export function evenBars(steps: readonly ScoreStep[], beats: readonly SwungBeat[], share: number, marked: number | null): SwingFigure | null {
  const byBar = new Map<number, SwungBeat[]>();
  for (const b of beats) byBar.set(b.bar, [...(byBar.get(b.bar) ?? []), b]);
  // A bar with no eighths to swing may sit inside the run; one we couldn't measure ends it.
  const offs = new Set([...beatsOf(steps).values()].filter((b) => b.plain).map((b) => b.off));
  const unsure = new Set(steps.filter((s, i) => s.notes.length > 0 && (offs.has(i) || !placeOf(s))).map((s) => s.measure));
  let best: SwingFigure | null = null;
  let run: SwungBeat[] = [];
  const close = () => {
    const f = swingFigure(run);
    if (f && f.beats >= MIN_BEATS && f.beats > (best?.beats ?? 0) && !(marked && f.bpm < SLOW_PART * marked)) best = f;
    run = [];
  };
  const bars = [...byBar.keys()];
  for (let bar = Math.min(...bars); bar <= Math.max(...bars); bar++) {
    const mine = byBar.get(bar);
    if (!mine) {
      if (unsure.has(bar)) close();
      continue;
    }
    const bpm = 60000 / median(mine.map((b) => b.ms));
    const limit = 0.5 + (share - 0.5) * (bpm >= FAST_BPM ? FAST_EVEN_PART : EVEN_PART);
    if (median(mine.map((b) => b.share)) < limit) run.push(...mine);
    else close();
  }
  close();
  return best;
}
