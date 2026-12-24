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
from shadow_taps import differences  # noqa: E402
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


class Box(Folder):
    """The Mac without the ssh: with the log of its app too."""

    def log(self) -> bytes:
        return b"".join(day.read_bytes() for day in sorted((self.root.parent / score_sync.LOGS).iterdir()) or [self.root / "no log"])


class Setup:
    def __init__(self, tmp: Path, over_ssh: bool):
        self.home, self.said = tmp / "home", []
        self.mac_dir, self.pc_dir, self.lib_dir = self.home / "MidiTutor Pieces", tmp / "pc", tmp / "library"
        for d in (self.mac_dir, self.pc_dir, self.lib_dir):
            d.mkdir(parents=True)
            (d / "p.musicxml").write_bytes(PLAIN)
        self.shell, self.log = None, self.home / "Library/Application Support/MidiTutor/logs/2026-12-28.jsonl"
        self.log.parent.mkdir(parents=True)
        self.log.write_text('{"kind":"noteon","timestamp":1,"midi":60,"seq":1}\n')
        if over_ssh:
            self.token = self.home / "Library/Application Support/MidiTutor/api-token"
            self.token.write_text("t")
            self.shell = Shell([BASH, "-c", f"export HOME='{self.home.as_posix()}' PATH=\"$(cygpath -u '{shims(tmp / 'bin').as_posix()}' 2>/dev/null || echo '{(tmp / 'bin').as_posix()}'):$PATH\"; exec sh"])
        self.mac = Mac("mac", self.shell) if over_ssh else Box("mac", self.mac_dir)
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
    # Its notes may be a repair of ours: only when we looked, and asked twice is not looked.
    assert s.sync.take_over("library") == s.sync.take_over("library") == 0 and "a repair may be lost" in s.said[-1]
    assert s.sync.take_over("library", ("p",)) == 1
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


def test_an_encoding_nobody_knows_holds_nothing_up(f):
    f.sync.round()
    bad = PLAIN.replace(b'"UTF-8"', b'"klingon"')
    (f.mac_dir / "a.musicxml").write_bytes(bad)
    incoming(f, bad)
    f.on_mac.tap(A1, "1")
    assert all(f.sync.round().values())
    assert f.on_pc.sees() == {f"{A1} finger": "1"}
    assert any("a can't be taken in" in line for line in f.said)


def test_a_torn_tap_file_is_named_and_holds_nothing_up(f):
    f.sync.round()
    f.on_mac.tap(A1, "1")
    (f.mac_dir / "edits" / "00000009-torn.json").write_bytes(b'{"id": "x", "pie\xff')
    f.sync.round()
    f.sync.round()
    assert f.on_pc.sees() == {f"{A1} finger": "1"}
    assert sum("can't take in" in line for line in f.said) == 1


def incoming(f, data: bytes, at: int = 1) -> Path:
    file = f.mac_dir / "incoming" / f"p.{at}.musicxml"
    file.parent.mkdir(exist_ok=True)
    file.write_bytes(data)
    return file


def kept(root: Path) -> list[bytes]:
    return [p.read_bytes() for p in (root / "master" / "before").glob("*.musicxml")]


@pytest.mark.parametrize("bad", [b"", PLAIN[:400]], ids=["empty", "half"])
def test_a_score_that_cannot_be_read_is_named_and_holds_nothing_up(f, tmp_path, bad):
    f.sync.round()
    (f.mac_dir / "a.musicxml").write_bytes(bad)
    file = incoming(f, bad)
    f.on_mac.tap(A1, "1")
    f.sync.round()
    f.restart()
    f.sync.round()
    assert f.on_pc.sees() == {f"{A1} finger": "1"} and f.master.pieces() == ["p"]
    assert file.read_bytes() == bad  # still there for us
    assert any("a can't be taken in" in line for line in f.said) and any("p.1.musicxml can't be read" in line for line in f.said)
    list2, said = opened(tmp_path / "shadow.db"), []
    assert shadow(list2, f.mac, tmp_path / "out", said.append) == 1
    assert "2 scores, 1 new" in said[0] and list2.pieces() == ["p"]
    list2.db.close()


@pytest.mark.parametrize("notes", ["A4q A4q C5h", "A4q A4q D5h"], ids=["same notes", "corrected"])
def test_fingers_in_a_new_version_are_named_and_the_file_is_kept(f, notes):
    f.sync.round()
    f.on_mac.tap(A1, "3")
    f.sync.round()
    new = with_marks(score(notes), {(A1, FINGER): "4"})
    incoming(f, new)
    f.sync.round()
    assert f.on_mac.sees() == {f"{A1} finger": "3"}
    assert any(f"not taken from the new version: finger 4 at {A1}" in line for line in f.said)
    assert new in kept(f.mac_dir) and not list((f.mac_dir / "incoming").iterdir())


@pytest.mark.parametrize("notes", ["A4q A4q D5h", "E5q"], ids=["taken", "kept for us"])
def test_a_new_version_that_could_not_be_removed_is_not_taken_again(f, notes):
    f.sync.round()
    f.on_mac.tap(A2, "3")
    f.sync.round()
    file, remove = incoming(f, score(notes)), f.mac.remove
    f.mac.remove = lambda rels: (_ for _ in ()).throw(Away("gone"))
    f.sync.round()
    f.mac.remove = remove
    f.master.put("p", with_marks(score("A4q A4q E5h"), {}), "repair")
    f.restart()
    f.sync.round()
    assert not file.exists() and f.master.head("p") == notes_hash(score("A4q A4q E5h"))
    # The same notes sent once more are a new wish.
    incoming(f, score("A4q A4q D5h"), at=2)
    f.sync.round()
    assert f.master.head("p") == notes_hash(score("A4q A4q D5h"))


def test_he_starts_to_play_in_the_middle_of_a_round(f):
    for piece in "abc":
        f.master.start(piece, PLAIN, "x")
    f.sync.round()
    for piece in "abc":
        f.on_pc.tap(A1, "3", piece=piece)
    swap, done = f.mac.swap, []

    def one(rel, *rest):
        swap(rel, *rest)
        done.append(rel)
        f.mac.last_note = lambda: 0.5
    f.mac.swap = one
    f.sync.round()
    assert done == ["a.musicxml"]
    f.mac.last_note = lambda: 100.0
    f.mac.swap = swap
    f.sync.round()
    assert all(f.on_mac.sees(p) == f.on_pc.sees(p) == {f"{A1} finger": "3"} for p in "abc")


def test_a_file_that_changes_while_the_old_one_is_kept_stays(f):
    f.sync.round()
    f.on_mac.tap(A1, "1")
    pc, his = f.boxes[1], with_marks(PLAIN, {(A2, FINGER): "5"})
    write = pc.write

    def and_he_saves(rel, data):
        write(rel, data)
        if rel.startswith("master/before"):
            (f.pc_dir / "p.musicxml").write_bytes(his)
    pc.write = and_he_saves
    f.sync.round()
    assert (f.pc_dir / "p.musicxml").read_bytes() == his and not kept(f.pc_dir)


def test_a_file_that_cannot_be_replaced_is_named_and_the_others_go_on(f):
    for piece in "az":
        f.master.start(piece, PLAIN, "x")
    f.sync.round()
    for piece in "apz":
        f.on_mac.tap(A1, "3", piece=piece)
    pc = f.boxes[1]
    write = pc.write
    pc.write = lambda rel, data: (_ for _ in ()).throw(PermissionError(13, "in use")) if rel == "a.musicxml" else write(rel, data)
    f.sync.round()
    assert not any("can't be replaced" in line for line in f.said)  # once is only a clash
    for _ in range(score_sync.FAILED_ROUNDS):
        f.sync.round()
    assert f.on_pc.sees("a") == {} and f.on_pc.sees("p") == f.on_pc.sees("z") == {f"{A1} finger": "3"}
    assert sum("a can't be replaced there" in line for line in f.said) == 1
    assert len(kept(f.pc_dir)) == 2  # not one more for a in each round
    pc.write = write
    f.sync.round()
    assert f.on_pc.sees("a") == {f"{A1} finger": "3"}


def test_a_swap_that_never_goes_through_is_named(f):
    f.sync.round()
    f.on_pc.tap(A1, "1")
    f.mac.swap = lambda rel, *_: (_ for _ in ()).throw(score_sync.Changed(rel))
    for _ in range(score_sync.FAILED_ROUNDS - 1):
        f.sync.round()
    assert not any("can't be replaced" in line for line in f.said)
    for _ in range(3):
        f.sync.round()
    assert sum("p can't be replaced there" in line for line in f.said) == 1


def test_a_stop_right_after_the_swap_keeps_his_confirmed_lines(f, monkeypatch):
    log = f.lib_dir / "review" / "p.events.jsonl"
    log.parent.mkdir()
    log.write_text('{"kind":"confirm_system"}\n')
    f.sync.round()
    f.on_mac.tap(A1, "1")
    swap = f.boxes[2].swap
    # First it can't be replaced for a while, then it is, and we stop right there.
    f.boxes[2].swap = lambda rel, *_: (_ for _ in ()).throw(PermissionError(13, "in use"))
    f.sync.round()
    f.sync.round()

    def then_stop(*a):
        swap(*a)
        raise KeyboardInterrupt
    f.boxes[2].swap = then_stop
    with pytest.raises(KeyboardInterrupt):
        f.sync.round()
    f.boxes[2].swap = swap
    f.restart()
    f.sync.round()
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    assert [line["kind"] for line in lines] == ["confirm_system", "fingered"]
    assert lines[1]["after"] == hashlib.sha256((f.lib_dir / "p.musicxml").read_bytes()).hexdigest()


def confirmed(log: Path, start: bytes) -> str:
    """The score his confirmed lines stand for, as Review follows it (foldReview in src/shared/review.ts)."""
    at = hashlib.sha256(start).hexdigest()
    for line in map(json.loads, log.read_text().splitlines()):
        if line["kind"] == "fingered":
            assert line["before"] == at
            at = line["after"]
    return at


@pytest.mark.parametrize("then", ["another tap", "taken away again", "a line of Review's"])
def test_confirmed_lines_stand_when_the_library_is_busy_and_he_goes_on(f, then):
    log = f.lib_dir / "review" / "p.events.jsonl"
    log.parent.mkdir()
    log.write_text('{"kind":"confirm_system"}\n')
    f.sync.round()
    f.on_mac.tap(A1, "1")
    library = f.boxes[2]
    swap = library.swap
    library.swap = lambda rel, *_: (_ for _ in ()).throw(PermissionError(13, "in use"))
    f.sync.round()
    if then == "a line of Review's":
        with log.open("a") as out:
            out.write('{"kind":"mark"}\n')
    else:
        f.on_mac.tap(A1, "2" if then == "another tap" else "")
    f.sync.round()
    library.swap = swap
    f.sync.round()
    f.sync.round()
    now = (f.lib_dir / "p.musicxml").read_bytes()
    assert marks(now) == {"another tap": {f"{A1} finger": "2"}, "taken away again": {}}.get(then, {f"{A1} finger": "1"})
    assert confirmed(log, PLAIN) == hashlib.sha256(now).hexdigest()


def test_files_that_cannot_be_read_or_removed_hold_up_no_other(f):
    f.sync.round()
    f.on_mac.tap(A1, "1")
    f.on_mac.tap(A2, "2")
    first = sorted((f.mac_dir / "edits").glob("0*.json"))[0].name
    incoming(f, score("A4q A4q D5h"))
    read, remove = f.mac.read, f.mac.remove
    f.mac.read = lambda rels: {rel: data for rel, data in read(rels).items() if not rel.endswith(first)}

    def held(rels):
        if any(rel.startswith("incoming/") for rel in rels):
            raise PermissionError(13, "in use")
        remove(rels)
    f.mac.remove = held
    for _ in range(4):
        assert all(f.sync.round().values())
    assert f.on_pc.sees() == {f"{A2} finger": "2"} and notes_hash(f.on_pc.on_screen()[0]) == notes_hash(score("A4q A4q D5h"))
    assert sum(f"{first} can't be read" in line for line in f.said) == sum("can't be removed" in line for line in f.said) == 1
    assert kept(f.mac_dir).count(score("A4q A4q D5h")) == 1
    f.mac.read, f.mac.remove = read, remove
    f.sync.round()
    f.sync.round()
    assert f.on_pc.sees() == {f"{A1} finger": "1", f"{A2} finger": "2"} and not list((f.mac_dir / "incoming").iterdir())


def test_a_new_piece_and_its_corrected_version_at_the_same_look(f):
    f.sync.round()
    new = score("C5q2 E5q")
    (f.mac_dir / "new.musicxml").write_bytes(new)
    (f.mac_dir / "incoming").mkdir()
    (f.mac_dir / "incoming" / "new.1.musicxml").write_bytes(score("C5q F5q"))
    f.on_mac.tap("1/1/1/76", "3", piece="new")
    f.sync.round()
    want = {"1/1/0/72 finger": "2", "1/1/1/77 finger": "3"}
    assert f.on_mac.sees("new") == f.on_pc.sees("new") == want and not f.master.settle("new").waiting


def test_a_restore_knows_what_was_brought_and_taken(f, tmp_path):
    """A box that slept gets its new scores, and an old incoming file is not taken again over a repair."""
    import score_backup
    f.sync.round()
    file, remove = incoming(f, score("A4q A4q D5h")), f.mac.remove
    f.mac.remove = lambda rels: (_ for _ in ()).throw(Away("gone"))
    f.sync.round()
    f.mac.remove = remove
    f.master.put("p", score("A4q A4q E5h"), "repair")
    f.on_mac.tap(A1, "4")  # not seen before the copy is made
    score_backup.write(score_backup.as_files(f.master), tmp_path / "copy")
    f.master.db.close()
    f.master = score_backup.restore(tmp_path / "copy", tmp_path / "new.db")
    f.restart()
    f.sync.round()
    assert f.on_mac.sees() == f.on_pc.sees() == {f"{A1} finger": "4"} and not file.exists()
    assert notes_hash(f.on_pc.on_screen()[0]) == notes_hash(score("A4q A4q E5h"))
    assert not any("isn't one we built" in line for line in f.said)


def test_scores_from_a_list_we_know_nothing_of_stop_everything(f, tmp_path):
    """The real list may be gone and this one be new: what waits for its note, and what he took away, is only in there."""
    f.sync.round()
    f.on_mac.tap(A1, "2")
    other = opened(tmp_path / "other.db")
    other.start("p", PLAIN, "mac")
    theirs = f.master.ids[-1]
    f.master.db.close()
    f.master = other
    f.restart()
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.*") if p.suffix in (".musicxml", ".json")}
    assert f.sync.round() == f.sync.round() == {"mac": False, "pc": False, "library": False}
    assert sum("another list" in line and theirs in line for line in f.said) == 1
    assert any(theirs in line for line in f.sync.stuck())
    assert {p: p.read_bytes() for p in before} == before and not other.settle("p").marks
    # We looked, and this one is right.
    other.renew([theirs])
    assert theirs not in other.ids and all(f.sync.round().values())
    assert other.settle("p").marks == {(A1, FINGER): "2"}
    assert len(f.sync.stuck()) == 3 and all("isn't one we built" in line for line in f.sync.stuck())  # so they are left alone


def test_one_file_that_cannot_be_read_is_left_out_over_ssh_too(tmp_path):
    s = Setup(tmp_path, True)
    try:
        assert s.mac.read(["p.musicxml", "gone.musicxml", "p.musicxml"]) == {"p.musicxml": PLAIN}
        with pytest.raises(OSError):
            s.mac.write("p.musicxml/no", b"x")
    finally:
        s.end()


@pytest.mark.parametrize("theirs, words", [
    (with_marks(score("A4q A4q D5h"), {(A2, FINGER): "3"}), "other marks"),  # the same finger, on another note
    (with_marks(PLAIN, {(A2, FINGER): "3"}), "other marks"),
    (score("A4q3 | A4h"), "share a spot"),
    (b"<score", "not a whole score"),
], ids=["moved", "same notes", "two voices", "torn"])
def test_take_over_leaves_a_file_with_other_marks_alone_and_goes_on(f, theirs, words):
    f.master.start("z", PLAIN, "x")
    (f.lib_dir / "p.musicxml").write_bytes(theirs)
    f.master.put("z", score("A4q A4q D5h"), "x")
    (f.lib_dir / "z.musicxml").write_bytes(PLAIN)  # notes the list had before
    f.on_mac.tap(A1, "3")
    f.sync.round()
    assert f.sync.take_over("library") == 1  # z
    assert any("p was left alone" in line and words in line for line in f.said)
    f.sync.round()
    assert (f.lib_dir / "p.musicxml").read_bytes() == theirs and (f.lib_dir / "z.musicxml").read_bytes() == score("A4q A4q D5h")
    # We looked: whatever it is, it is kept and ours takes its place.
    assert f.sync.take_over("library", ("p",)) == 1
    f.sync.round()
    assert marks((f.lib_dir / "p.musicxml").read_bytes()) == {f"{A1} finger": "3"} and theirs in kept(f.lib_dir)


def test_an_older_list_put_back_without_a_word_stops_everything(f, tmp_path):
    f.sync.round()
    old = opened(tmp_path / "old.db")
    f.master.db.backup(old.db)
    f.on_mac.tap(A1, "2")
    f.sync.round()
    f.on_pc.tap(A2, "4")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.musicxml")}
    f.master.db.close()
    f.master = old
    f.restart()
    assert f.sync.round() == f.sync.round() == {"mac": False, "pc": False, "library": False}
    assert sum("an older copy of the list was put back" in line for line in f.said) == 1
    assert {p: p.read_bytes() for p in tmp_path.rglob("*.musicxml")} == before and not old.settle("p").marks
    old.renew()
    assert all(f.sync.round().values())
    # Both taps are in the list again. The scores there were built after that copy, so it doesn't know them: we look first.
    both = {(A1, FINGER): "2", (A2, FINGER): "4"}
    assert old.settle("p").marks == both and f.on_pc.sees() == {f"{A1} finger": "2"}
    assert f.sync.take_over("pc") == 0 and f.sync.take_over("pc", ("p",)) == 1
    was = f.on_pc.on_screen()[0]
    f.sync.round()
    assert Sheet(f.on_pc.on_screen()[0]).marks() == both and was in kept(f.pc_dir)


def test_a_list_in_use_is_named_and_the_next_round_goes_on(f, tmp_path):
    f.sync.round()
    f.on_mac.tap(A1, "2")
    f.master.db.execute("PRAGMA busy_timeout=0")
    other = opened(tmp_path / "list.db")
    other.db.execute("BEGIN IMMEDIATE")
    assert not any(f.sync.round().values())
    f.sync.round()
    assert sum("can't be used now" in line for line in f.said) == 1
    other.db.execute("ROLLBACK")
    other.db.close()
    assert all(f.sync.round().values()) and f.on_pc.sees() == {f"{A1} finger": "2"}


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


def test_a_shadow_run_without_the_mac_says_so_and_starts_nothing(tmp_path, monkeypatch, capsys):
    for name, value in (("PINOCCHIO_HOST", "nowhere"), ("MIDITUTOR_LIBRARY", str(tmp_path))):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(score_sync, "mac", lambda host: Folder("mac", tmp_path / "asleep"))
    assert score_sync.main(["--db", str(tmp_path / "shadow.db"), "shadow", str(tmp_path / "out")]) == 3
    out = capsys.readouterr().out
    assert "shadow: the Mac doesn't answer" in out and len(out.splitlines()) == 1


def test_shadow_only_reads_and_takes_in_what_the_old_app_writes(s, tmp_path):
    before = {p: p.read_bytes() for p in s.mac_dir.rglob("*") if p.is_file()}
    said, out = [], tmp_path / "out"
    list2 = opened(tmp_path / "shadow.db")
    assert shadow(list2, s.mac, out, said.append) == 0
    his = with_marks(PLAIN, {(A1, FINGER): "5", (A2, TIE): "hold"})
    (s.mac_dir / "p.musicxml").write_bytes(his)
    logged(s, on_screen("p"), tapped(A1, "5"), tied(A2, True))
    log = s.log.read_bytes()
    list2.db.execute("UPDATE looked SET at = at - 3600000")  # the first run was an hour ago
    assert shadow(list2, s.mac, out, said.append) == 0
    assert "1 new, 0 edits" in said[0] and "0 new, 2 edits taken in, 0 wrong; his log: 2 taps, 0 not" in said[1]
    assert Sheet((out / "p.musicxml").read_bytes()).marks() == Sheet(his).marks()
    assert {p for p in s.mac_dir.rglob("*") if p.is_file()} == set(before) and s.log.read_bytes() == log
    list2.db.close()


# The lines the app of before the list writes (reportEvent in ScoreView.tsx); `ago` in seconds.
def on_screen(title, ago=60):
    return {"kind": "piece", "timestamp": int((time.time() - ago) * 1000), "piece": title, "steps": 3, "bars": 1}


def tapped(key, digit, ago=30):
    bar, staff, onset, midi = key.split("/")
    return {"kind": "fingering", "timestamp": int((time.time() - ago) * 1000), "measure": int(bar), "staff": int(staff), "onset": float(onset),
            "midi": int(midi), "digit": digit, "name": "A4"}


def tied(key, on, ago=30):
    return {**tapped(key, None, ago), "kind": "hold", "on": on, "via": "previous"}


def spread(key, applied, ago=30):
    return {**tapped(key, None, ago), "kind": "fingering-spread", "applied": applied, "skipped": 0, "spots": applied}


def logged(s, *events):
    with s.log.open("a", newline="\n") as f:
        f.writelines(json.dumps(e, separators=(",", ":")) + "\n" for e in events)


class Days:
    """The shadow week's runs, on one pretend Mac. The first day is over; `ago` counts from now, so it is put an hour back."""

    def __init__(self, setup, tmp_path, start=PLAIN):
        self.s, self.out, self.list, self.said = setup, tmp_path / "out", opened(tmp_path / "shadow.db"), []
        self.write(start)
        assert self.run() == 0
        self.earlier()

    def earlier(self):
        self.list.db.execute("UPDATE looked SET at = at - 3600000")

    def write(self, data, name="p"):
        (self.s.mac_dir / f"{name}.musicxml").write_bytes(data)

    def run(self):
        self.said.clear()
        return shadow(self.list, self.s.mac, self.out, self.said.append)


@pytest.fixture
def week(f, tmp_path):
    days = Days(f, tmp_path)
    yield days
    days.list.db.close()


C5 = "1/1/2/72"


def test_only_the_last_tap_on_a_note_counts_and_one_set_back_is_no_change(week):
    week.write(with_marks(PLAIN, {(A1, FINGER): "4"}))
    logged(week.s, on_screen("p"), tapped(A1, "3"), tapped(A1, "4"), tapped(A2, "2"), tapped(A2, None), tied(A2, True), tied(A2, False))
    assert week.run() == 0
    assert "1 edits taken in, 0 wrong; his log: 6 taps, 0 not" in week.said[0] and len(week.said) == 1
    assert week.run() == 0 and "0 edits taken in, 0 wrong; his log: 0 taps" in week.said[0]


@pytest.mark.parametrize("score_has, taps, says", [
    ({}, [("f", A1, "3")], f"{A1}: he tapped finger 3, the score has none"),
    ({(A1, FINGER): "2"}, [("f", A1, "3")], f"{A1}: he tapped finger 3, the score has 2"),
    ({(A1, FINGER): "2"}, [], f"{A1}: finger 2, and he didn't tap it"),
    ({(A2, TIE): "hold"}, [("t", A2, False)], f"{A2}: he tapped tie away, the score has hold"),
    ({(A1, FINGER): "3", (A2, FINGER): "3", (A2, TIE): "hold"}, [("f", A1, "3"), ("s", A1, 1)], f"{A2}: tie hold, and he didn't tap it"),
    ({(A1, FINGER): "3", (C5, TIE): "hold"}, [("f", A1, "3"), ("s", A1, 1), ("t", C5, True)], f"{A2}: he tapped finger 3, the score has none"),
    ({(A1, FINGER): "3", (A2, FINGER): "3", (C5, FINGER): "1"}, [("f", A1, "3"), ("s", A1, 1)], f"{C5}: finger 1, and he didn't tap it"),
    ({(A1, FINGER): "3", (A2, FINGER): "3"}, [("f", A1, "3"), ("s", A1, 2)], f'{A1}: "Same fingering" put in 2 fingers, by our count 1'),
    ({}, [("f", "9/1/0/69", "3")], "he tapped finger 3 in bar 9 on A4: no such note"),
], ids=["lost", "another finger", "nobody's", "tie came back", "tie on a spread day", "spread lost", "one too many", "another count", "no such note"])
def test_a_tap_and_a_score_that_do_not_agree_are_named(week, score_has, taps, says):
    week.write(with_marks(PLAIN, score_has))
    make = {"f": tapped, "t": tied, "s": spread}
    logged(week.s, on_screen("p"), *(make[k](*rest) for k, *rest in taps))
    assert week.run() == 1
    assert "0 wrong" in week.said[0] and week.said[1:] == [f"  p: {says}"] and "1 not as in the scores" in week.said[0]
    assert week.run() == 0  # named once: the next day starts from what the score says now


def test_a_mark_of_his_that_went_is_named(f, tmp_path):
    days = Days(f, tmp_path, with_marks(PLAIN, {(A1, FINGER): "3"}))
    days.write(PLAIN)
    assert days.run() == 1 and days.said[1] == f"  p: {A1}: finger taken away, and he didn't tap it"
    days.list.db.close()


def test_same_fingering_is_done_over_again_between_his_other_taps(week):
    week.write(with_marks(PLAIN, {(A1, FINGER): "3", (A2, FINGER): "3", (C5, FINGER): "1"}))
    logged(week.s, on_screen("p"), tapped(A2, "2"), tapped(A2, None), tapped(A1, "3"), spread(A1, 1), tapped(C5, "1"))
    assert week.run() == 0, week.said


def test_a_tap_belongs_to_the_score_that_was_on_screen(week):
    title = PLAIN.replace(b"<part-list", b"<work><work-title>Rock &amp; Roll</work-title></work><part-list", 1)
    assert title != PLAIN
    for name in ("rock", "easy", "hard"):
        week.write(title if name == "rock" else PLAIN, name)
    (week.s.mac_dir / "versions.json").write_text(json.dumps({"o": {"title": "O", "versions": [
        {"file": "easy.musicxml", "label": "Easy"}, {"file": "hard.musicxml", "label": "Harder"}]}}))
    assert week.run() == 0
    week.earlier()
    week.write(with_marks(title, {(A1, FINGER): "1"}), "rock")
    week.write(with_marks(PLAIN, {(A1, FINGER): "2"}), "hard")
    logged(week.s, on_screen("Rock & Roll"), tapped(A1, "1"), on_screen("O (Harder)"), tapped(A1, "2"), on_screen("Sample: C scale + Ode to Joy"), tapped(A1, "5"),
           on_screen("Gone (My mix)"), tapped(A1, "4"))
    assert week.run() == 0
    assert "2 edits taken in, 0 wrong; his log: 2 taps, 0 not" in week.said[0]
    assert week.said[1:] == ['  not compared: 1 taps in "Sample: C scale + Ode to Joy", which comes with the app and has no file',
                             '  not compared: 1 taps in "Gone (My mix)", which is a mix: the list keeps none']


def test_a_run_while_he_is_changing_marks_takes_nothing_in(week):
    his = with_marks(PLAIN, {(A1, FINGER): "3"})
    week.write(his)
    logged(week.s, on_screen("p"), tapped(A1, "3", ago=2))
    assert week.run() == 3 and "right now" in week.said[0]
    assert week.list.db.execute("SELECT count(*) FROM edits").fetchone()[0] == 0


def test_without_a_log_nothing_is_compared(s, tmp_path):
    days = Days(s, tmp_path)
    days.write(with_marks(PLAIN, {(A1, FINGER): "3"}))
    s.log.unlink()
    assert days.run() == 3 and "can't be read" in days.said[0]
    assert days.list.db.execute("SELECT count(*) FROM edits").fetchone()[0] == 0
    days.list.db.close()


def test_a_score_that_is_refused_keeps_its_taps_for_the_next_run(week):
    logged(week.s, on_screen("p"), tapped(A1, "3"))
    week.write(b"")
    assert week.run() == 1 and "1 wrong" in week.said[0]
    week.write(with_marks(PLAIN, {(A1, FINGER): "3"}))
    assert week.run() == 0 and "1 edits taken in, 0 wrong; his log: 1 taps, 0 not" in week.said[0]


def test_the_heartbeat_says_who_was_reached_and_since_when_it_runs(tmp_path, monkeypatch):
    """A watcher outside the sync reads this file: a Mac that is away must not look like one that was reached."""
    home, library = tmp_path / "home", tmp_path / "library"
    (home / "MidiTutor Pieces").mkdir(parents=True)
    library.mkdir()
    db = tmp_path / "list.db"
    started = opened(db)
    started.start("p", PLAIN, "mac")
    started.db.close()
    monkeypatch.setattr(score_sync.Path, "home", lambda: home)
    monkeypatch.setattr(score_sync, "mac", lambda host: Folder("mac", tmp_path / "away"))
    for name, value in {"PINOCCHIO_HOST": "nowhere", "MIDITUTOR_LIBRARY": str(library), "APPDATA": str(tmp_path)}.items():
        monkeypatch.setenv(name, value)
    before = time.time()
    assert score_sync.main(["--db", str(db), "once"]) == 1
    beat = json.loads(db.with_suffix(".beat.json").read_text())
    assert before <= beat["started"] <= beat["reached"]["pc"] <= beat["at"] <= time.time()
    assert beat["reached"].keys() == {"pc", "library"}
    assert beat["stuck"] == beat["waiting"] == []  # a Mac that sleeps is no trouble: `reached` says it
    assert [p.name for p in tmp_path.glob("list*beat*")] == ["list.beat.json"]


def test_the_heartbeat_never_stops_the_sync(tmp_path, monkeypatch, capsys):
    beat = tmp_path / "list.beat.json"
    score_sync.write_beat(beat, {"at": 1})
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError(13, "in use")))
    score_sync.write_beat(beat, {"at": 2})
    assert json.loads(beat.read_text()) == {"at": 1} and list(tmp_path.iterdir()) == [beat]  # whole, and nothing beside it
    monkeypatch.setattr(os, "replace", real)
    monkeypatch.setattr(Path, "open", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "no space left")))
    score_sync.write_beat(beat, {"at": 3})
    assert "heartbeat" in capsys.readouterr().out


@pytest.mark.parametrize("harm", ["empty", "no pieces"])
def test_a_list_with_nothing_in_it_is_not_run(tmp_path, monkeypatch, harm):
    home, db = tmp_path / "home", tmp_path / "list.db"
    (home / "MidiTutor Pieces").mkdir(parents=True)
    (home / "MidiTutor Pieces" / "p.musicxml").write_bytes(PLAIN)
    db.write_bytes(b"") if harm == "empty" else opened(db).db.close()
    monkeypatch.setattr(score_sync.Path, "home", lambda: home)
    monkeypatch.setattr(score_sync, "mac", lambda host: Folder("mac", tmp_path / "away"))
    for name, value in {"PINOCCHIO_HOST": "nowhere", "MIDITUTOR_LIBRARY": str(home), "APPDATA": str(tmp_path)}.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit) as stop:
        score_sync.main(["--db", str(db), "once"])
    assert "nothing" in str(stop.value.code).lower()
    assert [p.name for p in (home / "MidiTutor Pieces").iterdir()] == ["p.musicxml"]


def test_what_is_stuck_is_named_until_it_is_solved(f):
    """For a watcher outside: all boxes are reached, and still one piece goes nowhere."""
    f.sync.round()
    assert f.sync.stuck() == []
    was = (f.lib_dir / "p.musicxml").read_bytes()
    (f.lib_dir / "p.musicxml").chmod(stat.S_IREAD | stat.S_IWRITE)
    (f.lib_dir / "p.musicxml").write_bytes(with_marks(PLAIN, {(A2, FINGER): "5"}))
    f.master.start("q", score("C5q1"), "mac")
    f.on_mac.tap(A1, "3")
    f.sync.round()
    incoming(f, score("E5q"))
    for _ in range(3):  # each round, and after a restart too
        f.restart()
        f.sync.round()
        lines = f.sync.stuck()
        assert len(lines) == 2 and "isn't one we built" in lines[0] and "a new version of p" in lines[1], lines
    (f.lib_dir / "p.musicxml").write_bytes(was)
    f.sync.round()
    assert len(f.sync.stuck()) == 1
    f.master.seen_to("p")
    f.sync.round()
    assert f.sync.stuck() == []


def test_a_mac_that_answers_without_its_folder_is_not_one_that_sleeps(f):
    class Says:
        def __init__(self, code):
            self.code = code

        def run(self, script, timeout=60):
            if self.code is None:
                raise Away("no answer")
            return self.code, b""
    for code, named in ((None, 0), (90, 1)):
        sync = Sync(f.master, [Mac("mac", Says(code))], lambda line: None)
        assert sync.round() == {"mac": False}
        assert len(sync.stuck()) == named


def test_a_mark_that_waits_for_its_note_is_named(f):
    f.sync.round()
    f.on_mac.tap(A1, "3")
    tap = next((f.mac_dir / "edits").glob("0*.json"))
    tap.write_text(tap.read_text().replace(notes_hash(PLAIN), "notes nobody has"))
    f.sync.round()
    line, id = f.sync.waiting()[0], next(iter(f.master.settle("p").waiting))
    assert line.startswith("p: bar 1 finger 3") and f"place p {id} " in line and f.sync.stuck() == []
    f.master.place("p", id, A1)
    f.sync.round()
    assert f.sync.waiting() == [] and f.on_mac.on_screen()[1]["waiting"] == [] and f.on_mac.sees()[f"{A1} finger"] == "3"


def test_the_tablets_folder_can_be_taken_over_too(tmp_path, monkeypatch, capsys):
    home, db = tmp_path / "home", tmp_path / "list.db"
    box = tmp_path / "tablet"
    for d in (home / "MidiTutor Pieces", box):
        d.mkdir(parents=True)
    theirs = with_marks(PLAIN, {(A2, FINGER): "3"})
    (box / "p.musicxml").write_bytes(theirs)
    m = opened(db)
    m.start("p", PLAIN, "mac")
    m.db.close()
    monkeypatch.setattr(score_sync.Path, "home", lambda: home)
    monkeypatch.setattr(score_sync, "mac", lambda host: Folder("mac", tmp_path / "away"))
    for name, value in {"PINOCCHIO_HOST": "nowhere", "MIDITUTOR_LIBRARY": str(home), "APPDATA": str(tmp_path), "MIDITUTOR_TABLET_BOX": str(box)}.items():
        monkeypatch.setenv(name, value)
    assert score_sync.main(["--db", str(db), "take-over", "tablet", "--anyway", "p"]) == 0
    assert "p will be replaced" in capsys.readouterr().out


def test_of_our_own_scores_one_a_day_is_kept_and_of_others_each(s):
    """A finger changes a whole score: each of them kept, on every computer, would fill the disks."""
    s.sync.round()
    built = []
    for value in "1234":
        s.on_mac.tap(A1, value)
        s.sync.round()
        built.append(s.on_pc.on_screen()[0])
    for root in (s.mac_dir, s.pc_dir, s.lib_dir):
        # The one from before the list, which only came from here byte for byte, and no more than the day's first of ours.
        assert kept(root) == [PLAIN], root
    # One that can't be replaced now takes none of them away.
    with pytest.raises(score_sync.Changed):
        s.mac.swap("p.musicxml", PLAIN, b"what was there a moment ago", True)
    pc = s.boxes[1]
    write, pc.write = pc.write, lambda rel, data: (_ for _ in ()).throw(PermissionError(13, "in use"))
    with pytest.raises(PermissionError):
        pc.swap("p.musicxml", PLAIN, built[-1], True)
    pc.write = write
    assert kept(s.mac_dir) == kept(s.pc_dir) == [PLAIN] and s.on_mac.on_screen()[0] == built[-1]
    for i, theirs in enumerate((with_marks(PLAIN, {(A2, FINGER): "5"}), with_marks(PLAIN, {(A2, FINGER): "4"}))):
        (s.mac_dir / "p.musicxml").write_bytes(theirs)
        s.sync.take_over("mac", ("p",))
        s.sync.round()
        assert s.on_mac.on_screen()[0] == built[-1]
        assert theirs in kept(s.mac_dir) and len(kept(s.mac_dir)) == i + 2


def test_same_fingering_never_goes_over_another_finger(f, tmp_path):
    """As in fingering.ts."""
    days = Days(f, tmp_path, with_marks(score("A4q A4q A4q C5q"), {("1/1/1/69", FINGER): "2"}))
    days.write(with_marks(score("A4q A4q A4q C5q"), {("1/1/0/69", FINGER): "3", ("1/1/1/69", FINGER): "2", ("1/1/2/69", FINGER): "3"}))
    logged(f, on_screen("p"), tapped(A1, "3"), spread(A1, 1))
    assert days.run() == 0, days.said
    days.list.db.close()


def test_a_score_new_since_the_last_run_has_its_taps_held_against_it(week):
    week.write(with_marks(PLAIN, {(A1, FINGER): "3", (C5, FINGER): "1"}), "q")  # the 1 came with it
    logged(week.s, on_screen("q"), tapped(A1, "3"), tapped(A2, "2"))
    assert week.run() == 1 and "1 new" in week.said[0]
    assert week.said[1:] == [f"  q: {A2}: he tapped finger 2, the score has none"]


def test_after_a_run_that_broke_off_the_next_one_says_it_all(week, monkeypatch):
    week.write(PLAIN, "z")
    assert week.run() == 0
    week.earlier()
    logged(week.s, on_screen("p"), tapped(A1, "3"))
    real = Path.write_bytes
    monkeypatch.setattr(Path, "write_bytes", lambda p, data: real(p, data) if p.name != "z.musicxml" else (_ for _ in ()).throw(OSError(28, "no space left")))
    with pytest.raises(OSError):
        week.run()
    monkeypatch.undo()
    assert week.run() == 1 and week.said[1:] == [f"  p: {A1}: he tapped finger 3, the score has none"]


@pytest.mark.parametrize("old", [True, False])
def test_a_torn_line_in_the_log_is_named_unless_it_is_from_before(week, old):
    torn = '{"kind":"fingering","timest\n'
    lines = [json.dumps(e, separators=(",", ":")) + "\n" for e in (on_screen("p", ago=7200), on_screen("p"), tapped(A1, "3"))]
    week.s.log.write_text("".join([torn, *lines] if old else [*lines, torn]))
    week.write(with_marks(PLAIN, {(A1, FINGER): "3"}))
    assert week.run() == (0 if old else 1)
    assert any("can't be read" in line for line in week.said) != old and "1 edits taken in" in week.said[0]


def test_a_title_of_two_scores_is_said_and_neither_is_accused(week):
    twin = PLAIN.replace(b"<part-list", b"<work><work-title>Twin</work-title></work><part-list", 1)
    week.write(twin, "a")
    week.write(twin, "b")
    assert week.run() == 0
    week.earlier()
    week.write(with_marks(twin, {(A1, FINGER): "3"}), "b")
    logged(week.s, on_screen("Twin"), tapped(A1, "3"))
    assert week.run() == 1 and week.said[1:] == ['  1 taps in "Twin": it may be a or b']


def test_a_version_that_stands_alone_goes_by_its_own_title(week):
    """The app drops a hidden version, and one left over goes by the title in its file."""
    week.write(PLAIN.replace(b"<part-list", b"<work><work-title>O (from O)</work-title></work><part-list", 1), "easy")
    (week.s.mac_dir / "versions.json").write_text(json.dumps({"o": {"title": "O", "versions": [{"file": "easy.musicxml", "label": "Easy"}]}}))
    assert week.run() == 0
    week.earlier()
    logged(week.s, on_screen("O (from O)"), tapped(A1, "3"))
    assert week.run() == 1 and week.said[1:] == [f"  easy: {A1}: he tapped finger 3, the score has none"]


@pytest.mark.parametrize("title", ["Old name", None])
def test_a_tap_under_a_title_we_dont_know_is_no_good_day(week, title):
    """A renamed score, a pushed one, or no `piece` line: the mark may be lost, and nobody has looked."""
    logged(week.s, *([on_screen(title)] if title else []), tapped(A1, "3"))
    assert week.run() == 1 and "1 not as in the scores" in week.said[0]
    assert week.said[1:] == [f'  1 taps in "{title or "?"}", which is none of these scores: not judged']


def test_a_score_is_also_known_by_its_file_name(week):
    """A pushed score is logged by its label, which may be the file's name; its marks still go to that file."""
    week.write(PLAIN.replace(b"<part-list", b"<work><work-title>Fur Elise</work-title></work><part-list", 1), "fur-elise")
    assert week.run() == 0
    week.earlier()
    logged(week.s, on_screen("fur-elise"), tapped(A1, "3"))
    assert week.run() == 1 and week.said[1:] == [f"  fur-elise: {A1}: he tapped finger 3, the score has none"]


def test_a_hidden_version_takes_no_title(week):
    """trust.json took Harder out of the app, so "O" on screen is the Easy one."""
    titled = PLAIN.replace(b"<part-list", b"<work><work-title>O</work-title></work><part-list", 1)
    week.write(titled, "easy")
    week.write(titled, "hard")
    (week.s.mac_dir / "versions.json").write_text(json.dumps({"o": {"title": "O", "versions": [
        {"file": "easy.musicxml", "label": "Easy"}, {"file": "hard.musicxml", "label": "Harder"}]}}))
    (week.s.mac_dir / "trust.json").write_text(json.dumps({"hard.musicxml": {"status": "issues", "hide": True}}))
    assert week.run() == 0
    week.earlier()
    logged(week.s, on_screen("O"), tapped(A1, "3"))
    assert week.run() == 1 and week.said[1:] == [f"  easy: {A1}: he tapped finger 3, the score has none"]


@pytest.mark.parametrize("name", ["versions.json", "trust.json"])
def test_a_list_of_titles_that_is_there_but_cant_be_read_stops_the_run(week, name):
    (week.s.mac_dir / name).mkdir()
    logged(week.s, on_screen("p"), tapped(A1, "3"))
    assert week.run() == 3 and name in week.said[0]


def test_same_fingering_on_a_score_new_since_the_last_run_is_not_judged_and_accuses_nothing(week):
    """It only knows the fingers at the end: what the spread put in, or lost, can't be told, and that is said."""
    A, C, C_ = "1/1/0/69", "1/1/0/72", "1/1/1/72"
    chords = score("A4q +C5q A4q +C5q")
    week.write(with_marks(chords, {(A, FINGER): "1", (C, FINGER): "5", ("1/1/1/69", FINGER): "1", (C_, FINGER): "3"}), "new")
    logged(week.s, on_screen("new"), tapped(C_, None), tapped(A, "1"), tapped(C, "3"), spread(A, 2), tapped(C, "5"))
    assert week.run() == 1
    assert week.said[1:] == [f'  new: {A}: "Same fingering" on a score new since the last run: what it put in is not judged']


def test_a_tie_that_went_is_still_named_beside_a_spread_that_is_not_judged(week):
    week.write(with_marks(PLAIN, {(A1, FINGER): "3", (A2, FINGER): "3", (C5, TIE): "hold"}), "new")
    logged(week.s, on_screen("new"), tied(C5, False), tapped(A1, "3"), spread(A1, 1))
    assert week.run() == 1 and f"  new: {C5}: he tapped tie away, the score has hold" in week.said


def test_same_fingering_that_put_nothing_in_needs_no_judging(week):
    week.write(with_marks(PLAIN, {(A1, FINGER): "3", (A2, FINGER): "2"}), "new")
    logged(week.s, on_screen("new"), tapped(A2, "2"), tapped(A1, "3"), spread(A1, 0))
    assert week.run() == 0, week.said


def test_a_fresh_tune_has_no_file_and_is_only_said(week):
    logged(week.s, on_screen("Fresh tune 3 (A minor)"), tapped(A1, "3"))
    assert week.run() == 0
    assert week.said[1:] == ['  not compared: 1 taps in "Fresh tune 3 (A minor)", which is a made-up tune that is never saved']


def test_a_mixes_file_that_cant_be_read_is_said_and_nothing_is_compared(week):
    (week.s.mac_dir / "mixes.json").write_text("{")
    assert week.run() == 3 and "mixes.json can't be read" in week.said[0]


def test_same_fingering_spreads_only_what_the_app_spreads():
    A, C, A_, C_ = "1/1/0/69", "1/1/0/72", "1/1/1/69", "1/1/1/72"
    chords = score("A4q +C5q A4q +C5q")
    printed = {(A, FINGER): "1", (C, FINGER): "0"}  # a printed 0 is no finger to spread
    taps = [{**spread(A, 1), "title": "p"}]
    assert differences(with_marks(chords, {**printed, (A_, FINGER): "1"}), printed, taps) == []
    # an empty <fingering/> counts as fingered already
    empty = with_marks(chords, {(A, FINGER): "1", (A_, FINGER): "9"}).replace(b">9</fingering>", b"></fingering>")
    assert b"9</fingering>" not in empty
    assert differences(empty, {(A, FINGER): "1"}, [{**spread(A, 0), "title": "p"}]) == []


def test_a_trial_run_never_makes_the_real_list(tmp_path, monkeypatch):
    real = tmp_path / "real" / "scores.db"
    real.parent.mkdir()
    monkeypatch.setattr(score_sync.localcfg, "get", lambda key, env: str(real) if key in ("score_master", "library") else "nobody")

    def away(*a, **k):
        raise Away("no Mac here")

    monkeypatch.setattr(score_sync, "shadow", away)
    for argv in (["shadow", str(tmp_path / "out")], ["--db", str(real), "shadow", str(tmp_path / "out")]):
        with pytest.raises(SystemExit) as stop:
            score_sync.main(argv)
        assert "real list" in str(stop.value) and not real.exists()


def test_a_score_that_went_is_no_good_day(week):
    (week.s.mac_dir / "p.musicxml").unlink()
    week.write(PLAIN, "q")
    assert week.run() == 1 and "gone from the Mac: p" in week.said[0]


def test_only_a_trial_list_is_used(f, tmp_path):
    said = []
    assert shadow(f.master, f.mac, tmp_path / "out", said.append) == 3 and "isn't the trial list" in said[0]
    assert not f.master.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'looked'").fetchone()
