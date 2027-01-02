// Bridge between the renderer and the tutor API in the main process. The
// renderer reports what is played and what is on screen; main sends commands
// (tasks, pieces, injected notes) back. Nothing else is exposed.
import { contextBridge, ipcRenderer, IpcRendererEvent } from 'electron';
import type { CopyInfo } from './shared/copyInfo';

type Listener = (cmd: unknown) => void;

// #6294: what this copy of the tutor is (copy.json beside the program; {} for the ordinary app).
const copy = ipcRenderer.sendSync('copy:info') as CopyInfo;

contextBridge.exposeInMainWorld('tutorBridge', {
  copy,
  note: (ev: unknown) => ipcRenderer.send('tutor:note', ev),
  // Pedal, follower verdicts, loop/restart: the debugging feed (#9481).
  event: (ev: unknown) => ipcRenderer.send('tutor:event', ev),
  // #6771: an error in the window, sent on to Pantheon by main.
  reportError: (r: unknown) => ipcRenderer.send('app:error', r),
  screen: (state: unknown) => ipcRenderer.send('tutor:screen', state),
  device: (d: unknown) => ipcRenderer.send('tutor:device', d),
  // Native file picker for a MusicXML score; resolves null when cancelled.
  openPiece: () => ipcRenderer.invoke('piece:open'),
  // Every score in ~/MidiTutor Pieces: [{ file, title, musicxml, trust? }] (trust from trust.json).
  listPieces: () => ipcRenderer.invoke('pieces:list'),
  // My mix (#9627): write <slug>-my-mix.musicxml + mixes.json; resolves { file }.
  saveMix: copy.practiceOnly ? undefined : (slug: string, mix: unknown) => ipcRenderer.invoke('pieces:saveMix', slug, mix),
  // #9988: overwrite <slug>.musicxml in the pieces folder (his fingering edit).
  writeScore: copy.practiceOnly ? undefined : (slug: string, musicxml: string) => ipcRenderer.invoke('pieces:writeScore', slug, musicxml),
  // #6654: finger edits a save refused, kept by main until a save works.
  unsavedAdd: (stem: string, edits: unknown) => ipcRenderer.invoke('pieces:unsavedAdd', stem, edits),
  unsavedFor: (stem: string) => ipcRenderer.invoke('pieces:unsavedFor', stem),
  unsavedClear: (stem: string, upTo: number | null) => ipcRenderer.invoke('pieces:unsavedClear', stem, upTo),
  unsavedFailed: (stem: string) => ipcRenderer.invoke('pieces:unsavedFailed', stem),
  // #5723 binder print: { pageStarts, confirmed, total } from review/<slug>.layout.json, then the PDF + print dialog.
  binderInfo: (slug: string) => ipcRenderer.invoke('pieces:binderInfo', slug),
  printBinder: (slug: string, html: string) => ipcRenderer.invoke('pieces:printBinder', slug, html),
  savePagesPdf: (slug: string, html: string) => ipcRenderer.invoke('pieces:savePagesPdf', slug, html),
  // ~/MidiTutor Pieces/homework.json (JP's newest lesson entry), or null.
  getHomework: () => ipcRenderer.invoke('homework:get'),
  // #6112: lesson notebook entries, newest first ([] when none).
  getNotebook: () => ipcRenderer.invoke('notebook:get'),
  // Take recorder (#9574): toggle, current status, and the piano audio rendered after Stop.
  toggleRecording: () => ipcRenderer.invoke('recorder:toggle'),
  recordingStatus: () => ipcRenderer.invoke('recorder:status'),
  takePcm: (id: string, data: Uint8Array) => ipcRenderer.send('recorder:pcm', { id, data }),
  takePcmDone: (msg: unknown) => ipcRenderer.send('recorder:pcm-done', msg),
  // Scan review (#9664): null from reviewInfo unless the desk app was started with a review library.
  reviewInfo: () => ipcRenderer.invoke('review:info'),
  reviewList: () => ipcRenderer.invoke('review:list'),
  reviewNotSent: () => ipcRenderer.invoke('review:notSent'),
  reviewPiece: (slug: string) => ipcRenderer.invoke('review:piece', slug),
  reviewCrop: (slug: string, rel: string) => ipcRenderer.invoke('review:crop', slug, rel),
  reviewAppend: (slug: string, event: unknown) => ipcRenderer.invoke('review:append', slug, event),
  reviewAccept: (slug: string, proposal: string) => ipcRenderer.invoke('review:accept', slug, proposal),
  reviewRecheck: (slug: string, mark: string) => ipcRenderer.invoke('review:recheck', slug, mark),
  reviewProposal: (slug: string, proposal: string) => ipcRenderer.invoke('review:proposal', slug, proposal),
  // Seamless relaunch (#10236): the practice snapshot in session.json.
  sessionLoad: () => ipcRenderer.invoke('session:load'),
  sessionSave: (snapshot: unknown) => ipcRenderer.send('session:save', snapshot),
  // Note trainer (#5260): the per-note record in note-stats.json.
  noteStatsLoad: () => ipcRenderer.invoke('noteStats:load'),
  practiceRollup: (days: number) => ipcRenderer.invoke('practice:rollup', days),
  noteStatsSave: (record: unknown) => ipcRenderer.send('noteStats:save', record),
  controlUsageLoad: () => ipcRenderer.invoke('controlUsage:load'),
  controlUsageSave: (record: unknown) => ipcRenderer.send('controlUsage:save', record),
  // "Bring in the tutor" (#5154): { state, error? }.
  inviteStatus: () => ipcRenderer.invoke('invite:status'),
  inviteToggle: () => ipcRenderer.invoke('invite:toggle'),
  // #5522: keep the display awake while he plays (the Practice settings checkbox).
  // #6294: the recorded pianos beside the app (null when a file isn't there).
  readPiano: (id: string, file: string) => ipcRenderer.invoke('pianos:read', id, file),
  setKeepAwake: (on: boolean) => ipcRenderer.send('keepAwake:set', on),
  // #9100: the Update button (a newer build staged beside the app).
  updateStatus: () => ipcRenderer.invoke('update:status'),
  updateNow: () => ipcRenderer.invoke('update:now'),
  onCommand: (cb: Listener) => {
    const handler = (_e: IpcRendererEvent, cmd: unknown) => cb(cmd);
    ipcRenderer.on('tutor:command', handler);
    return () => ipcRenderer.removeListener('tutor:command', handler);
  },
});
