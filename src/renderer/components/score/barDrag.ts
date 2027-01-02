/**
 * #9069: dragging the green bar. Where each step sits on screen, and which one the pointer is nearest.
 */

/** How far either side of the bar a press still grabs it (px): a thin bar is hard to hit at the piano. */
export const DRAG_REACH_PX = 14;
/** How far a press must move before it is a drag and not a tap on the note under it (px). */
export const DRAG_START_PX = 5;

/** A step on screen: its first head's x, and the top and bottom of its line of music (client px). */
export interface StepSpot {
  x: number;
  top: number;
  bottom: number;
}

/**
 * The step nearest the pointer: on the line of music the pointer is on (else the nearest line),
 * then the nearest by x. null when no step is drawn.
 */
export function nearestSpot(spots: readonly (StepSpot | null)[], x: number, y: number): number | null {
  let best: number | null = null;
  let bestCost = Infinity;
  spots.forEach((s, i) => {
    if (!s) return;
    const off = y < s.top ? s.top - y : y > s.bottom ? y - s.bottom : 0;
    const cost = Math.abs(s.x - x) + (off > 0 ? 1e6 + off * 1e3 : 0);
    if (cost < bestCost) {
      bestCost = cost;
      best = i;
    }
  });
  return best;
}

/** Whether a point is within reach of the bar's box. */
export function withinReach(bar: { left: number; right: number; top: number; bottom: number } | undefined, x: number, y: number): boolean {
  if (!bar || bar.bottom - bar.top <= 0) return false;
  return x >= bar.left - DRAG_REACH_PX && x <= bar.right + DRAG_REACH_PX && y >= bar.top && y <= bar.bottom;
}
