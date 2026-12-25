import { readFileSync } from 'node:fs';
import path from 'node:path';
import type { CopyInfo } from '../shared/copyInfo';

export interface CopyFile {
  info: CopyInfo;
  /** Its own data and scores (paths in the file are relative to the program's folder). */
  data?: string;
  pieces?: string;
  /** Sound device buffer in samples, to bring the key-to-sound delay down where that is needed. */
  audioBuffer?: number;
}

/** `copy.json` beside the program (src/shared/copyInfo.ts); an ordinary app has none. */
export function readCopyFile(exe: string): CopyFile {
  const folder = path.dirname(exe);
  let raw: Record<string, unknown>;
  try {
    raw = JSON.parse(readFileSync(path.join(folder, 'copy.json'), 'utf8'));
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== 'ENOENT') console.error('[copy] copy.json is unreadable, ignored:', err);
    return { info: {} };
  }
  const place = (v: unknown) => (typeof v === 'string' && v ? path.resolve(folder, v) : undefined);
  const text = (v: unknown) => (typeof v === 'string' ? v : undefined);
  return {
    info: {
      machine: text(raw.machine), piano: text(raw.piano),
      practiceOnly: raw.practiceOnly === true, soundKeys: raw.soundKeys === true, oneOctave: raw.oneOctave === true,
    },
    data: place(raw.data),
    pieces: place(raw.pieces),
    audioBuffer: Number.isInteger(raw.audioBuffer) && (raw.audioBuffer as number) > 0 ? (raw.audioBuffer as number) : undefined,
  };
}
