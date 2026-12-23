"""#8543: the proof that moving to the one list changes no mark and no note. Works on copies, only reads them.

    score_proof.py FOLDER [OTHER ...]

FOLDER is a copy of the Mac's scores. OTHER are more folders whose .pre-* copies are tried as corrected versions.
Prints one table, and each failure. Exit 0 = nothing failed.
"""
from __future__ import annotations

import copy
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from score_master import Master, Refused, scores_in  # noqa: E402
from score_notes import BAR_TAG, NOTE_TAG, Sheet, match, notes_hash, tagged, with_marks  # noqa: E402


def no_numbers(element) -> None:
    for e in element.iter():
        e.attrib.pop(NOTE_TAG, None)
        e.attrib.pop(BAR_TAG, None)


def one_piece(piece: str, file: Path, older: list[Path]) -> tuple[Counter, list[str]]:
    count, wrong = Counter(pieces=1), []

    def check(ok: bool, what: str):
        if not ok:
            wrong.append(f"{piece}: {what}")

    data = file.read_bytes()
    sheet, notes = Sheet(data), notes_hash(data)
    marks = sheet.marks()
    count["notes before"], count["marks before"] = len(sheet.notes), len(marks)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        master = Master(Path(tmp) / "list.db")
        master.start(piece, data, "proof")

        # a. The same bytes; and with every mark taken out, the list alone brings each one back.
        built = master.build(piece)
        check(built == data, "the built file is not the same bytes")
        bare = with_marks(data, {})
        check(not Sheet(bare).marks() and notes_hash(bare) == notes, "taking the marks out changed a note")
        again = with_marks(bare, master.settle(piece).marks)
        after = Sheet(again)
        count["notes after"], count["marks after"] = len(after.notes), len(after.marks())
        check(after.marks() == marks and notes_hash(again) == notes, "the list alone gave other marks or notes")
        check([(n.key, n.length) for n in after.notes] == [(n.key, n.length) for n in sheet.notes], "a note moved")

        # A working copy handed straight back changes nothing.
        not_taken = master.put(piece, master.get(piece), "proof")
        check(not not_taken and master.build(piece) == data, "get and put changed the score")

        # c. Real older copies, as if each were a correction: every mark lands on its note, or it is refused.
        for path in older:
            other = path.read_bytes()
            if notes_hash(other) == notes:
                count["older copies: same notes"] += 1
                continue
            try:
                master.put(piece, other, "proof", dry_run=True)
                count["older copies: taken"] += 1
            except Refused:
                count["older copies: refused"] += 1
            except ValueError as err:
                count["older copies: unreadable"] += 1
                check(False, f"{path.name}: {err}")
            before, now = sheet, Sheet(other)
            for a, b in match(before, now).items():
                x, y = before.only(a), now.only(b)
                count["older copies: notes matched"] += 1
                # The same bar and hand always; the pitch or the beat may have been corrected, not both.
                check(x.bar == y.bar and x.staff == y.staff and (x.midi == y.midi or x.onset == y.onset),
                      f"{path.name}: {a} matched {b}")
                if a != b and x.finger and y.finger:  # that copy's own finger there is a second opinion
                    count["older copies: moved finger, that copy agrees" if x.finger == y.finger else "older copies: moved finger, that copy differs"] += 1
        master.db.close()

    # Every bar doubled in turn: the marks after it belong one bar later.
    for i in range(len(sheet.bars)):
        work = Sheet(tagged(data, notes))
        bar = work.bars[i]
        parent = next(p for p in work.root if bar in list(p))
        extra = copy.deepcopy(bar)
        no_numbers(extra)
        parent.insert(list(parent).index(bar), extra)
        for by_tag in (True, False):
            if not by_tag:
                if i % 5:  # with no numbers it can only refuse: a sample is enough
                    continue
                no_numbers(work.root)
            new = Sheet(work.data())
            pairs = match(sheet, new)
            for key, _kind in marks:
                count["marks in doubled bars"] += 1
                if key not in pairs:
                    count["marks in doubled bars: refused"] += 1
                    check(not by_tag, f"bar {i + 1} doubled: {key} lost its note")
                    continue
                was = sheet.only(key)
                to = new.only(pairs[key])
                check((to.bar, to.staff, to.onset, to.midi) == (was.bar + (was.bar > i), was.staff, was.onset, was.midi),
                      f"bar {i + 1} doubled: {key} went to {to.key}")
    return count, wrong


def main(argv=None) -> int:
    folders = [Path(a) for a in (sys.argv[1:] if argv is None else argv)]
    if not folders:
        sys.exit(__doc__)
    began, scores = time.time(), scores_in(folders[0])
    older = {piece: sorted(p for f in folders for p in f.glob("*.pre-*.musicxml") if p.name.startswith(f"{piece}.pre-")) for piece in scores}
    total, wrong = Counter(), []
    with ProcessPoolExecutor(max_workers=6) as pool:
        for count, bad in pool.map(one_piece, scores, scores.values(), older.values()):
            total += count
            wrong += bad
    width = max(map(len, total))
    for name, value in total.items():
        print(f"{name:<{width}}  {value}")
    print(f"{'FAILURES':<{width}}  {len(wrong)}")
    print("\n".join(wrong[:40]))
    print(f"{time.time() - began:.0f} s")
    return 1 if wrong or not total["pieces"] else 0


if __name__ == "__main__":
    sys.exit(main())
