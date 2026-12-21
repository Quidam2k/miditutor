package com.miditutor.launcher;

import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Launcher 1.8 (#8339): keeps /sdcard/MidiTutor current from Solace on its own, on a background
 * thread, so the tutor still opens at once. Runs when the icon is tapped (Launch) and every 6 h
 * while MidiHold runs. Config (server bases + token) comes from /sdcard/MidiTutor/update.json,
 * {"bases": [...], "token": "..."}, pushed once over adb: it is copied into prefs and the file
 * deleted. One status line goes to the same beacon the page uses (pieces.js "beacon"), never the token.
 * A verified newer launcher APK is offered (package installer) only on a tap, never mid-practice.
 */
final class Updater {
    static final long EVERY_MS = 6L * 60 * 60 * 1000;

    private static final String TAG = "Updater";
    private static final File ROOT = new File("/sdcard/MidiTutor");
    private static final Pattern BEACON = Pattern.compile("\"beacon\":\"(https?://[^\"]+)\"");

    private Updater() { }

    /** fromTap: the icon was tapped, so a waiting launcher update may open the installer. */
    static void checkAsync(Context context, final boolean fromTap) {
        final Context app = context.getApplicationContext();
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    check(app, fromTap);
                } catch (RuntimeException e) {
                    Log.w(TAG, "Update check failed: " + e.getClass().getSimpleName());
                }
            }
        }, "updater").start();
    }

    @SuppressWarnings("deprecation") // PackageInfo.versionCode: fine on this Android 9 tablet
    private static void check(Context app, boolean fromTap) {
        SharedPreferences prefs = app.getSharedPreferences("updater", Context.MODE_PRIVATE);
        importConfig(prefs);
        String token = prefs.getString("token", "");
        List<String> bases = new ArrayList<String>();
        for (String b : prefs.getString("bases", "").split("\n")) if (!b.trim().isEmpty()) bases.add(b.trim());
        if (token.isEmpty() || bases.isEmpty()) {
            Log.i(TAG, "Not configured (no update.json yet)");
            return;
        }
        int own;
        try {
            own = app.getPackageManager().getPackageInfo(app.getPackageName(), 0).versionCode;
        } catch (PackageManager.NameNotFoundException e) {
            own = Integer.MAX_VALUE; // can't tell: never offer a launcher
        }
        UpdateCore.Result r = UpdateCore.run(bases, token, ROOT, own, new UpdateCore.Log() {
            @Override
            public void line(String msg) {
                Log.i(TAG, msg);
            }
        });
        Log.i(TAG, "Result: " + r);
        if (r.kind.equals("busy")) return;
        prefs.edit().putLong("lastCheckAt", System.currentTimeMillis()).putString("lastResult", r.toString()).apply();
        beacon(r, fromTap);
        if (r.launcherApk != null && fromTap) offerInstall(app, r.launcherApk);
    }

    /** Copies update.json into prefs and deletes it (the token must not sit on shared storage). */
    private static void importConfig(SharedPreferences prefs) {
        File f = new File(ROOT, "update.json");
        if (!f.isFile()) return;
        try {
            JSONObject o = new JSONObject(new String(readAll(new FileInputStream(f)), "UTF-8"));
            JSONArray arr = o.getJSONArray("bases");
            StringBuilder bases = new StringBuilder();
            for (int i = 0; i < arr.length(); i++) bases.append(arr.getString(i)).append('\n');
            prefs.edit().putString("bases", bases.toString()).putString("token", o.getString("token")).commit();
            Log.i(TAG, "Imported update.json: " + arr.length() + " bases");
        } catch (Exception e) {
            Log.w(TAG, "update.json unreadable: " + e.getClass().getSimpleName());
        }
        if (!f.delete()) Log.w(TAG, "Could not delete update.json (WRITE_EXTERNAL_STORAGE granted?)");
    }

    /** One fire-and-forget event to the page's beacon, read from the installed pieces.js. */
    private static void beacon(UpdateCore.Result r, boolean fromTap) {
        HttpURLConnection c = null;
        try {
            Matcher m = BEACON.matcher(new String(readAll(new FileInputStream(new File(ROOT, "pieces.js"))), "UTF-8"));
            if (!m.find()) return;
            JSONObject ev = new JSONObject();
            ev.put("t", System.currentTimeMillis());
            ev.put("kind", "update");
            ev.put("result", r.kind);
            ev.put("stamp", r.stamp == null ? JSONObject.NULL : r.stamp);
            ev.put("downloaded", r.downloaded);
            ev.put("removed", r.removed);
            ev.put("detail", r.detail);
            ev.put("launcher", r.launcherVersion);
            ev.put("why", fromTap ? "tap" : "periodic");
            byte[] body = new JSONObject().put("events", new JSONArray().put(ev)).toString().getBytes("UTF-8");
            c = (HttpURLConnection) new URL(m.group(1)).openConnection();
            c.setConnectTimeout(3000);
            c.setReadTimeout(3000);
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "text/plain");
            c.setFixedLengthStreamingMode(body.length);
            OutputStream os = c.getOutputStream();
            os.write(body);
            os.close();
            c.getResponseCode();
        } catch (Exception e) {
            Log.i(TAG, "Beacon not reached: " + e.getClass().getSimpleName()); // away from home: fine
        } finally {
            if (c != null) c.disconnect();
        }
    }

    /** targetSdk 23, so a file: Uri to the package installer is allowed (24+ would need a FileProvider). */
    private static void offerInstall(Context app, File apk) {
        Intent i = new Intent(Intent.ACTION_VIEW);
        i.setDataAndType(Uri.fromFile(apk), "application/vnd.android.package-archive");
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            app.startActivity(i);
            Log.i(TAG, "Offered launcher install: " + apk.getName());
        } catch (ActivityNotFoundException e) {
            Log.w(TAG, "No package installer");
        }
    }

    private static byte[] readAll(InputStream in) throws java.io.IOException {
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            return out.toByteArray();
        } finally {
            in.close();
        }
    }
}
