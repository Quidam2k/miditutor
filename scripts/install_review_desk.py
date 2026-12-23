"""Install the desk scan-review app (#9664) and its "MidiTutor Review" desktop shortcut.

    npx electron-forge package
    .venv/Scripts/python.exe -I scripts/install_review_desk.py

Copies the packaged build out of out/ (which every package run replaces) into
%LOCALAPPDATA%/MidiTutor Review, then points the shortcut at it with the review
flags. The exe is a GUI app, so it opens no console window; its Python helpers
run hidden. Re-run after each package to update; it refuses while the app is open.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import localcfg  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "out" / "MidiTutor-win32-x64"
DEST = Path(os.environ.get("LOCALAPPDATA", "")) / "MidiTutor Review"
EXE = DEST / "MidiTutor.exe"
LIBRARY = str(Path(localcfg.get("library", "MIDITUTOR_LIBRARY") or Path.home() / "piano" / "library"))
BACKUP = str(Path(localcfg.get("review_backup", "MIDITUTOR_REVIEW_BACKUP") or Path.home() / "miditutor-review-backup"))
# Pinocchio's copy: the app pulls his marks from there every 2 min while open (#9666).
# By IP: the Mac mini's mDNS name does not always resolve from the Windows box.
PINOCCHIO = localcfg.get("pinocchio_host", "PINOCCHIO_HOST") or ""
NAME = "MidiTutor Review"


def ps(script: str, *args: str) -> str:
    # Values go in through the environment ($env:A0, $env:A1 ...), never pasted into the script text.
    env = dict(os.environ, **{f"A{i}": a for i, a in enumerate(args)})
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, text=True, check=True, env=env).stdout.strip()


def flags() -> str:
    return " ".join([f'--review-library="{LIBRARY}"', f'--review-python="{REPO / ".venv" / "Scripts" / "python.exe"}"',
                     f'--review-scripts="{REPO / "scripts"}"', f'--review-backup="{BACKUP}"',
                     f'--review-pinocchio={PINOCCHIO}', "--start-review"])


def is_open(exe: Path = EXE) -> bool:
    """Is Review running? Its process is MidiTutor.exe, like the tutor's, so the name can't tell. Windows lets a
    running exe be renamed, but not opened for writing. Nothing is written."""
    if not exe.is_file():
        return False
    try:
        with exe.open("r+b"):
            return False
    except PermissionError:
        return True


def main() -> int:
    if not (BUILD / "MidiTutor.exe").is_file():
        sys.exit(f"No packaged build in {BUILD} - run: npx electron-forge package")
    if is_open():
        sys.exit(f"{NAME} is open - close it first.")
    r = subprocess.run(["robocopy", str(BUILD), str(DEST), "/MIR", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"])
    if r.returncode >= 8:
        sys.exit(f"robocopy failed ({r.returncode})")
    lnk = ps("$l = Join-Path ([Environment]::GetFolderPath('Desktop')) ($env:A0 + '.lnk');"
             "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($l);"
             "$s.TargetPath = $env:A1; $s.Arguments = $env:A2; $s.WorkingDirectory = $env:A3;"
             "$s.IconLocation = $env:A1 + ',0'; $s.Description = $env:A4; $s.Save(); $l",
             NAME, str(EXE), flags(), str(DEST), "Review scanned scores against the page and fix misread bars")
    print(f"Installed {EXE}")
    print(f"Shortcut {lnk}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
