package com.miditutor.launcher;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.Service;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanRecord;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.media.midi.MidiDevice;
import android.media.midi.MidiDeviceInfo;
import android.media.midi.MidiManager;
import android.media.midi.MidiOutputPort;
import android.media.midi.MidiReceiver;
import android.net.Uri;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.ParcelUuid;
import android.os.Parcelable;
import android.os.SystemClock;
import android.util.Log;
import android.widget.Toast;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.UUID;

public class MidiHold extends Service {
    public static final String PAGE = "file:///sdcard/MidiTutor/index.html";

    private static final String TAG = "MidiHold";
    private static final UUID MIDI_SERVICE_UUID =
            UUID.fromString("03B80E5A-EDE8-4B33-A751-6CE34EC4C700");
    private static final long SCAN_TIMEOUT_MS = 10000;
    private static final long FALLBACK_MS = 3000;
    private static final long STOP_AFTER_NOT_FOUND_MS = 5000;
    private static final long IDLE_CHECK_MS = 60000;
    private static final long IDLE_LIMIT_MS = 30L * 60 * 1000;
    // #8256: after the piano goes away, how long we keep looking for it to come back.
    private static final long WATCH_LIMIT_MS = 30L * 60 * 1000;
    private static final long REOPEN_TAP_MS = 10000; // #8301: two taps this close together open the page afresh

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private MidiManager midiManager;
    private BluetoothLeScanner scanner;

    private MidiDevice held;
    private MidiOutputPort port;
    private String heldAddress;
    private long lastActivity;

    private boolean scanning;      // a BLE scan is running
    private boolean busy;          // scanning or waiting for openBluetoothDevice
    private boolean pendingOpen;   // openTutor() still owed for this start
    private long lastTapAt;        // #8301: elapsedRealtime of the last tap on Piano Tutor
    private boolean reopenPage;    // #8301: this tap came within REOPEN_TAP_MS of the last one
    private boolean enableTried;
    private boolean watching;      // #8256: the piano went away; scanning (no timeout) for it to come back
    private BluetoothDevice fallbackDevice;
    private String status = "Starting";

    private final MidiManager.DeviceCallback deviceCallback = new MidiManager.DeviceCallback() {
        @Override
        public void onDeviceRemoved(MidiDeviceInfo info) {
            String addr = addressOf(info);
            if (held != null && addr != null && addr.equals(heldAddress)) {
                Log.i(TAG, "Device removed: " + addr);
                closeHeld();
                // #8256: switched off (or out of range). Before, the service stopped here and nothing
                // relinked the piano until Piano Tutor was tapped again: the tutor said "No MIDI device"
                // even after the piano was back on. Now we watch for it and relink on our own.
                startWatch();
            }
        }
    };

    private final ScanCallback scanCallback = new ScanCallback() {
        @Override
        public void onScanResult(int callbackType, ScanResult result) {
            handleResult(result);
        }

        @Override
        public void onBatchScanResults(List<ScanResult> results) {
            for (ScanResult r : results) handleResult(r);
        }

        @Override
        public void onScanFailed(int errorCode) {
            Log.w(TAG, "Scan failed: " + errorCode); // the 10 s timeout handles the fallout
        }
    };

    private final Runnable timeoutTask = new Runnable() {
        @Override
        public void run() {
            Log.w(TAG, "Timeout, piano not found");
            stopScan();
            busy = false;
            notFound("Piano not found");
        }
    };

    private final Runnable fallbackTask = new Runnable() {
        @Override
        public void run() {
            if (scanning && fallbackDevice != null) {
                Log.i(TAG, "No named match, using unnamed fallback");
                accept(fallbackDevice);
            }
        }
    };

    private final Runnable retryScanTask = new Runnable() {
        @Override
        public void run() {
            startScan();
        }
    };

    private final Runnable idleTask = new Runnable() {
        @Override
        public void run() {
            if (held == null) return;
            if (SystemClock.elapsedRealtime() - lastActivity > IDLE_LIMIT_MS) {
                Log.i(TAG, "Idle stop");
                closeHeld();
                stopSelf();
            } else {
                mainHandler.postDelayed(this, IDLE_CHECK_MS);
            }
        }
    };

    private final Runnable watchLimitTask = new Runnable() {
        @Override
        public void run() {
            Log.i(TAG, "Watch limit, piano did not come back");
            watching = false;
            stopScan();
            busy = false;
            setStatus("Piano off");
            stopSelf();
        }
    };

    private void startWatch() {
        watching = true;
        busy = false;
        setStatus("Piano off: will reconnect when it is switched on");
        mainHandler.removeCallbacks(watchLimitTask);
        mainHandler.postDelayed(watchLimitTask, WATCH_LIMIT_MS);
        startScan();
    }

    // #8339: while the service runs, look for a newer tutor build every 6 h (the tap already checked).
    private final Runnable updateTask = new Runnable() {
        @Override
        public void run() {
            Updater.checkAsync(MidiHold.this, false);
            mainHandler.postDelayed(this, Updater.EVERY_MS);
        }
    };

    private final Runnable stopTask = new Runnable() {
        @Override
        public void run() {
            stopSelf();
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        midiManager = (MidiManager) getSystemService(Context.MIDI_SERVICE);
        if (midiManager != null) midiManager.registerDeviceCallback(deviceCallback, mainHandler);
        mainHandler.postDelayed(updateTask, Updater.EVERY_MS);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startForeground(1, buildNotification());
        pendingOpen = true;
        long tap = SystemClock.elapsedRealtime(); // #8301: timed at the tap, not after the piano scan
        reopenPage = lastTapAt > 0 && tap - lastTapAt < REOPEN_TAP_MS;
        lastTapAt = tap;
        mainHandler.removeCallbacks(stopTask); // a fresh start cancels a pending not-found stop
        if (midiManager == null) {
            setStatus("No MIDI support");
            toast("This tablet has no MIDI support");
            openTutor();
            return START_NOT_STICKY;
        }
        if (held != null) {
            if (isHealthy()) {
                Log.i(TAG, "Already connected, opening tutor");
                openTutor();
                return START_NOT_STICKY;
            }
            Log.i(TAG, "Held device is stale, rescanning");
            closeHeld();
        }
        if (watching) {
            Log.i(TAG, "Tapped while watching: fresh start");
            watching = false;
            mainHandler.removeCallbacks(watchLimitTask);
            stopScan();
            busy = false;
        }
        if (busy) {
            Log.i(TAG, "Scan already running, tutor will open when it finishes");
            return START_NOT_STICKY;
        }
        enableTried = false;
        // A piano that is already linked stops advertising, so a scan would never find it: open it directly.
        for (MidiDeviceInfo info : midiManager.getDevices()) {
            if (info.getType() != MidiDeviceInfo.TYPE_BLUETOOTH) continue;
            Log.i(TAG, "Already-linked Bluetooth MIDI device, opening it");
            busy = true;
            mainHandler.postDelayed(timeoutTask, SCAN_TIMEOUT_MS);
            midiManager.openDevice(info, new MidiManager.OnDeviceOpenedListener() {
                @Override
                public void onDeviceOpened(MidiDevice d) {
                    MidiHold.this.onDeviceOpened(d);
                }
            }, mainHandler);
            return START_NOT_STICKY;
        }
        startScan();
        return START_NOT_STICKY;
    }

    private void startScan() {
        BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            if (adapter != null && !enableTried) {
                enableTried = true;
                busy = true;
                Log.i(TAG, "Bluetooth off, enabling");
                adapter.enable();
                mainHandler.postDelayed(retryScanTask, 2000);
                return;
            }
            busy = false;
            Log.w(TAG, "Bluetooth is off");
            setStatus("Bluetooth is off");
            toast("Turn Bluetooth on");
            openTutor();
            scheduleStop();
            return;
        }
        scanner = adapter.getBluetoothLeScanner();
        if (scanner == null) {
            busy = false;
            setStatus("Bluetooth is off");
            toast("Turn Bluetooth on");
            openTutor();
            scheduleStop();
            return;
        }
        List<ScanFilter> filters = new ArrayList<ScanFilter>();
        filters.add(new ScanFilter.Builder()
                .setServiceUuid(new ParcelUuid(MIDI_SERVICE_UUID)).build());
        ScanSettings settings = new ScanSettings.Builder()
                .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build();
        fallbackDevice = null;
        busy = true;
        try {
            Log.i(TAG, "Scan start");
            scanner.startScan(filters, settings, scanCallback);
            scanning = true;
            if (watching) {
                Log.i(TAG, "Watching for the piano to come back");
            } else {
                setStatus("Looking for the piano");
                mainHandler.postDelayed(timeoutTask, SCAN_TIMEOUT_MS);
            }
        } catch (SecurityException e) {
            Log.e(TAG, "startScan denied", e);
            needsPermission();
        }
    }

    private void handleResult(ScanResult r) {
        if (!scanning || r == null || r.getDevice() == null) return;
        BluetoothDevice dev = r.getDevice();
        ScanRecord rec = r.getScanRecord();
        String name = rec != null ? rec.getDeviceName() : null;
        if (name == null) name = dev.getName();
        Log.i(TAG, "Scan result: name=" + name + " addr=" + dev.getAddress());
        if (name == null) {
            // Service-UUID filter already matched MIDI; wait briefly for a named device.
            if (fallbackDevice == null) {
                fallbackDevice = dev;
                mainHandler.postDelayed(fallbackTask, FALLBACK_MS);
            }
            return;
        }
        String n = name.toLowerCase(Locale.ROOT);
        if (n.contains("fp-30x") || n.contains("roland")) accept(dev);
    }

    private void accept(BluetoothDevice dev) {
        stopScan();
        mainHandler.removeCallbacks(fallbackTask);
        try {
            Log.i(TAG, "Opening " + dev.getAddress());
            midiManager.openBluetoothDevice(dev, new MidiManager.OnDeviceOpenedListener() {
                @Override
                public void onDeviceOpened(MidiDevice d) {
                    MidiHold.this.onDeviceOpened(d);
                }
            }, mainHandler);
        } catch (SecurityException e) {
            Log.e(TAG, "openBluetoothDevice denied", e);
            needsPermission();
        }
    }

    private void onDeviceOpened(MidiDevice d) {
        busy = false;
        mainHandler.removeCallbacks(timeoutTask);
        mainHandler.removeCallbacks(stopTask); // a late success must outlive the not-found stop
        if (d == null && watching) {
            Log.w(TAG, "Reopen failed, still watching");
            mainHandler.postDelayed(retryScanTask, 2000);
            return;
        }
        if (watching) {
            watching = false;
            mainHandler.removeCallbacks(watchLimitTask);
            Log.i(TAG, "Piano back");
        }
        if (d == null) {
            Log.w(TAG, "Open failed");
            setStatus("Couldn't connect to the piano");
            toast("Turn the piano on");
            openTutor();
            scheduleStop();
            return;
        }
        if (held != null) closeHeld();
        held = d;
        heldAddress = addressOf(d.getInfo());
        lastActivity = SystemClock.elapsedRealtime();
        try {
            port = d.openOutputPort(0);
            if (port != null) {
                // Only stamps activity; Chrome opens its own port for real input.
                port.connect(new MidiReceiver() {
                    @Override
                    public void onSend(byte[] msg, int offset, int count, long timestamp) {
                        lastActivity = SystemClock.elapsedRealtime();
                    }
                });
            } else {
                Log.w(TAG, "Output port 0 unavailable, idle stamp disabled");
            }
        } catch (RuntimeException e) {
            Log.w(TAG, "Output port failed", e);
        }
        Log.i(TAG, "Open ok: " + heldAddress);
        setStatus("Piano connected");
        mainHandler.removeCallbacks(idleTask);
        mainHandler.postDelayed(idleTask, IDLE_CHECK_MS);
        openTutor();
    }

    private void notFound(String msg) {
        setStatus(msg);
        toast("Turn the piano on");
        openTutor();
        // #8256: tapped before the piano was on (a cold start on a trip): keep looking, so switching
        // it on afterwards links it with no second tap.
        startWatch();
    }

    private void needsPermission() {
        stopScan();
        busy = false;
        mainHandler.removeCallbacks(timeoutTask);
        setStatus("Needs location permission");
        toast("Needs location permission");
        openTutor();
        scheduleStop();
    }

    private void scheduleStop() {
        mainHandler.removeCallbacks(stopTask);
        mainHandler.postDelayed(stopTask, STOP_AFTER_NOT_FOUND_MS);
    }

    private void stopScan() {
        if (scanning && scanner != null) {
            try {
                scanner.stopScan(scanCallback);
            } catch (RuntimeException e) {
                Log.w(TAG, "stopScan failed", e); // e.g. Bluetooth switched off meanwhile
            }
        }
        scanning = false;
    }

    private void openTutor() {
        if (!pendingOpen) return; // once per start
        pendingOpen = false;
        // #8301: every tap used to hand Chrome the page again, and Chrome made a new tab each time
        // (a dozen of them by 12/19). Once the tutor tab exists, bring Chrome forward on it instead.
        // Two taps within REOPEN_TAP_MS open the page afresh: the escape when the tutor tab was closed
        // or Chrome is showing another tab. A newer deploy reloads itself in the tab (stamp.js).
        SharedPreferences prefs = getSharedPreferences("tutor", MODE_PRIVATE);
        if (prefs.getLong("openedAt", 0) > 0 && !reopenPage) {
            Intent front = getPackageManager().getLaunchIntentForPackage("com.android.chrome");
            if (front != null) {
                front.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                try {
                    startActivity(front);
                    Log.i(TAG, "Tutor tab already open: brought Chrome forward");
                    return;
                } catch (ActivityNotFoundException e) {
                    Log.w(TAG, "Chrome launch intent failed, opening the page", e);
                }
            }
        }
        prefs.edit().putLong("openedAt", System.currentTimeMillis()).apply();
        Intent open = new Intent(Intent.ACTION_VIEW, Uri.parse(PAGE));
        open.setClassName("com.android.chrome", "com.google.android.apps.chrome.Main");
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        open.putExtra("com.android.browser.application_id", getPackageName());
        try {
            startActivity(open);
        } catch (ActivityNotFoundException e) {
            Log.w(TAG, "Chrome missing", e);
            toast("Chrome is needed for the piano tutor");
        }
    }

    private boolean isHealthy() {
        if (held == null || heldAddress == null) return false;
        for (MidiDeviceInfo info : midiManager.getDevices()) {
            if (heldAddress.equals(addressOf(info))) return true;
        }
        return false;
    }

    private static String addressOf(MidiDeviceInfo info) {
        if (info == null || info.getType() != MidiDeviceInfo.TYPE_BLUETOOTH) return null;
        Parcelable p = info.getProperties().getParcelable(MidiDeviceInfo.PROPERTY_BLUETOOTH_DEVICE);
        return p instanceof BluetoothDevice ? ((BluetoothDevice) p).getAddress() : null;
    }

    private void closeHeld() {
        try {
            if (port != null) port.close();
        } catch (IOException e) {
            Log.w(TAG, "Port close failed", e);
        }
        port = null;
        try {
            if (held != null) held.close();
        } catch (IOException e) {
            Log.w(TAG, "Device close failed", e);
        }
        held = null;
        heldAddress = null;
        mainHandler.removeCallbacks(idleTask);
    }

    @SuppressWarnings("deprecation")
    private Notification buildNotification() {
        return new Notification.Builder(this)
                .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
                .setContentTitle("Piano Tutor")
                .setContentText(status)
                .setOngoing(true)
                .build();
    }

    private void setStatus(String s) {
        status = s;
        Log.i(TAG, "Status: " + s);
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) nm.notify(1, buildNotification());
    }

    private void toast(final String msg) {
        mainHandler.post(new Runnable() {
            @Override
            public void run() {
                Toast.makeText(MidiHold.this, msg, Toast.LENGTH_LONG).show();
            }
        });
    }

    @Override
    public void onDestroy() {
        Log.i(TAG, "onDestroy");
        stopScan();
        closeHeld();
        if (midiManager != null) midiManager.unregisterDeviceCallback(deviceCallback);
        mainHandler.removeCallbacksAndMessages(null);
        stopForeground(true);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
