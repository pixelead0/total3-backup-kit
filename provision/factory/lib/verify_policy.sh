#!/usr/bin/env bash
# verify_policy.sh - compile and check the SELinux policy of a built system image exactly the way
# Android 15 init does (system/core/init/selinux.cpp, android15-qpr2-release, ReadPolicy/
# OpenSplitPolicy), against the unit's OWN vendor image. Read-only on its inputs.
#
# Usage: verify_policy.sh --system SYSTEM.img --vendor VENDOR.img --profile clean|lab --out DIR
#                         [--apk-cert HEXFILE]   (hex DER of com.clip.postest's signing certificate)
#
# init's command line (order matters):
#   secilc /system/etc/selinux/plat_sepolicy.cil -m -M true -G -N -c 30
#          /system/etc/selinux/mapping/<V>.cil -o <out> -f /sys/fs/selinux/null
#          [mapping/<V>.compat.cil] [system_ext_sepolicy.cil] [system_ext mapping/<V>.cil]
#          [system_ext mapping/<V>.compat.cil] [product_sepolicy.cil] [product mapping/<V>.cil]
#          /vendor/etc/selinux/plat_pub_versioned.cil /vendor/etc/selinux/vendor_sepolicy.cil
#          [/odm/etc/selinux/odm_sepolicy.cil] [plat_sepolicy_genfs_<ver>.cil]
#   V = /vendor/etc/selinux/plat_sepolicy_vers.txt. On the GSI /system_ext and /product are
#   /system/system_ext and /system/product (the GSI's skip_mount.cfg skips the OEM partitions).
#   The genfs file depends on the vendor's genfs labels version; both "without" and "with every
#   plat_sepolicy_genfs_*.cil present" are compiled and must pass.
# Exit 0 only if every check passes. Report: DIR/policy_report.txt
set -euo pipefail
export LC_ALL=C
SYS=""; VEN=""; PROFILE=""; OUT=""; APKCERT=""
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
TB=${SELINUX_TOOLS:-${TOTAL3_CACHE:-$HOME/.cache/total3}/selinux/bin}          # built by setup/build_selinux.sh
SEINFO=${SEINFO:-${TOTAL3_CACHE:-$HOME/.cache/total3}/setools-venv/bin/seinfo}
while [ $# -gt 0 ]; do case "$1" in
  --system) SYS=$2; shift 2;; --vendor) VEN=$2; shift 2;; --profile) PROFILE=$2; shift 2;;
  --out) OUT=$2; shift 2;; --apk-cert) APKCERT=$2; shift 2;; *) echo "bad arg $1" >&2; exit 2;; esac; done
[ -f "$SYS" ] && [ -f "$VEN" ] && [ -n "$OUT" ] || { echo "usage: $0 --system IMG --vendor IMG --profile clean|lab --out DIR" >&2; exit 2; }
case "$PROFILE" in clean|lab) ;; *) echo "bad --profile" >&2; exit 2;; esac
for t in secilc chkcon sepol_check_access sepol_compute_create; do [ -x "$TB/$t" ] || { echo "missing $TB/$t" >&2; exit 2; }; done
mkdir -p "$OUT"; rm -rf "$OUT/fs"; mkdir -p "$OUT/fs/system" "$OUT/fs/vendor"
R=$OUT/policy_report.txt; : >"$R"
FAIL=0
say()  { echo "$*" | tee -a "$R"; }
pass() { say "PASS $*"; }
bad()  { say "FAIL $*"; FAIL=1; }

# ---------------------------------------------------------------- extract (read-only)
say "== inputs"
say "system $SYS sha256=$(sha256sum "$SYS" | cut -c1-16)…"
say "vendor $VEN sha256=$(sha256sum "$VEN" | cut -c1-16)…"
for d in /system/etc/selinux /system/system_ext/etc/selinux /system/product/etc/selinux; do
  mkdir -p "$OUT/fs/system${d%/*}"
  debugfs -R "rdump $d $OUT/fs/system${d%/*}" "$SYS" >/dev/null 2>&1 || true
done
E=$OUT/fs/system/system/etc/selinux; SE=$OUT/fs/system/system/system_ext/etc/selinux; PE=$OUT/fs/system/system/product/etc/selinux
[ -f "$E/plat_sepolicy.cil" ] || { bad "could not extract /system/etc/selinux from $SYS"; exit 1; }
# vendor: EROFS (stock) or ext4
VS=$OUT/fs/vendor/etc/selinux; mkdir -p "$VS"
vendor_cat() {  # vendor_cat /path/in/vendor DEST
  if dump.erofs --path=/ "$VEN" >/dev/null 2>&1; then dump.erofs --cat --path="$1" "$VEN" >"$2" 2>/dev/null
  else debugfs -R "cat $1" "$VEN" >"$2" 2>/dev/null; fi
  [ -s "$2" ] || { rm -f "$2"; return 1; }
}
vendor_ls() {
  # regular files only: dump.erofs listing rows are "NID TYPE NAME" (TYPE 1 = regular file)
  if dump.erofs --path=/ "$VEN" >/dev/null 2>&1; then dump.erofs --ls --path="$1" "$VEN" 2>/dev/null | awk 'NF==3 && $1 ~ /^[0-9]+$/ && $2 == "1" {print $3}'
  else debugfs -R "ls -p $1" "$VEN" 2>/dev/null | awk -F/ 'NF>5 && $3 ~ /^10/ {print $6}'; fi
}
for f in $(vendor_ls /etc/selinux); do case "$f" in .|..|*/*) ;; *) vendor_cat "/etc/selinux/$f" "$VS/$f" || true;; esac; done
for f in plat_pub_versioned.cil vendor_sepolicy.cil plat_sepolicy_vers.txt; do
  [ -s "$VS/$f" ] || { bad "vendor image lacks /etc/selinux/$f"; exit 1; }
done
ODM=""
if vendor_cat /odm/etc/selinux/odm_sepolicy.cil "$OUT/fs/vendor/odm_sepolicy.cil"; then ODM=$OUT/fs/vendor/odm_sepolicy.cil; fi
vendor_cat /build.prop "$OUT/fs/vendor/build.prop" || true
V=$(tr -d ' \n' <"$VS/plat_sepolicy_vers.txt")
say "vendor plat_sepolicy_vers=$V  odm_sepolicy.cil=${ODM:+present}${ODM:-absent}"
say "vendor genfs props: $(grep -E '^ro\.board\.(genfs|api_level|first_api_level)' "$OUT/fs/vendor/build.prop" 2>/dev/null | tr '\n' ' ')"

# ---------------------------------------------------------------- precompiled policy must NOT match
# init uses /vendor/etc/selinux/precompiled_sepolicy (ignoring every system-side file, including our
# compat cil) iff all of these hashes are equal. They must differ, or our policy is never loaded.
say "== precompiled_sepolicy bypass check"
same=1
for pair in "$E/plat_sepolicy_and_mapping.sha256:$VS/precompiled_sepolicy.plat_sepolicy_and_mapping.sha256" \
            "$SE/system_ext_sepolicy_and_mapping.sha256:$VS/precompiled_sepolicy.system_ext_sepolicy_and_mapping.sha256" \
            "$PE/product_sepolicy_and_mapping.sha256:$VS/precompiled_sepolicy.product_sepolicy_and_mapping.sha256"; do
  a=${pair%%:*}; b=${pair#*:}
  if [ -f "$a" ] && [ -f "$b" ]; then
    [ "$(head -1 "$a")" = "$(head -1 "$b")" ] || same=0
    say "  $(basename "$a"): system $(head -c 16 "$a")… vendor $(head -c 16 "$b")…"
  elif [ -f "$a" ] || [ -f "$b" ]; then
    same=0; say "  $(basename "$a"): present on one side only (init falls back to compiling)"
  fi
done
[ "$same" = 0 ] && pass "system/vendor policy hashes differ: init compiles the split policy (our compat cil is used)" \
                || bad "hashes all match: init would load the vendor precompiled policy and ignore 202404.compat.cil"

# ---------------------------------------------------------------- compile like init
say "== secilc (as init: -m -M true -G -N -c 30, vendor mapping version $V)"
compile() {  # compile OUT [genfs]
  local o=$1 g=${2:-}
  local args=("$E/plat_sepolicy.cil" -m -M true -G -N -c 30 "$E/mapping/$V.cil" -o "$o" -f /dev/null)
  [ -f "$E/mapping/$V.compat.cil" ] && args+=("$E/mapping/$V.compat.cil")
  [ -f "$SE/system_ext_sepolicy.cil" ] && args+=("$SE/system_ext_sepolicy.cil")
  [ -f "$SE/mapping/$V.cil" ] && args+=("$SE/mapping/$V.cil")
  [ -f "$SE/mapping/$V.compat.cil" ] && args+=("$SE/mapping/$V.compat.cil")
  [ -f "$PE/product_sepolicy.cil" ] && args+=("$PE/product_sepolicy.cil")
  [ -f "$PE/mapping/$V.cil" ] && args+=("$PE/mapping/$V.cil")
  args+=("$VS/plat_pub_versioned.cil" "$VS/vendor_sepolicy.cil")
  [ -n "$ODM" ] && args+=("$ODM")
  [ -n "$g" ] && args+=("$g")
  echo "+ secilc ${args[*]}" >>"$OUT/compile_commands.log"
  "$TB/secilc" "${args[@]}" >"$o.log" 2>&1
}
: >"$OUT/compile_commands.log"
[ -f "$E/mapping/$V.compat.cil" ] && say "  compat cil: /system/etc/selinux/mapping/$V.compat.cil ($(wc -c <"$E/mapping/$V.compat.cil") bytes, sha256 $(sha256sum "$E/mapping/$V.compat.cil" | cut -c1-16)…)" \
                                  || bad "no mapping/$V.compat.cil in the image"
POL=$OUT/sepolicy
if compile "$POL"; then pass "compile (no genfs file): $(stat -c %s "$POL") bytes"; else bad "compile failed: $(tail -3 "$POL.log" | tr '\n' ' ')"; fi
for g in "$E"/plat_sepolicy_genfs_*.cil; do
  [ -f "$g" ] || continue
  if compile "$OUT/sepolicy.$(basename "$g" .cil)" "$g"; then pass "compile (+ $(basename "$g"))"; else bad "compile with $(basename "$g") failed"; fi
done
[ -f "$POL" ] || { say "RESULT: FAIL (no policy)"; exit 1; }

# ---------------------------------------------------------------- contexts
say "== required contexts (chkcon)"
CTX=(u:r:init:s0 u:r:xc-posild:s0 u:r:posrelay:s0 u:r:pos_client_app:s0 u:r:pos_client_app:s0:c149,c256,c512,c768
     u:r:mtk_hal_light:s0 u:r:hal_health_default:s0 u:r:hal_gnss_default:s0
     u:object_r:xc-posild_exec:s0 u:object_r:posrelay_exec:s0 u:object_r:posrelay_socket:s0
     u:object_r:posild_socket:s0 u:object_r:ttyS_device:s0 u:object_r:sublcm_device:s0
     u:object_r:sysfs_pos_nfc_mode:s0 u:object_r:sysfs_sp_pay_wakeup:s0 u:object_r:system_lib_file:s0
     u:object_r:sysfs_sublcm_ctl:s0
     u:object_r:mtk_hal_light_exec:s0 u:object_r:hal_gnss_default_exec:s0)
[ "$PROFILE" = lab ] && CTX+=(u:r:su:s0 u:object_r:su_exec:s0 u:object_r:adb_keys_file:s0)
for c in "${CTX[@]}"; do
  if "$TB/chkcon" "$POL" "$c" 2>&1 | grep -q 'is valid$'; then pass "context $c"; else bad "context $c is not valid"; fi
done

say "== every label in the image's plat_* contexts files and the vendor's contexts files"
python3 -I - "$TB/chkcon" "$POL" "$E" "$VS" >"$OUT/label_check.txt" <<'PY' || true
import os, re, subprocess, sys
chk, pol, E, VS = sys.argv[1:5]
rx = re.compile(r'^u:(object_r|r):[A-Za-z0-9_.-]+:s0(:c[0-9]+(,c[0-9]+)*)?$')
files = {'plat_file_contexts': 'last', 'plat_service_contexts': 1, 'plat_property_contexts': 1,
         'plat_hwservice_contexts': 1, 'plat_seapp_contexts': 'seapp'}
vfiles = {'vendor_file_contexts': 'last', 'vendor_property_contexts': 1, 'vndservice_contexts': 1,
          'vendor_service_contexts': 1, 'vendor_hwservice_contexts': 1, 'vendor_seapp_contexts': 'seapp'}
labels = {}
def collect(path, field, origin):
    if not os.path.exists(path): return
    for n, line in enumerate(open(path, encoding='utf-8', errors='replace'), 1):
        s = line.strip()
        if not s or s.startswith('#'): continue
        f = s.split()
        if field == 'seapp':
            kv = dict(x.split('=', 1) for x in f if '=' in x)
            for k in ('domain', 'type'):
                if k in kv:
                    lab = 'u:r:%s:s0' % kv[k] if k == 'domain' else 'u:object_r:%s:s0' % kv[k]
                    labels.setdefault(lab, set()).add(origin)
            continue
        lab = f[-1] if field == 'last' else (f[field] if len(f) > field else None)
        if lab and lab != '<<none>>' and rx.match(lab): labels.setdefault(lab, set()).add(origin)
for k, v in files.items(): collect(os.path.join(E, k), v, 'plat')
for k, v in vfiles.items(): collect(os.path.join(VS, k), v, 'vendor')
bad_plat = bad_vendor = 0
for lab in sorted(labels):
    out = subprocess.run([chk, pol, lab], capture_output=True, text=True).stdout.strip().splitlines()
    ok = bool(out) and out[-1].endswith('is valid')
    if not ok:
        if 'plat' in labels[lab]: bad_plat += 1
        else: bad_vendor += 1
        print('INVALID %s (%s)' % (lab, ','.join(sorted(labels[lab]))))
print('checked %d unique labels: %d invalid in plat files, %d invalid only in vendor files' % (len(labels), bad_plat, bad_vendor))
sys.exit(1 if bad_plat else 0)
PY
summary=$(tail -1 "$OUT/label_check.txt")
if grep -q ' 0 invalid in plat files' <<<"$summary"; then pass "labels: $summary"; else bad "labels: $summary (see label_check.txt)"; fi
grep -q 'invalid only in vendor files' <<<"$summary" && ! grep -q ', 0 invalid only in vendor' <<<"$summary" && \
  say "NOTE vendor-only invalid labels are pre-existing (the OEM vendor booted with them on flash 1); listed in label_check.txt"

# ---------------------------------------------------------------- transitions (as init computes them)
say "== exec transitions (sepol_compute_create, like init before exec)"
trans() {  # src exec expected
  local got; got=$({ "$TB/sepol_compute_create" "$POL" "$1" "$2" process 2>&1 || true; } | tail -1)
  if [ "$got" = "$3" ]; then pass "$1 x $2 -> $got"; else bad "$1 x $2 -> '$got' (want $3)"; fi
}
trans u:r:init:s0 u:object_r:xc-posild_exec:s0 u:r:xc-posild:s0
trans u:r:init:s0 u:object_r:posrelay_exec:s0 u:r:posrelay:s0
trans u:r:init:s0 u:object_r:mtk_hal_light_exec:s0 u:r:mtk_hal_light:s0
trans u:r:init:s0 u:object_r:hal_health_default_exec:s0 u:r:hal_health_default:s0
trans u:r:init:s0 u:object_r:hal_gnss_default_exec:s0 u:r:hal_gnss_default:s0
if [ "$PROFILE" = lab ]; then trans u:r:shell:s0 u:object_r:su_exec:s0 u:r:su:s0
else
  got=$({ "$TB/sepol_compute_create" "$POL" u:r:shell:s0 u:object_r:su_exec:s0 process 2>&1 || true; } | tail -1)
  [ "$got" = u:r:shell:s0 ] && pass "clean: shell x su_exec stays u:r:shell:s0 (no su transition)" || bad "clean: shell x su_exec -> $got"
fi

# ---------------------------------------------------------------- access (TE + MLS)
say "== access checks (sepol_check_access, TE + MLS; apps at s0:c149,c256,c512,c768)"
APP=u:r:pos_client_app:s0:c149,c256,c512,c768
UAPP=u:r:untrusted_app_29:s0:c149,c256,c512,c768
acc() {  # want(allowed|denied) scon tcon class perms
  local out; out=$({ "$TB/sepol_check_access" "$POL" "$2" "$3" "$4" "$5" 2>&1 || true; } | tail -1)
  case "$1:$out" in
    allowed:*" allowed") pass "allowed $2 -> $3 $4 {$5}";;
    denied:*denied*) pass "denied  $2 -> $3 $4 {$5}";;
    *) bad "want $1: $2 -> $3 $4 {$5}: $out";;
  esac
}
acc allowed u:r:init:s0 u:object_r:sysfs_sp_pay_wakeup:s0 file write,open
acc allowed u:r:init:s0 u:object_r:posild_socket:s0 sock_file create,setattr,getattr
acc allowed u:r:init:s0 u:object_r:posrelay_socket:s0 sock_file create,setattr,getattr
acc allowed u:r:xc-posild:s0 u:object_r:ttyS_device:s0 chr_file read,write,ioctl,open,getattr
acc allowed u:r:xc-posild:s0 u:object_r:sysfs:s0 file write,open
acc allowed u:r:xc-posild:s0 u:object_r:system_prop:s0 property_service set
acc allowed u:r:posrelay:s0 u:object_r:posild_socket:s0 sock_file write
acc allowed u:r:posrelay:s0 u:r:xc-posild:s0 unix_stream_socket connectto
acc allowed u:r:posrelay:s0 u:object_r:sysfs_pos_nfc_mode:s0 file write,open
acc allowed u:r:posrelay:s0 u:object_r:packages_list_file:s0 file read,open
acc allowed "$APP" u:object_r:posrelay_socket:s0 sock_file write
acc allowed "$APP" u:r:posrelay:s0 unix_stream_socket connectto
acc allowed "$APP" u:object_r:sublcm_device:s0 chr_file open,read,write
acc allowed "$APP" u:object_r:sysfs_sublcm_ctl:s0 file open,read,write,getattr
acc allowed u:r:vendor_init:s0 u:object_r:sysfs_sublcm_ctl:s0 file getattr,setattr
acc allowed u:r:init:s0 u:object_r:sysfs_sublcm_ctl:s0 file getattr,setattr
acc allowed u:r:zygote:s0 "$APP" process dyntransition
acc denied  "$APP" u:r:xc-posild:s0 unix_stream_socket connectto
acc denied  "$APP" u:object_r:posild_socket:s0 sock_file write
# ordinary apps: the POS hardware is open to all of them on lab images (K44), closed on clean ones
for d in untrusted_app untrusted_app_32 untrusted_app_30 untrusted_app_29 untrusted_app_27 untrusted_app_25; do
  ua=u:r:$d:s0:c149,c256,c512,c768; w=denied; [ "$PROFILE" = lab ] && w=allowed
  acc $w "$ua" u:object_r:posrelay_socket:s0 sock_file write
  acc $w "$ua" u:r:posrelay:s0 unix_stream_socket connectto
  acc $w "$ua" u:object_r:sublcm_device:s0 chr_file open,read,write
  acc $w "$ua" u:object_r:sysfs_sublcm_ctl:s0 file open,read,write
  acc denied "$ua" u:object_r:posild_socket:s0 sock_file write
  acc denied "$ua" u:r:xc-posild:s0 unix_stream_socket connectto
done
acc denied  u:r:system_app:s0 u:r:posrelay:s0 unix_stream_socket connectto
# clip_ui_workarounds.rc: init starts /system/bin/sh as u:r:shell:s0, which runs `settings put global`
acc allowed u:r:init:s0 u:r:shell:s0 process transition
acc allowed u:r:shell:s0 u:object_r:shell_exec:s0 file entrypoint
acc allowed u:r:shell:s0 u:object_r:system_file:s0 file read,open,execute,getattr
acc allowed u:r:shell:s0 u:r:servicemanager:s0 binder call
acc allowed u:r:shell:s0 u:object_r:settings_service:s0 service_manager find
acc allowed u:r:shell:s0 u:r:system_server:s0 binder call,transfer
if [ "$PROFILE" = lab ]; then
  acc allowed u:r:adbd:s0 u:r:adbd:s0 process setcurrent
  acc allowed u:r:adbd:s0 u:r:su:s0 process dyntransition
  acc allowed u:r:shell:s0 u:object_r:su_exec:s0 file execute,open,read
  acc allowed u:r:shell:s0 u:r:su:s0 process transition
  acc allowed u:r:su:s0 u:object_r:su_exec:s0 file entrypoint
  acc allowed u:r:init:s0 u:object_r:adb_keys_file:s0 dir search,write,add_name
  acc allowed u:r:init:s0 u:object_r:adb_keys_file:s0 file create,write,open,setattr,getattr
  acc allowed u:r:init:s0 u:object_r:system_file:s0 file read,open
  acc allowed u:r:adbd:s0 u:object_r:adb_keys_file:s0 file read,open
  # root shell (su) -> enforcing services: fds, sockets, pipes and binder callbacks toward su
  for t in system_server radio servicemanager platform_app untrusted_app_29:s0:c1,c256,c512,c768; do
    sc=u:r:$t; case "$t" in *:*) ;; *) sc=$sc:s0;; esac
    acc allowed "$sc" u:r:su:s0 fd use
    acc allowed "$sc" u:r:su:s0 unix_stream_socket read,write,getattr
    acc allowed "$sc" u:r:su:s0 fifo_file write,getattr
  done
  acc allowed u:r:system_server:s0 u:r:su:s0 binder call,transfer
  acc allowed u:r:system_server:s0 u:r:su:s0 fifo_file append
  acc allowed u:r:servicemanager:s0 u:r:su:s0 binder call,transfer
  acc denied  u:r:init:s0 u:r:su:s0 binder call
else
  acc denied  u:r:system_server:s0 u:r:su:s0 fd use
  acc denied  u:r:system_server:s0 u:r:su:s0 binder call
  acc denied  u:r:adbd:s0 u:r:su:s0 process dyntransition
  acc denied  u:r:shell:s0 u:object_r:su_exec:s0 file execute
fi

say "== factory genfscon labels present in the compiled policy (seinfo --genfscon)"
if [ -x "$SEINFO" ]; then
  "$SEINFO" "$POL" --genfscon >"$OUT/genfscon.txt" 2>&1 || true
  for pl in "/devices/platform/sp_pay/pay_wakeup sysfs_sp_pay_wakeup" \
            "/devices/platform/11007000.i2c/i2c-0/0-003c/omnivision_tcm.0/nfc_mode sysfs_pos_nfc_mode" \
            "/class/sublcm/screen_on sysfs_sublcm_ctl" "/class/sublcm/brightness sysfs_sublcm_ctl"; do
    set -- $pl
    if grep -E "genfscon sysfs $1 .*:$2:" "$OUT/genfscon.txt" >/dev/null; then pass "genfscon sysfs $1 -> $2"
    else bad "genfscon sysfs $1 -> $2 missing from the compiled policy"; fi
  done
fi

say "== permissive domains (seinfo --permissive)"
if [ -x "$SEINFO" ]; then
  # seinfo POLICY --permissive (the option takes an optional TYPE, so the policy must come first)
  perm=$({ "$SEINFO" "$POL" --permissive 2>&1 || echo "SEINFO_ERROR"; } | sed -n '/Permissive Types/,$p;/SEINFO_ERROR/p' | tail -n +2 | tr -s ' \n' ' ')
  "$SEINFO" "$POL" --permissive >/dev/null 2>&1 || bad "seinfo could not read the policy"
  say "  permissive types: ${perm:-<none>}"
  if [ "$PROFILE" = lab ]; then
    grep -qw su <<<"$perm" && pass "lab: su is permissive" || bad "lab: su is not permissive"
  fi
  others=$(tr ' ' '\n' <<<"$perm" | grep -v '^su$' | grep . | tr '\n' ' ' || true)
  [ -z "$others" ] && pass "no other permissive domains" \
                   || bad "unexpected permissive domains: $others"
else
  say "  seinfo not available: permissive check skipped"; FAIL=1
fi

say "== seapp_contexts + mac_permissions (libselinux runtime rules, checkseapp, signer)"
# libselinux (external/selinux libselinux/src/android/android_seapp.c, seapp_context_init) loads
# plat, system_ext, product, vendor and odm seapp_contexts; ONE invalid line makes it discard them all
# and every app/system_server setcontext fails. Emulate its parser exactly, then cross-check seinfo.
SEAPPS=("$E/plat_seapp_contexts" "$SE/system_ext_seapp_contexts" "$PE/product_seapp_contexts" "$VS/vendor_seapp_contexts")
MACS=("$E/plat_mac_permissions.xml" "$SE/system_ext_mac_permissions.xml" "$PE/product_mac_permissions.xml" "$VS/vendor_mac_permissions.xml")
if python3 -I - "${APKCERT:--}" "${SEAPPS[@]}" -- "${MACS[@]}" >"$OUT/seapp_check.txt" 2>&1 <<'PY'
import os, sys, xml.etree.ElementTree as ET
argv = sys.argv[1:]
certf = argv[0]; sep = argv.index('--')
seapps, macs = argv[1:sep], argv[sep + 1:]
BOOL = ('isSystemServer', 'isEphemeralApp', 'isPrivApp', 'fromRunAs', 'isIsolatedComputeApp',
        'isSdkSandboxAudit', 'isSdkSandboxNext')
STR = ('user', 'seinfo', 'name', 'domain', 'type', 'level')
errors, entries = [], []
for path in seapps:
    if not os.path.exists(path):
        continue
    for lineno, raw in enumerate(open(path, encoding='utf-8', errors='replace'), 1):
        p = raw.strip()
        if not p or p.startswith('#'):
            continue
        cur, bad = {}, None
        for tok in p.split():
            if '=' not in tok: bad = 'token without "=": %r' % tok; break
            k, v = tok.split('=', 1)
            kl = k.lower()
            key = next((x for x in BOOL + STR + ('levelFrom', 'minTargetSdkVersion') if x.lower() == kl), None)
            if key is None: bad = 'unknown key %r' % k; break
            if key in BOOL:
                if v.lower() not in ('true', 'false'): bad = '%s=%r is not true/false' % (k, v); break
                cur[key] = v.lower() == 'true'
            elif key == 'levelFrom':
                if 'levelFrom' in cur or v.lower() not in ('none', 'app', 'user', 'all'): bad = 'bad/duplicate levelFrom=%r' % v; break
                cur[key] = v.lower()
            elif key == 'minTargetSdkVersion':
                if not v.isdigit(): bad = 'bad minTargetSdkVersion=%r' % v; break
                cur[key] = int(v)
            else:
                if key in cur: bad = 'duplicate key %s' % k; break
                if key == 'seinfo' and ':' in v: bad = 'seinfo %r contains ":"' % v; break
                cur[key] = v
        if bad is None and not cur.get('isPrivApp') and 'name' in cur and cur.get('seinfo', 'default') == 'default':
            bad = 'No specific seinfo value specified with name="%s": insecure configuration!' % cur['name']
        if bad:
            errors.append('%s:%d: %s  [libselinux rejects the whole seapp set]' % (path, lineno, bad))
            continue
        entries.append((path, lineno, cur))
# duplicated entries (same input selectors), as libselinux checks after sorting
seen = {}
for path, lineno, c in entries:
    key = tuple((k, c.get(k)) for k in ('isSystemServer', 'isEphemeralApp', 'user', 'seinfo', 'name', 'isPrivApp',
                                        'minTargetSdkVersion', 'fromRunAs', 'isIsolatedComputeApp',
                                        'isSdkSandboxAudit', 'isSdkSandboxNext'))
    if key in seen:
        errors.append('%s:%d: duplicated entry (first at %s:%d)' % (path, lineno, *seen[key]))
    else:
        seen[key] = (path, lineno)
# seinfo values used must exist in a mac_permissions file
# seinfo values the framework assigns itself (no signer): ZygoteProcess app zygotes, WebViewZygote
defined = {'default', 'app_zygote', 'webview_zygote'}
signers = {}
for m in macs:
    if not os.path.exists(m) or os.path.getsize(m) == 0:
        continue
    root = ET.parse(m).getroot()
    for sg in root.findall('signer'):
        for si in sg.iter('seinfo'):
            defined.add(si.get('value'))
            signers.setdefault(si.get('value'), []).append(sg.get('signature', '').lower())
    for d in root.findall('default'):
        for si in d.iter('seinfo'): defined.add(si.get('value'))
used = sorted({c['seinfo'] for _, _, c in entries if 'seinfo' in c})
for u in used:
    if u not in defined:
        errors.append('seinfo %r is used in seapp_contexts but defined in no mac_permissions file' % u)
post = [(p, l, c) for p, l, c in entries if c.get('name') == 'com.clip.postest']
if len(post) != 1 or post[0][2].get('seinfo') != 'posclient' or post[0][2].get('domain') != 'pos_client_app':
    errors.append('expected exactly one com.clip.postest entry with seinfo=posclient domain=pos_client_app, got %r' % post)
if len(signers.get('posclient', [])) != 1:
    errors.append('seinfo posclient must have exactly one <signer>, got %d' % len(signers.get('posclient', [])))
elif certf != '-':
    want = open(certf).read().strip().lower()
    if signers['posclient'][0] != want:
        errors.append('posclient signer signature does not match the APK signing certificate')
    else:
        print('posclient signer == APK signing certificate (%d bytes DER)' % (len(want) // 2))
print('%d seapp entries parsed from %d files; seinfo used: %s; defined: %s' % (len(entries), sum(os.path.exists(p) for p in seapps), used, sorted(x for x in defined if x)))
for e in errors: print('ERROR ' + e)
sys.exit(1 if errors else 0)
PY
then pass "seapp/mac_permissions: $(grep -v '^ERROR' "$OUT/seapp_check.txt" | tr '\n' ' ')"
else bad "seapp/mac_permissions: $(grep '^ERROR' "$OUT/seapp_check.txt" | head -3 | tr '\n' ' ') (see seapp_check.txt)"; fi
# AOSP checkseapp (system/sepolicy/tools/check_seapp.c) built from source: selectors/types vs the policy
CS=$OUT/check_seapp; SELROOT=$(cd "$TB/.." && pwd)
if gcc -O2 -DPCRE2_CODE_UNIT_WIDTH=8 -DLINK_SEPOL_STATIC -I"$SELROOT/include" -o "$CS" \
     "$HERE/third_party/check_seapp/check_seapp.c" -L"$SELROOT/lib" -l:libsepol.a -lpcre2-8 >"$OUT/check_seapp.build.log" 2>&1; then
  for f in "${SEAPPS[@]}"; do
    [ -s "$f" ] || continue
    if "$CS" -p "$POL" -o "$OUT/checkseapp.$(basename "$f").out" "$f" >"$OUT/checkseapp.$(basename "$f").log" 2>&1 \
       && ! grep -q '^Error' "$OUT/checkseapp.$(basename "$f").log"; then pass "checkseapp $(basename "$f")"
    else bad "checkseapp $(basename "$f"): $(grep -m2 '^Error' "$OUT/checkseapp.$(basename "$f").log" | tr '\n' ' ')"; fi
  done
else bad "could not build check_seapp (see check_seapp.build.log)"; fi

[ $FAIL = 0 ] && say "RESULT: PASS" || say "RESULT: FAIL"
exit $FAIL
