"""#9068: set_fingering.py keeps the score's own finger on a note he changes, like fingering.ts."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import set_fingering  # noqa: E402

SCORE = """<?xml version="1.0"?><score-partwise><part-list><score-part id="P1"/></part-list><part id="P1">
<measure number="1"><attributes><divisions>1</divisions></attributes>
<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><notations><technical><fingering>3</fingering></technical></notations></note>
<note><pitch><step>D</step><octave>4</octave></pitch><duration>1</duration></note>
</measure></part></score-partwise>"""


def run(tmp_path, *edits):
    path = tmp_path / "s.musicxml"
    path.write_text(SCORE, encoding="utf-8")
    for onset, midi, mark in edits:
        set_fingering.set_fingering(str(path), 1, 1, onset, midi, mark)
    return path.read_text(encoding="utf-8")


def test_original_survives_two_changes_and_goes_when_set_back(tmp_path):
    text = run(tmp_path, (0, 60, "4"), (0, 60, "5"))
    assert ">was 3<" in text and ">was 4<" not in text
    text = run(tmp_path, (0, 60, "4"), (0, 60, "3"))
    assert "was " not in text and "<play" not in text


def test_added_and_removed(tmp_path):
    assert ">was -<" in run(tmp_path, (1, 62, "2"))
    assert "was " not in run(tmp_path, (1, 62, "2"), (1, 62, None))
    assert ">was 3<" in run(tmp_path, (0, 60, None))


def test_tie_mark_is_a_separate_thing(tmp_path):
    text = run(tmp_path, (0, 60, "hold"), (0, 60, "4"), (0, 60, "3"))
    assert ">hold<" in text and "was " not in text
    text = run(tmp_path, (0, 60, "4"), (0, 60, "hold"), (0, 60, "unhold"))
    assert ">was 3<" in text and ">hold<" not in text


def test_put_back_after_a_clear_drops_the_record(tmp_path):
    """#9146: the app's "Clear override" after a change and a clear sends the score's own digit;
    the desk copy must end with no record, as fingering.ts does."""
    text = run(tmp_path, (0, 60, "4"), (0, 60, None))
    assert ">was 3<" in text and "<fingering>" not in text
    text = run(tmp_path, (0, 60, "4"), (0, 60, None), (0, 60, "3"))
    assert "was " not in text and "<fingering>3</fingering>" in text
