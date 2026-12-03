import { describe, expect, it } from 'vitest';
import { GLIDE_MAX_MS, glideMs, glideProgress, letGo } from '../src/renderer/engine/glide';

describe('#7229 glide timing', () => {
  it('jumps (null) for a gap of a beat or less, or with no pace yet', () => {
    expect(glideMs(1, 60)).toBeNull();
    expect(glideMs(0.5, 60)).toBeNull();
    expect(glideMs(4, null)).toBeNull();
    expect(glideMs(4, 0)).toBeNull();
  });

  it('crosses held beats at his pace', () => {
    expect(glideMs(5, 60)).toBe(5000); // bar 64 beat 1 -> bar 65 beat 2 at 60
    expect(glideMs(2, 120)).toBe(1000);
  });

  it('caps a very long hold', () => {
    expect(glideMs(16, 40)).toBe(GLIDE_MAX_MS);
  });

  it('progress runs 0..1', () => {
    expect(glideProgress(0, 1000)).toBe(0);
    expect(glideProgress(500, 1000)).toBe(0.5);
    expect(glideProgress(2000, 1000)).toBe(1);
    expect(glideProgress(10, 0)).toBe(1);
  });

  it('letting go of every struck key ends it; one still down keeps it', () => {
    expect(letGo([48, 60], new Set())).toBe(true);
    expect(letGo([48, 60], new Set([48]))).toBe(false);
    expect(letGo([48, 60], new Set([62]))).toBe(true);
    expect(letGo([], new Set())).toBe(false);
  });
});
