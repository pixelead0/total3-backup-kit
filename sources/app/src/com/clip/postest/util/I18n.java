package com.clip.postest.util;

import android.content.Context;
import android.content.SharedPreferences;

/** Two-language texts for the home screen and the guided test (Spanish default). Logs stay in English. */
public final class I18n {
    private I18n() {}

    private static boolean es = true;

    public static void init(Context c) {
        es = c.getSharedPreferences("postest", Context.MODE_PRIVATE).getBoolean("es", true);
    }

    public static boolean spanish() { return es; }

    public static void toggle(Context c) {
        es = !es;
        SharedPreferences.Editor e = c.getSharedPreferences("postest", Context.MODE_PRIVATE).edit();
        e.putBoolean("es", es);
        e.apply();
    }

    /** t("español", "english"). */
    public static String t(String spanish, String english) { return es ? spanish : english; }
}
