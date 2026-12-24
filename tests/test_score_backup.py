"""#8543: the list comes back from its text copy alone, with every edit, and a bad copy is refused."""
import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
import backup_review  # noqa: E402
from score_backup import TABLES, as_files, check, main, restore, write  # noqa: E402
import score_master  # noqa: E402
from score_master import Master, now_ms  # noqa: E402
from score_notes import FINGER, TIE  # noqa: E402
from test_score_master import A1, A2, Device, a_waiting_one, marks, opened, score  # noqa: E402


@pytest.fixture
def full(tmp_path):
    """A list with something in every table."""
    m = opened(tmp_path / "list.db")
    m.start("p", score("A4q1 ~A4q2 C5h").replace(b"\n", b"\r\n"), "mac")
    m.start("Für Elise / 2", score("E5q4"), "mac")
    mac, tablet = Device(m, "mac"), Device(m, "tablet")
    m.receive(mac.tap(A1, "3", made=2000))
    m.receive(tablet.tap(A1, "2", made=1000))
    m.receive(mac.tap(A2, "", TIE))
    m.receive({"id": "\ud800", "piece": "p"})
    m.db.execute("INSERT INTO placed VALUES ('mac', 'p', 'aa', 1)")
    m.db.execute("INSERT INTO held VALUES ('mac incoming/p.1.musicxml aa', 'p', 'no', 1)")
    m.db.execute("INSERT INTO arrived VALUES ('mac incoming/p.1.musicxml aa')")
    m.db.execute("INSERT INTO found VALUES ('x', 'p', 'aa', '1/1/0/69', 1)")
    m.register("p", score("A4q ~A4q D5h"), "tablet")
    m.put("p", m.get("p").replace(b"<step>C</step>", b"<step>B</step>"), "tool")
    yield m
    m.db.close()


def test_everything_comes_back_from_the_text_alone(full, tmp_path):
    dest = tmp_path / "copy"
    assert all(full.db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES)
    write(as_files(full), dest)
    assert check(full, dest) == []
    back = restore(dest, tmp_path / "new.db")
    for piece in full.pieces():
        assert back.build(piece) == full.build(piece)
        a, b = full.settle(piece), back.settle(piece)
        assert (a.marks, a.waiting, a.replaced, a.number) == (b.marks, b.waiting, b.replaced, b.number)
        assert [(x["id"], y["id"]) for x, y in a.unseen] == [(x["id"], y["id"]) for x, y in b.unseen]
    # The removal is still one, and a tap he already sent is still known.
    assert back.settle("p").standing[A2, TIE]["value"] == ""
    assert back.ids[:-1] == full.ids and len(back.ids) == len(full.ids) + 1
    back.db.close()


def test_a_tap_from_after_the_copy_counts_when_it_is_sent_again(full, tmp_path):
    dest = tmp_path / "copy"
    write(as_files(full), dest)
    mac, tablet = Device(full, "mac"), Device(full, "tablet")
    mac.counter = tablet.counter = 10
    late = mac.tap(A1, "5", made=5000)
    full.receive(late)
    assert check(full, dest)  # it says so when the copy is behind
    back = restore(dest, tmp_path / "new.db")
    tablet.master = back
    tablet.look()
    back.receive(tablet.tap(A1, "4", made=9000))
    assert back.receive(late) == "stored"
    s = back.settle("p")
    assert s.marks[A1, FINGER] == "4"
    back.db.close()


@pytest.mark.parametrize("harm", ["cut", "gone", "score", "table"])
def test_a_copy_that_is_not_whole_is_refused_and_leaves_no_list(full, tmp_path, harm):
    dest, new = tmp_path / "copy", tmp_path / "new.db"
    write(as_files(full), dest)
    edits = dest / "edits.jsonl"
    if harm == "cut":
        edits.write_bytes(edits.read_bytes()[:-30])
    elif harm == "gone":
        edits.unlink()
    elif harm == "score":
        s = next((dest / "scores").iterdir())
        s.write_bytes(s.read_bytes().replace(b"\r\n", b"\n") + b" ")
    else:
        sums = json.loads((dest / "sums.json").read_text())
        del sums["edits.jsonl"]
        (dest / "sums.json").write_text(json.dumps(sums))
    with pytest.raises(ValueError):
        restore(dest, new)
    assert not new.exists()


def test_a_list_that_is_there_is_never_written_over(full, tmp_path):
    dest, new = tmp_path / "copy", tmp_path / "there.db"
    write(as_files(full), dest)
    new.write_bytes(b"his")
    with pytest.raises(FileExistsError):
        restore(dest, new)
    assert new.read_bytes() == b"his"


def test_over_an_empty_file_a_restore_needs_nobody(full, tmp_path):
    """What a full disk leaves. Whatever goes wrong, the file stays: without one `import` would start a new list."""
    dest, new = tmp_path / "copy", tmp_path / "there.db"
    write(as_files(full), dest)
    new.touch()
    edits = (dest / "edits.jsonl").read_bytes()
    (dest / "edits.jsonl").write_bytes(edits[:-30])
    with pytest.raises(ValueError):
        restore(dest, new)
    assert new.read_bytes() == b""
    (dest / "edits.jsonl").write_bytes(edits.replace(b'"finger"', b'"fing"', 1))
    sums = json.loads((dest / "sums.json").read_text())
    (dest / "sums.json").write_text(json.dumps(sums | {"edits.jsonl": hashlib.sha256(b'{"nothing": 1}').hexdigest()}))
    (dest / "edits.jsonl").write_bytes(b'{"nothing": 1}')
    with pytest.raises(sqlite3.Error):  # halfway
        restore(dest, new)
    assert new.read_bytes() == b""
    write(as_files(full), dest)
    assert main(["restore", str(dest), str(new)]) == 0
    back = opened(new)
    assert back.build("p") == full.build("p")
    back.db.close()


@pytest.mark.parametrize("there", [True, False], ids=["over an empty file", "where nothing is"])
def test_a_restore_that_is_killed_halfway_leaves_nothing_that_passes_for_a_list(full, tmp_path, there):
    dest, new = tmp_path / "copy", tmp_path / "there.db"
    write(as_files(full), dest)
    if there:
        new.touch()
    code = ("import os, sys; sys.path.insert(0, sys.argv[1])\n"
            "import score_backup as b\n"
            "real, calls = b.Master.renew, []\n"
            "def renew(self):\n"
            "    calls.append(1)\n"
            "    return real(self) if len(calls) == 1 else os._exit(9)  # the second time everything is in\n"
            "b.Master.renew = renew\n"
            "b.main(['restore', sys.argv[2], sys.argv[3]])")
    assert subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts"), str(dest), str(new)]).returncode == 9
    assert (new.read_bytes() == b"") if there else not new.exists()
    assert main(["restore", str(dest), str(new)]) == 0
    back = opened(new)
    assert back.pieces() == full.pieces() and len(back.ids) == len(full.ids) + 1
    back.db.close()


@pytest.mark.parametrize("there", [True, False], ids=["beside an empty file", "where nothing is"])
def test_what_a_killed_write_left_never_gets_into_the_restored_list(full, tmp_path, there):
    """sqlite would put the old pages of a left-over journal into whatever list lies beside it."""
    dest, new, old = tmp_path / "copy", tmp_path / "there.db", sqlite3.connect(tmp_path / "old.db", isolation_level=None)
    old.execute("CREATE TABLE t (a)")
    old.executemany("INSERT INTO t VALUES (?)", [("x" * 900,)] * 300)
    old.execute("PRAGMA cache_size = 2")
    old.execute("BEGIN")
    old.execute("UPDATE t SET a = ?", ("y" * 900,))
    journal = (tmp_path / "old.db-journal").read_bytes()
    old.close()
    assert len(journal) > 100_000 and any(journal[:8])
    write(as_files(full), dest)
    if there:
        new.touch()
    (tmp_path / "there.db-journal").write_bytes(journal)
    assert main(["restore", str(dest), str(new)]) == 0
    back = opened(new)
    assert back.pieces() == full.pieces() and back.build("p") == full.build("p")
    assert back.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    back.db.close()
    assert [p.read_bytes() for p in tmp_path.glob("there.db-journal.*")] == [journal]  # kept, for whoever looks into it


def test_a_full_disk_is_said_in_words(full, tmp_path, monkeypatch, capsys):
    dest = tmp_path / "copy"
    write(as_files(full), dest)

    def no_room(self, *a):
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(Master, "renew", no_room)
    assert main(["restore", str(dest), str(tmp_path / "new.db")]) == 2
    assert "REFUSED: database or disk is full" in capsys.readouterr().err and not (tmp_path / "new.db").exists()


def test_the_refusal_says_what_to_move_first(full, tmp_path, capsys):
    dest, new = tmp_path / "copy", tmp_path / "there.db"
    write(as_files(full), dest)
    new.write_bytes(b"damaged")
    assert main(["restore", str(dest), str(new)]) == 2
    said = capsys.readouterr().err
    assert str(new) in said and "rename" in said and "Errno" not in said
    new.rename(tmp_path / "there-damaged.db")
    assert main(["restore", str(dest), str(new)]) == 0


def test_ok_is_only_said_of_a_copy_that_is_committed_and_pushed(full, tmp_path, capsys):
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path / "repo"), *map(str, a)], check=True, capture_output=True, text=True).stdout  # noqa: E731
    (tmp_path / "repo").mkdir()
    git("init", "-q")
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.invalid")
    dest = tmp_path / "repo" / "list"
    db = full.db.execute("PRAGMA database_list").fetchone()["file"]

    def save(to=dest) -> dict | int:
        code = main(["--db", db, "save", str(to)])
        out = capsys.readouterr().out
        return code if not out else json.loads(out) | {"code": code}
    # A commit that fails once is made the next time, though nothing in the list changed since.
    hook = tmp_path / "repo" / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_bytes(b"#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert save()["ok"] is False
    hook.unlink()
    again = save()
    assert again["committed"] is True and again["changed"] == 0
    assert (again["ok"], again["pushed"], again["code"]) == (False, False, 1)  # nowhere to push to
    (tmp_path / "repo" / ".gitignore").write_text("*.musicxml\n")
    full.start("new", score("C5q"), "mac")
    assert "ignore" in save()["error"]
    # Nothing but a folder of its own.
    (tmp_path / "repo" / "someone").mkdir()
    (tmp_path / "repo" / "someone" / "draft.md").write_text("not ready")
    assert save(tmp_path / "repo") == save(tmp_path / "repo" / "someone") == 2
    assert not (tmp_path / "repo" / ".gitattributes").exists() and (tmp_path / "repo" / "someone" / "draft.md").read_text() == "not ready"


def a_repo(folder: Path):
    git = lambda *a: subprocess.run(["git", "-C", str(folder), *map(str, a)], check=True, capture_output=True, text=True).stdout  # noqa: E731
    subprocess.run(["git", "init", "-q", "--bare", str(folder) + ".far"], check=True, capture_output=True)
    folder.mkdir()
    for a in (("init", "-q"), ("config", "user.name", "t"), ("config", "user.email", "t@example.invalid"), ("remote", "add", "origin", f"{folder}.far"),
              ("commit", "-qm", "start", "--allow-empty"), ("push", "-q", "-u", "origin", "HEAD")):
        git(*a)
    return git


@pytest.mark.parametrize("harm", ["empty", "a new one", "an older one", "one without the last repair", "one without a repair back", "one without a placing"])
def test_a_list_that_lost_something_never_takes_the_place_of_a_good_copy(full, tmp_path, capsys, harm):
    git, dest = a_repo(tmp_path / "repo"), tmp_path / "repo" / "list"
    db = full.db.execute("PRAGMA database_list").fetchone()["file"]
    older = opened(tmp_path / "older.db")
    if harm == "one without a placing":
        waits = a_waiting_one(full, device="away")
    full.db.backup(older.db)
    if harm.endswith(("last repair", "repair back")):  # back: to notes that both lists know
        full.put("p", full.get("p").replace(b"<step>B</step>", b"<step>E</step>" if "last" in harm else b"<step>C</step>"), "tool")
        assert (full.head("p") in {r["notes"] for r in older.db.execute("SELECT notes FROM versions")}) == ("back" in harm)
    elif harm == "one without a placing":
        full.place("p", waits, A2)
    else:
        full.receive(Device(full, "late").tap(A1, "5", made=9000))
    assert main(["--db", db, "save", str(dest)]) == 0
    copy, head = {p: p.read_bytes() for p in dest.rglob("*") if p.is_file()}, git("rev-parse", "HEAD")
    if harm.startswith(("an older", "one without")):
        now = tmp_path / "older.db"
    else:
        now = tmp_path / "now.db"
        if harm == "empty":
            now.write_bytes(b"")
        else:
            m = opened(now)
            m.start("p", score("A4q1 ~A4q2 C5h"), "mac")
            m.db.close()
    capsys.readouterr()
    assert main(["--db", str(now), "save", str(dest)]) == 2
    assert "REFUSED" in capsys.readouterr().err
    assert {p: p.read_bytes() for p in dest.rglob("*") if p.is_file()} == copy and git("rev-parse", "HEAD") == head
    if harm == "an older one":  # put back on purpose: git still has the later one
        assert main(["--db", str(now), "save", str(dest), "--fewer"]) == 0 and check(older, dest) == []
    older.db.close()


@pytest.mark.parametrize("clock", ["goes on", "is put back"])
def test_the_list_that_goes_on_is_never_refused(full, tmp_path, monkeypatch, clock):
    """Each repair and each placing done once more takes the place of the one before, whatever the time is by then."""
    if clock == "is put back":
        times = iter(range(now_ms(), 0, -60_000))
        monkeypatch.setattr(score_master, "now_ms", lambda: next(times))
    a_repo(tmp_path / "repo")
    dest, db = tmp_path / "repo" / "list", full.db.execute("PRAGMA database_list").fetchone()["file"]
    save = lambda: main(["--db", db, "save", str(dest)])  # noqa: E731
    id = a_waiting_one(full, device="away")
    assert save() == 0
    for was, to, key in ((b"B", b"C", A1), (b"C", b"B", A2), (b"B", b"C", A1)):
        full.put("p", full.get("p").replace(b"<step>%s</step>" % was, b"<step>%s</step>" % to), "tool")
        full.place("p", id, key)
        assert save() == 0


def test_a_copy_cut_off_halfway_is_made_whole_by_the_next_save(full, tmp_path):
    a_repo(tmp_path / "repo")
    dest, db = tmp_path / "repo" / "list", full.db.execute("PRAGMA database_list").fetchone()["file"]
    assert main(["--db", db, "save", str(dest)]) == 0
    edits = dest / "edits.jsonl"
    edits.write_bytes(edits.read_bytes()[:-30])
    assert main(["--db", db, "save", str(dest)]) == 0 and check(full, dest) == []


def test_ok_is_not_said_when_git_left_a_file_out(full, tmp_path, monkeypatch, capsys):
    a_repo(tmp_path / "repo")
    dest, db = tmp_path / "repo" / "list", full.db.execute("PRAGMA database_list").fetchone()["file"]
    assert main(["--db", db, "save", str(dest)]) == 0
    real = backup_review.git
    monkeypatch.setattr(backup_review, "git", lambda repo, *a: subprocess.CompletedProcess(a, 128, "", "fatal: no space") if a[0] == "add" else real(repo, *a))
    full.start("new", score("C5q"), "mac")
    capsys.readouterr()
    assert main(["--db", db, "save", str(dest)]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
    monkeypatch.setattr(backup_review, "git", real)
    assert main(["--db", db, "save", str(dest)]) == 0


def test_through_git_on_a_computer_that_changes_line_ends(full, tmp_path, capsys, monkeypatch):
    """Commit and push only our folder; a clone gives the very same bytes, and from it the same scores."""
    git = lambda *a: subprocess.run(["git", *map(str, a)], check=True, capture_output=True, text=True).stdout  # noqa: E731
    git("init", "-q", "--bare", tmp_path / "far.git")
    repo = tmp_path / "repo"
    git("clone", "-q", tmp_path / "far.git", repo)
    for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"), ("core.autocrlf", "true")):
        git("-C", repo, "config", key, value)
    (repo / "other.txt").write_text("someone else's\n")
    git("-C", repo, "add", "other.txt")
    git("-C", repo, "commit", "-qm", "start", "--allow-empty")
    git("-C", repo, "push", "-q", "-u", "origin", "HEAD")
    (repo / "other.txt").write_text("someone else's, not ready\n")
    db = full.db.execute("PRAGMA database_list").fetchone()["file"]
    run = lambda *a: main(["--db", db, *map(str, a)])  # noqa: E731
    dest = repo / "miditutor" / "score-list"
    assert run("save", dest) == 0
    assert json.loads(capsys.readouterr().out)["pushed"] is True
    assert run("save", dest) == 0 and json.loads(capsys.readouterr().out)["changed"] == 0
    assert "other.txt" in git("-C", repo, "status", "--short")
    clone = tmp_path / "clone"
    git("clone", "-q", "-c", "core.autocrlf=true", tmp_path / "far.git", clone)
    there = clone / "miditutor" / "score-list"
    capsys.readouterr()
    assert run("check", there) == run("check", dest) == 0
    assert main(["restore", str(there), str(tmp_path / "new.db")]) == 0
    assert main(["restore", str(there), str(tmp_path / "new.db")]) == 2
    back = opened(tmp_path / "new.db")
    assert marks(back.build("p")) == marks(full.build("p"))
    back.db.close()
    # It is the other disk's copy that is looked at: this one's says nothing about that.
    full.receive(Device(full, "late").tap(A1, "5", made=9000))
    write(as_files(full), dest)
    assert check(full, dest) == [] and run("check", dest) == 1
    assert run("save", dest) == run("check", dest) == 0
    (tmp_path / "far.git").rename(tmp_path / "away.git")
    assert run("check", dest) == 2 and "REFUSED" in capsys.readouterr().err
    (tmp_path / "away.git").rename(tmp_path / "far.git")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))  # the test folder may itself be inside some repo
    assert run("save", tmp_path / "nowhere") == 2 and not (tmp_path / "nowhere").exists()
