package com.clip.postest.periph;

import android.content.Context;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.clip.postest.posil.PosLink;
import com.clip.postest.posil.PosilCodec;
import com.clip.postest.util.Bg;
import com.clip.postest.util.Results;
import com.clip.postest.util.Theme;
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

    private TextView chip;
    private LinearLayout tools;

    public View createView(Context ctx) {
        LinearLayout root = Ui.card(ctx);
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        int m = Theme.dp(ctx, 10);
        rp.setMargins(m, m, m, 0);
        root.setLayoutParams(rp);
        int pad = Theme.dp(ctx, 12);
        root.setPadding(pad, Theme.dp(ctx, 10), pad, Theme.dp(ctx, 10));

        LinearLayout head = Ui.row(ctx);
        chip = Ui.chip(ctx, "LINK", Theme.IDLE);
        head.addView(chip);
        status = new TextView(ctx);
        status.setTextSize(12f);
        status.setTextColor(Theme.TEXT);
        status.setPadding(Theme.dp(ctx, 10), 0, Theme.dp(ctx, 8), 0);
        head.addView(status, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));
        final Button toggle = Ui.small(ctx, "Tools", null);
        toggle.setMinHeight(Theme.dp(ctx, 36));
        toggle.setMinimumHeight(Theme.dp(ctx, 36));
        head.addView(toggle);
        root.addView(head);

        tools = Ui.col(ctx);
        tools.setPadding(0, Theme.dp(ctx, 8), 0, 0);
        tools.setVisibility(View.GONE);
        force = Ui.small(ctx, "Force READY", v -> {
            link.setAssumeReady(!link.isAssumeReady());
            show("Force READY " + (link.isAssumeReady() ? "ON: requests are sent even if the SP never reported READY" : "OFF"));
        });
        tools.addView(Ui.weighted(ctx,
                Ui.small(ctx, "Reconnect", v -> { link.reconnect(); show("reconnect requested"); }),
                Ui.small(ctx, "SP status", v -> act("GET_SP_STATUS", () -> link.getSpStatus())),
                Ui.small(ctx, "SP version", v -> act("SYS_GET_VERSION", () -> link.sysGetVersion()))));
        tools.addView(Ui.weighted(ctx,
                Ui.small(ctx, "SP power ON", v -> act("SP_POWER[1,1]", () -> link.spPowerOn())),
                force));
        last = new TextView(ctx);
        last.setTextSize(11f);
        last.setTextColor(Theme.MUTED);
        last.setTypeface(android.graphics.Typeface.MONOSPACE);
        tools.addView(last);
        root.addView(tools);
        toggle.setOnClickListener(v -> {
            boolean open = tools.getVisibility() != View.VISIBLE;
            tools.setVisibility(open ? View.VISIBLE : View.GONE);
            toggle.setText(open ? "Hide" : "Tools");
        });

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
            int color;
            String word;
            switch (s.phase) {
                case READY: color = Theme.OK; word = "READY"; break;
                case WAIT_HELLO: case WAIT_READY: case CONNECTING: color = Theme.WARN; word = "CONNECTING"; break;
                case NOT_READY: color = Theme.WARN; word = "NOT READY"; break;
                default: color = Theme.ERR; word = s.phase == PosLink.Phase.STOPPED ? "STOPPED" : "RETRY"; break;
            }
            Ui.setChip(chip, word, color);
            if (s.phase == PosLink.Phase.READY && Results.get("link") != Results.State.PASS)
                Results.set("link", Results.State.PASS);
            if (force != null) force.setText(s.assumeReady ? "Force: ON" : "Force READY");
        });
    }

    public void destroy() {
        link.removeStatusListener(this);
        worker.shutdown();
    }
}
