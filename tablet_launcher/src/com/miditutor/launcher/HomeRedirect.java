package com.miditutor.launcher;

import android.accessibilityservice.AccessibilityService;
import android.content.Intent;
import android.util.Log;
import android.view.accessibility.AccessibilityEvent;

/**
 * Fire OS will not let Amazon's launcher be disabled or replaced as Home (#8172), so this
 * swaps it for our Home page whenever it comes to the front: the same no-root approach as
 * Fire Toolbox's "LauncherHijack". The service config limits it to Amazon's launcher and
 * window-state events, and it reads no screen content. Enabled over adb only with Todd's yes:
 *   settings put secure enabled_accessibility_services com.miditutor.launcher/.HomeRedirect
 *   settings put secure accessibility_enabled 1
 * Undo: settings delete secure enabled_accessibility_services
 */
public class HomeRedirect extends AccessibilityService {
    @Override
    public void onAccessibilityEvent(AccessibilityEvent e) {
        Log.i("HomeRedirect", "event " + e.getEventType() + " pkg=" + e.getPackageName() + " cls=" + e.getClassName());
        if (e.getEventType() != AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) return;
        if (!"com.amazon.firelauncher".contentEquals(e.getPackageName() == null ? "" : e.getPackageName())) return;
        Intent home = new Intent(this, Home.class);
        home.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
        startActivity(home);
        Log.i("HomeRedirect", "Amazon home came up; switched to ours");
    }

    @Override
    public void onInterrupt() { }

    @Override
    protected void onServiceConnected() {
        Log.i("HomeRedirect", "connected");
    }
}
