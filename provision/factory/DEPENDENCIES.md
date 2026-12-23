# DEPENDENCIES: image factory (provision/factory)

Host: the lab box (Arch Linux, x86_64). Versions are the ones the factory was tested with on
2026-12-18. Debian/Ubuntu names are best-effort equivalents and have not been tested.

## 1. Packages

| Tool(s) | Used for | Arch package (tested) | Debian/Ubuntu |
|---|---|---|---|
| `lpmake`, `lpdump`, `lpunpack` | super.img build and validation | `android-tools` 37.0.0 | `android-sdk-libsparse-utils` does not ship them; use AOSP `otatools` or build `android-tools` |
| `avbtool` (Python) | vbmeta parsing and per-descriptor AVB verification (imported as a module by `lib/factory.py`) | `android-tools` 37.0.0 | `avbtool` (from `android-sdk-*`/otatools) |
| `img2simg`, `simg2img` | sparse images | `android-tools` | `android-sdk-libsparse-utils` |
| `debugfs`, `e2fsck`, `resize2fs`, `tune2fs`, `dumpe2fs` | system.img (ext4) editing and checks | `e2fsprogs` 1.47.4 | `e2fsprogs` |
| `dump.erofs`, `fsck.erofs` | reading the stock EROFS vendor (SELinux policy, build.prop, fstab) | `erofs-utils` 1.9.4 | `erofs-utils` |
| `xmllint` | apns-conf.xml and default-permissions XML checks | `libxml2` 2.15 | `libxml2-utils` |
| `python3` (stdlib only, run with `-I`) | all helpers | `python` 3.14 | `python3` |
| `lz4` | init_boot ramdisk (lz4 legacy) for the Magisk check | `lz4` | `lz4` |
| `unzip` | `--gsi-zip` | `unzip` | `unzip` |
| `flock`, `column` | locking, report formatting | `util-linux` 2.42 | `util-linux`, `bsdextrautils` |
| `file` | ELF class checks of the POS binaries | `file` | `file` |
| `aapt` | app package-name check | `android-sdk-build-tools` r37 (AUR) | `aapt` |
| `apksigner` (+ a Java runtime) | APK verification and its signing certificate (DER) for the `posclient` `<signer>` in `plat_mac_permissions.xml` | `android-sdk-build-tools` r37 + `jre-openjdk` | `apksigner` + `default-jre-headless` |
| `gcc`, `pcre2` | building AOSP `check_seapp` (`third_party/check_seapp/check_seapp.c`) on every policy verification | `gcc`, `pcre2` | `gcc`, `libpcre2-dev` |
| `sha256sum`, `cmp`, `truncate`, `cp --sparse` | everything | `coreutils`, `diffutils` | same |
| `curl` | not used by the build; only to re-download the GSI | `curl` | `curl` |

## 2. SELinux tooling (built from source; not packaged)

`lib/verify_policy.sh` uses tools that `setup/build_selinux.sh` builds into `$TOTAL3_CACHE/selinux` (override with `SELINUX_TOOLS=` and
`SEINFO=`):

- **SELinux userspace 3.8.1** (`$TOTAL3_CACHE/selinux/`; built by `setup/build_selinux.sh` from the pinned 3.8.1 release tarballs):
  `secilc` (the same CIL compiler init runs; flags `-m -M true -G -N -c 30`), `chkcon`,
  `sepol_check_access` (TE + MLS constraint check), all from `libsepol/utils` and `secilc/`.
- **`sepol_compute_create`**: a small libsepol program
  (`setup/selinux/sepol_compute_create.c`) that computes the exec
  transition exactly as `security_compute_create()` does for init.
- **`check_seapp`**: AOSP `system/sepolicy/tools/check_seapp.c` (android15-qpr2-release), compiled
  by `lib/verify_policy.sh` against the static `libsepol.a` of the tree above (`-DLINK_SEPOL_STATIC`),
  so it validates seapp selectors/domains/types against the compiled policy. libselinux's runtime
  rules (a `name=` entry needs a specific non-`default` seinfo; no duplicated entries; key syntax) are
  emulated separately in `verify_policy.sh`, because `check_seapp` does not enforce them.
- **setools 4.6.0** in a venv (`$TOTAL3_CACHE/setools-venv/`): `seinfo --permissive`
  (and `sesearch` for manual inspection).
- Debian alternative: `secilc`, `checkpolicy`, `setools` packages exist, but `chkcon`,
  `sepol_check_access` and `sepol_compute_create` must still be built from libsepol 3.8 sources.

## 3. GSI (input, not redistributed)

Official Google AOSP 15 GSI, the same image for both profiles:

| Item | Value |
|---|---|
| Release page | https://developer.android.com/topic/generic-system-image/releases (Android 15, `BP1A.250405.005.C1`, ARM64) |
| Download | https://dl.google.com/developers/android/vic/images/gsi/aosp_arm64-exp-BP1A.250405.005.C1-13151952-61d23231.zip |
| zip size | 888 211 669 bytes |
| zip sha256 | `61d232315ad773bd4820c76c175efe6a61cd8a9a257508db588032be213e15f7` |
| `system.img` (inside) | 1 899 589 632 bytes, sha256 `27321f9655530f014c884a690f49a53e6f3beeda71f4f27cbc141b17a8e86954` |
| fingerprint | `Android/aosp_arm64/generic_arm64:15/BP1A.250405.005.C1/13151952:user/release-keys` (`ro.build.type=user`, `ro.debuggable=0`, SPL 2025-04-05) |
| local copy | `setup/fetch.py` downloads and checks it, then extracts `$TOTAL3_CACHE/gsi/system.img` (sha256 checked too) |

```sh
curl -fLo aosp15_arm64.zip https://dl.google.com/developers/android/vic/images/gsi/aosp_arm64-exp-BP1A.250405.005.C1-13151952-61d23231.zip
echo "61d232315ad773bd4820c76c175efe6a61cd8a9a257508db588032be213e15f7  aosp15_arm64.zip" | sha256sum -c
```
`build_artifacts.sh --gsi-zip aosp15_arm64.zip` extracts `system.img` itself.

There is **no official AOSP 15 userdebug arm64 GSI** (checked 2026-12-18: ci.android.com has no
`aosp-android15-gsi` branch; the release page and DSU list are `user` only). The lab profile therefore
applies a small debug overlay to this same `user` GSI (see section 6).

## 4. Other inputs

| Input | Where it comes from | sha256 (reviewed) |
|---|---|---|
| compat CIL parts | `sources/sepol/{mtk_gsi_compat.cil,compat_file_contexts,compat_service_contexts}` (repo) | mtk_gsi_compat `f93f69b9…6d96` |
| posrelay | `sources/posrelay/` (repo): `out/posrelay` built by setup, plus `etc/posrelay.rc`, `etc/posrelay.allow`, `sepolicy/{202404.compat.cil,file_contexts,seapp_contexts}` | posrelay `c877568c…a086`, compat `e6aaea2a…eb4a`, rc `f25748fc…65f`, allow `c064c07d…965f` |
| POS daemon (OEM, 32-bit ARM) | **the unit's own stock system image**: `extract_unit_parts.sh` copies `/system/bin/xc-posild` and `/system/lib/{lib-xc-libposil.so,lib-xc-posil.so}` out of the backup's `system_<slot>`, only if that image verified against the unit's vbmeta | recorded in `unit/oem/SHA256SUMS` and `artifacts/inputs.tsv` |
| POS Test app | `sources/app/out/app.apk`, built and signed by setup (`--app` overrides) | the reviewed v2 `09a407e0…a999`; any other build is logged as a NOTE |
| unit backup | any directory in the `../BACKUP_FORMAT.md` format (`./kit backup` writes one) | - |

A different sha256 is logged as a NOTE in `build.log` and every input sha256 is recorded in
`artifacts/inputs.tsv`.

Only with `--microg` (fetched by `setup/fetch.py --microg` into `$TOTAL3_CACHE/microg/`; here a different sha256
**stops** the build):

| Input | Version | Signer checked |
|---|---|---|
| microG Services, Companion | 0.3.19.252432, 0.3.19.52225 | microG project `9bd06727…` |
| Aurora Store | 4.8.4 (F-Droid build) | F-Droid `5c83c767…` |
| smali, baksmali | 3.0.10 | - |
| `services.jar`, `framework-res.apk` | from the GSI | `services.jar` pinned in `microg/patch_services.py` |

## 5. Only when rebuilding components

| Component | Needs |
|---|---|
| `su` (lab profile; built every lab run by `lib/build_su.sh`) | **Android NDK r27c** (27.2.12479018) in `$TOTAL3_CACHE/android-ndk-r27c`, fetched by setup (override `NDK=`). Source: `third_party/su/su.cpp`, unmodified AOSP `system/extras/su/su.cpp` (android15-qpr2-release, sha256 `f82a9b9a…07d8`); output is byte-reproducible. |
| posrelay | NDK r27c (`sources/posrelay/build.sh`, run by `setup/build_sources.sh`; byte-reproducible: `8cd54bdc…`; before K44 `c877568c…`). Not rebuilt by the factory. |
| app v2 | JDK 17+ (`java-runtime-common` / `jdk17-openjdk`; Debian `openjdk-17-jdk`), Android SDK `android-30` platform + build-tools 37.0.0 (fetched by setup), signed with this machine's key (`sources/app/build.sh`, run by `setup/build_sources.sh`). Not rebuilt by the factory. |
| tests of `su` on the host | `qemu-user` (`qemu-aarch64`), optional |

## 6. Profiles

- **clean**: GSI + compat policy + POS floor (xc-posild, both libs, rc) + posrelay + app v2 with
  default permissions + APN fix + front-display control for the app (`/sys/class/sublcm/{screen_on,brightness}`
  labelled `sysfs_sublcm_ctl`, writable only by `pos_client_app`; `clip_frontdisplay.rc` chmods them 0666).
  No root, adb disabled by default (stock `user` behaviour).
- **RenderEngine fix (both profiles, always):** the vendor `build.prop` forces
  `debug.renderengine.backend=skiagl`, under which the GSI's SurfaceFlinger crashes on screen captures.
  `/system/product/etc/build.prop` sets `skiaglthreaded` (product props load after vendor props and
  win), with `/system/etc/init/clip_renderengine.rc` (`on early-init setprop`) as a fallback.
- **UI workarounds (superseded stopgaps, OFF by default; `--ui-workarounds` adds them):** 3-button navigation forced
  through `/system/product/overlay/config/config.xml` (immutable navbar overlays, so gesture-nav region
  sampling never runs), and `/system/etc/init/clip_ui_workarounds.rc` +
  `/system/etc/clip_ui_workarounds.sh` (oneshot, uid shell, `u:r:shell:s0`) setting
  window/transition/animator animation scales to 0 after every boot. No policy change is needed.
- **microG (either profile, OFF by default; `--microg` adds it):** `microg/prepare_microg.sh` patches
  `services.jar`, removes its stale compiled files, and adds microG, Aurora Store and their permission files.
  No SELinux rules change: the GSI already gives microG's package name the `gmscore_app` domain.
- **lab**: clean plus a debug overlay, each item listed in `artifacts.manifest`:
  `/system/build.prop` `ro.debuggable=1` (only that line; `ro.build.type` stays `user`, `ro.secure=1`,
  `ro.adb.secure=1`), `/system/xbin/su` (04750 root:shell, `su_exec`), `lab_debug.cil` appended to
  `mapping/202404.compat.cil` (permissive `su`, shell→su transition, adbd→su dyntransition, and every
  AOSP android15-qpr2 `userdebug_or_eng()` rule whose target is `su`, so enforcing services accept
  fds/sockets/pipes/binder from a root shell),
  `/system/etc/init/lab_adb.rc` + `/system/etc/lab/adb_keys` (pre-authorised host key,
  `persist.sys.usb.config=adb`).
  **Security:** a lab image gives full root to anyone with adb access (and `su` can
  `setenforce 0`). Never use lab images in production or on a unit that leaves the lab.
