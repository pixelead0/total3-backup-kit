package com.clip.postest.periph;

import android.app.Activity;
import android.content.Context;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.clip.postest.posil.MsrProto;
import com.clip.postest.posil.PosLink;
import com.clip.postest.posil.PosilCodec;
import com.clip.postest.posil.PosilConst;
import com.clip.postest.util.Bg;
import com.clip.postest.util.LogView;
import com.clip.postest.util.Ui;

import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

/**
 * Magstripe (MSR) over POSIL via posrelay (v2 doc §9):
 *   SCREEN_STATE[1,1] (+20 s keepalive) -> MAGCARD_OPEN (void reply) -> poll MAGCARD_GET_DATA every 2 s
 *   (0xFD43 = no swipe yet) and listen for UNSOL 4129; code 0 counts only with non-empty tracks
 *   -> TLV tracks 1/2/3 -> MAGCARD_CLOSE.
 *
 * Privacy: the screen shows only the masked PAN (first 6 + last 4), track lengths and flags. Track
 * data, name, expiry and service code are never displayed, never logged (logcat gets lengths only)
 * and the received buffers are zeroed after parsing. No PED / PIN / key command exists in this app.
 */
public class MsrReaderController implements PosLink.EventListener {
    private static final String TAG = "MsrCtl";
    private static final long SWIPE_WINDOW_MS = 30000;
    private static final long POLL_MS = 2000;          // live: OEM-like GET_DATA poll every ~2 s

    private final Activity act;
    private final PosLink link = PosLink.get();
    private final Bg.Worker worker = new Bg.Worker("msr");
    private volatile boolean stop;
    private volatile LinkedBlockingQueue<PosilCodec.Rsp> swipes;   // non-null while armed
    private LogView log;
    private TextView summary;

    public MsrReaderController(Activity a) { this.act = a; }

    public View createView(Context ctx) {
        LinearLayout root = Ui.col(ctx);
        root.addView(Ui.label(ctx, "MAGSTRIPE (MSR)  -  POSIL via /dev/socket/" + PosLink.SOCKET_NAME
                + "\nmasked display only (PAN first 6 + last 4); logs carry lengths only"));
        summary = Ui.summary(ctx);
        summary.setText("tap Swipe card, then swipe within 30 s");
        root.addView(summary);
        root.addView(Ui.weighted(ctx,
                Ui.button(ctx, "Swipe card", v -> start()),
                Ui.button(ctx, "Stop", v -> { stop = true; log.log("stop requested"); })));
        log = new LogView(ctx, TAG);
        Ui.addLog(root, ctx, log);
        link.addEventListener(this);
        return root;
    }

    /** Reader thread: only queue the payload, never log it. */
    @Override
    public void onEvent(int id, int spId, PosilCodec.Rsp r) {
        if (id != PosilConst.UNSOL_MAGCARD_STRIP_INFO) return;
        LinkedBlockingQueue<PosilCodec.Rsp> q = swipes;
        if (q != null) q.offer(r);
        else wipe(r);                                  // not armed: discard immediately
    }

    private void start() {
        stop = false;
        if (!worker.tryRun(() -> {
            try { swipe(); } catch (Throwable t) { log.log("ERR " + t.getClass().getSimpleName() + ": " + t.getMessage()); }
        })) log.log("already armed - Stop first");
    }

    private void swipe() {
        LinkedBlockingQueue<PosilCodec.Rsp> q = new LinkedBlockingQueue<>();
        swipes = q;
        boolean opened = false;
        try {
            // SCREEN_STATE[1,1] now + every 20 s while armed: otherwise posild sleeps the SP and swipes are missed
            log.log("SCREEN_STATE[1,1] -> " + link.beginSession(TAG));
            PosilCodec.Rsp o = link.msrOpen();             // void reply: judge by error only
            log.log("MAGCARD_OPEN -> " + o.summary());
            if (o.error != 0) { setSummary("MAGCARD_OPEN failed: " + PosilConst.errorName(o.error)); return; }
            opened = true;
            setSummary("swipe a card now ...");

            byte[] data = null;
            String source = null;
            Set<String> seen = new HashSet<>();
            long end = System.currentTimeMillis() + SWIPE_WINDOW_MS;
            long nextPoll = 0;
            while (!stop && System.currentTimeMillis() < end) {
                long now = System.currentTimeMillis();
                if (now >= nextPoll) {                     // OEM passive mode: poll GET_DATA (~2 s)
                    nextPoll = now + POLL_MS;
                    PosilCodec.Rsp g = link.msrGetData();
                    if (g.error == 0 && g.code == 0 && MsrProto.hasTrackData(g.data)) { data = g.data; source = "GET_DATA"; break; }
                    String what = g.error != 0 ? g.summary()
                            : g.code == 0 ? "code 0 but no track data (" + MsrProto.layout(g.data) + ")"
                            : MsrProto.codeName(g.code);
                    if (seen.add(what)) log.log("MAGCARD_GET_DATA -> " + what + "  [shown once per distinct result]");
                    wipe(g);
                }
                long wait = Math.max(1, Math.min(nextPoll, end) - System.currentTimeMillis());
                PosilCodec.Rsp ev = q.poll(wait, TimeUnit.MILLISECONDS);
                if (ev == null) continue;
                if ((ev.code == 0 || ev.code == -1) && MsrProto.hasTrackData(ev.data)) { data = ev.data; source = "event 4129"; break; }
                // e.g. the ~40-byte status/echo right after MAGCARD_OPEN: tags/lengths only
                log.log("event 4129 ignored (no track data): " + MsrProto.codeName(ev.code) + ", " + MsrProto.layout(ev.data));
                wipe(ev);
            }
            if (data == null) {
                setSummary(stop ? "stopped" : "no swipe within " + SWIPE_WINDOW_MS / 1000 + " s");
                return;
            }
            MsrProto.Summary s = MsrProto.summarize(data, true);   // zeroes `data`
            log.log("swipe via " + source + ": " + s.lengthsOnly());    // lengths only
            StringBuilder ui = new StringBuilder("swipe received (" + source + ")");
            for (String line : s.lines()) ui.append('\n').append(line);
            if (!s.anyTrack()) ui.append("\nno track TLVs found (").append(s.totalLen).append(" bytes, format unknown)");
            setSummary(ui.toString());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (Exception e) {
            log.log("ERR " + e.getMessage());
            setSummary("error: " + e.getMessage());
        } finally {
            swipes = null;
            PosilCodec.Rsp left;
            while ((left = q.poll()) != null) wipe(left);
            if (opened) {
                try { log.log("MAGCARD_CLOSE -> " + link.msrClose().summary()); }
                catch (Exception e) { log.log("MAGCARD_CLOSE ERR " + e.getMessage()); }
            }
            link.endSession(TAG);
        }
    }

    private static void wipe(PosilCodec.Rsp r) {
        if (r != null && r.data != null) Arrays.fill(r.data, (byte) 0);
    }

    private void setSummary(String s) { Bg.post(() -> { if (summary != null) summary.setText(s); }); }

    public void destroy() {
        stop = true;
        link.removeEventListener(this);
        worker.shutdown();
    }
}
