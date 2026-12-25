"""Flatten a phone photo of a printed score page so it reads like a 300-dpi scan.

Usage: flatten_photo.py OUT_DIR PHOTO [PHOTO ...]     writes OUT_DIR/01.png, 02.png, ... in the order given

Every staff's five lines are traced across the page, and the page is redrawn so that those lines are
straight, level and STAFF_SPACE px apart, the system's left and right edges are upright, and the light is
even. review_layout.py (and OMR) then read it like any other page. Never writes over an existing page,
and writes nothing at all when one of the photos can't be flattened. It can't tell an upside-down photo,
so look at the pages, and check the number of lines it prints for each. Only numpy and Pillow are needed.
"""
import argparse
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageFilter, ImageOps

MAX_PHOTO = 3000            # a bigger photo is scaled down to this: the sizes below suit it, and nothing is lost
STAFF_SPACE = 20            # staff-line spacing of the flattened page: a 300-dpi scan of a method book
OFF_PAGE = 0.78             # where the paper's light falls below this much of its usual level is the desk, not the page
STRIP = 48                  # the page is searched for staves in columns this wide...
STEP = 24                   # ...this far apart
MIN_SPACE, MAX_SPACE = 7, 40    # staff-line spacing to look for in the photo, px
LINE_INK = 0.10             # all five lines need at least this much ink over a strip
JOIN = 0.6                  # a strip continues a staff when it sits within this many staff spaces of it
MIN_WIDTH = 0.4             # a staff crosses at least this much of the photo; anything shorter is not one
MIN_FILLED = 0.6            # ...and is seen in at least this much of the strips it crosses (wood grain is not)
SHORT_WIDTH = 0.12          # a piece of staff this wide, though, is music that would be lost: the photo is refused
DARK = 0.6                  # paper in a shadow still has this much of the page's usual light; the desk has less
END_GAP = 2                 # a staff ends where its lines are gone for this many staff spaces...
END_RUN = 0.8               # ...or come back for less than this (the brace beside it)
TOP, BOTTOM = 22, 12        # staff spaces kept above the first staff (the title) and below the last
SIDE = 8                    # staff spaces kept left (the brace) and right of the systems
FAINTEST = 0.06             # less ink than this is paper
BLACK = 1.5                 # ink this many times the staff lines' own is black, so a pale corner reads like the
                            # rest and the lines stay gray: darker, and the heads of a chord run together
BLACK_RANGE = (0.2, 0.9)    # ...within these limits
MAX_STAGGER = 3             # the staves of one system end within this many staff spaces of each other
LEAN = 16                   # a barline may still lean this many px over its system; it is stood upright
BARLINE_INK = 0.25          # this dark on the flat page (0..1) counts as part of a barline
BARLINE_WIDTH = 4           # a thin barline is about a fifth of a staff space wide
LEAN_INK = 0.9              # a line inked over this much of the system's height is a barline


class FlattenError(ValueError):
    """This photo can't be flattened; the message says why."""


def ink_map(gray, off_page=OFF_PAGE):
    """0 = paper, 1 = black, with the light evened out: each pixel against the paper around it.
    What lies beside the page (the piano, the desk) counts as paper, or its grain reads as staff lines."""
    g = Image.fromarray(gray)
    small = g.resize((max(1, g.width // 4), max(1, g.height // 4)), Image.BILINEAR)
    paper = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(4)).resize(g.size, Image.BILINEAR)
    paper = np.maximum(np.asarray(paper, np.float32), 1)
    ink = np.clip(1 - gray.astype(np.float32) / paper, 0, 1)
    ink[paper < off_page * np.percentile(paper, 75)] = 0
    return ink


def _strip_staves(profile, spaces):
    """[(top line y, spacing)] of every place in one strip's row profile where five even lines sit."""
    p = np.maximum(np.maximum(profile, np.roll(profile, 1)), np.roll(profile, -1))   # a line may straddle rows
    n = len(profile)
    best = np.zeros(n)
    space = np.zeros(n)
    for d in spaces:
        reach = int(np.ceil(4 * d))
        ys = np.arange(1, n - reach - 1)
        on = np.stack([p[np.round(ys + k * d).astype(int)] for k in range(5)])
        off = np.stack([profile[np.round(ys + (k + .5) * d).astype(int)] for k in range(4)])
        score = on.min(axis=0) - np.median(off, axis=0)
        better = score > best[ys]
        best[ys[better]] = score[better]
        space[ys[better]] = d
    found = []
    for y in np.argsort(-best):
        if best[y] < LINE_INK:
            break
        if all(abs(y - a) > 4 * d for a, d in found):
            found.append((float(y), float(space[y])))
    return found


def find_chains(ink):
    """Staves as lists of (x, top line y, spacing), found strip by strip and joined across the page."""
    h, w = ink.shape
    xs = range(0, w - STRIP + 1, STEP)
    strips = [(x + STRIP / 2, ink[:, x:x + STRIP].mean(axis=1)) for x in xs]
    wide = np.arange(MIN_SPACE, MAX_SPACE + .1, .5)
    first = [d for _, p in strips[::3] for _, d in _strip_staves(p, wide)]
    if not first:
        raise FlattenError("no staff lines found on this photo")
    counts, edges = np.histogram(first, bins=np.arange(MIN_SPACE, MAX_SPACE + 1.1, 1))
    typical = edges[int(np.argmax(counts))] + .5
    spaces = np.arange(typical * .8, typical * 1.2, .25)
    chains = []
    for x, profile in strips:
        for y, d in _strip_staves(profile, spaces):
            near = [c for c in chains if 0 < x - c[-1][0] <= 8 * STEP and
                    abs(_ahead(c, x) - y) <= JOIN * d + .02 * (x - c[-1][0])]
            if near:
                min(near, key=lambda c: abs(_ahead(c, x) - y)).append((x, y, d))
            else:
                chains.append([(x, y, d)])
    chains = [c for c in chains if c[-1][0] - c[0][0] >= SHORT_WIDTH * w and
              len(c) >= MIN_FILLED * (c[-1][0] - c[0][0]) / STEP]
    for c in chains:
        if c[-1][0] - c[0][0] < MIN_WIDTH * w:
            raise FlattenError(f"a short piece of staff at x {c[0][0]:.0f}-{c[-1][0]:.0f}, y {c[0][1]:.0f} would be left out")
    return sorted(chains, key=lambda c: np.median([p[1] for p in c]))


def _ahead(chain, x):
    """Where a chain's top line should be at x, from its last few strips."""
    pts = chain[-8:]
    if len(pts) < 4:
        return pts[-1][1]
    a, b = np.polyfit([p[0] for p in pts], [p[1] for p in pts], 1)
    return a * x + b


def _robust_fit(xs, ys, degree=4):
    """A polynomial through the points, leaving out what sits off it (a beam, a note head)."""
    keep = np.ones(len(xs), bool)
    for _ in range(6):
        fit = np.polynomial.Polynomial.fit(xs[keep], ys[keep], degree)
        off = np.abs(ys - fit(xs))
        again = off <= max(.6, 2.5 * float(np.median(off[keep])))
        if (again == keep).all() or again.sum() < 3 * degree:
            break
        keep = again
    return fit


def trace_staff(ink, chain, again=False):
    """One staff as a dict: its five line curves y(x), its left and right ends, its spacing, and how much
    ink its lines have across the page, ink(x)."""
    h, w = ink.shape
    xs, tops, spaces = (np.array(v, float) for v in zip(*chain))
    top, gap = _robust_fit(xs, tops, 3), _robust_fit(xs, spaces, 1)
    d = float(np.median(spaces))
    lines, seen = [], []
    cols = np.arange(int(xs[0]), int(xs[-1]))
    for k in range(5):
        guess = lambda x, k=k: top(x) + k * gap(x)
        for reach in (.35, .2):       # find the line near the guess, then again near the better one
            r = np.arange(-int(np.ceil(reach * d)), int(np.ceil(reach * d)) + 1)
            px, py, level = [], [], []
            for x0 in range(cols[0], cols[-1] - 8, 8):
                x = np.arange(x0, x0 + 8)
                mid = float(guess(x0 + 3.5))
                rows = np.clip(np.round(mid).astype(int) + r, 0, h - 1)
                ridge = ink[np.ix_(rows, x)].min(axis=1)     # inked all the way across: a line, not a stem
                if ridge.max() < .12:
                    continue
                weight = np.where(ridge > .5 * ridge.max(), ridge, 0)
                if (weight > 0).sum() > .3 * d:              # too thick: a beam or a note head
                    continue
                px.append(x0 + 3.5)
                py.append(float((weight * rows).sum() / weight.sum()))
                level.append(float(ridge.max()))
            if len(px) < 20:
                raise FlattenError("a staff line can't be followed across the page (a shadow, a crease or blur?)")
            guess = _robust_fit(np.array(px), np.array(py))
        lines.append(guess)
        seen += zip(px, level)
    left, right = _staff_ends(ink, lines, np.median(xs), d)
    # Something beside the page that looked like the staff going on bends the fit: trace it again without.
    inside = [p for p in chain if left - STRIP / 2 <= p[0] <= right + STRIP / 2]
    if len(inside) < len(chain) and not again:
        if len(inside) < 12:
            raise FlattenError("a staff is too short or too broken to follow")
        return trace_staff(ink, inside, again=True)
    level = np.polynomial.Polynomial.fit(*np.array(seen).T, 2)
    return {"lines": lines, "left": left, "right": right, "space": d, "ink": level}


def _staff_ends(ink, lines, middle, d):
    """Walk out from the middle to where at least four of the five lines stop. The brace also crosses
    the lines' rows, just outside the staff, so only ink that runs on for most of a staff space counts."""
    h, w = ink.shape
    x = np.arange(w)
    on = np.zeros(w, int)
    for line in lines:
        y = np.clip(np.round(line(x)).astype(int), 1, h - 2)
        on += np.max([ink[y + k, x] for k in (-1, 0, 1)], axis=0) > .15
    run = max(5, int(round(END_RUN * d)))
    inked = np.convolve(on >= 4, np.ones(run), "valid") >= .9 * run     # [i]: the run starting at x = i
    ends = []
    for step in (-1, 1):
        at = last = min(max(int(middle), 0), len(inked) - 1)
        while 0 <= at < len(inked) and abs(at - last) <= END_GAP * d:
            if inked[at]:
                last = at
            at += step
        ends.append(last if step < 0 else last + run - 1)
    return ends


def _runs_on(ink, staff):
    """True when the five lines go on past the staff's ends: a glare or a shadow cut it short there."""
    h, w = ink.shape
    d = staff["space"]
    curves = [_level_out(line, staff["left"], staff["right"]) for line in staff["lines"]]
    def dark(y, x, reach):
        rows = np.round(y).astype(int)
        return np.max([ink[np.clip(rows + k, 0, h - 1), x] for k in range(-reach, reach + 1)], axis=0)
    for x in (np.arange(0, max(0, int(staff["left"] - END_GAP * d))), np.arange(min(w, int(staff["right"] + END_GAP * d)), w)):
        run = int(6 * d)
        if len(x) < run:
            continue
        on = np.sum([dark(c(x), x, int(.2 * d)) > .15 for c in curves], axis=0) >= 4
        gaps = np.sum([dark((a(x) + b(x)) / 2, x, 0) < .1 for a, b in zip(curves, curves[1:])], axis=0) >= 3
        if np.convolve(on & gaps, np.ones(run), "valid").max() >= .7 * run:
            return True
    return False


def _level_out(line, left, right):
    """The curve between the staff's ends, and straight on past them (a polynomial runs wild there)."""
    slope = line.deriv()
    def y(x):
        inside = np.clip(x, left, right)
        tilt = np.where(x < left, slope(left + 20), slope(right - 20))
        return line(inside) + (x - inside) * tilt
    return y


def _knots(systems):
    """The page's fixed rows, one per staff line from top to bottom, and the page's size.

    Each row: its output y, the staff it is on, its curve y(x) in the photo, the photo x of its left and
    right end, and the output x of its left end (every system ends at the same right margin)."""
    widths = [np.mean([(s["right"] - s["left"]) / s["space"] for s in system]) * STAFF_SPACE for system in systems]
    x_right = int(round(max(widths))) + SIDE * STAFF_SPACE
    knots, y_out = [], TOP * STAFF_SPACE
    above = None                        # the last line of the staff above, at mid-page, and its spacing
    for number, (system, width) in enumerate(zip(systems, widths)):
        mids = [float(np.mean([line((s["left"] + s["right"]) / 2) for line in s["lines"]])) for s in system]
        # the left and right edges lean with the page: follow them from staff to staff
        lean = {side: np.polyfit(mids, [s[side] for s in system], 1) if len(system) > 1 else [0, system[0][side]]
                for side in ("left", "right")}
        for s in system:
            mid_x, d = (s["left"] + s["right"]) / 2, s["space"]
            if above:
                y_out += int(round((float(s["lines"][0](mid_x)) - above[0]) / ((d + above[1]) / 2) * STAFF_SPACE))
            for k, line in enumerate(s["lines"]):
                y = float(line(mid_x))
                knots.append({"y": y_out + k * STAFF_SPACE, "system": number, "staff": s,
                              "curve": _level_out(line, s["left"], s["right"]),
                              "left": np.polyval(lean["left"], y), "right": np.polyval(lean["right"], y),
                              "x_left": x_right - width})
            y_out += 4 * STAFF_SPACE
            above = (float(s["lines"][4](mid_x)), d)
    return knots, x_right, (x_right + SIDE * STAFF_SPACE, y_out + BOTTOM * STAFF_SPACE)


def _sample(img, x, y):
    """Bilinear read of a gray array at float positions; paper (0 ink) outside it."""
    h, w = img.shape
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0).astype(np.float32), (y - y0).astype(np.float32)
    inside = (x0 >= 0) & (y0 >= 0) & (x0 < w - 1) & (y0 < h - 1)
    x0, y0 = np.where(inside, x0, 0), np.where(inside, y0, 0)
    out = (img[y0, x0] * (1 - fx) + img[y0, x0 + 1] * fx) * (1 - fy) + \
          (img[y0 + 1, x0] * (1 - fx) + img[y0 + 1, x0 + 1] * fx) * fy
    return np.where(inside, out, 0)


def _redraw(ink, knots, x_right, size, leans=None):
    """The flat page as ink (0..1), row by row between the knots. leans: per system, how far its barlines
    still lean at output x, in px from its top line to its bottom line; they are stood upright."""
    width, height = size
    columns = np.arange(width)
    rows, src_x, src_y, black = [], [], [], []
    for k in knots:
        across = columns.astype(float)
        if leans and leans[k["system"]]:
            ys = [q["y"] for q in knots if q["system"] == k["system"]]
            across = across + leans[k["system"]](columns) * ((k["y"] - ys[0]) / (ys[-1] - ys[0]) - .5)
        x = k["left"] + (across - k["x_left"]) * (k["right"] - k["left"]) / (x_right - k["x_left"])
        rows.append(k["y"])
        src_x.append(x)
        src_y.append(k["curve"](x))
        black.append(np.clip(BLACK * k["staff"]["ink"](np.clip(x, k["left"], k["right"])), *BLACK_RANGE))
    # past the first and the last line the page goes on at that staff's own scale
    for at, inner, y_out in ((0, 1, 0), (-1, -2, height - 1)):
        steps = (y_out - rows[at]) / (rows[at] - rows[inner])
        ends = ((rows, y_out), (src_x, src_x[at] + (src_x[at] - src_x[inner]) * steps),
                (src_y, src_y[at] + (src_y[at] - src_y[inner]) * steps), (black, black[at]))
        for values, end in ends:
            values.insert(0 if at == 0 else len(values), end)
    out = np.empty((height, width), np.float32)
    for i in range(len(rows) - 1):
        y0, y1 = rows[i], rows[i + 1]
        t = (np.arange(y0, y1 + 1) - y0)[:, None] / (y1 - y0)
        x, y, full = (v[i] + (v[i + 1] - v[i]) * t for v in (src_x, src_y, black))
        out[y0:y1 + 1] = np.clip((_sample(ink, x, y) - FAINTEST) / (full - FAINTEST), 0, 1)
    return out


def _barline_lean(page, y0, y1):
    """How far the lines that cross a whole system lean, as a function of x (None if fewer than two)."""
    dark = page[y0:y1 + 1] > BARLINE_INK
    height, width = dark.shape
    t = np.arange(height) / (height - 1) - .5
    best, lean = np.zeros(width), np.zeros(width)
    for shift in range(-LEAN, LEAN + 1):
        moves = np.round(shift * t).astype(int)
        inked = np.zeros(width)
        for move in np.unique(moves):
            inked += np.roll(dark[moves == move].sum(axis=0), -move)
        better = inked > best
        best[better], lean[better] = inked[better], shift
    hits = [x for x in np.where(best >= LEAN_INK * height)[0] if best[x] == best[max(0, x - 6):x + 7].max()]
    if len(hits) < 2 or hits[-1] - hits[0] < width / 4:
        return None
    # a double bar is one place, not two, or the curve between it and the next swings wildly
    places = np.split(np.array(hits), np.where(np.diff(hits) > width / 20)[0] + 1)
    at, leans = [p.mean() for p in places], [lean[p].mean() for p in places]
    fit = np.polynomial.Polynomial.fit(at, leans, min(2, len(places) - 1))
    return lambda x: np.clip(fit(x), min(leans) - 1, max(leans) + 1)


def _ink_barlines(page, y0, y1):  # #8698
    """A thin line that crosses the whole system is redrawn evenly, BARLINE_WIDTH px wide as in print: pale and
    broken in the photo, it is the one thing review_layout.py needs whole. Nothing else is touched."""
    block = page[y0:y1 + 1]
    crosses = np.where((block > BARLINE_INK).mean(axis=0) >= LEAN_INK)[0]
    for group in np.split(crosses, np.where(np.diff(crosses) > 1)[0] + 1):
        if 0 < len(group) <= BARLINE_WIDTH:         # a thicker one (the last bar) is whole already
            ink = block.mean(axis=0)
            while len(group) < BARLINE_WIDTH:       # widen it towards the side with more ink
                left, right = max(0, group[0] - 1), min(block.shape[1] - 1, group[-1] + 1)
                if np.any((np.abs(crosses - left) < 3) & (crosses < group[0])) or \
                        np.any((np.abs(crosses - right) < 3) & (crosses > group[-1])):
                    break                           # the other line of a double bar: keep the gap
                group = np.append(group, right) if ink[right] >= ink[left] else np.insert(group, 0, left)
            block[:, group] = np.maximum(block[:, group], .75)


def flatten(image, per_system=2):
    """The photo as a flat gray page (its .info["lines"]: how many lines of music it has). Raises
    FlattenError when its staves can't be traced."""
    gray = ImageOps.exif_transpose(image).convert("L")
    gray.thumbnail((MAX_PHOTO, MAX_PHOTO), Image.LANCZOS)
    ink = ink_map(np.asarray(gray))
    staves = [trace_staff(ink, chain) for chain in find_chains(ink)]
    shaded = ink_map(np.asarray(gray), DARK)
    if any(_runs_on(shaded, s) for s in staves):
        raise FlattenError("a line of music goes on past where it could be followed (a shadow or a glare?)")
    if not staves or len(staves) % per_system:
        raise FlattenError(f"found {len(staves)} staves, but every line of music should have {per_system}")
    systems = [staves[i:i + per_system] for i in range(0, len(staves), per_system)]
    for number, system in enumerate(systems, 1):
        for side in ("left", "right"):
            ends = [s[side] for s in system]
            if max(ends) - min(ends) > MAX_STAGGER * system[0]["space"]:
                raise FlattenError(f"line {number}: its staves don't end at the same place on the {side}")
    knots, x_right, size = _knots(systems)
    page = _redraw(ink, knots, x_right, size)
    if per_system > 1:
        rows = [[k["y"] for k in knots if k["system"] == n] for n in range(len(systems))]
        leans = [_barline_lean(page, ys[0], ys[-1]) for ys in rows]
        if None in leans:
            raise FlattenError(f"line {leans.index(None) + 1}: no barlines join its staves (was a staff missed?)")
        page = _redraw(ink, knots, x_right, size, leans)
        for ys in rows:
            _ink_barlines(page, ys[0], ys[-1])
    flat = Image.fromarray(np.round(255 * (1 - page)).astype(np.uint8))
    flat.info["lines"] = len(systems)
    return flat


def main(argv=None):
    ap = argparse.ArgumentParser(description="Flatten phone photos of score pages into scan-like pages.")
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("photos", nargs="+", type=Path)
    ap.add_argument("--staves", type=int, default=2, help="staves per system (2 for piano)")
    args = ap.parse_args(argv)
    targets = [args.out_dir / f"{i:02d}.png" for i in range(1, len(args.photos) + 1)]
    taken = [t.name for t in targets if t.exists()]
    if taken:
        print(f"{args.out_dir} already has {', '.join(taken)}: move them away first", file=sys.stderr)
        return 1
    pages = []
    for photo in args.photos:
        try:
            pages.append(flatten(Image.open(photo), args.staves))
        except (FlattenError, OSError) as exc:
            print(f"{photo.name}: {exc}. Nothing was written.", file=sys.stderr)
            return 1
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for photo, page, target in zip(args.photos, pages, targets):
        page.save(target, dpi=(300, 300))
        print(f"{photo.name} -> {target.name} {page.width}x{page.height}, {page.info['lines']} lines of music")
    return 0


if __name__ == "__main__":
    sys.exit(main())
