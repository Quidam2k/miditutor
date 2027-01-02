import { describe, it, expect } from 'vitest';
import { nearestSpot, withinReach, DRAG_REACH_PX } from '../src/renderer/components/score/barDrag';

// Two lines of music: steps 0-2 on the first (y 100-250), 3-4 on the second (y 300-450).
const spots = [
  { x: 100, top: 100, bottom: 250 },
  { x: 200, top: 100, bottom: 250 },
  null, // a step with nothing drawn
  { x: 110, top: 300, bottom: 450 },
  { x: 220, top: 300, bottom: 450 },
];

describe('dragging the green bar (#9069)', () => {
  it('takes the nearest step on the line the pointer is on', () => {
    expect(nearestSpot(spots, 160, 200)).toBe(1);
    expect(nearestSpot(spots, 140, 200)).toBe(0);
    expect(nearestSpot(spots, 205, 400)).toBe(4);
  });
  it('never jumps to another line for a closer x', () => {
    expect(nearestSpot(spots, 112, 240)).toBe(0);
    expect(nearestSpot(spots, 200, 310)).toBe(4);
  });
  it('between lines, the nearer line wins', () => {
    expect(nearestSpot(spots, 100, 260)).toBe(0);
    expect(nearestSpot(spots, 100, 295)).toBe(3);
  });
  it('skips undrawn steps, and has nothing for an empty score', () => {
    expect(nearestSpot([null, null], 0, 0)).toBeNull();
    expect(nearestSpot([], 0, 0)).toBeNull();
  });
  it('grabs the bar a little either side of it, never off its height', () => {
    const bar = { left: 100, right: 103, top: 50, bottom: 200 };
    expect(withinReach(bar, 101, 60)).toBe(true);
    expect(withinReach(bar, 100 - DRAG_REACH_PX, 60)).toBe(true);
    expect(withinReach(bar, 103 + DRAG_REACH_PX + 1, 60)).toBe(false);
    expect(withinReach(bar, 101, 201)).toBe(false);
    expect(withinReach({ left: 0, right: 0, top: 0, bottom: 0 }, 0, 0)).toBe(false);
    expect(withinReach(undefined, 0, 0)).toBe(false);
  });
});
