#!/usr/bin/env python3
"""Deliver a new piece: the only way to say it is ready (#8789).

    deliver_piece.py <slug> go|check|undo [--score FILE] [--pages FILE ...] [--no-scan WHY]
    deliver_piece.py --overlay-state NAME.musicxml ...      (sync_pieces.sh asks this)

DELIVERED is printed only once the library his MidiTutor Review window reads has the score AND an exact,
current overlay over his scan. Copies to Solace's pieces folder, Athena and the Mac are extra: rerun `go`
for one that was refused (the Mac waits for pinocchio_state.sh's gate). Batch: one call per piece.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))
import localcfg

LIBRARY = Path(localcfg.get(
    "library", "MIDITUTOR_LIBRARY", str(Path.home() / "piano" / "library")
)).expanduser().resolve()
PIANO_ROOT = Path(localcfg.get(
    "piano_root", "MIDITUTOR_PIANO_ROOT", str(LIBRARY.parent)
)).expanduser().resolve()

DEFAULT_NOTE = (
    "typed from your scanned page and checked by a second reader; "
    "not yet checked by you"
)
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]


def fail(why):
    sys.exit(f"NOT DELIVERED: {why}")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def md5(data):
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def read_object(data, description):
    if data is None:
        return {}
    value = json.loads(data.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{description} is not a JSON object")
    return value


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def safe_relative(rel):
    if not isinstance(rel, str) or not rel or "\\" in rel or ":" in rel:
        return False
    path = PurePosixPath(rel)
    return not path.is_absolute() and ".." not in path.parts and bool(path.parts)


def scan_pages(library, slug):
    folder = Path(library) / "pages" / slug
    return sorted(p for p in folder.glob("*.png") if p.is_file())


def overlay_problem(library, name) -> str | None:
    library = Path(library)
    slug = Path(name).stem
    layout = library / "review" / f"{slug}.layout.json"
    if not layout.is_file():
        return "missing layout"
    try:
        info = json.loads(layout.read_text(encoding="utf-8"))
        if not isinstance(info, dict) or info.get("version") != 1:
            return "unsupported layout version"
        if info.get("score_sha256") != sha256((library / name).read_bytes()):
            return "stale layout (score sha256 differs)"
        if info.get("match") != "exact":
            return f"layout match is {info.get('match')!r}, expected exact"
        systems = info.get("systems")
        if not isinstance(systems, list) or not systems:
            return "layout has no systems"
        for index, system in enumerate(systems, 1):
            crop = system.get("crop") if isinstance(system, dict) else None
            # The same rule Review holds a crop to.
            if not (safe_relative(crop) and crop.startswith(f"review-pages/{slug}/") and crop.endswith(".jpg")):
                return f"missing or invalid crop for system {index}"
            path = library / crop
            if not path.is_file() or path.stat().st_size == 0:
                return f"missing or empty crop: {crop}"
    except (OSError, ValueError) as exc:
        return f"cannot verify layout: {exc}"
    return None


def overlay_states(names):
    for name in names:
        try:
            if not scan_pages(LIBRARY, Path(name).stem):
                state = "no-scan"
            else:
                state = "no-overlay" if overlay_problem(LIBRARY, name) else "ok"
        except (OSError, ValueError):
            state = "no-overlay"
        print(f"{state}\t{name}")


def score_title(data, slug):
    try:
        root = ET.fromstring(data)
        for tag in ("work-title", "movement-title"):
            element = root.find(f".//{{*}}{tag}")
            if element is not None:
                title = "".join(element.itertext()).strip()
                if title:
                    return title
    except (ET.ParseError, LookupError, ValueError):
        pass
    return slug


class Local:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.location = str(self.root)

    def read(self, rel):
        try:
            return (self.root / rel).read_bytes()
        except FileNotFoundError:
            return None

    def state(self, rel, data):
        existing = self.read(rel)
        if existing is None:
            return "absent"
        return "same" if existing == data else "different"

    def write(self, rel, data):
        atomic_write(self.root / rel, data)

    def remove(self, rel):
        (self.root / rel).unlink(missing_ok=True)

    def rmdir(self, rel):
        path = self.root / rel
        try:
            path.rmdir()
        except FileNotFoundError:
            pass
        except OSError:
            if not path.is_dir() or not any(path.iterdir()):
                raise


class Mac:
    def __init__(self, host, folder):
        self.host = host
        self.folder = folder.rstrip("/")
        if not safe_relative(self.folder):
            raise ValueError("PIECES_DEST must be relative to the Mac home")
        self.location = f"{host}:{self.folder}"
        self.writing = False

    def gate(self):
        result = subprocess.run(
            ["C:/Program Files/Git/bin/bash.exe", str(SCRIPTS / "pinocchio_state.sh")],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        if result.returncode:
            raise RuntimeError("gate closed, run go again later")

    def before_write(self):
        if not self.writing:
            self.gate()
            self.writing = True

    def path(self, rel):
        folder = re.sub(r'([\\$`"])', r"\\\1", self.folder)
        return f'"$HOME/{folder}/"' + shlex.quote(rel)

    def ssh(self, command, allow_one=False):
        result = subprocess.run(
            ["ssh", *SSH_OPTIONS, self.host, command],
            stdin=subprocess.DEVNULL, capture_output=True,
        )
        if result.returncode == 1 and allow_one:
            return None
        if result.returncode:
            why = result.stderr.decode(errors="replace").strip()
            raise RuntimeError(why or f"ssh exited {result.returncode}")
        return result.stdout

    def exists(self, rel):
        return self.ssh(f"test -f {self.path(rel)}", allow_one=True) is not None

    def read(self, rel):
        if not self.exists(rel):
            return None
        return self.ssh(f"cat {self.path(rel)}")

    def digest(self, rel):
        return self.ssh(f"/sbin/md5 -q {self.path(rel)}").decode().strip().lower()

    def state(self, rel, data):
        if not self.exists(rel):
            return "absent"
        return "same" if self.digest(rel) == md5(data) else "different"

    def write(self, rel, data):
        self.before_write()
        parent = PurePosixPath(rel).parent.as_posix()
        self.ssh(f"mkdir -p {self.path(parent)}")
        tmp = rel + ".tmp"
        try:
            with tempfile.TemporaryDirectory() as directory:
                src = Path(directory) / "upload"
                src.write_bytes(data)
                result = subprocess.run(
                    ["scp", "-q", *SSH_OPTIONS, str(src),
                     f"{self.host}:{self.folder}/{tmp}"],
                    stdin=subprocess.DEVNULL, capture_output=True,
                )
                if result.returncode:
                    why = result.stderr.decode(errors="replace").strip()
                    raise RuntimeError(why or f"scp exited {result.returncode}")
            if self.digest(tmp) != md5(data):
                raise RuntimeError(f"upload md5 mismatch: {rel}")
            self.ssh(f"mv {self.path(tmp)} {self.path(rel)}")
        except BaseException:
            try:
                self.ssh(f"rm -f {self.path(tmp)}")
            except (OSError, RuntimeError):
                pass
            raise

    def remove(self, rel):
        self.before_write()
        self.ssh(f"rm -f {self.path(rel)}")

    def rmdir(self, rel):
        self.before_write()
        self.ssh(f"rmdir {self.path(rel)}", allow_one=True)


def other_places():
    solace = os.environ.get("SOLACE_PIECES", str(Path.home() / "MidiTutor Pieces"))
    if solace:
        yield "Solace", Local(solace)

    athena = os.environ.get("ATHENA_PIECES")
    if athena is None:
        tutor = localcfg.get("athena_tutor")
        if tutor:
            folder = Path(tutor).expanduser() / "pieces"
            if folder.is_dir():
                athena = str(folder)
    if athena:
        yield "Athena", Local(athena)

    host = os.environ.get("PINOCCHIO_HOST")
    if host is None:
        host = localcfg.get("pinocchio_host")
    if host:
        yield "Mac", Mac(host, os.environ.get("PIECES_DEST") or "MidiTutor Pieces")


class UndoLog:
    def __init__(self, slug):
        self.path = PIANO_ROOT / "delivery-undo" / f"{slug}.json"
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            data = None
        self.records = read_object(data, str(self.path))

    def save(self):
        if self.records:
            atomic_write(self.path, json_bytes(self.records))
        else:
            self.path.unlink(missing_ok=True)

    def record(self, label, place, score_hash):
        record = self.records.get(label)
        if record is None:
            return {
                "location": place.location,
                "score_sha256": score_hash,
                "files": {},
                "trust": False,
            }
        if record["location"] != place.location:
            raise RuntimeError("destination differs from the undo record")
        if record["score_sha256"] != score_hash:
            raise RuntimeError("score differs from the undo record")
        return record

    def remember(self, label, record):
        self.records[label] = record
        self.save()


def review_files(library, slug):
    folder = library / "review-pages" / slug
    files = {
        path.relative_to(library).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*")) if path.is_file()
    }
    rel = f"review/{slug}.layout.json"
    files[rel] = (library / rel).read_bytes()
    return files


def build_layout(slug, score, pages):
    name = f"{slug}.musicxml"
    python = REPO / ".venv" / "Scripts" / "python.exe"
    with tempfile.TemporaryDirectory(prefix="deliver-piece-") as directory:
        staging = Path(directory)
        (staging / name).write_bytes(score)
        folder = staging / "pages" / slug
        folder.mkdir(parents=True)
        for filename, data in pages.items():
            (folder / filename).write_bytes(data)
        result = subprocess.run(
            [str(python) if python.is_file() else sys.executable,
             str(SCRIPTS / "review_layout.py"), "--library", str(staging), slug],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace",
        )
        problem = overlay_problem(staging, name)
        if problem or result.returncode:
            why = problem or f"review_layout.py exited {result.returncode}"
            tail = "\n".join(result.stdout.splitlines()[-8:])
            fail(f"{why}\n{tail}" if tail else why)
        return review_files(staging, slug)


def get_pages(args):
    existing = {p.name: p.read_bytes() for p in scan_pages(LIBRARY, args.slug)}
    if args.pages:
        supplied = {
            f"{number:02d}.png": path.read_bytes()
            for number, path in enumerate(args.pages, 1)
        }
        if existing and existing != supplied:
            fail("different scan pages already exist in the library")
        pages = supplied
    else:
        pages = existing
    if pages and args.no_scan is not None:
        fail("--no-scan cannot be used when scan pages are present")
    if not pages and not args.no_scan:
        fail("no scan pages")
    return pages, not existing


def trust_entry(args):
    note = args.note if args.note is not None else DEFAULT_NOTE
    if args.no_scan:
        note = f"no scan: {args.no_scan}"
        if args.note:
            note += f"; {args.note}"
    return {
        "note": note,
        "source": args.source if args.source is not None else "hand_transcription",
        "status": "unverified",
    }


def install(label, place, name, score, files, entry, log):
    score_state = place.state(name, score)
    if score_state == "different":
        raise RuntimeError("different score already there, left alone")

    record = log.record(label, place, sha256(score))
    for rel, data in files.items():
        state = place.state(rel, data)
        if rel == name and state == "different":
            raise RuntimeError("score changed during delivery, left alone")
        if state != "same":
            place.write(rel, data)
            if state == "absent" or rel in record["files"]:
                record["files"][rel] = sha256(data)
                log.remember(label, record)

        if rel == name and isinstance(place, Mac):
            if place.digest(name) != md5(score):
                raise RuntimeError("score md5 mismatch after copy")
            base = f"review/mac-base/{name}"
            library = Local(LIBRARY)
            base_state = library.state(base, score)
            if base_state != "same":
                base_record = log.record("Library", library, sha256(score))
                library.write(base, score)
                if base_state == "absent" or base in base_record["files"]:
                    base_record["files"][base] = sha256(score)
                    log.remember("Library", base_record)

    raw = place.read("trust.json")
    trust = read_object(raw, f"{label} trust.json")
    if name not in trust:
        trust[name] = entry
        raw = json_bytes(trust)
        place.write("trust.json", raw)
        record["trust"] = entry
        log.remember(label, record)

    if isinstance(place, Mac):
        for rel, data in [*files.items(), ("trust.json", raw)]:
            if place.digest(rel) != md5(data):
                raise RuntimeError(f"read-back md5 mismatch: {rel}")
    return score_state


def prove(slug, expected, no_scan):
    name = f"{slug}.musicxml"
    library = Local(LIBRARY)
    score = library.read(name)
    if score is None:
        fail(f"missing score: {name}")
    if score != expected:
        fail("library score differs from source")

    pages = scan_pages(LIBRARY, slug)
    if pages and no_scan is not None:
        fail("--no-scan cannot be used when scan pages are present")
    if not pages and not no_scan:
        fail("no scan pages")

    layout = LIBRARY / "review" / f"{slug}.layout.json"
    count = 0
    if pages:
        problem = overlay_problem(LIBRARY, name)
        if problem:
            fail(problem)
        count = len(json.loads(layout.read_text(encoding="utf-8"))["systems"])

    trust = read_object(library.read("trust.json"), "library trust.json")
    if name not in trust:
        fail(f"no trust entry for {name}")

    print(f"Score sha256: {sha256(score)[:12]}")
    if pages:
        print(f"Layout: {layout.resolve()}")
        print(f"Crops: {count}")
    else:
        print("No scan to compare. Crops: 0")
    return trust[name]


def delivered(title, slug, no_scan):
    print(f"DELIVERED: {title} ({slug})")
    print(f'Check it: on Solace open "MidiTutor Review" (desktop icon), '
          f'type "{title}" in "Find a piece", open it;')
    if no_scan:
        print("there is no scan to compare.")
    else:
        print("the overlay (our notes over your scan) is on; "
              "the Overlay button or O turns it off and on.")


def go(args):
    slug = args.slug
    name = f"{slug}.musicxml"
    source = args.score or LIBRARY / name
    if not source.is_file():
        fail(f"missing score: {source}")
    score = source.read_bytes()
    title = score_title(score, slug)
    library = Local(LIBRARY)
    current = library.state(name, score)
    if current == "different":
        fail("different library score already exists; new pieces only")

    pages, new_pages = get_pages(args)
    review = {}
    if pages and (new_pages or current != "same" or overlay_problem(LIBRARY, name)):
        review = build_layout(slug, score, pages)

    log = UndoLog(slug)
    files = {}
    if new_pages:
        files.update({f"pages/{slug}/{p}": data for p, data in pages.items()})
    files[name] = score
    files.update(review)
    install("Library", library, name, score, files, trust_entry(args), log)
    entry = prove(slug, score, args.no_scan)

    for label, place in other_places():
        try:
            copies = {name: score}
            if isinstance(place, Mac) and pages:
                copies.update(review_files(LIBRARY, slug))
            state = install(label, place, name, score, copies, entry, log)
            print(f"{label}: {'already there' if state == 'same' else 'sent'}")
        except Exception as exc:
            print(f"{label}: NOT sent: {exc}")

    delivered(title, slug, args.no_scan)


def check(args):
    slug = args.slug
    name = f"{slug}.musicxml"
    score = Local(LIBRARY).read(name)
    if score is None:
        fail(f"missing score: {name}")
    prove(slug, score, args.no_scan)
    for label, place in other_places():
        try:
            state = place.state(name, score)  # reading needs no gate
        except Exception:
            state = "unreachable"
        print(f"{label}: {state}")
    delivered(score_title(score, slug), slug, args.no_scan)


def undo_place(place, record, slug):
    name = f"{slug}.musicxml"
    if record["location"] != place.location:
        raise RuntimeError("destination differs from the undo record")
    files = record["files"]
    prefixes = (f"pages/{slug}/", f"review-pages/{slug}/")
    allowed = {name, f"review/{slug}.layout.json", f"review/mac-base/{name}"}
    for rel in files:
        if not safe_relative(rel) or not (rel in allowed or rel.startswith(prefixes)):
            raise RuntimeError(f"invalid undo path: {rel}")

    # Anything of ours changed since (fingering, a redone layout, his check) keeps the whole place.
    for rel, digest in {name: record["score_sha256"], **files}.items():
        data = place.read(rel)
        if data is not None and sha256(data) != digest:
            raise RuntimeError(f"{rel} changed since delivery, leaving this whole place alone")

    if record["trust"]:
        trust = read_object(place.read("trust.json"), "trust.json")
        if name in trust:
            if trust[name] != record["trust"]:
                raise RuntimeError("trust entry changed since delivery, leaving this whole place alone")
            del trust[name]
            place.write("trust.json", json_bytes(trust))

    for rel in files:
        if rel != name:
            place.remove(rel)
    for prefix in prefixes:
        if any(rel.startswith(prefix) for rel in files):
            place.rmdir(prefix.rstrip("/"))
    if name in files:
        place.remove(name)


def undo(args):
    log = UndoLog(args.slug)
    if not log.records:
        fail(f"no undo record for {args.slug}")
    places = {"Library": Local(LIBRARY), **dict(other_places())}
    for label, record in list(log.records.items()):
        place = places.get(label)
        if place is None:
            print(f"{label}: NOT undone: destination not configured")
            continue
        try:
            undo_place(place, record, args.slug)
        except Exception as exc:
            print(f"{label}: NOT undone: {exc}")
            continue
        del log.records[label]
        log.save()
        print(f"{label}: undone")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        fail(message)


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("slug", nargs="?", metavar="SLUG")
    parser.add_argument("action", nargs="?", choices=("go", "check", "undo"))
    parser.add_argument("--score", type=Path, metavar="FILE")
    parser.add_argument("--pages", type=Path, nargs="+", metavar="FILE")
    parser.add_argument("--no-scan", metavar="WHY")
    parser.add_argument("--note", metavar="TEXT")
    parser.add_argument("--source", metavar="TEXT")
    parser.add_argument("--overlay-state", nargs="+", metavar="NAME")
    args = parser.parse_args()

    if args.overlay_state is not None:
        overlay_states(args.overlay_state)
        return

    if not args.slug or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.slug):
        fail("SLUG must match [a-z0-9][a-z0-9-]*")
    if not args.action:
        fail("ACTION must be go, check or undo")
    if args.no_scan is not None:
        args.no_scan = args.no_scan.strip()
        if not args.no_scan:
            fail("--no-scan requires a reason")

    {"go": go, "check": check, "undo": undo}[args.action](args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError,
            subprocess.SubprocessError) as exc:
        fail(exc)
