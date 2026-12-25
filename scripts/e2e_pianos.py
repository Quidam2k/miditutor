"""#6294 end-to-end check: the four pianos, and the tutor sounding the keys of a keyboard with no sound of its own.

Launch a packaged, muted, hidden copy (memory hidden-test-copy-must-be-muted) with MIDITUTOR_PIANOS_DIR set to
the packs (scripts/build_pianos.py), then run with MIDITUTOR_URL / MIDITUTOR_TOKEN_FILE / MIDITUTOR_CDP set.
MIDITUTOR_PIANOS_DIR must be set here too: one pack is moved aside for a moment to test the message.

1. Every piano loads and, rendered without speakers, plays a phrase in tune, louder when struck harder, unclipped,
   and all four equally loud. --gains prints the "gain" each piano.json needs for that, and stops there.
2. Sound my keys is off at first: a key makes no sound. On: each key of a fake Akai sounds, the pedal holds, the
   delay is logged. A Roland never sounds.
3. The dropdown changes the piano, and the pick survives a restart of the window.
4. "Play it for me" plays on the picked piano, and Stop silences it.
5. Recordings that aren't there: a message on screen, no other sound.
"""
import json
import math
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_play_on import FAILS, XML, check, events_since, wait_for  # noqa: E402
from miditutor_mcp import tutor_client as tc  # noqa: E402

PIANOS = ["mac", "salamander", "splendid", "saloon"]
GOAL_DB = -28.8  # RMS of the phrase, every piano

FAKE_INPUT = """(name) => {
  const input = new EventTarget();
  Object.assign(input, { id: 'fake', name, manufacturer: 'e2e', type: 'input', state: 'connected', connection: 'open', version: '1',
                         onmidimessage: null, open: async () => input, close: async () => input });
  const access = new EventTarget();
  Object.assign(access, { inputs: new Map([['fake', input]]), outputs: new Map(), sysexEnabled: false, onstatechange: null });
  navigator.requestMIDIAccess = async () => access;
  window.__key = (...bytes) => {
    const e = new Event('midimessage');
    e.data = new Uint8Array(bytes);
    if (input.onmidimessage) input.onmidimessage(e);
    input.dispatchEvent(e);
  };
}"""

NOTES = (60, 64, 67, 72, 48, 55)
SOFT = [(i, 0.6, n, 50) for i, n in enumerate(NOTES)]
LOUD = [(6 + i, 0.6, n, 110) for i, n in enumerate(NOTES)]


def rms_db(x):
    return 20 * math.log10(max(1e-9, float(np.sqrt(np.mean(x ** 2)))))


def pitch_error(x, rate, note):
    want = 440 * 2 ** ((note - 69) / 12)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)), 1 << 18))
    freqs = np.fft.rfftfreq(1 << 18, 1 / rate)
    near = (freqs > want * 0.95) & (freqs < want * 1.05)
    return 1200 * math.log2(freqs[near][spec[near].argmax()] / want)


def sounds(page):
    changes = {}
    for name in PIANOS:
        got = page.evaluate("([id, s]) => window.__pianoProbe(id, s, 13)", [name, SOFT + LOUD])
        x, rate = np.array(got["samples"]), got["sampleRate"]

        def part(a, b):
            return x[int(a * rate):int(b * rate)]

        off = [pitch_error(part(at + 0.05, at + 0.6), rate, n) for at, _, n, _ in LOUD]
        level, step = rms_db(part(0, 12)), rms_db(part(6, 12)) - rms_db(part(0, 6))
        first = np.abs(part(0, 0.45))
        start = int(np.argmax(first > 0.1 * first.max())) / rate * 1000
        print(f"  {name}: {level:.1f} dB, loud - soft {step:.1f} dB, off pitch {max(off, key=abs):+.0f} cents, "
              f"peak {np.abs(x).max():.2f}, sounds after {start:.0f} ms")
        check(f"{name}: in tune", max(map(abs, off)) < (45 if name == "saloon" else 15), str(off))
        check(f"{name}: harder is louder", step > 6, step)
        check(f"{name}: not clipped, not silent", 0.02 < np.abs(x).max() < 0.95, np.abs(x).max())
        check(f"{name}: speaks at once", start < 12, start)
        check(f"{name}: quiet after the last key", rms_db(part(12.6, 13)) < level - 25, rms_db(part(12.6, 13)))
        changes[name] = GOAL_DB - level
        if "--gains" not in sys.argv:
            check(f"{name}: as loud as the others", abs(changes[name]) < 1, level)
    return changes


def settings(page, **values):
    page.evaluate("""(v) => { const s = JSON.parse(localStorage.getItem('miditutor-settings') || '{"state":{},"version":2}');
                     Object.assign(s.state, v); localStorage.setItem('miditutor-settings', JSON.stringify(s)); }""", values)


def restart(page):
    page.reload()
    time.sleep(1)
    wait_for(lambda: tc.state().get("rendererConnected"), 30)


def play_keys(page):
    """Three keys, the pedal down for the last: notes sounding with keys down, under the pedal, after the pedal."""
    page.evaluate("() => { __key(0x90, 60, 90); __key(0x90, 64, 60); __key(0xb0, 64, 127); __key(0x90, 67, 110); }")
    held = page.evaluate("window.__pianoVoices()")
    page.evaluate("() => { __key(0x80, 60, 0); __key(0x80, 64, 0); __key(0x80, 67, 0); }")
    ringing = page.evaluate("window.__pianoVoices()")
    page.evaluate("() => __key(0xb0, 64, 0)")
    return held, ringing, page.evaluate("window.__pianoVoices()")


def loaded(seq, name):
    return wait_for(lambda: [e for e in events_since(seq, "piano-loaded") if e["piano"] == name], 30)


def seq_now():
    return tc.state()["eventSeq"]


def main():
    from playwright.sync_api import sync_playwright

    packs = Path(os.environ["MIDITUTOR_PIANOS_DIR"])
    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        changes = sounds(page)
        if "--gains" in sys.argv:
            for name in PIANOS[1:]:
                pack = json.loads((packs / name / "piano.json").read_text(encoding="utf-8"))
                print(f"{name}: gain {pack.get('gain', 0) + changes[name]:.1f}")
            print(f"mac: change by {changes['mac']:.1f}")
            return

        page.add_init_script(f"({FAKE_INPUT})(sessionStorage.getItem('fakeName') || 'MPK mini Play')")
        settings(page, soundKeys=None, pianoSound=None)
        restart(page)
        check("off at first: a key makes no sound", play_keys(page) == (0, 0, 0))
        check("off: no piano in the header", page.get_by_test_id("pianoSound-header").count() == 0)

        seq = seq_now()
        settings(page, soundKeys=True, pianoSound="splendid")
        restart(page)
        first = loaded(seq, "splendid")
        check("Splendid loads", first)
        print("  loaded:", {k: first[0][k] for k in ("seconds", "memoryMb", "sampleRate")} if first else None)
        got = play_keys(page)
        check("keys sound, the pedal holds them, lifting it lets go", got == (3, 3, 0), got)
        delay = wait_for(lambda: events_since(seq, "key-sound"), 10)
        check("the key-to-sound delay is logged", delay and delay[0]["keys"] >= 3, delay)
        print("  delay (muted copy, not Athena's):", delay and {k: delay[0].get(k) for k in ("half", "most", "deviceMs")})

        page.evaluate("sessionStorage.setItem('fakeName', 'Roland Digital Piano')")
        seq = seq_now()
        restart(page)
        loaded(seq, "splendid")
        check("a Roland never sounds, even with it on", play_keys(page) == (0, 0, 0))
        page.evaluate("sessionStorage.removeItem('fakeName')")
        restart(page)

        for name in ("saloon", "mac", "salamander"):
            seq = seq_now()
            page.get_by_test_id("pianoSound-header").select_option(name)
            got = loaded(seq, name)
            check(f"the dropdown loads {name}", got)
            if got:
                print(f"  {name}: {got[0]['seconds']} s, {got[0]['memoryMb']} MB")
        seq = seq_now()
        restart(page)
        check("the last pick is remembered", loaded(seq, "salamander"))
        got = play_keys(page)
        check("and sounds", got == (3, 3, 0), got)

        page.get_by_role("button", name="Score", exact=True).click()
        time.sleep(1)
        seq = seq_now()
        tc.load_piece("Play on (e2e)", XML)
        wait_for(lambda: events_since(seq, "piece"), 30)
        time.sleep(1.5)
        page.get_by_test_id("watch").click()
        check("Play it for me plays on it", wait_for(lambda: page.evaluate("window.__pianoVoices()") > 0, 10))
        page.get_by_test_id("watch").click()
        check("Stop silences it", wait_for(lambda: page.evaluate("window.__pianoVoices()") == 0, 2))

        pack = packs / "saloon" / "piano.json"
        aside = pack.with_suffix(".aside")
        pack.rename(aside)
        try:
            page.get_by_test_id("pianoSound-header").select_option("saloon")
            notice = page.get_by_test_id("piano-notice")
            check("missing recordings are said on screen",
                  wait_for(notice.count, 10) and "Saloon are not on this computer" in notice.inner_text())
            check("and nothing else sounds", play_keys(page) == (0, 0, 0))
            page.get_by_test_id("pianoSound-header").select_option("mac")
            check("the message goes once he picks another", wait_for(lambda: notice.count() == 0, 5))
            page.screenshot(path=os.environ.get("SHOT", "screengrab/pianos.png"))
        finally:
            aside.rename(pack)
        settings(page, soundKeys=None, pianoSound=None)
    print("\nFAILED: " + ", ".join(FAILS) if FAILS else "\nALL PASS")
    sys.exit(bool(FAILS))


if __name__ == "__main__":
    main()
