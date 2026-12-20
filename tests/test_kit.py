"""End-to-end tests of ./kit against the fake mtkp (no device). Each test builds a fresh fake K1352 (a
factory-stock unit: seccfg locked (1,0)) and a private CLIP_UNITS_ROOT, then runs the real commands
through the real runner, the real patched-mtkclient parser (parse-checks) and the real clip_ext.py."""
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(REPO, "lib"))
import fixture  # noqa: E402
from kitlib import misctool, redact  # noqa: E402

MiB = 1 << 20
KIT = os.path.join(REPO, "kit")
UID = redact.unit_id_from_meid(bytes.fromhex(fixture.FAKE_MEID))
PKG = os.environ.get("MTK_PKG_ROOT", os.path.join(REPO, "build", "mtkclient-kit"))


def sha(b):
    return hashlib.sha256(b).hexdigest()


class KitE2E(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kit_")
        self.units = os.path.join(self.tmp, "units")
        self.dev = os.path.join(self.tmp, "dev")
        bind = os.path.join(self.tmp, "bin")
        os.makedirs(bind)
        p = os.path.join(bind, "adb")
        open(p, "w").write('#!/bin/sh\nexec %s %s adb "$@"\n' % (sys.executable, os.path.join(HERE, "fake_tools.py")))
        os.chmod(p, 0o755)
        # The fake mtkp imports the patched mtkclient, so it needs the venv's packages: run it with this
        # interpreter, not with whatever 'python3' is first in PATH (its shebang; on macOS that is another one).
        m = os.path.join(bind, "mtkp")
        open(m, "w").write('#!/bin/sh\nexec %s %s "$@"\n' % (sys.executable, os.path.join(HERE, "fake_mtkp.py")))
        os.chmod(m, 0o755)
        self.env = dict(os.environ, CLIP_UNITS_ROOT=self.units, FAKE_MTK_DIR=self.dev, MTK_PKG_ROOT=PKG,
                        MTKP=m, ADB=p, KIT_PYTHON=sys.executable,
                        CLIP_PRELOADER=os.path.join(self.tmp, "no-reference-preloader.bin"),
                        PYTHONDONTWRITEBYTECODE="1", FAKE_AUTOPOWER="1", KIT_ALLOW_OTHER_MTK="1", CLIP_POLL_SECS="0.2",
                        CLIP_USB_SYSFS=os.path.join(self.tmp, "usb"))
        os.makedirs(self.env["CLIP_USB_SYSFS"])

    def tearDown(self):
        if os.environ.get("KEEP_TMP") != "1":
            shutil.rmtree(self.tmp, ignore_errors=True)

    def run_kit(self, *args, ok=True):
        cmd = [KIT] + list(args) + ["--yes", "--unplug-grace", "0", "--wait-timeout", "25", "--force-low-battery"]
        p = subprocess.run(cmd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900)
        out = p.stdout.decode(errors="replace")
        with open(os.path.join(self.tmp, "transcript.txt"), "a") as f:
            f.write("\n$ kit %s\n%s" % (" ".join(args), out))
        if ok is not None:
            self.assertEqual(p.returncode == 0, ok, "kit %s rc=%d\n%s" % (args, p.returncode, out[-4000:]))
        return p.returncode, out

    def test_ctrl_c_stops_the_mtkclient_it_started(self):
        """Ctrl-C on a read-only command must not leave mtkclient behind (it would fight the next run)."""
        import glob, signal, time
        slow = os.path.join(self.tmp, "bin", "mtkp_slow")
        open(slow, "w").write('#!/bin/sh\nexec %s -c "import time; time.sleep(600)" mtkp-slow "$@"\n' % sys.executable)
        os.chmod(slow, 0o755)
        env = dict(self.env, MTKP=slow)
        p = subprocess.Popen([KIT, "identify", "--yes", "--unplug-grace", "0", "--force-low-battery"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        pidfile = None
        for _ in range(150):
            hits = glob.glob(os.path.join(self.units, ".staging", "*", "*", "mtkp.pid"))
            if hits and os.path.getsize(hits[0]):
                pidfile = hits[0]
                break
            time.sleep(0.2)
        self.assertTrue(pidfile, "the runner never started mtkp")
        child = int(open(pidfile).read())
        os.kill(child, 0)                                   # alive
        p.send_signal(signal.SIGINT)
        out = p.communicate(timeout=30)[0].decode(errors="replace")
        self.assertEqual(p.returncode, 130, out)
        self.assertIn("stopped mtkclient (pid %d)" % child, out)
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)

    def state(self):
        return json.load(open(os.path.join(self.dev, "state.json")))

    def part(self, name, n=None):
        return fixture.read_part(self.dev, name, n)

    def poke(self, name, data, at=0):
        model = json.load(open(os.path.join(self.dev, "model.json")))
        p = {x["name"]: x for x in model["layout"]}[name]
        with open(os.path.join(self.dev, "emmc.img"), "r+b") as f:
            f.seek(p["start"] + at)
            f.write(data)

    def emmc_sha(self):
        return sha(open(os.path.join(self.dev, "emmc.img"), "rb").read())

    def unit_dir(self):
        return os.path.join(self.units, UID)

    def assert_no_identifiers(self):
        secrets = [fixture.FAKE_MEID, fixture.FAKE_MEID.upper(), fixture.FAKE_SOCID, fixture.FAKE_SOCID.upper(),
                   fixture.FAKE_CID]
        for path in glob.glob(os.path.join(self.units, "**"), recursive=True) + [os.path.join(self.tmp, "transcript.txt")]:
            if os.path.isfile(path) and os.path.getsize(path) < 64 * MiB:
                data = open(path, "rb").read()
                for s in secrets:
                    self.assertNotIn(s.encode(), data, "identifier leaked into %s" % path)
            self.assertFalse(os.path.basename(path) in ("hwparam.json", ".state"), "unscrubbed %s" % path)

    def fresh_backup(self):
        fixture.make_device(self.dev)
        self.run_kit("identify")
        self.run_kit("backup")

    # ------------------------------------------------------------------------------------------
    def test_fresh_unit_day1_is_read_only(self):
        fixture.make_device(self.dev)                    # factory stock: seccfg locked (1,0)
        before = self.emmc_sha()
        rc, out = self.run_kit("identify")
        self.assertIn("dumped preloader", out)
        self.assertIn("seccfg is LOCKED (1)", out)
        self.assertIn("hardware ids match the reference unit", out)
        info = json.load(open(os.path.join(self.unit_dir(), "unit.json")))
        self.assertTrue(info["preloader"].endswith("preloader/preloader_sram_dump.bin"), info["preloader"])
        self.assertEqual(info["hardware_differs_from_reference"], {})
        self.assertEqual(info["hardware"]["hw_subcode"], "0x8a00")
        self.assertIn("boot1", info["preloaders"])
        self.assertEqual(info["preloaders"]["boot1"]["sha256"], info["preloaders"]["sram_dump"]["sha256"])
        self.assertEqual(self.state()["dumps"], 1)

        rc, out = self.run_kit("backup")
        bk = os.path.join(self.unit_dir(), "backup")
        for f in ("SHA256SUMS", "BACKUP_INFO", "KIT_INFO", "gpt.bin", "gpt_backup.bin", "boot1.bin", "super.bin"):
            self.assertTrue(os.path.exists(os.path.join(bk, f)), f)
        for p in fixture.layout()[0]:
            if p["name"] in ("userdata", "mrdump"):
                self.assertFalse(os.path.exists(os.path.join(bk, p["name"] + ".bin")))
                continue
            self.assertEqual(sha(open(os.path.join(bk, p["name"] + ".bin"), "rb").read()), sha(self.part(p["name"])),
                             p["name"])
        self.assertRegex(out, r"\[backup\] \[#{24}\] 100%  [0-9.]+/[0-9.]+ GiB  (\d+)/\1 reads  in ")   # progress summary
        kinfo = open(os.path.join(bk, "KIT_INFO")).read()
        self.assertIn("seccfg_at_backup=lock_state=1 +0x10=0", kinfo)
        self.assertIn("preloader=preloader_sram_dump.bin", kinfo)

        rc, out = self.run_kit("verify-backup")
        self.assertIn(", 0 MISMATCH", out)
        self.assertIn(", 0 volatile changed", out)
        self.assertRegex(out, r"\[verify-backup\] \[#{24}\] 100%")
        self.assertFalse(glob.glob(os.path.join(self.unit_dir(), "verify", "*", "*.0000")), "re-reads not removed")

        rc, out = self.run_kit("status")
        self.assertIn("SAFE TO MODIFY THIS UNIT: NO. Missing: second copy", out)
        rc, out = self.run_kit("copy", "--to", os.path.join(self.unit_dir(), "inside"), ok=False)
        self.assertIn("the copy must live outside", out)            # inside the unit's own folder: refused
        other = os.path.join(self.tmp, "backup_of_the_backup")   # same disk: counts (K15)
        os.makedirs(other)
        rc, out = self.run_kit("copy", "--to", other)
        self.assertNotIn("filesystem", out)
        self.assertIn("copy verified", out)
        rc, out = self.run_kit("verify-backup", "--backup-dir", os.path.join(other, UID, "backup"))
        self.assertIn("all ", out)
        rc, out = self.run_kit("status")
        self.assertIn("SAFE TO MODIFY THIS UNIT: yes", out)          # any verified copy at another path counts

        self.assertEqual(self.emmc_sha(), before, "a read-only command wrote to the unit")
        self.assertEqual(self.state().get("writes", []), [])
        self.assert_no_identifiers()

    def test_verify_backup_flags_changes(self):
        self.fresh_backup()
        self.poke("nvdata", b"modem-calibration-changed")          # volatile: a warning
        rc, out = self.run_kit("verify-backup")
        self.assertIn("volatile partitions changed", out)
        self.poke("lk_a", b"NOT-STOCK-LK")                            # non-volatile: a failure
        rc, out = self.run_kit("verify-backup", ok=False)
        self.assertIn("MISMATCH", out)
        self.assertIn("lk_a", out)
        self.assertIn("Do NOT modify the unit", out)

    def test_offline_verify_catches_disk_corruption(self):
        self.fresh_backup()
        self.run_kit("verify-backup", "--offline")
        with open(os.path.join(self.unit_dir(), "backup", "boot_b.bin"), "r+b") as f:
            f.seek(100)
            f.write(b"bitrot")
        rc, out = self.run_kit("verify-backup", "--offline", ok=False)
        self.assertIn("boot_b.bin", out)

    def test_other_unit_is_refused(self):
        self.fresh_backup()
        shutil.rmtree(self.dev)
        fixture.make_device(self.dev, meid=fixture.FAKE_MEID_OTHER)
        rc, out = self.run_kit("verify-backup", "--unit", UID, ok=False)
        self.assertNotIn("0 MISMATCH", out)
        self.assertEqual(self.state().get("writes", []), [])

    def test_restore_puts_stock_back(self):
        self.fresh_backup()
        self.run_kit("verify-backup")
        stock = {n: sha(self.part(n)) for n in ("boot_b", "vbmeta_b", "seccfg", "super", "misc", "lk_b")}
        self.poke("boot_b", b"MAGISK" * 1000)                          # simulate a modified unit
        self.poke("vbmeta_b", b"AVB0\0\0\0\1" + b"\3" * 120)
        self.poke("super", b"\0" * MiB, at=MiB)
        self.poke("seccfg", fixture.seccfg(3, 0))
        rc, out = self.run_kit("restore")
        for n, h in stock.items():
            self.assertEqual(sha(self.part(n)), h, "%s not restored" % n)
        self.assertIn("press POWER", out)
        self.assert_no_identifiers()

    def test_dump_failure_and_dram_failure_messages(self):
        fixture.make_device(self.dev, behaviour={"dump_fail": [1, 2, 3]})
        rc, out = self.run_kit("identify", ok=False)
        self.assertIn("preloader dump failed", out)
        shutil.rmtree(self.dev)
        fixture.make_device(self.dev, behaviour={"dram_fail": [2]})      # session 1 = dump, 2 = identify
        rc, out = self.run_kit("identify", ok=False)
        self.assertIn("DRAM setup failed", out)
        self.assertIn("--dump-preloader", out)

    def test_hardware_difference_is_reported(self):
        fixture.make_device(self.dev)
        m = json.load(open(os.path.join(self.dev, "model.json")))
        m["hw"] = {"hw_subcode": "0x8a01", "hw_ver": "0xcb00"}
        json.dump(m, open(os.path.join(self.dev, "model.json"), "w"))
        rc, out = self.run_kit("identify")
        self.assertIn("hardware ids differ from the reference unit", out)
        info = json.load(open(os.path.join(self.unit_dir(), "unit.json")))
        self.assertEqual(info["hardware_differs_from_reference"]["hw_subcode"], ["0x8a01", "0x8a00"])

    def make_slot_a_only_device(self, junk_in=None):
        """Unit 2 (2026-12-20): it has only ever used slot _a; every _b partition is all zeros."""
        fixture.make_device(self.dev)
        model = json.load(open(os.path.join(self.dev, "model.json")))
        for p in model["layout"]:
            if p["name"].endswith("_b"):
                self.poke(p["name"], b"\0" * p["size"])
        self.poke("misc", misctool.build_normal(fixture.stock_misc(), "a"))
        if junk_in:
            self.poke(junk_in, b"JUNK" * 16)

    def test_unit_that_never_used_slot_b(self):
        self.make_slot_a_only_device()
        rc, out = self.run_kit("identify")
        self.assertIn("active slot a", out)
        rc, out = self.run_kit("backup")
        self.assertIn("slot _b is empty", out)
        bk = os.path.join(self.unit_dir(), "backup")
        self.assertIn("empty_slot=_b", open(os.path.join(bk, "KIT_INFO")).read())
        self.assertTrue(os.path.exists(os.path.join(bk, "SHA256SUMS")))
        rc, out = self.run_kit("verify-backup")
        self.assertIn(", 0 MISMATCH", out)

    def test_bad_inactive_slot_still_fails_and_a_rerun_does_not_read_again(self):
        self.make_slot_a_only_device(junk_in="vbmeta_system_b")
        self.run_kit("identify")
        rc, out = self.run_kit("backup", ok=False)
        self.assertIn("vbmeta_system_b.bin has no AVB0 magic (and is not empty)", out)
        n = self.state()["sessions"]
        rc, out = self.run_kit("backup", ok=False)
        self.assertIn("finishing from the files on disk, no re-read", out)
        self.assertIn("vbmeta_system_b.bin has no AVB0 magic", out)
        self.assertEqual(self.state()["sessions"], n, "a re-run after a failed finish read the unit again")

    def test_rerun_after_an_interrupted_finish_completes_without_reading(self):
        self.fresh_backup()
        bk = os.path.join(self.unit_dir(), "backup")
        sums = open(os.path.join(bk, "SHA256SUMS")).read()
        for f in ("SHA256SUMS", "BACKUP_INFO", "KIT_INFO"):          # the state a failed sanity check leaves
            os.remove(os.path.join(bk, f))
        sp = os.path.join(self.unit_dir(), "stages.json")
        st = json.load(open(sp))
        st.pop("backup")
        json.dump(st, open(sp, "w"))
        n = self.state()["sessions"]
        rc, out = self.run_kit("backup")
        self.assertIn("no re-read", out)
        self.assertEqual(self.state()["sessions"], n, "finishing must not read the unit again")
        self.assertEqual(open(os.path.join(bk, "SHA256SUMS")).read(), sums)

    def test_force_redo_keeps_the_previous_backup_and_reads_one_session(self):
        """2026-12-20: --force used to keep the old first reads and compare them with new second reads; an
        Android boot in between (nvdata/nvcfg change) made them differ and both were deleted."""
        self.fresh_backup()
        bk = os.path.join(self.unit_dir(), "backup")
        old_nv = open(os.path.join(bk, "nvdata.bin"), "rb").read()
        self.poke("nvdata", b"BOOTED-ANDROID-CHANGED-ME" * 4)          # the unit booted Android since
        rc, out = self.run_kit("backup", "--force")
        prev = glob.glob(bk + ".prev-*")
        self.assertEqual(len(prev), 1, out)
        self.assertEqual(open(os.path.join(prev[0], "nvdata.bin"), "rb").read(), old_nv)   # the old one is kept
        self.assertEqual(open(os.path.join(bk, "nvdata.bin"), "rb").read(), self.part("nvdata"))
        self.assertIn("backup complete", out)
        self.assertNotIn("differs", out)

    def test_missing_file_in_a_complete_backup_is_repaired_in_one_short_session(self):
        self.fresh_backup()
        bk = os.path.join(self.unit_dir(), "backup")
        os.remove(os.path.join(bk, "nvdata.bin"))
        self.poke("misc", b"\x01" * 16, at=0x40)          # a volatile change elsewhere must not be compared
        rc, out = self.run_kit("backup")
        self.assertIn("listed in SHA256SUMS are missing (nvdata.bin)", out)
        self.assertIn("backup complete", out)
        self.assertNotIn("differs", out)
        self.assertEqual(open(os.path.join(bk, "nvdata.bin"), "rb").read(), self.part("nvdata"))
        self.assertIn("note=repaired nvdata.bin", open(os.path.join(bk, "KIT_INFO")).read())
        rc, out = self.run_kit("verify-backup", "--offline")
        self.assertIn("all ", out)
        rc, out = self.run_kit("backup")
        self.assertIn("already complete", out)

    def test_reads_that_differ_are_kept_not_deleted(self):
        fixture.make_device(self.dev)
        self.run_kit("identify")
        v = os.path.join(self.unit_dir(), "backup", ".verify")
        os.makedirs(v, exist_ok=True)
        open(os.path.join(v, "nvdata.bin"), "wb").write(b"\xee" * len(self.part("nvdata")))   # a stale second read
        rc, out = self.run_kit("backup", ok=False)
        self.assertIn("nvdata.bin differs between its two reads; both kept in", out)
        kept = glob.glob(os.path.join(self.unit_dir(), "backup", ".mismatch", "*", "*nvdata.bin"))
        self.assertEqual(len(kept), 2, kept)
        self.assertNotIn("backup", json.load(open(os.path.join(self.unit_dir(), "stages.json"))))
        rc, out = self.run_kit("backup")                  # reads that pair again, in one session
        self.assertIn("backup complete", out)

    def test_dry_run_touches_nothing(self):
        fixture.make_device(self.dev)
        rc, out = self.run_kit("identify", "--dry-run")
        self.assertIn("DRY-RUN", out)
        self.assertEqual(self.state()["sessions"], 0)


if __name__ == "__main__":
    unittest.main()
