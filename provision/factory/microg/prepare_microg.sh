#!/usr/bin/env bash
# prepare_microg.sh: turn the downloaded microG inputs into build_gsi_system.sh arguments (offline).
#   prepare_microg.sh --gsi system.img --cache DIR --out DIR
# Used by build_artifacts.sh --microg. Writes DIR/files/ and DIR/build_args.txt (one argument per line),
# DIR/inputs.tsv (role, sha256, path) and DIR/report.txt. Needs java, aapt2, apksigner, debugfs, unzip, xmllint.
# Every download must match its pin in setup/flasher-deps.json; any mismatch or permission gap stops the build.
set -euo pipefail
export LC_ALL=C TZ=UTC
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
DEPS=${TOTAL3_FLASHER_DEPS:-$REPO/setup/flasher-deps.json}
GSI=""; CACHE=""; OUT=""
die() { echo "ERROR: microg: $*" >&2; exit 1; }
while [ $# -gt 0 ]; do case "$1" in
  --gsi) GSI=${2:?}; shift 2;; --cache) CACHE=${2:?}; shift 2;; --out) OUT=${2:?}; shift 2;;
  *) die "unknown argument $1";; esac; done
[ -f "$GSI" ] && [ -d "$CACHE" ] && [ -n "$OUT" ] || die "--gsi, --cache and --out are required"
for t in java aapt2 apksigner debugfs unzip xmllint python3 sha256sum; do command -v "$t" >/dev/null || die "missing tool: $t"; done
[ ! -e "$OUT" ] || die "$OUT already exists"
mkdir -p "$OUT/files"; F=$OUT/files; ARGS=$OUT/build_args.txt; : >"$ARGS"; : >"$OUT/inputs.tsv"

dep() {  # dep NAME -> path of the pinned download, hash checked again here
  local want file
  read -r want file < <(python3 -I -c 'import json,sys
i = json.load(open(sys.argv[1]))["items"][sys.argv[2]]; print(i["sha256"], i["copy_to"])' "$DEPS" "$1") || die "no item $1 in $DEPS"
  [ -f "$CACHE/$file" ] || die "$CACHE/$file is missing: run 'python3 setup/fetch.py --microg' first"
  [ "$(sha256sum "$CACHE/$file" | cut -d' ' -f1)" = "$want" ] || die "$CACHE/$file does not match its pinned sha256"
  printf '%s\t%s\t%s\n' "$1" "$want" "$CACHE/$file" >>"$OUT/inputs.tsv"
  DEP=$CACHE/$file
}
from_gsi() {  # from_gsi IMAGE_PATH LOCAL
  debugfs -R "dump $1 $2" "$GSI" >/dev/null 2>&1 || true
  [ -s "$2" ] || die "the GSI has no $1"
}
in_gsi() { debugfs -R "stat $1" "$GSI" 2>/dev/null | grep -q '^Inode:'; }
SF=u:object_r:system_file:s0
add() { printf '%s\n' "$@" >>"$ARGS"; }
add_dir() { add --mkdir "$1:0755:0:0:$SF"; }
add_file() { add --extra-file "$1:$2:0644:0:0:$SF"; }

dep microg-gms; GMS=$DEP
dep microg-vending; VENDING=$DEP
dep aurora-store; AURORA=$DEP
dep smali; SMALI=$DEP
dep baksmali; BAKSMALI=$DEP
for f in MicrogSignature.smali patch_services.py check_microg.py privapp-permissions-microg.xml default-permissions-microg.xml sysconfig-microg.xml; do
  printf 'microg/%s\t%s\t%s\n' "$f" "$(sha256sum "$HERE/$f" | cut -d' ' -f1)" "$HERE/$f" >>"$OUT/inputs.tsv"; done
for f in "$HERE"/*.xml; do xmllint --noout "$f" || die "$f is not well-formed"; done

# ---- permissions and signers, against this GSI
from_gsi /system/framework/framework-res.apk "$OUT/framework-res.apk"
python3 -I "$HERE/check_microg.py" --gms "$GMS" --vending "$VENDING" --aurora "$AURORA" --framework-res "$OUT/framework-res.apk" \
  --privapp "$HERE/privapp-permissions-microg.xml" --defaults "$HERE/default-permissions-microg.xml" | tee "$OUT/report.txt"

# ---- services.jar
from_gsi /system/framework/services.jar "$OUT/services.orig.jar"
python3 -I "$HERE/patch_services.py" --in "$OUT/services.orig.jar" --out "$F/services.jar" \
  --smali "$SMALI" --baksmali "$BAKSMALI" --work "$OUT/smali" | tee -a "$OUT/report.txt"
add --replace-file "$F/services.jar:/system/framework/services.jar"
# What was compiled, profiled or signed for the old jar no longer matches it. With no odex on /system,
# odrefresh compiles the jar on first boot (into /data/misc/apexdata/com.android.art); until then ART
# interprets it. A stale profile could make that compilation fail, so the profiles go too.
O=/system/framework/oat/arm64/services
for p in $O.odex $O.vdex $O.art $O.odex.fsv_meta $O.vdex.fsv_meta $O.art.fsv_meta \
         /system/framework/services.jar.fsv_meta /system/framework/services.jar.prof /system/framework/services.jar.prof.fsv_meta \
         /system/framework/services.jar.bprof /system/framework/services.jar.bprof.fsv_meta; do
  if in_gsi "$p"; then add --remove-file "$p"; echo "remove $p" >>"$OUT/report.txt"; fi
done

# ---- apps. Compressed native libraries are not unpacked for apps in /system: put them in lib/arm64
app() {  # app APK DIR NAME
  local apk=$1 dir=$2 name=$3 lib n=0
  add_dir "$dir"; cp "$apk" "$F/$name.apk"; add_file "$F/$name.apk" "$dir/$name.apk"
  aapt2 dump xmltree --file AndroidManifest.xml "$apk" >"$OUT/$name.manifest.txt"
  if grep -q 'extractNativeLibs(0x010104ea)=false' "$OUT/$name.manifest.txt"; then return 0; fi
  unzip -Z1 "$apk" >"$OUT/$name.list"
  mkdir -p "$F/$name.lib"
  while IFS= read -r lib; do
    [[ "$lib" =~ ^lib/arm64-v8a/[A-Za-z0-9._+-]+\.so$ ]] || die "unexpected library path $lib in $name"
    [ $n -gt 0 ] || { add_dir "$dir/lib"; add_dir "$dir/lib/arm64"; }
    unzip -p "$apk" "$lib" >"$F/$name.lib/${lib##*/}"
    add_file "$F/$name.lib/${lib##*/}" "$dir/lib/arm64/${lib##*/}"; n=$((n + 1))
  done < <(grep '^lib/arm64-v8a/' "$OUT/$name.list" || true)
  echo "$name: $n native libraries unpacked" | tee -a "$OUT/report.txt"
}
for p in /system/priv-app/GmsCore /system/priv-app/Phonesky /system/app/AuroraStore; do ! in_gsi "$p" || die "the GSI already has $p"; done
app "$GMS" /system/priv-app/GmsCore GmsCore
app "$VENDING" /system/priv-app/Phonesky Phonesky
app "$AURORA" /system/app/AuroraStore AuroraStore
add_file "$HERE/privapp-permissions-microg.xml" /system/etc/permissions/privapp-permissions-microg.xml
add_file "$HERE/default-permissions-microg.xml" /system/etc/default-permissions/default-permissions-microg.xml
add_file "$HERE/sysconfig-microg.xml" /system/etc/sysconfig/microg.xml
add --grow-mb 640
rm -rf "$OUT/smali"
echo "microg: $(grep -c -- '^--' "$ARGS") build arguments"
