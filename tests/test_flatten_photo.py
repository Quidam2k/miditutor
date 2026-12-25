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


def photo(systems=2, staves=2, desk=True, bend=10, drop=None):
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
        for k in range(staves):
            number += 1
            if number == drop:
                continue
            for i in range(5):
                ink = np.maximum(ink, line(top + k * 130 + i * SPACE, v) * ((u >= left) & (u <= right)))
        bottom = top + (staves - 1) * 130 + 4 * SPACE
        for share in BARS:
            ink = np.maximum(ink, line(left + share * (right - left), u) * ((v >= top) & (v <= bottom)))
    paper = 235 - 40 * xx / W
    gray = paper * (1 - .6 * ink)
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
