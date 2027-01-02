// Scan review on the desk (#9664): reads the OMR library directly
// (the local score library), keeps his marks as an append-only event log per
// piece, and writes "Verified by you" into trust.json. Enabled only when the
// app is started with --review-library=<dir> (or MIDITUTOR_REVIEW_LIBRARY).
// This process is the only writer of the event logs.
//
// Pinocchio (#9666) runs the same class as a mirror of the copy sync_pieces.sh and
// the desk's pushes keep in ~/MidiTutor Pieces: it never runs python or writes the
// logs; his actions go to review/outbox.jsonl, which the desk pulls over ssh every
// 2 minutes while it is open, then pushes the results back.
import { addedAt, homeworkFiles } from '../shared/pieceList';
import { execFile } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { Layout, MarkCheck, MarkState, Proposal, ReviewEvent, ReviewState, foldReview, markCheck } from '../shared/review';
import { isNoteMark } from '../shared/fingering';
import { pieceTitle } from '../shared/pieceFiles';
import { contentSha256 } from './contentSha';
import { FingeringEvent, Sent, notApplied, onlyOnMac, todo } from './keepEdits';
import { isPieceStem } from './scoreFiles';

export interface ReviewConfig {
  library: string;
  python: string;
  scripts: string;
  /** Folder inside a private git repo that backup_review.py mirrors his work into; none -> no backup. */
  backup?: string;
  /** Pinocchio's copy: his actions go to the outbox for the desk to pull. */
  mirror?: boolean;
  /**
   * #9039: a copy that may not change scores (Athena, copy.json practiceOnly): marks, confirms and
   * review-done travel; fingering and accepting a fix are refused (one editable copy, #8543).
   */
  practiceOnly?: boolean;
  /** The "MidiTutor Review" shortcut (--start-review): open on the Review tab (#8269). */
  startHere?: boolean;
  /** Desk only: the ssh destination whose outbox it pulls (and pushes results to). */
  pinocchio?: string;
}

/** Pinocchio's score is not the one we read: nothing was replaced. */
export class ScoreChanged extends Error {}

/** The desk's link to Pinocchio's copy of the review (ssh in the app; a fake in tests). */
export interface Remote {
  /** Every line in Pinocchio's review/outbox.jsonl ('' when there is none); rejects when it can't be read. */
  outbox(): Promise<string>;
  /** Pinocchio's copy of a score; null when it has none. Rejects when it can't be read. */
  readScore(slug: string): Promise<Buffer | null>;
  /** Put `score` in place of `was` (null: none there), keeping a dated copy; ScoreChanged, changing nothing, if it is no longer `was` (#8535). */
  replaceScore(slug: string, score: Buffer, was: Buffer | null): Promise<void>;
  /** Copy these library-relative files and folders to the same place in Pinocchio's copy. Never a score: replaceScore. */
  push(rels: string[]): Promise<void>;
}

/** Runs ssh or scp; the error carries the exit code. */
type Run = (cmd: string, args: string[]) => Promise<Buffer>;

const runRemote: Run = (cmd, args) => new Promise((resolve, reject) => {
  execFile(cmd, ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', ...args],
    { windowsHide: true, maxBuffer: 16 * 1024 * 1024, timeout: 5 * 60_000, encoding: 'buffer' },
    (err, stdout, stderr) => (err
      ? reject(Object.assign(new Error(`${cmd}: ${stderr.toString().trim() || err.message}`), { code: err.code }))
      : resolve(stdout)));
});

/** --name=value from argv, else the env var, else undefined. */
const option = (argv: string[], name: string, env: string): string | undefined =>
  argv.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3) || process.env[env] || undefined;

export function reviewConfig(argv: string[], appPath: string): ReviewConfig | null {
  const library = option(argv, 'review-library', 'MIDITUTOR_REVIEW_LIBRARY');
  if (!library) return null;
  return {
    library,
    python: option(argv, 'review-python', 'MIDITUTOR_REVIEW_PYTHON') ?? path.join(appPath, '.venv', 'Scripts', 'python.exe'),
    scripts: option(argv, 'review-scripts', 'MIDITUTOR_REVIEW_SCRIPTS') ?? path.join(appPath, 'scripts'),
    backup: option(argv, 'review-backup', 'MIDITUTOR_REVIEW_BACKUP'),
    pinocchio: option(argv, 'review-pinocchio', 'MIDITUTOR_REVIEW_PINOCCHIO'),
    startHere: argv.includes('--start-review'),
  };
}

/** Pinocchio (and Athena, #9039): review on when a review folder has been synced into the pieces folder. */
export function mirrorConfig(piecesDir: string, practiceOnly = false): ReviewConfig | null {
  return existsSync(path.join(piecesDir, 'review'))
    ? { library: piecesDir, python: '', scripts: '', mirror: true, ...(practiceOnly ? { practiceOnly } : {}) }
    : null;
}

/** #9039: what a practice-only copy says when asked to change a score. */
export const PRACTICE_ONLY_REVIEW = 'This copy only practises: change fingering or accept fixes on the desk or Pinocchio.';

/** Pinocchio's pieces folder over ssh; scp speaks SFTP (OpenSSH 9+), so remote paths are literal. */
export function sshRemote(host: string, library: string, dir = process.env.MIDITUTOR_REVIEW_REMOTE_DIR || 'MidiTutor Pieces', run = runRemote): Remote {
  // A shell word for the remote side (only for ssh commands; dir is ours, not his input).
  const quote = (s: string) => `'${s.replace(/'/g, `'\\''`)}'`;
  const inPieces = (command: string) => run('ssh', [host, `cd "$HOME"/${quote(dir)} || exit 1; ${command}`]);
  const md5 = (bytes: Buffer) => createHash('md5').update(bytes).digest('hex');
  return {
    outbox: async () => (await inPieces('if [ -e review/outbox.jsonl ]; then cat review/outbox.jsonl; fi')).toString('utf8'),
    readScore: (slug) => {
      const file = quote(`./${slug}.musicxml`);
      return inPieces(`if [ -e ${file} ]; then cat ${file}; else exit ${NO_SCORE}; fi`).catch((err) => {
        if (err.code === NO_SCORE) return null;
        throw err;
      });
    },
    async replaceScore(slug, score, was) {
      const id = randomUUID().slice(0, 8);
      const incoming = `review/.incoming-${id}.musicxml`;
      const local = path.join(os.tmpdir(), `miditutor-${id}.musicxml`);
      try {
        await fs.writeFile(local, score);
        await run('scp', ['-q', local, `${host}:${dir}/${incoming}`]);
      } finally {
        await fs.rm(local, { force: true });
      }
      const [file, next] = [quote(`./${slug}.musicxml`), quote(incoming)];
      const now = new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString();
      const kept = quote(`review/score-backups/${slug}.${now.slice(0, 10)}-${now.slice(11, 19).replace(/:/g, '')}-${id}.musicxml`);
      const stop = (code: number) => `{ rm -f ${next}; exit ${code}; }`;
      // Checked again right before the swap: he may have tapped a note while the file was on its way.
      const ready = was
        ? `mkdir -p review/score-backups && cp -p ${file} ${kept} || ${stop(1)}; ` +
          `[ "$(md5 -q ${kept})" = ${md5(was)} ] && [ "$(md5 -q ${file})" = ${md5(was)} ] || ${stop(SCORE_CHANGED)}`
        : `[ ! -e ${file} ] || ${stop(SCORE_CHANGED)}`;
      await inPieces(`PATH="$PATH:/sbin"; [ "$(md5 -q ${next})" = ${md5(score)} ] || ${stop(1)}; ${ready}; mv ${next} ${file}`)
        .catch((err) => {
          throw err.code === SCORE_CHANGED ? new ScoreChanged('the score changed on the Mac') : err;
        });
    },
    async push(rels) {
      const parents = [...new Set(rels.map((r) => path.posix.dirname(r)))];
      await run('ssh', [host, `cd "$HOME" && mkdir -p ${parents.map((p) => quote(`${dir}/${p}`)).join(' ')}`]);
      // In the order given: one scp per run of files sharing a folder.
      const runs: { parent: string; rels: string[] }[] = [];
      for (const rel of rels) {
        const parent = path.posix.dirname(rel);
        if (runs[runs.length - 1]?.parent === parent) runs[runs.length - 1].rels.push(rel);
        else runs.push({ parent, rels: [rel] });
      }
      for (const { parent, rels: group } of runs) {
        await run('scp', ['-r', '-q', ...group.map((r) => path.join(library, r)), `${host}:${dir}/${parent}/`]);
      }
    },
  };
}

// Exit codes of our own ssh commands.
const NO_SCORE = 44;
const SCORE_CHANGED = 45;
const ID = /^[A-Za-z0-9-]{1,64}$/;
// review_queue.py exit codes that mean "not now": another check holds the lock, or Solace is short of memory.
const QUEUE_BUSY = 3;
const QUEUE_DEFERRED = 4;
const QUEUE_STALE = 5;
const RETRY_MS = 60_000;
const BACKUP_DELAY_MS = 60_000;
const PULL_MS = 2 * 60_000;
const PUSH_DELAY_MS = 3_000;
const EVENT_KINDS = new Set(['mark', 'confirm_system', 'review_done', 'needs_us', 'accept', 'reject', 'withdraw', 'accept_request', 'recheck', 'request_failed', 'fingering', 'fingered']);
/** What he can add with append() (accept and the Pinocchio requests have their own paths). */
const USER_KINDS = new Set(['mark', 'confirm_system', 'review_done', 'reject', 'withdraw', 'fingering']);
/** What the desk takes from Pinocchio's outbox. */
const PINOCCHIO_KINDS = new Set([...USER_KINDS, 'accept_request', 'recheck']);
const TRUST_SOURCE = 'todd-review';
/** #5729: what our own second look tells the checker after a first look that couldn't fix his flag. */
const SECOND_LOOK = 'Todd flagged this bar as not matching the scan, and the first look did not fix it. ' +
  'Compare every note, rest, accidental, tie, dot and duration of the target bar with the scan, one at a time.';

export interface ReviewPieceSummary {
  slug: string;
  file: string;
  title: string;
  trust: { status?: string; note?: string; source?: string } | null;
  match: Layout['match'] | null;
  /** False for a piece with no scan to compare (typed from photos, or imported from MIDI). */
  scan: boolean;
  systems: number;
  confirmed: number;
  openMarks: number;
  verified: boolean;
  /** Named in the newest homework (#8269). */
  homework: boolean;
  /** When it joined the library (added.json), in ms; null when it isn't there. */
  added: number | null;
}

export interface ReviewPiece {
  slug: string;
  title: string;
  musicxml: string;
  sha: string;
  layout: Layout | null;
  events: ReviewEvent[];
  state: ReviewState;
  /** Open mark id -> its vision re-check. */
  checks: Record<string, MarkCheck>;
}

export class Review {
  // One queue for every piece: appends and applies share trust.json.
  private tail: Promise<unknown> = Promise.resolve();
  // Vision re-checks run one at a time, only for marks he made (never over unmarked bars).
  private checkQueue: { slug: string; mark: string }[] = [];
  private checking: string | null = null;
  /** `slug/mark` -> why its check is held back: busy or low memory (cleared on retry), or an error (until "Try again"). */
  private held = new Map<string, string>();
  private retry: NodeJS.Timeout | null = null;
  private backupTimer: NodeJS.Timeout | null = null;
  private backingUp = false;
  // Desk <-> Pinocchio: one pull at a time; pieces whose files Pinocchio's copy still lacks.
  private pulling: Promise<void> | null = null;
  private pulledOnce = false;
  private attempted = new Set<string>();
  private dirty = new Set<string>();
  private pushTimer: NodeJS.Timeout | null = null;
  private pushing = false;
  // #8535: scores held back from Pinocchio because its copy may have edits this one lacks.
  /** Why his changes there can't be trusted to be here; null once a pull has read them all. */
  private unread: string | null = 'The changes you made on the piano Mac have not been read yet.';
  private pullFailed = false;
  private pushFailed: string | null = null;
  /** The outbox lines the last pull read: any other is an edit made since. */
  private taken = new Set<string>();
  /** Pieces with an outbox line this build can't take in. */
  private unknown = new Set<string>();
  /** Held-back pieces and why, for the screen; the next pull tries them again. */
  private heldBack = new Map<string, string>();

  constructor(private readonly cfg: ReviewConfig, private readonly remote: Remote | null = null) {
    // Catches whatever the last session wrote after its final backup.
    this.backup();
    if (remote) {
      // Only while the desk app is open: no scheduled task (#9667).
      setTimeout(() => void this.pull(), 5_000).unref();
      setInterval(() => void this.pull(), PULL_MS).unref();
    }
  }

  get library() {
    return this.cfg.library;
  }

  get startHere() {
    return !!this.cfg.startHere;
  }

  get mirror() {
    return !!this.cfg.mirror;
  }

  private scorePath = (slug: string) => path.join(this.cfg.library, `${slug}.musicxml`);
  private reviewDir = () => path.join(this.cfg.library, 'review');
  private eventsPath = (slug: string) => path.join(this.reviewDir(), `${slug}.events.jsonl`);
  private layoutPath = (slug: string) => path.join(this.reviewDir(), `${slug}.layout.json`);
  private outboxPath = () => path.join(this.reviewDir(), 'outbox.jsonl');

  private check(slug: string) {
    if (!isPieceStem(slug)) throw new Error(`bad piece name: ${slug}`);
  }

  /** One task at a time (appends, applies, trust writes). */
  private serial<T>(task: () => Promise<T>): Promise<T> {
    const run = this.tail.catch(() => undefined).then(task);
    this.tail = run;
    return run;
  }

  /** Every score in the library; one with no scan pages (typed from photos, MIDI) is listed too, marked `scan: false` (#8266). */
  async list(): Promise<ReviewPieceSummary[]> {
    const lib = this.cfg.library;
    if (this.mirror) await this.serial(() => this.pruneOutbox());
    const trust = await this.readTrust();
    const homework = homeworkFiles(await this.readJson(path.join(lib, 'homework.json')));
    const names = (await fs.readdir(lib)).sort();
    const added = await this.addedDates(names);
    const out: ReviewPieceSummary[] = [];
    for (const name of names) {
      const m = /^([a-z0-9][a-z0-9-]*)\.musicxml$/.exec(name);
      if (!m) continue;
      const slug = m[1];
      try {
        const piece = await this.piece(slug);
        out.push({
          slug,
          file: name,
          title: piece.title,
          trust: (trust[name] as ReviewPieceSummary['trust']) ?? null,
          match: piece.layout?.match ?? null,
          scan: piece.layout !== null,
          systems: piece.layout?.systems.length ?? 0,
          confirmed: Object.keys(piece.state.confirmed).length,
          openMarks: piece.state.marks.filter((mk) => mk.status === 'open').length,
          verified: piece.state.verified,
          homework: homework.has(name),
          added: addedAt(added, name),
        });
      } catch (err) {
        console.warn(`[review] ${slug}: ${(err as Error).message}`);
      }
    }
    return out;
  }

  /**
   * added.json (#8269): when each score joined the library. The desk writes down a score it has not seen
   * before, today, while its file time still says so: a later repair resets that time.
   */
  private async addedDates(names: string[]): Promise<Record<string, unknown> | null> {
    const file = path.join(this.cfg.library, 'added.json');
    const added = await this.readJson<Record<string, unknown>>(file);
    if (!added || this.mirror) return added;
    const fresh = names.filter((n) => /^[a-z0-9][a-z0-9-]*\.musicxml$/.test(n) && !(n in added));
    if (!fresh.length) return added;
    for (const name of fresh) {
      const st = await fs.stat(path.join(this.cfg.library, name));
      const at = new Date(Math.min(st.birthtimeMs || st.mtimeMs, st.mtimeMs));
      // The local day: by UTC, one added in the evening would say tomorrow.
      added[name] = new Date(at.getTime() - at.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
    }
    await this.serial(() => writeJsonAtomic(file, sortKeys(added)));
    return added;
  }

  async piece(slug: string): Promise<ReviewPiece> {
    this.check(slug);
    const bytes = await fs.readFile(this.scorePath(slug));
    const musicxml = bytes.toString('utf8');
    const sha = createHash('sha256').update(bytes).digest('hex');
    const layout = await this.readJson<Layout>(this.layoutPath(slug));
    const events = await this.readEvents(slug);
    const state = foldReview(events, layout, sha);
    const latest = await this.latestProposals(slug);
    const checks: Record<string, MarkCheck> = {};
    for (const mark of state.marks) {
      if (mark.status !== 'open') continue;
      const key = `${slug}/${mark.id}`;
      const held = this.held.get(key);
      const proposal = latest.get(mark.id);
      if (mark.needsUs !== null) checks[mark.id] = { state: 'us', reason: mark.needsUs };
      else if (mark.measure === null) checks[mark.id] = { state: 'waiting', reason: 'No bar was picked: withdraw it and circle the bar.' };
      else if (this.mirror) checks[mark.id] = mirrorCheck(mark, proposal, sha, events);
      else if (held !== undefined) checks[mark.id] = { state: 'waiting', reason: held };
      else if (this.isQueued(slug, mark.id)) checks[mark.id] = { state: 'checking' };
      else if (proposal && markCheck(mark, proposal, sha) === 'done') checks[mark.id] = { state: 'done', proposal };
      else checks[mark.id] = { state: 'needed' };
    }
    return { slug, title: pieceTitle(musicxml, slug), musicxml, sha, layout, events, state, checks };
  }

  /** (Re)build the piece's layout when it is missing or made from another version of the score. */
  async ensureLayout(slug: string): Promise<ReviewPiece> {
    let piece = await this.piece(slug);
    if (this.mirror) return piece;
    // No scan pages (typed from photos, MIDI): nothing to lay out, and the piece still opens.
    if (!piece.layout && !existsSync(path.join(this.cfg.library, 'pages', slug))) return piece;
    // A layout from before #9764 lacks the suspect bars: the script adds them without redoing the pages.
    if (!(piece.layout?.version === 1 && piece.layout.score_sha256 === piece.sha &&
          piece.layout.systems.every((s) => s.suspects) && await this.cropsExist(piece.layout))) {
      await this.python('review_layout.py', ['--library', this.cfg.library, slug]);
      piece = await this.piece(slug);
    }
    return this.queueChecks(piece);
  }

  private proposalsDir = (slug: string) => path.join(this.reviewDir(), `${slug}.proposals`);

  /** Each mark's newest proposal. */
  private async latestProposals(slug: string): Promise<Map<string, Proposal>> {
    const dir = this.proposalsDir(slug);
    const names = await fs.readdir(dir).catch(() => [] as string[]);
    const latest = new Map<string, Proposal>();
    for (const name of names) {
      if (!name.endsWith('.json')) continue;
      const p = await this.readJson<Proposal>(path.join(dir, name));
      if (!p || typeof p.mark !== 'string') continue;
      const prev = latest.get(p.mark);
      if (!prev || p.created > prev.created) latest.set(p.mark, p);
    }
    return latest;
  }

  /** Queue a check for every open mark whose latest proposal no longer answers it. */
  private queueChecks(piece: ReviewPiece): ReviewPiece {
    for (const [mark, check] of Object.entries(piece.checks)) {
      if (check.state !== 'needed') continue;
      this.checkQueue.push({ slug: piece.slug, mark });
      piece.checks[mark] = { state: 'checking' };
    }
    this.pump();
    return piece;
  }

  /** "Try again" on a mark whose check failed, was held, or found nothing to change. */
  async recheck(slug: string, mark: string): Promise<ReviewPiece> {
    this.check(slug);
    if (!ID.test(mark)) throw new Error(`bad mark id: ${mark}`);
    if (this.mirror) return this.request(slug, { kind: 'recheck', mark });
    const key = `${slug}/${mark}`;
    this.held.delete(key);
    if (!this.isQueued(slug, mark)) this.checkQueue.push({ slug, mark });
    this.pump();
    return this.piece(slug);
  }

  private isQueued(slug: string, mark: string) {
    return this.checking === `${slug}/${mark}` || this.checkQueue.some((q) => q.slug === slug && q.mark === mark);
  }

  private pump() {
    if (this.checking || this.retry) return;
    const next = this.checkQueue.shift();
    if (!next) return;
    const key = `${next.slug}/${next.mark}`;
    this.checking = key;
    this.held.delete(key);
    void this.queueScript(['propose', '--library', this.cfg.library, next.slug, next.mark])
      .then(({ code, result }) => {
        if (code === QUEUE_BUSY || code === QUEUE_DEFERRED) {
          // Not now: hold the whole queue and try again in a minute.
          this.held.set(key, String(result.error ?? 'Waiting to check.'));
          this.checkQueue.unshift(next);
          this.retry = setTimeout(() => {
            this.retry = null;
            this.held.delete(key);
            this.pump();
          }, RETRY_MS);
          this.retry.unref();
        } else if (code !== 0) {
          this.held.set(key, String(result.error ?? 'The check failed.'));
        }
      })
      .finally(() => {
        this.checking = null;
        this.markDirty(next.slug);
        this.pump();
        void this.secondLook(next.slug, next.mark).catch((err) =>
          console.warn(`[review] second look ${key}: ${(err as Error).message}`));
      });
  }

  /**
   * #5729: a flag is enough. When a re-check finds nothing to change or fails, look once more
   * by ourselves; when that can't fix it either, a worker takes it (needs_us), not Todd.
   */
  private async secondLook(slug: string, markId: string) {
    if (this.mirror) return;
    await this.serial(async () => {
      const piece = await this.piece(slug);
      const mark = piece.state.marks.find((m) => m.id === markId && m.status === 'open');
      const check = piece.checks[markId];
      if (!mark || check?.state !== 'done' || check.proposal.status === 'ready') return;
      const base = { id: randomUUID(), origin: 'solace' as const, ts: Date.now() };
      if (mark.autoRejections === 0) {
        await this.writeEvents(slug, [{ ...base, kind: 'reject', mark: markId, note: SECOND_LOOK, auto: true }]);
        this.queueChecks(await this.piece(slug));
        return;
      }
      const p = check.proposal;
      const reason = p.status === 'no_change'
        ? `Two looks found nothing to change${p.explanation ? `: ${p.explanation}` : '.'}`
        : `The re-check failed twice${p.reason ? `: ${p.reason}` : '.'}`;
      await this.writeEvents(slug, [{ ...base, kind: 'needs_us', mark: markId, reason }]);
      // The worker's list and one orch event; the log entry above is what the screen shows.
      void this.queueScript(['needs-us', '--library', this.cfg.library, slug, markId, '--reason', reason])
        .then(({ code, result }) => {
          if (code !== 0 || (result.notice && result.notice !== 'sent')) {
            console.warn(`[review] needs-us ${slug}/${markId}: ${String(result.error ?? result.notice ?? code)}`);
          }
        });
    });
    this.markDirty(slug);
  }

  /** Apply a proposal he accepted, then log it as an accept event. Never automatic. */
  async accept(slug: string, proposal: string): Promise<ReviewPiece> {
    this.check(slug);
    if (!ID.test(proposal)) throw new Error(`bad proposal id: ${proposal}`);
    if (this.cfg.practiceOnly) throw new Error(PRACTICE_ONLY_REVIEW);
    if (this.mirror) {
      const record = await this.readJson<Proposal>(path.join(this.proposalsDir(slug), `${proposal}.json`));
      if (!record) throw new Error('That proposal is gone.');
      return this.request(slug, { kind: 'accept_request', mark: record.mark, proposal });
    }
    return this.serial(async () => {
      const record = await this.readJson<Proposal>(path.join(this.proposalsDir(slug), `${proposal}.json`));
      const piece = await this.piece(slug);
      if (!record || !piece.state.marks.some((m) => m.id === record.mark && m.status === 'open')) {
        throw new Error('That mark is no longer open.');
      }
      const { code, result } = await this.queueScript(['apply', '--library', this.cfg.library, slug, proposal]);
      if (code === QUEUE_STALE) {
        void this.ensureLayout(slug).catch((err) => console.warn(`[review] ${slug}: ${(err as Error).message}`));
        throw new Error(`${String(result.error)} Checking it again.`);
      }
      if (code !== 0) throw new Error(String(result.error ?? 'The fix could not be applied.'));
      const event = {
        kind: 'accept', mark: result.mark, before: result.before, after: result.after, proposal,
        id: randomUUID(), origin: 'solace', ts: Date.now(),
      } as ReviewEvent;
      await this.writeEvents(slug, [event]);
      const next = await this.ensureLayout(slug);
      await this.updateTrust(slug, next);
      return next;
    });
  }

  /** Pinocchio: ask the desk to do what only it can (apply a fix, check again). */
  private request(slug: string, input: { kind: 'accept_request'; mark: string; proposal: string } | { kind: 'recheck'; mark: string }) {
    return this.serial(async () => {
      await this.writeEvents(slug, [{ ...input, id: randomUUID(), origin: 'pinocchio', ts: Date.now() }]);
      return this.piece(slug);
    });
  }

  /**
   * Desk: take what he did on Pinocchio (its outbox), log it, check his marks,
   * carry out his requests, and push the results back. One pull at a time.
   */
  pull(): Promise<void> {
    // Not during a push: what it reads and what it copies must be one state of the Mac.
    if (!this.remote || this.mirror || this.pushing) return Promise.resolve();
    this.pulling ??= this.pullOnce()
      .catch((err) => console.warn(`[review] pull: ${(err as Error).message}`))
      .finally(() => {
        this.pulling = null;
      });
    return this.pulling;
  }

  private async pullOnce() {
    const incoming = new Map<string, ReviewEvent[]>();
    const outbox = await this.remote!.outbox().catch((err) => {
      this.unread = 'The changes you made on the piano Mac could not be read.';
      this.pullFailed = true;
      throw err;
    });
    this.pullFailed = false;
    this.unread = null;
    this.unknown.clear();
    const lines = new Set(outbox.split('\n'));
    const received = Date.now();
    for (const line of lines) {
      if (!line.trim()) continue;
      let e: Record<string, unknown>;
      try {
        e = JSON.parse(line);
      } catch {
        // Whose edit it is can't be told: no score is replaced until it reads.
        this.unread = 'One of the changes you made on the piano Mac could not be read: if this stays, it needs us.';
        console.warn('[review] pull: a damaged outbox line');
        continue;
      }
      const { slug, ...event } = e ?? {};
      const ids = [event.id, ...(['mark', 'proposal'] as const).filter((k) => k in event).map((k) => event[k])];
      if (typeof slug !== 'string' || !isPieceStem(slug) || !existsSync(this.scorePath(slug))) {
        console.warn(`[review] pull: skipped a line for a piece that is not here: ${String(slug)}`);
        continue;
      }
      if (!ids.every((i) => typeof i === 'string' && ID.test(i)) || typeof event.kind !== 'string' ||
          !PINOCCHIO_KINDS.has(event.kind) || typeof event.ts !== 'number' || (event.kind === 'fingering' && !isFingering(event))) {
        // A newer Mac app can send edits this build doesn't know. It stays in the outbox, and the score stays put.
        this.unknown.add(slug);
        console.warn(`[review] pull ${slug}: cannot take in ${String(event.kind)} ${JSON.stringify(event.digit)}`);
        continue;
      }
      // `received` is the desk's clock: "Try again" is answered by a check that ran after it (the Mac's clock may differ).
      incoming.set(slug, [...(incoming.get(slug) ?? []), { ...event, origin: 'pinocchio', received } as ReviewEvent]);
    }
    const touched: string[] = [];
    for (const [slug, events] of incoming) {
      const added = await this.serial(async () => {
        const have = new Set((await this.readEvents(slug)).map((e) => e.id));
        const fresh = events.filter((e) => !have.has(e.id) && have.add(e.id));
        if (fresh.length) await this.writeEvents(slug, fresh);
        return fresh.length;
      });
      if (added) touched.push(slug);
    }
    this.taken = lines; // only now: one that could not be logged is still to come
    for (const slug of touched) {
      try {
        await this.ensureLayout(slug);
        await this.serial(async () => this.updateTrust(slug, await this.piece(slug)));
      } catch (err) {
        // A scan that won't line up is no reason to leave his edits out of the score (#8535).
        console.warn(`[review] pull ${slug}: ${(err as Error).message}`);
      }
    }
    if (!this.pulledOnce) {
      // First pull since the desk app opened: finish requests a closed app left undone, and
      // re-push every reviewed piece, since a push it never finished is forgotten.
      this.pulledOnce = true;
      for (const slug of await this.slugsWithEvents()) this.dirty.add(slug);
    }
    // A held-back piece may only be waiting for an edit that failed: try that again each time (#8535).
    for (const slug of this.heldBack.keys()) this.dirty.add(slug);
    for (const slug of new Set([...touched, ...this.dirty])) {
      await this.carryOut(slug).catch((err) => console.warn(`[review] pull ${slug}: ${(err as Error).message}`));
    }
    // Also retries a push that failed (Pinocchio asleep).
    if (this.dirty.size) this.schedulePush();
  }

  private async slugsWithEvents() {
    const names = await fs.readdir(this.reviewDir()).catch(() => [] as string[]);
    return names.filter((n) => n.endsWith('.events.jsonl')).map((n) => n.slice(0, -'.events.jsonl'.length))
      // A renamed or removed piece leaves its log behind: nothing to carry out or copy.
      .filter((s) => isPieceStem(s) && existsSync(this.scorePath(s)));
  }

  /** His Pinocchio requests not yet carried out: accept the proposal he saw, or check a mark again. */
  private async carryOut(slug: string) {
    const piece = await this.piece(slug);
    const latest = await this.latestProposals(slug);
    const failed = new Set(piece.events.flatMap((e) => (e.kind === 'request_failed' ? [e.request] : [])));
    // #9988: his fingerings from Pinocchio, each once; one that failed is tried again (#8535).
    const done = new Set(piece.events.flatMap((e) => (e.kind === 'fingered' ? [e.request] : [])));
    for (const e of piece.events) {
      if (e.kind === 'fingering' && !done.has(e.id)) await this.applyFingering(slug, e);
    }
    for (const e of orderedRequests(piece.events)) {
      if (this.attempted.has(e.id) || failed.has(e.id)) continue;
      this.attempted.add(e.id);
      const open = piece.state.marks.some((m) => m.id === e.mark && m.status === 'open');
      if (!open) continue;
      if (e.kind === 'recheck') {
        // Done already if a check ran after he asked (a desk restart re-reads every request).
        if ((latest.get(e.mark)?.created ?? 0) < (e.received ?? e.ts)) await this.recheck(slug, e.mark);
      } else if (latest.get(e.mark)?.id === e.proposal) {
        await this.accept(slug, e.proposal).catch((err) => this.serial(() => this.writeEvents(slug, [{
          kind: 'request_failed', mark: e.mark, request: e.id, error: (err as Error).message,
          id: randomUUID(), origin: 'solace', ts: Date.now(),
        }])));
      }
    }
  }

  /**
   * #9988: write one of his fingerings into the library score (scripts/set_fingering.py).
   * Logged as `fingered` with the score's sha before and after, so his confirmed lines
   * stand; a failure is logged as request_failed, once. The caller holds no lock.
   * An edit that a later one of that mark replaced (#8535) is only logged.
   */
  private applyFingering(slug: string, e: FingeringEvent): Promise<ReviewPiece> {
    return this.serial(async () => {
      const { sha: before, events } = await this.piece(slug);
      const what = todo(e, events);
      if (what === 'wait' || events.some((x) => x.kind === 'fingered' && x.request === e.id)) return this.piece(slug);
      const args = [this.scorePath(slug), e.measure, e.staff, e.onset, e.midi, e.digit ?? 'none', ...(e.grace ? ['--grace'] : [])].map(String);
      try {
        if (what === 'apply') await this.python('set_fingering.py', args);
        const after = createHash('sha256').update(await fs.readFile(this.scorePath(slug))).digest('hex');
        await this.writeEvents(slug, [{ kind: 'fingered', request: e.id, before, after, id: randomUUID(), origin: 'solace', ts: Date.now() }]);
      } catch (err) {
        const error = (err as Error).message;
        if (!events.some((x) => x.kind === 'request_failed' && x.request === e.id && x.error === error)) {
          await this.writeEvents(slug, [{ kind: 'request_failed', mark: '', request: e.id, error, id: randomUUID(), origin: 'solace', ts: Date.now() }]);
        }
      }
      return this.piece(slug);
    });
  }

  /** Pinocchio's copy of this piece is behind (an event, a proposal): push it soon. */
  private markDirty(slug: string) {
    if (!this.remote || this.mirror) return;
    this.dirty.add(slug);
    this.schedulePush();
  }

  /** A moment after the last change, so a burst is one copy. */
  private schedulePush() {
    if (this.pushTimer) clearTimeout(this.pushTimer);
    this.pushTimer = setTimeout(() => void this.pushDirty(), PUSH_DELAY_MS);
    this.pushTimer.unref();
  }

  /** Copies the Mac had until its notes were corrected, `<slug>.<id>.musicxml`; the file's time says when that was. */
  private sentDir = () => path.join(this.reviewDir(), 'mac-base', 'sent');
  private macBase = (slug: string) => path.join(this.reviewDir(), 'mac-base', `${slug}.musicxml`);

  /**
   * The Mac's copy as of now: whatever differs from it later was changed there (sync_pieces.sh and
   * push_repair.py keep these too). The file's own time says since when, so it is written every time.
   */
  private async rememberMac(slug: string, score: Buffer, was: Buffer | null) {
    const file = this.macBase(slug);
    await fs.mkdir(this.sentDir(), { recursive: true });
    const notes = was && contentSha256(was.toString('utf8'));
    if (notes && notes !== contentSha256(score.toString('utf8'))) {
      await fs.writeFile(path.join(this.sentDir(), `${slug}.${notes.slice(0, 8)}.musicxml`), was);
    }
    await fs.writeFile(`${file}.tmp`, score);
    await fs.rename(`${file}.tmp`, file);
  }

  /** The desk's score, once everything on the Mac's copy (`was`) is in it; else why not (#8535). `late`: outbox lines no pull has read. */
  private async readyFor(slug: string, was: Buffer | null, late: string[]): Promise<{ score: Buffer; was: Buffer | null } | string> {
    // Under the queue, so neither is caught halfway through an edit.
    const [score, events] = await this.serial(async () => [await fs.readFile(this.scorePath(slug)), await this.readEvents(slug)] as const);
    if (!was || was.equals(score)) return { score, was };
    if (this.unread) return `${this.unread} Nothing was sent there.`;
    if (this.unknown.has(slug)) return "It has a change from the Mac that this version of Review can't add. Review needs an update.";
    if (late.some((line) => mayBeFor(slug, line))) return JUST_CHANGED;
    if (await this.logDamaged(slug)) return "A line in this piece's review log is damaged, so what you set can't all be told: this one needs us.";
    const refused = notApplied(events);
    if (refused) return refused;
    const copies = async (dir: string, start: string): Promise<Sent[]> => {
      // Not there yet is none; one that can't be read stops the push, or a kept copy would count as never made.
      const names = (existsSync(dir) ? await fs.readdir(dir) : []).filter((n) => n.startsWith(start) && n.endsWith('.musicxml'));
      return Promise.all(names.map((n) => path.join(dir, n)).map(async (f) => ({ xml: await fs.readFile(f, 'utf8'), at: (await fs.stat(f)).mtimeMs })));
    };
    const base = (await copies(path.dirname(this.macBase(slug)), `${slug}.`))[0] ?? null;
    const older = base ? [] : await copies(this.cfg.library, `${slug}.pre-`);
    return onlyOnMac(was.toString('utf8'), score.toString('utf8'), base, await copies(this.sentDir(), `${slug}.`), older.map((v) => v.xml), events)
      ?? { score, was };
  }

  /** Scores not sent to the Mac because that could lose his edits there, in plain words for the screen (#8535). */
  async notSent(): Promise<{ title: string | null; why: string }[]> {
    return [
      ...(this.pullFailed ? [{ title: null, why: `${this.unread} Nothing was sent there; trying again every 2 minutes.` }]
        : this.pushFailed ? [{ title: null, why: `The last copy to the piano Mac did not finish; trying again every 2 minutes. (${this.pushFailed})` }] : []),
      ...await Promise.all([...this.heldBack].map(async ([slug, why]) =>
        ({ title: pieceTitle(await fs.readFile(this.scorePath(slug), 'utf8').catch(() => ''), slug), why }))),
    ];
  }

  /**
   * Copy the dirty pieces' review files to Pinocchio, in the order that keeps its copy
   * usable if a copy dies part way: proposals and crops, then the score, then the
   * layout and log that describe it, then trust.json. A piece whose score there has
   * anything this one lacks is left alone, all of it, and says so (#8535).
   */
  async pushDirty() {
    this.pushTimer = null;
    // A pull pushes when it ends; a push already running reschedules.
    if (!this.remote || this.pushing || this.pulling || !this.dirty.size) return;
    this.pushing = true;
    let ok = false;
    // Let an accept finish (score applied, layout rebuilt) before copying.
    await this.serial(async () => undefined);
    const slugs = [...this.dirty].filter((s) => existsSync(this.scorePath(s))); // one may have been removed since
    this.dirty.clear();
    const push = async (rels: string[]) => {
      const here = rels.filter((r) => existsSync(path.join(this.cfg.library, r)));
      if (here.length) await this.remote!.push(here);
    };
    const hold = (slug: string, why: string) => {
      this.heldBack.set(slug, why);
      console.warn(`[review] push ${slug}: held back. ${why}`);
    };
    try {
      const macs = new Map<string, Buffer | null>();
      for (const slug of slugs) macs.set(slug, await this.remote.readScore(slug));
      // After the scores: an edit in one of those has its line in the outbox by now. A later edit
      // changes the file, and replaceScore sees that.
      const late = (await this.remote.outbox()).split('\n').filter((line) => line.trim() && !this.taken.has(line));
      const ready = new Map<string, { score: Buffer; was: Buffer | null }>();
      for (const [slug, was] of macs) {
        const both = await this.readyFor(slug, was, late);
        if (typeof both === 'string') hold(slug, both);
        else ready.set(slug, both);
      }
      await push([...ready.keys()].flatMap((s) => [`review/${s}.proposals`, `review-pages/${s}`]));
      for (const [slug, { score, was }] of ready) {
        if (!was?.equals(score)) {
          try {
            await this.remote.replaceScore(slug, score, was);
          } catch (err) {
            if (!(err instanceof ScoreChanged)) throw err;
            hold(slug, JUST_CHANGED);
            ready.delete(slug);
            continue;
          }
        }
        await this.rememberMac(slug, score, was);
        this.heldBack.delete(slug);
      }
      if (ready.size) await push([...[...ready.keys()].flatMap((s) => [`review/${s}.layout.json`, `review/${s}.events.jsonl`]), 'trust.json']);
      ok = true;
      this.pushFailed = null;
    } catch (err) {
      this.pushFailed = (err as Error).message;
      console.warn(`[review] push: ${(err as Error).message}`);
      slugs.forEach((s) => this.dirty.add(s));
    } finally {
      this.pushing = false;
    }
    // Failed or held back: the next pull retries. Changed meanwhile: go again.
    if (ok && this.dirty.size) this.schedulePush();
  }

  /** A proposal's scan crop (data URL) and proposed score, for showing beside the current bar. */
  async proposalView(slug: string, proposal: string): Promise<{ crop: string; musicxml: string | null }> {
    this.check(slug);
    if (!ID.test(proposal)) throw new Error(`bad proposal id: ${proposal}`);
    const base = path.join(this.proposalsDir(slug), proposal);
    const png = await fs.readFile(`${base}.png`);
    const musicxml = await fs.readFile(`${base}.musicxml`, 'utf8').catch(() => null);
    return { crop: `data:image/png;base64,${png.toString('base64')}`, musicxml };
  }

  /** review_queue.py: exit code and its last stdout line (one JSON object). */
  private queueScript(args: string[]): Promise<{ code: number; result: Record<string, unknown> }> {
    return new Promise((resolve) => {
      execFile(this.cfg.python, ['-I', path.join(this.cfg.scripts, 'review_queue.py'), ...args],
        { windowsHide: true, maxBuffer: 16 * 1024 * 1024, timeout: 10 * 60_000 },
        (err, stdout, stderr) => {
          let result: Record<string, unknown>;
          try {
            result = JSON.parse(stdout.trim().split('\n').pop() ?? '');
          } catch {
            result = { ok: false, error: stderr.trim().split('\n').pop() || err?.message || 'review_queue.py gave no answer' };
          }
          resolve({ code: err ? (typeof err.code === 'number' ? err.code : 1) : 0, result });
        });
    });
  }

  private async cropsExist(layout: Layout) {
    const present = await Promise.all(layout.systems.map((s) =>
      fs.access(path.join(this.cfg.library, s.crop)).then(() => true, () => false)));
    return present.every(Boolean);
  }

  /** A system's scan crop as a data URL; only files under review-pages/<slug>/. */
  async crop(slug: string, rel: string): Promise<string> {
    this.check(slug);
    const base = path.resolve(this.cfg.library, 'review-pages', slug);
    const file = path.resolve(this.cfg.library, rel);
    if (path.dirname(file) !== base || !file.endsWith('.jpg')) throw new Error(`bad crop path: ${rel}`);
    return `data:image/jpeg;base64,${(await fs.readFile(file)).toString('base64')}`;
  }

  /** Append one of his actions to the log, then refresh the badge. */
  async append(slug: string, input: Record<string, unknown>): Promise<ReviewPiece> {
    this.check(slug);
    if (typeof input.kind !== 'string' || !USER_KINDS.has(input.kind)) {
      throw new Error(`not an event he can add: ${String(input.kind)}`);
    }
    if (this.cfg.practiceOnly && input.kind === 'fingering') throw new Error(PRACTICE_ONLY_REVIEW);
    const { next, fingering } = await this.serial(async (): Promise<{ next: ReviewPiece; fingering?: Extract<ReviewEvent, { kind: 'fingering' }> }> => {
      const piece = await this.piece(slug);
      const origin = this.mirror ? 'pinocchio' : 'solace';
      const event = { ...input, id: randomUUID(), origin, ts: Date.now() } as ReviewEvent;
      if (event.kind === 'fingering' && !isFingering(input)) throw new Error('bad fingering');
      if (event.kind === 'confirm_system') {
        if (!piece.layout?.systems.some((s) => s.index === event.system && s.measures)) {
          throw new Error(`line ${event.system} can't be confirmed: the scan and the score don't line up there`);
        }
        event.sha = piece.sha;
      }
      if (event.kind === 'review_done') {
        if (piece.layout?.score_sha256 !== piece.sha) throw new Error("the scan isn't lined up with this score yet");
        event.sha = piece.sha;
      }
      await this.writeEvents(slug, [event]);
      const next = await this.piece(slug);
      if (this.mirror) return { next };
      if (event.kind === 'fingering') return { next, fingering: event };
      await this.updateTrust(slug, next);
      return { next: this.queueChecks(next) };
    });
    // After, not inside: it takes the same queue, and waiting for itself hung every later save (#8535).
    return fingering ? this.applyFingering(slug, fingering) : next;
  }

  /** The piece's log; on Pinocchio, plus what he did there that the desk hasn't taken yet. */
  private async readEvents(slug: string): Promise<ReviewEvent[]> {
    const events = (await this.readLines(this.eventsPath(slug))).filter((e) => typeof e.id === 'string' && EVENT_KINDS.has(e.kind as string));
    if (this.mirror) {
      for (const { slug: s, ...e } of await this.readLines(this.outboxPath())) {
        if (s === slug && typeof e.id === 'string' && EVENT_KINDS.has(e.kind as string)) events.push(e);
      }
    }
    return events as unknown as ReviewEvent[];
  }

  /** readEvents leaves out a line it can't read: fine for the screen, not for deciding what he set. */
  private async logDamaged(slug: string) {
    return (await fs.readFile(this.eventsPath(slug), 'utf8').catch((err) => {
      if (err.code === 'ENOENT') return '';
      throw err;
    })).split('\n').some((line) => {
      try {
        return !!line.trim() && typeof JSON.parse(line).id !== 'string';
      } catch {
        return true;
      }
    });
  }

  private async readLines(file: string): Promise<Record<string, unknown>[]> {
    let text: string;
    try {
      text = await fs.readFile(file, 'utf8');
    } catch (err) {
      if ((err as NodeJS.ErrnoException).code === 'ENOENT') return [];
      throw err;
    }
    const lines: Record<string, unknown>[] = [];
    for (const line of text.split('\n')) {
      if (!line.trim()) continue;
      try {
        const e = JSON.parse(line);
        if (e && typeof e === 'object') lines.push(e);
      } catch {
        // A push can land mid-line; the next one completes it.
        console.warn(`[review] ${path.basename(file)}: skipped a damaged line`);
      }
    }
    return lines;
  }

  private async writeEvents(slug: string, events: ReviewEvent[]) {
    await fs.mkdir(this.reviewDir(), { recursive: true });
    if (this.mirror) {
      await fs.appendFile(this.outboxPath(), events.map((e) => JSON.stringify({ ...e, slug }) + '\n').join(''), 'utf8');
      return;
    }
    await fs.appendFile(this.eventsPath(slug), events.map((e) => JSON.stringify(e) + '\n').join(''), 'utf8');
    this.scheduleBackup();
    this.markDirty(slug);
  }

  /** Pinocchio: drop outbox lines the desk has logged (they came back in its push). Run under serial(). */
  private async pruneOutbox() {
    const lines = await this.readLines(this.outboxPath());
    if (!lines.length) return;
    const logged = new Map<string, Set<string>>();
    const keep = [];
    for (const line of lines) {
      const slug = String(line.slug);
      if (!logged.has(slug)) logged.set(slug, new Set((await this.readLines(this.eventsPath(slug))).map((e) => e.id as string)));
      if (!logged.get(slug)!.has(line.id as string)) keep.push(line);
    }
    if (keep.length === lines.length) return;
    const tmp = `${this.outboxPath()}.tmp`;
    await fs.writeFile(tmp, keep.map((e) => JSON.stringify(e) + '\n').join(''), 'utf8');
    await fs.rename(tmp, this.outboxPath());
  }

  /** Back up a minute after his last change, so a run of marks is one commit. */
  private scheduleBackup() {
    if (!this.cfg.backup) return;
    if (this.backupTimer) clearTimeout(this.backupTimer);
    this.backupTimer = setTimeout(() => {
      this.backupTimer = null;
      this.backup();
    }, BACKUP_DELAY_MS);
  }

  private backup() {
    if (!this.cfg.backup) return;
    if (this.backingUp) return this.scheduleBackup();
    this.backingUp = true;
    this.python('backup_review.py', ['--library', this.cfg.library, '--dest', this.cfg.backup])
      .catch((err) => console.warn(`[review] backup: ${(err as Error).message}`))
      .finally(() => {
        this.backingUp = false;
      });
  }

  private async readJson<T>(file: string): Promise<T | null> {
    try {
      return JSON.parse(await fs.readFile(file, 'utf8')) as T;
    } catch (err) {
      if ((err as NodeJS.ErrnoException).code !== 'ENOENT') console.warn(`[review] ${file}: ${(err as Error).message}`);
      return null;
    }
  }

  private async readTrust(): Promise<Record<string, unknown>> {
    return (await this.readJson<Record<string, unknown>>(path.join(this.cfg.library, 'trust.json'))) ?? {};
  }

  /**
   * Verified -> trust.json gets his entry (date, lines, the score's hash), keeping
   * the audit's entry under `previous`. No longer verified -> the previous entry
   * comes back. omr_audit's merge_trust never overwrites a todd-review entry.
   */
  private async updateTrust(slug: string, piece: ReviewPiece) {
    const file = `${slug}.musicxml`;
    const trust = await this.readTrust();
    const current = trust[file] as Record<string, unknown> | undefined;
    const mine = current?.source === TRUST_SOURCE;
    // The entry his review replaced (the audit's), restored when the piece is no longer verified.
    const previous = mine ? current.previous : current;
    if (piece.state.verified) {
      // #5729: his "done reviewing" covers every line; before it, the lines he confirmed one by one.
      const done = piece.state.doneAt;
      const systems = done !== null
        ? (piece.layout?.systems ?? []).map((s) => s.index)
        : Object.keys(piece.state.confirmed).map(Number).sort((a, b) => a - b);
      const last = done ?? Math.max(...Object.values(piece.state.confirmed));
      const day = new Date(last).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
      const content = contentSha256(piece.musicxml);
      const entry = {
        status: 'verified',
        source: TRUST_SOURCE,
        note: `${day}, all ${systems.length} lines`,
        date: new Date(last).toISOString(),
        systems,
        score_sha256: piece.sha,
        // #11358: lets the Mac keep it through his finger edits there (src/shared/trust.ts verifiedHolds).
        ...(content ? { content_sha256: content } : {}),
        ...(previous ? { previous } : {}),
      };
      if (mine && current.score_sha256 === entry.score_sha256 && current.date === entry.date &&
          current.content_sha256 === entry.content_sha256) return;
      trust[file] = entry;
    } else if (mine) {
      if (current.previous) trust[file] = current.previous;
      else delete trust[file];
    } else {
      return;
    }
    await writeJsonAtomic(path.join(this.cfg.library, 'trust.json'), sortKeys(trust));
  }

  python(script: string, args: string[]): Promise<string> {
    return new Promise((resolve, reject) => {
      execFile(this.cfg.python, ['-I', path.join(this.cfg.scripts, script), ...args],
        { windowsHide: true, maxBuffer: 16 * 1024 * 1024 },
        (err, stdout, stderr) => (err ? reject(new Error(`${script}: ${stderr.trim() || err.message}`)) : resolve(stdout)));
    });
  }
}

/** #9988: a fingering event's fields, before it reaches the log or the python script. */
function isFingering(e: Record<string, unknown>) {
  const int = (v: unknown) => Number.isInteger(v) && (v as number) >= 0;
  return int(e.measure) && int(e.staff) && int(e.midi) && typeof e.onset === 'number' && Number.isFinite(e.onset) &&
    e.onset >= 0 && isNoteMark(e.digit) && (e.grace === undefined || e.grace === true);
}

const JUST_CHANGED = 'You changed it on the Mac a moment ago. Review takes that in first, then tries again.';

/** Is this outbox line about that piece? A damaged one could be about any. */
function mayBeFor(slug: string, line: string) {
  try {
    return JSON.parse(line).slug === slug;
  } catch {
    return true;
  }
}

type Request = Extract<ReviewEvent, { kind: 'accept_request' | 'recheck' }>;

const orderedRequests = (events: ReviewEvent[]): Request[] =>
  events.filter((e): e is Request => e.kind === 'accept_request' || e.kind === 'recheck').sort((a, b) => a.ts - b.ts);

/** Pinocchio: where an open mark stands, as far as its copy of the desk's work shows. */
function mirrorCheck(mark: MarkState, proposal: Proposal | undefined, sha: string, events: ReviewEvent[]): MarkCheck {
  const requests = orderedRequests(events).filter((e) => e.mark === mark.id);
  const last = requests[requests.length - 1];
  const failure = events.find((e) => e.kind === 'request_failed' && e.request === last?.id);
  if (last?.kind === 'accept_request' && proposal?.id === last.proposal) {
    return failure?.kind === 'request_failed'
      ? { state: 'waiting', reason: `Solace couldn't apply it: ${failure.error}` }
      : { state: 'waiting', reason: 'Applying the fix on Solace…' };
  }
  // "Try again": only a proposal made after he asked answers it.
  const retried = last?.kind === 'recheck' && (!proposal || proposal.created < (last.received ?? last.ts));
  if (proposal && !retried && markCheck(mark, proposal, sha) === 'done') return { state: 'done', proposal };
  return { state: 'waiting', reason: "Waiting for Solace. It's checked next time MidiTutor Review is running there." };
}

/** Keys sorted at every level, like Python's json.dumps(sort_keys=True). */
function sortKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortKeys);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.keys(value).sort().map((k) => [k, sortKeys((value as Record<string, unknown>)[k])]));
  }
  return value;
}

/** Same bytes omr_audit.write_trust writes: indent 2, ASCII only, trailing newline. */
async function writeJsonAtomic(file: string, data: unknown) {
  const text = JSON.stringify(data, null, 2).replace(/[\u007f-\uffff]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`) + '\n';
  const tmp = `${file}.tmp`;
  await fs.writeFile(tmp, text, 'utf8');
  await fs.rename(tmp, file);
}
