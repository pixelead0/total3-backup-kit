package com.clip.postest.util;

import android.content.Context;
import android.content.SharedPreferences;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * What the app knows about each hardware check: the person's verdict (PASS / FAIL / SKIP, kept across restarts),
 * the plain-language outcome of the last run (OK / FAIL, reported by the controllers) and the technical log of
 * that run (for the engineer's report). Logs hold the same log-safe text as logcat: never card data.
 */
public final class Results {
    private Results() {}

    public enum State { UNTESTED, PASS, FAIL, SKIP }
    public enum Kind { NONE, RUNNING, OK, FAIL }

    public interface Listener { void onResultsChanged(); }

    private static final Map<String, State> STATES = new LinkedHashMap<>();
    private static final Map<String, Kind> KINDS = new LinkedHashMap<>();
    private static final Map<String, String[]> MESSAGES = new LinkedHashMap<>();   // {es, en}
    private static final Map<String, String> LOGS = new LinkedHashMap<>();
    private static final List<Listener> LISTENERS = new ArrayList<>();
    private static SharedPreferences prefs;

    /** Loads the verdicts saved by a previous run. */
    public static synchronized void init(Context c) {
        prefs = c.getSharedPreferences("postest_results", Context.MODE_PRIVATE);
        for (Map.Entry<String, ?> e : prefs.getAll().entrySet()) {
            try { STATES.put(e.getKey(), State.valueOf(String.valueOf(e.getValue()))); } catch (Throwable ignore) {}
        }
    }

    private static void persist() {
        if (prefs == null) return;
        SharedPreferences.Editor ed = prefs.edit();
        ed.clear();
        for (Map.Entry<String, State> e : STATES.entrySet()) ed.putString(e.getKey(), e.getValue().name());
        ed.apply();
    }

    // ---- verdicts

    public static synchronized State get(String key) {
        State s = STATES.get(key);
        return s == null ? State.UNTESTED : s;
    }

    public static void set(String key, State s) {
        synchronized (Results.class) { STATES.put(key, s); persist(); }
        fire();
    }

    /** Forgets verdicts, outcomes and logs (a new run). */
    public static void clear() {
        synchronized (Results.class) { STATES.clear(); KINDS.clear(); MESSAGES.clear(); LOGS.clear(); persist(); }
        fire();
    }

    public static synchronized int count(State s, String... keys) {
        int n = 0;
        for (String k : keys) if (get(k) == s) n++;
        return n;
    }

    // ---- outcome of the last run (reported by the controllers)

    public static void outcome(String key, Kind kind, String es, String en) {
        synchronized (Results.class) { KINDS.put(key, kind); MESSAGES.put(key, new String[]{es, en}); }
        if (!"display".equals(key) && (kind == Kind.OK || kind == Kind.FAIL))
            Help.say(kind == Kind.OK ? "Listo" : "Error", kind == Kind.OK ? "Done" : "Error", es, en,
                    kind == Kind.OK ? Theme.OK : Theme.ERR);
        fire();
    }

    public static synchronized Kind kind(String key) {
        Kind k = KINDS.get(key);
        return k == null ? Kind.NONE : k;
    }

    public static synchronized String message(String key) {
        String[] m = MESSAGES.get(key);
        return m == null ? null : I18n.t(m[0], m[1]);
    }

    public static synchronized String messageEn(String key) {
        String[] m = MESSAGES.get(key);
        return m == null ? null : m[1];
    }

    public static synchronized void clearOutcome(String key) { KINDS.remove(key); MESSAGES.remove(key); }

    // ---- technical log of the last run

    public static synchronized void saveLog(String key, String log) { if (log != null && !log.isEmpty()) LOGS.put(key, log); }
    public static synchronized String log(String key) { return LOGS.get(key); }

    // ---- listeners

    public static synchronized void add(Listener l) { if (!LISTENERS.contains(l)) LISTENERS.add(l); }
    public static synchronized void remove(Listener l) { LISTENERS.remove(l); }

    private static void fire() {
        final List<Listener> copy;
        synchronized (Results.class) { copy = new ArrayList<>(LISTENERS); }
        Bg.post(() -> { for (Listener l : copy) l.onResultsChanged(); });
    }

    public static String label(State s) {
        switch (s) {
            case PASS: return I18n.t("APROBADO", "PASS");
            case FAIL: return I18n.t("FALLÓ", "FAIL");
            case SKIP: return I18n.t("OMITIDO", "SKIPPED");
            default: return I18n.t("SIN PROBAR", "NOT TESTED");
        }
    }

    public static int color(State s) {
        switch (s) {
            case PASS: return Theme.OK;
            case FAIL: return Theme.ERR;
            case SKIP: return Theme.WARN;
            default: return Theme.IDLE;
        }
    }
}
