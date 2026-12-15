// #7132: the pieces reader moved out of main.ts so the tablet build can bake the same list.
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { listPiecesIn } from '../src/main/pieceLibrary';

const score = (title: string) =>
  `<?xml version="1.0"?><score-partwise version="4.0"><work><work-title>${title}</work-title></work>` +
  '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>' +
  '<part id="P1"><measure number="1"></measure></part></score-partwise>';

let dir: string;
beforeEach(async () => {
  dir = await fs.mkdtemp(path.join(os.tmpdir(), 'pieces-'));
});
afterEach(async () => {
  await fs.rm(dir, { recursive: true, force: true });
});

describe('listPiecesIn', () => {
  it('lists scores in name order with titles, skips a broken file and reports both', async () => {
    await fs.writeFile(path.join(dir, 'b-tune.musicxml'), score('B Tune'));
    await fs.writeFile(path.join(dir, 'a-tune.musicxml'), score('A Tune'));
    await fs.writeFile(path.join(dir, 'broken.musicxml'), 'not a score');
    await fs.writeFile(path.join(dir, 'notes.txt'), 'ignored');
    const events: Record<string, unknown>[] = [];
    const pieces = await listPiecesIn(dir, (ev) => events.push(ev));
    expect(pieces.map((p) => [p.file, p.title])).toEqual([
      ['a-tune.musicxml', 'A Tune'],
      ['b-tune.musicxml', 'B Tune'],
    ]);
    expect(events).toHaveLength(1);
    expect(events[0]).toMatchObject({ kind: 'pieces', dir, count: 2 });
    expect((events[0].skipped as string[])[0]).toMatch(/^broken\.musicxml:/);
  });

  it('carries a trust badge from trust.json', async () => {
    await fs.writeFile(path.join(dir, 'a-tune.musicxml'), score('A Tune'));
    await fs.writeFile(path.join(dir, 'trust.json'), JSON.stringify({ 'a-tune.musicxml': { status: 'checked', note: 'ok' } }));
    const [piece] = await listPiecesIn(dir);
    expect(piece.trust).toMatchObject({ status: 'checked' });
  });
});
