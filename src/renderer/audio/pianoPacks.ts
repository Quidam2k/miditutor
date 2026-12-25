// #6294: the pianos in the dropdown, and loading one. "mac" is what the app has always had (one
// recording per note, built in); the others are folders beside the app (src/main/pianos.ts).
import { leadIn, sampleNote, SAMPLE_URLS } from './OfflinePiano';
import { packFiles, type PianoPack } from './LivePiano';

export const PIANO_IDS = ['mac', 'salamander', 'splendid', 'saloon'] as const;
export type PianoId = (typeof PIANO_IDS)[number];
export const PIANO_LABEL: Record<PianoId, string> = {
  mac: 'Mac (the first one)',
  salamander: 'Salamander (Yamaha grand)',
  splendid: 'Splendid (Steinway grand)',
  saloon: 'Saloon (old player piano)',
};

/** Just "Saloon", for the header and for messages. */
export const pianoShortName = (id: PianoId) => PIANO_LABEL[id].replace(/ \(.*/, '');

function macPack(): PianoPack {
  const notes = Object.keys(SAMPLE_URLS)
    .map((file) => ({ file, key: sampleNote(file) }))
    .filter((n): n is { file: string; key: number } => n.key !== null)
    .sort((a, b) => a.key - b.key);
  const zones = notes.map((n, i) => ({
    ...n,
    lo: i === 0 ? 0 : Math.floor((notes[i - 1].key + n.key) / 2) + 1,
    hi: i === notes.length - 1 ? 127 : Math.floor((n.key + notes[i + 1].key) / 2),
  }));
  return {
    id: 'mac', name: 'Mac', gain: 8.8, track: 32, release: 0.5, layers: [{ top: 127, zones }],
    credit: 'Salamander Grand Piano by Alexander Holm, CC BY 3.0',
  };
}

/** The recordings aren't (all) on this machine: said on screen, never papered over with another sound. */
export class PianoMissing extends Error {}

async function packOf(id: PianoId): Promise<PianoPack> {
  if (id === 'mac') return macPack();
  const bytes = await window.tutorBridge?.readPiano?.(id, 'piano.json');
  if (!bytes) throw new PianoMissing(`no ${id}/piano.json`);
  return JSON.parse(new TextDecoder().decode(bytes)) as PianoPack;
}

/** The mp3s start with a silent gap, which would be heard as delay. */
function trimmed(buffer: AudioBuffer, ctx: BaseAudioContext): AudioBuffer {
  const skip = Math.max(0, Math.floor((leadIn(buffer.getChannelData(0), buffer.sampleRate) - 0.001) * buffer.sampleRate));
  if (skip === 0) return buffer;
  const out = ctx.createBuffer(buffer.numberOfChannels, buffer.length - skip, buffer.sampleRate);
  for (let c = 0; c < buffer.numberOfChannels; c++) out.copyToChannel(buffer.getChannelData(c).subarray(skip), c);
  return out;
}

/** Reads and decodes every recording of a piano. `stale` stops early when he has picked another. */
export async function loadPiano(
  id: PianoId,
  ctx: BaseAudioContext,
  stale: () => boolean = () => false,
): Promise<{ pack: PianoPack; buffers: Map<string, AudioBuffer> }> {
  const pack = await packOf(id);
  const buffers = new Map<string, AudioBuffer>();
  const todo = packFiles(pack);
  const missing: string[] = [];
  const worker = async () => {
    for (let file = todo.pop(); file !== undefined && !stale(); file = todo.pop()) {
      const bytes = id === 'mac'
        ? await (await fetch(SAMPLE_URLS[file])).arrayBuffer()
        : await window.tutorBridge?.readPiano?.(id, file).then((b) => b && b.slice().buffer);
      if (!bytes) {
        missing.push(file);
        continue;
      }
      const buffer = await ctx.decodeAudioData(bytes);
      buffers.set(file, id === 'mac' ? trimmed(buffer, ctx) : buffer);
    }
  };
  await Promise.all(Array.from({ length: 8 }, worker));
  if (missing.length > 0) throw new PianoMissing(`${missing.length} recordings of ${id} missing, e.g. ${missing[0]}`);
  return { pack, buffers };
}
