// #8535: taps on the Mac and edits here, pulls, pushes and restarts, in random order. Whatever the order, the
// newest edit of a mark is never lost: it ends up in both scores, or the piece is held and he is told.
import { afterEach, expect, it, vi } from 'vitest';
import { mkdtemp, mkdir, readFile, rm, stat, utimes, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import { NoteMark, XmlImpl, marksOf, setMark } from '../src/shared/fingering';
import { Review } from '../src/main/review';
import { folderRemote } from './folderRemote';

const RUNS = 80;
const STEPS = 14;
const MIN = 60_000;

const impl: XmlImpl = {
  parse: (xml) => new DOMParser().parseFromString(xml, 'text/xml') as unknown as Document,
  serialize: (doc) => new XMLSerializer().serializeToString(doc as unknown as Parameters<XMLSerializer['serializeToString']>[0]),
};
const note = (step: string) => `<note><pitch><step>${step}</step><octave>4</octave></pitch><duration>1</duration><staff>1</staff></note>`;
const SCORE = `<score-partwise><part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes>${note('C')}${note('E')}${note('G')}</measure></part></score-partwise>`;
const at = (n: number) => ({ measure: 1, staff: 1, onset: n, midi: [60, 64][n] });

/** mulberry32: the same numbers for the same seed. */
const random = (seed: number) => () => {
  seed = (seed + 0x6d2b79f5) | 0;
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};
/** What a score says, as `note/kind` -> value. */
const says = (xml: string) => new Map([...marksOf(xml, impl).values()].flatMap((m) =>
  [[`${m.at.onset}/finger`, m.finger], [`${m.at.onset}/tie`, m.tie]] as [string, string][]));

/** Review with set_fingering.py's work done in this process: the same rule, without a second per edit. */
class QuickReview extends Review {
  async python(script: string, args: string[]) {
    if (script === 'set_fingering.py') {
      const [file, measure, staff, onset, midi, digit] = args;
      const done = setMark(await readFile(file, 'utf8'), { measure: +measure, staff: +staff, onset: +onset, midi: +midi }, (digit === 'none' ? null : digit) as NoteMark, impl);
      if (!done.ok) throw new Error(done.reason);
      await writeFile(file, done.xml);
    }
    return '';
  }
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

async function run(seed: number, root: string) {
  const roll = random(seed);
  const pick = <T,>(from: T[]) => from[Math.floor(roll() * from.length)];
  const [lib, pin] = [path.join(root, `lib-${seed}`), path.join(root, `mac-${seed}`)];
  const [here, there, base] = [path.join(lib, 'tiny.musicxml'), path.join(pin, 'tiny.musicxml'), path.join(lib, 'review/mac-base/tiny.musicxml')];
  for (const d of [lib, pin]) {
    await mkdir(path.join(d, 'review'), { recursive: true });
    await writeFile(path.join(d, 'tiny.musicxml'), SCORE);
  }
  await writeFile(path.join(lib, 'trust.json'), '{}');
  // A piece he has reviewed before, so the first pull and push record what the Mac has.
  await writeFile(path.join(lib, 'review/tiny.events.jsonl'), `${JSON.stringify({ id: 'old', origin: 'solace', ts: 1, kind: 'withdraw', mark: 'x' })}\n`);
  let now = Date.now();
  vi.spyOn(Date, 'now').mockImplementation(() => ++now);
  const macClock = Math.round((roll() - 0.5) * 2 * MIN);
  const open = () => new QuickReview({ library: lib, python: '', scripts: '' }, folderRemote(lib, pin));
  let desk = open();
  let memory: string | null = null; // the Mac app keeps a score he has edited, until it is closed
  const newest = new Map<string, string>();
  const story: string[] = [`seed ${seed}, Mac clock ${macClock} ms out`];
  const read = (f: string) => readFile(f, 'utf8');
  const fail = async (what: string) => {
    throw new Error([what, ...story, `newest ${JSON.stringify([...newest])}`, `here ${JSON.stringify([...says(await read(here))])}`,
      `Mac ${JSON.stringify([...says(await read(there))])}`, JSON.stringify(await desk.notSent())].join('\n'));
  };
  const push = async () => {
    const before = await read(there);
    const wrote = (await stat(base).catch(() => null))?.mtimeMs;
    await desk.pushDirty();
    // The base's own time is when the copies agreed: by this run's clock, not the disk's.
    const time = (await stat(base).catch(() => null))?.mtimeMs;
    if (time !== undefined && time !== wrote) await utimes(base, now / 1000, now / 1000);
    const after = await read(there);
    if (after === before) return;
    for (const [mark, value] of newest) if ((says(after).get(mark) ?? '') !== value) await fail(`the push lost ${mark}`);
  };

  await desk.pull();
  await push();
  for (let i = 0; i < STEPS; i++) {
    now += Math.round(roll() * pick([1000, MIN, 20 * MIN]));
    const n = pick([0, 0, 0, 1]); // mostly one note, so edits meet
    const digit = pick<NoteMark>(['1', null, 'hold', 'unhold', 'hold', 'unhold']);
    const mark = `${n}/${digit === 'hold' || digit === 'unhold' ? 'tie' : 'finger'}`;
    const step = pick(['mac', 'mac', 'mac', 'here', 'here', 'pull', 'pull', 'push', 'push', 'reopen', 'mac app', 'correct']);
    story.push(`${now}: ${step}${step === 'mac' || step === 'here' ? ` ${mark} ${digit}` : ''}`);
    if (step === 'mac') {
      const done = setMark(memory ?? await read(there), at(n), digit, impl);
      if (!done.ok) throw new Error(done.reason);
      memory = done.xml;
      await writeFile(there, memory);
      await writeFile(path.join(pin, 'review/outbox.jsonl'),
        `${JSON.stringify({ id: `m${seed}-${i}`, slug: 'tiny', origin: 'pinocchio', ts: now + macClock, kind: 'fingering', ...at(n), digit })}\n`, { flag: 'a' });
    } else if (step === 'here') await desk.append('tiny', { kind: 'fingering', ...at(n), digit });
    else if (step === 'pull') await desk.pull();
    else if (step === 'push') await push();
    else if (step === 'reopen') desk = open();
    else if (step === 'mac app') memory = null;
    else await writeFile(here, (await read(here)).replace(/<step>[GAB]<\/step>/, `<step>${pick(['G', 'A', 'B'])}</step>`));
    if (step === 'mac' || step === 'here') newest.set(mark, digit === 'unhold' ? '' : digit ?? '');
  }
  for (let i = 0; i < 2; i++) {
    now += MIN;
    await desk.pull();
    await push();
  }
  const [a, b] = [says(await read(here)), says(await read(there))];
  const held = (await desk.notSent()).length > 0;
  for (const [mark, value] of newest) {
    const inBoth = (a.get(mark) ?? '') === value && (b.get(mark) ?? '') === value;
    const inOne = (a.get(mark) ?? '') === value || (b.get(mark) ?? '') === value;
    if (held ? !inOne : !inBoth) await fail(`${mark} should be ${value || 'off'}`);
  }
  return held;
}

it('no order of edits loses the newest one', { timeout: 60_000 }, async () => {
  // Review's own delayed pushes stay out of it: each push here is one of the steps.
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
  vi.spyOn(console, 'warn').mockImplementation(() => undefined);
  const root = await mkdtemp(path.join(os.tmpdir(), 'keep-random-'));
  try {
    let held = 0;
    for (let seed = 1; seed <= RUNS; seed++) if (await run(seed, root)) held++;
    expect(held).toBeLessThan(RUNS / 3); // most runs end with both copies the same
  } finally {
    vi.useRealTimers();
    await rm(root, { recursive: true, force: true });
  }
});
