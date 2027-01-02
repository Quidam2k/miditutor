"""#6294: the tutor on Athena (for the Akai, which has no sound of its own), in one folder on
its shared drive (athena_tutor in scripts/local_config.json).

    npx electron-forge package
    .venv/Scripts/python.exe scripts/deploy_athena.py stage <folder>     build it here: app, pianos, scores, copy.json
    .venv/Scripts/python.exe scripts/deploy_athena.py push <folder>      copy it to Athena's drive (nothing opens there)
    .venv/Scripts/python.exe scripts/deploy_athena.py ready <folder>     leave the app beside his for the Update button (#9100)
    .venv/Scripts/python.exe scripts/deploy_athena.py back               the version before, again
    .venv/Scripts/python.exe scripts/deploy_athena.py sync               keep Athena's scores current, carry his flags home

Push copies beside the folders in use and then swaps
them, so a copy cut short changes nothing; app.old and pieces.old are the version before. It refuses while the tutor
is open there. data/ (his practice log, settings and place) is never touched. Undo it all: delete the folder.
The piano recordings come from scripts/build_pianos.py (piano_packs in scripts/local_config.json).

#9039: sync is safe while the tutor is open there. It copies each changed score, extra, review layout,
event log, proposal and scan crop into Athena's pieces folder one file at a time (copy beside, then
rename over), deletes nothing, and never writes or deletes review/outbox.jsonl: that file is his flags,
made on Athena. Their new lines go to Pinocchio's outbox (review_outbox_home.py), where the desk takes
them in as it does the tablet's; Athena's tutor drops a line once its event comes back in a sync.
Push and back carry that outbox into the folder they swap in, so a swap never loses a flag.
Nothing to do when Athena's drive or the Mac can't be reached; it says so and stops.

#9100: ready copies only the app to app.ready, safe while the tutor is open. The stamp app-ready.json is
taken away first and written last, so the Update button beside Pause shows only for a whole copy. His
press swaps it in (app.old keeps the one before); the pieces are never part of it. After a button update,
back also brings pieces.old back (older scores); the next sync brings them up to date.
ready refuses a build whose commit is older than the one Athena runs (never roll him back).
"""
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import localcfg  # noqa: E402
from review_outbox_home import Failure, send_home  # noqa: E402

BUILD = Path(__file__).resolve().parent.parent / "out" / "MidiTutor-win32-x64"
ATHENA = Path(localcfg.get("athena_tutor", "MIDITUTOR_ATHENA") or "athena_tutor-is-not-set")
COPY = {"machine": "Athena", "data": "../data", "pieces": "../pieces", "practiceOnly": True,
        "soundKeys": True, "piano": "splendid", "oneOctave": True}
EXTRAS = ("trust.json", "versions.json", "added.json", "homework.json", "lesson-notebook.jsonl")
PARTS = ("app", "pieces")
OUTBOX = Path("review") / "outbox.jsonl"  # his flags, made on Athena: never written or deleted here


def scores(library):
    return [f for f in sorted(library.iterdir())
            if f.suffix in (".musicxml", ".mxl") and ".pre-" not in f.name and not f.stem.endswith("-my-mix")]


def stage(folder):
    packs = Path(localcfg.get("piano_packs", "MIDITUTOR_PIANOS_DIR") or sys.exit("piano_packs is not set"))
    library = Path(localcfg.get("library", "MIDITUTOR_LIBRARY") or sys.exit("library is not set"))
    for part in PARTS:
        shutil.rmtree(folder / part, ignore_errors=True)
    shutil.copytree(BUILD, folder / "app")
    shutil.copytree(packs, folder / "app" / "pianos")
    (folder / "app" / "copy.json").write_text(json.dumps(COPY, indent=1), encoding="utf-8")
    (folder / "pieces").mkdir()
    for f in scores(library) + [library / name for name in EXTRAS if (library / name).exists()]:
        shutil.copy2(f, folder / "pieces" / f.name)
    size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()) / 1e6
    print(f"{folder}: {len(scores(library))} scores, {size:.0f} MB")


def robocopy(src, dst):
    # /IPG: a short pause between blocks, so the disk and the network stay free for him.
    done = subprocess.run(["robocopy", str(src), str(dst), "/MIR", "/IPG:4", "/R:1", "/W:1", "/NFL", "/NDL", "/NJH", "/NP"],
                          capture_output=True, text=True)
    if done.returncode >= 8:
        sys.exit(f"copying {src} failed; nothing was changed on Athena\n{done.stdout[-800:]}")


def files_of(folder):
    return {f.relative_to(folder).as_posix(): f.stat().st_size for f in folder.rglob("*") if f.is_file()}


def carry_outbox(into):
    """#9039: his flags on Athena go with the pieces folder being swapped in, never to pieces.old."""
    box = ATHENA / "pieces" / OUTBOX
    if box.exists():
        (into / OUTBOX).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(box, into / OUTBOX)


def swap(incoming, outgoing):
    """app.<incoming> becomes app, app becomes app.<outgoing>. Windows refuses to rename the folder of a running program."""
    if (ATHENA / f"pieces.{incoming}").exists():
        carry_outbox(ATHENA / f"pieces.{incoming}")
    moved = []
    try:
        for part in PARTS:
            now = ATHENA / part
            shutil.rmtree(ATHENA / f"{part}.{outgoing}", ignore_errors=True)
            if now.exists():
                now.rename(ATHENA / f"{part}.{outgoing}")
                moved.append((ATHENA / f"{part}.{outgoing}", now))
            (ATHENA / f"{part}.{incoming}").rename(now)
            moved.append((now, ATHENA / f"{part}.{incoming}"))
    except OSError as err:
        for src, dst in reversed(moved):
            src.rename(dst)
        sys.exit(f"the tutor is open on Athena, or a file there is in use; put back as it was ({err})")


READY_STAMP = "app-ready.json"  # src/main/update.ts athenaLayout


def ready(folder):
    if not ATHENA.anchor or not Path(ATHENA.anchor).exists() or not ATHENA.is_dir():
        sys.exit("Athena's drive can't be reached (or has no tutor yet)")
    info = folder / "app" / "resources" / "build-info.json"
    if not info.is_file():
        sys.exit(f"{info} is missing: package with this checkout first (npx electron-forge package)")
    staged = json.loads(info.read_text(encoding="utf-8"))
    running_file = ATHENA / "app" / "resources" / "build-info.json"
    if running_file.is_file():
        running = json.loads(running_file.read_text(encoding="utf-8"))
        when = datetime.fromisoformat
        if staged.get("commitAt") and running.get("commitAt") and when(staged["commitAt"]) < when(running["commitAt"]):
            sys.exit(f"not staged: this build's commit ({staged['commitAt']}) is older than Athena's ({running['commitAt']})")
    stamp_file = ATHENA / READY_STAMP
    stamp_file.unlink(missing_ok=True)  # no button while app.ready changes
    robocopy(folder / "app", ATHENA / "app.ready")
    if files_of(folder / "app") != files_of(ATHENA / "app.ready"):
        sys.exit("app did not arrive whole; no update is offered on Athena")
    tmp = stamp_file.with_name(READY_STAMP + ".tmp")
    shutil.copy2(info, tmp)
    os.replace(tmp, stamp_file)
    print(f"ready on Athena: {info.read_text(encoding='utf-8')} - he installs it with Update beside Pause")


def push(folder):
    if not ATHENA.anchor or not Path(ATHENA.anchor).exists():
        sys.exit("Athena's drive can't be reached")
    ATHENA.mkdir(exist_ok=True)
    for part in PARTS:
        robocopy(folder / part, ATHENA / f"{part}.new")
        if files_of(folder / part) != files_of(ATHENA / f"{part}.new"):
            sys.exit(f"{part} did not arrive whole; nothing was changed on Athena")
    swap("new", "old")
    (ATHENA / READY_STAMP).unlink(missing_ok=True)  # #9100: an update staged before this push is stale now
    print(f"in place: {ATHENA / 'app' / 'MidiTutor.exe'}")


def sync_sources(library):
    """(file in the library, where it goes under pieces/): what Athena's tutor and its Review read."""
    review = library / "review"
    found = [f for f in scores(library) + [library / n for n in EXTRAS] if f.exists()]
    if review.is_dir():
        found += sorted(review.glob("*.layout.json")) + sorted(review.glob("*.events.jsonl"))
        found += sorted(f for d in review.glob("*.proposals") if d.is_dir() for f in d.rglob("*") if f.is_file())
    if (library / "review-pages").is_dir():
        found += sorted(f for f in (library / "review-pages").rglob("*") if f.is_file())
    return [(f, f.relative_to(library)) for f in found if f.relative_to(library) != OUTBOX]


def same(src, dst):
    if not dst.exists():
        return False
    a, b = src.stat(), dst.stat()
    return a.st_size == b.st_size and abs(a.st_mtime - b.st_mtime) < 2


def put(src, dst, tries=3):
    """Copy beside, then rename over: the tutor reads the old file or the new one, never half of one."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".sync-tmp")
    shutil.copy2(src, tmp)
    for n in range(tries):
        try:
            os.replace(tmp, dst)
            return True
        except OSError:
            time.sleep(0.5 * (n + 1))  # the tutor may be reading it; try again
    tmp.unlink(missing_ok=True)
    return False


def read_outbox(box):
    lines = []
    for raw in box.read_text(encoding="utf-8").splitlines() if box.exists() else []:
        try:
            lines.append(json.loads(raw))
        except ValueError:
            pass  # a line still being written; the next sync takes it
    return lines


LAST_RUN = BUILD.parent / "athena-sync-last.json"  # #9039: proof a quiet run happened (the scheduler logs only changes)


def stamp(**what):
    try:
        LAST_RUN.parent.mkdir(exist_ok=True)
        LAST_RUN.write_text(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), **what}), encoding="utf-8")
    except OSError:
        pass


def sync(host=None, send=send_home):
    if not ATHENA.anchor or not Path(ATHENA.anchor).exists() or not (ATHENA / "pieces").is_dir():
        print("Athena's drive can't be reached (or has no tutor yet); nothing done")
        stamp(reached=False)
        return 0
    library = Path(localcfg.get("library", "MIDITUTOR_LIBRARY") or sys.exit("library is not set"))
    pieces = ATHENA / "pieces"
    copied, failed = 0, []
    for src, rel in sync_sources(library):
        dst = pieces / rel
        if same(src, dst):
            continue
        if put(src, dst):
            copied += 1
        else:
            failed.append(rel.as_posix())
    print(f"sync: {copied} file(s) brought up to date on Athena" + (f"; in use, try next time: {', '.join(failed[:5])}" if failed else ""))
    flags = read_outbox(pieces / OUTBOX)
    stamp(reached=True, copied=copied, failed=len(failed), flags=len(flags))
    if flags:
        host = host or localcfg.get("pinocchio_host", "PINOCCHIO_HOST")
        try:
            sent, already, _ = send(host, flags)
            print(f"flags: {len(sent)} sent to Pinocchio, {already} already there")
        except Failure as err:
            print(f"flags stay on Athena for now: {err}")
    return 1 if failed else 0


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "stage" and len(sys.argv) == 3:
        stage(Path(sys.argv[2]))
    elif what == "ready" and len(sys.argv) == 3:
        ready(Path(sys.argv[2]))
    elif what == "push" and len(sys.argv) == 3:
        push(Path(sys.argv[2]))
    elif what == "sync":
        sys.exit(sync())
    elif what == "back":
        swap("old", "undone")
        print("the version before is back")
    else:
        sys.exit(__doc__)
