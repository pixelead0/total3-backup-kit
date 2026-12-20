#!/usr/bin/env bash
# Offline tests (no device is touched: MTKP points at tests/fake_mtkp.py, adb at tests/fake_tools.py).
#   tests/run_tests.sh               results in tests/RESULTS.txt (not committed)
#   KEEP_TMP=1 tests/run_tests.sh    keep the fake devices/units for inspection
set -uo pipefail
T=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
R=$(cd "$T/.." && pwd)
PY="${KIT_PYTHON:-$R/.venv/bin/python3}"
[ -x "$PY" ] || PY=python3
. "$R/setup/host_env.sh"
export PYTHONDONTWRITEBYTECODE=1 MTK_PKG_ROOT="${MTK_PKG_ROOT:-$R/build/mtkclient-kit}" KIT_PYTHON="$PY"
"$PY" "$R/mtkclient/build_mtkclient.py" --verify-only --dst "$MTK_PKG_ROOT" || { echo "build the patched mtkclient first: ./kit setup"; exit 2; }
cd "$T"
{
  echo "# kit offline tests $(date -u +%FT%TZ) on $(uname -n), $("$PY" --version 2>&1)"
  "$PY" -W ignore::ResourceWarning -m unittest -v test_carrier 2>&1
  "$PY" -W ignore::ResourceWarning -m unittest -v test_progress 2>&1
  "$PY" -W ignore::ResourceWarning -m unittest -v test_kit 2>&1
} | tee "$T/RESULTS.txt"
grep -E "^(OK|FAILED)" "$T/RESULTS.txt"
! grep -q "^FAILED" "$T/RESULTS.txt"
