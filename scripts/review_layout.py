"""Map each printed system of a scanned piano score to its pixel band, barlines and MusicXML measures.

Usage: review_layout.py [--library DIR] [--force] [--band N] [slug ...]

Reads <library>/<slug>.musicxml and <library>/pages/<slug>/NN.png (300-dpi scans). Writes
review/<slug>.layout.json and review-pages/<slug>/sNN.jpg (one crop per system) under the library,
never the repo. No slugs = every slug that has both scans and a score. Up-to-date slugs are skipped
unless --force. Pages are processed one at a time; there is no multiprocessing.
Each mapped system also lists its `suspects`: the lint's flagged bars (#9764), so review can
jump from one suspect bar to the next. A layout that is current but lacks them only gets them
added (a lint, no page analysis).
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import localcfg  # noqa: E402

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None

DEFAULT_LIBRARY = Path(localcfg.get("library", "MIDITUTOR_LIBRARY", str(Path.home() / "piano" / "library")))
VERSION = 1
DARK_LEVEL = 170            # gray below this counts as ink
ANGLE_RANGE_TENTHS = 20     # deskew search: -2.0..+2.0 degrees in 0.1 steps
LINE_FRAC = 0.5             # staff line row: darkness > this * the darkest row
LINE_ROW_GAP = 1            # merge staff-line rows no further apart than this
STAFF_EVEN = 0.25           # a staff's line gaps are within this fraction of their median
MIN_SPACING, MAX_SPACING = 8, 60   # staff line spacing in px at 300 dpi
BORDER_DARK = 0.5           # a column inked over this fraction of the page is the scan's edge
EXTENT_GAP = 25             # a staff line's ink stretch bridges gaps up to this (not up to a label beside the staff)
BARLINE_DARK = 0.95         # barline candidate: ink fraction through every staff
LENIENT_BARLINE_DARK = 0.9  # ...on the last re-read (4): a line broken by a scan speck still counts (#6491)
BARLINE_GAP = 18            # merge candidate columns no further apart than this
EDGE_TOL = 12               # barline this close to a staff end is kept whatever its scores
EDGE_SPACINGS = 4           # a line this many staff spaces from a staff end is the system edge
COURTESY_SPACINGS = 8       # an unbarred staff tail this short is a courtesy key/time change, not a bar
OUTSIDE_TOL = 12            # drop runs this far outside the staff extent
GAP_MARGIN = 3              # rows skipped next to a staff when measuring the gap between staves
SPACE_MARGIN = 3            # rows skipped next to a line when measuring staff spaces
ISO_NEAR, ISO_FAR = 5, 14   # isolation windows: [x0-FAR, x0-NEAR) and [x1+NEAR, x1+FAR)
CONNECTED_GAPFILL = 0.5     # gapfill needed to call barlines connected between staves
MAX_ISOLATION = 0.25        # unconnected style: barline must be this clean on either side
BAND_SPACINGS = 4           # system band extends this many line spacings past the staves
# Second read (#6487), only for a page the first read fails, or lays out by count although
# its staves join in bigger systems than the score's (a vocal line); other pages never take it,
# so their layouts stay byte-identical.
WIDE_ANGLE_TENTHS = 50      # deskew search -5.0..+5.0: a tilt past 2 degrees pinned the first search
PEAK_PERCENTILE = 99.5      # staff-line darkness is judged against this row percentile, not the darkest row
SCAN_WIDTH = 2550           # 300 dpi letter; a much narrower page (an on-screen render) is scaled up
LOW_RES_WIDTH = 1500        # below this the page is scaled to SCAN_WIDTH and lighter gray counts as ink
LOW_RES_DARK = 230          # its staff lines are anti-aliased across two light-gray rows
LINK_TOL = 8                # staves are one system when a line from this left of their left end
LINK_SPACINGS = 3           # ...to this many staff spaces right of it
LINK_DARK = 0.9             # ...is inked over this fraction of the rows between them
REPEAT_SPACINGS = 10        # a begin-repeat (thick line, then thin) this near a staff start opens the
                            # first bar after the clef and key signature; it is not a bar of its own (#6490)
THICK_RATIO = 1.5           # ...its first line is at least this much wider than its second
RESCUE_SPACINGS = 10        # second read: a band this tall below a lone staff is deskewed on its own (#6489)
RESCUE_MARGIN = 2           # ...starting this many staff spaces below that staff
GAP_JOIN = 1.25             # third read: staves no further apart than this * the page's closest pair join (#6488)
EXTENT_DARK = 100           # ...and a staff's ends are judged on ink this dark, so a gray scan shadow can't stretch it
CROP_SCALE = 0.5            # 300 dpi scan -> 150 dpi crop
JPEG_QUALITY = 85


# ---- small helpers -------------------------------------------------------------------------

def _runs(indices, gap):
    """Group sorted indices into [first, last] runs where neighbours are at most gap apart."""
    out = []
    for i in indices:
        i = int(i)
        if out and i - out[-1][1] <= gap:
            out[-1][1] = i
        else:
            out.append([i, i])
    return out


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _kids(element, name):
    return [c for c in element if _local(c.tag) == name]


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---- MusicXML ------------------------------------------------------------------------------

def read_score(path):
    """Return dict: measures [(position, number attr)] of the first part, breaks, staves_per_system."""
    root = ET.parse(path).getroot()
    parts = _kids(root, "part")
    if not parts:
        raise ValueError("score has no <part>")
    staves = 0
    for part in parts:
        count = 1
        for node in part.iter():
            if _local(node.tag) == "staves" and (node.text or "").strip().isdigit():
                count = int(node.text.strip())
                break
        staves += count
    measures, breaks = [], []
    for pos, measure in enumerate(_kids(parts[0], "measure"), 1):
        measures.append((pos, measure.get("number")))
        new_system = any(c.get("new-system") == "yes" for c in _kids(measure, "print"))
        if pos == 1 or new_system:
            breaks.append(pos)
    return {"measures": measures, "breaks": breaks, "staves_per_system": staves}


def map_measures(scan_counts, xml_breaks, xml_total):
    """Per scan system, (first, last) one-based measure positions or None when not provable."""
    n = len(scan_counts)
    result = [None] * n
    if None not in scan_counts and sum(scan_counts) == xml_total:
        pos = 1
        for i, count in enumerate(scan_counts):
            result[i] = (pos, pos + count - 1)
            pos += count
        return result
    ends_ok = set(xml_breaks) | {xml_total + 1}
    pos, front = 1, 0
    while front < n:
        count = scan_counts[front]
        if count is None or count < 1 or pos + count not in ends_ok:
            break
        result[front] = (pos, pos + count - 1)
        pos += count
        front += 1
    end, back = xml_total + 1, n - 1
    while back >= front:
        count = scan_counts[back]
        start = None if count is None or count < 1 else end - count
        if start is None or start < pos or start not in xml_breaks:
            break
        result[back] = (start, end - 1)
        end = start
        back -= 1
    return result


# ---- scan analysis -------------------------------------------------------------------------

def best_angle(gray, tenths=ANGLE_RANGE_TENTHS, dark_level=DARK_LEVEL):
    """Deskew angle in degrees: the rotation that makes row ink density most uneven."""
    small = gray.resize((gray.width // 2, gray.height // 2))
    best_score, best = -1.0, 0.0
    for tenth in range(-tenths, tenths + 1):
        angle = tenth / 10
        rotated = np.asarray(small.rotate(angle, resample=Image.BILINEAR, fillcolor=255))
        score = float(np.var((rotated < dark_level).mean(axis=1)))
        if score > best_score:
            best_score, best = score, angle
    return best


def find_staves(dark, robust=False):
    """Return (staves, spacing, warnings); staves are lists of 5 line y centres.

    robust: measure line darkness against the PEAK_PERCENTILE row, not the darkest, so one black
    scan edge across the page can't hide the staff lines (second read)."""
    frac = dark.mean(axis=1)
    if frac.max() <= 0:
        return [], 0, ["no ink on page"]
    peak = float(np.percentile(frac, PEAK_PERCENTILE)) if robust else frac.max()
    rows = np.where(frac > LINE_FRAC * peak)[0]
    lines = [(a + b) // 2 for a, b in _runs(rows, LINE_ROW_GAP)]
    # A staff is 5 consecutive lines evenly spaced; anything else (a bold title, a long
    # bracket or hairpin under a staff, the page edge) is a stray line and is skipped.
    staves, strays, i = [], 0, 0
    while i < len(lines):
        group = lines[i:i + 5]
        gaps = [b - a for a, b in zip(group, group[1:])]
        mid = float(np.median(gaps)) if gaps else 0
        if len(group) == 5 and MIN_SPACING <= mid <= MAX_SPACING and \
                all(abs(g - mid) <= STAFF_EVEN * mid for g in gaps):
            staves.append(group)
            i += 5
        else:
            strays += 1
            i += 1
    warnings = [f"skipped {strays} line(s) that are not part of a staff"] if strays else []
    gaps = [b - a for st in staves for a, b in zip(st, st[1:])]
    spacing = int(round(float(np.median(gaps)))) if gaps else 0
    return staves, spacing, warnings


def staff_extent(dark, staff, border, half=1):
    """[x_left, x_right]: the median start and end of the staff's 5 lines, each line's longest
    inked stretch (gaps up to EXTENT_GAP bridged). One faint line or a hole punch can't move it."""
    starts, ends = [], []
    for y in staff:
        found = _runs(np.where(dark[y - half:y + half + 1].any(axis=0) & ~border)[0], EXTENT_GAP)
        if found:
            a, b = max(found, key=lambda r: r[1] - r[0])
            starts.append(a)
            ends.append(b)
    if len(starts) < 3:
        return None
    return [int(np.median(starts)), int(np.median(ends))]


def _mean_cols(block, a, b):
    a, b = max(a, 0), min(b, block.shape[1])
    return float(block[:, a:b].mean()) if b > a and block.shape[0] else 0.0


def barline_runs(dark, system, x_left, x_right, level=BARLINE_DARK):
    """Candidate barline runs for one system, each with its gapfill and isolation scores."""
    ok = None
    for st in system:
        col = dark[st[0] - 1:st[-1] + 2].mean(axis=0) >= level
        ok = col if ok is None else ok & col
    found = []
    for x0, x1 in _runs(np.where(ok)[0], BARLINE_GAP):
        if x1 < x_left - OUTSIDE_TOL or x0 > x_right + OUTSIDE_TOL:
            continue
        found.append({"x0": x0, "x1": x1,
                      "gapfill": _gapfill(dark, system, x0, x1),
                      "isolation": _isolation(dark, system, x0, x1)})
    return found


def _gapfill(dark, system, x0, x1):
    """Ink fraction between consecutive staves at the barline columns (1.0 for one staff)."""
    if len(system) < 2:
        return 1.0
    parts = [dark[a[-1] + GAP_MARGIN:b[0] - GAP_MARGIN + 1, x0:x1 + 1]
             for a, b in zip(system, system[1:])]
    parts = [p.ravel() for p in parts if p.size]
    return float(np.concatenate(parts).mean()) if parts else 0.0


def _isolation(dark, system, x0, x1):
    """Worst ink fraction in the staff spaces just left and right of the barline."""
    worst = 0.0
    for st in system:
        space = [y for y in range(st[0], st[-1] + 1) if min(abs(y - line) for line in st) > SPACE_MARGIN]
        if not space:
            continue
        block = dark[space]
        for a, b in ((x0 - ISO_FAR, x0 - ISO_NEAR), (x1 + ISO_NEAR, x1 + ISO_FAR)):
            worst = max(worst, _mean_cols(block, a, b))
    return worst


def keep_barlines(runs, x_left, x_right, connected):
    """Keep system-edge runs, plus (connected style) gap-filling or (isolated style) clean runs."""
    runs = sorted(runs, key=lambda r: r["x0"])
    keep = []
    for k, r in enumerate(runs):
        centre = (r["x0"] + r["x1"]) // 2
        edge = (k == 0 and abs(centre - x_left) <= EDGE_TOL) or \
               (k == len(runs) - 1 and abs(centre - x_right) <= EDGE_TOL)
        if edge or (connected and r["gapfill"] >= CONNECTED_GAPFILL) or \
                (not connected and r["isolation"] <= MAX_ISOLATION):
            keep.append(r)
    return keep


def _begin_repeat(dark, system, run, level=BARLINE_DARK):
    """A thick line then a thin one (a begin-repeat), not a thin-thick end or a single line."""
    ok = None
    for st in system:
        col = dark[st[0] - 1:st[-1] + 2, run["x0"]:run["x1"] + 1].mean(axis=0) >= level
        ok = col if ok is None else ok & col
    lines = _runs(np.where(ok)[0], 1)
    return len(lines) == 2 and lines[0][1] - lines[0][0] + 1 >= THICK_RATIO * (lines[1][1] - lines[1][0] + 1)


def gap_groups(staves):
    """Third read: staves join in a system when they sit no further apart than GAP_JOIN times the
    page's closest pair, for a page whose joining lines are lost in a dark scan edge."""
    gaps = [b[0] - a[-1] for a, b in zip(staves, staves[1:])]
    groups = [[staves[0]]] if staves else []
    for gap, st in zip(gaps, staves[1:]):
        if gap <= GAP_JOIN * min(gaps):
            groups[-1].append(st)
        else:
            groups.append([st])
    return groups


def group_systems(dark, staves, spacing, border, half=1):
    """Staves joined by the system's opening line near their left end form one system; a vocal
    or teacher staff stands alone when nothing joins it."""
    ends = [staff_extent(dark, st, border, half) for st in staves]
    groups = [[staves[0]]] if staves else []
    for k in range(1, len(staves)):
        a, b, ea, eb = staves[k - 1], staves[k], ends[k - 1], ends[k]
        linked = False
        if ea and eb:
            # the staff lines can run on into the brace, so the opening line may sit a little right
            x0, x1 = min(ea[0], eb[0]) - LINK_TOL, max(ea[0], eb[0]) + LINK_SPACINGS * spacing
            x0 = max(0, x0)
            # the scan's dark edge is not a joining line, so it can't merge two systems
            cols = dark[a[-1]:b[0] + 1, x0:x1 + 1].mean(axis=0) * ~border[x0:x1 + 1]
            linked = cols.size > 0 and float(cols.max()) >= LINK_DARK
        if linked:
            groups[-1].append(b)
        else:
            groups.append([b])
    return groups


def analyze_page(path, per_system, reread=0):
    """Return (page_info, raw_systems, rotated_rgb_image). Coordinates are in the rotated frame.

    Every re-read (1-3) also takes a begin-repeat just past a staff's clef and key signature as
    the system's opening, not a bar (#6490); the plain read (0) does not, so a piece it maps
    exactly is untouched.
    reread 1: a page the first read can't lay out is read again (#6487): deskew searched to
    5 degrees, a low-res page scaled up, staves grouped into systems by the line that joins them.
    reread 2: also a page laid out by count whose staves join in bigger systems (a vocal line).
    reread 3: as 2, but staves are grouped by how close they sit and a staff left alone is dropped
    (a teacher line under the student's systems, joining lines lost in the scan's dark edge).
    reread 4: as 1, but a barline needs only LENIENT_BARLINE_DARK ink, for a thin line broken by a
    scan speck (#6491); tried last, so a piece an earlier read maps exactly is untouched."""
    rgb = Image.open(path).convert("RGB")
    level = LENIENT_BARLINE_DARK if reread == 4 else BARLINE_DARK
    *first, extra = _read_page(path, rgb, best_angle(rgb.convert("L")), per_system, DARK_LEVEL, False,
                               repeats=reread > 0, barline_level=level)
    if reread == 0 or (first[0]["status"] == "ok" and not (extra and reread == 2)):
        return tuple(first)
    # Read again: the page failed, or it was laid out by count but its staves join in bigger
    # systems than the score's (a vocal line over the piano), so the count paired them wrong.
    notes, dark_level = [], DARK_LEVEL
    if rgb.width < LOW_RES_WIDTH:
        notes.append(f"scaled up from {rgb.width} px wide")
        rgb = rgb.resize((SCAN_WIDTH, round(rgb.height * SCAN_WIDTH / rgb.width)), Image.BICUBIC)
        dark_level = LOW_RES_DARK
    *second, extra2 = _read_page(path, rgb, best_angle(rgb.convert("L"), WIDE_ANGLE_TENTHS, dark_level),
                                 per_system, dark_level, True, reread == 3, repeats=True,
                                 barline_level=level)
    if second[0]["status"] != "ok":
        return tuple(first)
    notes += ["deskew searched to 5 degrees",
              "systems grouped by how close their staves sit, lone staves left out" if reread == 3
              else "systems grouped by their joining line"]
    if extra2 if reread == 3 else extra:
        notes.append("staves above the score's own left out (a vocal line)")
    second[0]["warnings"].append("second read: " + ", ".join(notes))
    return tuple(second)


def _read_page(path, rgb, angle, per_system, dark_level, grouped, by_gap=False, rescue=True,
               repeats=False, barline_level=BARLINE_DARK):
    if angle:
        rgb = rgb.rotate(angle, resample=Image.BILINEAR, fillcolor=(255, 255, 255))
    dark = np.asarray(rgb.convert("L")) < dark_level
    info = {"file": Path(path).name, "angle": angle, "status": "ok", "reason": None, "warnings": []}
    staves, spacing, info["warnings"] = find_staves(dark, robust=grouped)
    # The scan's own dark edge (shadow, page border) is ink down most of the page; it is
    # never part of a staff, and bridging into it would move the system's start.
    border = dark.mean(axis=0) > BORDER_DARK
    # Second read: a staff line may bow a few px across the page (curl, a tilt between steps).
    half = max(1, spacing // 5) if grouped else 1
    groups = group_systems(dark, staves, spacing, border, half)
    extra = any(len(g) > per_system for g in groups)
    if grouped and by_gap:
        near = gap_groups(staves)
        extra = any(len(g) > per_system for g in near)
        systems = [g[-per_system:] for g in near if len(g) >= per_system]
        if not systems:
            info["status"] = "error"
            info["reason"] = f"found {len(staves)} staves, none in a {per_system}-staff system"
            return info, [], rgb, extra
    elif grouped:
        # The piano is the bottom of a vocal system. A short group right above a full one is a
        # vocal or teacher line standing alone, not a system; a short group with no full one
        # below stands in for a system whose other staves weren't found.
        stand_in = [k for k, g in enumerate(groups)
                    if len(g) < per_system and (k + 1 == len(groups) or len(groups[k + 1]) < per_system)]
        systems = [g[-per_system:] for k, g in enumerate(groups) if len(g) >= per_system or k in stand_in]
        if rescue and stand_in:
            better = _rescue_bands(path, rgb, angle, per_system, dark_level, groups, stand_in, spacing,
                                   sum(len(g) == per_system for g in systems), barline_level)
            if better:
                return better
        if not any(len(g) == per_system for g in systems):
            info["status"] = "error"
            info["reason"] = f"found {len(staves)} staves, none in a {per_system}-staff system"
            return info, [], rgb, extra
    elif not staves or len(staves) % per_system:
        info["status"] = "error"
        info["reason"] = f"found {len(staves)} staves, not a multiple of {per_system} staves per system"
        return info, [], rgb, extra
    else:
        systems = [staves[i:i + per_system] for i in range(0, len(staves), per_system)]
    # Third read: a gray shadow along the binding is ink at dark_level and would stretch the staff.
    ends = np.asarray(rgb.convert("L")) < EXTENT_DARK if by_gap else dark
    raw = []
    for i, system in enumerate(systems):
        extent = staff_extent(ends, system[0], ends.mean(axis=0) > BORDER_DARK if by_gap else border, half)
        if extent is None:
            info["status"] = "error"
            info["reason"] = f"staff {sum(len(g) for g in systems[:i]) + 1} has no extent"
            return info, [], rgb, extra
        raw.append({"staves": system, "x_left": extent[0], "x_right": extent[1],
                    "runs": barline_runs(dark, system, extent[0], extent[1],
                                             barline_level)})
    multi = [r["gapfill"] for s in raw if len(s["staves"]) > 1 for r in s["runs"]] if per_system > 1 else []
    connected = bool(multi) and float(np.median(multi)) >= CONNECTED_GAPFILL
    height = dark.shape[0]
    for s in raw:
        keep = keep_barlines(s.pop("runs"), s["x_left"], s["x_right"], connected)
        # A system starts and ends at its staff ends: a line there is the edge itself; a
        # missing one (no opening line, a hole punch over the closing one) is the staff end.
        # Within EDGE_SPACINGS of a staff end (brace ink, a courtesy clef or time signature)
        # no bar fits, so a line there is the edge and the edge snaps to it.
        tol = EDGE_SPACINGS * spacing
        xs = [(r["x0"] + r["x1"]) // 2 for r in keep]
        left = [x for x in xs if x - s["x_left"] <= tol]
        # A begin-repeat just past the clef and key signature opens the first bar (#6490).
        opening = [x for r, x in zip(keep, xs) if repeats and tol < x - s["x_left"] <= REPEAT_SPACINGS * spacing
                   and _begin_repeat(dark, s["staves"], r, barline_level)][:1]
        left += opening
        right = [x for x in xs if s["x_right"] - x <= tol]
        if left:
            s["x_left"] = min(left)
        if right:
            s["x_right"] = max(right)
        inner = [x for x in xs if x - s["x_left"] > tol and s["x_right"] - x > tol and x not in opening]
        # No line closes the staff, and what runs past the last barline is too short for a bar:
        # a courtesy key or time change for the next line (Love Dance line 8, after a double bar).
        if not right and inner and s["x_right"] - inner[-1] <= COURTESY_SPACINGS * spacing:
            s["x_right"] = inner.pop()
        s["barlines"] = [s["x_left"], *inner, s["x_right"]]
        s["spacing"] = spacing
        s["bars"] = len(s["barlines"]) - 1
    set_bands(raw, height, BAND_SPACINGS)
    return info, raw, rgb, extra


def set_bands(systems, height, band):
    """Each system's rows y0..y1 on the page: `band` line spacings past its staves, at most halfway to the next."""
    for s in systems:
        s["y0"] = max(0, s["staves"][0][0] - band * s["spacing"])
        s["y1"] = min(height, s["staves"][-1][-1] + band * s["spacing"])
    for a, b in zip(systems, systems[1:]):
        mid = (a["staves"][-1][-1] + b["staves"][0][0]) // 2
        a["y1"], b["y0"] = min(a["y1"], mid), max(b["y0"], mid)


def piece_band(out_dir, slug, band=None):
    """The band of this piece's crops (#8698): the one asked for, else the one its layout has, else the usual.

    His marks hold positions in the crop, so a piece that has any keeps its band."""
    review = Path(out_dir) / "review"
    try:
        had = json.loads((review / f"{slug}.layout.json").read_text(encoding="ascii")).get("band", BAND_SPACINGS)
    except (OSError, ValueError):
        had = BAND_SPACINGS
    if band is None or band == had:
        return had
    events = review / f"{slug}.events.jsonl"
    if events.exists() and '"mark"' in events.read_text(encoding="utf-8"):
        raise ValueError(f"{slug} has marks, which would move: its band stays {had}")
    return band


def _rescue_bands(path, rgb, angle, per_system, dark_level, groups, stand_in, spacing, full,
                  barline_level=BARLINE_DARK):
    """Second read (#6489): a lone staff with room below it may sit over staves curled off the
    page's angle (a bound book's last system). Deskew each such band on its own and read the page
    again; keep that read only if it lays out more full systems."""
    page = rgb.copy()
    for k in stand_in:
        top = groups[k][-1][-1] + RESCUE_MARGIN * spacing
        bottom = groups[k + 1][0][0] - RESCUE_MARGIN * spacing if k + 1 < len(groups) else page.height
        if bottom - top < RESCUE_SPACINGS * spacing:
            continue
        band = page.crop((0, top, page.width, bottom))
        tilt = best_angle(band.convert("L"), ANGLE_RANGE_TENTHS, dark_level)
        if tilt:
            page.paste(band.rotate(tilt, resample=Image.BILINEAR, fillcolor=(255, 255, 255)), (0, top))
    if page.tobytes() == rgb.tobytes():
        return None
    info, raw, image, extra = _read_page(path, page, 0, per_system, dark_level, True, rescue=False, repeats=True,
                                         barline_level=barline_level)
    if info["status"] != "ok" or sum(len(s["staves"]) == per_system for s in raw) <= full:
        return None
    info["angle"] = angle
    info["warnings"].append("a band below a lone staff deskewed on its own")
    return info, raw, image, extra


def make_crop(rgb, system):
    crop = rgb.crop((0, system["y0"], rgb.width, system["y1"]))
    size = (max(1, round(crop.width * CROP_SCALE)), max(1, round(crop.height * CROP_SCALE)))
    return crop.resize(size, Image.LANCZOS)


def save_crop(image, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "JPEG", quality=JPEG_QUALITY)


# ---- one piece -----------------------------------------------------------------------------

def page_files(library, slug):
    return sorted((Path(library) / "pages" / slug).glob("*.png"), key=lambda p: p.name)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            json.dump(data, f, indent=1, sort_keys=False, ensure_ascii=True)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def layout_piece(library, slug, out_dir=None, band=None):
    """Lay out one piece, write review/<slug>.layout.json and the crops, return the JSON dict.

    out_dir (default: the library) is where review/ and review-pages/ are written.
    """
    library = Path(library)
    out_dir = Path(out_dir) if out_dir else library
    band = piece_band(out_dir, slug, band)
    score_path = library / f"{slug}.musicxml"
    score = read_score(score_path)
    pages = page_files(library, slug)
    if not pages:
        raise ValueError(f"no page scans in pages/{slug}")
    # The plain read first; a piece it can't map exactly is read again with failed pages re-read
    # (1), then also vocal-line pages (2), then by staff gaps (3, #6488), then with fainter barlines
    # (4, #6491), and the best is kept (#6487). A later
    # read wins only if it is exact or maps strictly more systems; a tie keeps the earlier read,
    # so a piece the plain read lays out is unchanged unless the re-read really maps more.
    best = None
    for reread in (0, 1, 2, 3, 4) if score["staves_per_system"] > 1 else (0, 1, 2, 4):
        data, jobs = _build(library, slug, score, score_path, pages, reread, band)
        rank = (data["match"] == "exact", sum(1 for x in data["systems"] if x["measures"]))
        if best is None or rank > best[0]:
            best = (rank, data, jobs)
        if data["match"] == "exact":
            break
    _, data, jobs = best
    crops = out_dir / "review-pages" / slug
    if crops.is_dir():
        for old in crops.glob("s*.jpg"):
            if re.fullmatch(r"s\d+\.jpg", old.name):
                old.unlink()
    for image, crop in jobs:
        save_crop(image, out_dir / crop)
    add_suspects(data, score_path)
    write_json(out_dir / "review" / f"{slug}.layout.json", data)
    return data


def _build(library, slug, score, score_path, pages, reread, band=BAND_SPACINGS):
    """One read of the piece: (layout dict without suspects, [(crop image, crop path)])."""
    page_info, systems, slots, jobs = [], [], [], []
    for page in pages:
        info, raw, rgb = analyze_page(page, score["staves_per_system"], reread)
        page_info.append(info)
        if info["status"] == "error":
            slots.append(None)      # unknown number of systems: one unmappable placeholder
        if band != BAND_SPACINGS:
            set_bands(raw, rgb.height, band)
        for s in raw:
            s["index"] = len(systems) + 1
            s["page"] = info["file"]
            s["crop"] = f"review-pages/{slug}/s{s['index']:02d}.jpg"
            jobs.append((make_crop(rgb, s), s["crop"]))
            systems.append(s)
            slots.append(s)
        del rgb
    total = len(score["measures"])
    spans = map_measures([s["bars"] if s else None for s in slots], score["breaks"], total)
    out_systems = []
    for s, span in zip(slots, spans):
        if s is None:
            continue
        numbers = [score["measures"][span[0] - 1][1], score["measures"][span[1] - 1][1]] if span else None
        out_systems.append({
            "index": s["index"], "page": s["page"], "y0": s["y0"], "y1": s["y1"],
            "spacing": s["spacing"], "staves": s["staves"],
            "x_left": s["x_left"], "x_right": s["x_right"], "barlines": s["barlines"],
            "bars": s["bars"],
            "measures": list(span) if span else None, "numbers": numbers, "crop": s["crop"]})
    mapped = sum(1 for s in out_systems if s["measures"])
    errors = any(p["status"] == "error" for p in page_info)
    if mapped == 0:
        match = "none"
    else:
        # exact: every system mapped and every measure on one (not a front run that stops short)
        covered = sum(s["measures"][1] - s["measures"][0] + 1 for s in out_systems if s["measures"])
        match = "exact" if mapped == len(out_systems) and not errors and covered == total else "partial"
        # A count that adds up is not enough: a line the score itself starts must start a system,
        # or an extra bar on one line is hiding a missed one on another (#6491).
        starts = {s["measures"][0] for s in out_systems if s["measures"]}
        if match == "exact" and any(b not in starts for b in score["breaks"]):
            match = "partial"
    data = {
        "version": VERSION, "slug": slug, "score": score_path.name,
        "score_sha256": _sha256(score_path),
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "crop_scale": CROP_SCALE,
        "xml": {"measures": total, "breaks": score["breaks"],
                "staves_per_system": score["staves_per_system"]},
        "scan": {"bars": sum(s["bars"] for s in systems), "systems": len(systems)},
        "match": match, "pages": page_info, "systems": out_systems}
    if band != BAND_SPACINGS:
        data["band"] = band
    return data, jobs


def added_tie_flags(score_path):
    """#8342: bars where the tie page read ADDED a tie (review/<slug>.ties-added.json), so a
    misread curve shows in Review instead of silently letting him skip a strike."""
    try:
        score_path = Path(score_path)
        added = json.loads((score_path.parent / "review" / f"{score_path.stem}.ties-added.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    many = " (many ties added to this piece: worth a look)" if added.get("flagged") else ""
    flags = [{"measure": t["measure"], "staff": t.get("staff"), "check": "tie_added",
              "detail": f"tie added from the page: {t.get('pitch')} is held, not struck again{many}"}
             for t in added.get("added", []) if isinstance(t, dict) and isinstance(t.get("measure"), int)]
    # A printed tie the strict check refused (the bar's rhythm is misread): the tutor may ask for a re-strike.
    flags += [{"measure": t["measure"], "staff": t.get("staff"), "check": "tie_unplaced",
               "detail": f"the page ties {t.get('pitch')} here, but this bar's rhythm is misread, so the tutor may ask you to strike it again"}
              for t in added.get("unplaced", []) if isinstance(t, dict) and isinstance(t.get("measure"), int)]
    return flags


def add_suspects(data, score_path):
    """Each mapped system's lint-flagged bars of the score as it is now: [{measure, staff, check, detail}]."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import omr_audit
    flags = [f for f in omr_audit.lint_piece(score_path)["flags"] if not f.get("raw_only")]
    flags += added_tie_flags(score_path)
    for system in data["systems"]:
        span = system["measures"]
        system["suspects"] = [{k: f[k] for k in ("measure", "staff", "check", "detail")}
                              for f in flags if span and span[0] <= f["measure"] <= span[1]]
    return data


# ---- CLI -----------------------------------------------------------------------------------

def is_current(out_dir, slug, score_path):
    """The layout on disk if it matches the score and its crops exist, else None."""
    path = Path(out_dir) / "review" / f"{slug}.layout.json"
    try:
        data = json.loads(path.read_text(encoding="ascii"))
        if (data.get("version") == VERSION and data.get("score_sha256") == _sha256(score_path)
                and all((Path(out_dir) / s["crop"]).is_file() for s in data["systems"])):
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def all_slugs(library):
    pages = Path(library) / "pages"
    if not pages.is_dir():
        return []
    return sorted(d.name for d in pages.iterdir()
                  if d.is_dir() and any(d.glob("*.png")) and (Path(library) / f"{d.name}.musicxml").is_file())


def main(argv=None):
    ap = argparse.ArgumentParser(description="Lay out scanned score systems against MusicXML measures.")
    ap.add_argument("slugs", nargs="*")
    ap.add_argument("--library", default=str(DEFAULT_LIBRARY))
    ap.add_argument("--out-dir", default=None, help="write review/ and review-pages/ here instead (testing)")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--band", type=int, help=f"line spacings kept above and below each system in its crop (usually "
                    f"{BAND_SPACINGS}); remembered for the piece. For low or high notes that would be cut off (use with --force)")
    args = ap.parse_args(argv)
    library = Path(args.library)
    out_dir = Path(args.out_dir) if args.out_dir else library
    failed = False
    for slug in args.slugs or all_slugs(library):
        try:
            current = None if args.force else is_current(out_dir, slug, library / f"{slug}.musicxml")
            if current and all("suspects" in sy for sy in current["systems"]):
                print(f"{slug}: skipped (current)")
                continue
            if current:
                write_json(out_dir / "review" / f"{slug}.layout.json", add_suspects(current, library / f"{slug}.musicxml"))
                print(f"{slug}: suspects added")
                continue
            d = layout_piece(library, slug, out_dir, args.band)
            print(f"{slug}: {d['match']} scan={d['scan']['bars']} xml={d['xml']['measures']} "
                  f"systems={d['scan']['systems']}")
        except Exception as exc:  # report and carry on with the next slug
            failed = True
            print(f"{slug}: ERROR {str(exc).encode('ascii', 'replace').decode('ascii')}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
