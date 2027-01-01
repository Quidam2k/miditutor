"""#9068 end-to-end check: finger numbers in three colours on the Score tab, on a hidden Electron app.

Writes its own test score "finger-colours" into the scratch Pieces folder: in every chord the digit says
where it came from (1 = the score's, 2 = added, 3 = replaced), on both staves and in two orders, so a
number coloured from the wrong note shows up. Start the hidden, muted test copy first (memory
hidden-test-copy-must-be-muted), then
    MIDITUTOR_CDP=http://127.0.0.1:9347 python scripts/e2e_finger_colours.py <scratch>/pieces [shot.png]
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

CDP = os.environ.get("MIDITUTOR_CDP", "http://127.0.0.1:9347")
ORIGIN = {"1": "score", "2": "added", "3": "replaced"}
FILL = {"score": "rgb(0, 0, 0)", "added": "rgb(0, 87, 184)", "replaced": "rgb(194, 87, 0)"}
WAS = {"1": "", "2": "-", "3": "4"}
FAILS: list[str] = []


def check(cond, label, detail=""):
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  {detail}"))
    if not cond:
        FAILS.append(label)


def chord(staff: int, octave: int, digits: str) -> str:
    out = []
    for i, (step, digit) in enumerate(zip("CEG", digits)):
        was = f'<play><other-play type="miditutor">was {WAS[digit]}</other-play></play>' if WAS[digit] else ""
        out.append(
            f'<note>{"<chord/>" if i else ""}<pitch><step>{step}</step><octave>{octave}</octave></pitch>'
            f'<duration>2</duration><voice>{staff}</voice><type>half</type><staff>{staff}</staff>'
            f"<notations><technical><fingering>{digit}</fingering></technical></notations>{was}</note>"
        )
    return "".join(out)


def score() -> str:
    bars = []
    for n, (first, second) in enumerate((("123", "312"), ("231", "132")), start=1):
        attrs = (
            "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>"
            '<clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>'
            if n == 1 else ""
        )
        bars.append(
            f'<measure number="{n}">{attrs}{chord(1, 4, first)}{chord(1, 5, second)}'
            f"<backup><duration>4</duration></backup>{chord(2, 2, second)}{chord(2, 3, first)}</measure>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1"><part-list><score-part id="P1">'
        f'<part-name>Piano</part-name></score-part></part-list><part id="P1">{"".join(bars)}</part></score-partwise>'
    )


def labels(page) -> list[dict]:
    return page.evaluate(
        """() => [...document.querySelectorAll('[data-finger-origin]')].map((n) => {
             const t = n.matches('text') ? n : n.querySelector('text');
             return { digit: t.textContent.trim(), origin: n.dataset.fingerOrigin, fill: getComputedStyle(t).fill };
           })"""
    )


def check_labels(page, when: str):
    got = labels(page)
    check(len(got) == 24, f"{when}: 24 numbers drawn", len(got))
    wrong = [g for g in got if g["origin"] != ORIGIN.get(g["digit"]) or g["fill"] != FILL[g["origin"]]]
    check(not wrong, f"{when}: each number is its own note's colour", wrong[:6])


def main() -> int:
    path = Path(sys.argv[1]) / "finger-colours.musicxml"
    path.write_text(score(), encoding="utf-8")
    shot = sys.argv[2] if len(sys.argv) > 2 else None
    with sync_playwright() as p:
        page = p.chromium.connect_over_cdp(CDP).contexts[0].pages[0]
        page.on("console", lambda m: m.type == "error" and print("console:", m.text))
        page.reload()
        page.get_by_role("button", name="Score", exact=True).click()
        page.wait_for_selector("[data-testid=loop-bars]", timeout=30000)
        sel = page.locator("select").first
        sel.select_option(sel.evaluate("s => [...s.options].find((o) => /finger.colours/i.test(o.text + o.value)).value"))
        for layout in ("Scroll", "Pages"):
            page.get_by_test_id(f"layout-{layout.lower()}").click()
            page.wait_for_selector("[data-finger-origin]", timeout=30000)
            page.wait_for_timeout(2500)
            check_labels(page, layout)
            check(page.get_by_test_id("finger-key").is_visible(), f"{layout}: the colour key shows")
            if shot:
                page.screenshot(path=shot.replace(".png", f"-{layout.lower()}.png"))

        # The keys under the cursor (C, E, G): his own numbers carry a badge in the same colours.
        keys = page.evaluate(
            """() => [...document.querySelectorAll('[data-testid=keyboard-strip] text[data-label]')].map((t) => ({
                 digit: t.textContent.trim(), hand: t.dataset.hand, fill: getComputedStyle(t).fill,
                 badge: t.previousElementSibling?.dataset.origin ?? 'score',
                 shape: t.previousElementSibling?.dataset.shape ?? '' }))"""
        )
        check(len(keys) >= 6, "keys under the cursor are numbered", keys)
        check(all(k["badge"] == ORIGIN[k["digit"]] for k in keys), "each key number is its own note's colour", keys)
        check(all(k["fill"] == FILL[k["badge"]] for k in keys), "#9147 every key number is drawn in the sheet's colour", keys)
        check(all(k["shape"] == ("square" if k["hand"] == "L" else "round") for k in keys),
              "#9147 badge shape tells the hands apart (round R, square L)", keys)
        if shot:
            page.screenshot(path=shot.replace(".png", "-keys.png"))

        # His own edit repaints in place: the score's 1 on a C4 becomes 5 (orange), then 1 again (black).
        page.get_by_test_id("layout-scroll").click()
        page.wait_for_timeout(2500)
        for digit, want in (("5", "replaced"), ("1", "score")):
            page.locator("[data-testid=keyboard-strip] [data-midi='60']").first.click()
            picker = page.get_by_test_id("finger-picker")
            picker.wait_for()
            picker.get_by_role("button", name=digit, exact=True).click()
            for _ in range(40):
                time.sleep(0.25)
                if ("was 1</other-play>" in path.read_text(encoding="utf-8")) == (want == "replaced"):
                    break
            page.wait_for_timeout(500)
            saved = "was 1</other-play>" in path.read_text(encoding="utf-8")
            check(saved == (want == "replaced"), f"finger {digit}: the file records the score's own", saved)
            mine = [g for g in labels(page) if g["digit"] == digit and g["origin"] == want]
            check(bool(mine) and all(g["fill"] == FILL[want] for g in mine), f"finger {digit} is drawn {want}", labels(page)[:6])

        # #9146: see the score's own finger, put it back, clear it completely (a grey ghost stays).
        def pick_c4():
            page.locator("[data-testid=keyboard-strip] [data-midi='60']").first.click()
            picker = page.get_by_test_id("finger-picker")
            picker.wait_for()
            return picker

        def wait_file(pred, label):
            for _ in range(40):
                if pred(path.read_text(encoding="utf-8")):
                    return True
                time.sleep(0.25)
            check(False, label, "file never matched")
            return False

        def ghosts():
            return page.evaluate("() => [...document.querySelectorAll('[data-testid=ghost-finger]')].map((t) => t.textContent.trim())")

        picker = pick_c4()
        check(picker.get_by_test_id("finger-put-back").count() == 0, "a note with the score's own finger offers no put-back")
        picker.get_by_role("button", name="5", exact=True).click()
        wait_file(lambda t: "was 1</other-play>" in t, "finger 5 saved")
        page.wait_for_timeout(700)
        titles = page.evaluate("() => [...document.querySelectorAll('[data-finger-origin=replaced] > title')].map((t) => t.textContent)")
        check("Yours; the score had 1" in titles, "hovering his orange number says the score's", titles)
        picker = pick_c4()
        put_back = picker.get_by_test_id("finger-put-back")
        check(put_back.count() == 1 and "score's 1" in put_back.inner_text(), "picker offers Clear override (score's 1)",
              put_back.inner_text() if put_back.count() else "none")
        picker.get_by_test_id("finger-clear").click()
        wait_file(lambda t: "was 1</other-play>" in t and "<fingering>5</fingering>" not in t, "Clear completely saved, record kept")
        page.wait_for_timeout(900)
        check("1" in ghosts(), "a cleared score finger shows as a grey ghost", ghosts())
        check("grey" in page.get_by_test_id("finger-key").inner_text(), "the key explains the grey ghost")
        if shot:
            page.screenshot(path=shot.replace(".png", "-ghost.png"))
        picker = pick_c4()
        picker.get_by_test_id("finger-put-back").click()
        wait_file(lambda t: "was 1</other-play>" not in t, "Clear override drops the record")
        page.wait_for_timeout(900)
        check("1" not in ghosts(), "put back: no ghost", ghosts())
        check(any(g["digit"] == "1" and g["fill"] == FILL["score"] for g in labels(page)), "put back: the 1 is black again")
        # Clear it, then type the score's own number: it says so and draws it black.
        pick_c4().get_by_test_id("finger-clear").click()
        wait_file(lambda t: "was 1</other-play>" in t, "cleared again")
        page.wait_for_timeout(700)
        pick_c4().get_by_role("button", name="1", exact=True).click()
        page.wait_for_timeout(700)
        msg = page.get_by_test_id("finger-msg").inner_text() if page.get_by_test_id("finger-msg").count() else ""
        check("same as the score's" in msg, "setting the score's own number says so", msg)
        wait_file(lambda t: "was 1</other-play>" not in t, "the score's number again: no record")

        # Strip shows the colour key too.
        page.get_by_test_id("layout-strip").click()
        page.wait_for_timeout(2500)
        check(page.get_by_test_id("finger-key").is_visible(), "Strip: the colour key shows")
        if shot:
            page.screenshot(path=shot.replace(".png", "-strip.png"))
        page.get_by_test_id("layout-scroll").click()
        page.wait_for_timeout(1500)

        if shot and page.get_by_test_id("print-binder").count():
            page.get_by_test_id("print-binder").click()
            page.wait_for_timeout(8000)
            html = page.evaluate("() => document.querySelector('iframe')?.srcdoc ?? ''")
            for name, fill in FILL.items():
                check(f"fill: {fill}" in html, f"binder print draws {name} fingers in their colour")
            page.screenshot(path=shot.replace(".png", "-binder.png"))
    print("FAILED" if FAILS else "OK", len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
