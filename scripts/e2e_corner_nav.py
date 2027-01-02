"""#9069 corner Prev / Next, the draggable green bar, and neighbours on the mini staff, against the RUNNING
hidden muted app (launch line: memory hidden-test-copy-must-be-muted; MIDITUTOR_URL / MIDITUTOR_CDP /
MIDITUTOR_TOKEN_FILE set, test ports only).

Checks: Prev / Next sit in the score's top corners and not in the top bar; Next moves the bar on and Prev back;
the corner Next is not on top of Restart; dragging the bar right lands it on a later note with the follower
following (the next note asked for changes), without opening the finger picker; a press on the bar that doesn't
move is not a drag; the mini staff shows the notes before and after, the current ones green, and after a Next
the old current notes are the new "before".
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_backwards import FAILS, SCORE, check, screen, tc, tid

OUT = Path("screengrab")
CURSOR = """() => { const c = [...document.querySelectorAll('img[id^=cursorImg]')].find(e => e.getBoundingClientRect().width > 0);
  if (!c) return null; const r = c.getBoundingClientRect(); const panel = document.querySelector('[data-testid=score-panel]');
  // pos: where it is in the score, whatever the Strip has scrolled (left is where it is on screen).
  return { x: r.left + r.width / 2, y: r.top + r.height / 2, left: r.left, top: r.top, pos: r.left + (panel ? panel.scrollLeft : 0) }; }"""
MINI = """() => [...document.querySelectorAll('[data-testid=mini-staff]')].map(e => ({
  clef: e.dataset.clefs, keys: e.dataset.keys, prev: e.dataset.prevKeys, next: e.dataset.nextKeys,
  green: [...e.querySelectorAll('g, path, rect')].some(p => (p.getAttribute('fill') || '').toLowerCase() === '#15803d'),
  grey: [...e.querySelectorAll('g, path, rect')].some(p => (p.getAttribute('fill') || '').toLowerCase() === '#9ca3af') }))"""


def main() -> int:
    seq = tc.state()["eventSeq"]
    tc.load_piece("Corner nav (e2e)", SCORE.read_text(encoding="utf-8"))
    for _ in range(40):
        if any(e.get("kind") == "piece" for e in tc.request("GET", f"/events?since={seq}&limit=2000")["events"]):
            break
        time.sleep(0.5)
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        page = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"]).contexts[0].pages[0]
        page.get_by_role("button", name="Score", exact=True).click()
        page.wait_for_selector("[data-testid=bar-now]", timeout=30000)
        # A hidden window barely animates: a smooth scroll would never settle before a measurement (as e2e_wheel_edit).
        page.evaluate("""() => { const scrollTo = Element.prototype.scrollTo;
          Element.prototype.scrollTo = function (o) { scrollTo.call(this, { ...o, behavior: 'auto' }); }; }""")
        page.get_by_role("button", name="Strip", exact=True).click()
        page.wait_for_timeout(1500)

        # 1. The corners.
        prev, nxt = page.get_by_test_id("corner-prev"), page.get_by_test_id("corner-next")
        check(prev.is_visible() and nxt.is_visible(), "Prev and Next are shown")
        panel = page.get_by_test_id("score-panel").bounding_box()
        pb, nb = prev.bounding_box(), nxt.bounding_box()
        check(bool(panel and pb and nb), "boxes measured")
        if panel and pb and nb:
            check(abs(pb["x"] - panel["x"]) < 12 and abs(pb["y"] - panel["y"]) < 12, "Prev is in the score's top-left corner", (pb, panel))
            check(abs(nb["x"] + nb["width"] - panel["x"] - panel["width"]) < 12 and abs(nb["y"] - panel["y"]) < 12,
                  "Next is in the score's top-right corner", (nb, panel))
            restart = page.get_by_role("button", name="Restart").bounding_box()
            overlap = restart and not (nb["x"] > restart["x"] + restart["width"] or restart["x"] > nb["x"] + nb["width"]
                                       or nb["y"] > restart["y"] + restart["height"] or restart["y"] > nb["y"] + nb["height"])
            check(not overlap, "Next does not overlap Restart", (nb, restart))
        toolbar_has = page.evaluate("() => [...document.querySelectorAll('[data-testid=toolbar-row] button')].map(b => b.textContent.trim())")
        check(not any(t in ("◀ Prev", "Next ▶") for t in toolbar_has), "Prev / Next are not in the top bar", toolbar_has)
        page.get_by_test_id("menu-more").click()
        page.wait_for_timeout(200)
        more_has = page.evaluate("() => [...document.querySelectorAll('[data-testid=menu-more-panel] button')].map(b => b.textContent.trim())")
        check(not any(t in ("◀ Prev", "Next ▶") for t in more_has), "nor in the More menu", more_has)
        page.keyboard.press("Escape")

        # 2. Next / Prev move the bar.
        start = page.evaluate(CURSOR)
        want0 = screen().get("remaining")
        nxt.click()
        page.wait_for_timeout(300)
        after = page.evaluate(CURSOR)
        check(bool(start and after) and after["pos"] > start["pos"], "Next moves the bar on", (start, after))
        check(screen().get("remaining") != want0, "and the follower asks for the next note", (want0, screen().get("remaining")))
        prev.click()
        page.wait_for_timeout(300)
        back = page.evaluate(CURSOR)
        check(bool(back and start) and abs(back["pos"] - start["pos"]) < 2, "Prev brings it back", (start, back))

        # 3. Mini staff neighbours (needs the keyboard on, which it is by default in Strip).
        if not page.get_by_test_id("mini-staff-toggle").count():
            page.get_by_label("Keyboard", exact=True).check()
            page.wait_for_timeout(300)
        toggle = tid(page, "mini-staff-toggle")
        if toggle.count() and not toggle.is_checked():
            toggle.check()
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        first = page.evaluate(MINI)
        check(len(first) > 0, "the mini staff is drawn", first)
        check(all(m["prev"] == "" for m in first), "at the first note there is nothing before", first)
        check(any(m["next"] for m in first), "and the next notes are shown after", first)
        check(any(m["green"] for m in first), "the notes to play now are green", first)
        check(any(m["grey"] for m in first), "their neighbours grey", first)
        nxt.click()
        nxt.click()
        page.wait_for_timeout(400)
        before = {m["clef"]: m["keys"] for m in page.evaluate(MINI)}
        nxt.click()
        page.wait_for_timeout(400)
        now = page.evaluate(MINI)
        check(any(m["prev"] and m["prev"] == before.get(m["clef"]) for m in now),
              "after Next, the notes just left are drawn before", (before, now))
        page.screenshot(path=str(OUT / "e2e_corner_nav_mini.png"))
        prev.click()
        prev.click()
        prev.click()
        page.wait_for_timeout(300)

        # 4. Drag the bar.
        start = page.evaluate(CURSOR)
        bar0 = screen().get("measure")
        want0 = screen().get("remaining")
        check(bool(start), "the bar is on screen", start)
        if start:
            # A press on the bar that does not move is a tap, not a drag.
            page.mouse.move(start["x"], start["y"])
            page.mouse.down()
            page.mouse.up()
            page.wait_for_timeout(300)
            still = page.evaluate(CURSOR)
            check(still and abs(still["pos"] - start["pos"]) < 2, "a press without moving leaves the bar", (start, still))
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            page.mouse.move(start["x"] + 2, start["y"])
            page.mouse.down()
            for dx in range(10, 260, 25):
                page.mouse.move(start["x"] + dx, start["y"])
                page.wait_for_timeout(20)
            mid = page.evaluate(CURSOR)
            check(mid and mid["pos"] > start["pos"] + 100, "the bar follows the pointer while dragging", (start, mid))
            page.mouse.up()
            page.wait_for_timeout(500)
            end = page.evaluate(CURSOR)
            check(end and end["pos"] > start["pos"] + 100, "let go, the bar stays on a later note", (start, end))
            check(screen().get("remaining") != want0, "and the follower is there too", (want0, screen().get("remaining")))
            check(screen().get("measure", 0) >= (bar0 or 0), "the bar number did not go back", (bar0, screen().get("measure")))
            check(page.get_by_test_id("finger-picker").count() == 0, "a drag does not open the finger picker")
            page.screenshot(path=str(OUT / "e2e_corner_nav_drag.png"))

        # 5. Two pages: a drag does not turn the pages under the pointer; it lands, and the corners still show.
        page.get_by_role("button", name="Two pages", exact=True).click()
        page.wait_for_timeout(2500)
        for _ in range(8):
            prev.click()
        page.wait_for_timeout(500)
        start = page.evaluate(CURSOR)
        bar0 = screen().get("measure")
        check(bool(start) and prev.is_visible() and nxt.is_visible(), "Two pages: bar and corners shown", start)
        if start:
            page.mouse.move(start["x"] + 2, start["y"])
            page.mouse.down()
            lefts = []
            for dx in range(10, 260, 25):
                page.mouse.move(start["x"] + dx, start["y"])
                page.wait_for_timeout(30)
                c = page.evaluate(CURSOR)
                lefts.append(round(c["pos"]) if c else None)
            page.mouse.up()
            page.wait_for_timeout(600)
            end = page.evaluate(CURSOR)
            check(all(a is not None and b is not None and b >= a for a, b in zip(lefts, lefts[1:])),
                  "Two pages: the bar only moves forward while dragging forward", lefts)
            check(end and end["pos"] > start["pos"] + 100, "Two pages: let go, it stays on a later note", (start, end))
            check(screen().get("measure", 0) >= (bar0 or 0), "Two pages: the bar number did not go back", (bar0, screen().get("measure")))
            page.screenshot(path=str(OUT / "e2e_corner_nav_pages.png"))
        page.get_by_role("button", name="Strip", exact=True).click()
        page.wait_for_timeout(1000)

    print("FAILED: " + "; ".join(FAILS) if FAILS else "ALL PASS")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
