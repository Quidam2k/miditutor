"""#9100 end-to-end check of the Update button on an Athena-shaped copy, hidden and muted, on Solace.

    npx electron-forge package
    .venv/Scripts/python.exe scripts/e2e_update_button.py

Lays out <tmp>/app (the packaged build, its stamp made older), <tmp>/app.ready (the same build, real
stamp) and <tmp>/app-ready.json, starts app/MidiTutor.exe, presses Update through the page and checks:
the button goes to "Updating..." and stays off, the old copy exits, the staged copy swaps app -> app.old
and starts app/MidiTutor.exe again (Electron's relauncher, no child of ours), the stamp is gone, the
result file says ok, and app.ready is cleared 30 s later. Stops the copy and deletes <tmp> at the end.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BUILD = REPO / "out" / "MidiTutor-win32-x64"
PORT, CDP = 47813, 9349
LOG = Path(tempfile.gettempdir()) / "mt-update-e2e-first.log"  # the old copy's own output, kept after the run
FAILS = []


def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        FAILS.append(what)


def wait_for(fn, secs, step=0.5):
    end = time.time() + secs
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except Exception:
            pass
        time.sleep(step)
    return None


def state(root):
    token = (root / "data" / "api-token").read_text().strip()
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/state", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=2) as r:
        return json.loads(r.read())


def sha_in(app):
    return json.loads((app / "resources" / "build-info.json").read_text())["sha"]


def page_of(p):
    browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP}")
    return browser, next(pg for ctx in browser.contexts for pg in ctx.pages if "devtools" not in pg.url)


def stop_copies(root):
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Get-Process MidiTutor -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -like '{root}*' }} | Stop-Process -Force"],
                   capture_output=True)


def main():
    from playwright.sync_api import sync_playwright

    new = json.loads((BUILD / "resources" / "build-info.json").read_text())
    root = Path(tempfile.mkdtemp(prefix="mt-update-e2e-"))
    app, ready = root / "app", root / "app.ready"
    try:
        shutil.copytree(BUILD, app)
        shutil.copytree(BUILD, ready)
        copy = json.dumps({"machine": "e2e", "data": "../data", "pieces": "../pieces", "practiceOnly": True})
        for d in (app, ready):
            (d / "copy.json").write_text(copy)
        (root / "pieces").mkdir()
        (app / "resources" / "build-info.json").write_text(json.dumps({"sha": "0" * 40, "builtAt": "2026-12-01T00:00:00Z"}))
        shutil.copy2(BUILD / "resources" / "build-info.json", root / "app-ready.json")  # the stamp, last

        env = {**os.environ, "MIDITUTOR_HIDDEN": "1", "MIDITUTOR_PORT": str(PORT)}
        # No output redirect by default, as a shortcut launch has none: the relauncher inherits the handle
        # and the old copy then sat ~60 s before exiting. E2E_KEEP_LOG=1 keeps its output (slow exit expected).
        out = open(LOG, "w", encoding="utf-8", errors="replace") if os.environ.get("E2E_KEEP_LOG") == "1" else None
        first = subprocess.Popen([str(app / "MidiTutor.exe"), "--mute-audio", f"--remote-debugging-port={CDP}"], env=env,
                                 stdout=out, stderr=subprocess.STDOUT if out else None)
        check(wait_for(lambda: state(root).get("rendererConnected"), 60), "old copy up")
        with sync_playwright() as p:
            browser, page = page_of(p)
            btn = page.locator('[data-testid="update-button"]')
            btn.wait_for(timeout=15000)
            check(btn.get_attribute("data-staged") == new["sha"], f"button offers the staged build {new['sha'][:7]}")
            clicked = time.time()
            # The window closes within a second of the press: catch the button's first change after the click.
            text, disabled = page.evaluate("""() => new Promise((done) => {
                const b = document.querySelector('[data-testid="update-button"]');
                new MutationObserver(() => done([b.textContent, b.disabled])).observe(b, { childList: true, subtree: true, characterData: true, attributes: true });
                b.click();
            })""")
            check(text.startswith("Updating"), f'button reads "Updating..." ({text!r})')
            check(disabled, "button is off after one press (no second swap)")
            try:
                browser.close()
            except Exception:
                pass
        check(wait_for(lambda: first.poll() is not None, 120) is not None, f"old copy exited ({time.time() - clicked:.1f} s after the press)")
        check(wait_for(lambda: sha_in(app) == new["sha"], 90) is not None, f"app holds the new build ({time.time() - clicked:.1f} s)")
        exited = time.time()
        check(wait_for(lambda: state(root).get("rendererConnected"), 90), "new copy up on its own (relaunched)")
        gap = time.time() - exited
        check(gap < 20, f"no tutor on screen for {gap:.1f} s (old copy gone -> new one up), under 20 s")
        check((root / "app.old").is_dir() and sha_in(root / "app.old") == "0" * 40, "app.old keeps the build before")
        check(not (root / "app-ready.json").exists(), "stamp gone")
        result = json.loads((root / "data" / "update-result.json").read_text())
        check(result.get("ok") is True and result.get("to") == new["sha"], f"result ok: {result}")
        with sync_playwright() as p:
            browser, page = page_of(p)
            page.wait_for_selector('[data-testid="pause-button"]', timeout=15000)
            check(page.locator('[data-testid="update-button"]').count() == 0, "no button once up to date")
            browser.close()
        check(wait_for(lambda: not ready.exists(), 120) is not None, "app.ready cleared after the update")
    finally:
        # The relauncher may still start the next copy after a failure: keep stopping until the folder goes.
        for _ in range(12):
            stop_copies(root)
            time.sleep(5)
            shutil.rmtree(root, ignore_errors=True)
            if not root.exists():
                break
        else:
            print(f"WARNING: {root} is still there; stop its MidiTutor and delete it")
    print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
