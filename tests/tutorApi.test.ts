import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TutorApi, type RendererCommand } from '../src/main/tutorApi';

describe('TutorApi', () => {
  let api: TutorApi;
  let base: string;
  let commands: RendererCommand[];

  beforeEach(async () => {
    commands = [];
    api = new TutorApi({
      port: 0,
      token: 't',
      allowInject: true,
      sendToRenderer: (command) => { commands.push(command); },
    });
    base = `http://127.0.0.1:${await api.start()}`;
  });

  afterEach(async () => {
    await api.stop();
  });

  const request = (route: string, method = 'GET', body?: unknown) =>
    fetch(`${base}${route}`, {
      method,
      headers: { Authorization: 'Bearer t', 'Content-Type': 'application/json' },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });

  const playChord = () => {
    for (const note of [64, 67, 71]) {
      api.onNote({
        kind: 'noteon',
        note,
        velocity: 80,
        source: 'test',
        timestamp: Date.now(),
      });
    }
    for (const note of [64, 67, 71]) {
      api.onNote({
        kind: 'noteoff',
        note,
        velocity: 0,
        source: 'test',
        timestamp: Date.now(),
      });
    }
  };

  it('requires a bearer token', async () => {
    expect((await fetch(`${base}/state`)).status).toBe(401);
  });

  it('reports the state shape and merges renderer state', async () => {
    api.onRendererState({ page: 'practice' });
    api.onRendererState({ ready: true });
    api.onDevice({ connected: true, name: 'Test keyboard' });
    expect(await (await request('/state')).json()).toEqual({
      ok: true,
      rendererConnected: true,
      device: { connected: true, name: 'Test keyboard' },
      screen: { page: 'practice', ready: true },
      task: null,
      lastGestureId: 0,
      eventSeq: 0,
      injectEnabled: true,
      recording: null,
      invite: null,
      lastNoteAt: null,
      autoInvite: false,
      keepAwake: null,
    });
  });

  it('grades E minor and sends the result to the renderer', async () => {
    const response = await request('/task', 'POST', {
      label: 'Play E minor',
      notes: ['E', 'G', 'B'],
    });
    expect(response.status).toBe(200);
    expect((await response.json()).task.result).toBeNull();
    playChord();
    await vi.waitFor(async () => {
      const { task } = await (await request('/task')).json();
      expect(task.result?.verdict).toBe('correct');
    }, { timeout: 250, interval: 10 });
    expect(commands.some((command) =>
      command.type === 'task' && command.task.result?.verdict === 'correct',
    )).toBe(true);
    const { gesture, timedOut } = await (await request('/gestures/next?after=0')).json();
    expect(timedOut).toBe(false);
    expect(gesture.notes).toEqual([64, 67, 71]);
  });

  it('waits for the next gesture when after is omitted', async () => {
    const pending = request('/gestures/next?timeoutMs=1000');
    // Ensure the long-poll is registered before playing.
    await new Promise<void>((resolve) => setTimeout(resolve, 30));
    playChord();
    const { gesture, timedOut } = await (await pending).json();
    expect(timedOut).toBe(false);
    expect(gesture.notes).toEqual([64, 67, 71]);
  });

  it('times out a long-poll', async () => {
    expect(await (await request('/gestures/next?timeoutMs=100')).json()).toEqual({
      gesture: null,
      task: null,
      timedOut: true,
    });
  });

  it('sends injection commands without directly ingesting events', async () => {
    const response = await request('/inject', 'POST', {
      notes: [64, 67, 71],
      spreadMs: 5,
      holdMs: 20,
    });
    expect(await response.json()).toEqual({
      ok: true,
      label: 'INJECTED - not a real MIDI device',
    });
    await vi.waitFor(() => {
      expect(commands.filter((command) => command.type === 'inject')).toHaveLength(6);
    });
    for (const note of [64, 67, 71]) {
      expect(commands).toContainEqual({ type: 'inject', kind: 'noteon', note, velocity: 80 });
      expect(commands).toContainEqual({ type: 'inject', kind: 'noteoff', note, velocity: 80 });
    }
    expect((await (await request('/state')).json()).eventSeq).toBe(0);
  });

  it('sends a pedal injection, and refuses one without a down flag', async () => {
    expect((await request('/inject-pedal', 'POST', { down: true })).status).toBe(200);
    await vi.waitFor(() => expect(commands).toContainEqual({ type: 'inject-pedal', down: true }));
    expect((await request('/inject-pedal', 'POST', { down: 'yes' })).status).toBe(400);
  });

  it('rejects invalid MusicXML', async () => {
    expect((await request('/piece', 'POST', {
      title: 'Bad piece',
      musicxml: '<invalid />',
    })).status).toBe(400);
  });

  it('saves a pushed score to the Pieces folder, but not a photo-only piece', async () => {
    const saved: [string, string][] = [];
    await api.stop();
    api = new TutorApi({ port: 0, token: 't', allowInject: true, sendToRenderer: () => undefined,
      savePiece: (title, musicxml) => { saved.push([title, musicxml]); } });
    base = `http://127.0.0.1:${await api.start()}`;
    const musicxml = '<score-partwise version="3.1"></score-partwise>';
    expect((await request('/piece', 'POST', { title: 'Stormy Sea', musicxml })).status).toBe(200);
    expect((await request('/piece', 'POST', { title: 'Photo', photo: 'data:image/png;base64,iVBO' })).status).toBe(200);
    expect(saved).toEqual([['Stormy Sea', musicxml]]);
  });

  it('serves the lesson notebook on request only (#6112), empty when there is none', async () => {
    expect(await (await request('/notebook')).json()).toEqual({ notes: [] });
    await api.stop();
    const notes = [{ date: '2026-11-06', summary: 'Block your fingers.' }];
    api = new TutorApi({ port: 0, token: 't', allowInject: true, sendToRenderer: () => undefined,
      notebook: async () => notes });
    base = `http://127.0.0.1:${await api.start()}`;
    expect(await (await request('/notebook')).json()).toEqual({ notes });
    expect((await fetch(`${base}/notebook`)).status).toBe(401);
  });

  it('starts Build outward note by note, only together with outward (#8585)', async () => {
    const loop = (extra: object) => request('/loop', 'POST', { firstBar: 41, lastBar: 42, ...extra });
    expect((await loop({ outward: true, by: 'note' })).status).toBe(200);
    expect((await loop({ outward: true, by: 'bar' })).status).toBe(200);
    expect(commands).toEqual([
      { type: 'loop', firstBar: 41, lastBar: 42, outward: true, by: 'note' },
      { type: 'loop', firstBar: 41, lastBar: 42, outward: true },
    ]);
    for (const bad of [{ by: 'note' }, { outward: true, by: 'beat' }, { outward: true, by: 1 }]) {
      const res = await loop(bad);
      expect([res.status, (await res.json() as { error: string }).error]).toEqual([400, 'by must be "bar" or "note", together with outward: true']);
    }
  });

  it('adds a trouble spot only to the piece he has open, and says plainly what is wrong otherwise (#8584)', async () => {
    const spot = (body: unknown) => request('/spots', 'POST', body);
    api.onRendererState({ piece: 'Aura Lee', status: 'ready', bars: { first: 1, last: 40 } });
    expect((await spot({ piece: 'Aura Lee', firstBar: 37, lastBar: 39 })).status).toBe(200);
    expect(commands).toEqual([{ type: 'spot', piece: 'Aura Lee', firstBar: 37, lastBar: 39 }]);
    for (const bad of [
      { firstBar: 1, lastBar: 2 }, { piece: 'Aura Lee', firstBar: 0, lastBar: 2 }, { piece: 'Aura Lee', firstBar: 3, lastBar: 2 },
      { piece: 'Aura Lee', firstBar: 1, lastBar: 6 }, { piece: 'Aura Lee', firstBar: 1.5, lastBar: 2 }, { piece: 'Aura Lee', firstBar: '1', lastBar: 2 },
    ]) {
      const res = await spot(bad);
      expect(res.status).toBe(400);
      expect((await res.json() as { error: string }).error).toMatch(/at most 5 bars/);
    }
    const past = await spot({ piece: 'Aura Lee', firstBar: 40, lastBar: 41 });
    expect([past.status, (await past.json() as { error: string }).error]).toEqual([400, 'This piece has bars 1 to 40']);
    expect((await spot({ piece: 'Amazing Grace', firstBar: 1, lastBar: 2 })).status).toBe(409);
    api.onRendererState({ piece: 'Aura Lee', status: 'hidden' });
    expect((await spot({ piece: 'Aura Lee', firstBar: 1, lastBar: 2 })).status).toBe(409);
    expect(commands).toHaveLength(1);
  });

  it('accepts a photo-only piece', async () => {
    const photo = 'data:image/jpeg;base64,/9j/4AAQ';
    expect((await request('/piece', 'POST', { title: 'Photo only', photo })).status).toBe(200);
    expect(commands).toContainEqual({ type: 'piece', title: 'Photo only', musicxml: '', photo });
  });

  it('rejects a piece with neither a score nor a photo, or a non-image photo', async () => {
    expect((await request('/piece', 'POST', { title: 'Empty' })).status).toBe(400);
    expect((await request('/piece', 'POST', {
      title: 'Text as photo',
      photo: 'data:text/html;base64,PGI+',
    })).status).toBe(400);
    expect(commands.filter((command) => command.type === 'piece')).toHaveLength(0);
  });
});
