#!/usr/bin/env bash
# check_flasher.sh: is everything the flasher (provision.sh build/flash) needs on this machine?
# Prints one [OK  ]/[FAIL] line per item; exit 0 only if nothing FAILs. Run by ./kit setup and by
# './provision.sh deps'. Fix: ./kit setup --install-packages (packages) / ./kit setup (cache, builds).
set -uo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck disable=SC1091
. "$REPO/setup/env.sh"
bad=0
row() { printf '  [%s] %-44s %s\n' "$1" "$2" "$3"; [ "$1" = FAIL ] && bad=$((bad + 1)); return 0; }
tool() { if command -v "$1" >/dev/null 2>&1; then row "OK  " "tool $1" "$(command -v "$1")"; else row FAIL "tool $1" "missing (${2:-package})"; fi; }

echo "==> flasher: host tools"
for t in lpmake lpdump lpunpack img2simg simg2img avbtool; do tool "$t" "android-tools"; done
for t in debugfs e2fsck resize2fs tune2fs dumpe2fs; do tool "$t" "e2fsprogs"; done
if command -v dump.erofs >/dev/null || command -v fsck.erofs >/dev/null; then row "OK  " "tool dump.erofs/fsck.erofs" "$(command -v dump.erofs fsck.erofs | tr '\n' ' ')"
else row FAIL "tool dump.erofs/fsck.erofs" "missing (erofs-utils)"; fi
tool xmllint "libxml2 / libxml2-utils"; tool lz4 lz4; tool unzip unzip; tool flock util-linux; tool column "util-linux / bsdextrautils"
tool file file; tool gcc gcc; tool make make; tool java "a JDK"; tool javac "a JDK"; tool keytool "a JDK"
if printf '#include <pcre2.h>\n' | gcc -DPCRE2_CODE_UNIT_WIDTH=8 -E - >/dev/null 2>&1; then row "OK  " "pcre2 headers" "found"
else row FAIL "pcre2 headers" "missing (pcre2 / libpcre2-dev)"; fi

echo "==> flasher: cache $TOTAL3_CACHE (setup/fetch.py, setup/build_selinux.sh)"
if [ -f "$TOTAL3_GSI_IMG" ] && [ "$(stat -c %s "$TOTAL3_GSI_IMG")" = 1899589632 ]; then row "OK  " "AOSP 15 GSI system.img" "$TOTAL3_GSI_IMG"
else row FAIL "AOSP 15 GSI system.img" "missing at $TOTAL3_GSI_IMG"; fi
[ -x "$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/clang" ] && row "OK  " "Android NDK r27c" "$NDK" || row FAIL "Android NDK r27c" "missing at $NDK"
for t in aapt aapt2 d8 zipalign apksigner dexdump; do
  [ -x "$TOTAL3_BUILD_TOOLS/$t" ] && row "OK  " "build-tools $t" "$TOTAL3_BUILD_TOOLS/$t" || row FAIL "build-tools $t" "missing in $TOTAL3_BUILD_TOOLS"
done
[ -f "$ANDROID_JAR" ] && row "OK  " "android-30 android.jar" "$ANDROID_JAR" || row FAIL "android-30 android.jar" "missing"
for t in secilc chkcon sepol_check_access sepol_compute_create; do
  [ -x "$SELINUX_TOOLS/$t" ] && row "OK  " "selinux $t" "$SELINUX_TOOLS/$t" || row FAIL "selinux $t" "missing (setup/build_selinux.sh)"
done
[ -f "$SELINUX_TOOLS/../lib/libsepol.a" ] && row "OK  " "libsepol.a (check_seapp)" "found" || row FAIL "libsepol.a (check_seapp)" "missing"
[ -x "$SEINFO" ] && row "OK  " "setools seinfo" "$SEINFO" || row FAIL "setools seinfo" "missing"

echo "==> flasher: built from this repo (setup/build_sources.sh)"
[ -f "$REPO/sources/posrelay/out/posrelay" ] && row "OK  " "posrelay" "sources/posrelay/out/posrelay" || row FAIL "posrelay" "not built"
[ -f "$REPO/sources/app/out/app.apk" ] && row "OK  " "POS Test app" "sources/app/out/app.apk" || row FAIL "POS Test app" "not built"
[ -f "$TOTAL3_APP_KEYSTORE" ] && row "OK  " "app signing key (this machine)" "$TOTAL3_APP_KEYSTORE" || row FAIL "app signing key" "missing"
[ -f "$HOME/.android/adbkey.pub" ] && row "OK  " "adb public key (lab images trust it)" "$HOME/.android/adbkey.pub" \
  || row FAIL "adb public key" "missing: run 'adb keygen ~/.android/adbkey' (or ./kit setup)"

if [ "$bad" = 0 ]; then echo "flasher check OK"; exit 0; fi
echo "flasher check: $bad FAIL. Fix: ./kit setup --install-packages (packages), then ./kit setup"
exit 1
