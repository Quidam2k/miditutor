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

async function bakePieces(): Promise<{ count: number; bytes: number }> {
  const pieces = await listPiecesIn(piecesDir);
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
  const data = { builtAt: new Date().toISOString(), pieces, homework, notebook, beacon };
  const js = `window.__TUTOR_WEB__ = ${JSON.stringify(data)};\n`;
  await fs.writeFile(path.join(outDir, 'pieces.js'), js, 'utf8');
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
