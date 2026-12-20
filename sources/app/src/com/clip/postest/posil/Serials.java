package com.clip.postest.posil;

import java.util.concurrent.atomic.AtomicInteger;

/**
 * Request serials (pure Java, host-tested). Live: posild rejects a reused serial ("invalid command block
 * for token N") and never replies, so every request gets a fresh value from one process-wide monotonic
 * 30-bit counter (random start, never reset on reconnect, never reused for retries).
 */
public final class Serials {
    private final AtomicInteger next;

    public Serials(int seed) { next = new AtomicInteger(seed & 0x3fffffff); }

    public int next() { return next.getAndIncrement() & 0x3fffffff; }
}
