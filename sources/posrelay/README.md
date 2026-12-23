# posrelay: relay between com.clip.postest and xc-posild (Clip Total 3 / K1352, AOSP 15 GSI)

`xc-posild` serves only peers whose uid is root, system or radio, and only one at a time
(`pos_re/POSIL_PROTOCOL_v2.md` §2). `posrelay` runs as uid `system` (started by init) and is
posild's only client. It exposes `/dev/socket/posrelay` to one allow-listed app. Everything
here was built and verified offline; nothing touched the device.

## Layout
| path | what |
|---|---|
| `src/posrelay.c` | the relay (C11, single-threaded `poll` loop, no threads) |
| `build.sh` | NDK r27c builds: `out/posrelay` (ship), `out/posrelay.unstripped`, `out/test/*` |
| `etc/posrelay.rc`, `etc/posrelay.allow` | init service, allow list |
| `sepolicy/posrelay.cil` | relay domain, socket, `sysfs_pos_nfc_mode` + genfscon |
| `sepolicy/pos_floor.cil` | xc-posild delta, `pos_client_app`, `sublcm_device` |
| `sepolicy/posrelay_untrusted_fallback.cil` | OPTIONAL: lets `untrusted_app_all` reach the socket |
| `sepolicy/202404.compat.cil` | **install file** = mtk_gsi_compat + pos_floor + posrelay (generated) |
| `sepolicy/202404.compat.with_untrusted_fallback.cil` | same + fallback (generated) |
| `sepolicy/system_ext_202404.compat.cil` | alternative layout B (generated) |
| `sepolicy/file_contexts`, `seapp_contexts`, `service_contexts`, `property_contexts` | context additions (the last two contain only comments: nothing is needed) |
| `sepolicy/mac_permissions_posclient.xml.txt` | optional seinfo hardening template |
| `verify/verify_sepolicy.sh` | SELinux verification -> `verify/out/verify_report.txt` |
| `test/run_tests.sh` | functional tests (fake posild) -> `test/out/{x86_64,qemu_aarch64}/` |

## Behaviour and decisions
* **Listening socket**: taken from init via `ANDROID_SOCKET_posrelay`. This is the same contract as
  libcutils `android_get_control_socket()`, which the NDK does not ship, so posrelay reimplements
  it. Fallback: posrelay binds `-s PATH` itself with mode 0666. The fallback is for tests: on the device
  `/dev/socket` is root 0755, so uid system cannot create the socket there, and the policy grants no
  `socket_device` write.
* **One client at a time.** posrelay accepts an extra client and closes it at once, with a
  `busy: rejecting ...` log line. It does not queue: the app sees EOF immediately instead of hanging.
* **Peer check** (SO_PEERCRED): uid 0 and 1000 are always allowed. Any other uid must exactly equal
  the uid (user 0) of a package named in `/system/etc/posrelay.allow`. posrelay resolves that uid from
  `/data/system/packages.list` again on every connect. A rejected peer never reaches posild. A line `*`
  admits every installed app (uid 10000-19999 found in `packages.list`): lab images only (K44).
* **posild connection**: a fresh one per client session. posild resends 4096 and then the current
  4097 on every accept. posrelay retries the connect at 250 ms, doubling up to 4 s, for as long as
  the client stays connected. When either side closes, posrelay closes the other and goes back to
  accept.
* **Framing**: `[BE32 len][Parcel]`. posrelay forwards whole frames only, byte for byte, in both
  directions. It never rewrites serials. Payloads may be 8..8192 bytes from the client and 4..8192
  bytes from posild (8192 is posild's own `record_stream` limit). Any other length is a protocol
  error that tears the session down. Memory is bounded: each queue is at most 32 KiB plus 2 frames,
  and posrelay stops reading from a side while the queue it feeds is above that.
* **SP_POWER (cmd 2)**: blocked only when `on == 0` (ints `[count, on, ...]`). A missing `on` counts
  as 0, because a short Parcel reads as 0. The client gets a synthetic reply with the same serial,
  shaped like the live void reply: `[0][serial][3 REQUEST_NOT_SUPPORTED][4][0][0][0][0]`. A count
  of 0 or less is forwarded, and posild rejects it itself.
* **PED deny-list** (on by default; `-P` turns it off, as the lab image does, K44): cmds 63, 86, 128-157, 241 and 65528-65535
  get the same synthetic error and are never forwarded. Note: 65530 (0xFFFA) is listed in
  POSIL_PROTOCOL_v2 §7 next to the PICC emulation commands. The app does not use it.
* **nfc_mode**: posrelay writes `1` to
  `/sys/devices/platform/11007000.i2c/i2c-0/0-003c/omnivision_tcm.0/nfc_mode` before forwarding
  PICCARD_OPEN (64). It writes `0` 50 ms after the reply to PICCARD_CLOSE (68), or 3 s after the
  close if no reply comes, and immediately at the end of any session. It never reads the node
  (reads return EIO live). All writes happen on the one event loop: an OPEN cancels a pending delayed
  0 before it writes 1, and the delayed 0 fires only while PICC is closed (tests T4e, T4g).
  * Why this node: the OEM `com.pos.service` picks the node by `persist.sys.tp_nfc_compatible`.
    Value 8 selects `TP_NFC_COMPATIBLE_2351`, and 2351 is this board (`preloader_r2351_kozen_b1_payclip`).
    Live OEM logcat from 2026-06-28 shows `EmvKernelHandle` writing exactly this path. The vendor
    `init.mt6768.rc` (on boot) chmods it to 0666.
  * `/sys/devices/platform/sp_pay/nfc_mode` (`sp_pay.ko`, vendor_boot ramdisk) is a panel-agnostic proxy.
    It runs `kstrtobool`; if `xc_lcm_info` is `xc_td4160` it calls `xc_set_nfc_mode_td4160()`, the
    function `td4160.ko` (owner of the omnivision node) exports. For `xc_ili9883c` it logs
    "ili9883c no NFC func ops". The OEM never writes it and no rc chmods it. To use it, run
    `posrelay -n /sys/devices/platform/sp_pay/nfc_mode` (both nodes are labelled).
* **SCREEN_STATE**: the app's cmd 4 passes through untouched. On every 4097 state 3 (READY),
  posrelay also sends `[1,1]` itself, as the OEM client did on READY; this cancels posild's ~30 s
  go-to-sleep. It never sends 0. `-W` disables this.
* **Client drop**: complete requests the client already sent are still forwarded. Readers it left
  open are closed with posrelay's own requests: PICC (64→68), MSR (33→34), ICC (97 or 100→99). The
  OEM did the same on binder death. posrelay waits up to 3 s for the replies, swallows them, writes
  nfc_mode 0, then closes posild. `-k` disables this.
* **Own requests** use serials `0x7F000000 + cmd`: 0x7F000004, 0x7F000022, 0x7F000044, 0x7F000063.
  Their replies are never forwarded. If the app uses a serial in 0x7F000000-0x7F00FFFF, posrelay logs a warning.
* **Logging**: liblog, tag `posrelay`. Add `-e` to copy to stderr and `-v` to log every frame. INFO
  lines cover accept/reject, the posild connect, the SP state, nfc_mode writes, blocks, and the
  session summary.

### App contract (app_v2) compliance
1. Socket: `/dev/socket/posrelay`, 0666 system:system, created by init. SELinux:
   `pos_client_app` gets sock_file write and connectto (MLS checked at s0:c149,c256,c512,c768).
   The untrusted_app fallback is optional (see below).
2. Frames pass byte-for-byte up to 8192 bytes. Serials are never rewritten. Replies to posrelay's
   own requests never reach the app (T15c; T8 drain).
3. Fresh posild connection per client, so 4096 and then the current 4097 arrive on every connection (T1, T7b).
4. Every unsolicited event is forwarded unchanged (posrelay filters nothing from posild to the app).
5. nfc_mode is 1 before 64 and 0 about 50 ms after the 68 reply. It is never read. SP_POWER on=0 is dropped with an error reply of the same serial.
6. On disconnect: nfc_mode goes to 0, and 68/34/99 are sent for readers left open (own serials, replies swallowed) before posild is closed.
7. SCREEN_STATE [1,1] passes through. posrelay never sends 0.
8. The app's commands 1, 2 (on), 4, 16, 33-35, 48-51, 64-68 and 96-100 are forwarded (only 2/on=0 and PED ids are intercepted).

### untrusted_app fallback: tradeoff
`posrelay_untrusted_fallback.cil` lets every `untrusted_app_NN` domain write the socket and connect
to posrelay. SELinux then no longer separates our app from other third-party apps. The only gate
left is posrelay's SO_PEERCRED + packages.list check, which is kernel-backed and cannot be spoofed.
But every app can then reach posrelay's accept/peer-check code and spam rejections into the log.
A rejected peer never reaches posild and cannot disturb an active session. The fallback does not
grant `/dev/xcspilcm`. A platform-signed app lands in `platform_app` (seinfo=platform outranks
name=), which neither variant covers.
Recommendation: ship the default (pos_client_app only), and use the fallback image only if
`ps -Z` shows the app outside `pos_client_app`.

## SELinux
* New types:
  * `posrelay`: domain, coredomain, mlstrustedsubject. Apps run at s0:cN, and the MLS
    constraint on connectto requires an mlstrusted end.
  * `posrelay_exec`: file_type, exec_type, system_file_type.
  * `posrelay_socket`: file_type, coredomain_socket, mlstrustedobject.
  * `sysfs_pos_nfc_mode`: fs_type, sysfs_type, plus genfscon for both nfc_mode paths. Today both
    are plain `sysfs`: no genfscon in GSI plat, plat genfs 202504 or the Kozen vendor policy.
  * `sublcm_device`: dev_type, mlstrustedobject. Applied to `/dev/xcspilcm` through `file_contexts`.
  * `pos_client_app`, `pos_client_app_userfaultfd`.
* `pos_client_app` carries every attribute and type-specific tmpfs/userfaultfd rule of
  untrusted_app_29, plus write/connectto on the relay and open/read/write/getattr on
  `sublcm_device`. It has no ioctl on the panel: the driver has no ioctl op. It also drops three
  legacy untrusted_app_29 extras (direct mdnsd, nlmsg_getneigh, apk_data_file watch). The plat
  neverallows exempt only the named untrusted_app_NN types, so carrying them added 5 new neverallow violations.
* xc-posild: every rule of `pos_re/sepolicy/xc-posild.cil` is already effective with
  GSI + vendor + mtk_gsi_compat, except `ttyS_device:chr_file getattr`. That rule is now in
  pos_floor.cil. The app never talks to posild, so the `pos_client_app -> posild` rules from
  `pos_re/sepolicy/pos_client_app.cil` are deliberately not carried over.
* Install: init passes exactly one `/system/etc/selinux/mapping/202404.compat.cil`. So
  `sepolicy/202404.compat.cil` (which already contains mtk_gsi_compat.cil) replaces
  `sepol/mtk_gsi_compat.cil` as `--compat-cil`. Layout B (system_ext compat) also compiles.

## Install manifest (system image)
| target | mode | uid:gid | label | source |
|---|---|---|---|---|
| `/system/bin/posrelay` | 0755 | 0:2000 | `u:object_r:posrelay_exec:s0` | `out/posrelay` |
| `/system/etc/init/posrelay.rc` | 0644 | 0:0 | `u:object_r:system_file:s0` | `etc/posrelay.rc` |
| `/system/etc/posrelay.allow` | 0644 | 0:0 | `u:object_r:system_file:s0` | `etc/posrelay.allow` |
| `/system/etc/selinux/mapping/202404.compat.cil` (new) | 0644 | 0:0 | `u:object_r:system_file:s0` (as mapping/202404.cil) | `sepolicy/202404.compat.cil` |
| `/system/etc/selinux/plat_file_contexts` (append) | keep | keep | keep | `sepol/compat_file_contexts` + `sepolicy/file_contexts` |
| `/system/etc/selinux/plat_seapp_contexts` (append) | keep | keep | keep | `sepolicy/seapp_contexts` |
| `/system/etc/selinux/plat_service_contexts` | - | - | - | nothing new (keep `sepol/compat_service_contexts` as today) |

Created at runtime:
* `/dev/socket/posrelay`: srw-rw-rw- system:system, `posrelay_socket`, created by init.
* `/dev/xcspilcm`: crw-rw-rw- system:system, `sublcm_device`; created by ueventd, then the vendor rc chowns/chmods it.
* omnivision `nfc_mode`: 0660 system:system, `sysfs_pos_nfc_mode`; labelled by genfs, then posrelay.rc chowns/chmods it.

`gsibuild/build_gsi_system.sh` invocation (explicit options disable its default target, so the APN must be repeated):
```
./build_gsi_system.sh --pos-floor --name system_gsi_clip_posrelay \
  --compat-cil ../posrelay/sepolicy/202404.compat.cil \
  --append-file ../sepol/compat_file_contexts:/system/etc/selinux/plat_file_contexts \
  --append-file ../posrelay/sepolicy/file_contexts:/system/etc/selinux/plat_file_contexts \
  --append-file ../sepol/compat_service_contexts:/system/etc/selinux/plat_service_contexts \
  --append-file ../posrelay/sepolicy/seapp_contexts:/system/etc/selinux/plat_seapp_contexts \
  --extra-file ../posrelay/out/posrelay:/system/bin/posrelay:0755:0:2000:u:object_r:posrelay_exec:s0 \
  --extra-file ../posrelay/etc/posrelay.rc:/system/etc/init/posrelay.rc:0644:0:0:u:object_r:system_file:s0 \
  --extra-file ../posrelay/etc/posrelay.allow:/system/etc/posrelay.allow:0644:0:0:u:object_r:system_file:s0 \
  --apn 'carrier_id="1915" carrier="AT&T IoT" mcc="334" mnc="070" apn="ott.iot.attmex.mx" type="default,supl,hipri,dun,ia" protocol="IPV4V6" roaming_protocol="IPV4V6"'
```

## Hashes (sha256)
```
8cd54bdc85a60ab90da95e4c91ad4baca985772b747cc08665ce6a91e8d1b633  out/posrelay   (aarch64, API 35, PIE, NEEDED liblog libdl libc; pure C, no libc++)
e6aaea2a3738e376171923f40e9ac454da4827e83baabd5a880e3f923554eb4a  sepolicy/202404.compat.cil
df6af3b1ef0e5878d1b9f0b7196c158810c3eb2faad0116daf5a0774dc8cb24f  sepolicy/202404.compat.with_untrusted_fallback.cil
f25748fcd4965e07e64502af9fa5ad4cddfe43248dce7d489dacfe58454c1ec5  etc/posrelay.rc
c064c07dfee609cdef79319983b59429356eb1e7c5cc76b83b26b36f5105965f  etc/posrelay.allow
```

## Verification
* `verify/verify_sepolicy.sh`: 120/120 PASS (`verify/out/verify_report.txt`).
  * Compiles with init's flags in layouts A, Ag (+genfs 202504), B (system_ext compat) and F (+fallback).
  * `sepol_compute_create(init, posrelay_exec)` gives `u:r:posrelay:s0` and `(init, xc-posild_exec)` gives `u:r:xc-posild:s0` in every layout.
  * chkcon finds all new contexts valid, including `u:r:pos_client_app:s0:c149,c256,c512,c768`, and role r contains both domains.
  * 39 TE+MLS access checks (required allowed, forbidden denied) and the sesearch rules
    (`out/sesearch_evidence.txt`) pass.
  * The genfs lookup labels both nfc_mode nodes and leaves their siblings as sysfs.
  * The xc-posild.cil reconciliation shows 0 missing rules.
  * The neverallow diff without `-N` shows 0 new violations, with or without the fallback.
* `test/run_tests.sh`: 55/55 PASS on a Linux arm64 host build (2026-12-22, with the `*` cases); before them 51/51 on the x86_64 host build and on the aarch64 bionic static build
  under qemu-aarch64. Coverage:
  * init-style socket and fallback bind
  * uid 1000 accepted; uid 65534 (`sudo -u nobody`) rejected, then accepted after packages.list
    maps it, then rejected again when the allow file drops it
  * byte-identical 4096/4097, replies and 4146
  * 8-chunk print job, sequential and pipelined
  * SP_POWER (on=0 cases blocked, [1,1] forwarded)
  * PED deny-list
  * SCREEN_STATE on READY (reply swallowed)
  * nfc_mode timing (about 50 ms) and the CLOSE→200 ms→OPEN race
  * busy rejection, client drop and reconnect, drop with PICC+MSR+ICC open
  * frame limits (8192 passes; 8196, 1 MiB and 4 are rejected)
  * posild down at connect (retry) and posild death
  * SIGTERM

## Open questions for the live test
* Does init really load `mapping/202404.compat.cil`? Expect `ps -AZ | grep posrelay` to show
  `u:r:posrelay:s0`, and `ls -lZ /dev/socket/posrelay` to show
  `srw-rw-rw- system system u:object_r:posrelay_socket:s0`.
* App domain: `ps -AZ | grep com.clip.postest` should show `u:r:pos_client_app:s0:c...`. If it
  shows untrusted_app_29, the seapp line did not apply: use the fallback image or check signing.
* Labels and modes:
  * omnivision `nfc_mode` should be `u:object_r:sysfs_pos_nfc_mode:s0 0660 system system` after boot.
  * `/sys/devices/platform/sp_pay/nfc_mode`: does it exist, and with what mode and label?
  * `/dev/xcspilcm` should be `u:object_r:sublcm_device:s0 0666 system system`.
* `logcat -s posrelay POS_ILD POS_POSIL`; `dmesg | grep avc` for posrelay, pos_client_app, xc-posild and vendor_init.
* Is one SCREEN_STATE [1,1] at READY enough, or does posild re-arm its ~30 s sleep timer after
  activity, so that the app must keep sending it? MSR swipe after more than 30 s idle.
* `init.svc.posil-daemon=running` gates posrelay's start. If the vendor service name differs or
  posild never runs, posrelay never starts; the alternative trigger is in posrelay.rc.
