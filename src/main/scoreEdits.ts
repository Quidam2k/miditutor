// #8543: this device's own taps on disk, one file each, in `<pieces>/edits`. Solace fetches them; nothing here is
// ever sent, and no score is ever written. On only where the list has been here: `<pieces>/master` exists.
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { promises as fs } from 'node:fs';
import path from 'node:path';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import type { NoteMark, XmlImpl } from '../shared/fingering';
import { isScoreXml } from '../shared/pieceFiles';
import { BuiltFrom, CopyState, Manifest, PieceEdits, Tap, TapMark, TapName, TapOrder, isTaken, newTap, parseTap, tapMark, withOwnTaps } from '../shared/scoreEdits';
import { contentSha256 } from './contentSha';
import { UnsavedQueue, checkPieceStem, serial } from './scoreFiles';

const XML: XmlImpl = {
  parse: (xml) => new DOMParser({ errorHandler: { warning: () => undefined } }).parseFromString(xml, 'text/xml') as unknown as Document,
  serialize: (doc) => new XMLSerializer().serializeToString(doc as unknown as Parameters<XMLSerializer['serializeToString']>[0]),
};

const KEEP_MS = 60 * 24 * 60 * 60_000;
const sha256 = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const missing = (err: unknown) => (err as NodeJS.ErrnoException).code === 'ENOENT';

/** On the disk, not just handed to the system, before anyone is told it is saved. */
async function writeForGood(file: string, text: string) {
  const tmp = path.join(path.dirname(file), `.${path.basename(file)}.${randomUUID().slice(0, 8)}.tmp`);
  try {
    const handle = await fs.open(tmp, 'w');
    try {
      await handle.writeFile(text, 'utf8');
      await handle.sync();
    } finally {
      await handle.close();
    }
    await fs.rename(tmp, file);
  } catch (err) {
    await fs.rm(tmp, { force: true });
    throw err;
  }
}

export class ScoreEdits {
  private readonly run = serial();
  private readonly order = new TapOrder();
  private purged = false;
  /** Tap files never change once written. */
  private readonly read = new Map<string, Tap>();

  constructor(private readonly piecesDir: () => string, private readonly kind: string = { darwin: 'mac', win32: 'pc' }[process.platform as string] ?? 'pc') {}

  private dir = () => path.join(this.piecesDir(), 'edits');
  private masterDir = () => path.join(this.piecesDir(), 'master');

  /** The scores here are built from the list, so the app writes taps and leaves the score files alone. */
  on = () => existsSync(this.masterDir());

  /** Every tap kept here, and the names of files that can't be read. */
  async taps(): Promise<{ taps: Tap[]; bad: string[] }> {
    const names = await fs.readdir(this.dir()).catch((err) => {
      if (missing(err)) return [] as string[];
      throw err;
    });
    const taps: Tap[] = [];
    const bad: string[] = [];
    for (const name of names.filter((n) => /^\d{8,}-.*\.json$/.test(n))) {
      const tap = this.read.get(name) ?? parseTap(await fs.readFile(path.join(this.dir(), name), 'utf8').catch(() => ''));
      if (tap) {
        this.read.set(name, tap);
        taps.push(tap);
      } else bad.push(name);
    }
    return { taps, bad };
  }

  private fileOf = (t: Tap) => `${String(t.counter).padStart(8, '0')}-${t.id}.json`;

  private async device(): Promise<string> {
    const file = path.join(this.dir(), 'device.json');
    const id = await fs.readFile(file, 'utf8').then((t) => JSON.parse(t).device as unknown, (err) => {
      if (missing(err)) return null;
      throw err;
    });
    if (typeof id === 'string' && id) return id;
    const made = `${this.kind}-${randomBytes(4).toString('hex')}`;
    await writeForGood(file, JSON.stringify({ device: made }));
    return made;
  }

  /**
   * Keep one tap. Resolves once it is on the disk and has been read back; until then, try again with the same `as`.
   * `counter`: only for an edit from before, so it never counts as newer than a tap made since.
   */
  add(piece: string, on: BuiltFrom, marks: Omit<TapMark, 'id'>[], as: Partial<TapName> & { counter?: number } = {}): Promise<Tap> {
    const { id = randomUUID(), made = Date.now() } = as;
    if (as.counter === undefined) this.order.came(id);
    return this.run(async () => {
      checkPieceStem(piece);
      await fs.mkdir(this.dir(), { recursive: true });
      const device = await this.device();
      const { taps } = await this.taps();
      const known = taps.find((t) => t.id === id);
      if (known) {
        this.order.kept(id);
        return known;
      }
      const counter = as.counter ?? this.order.counter(id, Math.max(0, ...taps.filter((t) => t.device === device).map((t) => t.counter)));
      const tap = newTap({ id, piece, device, counter, made }, on, marks);
      const text = JSON.stringify(tap);
      const file = path.join(this.dir(), this.fileOf(tap));
      await writeForGood(file, text);
      if (await fs.readFile(file, 'utf8') !== text) throw new Error('it did not come back from the disk as written');
      this.order.kept(id);
      return tap;
    });
  }

  /** At each look: edits the old way of saving left waiting are taken over, whenever they came; old taps go once. */
  async upkeep(queue: UnsavedQueue): Promise<void> {
    const mixes = await this.mixes();
    if (mixes) await this.adopt(queue, (await queue.stems()).filter((s) => !mixes(s)));
    if (this.purged) return;
    await this.purge();
    this.purged = true;
  }

  /** Whether a piece is a mix: this computer's own, still saved the old way, and unknown to the list. Null when we can't tell now. */
  private async mixes(): Promise<((stem: string) => boolean) | null> {
    try {
      const mixes = JSON.parse(await fs.readFile(path.join(this.piecesDir(), 'mixes.json'), 'utf8')) as Record<string, { file: string }>;
      const files = new Set(Object.values(mixes).map((m) => m.file));
      return (stem) => stem.endsWith('-my-mix') || files.has(`${stem}.musicxml`);
    } catch (err) {
      return missing(err) ? (stem) => stem.endsWith('-my-mix') : null;
    }
  }

  /** Edits in unsaved-edits.json become taps. `stale`: made on other notes than these. */
  async adopt(queue: UnsavedQueue, stems: string[]): Promise<void> {
    for (const stem of stems) {
      const { edits, stale } = await queue.for(stem);
      const score = await fs.readFile(path.join(this.piecesDir(), `${stem}.musicxml`), 'utf8').catch(() => '');
      const notes = (score && contentSha256(score)) || '';
      for (const [list, on] of [[edits, notes], [stale, '']] as const) {
        for (const [i, e] of list.entries()) {
          // The same each time: were the app stopped before the queue is cleared, this finds the tap already here.
          const id = `old-${sha256(Buffer.from(JSON.stringify([stem, e.at, e.measure, e.staff, e.onset, e.midi, e.digit]))).slice(0, 32)}`;
          const counter = e.at + list.slice(0, i).filter((x) => x.at === e.at).length; // kept together, still in order
          await this.add(stem, { master: '', number: 0, notes: on }, [tapMark(e, e.digit as NoteMark)], { id, made: e.at, counter });
        }
      }
      // Only what was read: one that came in meanwhile is taken over at the next look.
      await queue.clear(stem, Math.max(...[...edits, ...stale].map((e) => e.at)));
    }
  }

  private async manifest(name: string): Promise<Manifest | null> {
    try {
      const m = JSON.parse(await fs.readFile(path.join(this.masterDir(), name), 'utf8')) as Manifest;
      return Array.isArray(m.got) && Array.isArray(m.waiting) && Array.isArray(m.crossed) && typeof m.master === 'string' ? m : null;
    } catch (err) {
      if (!missing(err)) console.warn(`[edits] ${name}: ${(err as Error).message}`);
      return null;
    }
  }

  private manifestNames = async () => (await fs.readdir(this.masterDir()).catch(() => [] as string[]))
    .filter((n) => /\.[0-9a-f]{16}\.json$/.test(n));

  /**
   * What was in the score with these bytes. The score is read first and its manifest found by what was read, so a
   * score swapped in between never counts his taps as in a score that lacks them. Null for a file the list didn't
   * build (put there by hand): nothing says what is in that one, so all his taps here are laid on it.
   */
  private async builtAs(piece: string, bytes: Buffer): Promise<Manifest | null> {
    const score = sha256(bytes);
    const own = await this.manifest(`${piece}.${score.slice(0, 16)}.json`);
    return own?.score === score ? own : null;
  }

  /** The score he sees, from the bytes of its file. `taps`: every tap here, read after those bytes. */
  async shown(piece: string, bytes: Buffer, taps: Tap[]): Promise<{ xml: string; edits: PieceEdits }> {
    const xml = bytes.toString('utf8');
    if (!isScoreXml(xml)) throw new Error('not a MusicXML score');
    const built = await this.builtAs(piece, bytes);
    const notes = built?.notes ?? contentSha256(xml) ?? '';
    const own = taps.filter((t) => t.piece === piece);
    const shown = withOwnTaps(xml, notes, built, own, XML);
    if (!built && own.length && (await this.manifestNames()).some((n) => n.slice(0, -22) === piece)) shown.edits.foreign = true;
    return shown;
  }

  private async gotSomewhere(): Promise<Set<string>> {
    return new Set((await Promise.all((await this.manifestNames()).map((n) => this.manifest(n)))).flatMap((m) => m?.got ?? []));
  }

  async state(): Promise<CopyState> {
    const { taps, bad } = await this.taps();
    const got = await this.gotSomewhere();
    const unsent = taps.filter((t) => !isTaken(t, got));
    // "Safe here" is only said of files read from the disk just now, not of what we remember.
    const back = await Promise.all(unsent.map((t) => fs.readFile(path.join(this.dir(), this.fileOf(t)), 'utf8').then((x) => parseTap(x)?.id === t.id, () => false)));
    const contact = await fs.readFile(path.join(this.dir(), 'contact.json'), 'utf8').then((t) => Number(JSON.parse(t).at), () => NaN);
    return {
      device: this.kind,
      unsent: unsent.reduce((n, t) => n + t.marks.length, 0) + bad.length,
      oldest: unsent.length ? Math.min(...unsent.map((t) => t.made)) : null,
      contact: Number.isFinite(contact) ? contact : null,
      readBack: !bad.length && back.every(Boolean),
    };
  }

  /** Taps the list has had for 60 days go; the newest stays, as the counter goes on from it. */
  purge(now = Date.now()): Promise<number> {
    return this.run(async () => {
      const { taps } = await this.taps();
      const got = await this.gotSomewhere();
      const last = Math.max(0, ...taps.map((t) => t.counter));
      const old = taps.filter((t) => now - t.made > KEEP_MS && t.counter < last && isTaken(t, got));
      for (const t of old) {
        await fs.rm(path.join(this.dir(), this.fileOf(t)), { force: true });
        this.read.delete(this.fileOf(t));
      }
      return old.length;
    });
  }
}
