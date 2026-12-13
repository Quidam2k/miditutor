// #7840: the sustain pedal held down through a chord change, so the old chord blurs into the
// new one. Legato pedalling strikes the new chord, then lifts and presses again. Advice only:
// it never gates the follower, and nothing is said while he plays (the advice banner waits for
// a pause). Sibling of PedalCoach (#9976), which catches the opposite: lifting too early.

const pc = (n: number) => ((n % 12) + 12) % 12;
const pcsOf = (notes: Iterable<number>) => [...new Set([...notes].map(pc))].sort((a, b) => a - b);
const sameSet = (a: readonly number[], b: readonly number[]) => {
  const x = pcsOf(a);
  const y = pcsOf(b);
  return x.length === y.length && x.every((v, i) => v === y[i]);
};

export interface ScoreStepLite {
  notes: number[];
  ringing?: number[];
  measure: number;
}

export interface StepHarmony {
  /** This step starts a new harmony. */
  change: boolean;
  /** Pitch classes of the harmony in force here. */
  pcs: number[];
}

/**
 * The harmony at each step, and whether it changes there. A chord symbol in force wins.
 * Without one, the bar is the harmony (a broken-chord left hand stays inside it): every
 * written pitch class in the bar, changing at the bar's first struck step when the bar's
 * lowest note is a new pitch class.
 */
export function harmonySteps(steps: readonly ScoreStepLite[], chordPcs: readonly (number[] | null)[]): StepHarmony[] {
  const bars = new Map<number, { pcs: number[]; bass: number | null; first: number }>();
  steps.forEach((step, i) => {
    const notes = [...step.notes, ...(step.ringing ?? [])];
    const bar = bars.get(step.measure) ?? { pcs: [], bass: null, first: -1 };
    bar.pcs = pcsOf([...bar.pcs, ...notes]);
    if (notes.length) bar.bass = Math.min(bar.bass ?? Infinity, ...notes);
    if (bar.first < 0 && step.notes.length) bar.first = i;
    bars.set(step.measure, bar);
  });
  let lastBass: number | null = null; // pitch class of the previous bar's lowest note
  // The symbol in force at the last struck step (one that starts on a rest is judged at its first note).
  let lastSym: number[] | null = null;
  return steps.map((step, i) => {
    const sym = chordPcs[i] ?? null;
    const prevSym = lastSym;
    const struck = step.notes.length > 0;
    if (struck) lastSym = sym;
    if (sym) {
      // A symbol appearing where none was is not judged.
      return { change: struck && prevSym !== null && !sameSet(prevSym, sym), pcs: pcsOf(sym) };
    }
    const bar = bars.get(step.measure)!;
    let change = false;
    if (bar.first === i) {
      const bass = bar.bass === null ? null : pc(bar.bass);
      change = prevSym === null && lastBass !== null && bass !== null && bass !== lastBass;
      if (bass !== null) lastBass = bass;
    }
    return { change, pcs: bar.pcs };
  });
}

export interface PedalBlurHit {
  step: number;
  bar: number;
  /** How long the pedal stayed down after the new chord was struck. */
  heldMs: number;
  /** Notes ringing only on the pedal that are not in the new chord. */
  blurred: number[];
}

interface Pending {
  at: number;
  step: number;
  bar: number;
  blurred: number[];
}

export class PedalBlur {
  private readonly holdMs: number;
  private pending: Pending | null = null;

  constructor(opts: { holdMs?: number } = {}) {
    this.holdMs = opts.holdMs ?? 300;
  }

  /** He struck the first note of a step that starts a new harmony. */
  change(
    at: number,
    ctx: { step: number; bar: number },
    pedalDown: boolean,
    pedalOnly: Iterable<number>,
    harmonyPcs: Iterable<number>,
  ): PedalBlurHit | null {
    const hit = this.overdue(at);
    if (!pedalDown) return hit;
    const harmony = new Set([...harmonyPcs].map(pc));
    const blurred = [...new Set(pedalOnly)].filter((n) => !harmony.has(pc(n))).sort((a, b) => a - b);
    // Everything still ringing belongs to the new chord: no blur. A newer change replaces a
    // pending one still inside its window (two changes 300 ms apart: the later one is judged).
    if (blurred.length) this.pending = { at, step: ctx.step, bar: ctx.bar, blurred };
    return hit;
  }

  /** A pedal event: a lift in time cancels the check, a late one is a hit. */
  pedal(down: boolean, at: number): PedalBlurHit | null {
    if (down) return this.overdue(at);
    const p = this.pending;
    if (!p) return null;
    this.pending = null;
    return at - p.at <= this.holdMs ? null : this.hitOf(p, at);
  }

  /** Any later note: the pedal stayed down past the window. */
  noteOn(at: number): PedalBlurHit | null {
    return this.overdue(at);
  }

  /** At a lap end. */
  flush(now: number): PedalBlurHit | null {
    return this.overdue(now);
  }

  reset(): void {
    this.pending = null;
  }

  private overdue(at: number): PedalBlurHit | null {
    const p = this.pending;
    if (!p || at - p.at <= this.holdMs) return null;
    this.pending = null;
    return this.hitOf(p, at);
  }

  private hitOf(p: Pending, at: number): PedalBlurHit {
    return { step: p.step, bar: p.bar, heldMs: at - p.at, blurred: p.blurred };
  }
}

/** Bars blurred at least `need` times: most first, then by bar; at most 3. */
export function blurBars(hits: readonly PedalBlurHit[], need = 2): { bar: number; count: number }[] {
  const count = new Map<number, number>();
  for (const h of hits) count.set(h.bar, (count.get(h.bar) ?? 0) + 1);
  return [...count]
    .filter(([, n]) => n >= need)
    .map(([bar, n]) => ({ bar, count: n }))
    .sort((a, b) => b.count - a.count || a.bar - b.bar)
    .slice(0, 3);
}
