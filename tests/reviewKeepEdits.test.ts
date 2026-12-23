// #8535 (Todd msgs 81775, 81778): on 12/17 the desk's Review app copied its older score over the Mac's and his
// "Tie to previous" marks went with it. A score on the Mac that this copy hasn't fully taken in is never replaced.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { execFile, execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { cp, mkdtemp, mkdir, readFile, readdir, rm, stat, utimes, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import os from 'node:os';
import path from 'node:path';
import { Remote, Review, sshRemote } from '../src/main/review';
import { folderRemote } from './folderRemote';

const PYTHON = path.resolve(process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');
const BASH = process.platform === 'win32' ? 'C:/Program Files/Git/bin/bash.exe' : '/bin/bash';

const HOLD = '<play><other-play type="miditutor">hold</other-play></play>';
const finger = (d: string) => `<notations><technical><fingering>${d}</fingering></technical></notations>`;
const note = (step: string, octave: number, extra = '') =>
  `<note><pitch><step>${step}</step><octave>${octave}</octave></pitch><duration>1</duration><staff>1</staff>${extra}</note>`;
/** Two bars, two notes each: C4 E4 | G4 A4. */
const score = (extra: { e4?: string; g4?: string; a4?: string; g?: string } = {}) =>
  '<?xml version="1.0"?><score-partwise><part-list><score-part id="P1"><part-name>P</part-name></score-part></part-list><part id="P1">' +
  `<measure number="1"><attributes><divisions>1</divisions></attributes>${note('C', 4)}${note('E', 4, extra.e4)}</measure>` +
  `<measure number="2">${note(extra.g ?? 'G', 4, extra.g4)}${note('A', 4, extra.a4)}</measure></part></score-partwise>\n`;
/** Each note's finger and tie, in order. */
const marksIn = (xml: string) => xml.split('<note>').slice(1).map((n) => [/<fingering>(\d)/.exec(n)?.[1], n.includes('other-play')]);
const shaOf = (s: string) => createHash('sha256').update(s).digest('hex');

const FAKE_LAYOUT = String.raw`
import json, os, sys, hashlib
lib, slug = sys.argv[2], sys.argv[3]
p = os.path.join(lib, 'review', slug + '.layout.json')
d = json.load(open(p))
d['score_sha256'] = hashlib.sha256(open(os.path.join(lib, slug + '.musicxml'), 'rb').read()).hexdigest()
json.dump(d, open(p, 'w'))
`;

let lib: string; // the desk's library
let pin: string; // the Mac's pieces folder
let mirror: Review;
let desk: Review;
let outboxFails: string | null;

const macScore = () => path.join(pin, 'tiny.musicxml');
const libScore = () => path.join(lib, 'tiny.musicxml');
const outboxFile = () => path.join(pin, 'review', 'outbox.jsonl');
const read = (f: string) => readFile(f, 'utf8');
const a4 = { measure: 2, staff: 1, onset: 1, midi: 69 };

/** What the Mac app does on a tap: write the score, then the outbox line. */
const tapOnMac = async (xml: string, event: Record<string, unknown> | null) => {
  await writeFile(macScore(), xml);
  if (event) await mirror.append('tiny', { kind: 'fingering', ...a4, ...event });
};
const rawOutbox = (line: string) => writeFile(outboxFile(), line, { flag: 'a' });

const remote = (): Remote => {
  const folders = folderRemote(lib, pin);
  return { ...folders, outbox: () => (outboxFails ? Promise.reject(new Error(outboxFails)) : folders.outbox()) };
};
const openReview = () => new Review({ library: lib, python: PYTHON, scripts: path.join(lib, 'scripts') }, remote());
const why = async () => (await desk.notSent()).map((n) => n.why).join('\n');

const setup = async (library: string, mac: string) => {
  outboxFails = null;
  lib = await mkdtemp(path.join(os.tmpdir(), 'keep-lib-'));
  pin = await mkdtemp(path.join(os.tmpdir(), 'keep-mac-'));
  for (const d of ['review', 'review-pages/tiny', 'pages/tiny', 'scripts']) await mkdir(path.join(lib, d), { recursive: true });
  await writeFile(libScore(), library);
  await writeFile(path.join(lib, 'trust.json'), '{}');
  await writeFile(path.join(lib, 'review-pages/tiny/s01.jpg'), 'x');
  await writeFile(path.join(lib, 'review/tiny.layout.json'), JSON.stringify({
    version: 1, slug: 'tiny', score: 'tiny.musicxml', score_sha256: shaOf(library), crop_scale: 1,
    xml: { measures: 2, breaks: [1], staves_per_system: 1 }, scan: { bars: 2, systems: 1 }, match: 'exact',
    systems: [{ index: 1, page: '01.png', y0: 0, y1: 1, spacing: 1, staves: [], x_left: 0, x_right: 1, barlines: [0, 1, 2], bars: 2,
      measures: [1, 2], numbers: null, crop: 'review-pages/tiny/s01.jpg', suspects: [] }],
  }));
  // He has reviewed this piece before, so the first pull after opening pushes it.
  await writeFile(path.join(lib, 'review/tiny.events.jsonl'), `${JSON.stringify({ id: 'old', origin: 'solace', ts: 1, kind: 'withdraw', mark: 'x' })}\n`);
  await writeFile(path.join(lib, 'scripts/review_layout.py'), FAKE_LAYOUT);
  for (const f of ['set_fingering.py', 'annotate_scan.py']) await cp(path.resolve('scripts', f), path.join(lib, 'scripts', f));
  await cp(path.join(lib, 'review'), path.join(pin, 'review'), { recursive: true });
  await writeFile(macScore(), mac);
  mirror = new Review({ library: pin, python: '', scripts: '', mirror: true });
  desk = openReview();
};

afterEach(async () => {
  for (const d of [lib, pin]) await rm(d, { recursive: true, force: true });
});

describe.runIf(existsSync(PYTHON))('scores built from the list (#8543)', () => {
  const macLog = () => path.join(pin, 'review/tiny.events.jsonl');
  const listed = async () => {
    for (const d of [lib, pin]) await mkdir(path.join(d, 'master'));
  };
  const round = async () => {
    await desk.pull();
    await desk.pushDirty();
  };

  it('Review writes no score, here or on the Mac, and its marks wait until the same score is there', async () => {
    await setup(score({ e4: finger('2') }), score());
    await listed();
    // An old line about a tie he later said no to: the list knows, and it is not put in again.
    await mirror.append('tiny', { kind: 'mark', system: 1, measure: 1 });
    await writeFile(outboxFile(), `${JSON.stringify({ slug: 'tiny', id: 'old-tap', ts: 5, kind: 'fingering', ...a4, digit: 'hold' })}\n`, { flag: 'a' });
    await desk.append('tiny', { kind: 'mark', system: 1, measure: 2, note: 'from the desk' });
    await round();
    expect(await read(libScore())).toBe(score({ e4: finger('2') }));
    expect(await read(macScore())).toBe(score());
    expect(await read(macLog())).not.toContain('from the desk');
    expect(await why()).toMatch(/on its way to the piano Mac/);
    expect((await desk.piece('tiny')).events.map((e) => e.kind)).not.toContain('fingered');
    // The list has brought the score there.
    await writeFile(macScore(), await readFile(libScore()));
    await round();
    expect(await read(macLog())).toContain('from the desk');
    expect(await why()).toBe('');
    expect(existsSync(path.join(lib, 'review', 'mac-base'))).toBe(false);
  });

  it('a finger sent to Review is refused aloud, not logged and forgotten', async () => {
    await setup(score(), score());
    await listed();
    await expect(desk.append('tiny', { kind: 'fingering', ...a4, digit: '3' })).rejects.toThrow(/Not saved here/);
    expect((await desk.piece('tiny')).events.map((e) => e.kind)).not.toContain('fingering');
  });
});

describe.runIf(existsSync(PYTHON))('a score on the Mac is never replaced while it has something this copy lacks (#8535)', () => {
  beforeEach(() => setup(score(), score()));

  /** Open Review: pull, then the push that follows it. The Mac's file must not move by a byte. */
  const openAndExpectUntouched = async () => {
    const before = await readFile(macScore());
    await desk.pull();
    await desk.pushDirty();
    expect((await readFile(macScore())).equals(before)).toBe(true);
  };

  it('a tie on the Mac that no message told us about', async () => {
    await tapOnMac(score({ a4: HOLD }), null);
    await openAndExpectUntouched();
    expect(await why()).toMatch(/a tie on the A4 in bar 2/);
    expect(await read(libScore())).toBe(score()); // both copies kept
  });

  it('a removed finger that no message told us about, though an old copy here never had it', async () => {
    await setup(score({ e4: finger('3') }), score({ e4: finger('3') }));
    await writeFile(path.join(lib, 'tiny.pre-annotate.musicxml'), score());
    await desk.pull();
    await desk.pushDirty(); // the copies match: from here a difference is a change
    await tapOnMac(score(), null);
    await writeFile(libScore(), score({ e4: finger('3'), g: 'F' }));
    desk = openReview();
    await openAndExpectUntouched();
    expect(await why()).toMatch(/bar 1/);
  });

  it('notes on the Mac that match no version of ours', async () => {
    await writeFile(macScore(), score({ g: 'B' }));
    await openAndExpectUntouched();
    expect(await why()).toMatch(/notes/);
  });

  it('an edit this copy refuses (its note is not here)', async () => {
    await writeFile(libScore(), score().replace('<step>A</step>', '<step>B</step>'));
    await writeFile(path.join(lib, 'tiny.pre-fix.musicxml'), score());
    await tapOnMac(score({ a4: HOLD }), { digit: 'hold' });
    await openAndExpectUntouched();
    expect(await why()).toMatch(/bar 2/);
  });

  it.each([
    ['a mark', { kind: 'fingering', ...a4, digit: 'staccato' }],
    ['a kind', { kind: 'pedal_mark', ...a4 }],
  ])('%s this build does not know', async (_what, event) => {
    await rawOutbox(`${JSON.stringify({ id: 'new-1', slug: 'tiny', origin: 'pinocchio', ts: 5, ...event })}\n`);
    await writeFile(macScore(), score().replace('A</step>', 'A</step><!-- his new kind of edit -->'));
    await openAndExpectUntouched();
    expect(await why()).toMatch(/needs an update/);
  });

  it('a damaged line: we cannot tell whose edit it is', async () => {
    await rawOutbox('{"id":"half","slug":"ti');
    await writeFile(macScore(), score().replace('A</step>', 'A</step><!-- edited -->'));
    await openAndExpectUntouched();
    expect(await why()).toMatch(/could not be read/);
  });

  it('a failed read of his changes, then a change made here', async () => {
    await tapOnMac(score({ a4: HOLD }), { digit: 'hold' });
    outboxFails = 'ssh: connection dropped';
    await desk.pull();
    await desk.append('tiny', { kind: 'fingering', measure: 1, staff: 1, onset: 1, midi: 64, digit: '2' });
    const before = await readFile(macScore());
    await desk.pushDirty();
    expect((await readFile(macScore())).equals(before)).toBe(true);
    expect(await why()).toMatch(/nothing was sent/i);
    // Once it can be read, both edits end up on both boxes.
    outboxFails = null;
    await desk.pull();
    await desk.pushDirty();
    expect(await read(macScore())).toBe(await read(libScore()));
    expect(await read(macScore())).toMatch(/fingering>2<.*other-play/s);
    expect(await desk.notSent()).toEqual([]);
  });

  it('an edit made after the pull waits for the next one, then goes through', async () => {
    await writeFile(libScore(), score({ e4: finger('1') }));
    await writeFile(path.join(lib, 'tiny.pre-fix.musicxml'), score());
    await desk.pull();
    await tapOnMac(score({ a4: HOLD }), { digit: 'hold' });
    const before = await readFile(macScore());
    await desk.pushDirty();
    expect((await readFile(macScore())).equals(before)).toBe(true);
    await desk.pull();
    await desk.pushDirty();
    expect(await read(macScore())).toMatch(/fingering>1<.*other-play/s);
    expect(await desk.notSent()).toEqual([]);
  });

  it('a scan page that cannot be lined up does not keep his edits out', async () => {
    await writeFile(path.join(lib, 'scripts/review_layout.py'), 'raise SystemExit("no pages")');
    await writeFile(path.join(lib, 'review/tiny.layout.json'), '{"version":1,"systems":[]}');
    await tapOnMac(score({ a4: HOLD }), { digit: 'hold' });
    await desk.pull();
    await desk.pushDirty();
    expect(await read(libScore())).toContain('other-play');
    expect(await desk.notSent()).toEqual([]);
  });

  it('an older edit that arrives late does not undo a newer one', async () => {
    await desk.append('tiny', { kind: 'fingering', ...a4, digit: '4' });
    await rawOutbox(`${JSON.stringify({ id: 'late', slug: 'tiny', origin: 'pinocchio', ts: 5, kind: 'fingering', ...a4, digit: '2' })}\n`);
    await writeFile(macScore(), score({ a4: finger('2') }));
    await desk.pull();
    await desk.pushDirty();
    expect(await read(macScore())).toMatch(/fingering>4</);
    expect(await desk.notSent()).toEqual([]);
  });

  it('before the first copy: an old version excuses only a Mac copy that is that version throughout', async () => {
    // Fingered since .pre-annotate (the A), so the missing 3 on the E is a finger he took off, not an old copy.
    await setup(score({ e4: finger('3'), a4: finger('5') }), score({ a4: finger('5') }));
    await writeFile(path.join(lib, 'tiny.pre-annotate.musicxml'), score());
    await openAndExpectUntouched();
    expect(await why()).toMatch(/a removed finger on the E4 in bar 1/);
  });

  describe('tie on, off, on again', () => {
    beforeEach(async () => {
      await tapOnMac(score({ a4: HOLD }), { digit: 'hold' });
      await desk.pull();
      await desk.pushDirty();
      await tapOnMac(score(), { digit: 'unhold' });
      await desk.pull(); // the copy here has the tie off; the last tap lands before it is sent
    });

    it('the last tap is taken in, not wiped', async () => {
      await tapOnMac(score({ a4: HOLD }), { digit: 'hold' });
      const before = await readFile(macScore());
      await desk.pushDirty();
      expect((await readFile(macScore())).equals(before)).toBe(true);
      expect(await why()).toMatch(/a moment ago/);
      await desk.pull();
      await desk.pushDirty();
      expect(await read(macScore())).toContain('other-play');
      expect(await read(libScore())).toContain('other-play');
      expect(await desk.notSent()).toEqual([]);
    });

    it('nor when its message never comes', async () => {
      await tapOnMac(score({ a4: HOLD }), null);
      await openAndExpectUntouched();
      expect(await why()).toMatch(/a tie on the A4 in bar 2/);
    });
  });

  describe('the same note set on both boxes, their clocks not agreeing', () => {
    const macTap = async (digit: string, clockOff: number, id = 'mac-tap') => {
      await writeFile(macScore(), score({ a4: finger(digit) }));
      await rawOutbox(`${JSON.stringify({ id, slug: 'tiny', origin: 'pinocchio', ts: Date.now() + clockOff, kind: 'fingering', ...a4, digit })}\n`);
    };

    it.each([['slow', -120_000], ['fast', 120_000]])('a %s Mac clock: neither is lost, and he is asked', async (_what, off) => {
      await desk.append('tiny', { kind: 'fingering', ...a4, digit: '4' });
      await macTap('2', off);
      await openAndExpectUntouched();
      expect(await read(libScore())).toMatch(/fingering>4</);
      expect(await why()).toMatch(/A4 in bar 2.*4 here, 2 on the Mac.*once more/);
      // It stays held when Review is opened again.
      desk = openReview();
      await openAndExpectUntouched();
    });

    it('setting it once more on this box settles it', async () => {
      await desk.append('tiny', { kind: 'fingering', ...a4, digit: '4' });
      await macTap('2', 120_000);
      await desk.pull();
      await desk.pushDirty();
      await desk.append('tiny', { kind: 'fingering', ...a4, digit: '5' });
      await desk.pull();
      await desk.pushDirty();
      expect(await read(macScore())).toMatch(/fingering>5</);
      expect(await desk.notSent()).toEqual([]);
    });

    it('so does setting it once more on the Mac, its clock still slow', async () => {
      await desk.append('tiny', { kind: 'fingering', ...a4, digit: '4' });
      await macTap('2', -120_000);
      await desk.pull();
      await desk.pushDirty();
      await macTap('1', -120_000, 'mac-again');
      await desk.pull();
      await desk.pushDirty();
      expect(await read(macScore())).toMatch(/fingering>1</);
      expect(await read(libScore())).toMatch(/fingering>1</);
      expect(await desk.notSent()).toEqual([]);
    });

    // The Mac's first tap says the same as the newest edit, made here before Review had read either tap.
    it.each([
      ['a tie', ['hold', 'unhold', 'hold'], score(), /other-play/],
      ['a finger', ['3', '2', '3'], score({ a4: finger('2') }), /fingering>3</],
    ])('%s set and changed on the Mac, then set here: the newest edit stands', async (_what, [first, second, here], mac, newest) => {
      const waiting = (id: string, digit: string, ago: number) =>
        rawOutbox(`${JSON.stringify({ id, slug: 'tiny', origin: 'pinocchio', ts: Date.now() - ago, kind: 'fingering', ...a4, digit })}\n`);
      await waiting('one', first, 21 * 60_000);
      await waiting('two', second, 20 * 60_000);
      await writeFile(macScore(), mac);
      await desk.append('tiny', { kind: 'fingering', ...a4, digit: here });
      await desk.pull();
      await desk.pushDirty();
      expect(await read(libScore())).toMatch(newest);
      expect(await read(macScore())).toMatch(newest);
      expect(await desk.notSent()).toEqual([]);
    });

    it('the same within a minute: held, and he is asked', async () => {
      await macTap('3', -60_000, 'one');
      await macTap('2', -40_000, 'two');
      await desk.append('tiny', { kind: 'fingering', ...a4, digit: '3' });
      await openAndExpectUntouched();
      expect(await read(libScore())).toMatch(/fingering>3</);
      expect(await why()).toMatch(/3 here, 2 on the Mac.*once more/);
    });

    it('a Mac clock set back between two taps does not swap them', async () => {
      await macTap('2', 0, 'first');
      await macTap('3', -600_000, 'second');
      await desk.pull();
      await desk.pushDirty();
      expect(await read(macScore())).toMatch(/fingering>3</);
      expect(await read(libScore())).toMatch(/fingering>3</);
    });
  });

  it('an edit that failed once is tried again, and the piece is let go', async () => {
    const script = path.join(lib, 'scripts/set_fingering.py');
    const real = await read(script);
    await writeFile(script, 'raise SystemExit("the disk was busy")');
    await tapOnMac(score({ a4: HOLD }), { digit: 'hold' });
    await openAndExpectUntouched();
    expect(await why()).toMatch(/a tie on the A4 in bar 2.*tries again/);
    await desk.pull(); // still failing: noted in the log once, not every 2 minutes
    expect((await desk.piece('tiny')).events.filter((e) => e.kind === 'request_failed')).toHaveLength(1);
    await writeFile(script, real);
    await desk.pull(); // without closing Review
    await desk.pushDirty();
    expect(await read(libScore())).toContain('other-play');
    expect(await desk.notSent()).toEqual([]);
  });

  describe('our own copy loses what he set, or changes under him', () => {
    const mine = finger('4') + HOLD;
    beforeEach(async () => {
      await tapOnMac(score({ a4: finger('4') }), { digit: '4' });
      await tapOnMac(score({ a4: mine }), { digit: 'hold' });
      await desk.pull();
      await desk.pushDirty();
    });

    it('a library score put back from an older copy does not take his marks off the Mac', async () => {
      await writeFile(libScore(), score());
      desk = openReview();
      await openAndExpectUntouched();
      expect(await why()).toMatch(/finger 4 on the A4 in bar 2, a tie on the A4 in bar 2.*once more on the Mac/);
      // As the banner says: set again on the Mac, they are in both.
      await tapOnMac(score({ a4: mine }), { digit: '4' });
      await tapOnMac(score({ a4: mine }), { digit: 'hold' });
      await desk.pull();
      await desk.pushDirty();
      expect(await read(libScore())).toMatch(/fingering>4<.*other-play/s);
      expect(await desk.notSent()).toEqual([]);
    });

    it('nor put back a tie he took off', async () => {
      await tapOnMac(score({ a4: finger('4') }), { digit: 'unhold' });
      await desk.pull();
      await desk.pushDirty();
      await writeFile(libScore(), score({ a4: mine }));
      desk = openReview();
      await openAndExpectUntouched();
      expect(await why()).toMatch(/a removed tie on the A4 in bar 2/);
    });

    it('a note corrected here, his marks still on it, goes through', async () => {
      const fixed = score({ a4: mine }).replace('<step>A</step>', '<step>B</step>');
      await writeFile(libScore(), fixed);
      desk = openReview();
      await desk.pull();
      await desk.pushDirty();
      expect(await read(macScore())).toBe(fixed);
      expect(await desk.notSent()).toEqual([]);
    });

    const correct = async (g: string) => {
      await writeFile(libScore(), (await read(libScore())).replace(/<step>[GFD]<\/step>/, `<step>${g}</step>`));
      desk = openReview();
      await desk.pull();
      await desk.pushDirty();
      expect(await read(macScore())).toContain(`<step>${g}</step>`);
    };

    it('the Mac app, open since before two corrections, saves the old notes with a new tap: both are kept', async () => {
      await correct('F');
      await correct('D');
      await tapOnMac(score({ a4: mine, e4: finger('1') }), { digit: '1', measure: 1, midi: 64 });
      await desk.pull();
      await desk.pushDirty();
      expect(await desk.notSent()).toEqual([]);
      expect(await read(macScore())).toMatch(/fingering>1<.*<step>D<.*fingering>4<.*other-play/s);
      expect(await read(macScore())).toBe(await read(libScore()));
    });

    it('but not when it has a change no message told us about', async () => {
      await correct('F');
      await tapOnMac(score({ a4: finger('4'), e4: finger('1') }), { digit: '1', measure: 1, midi: 64 });
      await openAndExpectUntouched();
      expect(await why()).toMatch(/a removed tie on the A4 in bar 2/);
    });

    it('notes from nowhere: the banner says it is ours to sort out', async () => {
      await writeFile(macScore(), score({ a4: mine, g: 'C' }));
      desk = openReview();
      await openAndExpectUntouched();
      expect(await why()).toMatch(/notes.*needs us/);
    });
  });

  // He changed it on the Mac, both copies had it, then an older library score was put back.
  const e4 = { measure: 1, staff: 1, onset: 1, midi: 64 };
  it.each([
    ['a finger he removed', { a4: finger('3') }, {}, [{ ...a4, digit: '3' }, { ...a4, digit: null }], /a removed finger on the A4/],
    ['a tie he moved to another note of the bar', { a4: HOLD }, { g4: HOLD }, [{ ...a4, digit: 'hold' }, { ...a4, digit: 'unhold' }, { ...a4, onset: 0, midi: 67, digit: 'hold' }], /a tie on the G4.*a removed tie on the A4|a removed tie on the A4.*a tie on the G4/],
    ['a finger he moved to another note of the bar', { a4: finger('3') }, { g4: finger('3') }, [{ ...a4, digit: '3' }, { ...a4, digit: null }, { ...a4, onset: 0, midi: 67, digit: '3' }], /finger 3 on the G4/],
    ['two fingers he swapped', { a4: finger('3'), g4: finger('2') }, { a4: finger('2'), g4: finger('3') },
      [{ ...a4, digit: '2' }, { ...a4, onset: 0, midi: 67, digit: '3' }], /finger 3 on the G4/],
    ['a finger he removed from a bar with another', { e4: finger('1') }, {}, [{ ...e4, digit: '1' }, { ...e4, digit: null }], /a removed finger on the E4/],
  ])('an older library copy does not undo %s', async (_what, before, after, taps, banner) => {
    for (const tap of taps) await tapOnMac(score(after), tap);
    await desk.pull();
    await desk.pushDirty();
    expect(marksIn(await read(libScore()))).toEqual(marksIn(score(after)));
    expect(await desk.notSent()).toEqual([]);
    await writeFile(libScore(), score(before));
    desk = openReview();
    await openAndExpectUntouched();
    expect(await why()).toMatch(banner);
  });

  it('the first correction of a piece, the Mac app open since before it: clears itself too', async () => {
    await writeFile(path.join(lib, 'tiny.pre-fix.musicxml'), score());
    await writeFile(libScore(), score({ g: 'F' }));
    await desk.pull();
    await desk.pushDirty();
    expect(await read(macScore())).toBe(score({ g: 'F' }));
    await tapOnMac(score({ a4: HOLD }), { digit: 'hold' });
    await desk.pull();
    await desk.pushDirty();
    expect(await desk.notSent()).toEqual([]);
    expect(await read(macScore())).toMatch(/<step>F<.*other-play/s);
  });

  describe('what cannot be read is never taken for nothing to protect', () => {
    const agree = async () => {
      await desk.pull();
      await desk.pushDirty();
      await writeFile(libScore(), score({ g: 'F' }));
      desk = openReview();
    };

    it('a damaged line in this piece\'s log', async () => {
      await agree();
      await writeFile(path.join(lib, 'review/tiny.events.jsonl'), '{"id":"half","kind":"finge\n', { flag: 'a' });
      await openAndExpectUntouched();
      expect(await why()).toMatch(/log.*needs us/);
    });

    it.each(['Mac', 'library'])('a %s score that is not proper XML', async (whose) => {
      await agree();
      const broken = score({ g: 'F' }).replace('>P<', '>P & Q<');
      if (whose === 'library') await writeFile(libScore(), broken);
      else for (const f of [macScore(), path.join(lib, 'review/mac-base/tiny.musicxml')]) await writeFile(f, broken.replace('F<', 'G<'));
      await openAndExpectUntouched();
      expect(await why()).toMatch(/could not be read.*needs us/);
    });

    it('the copies kept of what the Mac had', async () => {
      await agree();
      await rm(path.join(lib, 'review/mac-base'), { recursive: true });
      await writeFile(path.join(lib, 'review/mac-base'), 'not a folder');
      await openAndExpectUntouched();
      expect(await why()).toMatch(/did not finish/);
    });

    it('edits read from the Mac that could not be written to the log', async () => {
      await agree();
      await tapOnMac(score({ a4: HOLD }), { digit: 'hold' });
      vi.spyOn(desk as unknown as { writeEvents(): Promise<void> }, 'writeEvents').mockRejectedValue(new Error('disk full'));
      await desk.pull();
      vi.restoreAllMocks();
      await desk.append('tiny', { kind: 'fingering', ...e4, digit: '2' });
      const before = await read(macScore());
      await desk.pushDirty();
      expect(await read(macScore())).toBe(before);
      expect(await why()).toMatch(/a moment ago/);
    });
  });

  it('an answer he gave about one waiting edit stands; his other waiting edits, and a later change of mind, go through', async () => {
    const answer = (...more: string[]) => execFileSync(PYTHON, ['-I', path.resolve('scripts/answer_waiting_edit.py'),
      'tiny', '2', '1', '1', '69', 'unhold', '--why', 'he said no', '--library', lib, ...more], { encoding: 'utf8' });
    const log = path.join(lib, 'review/tiny.events.jsonl');
    const waiting = (id: string, note: object, digit: string) =>
      rawOutbox(`${JSON.stringify({ id, slug: 'tiny', origin: 'pinocchio', ts: Date.now() - 86_400_000, kind: 'fingering', ...note, digit })}\n`);
    await waiting('answered', a4, 'hold');
    await waiting('other', e4, 'hold');
    await writeFile(macScore(), score({ e4: HOLD })); // the first one was wiped there, and he likes it that way
    const before = await read(log);
    expect(answer()).toMatch(/Would add/);
    expect(await read(log)).toBe(before);
    answer('--go');
    expect(answer('--go')).toMatch(/Already answered/);
    expect((await read(log)).startsWith(before)).toBe(true);
    const kept = (await readdir(path.join(lib, 'review'))).filter((n) => n.includes('.pre-answer-'));
    expect(await Promise.all(kept.map((n) => read(path.join(lib, 'review', n))))).toEqual([before]);

    await desk.pull();
    await desk.pushDirty();
    expect(marksIn(await read(macScore()))).toEqual(marksIn(score({ e4: HOLD })));
    expect(marksIn(await read(libScore()))).toEqual(marksIn(score({ e4: HOLD })));
    expect(await desk.notSent()).toEqual([]);
    expect((await desk.piece('tiny')).events.map((e) => e.id)).toContain('answered'); // kept in the log

    await tapOnMac(score({ e4: HOLD, a4: HOLD }), { digit: 'hold' });
    await desk.pull();
    await desk.pushDirty();
    expect(marksIn(await read(macScore()))).toEqual(marksIn(score({ e4: HOLD, a4: HOLD })));
    expect(await desk.notSent()).toEqual([]);
  });

  it('a log whose score is gone does not stop the other pieces', async () => {
    await writeFile(path.join(lib, 'review/gone.events.jsonl'), `${JSON.stringify({ id: 'g', origin: 'solace', ts: 1, kind: 'withdraw', mark: 'x' })}\n`);
    await writeFile(libScore(), score({ e4: finger('1') }));
    await writeFile(path.join(lib, 'tiny.pre-fix.musicxml'), score());
    await tapOnMac(score({ a4: HOLD }), { digit: 'hold' });
    await desk.pull();
    await desk.pushDirty();
    expect(await read(macScore())).toMatch(/fingering>1<.*other-play/s);
    expect(await desk.notSent()).toEqual([]);
  });

  it('a copy that fails on the Mac says so until one goes through', async () => {
    const folders = remote();
    let full = true;
    desk = new Review({ library: lib, python: PYTHON, scripts: path.join(lib, 'scripts') },
      { ...folders, push: (rels) => (full ? Promise.reject(new Error('No space left on device')) : folders.push(rels)) });
    await desk.pull();
    await desk.pushDirty();
    expect(await why()).toMatch(/did not finish.*No space left/);
    full = false;
    await desk.pull();
    await desk.pushDirty();
    expect(await desk.notSent()).toEqual([]);
  });

  it('a repair still reaches an untouched Mac copy, which is kept beside it first', async () => {
    await desk.pull();
    await desk.pushDirty();
    await writeFile(libScore(), score({ g: 'F' }));
    desk = openReview();
    await desk.pull();
    await desk.pushDirty();
    expect(await read(macScore())).toBe(score({ g: 'F' }));
    expect(await read(path.join(pin, 'review/score-backups/tiny.backup'))).toBe(score());
  });

  it('a repair made before this version ever ran goes through when its .pre- copy matches the Mac', async () => {
    await writeFile(path.join(lib, 'tiny.pre-8380.musicxml'), score());
    await writeFile(libScore(), score({ g: 'F' }));
    await desk.pull();
    await desk.pushDirty();
    expect(await read(macScore())).toBe(score({ g: 'F' }));
  });
});

// The commands sshRemote sends, run by a real shell against a scratch home folder.
describe.runIf(existsSync(BASH) && existsSync(PYTHON))('over ssh', { timeout: 60_000 }, () => {
  const DIR = 'MidiTutor Pieces';
  let home: string;
  let interfere: (() => Promise<void>) | null;
  const posix = (p: string) => p.replace(/\\/g, '/').replace(/^([A-Za-z]):/, (_, d: string) => `/${d.toLowerCase()}`);
  // md5 -q is the Mac's; Git Bash has md5sum.
  const SHIM = 'md5() { shift; md5sum < "$1" | cut -d" " -f1; }; ';
  const run = async (cmd: string, args: string[]): Promise<Buffer> => {
    if (cmd === 'scp') {
      const to = path.join(home, args[args.length - 1].replace(/^test\.invalid:/, ''));
      for (const from of args.slice(0, -1).filter((a) => !a.startsWith('-'))) {
        await cp(from, to.endsWith(path.sep) || to.endsWith('/') ? path.join(to, path.basename(from)) : to, { recursive: true });
      }
      return Buffer.alloc(0);
    }
    if (interfere && args[args.length - 1].includes('score-backups')) await interfere();
    return new Promise((resolve, reject) => {
      execFile(BASH, ['-c', SHIM + args[args.length - 1]], { env: { ...process.env, HOME: posix(home) }, encoding: 'buffer' },
        (err, stdout) => (err ? reject(Object.assign(new Error(err.message), { code: err.code })) : resolve(stdout)));
    });
  };
  const link = () => sshRemote('test.invalid', lib, DIR, run);
  const file = () => path.join(home, DIR, 'tiny.musicxml');

  beforeEach(async () => {
    await setup(score(), score());
    interfere = null;
    home = await mkdtemp(path.join(os.tmpdir(), 'keep-home-'));
    await mkdir(path.join(home, DIR, 'review'), { recursive: true });
    await writeFile(file(), score());
  });
  afterEach(() => rm(home, { recursive: true, force: true }));

  it('no outbox reads as empty; one that cannot be read, or a missing folder, is an error', async () => {
    expect(await link().outbox()).toBe('');
    await writeFile(path.join(home, DIR, 'review/outbox.jsonl'), 'line\n');
    expect(await link().outbox()).toBe('line\n');
    await rm(path.join(home, DIR, 'review/outbox.jsonl'));
    await mkdir(path.join(home, DIR, 'review/outbox.jsonl')); // cat fails on it
    await expect(link().outbox()).rejects.toThrow();
    await rm(path.join(home, DIR), { recursive: true });
    await expect(link().outbox()).rejects.toThrow();
  });

  it('reads a score byte for byte; a missing one is null', async () => {
    expect((await link().readScore('tiny'))?.toString()).toBe(score());
    expect(await link().readScore('nope')).toBeNull();
  });

  it('replaces the score it read, keeping a dated copy', async () => {
    await link().replaceScore('tiny', Buffer.from(score({ g: 'F' })), Buffer.from(score()));
    expect(await read(file())).toBe(score({ g: 'F' }));
    const kept = await readdir(path.join(home, DIR, 'review/score-backups'));
    expect(kept).toHaveLength(1);
    expect(kept[0]).toMatch(/^tiny\.\d{4}-\d\d-\d\d-\d{6}-[0-9a-f]{8}\.musicxml$/);
    expect(await read(path.join(home, DIR, 'review/score-backups', kept[0]))).toBe(score());
  });

  it('a tap that lands during the copy wins', async () => {
    interfere = () => writeFile(file(), score({ a4: HOLD }));
    await expect(link().replaceScore('tiny', Buffer.from(score({ g: 'F' })), Buffer.from(score()))).rejects.toThrow(/changed/);
    expect(await read(file())).toBe(score({ a4: HOLD }));
    expect((await readdir(path.join(home, DIR, 'review'))).filter((n) => n.includes('incoming'))).toEqual([]);
  });

  it('a tie added on the Mac survives Review opening, a repair here, and sync_pieces.sh', async () => {
    const macDir = path.join(home, DIR);
    await writeFile(file(), score({ a4: HOLD }));
    await writeFile(path.join(macDir, 'review/outbox.jsonl'),
      `${JSON.stringify({ id: 'tie', slug: 'tiny', origin: 'pinocchio', ts: 5, kind: 'fingering', ...a4, digit: 'hold' })}\n`);
    const open = async () => {
      desk = new Review({ library: lib, python: PYTHON, scripts: path.join(lib, 'scripts') }, link());
      await desk.pull();
      await desk.pushDirty();
    };
    await open();
    expect(await read(libScore())).toContain('other-play');
    // A repair of ours: bar 2's G becomes F.
    await writeFile(libScore(), (await read(libScore())).replace('<step>G</step>', '<step>F</step>'));
    await open();
    expect(await read(file())).toMatch(/<step>F<.*other-play/s);
    sync();
    expect(await read(file())).toMatch(/<step>F<.*other-play/s);
  });

  /** The real script, with ssh and scp standing in for the Mac. */
  const sync = (env: Record<string, string> = {}) => {
    const bin = path.join(home, 'bin');
    execFileSync(BASH, ['-c', `mkdir -p '${posix(bin)}'
cat > '${posix(bin)}/ssh' <<'S'
#!/usr/bin/env bash
cmd=\${!#}
cmd=\${cmd//"/usr/bin/stat -f '%m %N'"/"stat -c '%Y %n'"}
md5() { shift; md5sum < "$1" | cut -d" " -f1; }
export -f md5
exec bash -c "$cmd"
S
cat > '${posix(bin)}/scp' <<'S'
#!/usr/bin/env bash
flags=() args=()
for a in "$@"; do case $a in -o|-q|BatchMode*|ConnectTimeout*) ;; -*) flags+=("$a") ;; *) args+=("\${a/#test.invalid:/$HOME/}") ;; esac; done
cp "\${flags[@]}" "\${args[@]}"
if [[ -n \${CUT_SHORT:-} && \${args[-1]} == *incoming* ]]; then head -c 40 "\${args[0]}" > "\${args[-1]}"; fi
S
chmod +x '${posix(bin)}/ssh' '${posix(bin)}/scp'`]);
    return execFileSync(BASH, ['-c', `PATH='${posix(bin)}':"$PATH" bash '${posix(path.resolve('scripts/sync_pieces.sh'))}'`], {
      env: { ...process.env, HOME: posix(home), LIBRARY: posix(lib), PINOCCHIO_HOST: 'test.invalid', SOLACE_PIECES: '', ...env },
      encoding: 'utf8',
    });
  };

  it('sync_pieces.sh carries no score when they are built from the list (#8543), but the rest goes', async () => {
    await mkdir(path.join(lib, 'master'));
    const before = await read(file());
    await writeFile(libScore(), score({ g: 'F' }));
    await writeFile(path.join(lib, 'versions.json'), '{"new":1}');
    await writeFile(path.join(path.dirname(file()), 'from-the-mac.musicxml'), score());
    sync();
    expect(await read(file())).toBe(before);
    expect(existsSync(path.join(lib, 'from-the-mac.musicxml'))).toBe(false);
    expect(await read(path.join(path.dirname(file()), 'versions.json'))).toBe('{"new":1}');
  });

  it('sync_pieces.sh leaves a Mac score with changes we never took in, though ours is newer', async () => {
    await writeFile(file(), score({ a4: HOLD }));
    await writeFile(libScore(), score({ g: 'F' }));
    const old = new Date(Date.now() - 3600_000);
    await utimes(file(), old, old);
    const out = sync();
    expect(await read(file())).toBe(score({ a4: HOLD }));
    expect(out).toMatch(/changed on the Mac.*tiny\.musicxml/is);
  });

  it('sync_pieces.sh still copies a new piece, and a repair over the copy we last sent, keeping a dated copy', async () => {
    await writeFile(path.join(lib, 'fresh.musicxml'), score());
    await writeFile(path.join(lib, 'tiny.pre-8380.musicxml'), score());
    await writeFile(libScore(), score({ g: 'F' }));
    const old = new Date(Date.now() - 3600_000);
    await utimes(file(), old, old);
    sync();
    expect(await read(path.join(home, DIR, 'fresh.musicxml'))).toBe(score());
    expect(await read(file())).toBe(score({ g: 'F' }));
    expect((await stat(file())).mtimeMs).toBeGreaterThan(old.getTime());
    const kept = await readdir(path.join(home, DIR, 'review/score-backups'));
    expect(kept).toHaveLength(1);
    expect(readFileSync(path.join(home, DIR, 'review/score-backups', kept[0]), 'utf8')).toBe(score());
    // The Mac app may have it open: Review knows those notes were ours.
    const [sent] = await readdir(path.join(lib, 'review/mac-base/sent'));
    expect(await read(path.join(lib, 'review/mac-base/sent', sent))).toBe(score());
    // And the next repair needs no .pre- copy: what we sent is remembered.
    await rm(path.join(lib, 'tiny.pre-8380.musicxml'));
    await writeFile(libScore(), score({ g: 'D' }));
    await utimes(file(), old, old);
    sync();
    expect(await read(file())).toBe(score({ g: 'D' }));
  });

  it('sync_pieces.sh leaves a score he has fingered to Review, which knows what he set', async () => {
    const mine = score({ a4: HOLD });
    await writeFile(file(), mine);
    await mkdir(path.join(lib, 'review/mac-base'), { recursive: true });
    await writeFile(path.join(lib, 'review/mac-base/tiny.musicxml'), mine); // sent by Review, then an older copy put back here
    await writeFile(path.join(lib, 'review/tiny.events.jsonl'),
      `${JSON.stringify({ id: 'tie', origin: 'pinocchio', ts: 5, kind: 'fingering', ...a4, digit: 'hold' })}\n`);
    const old = new Date(Date.now() - 3600_000);
    await utimes(file(), old, old);
    expect(sync()).toMatch(/Review sends.*tiny\.musicxml/is);
    expect(await read(file())).toBe(mine);
  });

  it('sync_pieces.sh does not replace a Mac score with a copy that arrived broken', async () => {
    await writeFile(path.join(lib, 'tiny.pre-8380.musicxml'), score());
    await writeFile(libScore(), score({ g: 'F' }));
    const old = new Date(Date.now() - 3600_000);
    await utimes(file(), old, old);
    sync({ CUT_SHORT: '1' });
    expect(await read(file())).toBe(score());
    expect((await readdir(path.join(home, DIR, 'review'))).filter((n) => n.includes('incoming'))).toEqual([]);
  });

  describe('sync_pieces.sh and the copy on this box', () => {
    let here: string;
    const syncHere = () => sync({ PINOCCHIO_HOST: '', SOLACE_PIECES: posix(here) });
    const old = new Date(Date.now() - 3600_000);
    beforeEach(async () => {
      here = path.join(home, 'Solace Pieces');
      await mkdir(here);
      syncHere(); // both copies the same from here on
    });

    it('keeps an edit saved there, though the library copy is newer', async () => {
      const mine = path.join(here, 'tiny.musicxml');
      await writeFile(mine, score({ a4: HOLD }));
      await utimes(mine, old, old);
      await writeFile(path.join(lib, 'tiny.pre-fix.musicxml'), score());
      await writeFile(libScore(), score({ g: 'F' }));
      expect(syncHere()).toMatch(/changed on Solace.*tiny\.musicxml/is);
      expect(await read(mine)).toBe(score({ a4: HOLD }));
    });

    it('takes a repair over an untouched copy, which is kept, dated', async () => {
      const mine = path.join(here, 'tiny.musicxml');
      await utimes(mine, old, old);
      await writeFile(libScore(), score({ g: 'F' }));
      syncHere();
      expect(await read(mine)).toBe(score({ g: 'F' }));
      const kept = await readdir(path.join(here, 'score-backups'));
      expect(kept).toHaveLength(1);
      expect(await read(path.join(here, 'score-backups', kept[0]))).toBe(score());
      // A review folder there would make the app on this box a Review mirror (mirrorConfig).
      expect(existsSync(path.join(here, 'review'))).toBe(false);
    });
  });
});
