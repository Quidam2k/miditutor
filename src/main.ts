import { app, BrowserWindow, dialog, ipcMain, OpenDialogOptions, powerSaveBlocker, screen, session } from 'electron';
import os from 'node:os';
import { createWriteStream, mkdirSync, WriteStream } from 'node:fs';
import fs from 'node:fs/promises';
import path from 'node:path';
import started from 'electron-squirrel-startup';
import { TutorApi, loadOrCreateToken, RendererCommand } from './main/tutorApi';
import { Recorder, outputSize } from './main/recorder';
import { AutoInvite, InviteTimer, isKeyNote, postLive, postPantheon } from './main/invite';
import { ErrorReporter } from './main/errorReport';
import { KeepAwake } from './main/keepAwake';
import { startTabletQuiet } from './main/tabletQuiet';
import { pianosFolder, readPianoFile } from './main/pianos';
import { readCopyFile } from './main/copyFile';
import { onSomeDisplay, sessionFiles, WindowState } from './main/sessionFiles';
import { Review, mirrorConfig, reviewConfig, sshRemote } from './main/review';
import {
  MUSICXML_EXTENSIONS,
  isScoreXml,
  pieceFileName,
  titleFromPath,
} from './shared/pieceFiles';
import { listPiecesIn, readMixes, readScoreFile, readTrust, readVersions } from './main/pieceLibrary';
import { confirmedLines, paperPageStarts } from './shared/binderPrint';
import { parseNotebook } from './shared/lessonNotebook';
import { sendToPaper } from './main/binderPaper';
import { UnsavedQueue, backupOnce, checkPieceStem, resolveScoreFile, serial, writeFileAtomic } from './main/scoreFiles';
import { applyTrust, mixPlanOf, parseMixes } from './shared/versions';
import {
  UpdateResult, athenaLayout, exeAfterFailure, layoutFor, probeStaged, readBuildInfo, relaunchArgs, removeStaged, stagedExe, swapByCopy, swapByRename, updateStatus, updateStep,
} from './main/update';

if (started) {
  app.quit();
}

// #9100: the Update button's probe of a staged build: say which build this is and leave, before any
// data folder, window or tutor API (src/main/update.ts probeStaged).
if (updateStep(process.argv) === 'probe') {
  console.log(JSON.stringify(readBuildInfo(path.join(process.resourcesPath, 'build-info.json'))));
  app.exit(0);
}

// #6294: a copy in its own folder keeps its data there, too (before anything reads userData).
const copy = readCopyFile(app.getPath('exe'));
if (copy.data) {
  mkdirSync(copy.data, { recursive: true });
  app.setPath('userData', copy.data);
}
if (copy.audioBuffer) app.commandLine.appendSwitch('audio-buffer-size', String(copy.audioBuffer));
ipcMain.on('copy:info', (e) => { e.returnValue = copy.info; });

// #9100 the Update button (src/main/update.ts). build-info.json is written at package time (forge.config.ts).
const running = readBuildInfo(path.join(process.resourcesPath, 'build-info.json'));
const step = updateStep(process.argv);
const finishing = step === 'finish';
const updateResultFile = () => path.join(app.getPath('userData'), 'update-result.json');
const writeUpdateResult = (r: UpdateResult) =>
  fs.writeFile(updateResultFile(), JSON.stringify(r, null, 1)).catch((err) => console.error('[update] result not written:', err));

// Windows: this is the staged copy, started by the old one's relaunch. No window, no tutor API:
// swap app for app.ready (putting app back on any failure), then start app\MidiTutor.exe.
async function finishUpdate() {
  const exe = app.getPath('exe');
  if (path.basename(path.dirname(exe)).toLowerCase() !== 'app.ready') {
    console.error('[update] --miditutor-update=finish is only for the staged copy in app.ready');
    app.exit(1);
    return;
  }
  const layout = athenaLayout(path.dirname(path.dirname(exe)), path.basename(exe));
  const from = readBuildInfo(path.join(layout.live, 'resources', 'build-info.json'));
  const at = new Date().toISOString();
  let result: UpdateResult;
  try {
    await swapByCopy(layout);
    result = { ok: true, at, from: from?.sha, to: running?.sha };
  } catch (err) {
    result = { ok: false, at, from: from?.sha, to: running?.sha, error: String((err as Error)?.message ?? err) };
  }
  console.log('[update] finish:', JSON.stringify(result));
  await writeUpdateResult(result);
  // Never leave him with nothing: after a failure start whichever copy is whole (src/main/update.ts).
  app.relaunch({ execPath: result.ok ? layout.exe : exeAfterFailure(layout), args: relaunchArgs(process.argv, result.ok ? 'done' : 'failed') });
  app.exit(0);
}
if (finishing) void finishUpdate();

const updateLayout = finishing ? null : layoutFor(app.getPath('exe'), process.platform, app.getPath('home'));
let lastUpdate: UpdateResult | null = null;
if (step === 'done' || step === 'failed') {
  fs.readFile(updateResultFile(), 'utf8')
    .then((raw) => {
      lastUpdate = JSON.parse(raw);
      console.log('[update] this launch follows an update:', raw.replace(/\s+/g, ' '));
    })
    .catch(() => { lastUpdate = { ok: step === 'done', at: new Date().toISOString() }; });
  // Athena: the staged folder was copied into app; it is not needed now.
  if (step === 'done' && updateLayout?.kind === 'athena') {
    setTimeout(() => removeStaged(updateLayout).catch((err) => console.error('[update] app.ready not removed:', err)), 30_000);
  }
}
let updating = false;

// Web MIDI is gated behind a Chromium permission. Without a handler that
// grants 'midi'/'midiSysex', navigator.requestMIDIAccess() (used by WebMidi.js)
// is denied and no keyboard input ever reaches the renderer.
// Scoped to the app's own origin (dev = the Vite server, prod = file://) so we
// never grant MIDI to arbitrary remote content the window might navigate to.
// The request handler gets a full URL ("http://localhost:5173/"), the check
// handler an origin; normalise both before comparing.
const isOwnOrigin = (origin: string | undefined): boolean => {
  if (!origin) return false;
  if (MAIN_WINDOW_VITE_DEV_SERVER_URL) {
    try {
      if (new URL(origin).origin === new URL(MAIN_WINDOW_VITE_DEV_SERVER_URL).origin) return true;
    } catch {
      /* fall through to file:// check */
    }
  }
  return origin.startsWith('file://');
};

const isMidiPermission = (permission: string): boolean =>
  permission === 'midi' || permission === 'midiSysex';

const grantMidiPermissions = () => {
  const ses = session.defaultSession;
  ses.setPermissionRequestHandler((_wc, permission, callback, details) => {
    callback(isMidiPermission(permission) && isOwnOrigin(details.requestingUrl));
  });
  ses.setPermissionCheckHandler((_wc, permission, requestingOrigin) => {
    return isMidiPermission(permission) && isOwnOrigin(requestingOrigin);
  });
};

// Tutor API: lets the Pantheon personas see what is played and put tasks/pieces
// on screen. Loopback only (reach it remotely through an SSH tunnel), bearer
// token in userData/api-token. /inject is for tests and is off in packaged
// builds unless MIDITUTOR_ALLOW_INJECT=1.
let mainWindow: BrowserWindow | null = null;
let tutorApi: TutorApi | null = null;

// #6771 (asg 14108): every error reaches Pantheon by itself (POST /api/debug-log, flavor miditutor,
// tag MidiTutorError), so he never has to stop playing to report one. Also one 'app-error' line
// in the day log. Hidden test copies only log, unless MIDITUTOR_REPORT_ERRORS=1.
const sendErrors = process.env.MIDITUTOR_HIDDEN !== '1' || process.env.MIDITUTOR_REPORT_ERRORS === '1';
let errorReporter: ErrorReporter | null = null;
const reporter = () =>
  (errorReporter ??= new ErrorReporter({
    outboxPath: path.join(app.getPath('userData'), 'error-outbox.jsonl'),
    version: app.getVersion(),
    machine: process.env.MIDITUTOR_MACHINE || copy.info.machine || os.hostname(),
    log: (ev) =>
      tutorApi?.onEvent({
        kind: 'app-error', timestamp: Date.parse(ev.timestamp), where: ev.extras.where,
        message: ev.message, piece: ev.extras.piece, count: ev.extras.count,
      }),
    send: async (events, sessionId) => {
      if (!sendErrors) return { ok: false, error: 'not sent from a hidden test copy' };
      const url = await pantheonUrl();
      if (!url) return { ok: false, error: 'no Pantheon url' };
      const body = { flavor: 'miditutor', session_id: sessionId, device_id: `miditutor-${os.hostname()}`, events };
      return postPantheon('/api/debug-log', body, { url, token: apiToken, certPem: await pantheonCert(), timeoutMs: 8000 });
    },
  }));
const reportError = (where: string, err: unknown, piece: string | null = null) => {
  try {
    const message = err instanceof Error ? err.message : typeof err === 'string' ? err : JSON.stringify(err) ?? String(err);
    reporter().report({ where, message, piece, stack: err instanceof Error ? err.stack ?? null : null });
  } catch (e) {
    console.warn('[errorReport] could not report:', (e as Error).message);
  }
};
process.on('uncaughtException', (err) => {
  console.error('[main] uncaught:', err);
  reportError('main uncaught', err);
});
process.on('unhandledRejection', (err) => {
  console.error('[main] unhandled rejection:', err);
  reportError('main unhandled rejection', err);
});

// A failure the renderer expects and handles is not an error: a piece with no review files.
const expectedIpcError = (channel: string, err: unknown) =>
  channel.startsWith('review:') && (err as NodeJS.ErrnoException)?.code === 'ENOENT';

/** ipcMain.handle, but a handler that throws is reported (channel + message) before the renderer sees it. */
const handle = (channel: string, listener: Parameters<typeof ipcMain.handle>[1]) =>
  ipcMain.handle(channel, async (e, ...args) => {
    try {
      return await listener(e, ...args);
    } catch (err) {
      if (!expectedIpcError(channel, err)) {
        const piece = /^(pieces|review):/.test(channel) && typeof args[0] === 'string' ? args[0] : null;
        reportError(`ipc ${channel}`, err, piece);
      }
      throw err;
    }
  });


// His pieces live as files in ~/MidiTutor Pieces (#9477): the Score tab lists
// every score there, Open starts there, and a pushed piece is saved there so it
// survives a restart. Not ~/Documents: macOS privacy-gates that folder for an
// unsigned app, and the listing came back empty on Pinocchio.
// MIDITUTOR_PIECES_DIR points tests at a scratch folder.
/** #6112: the lesson notebook entries; an absent or unreadable file is an empty notebook. */
async function readNotebook() {
  try {
    return parseNotebook(await fs.readFile(path.join(piecesDir(), 'lesson-notebook.jsonl'), 'utf8'));
  } catch {
    return [];
  }
}

const piecesDir = () =>
  process.env.MIDITUTOR_PIECES_DIR || copy.pieces || path.join(app.getPath('home'), 'MidiTutor Pieces');

// The renderer splices the mix (it has the DOM); main checks it belongs to an aligned song and writes it.
// #9988: his fingering edit, written back over a score already in the pieces folder.
// #6654: any plain file stem in the folder (pushed pieces are named by title), checked to stay
// inside it, and written atomically.
// Writes go one at a time, in the order asked, so an older score never lands over a newer one.
const scoreWrites = serial();
const writeScore = (stem: string, musicxml: string) =>
  scoreWrites(async () => {
    const file = await resolveScoreFile(piecesDir(), stem);
    if (!isScoreXml(musicxml)) throw new Error('not a MusicXML score');
    // Todd msg 65534: the day's first edit keeps a copy of the file as it was (userData, never synced).
    const now = new Date();
    const day = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
    await backupOnce(file, path.join(app.getPath('userData'), 'score-backups'), day);
    await writeFileAtomic(file, musicxml);
  });

// #6654: finger edits a save refused, kept by note position until a save works. In userData,
// not the Pieces folder, so a sync from the desk never touches it.
let unsavedQueue: UnsavedQueue | null = null;
const unsaved = () => (unsavedQueue ??= new UnsavedQueue(path.join(app.getPath('userData'), 'unsaved-edits.json'), piecesDir));

// #5723 binder print. The review layout (pushed from the desk with the score) says where
// his paper's pages start and how many lines he has confirmed; no layout = no page breaks.
const binderInfo = async (slug: string) => {
  checkPieceStem(slug);
  const dir = path.join(piecesDir(), 'review');
  const read = (name: string) => fs.readFile(path.join(dir, name), 'utf8').catch(() => '');
  let layout: unknown = null;
  try {
    layout = JSON.parse(await read(`${slug}.layout.json`) || 'null');
  } catch {
    layout = null;
  }
  return { pageStarts: paperPageStarts(layout), ...confirmedLines(layout, await read(`${slug}.events.jsonl`)) };
};

// Renders the renderer's print HTML in a hidden window: the PDF goes next to the pieces
// (print/<slug>-binder.pdf), then the system print dialog opens, two-sided long-edge.
// MIDITUTOR_PRINT_NO_DIALOG=1 (tests) stops after the PDF.
const printBinder = async (slug: string, html: string) => {
  checkPieceStem(slug);
  if (typeof html !== 'string' || !html.startsWith('<!DOCTYPE html>')) throw new Error('not a print page');
  const dir = path.join(piecesDir(), 'print');
  await fs.mkdir(dir, { recursive: true });
  const page = path.join(dir, `${slug}-binder.html`);
  const pdf = path.join(dir, `${slug}-binder.pdf`);
  await fs.writeFile(page, html, 'utf8');
  const win = new BrowserWindow({ show: false, webPreferences: { javascript: false, sandbox: true } });
  try {
    await win.loadFile(page);
    const data = await win.webContents.printToPDF({ pageSize: 'Letter', printBackground: true, margins: { marginType: 'none' } });
    await fs.writeFile(pdf, data);
    let sent: { printer: string; job: string } | undefined;
    if (process.env.MIDITUTOR_PRINT_NO_DIALOG !== '1') {
      if (process.platform === 'darwin') {
        // The Mac has no print dialog worth trusting: lp with duplex long-edge forced (#6090).
        sent = await sendToPaper(pdf, `${slug} binder`);
      } else {
        await new Promise<void>((resolve) =>
          win.webContents.print({ silent: false, printBackground: true, duplexMode: 'longEdge', margins: { marginType: 'none' } }, (ok, why) => {
            if (!ok && why && why !== 'Print job canceled') console.warn('[print] binder:', why);
            resolve();
          }));
      }
    }
    return { pdf, bytes: data.length, sent };
  } finally {
    win.destroy();
  }
};

// #6584: the single-sided teacher PDF (print/<slug>-pages.pdf). A file only: never a print dialog,
// never lp, never sent anywhere.
const savePagesPdf = async (slug: string, html: string) => {
  checkPieceStem(slug);
  if (typeof html !== 'string' || !html.startsWith('<!DOCTYPE html>')) throw new Error('not a print page');
  const dir = path.join(piecesDir(), 'print');
  await fs.mkdir(dir, { recursive: true });
  const page = path.join(dir, `${slug}-pages.html`);
  const pdf = path.join(dir, `${slug}-pages.pdf`);
  await fs.writeFile(page, html, 'utf8');
  const win = new BrowserWindow({ show: false, webPreferences: { javascript: false, sandbox: true } });
  try {
    await win.loadFile(page);
    const data = await win.webContents.printToPDF({ pageSize: 'Letter', printBackground: true, margins: { marginType: 'none' } });
    await fs.writeFile(pdf, data);
    return { pdf, bytes: data.length };
  } finally {
    win.destroy();
  }
};

const saveMix = async (slug: string, mix: { harder: string; choice: unknown; musicxml: string; trust: unknown }) => {
  const dir = piecesDir();
  // Same view as the picker: no mix from a hidden or no_mix Harder version (#9794).
  const group = applyTrust(await readVersions(dir), await readTrust(dir)).versions[slug];
  const plan = group && mixPlanOf(group);
  if (!plan || plan.harder !== mix.harder) throw new Error(`${slug} has no My mix`);
  if (!isScoreXml(mix.musicxml)) throw new Error('The mix is not a MusicXML score');
  const file = `${slug}-my-mix.musicxml`;
  const saved = parseMixes({ [slug]: { file, harder: mix.harder, choice: mix.choice, trust: mix.trust } })[slug];
  if (!saved || saved.choice.length !== plan.sections.length) throw new Error('The mix choices do not fit its sections');
  await fs.writeFile(path.join(dir, file), mix.musicxml, 'utf8');
  const mixes = { ...(await readMixes(dir)), [slug]: saved };
  await fs.writeFile(path.join(dir, 'mixes.json'), JSON.stringify(mixes, null, 2) + '\n', 'utf8');
  tutorApi?.onEvent({ kind: 'pieces', timestamp: Date.now(), dir, mix: file, choice: saved.choice });
  return { file };
};

const listPieces = () => listPiecesIn(piecesDir(), (ev) => tutorApi?.onEvent(ev));

const savePiece = async (title: string, musicxml: string) => {
  if (copy.info.practiceOnly) return; // #6294: shown, not kept
  await fs.mkdir(piecesDir(), { recursive: true });
  await fs.writeFile(path.join(piecesDir(), pieceFileName(title)), musicxml, 'utf8');
};

// Take recorder (#9574): the window's own frames -> bundled ffmpeg, plus piano
// audio the renderer renders from his MIDI after Stop. Saved to ~/Movies/MidiTutor
// (Videos\MidiTutor on Windows). beginFrameSubscription needs no Screen
// Recording permission, unlike desktopCapturer.
const ffmpegPath = () => {
  if (process.env.MIDITUTOR_FFMPEG) return process.env.MIDITUTOR_FFMPEG;
  const name = process.platform === 'win32' ? 'ffmpeg.exe' : 'ffmpeg';
  return app.isPackaged
    ? path.join(process.resourcesPath, name)
    : path.join(app.getAppPath(), 'node_modules', 'ffmpeg-static', name);
};
const recordingsDir = () =>
  process.env.MIDITUTOR_RECORDINGS_DIR || path.join(app.getPath('videos'), 'MidiTutor');

// The renderer streams a take's PCM back in chunks; each take waits here until done.
const pendingAudio = new Map<string, {
  out: WriteStream;
  resolve: (fmt: { sampleRate: number; channels: number }) => void;
  reject: (err: Error) => void;
  timer: ReturnType<typeof setTimeout>;
}>();

const settleAudio = (id: string, err: Error | null, fmt?: { sampleRate: number; channels: number }) => {
  const pending = pendingAudio.get(id);
  if (!pending) return;
  pendingAudio.delete(id);
  clearTimeout(pending.timer);
  if (err || !fmt) {
    pending.out.destroy();
    pending.reject(err ?? new Error('no audio'));
  } else {
    pending.out.end((e?: Error | null) => (e ? pending.reject(e) : pending.resolve(fmt)));
  }
};

// Built once the app is ready (app paths), in startTutorApi.
let recorder!: Recorder;
const makeRecorder = () => new Recorder({
  ffmpegPath: ffmpegPath(),
  outDir: recordingsDir(),
  frames: (size) => {
    const wc = mainWindow?.webContents;
    if (!wc) throw new Error('no window');
    return {
      subscribe: (cb) => wc.beginFrameSubscription(false, (image) =>
        cb(() => image.resize({ ...size, quality: 'good' }).toBitmap())),
      unsubscribe: () => { if (!wc.isDestroyed()) wc.endFrameSubscription(); },
    };
  },
  renderAudio: ({ id, events, durationMs, pcmPath }) => new Promise((resolve, reject) => {
    if (!mainWindow) return reject(new Error('no window'));
    // A minute of audio renders in well under a second; allow generously for long takes.
    const timer = setTimeout(() => settleAudio(id, new Error('render timed out')), 60_000 + durationMs);
    const out = createWriteStream(pcmPath);
    out.on('error', (err) => settleAudio(id, err));   // disk full, permissions
    pendingAudio.set(id, { out, resolve, reject, timer });
    mainWindow.webContents.send('tutor:command', { type: 'render-take', id, events, durationMs });
  }),
  onStatus: (status) => mainWindow?.webContents.send('tutor:command', { type: 'recording', status }),
  onEvent: (ev) => tutorApi?.onEvent({ kind: 'recording', timestamp: Date.now(), ...ev }),
});

const startTake = () => {
  if (!mainWindow) throw new Error('no window');
  const [width, height] = mainWindow.getContentSize();
  return recorder.start(outputSize(width, height));
};

// The button does not wait for the save; the status push reports it.
const stopTake = () => {
  recorder.stop().catch((err) => console.warn('[recorder] take failed:', (err as Error).message));
};

// "Bring in the tutor" (#5154): his button asks the companion server to open the tutor link
// and bring the assistants in; it ends 10 min after his last note, or on a second press.
// Pantheon also polls /state and tears down on its own. The address and Solace's
// self-signed cert (pinned) are files deploy writes into userData; env overrides for tests.
const readSetting = async (name: string, env: string | undefined): Promise<string> => {
  if (env) return env;
  try {
    return (await fs.readFile(path.join(app.getPath('userData'), name), 'utf8')).trim();
  } catch {
    return '';
  }
};
const pantheonUrl = async () =>
  (await readSetting('pantheon-url', process.env.MIDITUTOR_PANTHEON_URL)) || '';
const pantheonCert = async () => {
  const file = process.env.MIDITUTOR_PANTHEON_CERT;
  if (file) return fs.readFile(file, 'utf8').catch(() => null);
  return (await readSetting('pantheon-cert.pem', undefined)) || null;
};

let apiToken = '';
let inviteSentAt = 0;
// #5522: the display stays lit while he plays (MIDI isn't "activity" to macOS idle sleep).
const keepAwake = new KeepAwake({
  blocker: { start: () => powerSaveBlocker.start('prevent-display-sleep'), stop: (id) => powerSaveBlocker.stop(id) },
});
const inviteIdleMs = Number(process.env.MIDITUTOR_INVITE_IDLE_MS ?? 10 * 60_000);
// #5154 auto-invite: on by default on macOS (Pinocchio, the Mac at the piano). Review on Solace never
// brings the tutor in (Todd msg 57814). Flip with an `auto-invite` file (on/off) in userData, or
// MIDITUTOR_AUTO_INVITE. Set once the setting is read at startup.
let autoInvite = new AutoInvite({ enabled: false, idleMs: inviteIdleMs });
const invite = new InviteTimer({
  idleMs: inviteIdleMs,
  onIdle: () => {
    endInvite('idle');
    mainWindow?.webContents.send('tutor:command', { type: 'invite', state: invite.state() });
  },
});

// Off locally whatever Pantheon says: its poll sees invite.active false and tears down.
const endInvite = (reason: 'button' | 'idle' | 'quit') => {
  invite.stop();
  tutorApi?.onEvent({ kind: 'invite-off', timestamp: Date.now(), reason });
  void tellPantheon('off');
};

const tellPantheon = async (action: 'on' | 'off') => {
  const result = await postLive(action, { url: await pantheonUrl(), token: apiToken, certPem: await pantheonCert() });
  if (!result.ok) {
    console.warn(`[invite] Pantheon ${action} failed:`, result.error);
    reportError(`invite ${action}`, result.error);
    tutorApi?.onEvent({ kind: 'invite-error', timestamp: Date.now(), action, error: result.error });
  }
  return result;
};

const beginInvite = (reason: 'button' | 'notes') => {
  invite.start();
  tutorApi?.onEvent({ kind: 'invite-on', timestamp: Date.now(), reason });
  mainWindow?.webContents.send('tutor:command', { type: 'invite', state: invite.state() });
};

const autoStartInvite = async () => {
  let ok = false;
  try {
    ok = (await tellPantheon('on')).ok;
  } catch (err) {
    console.warn('[invite] auto on failed:', (err as Error).message);
  } finally {
    autoInvite.settled(ok, Date.now());
  }
  if (ok && !invite.state().active) beginInvite('notes');
};

const toggleInvite = async () => {
  if (invite.state().active) {
    autoInvite.manualOff(Date.now());
    endInvite('button');
    return { state: invite.state() };
  }
  const result = await tellPantheon('on');
  if (!result.ok) return { state: invite.state(), error: "Couldn't reach Pantheon" };
  beginInvite('button');
  return { state: invite.state() };
};

const startTutorApi = () => {
  recorder = makeRecorder();
  handle('recorder:status', () => recorder.status());
  handle('recorder:toggle', () => {
    if (recorder.status().state === 'recording') {
      stopTake();
    } else {
      startTake();
    }
    return recorder.status();
  });
  ipcMain.on('recorder:pcm', (_e, { id, data }: { id: string; data: Uint8Array }) => {
    pendingAudio.get(id)?.out.write(Buffer.from(data.buffer, data.byteOffset, data.byteLength));
  });
  ipcMain.on('recorder:pcm-done', (_e, msg: { id: string; sampleRate?: number; channels?: number; error?: string }) => {
    if (msg.error || !msg.sampleRate || !msg.channels) settleAudio(msg.id, new Error(msg.error ?? 'bad audio'));
    else settleAudio(msg.id, null, { sampleRate: msg.sampleRate, channels: msg.channels });
  });
  ipcMain.on('keepAwake:set', (_e, on: unknown) => keepAwake.setEnabled(on === true));
  handle('invite:status', () => ({ state: invite.state() }));
  handle('invite:toggle', toggleInvite);
  handle('pieces:list', listPieces);
  handle('pieces:saveMix', (_e, slug: string, mix) => saveMix(slug, mix));
  handle('pieces:writeScore', (_e, slug: string, musicxml: string) => writeScore(slug, musicxml));
  handle('pieces:unsavedAdd', (_e, stem: string, edits: unknown) => unsaved().add(stem, Array.isArray(edits) ? edits : []));
  handle('pieces:unsavedFor', (_e, stem: string) => unsaved().for(stem));
  handle('pieces:unsavedClear', (_e, stem: string, upTo: unknown) => unsaved().clear(stem, typeof upTo === 'number' ? upTo : null));
  handle('pieces:unsavedFailed', (_e, stem: string) => unsaved().failed(stem));
  handle('pieces:binderInfo', (_e, slug: string) => binderInfo(slug));
  handle('pieces:printBinder', (_e, slug: string, html: string) => printBinder(slug, html));
  handle('pieces:savePagesPdf', (_e, slug: string, html: string) => savePagesPdf(slug, html));
  // JP's newest lesson entry, written by scripts/homework_sync.py; null until the first sync (#5058).
  // #6112: the lesson notebook (lesson-notebook.jsonl, written by scripts/lesson_notebook_add.py), newest first.
  handle('notebook:get', readNotebook);
  handle('homework:get', async () => {
    try {
      return JSON.parse(await fs.readFile(path.join(piecesDir(), 'homework.json'), 'utf8'));
    } catch {
      return null;
    }
  });
  handle('piece:open', async () => {
    await fs.mkdir(piecesDir(), { recursive: true }).catch(() => undefined);
    const options: OpenDialogOptions = {
      title: 'Open piece',
      defaultPath: piecesDir(),
      properties: ['openFile'],
      filters: [{ name: 'MusicXML score', extensions: [...MUSICXML_EXTENSIONS] }],
    };
    const picked = mainWindow
      ? await dialog.showOpenDialog(mainWindow, options)
      : await dialog.showOpenDialog(options);
    const filePath = picked.filePaths[0];
    if (picked.canceled || !filePath) return null;
    return { title: titleFromPath(filePath), musicxml: await readScoreFile(filePath) };
  });
  // Scan review (#9664): the desk, when started with --review-library=<dir> (and
  // --review-pinocchio=<ssh host> to take Pinocchio's marks); Pinocchio, once the
  // desk has synced a review folder into his pieces folder (#9666).
  const deskCfg = reviewConfig(process.argv, app.getAppPath());
  const reviewCfg = deskCfg ?? mirrorConfig(piecesDir(), copy.info.practiceOnly);
  const review = reviewCfg
    ? new Review(reviewCfg, deskCfg?.pinocchio ? sshRemote(deskCfg.pinocchio, deskCfg.library) : null)
    : null;
  handle('review:info', () => (review ? { library: review.library, mirror: review.mirror, startHere: review.startHere } : null));
  if (review) {
    handle('review:list', () => review.list());
    handle('review:notSent', () => review.notSent());
    handle('review:piece', (_e, slug: string) => review.ensureLayout(slug));
    handle('review:crop', (_e, slug: string, rel: string) => review.crop(slug, rel));
    handle('review:append', (_e, slug: string, event: Record<string, unknown>) => review.append(slug, event));
    handle('review:accept', (_e, slug: string, proposal: string) => review.accept(slug, proposal));
    handle('review:recheck', (_e, slug: string, mark: string) => review.recheck(slug, mark));
    handle('review:proposal', (_e, slug: string, proposal: string) => review.proposalView(slug, proposal));
  }
  const send = (cmd: RendererCommand) => mainWindow?.webContents.send('tutor:command', cmd);
  // #8214: while the tablet tutor hears notes (Solace's beacon), this copy pauses listening.
  // Hidden test copies stay out of it unless a test names its own beacon file.
  const beaconFile = process.env.MIDITUTOR_BEACON_FILE;
  if (beaconFile || !hidden) {
    startTabletQuiet((on) => send({ type: 'tablet-quiet', on }), beaconFile ? { configPath: beaconFile } : {});
  }
  apiToken = loadOrCreateToken(app.getPath('userData'));
  void readSetting('auto-invite', process.env.MIDITUTOR_AUTO_INVITE).then((v) => {
    const on = v ? /^(on|1|true|yes)$/i.test(v) : process.platform === 'darwin';
    autoInvite = new AutoInvite({ enabled: on, idleMs: inviteIdleMs });
    console.log(`[invite] auto-invite on Roland notes: ${on ? 'on' : 'off'}`);
  });
  tutorApi = new TutorApi({
    port: Number(process.env.MIDITUTOR_PORT ?? 47800),
    token: apiToken,
    logDir: path.join(app.getPath('userData'), 'logs'),
    allowInject: !app.isPackaged || process.env.MIDITUTOR_ALLOW_INJECT === '1',
    sendToRenderer: send,
    savePiece: (title, musicxml) =>
      savePiece(title, musicxml).catch((err) => console.warn('[pieces] save failed:', (err as Error).message)),
    capture: async () => {
      if (!mainWindow) throw new Error('no window');
      return (await mainWindow.webContents.capturePage()).toPNG();
    },
    recorder: { status: () => recorder.status(), start: startTake, stop: () => recorder.stop() },
    invite,
    autoInvite: () => autoInvite.enabled,
    keepAwake,
    notebook: readNotebook,
  });
  ipcMain.on('tutor:note', (_e, ev) => {
    tutorApi?.onNote(ev);
    recorder.noteEvent(ev);
    if (ev?.kind === 'noteon') {
      keepAwake.noteOn();
      // #5154: only real keys (the Roland) bring the tutor in or keep it; the on-screen keyboard doesn't.
      if (!isKeyNote(ev.source)) return;
      if (autoInvite.shouldStart(Date.now(), invite.state().active, invite.lastNoteAt)) void autoStartInvite();
      invite.noteOn();
      // The button's "N min left" reads endsAt, which every note moves (#10171). It only
      // changes by the minute, so once a second is plenty for fast passages.
      const now = Date.now();
      if (invite.state().active && now - inviteSentAt >= 1000) {
        inviteSentAt = now;
        mainWindow?.webContents.send('tutor:command', { type: 'invite', state: invite.state() });
      }
    }
  });
  ipcMain.on('tutor:event', (_e, ev) => {
    tutorApi?.onEvent(ev);
    if (ev?.kind === 'pedal') recorder.pedalEvent({ down: !!ev.down, timestamp: ev.timestamp ?? Date.now() });
  });
  ipcMain.on('tutor:screen', (_e, st) => tutorApi?.onRendererState(st));
  // #6771: renderer errors (window error, unhandled rejection, a score that could not draw).
  ipcMain.on('app:error', (_e, x) => {
    const where = typeof x?.where === 'string' ? x.where.slice(0, 80) : 'unknown';
    const err = typeof x?.message === 'string' ? Object.assign(new Error(x.message), { stack: typeof x.stack === 'string' ? x.stack : undefined }) : x;
    reportError(`renderer ${where}`, err, typeof x?.piece === 'string' ? x.piece : null);
  });
  ipcMain.on('tutor:device', (_e, d) => tutorApi?.onDevice(d));
  // #9926: the tutor API port is this copy's single-instance claim. Another MidiTutor already holding it
  // (default 47800, or MIDITUTOR_PORT) means this copy exits quietly and logs it. It never focuses or raises
  // the running window. e2e runs on their own MIDITUTOR_PORT still start alongside.
  return tutorApi
    .start()
    .then((port) => {
      console.log(`[tutor-api] listening on 127.0.0.1:${port}`);
      return true;
    })
    .catch((err: NodeJS.ErrnoException) => {
      if (err?.code === 'EADDRINUSE') {
        console.log(`[single-instance] MidiTutor already holds port ${process.env.MIDITUTOR_PORT ?? 47800}; this copy exits (#9926)`);
        app.exit(0);
        return false;
      }
      console.error('[tutor-api] failed to start:', err);
      return true;
    });
};

const hidden = process.env.MIDITUTOR_HIDDEN === '1';
// #10236: a hidden copy (deploy check, tests) must not touch his place. MIDITUTOR_TEST_SESSION=1
// lets the relaunch e2e use it, on its own user data.
const useSession = !hidden || process.env.MIDITUTOR_TEST_SESSION === '1';
const files = () => sessionFiles(app.getPath('userData'));

handle('update:status', () => ({ ...updateStatus(updateLayout, running), last: lastUpdate }));
// #9100: his press. Karen's guard: one swap at a time, however often it is pressed.
handle('update:now', async () => {
  const st = updateStatus(updateLayout, running);
  if (updating) return { ok: false, error: 'already updating' };
  if (!updateLayout || !st.available || !st.staged) return { ok: false, error: 'no newer build is waiting' };
  // A take needs its ffmpeg to finish (and on Windows it holds the app folder): not mid-recording.
  if (recorder?.status().state === 'recording') return { ok: false, error: 'stop the recording first' };
  updating = true;
  const marker = path.join(app.getPath('userData'), 'restore-next'); // #10236: come back to the same place
  try {
    await probeStaged(stagedExe(updateLayout), st.staged.sha);
    await fs.writeFile(marker, '');
    if (updateLayout.kind === 'mac') {
      await swapByRename(updateLayout);
      await writeUpdateResult({ ok: true, at: new Date().toISOString(), from: running?.sha, to: st.staged.sha });
      app.relaunch({ execPath: updateLayout.exe, args: relaunchArgs(process.argv, 'done') });
    } else {
      app.relaunch({ execPath: stagedExe(updateLayout), args: relaunchArgs(process.argv, 'finish') });
    }
    console.log(`[update] ${running?.sha} -> ${st.staged.sha}: restarting ${new Date().toISOString()}`);
    // app.quit() left the old copy ~30 s in Electron's shutdown on Windows with no window up
    // (e2e_update_button.py); this way the new one is up ~10 s after the press. Close the windows
    // (their unload handlers save his place), give the writes a moment, do what will-quit would, exit.
    // The relaunch still happens on exit.
    for (const w of BrowserWindow.getAllWindows()) w.close();
    setTimeout(() => {
      if (invite.state().active) endInvite('quit');
      tutorApi?.stop();
      keepAwake.dispose();
      app.exit(0);
    }, 700);
    return new Promise<never>(() => undefined); // the app is going; the button stays on "Updating..."
  } catch (err) {
    updating = false;
    await fs.rm(marker, { force: true });
    const error = String((err as Error)?.message ?? err);
    console.error('[update] not updated:', error);
    return { ok: false, error };
  }
});

handle('session:load', () => (useSession ? files().loadSession() : null));
ipcMain.on('session:save', (_e, snapshot: unknown) => {
  if (useSession) files().saveSession(snapshot).catch((err) => console.error('[session] save failed:', err));
});
handle('practice:rollup', (_e, days: number) => tutorApi?.practiceRollup(Math.max(1, Math.min(90, Math.floor(days) || 7))) ?? null);
handle('pianos:read', (_e, id: unknown, file: unknown) => readPianoFile(pianosFolder(app.getPath('exe'), app.getPath('userData')), id, file)); // #6294
handle('noteStats:load', () => (useSession ? files().loadNoteStats() : null));
ipcMain.on('noteStats:save', (_e, record: unknown) => {
  if (useSession) files().saveNoteStats(record).catch((err) => console.error('[note-stats] save failed:', err));
});
handle('controlUsage:load', () => (useSession ? files().loadControlUsage() : null));
ipcMain.on('controlUsage:save', (_e, record: unknown) => {
  if (useSession) files().saveControlUsage(record).catch((err) => console.error('[control-usage] save failed:', err));
});
// MIDITUTOR_WINDOW_SIZE=1920x1080: test a TV-shaped window without showing one (#5153).
const [winW, winH] = (process.env.MIDITUTOR_WINDOW_SIZE ?? '').split('x').map(Number);

const createWindow = async () => {
  // Where he left it, unless that display is gone. A test's own size wins.
  const saved = hidden || winW ? null : await files().loadWindow();
  const place = saved && onSomeDisplay(saved, screen.getAllDisplays().map((d) => d.workArea)) ? saved : null;
  mainWindow = new BrowserWindow({
    width: place?.width ?? (winW || 1200),
    height: place?.height ?? (winH || 800),
    ...(place ? { x: place.x, y: place.y, fullscreen: place.fullScreen } : {}),
    minWidth: 900,
    minHeight: 600,
    title: 'MidiTutor',
    // MIDITUTOR_HIDDEN=1: run without showing a window (automated tests, CI smoke).
    show: !hidden,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      backgroundThrottling: !hidden,
      // #6294: the first key he plays must sound; a MIDI key is no "user gesture" to Chromium.
      autoplayPolicy: 'no-user-gesture-required',
    },
  });

  if (MAIN_WINDOW_VITE_DEV_SERVER_URL) {
    mainWindow.loadURL(MAIN_WINDOW_VITE_DEV_SERVER_URL);
  } else {
    mainWindow.loadFile(
      path.join(__dirname, `../renderer/${MAIN_WINDOW_VITE_NAME}/index.html`),
    );
  }

  if (!hidden) {
    const win = mainWindow;
    let timer: NodeJS.Timeout | undefined;
    const saveSoon = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (win.isDestroyed()) return;
        // Normal bounds: the size to come back to when he leaves full screen.
        const state: WindowState = { ...win.getNormalBounds(), fullScreen: win.isFullScreen() };
        files().saveWindow(state).catch((err) => console.error('[session] window save failed:', err));
      }, 500);
    };
    for (const ev of ['resize', 'move', 'enter-full-screen', 'leave-full-screen'] as const) {
      win.on(ev as 'resize', saveSoon);
    }
  }

  // A take outliving its window (closing it on macOS) saves what it has.
  mainWindow.on('closed', () => {
    mainWindow = null;
    if (recorder?.status().state === 'recording') stopTake();
  });

  // Log renderer errors to console
  mainWindow.webContents.on('did-fail-load', (_e, code, desc) => {
    console.error(`Failed to load: ${code} ${desc}`);
  });

  mainWindow.webContents.on('render-process-gone', (_e, details) => {
    console.error('Render process gone:', details.reason);
    if (details.reason !== 'clean-exit') reportError('renderer gone', `${details.reason} (exit ${details.exitCode})`);
  });
  mainWindow.webContents.on('preload-error', (_e, _path, err) => reportError('preload', err));

  mainWindow.webContents.on('console-message', (_e, level, message) => {
    const levels = ['verbose', 'info', 'warning', 'error'];
    console.log(`[renderer:${levels[level] ?? level}] ${message}`);
  });
};

app.on('ready', async () => {
  if (finishing) return; // #9100: the staged copy only swaps and relaunches
  grantMidiPermissions();
  if (!(await startTutorApi())) return; // #9926 a second copy: exit before any window exists
  await createWindow();
  void reporter().flush(); // #6771: errors kept from a run that could not reach Pantheon
});

app.on('will-quit', () => {
  // Quitting mid-invite ends it; Pantheon would notice anyway when /state stops answering.
  if (invite.state().active) endInvite('quit');
  tutorApi?.stop();
  keepAwake.dispose();
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin' && !updating) {
    app.quit();
  }
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    void createWindow();
  }
});
