"""#8698 Review: "Play it in Score" goes straight there, or asks first when circles are not saved.

Run against a hidden, muted packaged copy on a scratch COPY of a library and pieces folder,
set up as in e2e_review_flags.py (it saves one test mark):
    MIDITUTOR_CDP=http://localhost:9361 MIDITUTOR_SLUG=saint-louis-blues python scripts/e2e_review_play.py
"""
import os
import sys
from playwright.sync_api import sync_playwright

CDP = os.environ.get("MIDITUTOR_CDP", "http://localhost:9357")
SLUG = os.environ.get("MIDITUTOR_SLUG", "saint-louis-blues")
SHOT = os.environ.get("MIDITUTOR_SHOT")  # folder for a screenshot of the question, optional
FAILS = []


def check(cond, label, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f"  {detail}" if not cond else ""))
    if not cond:
        FAILS.append(label)


with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp(CDP)
    page = browser.contexts[0].pages[0]
    page.set_viewport_size({"width": 1500, "height": 1000})
    tid = page.get_by_test_id

    def open_piece():
        page.get_by_role("button", name="Review", exact=True).click()
        page.wait_for_timeout(500)
        if page.get_by_text("← All pieces").count():
            page.get_by_text("← All pieces").first.click()
        tid(f"review-row-{SLUG}").click()
        page.wait_for_selector("[data-testid=review-scan-overlay]", timeout=30000)
        tid("review-play").wait_for()
        page.wait_for_timeout(1500)

    def circle(share):
        tid("review-scan-overlay").scroll_into_view_if_needed()  # the last mark's note box took the focus and scrolled
        b = tid("review-scan-overlay").bounding_box()
        x, y = b["x"] + b["width"] * share, b["y"] + b["height"] * 0.4
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 15, y + 5, steps=4)
        page.mouse.move(x + 28, y + 8, steps=4)
        page.mouse.up()
        page.wait_for_timeout(500)

    def on_score():
        page.wait_for_timeout(4000)
        pick = tid("piece-select")
        return pick.count() > 0 and pick.is_visible() and SLUG in pick.input_value()

    def unsaved():
        return tid("review-pending-mark").count()

    def saved():
        return page.get_by_role("button", name="Withdraw", exact=True).count()

    open_piece()
    before = saved()
    tid("review-play").click()
    check(tid("review-leave").count() == 0, "no circles: no question")
    check(on_score(), "no circles: straight to the piece in Score")

    open_piece()
    circle(0.2)
    one = unsaved()
    circle(0.8)
    n = unsaved()
    check(one >= 1 and n > one, "two circles drawn", (one, n))
    tid("review-play").click()
    page.wait_for_timeout(500)
    text = tid("review-leave").inner_text()
    check(text.startswith(f"{n} marks aren't saved yet."), "asks, with the count", text)
    check(tid("review-piece").is_visible() and unsaved() == n, "still on the page, circles kept")
    if SHOT:
        page.screenshot(path=os.path.join(SHOT, "review-leave.png"))
    tid("review-leave-stay").click()
    page.wait_for_timeout(300)
    check(tid("review-leave").count() == 0 and unsaved() == n, "Stay here keeps the circles")

    tid("review-play").click()
    tid("review-leave-drop").click()
    check(on_score(), "Play without saving opens the piece in Score")
    open_piece()
    check(saved() == before and unsaved() == 0, "and nothing was saved", saved())

    circle(0.5)
    n = unsaved()
    tid("review-play").click()
    tid("review-leave-save").click()
    check(on_score(), "Save and play opens the piece in Score")
    open_piece()
    check(n > 0 and saved() == before + n, "and the circle was saved", (before, n, saved()))

print("ALL PASS" if not FAILS else f"{len(FAILS)} FAIL: {FAILS}")
sys.exit(1 if FAILS else 0)
