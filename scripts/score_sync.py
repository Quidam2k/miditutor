"""#8543: carries his edits to the list on Solace, and the scores built from it to each computer. No window.

    score_sync.py run                  every 5 seconds, until stopped (one at a time)
                                       and saves the list to its copy (score_list_backup) after changes, checked nightly
    score_sync.py once                 one round, then what was done
    score_sync.py take-over BOX [--anyway PIECE ...]
                                       put our scores in place of files there that we never built, each kept first.
                                       One with other notes or marks is named and left alone, unless we looked and say so
    score_sync.py shadow OUT           read the Mac's scores, take in what changed, build into OUT and compare;
                                       and compare what changed with the taps in the log of its app.
                                       Writes nothing on the Mac.

A box is a folder of scores: `mac` (over the ssh Review uses, outgoing from here), `pc` (this computer's own
Pieces folder), `library`, and `tablet` once tablet_box is set (tablet_edits.py). In each round, per box: take in
the taps, then any new or incoming piece, then hand over the manifest and the score. A file we didn't build is
never replaced: it is named, and waits for us.
No score moves anywhere while he plays. One piece or file that can't be handled is named, and the rest goes on.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import queue
import re
import shlex
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import localcfg  # noqa: E402
from score_master import Master, pieces_of  # noqa: E402
from score_notes import Sheet, match, notes_hash  # noqa: E402
from shadow_taps import BUILT_IN, FRESH, KINDS, differences, taps_in, titles  # noqa: E402

ROUND_S = 5
CONTACT_S = 60
PLAYING_S = 60  # a note this recently, on any computer: he is at the piano
SAVED_MS = 10_000  # a tap is in the score long before this
FAILED_ROUNDS = 5  # a score that couldn't be replaced this often in a row is worth a line; once is only a clash
BACKUP_S = 600  # between two goes at the backup, and longer than either takes
CHECK_HOUR = 4  # the first round after this reads the copy back
MANIFEST = re.compile(r"master/.+\.[0-9a-f]{16}\.json")
LOGS = "Library/Application Support/MidiTutor/logs"
API = "http://127.0.0.1:47800/state"


class Changed(Exception):
    """The file is no longer the one we looked at; nothing was replaced."""


class Away(Exception):
    """The box can't be reached now."""


class NoFolder(Away):
    """It answers, but has no scores folder: unlike one that sleeps, that is for us to look at."""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def kept_name(rel: str, ours: bool) -> str:
    """Where a score goes that is replaced. One we built can be built again, so of those only the day's first is kept."""
    return f"master/before/{Path(rel).stem}.{datetime.now():%Y-%m-%d}{'' if ours else f'-{datetime.now():%H%M%S}-{uuid.uuid4().hex[:4]}'}.musicxml"


def since(state: dict) -> float | None:
    last = state.get("lastNoteAt")
    return None if last is None else time.time() - last / 1000


class Folder:
    """A box on this computer."""

    def __init__(self, name: str, root: Path, read_only: bool = False, token: Path | None = None):
        self.name, self.root, self.read_only, self.token = name, root, read_only, token

    def look(self) -> dict[str, str]:
        """Each file we care about -> something that changes when it does."""
        if not self.root.is_dir():
            raise Away(f"no folder {self.root}")
        out = {}
        for pattern in ("*.musicxml", "mixes.json", "edits/*.json", "incoming/*.musicxml", "master/*.json"):
            for p in self.root.glob(pattern):
                if not p.name.startswith("."):
                    s = p.stat()
                    out[p.relative_to(self.root).as_posix()] = f"{s.st_size} {s.st_mtime_ns}"
        return out

    def read(self, rels: list[str]) -> dict[str, bytes]:
        """What can be read of these: one that can't holds up no other."""
        out = {}
        for rel in rels:
            try:
                out[rel] = (self.root / rel).read_bytes()
            except OSError:
                pass
        return out

    def has(self, rel: str) -> bool:
        return (self.root / rel).exists()

    def write(self, rel: str, data: bytes) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            with tmp.open("wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if path.exists():
                path.chmod(stat.S_IREAD | stat.S_IWRITE)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def remove(self, rels: list[str]) -> None:
        for rel in rels:
            (self.root / rel).unlink(missing_ok=True)

    def swap(self, rel: str, data: bytes, was: bytes | None, ours: bool = False) -> None:
        """`data` in place of `was` (None: nothing there), which is kept first; Changed if it is no longer that.
        `ours`: we built `was`."""
        path = self.root / rel
        if (path.read_bytes() if path.exists() else None) != was:
            raise Changed(rel)
        kept = kept_name(rel, ours)
        keep = was is not None and not (self.root / kept).exists()
        try:
            if keep:
                self.write(kept, was)
                if path.read_bytes() != was:
                    raise Changed(rel)
            self.write(rel, data)
        except (Changed, OSError):
            if keep:
                self.remove([kept])  # nothing was replaced, and each round would leave one more
            raise
        if self.read_only:
            path.chmod(stat.S_IREAD)

    def clock_ahead(self) -> int:
        """How far that computer's clock is ahead of ours, in ms."""
        return 0

    def last_note(self) -> float | None:
        """Seconds since his last note there; None = none, or the app isn't running."""
        if self.token is None or not self.token.is_file():
            return None
        try:
            ask = urllib.request.Request(API, headers={"Authorization": f"Bearer {self.token.read_text().strip()}"})
            with urllib.request.urlopen(ask, timeout=3) as reply:
                return since(json.load(reply))
        except (OSError, ValueError):
            return None


class Tablet(Folder):
    """The tablet's box: a folder here that only tablet_edits.py fills, with the tablet's own clock."""

    def clock(self) -> dict[str, int]:
        """`ahead`, and `at`: to which answer of ours the tablet said so. Empty: it never did."""
        for _ in range(20):
            try:
                said = json.loads((self.root / "clock.json").read_bytes())
                return {name: int(said[name]) for name in ("ahead", "at")}
            except PermissionError:  # Windows, while a new one is put in its place
                time.sleep(0.01)
            except (OSError, ValueError, KeyError, TypeError):
                break
        return {}

    def clock_ahead(self) -> int:
        return self.clock().get("ahead", 0)


class Shell:
    """One connection kept open, with a plain shell at the other end."""

    def __init__(self, command: list[str]):
        self.command, self.process = command, None

    def _start(self) -> None:
        # No console of its own, so no window can come up on his screen.
        self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._pump, args=(self.process, self.lines), daemon=True).start()

    @staticmethod
    def _pump(process, lines) -> None:
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    def close(self) -> None:
        if self.process:
            self.process.kill()
            self.process.wait()
            self.process = None

    def run(self, script: str, timeout: float = 60) -> tuple[int, bytes]:
        """Exit code and output. Away when the connection is gone or silent; the next call makes a new one."""
        if self.process is None or self.process.poll() is not None:
            self._start()
        end = f"end-{uuid.uuid4().hex}"
        try:
            self.process.stdin.write(f"(\n{script}\n)\ncode=$?; echo; echo {end} $code\n".encode())
            self.process.stdin.flush()
            out, until = [], time.monotonic() + timeout
            while True:
                line = self.lines.get(timeout=max(0.01, until - time.monotonic()))
                if line is None:
                    raise Away("the connection closed")
                if line.startswith(end.encode()):
                    return int(line.split()[1]), b"".join(out)[:-1]
                out.append(line)
        except (OSError, queue.Empty) as err:
            self.close()
            raise Away("no answer") from err
        except Away:
            self.close()
            raise


class Mac:
    """The piano Mac's Pieces folder. Only sh, stat, openssl, md5, mv, cp, rm, date, grep and curl run there: python3, git
    and cc would put a dialog on his screen."""

    read_only = False

    def __init__(self, name: str, shell: Shell, folder: str = "MidiTutor Pieces"):
        self.name, self.shell, self.folder = name, shell, folder

    def _run(self, script: str, timeout: float = 60) -> bytes:
        code, out = self.shell.run(f'PATH="$PATH:/sbin"\ncd "$HOME"/{shlex.quote(self.folder)} || exit 90\n{script}', timeout)
        if code == 91:
            raise Changed(out.decode("utf-8", "replace").strip())
        if code == 90:
            raise NoFolder("no folder there")
        if code:
            raise OSError(f"exit {code}")
        return out

    def look(self) -> dict[str, str]:
        out = self._run("for f in *.musicxml mixes.json edits/*.json incoming/*.musicxml master/*.json; do\n"
                        '[ -f "$f" ] && printf "%s\\n" "$f"\ndone | tr "\\n" "\\0" | xargs -0 stat -f "%z %Fm %N"')
        found = {}
        for line in out.decode("utf-8").splitlines():
            size, at, rel = line.split(" ", 2)
            found[rel] = f"{size} {at}"
        return found

    def read(self, rels: list[str]) -> dict[str, bytes]:
        out = {}
        for i in range(0, len(rels), 40):
            some = rels[i:i + 40]
            text = self._run("\n".join(f"openssl base64 < {shlex.quote('./' + rel)} || echo '!'\necho ==next==" for rel in some), 300)
            for rel, part in zip(some, text.split(b"==next==")):
                if b"!" not in part:  # else it couldn't be read
                    out[rel] = base64.b64decode(part)
        return out

    def has(self, rel: str) -> bool:
        return b"1" in self._run(f"[ ! -e {shlex.quote('./' + rel)} ] || echo 1")

    @staticmethod
    def _bring(data: bytes) -> tuple[str, str]:
        """Shell lines that put `data` in a new file there, checked; and that file's name."""
        name = f"master/.new-{uuid.uuid4().hex[:8]}"
        return (f"mkdir -p master/before\nopenssl base64 -d > {name} <<'==end=='\n{base64.encodebytes(data).decode()}==end==\n"
                f'[ "$(md5 -q {name})" = {hashlib.md5(data).hexdigest()} ] || {{ rm -f {name}; exit 1; }}\n'), name

    def write(self, rel: str, data: bytes) -> None:
        bring, name = self._bring(data)
        self._run(f"{bring}mkdir -p {shlex.quote(os.path.dirname(rel) or '.')} && mv {name} {shlex.quote('./' + rel)}")

    def remove(self, rels: list[str]) -> None:
        if rels:
            self._run("rm -f " + " ".join(shlex.quote("./" + r) for r in rels))

    def swap(self, rel: str, data: bytes, was: bytes | None, ours: bool = False) -> None:
        bring, name = self._bring(data)
        kept = shlex.quote(kept_name(rel, ours))
        file, stop = shlex.quote("./" + rel), f'{{ rm -f {name} {name}.was ${{made:+"$made"}}; echo {shlex.quote(rel)}; exit 91; }}'
        if was is None:
            check = f"made=\n[ ! -e {file} ] || {stop}\n"
        else:
            old = hashlib.md5(was).hexdigest()
            # Under its own name only once it is whole: the day's copy is made once.
            check = (f'made=\nif [ ! -e {kept} ]; then cp -p {file} {name}.was && [ "$(md5 -q {name}.was)" = {old} ] && '
                     f'mv {name}.was {kept} && made={kept} || {stop}; fi\n'
                     f'[ "$(md5 -q {file})" = {old} ] || {stop}\n')
        self._run(f"{bring}{check}mv {name} {file}", 300)

    def clock_ahead(self) -> int:
        before = time.time()
        there = int(self._run("date +%s"))
        # `date` gives whole seconds: half of one is the best guess, and far less than two taps are apart.
        return round((there + 0.5 - (before + time.time()) / 2) * 1000)

    def log(self) -> bytes:
        """The lines of the app's log that shadow_taps.py reads, oldest first."""
        # grep's 1 is "no such line", which is an answer; 2, a log that isn't there, is none.
        return self._run(f"""grep -ahE '^[{{]"kind":"({'|'.join(KINDS)})"' "$HOME/{LOGS}"/20*.jsonl || [ $? = 1 ]""")

    def last_note(self) -> float | None:
        out = self._run('T=$(tr -d "[:space:]" < "$HOME/Library/Application Support/MidiTutor/api-token") && '
                        f'curl -s --max-time 3 -H "Authorization: Bearer $T" {API}\ntrue')
        try:
            ago = since(json.loads(out))
        except ValueError:
            return None  # the app is closed
        return None if ago is None else ago + self.clock_ahead() / 1000


class Sync:
    def __init__(self, master: Master, boxes: list, say=print):
        self.master, self.boxes, self.say = master, boxes, say
        self.taken: dict[str, dict[str, str]] = {b.name: {} for b in boxes}  # tap files taken in, by their look
        self.there: dict[tuple[str, str], tuple[str, bytes]] = {}            # (box, file) -> its look, its bytes
        self.handed: dict[tuple[str, str], str] = {}                         # (box, piece) -> the manifest there
        self.contact: dict[str, float] = {}
        self.built: dict[str, tuple[tuple, bytes, dict]] = {}
        self.told: dict[tuple[str, str], str] = {}
        self.now: dict[tuple[str, str], str] = {}                            # what was wrong in this round
        self.failed: dict[tuple[str, str], int] = {}                         # (box, piece) -> rounds in a row
        self.known: set[str] = set()                                         # boxes whose manifests fit this list
        self.numbers: dict[tuple[str, str], tuple[str, str, str, int]] = {}  # (box, manifest) -> its look, piece, list, number

    def tell(self, box, what: str, line: str) -> None:
        """Said once, and again only when it changes."""
        name = getattr(box, "name", box)
        self.now[name, what] = line
        if self.told.get((name, what)) != line:
            self.told[name, what] = line
            self.note(name, line)

    def stuck(self) -> list[str]:
        """What goes nowhere until we look, for the heartbeat: with every box reached, all would seem well."""
        try:
            held = [f"{v['file'].split(' ')[0]}: a new version of {v['piece']} is kept, and waits for us: {v['why']} (then: score_master.py seen-to {v['piece']})"
                    for v in self.master.held()]
        except sqlite3.Error:  # the round has said so
            held = []
        return [f"{name}: {line}" for (name, what), line in self.now.items() if what != "away"] + held  # away: `reached` says so

    def waiting(self) -> list[str]:
        """Marks of his that are kept, but whose note we can't tell: he was told that we put them in."""
        return [f"{piece}: bar {w['measure']} {w['kind']} {w['value'] or 'taken away'} (then: score_master.py place {piece} {w['id']} NOTE)" for piece, (_, _, m) in sorted(self.built.items()) for w in m["waiting"]]

    def note(self, box, line: str) -> None:
        self.say(f"{datetime.now():%Y-%m-%d %H:%M:%S} {getattr(box, 'name', box)}: {line}")

    def build(self, piece: str) -> tuple[bytes, dict]:
        """The score and its manifest; made again only when something about the piece changed."""
        db = self.master.db
        key = (self.master.head(piece), self.master.ids[-1], *db.execute("SELECT max(n) FROM edits WHERE piece = ?", (piece,)).fetchone(),
               *db.execute("SELECT count(*), max(at) FROM maps WHERE piece = ?", (piece,)).fetchone(),
               *db.execute("SELECT edit, key, at FROM found WHERE piece = ? ORDER BY edit", (piece,)))
        if self.built.get(piece, (None,))[0] != key:
            self.built[piece] = (key, *self.master.publish(piece))
        return self.built[piece][1:]

    def playing(self) -> bool:
        def recent(box) -> bool:
            try:
                ago = box.last_note()
            except (Away, OSError):
                return False  # nothing moves there anyway
            return ago is not None and ago < PLAYING_S
        return any([recent(b) for b in self.boxes])

    # --- from a box to the list ---

    def take_in(self, box, look: dict[str, str]) -> None:
        taken = self.taken[box.name]
        taps = [r for r in look if re.fullmatch(r"edits/\d{8,}-.+\.json", r) and taken.get(r) != look[r]]
        ahead = box.clock_ahead() if taps else 0
        found = box.read(taps)
        for rel in set(taps) - found.keys():
            self.tell(box, rel, f"{rel} can't be read")
        for rel, raw in sorted(found.items()):
            try:
                tap = json.loads(raw)
            except (ValueError, RecursionError):
                tap = raw.decode("utf-8", "replace")
            answer = self.master.receive(tap, ahead)
            if answer == "refused":  # looked at again each round: it may be for a piece that is still to come
                self.tell(box, rel, f"can't take in {rel}")
                continue
            taken[rel] = look[rel]
            if answer == "stored":
                self.note(box, f"{tap['piece']}: " + "; ".join(f"bar {m['measure']} {m['kind']} {m['value'] or 'taken away'}" for m in tap["marks"]))
        for rel in [r for r in look if r.startswith("incoming/")]:
            try:
                self.new_version(box, rel, Path(rel).name.rsplit(".", 2)[0])
            except OSError as err:
                self.tell(box, rel, f"{rel} can't be read, or can't be removed: {err}")

    def new_version(self, box, rel: str, piece: str) -> None:
        data = box.read([rel]).get(rel)
        if data is None:
            raise OSError("no answer")
        file, source, db = f"{box.name} {rel} {sha(data)}", f"{box.name} incoming", self.master.db
        if not db.execute("SELECT 1 FROM arrived WHERE file = ?", (file,)).fetchone():
            lines = [f"a new version of {piece}"]
            try:
                with self.master.writing():
                    if piece in self.master.pieces():
                        lines += [f"{piece}: not taken from the new version: {what}" for what in self.master.put(piece, data, source)]
                    else:
                        self.master.start(piece, data, source, box.name)
                    db.execute("INSERT INTO arrived VALUES (?)", (file,))
            except ValueError as err:
                lines = [f"a new version of {piece} is kept, and waits for us: {err}"]
                try:
                    with self.master.writing():
                        self.master.register(piece, data, source)
                        db.execute("INSERT INTO arrived VALUES (?)", (file,))
                        db.execute("INSERT INTO held VALUES (?, ?, ?, ?)", (file, piece, str(err), int(time.time() * 1000)))
                except (ValueError, KeyError):
                    self.tell(box, rel, f"{rel} can't be read: {err}")
                    return
            for line in lines:
                self.note(box, line)
        box.write(f"master/before/{Path(rel).name}", data)  # with whatever in it wasn't taken; the same name when tried again
        box.remove([rel])

    # --- from the list to a box ---

    def file_there(self, box, rel: str, look: dict[str, str]) -> bytes | None:
        if rel not in look:
            return None
        if self.there.get((box.name, rel), (None,))[0] != look[rel]:
            found = box.read([rel])
            if rel not in found:
                raise OSError(f"{rel} can't be read now")
            self.there[box.name, rel] = (look[rel], found[rel])
        return self.there[box.name, rel][1]

    def ours(self, box, piece: str, data: bytes) -> bool | None:
        """Whether this list built a score that may be replaced; None = it may not."""
        row = self.master.db.execute("SELECT built FROM placed WHERE box = ? AND piece = ? AND score = ?", (box.name, piece, sha(data))).fetchone()
        return row and bool(row[0])

    def claim(self, box, piece: str, score: str, built: bool) -> None:
        with self.master.writing():
            self.master.db.execute("INSERT OR IGNORE INTO placed VALUES (?, ?, ?, ?)", (box.name, piece, score, built))

    def new_pieces(self, box, look: dict[str, str]) -> None:
        """A score the list has never heard of is a new piece, unless it is a mix: that is that computer's own."""
        try:
            scores = pieces_of(look, mixes_there(box, look))
        except ValueError as err:
            self.tell(box, "mixes", f"no new piece was taken in: {err}")
            return
        for piece in sorted(scores.keys() - set(self.master.pieces())):
            try:
                data = self.file_there(box, scores[piece], look)
                with self.master.writing():
                    self.master.start(piece, data, f"{box.name} new", box.name)
                    self.claim(box, piece, sha(data), False)  # all of it is in the list, so ours may take its place
                self.note(box, f"a new piece, {piece}")
            except (ValueError, OSError) as err:
                self.tell(box, piece, f"{piece} can't be taken in: {err}")

    def hand_over(self, box, look: dict[str, str], still: bool, pieces: list[str] | None = None) -> None:
        for piece in pieces or self.master.pieces():
            try:
                still = self.hand_over_one(box, look, still, piece)
            except (Changed, OSError) as err:  # someone had it open just then, or wrote it: the next round looks afresh
                self.failed[box.name, piece] = self.failed.get((box.name, piece), 0) + 1
                if self.failed[box.name, piece] >= FAILED_ROUNDS:
                    why = "it isn't the file we just looked at, or it can't be copied" if isinstance(err, Changed) else err
                    self.tell(box, piece, f"{piece} can't be replaced there, each time: {why}")
            except (ValueError, KeyError) as err:
                self.tell(box, piece, f"{piece} can't be built: {err}")
            else:
                self.failed.pop((box.name, piece), None)

    def hand_over_one(self, box, look: dict[str, str], still: bool, piece: str) -> bool:
        """`still`: he wasn't playing just now. Returns whether that is still so."""
        data, manifest = self.build(piece)
        rel, text = f"{piece}.musicxml", json.dumps(manifest, sort_keys=True)
        name = f"master/{piece}.{manifest['score'][:16]}.json"
        was = self.file_there(box, rel, look)
        built = None if was is None else self.ours(box, piece, was)
        if was is not None and was != data and built is None:
            self.tell(box, piece, f"{piece}: the score there isn't one we built. It was left alone and needs a look (then: take-over {box.name}).")
            return still
        if was == data and name in look and self.handed.get((box.name, piece)) == text:
            return still
        if was != data and (not still or self.playing()):
            return False  # the next pause is time enough
        # The manifest first: whichever score the app reads next, it can tell which of his taps are in it.
        box.write(name, text.encode())
        self.claim(box, piece, manifest["score"], True)
        if box.read_only and was is not None:
            self.vouch(box, piece, was, data)  # before the swap: a stop in between would lose it
        if was != data:
            box.swap(rel, data, was, bool(built))
        self.told.pop((box.name, piece), None)
        self.handed[box.name, piece] = text
        # The score before this one may still be on a screen, so its manifest stays; older ones go.
        keep = {name, f"master/{piece}.{sha(was)[:16]}.json" if was else name}
        box.remove([r for r in look if r not in keep and re.fullmatch(rf"master/{re.escape(piece)}\.[0-9a-f]{{16}}\.json", r)])
        return still

    @staticmethod
    def vouch(box, piece: str, was: bytes, data: bytes) -> None:
        """Only his marks changed: the lines he confirmed in Review still stand (`fingered`, src/shared/review.ts).

        Review follows these from score to score. So when the last one names a score that never got there, that one
        is taken back first."""
        log = box.root / "review" / f"{piece}.events.jsonl"
        if not log.is_file() or notes_hash(was) != notes_hash(data):
            return
        text, here, next_one = log.read_bytes(), sha(was), sha(data)
        steps, ours = [], re.findall(rb'"request": "score_sync", "before": "([0-9a-f]{64})", "after": "([0-9a-f]{64})"', text)
        if ours:
            before, after = (x.decode() for x in ours[-1])
            if before == here and after != here:
                if after == next_one:
                    return
                steps.append((after, here))
        if here != next_one:
            steps.append((here, next_one))
        lines = [{"kind": "fingered", "request": "score_sync", "before": a, "after": b, "id": str(uuid.uuid4()), "origin": "solace",
                  "ts": int(time.time() * 1000) + i} for i, (a, b) in enumerate(steps)]
        if lines:
            with log.open("ab") as f:
                f.write((b"" if not text or text.endswith(b"\n") else b"\n") + b"".join(json.dumps(x).encode() + b"\n" for x in lines))

    # --- a round ---

    def from_before(self, box, look: dict[str, str]) -> str:
        """Why nothing may move, or "". That box has a later score of ours than this list knows of: an older copy of the
        list was put back, and nobody said so. Its numbers would be given out twice. Or it has scores of another list,
        which may be the real one: what waits for its note there, and what he took away, isn't in this one."""
        if box.name in self.known:
            return ""
        new = [r for r in look if MANIFEST.fullmatch(r) and self.numbers.get((box.name, r), ("",))[0] != look[r]]
        for rel, raw in box.read(new).items():
            try:
                m = json.loads(raw)
                self.numbers[box.name, rel] = (look[rel], str(m["piece"]), str(m["master"]), int(m["number"]))
            except (ValueError, KeyError, TypeError):
                self.numbers[box.name, rel] = (look[rel], "", "", 0)
        ids = self.master.ids
        unknown = {master for (name, _), (_, _, master, _) in self.numbers.items() if name == box.name and master} - {*ids, *self.master.others}
        if unknown:
            return (f"{box.name} has scores from another list than this one. Nothing moves until we know which is right; if it is this one: "
                    f"score_master.py restored " + " ".join(f"--other {id}" for id in sorted(unknown)))
        mine, last = ids[-1], dict(self.master.db.execute("SELECT piece, max(n) FROM edits GROUP BY piece").fetchall())
        if any(name == box.name and master == mine and number > last.get(piece, 0) for (name, _), (_, piece, master, number) in self.numbers.items()):
            return f"an older copy of the list was put back: {box.name} has later scores. Nothing moves until: score_master.py restored"
        self.known.add(box.name)
        return ""

    def round(self) -> dict[str, bool]:
        """One look at each box; which of them were reached."""
        self.now = {}
        try:
            done = self._round()
            self.told.pop(("list", "error"), None)
            return done
        except sqlite3.Error as err:
            self.tell("list", "error", f"can't be used now, and nothing more was done: {err}")
            return {box.name: False for box in self.boxes}

    def _round(self) -> dict[str, bool]:
        looks: dict[str, dict[str, str] | None] = {}
        for box in self.boxes:
            try:
                looks[box.name] = box.look()
                if why := self.from_before(box, looks[box.name]):
                    self.tell("list", "before", why)
                    return {b.name: False for b in self.boxes}
            except (Away, OSError) as err:
                looks[box.name] = None
                self.tell(box, "folder" if isinstance(err, NoFolder) else "away", f"not reached ({err})")
        for box in self.boxes:  # every box's taps first, so what is handed over has them all
            if looks[box.name] is None:
                continue
            try:
                self.new_pieces(box, looks[box.name])  # first: a corrected version of one may be waiting beside it
                self.take_in(box, looks[box.name])
                for what in ("away", "folder"):
                    self.told.pop((box.name, what), None)
            except (Away, OSError) as err:
                looks[box.name] = None
                self.tell(box, "away", f"not reached ({err})")
        still = not self.playing()
        for box in self.boxes:
            if looks[box.name] is None:
                continue
            try:
                self.hand_over(box, looks[box.name], still)
                if time.time() - self.contact.get(box.name, 0) > CONTACT_S:
                    box.write("edits/contact.json", json.dumps({"at": int(time.time() * 1000) + box.clock_ahead()}).encode())
                    self.contact[box.name] = time.time()
            except (Away, OSError) as err:
                looks[box.name] = None
                self.tell(box, "away", f"lost on the way ({err})")
        return {name: look is not None for name, look in looks.items()}

    def take_over(self, name: str, anyway: tuple[str, ...] = ()) -> int:
        """From now on, files there that we didn't build may be replaced: each is in the list, and kept beside it first."""
        box = next(b for b in self.boxes if b.name == name)
        look, count = box.look(), 0
        for piece in self.master.pieces():
            try:
                was = self.file_there(box, f"{piece}.musicxml", look)
            except OSError as err:
                self.note(box, f"{piece} was left alone: {err}")
                continue
            data, manifest = self.build(piece)
            if was is None or was == data or self.ours(box, piece, was) is not None:
                continue
            why = []
            try:
                ours, theirs, notes = Sheet(data), Sheet(was), notes_hash(was)
                same = notes == manifest["notes"]
                if not self.master.was_head(piece, notes):
                    why.append("its notes are not ones this list has had, so a repair may be lost")
                    self.master.register(piece, was, f"{name} waiting")
                to = {n.key: n.key for n in ours.notes} if same else match(ours, theirs)
                other = {(to.get(key), kind, value) for (key, kind), value in ours.marks().items()} ^ {(*at, value) for at, value in theirs.marks().items()}
                if other:
                    why.append(f"it has other marks, or some whose note we can't tell: {sorted(other, key=str)[:6]}")
            except ValueError as err:
                why.append(str(err))
            if why and piece not in anyway:
                self.note(box, f"{piece} was left alone: {'; '.join(why)}")
                continue
            self.claim(box, piece, sha(was), False)
            count += 1
            self.note(box, f"{piece} will be replaced; the file there is kept" + "".join(f" ({w})" for w in why))
        return count


def mixes_there(box, look: dict[str, str]) -> bytes | None:
    if "mixes.json" not in look:
        return None
    return box.read(["mixes.json"]).get("mixes.json", b"can't be read")  # which pieces_of then says


def shadow(master: Master, box, out: Path, say=print) -> int:
    """The week beside the live files: what the Mac's own scores say, taken in and built here, and whether his taps in
    its log account for every change. Only reads there. 0: nothing wrong. 1: named. 3: nothing was compared."""
    db, when = master.db, f"{datetime.now():%Y-%m-%d %H:%M} shadow:"
    if master.pieces() and not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'looked'").fetchone():
        say(f"{when} this list was not made by a shadow run, so it isn't the trial list. Nothing was compared")
        return 3
    db.execute("CREATE TABLE IF NOT EXISTS looked (piece TEXT PRIMARY KEY, at INTEGER NOT NULL)")
    looked = dict(db.execute("SELECT piece, at FROM looked").fetchall())
    latest = max(looked.values(), default=None)
    at = int(time.time() * 1000) + box.clock_ahead()
    look = box.look()
    mixes = mixes_there(box, look)
    try:
        rels = pieces_of(look, mixes)
    except ValueError as err:
        say(f"{when} {err}. Nothing was compared")
        return 3
    naming = ("versions.json", "trust.json")  # they say what a score is called on screen
    found = box.read([*rels.values(), *naming])
    if unread := [name for name in naming if name not in found and box.has(name)]:
        say(f"{when} {' and '.join(unread)} on the Mac can't be read. Nothing was compared")
        return 3
    files = {piece: found.get(rel, b"") for piece, rel in rels.items()}
    try:
        (taps, torn), named = taps_in(box.log(), latest), titles(files, *map(found.get, naming), mixes)  # the log after the scores: see below
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
        say(f"{when} the log of the Mac's app, its versions.json, trust.json or mixes.json can't be read ({err!r}). Nothing was compared")
        return 3
    if any(tap["timestamp"] > at - SAVED_MS for tap in taps):  # in the log, and perhaps not yet in the score we read
        say(f"{when} he is changing marks right now. Nothing was compared: run it again later")
        return 3
    out.mkdir(parents=True, exist_ok=True)
    new = edits = his = 0
    wrong, untold, beside = [], [], {}
    of: dict[str, list[dict]] = {}
    for tap in taps if looked else ():
        meant = named.get(tap["title"], set())
        if len(meant) == 1:
            of.setdefault(next(iter(meant)), []).append(tap)
        elif tap["timestamp"] > latest:
            beside[tap["title"]] = beside.get(tap["title"], 0) + 1
    either = {piece for title in beside for piece in named.get(title, ())}  # of these we can't say what he tapped
    if torn:
        untold.append(f"{torn} new lines in the log can't be read: a tap in them looks like a change he didn't tap")
    skipped = []
    for title, count in beside.items():
        if title in named:
            untold.append(f"{count} taps in \"{title}\": it may be {' or '.join(sorted(named[title]))}")
        elif title in BUILT_IN:
            skipped.append(f"{count} taps in \"{title}\", which comes with the app and has no file")
        elif title and FRESH.fullmatch(title):
            skipped.append(f"{count} taps in \"{title}\", which is a made-up tune that is never saved")
        elif title and title.endswith(" (My mix)"):
            skipped.append(f"{count} taps in \"{title}\", which is a mix: the list keeps none")
        else:  # a mark of his may be lost there, and nothing has looked
            untold.append(f"{count} taps in \"{title or '?'}\", which is none of these scores: not judged")
    with master.writing():  # kept only once everything is said: after a run that broke off, the next one says it all again
        for piece, data in files.items():
            try:
                with master.writing():
                    since = [tap for tap in of.get(piece, ()) if tap["timestamp"] > looked.get(piece, latest)]
                    if piece not in master.pieces():
                        master.start(piece, data, "mac")
                        new += 1
                        before = None
                    else:
                        last = db.execute("SELECT notes, marks FROM files WHERE piece = ? AND device = 'mac'", (piece,)).fetchone()
                        edits += master.observe(piece, data, "mac")
                        notes, maps = notes_hash(data), master._maps(piece)  # the notes may have been corrected since
                        before = {(master._carry(piece, last["notes"], key, notes, maps), kind): v for key, kind, v in json.loads(last["marks"])}
                    if looked and piece not in either:
                        untold += [f"{piece}: {what}" for what in differences(data, before, since)]
                    his += len(since)
                    db.execute("INSERT OR REPLACE INTO looked VALUES (?, ?)", (piece, at))
                built = master.build(piece)
                (out / rels[piece]).write_bytes(built)
                if Sheet(built).marks() != Sheet(data).marks() or notes_hash(built) != notes_hash(data):
                    wrong.append(f"{piece}: built differently")
            except ValueError as err:
                wrong.append(f"{piece}: {err}")
        gone = sorted(set(master.pieces()) - set(rels))
        say(f"{when} {len(rels)} scores, {new} new, {edits} edits taken in, {len(wrong)} wrong; "
            f"his log: {his} taps, {len(untold)} not as in the scores" + (f"; gone from the Mac: {', '.join(gone)}" if gone else ""))
        for line in wrong + untold:
            say(f"  {line}")
        for line in skipped:
            say(f"  not compared: {line}")
    return 1 if wrong or untold or gone else 0


def mac(host: str) -> Mac:
    return Mac("mac", Shell(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=10",
                             "-o", "ServerAliveCountMax=3", host, "sh"]))


def only_one(path: Path):
    """Holds a lock for as long as this process lives, so two never work side by side."""
    handle = path.open("a+b")
    if os.name == "nt":
        import msvcrt
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            sys.exit("already running")
    return handle


def log(line: str) -> None:
    """Its log may be on a full disk: no reason to stop bringing his marks over."""
    try:
        print(line, flush=True)
    except OSError:
        pass


class Backup:
    """The copy of the list on the other disk: saved after changes, read back once a night, both by score_backup.py in a
    process of its own. The rounds never wait for it."""

    def __init__(self, db: Path, dest: str | None, say=print):
        self.dest, self.say = dest, say
        self.eye = sqlite3.connect(db)  # its own, or changes that were taken back would count too
        self.command = lambda what: [sys.executable, str(Path(__file__).with_name("score_backup.py")), "--db", str(db), what, str(dest)]
        self.saved = self.was = self.thread = None  # saved, was: the list then, as `state`
        self.good: dict[str, float] = {}  # when each last went well, for the heartbeat
        self.what, self.answer, self.tried = "", "", 0.0
        self.wrong: dict[str, str] = {}
        if not dest:
            self.tell("save", "this list is copied nowhere: score_list_backup belongs in scripts/local_config.json, for the score_master there")

    def tell(self, what: str, line: str) -> None:
        if line and self.wrong.get(what) != line:
            self.say(f"{datetime.now():%Y-%m-%d %H:%M:%S} backup: {line}")
        self.wrong[what] = line

    def stuck(self) -> list[str]:
        return [f"backup: {line}" for line in self.wrong.values() if line]

    def state(self) -> int:
        """Another one after every change to the list, ours or another program's."""
        return self.eye.execute("PRAGMA data_version").fetchone()[0]

    def look(self) -> None:
        """Once a round: what came of the last one, and whether the next is due."""
        if not self.dest:
            return
        now, today = time.time(), datetime.now()
        if self.thread and self.thread.is_alive():
            if now - self.tried > BACKUP_S:
                self.tell(self.what, f"{self.what} is still not done after {BACKUP_S // 60} minutes")
            return
        try:
            state = self.state()
            self.tell("list", "")
        except sqlite3.Error as err:  # this connection can fail when the round's own doesn't
            self.tell("list", f"the list can't be looked at: {err}")
            return
        if self.thread:
            self.thread = None
            if self.what == "save" or state == self.was:  # a check says nothing about what came in meanwhile
                self.tell(self.what, self.answer and f"{self.what} failed: {self.answer}")
                if not self.answer:
                    self.good[self.what] = now
                    self.saved = self.was  # after a check too: nothing changed since that save
        if 0 <= now - self.tried < BACKUP_S:  # before it: the clock was put back
            return
        if state != self.saved:
            self.start("save", state)
        elif datetime.fromtimestamp(self.good.get("check", 0)).date() != today.date() and today.hour >= CHECK_HOUR:
            self.start("check", state)

    def start(self, what: str, state: int) -> None:
        self.what, self.was, self.tried = what, state, time.time()
        self.thread = threading.Thread(target=self.work, args=(self.command(what),), daemon=True)
        self.thread.start()

    def work(self, command: list[str]) -> None:
        try:
            r = subprocess.run(command, capture_output=True, text=True, errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.answer = "" if r.returncode == 0 else (r.stdout + r.stderr).strip()[-300:] or f"exit code {r.returncode}"
        except Exception as err:  # whatever broke it off, it must never count as gone well
            self.answer = str(err) or repr(err)


def write_beat(path: Path, beat: dict) -> None:
    """What a watcher outside this process looks at: always a whole one. Never a reason to stop: a stale one says it all."""
    tmp = path.with_name(f"{path.name}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            f.write(json.dumps(beat))
        os.replace(tmp, path)
    except OSError as err:
        log(f"{datetime.now():%Y-%m-%d %H:%M:%S} the heartbeat can't be written: {err}")
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=localcfg.get("score_master", "MIDITUTOR_SCORE_MASTER"))
    sub = ap.add_subparsers(dest="what", required=True)
    sub.add_parser("run")
    sub.add_parser("once")
    over = sub.add_parser("take-over")
    over.add_argument("box", choices=["mac", "pc", "library", "tablet"])
    over.add_argument("--anyway", action="append", default=[], metavar="PIECE")
    sub.add_parser("shadow").add_argument("out", type=Path)
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(errors="backslashreplace")  # no name of a piece may stop it
    host, library = localcfg.get("pinocchio_host", "PINOCCHIO_HOST"), localcfg.get("library", "MIDITUTOR_LIBRARY")
    if args.db is None or not host or not library:
        ap.error("score_master (or --db), pinocchio_host and library belong in scripts/local_config.json")
    db = Path(args.db)
    real = localcfg.get("score_master", "MIDITUTOR_SCORE_MASTER")
    if args.what == "shadow" and real and Path(real).resolve() == db.resolve():
        sys.exit("REFUSED: that is the real list, and a trial run writes into its list: give --db one of its own")
    _lock = only_one(db.with_suffix(".lock"))
    try:
        master = Master(db, new=args.what == "shadow" and not db.exists())
        if args.what != "shadow" and not master.pieces():
            raise ValueError(f"there is nothing in the list at {db}: start it with score_master.py import")
    except ValueError as err:
        sys.exit(f"REFUSED: {err}")
    if args.what == "shadow":
        try:
            return shadow(master, mac(host), args.out)
        except Away as err:
            print(f"{datetime.now():%Y-%m-%d %H:%M} shadow: the Mac doesn't answer ({err}). Nothing was compared")
            return 3
    token = Path(os.environ.get("APPDATA", "")) / "MidiTutor" / "api-token"
    boxes = [mac(host), Folder("pc", Path.home() / "MidiTutor Pieces", token=token), Folder("library", Path(library), read_only=True)]
    if tablet := localcfg.get("tablet_box", "MIDITUTOR_TABLET_BOX"):
        boxes.append(Tablet("tablet", Path(tablet)))
    sync = Sync(master, boxes, log)
    if args.what == "take-over":
        if args.box not in (b.name for b in boxes):
            ap.error("no tablet_box in scripts/local_config.json")
        sync.take_over(args.box, tuple(args.anyway))
        return 0
    backup = None
    if args.what == "run":  # only the real list goes to its copy, never one given with --db to try something
        ours = real and Path(real).resolve() == db.resolve()
        backup = Backup(db.resolve(), localcfg.get("score_list_backup", "MIDITUTOR_SCORE_LIST_BACKUP") if ours else None, log)
    started, reached_at = time.time(), {}  # `started`: a box not reached yet is only news some time after it
    while True:
        began = time.time()
        reached = sync.round()
        reached_at |= {name: began for name, ok in reached.items() if ok}
        if backup:
            backup.look()
        stuck = sync.stuck() + (backup.stuck() if backup else [])
        write_beat(db.with_suffix(".beat.json"), {"started": started, "at": time.time(), "reached": reached_at, "stuck": stuck, "waiting": sync.waiting(),
                                                  "backup": backup.good if backup else {}})
        if args.what == "once":
            return 0 if all(reached.values()) else 1
        time.sleep(max(0.5, ROUND_S - (time.time() - began)))


if __name__ == "__main__":
    sys.exit(main())
