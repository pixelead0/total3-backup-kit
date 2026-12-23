"""Unit tests: seccfg V4 builder/plan, misc, GPT, LP, sparse, redaction, script validation, planner,
boot logo (factory repack + flasher check).
Real-dump tests read the lab box's own dumps (read-only) and are skipped elsewhere."""
import hashlib
import importlib.util
import json
import os
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
from provlib import gpt, lp, misctool, mtkscript, plan, redact, seccfg_v4 as sv4, sparse  # noqa: E402
import fixture  # noqa: E402

BOX = os.path.expanduser("~/clip_total3_backup")
JUNE = os.path.join(BOX, "dump_main")
DIAG = os.path.join(BOX, "diag_20261217")
PKG = os.environ.get("MTK_PKG_ROOT", os.path.join(HERE, "..", "..", "..", "build", "mtkclient-kit"))


def rd(path, n=None):
    with open(path, "rb") as f:
        return f.read(n) if n else f.read()


class SeccfgSynthetic(unittest.TestCase):
    def setUp(self):
        self.hw = fixture.hw_backend()
        self.sw = sv4.mtk_sw_backend()

    def test_build_roundtrip_and_layout(self):
        s = sv4.parse_strict(sv4.build_sector(3, 0, self.hw))
        self.assertEqual(s.state(), (3, 0))
        self.assertTrue(sv4.hash_valid(s, self.hw))
        self.assertFalse(sv4.hash_valid(s, self.sw))
        self.assertEqual(len(sv4.build_sector(3, 0, self.hw)), 0x200)

    def test_unlock_from_stock_locked(self):
        cur = fixture.seccfg(1, 0)[:0x400]
        p = sv4.plan_clean_unlock(cur, [self.sw, self.hw])
        self.assertEqual(p.action, "write")
        self.assertEqual(p.backend.name, "V4")
        new = sv4.parse_strict(p.new_sector)
        self.assertEqual(new.state(), (3, 0))
        self.assertTrue(sv4.hash_valid(new, self.hw))
        self.assertEqual([r for r in sv4.diff_ranges(cur[:0x200], p.new_sector)
                          if not (0x0C <= r[0] and r[1] <= 0x3C)], [])
        ok, why = sv4.verify_written(p.new_sector, p.new_sector, self.hw)
        self.assertTrue(ok, why)

    def test_unlock_from_dmverity_flag(self):
        p = sv4.plan_clean_unlock(fixture.seccfg(3, 1, avb_record=True)[:0x400], [self.sw, self.hw])
        self.assertEqual(p.action, "write")
        self.assertEqual(sv4.parse_strict(p.new_sector).crit, 0)

    def test_noop_when_already_clean(self):
        p = sv4.plan_clean_unlock(fixture.seccfg(3, 0)[:0x400], [self.sw, self.hw])
        self.assertEqual(p.action, "noop")
        self.assertIsNone(p.new_sector)

    def test_refusals(self):
        good = bytearray(fixture.seccfg(1, 0)[:0x400])
        cases = {"magic": (0, b"AND_"), "version": (4, struct.pack("<I", 3)), "size": (8, struct.pack("<I", 0x40)),
                 "lock_state": (0xC, struct.pack("<I", 5)), "flag": (0x10, struct.pack("<I", 7)),
                 "sboot": (0x14, struct.pack("<I", 1)), "endflag": (0x18, b"XXXX"), "gap": (0x100, b"\x01")}
        for name, (off, b) in cases.items():
            bad = bytearray(good)
            bad[off:off + len(b)] = b
            with self.assertRaises(sv4.SeccfgRefuse, msg=name):
                sv4.plan_clean_unlock(bytes(bad), [self.sw, self.hw])
        bad = bytearray(good)
        bad[0x20] ^= 1                                    # hash corrupted -> nothing validates
        with self.assertRaises(sv4.SeccfgRefuse):
            sv4.plan_clean_unlock(bytes(bad), [self.sw, self.hw])
        with self.assertRaises(sv4.SeccfgRefuse):        # wrong unit's key
            sv4.plan_clean_unlock(bytes(good), [self.sw, sv4.AesCbcBackend("V4", b"\x01" * 16, b"\x02" * 16)])

    def test_avb_record(self):
        buf = fixture.seccfg(3, 1, avb_record=True)[:0x400]
        info = sv4.store_info(buf)
        self.assertTrue(info["managed_verity_record"] and info["value_nonzero"])
        z = sv4.zero_avb_value(buf)
        self.assertFalse(sv4.store_info(z)["value_nonzero"])
        self.assertEqual(sv4.diff_ranges(buf, z), [(info["value_offset"], info["value_offset"] + 32)])
        self.assertFalse(sv4.store_info(fixture.seccfg(1, 0)[:0x400])["managed_verity_record"])

    def test_matches_mtkclient_construction(self):
        """With the software key, mtkclient's own SecCfgV4.create('unlock') must equal our builder
        with +0x10=1 byte for byte; the clean unlock differs only in +0x10 and the hash."""
        if not os.path.isdir(os.path.join(PKG, "mtkclient")):
            self.skipTest("mtkclient v2 copy not built")
        sys.path.insert(0, PKG)
        from mtkclient.Library.Hardware.seccfg import SecCfgV4
        from mtkclient.Library.Hardware.hwcrypto_sej import Sej

        class Hwc:
            sej = Sej

        class Cfg:
            gui = None

        class Mtk:
            config = Cfg
        stock = sv4.build_sector(1, 0, self.sw) + bytes(0x200)
        m = SecCfgV4(Hwc, Mtk)
        self.assertTrue(m.parse(stock))
        self.assertEqual(m.hwtype, "SW")
        ok, theirs = m.create("unlock")
        self.assertTrue(ok)
        self.assertEqual(bytes(theirs), sv4.build_sector(3, 1, self.sw))   # stock unlock = (3,1): the bug
        ours = sv4.plan_clean_unlock(stock, [self.sw]).new_sector
        self.assertEqual(sv4.diff_ranges(bytes(theirs), ours)[0][0], 0x10)
        self.assertTrue(all(a >= 0x10 and (b <= 0x14 or a >= 0x1C) for a, b in sv4.diff_ranges(bytes(theirs), ours)))


@unittest.skipUnless(os.path.exists(os.path.join(JUNE, "seccfg.bin")), "lab box dumps not present")
class SeccfgRealDumps(unittest.TestCase):
    def test_june_stock(self):
        b = rd(os.path.join(JUNE, "seccfg.bin"), 0x400)
        s = sv4.parse_strict(b)
        self.assertEqual(s.state(), (1, 0))
        self.assertEqual(sv4.header_bytes(1, 0), b[:0x1C])                 # header rebuilt byte for byte
        self.assertFalse(sv4.store_info(b)["managed_verity_record"])

    def test_dec17_flagged(self):
        b = rd(os.path.join(DIAG, "seccfg.bin"), 0x400)
        s = sv4.parse_strict(b)
        self.assertEqual(s.state(), (3, 1))
        self.assertEqual(sv4.header_bytes(3, 1), b[:0x1C])
        tgt = sv4.header_bytes(3, 0)
        self.assertEqual(sv4.diff_ranges(b[:0x1C], tgt), [(0x10, 0x11)])     # only +0x10 changes
        self.assertTrue(sv4.store_info(b)["managed_verity_record"])

    def test_hash_needs_device_crypto(self):
        """Neither dump's hash validates with mtkclient's software key: the hash is hardware-keyed,
        so the byte-for-byte reproduction can only run on the device (da seccfgclean check)."""
        for d in (JUNE, DIAG):
            b = rd(os.path.join(d, "seccfg.bin"), 0x400)
            self.assertFalse(sv4.hash_valid(sv4.parse_strict(b), sv4.mtk_sw_backend()))
            with self.assertRaises(sv4.SeccfgRefuse):
                sv4.plan_clean_unlock(b, [sv4.mtk_sw_backend()])


class MiscTests(unittest.TestCase):
    def test_build_and_check(self):
        src = fixture.stock_misc()
        n = misctool.build_normal(src, "b")
        info = misctool.decode(n)
        self.assertEqual(misctool.active_slot(info), "b")
        self.assertTrue(info["bootctrl"]["crc_ok"])
        self.assertEqual(misctool.check_flashable(n, src, "b"), [])
        self.assertTrue(misctool.check_flashable(n, src, "a"))
        fb = misctool.with_fastbootd_bcb(n)
        self.assertEqual(fb[:13], b"boot-recovery")
        self.assertEqual(fb[64:64 + 20], b"recovery\n--fastboot\n")
        self.assertEqual(misctool.check_flashable(fb, src, "b", "fastbootd"), [])
        self.assertTrue(misctool.check_flashable(fb, src, "b", "normal"))
        bad = bytearray(n)
        bad[0x9000] ^= 1
        self.assertTrue(misctool.check_flashable(bytes(bad), src, "b"))      # not derived from this unit
        ota = bytearray(n)
        ota[0x1000] = 1
        self.assertTrue(misctool.check_flashable(bytes(ota), src, "b"))

    @unittest.skipUnless(os.path.exists(os.path.join(JUNE, "misc.bin")), "lab box dumps not present")
    def test_real_dumps_and_factory_equivalence(self):
        fpath = os.path.join(HERE, "..", "..", "factory", "lib", "factory.py")
        fac = None
        if os.path.exists(fpath):
            spec = importlib.util.spec_from_file_location("factory_mod", fpath)
            fac = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(fac)
        for d in (JUNE, DIAG):
            m = rd(os.path.join(d, "misc.bin"))
            info = misctool.decode(m)
            self.assertTrue(info["bootctrl"]["crc_ok"])
            self.assertEqual(misctool.active_slot(info), "b")
            for slot in "ab":
                ours = misctool.build_normal(m, slot)
                self.assertEqual(misctool.check_flashable(ours, m, slot), [])
                if fac is not None and hasattr(fac, "misc_patch"):
                    self.assertEqual(ours, fac.misc_patch(m, slot, True), "differs from factory misc_patch")
        self.assertEqual(misctool.decode(rd(os.path.join(DIAG, "misc.bin")))["bcb"]["command"], "bootonce-bootloader")


class GptLpSparse(unittest.TestCase):
    def test_gpt_fixture(self):
        parts, disk = fixture.layout()
        prim, _ = fixture.gpt_bytes(parts, disk)
        g = gpt.parse_gpt(prim)
        self.assertTrue(g.header["entries_crc_ok"])
        self.assertEqual([(p.name, p.start, p.size) for p in g.parts], [(p["name"], p["start"], p["size"]) for p in parts])
        bad = bytearray(prim)
        bad[600] ^= 1
        with self.assertRaises(gpt.GptError):
            gpt.parse_gpt(bytes(bad))

    @unittest.skipUnless(os.path.exists(os.path.join(JUNE, "gpt.bin")), "lab box dumps not present")
    def test_gpt_real_and_model(self):
        g = gpt.load_gpt(os.path.join(JUNE, "gpt.bin"))
        m = gpt.load_layout_json(os.path.join(HERE, "..", "lib", "provlib", "model_k1352_layout.json"))
        self.assertTrue(gpt.same_layout(g, m))
        self.assertEqual(g.get("super").size, 9663676416)

    def test_lp_fixture(self):
        img = fixture.lp_super(96 << 20, fixture.SUPER_GSI_PARTS)
        meta = lp.parse_lp(img)
        rs = lp.live_ranges(meta, len(img))
        self.assertEqual(rs, [(0, 25 << 20), (84 << 20, 10 << 20)])
        bad = bytearray(img)
        bad[12288 + 300] ^= 1
        with self.assertRaises(lp.LpError):
            lp.parse_lp(bytes(bad))

    @unittest.skipUnless(os.path.exists(os.path.join(DIAG, "super_head1m.bin")), "lab box dumps not present")
    def test_lp_real(self):
        meta = lp.parse_lp(os.path.join(DIAG, "super_head1m.bin"))
        self.assertEqual(meta["first_logical_byte"], 1 << 20)
        self.assertIn("system_b", {p["name"] for s in meta["slots"] for p in s["partitions"]})

    def test_sparse_roundtrip(self):
        data = bytearray(64 * 4096)
        data[4096:8192] = b"\xAA" * 4096
        data[40 * 4096:41 * 4096] = b"\x55" * 4096
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "s.img")
            sparse.write_sparse(p, bytes(data))
            im = sparse.open_image(p)
            self.assertEqual(im.kind, "sparse")
            self.assertEqual(im.read(0, len(data)), bytes(data))
            self.assertEqual(im.read(4000, 300), bytes(data[4000:4300]))
            self.assertEqual(im.covered(), [(4096, 4096), (40 * 4096, 4096)])


class RedactAndScripts(unittest.TestCase):
    def test_redaction(self):
        meid, socid = fixture.FAKE_MEID.upper(), fixture.FAKE_SOCID.upper()
        for line in ["Preloader - ME_ID:\t\t\t" + meid, "Preloader - SOC_ID:\t\t\t" + socid,
                     "DAXFlash - EMMC CID:        " + fixture.FAKE_CID, '{"meid": "%s", "socid": "x"}' % meid,
                     "xflashext - MEID        : " + meid.lower(), "HRID        : " + "ab" * 16]:
            out = redact.redact(line)
            for secret in (meid, meid.lower(), socid, fixture.FAKE_CID, "ab" * 16):
                self.assertNotIn(secret, out, line)
        self.assertEqual(redact.redact("CLIP-WSLICE OK tag=super#0001"), "CLIP-WSLICE OK tag=super#0001")
        self.assertEqual(redact.redact("Preloader - HW code:\t\t\t0x707"), "Preloader - HW code:\t\t\t0x707")
        self.assertTrue(redact.unit_id_from_meid(bytes.fromhex(fixture.FAKE_MEID)).startswith("k1352-"))

    def test_unit_id_same_on_both_sides(self):
        sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "mtkclient", "patches"))   # the repo keeps clip_ext.py there
        import clip_ext
        m = bytes.fromhex(fixture.FAKE_MEID)
        self.assertEqual(clip_ext.unit_id_from_meid(m), redact.unit_id_from_meid(m))

    def test_validate(self):
        parts, disk = fixture.layout()
        g = gpt.parse_gpt(fixture.gpt_bytes(parts, disk)[0])
        ok = ["da expectunit k1352-0011", "r super /tmp/x --offset 0x0 --length 0x1000", "reset"]
        self.assertTrue(mtkscript.validate(ok))
        sup = g.get("super")
        self.assertTrue(mtkscript.validate(["wo 0x%x 0x1000 /tmp/c" % sup.start], gpt=g))
        bads = [["r super  /tmp/x"], [" reset"], ["reset "], [""], ["da seccfg unlock"], ["e userdata"],
                ["w preloader /tmp/p"], ["w lk_a /tmp/lk"], ["r super /tmp/has space"],
                ["da wslice gpt /tmp/x 0x0 0x0 0x200 %s --journal /tmp/j --tag t" % ("0" * 64)]]
        for b in bads:
            with self.assertRaises(mtkscript.ScriptError, msg=repr(b)):
                mtkscript.validate(b)
        with self.assertRaises(mtkscript.ScriptError):                       # wo outside a writable part
            mtkscript.validate(["wo 0x%x 0x1000 /tmp/c" % g.get("lk_a").start], gpt=g)
        with self.assertRaises(mtkscript.ScriptError):                       # wo straddling two partitions
            mtkscript.validate(["wo 0x%x 0x2000 /tmp/c" % (sup.end - 0x1000)], gpt=g)

    @unittest.skipUnless(os.path.isdir(os.path.join(PKG, "mtkclient")), "v2 not built")
    def test_parsecheck_real_parser(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "a.mtks")
            open(p, "w").write("da seccfgclean unlock --result /tmp/r.json\nda reboot home\nr gpt /tmp/g.bin\n")
            ok, out = mtkscript.parsecheck(p, PKG)
            self.assertTrue(ok, out)
            open(p, "w").write("da seccfgclean nope --result /tmp/r.json\n")
            ok, out = mtkscript.parsecheck(p, PKG)
            self.assertFalse(ok)


class ClipExtEdges(unittest.TestCase):
    """DA-side command edge paths, with a minimal in-memory adapter."""

    class Dev:
        def __init__(self, xflash=True, seccfg=None):
            self.xflash, self.writes = xflash, []
            self.mem = bytearray(1 << 20)
            if seccfg:
                self.mem[0x10000:0x10000 + len(seccfg)] = seccfg
            self.calls = []

        def is_xflash(self):
            return self.xflash

        def partition(self, name):
            self.calls.append(name)
            return {"seccfg": (0x10000, 0x10000), "misc": (0x20000, 0x80000)}.get(name)

        def read(self, a, n):
            return bytes(self.mem[a:a + n])

        def write(self, a, d):
            self.writes.append((a, len(d)))
            self.mem[a:a + len(d)] = d
            return True

        def crypto_backends(self):
            return [sv4.mtk_sw_backend(), fixture.hw_backend()]

    def setUp(self):
        sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "mtkclient", "patches"))   # the repo keeps clip_ext.py there
        import clip_ext
        self.ce = clip_ext
        self.t = tempfile.mkdtemp()

    def ns(self, **kw):
        import argparse
        return argparse.Namespace(**kw)

    def test_check_refusal_does_not_end_session(self):
        r = os.path.join(self.t, "r.json")
        d = self.Dev(xflash=False)
        self.ce.cmd_seccfgclean(d, self.ns(action="check", result=r, file=None, zero_avb_record=False))
        self.assertEqual(json.load(open(r))["status"], "REFUSED")
        self.assertEqual(d.calls, [])                   # stopped right there
        with self.assertRaises(SystemExit) as cm:
            self.ce.cmd_seccfgclean(d, self.ns(action="unlock", result=r, file=None, zero_avb_record=False))
        self.assertEqual(cm.exception.code, 6)

    def test_unlock_check_noop_paths(self):
        r = os.path.join(self.t, "r.json")
        d = self.Dev(seccfg=fixture.seccfg(1, 0)[:0x400])
        self.ce.cmd_seccfgclean(d, self.ns(action="check", result=r, file=None, zero_avb_record=False))
        j = json.load(open(r))
        self.assertEqual((j["status"], j["action"], j["hwtype"], j["reproduce_ok"]), ("CHECKED", "write", "V4", True))
        self.assertEqual(d.writes, [])
        self.ce.cmd_seccfgclean(d, self.ns(action="unlock", result=r, file=None, zero_avb_record=False))
        self.assertEqual(json.load(open(r))["status"], "WROTE-VERIFIED")
        self.assertEqual(d.writes, [(0x10000, 0x200)])
        self.ce.cmd_seccfgclean(d, self.ns(action="unlock", result=r, file=None, zero_avb_record=False))
        self.assertEqual(json.load(open(r))["status"], "NOOP")
        self.assertEqual(len(d.writes), 1)
        f = os.path.join(self.t, "stock.bin")
        open(f, "wb").write(fixture.seccfg(1, 0)[:0x400])
        self.ce.cmd_seccfgclean(d, self.ns(action="verifyfile", result=r, file=f, zero_avb_record=False))
        self.assertEqual(json.load(open(r))["status"], "VALID")
        open(f, "wb").write(fixture.seccfg(1, 0, key_backend=sv4.AesCbcBackend("V4", b"\x07" * 16, b"\0" * 16))[:0x400])
        with self.assertRaises(SystemExit):
            self.ce.cmd_seccfgclean(d, self.ns(action="verifyfile", result=r, file=f, zero_avb_record=False))

    def test_checkpart(self):
        d = self.Dev()
        d.mem[0x20000:0x20000 + 4096] = b"\x42" * 4096
        good = hashlib.sha256(b"\x42" * 4096).hexdigest()
        self.ce.cmd_checkpart(d, self.ns(part="misc", slice_len="0x1000", sha256=good))
        with self.assertRaises(SystemExit) as cm:
            self.ce.cmd_checkpart(d, self.ns(part="misc", slice_len="0x1000", sha256="0" * 64))
        self.assertEqual(cm.exception.code, 7)
        self.assertEqual(d.writes, [])

    def test_wslice_refusals_write_nothing(self):
        src = os.path.join(self.t, "img")
        open(src, "wb").write(b"\x11" * 4096)
        j = os.path.join(self.t, "j")
        good = hashlib.sha256(b"\x11" * 4096).hexdigest()
        d = self.Dev()
        for kw in ({"part": "misc", "part_off": "0x7f000", "slice_len": "0x2000", "sha256": good},   # bounds
                   {"part": "misc", "part_off": "0x0", "slice_len": "0x1000", "sha256": "0" * 64},  # source changed
                   {"part": "gptx", "part_off": "0x0", "slice_len": "0x1000", "sha256": good},      # no partition
                   {"part": "misc", "part_off": "0x100", "slice_len": "0x1000", "sha256": good}):   # alignment
            with self.assertRaises(SystemExit) as cm:
                self.ce.cmd_wslice(d, self.ns(src=src, src_off="0x0", journal=j, tag="t", retries="1",
                                              cmpfirst=False, **kw))
            self.assertEqual(cm.exception.code, 4, kw)
        self.assertEqual(d.writes, [])
        self.ce.cmd_wslice(d, self.ns(part="misc", src=src, src_off="0x0", part_off="0x0", slice_len="0x1000",
                                      sha256=good, journal=j, tag="ok", retries="1", cmpfirst=True))
        self.ce.cmd_wslice(d, self.ns(part="misc", src=src, src_off="0x0", part_off="0x0", slice_len="0x1000",
                                      sha256=good, journal=j, tag="ok2", retries="1", cmpfirst=True))
        self.assertEqual(len(d.writes), 1)              # second one: equal-skip, no write
        recs = [json.loads(x) for x in open(j)]
        self.assertTrue(recs[-1].get("skipped_equal"))


class DeltaModel(unittest.TestCase):
    def test_model_and_filter(self):
        from provlib import delta
        from provlib.unit import Unit
        with tempfile.TemporaryDirectory() as t:
            u = Unit("k1352-test", root=t)
            os.makedirs(u.p("sessions", "s1"))
            os.makedirs(u.p("sessions", "s2"))
            J1, J2 = u.p("sessions", "s1", "journal.old.jsonl"), u.p("sessions", "s2", "journal.jsonl")

            def rec(j, part, off, ln, sha, t_, st="ok"):
                with open(j, "a") as f:
                    f.write(json.dumps({"part": part, "part_off": hex(off), "length": hex(ln), "sha256": sha,
                                        "status": st, "time": t_, "tag": "x"}) + "\n")
            rec(J1, "super", 0, 16, "A0", 1)
            rec(J1, "super", 16, 16, "A1", 1)
            rec(J1, "vbmeta_b", 0, 8, "V", 1)
            rec(J2, "super", 16, 16, "B1", 5)           # newer write wins
            rec(J2, "super", 8, 16, "X", 3)             # overlaps both A0 and A1 at t=3 ...
            rec(J1, "super", 0, 16, "A0", 4)            # ... A0 re-written at t=4
            m = delta.device_model(u)
            self.assertEqual({o: v[1] for o, v in m["super"].items()}, {0: "A0", 16: "B1"})
            self.assertEqual(m["vbmeta_b"][0][1], "V")
            with open(J2, "a") as f:
                f.write(json.dumps({"part": "vbmeta_b", "status": "invalidate", "time": 9}) + "\n")
            self.assertNotIn("vbmeta_b", delta.device_model(u))
            ops = [{"part": "super", "part_off": 0, "length": 16, "sha256": "A0", "tag": "s0"},
                   {"part": "super", "part_off": 16, "length": 16, "sha256": "C1", "tag": "s1"},
                   {"part": "misc", "part_off": 0, "length": 8, "sha256": "M", "tag": "m"},
                   {"part": "metadata", "part_off": 0, "length": 8, "sha256": "Z", "tag": "w"}]
            keep, skip = delta.filter_ops(ops, delta.device_model(u))
            self.assertEqual([o["tag"] for o in keep], ["s1", "m", "w"])
            self.assertEqual([o["tag"] for o in skip], ["s0"])
            keep, skip = delta.filter_ops(ops, delta.device_model(u), no_wipe=True)
            self.assertEqual([o["tag"] for o in keep], ["s1", "m"])


class Planner(unittest.TestCase):
    def test_slices_coverage_and_order(self):
        with tempfile.TemporaryDirectory() as t:
            img = fixture.lp_super(96 << 20, fixture.SUPER_GSI_PARTS)
            p = os.path.join(t, "super.img")
            open(p, "wb").write(img)
            cov = lp.live_ranges(lp.parse_lp(img), len(img))
            ops, size = plan.plan_image("super", 96 << 20, p, 8 << 20, "super", cov, metadata_last=True)
            offs = [o["part_off"] >> 20 for o in ops]
            self.assertEqual(offs, [8, 16, 24, 80, 88, 0])                  # LP metadata slice last
            for o in ops:
                self.assertEqual(o["sha256"], hashlib.sha256(img[o["part_off"]:o["part_off"] + o["length"]]).hexdigest())
            st = plan.OpState(os.path.join(t, "state.json"), ops)
            j = os.path.join(t, "j.jsonl")
            open(j, "w").write(json.dumps({"tag": ops[0]["tag"], "sha256": ops[0]["sha256"], "status": "ok"}) + "\n"
                               + json.dumps({"tag": ops[1]["tag"], "sha256": "0" * 64, "status": "ok"}) + "\n"
                               + '{"tag": "torn')
            st.merge_journal(j)
            self.assertEqual([o["tag"] for o in st.pending()], [o["tag"] for o in ops[1:]])
            st.save()
            st2 = plan.OpState(os.path.join(t, "state.json"), ops)                # resume keeps progress
            self.assertEqual(len(st2.pending()), len(ops) - 1)
            ops2, _ = plan.plan_image("super", 96 << 20, p, 4 << 20, "super", cov)
            st3 = plan.OpState(os.path.join(t, "state.json"), ops2)               # new plan resets
            self.assertEqual(len(st3.pending()), len(ops2))
            with self.assertRaises(ValueError):
                plan.plan_image("vbmeta_a", 4096, p, 8 << 20, "x")


def _load_factory():
    spec = importlib.util.spec_from_file_location("clip_factory", fixture.FACTORY_PY)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


FACTORY = _load_factory()


class BootLogo(unittest.TestCase):
    """factory.py 'logo' (PNG decode, frame, repack) and images.logo_check (the flasher's own check)."""

    def _dec(self, t, data):
        p = os.path.join(t, "x.png")
        open(p, "wb").write(data)
        return FACTORY.png_read(p)

    def test_png_decoder(self):
        w, h = 5, 4
        rgba = bytes(v for y in range(h) for x in range(w)
                     for v in ((x * 50) & 255, (y * 60) & 255, (x * y * 13) & 255, 255 - x * 10))
        px = [rgba[i * 4:i * 4 + 4] for i in range(w * h)]
        with tempfile.TemporaryDirectory() as t:
            for flt in ((0,), (1,), (2,), (3,), (4,), (4, 1, 3, 2)):            # every row filter type
                self.assertEqual(self._dec(t, fixture.png_rgba(w, h, rgba, flt)), (w, h, rgba), flt)
            rows = [b"".join(px[y * w + x][:3] for x in range(w)) for y in range(h)]           # RGB
            self.assertEqual(self._dec(t, fixture.png_encode(w, h, rows, ct=2, filters=(4, 3))),
                             (w, h, b"".join(p[:3] + b"\xff" for p in px)))
            rows = [bytes(v for x in range(w) for c in px[y * w + x] for v in (c, 0x5A)) for y in range(h)]
            self.assertEqual(self._dec(t, fixture.png_encode(w, h, rows, ct=6, bd=16, filters=(1, 4))),
                             (w, h, rgba))                                    # 16-bit: high byte kept
            rows = [bytes(v for x in range(w) for v in (x * 40, 200)) for y in range(h)]        # grey + alpha
            self.assertEqual(self._dec(t, fixture.png_encode(w, h, rows, ct=4, filters=(2,))),
                             (w, h, bytes(v for y in range(h) for x in range(w) for v in (x * 40,) * 3 + (200,))))
            plte, trns = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 9, 9, 9]), bytes([255, 128])
            idx = [[(x + y) % 4 for x in range(w)] for y in range(h)]           # 2-bit palette + tRNS
            rows = []
            for r in idx:
                b = bytearray((w * 2 + 7) // 8)
                for x, v in enumerate(r):
                    b[x // 4] |= v << (6 - 2 * (x % 4))
                rows.append(bytes(b))
            want = b"".join(plte[v * 3:v * 3 + 3] + bytes([trns[v] if v < 2 else 255]) for r in idx for v in r)
            self.assertEqual(self._dec(t, fixture.png_encode(w, h, rows, ct=3, bd=2, plte=plte, trns=trns)),
                             (w, h, want))
            bad = bytearray(fixture.png_rgba(w, h, rgba))
            bad[40] ^= 1                                                         # breaks a chunk CRC
            with self.assertRaises(ValueError):
                self._dec(t, bytes(bad))
            with self.assertRaises(ValueError):
                self._dec(t, b"GIF89a" + bytes(64))

    def test_frame_centre_alpha_background(self):
        w, h = 4, 6
        px = bytearray(bytes((200, 10, 20, 255)) * (w * h))
        px[4 * 5 + 3] = 0                                                       # (1,1) transparent
        px[4 * 6 + 3] = 128                                                     # (2,1) half
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "l.png")
            open(p, "wb").write(fixture.png_rgba(w, h, bytes(px)))
            frame, info = FACTORY.logo_frame(p, 16, 24, "#102030")
            self.assertEqual(len(frame), 16 * 24 * 4)
            self.assertEqual((info["placed_at"], info["alpha_blended_pixels"]), ([6, 9], 2))

            def at(x, y):
                return frame[(y * 16 + x) * 4:(y * 16 + x) * 4 + 4]
            self.assertEqual(at(0, 0), bytes((0x30, 0x20, 0x10, 255)))         # background, stored BGRA
            self.assertEqual(at(6, 9), bytes((20, 10, 200, 255)))              # the PNG's corner
            self.assertEqual(at(7, 10), bytes((0x30, 0x20, 0x10, 255)))        # transparent -> background

            def half(c, b):
                return (c * 128 + b * 127 + 127) // 255
            self.assertEqual(at(8, 10), bytes((half(20, 0x30), half(10, 0x20), half(200, 0x10), 255)))
            self.assertEqual(FACTORY.logo_frame(p, 16, 24, "auto")[1]["background"], "#c80a14")  # top-left px
            with self.assertRaises(ValueError):
                FACTORY.logo_frame(p, 3, 24)                                    # larger than the screen
            with self.assertRaises(ValueError):
                FACTORY.logo_frame(p, 16, 24, "blue")

    def test_repack_and_flasher_check(self):
        from provlib import images
        F = FACTORY
        stock = fixture.stock_logo("b")
        self.assertEqual(F.logo_build(stock, {}, len(stock)), stock)            # identity repack = stock bytes
        frame = fixture.logo_raw(7)
        new = F.logo_build(stock, {0: frame, 3: frame}, len(stock))
        self.assertEqual(len(new), len(stock))
        self.assertEqual((fixture.logo_entry(new, 0), fixture.logo_entry(new, 3)), (frame, frame))
        for i in (1, 2, 4):
            self.assertEqual(fixture.logo_entry(new, i), fixture.logo_entry(stock, i))
        with tempfile.TemporaryDirectory() as t:
            bk, a = os.path.join(t, "bk.bin"), os.path.join(t, "a.img")
            open(bk, "wb").write(stock)

            def check(img):
                open(a, "wb").write(img)
                return images.logo_check(a, bk, len(stock))
            r = check(new)
            self.assertTrue(r["ok"], r)
            self.assertEqual((r["changed"], r["boot_entries"], r["stock"]), ([0, 3], [0, 3], False))
            r = check(stock)
            self.assertTrue(r["ok"] and r["stock"], r)
            for img, why in ((F.logo_build(stock, {1: frame}, len(stock)), "entries 1 differ"),   # not the logo
                             (F.logo_build(stock, {0: frame[:-4]}, len(stock)), "decodes to"),     # wrong size
                             (fixture.stock_logo("a"), "signature blocks"),       # the other slot's image
                             (new[:-1] + b"\x01", "after the signature"),
                             (new + bytes(512), "the partition"),
                             (bytes(len(stock)), "not an MTK logo")):
                r = check(img)
                self.assertFalse(r["ok"], why)
                self.assertIn(why, r["why"])

    def test_factory_logo_command(self):
        import subprocess
        from provlib import images
        with tempfile.TemporaryDirectory() as t:
            bk = os.path.join(t, "logo_b.bin")
            open(bk, "wb").write(fixture.stock_logo("b"))
            png, out, prev = os.path.join(t, "l.png"), os.path.join(t, "o.img"), os.path.join(t, "p.png")
            open(png, "wb").write(fixture.png_rgba(4, 6, bytes((1, 2, 3, 255)) * 24))

            def run(*args):
                return subprocess.run([sys.executable, "-I", fixture.FACTORY_PY, "logo", bk, out] + list(args),
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            r = run("--png", png, "--size", "16x24", "--preview", prev)
            self.assertEqual(r.returncode, 0, r.stderr)
            res = json.loads(r.stdout)
            self.assertEqual((res["mode"], res["replaced"], res["background"]), ("custom", [0, 3], "#010203"))
            self.assertTrue(images.logo_check(out, bk, 1 << 20)["ok"])
            w, h, rgba = FACTORY.png_read(prev)                                 # preview = entry 0 decoded back
            self.assertEqual((w, h, rgba[:4]), (16, 24, bytes((1, 2, 3, 255))))
            r = run("--stock", "--size", "16x24")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(rd(out), rd(bk))
            r = run("--png", png)                                               # 720x1600 != the toy logo
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(b"not 720x1600x4", r.stderr)

    @unittest.skipUnless(os.path.exists(os.path.join(JUNE, "logo_b.bin")), "lab box dumps not present")
    def test_real_june_logos(self):
        import subprocess
        from provlib import images
        for s in "ab":
            stock = rd(os.path.join(JUNE, "logo_%s.bin" % s))
            self.assertEqual(len(FACTORY.logo_parse(stock)["blobs"]), 60)
            self.assertEqual(FACTORY.logo_build(stock, {}, len(stock)), stock)  # identity repack, byte for byte
        with tempfile.TemporaryDirectory() as t:
            png, out = os.path.join(t, "l.png"), os.path.join(t, "logo_b.img")
            rgba = bytes(v for y in range(100) for x in range(200)
                         for v in ((255, 255, 255, 255) if (x // 20 + y // 20) % 2 else (0, 120, 255, 255)))
            open(png, "wb").write(fixture.png_rgba(200, 100, rgba, (4,)))
            r = subprocess.run([sys.executable, "-I", fixture.FACTORY_PY, "logo", os.path.join(JUNE, "logo_b.bin"),
                                out, "--png", png, "--bg", "#000000"], stdout=subprocess.PIPE, check=True)
            self.assertEqual(json.loads(r.stdout)["replaced"], [0, 38])
            chk = images.logo_check(out, os.path.join(JUNE, "logo_b.bin"), 10 << 20)
            self.assertTrue(chk["ok"], chk)
            self.assertEqual(chk["changed"], [0, 38])
            e0 = fixture.logo_entry(rd(out), 0)
            self.assertEqual(len(e0), 720 * 1600 * 4)
            self.assertEqual(e0[:4], bytes((0, 0, 0, 255)))                    # black background
            c = (750 * 720 + 260) * 4                                           # the PNG's top-left pixel
            self.assertEqual(e0[c:c + 4], bytes((255, 120, 0, 255)))           # (0,120,255) stored BGRA
            r = images.logo_check(out, os.path.join(JUNE, "logo_a.bin"), 10 << 20)
            self.assertFalse(r["ok"])                                           # never cross the slots



class Interrupt(unittest.TestCase):
    """Ctrl-C: an mtkclient still waiting for the unit must not stay behind (it would run its writes at the next
    plug-in, 2026-12-22); one that has caught the unit in a write stage must not be killed."""
    def interrupt(self, stage, caught, name="mtkp-fake"):
        import subprocess
        import types
        from provlib import cli
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", name], start_new_session=True)
            try:
                with open(os.path.join(d, "mtkp.pid"), "w") as f:
                    f.write("%d\n" % p.pid)
                sp, said = os.path.join(d, "status.json"), []
                with open(sp, "w") as f:
                    json.dump({"session_dir": d, "caught": caught}, f)
                con = types.SimpleNamespace(status_path=sp, warn=said.append, info=said.append, human=said.append)
                cli._on_interrupt(types.SimpleNamespace(console=con, stage=stage))
                try:
                    p.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
                return p.poll() is None, " ".join(said)
            finally:
                if p.poll() is None:
                    p.kill()
                p.wait()

    def test_waiting_is_stopped_in_every_stage(self):
        for stage in ("identify", "backup", "flash", "restore", "all"):
            alive, said = self.interrupt(stage, False)
            self.assertFalse(alive, stage)
            self.assertIn("stopped mtkclient", said)

    def test_caught_is_stopped_only_when_reading(self):
        self.assertFalse(self.interrupt("backup", True)[0])
        for stage in ("flash", "restore", "all"):
            alive, said = self.interrupt(stage, True)
            self.assertTrue(alive, stage)
            self.assertIn("STILL RUNNING", said)

    def test_another_process_with_that_pid_is_left_alone(self):
        self.assertEqual(self.interrupt("flash", False, name="something-else"), (True, ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
