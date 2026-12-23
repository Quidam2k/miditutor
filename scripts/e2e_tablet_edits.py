"""#8543: his fingers and ties on the tablet's page, in a real browser with its real database, against a scratch Solace.

    e2e_tablet_edits.py [index.html]     default: out/web/index.html of this checkout (npm run build:web)

Headless and muted. The page gets a made-up score and a made-up key, its own browser profile and a scratch folder;
the beacon and the sync run here on that folder. It touches no real score, key or release. Exit 0 = all passed.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts")]
import tablet_beacon  # noqa: E402
from e2e_score_list import FAILS, HEADS, a_score, check, digits_on, pick_note, until  # noqa: E402
from perf_tablet_web import INIT  # noqa: E402
from score_master import Master  # noqa: E402
from score_notes import FINGER, Sheet, with_marks  # noqa: E402
from score_sync import Folder, Sync, Tablet  # noqa: E402

KEY = "e2e-only-" + "k" * 40
PIECE, TITLE = "webtest", "Web Test"
C1, D1, E1, F1, G2, A4 = ((k, FINGER) for k in ("1/1/0/60", "1/1/1/62", "1/1/2/64", "1/1/3/65", "2/1/0/67", "4/1/3/69"))
# The database can be made to fail: that is all this changes in the page.
NO_DATABASE = """
window.__noDatabase = location.hash === '#nodb';
const realOpen = IDBFactory.prototype.open;
IDBFactory.prototype.open = function (...a) { if (window.__noDatabase) throw new Error('no database'); return realOpen.apply(this, a); };
"""
KEPT = """(prefix) => new Promise((resolve, reject) => {
  const open = indexedDB.open('miditutor-web', 1);
  open.onerror = () => reject(open.error);
  open.onsuccess = () => {
    const all = open.result.transaction('kv').objectStore('kv').getAll(IDBKeyRange.bound(prefix, prefix + '\\uffff'));
    all.onsuccess = () => { open.result.close(); resolve(all.result); };
  };
})"""


class Solace(tablet_beacon.Handler):
    """The real beacon; or nobody there; or a stranger with Solace's address, who keeps what he is sent."""
    mode = "home"
    heard: list[tuple[str, str]] = []

    def do_POST(self):
        if self.mode == "home":
            return super().do_POST()
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8", "replace")
        if self.mode == "off":
            self.close_connection = True
            return None
        self.heard.append((self.path, body))
        return self._reply(200, b"signed\n{}", "text/plain")


def bake(home: Path, box: Path, index: Path, port: int) -> None:
    """What build_web.ts writes, for the one made-up piece."""
    web = home / "web"
    web.mkdir()
    shutil.copy(index, web / "index.html")
    score = (box / f"{PIECE}.musicxml").read_bytes()
    manifest = (box / "master" / f"{PIECE}.{hashlib.sha256(score).hexdigest()[:16]}.json").read_bytes()
    piece = {"file": f"{PIECE}.musicxml", "title": TITLE, "musicxml": score.decode(),
             "built": {"tag": hashlib.sha256(manifest).hexdigest()[:16], "manifest": json.loads(manifest)}}
    baked = {"builtAt": "e2e", "pieces": [piece], "beacon": f"http://127.0.0.1:{port}/beacon", "editsKey": KEY}
    (web / "pieces.js").write_text(f"window.__TUTOR_WEB__ = {json.dumps(baked)};\n", encoding="utf-8")
    (web / "stamp.js").write_text('window.__TUTOR_STAMP__ = "e2e";\n', encoding="utf-8")


def main() -> int:
    from playwright.sync_api import sync_playwright
    index = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "out" / "web" / "index.html"
    if not index.is_file() or "/tablet/sync" not in index.read_text(encoding="utf-8"):
        sys.exit(f"{index} is missing, or was built before #8543: npm run build:web")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        home = Path(tmp)
        pc, box, key = home / "pc", home / "box", home / "key"
        pc.mkdir()
        box.mkdir()
        key.write_text(KEY)
        (pc / f"{PIECE}.musicxml").write_bytes(with_marks(a_score(TITLE), {A4: "5"}))
        tablet_beacon.LOG_PATH = home / "beacon.log"
        Solace.TABLET_BOX, Solace.EDITS_KEY_FILE = box, key
        server = ThreadingHTTPServer(("127.0.0.1", 0), Solace)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        master = Master(home / "list.db", new=True)
        said: list[str] = []
        sync = Sync(master, [Folder("pc", pc), Tablet("tablet", box)], said.append)
        sync.round()
        bake(home, box, index, server.server_address[1])
        try:
            with sync_playwright() as pw:
                scenes(pw, home, master, sync, server.server_address[1])
            bad = [line for line in said if "can't" in line or "left alone" in line]
            check(not bad, "nothing the sync couldn't do", bad)
        finally:
            server.shutdown()
            server.server_close()
            master.db.close()
    print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
    return 1 if FAILS else 0


def scenes(pw, home: Path, master: Master, sync: Sync, port: int) -> None:
    pc, box = home / "pc" / f"{PIECE}.musicxml", home / "box"
    errors: list[str] = []
    strays: list[str] = []

    def start(at: str = ""):
        """The browser from nothing, on the same profile, as after a night in a drawer."""
        context = pw.chromium.launch_persistent_context(str(home / "profile"), headless=True, args=["--mute-audio"],
                                                        viewport={"width": 1280, "height": 800}, has_touch=True)
        context.add_init_script(script=INIT + "\n;\n" + NO_DATABASE)

        def elsewhere(route) -> None:
            strays.append(route.request.url)
            route.abort()
        context.route(lambda url: not url.startswith(("file:", "data:", "blob:", f"http://127.0.0.1:{port}/")), elsewhere)
        page = context.pages[0] if context.pages else context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto((home / "web" / "index.html").as_uri() + at)
        page.get_by_role("button", name="Score", exact=True).click()
        select = page.get_by_test_id("piece-select")
        select.wait_for(timeout=30000)
        select.select_option(value=f"file:{PIECE}.musicxml")
        page.wait_for_function("() => document.querySelectorAll(" + HEADS + ").length === 16", timeout=30000)
        page.wait_for_timeout(800)
        return context, page

    def shows(*digits: str, seconds: float = 15) -> bool:
        return until(lambda: digits_on(page) == list(digits), seconds)

    def tap(nth: int, digit: str) -> None:
        pick_note(page, nth)
        page.locator("[data-testid=finger-picker] button", has_text=digit).first.click()

    def look_again() -> None:
        """He comes back to the page: it asks Solace two seconds later."""
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")

    def kept() -> list[dict]:
        return page.evaluate(KEPT, "tap:")

    def brought() -> set[str]:
        return {json.loads(f.read_text())["id"] for f in (box / "edits").glob("*-*.json")}

    def all_brought() -> bool:
        look_again()
        return until(lambda: {t["id"] for t in kept()} == brought(), 20)

    def in_score() -> dict:
        return Sheet(pc.read_bytes()).marks()

    def has_built() -> bool:
        """The page keeps the very score the list built last."""
        look_again()
        return until(lambda: [s["musicxml"].encode() for s in page.evaluate(KEPT, "score:")] == [pc.read_bytes()], 20)

    def line() -> str:
        there = page.get_by_test_id("edit-lines")
        return there.inner_text() if there.count() else ""

    # 1. A tap: on screen, in the browser's database, on Solace, in the score, and back.
    context, page = start()
    check(shows("5"), "the 5 already in the score is on screen", digits_on(page))
    tap(0, "3")
    check(shows("3", "5", seconds=5), "his tap is on screen", digits_on(page))
    check(until(lambda: len(kept()) == 1, 5), "and in the browser's database", kept())
    check(all_brought(), "it is brought to Solace", (kept(), brought()))
    sync.round()
    check(in_score() == {C1: "3", A4: "5"}, "the next round puts it in the score", in_score())
    check(has_built() and shows("3", "5"), "the new score comes to the page; the finger is there once", digits_on(page))

    # 2. Nothing moves while he plays.
    def note_from_mac() -> None:
        assert master.receive({"id": "mac1", "piece": PIECE, "notes": master.head(PIECE), "device": "mac-1", "counter": 1,
                               "made": int(time.time() * 1000), "master": master.ids[-1], "seen": master.settle(PIECE).number,
                               "marks": [{"id": "mac1/0", "kind": FINGER, "value": "4", "measure": 1, "staff": 1, "onset": 1.0, "midi": 62}]}) == "stored"
    play = "() => window.__fakeMidiChord([48], [48], 30)"
    page.evaluate(play)
    note_from_mac()
    sync.round()
    look_again()
    moved = False
    for _ in range(16):
        page.evaluate(play)
        page.wait_for_timeout(500)
        moved = moved or digits_on(page) != ["3", "5"]
    check(not moved and page.evaluate("() => window.__TUTOR_WEB_NOTE_COUNT__") > 10, "nothing changes on screen while he plays", digits_on(page))
    page.wait_for_timeout(6000)
    check(has_built() and shows("3", "4", "5"), "the next pause brings the finger from the Mac", digits_on(page))

    # 3. Solace is off, and the browser is closed in between.
    Solace.mode = "off"
    tap(2, "1")
    check(until(lambda: len(kept()) == 2, 5), "with Solace off his tap is in the database", kept())
    context.close()
    context, page = start()
    check(shows("3", "4", "1", "5"), "after the browser starts afresh it is there", digits_on(page))
    check(until(lambda: "1 change saved on this tablet, not copied to Solace yet." in line(), 100), "and he is told where it is kept", line())

    # 4. Away from home: somebody else has Solace's address.
    Solace.mode = "stranger"
    tap(3, "2")
    check(until(lambda: len(kept()) == 3, 5), "away from home his tap is in the database", kept())
    look_again()
    asked = until(lambda: any(path == "/tablet/sync" for path, _ in Solace.heard), 20)
    page.wait_for_timeout(4000)
    asks = [json.loads(body.split("\n", 1)[1]) for path, body in Solace.heard if path == "/tablet/sync"]
    check(asked and all(m["taps"] == [] and m["have"] == {} for m in asks), "a stranger only gets the empty question", asks)
    secret = [PIECE, TITLE, KEY, *(t["id"] for t in kept())]
    told = [word for _, body in Solace.heard for word in secret if word in body]
    check(not told, "no tap, piece, title or key in anything he was sent", told)
    check(shows("3", "4", "1", "2", "5") and len(brought()) == 1, "both taps wait on the tablet", (digits_on(page), brought()))

    # 5. Home again.
    Solace.mode = "home"
    check(all_brought(), "at home both are brought", (kept(), brought()))
    sync.round()
    check(in_score() == {C1: "3", D1: "4", E1: "1", F1: "2", A4: "5"}, "and are in the score", in_score())
    check(has_built() and shows("3", "4", "1", "2", "5"), "and on screen, each once", digits_on(page))
    check(until(lambda: line() == "", 40), "the line is gone", line())

    # 6. Taking one away.
    pick_note(page, 0)
    page.locator("[data-testid=finger-picker] button", has_text="×").first.click()
    check(shows("4", "1", "2", "5", seconds=5) and all_brought(), "a finger taken away is gone from the screen, and brought", digits_on(page))
    sync.round()
    check(C1 not in in_score() and has_built() and shows("4", "1", "2", "5"), "gone from the score, and it stays away", (in_score(), digits_on(page)))

    # 7. The database can't be opened: he is told, and everything is back once it can.
    Solace.mode = "off"
    tap(4, "2")
    check(until(lambda: len(kept()) == 5, 5), "one more tap, not brought yet", len(kept()))
    context.close()
    context, page = start("#nodb")
    check(until(lambda: "can't be read just now, so some may not show. Trying again." in line(), 40), "a database that won't open: he is told", line())
    page.evaluate("() => { window.__noDatabase = false; }")
    check(shows("4", "1", "2", "2", "5", seconds=40), "once it opens, all his marks are back by themselves", digits_on(page))
    Solace.mode = "home"
    check(all_brought(), "and the last tap is brought", (len(kept()), len(brought())))
    sync.round()
    check(in_score() == {D1: "4", E1: "1", F1: "2", G2: "2", A4: "5"}, "the score has every mark", in_score())
    context.close()

    odd = [f.relative_to(box).as_posix() for f in box.rglob("*") if f.is_file() and f.parent.name not in ("edits", "master", "before")
           and f.name not in ("clock.json", f"{PIECE}.musicxml")]
    check(not odd, "nothing else in the tablet's folder", odd)
    check(not errors, "no errors in the page", errors[:3])
    check(not strays, "the page asked nobody else", strays[:3])


if __name__ == "__main__":
    sys.exit(main())
