// A Remote over two folders, standing in for ssh and scp to the Mac (#9666, #8535).
import { cp, mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { Remote, ScoreChanged } from '../src/main/review';

export const folderRemote = (lib: string, pin: string): Remote => ({
  outbox: () => readFile(path.join(pin, 'review', 'outbox.jsonl'), 'utf8').catch(() => ''),
  readScore: (slug) => readFile(path.join(pin, `${slug}.musicxml`)).catch(() => null),
  replaceScore: async (slug, bytes, was) => {
    const file = path.join(pin, `${slug}.musicxml`);
    const now = await readFile(file).catch(() => null);
    if (was === null ? now !== null : !now?.equals(was)) throw new ScoreChanged();
    if (now) {
      await mkdir(path.join(pin, 'review', 'score-backups'), { recursive: true });
      await writeFile(path.join(pin, 'review', 'score-backups', `${slug}.backup`), now);
    }
    await writeFile(file, bytes);
  },
  // As scp does: whatever it is told to copy, it copies.
  push: async (rels) => {
    for (const rel of rels) await cp(path.join(lib, rel), path.join(pin, rel), { recursive: true });
  },
});
