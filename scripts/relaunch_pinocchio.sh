#!/usr/bin/env bash
# Quit and reopen the tutor on the Mac, in the background, only through the gate (#8788), and
# record that this launch is ours so it doesn't restart the quiet clock. He keeps his place.
# Never call git/python3/cc/osascript on the Mac (dialogs on his screen).
set -euo pipefail
here=$(dirname "${BASH_SOURCE[0]}")
[[ -f "$here/local.env" ]] && source "$here/local.env"
PINOCCHIO_HOST=${PINOCCHIO_HOST:?set PINOCCHIO_HOST or scripts/local.env}

gate=$(bash "$here/pinocchio_state.sh") || { printf '%s\n' "$gate" 'Not relaunched: the gate is closed.'; exit 1; }
printf '%s\n' "$gate"
quiet=$(sed -n 's/^quiet since: //p' <<<"$gate" | tr -d '\r')

ssh -o BatchMode=yes -o ConnectTimeout=8 "$PINOCCHIO_HOST" 'bash -s' <<'REMOTE'
set -euo pipefail
touch "$HOME/Library/Application Support/MidiTutor/restore-next"
pkill -x MidiTutor || true
for ((i=0; i<15; i++)); do
  pgrep -x MidiTutor >/dev/null || break
  sleep 1
done
if pgrep -x MidiTutor >/dev/null; then echo 'Not relaunched: MidiTutor ignored SIGTERM for 15 s.' >&2; exit 1; fi
open -g -a "$HOME/Applications/MidiTutor.app"
REMOTE

sleep "${RELAUNCH_WAIT:-5}"
if [[ -n "$quiet" ]]; then bash "$here/pinocchio_state.sh" record "$quiet"; fi
echo 'MidiTutor relaunched.'
