// One rule for every list of pieces (the Score picker, the Review list): title order and search (#8269).

/** Leading punctuation is ignored ('O Sole Mio files under O); "The" is not stripped (#9611). */
const titleKey = (title: string) => title.replace(/^[^\p{L}\p{N}]+/u, '');

export const compareTitles = (a: string, b: string): number =>
  titleKey(a).localeCompare(titleKey(b), undefined, { sensitivity: 'base', numeric: true });

/** Lower case, no accents, apostrophes closed up ("she'll" = "shell"), "saint" = "st". */
const words = (text: string): string[] =>
  text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().replace(/['’‘`]/g, '')
    .split(/[^\p{L}\p{N}]+/u).filter(Boolean).map((w) => (w === 'saint' ? 'st' : w));

/** Every word he typed is somewhere in the title, in any order; the last may be half typed. Nothing typed = everything. */
export function matchesSearch(title: string, query: string): boolean {
  const have = words(title);
  return words(query).every((q) => have.some((w) => w.includes(q) || (w === 'st' && 'saint'.startsWith(q))));
}

/** The score files the newest homework names (homework.json). */
export function homeworkFiles(homework: unknown): Set<string> {
  const items = (homework as { items?: unknown } | null)?.items;
  return new Set(
    (Array.isArray(items) ? items : []).flatMap((i: { kind?: unknown; file?: unknown } | null) =>
      (i?.kind === 'piece' && typeof i.file === 'string' ? [i.file] : [])),
  );
}

/** added.json: when each score joined the library, { "file.musicxml": "2026-12-17" }. Repairs reset file times, so they can't say. */
export function addedAt(added: unknown, file: string): number | null {
  const at = Date.parse(String((added as Record<string, unknown> | null)?.[file] ?? ''));
  return Number.isNaN(at) ? null : at;
}
