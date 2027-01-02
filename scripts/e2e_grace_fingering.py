"""#9102 end-to-end check: grace notes get finger numbers on the score and the keys, and can be set.

Writes its own test score "grace-fingers" into the scratch Pieces folder. Bar 1: a grace D5 (finger 2)
before E5 (3). Bar 2: a grace E5 (no finger) before E5 (4), the same pitch, so an edit landing on the
wrong one shows. Start the hidden, muted test copy first (memory hidden-test-copy-must-be-muted), then
    MIDITUTOR_CDP=http://127.0.0.1:9347 python scripts/e2e_grace_fingering.py <scratch>/pieces [shot.png]
"""
from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

CDP = os.environ.get("MIDITUTOR_CDP", "http://127.0.0.1:9347")
FILL = {"score": "rgb(0, 0, 0)", "added": "rgb(0, 87, 184)", "replaced": "rgb(194, 87, 0)"}
FAILS: list[str] = []
D5, E5 = 74, 76


def check(cond, label, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  {detail}"))
    if not cond:
        FAILS.append(label)


def note(step: str, finger: str | None, grace=False, dur=1, kind="quarter") -> str:
    fingering = f"<notations><technical><fingering>{finger}</fingering></technical></notations>" if finger else ""
    mark = '<grace slash="yes"/>' if grace else ""
    return (f'<note>{mark}<pitch><step>{step}</step><octave>5</octave></pitch>'
            f'{"" if grace else f"<duration>{dur}</duration>"}<voice>1</voice><type>{"eighth" if grace else kind}</type>'
            f"{fingering}</note>")


def score() -> str:
    attrs = ("<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
             "<clef><sign>G</sign><line>2</line></clef></attributes>")
    rest = "<note><rest/><duration>3</duration><voice>1</voice><type>half</type><dot/></note>"
    bars = [f'<measure number="1">{attrs}{note("D", "2", True)}{note("E", "3")}{rest}</measure>',
            f'<measure number="2">{note("E", None, True)}{note("E", "4")}{rest}</measure>']
    return ('<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1"><part-list><score-part id="P1">'
            f'<part-name>Piano</part-name></score-part></part-list><part id="P1">{"".join(bars)}</part></score-partwise>')


def notes_in(text: str) -> list[str]:
    return re.findall(r"<note>.*?</note>", text, re.S)


def finger_of(n: str) -> str:
    m = re.search(r"<fingering>(\d)</fingering>", n)
    return m.group(1) if m else ""


def grace_numbers(page) -> list[dict]:
    """Every grace finger (drawn by OSMD, coloured by us), with where it sits."""
    return page.evaluate(
        """() => [...document.querySelectorAll('.miditutor-grace-finger')].map((t) => {
             const r = t.getBoundingClientRect();
             return { digit: (t.firstChild?.nodeValue ?? '').trim(), title: t.querySelector('title')?.textContent ?? '', origin: t.dataset.fingerOrigin, midi: +t.dataset.graceMidi,
                      fill: getComputedStyle(t).fill, x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2, w: r.width };
           })"""
    )


def grace_heads(page) -> list[dict]:
    """Centres of the drawn grace noteheads (VexFlow draws a grace note as a stave note among its main note's modifiers)."""
    return page.evaluate(
        """() => [...document.querySelectorAll('.vf-modifiers .vf-stavenote .vf-notehead')]
             .map((h) => { const r = h.getBoundingClientRect(); return { x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2 }; })
             .filter((r) => r.x > 0)"""
    )


def settle(page, want) -> list[dict]:
    """A grace edit reloads the score (#9102): wait until the grace numbers read as wanted, up to 15 s."""
    for _ in range(60):
        got = sorted(grace_numbers(page), key=lambda g: g["x"])
        if [g["digit"] for g in got] == want and len(grace_heads(page)) == 2:
            return got
        page.wait_for_timeout(250)
    return sorted(grace_numbers(page), key=lambda g: g["x"])


def click_grace(page, k: int) -> None:
    """Click the k-th grace notehead from the left, brought out from under the sticky toolbar first."""
    at = page.evaluate(
        """(k) => { const hs = [...document.querySelectorAll('.vf-modifiers .vf-stavenote .vf-notehead')]
             .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
             hs[k].scrollIntoView({ block: 'center', inline: 'center' });
             const r = hs[k].getBoundingClientRect(); return { x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2 }; }""", k)
    page.wait_for_timeout(400)
    page.mouse.click(at["x"], at["y"])


def main() -> int:
    path = Path(sys.argv[1]) / "grace-fingers.musicxml"
    path.write_text(score(), encoding="utf-8")
    shot = sys.argv[2] if len(sys.argv) > 2 else None

    def wait_file(pred, label):
        for _ in range(40):
            if pred(notes_in(path.read_text(encoding="utf-8"))):
                return True
            time.sleep(0.25)
        check(False, label, [finger_of(n) for n in notes_in(path.read_text(encoding="utf-8"))])
        return False

    with sync_playwright() as p:
        page = p.chromium.connect_over_cdp(CDP).contexts[0].pages[0]
        page.on("console", lambda m: m.type == "error" and print("console:", m.text))
        page.reload()
        page.get_by_role("button", name="Score", exact=True).click()
        page.wait_for_selector("[data-testid=loop-bars]", timeout=30000)
        sel = page.locator("select").first
        sel.select_option(sel.evaluate("s => [...s.options].find((o) => /grace.fingers/i.test(o.text + o.value)).value"))

        # The score's grace finger is drawn, once, over its own note, in every layout and after a re-layout.
        for layout in ("Scroll", "Pages", "Strip", "Scroll"):
            page.get_by_test_id(f"layout-{layout.lower()}").click()
            page.wait_for_timeout(2500)
            got = grace_numbers(page)
            check(len(got) == 1 and got[0]["digit"] == "2" and got[0]["midi"] == D5 and got[0]["fill"] == FILL["score"],
                  f"{layout}: the grace D5's 2 is drawn once, black", got)
            heads = grace_heads(page)
            if got and heads:
                near = min(heads, key=lambda h: abs(h["x"] - got[0]["x"]))
                # OSMD draws it just left of the little head (a VexFlow modifier); we only colour it.
                check(0 < near["x"] - got[0]["x"] < 40 and abs(near["y"] - got[0]["y"]) < 15,  # Strip draws bigger
                      f"{layout}: the 2 sits beside its grace note", {"num": got[0], "head": near})
        page.set_viewport_size({"width": 900, "height": 700})
        page.wait_for_timeout(2500)
        check(len(grace_numbers(page)) == 1, "after a resize: still one grace number", grace_numbers(page))
        # Back to a desk-sized window: at 900 px the sticky toolbar grows over the first line of music.
        page.set_viewport_size({"width": 1500, "height": 1000})
        page.wait_for_timeout(2500)
        if shot:
            page.screenshot(path=shot.replace(".png", "-score.png"))

        # Keys: at bar 1 the cursor waits on the grace run, so the lit D5 key shows the grace's 2.
        keys = page.evaluate(
            """() => [...document.querySelectorAll('[data-testid=keyboard-strip] text[data-label]')]
                 .map((t) => ({ digit: t.textContent.trim(), midi: +(t.closest('[data-midi]')?.dataset.midi ?? t.dataset.label) }))"""
        )
        check(any(k["digit"] == "2" for k in keys), "the grace note's key shows its finger 2", keys)

        # A key click on the grace's key edits the grace note only.
        page.locator(f"[data-testid=keyboard-strip] [data-midi='{D5}']").first.click()
        picker = page.get_by_test_id("finger-picker")
        picker.wait_for()
        picker.get_by_role("button", name="1", exact=True).click()
        wait_file(lambda ns: finger_of(ns[0]) == "1" and finger_of(ns[1]) == "3", "key: grace D5 now 1, E5 keeps 3")
        got = settle(page, ["1"])
        check(len(got) == 1 and got[0]["digit"] == "1" and got[0]["origin"] == "replaced" and got[0]["fill"] == FILL["replaced"],
              "the grace's new 1 is drawn orange (his, replacing the score's)", got)
        check(bool(got) and got[0]["title"] == "Yours; the score had 2", "hovering it says the score had 2", got)

        # A click on the bar-2 grace E5 head opens its own picker: the main E5 of the same pitch keeps its 4.
        heads = sorted(grace_heads(page), key=lambda h: h["x"])
        check(len(heads) == 2, "two grace noteheads drawn", heads)
        if len(heads) == 2:
            click_grace(page, 1)
            picker = page.get_by_test_id("finger-picker")
            picker.wait_for(timeout=5000)
            check("E5" in picker.inner_text(), "the picker is for the grace E5", picker.inner_text()[:80])
            picker.get_by_role("button", name="2", exact=True).click()
            wait_file(lambda ns: finger_of(ns[3]) == "2" and finger_of(ns[4]) == "4", "click: grace E5 now 2, main E5 keeps 4")
            got = settle(page, ["1", "2"])
            check([g["digit"] for g in got] == ["1", "2"] and got[1]["origin"] == "added",
                  "the bar-2 grace shows his added 2 in blue", got)
            # Removing it takes the number away and leaves the main note alone.
            click_grace(page, 1)
            picker = page.get_by_test_id("finger-picker")
            picker.wait_for(timeout=5000)
            picker.get_by_test_id("finger-clear").click() if picker.get_by_test_id("finger-clear").count() else \
                picker.get_by_role("button", name=re.compile("clear|remove|none", re.I)).first.click()
            wait_file(lambda ns: finger_of(ns[3]) == "" and finger_of(ns[4]) == "4", "clear: grace E5 bare, main E5 keeps 4")
            check([g["digit"] for g in settle(page, ["1"])] == ["1"], "the cleared grace number is gone", grace_numbers(page))
        # A full reload of the saved file draws the same.
        page.reload()
        page.get_by_role("button", name="Score", exact=True).click()
        page.wait_for_timeout(4000)
        sel = page.locator("select").first
        sel.select_option(sel.evaluate("s => [...s.options].find((o) => /grace.fingers/i.test(o.text + o.value)).value"))
        page.wait_for_timeout(3000)
        got = grace_numbers(page)
        check([(g["digit"], g["origin"]) for g in got] == [("1", "replaced")], "after reopening: the grace's 1, orange", got)
        if shot:
            page.screenshot(path=shot.replace(".png", "-after.png"))
    print("FAILED" if FAILS else "OK", len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
