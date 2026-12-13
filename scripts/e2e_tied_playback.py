"""#6425 end-to-end check: "Play it for me" holds tied chords their full tied length.

Launch a packaged, muted, hidden copy (memory hidden-test-copy-must-be-muted), then run with
MIDITUTOR_URL / MIDITUTOR_TOKEN_FILE / MIDITUTOR_CDP set. Loads his Sorcerer's Apprentice
(read only), loops bars 21-41, plays one lap and reads window.__playLog.

Bars 31-32: G3 Eb3 B2 tied, 1.5 + 0.5 = 2 beats. Bars 33-35: F3 Ab3 B3 tied over three bars,
3 x 1.5 = 4.5 beats. Before the fix each sounded only until the next step.

Then Quidam (Easy) from ~/MidiTutor Pieces or MIDITUTOR_LIBRARY (read only), bars 53-54 (after its long repeat, which a loop
inside would span twice): bar 54's F4 eighth tied to a half sounds once, 0.5 + 2 = 2.5 beats, after
the F4 of the opening chord (1 beat). Before its ties were read off the page (11/29 complaint) the
file had none, so it struck twice: [1.0, 0.5, 0.5, 2.0].
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from miditutor_mcp import tutor_client as tc

FAILS = []
SCORE = Path.home() / "MidiTutor Pieces" / "sorcerers-apprentice.musicxml"
QUIDAM = Path(os.environ.get("MIDITUTOR_LIBRARY", Path.home() / "MidiTutor Pieces")) / "quidam-from-quidam.musicxml"


def check(label, condition, detail=""):
    print(f"{'PASS' if condition else 'FAIL'}: {label}" + ("" if condition else f"  {detail}"))
    if not condition:
        FAILS.append(label)


def screen():
    return tc.state().get("screen") or {}


def events_since(seq, kind):
    return [e for e in tc.request("GET", f"/events?since={seq}&limit=5000")["events"] if e.get("kind") == kind]


def wait_for(fn, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got = fn()
        if got:
            return got
        time.sleep(0.1)
    return None


def play_lap(title, score, first, last):
    """Load a piece, loop bars first-last, play one lap of "Play it for me"; return (log, bpm)."""
    from playwright.sync_api import sync_playwright

    seq = tc.state()["eventSeq"]
    tc.load_piece(title, score.read_text(encoding="utf-8"))
    if not wait_for(lambda: events_since(seq, "piece"), 30):
        raise RuntimeError(f"{title} never loaded")
    time.sleep(2)
    tc.request("POST", "/loop", {"firstBar": first, "lastBar": last})
    time.sleep(1)

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        page.evaluate("window.__playLog = []")
        seq = tc.state()["eventSeq"]
        page.get_by_test_id("watch").click()
        on = wait_for(lambda: [e.get("data", e) for e in events_since(seq, "watch") if e.get("data", e).get("on")])
        bpm = on[0]["bpm"] if on else 80
        print(title, "bpm", bpm)
        # One lap: the cursor reaches the last bar, then wraps back to the first.
        check(f"{title}: reached bar {last}", wait_for(lambda: screen().get("measure", 0) >= last, 120))
        check(f"{title}: wrapped to bar {first}", wait_for(lambda: screen().get("measure") == first, 30))
        log = page.evaluate("window.__playLog")
        page.get_by_test_id("watch").click()
        browser.close()
    print(title, "entries", len(log))
    return log, bpm


def main():
    wait_for(lambda: tc.state().get("rendererConnected"), 30)

    log, bpm = play_lap("Sorcerer tied (e2e)", SCORE, 21, 41)
    beats = lambda e: round(e["duration"] * bpm / 60, 3)

    def find(chord):
        return [beats(e) for e in log if set(chord) <= set(e["notes"])]

    a = find([55, 51, 47])
    b = find([53, 56, 59])
    print("bars 31-32 chord:", a, "bars 33-35 chord:", b)
    check("bars 31-32 tied chord struck once, 2 beats", a == [2.0], a)
    check("bars 33-35 tied chord struck once, 4.5 beats", b == [4.5], b)
    check("no note has zero or negative length", all(beats(e) > 0 for e in log))

    log, bpm = play_lap("Quidam tied (e2e)", QUIDAM, 53, 54)
    f4 = find([65])
    print("Quidam bars 53-54 F4:", f4)
    check("Quidam bar 54: tied F4 struck once, 2.5 beats", f4 == [1.0, 0.5, 2.5], f4)


if __name__ == "__main__":
    main()
    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL PASS")
    sys.exit(1 if FAILS else 0)
