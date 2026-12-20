#!/usr/bin/env bash
# build.sh - builds posrelay
#   out/posrelay                 aarch64 Android (API 35, PIE, dynamic: libc + liblog), stripped  <- ship this
#   out/posrelay.unstripped      same, with symbols
#   out/test/posrelay_x86_64     host glibc build of the same source (stderr logging), for test/
#   out/test/posrelay_aarch64_static  static bionic build (no liblog) to run under qemu-aarch64
set -euo pipefail
cd "$(dirname "$0")"
NDK=${NDK:-${TOTAL3_CACHE:-$HOME/.cache/total3}/android-ndk-r27c}   # fetched by setup
TC=$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin
API=35
CFLAGS=(-std=c11 -O2 -Wall -Wextra -Werror -Wformat=2 -Wshadow -Wno-unused-parameter
        -fstack-protector-strong -D_FORTIFY_SOURCE=2 -fno-strict-aliasing)
mkdir -p out/test
"$TC/aarch64-linux-android$API-clang" "${CFLAGS[@]}" -fPIE -pie \
    -Wl,-z,relro,-z,now -Wl,-z,max-page-size=16384 -Wl,--build-id=sha1 \
    -o out/posrelay.unstripped src/posrelay.c -llog
"$TC/llvm-strip" --strip-all -o out/posrelay out/posrelay.unstripped
"$TC/aarch64-linux-android$API-clang" "${CFLAGS[@]}" -DPOSRELAY_NO_LIBLOG -static \
    -o out/test/posrelay_aarch64_static src/posrelay.c
gcc "${CFLAGS[@]}" -o out/test/posrelay_x86_64 src/posrelay.c
(cd out && sha256sum posrelay posrelay.unstripped > posrelay.sha256)
echo "== out/posrelay"; file out/posrelay
"$TC/llvm-readelf" -d out/posrelay | grep -E "NEEDED|FLAGS|RUNPATH|RPATH" || true
"$TC/llvm-readelf" -l out/posrelay | grep -E "INTERP|Requesting" || true
"$TC/llvm-readelf" -n out/posrelay | grep -iE "android|ndk|build id" | head -5 || true
cat out/posrelay.sha256
