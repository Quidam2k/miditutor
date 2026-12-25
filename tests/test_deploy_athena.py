"""#6294: putting the tutor on Athena: swapped in whole, his data untouched, and a way back."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import deploy_athena as da  # noqa: E402


@pytest.fixture
def boxes(tmp_path, monkeypatch):
    here, there = tmp_path / "stage", tmp_path / "athena"
    monkeypatch.setattr(da, "ATHENA", there)
    monkeypatch.setattr(da, "robocopy", lambda src, dst: da.shutil.copytree(src, dst))
    put(here, "one")
    return here, there


def put(folder, text):
    for part in da.PARTS:
        (folder / part).mkdir(parents=True, exist_ok=True)
        (folder / part / "f.txt").write_text(text)


def now(there):
    return [(there / part / "f.txt").read_text() for part in da.PARTS]


def test_push_then_update_then_back_keeps_his_data(boxes):
    here, there = boxes
    da.push(here)
    (there / "data").mkdir()
    (there / "data" / "log").write_text("his")
    put(here, "two")
    da.push(here)
    assert now(there) == ["two", "two"]
    da.swap("old", "undone")
    assert now(there) == ["one", "one"]
    assert (there / "data" / "log").read_text() == "his"


def test_a_running_tutor_or_a_half_copy_changes_nothing(boxes, monkeypatch):
    here, there = boxes
    da.push(here)
    put(here, "two!")
    real = Path.rename

    def busy(self, target):
        if self == there / "pieces":
            raise PermissionError("in use")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", busy)
    with pytest.raises(SystemExit, match="put back as it was"):
        da.push(here)
    monkeypatch.setattr(Path, "rename", real)
    assert now(there) == ["one", "one"]
    for part in da.PARTS:
        da.shutil.rmtree(there / f"{part}.new")
    monkeypatch.setattr(da, "robocopy", lambda src, dst: dst.mkdir())
    with pytest.raises(SystemExit, match="did not arrive whole"):
        da.push(here)
    assert now(there) == ["one", "one"]


def test_backups_and_mixes_are_not_scores(tmp_path):
    for name in ("a.musicxml", "a.pre-8699.musicxml", "a-my-mix.musicxml", "b.mxl", "notes.txt"):
        (tmp_path / name).write_text("")
    assert [f.name for f in da.scores(tmp_path)] == ["a.musicxml", "b.mxl"]
