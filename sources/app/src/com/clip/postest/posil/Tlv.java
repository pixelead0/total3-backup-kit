package com.clip.postest.posil;

import java.util.ArrayList;
import java.util.List;

/**
 * POS SDK TLV (com.pos.sdk.utils.PosTlv format, v2 doc §10): 1-byte tag (not 0x00/0xFF);
 * length &lt; 0x80 in one byte, else 0x81 LL or 0x82 LL LL (big-endian). Values are big-endian.
 * Also a small BER-TLV walker for EMV FCI responses (multi-byte tags, constructed objects).
 */
public final class Tlv {
    private Tlv() {}

    public static byte[] build(int tag, byte[] v) {
        int n = v.length;
        byte[] len = n < 0x80 ? new byte[]{(byte) n}
                : n <= 0xff ? new byte[]{(byte) 0x81, (byte) n}
                : new byte[]{(byte) 0x82, (byte) (n >> 8), (byte) n};
        byte[] o = new byte[1 + len.length + n];
        o[0] = (byte) tag;
        System.arraycopy(len, 0, o, 1, len.length);
        System.arraycopy(v, 0, o, 1 + len.length, n);
        return o;
    }

    public static byte[] concat(byte[]... parts) {
        int n = 0;
        for (byte[] p : parts) n += p.length;
        byte[] o = new byte[n];
        int off = 0;
        for (byte[] p : parts) { System.arraycopy(p, 0, o, off, p.length); off += p.length; }
        return o;
    }

    public static byte[] be16(int v) { return new byte[]{(byte) (v >> 8), (byte) v}; }

    public static byte[] be32(int v) {
        return new byte[]{(byte) (v >> 24), (byte) (v >> 16), (byte) (v >> 8), (byte) v};
    }

    /** One parsed object: tag, value offset and value length inside the source array. */
    public static final class Item {
        public final int tag, off, len;
        Item(int tag, int off, int len) { this.tag = tag; this.off = off; this.len = len; }
    }

    /** Iterates PosTlv objects in b[off, off+len). Stops at the first malformed object. */
    public static List<Item> parse(byte[] b, int off, int len) {
        List<Item> res = new ArrayList<>();
        if (b == null) return res;
        int end = Math.min(b.length, off + len), i = off;
        while (i + 1 < end) {
            int tag = b[i] & 0xff;
            if (tag == 0 || tag == 0xff) break;
            int l1 = b[i + 1] & 0xff, vlen, voff;
            if (l1 < 0x80) { vlen = l1; voff = i + 2; }
            else if (l1 == 0x81 && i + 2 < end) { vlen = b[i + 2] & 0xff; voff = i + 3; }
            else if (l1 == 0x82 && i + 3 < end) { vlen = ((b[i + 2] & 0xff) << 8) | (b[i + 3] & 0xff); voff = i + 4; }
            else break;
            if (voff + vlen > end) break;
            res.add(new Item(tag, voff, vlen));
            i = voff + vlen;
        }
        return res;
    }

    public static List<Item> parse(byte[] b) { return parse(b, 0, b == null ? 0 : b.length); }

    // ------------------------------------------------------------------ BER-TLV (EMV)

    /** Visits every primitive and constructed BER-TLV object (depth-first). Tag is the full multi-byte tag. */
    public interface BerVisitor { void visit(int tag, byte[] b, int off, int len); }

    public static void walkBer(byte[] b, int off, int len, BerVisitor v) {
        int end = Math.min(b.length, off + len), i = off;
        int guard = 0;
        while (i < end && guard++ < 256) {
            int first = b[i] & 0xff;
            if (first == 0x00 || first == 0xff) { i++; continue; }     // padding
            int tag = first;
            i++;
            if ((first & 0x1f) == 0x1f) {                               // multi-byte tag
                while (i < end) {
                    int nb = b[i++] & 0xff;
                    tag = (tag << 8) | nb;
                    if ((nb & 0x80) == 0) break;
                }
            }
            if (i >= end) return;
            int l = b[i++] & 0xff;
            if (l == 0x81) { if (i >= end) return; l = b[i++] & 0xff; }
            else if (l == 0x82) { if (i + 1 >= end) return; l = ((b[i] & 0xff) << 8) | (b[i + 1] & 0xff); i += 2; }
            else if (l > 0x82) return;
            if (i + l > end) return;
            v.visit(tag, b, i, l);
            boolean constructed = (first & 0x20) != 0;
            if (constructed) walkBer(b, i, l, v);
            i += l;
        }
    }
}
