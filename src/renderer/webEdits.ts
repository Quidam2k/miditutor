// #8543: his fingers and ties on the tablet. Each tap is kept in this browser's database, on the disk before it
// counts as saved, and is brought to Solace (scripts/tablet_edits.py) when the tablet is at home. Back come the
// scores that changed. Off unless the build was given the key: then nothing here runs and the buttons stay away.
import type { XmlImpl } from '../shared/fingering';
import { isScoreXml } from '../shared/pieceFiles';
import { BuiltFrom, CopyState, Manifest, PieceEdits, Tap, TapMark, TapName, TapOrder, isTaken, newTap, parseTap, withOwnTaps } from '../shared/scoreEdits';

export interface WebPiece {
  file: string;
  title: string;
  musicxml: string;
  trust?: { status?: string };
  /** What the baked score was built from, and the tag Solace knows that by. */
  built?: { tag: string; manifest: Manifest };
}

/** A little database: `put` resolves once it is on the disk, and both reject when they can't. */
export interface Store {
  get: (key: string) => Promise<unknown>;
  all: (prefix: string) => Promise<unknown[]>;
  put: (key: string, value: unknown) => Promise<void>;
}

interface Score {
  tag: string;
  manifest: Manifest;
  musicxml: string;
}

interface Reply {
  /** When it answered, by Solace's clock. */
  at: number;
  contact: number | null;
  pieces: (Score & { piece: string })[];
  more: boolean;
}

export interface WebEditsOptions {
  pieces: WebPiece[];
  /** Solace's address at home, and the key both sides sign with. */
  url: string;
  key: string;
  store: Store;
  /** He isn't playing just now. */
  paused: () => boolean;
  /** Scores, or word of his taps, came in. */
  onChange: () => void;
  impl?: XmlImpl;
}

const TAPS_AT_ONCE = 20;
const GIVE_UP_MS = 20_000;
const stemOf = (p: WebPiece) => p.file.replace(/\.musicxml$/, '');
const text = new TextEncoder();

/** The signature Solace puts on its answer covers the question's, so an old answer is no answer. */
async function signer(key: string) {
  const hmac = await crypto.subtle.importKey('raw', text.encode(key), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return async (...parts: string[]) =>
    [...new Uint8Array(await crypto.subtle.sign('HMAC', hmac, text.encode(parts.join('\n'))))].map((b) => b.toString(16).padStart(2, '0')).join('');
}

export class WebEdits {
  private taps: Tap[] = [];
  /** Taps in the database that can't be read as one. */
  private bad = 0;
  private readonly order = new TapOrder();
  /** Scores that came in since this copy was built. */
  private readonly scores = new Map<string, Score>();
  private readonly drawn = new Map<string, { from: string; xml: string; edits: PieceEdits }>();
  private contact: number | null = null;
  private device = '';
  private loading: Promise<void> | null = null;
  private wasGone = false;
  private last: Promise<unknown> = Promise.resolve();
  private syncing = false;

  constructor(private readonly o: WebEditsOptions) {}

  /** Rejects while the database can't be opened, and tries again at the next call. */
  private ready(): Promise<void> {
    return (this.loading ??= this.load().then(() => {
      if (this.wasGone) this.o.onChange(); // the pieces were listed without his taps
      this.wasGone = false;
    }, (err) => {
      this.loading = null;
      this.wasGone = true;
      throw err;
    }));
  }

  private async load() {
    const { store } = this.o;
    const kept = await store.all('tap:');
    this.taps = kept.flatMap((t) => parseTap(JSON.stringify(t)) ?? []);
    this.bad = kept.length - this.taps.length;
    for (const s of (await store.all('score:')) as (Score & { piece: string })[]) this.scores.set(s.piece, s);
    this.contact = ((await store.get('edits.contact')) as number | undefined) ?? null;
    const known = await store.get('edits.device');
    this.device = typeof known === 'string' ? known : `tablet-${crypto.randomUUID().slice(0, 8)}`;
    if (known !== this.device) await store.put('edits.device', this.device);
  }

  /** The newer of the score in this build and the one that came in later. */
  private scoreOf(p: WebPiece): Score | null {
    const baked = p.built && { ...p.built, musicxml: p.musicxml };
    const came = this.scores.get(stemOf(p));
    if (!baked || !came) return came ?? baked ?? null;
    return came.manifest.master === baked.manifest.master && came.manifest.number < baked.manifest.number ? baked : came;
  }

  /** The pieces as the Score tab lists them: each score as built, with his own taps that aren't in it yet. */
  async list(): Promise<(Omit<WebPiece, 'built'> & { edits?: PieceEdits })[]> {
    await this.ready().catch(() => undefined);
    return this.o.pieces.map(({ built, ...piece }) => {
      const score = this.scoreOf({ ...piece, built });
      if (!score) return piece;
      const stem = stemOf(piece);
      const own = this.taps.filter((t) => t.piece === stem);
      const from = [score.tag, ...own.map((t) => t.id)].join();
      let shown = this.drawn.get(stem);
      if (shown?.from !== from) {
        shown = { from, ...withOwnTaps(score.musicxml, score.manifest.notes, score.manifest, own, this.o.impl) };
        this.drawn.set(stem, shown);
      }
      const out = { ...piece, musicxml: shown.xml, edits: shown.edits };
      // "Verified by you" was said of the notes in this build.
      if (built && out.trust?.status === 'verified' && built.manifest.notes !== score.manifest.notes) delete out.trust;
      return out;
    });
  }

  /** Keep one tap: resolves once it is on the disk and has been read back; until then, try again with the same `as`. */
  add(piece: string, on: BuiltFrom, marks: Omit<TapMark, 'id'>[], as: TapName = { id: crypto.randomUUID(), made: Date.now() }): Promise<void> {
    this.order.came(as.id);
    const run = this.last.catch(() => undefined).then(async () => {
      await this.ready();
      const counter = this.order.counter(as.id, Math.max(0, ...this.taps.map((t) => t.counter)));
      const tap = newTap({ id: as.id, piece, device: this.device, counter, made: as.made }, on, marks);
      await this.o.store.put(`tap:${tap.id}`, tap);
      if (JSON.stringify(await this.o.store.get(`tap:${tap.id}`)) !== JSON.stringify(tap)) throw new Error('it did not come back as written');
      this.taps.push(tap);
      this.order.kept(as.id);
    });
    this.last = run;
    return run;
  }

  private unsent(): Tap[] {
    const got = new Set(this.o.pieces.flatMap((p) => this.scoreOf(p)?.manifest.got ?? []));
    return this.taps.filter((t) => !isTaken(t, got)).sort((a, b) => a.counter - b.counter);
  }

  async state(): Promise<CopyState> {
    const failed = await this.ready().then(() => false, () => true);
    const unsent = this.unsent();
    const back = await Promise.all(unsent.map((t) => this.o.store.get(`tap:${t.id}`).then((x) => parseTap(JSON.stringify(x) ?? '')?.id === t.id, () => false)));
    return {
      device: 'tablet',
      unsent: unsent.reduce((n, t) => n + t.marks.length, 0) + this.bad,
      oldest: unsent.length ? Math.min(...unsent.map((t) => t.made)) : null,
      contact: this.contact,
      readBack: !failed && !this.bad && back.every(Boolean),
    };
  }

  /** `leave`: scores not to send, by the tag they have there. */
  private async ask(taps: Tap[], leave: Record<string, string>): Promise<Reply> {
    // Elsewhere another computer may have this address: nothing of his goes out before Solace has answered.
    const { at } = await this.post({ taps: [], have: {}, hello: crypto.randomUUID() });
    const have = Object.fromEntries(this.o.pieces.flatMap((p) => (p.built ? [[stemOf(p), this.scoreOf(p)?.tag ?? '']] : [])));
    return this.post({ at, taps, have: { ...have, ...leave } }); // `at`: from this message, and no older one, Solace learns our clock
  }

  private async post(message: object): Promise<Reply> {
    const body = JSON.stringify({ now: Date.now(), ...message });
    const sign = await signer(this.o.key);
    const signed = await sign('tablet', body);
    const stop = new AbortController();
    const timer = setTimeout(() => stop.abort(), GIVE_UP_MS);
    try {
      // Plain text without headers of our own: the browser then sends it straight away, like the beacon's.
      const reply = await fetch(this.o.url, { method: 'POST', body: `${signed}\n${body}`, signal: stop.signal });
      const said = await reply.text();
      const cut = said.indexOf('\n');
      if (!reply.ok || said.slice(0, cut) !== await sign('solace', signed, said.slice(cut + 1))) throw new Error(`not Solace (${reply.status})`);
      return JSON.parse(said.slice(cut + 1)) as Reply;
    } finally {
      clearTimeout(timer);
    }
  }

  /** Once to Solace and back; false when it can't be reached, or he is playing. Nothing is lost either way. */
  async sync(): Promise<boolean> {
    if (this.syncing || !this.o.paused()) return false;
    this.syncing = true;
    let changed = false;
    const failed: Record<string, string> = {};
    try {
      await this.ready();
      const left = this.unsent();
      let more = true;
      while (more) {
        const reply = await this.ask(left.splice(0, TAPS_AT_ONCE), failed);
        for (const { piece, tag, manifest, musicxml } of reply.pieces) {
          try {
            if (!isScoreXml(musicxml)) throw new Error('not a score');
            const score = { piece, tag, manifest, musicxml };
            await this.o.store.put(`score:${piece}`, score);
            this.scores.set(piece, score);
            changed = true;
          } catch (err) { // the others and his taps go on; this one is asked for again next time
            failed[piece] = tag;
            console.warn(`[edits] the score of ${piece} can't be kept:`, (err as Error).message);
          }
        }
        if (reply.contact !== null && reply.contact !== this.contact) {
          this.contact = reply.contact;
          await this.o.store.put('edits.contact', reply.contact).catch(() => undefined); // known until the page closes
        }
        more = left.length > 0 || (reply.more && reply.pieces.length > 0);
        if (more && !this.o.paused()) return false; // he plays again: the rest at the next pause
      }
      return !Object.keys(failed).length;
    } catch (err) {
      console.info('[edits] not brought to Solace now:', (err as Error).message);
      return false;
    } finally {
      this.syncing = false;
      if (changed) this.o.onChange();
    }
  }
}

const MINUTE = 60_000;

/** Every minute while he looks at it, soon after a tap or on coming back, and every five away from home. */
export function keepInStep(edits: WebEdits): () => void {
  let failures = 0;
  let timer = 0;
  const later = (ms: number) => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      if (document.visibilityState !== 'visible') return later(MINUTE);
      void edits.sync().then((ok) => {
        failures = ok ? 0 : failures + 1;
        later(failures >= 3 ? 5 * MINUTE : MINUTE);
      });
    }, ms);
  };
  document.addEventListener('visibilitychange', () => document.visibilityState === 'visible' && later(2000));
  later(3000);
  return () => later(2000);
}
