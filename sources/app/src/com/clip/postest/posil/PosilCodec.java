package com.clip.postest.posil;

import java.io.IOException;
import java.io.InputStream;
import java.util.Arrays;

/**
 * POSIL wire codec, pure Java (no android.*) so it can be unit-tested on the host.
 *
 * Frame (both directions): [uint32 big-endian length][payload], 0 < length <= 8192.
 * Payload = android.os.Parcel bytes. We encode them by hand; the layout is exactly what
 * Parcel.marshall() produces (AOSP Parcel.cpp, 32-bit little-endian):
 *   writeInt(v)        -> 4 bytes LE
 *   writeLong(v)       -> 8 bytes LE
 *   writeByteArray(b)  -> int32 len, then len bytes zero-padded to a multiple of 4; null -> int32 -1
 *
 * Request:      int ((cmd & 0x0FFFFFFF) | spId<<28), int serial, args...    (spId is always 0)
 * Solicited:    int 0, int serial, int error, [payload]
 * Unsolicited:  int 1, int ((id & 0x0FFFFFFF) | spId<<28), payload
 *
 * GeneralRsp payload: the daemon's 36-byte / 9-word native struct
 *   {startTag, packLen, packNo, cmd, code, data*, dataLen, endTag, lrc}
 * goes on the wire as 5 ints + byteArray(data) + 2 ints:
 *   int startTag; int packLen; int packNo; int cmd; int code; byteArray data (-1 = null); int endTag; int lrc
 * (NOT v1's "int code + byteArray").
 */
public final class PosilCodec {
    private PosilCodec() {}

    public static final int MAX_PAYLOAD = 8192;
    public static final int TYPE_SOLICITED = 0, TYPE_UNSOLICITED = 1;

    /** Payload kinds. */
    public static final int KIND_VOID = 0, KIND_INTS = 1, KIND_RAW = 2, KIND_GENERAL = 3, KIND_STATE = 4,
            KIND_UNKNOWN = -1;

    // =================================================================== writer

    /** Parcel-compatible little-endian writer. */
    public static final class Out {
        private byte[] buf = new byte[64];
        private int n;

        private void ensure(int more) {
            if (n + more > buf.length) buf = Arrays.copyOf(buf, Math.max(buf.length * 2, n + more));
        }

        public Out writeInt(int v) {
            ensure(4);
            buf[n++] = (byte) v;
            buf[n++] = (byte) (v >>> 8);
            buf[n++] = (byte) (v >>> 16);
            buf[n++] = (byte) (v >>> 24);
            return this;
        }

        public Out writeLong(long v) {
            writeInt((int) v);
            return writeInt((int) (v >>> 32));
        }

        public Out writeByteArray(byte[] b) {
            if (b == null) return writeInt(-1);
            writeInt(b.length);
            int padded = (b.length + 3) & ~3;
            ensure(padded);
            System.arraycopy(b, 0, buf, n, b.length);
            Arrays.fill(buf, n + b.length, n + padded, (byte) 0);
            n += padded;
            return this;
        }

        public int size() { return n; }

        public byte[] toByteArray() { return Arrays.copyOf(buf, n); }
    }

    // ---- argument builders (one per dispatch kind of the daemon's s_commands table)

    /**
     * "ints" dispatch: int count (>=1), then count x int. The count is written for you, so the doc's
     * "ints [1, on]" is {@code ints(on)} and "PICCARD_REMOVE [2, mode, channel]" is {@code ints(mode, channel)}.
     */
    public static Out ints(int... v) {
        if (v.length == 0) throw new IllegalArgumentException("ints dispatch needs count >= 1");
        Out o = new Out().writeInt(v.length);
        for (int x : v) o.writeInt(x);
        return o;
    }

    /** "raw" dispatch: one byteArray (null allowed, e.g. PRINTER_CHECK). */
    public static Out byteArray(byte[] b) { return new Out().writeByteArray(b); }

    /** "print" dispatch (PRINTER_PRINT 50): int total, int idx, byteArray chunk. */
    public static Out print(int total, int idx, byte[] chunk) {
        return new Out().writeInt(total).writeInt(idx).writeByteArray(chunk);
    }

    /** Request payload (Parcel bytes, no length prefix). */
    public static byte[] encodeRequest(int cmd, int serial, Out args) {
        Out o = new Out();
        o.writeInt(cmd & 0x0FFFFFFF);            // spId 0
        o.writeInt(serial);
        byte[] a = args == null ? new byte[0] : args.toByteArray();
        o.ensure(a.length);
        System.arraycopy(a, 0, o.buf, o.n, a.length);
        o.n += a.length;
        return o.toByteArray();
    }

    /** Prepends the 4-byte big-endian length. Throws if the payload is empty or > 8192. */
    public static byte[] frame(byte[] payload) {
        if (payload.length == 0 || payload.length > MAX_PAYLOAD)
            throw new IllegalArgumentException("POSIL payload length " + payload.length + " out of range (1.." + MAX_PAYLOAD + ")");
        byte[] f = new byte[4 + payload.length];
        int len = payload.length;
        f[0] = (byte) (len >>> 24);
        f[1] = (byte) (len >>> 16);
        f[2] = (byte) (len >>> 8);
        f[3] = (byte) len;
        System.arraycopy(payload, 0, f, 4, len);
        return f;
    }

    public static byte[] encodeFrame(int cmd, int serial, Out args) {
        return frame(encodeRequest(cmd, serial, args));
    }

    /** Reads one frame body from a stream. Returns null on clean EOF at a frame boundary. */
    public static byte[] readFrame(InputStream in) throws IOException {
        byte[] hdr = new byte[4];
        int got = readUpTo(in, hdr, 4);
        if (got == 0) return null;
        if (got < 4) throw new IOException("EOF inside frame header");
        int len = ((hdr[0] & 0xff) << 24) | ((hdr[1] & 0xff) << 16) | ((hdr[2] & 0xff) << 8) | (hdr[3] & 0xff);
        if (len <= 0 || len > MAX_PAYLOAD) throw new IOException("bad POSIL frame length " + len);
        byte[] body = new byte[len];
        if (readUpTo(in, body, len) < len) throw new IOException("EOF inside frame body (" + len + " bytes)");
        return body;
    }

    private static int readUpTo(InputStream in, byte[] b, int n) throws IOException {
        int off = 0;
        while (off < n) {
            int r = in.read(b, off, n - off);
            if (r < 0) break;
            off += r;
        }
        return off;
    }

    // =================================================================== reader

    /** Parcel-compatible little-endian reader. */
    public static final class In {
        private final byte[] b;
        private int pos;

        public In(byte[] b) { this.b = b; }

        public int avail() { return b.length - pos; }

        public int readInt() throws IOException {
            if (avail() < 4) throw new IOException("parcel underflow (int) at " + pos);
            int v = (b[pos] & 0xff) | ((b[pos + 1] & 0xff) << 8) | ((b[pos + 2] & 0xff) << 16) | ((b[pos + 3] & 0xff) << 24);
            pos += 4;
            return v;
        }

        /** Parcel.createByteArray(): int len (-1 = null) + len bytes padded to 4. */
        public byte[] readByteArray() throws IOException {
            int len = readInt();
            if (len < 0) return null;
            if (len > avail()) throw new IOException("parcel underflow (byteArray len " + len + ", avail " + avail() + ")");
            byte[] r = Arrays.copyOfRange(b, pos, pos + len);
            pos += Math.min((len + 3) & ~3, avail());
            return r;
        }

        public byte[] rest() {
            byte[] r = Arrays.copyOfRange(b, pos, b.length);
            pos = b.length;
            return r;
        }
    }

    // =================================================================== decoded messages

    /** A decoded reply or event payload. */
    public static final class Rsp {
        public int error;                 // solicited "error" (0 ok); 0 for unsolicited
        public int kind = KIND_UNKNOWN;   // payload kind that was expected/decoded
        public boolean general;           // a GeneralRsp payload was present and parsed
        public int startTag, packLen, packNo, cmd, endTag, lrc;
        public int code = -1;             // GeneralRsp.code (0 success, SP status word otherwise); -1 if absent
        public byte[] data;               // GeneralRsp.data (may be null)
        public int[] ints;                // KIND_INTS payload
        public byte[] raw;                // KIND_RAW payload, or undecodable leftovers
        public int state = -1;            // KIND_STATE payload (UNSOL 4097)
        public boolean sensitive;         // magstripe: never print data bytes

        /** error==0 and, if a GeneralRsp was expected, it was present with code==0. */
        public boolean ok() {
            if (error != 0) return false;
            if (kind == KIND_GENERAL) return general && code == 0;
            return true;
        }

        public int dataLen() { return data == null ? 0 : data.length; }

        /** Log-safe one-liner: never includes data bytes (only the length). */
        public String summary() {
            StringBuilder s = new StringBuilder();
            s.append("err=").append(error);
            if (error != 0) s.append('(').append(PosilConst.errorName(error)).append(')');
            if (general) s.append(" code=0x").append(Integer.toHexString(code)).append(" sp.cmd=0x")
                    .append(Integer.toHexString(cmd)).append(" dataLen=").append(data == null ? "null" : String.valueOf(data.length));
            if (ints != null) s.append(" ints=").append(Arrays.toString(ints));
            if (state >= 0) s.append(" state=").append(PosilConst.spStateName(state));
            if (raw != null) s.append(" rawLen=").append(raw.length);
            return s.toString();
        }

        @Override public String toString() { return summary(); }
    }

    public static final class Msg {
        public int type;          // TYPE_SOLICITED / TYPE_UNSOLICITED
        public int serial;        // solicited only
        public int id;            // unsolicited only (low 28 bits)
        public int spId;          // unsolicited only (top nibble)
        public Rsp rsp;
    }

    /** Maps a solicited reply's serial to the payload kind of the request that used it. */
    public interface KindResolver { int kindForSerial(int serial); }

    /** Payload kind of a solicited reply per request id (daemon s_commands table, v2 doc §3). */
    public static int replyKind(int cmd) {
        switch (cmd) {
            case 1: case 253:
                return KIND_INTS;
            case 2: case 3: case 4: case 5: case 6: case 33: case 50:
            case 81: case 85: case 86: case 0xFFF8: case 0xFFF9:
                return KIND_VOID;
            case 255:
                return KIND_RAW;
            default:
                return KIND_GENERAL;
        }
    }

    /** Payload kind of an unsolicited event (OEM POSIL.processUnsolicited). */
    public static int unsolKind(int id) {
        switch (id) {
            case PosilConst.UNSOL_POSIL_CONNECTED: return KIND_INTS;
            case PosilConst.UNSOL_SP_STATE_CHANGED: return KIND_STATE;
            case PosilConst.UNSOL_SP_SLEEP: return KIND_VOID;
            case PosilConst.UNSOL_TRANSMIT_RAW_DATA: return KIND_RAW;
            default: return KIND_GENERAL;
        }
    }

    /** Decodes one frame body. Never throws on a short/odd payload: leftovers land in {@code rsp.raw}. */
    public static Msg decode(byte[] body, KindResolver resolver) throws IOException {
        In in = new In(body);
        Msg m = new Msg();
        m.type = in.readInt();
        Rsp r = new Rsp();
        m.rsp = r;
        int kind;
        if (m.type == TYPE_SOLICITED) {
            m.serial = in.readInt();
            r.error = in.readInt();
            kind = resolver == null ? KIND_UNKNOWN : resolver.kindForSerial(m.serial);
        } else if (m.type == TYPE_UNSOLICITED) {
            int word = in.readInt();
            m.id = word & 0x0FFFFFFF;
            m.spId = (word >>> 28) & 0xF;
            kind = unsolKind(m.id);
            r.sensitive = PosilConst.isSensitiveUnsol(m.id);
        } else {
            throw new IOException("unknown POSIL message type " + m.type);
        }
        r.kind = kind;
        if (in.avail() == 0) return m;                    // void reply, or error without payload
        switch (kind) {
            case KIND_INTS:
                r.ints = readInts(in);
                break;
            case KIND_STATE:
                r.state = in.readInt();
                break;
            case KIND_RAW:
                r.raw = in.readByteArray();
                break;
            case KIND_GENERAL:
                readGeneral(in, r);
                break;
            case KIND_UNKNOWN:                            // reply for a serial we no longer track
                if (in.avail() >= 24) readGeneral(in, r);
                break;
            default:
                break;
        }
        if (in.avail() > 0) r.raw = in.rest();
        return m;
    }

    private static int[] readInts(In in) throws IOException {
        int n = in.readInt();
        if (n < 0 || n > 1024 || n * 4 > in.avail()) throw new IOException("bad ints count " + n);
        int[] a = new int[n];
        for (int i = 0; i < n; i++) a[i] = in.readInt();
        return a;
    }

    /** GeneralRsp: 5 ints, byteArray, 2 ints. Tolerates a missing trailer (endTag/lrc). */
    static void readGeneral(In in, Rsp r) throws IOException {
        if (in.avail() < 24) { r.raw = in.rest(); return; }  // 5 ints + byteArray length word
        r.startTag = in.readInt();
        r.packLen = in.readInt();
        r.packNo = in.readInt();
        r.cmd = in.readInt();
        r.code = in.readInt();
        r.data = in.readByteArray();
        r.general = true;
        if (in.avail() >= 8) {
            r.endTag = in.readInt();
            r.lrc = in.readInt();
        }
    }

    // =================================================================== helpers

    public static String hex(byte[] b) {
        if (b == null) return "null";
        return hex(b, 0, b.length);
    }

    public static String hex(byte[] b, int off, int len) {
        if (b == null) return "null";
        StringBuilder s = new StringBuilder(len * 2);
        for (int i = off; i < off + len && i < b.length; i++) {
            s.append(Character.forDigit((b[i] >> 4) & 0xF, 16)).append(Character.forDigit(b[i] & 0xF, 16));
        }
        return s.toString().toUpperCase();
    }

    public static byte[] unhex(String s) {
        s = s.replaceAll("[^0-9A-Fa-f]", "");
        if ((s.length() & 1) != 0) throw new IllegalArgumentException("odd hex length");
        byte[] o = new byte[s.length() / 2];
        for (int i = 0; i < o.length; i++) o[i] = (byte) Integer.parseInt(s.substring(2 * i, 2 * i + 2), 16);
        return o;
    }
}
