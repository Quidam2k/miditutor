"""#8543: taps reach the list and the scores reach each computer, whatever is away, torn or changed meanwhile."""
import hashlib
import json
import os
import random
import stat
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
import score_sync  # noqa: E402
from score_notes import FINGER, TIE, Sheet, notes_hash, with_marks  # noqa: E402
from score_sync import Away, Folder, Mac, Shell, Sync, shadow  # noqa: E402
from test_score_master import A1, A2, marks, opened, score  # noqa: E402

BASH = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else "/bin/bash"
PLAIN = score("A4q A4q C5h")


def shims(folder: Path) -> Path:
    """The Mac's own md5 and stat, by what this computer has."""
    folder.mkdir(exist_ok=True)
    for name, body in {"md5": 'md5sum < "$2" | cut -d" " -f1', "stat": 'shift 2; exec /usr/bin/stat -c "%s %.9Y %n" "$@"',
                       "curl": 'cat "$HOME/state.json" 2>/dev/null'}.items():
        (folder / name).write_bytes(f"#!/bin/sh\n{body}\n".encode())
        (folder / name).chmod(0o755)
    return folder


class App:
    """The app on one computer: writes tap files, and knows only what is in its own folder."""

    def __init__(self, root: Path, name: str):
        self.root, self.name, self.counter = root, name, 0

    def on_screen(self, piece="p"):
        data = (self.root / f"{piece}.musicxml").read_bytes()
        file = self.root / "master" / f"{piece}.{hashlib.sha256(data).hexdigest()[:16]}.json"
        return data, json.loads(file.read_text()) if file.exists() else {"master": "", "number": 0, "got": [], "waiting": [], "crossed": []}

    def tap(self, key, value, kind=FINGER, made=None, piece="p") -> str:
        data, manifest = self.on_screen(piece)
        self.counter += 1
        id = f"{self.name}-{self.counter}"
        bar, staff, onset, midi = key.split("/")
        (self.root / "edits").mkdir(exist_ok=True)
        (self.root / "edits" / f"{self.counter:08d}-{id}.json").write_text(json.dumps({
            "id": id, "piece": piece, "device": self.name, "counter": self.counter, "made": int((made or time.time()) * 1000),
            "master": manifest["master"], "seen": manifest["number"], "notes": notes_hash(data),
            "marks": [{"id": f"{id}/0", "kind": kind, "value": value, "measure": int(bar), "staff": int(staff), "onset": float(onset), "midi": int(midi)}]}))
        return f"{id}/0"

    def sees(self, piece="p") -> dict:
        return marks(self.on_screen(piece)[0])


class Setup:
    def __init__(self, tmp: Path, over_ssh: bool):
        self.home, self.said = tmp / "home", []
        self.mac_dir, self.pc_dir, self.lib_dir = self.home / "MidiTutor Pieces", tmp / "pc", tmp / "library"
        for d in (self.mac_dir, self.pc_dir, self.lib_dir):
            d.mkdir(parents=True)
            (d / "p.musicxml").write_bytes(PLAIN)
        self.shell = None
        if over_ssh:
            self.token = self.home / "Library/Application Support/MidiTutor/api-token"
            self.token.parent.mkdir(parents=True)
            self.token.write_text("t")
            self.shell = Shell([BASH, "-c", f"export HOME='{self.home.as_posix()}' PATH=\"$(cygpath -u '{shims(tmp / 'bin').as_posix()}' 2>/dev/null || echo '{(tmp / 'bin').as_posix()}'):$PATH\"; exec sh"])
        self.mac = Mac("mac", self.shell) if over_ssh else Folder("mac", self.mac_dir)
        self.boxes = [self.mac, Folder("pc", self.pc_dir), Folder("library", self.lib_dir, read_only=True)]
        self.master = opened(tmp / "list.db")
        self.master.start("p", PLAIN, "mac")
        self.restart()
        self.on_mac, self.on_pc = App(self.mac_dir, "mac"), App(self.pc_dir, "pc")

    def restart(self):
        self.sync = Sync(self.master, self.boxes, self.said.append)

    def end(self):
        if self.shell:
            self.shell.close()
        self.master.db.close()
        (self.lib_dir / "p.musicxml").chmod(stat.S_IREAD | stat.S_IWRITE)


@pytest.fixture(params=[False, True], ids=["folder", "ssh"])
def s(request, tmp_path):
    made = Setup(tmp_path, request.param)
    yield made
    made.end()


@pytest.fixture
def f(tmp_path):
    made = Setup(tmp_path, False)
    yield made
    made.end()


def test_a_tap_on_the_mac_is_everywhere_after_one_round(s):
    s.sync.round()
    assert all((d / "p.musicxml").read_bytes() == PLAIN for d in (s.mac_dir, s.pc_dir, s.lib_dir))
    id = s.on_mac.tap(A2, "3")
    assert s.sync.round() == {"mac": True, "pc": True, "library": True}
    want = {f"{A2} finger": "3"}
    assert s.on_mac.sees() == s.on_pc.sees() == marks((s.lib_dir / "p.musicxml").read_bytes()) == want
    assert id in s.on_mac.on_screen()[1]["got"] and id in s.on_pc.on_screen()[1]["got"]
    # The score it replaced is kept, and its manifest stays for a screen that still shows it.
    kept = list((s.mac_dir / "master" / "before").glob("p.*.musicxml"))
    assert [k.read_bytes() for k in kept] == [PLAIN]
    assert len(list((s.mac_dir / "master").glob("p.*.json"))) == 2
    assert not list((s.mac_dir / "master").glob(".new-*"))
    # Nothing more to do: nothing is written again.
    before = {p: p.stat().st_mtime_ns for p in s.mac_dir.rglob("*") if p.is_file()}
    s.sync.round()
    assert {p: p.stat().st_mtime_ns for p in s.mac_dir.rglob("*") if p.is_file()} == before


def test_a_mark_taken_away_goes_everywhere_too(s):
    s.sync.round()
    s.on_pc.tap(A2, "hold", TIE)
    s.sync.round()
    s.on_mac.tap(A2, "", TIE)
    s.sync.round()
    assert s.on_mac.sees() == s.on_pc.sees() == {}


def test_a_score_we_did_not_build_is_left_alone_and_named(s):
    s.sync.round()
    his = with_marks(PLAIN, {(A1, FINGER): "5"})
    (s.mac_dir / "p.musicxml").write_bytes(his)
    s.on_pc.tap(A2, "3")
    s.sync.round()
    s.sync.round()
    assert (s.mac_dir / "p.musicxml").read_bytes() == his
    assert sum("isn't one we built" in line for line in s.said) == 1
    assert s.on_pc.sees() == {f"{A2} finger": "3"}
    assert s.sync.take_over("mac") == 0  # it has a mark the list lacks


def test_take_over_keeps_the_file_and_an_edit_made_on_it_finds_its_note(s):
    repaired = score("A4q A4q D5h")
    (s.lib_dir / "p.musicxml").write_bytes(repaired)
    s.sync.round()
    assert (s.lib_dir / "p.musicxml").read_bytes() == repaired
    assert s.sync.take_over("library") == 1
    s.sync.round()
    assert (s.lib_dir / "p.musicxml").read_bytes() == PLAIN
    assert s.master.data("p", notes_hash(repaired)) == repaired
    assert [k.read_bytes() for k in (s.lib_dir / "master" / "before").glob("*")] == [repaired]


def test_a_score_that_changes_while_ours_is_on_its_way_stays(s):
    s.sync.round()
    his = with_marks(PLAIN, {(A1, FINGER): "5"})
    with pytest.raises(score_sync.Changed):
        s.mac.swap("p.musicxml", score("A4q"), his)
    assert (s.mac_dir / "p.musicxml").read_bytes() == PLAIN
    with pytest.raises(score_sync.Changed):
        s.mac.swap("p.musicxml", score("A4q"), None)
    assert not list((s.mac_dir / "master").glob(".new-*"))


def test_names_with_spaces_and_quotes(s):
    name = "Spin the Wheel's $end (intermediate)"
    (s.mac_dir / f"{name}.musicxml").write_bytes(PLAIN)
    s.sync.round()
    s.on_mac.tap(A1, "4", piece=name)
    s.sync.round()
    assert s.on_mac.sees(name) == s.on_pc.sees(name) == {f"{A1} finger": "4"}


def test_nothing_moves_while_he_plays(tmp_path):
    s = Setup(tmp_path, True)
    try:
        s.sync.round()
        s.on_pc.tap(A2, "3")
        (s.home / "state.json").write_text(json.dumps({"lastNoteAt": int(time.time() * 1000) - 5000}))
        s.sync.round()
        assert s.master.settle("p").marks == {(A2, FINGER): "3"}  # taken in all the same
        assert s.on_mac.sees() == s.on_pc.sees() == {}
        (s.home / "state.json").write_text(json.dumps({"lastNoteAt": int(time.time() * 1000) - 90_000}))
        s.sync.round()
        assert s.on_mac.sees() == s.on_pc.sees() == {f"{A2} finger": "3"}
    finally:
        s.end()


def test_a_box_that_is_away_holds_up_no_other_and_catches_up(f):
    f.sync.round()
    real, f.boxes[0].look = f.mac.look, lambda: (_ for _ in ()).throw(Away("no answer"))
    f.on_mac.tap(A1, "1")
    f.on_pc.tap(A2, "2")
    assert f.sync.round() == {"mac": False, "pc": True, "library": True}
    f.sync.round()
    assert f.on_pc.sees() == {f"{A2} finger": "2"} and sum("not reached" in line for line in f.said) == 1
    f.boxes[0].look = real
    f.sync.round()
    f.sync.round()
    assert f.on_mac.sees() == f.on_pc.sees() == {f"{A1} finger": "1", f"{A2} finger": "2"}


def test_a_connection_that_dies_is_away_and_the_next_call_connects_again(tmp_path):
    s = Setup(tmp_path, True)
    try:
        s.mac.look()
        s.shell.process.kill()
        s.shell.process.wait()
        assert "p.musicxml" in s.mac.look()
        with pytest.raises(Away):
            s.shell.run("sleep 5", timeout=0.5)
        with pytest.raises(Away):
            s.shell.run("kill -9 $$; sleep 1")
        assert "p.musicxml" in s.mac.look()
    finally:
        s.end()


def test_a_torn_tap_file_is_named_and_holds_nothing_up(f):
    f.sync.round()
    f.on_mac.tap(A1, "1")
    (f.mac_dir / "edits" / "00000009-torn.json").write_bytes(b'{"id": "x", "pie\xff')
    f.sync.round()
    f.sync.round()
    assert f.on_pc.sees() == {f"{A1} finger": "1"}
    assert sum("can't take in" in line for line in f.said) == 1


def test_a_new_piece_and_a_new_version_and_a_mix(f):
    f.sync.round()
    f.on_mac.tap(A2, "3")
    (f.mac_dir / "new.musicxml").write_bytes(score("C5q2"))
    (f.mac_dir / "p-my-mix.musicxml").write_bytes(PLAIN)
    (f.mac_dir / "mixed.musicxml").write_bytes(PLAIN)
    (f.mac_dir / "mixes.json").write_text(json.dumps({"p": {"file": "mixed.musicxml"}}))
    (f.mac_dir / "incoming").mkdir()
    (f.mac_dir / "incoming" / "p.1700000000000.musicxml").write_bytes(score("A4q A4q D5h"))
    f.sync.round()
    f.sync.round()
    assert f.master.pieces() == ["new", "p"]
    assert f.on_pc.sees("new") == {"1/1/0/72 finger": "2"} and f.on_pc.sees() == {f"{A2} finger": "3"}
    assert notes_hash((f.pc_dir / "p.musicxml").read_bytes()) == notes_hash(score("A4q A4q D5h"))
    assert not list((f.mac_dir / "incoming").iterdir())
    # One that would lose his mark is kept for us, and he keeps the score he has.
    (f.mac_dir / "incoming" / "p.1700000000001.musicxml").write_bytes(score("E5q"))
    f.sync.round()
    assert f.on_mac.sees() == {f"{A2} finger": "3"} and any("waits for us" in line for line in f.said)
    assert f.master.data("p", notes_hash(score("E5q"))) == score("E5q")


def test_the_library_is_read_only_and_confirmed_lines_stand(f):
    log = f.lib_dir / "review" / "p.events.jsonl"
    log.parent.mkdir()
    log.write_text('{"kind":"confirm_system"}')  # no line end: the next line must not run into it
    f.sync.round()
    f.on_mac.tap(A2, "3")
    f.sync.round()
    built = (f.lib_dir / "p.musicxml").read_bytes()
    with pytest.raises(PermissionError):
        (f.lib_dir / "p.musicxml").write_bytes(b"")
    last = json.loads(log.read_text().splitlines()[-1])
    assert (last["kind"], last["before"], last["after"]) == ("fingered", hashlib.sha256(PLAIN).hexdigest(), hashlib.sha256(built).hexdigest())
    assert len(log.read_text().splitlines()) == 2


def test_he_is_told_when_two_edits_crossed_and_ok_settles_it(f):
    f.sync.round()
    f.on_pc.tap(A1, "2", made=time.time() - 100)
    f.on_mac.tap(A1, "3")
    f.sync.round()
    crossed = f.on_pc.on_screen()[1]["crossed"]
    assert [(c["measure"], c["kept"], c["other"]) for c in crossed] == [(1, {"value": "3", "device": "mac"}, {"value": "2", "device": "pc"})]
    f.on_pc.tap(A1, "3")
    f.sync.round()
    assert f.on_mac.on_screen()[1]["crossed"] == [] and f.on_mac.sees() == {f"{A1} finger": "3"}


@pytest.mark.parametrize("seed", range(25))
def test_any_order_of_taps_rounds_outages_and_restarts_ends_the_same_everywhere(tmp_path, seed):
    roll, s = random.Random(seed), Setup(tmp_path, False)
    try:
        s.sync.round()
        all_ids, away = [], set()
        for box in s.boxes[:2]:
            real = box.look
            box.look = lambda box=box, real=real: real() if box.name not in away else (_ for _ in ()).throw(Away("off"))
        for _ in range(25):
            step = roll.choice(["tap"] * 4 + ["round"] * 4 + ["away", "restart", "die"])
            if step == "tap":
                kind = roll.choice([FINGER, TIE])
                all_ids.append(roll.choice([s.on_mac, s.on_pc]).tap(roll.choice([A1, A2]), roll.choice(["", "1", "2"] if kind == FINGER else ["", "hold"]), kind))
            elif step == "round":
                s.sync.round()
            elif step == "away":
                away ^= {roll.choice(["mac", "pc"])}
            elif step == "restart":
                s.restart()
            else:  # it stops between the manifest and the score
                real = Folder.swap
                Folder.swap = lambda *a: (_ for _ in ()).throw(OSError("stopped"))
                try:
                    s.sync.round()
                finally:
                    Folder.swap = real
                s.restart()
        away.clear()
        s.sync.round()
        s.sync.round()
        got = s.master.settle("p")
        standing = {e["id"] for e in got.standing.values()}
        assert standing | set(got.replaced) | set(got.waiting) == set(all_ids) and not got.waiting
        assert s.on_mac.sees() == s.on_pc.sees() == {f"{k} {kind}": v for (k, kind), v in got.marks.items()}
        assert set(all_ids) <= set(s.on_mac.on_screen()[1]["got"])
    finally:
        s.end()


def test_shadow_only_reads_and_takes_in_what_the_old_app_writes(s, tmp_path):
    before = {p: p.read_bytes() for p in s.mac_dir.rglob("*") if p.is_file()}
    said, out = [], tmp_path / "out"
    list2 = opened(tmp_path / "shadow.db")
    assert shadow(list2, s.mac, out, said.append) == 0
    his = with_marks(PLAIN, {(A1, FINGER): "5", (A2, TIE): "hold"})
    (s.mac_dir / "p.musicxml").write_bytes(his)
    assert shadow(list2, s.mac, out, said.append) == 0
    assert "1 new, 0 edits" in said[0] and "0 new, 2 edits taken in, 0 wrong" in said[1]
    assert Sheet((out / "p.musicxml").read_bytes()).marks() == Sheet(his).marks()
    assert {p for p in s.mac_dir.rglob("*") if p.is_file()} == set(before)
    list2.db.close()
