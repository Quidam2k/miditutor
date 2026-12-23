"""#8543, proof e: his fingers and ties through the real app, the list and back, on a scratch folder.

    e2e_score_list.py [MidiTutor.exe [BEFORE.exe]]     default: out/MidiTutor-win32-x64/MidiTutor.exe of this checkout

BEFORE.exe is a build from before the list: with it, going back to that version is tried too.

Starts its own hidden, muted copy (own folder, own port), plays Solace's part itself (scripts/score_sync.py on that
folder), and stops only the copy it started. It touches no real score. Exit 0 = all passed.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "tests")]
from score_master import Master  # noqa: E402
from score_notes import FINGER, TIE, Sheet, with_marks  # noqa: E402
from score_sync import Folder, Sync  # noqa: E402

PORT, DEBUG = 47813, 9353
PIECE = "listtest"
HEADS = "':not([data-testid=mini-staff] *).vf-notehead'"  # the score's own notes, as JavaScript
FAILS: list[str] = []


def check(ok, label: str, detail="") -> None:
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else f"  {detail}"), flush=True)
    if not ok:
        FAILS.append(label)


def until(test, seconds: float = 15) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if test():
            return True
        time.sleep(0.2)
    return False


def digits_on(page) -> list[str]:
    """The digits over the notes, left to right (the bars' own numbers left out)."""
    return page.evaluate("""(HEADS) => {
      const heads = [...document.querySelectorAll(HEADS)].map((h) => h.getBoundingClientRect()).filter((r) => r.width > 0);
      return [...document.querySelectorAll('[data-testid=score-panel] svg text')].filter((t) => /^[1-5]$/.test(t.textContent.trim()))
        .map((t) => ({ d: t.textContent.trim(), r: t.getBoundingClientRect() }))
        .filter(({ r }) => heads.some((h) => Math.abs((h.left + h.right) / 2 - (r.left + r.right) / 2) < 7))
        .sort((a, b) => a.r.left - b.r.left).map((x) => x.d);
    }""", HEADS[1:-1])


def pick_note(page, nth: int) -> None:
    """Click the nth note, left to right: the picker opens."""
    page.evaluate("""([k, HEADS]) => { const hs = [...document.querySelectorAll(HEADS)].filter((e) => e.getBoundingClientRect().width > 0)
          .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
        const r = hs[k].getBoundingClientRect();
        hs[k].dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 })); }""", [nth, HEADS[1:-1]])
    page.wait_for_selector("[data-testid=finger-picker]", timeout=5000)


def a_score(title: str) -> bytes:
    bars = []
    for i, steps in enumerate(("CDEF", "GAGF", "EDCD", "EFGA"), 1):
        top = ('<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>'
               '<clef><sign>G</sign><line>2</line></clef></attributes>') if i == 1 else ""
        notes = "".join(f"<note><pitch><step>{s}</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type>"
                        "<staff>1</staff></note>" for s in steps)
        bars.append(f'<measure number="{i}">{top}{notes}</measure>')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<score-partwise version="4.0"><work><work-title>' + title + "</work-title></work>"
            '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1">' + "".join(bars)
            + "</part></score-partwise>\n").encode()


class App:
    def __init__(self, exe: Path, home: Path):
        self.pieces, self.data = home / "pieces", home / "ud"
        self.token = self.data / "api-token"
        env = {**os.environ, "MIDITUTOR_PIECES_DIR": str(self.pieces), "MIDITUTOR_ALLOW_INJECT": "1", "MIDITUTOR_HIDDEN": "1",
               "MIDITUTOR_PORT": str(PORT), "MIDITUTOR_AUTO_INVITE": "0", "MIDITUTOR_PANTHEON_URL": ""}
        self.log = (home / "app.log").open("ab")
        self.process = subprocess.Popen(
            [str(exe), "--mute-audio", f"--user-data-dir={self.data}", f"--remote-debugging-port={DEBUG}"],
            env=env, stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log, creationflags=0x08000000 if os.name == "nt" else 0)

    def stop(self) -> None:
        subprocess.run(["taskkill", "/PID", str(self.process.pid), "/T", "/F"], capture_output=True)
        self.process.wait(20)
        self.log.close()


def main() -> int:
    from playwright.sync_api import sync_playwright
    exe = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "out" / "MidiTutor-win32-x64" / "MidiTutor.exe"
    before = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        home = Path(tmp)
        pieces, file = home / "pieces", home / "pieces" / f"{PIECE}.musicxml"
        pieces.mkdir()
        (home / "ud").mkdir()
        file.write_bytes(with_marks(a_score("List Test"), {("4/1/3/69", FINGER): "5"}))
        (pieces / "other.musicxml").write_bytes(a_score("Other"))
        # An edit the old way of saving left waiting.
        (home / "ud" / "unsaved-edits.json").write_text(json.dumps([{"stem": "other", "measure": 1, "staff": 1, "onset": 0, "midi": 60, "digit": "4",
                                                                      "at": int(time.time() * 1000), "mtimeMs": (pieces / "other.musicxml").stat().st_mtime_ns / 1e6, "tries": 0}]))
        master = Master(home / "list.db", new=True)
        apps = [App(exe, home)]
        try:
            os.environ.update(MIDITUTOR_URL=f"http://127.0.0.1:{PORT}", MIDITUTOR_TOKEN_FILE=str(apps[0].token))
            if not until(apps[0].token.is_file, 40):
                sys.exit(f"the app did not start: {(home / 'app.log').read_text(errors='replace')[-600:]}")
            with sync_playwright() as p:
                scenes(p, home, master, file, apps, before)
        finally:
            apps[-1].stop()
            master.db.close()
    print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
    return 1 if FAILS else 0


def the_page(p):
    for _ in range(60):
        try:
            return p.chromium.connect_over_cdp(f"http://127.0.0.1:{DEBUG}").contexts[0].pages[0]
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("the app has no window")


def scenes(p, home: Path, master: Master, file: Path, apps: list[App], before_exe: Path | None) -> None:
    from miditutor_mcp import tutor_client as tc
    pieces = file.parent
    said: list[str] = []
    sync = Sync(master, [Folder("mac", pieces)], said.append)
    page = the_page(p)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def in_file(path: Path = file) -> dict:
        for _ in range(20):  # Windows refuses for the moment the app swaps it
            try:
                return Sheet(path.read_bytes()).marks()
            except PermissionError:
                time.sleep(0.05)
        return Sheet(path.read_bytes()).marks()

    def on_screen() -> list[str]:
        return digits_on(page)

    def open_score() -> None:
        page.get_by_role("button", name="Score", exact=True).click()
        page.wait_for_selector("[data-testid=piece-select]", timeout=30000)
        page.wait_for_function("() => [...document.querySelectorAll('[data-testid=piece-select] option')].some((o) => /List Test/.test(o.text))", timeout=30000)
        select = page.get_by_test_id("piece-select")
        select.select_option(select.evaluate("(s) => [...s.options].find((o) => /List Test/.test(o.text)).value"))
        page.wait_for_function("() => document.querySelectorAll(" + HEADS + ").length === 16", timeout=30000)
        page.wait_for_timeout(800)

    def pick(nth: int) -> None:
        pick_note(page, nth)

    def tap(nth: int, digit: str) -> None:
        pick(nth)
        page.locator("[data-testid=finger-picker] button", has_text=digit).first.click()

    def taps() -> list[dict]:
        return [json.loads(f.read_text()) for f in sorted((pieces / "edits").glob("0*.json")) + sorted((pieces / "edits").glob("1*.json"))]

    def from_tablet(key: str, value: str, seen: int | None = None, made: int | None = None, kind: str = FINGER) -> None:
        bar, staff, onset, midi = key.split("/")
        from_tablet.count += 1
        n = from_tablet.count
        assert master.receive({"id": f"tablet{n}", "piece": PIECE, "notes": master.head(PIECE), "device": "tablet-1", "counter": n,
                               "made": made or int(time.time() * 1000), "master": master.ids[-1],
                               "seen": master.settle(PIECE).number if seen is None else seen,
                               "marks": [{"id": f"tablet{n}/0", "kind": kind, "value": value, "measure": int(bar), "staff": int(staff),
                                          "onset": float(onset), "midi": int(midi)}]}) == "stored"
    from_tablet.count = 0

    C1, D1, E1, F1 = "1/1/0/60", "1/1/1/62", "1/1/2/64", "1/1/3/65"
    A4 = ("4/1/3/69", FINGER)

    # 1. The old way, then the list arrives while the app is open.
    open_score()
    check(on_screen() == ["5"], "the 5 already in the score is on screen", on_screen())
    sync.round()
    check((pieces / "master").is_dir() and master.pieces() == [PIECE, "other"], "the first round takes in both pieces")
    check(until(lambda: len(taps()) == 1), "an edit the old way left unsaved becomes a tap", taps())
    sync.round()
    check(in_file(pieces / "other.musicxml") == {("1/1/0/60", FINGER): "4"}, "and is in the score after the next round", in_file(pieces / "other.musicxml"))
    check(not (home / "ud" / "unsaved-edits.json").exists(), "the old queue is empty and gone")
    page.wait_for_timeout(6000)

    # 2. A tap: on screen at once, on disk, and the app leaves the score file alone.
    before = file.read_bytes()
    tap(0, "3")
    check(until(lambda: on_screen() == ["3", "5"], 5), "his tap is on screen", on_screen())
    check(until(lambda: len(taps()) == 2, 5) and file.read_bytes() == before, "it is a file of its own; the score file is untouched")
    page.wait_for_timeout(3000)
    check(on_screen() == ["3", "5"], "and it stays on screen", on_screen())
    sync.round()
    check(in_file() == {(C1, FINGER): "3", A4: "5"}, "the next round puts it in the score", in_file())
    page.wait_for_timeout(8000)
    check(on_screen() == ["3", "5"], "still there once, after the new score came", on_screen())

    # 3. A change from another computer that leaves the file just as long.
    size = file.stat().st_size
    from_tablet(C1, "2")
    sync.round()
    check(file.stat().st_size == size, "3 to 2 leaves the score file just as long")
    check(until(lambda: on_screen() == ["2", "5"]), "the 2 from the tablet shows by itself", on_screen())

    # 4. Nothing moves while he plays.
    stop, played = threading.Event(), []

    def play() -> None:
        while not stop.is_set():
            played.append(tc.inject([48], "chord", 100))
            stop.wait(0.7)
    player = threading.Thread(target=play)
    player.start()
    try:
        page.wait_for_timeout(1000)
        from_tablet(D1, "4")
        sync.round()
        moved = False
        for _ in range(40):
            page.wait_for_timeout(300)
            moved = moved or on_screen() != ["2", "5"]
        check(not moved, "nothing changes on screen while he plays", (on_screen(), played[-1:]))
    finally:
        stop.set()
        player.join()
    check(until(lambda: on_screen() == ["2", "4", "5"]), "the next pause brings it", on_screen())

    # 5. Taking one away is a mark too, a repair in between or not.
    pick(1)
    page.locator("[data-testid=finger-picker] button", has_text="×").first.click()
    check(until(lambda: on_screen() == ["2", "5"], 5), "a finger taken away is gone from the screen", on_screen())
    page.wait_for_timeout(500)
    sync.round()
    work = master.get(PIECE).replace(b"<step>A</step>", b"<step>B</step>", 1)
    master.put(PIECE, work, "repair")
    sync.round()
    check(in_file() == {(C1, FINGER): "2", A4: "5"}, "gone from the score, also after a repair", in_file())
    page.wait_for_timeout(8000)
    check(on_screen() == ["2", "5"], "and it stays away on screen", on_screen())

    # 6. Two that crossed: one line, and Swap takes the other.
    tap(2, "1")
    page.wait_for_timeout(700)
    from_tablet(E1, "3", seen=0, made=1000)
    sync.round()
    line = page.get_by_test_id("edit-crossed")
    check(until(lambda: line.count() == 1), "two edits that crossed: he is told")
    if line.count():
        check("Bar 1: kept the 1" in line.inner_text() and "not the 3 from the tablet" in line.inner_text(), "in plain words", line.inner_text())
        line.get_by_role("button", name="Swap").click()
        check(until(lambda: on_screen() == ["2", "3", "5"], 5), "Swap shows the other", on_screen())
        page.wait_for_timeout(700)
        sync.round()
        check(in_file().get((E1, FINGER)) == "3", "and puts it in the score", in_file())
        check(until(lambda: line.count() == 0), "the line is gone")

    # 7. Taps and rounds at the same moment, over and over: the last word on each note stands, everywhere.
    roll, last = random.Random(8543), {}
    busy = threading.Event()

    def rounds() -> None:
        mine = Master(home / "list.db")
        other = Sync(mine, [Folder("mac", pieces)], said.append)
        while not busy.is_set():
            other.round()
            busy.wait(roll.random() * 0.4)
        mine.db.close()
    solace = threading.Thread(target=rounds)
    solace.start()
    try:
        for _ in range(25):
            nth, digit = roll.randrange(4, 8), roll.choice("12345")
            tap(nth, digit)
            last[nth] = digit
            page.wait_for_timeout(roll.randrange(60, 900))
    finally:
        page.wait_for_timeout(1500)
        busy.set()
        solace.join()
    sync.round()
    keys = [n.key for n in Sheet(file.read_bytes()).notes]
    want = {(keys[nth], FINGER): d for nth, d in last.items()}
    got = {at: v for at, v in in_file().items() if at[0].startswith("2/")}
    check(got == want, "25 taps during rounds: the last on each note is in the score", (got, want))
    digits = [v for _, v in sorted(in_file().items(), key=lambda x: keys.index(x[0][0]))]
    check(until(lambda: on_screen() == digits), "and on screen", (on_screen(), digits))
    s = master.settle(PIECE)
    ids = {m["id"] for t in taps() if t["piece"] == PIECE for m in t["marks"]}
    his = {r["id"] for r in master.db.execute("SELECT id FROM edits WHERE source = 'his' AND piece = ?", (PIECE,))}
    check(ids <= his and not s.waiting, "every tap is in the list, none waiting", (len(ids - his), s.waiting))

    # 8. The sync stops between the word on a score and the score itself: nothing changes yet, and his next tap counts.
    from_tablet(D1, "1")
    real = Folder.swap
    Folder.swap = lambda *_: (_ for _ in ()).throw(KeyboardInterrupt)
    try:
        sync.round()
    except KeyboardInterrupt:
        pass
    finally:
        Folder.swap = real
    page.wait_for_timeout(8000)
    check(on_screen() == digits, "a sync that stopped halfway changes nothing on screen", (on_screen(), digits))
    tap(2, "4")
    page.wait_for_timeout(1000)
    digits = ["2", "4", *digits[2:]]
    check(on_screen() == digits, "his next tap shows", (on_screen(), digits))
    sync = Sync(master, [Folder("mac", pieces)], said.append)
    sync.round()
    digits = ["2", "1", *digits[1:]]
    check(until(lambda: on_screen() == digits), "when it runs again, both are there", (on_screen(), digits))

    # 9. Solace is away: he sees his taps, also after the app starts afresh, and a line says so.
    tap(3, "2")
    page.wait_for_timeout(1000)
    page.reload()
    open_score()
    digits = [*digits[:3], "2", *digits[3:]]
    check(until(lambda: on_screen() == digits), "a tap Solace hasn't had is there after a reload", (on_screen(), digits))
    text = page.get_by_test_id("edit-lines")
    check(until(lambda: text.count() == 1 and "1 change saved on this" in text.inner_text(), 90), "and he is told where it is kept",
          text.inner_text() if text.count() else "no line")

    # 10. Going back: one more round takes in what was still here, and the score is an ordinary file with all of it.
    sync.round()
    check(in_file().get((F1, FINGER)) == "2" and in_file() == master.settle(PIECE).marks, "after a last round the plain file has every mark", in_file())
    check(not errors, "no errors in the app", errors[:3])
    bad = [line for line in said if "can't" in line or "left alone" in line]
    check(not bad, "nothing the sync couldn't do", bad)
    if before_exe:
        apps[-1].stop()
        apps.append(App(before_exe, home))
        page = the_page(p)
        open_score()
        check(until(lambda: on_screen() == digits, 5), "the version from before the list shows every mark", (on_screen(), digits))
        tap(3, "5")
        want = in_file() | {(F1, FINGER): "5"}
        check(until(lambda: in_file() == want), "and saves the next one in the score, as it did", (in_file(), want))


if __name__ == "__main__":
    sys.exit(main())
