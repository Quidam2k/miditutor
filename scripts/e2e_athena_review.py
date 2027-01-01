"""#9039 end-to-end: Athena's practice-only Review, fed by deploy_athena.py sync, on a hidden muted packaged copy.

    npx electron-forge package        (stop any test copy first: a running one keeps the old app.asar)
    python scripts/e2e_athena_review.py <scratch>

1. sync: a real `deploy_athena.py sync` from the library into <scratch>/athena/pieces (nothing leaves Solace:
   the send to Pinocchio is a stand-in that records what it was given).
2. out/MidiTutor-win32-x64/copy.json makes the packaged app that folder's practice-only copy (removed after).
3. At 1366x768 (Athena's screen): the scan overlay fits, a click flags a bar, the flag lands in review/outbox.jsonl,
   fingering and Accept are refused, and the next sync hands the flag home and leaves the outbox as it was.
The app is started as an ordinary child (hidden, --mute-audio, own user data) and stopped at the end.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deploy_athena as da  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
EXE = REPO / "out" / "MidiTutor-win32-x64" / "MidiTutor.exe"
CDP_PORT = 9349
FAILS = []


def check(cond, label, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  {detail}" if not cond else ""))
    if not cond:
        FAILS.append(label)


def wait_cdp(seconds=40):
    for _ in range(seconds * 2):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json/version", timeout=1)
            return True
        except OSError:
            time.sleep(0.5)
    return False


def main():
    scratch = Path(sys.argv[1]).resolve()
    athena = scratch / "athena"
    (athena / "pieces").mkdir(parents=True, exist_ok=True)
    da.ATHENA = athena
    sent = []
    fake_send = lambda host, lines: (sent.extend(lines) or lines, 0, set())  # noqa: E731
    da.sync(send=fake_send)
    check((athena / "pieces" / "review").is_dir() and any((athena / "pieces").glob("*.musicxml")), "sync filled Athena's pieces")
    box = athena / "pieces" / da.OUTBOX
    box.unlink(missing_ok=True)

    copy_json = EXE.parent / "copy.json"
    copy_json.write_text(json.dumps({"machine": "Athena", "data": str(scratch / "data"), "pieces": str(athena / "pieces"),
                                     "practiceOnly": True}), encoding="utf-8")
    env = dict(os.environ, MIDITUTOR_HIDDEN="1", MIDITUTOR_PORT="47813")
    app = subprocess.Popen([str(EXE), "--mute-audio", f"--user-data-dir={scratch / 'ud'}", f"--remote-debugging-port={CDP_PORT}"],
                           env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        check(wait_cdp(), "the practice-only copy starts")
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            page = p.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}").contexts[0].pages[0]
            page.set_viewport_size({"width": 1366, "height": 768})
            page.get_by_role("button", name="Review", exact=True).click(timeout=30000)
            page.get_by_text("Die Gedanken", exact=False).first.click(timeout=30000)
            page.wait_for_selector("[data-testid=review-scan-overlay]", timeout=30000)
            page.wait_for_timeout(1000)
            ov = page.locator("[data-testid=review-scan-overlay]").bounding_box()
            check(ov and ov["width"] > 600 and ov["x"] >= 0 and ov["x"] + ov["width"] <= 1366, "the scan overlay fits 1366 wide", ov)
            page.screenshot(path=str(REPO / "screengrab" / "e2e-athena-review.png"))
            page.mouse.click(ov["x"] + ov["width"] * 0.45, ov["y"] + ov["height"] * 0.5)
            page.wait_for_timeout(1000)
            lines = [json.loads(line) for line in box.read_text(encoding="utf-8").splitlines()] if box.exists() else []
            check([e["kind"] for e in lines] == ["mark"], "a click flags a bar into Athena's outbox", lines)
            check(page.locator("[data-testid=review-accept]").count() == 0, "no Accept button on Athena")
            refusal = page.evaluate("""() => window.tutorBridge.reviewAppend('die-gedanken-sind-frei',
                {kind: 'fingering', measure: 1, staff: 1, onset: 0, midi: 60, digit: '1'}).then(() => 'taken', (e) => String(e))""")
            check("only practises" in refusal, "a fingering change is refused", refusal)
    finally:
        subprocess.run(["taskkill", "/PID", str(app.pid), "/T", "/F"], capture_output=True)  # the whole tree: gpu, renderer
        app.wait(10)
        copy_json.unlink(missing_ok=True)
    before = box.read_bytes() if box.exists() else b""
    sent.clear()
    da.sync(send=fake_send)
    check([e.get("kind") for e in sent] == ["mark"], "the next sync hands the flag home", sent)
    check(box.exists() and box.read_bytes() == before, "and leaves Athena's outbox as it was")
    check(not copy_json.exists(), "copy.json removed from the build")
    print("OK" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
