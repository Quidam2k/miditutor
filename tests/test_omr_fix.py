"""Tests for scripts/omr_fix.py (repairs applied to OMR MusicXML scores)."""
import importlib.util
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location("omr_fix", SCRIPTS / "omr_fix.py")
omr_fix = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(omr_fix)

HEADER = """<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
"""
FOOTER = "  </part>\n</score-partwise>\n"


def _note(pitch, dur, staff, voice=1, chord=False, rest=False):
    head = "<chord/>" if chord else ""
    if rest:
        body = "<rest/>"
    else:
        step, octave = pitch[0], pitch[-1]
        alter = "<alter>1</alter>" if "#" in pitch else ""
        body = f"<pitch><step>{step}</step>{alter}<octave>{octave}</octave></pitch>"
    return f"<note>{head}{body}<duration>{int(dur * 2)}</duration><voice>{voice}</voice><staff>{staff}</staff></note>"


def _measure(number, staff1, staff2, first=False):
    attrs = ""
    if first:
        attrs = ("<attributes><divisions>2</divisions><key><fifths>0</fifths></key>"
                 "<time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>"
                 "<clef number=\"1\"><sign>G</sign><line>2</line></clef>"
                 "<clef number=\"2\"><sign>F</sign><line>4</line></clef></attributes>")
    return (f'<measure number="{number}">{attrs}{staff1}'
            f"<backup><duration>8</duration></backup>{staff2}</measure>\n")


def _score(measures):
    body = "".join(_measure(i + 1, m[0], m[1], first=i == 0) for i, m in enumerate(measures))
    return HEADER + body + FOOTER


def _write(tmp_path, text, name="piece.musicxml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _root(text):
    return ET.fromstring(text.encode("utf-8"))


def _measures(root):
    return list(root.find("part"))


def _lane_total(measure, staff, voice="1"):
    total = 0
    for note in measure.findall("note"):
        if note.findtext("staff") == str(staff) and note.findtext("voice") == voice:
            if note.find("chord") is None:
                total += int(note.findtext("duration"))
    return total


BASE = [
    (_note("C5", 4, 1), _note("C3", 4, 2)),
    (_note("D5", 4, 1), _note("D3", 4, 2)),
    (_note("E5", 4, 1), _note("E3", 4, 2)),
]


def test_set_time_changes_meter_and_logs_old_value():
    logs = []
    out = omr_fix.apply_edits(_root(_score(BASE)),
                              [{"op": "set_time", "measure": 1, "beats": 3, "beat_type": 4}],
                              logs.append)
    time = out.find("part/measure/attributes/time")
    assert time.findtext("beats") == "3" and time.findtext("beat-type") == "4"
    assert any("was 4/4" in line for line in logs), logs


def test_delete_measure_renumbers_remaining_measures():
    out = omr_fix.apply_edits(_root(_score(BASE)), [{"op": "delete_measure", "measure": 2}])
    numbers = [m.get("number") for m in _measures(out)]
    assert numbers == ["1", "2"]
    assert _measures(out)[1].find("note/pitch/step").text == "E"


def test_transpose_note_octave_down_and_error_when_missing():
    edit = {"op": "transpose_note", "measure": 1, "staff": 1, "pitch": "C5", "semitones": -12}
    out = omr_fix.apply_edits(_root(_score(BASE)), [edit])
    octave = _measures(out)[0].find("note/pitch/octave")
    assert octave.text == "4"
    with pytest.raises(ValueError):
        omr_fix.apply_edits(_root(_score(BASE)),
                            [dict(edit, pitch="G6")])


def test_delete_note_chord_member_removes_only_that_note():
    text = _score([(_note("C5", 4, 1) + _note("E5", 4, 1, chord=True), _note("C3", 4, 2))])
    out = omr_fix.apply_edits(_root(text), [{"op": "delete_note", "measure": 1, "staff": 1,
                                             "pitch": "E5"}])
    staff1 = [n for n in _measures(out)[0].findall("note") if n.findtext("staff") == "1"]
    assert len(staff1) == 1
    assert staff1[0].find("pitch/step").text == "C"


def test_delete_note_standalone_bass_becomes_rest():
    out = omr_fix.apply_edits(_root(_score(BASE)), [{"op": "delete_note", "measure": 1,
                                                    "staff": 2, "pitch": "C3"}])
    bass = [n for n in _measures(out)[0].findall("note") if n.findtext("staff") == "2"][0]
    assert bass.find("rest") is not None and bass.find("pitch") is None
    assert bass.findtext("duration") == "8"


def test_split_measure_inserts_second_measure_and_keeps_lane_lengths():
    edit = {"op": "split_measure", "measure": 2,
            "first": {"staves": {"1": {"1": [{"notes": ["D5"], "dur": "2"}, {"rest": True, "dur": "2"}]},
                                 "2": {"1": [{"notes": ["D3"], "dur": "4"}]}}},
            "second": {"staves": {"1": {"1": [{"notes": ["F5"], "dur": "4"}]},
                                  "2": {"1": [{"notes": ["F3"], "dur": "4"}]}}}}
    out = omr_fix.apply_edits(_root(_score(BASE)), [edit])
    measures = _measures(out)
    assert len(measures) == 4
    assert [m.get("number") for m in measures] == ["1", "2", "3", "4"]
    for measure in measures:
        assert _lane_total(measure, 1) == 8 and _lane_total(measure, 2) == 8


def test_replace_measure_builds_chord_and_eighths():
    staves = {"1": {"1": [{"notes": ["C5", "E5"], "dur": "2"},
                          {"notes": ["D5"], "dur": "1/2"}, {"notes": ["D5"], "dur": "1/2"}]},
              "2": {"1": [{"rest": True, "dur": "4"}]}}
    out = omr_fix.apply_edits(_root(_score(BASE)),
                              [{"op": "replace_measure", "measure": 1, "staves": staves}])
    notes = _measures(out)[0].findall("note")
    assert notes[1].find("chord") is not None
    assert [n.findtext("type") for n in notes[2:4]] == ["eighth", "eighth"]
    assert len(_measures(out)[0].findall("backup")) == 1


def test_replace_measure_keeps_ties_and_fingering_of_matching_notes():
    root = _root(_score(BASE))
    old = _measures(root)[0].find("note")
    old.insert(list(old).index(old.find("voice")), ET.fromstring('<tie type="start"/>'))
    old.append(ET.fromstring('<notations><tied type="start"/><tuplet type="start"/><technical>'
                             '<fingering>4</fingering></technical></notations>'))
    staves = {"1": {"1": [{"notes": ["C5"], "dur": "3"}, {"rest": True, "dur": "1"}]},
              "2": {"1": [{"notes": ["C3"], "dur": "4"}]}}
    out = omr_fix.apply_edits(root, [{"op": "replace_measure", "measure": 1, "staves": staves}])
    note = _measures(out)[0].find("note")
    assert note.find("tie").get("type") == "start"
    assert note.find("notations/technical/fingering").text == "4"
    assert note.find("notations/tuplet") is None
    names = [child.tag for child in note]
    assert names.index("tie") < names.index("voice") < names.index("notations")


def test_unsupported_duration_raises():
    staves = {"1": {"1": [{"notes": ["C5"], "dur": "5/7"}]}}
    with pytest.raises(ValueError):
        omr_fix.apply_edits(_root(_score(BASE)),
                            [{"op": "replace_measure", "measure": 1, "staves": staves}])


def test_measure_references_are_original_positions():
    edits = [{"op": "delete_measure", "measure": 1},
             {"op": "set_time", "measure": 2, "beats": 3, "beat_type": 4}]
    out = omr_fix.apply_edits(_root(_score(BASE)), edits)
    measures = _measures(out)
    assert measures[0].find("attributes/time").findtext("beats") == "3"
    assert measures[0].find("note/pitch/step").text == "D"


def test_main_writes_orig_once_and_dry_run_writes_nothing(tmp_path):
    piece = _write(tmp_path, _score(BASE))
    original = piece.read_bytes()
    edits = _write(tmp_path, '{"edits": [{"op": "delete_measure", "measure": 3}]}', "edits.json")
    assert omr_fix.main([str(piece), str(edits), "--dry-run"]) == 0
    assert piece.read_bytes() == original
    assert not (tmp_path / "piece.musicxml.orig").exists()
    assert omr_fix.main([str(piece), str(edits)]) == 0
    orig = tmp_path / "piece.musicxml.orig"
    assert orig.read_bytes() == original
    again = _write(tmp_path, '{"edits": [{"op": "delete_measure", "measure": 1}]}', "again.json")
    assert omr_fix.main([str(piece), str(again)]) == 0
    assert orig.read_bytes() == original


def test_main_rejects_bad_edit_and_leaves_file_alone(tmp_path):
    piece = _write(tmp_path, _score(BASE))
    original = piece.read_bytes()
    bad = _write(tmp_path, '{"edits": [{"op": "delete_measure", "measure": 99}]}', "bad.json")
    assert omr_fix.main([str(piece), str(bad)]) != 0
    assert piece.read_bytes() == original
    unknown = _write(tmp_path, '{"edits": [{"op": "frobnicate", "measure": 1}]}', "unknown.json")
    assert omr_fix.main([str(piece), str(unknown)]) != 0
    assert piece.read_bytes() == original


def test_set_key_writes_fifths_in_measure():
    out = omr_fix.apply_edits(_root(_score(BASE)), [{"op": "set_key", "measure": 2, "fifths": 3}])
    assert _measures(out)[1].find("attributes/key/fifths").text == "3"
    with pytest.raises(ValueError):
        omr_fix.apply_edits(_root(_score(BASE)), [{"op": "set_key", "measure": 2, "fifths": 9}])


def test_set_time_updates_every_time_element_in_measure():
    text = _score(BASE).replace("</attributes>",
        "</attributes><attributes><time><beats>5</beats><beat-type>8</beat-type></time></attributes>", 1)
    out = omr_fix.apply_edits(_root(text), [{"op": "set_time", "measure": 1, "beats": 6, "beat_type": 8}])
    times = _measures(out)[0].findall("attributes/time")
    assert len(times) == 2
    assert all(t.findtext("beats") == "6" and t.findtext("beat-type") == "8" for t in times)


def _ties(note):
    return [t.get("type") for t in note.findall("tie")], [t.get("type") for t in note.findall("notations/tied")]


def test_add_tie_in_one_measure_ties_nth_to_the_next_same_pitch():
    score = _score([(_note("A5", 2, 1) + _note("A5", 2, 1) + _note("B5", 2, 1) + _note("A5", 2, 1), _note("C3", 8, 2))])
    out = omr_fix.apply_edits(_root(score), [{"op": "add_tie", "measure": 1, "staff": 1, "pitch": "A5"}])
    notes = [n for n in _measures(out)[0].findall("note") if n.findtext("staff") == "1"]
    assert _ties(notes[0]) == (["start"], ["start"])
    assert _ties(notes[1]) == (["stop"], ["stop"])
    assert _ties(notes[2]) == ([], []) and _ties(notes[3]) == ([], [])  # B5 and the third A5 untouched
    assert [c.tag for c in notes[1]][:4] == ["pitch", "duration", "tie", "voice"]  # schema order


def test_add_tie_across_a_bar_line_and_chained_on_a_held_note():
    score = _score([(_note("C5", 2, 1) + _note("C5", 2, 1), _note("C3", 4, 2)),
                    (_note("C5", 4, 1) + _note("C5", 2, 1), _note("C3", 6, 2))])
    edits = [{"op": "add_tie", "measure": 1, "staff": 1, "pitch": "C5", "nth": 2, "to_measure": 2},
             {"op": "add_tie", "measure": 2, "staff": 1, "pitch": "C5"}]
    out = omr_fix.apply_edits(_root(score), edits)
    first, second = [n for n in _measures(out)[1].findall("note") if n.findtext("staff") == "1"]
    assert _ties(second) == (["stop"], ["stop"])
    assert sorted(_ties(first)[0]) == ["start", "stop"] and sorted(_ties(first)[1]) == ["start", "stop"]
    # no change to the input tree, and a repeat of the same edit adds nothing
    again = omr_fix.apply_edits(out, edits)
    assert [len(n.findall("tie")) for n in _measures(again)[1].findall("note")] == [len(n.findall("tie")) for n in _measures(out)[1].findall("note")]


def test_add_tie_rejects_a_missing_partner():
    score = _score([(_note("A5", 4, 1), _note("C3", 4, 2))])
    with pytest.raises(ValueError, match="no later A5"):
        omr_fix.apply_edits(_root(score), [{"op": "add_tie", "measure": 1, "staff": 1, "pitch": "A5"}])
    with pytest.raises(ValueError, match="only 1 A5"):
        omr_fix.apply_edits(_root(score), [{"op": "add_tie", "measure": 1, "staff": 1, "pitch": "A5", "nth": 2}])



def _triplet_bar(chord=False, mark_chord=False):
    # _note writes two divisions per unit. At six per quarter the bar holds 18.
    staff1 = _note("C5", 3, 1) + _note("D5", 1, 1)
    if chord:
        staff1 += _note("F5", 1, 1, chord=True)
    staff1 += _note("E5", 1, 1) + _note("F5", 1, 1) + _note(None, 1.5, 1, rest=True)
    root = _root(HEADER + _measure(1, staff1, _note("C3", 9, 2), first=True) + FOOTER)
    measure = _measures(root)[0]
    measure.find("attributes/divisions").text = "6"
    measure.find("attributes/time/beats").text = "3"
    measure.find("backup/duration").text = "15"
    notes = measure.findall("note")[1:-2]
    for note in notes:
        if mark_chord or note.find("chord") is None:
            note.insert(list(note).index(note.find("staff")), ET.fromstring(
                "<time-modification><actual-notes>3</actual-notes>"
                "<normal-notes>2</normal-notes></time-modification>"))
    notes[0].append(ET.fromstring('<notations><tuplet type="start"/></notations>'))
    notes[-1].append(ET.fromstring('<notations><tuplet type="stop"/></notations>'))
    return root


def test_drop_tuplet_restores_written_lengths_and_backup():
    root = _triplet_bar()
    bass = ET.tostring(_measures(root)[0].findall("note")[-1])
    logs = []
    out = omr_fix.apply_edits(root, [{"op": "drop_tuplet", "measure": 1, "staff": 1, "voice": "1"}],
                              logs.append)
    measure = _measures(out)[0]
    notes = measure.findall("note")
    assert [n.findtext("duration") for n in notes[:-1]] == ["6", "3", "3", "3", "3"]
    assert measure.find("note/time-modification") is None
    assert measure.find("note/notations") is None
    assert measure.findtext("backup/duration") == "18"
    assert _lane_total(measure, 1) == 18
    assert ET.tostring(notes[-1]) == bass
    assert any("staff 1 voice 1: 3 triplet notes get their written length back" in line for line in logs), logs


@pytest.mark.parametrize("marked", [False, True])
def test_drop_tuplet_restores_chord_mate_once_and_keeps_other_marks(marked):
    root = _triplet_bar(chord=True, mark_chord=marked)
    mate = _measures(root)[0].findall("note")[2]
    mate.append(ET.fromstring('<notations><tuplet type="start" number="2"/><tuplet type="stop" number="2"/>'
                              '<technical><fingering>4</fingering></technical></notations>'))
    out = omr_fix.apply_edits(root, [{"op": "drop_tuplet", "measure": 1, "staff": 1}])
    measure = _measures(out)[0]
    head, mate = measure.findall("note")[1:3]
    assert mate.find("chord") is not None
    assert head.findtext("duration") == mate.findtext("duration") == "3"
    assert mate.find("time-modification") is None and mate.find("notations/tuplet") is None
    assert mate.findtext("notations/technical/fingering") == "4"
    assert _lane_total(measure, 1) == 18 and measure.findtext("backup/duration") == "18"


def test_drop_tuplet_rejects_a_voice_that_does_not_fill_the_bar():
    root = _triplet_bar()
    _measures(root)[0].find("attributes/time/beats").text = "4"
    with pytest.raises(ValueError, match="does not fill"):
        omr_fix.apply_edits(root, [{"op": "drop_tuplet", "measure": 1, "staff": 1}])


def test_drop_tuplet_rejects_a_cross_staff_bracket():
    root = _triplet_bar()
    notes = _measures(root)[0].findall("note")
    stop = notes[3].find("notations")
    notes[3].remove(stop)
    notes[-1].append(stop)
    with pytest.raises(ValueError, match="cross-staff"):
        omr_fix.apply_edits(root, [{"op": "drop_tuplet", "measure": 1, "staff": 1}])


def test_drop_tuplet_rejects_fractional_divisions():
    root = _triplet_bar()
    _measures(root)[0].findall("note")[1].find("duration").text = "1"
    with pytest.raises(ValueError, match="whole number"):
        omr_fix.apply_edits(root, [{"op": "drop_tuplet", "measure": 1, "staff": 1}])


def test_drop_tuplet_rejects_a_mismatched_backup_before_another_staff():
    root = _triplet_bar()
    _measures(root)[0].find("backup/duration").text = "12"
    with pytest.raises(ValueError, match="cannot re-align the backup after staff 1 voice 1"):
        omr_fix.apply_edits(root, [{"op": "drop_tuplet", "measure": 1, "staff": 1}])


# --- fit_pickup_rest (#8380) ---

def _pickup(first, second, backup):
    bar = _measure(1, first, second, first=True).replace("<backup><duration>8<", f"<backup><duration>{backup}<")
    return HEADER + bar + _measure(2, _note("E4", 4, 1), _note("C3", 4, 2, voice=5)) + FOOTER


def _notes_in(measure):
    return [(n.findtext("pitch/step"), n.findtext("duration"), n.findtext("staff")) for n in measure.iter("note")]


def test_fit_pickup_rest_shortens_only_the_rest():
    root = _root(_pickup(_note("C4", 1, 1), _note(None, 4, 2, voice=5, rest=True), 2))
    fixed = omr_fix.apply_edits(root, [{"op": "fit_pickup_rest", "measure": 1}])
    before, after = _measures(root), _measures(fixed)
    assert _notes_in(after[0]) == [("C", "2", "1"), (None, "2", "2")]
    assert [m.attrib for m in after] == [m.attrib for m in before]  # same numbers, no implicit mark
    assert ET.tostring(after[1]) == ET.tostring(before[1])
    assert _notes_in(before[0])[1] == (None, "8", "2")  # the input tree is not touched


def test_fit_pickup_rest_shrinks_the_backup_after_a_rest_that_comes_first():
    root = _root(_pickup(_note(None, 4, 1, rest=True), _note("C3", 1, 2, voice=5), 8))
    fixed = _measures(omr_fix.apply_edits(root, [{"op": "fit_pickup_rest", "measure": 1}]))[0]
    assert _notes_in(fixed) == [(None, "2", "1"), ("C", "2", "2")]
    assert fixed.findtext("backup/duration") == "2"


def test_fit_pickup_rest_keeps_the_place_of_a_note_after_the_rest():
    # Oh Susanna: G, back, a stray half rest in a second voice, back to just after the G, then A.
    bar = (_note("G4", 0.5, 1) + "<backup><duration>1</duration></backup>" + _note(None, 2, 1, voice=2, rest=True)
           + "<backup><duration>3</duration></backup>" + _note("A4", 0.5, 1))
    root = _root(_pickup(_note(None, 4, 2, voice=5, rest=True), bar, 8))
    fixed = _measures(omr_fix.apply_edits(root, [{"op": "fit_pickup_rest", "measure": 1}]))[0]
    assert [b.findtext("duration") for b in fixed.iter("backup")] == ["2", "1", "1"]  # A still lands at 1
    assert _notes_in(fixed) == [(None, "2", "2"), ("G", "1", "1"), (None, "2", "1"), ("A", "1", "1")]


@pytest.mark.parametrize("first,second,backup", [
    (_note("C4", 4, 1), _note(None, 4, 2, voice=5, rest=True), 8),  # a full bar: nothing to fit
    (_note(None, 4, 1, rest=True), _note(None, 4, 2, voice=5, rest=True), 8),  # no notes at all
    (_note(None, 4, 1, rest=True), _note("C3", 1, 2, voice=5), 1),  # the notes start too late to fit
])
def test_fit_pickup_rest_refuses(first, second, backup):
    with pytest.raises(ValueError):
        omr_fix.apply_edits(_root(_pickup(first, second, backup)), [{"op": "fit_pickup_rest", "measure": 1}])


HIS = ("<notations><technical><fingering>3</fingering></technical></notations>"
       '<play><other-play type="miditutor">hold</other-play></play>')


def _his_marks(text):
    """(pitch, finger, tied to the note before) for each note he marked."""
    out = []
    for note in _root(text).iter("note"):
        finger, hold = note.findtext("notations/technical/fingering"), note.findtext("play/other-play")
        if finger or hold:
            out.append((note.findtext("pitch/step"), finger, hold))
    return out


def test_a_rebuilt_bar_keeps_his_finger_and_his_tie_mark():
    text = _score([(_note("C5", 2, 1) + _note("D5", 2, 1).replace("</note>", HIS + "</note>"), _note("C3", 4, 2, voice=5))])
    root = omr_fix.apply_edits(_root(text), [{"op": "replace_measure", "measure": 1, "staves": {
        "1": {"1": [{"dur": "1", "notes": ["C5"]}, {"dur": "1", "notes": ["C5"]}, {"dur": "2", "notes": ["D5"]}]},
        "2": {"5": [{"dur": "4", "notes": ["C3"]}]}}}])
    assert _his_marks(ET.tostring(root, encoding="unicode")) == [("D", "3", "hold")]


def test_a_split_bar_keeps_his_marks_in_both_halves():
    marked = "".join(_note(p, 2, 1).replace("</note>", HIS + "</note>") for p in ("C5", "D5"))
    text = _score([(marked, _note("C3", 4, 2, voice=5))])

    def half(note):
        return {"staves": {"1": {"1": [{"dur": "2", "notes": [note]}]}, "2": {"5": [{"dur": "2", "notes": ["C3"]}]}}}

    root = omr_fix.apply_edits(_root(text), [{"op": "split_measure", "measure": 1, "first": half("C5"), "second": half("D5")}])
    assert _his_marks(ET.tostring(root, encoding="unicode")) == [("C", "3", "hold"), ("D", "3", "hold")]


def test_a_rebuilt_bar_brackets_its_triplets_and_keeps_the_fingering_beside_the_bracket():
    text = HEADER + _measure(1, _note("C5", 1, 1) + _note("D5", 1, 1) + _note("E5", 2, 1), _note("C3", 4, 2), first=True) + FOOTER
    text = text.replace("<divisions>2</divisions>", "<divisions>6</divisions>")
    root = _root(text)
    first = next(n for n in root.iter("note") if n.findtext("pitch/step") == "C")
    notations = ET.SubElement(first, "notations")
    ET.SubElement(ET.SubElement(notations, "technical"), "fingering").text = "2"
    third = lambda *names: [{"dur": "1/3", "notes": [n]} for n in names]
    staves = {"1": {"1": third("C5", "D5", "E5") + [{"dur": "1/3", "notes": ["F5"]}, {"dur": "2/3", "notes": ["G5"]}]
                    + [{"dur": "2/3", "notes": [n]} for n in ("A5", "B5", "C6")]},
              "2": {"5": [{"dur": "1/2", "notes": ["C3"]}] * 8}}
    out = omr_fix.apply_edits(root, [{"op": "replace_measure", "measure": 1, "staves": staves}])
    brackets = [(n.findtext("pitch/step") + n.findtext("pitch/octave"), t.get("type")) for n in out.iter("note") for t in n.iter("tuplet")]
    assert brackets == [("C5", "start"), ("E5", "stop"), ("F5", "start"), ("G5", "stop"), ("A5", "start"), ("C6", "stop")]
    c5 = next(n for n in out.iter("note") if n.findtext("pitch/step") == "C")
    # One <notations>: the app reads only the first, so a second would hide the finger number.
    assert len(c5.findall("notations")) == 1 and c5.findtext("notations/technical/fingering") == "2"
