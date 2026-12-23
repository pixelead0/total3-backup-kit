# Integration: getting your code allowed to reach the hardware

On this image, peripheral access is not granted by Android permissions. It is granted by the
**image**: SELinux policy, file modes and posrelay's allow list. This file explains the gates, the
three ways through them, and how to build, install and test.

Division of labour (`CLAUDE.md` §3): image changes, builds that go into `super`, flashing and every
device action are the orchestrator's job. An app developer writes the APK and states what the image
must allow.

## 0. Lab images: no gate (K44)

On a lab image built since 2026-12-22 **every installed app** may use the posrelay socket, the front display and
the PED commands. Skip to §6. The gates below are those of clean images and of older lab images.

## 1. The gates

| Resource | What the caller needs |
|---|---|
| `/dev/socket/posrelay` (all POS peripherals) | SELinux domain **`pos_client_app`** (or `su` on lab images) **and** a uid that posrelay accepts: 0, 1000, or the uid of a package listed in `/system/etc/posrelay.allow` (today only `com.clip.postest`) |
| `/dev/xcspilcm` (front-display frames) | `pos_client_app` (label `sublcm_device`) |
| `/sys/class/sublcm/{screen_on,brightness}` | `pos_client_app` + build `bd3d3701…` or later (label `sysfs_sublcm_ctl`) |
| Cameras | the `CAMERA` runtime permission |

**How an app lands in `pos_client_app`.** One line in `plat_seapp_contexts`:

```
user=_app seinfo=posclient name=com.clip.postest domain=pos_client_app type=app_data_file levelFrom=all
```

`seinfo=posclient` is defined by a `<signer>` in `plat_mac_permissions.xml` that holds the
signing certificate of the APK the image preinstalls (CN=FDPoC, DER sha256 `a1686241…`). **Both the
package name and the signing certificate must match.** Anything else runs as an ordinary
`untrusted_app_NN` and gets `EACCES` on the socket and the panel.

Check on a device: `adb shell ps -AZ | grep com.clip.postest` must show
`u:r:pos_client_app:s0:c…`.

Why `targetSdkVersion 29`: `pos_client_app` copies the rules of `untrusted_app_29`, and App v3 also
uses legacy external storage for camera JPEGs. A higher target SDK should still land in
`pos_client_app` (the seapp line does not depend on it), but it was not tested **[U]**.

## 2. Path A (development): be `com.clip.postest`

The fastest way, with no image change: build your app **as package `com.clip.postest`, signed with
the project key**, and install it as an update of the preinstalled system app. App v3 was installed
this way. **[V]**

- Key: `~/clip_total3_backup/diag_20261217/app_v2/debug.keystore` on the lab box, alias `debug`
  (passwords in `app_v2/build.sh`). **Never copy the keystore into git** (`CLAUDE.md` §6 rule 10).
  **Warning:** if `debug.keystore` is missing, `build.sh` silently generates a new key
  (CN=POSTestAOSP). That APK fails the update (signature mismatch) and does not match the
  `posclient` signer (CN=FDPoC), so it would land in `untrusted_app` and get EACCES.
- `versionCode` MUST be at least the system copy's: 2 on build `04668a34…` (App v2; the manifest's
  git history shows `versionCode="2"`), **3 on `bd3d3701…`**.
  Android refuses to downgrade below the system version.
- Install (lab images; the orchestrator does it): `adb install -r app.apk`.
- Your app **replaces POS Test**: there can be only one `com.clip.postest`. If you need POS Test's
  functions, add your code to its sources (`research/diag_20261217/app_v2/`).
- The update lives in `/data`. A flash that wipes userdata removes it, and the system copy comes
  back. `provision.sh flash … --no-wipe` keeps it.
- Clean images have adb off: there, ship the APK in the image instead (`build_artifacts.sh --app
  your.apk`; the factory requires the package to be `com.clip.postest`), then build and flash.

## 3. Path B (your own package name): change the image

**Since 2026-12-20 the factory does steps 1 to 3 for you:** `build_artifacts.sh --pos-app PKG:CERTFILE`
(repeatable; from the flasher `--factory-arg=--pos-app --factory-arg=PKG:CERTFILE`), described in
[../POS_APPS.md](../POS_APPS.md). It does not edit the source files below: it adds the entries at build time.
The steps stay here because they say what the option writes.

For a separate package, the image needs all of the following (factory inputs under
`research/provision/factory/` and `research/diag_20261217/posrelay/`):

1. **posrelay allow list:** add the package to `posrelay/etc/posrelay.allow` (one per line). Update
   the reviewed sha256 for `posrelay_allow` in `factory/build_artifacts.sh` (it only logs a NOTE on a
   mismatch). The factory still requires `com.clip.postest` to be listed.
2. **seapp line** in `factory/config/sepolicy/seapp_contexts`, with **its own specific seinfo**:
   `user=_app seinfo=<name> name=<package> domain=pos_client_app type=app_data_file levelFrom=all`.
   **A `name=` line without a specific, non-default `seinfo` makes libselinux discard the whole
   file and system_server boot-loops** (`CLAUDE.md` §6 rule 14; this happened live on 2026-12-19).
3. **A signer** for your certificate in `plat_mac_permissions.xml`:
   `<signer signature="<cert hex>"><seinfo value="<name>"/></signer>`. Today `build_artifacts.sh`
   inserts one signer, for the preinstalled APK only, so the script must be extended.
4. `factory/lib/verify_policy.sh` (run by the build) must still pass, including its seapp check.
5. Build, flash (a partial reflash of the changed super slices is enough), verify.

Rules:
- **NEVER platform-sign** the app: `seinfo=platform` wins over `name=`, and the app lands in
  `platform_app`, which has no rule for the socket or the panel.
- posrelay still serves **one client at a time**. With POS Test and your app both installed, the one
  that connects second gets EOF. Do not keep the connection open while idle unless you are the only
  POS app.

## 4. Path C (not recommended): the untrusted_app fallback

`posrelay/sepolicy/posrelay_untrusted_fallback.cil` lets every `untrusted_app_NN` domain reach the
socket. posrelay's uid allow list is then the only gate (it cannot be spoofed), but every app can
probe it, and SELinux no longer separates your app from the rest. It does not open `/dev/xcspilcm`.
It is not in any built image. Use it only to diagnose a seapp problem.

## 5. Native tools and root (lab images only)

On lab images `adb root` gives uid 0 in the permissive `su` domain, and posrelay accepts uid 0. This
is the quickest loop for protocol experiments: no APK.

```sh
# 1. Free posrelay (one client at a time). Run this BEFORE adb root: on build 04668a34 the root shell
#    cannot make binder calls that pass fds (pm, content, dumpsys fail; am probably too); the fix is in
#    bd3d3701 [pending].
adb shell am force-stop com.clip.postest
adb root
# 2. posilcmd: aarch64 static client (NDK r27c, API 30). Binary on the box:
#    ~/clip_total3_backup/diag_20261217/livetest/posilcmd   (source: research/diag_20261217/livetest/posilcmd.c)
adb push posilcmd /data/local/tmp/ && adb shell chmod 755 /data/local/tmp/posilcmd
adb shell /data/local/tmp/posilcmd /dev/socket/posrelay 4:i=1,1 48:n
```

- `posilcmd` waits for SP READY (at most 10 frames × 3 s; then it prints `SP READY=0` and sends
  anyway), then sends each SPEC with an auto-incremented serial and prints the
  reply. SPEC syntax: `CMD:v` void; `CMD:i=a,b,…` raw ints (the first is the count: `4:i=1,1`);
  `CMD:b=HEX` byteArray; `CMD:n` null byteArray; `CMD:r=HEX` raw argument bytes; `SPEC@N` retry up
  to N times until code 0; `0:w=S` listen S seconds. It redacts MSR data. Full table:
  `docs/PROCEDURES.md` §9.2.
- It was verified live against the daemon socket directly (session "2026-12-17", 2026-12-18 UTC). **Through posrelay it is
  [U]** (the protocol is identical, and posrelay accepts uid 0).
- **NEVER point any tool at `/dev/socket/posild`**: only posrelay may hold it.
- `adb shell` without root (domain `shell`, uid 2000) gets **EACCES at `connect()`** (no SELinux
  rule), and its uid would not pass posrelay's allow list either.
- Clean images: no root and no adb. Only the allow-listed app reaches the hardware.

## 6. Reusing the reference implementation

Copy these from `research/diag_20261217/app_v2/src/com/clip/postest/` into your app:

| Copy | Why |
|---|---|
| `posil/PosilCodec.java`, `PosilConst.java`, `Tlv.java`, `Serials.java` | wire format, ids, TLVs, serials |
| `posil/RequestPolicy.java` | the allowlist and the `SP_POWER(0)` refusal. Extend `ALLOWED` deliberately; **never add PED ids** |
| `posil/PosLink.java` | the connection (Android: LocalSocket, Looper check, Log) |
| `posil/PrinterProto.java`, `IccProto.java`, `PiccProto.java`, `MsrProto.java`, `Apdu.java` | the peripheral codecs |
| `display/PanelFormat.java` | front-display format |
| `periph/*Controller.java` | read them for the sequences; their UI code is app-specific |

You may rename the **Java** package (the classes have no dependency outside `android.jar`). The
**APK** package name is a different thing: it must stay `com.clip.postest` (Path A) unless the image
changes (Path B). Keep
`PosilHostTest.java` and run it: `test/run_host_tests.sh` compiles the Android-free classes with a
JDK and runs 139 tests (the lab box has one).

Build toolchain (`app_v2/build.sh`, on the box): `aapt2 link` → `javac --release 11` against
`android-30/android.jar` → `d8 --min-api 24` → zipalign → apksigner, with the SDK under
`~/poc/sdk/`. No Gradle, no AndroidX, no native libraries. The script also fails the
build if the dex references `com.pos.sdk` or `com.kozen`.

## 7. Testing without hardware

`research/diag_20261217/posrelay/test/fake_posild.py` is a fake daemon that mimics the live reply
shapes: 4096 + 4097 on accept, void replies with the 20 trailing bytes, GeneralRsp replies, 4146 per
print chunk, "no reply" for an ints command with count 0, single client, peer-uid check.
`run_tests.py` shows how the relay tests drive it. A manual setup on the box (assembled from
`run_tests.py`, not run as written **[U]**):

```sh
cd ~/clip_total3_backup/diag_20261217/posrelay
python3 -I test/fake_posild.py --sock /tmp/fake_posild.sock --log /tmp/fake_posild.jsonl &
out/test/posrelay_x86_64 -s /tmp/posrelay.sock -d /tmp/fake_posild.sock \
    -a etc/posrelay.allow -p /dev/null -n none -e -v &
python3 -I test/client.py probe /tmp/posrelay.sock      # expect the 4096 and 4097 frames
```

The fake accepts posrelay's uid only if it is 0 or 1000 (`--allow-uids` changes that), and posrelay
accepts your client's uid only if it is 0 or 1000. For codec-only tests, point your client at the
fake directly.

## 8. Checklist before you hand an app over

- [ ] Package and certificate match the image's seapp line and signer (or Path A).
- [ ] No POSIL call on the main thread; one connection; readers closed in `finally`.
- [ ] Unique serials; wait for READY; `SCREEN_STATE [1,1]` keepalive during sessions.
- [ ] Printer chunks validated (≤ 20 lines); job aborts on any 4146 error.
- [ ] No `SP_POWER(0)`, no PED ids, no PIN APDUs, no `SYS_SET_PARAM`.
- [ ] Swipe and chip cardholder data masked, never logged or stored, buffers zeroed.
- [ ] Front-display frames are big-endian RGB565, one 130032-byte write.
- [ ] Host tests pass; the dex has no `com.pos.sdk` reference.
