#!/usr/bin/env python3
"""Carry unsent score-review actions from the Fire tablet home to Pinocchio.

The tablet runs the web copy of the tutor in Chrome. Its review actions sit in
the tab's localStorage under "miditutor.web.reviewOutbox" (a JSON array). This
script reads that array over adb + the Chrome DevTools protocol, backs it up
locally, appends the lines Pinocchio does not have yet to
~/MidiTutor Pieces/review/outbox.jsonl over ssh (the desk app already pulls and
validates that file), checks that every id arrived, and only then marks those
lines "sent": true on the tablet. Lines are never deleted.

On the Mac only cat, mkdir and the append are run.

Safe to re-run: ids dedupe at every step (against the Mac's outbox and event
files before sending, after sending, and when marking the tablet), so a crash
at any point just means the next run finishes the job.

Exit codes: 0 ok, 1 failure, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
STORAGE_KEY = "miditutor.web.reviewOutbox"
PAGE_MARKER = "MidiTutor/index.html"
FALLBACK_ADB = "C:/Users/Todd/AppData/Local/Android/Sdk/platform-tools/adb.exe"
REMOTE_REVIEW_DIR = "MidiTutor Pieces/review"

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")

MARK_SENT_JS = """(ids) => {
  const key = 'miditutor.web.reviewOutbox';
  let arr;
  try { arr = JSON.parse(localStorage.getItem(key) || '[]'); } catch (e) { return 0; }
  if (!Array.isArray(arr)) return 0;
  const wanted = new Set(ids);
  let n = 0;
  for (const o of arr) {
    if (o && typeof o === 'object' && wanted.has(o.id) && o.sent !== true) {
      o.sent = true;
      n += 1;
    }
  }
  if (n > 0) localStorage.setItem(key, JSON.stringify(arr));
  return n;
}"""


class Failure(Exception):
    """A run-stopping problem with a plain message."""


def adb_path() -> str:
    found = shutil.which("adb")
    if found:
        return found
    return FALLBACK_ADB


def forward(adb: str, serial: str, port: int) -> None:
    subprocess.run(
        [adb, "-s", serial, "forward", f"tcp:{port}", "localabstract:chrome_devtools_remote"],
        check=True,
        capture_output=True,
    )


def remove_forward(adb: str, serial: str, port: int) -> None:
    try:
        subprocess.run(
            [adb, "-s", serial, "forward", "--remove", f"tcp:{port}"],
            check=False,
            capture_output=True,
        )
    except OSError:
        pass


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


def resolve_tablet(arg: str | None) -> str | None:
    if arg:
        return arg.strip()
    env = os.environ.get("TABLET", "").strip()
    if env:
        return env
    cfg = Path.home() / ".config" / "miditutor" / "tablet"
    try:
        lines = cfg.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    return lines[0].strip() if lines and lines[0].strip() else None


def resolve_host(arg: str | None) -> str | None:
    if arg:
        return arg.strip()
    cfg = REPO_ROOT / "scripts" / "local_config.json"
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    host = data.get("pinocchio_host") if isinstance(data, dict) else None
    return host.strip() if isinstance(host, str) and host.strip() else None


def parse_outbox(raw) -> list:
    if not isinstance(raw, str):
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def backup_raw(raw: str) -> Path:
    folder = REPO_ROOT / "data" / "tablet_review_backup"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"outbox-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(raw, encoding="utf-8")
    return path


def run_with_page(page, host: str, dry_run: bool) -> int:
    raw = page.evaluate(f"() => localStorage.getItem('{STORAGE_KEY}')")
    outbox = parse_outbox(raw)

    valid, bad = split_unsent(outbox)
    if bad:
        print(f"Skipped {bad} bad line(s) in the tablet outbox.")
    if not valid:
        print("Nothing to send.")
        return 0

    if not dry_run:
        path = backup_raw(raw)
        print(f"Backed up the tablet outbox to {path}")

    home_ids = read_home_ids(host, [e["slug"] for e in valid])
    fresh, already, _ = select_fresh(outbox, home_ids)

    if dry_run:
        for e in fresh:
            print(f"Would send: slug={e['slug']} kind={e['kind']} id={e['id']}")
        print(f"Dry run: {len(fresh)} to send, {already} already on Pinocchio. Nothing changed.")
        return 0

    if fresh:
        lines = [json.dumps(e, separators=(",", ":")) + "\n" for e in fresh]
        append_lines(host, lines)
        after = read_home_ids(host, [e["slug"] for e in valid])
        missing = [e["id"] for e in fresh if e["id"] not in after]
        if missing:
            raise Failure(
                "These ids did not show up on Pinocchio after sending: "
                + ", ".join(missing)
                + ". The tablet was left untouched; re-running will dedupe."
            )
        home_ids = after | {e["id"] for e in fresh}

    confirmed = sorted({e["id"] for e in valid if e["id"] in home_ids})
    marked = page.evaluate(MARK_SENT_JS, confirmed) if confirmed else 0
    print(
        f"Sent {len(fresh)} review actions from the tablet to Pinocchio "
        f"({already} were already there). The desk Review on Solace takes them "
        f"in within 2 minutes while it is open."
    )
    if marked != len(confirmed):
        print(f"(Marked {marked} line(s) as sent on the tablet.)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Pull unsent tablet review actions to Pinocchio.")
    ap.add_argument("--tablet", help="adb serial (default: $TABLET or ~/.config/miditutor/tablet)")
    ap.add_argument("--host", help="ssh host (default: pinocchio_host in scripts/local_config.json)")
    ap.add_argument("--dry-run", action="store_true", help="show what would be sent, change nothing")
    ap.add_argument("--port", type=int, default=9444, help="local forward port (default 9444)")
    args = ap.parse_args(argv)

    serial = resolve_tablet(args.tablet)
    if not serial:
        print("No tablet given: use --tablet SERIAL, set TABLET, or put the serial "
              "on the first line of ~/.config/miditutor/tablet.", file=sys.stderr)
        return 2
    host = resolve_host(args.host)
    if not host:
        print("No ssh host given: use --host or set pinocchio_host in scripts/local_config.json.",
              file=sys.stderr)
        return 2
    if serial.startswith("-") or host.startswith("-"):
        print("Tablet serial and host must not start with '-'.", file=sys.stderr)
        return 2

    adb = adb_path()
    try:
        try:
            forward(adb, serial, args.port)
        except (OSError, subprocess.CalledProcessError) as exc:
            detail = ""
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
                detail = " " + exc.stderr.decode("utf-8", errors="replace").strip()
            print(f"adb forward failed for {serial}.{detail}", file=sys.stderr)
            return 1

        with sync_playwright() as p:
            try:
                browser = p.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{args.port}", timeout=20000
                )
            except Exception as exc:  # playwright raises its own Error types
                print(f"Could not connect to Chrome on the tablet: {exc}", file=sys.stderr)
                return 1
            pages = [
                pg
                for ctx in browser.contexts
                for pg in ctx.pages
                if PAGE_MARKER in pg.url
            ]
            if not pages:
                print("Open Piano Tutor on the tablet first", file=sys.stderr)
                return 1
            # Do not close the browser: it is the user's Chrome.
            return run_with_page(pages[-1], host, args.dry_run)
    except Failure as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        remove_forward(adb, serial, args.port)


if __name__ == "__main__":
    sys.exit(main())
