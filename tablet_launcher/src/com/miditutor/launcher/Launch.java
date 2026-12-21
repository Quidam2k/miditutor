package com.miditutor.launcher;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.widget.Toast;

/**
 * The home-screen icon for the tablet copy of MidiTutor (#7132). Since 1.3 it starts MidiHold,
 * which links the piano over Bluetooth MIDI and keeps the link open (the tablet's USB MIDI
 * hangs on the FP-30X's first note), then opens file:///sdcard/MidiTutor/index.html in Chrome.
 * This activity uses Theme.NoDisplay, so it must finish() before onResume: the service, not
 * this activity, waits for the piano and opens Chrome. targetSdkVersion 23 on purpose: from 24
 * on, handing a file: URI to another app throws FileUriExposedException.
 * Since 1.8 (#8339) each tap also checks Solace for a newer tutor build, in the background (Updater).
 */
public class Launch extends Activity {
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Toast.makeText(this, "Looking for the piano...", Toast.LENGTH_SHORT).show();
        startService(new Intent(this, MidiHold.class));
        Updater.checkAsync(this, true); // background thread: the tutor still opens at once
        finish();
    }
}
