"""push_repair.py: a repaired score never overwrites newer work on a box (#8380)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import push_repair  # noqa: E402


@pytest.fixture
def boxes(tmp_path):
    library, box = tmp_path / "library", tmp_path / "box"
    library.mkdir()
    box.mkdir()
    for folder, text in ((library, b"new layout"), (box, b"old layout")):
        (folder / "review").mkdir()
        for slug in ("same", "fingered"):
            (folder / "review" / f"{slug}.layout.json").write_bytes(text)
    for slug in ("same", "fingered", "gone"):
        (library / f"{slug}.pre-8380.musicxml").write_bytes(b"old " + slug.encode())
        (library / f"{slug}.musicxml").write_bytes(b"new " + slug.encode())
    (library / "other.musicxml").write_bytes(b"not repaired")
    (box / "same.musicxml").write_bytes(b"old same")
    (box / "fingered.musicxml").write_bytes(b"old fingered + his fingering")
    return library, box


def run(boxes, *flags):
    library, box = boxes
    return push_repair.main(["8380", "--to", str(box), "--library", str(library), *flags])


def test_without_go_nothing_is_written(boxes, capsys):
    before = {p: p.read_bytes() for p in boxes[1].rglob("*") if p.is_file()}
    assert run(boxes) == 3
    assert {p: p.read_bytes() for p in boxes[1].rglob("*") if p.is_file()} == before
    assert "same.musicxml: would push" in capsys.readouterr().out


def test_pushes_only_the_untouched_copy_and_lists_the_rest(boxes, capsys):
    box = boxes[1]
    assert run(boxes, "--go") == 3
    assert (box / "same.musicxml").read_bytes() == b"new same"
    assert (box / "same.pre-8380.musicxml").read_bytes() == b"old same"
    assert (box / "fingered.musicxml").read_bytes() == b"old fingered + his fingering"
    assert not (box / "fingered.pre-8380.musicxml").exists()
    assert not (box / "gone.musicxml").exists()
    assert (box / "review/same.layout.json").read_bytes() == b"new layout"
    assert (box / "review/fingered.layout.json").read_bytes() == b"old layout"
    out = capsys.readouterr().out
    assert "fingered.musicxml: skip: that box's copy has changed" in out
    assert "gone.musicxml: skip: not on that box" in out


def test_a_second_run_leaves_a_pushed_copy_and_its_backup_alone(boxes):
    run(boxes, "--go")
    run(boxes, "--go")
    assert (boxes[1] / "same.pre-8380.musicxml").read_bytes() == b"old same"


def test_undo_puts_back_the_old_score_but_not_over_new_fingering(boxes):
    box = boxes[1]
    run(boxes, "--go")
    assert run(boxes, "--undo") == 3
    assert (box / "same.musicxml").read_bytes() == b"old same"
    assert (box / "review/same.layout.json").read_bytes() == b"old layout"
    run(boxes, "--go")
    (box / "same.musicxml").write_bytes(b"new same + his fingering")
    run(boxes, "--undo")
    assert (box / "same.musicxml").read_bytes() == b"new same + his fingering"


def test_what_was_put_there_is_remembered_for_review_and_sync(boxes):
    library, folder = boxes
    box = push_repair.Folder(folder, "mac-base")
    push_repair.push(library, "8380", box)
    base = library / "review/mac-base/same.musicxml"
    assert base.read_bytes() == b"new same"
    assert not (library / "review/mac-base/fingered.musicxml").exists()
    sent = base.parent / "sent"
    assert [p.read_bytes() for p in sent.iterdir()] == [b"old same"]
    push_repair.push(library, "8380", box, undo=True)
    assert base.read_bytes() == b"old same"
    assert sorted(p.read_bytes() for p in sent.iterdir()) == [b"new same", b"old same"]


def test_no_repair_is_pushed_when_the_scores_are_built_from_the_list(boxes):
    """#8543"""
    library, box = boxes
    before = {p.name: p.read_bytes() for p in box.glob("*.musicxml")}
    (library / "master").mkdir()
    with pytest.raises(SystemExit, match="built from the list"):
        run(boxes, "--go")
    assert {p.name: p.read_bytes() for p in box.glob("*.musicxml")} == before
