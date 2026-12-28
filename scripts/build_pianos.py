"""#6294: pack the recorded pianos the tutor can play, one folder each: <out>/<id>/piano.json + *.ogg.

The recordings never go in this public repo. They travel beside the app (see src/main/pianos.ts).
Every recording starts at its hammer (no lead-in: it would be heard as delay), is cut once it has died away
or at a length limit, and is squeezed to Ogg Opus.

  python scripts/build_pianos.py <sources> <out> [salamander splendid saloon]

<sources> holds the downloads: salamander/ (sfzinstruments/SalamanderGrandPiano, CC-BY 3.0),
splendid/ (sfzinstruments' Splendid Grand Piano, public domain), pianofb/ (freepats/old-piano-FB, CC0).
"""
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf

TOPS = [26, 34, 36, 43, 46, 50, 56, 64, 72, 80, 88, 96, 104, 112, 120, 127]  # Salamander's 16 loudness levels
MAX_SECONDS = 12.0
# "gain" (dB) below makes the pianos equally loud: scripts/e2e_pianos.py --gains measures it in the app.
FFMPEG = next((str(p) for p in (Path(__file__).resolve().parents[1] / "node_modules/ffmpeg-static").glob("ffmpeg*") if p.suffix in ("", ".exe")), "ffmpeg")  # has libopus


def regions(text):
    """The <region> blocks of an sfz file as dicts (values may span lines; sample names may hold spaces)."""
    for block in re.split(r"<(?=region>|group>|global>|master>|control>)", re.sub(r"//.*", "", text)):
        if not block.startswith("region>"):
            continue
        sample = re.search(r"sample=(.+?\.(?:flac|\$EXT))", block)
        opts = dict(re.findall(r"(\w+)=(\S+)", block.replace(sample[0], "")))
        opts["sample"] = Path(sample[1].replace("$EXT", "flac")).name
        if "key" in opts:
            opts["lokey"] = opts["hikey"] = opts["pitch_keycenter"] = opts["key"]
        yield opts


def zone(opts, tune=0.0, prefix=""):
    z = {"lo": int(opts["lokey"]), "hi": int(opts["hikey"]), "key": int(opts["pitch_keycenter"]),
         "file": prefix + re.sub(r"[^A-Za-z0-9-]+", "_", opts["sample"][:-5].replace("#", "s")) + ".ogg"}
    if tune:
        z["tune"] = tune
    if float(opts.get("volume", 0)):
        z["gain"] = float(opts["volume"])
    return z


def pack_sample(src, dest, limit, keep_quiet=False):
    x, rate = sf.read(src, dtype="float32", always_2d=True)
    level = np.abs(x).max(1)
    if not keep_quiet:
        x = x[max(0, int(np.argmax(level > level.max() * 0.02)) - rate // 1000):]
    step = rate // 20
    loud = [np.abs(x[i:i + step]).max() for i in range(0, len(x), step)]
    alive = max(i for i, v in enumerate(loud) if v > level.max() * 0.0015) + 1
    x = x[:min(len(x), alive * step, int(limit * rate))].copy()
    x[:rate // 2000] *= np.linspace(0, 1, rate // 2000)[:, None]
    tail = min(len(x) // 4, rate)
    x[-tail:] *= np.cos(np.linspace(0, np.pi / 2, tail))[:, None]
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "f32le", "-ar", str(rate), "-ac", str(x.shape[1]), "-i", "-",
                    "-c:a", "libopus", "-b:a", "112k", str(dest)], input=x.tobytes(), check=True)
    return len(x) / rate


def salamander(src):
    tune = dict(re.findall(r"#define \$(TUNE\d+) +(\S+)", (src / "Data/tune_nat.txt").read_text()))
    text = (src / "Data/region.txt").read_text()
    files, layers = {}, []
    for level in range(2, 17, 2):
        zones = []
        for r in regions(text.replace("$VEL", f"v{level}")):
            z = zone(r, float(tune.get(r.get("tune", "$").lstrip("$"), 0) or 0))
            files[z["file"]] = src / "Samples" / r["sample"]
            zones.append(z)
        layers.append({"top": TOPS[level - 1], "zones": zones})
    noise = []
    for r in regions((src / "Data/hammer.txt").read_text()):
        if r["sample"].startswith("rel") and "key" in r:
            z = zone(r)
            files[z["file"]] = src / "Samples" / r["sample"]
            noise.append(z)
    return {"id": "salamander", "name": "Salamander (Yamaha grand)", "gain": 3.4, "track": 29.2, "release": 0.45, "layers": layers,
            "credit": "Salamander Grand Piano by Alexander Holm, CC BY 3.0",
            "keyUp": {"track": 32.8, "gain": -31, "zones": noise}}, files


def splendid(src):
    have = {p.name.lower(): p for p in (src / "Samples").glob("*.flac")}
    files, layers = {}, []
    for name, top in (("PP", 67), ("MP", 84), ("MF", 100), ("FF", 127)):
        zones = []
        for r in regions((src / f"Data/{name}.txt").read_text()):
            z = zone(r, float(r.get("tune", 0)))
            files[z["file"]] = have[r["sample"].lower()]
            zones.append(z)
        layers.append({"top": top, "zones": zones})
    return {"id": "splendid", "name": "Splendid (Steinway grand)", "gain": 0.3, "track": 40, "release": 0.45, "layers": layers,
            "credit": "Splendid Grand Piano by AKAI, public domain"}, files


def saloon(src):
    zones, files = [], {}
    for r in regions((src / "PianoFB 20200401.sfz").read_text()):
        z = zone(r)
        files[z["file"]] = src / "samples" / r["sample"]
        zones.append(z)
    return {"id": "saloon", "name": "Saloon (old player piano)", "gain": -1.6, "track": 30, "release": 0.5, "dull": True,
            "layers": [{"top": 127, "zones": zones}],
            "credit": "Old Piano FB by Piotr Barcz, FreePats, CC0"}, files


PIANOS = {"salamander": (salamander, "salamander"), "splendid": (splendid, "splendid"), "saloon": (saloon, "pianofb")}


def main():
    sources, out = Path(sys.argv[1]), Path(sys.argv[2])
    for name in sys.argv[3:] or PIANOS:
        build, folder = PIANOS[name]
        pack, files = build(sources / folder)
        dest = out / name
        dest.mkdir(parents=True, exist_ok=True)
        noise = {z["file"] for z in pack.get("keyUp", {}).get("zones", [])}
        with ThreadPoolExecutor(4) as pool:
            seconds = sum(pool.map(lambda job: pack_sample(job[1], dest / job[0], MAX_SECONDS, job[0] in noise), files.items()))
        (dest / "piano.json").write_text(json.dumps(pack, indent=1), encoding="utf-8")
        size = sum(p.stat().st_size for p in dest.iterdir()) / 1e6
        print(f"{name}: {len(files)} recordings, {size:.0f} MB on disk, about {seconds * 48000 * 8 / 1e6:.0f} MB of memory")


if __name__ == "__main__":
    main()
