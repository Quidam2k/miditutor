"""Record his answer about one finger or tie mark that still waits on the piano Mac (#8535, Todd msg 81823).

His edits on the Mac wait in its outbox until Review reads them. When he has said since what one mark should be,
this writes that answer into the piece's review log as an edit made on this box, now. Review then takes the older
waiting edit in, sees that a later one stands, and counts it as done. Nothing is deleted, and no other mark is
touched; if he sets the mark again on the Mac later, that is newer and wins. Run it with Review closed, before it
next opens.

    .venv/Scripts/python.exe -I scripts/answer_waiting_edit.py SLUG MEASURE STAFF ONSET MIDI 1-5|none|hold|unhold --why TEXT [--go]
Without --go it only says what it would do. The log is copied beside itself first. Exit 0 = done (or already there), 1 = refused.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import localcfg  # noqa: E402
from install_review_desk import is_open  # noqa: E402
from set_fingering import _MARKS  # noqa: E402

TIES = ("hold", "unhold")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("measure", type=int)
    ap.add_argument("staff", type=int)
    ap.add_argument("onset", type=float)
    ap.add_argument("midi", type=int)
    ap.add_argument("mark", choices=[*_MARKS, "none"])
    ap.add_argument("--why", required=True, help="where he said so; kept in the log")
    ap.add_argument("--library", type=Path, default=None)
    ap.add_argument("--grace", action="store_true", help="#9102: the grace note at that place, not its main note")
    ap.add_argument("--go", action="store_true")
    args = ap.parse_args(argv)

    library = args.library or Path(localcfg.get("library", "MIDITUTOR_LIBRARY"))
    log = library / "review" / f"{args.slug}.events.jsonl"
    raw = log.read_bytes()
    if raw and not raw.endswith(b"\n"):
        sys.exit(f"{log.name} ends in the middle of a line: look at it first")
    events = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    onset = int(args.onset) if args.onset.is_integer() else args.onset
    at = {"measure": args.measure, "staff": args.staff, "onset": onset, "midi": args.midi}
    if args.grace:
        at["grace"] = True
    digit = None if args.mark == "none" else args.mark
    same = [e for e in events if e.get("kind") == "fingering" and all(e.get(k) == v for k, v in at.items())
            and bool(e.get("grace")) == args.grace
            and (e.get("digit") in TIES) == (digit in TIES)]
    print(f"{args.slug}, {at}: {len(same)} edit(s) of this mark in the log")
    for e in same:
        print(f"  {e['origin']} {e['digit']} ({e['ts']})")
    if same and same[-1]["origin"] == "solace" and same[-1]["digit"] == digit:
        print("Already answered.")
        return 0

    event = {"kind": "fingering", **at, "digit": digit, "id": str(uuid.uuid4()), "origin": "solace",
             "ts": int(time.time() * 1000), "why": args.why}
    print(("Adding: " if args.go else "Would add: ") + json.dumps(event))
    if not args.go:
        return 0
    if is_open():
        sys.exit("MidiTutor Review is open - close it first.")
    kept = log.with_name(f"{log.name}.pre-answer-{time.strftime('%Y%m%d-%H%M%S')}")
    while kept.exists():  # two answers in one second: the first one's copy is the log as it was
        kept = kept.with_name(kept.name + "b")
    shutil.copy2(log, kept)
    with log.open("ab") as f:
        f.write(json.dumps(event).encode() + b"\n")
    print(f"Done. The log as it was: {kept}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
