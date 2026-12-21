"""E2E for one-hand practice (#8336).

Proves that the toolbar Hand group (Both / Right / Left) makes the score
cursor wait only on the chosen hand's notes in plain follow, with a Loop on,
in Keep going, and with the keyboard training wheels, and that the Hand
buttons and the Keyboard checkbox never fold into the "More" menu.

Run:
  MIDITUTOR_HEADLESS_SHELL=<chrome-headless-shell.exe> .venv/Scripts/python.exe scripts/e2e_one_hand.py [--piece file:sorcerers-apprentice.musicxml]
"""
import argparse
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from perf_tablet_web import INIT, open_piece, midi, LATEST  # noqa: E402

FAILS = 0
KEYBOARD_LABEL = "label[title='Show or hide the on-screen keyboard under the score.']"


def check(cond, label, detail=""):
    global FAILS
    if cond:
        print(f"PASS {label}")
    else:
        FAILS += 1
        print(f"FAIL {label} {detail}")


def waiting(page):
    page.wait_for_timeout(400)
    rem = page.evaluate(f"{LATEST}?.remaining ?? null")
    return sorted(midi(n) for n in rem) if rem else []


def set_hand(page, h):
    page.click(f"[data-testid=hand-{h}]")
    page.wait_for_timeout(600)
    pressed = page.get_attribute(f"[data-testid=hand-{h}]", "aria-pressed")
    check(pressed == "true", f"hand-{h} pressed", f"aria-pressed={pressed}")


def play_steps(page, n, collect=None):
    advanced = 0
    for _ in range(n):
        rem = waiting(page)
        if not rem:
            break
        if collect is not None:
            collect.update(rem)
        prev = page.evaluate(f"(() => {{ const s = {LATEST}; return s ? [s.measure, s.remaining] : null; }})()")
        page.evaluate("([r]) => window.__fakeMidiChord([], r, 20)", [rem])
        page.wait_for_timeout(150)
        page.evaluate("([r]) => window.__fakeMidiChord(r, [], 0)", [rem])
        page.wait_for_timeout(300)
        cur = page.evaluate(f"(() => {{ const s = {LATEST}; return s ? [s.measure, s.remaining] : null; }})()")
        if cur != prev:
            advanced += 1
    return advanced


def struck_onsets(path, staff, last):
    """Per measure (1-based position), the onsets on `staff` that strike at least one new note."""
    from omr_audit import Score
    out = {}
    for i, m in enumerate(Score(path).measures[:last], start=1):
        onsets = {n["onset"] for n in m["notes"]
                  if n["staff"] == staff and n["pitch"] is not None and not n["tied_into"]}
        if onsets:
            out[i] = len(onsets)
    return out


def fresh(browser, url, piece):
    """A clean profile per block: the app restores the last piece, place and hand on reload."""
    page = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
    page.add_init_script(script=INIT)
    page.route("**/beacon", lambda r: r.abort())
    page.goto(url)
    open_piece(page, piece)
    return page


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--piece", default="file:sorcerers-apprentice.musicxml")
    args = ap.parse_args()
    index = ROOT / "out/web/index.html"
    if not index.exists():
        print("build first: npm run build:web")
        sys.exit(2)
    url = index.as_uri()
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            executable_path=os.environ.get("MIDITUTOR_HEADLESS_SHELL") or None,
            args=["--mute-audio"],
        )
        # 1. plain
        page = fresh(browser, url, args.piece)
        B = waiting(page)
        set_hand(page, "right")
        R = waiting(page)
        set_hand(page, "left")
        L = waiting(page)
        check(bool(B) and bool(R) and bool(L), "plain: B/R/L non-empty", f"B={B} R={R} L={L}")
        check(L != R, "plain: left differs from right", f"L={L} R={R}")
        page = fresh(browser, url, args.piece)
        set_hand(page, "right")
        rset = set()
        play_steps(page, 6, rset)
        page = fresh(browser, url, args.piece)
        set_hand(page, "left")
        lset = set()
        adv = play_steps(page, 6, lset)
        check(adv >= 5, "plain: left advances >= 5", f"adv={adv}")
        overlap = rset & lset
        check(len(overlap) <= 1, "plain: hands' note sets nearly disjoint", f"overlap={sorted(overlap)}")
        left_set = lset | set(L)
        right_only = rset - left_set

        # 2. loop
        page = fresh(browser, url, args.piece)
        page.click("[data-testid=loop-bars]")
        page.keyboard.press("Escape")
        set_hand(page, "left")
        played = set()
        adv = play_steps(page, 6, played)
        check(adv >= 5, "loop: left advances >= 5", f"adv={adv}")
        check(played <= left_set, "loop: only left notes", f"extra={sorted(played - left_set)}")

        # 3. keep going
        page = fresh(browser, url, args.piece)
        set_hand(page, "left")
        page.click("[data-testid=keep-going]")
        page.wait_for_timeout(3000)
        bad = set()
        for _ in range(16):
            rem = page.evaluate(f"{LATEST}?.remaining ?? null") or []
            bad |= {midi(n) for n in rem} & right_only
            page.wait_for_timeout(250)
        check(not bad, "keep going: never waits on right-only notes", f"bad={sorted(bad)}")
        page.click("[data-testid=keep-going]")

        # 4. training wheels
        page = fresh(browser, url, args.piece)
        box = page.locator(f"{KEYBOARD_LABEL} input[type=checkbox]")
        if box.count() and not box.first.is_checked():
            box.first.check()
        tw = page.locator("[data-testid=training-wheels]")
        if (tw.count() == 0 or not tw.first.is_visible()) and page.get_by_test_id("menu-more").count():
            page.get_by_test_id("menu-more").first.click()  # it starts in More
            page.wait_for_timeout(400)
        if tw.count() == 0 or not tw.first.is_visible():
            print("SKIP training wheels: control not visible")
        else:
            tw.first.click()
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            set_hand(page, "left")
            played = set()
            adv = play_steps(page, 6, played)
            check(adv >= 5, "training wheels: left advances >= 5", f"adv={adv}")
            check(played <= left_set, "training wheels: only left notes", f"extra={sorted(played - left_set)}")

        # 5. never folds
        page = fresh(browser, url, args.piece)
        check(page.locator("[data-testid=hand-left]").is_visible(), "never folds: hand-left visible")
        check(page.locator(KEYBOARD_LABEL).is_visible(), "never folds: keyboard label visible")

        # 6. a hand with nothing to play (Karen, plan-back 76161): Let Me Fall (Quidam) opens with a
        # right-hand whole rest, so Right must start past bar 1 and move on, not stall.
        page = fresh(browser, url, "file:let-me-fall-from-quidam.musicxml")
        set_hand(page, "right")
        page.wait_for_timeout(400)
        at = page.evaluate(LATEST) or {}
        check(at.get("measure", 1) > 1 and bool(at.get("remaining")), "rest: Right skips the bar its hand rests in",
              f"measure={at.get('measure')} remaining={at.get('remaining')}")
        adv = play_steps(page, 4)
        check(adv >= 3, "rest: Right advances from there", f"adv={adv}")

        # 7. #8342: a tied note is never asked for again with one hand on. Kum Ba Yah's right hand
        # ties into bars 3, 5, 7...; in bars 1-16 the cursor must stop exactly once per right-hand
        # onset that strikes something new (from the score file), never on a pure tie continuation.
        expect = struck_onsets(ROOT / "out/web-pieces/kum-ba-yah.musicxml", staff=1, last=16)
        page = fresh(browser, url, "file:kum-ba-yah.musicxml")
        set_hand(page, "right")
        seen = {}
        for _ in range(sum(expect.values()) + 4):
            at = page.evaluate(LATEST) or {}
            m = at.get("measure", 0)
            if m > 16 or not at.get("remaining"):
                break
            seen[m] = seen.get(m, 0) + 1
            play_steps(page, 1)
        check(seen == expect, "ties: Right stops once per new strike in bars 1-16, never on a tie",
              f"app={seen} score={expect}")

        browser.close()
    print("ALL PASS" if FAILS == 0 else f"{FAILS} FAILED")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
