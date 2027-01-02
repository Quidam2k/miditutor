// #9100 the Update button. Agents only STAGE a newer build beside the app (deploy_pinocchio.sh --stage,
// deploy_athena.py ready); it waits there until he presses Update, which swaps it in and restarts.
// The build that was running is kept (.old / ~/miditutor-previous), and a swap that fails part way
// puts it back.
//
// Mac: ~/Applications/MidiTutor.app is renamed while it runs (macOS allows that), the staged bundle is
// renamed into its place, and Electron's own relauncher starts it once this copy has exited.
// Windows (Athena): a running program's folder can't be renamed, so the relauncher starts the STAGED
// copy with --miditutor-update=finish. That copy opens no window: it copies itself to app.new and checks
// it, then renames app -> app.old and app.new -> app, and relaunches app\MidiTutor.exe. No child process
// of ours outlives us (#8626).
import { execFile } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import nodeFs from 'node:fs/promises';
import path from 'node:path';

// Electron's fs reads an .asar as a folder; original-fs sees the file it is. (Flipping process.noAsar
// instead would break the app's own asar reads while it is in use.) Plain Node (the tests) has no
// original-fs and no asar.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const fs: typeof nodeFs = process.versions.electron ? require('original-fs').promises : nodeFs;

export interface BuildInfo {
  sha: string;
  builtAt: string;
  /** When the commit was made: what "newer" means. A build packaged later from an older checkout is not newer. */
  commitAt?: string;
}

export interface UpdateLayout {
  kind: 'mac' | 'athena';
  /** The app in use: the bundle (Mac) or the app folder (Athena). */
  live: string;
  /** The staged build, the same shape as live. */
  ready: string;
  /** Written LAST by the stager: no stamp, no button. */
  stamp: string;
  /** Where the build in use goes, for going back. */
  previous: string;
  /** The program to start once live holds the new build. */
  exe: string;
}

export interface UpdateResult {
  ok: boolean;
  at: string;
  from?: string;
  to?: string;
  error?: string;
}

/** What the renderer's Update button reads. last = how the swap that started this launch went, if one did. */
export interface UpdateStatus {
  available: boolean;
  running: BuildInfo | null;
  staged: BuildInfo | null;
  last?: UpdateResult | null;
}

export const UPDATE_ARG = '--miditutor-update=';

const validDate = (v: unknown): v is string => typeof v === 'string' && !Number.isNaN(Date.parse(v));

export function parseBuildInfo(raw: unknown): BuildInfo | null {
  const r = raw as Partial<BuildInfo> | null;
  if (!r || typeof r.sha !== 'string' || !r.sha || !validDate(r.builtAt)) return null;
  return validDate(r.commitAt) ? { sha: r.sha, builtAt: r.builtAt, commitAt: r.commitAt } : { sha: r.sha, builtAt: r.builtAt };
}

export function readBuildInfo(file: string): BuildInfo | null {
  try {
    return parseBuildInfo(JSON.parse(readFileSync(file, 'utf8')));
  } catch {
    return null;
  }
}

/**
 * A different build that is newer: a later commit, or the same commit time rebuilt later (local edits;
 * their sha carries "-dirty-"). Never an older commit, or the same build again.
 */
export function isNewer(staged: BuildInfo | null, running: BuildInfo | null): boolean {
  if (!staged || !running || staged.sha === running.sha) return false;
  if (staged.commitAt && running.commitAt) {
    const s = Date.parse(staged.commitAt);
    const r = Date.parse(running.commitAt);
    if (s !== r) return s > r;
  }
  return Date.parse(staged.builtAt) > Date.parse(running.builtAt);
}

/** Only the installed app on the Mac and the Athena folder copy update themselves; dev and test copies don't. */
export function layoutFor(exe: string, platform: string, home: string): UpdateLayout | null {
  if (platform === 'darwin') {
    const live = path.join(home, 'Applications', 'MidiTutor.app');
    if (exe !== path.join(live, 'Contents', 'MacOS', 'MidiTutor')) return null;
    return {
      kind: 'mac',
      live,
      ready: path.join(home, 'miditutor-ready', 'MidiTutor.app'),
      stamp: path.join(home, 'miditutor-ready', 'stamp.json'),
      previous: path.join(home, 'miditutor-previous', 'MidiTutor.app'),
      exe,
    };
  }
  if (platform === 'win32') {
    const dir = path.dirname(exe);
    if (path.basename(dir).toLowerCase() !== 'app' || !existsSync(path.join(dir, 'copy.json'))) return null;
    return athenaLayout(path.dirname(dir), path.basename(exe));
  }
  return null;
}

/** The Athena folder: app (in use), app.ready (staged), app-ready.json (its stamp), app.old (the one before). */
export function athenaLayout(root: string, exeName = 'MidiTutor.exe'): UpdateLayout {
  return {
    kind: 'athena',
    live: path.join(root, 'app'),
    ready: path.join(root, 'app.ready'),
    stamp: path.join(root, 'app-ready.json'),
    previous: path.join(root, 'app.old'),
    exe: path.join(root, 'app', exeName),
  };
}

export function updateStatus(layout: UpdateLayout | null, running: BuildInfo | null): UpdateStatus {
  const staged = layout ? readBuildInfo(layout.stamp) : null;
  const available = !!layout && isNewer(staged, running) && existsSync(layout.ready);
  return { available, running, staged: available ? staged : null };
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Windows and its virus scanner can hold a file a moment after a program exits: try again, waiting longer each time. */
export async function renameWithRetry(from: string, to: string, tries = 8, firstWaitMs = 250): Promise<void> {
  for (let n = 0; ; n++) {
    try {
      await fs.rename(from, to);
      return;
    } catch (err) {
      if (n + 1 >= tries) throw err;
      await sleep(Math.min(firstWaitMs * 2 ** n, 4000));
    }
  }
}

/** rm that tries again while the virus scanner holds a file it just saw written. */
const rmHard = (p: string) => fs.rm(p, { recursive: true, force: true, maxRetries: 8, retryDelay: 250 });

export async function filesOf(dir: string): Promise<Map<string, number>> {
  const out = new Map<string, number>();
  for (const e of await fs.readdir(dir, { recursive: true, withFileTypes: true })) {
    if (!e.isFile()) continue;
    const full = path.join(e.parentPath, e.name);
    out.set(path.relative(dir, full).split(path.sep).join('/'), (await fs.stat(full)).size);
  }
  return out;
}

const sameFiles = (a: Map<string, number>, b: Map<string, number>) =>
  a.size === b.size && [...a].every(([k, v]) => b.get(k) === v);

/**
 * Mac, in the running copy: the staged bundle takes the installed one's place; the installed one goes to
 * previous. The build before that is only moved aside until the swap has worked.
 */
export async function swapByRename(layout: UpdateLayout): Promise<void> {
  if (!existsSync(layout.ready)) throw new Error('the new build is not there any more');
  const aside = layout.previous + '.aside';
  await rmHard(aside);
  await fs.mkdir(path.dirname(layout.previous), { recursive: true });
  if (existsSync(layout.previous)) await fs.rename(layout.previous, aside);
  try {
    await fs.rename(layout.live, layout.previous);
    try {
      await fs.rename(layout.ready, layout.live);
    } catch (err) {
      await fs.rename(layout.previous, layout.live);
      throw err;
    }
  } catch (err) {
    if (existsSync(aside) && !existsSync(layout.previous)) await fs.rename(aside, layout.previous).catch(() => undefined);
    throw err;
  }
  await rmHard(aside).catch(() => undefined);
  await fs.rm(layout.stamp, { force: true });
}

/**
 * Windows, in the staged copy (it runs from app.ready, so app is free once the old copy has exited).
 * app.ready is copied to app.new and checked file by file while app is untouched; only then
 * app -> app.old and app.new -> app. A failure before the renames changes nothing; a failed second
 * rename puts app.old back.
 */
export async function swapByCopy(layout: UpdateLayout, tries = 8, firstWaitMs = 250): Promise<void> {
  const fresh = layout.live + '.new';
  const want = await filesOf(layout.ready);
  await rmHard(fresh);
  try {
    await fs.cp(layout.ready, fresh, { recursive: true, errorOnExist: true, force: false });
    if (!sameFiles(want, await filesOf(fresh))) throw new Error('the copy did not arrive whole');
  } catch (err) {
    await rmHard(fresh).catch(() => undefined);
    throw err;
  }
  try {
    await rmHard(layout.previous);
    await renameWithRetry(layout.live, layout.previous, tries, firstWaitMs);
  } catch (err) {
    await rmHard(fresh).catch(() => undefined);
    throw err;
  }
  try {
    await renameWithRetry(fresh, layout.live, tries, firstWaitMs);
  } catch (err) {
    await renameWithRetry(layout.previous, layout.live, tries, firstWaitMs).catch(() => undefined);
    throw err;
  }
  await rmHard(fresh).catch(() => undefined);
  await fs.rm(layout.stamp, { force: true });
}

/** Athena, after a failed swap: the program to start so he is never left without one. */
export function exeAfterFailure(layout: UpdateLayout): string {
  if (existsSync(layout.exe)) return layout.exe;
  const old = path.join(layout.previous, path.basename(layout.exe));
  return existsSync(old) ? old : stagedExe(layout);
}

/** The staged program (what the relauncher will start). */
export function stagedExe(layout: UpdateLayout): string {
  return layout.kind === 'mac'
    ? path.join(layout.ready, 'Contents', 'MacOS', 'MidiTutor')
    : path.join(layout.ready, path.basename(layout.exe));
}

/**
 * Start the staged build once with --miditutor-update=probe: it prints its build stamp and exits before
 * any window or data. Proves it starts at all (and is the build the stamp names) before we leave; if
 * not, he keeps the app he has. An ordinary child with no window of its own, gone before we are (#8626).
 */
export function probeStaged(exe: string, sha: string, timeoutMs = 120_000): Promise<void> {
  return new Promise((resolve, reject) => {
    execFile(exe, [UPDATE_ARG + 'probe'], { windowsHide: true, timeout: timeoutMs }, (err, stdout) => {
      if (err) reject(new Error(`the new build did not start (${err.message})`));
      else if (!String(stdout).includes(sha)) reject(new Error('the new build did not answer as expected'));
      else resolve();
    });
  });
}

/** Athena, after a good update: the staged folder was copied into app and is not needed now. */
export function removeStaged(layout: UpdateLayout): Promise<void> {
  return rmHard(layout.ready);
}

/** The arguments to start again with: his own (e.g. --mute-audio on a test copy) plus this step. */
export function relaunchArgs(argv: string[], step: string | null): string[] {
  const kept = argv.slice(1).filter((a) => !a.startsWith(UPDATE_ARG));
  return step ? [...kept, UPDATE_ARG + step] : kept;
}

export function updateStep(argv: string[]): string | null {
  const a = argv.find((x) => x.startsWith(UPDATE_ARG));
  return a ? a.slice(UPDATE_ARG.length) : null;
}
