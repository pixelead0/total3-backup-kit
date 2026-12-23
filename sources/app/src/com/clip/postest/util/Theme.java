package com.clip.postest.util;

import android.content.Context;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.content.res.ColorStateList;
import android.graphics.drawable.Drawable;

/** Colours, sizes and drawables of the app, in code (no resources, no androidx). Dark theme. */
public final class Theme {
    private Theme() {}

    public static final int BG = 0xFF0E1318;          // window
    public static final int SURFACE = 0xFF171E26;     // cards
    public static final int SURFACE_HI = 0xFF212B36;  // tonal buttons, chips
    public static final int LOG_BG = 0xFF0A0E12;
    public static final int TEXT = 0xFFE8EEF3;
    public static final int MUTED = 0xFF8D9AA7;
    public static final int ACCENT = 0xFF4F9DFF;
    public static final int ON_ACCENT = 0xFF04101D;
    public static final int OK = 0xFF3DDC84;
    public static final int WARN = 0xFFFFB020;
    public static final int ERR = 0xFFFF5C5C;
    public static final int IDLE = 0xFF5B6773;

    public static int dp(Context c, float v) {
        return Math.round(v * c.getResources().getDisplayMetrics().density);
    }

    /** Rounded rectangle with a touch ripple. */
    public static Drawable pill(Context c, int fill, float radiusDp) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(fill);
        g.setCornerRadius(dp(c, radiusDp));
        return new RippleDrawable(ColorStateList.valueOf(0x33FFFFFF), g, null);
    }

    /** Plain rounded rectangle, optional stroke. */
    public static GradientDrawable box(Context c, int fill, float radiusDp, int stroke) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(fill);
        g.setCornerRadius(dp(c, radiusDp));
        if (stroke != 0) g.setStroke(dp(c, 1), stroke);
        return g;
    }
}
