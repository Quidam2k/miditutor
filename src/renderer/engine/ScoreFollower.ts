// Milestone 2: pure score-following matcher. The Score view extracts one ScoreStep per
// OSMD cursor position; this decides when the cursor may advance. No DOM / OSMD here.
// #5004: an optional loop range wraps back to its first step instead of finishing.
// #9480/#9999: a key held from the step he just finished that the next step asks for
// again is carried over, so he need not re-strike it, but only if it is STILL held
// when he strikes his next note. A chord's normal release then never skips a written
// repeat (Sorcerer's Apprentice bar 29, C5 C5 C5).

// #9994: after a wrong note, the step needs all its notes struck together, each within
// this long of the one before (GestureTracker's chord window), with no wrong key between.
export const CHORD_WINDOW_MS = 120;

// #5516: a key struck this soon after the strike that finished a step, and not part of
// that step, is a graze (his 11/4 log: grazes 7-59 ms, real next notes >= 316 ms).
export const GRAZE_MS = 80;

// #8892: a grace run whose notes all land within this of its first one counts in any order
// (a smudged roll that sounds right isn't wrong); played more slowly, it is taken in order.
export const GRACE_ROLL_MS = 500;

export interface ScoreStep {
  /** MIDI notes newly struck at this cursor position. */
  notes: number[];
  /** Position in quarter-note beats from the start. */
  beat: number;
  /** 1-based measure number. */
  measure: number;
  /** #6587: its bar, for the click: start beat, the time signature's length, the bar's real length (a pickup is shorter), "6/8". */
  bar?: { start: number; beats: number; len: number; sig: string };
  /** #8586: how far swing moved it past its written place, in beats. */
  swungBy?: number;
  /** Written notes still sounding here (tied or held over); a re-strike is not wrong. */
  ringing?: number[];
  /** #8892: grace notes before this step's notes, in playing order; each group is struck together. They take no beats. */
  grace?: number[][];
  /** #8892: the notes of a hand with no grace notes here (the bass under the run): they may be struck during it. */
  graceWith?: number[];
}

/**
 * #8892: the grace groups of one cursor position, from its grace notes in score order. `entry` is
 * the written chord a note belongs to. Two hands with runs line up on their last notes.
 */
export function graceGroups(notes: readonly { midi: number; staff: number; entry: unknown }[]): number[][] {
  const byStaff = new Map<number, Map<unknown, number[]>>();
  for (const n of notes) {
    const entries = byStaff.get(n.staff) ?? new Map<unknown, number[]>();
    entries.set(n.entry, [...(entries.get(n.entry) ?? []), n.midi]);
    byStaff.set(n.staff, entries);
  }
  const runs = [...byStaff.values()].map((entries) => [...entries.values()]);
  const length = Math.max(0, ...runs.map((r) => r.length));
  return Array.from({ length }, (_, i) => [...new Set(runs.flatMap((r) => r[i - (length - r.length)] ?? []))]);
}

export type FollowResult =
  // grace (#8892): the key was judged as part of a grace run; a miss there costs no lap, tick or drill.
  | { kind: 'partial'; index: number; remaining: number[]; grace?: boolean }
  | { kind: 'advance'; from: number; to: number }
  | { kind: 'complete'; from: number }
  | { kind: 'loop'; from: number; to: number; lap: number }
  // remaining = the expected notes not yet played at this step (#9986: name only those).
  | { kind: 'wrong'; index: number; played: number; expected: number[]; remaining: number[]; grace?: boolean }
  // #5516: a graze (too soon after the last step) or a key under the velocity floor.
  // Never credited and never resets the step; it only spoils a clean lap.
  | { kind: 'stray'; index: number; played: number; reason: 'graze' | 'soft'; grace?: boolean }
  | { kind: 'ignored' };

/**
 * #8893: the notes he should still be holding at a step: ties still sounding from earlier
 * (`earlier`, the notes not yet run out) and those tied over or marked "hold" at it (`unstruck`).
 */
export function heldOverNotes<N extends { NoteTie?: unknown }>(earlier: readonly N[], unstruck: readonly N[]): N[] {
  return [...earlier.filter((n) => n.NoteTie), ...unstruck];
}

export function soundUntil(steps: readonly ScoreStep[], i: number, last: number, runEnd: number): Map<number, number> {
  // #6425: "Play it for me" holds each note struck at step i until the first later step
  // where it is struck again or no longer rings (tie continuations, long notes under
  // moving ones). Past `last` (the run's or loop's end) it stops at runEnd, in beats.
  const ends = new Map<number, number>();
  for (const midi of steps[i].notes) {
    let end = runEnd;
    for (let j = i + 1; j <= last; j++) {
      if (steps[j].notes.includes(midi) || !steps[j].ringing?.includes(midi)) {
        end = steps[j].beat;
        break;
      }
    }
    ends.set(midi, end);
  }
  return ends;
}

/**
 * #10136: the tie continuations to colour as played when the cursor moves from step
 * `from` to `to`: those in the steps it passed into (empty steps included) whose pitch
 * he is still sounding (key down, or let go under the pedal). `ties[i]` = the MIDI
 * pitches tied over into step i. After a lap wrap, pass from = the loop's first step - 1.
 */
export function heldTies(
  ties: number[][],
  from: number,
  to: number,
  sounding: ReadonlySet<number>,
): Array<{ step: number; index: number }> {
  const out: Array<{ step: number; index: number }> = [];
  for (let step = from + 1; step <= to; step++) {
    (ties[step] ?? []).forEach((midi, index) => {
      if (sounding.has(midi)) out.push({ step, index });
    });
  }
  return out;
}

export class ScoreFollower {
  readonly steps: ScoreStep[];

  private currentIndex = 0;
  private satisfiedNotes = new Set<number>();
  private completions: Array<{ timeMs: number; beat: number }> = [];
  private loopRange: { first: number; last: number } | null = null;
  private currentLap = 1;
  // Added to each completion's beat after a lap wrap, so pace stays continuous.
  private beatOffset = 0;
  // Notes carried into the step he just left; a late re-strike of one is not wrong.
  private prevCarried = new Set<number>();
  // #9993: the chord he just finished. He replays a whole chord after a miss, so a
  // note of it landing just after the advance is not wrong, until he plays on.
  private prevStruck = new Set<number>();
  // #6370: ...but only as part of that burst: each excused note within CHORD_WINDOW_MS of
  // the one before (the finish first). Later, re-striking the last note is a wrong note
  // (Sorcerer's bar 30: C5 again where Bb4 is written was silently ignored).
  private prevStruckMs = -Infinity;
  // #5568: written notes still sounding at the step he just finished (a tied chord he
  // strikes a moment after the melody note that finished the step). Not wrong, and not
  // a graze, at the next step, until he plays on.
  private prevRinging = new Set<number>();
  // #9999: notes of the current step that may carry, decided at his next strike.
  private pendingCarry = new Set<number>();
  // #9994: set by a wrong note on this step; credit then counts only a clean chord.
  private missed = false;
  private lastHitMs = -Infinity;
  // #5516: when a strike last finished a step (not a carry settled at a later strike).
  private lastFinishMs = -Infinity;
  // #8892, the current step's grace run: the group being waited for, what has been struck
  // ("group:midi"), the same hand's notes struck during a roll, the other hand's, and when the roll began.
  private graceDone = 0;
  private graceGot = new Set<string>();
  private graceRolled = new Set<number>();
  private graceOther = new Set<number>();
  private rollMs: number | null = null;
  /** #5516: graze window in ms; 0 turns it off. */
  grazeMs = GRAZE_MS;
  /** #5516: velocity floor (1-127); 0 = off. A softer key is a stray. */
  minVelocity = 0;

  constructor(steps: ScoreStep[]) {
    this.steps = steps.map((step) => ({
      ...step,
      notes: Array.from(new Set(step.notes))
    }));
    this.seek(0);
  }

  get index(): number {
    return this.currentIndex;
  }

  get finished(): boolean {
    return this.currentIndex >= this.steps.length;
  }

  get satisfied(): ReadonlySet<number> {
    const i = this.graceIndex;
    if (i === null) return this.satisfiedNotes;
    return new Set(this.steps[this.currentIndex].grace![i].filter((n) => this.graceGot.has(`${i}:${n}`)));
  }

  /** #8892: which grace group is being waited for, or null once the step's main notes are. */
  get graceIndex(): number | null {
    const groups = this.finished ? undefined : this.steps[this.currentIndex].grace;
    return groups && this.graceDone < groups.length ? this.graceDone : null;
  }

  get expected(): number[] {
    if (this.finished) return [];
    const step = this.steps[this.currentIndex];
    const i = this.graceIndex;
    return [...(i === null ? step.notes : step.grace![i])];
  }

  get range(): { first: number; last: number } | null {
    return this.loopRange ? { ...this.loopRange } : null;
  }

  get lap(): number {
    return this.currentLap;
  }

  /** Loop steps first..last (inclusive, swapped if reversed) and go to the first. */
  setRange(first: number, last: number): void {
    const maxIndex = Math.max(0, this.steps.length - 1);
    const clamp = (i: number) => (Number.isFinite(i) ? Math.max(0, Math.min(maxIndex, Math.trunc(i))) : 0);
    const a = clamp(first);
    const b = clamp(last);
    this.loopRange = { first: Math.min(a, b), last: Math.max(a, b) };
    this.seek(this.loopRange.first);
    this.currentLap = 1;
    // A range with nothing to play behaves as finished (every note is ignored).
    if (this.currentIndex > this.loopRange.last) this.currentIndex = this.steps.length;
  }

  /** #10236: a relaunch puts him back on the lap he was on. */
  restoreLap(lap: number): void {
    this.currentLap = lap;
  }

  clearRange(): void {
    this.loopRange = null;
    this.currentLap = 1;
  }

  /**
   * One key struck. `sounding` = notes still ringing right now (keys held down, plus
   * keys released while the sustain pedal is down), excluding this one.
   */
  /**
   * #9999: settle carry-overs before judging a strike. `held` = keys down right now,
   * excluding the one being struck. A step made only of still-held notes completes
   * here. Returns how the cursor moved, or null if it did not.
   */
  settle(timeMs: number, held: ReadonlySet<number>): FollowResult | null {
    const from = this.currentIndex;
    let lapped = false;
    for (let guard = 0; guard <= this.steps.length && this.pendingCarry.size > 0 && !this.finished; guard++) {
      for (const note of this.pendingCarry) {
        if (!held.has(note)) continue;
        this.satisfiedNotes.add(note);
        this.prevCarried.add(note);
      }
      this.pendingCarry.clear();
      if (this.satisfiedNotes.size < this.steps[this.currentIndex].notes.length) break;
      if (this.finishStep(timeMs, held)) {
        lapped = true;
        break;
      }
    }
    if (this.currentIndex === from && !lapped) return null;
    if (this.finished) return { kind: 'complete', from };
    if (lapped) return { kind: 'loop', from, to: this.currentIndex, lap: this.currentLap };
    return { kind: 'advance', from, to: this.currentIndex };
  }

  noteOn(midi: number, timeMs: number, sounding: ReadonlySet<number> = new Set(), velocity = 127): FollowResult {
    const held = new Set(sounding);
    held.delete(midi);
    // #5516: judged before carries settle, so a graze can never complete a step or a lap.
    const stray = this.strayCheck(midi, timeMs, velocity);
    if (stray === 'bounce') return { kind: 'ignored' };
    if (stray) {
      return { kind: 'stray', index: this.currentIndex, played: midi, reason: stray, ...(this.graceIndex !== null ? { grace: true } : {}) };
    }
    this.settle(timeMs, held);
    if (this.finished) {
      return { kind: 'ignored' };
    }
    if (this.graceIndex !== null) return this.graceNote(midi, timeMs, held);

    // A loop over bars with nothing to play (all rests): nothing to follow.
    if (this.loopRange && this.findNextPlayable(this.loopRange.first) > this.loopRange.last) {
      return { kind: 'ignored' };
    }

    const expected = this.steps[this.currentIndex].notes;

    // After a miss, a note too long after the last one starts a new attempt.
    if (this.missed && timeMs - this.lastHitMs > CHORD_WINDOW_MS) this.restartAttempt();

    // #8892: a double trigger of the run's last key is not a wrong note.
    const run = this.steps[this.currentIndex].grace;
    if (this.satisfiedNotes.has(midi) ||
        (run && !expected.includes(midi) && run[run.length - 1].includes(midi) && timeMs - this.lastHitMs < this.grazeMs)) {
      return { kind: 'ignored' };
    }

    if (!expected.includes(midi)) {
      if (this.harmless(midi, timeMs)) return { kind: 'ignored' };
      // A miss resets the step: piecemeal credit from before it no longer counts.
      this.missed = true;
      this.restartAttempt();
      return {
        kind: 'wrong',
        index: this.currentIndex,
        played: midi,
        expected: [...expected],
        remaining: this.remainingAt(expected)
      };
    }

    this.satisfiedNotes.add(midi);
    this.prevStruck.clear();
    this.prevRinging.clear();
    this.lastHitMs = timeMs;

    if (this.satisfiedNotes.size < expected.length) {
      return { kind: 'partial', index: this.currentIndex, remaining: this.remainingAt(expected) };
    }

    return this.finishStrike(timeMs, held);
  }

  /** #8892: one key while a grace run is waited for. */
  private graceNote(midi: number, timeMs: number, held: ReadonlySet<number>): FollowResult {
    const step = this.steps[this.currentIndex];
    const groups = step.grace!;
    if (this.rollMs !== null && timeMs - this.rollMs > GRACE_ROLL_MS) this.endRoll();
    const rolling = this.rollMs !== null && timeMs - this.rollMs <= GRACE_ROLL_MS;
    const fresh = this.graceDone === 0 && this.graceGot.size === 0;
    const at = groups.findIndex((g, i) => i >= this.graceDone && g.includes(midi) && !this.graceGot.has(`${i}:${midi}`));
    if (at >= 0 && (at === this.graceDone || rolling || fresh)) {
      this.graceGot.add(`${at}:${midi}`);
      this.rollMs ??= timeMs;
    } else if (at < 0 && groups.some((g) => g.includes(midi))) {
      return { kind: 'ignored' };
    } else if (at < 0 && step.graceWith?.includes(midi)) {
      this.graceOther.add(midi);
    } else if (at < 0 && rolling && step.notes.includes(midi)) {
      this.graceRolled.add(midi);
    } else {
      if (at < 0 && this.harmless(midi, timeMs)) return { kind: 'ignored' };
      // Graces already played stay played: he practises the run from where it slipped.
      const expected = this.expected;
      const done = this.satisfied;
      return {
        kind: 'wrong', index: this.currentIndex, played: midi, expected,
        remaining: expected.filter((n) => !done.has(n)).sort((a, b) => a - b), grace: true,
      };
    }
    this.prevStruck.clear();
    this.prevRinging.clear();
    this.lastHitMs = timeMs;
    while (this.graceDone < groups.length && groups[this.graceDone].every((n) => this.graceGot.has(`${this.graceDone}:${n}`))) {
      this.graceDone++;
    }
    if (this.graceIndex !== null) {
      const done = this.satisfied;
      return { kind: 'partial', index: this.currentIndex, remaining: this.expected.filter((n) => !done.has(n)), grace: true };
    }
    // The run is done: whatever was struck with it already counts.
    this.missed = false;
    this.satisfiedNotes = new Set([...this.graceOther, ...this.graceRolled]);
    if (this.satisfiedNotes.size < step.notes.length) {
      return { kind: 'partial', index: this.currentIndex, remaining: this.remainingAt(step.notes), grace: true };
    }
    return this.finishStrike(timeMs, held);
  }

  /** #8892: too slow to be one roll: only what was played in order stands. */
  private endRoll(): void {
    for (const key of this.graceGot) {
      if (Number(key.split(':')[0]) > this.graceDone) this.graceGot.delete(key);
    }
    this.graceRolled.clear();
    if (this.graceDone === 0 && this.graceGot.size === 0) this.rollMs = null;
  }

  private resetGrace(): void {
    this.graceDone = 0;
    this.graceGot.clear();
    this.graceRolled.clear();
    this.graceOther.clear();
    this.rollMs = null;
  }

  private finishStrike(timeMs: number, held: ReadonlySet<number>): FollowResult {
    // The key that just finished this step is not carried: a repeated written note
    // (Auld Lang Syne's F4 F4) must be struck again (#9630). `held` already lacks it.
    const from = this.currentIndex;
    this.lastFinishMs = timeMs;
    const lapped = this.finishStep(timeMs, held);

    if (this.finished) {
      return { kind: 'complete', from };
    }
    if (lapped) {
      return { kind: 'loop', from, to: this.currentIndex, lap: this.currentLap };
    }
    return { kind: 'advance', from, to: this.currentIndex };
  }

  /**
   * #5516: would this strike be a stray? 'graze' = another key within grazeMs of the
   * strike that finished the last step; 'soft' = under the velocity floor; 'bounce' = the
   * same key again inside the window (a double trigger: no credit, no penalty). Call it
   * before settle(): a stray must not confirm a carry.
   */
  strayCheck(midi: number, timeMs: number, velocity = 127): 'graze' | 'soft' | 'bounce' | null {
    if (this.finished || this.satisfiedNotes.has(midi)) return null;
    const inWindow = this.grazeMs > 0 && timeMs - this.lastFinishMs < this.grazeMs;
    if (inWindow && this.prevStruck.has(midi)) return 'bounce';
    // #8892: a run starts the moment the step before it is done, so none of it is a graze.
    const run = this.graceIndex === null ? undefined : this.steps[this.currentIndex].grace;
    if (run?.some((g) => g.includes(midi))) return this.minVelocity > 0 && velocity < this.minVelocity ? 'soft' : null;
    if (!this.steps[this.currentIndex].notes.includes(midi) && this.harmless(midi, timeMs)) return null;
    if (inWindow) return 'graze';
    if (this.minVelocity > 0 && velocity < this.minVelocity) return 'soft';
    return null;
  }

  /** Not asked for here, but no mistake: carried, just struck, or still ringing. */
  private harmless(midi: number, timeMs: number): boolean {
    if (this.prevStruck.has(midi) && timeMs - this.prevStruckMs <= CHORD_WINDOW_MS) {
      this.prevStruckMs = timeMs;
      return true;
    }
    return this.prevCarried.has(midi) || this.prevRinging.has(midi) ||
      !!this.steps[this.currentIndex].ringing?.includes(midi);
  }

  seek(i: number): void {
    const start = Number.isFinite(i)
      ? Math.max(0, Math.min(this.steps.length, Math.trunc(i)))
      : 0;
    this.currentIndex = this.findNextPlayable(start);
    this.satisfiedNotes.clear();
    this.prevCarried.clear();
    this.prevStruck.clear();
    this.prevRinging.clear();
    this.pendingCarry.clear();
    this.resetGrace();
    this.missed = false;
    this.lastFinishMs = -Infinity;
    this.completions = [];
    this.beatOffset = 0;
  }

  reset(): void {
    if (this.loopRange) {
      this.setRange(this.loopRange.first, this.loopRange.last);
      return;
    }
    this.seek(0);
  }

  get paceBpm(): number | null {
    if (this.completions.length < 2) {
      return null;
    }

    const first = this.completions[0];
    const last = this.completions[this.completions.length - 1];
    const dt = last.timeMs - first.timeMs;
    const dBeat = last.beat - first.beat;

    if (dt <= 0 || dBeat <= 0) {
      return null;
    }

    return Math.round(dBeat / (dt / 60000));
  }

  private completeStep(index: number, timeMs: number): void {
    this.completions.push({ timeMs, beat: this.steps[index].beat + this.beatOffset });
    if (this.completions.length > 8) {
      this.completions.shift();
    }
  }

  /** Step past `done`; wraps inside a loop range. Returns true on a wrap. */
  private moveOn(done: number): boolean {
    this.resetGrace();
    this.satisfiedNotes.clear();
    this.pendingCarry.clear();
    this.missed = false;
    this.currentIndex = this.findNextPlayable(done + 1);
    const range = this.loopRange;
    if (!range || (!this.finished && this.currentIndex <= range.last)) {
      return false;
    }
    const first = this.findNextPlayable(range.first);
    // Pace across the wrap: count the last step as lasting one average step.
    const c = this.completions;
    const gap = c.length > 1 ? (c[c.length - 1].beat - c[0].beat) / (c.length - 1) : 1;
    this.beatOffset += this.steps[done].beat - this.steps[first].beat + (gap > 0 ? gap : 1);
    this.currentIndex = first;
    this.currentLap += 1;
    return true;
  }

  /**
   * Complete the current step and move on; returns true on a lap wrap. Notes the new
   * step shares with it that are held now may carry, checked at the next strike.
   */
  private finishStep(timeMs: number, held: ReadonlySet<number>): boolean {
    const done = this.currentIndex;
    this.completeStep(done, timeMs);
    this.prevCarried.clear();
    for (const note of this.steps[done].notes) this.prevStruck.add(note);
    this.prevStruckMs = timeMs;
    this.prevRinging = new Set(this.steps[done].ringing ?? []);
    // Never carry across a lap wrap: the note just struck would cover its own step.
    if (this.moveOn(done)) return true;
    // #8892: a chord after a grace run is struck again, not carried.
    if (!this.finished && !this.steps[this.currentIndex].grace) {
      const before = this.steps[done].notes;
      for (const note of this.steps[this.currentIndex].notes) {
        if (held.has(note) && before.includes(note)) this.pendingCarry.add(note);
      }
    }
    return false;
  }

  /** Back to only what is carried over (held keys); struck credit is dropped. */
  private restartAttempt(): void {
    this.satisfiedNotes = new Set(this.steps[this.currentIndex].notes.filter((n) => this.prevCarried.has(n)));
  }

  private remainingAt(expected: number[]): number[] {
    return expected.filter((note) => !this.satisfiedNotes.has(note)).sort((a, b) => a - b);
  }

  private findNextPlayable(start: number): number {
    let index = start;
    while (index < this.steps.length && this.steps[index].notes.length === 0) {
      index += 1;
    }
    return index;
  }
}
