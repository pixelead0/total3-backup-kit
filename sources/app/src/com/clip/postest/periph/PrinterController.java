package com.clip.postest.periph;

import android.app.Activity;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Typeface;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.clip.postest.posil.PosLink;
import com.clip.postest.posil.PosilCodec;
import com.clip.postest.posil.PosilConst;
import com.clip.postest.posil.PrinterProto;
import com.clip.postest.util.Bg;
import com.clip.postest.util.LogView;
import com.clip.postest.util.Ui;
import com.clip.postest.util.ToolPanel;
import com.clip.postest.util.I18n;

import java.util.List;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

/**
 * Thermal printer over POSIL (via posrelay). v2 protocol:
 *   PRINTER_CHECK(null) -> type / X / Y + TLV name, temperature, paper
 *   PRINTER_SET_PARAM one TLV each: gray 0x41 (1200), heat 0x42 (64), step 0x43 (400)
 *   PRINTER_PRINT(total, idx, chunk) with <= 20-line chunks [0x80|n]+n*48 (void reply: judge "error")
 *   UNSOL 4146 PRINTER_PRINT_RET per progress step; job done when OK-count >= total-1 (OEM rule)
 *   PRINTER_CTRL_FEED TLV 0x45 BE32 dots
 */
public class PrinterController implements PosLink.EventListener {
    private static final String TAG = "PrnCtl";
    private static final int FEED_DOTS_AFTER_JOB = 96;   // blank lines so the receipt clears the tear bar
    private static final int FEED_BUTTON_DOTS = 48;

    private final Activity act;
    private final PosLink link = PosLink.get();
    private final Bg.Worker worker = new Bg.Worker("printer");
    private LogView log;
    private TextView summary;
    private volatile LinkedBlockingQueue<Object[]> jobEvents;   // {id, Rsp} while a job runs
    private volatile int paramsAppliedOnConn = -1;

    public PrinterController(Activity a) { this.act = a; }

    public View createView(Context ctx) {
        ToolPanel p = new ToolPanel(ctx, "printer",
                I18n.t("Impresora", "Printer"),
                I18n.t("La impresora térmica de recibos.", "The thermal receipt printer."),
                I18n.t("Pon papel y pulsa \"Revisar impresora\".", "Load paper and press \"Check printer\"."));
        summary = Ui.summary(ctx);
        summary.setText("paper: ?   temperature: ?");
        p.detail(summary);
        p.root.addView(Ui.primary(ctx, I18n.t("Revisar impresora", "Check printer"), v -> run(this::check)));
        p.section(I18n.t("IMPRIMIR", "PRINT"));
        p.root.addView(Ui.weighted(ctx,
                Ui.button(ctx, I18n.t("Recibo de prueba", "Test receipt"), v -> run(this::printReceipt)),
                Ui.button(ctx, I18n.t("Avanzar papel", "Feed paper"), v -> run(this::feed))));
        p.advanced(Ui.button(ctx, I18n.t("Aplicar parámetros por defecto", "Apply default parameters"), v -> run(this::applyParams)));
        log = new LogView(ctx, TAG);
        p.logSection(log.view(), log::clear);
        link.addEventListener(this);
        return p.view();
    }

    /** Guided test entry: PRINTER_CHECK (paper, temperature, ready). */
    public void quickCheck() { run(this::check); }

    /** Guided test entry: the test receipt. */
    public void quickPrint() { run(this::printReceipt); }

    private void run(Runnable r) {
        if (!worker.tryRun(() -> {
            try { r.run(); } catch (Throwable t) { log.log("ERR " + t); }
        })) log.log("busy - wait for the current printer action");
    }

    // ------------------------------------------------------------------ events (reader thread)

    @Override
    public void onEvent(int id, int spId, PosilCodec.Rsp r) {
        if (id == PosilConst.UNSOL_PRINTER_PRINT_RET) {
            log.log("event 4146 PRINT_RET code=" + PrinterProto.codeName(r.code) + " sp.cmd=0x" + Integer.toHexString(r.cmd)
                    + " data=" + PosilCodec.hex(r.data));
            LinkedBlockingQueue<Object[]> q = jobEvents;
            if (q != null) q.offer(new Object[]{id, r});
        } else if (id == PosilConst.UNSOL_CMD_FAILED_BECAUSE_INPIN) {
            log.log("event 4099 CMD_FAILED_BECAUSE_INPIN sp.cmd=0x" + Integer.toHexString(r.cmd) + " code=0x" + Integer.toHexString(r.code));
            LinkedBlockingQueue<Object[]> q = jobEvents;
            if (q != null) q.offer(new Object[]{id, r});
        } else if (id == PosilConst.UNSOL_SP_RESET_STATUS) {
            log.log("event 65532 SP_RESET_STATUS data=" + PosilCodec.hex(r.data));
        }
    }

    // ------------------------------------------------------------------ actions (worker thread)

    private PrinterProto.Status check() {
        try {
            PosilCodec.Rsp r = link.printerCheck();
            if (!r.ok()) {
                log.log("PRINTER_CHECK failed: " + r.summary() + " -> " + PrinterProto.codeName(r.code));
                setSummary("PRINTER_CHECK failed: " + (r.error != 0 ? PosilConst.errorName(r.error) : PrinterProto.codeName(r.code)));
                com.clip.postest.util.Results.outcome("printer", com.clip.postest.util.Results.Kind.FAIL, "No se pudo consultar la impresora.", "Could not query the printer.");
                return null;
            }
            PrinterProto.Status s = PrinterProto.decodeStatus(r.data);
            log.log("PRINTER_CHECK " + s + "  raw=" + PosilCodec.hex(r.data));
            String block = s.blockReason();
            setSummary("paper: " + s.paperText() + "\ntemperature: " + s.tempText()
                    + "\nprinter: type " + s.type + (s.name != null ? " '" + s.name + "'" : "") + "  " + s.pixelX + " x " + s.pixelYText()
                    + (block != null ? "\n=> printing BLOCKED: " + block : "\n=> ready to print"));
            if (block != null) com.clip.postest.util.Results.outcome("printer", com.clip.postest.util.Results.Kind.FAIL, "La impresora no puede imprimir: " + block, "The printer cannot print: " + block);
            else com.clip.postest.util.Results.outcome("printer", com.clip.postest.util.Results.Kind.OK, "Impresora lista: hay papel y la temperatura es normal.", "Printer ready: paper present and temperature normal.");
            return s;
        } catch (Exception e) {
            log.log("PRINTER_CHECK ERR " + e.getMessage());
            setSummary("PRINTER_CHECK error: " + e.getMessage());
            com.clip.postest.util.Results.outcome("printer", com.clip.postest.util.Results.Kind.FAIL, "Error al consultar la impresora.", "Error querying the printer.");
            return null;
        }
    }

    private void applyParams() {
        String[] names = {"gray 0x41=" + PrinterProto.DEF_GRAY, "heat 0x42=" + PrinterProto.DEF_HEAT, "step 0x43=" + PrinterProto.DEF_STEP};
        byte[][] tlvs = {PrinterProto.tlvGray(PrinterProto.DEF_GRAY), PrinterProto.tlvHeat(PrinterProto.DEF_HEAT),
                PrinterProto.tlvStep(PrinterProto.DEF_STEP)};
        for (int i = 0; i < tlvs.length; i++) {
            try {
                PosilCodec.Rsp r = link.printerSetParam(tlvs[i]);
                log.log("SET_PARAM " + names[i] + " [" + PosilCodec.hex(tlvs[i]) + "] -> "
                        + (r.ok() ? "ok" : r.summary() + " " + PrinterProto.codeName(r.code)));
            } catch (Exception e) {
                log.log("SET_PARAM " + names[i] + " ERR " + e.getMessage());
            }
        }
        paramsAppliedOnConn = link.status().connId;
    }

    private void feed() {
        try {
            byte[] tlv = PrinterProto.feedTlv(FEED_BUTTON_DOTS);
            PosilCodec.Rsp r = link.printerFeed(FEED_BUTTON_DOTS);
            log.log("CTRL_FEED [" + PosilCodec.hex(tlv) + "] -> " + (r.ok() ? "ok" : r.summary() + " " + PrinterProto.codeName(r.code)));
            if (r.code == PrinterProto.RSP_NOPAPER) setSummary("paper: NO PAPER (feed reported 0xFDA7)");
        } catch (Exception e) {
            log.log("CTRL_FEED ERR " + e.getMessage());
        }
    }

    private void printReceipt() {
        log.log("SCREEN_STATE[1,1] -> " + link.beginSession(TAG));
        try { printJob(); } finally { link.endSession(TAG); }
    }

    private void printJob() {
        PrinterProto.Status s = check();
        com.clip.postest.util.Help.say("Imprimiendo", "Printing", "Espere el recibo.", "Please wait for the receipt.", com.clip.postest.util.Theme.ACCENT);
        if (s != null) {
            String block = s.blockReason();
            if (block != null) { log.log("NOT printing: " + block); com.clip.postest.util.Results.outcome("printer", com.clip.postest.util.Results.Kind.FAIL, "No se imprime: " + block, "Not printing: " + block); return; }
        } else {
            log.log("printer status unknown - trying to print anyway");
        }
        if (paramsAppliedOnConn != link.status().connId) applyParams();

        Bitmap bmp = renderReceipt();
        int w = bmp.getWidth(), h = bmp.getHeight();
        int[] px = new int[w * h];
        bmp.getPixels(px, 0, w, 0, 0, w, h);
        bmp.recycle();
        byte[] raster = PrinterProto.pack1bpp(px, w, h);
        List<byte[]> chunks = PrinterProto.job(raster, FEED_DOTS_AFTER_JOB);
        final int total = chunks.size();
        int maxLen = 0;
        for (byte[] c : chunks) maxLen = Math.max(maxLen, c.length);
        log.log("job: " + h + " raster lines + " + FEED_DOTS_AFTER_JOB + " blank dots -> " + total + " chunks (max "
                + maxLen + " B, <= " + PrinterProto.MAX_LINES_PER_CHUNK + " lines each)");

        LinkedBlockingQueue<Object[]> q = new LinkedBlockingQueue<>();
        jobEvents = q;
        int okRets = 0;
        try {
            for (int idx = 0; idx < total; idx++) {
                byte[] c = chunks.get(idx);
                PosilCodec.Rsp r;
                try {
                    r = link.printerPrint(total, idx, c);
                } catch (Exception e) {
                    log.log("PRINTER_PRINT " + idx + "/" + total + " ERR " + e.getMessage());
                    setSummary("print FAILED at chunk " + idx + ": " + e.getMessage());
                    com.clip.postest.util.Results.outcome("printer", com.clip.postest.util.Results.Kind.FAIL, "La impresión falló a mitad del trabajo.", "Printing failed part-way.");
                    return;
                }
                if (r.error != 0) {
                    String why = r.error == PosilConst.E_REQUEST_NOT_SUPPORTED ? " (daemon: printer not present / init check failed)"
                            : r.error == PosilConst.E_GENERIC_FAILURE && idx > 0 ? " (daemon aborted the job: last print error set, or no SP ACK)" : "";
                    log.log("PRINTER_PRINT " + idx + "/" + total + " rejected: error " + r.error + " " + PosilConst.errorName(r.error) + why);
                    int[] res = drain(q, okRets);
                    setSummary("print FAILED at chunk " + idx + ": " + PosilConst.errorName(r.error)
                            + (res[1] != 0 ? " / " + PrinterProto.codeName(res[1]) : ""));
                    com.clip.postest.util.Results.outcome("printer", com.clip.postest.util.Results.Kind.FAIL, "La impresora rechazó el trabajo.", "The printer rejected the job.");
                    return;
                }
                if (idx == 0 || idx == total - 1 || idx % 5 == 0) log.log("chunk " + (idx + 1) + "/" + total + " (" + c.length + " B) sent");
                int[] res = drain(q, okRets);
                okRets = res[0];
                if (res[1] != 0) { finishWithError(res[1], idx, total); return; }
            }
            // OEM handlePrintRet: done when OK count >= total-1
            int need = Math.max(1, total - 1);
            long deadline = System.currentTimeMillis() + 15000 + 500L * total;
            while (okRets < need) {
                long left = deadline - System.currentTimeMillis();
                if (left <= 0) break;
                Object[] ev = q.poll(left, TimeUnit.MILLISECONDS);
                if (ev == null) break;
                int code = classify(ev);
                if (code != 0) { finishWithError(code, total, total); return; }
                okRets++;
            }
            if (okRets >= need) {
                log.log("print DONE: " + okRets + " PRINT_RET ok events for " + total + " chunks");
                setSummary("last job: OK (" + total + " chunks, " + okRets + " PRINT_RET)");
                com.clip.postest.util.Results.outcome("printer", com.clip.postest.util.Results.Kind.OK, "Recibo enviado e impreso. Revisa que salió completo y legible.", "Receipt sent and printed. Check that it came out complete and readable.");
            } else {
                log.log("all chunks accepted, but only " + okRets + "/" + need + " PRINT_RET events before timeout");
                setSummary("last job: chunks accepted; completion events " + okRets + "/" + need + " (check the paper)");
                com.clip.postest.util.Results.outcome("printer", com.clip.postest.util.Results.Kind.FAIL, "La impresora aceptó el trabajo pero no confirmó que terminara. Revisa el papel.", "The printer accepted the job but did not confirm it finished. Check the paper.");
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } finally {
            jobEvents = null;
        }
    }

    /** Drains queued events: returns {newOkCount, firstErrorCode or 0}. */
    private int[] drain(LinkedBlockingQueue<Object[]> q, int ok) {
        Object[] ev;
        while ((ev = q.poll()) != null) {
            int code = classify(ev);
            if (code != 0) return new int[]{ok, code};
            ok++;
        }
        return new int[]{ok, 0};
    }

    private static final int ERR_INPIN = -4099;

    /** 0 = OK progress; otherwise an error code (4099 for a print command counts as an error). */
    private static int classify(Object[] ev) {
        int id = (Integer) ev[0];
        PosilCodec.Rsp r = (PosilCodec.Rsp) ev[1];
        if (id == PosilConst.UNSOL_CMD_FAILED_BECAUSE_INPIN) return r.cmd == PosilConst.REQ_PRINTER_PRINT ? ERR_INPIN : 0;
        return r.code == -1 ? 0 : r.code;
    }

    private void finishWithError(int code, int idx, int total) {
        String name = code == ERR_INPIN ? "refused: PIN entry active (4099)" : PrinterProto.codeName(code);
        log.log("print ABORTED after chunk " + idx + "/" + total + ": " + name);
        com.clip.postest.util.Results.outcome("printer", com.clip.postest.util.Results.Kind.FAIL, code == PrinterProto.RSP_NOPAPER ? "Sin papel en la impresora." : code == PrinterProto.RSP_OVERHEAT ? "La impresora está demasiado caliente." : "La impresión se interrumpió: " + name, code == PrinterProto.RSP_NOPAPER ? "Out of paper." : code == PrinterProto.RSP_OVERHEAT ? "The printer is too hot." : "Printing was interrupted: " + name);
        setSummary("last job: " + name + (code == PrinterProto.RSP_NOPAPER ? "\npaper: NO PAPER" : "")
                + (code == PrinterProto.RSP_OVERHEAT ? "\ntemperature: OVERHEAT" : ""));
    }

    private void setSummary(String s) { Bg.post(() -> { if (summary != null) summary.setText(s); }); }

    // ------------------------------------------------------------------ receipt

    /** HACK THE PLANET receipt: the globe "hacker logo" + text, 384 dots wide. */
    private Bitmap renderReceipt() {
        final int W = PrinterProto.WIDTH_DOTS, LOGO_H = 300, H = LOGO_H + 190;
        Bitmap b = Bitmap.createBitmap(W, H, Bitmap.Config.ARGB_8888);
        Canvas c = new Canvas(b);
        c.drawColor(Color.WHITE);
        drawHackerLogo(c, W / 2f, LOGO_H / 2f, 130f);

        Paint t = new Paint(Paint.ANTI_ALIAS_FLAG);
        t.setColor(Color.BLACK);
        t.setTextAlign(Paint.Align.CENTER);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setTextSize(44f);
        c.drawText("HACK THE", W / 2f, LOGO_H + 48, t);
        c.drawText("PLANET!", W / 2f, LOGO_H + 98, t);

        Paint m = new Paint(Paint.ANTI_ALIAS_FLAG);
        m.setColor(Color.BLACK);
        m.setTypeface(Typeface.MONOSPACE);
        m.setTextSize(22f);
        int n = Math.max(1, (int) (W / m.measureText("=")));
        StringBuilder sep = new StringBuilder();
        for (int i = 0; i < n; i++) sep.append('=');
        c.drawText(sep.toString(), 0, LOGO_H + 135, m);

        Paint f = new Paint(Paint.ANTI_ALIAS_FLAG);
        f.setColor(Color.BLACK);
        f.setTextAlign(Paint.Align.CENTER);
        f.setTextSize(20f);
        c.drawText("clip total3 - postest", W / 2f, LOGO_H + 165, f);
        return b;
    }

    /** Globe emblem (meridians + parallels on a black disc), same art as the OEM-SDK build of this app. */
    private static void drawHackerLogo(Canvas c, float cx, float cy, float R) {
        Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
        fill.setColor(Color.BLACK);
        fill.setStyle(Paint.Style.FILL);
        c.drawCircle(cx, cy, R, fill);

        Paint grid = new Paint(Paint.ANTI_ALIAS_FLAG);
        grid.setColor(Color.WHITE);
        grid.setStyle(Paint.Style.STROKE);
        grid.setStrokeWidth(5f);
        c.save();
        Path clip = new Path();
        clip.addCircle(cx, cy, R, Path.Direction.CW);
        c.clipPath(clip);
        for (float rx : new float[]{R, R * 0.62f, R * 0.24f}) c.drawOval(cx - rx, cy - R, cx + rx, cy + R, grid);
        c.drawLine(cx, cy - R, cx, cy + R, grid);
        for (float ry : new float[]{R * 0.66f, R * 0.33f}) c.drawOval(cx - R, cy - ry, cx + R, cy + ry, grid);
        c.drawLine(cx - R, cy, cx + R, cy, grid);
        c.restore();

        grid.setColor(Color.BLACK);
        grid.setStrokeWidth(4f);
        c.drawCircle(cx, cy, R, grid);
    }

    public void destroy() {
        link.removeEventListener(this);
        worker.shutdown();
    }
}
