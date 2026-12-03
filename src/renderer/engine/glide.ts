// #7229 (Todd msg 70870): the green column glides across held beats at his own pace instead of
// jumping straight to the next onset. Timing only; ScoreView moves the cursor.

/** No glide for a gap of a beat or less: the next note comes soon enough for a jump. */
export const GLIDE_MIN_BEATS = 1;
/** A very long hold (a fermata, a tied whole-note chain) glides no slower than this. */
export const GLIDE_MAX_MS = 8000;

/**
 * How long the column takes to cross from the step he just struck to the next one: the gap in
 * beats at his recent pace, so it reaches the next note as it falls due. null = jump as before
 * (a short gap, or no pace yet).
 */
export function glideMs(gapBeats: number, paceBpm: number | null): number | null {
  if (!paceBpm || !Number.isFinite(paceBpm) || paceBpm <= 0) return null;
  if (!Number.isFinite(gapBeats) || gapBeats <= GLIDE_MIN_BEATS + 1e-6) return null;
  return Math.min(GLIDE_MAX_MS, (gapBeats * 60000) / paceBpm);
}

/** How far along the glide is (0..1) at `elapsedMs`. */
export function glideProgress(elapsedMs: number, totalMs: number): number {
  if (totalMs <= 0) return 1;
  return Math.min(1, Math.max(0, elapsedMs / totalMs));
}

/** The glide ends early once none of the keys he struck at the held step are down any more. */
export function letGo(struck: readonly number[], held: ReadonlySet<number>): boolean {
  return struck.length > 0 && struck.every((n) => !held.has(n));
}
