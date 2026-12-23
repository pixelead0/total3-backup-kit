package com.clip.postest.util;

import android.content.Context;
import android.util.Log;
import android.widget.TextView;

/**
 * Status/log pane: newest line first, bounded length, thread-safe (posts to the main thread).
 * Everything passed to {@link #log} also goes to logcat under the given tag, so callers must
 * only pass log-safe text (never magstripe track data).
 */
public final class LogView {
    private static final int MAX_CHARS = 24000;
    private final String tag;
    private final TextView view;

    public LogView(Context c, String tag) {
        this.tag = tag;
        this.view = Ui.status(c);
    }

    private static final java.util.ArrayDeque<String> RECENT = new java.util.ArrayDeque<>();

    /** Last lines logged by any panel (same log-safe text as the logs), for the guided test's live result. */
    public static synchronized String recent(int n) {
        StringBuilder sb = new StringBuilder();
        java.util.Iterator<String> it = RECENT.descendingIterator();
        for (int i = 0; i < n && it.hasNext(); i++) sb.append(sb.length() == 0 ? "" : "\n").append(it.next());
        return sb.toString();
    }

    public static synchronized void clearRecent() { RECENT.clear(); }

    private static synchronized void remember(String s) {
        RECENT.addLast(s.length() > 400 ? s.substring(0, 400) + "..." : s);
        while (RECENT.size() > 300) RECENT.removeFirst();
    }

    public TextView view() { return view; }

    public void log(String s) {
        Log.i(tag, s);
        remember(s);
        final String line = s;
        Bg.post(() -> {
            CharSequence old = view.getText();
            String next = line + "\n" + old;
            if (next.length() > MAX_CHARS) next = next.substring(0, MAX_CHARS);
            view.setText(next);
        });
    }

    public void clear() { Bg.post(() -> view.setText("")); }
}
