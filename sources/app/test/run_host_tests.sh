#!/usr/bin/env bash
# Host-side unit test of the pure-Java POSIL codec / protocol helpers (plain javac + java, no android.jar).
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=out/hosttest
rm -rf "$OUT"; mkdir -p "$OUT"
PURE=(PosilConst PosilCodec Tlv PrinterProto PiccProto IccProto MsrProto Apdu RequestPolicy Serials)
srcs=()
for c in "${PURE[@]}"; do srcs+=("src/com/clip/postest/posil/$c.java"); done
srcs+=("src/com/clip/postest/display/PanelFormat.java")
# the classes under test must stay android-free (that is what makes this test possible)
if grep -l '^import android\.' "${srcs[@]}"; then echo "FATAL: a pure protocol class imports android.*"; exit 1; fi
javac -encoding UTF-8 --release 11 -d "$OUT" "${srcs[@]}" test/PosilHostTest.java
java -cp "$OUT" com.clip.postest.posil.PosilHostTest
