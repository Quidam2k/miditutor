// #8543: on the tablet a tap is on the disk before it counts as saved, is brought to Solace when that is reached,
// and stays laid on the score until a score that has it comes back.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHash, createHmac } from 'node:crypto';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import { XmlImpl, marksOf, setMarks } from '../src/shared/fingering';
import { Manifest, Tap, copyLine, tapMark } from '../src/shared/scoreEdits';
import { Store, WebEdits, WebPiece } from '../src/renderer/webEdits';

const impl: XmlImpl = {
  parse: (xml) => new DOMParser().parseFromString(xml, 'text/xml') as unknown as Document,
  serialize: (doc) => new XMLSerializer().serializeToString(doc as unknown as Parameters<XMLSerializer['serializeToString']>[0]),
};
const note = (step: string) => `<note><pitch><step>${step}</step><octave>4</octave></pitch><duration>1</duration><staff>1</staff></note>`;
const PLAIN = `<score-partwise><part-list/><part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes>${note('C')}${note('E')}</measure></part></score-partwise>`;
const C = { measure: 1, staff: 1, onset: 0, midi: 60 };
const E = { measure: 1, staff: 1, onset: 1, midi: 64 };
const marks = (xml: string) => [...marksOf(xml, impl).values()].map((m) => `${m.at.midi} ${m.finger}${m.tie}`);
const withMark = (at: typeof C, digit: '1' | '2' | '3') => setMarks(PLAIN, [{ target: at, mark: digit }], impl).xml;
const KEY = 'k'.repeat(43);
const sign = (...parts: string[]) => createHmac('sha256', KEY).update(parts.join('\n')).digest('hex');
const built = (xml: string, number = 4, more: Partial<Manifest> = {}) => {
  const manifest: Manifest = { piece: 'tiny', score: createHash('sha256').update(xml).digest('hex'), master: 'm1', number, notes: 'n1', got: [], waiting: [], crossed: [], ...more };
  return { tag: `${number}-${manifest.got.length}`, manifest };
};
const on = { master: 'm1', number: 4, notes: 'n1' };

/** The disk under the page: outlives a reload, and can refuse. */
function disk() {
  const kept = new Map<string, unknown>();
  const store: Store = {
    get: async (key) => structuredClone(kept.get(key)),
    all: async (prefix) => [...kept].filter(([k]) => k.startsWith(prefix)).map(([, v]) => structuredClone(v)),
    put: async (key, value) => void kept.set(key, structuredClone(value)),
  };
  return { kept, store };
}

function open(store: Store, more: { pieces?: WebPiece[]; paused?: () => boolean } = {}) {
  const onChange = vi.fn();
  const pieces = more.pieces ?? [{ file: 'tiny.musicxml', title: 'Tiny', musicxml: PLAIN, built: built(PLAIN) }];
  return { onChange, edits: new WebEdits({ pieces, url: 'http://solace/tablet/sync', key: KEY, store, paused: more.paused ?? (() => true), onChange, impl }) };
}

/** Solace: checks the signature, says what it is told to say, and remembers what was brought. */
let turn = 1000;
function solace(reply: (asked: { taps: Tap[]; have: Record<string, string> }) => object, forge = false) {
  const asked: { taps: Tap[]; have: Record<string, string>; now: number; at?: number }[] = [];
  vi.stubGlobal('fetch', async (_url: string, init: { body: string }) => {
    const [signed, body] = [init.body.slice(0, 64), init.body.slice(65)];
    expect(signed).toBe(sign('tablet', body));
    const message = JSON.parse(body);
    if (!message.hello) asked.push(message);
    const out = JSON.stringify({ contact: 123, pieces: [], more: false, at: ++turn, ...(message.hello ? {} : reply(message)) });
    return new Response(`${sign('solace', forge ? 'another question' : signed, out)}\n${out}`);
  });
  return asked;
}
const seen = async (edits: WebEdits) => (await edits.list())[0];
afterEach(() => vi.unstubAllGlobals());

describe('fingers and ties on the tablet', () => {
  it('shows a tap at once, after a reload too, and nothing in the piece without a list', async () => {
    const { store } = disk();
    const pieces = [{ file: 'tiny.musicxml', title: 'Tiny', musicxml: PLAIN, built: built(PLAIN) }, { file: 'mix.musicxml', title: 'Mix', musicxml: PLAIN }];
    const { edits } = open(store, { pieces });
    await edits.add('tiny', on, [tapMark(C, '2')]);
    for (const e of [edits, open(store, { pieces }).edits]) {
      const [tiny, mix] = await e.list();
      expect(marks(tiny.musicxml)).toEqual(['60 2']);
      expect(tiny.edits).toMatchObject({ master: 'm1', number: 4, notes: 'n1' });
      expect(mix).toEqual({ file: 'mix.musicxml', title: 'Mix', musicxml: PLAIN });
    }
    expect(await edits.state()).toMatchObject({ device: 'tablet', unsent: 1, contact: null, readBack: true });
  });

  it('says so when a tap could not be kept, and does not show it as kept', async () => {
    const { store } = disk();
    const full = open({ ...store, put: async (key, value) => (key.startsWith('tap:') ? Promise.reject(new Error('full')) : store.put(key, value)) }).edits;
    await expect(full.add('tiny', on, [tapMark(C, '2')])).rejects.toThrow('full');
    const lost = open({ ...store, get: async (key) => (key.startsWith('tap:') ? undefined : store.get(key)) }).edits;
    await expect(lost.add('tiny', on, [tapMark(C, '2')])).rejects.toThrow('did not come back');
    expect(marks((await seen(full)).musicxml)).toEqual([]);
    await expect(full.add('tiny', on, [{ ...C, kind: 'finger', value: '6' }])).rejects.toThrow('not a finger');
  });

  it('keeps his order: two taps in the same moment, and one after a clock set back', async () => {
    const { store, kept } = disk();
    const { edits } = open(store);
    await Promise.all([edits.add('tiny', on, [tapMark(C, '1')]), edits.add('tiny', on, [tapMark(C, '3')])]);
    vi.spyOn(Date, 'now').mockReturnValue(1000);
    await open(store).edits.add('tiny', on, [tapMark(C, '2')]);
    vi.restoreAllMocks();
    const taps = ([...kept].filter(([k]) => k.startsWith('tap:')).map(([, v]) => v) as Tap[]).sort((a, b) => a.counter - b.counter);
    expect(taps.map((t) => t.marks[0].value)).toEqual(['1', '3', '2']);
    expect(new Set(taps.map((t) => t.device)).size).toBe(1);
    expect(taps[0].device).toMatch(/^tablet-[0-9a-f]{8}$/);
    expect(marks((await seen(open(store).edits)).musicxml)).toEqual(['60 2']);
  });

  it('brings its taps, and takes the score that has them, after a reload too', async () => {
    const { store } = disk();
    const { edits, onChange } = open(store);
    await edits.add('tiny', on, [tapMark(C, '2')]);
    const asked = solace(({ taps }) => {
      const xml = withMark(C, '2');
      return taps.length ? { pieces: [{ piece: 'tiny', musicxml: xml, ...built(xml, 5, { got: taps.flatMap((t) => t.marks.map((m) => m.id)) }) }] } : {};
    });
    expect(await edits.sync()).toBe(true);
    expect(asked[0].taps).toHaveLength(1);
    expect(asked[0].have).toEqual({ tiny: '4-0' });
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(await edits.state()).toMatchObject({ unsent: 0, contact: 123 });
    const again = open(store).edits;
    expect(marks((await seen(again)).musicxml)).toEqual(['60 2']);
    expect((await seen(again)).edits).toMatchObject({ number: 5, waiting: [] });
    await again.sync();
    expect(asked[1]).toMatchObject({ taps: [], have: { tiny: '5-1' } });
  });

  it('keeps and sends again what Solace has not put in the list, even when it has reached Solace', async () => {
    const { store } = disk();
    const { edits, onChange } = open(store);
    await edits.add('tiny', on, [tapMark(E, '3')]);
    const asked = solace(() => ({}));
    await edits.sync();
    await edits.sync();
    expect(asked.map((a) => a.taps.length)).toEqual([1, 1]);
    expect(onChange).not.toHaveBeenCalled();
    expect(marks((await seen(edits)).musicxml)).toEqual(['64 3']);
    expect((await edits.state()).unsent).toBe(1);
  });

  it('believes nobody but Solace: a forged answer changes nothing', async () => {
    const { store } = disk();
    const { edits, onChange } = open(store);
    await edits.add('tiny', on, [tapMark(C, '2')]);
    solace(({ taps }) => ({ pieces: [{ piece: 'tiny', musicxml: PLAIN, ...built(PLAIN, 9, { got: taps.map((t) => t.marks[0].id) }) }] }), true);
    expect(await edits.sync()).toBe(false);
    vi.stubGlobal('fetch', async () => new Response('<html>Welcome to our hotel</html>'));
    expect(await edits.sync()).toBe(false);
    vi.stubGlobal('fetch', async () => Promise.reject(new TypeError('Failed to fetch')));
    expect(await edits.sync()).toBe(false);
    expect(onChange).not.toHaveBeenCalled();
    expect((await edits.state()).unsent).toBe(1);
    expect(marks((await seen(edits)).musicxml)).toEqual(['60 2']);
  });

  it('away from home not one tap or title goes out, whoever answers', async () => {
    const { store } = disk();
    const pieces = [{ file: 'my secret waltz.musicxml', title: 'My secret waltz', musicxml: PLAIN, built: built(PLAIN) }];
    const { edits } = open(store, { pieces });
    await edits.add('my secret waltz', on, [tapMark(C, '2')]);
    const out: string[] = [];
    let last = '';
    const answers = [
      () => new Response('<html>Welcome to our hotel</html>'),
      () => new Response(`${'0'.repeat(64)}\n{"contact":1,"pieces":[],"more":false}`),
      () => new Response(last), // what Solace once answered, overheard at home
      () => new Response(null, { status: 401 }),
    ];
    for (const answer of answers) {
      solace(() => ({}));
      const home = globalThis.fetch as unknown as (url: string, init: { body: string }) => Promise<Response>;
      last = await (await home('', { body: `${sign('tablet', '{"hello":"x"}')}\n{"hello":"x"}` })).text();
      vi.stubGlobal('fetch', async (_url: string, init: { body: string }) => {
        out.push(init.body);
        return answer();
      });
      expect(await edits.sync()).toBe(false);
    }
    expect(out).toHaveLength(answers.length);
    for (const body of out) {
      expect(Object.keys(JSON.parse(body.slice(65))).sort()).toEqual(['have', 'hello', 'now', 'taps']);
      expect(body).toContain('"taps":[],"have":{}');
      expect(body).not.toContain('waltz');
    }
    expect(new Set(out.map((b) => JSON.parse(b.slice(65)).hello)).size).toBe(out.length);
    expect((await edits.state()).unsent).toBe(1);
  });

  it('says to which answer of Solace each message is the next, so that an old one tells it nothing new about the clock', async () => {
    const { store } = disk();
    const { edits } = open(store);
    const asked = solace(() => ({}));
    const from = turn;
    await edits.sync();
    await edits.sync();
    expect(asked.map((a) => a.at)).toEqual([from + 1, from + 3]);
  });

  it('one score that cannot be kept holds up neither the others nor his taps', async () => {
    const { store } = disk();
    const names = ['bad', 'full', 'good'];
    const pieces = names.map((n) => ({ file: `${n}.musicxml`, title: n, musicxml: PLAIN, built: built(PLAIN) }));
    const { edits } = open({ ...store, put: async (key, value) => (key === 'score:full' ? Promise.reject(new Error('full')) : store.put(key, value)) }, { pieces });
    for (let i = 0; i < 45; i++) await edits.add('good', on, [tapMark(C, i % 2 ? '1' : '2')]);
    const xml = withMark(E, '3');
    const asked = solace(({ have }) => { // as tablet_edits.news: whatever the tablet lacks, two at a time
      const lacks = names.filter((n) => have[n] !== '5-0');
      return { pieces: lacks.slice(0, 2).map((piece) => ({ piece, musicxml: piece === 'bad' ? '<torn' : xml, ...built(xml, 5) })), more: lacks.length > 2 };
    });
    expect(await edits.sync()).toBe(false);
    expect(asked.map((a) => a.taps.length)).toEqual([20, 20, 5]);
    expect((await edits.list()).map((p) => p.edits!.number)).toEqual([4, 4, 5]);
    await edits.sync();
    expect(asked[3].have).toEqual({ bad: '4-0', full: '4-0', good: '5-0' }); // asked for again
  });

  it('a tap that is only written at the second try stays older than what he set since', async () => {
    const { store } = disk();
    let gone = true;
    const maybe = <A extends unknown[], R>(f: (...a: A) => Promise<R>) => async (...a: A) => (gone ? Promise.reject(new Error('no database')) : f(...a));
    const { edits } = open({ get: maybe(store.get), all: maybe(store.all), put: maybe(store.put) });
    const as = { id: crypto.randomUUID(), made: Date.now() };
    await expect(edits.add('tiny', on, [tapMark(C, '3')], as)).rejects.toThrow('no database');
    gone = false;
    await edits.add('tiny', on, [tapMark(C, '2')]);
    await edits.add('tiny', on, [tapMark(C, '3')], as);
    expect(marks((await seen(edits)).musicxml)).toEqual(['60 2']);
    expect(marks((await seen(open(store).edits)).musicxml)).toEqual(['60 2']);
  });

  it('sends nothing while he plays, and stops between two parts when he starts', async () => {
    const { store } = disk();
    let quiet = false;
    const { edits } = open(store, { paused: () => quiet });
    for (let i = 0; i < 25; i++) await edits.add('tiny', on, [tapMark(C, i % 2 ? '1' : '2')]);
    const asked = solace(() => {
      quiet = false;
      return {};
    });
    expect(await edits.sync()).toBe(false);
    expect(asked).toHaveLength(0);
    quiet = true;
    expect(await edits.sync()).toBe(false);
    expect(asked.map((a) => a.taps.length)).toEqual([20]);
    vi.unstubAllGlobals();
    const all = solace(() => ({}));
    quiet = true;
    expect(await edits.sync()).toBe(true);
    expect(all.map((a) => a.taps.length)).toEqual([20, 5]);
  });

  it('takes the newer of the score in a new build and the one that came in before', async () => {
    const { store } = disk();
    const five = withMark(C, '1');
    solace(() => ({ pieces: [{ piece: 'tiny', musicxml: five, ...built(five, 5) }] }));
    await open(store).edits.sync();
    const six = withMark(E, '3');
    const pieces = (n: number, xml: string) => [{ file: 'tiny.musicxml', title: 'Tiny', musicxml: xml, built: built(xml, n) }];
    expect(marks((await seen(open(store, { pieces: pieces(6, six) }).edits)).musicxml)).toEqual(['64 3']);
    expect(marks((await seen(open(store, { pieces: pieces(3, PLAIN) }).edits)).musicxml)).toEqual(['60 1']);
  });

  it('drops "verified by you" once other notes came in, and names a tap that lost its place', async () => {
    const { store } = disk();
    const pieces: WebPiece[] = [{ file: 'tiny.musicxml', title: 'Tiny', musicxml: PLAIN, trust: { status: 'verified' }, built: built(PLAIN) }];
    const { edits } = open(store, { pieces });
    await edits.add('tiny', on, [tapMark(C, '2')]);
    expect((await seen(edits)).trust).toEqual({ status: 'verified' });
    solace(() => ({ pieces: [{ piece: 'tiny', musicxml: PLAIN, ...built(PLAIN, 5, { notes: 'n2' }) }] }));
    await edits.sync();
    const now = await seen(edits);
    expect(now.trust).toBeUndefined();
    expect(now.edits?.waiting).toMatchObject([{ measure: 1, midi: 60, value: '2' }]);
  });

  it('says his changes cannot be read back when the database is gone, and goes on when it is back', async () => {
    const { store } = disk();
    let there = false;
    const maybe = <A extends unknown[], R>(f: (...a: A) => Promise<R>) => async (...a: A) => (there ? f(...a) : Promise.reject(new Error('no database')));
    await open(store).edits.add('tiny', on, [tapMark(E, '1')]); // yesterday's
    const { edits, onChange } = open({ get: maybe(store.get), all: maybe(store.all), put: maybe(store.put) });
    expect(marks((await seen(edits)).musicxml)).toEqual([]);
    expect(copyLine(await edits.state(), Date.now())).toContain("The changes you made on this tablet can't be read just now");
    await expect(edits.add('tiny', on, [tapMark(C, '2')])).rejects.toThrow('no database');
    expect((await edits.state()).readBack).toBe(false);
    expect(onChange).not.toHaveBeenCalled();
    there = true;
    expect(await edits.state()).toMatchObject({ unsent: 1, readBack: true }); // asked every 15 seconds
    expect(onChange).toHaveBeenCalledTimes(1); // the pieces are listed again
    expect(marks((await seen(edits)).musicxml)).toEqual(['64 1']);
    await edits.add('tiny', on, [tapMark(C, '2')]);
    expect(await edits.state()).toMatchObject({ unsent: 2, readBack: true });
    expect(onChange).toHaveBeenCalledTimes(1);
  });

  it('names a tap in its database that is no longer whole', async () => {
    const { store, kept } = disk();
    kept.set('tap:torn', { id: 'torn' });
    const state = await open(store).edits.state();
    expect(state).toMatchObject({ unsent: 1, readBack: false });
    expect(copyLine(state, Date.now())).toContain("can't be read back");
  });

  it('signs as Solace does (the same line is in test_tablet_edits.py)', () => {
    expect(sign('tablet', '{"now":1}')).toBe('f8c1157a3ae1ccb635f63610fa548f44bc5818db192c876eed224706cd499314');
  });
});
