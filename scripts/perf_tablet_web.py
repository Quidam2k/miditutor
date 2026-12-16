"""Measure tablet score-following latency under CPU throttling (#8212).

Usage: <python with playwright> scripts/perf_tablet_web.py [options]
PASS means the cursor advanced beyond --last-bar without stalling, p95 was
under 100 ms, and no play-phase long task exceeded 200 ms. With --burst-from (the page frozen on
purpose while he plays on): PASS means the cursor caught up to exactly the chord he reached.
Variants: --resize-at (his tap goes full screen), --pause-at, --wrong-every, --reopen (boot restore).
Burst replays come from a clean run's --json; scripts/e2e_tablet_bar11.py does both.
"""

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

INIT = """
const input = {
  id: "fake-1", name: "FP-30X MIDI", manufacturer: "Roland", type: "input",
  version: "1", state: "connected", connection: "open",
  onmidimessage: null, onstatechange: null,
  open() { return Promise.resolve(input); },
  close() { return Promise.resolve(input); },
  addEventListener() {}, removeEventListener() {}
};
const access = {
  inputs: new Map([["fake-1", input]]), outputs: new Map(),
  sysexEnabled: false, onstatechange: null, addEventListener() {}, removeEventListener() {}
};
navigator.requestMIDIAccess = () => Promise.resolve(access);
window.__fakeMidiChord = (notesOff, notesOn, gapMs) => new Promise(resolve => {
  const messages = [...notesOff.map(n => [0x80, n, 0]), ...notesOn.map(n => [0x90, n, 64])];
  function send() {
    if (!messages.length) return resolve(performance.now());
    const bytes = messages.shift();
    input.onmidimessage && input.onmidimessage({
      data: new Uint8Array(bytes), timeStamp: performance.now(), type: "midimessage"
    });
    if (messages.length) setTimeout(send, gapMs);
    else resolve(performance.now());
  }
  send();
});
// Every message queued up front at its own time, so a frozen page gets them in order, as Web MIDI does.
window.__fakeMidiSchedule = (msgs) => {
  const base = performance.now();
  for (const [bytes, offset] of msgs)
    setTimeout(() => input.onmidimessage && input.onmidimessage({
      data: new Uint8Array(bytes), timeStamp: base + offset, type: "midimessage"}), offset);
};
window.__perf = {screens: [], longtasks: []};
new PerformanceObserver(list => {
  for (const e of list.getEntries())
    window.__perf.longtasks.push({start: e.startTime, ms: e.duration});
}).observe({entryTypes: ["longtask"]});
const timer = setInterval(() => {
  const tb = window.tutorBridge;
  if (!tb) return;
  const orig = tb.screen;
  tb.screen = s => {
    window.__perf.screens.push({t: performance.now(), measure: s.measure,
      status: s.status, remaining: s.remaining, wrong: s.wrongCount});
    return orig(s);
  };
  const origEv = tb.event;
  window.__perf.follow = [];
  tb.event = ev => {
    if (ev && (ev.kind === "follow" || ev.kind === "overrun" || ev.kind === "keep-overrun"))
      window.__perf.follow.push({t: performance.now(), kind: ev.kind, note: ev.note, result: ev.result, why: ev.why});
    return origEv && origEv(ev);
  };
  clearInterval(timer);
}, 50);
"""

LATEST = "window.__perf.screens.at(-1)"
ADVANCE = """([sent, prev]) => window.__perf.screens.find(s =>
  s.t > sent && (s.measure !== prev.measure ||
    JSON.stringify(s.remaining) !== JSON.stringify(prev.remaining)))"""


def midi(name):
    letter, accidental, octave = re.fullmatch(r"([A-G])(bb?|#|x|)(-?\d+)", name).groups()
    base = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    return 12 * (int(octave) + 1) + base[letter] + {"": 0, "#": 1, "b": -1, "bb": -2, "x": 2}[accidental]


def open_piece(page, piece):
    page.wait_for_timeout(1000)
    page.get_by_role("button", name="Score", exact=True).click(timeout=30000)
    selector = f'select:has(option[value={json.dumps(piece, ensure_ascii=False)}])'
    page.locator(selector).first.select_option(value=piece)
    page.wait_for_function("""() => {
      const s = window.__perf.screens.at(-1);
      return s?.status === "ready" && s.measure === 1 && s.remaining?.length;
    }""", timeout=120000)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=Path("out/web/index.html"))
    parser.add_argument("--piece", default="file:sorcerers-apprentice.musicxml")
    parser.add_argument("--throttle", type=float, default=6.0)
    parser.add_argument("--last-bar", type=int, default=40)
    parser.add_argument("--gap", type=float, default=0.25)
    parser.add_argument("--hold", action="append", default=[], metavar="NOTE@BAR")
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--burst-from", type=Path, help="a clean run's --json: its steps are the chords to replay in a burst")
    parser.add_argument("--burst-at", type=int, default=20, help="step index where the page freezes")
    parser.add_argument("--burst-steps", type=int, default=6, help="chords he plays during the freeze")
    parser.add_argument("--freeze-ms", type=int, default=2000)
    parser.add_argument("--reopen", action="store_true", help="open, reload, open again; measure the second open")
    parser.add_argument("--trace-open", action="store_true", help="with --trace: trace opening the piece instead of playing it")
    parser.add_argument("--wrong-every", type=int, default=0, help="strike a wrong key (a semitone up) before every Nth chord")
    parser.add_argument("--pause-at", action="append", default=[], metavar="BAR:SECS", help="hesitate this long before bar BAR")
    parser.add_argument("--resize-at", action="append", default=[], metavar="BAR:WxH", help="resize the page at bar BAR (his tap = full screen)")
    args = parser.parse_args()
    holds = {tuple(map(int, h.split("@"))) for h in args.hold}
    index = (Path(__file__).resolve().parents[1] / args.index).resolve()
    pauses = {int(b): float(x) for b, x in (a.split(":") for a in args.pause_at)}
    resizes = {int(b): tuple(map(int, x.split("x"))) for b, x in (a.split(":") for a in args.resize_at)}
    steps, down, stuck, events = [], set(), None, []
    burst = [st["notes"] for st in json.loads(args.burst_from.read_text())["all_steps"]] if args.burst_from else None
    last_miss, misses = None, 0

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--mute-audio"])
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 632})
            page.add_init_script(script=INIT)
            page.route("**/beacon", lambda route: route.abort())  # never post test runs into the tablet's real log
            cdp = page.context.new_cdp_session(page)
            cdp.send("Emulation.setCPUThrottlingRate", {"rate": args.throttle})
            cats = ["devtools.timeline", "disabled-by-default-devtools.timeline", "disabled-by-default-v8.cpu_profiler", "v8.execute"]
            if args.trace and args.trace_open:
                browser.start_tracing(page=page, path=args.trace, screenshots=False, categories=cats)
            t0 = time.perf_counter()
            try:
                page.goto(index.as_uri())
                for opening in range(2 if args.reopen else 1):
                    if opening:  # the second open, the way the tablet boots: his zoom etc. already kept
                        t0 = time.perf_counter()
                        page.reload()
                    open_piece(page, args.piece)
            except PlaywrightTimeoutError:

                print("Timed out opening Score or waiting for measure 1 to be ready.", file=sys.stderr)
                return 2
            load_ms = round((time.perf_counter() - t0) * 1000)
            load_longtasks = page.evaluate("window.__perf.longtasks.map(e => Math.round(e.ms))")

            if args.trace and args.trace_open:
                browser.stop_tracing()
            elif args.trace:
                browser.start_tracing(page=page, path=args.trace, screenshots=False, categories=cats)
            play_start = page.evaluate("performance.now()")
            try:
                for _ in range(600):
                    for delay in (0, 1000):
                        if delay:
                            page.wait_for_timeout(delay)
                        s = page.evaluate(LATEST)
                        remaining = [n for n in map(midi, s["remaining"] or [])
                                     if (n, s["measure"]) not in holds]
                        if remaining or s["measure"] > args.last_bar:
                            break
                    if s["measure"] > args.last_bar:
                        break
                    if not remaining:
                        stuck = {k: s.get(k) for k in ("measure", "remaining", "wrong")}
                        break
                    bar = s["measure"]
                    if bar in pauses:
                        events.append({"at": page.evaluate("performance.now()") - play_start, "pause": bar})
                        page.wait_for_timeout(pauses.pop(bar) * 1000)
                    if bar in resizes:
                        w, h = resizes.pop(bar)
                        events.append({"at": page.evaluate("performance.now()") - play_start, "resize": [w, h]})
                        cdp.send("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})
                    if burst and len(steps) == args.burst_at:
                        chords = burst[args.burst_at:args.burst_at + args.burst_steps]
                        expect = burst[args.burst_at + args.burst_steps] if len(burst) > args.burst_at + args.burst_steps else None
                        if sorted(remaining) != sorted(chords[0]):
                            print(f"burst: cursor not where the clean run was ({remaining} vs {chords[0]})", file=sys.stderr)
                        # Freeze the page, and meanwhile play the next chords 300 ms apart: they all
                        # reach the app in one burst when the freeze ends, as on the tablet.
                        plan = []
                        for chord in chords:
                            plan.append(([n for n in chord if n in down], chord))
                            down.update(chord)
                        t_burst = page.evaluate("performance.now()")
                        msgs = []
                        for i, (off, on) in enumerate(plan):
                            seq = [[0x80, n, 0] for n in off] + [[0x90, n, 64] for n in on]
                            msgs += [[b, 50 + i * 300 + j * 30] for j, b in enumerate(seq)]
                        page.evaluate("""([msgs, freeze]) => {
                          setTimeout(() => { const end = performance.now() + freeze; while (performance.now() < end) {} }, 0);
                          window.__fakeMidiSchedule(msgs);
                        }""", [msgs, args.freeze_ms])
                        page.wait_for_timeout(args.freeze_ms + len(chords) * 300 + 1500)
                        after = page.evaluate(LATEST)
                        got = sorted(n for n in map(midi, after["remaining"] or []) if (n, after["measure"]) not in holds)
                        events.append({"burst": len(chords), "freeze_ms": args.freeze_ms, "after_bar": after["measure"],
                                       "waits_for": after["remaining"], "expected": expect, "in_step": got == sorted(expect or [])})
                        events.append({"follow_during_burst": page.evaluate("t => window.__perf.follow.filter(e => e.t >= t)", t_burst)})
                        burst = None
                        continue
                    if args.wrong_every and len(steps) % args.wrong_every == args.wrong_every - 1:
                        wrong = max(remaining) + 1
                        page.evaluate("([a,b]) => window.__fakeMidiChord(a,b,30)", [[], [wrong]])
                        page.evaluate("([a,b]) => window.__fakeMidiChord(a,b,30)", [[wrong], []])
                        page.wait_for_timeout(150)
                    off = [n for n in remaining if n in down]
                    sent = page.evaluate("([a,b]) => window.__fakeMidiChord(a,b,30)", [off, remaining])
                    down.update(remaining)
                    try:
                        advanced = page.wait_for_function(ADVANCE, arg=[sent, s], timeout=5000).json_value()
                        steps.append({"measure": s["measure"], "notes": remaining, "ms": advanced["t"] - sent})
                        last_miss, misses = None, 0
                    except PlaywrightTimeoutError:
                        position = (s["measure"], s["remaining"])
                        misses = misses + 1 if position == last_miss else 1
                        last_miss = position
                        if misses >= 3:
                            stuck = {k: s.get(k) for k in ("measure", "remaining", "wrong")}
                            break
                    page.wait_for_timeout(args.gap * 1000)
            finally:
                page.evaluate("a => window.__fakeMidiChord(a, [], 0)", sorted(down))
                if args.trace and not args.trace_open:
                    browser.stop_tracing()
            final_measure = page.evaluate(LATEST)["measure"]
            tasks = page.evaluate("t => window.__perf.longtasks.filter(e => e.start >= t)", play_start)
        finally:
            browser.close()

    times = sorted(step["ms"] for step in steps)
    n = len(times)
    p50 = times[math.ceil(n * 0.50) - 1] if n else None
    p95 = times[math.ceil(n * 0.95) - 1] if n else None
    over = [{"start_ms_since_play": e["start"] - play_start, "ms": e["ms"]}
            for e in tasks if e["ms"] > 200]
    result = {
        "throttle": args.throttle, "piece": args.piece,
        "load_ms": load_ms, "load_longtasks": load_longtasks,
        "steps": n, "final_measure": final_measure, "stuck": stuck,
        "advance_ms": {"p50": p50, "p95": p95, "max": max(times, default=None), "n": n},
        "play_longtasks": {"count": len(tasks), "max_ms": max((e["ms"] for e in tasks), default=0),
                           "over_200": over},
        "events": events,
        "all_steps": steps,
        "worst_steps": sorted(steps, key=lambda step: step["ms"], reverse=True)[:5],
    }
    output = json.dumps(result, indent=2, ensure_ascii=True)
    print(output)
    if args.json:
        args.json.write_text(output + "\n", encoding="utf-8")
    if args.burst_from:  # the freeze is on purpose: pass = the cursor caught up with him exactly
        bursts = [e for e in events if "in_step" in e]
        passed = stuck is None and final_measure > args.last_bar and bool(bursts) and all(e["in_step"] for e in bursts)
    else:
        passed = stuck is None and final_measure > args.last_bar and p95 is not None and p95 < 100 and not over
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
