"""#8543: the running sync saves the list to the other disk by itself, and says so when that doesn't work."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
import score_sync  # noqa: E402
from score_sync import Backup, Folder, Sync  # noqa: E402
from test_score_backup import a_repo  # noqa: E402
from test_score_master import opened, score  # noqa: E402

PLAIN = score("A4q A4q C5h")


@pytest.fixture
def b(tmp_path, monkeypatch):
    monkeypatch.setattr(score_sync, "CHECK_HOUR", 24)  # no night yet
    a_repo(tmp_path / "repo")
    master = opened(tmp_path / "list.db")
    master.start("p", PLAIN, "mac")
    backup = Backup(tmp_path / "list.db", str(tmp_path / "repo" / "list"), lambda line: None)
    backup.master = master
    yield backup
    if backup.thread:
        backup.thread.join()
    backup.eye.close()
    master.db.close()


def turn(b: Backup) -> str:
    """Ten minutes later: what was done, if anything."""
    b.tried = 0.0
    b.look()
    if not b.thread:
        return ""
    b.thread.join()
    b.look()
    return b.what


def saves(tmp_path) -> int:
    """Those that reached the other disk."""
    return int(subprocess.run(["git", "-C", str(tmp_path / "repo.far"), "rev-list", "--count", "--all"], capture_output=True, text=True, check=True).stdout) - 1


def another_program(tmp_path, piece: str) -> None:
    other = score_sync.Master(tmp_path / "list.db")
    other.start(piece, PLAIN, "mac")
    other.db.close()


def test_it_saves_after_a_change_and_only_then(b, tmp_path):
    assert (turn(b), saves(tmp_path)) == ("save", 1)
    assert turn(b) == ""
    b.master.start("q", PLAIN, "mac")
    assert (turn(b), saves(tmp_path)) == ("save", 2)
    another_program(tmp_path, "r")
    assert (turn(b), saves(tmp_path)) == ("save", 3)
    b.master.start("s", PLAIN, "mac")
    b.look()
    assert b.thread is None  # not ten minutes yet
    assert (turn(b), saves(tmp_path)) == ("save", 4)
    assert turn(b) == "" and b.stuck() == []


def test_rounds_in_which_nothing_happens_are_no_change(b, tmp_path):
    (tmp_path / "pc").mkdir()
    sync = Sync(b.master, [Folder("pc", tmp_path / "pc")], lambda line: None)
    sync.round()
    sync.round()
    state = b.state()
    sync.round()
    assert b.state() == state


@pytest.mark.parametrize("file, bad", [("incoming/p.1.musicxml", PLAIN.replace(b"</score-partwise>", b"<part id='P2'/></score-partwise>")),
                                       ("new.musicxml", score("A4q1 | A4h"))])
def test_a_bad_file_that_comes_back_every_round_does_not_put_off_the_check(b, tmp_path, monkeypatch, file, bad):
    (tmp_path / "pc" / "incoming").mkdir(parents=True)
    (tmp_path / "pc" / file).write_bytes(bad)
    sync = Sync(b.master, [Folder("pc", tmp_path / "pc")], lambda line: None)
    sync.round()
    sync.round()
    assert turn(b) == "save"
    monkeypatch.setattr(score_sync, "CHECK_HOUR", 0)
    sync.round()
    assert any("can't be" in line for line in sync.stuck()), sync.stuck()
    assert turn(b) == "check" and b.good.keys() == {"save", "check"}


def test_once_a_night_the_copy_on_the_other_disk_is_read_back(b, tmp_path, monkeypatch):
    turn(b)
    monkeypatch.setattr(score_sync, "CHECK_HOUR", 0)
    (tmp_path / "repo.far").rename(tmp_path / "gone")
    assert turn(b) == "check" and "check failed" in b.stuck()[0]
    (tmp_path / "gone").rename(tmp_path / "repo.far")
    assert turn(b) == "check" and b.stuck() == []
    assert turn(b) == ""  # until tomorrow
    b.good["check"] -= 24 * 3600
    assert turn(b) == "check"


def test_a_save_that_fails_is_named_and_tried_again(b, tmp_path):
    (tmp_path / "repo.far").rename(tmp_path / "gone")
    assert turn(b) == "save" and "save failed" in b.stuck()[0]
    assert turn(b) == "save"
    (tmp_path / "gone").rename(tmp_path / "repo.far")
    assert turn(b) == "save" and b.stuck() == [] and saves(tmp_path) == 1


def test_a_change_during_the_check_is_no_fault_of_the_copy(b, tmp_path, monkeypatch):
    turn(b)
    monkeypatch.setattr(score_sync, "CHECK_HOUR", 0)
    b.tried = 0.0
    b.look()
    b.thread.join()
    b.answer = "q: not in the copy"
    b.master.start("q", PLAIN, "mac")
    b.look()
    assert b.stuck() == [] and "check" not in b.good
    assert [turn(b), turn(b)] == ["save", "check"]


def test_one_that_hangs_is_named_and_the_rounds_go_on(b, tmp_path):
    go = tmp_path / "go"
    b.command = lambda what: [sys.executable, "-c", "import pathlib, sys, time\nwhile not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.05)", str(go)]
    try:
        b.look()
        b.look()
        assert b.stuck() == []
        b.tried -= score_sync.BACKUP_S + 1
        b.look()
        assert "still not done" in b.stuck()[0]
    finally:
        go.touch()
    b.thread.join()
    b.look()
    assert b.stuck() == []


@pytest.mark.parametrize("dest, real, copied", [("repo/list", "list.db", True), ("", "list.db", False), ("repo/list", "another.db", False)])
def test_run_copies_the_real_list_and_no_other(b, tmp_path, monkeypatch, dest, real, copied):
    started = []
    monkeypatch.setattr(Backup, "start", lambda self, what, state: started.append(self.command(what)[-1]))
    home = tmp_path / "home"
    (home / "MidiTutor Pieces").mkdir(parents=True)
    monkeypatch.setattr(score_sync.Path, "home", lambda: home)
    monkeypatch.setattr(score_sync.localcfg, "_FILE", tmp_path / "none.json")
    monkeypatch.setattr(score_sync, "mac", lambda host: Folder("mac", tmp_path / "away"))
    monkeypatch.setattr(score_sync.time, "sleep", lambda s: (_ for _ in ()).throw(KeyboardInterrupt))
    for name, value in {"PINOCCHIO_HOST": "nowhere", "MIDITUTOR_LIBRARY": str(home), "APPDATA": str(tmp_path), "MIDITUTOR_TABLET_BOX": "",
                        "MIDITUTOR_SCORE_MASTER": str(tmp_path / real), "MIDITUTOR_SCORE_LIST_BACKUP": dest and str(tmp_path / dest)}.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(KeyboardInterrupt):
        score_sync.main(["--db", str(tmp_path / "list.db"), "run"])
    beat = json.loads((tmp_path / "list.beat.json").read_text())
    stuck = beat["stuck"]
    assert beat["backup"] == {}  # nothing went well yet
    assert started == ([str(tmp_path / dest)] if copied else [])
    assert copied == (not any("copied nowhere" in line for line in stuck))


def test_a_log_on_a_full_disk_stops_nothing(monkeypatch):
    class Full:
        def write(self, text):
            raise OSError(28, "no space left")

        flush = write
    monkeypatch.setattr(sys, "stdout", Full())
    score_sync.log("a line")


def test_a_save_that_breaks_off_never_counts_as_gone_well(b, monkeypatch):
    def broken(*a, **k):
        raise ValueError("broke off")

    monkeypatch.setattr(score_sync.subprocess, "run", broken)
    b.tried = 0.0
    b.look()
    b.thread.join()
    b.look()
    assert b.stuck() == ["backup: save failed: broke off"] and "save" not in b.good


def test_a_list_that_cant_be_looked_at_is_named_until_it_can(b, monkeypatch):
    def held():
        raise score_sync.sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(b, "state", held)
    b.look()
    assert b.stuck() == ["backup: the list can't be looked at: database is locked"]
    monkeypatch.undo()
    turn(b)
    assert b.stuck() == []


def test_a_clock_put_back_does_not_put_off_the_save(b, tmp_path):
    turn(b)
    b.master.start("q", PLAIN, "mac")
    b.tried = time.time() + 86400  # the last one was made while the clock was a day ahead
    b.look()
    assert b.thread
    b.thread.join()
    b.look()
    assert saves(tmp_path) == 2
