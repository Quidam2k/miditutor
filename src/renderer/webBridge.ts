// The tablet copy (#7132): the renderer opened straight from the Fire tablet's storage in
// Chrome, with no Electron and no preload. This stands in for window.tutorBridge there.
// His pieces, homework and lesson notes are baked into pieces.js at build time
// (scripts/build_web.ts), so it works with no network. Practice records live in this
// browser's localStorage. Fingers and ties are kept here and brought home (webEdits.ts, #8543) once
// that is switched on. The rest that writes to his pieces folder (mixes, binder print, recorder, the
// tutor invite) is left out: the app already hides or explains those when the bridge has no such call. Scan review works offline (#8260).
import { addedAt, homeworkFiles } from '../shared/pieceList';
import { useMidiStore } from './store/useMidiStore';
import { WebEdits, keepInStep, type Store, type WebPiece } from './webEdits';
import { foldReview, type Layout, type MarkCheck, type ReviewEvent } from '../shared/review';

export type Baked = {
  builtAt?: string;
  pieces?: unknown[];
  homework?: unknown;
  notebook?: unknown[];
  added?: unknown; // added.json (#8269)
  beacon?: string; // status beacon URL on the home LAN (#7132), baked at build time
  editsKey?: string; // #8543: only in a build made after it was switched on
  review?: Record<string, { sha: string; layout: Layout; events: ReviewEvent[]; trust: unknown }>; // #8260
};

declare global {
  interface Window {
    __TUTOR_WEB__?: Baked;
    __TUTOR_WEB_NOTES__?: unknown[];
    __TUTOR_WEB_NOTE_COUNT__?: number;
    __TUTOR_WEB_SCREEN__?: { measure?: number; remaining?: string[]; status?: string; wrongCount?: number };
  }
}

const KEY = 'miditutor.web.';

function load(name: string): unknown {
  try {
    const raw = localStorage.getItem(KEY + name);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function save(name: string, value: unknown): void {
  try {
    localStorage.setItem(KEY + name, JSON.stringify(value));
  } catch (err) {
    console.warn(`[web] could not keep ${name}:`, err);
  }
}

/** A MusicXML file picked from the tablet's storage (.mxl zips are not read here). */
function pickFile(): Promise<{ title: string; musicxml: string } | null> {
  return new Promise((resolve) => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.musicxml,.xml';
    input.onchange = () => {
      const file = input.files?.[0];
      if (!file) return resolve(null);
      void file.text().then(
        (musicxml) => resolve({ title: file.name.replace(/\.(musicxml|xml)$/i, ''), musicxml }),
        () => resolve(null),
      );
    };
    input.click();
  });
}

// ---- Scan review offline (#8260) ----
// The tablet is a third mirror, like Pinocchio: what he does in Review goes to an outbox here
// (localStorage), in the same lines Pinocchio's outbox.jsonl holds, and scripts/tablet_review_pull.py
// carries them to Pinocchio's outbox once he's home; the desk takes them in from there. The
// vision re-check, Accept and proposal pictures need Solace, so they say so.

type BakedReview = { sha: string; layout: Layout; events: ReviewEvent[]; trust: unknown };
type OutboxLine = ReviewEvent & { slug: string; sent?: boolean };

const OUTBOX = 'reviewOutbox';
const REVIEW_KINDS = new Set(['mark', 'confirm_system', 'review_done', 'reject', 'withdraw']);
const NEEDS_HOME = "Needs home: Solace does this once you're back and the tablet's review is sent home.";
const WAITING = "Checked at home: Solace looks at it once the tablet's review is sent home.";

// Chrome 111 on the Fire writes localStorage to disk late (rate-limited): a force-close lost 30 s
// of writes on 12/17. IndexedDB is on disk when its transaction completes, so the outbox is kept
// there too and merged back into localStorage (where tablet_review_pull.py reads it) at load.
let database: Promise<IDBDatabase> | null = null;
const openDatabase = () => (database ??= new Promise<IDBDatabase>((resolve, reject) => {
  const open = indexedDB.open('miditutor-web', 1);
  open.onupgradeneeded = () => open.result.createObjectStore('kv');
  open.onerror = () => reject(open.error ?? new Error('no database'));
  open.onsuccess = () => {
    open.result.onclose = () => (database = null); // Chrome may close it: opened again at the next call
    resolve(open.result);
  };
}).catch((err) => {
  database = null; // tried again at the next call
  throw err;
}));

async function onDisk<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await openDatabase();
  return new Promise((resolve, reject) => {
    const tx = db.transaction('kv', mode, { durability: 'strict' });
    const req = run(tx.objectStore('kv'));
    tx.oncomplete = () => resolve(req.result);
    tx.onerror = tx.onabort = () => reject(tx.error ?? new Error('the tablet could not keep it'));
  });
}

const idb = <T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>): Promise<T | undefined> =>
  onDisk(mode, run).catch(() => undefined);

const editStore: Store = {
  get: (key) => onDisk('readonly', (s) => s.get(key)),
  all: (prefix) => onDisk('readonly', (s) => s.getAll(IDBKeyRange.bound(prefix, `${prefix}\uffff`))),
  put: (key, value) => onDisk('readwrite', (s) => s.put(value, key)).then(() => undefined),
};

const keepOutbox = (lines: OutboxLine[]) => idb('readwrite', (s) => s.put(lines, OUTBOX));

/** Union of both copies by id; a line sent in either copy stays sent. */
export function mergeOutbox(a: OutboxLine[], b: OutboxLine[]): OutboxLine[] {
  const byId = new Map<string, OutboxLine>();
  for (const line of [...a, ...b]) {
    const had = byId.get(line.id);
    byId.set(line.id, had ? { ...had, sent: had.sent || line.sent || undefined } : line);
  }
  return [...byId.values()].sort((x, y) => x.ts - y.ts);
}

async function restoreOutbox(): Promise<void> {
  const kept = await idb<OutboxLine[]>('readonly', (s) => s.get(OUTBOX));
  const merged = mergeOutbox(outbox(), Array.isArray(kept) ? kept : []);
  if (merged.length) {
    save(OUTBOX, merged);
    await keepOutbox(merged);
  }
}

const outbox = (): OutboxLine[] => {
  const lines = load(OUTBOX);
  return Array.isArray(lines) ? (lines as OutboxLine[]) : [];
};

/** One piece's crops at a time (crops/<slug>.js, loaded on demand), so the Fire never holds them all. */
let cropSlug = '';
let cropLoad: Promise<Record<string, string>> | null = null;
function cropsFor(slug: string): Promise<Record<string, string>> {
  if (cropSlug === slug && cropLoad) return cropLoad;
  const store = ((window as unknown as { __TUTOR_CROPS__?: Record<string, Record<string, string>> }).__TUTOR_CROPS__ ??= {});
  delete store[cropSlug];
  cropSlug = slug;
  cropLoad = new Promise((resolve, reject) => {
    const tag = document.createElement('script');
    tag.src = `crops/${slug}.js`;
    tag.onload = () => {
      tag.remove();
      const crops = store[slug];
      delete store[slug]; // the promise holds them now; the next piece drops it
      if (crops) resolve(crops);
      else reject(new Error(`no scan pictures for ${slug}`));
    };
    tag.onerror = () => {
      tag.remove();
      reject(new Error(`the scan pictures for ${slug} are not on the tablet`));
    };
    document.head.appendChild(tag);
  });
  cropLoad.catch(() => {
    if (cropSlug === slug) cropLoad = null; // try again next time
  });
  return cropLoad;
}

export function reviewBridge(baked: Baked) {
  const review = baked.review ?? {};
  const homework = homeworkFiles(baked.homework);
  const pieces = (baked.pieces ?? []) as { file: string; title: string; musicxml: string }[];

  const pieceOf = (slug: string) => {
    const r = review[slug];
    const score = pieces.find((p) => p.file === `${slug}.musicxml`);
    if (!score) throw new Error(`${slug} is not on the tablet`);
    // Typed from photos or imported from MIDI: nothing baked to compare it with, but it is still listed (#8266).
    if (!r) {
      const state = foldReview([], null, '');
      return { slug, title: score.title, musicxml: score.musicxml, sha: '', layout: null, events: [] as ReviewEvent[], state, checks: {} as Record<string, MarkCheck> };
    }
    // Baked events plus his own here; an id seen twice (sent home and baked back) counts once.
    const seen = new Set<string>();
    const events = [...r.events, ...outbox().filter((e) => e.slug === slug).map(({ slug: _s, sent: _t, ...e }) => e as ReviewEvent)]
      .filter((e) => !seen.has(e.id) && seen.add(e.id));
    const state = foldReview(events, r.layout, r.sha);
    const checks: Record<string, MarkCheck> = {};
    for (const mark of state.marks) if (mark.status === 'open') checks[mark.id] = { state: 'waiting', reason: WAITING };
    return { slug, title: score.title, musicxml: score.musicxml, sha: r.sha, layout: r.layout, events, state, checks };
  };

  const ready = restoreOutbox();
  return {
    reviewInfo: () => ready.then(() => (Object.keys(review).length ? { library: 'tablet' } : null)),
    reviewList: async () => ready.then(() =>
      [...new Set([...Object.keys(review), ...pieces.map((p) => p.file.replace(/\.musicxml$/, '')).filter((s) => /^[a-z0-9][a-z0-9-]*$/.test(s))])].flatMap((slug) => {
        try {
          const p = pieceOf(slug);
          return [{
            slug,
            file: `${slug}.musicxml`,
            title: p.title,
            trust: review[slug]?.trust ?? null,
            match: p.layout?.match ?? null,
            scan: p.layout !== null,
            systems: p.layout?.systems.length ?? 0,
            confirmed: Object.keys(p.state.confirmed).length,
            openMarks: p.state.marks.filter((m) => m.status === 'open').length,
            verified: p.state.verified,
            homework: homework.has(`${slug}.musicxml`),
            added: addedAt(baked.added, `${slug}.musicxml`),
          }];
        } catch {
          return [];
        }
      })),
    reviewPiece: async (slug: string) => ready.then(() => pieceOf(slug)),
    reviewCrop: async (slug: string, rel: string) => {
      const url = (await cropsFor(slug))[rel];
      if (!url) throw new Error(`no scan picture ${rel}`);
      return url;
    },
    reviewAppend: async (slug: string, input: Record<string, unknown>) => {
      if (typeof input.kind !== 'string' || !REVIEW_KINDS.has(input.kind)) throw new Error(`not an event he can add: ${String(input.kind)}`);
      const piece = pieceOf(slug);
      if (!piece.layout) throw new Error('there is no scan of this piece to review');
      const event = { ...input, id: crypto.randomUUID(), origin: 'pinocchio', ts: Date.now() } as ReviewEvent & { sha?: string; system?: number };
      // The desk's own rules (src/main/review.ts append), so nothing here is refused at home.
      if (event.kind === 'confirm_system') {
        if (!piece.layout.systems.some((s) => s.index === event.system && s.measures)) {
          throw new Error(`line ${event.system} can't be confirmed: the scan and the score don't line up there`);
        }
        event.sha = piece.sha;
      }
      if (event.kind === 'review_done') {
        if (piece.layout.score_sha256 !== piece.sha) throw new Error("the scan isn't lined up with this score yet");
        event.sha = piece.sha;
      }
      const lines = outbox();
      lines.push({ ...event, slug });
      localStorage.setItem(KEY + OUTBOX, JSON.stringify(lines)); // throws if full: he sees it, nothing is lost silently
      await keepOutbox(lines);
      return pieceOf(slug);
    },
    reviewAccept: () => Promise.reject(new Error(NEEDS_HOME)),
    reviewRecheck: () => Promise.reject(new Error(NEEDS_HOME)),
    reviewProposal: () => Promise.reject(new Error(NEEDS_HOME)),
  };
}

const PLAYED_MS = 5000; // no notes for this long: a good moment to send and to take in scores

/** #8543: fingers and ties on the tablet. Nothing at all in a build without the key. */
function editsBridge(baked: Baked, command: (cmd: { type: 'pieces-changed' }) => void) {
  if (!baked.editsKey || !baked.beacon) return {};
  const edits = new WebEdits({
    pieces: (baked.pieces ?? []) as WebPiece[],
    url: new URL('/tablet/sync', baked.beacon).href,
    key: baked.editsKey,
    store: editStore,
    paused: () => Date.now() - (useMidiStore.getState().noteLog[0]?.timestamp ?? 0) > PLAYED_MS,
    onChange: () => command({ type: 'pieces-changed' }),
  });
  const soon = keepInStep(edits);
  return {
    listPieces: () => edits.list() as Promise<never>,
    editMarks: (...tap: Parameters<WebEdits['add']>) => edits.add(...tap).then(soon),
    editState: () => edits.state(),
  };
}

function install(): void {
  if (window.tutorBridge) return; // the desk app's preload is here: leave it alone
  const baked = window.__TUTOR_WEB__ ?? {};
  const quiet = () => undefined;
  let command: (cmd: { type: 'pieces-changed' }) => void = quiet;
  // The last few notes, for a check over adb/DevTools that his keys reach the app.
  const notes: unknown[] = [];
  window.__TUTOR_WEB_NOTES__ = notes;
  window.tutorBridge = {
    note: (ev) => {
      notes.push(ev);
      window.__TUTOR_WEB_NOTE_COUNT__ = (window.__TUTOR_WEB_NOTE_COUNT__ ?? 0) + 1;
      if (notes.length > 20) notes.shift();
    },
    event: quiet,
    // The latest on-screen state (bar, what the cursor waits for), for the beacon (#8212).
    screen: (state) => {
      window.__TUTOR_WEB_SCREEN__ = state as Window['__TUTOR_WEB_SCREEN__'];
    },
    device: quiet,
    openPiece: pickFile,
    listPieces: () => Promise.resolve((baked.pieces ?? []) as never),
    getHomework: () => Promise.resolve((baked.homework ?? null) as never),
    getNotebook: () => Promise.resolve((baked.notebook ?? []) as never),
    // A fresh page load is never a patch relaunch, so force is always false.
    sessionLoad: () => Promise.resolve(((s) => (s ? { snapshot: s, force: false } : null))(load('session'))),
    sessionSave: (snapshot) => save('session', snapshot),
    noteStatsLoad: () => Promise.resolve(load('noteStats')),
    noteStatsSave: (record) => save('noteStats', record),
    controlUsageLoad: () => Promise.resolve(load('controlUsage')),
    controlUsageSave: (record) => save('controlUsage', record),
    onCommand: (cb) => {
      command = cb;
      return () => (command = quiet);
    },
    ...reviewBridge(baked),
    ...editsBridge(baked, (cmd) => command(cmd)),
  };
  // Ask Chrome to keep this page's storage (his practice records, the review outbox) under storage pressure.
  void navigator.storage?.persist?.().catch(() => undefined);
  console.info(`[web] tablet copy, ${baked.pieces?.length ?? 0} pieces baked ${baked.builtAt ?? '(no pieces.js)'}`);
}

if (import.meta.env.MODE === 'web') install();

export {};
