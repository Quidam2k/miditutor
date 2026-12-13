"""Read notes and written fingering out of a library MusicXML score (#6996 spike).

One row per sounding note head: piece, staff (1 = right hand, 2 = left hand), bar index,
onset in quarter notes from the start, MIDI pitch, chord flag, and the written finger
(0 when the note has none). Tied continuations and grace notes are dropped: nobody
re-fingers a held note, and graces are not what the spike is about.
Pure stdlib (ElementTree) so it runs under any python.
"""
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


@dataclass
class Note:
    piece: str
    staff: int
    bar: int        # 0-based measure index in the file
    onset: float    # quarter notes from the start of the piece
    midi: int
    chord: bool     # a second-or-later head of a chord
    finger: int     # written finger 1-5, 0 if none


def _finger(note_el) -> int:
    for f in note_el.iter("fingering"):
        m = re.search(r"[1-5]", f.text or "")  # "1-2" substitution: the first finger is the strike
        if m:
            return int(m.group())
    return 0


def read_notes(path: Path) -> list[Note]:
    root = ET.parse(path).getroot()
    part = root.find("part")
    notes: list[Note] = []
    divisions = 1.0
    bar_start = 0.0
    for bar, measure in enumerate(part.findall("measure")):
        pos = 0.0
        bar_len = 0.0
        last_onset = 0.0
        for el in measure:
            if el.tag == "attributes" and el.find("divisions") is not None:
                divisions = float(el.find("divisions").text)
            elif el.tag == "backup":
                pos -= float(el.find("duration").text) / divisions
            elif el.tag == "forward":
                pos += float(el.find("duration").text) / divisions
                bar_len = max(bar_len, pos)
            elif el.tag == "note":
                dur_el = el.find("duration")
                dur = float(dur_el.text) / divisions if dur_el is not None else 0.0
                is_chord = el.find("chord") is not None
                onset = last_onset if is_chord else pos
                if not is_chord:
                    pos += dur
                    bar_len = max(bar_len, pos)
                last_onset = onset
                pitch = el.find("pitch")
                if pitch is None or el.find("grace") is not None:
                    continue
                if any(t.get("type") == "stop" for t in el.findall("tie")) and not any(
                        t.get("type") == "start" for t in el.findall("tie")):
                    continue
                midi = 12 * (int(pitch.find("octave").text) + 1) + STEP[pitch.find("step").text]
                alter = pitch.find("alter")
                if alter is not None:
                    midi += int(float(alter.text))
                st = el.find("staff")
                notes.append(Note(path.stem, int(st.text) if st is not None else 1, bar,
                                  round(bar_start + onset, 4), midi, is_chord, _finger(el)))
        bar_start += bar_len
    return notes


def default_library() -> Path:
    """The score library, from scripts/localcfg (never hard-coded: this repo is public)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import localcfg
    return Path(localcfg.get("library", "MIDITUTOR_LIBRARY", str(Path.home() / "piano" / "library")))


def library_pieces(library: Path) -> list[Path]:
    """Unique fingered scores: skips .pre-*/.orig backups and files with no fingering."""
    out = []
    for p in sorted(library.glob("*.musicxml")):
        if ".pre-" in p.name or p.stem.endswith((".orig",)):
            continue
        if "<fingering" in p.read_text(encoding="utf-8", errors="ignore"):
            out.append(p)
    return out


if __name__ == "__main__":
    lib = Path(sys.argv[1]) if len(sys.argv) > 1 else default_library()
    for p in library_pieces(lib):
        ns = read_notes(p)
        for staff in (1, 2):
            s = [n for n in ns if n.staff == staff]
            f = sum(1 for n in s if n.finger)
            print(f"{p.stem:45s} staff {staff}: {f:4d}/{len(s):4d} fingered")
