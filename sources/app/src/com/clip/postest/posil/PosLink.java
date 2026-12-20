package com.clip.postest.posil;

import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.Looper;
import android.util.Log;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.Random;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import static com.clip.postest.posil.PosilConst.*;

/**
 * Long-lived POSIL connection through the system relay {@code posrelay}.
 *
 * The app cannot talk to posild directly (posild only serves root/system/radio peers). A system-uid
 * relay exposes the init-created socket {@code /dev/socket/posrelay} and proxies POSIL frames to
 * posild verbatim, so this class speaks exactly the posild protocol (POSIL_PROTOCOL_v2.md).
 *
 * Lifecycle (one supervisor thread, one reader thread per connection):
 *   1. connect LocalSocketAddress(SOCKET_NAME, RESERVED); retry with backoff 1..10 s;
 *   2. expect UNSOL 4096 POSIL_CONNECTED (version), then UNSOL 4097 SP_STATE_CHANGED;
 *      wait for state 3 READY (UI shows WAIT_READY, then NOT_READY after READY_TIMEOUT_MS, but keeps waiting);
 *   3. on every transition into READY send SCREEN_STATE [1,1] (OEM POSIL.onSpAvailable), again at the start of
 *      each reader/print session (beginSession) and every 20 s while a session is open (live-verified need);
 *   4. requests are matched to replies by serial; events are routed to EventListeners;
 *   5. on EOF/error: fail pending requests, reconnect.
 * SP_POWER(0) is never sent: there is no API for it and request() refuses it.
 *
 * Assumptions the relay must honour (see the workstream report):
 *   - frames are [BE32 len][Parcel] in both directions, passed through byte-for-byte (serials untouched,
 *     or remapped and restored transparently);
 *   - on each new app connection the app receives 4096 and the current 4097 state (either because the relay
 *     opens a fresh posild connection per client, or because it replays the cached values);
 *   - unsolicited events (4129, 4146, 65532, 4097 ...) are forwarded to the connected app;
 *   - the relay may toggle nfc_mode around PICCARD_OPEN/CLOSE and drop SP_POWER(0) - the app does neither.
 */
public final class PosLink {
    private static final String TAG = "PosLink";

    /** The ONE transport constant: init socket /dev/socket/posrelay, RESERVED namespace. */
    public static final String SOCKET_NAME = "posrelay";

    public static final long HELLO_TIMEOUT_MS = 5000;     // UNSOL 4096 expected right after connect
    public static final long READY_TIMEOUT_MS = 45000;    // then UI says NOT_READY (keeps waiting)
    public static final long READY_GATE_MS = 3000;       // a request waits this long for READY
    public static final long RESET_ASSUME_READY_MS = 30000; // OEM: after SP reset (65532/0) assume READY in 30 s
    /**
     * Live-verified: without SCREEN_STATE[1,1] posild runs gotoSleepCallback ~30 s after the last activity
     * and the MSR misses swipes. We send it on every READY transition, at the start of every reader/print
     * session, and every SCREEN_KEEPALIVE_MS while a session is open.
     */
    public static final long SCREEN_KEEPALIVE_MS = 20000;
    private static final long BACKOFF_MIN_MS = 1000, BACKOFF_MAX_MS = 10000;

    public enum Phase { STOPPED, CONNECTING, WAIT_HELLO, WAIT_READY, NOT_READY, READY, RETRY }

    public static final class Status {
        public final Phase phase;
        public final int spState, posilVersion, connId;
        public final boolean assumeReady;
        public final String detail;

        Status(Phase phase, int spState, int posilVersion, int connId, boolean assumeReady, String detail) {
            this.phase = phase; this.spState = spState; this.posilVersion = posilVersion; this.connId = connId;
            this.assumeReady = assumeReady; this.detail = detail;
        }

        public boolean usable() { return phase == Phase.READY || (assumeReady && (phase == Phase.WAIT_READY || phase == Phase.NOT_READY)); }

        public String text() {
            StringBuilder s = new StringBuilder(SOCKET_NAME).append(": ").append(phase);
            if (connId > 0) s.append(" #").append(connId);
            if (posilVersion >= 0) s.append("  posil v").append(posilVersion);
            if (phase != Phase.STOPPED && phase != Phase.CONNECTING && phase != Phase.RETRY)
                s.append("  SP ").append(spStateName(spState));
            if (assumeReady) s.append("  [FORCED READY]");
            if (detail != null && !detail.isEmpty()) s.append("\n").append(detail);
            return s.toString();
        }
    }

    public interface StatusListener { void onStatus(Status s); }

    /** Called on the reader thread: must not block and must not call request(). */
    public interface EventListener { void onEvent(int id, int spId, PosilCodec.Rsp rsp); }

    public static final class PosilException extends Exception {
        public PosilException(String m) { super(m); }
    }

    private static final PosLink INSTANCE = new PosLink();
    public static PosLink get() { return INSTANCE; }
    private PosLink() {}

    // ------------------------------------------------------------------ state (guarded by lock)
    private final Object lock = new Object();
    private boolean running;
    private Thread supervisor;
    private Conn cur;
    private int connCounter;
    private boolean gotHello;
    private int posilVersion = -1;
    private int spState = -1;
    private int readyEdges;
    private long resetAt;
    private boolean assumeReady;
    private boolean kick;
    private Phase phase = Phase.STOPPED;
    private String detail = "";

    private volatile long lastScreenStateAt;                 // last SCREEN_STATE attempt (any path)
    private final java.util.Set<String> sessions = ConcurrentHashMap.newKeySet();

    private final Serials serials = new Serials(new Random().nextInt());   // unique per request (live requirement)
    private final CopyOnWriteArrayList<StatusListener> statusListeners = new CopyOnWriteArrayList<>();
    private final CopyOnWriteArrayList<EventListener> eventListeners = new CopyOnWriteArrayList<>();

    private static final class Pending {
        final int cmd, kind;
        final CountDownLatch done = new CountDownLatch(1);
        volatile PosilCodec.Rsp rsp;
        volatile String failure;
        Pending(int cmd) { this.cmd = cmd; this.kind = PosilCodec.replyKind(cmd); }
    }

    private static final class Conn {
        final int id;
        final LocalSocket sock;
        final InputStream in;
        final OutputStream out;
        final ConcurrentHashMap<Integer, Pending> pending = new ConcurrentHashMap<>();
        volatile boolean closed;
        volatile String closeReason;
        volatile boolean helloOnThis;
        Conn(int id, LocalSocket s) throws IOException {
            this.id = id; this.sock = s; this.in = s.getInputStream(); this.out = s.getOutputStream();
        }
    }

    // ================================================================== public control

    public void start() {
        synchronized (lock) {
            if (running) return;
            running = true;
            supervisor = new Thread(this::superviseLoop, "posrelay-supervisor");
            supervisor.setDaemon(true);
            supervisor.start();
        }
    }

    public void stop() {
        Conn c;
        synchronized (lock) {
            running = false;
            c = cur;
            lock.notifyAll();
            if (supervisor != null) supervisor.interrupt();
            supervisor = null;
        }
        if (c != null) closeConn(c, "stopped by app");
        setPhase(Phase.STOPPED, "stopped");
    }

    /** Drops the current connection; the supervisor reconnects immediately. */
    public void reconnect() {
        Conn c;
        synchronized (lock) { c = cur; kick = true; lock.notifyAll(); }
        if (c != null) closeConn(c, "reconnect requested");
        start();
    }

    /** Escape hatch for a live test when the relay never forwards 4097 READY. */
    public void setAssumeReady(boolean v) {
        synchronized (lock) { assumeReady = v; lock.notifyAll(); }
        publish();
    }

    public boolean isAssumeReady() { synchronized (lock) { return assumeReady; } }

    public Status status() {
        synchronized (lock) {
            return new Status(phase, spState, posilVersion, cur != null ? cur.id : 0, assumeReady, detail);
        }
    }

    /**
     * Starts a reader / print session: sends SCREEN_STATE[1,1] now (keeps posild from putting the SP to
     * sleep) and keeps re-sending it every SCREEN_KEEPALIVE_MS until {@link #endSession}. Returns the
     * SCREEN_STATE result text. Worker thread only.
     */
    public String beginSession(String who) {
        sessions.add(who);
        synchronized (lock) { lock.notifyAll(); }
        try {
            PosilCodec.Rsp r = screenStateOn();
            return r.error == 0 ? "ok" : "error " + r.error + " " + errorName(r.error);
        } catch (PosilException e) {
            return "failed: " + e.getMessage();
        }
    }

    public void endSession(String who) { sessions.remove(who); }

    public void addStatusListener(StatusListener l) { statusListeners.addIfAbsent(l); l.onStatus(status()); }
    public void removeStatusListener(StatusListener l) { statusListeners.remove(l); }
    public void addEventListener(EventListener l) { eventListeners.addIfAbsent(l); }
    public void removeEventListener(EventListener l) { eventListeners.remove(l); }

    // ================================================================== requests

    /**
     * Sends one request and blocks for its reply (never call on the main thread). Waits up to
     * READY_GATE_MS for the SP to be READY (GET_SP_STATUS / SP_POWER on are allowed in any state).
     */
    public PosilCodec.Rsp request(int cmd, PosilCodec.Out args, long timeoutMs) throws PosilException {
        if (Looper.myLooper() == Looper.getMainLooper())
            throw new IllegalStateException("PosLink.request() on the main thread");
        checkAllowed(cmd, args);
        Conn c = awaitUsable(cmd);
        return send(c, cmd, args, timeoutMs);
    }

    private static void checkAllowed(int cmd, PosilCodec.Out args) {
        String why = RequestPolicy.refusal(cmd, args);
        if (why != null) throw new IllegalArgumentException(why);
    }

    private Conn awaitUsable(int cmd) throws PosilException {
        boolean anyState = cmd == REQ_GET_SP_STATUS || cmd == REQ_SP_POWER;
        long end = System.currentTimeMillis() + READY_GATE_MS;
        synchronized (lock) {
            while (true) {
                Conn c = cur;
                boolean connected = c != null && !c.closed;
                if (connected && (anyState || spState == SP_READY || assumeReady)) return c;
                long left = end - System.currentTimeMillis();
                if (left <= 0) {
                    if (!connected) throw new PosilException("not connected to /dev/socket/" + SOCKET_NAME
                            + " (" + phase + (detail.isEmpty() ? "" : ": " + detail) + ")");
                    throw new PosilException("SP not READY (state " + spStateName(spState) + "): "
                            + reqName(cmd) + " not sent. Wait for READY or use 'Force READY'.");
                }
                try { lock.wait(left); } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new PosilException("interrupted");
                }
            }
        }
    }

    private PosilCodec.Rsp send(Conn c, int cmd, PosilCodec.Out args, long timeoutMs) throws PosilException {
        int sn = serials.next();
        byte[] frame = PosilCodec.encodeFrame(cmd, sn, args);
        if (cmd == REQ_SCREEN_STATE) lastScreenStateAt = System.currentTimeMillis();
        Pending p = new Pending(cmd);
        c.pending.put(sn, p);
        try {
            try {
                synchronized (c.out) {          // one write per frame: header + payload together
                    c.out.write(frame);
                    c.out.flush();
                }
            } catch (IOException e) {
                closeConn(c, "write failed: " + e.getMessage());
                throw new PosilException("write failed: " + e.getMessage());
            }
            try {
                if (!p.done.await(timeoutMs, TimeUnit.MILLISECONDS))
                    throw new PosilException("timeout (" + timeoutMs + " ms) waiting for " + reqName(cmd) + " sn=" + sn);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new PosilException("interrupted waiting for " + reqName(cmd));
            }
        } finally {
            c.pending.remove(sn);
        }
        if (p.rsp == null) throw new PosilException("connection lost waiting for " + reqName(cmd) + ": " + p.failure);
        Log.d(TAG, reqName(cmd) + " sn=" + sn + " (" + (frame.length - 4) + "B) -> " + p.rsp.summary());
        return p.rsp;
    }

    // ---- typed helpers (timeouts generous: the daemon waits for SP ACKs)

    public PosilCodec.Rsp getSpStatus() throws PosilException { return request(REQ_GET_SP_STATUS, null, 3000); }
    /** SP_POWER [1,1]: only the "on" direction exists in this app. */
    public PosilCodec.Rsp spPowerOn() throws PosilException { return request(REQ_SP_POWER, PosilCodec.ints(1), 3000); }
    /** SCREEN_STATE [1,1]. There is no "screen off" helper: 0 arms posild's go-to-sleep timer. */
    public PosilCodec.Rsp screenStateOn() throws PosilException { return request(REQ_SCREEN_STATE, PosilCodec.ints(1), 3000); }
    public PosilCodec.Rsp sysGetVersion() throws PosilException { return request(REQ_SYS_GET_VERSION, null, 5000); }

    public PosilCodec.Rsp printerCheck() throws PosilException { return request(REQ_PRINTER_CHECK, PosilCodec.byteArray(null), 5000); }
    public PosilCodec.Rsp printerSetParam(byte[] tlv) throws PosilException { return request(REQ_PRINTER_SET_PARAM, PosilCodec.byteArray(tlv), 5000); }
    public PosilCodec.Rsp printerPrint(int total, int idx, byte[] chunk) throws PosilException {
        PrinterProto.validateChunk(chunk);
        return request(REQ_PRINTER_PRINT, PosilCodec.print(total, idx, chunk), 10000);
    }
    public PosilCodec.Rsp printerFeed(int dots) throws PosilException { return request(REQ_PRINTER_CTRL_FEED, PosilCodec.byteArray(PrinterProto.feedTlv(dots)), 10000); }

    public PosilCodec.Rsp piccOpen() throws PosilException { return request(REQ_PICC_OPEN, null, 5000); }
    public PosilCodec.Rsp piccDetect(int mode) throws PosilException { return request(REQ_PICC_DETECT, PosilCodec.ints(mode), 5000); }
    public PosilCodec.Rsp piccApdu(byte[] capdu) throws PosilException { return request(REQ_PICC_APDU, PosilCodec.byteArray(capdu), 10000); }
    public PosilCodec.Rsp piccRemove(int mode, int channel) throws PosilException { return request(REQ_PICC_REMOVE, PosilCodec.ints(mode, channel), 5000); }
    public PosilCodec.Rsp piccClose() throws PosilException { return request(REQ_PICC_CLOSE, null, 5000); }

    public PosilCodec.Rsp iccSelectSlot(byte[] slotAndTlvs) throws PosilException { return request(REQ_ICC_SELECT_SLOT, PosilCodec.byteArray(slotAndTlvs), 5000); }
    public PosilCodec.Rsp iccDetect() throws PosilException { return request(REQ_ICC_DETECT, null, 5000); }
    public PosilCodec.Rsp iccOpen() throws PosilException { return request(REQ_ICC_OPEN, null, 10000); }
    public PosilCodec.Rsp iccApdu(byte[] capdu) throws PosilException { return request(REQ_ICC_APDU, PosilCodec.byteArray(capdu), 15000); }
    public PosilCodec.Rsp iccClose() throws PosilException { return request(REQ_ICC_CLOSE, null, 5000); }

    public PosilCodec.Rsp msrOpen() throws PosilException { return request(REQ_MAGCARD_OPEN, null, 5000); }
    public PosilCodec.Rsp msrGetData() throws PosilException { return request(REQ_MAGCARD_GET_DATA, null, 5000); }
    public PosilCodec.Rsp msrClose() throws PosilException { return request(REQ_MAGCARD_CLOSE, null, 5000); }

    // ================================================================== supervisor

    private void superviseLoop() {
        long backoff = BACKOFF_MIN_MS;
        while (isRunning()) {
            setPhase(Phase.CONNECTING, "connecting to /dev/socket/" + SOCKET_NAME);
            Conn c;
            try {
                c = open();
            } catch (IOException e) {
                setPhase(Phase.RETRY, "connect failed: " + e.getMessage()
                        + " (relay not running, or SELinux/DAC denies the socket); retry in " + backoff / 1000 + " s");
                pause(backoff);
                backoff = Math.min(backoff * 2, BACKOFF_MAX_MS);
                continue;
            }
            boolean reachedReady = runSession(c);
            if (!isRunning()) break;
            if (reachedReady) backoff = BACKOFF_MIN_MS;
            String why = c.closeReason == null ? "closed" : c.closeReason;
            String hint = c.helloOnThis ? "" : " - closed before POSIL_CONNECTED: relay rejected this client, or it cannot reach posild";
            setPhase(Phase.RETRY, "connection lost: " + why + hint + "; reconnecting in " + backoff / 1000 + " s");
            pause(backoff);
            if (!reachedReady) backoff = Math.min(backoff * 2, BACKOFF_MAX_MS);
        }
    }

    /** True only for the current supervisor thread while running (an old supervisor exits after stop()+start()). */
    private boolean isRunning() { synchronized (lock) { return mine(); } }

    /** Call with {@code lock} held. */
    private boolean mine() { return running && supervisor == Thread.currentThread(); }

    private void pause(long ms) {
        long end = System.currentTimeMillis() + ms;
        synchronized (lock) {
            while (mine() && !kick) {
                long left = end - System.currentTimeMillis();
                if (left <= 0) break;
                try { lock.wait(left); } catch (InterruptedException e) { return; }
            }
            kick = false;
        }
    }

    private Conn open() throws IOException {
        LocalSocket s = new LocalSocket();
        try {
            s.connect(new LocalSocketAddress(SOCKET_NAME, LocalSocketAddress.Namespace.RESERVED));
        } catch (IOException e) {
            try { s.close(); } catch (IOException ignore) {}
            throw e;
        }
        Conn c;
        synchronized (lock) {
            if (!mine()) {                                   // superseded by stop()/start() meanwhile
                try { s.close(); } catch (IOException ignore) {}
                throw new IOException("supervisor superseded");
            }
            c = new Conn(++connCounter, s);
            cur = c;
            gotHello = false;
            posilVersion = -1;
            spState = -1;
            readyEdges = 0;                                  // runSession counts READY transitions per connection
            resetAt = 0;
            kick = false;
        }
        Thread rx = new Thread(() -> readLoop(c), "posrelay-rx-" + c.id);
        rx.setDaemon(true);
        rx.start();
        Log.i(TAG, "connected to /dev/socket/" + SOCKET_NAME + " (conn #" + c.id + ")");
        return c;
    }

    /** Runs one connection until it closes. Returns true if READY was reached at least once. */
    private boolean runSession(Conn c) {
        setPhase(Phase.WAIT_HELLO, "connected; waiting for POSIL_CONNECTED (4096)");
        long helloDeadline = System.currentTimeMillis() + HELLO_TIMEOUT_MS;
        synchronized (lock) {
            while (mine() && !c.closed && !gotHello && System.currentTimeMillis() < helloDeadline) {
                try { lock.wait(Math.max(1, helloDeadline - System.currentTimeMillis())); } catch (InterruptedException e) { return false; }
            }
        }
        if (c.closed || !isRunning()) return false;
        boolean hello;
        synchronized (lock) { hello = gotHello; }
        String helloNote = hello ? "" : "no POSIL_CONNECTED within " + HELLO_TIMEOUT_MS / 1000 + " s (relay does not replay 4096?); ";

        boolean reachedReady = false;
        int handledEdges = 0;
        long notReadySince = System.currentTimeMillis();
        while (isRunning() && !c.closed) {
            int st, edges;
            long rAt;
            boolean forced;
            synchronized (lock) { st = spState; edges = readyEdges; rAt = resetAt; forced = assumeReady; }
            long now = System.currentTimeMillis();

            if (rAt > 0 && now - rAt >= RESET_ASSUME_READY_MS) {      // OEM fallback after SP reset
                synchronized (lock) {
                    resetAt = 0;
                    if (spState != SP_READY) { spState = SP_READY; readyEdges++; }
                }
                Log.w(TAG, "SP reset: no state event within 30 s, assuming READY (OEM behaviour)");
                continue;
            }
            if (edges > handledEdges) {                                 // new transition into READY
                handledEdges = edges;
                reachedReady = true;
                notReadySince = 0;
                String ss = sendScreenStateOn(c);
                setPhase(Phase.READY, helloNote + "SCREEN_STATE[1,1] -> " + ss);
                helloNote = "";
                continue;
            }
            if (st == SP_READY && !sessions.isEmpty() && now - lastScreenStateAt >= SCREEN_KEEPALIVE_MS) {
                String ss = sendScreenStateOn(c);                       // keepalive while a session is open
                Log.i(TAG, "keepalive SCREEN_STATE[1,1] for " + sessions + " -> " + ss);
                continue;
            }
            if (st != SP_READY) {
                if (notReadySince == 0) notReadySince = now;
                long waited = now - notReadySince;
                if (waited >= READY_TIMEOUT_MS) {
                    setPhase(Phase.NOT_READY, helloNote + "SP not READY after " + waited / 1000 + " s (state "
                            + spStateName(st) + "). Requests are held back" + (forced ? " (FORCED: sending anyway)" : "; 'Force READY' overrides."));
                } else {
                    setPhase(Phase.WAIT_READY, helloNote + "waiting for SP READY (state 3), " + waited / 1000 + " s");
                }
            }
            synchronized (lock) {
                if (mine() && !c.closed && readyEdges == handledEdges && resetAt == rAt) {
                    try { lock.wait(1000); } catch (InterruptedException e) { break; }
                }
            }
        }
        return reachedReady;
    }

    private String sendScreenStateOn(Conn c) {
        try {
            PosilCodec.Rsp r = send(c, REQ_SCREEN_STATE, PosilCodec.ints(1), 3000);
            return r.error == 0 ? "ok" : "error " + r.error + " " + errorName(r.error);
        } catch (PosilException e) {
            return "failed: " + e.getMessage();
        }
    }

    // ================================================================== reader

    private void readLoop(Conn c) {
        String reason = "EOF from relay";
        try {
            while (!c.closed) {
                byte[] body = PosilCodec.readFrame(c.in);
                if (body == null) break;
                PosilCodec.Msg m;
                try {
                    m = PosilCodec.decode(body, sn -> {
                        Pending p = c.pending.get(sn);
                        return p == null ? PosilCodec.KIND_UNKNOWN : p.kind;
                    });
                } catch (IOException e) {
                    Log.w(TAG, "undecodable message (" + body.length + " B): " + e.getMessage());
                    continue;
                }
                if (m.type == PosilCodec.TYPE_SOLICITED) {
                    Pending p = c.pending.get(m.serial);
                    if (p != null) {
                        m.rsp.sensitive = isSensitiveReq(p.cmd);
                        p.rsp = m.rsp;
                        p.done.countDown();
                    } else {
                        Log.w(TAG, "reply for unknown/expired serial " + m.serial + ": " + m.rsp.summary());
                    }
                } else {
                    onUnsolicited(c, m);
                }
            }
        } catch (IOException e) {
            reason = c.closed ? c.closeReason : e.getMessage();
        } catch (RuntimeException e) {
            reason = "reader crashed: " + e;
            Log.e(TAG, reason, e);
        } finally {
            closeConn(c, reason);
        }
    }

    private void onUnsolicited(Conn c, PosilCodec.Msg m) {
        PosilCodec.Rsp r = m.rsp;
        synchronized (lock) {
            if (cur != c) return;                       // stale connection
            switch (m.id) {
                case UNSOL_POSIL_CONNECTED:
                    gotHello = true;
                    c.helloOnThis = true;
                    posilVersion = r.ints != null && r.ints.length > 0 ? r.ints[0] : -1;
                    break;
                case UNSOL_SP_STATE_CHANGED: {
                    int prev = spState;
                    spState = r.state;
                    resetAt = 0;
                    if (r.state == SP_READY && prev != SP_READY) readyEdges++;
                    break;
                }
                case UNSOL_SP_RESET_STATUS:
                    if (r.data != null && r.data.length > 0) {
                        if (r.data[0] == 0) {           // SP resetting
                            spState = SP_UNAVAILABLE;
                            resetAt = System.currentTimeMillis();
                        } else if (r.data[0] == 1) {    // SP back
                            resetAt = 0;
                            if (spState != SP_READY) { spState = SP_READY; readyEdges++; }
                        }
                    }
                    break;
                default:
                    break;
            }
            lock.notifyAll();
        }
        // summary() never contains data bytes (4129 track data is never logged)
        Log.i(TAG, "UNSOL " + m.id + " sp=" + m.spId + " " + r.summary());
        if (m.id == UNSOL_POSIL_CONNECTED || m.id == UNSOL_SP_STATE_CHANGED || m.id == UNSOL_SP_RESET_STATUS) publish();
        for (EventListener l : eventListeners) {
            try { l.onEvent(m.id, m.spId, r); } catch (RuntimeException e) { Log.w(TAG, "event listener: " + e); }
        }
    }

    private void closeConn(Conn c, String reason) {
        synchronized (lock) {
            if (c.closed) return;
            c.closed = true;
            c.closeReason = reason;
            if (cur == c) {
                cur = null;
                gotHello = false;
                spState = -1;
                resetAt = 0;
            }
            lock.notifyAll();
        }
        try { c.sock.shutdownInput(); } catch (IOException | RuntimeException ignore) {}
        try { c.sock.shutdownOutput(); } catch (IOException | RuntimeException ignore) {}
        try { c.sock.close(); } catch (IOException | RuntimeException ignore) {}
        for (Pending p : c.pending.values()) { p.failure = reason; p.done.countDown(); }
        Log.w(TAG, "conn #" + c.id + " closed: " + reason);
        publish();
    }

    // ================================================================== status

    private void setPhase(Phase p, String d) {
        boolean phaseChanged, changed;
        synchronized (lock) {
            if (p != Phase.STOPPED && !mine()) return;       // only the live supervisor reports; never overwrite STOPPED
            phaseChanged = p != phase;
            changed = phaseChanged || !d.equals(detail);
            phase = p;
            detail = d;
        }
        if (phaseChanged) Log.i(TAG, "link " + p + (d.isEmpty() ? "" : ": " + d));
        if (changed) publish();
    }

    private void publish() {
        Status s = status();
        for (StatusListener l : statusListeners) {
            try { l.onStatus(s); } catch (RuntimeException e) { Log.w(TAG, "status listener: " + e); }
        }
    }
}
