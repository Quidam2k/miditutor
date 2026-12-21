"""Prove that a mounted, hidden Score stays idle and resumes at the same place (#8334).

The Score stays mounted behind Practice so coming back is instant. Hidden it must follow no notes,
stop Keep going, skip re-layouts on resize, and the beacon must count no "stuck" presses.
    <python with playwright> scripts/e2e_score_hidden.py [--index out/web/index.html]
Exit 0 = PASS.
"""

import argparse
import importlib.util
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

spec = importlib.util.spec_from_file_location(
    "perf_tablet_web", Path(__file__).with_name("perf_tablet_web.py")
)
perf = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = perf
spec.loader.exec_module(perf)

EXTRA_INIT = r"""
(() => {
    Object.defineProperty(window, '__TUTOR_WEB__', {
        configurable: true,
        set(v) {
            this.__tw = Object.assign({}, v, {beacon: 'http://beacon.test/beacon'});
        },
        get() { return this.__tw; }
    });
    window.__events = [];
    const timer = setInterval(() => {
        if (!window.tutorBridge || !window.__perf?.follow) return;
        clearInterval(timer);
        const previous = window.tutorBridge.event;
        window.tutorBridge.event = function(ev) {
            window.__events.push({t: performance.now(), kind: ev && ev.kind,
                                  on: ev && ev.on});
            return previous.apply(this, arguments);
        };
    }, 50);
})();
"""

DISPLAY = """() => {
    const el = document.querySelector('[data-testid="score-keep"]');
    return el && getComputedStyle(el).display;
}"""
SVG_WIDTH = """() => document.querySelector('[data-testid="score-panel"] svg')
    ?.getBoundingClientRect().width ?? 0"""
CHANGED = """([n, before]) => window.__perf.screens.slice(n).some(s =>
    s.measure !== before.measure ||
    JSON.stringify(s.remaining) !== JSON.stringify(before.remaining))"""


def run(page, index):
    beacon_posts, errors, results = [], [], []

    def check(name, ok, detail=""):
        results.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'} {name} {detail}".rstrip(), flush=True)

    def beacon(route):
        if route.request.method == "POST":
            beacon_posts.append(json.loads(route.request.post_data))
        route.fulfill(status=204, headers={
            "Access-Control-Allow-Origin": "null",
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
        })

    def wait(expression, timeout, arg=None):
        try:
            page.wait_for_function(expression, arg=arg, timeout=timeout)
            return True
        except PlaywrightTimeout:
            return False

    def chord(off, on):
        page.evaluate("([off, on]) => window.__fakeMidiChord(off, on, 15)", [off, on])

    def advance(prev):
        n, screen = page.evaluate(
            "() => { const a = window.__perf.screens; return [a.length, a.at(-1)]; }"
        )
        notes = [perf.midi(name) for name in screen["remaining"]]
        if not notes:
            return [], False
        chord(prev, [])  # let go first: a re-strike inside the 120 ms chord burst counts as one press
        page.wait_for_timeout(250)
        chord([], notes)
        return notes, wait(CHANGED, 5000, [n, screen])

    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("http://beacon.test/**", beacon)
    page.add_init_script(perf.INIT + "\n;\n" + EXTRA_INIT)
    page.context.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": 1})
    page.goto(index.resolve().as_uri())
    perf.open_piece(page, "file:sorcerers-apprentice.musicxml")
    page.wait_for_timeout(1000)

    prev = []
    for step in range(3):
        prev, moved = advance(prev)
        if not moved:
            check("setup", False, f"step {step + 1} did not advance")
            return 2 if prev else 1
    chord(prev, [])
    before = page.evaluate("window.__perf.screens.at(-1)")
    page.get_by_role("button", name=re.compile("Keep going")).first.click()
    page.wait_for_timeout(2500)
    svg_w_before = page.evaluate(SVG_WIDTH)
    check("visible_svg", svg_w_before > 0, f"width={svg_w_before}")

    nav = page.locator("header nav")
    t_hide = page.evaluate("performance.now()")
    post_mark = len(beacon_posts)
    nav.get_by_text("Practice", exact=True).click()
    if not wait(f"() => ({DISPLAY})() === 'none'", 5000):
        check("hidden_status", False, "score-keep did not hide")
        return 1
    t_hidden = page.evaluate("performance.now()")  # Keep going may tick until the Score is actually hidden
    check("hidden_status", wait("() => window.__TUTOR_WEB_SCREEN__?.status === 'hidden'", 1000))
    check("keep_stopped", page.evaluate("""t => window.__events.some(e =>
        e.kind === 'keep' && e.on === false && e.t >= t - 50)""", t_hide))

    notes = [perf.midi(name) for name in before["remaining"]]
    for keys in [notes] * 12 + [[36]] * 12:
        start = time.monotonic()
        chord([], keys)
        page.wait_for_timeout(50)
        chord(keys, [])
        page.wait_for_timeout(max(0, 120 - (time.monotonic() - start) * 1000))
    page.wait_for_timeout(1000)
    late = page.evaluate("""t => [window.__perf.follow.filter(e => e.t > t).length,
        window.__perf.screens.filter(s => s.t > t && s.status === 'ready').length]""", t_hidden)
    check("no_follow", late == [0, 0], f"follow_events={late[0]} ready_screens={late[1]}")

    t_resize = page.evaluate("performance.now()")
    # The tablet copy goes full screen on the first tap; a window in full screen can't be resized.
    page.evaluate("document.fullscreenElement && document.exitFullscreen()")
    page.wait_for_timeout(300)
    page.set_viewport_size({"width": 1000, "height": 700})
    page.wait_for_timeout(2000)
    tasks = page.evaluate("""t => window.__perf.longtasks.filter(
        e => e.start > t && e.ms >= 150)""", t_resize)
    check("no_relayout_hidden", not tasks and not errors, f"tasks={tasks} errors={errors}")

    deadline = time.monotonic() + 13
    while len(beacon_posts) == post_mark and time.monotonic() < deadline:
        page.wait_for_timeout(100)
    stuck = sum(e.get("kind") == "stuck" for body in beacon_posts for e in body["events"])
    posts = len(beacon_posts) - post_mark
    check("no_stuck", posts > 0 and stuck == 0, f"posts_after_hide={posts} stuck={stuck}")

    t_back = page.evaluate("performance.now()")
    nav.get_by_text("Score", exact=True).click()
    ready = wait(f"""() => ({DISPLAY})() === 'contents' &&
        window.__perf.screens.at(-1)?.status === 'ready'""", 15000)
    elapsed = page.evaluate("performance.now()") - t_back
    check("back_fast", ready and elapsed < 3000, f"{elapsed:.0f} ms")
    measure = page.evaluate("window.__perf.screens.at(-1)?.measure")
    check("same_place", ready and measure in (before["measure"], 1),
          f"before={before['measure']} after={measure}")
    width = page.evaluate(SVG_WIDTH)
    check("relaid", width > 0, f"width={width}")
    check("follows_again", ready and advance([])[1])
    return 0 if all(results) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=Path("out/web/index.html"))
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=["--mute-audio"])
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 752})
            return run(page, args.index)
        finally:
            browser.close()


if __name__ == "__main__":
    try:
        code = main()
    except (PlaywrightTimeout, TimeoutError) as exc:
        print(f"FAIL setup timeout {exc}")
        code = 2
    except Exception as exc:
        print(f"FAIL {type(exc).__name__} {exc}")
        code = 1
    print("PASS" if code == 0 else "FAIL")
    sys.exit(code)
