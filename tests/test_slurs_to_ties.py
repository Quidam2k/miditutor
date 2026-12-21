"""homr's ties written as slurs become ties; real phrasing slurs stay (#8334)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import slurs_to_ties as st  # noqa: E402


def _note(step, octave, duration=4, slur=None, staff=1, voice=1, chord=False):
    head = "<chord/>" if chord else ""
    slurs = "".join(f'<slur type="{kind}" number="{num}"/>' for kind, num in (slur or []))
    notations = f"<notations>{slurs}</notations>" if slurs else ""
    return (f"<note>{head}<pitch><step>{step}</step><octave>{octave}</octave></pitch>"
            f"<duration>{duration}</duration><voice>{voice}</voice><staff>{staff}</staff>{notations}</note>")


ATTRS = "<attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves></attributes>"


def _score(tmp_path, *measures):
    body = "".join(f'<measure number="{i}">{ATTRS if i == 1 else ""}{m}</measure>'
                   for i, m in enumerate(measures, 1))
    path = tmp_path / "s.musicxml"
    path.write_text('<?xml version="1.0"?><score-partwise><part-list/><part id="P1">'
                    f"{body}</part></score-partwise>", encoding="utf-8")
    return path


def _convert(path):
    score, report = st.convert(path)
    out = path.with_name("out.musicxml")
    score.write(out)
    return report, out.read_text(encoding="utf-8")


def test_same_pitch_slur_in_a_bar_becomes_a_tie(tmp_path):
    path = _score(tmp_path, _note("C", 4, 4, [("start", 1)]) + _note("C", 4, 4, [("stop", 1)]))
    report, text = _convert(path)
    assert report["converted"] == 1
    assert '<tie type="start"' in text and '<tie type="stop"' in text and "<tied" in text
    assert "<slur" not in text


def test_slur_across_the_bar_line_becomes_a_tie(tmp_path):
    path = _score(tmp_path, _note("C", 4, 8, [("start", 1)]), _note("C", 4, 2, [("stop", 1)]) + _note("D", 4, 6))
    report, text = _convert(path)
    assert report["converted"] == 1 and "<slur" not in text and text.count("<tie ") == 2


def test_phrasing_slur_over_other_notes_stays(tmp_path):
    path = _score(tmp_path, _note("C", 4, 2, [("start", 1)]) + _note("D", 4, 2) + _note("C", 4, 4, [("stop", 1)]))
    report, text = _convert(path)
    assert report["converted"] == 0 and text.count("<slur") == 2 and "<tie " not in text


def test_slur_between_different_pitches_stays(tmp_path):
    path = _score(tmp_path, _note("C", 4, 4, [("start", 1)]) + _note("D", 4, 4, [("stop", 1)]))
    report, text = _convert(path)
    assert report["candidates"] == 0 and text.count("<slur") == 2


def test_chord_slurred_to_the_same_chord_ties_both_pitches(tmp_path):
    first = _note("C", 4, 4, [("start", 1)]) + _note("E", 4, 4, [("start", 2)], chord=True)
    second = _note("C", 4, 4, [("stop", 1)]) + _note("E", 4, 4, [("stop", 2)], chord=True)
    report, text = _convert(_score(tmp_path, first + second))
    assert report["converted"] == 2 and "<slur" not in text
    assert text.count('<tie type="start"') == 2 and text.count('<tie type="stop"') == 2


def test_same_pitch_in_another_staff_stays(tmp_path):
    path = _score(tmp_path, _note("C", 4, 8, [("start", 1)]) + "<backup><duration>8</duration></backup>"
                  + _note("C", 4, 8, [("stop", 1)], staff=2, voice=2))
    report, text = _convert(path)
    assert report["candidates"] == 0 and text.count("<slur") == 2


def test_dry_run_leaves_the_file_and_write_backs_it_up(tmp_path):
    path = _score(tmp_path, _note("C", 4, 4, [("start", 1)]) + _note("C", 4, 4, [("stop", 1)]))
    before = path.read_bytes()
    assert st.main([str(path)]) == 0 and path.read_bytes() == before
    assert st.main([str(path), "--write"]) == 0
    assert (tmp_path / "s.pre-8334.musicxml").read_bytes() == before
    assert "<tie " in path.read_text(encoding="utf-8")
