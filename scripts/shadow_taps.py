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

from annotate_scan import _child, _children
from score_notes import FINGER, TIE, Sheet

SPREAD = "fingering-spread"
TAPS = ("fingering", "hold", SPREAD)
KINDS = ("piece", *TAPS)
# The tunes that come with the app (PIECES in ScoreView.tsx): no file, so nothing of theirs to compare.
BUILT_IN = ("Minuet in G (simplified) \u2014 Petzold", "A minor scale (natural, hands together)", "Sample: C scale + Ode to Joy",
            "Expression test (p, f, cresc., rit.)")
FRESH = re.compile(r"Fresh tune \d+ \(.+\)")  # freshTune() there: made up on the spot, never saved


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


def _hidden(versions: dict, trust: dict, mixes: dict) -> set[str]:
    """The files trust.json takes out of the app: the same rule as applyTrust in src/shared/versions.ts (#9794)."""
    kept = {mix.get("harder") for mix in mixes.values()}
    out = set()
    for song in versions.values():
        for version in song["versions"]:
            entry = trust.get(version["file"])
            if (version["label"] not in ("Easy", "My mix") and version["file"] not in kept and isinstance(entry, dict)
                    and entry.get("status") in ("checked", "issues", "unverified") and entry.get("hide") is True):
                out.add(Path(version["file"]).stem)
    return out


def titles(files: dict[str, bytes], versions: bytes | None, trust: bytes | None = None, mixes: bytes | None = None) -> dict[str, set[str]]:
    """Title as the app logs it -> the pieces it may mean. A version of a song is "Song (Easy)", but goes by its own title
    when the app shows no other version of it (a hidden one, #9794): so by that too, unless it is another score's. A hidden
    one goes by none. A pushed score is logged by its label, which may be its file's name: the last thing tried."""
    songs, marked, saved = (json.loads(data) if data else {} for data in (versions, trust, mixes))
    shown = {piece: files[piece] for piece in files.keys() - _hidden(songs, marked, saved)}
    named: dict[str, str] = {}
    for song in songs.values():
        for version in song["versions"]:
            named.setdefault(Path(version["file"]).stem, f"{song['title']} ({version['label']})")
    out: dict[str, set[str]] = {}
    for piece, data in shown.items():
        out.setdefault(named.get(piece) or _own_title(piece, data), set()).add(piece)
    alone: dict[str, set[str]] = {}
    for piece in named.keys() & shown.keys():
        alone.setdefault(_own_title(piece, shown[piece]), set()).add(piece)
    return {piece: {piece} for piece in shown} | alone | out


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
    fingers = {n.midi: marks[n.key, FINGER] for n in picked if re.fullmatch("[1-5]", marks.get((n.key, FINGER), ""))}
    chord = sorted(n.midi for n in picked)
    return {(n.key, FINGER): fingers[n.midi] for spot in spots.values() if spot is not picked and sorted(n.midi for n in spot) == chord
            for n in spot if n.midi in fingers and not marks.get((n.key, FINGER))
            and not ((n.key, FINGER) not in marks and _empty_finger(n))}


def _empty_finger(note) -> bool:
    """A <fingering/> with nothing in it: the app counts that note as fingered."""
    return not note.finger and any(_child(technical, "fingering") is not None
                                   for notations in _children(note.element, "notations") for technical in _children(notations, "technical"))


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
            if before is None:  # new since the last run: what was there to spread then can't be told, and that is said
                if tap["applied"]:
                    wrong.append(f"{key}: \"Same fingering\" on a score new since the last run: what it put in is not judged")
                    marks |= {at: now[at] for at, value in marks.items() if not value and at[1] == FINGER and at in now}  # it may have refilled these
                continue
            put = _same_fingering(sheet, marks, key)
            if len(put) != tap["applied"]:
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
