"""flatten_photo.py on made-up pages: bent, tilted, unevenly lit staves on a dark desk (#8698)."""
from pathlib import Path
import sys

import numpy as np
from PIL import Image
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import flatten_photo as F  # noqa: E402
import review_layout as R  # noqa: E402

W, H, SPACE = 1500, 1300, 12
BARS = (0, .37, .7, 1)      # where the barlines stand, as a share of the staff


def photo(systems=2, staves=2, desk=True, bend=10, drop=None, bars=BARS, last_width=1, spoil=None):
    """A page photographed at an angle: lines bow and slope, edges lean, light falls off to the right."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    # where each photo pixel sits on the flat page
    u = xx + .03 * (yy - H / 2)
    v = yy + bend * np.sin(xx / W * np.pi) + .012 * (xx - W / 2)
    ink = np.zeros((H, W), np.float32)
    line = lambda at, axis, half=.9: np.clip(half + .5 - np.abs(axis - at), 0, 1)
    left, right = 170, 1290
    number = 0
    for n in range(systems):
        top = 250 + n * 420
        end = left + (right - left) * (last_width if n == systems - 1 else 1)
        for k in range(staves):
            number += 1
            if number == drop:
                continue
            for i in range(5):
                ink = np.maximum(ink, line(top + k * 130 + i * SPACE, v) * ((u >= left) & (u <= end)))
        bottom = top + (staves - 1) * 130 + 4 * SPACE
        for share in bars:
            ink = np.maximum(ink, line(left + share * (end - left), u) * ((v >= top) & (v <= bottom)))
    paper = 235 - 40 * xx / W
    gray = paper * (1 - .6 * ink)
    if spoil:
        gray = spoil(gray, xx)
    if desk:
        beside = (u < 60) | (u > 1400) | (v < 60)
        gray = np.where(beside, 90 + 25 * np.sin(yy / 2), gray)     # wood grain, line after line
    return Image.fromarray(np.clip(gray, 0, 255).astype(np.uint8)).convert("RGB")


def read(page, tmp_path):
    page.save(tmp_path / "page.png")
    info, systems, _ = R.analyze_page(tmp_path / "page.png", 2)
    return info, systems


def test_a_bent_photo_reads_like_a_scan(tmp_path):
    info, systems = read(F.flatten(photo()), tmp_path)
    assert info["status"] == "ok" and info["angle"] == 0
    assert [s["bars"] for s in systems] == [3, 3]
    for s in systems:
        width = s["x_right"] - s["x_left"]
        assert [round((x - s["x_left"]) / width, 2) for x in s["barlines"]] == pytest.approx(BARS, abs=.02)
        for staff in s["staves"]:
            assert np.diff(staff) == pytest.approx([F.STAFF_SPACE] * 4, abs=1)


def test_a_full_size_phone_photo_reads_too(tmp_path):
    big = photo()
    info, systems = read(F.flatten(big.resize((big.width * 5 // 2, big.height * 5 // 2), Image.BICUBIC)), tmp_path)
    assert info["status"] == "ok" and [s["bars"] for s in systems] == [3, 3]


def test_the_photo_itself_does_not_read(tmp_path):
    info, systems = read(photo(), tmp_path)
    assert info["status"] == "error" or [s["bars"] for s in systems] != [3, 3]


def test_the_desk_is_left_out():
    page = np.asarray(F.flatten(photo()))
    assert (page[:, -20:] > 250).mean() > .97


def test_a_missing_staff_is_refused():
    with pytest.raises(F.FlattenError, match="3 staves"):
        F.flatten(photo(drop=4))


def test_a_short_last_line_is_refused_not_dropped():
    with pytest.raises(F.FlattenError, match="short piece of staff"):
        F.flatten(photo(last_width=.4))


@pytest.mark.parametrize("spoil", [
    lambda gray, x: np.where(x > 1000, gray * .72, gray),                   # a shadow over the right side
    lambda gray, x: np.where((x > 1000) & (x < 1040), 245, gray),           # a stripe of glare
], ids=["shadow", "glare"])
def test_music_cut_short_by_the_light_is_refused(spoil):
    with pytest.raises(F.FlattenError, match="goes on past"):
        F.flatten(photo(spoil=spoil))


def test_staves_that_no_barline_joins_are_refused():
    with pytest.raises(F.FlattenError, match="no barlines join"):
        F.flatten(photo(bars=()))


@pytest.mark.parametrize("slant", [0, 3])
def test_a_line_with_only_a_final_bar_keeps_the_hands_together(slant):
    # the start line and a thin + thick bar: the two at the end must not bend what lies between
    page = np.zeros((301, 2400), np.float32)
    for x, width, lean in ((160, 2, 0), (2222, 2, 0), (2232, 8, slant)):
        for y in range(301):
            at = x + int(round(lean * (y / 300 - .5)))
            page[y, at:at + width] = 1
    lean = F._barline_lean(page, 0, 300)
    assert np.abs(lean(np.arange(160, 2240))).max() <= F.STAFF_SPACE / 4     # it was over two staff spaces


@pytest.mark.parametrize("width, gap", [(1, 3), (2, 2), (2, 3)])
def test_a_close_double_barline_stays_two_lines(width, gap):
    page = np.zeros((301, 100), np.float32)
    page[:, 40:40 + width] = page[:, 40 + width + gap:40 + 2 * width + gap] = 1
    F._ink_barlines(page, 0, 300)
    inked = np.where(page[150] > F.BARLINE_INK)[0]
    assert len(np.split(inked, np.where(np.diff(inked) > 1)[0] + 1)) == 2


def test_no_music_is_refused():
    with pytest.raises(F.FlattenError, match="no staff lines"):
        F.flatten(Image.new("RGB", (900, 900), "white"))


def test_a_refused_page_writes_nothing(tmp_path, capsys):
    photo().save(tmp_path / "a.png")
    photo(drop=4).save(tmp_path / "b.png")
    out = tmp_path / "pages"
    assert F.main([str(out), str(tmp_path / "a.png"), str(tmp_path / "b.png")]) == 1
    assert not out.exists()
    assert "b.png" in capsys.readouterr().err


def test_existing_pages_are_never_overwritten(tmp_path, capsys):
    photo().save(tmp_path / "a.png")
    out = tmp_path / "pages"
    out.mkdir()
    (out / "01.png").write_bytes(b"his page")
    assert F.main([str(out), str(tmp_path / "a.png")]) == 1
    assert (out / "01.png").read_bytes() == b"his page"
    assert "move them away first" in capsys.readouterr().err
