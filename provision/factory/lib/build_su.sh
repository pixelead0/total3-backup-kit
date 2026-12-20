#!/usr/bin/env bash
# build_su.sh OUT_FILE - build AOSP's su (third_party/su/su.cpp) for the lab profile.
# aarch64, static, API 35, NDK r27 (override with NDK=...). Deterministic: no build-id, fixed paths.
set -euo pipefail
OUT=${1:?usage: build_su.sh OUT_FILE}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
SRC=$HERE/third_party/su
NDK=${NDK:-${TOTAL3_CACHE:-$HOME/.cache/total3}/android-ndk-r27c}   # fetched by setup
CXX=$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android35-clang++
STRIP=$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip
[ -x "$CXX" ] || { echo "ERROR: NDK clang++ not found: $CXX" >&2; exit 1; }
want=$(sed -n 's/^  sha256:  //p' "$SRC/SOURCE.txt")
got=$(sha256sum "$SRC/su.cpp" | cut -d' ' -f1)
[ "$want" = "$got" ] || { echo "ERROR: su.cpp sha256 $got != SOURCE.txt $want" >&2; exit 1; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
cp "$SRC/su.cpp" "$T/su.cpp"; mkdir -p "$T/include"; cp -r "$SRC/include/private" "$T/include/"
( cd "$T" && "$CXX" -std=c++17 -O2 -Wall -Werror -Wno-vla-cxx-extension -static -fno-exceptions -fno-rtti \
    -ffile-prefix-map="$T"=. -Wl,--build-id=none -Iinclude -o su su.cpp )
"$STRIP" --strip-all "$T/su"
install -m 0755 "$T/su" "$OUT"
file "$OUT" 2>/dev/null || true
sha256sum "$OUT"
