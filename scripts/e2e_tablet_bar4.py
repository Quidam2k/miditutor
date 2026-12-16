"""#8178 end-to-end check: Sorcerer's bar 4 the way Todd plays it, against a RUNNING hidden app.

The tablet stalled at the end of bar 4 because its copy of the score was baked from Solace's stale
file, which lacks the "hold" mark Todd put on bar 4's 8va A-flat 6 on Pinocchio. He never strikes
that note again (it rings on), so a copy without the mark waits for it forever.

Launch a hidden, muted copy as in scripts/e2e_held_ties.py (MIDITUTOR_ALLOW_INJECT=1, scratch
MIDITUTOR_PIECES_DIR), then:
    python scripts/e2e_tablet_bar4.py out/web-pieces/sorcerers-apprentice.musicxml          -> reaches bar 5
    python scripts/e2e_tablet_bar4.py <stale copy> --expect-stall                           -> stuck in bar 4
It plays every note the cursor asks for, keeping keys down like his pedal, except bar 4's A-flat 6.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from miditutor_mcp import tutor_client as tc  # noqa: E402
from scripts.e2e_held_ties import FAILS, check, midi_of, screen, send  # noqa: E402

AB6 = 92  # the note he lets ring at the end of bar 4


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    expect_stall = "--expect-stall" in sys.argv
    xml = Path(args[0]).read_text(encoding="utf-8")
    for _ in range(60):
        try:
            if tc.state().get("rendererConnected"):
                break
        except tc.TutorUnavailable:
            pass
        time.sleep(1)
    else:
        sys.exit("app not reachable / renderer not connected")

    seq = tc.state()["eventSeq"]
    tc.load_piece("Bar 4 (e2e)", xml)
    for _ in range(40):
        events = tc.request("GET", f"/events?since={seq}&limit=2000")["events"]
        if any(e.get("kind") == "piece" for e in events):
            break
        time.sleep(0.5)
    time.sleep(1.5)
    check(screen().get("measure") == 1, "fresh at bar 1", screen())

    down: set[int] = set()
    asked_ab6 = False
    for _ in range(80):
        s = screen()
        if s.get("measure", 0) >= 5:
            break
        remaining = [midi_of(n) for n in s.get("remaining", [])]
        if s.get("measure") == 4 and AB6 in remaining:
            asked_ab6 = True
            remaining.remove(AB6)
        if not remaining:
            time.sleep(1.0)  # nothing he would play: give it a moment, then stop
            if not [midi_of(n) for n in screen().get("remaining", []) if midi_of(n) != AB6]:
                break
            continue
        for note in remaining:
            if note in down:
                send("noteoff", note)
                down.discard(note)
                time.sleep(0.05)
        for note in remaining:
            send("noteon", note)
            down.add(note)
            time.sleep(0.03)
        time.sleep(0.4)
    s = screen()
    for note in down:
        send("noteoff", note)

    if expect_stall:
        check(s.get("measure") == 4 and asked_ab6, "stale copy: stuck in bar 4 waiting for the A-flat 6", s.get("measure"))
    else:
        check(not asked_ab6, "bar 4 never asks for the held A-flat 6")
        check(s.get("measure") == 5, "cursor reached bar 5", s.get("measure"))
        check(s.get("wrongCount") == 0, "no wrong notes", s.get("feedback"))
    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL PASS")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
