package com.clip.postest.periph;

import android.content.Context;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.clip.postest.posil.PosLink;
import com.clip.postest.posil.PosilCodec;
import com.clip.postest.util.Bg;
import com.clip.postest.util.Ui;

/**
 * Always-visible POSIL link bar: connection phase + SP state (colour coded), and the few link-level
 * actions a live test needs. There is intentionally no "SP power off" action.
 */
public class LinkPanel implements PosLink.StatusListener {
    private final PosLink link = PosLink.get();
    private final Bg.Worker worker = new Bg.Worker("link-actions");
    private TextView status;
    private TextView last;
    private Button force;

    public View createView(Context ctx) {
        LinearLayout root = Ui.col(ctx);
        status = new TextView(ctx);
        status.setTextSize(12f);
        status.setPadding(16, 8, 16, 8);
        status.setTextColor(0xFF000000);
        root.addView(status);

        force = Ui.small(ctx, "Force READY", v -> {
            link.setAssumeReady(!link.isAssumeReady());
            show("Force READY " + (link.isAssumeReady() ? "ON: requests are sent even if the SP never reported READY" : "OFF"));
        });
        root.addView(Ui.weighted(ctx,
                Ui.small(ctx, "Reconnect", v -> { link.reconnect(); show("reconnect requested"); }),
                Ui.small(ctx, "SP status", v -> act("GET_SP_STATUS", () -> link.getSpStatus())),
                Ui.small(ctx, "SP version", v -> act("SYS_GET_VERSION", () -> link.sysGetVersion())),
                Ui.small(ctx, "SP power ON", v -> act("SP_POWER[1,1]", () -> link.spPowerOn())),
                force));

        last = new TextView(ctx);
        last.setTextSize(11f);
        last.setPadding(16, 0, 16, 6);
        root.addView(last);

        link.addStatusListener(this);
        return root;
    }

    private interface Call { PosilCodec.Rsp call() throws Exception; }

    private void act(String what, Call c) {
        if (!worker.tryRun(() -> {
            try {
                PosilCodec.Rsp r = c.call();
                String extra = "";
                if (r.general && r.data != null && r.data.length > 0) extra = " data=" + printable(r.data);
                show(what + " -> " + r.summary() + extra);
            } catch (Throwable t) {
                show(what + " ERR " + t.getMessage());
            }
        })) show("busy");
    }

    /** SP version etc.: printable ASCII if it looks like text, else hex. Not used for card data. */
    private static String printable(byte[] d) {
        boolean text = true;
        for (byte b : d) { int c = b & 0xff; if ((c < 0x20 || c > 0x7e) && c != 0) { text = false; break; } }
        if (text) return "'" + new String(d, java.nio.charset.StandardCharsets.US_ASCII).replace("\0", "") + "'";
        return PosilCodec.hex(d);
    }

    private void show(String s) {
        android.util.Log.i("LinkPanel", s);
        Bg.post(() -> { if (last != null) last.setText(s); });
    }

    @Override
    public void onStatus(PosLink.Status s) {
        Bg.post(() -> {
            if (status == null) return;
            status.setText(s.text());
            int bg;
            switch (s.phase) {
                case READY: bg = 0xFF81C784; break;                 // green
                case WAIT_HELLO: case WAIT_READY: case CONNECTING: bg = 0xFFFFD54F; break; // amber
                case NOT_READY: bg = 0xFFFFB74D; break;             // orange
                default: bg = 0xFFE57373; break;                    // red (RETRY / STOPPED)
            }
            status.setBackgroundColor(bg);
            if (force != null) force.setText(s.assumeReady ? "Force: ON" : "Force READY");
        });
    }

    public void destroy() {
        link.removeStatusListener(this);
        worker.shutdown();
    }
}
