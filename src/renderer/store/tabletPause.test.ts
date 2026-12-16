// #8214: the tablet pause rules in useMidiStore.
import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest';
import { useMidiStore } from './useMidiStore';
import { PAUSE_MAX_MS } from '../engine/Pause';

const s = () => useMidiStore.getState();
const strike = (note = 60) => s().ingestNote({ kind: 'noteon', note, velocity: 60, channel: 1, source: 'hardware', timestamp: Date.now() } as never);

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(1_800_000_000_000);
  useMidiStore.setState({ pausedAt: null, pauseBy: null, tabletDeclined: false });
});
afterEach(() => vi.useRealTimers());

describe('tablet pause', () => {
  it('pauses while the tablet plays and lets go when it is quiet', () => {
    s().setTabletQuiet(true);
    expect(s().pauseBy).toBe('tablet');
    expect(s().pausedAt).not.toBeNull();
    s().setTabletQuiet(false);
    expect(s().pausedAt).toBeNull();
  });

  it('holds through a 15-minute tablet session (the 10-minute cap never lets go)', () => {
    s().setTabletQuiet(true);
    for (let t = 3000; t <= 15 * 60_000; t += 3000) {
      vi.advanceTimersByTime(3000);
      s().setTabletQuiet(true);
      expect(Date.now() - (s().pausedAt as number)).toBeLessThan(PAUSE_MAX_MS);
    }
    expect(s().pauseBy).toBe('tablet');
  });

  it('never overrides or ends his own Pause', () => {
    s().setPaused(true, true);
    const at = s().pausedAt;
    s().setTabletQuiet(true);
    expect(s()).toMatchObject({ pausedAt: at, pauseBy: 'you' });
    s().setTabletQuiet(false);
    expect(s()).toMatchObject({ pausedAt: at, pauseBy: 'you' });
  });

  it('his Resume during a tablet pause sticks until the tablet goes quiet', () => {
    s().setTabletQuiet(true);
    s().setPaused(false, true);
    s().setTabletQuiet(true);
    expect(s().pausedAt).toBeNull();
    s().setTabletQuiet(false);
    s().setTabletQuiet(true);
    expect(s().pauseBy).toBe('tablet');
  });

  it('a screen change unpauses but the next poll pauses again', () => {
    s().setTabletQuiet(true);
    s().setPaused(false);
    expect(s().pausedAt).toBeNull();
    s().setTabletQuiet(true);
    expect(s().pauseBy).toBe('tablet');
  });

  it('notes during a tablet pause are logged, not judged', () => {
    s().setTabletQuiet(true);
    const before = s().lastNoteOn;
    strike(61);
    expect(s().lastNoteOn).toBe(before);
    expect(s().pausedAt).not.toBeNull();
  });
});
