"""kit carrier: which mobile carrier the unit's SIM belongs to, and which APN the AOSP image must carry.

Sources (either or both):
  adb     a booted unit with adb (stock: dialer *#87233284# then tap Allow; or the AOSP lab image):
          gsm.sim.operator.numeric (MCC+MNC), operator names, roaming flag, the preferred APN.
          IMSI, ICCID and the phone number are never queried.
  backup  the stock firmware's own APN list (apns-conf.xml in the stock system partition inside
          the backup's super.bin) plus the stock build ids. The OEM adds its carriers there: the first
          unit's stock list has exactly one entry for 334/070, AT&T 'ott.iot.attmex.mx'.

The SIM's MCC+MNC selects the stock entries; one default-type entry is chosen (or --apn / --set).
Output: ~/clip_units/<unit>/carrier.json (format clip-carrier/1), the input of the image factory's
--carrier option, and carrier_report.txt. Nothing here touches the device except read-only adb.
"""
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from . import lp as lpmod, misctool
from .common import ADB, StageError, makedirs_private, now_iso, read_json, write_json_atomic
from .kitstages import kit_commit

FORMAT = "clip-carrier/1"
HOME_MCC = "334"                                   # Mexico: where these units operate
PROVEN_TYPE = "default,supl,hipri,dun,ia"          # the APN type set proven on unit 1 (D16/D22)
# Carriers with a proven entry: the image factory's built-in default (build_artifacts.sh OUR_APN, D16).
KNOWN = {
    "334070": {"name": "AT&T Mexico IoT", "apn": {"carrier_id": "1915", "carrier": "AT&T IoT", "mcc": "334",
                                                  "mnc": "070", "apn": "ott.iot.attmex.mx", "type": PROVEN_TYPE,
                                                  "protocol": "IPV4V6", "roaming_protocol": "IPV4V6"},
               "drop_carrier_id": ["1915"], "drop_numeric": ["334050", "334070"],
               "proven": "unit k1352-6874bf4faf2b075c, 2026-12-17..19 (data up on the AOSP GSI)"},
}
APN_KEYS = ("carrier", "mcc", "mnc", "apn", "type", "protocol", "roaming_protocol", "carrier_id", "mvno_type",
            "mvno_match_data", "authtype", "bearer_bitmask", "network_type_bitmask")
SYSTEM_APN_PATHS = ("/system/etc/apns-conf.xml", "/etc/apns-conf.xml")
PRODUCT_APN_PATHS = ("/etc/apns-conf.xml", "/product/etc/apns-conf.xml")
PROPS = ("ro.build.display.id", "ro.system.build.fingerprint", "ro.build.fingerprint", "ro.system.build.date",
         "ro.build.version.release", "ro.build.version.incremental", "ro.product.system.model",
         "ro.vendor.build.fingerprint", "ro.vendor.build.date")


# ------------------------------------------------------------------------------------------- helpers
def _run(cmd, timeout=30, binary=False):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           timeout=timeout)
        return r.returncode, (r.stdout if binary else r.stdout.decode(errors="replace").strip())
    except (OSError, subprocess.TimeoutExpired):
        return 127, b"" if binary else ""


def numeric_forms(mcc, mnc):
    """MCC+MNC strings an APN list may use for one network: 3-digit and (if it starts with 0) 2-digit MNC."""
    mnc = str(mnc)
    forms = [mcc + mnc]
    if len(mnc) == 3 and mnc.startswith("0"):
        forms.append(mcc + mnc[1:])
    elif len(mnc) == 2:
        forms.append(mcc + "0" + mnc)
    return forms


def split_numeric(num):
    num = re.sub(r"\D", "", num or "")
    if len(num) not in (5, 6):
        return None, None
    return num[:3], num[3:]


def same_network(entry, mcc, mnc):
    try:
        return entry.get("mcc") == mcc and int(entry.get("mnc", "x")) == int(mnc)
    except ValueError:
        return False


def parse_apns(data):
    root = ET.fromstring(data)
    return [{k: a.get(k) for k in APN_KEYS if a.get(k) is not None} for a in root.iter("apn")]


# --------------------------------------------------------------------------------------------- adb
def from_adb(c):
    if not shutil.which(ADB):
        return None
    rc, out = _run([ADB, "devices"], 15)
    devs = [l.split()[0] for l in out.splitlines()[1:] if l.strip().endswith("device")]
    if len(devs) != 1:
        c.info("[carrier] adb: %s device(s) in 'device' state; skipping the live read" % len(devs))
        return None
    s = devs[0]

    def prop(name):
        rc, v = _run([ADB, "-s", s, "shell", "getprop", name])
        v = (v or "").strip()
        return next((x for x in v.split(",") if x.strip()), "") if v else ""

    got = {k: prop(k) for k in ("gsm.sim.operator.numeric", "gsm.sim.operator.alpha", "gsm.operator.numeric",
                                "gsm.operator.alpha", "gsm.operator.isroaming", "gsm.sim.state",
                                "gsm.network.type", "ro.build.display.id", "ro.build.fingerprint")}
    rc, roam = _run([ADB, "-s", s, "shell", "settings", "get", "global", "data_roaming"])
    got["settings.data_roaming"] = roam.strip()
    rc, pref = _run([ADB, "-s", s, "shell", "content", "query", "--uri", "content://telephony/carriers/preferapn"])
    pa = {}
    m = re.search(r"Row:\s*\d+\s+(.*)", pref or "")
    if m:
        for kv in re.split(r",\s+(?=\w+=)", m.group(1)):
            k, _, v = kv.partition("=")
            if k in APN_KEYS and v not in ("NULL", ""):
                pa[k] = v
    got["preferred_apn"] = pa or ("unreadable (needs root or a newer permission)" if pref else "none")
    got["time"] = now_iso()
    c.info("[carrier] adb: SIM %s (%s), network %s (%s), roaming %s, preferred APN %s" % (
        got["gsm.sim.operator.numeric"] or "?", got["gsm.sim.operator.alpha"] or "?",
        got["gsm.operator.numeric"] or "?", got["gsm.operator.alpha"] or "?", got["gsm.operator.isroaming"] or "?",
        pa.get("apn") if pa else got["preferred_apn"]))
    return got


# ------------------------------------------------------------------------------------------ backup
def _slot(bk):
    info = {}
    try:
        for line in open(os.path.join(bk, "BACKUP_INFO")):
            k, _, v = line.strip().partition("=")
            info[k] = v
    except OSError:
        pass
    s = info.get("current_slot", "").lstrip("_")
    if s in ("a", "b"):
        return s
    try:
        return misctool.active_slot(misctool.decode(open(os.path.join(bk, "misc.bin"), "rb").read())) or "b"
    except (OSError, Exception):
        return "b"


def _extract_part(sup, meta, name, out):
    for p in meta["partitions"]:
        if p["name"] == name and p["extents"]:
            with open(sup, "rb") as f, open(out, "wb") as w:
                for off, n in p["extents"]:
                    f.seek(off)
                    left = n
                    while left:
                        b = f.read(min(left, 16 << 20))
                        if not b:
                            raise StageError("super.bin is shorter than the %s extents" % name)
                        w.write(b)
                        left -= len(b)
            return True
    return False


def _fs_type(img):
    with open(img, "rb") as f:
        f.seek(1024)
        e = f.read(4)
        f.seek(1080)
        x = f.read(2)
    return "erofs" if e == bytes.fromhex("e2e1f5e0") else ("ext4" if x == b"\x53\xef" else None)


_CAT_OK = {}


def _dump_erofs_cat():
    """dump.erofs --cat exists from erofs-utils 1.8 (Arch); Debian 12 ships 1.5 without it."""
    if "v" not in _CAT_OK:
        rc, out = _run(["dump.erofs", "--help"], 20)
        _CAT_OK["v"] = bool(shutil.which("dump.erofs")) and "--cat" in out
    return _CAT_OK["v"]


def _cat(img, fs, path):
    if fs == "erofs" and _dump_erofs_cat():
        rc, out = _run(["dump.erofs", "--cat", "--path=" + path, img], 120, binary=True)
    elif fs == "erofs" and shutil.which("fsck.erofs"):         # older erofs-utils: extract once, then read
        root = img + ".extract"
        if not os.path.isdir(root):
            rc, _ = _run(["fsck.erofs", "--extract=" + root, img], 600)
            if rc != 0:
                return None
        p = os.path.join(root, path.lstrip("/"))
        return open(p, "rb").read() if os.path.isfile(p) and not os.path.islink(p) else None
    elif fs == "ext4" and shutil.which("debugfs"):
        rc, out = _run(["debugfs", "-R", "cat " + path, img], 120, binary=True)
    else:
        return None
    return out if rc == 0 and out and not out.startswith(b"<E>") else None


def _props(data):
    got = {}
    for line in data.decode(errors="replace").splitlines():
        k, _, v = line.partition("=")
        if k.strip() in PROPS:
            got[k.strip()] = v.strip()
    return got


def from_backup(c, bk, work):
    sup = os.path.join(bk, "super.bin")
    if not os.path.exists(sup):
        raise StageError("%s has no super.bin" % bk)
    slot = _slot(bk)
    lp = lpmod.parse_lp(sup)
    idx = {"a": 0, "b": 1}[slot]
    if idx >= len(lp["slots"]):
        raise StageError("super.bin has no LP metadata slot %d for slot _%s" % (idx, slot))
    meta = lp["slots"][idx]
    missing = [t for t in ("dump.erofs", "fsck.erofs", "debugfs") if not shutil.which(t)]
    res = {"slot": "_" + slot, "apn_files": {}, "firmware": {}, "time": now_iso()}
    tmp = tempfile.mkdtemp(prefix="carrier-", dir=work)
    try:
        entries = []
        for part, paths, propfile in (("system", SYSTEM_APN_PATHS, "/system/build.prop"),
                                      ("product", PRODUCT_APN_PATHS, "/etc/build.prop"),
                                      ("vendor", (), "/build.prop")):
            img = os.path.join(tmp, part + ".img")
            if not _extract_part(sup, meta, "%s_%s" % (part, slot), img):
                continue
            fs = _fs_type(img)
            if fs is None:
                c.warn("[carrier] %s_%s: unknown filesystem, skipped" % (part, slot))
                continue
            p = _cat(img, fs, propfile)
            if p:
                res["firmware"].update({("%s:%s" % (part, k)): v for k, v in _props(p).items()})
            for path in paths:
                data = _cat(img, fs, path)
                if not data:
                    continue
                try:
                    e = parse_apns(data)
                except ET.ParseError as ex:
                    c.warn("[carrier] %s:%s does not parse: %s" % (part, path, ex))
                    continue
                res["apn_files"]["%s:%s" % (part, path)] = len(e)
                if e and not entries:
                    entries = e
                    res["apn_source"] = "%s_%s:%s" % (part, slot, path)
            os.remove(img)
            shutil.rmtree(img + ".extract", ignore_errors=True)
        if not res["apn_files"] and missing:
            raise StageError("cannot read the stock filesystems: install %s (erofs-utils / e2fsprogs)"
                             % " and ".join(missing))
        res["entries"] = entries
        c.info("[carrier] backup: slot _%s, stock APN list %s (%d entries), firmware %s" % (
            slot, res.get("apn_source", "NOT FOUND"), len(entries),
            res["firmware"].get("system:ro.build.display.id") or res["firmware"].get("system:ro.build.fingerprint", "?")))
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------------------- decision
def _manual(sets):
    a = {}
    for kv in sets or []:
        k, _, v = kv.partition("=")
        if k not in APN_KEYS or not v:
            raise StageError("--set %r: KEY must be one of %s" % (kv, ", ".join(APN_KEYS)))
        a[k] = v
    for req in ("mcc", "mnc", "apn"):
        if req not in a:
            raise StageError("--set needs at least mcc=, mnc= and apn=")
    return a


def decide(ctx, adb, bk):
    num = ctx.numeric or (adb or {}).get("gsm.sim.operator.numeric") or ""
    mcc, mnc = split_numeric(num)
    out = {"format": FORMAT, "created": now_iso(), "sim_numeric": [], "sources": {}, "candidates": []}
    if adb:
        out["sources"]["adb"] = adb
    if bk:
        out["sources"]["backup"] = {k: v for k, v in bk.items() if k != "entries"}
        out["stock_firmware"] = bk.get("firmware", {})
    entries = (bk or {}).get("entries", [])
    if ctx.carrier_set:
        apn = _manual(ctx.carrier_set)
        mcc, mnc = apn["mcc"], apn["mnc"]
        out.update(status="decided", how="manual (--set)")
    elif not mcc:
        out.update(status="unknown-sim",
                   how="no SIM MCC+MNC: pass --numeric (see docs/CARRIER.md for 3 ways to find it)")
        out["home_entries"] = [e for e in entries if e.get("mcc") == HOME_MCC and "default" in e.get("type", "default")]
        return out, None
    else:
        apn = None
    out["sim_numeric"] = numeric_forms(mcc, mnc)
    out["name"] = None
    known = KNOWN.get(mcc + mnc.zfill(3))
    cands = [e for e in entries if same_network(e, mcc, mnc)]
    out["candidates"] = cands
    default_like = [e for e in cands if not e.get("mvno_type") and "default" in e.get("type", "default")]
    if apn is None and ctx.carrier_apn:
        pick = [e for e in cands if e.get("apn") == ctx.carrier_apn]
        if not pick:
            raise StageError("--apn %s is not among the stock entries for %s%s: %s" % (
                ctx.carrier_apn, mcc, mnc, sorted({e.get('apn') for e in cands}) or "none"))
        apn, out["how"] = dict(pick[0]), "chosen with --apn among the stock entries"
    elif apn is None and known and (not default_like or any(e.get("apn") == known["apn"]["apn"] for e in default_like)):
        apn, out["how"] = dict(known["apn"]), "known carrier (proven entry: %s)" % known["proven"]
    elif apn is None and len({e.get("apn") for e in default_like}) == 1:
        apn, out["how"] = dict(default_like[0]), ("the only default-type stock APN for this SIM (%d entr%s)" % (
            len(default_like), "y" if len(default_like) == 1 else "ies: 2- and 3-digit MNC forms"))
    elif apn is None:
        out["status"] = "needs-choice" if default_like else "no-stock-entry"
        out["how"] = ("several stock entries match: choose one with --apn NAME" if default_like else
                      "the stock list has no entry for %s%s: enter it with --set (docs/CARRIER.md)" % (mcc, mnc))
        return out, None
    out["status"] = "decided"
    stock_type = apn.get("type")
    if known and apn.get("apn") == known["apn"]["apn"]:
        apn = dict(known["apn"])
        out["drop_carrier_id"], out["drop_numeric"] = list(known["drop_carrier_id"]), list(known["drop_numeric"])
        out["name"] = known["name"]
    else:
        if not any(kv.startswith("type=") for kv in ctx.carrier_set or []):
            apn["type"] = PROVEN_TYPE            # the type set proven on unit 1 (includes ia = LTE initial attach)
        apn.setdefault("protocol", "IPV4V6")
        apn.setdefault("roaming_protocol", "IPV4V6")
        for k in ("mvno_type", "mvno_match_data"):
            apn.pop(k, None)
        out["drop_carrier_id"] = [apn["carrier_id"]] if apn.get("carrier_id") else []
        out["drop_numeric"] = numeric_forms(mcc, mnc)
        out["name"] = apn.get("carrier") or (adb or {}).get("gsm.sim.operator.alpha") or (mcc + mnc)
    apn["carrier"] = apn.get("carrier") or out["name"]
    out["stock_type"] = stock_type
    out["apn"] = {k: apn[k] for k in ("carrier_id", "carrier", "mcc", "mnc", "apn", "type", "protocol",
                                      "roaming_protocol") if apn.get(k)}
    roaming_live = (adb or {}).get("gsm.operator.isroaming") == "true"
    if ctx.roaming == "auto":
        out["data_roaming"] = mcc != HOME_MCC or roaming_live
        out["data_roaming_why"] = ("SIM MCC %s is not %s (an IoT SIM that roams in Mexico)" % (mcc, HOME_MCC)
                                   if mcc != HOME_MCC else ("the live network reports roaming" if roaming_live
                                                            else "home network"))
    else:
        out["data_roaming"] = ctx.roaming == "on"
        out["data_roaming_why"] = "--roaming %s" % ctx.roaming
    return out, apn


def factory_args(out):
    """carrier.json -> the image factory's existing build_gsi_system.sh options (D16 mechanism). For the
    AT&T IoT SIM this is exactly what build_artifacts.sh passes today, so the image does not change."""
    if out.get("status") != "decided" or not out.get("apn"):
        raise StageError("carrier not decided (%s)" % out.get("how"))
    a = out["apn"]
    attrs = " ".join('%s="%s"' % (k, a[k]) for k in ("carrier_id", "carrier", "mcc", "mnc", "apn", "type",
                                                        "protocol", "roaming_protocol") if a.get(k))
    args = ["--apn", attrs]
    for cid in out.get("drop_carrier_id", []):
        args += ["--apn-drop-carrier-id", cid]
    for n in out.get("drop_numeric", []):
        args += ["--apn-drop-numeric", n]
    if out.get("data_roaming"):
        args += ["--set-prop", "/system/product/etc/build.prop:ro.com.android.dataroaming=true"]
    return args


def report_text(out):
    L = ["carrier report (%s)" % out["created"], "status: %s  (%s)" % (out["status"], out.get("how", "")),
         "SIM MCC+MNC: %s" % (", ".join(out.get("sim_numeric", [])) or "unknown")]
    if out.get("apn"):
        L.append("chosen APN: %s" % " ".join('%s="%s"' % kv for kv in out["apn"].items()))
        L.append("image factory drops competing GSI entries: carrier_id %s, numeric %s" % (
            out.get("drop_carrier_id") or "-", out.get("drop_numeric") or "-"))
        L.append("data roaming default: %s (%s)" % ("ON" if out.get("data_roaming") else "off", out.get("data_roaming_why")))
        L.append("factory (build_gsi_system.sh) options: %s" % " ".join(
            ("'%s'" % x) if " " in x else x for x in factory_args(out)))
    if out.get("candidates"):
        L.append("stock entries for this SIM:")
        L += ["  %s" % e for e in out["candidates"]]
    if out.get("home_entries"):
        L.append("stock default-type entries for MCC %s (pick yours with --numeric / --apn):" % HOME_MCC)
        L += ["  %s/%s %-24s %s" % (e.get("mcc"), e.get("mnc"), e.get("apn"), e.get("carrier", "")) for e in out["home_entries"]]
    fw = out.get("stock_firmware") or {}
    if fw:
        L.append("stock firmware: " + ", ".join("%s=%s" % kv for kv in sorted(fw.items())))
    return "\n".join(L) + "\n"


def stage_carrier(ctx, unit=None):
    from .unit import resolve
    c = ctx.console
    if not ctx.backup_dir and not unit:
        try:
            unit = resolve(ctx.unit)
        except StageError:
            unit = None
    c.step("carrier: SIM network and the APN the image must carry")
    adb = None if ctx.carrier_backup else from_adb(c)
    bk = None
    bdir = os.path.abspath(os.path.expanduser(ctx.backup_dir)) if ctx.backup_dir else (unit.backup if unit else None)
    if not ctx.carrier_adb and bdir:
        if not os.path.exists(os.path.join(bdir, "super.bin")):
            c.warn("[carrier] no super.bin in %s yet (run 'kit backup' first)" % bdir)
        else:
            work = makedirs_private(unit.p("work") if unit else os.path.join(ctx.staging, "carrier-work"))
            bk = from_backup(c, bdir, work)
    if not adb and not bk and not ctx.carrier_set:
        raise StageError("nothing to read: no adb device and no backup. See docs/CARRIER.md.")
    out, apn = decide(ctx, adb, bk)
    out["kit"] = kit_commit()
    text = report_text(out)
    for line in text.rstrip().splitlines():
        c.info("  " + line)
    if ctx.dry_run:
        return unit
    if unit:
        prev = read_json(unit.p("carrier.json"))
        write_json_atomic(unit.p("carrier.json"), out)
        with open(unit.p("carrier_report.txt"), "w") as f:
            f.write(text)
        c.info("wrote %s%s" % (unit.p("carrier.json"), " (replaced the previous one)" if prev else ""))
    else:
        path = os.path.join(ctx.staging, "carrier.json")
        write_json_atomic(path, out)
        c.info("wrote %s (no unit selected)" % path)
    if out["status"] != "decided":
        c.warn("carrier not decided yet: %s" % out.get("how"))
    else:
        c.info("For the image: provision.sh build ... --factory-arg=--carrier --factory-arg=%s"
               % (unit.p("carrier.json") if unit else os.path.join(ctx.staging, "carrier.json")))
    return unit
