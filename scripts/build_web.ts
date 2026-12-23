// The tablet copy of the tutor (#7132): `npm run build:web` -> out/web/{index.html,pieces.js}.
//
// Chrome on the Fire tablet opens it straight from storage (file:///sdcard/MidiTutor/index.html):
// a file: page is a secure context and Web MIDI sees the Roland there, with no server and no
// network, so it works away from home. A file: page cannot fetch or load module files, so the
// whole app (code, CSS, piano samples) is inlined into one index.html; his pieces, homework and
// lesson notes go in pieces.js, a plain script the stand-in bridge (src/renderer/webBridge.ts)
// reads. Copy both to the tablet with scripts/deploy_tablet.sh.
//
// MIDITUTOR_PIECES_DIR picks the pieces folder (default ~/MidiTutor Pieces).
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { build } from 'vite';
import { listPiecesIn } from '../src/main/pieceLibrary';
import { parseNotebook } from '../src/shared/lessonNotebook';

const root = path.resolve(__dirname, '..');
const outDir = path.join(root, 'out', 'web');
const piecesDir = process.env.MIDITUTOR_PIECES_DIR || path.join(os.homedir(), 'MidiTutor Pieces');

async function readJson(file: string): Promise<unknown> {
  try {
    return JSON.parse(await fs.readFile(file, 'utf8'));
  } catch {
    return null;
  }
}

const readJsonl = async (file: string): Promise<Record<string, unknown>[]> =>
  (await fs.readFile(file, 'utf8').catch(() => ''))
    .split('\n')
    .flatMap((line) => {
      try {
        const e = line.trim() ? JSON.parse(line) : null;
        return e && typeof e === 'object' ? [e] : [];
      } catch {
        return [];
      }
    });

/**
 * Scan review on the tablet (#8260): each scanned piece's layout, the score's sha (of the file's
 * bytes, as the desk hashes it), the events logged so far (Pinocchio's outbox too) and trust. The
 * scan crops go in crops/<slug>.js, one per piece, as data: URLs: a file: page can't read pixels
 * of a file: image (the overlay's first-ink fit needs them), and loading one piece at a time
 * keeps 40+ MB of scans out of the Fire's memory.
 */
async function bakeReview(files: Set<string>) {
  const dir = path.join(piecesDir, 'review');
  const names = await fs.readdir(dir).catch(() => [] as string[]);
  const outbox = await readJsonl(path.join(dir, 'outbox.jsonl'));
  const trust = ((await readJson(path.join(piecesDir, 'trust.json'))) ?? {}) as Record<string, unknown>;
  const cropsDir = path.join(outDir, 'crops');
  await fs.mkdir(cropsDir, { recursive: true });
  const pieces: Record<string, unknown> = {};
  let cropBytes = 0;
  for (const name of names.sort()) {
    const slug = /^([a-z0-9][a-z0-9-]*)\.layout\.json$/.exec(name)?.[1];
    if (!slug || !files.has(`${slug}.musicxml`)) continue;
    const layout = (await readJson(path.join(dir, name))) as { systems?: { crop?: string }[] } | null;
    if (!layout?.systems?.length) continue;
    const crops: Record<string, string> = {};
    for (const s of layout.systems) {
      if (!s.crop || !/^review-pages\/[a-z0-9-]+\/[^/]+\.jpg$/.test(s.crop)) continue;
      const bytes = await fs.readFile(path.join(piecesDir, s.crop)).catch(() => null);
      if (bytes) crops[s.crop] = `data:image/jpeg;base64,${bytes.toString('base64')}`;
    }
    const js = `(window.__TUTOR_CROPS__ = window.__TUTOR_CROPS__ || {})[${JSON.stringify(slug)}] = ${JSON.stringify(crops)};\n`;
    await fs.writeFile(path.join(cropsDir, `${slug}.js`), js, 'utf8');
    cropBytes += js.length;
    const sha = createHash('sha256').update(await fs.readFile(path.join(piecesDir, `${slug}.musicxml`))).digest('hex');
    const events = [
      ...(await readJsonl(path.join(dir, `${slug}.events.jsonl`))),
      ...outbox.filter((e) => e.slug === slug).map(({ slug: _s, ...e }) => e),
    ];
    pieces[slug] = { sha, layout, events, trust: trust[`${slug}.musicxml`] ?? null };
  }
  console.log(`review: ${Object.keys(pieces).length} scanned pieces, crops ${(cropBytes / 1e6).toFixed(1)} MB`);
  return pieces;
}

/** #8543: what each score was built from, so his taps can be laid on it. Only where the list has been. */
async function bakeBuilt(files: string[]) {
  const out: Record<string, { tag: string; manifest: unknown }> = {};
  const sum = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex').slice(0, 16);
  for (const file of files.filter((f) => f.endsWith('.musicxml'))) {
    const name = `${file.slice(0, -'.musicxml'.length)}.${sum(await fs.readFile(path.join(piecesDir, file)))}.json`;
    const text = await fs.readFile(path.join(piecesDir, 'master', name)).catch(() => null);
    if (text) out[file] = { tag: sum(text), manifest: JSON.parse(text.toString('utf8')) };
  }
  return out;
}

async function bakePieces(): Promise<{ count: number; bytes: number }> {
  // #8543: the key for his fingers and ties; no file = switched off, and the tablet is as it was.
  const editsKey = (await fs.readFile(path.join(os.homedir(), '.config', 'miditutor', 'tablet-edits-key'), 'utf8').catch(() => '')).trim() || undefined;
  const listed = await listPiecesIn(piecesDir);
  const built = editsKey ? await bakeBuilt(listed.map((p) => p.file)) : {};
  const pieces = listed.map((p) => (built[p.file] ? { ...p, built: built[p.file] } : p));
  const homework = await readJson(path.join(piecesDir, 'homework.json'));
  let notebook: unknown[] = [];
  try {
    notebook = parseNotebook(await fs.readFile(path.join(piecesDir, 'lesson-notebook.jsonl'), 'utf8'));
  } catch {
    // no notebook yet
  }
  // The status beacon's address on the home LAN (#7132): kept out of the public repo, read from
  // MIDITUTOR_BEACON_URL or ~/.config/miditutor/beacon (one line). None = the beacon stays off.
  const beacon = process.env.MIDITUTOR_BEACON_URL
    || (await fs.readFile(path.join(os.homedir(), '.config', 'miditutor', 'beacon'), 'utf8').catch(() => '')).trim()
    || undefined;
  const review = await bakeReview(new Set(pieces.map((p) => p.file)));
  const added = await readJson(path.join(piecesDir, 'added.json')); // #8269: Review's "Recently added"
  const data = { builtAt: new Date().toISOString(), pieces, homework, notebook, added, beacon, editsKey, review };
  const js = `window.__TUTOR_WEB__ = ${JSON.stringify(data)};\n`;
  await fs.writeFile(path.join(outDir, 'pieces.js'), js, 'utf8');
  // #8301: names this build; an open tutor tab reads it on coming back into view and reloads when it differs.
  await fs.writeFile(path.join(outDir, 'stamp.js'), `window.__TUTOR_STAMP__ = ${JSON.stringify(data.builtAt)};\n`, 'utf8');
  return { count: pieces.length, bytes: js.length };
}

/** Inline the built module script and stylesheet so index.html stands alone on file:. */
async function inlineAssets(): Promise<number> {
  const htmlPath = path.join(outDir, 'index.html');
  let html = await fs.readFile(htmlPath, 'utf8');
  const read = (ref: string) => fs.readFile(path.join(outDir, ref), 'utf8');

  const css = /<link rel="stylesheet"[^>]*href="\.\/([^"]+)"[^>]*>/.exec(html);
  if (css) {
    const text = await read(css[1]);
    html = html.replace(css[0], () => `<style>${text}</style>`);
  }
  const js = /<script type="module"[^>]*src="\.\/([^"]+)"[^>]*><\/script>/.exec(html);
  if (!js) throw new Error('no module script in the built index.html');
  const code = (await read(js[1])).replace(/<\/script/gi, '<\\/script');
  html = html.replace(js[0], '');
  // Module scripts run deferred, after the page is parsed; keep that by putting it last in body.
  html = html.replace('</body>', () => `<script type="module">${code}</script>\n</body>`);
  // pieces.js is a classic script, so it has run before the module starts.
  html = html.replace('</head>', '<script src="pieces.js"></script>\n</head>');
  if (/(src|href)="\.\/assets\//.test(html)) throw new Error('index.html still points at ./assets after inlining');
  await fs.writeFile(htmlPath, html, 'utf8');
  await fs.rm(path.join(outDir, 'assets'), { recursive: true, force: true });
  return html.length;
}

async function main() {
  // mode 'web' is not 'production', so without this Vite ships React's development build (jsxDEV
  // with a debug stack per element): every note re-render cost ~10x and froze the tablet (#7132).
  process.env.NODE_ENV = 'production';
  await build({
    root,
    configFile: path.join(root, 'vite.renderer.config.ts'),
    mode: 'web',
    base: './',
    // Tone.js opens Web Audio on import, which hangs the tablet's Chrome: build it out (toneOff.ts).
    resolve: { alias: { tone: path.join(root, 'src', 'renderer', 'audio', 'toneOff.ts') } },
    logLevel: 'warn',
    build: {
      outDir,
      emptyOutDir: true,
      // Every asset (piano samples, fonts) becomes a data: URL: a file: page cannot fetch files.
      assetsInlineLimit: () => true,
      cssCodeSplit: false,
      modulePreload: false,
      rollupOptions: { output: { inlineDynamicImports: true } },
    },
  });
  const htmlBytes = await inlineAssets();
  const baked = await bakePieces();
  console.log(`out/web/index.html ${(htmlBytes / 1e6).toFixed(1)} MB; pieces.js ${baked.count} pieces from ${piecesDir} (${(baked.bytes / 1e6).toFixed(1)} MB)`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
