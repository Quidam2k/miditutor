"""#8543, only for the shadow week: does the day's log of the Mac's app tell the same story as its scores?

For each score: its marks at the last run, with his taps since then (the log) done over again, must be the marks it has
now. Bytes and plain values in, sentences out. score_sync.py shadow is the command. The app of before the list writes
these lines: `fingering` and `hold` for one note, `fingering-spread` ("Same fingering on N more") with the note it was
taken from, and `piece` when a score comes on screen.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from annotate_scan import _child
from score_notes import FINGER, TIE, Sheet

SPREAD = "fingering-spread"
TAPS = ("fingering", "hold", SPREAD)
KINDS = ("piece", *TAPS)


def _words(title: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", title.lower()) if w]


def _own_title(piece: str, data: bytes) -> str:
    """The same rule as pieceTitle in src/shared/pieceFiles.ts."""
    text = data.decode("utf-8", "replace")
    found = re.search(r"<work-title>([^<]*)</work-title>", text) or re.search(r"<movement-title>([^<]*)</movement-title>", text)
    own = found.group(1).strip() if found else ""
    for mark, plain in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"), ("&amp;", "&")):
        own = own.replace(mark, plain)
    a, b = _words(own), _words(piece)
    fuller = re.search(r"\s", piece) and 0 < len(a) < len(b) and a == b[:len(a)]
    return piece if fuller or not own else own


def titles(files: dict[str, bytes], versions: bytes | None) -> dict[str, set[str]]:
    """Title as the app logs it -> the pieces it may mean. A version of a song is "Song (Easy)", but goes by its own title
    when the app shows no other version of it (a hidden one, #9794): so by that too, unless it is another score's."""
    named: dict[str, str] = {}
    for song in (json.loads(versions) if versions else {}).values():
        for version in song["versions"]:
            named.setdefault(Path(version["file"]).stem, f"{song['title']} ({version['label']})")
    out: dict[str, set[str]] = {}
    for piece, data in files.items():
        out.setdefault(named.get(piece) or _own_title(piece, data), set()).add(piece)
    alone: dict[str, set[str]] = {}
    for piece in named.keys() & files.keys():
        alone.setdefault(_own_title(piece, files[piece]), set()).add(piece)
    return alone | out


def taps_in(log: bytes, since: int | None) -> tuple[list[dict], int]:
    """His taps in the order he made them, each with the `title` that was on screen; and how many lines can't be read
    that may be from after `since` (None: the first run, which needs none of them)."""
    title, taps, torn = None, [], 0
    for line in log.splitlines():
        try:
            event = json.loads(line)
            at = event["timestamp"]
            if event["kind"] == "piece":
                title = event["piece"]
            elif event["kind"] == SPREAD:
                taps.append({**{k: event[k] for k in ("kind", "timestamp", "measure", "staff", "onset", "midi", "applied")}, "title": title})
            elif event["kind"] in TAPS:
                value = ("hold" if event["on"] else "") if event["kind"] == "hold" else event["digit"] or ""
                taps.append({**{k: event[k] for k in ("kind", "timestamp", "measure", "staff", "onset", "midi")}, "value": value,
                             "name": event.get("name", event["midi"]), "title": title})
        except (ValueError, KeyError, TypeError):
            torn += 1
            continue
        if since is None or at <= since:
            torn = 0  # whatever couldn't be read before this line is older still
    return taps, 0 if since is None else torn


def _same_fingering(sheet: Sheet, marks: dict, key: str) -> dict[tuple[str, str], str]:
    """What "Same fingering" at that note puts in: the same rule as prepareSpread in src/shared/fingering.ts."""
    spots: dict[tuple, list] = {}
    source = sheet.only(key)
    for note in sheet.notes:
        if note.staff == source.staff and _child(note.element, "grace") is None and not note.tied_in_print:
            spots.setdefault((note.bar, note.onset), []).append(note)
    picked = spots.get((source.bar, source.onset), [])
    fingers = {n.midi: marks[n.key, FINGER] for n in picked if marks.get((n.key, FINGER))}
    chord = sorted(n.midi for n in picked)
    return {(n.key, FINGER): fingers[n.midi] for spot in spots.values() if spot is not picked and sorted(n.midi for n in spot) == chord
            for n in spot if n.midi in fingers and not marks.get((n.key, FINGER))}


def differences(data: bytes, before: dict[tuple[str, str], str] | None, taps: list[dict]) -> list[str]:
    """Where his taps and the score don't agree. `before`: its marks at the last run. None: the score is new since then,
    so only a tap that isn't in it can be told, not a mark that he never tapped."""
    sheet = Sheet(data)
    now, wrong, his = sheet.marks(), [], set()
    marks = dict(now if before is None else before)
    for tap in taps:
        try:
            key = sheet.find(tap["measure"], tap["staff"], tap["onset"], tap["midi"])
        except ValueError as err:
            what = '"Same fingering"' if tap["kind"] == SPREAD else f"{TIE if tap['kind'] == 'hold' else FINGER} {tap['value'] or 'away'}"
            wrong.append(f"he tapped {what} in bar {tap['measure']} on {tap.get('name', tap['midi'])}: {err}")
            continue
        if tap["kind"] == SPREAD:
            put = _same_fingering(sheet, marks, key)
            if before is not None and len(put) != tap["applied"]:
                wrong.append(f"{key}: \"Same fingering\" put in {tap['applied']} fingers, by our count {len(put)}")
        else:
            put = {(key, TIE if tap["kind"] == "hold" else FINGER): tap["value"]}
        marks |= put
        his |= put.keys()
    for at in sorted(now.keys() | {at for at, value in marks.items() if value}):
        has, should = now.get(at, ""), marks.get(at, "")
        if has != should:
            wrong.append(f"{at[0]}: he tapped {at[1]} {should or 'away'}, the score has {has or 'none'}" if at in his
                         else f"{at[0]}: {at[1]} {has or 'taken away'}, and he didn't tap it")
    return wrong
