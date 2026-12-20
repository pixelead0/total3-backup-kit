package com.clip.postest.posil;

/**
 * POSIL ids and constants (pure Java, no android.*). Source of truth:
 * diag_20261217/pos_re/POSIL_PROTOCOL_v2.md (sections 3-9).
 * PED / PIN / key-management ids are deliberately NOT listed: out of scope for this app.
 */
public final class PosilConst {
    private PosilConst() {}

    // ------------------------------------------------------------------ SP control (§5)
    public static final int REQ_GET_SP_STATUS = 1;      // void -> ints; allowed in every SP state
    public static final int REQ_SP_POWER = 2;           // ints [1,on] -> void. NEVER on=0 (see PosLink guard)
    public static final int REQ_SP_WAKE = 3;
    public static final int REQ_SCREEN_STATE = 4;       // ints [1,on] -> void
    public static final int REQ_SYS_GET_VERSION = 16;   // void -> GeneralRsp

    // ------------------------------------------------------------------ MSR (§9)
    public static final int REQ_MAGCARD_OPEN = 33;      // void -> VOID reply (judge by error)
    public static final int REQ_MAGCARD_CLOSE = 34;     // void -> GeneralRsp
    public static final int REQ_MAGCARD_GET_DATA = 35;  // void -> GeneralRsp (TLV tracks)

    // ------------------------------------------------------------------ printer (§6)
    public static final int REQ_PRINTER_CHECK = 48;     // byteArray(null) -> GeneralRsp
    public static final int REQ_PRINTER_SET_PARAM = 49; // byteArray(one TLV) -> GeneralRsp
    public static final int REQ_PRINTER_PRINT = 50;     // int total, int idx, byteArray chunk -> VOID
    public static final int REQ_PRINTER_CTRL_FEED = 51; // byteArray(TLV 0x45) -> GeneralRsp

    // ------------------------------------------------------------------ PICC (§7)
    public static final int REQ_PICC_OPEN = 64;         // void
    public static final int REQ_PICC_DETECT = 65;       // ints [1, mode]
    public static final int REQ_PICC_APDU = 66;         // byteArray C-APDU
    public static final int REQ_PICC_REMOVE = 67;       // ints [2, mode, channel]
    public static final int REQ_PICC_CLOSE = 68;        // void

    // ------------------------------------------------------------------ ICC (§8)
    public static final int REQ_ICC_DETECT = 96;        // void; code 0 = card present
    public static final int REQ_ICC_OPEN = 97;          // void; power-up, data = ATR
    public static final int REQ_ICC_APDU = 98;          // byteArray C-APDU
    public static final int REQ_ICC_CLOSE = 99;         // void; power-down
    public static final int REQ_ICC_SELECT_SLOT = 100;  // byteArray [slot][TLV...]

    // ------------------------------------------------------------------ unsolicited (§3)
    public static final int UNSOL_POSIL_CONNECTED = 4096;       // ints [1][version]
    public static final int UNSOL_SP_STATE_CHANGED = 4097;      // bare int state
    public static final int UNSOL_PED_PIN_BLOCK_RET = 4098;     // GeneralRsp (ignored)
    public static final int UNSOL_CMD_FAILED_BECAUSE_INPIN = 4099; // GeneralRsp
    public static final int UNSOL_KEYPAD_NEW_KEYEVENT = 4120;   // GeneralRsp (ignored)
    public static final int UNSOL_SP_SLEEP = 4121;              // void
    public static final int UNSOL_MAGCARD_STRIP_INFO = 4129;    // GeneralRsp (track TLVs) - SENSITIVE
    public static final int UNSOL_PRINTER_PRINT_RET = 4146;     // GeneralRsp
    public static final int UNSOL_TRANSMIT_RAW_DATA = 4351;     // byteArray
    public static final int UNSOL_SP_RESET_STATUS = 65532;      // GeneralRsp data[0]: 0 resetting, 1 back

    // ------------------------------------------------------------------ reply "error" field
    public static final int E_SUCCESS = 0, E_SP_NOT_AVAILABLE = 1, E_GENERIC_FAILURE = 2,
            E_REQUEST_NOT_SUPPORTED = 3, E_CANCELLED = 4;

    // ------------------------------------------------------------------ SP states (4097 payload)
    public static final int SP_OFF = 0, SP_UNAVAILABLE = 1, SP_NOT_READY = 2, SP_READY = 3, SP_ON = 4;

    public static String spStateName(int s) {
        switch (s) {
            case SP_OFF: return "OFF(0)";
            case SP_UNAVAILABLE: return "UNAVAILABLE(1)";
            case SP_NOT_READY: return "NOT_READY(2)";
            case SP_READY: return "READY(3)";
            case SP_ON: return "ON(4)";
            case -1: return "unknown";
            default: return "?(" + s + ")";
        }
    }

    public static String errorName(int e) {
        switch (e) {
            case E_SUCCESS: return "SUCCESS";
            case E_SP_NOT_AVAILABLE: return "SP_NOT_AVAILABLE";
            case E_GENERIC_FAILURE: return "GENERIC_FAILURE";
            case E_REQUEST_NOT_SUPPORTED: return "REQUEST_NOT_SUPPORTED";
            case E_CANCELLED: return "CANCELLED";
            default: return "?(" + e + ")";
        }
    }

    public static String reqName(int cmd) {
        switch (cmd) {
            case REQ_GET_SP_STATUS: return "GET_SP_STATUS";
            case REQ_SP_POWER: return "SP_POWER";
            case REQ_SP_WAKE: return "SP_WAKE";
            case REQ_SCREEN_STATE: return "SCREEN_STATE";
            case REQ_SYS_GET_VERSION: return "SYS_GET_VERSION";
            case REQ_MAGCARD_OPEN: return "MAGCARD_OPEN";
            case REQ_MAGCARD_CLOSE: return "MAGCARD_CLOSE";
            case REQ_MAGCARD_GET_DATA: return "MAGCARD_GET_DATA";
            case REQ_PRINTER_CHECK: return "PRINTER_CHECK";
            case REQ_PRINTER_SET_PARAM: return "PRINTER_SET_PARAM";
            case REQ_PRINTER_PRINT: return "PRINTER_PRINT";
            case REQ_PRINTER_CTRL_FEED: return "PRINTER_CTRL_FEED";
            case REQ_PICC_OPEN: return "PICCARD_OPEN";
            case REQ_PICC_DETECT: return "PICCARD_DETECT";
            case REQ_PICC_APDU: return "PICCARD_APDU";
            case REQ_PICC_REMOVE: return "PICCARD_REMOVE";
            case REQ_PICC_CLOSE: return "PICCARD_CLOSE";
            case REQ_ICC_DETECT: return "ICCARD_DETECT";
            case REQ_ICC_OPEN: return "ICCARD_OPEN";
            case REQ_ICC_APDU: return "ICCARD_APDU";
            case REQ_ICC_CLOSE: return "ICCARD_CLOSE";
            case REQ_ICC_SELECT_SLOT: return "ICCARD_SELECT_SLOT";
            default: return "CMD_" + cmd;
        }
    }

    /** True for messages whose payload may carry magstripe track data: never log their bytes. */
    public static boolean isSensitiveReq(int cmd) {
        return cmd == REQ_MAGCARD_OPEN || cmd == REQ_MAGCARD_CLOSE || cmd == REQ_MAGCARD_GET_DATA;
    }

    public static boolean isSensitiveUnsol(int id) {
        return id == UNSOL_MAGCARD_STRIP_INFO;
    }
}
