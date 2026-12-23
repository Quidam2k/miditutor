"""Open the installed Review once without a window, let it read and send the Mac's edits, then close it (#8535).

    .venv/Scripts/python.exe scripts/open_review_quietly.py [--go]
Without --go it only prints what it would start. It is the installed app with the shortcut's own flags, run hidden
(MIDITUTOR_HIDDEN=1), so nothing appears or takes the keyboard. It waits until every reviewed piece has been sent, asks
the app what its amber banner would say, gives the last copy and the backup time to finish, and closes the app.
Exit 0 = all sent and no banner, 3 = a banner (printed), 1 = it did not finish.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from install_review_desk import EXE, LIBRARY, flags, is_open  # noqa: E402

DEBUG_PORT = 9358
TUTOR_PORT = 47898  # its own, so nothing takes this copy for the tutor
FINISH_S = 15 * 60
SETTLE_S = 100  # the layouts and trust.json follow the scores; the backup runs a minute after the last change


def reviewed() -> list[str]:
    logs = (Path(LIBRARY) / "review").glob("*.events.jsonl")
    slugs = sorted(p.name.removesuffix(".events.jsonl") for p in logs)
    return [s for s in slugs if (Path(LIBRARY) / f"{s}.musicxml").is_file()]


def unsent(since: float) -> list[str]:
    """Pieces whose mac-base copy, written after each one that is sent, is not from this run."""
    base = Path(LIBRARY) / "review" / "mac-base"
    files = {s: base / f"{s}.musicxml" for s in reviewed()}
    return [s for s, f in files.items() if not f.is_file() or f.stat().st_mtime < since]


def main() -> int:
    if not EXE.is_file():
        sys.exit(f"not installed: {EXE}")
    if is_open():
        sys.exit("MidiTutor Review is open already.")
    with tempfile.TemporaryDirectory(prefix="review-quiet-", ignore_cleanup_errors=True) as user_data:
        args = [str(EXE), *shlex.split(flags(), posix=True), "--mute-audio",
                f"--user-data-dir={user_data}", f"--remote-debugging-port={DEBUG_PORT}"]
        print("Hidden:", subprocess.list2cmdline(args))
        print("Pieces to send:", ", ".join(reviewed()))
        if "--go" not in sys.argv[1:]:
            return 0
        from playwright.sync_api import sync_playwright

        started = time.time()
        app = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               env=dict(os.environ, MIDITUTOR_HIDDEN="1", MIDITUTOR_PORT=str(TUTOR_PORT)))
        try:
            with sync_playwright() as p:
                browser = None
                while browser is None:
                    try:
                        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{DEBUG_PORT}")
                    except Exception:  # not listening yet
                        if time.time() - started > 60 or app.poll() is not None:
                            sys.exit("the app did not start")
                        time.sleep(1)
                page = browser.contexts[0].pages[0]

                def banner() -> list[dict]:
                    return page.evaluate("window.tutorBridge.reviewNotSent()")

                while unsent(started) and not banner() and time.time() - started < FINISH_S:
                    time.sleep(3)
                time.sleep(SETTLE_S)
                said, left = banner(), unsent(started)
                page.evaluate("setTimeout(() => window.close(), 100)")
                browser.close()
            app.wait(timeout=30)
        except subprocess.TimeoutExpired:
            print("It did not close by itself; stopping it. Everything was sent before that.")
        finally:
            if app.poll() is None:
                app.kill()
                app.wait()
    for item in said:
        print(f"BANNER: {item['title'] or 'all pieces'}: {item['why']}")
    if left:
        print("Not sent:", ", ".join(left))
    if said:
        return 3
    if left:
        return 1
    print("All sent. No banner.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
