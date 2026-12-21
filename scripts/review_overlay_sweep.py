"""Headless sweep of the Review tab's score-over-scan overlay (#8341).

Opens every scanned piece in the built web copy, steps through every scan
line, and reports each bar the overlay self-check flags.

Run:
  MIDITUTOR_HEADLESS_SHELL=<chrome-headless-shell.exe> .venv/Scripts/python.exe scripts/review_overlay_sweep.py [--piece "Let Me Fall"] [--json out.json] [--shots screengrab/sweep]

Always exits 0 (it is a report), except 1 when no piece could be opened.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "out" / "web" / "index.html"
SHELL = os.environ.get("MIDITUTOR_HEADLESS_SHELL") or None
OPENER_TITLE = "Open this score to review it against the scan."
OVERLAY = "[data-testid=review-scan-overlay]"
LAYER = "[data-testid=review-digital-layer]"
UNALIGNED = "[data-testid=review-unaligned]"
DOUBT = "[data-testid=review-overlay-doubt]"
PIECE = "[data-testid=review-piece]"
MAX_LINES = 80


def slug(text):
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower() or "piece"


def text_of(page, selector):
    loc = page.locator(selector)
    if loc.count() == 0:
        return ""
    return loc.first.inner_text().strip()


def open_review(page):
    page.goto(INDEX.as_uri())
    page.get_by_role("button", name="Review", exact=True).click()


def sweep_lines(page, title, shots):
    lines, flagged, unaligned = 0, [], []
    next_btn = page.get_by_role("button", name="Next", exact=True)
    while lines < MAX_LINES:
        lines += 1
        try:
            page.locator(f"{LAYER} image, {UNALIGNED}").first.wait_for(timeout=8000)
        except PWTimeout:
            print(f"    line {lines}: no overlay")
        page.wait_for_timeout(300)
        layer = page.locator(LAYER)
        attr = layer.first.get_attribute("data-overlay-check") if layer.count() else None
        bars = [b.strip() for b in (attr or "").split(",") if b.strip()]
        doubt = text_of(page, DOUBT)
        un_text = text_of(page, UNALIGNED)
        if un_text:
            unaligned.append({"line": lines, "text": un_text})
        if bars:
            flagged.append({"line": lines, "bars": bars, "text": doubt})
            if shots:
                shots.mkdir(parents=True, exist_ok=True)
                page.locator(PIECE).first.screenshot(
                    path=str(shots / f"{slug(title)}-L{lines}.png"))
        # "Line N of M": past the last line, Next means Submit, so stop on M.
        at = re.search(r"Line (\d+) of (\d+)", page.locator(PIECE).first.inner_text())
        if not at or int(at.group(1)) >= int(at.group(2)):
            break
        if next_btn.count() == 0 or not next_btn.first.is_enabled():
            break
        next_btn.first.click()
        # The old line's layer goes once the new line's range is asked for; wait for its counter.
        page.get_by_text(f"Line {lines + 1} of", exact=False).first.wait_for(timeout=8000)
    return lines, flagged, unaligned


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int, default=0, help="max pieces to sweep")
    ap.add_argument("--piece", default="", help="substring filter on opener text")
    ap.add_argument("--json", default="", help="write results to this path")
    ap.add_argument("--shots", default="", help="dir for screenshots of flagged lines")
    args = ap.parse_args()

    if not INDEX.exists():
        sys.exit("build first: npm run build:web (MIDITUTOR_PIECES_DIR=out/web-pieces)")
    shots = Path(args.shots) if args.shots else None
    results = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, executable_path=SHELL,
            args=["--mute-audio", "--allow-file-access-from-files"])
        page = browser.new_page(viewport={"width": 1280, "height": 1400})
        page.route(
            "**/*",
            lambda route: route.continue_()
            if route.request.url.startswith(("file:", "data:"))
            else route.abort())
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        open_review(page)
        openers = page.get_by_title(OPENER_TITLE)
        openers.first.wait_for(timeout=20000)
        total = openers.count()
        indices = list(range(total))
        if args.piece:
            needle = args.piece.lower()
            indices = [i for i in indices
                       if needle in openers.nth(i).inner_text().lower()]
        if args.limit > 0:
            indices = indices[:args.limit]

        for i in indices:
            errors.clear()
            open_review(page)
            openers = page.get_by_title(OPENER_TITLE)
            openers.first.wait_for(timeout=20000)
            label = openers.nth(i).inner_text().strip()
            openers.nth(i).click()
            try:
                page.wait_for_selector(OVERLAY, timeout=30000)
            except PWTimeout:
                print(f"{label} [{i}]: no scan view")
                continue
            title = text_of(page, f"{PIECE} h2, {PIECE} h1") or label
            lines, flagged, unaligned = sweep_lines(page, title, shots)
            all_bars = [b for f in flagged for b in f["bars"]]
            print(f"{title} [{i}]: lines {lines}, flagged bars {all_bars}, "
                  f"unaligned lines {len(unaligned)}")
            for f in flagged:
                print(f"    line {f['line']}:")
                for row in f["text"].splitlines():
                    print(f"      {row}")
            for e in errors:
                print(f"    page error: {e}")
            results.append({"title": title, "index": i, "lines": lines,
                            "flagged": flagged, "unaligned": unaligned,
                            "errors": list(errors)})
        browser.close()

    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2), encoding="utf-8")

    with_flags = [r for r in results if r["flagged"]]
    bar_total = sum(len(f["bars"]) for r in results for f in r["flagged"])
    print(f"swept {len(results)} pieces, {len(with_flags)} with flags, "
          f"{bar_total} flagged bars")
    return 0 if results else 1


if __name__ == "__main__":
    sys.exit(main())
