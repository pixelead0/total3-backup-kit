#!/usr/bin/env bash
# Offline test harness for the flasher (no device is touched: MTKP points at tests/fake_mtkp.py).
#   flash/tests/run_tests.sh            unit + end-to-end tests, results in flash/tests/RESULTS.txt
#   KEEP_TMP=1 flash/tests/run_tests.sh keep the fake devices/units for inspection
set -uo pipefail
T=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
F=$(cd "$T/.." && pwd)
R=$(cd "$F/../.." && pwd)                                    # the repo root
PY="${KIT_PYTHON:-$R/.venv/bin/python3}"; [ -x "$PY" ] || PY=python3
export PYTHONDONTWRITEBYTECODE=1 MTK_PKG_ROOT="${MTK_PKG_ROOT:-$R/build/mtkclient-kit}" KIT_PYTHON="$PY"
# the repo's patched mtkclient (./kit setup), checked against its pin; it must carry this seccfg_v4.py
"$PY" "$R/mtkclient/build_mtkclient.py" --verify-only --dst "$MTK_PKG_ROOT" >/dev/null || { echo "build the patched mtkclient first: ./kit setup"; exit 2; }
cmp -s "$F/lib/provlib/seccfg_v4.py" "$MTK_PKG_ROOT/mtkclient/Library/clip_seccfg_v4.py" || { echo "seccfg_v4.py differs from the mtkclient build"; exit 2; }
cd "$T"
{
  echo "# flasher offline tests $(date -u +%FT%TZ) on $(cat /etc/hostname 2>/dev/null || uname -n)"
  "$PY" -W ignore::ResourceWarning -m unittest -v test_units 2>&1
  "$PY" -W ignore::ResourceWarning -m unittest -v test_e2e 2>&1
} | tee "$T/RESULTS.txt"
grep -E "^(OK|FAILED)" "$T/RESULTS.txt"
! grep -q "^FAILED" "$T/RESULTS.txt"
