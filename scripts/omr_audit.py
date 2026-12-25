"""Audit OMR-scanned piano MusicXML for likely misreads (#9625).

Usage: omr_audit.py lint LIBRARY_DIR --out OUT.json [--annotate DIR] [--only slug,slug]
       omr_audit.py compare LIBRARY_DIR HOMR_DIR OEMER_DIR --out OUT.json [--only slug,slug]
       omr_audit.py report LINT.json [COMPARE.json] --out REPORT.md
       omr_audit.py trust LIBRARY_DIR [--annotate DIR] [--report MD] [--out trust.json]

Library content stays outside the repo.
"""
import argparse
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).parent))
from annotate_scan import (
    Score, _children, _child, _text, _name, _note_pitch, _duration, _fraction, sign_needs,
)

# Pitch and rhythm are judged apart: a wrong note teaches him wrong; a timing fault misplaces right notes. #9625
VERDICT_RULE = {
    "minimum_agreement": 0.70,
    # A badge of "checked" needs near-total engine agreement on every page: on 2026-10-27 pieces
    # confirmed right on the page scored 0.98-0.99, and Quidam (easy) at 0.76 had real errors. #9634
    "checked_agreement": 0.95,
    "pitch_checks": frozenset({
        "octave_repeat", "leap", "range", "tie_unclosed", "tie_orphan", "numeric_words",
        "homr_unstable", "engine_octave", "engine_low", "bar_number_drift", "hand_span",  # #8342
    }),
    "rhythm_checks": frozenset({"time_signature", "bar_length overfull", "cross_staff_tuplet", "tuplet_fit"}),  # #8302
}
SEMITONES = dict(zip("CDEFGAB", (0, 2, 4, 5, 7, 9, 11)))


def ascii_text(value):
    return str(value).encode("ascii", "backslashreplace").decode("ascii")


def midi(step, alter, octave):
    return 12 * (octave + 1) + SEMITONES[step] + int(alter)


def note_name(value):
    octave, pitch = divmod(value, 12)
    return ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")[pitch] + str(octave - 1)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _durations(score, include_rests=False):
    result, divisions = [], None
    for measure in score.measures:
        staffs, previous, cursor = {1: [], 2: []}, {}, Fraction(0)
        for element in measure["element"]:
            name = _name(element)
            if name == "attributes":
                value = _text(element, "divisions")
                if value is not None:
                    divisions = _fraction(value)
                    if divisions <= 0:
                        raise ValueError("divisions must be positive")
            elif name in ("backup", "forward"):
                duration = _duration(element, divisions)
                cursor = (None if cursor is None or duration is None else
                          cursor + (-duration if name == "backup" else duration))
            elif name == "note" and _child(element, "grace") is None:
                voice = _text(element, "voice", "1")
                duration = _duration(element, divisions)
                if _child(element, "chord") is not None:
                    onset = previous.get(voice)
                else:
                    onset = previous[voice] = cursor
                    cursor = (cursor + duration if cursor is not None
                              and duration is not None else None)
                try:
                    staff = int(_text(element, "staff", "1"))
                except ValueError:
                    continue
                pitch = _note_pitch(element)
                rest = _child(element, "rest") is not None
                if staff in staffs and ((pitch is not None and not rest)
                                        or (include_rests and rest)):
                    staffs[staff].append(
                        (onset, duration, None if rest else midi(*pitch), element))
        result.append(staffs)
    return result


def note_durations(path):
    """Return measure-indexed staff lists of (onset, quarters, midi, element)."""
    return _durations(Score(path))


def pitch_records(measure, staff, document=False):
    records = [n for n in measure["notes"] if n["staff"] == staff
               and n["pitch"] is not None and _child(n["element"], "rest") is None]
    if not document:
        return sorted(records, key=lambda n: (
            n["onset"] is None, n["onset"] or Fraction(0), midi(*n["pitch"])))
    groups = []
    for record in records:
        if record["chord"] and groups:
            groups[-1].append(record)
        else:
            groups.append([record])
    return [n for group in groups for n in sorted(group, key=lambda n: midi(*n["pitch"]))]


def tie_types(element):
    return {e.get("type") for e in element.iter() if _name(e) in ("tie", "tied")}


def voice_fills(score):
    """Per measure, {(staff, voice): summed duration of its non-chord notes and rests}."""
    result, divisions = [], None
    for measure in score.measures:
        fills = Counter()
        for element in measure["element"]:
            name = _name(element)
            if name == "attributes" and _text(element, "divisions") is not None:
                divisions = _fraction(_text(element, "divisions"))
            elif (name == "note" and _child(element, "grace") is None
                  and _child(element, "chord") is None):
                key = (_text(element, "staff", "1"), _text(element, "voice", "1"))
                fills[key] += _duration(element, divisions) or 0
        result.append(fills)
    return result


def bar_quarters(measure):
    try:
        return int(measure["beats"]) * 4 / measure["beat_type"]
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def tuplet_flags(score, flag):
    """homr's made-up triplets (#8302, Auld Lang Syne bar 2): a bracket that starts on one staff
    and stops on the other, and a voice that fills its bar exactly once its triplet notes get
    their written length back. Either one moves a hand's notes off the beat."""
    divisions = None
    for index, measure in enumerate(score.measures, 1):
        expected = bar_quarters(measure)
        opened, crossed, brackets = {}, [], defaultdict(list)
        voices = defaultdict(lambda: [Fraction(0), Fraction(0), False])  # held, unscaled, has triplet
        for element in measure["element"]:
            name = _name(element)
            if name == "attributes" and _text(element, "divisions") is not None:
                divisions = _fraction(_text(element, "divisions"))
            if name != "note" or _child(element, "grace") is not None:
                continue
            staff = _text(element, "staff", "1")
            for tuplet in (e for e in element.iter() if _name(e) == "tuplet"):
                number = tuplet.get("number", "1")
                if _child(element, "chord") is None:
                    brackets[staff].append(tuplet.get("type"))
                if tuplet.get("type") == "start":
                    opened[number] = staff
                elif tuplet.get("type") == "stop":
                    began = opened.pop(number, staff)
                    if began != staff:
                        crossed.append((began, staff))
            duration = _duration(element, divisions)
            if _child(element, "chord") is not None or duration is None:
                continue
            lane = voices[(staff, _text(element, "voice", "1"))]
            lane[0] += duration
            modification = _child(element, "time-modification")
            if modification is None:
                lane[1] += duration
                continue
            try:
                lane[1] += duration * _fraction(_text(modification, "actual-notes")) / _fraction(
                    _text(modification, "normal-notes"))
                lane[2] = True
            except (TypeError, ValueError, ZeroDivisionError):
                lane[1] += duration
        for began, staff in crossed:
            # Both hands can have a triplet at once under one number (March bar 1): each staff's own come in pairs.
            if any(brackets[s] != ["start", "stop"] * (len(brackets[s]) // 2) for s in (began, staff)):
                flag(index, int(staff), "cross_staff_tuplet",
                     f"triplet bracket starts on staff {began} and stops on staff {staff}")
        if not expected:
            continue
        tolerance = Fraction(1, 64)
        for (staff, voice), (held, unscaled, triplet) in sorted(voices.items()):
            if triplet and abs(held - expected) > tolerance and abs(unscaled - expected) <= tolerance:
                flag(index, int(staff), "tuplet_fit",
                     f"voice {voice} holds {held} but fills the bar ({expected}) without its triplets")


def start_flags(score, fills, flag):
    """#8380: does the piece start where the page does? Notes for a person to check against the scan:
    many are genuine pickups, so none is in VERDICT_RULE and none moves a trust badge.

    start_silent  nothing sounds on beat 1 of bar 1
    start_short   bar 1 is short and the last bar doesn't make up the difference
    start_padded  bar 1's notes end before a resting voice does (omr_fix fit_pickup_rest mends it)
    start_hand    one hand comes in after the other; Right or Left alone then starts there
    """
    first = {}
    for index, measure in enumerate(score.measures, 1):
        for note in measure["notes"]:
            if note["pitch"] is not None and note["onset"] is not None and not note["tied_into"]:
                place = (index, note["onset"])
                first[note["staff"]] = min(first.get(note["staff"], place), place)
    if not first:
        return
    opening = min(first.values())
    if opening != (1, 0):
        flag(1, None, "start_silent", f"first note is in bar {opening[0]}, {opening[1]} quarters in")
    for staff, place in sorted(first.items()):
        if place != opening:
            flag(1, staff, "start_hand", f"staff {staff} starts in bar {place[0]}, {place[1]} quarters in")
    bar, held = bar_quarters(score.measures[0]), max(fills[0].values(), default=0)
    last = max(fills[-1].values(), default=0)
    tolerance = Fraction(1, 64)
    if bar and held < bar - tolerance and abs(held + last - bar) > tolerance:
        flag(1, None, "start_short", f"bar 1 holds {held} of {bar} quarters; last bar holds {last}")
    sounding = {(str(n["staff"]), _text(n["element"], "voice", "1")) for n in score.measures[0]["notes"] if n["pitch"] is not None}
    notes = max((v for k, v in fills[0].items() if k in sounding), default=0)
    rests = max((v for k, v in fills[0].items() if k not in sounding), default=0)
    if notes and min(rests, bar or rests) > notes + tolerance:
        flag(1, None, "start_padded", f"notes end after {notes} quarters but a rest lasts {rests}")


# #8342: a major 10th (16 semitones) is the widest chord one hand is asked to hold, and four or
# more notes at once fit only within a 9th (14): Love Dance bar 14's G4 B4 G5 B5 is a 10th, but unplayable.
def bar_events(score):
    """Per measure, [(onset, end, note, staff, voice)] in quarters, grace notes and chord members included."""
    divisions, bars = None, []
    for measure in score.measures:
        cursor, head, events = Fraction(0), Fraction(0), []
        for element in measure["element"]:
            name = _name(element)
            if name == "attributes" and _text(element, "divisions") is not None:
                divisions = _fraction(_text(element, "divisions"))
            elif name in ("backup", "forward"):
                cursor += (_duration(element, divisions) or 0) * (-1 if name == "backup" else 1)
            elif name == "note":
                grace, chord = (_child(element, tag) is not None for tag in ("grace", "chord"))
                length = 0 if grace else _duration(element, divisions) or 0
                if not chord:
                    head = cursor
                    cursor += length
                events.append((head, head + length, element, _text(element, "staff", "1"), _text(element, "voice", "1")))
        bars.append(events)
    return bars


def shared_lines(score, bars):
    """#8699: (bar, staff) places where one line of notes is right but written across two voices, or across
    both hands: laid end to end they fill the bar on time, though no voice fills it alone (O bar 2, The Stormy Sea bar 2)."""
    def fills(events, expected):
        at = Fraction(0)
        heads = [e for e in events if _child(e[2], "chord") is None and _child(e[2], "grace") is None]
        for start, end in sorted((start, end) for start, end, *_ in heads):
            if start != at:
                return False
            at = end
        return at == expected

    right = set()
    for index, (measure, events) in enumerate(zip(score.measures, bars), 1):
        expected = bar_quarters(measure)
        if not expected:
            continue
        staves = {event[3] for event in events}
        right |= {(index, staff) for staff in staves
                  if fills(events, expected) or fills([e for e in events if e[3] == staff], expected)}
    return right


def half_bars(score, fills):
    """#8699: the short bars either side of a repeat sign that make one full bar together, both hands alike."""
    def held(index):
        staves = {}
        for (staff, _), length in fills[index].items():
            staves[staff] = max(staves.get(staff, 0), length)
        return next(iter(staves.values())) if len(set(staves.values())) == 1 else None

    found, opening = set(), 0
    for index, measure in enumerate(score.measures):
        turns = {e.get("direction") for bar in _children(measure["element"], "barline") for e in _children(bar, "repeat")}
        if "forward" in turns:
            opening = index
        if "backward" not in turns:
            continue
        for other in {opening, index + 1} & set(range(len(fills))) - {index}:
            expected, lengths = bar_quarters(measure), (held(index), held(other))
            if all(lengths) and expected and sum(lengths) == expected == bar_quarters(score.measures[other]):
                found |= {index + 1, other + 1}
        opening = index + 1
    return found


def voice_flags(score, bars, right, flag):
    """short_voice (#8699): two voices share a staff and one doesn't fill the bar, with no rest to say why.

    bar_length passes such a bar because the other voice fills it. Usually homr dropped the long note
    or took one from the singer's staff; about 1 in 5 is the page's own shorthand, so "may be misread".
    """
    slack = Fraction(1, 64)
    for index, (measure, events) in enumerate(zip(score.measures, bars), 1):
        expected, lanes = bar_quarters(measure), {}
        if not expected:
            continue
        for start, end, note, staff, voice in events:
            if _child(note, "grace") is None:
                lanes.setdefault(staff, {}).setdefault(voice, []).append((start, end, _child(note, "rest") is None))
        for staff, voices in sorted(lanes.items()):
            for voice, lane in voices.items():
                first = min(start for start, _, _ in lane)
                if first >= expected:  # homr left out the <backup>: the voice starts the bar (#9644)
                    voices[voice] = [(start - first, end - first, note) for start, end, note in lane]
            sounding = {v: sorted(lane) for v, lane in voices.items() if any(note for _, _, note in lane)}
            if len(sounding) < 2 or staff not in ("1", "2") or (index, staff) in right:
                continue
            full = max(end for lane in voices.values() for _, end, _ in lane)
            target = full if index in (1, len(score.measures)) else expected
            for voice, lane in sorted(sounding.items()):
                at, why = Fraction(0), []
                for start, end, _ in lane:
                    if start > at + slack:
                        why.append(f"nothing from beat {float(at + 1):g} to {float(start + 1):g}")
                    at = max(at, end)
                if at < target - slack:
                    why.append(f"stops at beat {float(at + 1):g}")
                if at > expected + slack:
                    why.append("runs past the barline")
                if why:
                    flag(index, int(staff), "short_voice", f"may be misread: voice {voice} " + ", ".join(why))


def sign_flags(score, bars, flag):
    """extra_sign (#8699): a sign that repeats one earlier in the bar, or that the key already gives."""
    keys = {}
    for index, (measure, events) in enumerate(zip(score.measures, bars), 1):
        for attributes in _children(measure["element"], "attributes"):
            for key in _children(attributes, "key"):
                for staff in [key.get("number")] if key.get("number") else ["1", "2"]:
                    keys[staff] = int(_text(key, "fifths", "0"))
        for staff in ("1", "2"):
            notes = [(start, note) for start, _, note, where, _ in events if where == staff]
            extra = [n for n, _, spare in sign_needs(notes, keys.get(staff, 0)) if spare]
            if extra:
                names = ", ".join(f"{_text(n, 'accidental')} on {note_name(midi(*_note_pitch(n)))}" for n in extra)
                flag(index, int(staff), "extra_sign", f"possible extra sign: {names}")


HAND_SPAN = 16
FULL_HAND_SPAN = 14


def lint_score(score):
    flags, fills, bars = [], voice_fills(score), bar_events(score)
    right, halves = shared_lines(score, bars), half_bars(score, fills)

    def flag(index, staff, check, detail):
        flags.append(dict(measure=index, number=score.measures[index - 1]["number"],
                          staff=staff, check=check, detail=ascii_text(detail)))

    for staff in (1, 2):
        history, melody, ordered = [], [], []
        for index, measure in enumerate(score.measures, 1):
            records = pitch_records(measure, staff)
            pitches = [midi(*n["pitch"]) for n in records]
            ordered.extend((index, n) for n in records)
            for earlier, other in reversed(history):
                if len(pitches) < 3 or len(pitches) != len(other):
                    continue
                diffs = [a - b for a, b in zip(pitches, other)]
                if (all(d in (0, 12, -12) for d in diffs) and any(diffs)
                        and diffs.count(0) * 2 >= len(diffs)):
                    detail = ", ".join(f"{note_name(a)} vs {note_name(b)}"
                                       for a, b in zip(pitches, other) if a != b)
                    flag(index, staff, "octave_repeat", f"{detail} in m{earlier}")
                    break
            history.append((index, pitches))
            onsets = defaultdict(list)
            for record in records:
                value = midi(*record["pitch"])
                if (staff == 1 and (value > 93 or value < 43)
                        or staff == 2 and (value < 28 or value > 76)):
                    flag(index, staff, "range", f"{note_name(value)} (midi {value})")
                if record["onset"] is not None:
                    onsets[record["onset"]].append(value)
            melody.extend((index, (max if staff == 1 else min)(values))
                          for _, values in sorted(onsets.items()))
            # #8342: one hand can't hold a chord wider than a 10th (Love Dance bar 14: OMR doubled
            # G4+B4 an octave up). A chord the file marks rolled (<arpeggiate>) is played spread.
            rolled = {r["onset"] for r in records
                      if any(_name(e) == "arpeggiate" for e in r["element"].iter())}
            for onset, values in sorted(onsets.items()):
                span = max(values) - min(values)
                if (span > HAND_SPAN or len(set(values)) >= 4 and span > FULL_HAND_SPAN) and onset not in rolled:
                    flag(index, staff, "hand_span",
                         f"{note_name(min(values))}-{note_name(max(values))} at once "
                         f"({len(set(values))} notes, {span} semitones)")
            try:
                expected = int(measure["beats"]) * 4 / measure["beat_type"]
            except (TypeError, ValueError, ZeroDivisionError):
                continue
            if expected <= 0 or not records:
                continue
            # OSMD times each voice on its own, so homr's missing <backup> between voices
            # is harmless; a bar is wrong only when a voice itself over- or under-fills it. #9644
            voices = [v for (st, _), v in fills[index - 1].items() if st == str(staff)]
            if any(v > expected + Fraction(1, 64) for v in voices):
                flag(index, staff, "bar_length", f"overfull: voices hold {sorted(set(voices))}, expected {expected}")
            elif (voices and all(v < expected - Fraction(1, 64) for v in voices)
                  and index not in (1, len(score.measures)) and index not in halves and (index, str(staff)) not in right):
                flag(index, staff, "bar_length", f"underfull: voices hold {sorted(set(voices))}, expected {expected}")
        for before, current, after in zip(melody, melody[1:], melody[2:]):
            a, b, c = before[1], current[1], after[1]
            # An exact octave from a neighbour is an ordinary octave figure, not a spike.
            if (abs(b - a) >= 12 and abs(b - c) >= 12 and abs(a - c) <= 7
                    and 12 not in (abs(b - a), abs(b - c))):
                flag(current[0], staff, "leap",
                     f"{note_name(b)} between {note_name(a)} and {note_name(c)}")
        pending = Counter()
        for position, (index, record) in enumerate(ordered):
            value, types = midi(*record["pitch"]), tie_types(record["element"])
            if "stop" in types:
                if pending[value]:
                    pending[value] -= 1
                else:
                    flag(index, staff, "tie_orphan", note_name(value) + " stop without start")
            if "start" in types:
                following = next((n for _, n in ordered[position + 1:position + 9]
                                  if midi(*n["pitch"]) == value), None)
                if following is None or "stop" not in tie_types(following["element"]):
                    flag(index, staff, "tie_unclosed",
                         note_name(value) + " start without matching stop in next 8 notes")
                pending[value] += 1
    tuplet_flags(score, flag)
    voice_flags(score, bars, right, flag)
    sign_flags(score, bars, flag)
    start_flags(score, fills, flag)
    # The bar content the piece usually has vs its declared meter: a misread time signature. #9625
    declared = Counter(bar_quarters(m) for m in score.measures)
    usual = Counter(v for f in fills for v in f.values())
    if usual and declared:
        meter, (content, count) = declared.most_common(1)[0][0], usual.most_common(1)[0]
        if meter != content:
            first = score.measures[0]
            flag(1, None, "time_signature",
                 f"declared {first['beats']}/{first['beat_type']} ({meter} quarters) but bars usually hold "
                 f"{content} quarters ({count}/{sum(usual.values())} voice-bars)")
    for index, measure in enumerate(score.measures, 1):
        for direction in _children(measure["element"], "direction"):
            try:
                staff = int(_text(direction, "staff", "1"))
            except ValueError:
                staff = None
            for element in direction.iter():
                if _name(element) == "octave-shift":
                    flag(index, staff, "octave_shift",
                         f"type={element.get('type', '?')} size={element.get('size', '8')}")
                elif _name(element) == "words":
                    text = "".join(element.itertext()).strip()
                    if re.fullmatch(r"[1-5]+", text):
                        flag(index, staff, "numeric_words", text)
    return flags


def vision_flags(score, directory, slug):
    flags, by_number, drift = [], defaultdict(list), set()
    for index, measure in enumerate(score.measures, 1):
        by_number[measure["number"]].append(index)

    def add(number, staff, check, detail):
        indexes = by_number.get(str(number), [])
        if len(indexes) == 1:
            flags.append(dict(measure=indexes[0], number=str(number), staff=staff,
                              check=check, detail=ascii_text(detail)))

    report = directory / "reports" / f"{slug}.unmatched.json"
    grouped = defaultdict(list)
    if report.exists():
        for item in read_json(report).get("unmatched", []):
            grouped[item.get("measure")].append(str(item.get("reason", "unknown")))
    for number, reasons in grouped.items():
        counts = ", ".join(f"{r}:{n}" for r, n in sorted(Counter(reasons).items()))
        add(number, None, "vision_unmatched", f"{len(reasons)} items ({counts})")
    items = [(kind, item) for path in sorted((directory / "reads").glob(f"{slug}.*.json"))
             for kind, entries in read_json(path).items() if kind in ("fingerings", "chords", "expressions")
             for item in entries]
    # A pickup bar or printed numbering shifts every bar alike; only a change in that shift is drift.
    offsets = Counter(item["printed_bar"] - item["measure"] for _, item in items
                      if type(item.get("measure")) is int and type(item.get("printed_bar")) is int)
    usual = offsets.most_common(1)[0][0] if offsets else 0
    for kind, item in items:
        number, printed = item.get("measure"), item.get("printed_bar")
        staff = item.get("staff")
        if (type(number) is int and type(printed) is int
                and printed - number != usual and number not in drift):
            add(number, staff, "bar_number_drift",
                f"printed {printed} vs listing {number} (usual shift {usual:+d})")
            drift.add(number)
        try:
            if _fraction(item.get("confidence")) <= Fraction(3, 10):
                add(number, staff, "vision_lowconf",
                    f"{kind} confidence={item['confidence']}")
        except (ValueError, TypeError, ZeroDivisionError):
            pass
    return flags


def lint_piece(path, annotate_dir=None):
    path = Path(path)
    score, raw_path = Score(path), path.with_suffix(".pre-annotate.musicxml")
    flags, raw = lint_score(score), None
    if raw_path.exists():
        raw = Score(raw_path)
        identities = {(f["measure"], f["staff"], f["check"], f["detail"]) for f in flags}
        for flag in lint_score(raw):
            if (flag["measure"], flag["staff"], flag["check"], flag["detail"]) not in identities:
                flags.append(dict(flag, raw_only=True))
    if annotate_dir is not None:
        flags.extend(vision_flags(score, Path(annotate_dir), path.stem))
    flags.sort(key=lambda f: (f["measure"], f["staff"] or 0, f["check"], f["detail"]))
    return dict(measures=len(score.measures), raw_measures=len(raw.measures) if raw else None,
                flags=flags, counts=dict(sorted(Counter(f["check"] for f in flags).items())))


def compare_piece(path, homr_dir, oemer_dir):
    path = Path(path)
    slug = path.stem
    homr = {p.stem: p for p in (Path(homr_dir) / slug).glob("*.musicxml")}
    oemer = {p.stem: p for p in (Path(oemer_dir) / slug).glob("*.musicxml")}
    if not homr and not oemer:
        return {}
    stems = {p.stem for p in (path.parent / "pages" / slug).glob("*.png")} | homr.keys() | oemer.keys()
    raw = path.with_suffix(".pre-annotate.musicxml")
    library = Score(raw if raw.exists() else path)
    pages, flags, missing, offset, matched_total, token_total = {}, [], [], 0, 0, 0
    homr_complete = True  # a bar-count verdict needs every page re-read by homr
    for stem in sorted(stems):
        h = Score(homr[stem]) if stem in homr else None
        homr_complete = homr_complete and h is not None
        base = offset
        offset += len(h.measures) if h else 0
        if h is None or stem not in oemer:
            missing.append(stem)
            continue
        o = Score(oemer[stem])
        page_matched, page_total, per_staff = 0, 0, {}

        def flag(local, staff, check, detail):
            mapped = base + local
            flags.append(dict(measure=mapped if mapped <= len(library.measures) else None,
                              page=stem, page_measure=local, staff=staff,
                              check=check, detail=ascii_text(detail)))

        for staff in (1, 2):
            tokens = [(i, midi(*n["pitch"])) for i, m in enumerate(h.measures, 1)
                      for n in pitch_records(m, staff, document=True)]
            other = [midi(*n["pitch"]) for m in o.measures
                     for n in pitch_records(m, staff, document=True)]
            values = [value for _, value in tokens]
            matches, octaves = Counter(), defaultdict(list)
            for tag, a, b, c, d in SequenceMatcher(None, values, other, autojunk=False).get_opcodes():
                if tag == "equal":
                    matches.update(tokens[j][0] for j in range(a, b))
                elif tag == "replace":
                    for j, k in zip(range(a, b), range(c, d)):
                        if values[j] != other[k] and (values[j] - other[k]) % 12 == 0:
                            octaves[tokens[j][0]].append(
                                f"{note_name(values[j])} vs {note_name(other[k])}")
            totals = Counter(local for local, _ in tokens)
            for local, measure in enumerate(h.measures, 1):
                mapped = base + local
                if mapped <= len(library.measures):
                    lib = sorted(midi(*n["pitch"]) for n in pitch_records(library.measures[mapped - 1], staff))
                    fresh = sorted(midi(*n["pitch"]) for n in pitch_records(measure, staff))
                    if lib != fresh:
                        flag(local, staff, "homr_unstable", f"library {lib} vs homr {fresh}")
                if totals[local] >= 2:
                    if octaves[local]:
                        flag(local, staff, "engine_octave", ", ".join(octaves[local]))
                    agreement = matches[local] / totals[local]
                    if agreement < 0.5:
                        flag(local, staff, "engine_low", f"agreement {agreement:.3f} ({matches[local]}/{totals[local]})")
            matched = sum(matches.values())
            per_staff[staff] = matched / len(tokens) if tokens else 1.0
            page_matched += matched
            page_total += len(tokens)
        pages[stem] = dict(homr_measures=len(h.measures), oemer_measures=len(o.measures),
                           agreement=page_matched / page_total if page_total else 1.0,
                           per_staff=per_staff)
        matched_total += page_matched
        token_total += page_total
    result = dict(pages=pages, piece_agreement=matched_total / token_total if token_total else 1.0,
                  missing_pages=missing, flags=flags)
    if homr_complete and offset != len(library.measures):
        result["bar_count_mismatch"] = dict(library=len(library.measures), homr=offset)
    return result


def flag_reason(flag):
    check = flag["check"]
    if check == "bar_length":
        return check + " " + flag["detail"].split(":", 1)[0]
    return check


def verdict(lint, cmp=None):
    """(pitch verdict, rhythm verdict, reason counts) for one piece."""
    flags = lint.get("flags", []) + (cmp or {}).get("flags", [])
    reasons = Counter(flag_reason(f) for f in flags if not f.get("raw_only"))
    failed = False
    if cmp:
        if cmp.get("bar_count_mismatch") is not None:
            reasons["bar_count_mismatch"] += 1
            failed = True
        if cmp.get("piece_agreement", 1.0) < VERDICT_RULE["minimum_agreement"]:
            reasons["piece_agreement"] += 1
            failed = True
    pitch = ("failed" if failed else "suspect"
             if reasons.keys() & VERDICT_RULE["pitch_checks"] else "verified")
    rhythm = "misread" if reasons.keys() & VERDICT_RULE["rhythm_checks"] else "ok"
    return pitch, rhythm, dict(sorted(reasons.items()))


def render_report(lint, cmp=None):
    def cell(value):
        return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")
    lp, cp = lint.get("pieces", {}), (cmp or {}).get("pieces", {})
    judged = VERDICT_RULE["pitch_checks"] | VERDICT_RULE["rhythm_checks"]
    lines = ["# OMR audit", "",
             "Pitch: verified (no pitch flag) / suspect / failed. Rhythm: ok / misread.", "",
             "| slug | bars | pitch | rhythm | pitch-flagged bars | reasons |",
             "| --- | ---: | --- | --- | --- | --- |"]
    pitch_counts, rhythm_counts, details = Counter(), Counter(), []
    for slug in sorted(lp.keys() | cp.keys()):
        piece, comparison = lp.get(slug, {}), cp.get(slug)
        pitch, rhythm, reasons = verdict(piece, comparison)
        pitch_counts[pitch] += 1
        rhythm_counts[rhythm] += 1
        flags = [f for f in piece.get("flags", []) + (comparison or {}).get("flags", [])
                 if not f.get("raw_only")]
        pitch_flags = [f for f in flags if f["check"] in VERDICT_RULE["pitch_checks"]]
        bars = sorted({f["measure"] for f in pitch_flags if type(f.get("measure")) is int})
        listing = ", ".join(map(str, bars[:20])) + (f" +{len(bars) - 20} more" if len(bars) > 20 else "")
        primary = [f"{r}:{n}" for r, n in reasons.items()
                   if r in judged or r in ("bar_count_mismatch", "piece_agreement")]
        notes = [f"{r}:{n}" for r, n in reasons.items() if f"{r}:{n}" not in primary]
        reason_text = "; ".join(primary + (["notes: " + ", ".join(notes)] if notes else []))
        lines.append("| " + " | ".join(cell(v) for v in (
            slug, piece.get("measures", "-"), pitch, rhythm, listing or "-", reason_text or "-")) + " |")
        if pitch != "verified":
            details.extend(["", f"## {cell(slug)}", ""])
            if comparison and comparison.get("bar_count_mismatch") is not None:
                details.append(f"Bar count mismatch: {comparison['bar_count_mismatch']}.")
            if comparison and comparison.get("piece_agreement", 1) < VERDICT_RULE["minimum_agreement"]:
                details.append(f"Piece agreement: {comparison['piece_agreement']:.3f}.")
            for flag in pitch_flags:
                location = f"m{flag.get('measure') or '?'} s{flag.get('staff') or '?'}"
                suffix = f" (page {flag['page']} m{flag['page_measure']})" if "page" in flag else ""
                details.append(f"- {location} {flag['check']}: {cell(flag['detail'])}{suffix}")
    total = sum(pitch_counts.values())
    lines.extend(["", f"Pitch: verified {pitch_counts['verified']} / suspect {pitch_counts['suspect']} / "
                  f"failed {pitch_counts['failed']} of {total}. Rhythm: ok {rhythm_counts['ok']} / "
                  f"misread {rhythm_counts['misread']}."])
    return "\n".join(lines + details) + "\n"


TRUST_SOURCE = "omr_audit"
TRUST_FILE = "trust.json"


def bar_ranges(bars, limit=6) -> str:
    """Format consecutive bars as compact ranges."""
    values = sorted(set(bars))
    if not values:
        return ""

    runs = []
    start = end = values[0]
    for bar in values[1:]:
        if bar == end + 1:
            end = bar
        else:
            runs.append(str(start) if start == end else f"{start}-{end}")
            start = end = bar
    runs.append(str(start) if start == end else f"{start}-{end}")

    shown = runs[:max(0, limit)]
    result = ", ".join(shown)
    remaining = len(runs) - len(shown)
    if remaining:
        result += f" (+{remaining} more)"
    return result


def confirmed_bars(report_text: str) -> dict:
    """Collect bars tagged as confirmed misreads."""
    result = {}
    in_section = False
    slug = None

    for line in report_text.splitlines():
        if not in_section:
            if line == "## Confirmed errors, piece by piece":
                in_section = True
            continue

        if line.startswith("## "):
            break
        if line.startswith("### "):
            slug = line[4:].strip()
            continue
        if slug is None or not line.startswith("- m"):
            continue
        if "[real_misread]" not in line:
            continue

        match = re.match(r"^- m(\d+)(?:-m?(\d+))?\b", line)
        if match is None:
            continue
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) is not None else start
        end = max(start, end)
        result.setdefault(slug, set()).update(range(start, end + 1))

    return result


def rhythm_bars(lint_piece) -> tuple:
    """Collect time-signature findings and rhythm bars."""
    has_time_signature = False
    bars = set()
    if lint_piece is None:
        return has_time_signature, bars

    for flag in lint_piece.get("flags", []):
        if flag.get("raw_only"):
            continue
        if flag.get("check") == "time_signature":
            has_time_signature = True
        elif flag_reason(flag) in VERDICT_RULE["rhythm_checks"]:
            measure = flag.get("measure")
            if type(measure) is int:
                bars.add(measure)

    return has_time_signature, bars


def issue_note(lint_piece, pitch_bars) -> str | None:
    """Describe open issues in plain language."""
    has_time_signature, bars = rhythm_bars(lint_piece)
    parts = []
    if has_time_signature:
        parts.append("wrong time signature")
    if bars:
        parts.append("timing off in bars " + bar_ranges(bars))
    pitch_ranges = bar_ranges(pitch_bars)
    if pitch_ranges:
        parts.append("notes misread in bars " + pitch_ranges)
    return "; ".join(parts) if parts else None


def piece_trust(lint_piece, pitch_bars, repair, compare_piece) -> dict:
    """Determine trust with open issues taking priority."""
    repaired = isinstance(repair, dict)
    # The report's pitch bars predate the repairs; a repaired piece's open
    # issues come from its re-lint and its remaining_note instead.
    note = issue_note(lint_piece, type(pitch_bars)() if repaired else pitch_bars)
    if note is not None:
        return {"status": "issues", "note": note, "source": TRUST_SOURCE}
    if repaired and str(repair.get("remaining_note") or "").strip():
        return {
            "status": "issues",
            "note": "a few bars still differ from the page",
            "source": TRUST_SOURCE,
        }

    if (
        isinstance(repair, dict)
        and repair.get("fully_checked") is True
        and not str(repair.get("remaining_note") or "").strip()
    ):
        return {
            "status": "checked",
            "note": "checked against the page",
            "source": TRUST_SOURCE,
        }

    if (
        isinstance(compare_piece, dict)
        and compare_piece.get("piece_agreement", 0)
        >= VERDICT_RULE["checked_agreement"]
        and "bar_count_mismatch" not in compare_piece
        and not compare_piece.get("missing_pages")
    ):
        return {
            "status": "checked",
            "note": "checked against the page",
            "source": TRUST_SOURCE,
        }

    return {
        "status": "unverified",
        "note": "not yet checked against the page",
        "source": TRUST_SOURCE,
    }


def load_trust(path) -> dict:
    """Load trust entries without hiding corrupt data."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("trust.json must hold a JSON object")
    return data


def merge_trust(existing, computed) -> dict:
    """Merge entries while preserving other writers."""
    merged = dict(existing)
    for key, value in computed.items():
        if key in existing:
            previous = existing[key]
            if (
                isinstance(previous, dict)
                and "source" in previous
                and previous["source"] != TRUST_SOURCE
            ):
                continue
        merged[key] = value

    for key, value in existing.items():
        if (
            key not in computed
            and isinstance(value, dict)
            and value.get("source") == TRUST_SOURCE
        ):
            del merged[key]

    return dict(sorted(merged.items()))


def write_trust(path, data) -> None:
    """Replace the trust file atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(temporary, path)


def possible_missed_ties(score) -> int:
    """Count notes that run to the bar line into the same pitch on the same staff, untied (#5085).

    A silent safety net for the tie read: it goes into trust.json as a number, never
    into lint flags or Review cards, because repeated notes across a bar line are
    often meant to be struck again."""
    count = 0
    for measure, following in zip(score.measures, score.measures[1:]):
        ends = [n["onset"] + n["duration"] for n in measure["notes"]
                if n["onset"] is not None and n["duration"] is not None]
        if not ends:
            continue
        length = max(ends)
        firsts = {(n["staff"], n["pitch"]) for n in following["notes"]
                  if n["onset"] == 0 and n["pitch"] is not None and not n["tied_into"]}
        count += sum(1 for n in measure["notes"]
                     if n["pitch"] is not None and n["onset"] is not None
                     and n["duration"] is not None and n["onset"] + n["duration"] == length
                     and n["duration"] >= length / 2 and not n["tied_on"]
                     and (n["staff"], n["pitch"]) in firsts)
    return count


def trust_entries(library, annotate, report=None) -> dict:
    """Compute trust entries for library scores."""
    library = Path(library)
    annotate = Path(annotate)
    lint_path = annotate / "lint.json"
    if not lint_path.exists():
        raise FileNotFoundError(f"Required lint.json is missing: {lint_path}")
    lint = read_json(lint_path)["pieces"]

    pitch = {}
    if report is not None:
        report_path = Path(report)
        if report_path.exists():
            pitch = confirmed_bars(report_path.read_text(encoding="utf-8"))

    repairs_path = annotate / "repairs.json"
    repairs = read_json(repairs_path) if repairs_path.exists() else {}
    compare_path = annotate / "compare.json"
    compare = read_json(compare_path)["pieces"] if compare_path.exists() else {}

    entries = {}
    for path in sorted(library.glob("*.musicxml")):
        if path.name.endswith((".pre-annotate.musicxml", ".omr-raw.musicxml")):
            continue
        slug = path.stem
        entries[path.name] = piece_trust(
            lint.get(slug),
            pitch.get(slug, set()),
            repairs.get(path.name),
            compare.get(slug),
        )
        try:
            missed = possible_missed_ties(Score(path))
        except (OSError, ValueError, SyntaxError):  # ET.ParseError is a SyntaxError
            missed = 0
        if missed:
            entries[path.name]["possible_missed_ties"] = missed
    return entries


def trust_command(library, annotate, report, out) -> dict:
    """Compute, merge, and write library trust entries."""
    entries = trust_entries(library, annotate, report)
    merged = merge_trust(load_trust(out), entries)
    write_trust(out, merged)
    return entries


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("lint", "compare"):
        sub = commands.add_parser(command)
        sub.add_argument("library", type=Path)
        if command == "compare":
            sub.add_argument("homr", type=Path)
            sub.add_argument("oemer", type=Path)
        else:
            sub.add_argument("--annotate", type=Path)
        sub.add_argument("--only")
        sub.add_argument("--out", required=True, type=Path)
    sub = commands.add_parser("trust")
    sub.add_argument("library", type=Path)
    sub.add_argument("--annotate", type=Path)
    sub.add_argument("--report", type=Path)
    sub.add_argument("--out", type=Path)
    sub = commands.add_parser("report")
    sub.add_argument("lint", type=Path)
    sub.add_argument("compare", nargs="?", type=Path)
    sub.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "trust":
            library = args.library
            reports = sorted(library.glob("omr_audit_*.md"))
            entries = trust_command(library, args.annotate or library.parent / "annotate" / "omr_audit",
                                    args.report or (reports[-1] if reports else None),
                                    args.out or library / TRUST_FILE)
            counts = Counter(entry["status"] for entry in entries.values())
            print(f"trust: checked {counts['checked']} / issues {counts['issues']} / unverified {counts['unverified']}")
            return
        if args.command == "report":
            protected = [args.lint] + ([args.compare] if args.compare else [])
            output = render_report(read_json(args.lint), read_json(args.compare) if args.compare else None)
        else:
            selected = set(args.only.split(",")) if args.only else None
            files = sorted(p for p in args.library.glob("*.musicxml")
                           if not p.name.endswith(".omr-raw.musicxml") and ".pre-" not in p.name  # backups
                           and (selected is None or p.stem in selected))
            protected = list(args.library.glob("*.musicxml")) + list(args.library.glob("pages/**/*.png"))
            if args.command == "compare":
                protected += list(args.homr.glob("*/*.musicxml")) + list(args.oemer.glob("*/*.musicxml"))
            elif args.annotate:
                protected += list((args.annotate / "reports").glob("*.json")) + list((args.annotate / "reads").glob("*.json"))
            pieces = {}
            for path in files:
                piece = (lint_piece(path, args.annotate) if args.command == "lint"
                         else compare_piece(path, args.homr, args.oemer))
                if not piece:
                    continue
                pieces[path.stem] = piece
                summary = (f"{piece['measures']} bars " + " ".join(f"{k}:{v}" for k, v in piece["counts"].items())
                           if args.command == "lint" else
                           f"{len(piece['pages'])} pages agreement={piece['piece_agreement']:.3f} "
                           f"missing={len(piece['missing_pages'])}" +
                           (" bar_count_mismatch" if "bar_count_mismatch" in piece else ""))
                print(ascii_text(f"{path.stem}: {summary}"))
            output = json.dumps({"pieces": pieces}, ensure_ascii=True, indent=2) + "\n"
        if args.out.resolve() in {p.resolve() for p in protected}:
            raise ValueError("--out must not overwrite an input file")
        args.out.write_text(output, encoding="utf-8")
    except Exception as error:
        parser.error(ascii_text(error))


if __name__ == "__main__":
    main()
