"""#6294 end-to-end check of the tutor's own-folder copy (scripts/deploy_athena.py stage <folder>), before it goes to Athena.

Run <folder>/app/MidiTutor.exe hidden and muted, with no --user-data-dir (its own data/ is part of the check):
    MIDITUTOR_HIDDEN=1 MIDITUTOR_ALLOW_INJECT=1 MIDITUTOR_PORT=47812 <folder>/app/MidiTutor.exe --mute-audio --remote-debugging-port=9348
then: MIDITUTOR_URL=http://127.0.0.1:47812 MIDITUTOR_TOKEN_FILE=<folder>/data/api-token MIDITUTOR_CDP=http://127.0.0.1:9348
      python scripts/e2e_athena.py <folder>
Afterwards stop the copy and delete <folder>/data: it is only the test's.
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_pianos import FAKE_INPUT, loaded, play_keys, restart  # noqa: E402
from e2e_play_on import FAILS, check, events_since, wait_for  # noqa: E402
from miditutor_mcp import tutor_client as tc  # noqa: E402

FOLDER = Path(sys.argv[1])


def fingerprints():
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in (FOLDER / "pieces").iterdir()}


def main():
    from playwright.sync_api import sync_playwright

    before = fingerprints()
    wait_for(lambda: tc.state().get("rendererConnected"), 30)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        page.evaluate("localStorage.clear()")
        page.add_init_script("navigator.requestMIDIAccess = async () => Object.assign(new EventTarget(), "
                             "{ inputs: new Map(), outputs: new Map(), sysexEnabled: false, onstatechange: null });")
        restart(page)
        notice = page.get_by_test_id("piano-notice")
        check("no keyboard: it says what to do", wait_for(notice.count, 10) and "Akai's own program" in notice.inner_text())
        page.screenshot(path="screengrab/athena-no-keyboard.png")

        page.add_init_script(f"({FAKE_INPUT})('MPK mini 3')")
        restart(page)
        header = page.get_by_test_id("pianoSound-header")
        check("starts on Splendid, his keys sound, nothing pressed first", wait_for(header.count, 10) and header.input_value() == "splendid")
        check("Splendid is in", wait_for(lambda: page.get_by_test_id("piano-loading").count() == 0, 20))
        got = wait_for(lambda: (r := play_keys(page)) == (3, 3, 0) and r, 10)
        check("an Akai key sounds, the pedal holds", got)
        time.sleep(3.5)
        check("with a keyboard there is no message", notice.count() == 0)
        check("the delay is logged", wait_for(lambda: events_since(0, "key-sound"), 8))
        day = next((FOLDER / "data" / "logs").glob("*.jsonl"), None)
        check("the practice log is in its own folder", day and '"key-sound"' in day.read_text(encoding="utf-8"))
        for name in ("salamander", "saloon"):
            seq = tc.state()["eventSeq"]
            header.select_option(name)
            check(f"{name} is there", loaded(seq, name))

        page.get_by_role("button", name="Practice", exact=True).click()
        page.get_by_role("button", name="Homework", exact=True).click()
        time.sleep(1)
        scale = page.get_by_role("button", name="scale").first
        if scale.count():
            scale.click()
            time.sleep(0.5)
            check("scales start at one octave", page.get_by_test_id("scale-note").count() == 15, page.get_by_test_id("scale-note").count())
        else:
            print("  (no scale in this week's homework: not checked here, e2e_scales.py covers the drill)")

        page.get_by_role("button", name="Score", exact=True).click()
        time.sleep(1)
        page.get_by_test_id("piece-select").select_option("file:minuet-in-g-major.musicxml")
        wait_for(lambda: page.locator(".vf-notehead").count() > 20, 20)
        time.sleep(1.5)
        box = page.locator(".vf-notehead").nth(3).bounding_box()
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        picker = page.get_by_test_id("finger-picker")
        check("a note opens the finger box", wait_for(picker.count, 5))
        picker.get_by_role("button", name="4", exact=True).click()
        said = page.get_by_test_id("finger-msg")
        check("a finger change is refused, with where to do it", wait_for(said.count, 5) and "changed on the Mac" in said.inner_text(),
              said.inner_text() if said.count() else "")
        page.screenshot(path="screengrab/athena-finger.png")
        pieces = page.evaluate("window.tutorBridge.listPieces().then((l) => l.length)")
        check("every score is there", pieces >= 80, pieces)
        page.evaluate("localStorage.clear()")
    check("no score file changed", fingerprints() == before)
    copy = json.loads((FOLDER / "app" / "copy.json").read_text(encoding="utf-8"))
    check("copy.json says Athena", copy["machine"] == "Athena")
    print("\nFAILED: " + ", ".join(FAILS) if FAILS else "\nALL PASS")
    sys.exit(bool(FAILS))


if __name__ == "__main__":
    main()
