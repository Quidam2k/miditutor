"""Copy repaired library scores to a box's Pieces folder, only where nothing newer would be lost (#8380).

A repair keeps the score it started from as <slug>.pre-<tag>.musicxml in the library. For each one, the
copy on the box must still match that backup byte for byte; a copy that differs (he may have added
fingering since) is skipped and listed. The box's own copy is kept beside it first, under the same
backup name, and every copy is read back after it lands. The piece's Review layout goes (and comes
back) with it: one made from another version of the score reads as "not lined up".

    .venv/Scripts/python.exe scripts/push_repair.py TAG --to pinocchio|solace|DIR [--go | --undo]
Without --go it only says what it would do. --undo puts the backups back, where the repair is still
untouched. Exit 0 = all pushed (or already there), 3 = some skipped, 1 = error.
Then relaunch the app if it has one of these open. On the Mac only md5, cp and scp run (never
git/python3/cc: they pop a dialog).
"""
from __future__ import annotations

import argparse
import hashlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import localcfg  # noqa: E402

REMOTE_DIR = "MidiTutor Pieces"


def md5(path: Path) -> str | None:
    return hashlib.md5(path.read_bytes()).hexdigest() if path.is_file() else None


class Folder:
    def __init__(self, folder: Path, base: str | None = None):
        self.folder = folder
        self.base = base

    def md5(self, name: str) -> str | None:
        return md5(self.folder / name)

    def keep(self, name: str, backup: str) -> None:
        shutil.copy2(self.folder / name, self.folder / backup)

    def put(self, source: Path, name: str) -> None:
        shutil.copy2(source, self.folder / name)


class Mac:
    """The piano Mac over ssh."""

    base = "mac-base"

    def __init__(self, host: str):
        self.host = host

    def _ssh(self, command: str) -> str:
        return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", self.host,
                               f'cd "$HOME/{REMOTE_DIR}" && {command}'],
                              capture_output=True, text=True, check=True).stdout.strip()

    def md5(self, name: str) -> str | None:
        q = shlex.quote(name)
        return self._ssh(f"if [ -f {q} ]; then /sbin/md5 -q {q}; fi") or None

    def keep(self, name: str, backup: str) -> None:
        self._ssh(f"cp -p {shlex.quote(name)} {shlex.quote(backup)}")

    def put(self, source: Path, name: str) -> None:
        subprocess.run(["scp", "-p", "-q", "-o", "BatchMode=yes", str(source), f"{self.host}:{REMOTE_DIR}/{name}"],
                       check=True)


def plan(library: Path, tag: str, box, undo: bool = False) -> list[tuple[str, str]]:
    """[(name, what)]: push, there (already done), or skip: <why>."""
    out = []
    for backup in sorted(library.glob(f"*.pre-{tag}.musicxml")):
        name = backup.name.replace(f".pre-{tag}.", ".")
        old, new = md5(backup), md5(library / name)
        if undo:
            old, new = new, old
        now = box.md5(name)
        if now == new:
            what = "there"
        elif now is None:
            what = "skip: not on that box"
        elif now != old:
            what = "skip: that box's copy has changed since the repair was made"
        else:
            what = "push"
        out.append((name, what))
    return out


def remember(library: Path, box, source: Path, replaced: Path, name: str) -> None:
    """What the box has now (#8535): Review and sync_pieces.sh take any other copy there for his own changes."""
    if box.base:
        base = library / "review" / box.base
        (base / "sent").mkdir(parents=True, exist_ok=True)
        # The Mac app can still have the one it replaced open: Review knows those notes were ours.
        shutil.copyfile(replaced, base / "sent" / f"{Path(name).stem}.{md5(replaced)[:8]}.musicxml")
        shutil.copyfile(source, base / name)


def push(library: Path, tag: str, box, undo: bool = False) -> int:
    if (library / "master").is_dir():
        raise SystemExit("The scores are built from the list now (#8543): use score_master.py get and put.")
    skipped = 0
    for name, what in plan(library, tag, box, undo):
        if what == "push":
            backup = name.replace(".musicxml", f".pre-{tag}.musicxml")
            source, replaced = library / (backup if undo else name), library / (name if undo else backup)
            if not undo:
                box.keep(name, backup)
            box.put(source, name)
            if box.md5(name) != md5(source):
                raise SystemExit(f"{name}: the copy that landed does not match; {backup} on that box has the old one")
            remember(library, box, source, replaced, name)
            layout = f"review/{name.replace('.musicxml', '.layout.json')}"
            kept = f"{layout}.pre-{tag}"
            if undo and box.md5(kept):
                box.keep(kept, layout)
            elif not undo and box.md5(layout) and (library / layout).is_file():
                box.keep(layout, kept)
                box.put(library / layout, layout)
            what = "put back" if undo else "pushed"
        skipped += what.startswith("skip")
        print(f"{name}: {what}")
    return 3 if skipped else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag")
    ap.add_argument("--to", required=True)
    ap.add_argument("--library", type=Path, default=None)
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--undo", action="store_true")
    args = ap.parse_args(argv)
    library = args.library or Path(localcfg.get("library", "MIDITUTOR_LIBRARY"))
    if args.to == "pinocchio":
        box = Mac(localcfg.get("pinocchio_host", "PINOCCHIO_HOST"))
    else:
        folder = Path.home() / REMOTE_DIR if args.to == "solace" else Path(args.to)
        if not folder.is_dir():
            ap.error(f"no such folder: {folder}")
        box = Folder(folder, "solace-base" if args.to == "solace" else None)
    if args.go or args.undo:
        return push(library, args.tag, box, args.undo)
    rows = plan(library, args.tag, box)
    for name, what in rows:
        print(f"{name}: {'would push' if what == 'push' else what}")
    return 3 if any(w.startswith("skip") for _, w in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
