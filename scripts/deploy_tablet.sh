#!/usr/bin/env bash
# The tablet copy of the tutor (#7132): build it, copy it onto the Fire tablet, open it there.
#
#   scripts/deploy_tablet.sh            build (npm run build:web), push, open in the tablet's Chrome
#   scripts/deploy_tablet.sh --no-build push the out/web already built, then open
#   scripts/deploy_tablet.sh --push-only build + push, leave the tablet's screen alone
#
# It lives at /sdcard/MidiTutor/{index.html,pieces.js} and Chrome opens it as
# file:///sdcard/MidiTutor/index.html: a secure context where Web MIDI sees the Roland,
# with no server and no network, so it works away from home. Re-run after his pieces
# change: pieces.js is baked at build time from PINOCCHIO's ~/MidiTutor Pieces (#8178: he
# edits holds and fingering on the Mac, so Solace's copy goes stale), pulled read-only with scp
# into out/web-pieces. If the Mac can't be reached it falls back to Solace's copy, LOUDLY.
#   scripts/deploy_tablet.sh --build-only  pull + build, no tablet needed
#   ... --publish  also publish the build for the tablet's own updater (#8339), after the
#   tablet e2es pass on it (scripts/publish_tablet.py; rollback: publish_tablet.py rollback).
#   Without --publish nothing is published. --build-only --publish needs no tablet.
#
# The tablet's adb serial comes from TABLET=<ip:5555>, else ~/.config/miditutor/tablet (one line,
# kept off the repo: it is public). With the
# Roland in the tablet's only USB port, adb has to be over Wi-Fi ("adb tcpip 5555" once over
# USB; that lasts until the tablet reboots).
set -euo pipefail
cd "$(dirname "$0")/.."
TABLET="${TABLET:-$(cat "$HOME/.config/miditutor/tablet" 2>/dev/null || true)}"
[ -n "$TABLET" ] || { echo "set TABLET=<ip:5555> or write it to ~/.config/miditutor/tablet" >&2; exit 2; }
DEST=/sdcard/MidiTutor
URL="file://$DEST/index.html"
export MSYS_NO_PATHCONV=1 # Git Bash would turn /sdcard/... into C:/Program Files/Git/sdcard/...

build=1 open=1 publish=0
for arg in "$@"; do
  case "$arg" in
    --no-build) build=0 ;;
    --push-only) open=0 ;;
    --build-only) build=2 ;;
    --publish) publish=1 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

# Pull the Mac's pieces (read-only: scp FROM it, nothing runs there) into a clean folder.
pull_mac_pieces() {
  local host stage=out/web-pieces
  host=$(sed -n 's/.*"pinocchio_host": *"\([^"]*\)".*/\1/p' scripts/local_config.json 2>/dev/null || true)
  rm -rf "$stage" && mkdir -p "$stage"
  # A missing *.jsonl/*.json makes scp exit non-zero after copying the rest; the check below decides.
  [ -n "$host" ] && scp -q -p -o ConnectTimeout=8 -o BatchMode=yes \
    "$host:MidiTutor\\ Pieces/*.musicxml" "$host:MidiTutor\\ Pieces/*.json" \
    "$host:MidiTutor\\ Pieces/*.jsonl" "$stage/" || true
  # Scan review offline (#8260): layouts, logs, his Mac outbox and the line crops (~45 MB).
  if [ -n "$host" ] && ls "$stage"/*.musicxml >/dev/null 2>&1; then
    mkdir -p "$stage/review"
    scp -q -p -o ConnectTimeout=8 -o BatchMode=yes "$host:MidiTutor\\ Pieces/review/*.layout.json" \
      "$host:MidiTutor\\ Pieces/review/*.jsonl" "$stage/review/" || true
    scp -q -r -p -o ConnectTimeout=8 -o BatchMode=yes "$host:MidiTutor\\ Pieces/review-pages" "$stage/" ||
      echo "!!!!!!!! could not pull the scan crops from Pinocchio: Review on the tablet will lack pictures" >&2
    echo "review: $(ls "$stage"/review/*.layout.json 2>/dev/null | wc -l) scan layouts from Pinocchio"
  fi
  if ls "$stage"/*.musicxml >/dev/null 2>&1; then
    echo "pieces: $(ls "$stage"/*.musicxml | wc -l) scores from Pinocchio ($host)"
    export MIDITUTOR_PIECES_DIR="$(pwd -W 2>/dev/null || pwd)/$stage" # -W: a Windows path for node (MSYS_NO_PATHCONV is on)
  else
    echo "!!!!!!!! STALE: could not pull pieces from Pinocchio ($host)." >&2
    echo "!!!!!!!! The tablet gets SOLACE's ~/MidiTutor Pieces, which may lack his holds and fingering." >&2
  fi
}

if [ "$build" != 2 ]; then
  adb connect "$TABLET" >/dev/null 2>&1 || true
  adb -s "$TABLET" get-state >/dev/null || { echo "tablet $TABLET not reachable over adb" >&2; exit 1; }
fi

if [ "$build" != 0 ]; then pull_mac_pieces; npm run build:web; fi
[ "$publish" = 1 ] && .venv/Scripts/python.exe scripts/publish_tablet.py publish
[ "$build" = 2 ] && exit 0
[ -s out/web/index.html ] && [ -s out/web/pieces.js ] || { echo "out/web is not built" >&2; exit 1; }

adb -s "$TABLET" shell mkdir -p "$DEST"
# Chrome needs storage access to open a file: page (granted once; harmless to repeat).
adb -s "$TABLET" shell pm grant com.android.chrome android.permission.READ_EXTERNAL_STORAGE || true
# #8301: under temporary names, then renamed into place, so a tab loading mid-deploy never reads half a file.
adb -s "$TABLET" push out/web/index.html "$DEST/index.html.new"
adb -s "$TABLET" push out/web/pieces.js "$DEST/pieces.js.new"
adb -s "$TABLET" shell "mv '$DEST/pieces.js.new' '$DEST/pieces.js' && mv '$DEST/index.html.new' '$DEST/index.html'"
# The scan crops for Review (#8260), one file per piece; a fresh folder so a dropped piece goes.
if [ -d out/web/crops ]; then
  adb -s "$TABLET" shell rm -rf "$DEST/crops"
  adb -s "$TABLET" push out/web/crops "$DEST/" >/dev/null
  echo "pushed $(ls out/web/crops | wc -l) scan crop files"
fi
# #8301: stamp.js last, once everything it names is on the tablet: an open tutor tab compares it
# with the build it loaded each time it comes back into view, and reloads when they differ.
[ -s out/web/stamp.js ] && adb -s "$TABLET" push out/web/stamp.js "$DEST/" >/dev/null
echo "pushed to $TABLET:$DEST"

if [ "$open" = 1 ]; then
  # #8301: no new tab. Our home screen, then Chrome brought forward: the tutor tab goes out of view
  # and back, sees the new stamp.js and reloads. Only with no tab yet does it get the page (once).
  adb -s "$TABLET" shell am start -n com.miditutor.launcher/.Home >/dev/null
  sleep 1
  adb -s "$TABLET" shell monkey -p com.android.chrome -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
  echo "brought the tablet's Chrome forward: an open tutor tab reloads itself; with none open, tap Piano Tutor"
fi
