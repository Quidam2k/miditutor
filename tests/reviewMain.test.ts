import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { existsSync } from 'node:fs';
import { cp, mkdtemp, mkdir, readFile, rm, utimes, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import os from 'node:os';
import path from 'node:path';
import { PRACTICE_ONLY_REVIEW, Review, mirrorConfig, reviewConfig } from '../src/main/review';
import { folderRemote } from './folderRemote';

const SCORE = '<?xml version="1.0"?><score-partwise><work><work-title>Tiny</work-title></work><part id="P1"/></score-partwise>\n';
const sha = createHash('sha256').update(SCORE).digest('hex');

let lib: string;
let review: Review;

const layout = (over: Record<string, unknown> = {}) => ({
  version: 1, slug: 'tiny', score: 'tiny.musicxml', score_sha256: sha, crop_scale: 0.5,
  xml: { measures: 4, breaks: [1, 3], staves_per_system: 2 }, scan: { bars: 4, systems: 2 }, match: 'exact',
  systems: [1, 2].map((i) => ({
    index: i, page: '01.png', y0: 0, y1: 10, spacing: 20, staves: [], x_left: 0, x_right: 10,
    barlines: [0, 5, 10], bars: 2, measures: [i * 2 - 1, i * 2], numbers: null,
    crop: `review-pages/tiny/s0${i}.jpg`, suspects: [],
  })),
  ...over,
});

const trust = async () => JSON.parse(await readFile(path.join(lib, 'trust.json'), 'utf8'));

beforeEach(async () => {
  lib = await mkdtemp(path.join(os.tmpdir(), 'review-'));
  await mkdir(path.join(lib, 'pages', 'tiny'), { recursive: true });
  await mkdir(path.join(lib, 'review'), { recursive: true });
  await mkdir(path.join(lib, 'review-pages', 'tiny'), { recursive: true });
  await writeFile(path.join(lib, 'tiny.musicxml'), SCORE);
  await writeFile(path.join(lib, 'review', 'tiny.layout.json'), JSON.stringify(layout()));
  await writeFile(path.join(lib, 'review-pages', 'tiny', 's01.jpg'), Buffer.from([0xff, 0xd8, 0xff]));
  await writeFile(path.join(lib, 'trust.json'), JSON.stringify({
    'tiny.musicxml': { status: 'issues', note: 'timing off in bar 2', source: 'omr_audit' },
  }));
  review = new Review({ library: lib, python: 'unused', scripts: 'unused' });
});

afterEach(async () => {
  await rm(lib, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
});

describe('Review', () => {
  it('lists pieces with pages and their review progress', async () => {
    const [piece] = await review.list();
    expect(piece).toMatchObject({ slug: 'tiny', title: 'Tiny', match: 'exact', systems: 2, confirmed: 0, verified: false });
    expect(piece.trust).toMatchObject({ status: 'issues' });
  });

  it('lists a piece with no scan pages too, marked "no scan", and opens it without running the layout script (#8266)', async () => {
    await writeFile(path.join(lib, 'typed-by-hand.musicxml'), SCORE.replace('Tiny', 'Typed By Hand'));
    const list = await review.list();
    expect(list.map((p) => p.slug)).toEqual(['tiny', 'typed-by-hand']);
    expect(list[0]).toMatchObject({ scan: true });
    expect(list[1]).toMatchObject({ title: 'Typed By Hand', scan: false, match: null, systems: 0, verified: false });
    // python is 'unused': a layout run would throw
    const piece = await review.ensureLayout('typed-by-hand');
    expect(piece.layout).toBeNull();
    expect(piece.title).toBe('Typed By Hand');
  });

  it('marks homework pieces, and writes down a new score\'s date once so a repair cannot reset it (#8269)', async () => {
    const file = path.join(lib, 'added.json');
    await writeFile(path.join(lib, 'homework.json'), JSON.stringify({ items: [{ kind: 'piece', file: 'tiny.musicxml' }] }));
    expect((await review.list())[0]).toMatchObject({ homework: true, added: null }); // no added.json: nothing is made up
    await writeFile(file, JSON.stringify({ 'tiny.musicxml': '2026-10-25' }));
    await writeFile(path.join(lib, 'typed.musicxml'), SCORE);
    const then = new Date(2026, 11, 1, 21); // evening, local time: still that day
    await utimes(path.join(lib, 'typed.musicxml'), then, then);
    const day = Date.UTC(2026, 11, 1);
    expect((await review.list()).map((p) => [p.slug, p.homework, p.added])).toEqual([
      ['tiny', true, Date.UTC(2026, 9, 25)], ['typed', false, day],
    ]);
    await writeFile(path.join(lib, 'typed.musicxml'), SCORE.replace('Tiny', 'Repaired'));
    expect((await review.list())[1].added).toBe(day);
    expect(JSON.parse(await readFile(file, 'utf8'))).toEqual({ 'tiny.musicxml': '2026-10-25', 'typed.musicxml': '2026-12-01' });
  });

  it('only the Review shortcut opens on Review (#8269)', () => {
    expect(reviewConfig(['--review-library=x', '--start-review'], '.')?.startHere).toBe(true);
    expect(reviewConfig(['--review-library=x'], '.')?.startHere).toBe(false);
    expect(reviewConfig(['--start-review'], '.')).toBeNull();
    expect(review.startHere).toBe(false);
  });

  it('confirming every line writes "Verified by you" and a new mark restores the audit badge', async () => {
    await review.append('tiny', { kind: 'confirm_system', system: 1 });
    expect((await trust())['tiny.musicxml'].status).toBe('issues');
    const done = await review.append('tiny', { kind: 'confirm_system', system: 2 });
    expect(done.state.verified).toBe(true);
    const entry = (await trust())['tiny.musicxml'];
    expect(entry).toMatchObject({
      status: 'verified', source: 'todd-review', systems: [1, 2], score_sha256: sha,
      previous: { status: 'issues', source: 'omr_audit' },
    });
    expect(entry.note).toMatch(/, all 2 lines$/);

    const marked = await review.append('tiny', { kind: 'mark', system: 2, measure: 3 });
    expect(marked.state.verified).toBe(false);
    expect((await trust())['tiny.musicxml']).toEqual({ status: 'issues', note: 'timing off in bar 2', source: 'omr_audit' });
  });

  it('stamps ids, origin and the score hash; the log is append-only JSON lines', async () => {
    await review.append('tiny', { kind: 'confirm_system', system: 1, id: 'forged', origin: 'pinocchio' });
    const lines = (await readFile(path.join(lib, 'review', 'tiny.events.jsonl'), 'utf8')).trim().split('\n');
    expect(lines).toHaveLength(1);
    const e = JSON.parse(lines[0]);
    expect(e.id).not.toBe('forged');
    expect(e).toMatchObject({ kind: 'confirm_system', system: 1, origin: 'solace', sha });
  });

  it('refuses a confirm on a line the scan and score do not line up on, and accept from the UI', async () => {
    const partial = layout({ match: 'partial' });
    (partial.systems[1] as { measures: unknown }).measures = null;
    await writeFile(path.join(lib, 'review', 'tiny.layout.json'), JSON.stringify(partial));
    await expect(review.append('tiny', { kind: 'confirm_system', system: 2 })).rejects.toThrow(/don't line up/);
    await expect(review.append('tiny', { kind: 'accept', mark: 'x' })).rejects.toThrow(/not an event/);
    await expect(review.append('../etc', { kind: 'mark' })).rejects.toThrow(/bad piece name/);
  });

  it('serves crops only from the piece\'s own folder', async () => {
    expect(await review.crop('tiny', 'review-pages/tiny/s01.jpg')).toMatch(/^data:image\/jpeg;base64,/);
    await expect(review.crop('tiny', 'trust.json')).rejects.toThrow(/bad crop path/);
    await expect(review.crop('tiny', 'review-pages/other/s01.jpg')).rejects.toThrow(/bad crop path/);
  });

  // #5729 (Todd msg 57828): lines are presumed right; Submit review is the one act that verifies.
  it('submit with nothing flagged = Verified by you, for every line', async () => {
    const done = await review.append('tiny', { kind: 'review_done' });
    expect(done.state.verified).toBe(true);
    expect(done.state.doneAt).not.toBeNull();
    const entry = (await trust())['tiny.musicxml'];
    expect(entry).toMatchObject({ status: 'verified', source: 'todd-review', systems: [1, 2], score_sha256: sha });
    expect(entry.note).toMatch(/, all 2 lines$/);
    expect(done.events.find((e) => e.kind === 'review_done')).toMatchObject({ sha, origin: 'solace' });
  });

  it('submit with a flag stays unverified until the flag is resolved', async () => {
    const flagged = await review.append('tiny', { kind: 'mark', system: 1, measure: 2 });
    const mark = flagged.state.marks[0].id;
    const sub = await review.append('tiny', { kind: 'review_done' });
    expect(sub.state.doneAt).not.toBeNull();
    expect(sub.state.verified).toBe(false);
    expect((await trust())['tiny.musicxml'].status).toBe('issues');
    // Resolved (here: he took it back): verified with no second submit.
    const fine = await review.append('tiny', { kind: 'withdraw', mark });
    expect(fine.state.verified).toBe(true);
  });

  it('a flag after submitting voids it, unless he takes it back', async () => {
    await review.append('tiny', { kind: 'review_done' });
    const late = await review.append('tiny', { kind: 'mark', system: 2, measure: 3 });
    expect(late.state.verified).toBe(false);
    expect(late.state.doneAt).toBeNull();
    expect((await trust())['tiny.musicxml'].status).toBe('issues');
    const back = await review.append('tiny', { kind: 'withdraw', mark: late.state.marks[0].id });
    expect(back.state.verified).toBe(true);
  });

  it('a re-ingested score drops a submit too', async () => {
    await review.append('tiny', { kind: 'review_done' });
    await writeFile(path.join(lib, 'tiny.musicxml'), SCORE.replace('Tiny', 'Tiny2'));
    const piece = await review.piece('tiny');
    expect(piece.state.verified).toBe(false);
    expect(piece.state.doneAt).toBeNull();
  });

  it('a re-ingested score drops his badge', async () => {
    await review.append('tiny', { kind: 'confirm_system', system: 1 });
    await review.append('tiny', { kind: 'confirm_system', system: 2 });
    await writeFile(path.join(lib, 'tiny.musicxml'), SCORE.replace('Tiny', 'Tiny2'));
    const piece = await review.piece('tiny');
    expect(piece.state.verified).toBe(false);
    expect(piece.state.externalChange).toBe(true);
  });
});

// Stand-ins for review_queue.py and review_layout.py, run by the project's own Python.
const PYTHON = path.resolve('.venv/Scripts/python.exe');
const FAKE_QUEUE = String.raw`
import json, os, sys, hashlib, time
cmd, lib, slug, ident = sys.argv[1], sys.argv[3], sys.argv[4], sys.argv[5]
mode = open(os.path.join(lib, 'mode.txt')).read().strip()
score = os.path.join(lib, slug + '.musicxml')
sha = lambda: hashlib.sha256(open(score, 'rb').read()).hexdigest()
props = os.path.join(lib, 'review', slug + '.proposals')
if cmd == 'propose':
    if mode == 'deferred':
        print(json.dumps({'ok': False, 'error': 'Solace is short of memory; the check will wait.'})); sys.exit(4)
    os.makedirs(props, exist_ok=True)
    open(os.path.join(lib, 'calls.txt'), 'a').write(ident + ' ')
    log = [json.loads(l) for l in open(os.path.join(lib, 'review', slug + '.events.jsonl')) if l.strip()]
    seen = sum(1 for e in log if e.get('kind') == 'reject' and e.get('mark') == ident)
    pid = 'p%d' % (seen + 1)
    rec = {'id': pid, 'mark': ident, 'status': 'no_change' if mode == 'nochange' else 'ready', 'reason': None,
           'explanation': 'C5 should be C4.', 'edits': [], 'measure': 3, 'staff': 1, 'base_sha256': sha(),
           'crop': '', 'proposed': '', 'created': int(time.time() * 1000), 'rejections_seen': seen}
    json.dump(rec, open(os.path.join(props, pid + '.json'), 'w'))
    print(json.dumps({'ok': True, 'proposal': rec}))
elif cmd == 'needs-us':
    open(os.path.join(lib, 'needs-us.txt'), 'a').write(ident + ' ' + sys.argv[7] + '\n')
    print(json.dumps({'ok': True}))
else:
    rec = json.load(open(os.path.join(props, ident + '.json')))
    before = sha()
    if before != rec['base_sha256']:
        print(json.dumps({'ok': False, 'error': 'The score changed since this was checked.'})); sys.exit(5)
    open(score, 'a').write('<!-- fixed -->\n')
    print(json.dumps({'ok': True, 'before': before, 'after': sha(), 'proposal': ident, 'mark': rec['mark'], 'log': []}))
`;
const FAKE_LAYOUT = String.raw`
import json, os, sys, hashlib
lib, slug = sys.argv[2], sys.argv[3]
p = os.path.join(lib, 'review', slug + '.layout.json')
d = json.load(open(p))
d['score_sha256'] = hashlib.sha256(open(os.path.join(lib, slug + '.musicxml'), 'rb').read()).hexdigest()
json.dump(d, open(p, 'w'))
`;

describe.runIf(existsSync(PYTHON))('vision re-checks', () => {
  beforeEach(async () => {
    const scripts = path.join(lib, 'scripts');
    await mkdir(scripts);
    await writeFile(path.join(scripts, 'review_queue.py'), FAKE_QUEUE);
    await writeFile(path.join(scripts, 'review_layout.py'), FAKE_LAYOUT);
    await writeFile(path.join(lib, 'mode.txt'), 'ok');
    await writeFile(path.join(lib, 'review-pages', 'tiny', 's02.jpg'), Buffer.from([0xff, 0xd8, 0xff]));
    review = new Review({ library: lib, python: PYTHON, scripts });
  });

  const settle = async (mark: string) => {
    for (let i = 0; i < 100; i++) {
      const piece = await review.piece('tiny');
      if (piece.checks[mark]?.state !== 'checking') return piece;
      await new Promise((r) => setTimeout(r, 100));
    }
    throw new Error('the check never finished');
  };

  it('a mark is checked on its own; Accept applies the fix and logs it', async () => {
    const marked = await review.append('tiny', { kind: 'mark', system: 2, measure: 3, staff: 1 });
    const mark = marked.state.marks[0].id;
    expect(marked.checks[mark]).toEqual({ state: 'checking' });
    const ready = await settle(mark);
    expect(ready.checks[mark]).toMatchObject({ state: 'done', proposal: { id: 'p1', status: 'ready' } });

    const done = await review.accept('tiny', 'p1');
    expect(done.state.marks[0].status).toBe('applied');
    expect(done.sha).not.toBe(sha);
    expect(done.layout?.score_sha256).toBe(done.sha);
    const accept = done.events.find((e) => e.kind === 'accept');
    expect(accept).toMatchObject({ mark, before: sha, after: done.sha, proposal: 'p1', origin: 'solace' });
    await expect(review.accept('tiny', 'p1')).rejects.toThrow(/no longer open/);
  });

  it('"still wrong" asks again; a changed score refuses Accept', async () => {
    const mark = (await review.append('tiny', { kind: 'mark', system: 2, measure: 3, staff: 1 })).state.marks[0].id;
    await settle(mark);
    const again = await review.append('tiny', { kind: 'reject', mark, note: 'the bass is wrong too' });
    expect(again.checks[mark]).toEqual({ state: 'checking' });
    await settle(mark);
    await writeFile(path.join(lib, 'tiny.musicxml'), SCORE.replace('Tiny', 'Tiny2'));
    await expect(review.accept('tiny', 'p1')).rejects.toThrow(/changed since this was checked/);
  });

  it('a fix to a bar flagged before submitting keeps the submit: verified once fixed', async () => {
    const mark = (await review.append('tiny', { kind: 'mark', system: 2, measure: 3, staff: 1 })).state.marks[0].id;
    expect((await review.append('tiny', { kind: 'review_done' })).state.verified).toBe(false);
    await settle(mark);
    const fixed = await review.accept('tiny', 'p1');
    expect(fixed.state.verified).toBe(true);
  });

  it('nothing found twice: our own second look, then the bar is ours, not his', async () => {
    await writeFile(path.join(lib, 'mode.txt'), 'nochange');
    const mark = (await review.append('tiny', { kind: 'mark', system: 2, measure: 3, staff: 1 })).state.marks[0].id;
    let piece = await review.piece('tiny');
    for (let i = 0; i < 100 && piece.checks[mark]?.state !== 'us'; i++) {
      await new Promise((r) => setTimeout(r, 100));
      piece = await review.piece('tiny');
    }
    expect(piece.checks[mark]).toMatchObject({ state: 'us', reason: expect.stringMatching(/^Two looks found nothing/) });
    const m = piece.state.marks[0];
    expect(m).toMatchObject({ status: 'open', autoRejections: 1, ownRejections: [] });
    expect((await readFile(path.join(lib, 'calls.txt'), 'utf8')).trim().split(' ')).toEqual([mark, mark]);
    for (let i = 0; i < 50 && !existsSync(path.join(lib, 'needs-us.txt')); i++) await new Promise((r) => setTimeout(r, 100));
    expect(await readFile(path.join(lib, 'needs-us.txt'), 'utf8')).toMatch(new RegExp(`^${mark} Two looks found nothing`));
    expect(piece.state.verified).toBe(false);
  });

  it('low memory holds the check and says why', async () => {
    await writeFile(path.join(lib, 'mode.txt'), 'deferred');
    const mark = (await review.append('tiny', { kind: 'mark', system: 2, measure: 3, staff: 1 })).state.marks[0].id;
    const held = await settle(mark);
    expect(held.checks[mark]).toEqual({ state: 'waiting', reason: 'Solace is short of memory; the check will wait.' });
  });

  it('a mark without a bar is never sent to the checker', async () => {
    const piece = await review.append('tiny', { kind: 'mark', system: 2, measure: null });
    expect(piece.checks[piece.state.marks[0].id]).toMatchObject({ state: 'waiting' });
  });
});

// Pinocchio's copy (#9666): a mirror Review over a second folder, and a Remote that
// copies between the two folders the way ssh/scp do between the machines.
describe.runIf(existsSync(PYTHON))('Pinocchio round trip', () => {
  let pin: string;
  let mirror: Review;
  let desk: Review;
  const outbox = () => path.join(pin, 'review', 'outbox.jsonl');

  beforeEach(async () => {
    const scripts = path.join(lib, 'scripts');
    await mkdir(scripts);
    await writeFile(path.join(scripts, 'review_queue.py'), FAKE_QUEUE);
    await writeFile(path.join(scripts, 'review_layout.py'), FAKE_LAYOUT);
    await writeFile(path.join(lib, 'mode.txt'), 'ok');
    await writeFile(path.join(lib, 'review-pages', 'tiny', 's02.jpg'), Buffer.from([0xff, 0xd8, 0xff]));
    pin = await mkdtemp(path.join(os.tmpdir(), 'pinocchio-'));
    for (const rel of ['tiny.musicxml', 'trust.json', 'review', 'review-pages']) {
      await cp(path.join(lib, rel), path.join(pin, rel), { recursive: true });
    }
    const remote = folderRemote(lib, pin);
    mirror = new Review({ library: pin, python: '', scripts: '', mirror: true });
    desk = new Review({ library: lib, python: PYTHON, scripts }, remote);
  });

  afterEach(async () => {
    await rm(pin, { recursive: true, force: true });
  });

  const settle = async (mark: string) => {
    for (let i = 0; i < 100; i++) {
      const piece = await desk.piece('tiny');
      if (piece.checks[mark]?.state !== 'checking') return piece;
      await new Promise((r) => setTimeout(r, 100));
    }
    throw new Error('the check never finished');
  };

  it('a mark made on Pinocchio is checked on the desk, and Accept there applies the fix', async () => {
    const marked = await mirror.append('tiny', { kind: 'mark', system: 2, measure: 3, staff: 1 });
    const mark = marked.state.marks[0].id;
    expect(marked.checks[mark]).toMatchObject({ state: 'waiting', reason: expect.stringMatching(/next time MidiTutor Review is running there/) });
    expect(JSON.parse(await readFile(outbox(), 'utf8'))).toMatchObject({ id: mark, slug: 'tiny', origin: 'pinocchio' });
    expect(existsSync(path.join(pin, 'review', 'tiny.events.jsonl'))).toBe(false);

    await desk.pull();
    expect((await settle(mark)).checks[mark]).toMatchObject({ state: 'done', proposal: { id: 'p1' } });
    await desk.pushDirty();
    expect((await mirror.piece('tiny')).checks[mark]).toMatchObject({ state: 'done', proposal: { id: 'p1' } });
    await mirror.list();
    expect(await readFile(outbox(), 'utf8')).toBe('');

    const asked = await mirror.accept('tiny', 'p1');
    expect(asked.checks[mark]).toEqual({ state: 'waiting', reason: 'Applying the fix on Solace…' });
    await desk.pull();
    await desk.pushDirty();
    const after = await mirror.piece('tiny');
    expect(after.state.marks[0].status).toBe('applied');
    expect(after.sha).toBe((await desk.piece('tiny')).sha);
    expect(after.sha).not.toBe(sha);
  });

  it('a desk restart does not re-run a "Try again" a check already answered', async () => {
    const mark = (await mirror.append('tiny', { kind: 'mark', system: 2, measure: 3, staff: 1 })).state.marks[0].id;
    await desk.pull();
    await settle(mark);
    await desk.pushDirty();
    await new Promise((r) => setTimeout(r, 5));
    await mirror.recheck('tiny', mark);
    await desk.pull();
    await settle(mark);
    await desk.pushDirty();
    expect((await mirror.piece('tiny')).checks[mark]).toMatchObject({ state: 'done' });
    const calls = async () => (await readFile(path.join(lib, 'calls.txt'), 'utf8')).trim().split(' ').length;
    expect(await calls()).toBe(2);
    const pushed: string[] = [];
    desk = new Review({ library: lib, python: PYTHON, scripts: path.join(lib, 'scripts') }, {
      ...folderRemote(lib, pin),
      replaceScore: async (slug) => void pushed.push(`${slug}.musicxml`),
      push: async (rels) => void pushed.push(...rels),
    });
    await desk.pull();
    await settle(mark);
    expect(await calls()).toBe(2);
    // A push the closed app never finished is redone, crops and score before the layout and log.
    await writeFile(path.join(lib, 'tiny.pre-fix.musicxml'), SCORE);
    await writeFile(path.join(lib, 'tiny.musicxml'), SCORE.replace('Tiny', 'Tiny2'));
    await desk.pushDirty();
    expect(pushed).toEqual(['review/tiny.proposals', 'review-pages/tiny', 'tiny.musicxml',
      'review/tiny.layout.json', 'review/tiny.events.jsonl', 'trust.json']);
  });

  it('the desk refuses what Pinocchio may not send and records an accept it could not apply', async () => {
    const mark = (await mirror.append('tiny', { kind: 'mark', system: 2, measure: 3, staff: 1 })).state.marks[0].id;
    await desk.pull();
    await settle(mark);
    await desk.pushDirty();
    await writeFile(outbox(), [
      { id: 'forged', slug: 'tiny', kind: 'accept', mark, before: sha, after: 'x', proposal: 'p1', ts: 5 },
      { id: 'escape', slug: '../tiny', kind: 'withdraw', mark, ts: 5 },
    ].map((e) => JSON.stringify(e)).join('\n') + '\n');
    await desk.pull();
    expect((await desk.piece('tiny')).events.map((e) => e.id)).not.toContain('forged');
    expect((await desk.piece('tiny')).events.map((e) => e.id)).not.toContain('escape');

    await writeFile(outbox(), '');
    await mirror.accept('tiny', 'p1');
    await writeFile(path.join(lib, 'tiny.musicxml'), SCORE.replace('Tiny', 'Tiny2'));
    // Hold the re-check the changed score triggers: the fake reuses the id p1.
    await writeFile(path.join(lib, 'mode.txt'), 'deferred');
    await desk.pull();
    await desk.pushDirty();
    const failed = (await desk.piece('tiny')).events.find((e) => e.kind === 'request_failed');
    expect(failed).toMatchObject({ mark, error: expect.stringMatching(/changed since this was checked/) });
  });
});

// #9988: a fingering tapped on Pinocchio is written into the library score by the desk
// (scripts/set_fingering.py) and pushed back; his confirmed lines stand.
describe.runIf(existsSync(PYTHON))('fingering from Pinocchio', () => {
  const NOTE = (step: string, octave: number) =>
    `<note><pitch><step>${step}</step><octave>${octave}</octave></pitch><duration>1</duration><staff>1</staff></note>`;
  const FINGER_SCORE = '<?xml version="1.0"?><score-partwise><part-list><score-part id="P1"><part-name>P</part-name></score-part></part-list>' +
    `<part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes>${NOTE('C', 4)}${NOTE('E', 4)}</measure></part></score-partwise>\n`;
  let pin: string;

  it('is applied on the desk, logged as fingered, pushed back, and keeps confirmed lines', async () => {
    const fsha = createHash('sha256').update(FINGER_SCORE).digest('hex');
    await writeFile(path.join(lib, 'tiny.musicxml'), FINGER_SCORE);
    await writeFile(path.join(lib, 'review', 'tiny.layout.json'), JSON.stringify(layout({ score_sha256: fsha })));
    pin = await mkdtemp(path.join(os.tmpdir(), 'pin-'));
    for (const rel of ['tiny.musicxml', 'trust.json', 'review', 'review-pages']) {
      await cp(path.join(lib, rel), path.join(pin, rel), { recursive: true });
    }
    const outbox = path.join(pin, 'review', 'outbox.jsonl');
    const remote = folderRemote(lib, pin);
    const mirror = new Review({ library: pin, python: '', scripts: '', mirror: true });
    // The real fingering scripts beside the same stand-ins the round trip above uses.
    const scripts = path.join(lib, 'scripts');
    await mkdir(scripts);
    await writeFile(path.join(scripts, 'review_queue.py'), FAKE_QUEUE);
    await writeFile(path.join(scripts, 'review_layout.py'), FAKE_LAYOUT);
    await writeFile(path.join(lib, 'mode.txt'), 'ok');
    for (const f of ['set_fingering.py', 'annotate_scan.py']) await cp(path.resolve('scripts', f), path.join(scripts, f));
    const desk = new Review({ library: lib, python: PYTHON, scripts }, remote);
    try {
      await mirror.append('tiny', { kind: 'confirm_system', system: 1 });
      await mirror.append('tiny', { kind: 'fingering', measure: 1, staff: 1, onset: 1, midi: 64, digit: '3' });
      await expect(mirror.append('tiny', { kind: 'fingering', measure: 1, staff: 1, onset: 1, midi: 64, digit: '9' }))
        .rejects.toThrow('bad fingering');
      await desk.pull();
      const xml = await readFile(path.join(lib, 'tiny.musicxml'), 'utf8');
      expect(xml).toMatch(/<step>E<\/step>.*<fingering>3<\/fingering>/s);
      expect(xml.match(/<fingering>/g)).toHaveLength(1);
      const piece = await desk.piece('tiny');
      expect(piece.events.filter((e) => e.kind === 'fingered')).toHaveLength(1);
      expect(piece.state.confirmed[1]).toBeDefined();
      await desk.pushDirty();
      expect(await readFile(path.join(pin, 'tiny.musicxml'), 'utf8')).toBe(xml);
    } finally {
      await rm(pin, { recursive: true, force: true });
    }
  });

  it('#9039 a practice-only copy (Athena) sends marks and confirms but refuses fingering and accepting', async () => {
    await writeFile(path.join(lib, 'review', 'tiny.layout.json'), JSON.stringify(layout({ score_sha256: sha })));
    const athena = await mkdtemp(path.join(os.tmpdir(), 'athena-'));
    try {
      for (const rel of ['tiny.musicxml', 'trust.json', 'review']) {
        await cp(path.join(lib, rel), path.join(athena, rel), { recursive: true });
      }
      expect(mirrorConfig(athena)?.practiceOnly).toBeUndefined();
      const cfg = mirrorConfig(athena, true)!;
      expect(cfg).toMatchObject({ mirror: true, practiceOnly: true });
      const copy = new Review(cfg);
      await copy.append('tiny', { kind: 'mark', bar: 1, note: 'wrong note' });
      await expect(copy.append('tiny', { kind: 'fingering', measure: 1, staff: 1, onset: 1, midi: 64, digit: '3' }))
        .rejects.toThrow(PRACTICE_ONLY_REVIEW);
      await expect(copy.accept('tiny', 'p1')).rejects.toThrow(PRACTICE_ONLY_REVIEW);
      const box = (await readFile(path.join(athena, 'review', 'outbox.jsonl'), 'utf8')).trim().split('\n').map((l) => JSON.parse(l));
      expect(box.map((e) => e.kind)).toEqual(['mark']);
    } finally {
      await rm(athena, { recursive: true, force: true });
    }
  });
});
