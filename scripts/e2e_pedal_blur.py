"""#7840 end-to-end: the pedal held through a chord change, against a RUNNING hidden muted app (memory
hidden-test-copy-must-be-muted; env MIDITUTOR_URL / MIDITUTOR_TOKEN_FILE / MIDITUTOR_CDP).

Fixture: bar 1 under a C symbol (C4 E4 G4 C5), bar 2 under F (F4 A4 C5 A4). Loop 1-2.
1. Clean pedalling: pedal down through bar 1, lifted 0.1 s after bar 2's first note -> no 'pedal-blur'.
2. Blurred: pedal held 1 s into bar 2, three laps -> a 'pedal-blur' event per lap at bar 2 (E4 G4 blurred),
   nothing shown while playing, then after the 4 s pause the banner "The pedal stayed down through the
   chord change at bar 2 ..." [Loop bars 1-2].
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from miditutor_mcp import tutor_client as tc
from scripts.e2e_overrun import FAILS, check, events_since, wait_for

BARS = [("C", [("C", 4), ("E", 4), ("G", 4), ("C", 5)]), ("F", [("F", 4), ("A", 4), ("C", 5), ("A", 4)])]
MIDI = {("C", 4): 60, ("E", 4): 64, ("G", 4): 67, ("C", 5): 72, ("F", 4): 65, ("A", 4): 69}


def fixture():
    head = ("<attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
            "<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>")
    out = []
    for i, (root, notes) in enumerate(BARS, 1):
        body = "".join(f"<note><pitch><step>{s}</step><octave>{o}</octave></pitch><duration>1</duration>"
                       "<type>quarter</type></note>" for s, o in notes)
        harmony = f"<harmony><root><root-step>{root}</root-step></root><kind>major</kind></harmony>"
        out.append(f'<measure number="{i}">{head if i == 1 else ""}{harmony}{body}</measure>')
    return ('<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1">'
            '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1">'
            + "".join(out) + "</part></score-partwise>")


def tap(note, hold=0.05):
    tc.request("POST", "/inject", {"notes": [note], "kind": "noteon", "velocity": 90})
    time.sleep(hold)
    tc.request("POST", "/inject", {"notes": [note], "kind": "noteoff", "velocity": 64})


def pedal(down):
    tc.request("POST", "/inject-pedal", {"down": down})
    time.sleep(0.05)


def lap(hold_into_bar2):
    """Pedal down through bar 1; lifted hold_into_bar2 s after bar 2's first note."""
    pedal(True)
    for n in BARS[0][1]:
        tap(MIDI[n])
        time.sleep(0.25)
    notes2 = [MIDI[n] for n in BARS[1][1]]
    tap(notes2[0])
    t0 = time.monotonic()
    for n in notes2[1:]:
        if time.monotonic() - t0 >= hold_into_bar2:
            pedal(False)
        time.sleep(0.3)
        tap(n)
    pedal(False)
    time.sleep(0.3)


def screen():
    return tc.state().get("screen") or {}


def main():
    from playwright.sync_api import sync_playwright

    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        page.evaluate("window.__adviceNoGap = true")

        seq = tc.state()["eventSeq"]
        tc.load_piece("Pedal blur clean (e2e)", fixture())
        if not wait_for(lambda: events_since(seq, "piece"), 30):
            raise RuntimeError("piece never loaded")
        time.sleep(1.5)
        tc.request("POST", "/loop", {"firstBar": 1, "lastBar": 2})
        time.sleep(1)
        seq = tc.state()["eventSeq"]
        lap(hold_into_bar2=0.0)  # lifted at the next note, 0.3 s on: inside the window
        time.sleep(0.5)
        check("clean pedalling: no pedal-blur", not events_since(seq, "pedal-blur"))

        seq = tc.state()["eventSeq"]
        tc.load_piece("Pedal blur (e2e)", fixture())
        if not wait_for(lambda: events_since(seq, "piece"), 30):
            raise RuntimeError("piece never loaded")
        time.sleep(1.5)
        tc.request("POST", "/loop", {"firstBar": 1, "lastBar": 2})
        time.sleep(1)
        seq = tc.state()["eventSeq"]
        shown_while_playing = False
        for _ in range(3):
            lap(hold_into_bar2=1.0)
            shown_while_playing = shown_while_playing or bool(screen().get("advice"))
        blurs = events_since(seq, "pedal-blur")
        print("pedal-blur:", blurs)
        check("a pedal-blur per lap at bar 2", len(blurs) == 3 and all(e.get("bar") == 2 for e in blurs))
        check("blurred notes are E4 and G4", all(e.get("blurred") == ["E4", "G4"] for e in blurs))
        check("nothing shown while playing", not shown_while_playing)
        ev = wait_for(lambda: [e for e in events_since(seq, "advice") if e.get("shown")], 12) or [{}]
        adv = screen().get("advice") or {}
        print("advice:", adv)
        check("pedalBlur banner after the pause", adv.get("rule") == "pedalBlur"
              and "pedal stayed down through the chord change at bar 2" in (adv.get("text") or ""))
        check("banner on screen", "chord change at bar 2" in page.get_by_test_id("advice").inner_text())
        page.get_by_test_id("advice-loop").click()
        time.sleep(1)
        loop = screen().get("loop") or {}
        check("[Loop bars 1-2] keeps the loop", (loop.get("firstBar"), loop.get("lastBar")) == (1, 2))
        page.evaluate("window.__adviceNoGap = false")
        browser.close()

    print("passed" if not FAILS else f"failed: {FAILS}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
