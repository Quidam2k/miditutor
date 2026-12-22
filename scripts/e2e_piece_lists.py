"""E2E: the search box on the Score picker and the Review list, and Review's four sorts (#8269).

    .venv/Scripts/python.exe scripts/e2e_piece_lists.py [--size 800|1112] [--shots DIR]
Runs the built web copy (npm run build:web) headless and muted. Exit 0 = PASS.
"""
import argparse
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from perf_tablet_web import INIT, LATEST  # noqa: E402

SIZES = {"800": {"width": 800, "height": 1112}, "1112": {"width": 1112, "height": 720}}
FAILS = 0


def check(ok, label, detail=""):
    global FAILS
    FAILS += not ok
    print(f"{'PASS' if ok else 'FAIL'} {label}{'' if ok else ' ' + str(detail)}")


def key(title):
    return re.sub(r"^\W+", "", title).casefold()


def score_search(page, tag, shots):
    page.get_by_role("button", name="Score", exact=True).click()
    page.wait_for_function(f"() => {LATEST}?.status === 'ready'", timeout=60000)
    box, found = page.locator("[data-testid=piece-search]"), page.locator("[data-testid=piece-search-list]")
    top = "document.querySelector('[data-testid=score-panel]').getBoundingClientRect().top"
    before = page.evaluate(top)
    box.fill("blues")
    check(found.locator("button").all_inner_texts() == ["The Saint Louis Blues"], f"{tag} score: blues", found.inner_text())
    check(page.evaluate(top) == before, f"{tag} score: the list moves nothing")
    box.fill("the")
    page.wait_for_timeout(200)
    if shots:
        page.screenshot(path=str(shots / f"search-score-{tag}.png"))
    n = found.locator("button").count()
    check(n > 5 and all("the" in t.lower() for t in found.locator("button").all_inner_texts()), f"{tag} score: the ({n})")
    box.fill("zzz")
    check("No piece has" in found.inner_text(), f"{tag} score: says when nothing matches", found.inner_text())
    box.press("Escape")
    check(found.count() == 0 and box.input_value() == "", f"{tag} score: Escape clears it")
    box.fill("st louis")
    box.press("Enter")
    page.wait_for_function("() => document.querySelector('[data-testid=piece-select]').value === 'file:saint-louis-blues.musicxml'", timeout=20000)
    check(found.count() == 0, f"{tag} score: Enter opens the first and closes the list")
    page.wait_for_function(f"() => {LATEST}?.status === 'ready'", timeout=60000)
    box.fill("stormy")
    found.locator("button").first.click()
    page.wait_for_function("() => document.querySelector('[data-testid=piece-select]').value === 'file:the-stormy-sea.musicxml'", timeout=20000)
    check(True, f"{tag} score: a tap opens it")
    page.wait_for_function(f"() => {LATEST}?.status === 'ready'", timeout=60000)
    loop = page.locator("[data-testid=loop-bars]")
    loop.click()
    page.wait_for_timeout(300)
    on = loop.get_attribute("class")
    box.fill("the")
    box.press("Escape")
    page.wait_for_timeout(300)
    kept = loop.get_attribute("class") == on
    page.keyboard.press("Escape")  # the box is empty now: Esc means the loop again
    page.wait_for_timeout(300)
    check(kept and loop.get_attribute("class") != on, f"{tag} score: Escape in the box leaves the loop on")


def review_list(page, tag, shots):
    page.get_by_role("button", name="Review", exact=True).click()
    page.wait_for_selector("[data-testid^=review-row-]", timeout=60000)
    rows = page.locator("[data-testid^=review-row-]")

    def titles():
        # The row opens with its trust badge, which has no space after it in the text.
        return [re.sub(r"^\W+", "", t.split("\n")[0]).strip() for t in rows.all_inner_texts()]

    total, seen = rows.count(), {}
    for mode in ("learning", "worst", "recent", "az"):
        page.click(f"[data-testid=review-sort-{mode}]")
        page.wait_for_timeout(200)
        seen[mode] = titles()
        says = page.inner_text("[data-testid=review-sort-says]")
        check(rows.count() == total and len(says) > 15, f"{tag} review: {mode} lists all {total}, says: {says}")
        if shots and mode in ("learning", "recent"):
            page.screenshot(path=str(shots / f"review-{mode}-{tag}.png"))
    check(seen["az"] == sorted(seen["az"], key=key) or [key(t)[0] for t in seen["az"]] == sorted(key(t)[0] for t in seen["az"]),
          f"{tag} review: A to Z", seen["az"][:8])
    check(seen["recent"][0] == "The Saint Louis Blues", f"{tag} review: newest first", seen["recent"][:4])
    check({"The Saint Louis Blues", "The Sorcerer's Apprentice"} <= {t.replace("’", "'") for t in seen["learning"][:3]},
          f"{tag} review: homework first", seen["learning"][:5])
    page.fill("[data-testid=review-search]", "blues")
    check(titles() == ["The Saint Louis Blues"], f"{tag} review: blues", titles())
    page.fill("[data-testid=review-search]", "zzz")
    check(rows.count() == 0 and page.locator("[data-testid=review-none]").count() == 1, f"{tag} review: says when nothing matches")
    page.fill("[data-testid=review-search]", "")
    check(rows.count() == total, f"{tag} review: cleared, all back")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", choices=list(SIZES))
    ap.add_argument("--shots", type=Path)
    args = ap.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--mute-audio"])
        for tag in [args.size] if args.size else SIZES:
            page = browser.new_context(viewport=SIZES[tag]).new_page()
            page.add_init_script(script=INIT)
            page.route("**/beacon", lambda r: r.abort())
            page.goto((ROOT / "out/web/index.html").as_uri())
            page.wait_for_timeout(1000)
            score_search(page, tag, args.shots)
            review_list(page, tag, args.shots)
        browser.close()
    print("ALL PASS" if not FAILS else f"{FAILS} FAILED")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
