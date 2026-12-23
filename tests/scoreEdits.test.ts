// #8543: a tap is one file, on the disk before it counts as saved; what he sees is the built score plus his own taps.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createHash } from 'node:crypto';
import { promises as fs } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import { XmlImpl, marksOf, setMarks } from '../src/shared/fingering';
import { CopyState, Manifest, Tap, copyLine, crossedLine, TapOrder, keepTap, parseTap, tapMark, waitingLine, withOwnTaps } from '../src/shared/scoreEdits';
import { contentSha256 } from '../src/main/contentSha';
import { ScoreEdits } from '../src/main/scoreEdits';
import { UnsavedQueue } from '../src/main/scoreFiles';
import { listPiecesIn } from '../src/main/pieceLibrary';

const impl: XmlImpl = {
  parse: (xml) => new DOMParser().parseFromString(xml, 'text/xml') as unknown as Document,
  serialize: (doc) => new XMLSerializer().serializeToString(doc as unknown as Parameters<XMLSerializer['serializeToString']>[0]),
};
const note = (step: string, extra = '') => `<note><pitch><step>${step}</step><octave>4</octave></pitch><duration>1</duration><staff>1</staff>${extra}</note>`;
const score = (...notes: string[]) => `<score-partwise><part-list/><part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes>${notes.join('')}</measure></part></score-partwise>`;
const PLAIN = score(note('C'), note('E'));
const C = { measure: 1, staff: 1, onset: 0, midi: 60 };
const E = { measure: 1, staff: 1, onset: 1, midi: 64 };
const marks = (xml: string) => [...marksOf(xml, impl).values()].map((m) => `${m.at.midi} ${m.finger}${m.tie}`);
const DAY = 24 * 60 * 60_000;

let dir: string;
let edits: ScoreEdits;
beforeEach(async () => {
  dir = await fs.mkdtemp(path.join(os.tmpdir(), 'edits-'));
  await fs.writeFile(path.join(dir, 'tiny.musicxml'), PLAIN);
  edits = new ScoreEdits(() => dir, 'mac');
});
afterEach(async () => {
  vi.useRealTimers();
  await fs.rm(dir, { recursive: true, force: true });
});

const on = { master: 'm1', number: 4, notes: contentSha256(PLAIN)! };
const built = (xml: string, more: Partial<Manifest> = {}): Manifest => ({
  piece: 'tiny', score: createHash('sha256').update(xml).digest('hex'), master: 'm1', number: 4, notes: contentSha256(xml)!, got: [], waiting: [], crossed: [], ...more,
});
/** What Solace does: the manifest first, then the score. */
async function put(xml: string, more: Partial<Manifest> = {}) {
  const m = built(xml, more);
  await fs.mkdir(path.join(dir, 'master'), { recursive: true });
  await fs.writeFile(path.join(dir, 'master', `tiny.${m.score.slice(0, 16)}.json`), JSON.stringify(m));
  await fs.writeFile(path.join(dir, 'tiny.musicxml'), xml);
}
const seen = async () => (await listPiecesIn(dir, undefined, edits))[0];

describe('one tap, one file', () => {
  it('is on the disk with what was on screen, and the score file is left alone', async () => {
    await put(PLAIN);
    const before = Date.now();
    const tap = await edits.add('tiny', on, [tapMark(C, '3'), tapMark(E, 'hold')]);
    expect(tap.counter).toBeGreaterThanOrEqual(before);
    expect(tap).toMatchObject({ piece: 'tiny', master: 'm1', seen: 4, notes: on.notes });
    expect(tap.device).toMatch(/^mac-[0-9a-f]{8}$/);
    const [file] = (await fs.readdir(path.join(dir, 'edits'))).filter((n) => n !== 'device.json');
    expect(parseTap(await fs.readFile(path.join(dir, 'edits', file), 'utf8'))).toEqual(tap);
    expect(await fs.readFile(path.join(dir, 'tiny.musicxml'), 'utf8')).toBe(PLAIN);
    expect(marks((await seen()).musicxml)).toEqual(['60 3', '64 hold']);
  });

  it('counts on, after a restart too, and many at once each get their own number', async () => {
    const first = await Promise.all([1, 2, 3].map(() => edits.add('tiny', on, [tapMark(C, '3')])));
    const again = new ScoreEdits(() => dir, 'mac');
    const last = await again.add('tiny', on, [tapMark(C, null)]);
    const { taps } = await again.taps();
    expect(new Set(taps.map((t) => t.counter)).size).toBe(4);
    expect(new Set(taps.map((t) => t.device)).size).toBe(1);
    expect(last.counter).toBeGreaterThan(Math.max(...first.map((t) => t.counter)));
  });

  it('counts on from the highest when the clock was set back, and from the clock when old taps are gone', async () => {
    const clock = vi.spyOn(Date, 'now');
    try {
      clock.mockReturnValue(2_000_000_000_000);
      const ahead = await edits.add('tiny', on, [tapMark(C, '1')]);
      clock.mockReturnValue(1_900_000_000_000);
      const second = await edits.add('tiny', on, [tapMark(C, '2')]);
      expect(second.counter).toBe(ahead.counter + 1);
      // The folder came back from a backup taken before those two.
      for (const f of await fs.readdir(path.join(dir, 'edits'))) if (f !== 'device.json') await fs.rm(path.join(dir, 'edits', f));
      clock.mockReturnValue(2_000_000_100_000);
      const later = await new ScoreEdits(() => dir, 'mac').add('tiny', on, [tapMark(C, '3')]);
      expect(later.device).toBe(ahead.device);
      expect(later.counter).toBeGreaterThan(second.counter);
    } finally {
      clock.mockRestore();
    }
  });

  it('says no when it could not be written, and leaves nothing half done', async () => {
    await fs.writeFile(path.join(dir, 'edits'), 'a file where the folder should be');
    await expect(edits.add('tiny', on, [tapMark(C, '3')])).rejects.toThrow();
    await expect(edits.add('../x', on, [tapMark(C, '3')])).rejects.toThrow('bad piece name');
  });

  it('a tap that is only written at the second try stays older than what he set since', async () => {
    await put(PLAIN);
    vi.useFakeTimers({ toFake: ['setTimeout', 'Date'] });
    const real = fs.rename;
    let busy = true;
    const spy = vi.spyOn(fs, 'rename').mockImplementation((from, to) => (busy ? Promise.reject(new Error('busy')) : real(from, to)));
    const said: string[] = [];
    const tap = (digit: '3' | '4' | '5') => new Promise<void>((settled) =>
      keepTap((as) => edits.add('tiny', on, [tapMark(C, digit)], as).then(() => undefined),
        () => { said.push(`${digit} saved`); settled(); }, (why) => { said.push(`${digit} ${why}`); settled(); }));
    try {
      const began = Date.now();
      await Promise.all([tap('3'), tap('5')]); // not even the device's own name could be written
      vi.setSystemTime(began + 2000);
      busy = false;
      await tap('4');
      expect(marks((await seen()).musicxml)).toEqual(['60 4']);
      vi.advanceTimersByTime(5000);
      await vi.waitFor(() => expect(said).toHaveLength(5), { timeout: 5000 });
      expect(said).toEqual(['3 busy', '5 busy', '4 saved', '3 saved', '5 saved']);
      const { taps } = await edits.taps();
      expect(taps.sort((a, b) => a.counter - b.counter).map((t) => [t.marks[0].value, t.made - began])).toEqual([['3', 0], ['5', 0], ['4', 2000]]);
      expect(new Set(taps.map((t) => t.counter)).size).toBe(3);
      expect(marks((await seen()).musicxml)).toEqual(['60 4']);
    } finally {
      spy.mockRestore();
    }
  });

  it('never gives a number out twice, though an older tap is still waiting and the clock stands still', () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    const order = new TapOrder();
    order.came('waits');
    order.came('b');
    const b = order.counter('b', 0);
    order.kept('b');
    order.came('c');
    const c = order.counter('c', b);
    expect(order.counter('waits', c)).toBeLessThan(b);
    expect(c).toBeGreaterThan(b);
  });

  it('a tap that was written but could not be read back is not written twice', async () => {
    const as = { id: '0a1b2c3d-0000-4000-8000-000000000000', made: 1000 };
    const real = fs.readFile;
    const spy = vi.spyOn(fs, 'readFile').mockImplementation(((file: string, ...rest: []) =>
      String(file).includes(as.id) ? Promise.reject(new Error('busy')) : real(file, ...rest)) as typeof fs.readFile);
    await expect(edits.add('tiny', on, [tapMark(C, '3')], as)).rejects.toThrow('busy');
    spy.mockRestore();
    await edits.add('tiny', on, [tapMark(C, '4')]);
    const again = await edits.add('tiny', on, [tapMark(C, '3')], as);
    const { taps } = await edits.taps();
    expect(taps.map((t) => t.marks[0].value)).toEqual(['3', '4']);
    expect(again.made).toBe(1000);
  });

  it('a torn file hides no other tap', async () => {
    await put(PLAIN);
    await edits.add('tiny', on, [tapMark(C, '3')]);
    expect((await seen()).edits!.foreign).toBeUndefined();
    await fs.writeFile(path.join(dir, 'edits', '00000002-torn.json'), '{"id":"x","mar');
    expect(marks((await seen()).musicxml)).toEqual(['60 3']);
    expect(await edits.state()).toMatchObject({ unsent: 2, readBack: false });
  });
});

describe('what he sees', () => {
  it('his tap stays when the score comes back with it, without it, or before the list has it', async () => {
    await put(PLAIN);
    const tap = await edits.add('tiny', on, [tapMark(C, '3')]);
    const got = tap.marks.map((m) => m.id);
    const withIt = setMarks(PLAIN, [{ target: C, mark: '3' }], impl).xml;
    await put(withIt, { got, number: 5 });
    expect((await seen()).musicxml).toBe(withIt);
    // A newer edit from the tablet replaced his: the list has his tap, so it is not laid on again.
    await put(setMarks(PLAIN, [{ target: C, mark: '2' }], impl).xml, { got, number: 6 });
    expect(marks((await seen()).musicxml)).toEqual(['60 2']);
    expect((await seen()).edits).toMatchObject({ number: 6, master: 'm1', notes: on.notes });
  });

  it('a tap written only after the list took a newer one is not laid over that', async () => {
    await put(PLAIN);
    const late = [tapMark({ ...C, onset: C.onset + 1e-9 }, '3'), tapMark(E, '1')]; // the same beat, worked out another way
    const as = { id: '0a1b2c3d-0000-4000-8000-000000000000', made: Date.now() };
    const spy = vi.spyOn(fs, 'rename').mockRejectedValueOnce(new Error('busy'));
    await expect(edits.add('tiny', on, late, as)).rejects.toThrow('busy');
    spy.mockRestore();
    const taken = [await edits.add('tiny', on, [tapMark(C, '4')]), await edits.add('tiny', on, [tapMark(C, null)])];
    await put(PLAIN, { got: taken.flatMap((t) => t.marks.map((m) => m.id)), number: 6 }); // he took it away in the end
    await edits.add('tiny', on, late, as);
    expect(marks((await seen()).musicxml)).toEqual(['64 1']); // only what nothing newer replaced
    await edits.add('tiny', on, [tapMark(C, '5')]);
    expect(marks((await seen()).musicxml)).toEqual(['60 5', '64 1']);
  });

  it('an old score swapped back in still shows a tap that a later one has', async () => {
    const tap = await edits.add('tiny', on, [tapMark(C, '3')]);
    await put(setMarks(PLAIN, [{ target: C, mark: '3' }], impl).xml, { got: tap.marks.map((m) => m.id), number: 5 });
    await put(PLAIN);
    expect(marks((await seen()).musicxml)).toEqual(['60 3']);
  });

  it('on a score the list did not build his tap stays on screen, whatever the list has', async () => {
    const tap = await edits.add('tiny', on, [tapMark(C, '4')]);
    await put(setMarks(PLAIN, [{ target: C, mark: '4' }], impl).xml, { got: tap.marks.map((m) => m.id), number: 5 });
    await fs.writeFile(path.join(dir, 'tiny.musicxml'), `${PLAIN}\n`); // put there by hand
    const piece = await seen();
    expect(marks(piece.musicxml)).toEqual(['60 4']);
    expect(piece.edits).toMatchObject({ master: '', number: 0, waiting: [], foreign: true }); // and a line says so
    expect(await edits.state()).toMatchObject({ unsent: 0 }); // the list has it all the same
  });

  it('a score that is being swapped as the app looks stays on the list', async () => {
    await put(PLAIN);
    const real = fs.readFile;
    let refused = 0;
    const spy = vi.spyOn(fs, 'readFile').mockImplementation(((file: string, ...rest: []) =>
      String(file).endsWith('tiny.musicxml') && refused++ % 3 < 2
        ? Promise.reject(Object.assign(new Error('operation not permitted'), { code: 'EPERM' }))
        : real(file, ...rest)) as typeof fs.readFile);
    try {
      expect((await seen()).musicxml).toBe(PLAIN);
      expect(refused).toBeGreaterThan(3);
    } finally {
      spy.mockRestore();
    }
  });

  it('a mark he took away stays away until the score lacks it too', async () => {
    const fingered = setMarks(PLAIN, [{ target: C, mark: '3' }, { target: E, mark: 'hold' }], impl).xml;
    await put(fingered);
    await edits.add('tiny', on, [tapMark(C, null)]);
    await edits.add('tiny', on, [tapMark(E, 'unhold')]);
    expect(marks((await seen()).musicxml)).toEqual([]);
  });

  it('a tap made on other notes is kept and named, never guessed', async () => {
    await edits.add('tiny', on, [tapMark(E, '3')]);
    await put(score(note('C'), note('C'), note('E')), { number: 7 });
    const piece = await seen();
    expect(marks(piece.musicxml)).toEqual([]);
    expect(waitingLine(piece.edits!.waiting)).toBe("Kept, but not in the score yet, because the notes were corrected: the 3 on the E in bar 1. We'll put it in.");
  });

  it('two voices on one note: not laid on', () => {
    const shared = score(note('C'), '<backup><duration>1</duration></backup>', note('C'), note('E'));
    const tap: Tap = { id: 't', piece: 'tiny', device: 'mac-1', counter: 1, made: 1, master: '', seen: 0, notes: 'n', marks: [{ ...tapMark(C, '3'), id: 't/0' }, { ...tapMark(E, '2'), id: 't/1' }] };
    const { xml, edits: info } = withOwnTaps(shared, 'n', null, [tap], impl);
    expect(marks(xml)).toEqual(['64 2']);
    expect(info.waiting.map((w) => w.id)).toEqual(['t/0']);
  });

  it('without the list, nothing changes: no edits, the file as it is', async () => {
    await edits.add('tiny', on, [tapMark(C, '3')]);
    expect(edits.on()).toBe(false);
    expect(await seen()).toEqual({ file: 'tiny.musicxml', title: 'tiny', musicxml: PLAIN });
  });
});

describe('what he is told', () => {
  const now = new Date(2026, 11, 24, 12).getTime(); // a Thursday
  const at = (s: Partial<CopyState>): CopyState => ({ device: 'mac', unsent: 0, oldest: null, contact: now, readBack: true, ...s });
  it.each([
    ['', {}],
    ['', { unsent: 1, oldest: now - 5_000 }],
    ['3 changes saved on this Mac, not copied to Solace yet.', { unsent: 3, oldest: now - 2 * 60_000 }],
    ['1 change saved on this tablet, not copied to Solace yet.', { device: 'tablet', unsent: 1, oldest: now - 2 * 60_000 }],
    ['Nothing has been copied since Tuesday.', { contact: now - 2 * DAY }],
    ['2 changes saved on this Mac, not copied to Solace yet. Nothing has been copied since Tuesday. Your changes are safe here.', { unsent: 2, oldest: now - DAY, contact: now - 2 * DAY }],
    ['Nothing has been copied since December 4.', { contact: now - 20 * DAY }],
    ["1 change saved on this Mac, not copied to Solace yet. Nothing has been copied since Tuesday. One of the changes saved on this Mac can't be read back: this needs us.",
      { unsent: 1, oldest: now - DAY, contact: now - 2 * DAY, readBack: false }],
    ["The changes you made on this tablet can't be read just now, so some may not show. Trying again.", { device: 'tablet', readBack: false }],
  ] as [string, Partial<CopyState>][])('%s', (line, s) => expect(copyLine(at(s), now)).toBe(line));

  it('about two edits that crossed', () => {
    const c = { ...C, measure: 12, kind: 'finger' as const, kept: { value: '3', device: 'mac-1' }, other: { value: '2', device: 'tablet-9' } };
    expect(crossedLine(c)).toBe('Bar 12: kept the 3 you put in on the Mac, not the 2 from the tablet.');
    expect(crossedLine({ ...c, kind: 'tie', kept: { value: '', device: 'pc-1' }, other: { value: 'hold', device: 'mac-1' } }))
      .toBe('Bar 12: kept no tie you put in on the PC, not the tie from the Mac.');
  });
});

describe('keeping and clearing', () => {
  it('60 days after the list has a tap it goes; one it lacks, and the newest, never do', async () => {
    await put(PLAIN);
    const old = Date.now() - 61 * DAY;
    const [a, b] = [await edits.add('tiny', on, [tapMark(C, '1')], { made: old }), await edits.add('tiny', on, [tapMark(C, '2')], { made: old })];
    const c = await edits.add('tiny', on, [tapMark(C, '3')], { made: old });
    await put(PLAIN, { got: [...a.marks, ...c.marks].map((m) => m.id) });
    expect(await edits.purge()).toBe(1);
    expect((await edits.taps()).taps.map((t) => t.id)).toEqual([b.id, c.id]);
  });

  it('an old edit left waiting never undoes a newer tap, and taking it in twice is taking it in once', async () => {
    const minuteAgo = Date.now() - 60_000;
    const left = JSON.stringify([
      { ...C, stem: 'tiny', digit: '2', at: minuteAgo }, { ...C, stem: 'tiny', digit: '1', at: minuteAgo }, { ...E, stem: 'tiny', digit: '5', at: minuteAgo },
      { ...E, stem: 'tiny', digit: '3', at: minuteAgo },
    ]);
    const queue = new UnsavedQueue(path.join(dir, 'unsaved-edits.json'), () => dir);
    await put(PLAIN);
    await edits.add('tiny', on, [tapMark(C, '4')]);
    for (let i = 0; i < 2; i++) { // the second time as after a stop before the queue was cleared
      await fs.writeFile(path.join(dir, 'unsaved-edits.json'), left);
      const app = new ScoreEdits(() => dir, 'mac');
      await app.adopt(queue, await queue.stems());
      const { taps } = await app.taps();
      expect(taps).toHaveLength(5);
      expect(taps.map((t) => t.counter).sort((a, b) => a - b).slice(0, 4)).toEqual([0, 1, 2, 3].map((n) => minuteAgo + n));
      expect(marks((await seen()).musicxml)).toEqual(['60 4', '64 3']);
    }
  });

  it('takes over what the old way left behind whenever that comes, and after a failed try', async () => {
    const queue = new UnsavedQueue(path.join(dir, 'unsaved-edits.json'), () => dir);
    await put(PLAIN);
    await queue.add('tiny', [{ ...C, digit: '4' }]);
    const spy = vi.spyOn(fs, 'rename').mockRejectedValueOnce(new Error('busy'));
    await expect(edits.upkeep(queue)).rejects.toThrow('busy');
    spy.mockRestore();
    expect(await queue.stems()).toEqual(['tiny']);
    await edits.upkeep(queue);
    await new Promise((r) => setTimeout(r, 5));
    await queue.add('tiny', [{ ...E, digit: '2' }]); // a score that was on screen since before the list
    await edits.upkeep(queue);
    expect(marks((await seen()).musicxml)).toEqual(['60 4', '64 2']);
    expect(await queue.stems()).toEqual([]);
  });

  it("leaves a mix's edits where they are: the list knows no mixes", async () => {
    const queue = new UnsavedQueue(path.join(dir, 'unsaved-edits.json'), () => dir);
    await put(PLAIN);
    for (const stem of ['tiny', 'waltz-my-mix', 'odd']) await queue.add(stem, [{ ...C, digit: '4' }]);
    await fs.writeFile(path.join(dir, 'mixes.json'), '{"torn');
    await edits.upkeep(queue);
    expect(await queue.stems()).toEqual(['tiny', 'waltz-my-mix', 'odd']); // can't tell now
    await fs.writeFile(path.join(dir, 'mixes.json'), JSON.stringify({ o: { file: 'odd.musicxml' } }));
    await edits.upkeep(queue);
    expect(await queue.stems()).toEqual(['waltz-my-mix', 'odd']);
    await fs.rm(path.join(dir, 'mixes.json'));
    await edits.upkeep(queue);
    expect(await queue.stems()).toEqual(['waltz-my-mix']);
    expect((await edits.taps()).taps.map((t) => t.piece).sort()).toEqual(['odd', 'tiny']);
  });

  it('an edit that comes while the waiting ones are taken over is not thrown away with them', async () => {
    const queue = new UnsavedQueue(path.join(dir, 'unsaved-edits.json'), () => dir);
    await put(PLAIN);
    await queue.add('tiny', [{ ...C, digit: '4' }]);
    await new Promise((r) => setTimeout(r, 5));
    const real = edits.add.bind(edits);
    vi.spyOn(edits, 'add').mockImplementationOnce(async (...tap) => {
      await queue.add('tiny', [{ ...E, digit: '2' }]);
      return real(...tap);
    });
    await edits.upkeep(queue);
    expect(await queue.stems()).toEqual(['tiny']);
    await edits.upkeep(queue);
    expect(marks((await seen()).musicxml)).toEqual(['60 4', '64 2']);
  });

  it('edits the old way of saving left behind become taps, stale ones too', async () => {
    const queue = new UnsavedQueue(path.join(dir, 'unsaved-edits.json'), () => dir);
    await queue.add('tiny', [{ ...C, digit: '4' }]);
    await fs.writeFile(path.join(dir, 'unsaved-edits.json'), JSON.stringify([
      ...JSON.parse(await fs.readFile(path.join(dir, 'unsaved-edits.json'), 'utf8')), { ...E, stem: 'tiny', digit: 'unhold', at: 5, mtimeMs: 1 },
    ]));
    await put(PLAIN);
    await fs.utimes(path.join(dir, 'tiny.musicxml'), new Date(), new Date());
    await edits.adopt(queue, await queue.stems());
    const { taps } = await edits.taps();
    expect(taps.map((t) => t.marks[0].value).sort()).toEqual(['', '4']);
    expect(taps.find((t) => t.made === 5)!.notes).toBe('');
    expect(await queue.stems()).toEqual([]);
  });
});
