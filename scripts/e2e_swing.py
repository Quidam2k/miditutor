"""#8586 end-to-end check of swing against a RUNNING test copy. NOT RUN YET (12/23).

Same recipe as e2e_outward.py (hidden, muted copy; MIDITUTOR_URL, MIDITUTOR_TOKEN_FILE, MIDITUTOR_CDP).
Five made-up bars of eighths at a marked 100, once with a swing mark and once without. Even playing of the marked
piece brings up one line, once that day; swung playing doesn't; Straight brings back even eighths everywhere and
says nothing; the piece with no mark behaves as before. Still to add when it first runs: Keep going's cursor.

    e2e_swing.py                        the above
    e2e_swing.py record FILE            the piece with no mark, on whichever version runs: Play it for me, two times
                                        through, a loop and Keep going, each with the same playing; what came of it goes in FILE
    e2e_swing.py compare BEFORE AFTER   no app needed: the same notes for as long, and the same follow, lap, pass and
                                        keep events (Jarvis, row 19854)

BEFORE comes from a build without swing (Solace's own out/ of 12/22, master before this branch), AFTER from this
branch. Each on a fresh --user-data-dir.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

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


def play(share: float, bars: int = 5, wrong: int = -1, start: float | None = None) -> None:
    """The first `bars` bars once, in time, each off-beat eighth `share` of the way through its beat. `wrong`: a wrong
    key just before that note. `start`: when, by time.time()."""
    start = start or time.time() + 0.3
    for i in range(bars * 8):
        beat = i // 2 + (share if i % 2 else 0)
        for at, key in ([(beat - 0.2, 61)] if i == wrong else []) + [(beat, NOTES[i % 8][1])]:
            time.sleep(max(0, start + at * 60 / BPM - time.time()))
            send("noteon", key)
            send("noteoff", key)


def events(seq: int, kind: str) -> list[dict]:
    return [e.get("data", e) for e in tc.request("GET", f"/events?since={seq}&limit=5000")["events"] if e.get("kind") == kind]


KINDS = ("follow", "lap", "pass", "keep")
# How long he took, so never twice the same: only roughly equal. startMs is a time of day.
TIMED = {("lap", "ms"), ("lap", "bpm"), ("pass", "ms"), ("pass", "bpm"), ("keep", "startMs")}


def wait_event(seq: int, kind: str, good, seconds: float) -> dict:
    end = time.time() + seconds
    while time.time() < end:
        if found := next((e for e in events(seq, kind) if good(e)), None):
            return found
        time.sleep(0.05)
    sys.exit(f"no such {kind} event within {seconds} s")


def record(page, out: Path) -> None:
    by = page.get_by_test_id
    seq = tc.state()["eventSeq"]
    tc.load_piece("No swing mark (e2e)", score(False))
    wait_piece(seq)
    seq = tc.state()["eventSeq"]
    page.evaluate("window.__playLog = []")
    by("watch").click()
    wait_event(seq, "watch", lambda e: e.get("on") is False, 60)
    sounds = page.evaluate("window.__playLog")

    seq = tc.state()["eventSeq"]
    play(0.5)
    time.sleep(6)
    play(2 / 3, wrong=11)
    time.sleep(6)
    tc.request("POST", "/loop", {"firstBar": 1, "lastBar": 2})
    time.sleep(1)
    for share, wrong in ((0.5, -1), (2 / 3, 5), (0.5, -1)):
        play(share, 2, wrong)
    time.sleep(3)
    by("keep-bpm").fill(str(BPM))
    by("keep-bpm").blur()
    by("keep-going").click()
    start = wait_event(seq, "keep", lambda e: e.get("on") is True, 15)["startMs"] / 1000
    play(0.5, 2, start=start + 0.06)
    wait_event(seq, "keep", lambda e: e.get("lap") == 2, 30)  # the second lap without a note
    by("keep-going").click()
    time.sleep(1)
    kept = [{k: v for k, v in e.items() if k not in ("seq", "timestamp")}
            for e in tc.request("GET", f"/events?since={seq}&limit=2000")["events"] if e.get("kind") in (*KINDS, "swing")]
    out.write_text(json.dumps({"sounds": sounds, "events": kept}, indent=1), encoding="utf-8")
    print(f"{out}: {len(sounds)} sounds, " + ", ".join(f"{sum(e['kind'] == k for e in kept)} {k}" for k in KINDS))


def same(kind: str, field: str, a, b) -> bool:
    if (kind, field) not in TIMED or a is None or b is None:
        return a == b
    return field == "startMs" or abs(a - b) <= 0.05 * max(a, b)


def compare(before: Path, after: Path) -> None:
    was, now = (json.loads(f.read_text(encoding="utf-8")) for f in (before, after))
    check(len(was["sounds"]) == 40, "all 40 notes were heard before", len(was["sounds"]))
    check([(s["notes"], round(s["duration"], 4)) for s in was["sounds"]] == [(s["notes"], round(s["duration"], 4)) for s in now["sounds"]],
          "Play it for me: the same notes, as long", (was["sounds"][:4], now["sounds"][:4]))
    check(not any(e["kind"] == "swing" for e in now["events"]), "nothing about swing in the log")
    for kind in KINDS:
        a, b = ([e for e in run["events"] if e["kind"] == kind] for run in (was, now))
        check(bool(a) and len(a) == len(b), f"{kind}: as many events", (len(a), len(b)))
        wrong = [(n, f, x.get(f, "-"), y.get(f, "-")) for n, (x, y) in enumerate(zip(a, b)) for f in sorted(x.keys() | y.keys())
                 if (f in x) != (f in y) or not same(kind, f, x[f], y[f])]
        check(not wrong, f"{kind}: the same fields with the same values", wrong[:5])


def main(argv: list[str]) -> int:
    if argv[:1] == ["compare"]:
        compare(Path(argv[1]), Path(argv[2]))
        print("FAILED: " + ", ".join(FAILS) if FAILS else "ALL PASS")
        return 1 if FAILS else 0
    from playwright.sync_api import sync_playwright

    if argv[:1] == ["record"]:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(os.environ["MIDITUTOR_CDP"])
            record(next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url), Path(argv[1]))
        return 0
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
    sys.exit(main(sys.argv[1:]))
