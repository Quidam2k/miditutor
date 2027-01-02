"""#9102: set_fingering.py edits a grace note only with --grace, and never in place of its main note."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import set_fingering  # noqa: E402


def _note(step, finger=None, grace=False):
    fingering = f"<notations><technical><fingering>{finger}</fingering></technical></notations>" if finger else ""
    return (f"<note>{'<grace/>' if grace else ''}<pitch><step>{step}</step><octave>5</octave></pitch>"
            f"{'' if grace else '<duration>2</duration>'}{fingering}</note>")


# Bar 1: grace D5 (finger 2) before E5 (3). Bar 2: grace E5 (none) before E5 (4).
SCORE = ('<?xml version="1.0"?><score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">'
         '<measure number="1"><attributes><divisions>1</divisions></attributes>'
         + _note("D", "2", True) + _note("E", "3") + '</measure><measure number="2">'
         + _note("E", None, True) + _note("E", "4") + "</measure></part></score-partwise>")
D5, E5 = 74, 76


def _fingers(path):
    import re
    return re.findall(r"<fingering>(\d)</fingering>", path.read_text(encoding="utf-8"))


@pytest.fixture
def score(tmp_path):
    path = tmp_path / "s.musicxml"
    path.write_text(SCORE, encoding="utf-8")
    return path


def test_grace_only_with_flag(score):
    with pytest.raises(ValueError, match="no such note"):
        set_fingering.set_fingering(str(score), 1, 1, 0, D5, "1")
    set_fingering.set_fingering(str(score), 1, 1, 0, D5, "1", grace=True)
    assert _fingers(score) == ["1", "3", "4"]
    assert "was 2" in score.read_text(encoding="utf-8")


def test_same_pitch_grace_and_main_apart(score):
    set_fingering.set_fingering(str(score), 2, 1, 0, E5, "5")
    assert _fingers(score) == ["2", "3", "5"]
    set_fingering.set_fingering(str(score), 2, 1, 0, E5, "1", grace=True)
    assert _fingers(score) == ["2", "3", "1", "5"]
    set_fingering.set_fingering(str(score), 2, 1, 0, E5, None, grace=True)
    assert _fingers(score) == ["2", "3", "5"]


def test_cli_flag(score):
    assert set_fingering.main([str(score), "1", "1", "0", str(D5), "4", "--grace"]) == 0
    assert _fingers(score) == ["4", "3", "4"]
    assert set_fingering.main([str(score), "1", "1", "0", str(D5), "4"]) == 2
