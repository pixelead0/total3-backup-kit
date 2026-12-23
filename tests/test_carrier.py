"""Unit tests of kit carrier: the APN decision, and reading the stock APN list out of a backup's super.bin
(the latter needs mkfs.erofs from erofs-utils; skipped without it)."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import fixture  # noqa: E402
from kitlib import carrier  # noqa: E402
from kitlib.common import Console  # noqa: E402

# A slice of the first unit's real stock list (system_b /system/etc/apns-conf.xml, June 2026 dump).
STOCK = [
    {"carrier": "Telcel Mexico", "mcc": "334", "mnc": "20", "apn": "internet.itelcel.com", "type": "default,ia,supl,xcap", "protocol": "IPV4V6"},
    {"carrier": "Telcel MMS", "mcc": "334", "mnc": "20", "apn": "mms.itelcel.com", "type": "mms"},
    {"carrier": "Telcel Mexico", "mcc": "334", "mnc": "020", "apn": "internet.itelcel.com", "type": "default,ia,supl,xcap", "protocol": "IPV4V6"},
    {"carrier": "Telcel IMS", "mcc": "334", "mnc": "020", "apn": "ims", "type": "ims"},
    {"carrier": "Internet 5G", "mcc": "334", "mnc": "050", "apn": "web.5g.attmex.mx", "type": "default,xcap", "protocol": "IPV4V6"},
    {"carrier": "XCAP(wifi)", "mcc": "334", "mnc": "050", "apn": "web.5g.attmex.mx", "type": "xcap"},
    {"carrier": "Megamovil Internet", "mcc": "334", "mnc": "050", "apn": "5g.mega45g.com", "type": "default", "mvno_type": "gid", "mvno_match_data": "4D454741"},
    {"carrier": "AT&T", "mcc": "334", "mnc": "070", "apn": "ott.iot.attmex.mx", "type": "default,xcap", "protocol": "IPV4V6", "roaming_protocol": "IPV4V6"},
    {"carrier": "Internet", "mcc": "334", "mnc": "090", "apn": "wap.attmex.mx", "type": "default,xcap"},
    {"carrier": "Yobi/Maxcom", "mcc": "334", "mnc": "110", "apn": "internet.oxio.com", "type": "default,supl"},
    {"carrier": "Vialterna", "mcc": "334", "mnc": "170", "apn": "internet.oxio.com", "type": "default,supl"},
    {"carrier": "Choice A", "mcc": "334", "mnc": "999", "apn": "a.example", "type": "default"},
    {"carrier": "Choice B", "mcc": "334", "mnc": "999", "apn": "b.example", "type": "default"},
]


def ctx(**kw):
    d = dict(numeric=None, carrier_set=None, carrier_apn=None, roaming="auto")
    d.update(kw)
    return argparse.Namespace(**d)


def bk(entries=STOCK):
    return {"slot": "_b", "entries": entries, "firmware": {"system:ro.build.display.id": "TEST"}}


class Decide(unittest.TestCase):
    def test_att_iot_uses_the_proven_entry(self):
        out, apn = carrier.decide(ctx(numeric="334070"), None, bk())
        self.assertEqual(out["status"], "decided")
        self.assertEqual(out["apn"]["apn"], "ott.iot.attmex.mx")
        self.assertEqual(out["apn"]["carrier_id"], "1915")
        self.assertEqual(out["apn"]["type"], carrier.PROVEN_TYPE)
        self.assertEqual(out["drop_carrier_id"], ["1915"])
        self.assertEqual(out["drop_numeric"], ["334050", "334070"])
        self.assertFalse(out["data_roaming"])

    def test_numeric_from_adb(self):
        out, apn = carrier.decide(ctx(), {"gsm.sim.operator.numeric": "334070", "gsm.operator.isroaming": "false"}, bk())
        self.assertEqual(out["apn"]["apn"], "ott.iot.attmex.mx")

    def test_telcel_two_mnc_forms_one_apn(self):
        out, apn = carrier.decide(ctx(numeric="334020"), None, bk())
        self.assertEqual(out["status"], "decided", out)
        self.assertEqual(out["apn"]["apn"], "internet.itelcel.com")
        self.assertEqual(out["apn"]["type"], carrier.PROVEN_TYPE)
        self.assertEqual(out["stock_type"], "default,ia,supl,xcap")
        self.assertEqual(set(out["drop_numeric"]), {"33420", "334020"})
        self.assertEqual(out["drop_carrier_id"], [])

    def test_mvno_entries_are_not_chosen(self):
        out, apn = carrier.decide(ctx(numeric="334050"), None, bk())
        self.assertEqual(out["apn"]["apn"], "web.5g.attmex.mx")

    def test_several_choices_need_apn(self):
        out, apn = carrier.decide(ctx(numeric="334999"), None, bk())
        self.assertEqual(out["status"], "needs-choice")
        self.assertIsNone(apn)
        out, apn = carrier.decide(ctx(numeric="334999", carrier_apn="b.example"), None, bk())
        self.assertEqual(out["apn"]["apn"], "b.example")

    def test_unknown_sim_lists_home_entries(self):
        out, apn = carrier.decide(ctx(), None, bk())
        self.assertEqual(out["status"], "unknown-sim")
        self.assertTrue(any(e["apn"] == "ott.iot.attmex.mx" for e in out["home_entries"]))

    def test_no_stock_entry(self):
        out, apn = carrier.decide(ctx(numeric="334123"), None, bk())
        self.assertEqual(out["status"], "no-stock-entry")

    def test_manual_roaming_iot_sim(self):
        out, apn = carrier.decide(ctx(carrier_set=["mcc=901", "mnc=28", "apn=iot.example", "carrier=Global IoT"]),
                                  None, bk())
        self.assertEqual(out["status"], "decided")
        self.assertTrue(out["data_roaming"])
        self.assertIn("not 334", out["data_roaming_why"])
        self.assertEqual(out["apn"]["mcc"], "901")
        self.assertEqual(set(out["drop_numeric"]), {"90128", "901028"})

    def test_roaming_override(self):
        out, apn = carrier.decide(ctx(numeric="334070", roaming="on"), None, bk())
        self.assertTrue(out["data_roaming"])

    def test_att_factory_args_equal_todays_factory(self):
        out, apn = carrier.decide(ctx(numeric="334070"), None, bk())
        our_apn = ('carrier_id="1915" carrier="AT&T IoT" mcc="334" mnc="070" apn="ott.iot.attmex.mx" '
                   'type="default,supl,hipri,dun,ia" protocol="IPV4V6" roaming_protocol="IPV4V6"')  # build_artifacts.sh
        self.assertEqual(carrier.factory_args(out), ["--apn", our_apn, "--apn-drop-carrier-id", "1915",
                                                     "--apn-drop-numeric", "334050", "--apn-drop-numeric", "334070"])

    def test_att_carrier_json_is_accepted_by_the_factory(self):
        """K42: the '&' of 'AT&T IoT' is escaped by build_artifacts.sh, not rejected; '<' still is."""
        script = os.path.join(HERE, "..", "provision", "factory", "build_artifacts.sh")
        with open(script) as f:
            code = f.read().split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]        # the carrier.json reader
        out, apn = carrier.decide(ctx(numeric="334070"), None, bk())
        out.update(format="clip-carrier/1", status="decided")

        def read(d):
            with tempfile.TemporaryDirectory(prefix="kitcar_") as tmp:
                path = os.path.join(tmp, "carrier.json")
                with open(path, "w") as f:
                    json.dump(d, f)
                return subprocess.run([sys.executable, "-I", "-c", code, path, "args"], capture_output=True, text=True)
        r = read(out)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = r.stdout.splitlines()
        self.assertEqual([got[0], got[1].replace("&amp;", "&")] + got[2:], carrier.factory_args(out))
        self.assertIn('carrier="AT&amp;T IoT"', got[1])
        out["apn"] = dict(out["apn"], carrier="A<B")
        self.assertIn("unsupported apn attribute", read(out).stderr)

    def test_roaming_sim_factory_args(self):
        out, apn = carrier.decide(ctx(carrier_set=["mcc=901", "mnc=28", "apn=iot.example"]), None, bk())
        a = carrier.factory_args(out)
        self.assertIn("/system/product/etc/build.prop:ro.com.android.dataroaming=true", a)

    def test_report_text(self):
        out, apn = carrier.decide(ctx(numeric="334070"), None, bk())
        t = carrier.report_text(out)
        self.assertIn('apn="ott.iot.attmex.mx"', t)


@unittest.skipUnless(shutil.which("mkfs.erofs") and shutil.which("dump.erofs"), "needs erofs-utils")
class FromBackup(unittest.TestCase):
    def test_reads_the_stock_list_from_super(self):
        tmp = tempfile.mkdtemp(prefix="kitcar_")
        try:
            root = os.path.join(tmp, "root")
            os.makedirs(os.path.join(root, "system", "etc"))
            xml = ['<?xml version="1.0" encoding="utf-8"?>', "<apns version=\"8\">"]
            for e in STOCK:
                xml.append("  <apn %s />" % " ".join('%s="%s"' % (k, v.replace("&", "&amp;")) for k, v in e.items()))
            xml.append("</apns>")
            open(os.path.join(root, "system", "etc", "apns-conf.xml"), "w").write("\n".join(xml) + "\n")
            open(os.path.join(root, "system", "build.prop"), "w").write(
                "ro.build.display.id=r2351_kozen_b1_kozenos_poi_payclip_TEST\nro.system.build.date=today\n")
            img = os.path.join(tmp, "system.img")
            subprocess.run(["mkfs.erofs", img, root], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            n = (os.path.getsize(img) + 4095) // 4096 * 4096
            off = 1 << 20
            sup = bytearray(fixture.lp_super(off + n + (1 << 20), [("system_a", [], ""), ("system_b", [(off, n)], "")]))
            sup[off:off + os.path.getsize(img)] = open(img, "rb").read()
            b = os.path.join(tmp, "backup")
            os.makedirs(b)
            open(os.path.join(b, "super.bin"), "wb").write(bytes(sup))
            open(os.path.join(b, "BACKUP_INFO"), "w").write("current_slot=_b\n")
            res = carrier.from_backup(Console(quiet=True), b, tmp)
            self.assertEqual(res["apn_source"], "system_b:/system/etc/apns-conf.xml")
            self.assertEqual(len(res["entries"]), len(STOCK))
            self.assertEqual(res["firmware"]["system:ro.build.display.id"], "r2351_kozen_b1_kozenos_poi_payclip_TEST")
            out, apn = carrier.decide(ctx(numeric="334070"), None, res)
            self.assertEqual(out["apn"]["apn"], "ott.iot.attmex.mx")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
