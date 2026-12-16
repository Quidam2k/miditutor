import { describe, it, expect, vi } from 'vitest';
import fs from 'node:fs';
import { lastTabletNotesAt, nextQuiet, startTabletQuiet } from './tabletQuiet';

vi.mock('node:fs', () => ({ default: { readFileSync: vi.fn() } }));

const idle = { quiet: false, lastFreshMs: null };
const at = '2026-12-16T12:31:59-08:00';
const notes = { at, body: { events: [null, { kind: 'alive' }, { kind: 'notes', t: 1 }] } };

describe('lastTabletNotesAt', () => {
  it('uses the newest server time for notes regardless of line order', () => {
    const later = '2026-12-16T20:32:00Z';
    const ignored = [
      null, 42, {}, { at: later, body: { events: 'notes' } },
      { at: later, body: { events: [{ kind: 'boot' }, { kind: 'alive' }] } },
      { ...notes, at: 'invalid' }, { ...notes, at: 2027 },
    ];
    expect(lastTabletNotesAt(null)).toBeNull();
    expect(lastTabletNotesAt(ignored)).toBeNull();
    expect(lastTabletNotesAt([...ignored, notes, { ...notes, at: '2026-12-16T20:31:58Z' }]))
      .toBe(Date.parse(at));
  });
});

describe('nextQuiet', () => {
  it('reasserts each fresh poll and releases once 60 s after the last fresh poll', () => {
    const first = nextQuiet(idle, 0, 0);
    expect(first.send).toBe(true);
    const again = nextQuiet(first.state, 0, 3000);
    const quiet = { quiet: true, lastFreshMs: 3000 };
    expect(again).toEqual({ state: quiet, send: true });
    const held = nextQuiet(again.state, 0, 62_000);
    expect(held).toEqual({ state: quiet, send: null });
    const released = nextQuiet(held.state, null, 63_000);
    expect(released).toEqual({ state: idle, send: false });
    expect(nextQuiet(released.state, null, 66_000)).toEqual({ state: idle, send: null });
  });

  it('excludes notes 30 s old and clocks ahead by 5 min or more', () => {
    expect(nextQuiet(idle, 0, 30_000).send).toBeNull();
    expect(nextQuiet(idle, 299_999, 0).send).toBe(true);
    expect(nextQuiet(idle, 300_000, 0).send).toBeNull();
  });

  it('sends true every 3 s throughout 15 minutes of playing', () => {
    let result = nextQuiet(idle, 0, 0);
    for (let ms = 3000; ms <= 15 * 60_000; ms += 3000) {
      result = nextQuiet(result.state, ms, ms);
      expect(result.send).toBe(true);
    }
  });
});

describe('startTabletQuiet', () => {
  const url = 'http://solace:8000/beacon';

  function setup(missing = false, timeoutMs = 1500) {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse(at));
    const read = vi.mocked(fs.readFileSync).mockReset().mockReturnValue(url + '\n');
    if (missing) read.mockImplementation(() => { throw new Error('ENOENT'); });
    const fetchImpl = vi.fn<typeof fetch>();
    const send = vi.fn();
    const stop = startTabletQuiet(send, { fetchImpl, timeoutMs });
    return { fetchImpl, send, stop };
  }

  it('never sends on rejected requests', async ({ onTestFinished }) => {
    const { fetchImpl, send, stop } = setup();
    onTestFinished(() => { stop(); vi.useRealTimers(); });
    fetchImpl.mockRejectedValue(new Error('offline'));
    await vi.advanceTimersByTimeAsync(9000);
    expect(fetchImpl).toHaveBeenCalledTimes(3);
    expect(send).not.toHaveBeenCalled();
  });

  it('holds quiet through an outage until a successful poll confirms inactivity', async ({ onTestFinished }) => {
    const { fetchImpl, send, stop } = setup();
    onTestFinished(() => { stop(); vi.useRealTimers(); });
    fetchImpl.mockResolvedValueOnce(Response.json([notes])).mockRejectedValue(new Error('offline'));
    await vi.advanceTimersByTimeAsync(63_000);
    fetchImpl.mockResolvedValueOnce(Response.json([], { status: 503 }));
    await vi.advanceTimersByTimeAsync(3000);
    expect(send.mock.calls).toEqual([[true]]);
    fetchImpl.mockResolvedValueOnce(Response.json([]));
    await vi.advanceTimersByTimeAsync(3000);
    expect(send.mock.calls).toEqual([[true], [false]]);
  });

  it('skips overlapping ticks and aborts the next request on stop', async ({ onTestFinished }) => {
    const { fetchImpl, send, stop } = setup(false, 10_000);
    onTestFinished(() => { stop(); vi.useRealTimers(); });
    let resolve!: (response: Response) => void;
    fetchImpl.mockReturnValueOnce(new Promise<Response>(done => { resolve = done; }));
    await vi.advanceTimersByTimeAsync(6000);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(fetchImpl.mock.calls[0][0]).toBe(url + '/last?n=8');
    expect(fetchImpl.mock.calls[0][1]?.signal?.aborted).toBe(false);
    resolve(Response.json([notes]));
    fetchImpl.mockReturnValueOnce(new Promise<Response>(done => { resolve = done; }));
    await vi.advanceTimersByTimeAsync(3000);
    expect(send).toHaveBeenCalledWith(true);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    stop();
    expect(fetchImpl.mock.calls[1][1]?.signal?.aborted).toBe(true);
    resolve(Response.json([notes]));
    await vi.advanceTimersByTimeAsync(6000);
    expect(send).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  it('does nothing without a config file', async ({ onTestFinished }) => {
    const { fetchImpl, send, stop } = setup(true);
    onTestFinished(() => { stop(); vi.useRealTimers(); });
    await vi.advanceTimersByTimeAsync(9000);
    expect(fetchImpl).not.toHaveBeenCalled();
    expect(send).not.toHaveBeenCalled();
  });
});
