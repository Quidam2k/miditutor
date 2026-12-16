"""#8214 end-to-end check: the desk copy stops judging while the tablet tutor is played, against a RUNNING
hidden app and a scratch beacon (never Solace's real one).

    python scripts/tablet_beacon.py --port 8766 --bind 127.0.0.1 --log <scratch>/beacon.log
    echo http://127.0.0.1:8766/beacon > <scratch>/beacon
Launch a packaged, muted, hidden copy (memory hidden-test-copy-must-be-muted) with, in addition,
    MIDITUTOR_BEACON_FILE=<scratch>/beacon
then MIDITUTOR_URL / MIDITUTOR_TOKEN_FILE / MIDITUTOR_CDP as in e2e_end_wrap.py and
    BEACON=http://127.0.0.1:8766/beacon python scripts/e2e_tablet_quiet.py

Tablet notes posted -> "Tablet in use" banner within a poll; wrong and right keys are not judged (no
follow event). His own Pause is never taken over. Tablet quiet -> the app listens again on its own
(notes go stale at 30 s, released 60 s after the last fresh poll), and a wrong key is judged again.
"""

import json
import os
import sys
import time
import urllib.request

from miditutor_mcp import tutor_client as tc
from scripts.e2e_end_wrap import ascii, load, tap
from scripts.e2e_overrun import FAILS, check, events_since, wait_for

BEACON = os.environ.get("BEACON", "http://127.0.0.1:8766/beacon")


def post_tablet_notes():
    body = json.dumps({"events": [{"kind": "notes", "count": 1, "bar": 1}]}).encode()
    req = urllib.request.Request(BEACON, data=body, headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=3).read()


def banner_by(page):
    b = page.get_by_test_id("pause-banner")
    return (b.get_attribute("data-pause-by") or "you") if b.count() else None


def judged_since(seq):
    return [e for e in events_since(seq, "follow")]


def tablet_pauses(page):
    load(page, "Tablet quiet (e2e)")
    post_tablet_notes()
    check("tablet banner within a poll", wait_for(lambda: banner_by(page) == "tablet", 8))
    print("banner:", ascii(page.get_by_test_id("pause-banner").inner_text()))
    seq = tc.state()["eventSeq"]
    tap(61)
    time.sleep(0.3)
    tap(60)
    time.sleep(1.0)
    check("nothing judged while the tablet plays", not judged_since(seq))
    # Keep the tablet "playing" for 20 s: the pause holds throughout.
    for _ in range(4):
        time.sleep(5)
        post_tablet_notes()
        check("still tablet-paused", banner_by(page) == "tablet")
    t0 = time.time()
    check("listens again by itself after the tablet goes quiet", wait_for(lambda: banner_by(page) is None, 110))
    print(f"released after {time.time() - t0:.0f} s of tablet silence")
    seq = tc.state()["eventSeq"]
    tap(61)
    check("a wrong key is judged again", wait_for(lambda: any(e.get("result") == "wrong" for e in judged_since(seq)), 5))


def own_pause_kept(page):
    load(page, "Tablet quiet own pause (e2e)")
    page.get_by_test_id("pause-button").click()
    check("his own pause shows", banner_by(page) == "you")
    post_tablet_notes()
    time.sleep(7)
    check("tablet does not take over his pause", banner_by(page) == "you")
    post_tablet_notes()
    page.get_by_test_id("pause-resume").click()
    # Ending HIS pause while the tablet plays hands over to the tablet pause.
    check("tablet pause takes over once his own pause ends", wait_for(lambda: banner_by(page) == "tablet", 8))


def resume_by_hand_sticks(page):
    load(page, "Tablet quiet resume (e2e)")
    post_tablet_notes()
    check("tablet banner", wait_for(lambda: banner_by(page) == "tablet", 8))
    page.get_by_test_id("pause-resume").click()
    post_tablet_notes()
    time.sleep(7)
    check("his 'Listen here' sticks while the tablet plays", banner_by(page) is None)


def main():
    from playwright.sync_api import sync_playwright

    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        for scenario in (tablet_pauses, resume_by_hand_sticks):
            try:
                scenario(page)
            except Exception as err:
                check(f"{scenario.__name__} ran", False)
                print(scenario.__name__, "error:", ascii(str(err)))
            time.sleep(95)  # let the tablet go stale between scenarios
        try:
            own_pause_kept(page)
        except Exception as err:
            check("own_pause_kept ran", False)
            print("own_pause_kept error:", ascii(str(err)))

    print("passed" if not FAILS else f"failed: {FAILS}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
