#!/usr/bin/env python3
"""parsecheck2.py PKG_ROOT SCRIPT: feed every script line through the mtkclient package's own
argparse parser (exactly like 'mtk.py script' does: line.split(" ")) without touching USB.
Generalises diag_20261217/parsecheck.py to any package root (v1 ~/mtk_patched or v2 copy)."""
import argparse
import io
import os
import runpy
import sys

pkg, script = sys.argv[1], sys.argv[2]
sys.path.insert(0, pkg)
cap = {}
orig = argparse.ArgumentParser.parse_args


def grab(self, *a, **k):
    cap["p"] = self
    raise SystemExit(0)


argparse.ArgumentParser.parse_args = grab
sys.argv = ["mtk.py", "printgpt"]
try:
    runpy.run_path(os.path.join(pkg, "mtkclient", "mtk.py"), run_name="__main__")
except SystemExit:
    pass
argparse.ArgumentParser.parse_args = orig
if "p" not in cap:
    print("RESULT: could not load the mtkclient parser from %s" % pkg)
    sys.exit(2)
p = cap["p"]
bad = 0
with open(script) as f:
    lines = f.read().splitlines()
for n, line in enumerate(lines, 1):
    err, saved = io.StringIO(), sys.stderr
    sys.stderr = err
    try:
        p.parse_args(line.split(" "))
        ok = True
    except SystemExit:
        ok = False
    finally:
        sys.stderr = saved
    if not ok:
        bad += 1
        why = [x for x in err.getvalue().splitlines() if "error:" in x]
        print("BAD line %d: %s%s" % (n, line, ("   <- " + why[-1].strip()) if why else ""))
print("RESULT:", "ALL LINES PARSE" if not bad else "%d BAD" % bad)
sys.exit(1 if bad else 0)
