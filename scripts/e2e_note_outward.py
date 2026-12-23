"""#8585 end-to-end check of Build outward note by note against a RUNNING test copy. NOT RUN YET (12/23).

Same recipe as e2e_outward.py (hidden, muted copy; MIDITUTOR_URL, MIDITUTOR_TOKEN_FILE, MIDITUTOR_CDP).
Minuet in G, loop bars 3-4, Grow by: note. The start pair moves with Start earlier / Start later, 3 clean laps
take in a note on each side, a wrong lap doesn't count, no trouble spot counts these laps, Keep going
is off meanwhile, and Build outward by bar still works as before afterwards. Still to add when it first runs: the saved drill comes back on the same
notes after a relaunch (Jarvis, row 19854), layout change, hand switch, typed bars,
and finishing the drill.
"""
from __future__ import annotations

import os
import sys
import time

from e2e_backwards import FAILS, SCORE, check, play_lap, screen, tc
from e2e_outward import wait_piece


def main() -> int:
    from playwright.sync_api import sync_playwright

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
    sys.exit(main())
