package com.clip.postest.posil;

import java.util.Arrays;

/**
 * Contactless (PICC) helpers, pure Java (v2 doc §7, corrected from the OEM
 * PosPiccCardReaderImpl.detect() in pos_re/jadx_badcode).
 *
 * Live-verified sequence (K1352, 2026-12-17): [relay: nfc_mode=1] -> SCREEN_STATE[1,1] -> PICCARD_CLOSE (reset)
 * -> PICCARD_OPEN -> PICCARD_DETECT [1, 0] about once a second (0xF319 = no card) -> APDU -> REMOVE [2,'R',0]
 * (0xF37A = card already gone, non-fatal) -> PICCARD_CLOSE.
 *
 * DETECT reply data (OEM parse; live example 43 B = 41 00 07 UID7 20 00 00 41 02 ATQA 42 02 xx SAK 43 14 ATS20):
 *   data[0]          card type
 *   data[1]          logical channel (used as PICCARD_REMOVE channel)
 *   data[2]          UID length L
 *   data[3..3+L)     UID
 *   data[3+L..6+L)   3 bytes, not interpreted by the OEM
 *   data[6+L..]      attribute = PosTlv list: 0x41 ATQA, 0x42 (last byte = SAK, PosMifareCardReaderImpl), 0x43 ATS
 * Note data[0..2] = 41 00 07 also reads as "tag 0x41, BE16 length 7"; for type 'A' / channel 0 both views agree,
 * we follow the positional OEM code (PosPiccCardReaderImpl.detect).
 * v1/v2-doc layout ("UID + 2 bytes attribute") is kept as a fallback if the structured parse fails.
 */
public final class PiccProto {
    private PiccProto() {}

    // DETECT modes accepted by the OEM detect(String): "0", "1", "A", "B", "10".."13", "20".."23".
    public static final int MODE_ISO14443 = 0, MODE_EMV = 1, MODE_TYPE_A = 'A', MODE_TYPE_B = 'B';
    /** Mode verified live on the K1352 (DETECT ints [1, 0]). */
    public static final int DEFAULT_MODE = MODE_ISO14443;
    /** "All modes" fallback: live-verified 0 first, then EMV 1 (OEM kernel), 'A', 'B'. */
    public static final int[] AUTO_MODES = {MODE_ISO14443, MODE_EMV, MODE_TYPE_A, MODE_TYPE_B};
    public static final long DETECT_POLL_MS = 1000;      // live: about once a second

    // REMOVE modes (POICardManager); OEM default when unspecified = 'H'; live test used 'R' (82)
    public static final int REMOVE_EMV = 'E', REMOVE_HALT = 'H', REMOVE_REMOVE = 'R', REMOVE_STOP = 'S';
    public static final int DEFAULT_REMOVE = REMOVE_REMOVE;

    /** DETECT code while no card is in the field (live). */
    public static final int CODE_NO_CARD = 0xF319;       // 62233
    /** REMOVE code when the card has already left the field (live, non-fatal). */
    public static final int CODE_ALREADY_REMOVED = 0xF37A;

    /** DETECT code: more than one card in the field (EmvKernelHandle treats it as "multi card"). */
    public static final int CODE_MULTI_CARD = 62332; // 0xF37C

    public static String modeName(int m) {
        switch (m) {
            case MODE_ISO14443: return "0 (ISO14443)";
            case MODE_EMV: return "1 (EMV)";
            case MODE_TYPE_A: return "'A' (Type A)";
            case MODE_TYPE_B: return "'B' (Type B)";
            default: return String.valueOf(m);
        }
    }

    public static String codeName(int code) {
        if (code == 0) return "card found";
        if (code == CODE_MULTI_CARD) return "multiple cards (0xF37C)";
        if (code == CODE_NO_CARD) return "no card (0xF319)";
        if (code == CODE_ALREADY_REMOVED) return "card already removed (0xF37A, non-fatal)";
        if (code == -1) return "(no GeneralRsp)";
        return "code 0x" + Integer.toHexString(code);
    }

    public static final class CardInfo {
        public boolean structured;       // OEM layout parsed
        public int type = -1, channel = 0;
        public byte[] uid = new byte[0];
        public byte[] mid = new byte[0]; // the 3 uninterpreted bytes
        public byte[] attr = new byte[0];
        public int sak = -1;
        public byte[] atqa, sakRaw, ats;  // attribute TLVs 0x41 / 0x42 / 0x43 (null if absent)

        public String typeText() {
            if (type < 0) return "unknown";
            String c = (type >= 0x20 && type < 0x7f) ? " '" + (char) type + "'" : "";
            return "0x" + String.format("%02X", type) + c;
        }

        /** Card family from SAK (ISO 14443-3 / NXP AN10833). */
        public String sakText() {
            if (sak < 0) return "n/a";
            String f;
            if ((sak & 0x20) != 0) f = "ISO 14443-4 (EMV / DESFire / smart card)";
            else if ((sak & 0x08) != 0) f = "MIFARE Classic family";
            else if (sak == 0x00) f = "Type 2 (Ultralight / NTAG)";
            else f = "other";
            return String.format("0x%02X %s", sak, f);
        }
    }

    public static CardInfo parseDetect(byte[] d) {
        CardInfo ci = new CardInfo();
        if (d == null || d.length == 0) return ci;
        if (d.length >= 3) {
            int l = d[2] & 0xff;
            if (l >= 4 && l <= 10 && 3 + l <= d.length) {
                ci.structured = true;
                ci.type = d[0] & 0xff;
                ci.channel = d[1] & 0xff;
                ci.uid = Arrays.copyOfRange(d, 3, 3 + l);
                ci.mid = Arrays.copyOfRange(d, 3 + l, Math.min(d.length, 6 + l));
                ci.attr = 6 + l <= d.length ? Arrays.copyOfRange(d, 6 + l, d.length) : new byte[0];
                for (Tlv.Item t : Tlv.parse(ci.attr)) {
                    byte[] v = Arrays.copyOfRange(ci.attr, t.off, t.off + t.len);
                    if (t.tag == 0x41 && ci.atqa == null) ci.atqa = v;
                    else if (t.tag == 0x42 && ci.sakRaw == null) { ci.sakRaw = v; if (t.len > 0) ci.sak = v[t.len - 1] & 0xff; }
                    else if (t.tag == 0x43 && ci.ats == null) ci.ats = v;
                }
                return ci;
            }
        }
        // v1 fallback: UID = data[0..n-2], last 2 bytes = attribute
        if (d.length >= 2) {
            ci.uid = Arrays.copyOfRange(d, 0, d.length - 2);
            ci.attr = Arrays.copyOfRange(d, d.length - 2, d.length);
        } else {
            ci.uid = d.clone();
        }
        return ci;
    }
}
