// #7132: stands in for 'tone' in the tablet copy (scripts/build_web.ts aliases it). Tone.js opens a
// Web Audio context the moment it is imported, and on the Fire tablet's Chrome `new AudioContext()`
// blocks the page for good, so the real module must never load there. AudioEngine's AUDIO_OFF keeps
// every caller away from these; if one slips through it throws instead of freezing the tutor.
const off = (): never => {
  throw new Error('Web Audio is off in the tablet copy');
};

class Off {
  constructor() {
    off();
  }
}

export const start = off;
export const now = off;
export const getContext = off;
export const getDestination = off;
export const Offline = off;
export class PolySynth extends Off {}
export class Synth extends Off {}
export class Sampler extends Off {}
export class NoiseSynth extends Off {}
export class Filter extends Off {}
export class Volume extends Off {}
export class WaveShaper extends Off {}
