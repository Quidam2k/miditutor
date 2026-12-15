// His pieces folder, read without Electron (#7132): the desk app's pieces:list and the
// tablet web build's baked pieces.js (scripts/build_web.ts) share this one reader.
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import JSZip from 'jszip';
import { isPieceFileName, isScoreXml, pieceTitle } from '../shared/pieceFiles';
import { TrustMap, parseTrust, trustFor, verifiedHolds } from '../shared/trust';
import { contentSha256 } from './contentSha';
import { SavedMix, VersionMap, applyTrust, groupOf, parseMixes, parseVersions, withMixes } from '../shared/versions';

// Score file -> MusicXML text. A compressed .mxl is a zip whose container.xml
// names the score document inside.
export const readScoreFile = async (filePath: string): Promise<string> => {
  const bytes = await fs.readFile(filePath);
  let text: string;
  if (filePath.toLowerCase().endsWith('.mxl')) {
    const zip = await JSZip.loadAsync(bytes);
    const container = zip.file('META-INF/container.xml');
    const rootPath = container
      ? /full-path="([^"]+)"/.exec(await container.async('string'))?.[1]
      : undefined;
    const entry = (rootPath ? zip.file(rootPath) : null) ??
      zip.file(/\.xml$/i).find((f) => !f.name.startsWith('META-INF/'));
    if (!entry) throw new Error('No score document inside this .mxl file');
    text = await entry.async('string');
  } else {
    text = bytes.toString('utf8');
  }
  if (!isScoreXml(text)) throw new Error('This file is not a MusicXML score');
  return text;
};

// trust.json (written by scripts/omr_audit.py trust, copied by sync_pieces.sh) says
// what is known about each score. Missing or unreadable means no badge, not an error.
export const readTrust = async (dir: string): Promise<TrustMap> => {
  try {
    return parseTrust(JSON.parse(await fs.readFile(path.join(dir, 'trust.json'), 'utf8')));
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== 'ENOENT') console.warn('[pieces] trust.json unreadable:', (err as Error).message);
    return {};
  }
};

// versions.json (#9627, copied by sync_pieces.sh) groups the files that are one song
// (Easy / Harder / My mix). Missing or unreadable means every file stands alone.
export const readVersions = async (dir: string): Promise<VersionMap> => {
  try {
    return parseVersions(JSON.parse(await fs.readFile(path.join(dir, 'versions.json'), 'utf8')));
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== 'ENOENT') console.warn('[pieces] versions.json unreadable:', (err as Error).message);
    return {};
  }
};

// mixes.json (#9627): his My mix files, made on whichever box he is on. Local only:
// sync_pieces.sh never copies it (or the *-my-mix files), so the desk can't clobber Pinocchio's.
export const readMixes = async (dir: string): Promise<Record<string, SavedMix>> => {
  try {
    return parseMixes(JSON.parse(await fs.readFile(path.join(dir, 'mixes.json'), 'utf8')));
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== 'ENOENT') console.warn('[pieces] mixes.json unreadable:', (err as Error).message);
    return {};
  }
};

const fileSha256 = async (filePath: string) =>
  createHash('sha256').update(await fs.readFile(filePath)).digest('hex');

/** Every score in `dir` as the Score tab lists it: [{ file, title, musicxml, trust?, group? }]. */
export const listPiecesIn = async (dir: string, onEvent?: (ev: { kind: string; timestamp: number } & Record<string, unknown>) => void) => {
  const pieces = [];
  const skipped: string[] = [];
  try {
    await fs.mkdir(dir, { recursive: true });
    const names = (await fs.readdir(dir)).filter(isPieceFileName).sort();
    const trust = await readTrust(dir);
    const mixes = await readMixes(dir);
    // trust.json can hide an unusable version or turn My mix off (#9794).
    const { versions, hidden } = applyTrust(withMixes(await readVersions(dir), mixes), trust);
    const mixTrust = new Map(Object.values(mixes).map((m) => [m.file, m.trust]));
    for (const name of names) {
      if (hidden.has(name)) continue;
      try {
        const musicxml = await readScoreFile(path.join(dir, name));
        let entry = mixTrust.get(name) ?? trustFor(trust, name);
        // His "Verified by you" holds for the file he reviewed, finger edits aside (#9664, #11358).
        if (entry?.status === 'verified' &&
            !verifiedHolds(entry, await fileSha256(path.join(dir, name)), contentSha256(musicxml))) entry = undefined;
        const group = groupOf(versions, name);
        pieces.push({
          file: name,
          title: pieceTitle(musicxml, name),
          musicxml,
          ...(entry ? { trust: entry } : {}),
          ...(group ? { group } : {}),
        });
      } catch (err) {
        skipped.push(`${name}: ${(err as Error).message}`);
      }
    }
  } catch (err) {
    onEvent?.({ kind: 'pieces', timestamp: Date.now(), dir, error: (err as Error).message });
    throw err;
  }
  onEvent?.({ kind: 'pieces', timestamp: Date.now(), dir, count: pieces.length, skipped });
  return pieces;
};
