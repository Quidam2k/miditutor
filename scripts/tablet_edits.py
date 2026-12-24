"""#8543: the tablet's way into the list. The page brings its taps, and gets back the scores that changed.

The tablet's folder here is a box like the others: score_sync.py takes the taps out of it and puts the scores in.
From the tablet only one kind of thing is ever written: a small file with fingers and ties, in `edits/`. Never a
score, never a name the tablet chose. Off unless the key file exists.

A message is a line with its signature, then JSON. The key itself never travels, and the answer is signed over the
question's signature: away from home, whoever has this address can neither read the key nor pretend to be Solace.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from pathlib import Path

from score_sync import Folder, Tablet

MOST_BYTES = 2 * 1024 * 1024
PIECES_AT_ONCE = 10
FRESH_MS = 30_000
MOST = 2**53
VALUES = {"finger": {"", "1", "2", "3", "4", "5"}, "tie": {"", "hold"}}
TAP = {"id", "piece", "device", "counter", "made", "master", "seen", "notes", "marks"}
MARK = {"id", "kind", "value", "measure", "staff", "onset", "midi"}


def sign(key: bytes, *parts: bytes) -> str:
    return hmac.new(key, b"\n".join(parts), hashlib.sha256).hexdigest()


def read_key(path: Path) -> bytes | None:
    """None = switched off. A key too short to be one counts as none."""
    try:
        key = path.read_text(encoding="utf-8").strip().encode()
    except (OSError, UnicodeDecodeError):
        return None
    return key if len(key) >= 32 else None


def number(value, whole: bool = True) -> bool:
    return type(value) in ((int,) if whole else (int, float)) and abs(value) < MOST  # never so of NaN


def is_tap(tap) -> bool:
    """Exactly what the page writes, and nothing else: this is the only thing it can put on our disk."""
    if not isinstance(tap, dict) or tap.keys() != TAP or not isinstance(tap["marks"], list) or not tap["marks"]:
        return False
    if not all(isinstance(tap[k], str) and len(tap[k]) <= 300 for k in ("id", "piece", "device", "master", "notes")):
        return False
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", tap["id"]) or not re.fullmatch(r"tablet-[0-9a-f]{8}", tap["device"]):
        return False
    if not all(number(tap[k]) and tap[k] >= 0 for k in ("counter", "made", "seen")):
        return False
    return all(isinstance(m, dict) and m.keys() == MARK and m["id"] == f"{tap['id']}/{i}"
               and isinstance(m["kind"], str) and isinstance(m["value"], str) and m["value"] in VALUES.get(m["kind"], ())
               and number(m["measure"]) and number(m["staff"]) and number(m["onset"], False) and number(m["midi"], False)
               for i, m in enumerate(tap["marks"]))


def keep(box: Folder, tap) -> bool:
    """On the disk, and read back. One that is there is never written over."""
    if not is_tap(tap):
        return False
    rel, data = f"edits/{tap['counter']:08d}-{tap['id']}.json", json.dumps(tap, sort_keys=True).encode()
    if rel not in box.read([rel]):
        box.write(rel, data)
    return box.read([rel]).get(rel) == data


def news(box: Folder, have: dict) -> tuple[list[dict], bool]:
    """The pieces of which the tablet has another score or manifest, a few at a time; whether there are more."""
    out = []
    for piece, tag in sorted(have.items()):
        if re.search(r'[/\\:*?"<>|\x00-\x1f]', piece):
            continue
        score = box.read([f"{piece}.musicxml"]).get(f"{piece}.musicxml")
        name = f"master/{piece}.{hashlib.sha256(score or b'').hexdigest()[:16]}.json"
        manifest = box.read([name]).get(name)
        if score is None or manifest is None:  # not here, or being replaced just now
            continue
        now = hashlib.sha256(manifest).hexdigest()[:16]
        if now == tag:
            continue
        if len(out) == PIECES_AT_ONCE:
            return out, True
        try:
            out.append({"piece": piece, "tag": now, "manifest": json.loads(manifest), "musicxml": score.decode("utf-8")})
        except ValueError as err:  # the others go on
            print(f"tablet sync: {ascii(piece)[1:-1]} can't be sent: {err}", flush=True)
    return out, False


def set_clock(box: Tablet, now: int, at, ours: int) -> None:
    """How far the tablet's clock is ahead, from a message it wrote right after our answer of `at`, by our clock. An older
    message, sent again or kept back on the way, says nothing: his taps would be dated wrong."""
    last = box.clock().get("at", 0)
    if number(at) and at <= ours < at + FRESH_MS and (at > last or last > ours):  # last > ours: our own clock was put back
        box.write("clock.json", json.dumps({"ahead": now - ours, "at": at}).encode())


def answer(body: bytes, root: Path, key: bytes) -> bytes | None:
    """The signed answer to a signed message; None for one that isn't from the tablet."""
    signed, _, text = body.partition(b"\n")
    if not hmac.compare_digest(signed, sign(key, b"tablet", text).encode()):
        return None
    try:
        asked = json.loads(text)
        now, taps, have = asked["now"], asked["taps"], asked["have"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    if not number(now) or not isinstance(taps, list) or not isinstance(have, dict):
        return None
    box = Tablet("tablet", root)
    ours = round(time.time() * 1000)
    set_clock(box, now, asked.get("at"), ours)  # before the taps: they are dated by it
    kept = [tap["id"] for tap in taps if keep(box, tap)]
    pieces, more = news(box, have)
    try:
        contact = int(json.loads(box.read(["edits/contact.json"])["edits/contact.json"])["at"])
    except (ValueError, KeyError, TypeError):
        contact = None  # the sync has never been here
    out = json.dumps({"at": ours, "kept": kept, "contact": contact, "pieces": pieces, "more": more}).encode()
    return sign(key, b"solace", signed, out).encode() + b"\n" + out
