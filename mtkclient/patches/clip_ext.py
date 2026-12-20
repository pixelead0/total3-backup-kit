"""Clip Total 3 provisioning extensions for the patched mtkclient (v2 copy only).

Installed as mtkclient/Library/clip_ext.py by flash/patches/apply_v2.py. Adds DA subcommands that
fit on one script line (mtkclient splits script lines on single spaces):

  da expectunit UNITID
      Abort the whole session (exit 5) unless sha256-derived unit id of this SoC's ME_ID == UNITID.
  da seccfgclean {check,unlock,verifyfile} --result FILE [--file SECCFG] [--zero-avb-record]
      Clean unlock: lock_state=3 and +0x10=0 with a valid device-crypto hash. Refuses unknown
      layouts, is a no-op on (3,0), reads back and re-validates after writing. 'check' is read-only
      (it proves the hash path byte for byte) and always exits 0; 'verifyfile' validates a saved
      seccfg (e.g. the backup, before a relock) with this unit's key.
  da wslice PART SRC SRC_OFF PART_OFF LENGTH SHA256 --journal FILE --tag TAG [--retries N] [--cmpfirst]
      Write LENGTH bytes of SRC (a raw image file, or @zero) from SRC_OFF to PART at PART_OFF,
      read them back, compare SHA-256 in-session, append a journal line. Exit 3 on failure, which
      stops the script so later steps (e.g. the final reboot) never run after a bad write.
  da checkpart PART LENGTH SHA256 [--at OFFSET]
      Read-only check (factory manifest 'verify' rows; delta-base proof); exit 7 on mismatch.
  da reboot [home|wdt|off]
      home: xflash SHUTDOWN with is_dev_reboot=1, boot mode 1. UNRELIABLE on K1352 (powers it off).
      wdt : TOPRGU software reset (WDT_SWRST = 0x1209 at watchdog+0x14). UNRELIABLE on K1352 (powered
            it off once, left it in DA mode 0e8d:2001 once).
      off : the stock 'reset' behaviour (clean power off); the provisioning default.

The command logic talks to the device only through an adapter (MtkAdapter here, a fake one in
flash/tests), so the offline tests exercise this exact code.
"""
import hashlib
import json
import os
import struct
import sys
import time

try:
    from mtkclient.Library import clip_seccfg_v4 as sv4
except ImportError:                       # offline tests import it from flash/lib/provlib
    from provlib import seccfg_v4 as sv4

EXIT_VERIFY_FAIL = 3
EXIT_BAD_ARGS = 4
EXIT_UNIT = 5
EXIT_REFUSED = 6
EXIT_CHECKPART = 7
SUBCMDS = ("expectunit", "seccfgclean", "wslice", "reboot", "checkpart")


def unit_id_from_meid(meid_bytes):
    return "k1352-" + hashlib.sha256(b"clip-total3-unit\0" + bytes(meid_bytes)).hexdigest()[:16]


def say(msg):
    print(msg, flush=True)


def _int(s):
    return int(s, 0)


def add_parsers(da_subs, base):
    p = da_subs.add_parser("expectunit", parents=[base], help="abort unless this is the expected unit")
    p.add_argument("unitid")
    p = da_subs.add_parser("seccfgclean", parents=[base], help="clean seccfg unlock (3,0)")
    p.add_argument("action", choices=["check", "unlock", "verifyfile"])
    p.add_argument("--result", required=True)
    p.add_argument("--file")
    p.add_argument("--zero-avb-record", dest="zero_avb_record", action="store_true")
    p = da_subs.add_parser("wslice", parents=[base], help="write+readback+verify one slice")
    for a in ("part", "src", "src_off", "part_off", "slice_len", "sha256"):
        p.add_argument(a)
    p.add_argument("--journal", required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--retries", default="1")
    p.add_argument("--cmpfirst", action="store_true")
    p = da_subs.add_parser("checkpart", parents=[base], help="read-only: abort unless PART sha256 matches")
    p.add_argument("part")
    p.add_argument("slice_len")
    p.add_argument("sha256")
    p.add_argument("--at", default="0x0", help="byte offset inside PART")
    p = da_subs.add_parser("reboot", parents=[base], help="reboot the unit (home|wdt|off)")
    p.add_argument("kind", nargs="?", default="home", choices=["home", "wdt", "off"])


def handles(subcmd):
    return subcmd in SUBCMDS


# ------------------------------------------------------------------------------ adapter (real)
class MtkAdapter:
    def __init__(self, dah, mtk):
        self.dah, self.mtk = dah, mtk

    def partition(self, name):
        res = self.mtk.daloader.detect_partition(name, "user")
        if not res or not res[0]:
            return None
        p = res[1]
        ps = self.mtk.daloader.daconfig.pagesize
        return p.sector * ps, p.sectors * ps

    def read(self, addr, length):
        data = self.mtk.daloader.readflash(addr=addr, length=length, filename="", parttype="user",
                                           display=False)
        return bytes(data) if data else b""

    def write(self, addr, data):
        return bool(self.mtk.daloader.writeflash(addr=addr, length=len(data), filename="",
                                                 wdata=bytes(data), parttype="user", display=False))

    def meid(self):
        m = getattr(self.mtk.config, "meid", None)
        return bytes(m) if m else None

    def crypto_backends(self):
        """mtkclient's own seccfg V4 crypto variants, in its own detection order (SW, V3, V4, V2)."""
        hwc = self.mtk.daloader.xft.cryptosetup()
        sej = hwc.sej

        class B:
            def __init__(self, name, enc, dec):
                self.name, self.encrypt, self.decrypt = name, enc, dec
        return [
            B("SW", lambda d: sej.sej_sec_cfg_sw(bytes(d), True), lambda d: sej.sej_sec_cfg_sw(bytes(d), False)),
            B("V3", lambda d: sej.sej_sec_cfg_hw_V3(bytes(d), True, legacy=False),
              lambda d: sej.sej_sec_cfg_hw_V3(bytes(d), False, legacy=False)),
            B("V4", lambda d: sej.sej_sec_cfg_hw_V3(bytes(d), True, legacy=True),
              lambda d: sej.sej_sec_cfg_hw_V3(bytes(d), False, legacy=True)),
            B("V2", lambda d: sej.sej_sec_cfg_hw(bytes(d), True), lambda d: sej.sej_sec_cfg_hw(bytes(d), False)),
        ]

    def is_xflash(self):
        from mtkclient.config.brom_config import DAmodes
        return self.mtk.daloader.flashmode == DAmodes.XFLASH and self.mtk.daloader.xft is not None

    def drop_state_files(self):
        for d in {".", getattr(self.mtk.config, "hwparam_path", ".")}:
            try:
                os.remove(os.path.join(d, ".state"))
            except OSError:
                pass

    def reboot(self, kind):
        if kind == "home":
            # xflash SHUTDOWN: first word is is_dev_reboot ('hasflags' in mtkclient), set because
            # bootmode != NORMAL; bootmode 1 = normal boot ("home screen").
            return self.mtk.daloader.da.shutdown(async_mode=0, dl_bit=0, bootmode=1)
        if kind == "wdt":
            base = self.mtk.config.chipconfig.watchdog or 0x10007000
            try:
                # one 32-bit MMIO write (CUSTOM_WRITEREGISTER), the same primitive mtkclient's SEJ
                # setup uses; WDT_SWRST key 0x1209 resets the SoC like the kernel's mtk_wdt_restart()
                self.mtk.daloader.xft.writeregister(base + 0x14, 0x1209)
            except Exception:
                pass                    # the SoC resets under our feet; that is the point
            try:
                self.mtk.port.close(reset=True)
            except Exception:
                pass
            return True
        return self.mtk.daloader.shutdown(bootmode=0)


# ------------------------------------------------------------------------------- commands
def cmd_expectunit(dev, args):
    meid = dev.meid()
    if not meid:
        say("CLIP-UNIT UNKNOWN (no ME_ID in this session) expected=%s" % args.unitid)
        sys.exit(EXIT_UNIT)
    got = unit_id_from_meid(meid)
    if got != args.unitid:
        say("CLIP-UNIT MISMATCH expected=%s got=%s" % (args.unitid, got))
        sys.exit(EXIT_UNIT)
    say("CLIP-UNIT OK %s" % got)


def _write_result(path, obj):
    obj["time"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class _Stop(Exception):
    """End of a seccfgclean command whose session must go on (status written, exit code 0)."""


def cmd_seccfgclean(dev, args):
    try:
        _seccfgclean(dev, args)
    except _Stop:
        pass


def _seccfgclean(dev, args):
    res = {"action": args.action, "status": "ERROR"}

    def done(status, code=0, **kw):
        if args.action == "check":
            code = 0             # 'check' only reports; it never ends the session early
        res.update(kw)
        res["status"] = status
        _write_result(args.result, res)
        say("CLIP-SECCFG %s %s" % (status, " ".join("%s=%s" % (k, res[k]) for k in
                                                     ("lock_state", "dmverity_flag_0x10", "hwtype", "reason")
                                                     if k in res)))
        if code:
            sys.exit(code)
        raise _Stop()

    try:
        if hasattr(dev, "is_xflash") and not dev.is_xflash():
            done("REFUSED", EXIT_REFUSED, reason="DA is not in xflash mode")
        loc = dev.partition("seccfg")
        if loc is None:
            done("REFUSED", EXIT_REFUSED, reason="no seccfg partition in GPT")
        start, size = loc
        cur = dev.read(start, 0x400)
        if len(cur) != 0x400:
            done("ERROR", EXIT_VERIFY_FAIL, reason="short seccfg read")
        res["avb_store"] = sv4.store_info(cur)
        backends = dev.crypto_backends()
        if args.action == "verifyfile":
            with open(args.file, "rb") as f:
                buf = f.read(0x400)
            s = sv4.parse_strict(buf)
            b = sv4.detect_backend(s, backends)
            if b is None or bytes(b.encrypt(s.digest)) != s.enc_hash:
                done("REFUSED", EXIT_REFUSED, reason="file hash does not validate with this unit's crypto",
                     **s.summary())
            done("VALID", 0, hwtype=b.name, reason="file is valid for this unit", **s.summary())
        plan = sv4.plan_clean_unlock(cur, backends)      # raises SeccfgRefuse
        res.update(plan.to_dict())
        res["reproduce_ok"] = True
        if args.action == "check" or plan.action == "noop":
            status = "CHECKED" if args.action == "check" else "NOOP"
            if args.action == "unlock" and args.zero_avb_record and not _zero_avb(dev, start, cur, res):
                done("FAILED", EXIT_VERIFY_FAIL, reason="AVB record zeroing did not verify")
            done(status, 0)
        ok = dev.write(start, plan.new_sector)
        rb = dev.read(start, sv4.WRITE_LEN)
        good, why = sv4.verify_written(rb, plan.new_sector, plan.backend)
        if not ok or not good:
            done("FAILED", EXIT_VERIFY_FAIL, reason="write=%s verify=%s" % (ok, why))
        res.update(sv4.parse_strict(rb).summary())
        if args.zero_avb_record and not _zero_avb(dev, start, cur, res):
            done("FAILED", EXIT_VERIFY_FAIL, reason="AVB record zeroing did not verify")
        done("WROTE-VERIFIED", 0, reason=plan.reason)
    except sv4.SeccfgRefuse as e:
        done("REFUSED", EXIT_REFUSED, reason=str(e))


def _zero_avb(dev, start, cur, res):
    info = sv4.store_info(cur)
    if not info.get("managed_verity_record") or not info.get("value_nonzero"):
        res["avb_record_action"] = "none needed"
        return True
    sec = sv4.zero_avb_value(cur)[0x200:0x400]
    ok = dev.write(start + 0x200, sec)
    rb = dev.read(start + 0x200, 0x200)
    res["avb_record_action"] = "zeroed" if ok and rb == sec else "zero FAILED"
    return res["avb_record_action"] == "zeroed"


def cmd_wslice(dev, args):
    def jline(status, **kw):
        rec = {"tag": args.tag, "part": args.part, "part_off": args.part_off, "length": args.slice_len,
               "sha256": args.sha256, "status": status, "time": time.time()}
        rec.update(kw)
        with open(args.journal, "a") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())

    try:
        src_off, part_off, length = _int(args.src_off), _int(args.part_off), _int(args.slice_len)
        retries = int(args.retries)
    except ValueError:
        say("CLIP-WSLICE BADARGS tag=%s" % args.tag)
        sys.exit(EXIT_BAD_ARGS)
    if length <= 0 or length % 512 or part_off % 512 or src_off < 0 or len(args.sha256) != 64:
        say("CLIP-WSLICE BADARGS tag=%s (alignment/length)" % args.tag)
        sys.exit(EXIT_BAD_ARGS)
    loc = dev.partition(args.part)
    if loc is None:
        say("CLIP-WSLICE NOPART tag=%s part=%s" % (args.tag, args.part))
        sys.exit(EXIT_BAD_ARGS)
    start, size = loc
    if part_off + length > size:
        say("CLIP-WSLICE BOUNDS tag=%s 0x%x+0x%x > 0x%x" % (args.tag, part_off, length, size))
        sys.exit(EXIT_BAD_ARGS)
    if args.src == "@zero":
        data = bytes(length)
    else:
        with open(args.src, "rb") as f:
            f.seek(src_off)
            data = f.read(length)
        data += bytes(length - len(data))
    if hashlib.sha256(data).hexdigest() != args.sha256:
        say("CLIP-WSLICE SRCSHA tag=%s (source changed since planning)" % args.tag)
        sys.exit(EXIT_BAD_ARGS)
    t0 = time.time()
    if args.cmpfirst:
        if hashlib.sha256(dev.read(start + part_off, length)).hexdigest() == args.sha256:
            jline("ok", skipped_equal=True, secs=round(time.time() - t0, 2))
            say("CLIP-WSLICE OK tag=%s equal-skip" % args.tag)
            return
    jline("writing")          # intent first: if the session dies mid-write the range is UNKNOWN, not old
    for attempt in range(retries + 1):
        ok = dev.write(start + part_off, data)
        rb = dev.read(start + part_off, length)
        if ok and hashlib.sha256(rb).hexdigest() == args.sha256:
            jline("ok", write_attempts=attempt + 1, secs=round(time.time() - t0, 2))
            say("CLIP-WSLICE OK tag=%s len=0x%x secs=%.1f" % (args.tag, length, time.time() - t0))
            return
        say("CLIP-WSLICE MISMATCH tag=%s attempt=%d write_ok=%s" % (args.tag, attempt + 1, ok))
    jline("fail")
    say("CLIP-WSLICE FAIL tag=%s" % args.tag)
    sys.exit(EXIT_VERIFY_FAIL)


def cmd_checkpart(dev, args):
    """Read-only pre-flight: the first LENGTH bytes of PART must hash to SHA256, or the session ends
    (exit 7) before anything is written. Used for the factory manifest's 'verify' rows."""
    loc = dev.partition(args.part)
    length, at = _int(args.slice_len), _int(getattr(args, "at", "0x0") or "0x0")
    if loc is None or length <= 0 or at < 0 or at + length > loc[1]:
        say("CLIP-CHECKPART BADARGS part=%s" % args.part)
        sys.exit(EXIT_BAD_ARGS)
    got = hashlib.sha256(dev.read(loc[0] + at, length)).hexdigest()
    if got != args.sha256:
        say("CLIP-CHECKPART MISMATCH part=%s at=0x%x got=%s want=%s" % (args.part, at, got[:16], args.sha256[:16]))
        sys.exit(EXIT_CHECKPART)
    say("CLIP-CHECKPART OK part=%s at=0x%x sha256=%s" % (args.part, at, got[:16]))


def cmd_reboot(dev, args):
    dev.drop_state_files()
    say("CLIP-REBOOT %s sent" % args.kind)
    sys.stdout.flush()
    dev.reboot(args.kind)


def run(dev, args):
    {"expectunit": cmd_expectunit, "seccfgclean": cmd_seccfgclean, "wslice": cmd_wslice,
     "reboot": cmd_reboot, "checkpart": cmd_checkpart}[args.subcmd](dev, args)


def dispatch(dah, mtk, args):
    """Entry point from DaHandler.handle_da_cmds (patched in by apply_v2.py)."""
    run(MtkAdapter(dah, mtk), args)
