"""#10130/#5634 end-to-end check of two-octave homework scales against a RUNNING hidden app.
Pieces folder: tests/fixtures/scales-homework (E minor scale with no type, G major scale whose
RH fingering is "JP-TEST 123 1234", E minor arpeggio). Packaged hidden copy (forge start exits):
    npx electron-forge package
    (env) MIDITUTOR_HIDDEN=1 MIDITUTOR_ALLOW_INJECT=1 MIDITUTOR_PORT=47811
          MIDITUTOR_PIECES_DIR=tests/fixtures/scales-homework
    out/MidiTutor-win32-x64/MidiTutor.exe --mute-audio --remote-debugging-port=9347 --user-data-dir=<scratch>
    (env) MIDITUTOR_URL=http://127.0.0.1:47811 MIDITUTOR_TOKEN_FILE=<scratch>/api-token MIDITUTOR_CDP=http://127.0.0.1:9347
    python scripts/e2e_scales.py
Stop the copy afterwards.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from miditutor_mcp import tutor_client as tc  # noqa: E402

NATURAL_UP = [0, 2, 3, 5, 7, 8, 10, 12, 14, 15, 17, 19, 20, 22, 24]
RH_UP = [1, 2, 3, 1, 2, 3, 4, 1, 2, 3, 1, 2, 3, 4, 5]
LH_UP = [5, 4, 3, 2, 1, 3, 2, 1, 4, 3, 2, 1, 3, 2, 1]
FAILS: list[str] = []


def check(cond: bool, label: str, detail: object = "") -> None:
    print(("PASS " if cond else "FAIL ") + label + (f"  {detail}" if not cond else ""))
    if not cond:
        FAILS.append(label)


def strike(note: int) -> None:
    result = tc.request("POST", "/inject", {"notes": [note], "kind": "chord", "holdMs": 30})
    if "error" in result:
        sys.exit(f"inject failed: {result}")
    time.sleep(0.08)


def mirrored(up: list[int]) -> list[int]:
    return up + up[-2::-1]


with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp(os.environ.get("MIDITUTOR_CDP", "http://127.0.0.1:9333"))
    page = browser.contexts[0].pages[0]
    notes = page.locator("[data-testid=scale-note]")
    fingers = page.locator("[data-testid=scale-finger]")

    def finger_list() -> list[int]:
        return [int(x) for x in fingers.all_inner_texts()]

    def key_labels() -> dict[int, str]:
        """#5634: finger numbers drawn on keys, by MIDI note."""
        els = page.query_selector_all("[data-label]")
        return {int(e.get_attribute("data-label")): e.text_content() for e in els}

    def done_count() -> int:
        return page.locator("[data-testid=scale-note].text-emerald-400").count()

    def open_item(label: str) -> None:
        page.get_by_role("button", name="Practice", exact=True).click()
        page.get_by_role("button", name="Homework", exact=True).click()
        page.get_by_role("button", name=label).click()
        page.wait_for_timeout(200)

    open_item("E minor scale")
    body = page.locator("body")
    check("two octaves" in body.inner_text(), "says two octaves")
    check(notes.count() == 29, "29 notes", notes.count())
    check(page.locator("button.bg-indigo-600", has_text="natural").count() == 1, "natural is the default type")
    check("Standard fingering, not JP's" in body.inner_text(), "fingering labelled as not JP's")
    check(finger_list() == mirrored(RH_UP), "RH numbers", finger_list())
    labels = key_labels()
    check(len(labels) > 1 and all(n % 12 == 4 for n in labels) and set(labels.values()) == {"1"},
          "#5634 every starting E shows finger 1", labels)
    strike(52)
    strike(54)
    page.wait_for_timeout(200)
    check(key_labels() == {55: "3"}, "#5634 after E F#, the G key shows finger 3", key_labels())
    page.get_by_test_id("scale-restart").click()
    page.wait_for_timeout(200)
    check(done_count() == 0 and key_labels() == labels, "#5634 Restart: back to note 1, every E lit with 1", (done_count(), key_labels()))

    for offset in mirrored(NATURAL_UP):
        strike(52 + offset)
    page.wait_for_timeout(1600)
    check("Left hand" in body.inner_text(), "29 right notes moves on to the left hand")
    check(finger_list() == mirrored(LH_UP), "LH numbers", finger_list())
    check(set(key_labels().values()) == {"5"}, "#5634 left hand: the starting Es show finger 5", key_labels())
    strike(40)
    page.get_by_test_id("scale-restart").click()
    page.wait_for_timeout(200)
    check("Left hand" in body.inner_text() and done_count() == 0, "#5634 Restart mid left hand stays on the left hand, at note 1")
    for offset in mirrored(NATURAL_UP):
        strike(40 + offset)
    page.wait_for_timeout(1600)
    # #8834: three times through (both hands each) before it is done; the next starts by itself.
    def through(hand_start: int) -> None:
        for offset in mirrored(NATURAL_UP):
            strike(hand_start + offset)
        page.wait_for_timeout(1600)

    check("Right hand" in body.inner_text() and "1 of 3 times through" in body.inner_text(), "#8834 one time through, round again")
    for n in (2, 3):
        through(52)
        through(40)
    check("Done, 3 of 3" in body.inner_text() and not key_labels(), "#8834 done at three, no numbers on keys", key_labels())
    page.get_by_test_id("scale-restart").click()
    page.wait_for_timeout(200)
    check("Right hand" in body.inner_text() and set(key_labels().values()) == {"1"}, "#5634 Restart after done: right hand again", key_labels())

    page.get_by_role("button", name="melodic").click()
    page.wait_for_timeout(200)
    names = [t.split()[0] for t in notes.all_inner_texts()]
    check(names[12] == "C#" and names[13] == "D#" and names[15] == "D" and names[16] == "C", "melodic up raised, down natural", names)
    check(finger_list() == mirrored(RH_UP), "melodic RH numbers", finger_list())

    page.get_by_role("button", name="harmonic").click()
    page.wait_for_timeout(200)
    names = [t.split()[0] for t in notes.all_inner_texts()]
    check(names[13] == "D#" and names[15] == "D#", "harmonic keeps the raised seventh", names)

    page.get_by_test_id("octaves-1").click()
    page.wait_for_timeout(200)
    check(notes.count() == 15 and "one octave" in body.inner_text(), "#6294 one octave: 15 notes", notes.count())
    check(finger_list() == mirrored([1, 2, 3, 1, 2, 3, 4, 5]), "#6294 one octave has its own fingering", finger_list())

    open_item("G major scale")
    page.get_by_test_id("octaves-1").click()
    page.wait_for_timeout(200)
    check("JP-TEST" not in body.inner_text() and "Standard fingering" in body.inner_text(), "#6294 JP's two-octave fingering is not shown on one octave")
    page.get_by_test_id("octaves-2").click()
    page.wait_for_timeout(200)
    check("JP-TEST 123 1234" in body.inner_text(), "JP's written fingering shows")
    check("Standard fingering" not in body.inner_text() and fingers.count() == 0, "no numbers beside JP's")
    check(not key_labels(), "#5634 no numbers on keys beside JP's", key_labels())

    open_item("E minor arpeggio")
    check("one octave" in body.inner_text() and notes.count() == 7, "arpeggio stays one octave", notes.count())
    check(fingers.count() == 0, "arpeggio has no numbers")
    browser.close()

print("ALL PASS" if not FAILS else f"FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
