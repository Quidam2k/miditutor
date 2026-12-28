import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, expect, it } from 'vitest';
import { pianosFolder, readPianoFile } from './pianos';

let dir: string;
beforeAll(async () => {
  dir = await fs.mkdtemp(path.join(os.tmpdir(), 'pianos-'));
  await fs.mkdir(path.join(dir, 'pianos', 'saloon'), { recursive: true });
  await fs.writeFile(path.join(dir, 'pianos', 'saloon', 'piano.json'), '{}');
  await fs.writeFile(path.join(dir, 'secret.json'), 'no');
});
afterAll(() => fs.rm(dir, { recursive: true, force: true }));

it('looks beside the program, then in the app data, unless told where', () => {
  expect(pianosFolder(path.join(dir, 'app.exe'), 'data', undefined)).toBe(path.join(dir, 'pianos'));
  expect(pianosFolder(path.join(dir, 'elsewhere', 'app.exe'), 'data', undefined)).toBe(path.join('data', 'pianos'));
  expect(pianosFolder('x', 'data', 'mine')).toBe('mine');
});

it('reads a piano file, and nothing outside the folder', async () => {
  const pianos = path.join(dir, 'pianos');
  expect(Buffer.from((await readPianoFile(pianos, 'saloon', 'piano.json')) ?? []).toString()).toBe('{}');
  expect(await readPianoFile(pianos, 'saloon', 'C4.ogg')).toBeNull();
  expect(await readPianoFile(pianos, '..', 'secret.json')).toBeNull();
  expect(await readPianoFile(pianos, 'saloon', '../../secret.json')).toBeNull();
});
