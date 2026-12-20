package com.clip.postest.posil;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/** ISO 7816-4 / EMV helpers (pure Java): SELECT by name, status words, FCI summary. */
public final class Apdu {
    private Apdu() {}

    public static final String PPSE = "2PAY.SYS.DDF01";    // contactless directory
    public static final String PSE = "1PAY.SYS.DDF01";     // contact directory

    /** SELECT by DF name, first occurrence: 00 A4 04 00 Lc name 00. */
    public static byte[] selectByName(String name) {
        byte[] n = name.getBytes(StandardCharsets.US_ASCII);
        byte[] a = new byte[5 + n.length + 1];
        a[0] = 0x00; a[1] = (byte) 0xA4; a[2] = 0x04; a[3] = 0x00; a[4] = (byte) n.length;
        System.arraycopy(n, 0, a, 5, n.length);
        a[a.length - 1] = 0x00;                            // Le
        return a;
    }

    public static byte[] getResponse(int le) { return new byte[]{0x00, (byte) 0xC0, 0x00, 0x00, (byte) le}; }

    /** SELECT by AID, first occurrence: 00 A4 04 00 Lc aid 00. */
    public static byte[] selectAid(byte[] aid) {
        byte[] a = new byte[5 + aid.length + 1];
        a[0] = 0x00; a[1] = (byte) 0xA4; a[2] = 0x04; a[3] = 0x00; a[4] = (byte) aid.length;
        System.arraycopy(aid, 0, a, 5, aid.length);
        a[a.length - 1] = 0x00;
        return a;
    }

    /**
     * Well-known public payment AIDs, tried when the card has no PSE (live: SELECT 1PAY.SYS.DDF01 -> 6A82).
     * SELECT only (no GPO / READ RECORD), so nothing beyond the FCI (label, priority, PDOL) is read.
     */
    public static final String[][] CANDIDATE_AIDS = {
            {"A0000000031010", "Visa credit/debit"},
            {"A0000000032010", "Visa Electron"},
            {"A0000000032020", "V PAY"},
            {"A0000000041010", "Mastercard"},
            {"A0000000043060", "Maestro"},
            {"A00000002501", "American Express"},
            {"A0000001523010", "Discover"},
            {"A0000000651010", "JCB"},
            {"A000000333010101", "UnionPay debit"},
            {"A000000333010102", "UnionPay credit"},
    };

    /** R-APDU split: body (may be empty) and SW1SW2 (-1 if the response is shorter than 2 bytes). */
    public static final class Resp {
        public final byte[] body;
        public final int sw;
        public Resp(byte[] r) {
            if (r == null || r.length < 2) { body = new byte[0]; sw = -1; return; }
            body = java.util.Arrays.copyOf(r, r.length - 2);
            sw = ((r[r.length - 2] & 0xff) << 8) | (r[r.length - 1] & 0xff);
        }
        public int sw1() { return (sw >> 8) & 0xff; }
        public int sw2() { return sw & 0xff; }
        public String swText() { return sw < 0 ? "(no SW)" : String.format("%04X %s", sw, swName(sw)); }
    }

    public static String swName(int sw) {
        if (sw == 0x9000) return "OK";
        int sw1 = (sw >> 8) & 0xff;
        if (sw1 == 0x61) return "more data (" + (sw & 0xff) + " bytes, GET RESPONSE)";
        if (sw1 == 0x6C) return "wrong Le, use " + (sw & 0xff);
        switch (sw) {
            case 0x6283: return "selected file invalidated / app blocked";
            case 0x6700: return "wrong length";
            case 0x6982: return "security status not satisfied";
            case 0x6985: return "conditions of use not satisfied";
            case 0x6A81: return "function not supported / card blocked";
            case 0x6A82: return "file or application not found";
            case 0x6A86: return "incorrect P1/P2";
            case 0x6D00: return "INS not supported";
            case 0x6E00: return "CLA not supported";
            default: return "";
        }
    }

    /**
     * Summarises an EMV FCI (SELECT PSE/PPSE response): DF name (84), AIDs (4F), labels (50),
     * priority (87), SFI (88). These are directory data, not cardholder data.
     */
    public static List<String> fciSummary(byte[] body) {
        final List<String> out = new ArrayList<>();
        if (body == null || body.length == 0) return out;
        Tlv.walkBer(body, 0, body.length, (tag, b, off, len) -> {
            switch (tag) {
                case 0x84: out.add("DF name: " + printable(b, off, len)); break;
                case 0x4F: out.add("AID: " + PosilCodec.hex(b, off, len)); break;
                case 0x50: out.add("  label: " + printable(b, off, len)); break;
                case 0x87: if (len == 1) out.add("  priority: " + (b[off] & 0xff)); break;
                case 0x9F12: out.add("  preferred name: " + printable(b, off, len)); break;
                case 0x88: if (len == 1) out.add("SFI of directory EF: " + (b[off] & 0xff)); break;
                default: break;
            }
        });
        return out;
    }

    private static String printable(byte[] b, int off, int len) {
        StringBuilder s = new StringBuilder();
        for (int i = off; i < off + len; i++) {
            int c = b[i] & 0xff;
            s.append(c >= 0x20 && c < 0x7f ? (char) c : '.');
        }
        return s.toString();
    }
}
