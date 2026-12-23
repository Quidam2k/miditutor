"""#8543, proof b: the app and the list put the same marks on every score. Works on copies, only reads them.

    score_proof_app.py FOLDER

For each score, the app's own code (setMarks in src/shared/fingering.ts) puts in three sets of marks: his own on the
score stripped bare, and twice a random mix of fingers, ties and removals. Each result must have exactly the marks the
list would give, on the same notes, and no note changed.
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from score_master import VALUES, scores_in  # noqa: E402
from score_notes import FINGER, TIE, Sheet, notes_hash, with_marks  # noqa: E402

APP = """
import { readFileSync, writeFileSync } from 'node:fs';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import { setMarks } from './src/shared/fingering';
import { markOf } from './src/shared/scoreEdits';
import { contentSha256 } from './src/main/contentSha';
const impl = { parse: (x) => new DOMParser({ errorHandler: { warning: () => undefined } }).parseFromString(x, 'text/xml'), serialize: (d) => new XMLSerializer().serializeToString(d) };
for (const { from, to, marks } of JSON.parse(readFileSync(process.argv[2], 'utf8'))) {
  const done = setMarks(readFileSync(from, 'utf8'), marks.map((m) => ({ target: m, mark: markOf(m) })), impl);
  writeFileSync(to, done.xml);
  writeFileSync(to + '.json', JSON.stringify({ missed: done.missed.length, notes: contentSha256(done.xml) }));
}
"""


def as_the_app_says_it(sheet: Sheet, wanted: dict) -> list[dict]:
    out = []
    for (key, kind), value in wanted.items():
        n = sheet.only(key)
        out.append({"measure": n.bar, "staff": n.staff, "onset": float(n.onset), "midi": float(n.midi), "kind": kind, "value": value})
    return out


def main() -> int:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    count, wrong, jobs, right = Counter(), [], [], []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for piece, path in scores_in(Path(sys.argv[1])).items():
            data, roll = path.read_bytes(), random.Random(piece)
            sheet = Sheet(data)
            own, keys = sheet.marks(), [k for k in sheet.at if sheet.only(k)]
            sets = [(with_marks(data, {}), own)]
            for _ in range(2):
                sets.append((data, {(k, kind): roll.choice(sorted(VALUES[kind])) for k in keys for kind in (FINGER, TIE) if roll.random() < 0.3}))
            for i, (start, edits) in enumerate(sets):
                source, to = Path(tmp) / f"{len(jobs)}.in", Path(tmp) / f"{len(jobs)}.out"
                source.write_bytes(start)
                jobs.append({"from": str(source), "to": str(to), "marks": as_the_app_says_it(sheet, edits)})
                want = {at: v for at, v in (Sheet(start).marks() | edits).items() if v}
                right.append((f"{piece} ({'his own' if not i else 'random'})", start, want, to))
                count["marks put in or taken away"] += len(edits)
            count["pieces"] += 1
        (Path(tmp) / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")
        script = Path(tmp) / "app.cjs"
        esbuild = ROOT / "node_modules" / "esbuild" / "bin" / "esbuild"
        subprocess.run(["node", str(esbuild), "--bundle", "--platform=node", "--log-level=error", f"--outfile={script}"],
                       input=APP.encode(), cwd=ROOT, check=True)
        subprocess.run(["node", str(script), str(Path(tmp) / "jobs.json")], check=True)
        for name, start, want, to in right:
            made, said = to.read_bytes(), json.loads(Path(f"{to}.json").read_text())
            count["scores compared"] += 1
            if said["missed"]:
                wrong.append(f"{name}: the app found no note for {said['missed']}")
            if Sheet(made).marks() != want or Sheet(with_marks(start, want)).marks() != want:
                wrong.append(f"{name}: other marks")
            if not notes_hash(made) == notes_hash(start) == said["notes"]:
                wrong.append(f"{name}: other notes, or another sum for the same notes")
    for name, value in count.items():
        print(f"{name:<28}{value}")
    print(f"{'FAILURES':<28}{len(wrong)}")
    print("\n".join(wrong[:40]))
    return 1 if wrong or not count["pieces"] else 0


if __name__ == "__main__":
    sys.exit(main())
