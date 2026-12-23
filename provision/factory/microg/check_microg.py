#!/usr/bin/env python3
"""check_microg.py: check the microG inputs before they go into the image.

    check_microg.py --gms APK --vending APK --aurora APK --framework-res APK --privapp XML --defaults XML
                    [--aapt2 aapt2] [--apksigner apksigner]

Stops the build unless: every APK has the expected package name and exactly the pinned signer; and the
privapp allowlist names (as granted or denied) every privileged permission that microG requests, with the
protection levels read from this GSI's framework-res.apk. A gap there is a boot loop, not a warning.
"""
import argparse
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

MICROG = "9bd06727e62796c0130eb6dab39b73157451582cbd138e86c468acc395d14165"   # O=NOGAPPS Project (= REAL in MicrogSignature.smali)
AURORA = "5c83c7672b929955dc0a1db89a5e6ae4389e2eae7ec939956041694e5815f532"   # F-Droid's signer for com.aurora.store
PRIVILEGED = 0x10
DANGEROUS = 1


def die(msg):
    sys.exit("check_microg: " + msg)


def out(*cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        die("%s failed: %s" % (" ".join(cmd[:3]), p.stderr.decode(errors="replace")[-500:]))
    return p.stdout.decode(errors="replace")


def protection_levels(xmltree):
    """{permission: protectionLevel} from 'aapt2 dump xmltree --file AndroidManifest.xml framework-res.apk'."""
    levels, name, inside = {}, None, False
    for line in xmltree.splitlines():
        m = re.match(r"\s*E: (\S+)", line)
        if m:
            inside, name = m.group(1) == "permission", None
            continue
        if not inside:
            continue
        m = re.search(r':name\(0x01010003\)="([^"]+)"', line)
        if m:
            name = m.group(1)
            levels[name] = 0
        m = re.search(r":protectionLevel\(0x01010009\)=(0x[0-9a-fA-F]+|\d+)", line)
        if m:
            if name is None:
                die("framework-res.apk: protectionLevel before name; cannot read the permission levels")
            levels[name] = int(m.group(1), 0)
    return levels


def requested(perm_dump):
    return set(re.findall(r"^uses-permission[^:\n]*: name='([^']+)'", perm_dump, re.M))


def allowlist(path):
    r = {}
    for e in ET.parse(path).getroot().findall("privapp-permissions"):
        r[e.get("package")] = ({p.get("name") for p in e.findall("permission")}, {p.get("name") for p in e.findall("deny-permission")})
    return r


def gaps(req, levels, allow, deny):
    """(privileged but unlisted, listed but not requested/privileged)"""
    priv = {p for p in req if levels.get(p, 0) & PRIVILEGED}
    return sorted(priv - allow - deny), sorted((allow | deny) - priv)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for o in ("gms", "vending", "aurora", "framework-res", "privapp", "defaults"):
        ap.add_argument("--" + o, required=True)
    ap.add_argument("--aapt2", default="aapt2")
    ap.add_argument("--apksigner", default="apksigner")
    a = ap.parse_args()
    levels = protection_levels(out(a.aapt2, "dump", "xmltree", "--file", "AndroidManifest.xml", a.framework_res))
    if len(levels) < 500 or not levels.get("android.permission.INSTALL_PACKAGES", 0) & PRIVILEGED:
        die("could not read the platform permissions (%d found)" % len(levels))
    allow = allowlist(a.privapp)
    defaults = {e.get("package"): {p.get("name") for p in e.findall("permission")} for e in ET.parse(a.defaults).getroot()}
    apks = (("com.google.android.gms", a.gms, MICROG), ("com.android.vending", a.vending, MICROG), ("com.aurora.store", a.aurora, AURORA))
    for pkg, apk, cert in apks:
        m = re.search(r"^package: name='([^']+)' versionCode='(\d+)' versionName='([^']*)'", out(a.aapt2, "dump", "badging", apk), re.M)
        if not m or m.group(1) != pkg:
            die("%s is not %s" % (apk, pkg))
        got = set(re.findall(r"certificate SHA-256 digest: ([0-9a-f]{64})", out(a.apksigner, "verify", "--print-certs", apk)))
        if got != {cert}:
            die("%s: signer %s, expected %s" % (pkg, sorted(got), cert))
        print("ok %s %s (%s), signer %s" % (pkg, m.group(3), m.group(2), cert[:16]))
        if cert != MICROG:
            continue
        req = requested(out(a.aapt2, "dump", "permissions", apk))
        missing, stale = gaps(req, levels, *allow.get(pkg, (set(), set())))
        if missing:
            die("%s requests privileged permissions missing from the allowlist (this would boot-loop): %s" % (pkg, ", ".join(missing)))
        if stale:
            die("%s: allowlist entries that are not privileged permissions it requests: %s" % (pkg, ", ".join(stale)))
        bad = sorted(p for p in defaults.get(pkg, ()) if p not in req or levels.get(p, 0) & 0xF != DANGEROUS)
        if bad:
            die("%s: default grants it does not request or that are not runtime permissions: %s" % (pkg, ", ".join(bad)))
        print("ok %s: %d privileged permissions all listed (%d denied), %d default grants" % (
            pkg, sum(map(len, allow[pkg])), len(allow[pkg][1]), len(defaults.get(pkg, ()))))


if __name__ == "__main__":
    main()
