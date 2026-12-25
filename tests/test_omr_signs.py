"""Sharp, flat and natural signs (#8699): omr_fix writes only the ones needed, omr_audit flags the spare."""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import omr_audit  # noqa: E402
import omr_fix  # noqa: E402
import review_queue  # noqa: E402
from annotate_scan import Score  # noqa: E402

ALTER = {"flat": -1, "sharp": 1}


def note(pitch, dur=2, sign="", tie="", voice=1, staff=1):
    """dur in eighths. pitch like Eb5; sign: the printed accidental."""
    alter = {"b": -1, "#": 1}.get(pitch[1:-1], 0)
    return ("<note><pitch><step>%s</step>%s<octave>%s</octave></pitch><duration>%d</duration>%s<voice>%d</voice>%s<staff>%d</staff></note>"
            % (pitch[0], f"<alter>{alter}</alter>" if alter else "", pitch[-1], dur,
               f'<tie type="{tie}"/>' if tie else "", voice, f"<accidental>{sign}</accidental>" if sign else "", staff))


def score(*bars, fifths=0):
    first = (f"<attributes><divisions>2</divisions><key><fifths>{fifths}</fifths></key>"
             "<time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves></attributes>")
    return ET.fromstring("<score-partwise><part-list/><part id='P1'>" + "".join(
        f"<measure number='{i}'>{first if i == 1 else ''}{bar}</measure>" for i, bar in enumerate(bars, 1))
        + "</part></score-partwise>")


def signs(root, bar=1):
    measure = root.findall(".//measure")[bar - 1]
    return [n.findtext("accidental") for n in measure.findall("note")]


def replace(*pitches, bar=1, dur="1"):
    return {"op": "replace_measure", "measure": bar,
            "staves": {"1": {"1": [{"notes": [p], "dur": dur} for p in pitches]}}}


WHOLE = note("C4", 8)


@pytest.mark.parametrize("fifths, pitches, expected", [
    (0, ["Eb5"] * 4, ["flat", None, None, None]),                      # Let Me Fall bar 27
    (-2, ["Eb5", "Bb4", "Eb5", "Bb4"], [None] * 4),                    # the key gives them
    (-2, ["Eb5", "E5", "E5", "Eb5"], [None, "natural", None, "flat"]),  # back to the key: printed again
    (2, ["F5", "F#5", "F5", "F#5"], ["natural", "sharp", "natural", "sharp"]),
    (0, ["F#4", "F#5", "F4", "F5"], ["sharp", "sharp", "natural", "natural"]),  # each octave its own
])
def test_a_rebuilt_bar_gets_only_the_signs_it_needs(fifths, pitches, expected):
    assert signs(omr_fix.apply_edits(score(WHOLE, fifths=fifths), [replace(*pitches)])) == expected


def test_each_staff_has_its_own_signs():
    lane = [{"notes": ["Eb4"], "dur": "4"}]
    edit = {"op": "replace_measure", "measure": 1, "staves": {"1": {"1": lane}, "2": {"1": lane}}}
    assert signs(omr_fix.apply_edits(score(WHOLE), [edit])) == ["flat", "flat"]


def test_voices_are_read_in_time_order_not_file_order():
    edit = {"op": "replace_measure", "measure": 1, "staves": {"1": {
        "1": [{"rest": True, "dur": "2"}, {"notes": ["Eb5"], "dur": "2"}],
        "2": [{"notes": ["Eb5"], "dur": "4"}]}}}
    assert signs(omr_fix.apply_edits(score(WHOLE), [edit])) == [None, None, "flat"]


def test_a_note_tied_over_the_barline_has_no_sign_and_the_next_one_does():
    before = score(note("Eb5", 8, "flat", "start"), note("Eb5", 4, tie="stop") + note("Eb5", 4))
    assert signs(omr_fix.apply_edits(before, [replace("Eb5", "Eb5", bar=2, dur="2")]), 2) == [None, "flat"]


def test_a_reminder_natural_the_page_printed_survives_a_rebuild_but_a_repeat_does_not():
    before = score(note("E5", 4, "natural") + note("E5", 4, "natural"))
    assert signs(omr_fix.apply_edits(before, [replace("E5", "E5", dur="2")])) == ["natural", None]


def test_transposing_or_deleting_the_note_with_the_sign_moves_it_to_the_next():
    before = score(note("Eb5", 4, "flat") + note("Eb5", 4, voice=2))
    down = {"op": "transpose_note", "measure": 1, "staff": 1, "pitch": "Eb5", "voice": 1, "semitones": -12}
    assert signs(omr_fix.apply_edits(before, [down])) == ["flat", "flat"]
    gone = {"op": "delete_note", "measure": 1, "staff": 1, "pitch": "Eb5", "voice": 1}
    assert signs(omr_fix.apply_edits(before, [gone])) == [None, "flat"]


def test_transposing_one_note_leaves_the_other_printed_signs_alone():
    before = score(note("E5", 4, "natural") + note("C5", 4))
    up = {"op": "transpose_note", "measure": 1, "staff": 1, "pitch": "C5", "semitones": 12}
    assert signs(omr_fix.apply_edits(before, [up])) == ["natural", None]


def test_drop_sign_takes_only_the_sign():
    before = score(note("Eb5", 4, "flat") + note("Eb5", 4, "flat"))
    drop = {"op": "drop_sign", "measure": 1, "staff": 1, "pitch": "Eb5"}
    after = omr_fix.apply_edits(before, [drop])
    assert signs(after) == ["flat", None] == signs(omr_fix.apply_edits(before, [{**drop, "nth": 2}]))
    assert [n.findtext("pitch/alter") for n in after.iter("note")] == ["-1", "-1"]


@pytest.mark.parametrize("nth, why", [(1, "needs its sign"), (2, "no sign on"), (3, "only 2")])
def test_drop_sign_refuses(nth, why):
    before = score(note("Eb5", 4, "flat") + note("Eb5", 4))
    with pytest.raises(ValueError, match=why):
        omr_fix.apply_edits(before, [{"op": "drop_sign", "measure": 1, "staff": 1, "pitch": "Eb5", "nth": nth}])


def flags(tmp_path, root, check):
    path = tmp_path / "piece.musicxml"
    path.write_bytes(ET.tostring(root))
    return [(f["measure"], f["detail"]) for f in omr_audit.lint_score(Score(path)) if f["check"] == check]


def test_audit_names_the_extra_signs_and_leaves_the_right_ones(tmp_path):
    root = score(note("Bb4", 2, "flat") + note("Eb5", 2, "flat") + note("Eb5", 4, "flat"),
                 note("E5", 4, "natural") + note("Eb5", 4, "flat"),  # a natural, then back to the key
                 note("E5", 8, "natural"), fifths=-1)
    assert flags(tmp_path, root, "extra_sign") == [
        (1, "possible extra sign: flat on Bb4, flat on Eb5") if omr_audit.note_name(70) == "Bb4" else
        (1, f"possible extra sign: flat on {omr_audit.note_name(70)}, flat on {omr_audit.note_name(75)}")]


def back(eighths):
    return f"<backup><duration>{eighths}</duration></backup>"


@pytest.mark.parametrize("second, says", [
    (note("C4", 6, voice=2), "stops at beat 4"),
    ("<forward><duration>2</duration></forward>" + note("C4", 6, voice=2), "nothing from beat 1 to 2"),
    (note("C4", 8, voice=2), None),
    ("<note><rest/><duration>2</duration><voice>2</voice><staff>1</staff></note>" + note("C4", 6, voice=2), None),
])
def test_audit_flags_a_second_voice_that_does_not_fill_its_bar(tmp_path, second, says):
    root = score(WHOLE, note("G4", 8) + back(8) + second, WHOLE)
    expected = [(2, f"may be misread: voice 2 {says}")] if says else []
    assert flags(tmp_path, root, "short_voice") == expected


def test_the_new_checks_are_dots_only_and_never_change_a_piece_verdict():
    checks = omr_audit.VERDICT_RULE["pitch_checks"] | omr_audit.VERDICT_RULE["rhythm_checks"]
    assert not checks & {"short_voice", "extra_sign"}


def test_the_proposer_is_told_which_signs_are_printed(tmp_path):
    path = tmp_path / "piece.musicxml"
    path.write_bytes(ET.tostring(score(note("Eb5", 4, "flat") + note("Eb5", 4, "flat"))))
    assert review_queue.printed_signs(Score(path), 1) == ["flat on Eb5 #1 (staff 1)", "flat on Eb5 #2 (staff 1)"]
    assert "drop_sign" in review_queue.ALLOWED_OPS and "drop_sign" in review_queue.OPS_TEXT


# ---- faults the second reader found ----

def test_drop_sign_refuses_a_sign_a_later_note_relies_on():
    before = score(note("Eb5", 8, "flat", "start"), note("Eb5", 4, "flat", "stop") + note("Eb5", 4))
    with pytest.raises(ValueError, match="relies on that sign"):
        omr_fix.apply_edits(before, [{"op": "drop_sign", "measure": 2, "staff": 1, "pitch": "Eb5", "nth": 1}])


def test_two_notes_on_one_line_struck_together_each_get_a_sign():
    edit = {"op": "replace_measure", "measure": 1, "staves": {"1": {"1": [{"notes": ["F4", "F#4"], "dur": "4"}]}}}
    assert signs(omr_fix.apply_edits(score(WHOLE), [edit])) == ["natural", "sharp"]


def test_a_natural_the_old_bar_needed_is_not_kept_as_a_reminder():
    before = score(note("F#4", 4, "sharp") + note("F4", 4, "natural"))
    assert signs(omr_fix.apply_edits(before, [replace("F4", "F4", dur="2")])) == [None, None]


def test_drop_sign_after_a_rebuild_of_the_same_bar_is_fine():
    before = score(note("Eb5", 4, "flat") + note("Eb5", 4, "flat"))
    drop = {"op": "drop_sign", "measure": 1, "staff": 1, "pitch": "Eb5", "nth": 2}
    assert signs(omr_fix.apply_edits(before, [replace("Eb5", "Eb5", dur="2"), drop])) == ["flat", None]


def test_one_note_repairs_still_work_where_a_bar_cannot_be_timed_or_has_a_quarter_tone():
    delete = {"op": "delete_note", "measure": 1, "staff": 1, "pitch": "C4"}
    odd = score(note("Eb5", 4) + note("C4", 4))
    odd.find(".//alter").text = "0.5"
    assert signs(omr_fix.apply_edits(odd, [delete])) == [None, None]
    untimed = score(note("Eb5", 4) + note("C4", 4))
    attributes = untimed.find(".//attributes")
    attributes.remove(attributes.find("divisions"))
    assert signs(omr_fix.apply_edits(untimed, [delete])) == [None, None]


def test_audit_reads_grace_notes_and_survives_a_missing_backup(tmp_path):
    grace = "<note><grace/><pitch><step>E</step><octave>5</octave></pitch><voice>1</voice><accidental>natural</accidental><staff>1</staff></note>"
    root = score(WHOLE, grace + note("Eb5", 8, "flat"), note("G4", 8) + note("C4", 8, voice=2), WHOLE, fifths=-3)
    assert flags(tmp_path, root, "extra_sign") == [] == flags(tmp_path, root, "short_voice")


def test_a_hidden_rest_keeps_the_time_but_is_not_drawn(tmp_path):
    edit = {"op": "replace_measure", "measure": 1, "staves": {"1": {
        "1": [{"notes": ["C5"], "dur": "4"}],
        "2": [{"notes": ["C4"], "dur": "2"}, {"rest": True, "dur": "2", "hidden": True}]}}}
    after = omr_fix.apply_edits(score(WHOLE), [edit])
    assert [n.get("print-object") for n in after.iter("note")] == [None, None, "no"]
    assert flags(tmp_path, after, "short_voice") == []


def ties(root):
    return [n.find("tie").get("type") if n.find("tie") is not None else None for n in root.iter("note")]


def test_a_note_added_to_a_chord_does_not_take_the_tie_of_the_next_one():
    before = score(note("C4", 4) + note("F4", 2, tie="start") + note("F4", 2, tie="stop"))
    edit = {"op": "replace_measure", "measure": 1, "staves": {"1": {"1": [
        {"notes": ["C4", "F4"], "dur": "2"}, {"notes": ["F4"], "dur": "1"}, {"notes": ["F4"], "dur": "1"}]}}}
    assert ties(omr_fix.apply_edits(before, [edit])) == [None, None, "start", "stop"]


def test_swapping_the_voices_keeps_each_tie_on_its_note():
    before = score(note("E4", 4) + note("E4", 4, tie="start") + "<backup><duration>8</duration></backup>" + note("C4", 8, voice=2))
    edit = {"op": "replace_measure", "measure": 1, "staves": {"1": {
        "1": [{"notes": ["C4"], "dur": "4"}], "2": [{"notes": ["E4"], "dur": "2"}, {"notes": ["E4"], "dur": "2"}]}}}
    assert ties(omr_fix.apply_edits(before, [edit])) == [None, None, "start"]


def test_a_tie_replaces_the_slur_homr_read_in_its_place():
    root = score(note("G4", 4) + note("G4", 4))
    for n, kind in zip(root.iter("note"), ("start", "stop")):
        ET.SubElement(ET.SubElement(n, "notations"), "slur", type=kind, number="2")
    after = omr_fix.apply_edits(root, [{"op": "add_tie", "measure": 1, "staff": 1, "pitch": "G4"}])
    assert ties(after) == ["start", "stop"] and not list(after.iter("slur")) and len(list(after.iter("tied"))) == 2


def fingered(pitch, dur, finger):
    return note(pitch, dur).replace("</note>", f"<notations><technical><fingering>{finger}</fingering></technical></notations></note>")


def fingers(root, bar=1):
    return [n.findtext(".//fingering") for n in root.findall(".//measure")[bar - 1].findall("note")]


def test_fingers_stay_in_order_when_a_note_is_added():
    before = score(note("D4", 2) + fingered("C4", 2, 3) + fingered("C4", 4, 5))
    assert fingers(omr_fix.apply_edits(before, [replace("C4", "C4", "D4", "C4")])) == [None, "3", None, "5"]


def test_a_note_taken_out_takes_only_its_own_finger():
    before = score(fingered("C4", 2, 1) + fingered("C4", 2, 2) + fingered("C4", 4, 3))
    edit = {"op": "replace_measure", "measure": 1, "staves": {"1": {"1": [
        {"notes": ["C4"], "dur": "1"}, {"rest": True, "dur": "1"}, {"notes": ["C4"], "dur": "2"}]}}}
    assert fingers(omr_fix.apply_edits(before, [edit])) == ["1", None, "3"]


def test_splitting_after_a_short_first_bar_keeps_the_fingers_in_place():
    before = score(note("D4", 4) + fingered("C4", 4, 2) + fingered("C4", 2, 4))
    split = {"op": "split_measure", "measure": 1,
             "first": {"staves": {"1": {"1": [{"notes": ["D4"], "dur": "2"}]}}},
             "second": {"staves": {"1": {"1": [{"notes": ["C4"], "dur": "2"}, {"notes": ["C4"], "dur": "1"}]}}}}
    assert fingers(omr_fix.apply_edits(before, [split]), 2) == ["2", "4"]


def test_a_bar_with_a_note_without_a_length_or_an_added_up_meter_can_still_be_rebuilt():
    broken = score(fingered("C4", 4, 2) + note("D4", 4))
    last = broken.findall(".//note")[1]
    last.remove(last.find("duration"))
    assert fingers(omr_fix.apply_edits(broken, [replace("C4", "D4", dur="2")])) == ["2", None]
    up = {"op": "transpose_note", "measure": 1, "staff": 1, "pitch": "C4", "semitones": 12}
    assert fingers(omr_fix.apply_edits(broken, [up])) == ["2", None]
    meter = score(fingered("C4", 8, 2))
    meter.find(".//beats").text = "3+1"
    assert fingers(omr_fix.apply_edits(meter, [replace("C4", "D4", dur="2")])) == ["2", None]


def two_voices(lower):
    return score(WHOLE, note("G4", 8) + back(8) + lower, WHOLE)


def test_deleting_all_of_a_second_voice_leaves_no_rest_on_the_page():
    delete = {"op": "delete_note", "measure": 2, "staff": 1, "pitch": "C4", "voice": 2}
    after = omr_fix.apply_edits(two_voices(note("C4", 8, voice=2)), [delete])
    assert [n.get("print-object") for n in after.findall(".//measure")[1].iter("note")] == [None, "no"]
    alone = omr_fix.apply_edits(score(WHOLE), [{**delete, "measure": 1, "voice": 1}])
    assert [n.get("print-object") for n in alone.iter("note")] == [None]  # a silent bar still shows its rest


def test_the_proposer_sees_hidden_rests_and_a_short_voice_does_not_refuse_its_fix(tmp_path):
    path = tmp_path / "piece.musicxml"
    hidden = '<note print-object="no"><rest/><duration>4</duration><voice>2</voice><staff>1</staff></note>'
    path.write_bytes(ET.tostring(two_voices(note("C4", 4, voice=2) + hidden)))
    lane = review_queue.measure_listing(Score(path), 2)["staves"]["1"]
    assert lane["2"] == [{"notes": ["C4"], "dur": "2"}, {"rest": True, "dur": "2", "hidden": True}]
    edit = {"op": "replace_measure", "measure": 2, "staves": {"1": {**lane, "2": lane["2"][:1]}}}
    after = review_queue.validate(path, [edit], 2)[3]
    assert [f["check"] for f in after] == ["short_voice"]


# ---- faults the second reader found in #8699 (#8704)

def transpose(pitch, semitones, bar=1):
    return {"op": "transpose_note", "measure": bar, "staff": 1, "pitch": pitch, "semitones": semitones}


def test_a_note_moved_off_its_tie_gets_its_sign():
    before = score(note("C5", 8, tie="start"), note("C5", 8, tie="stop"))
    assert signs(omr_fix.apply_edits(before, [transpose("C5", 1, bar=2)]), 2) == ["sharp"]
    both = omr_fix.apply_edits(before, [transpose("C5", 1), transpose("C5", 1, bar=2)])
    assert signs(both) + signs(both, 2) == ["sharp", None]  # the tie holds: no second sign


def test_a_note_moved_to_the_other_staff_takes_its_sign_along():
    before = score(note("Eb5", 4, "flat") + note("Eb5", 4, voice=2))
    move = {"op": "move_staff", "measure_from": 1, "measure_to": 1, "from_staff": 1, "to_staff": 2, "voice": 2}
    assert signs(omr_fix.apply_edits(before, [move])) == ["flat", "flat"]


def test_a_right_fix_is_not_refused_for_making_a_printed_sign_look_extra(tmp_path):
    path = tmp_path / "piece.musicxml"
    path.write_bytes(ET.tostring(score(note("C5", 4) + note("C#5", 4, "sharp"))))
    data, *_ = review_queue.validate(path, [transpose("C5", 1)], 1)
    assert signs(ET.fromstring(data)) == ["sharp", "sharp"]


def test_a_sign_can_go_when_the_next_note_prints_its_own():
    before = score(note("Eb5", 8, "flat", "start"), note("Eb5", 4, "flat", "stop") + note("Eb5", 4, "flat"))
    edit = {"op": "drop_sign", "measure": 2, "staff": 1, "pitch": "Eb5", "nth": 1}
    assert signs(omr_fix.apply_edits(before, [edit]), 2) == [None, "flat"]


def test_drop_sign_takes_a_reminder_natural_off_a_rebuilt_bar():
    before = score(note("E5", 8, "natural"))
    drop = {"op": "drop_sign", "measure": 1, "staff": 1, "pitch": "E5"}
    assert signs(omr_fix.apply_edits(before, [replace("E5", dur="4")])) == ["natural"]
    assert signs(omr_fix.apply_edits(before, [replace("E5", dur="4"), drop])) == [None]


def slurred(xml, *kinds):
    marks = "".join(f'<slur type="{kind}" number="1"/>' for kind in kinds)
    return xml.replace("</note>", f"<notations>{marks}</notations></note>")


@pytest.mark.parametrize("middle, kept", [
    ([slurred(note("D4"), "stop"), slurred(note("E4"), "start")], 4),  # two slurs, C-D and E-C: neither is the tie
    ([note("D4"), note("E4")], 0),                                     # one slur, C to C: the misread tie
])
def test_a_new_tie_only_replaces_the_slur_between_its_own_two_notes(middle, kept):
    before = score(slurred(note("C4"), "start") + "".join(middle) + slurred(note("C4"), "stop"))
    after = omr_fix.apply_edits(before, [{"op": "add_tie", "measure": 1, "staff": 1, "pitch": "C4"}])
    assert len(list(after.iter("slur"))) == kept


def test_a_tie_that_ends_inside_the_bar_before_carries_nothing_over():
    first = note("C#5", 2, "sharp", "start") + note("C#5", 2, tie="stop") + note("C5", 4, "natural", "start")
    after = omr_fix.apply_edits(score(first, note("C5", 8, tie="stop")), [transpose("C5", 1, bar=2)])
    assert signs(after, 2) == ["sharp"]


def test_extra_signs_after_a_key_change_still_refuse_it(tmp_path):
    path = tmp_path / "piece.musicxml"
    path.write_bytes(ET.tostring(score(note("Eb5", 8, "flat"))))
    with pytest.raises(ValueError, match="extra sign"):
        review_queue.validate(path, [{"op": "set_key", "measure": 1, "fifths": -3}], 1)


def test_a_bar_before_that_cant_be_timed_does_not_cost_the_sign():
    untimed = note("C4", 8).replace("<duration>8</duration>", "")
    before = score(untimed, note("C5", 8))
    assert signs(omr_fix.apply_edits(before, [transpose("C5", 1, bar=2)]), 2) == ["sharp"]
    assert signs(omr_fix.apply_edits(before, [replace("C#5", bar=2, dur="4")]), 2) == ["sharp"]


@pytest.mark.parametrize("edit", [
    transpose("C#5", 1, bar=2),
    {"op": "delete_note", "measure": 2, "staff": 1, "pitch": "C#5"},
    replace("D5", bar=2, dur="4"),
    {"op": "delete_measure", "measure": 2},
])
def test_the_next_bar_gets_the_sign_its_lost_tie_saved_but_nothing_else(edit):
    # The last bar's F#4 has no sign and never had: that isn't this repair's doing.
    before = score(WHOLE, note("C#5", 8, "sharp", "start"), note("C#5", 4, tie="stop") + note("F#4", 4))
    assert signs(omr_fix.apply_edits(before, [edit]), 0) == ["sharp", None]


def test_the_next_bar_is_left_alone_when_its_tie_still_holds():
    before = score(note("C#5", 4, "sharp") + note("C#5", 4, tie="start"), note("C#5", 8, tie="stop"))
    after = omr_fix.apply_edits(before, [transpose("C#5", 0)])
    assert signs(after, 2) == [None]


def test_a_second_voice_on_the_tied_note_does_not_hide_the_tie():
    back = "<backup><duration>8</duration></backup>"
    first = note("C#5", 8, "sharp", "start") + back + note("C#5", 8, "sharp", voice=2)
    before = score(first, note("C#5", 4, tie="stop") + note("C#5", 4, "sharp"))
    with pytest.raises(ValueError, match="needs its sign"):
        omr_fix.apply_edits(before, [{"op": "drop_sign", "measure": 2, "staff": 1, "pitch": "C#5"}])


def test_a_tie_into_the_first_bar_is_believed():
    before = score(note("C#5", 4, tie="stop") + note("C#5", 4, "sharp"))
    with pytest.raises(ValueError, match="needs its sign"):
        omr_fix.apply_edits(before, [{"op": "drop_sign", "measure": 1, "staff": 1, "pitch": "C#5"}])


def test_the_other_staff_s_same_numbered_voice_does_not_hide_the_tie():
    back = "<backup><duration>8</duration></backup>"
    first = note("C4", 6) + note("C#4", 2, "sharp") + back + note("C4", 4, staff=2) + note("C#4", 4, "sharp", "start", staff=2)
    before = score(first, note("E4", 8) + back + note("C#4", 4, tie="stop", staff=2) + note("D4", 4, staff=2))
    assert signs(omr_fix.apply_edits(before, [transpose("E4", 1, bar=2)]), 2) == [None, None, None]


def test_a_tie_from_the_other_staff_still_carries_its_sign():
    before = score(note("C#4", 8, "sharp", "start", staff=2),
                   note("C#4", 8, tie="stop") + "<backup><duration>8</duration></backup>" + note("G3", 8, voice=2, staff=2))
    edit = {"op": "transpose_note", "measure": 2, "staff": 2, "pitch": "G3", "semitones": 2}
    assert signs(omr_fix.apply_edits(before, [edit]), 2) == [None, None]
