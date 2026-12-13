"""Evaluate automatic fingering against the fingering already on his scores (#6996 spike).

Tunes engine.py weights on the train split only; the headline is held-out + gold (Sorcerer's).
Run: .venv/Scripts/python.exe scripts/fingering/evaluate.py --pianoplayer --md out.md
"""
import argparse
import hashlib
import io
import json
import math
import re
import sys
import tempfile
import time
from collections import defaultdict
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import engine  # noqa: E402
from extract import default_library, library_pieces, read_notes  # noqa: E402

OFFSET = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7}
COLS = ["overall", "RH", "LH", "dense", "sparse", "chord", "single",
        "stretch", "at_shift", "in_position", "bars"]
COL_TITLES = {"bars": "bars all-correct"}


def key_of(n):
    return (n.staff, n.bar, round(n.onset, 3), n.midi)


def analyze(notes):
    """Per-note flags from the written score: chord, stretch, shift (None if undefined)."""
    info = {}
    for staff in sorted({n.staff for n in notes}):
        sn = sorted((n for n in notes if n.staff == staff), key=lambda n: n.onset)
        by_onset = defaultdict(list)
        for n in sn:
            by_onset[round(n.onset, 3)].append(n)
        prev_lead, last = {}, None
        for o in sorted(by_onset):
            prev_lead[o] = last
            last = next((n for n in by_onset[o] if not n.chord), by_onset[o][0])
        prev_pos = None  # position of the previous fingered single note
        for n in sn:
            o = round(n.onset, 3)
            single = len(by_onset[o]) == 1
            pl = prev_lead[o]
            shift = None
            if single and n.finger:
                p = n.midi if staff == 1 else -n.midi
                pos = p - OFFSET[n.finger]
                if prev_pos is not None:
                    shift = abs(pos - prev_pos) > 2
                prev_pos = pos
            info[id(n)] = dict(chord=not single, shift=shift,
                               stretch=pl is not None and abs(n.midi - pl.midi) > 9)
    return info


def iter_items(notes, info, pred):
    """Yield (note, flags, predicted finger); pred maps key -> fingers in order."""
    used = defaultdict(int)
    for n in notes:
        k = key_of(n)
        lst = pred.get(k) if pred else None
        i = used[k]
        used[k] += 1
        yield n, info[id(n)], (lst[i] if lst and i < len(lst) else 0)


def score(data, stems, preds):
    acc = defaultdict(lambda: [0, 0])
    bars = {}
    for stem in stems:
        notes, kind, info = data[stem]
        for n, fl, p in iter_items(notes, info, preds.get(stem)):
            if not n.finger or p == -1:  # -1: a finger he gave it (anchor), not scored
                continue
            ok = int(p == n.finger)
            names = ["overall", "RH" if n.staff == 1 else "LH", kind,
                     "chord" if fl["chord"] else "single"]
            if fl["stretch"]:
                names.append("stretch")
            if fl["shift"] is not None:
                names.append("at_shift" if fl["shift"] else "in_position")
            for nm in names:
                acc[nm][0] += 1
                acc[nm][1] += ok
            bk = (stem, n.staff, n.bar)
            bars[bk] = bars.get(bk, True) and bool(ok)
    acc["bars"] = [len(bars), sum(bars.values())]
    return {c: {"n": acc[c][0], "match": acc[c][1] / acc[c][0] if acc[c][0] else None}
            for c in COLS}


def engine_preds(prepared, stems, vec):
    preds = {}
    for stem in stems:
        d = defaultdict(list)
        for prep in prepared[stem]:
            for n, f in zip(prep.notes, engine.decode(prep, vec)):
                d[key_of(n)].append(int(f))
        preds[stem] = d
    return preds


def anchored_preds(prepared, stems, vec, every_bars=None):
    """He gives one finger: at the start of each hand (every_bars=None) or the first fingered
    note of every N bars (about one per printed line). Anchored notes come back as -1."""
    preds = {}
    for stem in stems:
        d = defaultdict(list)
        for prep in prepared[stem]:
            anchors, seen = {}, set()
            for i in sorted((i for i, n in enumerate(prep.notes) if n.finger),
                            key=lambda i: prep.notes[i].onset):
                block = 0 if every_bars is None else prep.notes[i].bar // every_bars
                if block not in seen:
                    seen.add(block)
                    anchors[i] = prep.notes[i].finger
            for i, (n, f) in enumerate(zip(prep.notes, engine.decode(prep, vec, anchors))):
                d[key_of(n)].append(-1 if i in anchors else int(f))
        preds[stem] = d
    return preds


def tune(prepared, stems, iters, seed):
    gi = engine.PARAMS.index("gap_discount")
    items = [(p, [n.finger for n in p.notes]) for s in stems for p in prepared[s]]
    total = sum(1 for _, w in items for f in w if f)

    def obj(vec):
        m = 0
        for p, written in items:
            for f, g in zip(written, engine.decode(p, vec)):
                m += bool(f) and f == g
        return m / max(total, 1)

    rng = np.random.default_rng(seed)
    vec = engine.weights_vec(engine.DEFAULT_WEIGHTS)
    best = obj(vec)
    curve = [best]
    print(f"tune: start objective {best:.4f}")
    for it in range(1, iters + 1):
        cand = vec.copy()
        for i in rng.choice(len(vec), size=min(int(rng.integers(1, 4)), len(vec)), replace=False):
            if i == gi:
                cand[i] = min(1.0, max(0.0, cand[i] + rng.normal(0, 0.1)))
            else:
                cand[i] *= math.exp(rng.normal(0, 0.5))
        cand = np.maximum(cand, 0.0)
        o = obj(cand)
        if o > best:
            vec, best = cand, o
        curve.append(best)
        if it % 25 == 0:
            print(f"tune: iter {it:4d} best {best:.4f}")
    return vec, curve


def pianoplayer_preds(paths, stems, cache, failures):
    from pianoplayer.core import run_annotate
    (cache / "stripped").mkdir(parents=True, exist_ok=True)
    (cache / "pianoplayer").mkdir(parents=True, exist_ok=True)
    preds = {}
    for stem in stems:
        src = paths[stem]
        stripped = cache / "stripped" / f"{stem}.musicxml"
        out = cache / "pianoplayer" / f"{stem}.musicxml"
        try:
            if not out.exists():
                text = src.read_text(encoding="utf-8", errors="ignore")
                text = re.sub(r"<fingering[^>]*>.*?</fingering>", "", text, flags=re.S)
                text = re.sub(r"<technical>\s*</technical>", "", text)
                stripped.write_text(text, encoding="utf-8")
                with redirect_stdout(io.StringIO()):
                    run_annotate(filename=str(stripped), outputfile=str(out), quiet=True,
                                 sound_off=True, musescore=False, with_vedo=0)
            d = defaultdict(list)
            for n in read_notes(out):
                d[key_of(n)].append(min(abs(n.finger), 5))
            preds[stem] = d
        except Exception as e:  # keep going, record the failure
            failures[stem] = f"{type(e).__name__}: {e}"
            print(f"pianoplayer FAILED {stem}: {type(e).__name__}")
    return preds


def worst_groups(data, stems, preds, top=12):
    groups = {}
    for stem in stems:
        notes, _, info = data[stem]
        for n, _, p in iter_items(notes, info, preds.get(stem)):
            if n.finger:
                g = groups.setdefault((stem, n.staff, n.bar), [0, [], []])
                g[0] += p != n.finger
                g[1].append(str(n.finger))
                g[2].append(str(p))
    ranked = sorted(groups.items(), key=lambda kv: -kv[1][0])[:top]
    return [{"piece": k[0], "hand": "RH" if k[1] == 1 else "LH", "bar": k[2] + 1,
             "mismatches": g[0], "written": " ".join(g[1]), "guessed": " ".join(g[2])}
            for k, g in ranked if g[0] > 0]


def pct(x):
    return "-" if x is None else f"{100 * x:.1f}%"


def markdown(results):
    L = ["## Fingering evaluation", ""]
    for split in ("heldout", "gold", "train"):
        systems = results["metrics"].get(split)
        if not systems:
            continue
        note = " (training data, for contrast only)" if split == "train" else ""
        L += [f"### {split}{note}", ""]
        first = next(iter(systems.values()))
        heads = [f"{COL_TITLES.get(c, c)} (n={first[c]['n']})" for c in COLS]
        L += ["| system | " + " | ".join(heads) + " |",
              "|---|" + "---|" * len(COLS)]
        for name, m in systems.items():
            L.append(f"| {name} | " + " | ".join(pct(m[c]["match"]) for c in COLS) + " |")
        L.append("")
    L += ["### Worst disagreements (tuned engine, held-out + gold)", "",
          "| piece | hand | bar | written | guessed |", "|---|---|---|---|---|"]
    for w in results["worst"]:
        L.append(f"| {w['piece']} | {w['hand']} | {w['bar']} | {w['written']} | {w['guessed']} |")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", default=str(default_library()))
    ap.add_argument("--gold", default="sorcerers-apprentice")
    ap.add_argument("--holdout-mod", type=int, default=5)
    ap.add_argument("--tune-iters", type=int, default=400)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--pianoplayer", action="store_true")
    ap.add_argument("--cache", default=str(Path(tempfile.gettempdir()) / "miditutor-fingering-cache"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--md", default=None)
    a = ap.parse_args()
    cache = Path(a.cache)
    cache.mkdir(parents=True, exist_ok=True)
    out_path = Path(a.out) if a.out else cache / "results.json"

    gold_set = {s.strip() for s in a.gold.split(",") if s.strip()}
    paths, data = {}, {}
    split = {"gold": [], "heldout": [], "train": []}
    for p in library_pieces(Path(a.library)):
        notes = read_notes(p)
        if not notes:
            continue
        dense = sum(1 for n in notes if n.finger) / len(notes) >= 0.8
        paths[p.stem] = p
        data[p.stem] = (notes, "dense" if dense else "sparse", analyze(notes))
        if p.stem in gold_set:
            split["gold"].append(p.stem)
        elif int(hashlib.md5(p.stem.encode()).hexdigest(), 16) % a.holdout_mod == 0:
            split["heldout"].append(p.stem)
        else:
            split["train"].append(p.stem)
    print(f"pieces: {len(data)} total, {len(split['train'])} train")
    print("held-out:", ", ".join(split["heldout"]) or "(none)")
    print("gold:", ", ".join(split["gold"]) or "(none)")

    # Prepare once, reuse for every decode.
    prepared = {s: engine.prepare(data[s][0]) for s in data}

    vec_def = engine.weights_vec(engine.DEFAULT_WEIGHTS)
    vec_tuned, curve = tune(prepared, split["train"], a.tune_iters, a.seed)
    systems = {"engine-default": engine_preds(prepared, list(data), vec_def),
               "engine-tuned": engine_preds(prepared, list(data), vec_tuned),
               "tuned+first-finger": anchored_preds(prepared, list(data), vec_tuned),
               "tuned+finger-per-4-bars": anchored_preds(prepared, list(data), vec_tuned, 4)}

    failures = {}
    if a.pianoplayer:
        t0 = time.time()
        hg = split["heldout"] + split["gold"]
        pp = pianoplayer_preds(paths, hg, cache, failures)
        dt = time.time() - t0
        print(f"pianoplayer heldout+gold took {dt:.1f}s")
        if dt < 60:
            pp.update(pianoplayer_preds(paths, split["train"], cache, failures))
        else:
            print("pianoplayer: skipping train (too slow)")
        systems["pianoplayer"] = pp

    metrics = {}
    for sp, stems in split.items():
        if not stems:
            continue
        metrics[sp] = {}
        for name, preds in systems.items():
            if name == "pianoplayer" and not all(s in preds or s in failures for s in stems):
                continue  # train not run for the baseline
            # a piece pianoplayer crashed on is reported in failures, not scored as all-wrong
            metrics[sp][name] = score(data, [s for s in stems if s in preds], preds)
        print(f"{sp}: " + ", ".join(f"{n}={pct(m['overall']['match'])}"
                                     for n, m in metrics[sp].items()))

    worst = worst_groups(data, split["heldout"] + split["gold"], systems["engine-tuned"])
    for w in worst:
        print(f"worst: {w['piece']} {w['hand']} bar {w['bar']}: {w['written']} / {w['guessed']}")

    results = {"metrics": metrics, "tuned_weights": engine.weights_dict(vec_tuned),
               "default_weights": engine.weights_dict(vec_def), "train_curve": curve,
               "pieces": split, "pianoplayer_failures": failures, "worst": worst}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2, default=float), encoding="utf-8")
    print("wrote", out_path)
    if a.md:
        Path(a.md).write_text(markdown(results), encoding="utf-8")
        print("wrote", a.md)


if __name__ == "__main__":
    main()
