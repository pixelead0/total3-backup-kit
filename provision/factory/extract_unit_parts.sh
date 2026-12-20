#!/usr/bin/env bash
# extract_unit_parts.sh - everything the image factory needs from ONE unit backup
# (Clip Total 3 / Kozen K1352 / MT6768). Offline; never touches a device; reads the backup read-only.
#
# Usage:
#   extract_unit_parts.sh --unit-backup DIR --out DIR [--slot auto|a|b] [--init-boot FILE]
#                         [--allow-cross-build-init-boot] [--keep-work]
#
# Input: a backup directory in the format of ../BACKUP_FORMAT.md (<gpt-name>.bin per partition + gpt.bin).
#
# Output (DIR):
#   extract.log            full log
#   gpt.tsv                partition table vs backup file sizes
#   backup_info.txt        SHA256SUMS result, seccfg state, misc state, lk sha256
#   lp/metadata.json       parsed LP metadata, every metadata slot (geometry, flags, groups, extents)
#   lp/lpdump_all.txt      lpdump -a of the unit's super (human-readable evidence)
#   slot_<s>_avb.json      per-descriptor AVB verification of slot <s> (if structurally complete)
#   slot_detect.txt        how the slot was chosen (structure + AVB), and why
#   stock/<p>.img          the chosen slot's stock logical partitions, lpunpacked (no slot suffix):
#                          vendor product system_ext vendor_dlkm odm_dlkm system_dlkm
#   stock/SHA256SUMS
#   vbmeta/<name>.img      the unit's 6 vbmeta partitions with the header flags set to 3 (full size),
#                          + <name>.info.{before,after}.txt (avbtool info_image) and <name>.cmp.txt
#   misc.img, misc_diff.txt factory-fresh misc for the chosen slot, with a decoded before/after diff
#   init_boot.img, init_boot_check.json   stock init_boot for the chosen slot (Magisk refused)
#   bootchain.tsv          sha256 + AVB status of the chosen slot's boot chain (verify-only)
#   parts.env              key=value summary consumed by build_artifacts.sh
#
# Slot detection (auto): a slot is ELIGIBLE when
#   1. structure: its metadata slot (a=0, b=1) lists vendor/product/system_ext/vendor_dlkm/odm_dlkm/
#      system_dlkm/system _<s> with extents, all inside super.bin; leftover "<p>_<s>-cow" entries
#      and the "updated" attribute are reported but are NOT trusted either way (on the reference
#      unit they survive a completed merge), and
#   2. content: every stock partition we take (vendor, product, system_ext, vendor_dlkm, odm_dlkm,
#      system_dlkm) and the slot's boot chain (boot, vendor_boot, dtbo) verify against the root
#      digests/hashes in the unit's own vbmeta_<s> chain (vbmeta_system_<s>, vbmeta_vendor_<s>,
#      boot_<s> footer). This proves the extents really hold that slot's build: after a Virtual A/B
#      merge the other slot's metadata can still point at blocks that now hold the new build.
# If both are eligible the one the misc bootloader_control prefers (highest priority) wins.
# --slot a|b forces the slot but it must still be eligible. system_<s> is checked and reported
# only (the factory replaces system). init_boot is checked separately (Magisk -> refused).
set -euo pipefail
umask 027
export LC_ALL=C TZ=UTC
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PY="python3 -I $HERE/lib/factory.py"
BK=""; OUT=""; SLOT=auto; IB_OVERRIDE=""; XBUILD_IB=0; KEEP=0
STOCK_PARTS=(vendor product system_ext vendor_dlkm odm_dlkm system_dlkm)
CHAIN_PARTS=(boot vendor_boot dtbo)
die() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "[extract] $*"; }
is_zero() {  # is_zero FILE: exit 0 if the file is entirely zero bytes (a partition that was never written)
  python3 -I -c '
import sys
with open(sys.argv[1], "rb") as f:
    for b in iter(lambda: f.read(4 << 20), b""):
        if b.count(0) != len(b): sys.exit(1)' "$1"
}
usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [ $# -gt 0 ]; do case "$1" in
  --unit-backup) BK=${2:?}; shift 2;; --out) OUT=${2:?}; shift 2;; --slot) SLOT=${2:?}; shift 2;;
  --init-boot) IB_OVERRIDE=${2:?}; shift 2;; --allow-cross-build-init-boot) XBUILD_IB=1; shift;;
  --keep-work) KEEP=1; shift;; -h|--help) usage 0;; *) echo "unknown argument $1" >&2; usage 2;; esac; done
[ -n "$BK" ] && [ -n "$OUT" ] || usage 2
case "$SLOT" in auto|a|b) ;; *) die "--slot must be auto, a or b";; esac
BK=$(cd "$BK" && pwd); mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
case "$OUT/" in "$BK/"*) die "--out must not be inside the backup directory";; esac
for t in lpunpack lpdump avbtool python3 sha256sum lz4 cmp flock od; do command -v $t >/dev/null || die "missing tool $t"; done
command -v dump.erofs >/dev/null || command -v fsck.erofs >/dev/null || die "missing tool dump.erofs/fsck.erofs (erofs-utils)"
exec 8>"$OUT/.extract.lock"; flock -n 8 || die "another extract is running on $OUT"
exec > >(tee "$OUT/extract.log") 2>&1
log "backup: $BK"; log "out: $OUT"; log "factory.py sha256 $(sha256sum "$HERE/lib/factory.py" | cut -c1-16)…"

need=(gpt super misc vbmeta_a vbmeta_b vbmeta_system_a vbmeta_system_b vbmeta_vendor_a vbmeta_vendor_b
      init_boot_a init_boot_b boot_a boot_b vendor_boot_a vendor_boot_b dtbo_a dtbo_b)
for n in "${need[@]}"; do [ -f "$BK/$n.bin" ] || die "backup lacks $n.bin (see BACKUP_FORMAT.md)"; done

# ---------------------------------------------------------------- 1. backup sanity
log "GPT vs file sizes"
$PY gpt "$BK" >"$OUT/gpt.tsv" || { cat "$OUT/gpt.tsv"; die "GPT check failed (size mismatch or bad header)"; }
grep -c $'\tok$' "$OUT/gpt.tsv" | xargs -I{} echo "[extract]   {} partitions present with exact GPT size"
grep -E $'\t(partial|absent)$' "$OUT/gpt.tsv" | sed 's/^/[extract]   /' || true
{
  echo "backup: $BK"
  $PY sums "$BK" || die "SHA256SUMS verification failed"
  if [ -f "$BK/seccfg.bin" ]; then echo "seccfg: $($PY seccfg "$BK/seccfg.bin")"; fi
  echo "misc (as backed up): $($PY misc-decode "$BK/misc.bin" | tr -d '\n ' | cut -c1-600)"
  for s in a b; do if [ -f "$BK/lk_$s.bin" ]; then echo "lk_$s sha256 $(sha256sum "$BK/lk_$s.bin" | cut -d' ' -f1)"; fi; done
  if [ -f "$BK/BACKUP_INFO" ]; then echo "BACKUP_INFO:"; sed 's/^/  /' "$BK/BACKUP_INFO"; fi
  true
} | tee "$OUT/backup_info.txt"

# ---------------------------------------------------------------- 2. LP metadata
mkdir -p "$OUT/lp"
$PY lp "$BK/super.bin" --all >"$OUT/lp/metadata.json"
lpdump -a "$BK/super.bin" >"$OUT/lp/lpdump_all.txt" 2>&1 || true
SUPER_FILE_BYTES=$(stat -c %s "$BK/super.bin")

# ---------------------------------------------------------------- 3. slot detection
WORK=$OUT/.work; rm -rf "$WORK"; mkdir -p "$WORK"
[ "$KEEP" = 1 ] || trap 'rm -rf "$WORK"' EXIT
structure() {  # structure s -> prints report lines; exit 0 if complete. system is info-only.
  python3 -I - "$OUT/lp/metadata.json" "$1" "$SUPER_FILE_BYTES" "$WORK/system_in_file_$1" "${STOCK_PARTS[@]}" system <<'PY'
import json, sys
meta, s, flen, sysflag = json.load(open(sys.argv[1])), sys.argv[2], int(sys.argv[3]), sys.argv[4]
want = sys.argv[5:]
idx = {'a': 0, 'b': 1}[s]
m = meta[idx]
parts = {p['name']: p for p in m['partitions']}
ok = True
for w in want:
    info = (w == 'system')   # replaced by the GSI: checked and reported, never required
    p = parts.get('%s_%s' % (w, s))
    if not p or not p['extents']:
        print('  %s_%s: MISSING/EMPTY in metadata slot %d%s' % (w, s, idx, ' (info only)' if info else ''))
        ok = ok and info; continue
    end = max((e['start_sector'] + e['num_sectors']) * 512 for e in p['extents'])
    inside = end <= flen
    if info:
        if inside: open(sysflag, 'w').write('1')
    elif not inside: ok = False
    cow = ('%s_%s-cow' % (w, s)) in parts
    print('  %s_%s: %d bytes, %d extent(s), attrs=%s%s%s' % (w, s, p['bytes'], len(p['extents']),
          ','.join(p['attributes']), ', leftover -cow entry' if cow else '',
          '' if inside else ', EXTENT BEYOND END OF super.bin (%d > %d)' % (end, flen)))
print('  metadata slot %d: groups %s, virtual_ab=%s' % (idx, [(g['name'], g['maximum_size']) for g in m['groups']], m['virtual_ab']))
sys.exit(0 if ok else 1)
PY
}
declare -A ELIG; declare -A PRIO
eval "$($PY misc-decode "$BK/misc.bin" | python3 -I -c 'import json,sys;d=json.load(sys.stdin)["bootloader_control"];print("PRIO[a]=%d PRIO[b]=%d MAGIC=%d"%(d["slots"][0]["priority"],d["slots"][1]["priority"],d["magic_ok"]))')"
{
  echo "slot detection for $BK ($(date -u +%FT%TZ))"
  echo "misc bootloader_control (backup): priority a=${PRIO[a]} b=${PRIO[b]} magic_ok=$MAGIC"
} >"$OUT/slot_detect.txt"
for s in a b; do
  ELIG[$s]=0
  echo "== slot _$s" >>"$OUT/slot_detect.txt"
  if ! structure $s >>"$OUT/slot_detect.txt"; then
    echo "  structure: INCOMPLETE -> not eligible" >>"$OUT/slot_detect.txt"; log "slot _$s: structurally incomplete"; continue
  fi
  echo "  structure: complete" >>"$OUT/slot_detect.txt"
  if is_zero "$BK/vbmeta_$s.bin"; then
    echo "  vbmeta_$s: all zeros (slot never used) -> not eligible" >>"$OUT/slot_detect.txt"; log "slot _$s: empty vbmeta (never used)"; continue
  fi
  idx=$([ $s = a ] && echo 0 || echo 1)
  mkdir -p "$WORK/lp_$s" "$WORK/avb_$s"
  args=(); for p in "${STOCK_PARTS[@]}"; do args+=("--partition=${p}_$s"); done
  [ -f "$WORK/system_in_file_$s" ] && args+=("--partition=system_$s")
  log "slot _$s: lpunpack metadata slot $idx"
  lpunpack --slot=$idx "${args[@]}" "$BK/super.bin" "$WORK/lp_$s" >"$WORK/lpunpack_$s.log" 2>&1 || { cat "$WORK/lpunpack_$s.log"; die "lpunpack failed for slot $s"; }
  for p in vbmeta vbmeta_system vbmeta_vendor init_boot "${CHAIN_PARTS[@]}"; do ln -sf "$BK/${p}_$s.bin" "$WORK/avb_$s/$p.img"; done
  for p in "${STOCK_PARTS[@]}" system; do [ -f "$WORK/lp_$s/${p}_$s.img" ] && ln -sf "$WORK/lp_$s/${p}_$s.img" "$WORK/avb_$s/$p.img"; done
  log "slot _$s: AVB per-descriptor verification against vbmeta_$s chain"
  $PY avbcheck "$WORK/avb_$s" >"$OUT/slot_${s}_avb.json" 2>"$WORK/avb_$s.err" || die "avbcheck crashed for slot $s: $(tail -3 "$WORK/avb_$s.err")"
  if python3 -I - "$OUT/slot_${s}_avb.json" "${STOCK_PARTS[@]}" "${CHAIN_PARTS[@]}" >>"$OUT/slot_detect.txt" <<'PY'
import json, sys
res, need = json.load(open(sys.argv[1])), sys.argv[2:]
by = {}
for r in res:
    if r['kind'] in ('hash', 'hashtree'): by[r['item']] = r
vb = [r for r in res if r['kind'] == 'vbmeta']
for r in vb:
    print('  vbmeta %-14s signature_ok=%s chain_key_ok=%s flags=%s descriptors=%s' % (r['item'], r.get('signature_ok'), r.get('chain_key_ok'), r.get('flags'), r.get('descriptors')))
for r in res:
    if r['kind'] == 'prop': print('  %s = %s' % (r['item'], r.get('value')))
ok = True
for n in need + ['system', 'init_boot']:
    r = by.get(n)
    st = 'NO DESCRIPTOR' if r is None else ('PASS' if r['ok'] else ('not provided' if r['ok'] is None else 'FAIL'))
    role = 'required' if n in need else 'info'
    print('  avb %-12s %-13s (%s)' % (n, st, role))
    if n in need and (r is None or not r['ok']): ok = False
sys.exit(0 if ok else 1)
PY
  then ELIG[$s]=1; echo "  content: every required partition verifies -> ELIGIBLE" >>"$OUT/slot_detect.txt"; log "slot _$s: ELIGIBLE"
  else echo "  content: AVB mismatch/unverifiable -> NOT eligible" >>"$OUT/slot_detect.txt"; log "slot _$s: not eligible (AVB)"; fi
done
CHOSEN=""
if [ "$SLOT" != auto ]; then
  [ "${ELIG[$SLOT]}" = 1 ] || { cat "$OUT/slot_detect.txt"; die "--slot $SLOT requested but slot _$SLOT is not a complete, AVB-consistent set (see slot_detect.txt)"; }
  CHOSEN=$SLOT; WHY="forced with --slot and eligible"
elif [ "${ELIG[a]}" = 1 ] && [ "${ELIG[b]}" = 1 ]; then
  CHOSEN=$([ "${PRIO[b]}" -gt "${PRIO[a]}" ] && echo b || echo a); WHY="both eligible; misc prefers _$CHOSEN (priority a=${PRIO[a]} b=${PRIO[b]})"
elif [ "${ELIG[a]}" = 1 ]; then CHOSEN=a; WHY="only eligible slot"
elif [ "${ELIG[b]}" = 1 ]; then CHOSEN=b; WHY="only eligible slot"
else cat "$OUT/slot_detect.txt"; die "no slot holds a complete, AVB-consistent stock set"; fi
echo "== CHOSEN slot _$CHOSEN: $WHY" >>"$OUT/slot_detect.txt"
log "chosen slot _$CHOSEN ($WHY)"
OTHER=$([ $CHOSEN = a ] && echo b || echo a)
CIDX=$([ $CHOSEN = a ] && echo 0 || echo 1)

# ---------------------------------------------------------------- 4. stock partitions
rm -rf "$OUT/stock"; mkdir -p "$OUT/stock"
for p in "${STOCK_PARTS[@]}"; do mv "$WORK/lp_$CHOSEN/${p}_$CHOSEN.img" "$OUT/stock/$p.img"; done
SYSTEM_STOCK_SHA=-
[ -f "$WORK/lp_$CHOSEN/system_$CHOSEN.img" ] && SYSTEM_STOCK_SHA=$(sha256sum "$WORK/lp_$CHOSEN/system_$CHOSEN.img" | cut -d' ' -f1)

# ---------------------------------------------------------------- OEM POS files from this unit's own stock system
# The POS daemon (32-bit) and its libraries are the OEM's, not ours: they are taken from this unit's stock
# system image (the slot just chosen), only if that image verified against the unit's own vbmeta chain.
# Nothing proprietary lives in the repo. (unit 1: identical to the files the first builds used.)
OEM_POS_FILES=(/system/bin/xc-posild /system/lib/lib-xc-libposil.so /system/lib/lib-xc-posil.so)
SYSIMG_STOCK=$WORK/lp_$CHOSEN/system_$CHOSEN.img
[ -f "$SYSIMG_STOCK" ] || die "slot _$CHOSEN has no stock system image in super.bin: the OEM POS daemon cannot be taken from it"
python3 -I - "$OUT/slot_${CHOSEN}_avb.json" <<'PY' || die "the stock system_$CHOSEN does not verify against vbmeta_$CHOSEN: refusing to take the OEM POS files from it"
import json, sys
r = [x for x in json.load(open(sys.argv[1])) if x['item'] == 'system' and x['kind'] in ('hash', 'hashtree')]
sys.exit(0 if r and r[0]['ok'] else 1)
PY
mkdir -p "$OUT/oem/bin" "$OUT/oem/lib"
sysfs=$(python3 -I -c '
import sys
f = open(sys.argv[1], "rb"); f.seek(1024); e = f.read(4); f.seek(1080); x = f.read(2)
print("erofs" if e == bytes.fromhex("e2e1f5e0") else ("ext4" if x == b"\x53\xef" else "unknown"))' "$SYSIMG_STOCK")
oem_get() {  # oem_get /system/... OUTFILE
  local src=$1 dst=$2 rel=${1#/system}
  case "$sysfs" in
    erofs)
      if dump.erofs --help 2>&1 | grep -q -- '--cat'; then
        dump.erofs --cat --path="$src" "$SYSIMG_STOCK" >"$dst" 2>/dev/null || dump.erofs --cat --path="$rel" "$SYSIMG_STOCK" >"$dst" 2>/dev/null || true
      else                                   # erofs-utils < 1.8 (Debian 12): extract once
        [ -d "$WORK/system_x" ] || fsck.erofs --extract="$WORK/system_x" "$SYSIMG_STOCK" >/dev/null 2>&1 || true
        cp "$WORK/system_x$src" "$dst" 2>/dev/null || cp "$WORK/system_x$rel" "$dst" 2>/dev/null || true
      fi ;;
    ext4) debugfs -R "dump $src $dst" "$SYSIMG_STOCK" >/dev/null 2>&1 || true ;;
    *) die "stock system_$CHOSEN: unknown filesystem" ;;
  esac
  [ "$(head -c 4 "$dst" 2>/dev/null | od -An -tx1 | tr -d ' ')" = 7f454c46 ] || die "OEM file $src not found in the stock system_$CHOSEN (not an ELF)"
}
for f in "${OEM_POS_FILES[@]}"; do oem_get "$f" "$OUT/oem/${f#/system/}"; done
(cd "$OUT/oem" && sha256sum bin/* lib/* >SHA256SUMS)
log "OEM POS files from the stock system_$CHOSEN (AVB-verified, $sysfs):"; sed 's/^/[extract]   /' "$OUT/oem/SHA256SUMS"
(cd "$OUT/stock" && sha256sum *.img >SHA256SUMS)
log "stock images:"; sed 's/^/[extract]   /' "$OUT/stock/SHA256SUMS"

# ---------------------------------------------------------------- 5. vbmeta (flags = 3, descriptors kept)
rm -rf "$OUT/vbmeta"; mkdir -p "$OUT/vbmeta"
# A unit that has only ever used one slot (no OTA yet) has an all-zero other slot: its vbmetas get no image
# and the flasher leaves those partitions as they are. The chosen slot's must be valid; a half-empty other
# slot (some vbmetas zero, some not) is refused.
OTHER_SLOT_OF=$([ "$CHOSEN" = a ] && echo b || echo a)
n_zero=0
for v in vbmeta vbmeta_system vbmeta_vendor; do if is_zero "$BK/${v}_$OTHER_SLOT_OF.bin"; then n_zero=$((n_zero + 1)); fi; done
case $n_zero in
  0) EMPTY_SLOT="" ;;
  3) EMPTY_SLOT=$OTHER_SLOT_OF; log "slot _$OTHER_SLOT_OF is empty (its vbmetas are all zeros: never used): no vbmeta images for it" ;;
  *) die "slot _$OTHER_SLOT_OF is half empty ($n_zero of its 3 vbmetas are all zeros): refusing" ;;
esac
for v in vbmeta_a vbmeta_b vbmeta_system_a vbmeta_system_b vbmeta_vendor_a vbmeta_vendor_b; do
  if [ -n "$EMPTY_SLOT" ] && [ "${v##*_}" = "$EMPTY_SLOT" ]; then continue; fi
  avbtool info_image --image "$BK/$v.bin" >"$OUT/vbmeta/$v.info.before.txt" 2>&1 || die "avbtool cannot parse $v.bin"
  $PY vbmeta-flags "$BK/$v.bin" "$OUT/vbmeta/$v.img" --flags 3 >"$OUT/vbmeta/$v.flags.json"
  avbtool info_image --image "$OUT/vbmeta/$v.img" >"$OUT/vbmeta/$v.info.after.txt" 2>&1 || die "avbtool cannot parse patched $v"
  cmp -l "$BK/$v.bin" "$OUT/vbmeta/$v.img" >"$OUT/vbmeta/$v.cmp.txt" || true
  # only header bytes 120..123 (cmp is 1-based: 121..124) may differ
  awk '$1<121||$1>124{bad=1} END{exit bad}' "$OUT/vbmeta/$v.cmp.txt" || die "$v: bytes outside the flags word changed"
  grep -q '^Flags: *3$' "$OUT/vbmeta/$v.info.after.txt" || die "$v: flags are not 3 after patching"
  diff <(grep -v '^Flags:' "$OUT/vbmeta/$v.info.before.txt") <(grep -v '^Flags:' "$OUT/vbmeta/$v.info.after.txt") >/dev/null \
    || die "$v: avbtool info differs beyond the Flags line"
  log "vbmeta $v: flags $(grep '^Flags:' "$OUT/vbmeta/$v.info.before.txt" | awk '{print $2}') -> 3, $(grep -c 'descriptor:' "$OUT/vbmeta/$v.info.after.txt") descriptors kept, bytes changed: $(wc -l <"$OUT/vbmeta/$v.cmp.txt")"
done

# ---------------------------------------------------------------- 6. misc
$PY misc "$BK/misc.bin" "$OUT/misc.img" --slot "$CHOSEN" --diff "$OUT/misc_diff.txt" >/dev/null
log "misc: chosen slot _$CHOSEN active; diff in misc_diff.txt"
sed -n '/changed byte ranges/,$p' "$OUT/misc_diff.txt" | sed 's/^/[extract]   /'

# ---------------------------------------------------------------- 7. init_boot (no Magisk)
IB_SRC=""; IB_NOTE=""
ib_ok() { $PY initboot "$1" >"$WORK/ib.json" 2>&1; }
ib_hash_ok() {  # does $1 match the chosen slot's vbmeta init_boot hash descriptor?
  local d=$WORK/ibchk; rm -rf "$d"; mkdir -p "$d"
  ln -s "$BK/vbmeta_$CHOSEN.bin" "$d/vbmeta.img"; ln -s "$1" "$d/init_boot.img"
  $PY avbcheck "$d" 2>/dev/null | python3 -I -c 'import json,sys;r=[x for x in json.load(sys.stdin) if x["item"]=="init_boot" and x["kind"]=="hash"];sys.exit(0 if r and r[0]["ok"] else 1)'
}
if [ -n "$IB_OVERRIDE" ]; then
  [ -f "$IB_OVERRIDE" ] || die "--init-boot $IB_OVERRIDE not found"
  ib_ok "$IB_OVERRIDE" || { cat "$WORK/ib.json"; die "--init-boot $IB_OVERRIDE is Magisk-patched or unreadable"; }
  IB_SRC=$IB_OVERRIDE; IB_NOTE="explicit --init-boot"
elif ib_ok "$BK/init_boot_$CHOSEN.bin"; then
  IB_SRC=$BK/init_boot_$CHOSEN.bin; IB_NOTE="init_boot_$CHOSEN from the backup"
else
  log "init_boot_$CHOSEN is Magisk-patched: $(python3 -I -c 'import json,sys;print(json.load(open(sys.argv[1]))["magisk_markers"][:5])' "$WORK/ib.json")"
  if ib_ok "$BK/init_boot_$OTHER.bin"; then
    if ib_hash_ok "$BK/init_boot_$OTHER.bin" || [ "$XBUILD_IB" = 1 ]; then
      IB_SRC=$BK/init_boot_$OTHER.bin; IB_NOTE="fallback: init_boot_$OTHER (init_boot_$CHOSEN is Magisk-patched)"
    else die "init_boot_$CHOSEN is Magisk-patched and init_boot_$OTHER is stock but a different build than vbmeta_$CHOSEN; pass --init-boot FILE or --allow-cross-build-init-boot"; fi
  else die "both init_boot_a and init_boot_b are Magisk-patched; pass --init-boot FILE (a stock image for this build)"; fi
fi
cp "$IB_SRC" "$OUT/init_boot.img"
$PY initboot "$OUT/init_boot.img" >"$OUT/init_boot_check.json"
if ib_hash_ok "$OUT/init_boot.img"; then IB_AVB=PASS; else IB_AVB=MISMATCH; fi
log "init_boot: $IB_NOTE; Magisk markers none; AVB hash vs vbmeta_$CHOSEN: $IB_AVB"

# ---------------------------------------------------------------- 8. boot chain (verify-only facts for the flasher)
{
  printf '#partition\tbackup_sha256\tavb_vs_vbmeta_%s\n' "$CHOSEN"
  for p in boot vendor_boot dtbo; do
    st=$(python3 -I -c 'import json,sys;r=[x for x in json.load(open(sys.argv[1])) if x["item"]==sys.argv[2] and x["kind"]=="hash"];print("PASS" if r and r[0]["ok"] else "FAIL")' "$OUT/slot_${CHOSEN}_avb.json" $p)
    printf '%s_%s\t%s\t%s\n' $p "$CHOSEN" "$(sha256sum "$BK/${p}_$CHOSEN.bin" | cut -d' ' -f1)" "$st"
  done
  printf 'init_boot_%s(artifact)\t%s\t%s\n' "$CHOSEN" "$(sha256sum "$OUT/init_boot.img" | cut -d' ' -f1)" "$IB_AVB"
  if [ -f "$BK/lk_$CHOSEN.bin" ]; then printf 'lk_%s\t%s\t-\n' "$CHOSEN" "$(sha256sum "$BK/lk_$CHOSEN.bin" | cut -d' ' -f1)"; fi
} >"$OUT/bootchain.tsv"

# ---------------------------------------------------------------- 9. parts.env
python3 -I - "$OUT/lp/metadata.json" "$CHOSEN" >"$OUT/parts.env.tmp" <<'PY'
import json, sys
meta, s = json.load(open(sys.argv[1])), sys.argv[2]
idx = {'a': 0, 'b': 1}[s]
m = meta[idx]
bd = m['block_devices'][0]
grp = 'main_' + s
g = [x for x in m['groups'] if x['name'] == grp]
if not g: sys.exit('group %s not in metadata slot %d' % (grp, idx))
align = max(x['block_devices'][0]['alignment'] for x in meta)
print('LP_DEVICE_SIZE=%d' % bd['size'])
print('LP_SUPER_NAME=%s' % bd['name'])
print('LP_METADATA_MAX=%d' % m['geometry']['metadata_max_size'])
print('LP_METADATA_SLOTS=%d' % m['geometry']['metadata_slot_count'])
print('LP_BLOCK_SIZE=%d' % m['geometry']['logical_block_size'])
print('LP_ALIGNMENT=%d' % align)
print('LP_ALIGNMENT_OFFSET=%d' % bd['alignment_offset'])
print('LP_VIRTUAL_AB=%d' % (1 if m['virtual_ab'] else 0))
print('LP_GROUP=%s' % grp)
print('LP_GROUP_SIZE=%d' % g[0]['maximum_size'])
print('LP_FIRST_LOGICAL_SECTOR=%d' % bd['first_logical_sector'])
PY
{
  echo "# generated by extract_unit_parts.sh $(date -u +%FT%TZ) from $BK"
  echo "UNIT_BACKUP=$BK"
  echo "SLOT=$CHOSEN"
  echo "OTHER_SLOT=$OTHER"
  echo "SLOT_REASON=\"$WHY\""
  cat "$OUT/parts.env.tmp"
  for p in "${STOCK_PARTS[@]}"; do echo "STOCK_${p^^}=$OUT/stock/$p.img"; done
  echo "STOCK_SYSTEM_SHA256=$SYSTEM_STOCK_SHA"
  echo "OEM_POS_DIR=$OUT/oem"
  echo "INIT_BOOT=$OUT/init_boot.img"
  echo "INIT_BOOT_NOTE=\"$IB_NOTE\""
  echo "INIT_BOOT_AVB=$IB_AVB"
  echo "MISC=$OUT/misc.img"
  echo "VBMETA_DIR=$OUT/vbmeta"
  echo "EMPTY_SLOT=$EMPTY_SLOT"
} >"$OUT/parts.env"; rm -f "$OUT/parts.env.tmp"
log "parts.env:"; sed 's/^/[extract]   /' "$OUT/parts.env"
log "done"
