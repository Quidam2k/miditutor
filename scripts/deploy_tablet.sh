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
# change on Solace: pieces.js is baked from ~/MidiTutor Pieces at build time.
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

build=1 open=1
for arg in "$@"; do
  case "$arg" in
    --no-build) build=0 ;;
    --push-only) open=0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

adb connect "$TABLET" >/dev/null 2>&1 || true
adb -s "$TABLET" get-state >/dev/null || { echo "tablet $TABLET not reachable over adb" >&2; exit 1; }

[ "$build" = 1 ] && npm run build:web
[ -s out/web/index.html ] && [ -s out/web/pieces.js ] || { echo "out/web is not built" >&2; exit 1; }

adb -s "$TABLET" shell mkdir -p "$DEST"
# Chrome needs storage access to open a file: page (granted once; harmless to repeat).
adb -s "$TABLET" shell pm grant com.android.chrome android.permission.READ_EXTERNAL_STORAGE || true
adb -s "$TABLET" push out/web/index.html out/web/pieces.js "$DEST/"
echo "pushed to $TABLET:$DEST"

if [ "$open" = 1 ]; then
  adb -s "$TABLET" shell am start -a android.intent.action.VIEW \
    -n com.android.chrome/com.google.android.apps.chrome.Main -d "$URL" >/dev/null
  echo "opened $URL in the tablet's Chrome (an open tab: pull down to reload it)"
fi
