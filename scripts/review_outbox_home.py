"""Review actions made away from the desk, carried home to Pinocchio's outbox (#8260, #9039).

Shared by tablet_review_pull.py (the Fire tablet) and deploy_athena.py sync (Athena's tutor).
Every line is checked, deduped by id against what Pinocchio already has (its outbox and the
per-piece event logs), appended with one `cat >>` over ssh, and read back: a line counts as
home only once its id shows up there. On the Mac only cat, mkdir and the append are run.
"""
from __future__ import annotations

import json
import re
import subprocess

REMOTE_REVIEW_DIR = "MidiTutor Pieces/review"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")


class Failure(Exception):
    """A run-stopping problem with a plain message."""


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_valid_event(obj) -> bool:
    if not isinstance(obj, dict):
        return False
    slug, eid = obj.get("slug"), obj.get("id")
    return (
        isinstance(slug, str)
        and SLUG_RE.match(slug) is not None
        and isinstance(eid, str)
        and ID_RE.match(eid) is not None
        and isinstance(obj.get("kind"), str)
        and _is_number(obj.get("ts"))
    )


def split_unsent(outbox: list) -> tuple[list, int]:
    """Return (valid unsent events, count of bad lines). Sent lines are ignored."""
    valid: list = []
    bad = 0
    for obj in outbox:
        if isinstance(obj, dict) and obj.get("sent") is True:
            continue
        if _is_valid_event(obj):
            valid.append(obj)
        else:
            bad += 1
    return valid, bad


def select_fresh(outbox: list, home_ids: set) -> tuple[list, int, int]:
    """Pick events to send.

    Returns (fresh events without "sent", count already home, count bad).
    Repeated ids inside the outbox are only sent once.
    """
    valid, bad = split_unsent(outbox)
    fresh: list = []
    already = 0
    seen: set = set()
    for obj in valid:
        eid = obj["id"]
        if eid in home_ids:
            already += 1
            continue
        if eid in seen:
            continue
        seen.add(eid)
        fresh.append({k: v for k, v in obj.items() if k != "sent"})
    return fresh, already, bad


def _ssh_base(host: str) -> list[str]:
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host]


def parse_ids(text: str) -> set:
    ids: set = set()
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("id"), str):
            ids.add(obj["id"])
    return ids


def read_home_ids(host: str, slugs) -> set:
    """Collect every id already on Pinocchio (outbox plus per-slug event files)."""
    paths = [f"{REMOTE_REVIEW_DIR}/outbox.jsonl"]
    for slug in sorted(set(slugs)):
        if not SLUG_RE.match(slug):
            raise Failure(f"Refusing unsafe slug: {slug!r}")
        paths.append(f"{REMOTE_REVIEW_DIR}/{slug}.events.jsonl")
    parts = [f"cat \"$HOME\"/'{p}' 2>/dev/null" for p in paths]
    remote_cmd = "; ".join(parts) + "; true"
    try:
        result = subprocess.run(
            _ssh_base(host) + [remote_cmd],
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Failure(f"Could not reach {host}: {exc}")
    if result.returncode != 0:
        err = result.stderr.decode("utf-8", errors="replace").strip()
        raise Failure(f"ssh to {host} failed (exit {result.returncode}): {err}")
    return parse_ids(result.stdout.decode("utf-8", errors="replace"))


def append_lines(host: str, lines: list[str]) -> None:
    remote_cmd = (
        f"mkdir -p \"$HOME\"/'{REMOTE_REVIEW_DIR}' && "
        f"cat >> \"$HOME\"/'{REMOTE_REVIEW_DIR}/outbox.jsonl'"
    )
    data = "".join(lines).encode("utf-8")
    try:
        result = subprocess.run(
            _ssh_base(host) + [remote_cmd],
            input=data,
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Failure(f"Append to {host} failed: {exc}")
    if result.returncode != 0:
        err = result.stderr.decode("utf-8", errors="replace").strip()
        raise Failure(f"Append to {host} failed (exit {result.returncode}): {err}")


def send_home(host: str, outbox: list, read_ids=None, append=None) -> tuple[list, int, set]:
    """Append the outbox lines Pinocchio lacks; returns (sent, already home, ids now home).

    Raises Failure when Pinocchio can't be reached or a sent id does not show up after.
    """
    read_ids = read_ids or read_home_ids
    append = append or append_lines
    valid, _ = split_unsent(outbox)
    if not valid:
        return [], 0, set()
    slugs = [e["slug"] for e in valid]
    home = read_ids(host, slugs)
    fresh, already, _ = select_fresh(outbox, home)
    if fresh:
        append(host, [json.dumps(e, separators=(",", ":")) + "\n" for e in fresh])
        after = read_ids(host, slugs)
        missing = [e["id"] for e in fresh if e["id"] not in after]
        if missing:
            raise Failure("These ids did not show up on Pinocchio after sending: " + ", ".join(missing))
        home = after
    return fresh, already, home
