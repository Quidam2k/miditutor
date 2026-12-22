"""E2E: the Score tab says why a piece starts where it does (#8380).

The Stormy Sea with Right hand only waits halfway through bar 2 (the left hand plays the opening), and
Restart returns there. The note must say so, offer Both, and go once he plays. Also: a saved loop, a
relaunch, and that nothing on the page moves when the note goes.

    .venv/Scripts/python.exe scripts/e2e_start_note.py [--index out/web/index.html] [--shots DIR]
Headless and muted. Exit 0 = PASS.
"""
import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from perf_tablet_web import INIT, LATEST, midi  # noqa: E402

PIECE = "file:the-stormy-sea.musicxml"
OTHER = "file:sorcerers-apprentice.musicxml"
FAILS = 0


def check(ok, label, detail=""):
    global FAILS
    FAILS += not ok
    print(f"{'PASS' if ok else 'FAIL'} {label}{'' if ok else ' ' + str(detail)}")


def state(page):
    page.wait_for_timeout(500)
    return page.evaluate(f"(() => {{ const s = {LATEST}; return s ? [s.measure, s.remaining] : null; }})()")


def note(page):
    loc = page.locator("[data-testid=start-note]")
    return loc.inner_text().replace("\n", " ") if loc.count() else None


def pick(page, piece):
    page.locator("[data-testid=piece-select]").select_option(value=piece)
    page.wait_for_function(f"() => {LATEST}?.status === 'ready'")
    page.wait_for_timeout(2500)


def restart(page):
    page.get_by_role("button", name="Restart", exact=True).click()


def run(page, url, shots, tag):
    page.goto(url)
    page.wait_for_timeout(1000)
    page.get_by_role("button", name="Score", exact=True).click()
    page.wait_for_selector("[data-testid=hand-right]:not([disabled])", timeout=60000)
    pick(page, PIECE)
    check(state(page) == [1, ["E2"]], f"{tag} both: starts at bar 1", state(page))
    check(note(page) is None, f"{tag} both: no note", note(page))

    page.click("[data-testid=hand-right]")
    check(state(page) == [2, ["E4"]], f"{tag} right: waits in bar 2", state(page))
    want = "Right hand only: its first note is partway through bar 2. The left hand plays before that."
    check((note(page) or "").startswith(want), f"{tag} right: says why", note(page))
    if shots:
        page.screenshot(path=str(shots / f"start-right-{tag}.png"))
    restart(page)
    check(state(page)[0] == 2 and (note(page) or "").startswith(want), f"{tag} right: still says why after Restart", note(page))

    # Below the header: its Practiced clock appears with the first note and can wrap a narrow header.
    top = ("document.querySelector('[data-testid=score-panel]').getBoundingClientRect().top"
           " - document.querySelector('header').getBoundingClientRect().bottom")
    before = page.evaluate(top)
    page.evaluate("([n]) => window.__fakeMidiChord([], [n], 0)", [midi("E4")])
    page.wait_for_timeout(300)
    page.evaluate("([n]) => window.__fakeMidiChord([n], [], 0)", [midi("E4")])
    check(state(page)[1] == ["G4"] and note(page) is None, f"{tag} right: goes once he plays", [state(page), note(page)])
    check(page.evaluate(top) == before, f"{tag} right: the score did not move", [before, page.evaluate(top)])

    pick(page, OTHER)
    pick(page, PIECE)
    check((note(page) or "").startswith(want), f"{tag} right carried from another piece: says why", note(page))
    page.reload()
    page.wait_for_timeout(1000)
    page.get_by_role("button", name="Score", exact=True).click()
    page.wait_for_function(f"() => {LATEST}?.status === 'ready'", timeout=60000)
    page.wait_for_timeout(2500)
    check((note(page) or "").startswith(want), f"{tag} right after a relaunch: says why", note(page))
    page.click("[data-testid=start-note-fix]")
    check(state(page) == [1, ["E2"]] and note(page) is None, f"{tag} Play both hands: back to bar 1", [state(page), note(page)])
    check(page.get_attribute("[data-testid=hand-both]", "aria-pressed") == "true", f"{tag} Both is lit")

    # A loop he had on this piece, brought back by the Loop button, then by a relaunch.
    page.click("[data-testid=loop-bars]")
    for box, bar in (("loop-first", "5"), ("loop-last", "8")):
        if page.locator(f"[data-testid={box}]").count():
            page.fill(f"[data-testid={box}]", bar)
            page.keyboard.press("Enter")
            page.wait_for_timeout(400)
    want = "Looping bars 5–8, so it starts at bar 5."
    check(state(page)[0] == 5 and (note(page) or "").startswith(want), f"{tag} loop: says why", [state(page), note(page)])
    page.reload()
    page.wait_for_timeout(1000)
    page.get_by_role("button", name="Score", exact=True).click()
    page.wait_for_function(f"() => {LATEST}?.status === 'ready'", timeout=60000)
    page.wait_for_timeout(2500)
    check(state(page)[0] == 5 and (note(page) or "").startswith(want), f"{tag} loop after a relaunch: says why", [state(page), note(page)])
    if shots:
        page.screenshot(path=str(shots / f"start-loop-{tag}.png"))
    page.click("[data-testid=start-note-fix]")
    check(state(page) == [1, ["E2"]] and note(page) is None, f"{tag} Play the whole piece: bar 1", [state(page), note(page)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=Path, default=ROOT / "out/web/index.html")
    ap.add_argument("--shots", type=Path)
    ap.add_argument("--size", choices=["800", "1112"], help="one screen size only (run both at once in two processes)")
    args = ap.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--mute-audio"])
        for tag, size in (("800", {"width": 800, "height": 1112}), ("1112", {"width": 1112, "height": 720})):
            if args.size not in (None, tag):
                continue
            page = browser.new_context(viewport=size).new_page()
            page.add_init_script(script=INIT)
            page.route("**/beacon", lambda r: r.abort())
            run(page, args.index.resolve().as_uri(), args.shots, tag)
        browser.close()
    print("ALL PASS" if not FAILS else f"{FAILS} FAILED")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
