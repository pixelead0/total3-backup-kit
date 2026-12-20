#!/usr/bin/env python3
"""Fake mtkp for offline tests: `fake_mtkp.py [--preloader PL] script FILE` or `dumppreloader --filename F`.
(Copied from the lab pipeline's provision/flash/tests; the kit adds dumppreloader and the target-info lines.)

Simulates one BROM/DA session against a file-backed eMMC in $FAKE_MTK_DIR:
  model.json   hwcode, meid/socid/cid (FAKE values), behaviours
  emmc.img     user area (sparse file) with a real GPT;  boot1.img: preloader area
  state.json   sessions count, power state, consumed behaviours, write log
Fidelity: every script line goes through the REAL mtkclient v2 argparse parser (a bad line kills
the session like mtk.py does), and 'da expectunit|seccfgclean|wslice|reboot' run the REAL
clip_ext.py from the v2 package through a fake adapter. It prints the same marker lines as
mtkclient, including the identifier lines the runner must redact, and writes hwparam.json/.state
into its cwd like mtkclient does (the runner must scrub them).

Behaviours (model.json "behaviour"), each consumed once:
  drops:    [{"session": N, "after_io": BYTES}]  USB drop mid-session (a write in flight is torn)
  corrupt:  [{"abs_offset": X, "times": K}]       the next K writes covering X are corrupted
  no_device:[N, ...]                               session N: the unit never shows up
  hwcode:   0x...                                  override
  dram_fail:[N, ...]                               session N: DRAM setup fails
  reset_leaves_da: true                            'reset' leaves the unit in DA mode (USB 0e8d:2001)
  early_drop:[N, ...]                              session N: USB drop right after the DA stage-1 jump
"""
import argparse
import hashlib
import json
import os
import runpy
import struct
import sys
import time

D = os.environ["FAKE_MTK_DIR"]
PKG = os.environ.get("MTK_PKG_ROOT")
SECTOR = 512


def load(name, default=None):
    try:
        with open(os.path.join(D, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(name, obj):
    tmp = os.path.join(D, name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, os.path.join(D, name))


MODEL = load("model.json")
STATE = load("state.json", {"sessions": 0, "power": "off", "consumed": [], "writes": []})


def say(s):
    print(s, flush=True)


class Drop(Exception):
    pass


class Emmc:
    def __init__(self, session):
        self.path = os.path.join(D, "emmc.img")
        self.session = session
        self.io = 0
        self.parts = {p["name"]: (p["start"], p["size"]) for p in MODEL["layout"]}

    def _drop_limit(self):
        for i, b in enumerate(MODEL.get("behaviour", {}).get("drops", [])):
            key = "drop%d" % i
            if b["session"] == self.session and key not in STATE["consumed"]:
                return key, b["after_io"]
        return None, None

    def _account(self, n, write_cb=None):
        key, lim = self._drop_limit()
        if lim is not None and self.io + n > lim:
            ok = max(0, (lim - self.io) // SECTOR * SECTOR)
            if write_cb and ok:
                write_cb(ok)                       # torn write: only a prefix lands
            STATE["consumed"].append(key)
            save("state.json", STATE)
            raise Drop()
        self.io += n

    def read(self, addr, n):
        self._account(n)
        with open(self.path, "rb") as f:
            f.seek(addr)
            b = f.read(n)
        return b + bytes(n - len(b))

    def write(self, addr, data):
        data = bytes(data)

        def do(k):
            with open(self.path, "r+b") as f:
                f.seek(addr)
                f.write(data[:k])
        self._account(len(data), do)
        out = bytearray(data)
        for i, c in enumerate(MODEL.get("behaviour", {}).get("corrupt", [])):
            used = STATE["consumed"].count("corrupt%d" % i)
            if addr <= c["abs_offset"] < addr + len(data) and used < c.get("times", 1):
                out[c["abs_offset"] - addr] ^= 0xFF
                STATE["consumed"].append("corrupt%d" % i)
        with open(self.path, "r+b") as f:
            f.seek(addr)
            f.write(out)
        STATE["writes"].append([addr, len(data), hashlib.sha256(data).hexdigest()[:12]])
        save("state.json", STATE)
        return True


class FakeHw:
    def __init__(self, name, key):
        from Cryptodome.Cipher import AES
        self.name, self.AES, self.key, self.iv = name, AES, key, bytes.fromhex("57325A5A125497661254976657325A5A")

    def encrypt(self, d):
        return self.AES.new(self.key, self.AES.MODE_CBC, self.iv).encrypt(bytes(d))

    def decrypt(self, d):
        return self.AES.new(self.key, self.AES.MODE_CBC, self.iv).decrypt(bytes(d))


class FakeAdapter:
    """Same interface as clip_ext.MtkAdapter."""

    def __init__(self, emmc):
        self.e = emmc

    def partition(self, name):
        return self.e.parts.get(name)

    def read(self, addr, n):
        return self.e.read(addr, n)

    def write(self, addr, data):
        return self.e.write(addr, data)

    def meid(self):
        return bytes.fromhex(MODEL["meid"])

    def crypto_backends(self):
        from mtkclient.Library import clip_seccfg_v4 as sv4
        # SW first (as mtkclient), then the unit's 'hardware' key standing in for V3/V4/V2
        return [sv4.mtk_sw_backend(), FakeHw("V4", bytes.fromhex(MODEL["hw_key"]))]

    def is_xflash(self):
        return True

    def drop_state_files(self):
        try:
            os.remove(".state")
        except OSError:
            pass

    def reboot(self, kind):
        misc = self.e.parts["misc"]
        with open(self.e.path, "rb") as f:
            f.seek(misc[0])
            bcb = f.read(0x100)
        if kind == "off":
            STATE["power"] = "off"
        elif bcb.startswith(b"boot-recovery") and b"--fastboot" in bcb:
            STATE["power"] = "fastbootd"
        else:
            STATE["power"] = "android"
        STATE.setdefault("reboots", []).append(kind)
        save("state.json", STATE)


def load_parser():
    sys.path.insert(0, PKG)
    cap = {}
    orig = argparse.ArgumentParser.parse_args

    def grab(self, *a, **k):
        cap["p"] = self
        raise SystemExit(0)
    argparse.ArgumentParser.parse_args = grab
    sys.argv = ["mtk.py", "printgpt"]
    try:
        runpy.run_path(os.path.join(PKG, "mtkclient", "mtk.py"), run_name="__main__")
    except SystemExit:
        pass
    argparse.ArgumentParser.parse_args = orig
    return cap["p"]


def target_info():
    hw = MODEL.get("hw", {})
    say("Preloader - \tVar1:\t\t\t%s" % hw.get("var1", "0x25"))
    say("Preloader - Target config:\t\t0x0")
    say("Preloader - Get Target info")
    say("Preloader - \tHW subcode:\t\t%s" % hw.get("hw_subcode", "0x8a00"))
    say("Preloader - \tHW Ver:\t\t\t%s" % hw.get("hw_ver", "0xca00"))
    say("Preloader - \tSW Ver:\t\t\t%s" % hw.get("sw_ver", "0x0"))


def dump_preloader(argv):
    """mtk dumppreloader: crash to BROM, kamakiri payload, preloader read out of SRAM (the boot1 copy)."""
    out = argv[argv.index("--filename") + 1] if "--filename" in argv else "preloader.bin"
    say("MTK Flash/Exploit Client V2.1.4 (fake)")
    say("Port - Status: Waiting for PreLoader VCOM, please reconnect mobile/iot device to brom mode")
    t0 = time.time()
    while STATE["power"] in ("android", "fastbootd") and time.time() - t0 < 20:
        time.sleep(0.2)
        STATE.update(load("state.json", STATE))
    STATE["sessions"] += 1
    STATE.setdefault("dumps", 0)
    STATE["dumps"] += 1
    save("state.json", STATE)
    hw = MODEL.get("behaviour", {}).get("hwcode", 0x707)
    say("Preloader - \tCPU:\t\t\tMT6768/MT6769(Helio P65/G85 k68v1)")
    say("Preloader - HW code:\t\t\t0x%x" % hw)
    target_info()
    say("Preloader - ME_ID:\t\t\t%s" % MODEL["meid"].upper())
    say("Preloader - SOC_ID:\t\t\t%s" % MODEL["socid"].upper())
    with open("hwparam.json", "w") as f:
        json.dump({"meid": MODEL["meid"], "socid": MODEL["socid"], "hwcode": hex(hw)}, f)
    time.sleep(0.3)
    if STATE["sessions"] in MODEL.get("behaviour", {}).get("dump_fail", []):
        say("PLTools - Error on sending payload")
        return 0                                   # like mtkclient: no file, exit 0
    say("PLTools - Kamakiri / DA Run")
    b1 = open(os.path.join(D, "boot1.img"), "rb").read()
    i = b1.find(b"\x4D\x4D\x4D\x01\x38\x00\x00\x00")
    pl = b1[i:i + struct.unpack("<I", b1[i + 0x20:i + 0x24])[0]]
    with open(out, "wb") as f:
        f.write(pl)
    say("Main - Preloader dumped as: %s" % out)
    STATE["power"] = "brom"
    save("state.json", STATE)
    return 0


def hx(s):
    return int(s, 16)


def main():
    argv = sys.argv[1:]
    if "--preloader" in argv:
        i = argv.index("--preloader")
        argv = argv[:i] + argv[i + 2:]
    if argv[:1] == ["dumppreloader"]:
        return dump_preloader(argv)
    if argv[:1] != ["script"]:
        say("fake_mtkp: only 'script' and 'dumppreloader' are simulated")
        return 2
    with open(argv[1]) as f:
        lines = f.read().splitlines()
    beh = MODEL.get("behaviour", {})
    say("MTK Flash/Exploit Client V2.1.4 (fake)")
    say("Port - Status: Waiting for PreLoader VCOM, please reconnect mobile/iot device to brom mode")
    t0 = time.time()
    while STATE["power"] in ("android", "fastbootd") and time.time() - t0 < 20:
        time.sleep(0.2)                      # a booted unit: wait for 'adb/fastboot reboot'
        STATE.update(load("state.json", STATE))
    STATE["sessions"] += 1
    n = STATE["sessions"]
    save("state.json", STATE)
    if n in beh.get("no_device", []):
        while True:
            time.sleep(1)
    hw = beh.get("hwcode", 0x707)
    say("Preloader - \tCPU:\t\t\tMT6768/MT6769(Helio P65/G85 k68v1)")
    say("Preloader - HW code:\t\t\t0x%x" % hw)
    target_info()
    say("Preloader - ME_ID:\t\t\t%s" % MODEL["meid"].upper())
    say("Preloader - SOC_ID:\t\t\t%s" % MODEL["socid"].upper())
    with open("hwparam.json", "w") as f:
        json.dump({"meid": MODEL["meid"], "socid": MODEL["socid"], "hwcode": hex(hw)}, f)
    time.sleep(0.3)                          # the runner's guards act on the lines above
    if n in beh.get("dram_fail", []):
        say("DAXFlash - DRAM setup failed")
        say("DaHandler - Failed to upload da.")
        return 1
    if n in beh.get("early_drop", []):
        say("DAXFlash - Uploading stage 1 ...")
        say("DAXFlash - Jumping to 0x200000: ok.")
        say("DeviceClass - [LIB]: Device disconnected")
        STATE["power"] = "preloader-loop"
        save("state.json", STATE)
        return 1
    say("DaHandler - Device was protected. Successfully bypassed security.")
    say("DAXFlash - EMMC CID:        %s" % MODEL["cid"])
    say("DAXFlash - DRAM setup passed")
    say("DAXFlash - Successfully uploaded stage 2")
    with open(".state", "w") as f:
        json.dump({"meid": MODEL["meid"], "socid": MODEL["socid"]}, f)
    parser = load_parser()
    emmc = Emmc(n)
    from mtkclient.Library import clip_ext
    dev = FakeAdapter(emmc)
    try:
        for line in lines:
            args = parser.parse_args(line.split(" "))       # SystemExit on a bad line, like mtk.py
            run_line(args, emmc, dev, clip_ext)
            sys.stdout.flush()
    except Drop:
        say("DAXFlash - USB read failure")
        say("Traceback (most recent call last):\n  IOError: USB read failure (fake drop)")
        STATE["power"] = "preloader-loop"
        save("state.json", STATE)
        return 1
    return 0


def run_line(a, emmc, dev, clip_ext):
    if a.cmd == "r":
        if a.parttype in ("boot1", "boot2"):
            src = os.path.join(D, a.parttype + ".img")
            data = open(src, "rb").read() if os.path.exists(src) else bytes(0x400000)
            emmc._account(len(data))
        elif a.partitionname == "gpt":
            data = emmc.read(0, 0x16000)
        else:
            st, sz = emmc.parts[a.partitionname]
            off = hx(a.offset) if a.offset else 0
            ln = hx(a.length) if a.length else sz
            data = emmc.read(st + off, ln)
        with open(a.filename, "wb") as f:
            f.write(data)
        say("DaHandler - Dumped %s as %s." % (a.partitionname, a.filename))
    elif a.cmd == "ro":
        data = emmc.read(int(a.offset, 0), int(a.length, 0))
        with open(a.filename, "wb") as f:
            f.write(data)
        say("Dumped offset %s with length %s as %s." % (a.offset, a.length, a.filename))
    elif a.cmd == "wo":
        data = open(a.filename, "rb").read()[:int(a.length, 0)]
        emmc.write(int(a.offset, 0), data + bytes(-len(data) % SECTOR))
        say("Wrote %s to offset %s" % (a.filename, a.offset))
    elif a.cmd == "w":
        st, sz = emmc.parts[a.partitionname]
        data = open(a.filename, "rb").read()[:sz]
        emmc.write(st, data + bytes(-len(data) % SECTOR))
        say("Wrote %s to sector %d" % (a.filename, st // SECTOR))
    elif a.cmd == "printgpt":
        for name, (st, sz) in emmc.parts.items():
            say("%s: Offset 0x%x, Length 0x%x" % (name, st, sz))
    elif a.cmd == "reset":
        STATE["power"] = "off"
        if MODEL.get("behaviour", {}).get("reset_leaves_da"):
            STATE["power"] = "da-stuck"                 # like the K1352 once did: USB stays 0e8d:2001
            usb = os.path.join(os.environ.get("CLIP_USB_SYSFS", os.path.join(D, "usb")), "1-1")
            os.makedirs(usb, exist_ok=True)
            open(os.path.join(usb, "idVendor"), "w").write("0e8d\n")
            open(os.path.join(usb, "idProduct"), "w").write("2001\n")
        STATE.setdefault("reboots", []).append("reset")
        save("state.json", STATE)
        try:
            os.remove(".state")
        except OSError:
            pass
        say("Reset command was sent. Disconnect usb cable to power off.")
    elif a.cmd == "da" and clip_ext.handles(a.subcmd):
        clip_ext.run(dev, a)
    elif a.cmd == "da" and a.subcmd == "seccfg":
        say("BLOCKED in mtkclient_v2: stock 'da seccfg unlock'")
        sys.exit(6)
    else:
        say("fake_mtkp: unsupported command %s" % a.cmd)
        sys.exit(2)


if __name__ == "__main__":
    sys.exit(main())
