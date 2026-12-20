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

    public TextView view() { return view; }

    public void log(String s) {
        Log.i(tag, s);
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
