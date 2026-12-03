"""#7229 end-to-end check: the green column glides across held beats, against a RUNNING hidden app.

Launch a packaged, muted, hidden copy (see memory hidden-test-copy-must-be-muted, and e2e_end_wrap.py
for the exact lines), with MIDITUTOR_URL / MIDITUTOR_TOKEN_FILE / MIDITUTOR_CDP set.

Fixture: C D E F (quarters) | G (whole note) | C D E F. Played at 120 (0.5 s a beat), so striking the
G starts a 4-beat glide of 2 s from the G to the next C. The cursor's x is measured against its own
page (content x), so Strip (the music slides) and Pages (the column moves) read the same way.
1. Strip: half way it sits between G and C; after 2.4 s it is on the C.
2. Letting go of the G at 0.4 s: on the C at once.  3. Any key at 0.4 s: on the C at once.
4. Setting off: on the C at once.  5. Pages: the same glide half way.
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from miditutor_mcp import tutor_client as tc
from scripts.e2e_overrun import FAILS, check, events_since, wait_for

HELD = 67
BEAT_S = 0.5
NAMES = {60: ("C", 4), 62: ("D", 4), 64: ("E", 4), 65: ("F", 4), 67: ("G", 4)}


def fixture():
    def note(n, dur, kind):
        return (f"<note><pitch><step>{NAMES[n][0]}</step><octave>{NAMES[n][1]}</octave></pitch>"
                f"<duration>{dur}</duration><type>{kind}</type></note>")

    quarters = "".join(note(n, 1, "quarter") for n in (60, 62, 64, 65))
    attrs = ("<attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
             "<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>")
    return ('<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1">'
            '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1">'
            f'<measure number="1">{attrs}{quarters}</measure>'
            f'<measure number="2">{note(HELD, 4, "whole")}</measure>'
            f'<measure number="3">{quarters}</measure>'
            "</part></score-partwise>")


def on(n):
    tc.request("POST", "/inject", {"notes": [n], "kind": "noteon", "velocity": 90})


def off(n):
    tc.request("POST", "/inject", {"notes": [n], "kind": "noteoff", "velocity": 64})


def tap(n, hold=0.06):
    on(n)
    time.sleep(hold)
    off(n)


def cursor_x(page):
    """The cursor's left edge against the page it is drawn on (its transform included)."""
    return page.evaluate("""() => {
      const el = [...document.querySelectorAll('img[id^=cursorImg]')].find(e => e.getBoundingClientRect().width > 0);
      if (!el) return null;
      return el.getBoundingClientRect().left - el.parentElement.getBoundingClientRect().left;
    }""")


def load(page, name):
    seq = tc.state()["eventSeq"]
    tc.load_piece(name, fixture())
    if not wait_for(lambda: events_since(seq, "piece"), 30):
        raise RuntimeError("piece never loaded")
    time.sleep(1.5)
    page.get_by_role("button", name="Restart", exact=True).click()
    time.sleep(0.6)


def to_held(page, name):
    """Play bar 1 at 120 and strike the G (held). Returns (x on the G, strike time)."""
    load(page, name)
    for n in (60, 62, 64, 65):
        tap(n)
        time.sleep(BEAT_S - 0.06)
    time.sleep(0.3)  # the strip's own smooth centering settles
    xa = cursor_x(page)
    on(HELD)
    return xa, time.monotonic()


def settle_x(page, t0, at):
    time.sleep(max(0, t0 + at - time.monotonic()))
    return cursor_x(page)


def glide_half_way(page, label):
    xa, t0 = to_held(page, f"Glide {label} (e2e)")
    mid = settle_x(page, t0, 1.0)
    end = settle_x(page, t0, 2.6)  # 2 s glide + slack
    off(HELD)
    print(f"{label}: G x={xa:.0f} mid={mid:.0f} end={end:.0f}")
    span = end - xa
    check(f"{label}: the column moved on to the next C", span > 20)
    check(f"{label}: half way it sits between G and C", xa + 0.2 * span < mid < xa + 0.8 * span)
    return xa, end


def release_snaps(page, xb):
    xa, t0 = to_held(page, "Glide release (e2e)")
    time.sleep(max(0, t0 + 0.4 - time.monotonic()))
    off(HELD)
    time.sleep(0.15)
    x = cursor_x(page)
    print(f"release: x={x:.0f} want {xb:.0f}")
    check("letting go puts the column on the C at once", abs(x - xb) < 3)


def strike_snaps(page, xb):
    xa, t0 = to_held(page, "Glide strike (e2e)")
    time.sleep(max(0, t0 + 0.4 - time.monotonic()))
    tap(61)
    time.sleep(0.15)
    x = cursor_x(page)
    off(HELD)
    print(f"strike: x={x:.0f} want {xb:.0f}")
    check("any key puts the column on the C at once", abs(x - xb) < 3)


def set_pref(page, key, value):
    page.evaluate(
        """([k, v]) => { const s = JSON.parse(localStorage.getItem('miditutor-settings') || '{"state":{},"version":2}');
                         s.state[k] = v; localStorage.setItem('miditutor-settings', JSON.stringify(s)); }""",
        [key, value])
    page.reload()
    time.sleep(1)
    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    page.get_by_role("button", name="Score", exact=True).click()
    time.sleep(2)


def setting_off(page, xb):
    set_pref(page, "glideHeld", False)
    try:
        xa, t0 = to_held(page, "Glide off (e2e)")
        time.sleep(0.15)
        x = cursor_x(page)
        off(HELD)
        print(f"off: x={x:.0f} want {xb:.0f}")
        check("setting off: jumps to the C as before", abs(x - xb) < 3)
    finally:
        set_pref(page, "glideHeld", True)


def main():
    from playwright.sync_api import sync_playwright

    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        set_pref(page, "scoreLayout", "strip")
        xb = None
        try:
            _, xb = glide_half_way(page, "strip")
        except Exception as err:
            check("strip glide ran", False)
            print("strip error:", err)
        if xb is not None:
            for scenario in (release_snaps, strike_snaps, setting_off):
                try:
                    scenario(page, xb)
                except Exception as err:
                    check(f"{scenario.__name__} ran", False)
                    print(scenario.__name__, "error:", err)
        try:
            set_pref(page, "scoreLayout", "pages")
            glide_half_way(page, "pages")
        except Exception as err:
            check("pages glide ran", False)
            print("pages error:", err)
        finally:
            set_pref(page, "scoreLayout", "strip")

    print("passed" if not FAILS else f"failed: {FAILS}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
