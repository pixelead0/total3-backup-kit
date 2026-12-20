package com.clip.postest.util;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** Minimal programmatic-UI helpers (no androidx, no resources). */
public final class Ui {
    private Ui() {}

    public static Button button(Context c, String label, View.OnClickListener l) {
        Button b = new Button(c);
        b.setText(label);
        b.setAllCaps(false);
        b.setOnClickListener(l);
        return b;
    }

    /** Compact button for dense rows (tabs, link bar). */
    public static Button small(Context c, String label, View.OnClickListener l) {
        Button b = button(c, label, l);
        b.setTextSize(12f);
        b.setPadding(6, 0, 6, 0);
        b.setMinWidth(0);
        b.setMinimumWidth(0);
        return b;
    }

    /** Adds views to a row with equal weights. */
    public static LinearLayout weighted(Context c, View... views) {
        LinearLayout r = row(c);
        for (View v : views) r.addView(v, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        return r;
    }

    public static CheckBox check(Context c, String label, boolean on) {
        CheckBox cb = new CheckBox(c);
        cb.setText(label);
        cb.setChecked(on);
        return cb;
    }

    public static TextView status(Context c) {
        TextView t = new TextView(c);
        t.setTextIsSelectable(true);
        t.setTextColor(Color.WHITE);
        t.setBackgroundColor(0xFF101418);
        t.setTypeface(Typeface.MONOSPACE);
        t.setTextSize(11f);
        t.setPadding(16, 16, 16, 16);
        t.setText("");
        return t;
    }

    /** Highlighted single-block summary (e.g. printer paper/temperature, masked card). */
    public static TextView summary(Context c) {
        TextView t = new TextView(c);
        t.setTypeface(Typeface.MONOSPACE);
        t.setTextSize(13f);
        t.setTextColor(Color.WHITE);
        t.setBackgroundColor(0xFF263238);
        t.setPadding(16, 10, 16, 10);
        return t;
    }

    /** Wrap a status TextView so long logs scroll. */
    public static ScrollView scroll(Context c, View child) {
        ScrollView s = new ScrollView(c);
        s.addView(child, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT));
        return s;
    }

    public static LinearLayout col(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    public static LinearLayout row(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.HORIZONTAL);
        return l;
    }

    public static TextView label(Context c, String s) {
        TextView t = new TextView(c);
        t.setText(s);
        t.setPadding(16, 12, 16, 4);
        return t;
    }

    /** Standard panel tail: the log pane fills the remaining height. */
    public static void addLog(LinearLayout root, Context c, LogView lv) {
        root.addView(scroll(c, lv.view()), new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));
    }
}
