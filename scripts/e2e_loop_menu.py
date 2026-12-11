"""#7805 end-to-end check: JP's bars in the Loops menu, the menu with no loop on, and the loop meter.

Needs a hidden, muted test copy (memory hidden-test-copy-must-be-muted) whose MIDITUTOR_PIECES_DIR is a
scratch folder this script fills BEFORE the copy starts:
    python scripts/e2e_loop_menu.py prep <scratch-pieces-dir>
writes "Minuet (e2e).musicxml" and a homework.json naming it, with JP-style notes. Then, with
MIDITUTOR_URL / MIDITUTOR_TOKEN_FILE / MIDITUTOR_CDP set:
    python scripts/e2e_loop_menu.py check
opens the piece from Practice > Homework, and checks: the Loops menu is on the toolbar with no loop,
JP's bars are rows (m 9 to the end -> 9..last, Mm 3-4), the "last line" note is a greyed place row,
picking Bars 3-4 starts that loop in one click, the meter counts clean laps, and x hides a JP row.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

from e2e_backwards import FAILS, SCORE, check, midi_of, screen, strike, tc, tid

NAME = "Minuet (e2e).musicxml"


def prep(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SCORE, folder / NAME)
    homework = {
        "date": "12/4",
        "items": [{
            "id": "piece:minuet-e2e", "kind": "piece", "label": "Minuet (e2e)", "title": "Minuet (e2e)",
            "source": "e2e", "file": NAME,
            "notes": ["Review m 9 to the end if necessary", "Mm 3-4",
                      "Work in larger sections (around 12-16 measures)", "Isolate and practice the last line by itself"],
        }],
        "unparsed": [], "flags": [],
    }
    (folder / "homework.json").write_text(json.dumps(homework), encoding="utf-8")
    print(f"prepped {folder}")


from e2e_spots import lap  # noqa: E402  one clean lap of the loop


def check_run() -> int:
    from playwright.sync_api import sync_playwright

    check(tc.state().get("injectEnabled") is True, "inject enabled")
    with sync_playwright() as p:
        page = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"]).contexts[0].pages[0]
        page.get_by_role("button", name="Practice", exact=True).click()
        page.wait_for_timeout(300)
        page.get_by_role("button", name="Homework", exact=True).click()
        tid(page, "homework-piece").click()
        page.wait_for_selector("[data-testid=bar-now]", timeout=60000)
        page.wait_for_timeout(2000)
        tc.request("DELETE", "/loop")
        page.wait_for_timeout(1000)

        check(tid(page, "loops-idle").is_visible(), "Loops menu on the toolbar with no loop set")
        tid(page, "loops").click()
        page.wait_for_timeout(300)
        check("12/4" in tid(page, "jp-head").inner_text(), "JP's rows say which lesson")
        rows = page.locator("[data-testid^=jp-loop-]")
        ids = [rows.nth(i).get_attribute("data-testid") for i in range(rows.count())]
        check("jp-loop-3-4" in ids, "Mm 3-4 is a row", ids)
        check(any(i.startswith("jp-loop-9-") for i in ids), "m 9 to the end is a row", ids)
        check(not any(i in ("jp-loop-12-16",) for i in ids), "a size (12-16 measures) is not a row", ids)
        place = tid(page, "jp-place")
        check(place.count() == 1 and "last line" in place.inner_text(), "the last-line note shows greyed, saying why",
              place.all_inner_texts())
        check("line or page" in (place.first.get_attribute("title") or ""), "its tooltip says why it can't loop")

        tid(page, "jp-loop-3-4").click()
        page.wait_for_timeout(1000)
        loop = screen().get("loop") or {}
        check(loop.get("firstBar") == 3 and loop.get("lastBar") == 4, "one click starts looping bars 3-4", loop)
        meter = tid(page, "loop-meter")
        check(meter.get_attribute("data-kind") == "loop" and "0/5" in meter.inner_text(), "meter: 0/5 clean laps", meter.all_inner_texts())
        lap()
        lap()
        page.wait_for_timeout(500)
        check("2/5" in tid(page, "loop-meter").inner_text(), "meter: 2 clean laps = 2/5", tid(page, "loop-meter").all_inner_texts())

        tid(page, "loops").click()
        page.wait_for_timeout(300)
        tid(page, "jp-x-3-4").click()
        page.wait_for_timeout(300)
        check(tid(page, "jp-loop-3-4").count() == 0, "x takes JP's bars off the list")
        page.keyboard.press("Escape")
    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL PASS")
    return 1 if FAILS else 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "prep":
        prep(Path(sys.argv[2]))
        sys.exit(0)
    sys.exit(check_run())
