package com.clip.postest.posil;

import static com.clip.postest.posil.PosilConst.*;

/**
 * What this app is allowed to send (pure Java, host-tested). Enforced by PosLink.request() before
 * anything reaches the socket:
 *   - only the listed commands (no PED / PIN / key / raw-transmit ids exist in the app at all);
 *   - SP_POWER only as exactly ints [1, on != 0]: SP_POWER(0) marks the SP OFF in posild and is never sent.
 */
public final class RequestPolicy {
    private RequestPolicy() {}

    private static final int[] ALLOWED = {
            REQ_GET_SP_STATUS, REQ_SP_POWER, REQ_SCREEN_STATE, REQ_SYS_GET_VERSION,
            REQ_MAGCARD_OPEN, REQ_MAGCARD_CLOSE, REQ_MAGCARD_GET_DATA,
            REQ_PRINTER_CHECK, REQ_PRINTER_SET_PARAM, REQ_PRINTER_PRINT, REQ_PRINTER_CTRL_FEED,
            REQ_PICC_OPEN, REQ_PICC_DETECT, REQ_PICC_APDU, REQ_PICC_REMOVE, REQ_PICC_CLOSE,
            REQ_ICC_DETECT, REQ_ICC_OPEN, REQ_ICC_APDU, REQ_ICC_CLOSE, REQ_ICC_SELECT_SLOT};

    /** Returns null if the request may be sent, else the reason it is refused. */
    public static String refusal(int cmd, PosilCodec.Out args) {
        boolean listed = false;
        for (int a : ALLOWED) if (a == cmd) { listed = true; break; }
        if (!listed) return "command " + cmd + " is not on this app's allowlist";
        if (cmd == REQ_SP_POWER) {
            byte[] a = args == null ? new byte[0] : args.toByteArray();
            if (a.length != 8 || le32(a, 0) != 1 || le32(a, 4) == 0)
                return "SP_POWER(0) / malformed SP_POWER is never sent by this app (it marks the SP OFF in posild)";
        }
        return null;
    }

    private static int le32(byte[] b, int o) {
        return (b[o] & 0xff) | ((b[o + 1] & 0xff) << 8) | ((b[o + 2] & 0xff) << 16) | ((b[o + 3] & 0xff) << 24);
    }
}
