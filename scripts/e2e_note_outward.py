"""#8585 end-to-end check of Build outward note by note against a RUNNING test copy. NOT RUN YET (12/23).

Same recipe as e2e_outward.py (hidden, muted copy; MIDITUTOR_URL, MIDITUTOR_TOKEN_FILE, MIDITUTOR_CDP).
Minuet in G, loop bars 3-4, Grow by: note. The start pair moves with Start earlier / Start later, 3 clean laps
take in a note on each side, a wrong lap doesn't count, no trouble spot counts these laps, Keep going
is off meanwhile, and Build outward by bar still works as before afterwards. Still to add when it first runs:
layout change, hand switch, typed bars, and finishing the drill.

    e2e_note_outward.py            the above
    e2e_note_outward.py set DIR    starts a drill that has grown once, and stops in the middle of a lap
    (kill the copy, start it again)
    e2e_note_outward.py check DIR  the drill is back on the same notes, bar and count, and goes on from there

set and check (Jarvis, row 19854): start the copy with MIDITUTOR_TEST_SESSION=1 and --user-data-dir=DIR/ud, or it
neither saves nor restores his place.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from e2e_backwards import FAILS, SCORE, check, midi_of, play_lap, screen, strike, tc
from e2e_outward import wait_piece


def place(page) -> dict:
    """The drill and his place in it, as the tutor and the screen have them."""
    s = screen()
    return {
        "piece": s.get("piece"), "bar": s.get("measure"), "toPlay": s.get("remaining"), "wrong": s.get("wrongCount"),
        "drill": s.get("backwards"), "loop": {k: v for k, v in (s.get("loop") or {}).items() if k != "lastLapBpm"},
        "rings": page.get_by_test_id("note-ring").count(), "status": page.get_by_test_id("backwards-status").all_inner_texts(),
    }


def set_drill(page, folder: Path) -> None:
    # A built-in piece: one that was only sent to the app has another id after a relaunch.
    page.get_by_role("button", name="Score", exact=True).click()
    page.locator("select").first.select_option("minuet")
    page.wait_for_function("() => document.querySelectorAll('.vf-notehead').length > 50", timeout=60000)
    time.sleep(1.5)
    tc.request("POST", "/loop", {"firstBar": 3, "lastBar": 4})
    time.sleep(0.8)
    page.get_by_test_id("grow-by-note").click()
    page.get_by_test_id("build-outward").click()
    time.sleep(0.8)
    first = screen()["backwards"]["notes"]
    for _ in range(4):
        play_lap()
    strike([midi_of(n) for n in screen()["remaining"]])  # into the lap, so his place isn't simply the loop's start
    time.sleep(1.5)  # saved half a second after the last change
    want = place(page)
    n = want["drill"]["notes"]
    check(n["from"] < first["from"] and n["to"] > first["to"] and want["drill"]["clean"] == 1, "grown once, one clean lap since", want)
    saved = json.loads((folder / "ud" / "session.json").read_text(encoding="utf-8"))
    check((saved.get("chunk") or {}).get("notes") == n, "session.json holds the drill's notes", saved)
    (folder / "want.json").write_text(json.dumps(want), encoding="utf-8")


def check_drill(page, folder: Path) -> None:
    want = json.loads((folder / "want.json").read_text(encoding="utf-8"))
    page.get_by_role("button", name="Score", exact=True).click()
    page.wait_for_function("() => document.querySelectorAll('.vf-notehead').length > 50", timeout=60000)
    time.sleep(1.5)
    got = place(page)
    check(got == want, "the drill is back as it was", f"\n  got  {got}\n  want {want}")
    if not got["drill"] or not got["drill"].get("notes"):
        return
    notes, seq = want["drill"]["notes"], tc.state()["eventSeq"]
    play_lap()
    play_lap()
    steps = {e["step"] for e in tc.request("GET", f"/events?since={seq}&limit=2000")["events"] if e.get("kind") == "follow"}
    check(steps and min(steps) == notes["from"] and max(steps) == notes["to"], "it loops those notes and no others", (sorted(steps), notes))
    time.sleep(0.8)
    now = screen()["backwards"]
    check(now["notes"]["from"] < notes["from"] or now["notes"]["to"] > notes["to"], "with the laps from before it grows again", now)


def main(argv: list[str]) -> int:
    from playwright.sync_api import sync_playwright

    if argv:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
            page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
            {"set": set_drill, "check": check_drill}[argv[0]](page, Path(argv[1]))
        print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL PASS")
        return 1 if FAILS else 0

    seq = tc.state()["eventSeq"]
    tc.load_piece("Note outward (e2e)", SCORE.read_text(encoding="utf-8"))
    wait_piece(seq)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        by = page.get_by_test_id
        tc.request("POST", "/loop", {"firstBar": 3, "lastBar": 4})
        time.sleep(0.8)
        check(by("grow-by-bar").get_attribute("aria-pressed") == "true", "bar by bar is the default")
        tc.request("POST", "/spots", {"piece": screen()["piece"], "firstBar": 3, "lastBar": 4})
        by("grow-by-note").click()
        by("build-outward").click()
        time.sleep(0.8)
        b = screen()["backwards"]
        first = b["notes"]
        check(b["firstBar"] == 2 and b["lastBar"] == 6, "may grow one bar before, two after", b)
        check(by("note-ring").count() >= 2, "the pair is ringed", by("note-ring").count())
        check(by("keep-going").is_disabled(), "Keep going is off meanwhile")
        check("→" in by("start-earlier").inner_text(), "Start earlier names its notes", by("start-earlier").inner_text())
        by("start-earlier").click()
        time.sleep(0.5)
        check(screen()["backwards"]["notes"]["land"] < first["land"], "Start earlier moves the pair back")
        by("start-later").click()
        time.sleep(0.5)
        check(screen()["backwards"]["notes"] == first, "Start later brings it back", screen()["backwards"]["notes"])
        play_lap()
        play_lap()
        play_lap(wrong=True)
        b = screen()["backwards"]
        check(b["clean"] == 2 and b["notes"] == first, "a wrong lap doesn't count or shrink it", b)
        check("2 of 3" in by("backwards-status").inner_text(), "he sees the count", by("backwards-status").inner_text())
        play_lap()
        time.sleep(0.8)
        n = screen()["backwards"]["notes"]
        check(n["from"] < first["from"] and n["to"] > first["to"], "3 clean laps take in a note on each side", n)
        spots = [s for s in screen()["spots"] if (s["first"], s["last"]) == (3, 4)]
        check(len(spots) == 1 and spots[0]["alone"] == 0, "these laps don't count for a trouble spot", spots)
        by("build-outward").click()
        time.sleep(0.5)
        check(screen()["backwards"] is None and by("note-ring").count() == 0, "off: the rings go")
        by("grow-by-bar").click()
        tc.request("POST", "/loop", {"firstBar": 3, "lastBar": 4, "outward": True})
        time.sleep(0.8)
        b = screen()["backwards"]
        check(b["notes"] is None and b["startBar"] == 3 and b["endBar"] == 4, "bar by bar is as before", b)
    tc.request("DELETE", "/loop")
    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL PASS")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
