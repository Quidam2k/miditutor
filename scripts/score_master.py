"""#8543: the one list of every finger and tie he has set, from which each score file is built.

    score_master.py [--db FILE] import FOLDER          start the list from a folder of scores (the Mac's)
    score_master.py [--db FILE] status [PIECE]
    score_master.py [--db FILE] get PIECE WORK.musicxml       a working copy for one of our tools
    score_master.py [--db FILE] put PIECE WORK.musicxml --by TOOL [--place OLD=NEW ...] [--dry-run]
    score_master.py [--db FILE] build FOLDER           every score, as the list says it should be
    score_master.py [--db FILE] restored [--other ID]  ALWAYS after a backup of the list was put back; ID: another
                                                       list whose scores are still about, as score_sync.py names it
    score_master.py [--db FILE] seen-to PIECE          the new versions of it that waited for us are dealt with
    score_master.py [--db FILE] place PIECE EDIT NOTE  a mark of his whose note we couldn't tell belongs on this one
                                                       (EDIT as `status` names it, NOTE an address in the score now)

Two things only ever grow: the edits (a finger or tie set or taken away) and the versions of the notes. Nothing
reads his marks out of a corrected score: they are laid on again from the list. `put` refuses a corrected score
when any mark can't be placed for certain; --place says where, by address ("bar/staff/beat/pitch", score_notes.py).

An edit is always in one of three places: in the score, waiting for its note, or replaced by a newer one.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import localcfg  # noqa: E402
from score_notes import BAR_TAG, BASE_TAG, FINGER, TIE, Sheet, match, notes_hash, tagged, untagged, with_marks  # noqa: E402

MOST = 2 ** 62  # what the database can hold, with room to add
VALUES = {FINGER: {"", "1", "2", "3", "4", "5"}, TIE: {"", "hold"}}
# Whose word counts: what he set himself, then what was in the file before the list, then what a tool added.
HIS, BEFORE, TOOL = "his", "before", "tool"

SCHEMA = """
-- since 0: another list, of which we know that it isn't this one.
CREATE TABLE IF NOT EXISTS masters (id TEXT PRIMARY KEY, since INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS versions (piece TEXT, notes TEXT, data BLOB NOT NULL, source TEXT NOT NULL, at INTEGER NOT NULL,
    PRIMARY KEY (piece, notes));
CREATE TABLE IF NOT EXISTS heads (piece TEXT PRIMARY KEY, notes TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS maps (piece TEXT, old TEXT, new TEXT, pairs TEXT NOT NULL, source TEXT NOT NULL, at INTEGER NOT NULL,
    PRIMARY KEY (piece, old, new));
CREATE TABLE IF NOT EXISTS edits (n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, piece TEXT NOT NULL,
    source TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL, notes TEXT NOT NULL, key TEXT, spot TEXT NOT NULL,
    device TEXT NOT NULL, counter INTEGER NOT NULL, made INTEGER NOT NULL, received INTEGER NOT NULL,
    numbered_by TEXT NOT NULL, master TEXT NOT NULL, seen INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS edits_of_piece ON edits (piece);
CREATE TABLE IF NOT EXISTS files (piece TEXT, device TEXT, notes TEXT NOT NULL, marks TEXT NOT NULL, PRIMARY KEY (piece, device));
CREATE TABLE IF NOT EXISTS refused (at INTEGER NOT NULL, id TEXT, raw TEXT NOT NULL, why TEXT NOT NULL);
-- For score_sync.py. Every score we put (or took over: built 0) somewhere: anything else there isn't ours to replace.
CREATE TABLE IF NOT EXISTS placed (box TEXT, piece TEXT, score TEXT, built INTEGER NOT NULL, PRIMARY KEY (box, piece, score));
-- Every incoming version taken: one that couldn't be removed there is not taken again, over a repair of ours.
CREATE TABLE IF NOT EXISTS arrived (file TEXT PRIMARY KEY);
-- Those of them that couldn't be taken, until we have looked (seen-to).
CREATE TABLE IF NOT EXISTS held (file TEXT PRIMARY KEY, piece TEXT NOT NULL, why TEXT NOT NULL, at INTEGER NOT NULL);
-- Where an edit belongs whose note we couldn't tell: we looked (place). The edit itself stays as he made it.
CREATE TABLE IF NOT EXISTS found (edit TEXT PRIMARY KEY, piece TEXT NOT NULL, notes TEXT NOT NULL, key TEXT NOT NULL, at INTEGER NOT NULL);
"""


class Refused(ValueError):
    """A corrected score that can't be taken; nothing was changed."""


@dataclass
class Settled:
    """What the list says about one piece."""
    marks: dict = field(default_factory=dict)      # (address, kind) -> value, what the score shows
    standing: dict = field(default_factory=dict)   # (address, kind) -> the edit that stands, a removal too
    waiting: dict = field(default_factory=dict)    # edit id -> why, in plain words
    replaced: dict = field(default_factory=dict)   # edit id -> the edit that stands instead
    unseen: list = field(default_factory=list)     # (lost, stands): his own, and he can't have known
    number: int = 0


def now_ms() -> int:
    return int(time.time() * 1000)


def _spot(key: str) -> list:
    bar, staff, onset, midi = key.split("/")[0], key.split("/")[1], "/".join(key.split("/")[2:-1]), key.rsplit("/", 1)[1]
    return [int(bar), int(staff), float(Fraction(onset)), float(Fraction(midi))]


class Master:
    def __init__(self, path: Path | str, new: bool = False):
        """`new`: start one. Else ValueError unless one is there: an empty file passes for an empty database."""
        if not new and not Path(path).is_file():
            raise ValueError(f"no list at {path}")
        self.db = sqlite3.connect(path, isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        try:
            if not new:
                there = self.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'masters'").fetchone()
                if not there or not self.db.execute("SELECT 1 FROM masters").fetchone():
                    raise ValueError(f"there is nothing of a list in {path}. Nothing was done: put the backup back (score_backup.py restore DEST {path})")
            self.db.execute("PRAGMA synchronous=FULL")  # "stored" is only said once it is on the disk
            self.db.executescript(SCHEMA)
        except (ValueError, sqlite3.DatabaseError) as err:
            self.db.close()
            if isinstance(err, (ValueError, sqlite3.OperationalError)):  # the latter: in use, or no disk
                raise
            raise ValueError(f"{path} can't be read as a list ({err}). Nothing was done") from err
        if new:
            self.renew()
        self._sheets: dict[tuple[str, str], Sheet] = {}

    @contextmanager
    def writing(self):
        """All of it or nothing. Inside another one: a part of that."""
        if self.db.in_transaction:
            self.db.execute("SAVEPOINT part")
            try:
                yield
            except BaseException:
                self.db.execute("ROLLBACK TO part")
                raise
            finally:
                self.db.execute("RELEASE part")
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:  # a COMMIT that found the list in use as well: nothing may stay half open
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    @contextmanager
    def reading(self):
        """Everything read inside is the list at one moment, whatever else writes to it."""
        self.db.execute("BEGIN")
        try:
            yield
        finally:
            self.db.execute("COMMIT")

    # --- who we are ---

    def renew(self, others: list[str] | tuple = ()) -> str:
        """A new master id: after a restore, the numbers given out since the backup mean nothing any more. `others`:
        lists whose scores may still be about, and that we have looked at."""
        for other in others:
            self.db.execute("INSERT OR IGNORE INTO masters VALUES (?, 0)", (other,))
        new = uuid.uuid4().hex
        self.db.execute("INSERT INTO masters VALUES (?, ?)", (new, now_ms()))
        return new

    @property
    def ids(self) -> list[str]:
        return [r["id"] for r in self.db.execute("SELECT id FROM masters WHERE since > 0 ORDER BY rowid")]

    @property
    def others(self) -> list[str]:
        return [r["id"] for r in self.db.execute("SELECT id FROM masters WHERE since = 0")]

    def pieces(self) -> list[str]:
        return [r["piece"] for r in self.db.execute("SELECT piece FROM heads ORDER BY piece")]

    def head(self, piece: str) -> str:
        row = self.db.execute("SELECT notes FROM heads WHERE piece = ?", (piece,)).fetchone()
        if row is None:
            raise KeyError(f"no piece called {piece}")
        return row["notes"]

    def data(self, piece: str, notes: str) -> bytes | None:
        row = self.db.execute("SELECT data FROM versions WHERE piece = ? AND notes = ?", (piece, notes)).fetchone()
        return row and row["data"]

    def sheet(self, piece: str, notes: str) -> Sheet | None:
        if (piece, notes) not in self._sheets:
            data = self.data(piece, notes)
            if data is None:
                return None
            self._sheets[piece, notes] = Sheet(data)
        return self._sheets[piece, notes]

    # --- taking things in ---

    def _keep(self, piece: str, notes: str, data: bytes, source: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO versions VALUES (?, ?, ?, ?, ?)", (piece, notes, data, source, now_ms()))

    def _link(self, piece: str, old: str, new: str, pairs: dict, source: str) -> None:
        at = self._later("SELECT at FROM maps WHERE piece = ? AND old = ? AND new = ?", piece, old, new)
        self.db.execute("INSERT OR REPLACE INTO maps VALUES (?, ?, ?, ?, ?, ?)", (piece, old, new, json.dumps(pairs), source, at))

    def _later(self, sql: str, *key: str) -> int:
        """Now, but after the line this one replaces, whatever our clock says: score_backup.py tells the newer by it."""
        was = self.db.execute(sql, key).fetchone()
        return max(now_ms(), was["at"] + 1 if was else 0)

    def _add(self, piece, source, kind, value, notes, key, *, id=None, spot=None, device="", counter=0, made=0, master=None, seen=0) -> int:
        mine = self.ids[-1]
        return self.db.execute(
            "INSERT INTO edits (id, piece, source, kind, value, notes, key, spot, device, counter, made, received, numbered_by, master, seen)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (id or uuid.uuid4().hex, piece, source, kind, value, notes, key, json.dumps(spot or _spot(key)), device, counter, made, now_ms(),
             mine, master or mine, seen)).lastrowid

    def start(self, piece: str, data: bytes, source: str, device: str = "mac") -> None:
        """A piece the list has never seen: its file, from `device`, is version 1, and each mark in it gets a line."""
        sheet, notes = Sheet(data), notes_hash(data)
        with self.writing():
            if self.db.execute("SELECT 1 FROM heads WHERE piece = ?", (piece,)).fetchone():
                raise Refused(f"{piece} is in the list already")
            self._keep(piece, notes, data, source)
            self.db.execute("INSERT INTO heads VALUES (?, ?)", (piece, notes))
            for (key, kind), value in sheet.marks().items():
                self._add(piece, BEFORE, kind, value, notes, key)
            self._saw(piece, device, notes, sheet.marks())

    def register(self, piece: str, data: bytes, source: str) -> bool:
        """Another copy of a piece (a tablet's, a waiting repair): never shown, but an edit made on it finds its note."""
        notes, head = notes_hash(data), self.head(piece)
        if self.data(piece, notes) is not None:
            return False
        with self.writing():
            self._keep(piece, notes, data, source)
            self._link(piece, notes, head, match(Sheet(data), self.sheet(piece, head)), source)
        return True

    def held(self, piece: str = "") -> list[sqlite3.Row]:
        """New versions that wait for us, of one piece or of all."""
        return self.db.execute("SELECT * FROM held WHERE ? IN ('', piece) ORDER BY at, file", (piece,)).fetchall()

    def seen_to(self, piece: str) -> int:
        return self.db.execute("DELETE FROM held WHERE piece = ?", (piece,)).rowcount

    def place(self, piece: str, edit: str, key: str) -> str:
        """Puts a waiting edit on the note it was made for; a newer one of his there still counts. Says what came of it."""
        with self.writing():
            head = self.head(piece)
            ours = self.db.execute("SELECT 1 FROM found WHERE piece = ? AND edit = ?", (piece, edit)).fetchone()
            if not ours and edit not in self.settle(piece).waiting:  # ours: put right what we placed wrong
                raise Refused(f"{edit} is not waiting in {piece}")
            sheet = self.sheet(piece, head)
            if sheet.only(key) is None:
                bar = [n.key for n in sheet.notes if n.key.split("/")[0] == key.split("/")[0] and sheet.only(n.key)]
                raise Refused(f"no single note at {key}; in that bar: {', '.join(bar) or 'none'}")
            at = self._later("SELECT at FROM found WHERE edit = ?", edit)
            self.db.execute("INSERT OR REPLACE INTO found VALUES (?, ?, ?, ?, ?)", (edit, piece, head, key, at))
            after = self.settle(piece)
        return "in the score" if edit not in after.replaced else "not in the score: a newer one of his is on that note"

    def was_head(self, piece: str, notes: str) -> bool:
        """Whether these were the list's own notes, now or earlier: not only a copy it knows of."""
        return notes == self.head(piece) or self.db.execute("SELECT 1 FROM maps WHERE piece = ? AND new = ?", (piece, notes)).fetchone() is not None

    def receive(self, tap: dict, clock_ahead: int = 0) -> str:
        """One tap from a device, as the app wrote it. Says "stored", "known" or "refused"; safe to send again.

        `clock_ahead`: how far that device's clock is ahead of ours, in ms."""
        raw = json.dumps(tap, sort_keys=True)
        try:
            piece, notes = str(tap["piece"]), str(tap["notes"])
            common = dict(device=str(tap["device"]), counter=int(tap["counter"]), made=int(tap["made"]) - clock_ahead,
                          master=str(tap["master"]), seen=int(tap["seen"]))
            marks = [dict(id=str(m["id"]), kind=m["kind"], value=m["value"],
                          spot=[int(m["measure"]), int(m["staff"]), float(m["onset"]), float(m["midi"])]) for m in tap["marks"]]
            if not marks or not common["device"] or any(m["value"] not in VALUES[m["kind"]] for m in marks):
                raise ValueError("not a finger or a tie")
            if not all(abs(common[n]) < MOST for n in ("counter", "made", "seen")) or not all(math.isfinite(x) and abs(x) < MOST for m in marks for x in m["spot"]):
                raise ValueError("a number out of range")
            json.dumps(tap, ensure_ascii=False).encode()  # half a character can't be stored
            self.head(piece)
        except (KeyError, TypeError, ValueError, OverflowError) as err:
            with self.writing():
                known = self.db.execute("SELECT 1 FROM refused WHERE raw = ?", (raw,)).fetchone()
                if not known:
                    self.db.execute("INSERT INTO refused VALUES (?, ?, ?, ?)", (now_ms(), ascii(tap.get("id")) if isinstance(tap, dict) else None, raw, ascii(err)))
            return "refused"
        stored = False
        with self.writing():
            for m in marks:
                if self.db.execute("SELECT 1 FROM edits WHERE id = ?", (m["id"],)).fetchone():
                    continue
                self._add(piece, HIS, m["kind"], m["value"], notes, self._find(piece, notes, m["spot"])[0], id=m["id"], spot=m["spot"], **common)
                stored = True
        return "stored" if stored else "known"

    def _find(self, piece: str, notes: str, spot: list) -> tuple[str | None, str]:
        sheet = self.sheet(piece, notes)
        if sheet is None:
            return None, "it was made on a copy of the score we don't have"
        try:
            return sheet.find(*spot), ""
        except ValueError as err:
            return None, str(err)

    def _saw(self, piece: str, device: str, notes: str, marks: dict) -> None:
        self.db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?)", (piece, device, notes, json.dumps([[*at, v] for at, v in marks.items()])))

    def observe(self, piece: str, data: bytes, device: str) -> int:
        """A score file an app wrote whole (the old way). What changed in it since we last looked is his; the rest says
        nothing: it may just not know of what came in from elsewhere since."""
        notes, there = notes_hash(data), Sheet(data).marks()
        last = self.db.execute("SELECT notes, marks FROM files WHERE piece = ? AND device = ?", (piece, device)).fetchone()
        if last is None:  # against another computer's file, an old copy here would take his newer marks away
            raise Refused(f"we don't know what the file on {device} was at the start")
        had = {(key, kind): v for key, kind, v in json.loads(last["marks"])}
        if (last["notes"], had) == (notes, there):
            return 0
        if notes != last["notes"]:
            if last["notes"] == self.head(piece):
                self.put(piece, data, by=device)
            elif self.data(piece, notes) is None:
                raise Refused("its notes were corrected, and so were ours")
            # Else notes we have: his edits are kept on those, and ours stay as they are.
            maps, was = self._maps(piece), had
            had = {(self._carry(piece, last["notes"], key, notes, maps), kind): v for (key, kind), v in was.items()}
            if len(had) != len(was) or any(key is None for key, _ in had):
                raise Refused("its notes were corrected, and we can't tell which marks he changed")
        changed = sorted((at, there.get(at, "")) for at in had.keys() | there.keys() if had.get(at, "") != there.get(at, ""))
        with self.writing():
            first = self.db.execute("SELECT coalesce(max(counter), 0) + 1 FROM edits WHERE device = ?", (device,)).fetchone()[0]
            for i, ((key, kind), value) in enumerate(changed):
                self._add(piece, HIS, kind, value, notes, key, device=device, counter=first + i, made=now_ms())
            self._saw(piece, device, notes, there)
        return len(changed)

    # --- what the list says ---

    def _maps(self, piece: str) -> dict[str, dict]:
        maps: dict[str, dict] = {}
        for row in self.db.execute("SELECT old, new, pairs FROM maps WHERE piece = ?", (piece,)):
            maps.setdefault(row["old"], {})[row["new"]] = json.loads(row["pairs"])
        return maps

    def _carry(self, piece: str, notes: str, key: str, to: str, maps: dict) -> str | None:
        """Where a note of one version is in another, along the corrections made since. None = not known."""
        level, been = {notes: key}, {notes}
        while level:
            if to in level:
                return level[to]
            after: dict[str, str | None] = {}
            for at, k in level.items():
                for new, pairs in maps.get(at, {}).items():
                    if new in been or k is None:
                        continue
                    found = pairs.get(k)
                    after[new] = found if new not in after or after[new] == found else None
            been |= after.keys()
            level = after
        return None

    def _stands(self, edits: list[sqlite3.Row]) -> tuple[sqlite3.Row, set[str]]:
        """Which edit of one mark stands, and the ids it (or another) had already seen."""
        for source in (HIS, BEFORE, TOOL):
            group = [e for e in edits if e["source"] == source]
            if group:
                break
        order = {id: i for i, id in enumerate(self.ids)}

        def had_seen(later, earlier) -> bool:
            def on_screen(x, y):  # y was in the score that x was made on
                return x["master"] in order and order[x["master"]] >= order[y["numbered_by"]] and x["seen"] >= y["n"]
            if on_screen(later, earlier):
                return True
            return later["device"] == earlier["device"] and later["counter"] > earlier["counter"] and not on_screen(earlier, later)

        seen = {e["id"] for e in group if any(had_seen(x, e) for x in group if x is not e)}
        left = [e for e in group if e["id"] not in seen] or group
        return max(left, key=lambda e: (e["made"], e["n"])), seen

    def settle(self, piece: str) -> Settled:
        head, out = self.head(piece), Settled()
        sheet = self.sheet(piece, head)
        maps = self._maps(piece)
        found = {r["edit"]: r for r in self.db.execute("SELECT * FROM found WHERE piece = ?", (piece,))}
        groups: dict[tuple[str, str], list] = {}
        for e in self.db.execute("SELECT * FROM edits WHERE piece = ? ORDER BY n", (piece,)):
            out.number = e["n"]
            notes, key, why = e["notes"], e["key"], ""
            if e["id"] in found:
                notes, key = found[e["id"]]["notes"], found[e["id"]]["key"]
            elif key is None:
                key, why = self._find(piece, e["notes"], json.loads(e["spot"]))
            at = key and self._carry(piece, notes, key, head, maps)
            if at is None or sheet.only(at) is None:
                out.waiting[e["id"]] = why or "its note was corrected, and we can't tell where it went"
                continue
            groups.setdefault((at, e["kind"]), []).append(e)
        for at, edits in groups.items():
            stands, seen = self._stands(edits)
            out.standing[at] = stands
            if stands["value"]:
                out.marks[at] = stands["value"]
            for e in edits:
                if e is stands:
                    continue
                out.replaced[e["id"]] = stands["id"]
                if e["source"] == stands["source"] == HIS and e["value"] != stands["value"] and e["id"] not in seen:
                    out.unseen.append((e, stands))
        return out

    def build(self, piece: str) -> bytes:
        return with_marks(self.data(piece, self.head(piece)), self.settle(piece).marks)

    def publish(self, piece: str) -> tuple[bytes, dict]:
        """The score, and what is in it: both from the list at one moment, or an edit that came in between would count
        as in a score that lacks it."""
        with self.reading():
            settled = self.settle(piece)
            data = with_marks(self.data(piece, self.head(piece)), settled.marks)
            return data, self._manifest(piece, data, settled)

    def _manifest(self, piece: str, data: bytes, s: Settled) -> dict:
        """For the apps: Manifest in src/shared/scoreEdits.ts."""
        sheet = self.sheet(piece, self.head(piece))
        rows = {e["id"]: e for e in self.db.execute("SELECT * FROM edits WHERE piece = ? AND source = ?", (piece, HIS))}
        standing = {e["id"]: key for (key, _kind), e in s.standing.items()}

        def crossed(lost, stands):
            note = sheet.only(standing[stands["id"]])
            return {"measure": note.bar, "staff": note.staff, "onset": float(note.onset), "midi": float(note.midi), "kind": stands["kind"],
                    "kept": {"value": stands["value"], "device": stands["device"]}, "other": {"value": lost["value"], "device": lost["device"]}}

        def waiting(id):
            bar, _staff, _onset, midi = json.loads(rows[id]["spot"])
            return {"id": id, "measure": bar, "midi": midi, "kind": rows[id]["kind"], "value": rows[id]["value"]}

        return {"piece": piece, "score": hashlib.sha256(data).hexdigest(), "master": self.ids[-1], "number": s.number, "notes": self.head(piece),
                "got": list(rows),
                "waiting": [waiting(id) for id in s.waiting if id in rows], "crossed": [crossed(*pair) for pair in s.unseen]}

    # --- our own tools ---

    def get(self, piece: str) -> bytes:
        return tagged(self.build(piece), self.head(piece))

    def put(self, piece: str, data: bytes, by: str, place: dict[str, str] | None = None, dry_run: bool = False) -> list[str]:
        """Take a corrected score. Returns what in it was not taken; raises Refused, with the list as it was."""
        try:
            head, new, clean = self.head(piece), Sheet(data), untagged(data)
            theirs = new.marks()
        except (ValueError, ET.ParseError) as err:
            raise Refused(f"this score can't be used: {err}") from err
        base = new.root.get(BASE_TAG)
        if base is None and (any(bar.get(BAR_TAG) is not None for bar in new.bars) or any(n.kept for n in new.notes)):
            raise Refused(f"its notes carry our numbers, but not on which notes they were given ({BASE_TAG}): take a new copy")
        if base is not None and base != head:
            raise Refused("the notes were corrected by someone else since this copy was taken: take a new one")
        notes, old = notes_hash(clean), self.sheet(piece, head)
        pairs = {n.key: n.key for n in old.notes if old.only(n.key)} if notes == head else match(old, new)
        for was, to in (place or {}).items():
            if old.only(was) is None or new.only(to) is None:
                raise Refused(f"--place {was}={to}: no single note there")
            pairs = {a: b for a, b in pairs.items() if b != to} | {was: to}
        before = self.settle(piece)

        lost = [f"{kind} {e['value'] or 'taken away'} at {key}" for (key, kind), e in before.standing.items() if key not in pairs]
        # He took a tie away there: a repair that prints one would put it back.
        lost += [f"tie taken away at {key}, printed again" for (key, kind), e in before.standing.items()
                 if kind == TIE and not e["value"] and key in pairs and new.only(pairs[key]).tied_in_print and not old.only(key).tied_in_print]
        if lost:
            raise Refused(f"{len(lost)} mark(s) can't be placed for certain: " + "; ".join(sorted(lost)[:12]))

        wanted = {(pairs[key], kind): value for (key, kind), value in before.marks.items()}
        spoken_for = {(pairs[key], kind) for key, kind in before.standing}
        same_note = {b: a for a, b in pairs.items()}
        added, not_taken = {}, []
        for (key, kind), value in theirs.items():
            if wanted.get((key, kind)) == value:
                continue
            if (key, kind) not in spoken_for and key in same_note and new.only(key).kept and value in VALUES[kind]:
                added[key, kind] = value
            else:
                not_taken.append(f"{kind} {value} at {key}")
        try:
            with self.writing():
                if self.head(piece) != head or self.settle(piece).number != before.number:
                    raise Refused("an edit came in just now: try again")
                if notes != head:
                    self._keep(piece, notes, clean, by)
                    self._link(piece, head, notes, pairs, by)
                    self._link(piece, notes, head, same_note, by)  # an edit still on its way may be made on either
                    self.db.execute("UPDATE heads SET notes = ? WHERE piece = ?", (notes, piece))
                # The edit behind each mark, not only the marks: a removal shows nothing, so on a wrong note it would go unnoticed.
                right = {(pairs[key], kind): e["n"] for (key, kind), e in before.standing.items()}
                for (key, kind), value in added.items():
                    right[key, kind] = self._add(piece, TOOL, kind, value, notes, key, device=by)
                after = self.settle(piece)
                # Only an edit that was waiting for exactly these notes may make a difference.
                found = before.waiting.keys() - after.waiting.keys()
                arrived = {at for at, e in after.standing.items() if e["id"] in found}
                now = {at: e["n"] for at, e in after.standing.items()}
                if any(now.get(at) != right.get(at) for at in (now.keys() | right.keys()) - arrived) or after.waiting.keys() - before.waiting.keys():
                    raise Refused("his marks came out different: this needs a look")
                self.build(piece)
                if dry_run:
                    raise _DryRun
        except _DryRun:
            pass
        return not_taken


class _DryRun(Exception):
    pass


def pieces_of(names, mixes: bytes | None) -> dict[str, str]:
    """Piece -> its file, of the names in a folder. Not the backups, and not the mixes (`mixes`: mixes.json there):
    those are that computer's own. Raises ValueError when mixes.json can't be read."""
    try:
        mixed = {m["file"] for m in json.loads(mixes).values()} if mixes else set()
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        raise ValueError("mixes.json can't be read, so we can't tell which scores are mixes") from err
    return {n[:-len(".musicxml")]: n for n in sorted(names) if n.endswith(".musicxml") and "/" not in n and not n.startswith(".")
            and ".pre-" not in n and not n.endswith("-my-mix.musicxml") and n not in mixed}


def scores_in(folder: Path) -> dict[str, Path]:
    mixes = folder / "mixes.json"
    return {piece: folder / name for piece, name in pieces_of((p.name for p in folder.iterdir()), mixes.read_bytes() if mixes.is_file() else None).items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=localcfg.get("score_master", "MIDITUTOR_SCORE_MASTER"))
    sub = ap.add_subparsers(dest="what", required=True)
    sub.add_parser("import").add_argument("folder", type=Path)
    sub.add_parser("status").add_argument("piece", nargs="?")
    sub.add_parser("build").add_argument("folder", type=Path)
    sub.add_parser("restored").add_argument("--other", action="append", default=[], metavar="ID")
    sub.add_parser("seen-to").add_argument("piece")
    where = sub.add_parser("place")
    for name in ("piece", "edit", "note"):
        where.add_argument(name)
    for name in ("get", "put"):
        p = sub.add_parser(name)
        p.add_argument("piece")
        p.add_argument("work", type=Path)
        if name == "put":
            p.add_argument("--by", required=True)
            p.add_argument("--place", action="append", default=[], metavar="OLD=NEW")
            p.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if args.db is None:
        ap.error("--db, or score_master in scripts/local_config.json")
    try:
        master = Master(args.db, new=args.what == "import" and not Path(args.db).exists())
        if args.what == "import":
            for piece, path in scores_in(args.folder).items():
                master.start(piece, path.read_bytes(), str(path))
            print(f"{len(master.pieces())} pieces in the list")
        elif args.what == "restored":
            master.renew(args.other)
            print("the list has a new id: numbers given out since that backup no longer count")
        elif args.what == "seen-to":
            print(f"{master.seen_to(args.piece)} version(s) of {args.piece} no longer wait for us")
        elif args.what == "place":
            print(master.place(args.piece, args.edit, args.note))
        elif args.what == "get":
            args.work.write_bytes(master.get(args.piece))
            print(f"{args.work}: a working copy. Hand it back with: put {args.piece} {args.work} --by TOOL")
        elif args.what == "put":
            place = dict(p.split("=", 1) for p in args.place)
            for line in master.put(args.piece, args.work.read_bytes(), args.by, place, args.dry_run):
                print(f"not taken: {line}")
            print("it would be taken" if args.dry_run else "taken")
        elif args.what == "build":
            args.folder.mkdir(parents=True, exist_ok=True)
            for piece in master.pieces():
                (args.folder / f"{piece}.musicxml").write_bytes(master.build(piece))
            print(f"{len(master.pieces())} scores built in {args.folder}")
        else:
            for piece in [args.piece] if args.piece else master.pieces():
                s = master.settle(piece)
                print(f"{piece}: {len(s.marks)} marks, {len(s.waiting)} waiting, {len(s.replaced)} replaced, up to number {s.number}")
                for id, why in s.waiting.items():
                    print(f"  waiting {id}: {why}")
                for v in master.held(piece):
                    print(f"  a new version that couldn't be taken, from {v['file'].split(' ')[0]}: {v['why']}")
    except (ValueError, KeyError) as err:
        print(f"REFUSED: {err.args[0]}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
