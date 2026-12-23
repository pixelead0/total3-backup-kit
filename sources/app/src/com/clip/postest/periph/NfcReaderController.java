package com.clip.postest.periph;

import android.app.Activity;
import android.content.Context;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.clip.postest.posil.Apdu;
import com.clip.postest.posil.PiccProto;
import com.clip.postest.posil.PosLink;
import com.clip.postest.posil.PosilCodec;
import com.clip.postest.util.Bg;
import com.clip.postest.util.LogView;
import com.clip.postest.util.Ui;
import com.clip.postest.util.ToolPanel;
import com.clip.postest.util.I18n;

import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Contactless (PICC) over POSIL via posrelay, live-verified sequence (K1352, 2026-12-17):
 *   SCREEN_STATE[1,1] -> PICCARD_CLOSE (reset) -> PICCARD_OPEN -> PICCARD_DETECT [1,0] about once a second
 *   (0xF319 = no card; other modes 1/'A'/'B' selectable) -> UID / ATQA / SAK / ATS -> PICCARD_APDU SELECT PPSE
 *   (2PAY.SYS.DDF01) -> SW + response + AIDs/labels -> PICCARD_REMOVE [2,'R',ch] (0xF37A = already gone,
 *   non-fatal) -> PICCARD_CLOSE.
 * The touch-panel nfc_mode toggle around OPEN/CLOSE is done by the relay, not by the app.
 */
public class NfcReaderController {
    private static final String TAG = "NfcCtl";
    private static final long DETECT_WINDOW_MS = 30000;

    private final Activity act;
    private final PosLink link = PosLink.get();
    private final Bg.Worker worker = new Bg.Worker("picc");
    private volatile boolean stop;
    private LogView log;
    private TextView summary;

    public NfcReaderController(Activity a) { this.act = a; }

    public View createView(Context ctx) {
        ToolPanel p = new ToolPanel(ctx, "nfc",
                I18n.t("Sin contacto (NFC)", "Contactless (NFC)"),
                I18n.t("Lector de tarjetas y celulares sin contacto.", "Reader for contactless cards and phones."),
                I18n.t("Pulsa \"Leer tarjeta\" y acerca una tarjeta en 30 s.", "Press \"Read card\" and hold a card on the reader within 30 s."));
        summary = Ui.summary(ctx);
        summary.setText("");
        p.detail(summary);
        p.mainRow(Ui.primary(ctx, I18n.t("Leer tarjeta", "Read card"), v -> start(new int[]{PiccProto.DEFAULT_MODE})),
                Ui.button(ctx, I18n.t("Detener", "Stop"), v -> { stop = true; log.log("stop requested"); }));
        p.advanced(
                Ui.label(ctx, I18n.t("TIPO DE TARJETA A BUSCAR", "CARD TYPE TO LOOK FOR")),
                Ui.weighted(ctx,
                        Ui.small(ctx, "EMV", v -> start(new int[]{PiccProto.MODE_EMV})),
                        Ui.small(ctx, I18n.t("Tipo A", "Type A"), v -> start(new int[]{PiccProto.MODE_TYPE_A})),
                        Ui.small(ctx, I18n.t("Tipo B", "Type B"), v -> start(new int[]{PiccProto.MODE_TYPE_B})),
                        Ui.small(ctx, I18n.t("Todos", "All"), v -> start(PiccProto.AUTO_MODES))));
        log = new LogView(ctx, TAG);
        p.logSection(log.view(), log::clear);
        return p.view();
    }

    /** Guided test entry: read a card with the default mode. */
    public void startRead() { start(new int[]{PiccProto.DEFAULT_MODE}); }

    private void start(int[] modes) {
        stop = false;
        if (!worker.tryRun(() -> {
            try { read(modes); } catch (Throwable t) { log.log("ERR " + t); }
        })) log.log("already reading - Stop first");
    }

    private void read(int[] modes) {
        com.clip.postest.util.Help.say("Acerque la tarjeta", "Hold your card", "Sobre el lector, antes de 30 segundos.", "On the reader, within 30 seconds.", com.clip.postest.util.Theme.ACCENT);
        boolean opened = false;
        try {
            log.log("SCREEN_STATE[1,1] -> " + link.beginSession(TAG));
            // live sequence: CLOSE first as a reset (code 0 expected; any result is fine)
            PosilCodec.Rsp reset = link.piccClose();
            log.log("PICCARD_CLOSE (reset) -> " + reset.summary());
            Thread.sleep(200);   // let the relay's delayed nfc_mode=0 (after CLOSE) land before OPEN sets it to 1
            PosilCodec.Rsp o = link.piccOpen();
            log.log("PICCARD_OPEN -> " + o.summary());
            if (!o.ok()) { setSummary("PICCARD_OPEN failed: " + o.summary()); com.clip.postest.util.Results.outcome("nfc", com.clip.postest.util.Results.Kind.FAIL, "El lector sin contacto no se pudo activar.", "The contactless reader could not be started."); return; }
            opened = true;

            StringBuilder ml = new StringBuilder();
            for (int m : modes) ml.append(ml.length() == 0 ? "" : ", ").append(PiccProto.modeName(m));
            log.log("detecting with mode(s) " + ml + " ...");
            setSummary("present a card ... (modes " + ml + ")");

            PosilCodec.Rsp det = null;
            int foundMode = -1;
            Set<String> seen = new HashSet<>();
            long end = System.currentTimeMillis() + DETECT_WINDOW_MS;
            outer:
            while (!stop && System.currentTimeMillis() < end) {
                for (int m : modes) {
                    if (stop) break outer;
                    PosilCodec.Rsp r = link.piccDetect(m);
                    if (r.ok() && r.data != null && r.data.length > 0) { det = r; foundMode = m; break outer; }
                    String key = m + ":" + r.error + ":" + r.code;
                    if (seen.add(key)) log.log("DETECT mode " + PiccProto.modeName(m) + " -> " + r.summary()
                            + (r.general ? " (" + PiccProto.codeName(r.code) + ")" : "") + "  [shown once per distinct result]");
                }
                Thread.sleep(PiccProto.DETECT_POLL_MS);
            }
            if (det == null) {
                log.log(stop ? "stopped" : "no card within " + DETECT_WINDOW_MS / 1000 + " s");
                setSummary(stop ? "stopped" : "no card detected");
                if (!stop) com.clip.postest.util.Results.outcome("nfc", com.clip.postest.util.Results.Kind.FAIL, "No se detectó ninguna tarjeta en 30 s. Acércala al lector e inténtalo otra vez.", "No card detected in 30 s. Hold it on the reader and try again.");
                return;
            }

            PiccProto.CardInfo ci = PiccProto.parseDetect(det.data);
            log.log("CARD via mode " + PiccProto.modeName(foundMode) + ": raw=" + PosilCodec.hex(det.data));
            log.log("  UID=" + PosilCodec.hex(ci.uid) + " (" + ci.uid.length + " B)  type=" + ci.typeText()
                    + "  channel=" + ci.channel + (ci.structured ? "  mid=" + PosilCodec.hex(ci.mid) : "  [v1 fallback layout]"));
            log.log("  ATQA=" + hexOrNa(ci.atqa) + "  SAK=" + ci.sakText() + " (tag42=" + hexOrNa(ci.sakRaw) + ")"
                    + "  ATS=" + hexOrNa(ci.ats) + "  attr=" + PosilCodec.hex(ci.attr));
            String card = "UID " + PosilCodec.hex(ci.uid) + "  (type " + ci.typeText() + ")"
                    + "\nATQA " + hexOrNa(ci.atqa) + "   SAK " + ci.sakText()
                    + "\nATS " + hexOrNa(ci.ats);
            setSummary(card + "\nSELECT PPSE ...");
            com.clip.postest.util.Results.outcome("nfc", com.clip.postest.util.Results.Kind.OK, "Tarjeta detectada (tipo " + ci.typeText() + "), UID " + PosilCodec.hex(ci.uid) + ".", "Card detected (type " + ci.typeText() + "), UID " + PosilCodec.hex(ci.uid) + ".");

            // SELECT PPSE (contactless directory)
            byte[] sel = Apdu.selectByName(Apdu.PPSE);
            log.log("APDU > " + PosilCodec.hex(sel) + "  (SELECT " + Apdu.PPSE + ")");
            byte[] rapdu = transceive(sel);
            String ppse;
            if (rapdu == null) {
                ppse = "PPSE: no response";
            } else {
                Apdu.Resp ar = new Apdu.Resp(rapdu);
                log.log("APDU < SW1 SW2 = " + ar.swText());
                log.log("       response (" + ar.body.length + " B) = " + PosilCodec.hex(ar.body));
                List<String> fci = Apdu.fciSummary(ar.body);
                for (String f : fci) log.log("       " + f);
                ppse = "PPSE SW " + ar.swText() + (fci.isEmpty() ? "" : "\n" + String.join("\n", fci));
            }
            setSummary(card + "\n" + ppse);

            PosilCodec.Rsp rm = link.piccRemove(PiccProto.DEFAULT_REMOVE, ci.channel);
            log.log("PICCARD_REMOVE ['R', ch " + ci.channel + "] -> " + rm.summary()
                    + (rm.general ? " (" + PiccProto.codeName(rm.code) + ")" : ""));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (Exception e) {
            log.log("ERR " + e.getMessage());
            setSummary("error: " + e.getMessage());
            com.clip.postest.util.Results.outcome("nfc", com.clip.postest.util.Results.Kind.FAIL, "Error al leer la tarjeta.", "Error reading the card.");
        } finally {
            if (opened) {
                try { log.log("PICCARD_CLOSE -> " + link.piccClose().summary()); }
                catch (Exception e) { log.log("PICCARD_CLOSE ERR " + e.getMessage()); }
            }
            link.endSession(TAG);
        }
    }

    private static String hexOrNa(byte[] b) { return b == null ? "n/a" : PosilCodec.hex(b); }

    /** Sends an APDU; follows 61xx (GET RESPONSE) and 6Cxx (resend with Le) at most 4 times. */
    private byte[] transceive(byte[] capdu) throws Exception {
        byte[] cmd = capdu;
        java.io.ByteArrayOutputStream acc = new java.io.ByteArrayOutputStream();
        for (int i = 0; i < 4; i++) {
            PosilCodec.Rsp r = link.piccApdu(cmd);
            if (!r.ok() || r.data == null || r.data.length < 2) {
                log.log("PICCARD_APDU -> " + r.summary());
                return null;
            }
            Apdu.Resp ar = new Apdu.Resp(r.data);
            acc.write(ar.body, 0, ar.body.length);
            if (ar.sw1() == 0x61) { cmd = Apdu.getResponse(ar.sw2()); continue; }
            if (ar.sw1() == 0x6C) { cmd = java.util.Arrays.copyOf(capdu, capdu.length); cmd[cmd.length - 1] = (byte) ar.sw2(); acc.reset(); continue; }
            acc.write(ar.sw1());
            acc.write(ar.sw2());
            return acc.toByteArray();
        }
        return null;
    }

    private void setSummary(String s) { Bg.post(() -> { if (summary != null) summary.setText(s); }); }

    public void destroy() {
        stop = true;
        worker.shutdown();
    }
}
