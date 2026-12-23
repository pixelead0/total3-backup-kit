package com.clip.postest.util;

import android.content.Context;
import android.os.Build;

import com.clip.postest.ui.Step;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/**
 * The text the operator hands to the engineer: device and app version, the verdict and plain outcome of every
 * step (in English, the engineers' language) and, for steps that failed, the technical log of that run.
 * Logs are the log-safe text of the app (lengths and codes, never card data).
 */
public final class Report {
    private Report() {}

    public static String build(Context c, List<Step> steps) {
        StringBuilder sb = new StringBuilder();
        String when = new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(new Date());
        String ver = "?";
        try { ver = c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionName; } catch (Throwable ignore) {}
        sb.append("POS Test (AOSP v2) report\n");
        sb.append("time:        ").append(when).append('\n');
        sb.append("app:         ").append(ver).append('\n');
        sb.append("android:     ").append(Build.VERSION.RELEASE).append(" (").append(Build.DISPLAY).append(")\n");
        sb.append("fingerprint: ").append(Build.FINGERPRINT).append("\n\n");
        int bad = 0;
        for (Step s : steps) {
            Results.State st = Results.get(s.key);
            sb.append(s.key).append(": ").append(st.name());
            String m = Results.messageEn(s.key);
            if (m != null) sb.append("  -  ").append(m);
            sb.append('\n');
            if (st == Results.State.FAIL || Results.kind(s.key) == Results.Kind.FAIL) bad++;
        }
        for (Step s : steps) {
            boolean failed = Results.get(s.key) == Results.State.FAIL || Results.kind(s.key) == Results.Kind.FAIL;
            String log = Results.log(s.key);
            if (failed && log != null) sb.append("\n--- log of the last run: ").append(s.key).append(" ---\n").append(log).append('\n');
        }
        if (bad == 0) sb.append("\n(no failed step: no logs attached)\n");
        return sb.toString();
    }

    /** Saves the report under the app's files; returns the path, or null on failure. */
    public static String save(Context c, String text) {
        try {
            File dir = new File(c.getExternalFilesDir(null), "reports");
            if (!dir.isDirectory() && !dir.mkdirs()) return null;
            File f = new File(dir, "report_" + new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(new Date()) + ".txt");
            try (FileOutputStream o = new FileOutputStream(f)) { o.write(text.getBytes(StandardCharsets.UTF_8)); }
            return f.getAbsolutePath();
        } catch (Throwable t) {
            return null;
        }
    }
}
