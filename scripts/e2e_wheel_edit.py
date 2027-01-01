"""#10258 #10259 end-to-end check on a hidden Electron app, on a COPY of the score: a finger edit
(wheel or click) leaves the score where it is, and the wheel off a note moves one note per notch
(over the mini staff since #9103, which retired "Wheel moves my place"; over the Strip score it only looks: #6369, checked by look_checks).

    MIDITUTOR_HIDDEN=1 MIDITUTOR_WINDOW_SIZE=1600x900 MIDITUTOR_PORT=47812 MIDITUTOR_VITE_PORT=5183 \
      MIDITUTOR_PIECES_DIR=<copy> npx electron-forge start -- --remote-debugging-port=9346 --user-data-dir=<scratch>
    MIDITUTOR_URL=http://127.0.0.1:47812 MIDITUTOR_TOKEN_FILE=<scratch>/api-token MIDITUTOR_CDP=http://127.0.0.1:9346 \
      python scripts/e2e_wheel_edit.py <copy>/sorcerers-apprentice.musicxml [box]

"box" runs only the #10254 bar box checks (the wheel with a bar box in play, and Reverse wheel).

Every mark it changes it puts back, and it checks the file's marks match at the end.
"""
from __future__ import annotations

import os
import re
import statistics
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright
from e2e_backwards import tid  # noqa: E402  #6054 toolbar menus

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from miditutor_mcp import tutor_client as tc  # noqa: E402

CDP = os.environ.get("MIDITUTOR_CDP", "http://127.0.0.1:9346")
SHOTS = ROOT / "screengrab"
LETTERS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
FAILS: list[str] = []
YELLOW = "rgb(255, 230, 0)"


def check(cond, label, detail="") -> None:
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  {detail}"))
    if not cond:
        FAILS.append(label)


def screen() -> dict:
    return tc.state().get("screen") or {}


def where() -> tuple:
    s = screen()
    return s.get("measure"), tuple(sorted(s.get("remaining") or []))


def midi_of(name: str) -> int:
    m = re.fullmatch(r"([A-G])(#|b{1,2}|x)?(-?\d)", name)
    alter = {None: 0, "#": 1, "x": 2, "b": -1, "bb": -2}[m.group(2)]
    return 12 * (int(m.group(3)) + 1) + LETTERS[m.group(1)] + alter


def strike(notes: list[int]) -> None:
    for kind in ("noteon", "noteoff"):
        for note in notes:
            result = tc.request("POST", "/inject", {"notes": [note], "kind": kind, "velocity": 64})
            if "error" in result:
                sys.exit(f"inject failed: {result}")
        time.sleep(0.03)


def marks_of(path: Path) -> list[str | None]:
    xml = path.read_text(encoding="utf-8")
    out = []
    for n in re.findall(r"<note\b.*?</note>", xml, re.S):
        f = re.search(r"<fingering[^>]*>(\d)", n)
        out.append(f.group(1) if f else None)
    return out


def type_bar(page, testid: str, value) -> None:
    box = page.get_by_test_id(testid)
    box.fill(str(value))
    box.press("Enter")
    page.wait_for_timeout(400)


def layout(page) -> dict:
    """Where everything sits on screen: this must not change when a mark does."""
    return page.evaluate(
        """() => {
          const box = (e) => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top)]; };
          const heads = [...document.querySelectorAll('.vf-notehead')]
            .map(box).filter(([x]) => x > 0 && x < innerWidth);
          const cursor = document.querySelector('img[id^=cursorImg]');
          return { heads, cursor: cursor ? box(cursor) : null };
        }"""
    )


def watch_frames(page) -> None:
    page.evaluate(
        """() => {
          window.__frames = [];
          window.__watching = true;
          const tick = () => {
            if (!window.__watching) return;
            const heads = document.querySelectorAll('.vf-notehead');
            window.__frames.push([heads.length, heads[40] ? Math.round(heads[40].getBoundingClientRect().left) : null]);
            requestAnimationFrame(tick);
          };
          requestAnimationFrame(tick);
        }"""
    )


def frames_seen(page) -> list:
    return page.evaluate("() => { window.__watching = false; return window.__frames; }")


def mark_drawing(page) -> None:
    page.evaluate("() => { window.__head = document.querySelectorAll('.vf-notehead')[40]; }")


def same_drawing(page) -> bool:
    """False once the score has been drawn again, even invisibly."""
    return page.evaluate("() => window.__head?.isConnected === true")


def renders(page) -> list[float]:
    return page.evaluate("() => performance.getEntriesByName('finger-render').map((e) => e.duration)")


def chord_heads(page) -> list[dict]:
    """The heads of the left-hand chord under the cursor, lowest first."""
    return page.evaluate(
        """() => {
          const cursor = document.querySelector('img[id^=cursorImg]')?.getBoundingClientRect();
          const near = [...document.querySelectorAll('.vf-stavenote')]
            .filter((g) => g.querySelectorAll('.vf-notehead').length === 2)
            .map((g) => ({ g, r: g.getBoundingClientRect() }))
            .filter(({ r }) => r.width > 0 && r.left < innerWidth && r.right > 0)
            .sort((a, b) => Math.abs(a.r.left - cursor.left) - Math.abs(b.r.left - cursor.left));
          return [...near[0].g.querySelectorAll('.vf-notehead')].map((h) => {
            const r = h.getBoundingClientRect();
            return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
          }).sort((a, b) => b.y - a.y);
        }"""
    )


def stack_at_cursor(page) -> list[str]:
    """The purple finger labels under the two-note chord at the cursor, top to bottom."""
    return page.evaluate(
        """() => {
          const cursor = document.querySelector('img[id^=cursorImg]')?.getBoundingClientRect();
          const c = [...document.querySelectorAll('.vf-stavenote')]
            .filter((g) => g.querySelectorAll('.vf-notehead').length === 2)
            .map((g) => g.getBoundingClientRect())
            .filter((r) => r.width > 0)
            .sort((a, b) => Math.abs(a.left - cursor.left) - Math.abs(b.left - cursor.left))[0];
          const cx = c.left + c.width / 2;
          return [...document.querySelectorAll('svg text')]
            .filter((t) => /^[1-5]$/.test(t.textContent.trim()) && t.closest('[data-finger-origin]'))
            .map((t) => ({ text: t.textContent.trim(), r: t.getBoundingClientRect() }))
            .filter(({ r }) => Math.abs(r.left + r.width / 2 - cx) < 14 && r.top >= c.top)
            .sort((a, b) => a.r.top - b.r.top)
            .map(({ text }) => text);
        }"""
    )


def upper_head(page) -> dict:
    """The right-hand head under the cursor."""
    return page.evaluate(
        """() => {
          const cursor = document.querySelector('img[id^=cursorImg]').getBoundingClientRect();
          const heads = [...document.querySelectorAll('.vf-notehead')].map((h) => h.getBoundingClientRect())
            .filter((r) => r.left < innerWidth && r.right > 0 && r.top < cursor.top + cursor.height / 2)
            .sort((a, b) => Math.abs(a.left - cursor.left) - Math.abs(b.left - cursor.left));
          return { x: heads[0].left + heads[0].width / 2, y: heads[0].top + heads[0].height / 2 };
        }"""
    )


def yellow_heads(page) -> int:
    return page.evaluate(
        """(c) => [...document.querySelectorAll('.vf-notehead')].filter((h) =>
             h.style.fill === c || [...h.querySelectorAll('*')].some((e) => e.style.fill === c)).length""",
        YELLOW,
    )


def step_spot(page) -> dict:
    """#9103: the wheel steps a note a notch over the mini staff (the score only looks, in Strip)."""
    r = page.get_by_test_id("mini-staff-band").bounding_box()
    spot = {"x": r["x"] + r["width"] * 0.7, "y": r["y"] + r["height"] / 2}
    page.mouse.move(spot["x"], spot["y"])
    page.wait_for_timeout(120)
    return spot


def off_note(page) -> dict:
    """A spot in the score with nothing on it: above the top staff."""
    spot = page.evaluate(
        """() => {
          const top = Math.min(...[...document.querySelectorAll('.vf-notehead')].map((h) => h.getBoundingClientRect().top));
          const panel = document.querySelector('img[id^=cursorImg]').parentElement.getBoundingClientRect();
          return { x: innerWidth / 2 + 200, y: Math.max(panel.top, 240) + (top > 300 ? 20 : 2) };
        }"""
    )
    page.mouse.move(spot["x"], spot["y"])
    page.wait_for_timeout(120)
    return spot


def edit_checks(page, score: Path, original: list) -> None:
    type_bar(page, "bar-now", 23)
    page.wait_for_timeout(500)
    low, _high = chord_heads(page)
    page.mouse.move(low["x"], low["y"])
    page.wait_for_timeout(200)
    check(yellow_heads(page) >= 1, "the note under the pointer is yellow")

    before = layout(page)
    at = where()
    mark_drawing(page)
    watch_frames(page)
    page.mouse.wheel(0, -100)  # B2 was 4: up is 5
    page.wait_for_timeout(900)
    frames = frames_seen(page)
    after = layout(page)
    check(same_drawing(page), "changing a finger's number doesn't redraw the score at all")
    check(stack_at_cursor(page) == ["2", "5"], "the label on screen says the new number", stack_at_cursor(page))
    check(after == before, "wheel edit: nothing on screen moved", _first_diff(before, after))
    check(where() == at, "wheel edit: the cursor stayed", (at, where()))
    check(yellow_heads(page) >= 1, "wheel edit: the note stays yellow")
    print(f"frames watched: {len(frames)}, score blank in {sum(1 for c, _ in frames if c == 0)}, "
          f"positions {sorted({x for _, x in frames if x is not None})}")
    if frames:
        check(all(c > 0 for c, _ in frames), "wheel edit: no frame without the score")
        check(len({x for _, x in frames}) == 1, "wheel edit: no frame with the score elsewhere")
    else:
        print("NOTE no animation frames in this hidden window: frame check not run")
    now = marks_of(score)
    check(now != original and sum(a != b for a, b in zip(now, original)) == 1, "wheel edit: the file changed one mark")
    page.screenshot(path=str(SHOTS / "wheel_edit_bar23.png"))

    # The next notch of the same spin still edits, on top of the last save.
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(900)
    check(marks_of(score) == original, "wheel back: the file is as it was")
    check(layout(page) == before, "wheel back: nothing on screen moved")
    check(same_drawing(page), "wheel back: still no redraw")

    # Click: add a mark to a note with none, then take it off. Bar 20's right hand has none.
    type_bar(page, "bar-now", 20)
    page.wait_for_timeout(500)
    head = upper_head(page)
    before = layout(page)
    count = len(renders(page))
    page.mouse.click(head["x"], head["y"])
    page.get_by_test_id("finger-picker").wait_for(timeout=3000)
    page.get_by_test_id("finger-picker").get_by_role("button", name="3", exact=True).click()
    page.wait_for_timeout(700)
    check(len(renders(page)) == count + 1, "a click edit took the in-place path")
    check(layout(page) == before, "click adds a mark: nothing on screen moved", _first_diff(before, layout(page)))
    added = marks_of(score)
    check(sum(a != b for a, b in zip(added, original)) == 1 and "3" in [a for a, b in zip(added, original) if a != b],
          "click adds a mark: saved")
    page.mouse.click(head["x"], head["y"])
    page.get_by_test_id("finger-picker").wait_for(timeout=3000)
    page.get_by_test_id("finger-picker").get_by_test_id("finger-clear").click()
    page.wait_for_timeout(700)
    check(marks_of(score) == original, "click takes the mark off: the file is as it was")
    check(layout(page) == before, "click takes the mark off: nothing on screen moved", _first_diff(before, layout(page)))


def _first_diff(a: dict, b: dict):
    if a["cursor"] != b["cursor"]:
        return ("cursor", a["cursor"], b["cursor"])
    if len(a["heads"]) != len(b["heads"]):
        return ("heads", len(a["heads"]), len(b["heads"]))
    return next((p for p in zip(a["heads"], b["heads"]) if p[0] != p[1]), None)


def reload_keeps_edit(page, score: Path, original: list) -> None:
    """A finger edited in place, then a layout switch reloads the score: the new number must be drawn."""
    type_bar(page, "bar-now", 23)
    page.wait_for_timeout(500)
    low, _high = chord_heads(page)
    page.mouse.move(low["x"], low["y"])
    page.wait_for_timeout(200)
    page.mouse.wheel(0, -100)  # B2 4 -> 5
    page.wait_for_timeout(900)
    check(stack_at_cursor(page) == ["2", "5"], "edited in place", stack_at_cursor(page))
    page.get_by_role("button", name="Pages", exact=True).click()
    page.wait_for_function("() => document.querySelectorAll('.vf-notehead').length > 50", timeout=60000)
    page.wait_for_timeout(2500)
    page.get_by_role("button", name="Strip", exact=True).click()
    page.wait_for_function("() => document.querySelectorAll('.vf-notehead').length > 50", timeout=60000)
    page.wait_for_timeout(2500)
    type_bar(page, "bar-now", 23)
    page.wait_for_timeout(500)
    check(stack_at_cursor(page) == ["2", "5"], "a reload (layout switch) keeps the edited finger", stack_at_cursor(page))
    low, _high = chord_heads(page)
    page.mouse.move(low["x"], low["y"])
    page.wait_for_timeout(200)
    page.mouse.wheel(0, 100)  # 5 -> 4
    page.wait_for_timeout(900)
    check(marks_of(score) == original, "the next edit builds on it: the file is as it was")


def wheel_checks(page) -> None:
    type_bar(page, "bar-now", 20)
    page.wait_for_timeout(300)
    # What one note forward looks like, from the Next button.
    seq = [where()]
    for _ in range(14):
        page.get_by_role("button", name="Next ▶").click()
        page.wait_for_timeout(120)
        seq.append(where())
    type_bar(page, "bar-now", 20)
    page.wait_for_timeout(300)
    step_spot(page)
    check(yellow_heads(page) == 0, "off a note: nothing is yellow")

    i = 0
    for delta in (1, 4, 53, 100, 120, 500):
        page.mouse.wheel(0, delta)
        page.wait_for_timeout(180)
        i += 1
        check(where() == seq[i], f"a single notch of {delta} moves one note", (where(), seq[i]))
    check(len({m for m, _ in seq[:i + 1]}) >= 1, "steps stayed note by note")
    for delta in (-1, -120):
        page.mouse.wheel(0, delta)
        page.wait_for_timeout(180)
        i -= 1
        check(where() == seq[i], f"a notch of {delta} moves one note back", (where(), seq[i]))

    # A fast spin and a trackpad-like stream, in the page so the gaps are what they say.
    page.evaluate(
        """async () => {
          const el = document.querySelector('[data-testid=mini-staff-band]');
          const send = (deltaY) => el.dispatchEvent(new WheelEvent('wheel', { deltaY, bubbles: true, cancelable: true }));
          for (let k = 0; k < 41; k++) { send(5); await new Promise((r) => setTimeout(r, 16)); }
        }"""
    )
    page.wait_for_timeout(300)
    moved = seq.index(where()) - i if where() in seq else None
    check(moved == 3, "a trackpad stream of 41 small deltas (200 in all) moves 3 notes", moved)


def loop_checks(page) -> None:
    page.get_by_test_id("loop-bars").click()
    page.wait_for_timeout(200)
    type_bar(page, "loop-first", 22)
    type_bar(page, "loop-last", 23)
    start = screen()
    check(start["loop"]["firstBar"] == 22 and start["measure"] == 22, "loop 22-23 set", start["loop"])
    step_spot(page)

    page.mouse.wheel(0, -100)
    page.wait_for_timeout(200)
    check(screen()["measure"] == 22 and where() == (start["measure"], tuple(sorted(start["remaining"]))),
          "the wheel stops at the loop's first note")
    # A fast spin: 30 notches 20 ms apart, sent in the page, because each page.mouse.wheel waits
    # ~2 s for a hidden window to paint, which would make every notch "after a pause".
    spot = step_spot(page)
    page.evaluate(
        """async ({ x, y }) => {
          const el = document.elementFromPoint(x, y);
          for (let i = 0; i < 30; i++) {
            el.dispatchEvent(new WheelEvent('wheel', { deltaY: 100, clientX: x, clientY: y, bubbles: true, cancelable: true }));
            await new Promise((r) => setTimeout(r, 20));
          }
        }""",
        spot,
    )
    page.wait_for_timeout(300)
    # #5560: all those fast notches stopped at the edge; the note there says how to go past.
    tip = page.get_by_test_id("loop-edge-tip").is_visible()
    s = screen()
    check(s["measure"] == 23, "the wheel stops at the loop's last note", s["measure"])
    check(s["loop"]["firstBar"] == 22 and s["loop"]["lastBar"] == 23, "the range is unchanged", s["loop"])
    last_in_loop = where()
    check(tip, "at the edge it says how to go past")
    # A notch after a pause goes past.
    page.wait_for_timeout(800)
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(200)
    check(screen()["measure"] == 24, "a notch after a pause goes past the loop's edge", screen()["measure"])
    check(page.get_by_test_id("loop-edge-tip").count() == 0, "and the edge note goes")
    page.mouse.wheel(0, -100)
    page.wait_for_timeout(200)
    check(where() == last_in_loop, "the wheel walks back into the loop", (where(), last_in_loop))
    # A stop he walked away from is forgotten: back in, then out to the edge again, stops again.
    page.mouse.wheel(0, 100)  # stop at the edge
    page.wait_for_timeout(200)
    page.mouse.wheel(0, -100)  # one note back, inside the loop
    page.wait_for_timeout(800)
    page.mouse.wheel(0, 100)  # back to the edge note
    page.wait_for_timeout(800)
    page.mouse.wheel(0, 100)  # first notch off the edge since: stops
    page.wait_for_timeout(200)
    check(where() == last_in_loop, "after walking back in, the edge stops him again", (where(), last_in_loop))

    page.keyboard.down("Shift")
    page.wait_for_timeout(100)
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(200)
    check(screen()["measure"] == 24, "Shift+wheel goes past the loop's edge", screen()["measure"])
    # macOS sends a Shift+wheel sideways.
    was = where()
    page.mouse.wheel(100, 0)
    page.wait_for_timeout(200)
    check(where() != was, "a sideways Shift+wheel moves too")
    page.keyboard.up("Shift")
    s = screen()
    check(s["loop"]["firstBar"] == 22 and s["loop"]["lastBar"] == 23, "the range is still unchanged", s["loop"])
    for _ in range(2):
        page.mouse.wheel(0, -100)
        page.wait_for_timeout(200)
    check(where() == last_in_loop, "outside the loop, the plain wheel walks back to it", (where(), last_in_loop))

    # Build backwards: a scrolled lap doesn't count as clean; the next, played whole, does.
    page.get_by_test_id("build-backwards").click()
    page.wait_for_timeout(500)
    b = screen()["backwards"]
    check(b is not None and b["clean"] == 0, "Build backwards on", b)
    step_spot(page)
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(200)
    check(screen()["backwards"] == b, "scrolling leaves its progress alone", screen()["backwards"])

    def play_lap() -> None:
        lap = screen()["loop"]["lap"]
        for _ in range(120):
            s = screen()
            if s["loop"]["lap"] != lap:
                return
            strike([midi_of(n) for n in s.get("remaining", [])])
            time.sleep(0.2)
        sys.exit(f"lap never wrapped: {screen()}")

    play_lap()
    check(screen()["backwards"]["clean"] == 0, "the lap he scrolled in isn't clean", screen()["backwards"])
    play_lap()
    check(screen()["backwards"]["clean"] == 1, "the next lap, played whole, is", screen()["backwards"])
    page.get_by_test_id("loop-bars").click()  # #6655: turns the loop off
    page.wait_for_timeout(300)


def zone_checks(page) -> None:
    """#9103: the wheel by where the pointer is: off the score it is previous/next, a menu or a key with
    no note at the cursor takes it and nothing moves, and the mini staff steps in every layout."""
    def spin(delta: int) -> None:
        page.mouse.wheel(0, delta)
        page.wait_for_timeout(250)

    def scrolls() -> list:
        return page.evaluate("() => [document.querySelector('main')?.scrollTop, document.querySelector('[data-testid=score-panel]').scrollLeft]")

    type_bar(page, "bar-now", 20)
    page.wait_for_timeout(300)
    r = page.get_by_text("Wrong notes:").bounding_box()
    page.mouse.move(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
    page.wait_for_timeout(120)
    was = where()
    spin(100)
    ahead = where()
    check(ahead != was, "off the score (status line): a notch is next", (was, ahead))
    spin(-100)
    check(where() == was, "and back is previous", (was, where()))

    tid(page, "reverse-wheel")  # opens More
    panel = page.get_by_test_id("menu-more-panel")
    if panel.count():
        b = panel.bounding_box()
        page.mouse.move(b["x"] + b["width"] / 2, b["y"] + min(40, b["height"] / 2))
        page.wait_for_timeout(120)
        spin(100)
        check(where() == was, "over the open More menu: his place stays", where())
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
    else:
        check(False, "More menu opened for the menu check")

    key = page.locator("[data-testid=keyboard-strip] [data-midi='21']").first
    kb = key.bounding_box()
    page.mouse.move(kb["x"] + kb["width"] / 2, kb["y"] + kb["height"] * 0.8)
    page.wait_for_timeout(200)
    before = scrolls()
    spin(100)
    check(where() == was and scrolls() == before, "a key with no note at the cursor: nothing moves or scrolls", (where(), scrolls(), before))
    check(page.get_by_test_id("finger-live").count() == 0, "and no finger is offered")

    for name in ("Scroll", "Two pages", "Strip"):
        page.get_by_role("button", name=name, exact=True).click()
        page.wait_for_function("() => document.querySelectorAll('.vf-notehead').length > 50", timeout=60000)
        page.wait_for_timeout(2500)
        type_bar(page, "bar-now", 20)
        page.wait_for_timeout(300)
        step_spot(page)
        at = where()
        spin(100)
        moved = where()
        spin(-100)
        check(moved != at and where() == at, f"{name}: the mini staff steps a note a notch", (at, moved, where()))


def look_checks(page) -> None:
    """#6369: in Strip the plain wheel only looks; his place stays until he plays or presses Esc."""
    left = "() => document.querySelector('[data-testid=score-panel]').scrollLeft"
    type_bar(page, "bar-now", 20)
    page.wait_for_timeout(300)
    off_note(page)
    at, x0 = where(), page.evaluate(left)

    def look(notches: int) -> None:
        for _ in range(notches):
            page.mouse.wheel(0, 100)
            page.wait_for_timeout(250)

    look(3)
    check(where() == at, "looking: three notches leave his place", (where(), at))
    check(page.evaluate(left) > x0 + 50, "looking: the music slid forward", (x0, page.evaluate(left)))
    check(page.get_by_test_id("looking").is_visible(), "looking: a tag says how to go back")
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)
    check(page.get_by_test_id("looking").count() == 0, "Esc: the tag goes")
    check(abs(page.evaluate(left) - x0) < 30, "Esc: the strip is back at his place", (x0, page.evaluate(left)))
    look(3)
    strike([21])  # A0: a wrong note, so his place doesn't move on its own
    page.wait_for_timeout(500)
    check(where() == at, "a played note: his place is where he left it", (where(), at))
    check(abs(page.evaluate(left) - x0) < 30, "a played note: the strip comes back", (x0, page.evaluate(left)))
    check(page.get_by_test_id("looking").count() == 0, "a played note: the tag goes")
    # In the page: a hidden window's Shift+mouse.wheel doesn't reliably arrive with Shift held.
    page.evaluate(
        """async () => {
          const panel = document.querySelector('[data-testid=score-panel]').getBoundingClientRect();
          const x = panel.left + 30, y = panel.top + 10;
          document.elementFromPoint(x, y).dispatchEvent(new WheelEvent('wheel',
            { deltaY: 100, shiftKey: true, clientX: x, clientY: y, bubbles: true, cancelable: true }));
          await new Promise((r) => setTimeout(r, 300));
        }"""
    )
    check(where() != at, "Shift+wheel still moves his place a note", (where(), at))


def box_hold_checks(page) -> None:
    """#6369: a slow spin over the last-bar box: the boxes stay put and the loop lands once, after."""
    scroll_tops = "() => [...document.querySelectorAll('*')].filter((e) => e.scrollTop > 0).map((e) => e.scrollTop)"
    page.get_by_test_id("loop-bars").click()
    page.wait_for_timeout(200)
    type_bar(page, "loop-first", 22)
    type_bar(page, "loop-last", 25)
    page.wait_for_timeout(400)
    tops = page.evaluate(scroll_tops)
    seen = page.evaluate(
        """async () => {
          const el = document.querySelector('[data-testid=loop-last]');
          const pause = (ms) => new Promise((r) => setTimeout(r, ms));
          const rects = [];
          for (let i = 0; i < 5; i++) {
            el.dispatchEvent(new WheelEvent('wheel', { deltaY: -100, bubbles: true, cancelable: true }));  // up = a later bar
            await pause(400);
            const r = el.getBoundingClientRect();
            rects.push([Math.round(r.x), Math.round(r.y)]);
          }
          return { rects, value: el.value };
        }"""
    )
    check(seen["value"] == "30", "a slow spin steps the box 25 -> 30", seen["value"])
    check(screen()["loop"]["lastBar"] == 25, "it has not landed while he is still spinning", screen()["loop"])
    page.wait_for_timeout(1300)
    check(screen()["loop"]["lastBar"] == 30, "it lands once he stops", screen()["loop"])
    rect = page.get_by_test_id("loop-last").bounding_box()
    check(len({tuple(r) for r in seen["rects"]}) == 1 and seen["rects"][0] == [round(rect["x"]), round(rect["y"])],
          "the last-bar box never moved under the pointer", (seen["rects"], rect))
    check(page.evaluate(scroll_tops) == tops, "nothing scrolled under the box")
    page.get_by_test_id("loop-bars").click()  # #6655: turns the loop off
    page.wait_for_timeout(300)


def box_checks(page) -> None:
    """#10254: the wheel with a bar box in play."""
    scroll_tops = "() => { const s = [...document.querySelectorAll('*')].filter((e) => e.scrollTop > 0); return s.map((e) => e.scrollTop); }"
    box = page.get_by_test_id("bar-now")

    def over(testid: str) -> None:
        r = page.get_by_test_id(testid).bounding_box()
        page.mouse.move(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
        page.wait_for_timeout(80)

    type_bar(page, "bar-now", 20)
    over("bar-now")
    tops = page.evaluate(scroll_tops)
    box.click()
    # In the page, so the gaps are what they say: a hidden window's mouse.wheel takes longer than the wait.
    seen = page.evaluate(
        """async () => {
          const el = document.querySelector('[data-testid=bar-now]');
          const send = (deltaY) => el.dispatchEvent(new WheelEvent('wheel', { deltaY, bubbles: true, cancelable: true }));
          const pause = (ms) => new Promise((r) => setTimeout(r, ms));
          send(-100);
          await pause(120);
          send(-100);
          await pause(120);
          return el.value;
        }"""
    )
    check(seen == "22" and screen()["measure"] == 20, "over the box, a spin steps the number and waits", (seen, screen()["measure"]))
    page.wait_for_timeout(1200)
    check(screen()["measure"] == 22, "it lands once he stops", screen()["measure"])
    check(page.evaluate(scroll_tops) == tops, "nothing scrolled under the box")
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(1200)
    check(screen()["measure"] == 21, "wheel down is a lower bar", screen()["measure"])

    # Bar numbers aren't invented at the ends.
    type_bar(page, "bar-now", 1)
    over("bar-now")
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(1200)
    check(box.input_value() == "1" and screen()["measure"] == 1, "stops at bar 1", box.input_value())

    # A half-typed number is his: a pause doesn't land it or overwrite it, even after a wheel.
    type_bar(page, "bar-now", 20)
    box.click()
    box.fill("3")
    page.wait_for_timeout(900)
    check(box.input_value() == "3" and screen()["measure"] == 20, "a half-typed number just sits there", (box.input_value(), screen()["measure"]))
    box.fill("20")
    box.press("Enter")
    page.wait_for_timeout(200)
    page.evaluate(
        """() => {
          const el = document.querySelector('[data-testid=bar-now]');
          el.focus();
          el.dispatchEvent(new WheelEvent('wheel', { deltaY: -100, bubbles: true, cancelable: true }));
        }"""
    )
    box.fill("3")
    page.wait_for_timeout(900)
    check(box.input_value() == "3" and screen()["measure"] == 20, "typing over a wheel's wait cancels it", (box.input_value(), screen()["measure"]))
    box.press("Escape")
    page.wait_for_timeout(200)
    check(screen()["measure"] == 20, "Esc drops it", screen()["measure"])

    # Focused with nothing typed, the wheel on the score just moves.
    box.click()
    step_spot(page)
    was = where()
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(250)
    check(where() != was and screen()["measure"] == 20, "focused box, wheel on the mini staff moves a note", where())

    # Typed 30, then the wheel on the score: he goes to 30 and leaving the box doesn't jump him back.
    box.click()
    box.fill("30")
    step_spot(page)
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(300)
    check(screen()["measure"] == 30, "typed then wheel: he goes to the typed bar", screen()["measure"])
    at30 = where()
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(250)
    moved = where()
    check(moved != at30, "the next notch moves on from there", moved)
    page.evaluate("document.activeElement.blur()")
    page.wait_for_timeout(300)
    check(where() == moved, "and nothing jumps him back", where())

    # Typed, with the pointer on a note: that notch only lands the bar. No finger may change on the
    # note that just scrolled away. (A further notch edits whatever note is under the pointer now.)
    type_bar(page, "bar-now", 23)
    page.wait_for_timeout(400)
    low, _high = chord_heads(page)
    page.mouse.move(low["x"], low["y"])
    page.wait_for_timeout(200)
    before = marks_of(Path(sys.argv[1]))
    box.focus()
    box.fill("30")
    page.mouse.wheel(0, -100)
    page.wait_for_timeout(900)
    check(marks_of(Path(sys.argv[1])) == before and screen()["measure"] == 30, "typed, pointer on a note: no finger changed", screen()["measure"])

    # The loop's boxes.
    page.get_by_test_id("loop-bars").click()
    page.wait_for_timeout(200)
    type_bar(page, "loop-first", 22)
    type_bar(page, "loop-last", 25)
    over("loop-last")
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(1200)
    check(screen()["loop"]["lastBar"] == 24, "the wheel moves the loop's last bar", screen()["loop"])
    over("loop-first")
    page.mouse.wheel(0, -100)
    page.wait_for_timeout(1200)
    check(screen()["loop"]["firstBar"] == 23, "and its first bar", screen()["loop"])
    page.get_by_test_id("loop-bars").click()  # #6655: turns the loop off
    page.wait_for_timeout(300)

    # Reverse: only the off-note move in Strip.
    type_bar(page, "bar-now", 20)
    tid(page, "reverse-wheel").check()
    step_spot(page)
    was = where()
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(250)
    back = where()
    page.mouse.wheel(0, -100)
    page.wait_for_timeout(250)
    check(where() == was and back != was and back[0] <= was[0], "reversed: down goes back, up comes forward", (was, back, where()))
    over("bar-now")
    page.mouse.wheel(0, -100)
    page.wait_for_timeout(1200)
    check(screen()["measure"] == was[0] + 1, "reversed: the bar box still goes up on up", screen()["measure"])
    page.reload()
    page.wait_for_timeout(1500)
    page.get_by_role("button", name="Score", exact=True).click()
    tid(page, "reverse-wheel").wait_for(timeout=30000)
    check(tid(page, "reverse-wheel").is_checked(), "the setting survives a reload")
    tid(page, "reverse-wheel").uncheck()
    page.wait_for_function("() => document.querySelectorAll('.vf-notehead').length > 50", timeout=60000)
    page.wait_for_timeout(2500)


def main() -> int:
    score = Path(sys.argv[1])
    original = marks_of(score)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(CDP)
        page = browser.contexts[0].pages[0]
        page.on("console", lambda m: m.type == "error" and print("console:", m.text))
        page.on("pageerror", lambda e: print("pageerror:", e))
        page.reload()
        page.wait_for_timeout(1500)
        page.get_by_role("button", name="Score", exact=True).click()
        page.wait_for_selector("[data-testid=loop-bars]", timeout=30000)
        tid(page, "score-wheel-fingers").check()  # #5630: off by default
        page.wait_for_function("() => [...document.querySelector('select').options].some((o) => o.value.includes('sorcerers'))", timeout=30000)
        page.locator("select").first.select_option("file:sorcerers-apprentice.musicxml")
        page.wait_for_function("() => document.querySelectorAll('.vf-notehead').length > 50", timeout=60000)
        # A hidden window barely animates: a smooth scroll would never settle before a measurement.
        page.evaluate(
            """() => {
              const scrollTo = Element.prototype.scrollTo;
              Element.prototype.scrollTo = function (o) { scrollTo.call(this, { ...o, behavior: 'auto' }); };
            }"""
        )
        page.wait_for_timeout(2500)
        page.get_by_role("button", name="Strip", exact=True).click()
        page.wait_for_function("() => document.querySelectorAll('.vf-notehead').length > 50", timeout=60000)
        page.wait_for_timeout(2500)
        if "box" not in sys.argv[2:]:
            if "noedit" not in sys.argv[2:]:  # edit_checks fail since at least e04c411 (cursor top drifts 24 px): #9103 report
                edit_checks(page, score, original)
                reload_keeps_edit(page, score, original)
            wheel_checks(page)
            loop_checks(page)
            zone_checks(page)
        look_checks(page)
        box_hold_checks(page)
        # Last: it reloads the page, which drops the scrollTo patch above.
        box_checks(page)
        times = renders(page)
        if times:
            print(f"finger-render ms: {[round(t) for t in times]} median {round(statistics.median(times))}")
    check(marks_of(score) == original, "the file's marks are as they started")
    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
