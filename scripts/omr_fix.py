"""Apply reviewed repairs to one MusicXML score.

Ops: set_time, set_key, delete_measure, replace_measure, split_measure, transpose_note,
delete_note, move_staff, add_tie, drop_tuplet, fit_pickup_rest, drop_sign, retime. Measure references are original, one-based positions.
drop_sign (#8699): {"op": "drop_sign", "measure": 27, "staff": 1, "pitch": "Eb5", "nth": 2} removes the
sharp, flat or natural sign printed at the nth note of that pitch (left out: at every one that can spare
it). The pitch never changes, and a sign the note needs is refused.
In replace_measure, {"rest": true, "dur": "2", "hidden": true} keeps the time without drawing a rest,
where the page leaves a second voice empty.
A rebuilt or transposed note gets a sign only where the reader needs one (sign_needs in annotate_scan.py).
add_tie (#5085): {"op": "add_tie", "measure": 5, "staff": 1, "pitch": "C5", "nth": 3, "to_measure": 6}
ties the nth (default 1) note of that pitch in the measure to the next note of the same pitch: the first
one in to_measure, or when to_measure is left out the next one in the same measure.
fit_pickup_rest (#8380) shortens a resting hand's whole-bar rest in a pickup bar to the length of the
notes beside it. Only rest durations change: no note, onset, bar number or bar count.
retime (#8699): {"op": "retime", "measure": 8} puts right notes at the right time: it writes out made-up
triplets and joins one line split over two voices, when exactly one way fills the bar. It refuses otherwise.
After a set_time, list it for each bar the new time signature covers and that needs it.
drop_tuplet restores written lengths and adjusts backups for one staff and optional voice.
apply_edits returns a repaired copy; its input tree is never modified.
"""
import argparse
from copy import deepcopy
from fractions import Fraction
from itertools import combinations
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from annotate_scan import (
    Score, DOCTYPE_RE, _child, _children, _document_text, _name,
    _note_pitch, _pitch_label, _read_pitch, _subelement, _tag, _text,
    NOTE_ORDER, NOTE_RANKS, _tie_end, ACCIDENTALS, sign_needs,
)

ATTRIBUTE_ORDER = "footnote level divisions key time staves part-symbol instruments clef staff-details transpose directive measure-style"
VALUES = [("whole", Fraction(4)), ("half", Fraction(2)), ("quarter", Fraction(1)),
          ("eighth", Fraction(1, 2)), ("16th", Fraction(1, 4)),
          ("32nd", Fraction(1, 8)), ("64th", Fraction(1, 16))]
OPS = {"set_time", "set_key", "delete_measure", "replace_measure", "split_measure",
       "transpose_note", "delete_note", "move_staff", "add_tie", "drop_tuplet", "fit_pickup_rest", "drop_sign",
       "retime"}


def _positive(value, label):
    if not (type(value) is int or isinstance(value, str) and re.fullmatch(r"\d+", value)):
        raise ValueError(f"{label} must be a positive integer")
    number = int(value)
    if number < 1:
        raise ValueError(f"{label} must be a positive integer")
    return number


def _put(parent, name, text=None, order=NOTE_ORDER):
    element = _child(parent, name)
    if element is None:
        element = ET.Element(_tag(parent, name))
        ranks = {tag: index for index, tag in enumerate(order.split())}
        index = next((i for i, child in enumerate(parent)
                      if ranks.get(_name(child), len(ranks)) > ranks[name]), len(parent))
        parent.insert(index, element)
    if text is not None:
        element.text = str(text)
    return element


def _attributes(measure):
    attributes = _child(measure, "attributes")
    if attributes is None:
        attributes = ET.Element(_tag(measure, "attributes"))
        measure.insert(0, attributes)
    return attributes


def _inherited(root, target, name, include=True):
    """Read current attributes in the target's part, respecting earlier edits."""
    value = None
    for part in _children(root, "part"):
        measures = _children(part, "measure")
        if target not in measures:
            continue
        for measure in measures:
            if measure is target and not include:
                return value
            for attributes in _children(measure, "attributes"):
                found = _child(attributes, name)
                if found is not None:
                    value = found
            if measure is target:
                return value
    return value


def _divisions(element):
    if element is None or element.text is None:
        raise ValueError("missing divisions declaration")
    value = Fraction(element.text.strip())
    if value <= 0:
        raise ValueError("divisions must be positive")
    return value


def _pitch(value):
    result = _read_pitch(value)
    if result is None:
        raise ValueError(f"invalid pitch: {value!r}")
    return result


def _set_pitch(note, value):
    step, alter, octave = value
    pitch = _child(note, "pitch")
    if pitch is None:
        pitch = _subelement(note, "pitch")
    pitch[:] = []
    _subelement(pitch, "step", step)
    if alter:
        _subelement(pitch, "alter", int(alter))
    _subelement(pitch, "octave", octave)
    for accidental in _children(note, "accidental"):
        note.remove(accidental)


def _transposed(value, semitones):
    step, alter, octave = value
    if semitones % 12 == 0:
        return step, alter, octave + semitones // 12
    midi = 12 * (octave + 1) + dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)[step]
    midi += int(alter) + semitones
    names = ("C Db D Eb E F Gb G Ab A Bb B" if alter < 0 else
             "C C# D D# E F F# G G# A A# B").split()
    return _pitch(names[midi % 12] + str(midi // 12 - 1))


def _fill(measure, staves, divisions):
    if not isinstance(staves, dict) or not staves:
        raise ValueError("staves must be a nonempty staff/voice mapping")
    lanes = {}
    for staff, voices in staves.items():
        staff = _positive(staff, "staff")
        if not isinstance(voices, dict) or not voices:
            raise ValueError("each staff needs a nonempty voice mapping")
        for voice, events in voices.items():
            key = (staff, _positive(voice, "voice"))
            if key in lanes or not isinstance(events, list):
                raise ValueError("duplicate lane or invalid event list")
            lanes[key] = events
    stream, previous_length = [], None
    for (staff, voice), events in sorted(lanes.items()):
        if previous_length is not None:
            backup = ET.Element(_tag(measure, "backup"))
            _subelement(backup, "duration", previous_length)
            stream.append(backup)
        length = 0
        for event in events:
            if not isinstance(event, dict) or not isinstance(event.get("dur"), str):
                raise ValueError("each event needs a string dur")
            duration = Fraction(event["dur"])
            ticks = duration * divisions
            if duration <= 0 or ticks.denominator != 1:
                raise ValueError(f"duration {duration} is not positive integer divisions ({divisions})")
            notation = next(((kind, dotted, triplet)
                             for kind, base in VALUES
                             for factor, dotted, triplet in
                             [(Fraction(1), False, False), (Fraction(3, 2), True, False),
                              (Fraction(2, 3), False, True)]
                             if duration == base * factor), None)
            if notation is None:
                raise ValueError(f"unsupported note value: {duration} quarters")
            kind, dotted, triplet = notation
            rest = event.get("rest") is True
            pitches = event.get("notes")
            if (rest and "notes" in event) or (not rest and (
                    not isinstance(pitches, list) or not pitches)):
                raise ValueError("event must contain either rest:true or a nonempty notes list")
            for index, pitch in enumerate([None] if rest else pitches):
                note = ET.Element(_tag(measure, "note"))
                if rest and event.get("hidden") is True:
                    note.set("print-object", "no")
                if index:
                    _subelement(note, "chord")
                if rest:
                    _subelement(note, "rest")
                else:
                    value = _pitch(pitch)
                    pitch_el = _subelement(note, "pitch")
                    _subelement(pitch_el, "step", value[0])
                    if value[1]:
                        _subelement(pitch_el, "alter", int(value[1]))
                    _subelement(pitch_el, "octave", value[2])
                _subelement(note, "duration", int(ticks))
                _subelement(note, "voice", voice)
                _subelement(note, "type", kind)
                if dotted:
                    _subelement(note, "dot")
                if triplet:
                    modification = _subelement(note, "time-modification")
                    _subelement(modification, "actual-notes", 3)
                    _subelement(modification, "normal-notes", 2)
                _subelement(note, "staff", staff)
                stream.append(note)
            length += int(ticks)
        previous_length = length
    for child in list(measure):
        if _name(child) in {"note", "backup", "forward"}:
            measure.remove(child)
    index = next((i for i, child in enumerate(measure)
                  if _name(child) == "barline"), len(measure))
    measure[index:index] = stream


# play holds his "tie to previous" mark (set_fingering.py): never printed, so no repair can know it is there.
CARRIED = ("tie", "notations", "lyric", "play")


def _pitched(root, *measures):
    """Non-grace notes as {(staff, pitch): [(onset, note)]} in time order, the bars laid end to end."""
    lanes, offset = {}, Fraction(0)
    for measure in measures:
        try:
            rows = [(note, onset) for note, _, _, onset in _rows(root, measure)]
            divisions = _divisions(_inherited(root, measure, "divisions"))
            length = max((onset + Fraction(_text(note, "duration", "0")) / divisions for note, onset in rows),
                         default=Fraction(0))
        except ValueError:  # a bar that can't be timed: file order is all there is
            rows = [(note, Fraction(i, 1000)) for i, note in enumerate(_children(measure, "note"))]
            length = Fraction(1)
        for note, onset in rows:
            pitch = _note_pitch(note)
            if _child(note, "grace") is None and pitch is not None:
                lanes.setdefault((_text(note, "staff", "1"), pitch), []).append((offset + onset, note))
        offset += length
    return {key: sorted(notes, key=lambda item: item[0]) for key, notes in lanes.items()}


def _pairs(old, new):
    """Which old note each rebuilt note of one pitch replaces, as [(old, new)]; both lists are (onset, note).

    Pairs never cross. Same number of notes: first with first, so a rhythm fix keeps the marks (#9664).
    Otherwise a note was added or taken out: the one left over is whichever leaves most of the others at
    their old place, then nearest to it (#8699)."""
    short, long = sorted((old, new), key=len)
    # best[k]: (cost, chosen indexes of long) for the short notes so far, their last one being long[k - 1] or earlier.
    best = [((0, Fraction(0)), ())] * (len(long) + 1)
    for n, (onset, _) in enumerate(short, 1):
        row = [None] * (len(long) + 1)
        for k in range(n, len(long) + 1):
            (moved, far), chosen = best[k - 1]
            gap = abs(long[k - 1][0] - onset)
            row[k] = min(filter(None, (row[k - 1], ((moved + (gap > 0), far + gap), (*chosen, k - 1)))))
        best = row
    pairs = [(a[1], long[k][1]) for a, k in zip(short, best[-1][1])]
    return pairs if short is old else [(b, a) for a, b in pairs]


def _carry_marks(root, old, *measures):
    """Give each rebuilt note the ties, fingering, slurs, lyrics and his tie marks of the old note it replaces."""
    for key, notes in _pitched(root, *measures).items():
        for before, note in _pairs(old.get(key, []), notes):
            # A reminder natural the page printed; _write_signs drops it if the new bar repeats it.
            if _text(before, "accidental") == "natural":
                _put(note, "accidental", "natural")
            for child in before:
                if _name(child) not in CARRIED:
                    continue
                child = deepcopy(child)
                # A tuplet bracket belongs to the old rhythm, not to the note.
                for tuplet in _children(child, "tuplet"):
                    child.remove(tuplet)
                if _name(child) == "notations" and len(child) == 0:
                    continue
                index = next((i for i, existing in enumerate(note)
                              if NOTE_RANKS.get(_name(existing), len(NOTE_RANKS)) > NOTE_RANKS[_name(child)]),
                             len(note))
                note.insert(index, child)


def _bracket_triplets(measure):
    """Give each written-out triplet of a rebuilt bar its bracket: without one the app draws no 3 and breaks the beam."""
    lanes = {}
    for note in _children(measure, "note"):
        if _child(note, "grace") is None and _child(note, "chord") is None:
            lanes.setdefault((_text(note, "staff", "1"), _text(note, "voice", "1")), []).append(note)
    values = dict(VALUES)
    for notes in lanes.values():
        group, held = [], Fraction(0)
        for note in notes:
            if _child(note, "time-modification") is None:
                group, held = [], Fraction(0)
                continue
            group.append(note)
            held += values[_text(note, "type")]
            if held.numerator % 3 == 0:  # three of one value, or a mix that comes out even
                for end, kind in ((group[0], "start"), (group[-1], "stop")):
                    _subelement(_put(end, "notations"), "tuplet", type=kind)
                group, held = [], Fraction(0)


def _rows(root, measure):
    """Recompute onsets from the edited stream, including backup and forward."""
    divisions_el = _inherited(root, measure, "divisions", include=False)
    divisions = _divisions(divisions_el) if divisions_el is not None else None
    cursor, previous = Fraction(0), {}
    rows = []
    for child in measure:
        name = _name(child)
        if name == "attributes":
            element = _child(child, "divisions")
            if element is not None:
                divisions = _divisions(element)
        elif name in {"note", "backup", "forward"}:
            grace = name == "note" and _child(child, "grace") is not None
            chord = name == "note" and _child(child, "chord") is not None
            if name == "note":
                voice = _positive(_text(child, "voice", "1"), "voice")
                onset = previous.get(voice, cursor) if chord else cursor
                rows.append((child, _positive(_text(child, "staff", "1"), "staff"),
                             voice, onset))
                if not chord:
                    previous[voice] = onset
            if grace or chord:
                continue
            if divisions is None:
                raise ValueError("cannot determine onset: missing divisions")
            duration = Fraction(_text(child, "duration", "")) / divisions
            if duration < 0:
                raise ValueError("negative duration in note stream")
            cursor += -duration if name == "backup" else duration
    return rows


def _bar_signs(root, measure):
    """sign_needs for every staff of the bar, as {note: (needed, spare)}."""
    key = _inherited(root, measure, "key")
    fifths = int(_text(key, "fifths", "0")) if key is not None else 0
    staves = {}
    for note, staff, _, onset in _rows(root, measure):
        staves.setdefault(staff, []).append((onset, note))
    tied_in = _tied_out(root, measure)
    return {note: (needed, spare) for notes in staves.values()
            for note, needed, spare in sign_needs(notes, fifths, tied_in)}


def _tied_out(root, measure):
    """The pitches the bar before ties into this one, on either staff: a note moved off its tie leaves the set."""
    measures = next(ms for ms in (list(_children(part, "measure")) for part in _children(root, "part")) if measure in ms)
    index = measures.index(measure)
    if not index:
        return None  # nothing before it to ask: believe the note's own tie mark
    try:
        rows = _rows(root, measures[index - 1])
    except ValueError:
        return None  # nor when that bar can't be timed
    last = {}  # each voice's last note of a pitch, staff by staff (voice numbers repeat): an earlier one's tie ends inside the bar
    for note, staff, voice, _ in sorted(rows, key=lambda row: row[3]):
        last[_note_pitch(note), staff, voice] = any(_name(e) in ("tie", "tied") and e.get("type") == "start" for e in note.iter())
    return {pitch for (pitch, *_), tied in last.items() if tied}


def _write_signs(root, measure, rebuilt):
    """Give each note the sign it needs; take a spare one only off a note this repair rebuilt."""
    try:
        signs = _bar_signs(root, measure)
    except ValueError:
        if rebuilt:
            raise
        return  # a bar that can't be timed still takes a one-note repair, as before
    for note, (needed, spare) in signs.items():
        if needed and _note_pitch(note)[1] in ACCIDENTALS:
            _put(note, "accidental", ACCIDENTALS[_note_pitch(note)[1]])
        elif spare and rebuilt:
            note.remove(_child(note, "accidental"))


def _sign_loosened(source, source_bar, root, measure):
    """An untouched bar after an edited one: a note whose tie into it is gone now needs the sign the tie saved.

    Only what this repair changed: a sign that was missing before it stays missing."""
    try:
        before, after = _bar_signs(source, source_bar), _bar_signs(root, measure)
    except ValueError:
        return
    was = [before[note][0] if note in before else False for note in _children(source_bar, "note")]
    for note, needed_before in zip(_children(measure, "note"), was):
        if note in after and after[note][0] and not needed_before and _note_pitch(note)[1] in ACCIDENTALS:
            _put(note, "accidental", ACCIDENTALS[_note_pitch(note)[1]])


def _forget_used_naturals(root, measure):
    """Before a rebuild: a natural the old notes needed says nothing about the new ones; a reminder stays."""
    try:
        signs = _bar_signs(root, measure)
    except ValueError:
        return
    for note, (needed, _) in signs.items():
        if needed and _text(note, "accidental") == "natural":
            note.remove(_child(note, "accidental"))


def _sign_targets(measure, edit):
    """The notes a drop_sign names: every one of its pitch, or the nth."""
    notes = _same_pitch(measure, edit)
    if "nth" in edit:
        nth = _positive(edit["nth"], "nth")
        if nth > len(notes):
            raise ValueError(f"only {len(notes)} {edit['pitch']} on staff {edit['staff']}; nth {nth} asked")
        notes = [notes[nth - 1]]
    return notes


def _drop_sign(root, measure, edit):
    notes, signs = _sign_targets(measure, edit), _bar_signs(root, measure)
    signed = [note for note in notes if _child(note, "accidental") is not None]
    if not signed:
        raise ValueError(f"no sign on {edit['pitch']}, staff {edit['staff']}")
    spare = [note for note in signed if not signs[note][0]]
    if not spare:
        raise ValueError(f"{edit['pitch']} on staff {edit['staff']} needs its sign")
    for note in spare:
        note.remove(_child(note, "accidental"))
    if any(needed and not signs[note][0] and _child(note, "accidental") is None for note, (needed, _) in _bar_signs(root, measure).items()):
        raise ValueError(f"a later {edit['pitch']} on staff {edit['staff']} relies on that sign")
    return f"s{edit['staff']}: {len(spare)} sign(s) off {edit['pitch']}"


def _hide_emptied_voices(measure, staff, emptied):
    """A voice this repair left with only rests, beside one that still sounds: the page shows no rest there (#8699)."""
    voices = {}
    for note in _children(measure, "note"):
        if _positive(_text(note, "staff", "1"), "staff") == staff:
            voices.setdefault(_text(note, "voice", "1"), []).append(note)
    silent = [notes for notes in voices.values()
              if all(_child(n, "rest") is not None for n in notes)]
    if len(silent) < len(voices):
        for note in (n for notes in silent for n in notes):
            if _text(note, "voice", "1") in emptied:
                note.set("print-object", "no")


def _edit_notes(measure, edit):
    staff = _positive(edit["staff"], "staff")
    voice = _positive(edit["voice"], "voice") if "voice" in edit else None
    names = edit["pitch"] if isinstance(edit["pitch"], list) else [edit["pitch"]]
    pitches = {_pitch(name) for name in names}
    matches = [note for note in _children(measure, "note")
               if _child(note, "grace") is None and _note_pitch(note) in pitches
               and _positive(_text(note, "staff", "1"), "staff") == staff
               and (voice is None or _positive(_text(note, "voice", "1"), "voice") == voice)]
    if not matches:
        raise ValueError(f"no matching note on staff {staff}: {names}")
    details = []
    if edit["op"] == "transpose_note":
        semitones = edit["semitones"]
        if type(semitones) is not int:
            raise ValueError("semitones must be an integer")
        for note in matches:
            old = _pitch_label(note)
            _set_pitch(note, _transposed(_note_pitch(note), semitones))
            details.append(f"{old} -> {_pitch_label(note)}")
    else:
        # Delete members first; if an entire chord disappears, its head becomes
        # a rest and retains the chord's rhythmic slot.
        for note in reversed(matches):
            label = _pitch_label(note)
            index = list(measure).index(note)
            member = _child(note, "chord") is not None
            following = measure[index + 1] if index + 1 < len(measure) else None
            has_members = (following is not None and _name(following) == "note"
                           and _child(following, "chord") is not None)
            if member or has_members:
                measure.remove(note)
                if not member:
                    following.remove(_child(following, "chord"))
                action = "removed (chord member)" if member else "removed (head promoted)"
            else:
                rest = ET.Element(_tag(note, "note"), dict(note.attrib))
                rest.tail = note.tail
                _subelement(rest, "rest")
                for child in note:
                    if _name(child) in {"duration", "type", "dot", "time-modification",
                                        "voice", "staff"}:
                        rest.append(deepcopy(child))
                measure[index] = rest
                action = "replaced with rest"
            details.append(f"{label}: {action}")
        details.reverse()
        _hide_emptied_voices(measure, staff, {_text(note, "voice", "1") for note in matches})
    return f"s{staff}: " + "; ".join(details)


def _same_pitch(measure, edit):
    """Non-grace notes on the edit's staff with the edit's pitch, in document order."""
    staff = _positive(edit["staff"], "staff")
    pitch = _pitch(edit["pitch"])
    return [note for note in _children(measure, "note")
            if _child(note, "grace") is None and _note_pitch(note) == pitch
            and _positive(_text(note, "staff", "1"), "staff") == staff]


def _drop_same_slur(start, stop, between):
    """homr often reads a tie as a slur between the same two notes: with the tie added, both would be drawn.

    between: the voice's notes from one to the other. A slur that ends or starts there isn't theirs."""
    def slurs(note, kind):
        return {s.get("number", "1"): (n, s) for n in _children(note, "notations")
                for s in _children(n, "slur") if s.get("type") == kind}
    opens, closes = slurs(start, "start"), slurs(stop, "stop")
    others = {number for note in between for kind in ("start", "stop") for number in slurs(note, kind)}
    for number in (opens.keys() & closes.keys()) - others:
        for notations, slur in (opens[number], closes[number]):
            notations.remove(slur)


def _add_tie(measure, target, edit):
    nth = _positive(edit.get("nth", 1), "nth")
    starts = _same_pitch(measure, edit)
    if nth > len(starts):
        raise ValueError(f"only {len(starts)} {edit['pitch']} on staff {edit['staff']}; nth {nth} asked")
    start = starts[nth - 1]
    if target is measure:
        if nth >= len(starts):
            raise ValueError(f"no later {edit['pitch']} in this measure to tie to")
        stop = starts[nth]
    else:
        later = _same_pitch(target, edit)
        if not later:
            raise ValueError(f"no {edit['pitch']} on staff {edit['staff']} in to_measure")
        stop = later[0]
    lane = [note for m in ([measure] if target is measure else [measure, target]) for note in _children(m, "note")
            if note is stop or all(_text(note, k, "1") == _text(start, k, "1") for k in ("staff", "voice"))]
    _drop_same_slur(start, stop, lane[lane.index(start) + 1:lane.index(stop)])
    _tie_end(start, "start")
    _tie_end(stop, "stop")
    return f"{edit['pitch']} #{nth} tied to the next {edit['pitch']}"


def _restore_tuplet_notes(notes, label):
    """Restore written durations, counting each chord only once in the voice totals."""
    old = new = count = 0
    written = None
    for note in notes:
        chord = _child(note, "chord") is not None
        if not chord:
            written = None
            old += Fraction(_text(note, "duration"))
        modification = _child(note, "time-modification")
        if modification is not None:
            if written is None:
                actual = _positive(_text(modification, "actual-notes"), "actual-notes")
                normal = _positive(_text(modification, "normal-notes"), "normal-notes")
                written = Fraction(_text(note, "duration")) * actual / normal
                if written.denominator != 1:
                    raise ValueError(f"{label}: {written} is not a whole number of divisions")
            note.remove(modification)
        if written is not None:
            _put(note, "duration", written)
            for notations in _children(note, "notations"):
                for tuplet in _children(notations, "tuplet"):
                    notations.remove(tuplet)
                if len(notations) == 0:
                    note.remove(notations)
            count += 1
        if not chord:
            new += Fraction(_text(note, "duration"))
    return old, new, count


def _drop_tuplet(root, measure, edit):
    staff = str(_positive(edit["staff"], "staff"))
    voice = str(edit["voice"]) if "voice" in edit else None
    opened, lanes, backups = {}, {}, []
    last, last_note = {}, -1
    for index, note in enumerate(measure):
        if _name(note) == "backup":
            backups.append((index, note, Fraction(_text(note, "duration"))))
        if _name(note) != "note" or _child(note, "grace") is not None:
            continue
        last_note = index
        current = _text(note, "staff", "1")
        # Match bracket numbers across the whole measure, as in omr_audit.tuplet_flags.
        for tuplet in (e for e in note.iter() if _name(e) == "tuplet"):
            number = tuplet.get("number", "1")
            if tuplet.get("type") == "start":
                opened[number] = current
            elif tuplet.get("type") == "stop":
                began = opened.pop(number, current)
                if began != current and staff in (began, current):
                    raise ValueError("cross-staff triplet: needs the scan")
        lane = _text(note, "voice", "1")
        if current == staff and (voice is None or lane == voice):
            lanes.setdefault(lane, []).append(note)
            last[lane] = index

    divisions = _divisions(_inherited(root, measure, "divisions"))
    time = _inherited(root, measure, "time")
    if time is None:
        raise ValueError("missing time signature")
    beats = _positive(_text(time, "beats"), "beats")
    beat_type = _positive(_text(time, "beat-type"), "beat-type")
    bar = divisions * beats * 4 / beat_type
    details = []
    for lane, notes in lanes.items():
        if not any(_child(note, "time-modification") is not None for note in notes):
            continue
        label = f"staff {staff} voice {lane}"
        old, new, count = _restore_tuplet_notes(notes, label)
        # Only the first backup after the voice rewinds it; later ones belong to other voices.
        after = [(backup, duration) for index, backup, duration in backups if index > last[lane]]
        matched = bool(after) and after[0][1] == old
        if matched:
            _put(after[0][0], "duration", new)
        if not matched and last[lane] < last_note:
            raise ValueError(f"cannot re-align the backup after {label}")
        if new != bar:
            raise ValueError(f"{label} does not fill the bar after dropping its triplet: {new} vs {bar}")
        details.append(f"{label}: {count} triplet notes get their written length back")
    return "; ".join(details) or f"no matching triplet notes on staff {staff}"


def _triplet_groups(line):
    """The triplets of one line of events: a bracket's notes, or threes where no bracket says. A run that
    doesn't come out in threes is one group, all or nothing: which note is the odd one would be a guess."""
    runs, going = [], False
    for event in line:
        if _child(event[0], "time-modification") is None:
            going = False
            continue
        marks = {e.get("type") for note in event for e in note.iter() if _name(e) == "tuplet"}
        if not going or "start" in marks:
            runs.append([])
        runs[-1].append(event)
        going = "stop" not in marks
    groups = []
    for run in runs:
        size = len(run) if len(run) % 3 else 3
        groups += [run[i:i + size] for i in range(0, len(run), size)]
    return groups


def _full_bar_readings(line, bar):
    """Every choice of triplets to write out at full length that makes the line last exactly the bar."""
    def held(events):
        return sum(Fraction(_text(event[0], "duration")) for event in events)
    groups = _triplet_groups(line)
    if len(groups) > 12:
        raise ValueError("too many triplets to try")
    missing = bar - held(line)  # a triplet written out gains half of what it holds
    return [chosen for size in range(len(groups) + 1) for chosen in combinations(groups, size)
            if sum(held(group) for group in chosen) == 2 * missing]


def _double_divisions(root, measure):
    """Count the whole part in units half as long: nothing moves, and an odd length can now be halved."""
    part = next(part for part in _children(root, "part") if measure in part)
    for element in part.iter():
        if _name(element) in ("divisions", "duration", "offset"):
            element.text = str(Fraction(element.text) * 2)


def _retime(root, measure):
    """#8699: a bar whose notes are right but whose timing is not: made-up triplets, or one line split over
    two voices. A voice that fills the bar stays; otherwise the staff's notes, in the file's left-to-right
    order, are one line. Only a bar with exactly one such reading is changed, and never a pitch or a mark."""
    divisions, time = (_inherited(root, measure, name) for name in ("divisions", "time"))
    if time is None:
        raise ValueError("missing time signature")
    bar = _divisions(divisions) * _positive(_text(time, "beats"), "beats") * 4 / _positive(
        _text(time, "beat-type"), "beat-type")
    if bar.denominator != 1:
        raise ValueError("the bar is not a whole number of divisions")
    children = list(measure)
    moving = [i for i, e in enumerate(children) if _name(e) in ("note", "backup", "forward", "harmony", "direction")]
    if not _children(measure, "note"):
        raise ValueError("no notes in this bar")
    body = children[moving[0]:moving[-1] + 1]
    before = {note: (onset, _text(note, "duration"), voice) for note, _, voice, onset in _rows(root, measure)}
    staves, leading, trailing, waiting, previous, last = {}, {}, {}, [], None, None
    for element in body:
        name = _name(element)
        if name in ("harmony", "direction"):
            waiting.append(element)
        elif name == "note":
            if _child(element, "grace") is not None:
                raise ValueError("a grace note: needs the scan")
            triplet = _child(element, "time-modification")
            if triplet is not None and (_text(triplet, "actual-notes"), _text(triplet, "normal-notes")) != ("3", "2"):
                raise ValueError("a tuplet that is not a triplet: needs the scan")
            place = _positive(_text(element, "staff", "1"), "staff"), before[element][2]
            if _child(element, "chord") is None:
                staves.setdefault(place[0], []).append([element])
            elif previous == place:
                staves[place[0]][-1].append(element)
            else:
                raise ValueError("a chord note apart from its chord")
            leading[element], waiting, last = waiting, [], element
        elif name == "backup":
            if waiting and last is not None:  # it stands at the end of the line before, not at the start of the next
                trailing[last], waiting = trailing.get(last, []) + waiting, []
        else:
            raise ValueError(f"<{name}> between the notes: needs the scan")
        previous = place if name == "note" else None
    lines, details = [], []
    for staff, events in sorted(staves.items()):
        voices = {}
        for event in events:
            voices.setdefault(before[event[0]][2], []).append(event)
        own = [voices[voice] for voice in sorted(voices)]
        readings = [_full_bar_readings(line, bar) for line in own]
        if not all(readings) and len(own) > 1:
            starts = [before[event[0]][0] for event in events]
            if any(later < earlier for earlier, later in zip(starts, starts[1:])):
                raise ValueError(f"staff {staff}: the file's order and its times disagree: needs the scan")
            own, readings = [events], [_full_bar_readings(events, bar)]
            for note in (note for event in events for note in event):
                _put(note, "voice", min(voices))
            details.append(f"staff {staff}: voices joined")
        if not all(readings):
            raise ValueError(f"staff {staff} does not fill the bar")
        if any(len(reading) > 1 for reading in readings):
            raise ValueError(f"staff {staff} fills the bar in more than one way: needs the scan")
        for (chosen,) in readings:
            if any(int(_text(event[0], "duration")) % 2 for group in chosen for event in group):
                _double_divisions(root, measure)
                bar *= 2
            for group in chosen:
                _restore_tuplet_notes([note for event in group for note in event], f"staff {staff}")
            if chosen:
                details.append(f"staff {staff}: {len(chosen)} triplet(s) written out")
        lines += own
    stream = []
    for line in lines:
        if stream:
            backup = ET.Element(_tag(measure, "backup"))
            _subelement(backup, "duration", bar)
            stream.append(backup)
        for note in (note for event in line for note in event):
            stream += [*leading[note], note, *trailing.get(note, [])]
    measure[moving[0]:moving[-1] + 1] = stream + waiting
    after = {note: (onset, _text(note, "duration"), voice) for note, _, voice, onset in _rows(root, measure)}
    if after == before:
        raise ValueError("already in time")
    return "; ".join(details) or "notes start where the voice puts them"


def _fit_pickup_rest(measure):
    """#8380: each voice that is one lone rest longer than the bar's notes gets the notes' length.

    The page prints a whole rest under a pickup, and homr stores it at full length, so the bar lasts
    a full bar. The <backup> after
    the rest shrinks by as much, so whatever follows keeps its place.
    """
    cursor = end = 0
    voices = {}
    for element in measure:
        name = _name(element)
        if name in ("backup", "forward"):
            cursor += int(_text(element, "duration")) * (-1 if name == "backup" else 1)
        elif name == "note" and _child(element, "grace") is None and _child(element, "chord") is None:
            voices.setdefault((_text(element, "staff", "1"), _text(element, "voice", "1")), []).append((cursor, element))
            cursor += int(_text(element, "duration"))
            if _child(element, "rest") is None:
                end = max(end, cursor)
    if not end:
        raise ValueError("no notes in this bar to fit the rest to")
    changed = []
    for (staff, _), notes in voices.items():
        start, note = notes[0]
        length = int(_text(note, "duration"))
        if len(notes) > 1 or start or _child(note, "rest") is None or length <= end:
            continue
        after = list(measure)[list(measure).index(note) + 1:]
        back = next((e for e in after if _name(e) in ("backup", "forward", "note")), None)
        if back is not None:
            step = int(_text(back, "duration")) - (length - end) if _name(back) == "backup" else -1
            if step < 0:
                raise ValueError("the rest is not followed by a long enough backup")
            _child(back, "duration").text = str(step)
        _child(note, "duration").text = str(end)
        changed.append(f"staff {staff} rest {length} -> {end}")
    if not changed:
        raise ValueError("no lone rest longer than the notes")
    return ", ".join(changed)


def _move(root, measures, edit, log):
    source = _positive(edit["from_staff"], "from_staff")
    target = _positive(edit["to_staff"], "to_staff")
    voice = _positive(edit["voice"], "voice") if "voice" in edit else None
    for position, measure in measures:
        rows = _rows(root, measure)
        moving = [row for row in rows if row[1] == source
                  and (voice is None or row[2] == voice)]
        occupied = {(v, onset) for _, staff, v, onset in rows if staff == target}
        if source != target and any((v, onset) in occupied for _, _, v, onset in moving):
            raise ValueError(f"m{position}: destination staff {target} has overlapping voice/onset")
        for note, _, _, _ in moving:
            _put(note, "staff", target)
        declared = _inherited(root, measure, "staves")
        count = _positive(declared.text.strip(), "staves") if declared is not None else 1
        attributes = _attributes(measure)
        _put(attributes, "staves", max(count, target), ATTRIBUTE_ORDER)
        if measure is measures[0][1] and not any(
                clef.get("number", "1") == str(target)
                for clef in _children(attributes, "clef")):
            clef = ET.Element(_tag(attributes, "clef"), number=str(target))
            _subelement(clef, "sign", "F")
            _subelement(clef, "line", 4)
            placeholder = _put(attributes, "clef", order=ATTRIBUTE_ORDER)
            attributes.insert(list(attributes).index(placeholder) + 1, clef)
            if len(placeholder) == 0 and not placeholder.attrib:
                attributes.remove(placeholder)
        log(f"[move_staff] m{position}: s{source} -> s{target} ({len(moving)} notes/rests)")


def apply_edits(root, edits, log=lambda message: None):
    """Return a repaired deep copy, raising ValueError on invalid edits.

    log is a callable accepting one line. References span all parts in document
    order; inherited divisions and time signatures remain local to each part.
    """
    if _name(root) != "score-partwise" or not isinstance(edits, list):
        raise ValueError("expected score-partwise root and an edits list")
    source, root = root, deepcopy(root)
    parents = {measure: part for part in _children(root, "part")
               for measure in _children(part, "measure")}
    original = list(parents)
    resolved = []
    for index, edit in enumerate(edits, 1):
        if not isinstance(edit, dict) or edit.get("op") not in OPS:
            raise ValueError(f"edit {index}: missing or unknown op")
        keys = ("measure_from", "measure_to") if edit["op"] == "move_staff" else ("measure",)
        positions = [_positive(edit.get(key), key) for key in keys]
        if any(position > len(original) for position in positions):
            raise ValueError(f"edit {index}: measure position outside 1..{len(original)}")
        first, last = positions[0], positions[-1]
        if first > last:
            raise ValueError(f"edit {index}: measure_from exceeds measure_to")
        resolved.append((edit, [(p, original[p - 1]) for p in range(first, last + 1)]))
    structural, resign = False, {}  # resign: measure -> True when its notes were rebuilt
    for index, (edit, references) in enumerate(resolved, 1):
        op = edit["op"]
        position, measure = references[0]
        try:
            if any(m not in list(parents[m]) for _, m in references):
                raise ValueError("reference conflicts with a previously deleted measure")
            part = parents[measure]
            if op == "move_staff":
                _move(root, references, edit, log)
                for _, moved in references:  # a sign holds for one staff only
                    resign.setdefault(moved, False)
                continue
            if op == "set_time":
                beats = _positive(edit["beats"], "beats")
                beat_type = _positive(edit["beat_type"], "beat_type")
                old = _inherited(root, measure, "time")
                old_meter = ("none" if old is None else
                             f"{_text(old, 'beats', '?')}/{_text(old, 'beat-type', '?')}")
                # A measure can carry more than one <attributes> block, each with
                # its own <time>; the last one wins in playback, so set them all.
                blocks = [a for a in _children(measure, "attributes") if _child(a, "time") is not None]
                if not blocks:
                    blocks = [_attributes(measure)]
                for block in blocks:
                    time = _put(block, "time", order=ATTRIBUTE_ORDER)
                    time[:] = []
                    _subelement(time, "beats", beats)
                    _subelement(time, "beat-type", beat_type)
                detail = f"{beats}/{beat_type} (was {old_meter})"
            elif op == "set_key":
                fifths = edit["fifths"]
                if type(fifths) is not int or not -7 <= fifths <= 7:
                    raise ValueError("fifths must be an integer from -7 to 7")
                key = _put(_attributes(measure), "key", order=ATTRIBUTE_ORDER)
                key[:] = []
                _subelement(key, "fifths", fifths)
                detail = f"key fifths {fifths}"
            elif op == "delete_measure":
                part.remove(measure)
                structural = True
                detail = "removed"
            elif op in {"replace_measure", "split_measure"}:
                divisions = _divisions(_inherited(root, measure, "divisions"))
                _forget_used_naturals(root, measure)
                old = _pitched(root, measure)
                _fill(measure, edit["staves"] if op == "replace_measure"
                      else edit["first"]["staves"], divisions)
                if op == "replace_measure":
                    _carry_marks(root, old, measure)
                if op == "split_measure":
                    second = ET.Element(_tag(measure, "measure"))
                    _fill(second, edit["second"]["staves"], divisions)
                    part.insert(list(part).index(measure) + 1, second)
                    _carry_marks(root, old, measure, second)
                    structural = True
                    resign[second] = True
                resign[measure] = True
                detail = "replaced" if op == "replace_measure" else "split into two measures"
            elif op == "drop_tuplet":
                detail = _drop_tuplet(root, measure, edit)
            elif op == "fit_pickup_rest":
                detail = _fit_pickup_rest(measure)
            elif op == "retime":
                detail = _retime(root, measure)
                resign.setdefault(measure, False)
            elif op == "add_tie":
                to = edit.get("to_measure")
                if to is not None and not 1 <= _positive(to, "to_measure") <= len(original):
                    raise ValueError(f"to_measure outside 1..{len(original)}")
                detail = _add_tie(measure, measure if to is None else original[int(to) - 1], edit)
            elif op == "drop_sign":
                if resign.get(measure):  # rebuilt just now: its spare signs go here
                    _write_signs(root, measure, True)
                    signs = _bar_signs(root, measure)
                    detail = "the rebuilt bar has only the signs it needs"
                    # What is left and not needed is a reminder natural: it goes only when asked for.
                    if any(_child(n, "accidental") is not None and not signs[n][0] for n in _sign_targets(measure, edit)):
                        detail = _drop_sign(root, measure, edit)
                else:
                    detail = _drop_sign(root, measure, edit)
            else:
                detail = _edit_notes(measure, edit)
                resign.setdefault(measure, False)
            log(f"[{op}] m{position}: {detail}")
        except (ValueError, TypeError, KeyError, ZeroDivisionError) as error:
            raise ValueError(f"edit {index} [{op}] m{position}: {error}") from error
    # Last, so a sign follows the bar as it ended up: later edits to it, a new tie.
    for measure, rebuilt in resign.items():
        if any(measure is m for part in _children(root, "part") for m in part):
            _write_signs(root, measure, rebuilt)
            if rebuilt:
                _bracket_triplets(measure)
    source_bars = [m for part in _children(source, "part") for m in _children(part, "measure")]
    for index, bar in enumerate(original):
        gone = bar not in list(parents[bar])
        if bar in resign or gone:
            following = next((i for i in range(index + 1, len(original)) if original[i] in list(parents[original[i]])), None)
            if following is not None and parents[original[following]] is parents[bar] and original[following] not in resign:
                _sign_loosened(source, source_bars[following], root, original[following])
    if structural:
        measures = [m for part in _children(root, "part") for m in _children(part, "measure")]
        for position, measure in enumerate(measures, 1):
            measure.set("number", str(position))
    return root


def _serialize(score):
    source = _document_text(score.original)
    match = re.match(r"\ufeff?\s*(<\?xml\b[^?]*\?>)", source)
    declaration = match.group(1) if match else ""
    encoding = re.search(r"""encoding\s*=\s*["']([^"']+)["']""", declaration)
    encoding = encoding.group(1) if encoding else "utf-8"
    doctype = DOCTYPE_RE.search(source)
    text = "\n".join(item for item in
                     [declaration, doctype.group(0) if doctype else "",
                      ET.tostring(score.root, encoding="unicode")] if item)
    data = text.encode(encoding, errors="xmlcharrefreplace")
    if score.original.startswith(b"\xef\xbb\xbf") and not data.startswith(b"\xef\xbb\xbf"):
        data = b"\xef\xbb\xbf" + data
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("piece", type=Path)
    parser.add_argument("edits", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    temporary = None
    try:
        payload = json.loads(args.edits.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict) or not isinstance(payload.get("edits"), list):
            raise ValueError('edits JSON must contain {"edits": [...]}')
        score = Score(args.piece)
        score.root = apply_edits(score.root, payload["edits"], print)
        data = _serialize(score)
        if not args.dry_run:
            with tempfile.NamedTemporaryFile(dir=score.path.parent, prefix=score.path.name + ".",
                                             suffix=".tmp", delete=False) as output:
                temporary = Path(output.name)
                output.write(data)
            try:
                with Path(str(score.path) + ".orig").open("xb") as backup:
                    backup.write(score.original)
            except FileExistsError:
                pass
            os.replace(temporary, score.path)
        return 0
    except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError,
            LookupError, ET.ParseError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
