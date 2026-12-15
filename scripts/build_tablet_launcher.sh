#!/usr/bin/env bash
# The "Piano Tutor" home-screen icon for the Fire tablet (#7132): a one-activity APK that opens
# file:///sdcard/MidiTutor/index.html in Chrome (Chrome won't make a home-screen icon for a file: page).
# Built with the Android SDK's command-line tools, no Gradle:
#   scripts/build_tablet_launcher.sh            -> out/tablet_launcher/piano-tutor.apk
#   scripts/build_tablet_launcher.sh --install  ... then adb install -r it on the tablet (see deploy_tablet.sh for TABLET)
set -euo pipefail
cd "$(dirname "$0")/.."
SDK="${ANDROID_HOME:-$LOCALAPPDATA/Android/Sdk}"
BT="$SDK/build-tools/34.0.0"
JAR="$SDK/platforms/android-34/android.jar"
SRC=tablet_launcher
OUT=out/tablet_launcher
rm -rf "$OUT"; mkdir -p "$OUT/classes" "$OUT/res" "$OUT/dex"

javac --release 8 -classpath "$JAR" -d "$OUT/classes" "$SRC"/src/com/miditutor/launcher/*.java 2>&1 | grep -v "^warning: \[options\]\|^1 warning" || true
"$BT/d8.bat" --min-api 23 --lib "$JAR" --output "$OUT/dex" "$OUT"/classes/com/miditutor/launcher/*.class
"$BT/aapt2.exe" compile --dir "$SRC/res" -o "$OUT/res/res.zip"
"$BT/aapt2.exe" link -I "$JAR" --manifest "$SRC/AndroidManifest.xml" -o "$OUT/unsigned.apk" "$OUT/res/res.zip"
(cd "$OUT/dex" && jar uf ../unsigned.apk classes.dex)
"$BT/zipalign.exe" -f 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"
"$BT/apksigner.bat" sign --ks "$HOME/.android/debug.keystore" --ks-pass pass:android --key-pass pass:android \
  --out "$OUT/piano-tutor.apk" "$OUT/aligned.apk"
echo "built $OUT/piano-tutor.apk"

if [ "${1:-}" = "--install" ]; then
  TABLET="${TABLET:-$(cat "$HOME/.config/miditutor/tablet" 2>/dev/null || true)}"
  [ -n "$TABLET" ] || { echo "set TABLET=<ip:5555> or write it to ~/.config/miditutor/tablet" >&2; exit 2; }
  adb -s "$TABLET" install -r "$OUT/piano-tutor.apk"
fi
