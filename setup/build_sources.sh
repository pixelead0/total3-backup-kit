#!/usr/bin/env bash
# build_sources.sh: build what the image puts in /system from this repo's own sources:
#   posrelay (sources/posrelay, Android NDK)  -> sources/posrelay/out/posrelay
#   the POS Test app (sources/app, SDK + JDK) -> sources/app/out/app.apk, signed with this machine's key
# (su is built by the factory itself on every lab build, also with the NDK.)
#   setup/build_sources.sh [--app-keystore FILE] [--force]
# --app-keystore: sign with an existing key (storepass/keypass 'android', alias 'debug'), e.g. the key
#   an already-flashed unit's app was signed with, so a new build installs over it as an update.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
FORCE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --app-keystore) export TOTAL3_APP_KEYSTORE=$(readlink -f "${2:?}"); shift 2;;
    --force) FORCE=1; shift;;
    *) echo "build_sources: unknown argument $1" >&2; exit 2;;
  esac
done
# shellcheck disable=SC1091
. "$REPO/setup/env.sh"
log() { echo "==> sources: $*"; }
[ -x "$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/clang" ] || { echo "NDK missing at $NDK: run setup/fetch.py" >&2; exit 1; }
[ -f "$ANDROID_JAR" ] || { echo "android.jar missing at $ANDROID_JAR: run setup/fetch.py" >&2; exit 1; }

if [ "$FORCE" = 1 ] || [ ! -f "$REPO/sources/posrelay/out/posrelay" ] \
   || [ "$REPO/sources/posrelay/src/posrelay.c" -nt "$REPO/sources/posrelay/out/posrelay" ]; then
  log "posrelay (NDK r27c)"
  bash "$REPO/sources/posrelay/build.sh" >"$TOTAL3_CACHE/posrelay-build.log" 2>&1 \
    || { tail -20 "$TOTAL3_CACHE/posrelay-build.log"; echo "posrelay build failed" >&2; exit 1; }
fi
log "posrelay: $(sha256sum "$REPO/sources/posrelay/out/posrelay" | cut -c1-16)…"

if [ "$FORCE" = 1 ] || [ ! -f "$REPO/sources/app/out/app.apk" ]; then
  log "POS Test app (build-tools 37.0.0, android-30), key $TOTAL3_APP_KEYSTORE"
  bash "$REPO/sources/app/build.sh" >"$TOTAL3_CACHE/app-build.log" 2>&1 \
    || { tail -20 "$TOTAL3_CACHE/app-build.log"; echo "app build failed" >&2; exit 1; }
fi
log "app: $(sha256sum "$REPO/sources/app/out/app.apk" | cut -c1-16)…, signer $(apksigner verify --print-certs "$REPO/sources/app/out/app.apk" 2>/dev/null | sed -n 's/.*certificate SHA-256 digest: \(.\{16\}\).*/\1…/p' | head -1)"
