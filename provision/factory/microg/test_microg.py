#!/usr/bin/env python3
"""Offline tests for the microG option (no device, no downloads):  python3 provision/factory/microg/test_microg.py"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
import check_microg as cm  # noqa: E402
import patch_services as ps  # noqa: E402

GEN = """.method public final generatePackageInfo(Lcom/android/server/pm/pkg/PackageStateInternal;JI)Landroid/content/pm/PackageInfo;
    .registers 22
    invoke-static/range {v1 .. v13}, Lcom/android/server/pm/parsing/PackageInfoUtils;->generate(Lcom/android/server/pm/pkg/AndroidPackage;[IJJJ)Landroid/content/pm/PackageInfo;

    move-result-object v2

    .line 7
    if-nez v2, :cond_ad

    return-object v14

    :cond_ad
    iget-object v3, v2, Landroid/content/pm/PackageInfo;->applicationInfo:Landroid/content/pm/ApplicationInfo;
    return-object v2
.end method
"""


def read(*p):
    with open(os.path.join(*p), encoding="utf-8") as f:
        return f.read()


class Patch(unittest.TestCase):
    def test_call_goes_after_the_null_check(self):
        new = ps.patch_engine(GEN)
        added = [x for x in new.split("\n") if x not in GEN.split("\n")]
        self.assertEqual(added, [(ps.CALL % ("v1", "v2")).rstrip("\n")])
        self.assertLess(new.index(":cond_ad\n"), new.index("MicrogSignature;->apply"))

    def test_refuses_twice_none_or_two_sites(self):
        for bad in (ps.patch_engine(GEN), GEN.replace("PackageInfoUtils;->generate(", "Other;->generate("), GEN + GEN):
            with self.assertRaises(SystemExit):
                ps.patch_engine(bad)

    def test_changed_services_jar_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            j = os.path.join(d, "services.jar")
            with open(j, "wb") as f:
                f.write(b"another build")
            p = subprocess.run([sys.executable, "-I", os.path.join(HERE, "patch_services.py"), "--in", j, "--out", j + ".new",
                                "--smali", "x", "--baksmali", "x", "--work", os.path.join(d, "w")], capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("is not the reviewed one", p.stderr)
            self.assertFalse(os.path.exists(j + ".new"))

    def test_comparison_sees_real_changes_only(self):
        a = ".method a()V\n    if-eqz v0, :cond_1\n    :cond_1\n.end method\n.field public static X:Z = false\n"
        self.assertEqual(ps.normal(a), ps.normal(a.replace("cond_1", "cond_9f").replace(" = false", "")))
        for b in (a.replace("if-eqz", "if-nez"), a.replace("= false", "= true"), a.replace("v0", "v1")):
            self.assertNotEqual(ps.normal(a), ps.normal(b))

    def test_helper_accepts_only_microg(self):
        s = read(HERE, "MicrogSignature.smali")
        certs = re.findall(r'const-string v1, "([0-9a-f]{200,})"', s)
        self.assertEqual(len(certs), 2)
        self.assertEqual(ps.sha(bytes.fromhex(certs[1])), cm.MICROG)          # REAL = the signer check_microg pins
        self.assertEqual(re.findall(r'const-string v1, "(com\.[a-z.]+)"', s), ["com.google.android.gms", "com.android.vending"])


class Permissions(unittest.TestCase):
    TREE = """E: manifest
      E: permission (line=1)
        A: x:name(0x01010003)="p.PRIV" (Raw: "p.PRIV")
        A: x:protectionLevel(0x01010009)=0x00000012
      E: uses-permission (line=2)
        A: x:name(0x01010003)="p.PRIV" (Raw: "p.PRIV")
      E: permission (line=3)
        A: x:name(0x01010003)="p.RUNTIME" (Raw: "p.RUNTIME")
        A: x:protectionLevel(0x01010009)=0x00000001
"""

    def test_gaps(self):
        lv = cm.protection_levels(self.TREE)
        self.assertEqual(lv, {"p.PRIV": 0x12, "p.RUNTIME": 1})
        self.assertEqual(cm.gaps({"p.PRIV", "p.RUNTIME"}, lv, set(), set()), (["p.PRIV"], []))     # would boot-loop
        self.assertEqual(cm.gaps({"p.PRIV"}, lv, {"p.PRIV"}, set()), ([], []))
        self.assertEqual(cm.gaps({"p.PRIV"}, lv, set(), {"p.PRIV"}), ([], []))                     # denied counts as listed
        self.assertEqual(cm.gaps({"p.RUNTIME"}, lv, {"p.PRIV"}, set()), ([], ["p.PRIV"]))

    def test_xml_files(self):
        al = cm.allowlist(os.path.join(HERE, "privapp-permissions-microg.xml"))
        self.assertEqual(set(al), {"com.google.android.gms", "com.android.vending"})
        for allow, deny in al.values():
            self.assertFalse(allow & deny)
        for f in ("default-permissions-microg.xml", "sysconfig-microg.xml"):
            ET.parse(os.path.join(HERE, f))


class Wiring(unittest.TestCase):
    def test_downloads_are_pinned_and_optional(self):
        items = json.loads(read(REPO, "setup", "flasher-deps.json"))["items"]
        opt = {n for n, i in items.items() if i.get("optional") == "microg"}
        self.assertEqual(opt, {"microg-gms", "microg-vending", "aurora-store", "smali", "baksmali"})
        for n in opt:
            self.assertRegex(items[n]["sha256"], r"^[0-9a-f]{64}$")

    def test_factory_flag_defaults_to_off(self):
        t = read(REPO, "provision", "factory", "build_artifacts.sh")
        self.assertIn("MICROG=0", t)
        self.assertIn("microG not asked for but", t)


if __name__ == "__main__":
    unittest.main()
