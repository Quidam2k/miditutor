"""Convert homr slurs between consecutive notes of the same pitch to ties (#8334).

Run on MusicXML files or directories. Use --write to save changes and --json
to save the per-file reports. By default the scores are only read.
"""

import argparse
from collections import Counter, defaultdict, deque
import json
import os
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from annotate_scan import Score, _place_tie, _children, _child, _name, _pitch_label, _text


def _pairs(rows):
    """Pair numbered slur starts and stops in document order."""
    pending = defaultdict(deque)
    for index, (_, row) in enumerate(rows):
        for notations in _children(row["element"], "notations"):
            for slur in _children(notations, "slur"):
                number = slur.get("number", "1")
                event = (index, notations, slur)
                if slur.get("type") == "start":
                    pending[number].append(event)
                elif slur.get("type") == "stop" and pending[number]:
                    start = pending[number].popleft()
                    if start[0] != index:
                        yield start, event


def _lane(row):
    return row["staff"], _text(row["element"], "voice", "1")


def _candidate(rows, i, j):
    """Require matching pitches at consecutive onsets in one staff and voice."""
    first, start = rows[i]
    last, stop = rows[j]
    if start["pitch"] is None or start["pitch"] != stop["pitch"]:
        return False
    lane = _lane(start)
    if start["staff"] is None or lane != _lane(stop):
        return False
    if start["onset"] is None or stop["onset"] is None:
        return False
    if first == last and stop["onset"] <= start["onset"]:
        return False

    # The next onset can start with a different member of the stop chord.
    for k in range(i + 1, j + 1):
        bar, row = rows[k]
        if _lane(row) != lane:
            continue
        if bar == first and row["onset"] == start["onset"]:
            continue
        return bar == last and row["onset"] == stop["onset"]
    return False


def _place(score, first, start, last, stop):
    measure = score.measures[first]
    target = score.measures[last]

    def matches(row):
        return row["staff"] == start["staff"] and row["pitch"] == start["pitch"]

    notes = [row for row in measure["notes"] if matches(row)]
    item = {
        "measure": measure["number"],
        "to_measure": target["number"],
        "staff": start["staff"],
        "pitch": _pitch_label(start["element"]),
        "nth": notes.index(start) + 1,
    }

    # _place_tie searches across voices. Check that its first matching
    # note in the target measure is actually the slur endpoint.
    partners = (r for r in target["notes"] if matches(r) and r["onset"] is not None
                and (first != last or r["onset"] > start["onset"]))
    if min(partners, key=lambda r: r["onset"]) is not stop:
        return item, "wrong-partner"
    return item, _place_tie(score, item)


def convert(path):
    """Return the edited Score and a JSON-ready report without writing files."""
    score = Score(path)
    rows = [(index, row) for index, measure in enumerate(score.measures)
            for row in measure["notes"]]
    pairs = candidates = 0
    refused = Counter()
    conversions = []

    for start, stop in _pairs(rows):
        pairs += 1
        i, j = start[0], stop[0]
        if not _candidate(rows, i, j):
            continue
        candidates += 1
        item, reason = _place(score, *rows[i], *rows[j])
        if reason not in (None, "already-tied"):
            refused[reason] += 1
            continue

        for index, notations, slur in (start, stop):
            notations.remove(slur)
            if len(notations) == 0:
                rows[index][1]["element"].remove(notations)
        conversions.append(item)

    return score, {
        "pairs": pairs,
        "candidates": candidates,
        "converted": len(conversions),
        "refused": dict(refused),
        "conversions": conversions,
    }


def _files(paths):
    for path in paths:
        if not path.is_dir():
            yield path
            continue
        for file in sorted(path.glob("*.musicxml")):
            if file.is_file() and ".pre-" not in file.name and not file.stem.endswith(".orig"):
                yield file


def _write(score, suffix):
    path = score.path
    backup = path.with_name(path.stem + suffix + ".musicxml")
    if not backup.exists():
        backup.write_bytes(score.original)

    # Writing directly to the source would also create a .pre-annotate backup.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        output = Path(tmp.name)
    try:
        score.write(output)
        output.replace(path)
    finally:
        output.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, metavar="FILE_OR_DIR")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--backup-suffix", default=".pre-8334")
    parser.add_argument("--json", type=Path, metavar="REPORT")
    args = parser.parse_args(argv)

    reports = {}
    for path in dict.fromkeys(_files(args.paths)):
        score, report = convert(path)
        if args.write and report["converted"]:
            _write(score, args.backup_suffix)
        reports[str(path)] = report
        print(f"{path.name} pairs={report['pairs']} candidates={report['candidates']} "
              f"converted={report['converted']} refused={json.dumps(report['refused'], sort_keys=True)}")

    if args.json:
        args.json.write_text(json.dumps(reports, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
