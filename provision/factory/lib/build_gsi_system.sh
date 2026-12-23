#!/usr/bin/env bash
# build_gsi_system.sh - offline, reproducible build of a modified AOSP 15 GSI system.img
# for the Clip Total 3 (Kozen K1352 / MT6768). Build only: never touches a device and
# never modifies the source image (all work happens on a copy).
#
# provision/factory copy (2026-12-18), extended from diag_20261217/gsibuild/build_gsi_system.sh
# (original sha256 recorded in the factory manifest). Additions, all backwards compatible:
#   --mkdir SPEC            SPEC = dest:mode:uid:gid:label; create (or re-own) a directory
#   --set-prop SPEC         SPEC = /path/in/image/build.prop:key=value; replace the key's line
#                           (or append it), keeping the file's mode/owner/xattrs; a marker
#                           comment names the change
#   --apn-drop-carrier-id N drop every <apn> whose carrier_id == N (repeatable)
#   --apn-drop-numeric MCCMNC  drop every <apn> with mcc+mnc == MCCMNC, e.g. 334050 (repeatable)
#                           Dropped entries are replaced by an XML comment that records them;
#                           entries added with --apn are never dropped. Report: NAME.apn_changes.txt
#   --replace-file SRC:DEST replace existing image file DEST with SRC, keeping DEST's mode/owner/xattrs
#                           (repeatable), e.g. a patched plat_mac_permissions.xml
#   --remove-file PATH      delete an existing regular file from the image (repeatable), e.g. a stale odex
#   --no-default            never fall back to the built-in default target
#
# Usage:
#   build_gsi_system.sh [--pos-floor]          default target (see below)
#   build_gsi_system.sh [options]              custom target
#
# Default target (used when none of --compat-cil/--cil/--append-file/--extra-file/--apn is given):
#   --compat-cil ../sepol/mtk_gsi_compat.cil
#   --append-file ../sepol/compat_file_contexts:/system/etc/selinux/plat_file_contexts
#   --append-file ../sepol/compat_service_contexts:/system/etc/selinux/plat_service_contexts
#   --apn <AT&T IoT, carrier_id 1915, mcc 334, mnc 070, ott.iot.attmex.mx>
#   name system_gsi_clip (system_gsi_clip_posfloor with --pos-floor)
#
# Options:
#   --compat-cil FILE     install FILE as the NEW /system/etc/selinux/mapping/202404.compat.cil
#                         (init adds it to the secilc command line when present); owner, mode
#                         and xattrs are copied from its sibling mapping/202404.cil, which is
#                         left untouched
#   --cil FILE            (legacy) append FILE to /system/etc/selinux/mapping/202404.cil
#   --pos-floor           add xc-posild (+ its 32-bit lib and init rc) from aosp_port/,
#                         with the OEM's own mode/owner/SELinux labels
#   --append-file SRC:DEST  append text file SRC to existing image file DEST between marker
#                         comments, keeping DEST's mode/owner/xattrs (repeatable), e.g.
#                         ../sepol/compat_file_contexts:/system/etc/selinux/plat_file_contexts
#   --extra-file SPEC     SPEC = src:dest:mode:uid:gid:label (repeatable). label is
#                         everything after the 5th colon, e.g.
#                         /tmp/a.xml:/system/etc/permissions/a.xml:0644:0:0:u:object_r:system_file:s0
#                         Missing parent dirs are created 0755 root:root system_file.
#   --apn 'ATTRS'         add one <apn .../> to the image's apns-conf.xml (repeatable).
#                         ATTRS uses XML attribute syntax: carrier_id="1915" carrier="AT&T IoT" ...
#                         (& < > " are escaped for you). Patched: /system/product/etc/apns-conf.xml
#                         (the GSI's real file; /product -> /system/product) and
#                         /system/etc/apns-conf.xml (created from the patched copy if absent).
#   --src IMG             source GSI image (default $TOTAL3_CACHE/gsi/system.img)
#   --out DIR             output directory (default <script dir>/out)
#   --name NAME           output base name (default system_gsi_mod)
#   --grow-mb N           temporary growth before unsharing blocks (default 256)
#   --no-shrink           keep the grown size instead of resize2fs -M + margin
#   --margin-mb N         free space left after shrinking (default 32)
#   --keep-work           keep the work directory
#
# Outputs (in --out): NAME.img (raw ext4), NAME.sparse.img (img2simg), NAME.SHA256SUMS,
#   NAME.manifest.txt, NAME.tune2fs.before.txt, NAME.tune2fs.after.txt
#
# The source's AVB footer (hashtree/FEC/vbmeta) is dropped: it no longer matches the
# modified filesystem. The device's vbmeta must keep verification disabled (flags=3,
# as it is now) or dm-verity setup for system will fail.
set -euo pipefail
umask 022
export LC_ALL=C TZ=UTC

SELF_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd "$SELF_DIR/../../.." && pwd)
PORT=${TOTAL3_POS_FLOOR_DIR:-}   # legacy --pos-floor only: a dir with prebuilt/{bin,lib} + init/xc-posild.rc (not in the repo)
SRC=${TOTAL3_GSI_IMG:-${TOTAL3_CACHE:-$HOME/.cache/total3}/gsi/system.img}
SRC_KNOWN_SHA256=27321f9655530f014c884a690f49a53e6f3beeda71f4f27cbc141b17a8e86954
OUT_DIR=$SELF_DIR/out
NAME=system_gsi_mod
CIL=""
COMPAT_CIL=""
NAME_SET=0
POS_FLOOR=0
EXTRA=()
APPENDS=()
APNS=()
MKDIRS=()
SETPROPS=()
REPLACES=()
REMOVES=()
APN_DROP_CID=()
APN_DROP_NUM=()
NO_DEFAULT=0
GROW_MB=256
SHRINK=1
MARGIN_MB=32
KEEP_WORK=0
FIXED_TIME=1230768000   # 2009-01-01T00:00:00Z, the AOSP build timestamp convention
MAPPING_PATH=/system/etc/selinux/mapping/202404.cil
COMPAT_PATH=/system/etc/selinux/mapping/202404.compat.cil
SEPOL_DIR=$REPO_ROOT/sources/sepol
DEFAULT_APN='carrier_id="1915" carrier="AT&T IoT" mcc="334" mnc="070" apn="ott.iot.attmex.mx" type="default,supl,hipri,dun,ia" protocol="IPV4V6" roaming_protocol="IPV4V6"'
APN_PRODUCT=/system/product/etc/apns-conf.xml
APN_SYSTEM=/system/etc/apns-conf.xml
LABEL_RE='^u:object_r:[A-Za-z0-9_.-]+:s0(:c[0-9]+(,c[0-9]+)*)?$'

die() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "[build] $*"; }
usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --cil) CIL=${2:?}; shift 2 ;;
    --compat-cil) COMPAT_CIL=${2:?}; shift 2 ;;
    --pos-floor) POS_FLOOR=1; shift ;;
    --extra-file) EXTRA+=("${2:?}"); shift 2 ;;
    --append-file) APPENDS+=("${2:?}"); shift 2 ;;
    --apn) APNS+=("${2:?}"); shift 2 ;;
    --mkdir) MKDIRS+=("${2:?}"); shift 2 ;;
    --set-prop) SETPROPS+=("${2:?}"); shift 2 ;;
    --replace-file) REPLACES+=("${2:?}"); shift 2 ;;
    --remove-file) REMOVES+=("${2:?}"); shift 2 ;;
    --apn-drop-carrier-id) APN_DROP_CID+=("${2:?}"); shift 2 ;;
    --apn-drop-numeric) APN_DROP_NUM+=("${2:?}"); shift 2 ;;
    --no-default) NO_DEFAULT=1; shift ;;
    --src) SRC=${2:?}; shift 2 ;;
    --out) OUT_DIR=${2:?}; shift 2 ;;
    --name) NAME=${2:?}; NAME_SET=1; shift 2 ;;
    --grow-mb) GROW_MB=${2:?}; shift 2 ;;
    --no-shrink) SHRINK=0; shift ;;
    --margin-mb) MARGIN_MB=${2:?}; shift 2 ;;
    --keep-work) KEEP_WORK=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "unknown argument: $1" >&2; usage 2 ;;
  esac
done

if [ "$NO_DEFAULT" = 0 ] && [ -z "$CIL$COMPAT_CIL" ] && [ ${#APPENDS[@]} -eq 0 ] && [ ${#EXTRA[@]} -eq 0 ] && [ ${#APNS[@]} -eq 0 ]; then
  echo "[build] no content options given: using the default target"
  COMPAT_CIL=$SEPOL_DIR/mtk_gsi_compat.cil
  APPENDS=("$SEPOL_DIR/compat_file_contexts:/system/etc/selinux/plat_file_contexts"
           "$SEPOL_DIR/compat_service_contexts:/system/etc/selinux/plat_service_contexts")
  APNS=("$DEFAULT_APN")
  if [ "$NAME_SET" = 0 ]; then
    NAME=system_gsi_clip; [ "$POS_FLOOR" = 0 ] || NAME=system_gsi_clip_posfloor
  fi
fi
for f in $CIL $COMPAT_CIL; do [ -f "$f" ] && [ -s "$f" ] || die "CIL file missing or empty: $f"; done
[ -f "$SRC" ] || die "source image not found: $SRC"
[[ "$NAME" =~ ^[A-Za-z0-9._-]+$ ]] || die "bad --name"
[[ "$GROW_MB" =~ ^[0-9]+$ && "$MARGIN_MB" =~ ^[0-9]+$ ]] || die "bad --grow-mb/--margin-mb"
for t in e2fsck resize2fs tune2fs dumpe2fs debugfs img2simg simg2img python3 sha256sum flock truncate; do
  command -v "$t" >/dev/null || die "missing tool: $t"
done
[ ${#APNS[@]} -eq 0 ] || command -v xmllint >/dev/null || die "xmllint required for --apn"

mkdir -p "$OUT_DIR"
OUT_DIR=$(cd "$OUT_DIR" && pwd)
SRC=$(readlink -f "$SRC")
case "$OUT_DIR/" in "$(dirname "$SRC")/"*) [ "$OUT_DIR" != "$(dirname "$SRC")" ] || die "--out must not be the source image directory" ;; esac

exec 9>"$OUT_DIR/.$NAME.lock"
flock -n 9 || die "another build of $NAME is running"

WORK=$OUT_DIR/.work-$NAME
rm -rf "$WORK"; mkdir -p "$WORK/files" "$WORK/xattr"
IMG=$WORK/$NAME.img
DBG_LOG=$WORK/debugfs.log
CHANGES=$WORK/changes.tsv     # dest  mode  uid  gid  label  local_content_file
: > "$DBG_LOG"; : > "$CHANGES"
SNAP_N=0
snapshot() {   # snapshot FILE -> sets SNAP to a private copy (same basename)
  SNAP_N=$((SNAP_N + 1)); mkdir -p "$WORK/inputs/$SNAP_N"
  cp "$1" "$WORK/inputs/$SNAP_N/" || die "cannot read $1"
  SNAP=$WORK/inputs/$SNAP_N/$(basename "$1")
}
cleanup() { [ "$KEEP_WORK" = 1 ] || rm -rf "$WORK"; }
trap cleanup EXIT

# ---------------------------------------------------------------- debugfs helpers
dbg_r() { debugfs -R "$1" "$IMG" 2>/dev/null; }

# Run a debugfs command file read-write. debugfs exits 0 even when a command fails, so
# any output line other than the banner, command echoes, blank lines and "Allocated inode" is fatal.
dbg_w() {
  local cmdf=$1 outf=$WORK/dbg.out
  debugfs -w -f "$cmdf" "$IMG" >"$outf" 2>&1 || { cat "$outf" >&2; die "debugfs failed"; }
  { echo "### $(basename "$cmdf")"; cat "$outf"; } >>"$DBG_LOG"
  if grep -vE '^(debugfs [0-9.]+ \(.*\)|debugfs: .*|Allocated inode: [0-9]+|)$' "$outf" | grep -q .; then
    cat "$outf" >&2; die "debugfs reported an error (cmds: $cmdf)"
  fi
}

check_path() {   # image path sanity: absolute, no whitespace/quotes, no .. components
  [[ "$1" =~ ^/[A-Za-z0-9._@+/-]+$ ]] || die "unsupported image path: '$1'"
  [[ "$1" != */../* && "$1" != */.. && "$1" != */./* ]] || die "path must be normalized: $1"
}
img_type() { dbg_r "stat $1" | sed -n 's/^Inode: [0-9]*  *Type: \([a-z]*\).*/\1/p'; }
img_mode() { dbg_r "stat $1" | sed -n 's/.*Mode:  *\([0-7]*\).*/\1/p' | head -1; }
img_uid()  { dbg_r "stat $1" | sed -n 's/^User: *\([0-9]*\) .*/\1/p'; }
img_gid()  { dbg_r "stat $1" | sed -n 's/.*Group: *\([0-9]*\) .*/\1/p'; }
img_xattr_names() { dbg_r "ea_list $1" | sed -n 's/^  \([^ ]*\) ([0-9]*) = .*/\1/p'; }
img_label() {    # security.selinux without the trailing NUL
  local f=$WORK/lbl.$$
  debugfs -R "ea_get -f $f $1 security.selinux" "$IMG" >/dev/null 2>&1 || true
  [ -f "$f" ] && tr -d '\0' <"$f"; rm -f "$f"
}
img_dump() {
  rm -f "$2"; dbg_r "dump -p $1 $2" >/dev/null
  [ -f "$2" ] || die "could not extract $1 from image"
}

# set mode/owner/times (+ xattrs) on an existing inode; $6 = dir of extra xattr value files
set_meta_cmds() {
  local dest=$1 fmode=$2 uid=$3 gid=$4 label=$5 xdir=${6:-}
  printf 'sif %s mode 0%o\n' "$dest" "$fmode"
  printf 'sif %s uid %s\nsif %s gid %s\n' "$dest" "$uid" "$dest" "$gid"   # uid/gid include the _high halves
  for t in atime mtime ctime crtime; do printf 'sif %s %s @%s\n' "$dest" "$t" "$FIXED_TIME"; done
  local lf=$WORK/xattr/label.$RANDOM$RANDOM
  printf '%s\0' "$label" >"$lf"
  printf 'ea_set -f %s %s security.selinux\n' "$lf" "$dest"
  if [ -n "$xdir" ]; then
    local x
    for x in "$xdir"/*; do
      [ -e "$x" ] || continue
      [ "$(basename "$x")" = security.selinux ] && continue
      printf 'ea_set -f %s %s %s\n' "$x" "$dest" "$(basename "$x")"
    done
  fi
}

img_mkdir_p() {  # create missing parents 0755 root:root system_file
  local d=$1 cur="" part
  IFS=/ read -r -a parts <<<"${d#/}"
  for part in "${parts[@]}"; do
    cur="$cur/$part"
    case "$(img_type "$cur")" in
      directory) continue ;;
      "") log "WARNING: creating missing directory $cur (0755 0:0 system_file)"
          local c=$WORK/cmd.mkdir.$RANDOM
          { echo "mkdir $cur"; set_meta_cmds "$cur" $((0040755)) 0 0 u:object_r:system_file:s0; } >"$c"
          dbg_w "$c" ;;
      *) die "$cur exists and is not a directory" ;;
    esac
  done
}

# img_put LOCAL DEST MODE(octal perms) UID GID LABEL [XATTR_DIR]
img_put() {
  local src=$1 dest=$2 mode=$3 uid=$4 gid=$5 label=$6 xdir=${7:-}
  check_path "$dest"
  [ -f "$src" ] || die "not a regular file: $src"
  [[ "$mode" =~ ^0?[0-7]{3,4}$ ]] || die "bad mode '$mode' for $dest"
  [[ "$uid" =~ ^[0-9]+$ && "$gid" =~ ^[0-9]+$ ]] || die "uid/gid must be numeric for $dest"
  [[ "$label" =~ $LABEL_RE ]] || die "bad SELinux label '$label' for $dest"
  local parent=${dest%/*} base=${dest##*/}
  [ -n "$parent" ] || parent=/
  img_mkdir_p "$parent"
  local c=$WORK/cmd.put.$RANDOM$RANDOM
  {
    case "$(img_type "$dest")" in
      "") ;;
      regular) echo "rm $dest" ;;
      *) die "$dest exists and is not a regular file" ;;
    esac
    echo "cd $parent"
    echo "write $src $base"
    set_meta_cmds "$dest" $(( 0100000 | 8#$mode )) "$uid" "$gid" "$label" "$xdir"
  } >"$c"
  dbg_w "$c"
  printf '%s\t%04o\t%s\t%s\t%s\t%s\n' "$dest" $((8#$mode)) "$uid" "$gid" "$label" "$src" >>"$CHANGES"
}

# img_put_like REF NEWSRC DEST: write NEWSRC to DEST with REF's mode, uid, gid and every xattr.
img_put_like() {
  local ref=$1 newsrc=$2 dest=$3
  [ "$(img_type "$ref")" = regular ] || die "$ref is not an existing regular file"
  local mode uid gid label xdir n
  mode=$(img_mode "$ref"); uid=$(img_uid "$ref"); gid=$(img_gid "$ref"); label=$(img_label "$ref")
  [ -n "$label" ] || die "$ref has no security.selinux xattr"
  xdir=$WORK/xattr/keep.$RANDOM$RANDOM; mkdir -p "$xdir"
  for n in $(img_xattr_names "$ref"); do
    debugfs -R "ea_get -f $xdir/$n $ref $n" "$IMG" >/dev/null 2>&1
    [ -f "$xdir/$n" ] || die "could not read xattr $n of $ref"
  done
  img_put "$newsrc" "$dest" "$mode" "$uid" "$gid" "$label" "$xdir"
}
# Replace an existing file's content, keeping mode, uid, gid and every xattr.
img_replace_preserving() { img_put_like "$1" "$2" "$1"; }

fs_blocks() { dumpe2fs -h "$1" 2>/dev/null | sed -n 's/^Block count: *//p'; }
fs_bsize()  { dumpe2fs -h "$1" 2>/dev/null | sed -n 's/^Block size: *//p'; }
e2fsck_fix() {  # 0 = clean, 1 = errors corrected: both fine; anything else fatal
  local rc=0; e2fsck "$@" "$IMG" >"$WORK/e2fsck.out" 2>&1 || rc=$?
  cat "$WORK/e2fsck.out" >>"$DBG_LOG"
  [ $rc -le 1 ] || { tail -20 "$WORK/e2fsck.out" >&2; die "e2fsck $* failed (rc=$rc)"; }
}

# ---------------------------------------------------------------- 1. copy source
log "source: $SRC"
SRC_SHA=$(sha256sum "$SRC" | cut -d' ' -f1)
[ "$SRC_SHA" = "$SRC_KNOWN_SHA256" ] || log "NOTE: source sha256 $SRC_SHA differs from the known GSI image"
tune2fs -l "$SRC" >"$WORK/tune2fs.before.txt" 2>&1
BS=$(fs_bsize "$SRC"); SRC_BLOCKS=$(fs_blocks "$SRC")
[ "$BS" = 4096 ] || die "unexpected block size $BS"
SRC_BYTES=$(stat -c %s "$SRC")
cp --sparse=always "$SRC" "$IMG"
chmod 0644 "$IMG"
if [ "$SRC_BYTES" -gt $((SRC_BLOCKS * BS)) ]; then
  log "dropping $((SRC_BYTES - SRC_BLOCKS * BS)) trailing bytes after the ext4 fs (AVB hashtree/FEC/footer)"
fi
truncate -s $((SRC_BLOCKS * BS)) "$IMG"

# ---------------------------------------------------------------- 2. grow + unshare
GROW_BLOCKS=$((SRC_BLOCKS + GROW_MB * 256))
log "growing fs $SRC_BLOCKS -> $GROW_BLOCKS blocks before unsharing"
resize2fs -f "$IMG" "$GROW_BLOCKS" >>"$DBG_LOG" 2>&1 || die "resize2fs grow failed"
log "e2fsck -fy -E unshare_blocks"
e2fsck_fix -fy -E unshare_blocks
if tune2fs -l "$IMG" | grep -q '^Filesystem features:.*shared_blocks'; then
  die "shared_blocks still set after unshare (not enough space? raise --grow-mb)"
fi

# ---------------------------------------------------------------- 3a. appends (--cil, --append-file)
check_cil() {
  python3 -I - "$1" <<'PY' || die "CIL sanity check failed: $1"
import sys
text = open(sys.argv[1], 'rb').read().decode('utf-8')
depth = 0; i = 0; n = len(text)
while i < n:
    c = text[i]
    if c == ';':
        j = text.find('\n', i); i = n if j < 0 else j
    elif c == '"':
        j = text.find('"', i + 1)
        if j < 0: sys.exit("unterminated string in CIL")
        i = j
    elif c == '(':
        depth += 1
    elif c == ')':
        depth -= 1
        if depth < 0: sys.exit("unbalanced ')' in CIL")
    i += 1
if depth != 0: sys.exit("unbalanced parentheses in CIL (depth %d)" % depth)
PY
}
check_contexts() {  # check_contexts FILE FIELD(last|2)
  python3 -I - "$1" "$2" "$LABEL_RE" <<'PY' || die "contexts sanity check failed: $1"
import re, sys
path, field, rx = sys.argv[1], sys.argv[2], re.compile(sys.argv[3])
for n, line in enumerate(open(path, encoding='utf-8'), 1):
    s = line.strip()
    if not s or s.startswith('#'): continue
    f = s.split()
    if len(f) < 2: sys.exit('%s:%d: expected "<key> ... <label>"' % (path, n))
    lab = f[-1] if field == 'last' else f[1]
    if lab != '<<none>>' and not rx.match(lab): sys.exit('%s:%d: bad label %r' % (path, n, lab))
PY
}
# img_append SRC DEST: append SRC to existing image file DEST between marker comments,
# keeping DEST's mode, owner and xattrs.
img_append() {
  local src=$1 dest=$2 c tag orig new sha
  check_path "$dest"
  [ -f "$src" ] && [ -s "$src" ] || die "append source missing or empty: $src"
  [ "$(tr -d '\000' <"$src" | wc -c)" = "$(wc -c <"$src")" ] || die "$src contains NUL bytes"
  case "$dest" in
    *.cil) c=';;'; check_cil "$src" ;;
    *file_contexts) c='#'; check_contexts "$src" last ;;
    *property_contexts|*service_contexts) c='#'; check_contexts "$src" 2 ;;
    *) c='#' ;;
  esac
  tag=$(echo "$dest" | tr / _); orig=$WORK/files/orig$tag; new=$WORK/files/new$tag
  img_dump "$dest" "$orig"
  sha=$(sha256sum "$src" | cut -d' ' -f1)
  if grep -q "^$c ---- BEGIN appended by build_gsi_system.sh" "$orig"; then
    log "NOTE: $dest already contains an appended block; appending another"
  fi
  {
    cat "$orig"
    [ -z "$(tail -c1 "$orig")" ] || echo
    echo "$c ---- BEGIN appended by build_gsi_system.sh: $(basename "$src") sha256=$sha ----"
    cat "$src"
    [ -z "$(tail -c1 "$src")" ] || echo
    echo "$c ---- END appended by build_gsi_system.sh ----"
  } >"$new.tmp"
  mv -f "$new.tmp" "$new"
  img_replace_preserving "$dest" "$new"
}

if [ -n "$COMPAT_CIL" ]; then
  snapshot "$COMPAT_CIL"; COMPAT_SNAP=$SNAP
  COMPAT_SHA=$(sha256sum "$COMPAT_SNAP" | cut -d' ' -f1)
  [ "$(tr -d '\000' <"$COMPAT_SNAP" | wc -c)" = "$(wc -c <"$COMPAT_SNAP")" ] || die "$COMPAT_CIL contains NUL bytes"
  check_cil "$COMPAT_SNAP"
  [ -z "$(img_type "$COMPAT_PATH")" ] || die "$COMPAT_PATH already exists in the source image"
  log "installing $COMPAT_CIL as new $COMPAT_PATH (metadata copied from $MAPPING_PATH)"
  img_put_like "$MAPPING_PATH" "$COMPAT_SNAP" "$COMPAT_PATH"
fi
if [ -n "$CIL" ]; then
  log "appending $CIL to $MAPPING_PATH (legacy --cil)"
  snapshot "$CIL"; CIL_SNAP=$SNAP; CIL_SHA=$(sha256sum "$CIL_SNAP" | cut -d' ' -f1)
  img_append "$CIL_SNAP" "$MAPPING_PATH"
fi
APPEND_LOG=()
for spec in "${APPENDS[@]+"${APPENDS[@]}"}"; do
  a_src=${spec%%:*}; a_dest=${spec#*:}
  [ -n "$a_src" ] && [ "$a_dest" != "$spec" ] || die "--append-file needs SRC:DEST ($spec)"
  log "appending $a_src to $a_dest"
  snapshot "$a_src"; a_snap=$SNAP
  APPEND_LOG+=("$a_src -> $a_dest sha256=$(sha256sum "$a_snap" | cut -d' ' -f1)")
  img_append "$a_snap" "$a_dest"
done

# ---------------------------------------------------------------- 3b. POS daemon floor
if [ "$POS_FLOOR" = 1 ]; then
  [ -n "$PORT" ] || die "--pos-floor needs TOTAL3_POS_FLOOR_DIR (legacy mode; the factory passes the OEM files with --extra-file)"
  log "adding POS daemon floor from $PORT"
  # Labels/modes/owners copied from the OEM system_a erofs image (security.selinux xattrs).
  img_put "$PORT/prebuilt/bin/xc-posild"          /system/bin/xc-posild          0755 0 2000 u:object_r:xc-posild_exec:s0
  img_put "$PORT/prebuilt/lib/lib-xc-libposil.so" /system/lib/lib-xc-libposil.so 0644 0 0    u:object_r:system_lib_file:s0
  img_put "$PORT/init/xc-posild.rc"               /system/etc/init/xc-posild.rc  0644 0 0    u:object_r:system_file:s0
fi

# ---------------------------------------------------------------- 3b'. directories (--mkdir)
MKDIR_LOG=()
for spec in "${MKDIRS[@]+"${MKDIRS[@]}"}"; do
  IFS=: read -r m_dest m_mode m_uid m_gid m_label <<<"$spec"
  [ -n "${m_label:-}" ] || die "--mkdir needs dest:mode:uid:gid:label ($spec)"
  check_path "$m_dest"
  [[ "$m_mode" =~ ^0?[0-7]{3,4}$ && "$m_uid" =~ ^[0-9]+$ && "$m_gid" =~ ^[0-9]+$ ]] || die "bad --mkdir $spec"
  [[ "$m_label" =~ $LABEL_RE ]] || die "bad SELinux label in --mkdir $spec"
  img_mkdir_p "${m_dest%/*}"
  c=$WORK/cmd.mkdir2.$RANDOM$RANDOM
  {
    case "$(img_type "$m_dest")" in
      "") echo "mkdir $m_dest" ;;
      directory) ;;
      *) die "$m_dest exists and is not a directory" ;;
    esac
    set_meta_cmds "$m_dest" $(( 0040000 | 8#$m_mode )) "$m_uid" "$m_gid" "$m_label"
  } >"$c"
  log "directory $m_dest $m_mode $m_uid:$m_gid $m_label"
  dbg_w "$c"
  MKDIR_LOG+=("$m_dest $m_mode $m_uid:$m_gid $m_label")
  printf '%s\t%04o\t%s\t%s\t%s\t%s\n' "$m_dest" $((8#$m_mode)) "$m_uid" "$m_gid" "$m_label" "-" >>"$WORK/dirs.tsv"
done

# ---------------------------------------------------------------- 3b''. build.prop edits (--set-prop)
SETPROP_LOG=()
for spec in "${SETPROPS[@]+"${SETPROPS[@]}"}"; do
  sp_file=${spec%%:*}; sp_kv=${spec#*:}; sp_key=${sp_kv%%=*}; sp_val=${sp_kv#*=}
  [ "$sp_file" != "$spec" ] && [ "$sp_key" != "$sp_kv" ] || die "--set-prop needs /path:key=value ($spec)"
  check_path "$sp_file"
  [[ "$sp_key" =~ ^[A-Za-z0-9._-]+$ ]] || die "bad property name '$sp_key'"
  [[ "$sp_val" =~ ^[A-Za-z0-9._,:/@+-]*$ ]] || die "unsupported property value '$sp_val'"
  tag=$(echo "$sp_file" | tr / _); sp_orig=$WORK/files/prop.orig$tag.$RANDOM; sp_new=$WORK/files/prop.new$tag.$RANDOM
  # chain edits of the same file: start from the latest version in the image
  img_dump "$sp_file" "$sp_orig"
  python3 -I - "$sp_orig" "$sp_new" "$sp_key" "$sp_val" <<'PY' || die "--set-prop failed for $spec"
import sys
src, dst, key, val = sys.argv[1:5]
lines = open(src, encoding='utf-8').read().split('\n')
hits = [i for i, l in enumerate(lines) if l.split('=', 1)[0].strip() == key and not l.lstrip().startswith('#')]
note = '# build_gsi_system.sh --set-prop: %s=%s' % (key, val)
if hits:
    old = lines[hits[-1]]
    for i in hits[:-1]:
        lines[i] = '# (superseded) ' + lines[i]
    lines[hits[-1]] = '%s=%s' % (key, val)
    lines.insert(hits[-1], note + ' (was: %s)' % old.split('=', 1)[1])
    print('set-prop %s: %r -> %r' % (key, old, '%s=%s' % (key, val)))
else:
    if lines and lines[-1] == '':
        lines.pop()
    lines += [note + ' (new)', '%s=%s' % (key, val), '']
    print('set-prop %s: appended %s=%s' % (key, key, val))
open(dst, 'w', encoding='utf-8').write('\n'.join(lines))
PY
  img_replace_preserving "$sp_file" "$sp_new"
  SETPROP_LOG+=("$sp_file $sp_key=$sp_val")
  printf '%s\t%s\t%s\n' "$sp_file" "$sp_key" "$sp_val" >>"$WORK/setprops.tsv"
done

# ---------------------------------------------------------------- 3b'''. whole-file replacements (--replace-file)
REPLACE_LOG=()
for spec in "${REPLACES[@]+"${REPLACES[@]}"}"; do
  r_src=${spec%%:*}; r_dest=${spec#*:}
  [ -n "$r_src" ] && [ "$r_dest" != "$spec" ] || die "--replace-file needs SRC:DEST ($spec)"
  check_path "$r_dest"
  [ "$(img_type "$r_dest")" = regular ] || die "--replace-file: $r_dest is not an existing regular file"
  snapshot "$r_src"; r_snap=$SNAP
  log "replacing $r_dest with $r_src (metadata kept)"
  img_replace_preserving "$r_dest" "$r_snap"
  REPLACE_LOG+=("$r_src -> $r_dest sha256=$(sha256sum "$r_snap" | cut -d' ' -f1)")
done

# ---------------------------------------------------------------- 3b''''. removals (--remove-file)
for r_path in "${REMOVES[@]+"${REMOVES[@]}"}"; do
  check_path "$r_path"
  [ "$(img_type "$r_path")" = regular ] || die "--remove-file: $r_path is not an existing regular file"
  log "removing $r_path"
  c=$WORK/cmd.rm.$RANDOM$RANDOM; echo "rm $r_path" >"$c"; dbg_w "$c"
done

# ---------------------------------------------------------------- 3c. extra files
for spec in "${EXTRA[@]+"${EXTRA[@]}"}"; do
  IFS=: read -r e_src e_dest e_mode e_uid e_gid e_label <<<"$spec"
  [ -n "${e_label:-}" ] || die "--extra-file needs src:dest:mode:uid:gid:label ($spec)"
  log "extra file $e_src -> $e_dest"
  img_put "$e_src" "$e_dest" "$e_mode" "$e_uid" "$e_gid" "$e_label"
done

# ---------------------------------------------------------------- 3d. APNs
if [ ${#APNS[@]} -gt 0 ]; then
  log "adding ${#APNS[@]} APN(s)"
  patch_apns() {   # patch_apns IN OUT
    APN_DROP_CID_S=$(IFS=,; echo "${APN_DROP_CID[*]+"${APN_DROP_CID[*]}"}") \
    APN_DROP_NUM_S=$(IFS=,; echo "${APN_DROP_NUM[*]+"${APN_DROP_NUM[*]}"}") \
    APN_REPORT=$3 \
    python3 -I - "$1" "$2" "${APNS[@]}" <<'PY' || die "APN patch failed"
import re, sys
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, unescape
src, dst, specs = sys.argv[1], sys.argv[2], sys.argv[3:]
text = open(src, 'rb').read().decode('utf-8')
pair = re.compile(r'\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"([^"<]*)"')
lines, wanted = [], []
for spec in specs:
    pos, attrs = 0, []
    while pos < len(spec):
        m = pair.match(spec, pos)
        if not m:
            if spec[pos:].strip(): sys.exit('cannot parse APN attributes near: %r' % spec[pos:pos+40])
            break
        attrs.append((m.group(1), unescape(m.group(2)))); pos = m.end()
    keys = [k for k, _ in attrs]
    if len(set(keys)) != len(keys): sys.exit('duplicate attribute in APN: %r' % spec)
    for req in ('mcc', 'mnc', 'apn'):
        if req not in keys: sys.exit('APN is missing required attribute %s: %r' % (req, spec))
    body = ' '.join('%s="%s"' % (k, escape(v, {'"': '&quot;'})) for k, v in attrs)
    lines.append('  <apn %s />\n' % body); wanted.append(dict(attrs))
import os
drop_cid = set(x for x in os.environ.get('APN_DROP_CID_S', '').split(',') if x)
drop_num = set(x for x in os.environ.get('APN_DROP_NUM_S', '').split(',') if x)
report = []
if drop_cid or drop_num:
    # Remove competing entries at text level (one <apn .../> or <apn ...>...</apn> element each),
    # leaving an XML comment that records what was dropped.
    elem = re.compile(r'([ \t]*)<apn\b(?:[^>"]|"[^"]*")*?(?:/>|>.*?</apn\s*>)[ \t]*\n?', re.S)
    out, pos, n_drop = [], 0, 0
    for m in elem.finditer(text):
        try:
            a = ET.fromstring(m.group(0).strip().encode('utf-8')).attrib
        except ET.ParseError as e:
            sys.exit('cannot parse APN element at %d: %s' % (m.start(), e))
        mcc, mnc = a.get('mcc', ''), a.get('mnc', '')
        numeric = mcc + mnc
        why = []
        if a.get('carrier_id', '') in drop_cid: why.append('carrier_id=' + a['carrier_id'])
        if numeric in drop_num: why.append('numeric=' + numeric)
        if not why: continue
        n_drop += 1
        desc = ' '.join('%s=%s' % (k, a[k]) for k in ('carrier', 'mcc', 'mnc', 'carrier_id', 'apn', 'type', 'mvno_type', 'mvno_match_data') if k in a)
        report.append('dropped (%s): %s' % (','.join(why), desc))
        safe = desc.replace('--', '- -')
        out.append(text[pos:m.start()])
        out.append('%s<!-- build_gsi_system.sh dropped competing APN (%s): %s -->\n' % (m.group(1), ','.join(why), safe))
        pos = m.end()
    out.append(text[pos:])
    text = ''.join(out)
    report.append('total dropped: %d' % n_drop)
before = len(ET.fromstring(text.encode('utf-8')).findall('apn'))
end = text.rfind('</apns>')
if end < 0: sys.exit('no </apns> in ' + src)
ls = text.rfind('\n', 0, end) + 1
new = (text[:ls] + '  <!-- added by build_gsi_system.sh -->\n' + ''.join(lines) + text[ls:])
root = ET.fromstring(new.encode('utf-8'))
apns = root.findall('apn')
if len(apns) != before + len(lines): sys.exit('APN count mismatch after insert')
for got, want in zip(apns[-len(wanted):], wanted):
    if dict(got.attrib) != want: sys.exit('inserted APN does not round-trip: %r' % got.attrib)
left = [x.attrib for x in apns if (x.get('carrier_id', '') in drop_cid or (x.get('mcc', '') + x.get('mnc', '')) in drop_num)]
if len(left) != len(wanted) and (drop_cid or drop_num):
    sys.exit('after dropping, %d matching entries remain besides ours: %r' % (len(left) - len(wanted), left))
open(dst, 'wb').write(new.encode('utf-8'))
report.append('matching entries left (must be only ours): %d' % len(left))
for x in left: report.append('  kept: ' + ' '.join('%s=%s' % kv for kv in sorted(x.items())))
print('apns: %d -> %d entries' % (before, len(apns)))
rp = os.environ.get('APN_REPORT')
if rp:
    with open(rp, 'a') as f:
        f.write('== %s\n' % dst)
        f.write('\n'.join(report) + '\n')
PY
    xmllint --noout "$2" || die "xmllint rejected $2"
  }
  APN_SRC_PATH=""
  for p in "$APN_PRODUCT" "$APN_SYSTEM"; do
    [ "$(img_type "$p")" = regular ] || continue
    APN_SRC_PATH=${APN_SRC_PATH:-$p}
    in=$WORK/files/apns.orig.$(echo "$p" | tr / _); out=$WORK/files/apns.new.$(echo "$p" | tr / _)
    img_dump "$p" "$in"
    xmllint --noout "$in" || die "source $p is not well-formed XML"
    patch_apns "$in" "$out" "$WORK/apn_changes.txt"
    img_replace_preserving "$p" "$out"
  done
  [ -n "$APN_SRC_PATH" ] || die "no apns-conf.xml found in image"
  if [ -z "$(img_type "$APN_SYSTEM")" ]; then
    # TelephonyProvider prefers /product/etc/apns-conf.xml; /system/etc is its fallback if the
    # OEM product partition (which has no apns-conf.xml) ends up mounted on /product.
    log "creating $APN_SYSTEM from patched $APN_SRC_PATH (0644 0:0 system_file)"
    img_put "$WORK/files/apns.new.$(echo "$APN_SRC_PATH" | tr / _)" "$APN_SYSTEM" 0644 0 0 u:object_r:system_file:s0
  fi
fi

# ---------------------------------------------------------------- 4. fsck + shrink
log "e2fsck -fy after modifications"
e2fsck_fix -fy
if [ "$SHRINK" = 1 ]; then
  log "shrinking: resize2fs -M, then +${MARGIN_MB} MiB margin"
  resize2fs -M "$IMG" >>"$DBG_LOG" 2>&1 || die "resize2fs -M failed"
  MIN_BLOCKS=$(fs_blocks "$IMG")
  resize2fs "$IMG" $((MIN_BLOCKS + MARGIN_MB * 256)) >>"$DBG_LOG" 2>&1 || die "resize2fs margin failed"
  e2fsck_fix -fy
fi
FINAL_BLOCKS=$(fs_blocks "$IMG")
truncate -s $((FINAL_BLOCKS * BS)) "$IMG"

# Pin superblock timestamps (s_mtime=0 never mounted, s_wtime, s_lastcheck) in the primary
# and every backup superblock so the output is byte-reproducible. No metadata_csum on this
# fs, so there is no superblock checksum to fix.
BACKUP_SB=$(dumpe2fs "$IMG" 2>/dev/null | sed -n 's/.*Backup superblock at \([0-9]*\).*/\1/p' | tr '\n' ' ')
python3 -I - "$IMG" "$FIXED_TIME" "$BS" $BACKUP_SB <<'PY' || die "superblock time pinning failed"
import struct, sys
img, t, bs = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
bases = [1024] + [int(b) * bs for b in sys.argv[4:]]
with open(img, 'r+b') as f:
    for base in bases:
        f.seek(base + 0x38)
        if struct.unpack('<H', f.read(2))[0] != 0xEF53: sys.exit('no superblock at %d' % base)
        for off, val in ((0x2C, 0), (0x30, t), (0x40, t)):
            f.seek(base + off); f.write(struct.pack('<I', val))
print('pinned timestamps in %d superblocks' % len(bases))
PY

# ---------------------------------------------------------------- 5. verify
log "verifying"
rc=0; e2fsck -fn "$IMG" >"$WORK/e2fsck_final.txt" 2>&1 || rc=$?
cat "$WORK/e2fsck_final.txt" >>"$DBG_LOG"
[ $rc -eq 0 ] || { cat "$WORK/e2fsck_final.txt" >&2; die "final e2fsck -fn not clean (rc=$rc)"; }
tune2fs -l "$IMG" >"$WORK/tune2fs.after.txt" 2>&1
feat() { sed -n 's/^Filesystem features: *//p' "$1" | tr ' ' '\n' | grep . | sort; }
ADDED_FEAT=$(comm -13 <(feat "$WORK/tune2fs.before.txt") <(feat "$WORK/tune2fs.after.txt") | tr '\n' ' ')
REMOVED_FEAT=$(comm -23 <(feat "$WORK/tune2fs.before.txt") <(feat "$WORK/tune2fs.after.txt") | tr '\n' ' ')
[ -z "$ADDED_FEAT" ] || die "unexpected ext4 features added: $ADDED_FEAT"
[ "$REMOVED_FEAT" = "shared_blocks " ] || die "unexpected feature change, removed: '$REMOVED_FEAT'"
while IFS=$'\t' read -r dest mode uid gid label local; do
  [ "$(img_type "$dest")" = regular ] || die "verify: $dest missing"
  [ $((8#$(img_mode "$dest"))) = $((8#$mode)) ] || die "verify: $dest mode $(img_mode "$dest") != $mode"
  [ "$(img_uid "$dest")" = "$uid" ] && [ "$(img_gid "$dest")" = "$gid" ] || die "verify: $dest owner"
  [ "$(img_label "$dest")" = "$label" ] || die "verify: $dest label $(img_label "$dest") != $label"
  img_dump "$dest" "$WORK/verify.bin"
  cmp -s "$WORK/verify.bin" "$local" || die "verify: $dest content differs"
  echo "  ok  $dest  $mode $uid:$gid $label  sha256=$(sha256sum "$local" | cut -c1-16)"
done < <(tac "$CHANGES" | awk -F'\t' '!seen[$1]++' | tac)
for r_path in "${REMOVES[@]+"${REMOVES[@]}"}"; do
  [ -z "$(img_type "$r_path")" ] || die "verify: $r_path is still in the image"
  echo "  ok  $r_path removed"
done
if [ -f "$WORK/dirs.tsv" ]; then
  while IFS=$'\t' read -r dest mode uid gid label _; do
    [ "$(img_type "$dest")" = directory ] || die "verify: dir $dest missing"
    [ $((8#$(img_mode "$dest"))) = $((8#$mode)) ] || die "verify: dir $dest mode $(img_mode "$dest") != $mode"
    [ "$(img_uid "$dest")" = "$uid" ] && [ "$(img_gid "$dest")" = "$gid" ] || die "verify: dir $dest owner"
    [ "$(img_label "$dest")" = "$label" ] || die "verify: dir $dest label"
    echo "  ok  $dest/  $mode $uid:$gid $label"
  done <"$WORK/dirs.tsv"
fi
if [ -f "$WORK/setprops.tsv" ]; then
  while IFS=$'\t' read -r f k v; do
    img_dump "$f" "$WORK/verify.prop"
    got=$(grep -E "^$k=" "$WORK/verify.prop" | tail -1 | cut -d= -f2-)
    [ "$got" = "$v" ] || die "verify: $f $k='$got' != '$v'"
    [ "$(grep -cE "^$k=" "$WORK/verify.prop")" = 1 ] || die "verify: $f has $k more than once"
    echo "  ok  $f  $k=$v"
  done <"$WORK/setprops.tsv"
fi

# ---------------------------------------------------------------- 6. outputs
RAW=$OUT_DIR/$NAME.img; SPARSE=$OUT_DIR/$NAME.sparse.img
log "writing sparse image"
img2simg "$IMG" "$WORK/$NAME.sparse.img" || die "img2simg failed"
simg2img "$WORK/$NAME.sparse.img" "$WORK/roundtrip.img" || die "simg2img failed"
cmp -s "$IMG" "$WORK/roundtrip.img" || die "sparse round-trip mismatch"
rm -f "$WORK/roundtrip.img"
mv -f "$IMG" "$RAW"; mv -f "$WORK/$NAME.sparse.img" "$SPARSE"
cp "$WORK/tune2fs.before.txt" "$OUT_DIR/$NAME.tune2fs.before.txt"
cp "$WORK/tune2fs.after.txt" "$OUT_DIR/$NAME.tune2fs.after.txt"
rm -f "$OUT_DIR/$NAME.apn_changes.txt"
[ ! -f "$WORK/apn_changes.txt" ] || cp "$WORK/apn_changes.txt" "$OUT_DIR/$NAME.apn_changes.txt"
(cd "$OUT_DIR" && sha256sum "$NAME.img" "$NAME.sparse.img" >"$NAME.SHA256SUMS")
{
  echo "build_gsi_system.sh manifest"
  echo "script_sha256  $(sha256sum "$0" | cut -d' ' -f1)"
  echo "source         $SRC"
  echo "source_sha256  $SRC_SHA"
  echo "source_bytes   $SRC_BYTES (ext4 $SRC_BLOCKS blocks; AVB footer region dropped)"
  [ -z "$COMPAT_CIL" ] || echo "compat_cil     $COMPAT_CIL -> $COMPAT_PATH sha256=$COMPAT_SHA"
  [ -z "$CIL" ] || echo "cil_append     $CIL -> $MAPPING_PATH sha256=$CIL_SHA"
  echo "pos_floor      $POS_FLOOR"
  for s in "${APPEND_LOG[@]+"${APPEND_LOG[@]}"}"; do echo "append_file    $s"; done
  for s in "${EXTRA[@]+"${EXTRA[@]}"}"; do echo "extra_file     $s"; done
  for a in "${APNS[@]+"${APNS[@]}"}"; do echo "apn            $a"; done
  for a in "${APN_DROP_CID[@]+"${APN_DROP_CID[@]}"}"; do echo "apn_drop       carrier_id=$a"; done
  for a in "${APN_DROP_NUM[@]+"${APN_DROP_NUM[@]}"}"; do echo "apn_drop       numeric=$a"; done
  for a in "${MKDIR_LOG[@]+"${MKDIR_LOG[@]}"}"; do echo "mkdir          $a"; done
  for a in "${SETPROP_LOG[@]+"${SETPROP_LOG[@]}"}"; do echo "set_prop       $a"; done
  for a in "${REPLACE_LOG[@]+"${REPLACE_LOG[@]}"}"; do echo "replace_file   $a"; done
  for a in "${REMOVES[@]+"${REMOVES[@]}"}"; do echo "remove_file    $a"; done
  echo "shrink         $SHRINK (margin ${MARGIN_MB} MiB)"
  echo "final_blocks   $FINAL_BLOCKS x $BS = $((FINAL_BLOCKS * BS)) bytes ($((FINAL_BLOCKS * BS / 512)) sectors)"
  echo "features_removed ${REMOVED_FEAT}"
  echo "changed files (dest mode uid gid label):"
  cut -f1-5 "$CHANGES" | sed 's/^/  /'
  echo "sha256:"; sed 's/^/  /' "$OUT_DIR/$NAME.SHA256SUMS"
} >"$OUT_DIR/$NAME.manifest.txt"
cat "$OUT_DIR/$NAME.SHA256SUMS"
log "done: $RAW ($((FINAL_BLOCKS * BS)) bytes), $SPARSE ($(stat -c %s "$SPARSE") bytes)"
