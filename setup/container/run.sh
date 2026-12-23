#!/usr/bin/env bash
# run.sh: run a command of this repo inside the flasher container (setup/container/Containerfile).
#   setup/container/run.sh ./kit setup
#   setup/container/run.sh ./provision.sh build --unit k1352-… --profile lab --slot a --carrier ~/clip_units/k1352-…/carrier.json
# For the steps that need no device: setup, 'provision.sh deps|build', the tests. USB is not passed in.
# The container runs as you; the repo, ~/clip_units, the cache, the app key and the adb key are mounted
# from the host, so nothing per-unit and nothing downloaded lives in the image.
#   TOTAL3_ENGINE     docker (default) or podman
#   TOTAL3_IMAGE      image name (default total3-flasher:arch; built here if missing)
#   TOTAL3_HOST_HOME  host directory used as the home (default $HOME)
#   TOTAL3_IN_HOME    where it appears inside (default: the same path). Set it to the home path of the
#                     machine the unit folder came from when the files record absolute paths.
#   TOTAL3_REPO       host path of the repo (default: this checkout); inside it appears at the same path,
#                     with the TOTAL3_HOST_HOME prefix replaced by TOTAL3_IN_HOME.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ENGINE=${TOTAL3_ENGINE:-docker}
IMAGE=${TOTAL3_IMAGE:-total3-flasher:arch}
HOST_HOME=${TOTAL3_HOST_HOME:-$HOME}
IN_HOME=${TOTAL3_IN_HOME:-$HOST_HOME}
REPO=${TOTAL3_REPO:-$(cd "$HERE/../.." && pwd)}
command -v "$ENGINE" >/dev/null 2>&1 || { echo "run.sh: $ENGINE not found (set TOTAL3_ENGINE=docker|podman)" >&2; exit 2; }
[ $# -gt 0 ] || { sed -n '2,15p' "$0"; exit 2; }
case "$REPO" in
  "$HOST_HOME"/*) IN_REPO="$IN_HOME${REPO#"$HOST_HOME"}";;
  *) IN_REPO=$REPO;;
esac
if ! "$ENGINE" image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "run.sh: building $IMAGE (once)" >&2
  "$ENGINE" build --platform linux/amd64 -t "$IMAGE" -f "$HERE/Containerfile" "$HERE"
fi
# The image has no account or group for your ids; some tools (and 'kit doctor') ask for their names.
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
"$ENGINE" run --rm --platform linux/amd64 "$IMAGE" cat /etc/passwd >"$TMP/passwd"
"$ENGINE" run --rm --platform linux/amd64 "$IMAGE" cat /etc/group >"$TMP/group"
printf 'total3:x:%s:%s:total3:%s:/bin/bash\n' "$(id -u)" "$(id -g)" "$IN_HOME" >>"$TMP/passwd"
grep -q "^[^:]*:[^:]*:$(id -g):" "$TMP/group" || printf 'total3:x:%s:\n' "$(id -g)" >>"$TMP/group"
chmod 755 "$TMP"; chmod 644 "$TMP/passwd" "$TMP/group"
MOUNTS=(-v "$REPO:$IN_REPO")
for d in clip_units .cache/total3 .config/total3 .android; do
  mkdir -p "$HOST_HOME/$d"; MOUNTS+=(-v "$HOST_HOME/$d:$IN_HOME/$d")
done
TTY=(); [ -t 0 ] && [ -t 1 ] && TTY=(-it)
# Rootless podman maps your uid to root inside by default, so the mounted files would look owned by root
# and not be writable by --user: keep-id makes the uid inside the same as outside.
USERNS=(); case "$(basename "$ENGINE")" in podman*) USERNS=(--userns=keep-id);; esac
"$ENGINE" run --rm --platform linux/amd64 ${TTY[@]+"${TTY[@]}"} ${USERNS[@]+"${USERNS[@]}"} --user "$(id -u):$(id -g)" \
  -e HOME="$IN_HOME" -e USER=total3 -v "$TMP/passwd:/etc/passwd:ro" -v "$TMP/group:/etc/group:ro" "${MOUNTS[@]}" -w "$IN_REPO" "$IMAGE" "$@"
