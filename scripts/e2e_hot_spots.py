"""#7425 end-to-end: the hot-spot offer after whole play-throughs, against a RUNNING hidden muted app
(see memory hidden-test-copy-must-be-muted; env MIDITUTOR_URL / MIDITUTOR_TOKEN_FILE / MIDITUTOR_CDP).

An 8-bar piece, no loop, played start to finish 3 times with a wrong note in bars 4 and 5 each time
-> after the third pass, once he pauses: "In your last 3 play-throughs, the misses were in bars A-B
(3 of 3). Loop bars A-B?" -> [Loop bars A-B] sets that loop. Two passes alone show no hot-spot banner.
The piece name carries the run's time so earlier runs' logs never count.
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from miditutor_mcp import tutor_client as tc
from scripts.e2e_overrun import FAILS, check, events_since, wait_for
from scripts.e2e_advice_rules import lap, load, screen

BARS = 8
WRONG = (4, 5)


def whole_pass(page):
    lap(range(1, BARS + 1), wrong_in=WRONG)
    # Keys up + a beat: the score wraps to bar 1 (#7230); the next pass starts only once it has.
    wrapped = wait_for(lambda: page.get_by_test_id("end-wrapped").count() > 0
                       or int(page.get_by_test_id("bar-now").input_value() or 0) == 1, 6)
    check("back on bar 1 after the pass", bool(wrapped))
    time.sleep(0.5)


def main():
    from playwright.sync_api import sync_playwright

    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        page.evaluate("window.__adviceNoGap = true")
        try:
            load(f"Hot spots {int(time.time())} (e2e)", BARS)
            check("no loop set", not (screen().get("loop") or {}).get("firstBar"))
            seq = tc.state()["eventSeq"]
            whole_pass(page)
            whole_pass(page)
            time.sleep(5)  # past the 4 s pause gate
            early = [e for e in events_since(seq, "advice") if e.get("rule") == "hotSpots"]
            check("two passes: no hot-spot banner", not early)
            seq = tc.state()["eventSeq"]
            whole_pass(page)
            passes = events_since(seq, "pass")
            check("third pass logged whole", bool(passes) and passes[-1].get("firstBar") == 1
                  and passes[-1].get("lastBar") == BARS)
            ev = wait_for(lambda: [e for e in events_since(seq, "advice")
                                   if e.get("shown") and e.get("rule") == "hotSpots"], 12) or [{}]
            adv = screen().get("advice") or {}
            print("advice:", adv)
            span = (adv.get("action") or {}).get("span") or {}
            check("hot-spot banner shown", adv.get("rule") == "hotSpots" and bool(ev[0]))
            check("text names the passes and the bars",
                  (adv.get("text") or "").startswith("In your last 3 play-throughs, the misses were in bars ")
                  and "(3 of 3)" in (adv.get("text") or ""))
            check("loop covers bars 4-5", span.get("first", 99) <= 4 and span.get("last", 0) >= 5
                  and span["last"] - span["first"] + 1 <= 5)
            check("banner text on screen", "play-throughs" in page.get_by_test_id("advice").inner_text())
            page.get_by_test_id("advice-loop").click()
            time.sleep(1)
            loop = screen().get("loop") or {}
            print("loop:", loop)
            check("[Loop bars A-B] sets that loop",
                  (loop.get("firstBar"), loop.get("lastBar")) == (span.get("first"), span.get("last")))
        except Exception as err:
            check("hot spots ran", False)
            print("error:", err)
        finally:
            page.evaluate("window.__adviceNoGap = false")

    print("passed" if not FAILS else f"failed: {FAILS}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
