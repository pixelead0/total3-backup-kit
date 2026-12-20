package com.clip.postest.posil;

/** Contact chip (ICC) + SAM helpers, pure Java (v2 doc §8). */
public final class IccProto {
    private IccProto() {}

    public static final int SLOT_CUSTOMER = 0;          // EMV contact slot; 1..N = SAM/PSAM
    public static final int SAM_PROBE_MAX = 4;          // physical SAM count unknown [L]; OEM software allows 10

    public static final int TAG_BAUD = 0x41, TAG_VOLTAGE = 0x42, TAG_WTX = 0x43;
    public static final int BAUD_9600 = 17, BAUD_19200 = 18, BAUD_38400 = 19;
    public static final int VOLT_5V = 0, VOLT_1V8 = 1, VOLT_3V = 2;

    /** OEM default SELECT_SLOT payload: just the slot byte (PosIccCardReader.open() -> {0x00}). */
    public static byte[] selectSlot(int slot) { return new byte[]{(byte) slot}; }

    /** SELECT_SLOT payload with explicit EMV-style parameters: slot, 0x41 baud, 0x42 voltage. */
    public static byte[] selectSlot(int slot, int baudCode, int voltCode) {
        return Tlv.concat(new byte[]{(byte) slot},
                Tlv.build(TAG_BAUD, new byte[]{(byte) baudCode}),
                Tlv.build(TAG_VOLTAGE, new byte[]{(byte) voltCode}));
    }

    /** Minimal ATR decode (ISO 7816-3): convention, offered protocols, historical bytes. */
    public static String describeAtr(byte[] atr) {
        if (atr == null || atr.length < 2) return "ATR too short";
        StringBuilder s = new StringBuilder();
        int ts = atr[0] & 0xff;
        s.append(ts == 0x3B ? "direct convention" : ts == 0x3F ? "inverse convention" : String.format("TS=%02X?", ts));
        int t0 = atr[1] & 0xff;
        int k = t0 & 0x0F;
        int y = t0 >> 4, i = 2;
        StringBuilder protos = new StringBuilder();
        boolean first = true;
        int guard = 0;
        while (guard++ < 8) {
            if ((y & 1) != 0) i++;          // TAi
            if ((y & 2) != 0) i++;          // TBi
            if ((y & 4) != 0) i++;          // TCi
            if ((y & 8) != 0) {             // TDi
                if (i >= atr.length) break;
                int td = atr[i++] & 0xff;
                protos.append(first ? "" : ",").append("T=").append(td & 0x0F);
                first = false;
                y = td >> 4;
            } else break;
        }
        s.append(", protocols ").append(protos.length() == 0 ? "T=0 (implicit)" : protos.toString());
        s.append(", ").append(k).append(" historical byte(s)");
        if (i + k <= atr.length && k > 0) s.append(" [").append(PosilCodec.hex(atr, i, k)).append(']');
        return s.toString();
    }
}
