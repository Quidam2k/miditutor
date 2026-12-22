import { beforeEach, describe, expect, it } from 'vitest';
import { mergeOutbox, reviewBridge, type Baked } from '../src/renderer/webBridge';
import type { Layout } from '../src/shared/review';

// #8260: scan review on the tablet keeps his actions in a localStorage outbox, in Pinocchio's
// outbox line format, and folds them back in so they survive a reload.

const store = new Map<string, string>();
(globalThis as unknown as { localStorage: Storage }).localStorage = {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => void store.set(k, v),
  removeItem: (k: string) => void store.delete(k),
  clear: () => store.clear(),
  key: () => null,
  length: 0,
};

const SHA = 'a'.repeat(64);
const layout = (scoreSha: string): Layout => ({
  version: 1, slug: 'tune', score: 'tune.musicxml', score_sha256: scoreSha, crop_scale: 1,
  xml: { measures: 4, breaks: [], staves_per_system: 1 }, scan: { bars: 4, systems: 1 }, match: 'exact',
  systems: [{ index: 0, page: 'p1', y0: 0, y1: 10, spacing: 1, staves: [[0, 1, 2, 3, 4]], x_left: 0, x_right: 100,
    barlines: [0, 25, 50, 75, 100], bars: 4, measures: [1, 4], numbers: null, crop: 'review-pages/tune/s01.jpg' }],
});
const baked = (scoreSha = SHA, events: unknown[] = []): Baked => ({
  pieces: [{ file: 'tune.musicxml', title: 'Tune', musicxml: '<score-partwise/>' }],
  review: { tune: { sha: SHA, layout: layout(scoreSha), events: events as never, trust: { status: 'issues' } } },
});
const outbox = () => JSON.parse(store.get('miditutor.web.reviewOutbox') ?? '[]');

describe('tablet review bridge', () => {
  beforeEach(() => store.clear());

  it('is off when nothing scanned was baked', async () => {
    expect(await reviewBridge({}).reviewInfo()).toBeNull();
    expect(await reviewBridge(baked()).reviewInfo()).not.toBeNull();
  });

  it('keeps a flag in the outbox in Pinocchio line format, and a reload still shows it', async () => {
    const piece = await reviewBridge(baked()).reviewAppend('tune', { kind: 'mark', system: 0, measure: 2, staff: null, note: 'sharp missing' });
    expect(piece.state.marks).toHaveLength(1);
    const [line] = outbox();
    expect(line).toMatchObject({ slug: 'tune', kind: 'mark', measure: 2, note: 'sharp missing', origin: 'pinocchio' });
    expect(line.id).toMatch(/^[A-Za-z0-9-]{1,64}$/);
    expect(typeof line.ts).toBe('number');
    // "Reload": a fresh bridge reads the same storage.
    const again = await reviewBridge(baked()).reviewPiece('tune');
    expect(again.state.marks.map((m) => m.note)).toEqual(['sharp missing']);
    const [summary] = await reviewBridge(baked()).reviewList();
    expect(summary).toMatchObject({ slug: 'tune', openMarks: 1, trust: { status: 'issues' } });
    expect(again.checks[line.id].state).toBe('waiting');
  });

  it('lists a piece baked with no scan, marked "no scan", opens it with no layout, and takes no flags (#8266)', async () => {
    const b = reviewBridge({
      pieces: [
        { file: 'tune.musicxml', title: 'Tune', musicxml: '<score-partwise/>' },
        { file: 'saint-louis-blues.musicxml', title: 'The Saint Louis Blues', musicxml: '<score-partwise/>' },
      ],
      review: baked().review,
    });
    const list = await b.reviewList();
    expect(list.map((p) => p.slug)).toEqual(['tune', 'saint-louis-blues']);
    expect(list[0]).toMatchObject({ scan: true, systems: 1 });
    expect(list[1]).toMatchObject({ title: 'The Saint Louis Blues', scan: false, match: null, systems: 0, trust: null });
    expect((await b.reviewPiece('saint-louis-blues')).layout).toBeNull();
    await expect(b.reviewAppend('saint-louis-blues', { kind: 'mark', system: 0, measure: 1, staff: null, note: '' })).rejects.toThrow(/no scan/);
    expect(outbox()).toHaveLength(0);
  });

  it('knows the homework pieces and when each was added (#8269)', async () => {
    const [tune] = await reviewBridge({
      ...baked(), homework: { items: [{ kind: 'piece', file: 'tune.musicxml' }] }, added: { 'tune.musicxml': '2026-12-17' },
    }).reviewList();
    expect(tune).toMatchObject({ homework: true, added: Date.UTC(2026, 11, 17) });
    expect((await reviewBridge(baked()).reviewList())[0]).toMatchObject({ homework: false, added: null });
  });

  it('counts an event once when it was sent home and baked back', async () => {
    await reviewBridge(baked()).reviewAppend('tune', { kind: 'mark', system: 0, measure: 1, staff: null, note: '' });
    const [line] = outbox();
    const { slug: _s, ...event } = line;
    const piece = await reviewBridge(baked(SHA, [event])).reviewPiece('tune');
    expect(piece.events).toHaveLength(1);
  });

  it('follows the desk rules: Submit needs the scan lined up with this score', async () => {
    await expect(reviewBridge(baked('b'.repeat(64))).reviewAppend('tune', { kind: 'review_done' })).rejects.toThrow(/lined up/);
    expect(outbox()).toHaveLength(0);
    const done = await reviewBridge(baked()).reviewAppend('tune', { kind: 'review_done' });
    expect(outbox()[0].sha).toBe(SHA);
    expect(done.state.doneAt).not.toBeNull();
  });

  it('refuses what only Solace can do, saying so', async () => {
    const b = reviewBridge(baked());
    await expect(b.reviewAccept()).rejects.toThrow(/Needs home/);
    await expect(b.reviewRecheck()).rejects.toThrow(/Needs home/);
    await expect(b.reviewAppend('tune', { kind: 'accept' })).rejects.toThrow(/not an event/);
  });
});

describe('outbox kept twice (#8260: a Chrome force-close lost localStorage writes on the Fire)', () => {
  it('merges the two copies by id, oldest first, and a line sent in either stays sent', () => {
    const line = (id: string, ts: number, sent?: boolean) => ({ id, ts, kind: 'mark', slug: 'tune', origin: 'pinocchio', ...(sent ? { sent } : {}) }) as never;
    const merged = mergeOutbox([line('b', 2, true), line('c', 3)], [line('a', 1), line('b', 2)]);
    expect(merged.map((l: { id: string }) => l.id)).toEqual(['a', 'b', 'c']);
    expect(merged.map((l: { sent?: boolean }) => !!l.sent)).toEqual([false, true, false]);
  });
});
