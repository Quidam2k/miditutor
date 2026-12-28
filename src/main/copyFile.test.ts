import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { readCopyFile } from './copyFile';

let dir: string;
beforeEach(async () => { dir = await fs.mkdtemp(path.join(os.tmpdir(), 'copy-')); });
afterEach(() => fs.rm(dir, { recursive: true, force: true }));

it('no copy.json: the ordinary app', () => {
  expect(readCopyFile(path.join(dir, 'app', 'x.exe'))).toEqual({ info: {} });
});

it('reads what the copy is, with its folders beside the program', async () => {
  await fs.mkdir(path.join(dir, 'app'));
  await fs.writeFile(path.join(dir, 'app', 'copy.json'), JSON.stringify({
    machine: 'Athena', data: '../data', pieces: '../pieces', practiceOnly: true, soundKeys: true, piano: 'splendid', audioBuffer: 256,
  }));
  expect(readCopyFile(path.join(dir, 'app', 'x.exe'))).toEqual({
    info: { machine: 'Athena', piano: 'splendid', practiceOnly: true, soundKeys: true, oneOctave: false },
    data: path.join(dir, 'data'), pieces: path.join(dir, 'pieces'), audioBuffer: 256,
  });
});

it('a broken file is said in the log and ignored', async () => {
  const said = vi.spyOn(console, 'error').mockImplementation(() => undefined);
  await fs.writeFile(path.join(dir, 'copy.json'), '{oops');
  expect(readCopyFile(path.join(dir, 'x.exe'))).toEqual({ info: {} });
  expect(said).toHaveBeenCalled();
  said.mockRestore();
});
