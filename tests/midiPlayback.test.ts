import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ECHO_MS, MidiPlayer, PLAY_VELOCITY, isEcho } from '../src/renderer/audio/MidiPlayback';

// #5381: Play it for me on his piano. Sends are just in time; Stop lets everything go.
describe('MidiPlayer', () => {
  let sent: number[][];
  let clock: number;
  let player: MidiPlayer;

  beforeEach(() => {
    vi.useFakeTimers();
    sent = [];
    clock = 1000;
    player = new MidiPlayer({ send: (d) => sent.push([...d]) }, () => clock);
  });
  afterEach(() => vi.useRealTimers());

  it('strikes a chord now and lets it go after its length, nothing sent ahead', () => {
    expect(player.chord([60, 64], 0.5)).toBe(true);
    expect(sent).toEqual([[0x90, 60, PLAY_VELOCITY], [0x90, 64, PLAY_VELOCITY]]);
    vi.advanceTimersByTime(499);
    expect(sent).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(sent.slice(2)).toEqual([[0x80, 60, 0], [0x80, 64, 0]]);
  });

  it('re-strikes a key still down, and the old note-off does not cut the new strike', () => {
    player.chord([60], 1);
    vi.advanceTimersByTime(500);
    player.chord([60], 1);
    expect(sent).toEqual([[0x90, 60, PLAY_VELOCITY], [0x80, 60, 0], [0x90, 60, PLAY_VELOCITY]]);
    vi.advanceTimersByTime(500); // the first strike's timer fires: must not send a note-off
    expect(sent).toHaveLength(3);
    vi.advanceTimersByTime(500);
    expect(sent[3]).toEqual([0x80, 60, 0]);
  });

  it('Stop: held notes off, All Notes Off, sustain off, and no late note-offs', () => {
    player.chord([60, 67], 2);
    sent = [];
    player.stop();
    expect(sent).toEqual([[0x80, 60, 0], [0x80, 67, 0], [0xb0, 123, 0], [0xb0, 64, 0]]);
    expect(player.playing).toBe(false);
    vi.advanceTimersByTime(5000);
    expect(sent).toHaveLength(4);
  });

  it('a port that throws reports false so the app can play instead', () => {
    const dead = new MidiPlayer({ send: () => { throw new Error('gone'); } });
    expect(dead.chord([60], 1)).toBe(false);
    expect(() => dead.stop()).not.toThrow();
  });
});

describe('isEcho', () => {
  const at = 5000;
  const playingPlayer = () => ({ playing: true, sent: new Map([[60, at]]) });

  it('drops his piano echoing a key we just struck while playing', () => {
    expect(isEcho(playingPlayer(), 60, at + 10)).toBe(true);
    expect(isEcho(playingPlayer(), 60, at + ECHO_MS)).toBe(true);
  });

  it('keeps a different key, or the same key after the window', () => {
    expect(isEcho(playingPlayer(), 62, at + 10)).toBe(false);
    expect(isEcho(playingPlayer(), 60, at + ECHO_MS + 1)).toBe(false);
  });

  it("Karen: his own note within 40 ms of ours still counts when we are NOT playing", () => {
    expect(isEcho({ playing: false, sent: new Map([[60, at]]) }, 60, at + 10)).toBe(false);
    expect(isEcho(null, 60, at + 10)).toBe(false);
  });

  it('the guard turns off when Stop is pressed', () => {
    const p = new MidiPlayer({ send: () => {} }, () => at);
    p.chord([60], 1);
    expect(isEcho(p, 60, at + 5)).toBe(true);
    p.stop();
    expect(isEcho(p, 60, at + 5)).toBe(false);
  });
});
