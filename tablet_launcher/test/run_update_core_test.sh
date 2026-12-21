#!/usr/bin/env bash
# Desktop test for the launcher's updater core (#8339): compiles UpdateCore.java (the APK source,
# pure Java) with UpdateCoreTest.java and runs cases (a)-(k). Prints ALL PASS, exits 1 on a failure.
#   bash tablet_launcher/test/run_update_core_test.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT=out/update_core_test
rm -rf "$OUT"; mkdir -p "$OUT"
javac --release 8 -Xlint:-options -d "$OUT" \
  tablet_launcher/src/com/miditutor/launcher/UpdateCore.java tablet_launcher/test/UpdateCoreTest.java
java -cp "$OUT" com.miditutor.launcher.UpdateCoreTest
