"""E2E: how long the tutor stays in a piece's first bar when it, not he, sets the pace (#8380).

A pickup padded to a full bar leaves silent beats before bar 2 in Keep going and Play it for me. This
opens a piece in the built web copy, runs both, and prints the beats from bar 1 to bar 2 and every
number drawn on the score (bar numbers and fingering). Headless and muted; Play it for me makes no sound in the web copy.

    .venv/Scripts/python.exe scripts/e2e_pickup_gap.py SLUG [--score FILE.musicxml] [--expect BEATS]
--score uses that file's music for the piece instead of the built one. With --expect: exit 0 = PASS.
"""
import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from perf_tablet_web import INIT, LATEST  # noqa: E402

FIRST = "(m) => window.__perf.screens.find((s) => s.t > window.__from && s.measure === m)?.t ?? null"


def site(slug, score, into):
    """The built page, with only this piece, its music taken from `score` when given."""
    shutil.copy(ROOT / "out/web/index.html", into / "index.html")
    data = json.loads((ROOT / "out/web/pieces.js").read_text(encoding="utf8").split("=", 1)[1].rstrip().rstrip(";"))
    piece = next(p for p in data["pieces"] if p["file"] == f"{slug}.musicxml")
    if score:
        piece["musicxml"] = Path(score).read_text(encoding="utf-8-sig")
    data.update(pieces=[piece], review={}, beacon=None)
    (into / "pieces.js").write_text(f"window.__TUTOR_WEB__ = {json.dumps(data)};\n", encoding="utf8")
    return (into / "index.html").as_uri()


def measure(page, url, slug):
    page.goto(url)
    page.wait_for_timeout(800)
    page.get_by_role("button", name="Score", exact=True).click()
    page.locator("[data-testid=piece-select]").select_option(value=f"file:{slug}.musicxml")
    page.wait_for_function(f"() => {LATEST}?.status === 'ready'", timeout=60000)
    page.wait_for_timeout(1500)
    out = {"numbers": page.evaluate(
        "() => [...document.querySelectorAll('[data-testid=score-panel] svg text')].map((t) => t.textContent)"
        ".filter((t) => /^\\d+$/.test(t)).join(' ')")}

    def reach_bar_2(button):
        page.evaluate("window.__from = performance.now()")
        page.click(f"[data-testid={button}]")
        page.wait_for_function(f"({FIRST})(2) !== null", timeout=30000)
        t2 = page.evaluate(FIRST, 2)
        page.click(f"[data-testid={button}]")
        return t2

    # Play it for me: from its start to bar 2 is the pickup itself.
    page.evaluate("() => { const o = window.tutorBridge.event; window.__watch = null;"
                        " window.tutorBridge.event = (e) => { if (e?.kind === 'watch' && e.on) window.__watch = [performance.now(), e.bpm]; return o && o(e); }; }")
    t2 = reach_bar_2("watch")
    start, watch_bpm = page.evaluate("window.__watch")
    out["play_for_me"] = round((t2 - start) * watch_bpm / 60000, 1)
    page.wait_for_timeout(500)
    # Keep going: from the end of the count-in to bar 2.
    page.evaluate("() => { window.__count = null; new MutationObserver(() => { const t = document.querySelector('[data-testid=keep-status]')?.textContent ?? '';"
                  " if (/^Lap/.test(t)) window.__count ??= performance.now(); }).observe(document.body, { subtree: true, childList: true, characterData: true }); }")
    t2 = reach_bar_2("keep-going")
    keep_bpm = float(re.search(r"\d+", page.locator("input[title^='The tempo Keep going uses']").input_value()).group())
    out["keep_going"] = round((t2 - page.evaluate("window.__count")) * keep_bpm / 60000, 1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--score", type=Path)
    ap.add_argument("--expect", type=float)
    args = ap.parse_args()
    into = Path(tempfile.mkdtemp())
    try:
        url = site(args.slug, args.score, into)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=["--mute-audio"])
            page = browser.new_page(viewport={"width": 1112, "height": 720})
            page.add_init_script(script=INIT)
            page.route("**/beacon", lambda r: r.abort())
            got = measure(page, url, args.slug)
            browser.close()
    finally:
        shutil.rmtree(into, ignore_errors=True)
    print(json.dumps({"slug": args.slug, **got}))
    if args.expect is not None:
        ok = all(abs(got[k] - args.expect) <= 0.35 for k in ("play_for_me", "keep_going"))
        print("PASS" if ok else f"FAIL expected {args.expect} beats")
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
