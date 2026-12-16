// The tablet copy (#7132): the renderer opened straight from the Fire tablet's storage in
// Chrome, with no Electron and no preload. This stands in for window.tutorBridge there.
// His pieces, homework and lesson notes are baked into pieces.js at build time
// (scripts/build_web.ts), so it works with no network. Practice records live in this
// browser's localStorage. Everything that writes to his pieces folder (finger saves,
// mixes, binder print, review, recorder, the tutor invite) is left out: the app already
// hides or explains those when the bridge has no such call.

type Baked = {
  builtAt?: string;
  pieces?: unknown[];
  homework?: unknown;
  notebook?: unknown[];
  beacon?: string; // status beacon URL on the home LAN (#7132), baked at build time
};

declare global {
  interface Window {
    __TUTOR_WEB__?: Baked;
    __TUTOR_WEB_NOTES__?: unknown[];
    __TUTOR_WEB_NOTE_COUNT__?: number;
    __TUTOR_WEB_SCREEN__?: { measure?: number; remaining?: string[]; status?: string; wrongCount?: number };
  }
}

const KEY = 'miditutor.web.';

function load(name: string): unknown {
  try {
    const raw = localStorage.getItem(KEY + name);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function save(name: string, value: unknown): void {
  try {
    localStorage.setItem(KEY + name, JSON.stringify(value));
  } catch (err) {
    console.warn(`[web] could not keep ${name}:`, err);
  }
}

/** A MusicXML file picked from the tablet's storage (.mxl zips are not read here). */
function pickFile(): Promise<{ title: string; musicxml: string } | null> {
  return new Promise((resolve) => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.musicxml,.xml';
    input.onchange = () => {
      const file = input.files?.[0];
      if (!file) return resolve(null);
      void file.text().then(
        (musicxml) => resolve({ title: file.name.replace(/\.(musicxml|xml)$/i, ''), musicxml }),
        () => resolve(null),
      );
    };
    input.click();
  });
}

function install(): void {
  if (window.tutorBridge) return; // the desk app's preload is here: leave it alone
  const baked = window.__TUTOR_WEB__ ?? {};
  const quiet = () => undefined;
  // The last few notes, for a check over adb/DevTools that his keys reach the app.
  const notes: unknown[] = [];
  window.__TUTOR_WEB_NOTES__ = notes;
  window.tutorBridge = {
    note: (ev) => {
      notes.push(ev);
      window.__TUTOR_WEB_NOTE_COUNT__ = (window.__TUTOR_WEB_NOTE_COUNT__ ?? 0) + 1;
      if (notes.length > 20) notes.shift();
    },
    event: quiet,
    // The latest on-screen state (bar, what the cursor waits for), for the beacon (#8212).
    screen: (state) => {
      window.__TUTOR_WEB_SCREEN__ = state as Window['__TUTOR_WEB_SCREEN__'];
    },
    device: quiet,
    openPiece: pickFile,
    listPieces: () => Promise.resolve((baked.pieces ?? []) as never),
    getHomework: () => Promise.resolve((baked.homework ?? null) as never),
    getNotebook: () => Promise.resolve((baked.notebook ?? []) as never),
    // A fresh page load is never a patch relaunch, so force is always false.
    sessionLoad: () => Promise.resolve(((s) => (s ? { snapshot: s, force: false } : null))(load('session'))),
    sessionSave: (snapshot) => save('session', snapshot),
    noteStatsLoad: () => Promise.resolve(load('noteStats')),
    noteStatsSave: (record) => save('noteStats', record),
    controlUsageLoad: () => Promise.resolve(load('controlUsage')),
    controlUsageSave: (record) => save('controlUsage', record),
    onCommand: () => quiet,
  };
  console.info(`[web] tablet copy, ${baked.pieces?.length ?? 0} pieces baked ${baked.builtAt ?? '(no pieces.js)'}`);
}

if (import.meta.env.MODE === 'web') install();

export {};
