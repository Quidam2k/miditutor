import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync, existsSync } from 'node:fs';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  athenaLayout, exeAfterFailure, isNewer, layoutFor, parseBuildInfo, relaunchArgs, renameWithRetry, swapByCopy, swapByRename, updateStatus, updateStep,
} from './update';

const tmp = () => mkdtempSync(path.join(os.tmpdir(), 'mt-update-'));
const put = (file: string, text: string) => { mkdirSync(path.dirname(file), { recursive: true }); writeFileSync(file, text); };
const OLD = { sha: 'aaa', builtAt: '2027-01-01T10:00:00Z' };
const NEW = { sha: 'bbb', builtAt: '2027-01-01T12:00:00Z' };

afterEach(() => vi.restoreAllMocks());

describe('build stamps', () => {
  it('offers only a different commit built later', () => {
    expect(isNewer(NEW, OLD)).toBe(true);
    expect(isNewer(OLD, NEW)).toBe(false); // never an older build
    expect(isNewer({ ...NEW, sha: 'aaa' }, OLD)).toBe(false); // the same commit again
    expect(isNewer(NEW, null)).toBe(false); // a dev run has no stamp
    expect(isNewer(null, OLD)).toBe(false);
  });
  it('goes by commit time when both have it: an old checkout packaged later is not newer', () => {
    const running = { sha: 'r', builtAt: '2027-01-01T10:00:00Z', commitAt: '2027-01-01T09:00:00-08:00' };
    expect(isNewer({ sha: 's', builtAt: '2027-01-02T00:00:00Z', commitAt: '2026-12-31T09:00:00-08:00' }, running)).toBe(false);
    expect(isNewer({ sha: 's', builtAt: '2027-01-01T09:00:00Z', commitAt: '2027-01-01T18:00:00Z' }, running)).toBe(true);
    // the same commit with local edits, rebuilt later (its sha carries -dirty-)
    expect(isNewer({ sha: 'r-dirty-x', builtAt: '2027-01-01T11:00:00Z', commitAt: running.commitAt }, running)).toBe(true);
  });
  it('refuses a broken stamp', () => {
    expect(parseBuildInfo({ sha: 'x' })).toBeNull();
    expect(parseBuildInfo({ sha: 'x', builtAt: 'not a date' })).toBeNull();
    expect(parseBuildInfo(NEW)).toEqual(NEW);
  });
});

describe('layoutFor', () => {
  it('Mac: only the installed app', () => {
    const home = '/Users/t';
    expect(layoutFor(path.join(home, 'Applications', 'MidiTutor.app', 'Contents', 'MacOS', 'MidiTutor'), 'darwin', home)?.kind).toBe('mac');
    expect(layoutFor(path.join('/tmp', 'MidiTutor.app', 'Contents', 'MacOS', 'MidiTutor'), 'darwin', home)).toBeNull();
  });
  it('Windows: only an app folder with copy.json (the Athena copy)', () => {
    const root = tmp();
    put(path.join(root, 'app', 'MidiTutor.exe'), 'x');
    expect(layoutFor(path.join(root, 'app', 'MidiTutor.exe'), 'win32', 'h')).toBeNull();
    put(path.join(root, 'app', 'copy.json'), '{}');
    expect(layoutFor(path.join(root, 'app', 'MidiTutor.exe'), 'win32', 'h')).toEqual(athenaLayout(root));
    expect(layoutFor(path.join(root, 'out', 'MidiTutor.exe'), 'win32', 'h')).toBeNull();
  });
});

describe('updateStatus', () => {
  it('needs the stamp AND the staged folder', () => {
    const root = tmp();
    const layout = athenaLayout(root);
    expect(updateStatus(layout, OLD).available).toBe(false);
    put(layout.stamp, JSON.stringify(NEW));
    expect(updateStatus(layout, OLD).available).toBe(false); // stamp without the build: no button
    mkdirSync(layout.ready);
    expect(updateStatus(layout, OLD)).toEqual({ available: true, running: OLD, staged: NEW });
    expect(updateStatus(layout, NEW).available).toBe(false);
    expect(updateStatus(null, OLD).available).toBe(false);
  });
});

function athena() {
  const root = tmp();
  const layout = athenaLayout(root);
  put(path.join(layout.live, 'MidiTutor.exe'), 'old exe');
  put(path.join(layout.live, 'resources', 'app.asar'), 'old');
  put(path.join(layout.ready, 'MidiTutor.exe'), 'new exe!');
  put(path.join(layout.ready, 'resources', 'app.asar'), 'new asar');
  put(path.join(layout.ready, 'pianos', 'splendid', 'C4.ogg'), 'sound');
  put(layout.stamp, JSON.stringify(NEW));
  put(path.join(layout.previous, 'stale'), 'from the last update');
  return layout;
}

describe('swapByCopy (Athena)', () => {
  it('app -> app.old, app.ready copied into app, stamp gone', async () => {
    const layout = athena();
    await swapByCopy(layout);
    expect(readFileSync(path.join(layout.live, 'resources', 'app.asar'), 'utf8')).toBe('new asar');
    expect(readFileSync(path.join(layout.live, 'pianos', 'splendid', 'C4.ogg'), 'utf8')).toBe('sound');
    expect(readFileSync(path.join(layout.previous, 'resources', 'app.asar'), 'utf8')).toBe('old');
    expect(existsSync(path.join(layout.previous, 'stale'))).toBe(false);
    expect(existsSync(layout.stamp)).toBe(false);
  });
  it('leaves app untouched when the copy fails', async () => {
    const layout = athena();
    vi.spyOn(fs, 'cp').mockRejectedValueOnce(new Error('disk full'));
    await expect(swapByCopy(layout, 2, 1)).rejects.toThrow('disk full');
    expect(readFileSync(path.join(layout.live, 'resources', 'app.asar'), 'utf8')).toBe('old');
    expect(existsSync(layout.live + '.new')).toBe(false);
    expect(existsSync(path.join(layout.previous, 'stale'))).toBe(true); // the one before is still there
    expect(existsSync(layout.stamp)).toBe(true); // still offered
  });
  it('puts app.old back when app.new cannot take its place, and names a whole program to start', async () => {
    const layout = athena();
    const real = fs.rename.bind(fs);
    vi.spyOn(fs, 'rename')
      .mockImplementationOnce(real) // app -> app.old
      .mockRejectedValueOnce(new Error('EPERM')).mockRejectedValueOnce(new Error('EPERM')) // app.new -> app
      .mockImplementation(real); // app.old -> app
    await expect(swapByCopy(layout, 2, 1)).rejects.toThrow('EPERM');
    expect(readFileSync(path.join(layout.live, 'MidiTutor.exe'), 'utf8')).toBe('old exe');
    expect(exeAfterFailure(layout)).toBe(layout.exe);
  });
  it('after a failure with no app, starts app.old', () => {
    const layout = athena();
    rmSync(layout.live, { recursive: true });
    put(path.join(layout.previous, 'MidiTutor.exe'), 'old exe');
    expect(exeAfterFailure(layout)).toBe(path.join(layout.previous, 'MidiTutor.exe'));
  });
  it('leaves app untouched when the copy is not whole', async () => {
    const layout = athena();
    const realCp = fs.cp.bind(fs);
    vi.spyOn(fs, 'cp').mockImplementationOnce(async (src, dst, opts) => {
      await realCp(src, dst, opts);
      await fs.rm(path.join(String(dst), 'pianos'), { recursive: true });
    });
    await expect(swapByCopy(layout, 2, 1)).rejects.toThrow('did not arrive whole');
    expect(readFileSync(path.join(layout.live, 'MidiTutor.exe'), 'utf8')).toBe('old exe');
  });
  it('changes nothing when app stays locked', async () => {
    const layout = athena();
    vi.spyOn(fs, 'rename').mockRejectedValue(Object.assign(new Error('EBUSY'), { code: 'EBUSY' }));
    await expect(swapByCopy(layout, 3, 1)).rejects.toThrow('EBUSY');
    expect(readFileSync(path.join(layout.live, 'MidiTutor.exe'), 'utf8')).toBe('old exe');
    expect(existsSync(layout.ready)).toBe(true);
    expect(existsSync(layout.live + '.new')).toBe(false);
  });
});

describe('renameWithRetry', () => {
  it('tries again while a file is held', async () => {
    const root = tmp();
    put(path.join(root, 'a', 'f'), 'x');
    const real = fs.rename.bind(fs);
    const spy = vi.spyOn(fs, 'rename')
      .mockRejectedValueOnce(new Error('EPERM'))
      .mockRejectedValueOnce(new Error('EPERM'))
      .mockImplementation(real);
    await renameWithRetry(path.join(root, 'a'), path.join(root, 'b'), 5, 1);
    expect(spy).toHaveBeenCalledTimes(3);
    expect(existsSync(path.join(root, 'b', 'f'))).toBe(true);
  });
});

describe('swapByRename (Mac)', () => {
  function mac() {
    const home = tmp();
    const layout = layoutFor(path.join(home, 'Applications', 'MidiTutor.app', 'Contents', 'MacOS', 'MidiTutor'), 'darwin', home)!;
    put(path.join(layout.live, 'v'), 'old');
    put(path.join(layout.ready, 'v'), 'new');
    put(layout.stamp, JSON.stringify(NEW));
    return layout;
  }
  it('staged bundle in, installed one to previous', async () => {
    const layout = mac();
    await swapByRename(layout);
    expect(readFileSync(path.join(layout.live, 'v'), 'utf8')).toBe('new');
    expect(readFileSync(path.join(layout.previous, 'v'), 'utf8')).toBe('old');
    expect(existsSync(layout.stamp)).toBe(false);
  });
  it('puts the installed one back when the second rename fails', async () => {
    const layout = mac();
    const real = fs.rename.bind(fs);
    vi.spyOn(fs, 'rename').mockImplementationOnce(real).mockRejectedValueOnce(new Error('EACCES')).mockImplementation(real);
    await expect(swapByRename(layout)).rejects.toThrow('EACCES');
    expect(readFileSync(path.join(layout.live, 'v'), 'utf8')).toBe('old');
  });
  it('keeps the build before aside until the swap has worked', async () => {
    const layout = mac();
    put(path.join(layout.previous, 'v'), 'older');
    const real = fs.rename.bind(fs);
    vi.spyOn(fs, 'rename')
      .mockImplementationOnce(real) // previous -> aside
      .mockImplementationOnce(real) // live -> previous
      .mockRejectedValueOnce(new Error('EACCES')) // ready -> live
      .mockImplementation(real);
    await expect(swapByRename(layout)).rejects.toThrow('EACCES');
    expect(readFileSync(path.join(layout.live, 'v'), 'utf8')).toBe('old');
    expect(readFileSync(path.join(layout.previous, 'v'), 'utf8')).toBe('older');
  });
});

describe('relaunch arguments', () => {
  it('keeps his own, replaces the step', () => {
    expect(relaunchArgs(['exe', '--mute-audio', '--miditutor-update=finish'], 'done')).toEqual(['--mute-audio', '--miditutor-update=done']);
    expect(updateStep(['exe', '--miditutor-update=finish'])).toBe('finish');
    expect(updateStep(['exe'])).toBeNull();
  });
});
