"""#7230 end-to-end check: back to bar 1 by itself at the end of the piece, against a RUNNING hidden app.

Launch a packaged, muted, hidden copy (see memory hidden-test-copy-must-be-muted):
    MIDITUTOR_PIECES_DIR=<scratch>/pieces MIDITUTOR_ALLOW_INJECT=1 MIDITUTOR_HIDDEN=1 MIDITUTOR_PORT=47811
        ./out/MidiTutor-win32-x64/MidiTutor.exe --mute-audio --user-data-dir=<scratch>/ud --remote-debugging-port=9347
then, with a python that has playwright:
    MIDITUTOR_URL=http://127.0.0.1:47811 MIDITUTOR_TOKEN_FILE=<scratch>/ud/api-token
        MIDITUTOR_CDP=http://127.0.0.1:9347 python scripts/e2e_end_wrap.py   (one line each)

Two bars of quarters (C D E F | G A B C). No loop: the last C held -> no wrap; let go -> bar 1 within
a beat, "back to the start" until his next note, silently (no sound, no advice/celebrate event).
Pedal down + fingers up still wraps, but not before the beat, and a key during the beat cancels it
until let go. A wrong note shows as "1 wrong". A loop range never shows the end wrap; nor does the
setting off.
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from miditutor_mcp import tutor_client as tc
from scripts.e2e_overrun import FAILS, check, events_since, wait_for

NOTES = [60, 62, 64, 65, 67, 69, 71, 72]
LAST = 72


def fixture():
    names = {60: ("C", 4), 62: ("D", 4), 64: ("E", 4), 65: ("F", 4), 67: ("G", 4), 69: ("A", 4), 71: ("B", 4), 72: ("C", 5)}

    def bar(number, notes, attrs=""):
        body = "".join(
            f"<note><pitch><step>{names[n][0]}</step><octave>{names[n][1]}</octave></pitch>"
            "<duration>1</duration><type>quarter</type></note>" for n in notes)
        return f'<measure number="{number}">{attrs}{body}</measure>'

    attrs = ("<attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
             "<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>")
    return ('<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1">'
            '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1">'
            + bar(1, NOTES[:4], attrs) + bar(2, NOTES[4:]) + "</part></score-partwise>")


def on(n):
    tc.request("POST", "/inject", {"notes": [n], "kind": "noteon", "velocity": 90})


def off(n):
    tc.request("POST", "/inject", {"notes": [n], "kind": "noteoff", "velocity": 64})


def pedal(down):
    tc.request("POST", "/inject-pedal", {"down": down})


def tap(n, hold=0.06):
    on(n)
    time.sleep(hold)
    off(n)


def load(page, name):
    seq = tc.state()["eventSeq"]
    tc.load_piece(name, fixture())
    if not wait_for(lambda: events_since(seq, "piece"), 30):
        raise RuntimeError("piece never loaded")
    time.sleep(1.5)
    page.get_by_role("button", name="Restart", exact=True).click()
    time.sleep(0.5)


def bar(page):
    return int(page.get_by_test_id("bar-now").input_value())


def complete(page):
    return "Piece complete" in page.get_by_test_id("feedback").inner_text()


def wrapped(page):
    return page.get_by_test_id("end-wrapped").count() > 0


def wrap_text(page):
    return page.get_by_test_id("end-wrapped").inner_text() if wrapped(page) else ""


def ascii(text):
    return text.encode("ascii", "replace").decode()


def play_to_last(wrong_first=False):
    if wrong_first:
        tap(61)
        time.sleep(0.25)
    for n in NOTES[:-1]:
        tap(n)
        time.sleep(0.25)
    on(LAST)


def held_then_release(page):
    load(page, "End wrap (e2e)")
    play_to_last()
    time.sleep(0.3)
    check("piece complete on the last note", complete(page))
    time.sleep(2.5)
    check("no wrap while the last key is held", bar(page) == 2 and not wrapped(page))
    seq = tc.state()["eventSeq"]
    page.evaluate("window.__playLog = []; window.__clickLog = []")
    off(LAST)
    check("let go -> bar 1", bool(wait_for(lambda: bar(page) == 1, 3)))
    text = wrap_text(page)
    print("end-wrapped:", ascii(text))
    check("finish line says back to the start, no wrong notes", "back to the start" in text and "no wrong notes" in text)
    sounds = page.evaluate("(window.__playLog || []).length + (window.__clickLog || []).length")
    check("the wrap plays nothing", sounds == 0)
    kinds = sorted({e.get("kind") for e in tc.request("GET", f"/events?since={seq}&limit=5000")["events"]})
    print("events during the wrap:", kinds)
    check("no advice/celebrate/watch/keep/lesson event", not set(kinds) & {"advice", "celebrate", "watch", "keep", "lesson"})
    tap(60)
    time.sleep(0.4)
    check("his first note clears the finish line", not wrapped(page))


def pedal_and_cancel(page):
    load(page, "End wrap pedal (e2e)")
    pedal(True)
    try:
        play_to_last()
        time.sleep(0.3)
        off(LAST)
        time.sleep(0.15)
        check("pedal down, fingers up: not before the beat", bar(page) == 2)
        on(67)
        time.sleep(2.0)
        check("a key during the beat cancels the wrap", bar(page) == 2 and not wrapped(page))
        off(67)
        check("let go again -> wraps, pedal still down", bool(wait_for(lambda: bar(page) == 1, 3)))
    finally:
        pedal(False)


def wrong_count(page):
    load(page, "End wrap wrong (e2e)")
    play_to_last(wrong_first=True)
    time.sleep(0.2)
    off(LAST)
    wait_for(lambda: wrapped(page), 3)
    text = wrap_text(page)
    print("end-wrapped:", ascii(text))
    check("finish line keeps the wrong count", "1 wrong" in text)


def loop_unchanged(page):
    load(page, "End wrap loop (e2e)")
    tc.request("POST", "/loop", {"firstBar": 1, "lastBar": 2})
    time.sleep(1)
    for n in NOTES:
        tap(n)
        time.sleep(0.25)
    time.sleep(2.5)
    check("a loop never shows the end wrap", not wrapped(page))
    if page.get_by_test_id("loop-status").count() > 0:
        page.get_by_test_id("loop-bars").click()  # #6655: Loop bars turns the loop off
        time.sleep(0.5)


def set_wrap(page, value):
    page.evaluate(
        """(v) => { const s = JSON.parse(localStorage.getItem('miditutor-settings') || '{"state":{},"version":2}');
                    s.state.wrapAtEnd = v; localStorage.setItem('miditutor-settings', JSON.stringify(s)); }""",
        value)
    page.reload()
    time.sleep(1)
    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    page.get_by_role("button", name="Score", exact=True).click()
    time.sleep(2)


def setting_off(page):
    set_wrap(page, False)
    try:
        load(page, "End wrap off (e2e)")
        play_to_last()
        time.sleep(0.3)
        off(LAST)
        time.sleep(2.5)
        check("setting off: stays at the end", bar(page) == 2 and not wrapped(page))
    finally:
        set_wrap(page, True)


def main():
    from playwright.sync_api import sync_playwright

    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        for scenario in (held_then_release, pedal_and_cancel, wrong_count, loop_unchanged, setting_off):
            try:
                scenario(page)
            except Exception as err:
                check(f"{scenario.__name__} ran", False)
                print(scenario.__name__, "error:", ascii(str(err)))

    print("passed" if not FAILS else f"failed: {FAILS}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
