"""#8543, only for the shadow week: does the day's log of the Mac's app tell the same story as its scores?

For each score: what he tapped since the last run (the log) against what changed in the file and what it says now.
Bytes and plain values in, sentences out. score_sync.py shadow is the command. The app of before the list writes
these lines: `fingering` and `hold` for one note, `fingering-spread` ("Same fingering on N more") for a number of
notes it doesn't name, and `piece` when a score comes on screen.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from score_notes import FINGER, TIE, Sheet

SPREAD = "fingering-spread"
TAPS = ("fingering", "hold", SPREAD)
KINDS = ("piece", *TAPS)


def _words(title: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", title.lower()) if w]


def titles(files: dict[str, bytes], versions: bytes | None) -> dict[str, set[str]]:
    """Title as the app logs it -> the pieces it may mean. The same rule as pieceTitle in src/shared/pieceFiles.ts,
    and "Song (Easy)" for a song with versions."""
    named = {}
    for song in (json.loads(versions) if versions else {}).values():
        for version in song["versions"]:
            named[Path(version["file"]).stem] = f"{song['title']} ({version['label']})"
    out: dict[str, set[str]] = {}
    for piece, data in files.items():
        text = data.decode("utf-8", "replace")
        found = re.search(r"<work-title>([^<]*)</work-title>", text) or re.search(r"<movement-title>([^<]*)</movement-title>", text)
        own = found.group(1).strip() if found else ""
        for mark, plain in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"), ("&amp;", "&")):
            own = own.replace(mark, plain)
        a, b = _words(own), _words(piece)
        fuller = re.search(r"\s", piece) and 0 < len(a) < len(b) and a == b[:len(a)]
        out.setdefault(named.get(piece) or (piece if fuller or not own else own), set()).add(piece)
    return out


def taps_in(log: bytes) -> list[dict]:
    """His taps in the order he made them, each with the `title` that was on screen."""
    title, out = None, []
    for line in log.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event["kind"] == "piece":
            title = event["piece"]
        elif event["kind"] in TAPS:
            out.append(event | {"title": title})
    return out


def differences(data: bytes, changed: dict[tuple[str, str], str], taps: list[dict]) -> list[str]:
    """Where his taps and the score don't agree. `changed`: the marks that differ from the last run, as they are now."""
    sheet = Sheet(data)
    now, wrong, last = sheet.marks(), [], {}
    spread, first_spread, last_spread = 0, len(taps), -1
    for i, tap in enumerate(taps):
        if tap["kind"] == SPREAD:
            spread, first_spread, last_spread = spread + tap["applied"], min(first_spread, i), i
            continue
        kind, value = (TIE, "hold" if tap["on"] else "") if tap["kind"] == "hold" else (FINGER, tap["digit"] or "")
        try:
            last[sheet.find(tap["measure"], tap["staff"], tap["onset"], tap["midi"]), kind] = value, i
        except ValueError as err:
            wrong.append(f"he tapped {kind} {value or 'away'} in bar {tap['measure']} on {tap.get('name', tap['midi'])}: {err}")
    came = 0  # fingers without a tap of their own
    for at, (value, i) in last.items():
        if now.get(at, "") == value:
            continue
        if at[1] == FINGER and not value and i < last_spread:
            came += 1  # taken away, and put in again with "Same fingering"
        else:
            wrong.append(f"{at[0]}: he tapped {at[1]} {value or 'away'}, the score has {now.get(at) or 'none'}")
    alone = {at: value for at, value in changed.items() if at not in last}
    came += sum(1 for (_, kind), value in alone.items() if spread and kind == FINGER and value)
    wrong += [f"{key}: {kind} {value or 'taken away'}, and he didn't tap it" for (key, kind), value in sorted(alone.items())
              if not (spread and kind == FINGER and value)]
    since = sum(1 for _, i in last.values() if i > first_spread)  # those may be on notes it had just filled
    if not spread - since <= came <= spread:
        wrong.append(f"\"Same fingering\" put in {spread} fingers, {came} came")
    return wrong
