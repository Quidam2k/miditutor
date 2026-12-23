"""#8543: where each note of a score sits, the marks on it, and which note it became in a corrected score.

No files and no database here: bytes in, bytes or plain values out. scripts/score_master.py keeps the list.

A mark is a finger ("1" to "5") or a tie to the previous note ("hold"). A note's address is
"bar/staff/beat/pitch", the beat being quarters from the start of the bar as an exact fraction. Two voices on
one note share an address: such a note can't take a mark, and is never guessed.
"""
from __future__ import annotations

import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from xml.parsers import expat

sys.path.insert(0, str(Path(__file__).resolve().parent))
from annotate_scan import DOCTYPE_RE, _child, _children, _document_text, _name  # noqa: E402
from set_fingering import _edit, _edit_hold, _hold_marks, _midi, _number  # noqa: E402

FINGER, TIE = "finger", "tie"
# Only in a working copy (score_master.py get), never in a score anyone opens: which note and bar is which.
NOTE_TAG, BAR_TAG, BASE_TAG = "mt-note", "mt-bar", "mt-from"

# What JavaScript's trim() takes off, so both sides hash the same text.
_JS_SPACE = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_WRAPPERS = {"technical", "notations", "play"}


def notes_hash(data: bytes) -> str:
    """The score without fingers and tie marks: the same hash as contentSha256 in src/main/contentSha.ts."""
    root: list = ["", [], []]
    stack = [root]

    def start(name, attributes):
        element = [name, sorted(zip(attributes[::2], attributes[1::2])), []]
        stack[-1][2].append(element)
        stack.append(element)

    def text(value):
        children = stack[-1][2]
        if children and isinstance(children[-1], str):
            children[-1] += value
        else:
            children.append(value)

    parser = expat.ParserCreate()  # no namespaces: names stay as written, as in scoreContent.ts
    parser.ordered_attributes = True
    parser.StartElementHandler = start
    parser.EndElementHandler = lambda _name: stack.pop()
    parser.CharacterDataHandler = text
    try:
        parser.Parse(data, True)
    except (expat.ExpatError, LookupError) as err:
        raise ValueError(f"not a whole score: {err}") from err

    def quoted(value):
        return json.dumps(value, ensure_ascii=False)

    def tokens(node) -> list[str]:
        name, attributes, children = node
        if name == "fingering" or (name == "other-play" and ("type", "miditutor") in attributes):
            return []
        inside: list[str] = []
        for child in children:
            if not isinstance(child, str):
                inside += tokens(child)
            elif child.strip(_JS_SPACE):
                inside.append("text:" + quoted(child.strip(_JS_SPACE)))
        if not inside and name in _WRAPPERS:
            return []
        shown = "".join(f" {k}={quoted(v)}" for k, v in attributes)
        return [f"<{name}{shown}>", *inside, f"</{name}>"]

    return hashlib.sha256("\n".join(tokens(root[2][0])).encode("utf-8")).hexdigest()


@dataclass(eq=False)
class Note:
    element: ET.Element
    bar: int
    staff: int
    onset: Fraction
    midi: Fraction
    length: Fraction
    voice: str

    @property
    def key(self) -> str:
        return f"{self.bar}/{self.staff}/{self.onset}/{self.midi}"

    @property
    def finger(self) -> str:
        found = [(f.text or "").strip() for n in _children(self.element, "notations")
                 for t in _children(n, "technical") for f in _children(t, "fingering")]
        if len(found) > 1:
            raise ValueError(f"two fingers on one note at {self.key}")
        return found[0] if found else ""

    @property
    def tie(self) -> str:
        return "hold" if _hold_marks(self.element) else ""

    @property
    def kept(self) -> bool:
        """In a working copy: a note the tool kept, not one it wrote."""
        return self.element.get(NOTE_TAG) is not None

    @property
    def tied_in_print(self) -> bool:
        return any(t.get("type") == "stop" for t in _children(self.element, "tie"))


class Sheet:
    """One score, read once: its bars, its pitched notes in print order, and each address."""

    def __init__(self, data: bytes):
        try:
            found = DOCTYPE_RE.search(_document_text(data))
            self.doctype = found.group(0) if found else None
            self.root = ET.fromstring(data, ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True)))
        except (ET.ParseError, LookupError) as err:  # LookupError: an encoding nobody knows
            raise ValueError(f"not a whole score: {err}") from err
        if _name(self.root) != "score-partwise":
            raise ValueError("expected score-partwise")
        parts = _children(self.root, "part")
        if len(parts) != 1:
            raise ValueError(f"{len(parts)} parts: only a piano score with one part can be kept")
        self.bars = _children(parts[0], "measure")
        self.notes: list[Note] = []
        divisions = Fraction(1)
        for index, bar in enumerate(self.bars, 1):
            cursor = previous = Fraction(0)
            for element in bar:
                name = _name(element)
                if name == "attributes":
                    divisions = _number(element, "divisions", divisions)
                    if divisions <= 0:
                        raise ValueError("divisions must be positive")
                elif name in ("backup", "forward"):
                    length = _number(element, "duration", Fraction(0))
                    cursor += -length if name == "backup" else length
                elif name == "note":
                    chord = _child(element, "chord") is not None
                    start = previous if chord else cursor
                    previous = start
                    length = _number(element, "duration", Fraction(0))
                    if not chord:
                        cursor += length
                    midi, staff = _midi(element), _number(element, "staff", Fraction(1))
                    if midi is not None and staff.denominator == 1:
                        voice = _child(element, "voice")
                        self.notes.append(Note(element, index, int(staff), start / divisions, midi, length / divisions,
                                               "" if voice is None else (voice.text or "").strip()))
        self.at: dict[str, list[Note]] = {}
        for note in self.notes:
            self.at.setdefault(note.key, []).append(note)

    def only(self, key: str) -> Note | None:
        """The note there, if there is exactly one."""
        found = self.at.get(key, ())
        return found[0] if len(found) == 1 else None

    def find(self, bar: int, staff: int, onset, midi) -> str:
        """The address an app's edit means: its beat is a rounded number. Raises ValueError, in his words."""
        near = {n.key for n in self.notes if n.bar == bar and n.staff == staff and n.midi == Fraction(str(midi))
                and abs(n.onset - Fraction(str(onset))) < Fraction(1, 10000)}
        if not near:
            raise ValueError("no such note")
        if len(near) > 1 or self.only(next(iter(near))) is None:
            raise ValueError("two notes share this spot")
        return near.pop()

    def marks(self) -> dict[tuple[str, str], str]:
        """Every finger and tie: (address, kind) -> value. Raises when one sits where it has no address of its own."""
        out = {}
        for note in self.notes:
            for kind, value in ((FINGER, note.finger), (TIE, note.tie)):
                if value:
                    if self.only(note.key) is None:
                        raise ValueError(f"a mark on two notes that share a spot at {note.key}")
                    out[note.key, kind] = value
        return out

    def data(self) -> bytes:
        if self.root.tag.startswith("{"):
            ET.register_namespace("", self.root.tag[1:].split("}", 1)[0])
        out = ET.tostring(self.root, encoding="utf-8", xml_declaration=True)
        if self.doctype:
            declaration, _, body = out.partition(b"\n")
            out = b"\n".join((declaration, self.doctype.encode("utf-8"), body))
        return out


def with_marks(data: bytes, wanted: dict[tuple[str, str], str]) -> bytes:
    """The score with exactly these marks. Unchanged bytes when it has them already.

    Checked before it is handed out: every mark is there, no other is, and no note changed."""
    sheet = Sheet(data)
    have = sheet.marks()
    if have == wanted:
        return data
    for key, kind in have.keys() | wanted.keys():
        value = wanted.get((key, kind), "")
        if value == have.get((key, kind), ""):
            continue
        note = sheet.only(key)
        if note is None:
            raise ValueError(f"no single note at {key}")
        if kind == FINGER:
            _edit(note.element, value or None)
        else:
            _edit_hold(note.element, value == "hold")
    out = sheet.data()
    if Sheet(out).marks() != wanted or notes_hash(out) != notes_hash(data):
        raise ValueError("the score came out different from what was asked")
    return out


# --- a working copy, and what became of each note in it ---

def tagged(data: bytes, base: str) -> bytes:
    """A working copy: each note and bar carries its number, which a tool that keeps the note keeps too.

    `base` is the notes hash it was taken from."""
    sheet = Sheet(data)
    sheet.root.set(BASE_TAG, base)
    for number, bar in enumerate(sheet.bars):
        bar.set(BAR_TAG, str(number))
    for number, note in enumerate(sheet.notes):
        note.element.set(NOTE_TAG, str(number))
    return sheet.data()


def untagged(data: bytes) -> bytes:
    sheet = Sheet(data)
    tags = [(element, tag) for element in sheet.root.iter() for tag in (NOTE_TAG, BAR_TAG, BASE_TAG) if tag in element.attrib]
    for element, tag in tags:
        del element.attrib[tag]
    return sheet.data() if tags else data


def _same_lane(old: list[Note], new: list[Note]) -> list[tuple[Note, Note]]:
    """Notes of one staff, in a bar written anew: only the pairs there is no doubt about.

    A pitch pairs up in order when it comes equally often in both and each one's neighbours are the same pitches.
    A single note whose pitch was corrected pairs with the one now on its beat, if nothing else changed and it has as
    many notes before it as it had: a chord's lower note rebuilt as its top note is another note."""
    def spot(note):
        return note.bar, note.onset, note.midi

    old, new = sorted(old, key=spot), sorted(new, key=spot)
    first_old, first_new = (min((n.bar for n in lane), default=0) for lane in (old, new))
    was, now = ({(n.bar - first, n.onset, n.midi): n for n in lane} for lane, first in ((old, first_old), (new, first_new)))
    gone, come = was.keys() - now.keys(), now.keys() - was.keys()
    if len(was) == len(old) and len(now) == len(new) and len(gone) == len(come) <= 1:
        if not gone or (min(gone)[:2] == min(come)[:2] and old.index(was[min(gone)]) == new.index(now[min(come)])):
            pairs = [(was[k], now[k]) for k in was.keys() & now.keys()]
            return pairs + ([(was[min(gone)], now[min(come)])] if gone else [])

    def around(lane, i):
        return (lane[i - 1].midi if i else None, lane[i + 1].midi if i + 1 < len(lane) else None)

    pairs = []
    for pitch in {n.midi for n in old}:
        a, b = ([i for i, n in enumerate(lane) if n.midi == pitch] for lane in (old, new))
        if len(a) == len(b) and all(around(old, i) == around(new, j) for i, j in zip(a, b)):
            pairs += [(old[i], new[j]) for i, j in zip(a, b)]
    return pairs


def _by_staff(old: list[Note], new: list[Note]) -> list[tuple[Note, Note]]:
    return [pair for staff in {n.staff for n in old}
            for pair in _same_lane([n for n in old if n.staff == staff], [n for n in new if n.staff == staff])]


def _in_bars(sheet: Sheet) -> list[list[Note]]:
    out: list[list[Note]] = [[] for _ in sheet.bars]
    for note in sheet.notes:
        out[note.bar - 1].append(note)
    return out


def _by_tag(old: Sheet, new: Sheet) -> list[tuple[Note, Note]]:
    """`new` was made from a working copy of `old`. A note that kept its number is the same note."""
    seen = Counter(n.element.get(NOTE_TAG) for n in new.notes)
    kept = {n.element.get(NOTE_TAG): n for n in new.notes if seen[n.element.get(NOTE_TAG)] == 1}
    kept.pop(None, None)
    pairs = [(note, kept[str(i)]) for i, note in enumerate(old.notes) if str(i) in kept]
    done_old, done_new = {id(a) for a, _ in pairs}, {id(b) for _, b in pairs}
    # A bar written anew, and the bars split off from it: those after it without a number of their own.
    count = Counter(bar.get(BAR_TAG) for bar in new.bars)
    home: str | None = None
    group: dict[str, list[Note]] = {}
    for bar, notes in zip(new.bars, _in_bars(new)):
        tag = bar.get(BAR_TAG)
        if tag is not None:
            home = tag if count[tag] == 1 else None
        if home is not None:
            group.setdefault(home, []).extend(notes)
    for i, notes in enumerate(_in_bars(old)):
        if any(id(n) not in done_old for n in notes):
            pairs += [(a, b) for a, b in _by_staff(notes, group.get(str(i), [])) if id(a) not in done_old and id(b) not in done_new]
    return pairs


def _by_bar(old: Sheet, new: Sheet) -> list[tuple[Note, Note]]:
    """Two files with nothing to say which note is which: bar by bar, and only if no bar can have moved."""
    if len(old.bars) != len(new.bars):
        return []
    was, now = _in_bars(old), _in_bars(new)
    # Each hand and each voice by itself as well: one that stayed as it was would hide that another one moved.
    lanes = {(None, None)} | {lane for n in old.notes + new.notes for lane in ((n.staff, None), (n.staff, n.voice))}
    for staff, voice in lanes:
        if _moved(*([[(n.staff, n.onset, n.midi, n.length) for n in bar if staff in (None, n.staff) and voice in (None, n.voice)]
                     for bar in side] for side in (was, now))):
            return []
    return [pair for a, b in zip(was, now) for pair in _by_staff(a, b)]


def _moved(was: list[list], now: list[list]) -> bool:
    """Whether some bar may have gone to another place."""
    changed = [i for i, (a, b) in enumerate(zip(was, now)) if a != b]

    def alike(i, j):
        return sum((Counter(was[i]) & Counter(now[j])).values())

    # A bar that looks as much like another as like its own was moved, not corrected, or nobody can tell. Better one
    # refusal too many than a finger on another bar's note.
    return (any(j != i and alike(i, j) >= max(alike(i, i), 1) for i in changed for j in changed)
            or any(alike(j, i) > alike(i, i) for i in changed for j in (i - 1, i + 1) if 0 <= j < len(was)))


def match(old: Sheet, new: Sheet) -> dict[str, str]:
    """Old address -> new address, for each note known for certain to be the same one. No entry = not known."""
    by_tag = any(bar.get(BAR_TAG) is not None for bar in new.bars)
    pairs = [(a.key, b.key) for a, b in (_by_tag if by_tag else _by_bar)(old, new)
             if old.only(a.key) is a and new.only(b.key) is b]
    times = Counter(b for _, b in pairs)
    return {a: b for a, b in pairs if times[b] == 1}
