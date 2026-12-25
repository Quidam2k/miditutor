"""#8699: omr_fix's retime (right notes, wrong timing) and the audit no longer flagging bars that are right."""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import omr_audit  # noqa: E402
import omr_fix  # noqa: E402
from annotate_scan import Score  # noqa: E402

_RT = {"op": "retime", "measure": 1}
_TRIP = "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>"


def _rt_note(step, duration, voice=1, staff=1, trip=False, mark="", chord=False, notations=""):
    notations += f'<tuplet type="{mark}"/>' if mark else ""
    return (
        f"<note>{'<chord/>' if chord else ''}<pitch><step>{step}</step><octave>4</octave></pitch>"
        f"<duration>{duration}</duration><voice>{voice}</voice>{_TRIP if trip else ''}<staff>{staff}</staff>"
        f"{f'<notations>{notations}</notations>' if notations else ''}</note>"
    )


def _rt_trip(steps, duration=2, **kw):
    return "".join(_rt_note(s, duration, trip=True, mark=m, **kw) for s, m in zip(steps, ("start", "", "stop")))


def _rt_back(duration):
    return f"<backup><duration>{duration}</duration></backup>"


def _rt_score(body, divisions=6):
    return (
        '<score-partwise><part-list><score-part id="P1"><part-name>P</part-name></score-part></part-list>'
        f'<part id="P1"><measure number="1"><attributes><divisions>{divisions}</divisions>'
        f"<time><beats>4</beats><beat-type>4</beat-type></time></attributes>{body}</measure></part></score-partwise>"
    )


def _retimed(body, *edits, divisions=6):
    return omr_fix.apply_edits(ET.fromstring(_rt_score(body, divisions)), list(edits) or [_RT]).find("part/measure")


def _rt_seen(measure):
    """(step, onset, duration, voice) of every note in document order."""
    now = start = 0
    seen = []
    for el in measure:
        length = int(el.findtext("duration", "0"))
        if el.tag == "backup":
            now -= length
        elif el.tag == "note":
            if el.find("chord") is None:
                start, now = now, now + length
            seen.append((el.findtext("pitch/step"), start, length, el.findtext("voice")))
    return seen


_RT_MADE_UP = _rt_trip("CDE") + _rt_note("F", 3) + _rt_note("G", 6) + _rt_note("A", 6)


@pytest.mark.parametrize("divisions", [6, 12])
def test_retime_writes_out_made_up_triplet(divisions):
    k = divisions // 6
    body = _rt_trip("CDE", 2 * k) + _rt_note("F", 3 * k) + _rt_note("G", 6 * k) + _rt_note("A", 6 * k)
    m = _retimed(body, divisions=divisions)
    assert [(s, on // k, d // k) for s, on, d, _ in _rt_seen(m)] == [
        ("C", 0, 3), ("D", 3, 3), ("E", 6, 3), ("F", 9, 3), ("G", 12, 6), ("A", 18, 6)
    ]
    assert m.find(".//time-modification") is None and m.find(".//notations") is None


def test_retime_joins_split_line():
    body = _rt_note("C", 6) + _rt_note("D", 6) + _rt_back(6) + _rt_note("E", 6, 2) + _rt_note("F", 6, 2)
    m = _retimed(body)
    assert _rt_seen(m) == [("C", 0, 6, "1"), ("D", 6, 6, "1"), ("E", 12, 6, "1"), ("F", 18, 6, "1")]
    assert m.find("backup") is None


def test_retime_keeps_genuine_triplet():
    m = _retimed(_rt_trip("CDE") + _rt_trip("FGA", 4) + _rt_note("B", 3))
    assert [d for _, _, d, _ in _rt_seen(m)] == [3, 3, 3, 4, 4, 4, 3]
    assert len(m.findall("note/time-modification")) == 3
    assert len(m.findall("note/notations/tuplet")) == 2


def test_retime_refuses_two_readings():
    with pytest.raises(ValueError, match="more than one way"):
        _retimed(_rt_trip("CDE") + _rt_trip("FGA") + _rt_note("B", 9))


def test_retime_refuses_short_bar():
    with pytest.raises(ValueError, match="does not fill"):
        _retimed(_rt_note("C", 6) + _rt_note("D", 6))


def test_retime_keeps_two_full_voices():
    m = _retimed(_RT_MADE_UP + _rt_back(21) + _rt_note("B", 24, 2))
    assert _rt_seen(m)[-1] == ("B", 0, 24, "2")
    assert {v for *_, v in _rt_seen(m)[:-1]} == {"1"}
    assert m.findtext("backup/duration") == "24"


def test_retime_keeps_chord_and_notations():
    marks = '<tied type="start"/><slur type="start"/><technical><fingering>2</fingering></technical>'
    body = (
        _rt_note("C", 2, trip=True, mark="start")
        + _rt_note("E", 2, trip=True, chord=True, notations=marks)
        + _rt_note("D", 2, trip=True)
        + _rt_note("E", 2, trip=True, mark="stop")
        + _rt_note("F", 3) + _rt_note("G", 6) + _rt_note("A", 6)
    )
    m = _retimed(body)
    member = m.findall("note")[1]
    assert member.find("chord") is not None and member.findtext("duration") == "3"
    assert [el.tag for el in member.find("notations")] == ["tied", "slur", "technical"]
    assert member.findtext("notations/technical/fingering") == "2"
    assert _rt_seen(m)[:2] == [("C", 0, 3, "1"), ("E", 0, 3, "1")]


def test_retime_moves_harmony_with_note_and_keeps_barline_last():
    harmony = "<harmony><root><root-step>G</root-step></root></harmony>"
    barline = '<barline location="right"><repeat direction="backward"/></barline>'
    body = _rt_note("C", 6) + _rt_note("D", 6) + _rt_back(6) + harmony + _rt_note("E", 6, 2) + _rt_note("F", 6, 2)
    children = list(_retimed(body + barline))
    at = [el.tag for el in children].index("harmony")
    assert children[at + 1].findtext("pitch/step") == "E"
    assert children[0].tag == "attributes" and children[-1].tag == "barline"


def test_retime_refuses_grace_note():
    grace = "<note><grace/><pitch><step>B</step><octave>4</octave></pitch><voice>1</voice></note>"
    with pytest.raises(ValueError, match="grace"):
        _retimed(grace + _RT_MADE_UP)


def test_retime_refuses_bar_in_time():
    with pytest.raises(ValueError, match="already in time"):
        _retimed("".join(_rt_note(s, 6) for s in "CDEF"))


def test_retime_keeps_pitches_and_order_per_staff():
    upper = _rt_note("C", 6) + _rt_note("D", 6) + _rt_back(6) + _rt_note("E", 6, 2) + _rt_note("F", 6, 2)
    lower = "".join(
        _rt_note(s, d, 5, 2, trip=d == 2, mark=mark)
        for s, d, mark in [("G", 2, "start"), ("A", 2, ""), ("B", 2, "stop"), ("C", 3, ""), ("D", 6, ""), ("E", 6, "")]
    )
    body = upper + _rt_back(24) + lower

    def pitches(measure):
        return [
            [n.findtext("pitch/step") for n in measure.findall("note") if n.findtext("staff") == staff]
            for staff in ("1", "2")
        ]

    original = ET.fromstring(_rt_score(body)).find("part/measure")
    m = _retimed(body)
    assert pitches(m) == pitches(original)
    assert len(m.findall("note")) == len(original.findall("note"))


def test_retime_honours_earlier_set_time():
    body = _rt_trip("CDE") + _rt_note("F", 3) + _rt_note("G", 6)
    m = _retimed(body, {"op": "set_time", "measure": 1, "beats": 3, "beat_type": 4}, _RT)
    assert [on for _, on, _, _ in _rt_seen(m)] == [0, 3, 6, 9, 12]

def test_retime_counts_in_half_units_when_a_written_length_would_not_be_whole():
    """Banks of the Ohio bar 11: a triplet eighth of 1 unit is 1.5 units written out."""
    body = _rt_trip("CDE", 1) + _rt_note("F", 3) + _rt_trip("GAB", 1) + _rt_note("C", 3)  # 1 + 1 + 1 + 1 beats
    with pytest.raises(ValueError, match="already in time"):
        _retimed(body, divisions=3)
    short = _rt_trip("CDE", 1) + _rt_trip("GAB", 1) + _rt_note("F", 3)  # 3 beats; both triplets written out: 4
    second = f'<measure number="2">{_rt_note("C", 12)}</measure></part>'
    root = ET.fromstring(_rt_score(short, 3).replace("</part>", second))
    first, after = omr_fix.apply_edits(root, [_RT]).findall("part/measure")
    assert first.findtext("attributes/divisions") == "6"
    assert [(s, on, d) for s, on, d, _ in _rt_seen(first)] == [
        ("C", 0, 3), ("D", 3, 3), ("E", 6, 3), ("G", 9, 3), ("A", 12, 3), ("B", 15, 3), ("F", 18, 6)]
    assert after.findtext("note/duration") == "24"  # the next bar still lasts four beats


def test_retime_drops_forward_and_stray_tuplets_to_the_scan():
    with pytest.raises(ValueError, match="forward"):
        _retimed(_rt_note("C", 6) + "<forward><duration>6</duration></forward>" + _rt_note("D", 12))
    with pytest.raises(ValueError, match="not a triplet"):
        _retimed(_RT_MADE_UP.replace("<actual-notes>3<", "<actual-notes>5<"))


@pytest.mark.parametrize("line", [
    # Four triplet eighths, an eighth, two quarters: C or F could be the plain one.
    _rt_note("C", 2, trip=True) + _rt_note("D", 2, trip=True) + _rt_note("E", 2, trip=True) + _rt_note("F", 2, trip=True)
    + _rt_note("G", 3) + _rt_note("A", 6) + _rt_note("B", 6),
    # The same under one bracket.
    _rt_note("C", 2, trip=True, mark="start") + _rt_note("D", 2, trip=True) + _rt_note("E", 2, trip=True)
    + _rt_note("F", 2, trip=True, mark="stop") + _rt_note("G", 3) + _rt_note("A", 6) + _rt_note("B", 6),
])
def test_retime_never_guesses_which_note_of_an_uneven_run_is_plain(line):
    with pytest.raises(ValueError, match="does not fill"):
        _retimed(line)


def test_retime_writes_out_an_uneven_run_when_all_of_it_goes():
    m = _retimed("".join(_rt_note(s, 2, trip=True) for s in "CDEF") + _rt_note("G", 12))
    assert [(on, d) for _, on, d, _ in _rt_seen(m)] == [(0, 3), (3, 3), (6, 3), (9, 3), (12, 12)]


def test_retime_refuses_a_join_the_file_times_contradict():
    body = _rt_note("C", 6) + _rt_note("E", 6) + _rt_note("F", 6) + _rt_back(12) + _rt_note("D", 6, 2)
    with pytest.raises(ValueError, match="disagree"):
        _retimed(body)


def test_retime_keeps_a_chord_symbol_at_the_end_of_its_own_voice():
    harmony = "<harmony><root><root-step>G</root-step></root></harmony>"
    children = list(_retimed(_RT_MADE_UP + harmony + _rt_back(21) + _rt_note("B", 24, 2)))
    at = [el.tag for el in children].index("harmony")
    assert children[at - 1].findtext("pitch/step") == "A" and children[at + 1].tag == "backup"


def _flags(tmp_path, *bars):
    """The timing flags of each bar; bars are (notes, barline) of 4/4 with 6 units a beat."""
    head = ("<attributes><divisions>6</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
            "<staves>2</staves></attributes>")
    path = tmp_path / "p.musicxml"
    path.write_text("<score-partwise><part-list/><part id='P1'>" + "".join(
        f"<measure number='{i}'>{head if i == 1 else ''}{bar}</measure>" for i, bar in enumerate(bars, 1))
        + "</part></score-partwise>", encoding="utf-8")
    return sorted({(f["measure"], f["staff"]) for f in omr_audit.lint_score(Score(path))
                   if f["check"] in ("bar_length", "short_voice")})


def _hand(length, staff):
    return _rt_note("C", length, 4 * staff - 3, staff)


FULL = _hand(24, 1) + _rt_back(24) + _hand(24, 2)
LEFT = _rt_back(24) + _hand(24, 2)
REPEAT = '<barline location="right"><repeat direction="backward"/></barline>'


@pytest.mark.parametrize("bar, flagged", [
    # O bar 2: the second of four beats sits in another voice, on time.
    (_rt_note("C", 6) + _rt_note("D", 6, 2) + _rt_note("E", 6) + _rt_note("F", 6) + LEFT, []),
    # The same with that beat at the wrong moment.
    (_rt_note("C", 6) + _rt_back(6) + _rt_note("D", 6, 2) + _rt_note("E", 6) + _rt_note("F", 6)
     + _rt_back(18) + _hand(24, 2), [(2, 1)]),
    # The Stormy Sea bar 2: left hand, then right hand.
    (_hand(12, 2) + _hand(12, 1), []),
    # Half a bar in both hands at once is not one shared line.
    (_hand(12, 1) + _rt_back(12) + _hand(12, 2), [(2, 1), (2, 2)]),
    # Notes that sound together are not a shared line: the left hand's first beat, then nothing.
    ("".join(_rt_note(s, 6) for s in "CDEF") + _rt_back(24) + _hand(6, 2), [(2, 2)]),
    ("".join(_rt_note(s, 6) for s in "CDEF") + _rt_back(24) + _rt_note("G", 6, 2) + _rt_back(6) + _hand(24, 2), [(2, 1)]),
    # One hand full, the other short: still wrong.
    (_hand(12, 1) + _rt_back(12) + _hand(24, 2), [(2, 1)]),
])
def test_audit_believes_one_line_shared_by_voices_or_hands(tmp_path, bar, flagged):
    assert _flags(tmp_path, FULL, bar, FULL) == flagged


def _short(units):
    return _hand(units, 1) + _rt_back(units) + _hand(units, 2)


@pytest.mark.parametrize("pickup, before, after, flagged", [
    (6, 18, 24, []),  # Oh Susanna: the repeat goes back to a one-beat pickup
    (24, 18, 6, []),  # the second half has its own pickup
    (24, 18, 24, [(3, 1), (3, 2)]),  # nothing makes up the missing beat
    (12, 18, 24, [(3, 1), (3, 2)]),  # nor does a pickup of the wrong length
])
def test_audit_believes_half_bars_at_a_repeat(tmp_path, pickup, before, after, flagged):
    assert _flags(tmp_path, _short(pickup), FULL, _short(before) + REPEAT, _short(after), FULL) == flagged


def _cross_staff(tmp_path, bar):
    path = tmp_path / "p.musicxml"
    path.write_text(_rt_score(bar), encoding="utf-8")
    return [f["measure"] for f in omr_audit.lint_score(Score(path)) if f["check"] == "cross_staff_tuplet"]


def test_audit_tells_two_hands_with_a_triplet_each_from_one_bracket_across_both(tmp_path):
    def both(right, left):  # note by note, the hands interleaved
        return "".join(_rt_note(s, 4, 5, 2, trip=True, mark=b) + _rt_back(4) + _rt_note(s, 4, trip=True, mark=a)
                       for s, a, b in zip("CDE", right, left)) + _rt_note("F", 12)
    assert _cross_staff(tmp_path, both(("start", "", "stop"), ("start", "", "stop"))) == []
    chord = both(("start", "", "stop"), ("start", "", "stop")).replace(  # a chord note repeats its head's bracket
        _rt_back(4), _rt_note("G", 4, 5, 2, trip=True, mark="start", chord=True) + _rt_back(4), 1)
    assert _cross_staff(tmp_path, chord) == []
    assert _cross_staff(tmp_path, both(("", "", "stop"), ("start", "", ""))) == [1]
