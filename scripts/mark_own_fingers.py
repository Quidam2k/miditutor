"""#9068 backfill: mark the fingers he set before the app recorded it, so they show in his colours.

    mark_own_fingers.py SCORE BASELINE TAPS [TAPS ...] --piece TITLE [--write]

BASELINE is a copy of the score from before any of his taps reached it; TAPS are .jsonl files of his
finger events (the app's day logs, or a review/<slug>.events.jsonl). A note is marked only when both
prove it: its finger differs from the baseline's AND he tapped it. A note that differs with no tap, or
has no twin in the baseline, stays unmarked (black) and is counted. Without --write it only reports.
--write keeps the old file beside it as <name>.pre-9068 (never replacing an earlier one).
In a day log the piece is the last "piece" line before the tap; a review log is one piece already.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from annotate_scan import Score, _child, _children, _name  # noqa: E402
from set_fingering import _add_play_mark, _finger_text, _midi, _number, _was_marks  # noqa: E402


def key(measure, staff, onset, midi):
    return (int(measure), int(staff), round(float(onset), 4), int(midi))


def notes_of(score):
    """{(bar, staff, onset in quarters, midi): [<note>, ...]} of the first part."""
    out, divisions = {}, Fraction(1)
    for bar, measure in enumerate(_children(_child(score.root, "part"), "measure"), 1):
        cursor = previous = Fraction(0)
        for element in measure:
            tag = _name(element)
            if tag == "attributes":
                divisions = _number(element, "divisions", divisions)
            elif tag in ("backup", "forward"):
                duration = _number(element, "duration", Fraction(0))
                cursor += -duration if tag == "backup" else duration
            elif tag == "note":
                chord = _child(element, "chord") is not None
                start = previous if chord else cursor
                previous = start
                if not chord:
                    cursor += _number(element, "duration", Fraction(0))
                if _midi(element) is not None:
                    at = key(bar, _number(element, "staff", Fraction(1)), start / divisions, _midi(element))
                    out.setdefault(at, []).append(element)
    return out


def taps(files, piece):
    out, current = set(), None
    for path in files:
        review = Path(path).name.endswith(".events.jsonl")
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("kind") == "piece":
                current = event.get("piece")
            elif event.get("kind") == "fingering" and (review or current == piece):
                if event.get("digit") not in ("hold", "unhold"):
                    out.add(key(event["measure"], event["staff"], event["onset"], event["midi"]))
    return out


def mark(score, baseline, tapped):
    """Add the "was" marks to `score`; returns (added, replaced, unproven keys)."""
    before = notes_of(baseline)
    added = replaced = 0
    unproven = []
    for at, notes in notes_of(score).items():
        for index, note in enumerate(notes):
            now = _finger_text(note) or "-"
            if _was_marks(note):
                continue
            old = before.get(at, [])
            if len(old) != len(notes):
                if now != "-":
                    unproven.append(at)
                continue
            was = _finger_text(old[index]) or "-"
            if now == was:
                continue
            if at not in tapped:
                if now != "-":
                    unproven.append(at)
                continue
            _add_play_mark(note, f"was {was}")
            if now != "-":
                added += was == "-"
                replaced += was != "-"
    return added, replaced, unproven


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("score")
    parser.add_argument("baseline")
    parser.add_argument("taps", nargs="+")
    parser.add_argument("--piece", required=True)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    score = Score(args.score)
    tapped = taps(args.taps, args.piece)
    added, replaced, unproven = mark(score, Score(args.baseline), tapped)
    fingered = sum(1 for notes in notes_of(score).values() for n in notes if _finger_text(n))
    print(f"{Path(args.score).name}: fingered {fingered}, tapped notes {len(tapped)}; "
          f"added {added}, replaced {replaced}, score's {fingered - added - replaced - len(unproven)}, "
          f"unproven {len(unproven)}" + (f" bars {sorted({u[0] for u in unproven})}" if unproven else ""))
    if args.write and (added or replaced):
        backup = Path(args.score + ".pre-9068")
        if not backup.exists():
            shutil.copy2(args.score, backup)
        score.write(args.score)
        print(f"written; old copy at {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
