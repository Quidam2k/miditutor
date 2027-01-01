"""#5514 end-to-end check: a loop that opens on the tail of a held chord shows that chord
on the keyboard (as "hold these"), without asking him to strike it.

Start a local app with no window, a spare port and a debug port (see e2e_backwards.py):
    MIDITUTOR_ALLOW_INJECT=1 MIDITUTOR_HIDDEN=1 MIDITUTOR_PORT=47811 <app> --remote-debugging-port=9347
then:
    MIDITUTOR_URL=http://127.0.0.1:47811 MIDITUTOR_CDP=http://127.0.0.1:9347 python scripts/e2e_tied_hint.py

The score is built here: bar 1 a C-E-G whole-note chord tied into bar 2 (a half), then
A4 B4; bar 3 four C5s. Loop bar 2: the keyboard outlines C4 E4 G4 while the cursor waits on
A4, clears once he plays on, and shows again when the lap wraps. Loop bar 3: nothing.
"""
from __future__ import annotations

import os
import sys
import time

from playwright.sync_api import sync_playwright

from e2e_backwards import FAILS, check, midi_of, screen, strike, tc, tid


def note(step: str, octave: int, kind: str, tie: str | None = None, chord: bool = False) -> str:
    dur = {"whole": 16, "half": 8, "quarter": 4}[kind]
    ties = f'<tie type="{tie}"/>' if tie else ""
    notations = f'<notations><tied type="{tie}"/></notations>' if tie else ""
    return (f"<note>{'<chord/>' if chord else ''}<pitch><step>{step}</step><octave>{octave}</octave></pitch>"
            f"<duration>{dur}</duration>{ties}<voice>1</voice><type>{kind}</type>{notations}</note>")


def chord(kind: str, tie: str) -> str:
    notes = [note(s, 4, kind, tie, chord=i > 0) for i, s in enumerate("CEG")]
    if tie == "start":  # #5562: fingered where the tie starts, 1-3-5
        notes = [n.replace("</notations>", f"<technical><fingering>{f}</fingering></technical></notations>")
                 for n, f in zip(notes, "135")]
    return "".join(notes)


SCORE = f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
<part id="P1">
<measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
<clef><sign>G</sign><line>2</line></clef></attributes>{chord("whole", "start")}</measure>
<measure number="2">{chord("half", "stop")}{note("A", 4, "quarter")}{note("B", 4, "quarter")}</measure>
<measure number="3">{note("C", 5, "quarter") * 4}</measure>
</part></score-partwise>"""


# #5568, Sorcerer's Apprentice bar 32: a left-hand B2-Eb3-G3 tied in from bar 1 under a
# right-hand G4 F4 Eb4 D4. He strikes the chord just after the G4 (strike() spaces keys 20 ms).
def lh(step: str, octave: int, kind: str, tie: str | None = None, chord: bool = False, alter: int = 0) -> str:
    alt = f"<alter>{alter}</alter>" if alter else ""
    return note(step, octave, kind, tie, chord).replace("<voice>1</voice>", "<voice>5</voice><staff>2</staff>").replace(
        f"<step>{step}</step>", f"<step>{step}</step>{alt}")


LH_CHORD = lambda kind, tie: lh("B", 2, kind, tie) + lh("E", 3, kind, tie, True, -1) + lh("G", 3, kind, tie, True)
REST = '<note><rest/><duration>{d}</duration><voice>{v}</voice><type>{t}</type>{s}</note>'
SCORE2 = f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
<part id="P1">
<measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>
<clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
{REST.format(d=16, v=1, t="whole", s="")}<backup><duration>16</duration></backup>{LH_CHORD("whole", "start")}</measure>
<measure number="2">{"".join(note(s_, 4, "quarter") for s_ in "GFED")}<backup><duration>16</duration></backup>
{LH_CHORD("quarter", "stop")}{REST.format(d=8, v=5, t="half", s="<staff>2</staff>")}{lh("G", 2, "quarter")}</measure>
</part></score-partwise>"""


# #11555: a right-hand C4 fingered 1 over a left-hand C3 fingered 5, both whole notes.
def fingered(step: str, octave: int, finger: str, staff: int) -> str:
    return (f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch><duration>16</duration>"
            f"<voice>{staff}</voice><type>whole</type><staff>{staff}</staff>"
            f"<notations><technical><fingering>{finger}</fingering></technical></notations></note>")


SCORE3 = f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
<part id="P1">
<measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>
<clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
{fingered("C", 4, "1", 1)}<backup><duration>16</duration></backup>{fingered("C", 3, "5", 2)}</measure>
</part></score-partwise>"""


def hand_numerals(page) -> dict[int, tuple[str, str, str]]:
    return dict(page.eval_on_selector_all(
        "[data-label]", "els => els.map(e => [+e.dataset.label, [e.dataset.hand, e.getAttribute('fill'),"
        " e.previousElementSibling?.dataset.shape ?? '']])"))


def hand_colour_check(page) -> None:
    """#9147: key numerals in the sheet's black; the badge is round for the right hand, square for the left."""
    tc.load_piece("Hands (e2e)", SCORE3)
    time.sleep(3)
    tc.request("POST", "/loop", {"firstBar": 1, "lastBar": 1})
    time.sleep(1)
    got = hand_numerals(page)
    check(got.get(60) == ["R", "#000000", "round"] and got.get(48) == ["L", "#000000", "square"],
          "#9147 score fingers black on the keys: right-hand 1 round badge, left-hand 5 square", got)
    page.screenshot(path="screengrab/e2e-hand-numerals.png")
    tc.request("DELETE", "/loop")


def mini(page):
    """(clefs right hand first, every key low to high), or None. One staff per hand (#11091)."""
    els = page.query_selector_all("[data-testid=mini-staff]")
    if not els:
        return None
    keys = sorted((k for el in els for k in el.get_attribute("data-keys").split()), key=lambda k: (k[-1], k))
    return "+".join(el.get_attribute("data-clefs") for el in els), " ".join(keys)


def durations(page) -> list[str]:
    return [el.get_attribute("data-durations") for el in page.query_selector_all("[data-testid=mini-staff]")]


def blue_marks(page) -> int:
    return page.eval_on_selector_all("[data-testid=played-overlay] ellipse", "els => els.filter(e => e.getAttribute('fill') === '#2563eb').length")


def restrike_check(page) -> None:
    tc.load_piece("Tied restrike (e2e)", SCORE2)
    time.sleep(3)
    tc.request("POST", "/loop", {"firstBar": 2, "lastBar": 2})
    time.sleep(1)
    check(mini(page) == ("treble", "g/4"), "#5624 mini staff: just the G4, treble", mini(page))
    clear_of_score(page, "treble")
    tid(page, "mini-staff-toggle").uncheck()
    time.sleep(0.3)
    check(mini(page) is None, "#5624 mini staff switches off", mini(page))
    tid(page, "mini-staff-toggle").check()
    time.sleep(0.3)
    since = tc.state().get("eventSeq", 0)
    strike([67, 47, 51, 55])  # G4, then the tied chord 20-60 ms later
    for _ in range(20):  # a hidden window paints lazily
        if blue_marks(page) >= 4:
            break
        time.sleep(0.1)
    check(blue_marks(page) == 4, "G4 plus the struck tied chord are blue", blue_marks(page))
    events = tc.request("GET", f"/events?since={since}")["events"]
    results = [e.get("result") for e in events if e.get("kind") == "follow"]
    check("stray" not in results and "wrong" not in results, "the chord is no graze", results)
    check(durations(page) == ["q", "hr"], "#11092 the F4 is a quarter; the left hand shows its half rest", durations(page))
    strike([65])
    time.sleep(0.15)
    strike([64])
    time.sleep(0.15)
    check(mini(page) == ("treble+bass", "g/2 d/4"), "#11091 both hands: a treble over the right, a bass over the left", mini(page))
    clear_of_score(page, "two-hand")
    boxes = [el.bounding_box() for el in page.query_selector_all("[data-testid=mini-staff]")]
    check(len(boxes) == 2 and boxes[1]["x"] + boxes[1]["width"] <= boxes[0]["x"] + 1,
          "#11091 two staves: the left hand's sits left of the right hand's, apart", boxes)
    check(durations(page) == ["q", "q"], "#11092 quarters drawn as quarters", durations(page))
    page.screenshot(path="screengrab/e2e-mini-staff-band.png")
    strike([62, 43])
    time.sleep(0.15)
    page.click('button:text-is("Left")')
    time.sleep(0.8)
    check(mini(page) == ("bass", "g/2"), "#5624 left hand only: the staff follows the hand switch", mini(page))
    page.click('button:text-is("Both")')
    time.sleep(0.8)
    time.sleep(0.4)
    chunk = [e for e in tc.request("GET", f"/events?since={since}")["events"] if e.get("kind") == "lap"]
    check(len(chunk) == 1, "lap wrapped", chunk)
    tc.request("DELETE", "/loop")


def clear_of_score(page, what: str) -> None:
    """#11089: the card sits in its own band above the keyboard, never over the music."""
    band = page.query_selector("[data-testid=mini-staff-band]").bounding_box()
    for el in page.query_selector_all("[data-testid=mini-staff]"):
        card = el.bounding_box()
        inside = card["y"] >= band["y"] - 0.5 and card["y"] + card["height"] <= band["y"] + band["height"] + 0.5
        check(inside and card["height"] > 20, f"#11089 {what} staff fits its band, clear of the score",
              (card, band))


def score_wheel_check(page) -> None:
    """#5630: with the switch off the wheel over a score note edits no finger; over a key it does."""
    tc.load_piece("Tied hint (e2e)", SCORE)
    time.sleep(2)
    def wheel_on_note() -> bool:
        # The first score notehead the mouse can really land on: the mini staff (#5624) draws
        # VexFlow noteheads too, a whole note's hollow middle isn't on the note, and a head can
        # sit under something else. Aim at the rim and hit-test it, as the mouse would.
        spot = page.evaluate("""() => {
            for (const h of document.querySelectorAll('.vf-notehead')) {
                if (h.closest('[data-testid=mini-staff]')) continue;
                const b = h.getBoundingClientRect();
                if (!(b.x > 40 && b.x < innerWidth - 60)) continue;
                const x = b.x + 1.5, y = b.y + b.height / 2;
                if (h.contains(document.elementFromPoint(x, y))) return [x, y];
            }
            return null;
        }""")
        if not spot:
            return False
        page.mouse.move(*spot)
        time.sleep(0.3)
        page.mouse.wheel(0, 120)
        time.sleep(0.15)
        return page.query_selector("[data-testid=finger-live]") is not None

    tid(page, "score-wheel-fingers").check()
    check(wheel_on_note(), "#5630 switch on: the wheel over a score note edits its finger")
    page.mouse.move(5, 5)
    time.sleep(0.8)  # the edit commits; this is the test's own piece
    tid(page, "score-wheel-fingers").uncheck()
    check(not wheel_on_note(), "#5630 switch off: the wheel over a score note edits no finger")
    page.mouse.move(5, 5)
    tc.request("POST", "/loop", {"firstBar": 1, "lastBar": 1})  # the cursor on the C-E-G chord
    time.sleep(0.8)
    # #11554: the cursor is on the fingered C-E-G; the keys carry the fingers, the mini staff only notes.
    digits = page.eval_on_selector_all("[data-testid=mini-staff] text", "els => els.map(e => e.textContent).filter(t => /^\\d+$/.test(t))")
    check(page.query_selector("[data-testid=mini-staff]") is not None and not digits and page.query_selector("[data-testid=mini-staff][data-fingers]") is None,
          "#11554 mini staff shows notes only, no finger numbers", digits)
    # (the wheel test above edited the C's finger; the E and G still carry theirs)
    check(page.query_selector("[data-label='64']") is not None, "#11554 the fingers are still on the keys")
    box = page.query_selector("[data-midi='60']").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] - 6)
    time.sleep(0.3)
    page.mouse.wheel(0, 120)
    time.sleep(0.1)
    check(page.query_selector("[data-testid=finger-live]") is not None, "#5630 switch off: the wheel over the key still edits the finger")
    page.mouse.move(5, 5)
    time.sleep(0.8)
    check(tid(page, "key-wheel-fingers").is_checked(), "#5630 'Wheel fingers on keyboard' is on by default")
    tid(page, "key-wheel-fingers").uncheck()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] - 6)
    time.sleep(0.3)
    page.mouse.wheel(0, 120)
    time.sleep(0.1)
    check(page.query_selector("[data-testid=finger-live]") is None, "#5630 keyboard switch off: the wheel over the key edits no finger")
    page.mouse.move(5, 5)
    tid(page, "score-wheel-fingers").check()
    check(wheel_on_note(), "#5630 keyboard switch off, score switch on: the score note still edits")
    page.mouse.move(5, 5)
    time.sleep(0.8)
    tid(page, "score-wheel-fingers").uncheck()
    tid(page, "key-wheel-fingers").check()
    time.sleep(0.8)
    tc.request("DELETE", "/loop")


def bar_numbers(page) -> list[str]:
    return page.eval_on_selector_all(".measure-number", "els => els.map(e => e.textContent.trim()).filter(Boolean)")


def bar_numbers_check(page) -> None:
    """#5657: Pages numbers every bar by default; the switch turns it back to line starts."""
    check(tid(page, "every-bar-numbers").count() == 0, "strip: no 'Number every bar' switch (it always numbers every bar)")
    page.click("[data-testid=layout-pages]")
    time.sleep(2)
    box = tid(page, "every-bar-numbers")
    check(box.is_checked(), "#5657 'Number every bar' is on by default")
    on = bar_numbers(page)
    check(on == ["2", "3"], "Pages numbers every bar after the first", on)
    box.uncheck()
    time.sleep(2)
    off = bar_numbers(page)
    check(len(off) < len(on), "off: fewer numbers", off)
    tid(page, "every-bar-numbers").check()
    page.click("[data-testid=layout-strip]")
    time.sleep(2)


def tied(page) -> list[int]:
    return sorted(int(v) for v in page.eval_on_selector_all("[data-tied]", "els => els.map(e => e.dataset.tied)"))


def tied_fingers(page) -> dict[int, str]:
    return dict(page.eval_on_selector_all("[data-tied-label]", "els => els.map(e => [+e.dataset.tiedLabel, e.textContent])"))


def main() -> int:
    for _ in range(60):
        try:
            if tc.state().get("rendererConnected"):
                break
        except tc.TutorUnavailable:
            pass
        time.sleep(1)
    else:
        sys.exit("app not reachable / renderer not connected")
    cdp = os.environ.get("MIDITUTOR_CDP") or sys.exit("set MIDITUTOR_CDP")

    tc.load_piece("Tied hint (e2e)", SCORE)
    time.sleep(3)
    with sync_playwright() as p:
        page = p.chromium.connect_over_cdp(cdp).contexts[0].pages[0]
        tc.request("POST", "/loop", {"firstBar": 2, "lastBar": 2})
        time.sleep(1)
        s = screen()
        check([midi_of(n) for n in s.get("remaining", [])] == [69], "loop bar 2 waits on A4, not the tied chord", s.get("remaining"))
        check(tied(page) == [60, 64, 67], "keyboard shows the held-over C E G", tied(page))
        strike([69])
        time.sleep(0.4)
        check(tied(page) == [], "played on: the hint clears", tied(page))
        strike([71])
        time.sleep(0.6)
        check(screen()["loop"]["lap"] == 2, "lap wrapped", screen()["loop"])
        check(tied(page) == [60, 64, 67], "next lap shows it again", tied(page))
        check(tied_fingers(page) == {60: "1", 64: "3", 67: "5"}, "#5562 the held keys show their fingers, faint", tied_fingers(page))
        tc.request("POST", "/loop", {"firstBar": 3, "lastBar": 3})
        time.sleep(1)
        check(tied(page) == [], "a bar with no tie shows nothing", tied(page))
        tc.request("DELETE", "/loop")
        restrike_check(page)
        hand_colour_check(page)
        score_wheel_check(page)
        bar_numbers_check(page)

    print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
