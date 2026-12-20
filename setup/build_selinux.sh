#!/usr/bin/env bash
# build_selinux.sh: the SELinux tools the image factory's policy check needs
# (provision/factory/lib/verify_policy.sh), built from the pinned sources setup/fetch.py unpacked:
#   SELinux userspace 3.8.1: libsepol (+ chkcon, sepol_check_access), libselinux, secilc (the CIL compiler
#   Android's init runs); sepol_compute_create (setup/selinux/, ours); setools 4.6.0 (seinfo) in a venv.
# Output only under the cache: $TOTAL3_CACHE/selinux/{bin,lib,include,sbin} and $TOTAL3_CACHE/setools-venv.
# Needs: gcc, make, flex, pkg-config, pcre2 headers, python3 headers (setup.sh installs them).
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CACHE=${TOTAL3_CACHE:-$HOME/.cache/total3}
P=$CACHE/selinux
SRC=$CACHE/src
J=$(nproc 2>/dev/null || echo 4)
LOG=$CACHE/selinux-build.log
log() { echo "==> selinux: $*"; }
die() { echo "build_selinux: $*" >&2; echo "build log: $LOG" >&2; exit 1; }
for d in libsepol-3.8.1 libselinux-3.8.1 secilc-3.8.1 setools-4.6.0; do
  [ -d "$SRC/$d" ] || die "missing $SRC/$d: run 'python3 setup/fetch.py' first"
done
if [ "${1:-}" != --force ] && [ -x "$P/bin/secilc" ] && [ -x "$P/bin/sepol_compute_create" ] && [ -x "$CACHE/setools-venv/bin/seinfo" ]; then
  log "already built ($P)"; exit 0
fi
mkdir -p "$P/bin" "$P/lib" "$P/include"
: >"$LOG"
export PKG_CONFIG_PATH="$P/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
DIRS=(PREFIX="$P" LIBDIR="$P/lib" SHLIBDIR="$P/lib" BINDIR="$P/bin" SBINDIR="$P/sbin" INCLUDEDIR="$P/include" DESTDIR=)

log "libsepol 3.8.1 (+ chkcon, sepol_check_access)"
make -C "$SRC/libsepol-3.8.1" "${DIRS[@]}" CFLAGS="-O2" LDFLAGS="-L$P/lib -Wl,-rpath,$P/lib" \
  -j"$J" install >>"$LOG" 2>&1 || die "libsepol failed"

log "libselinux 3.8.1"
make -C "$SRC/libselinux-3.8.1" "${DIRS[@]}" CFLAGS="-I$P/include -O2" \
  LDFLAGS="-L$P/lib -Wl,-rpath,$P/lib" -j"$J" install >>"$LOG" 2>&1 || die "libselinux failed"

log "secilc 3.8.1"
make -C "$SRC/secilc-3.8.1" "${DIRS[@]}" CFLAGS="-I$P/include -O2" \
  LDFLAGS="-L$P/lib -Wl,-rpath,$P/lib" -j"$J" secilc secil2conf secil2tree >>"$LOG" 2>&1 || die "secilc failed"
install -m 0755 "$SRC/secilc-3.8.1/secilc" "$SRC/secilc-3.8.1/secil2conf" "$SRC/secilc-3.8.1/secil2tree" "$P/bin/"

log "sepol_compute_create (setup/selinux/sepol_compute_create.c)"
gcc -O2 -Wall -I"$P/include" -o "$P/bin/sepol_compute_create" "$HERE/selinux/sepol_compute_create.c" \
  "$P/lib/libsepol.a" >>"$LOG" 2>&1 || die "sepol_compute_create failed"

log "setools 4.6.0 (venv $CACHE/setools-venv)"
rm -rf "$CACHE/setools-venv"
python3 -m venv "$CACHE/setools-venv" >>"$LOG" 2>&1 || die "python3 -m venv failed"
"$CACHE/setools-venv/bin/pip" install --disable-pip-version-check -q -r "$HERE/selinux/requirements-setools.txt" \
  >>"$LOG" 2>&1 || die "pip install (setools build requirements) failed"
( export CFLAGS="-I$P/include" LDFLAGS="-L$P/lib -Wl,-rpath,$P/lib" SEPOL_SRC="$SRC/libsepol-3.8.1"
  "$CACHE/setools-venv/bin/pip" install --disable-pip-version-check -q --no-build-isolation "$SRC/setools-4.6.0" ) \
  >>"$LOG" 2>&1 || die "setools failed"

for t in secilc chkcon sepol_check_access sepol_compute_create; do
  [ -x "$P/bin/$t" ] || die "$P/bin/$t was not built"
  ! ldd "$P/bin/$t" 2>/dev/null | grep -q 'not found' || die "$P/bin/$t cannot find its libraries: $(ldd "$P/bin/$t" | grep 'not found')"
done
"$CACHE/setools-venv/bin/seinfo" --version >>"$LOG" 2>&1 || die "seinfo does not run"
log "done: $P/bin ($(ls "$P/bin" | tr '\n' ' '))"
