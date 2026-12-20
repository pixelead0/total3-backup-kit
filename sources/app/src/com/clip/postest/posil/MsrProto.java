package com.clip.postest.posil;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/**
 * Magstripe helpers (v2 doc §9), pure Java. Data = PosTlv list, tag = track number (1/2/3),
 * value = track characters (plain-text mode).
 *
 * PRIVACY CONTRACT: this class is the only place that looks at raw track bytes. It returns a
 * {@link Summary} that holds ONLY lengths, the format code, the masked PAN (first 6 + last 4) and
 * a Luhn flag. Cardholder name, expiry date, service code and discretionary data are never copied
 * out, never turned into a String, and the input buffer is wiped by {@link #summarize(byte[], boolean)}.
 */
public final class MsrProto {
    private MsrProto() {}

    /** MAGCARD_GET_DATA code while nothing has been swiped (live-verified on the K1352). */
    public static final int CODE_NO_SWIPE = 0xFD43;

    public static String codeName(int code) {
        if (code == 0) return "data";
        if (code == CODE_NO_SWIPE) return "no swipe yet (0xFD43)";
        if (code == -1) return "(no GeneralRsp)";
        return "code 0x" + Integer.toHexString(code);
    }

    /** Lengths of tracks 1..3 (index 1..3), -1 if the tag is absent. Never looks at the content. */
    public static int[] trackLengths(byte[] data) {
        int[] l = {-1, -1, -1, -1};
        for (Tlv.Item it : Tlv.parse(data)) if (it.tag >= 1 && it.tag <= 3 && l[it.tag] < 0) l[it.tag] = it.len;
        return l;
    }

    /**
     * True only if at least one of tracks 1..3 is non-empty. Live: GET_DATA can return code 0 with three
     * EMPTY tracks, and a ~40-byte 4129 status/echo arrives right after MAGCARD_OPEN: neither is a swipe.
     */
    public static boolean hasTrackData(byte[] data) {
        int[] l = trackLengths(data);
        return l[1] > 0 || l[2] > 0 || l[3] > 0;
    }

    /** Log-safe structure: TLV tags and lengths only (e.g. "TLV 1:76 2:33 3:0"), never content. */
    public static String layout(byte[] data) {
        if (data == null) return "null";
        List<Tlv.Item> items = Tlv.parse(data);
        if (items.isEmpty()) return "not TLV (" + data.length + " B)";
        StringBuilder s = new StringBuilder("TLV");
        int end = 0;
        for (Tlv.Item it : items) {
            s.append(' ');
            if (it.tag >= 1 && it.tag <= 3) s.append(it.tag); else s.append("0x").append(Integer.toHexString(it.tag));
            s.append(':').append(it.len);
            end = it.off + it.len;
        }
        if (end < data.length) s.append(" +").append(data.length - end).append(" B unparsed");
        return s.toString();
    }

    public static final class TrackInfo {
        public int track;            // 1..3
        public int length;           // bytes received
        public boolean ascii;        // all printable ASCII
        public char format;          // track 1 format code ('B'), else 0
        public String maskedPan;     // null if no PAN found
        public int panDigits;        // 0 if no PAN
        public boolean luhnOk;
        public boolean hasNameField; // track 1 had a name field (not shown)
        public boolean hasExpiryField; // a field separator followed by data (expiry/service code, not shown)

        public String line() {
            StringBuilder s = new StringBuilder("T").append(track).append(": ").append(length).append(" bytes");
            if (length == 0) return s.toString();
            s.append(ascii ? ", ASCII" : ", non-ASCII (not parsed)");
            if (format != 0) s.append(", format ").append(format);
            if (maskedPan != null) {
                s.append(", PAN ").append(maskedPan).append(" (").append(panDigits).append(" digits, Luhn ")
                        .append(luhnOk ? "ok" : "FAIL").append(')');
            } else if (ascii && track != 3) {
                s.append(", no PAN found");
            }
            if (hasNameField) s.append(", name: present (hidden)");
            if (hasExpiryField) s.append(", expiry/service code: present (hidden)");
            return s.toString();
        }
    }

    public static final class Summary {
        public final List<TrackInfo> tracks = new ArrayList<>();
        public int totalLen;
        public Boolean panMatchT1T2;  // null if not both present

        public List<String> lines() {
            List<String> l = new ArrayList<>();
            for (TrackInfo t : tracks) l.add(t.line());
            if (panMatchT1T2 != null) l.add("T1/T2 PAN match: " + (panMatchT1T2 ? "yes" : "NO"));
            return l;
        }

        public boolean anyTrack() {
            for (TrackInfo t : tracks) if (t.length > 0) return true;
            return false;
        }

        /** Log-safe: lengths only. */
        public String lengthsOnly() {
            StringBuilder s = new StringBuilder("total=").append(totalLen);
            for (TrackInfo t : tracks) s.append(" T").append(t.track).append('=').append(t.length);
            return s.toString();
        }
    }

    /**
     * Parses track TLVs and returns a privacy-safe summary. If {@code wipe} is true the input array is
     * zeroed afterwards.
     */
    public static Summary summarize(byte[] data, boolean wipe) {
        Summary sum = new Summary();
        if (data == null) return sum;
        sum.totalLen = data.length;
        char[] pan1 = null, pan2 = null;
        try {
            for (int n = 1; n <= 3; n++) {
                TrackInfo ti = new TrackInfo();
                ti.track = n;
                for (Tlv.Item it : Tlv.parse(data)) {
                    if (it.tag != n) continue;
                    ti.length = it.len;
                    ti.ascii = isAscii(data, it.off, it.len);
                    if (ti.ascii && n == 1) pan1 = parseTrack1(data, it.off, it.len, ti);
                    else if (ti.ascii && n == 2) pan2 = parseTrack2(data, it.off, it.len, ti);
                    break;
                }
                sum.tracks.add(ti);
            }
            if (pan1 != null && pan2 != null) sum.panMatchT1T2 = Arrays.equals(pan1, pan2);
        } finally {
            if (pan1 != null) Arrays.fill(pan1, '\0');
            if (pan2 != null) Arrays.fill(pan2, '\0');
            if (wipe) Arrays.fill(data, (byte) 0);
        }
        return sum;
    }

    /** Track 1 (IATA): [%] 'B' PAN '^' NAME '^' YYMM SSS DD... [?]. Returns PAN digits (caller wipes). */
    static char[] parseTrack1(byte[] b, int off, int len, TrackInfo ti) {
        int i = off, end = off + len;
        if (i < end && b[i] == '%') i++;
        if (i >= end) return null;
        ti.format = (char) b[i];
        if (ti.format != 'B' && ti.format != 'b') return null;
        i++;
        int caret = indexOf(b, i, end, (byte) '^');
        if (caret < 0) return null;
        char[] pan = digits(b, i, caret);
        int caret2 = indexOf(b, caret + 1, end, (byte) '^');
        ti.hasNameField = caret2 > caret + 1;
        ti.hasExpiryField = caret2 >= 0 && caret2 + 1 < end;
        return fillPan(pan, ti);
    }

    /** Track 2 (ABA): [;] PAN ('=' | 'D') YYMM SSS DD... [?]. Returns PAN digits (caller wipes). */
    static char[] parseTrack2(byte[] b, int off, int len, TrackInfo ti) {
        int i = off, end = off + len;
        if (i < end && b[i] == ';') i++;
        int sep = indexOf(b, i, end, (byte) '=');
        if (sep < 0) sep = indexOf(b, i, end, (byte) 'D');
        if (sep < 0) return null;
        char[] pan = digits(b, i, sep);
        ti.hasExpiryField = sep + 1 < end;
        return fillPan(pan, ti);
    }

    private static char[] fillPan(char[] pan, TrackInfo ti) {
        if (pan == null || pan.length < 8 || pan.length > 19) {
            if (pan != null) Arrays.fill(pan, '\0');
            return null;
        }
        ti.panDigits = pan.length;
        ti.maskedPan = mask(pan);
        ti.luhnOk = luhn(pan);
        return pan;
    }

    /** First 6 + last 4 for PANs of 13+ digits; shorter PANs show only the last 4. */
    public static String mask(char[] pan) {
        int n = pan.length;
        StringBuilder s = new StringBuilder(n);
        int head = n >= 13 ? 6 : 0, tail = Math.min(4, n);
        for (int i = 0; i < n; i++) s.append(i < head || i >= n - tail ? pan[i] : '*');
        return s.toString();
    }

    public static boolean luhn(char[] pan) {
        int sum = 0;
        boolean dbl = false;
        for (int i = pan.length - 1; i >= 0; i--) {
            int d = pan[i] - '0';
            if (d < 0 || d > 9) return false;
            if (dbl) { d *= 2; if (d > 9) d -= 9; }
            sum += d;
            dbl = !dbl;
        }
        return sum % 10 == 0;
    }

    /** Digits only (spaces skipped); null if any other character appears. */
    private static char[] digits(byte[] b, int from, int to) {
        char[] tmp = new char[Math.max(0, to - from)];
        int n = 0;
        for (int i = from; i < to; i++) {
            int c = b[i] & 0xff;
            if (c == ' ') continue;
            if (c < '0' || c > '9') { Arrays.fill(tmp, '\0'); return null; }
            tmp[n++] = (char) c;
        }
        char[] r = Arrays.copyOf(tmp, n);
        Arrays.fill(tmp, '\0');
        return r;
    }

    private static int indexOf(byte[] b, int from, int to, byte v) {
        for (int i = from; i < to; i++) if (b[i] == v) return i;
        return -1;
    }

    private static boolean isAscii(byte[] b, int off, int len) {
        for (int i = off; i < off + len; i++) {
            int c = b[i] & 0xff;
            if (c < 0x20 || c > 0x7e) return false;
        }
        return len > 0;
    }
}
