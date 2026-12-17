"""#8256 the tablet copy's three failures on 12/17, as one headless test of the built web copy.

1. Full screen: the app is exactly as tall as what is visible (portrait, then the on-screen
   keyboard taking 580 px), so nothing scrolls and the top dropdowns stay on screen.
2. Phantom notes: once the piano's port says it is gone, nothing it "sends" is judged (no wrong
   notes, no note count); when it comes back, its notes count again.
3. Miss sound: a wrong note opens Web Audio and plays the miss sound over Bluetooth; with the
   piano's USB link present ("Roland Digital Piano") Web Audio is never opened.
    <python with playwright> scripts/e2e_tablet_8256.py [--index out/web/index.html]
Needs a built tablet copy (npm run build:web). Exit 0 = PASS.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from perf_tablet_web import INIT, open_piece  # noqa: E402

# Count every AudioContext the page makes; the second load also has the piano's USB input.
COUNT_AC = """
window.__acCount = 0;
const RealAC = window.AudioContext;
window.AudioContext = class extends RealAC { constructor(o) { super(o); window.__acCount++; } };
"""
USB_INPUT = """
access.inputs.set("usb-1", { ...input, id: "usb-1", name: "Roland Digital Piano", onmidimessage: null,
  open() { return Promise.resolve(this); }, close() { return Promise.resolve(this); } });
"""

FAILS: list[str] = []


def check(ok: bool, what: str) -> None:
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        FAILS.append(what)


def state(page):
    return page.evaluate("""() => ({
      notes: window.__TUTOR_WEB_NOTE_COUNT__ ?? 0,
      wrong: window.__perf.screens.at(-1)?.wrong ?? 0,
      dropped: Object.values(window.__MIDI_DROPPED__ ?? {}).reduce((a, b) => a + b, 0),
      ac: window.__acCount,
    })""")


def set_port(page, st: str) -> None:
    page.evaluate("""(st) => {
      const access = window.__fakeAccess, input = access.inputs.get("fake-1");
      input.state = st;
      input.connection = st === "connected" ? "open" : "pending"; // what Chrome sends on unplug
      const ev = { port: input };
      access.onstatechange && access.onstatechange(ev);
      input.onstatechange && input.onstatechange(ev);
    }""", st)
    page.wait_for_timeout(500)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=Path("out/web/index.html"))
    parser.add_argument("--piece", default="file:sorcerers-apprentice.musicxml")
    args = parser.parse_args()
    index = (Path(__file__).resolve().parents[1] / args.index).resolve()
    init = INIT.replace("navigator.requestMIDIAccess", "window.__fakeAccess = access;\nnavigator.requestMIDIAccess")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--mute-audio", "--autoplay-policy=no-user-gesture-required"])
        try:
            # --- Bluetooth only ---
            page = browser.new_page(viewport={"width": 800, "height": 1280})
            page.add_init_script(script=COUNT_AC + init)
            page.route("**/beacon", lambda route: route.abort())
            page.goto(index.as_uri())
            open_piece(page, args.piece)

            # 1. the app fits what is visible, then the keyboard takes 580 px
            # opening the piece was a tap, which went full screen: check that first, then leave it to resize
            page.wait_for_timeout(800)
            fs = page.evaluate("""() => ({fs: !!document.fullscreenElement, app: Math.round(document.getElementById('root').firstElementChild.getBoundingClientRect().height),
              view: Math.round(window.visualViewport.height), scroll: document.documentElement.scrollHeight})""")
            check(not fs["fs"] or (fs["app"] == fs["view"] and fs["scroll"] <= fs["view"]), f"full screen: {fs}")
            page.evaluate("document.fullscreenElement && document.exitFullscreen()")
            page.wait_for_timeout(800)
            for h in (1280, 700):
                page.set_viewport_size({"width": 800, "height": h})
                page.wait_for_timeout(500)
                fit = page.evaluate("""() => ({
                  app: Math.round(document.getElementById('root').firstElementChild.getBoundingClientRect().height),
                  view: Math.round(window.visualViewport.height), scroll: document.documentElement.scrollHeight,
                  top: Math.round(document.querySelector('header').getBoundingClientRect().top)})""")
                check(fit["app"] == fit["view"] and fit["scroll"] <= fit["view"] and fit["top"] == 0,
                      f"height {h}: app {fit['app']} px = visible {fit['view']} px, page {fit['scroll']} px, header top {fit['top']}")
            page.set_viewport_size({"width": 800, "height": 1280})

            # a wrong note: counted, and the miss sound opens Web Audio (Bluetooth only)
            s0 = state(page)
            page.evaluate("window.__fakeMidiChord([], [21], 0)")
            page.wait_for_timeout(300)
            page.evaluate("window.__fakeMidiChord([21], [], 0)")
            page.wait_for_timeout(1500)
            s1 = state(page)
            check(s1["notes"] > s0["notes"] and s1["wrong"] == s0["wrong"] + 1, f"live piano: wrong note counted ({s0} -> {s1})")
            check(s1["ac"] == 1, f"miss sound opened Web Audio once over Bluetooth (AudioContexts: {s1['ac']})")

            # 2. the piano's port goes away: its notes are not judged
            set_port(page, "disconnected")
            header = page.locator("header").inner_text()
            check("No MIDI" in header, f"header after the piano went away: {header.splitlines()[-1]!r}")
            for _ in range(20):
                page.evaluate("window.__fakeMidiChord([], [22], 0)")
                page.evaluate("window.__fakeMidiChord([22], [], 0)")
            page.wait_for_timeout(1500)
            s2 = state(page)
            check(s2["notes"] == s1["notes"] and s2["wrong"] == s1["wrong"],
                  f"port gone: 20 notes ignored (notes {s1['notes']}->{s2['notes']}, wrong {s1['wrong']}->{s2['wrong']}, dropped {s2['dropped']})")

            # back on: heard again
            set_port(page, "connected")
            page.evaluate("window.__fakeMidiChord([], [23], 0)")
            page.wait_for_timeout(1500)
            s3 = state(page)
            check(s3["notes"] > s2["notes"] and s3["wrong"] == s2["wrong"] + 1, f"piano back: notes judged again ({s2} -> {s3})")
            page.close()

            # 3. the piano's USB link is in: Web Audio is never opened
            page = browser.new_page(viewport={"width": 800, "height": 1280})
            page.add_init_script(script=COUNT_AC + init.replace("navigator.requestMIDIAccess", USB_INPUT + "\nnavigator.requestMIDIAccess"))
            page.route("**/beacon", lambda route: route.abort())
            page.goto(index.as_uri())
            open_piece(page, args.piece)
            page.evaluate("window.__fakeMidiChord([], [21], 0)")
            page.wait_for_timeout(1500)
            s4 = state(page)
            check(s4["wrong"] >= 1 and s4["ac"] == 0, f"USB piano present: wrong note, no AudioContext ({s4})")
        finally:
            browser.close()

    print("PASS" if not FAILS else f"FAIL: {len(FAILS)} check(s)")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
