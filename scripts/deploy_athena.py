"""#6294: the tutor on Athena (for the Akai, which has no sound of its own), in one folder on
its shared drive (athena_tutor in scripts/local_config.json).

    npx electron-forge package
    .venv/Scripts/python.exe scripts/deploy_athena.py stage <folder>     build it here: app, pianos, scores, copy.json
    .venv/Scripts/python.exe scripts/deploy_athena.py push <folder>      copy it to Athena's drive (nothing opens there)
    .venv/Scripts/python.exe scripts/deploy_athena.py back               the version before, again

Push copies beside the folders in use and then swaps
them, so a copy cut short changes nothing; app.old and pieces.old are the version before. It refuses while the tutor
is open there. data/ (his practice log, settings and place) is never touched. Undo it all: delete the folder.
The piano recordings come from scripts/build_pianos.py (piano_packs in scripts/local_config.json).
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import localcfg  # noqa: E402

BUILD = Path(__file__).resolve().parent.parent / "out" / "MidiTutor-win32-x64"
ATHENA = Path(localcfg.get("athena_tutor", "MIDITUTOR_ATHENA") or "athena_tutor-is-not-set")
COPY = {"machine": "Athena", "data": "../data", "pieces": "../pieces", "practiceOnly": True,
        "soundKeys": True, "piano": "splendid", "oneOctave": True}
EXTRAS = ("trust.json", "versions.json", "added.json", "homework.json", "lesson-notebook.jsonl")
PARTS = ("app", "pieces")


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


def swap(incoming, outgoing):
    """app.<incoming> becomes app, app becomes app.<outgoing>. Windows refuses to rename the folder of a running program."""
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


def push(folder):
    if not ATHENA.anchor or not Path(ATHENA.anchor).exists():
        sys.exit("Athena's drive can't be reached")
    ATHENA.mkdir(exist_ok=True)
    for part in PARTS:
        robocopy(folder / part, ATHENA / f"{part}.new")
        if files_of(folder / part) != files_of(ATHENA / f"{part}.new"):
            sys.exit(f"{part} did not arrive whole; nothing was changed on Athena")
    swap("new", "old")
    print(f"in place: {ATHENA / 'app' / 'MidiTutor.exe'}")


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "stage" and len(sys.argv) == 3:
        stage(Path(sys.argv[2]))
    elif what == "push" and len(sys.argv) == 3:
        push(Path(sys.argv[2]))
    elif what == "back":
        swap("old", "undone")
        print("the version before is back")
    else:
        sys.exit(__doc__)
