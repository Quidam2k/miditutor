// The tablet copy's status beacon (#7132). With no adb on the Fire tablet we can't see its
// screen, so the page reports to scripts/tablet_beacon.py on Solace over the home Wi-Fi:
// boot, which MIDI device the header shows, page errors, long freezes, and his last notes.
// Strictly fire-and-forget: every failure is swallowed, each send gives up after 3 s, and
// after 3 failures in a row it only tries every 5 minutes (away from home on a trip).

import { useMidiStore } from './store/useMidiStore';
import { WebMidi } from 'webmidi';

const TICK_MS = 10_000;
const QUIET_RETRY_MS = 5 * 60_000;

type Ev = { t: number; kind: string; [k: string]: unknown };

function start(): void {
  // Baked into pieces.js from a private config file, so the LAN address is not in the repo.
  const URL = window.__TUTOR_WEB__?.beacon;
  if (!URL) return;
  const queue: Ev[] = [];
  const add = (kind: string, extra: Record<string, unknown> = {}) => {
    queue.push({ t: Date.now(), kind, ...extra });
    if (queue.length > 60) queue.splice(0, queue.length - 60);
  };
  let failures = 0;
  let nextTry = 0;
  let sentNotes = 0;
  let lastDevice = '';
  let lastBeat = 0;

  add('boot', { ua: navigator.userAgent, w: innerWidth, h: innerHeight });
  addEventListener('error', (e) => add('error', { msg: String(e.message).slice(0, 300), at: `${e.filename}:${e.lineno}` }));
  addEventListener('unhandledrejection', (e) => add('rejection', { msg: String(e.reason).slice(0, 300) }));
  // #8212: where the cursor is and how long each key waited for the page, so "it lags" and "it
  // stopped" can be measured. Kept in memory and sent with the 10 s batch, never per note.
  const bar = () => window.__TUTOR_WEB_SCREEN__?.measure;
  let lastResize = 0;
  let lags: number[] = [];
  let stuckKey = '';
  let stuckPresses = 0;
  let stuckSent = '';
  const heard = new WeakSet<object>();
  const onMessage = (e: { timestamp: number; message?: { command?: number }; data?: Uint8Array }) => {
    lags.push(Math.round(performance.now() - e.timestamp)); // time the key queued behind other work
    if (e.message?.command !== 9 || !e.data?.[2]) return; // note-ons only
    const sc = window.__TUTOR_WEB_SCREEN__;
    // #8334: only a Score he is looking at can be stuck (hidden behind Practice it waits on purpose).
    if (sc?.status !== 'ready') {
      stuckPresses = 0;
      return;
    }
    const key = `${sc?.measure}|${(sc?.remaining ?? []).join(' ')}`;
    stuckPresses = key === stuckKey ? stuckPresses + 1 : 0;
    stuckKey = key;
    if (stuckPresses >= 9 && stuckSent !== key) {
      stuckSent = key;
      add('stuck', { bar: sc?.measure, waitsFor: sc?.remaining, wrong: sc?.wrongCount, status: sc?.status });
    }
  };
  addEventListener('resize', () => {
    lastResize = Date.now();
    add('resize', { w: innerWidth, h: innerHeight, bar: bar() });
  });
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (entry.duration >= 200) {
          const sinceResize = lastResize ? Date.now() - lastResize : null;
          add('longtask', { ms: Math.round(entry.duration), bar: bar(), sinceResizeMs: sinceResize, status: window.__TUTOR_WEB_SCREEN__?.status });
        }
      }
    }).observe({ entryTypes: ['longtask'] });
  } catch {
    // no long-task timing in this browser
  }

  const tick = () => {
    try {
      const m = useMidiStore.getState();
      const device = m.error ? `error: ${m.error}` : m.connected ? (m.activeDevice?.name ?? 'connected') : `none (${m.devices.length} seen)`;
      // Every MIDI input the browser sees, not just the one bound: shows a stuck USB piano (#7132).
      const inputs = WebMidi.enabled ? WebMidi.inputs.map((i) => `${i.name}:${i.state}/${i.connection}`) : [];
      const key = `${device}|${inputs.join(',')}`;
      if (key !== lastDevice) {
        lastDevice = key;
        add('device', { device, inputs });
      }
      if (WebMidi.enabled) {
        for (const input of WebMidi.inputs) {
          if (heard.has(input)) continue;
          heard.add(input);
          input.addListener('midimessage', onMessage as never);
        }
      }
      const all = (window.__TUTOR_WEB_NOTES__ ?? []) as unknown[];
      const total = window.__TUTOR_WEB_NOTE_COUNT__ ?? all.length;
      if (total > sentNotes) {
        const sorted = [...lags].sort((a, b) => a - b);
        const lag = sorted.length
          ? { n: sorted.length, p50: sorted[Math.floor(sorted.length / 2)], p95: sorted[Math.ceil(sorted.length * 0.95) - 1], max: sorted[sorted.length - 1] }
          : null;
        lags = [];
        add('notes', { count: total, bar: bar(), lag, last: all.slice(-Math.min(6, total - sentNotes)) });
        sentNotes = total;
      }
      const now = Date.now();
      if (!queue.length && now - lastBeat >= 60_000) add('alive', { screen: location.hash || document.title });
      if (!queue.length || now < nextTry) return;
      lastBeat = now;
      const events = queue.splice(0, queue.length);
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 3000);
      fetch(URL, { method: 'POST', mode: 'no-cors', body: JSON.stringify({ events }), signal: ctrl.signal })
        .then(() => {
          failures = 0;
          nextTry = 0;
        })
        .catch(() => {
          failures += 1;
          if (failures >= 3) nextTry = Date.now() + QUIET_RETRY_MS;
          if (failures < 3) queue.unshift(...events.slice(-20)); // keep a little for the next try
        })
        .finally(() => clearTimeout(timer));
    } catch {
      // never let the beacon disturb the tutor
    }
  };
  setInterval(tick, TICK_MS);
  setTimeout(tick, 2000);
}

if (import.meta.env.MODE === 'web') start();

export {};
