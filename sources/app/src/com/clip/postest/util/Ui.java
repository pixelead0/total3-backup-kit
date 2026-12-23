package com.clip.postest.util;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/**
 * Programmatic-UI helpers (no androidx, no resources). Every panel is built from these, so the look of
 * the whole app lives here and in {@link Theme}.
 */
public final class Ui {
    private Ui() {}

    /** THE main action of a screen: filled accent colour, large touch target. Use at most one per screen. */
    public static Button primary(Context c, String label, View.OnClickListener l) {
        Button b = base(c, label, l);
        b.setTextSize(15f);
        b.setMinHeight(Theme.dp(c, 52));
        b.setMinimumHeight(Theme.dp(c, 52));
        b.setTextColor(Theme.ON_ACCENT);
        b.setBackground(Theme.pill(c, Theme.ACCENT, 14));
        return b;
    }

    /** Any other action: grey, same size, so the primary one is the only thing that stands out. */
    public static Button button(Context c, String label, View.OnClickListener l) {
        Button b = base(c, label, l);
        b.setTextSize(15f);
        b.setMinHeight(Theme.dp(c, 52));
        b.setMinimumHeight(Theme.dp(c, 52));
        b.setTextColor(Theme.TEXT);
        b.setBackground(Theme.pill(c, Theme.SURFACE_HI, 14));
        return b;
    }

    /** Secondary / dense actions (mode pickers, link bar): tonal, still 44 dp high. */
    public static Button small(Context c, String label, View.OnClickListener l) {
        Button b = base(c, label, l);
        b.setTextSize(13f);
        b.setMinHeight(Theme.dp(c, 44));
        b.setMinimumHeight(Theme.dp(c, 44));
        b.setTextColor(Theme.TEXT);
        b.setBackground(Theme.pill(c, Theme.SURFACE_HI, 12));
        return b;
    }

    private static Button base(Context c, String label, View.OnClickListener l) {
        Button b = new Button(c);
        b.setText(label);
        b.setAllCaps(false);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setMinWidth(0);
        b.setMinimumWidth(0);
        b.setPadding(Theme.dp(c, 10), 0, Theme.dp(c, 10), 0);
        b.setStateListAnimator(null);
        b.setOnClickListener(l);
        return b;
    }

    /** Adds views to a row with equal weights and a small gap between them. */
    public static LinearLayout weighted(Context c, View... views) {
        LinearLayout r = row(c);
        int gap = Theme.dp(c, 4);
        for (int i = 0; i < views.length; i++) {
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
            p.setMargins(i == 0 ? 0 : gap, 0, i == views.length - 1 ? 0 : gap, 0);
            r.addView(views[i], p);
        }
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        rp.bottomMargin = Theme.dp(c, 8);
        r.setLayoutParams(rp);
        return r;
    }

    public static CheckBox check(Context c, String label, boolean on) {
        CheckBox cb = new CheckBox(c);
        cb.setText(label);
        cb.setTextColor(Theme.TEXT);
        cb.setTextSize(13f);
        cb.setButtonTintList(ColorStateList.valueOf(Theme.ACCENT));
        cb.setChecked(on);
        return cb;
    }

    /** The log pane: dark, monospace, selectable. */
    public static TextView status(Context c) {
        TextView t = new TextView(c);
        t.setTextIsSelectable(true);
        t.setTextColor(0xFFB9C6D1);
        t.setBackground(Theme.box(c, Theme.LOG_BG, 14, 0));
        t.setTypeface(Typeface.MONOSPACE);
        t.setTextSize(11f);
        int p = Theme.dp(c, 12);
        t.setPadding(p, p, p, p);
        t.setText("");
        return t;
    }

    /** Highlighted result block (e.g. printer paper/temperature, masked card): a card. */
    public static TextView summary(Context c) {
        TextView t = new TextView(c);
        t.setTypeface(Typeface.MONOSPACE);
        t.setTextSize(14f);
        t.setTextColor(Theme.TEXT);
        t.setBackground(Theme.box(c, Theme.SURFACE, 14, Theme.SURFACE_HI));
        int p = Theme.dp(c, 14);
        t.setPadding(p, Theme.dp(c, 12), p, Theme.dp(c, 12));
        return t;
    }

    /** Wrap a status TextView so long logs scroll. */
    public static ScrollView scroll(Context c, View child) {
        ScrollView s = new ScrollView(c);
        s.setVerticalScrollBarEnabled(false);
        s.setFillViewport(true);
        s.addView(child, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT));
        return s;
    }

    /** Vertical stack with page padding; children added without LayoutParams get a gap below them. */
    public static LinearLayout col(Context c) {
        final int gap = Theme.dp(c, 8);
        LinearLayout l = new LinearLayout(c) {
            @Override public void addView(View child) {
                LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                p.bottomMargin = gap;
                super.addView(child, p);
            }
        };
        l.setOrientation(LinearLayout.VERTICAL);
        int pad = Theme.dp(c, 12);
        l.setPadding(pad, pad, pad, pad);
        return l;
    }

    public static LinearLayout row(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }

    /** Section caption above a panel. */
    public static TextView label(Context c, String s) {
        TextView t = new TextView(c);
        t.setText(s);
        t.setTextColor(Theme.MUTED);
        t.setTextSize(12f);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setPadding(Theme.dp(c, 2), Theme.dp(c, 2), Theme.dp(c, 2), 0);
        return t;
    }

    /** Large title text. */
    public static TextView title(Context c, String s, float sp) {
        TextView t = new TextView(c);
        t.setText(s);
        t.setTextColor(Theme.TEXT);
        t.setTextSize(sp);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        return t;
    }

    /** Card container: rounded surface with inner padding. */
    public static LinearLayout card(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setBackground(Theme.box(c, Theme.SURFACE, 16, Theme.SURFACE_HI));
        int p = Theme.dp(c, 14);
        l.setPadding(p, p, p, p);
        return l;
    }

    /** Small coloured status pill ("PASS", "READY", ...). */
    public static TextView chip(Context c, String text, int color) {
        TextView t = new TextView(c);
        setChip(t, text, color);
        return t;
    }

    public static void setChip(TextView t, String text, int color) {
        Context c = t.getContext();
        t.setText(text);
        t.setTextSize(11f);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setTextColor(Theme.ON_ACCENT);
        t.setBackground(Theme.box(c, color, 10, 0));
        t.setPadding(Theme.dp(c, 8), Theme.dp(c, 3), Theme.dp(c, 8), Theme.dp(c, 3));
        t.setGravity(Gravity.CENTER);
    }

    /** Standard panel tail: the log pane fills the remaining height. */
    public static void addLog(LinearLayout root, Context c, LogView lv) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f);
        root.addView(scroll(c, lv.view()), p);
    }
}
