package com.miditutor.launcher;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.util.DisplayMetrics;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.content.ActivityNotFoundException;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;

public class Home extends Activity {

    private ListView appList;
    private final List<ResolveInfo> apps = new ArrayList<ResolveInfo>();
    private ArrayAdapter<ResolveInfo> adapter;

    private int dp(float v) {
        DisplayMetrics dm = getResources().getDisplayMetrics();
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, dm));
    }

    private Button makeButton(String text, int sp, int color, int heightDp) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        b.setTextColor(Color.WHITE);
        b.setAllCaps(false);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius(dp(16));
        b.setBackground(bg);
        b.setMinHeight(heightDp);
        return b;
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setBackgroundColor(Color.parseColor("#111111"));
        root.setPadding(dp(16), dp(32), dp(16), dp(16));

        int screenW = getResources().getDisplayMetrics().widthPixels;
        Button main = makeButton("Piano Tutor", 36, Color.parseColor("#2E7D32"), dp(140));
        main.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                startService(new Intent(Home.this, MidiHold.class));
                Toast.makeText(Home.this, "Looking for the piano...", Toast.LENGTH_SHORT).show();
            }
        });
        root.addView(main, new LinearLayout.LayoutParams((int) (screenW * 0.4f), dp(140)));

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER);
        String[] names = {"Chrome", "Settings", "All apps"};
        for (final String name : names) {
            Button b = makeButton(name, 24, Color.parseColor("#333333"), dp(72));
            b.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { onMediumButton(name); }
            });
            LinearLayout.LayoutParams lp =
                    new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(72));
            lp.setMargins(dp(16), dp(16), dp(16), dp(16));
            row.addView(b, lp);
        }
        root.addView(row, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        appList = new ListView(this);
        appList.setVisibility(View.GONE);
        root.addView(appList, new LinearLayout.LayoutParams(
                (int) (screenW * 0.6f), 0, 1f));

        setContentView(root);
    }

    private void onMediumButton(String name) {
        if (name.equals("Chrome")) {
            launch(getPackageManager().getLaunchIntentForPackage("com.android.chrome"));
        } else if (name.equals("Settings")) {
            launch(new Intent(android.provider.Settings.ACTION_SETTINGS));
        } else if (appList.getVisibility() == View.VISIBLE) {
            appList.setVisibility(View.GONE);
        } else {
            showApps();
        }
    }

    private void launch(Intent i) {
        try {
            // getLaunchIntentForPackage returns null when Chrome is missing
            if (i == null) throw new ActivityNotFoundException();
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "Can't open that", Toast.LENGTH_SHORT).show();
        }
    }

    private void showApps() {
        if (adapter == null) {
            adapter = new AppAdapter(this, apps);
            appList.setAdapter(adapter);
            appList.setOnItemClickListener(new android.widget.AdapterView.OnItemClickListener() {
                @Override public void onItemClick(android.widget.AdapterView<?> p, View v, int pos, long id) {
                    ActivityInfo ai = apps.get(pos).activityInfo;
                    Intent i = new Intent(Intent.ACTION_MAIN);
                    i.addCategory(Intent.CATEGORY_LAUNCHER);
                    i.setClassName(ai.packageName, ai.name);
                    launch(i);
                }
            });
        }
        loadApps();
        appList.setVisibility(View.VISIBLE);
    }

    private void loadApps() {
        final PackageManager pm = getPackageManager();
        Intent q = new Intent(Intent.ACTION_MAIN);
        q.addCategory(Intent.CATEGORY_LAUNCHER);
        List<ResolveInfo> found = pm.queryIntentActivities(q, 0);
        apps.clear();
        for (ResolveInfo ri : found) {
            if (!getPackageName().equals(ri.activityInfo.packageName)) apps.add(ri);
        }
        Collections.sort(apps, new Comparator<ResolveInfo>() {
            @Override public int compare(ResolveInfo a, ResolveInfo b) {
                return a.loadLabel(pm).toString().compareToIgnoreCase(b.loadLabel(pm).toString());
            }
        });
        adapter.notifyDataSetChanged();
    }

    @Override
    protected void onResume() {
        super.onResume();
        // apps may have been installed or removed while we were away
        if (adapter != null && appList.getVisibility() == View.VISIBLE) loadApps();
    }

    @Override
    public void onBackPressed() {
        // a home screen must never finish
        if (appList != null && appList.getVisibility() == View.VISIBLE) {
            appList.setVisibility(View.GONE);
        }
    }

    private class AppAdapter extends ArrayAdapter<ResolveInfo> {
        AppAdapter(Context c, List<ResolveInfo> items) { super(c, 0, items); }

        @Override
        public View getView(int pos, View convert, ViewGroup parent) {
            LinearLayout row;
            ImageView icon;
            TextView label;
            if (convert == null) {
                row = new LinearLayout(getContext());
                row.setOrientation(LinearLayout.HORIZONTAL);
                row.setGravity(Gravity.CENTER_VERTICAL);
                row.setPadding(dp(8), dp(8), dp(8), dp(8));
                icon = new ImageView(getContext());
                row.addView(icon, new LinearLayout.LayoutParams(dp(48), dp(48)));
                label = new TextView(getContext());
                label.setTextSize(TypedValue.COMPLEX_UNIT_SP, 20);
                label.setTextColor(Color.WHITE);
                label.setPadding(dp(16), 0, 0, 0);
                row.addView(label);
                row.setTag(new View[] {icon, label});
            } else {
                row = (LinearLayout) convert;
                View[] tag = (View[]) row.getTag();
                icon = (ImageView) tag[0];
                label = (TextView) tag[1];
            }
            PackageManager pm = getPackageManager();
            ResolveInfo ri = getItem(pos);
            icon.setImageDrawable(ri.loadIcon(pm));
            label.setText(ri.loadLabel(pm));
            return row;
        }
    }
}
