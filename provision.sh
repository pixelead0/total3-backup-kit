#!/usr/bin/env bash
# provision.sh: the flasher. Builds our AOSP 15 image for ONE unit from that unit's own stock backup and
# the official GSI, flashes it over BROM, verifies it; restores stock from the backup.
#   ./provision.sh deps                                   host checks (udev, ModemManager, tools, cache)
#   ./provision.sh build  --unit k1352-… --profile lab --carrier ~/clip_units/k1352-…/carrier.json [--logo PNG --logo-bg '#000000']
#   ./provision.sh flash  --unit k1352-… --profile lab --slot a [--dry-run]
#   ./provision.sh verify --unit k1352-…
#   ./provision.sh restore --unit k1352-…
# Run ./kit setup first (it installs and fetches everything). Guide: docs/EVERY_UNIT.md, parts C-E.
# Code: provision/ (flash/ = runner + stages, factory/ = the image factory).
set -euo pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck disable=SC1091
. "$HERE/setup/env.sh"
export MTKP=${MTKP:-$HERE/bin/mtkp}
export MTK_PKG_ROOT=${MTK_PKG_ROOT:-$HERE/build/mtkclient-kit}
export KIT_PYTHON=${KIT_PYTHON:-$HERE/.venv/bin/python3}
# Each unit's own preloader (dumped by 'kit identify') is used; a reference file is optional.
export CLIP_PRELOADER=${CLIP_PRELOADER:-$TOTAL3_CACHE/reference-preloader.bin}
[ -x "$KIT_PYTHON" ] || { echo "provision: run ./kit setup first (no $KIT_PYTHON)" >&2; exit 2; }
if [ ! -f "$TOTAL3_GSI_IMG" ] || [ ! -d "$TOTAL3_BUILD_TOOLS" ]; then
  echo "provision: note: the flasher's downloads are not in $TOTAL3_CACHE yet; 'build' needs them." >&2
  echo "provision:       run ./kit setup (without --backup-only), then ./provision.sh deps" >&2
fi
exec "$HERE/provision/provision.sh" "$@"
