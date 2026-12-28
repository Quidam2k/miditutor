// #6294: the recorded pianos (scripts/build_pianos.py) live beside the app, never in this public repo:
// <folder>/<id>/piano.json and its recordings. First folder that exists wins:
// MIDITUTOR_PIANOS_DIR, "pianos" next to the program, "pianos" in the app's own data.
import { existsSync } from 'node:fs';
import fs from 'node:fs/promises';
import path from 'node:path';

const ID = /^[a-z0-9-]+$/;
const FILE = /^[A-Za-z0-9_-]+\.(ogg|mp3|json)$/;

export function pianosFolder(exe: string, userData: string, env = process.env.MIDITUTOR_PIANOS_DIR): string {
  const beside = path.join(path.dirname(exe), 'pianos');
  return env || (existsSync(beside) ? beside : path.join(userData, 'pianos'));
}

/** One file of one piano, or null when it isn't there. Names that could leave the folder are refused. */
export async function readPianoFile(folder: string, id: unknown, file: unknown): Promise<Uint8Array | null> {
  if (typeof id !== 'string' || typeof file !== 'string' || !ID.test(id) || !FILE.test(file)) return null;
  return fs.readFile(path.join(folder, id, file)).catch(() => null);
}
