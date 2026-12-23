"""Back up his scan-review work (#9664) into a private git repo.

The library (the score library) is not in git, so the desk app runs this
on start and a minute after his last mark, confirm or accept:

    python -I scripts/backup_review.py --library <library> --dest <dir inside a git repo>

Copies review/*.events.jsonl, review/*.log, the proposal records
(review/<slug>.proposals/*.json), trust.json and every score he has changed
(a review log exists), then commits ONLY --dest and pushes. Unchanged -> no
commit. A failed push is retried on the next run. Last stdout line is JSON.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


def wanted(library: Path) -> list[Path]:
    review = library / "review"
    files = [*review.glob("*.events.jsonl"), *review.glob("*.log"), *review.glob("*.proposals/*.json")]
    files += [library / f"{log.name[:-4]}.musicxml" for log in review.glob("*.log")]
    files.append(library / "trust.json")
    return [f for f in files if f.is_file()]


def copy_changed(library: Path, dest: Path) -> int:
    changed = 0
    for src in wanted(library):
        out = dest / src.relative_to(library)
        data = src.read_bytes()
        if out.is_file() and out.read_bytes() == data:
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        changed += 1
    return changed


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    # Other sessions commit in the same repo: wait out their index.lock.
    for _ in range(5):
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
        if r.returncode == 0 or "index.lock" not in r.stderr:
            return r
        time.sleep(2)
    return r


def keep(dest: Path, changed: int, what: str) -> dict:
    """Commit only `dest` if something in it isn't yet, and push what isn't pushed yet.

    `pushed`: None = there was nothing to push, False = it is only here."""
    repo = repo_of(dest)
    committed = False
    rel = str(dest.relative_to(repo))
    # Asked of git, not taken from `changed`: a commit that failed last time is still to be made.
    left = git(repo, "status", "--porcelain", "--ignored", "--untracked-files=all", "--", rel).stdout.splitlines()
    ignored = [line[3:] for line in left if line.startswith("!!")]
    if ignored:
        return {"ok": False, "changed": changed, "error": f"git is told to ignore {len(ignored)} of these files: {ignored[0]}"}
    if left:
        git(repo, "add", "--", rel)
        r = git(repo, "commit", "-m", f"{what}: {changed} file(s)", "--", rel)
        committed = r.returncode == 0
        if not committed and "nothing" not in r.stdout + r.stderr:
            return {"ok": False, "changed": changed, "error": (r.stderr or r.stdout).strip()[-300:]}
        # Asked again: `add` may have failed for some, and a copy without them is no copy.
        still = git(repo, "status", "--porcelain", "--untracked-files=all", "--", rel)
        if still.returncode or still.stdout.strip():
            return {"ok": False, "changed": changed, "error": f"not all of it is in git: {(still.stdout or still.stderr).strip()[:300]}"}
    ahead = git(repo, "rev-list", "--count", "@{u}..HEAD")
    pushed = None if ahead.returncode == 0 else False
    if ahead.returncode == 0 and ahead.stdout.strip() not in ("", "0"):
        pushed = git(repo, "push", "--quiet").returncode == 0
    return {"ok": True, "changed": changed, "committed": committed, "pushed": pushed}


def repo_of(dest: Path) -> Path:
    near = next(p for p in (dest, *dest.parents) if p.is_dir())
    top = subprocess.run(["git", "-C", str(near), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if top.returncode != 0:
        raise ValueError(f"{dest} is not inside a git repo")
    return Path(top.stdout.strip())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", type=Path, required=True)
    ap.add_argument("--dest", type=Path, required=True)
    a = ap.parse_args(argv)
    dest = a.dest.resolve()
    try:
        repo_of(dest)  # before anything is written there
        done = keep(dest, copy_changed(a.library, dest), "miditutor review backup")
    except ValueError as err:
        done = {"ok": False, "error": str(err)}
    print(json.dumps(done))
    return 0 if done["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
