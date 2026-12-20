package com.clip.postest.util;

import android.os.Handler;
import android.os.Looper;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Background helpers. {@link #run} is a shared single worker (display / camera); each peripheral
 * controller gets its own {@link Worker} so a long poll (NFC / swipe / print) never blocks other tabs.
 * POSIL requests block, so they must never run on the main thread.
 */
public final class Bg {
    private static final ExecutorService EXEC = Executors.newSingleThreadExecutor();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    private Bg() {}

    public static void run(Runnable r) { EXEC.execute(r); }

    public static void post(Runnable r) { MAIN.post(r); }

    /** Single-thread worker with a busy flag; {@link #tryRun} refuses while a job is running. */
    public static final class Worker {
        private final ExecutorService exec;
        private final AtomicBoolean busy = new AtomicBoolean();

        public Worker(final String name) {
            exec = Executors.newSingleThreadExecutor(r -> {
                Thread t = new Thread(r, name);
                t.setDaemon(true);
                return t;
            });
        }

        public boolean busy() { return busy.get(); }

        /** Runs the job unless one is already running; returns false if refused. */
        public boolean tryRun(Runnable job) {
            if (!busy.compareAndSet(false, true)) return false;
            exec.execute(() -> {
                try { job.run(); } finally { busy.set(false); }
            });
            return true;
        }

        /** Graceful: a running job finishes (controllers set their stop flag first, so it closes the reader). */
        public void shutdown() { exec.shutdown(); }
    }
}
