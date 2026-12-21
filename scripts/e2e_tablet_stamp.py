"""#8301 headless check of the built tablet copy: an open tutor tab reloads on coming back into view only
when stamp.js names a newer build (the launcher now brings the tab forward instead of opening a new one).
    <python with playwright> scripts/e2e_tablet_stamp.py out/web     (after npm run build:web). Exit 0 = PASS.
"""
import shutil, sys, tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright
src = Path(sys.argv[1])
d = Path(tempfile.mkdtemp())
for f in ("index.html", "pieces.js", "stamp.js"):
    shutil.copy(src / f, d / f)
fails = []
with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True, args=["--mute-audio"])
    page = b.new_page()
    loads = []
    page.on("load", lambda: loads.append(1))
    page.goto((d / "index.html").as_uri())
    page.wait_for_timeout(3000)
    built = page.evaluate("window.__TUTOR_WEB__.builtAt")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(2000)
    if len(loads) != 1: fails.append(f"same build reloaded ({len(loads)} loads)")
    if page.evaluate("window.__TUTOR_STAMP__") != built: fails.append("stamp.js?query not read")
    (d / "stamp.js").write_text('window.__TUTOR_STAMP__ = "2099-01-01T00:00:00Z";\n')
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(4000)
    if len(loads) != 2: fails.append(f"newer build did not reload ({len(loads)} loads)")
    (d / "stamp.js").unlink()  # an older deploy without stamp.js: no reload, no error
    page.wait_for_timeout(2000)
    n = len(loads)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(2000)
    if len(loads) != n: fails.append("reloaded with no stamp.js")
    b.close()
print("FAILED: " + "; ".join(fails) if fails else "ALL PASS")
sys.exit(1 if fails else 0)
