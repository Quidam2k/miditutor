package com.miditutor.launcher;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.widget.Toast;

/**
 * The home-screen icon for the tablet copy of MidiTutor (#7132). Chrome will not make a
 * home-screen shortcut for a file: page, so this opens file:///sdcard/MidiTutor/index.html
 * in Chrome and closes. targetSdkVersion 23 on purpose: from 24 on, handing a file: URI to
 * another app throws FileUriExposedException.
 */
public class Launch extends Activity {
    static final String PAGE = "file:///sdcard/MidiTutor/index.html";

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Intent open = new Intent(Intent.ACTION_VIEW, Uri.parse(PAGE));
        open.setPackage("com.android.chrome");
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            startActivity(open);
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "Chrome is needed for the piano tutor", Toast.LENGTH_LONG).show();
        }
        finish();
    }
}
