"""#5381 end-to-end check: "Play it for me" on the app's sampled piano, or on his piano over USB MIDI.

Launch a packaged, muted, hidden copy (memory hidden-test-copy-must-be-muted), then run with
MIDITUTOR_URL / MIDITUTOR_TOKEN_FILE / MIDITUTOR_CDP set. Uses a tiny made-up piece.

1. App: the Salamander samples load (window.__pianoState) and the chords play in the app.
2. Your piano, none connected: the readout says so and the app plays instead.
3. Your piano, a fake "Roland" output: notes go out just in time at velocity 80, and Stop sends
   note-offs, All Notes Off (CC123) and sustain off (CC64=0), with nothing after it.
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from miditutor_mcp import tutor_client as tc

FAILS = []


def check(label, condition, detail=""):
    print(f"{'PASS' if condition else 'FAIL'}: {label}" + ("" if condition else f"  {detail}"))
    if not condition:
        FAILS.append(label)


def wait_for(fn, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got = fn()
        if got:
            return got
        time.sleep(0.1)
    return None


def note(step, octave, chord=False):
    return (f"<note>{'<chord/>' if chord else ''}<pitch><step>{step}</step><octave>{octave}</octave></pitch>"
            "<duration>1</duration><type>quarter</type></note>")


BARS = [note("C", 4) + note("E", 4, True) + note("D", 4) + note("E", 4) + note("F", 4)] * 4
XML = ('<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
       '<work><work-title>Play on (e2e)</work-title></work>'
       '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1">'
       + "".join(f'<measure number="{i + 1}">'
                 + ('<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>'
                    '<clef><sign>G</sign><line>2</line></clef></attributes>' if i == 0 else "")
                 + body + "</measure>" for i, body in enumerate(BARS))
       + "</part></score-partwise>")

FAKE_PIANO = """() => {
  window.__fakeSends = [];
  const out = { name: 'Roland Digital Piano', send: (d) => window.__fakeSends.push([...d]) };
  navigator.requestMIDIAccess = () => Promise.resolve({ outputs: new Map([['fake', out]]), inputs: new Map() });
}"""


def events_since(seq, kind):
    return [e.get("data", e) for e in tc.request("GET", f"/events?since={seq}&limit=5000")["events"] if e.get("kind") == kind]


def set_play_on(page, value):
    page.evaluate(
        """(v) => { const s = JSON.parse(localStorage.getItem('miditutor-settings') || '{"state":{},"version":2}');
                    s.state.playOn = v; localStorage.setItem('miditutor-settings', JSON.stringify(s)); }""",
        value)
    page.reload()
    time.sleep(1)
    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    page.get_by_role("button", name="Score", exact=True).click()
    time.sleep(1)
    seq = tc.state()["eventSeq"]
    tc.load_piece("Play on (e2e)", XML)
    if not wait_for(lambda: events_since(seq, "piece"), 30):
        raise RuntimeError("piece never loaded")
    time.sleep(1.5)


def watch(page, fake=False):
    if fake:
        page.evaluate(FAKE_PIANO)
    page.evaluate("window.__playLog = []")
    seq = tc.state()["eventSeq"]
    page.get_by_test_id("watch").click()
    on = wait_for(lambda: [e for e in events_since(seq, "watch") if e.get("on")], 20)
    time.sleep(2)
    readout = page.get_by_test_id("watch-out")
    text = readout.inner_text() if readout.count() else ""
    return (on[0] if on else {}), text, page.evaluate("window.__playLog")


def stop(page):
    if "Stop" in page.get_by_test_id("watch").inner_text():
        page.get_by_test_id("watch").click()
    time.sleep(0.5)


def main():
    from playwright.sync_api import sync_playwright

    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        try:
            # 1. App
            set_play_on(page, "app")
            ev, text, log = watch(page)
            check("app: piano samples loaded", wait_for(lambda: page.evaluate("window.__pianoState"), 20) == "loaded",
                  page.evaluate("window.__pianoState"))
            check("app: watch event says app", ev.get("out") == "app", ev)
            check("app: no readout", text == "", text)
            check("app: chords play in the app", log and all(e.get("out") != "piano" for e in log), log[:3])
            stop(page)

            # 2. Your piano, none connected (Solace has no MIDI outputs; a real one is fine too if not a Roland)
            set_play_on(page, "piano")
            ev, text, log = watch(page)
            outs = page.evaluate("navigator.requestMIDIAccess().then(a => [...a.outputs.values()].map(o => o.name))")
            if any("roland" in (o or "").lower() for o in outs):
                print("SKIP: a Roland is connected here, the missing-piano case can't be shown", outs)
            else:
                check("missing: readout says so", text == "Piano not found (app sound)", text)
                check("missing: watch event says piano-missing", ev.get("out") == "piano-missing", ev)
                check("missing: the app plays instead", log and all(e.get("out") != "piano" for e in log), log[:3])
            stop(page)

            # 3. Your piano, a fake Roland output
            set_play_on(page, "piano")
            ev, text, log = watch(page, fake=True)
            check("piano: readout 'on Piano'", text == "on Piano", text)
            check("piano: watch event says piano", ev.get("out") == "piano", ev)
            sends = page.evaluate("window.__fakeSends")
            ons = [s for s in sends if s[0] == 0x90]
            check("piano: note-ons at velocity 80", ons and all(s[2] == 80 for s in ons), sends[:6])
            check("piano: first chord C4+E4", sorted(s[1] for s in ons[:2]) == [60, 64], ons[:3])
            check("piano: just in time, not the whole piece ahead (2 s at 80 bpm < 12 notes)", len(ons) < 12, len(ons))
            check("piano: the app is silent", log and all(e.get("out") == "piano" for e in log), log[:3])
            before = len(sends)
            stop(page)
            sends = page.evaluate("window.__fakeSends")
            tail = sends[before:]
            check("stop: something was sent at Stop", len(tail) >= 2, tail)
            check("stop: All Notes Off then sustain off", tail[-2:] == [[0xB0, 123, 0], [0xB0, 64, 0]], tail)
            held = set()
            for s in sends[:-2]:
                if s[0] == 0x90:
                    held.add(s[1])
                elif s[0] == 0x80:
                    held.discard(s[1])
            check("stop: every struck key released before All Notes Off", not held, sorted(held))
            time.sleep(2)
            check("stop: nothing sent after Stop", len(page.evaluate("window.__fakeSends")) == len(sends))
        finally:
            stop(page)
            set_play_on(page, "app")
            browser.close()


if __name__ == "__main__":
    main()
    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL PASS")
    sys.exit(1 if FAILS else 0)
