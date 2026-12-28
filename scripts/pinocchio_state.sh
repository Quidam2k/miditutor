#!/usr/bin/env bash
# Read Pinocchio's live /state and the deploy gate (#10143: last note >= 20 min ago, invite off).
# Read-only: it only runs tr and curl on the Mac. All parsing happens HERE, on purpose (#10251):
# git, python3, cc and make are Xcode CLT shims there, and running one over ssh puts an
# "install developer tools" dialog on his screen.
# Prints the gate on stdout; exit 0 = open, 1 = closed, 2 = could not read it.
# Piano off counts as quiet at once (#8788): two reads 20 s apart that both say not connected.
# `record <quiet since, ms>`: note that the running app is one OUR script just launched, so that
# launch doesn't restart the quiet clock (relaunch_pinocchio.sh, deploy_pinocchio.sh).
set -euo pipefail

# Machine-specific host (gitignored): scripts/local.env, or set PINOCCHIO_HOST.
[[ -f "$(dirname "${BASH_SOURCE[0]}")/local.env" ]] && source "$(dirname "${BASH_SOURCE[0]}")/local.env"
PINOCCHIO_HOST=${PINOCCHIO_HOST:?set PINOCCHIO_HOST or scripts/local.env}
support='Library/Application Support/MidiTutor'

record=${RELAUNCH_RECORD:-$(dirname "${BASH_SOURCE[0]}")/.relaunch-pinocchio}

read_state() {
  ssh -o BatchMode=yes -o ConnectTimeout=8 "$PINOCCHIO_HOST" \
    "T=\$(tr -d '[:space:]' < \"\$HOME/$support/api-token\"); curl -s --max-time 3 -H \"Authorization: Bearer \$T\" http://127.0.0.1:47800/state; echo; P=\$(pgrep -x MidiTutor | head -1); echo \"PID:\$P\"; echo \"ETIME:\$(ps -o etime= -p \$P 2>/dev/null)\""
}
unreachable() {
  echo 'gate: unknown (could not reach the app; it may be closed)'
  exit 2
}

judge='
import json, os, sys, time
mode, record = sys.argv[1], sys.argv[2]

def minutes(etime):  # ps etime: [[dd-]hh:]mm:ss
    days, _, rest = etime.strip().rpartition("-")
    parts = [int(p) for p in rest.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    return int(days or 0) * 1440 + parts[0] * 60 + parts[1] + parts[2] / 60

def parse(raw):
    body, mark, tail = raw.rpartition("ETIME:")
    body, _, pid = (body if mark else raw).rpartition("PID:")
    try:
        up = minutes(tail) if mark and tail.strip() else None
    except ValueError:
        up = None
    try:
        s = json.loads(body if _ else pid)
    except ValueError:
        s = None
    return s, pid.strip() if _ else "", up

def piano_off(s, up):
    d = (s or {}).get("device") or {}
    return bool(s and s.get("ok") is True and s.get("rendererConnected") is True and d.get("midiEnabled") is True
                and not d.get("error") and d.get("connected") is False and up is not None and up >= 1)

reads = [parse(r) for r in sys.stdin.read().split("\x1e") if r.strip()]
if mode == "off":
    sys.exit(0 if reads and piano_off(reads[0][0], reads[0][2]) else 1)

now = time.time()
if mode == "record":
    _, pid, up = reads[0] if reads else (None, "", None)
    if not pid or up is None:
        sys.exit("relaunch not recorded: the app is not running")
    with open(record, "w") as f:
        json.dump({"pid": pid, "launched": now - up * 60, "quiet_since": int(sys.argv[3]), "written": now}, f)
    print(f"relaunch recorded (pid {pid})")
    sys.exit(0)

# An error reply (401 and the like) is JSON too: only a real /state counts.
if not reads or any(not isinstance(r[0], dict) or r[0].get("ok") is not True for r in reads):
    print("gate: unknown (no JSON from /state)")
    sys.exit(2)
s, pid, up = reads[-1]
invite = bool((s.get("invite") or {}).get("active"))
last = s.get("lastNoteAt")
idle = None if last is None else (now * 1000 - last) / 60000
# #5353: no note since launch counts from the launch. He may have just opened it to play, so a
# launch under 20 min old (or an unreadable one) stays closed; one days old is idle (11/8: 2 days).
# Except a launch that was ours (#8788): that one counts from where the quiet really began.
since_launch = last is None and up is not None
ours = None
if since_launch:
    idle = up
    try:
        with open(record) as f:
            r = json.load(f)
        if r["pid"] == pid and abs(now - up * 60 - r["launched"]) <= 5 and now - r["written"] < 12 * 3600:
            ours = idle = (now * 1000 - r["quiet_since"]) / 60000
    except (OSError, ValueError, KeyError, TypeError):
        pass
open_ = not invite and idle is not None and idle >= 20
off = piano_off(reads[0][0], reads[0][2])
if off:
    # Seen off once: the second look must agree, or he may have just switched it on.
    off = len(reads) == 2 and piano_off(s, up)
    open_ = off
print(f"invite active: {invite}")
if ours is not None:
    print(f"last note: none since our relaunch; quiet for {ours:.0f} min")
elif since_launch:
    print(f"last note: none since launch {up:.0f} min ago")
else:
    print("last note: none since launch (idle time unknown)" if idle is None else f"last note: {idle:.1f} min ago")
if off:
    print("piano off")
if idle is not None:
    print(f"quiet since: {int(now * 1000 - idle * 60000)}")
print("gate: OPEN" if open_ else "gate: CLOSED")
sys.exit(0 if open_ else 1)
'

if [[ ${1:-} == record ]]; then
  state=$(read_state) || unreachable
  printf '%s' "$state" | python -c "$judge" record "$record" "${2:?record <quiet since, ms>}"
  exit
fi

first=$(read_state) || unreachable
second=
if printf '%s' "$first" | python -c "$judge" off "$record"; then
  sleep "${PIANO_OFF_WAIT:-20}"
  second=$(read_state) || unreachable
fi
printf '%s\x1e%s' "$first" "$second" | python -c "$judge" gate "$record"
