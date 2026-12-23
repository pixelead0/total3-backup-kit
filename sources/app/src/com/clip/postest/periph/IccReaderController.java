package com.clip.postest.periph;

import android.app.Activity;
import android.content.Context;
import android.view.View;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.clip.postest.posil.Apdu;
import com.clip.postest.posil.IccProto;
import com.clip.postest.posil.PosLink;
import com.clip.postest.posil.PosilCodec;
import com.clip.postest.util.Bg;
import com.clip.postest.util.LogView;
import com.clip.postest.util.Ui;
import com.clip.postest.util.ToolPanel;
import com.clip.postest.util.I18n;

import java.io.ByteArrayOutputStream;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Contact chip (ICC) over POSIL via posrelay (v2 doc §8):
 *   ICCARD_SELECT_SLOT [0] (+ optional 0x41/0x42 TLVs) -> ICCARD_DETECT (code 0 = present)
 *   -> ICCARD_OPEN (ATR) -> ICCARD_APDU SELECT PSE (1PAY.SYS.DDF01); if not 9000 (live: 6A82, card has no
 *   PSE) also SELECT 2PAY.SYS.DDF01 and a list of public payment AIDs (SELECT only) -> ICCARD_CLOSE.
 * SCREEN_STATE[1,1] is sent at session start and kept alive every 20 s (PosLink.beginSession).
 * SAM probe: SELECT_SLOT n + DETECT only, for n = 1..SAM_PROBE_MAX (read-only: no power-up, no APDU).
 */
public class IccReaderController {
    private static final String TAG = "IccCtl";
    private static final long DETECT_WINDOW_MS = 20000;

    private final Activity act;
    private final PosLink link = PosLink.get();
    private final Bg.Worker worker = new Bg.Worker("icc");
    private volatile boolean stop;
    private LogView log;
    private TextView summary;
    private CheckBox explicitParams;

    public IccReaderController(Activity a) { this.act = a; }

    public View createView(Context ctx) {
        ToolPanel p = new ToolPanel(ctx, "chip",
                I18n.t("Chip", "Chip"),
                I18n.t("Ranura de tarjetas con chip (lado del cliente).", "Chip card slot (customer side)."),
                I18n.t("Inserta la tarjeta con el chip hacia arriba y pulsa \"Leer chip\".", "Insert the card chip side up and press \"Read chip\"."));
        summary = Ui.summary(ctx);
        summary.setText("");
        p.detail(summary);
        p.mainRow(Ui.primary(ctx, I18n.t("Leer chip", "Read chip"), v -> run(this::readChip)),
                Ui.button(ctx, I18n.t("Detener", "Stop"), v -> { stop = true; log.log("stop requested"); }));
        explicitParams = Ui.check(ctx, I18n.t("Parámetros explícitos de ranura: 9600 baudios, 5 V (apagado = valores del fabricante)",
                "Explicit slot parameters: 9600 baud, 5 V (off = OEM default)"), false);
        p.advanced(explicitParams,
                Ui.button(ctx, I18n.t("Buscar módulos SAM (ranuras 1..", "Probe SAM slots (1..") + IccProto.SAM_PROBE_MAX
                        + I18n.t(", solo detectar)", ", detect only)"), v -> run(this::probeSams)));
        log = new LogView(ctx, TAG);
        p.logSection(log.view(), log::clear);
        return p.view();
    }

    /** Guided test entry: read the chip in slot 0. */
    public void startRead() { run(this::readChip); }

    private void run(Runnable r) {
        stop = false;
        if (!worker.tryRun(() -> {
            try { r.run(); } catch (Throwable t) { log.log("ERR " + t); }
        })) log.log("busy - Stop first");
    }

    private byte[] slot0Payload() {
        return explicitParams.isChecked()
                ? IccProto.selectSlot(IccProto.SLOT_CUSTOMER, IccProto.BAUD_9600, IccProto.VOLT_5V)
                : IccProto.selectSlot(IccProto.SLOT_CUSTOMER);
    }

    private void readChip() {
        com.clip.postest.util.Help.say("Inserte la tarjeta", "Insert your card", "En la ranura, con el chip hacia arriba.", "In the slot, chip side up.", com.clip.postest.util.Theme.ACCENT);
        boolean selected = false;
        try {
            log.log("SCREEN_STATE[1,1] -> " + link.beginSession(TAG));
            byte[] sel = slot0Payload();
            PosilCodec.Rsp s = link.iccSelectSlot(sel);
            log.log("ICCARD_SELECT_SLOT [" + PosilCodec.hex(sel) + "] -> " + s.summary());
            if (!s.ok()) { setSummary("SELECT_SLOT failed: " + s.summary()); com.clip.postest.util.Results.outcome("chip", com.clip.postest.util.Results.Kind.FAIL, "No se pudo activar la ranura del chip.", "Could not select the chip slot."); return; }
            selected = true;

            setSummary("waiting for a card in slot 0 ...");
            boolean present = false;
            Set<String> seen = new HashSet<>();
            long end = System.currentTimeMillis() + DETECT_WINDOW_MS;
            while (!stop && System.currentTimeMillis() < end) {
                PosilCodec.Rsp d = link.iccDetect();
                if (d.ok()) { present = true; log.log("ICCARD_DETECT -> card present"); break; }
                if (seen.add(d.error + ":" + d.code)) log.log("ICCARD_DETECT -> " + d.summary() + " (not present)  [shown once per distinct result]");
                Thread.sleep(300);
            }
            if (!present) {
                setSummary(stop ? "stopped" : "no card in slot 0 within " + DETECT_WINDOW_MS / 1000 + " s");
                if (!stop) com.clip.postest.util.Results.outcome("chip", com.clip.postest.util.Results.Kind.FAIL, "No se detectó ninguna tarjeta en la ranura en 30 s. Insértala con el chip hacia arriba.", "No card detected in the slot in 30 s. Insert it chip side up.");
                return;
            }

            PosilCodec.Rsp o = link.iccOpen();
            if (!o.ok() || o.data == null || o.data.length == 0) {
                log.log("ICCARD_OPEN (power-up) -> " + o.summary());
                setSummary("power-up failed: " + o.summary());
                com.clip.postest.util.Results.outcome("chip", com.clip.postest.util.Results.Kind.FAIL, "La tarjeta está, pero el chip no respondió al encenderse.", "A card is there, but the chip did not answer at power-up.");
                return;
            }
            String atr = PosilCodec.hex(o.data);
            String atrInfo = IccProto.describeAtr(o.data);
            log.log("ICCARD_OPEN -> ATR " + atr);
            log.log("  " + atrInfo);

            StringBuilder sum = new StringBuilder("ATR ").append(atr).append('\n').append(atrInfo);
            // 1) PSE (contact directory). Live: many cards answer 6A82 (no PSE) ...
            Apdu.Resp pse = select(Apdu.selectByName(Apdu.PSE), "SELECT " + Apdu.PSE, sum);
            if (pse == null || pse.sw != 0x9000) {
                // 2) ... so also try the PPSE name on the contact interface, then 3) known AIDs (SELECT only)
                Apdu.Resp ppse = select(Apdu.selectByName(Apdu.PPSE), "SELECT " + Apdu.PPSE + " (contact)", sum);
                if (ppse == null || ppse.sw != 0x9000) {
                    int found = 0;
                    for (String[] cand : Apdu.CANDIDATE_AIDS) {
                        if (stop) break;
                        byte[] aid = PosilCodec.unhex(cand[0]);
                        byte[] rapdu = transceive(Apdu.selectAid(aid));
                        if (rapdu == null) { log.log("AID " + cand[0] + " (" + cand[1] + "): no response"); continue; }
                        Apdu.Resp ar = new Apdu.Resp(rapdu);
                        if (ar.sw == 0x9000) {
                            found++;
                            log.log("AID " + cand[0] + " (" + cand[1] + "): SW " + ar.swText() + "  FCI " + ar.body.length + " B = " + PosilCodec.hex(ar.body));
                            List<String> fci = Apdu.fciSummary(ar.body);
                            for (String f : fci) log.log("       " + f);
                            sum.append("\nAID ").append(cand[0]).append(" (").append(cand[1]).append(") 9000")
                                    .append(fci.isEmpty() ? "" : "  " + String.join(" | ", fci).trim());
                        } else {
                            log.log("AID " + cand[0] + " (" + cand[1] + "): SW " + ar.swText());
                        }
                    }
                    sum.append("\ncandidate AIDs answering 9000: ").append(found).append('/').append(Apdu.CANDIDATE_AIDS.length);
                }
            }
            setSummary(sum.toString());
            com.clip.postest.util.Results.outcome("chip", com.clip.postest.util.Results.Kind.OK, "Chip leído: respondió al encenderse (ATR) y a las consultas.", "Chip read: it answered at power-up (ATR) and to queries.");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (Exception e) {
            log.log("ERR " + e.getMessage());
            setSummary("error: " + e.getMessage());
            com.clip.postest.util.Results.outcome("chip", com.clip.postest.util.Results.Kind.FAIL, "Error al leer el chip.", "Error reading the chip.");
        } finally {
            if (selected) {
                try { log.log("ICCARD_CLOSE (power-down) -> " + link.iccClose().summary()); }
                catch (Exception e) { log.log("ICCARD_CLOSE ERR " + e.getMessage()); }
            }
            link.endSession(TAG);
        }
    }

    /** Sends a SELECT, logs SW + full response + FCI summary, appends a summary line. null if no R-APDU. */
    private Apdu.Resp select(byte[] apdu, String what, StringBuilder sum) throws Exception {
        log.log("APDU > " + PosilCodec.hex(apdu) + "  (" + what + ")");
        byte[] rapdu = transceive(apdu);
        if (rapdu == null) { sum.append('\n').append(what).append(": no response"); return null; }
        Apdu.Resp ar = new Apdu.Resp(rapdu);
        log.log("APDU < SW1 SW2 = " + ar.swText());
        log.log("       response (" + ar.body.length + " B) = " + PosilCodec.hex(ar.body));
        List<String> fci = Apdu.fciSummary(ar.body);
        for (String f : fci) log.log("       " + f);
        sum.append('\n').append(what).append(": SW ").append(ar.swText());
        for (String f : fci) sum.append('\n').append("  ").append(f.trim());
        return ar;
    }

    /**
     * APDU with host-side GET RESPONSE (OEM MANUAL_BY_SDK rule): 61xx -> 00 C0 00 00 xx, 6Cxx -> resend
     * with Le = xx. With the OEM default (SP auto GET RESPONSE) these SWs simply never appear.
     */
    private byte[] transceive(byte[] capdu) throws Exception {
        ByteArrayOutputStream acc = new ByteArrayOutputStream();
        byte[] cmd = capdu;
        for (int i = 0; i < 8; i++) {
            PosilCodec.Rsp r = link.iccApdu(cmd);
            if (!r.ok() || r.data == null || r.data.length < 2) {
                log.log("ICCARD_APDU -> " + r.summary());
                return null;
            }
            Apdu.Resp ar = new Apdu.Resp(r.data);
            acc.write(ar.body, 0, ar.body.length);
            if (ar.sw1() == 0x61) { log.log("  SW 61" + String.format("%02X", ar.sw2()) + " -> GET RESPONSE"); cmd = Apdu.getResponse(ar.sw2()); continue; }
            if (ar.sw1() == 0x6C) { log.log("  SW 6C -> resend with Le"); cmd = Arrays.copyOf(capdu, capdu.length); cmd[cmd.length - 1] = (byte) ar.sw2(); acc.reset(); continue; }
            acc.write(ar.sw1());
            acc.write(ar.sw2());
            return acc.toByteArray();
        }
        return null;
    }

    /** Read-only SAM probe: SELECT_SLOT n + DETECT for n = 1..N, then re-select slot 0. No OPEN, no APDU. */
    private void probeSams() {
        StringBuilder sum = new StringBuilder("SAM probe (SELECT_SLOT + DETECT only):");
        try {
            log.log("SCREEN_STATE[1,1] -> " + link.beginSession(TAG));
            for (int slot = 1; slot <= IccProto.SAM_PROBE_MAX && !stop; slot++) {
                PosilCodec.Rsp s = link.iccSelectSlot(IccProto.selectSlot(slot));
                String line;
                if (!s.ok()) {
                    line = "slot " + slot + ": SELECT_SLOT -> " + s.summary() + " (slot not available?)";
                } else {
                    PosilCodec.Rsp d = link.iccDetect();
                    line = "slot " + slot + ": " + (d.ok() ? "card PRESENT" : "empty / no card (" + d.summary() + ")");
                }
                log.log(line);
                sum.append("\n").append(line);
            }
        } catch (Exception e) {
            log.log("SAM probe ERR " + e.getMessage());
            sum.append("\nERR ").append(e.getMessage());
        } finally {
            try {
                PosilCodec.Rsp back = link.iccSelectSlot(IccProto.selectSlot(IccProto.SLOT_CUSTOMER));
                log.log("re-select slot 0 -> " + back.summary());
            } catch (Exception e) { log.log("re-select slot 0 ERR " + e.getMessage()); }
            link.endSession(TAG);
        }
        setSummary(sum.toString());
    }

    private void setSummary(String s) { Bg.post(() -> { if (summary != null) summary.setText(s); }); }

    public void destroy() {
        stop = true;
        worker.shutdown();
    }
}
