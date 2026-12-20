#!/usr/bin/env python3
"""Fake adb / fastboot for offline tests (selected by argv[0] basename or argv[1]).
Device power state lives in $FAKE_MTK_DIR/state.json, shared with fake_mtkp.py."""
import json
import os
import sys

D = os.environ["FAKE_MTK_DIR"]


def st():
    return json.load(open(os.path.join(D, "state.json")))


def save(s):
    p = os.path.join(D, "state.json")
    json.dump(s, open(p + ".t", "w"))
    os.replace(p + ".t", p)


def autopower(s):
    """FAKE_AUTOPOWER=1 plays the human: a unit stuck in DA mode gets the 10 s POWER hold (on the second
    poll, so the tool can see 0e8d:2001 first); a powered-off unit gets a POWER press and boots what the
    misc BCB says (recovery/fastbootd or Android). The booting poll itself still reports nothing."""
    if os.environ.get("FAKE_AUTOPOWER") != "1":
        return s
    if s["power"] == "da-stuck":
        s["stuck_polls"] = s.get("stuck_polls", 0) + 1
        if s["stuck_polls"] >= 2:
            usb = os.path.join(os.environ.get("CLIP_USB_SYSFS", os.path.join(D, "usb")), "1-1")
            for f in ("idVendor", "idProduct"):
                try:
                    os.remove(os.path.join(usb, f))
                except OSError:
                    pass
            s["power"], s["stuck_polls"] = "off", 0
        save(s)
    elif s["power"] in ("off", "preloader-loop"):
        m = json.load(open(os.path.join(D, "model.json")))
        misc = [p for p in m["layout"] if p["name"] == "misc"][0]
        with open(os.path.join(D, "emmc.img"), "rb") as f:
            f.seek(misc["start"])
            bcb = f.read(0x100)
        s["power"] = "fastbootd" if bcb.startswith(b"boot-recovery") and b"--fastboot" in bcb else "booting"
        s.setdefault("power_presses", 0)
        s["power_presses"] += 1
        save(s)
    elif s["power"] == "booting":
        s["power"] = "android"
        save(s)
    return s


def adb(args):
    if args and args[0] == "-s":
        args = args[2:]
    s = st()
    if args[:1] == ["devices"]:
        s = autopower(s)
        print("List of devices attached")
        if s["power"] == "android":
            print("FAKE0001\tdevice")
        return 0
    if args[:1] == ["reboot"]:
        if s["power"] != "android":
            print("error: no devices/emulators found", file=sys.stderr)
            return 1
        s["power"] = "preloader"
        save(s)
        return 0
    if args[:1] == ["shell"]:
        cmd = " ".join(args[1:])
        if cmd == "dumpsys battery":
            b = {"level": 85, "voltage": 4100, "status": 2, "usb": True}
            bp = os.path.join(D, "battery.json")
            if os.path.exists(bp):
                b.update(json.load(open(bp)))
            print("Current Battery Service state:\n  AC powered: false\n  USB powered: %s\n  Wireless powered: false\n"
                  "  status: %d\n  health: 2\n  present: true\n  level: %d\n  scale: 100\n  voltage: %d\n"
                  "  temperature: 280\n  technology: Li-ion" % ("true" if b["usb"] else "false", b["status"],
                                                                 b["level"], b["voltage"]))
            return 0
        canned = {"getprop sys.boot_completed": "1", "getenforce": "Enforcing",
                  "getprop ro.boot.slot_suffix": "_b", "getprop ro.boot.verifiedbootstate": "orange"}
        if cmd in canned:
            print(canned[cmd])
        elif cmd.startswith("service list"):
            print("1\tandroid.hardware.light.ILights/default: []\n2\tandroid.hardware.health.IHealth/default: []")
        elif cmd.startswith("ls -l /dev/ttyS1"):
            print("crw-rw---- 1 system system 4, 65 2026-12-18 07:00 /dev/ttyS1")
        elif cmd.startswith("ps -A"):
            print("NAME\ninit\nxc-posild\nposrelay\nsystem_server")
        elif cmd.startswith("dumpsys telephony.registry"):
            print("  mDataConnectionState=2")
        elif cmd.startswith("ping"):
            print("2 packets transmitted, 2 received, 0% packet loss")
        return 0
    if args[:1] == ["logcat"]:
        print('12-18 07:00:01.000 1 1 W init: type=1400 audit(0.0:1): avc:  denied  { read } for name="x" '
              'scontext=u:r:posrelay:s0 tcontext=u:object_r:sysfs:s0 tclass=file permissive=0')
        return 0
    return 0


def fastboot(args):
    s = st()
    if args[:1] == ["devices"]:
        s = autopower(s)
        if s["power"] == "fastbootd":
            print("FAKE0001\tfastboot")
        return 0
    if s["power"] != "fastbootd":
        print("< waiting for any device >", file=sys.stderr)
        return 1
    if args[:1] == ["getvar"]:
        v = {"is-userspace": "yes", "current-slot": "b", "snapshot-update-status": "none"}.get(args[1], "")
        print("%s: %s" % (args[1], v), file=sys.stderr)
        print("Finished. Total time: 0.001s", file=sys.stderr)
        return 0
    if args[:1] == ["flash"]:
        s.setdefault("fastboot_flashed", []).append([args[1], os.path.getsize(args[2])])
        save(s)
        print("Sending '%s_b' OKAY\nWriting '%s_b' OKAY" % (args[1], args[1]), file=sys.stderr)
        return 0
    if args[:1] == ["reboot"]:
        s["power"] = "preloader"
        save(s)
        return 0
    return 1


if __name__ == "__main__":
    tool = sys.argv[1]
    sys.exit(adb(sys.argv[2:]) if tool == "adb" else fastboot(sys.argv[2:]))
