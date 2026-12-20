package com.clip.postest.posil;

import java.util.ArrayList;
import java.util.List;

/**
 * Thermal printer encoding (v2 doc §6), pure Java.
 *
 * Raster: 384 dots wide, 1 bpp, 48 bytes/line, MSB = leftmost dot, black = 1.
 * Chunk sent with PRINTER_PRINT(total, idx, chunk):
 *   raster chunk = [0x80 | lines] + lines*48 bytes, lines <= 20 (960 data bytes, OEM
 *                  PRINTER_PRINT_DATA_LENGTH_MAXIMUM: (960/48)*48), so a chunk is at most 961 bytes.
 *                  posild aborts (FORTIFY) above 4115 bytes; 7-bit line field, never 0.
 *   blank feed     = [n], high bit clear, 1 <= n <= 127 dot lines.
 */
public final class PrinterProto {
    private PrinterProto() {}

    public static final int WIDTH_DOTS = 384;
    public static final int BYTES_PER_LINE = 48;
    public static final int MAX_DATA_BYTES = 960;                                  // OEM limit (data only)
    public static final int MAX_LINES_PER_CHUNK = MAX_DATA_BYTES / BYTES_PER_LINE; // 20
    public static final int MAX_BLANK_PER_CHUNK = 127;
    public static final int DAEMON_HARD_LIMIT = 4115;                              // 0x1013 frame buffer

    // SET_PARAM TLV tags + OEM defaults (FAST and SLOW battery tables are identical)
    public static final int TAG_GRAY = 0x41, TAG_HEAT = 0x42, TAG_STEP = 0x43, TAG_FEED = 0x45;
    public static final int DEF_GRAY = 1200, DEF_HEAT = 64, DEF_STEP = 400;

    // SP status words (PosPrinterConstants)
    public static final int RSP_NO_BLACKMARK = 0xFDA4, RSP_PARAMETER = 0xFDA5, RSP_OVERHEAT = 0xFDA6,
            RSP_NOPAPER = 0xFDA7, RSP_PARAM_VALUE = 0x9998;

    // OEM gating: print only if paper == 1 && temperature < 70; warning threshold 65
    public static final int TEMP_WARN = 65, TEMP_BLOCK = 70;

    public static String codeName(int code) {
        switch (code) {
            case 0: return "OK";
            case RSP_NOPAPER: return "NO PAPER (0xFDA7)";
            case RSP_OVERHEAT: return "OVERHEAT (0xFDA6)";
            case RSP_PARAMETER: return "PARAMETER ERROR (0xFDA5)";
            case RSP_NO_BLACKMARK: return "NO BLACK MARK (0xFDA4)";
            case RSP_PARAM_VALUE: return "PARAMETER VALUE (0x9998)";
            case -1: return "(no GeneralRsp)";
            default: return "SP code 0x" + Integer.toHexString(code);
        }
    }

    // ------------------------------------------------------------------ raster

    /**
     * Packs ARGB pixels (row-major, width w) into a 384-dot 1bpp raster, MSB first. Pixels with
     * luminance &lt;= 127 (and alpha &gt;= 128) become black (1). Narrower images are centered.
     */
    public static byte[] pack1bpp(int[] argb, int w, int h) {
        if (w > WIDTH_DOTS) throw new IllegalArgumentException("width " + w + " > " + WIDTH_DOTS);
        int xoff = (WIDTH_DOTS - w) / 2;
        byte[] out = new byte[BYTES_PER_LINE * h];
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                int c = argb[y * w + x];
                int a = (c >>> 24) & 0xff;
                int gray = (((c >> 16) & 0xff) * 299 + ((c >> 8) & 0xff) * 587 + (c & 0xff) * 114) / 1000;
                if (a >= 128 && gray <= 127) {
                    int X = x + xoff;
                    out[y * BYTES_PER_LINE + (X >> 3)] |= (byte) (0x80 >> (X & 7));
                }
            }
        }
        return out;
    }

    /** Splits a raster (any length; padded to whole lines like the OEM addData) into raster chunks. */
    public static List<byte[]> rasterChunks(byte[] raster) {
        List<byte[]> chunks = new ArrayList<>();
        int lines = (raster.length + BYTES_PER_LINE - 1) / BYTES_PER_LINE;
        for (int l = 0; l < lines; l += MAX_LINES_PER_CHUNK) {
            int n = Math.min(MAX_LINES_PER_CHUNK, lines - l);
            byte[] c = new byte[1 + n * BYTES_PER_LINE];
            c[0] = (byte) (0x80 | n);
            int src = l * BYTES_PER_LINE;
            int cnt = Math.min(n * BYTES_PER_LINE, raster.length - src);
            System.arraycopy(raster, src, c, 1, cnt);              // tail beyond raster stays 0 (white)
            chunks.add(c);
        }
        return chunks;
    }

    /** Blank-feed chunks ([n], n <= 127) totalling {@code dots} dot lines (OEM addEmptyLineData). */
    public static List<byte[]> blankChunks(int dots) {
        List<byte[]> chunks = new ArrayList<>();
        for (int left = dots; left > 0; left -= MAX_BLANK_PER_CHUNK) {
            chunks.add(new byte[]{(byte) Math.min(MAX_BLANK_PER_CHUNK, left)});
        }
        return chunks;
    }

    /** Full job: raster chunks followed by blank feed chunks. Each chunk is validated. */
    public static List<byte[]> job(byte[] raster, int feedDotsAfter) {
        List<byte[]> all = rasterChunks(raster);
        all.addAll(blankChunks(feedDotsAfter));
        for (byte[] c : all) validateChunk(c);
        return all;
    }

    /** Throws if a chunk violates the format (prevents crashing posild). */
    public static void validateChunk(byte[] c) {
        if (c == null || c.length == 0) throw new IllegalArgumentException("empty chunk");
        if (c.length > DAEMON_HARD_LIMIT) throw new IllegalArgumentException("chunk " + c.length + " > daemon limit");
        int h = c[0] & 0xff;
        if ((h & 0x80) != 0) {
            int lines = h & 0x7f;
            if (lines == 0 || lines > MAX_LINES_PER_CHUNK) throw new IllegalArgumentException("bad line count " + lines);
            if (c.length != 1 + lines * BYTES_PER_LINE) throw new IllegalArgumentException("chunk length mismatch");
        } else {
            if (h == 0 || c.length != 1) throw new IllegalArgumentException("bad blank chunk");
        }
    }

    // ------------------------------------------------------------------ parameters / feed

    public static byte[] tlvGray(int v) { return Tlv.build(TAG_GRAY, Tlv.be16(v)); }
    public static byte[] tlvHeat(int v) { return Tlv.build(TAG_HEAT, new byte[]{(byte) v}); }
    public static byte[] tlvStep(int v) { return Tlv.build(TAG_STEP, Tlv.be16(v)); }

    /** PRINTER_CTRL_FEED payload: TLV 0x45 + BE32 number of dot lines. */
    public static byte[] feedTlv(int dots) { return Tlv.build(TAG_FEED, Tlv.be32(dots)); }

    // ------------------------------------------------------------------ PRINTER_CHECK decode

    public static final class Status {
        public int type = -1, pixelX, pixelY, temperature = Integer.MIN_VALUE, paper = -1;
        public String name;
        public int rawLen;

        public boolean present() { return type > 0; }

        /** Live K1352 reports pixelY = 0xFFFF (continuous roll, no fixed page height). */
        public String pixelYText() { return pixelY == 0xFFFF ? "continuous (0xFFFF)" : String.valueOf(pixelY); }
        public boolean hasTemp() { return temperature != Integer.MIN_VALUE; }

        public String paperText() {
            return paper < 0 ? "unknown" : paper == 0 ? "NO PAPER" : paper == 1 ? "OK" : "?(" + paper + ")";
        }

        public String tempText() {
            if (!hasTemp()) return "unknown";
            String v = temperature + " C";
            if (temperature >= TEMP_BLOCK) return v + " OVERHEAT (>= " + TEMP_BLOCK + ", OEM blocks printing)";
            if (temperature >= TEMP_WARN) return v + " HOT (>= " + TEMP_WARN + ")";
            return v + " OK";
        }

        /** null if printing is allowed by the OEM rule (paper == 1 && temp < 70), else the reason. */
        public String blockReason() {
            if (!present()) return "no printer reported (type 0)";
            if (paper == 0) return "NO PAPER";
            if (hasTemp() && temperature >= TEMP_BLOCK) return "OVERHEAT (" + temperature + " C)";
            return null;
        }

        @Override public String toString() {
            return "type=" + type + (name != null ? " name='" + name + "'" : "") + " px=" + pixelX + " x " + pixelYText()
                    + " temp=" + tempText() + " paper=" + paperText();
        }
    }

    /** data[0] type (0 = none), data[1..2] BE16 pixelX, data[3..4] BE16 pixelY, then TLV 1=name, 2=temp, 3=paper. */
    public static Status decodeStatus(byte[] d) {
        Status s = new Status();
        if (d == null || d.length < 1) return s;
        s.rawLen = d.length;
        s.type = d[0] & 0xff;
        if (s.type == 0 || d.length < 5) return s;
        s.pixelX = ((d[1] & 0xff) << 8) | (d[2] & 0xff);
        s.pixelY = ((d[3] & 0xff) << 8) | (d[4] & 0xff);
        for (Tlv.Item t : Tlv.parse(d, 5, d.length - 5)) {
            if (t.len <= 0) continue;
            if (t.tag == 0x01) s.name = ascii(d, t.off, t.len);
            else if (t.tag == 0x02) s.temperature = d[t.off];          // signed byte, deg C
            else if (t.tag == 0x03) s.paper = d[t.off] & 0xff;         // 0 = no paper
        }
        return s;
    }

    private static String ascii(byte[] b, int off, int len) {
        StringBuilder s = new StringBuilder(len);
        for (int i = off; i < off + len; i++) {
            int c = b[i] & 0xff;
            if (c == 0) break;
            s.append(c >= 0x20 && c < 0x7f ? (char) c : '?');
        }
        return s.toString();
    }
}
