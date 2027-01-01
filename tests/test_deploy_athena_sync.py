"""#9039: Athena's sync keeps scores current and never loses his flags (review/outbox.jsonl)."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import deploy_athena as da  # noqa: E402
import review_outbox_home as home  # noqa: E402

FLAG = {"slug": "tune", "id": "flag-1", "kind": "mark", "ts": 1}


@pytest.fixture
def world(tmp_path, monkeypatch):
    lib, athena = tmp_path / "lib", tmp_path / "athena"
    (lib / "review" / "tune.proposals").mkdir(parents=True)
    (lib / "review-pages" / "tune").mkdir(parents=True)
    (lib / "tune.musicxml").write_text("<new/>")
    (lib / "tune.pre-1.musicxml").write_text("<backup/>")
    (lib / "trust.json").write_text("{}")
    (lib / "review" / "tune.layout.json").write_text("{}")
    (lib / "review" / "tune.events.jsonl").write_text('{"id":"e1"}\n')
    (lib / "review" / "tune.proposals" / "p1.json").write_text("{}")
    (lib / "review" / "outbox.jsonl").write_text("desk's own, never sent\n")
    (lib / "review-pages" / "tune" / "s1.jpg").write_bytes(b"jpg")
    (athena / "pieces" / "review").mkdir(parents=True)
    (athena / "pieces" / "tune.musicxml").write_text("<old/>")
    os.utime(athena / "pieces" / "tune.musicxml", (1_700_000_000, 1_700_000_000))  # an earlier copy
    (athena / "pieces" / "stray.pre-8699o.musicxml").write_text("left alone")
    (athena / "pieces" / da.OUTBOX).write_text(json.dumps(FLAG) + "\n")
    monkeypatch.setattr(da, "ATHENA", athena)
    monkeypatch.setattr(da, "LAST_RUN", tmp_path / "last.json")
    monkeypatch.setattr(da.localcfg, "get", lambda key, env=None, default=None: str(lib) if key == "library" else "mac")
    return lib, athena


def test_sync_copies_changed_files_and_never_touches_the_outbox(world):
    lib, athena = world
    before = (athena / "pieces" / da.OUTBOX).read_bytes()
    sent = []
    assert da.sync(send=lambda host, lines: (sent.extend(lines) or lines, 0, set())) == 0
    p = athena / "pieces"
    assert (p / "tune.musicxml").read_text() == "<new/>"
    for rel in ("trust.json", "review/tune.layout.json", "review/tune.events.jsonl",
                "review/tune.proposals/p1.json", "review-pages/tune/s1.jpg"):
        assert (p / rel).exists(), rel
    assert not (p / "tune.pre-1.musicxml").exists()
    assert (p / "stray.pre-8699o.musicxml").read_text() == "left alone"
    assert (p / da.OUTBOX).read_bytes() == before
    assert sent == [FLAG]
    assert not list(p.rglob("*.sync-tmp"))
    assert json.loads((lib.parent / "last.json").read_text())["copied"] == 6


def test_second_sync_copies_nothing(world, capsys):
    da.sync(send=lambda h, lines: ([], 1, set()))
    da.sync(send=lambda h, lines: ([], 1, set()))
    assert "sync: 0 file(s)" in capsys.readouterr().out.splitlines()[-2]


def test_mac_unreachable_keeps_the_flags(world, capsys):
    _, athena = world

    def down(host, lines):
        raise home.Failure("Could not reach mac")
    assert da.sync(send=down) == 0
    assert "flags stay on Athena" in capsys.readouterr().out
    assert json.loads((athena / "pieces" / da.OUTBOX).read_text()) == FLAG


def test_interrupted_copy_leaves_the_old_file(world, monkeypatch):
    _, athena = world
    monkeypatch.setattr(da.os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError("in use")))
    monkeypatch.setattr(da.time, "sleep", lambda s: None)
    assert da.sync(send=lambda h, lines: ([], 0, set())) == 1
    assert (athena / "pieces" / "tune.musicxml").read_text() == "<old/>"
    assert not list((athena / "pieces").rglob("*.sync-tmp"))


def test_drive_unreachable_does_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(da, "ATHENA", tmp_path / "nope")
    monkeypatch.setattr(da, "LAST_RUN", tmp_path / "last.json")
    assert da.sync(send=lambda h, lines: pytest.fail("no send")) == 0
    assert "can't be reached" in capsys.readouterr().out


@pytest.mark.parametrize("incoming,outgoing", [("new", "old"), ("old", "undone")])
def test_push_and_back_carry_the_outbox(world, incoming, outgoing):
    _, athena = world
    (athena / "app").mkdir()
    (athena / f"app.{incoming}").mkdir()
    (athena / f"pieces.{incoming}").mkdir()
    (athena / f"pieces.{incoming}" / "tune.musicxml").write_text("<swapped/>")
    da.swap(incoming, outgoing)
    assert json.loads((athena / "pieces" / da.OUTBOX).read_text()) == FLAG
    assert (athena / "pieces" / "tune.musicxml").read_text() == "<swapped/>"


def test_send_home_dedupes_and_checks_arrival():
    mac = {"old-1"}
    appended = []

    def append(host, lines):
        appended.extend(lines)
        mac.update(json.loads(line)["id"] for line in lines)
    box = [dict(FLAG, id="old-1"), FLAG, FLAG, {"bad": True}]
    sent, already, ids = home.send_home("mac", box, read_ids=lambda h, s: set(mac), append=append)
    assert [e["id"] for e in sent] == ["flag-1"] and already == 1 and len(appended) == 1
    assert "flag-1" in ids


def test_send_home_raises_when_a_line_does_not_arrive():
    with pytest.raises(home.Failure):
        home.send_home("mac", [FLAG], read_ids=lambda h, s: set(), append=lambda h, lines: None)
