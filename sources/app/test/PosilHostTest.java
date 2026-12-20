package com.clip.postest.posil;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;

import com.clip.postest.display.PanelFormat;

/**
 * Host-side unit test (plain javac/java, no android.jar) of the POSIL codec and the pure protocol
 * helpers, against the byte layouts in diag_20261217/pos_re/POSIL_PROTOCOL_v2.md.
 * Parcel layout reference: AOSP Parcel.cpp (int32 LE; byteArray = int32 len + data zero-padded to 4; null = -1).
 */
public final class PosilHostTest {
    private static int pass, fail;

    private static void check(String name, boolean ok) {
        if (ok) pass++; else fail++;
        System.out.println((ok ? "PASS  " : "FAIL  ") + name);
    }

    private static void eqHex(String name, String expect, byte[] actual) {
        String e = expect.replaceAll("\\s", "").toUpperCase();
        String a = PosilCodec.hex(actual);
        boolean ok = e.equals(a);
        if (ok) pass++; else fail++;
        System.out.println((ok ? "PASS  " : "FAIL  ") + name + (ok ? "" : "\n      expect " + e + "\n      actual " + a));
    }

    private static void eq(String name, long expect, long actual) {
        boolean ok = expect == actual;
        if (ok) pass++; else fail++;
        System.out.println((ok ? "PASS  " : "FAIL  ") + name + (ok ? "" : "  expect " + expect + " actual " + actual));
    }

    private static byte[] h(String s) { return PosilCodec.unhex(s); }

    private static PosilCodec.Msg dec(String hex, int kindForAnySerial) throws IOException {
        return PosilCodec.decode(h(hex), sn -> kindForAnySerial);
    }

    public static void main(String[] a) throws Exception {
        requestEncoding();
        printerChunking();
        replyDecoding();
        printerStatus();
        picc();
        apdu();
        icc();
        msr();
        tlv();
        policy();
        live();
        livePicc();
        panel();
        System.out.println("\n" + pass + " passed, " + fail + " failed");
        System.exit(fail == 0 ? 0 : 1);
    }

    // ------------------------------------------------------------------ requests (§3, §5-§9)
    static void requestEncoding() {
        System.out.println("== request encoding");
        // SCREEN_STATE [1,1]: ints dispatch = count + values
        eqHex("SCREEN_STATE[1,1] frame", "00000010 04000000 04030201 01000000 01000000",
                PosilCodec.encodeFrame(PosilConst.REQ_SCREEN_STATE, 0x01020304, PosilCodec.ints(1)));
        // PRINTER_CHECK with a NULL byteArray -> int32 -1
        eqHex("PRINTER_CHECK(null)", "0000000C 30000000 07000000 FFFFFFFF",
                PosilCodec.encodeFrame(PosilConst.REQ_PRINTER_CHECK, 7, PosilCodec.byteArray(null)));
        // SET_PARAM TLVs (BE values), byteArray padded to 4
        eqHex("SET_PARAM gray 1200", "31000000 01000000 04000000 410204B0",
                PosilCodec.encodeRequest(PosilConst.REQ_PRINTER_SET_PARAM, 1, PosilCodec.byteArray(PrinterProto.tlvGray(1200))));
        eqHex("SET_PARAM heat 64 (3 B + 1 pad)", "31000000 02000000 03000000 42014000",
                PosilCodec.encodeRequest(PosilConst.REQ_PRINTER_SET_PARAM, 2, PosilCodec.byteArray(PrinterProto.tlvHeat(64))));
        eqHex("SET_PARAM step 400", "31000000 03000000 04000000 43020190",
                PosilCodec.encodeRequest(PosilConst.REQ_PRINTER_SET_PARAM, 3, PosilCodec.byteArray(PrinterProto.tlvStep(400))));
        // CTRL_FEED: TLV 45 04 <BE32 dots>; doc example 48 dots = 45 04 00 00 00 30
        eqHex("feed TLV 48 dots", "450400000030", PrinterProto.feedTlv(48));
        eqHex("CTRL_FEED request", "33000000 09000000 06000000 450400000030 0000",
                PosilCodec.encodeRequest(PosilConst.REQ_PRINTER_CTRL_FEED, 9, PosilCodec.byteArray(PrinterProto.feedTlv(48))));
        // PICC
        eqHex("PICC_DETECT [1,'A']", "41000000 05000000 01000000 41000000",
                PosilCodec.encodeRequest(PosilConst.REQ_PICC_DETECT, 5, PosilCodec.ints(PiccProto.MODE_TYPE_A)));
        eqHex("PICC_REMOVE [2,'H',0]", "43000000 06000000 02000000 48000000 00000000",
                PosilCodec.encodeRequest(PosilConst.REQ_PICC_REMOVE, 6, PosilCodec.ints(PiccProto.REMOVE_HALT, 0)));
        eqHex("PICC_OPEN (void args)", "40000000 0A000000",
                PosilCodec.encodeRequest(PosilConst.REQ_PICC_OPEN, 10, null));
        // ICC SELECT_SLOT
        eqHex("ICC_SELECT_SLOT [00]", "64000000 0B000000 01000000 00000000",
                PosilCodec.encodeRequest(PosilConst.REQ_ICC_SELECT_SLOT, 11, PosilCodec.byteArray(IccProto.selectSlot(0))));
        eqHex("ICC_SELECT_SLOT [00 41 01 11 42 01 00]", "64000000 0C000000 07000000 00410111420100 00",
                PosilCodec.encodeRequest(PosilConst.REQ_ICC_SELECT_SLOT, 12,
                        PosilCodec.byteArray(IccProto.selectSlot(0, IccProto.BAUD_9600, IccProto.VOLT_5V))));
        // MSR
        eqHex("MAGCARD_GET_DATA (void args)", "23000000 0D000000",
                PosilCodec.encodeRequest(PosilConst.REQ_MAGCARD_GET_DATA, 13, null));
        // PRINTER_PRINT(total, idx, chunk): 961-byte chunk -> len 0x3C1 + 3 pad bytes
        byte[] chunk = new byte[961];
        chunk[0] = (byte) 0x94;
        Arrays.fill(chunk, 1, 961, (byte) 0xAA);
        byte[] f = PosilCodec.encodeFrame(PosilConst.REQ_PRINTER_PRINT, 0x55, PosilCodec.print(3, 1, chunk));
        eqHex("PRINTER_PRINT header (len, cmd, sn, total=3, idx=1, arrLen=961, prefix 0x94)",
                "000003D8 32000000 55000000 03000000 01000000 C1030000 94", Arrays.copyOf(f, 25));
        eq("PRINTER_PRINT frame length (4 + 984)", 988, f.length);
        eqHex("PRINTER_PRINT padding zeroed", "AA000000", Arrays.copyOfRange(f, f.length - 4, f.length));
        // spId bits masked off
        eqHex("cmd masked to 28 bits", "32000000", Arrays.copyOf(PosilCodec.encodeRequest(0x70000032, 0, null), 4));
        // limits
        boolean threw = false;
        try { PosilCodec.frame(new byte[8193]); } catch (IllegalArgumentException e) { threw = true; }
        check("frame() rejects payload > 8192", threw);
        threw = false;
        try { PosilCodec.ints(); } catch (IllegalArgumentException e) { threw = true; }
        check("ints() rejects count 0 (daemon: invalid command block)", threw);
        eqHex("writeLong LE", "0100000002000000", new PosilCodec.Out().writeLong(0x0000000200000001L).toByteArray());
    }

    // ------------------------------------------------------------------ printer chunks (§6)
    static void printerChunking() {
        System.out.println("== printer chunking");
        eq("MAX_LINES_PER_CHUNK = 960/48", 20, PrinterProto.MAX_LINES_PER_CHUNK);
        byte[] r45 = new byte[45 * 48];
        for (int i = 0; i < r45.length; i++) r45[i] = (byte) (i / 48);  // line number in every byte
        List<byte[]> c = PrinterProto.rasterChunks(r45);
        eq("45 lines -> 3 chunks", 3, c.size());
        eq("chunk0 prefix 0x80|20", 0x94, c.get(0)[0] & 0xff);
        eq("chunk1 prefix 0x80|20", 0x94, c.get(1)[0] & 0xff);
        eq("chunk2 prefix 0x80|5", 0x85, c.get(2)[0] & 0xff);
        eq("chunk0 size 1+960", 961, c.get(0).length);
        eq("chunk2 size 1+240", 241, c.get(2).length);
        eq("chunk1 first data byte = line 20", 20, c.get(1)[1]);
        eq("chunk2 last data byte = line 44", 44, c.get(2)[240]);
        List<byte[]> c21 = PrinterProto.rasterChunks(new byte[21 * 48]);
        check("21 lines -> 0x94, 0x81", c21.size() == 2 && (c21.get(0)[0] & 0xff) == 0x94 && (c21.get(1)[0] & 0xff) == 0x81);
        byte[] partial = new byte[50];
        Arrays.fill(partial, (byte) 0xFF);
        List<byte[]> cp = PrinterProto.rasterChunks(partial);
        check("partial raster padded to 2 lines (0x82, 97 B, tail white)",
                cp.size() == 1 && (cp.get(0)[0] & 0xff) == 0x82 && cp.get(0).length == 97 && cp.get(0)[51] == 0 && cp.get(0)[96] == 0
                        && cp.get(0)[50] == (byte) 0xFF);
        List<byte[]> blanks = PrinterProto.blankChunks(300);
        check("blank 300 dots -> [127][127][46]", blanks.size() == 3 && blanks.get(0)[0] == 127 && blanks.get(1)[0] == 127
                && blanks.get(2)[0] == 46 && blanks.get(2).length == 1);
        List<byte[]> job = PrinterProto.job(new byte[490 * 48], 96);
        eq("receipt job 490 lines + 96 dots -> 25 + 1 chunks", 26, job.size());
        boolean allOk = true;
        for (byte[] j : job) if (j.length > 961 || (j[0] & 0xff) == 0x80) allOk = false;
        check("no chunk > 961 B and no 0-line (0x80) header", allOk);
        boolean threw = false;
        try { PrinterProto.validateChunk(new byte[1 + 128 * 48]); } catch (IllegalArgumentException e) { threw = true; }
        check("validateChunk rejects v1-style 128-line chunk", threw);
        threw = false;
        byte[] big = new byte[1 + 21 * 48];
        big[0] = (byte) (0x80 | 21);
        try { PrinterProto.validateChunk(big); } catch (IllegalArgumentException e) { threw = true; }
        check("validateChunk rejects 21 lines", threw);
        int[] px = new int[384];
        Arrays.fill(px, 0xFFFFFFFF);
        px[0] = 0xFF000000; px[9] = 0xFF000000; px[383] = 0xFF101010;
        byte[] packed = PrinterProto.pack1bpp(px, 384, 1);
        check("pack1bpp MSB-first black=1", packed.length == 48 && (packed[0] & 0xff) == 0x80 && (packed[1] & 0xff) == 0x40
                && (packed[47] & 0xff) == 0x01 && packed[2] == 0);
        int[] narrow = new int[382];
        Arrays.fill(narrow, 0xFFFFFFFF);
        narrow[0] = 0xFF000000;
        check("pack1bpp centers narrow images", (PrinterProto.pack1bpp(narrow, 382, 1)[0] & 0xff) == 0x40);
    }

    // ------------------------------------------------------------------ replies + events (§3)
    static void replyDecoding() throws IOException {
        System.out.println("== reply decoding");
        // 9-field GeneralRsp: startTag, packLen, packNo, cmd, code, byteArray(data), endTag, lrc
        PosilCodec.Msg m = dec("00000000 2A000000 00000000"
                + " 02000000 0C000000 01000000 30000000 00000000"
                + " 0A000000 01018000000105 4B3133 0000"
                + " 03000000 5A000000", PosilCodec.KIND_GENERAL);
        PosilCodec.Rsp r = m.rsp;
        check("solicited type/serial/error", m.type == 0 && m.serial == 42 && r.error == 0);
        check("GeneralRsp 5 ints", r.general && r.startTag == 2 && r.packLen == 12 && r.packNo == 1 && r.cmd == 0x30 && r.code == 0);
        eqHex("GeneralRsp data (10 B, 2 pad bytes skipped)", "01018000000105 4B3133", r.data);
        check("GeneralRsp trailer endTag/lrc", r.endTag == 3 && r.lrc == 0x5A);
        check("ok() for code 0", r.ok());
        check("raw leftovers none", r.raw == null);

        r = dec("00000000 01000000 00000000 02000000 00000000 00000000 32000000 A7FD0000 FFFFFFFF 03000000 00000000",
                PosilCodec.KIND_GENERAL).rsp;
        check("GeneralRsp null data (-1) + code 0xFDA7", r.general && r.data == null && r.code == PrinterProto.RSP_NOPAPER && !r.ok());

        r = dec("00000000 02000000 00000000", PosilCodec.replyKind(PosilConst.REQ_PRINTER_PRINT)).rsp;
        check("PRINTER_PRINT void reply: code stays -1, ok() on error 0", !r.general && r.code == -1 && r.ok());
        r = dec("00000000 02000000 02000000", PosilCodec.replyKind(PosilConst.REQ_PRINTER_PRINT)).rsp;
        check("void reply error 2 -> !ok()", r.error == 2 && !r.ok());
        r = dec("00000000 03000000 00000000", PosilCodec.replyKind(PosilConst.REQ_MAGCARD_OPEN)).rsp;
        check("MAGCARD_OPEN is void", r.kind == PosilCodec.KIND_VOID && r.ok());
        r = dec("00000000 04000000 01000000", PosilCodec.replyKind(PosilConst.REQ_PRINTER_CHECK)).rsp;
        check("GeneralRsp-kind reply with error 1 and no payload -> !ok()", r.error == 1 && !r.general && !r.ok());
        r = dec("00000000 05000000 00000000", PosilCodec.KIND_GENERAL).rsp;
        check("GeneralRsp-kind reply missing payload is NOT ok", !r.ok());
        r = dec("00000000 06000000 00000000 02000000 03000000 01000000", PosilCodec.replyKind(PosilConst.REQ_GET_SP_STATUS)).rsp;
        check("GET_SP_STATUS ints [3,1]", r.ints != null && r.ints.length == 2 && r.ints[0] == 3 && r.ints[1] == 1);
        r = dec("00000000 07000000 00000000 02000000 0C000000 01000000 30000000 00000000 02000000 AABB0000",
                PosilCodec.KIND_GENERAL).rsp;
        check("GeneralRsp without endTag/lrc trailer still parsed", r.general && r.code == 0 && r.data.length == 2 && r.endTag == 0);
        r = dec("00000000 08000000 00000000 02000000 0C000000 01000000 30000000 00000000 00000000 03000000 00000000",
                PosilCodec.KIND_UNKNOWN).rsp;
        check("reply for unknown serial parsed as GeneralRsp", r.general && r.data != null && r.data.length == 0);

        m = dec("01000000 00100000 01000000 04000000", 0);
        check("UNSOL 4096 POSIL_CONNECTED ints [4]", m.type == 1 && m.id == 4096 && m.spId == 0 && m.rsp.ints[0] == 4);
        m = dec("01000000 01100000 03000000", 0);
        check("UNSOL 4097 bare int state 3", m.id == 4097 && m.rsp.state == PosilConst.SP_READY);
        m = dec("01000000 01100010 01000000", 0);
        check("UNSOL spId in top nibble", m.id == 4097 && m.spId == 1 && m.rsp.state == 1);
        m = dec("01000000 32100000 02000000 08000000 05000000 32000000 A6FD0000 00000000 03000000 00000000", 0);
        check("UNSOL 4146 PRINT_RET code 0xFDA6", m.id == 4146 && m.rsp.general && m.rsp.code == PrinterProto.RSP_OVERHEAT);
        m = dec("01000000 FCFF0000 02000000 06000000 01000000 A2000000 00000000 01000000 01000000 03000000 00000000", 0);
        check("UNSOL 65532 SP_RESET_STATUS data[0]=1", m.id == 65532 && m.rsp.data.length == 1 && m.rsp.data[0] == 1);
        m = dec("01000000 21100000 02000000 20000000 01000000 21000000 00000000 06000000 01043B34313F 0000 03000000 00000000", 0);
        check("UNSOL 4129 marked sensitive, summary has no data bytes",
                m.id == 4129 && m.rsp.sensitive && m.rsp.dataLen() == 6 && !m.rsp.summary().contains("3B3431")
                        && m.rsp.summary().contains("dataLen=6"));
        m = dec("01000000 19100000", 0);
        check("UNSOL 4121 SP_SLEEP void", m.id == 4121 && m.rsp.raw == null);

        // stream framing
        byte[] two = PosilCodec.unhex("0000000C 01000000 01100000 03000000 00000010 01000000 00100000 01000000 04000000");
        ByteArrayInputStream in = new ByteArrayInputStream(two);
        byte[] b1 = PosilCodec.readFrame(in), b2 = PosilCodec.readFrame(in), b3 = PosilCodec.readFrame(in);
        check("readFrame splits two frames then clean EOF", b1 != null && b1.length == 12 && b2 != null && b2.length == 16 && b3 == null);
        boolean threw = false;
        try { PosilCodec.readFrame(new ByteArrayInputStream(PosilCodec.unhex("00002001"))); } catch (IOException e) { threw = true; }
        check("readFrame rejects length > 8192", threw);
        threw = false;
        try { PosilCodec.readFrame(new ByteArrayInputStream(PosilCodec.unhex("00000010 01000000"))); } catch (IOException e) { threw = true; }
        check("readFrame rejects truncated body", threw);
    }

    // ------------------------------------------------------------------ PRINTER_CHECK (§6)
    static void printerStatus() {
        System.out.println("== printer status");
        PrinterProto.Status s = PrinterProto.decodeStatus(h("01 0180 0000 0105 4B31333532 020123 030101"));
        check("type 1, 384x0", s.type == 1 && s.pixelX == 384 && s.pixelY == 0);
        check("name/temp/paper TLVs", "K1352".equals(s.name) && s.temperature == 35 && s.paper == 1 && s.blockReason() == null);
        s = PrinterProto.decodeStatus(h("01 0180 0000 0201F6 030100"));
        check("signed temperature -10, no paper -> blocked", s.temperature == -10 && s.paper == 0 && "NO PAPER".equals(s.blockReason()));
        s = PrinterProto.decodeStatus(h("01 0180 0000 020146 030101"));
        check("70 C -> OVERHEAT block", s.temperature == 70 && s.blockReason() != null && s.blockReason().startsWith("OVERHEAT"));
        s = PrinterProto.decodeStatus(h("00"));
        check("type 0 = no printer", !s.present() && s.blockReason() != null);
        check("code names", PrinterProto.codeName(0xFDA7).startsWith("NO PAPER") && PrinterProto.codeName(0xFDA6).startsWith("OVERHEAT"));
    }

    // ------------------------------------------------------------------ PICC (§7)
    static void picc() {
        System.out.println("== picc");
        PiccProto.CardInfo ci = PiccProto.parseDetect(h("41 00 04 04A1B2C3 000400 41020004 420120"));
        check("structured detect: type 'A', ch 0, 4-byte UID", ci.structured && ci.type == 0x41 && ci.channel == 0
                && PosilCodec.hex(ci.uid).equals("04A1B2C3"));
        check("attr TLV 0x42 -> SAK 0x20 (ISO 14443-4)", ci.sak == 0x20 && ci.sakText().contains("14443-4"));
        ci = PiccProto.parseDetect(h("42 01 07 01020304050607 AABBCC"));
        check("7-byte UID, channel 1, no attr", ci.structured && ci.channel == 1 && ci.uid.length == 7 && ci.attr.length == 0);
        ci = PiccProto.parseDetect(h("112233445566"));
        check("v1 fallback: UID = all but last 2", !ci.structured && PosilCodec.hex(ci.uid).equals("11223344")
                && PosilCodec.hex(ci.attr).equals("5566"));
        check("multi-card code name", PiccProto.codeName(62332).contains("multiple"));
    }

    // ------------------------------------------------------------------ APDU
    static void apdu() {
        System.out.println("== apdu");
        eqHex("SELECT PPSE", "00A404000E 325041592E5359532E4444463031 00", Apdu.selectByName(Apdu.PPSE));
        eqHex("SELECT PSE", "00A404000E 315041592E5359532E4444463031 00", Apdu.selectByName(Apdu.PSE));
        byte[] fci = h("6F23 840E325041592E5359532E4444463031 A511 BF0C0E 610C 4F07A0000000031010 870101 9000");
        Apdu.Resp r = new Apdu.Resp(fci);
        check("R-APDU split SW 9000", r.sw == 0x9000 && r.body.length == fci.length - 2 && r.swText().startsWith("9000"));
        List<String> s = Apdu.fciSummary(r.body);
        check("FCI: DF name + AID + priority", s.contains("DF name: 2PAY.SYS.DDF01") && s.contains("AID: A0000000031010")
                && s.contains("  priority: 1"));
        check("SW 6A82 name", Apdu.swName(0x6A82).contains("not found"));
        check("short R-APDU -> no SW", new Apdu.Resp(new byte[]{1}).sw == -1);
    }

    // ------------------------------------------------------------------ ICC
    static void icc() {
        System.out.println("== icc");
        String d = IccProto.describeAtr(h("3B6E00008031 80 66B08412016E0183009000"));
        check("ATR: direct, T=0 implicit, 14 historical", d.contains("direct convention") && d.contains("T=0 (implicit)")
                && d.contains("14 historical"));
        d = IccProto.describeAtr(h("3B E9 00 00 81 31 FE 45 4A434F5034315632 3431 E7"));
        check("ATR with TD1/TD2: T=1 protocol listed", d.contains("T=1"));
    }

    // ------------------------------------------------------------------ MSR (§9) privacy
    static void msr() {
        System.out.println("== msr (masking)");
        byte[] t1 = "%B4111111111111111^TEST/CARDHOLDER^2512101000000000000000?".getBytes(StandardCharsets.US_ASCII);
        byte[] t2 = ";4111111111111111=25121010000000000000?".getBytes(StandardCharsets.US_ASCII);
        byte[] t3 = ";0123456789?".getBytes(StandardCharsets.US_ASCII);
        byte[] data = Tlv.concat(Tlv.build(1, t1), Tlv.build(2, t2), Tlv.build(3, t3));
        MsrProto.Summary s = MsrProto.summarize(data, true);
        String all = String.join("\n", s.lines()) + "\n" + s.lengthsOnly();
        check("T1 masked PAN 411111******1111", all.contains("T1: " + t1.length + " bytes") && all.contains("411111******1111"));
        check("T2 masked PAN + Luhn ok", s.tracks.get(1).maskedPan.equals("411111******1111") && s.tracks.get(1).luhnOk);
        check("T3 length only", s.tracks.get(2).length == t3.length && s.tracks.get(2).maskedPan == null);
        check("T1/T2 PAN match", Boolean.TRUE.equals(s.panMatchT1T2));
        check("no full PAN in output", !all.contains("4111111111111111"));
        check("no name / expiry / service code in output", !all.contains("TEST") && !all.contains("CARDHOLDER")
                && !all.contains("2512") && !all.contains("=2") && !all.contains("^") && !all.contains("1010000"));
        check("flags: name + expiry present (hidden)", s.tracks.get(0).hasNameField && s.tracks.get(0).hasExpiryField
                && s.tracks.get(1).hasExpiryField);
        boolean wiped = true;
        for (byte x : data) if (x != 0) wiped = false;
        check("input buffer wiped", wiped);
        check("lengthsOnly has only lengths", s.lengthsOnly().equals("total=" + s.totalLen + " T1=" + t1.length + " T2="
                + t2.length + " T3=" + t3.length));
        check("short PAN shows last 4 only", MsrProto.mask("12345678".toCharArray()).equals("****5678"));
        check("Luhn negative", !MsrProto.luhn("4111111111111112".toCharArray()));
        MsrProto.Summary bin = MsrProto.summarize(Tlv.build(2, new byte[]{1, 2, 3, (byte) 0x9F}), true);
        check("non-ASCII track: no PAN parse", bin.tracks.get(1).length == 4 && !bin.tracks.get(1).ascii && bin.tracks.get(1).maskedPan == null);
    }

    // ------------------------------------------------------------------ TLV (§10)
    static void tlv() {
        System.out.println("== tlv");
        byte[] v200 = new byte[200], v300 = new byte[300];
        byte[] t = Tlv.concat(Tlv.build(0x41, new byte[]{1}), Tlv.build(0x42, v200), Tlv.build(0x43, v300));
        eqHex("0x81 length form", "42 81 C8", Arrays.copyOfRange(t, 3, 6));
        List<Tlv.Item> items = Tlv.parse(t);
        check("parse 1/0x81/0x82 lengths", items.size() == 3 && items.get(1).len == 200 && items.get(2).len == 300
                && t[items.get(2).off - 3] == (byte) 0x82);
        check("parse stops at tag 0x00", Tlv.parse(h("410101 00 0000")).size() == 1);
    }

    // ------------------------------------------------------------------ request policy
    static void policy() {
        System.out.println("== request policy");
        check("SP_POWER(0) refused", RequestPolicy.refusal(PosilConst.REQ_SP_POWER, PosilCodec.ints(0)) != null);
        check("SP_POWER(1) allowed", RequestPolicy.refusal(PosilConst.REQ_SP_POWER, PosilCodec.ints(1)) == null);
        check("SP_POWER with count 2 refused", RequestPolicy.refusal(PosilConst.REQ_SP_POWER, PosilCodec.ints(1, 1)) != null);
        check("SP_POWER without args refused", RequestPolicy.refusal(PosilConst.REQ_SP_POWER, null) != null);
        check("PED-range command (e.g. 0x81) refused", RequestPolicy.refusal(0x81, null) != null);
        check("raw transmit 255 refused", RequestPolicy.refusal(255, null) != null);
        check("PRINTER_PRINT allowed", RequestPolicy.refusal(PosilConst.REQ_PRINTER_PRINT, PosilCodec.print(1, 0, new byte[]{1})) == null);
    }

    // ------------------------------------------------------------------ live K1352 vectors (coordinator, 2026-12-17)
    static void live() throws IOException {
        System.out.println("== live-device vectors");
        // PRINTER_CHECK: 01 | 0180 | FFFF | 01 0B "H_H_PRT48GE" | 02 01 1F | 03 01 01
        PrinterProto.Status s = PrinterProto.decodeStatus(h("01 0180 FFFF 010B 485F485F50525434384745 02011F 030101"));
        check("live PRINTER_CHECK: 384 x continuous, 'H_H_PRT48GE', 31 C, paper 1, printable",
                s.type == 1 && s.pixelX == 384 && s.pixelY == 0xFFFF && s.pixelYText().startsWith("continuous")
                        && "H_H_PRT48GE".equals(s.name) && s.temperature == 31 && s.paper == 1 && s.blockReason() == null);
        // handshake frames: 4096 [1,4] then 12-byte 4097 [3]
        ByteArrayInputStream in = new ByteArrayInputStream(PosilCodec.unhex(
                "00000010 01000000 00100000 01000000 04000000  0000000C 01000000 01100000 03000000"));
        PosilCodec.Msg hello = PosilCodec.decode(PosilCodec.readFrame(in), null);
        PosilCodec.Msg state = PosilCodec.decode(PosilCodec.readFrame(in), null);
        check("live handshake: 4096 v4 then 4097 READY", hello.id == 4096 && hello.rsp.ints[0] == 4
                && state.id == 4097 && state.rsp.state == PosilConst.SP_READY);
        // void replies seen on the wire: [0][serial][0][4][0][0][0][0] (5 extra ints, no byteArray)
        for (int cmd : new int[]{PosilConst.REQ_SCREEN_STATE, PosilConst.REQ_MAGCARD_OPEN}) {
            PosilCodec.Rsp r = dec("00000000 2C000000 00000000 04000000 00000000 00000000 00000000 00000000",
                    PosilCodec.replyKind(cmd)).rsp;
            check("live void reply for " + PosilConst.reqName(cmd) + " with 5 trailing ints -> ok, code -1",
                    r.ok() && r.error == 0 && r.code == -1 && !r.general && r.raw != null && r.raw.length == 20);
        }
        // MSR: GET_DATA code 0 with three EMPTY tracks is not a swipe; 0xFD43 = no swipe yet
        byte[] empty = h("010002000300");
        check("MSR empty tracks: no track data", !MsrProto.hasTrackData(empty) && MsrProto.layout(empty).equals("TLV 1:0 2:0 3:0"));
        check("MSR 40-byte non-TLV echo: no track data", !MsrProto.hasTrackData(new byte[40])
                && MsrProto.layout(new byte[40]).equals("not TLV (40 B)"));
        check("MSR 0xFD43 = no swipe yet", MsrProto.codeName(0xFD43).startsWith("no swipe"));
        // real swipe shape: T1 76 B, T2 33 B (no sentinels), T3 0 B
        StringBuilder t1s = new StringBuilder("B4111111111111111^TEST/CARDHOLDER^2512101");
        while (t1s.length() < 76) t1s.append('0');
        byte[] t1 = t1s.toString().getBytes(StandardCharsets.US_ASCII);
        byte[] t2 = "4111111111111111=2512101000000000".getBytes(StandardCharsets.US_ASCII);
        byte[] swipe = Tlv.concat(Tlv.build(1, t1), Tlv.build(2, t2), Tlv.build(3, new byte[0]));
        check("MSR real-shape swipe has track data, layout lengths only",
                MsrProto.hasTrackData(swipe) && MsrProto.layout(swipe).equals("TLV 1:76 2:33 3:0"));
        MsrProto.Summary sum = MsrProto.summarize(swipe, true);
        String all = String.join("\n", sum.lines());
        check("MSR real-shape: T1/T2 masked, T3 0 bytes, nothing sensitive", t2.length == 33
                && all.contains("T1: 76 bytes") && all.contains("T2: 33 bytes") && all.contains("T3: 0 bytes")
                && all.contains("411111******1111") && !all.contains("4111111111111111") && !all.contains("2512")
                && !all.contains("TEST") && Boolean.TRUE.equals(sum.panMatchT1T2));
        // ICC fallback: SELECT by AID
        eqHex("SELECT AID A0000000031010", "00A4040007 A0000000031010 00", Apdu.selectAid(h("A0000000031010")));
        check("candidate AID list present", Apdu.CANDIDATE_AIDS.length >= 8);
    }

    // ------------------------------------------------------------------ live PICC vectors (coordinator, tap test)
    static void livePicc() throws Exception {
        System.out.println("== live PICC vectors");
        // 43 B: 41 00 07 <UID7> 20 00 00 | 41 02 <ATQA> | 42 02 <xx SAK> | 43 14 <20 B ATS ... 90 00>
        byte[] det = h("410007 04112233445566 200000 41020044 42020020"
                + " 4314 1078807002803180 66B08412016E01830000 9000");
        eq("live DETECT vector is 43 bytes", 43, det.length);
        PiccProto.CardInfo ci = PiccProto.parseDetect(det);
        check("live DETECT: structured, type 'A', ch 0, UID 7 B", ci.structured && ci.type == 0x41 && ci.channel == 0
                && PosilCodec.hex(ci.uid).equals("04112233445566") && PosilCodec.hex(ci.mid).equals("200000"));
        check("live DETECT: ATQA 0044, SAK 0x20 from tag 0x42, ATS 20 B ending 9000",
                PosilCodec.hex(ci.atqa).equals("0044") && ci.sak == 0x20 && PosilCodec.hex(ci.sakRaw).equals("0020")
                        && ci.ats.length == 20 && PosilCodec.hex(ci.ats).endsWith("9000") && ci.sakText().contains("14443-4"));
        check("PICC codes: 0xF319 no card, 0xF37A already removed", PiccProto.codeName(0xF319).startsWith("no card")
                && PiccProto.codeName(0xF37A).contains("non-fatal"));
        eqHex("DETECT [1,0] (live mode)", "41000000 01000000 01000000 00000000",
                PosilCodec.encodeRequest(PosilConst.REQ_PICC_DETECT, 1, PosilCodec.ints(PiccProto.DEFAULT_MODE)));
        eqHex("REMOVE [2,'R',0] (live)", "43000000 02000000 02000000 52000000 00000000",
                PosilCodec.encodeRequest(PosilConst.REQ_PICC_REMOVE, 2, PosilCodec.ints(PiccProto.DEFAULT_REMOVE, 0)));
        // live PPSE FCI: 6F 3E 84 0E 2PAY.SYS.DDF01 A5 2C BF0C 29 61 27 4F 07 A0000000031010 50 0B "VISA DEBITO" 87 01 01 9F12 0B ...
        byte[] fci = h("6F3E 840E325041592E5359532E4444463031 A52C BF0C29 6127 4F07A0000000031010"
                + " 500B 56495341204445424954 4F 870101 9F120B 56495341204445424954 4F 9000");
        Apdu.Resp r = new Apdu.Resp(fci);
        List<String> s = Apdu.fciSummary(r.body);
        check("live PPSE FCI: SW 9000, AID + label 'VISA DEBITO' + priority + preferred name",
                r.sw == 0x9000 && s.contains("AID: A0000000031010") && s.contains("  label: VISA DEBITO")
                        && s.contains("  priority: 1") && s.contains("  preferred name: VISA DEBITO"));
        // unique serials (posild rejects a reused one and never replies)
        Serials ser = new Serials(0x3ffffff0);
        java.util.Set<Integer> seen = new java.util.HashSet<>();
        boolean uniq = true;
        for (int i = 0; i < 100000; i++) { int v = ser.next(); if (v < 0 || !seen.add(v)) uniq = false; }
        check("Serials: 100000 sequential values unique and non-negative (incl. 30-bit wrap)", uniq);
        final Serials shared = new Serials(12345);
        final java.util.Set<Integer> all = java.util.concurrent.ConcurrentHashMap.newKeySet();
        Thread[] ts = new Thread[4];
        for (int t = 0; t < ts.length; t++) {
            ts[t] = new Thread(() -> { for (int i = 0; i < 25000; i++) all.add(shared.next()); });
            ts[t].start();
        }
        for (Thread t : ts) t.join();
        eq("Serials: 4 threads x 25000 -> 100000 distinct", 100000, all.size());
    }

    // ------------------------------------------------------------------ front panel (live bug: colours rotated)
    static void panel() {
        System.out.println("== front panel RGB565 big-endian + sysfs values");
        eqHex("red   -> F8 00", "F800", PanelFormat.pixelBytes(0xFFFF0000));
        eqHex("green -> 07 E0", "07E0", PanelFormat.pixelBytes(0xFF00FF00));
        eqHex("blue  -> 00 1F", "001F", PanelFormat.pixelBytes(0xFF0000FF));
        eqHex("white -> FF FF", "FFFF", PanelFormat.pixelBytes(0xFFFFFFFF));
        eqHex("black -> 00 00", "0000", PanelFormat.pixelBytes(0xFF000000));
        int[] frame = new int[PanelFormat.PW * PanelFormat.PH];
        java.util.Arrays.fill(frame, 0xFFFFFFFF);
        frame[0] = 0xFFFF0000; frame[1] = 0xFF00FF00; frame[2] = 0xFF0000FF;
        frame[frame.length - 1] = 0xFFFF0000;
        byte[] buf = PanelFormat.packFrame(frame);
        eq("frame is 130032 bytes (one write)", 130032, buf.length);
        eqHex("frame starts red, green, blue, white (big-endian)", "F800 07E0 001F FFFF", Arrays.copyOf(buf, 8));
        eqHex("frame ends red", "F800", Arrays.copyOfRange(buf, buf.length - 2, buf.length));
        check("not the old little-endian order (red was 00 F8 -> showed blue)", !(buf[0] == 0x00 && buf[1] == (byte) 0xF8));
        boolean threw = false;
        try { PanelFormat.packFrame(new int[10]); } catch (IllegalArgumentException e) { threw = true; }
        check("packFrame rejects a wrong-size frame", threw);
        check("screen_on values '1' / '0' (no newline)", PanelFormat.screenOnValue(true).equals("1") && PanelFormat.screenOnValue(false).equals("0"));
        check("brightness clamped 0..100, plain decimal", PanelFormat.brightnessValue(42).equals("42")
                && PanelFormat.brightnessValue(150).equals("100") && PanelFormat.brightnessValue(-5).equals("0"));
        int[] b = PanelFormat.parseBrightness("100 MAX:100");
        int[] b2 = PanelFormat.parseBrightness("57\n");
        check("parse brightness '100 MAX:100' and '57'", b[0] == 100 && b[1] == 100 && b2[0] == 57 && b2[1] == -1);
        check("EACCES explained as an image-side permission issue",
                PanelFormat.explainIoError("/sys/class/sublcm/screen_on: open failed: EACCES (Permission denied)").contains("EACCES"));
        check("ENOENT explained", PanelFormat.explainIoError("open failed: ENOENT (No such file or directory)").contains("ENOENT"));
    }
}
