#!/usr/bin/env python3
"""Publish, roll back and inspect the tablet's update releases (#8339).

The tablet's launcher pulls the tutor from tablet_beacon.py's /tablet/* routes, which serve
<root>/<current.txt>/. A release is a copy of out/web (index.html, pieces.js, stamp.js, crops/)
plus the launcher APK and a TAB-separated manifest.txt:
    stamp\t<stamp>
    file\t<sha256>\t<size>\t<name>                       (sorted by name)
    launcher\t<versionCode>\t<sha256>\t<size>\t<name>    (if the APK exists)

  .venv/Scripts/python.exe scripts/publish_tablet.py publish   gate on both tablet e2es, then publish out/web
  .venv/Scripts/python.exe scripts/publish_tablet.py rollback  re-point current to the release before it
  .venv/Scripts/python.exe scripts/publish_tablet.py status
  (or: bash scripts/deploy_tablet.sh --build-only --publish)

publish refuses (exit 3) unless e2e_tablet_stamp.py and e2e_tablet_review.py pass on out/web, and
refuses if any file changed between the gate and the copy: the release is the build that passed.
Rollback works because the tablet compares stamps by equality, so an older stamp still installs.
The newest 3 releases are kept. Release root: <repo>/data/tablet_release (env MIDITUTOR_RELEASE_ROOT).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WEB_DEFAULT = REPO / "out" / "web"
KEEP = 3
WEB_FILES = ("index.html", "pieces.js", "stamp.js")
EXIT_REFUSED, EXIT_NO_ROLLBACK, EXIT_GATE = 1, 2, 3

STAMP_RE = re.compile(r'window\.__TUTOR_STAMP__\s*=\s*("(?:[^"\\]|\\.)*")\s*;')
VERSION_RE = re.compile(r'android:versionCode\s*=\s*"(\d+)"')
RELEASE_RE = re.compile(r"^\d{8}T\d{6}Z$")
# The launcher (UpdateCore.java) rejects the WHOLE manifest if any name breaks this rule.
NAME_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+){0,3}$")


class Refused(Exception):
    def __init__(self, message: str, code: int = EXIT_REFUSED):
        super().__init__(message)
        self.code = code


def now() -> datetime:
    """Current UTC time; tests monkeypatch this to get unique names."""
    return datetime.now(timezone.utc)


def release_root() -> Path:
    env = os.environ.get("MIDITUTOR_RELEASE_ROOT")
    return Path(env) if env else REPO / "data" / "tablet_release"


def resolve_arg(p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else REPO / path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def read_lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def read_current(root: Path) -> str | None:
    lines = read_lines(root / "current.txt")
    return lines[0] if lines else None


def parse_stamp(stamp_js: Path) -> str:
    if not stamp_js.is_file():
        raise Refused(f"no {stamp_js}: build with npm run build:web")
    m = STAMP_RE.search(stamp_js.read_text(encoding="utf-8"))
    if not m:
        raise Refused(f"no stamp found in {stamp_js}")
    stamp = json.loads(m.group(1))
    if not stamp or any(c in stamp for c in "\t\r\n"):
        raise Refused(f"empty or unusable stamp in {stamp_js}")
    return stamp


def manifest_info(release_dir: Path) -> dict:
    stamp, files = None, 0
    for line in (release_dir / "manifest.txt").read_text(encoding="utf-8").split("\n"):
        parts = line.split("\t")
        if parts[0] == "stamp" and len(parts) == 2:
            stamp = parts[1]
        elif parts[0] == "file" and len(parts) == 4:
            files += 1
    return {"stamp": stamp, "files": files}


def web_files(web: Path) -> list[str]:
    """Release names (posix, relative to web) of the files a release carries, sorted."""
    names = [n for n in WEB_FILES if (web / n).is_file()]
    if (web / "crops").is_dir():
        names += [p.relative_to(web).as_posix() for p in (web / "crops").rglob("*") if p.is_file()]
    bad = [n for n in names if not NAME_RE.match(n)]
    if bad:
        raise Refused(f"names the tablet would reject: {bad[:5]}")
    return sorted(names)


def run_gate(web: Path) -> None:
    py = str(REPO / ".venv" / "Scripts" / "python.exe")
    for label, cmd in (
        ("e2e_tablet_stamp", [py, "scripts/e2e_tablet_stamp.py", str(web)]),
        ("e2e_tablet_review", [py, "scripts/e2e_tablet_review.py"]),  # always reads out/web
    ):
        print(f"gate: {label} ...", flush=True)
        try:
            res = subprocess.run(cmd, cwd=str(REPO))
        except OSError as e:
            raise Refused(f"gate {label} could not run: {e}", EXIT_GATE)
        if res.returncode != 0:
            raise Refused(f"gate {label} failed (exit {res.returncode}); nothing published", EXIT_GATE)


def launcher_version(arg: int | None) -> int:
    if arg is not None:
        return arg
    m = VERSION_RE.search((REPO / "tablet_launcher" / "AndroidManifest.xml").read_text(encoding="utf-8"))
    if not m:
        raise Refused("android:versionCode not found in tablet_launcher/AndroidManifest.xml")
    return int(m.group(1))


def cmd_publish(args: argparse.Namespace) -> int:
    web = resolve_arg(args.web)
    apk = resolve_arg(args.apk)
    root = release_root()

    for n in ("index.html", "pieces.js"):
        if not (web / n).is_file():
            raise Refused(f"{web / n} missing: build with npm run build:web")
    stamp = parse_stamp(web / "stamp.js")
    names = web_files(web)
    before = {n: sha256_file(web / n) for n in names}

    if not args.skip_e2e_for_tests:
        if web.resolve() != WEB_DEFAULT.resolve():
            raise Refused("the e2e gate (e2e_tablet_review) only checks out/web; publish out/web", EXIT_GATE)
        run_gate(web)

    version = None
    if apk.is_file() and not args.no_launcher:
        newer = [p.name for p in (REPO / "tablet_launcher").rglob("*") if p.is_file()
                 and p.stat().st_mtime > apk.stat().st_mtime] if args.version_code is None else []
        if newer:  # else the manifest's versionCode could name a launcher this APK isn't
            raise Refused(f"{apk.name} is older than {newer[:3]}: run scripts/build_tablet_launcher.sh, "
                          "or publish --no-launcher")
        version = launcher_version(args.version_code)

    name = now().strftime("%Y%m%dT%H%M%SZ")
    root.mkdir(parents=True, exist_ok=True)
    dest = root / name
    if dest.exists():
        raise Refused(f"release already exists: {dest}")
    dest.mkdir()
    try:
        lines, total = [f"stamp\t{stamp}"], 0
        for n in names:
            (dest / n).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(web / n, dest / n)
            sha, size = sha256_file(dest / n), (dest / n).stat().st_size
            # Hashing the copy, not the source: what ships is byte-for-byte what was hashed before the gate.
            if sha != before[n]:
                raise Refused(f"{n} changed after the e2e gate ran; nothing published", EXIT_GATE)
            lines.append(f"file\t{sha}\t{size}\t{n}")
            total += size
        if version is not None:
            shutil.copy2(apk, dest / apk.name)
            size = (dest / apk.name).stat().st_size
            lines.append(f"launcher\t{version}\t{sha256_file(dest / apk.name)}\t{size}\t{apk.name}")
            total += size
        write_text_atomic(dest / "manifest.txt", "\n".join(lines) + "\n")
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise

    write_text_atomic(root / "current.txt", name + "\n")
    history = read_lines(root / "history.txt") + [name]
    keep = history[-KEEP:]
    write_text_atomic(root / "history.txt", "".join(n + "\n" for n in keep))
    # Also sweeps releases a rollback took off history.
    for d in root.iterdir():
        if d.is_dir() and RELEASE_RE.match(d.name) and d.name not in keep:
            shutil.rmtree(d, ignore_errors=True)

    print(f"published {name}: stamp {stamp}, {len(names)} files, {total / 1048576:.1f} MB, "
          + (f"launcher versionCode {version}" if version is not None else "no launcher"))
    return 0


def cmd_rollback(args: argparse.Namespace) -> int:
    root = release_root()
    current = read_current(root)
    history = read_lines(root / "history.txt")
    if current is None or current not in history:
        raise Refused("no current release to roll back from", EXIT_NO_ROLLBACK)
    idx = history.index(current)
    if idx == 0:
        raise Refused(f"{current} is the oldest release kept; nothing to roll back to", EXIT_NO_ROLLBACK)
    prev = history[idx - 1]
    if not (root / prev / "manifest.txt").is_file():
        raise Refused(f"previous release {prev} is no longer on disk", EXIT_NO_ROLLBACK)
    old_stamp = manifest_info(root / current)["stamp"]
    new_stamp = manifest_info(root / prev)["stamp"]
    write_text_atomic(root / "current.txt", prev + "\n")
    write_text_atomic(root / "history.txt", "".join(n + "\n" for n in history[:idx]))
    print(f"rolled back {current} -> {prev} (stamp {old_stamp} -> {new_stamp}); "
          "the tablet installs it on its next check")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    root = release_root()
    current = read_current(root)
    if current is None:
        print("current: none")
    else:
        info = manifest_info(root / current)
        print(f"current: {current}  stamp {info['stamp']}  {info['files']} files")
    print("history: " + (" ".join(read_lines(root / "history.txt")) or "none"))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="publish_tablet.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    pub = sub.add_parser("publish")
    pub.add_argument("--web", default="out/web")
    pub.add_argument("--apk", default="out/tablet_launcher/piano-tutor.apk")
    pub.add_argument("--version-code", type=int, default=None)
    pub.add_argument("--no-launcher", action="store_true", help="publish the web files only")
    pub.add_argument("--skip-e2e-for-tests", action="store_true", help=argparse.SUPPRESS)
    pub.set_defaults(func=cmd_publish)
    sub.add_parser("rollback").set_defaults(func=cmd_rollback)
    sub.add_parser("status").set_defaults(func=cmd_status)
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return e.code


if __name__ == "__main__":
    sys.exit(main())
