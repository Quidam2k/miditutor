import { describe, expect, it } from 'vitest';
import { pianoProblem } from './keySound';
import { keyboardProblem } from '../components/midi/PianoPicker';
import { packFiles, pickZone } from './LivePiano';
import { loadPiano, PIANO_IDS, PIANO_LABEL } from './pianoPacks';
import { pianoChoice, soundsKeys } from '../store/useSettingsStore';

describe('the piano dropdown (#6294)', () => {
  it('offers the four he asked for', () => {
    expect(PIANO_IDS.map((id) => PIANO_LABEL[id].split(' ')[0])).toEqual(['Mac', 'Salamander', 'Splendid', 'Saloon']);
  });
  it('his keys are silent and the piano is the old one until he picks', () => {
    expect(soundsKeys({ soundKeys: null })).toBe(false);
    expect(pianoChoice({ pianoSound: null })).toBe('mac');
    expect(soundsKeys({ soundKeys: true })).toBe(true);
    expect(pianoChoice({ pianoSound: 'saloon' })).toBe('saloon');
  });
  it('says plainly when a piano cannot be heard, and nothing when it can', () => {
    expect(pianoProblem('missing', 'saloon')).toBe('The recordings for Saloon are not on this computer, so it makes no sound. Pick another piano.');
    expect(pianoProblem('failed', 'splendid')).toContain('Splendid would not load');
    expect(pianoProblem('ready', 'splendid')).toBeNull();
    expect(pianoProblem('loading', 'splendid')).toBeNull();
  });
  it('says what to do when the keyboard is missing or another program has it', () => {
    expect(keyboardProblem(1, null)).toBeNull();
    expect(keyboardProblem(0, null)).toContain("If Akai's own program is open, close it");
    expect(keyboardProblem(0, 'NotAllowedError')).toContain('close the tutor and open it again');
  });
  it('the built-in piano covers every key, each from a recording at most two keys away', async () => {
    const ctx = { decodeAudioData: async () => ({ sampleRate: 48000, getChannelData: () => new Float32Array([1]) }) } as unknown as BaseAudioContext;
    const real = globalThis.fetch;
    globalThis.fetch = (async () => ({ arrayBuffer: async () => new ArrayBuffer(0) })) as unknown as typeof fetch;
    try {
      const { pack, buffers } = await loadPiano('mac', ctx);
      expect(buffers.size).toBe(packFiles(pack).length);
      for (let note = 21; note <= 108; note++) {
        const zone = pickZone(pack, note, 100);
        expect(zone && note >= zone.lo && note <= zone.hi && Math.abs(note - zone.key) <= 2, `note ${note}`).toBe(true);
      }
    } finally {
      globalThis.fetch = real;
    }
  });
});
