"""#8586 end-to-end check of swing against a RUNNING test copy. NOT RUN YET (12/23).

Same recipe as e2e_outward.py (hidden, muted copy; MIDITUTOR_URL, MIDITUTOR_TOKEN_FILE, MIDITUTOR_CDP).
Five made-up bars of eighths at a marked 100, once with a swing mark and once without. Even playing of the marked
piece brings up one line, once that day; swung playing doesn't; Straight brings back even eighths everywhere and
says nothing; the piece with no mark behaves as before. Still to add when it first runs: Keep going's cursor, and an unmarked
piece compared with the installed version (row 19854): the same __playLog, and the same fields on every follow, lap,
pass and keep event for the same playing.
"""
from __future__ import annotations

import os
import sys
import time

from e2e_backwards import FAILS, check, screen, send, tc
from e2e_outward import wait_piece

BPM = 100
NOTES = [("C", 60), ("D", 62), ("E", 64), ("F", 65), ("G", 67), ("F", 65), ("E", 64), ("D", 62)]
SWING = "<swing><first>2</first><second>1</second><swing-type>eighth</swing-type></swing>"


def score(swing: bool) -> str:
    attrs = ("<attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
             "<clef><sign>G</sign><line>2</line></clef></attributes>"
             f'<direction><direction-type><words>Medium</words></direction-type><sound tempo="{BPM}">'
             f'{SWING if swing else ""}</sound></direction>')
    notes = "".join(f"<note><pitch><step>{s}</step><octave>4</octave></pitch><duration>1</duration><type>eighth</type></note>"
                    for s, _ in NOTES)
    bars = "".join(f'<measure number="{n}">{attrs if n == 1 else ""}{notes}</measure>' for n in range(1, 6))
    return ('<?xml version="1.0"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>P</part-name>'
            f'</score-part></part-list><part id="P1">{bars}</part></score-partwise>')


def play(share: float) -> None:
    """The five bars once, in time, each off-beat eighth `share` of the way through its beat."""
    start = time.monotonic() + 0.3
    for i in range(40):
        beat = i // 2 + (share if i % 2 else 0)
        time.sleep(max(0, start + beat * 60 / BPM - time.monotonic()))
        send("noteon", NOTES[i % 8][1])
        send("noteoff", NOTES[i % 8][1])


def events(seq: int, kind: str) -> list[dict]:
    return [e.get("data", e) for e in tc.request("GET", f"/events?since={seq}&limit=5000")["events"] if e.get("kind") == kind]


def main() -> int:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
        page = next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)
        by = page.get_by_test_id
        page.evaluate("window.__adviceNoGap = true")

        def load(title: str, swing: bool) -> None:
            seq = tc.state()["eventSeq"]
            tc.load_piece(title, score(swing))
            wait_piece(seq)

        def run(share: float) -> tuple[list[dict], dict | None]:
            seq = tc.state()["eventSeq"]
            play(share)
            time.sleep(6)
            return events(seq, "swing"), screen().get("advice")

        def mode(value: str) -> None:
            by("practice-settings").click()
            by("swingMode").select_option(value)
            by("practice-settings").click()

        def watch() -> list[float]:
            """Play it for me: how long each of the first notes sounds, in beats."""
            page.evaluate("window.__playLog = []")
            seq = tc.state()["eventSeq"]
            by("watch").click()
            time.sleep(5)
            by("watch").click()
            bpm = next(e["bpm"] for e in events(seq, "watch") if e.get("on"))
            return [round(e["duration"] * bpm / 60, 2) for e in page.evaluate("window.__playLog")][:4]

        load("Swing (e2e)", True)
        check(watch() == [0.67, 0.33, 0.67, 0.33], "Play it for me swings a marked piece", watch())
        figures, advice = run(2 / 3)
        check(len(figures) == 1 and abs(figures[0]["share"] - 0.667) < 0.03, "a swung pass is logged with its figure", figures)
        check(advice is None, "and nothing is said", advice)
        figures, advice = run(0.5)
        check(bool(figures) and abs(figures[-1]["share"] - 0.5) < 0.03, "an even pass is logged", figures)
        check((advice or {}).get("text") == "Bars 1-5 came out even. This piece swings: long, short.", "and the line shows", advice)
        page.get_by_role("button", name="Close", exact=True).first.click()
        _, advice = run(0.5)
        check(advice is None, "only once that day", advice)

        load("Swing two (e2e)", True)
        mode("straight")
        check(watch() == [0.5] * 4, "Straight: Play it for me is even", watch())
        seq = tc.state()["eventSeq"]
        figures, advice = run(0.5)
        check(not figures and advice is None, "Straight: no figure, nothing said", (figures, advice))
        check(all("beat" not in e for e in events(seq, "follow")), "Straight: the log is as before")

        load("No swing mark (e2e)", False)
        check(watch() == [0.5] * 4, "no mark: Play it for me is even", watch())
        figures, advice = run(0.5)
        check(not figures and advice is None, "no mark: nothing said", (figures, advice))
        mode("swing")
        check(watch() == [0.67, 0.33, 0.67, 0.33], "set to Swing by hand", watch())
        mode("auto")
    print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL PASS")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
