"""#8212 the tablet's "not advancing at all" at bar 11 of Sorcerer's, as its own test.

On the Fire tablet a score re-layout froze the page for about 2 s while Todd played on. The notes
he played meanwhile reached the app together, each stamped with the moment it arrived, so the
follower took them for grazes and wrong notes and the cursor fell bars behind: he was playing bar
11 (F2 + Bb2 + C4) while it still waited in bar 9. Notes now carry the time the key was struck.

This freezes the headless tablet build (CPU slowed 6x) for 2 s while six chords of bars 8-10 are
played 300 ms apart, then checks the cursor waits at bar 11's first chord, as he does.
    <python with playwright> scripts/e2e_tablet_bar11.py [--index out/web/index.html]
Needs a built tablet copy (npm run build:web). Exit 0 = PASS.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# #8334: no "--hold 92@4", because the pieces baked on 12/20 had no tie on bar 4's second Ab6, so it is
# struck. Not Todd's doing, as 39ad01e said: our own Review app copied an older score over the Mac's on
# 12/17 and wiped his ties on bars 2 and 4 (#8535). He put bar 4's back on 12/22: a build baked from
# that score needs "--hold", "92@4" here again.
HARNESS = [sys.executable, str(ROOT / "scripts" / "perf_tablet_web.py")]


def main() -> int:
    extra = sys.argv[1:]
    with tempfile.TemporaryDirectory() as tmp:
        clean = Path(tmp) / "clean.json"
        subprocess.run(HARNESS + ["--throttle", "1", "--last-bar", "12", "--json", str(clean)] + extra,
                       stdout=subprocess.DEVNULL, check=False)
        steps = json.loads(clean.read_text())["all_steps"]
        at = next(i for i, s in enumerate(steps) if s["measure"] == 8)
        target = next(i for i, s in enumerate(steps) if s["measure"] == 11)
        out = Path(tmp) / "burst.json"
        code = subprocess.run(HARNESS + ["--throttle", "6", "--last-bar", "12", "--burst-from", str(clean),
                                         "--burst-at", str(at), "--burst-steps", str(target - at),
                                         "--json", str(out)] + extra, stdout=subprocess.DEVNULL, check=False).returncode
        result = json.loads(out.read_text())
    burst = next(e for e in result["events"] if "in_step" in e)
    ok = code == 0 and burst["in_step"] and burst["after_bar"] == 11
    print(("PASS" if ok else "FAIL") + f": after the freeze the cursor waits in bar {burst['after_bar']} for "
          f"{burst['waits_for']} (he is at bar 11: {burst['expected']}); reached bar {result['final_measure']}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
