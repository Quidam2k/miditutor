"""#8260 Review on the tablet copy, offline: the tab shows, a piece opens with its scan line,
a tap flags a bar, the flag survives a reload, and it sits in the outbox in Pinocchio's line format.

Headless only, tablet size (800x1280), every non-file request refused (no network on the trip).
Needs out/web built with review (scripts/deploy_tablet.sh --build-only).
  .venv/Scripts/python.exe scripts/e2e_tablet_review.py [--piece "<title words>"]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "out" / "web" / "index.html"
fails = 0


def check(ok: bool, what: str, detail: object = "") -> None:
    global fails
    print(f"{'PASS' if ok else 'FAIL'} {what}" + (f"  ({detail})" if detail != "" else ""))
    fails += 0 if ok else 1


def outbox(page) -> list:
    return json.loads(page.evaluate("() => localStorage.getItem('miditutor.web.reviewOutbox') || '[]'"))


def open_piece(page, piece: str | None) -> None:
    page.get_by_role("button", name="Review", exact=True).click()
    opener = page.get_by_title("Open this score to review it against the scan.")
    opener.first.wait_for(timeout=20000)
    if piece:
        page.get_by_text(piece, exact=False).first.click()
    else:
        opener.filter(has_not_text="no scan to compare").first.click()  # the list may lead with an unscanned piece
    page.wait_for_selector("[data-testid=review-scan-overlay]", timeout=30000)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--piece")
    args = ap.parse_args()
    if not (INDEX.exists() and (INDEX.parent / "crops").is_dir()):
        sys.exit("build first: bash scripts/deploy_tablet.sh --build-only")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--mute-audio", "--allow-file-access-from-files"])
        try:
            ctx = browser.new_context(viewport={"width": 800, "height": 1280}, has_touch=True)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            blocked: list[str] = []
            page.route(lambda url: not url.startswith(("file:", "data:")),
                       lambda route: (blocked.append(route.request.url), route.abort()))
            page.goto(INDEX.as_uri())
            page.evaluate("() => localStorage.removeItem('miditutor.web.reviewOutbox')")
            page.reload()

            open_piece(page, args.piece)
            title = page.locator("[data-testid=review-piece] h2, [data-testid=review-piece] h1").first.inner_text()
            src = page.evaluate("() => [...document.querySelectorAll('[data-testid=review-piece] img')].map(i => i.src.slice(0, 22))")
            check(any(s.startswith("data:image/jpeg") for s in src), "scan line shows (data: picture)", src[:2])
            check(page.locator("[data-testid=review-error]").count() == 0, "no error on open")

            box = page.locator("[data-testid=review-scan-overlay]").bounding_box()
            page.mouse.click(box["x"] + box["width"] * 0.45, box["y"] + box["height"] * 0.5)
            page.wait_for_timeout(500)
            lines = outbox(page)
            check(len(lines) == 1 and lines[0].get("kind") == "mark", "a tap flags a bar into the outbox", lines)
            if lines:
                e = lines[0]
                check(all(k in e for k in ("slug", "id", "ts", "origin")) and isinstance(e["ts"], (int, float)),
                      "outbox line has Pinocchio's fields", sorted(e))
            n_marks = page.locator("[data-testid^=review-mark-]").filter(
                has=page.get_by_role("button", name="Withdraw", exact=True)).count()

            page.reload()
            open_piece(page, title)
            again = page.locator("[data-testid^=review-mark-]").filter(
                has=page.get_by_role("button", name="Withdraw", exact=True)).count()
            check(again == n_marks and again >= 1, "the flag is still there after a reload", f"{n_marks} -> {again}")
            check(len(outbox(page)) == 1, "reload does not double the outbox")
            check("Waiting" in page.locator("[data-testid=review-piece]").inner_text() or
                  "home" in page.locator("[data-testid=review-piece]").inner_text(),
                  "open flag says it is checked at home")

            # Tidy: take the flag back, so the test leaves nothing that looks like his.
            page.get_by_role("button", name="Withdraw", exact=True).first.click()
            page.wait_for_timeout(300)
            check(page.locator("[data-testid^=review-mark-]").filter(
                has=page.get_by_role("button", name="Withdraw", exact=True)).count() == 0, "withdraw takes it back")
            check(not errors, "no page errors", errors[:3])
            check(not blocked, "nothing tried the network", blocked[:3])
        finally:
            browser.close()
    print("ALL PASS" if not fails else f"{fails} FAILED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
