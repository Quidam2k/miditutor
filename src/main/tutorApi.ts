import * as http from 'node:http';
import * as crypto from 'node:crypto';
import * as fs from 'node:fs';
import * as path from 'node:path';
import { GestureTracker, checkChord, type Gesture } from '../shared/music';
import type { RecordingStatus, TakeEvent } from './recorder';
import type { InviteState } from './invite';
import { rollup, type DayLog, type Rollup } from '../shared/practiceRollup';
import { MAX_SPOT_BARS } from '../renderer/engine/TroubleSpots';

export type TaskResult = {
  verdict: 'correct' | 'wrong' | 'incomplete';
  missing: string[];
  extra: string[];
  played: number[];
  names: string[];
  gestureId: number;
  at: number;
};

export type Task = {
  id: number;
  kind: 'chord';
  label: string;
  notes: string[];
  createdAt: number;
  /** Latest graded attempt (once 'correct', grading stops). */
  result: TaskResult | null;
  /** Every graded attempt, oldest first, so a persona can tell first-try from shaky. */
  attempts: TaskResult[];
};

export type RendererCommand =
  | { type: 'task'; task: Task }
  | { type: 'clear-task' }
  | { type: 'piece'; title: string; musicxml: string; photo?: string }
  | { type: 'inject'; kind: 'noteon' | 'noteoff'; note: number; velocity: number }
  | { type: 'inject-pedal'; down: boolean }
  | { type: 'loop'; firstBar: number; lastBar: number; backwards?: boolean; outward?: boolean; by?: 'bar' | 'note' }
  | { type: 'clear-loop' }
  | { type: 'spot'; piece: string; firstBar: number; lastBar: number }
  | { type: 'recording'; status: RecordingStatus }
  | { type: 'render-take'; id: string; events: TakeEvent[]; durationMs: number }
  | { type: 'invite'; state: InviteState; error?: string }
  | { type: 'tablet-quiet'; on: boolean };

type NoteEvent = {
  kind: 'noteon' | 'noteoff';
  note: number;
  velocity: number;
  source: string;
  timestamp: number;
};

/**
 * Anything else the renderer reports for remote debugging (#9481): pedal changes,
 * what the score follower made of each key, loop/restart/piece changes.
 */
type FeedEvent = { kind: string; timestamp: number } & Record<string, unknown>;

type Waiter = {
  after: number;
  res: http.ServerResponse;
  timer: ReturnType<typeof setTimeout>;
};

class HttpError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
  }
}

export function loadOrCreateToken(dir: string): string {
  const file = path.join(dir, 'api-token');
  try {
    const token = fs.readFileSync(file, 'utf8').trim();
    if (token) return token;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
  }
  fs.mkdirSync(dir, { recursive: true });
  const token = crypto.randomBytes(32).toString('hex');
  fs.writeFileSync(file, token, { mode: 0o600 });
  return token;
}

export class TutorApi {
  private readonly tracker = new GestureTracker();
  private readonly now: () => number;
  private server: http.Server | null = null;
  private starting: Promise<number> | null = null;
  private interval: ReturnType<typeof setInterval> | null = null;
  private readonly timers = new Set<ReturnType<typeof setTimeout>>();
  private readonly waiters = new Set<Waiter>();
  private readonly events: ((NoteEvent | FeedEvent) & { seq: number })[] = [];
  private wrongTimes: number[] = [];
  private lastBurstShot = 0;
  private readonly gestures: Gesture[] = [];
  private eventSeq = 0;
  private lastGestureId = 0;
  private taskId = 0;
  private task: Task | null = null;
  private screen: Record<string, unknown> = {};
  private device: { connected: boolean; name: string | null; midiEnabled?: boolean; error?: string | null } = { connected: false, name: null };
  // The window reports its device on mount, so this flips once it can hear notes.
  private rendererConnected = false;

  constructor(private readonly opts: {
    port: number;
    host?: string;
    token: string;
    allowInject: boolean;
    sendToRenderer: (cmd: RendererCommand) => void;
    now?: () => number;
    /** PNG of the window, for GET /screenshot. */
    capture?: () => Promise<Buffer>;
    /** Keep a pushed score as a file in the Pieces folder, so it survives a restart. */
    savePiece?: (title: string, musicxml: string) => void;
    /** Append-only on-box log folder: one JSONL file a day, plus wrong-burst screenshots. */
    logDir?: string;
    /** Take recorder (#9574): POST /record and `recording` in /state. */
    recorder?: { status(): unknown; start(): unknown; stop(): Promise<string> };
    /** "Bring in the tutor" (#5154): `invite` and `lastNoteAt` in /state, which Pantheon polls. */
    invite?: { state(): InviteState; readonly lastNoteAt: number | null };
    /** #5154: whether Roland notes bring the tutor in on this box (/state autoInvite). */
    autoInvite?: () => boolean;
    /** #5522: `keepAwake` in /state = the display-sleep blocker is held right now. */
    keepAwake?: { readonly held: boolean };
    /** #6112: GET /notebook, the lesson notebook, read only on request (never pushed to the tutor). */
    notebook?: () => Promise<unknown>;
  }) {
    this.now = opts.now ?? Date.now;
  }

  start(): Promise<number> {
    if (this.starting) return this.starting;
    const address = this.server?.address();
    if (address && typeof address === 'object') return Promise.resolve(address.port);
    const server = http.createServer((req, res) => {
      void this.handle(req, res).catch((error: unknown) => {
        this.reply(res, error instanceof HttpError ? error.status : 500, {
          error: error instanceof HttpError ? error.message : 'Internal server error',
        });
      });
    });
    this.server = server;
    // Keep server errors from becoming uncaught process errors.
    server.on('error', (err) => console.error('[tutor-api]', err.message));
    const pending = new Promise<number>((resolve, reject) => {
      const failed = (error: Error) => {
        if (this.server === server) this.server = null;
        reject(error);
      };
      server.once('error', failed);
      server.listen(this.opts.port, this.opts.host ?? '127.0.0.1', () => {
        server.removeListener('error', failed);
        const bound = server.address();
        if (!bound || typeof bound === 'string') return reject(new Error('No bound port'));
        this.interval = setInterval(() => {
          try {
            const gesture = this.tracker.tick(this.now());
            if (gesture) this.completeGesture(gesture);
          } catch {
            // Tracker or renderer failures must not escape the timer callback.
          }
        }, 25);
        this.interval.unref();
        resolve(bound.port);
      });
    });
    this.starting = pending.finally(() => { this.starting = null; });
    return this.starting;
  }

  async stop(): Promise<void> {
    if (this.starting) await this.starting.catch(() => undefined);
    if (this.interval) clearInterval(this.interval);
    this.interval = null;
    for (const timer of this.timers) clearTimeout(timer);
    this.timers.clear();
    for (const waiter of this.waiters) this.finishWaiter(waiter, true);
    const server = this.server;
    this.server = null;
    if (server) await new Promise<void>((resolve) => { server.close(() => resolve()); });
  }

  onNote(ev: NoteEvent): void {
    this.record(ev);
    if (ev.kind === 'noteon') this.tracker.noteOn(ev.note, this.now());
    else this.tracker.noteOff(ev.note, this.now());
  }

  onEvent(ev: FeedEvent): void {
    if (!ev || typeof ev.kind !== 'string' || ev.kind === 'noteon' || ev.kind === 'noteoff') return;
    this.record({ ...ev, timestamp: typeof ev.timestamp === 'number' ? ev.timestamp : this.now() });
    if (ev.kind === 'follow' && ev.result === 'wrong') this.noteWrong();
  }

  private record(ev: NoteEvent | FeedEvent): void {
    const entry = { ...ev, seq: ++this.eventSeq };
    this.events.push(entry);
    if (this.events.length > 2000) this.events.shift();
    this.appendLog(entry);
  }

  private logFile(day = new Date(this.now())): string | null {
    if (!this.opts.logDir) return null;
    const d = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}`;
    return path.join(this.opts.logDir, `${d}.jsonl`);
  }

  /** #5657 (f): the practice roll-up over the last `days` day logs (today included). */
  practiceRollup(days = 7): Rollup {
    const logs: DayLog[] = [];
    for (let back = days - 1; back >= 0; back--) {
      const day = new Date(this.now());
      day.setDate(day.getDate() - back); // calendar days, so a DST change can't skip one
      const file = this.logFile(day);
      if (!file) break;
      try {
        const entries = fs.readFileSync(file, 'utf8').split(/\r?\n/).filter(Boolean).flatMap((l) => {
          try { return [JSON.parse(l) as unknown]; } catch { return []; }
        });
        logs.push({ date: path.basename(file, '.jsonl'), entries });
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
      }
    }
    return rollup(logs);
  }

  private appendLog(entry: unknown): void {
    const file = this.logFile();
    if (!file) return;
    try {
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.appendFileSync(file, JSON.stringify(entry) + '\n');
    } catch (error) {
      console.warn('[tutor-api] log append failed:', (error as Error).message);
    }
  }

  // Three wrong notes inside 5 s saves a screenshot next to the log (at most one per 30 s).
  private noteWrong(): void {
    const now = this.now();
    this.wrongTimes = [...this.wrongTimes.filter((t) => now - t < 5000), now];
    if (this.wrongTimes.length < 3 || now - this.lastBurstShot < 30000) return;
    const { capture, logDir } = this.opts;
    if (!capture || !logDir) return;
    this.lastBurstShot = now;
    const file = path.join(logDir, `wrong-burst-${now}.png`);
    capture()
      .then((png) => {
        fs.mkdirSync(logDir, { recursive: true });
        fs.writeFileSync(file, png);
        this.record({ kind: 'screenshot', reason: 'wrong-burst', file: path.basename(file), timestamp: now });
      })
      .catch((error: unknown) => console.warn('[tutor-api] burst screenshot failed:', (error as Error).message));
  }

  onRendererState(s: Record<string, unknown>): void {
    this.screen = { ...this.screen, ...s };
  }

  onDevice(d: { connected: boolean; name: string | null; midiEnabled?: boolean; error?: string | null }): void {
    this.device = { ...d };
    this.rendererConnected = true;
  }

  private completeGesture(gesture: Gesture): void {
    this.gestures.push(gesture);
    if (this.gestures.length > 500) this.gestures.shift();
    this.lastGestureId = gesture.id;
    try {
      const task = this.task;
      if (task && task.result?.verdict !== 'correct') {
        const result: TaskResult = {
          ...checkChord(task.notes, gesture.notes),
          played: [...gesture.notes],
          names: [...gesture.names],
          gestureId: gesture.id,
          at: this.now(),
        };
        this.task = { ...task, result, attempts: [...task.attempts, result] };
        this.opts.sendToRenderer({ type: 'task', task: this.task });
      }
    } finally {
      for (const waiter of this.waiters) this.finishWaiter(waiter, false);
    }
  }

  private finishWaiter(waiter: Waiter, timedOut: boolean): void {
    const gesture = timedOut ? null : this.gestures.find((g) => g.id > waiter.after);
    if (!timedOut && !gesture) return;
    clearTimeout(waiter.timer);
    this.waiters.delete(waiter);
    this.reply(waiter.res, 200, { gesture: gesture ?? null, task: this.task, timedOut });
  }

  private reply(res: http.ServerResponse, status: number, value: unknown): void {
    if (res.destroyed || res.writableEnded) return;
    const body = JSON.stringify(value);
    res.writeHead(status, { 'Content-Type': 'application/json' });
    res.end(body);
  }

  private number(url: URL, key: string, fallback: number, max = Infinity, min = 0): number {
    const raw = url.searchParams.get(key);
    if (raw === null) return fallback;
    const value = Number(raw);
    if (!raw.trim() || !Number.isSafeInteger(value) || value < min) {
      throw new HttpError(400, `Invalid ${key}`);
    }
    return Math.min(value, max);
  }

  private body(req: http.IncomingMessage): Promise<Record<string, unknown>> {
    return new Promise((resolve, reject) => {
      const chunks: Buffer[] = [];
      let size = 0;
      let exceeded = false;
      req.on('data', (chunk: Buffer) => {
        size += chunk.length;
        if (size > 5 * 1024 * 1024) {
          if (!exceeded) reject(new HttpError(413, 'Body too large'));
          exceeded = true;
          chunks.length = 0;
        } else if (!exceeded) chunks.push(chunk);
      });
      req.on('error', reject);
      req.on('aborted', () => reject(new HttpError(400, 'Request aborted')));
      req.on('end', () => {
        if (exceeded) return;
        try {
          const value: unknown = JSON.parse(Buffer.concat(chunks).toString('utf8'));
          if (!value || typeof value !== 'object' || Array.isArray(value)) {
            throw new Error('Expected an object');
          }
          resolve(value as Record<string, unknown>);
        } catch {
          reject(new HttpError(400, 'Bad JSON'));
        }
      });
    });
  }

  private async handle(req: http.IncomingMessage, res: http.ServerResponse): Promise<void> {
    const auth = req.headers.authorization ?? '';
    const supplied = Buffer.from(auth.startsWith('Bearer ') ? auth.slice(7) : '');
    const expected = Buffer.from(this.opts.token);
    if (!auth.startsWith('Bearer ') || supplied.length !== expected.length ||
        !crypto.timingSafeEqual(supplied, expected)) {
      throw new HttpError(401, 'Unauthorized');
    }
    const url = new URL(req.url ?? '/', 'http://localhost');
    const route = `${req.method} ${url.pathname}`;
    const send = (value: unknown) => this.reply(res, 200, value);
    if (route === 'GET /state') {
      send({ ok: true, rendererConnected: this.rendererConnected, device: this.device,
        screen: this.screen, task: this.task,
        lastGestureId: this.lastGestureId, eventSeq: this.eventSeq,
        injectEnabled: this.opts.allowInject, recording: this.opts.recorder?.status() ?? null,
        invite: this.opts.invite?.state() ?? null, lastNoteAt: this.opts.invite?.lastNoteAt ?? null,
        autoInvite: this.opts.autoInvite?.() ?? false,
        keepAwake: this.opts.keepAwake?.held ?? null });
    } else if (route === 'GET /notebook') {
      send({ notes: this.opts.notebook ? await this.opts.notebook() : [] });
    } else if (route === 'GET /events' || route === 'GET /gestures') {
      const since = this.number(url, 'since', 0);
      const limit = this.number(url, 'limit', 200, 2000, 1);
      send(route === 'GET /events'
        ? { events: this.events.filter((e) => e.seq > since).slice(-limit), lastSeq: this.eventSeq }
        : { gestures: this.gestures.filter((g) => g.id > since).slice(-limit), lastId: this.lastGestureId });
    } else if (route === 'GET /gestures/next') {
      const after = this.number(url, 'after', this.lastGestureId);
      const timeout = this.number(url, 'timeoutMs', 30000, 120000);
      const gesture = this.gestures.find((g) => g.id > after);
      if (gesture) return send({ gesture, task: this.task, timedOut: false });
      const waiter: Waiter = { after, res,
        timer: setTimeout(() => this.finishWaiter(waiter, true), timeout) };
      waiter.timer.unref();
      this.waiters.add(waiter);
      res.once('close', () => {
        if (!res.writableFinished) {
          clearTimeout(waiter.timer);
          this.waiters.delete(waiter);
        }
      });
    } else if (route === 'GET /log') {
      // The on-box log for one day (default today), last `tail` lines.
      const day = url.searchParams.get('date');
      if (day !== null && !/^\d{4}-\d{2}-\d{2}$/.test(day)) throw new HttpError(400, 'Invalid date');
      const tail = this.number(url, 'tail', 500, 20000, 1);
      const file = day && this.opts.logDir ? path.join(this.opts.logDir, `${day}.jsonl`) : this.logFile();
      if (!file) throw new HttpError(404, 'Not found');
      let lines: string[] = [];
      try {
        lines = fs.readFileSync(file, 'utf8').split('\n').filter(Boolean);
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
      }
      send({ file: path.basename(file), total: lines.length,
        entries: lines.slice(-tail).map((l) => { try { return JSON.parse(l); } catch { return { raw: l }; } }) });
    } else if (route === 'GET /rollup') {
      // Where he keeps missing: worst bars and fingers per piece, over the last `days` (default 7).
      send(this.practiceRollup(this.number(url, 'days', 7, 90, 1)));
    } else if (route === 'POST /loop') {
      const { firstBar, lastBar, backwards, outward, by } = await this.body(req);
      if (!Number.isSafeInteger(firstBar) || !Number.isSafeInteger(lastBar) ||
          (firstBar as number) < 1 || (lastBar as number) < 1) {
        throw new HttpError(400, 'Expected firstBar and lastBar (1-based bar numbers)');
      }
      if (by !== undefined && ((by !== 'bar' && by !== 'note') || outward !== true)) {
        throw new HttpError(400, 'by must be "bar" or "note", together with outward: true');
      }
      // by (#8585): "note" grows it one note on each side at a time, from the widest leap in the loop.
      // backwards (#10133): Build backwards on that loop, starting on its last bar.
      // outward (#6371): Build outward from that loop toward the smallest starred span around it.
      this.opts.sendToRenderer({ type: 'loop', firstBar: firstBar as number, lastBar: lastBar as number,
        ...(backwards === true ? { backwards: true } : {}), ...(outward === true ? { outward: true } : {}), ...(by === 'note' ? { by } : {}) });
      send({ ok: true });
    } else if (route === 'POST /spots') {
      // #8584: a trouble spot on the piece he has open, as his "+ Add" button does. `piece` is its title
      // as /state shows it, so a spot meant for one piece can't land on another.
      const { piece, firstBar, lastBar } = await this.body(req);
      const first = firstBar as number;
      const last = lastBar as number;
      if (typeof piece !== 'string' || !Number.isSafeInteger(first) || !Number.isSafeInteger(last) ||
          first < 1 || last < first || last - first >= MAX_SPOT_BARS) {
        throw new HttpError(400, `Expected piece (its title), firstBar and lastBar (1-based, at most ${MAX_SPOT_BARS} bars)`);
      }
      if (this.screen.status !== 'ready' || this.screen.piece !== piece) throw new HttpError(409, 'That piece is not open on the Score tab');
      const bars = this.screen.bars as { first: number; last: number } | null | undefined;
      if (!bars || first < bars.first || last > bars.last) {
        throw new HttpError(400, bars ? `This piece has bars ${bars.first} to ${bars.last}` : 'This piece has no bars yet');
      }
      this.opts.sendToRenderer({ type: 'spot', piece, firstBar: first, lastBar: last });
      send({ ok: true });
    } else if (route === 'DELETE /loop') {
      this.opts.sendToRenderer({ type: 'clear-loop' });
      send({ ok: true });
    } else if (route === 'POST /record') {
      // Start or stop a take. Stop answers once the mp4 is saved, with its path.
      const recorder = this.opts.recorder;
      if (!recorder) throw new HttpError(404, 'Not found');
      const { action } = await this.body(req);
      if (action === 'start') {
        try {
          recorder.start();
        } catch (error) {
          throw new HttpError(409, (error as Error).message);
        }
        send({ ok: true, recording: recorder.status() });
      } else if (action === 'stop') {
        let file: string;
        try {
          file = await recorder.stop();
        } catch (error) {
          throw new HttpError(409, (error as Error).message);
        }
        send({ ok: true, path: file, recording: recorder.status() });
      } else {
        throw new HttpError(400, 'Expected action "start" or "stop"');
      }
    } else if (route === 'GET /screenshot') {
      if (!this.opts.capture) throw new HttpError(404, 'Not found');
      const png = await this.opts.capture();
      if (!res.destroyed && !res.writableEnded) {
        res.writeHead(200, { 'Content-Type': 'image/png' });
        res.end(png);
      }
    } else if (route === 'GET /task') {
      send({ task: this.task, lastGestureId: this.lastGestureId });
    } else if (route === 'DELETE /task') {
      this.task = null;
      this.opts.sendToRenderer({ type: 'clear-task' });
      send({ ok: true });
    } else if (route === 'POST /task') {
      const { label, notes } = await this.body(req);
      if (typeof label !== 'string' || !label.trim() || !Array.isArray(notes) ||
          notes.length < 1 || notes.length > 8 || !notes.every((n) => typeof n === 'string')) {
        throw new HttpError(400, 'Expected a non-empty label and 1..8 note strings');
      }
      this.task = { id: ++this.taskId, kind: 'chord', label, notes: [...notes],
        createdAt: this.now(), result: null, attempts: [] };
      this.opts.sendToRenderer({ type: 'task', task: this.task });
      send({ task: this.task });
    } else if (route === 'POST /piece') {
      const { title, musicxml, photo } = await this.body(req);
      const hasScore = typeof musicxml === 'string' &&
        (musicxml.includes('<score-partwise') || musicxml.includes('<score-timewise'));
      const hasPhoto = typeof photo === 'string' && /^data:image\/(png|jpeg|webp|gif);base64,/.test(photo);
      // A photo alone is a piece too: OMR has not read it (yet), but the photo still shows.
      if (typeof title !== 'string' || (musicxml !== undefined && !hasScore) ||
          (photo !== undefined && !hasPhoto) || (!hasScore && !hasPhoto)) {
        throw new HttpError(400, 'Invalid piece');
      }
      this.opts.sendToRenderer({ type: 'piece', title,
        musicxml: typeof musicxml === 'string' ? musicxml : '',
        ...(hasPhoto ? { photo } : {}) });
      if (hasScore) this.opts.savePiece?.(title, musicxml);
      send({ ok: true });
    } else if (route === 'POST /inject') {
      if (!this.opts.allowInject) throw new HttpError(404, 'Not found');
      const { notes, kind = 'chord', holdMs = 300, spreadMs = 10, velocity = 80 } = await this.body(req);
      if (!Array.isArray(notes) || !notes.length ||
          !notes.every((n) => typeof n === 'number' && Number.isInteger(n) && n >= 0 && n <= 127) ||
          !['chord', 'noteon', 'noteoff'].includes(String(kind)) ||
          typeof velocity !== 'number' || !Number.isInteger(velocity) || velocity < 0 || velocity > 127 ||
          typeof holdMs !== 'number' || !Number.isFinite(holdMs) || holdMs < 0 ||
          typeof spreadMs !== 'number' || !Number.isFinite(spreadMs) || spreadMs < 0 ||
          holdMs + (notes.length - 1) * spreadMs > 2147483647) {
        throw new HttpError(400, 'Invalid injection');
      }
      notes.forEach((note: number, index: number) => {
        const emit = (eventKind: 'noteon' | 'noteoff', delay: number) => {
          const command: RendererCommand = { type: 'inject', kind: eventKind, note, velocity };
          if (delay === 0) return this.opts.sendToRenderer(command);
          const timer = setTimeout(() => {
            this.timers.delete(timer);
            try { this.opts.sendToRenderer(command); } catch { /* Keep timer failures contained. */ }
          }, delay);
          timer.unref();
          this.timers.add(timer);
        };
        if (kind === 'chord') {
          emit('noteon', index * spreadMs);
          emit('noteoff', index * spreadMs + holdMs);
        } else {
          emit(kind as 'noteon' | 'noteoff', 0);
        }
      });
      send({ ok: true, label: 'INJECTED - not a real MIDI device' });
    } else if (route === 'POST /inject-pedal') {
      // The sustain pedal (CC64), for tests of the Notes "Eyes up: Pedal" mode.
      if (!this.opts.allowInject) throw new HttpError(404, 'Not found');
      const { down } = await this.body(req);
      if (typeof down !== 'boolean') throw new HttpError(400, 'Invalid injection');
      this.opts.sendToRenderer({ type: 'inject-pedal', down });
      send({ ok: true, label: 'INJECTED - not a real MIDI device' });
    } else {
      throw new HttpError(404, 'Not found');
    }
  }
}
