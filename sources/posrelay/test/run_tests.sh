#!/usr/bin/env bash
# run_tests.sh - functional tests of posrelay (no device): host x86_64 build and the
# aarch64 bionic build under qemu-aarch64. Results: test/out/<variant>/{results.txt,posrelay.log,fake_posild.jsonl}
set -u
cd "$(dirname "$0")"
B=../out/test
rc=0
python3 -I run_tests.py out/x86_64 "$B/posrelay_x86_64" || rc=1
python3 -I run_tests.py out/qemu_aarch64 qemu-aarch64 "$B/posrelay_aarch64_static" || rc=1
echo "== summary"; tail -n1 out/*/results.txt
exit $rc
