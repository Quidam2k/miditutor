"""Copy every score on the piano Mac to a folder here, and say what changed between two such copies (#8535).

    .venv/Scripts/python.exe -I scripts/mac_scores.py fetch FOLDER
    .venv/Scripts/python.exe -I scripts/mac_scores.py compare BEFORE AFTER
fetch only reads on the Mac (tar over ssh): the scores, and review/*.jsonl with his waiting edits. FOLDER must be new.
compare goes note by note: pitch, length, staff, voice, fingers and "tie to previous" marks. File formatting is not
a change. Exit 0 = nothing changed for him, 3 = something did, listed.
"""
from __future__ import annotations

import argparse
import io
import subprocess
import sys
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import localcfg  # noqa: E402

REMOTE_DIR = "MidiTutor Pieces"


def fetch(folder: Path, host: str) -> int:
    folder.mkdir(parents=True)
    data = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host,
         f'cd "$HOME/{REMOTE_DIR}" && COPYFILE_DISABLE=1 tar cf - *.musicxml review/*.jsonl'],
        capture_output=True, check=True, stdin=subprocess.DEVNULL).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(folder, filter="data")
    print(f"{len(list(folder.glob('*.musicxml')))} scores copied to {folder}")
    return 0


def notes(path: Path) -> list[tuple[str, tuple]]:
    """Each note as (where, what)."""
    out = []
    for part in ET.parse(path).getroot().iter("part"):
        for bar, measure in enumerate(part.findall("measure"), 1):
            for index, note in enumerate(measure.findall("note"), 1):
                pitch = "".join(note.findtext(f"pitch/{k}") or "" for k in ("step", "alter", "octave")) or "rest"
                fingers = " ".join((f.text or "").strip() for f in note.findall("notations/technical/fingering"))
                tied = any((o.text or "").strip() == "hold" for o in note.findall("play/other-play"))
                out.append((f"bar {bar}, note {index}", (pitch, note.findtext("duration"), note.findtext("staff"), note.findtext("voice"),
                                                         f"finger {fingers or '-'}", "tied to previous" if tied else "not tied")))
    return out


def compare(before: Path, after: Path) -> int:
    old, new = ({p.name: p for p in folder.glob("*.musicxml")} for folder in (before, after))
    if not old:
        sys.exit(f"no scores in {before}")
    changed, rewritten = [], []
    for name in sorted(old.keys() | new.keys()):
        if name not in old or name not in new:
            changed.append(f"{name}: {'new' if name in new else 'GONE'}")
            continue
        if old[name].read_bytes() == new[name].read_bytes():
            continue
        rewritten.append(name)
        a, b = notes(old[name]), notes(new[name])
        if len(a) != len(b):
            changed.append(f"{name}: {len(a)} notes, now {len(b)}")
            continue
        changed += [f"{name}, {where}: {was} -> {now}" for (where, was), (_, now) in zip(a, b) if was != now]
    print(f"{len(old)} scores compared. File rewritten: {', '.join(rewritten) or 'none'}")
    print("\n".join(changed) if changed else "No note, finger or tie changed.")
    return 3 if changed else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    sub.add_parser("fetch").add_argument("folder", type=Path)
    both = sub.add_parser("compare")
    both.add_argument("before", type=Path)
    both.add_argument("after", type=Path)
    args = ap.parse_args(argv)
    if args.what == "compare":
        return compare(args.before, args.after)
    return fetch(args.folder, localcfg.get("pinocchio_host", "PINOCCHIO_HOST"))


if __name__ == "__main__":
    sys.exit(main())
