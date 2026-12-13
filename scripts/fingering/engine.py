"""Cost-based piano fingering engine (#6996 spike): Viterbi over finger states, tunable weights.

Parncutt-style finger-pair span table, per-hand (left hand mirrored), see evaluate.py for scoring.
"""
import sys
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from extract import Note, read_notes  # noqa: E402

FEATURES = ["chord_stretch", "chord_impractical", "stretch", "impractical", "rel",
            "same_finger_new_pitch", "repeat_same_finger", "repeat_new_finger",
            "thumb_cross", "finger_cross", "thumb_black", "five_black", "weak_finger",
            "three_four", "shift", "shift_count"]
PARAMS = FEATURES + ["gap_discount"]
F = len(FEATURES)
IDX = {n: i for i, n in enumerate(FEATURES)}

DEFAULT_WEIGHTS = {
    "chord_stretch": 2, "chord_impractical": 10, "stretch": 2, "impractical": 10,
    "rel": 1, "same_finger_new_pitch": 6, "repeat_same_finger": 0,
    "repeat_new_finger": 0.5, "thumb_cross": 1, "finger_cross": 8, "thumb_black": 2,
    "five_black": 1, "weak_finger": 0.5, "three_four": 1, "shift": 0.5,
    "shift_count": 1.5, "gap_discount": 0.3,
}

HAND_SCALE = 1.15
_RAW_SPAN = {
    (1, 2): (-5, -3, 1, 5, 8, 10), (1, 3): (-4, -2, 3, 7, 10, 12),
    (1, 4): (-3, -1, 5, 9, 12, 14), (1, 5): (-1, 1, 7, 10, 13, 15),
    (2, 3): (1, 1, 1, 2, 3, 5), (2, 4): (1, 1, 3, 4, 5, 7), (2, 5): (2, 2, 5, 6, 8, 10),
    (3, 4): (1, 1, 1, 2, 2, 4), (3, 5): (1, 1, 3, 4, 5, 7), (4, 5): (1, 1, 1, 2, 3, 5),
}
SPAN = {k: tuple(x * HAND_SCALE for x in v) for k, v in _RAW_SPAN.items()}
OFFSET = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7}
BLACK = {1, 3, 6, 8, 10}
# transition features that the gap discount applies to
DISCOUNT_IDX = [i for i, n in enumerate(FEATURES)
                if n not in ("same_finger_new_pitch", "repeat_same_finger",
                             "repeat_new_finger", "chord_stretch", "chord_impractical")]


def weights_vec(d: dict) -> np.ndarray:
    return np.array([float(d.get(n, DEFAULT_WEIGHTS[n])) for n in PARAMS])


def weights_dict(v) -> dict:
    return {n: float(x) for n, x in zip(PARAMS, v)}


@dataclass
class Prepared:
    piece: str
    staff: int
    notes: list          # notes of this staff, original order
    events: list         # per event: note indices, ascending mirrored pitch (kept notes only)
    states: list         # per event: int array [S, k] of fingers
    init_feats: np.ndarray    # [S0, F] per-note terms for event 0
    trans_feats: list         # per transition: float32 [S_prev, S_next, F]
    gapped: np.ndarray        # bool per transition
    chord_feats: list         # per event: float32 [S, F] (chord columns only)


def _span_feats(lo, hi, d):
    """(stretch, impractical, rel) for fingers lo<hi with pitch difference d = p_hi - p_lo."""
    mnp, mnc, mnr, mxr, mxc, mxp = SPAN[(lo, hi)]
    return (max(0.0, d - mxc) + max(0.0, mnc - d),
            max(0.0, d - mxp) + max(0.0, mnp - d),
            max(0.0, d - mxr) + max(0.0, mnr - d))


@lru_cache(maxsize=None)
def _lead_table(delta: int) -> np.ndarray:
    """[6,6,F] lead-pair features for finger fa -> fb with mirrored pitch change delta."""
    T = np.zeros((6, 6, F), dtype=np.float32)
    for fa in range(1, 6):
        for fb in range(1, 6):
            t = T[fa, fb]
            if {fa, fb} == {3, 4}:
                t[IDX["three_four"]] = 1
            if fa == fb:
                if delta != 0:
                    t[IDX["same_finger_new_pitch"]] = 1 + abs(delta) / 12
                else:
                    t[IDX["repeat_same_finger"]] = 1
            elif delta == 0:
                t[IDX["repeat_new_finger"]] = 1   # same pitch: no span penalty
            else:
                lo, hi = min(fa, fb), max(fa, fb)
                d = delta if fb > fa else -delta
                t[IDX["stretch"]], t[IDX["impractical"]], t[IDX["rel"]] = _span_feats(lo, hi, d)
                if (fb - fa) * delta < 0:
                    t[IDX["thumb_cross" if 1 in (fa, fb) else "finger_cross"]] = 1
    return T


def _chord_cost(fs, ps):
    """Chord features for fingers fs at mirrored pitches ps (both ascending)."""
    v = np.zeros(F, dtype=np.float32)
    for i in range(len(fs) - 1):
        mnp, mnc, _, _, mxc, mxp = SPAN[(fs[i], fs[i + 1])]
        d = ps[i + 1] - ps[i]
        v[IDX["chord_stretch"]] += max(0.0, d - mxc) + max(0.0, mnc - d)
        v[IDX["chord_impractical"]] += max(0.0, d - mxp) + max(0.0, mnp - d)
    return v


def _reduce(idx_sorted):
    """Keep at most 5 of an event's note indices (sorted by midi): ends + 3 nearest middle."""
    k = len(idx_sorted)
    if k <= 5:
        return idx_sorted
    mid = (k - 1) / 2
    inner = sorted(range(1, k - 1), key=lambda i: (abs(i - mid), i))[:3]
    return [idx_sorted[i] for i in sorted([0, k - 1] + inner)]


def _prepare_staff(piece, staff, notes):
    sign = 1 if staff == 1 else -1
    order = sorted(range(len(notes)), key=lambda i: (notes[i].onset, notes[i].midi))
    groups, onsets = [], []
    for i in order:
        if groups and notes[i].onset == onsets[-1]:
            groups[-1].append(i)
        else:
            groups.append([i])
            onsets.append(notes[i].onset)
    events = []
    for g in groups:
        g = _reduce(g)
        if staff == 2:
            g = g[::-1]           # ascending mirrored pitch = descending midi
        events.append(g)
    mp = [[sign * notes[i].midi for i in ev] for ev in events]
    black = [[notes[i].midi % 12 in BLACK for i in ev] for ev in events]
    states = [np.array(list(combinations(range(1, 6), len(ev))), dtype=np.int64) for ev in events]

    # per-state arrays: position, thumb-on-black, 5-on-black, weak-finger counts
    info = []
    for e, st in enumerate(states):
        pos = np.array([np.mean([p - OFFSET[f] for p, f in zip(mp[e], s)]) for s in st])
        tb = np.array([sum(1 for f, b in zip(s, black[e]) if f == 1 and b) for s in st], float)
        fb5 = np.array([sum(1 for f, b in zip(s, black[e]) if f == 5 and b) for s in st], float)
        wk = np.array([sum(1 for f in s if f >= 4) for s in st], float)
        info.append((pos, tb, fb5, wk))

    chord = []
    for e, st in enumerate(states):
        cf = np.zeros((len(st), F), dtype=np.float32)
        for si, s in enumerate(st):
            cf[si] = _chord_cost(s, mp[e])
        chord.append(cf)

    pos, tb, fb5, wk = info[0]
    init = np.zeros((len(states[0]), F), dtype=np.float32)
    init[:, IDX["thumb_black"]], init[:, IDX["five_black"]], init[:, IDX["weak_finger"]] = tb, fb5, wk

    trans, gapped = [], []
    for e in range(1, len(events)):
        sp, sn = states[e - 1], states[e]
        T = _lead_table(mp[e][-1] - mp[e - 1][-1])
        tr = T[sp[:, -1][:, None], sn[:, -1][None, :]].copy()   # [Sp, Sn, F]
        ppos, _, _, _ = info[e - 1]
        npos, ntb, nfb5, nwk = info[e]
        dpos = np.abs(npos[None, :] - ppos[:, None])
        tr[..., IDX["shift"]] = np.maximum(0.0, dpos - 2)
        tr[..., IDX["shift_count"]] = dpos > 2
        prev_white = 0.0 if black[e - 1][-1] else 1.0
        tr[..., IDX["thumb_black"]] = prev_white * ntb[None, :]
        tr[..., IDX["five_black"]] = nfb5[None, :]
        tr[..., IDX["weak_finger"]] = nwk[None, :]
        trans.append(tr.astype(np.float32))
        gapped.append(onsets[e] - onsets[e - 1] >= 1.0)
    return Prepared(piece, staff, notes, events, states, init, trans,
                    np.array(gapped, dtype=bool), chord)


def prepare(notes: list[Note]) -> list[Prepared]:
    by: dict[tuple, list] = {}
    for n in notes:
        by.setdefault((n.piece, n.staff), []).append(n)
    return [_prepare_staff(pc, st, ns) for (pc, st), ns in by.items()]


def _anchor_penalty(p: Prepared, anchors: dict) -> dict:
    """event -> [S] cost that rules out states contradicting a given finger (note index -> finger)."""
    pen = {}
    for e, ev in enumerate(p.events):
        for j, ni in enumerate(ev):
            if ni in anchors:
                bad = p.states[e][:, j] != anchors[ni]
                pen[e] = pen.get(e, 0) + np.where(bad, 1e6, 0.0).astype(np.float32)
    return pen


def decode(p: Prepared, w: np.ndarray, anchors: dict | None = None) -> list[int]:
    """anchors: optional {index into p.notes: finger} the path must keep (a finger he gave it)."""
    w = np.asarray(w, dtype=np.float64)
    gd = float(np.clip(w[F], 0.0, 1.0))
    wf = w[:F].astype(np.float32)
    wg = wf.copy()
    wg[DISCOUNT_IDX] *= gd
    pen = _anchor_penalty(p, anchors) if anchors else {}
    cost = (p.init_feats + p.chord_feats[0]) @ wf + pen.get(0, 0)
    backs = []
    for t, tr in enumerate(p.trans_feats):
        m = cost[:, None] + tr @ (wg if p.gapped[t] else wf)
        back = m.argmin(axis=0)
        backs.append(back)
        cost = m[back, np.arange(m.shape[1])] + p.chord_feats[t + 1] @ wf + pen.get(t + 1, 0)
    s = int(cost.argmin())
    path = [s]
    for back in reversed(backs):
        s = int(back[s])
        path.append(s)
    path.reverse()
    out = [0] * len(p.notes)
    for e, s in enumerate(path):
        for j, ni in enumerate(p.events[e]):
            out[ni] = int(p.states[e][s][j])
    return out


def suggest(notes: list[Note], weights: dict | None = None) -> dict[int, int]:
    w = weights_vec(weights or {})
    res: dict[int, int] = {}
    for p in prepare(notes):
        for n, f in zip(p.notes, decode(p, w)):
            res[id(n)] = f
    return res


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: engine.py score.musicxml")
        sys.exit(1)
    allnotes = read_notes(Path(sys.argv[1]))
    sug = suggest(allnotes)
    for staff in (1, 2):
        ns = [n for n in allnotes if n.staff == staff]
        if not ns:
            continue
        print(f"--- staff {staff} ({'RH' if staff == 1 else 'LH'}) ---")
        print("bar midi written suggested")
        for n in ns[:40]:
            print(f"{n.bar + 1:3d} {n.midi:4d} {n.finger:5d} {sug[id(n)]:5d}")
        fingered = [n for n in ns if n.finger]
        hit = sum(1 for n in fingered if sug[id(n)] == n.finger)
        rate = hit / len(fingered) if fingered else 0.0
        print(f"match rate: {hit}/{len(fingered)} = {rate:.3f}")
