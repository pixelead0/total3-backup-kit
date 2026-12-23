# Platform: Android, cameras, connectivity and the rest

Everything here is ordinary Android. This file records only what is specific to this unit and this
image.

## 1. The system

| Item | Value |
|---|---|
| Android | **official AOSP 15 GSI** `aosp_arm64-exp-BP1A.250405.005.C1`, `user` build |
| Profiles | **lab**: debuggable, `adb root` gives `u:r:su:s0` (never ships). **clean**: production, no root, adb off. |
| SELinux | **enforcing** |
| ABIs | arm64 with 32-bit support (zygote64_32; the OEM POS daemon is 32-bit) |
| Kernel | 6.6 GKI (`android15-6.6`); vendor API 202404 |
| RAM / GPU | 6 GB; Mali (Vulkan 1.3 declared) |
| Google Play services | not present; a build with `--microg` has microG instead (`docs/MICROG.md`) |
| Not present | the OEM payment SDK (`com.pos.sdk`), `com.pos.service` and Kozen apps |

Consequences for apps:
- Code written for the OEM SDK does not run. Port it to POSIL ([REFERENCE.md](REFERENCE.md) §8
  maps the OEM classes to commands).
- Use only public SDK APIs. App v3 compiles against `android-30` with `minSdkVersion 24` and
  `targetSdkVersion 29` ([INTEGRATION.md](INTEGRATION.md) §1 explains why 29).

## 2. Main display and rendering

- Standard display and touch.
- SurfaceFlinger MUST stay on the threaded RenderEngine (`debug.renderengine.backend=skiaglthreaded`,
  set by the image). **Never change that property**: the other backends crash SurfaceFlinger on this
  GSI (`docs/SF_CRASH.md`). Apps need to do nothing.

## 3. Cameras

- Two cameras are present on the GSI **[V]**; enumerate them with `CameraManager.getCameraIdList()`.
  Facing, resolutions and flash availability per camera were not recorded **[U]**; query
  `CameraCharacteristics` (`LENS_FACING`, `SCALER_STREAM_CONFIGURATION_MAP`,
  `FLASH_INFO_AVAILABLE`).
- App v3's Camera tab uses plain Camera2: a `TEMPLATE_PREVIEW` session to a `TextureView`, a
  `TEMPLATE_STILL_CAPTURE` to an `ImageReader` at the largest JPEG size, and the torch on a camera
  with a flash unit. Capture from the app was not separately confirmed **[U]**.
- Permission: `CAMERA` (runtime). The image pre-grants it to `com.clip.postest` through
  `/system/etc/default-permissions/default-permissions-com.clip.postest.xml`. Other apps must ask.
- No barcode-scanner API is known on this image **[U]**. Scan with a camera and a software decoder.

## 4. Mobile data (SIM)

- The image ships one APN for the unit's SIM in `apns-conf.xml`, taken at build time from that
  unit's `carrier.json` (`docs/CARRIER.md`; there is no default carrier). SIMs differ between units.
  The first unit's is AT&T Mexico IoT (MCC 334, MNC 070, APN `ott.iot.attmex.mx`, carrier id 1915,
  types `default,supl,hipri,dun,ia`, IPv4v6); with that entry in the image, Android selected it
  automatically on fresh data. **[V]** For other carriers the image path is the same but has not yet
  been seen to attach. **[U]**
- Use `ConnectivityManager` / `NetworkCallback` as usual. Nothing device-specific is needed.

## 5. Wi-Fi and Bluetooth

Present on the GSI with the OEM vendor **[V]**; not exercised end to end by this project **[U]**.
POS Test does not use them. Standard `WifiManager`, `BluetoothManager` APIs and their runtime
permissions apply.

## 6. Other hardware

| Item | Status |
|---|---|
| GNSS | a vendor HAL exists; behaviour on the GSI not tested **[U]** |
| Battery | standard `BatteryManager`; `adb shell dumpsys battery` |
| PIN pad, PED, keypad events (event 4120) | out of scope, never used |
| Beeper and LEDs | only through POSIL `SYS_SET_PARAM` (18), formats unknown, not allowed by this guide |

## 7. Logs

| What | Command (lab images) |
|---|---|
| App + relay + daemon | `adb logcat -s PosLink posrelay POS_ILD POS_POSIL POS_POSIL_EVENT POS_AT POS_CONTROLLER POS_MISC` |
| SELinux denials | `adb shell dmesg \| grep avc` or `adb logcat -b events \| grep avc` |
| Which domain an app runs in | `adb shell ps -AZ \| grep <package>` |
| Services | `adb shell getprop init.svc.posrelay`, `init.svc.posil-daemon` |

Never paste swipe data into a log ([MSR.md](MSR.md) §5).
