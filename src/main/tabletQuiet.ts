// #8214: The Mac hears the same USB piano and thuds on wrong notes during tablet play.
// The renderer maps send(true) to the #5948 Pause with reason "tablet" and never
// overrides a Pause Todd pressed himself.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export function lastTabletNotesAt(lines: unknown): number | null {
  if (!Array.isArray(lines)) return null;
  let newest: number | null = null;
  for (const line of lines) {
    const events = line?.body?.events;
    if (typeof line?.at !== 'string' || !Array.isArray(events)) continue;
    if (!events.some(event => event?.kind === 'notes')) continue;
    const at = Date.parse(line.at);
    if (Number.isFinite(at) && (newest === null || at > newest)) newest = at;
  }
  return newest;
}

export type QuietState = { quiet: boolean; lastFreshMs: number | null };

export function nextQuiet(
  state: QuietState, notesAtMs: number | null, nowMs: number,
  freshMs = 30_000, releaseMs = 60_000,
): { state: QuietState; send: boolean | null } {
  const age = notesAtMs === null ? Infinity : nowMs - notesAtMs;
  if (age > -5 * 60_000 && age < freshMs) {
    return { state: { quiet: true, lastFreshMs: nowMs }, send: true };
  }
  if (state.quiet && state.lastFreshMs !== null && nowMs - state.lastFreshMs >= releaseMs) {
    return { state: { quiet: false, lastFreshMs: null }, send: false };
  }
  return { state, send: null };
}

export function startTabletQuiet(send: (on: boolean) => void, opts: {
  configPath?: string;
  intervalMs?: number;
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
  now?: () => number;
} = {}): () => void {
  const configPath = opts.configPath ?? path.join(os.homedir(), '.config', 'miditutor', 'beacon');
  let url: string;
  try {
    url = fs.readFileSync(configPath, 'utf8').trim();
  } catch {
    return () => {};
  }
  if (!url) return () => {};

  const { intervalMs = 3000, timeoutMs = 1500, fetchImpl = fetch, now = Date.now } = opts;
  let state: QuietState = { quiet: false, lastFreshMs: null };
  let inFlight: AbortController | undefined;

  async function poll(): Promise<void> {
    if (inFlight) return;
    const controller = new AbortController();
    inFlight = controller;
    const timeout = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetchImpl(url + '/last?n=8', { signal: controller.signal });
      if (!response.ok || controller.signal.aborted) return;
      const lines: unknown = await response.json();
      if (controller.signal.aborted || !Array.isArray(lines)) return;
      const result = nextQuiet(state, lastTabletNotesAt(lines), now());
      state = result.state;
      if (result.send !== null) send(result.send);
    } catch {
      // An unreachable beacon tells us nothing about whether Todd is still playing.
    } finally {
      clearTimeout(timeout);
      inFlight = undefined;
    }
  }

  const interval = setInterval(poll, intervalMs);
  return () => {
    clearInterval(interval);
    inFlight?.abort();
  };
}
