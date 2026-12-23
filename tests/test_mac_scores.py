"""mac_scores.py compare: what changed for him between two copies of the Mac's scores (#8535)."""
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "mac_scores.py"
HOLD = '<play><other-play type="miditutor">hold</other-play></play>'
SCORE = ('<score-partwise><part id="P1"><measure number="1"><note><pitch><step>C</step><octave>4</octave></pitch>'
         "<duration>1</duration>{}</note></measure></part></score-partwise>")


def compare(tmp_path, before, after):
    for name, scores in (("before", before), ("after", after)):
        (tmp_path / name).mkdir()
        for file, text in scores.items():
            (tmp_path / name / file).write_text(text, encoding="utf-8")
    done = subprocess.run([sys.executable, str(SCRIPT), "compare", str(tmp_path / "before"), str(tmp_path / "after")],
                          capture_output=True, text=True)
    return done.returncode, done.stdout


def test_formatting_alone_is_not_a_change(tmp_path):
    code, out = compare(tmp_path, {"a.musicxml": SCORE.format(HOLD)}, {"a.musicxml": SCORE.format(HOLD).replace("<note>", "\n  <note>")})
    assert code == 0
    assert "File rewritten: a.musicxml" in out and "No note, finger or tie changed." in out


def test_a_lost_tie_and_a_missing_score_are_listed(tmp_path):
    code, out = compare(tmp_path, {"a.musicxml": SCORE.format(HOLD), "b.musicxml": SCORE.format("")}, {"a.musicxml": SCORE.format("")})
    assert code == 3
    assert "a.musicxml, bar 1, note 1: " in out and "tied to previous" in out
    assert "b.musicxml: GONE" in out
