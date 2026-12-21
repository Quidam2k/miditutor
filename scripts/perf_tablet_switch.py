"""Measure tablet tab and piece switching under Chromium CPU throttling (#8334).

feedback_ms = tap to the first frame that shows something (a busy tab, the "Opening..." sign, or the
new screen itself); done_ms = tap to the new screen ready. PASS = every feedback within
--max-feedback-ms and every switch finished.

Run from the repo root:
<python with playwright> scripts/perf_tablet_switch.py --json switch.json
"""

import argparse
import importlib.util
import json
from pathlib import Path
from time import perf_counter

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "perf_tablet_web", Path(__file__).with_name("perf_tablet_web.py")
)
web = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(web)
INIT, open_piece = web.INIT, web.open_piece

FIRST_PIECE = "file:sorcerers-apprentice.musicxml"
DEFAULT_PIECES = ["file:alegria-from-alegria.musicxml", FIRST_PIECE]

MEASURE = r"""
async ([kind, value]) => {
    // getClientRects, not offsetParent: that is null for position: fixed (the "Opening..." sign).
    const visible = selector => (document.querySelector(selector)?.getClientRects().length ?? 0) > 0;
    const panel = '[data-testid="score-panel"]';
    const opening = '[data-testid="score-opening"]';

    async function measureTap(selectorOrButtonText, doneExpr, feedbackExpr) {
        const target = kind === 'tab'
            ? [...document.querySelectorAll('header nav button')].find(
                b => b.textContent.trim() === selectorOrButtonText)
            : document.querySelector(selectorOrButtonText);
        if (!target) throw new Error(`Missing control: ${selectorOrButtonText}`);

        let feedback_ms = null;
        const t0 = performance.now();
        if (kind === 'tab') {
            target.click();
        } else {
            Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')
                .set.call(target, value);
            target.dispatchEvent(new Event('change', {bubbles: true}));
        }

        return new Promise(resolve => {
            let frame;
            const finish = done_ms => {
                clearTimeout(timer);
                cancelAnimationFrame(frame);
                resolve({kind: `${kind}:${value}`, feedback_ms, done_ms});
            };
            const timer = setTimeout(() => finish(null),
                Math.max(0, 120000 - (performance.now() - t0)));
            function poll() {
                const elapsed = performance.now() - t0;
                if (elapsed >= 120000) return finish(null);
                const done = doneExpr(t0);
                if (feedback_ms === null && (done || feedbackExpr(target)))
                    feedback_ms = elapsed;
                if (done) return finish(elapsed);
                frame = requestAnimationFrame(poll);
            }
            frame = requestAnimationFrame(poll);
        });
    }

    if (kind === 'tab') {
        return measureTap(value,
            () => value === 'Practice'
                ? document.querySelector(panel)?.offsetParent == null
                : visible(panel) && window.__perf.screens.at(-1)?.status === 'ready',
            button => button.getAttribute('aria-busy') === 'true');
    }
    return measureTap('[data-testid="piece-select"]',
        // Ready AFTER a loading report: the old piece's last "ready" can land just after the tap.
        t0 => {
            const after = window.__perf.screens.filter(s => s.t > t0);
            const loading = after.findIndex(s => s.status === 'loading');
            return !visible(opening) && loading >= 0 && after.slice(loading).some(
                s => s.status === 'ready' && s.remaining?.length > 0);
        },
        () => visible(opening));
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=Path("out/web/index.html"))
    parser.add_argument("--throttle", type=float, default=6)
    parser.add_argument("--first-piece", default=FIRST_PIECE)
    parser.add_argument("--pieces", action="append")
    parser.add_argument("--tab-rounds", type=int, default=2)
    parser.add_argument("--viewport", default="1280x752")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--max-feedback-ms", type=float, default=150)
    parser.add_argument("--open-throttle", type=float, help="CPU rate for the first open only (20x opens past the 30 s wait)")
    args = parser.parse_args()
    width, height = map(int, args.viewport.lower().split("x"))
    taps = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=["--mute-audio"])
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            page.add_init_script(INIT)
            page.route("**/beacon", lambda route: route.abort())
            cdp = page.context.new_cdp_session(page)
            cdp.send("Emulation.setCPUThrottlingRate", {"rate": args.open_throttle or args.throttle})
            try:
                page.goto((ROOT / args.index).resolve().as_uri())
                start = perf_counter()
                open_piece(page, args.first_piece)
                first_open_ms = round((perf_counter() - start) * 1000, 1)
            except PlaywrightTimeoutError as exc:
                print(f"FAIL first open timed out: {exc}")
                return 2

            cdp.send("Emulation.setCPUThrottlingRate", {"rate": args.throttle})
            page.wait_for_timeout(2000)
            for _ in range(args.tab_rounds):
                for label in ("Practice", "Score"):
                    taps.append(page.evaluate(MEASURE, ["tab", label]))
                    page.wait_for_timeout(1500)
            for piece in args.pieces or DEFAULT_PIECES:
                taps.append(page.evaluate(MEASURE, ["piece", piece]))
                page.wait_for_timeout(2000)

            longtasks = page.evaluate("""() => window.__perf.longtasks
                .map(task => task.ms ?? task)
                .filter(ms => ms >= 200).map(Math.round)""")
        finally:
            browser.close()

    passed = all(
        tap["feedback_ms"] is not None
        and tap["feedback_ms"] <= args.max_feedback_ms
        and tap["done_ms"] is not None
        for tap in taps
    )
    results = {
        "throttle": args.throttle, "first_open_ms": first_open_ms,
        "taps": taps, "longtasks": longtasks, "pass": passed,
    }
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    def fmt(ms):
        return "-" if ms is None else f"{ms:.1f}"

    print(f"{'kind':<46} {'feedback_ms':>12} {'done_ms':>10}")
    for tap in taps:
        print(f"{tap['kind']:<46} {fmt(tap['feedback_ms']):>12} {fmt(tap['done_ms']):>10}")
    print("PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
