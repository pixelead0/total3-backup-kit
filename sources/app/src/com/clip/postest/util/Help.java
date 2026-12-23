package com.clip.postest.util;

import android.content.Context;
import android.content.SharedPreferences;

/**
 * Help texts for the person at the device, shown on the front (customer-facing) screen: what to do now,
 * and how it went. Switchable (saved), and held back while the front-display tool itself is open so it never
 * overwrites a colour test. The screen writer registers itself as the sink.
 */
public final class Help {
    private Help() {}

    public interface Sink { void show(String title, String body, int color); }

    private static Sink sink;
    private static volatile boolean enabled = true;
    private static volatile boolean suppressed;
    private static volatile boolean hold;      // a test is drawing on the screen itself
    private static SharedPreferences prefs;

    public static void init(Context c) {
        prefs = c.getSharedPreferences("postest", Context.MODE_PRIVATE);
        enabled = prefs.getBoolean("front_help", true);
    }

    public static void setSink(Sink s) { sink = s; }
    public static boolean enabled() { return enabled; }

    public static void setEnabled(boolean on) {
        enabled = on;
        if (prefs != null) prefs.edit().putBoolean("front_help", on).apply();
    }

    public static void setSuppressed(boolean s) { suppressed = s; }
    public static void setHold(boolean h) { hold = h; }

    public static void say(String titleEs, String titleEn, String bodyEs, String bodyEn, int color) {
        Sink s = sink;
        if (s == null || !enabled || suppressed || hold) return;
        s.show(I18n.t(titleEs, titleEn), I18n.t(bodyEs, bodyEn), color);
    }
}
