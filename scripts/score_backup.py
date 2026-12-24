"""#8543: the list of his fingers and ties as plain text in a private git repo, and the way back from that alone.

    score_backup.py [--db FILE] save DEST [--fewer]   write what changed into DEST, commit only that, push. Refused when
                                                   the copy has steps this list lacks; --fewer: yes, an older one was put back
    score_backup.py [--db FILE] check DEST         fetch what was pushed (the other disk), put it back into a scratch file
                                                   and compare with the list now. Not for a repo at GitHub
    score_backup.py restore DEST NEW.db            a new list file from DEST; never over one that is there, unless it is
                                                   empty (0 bytes)

One line per edit, so git keeps every step; the notes of each version as an ordinary score. sums.json is written
last: a copy cut off halfway, or changed by hand, is refused. Never copy the .db file itself while it is in use.
DEST is a folder of its own inside the repo. The push takes along whatever else is committed on that branch.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import localcfg  # noqa: E402
from backup_review import git, keep, repo_of  # noqa: E402
from score_master import Master  # noqa: E402

TABLES = ("masters", "versions", "heads", "maps", "edits", "files", "refused", "placed", "arrived", "held", "found")
ATTRIBUTES = b"* -text\n"  # git must hand back the very bytes: a score is known by its sum


def as_files(master: Master) -> dict[str, bytes]:
    """The whole list at one moment: name in DEST -> bytes."""
    out = {".gitattributes": ATTRIBUTES}
    with master.reading():
        for table in TABLES:
            lines = []
            for row in master.db.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                row = dict(row)
                if table == "versions":
                    data = row.pop("data")
                    # Named by its sum, not by the piece: a piece's name need not be a good file name everywhere.
                    row["file"] = f"scores/{hashlib.sha256(data).hexdigest()}.musicxml"
                    out[row["file"]] = data
                lines.append(json.dumps(row) + "\n")
            out[f"{table}.jsonl"] = "".join(lines).encode()
    return out


def own_folder(dest: Path) -> None:
    """Raises ValueError unless everything in DEST is ours to write over, commit and push."""
    ours = {".gitattributes", "scores", "sums.json", *(f"{t}.jsonl" for t in TABLES)}
    if dest.exists() and repo_of(dest).samefile(dest) or dest.is_dir() and {p.name for p in dest.iterdir()} - ours:
        raise ValueError(f"{dest} is not a folder of its own for this list")
    repo_of(dest)


def when(row: dict) -> int:
    return int(row.get("at", 0))  # an edit has none: it is never replaced


def lacks(master: Master, dest: Path) -> int:
    """How many steps the copy has that the list has not: edits, versions of the notes, repairs from one version to
    another (also back to an earlier one), marks placed by us. A line of these only ever gives way to a later one with the
    same key, so then this is not the list it was."""
    count = 0
    for table, key in (("edits", ("id",)), ("versions", ("piece", "notes")), ("maps", ("piece", "old", "new")), ("found", ("edit",))):
        now = {tuple(r[k] for k in key): when(r) for r in map(dict, master.db.execute(f"SELECT * FROM {table}"))}
        copy, there = dest / f"{table}.jsonl", {}
        for line in copy.read_text(encoding="utf-8", errors="replace").splitlines() if copy.is_file() else ():
            try:
                row = json.loads(line)
                there[tuple(row[k] for k in key)] = when(row)
            except (ValueError, KeyError, TypeError):  # a save that was cut off: the rest of it says enough, and this one makes it whole
                pass
        count += sum(at > now.get(one, -1) for one, at in there.items())
    return count


def pushed(dest: Path, to: Path) -> Path:
    """DEST as it is where it was pushed to, unpacked in `to`: what is on this disk says nothing about that one."""
    repo = repo_of(dest)
    branch = git(repo, "rev-parse", "--abbrev-ref", "@{u}").stdout.strip()
    remote, _, name = branch.partition("/")
    url = git(repo, "remote", "get-url", remote).stdout.strip() if name else ""
    if not url:
        raise ValueError(f"{repo} is pushed nowhere")
    rel = dest.relative_to(repo).as_posix()
    got = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", f"--remote={url}", name, "--", rel], capture_output=True)
    if got.returncode:
        raise ValueError(f"the copy at {url} can't be read: {got.stderr.decode(errors='replace').strip()[-300:]}")
    with tarfile.open(fileobj=io.BytesIO(got.stdout)) as tar:
        tar.extractall(to, filter="data")
    return to / rel


def write(files: dict[str, bytes], dest: Path) -> int:
    sums = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    files = files | {"sums.json": (json.dumps(sums, indent=0, sort_keys=True) + "\n").encode()}
    changed = 0
    for name, data in files.items():
        path = dest / name
        if path.is_file() and path.read_bytes() == data:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        changed += 1
    return changed


def free(new: Path) -> None:
    """Raises FileExistsError unless there is nothing at `new`, or an empty file: what a full disk leaves."""
    if new.exists() and (not new.is_file() or new.stat().st_size):
        raise FileExistsError(f"there is a file at {new}. Nothing was done: rename it first (and {new.name}-journal, if that is there), then "
                              "do this again")


def restore(dest: Path, new: Path) -> Master:
    """Raises ValueError when anything in DEST isn't as it was written. `new` is as it was until all of it is in."""
    sums = json.loads((dest / "sums.json").read_bytes())
    files = {}
    for name, was in sums.items():
        path = dest / name
        files[name] = path.read_bytes() if path.is_file() else b""
        if hashlib.sha256(files[name]).hexdigest() != was:
            raise ValueError(f"{name} is not as it was saved: take another commit of this folder")
    if missing := {f"{t}.jsonl" for t in TABLES} - sums.keys():
        raise ValueError(f"not a whole copy: no {', '.join(sorted(missing))}")
    free(new)
    tmp = new.with_name(f".{new.name}.{uuid.uuid4().hex[:8]}.tmp")  # half a list would pass for one
    try:
        master = Master(tmp, new=True)
        try:
            with master.writing():
                for table in TABLES:
                    master.db.execute(f"DELETE FROM {table}")
                    for line in files[f"{table}.jsonl"].decode().splitlines():
                        row = json.loads(line)
                        if table == "versions":
                            row["data"] = files[row.pop("file")]
                        master.db.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
            master.renew()  # numbers given out after this copy was made mean nothing any more
        finally:
            master.db.close()
        free(new)
        journal = new.with_name(f"{new.name}-journal")
        if journal.exists():  # of a write that was killed: sqlite would put its old pages into this list
            os.replace(journal, f"{journal}.{uuid.uuid4().hex[:8]}.old")
        os.replace(tmp, new)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
    return Master(new)


def check(master: Master, dest: Path) -> list[str]:
    """What a restore from DEST would lack. Whatever came in after the last save is named too, but not each score handed
    over since: a restore looks at those afresh."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        back = restore(dest, Path(tmp) / "list.db")
        try:
            wrong = [f"{p}: not in the copy" for p in sorted(set(master.pieces()) - set(back.pieces()))]
            for piece in back.pieces():
                if master.build(piece) != back.build(piece):
                    wrong.append(f"{piece}: another score")
            now, then = as_files(master), as_files(back)
            return wrong + [f"{n}: differs" for n in now if n not in ("masters.jsonl", "placed.jsonl") and now[n] != then.get(n)]
        finally:
            back.db.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=localcfg.get("score_master", "MIDITUTOR_SCORE_MASTER"))
    sub = ap.add_subparsers(dest="what", required=True)
    for name in ("save", "check", "restore"):
        p = sub.add_parser(name)
        p.add_argument("dest", type=Path)
        if name == "restore":
            p.add_argument("new", type=Path)
        if name == "save":
            p.add_argument("--fewer", action="store_true")
    a = ap.parse_args(argv)
    dest = a.dest.resolve()
    try:
        if a.what == "restore":
            master = restore(dest, a.new)
            edits = master.db.execute("SELECT count(*) FROM edits").fetchone()[0]
            print(f"{a.new}: {len(master.pieces())} pieces, {edits} edits, with a new id")
            return 0
        if a.db is None or not Path(a.db).is_file():
            ap.error("no list: --db, or score_master in scripts/local_config.json")
        master = Master(a.db)
        if a.what == "check":
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as far:
                wrong = check(master, pushed(dest, Path(far)))
            print("\n".join(wrong) or f"a restore gives the same {len(master.pieces())} scores")
            return 1 if wrong else 0
        own_folder(dest)  # before anything is written there
        if (n := lacks(master, dest)) and not a.fewer:
            raise ValueError(f"the copy has {n} edit(s), corrections or placed marks this list lacks, so it was left as it is. Is this the right list?")
        done = keep(dest, write(as_files(master), dest), "miditutor score list")
        done["ok"] = done["ok"] and done["pushed"] is not False  # only on this disk is no backup
        print(json.dumps(done))
        return 0 if done["ok"] else 1
    except (ValueError, OSError, sqlite3.Error) as err:
        print(f"REFUSED: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
