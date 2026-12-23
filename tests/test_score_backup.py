"""#8543: the list comes back from its text copy alone, with every edit, and a bad copy is refused."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
from score_backup import TABLES, as_files, check, main, restore, write  # noqa: E402
from score_notes import FINGER, TIE  # noqa: E402
from test_score_master import A1, A2, Device, marks, opened, score  # noqa: E402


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
    m.db.execute("INSERT INTO placed VALUES ('mac', 'p', 'aa')")
    m.db.execute("INSERT INTO arrived VALUES ('mac incoming/p.1.musicxml aa')")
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
    assert run("check", there) == 0
    assert main(["restore", str(there), str(tmp_path / "new.db")]) == 0
    assert main(["restore", str(there), str(tmp_path / "new.db")]) == 2
    back = opened(tmp_path / "new.db")
    assert marks(back.build("p")) == marks(full.build("p"))
    back.db.close()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))  # the test folder may itself be inside some repo
    assert run("save", tmp_path / "nowhere") == 2 and not (tmp_path / "nowhere").exists()
