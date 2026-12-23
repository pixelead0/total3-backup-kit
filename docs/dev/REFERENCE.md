# Reference tables

Lookup tables for everything in this guide. Evidence tags as in [README.md](README.md). Source of the
RE facts: `research/diag_20261217/pos_re/POSIL_PROTOCOL_v2.md`.

## 1. Request commands

"posrelay": what the relay does with the request. "App": on App v3's allowlist
(`RequestPolicy.ALLOWED`). Argument and reply kinds are defined in [TRANSPORT.md](TRANSPORT.md) §3–4.

| id | hex | Name | Args | Reply | posrelay | App | Status |
|---|---|---|---|---|---|---|---|
| 1 | 0x01 | GET_SP_STATUS | void | ints | forward | yes | **[RE]** meaning of the ints unknown; allowed in every SP state |
| 2 | 0x02 | SP_POWER | ints `[1, on]` | void | **`on = 0` blocked** (error 3) | `[1,1]` only | **[RE]**; never send 0 |
| 3 | 0x03 | SP_WAKE | void | void | forward | no | **[RE]** |
| 4 | 0x04 | SCREEN_STATE | ints `[1, on]` | void | forward | yes | **[V]** `[1,1]` keepalive; never send 0 (it arms the sleep timer) |
| 5 | 0x05 | REPORT_POSJ_VER | ints `[1, ver]` | void | forward | no | **[RE]**, unused |
| 6 | 0x06 | SET_SP_CMD_TIMEOUT | long `[1, ms]` | void | forward | no | **[RE]**, unused |
| 16 | 0x10 | SYS_GET_VERSION | void | GeneralRsp | forward | yes | **[RE]**; `data` format not recorded (the app shows it as ASCII if printable, else hex) |
| 17 | 0x11 | SYS_SELF_CHECK | ints `[1, x]` | GeneralRsp | forward | no | **[RE]** |
| 18 | 0x12 | SYS_SET_PARAM | bytes (TLV) | GeneralRsp | forward | no | **[RE]**: LED 0x82, beep 0x86, RF regs 0x83/0x84, sleep 0x81, ICC slot status 0x9B. **Do not use.** |
| 33 | 0x21 | MAGCARD_OPEN | void | **void** | forward | yes | **[V]** |
| 34 | 0x22 | MAGCARD_CLOSE | void | GeneralRsp | forward | yes | **[V]** |
| 35 | 0x23 | MAGCARD_GET_DATA | void | GeneralRsp | forward | yes | **[V]** |
| 48 | 0x30 | PRINTER_CHECK | bytes `null` | GeneralRsp | forward | yes | **[V]** |
| 49 | 0x31 | PRINTER_SET_PARAM | bytes (1 TLV) | GeneralRsp | forward | yes | **[V]** |
| 50 | 0x32 | PRINTER_PRINT | print `total, idx, chunk` | **void** | forward | yes | **[V]** |
| 51 | 0x33 | PRINTER_CTRL_FEED | bytes (TLV 0x45) | GeneralRsp | forward | yes | **[V]** |
| 64 | 0x40 | PICCARD_OPEN | void | GeneralRsp | forward; writes `nfc_mode=1` first | yes | **[V]** |
| 65 | 0x41 | PICCARD_DETECT | ints `[1, mode]` | GeneralRsp | forward | yes | **[V]** mode 0 |
| 66 | 0x42 | PICCARD_EXEC_APDU_CMD | bytes (C-APDU) | GeneralRsp | forward | yes | **[V]** |
| 67 | 0x43 | PICCARD_REMOVE | ints `[2, mode, channel]` | GeneralRsp | forward | yes | **[V]** 'R' |
| 68 | 0x44 | PICCARD_CLOSE | void | GeneralRsp | forward; `nfc_mode=0` ~50 ms after the reply | yes | **[V]** |
| 69–75 | 0x45–0x4B | M1 / MIFARE / raw / VICC | see the RE spec | GeneralRsp | forward | no | **[RE]** |
| 96 | 0x60 | ICCARD_DETECT | void | GeneralRsp | forward | yes | **[V]** |
| 97 | 0x61 | ICCARD_OPEN | void | GeneralRsp (ATR) | forward | yes | **[V]** |
| 98 | 0x62 | ICCARD_EXEC_APDU_CMD | bytes (C-APDU) | GeneralRsp | forward | yes | **[V]** |
| 99 | 0x63 | ICCARD_CLOSE | void | GeneralRsp | forward | yes | **[V]** |
| 100 | 0x64 | ICCARD_SELECT_SLOT | bytes `[slot][TLVs]` | GeneralRsp | forward | yes | **[V]** slot 0 |
| 101 | 0x65 | ICCARD_ENABLE_AUTO_GET_RESPONSE | ints `[1, en]` | GeneralRsp | forward | no | **[RE]** |
| 102 | 0x66 | ICCARD_EXEC_MEMORYCARD_CMD | bytes (TLVs) | GeneralRsp | forward | no | **[RE]** |
| 112 / 113 | 0x70 / 0x71 | GET / SET_SP_DATETIME | void / bytes | GeneralRsp | forward | no | **[RE]** |
| **63, 86, 128–157, 241, 65528–65535** | | **PED / PIN / keys / emulation** | — | — | **blocked** (error 3) on clean; forwarded on lab (K44) | no | untested; some erase keys (`docs/POS_APPS.md`) |

Command ids are sent as `cmd & 0x0FFFFFFF` (spId 0). Ids not in this table fall back to a default
handler in the daemon **[RE]**; do not probe them.

## 2. Unsolicited events

| id | hex | Name | Payload | Status |
|---|---|---|---|---|
| 4096 | 0x1000 | POSIL_CONNECTED | ints `[1][4]` | **[V]** |
| 4097 | 0x1001 | SP_STATE_CHANGED | bare int state | **[V]** |
| 4098 | 0x1002 | PED_PIN_BLOCK_RET | GeneralRsp | out of scope |
| 4099 | 0x1003 | CMD_FAILED_BECAUSE_INPIN | GeneralRsp | **[RE]** |
| 4120 | 0x1018 | KEYPAD_NEW_KEYEVENT | GeneralRsp | out of scope |
| 4121 | 0x1019 | SP_SLEEP | none | **[RE]** |
| 4129 | 0x1021 | MAGCARD_STRIP_INFO_RET | GeneralRsp (track TLVs, sensitive) | echo after OPEN **[V]**; swipe data **[RE]** |
| 4146 | 0x1032 | PRINTER_PRINT_RET | GeneralRsp | **[V]** |
| 4178, 4181, 4243, 4257 | | PIN / TP / PED / security | GeneralRsp | out of scope |
| 4351 | 0x10FF | TRANSMIT_RAW_DATA | byteArray | raw-transmit mode only |
| 65532 | 0xFFFC | SP_RESET_STATUS | GeneralRsp, `data[0]` 0 = resetting, 1 = back | **[RE]** |

The daemon drops all SP events while the SP state is 1 (UNAVAILABLE) **[RE]**.

## 3. Reply `error` field and SP states

| error | Name | | SP state | Name |
|---|---|---|---|---|
| 0 | SUCCESS | | 0 | OFF (only cmds 1, 2) |
| 1 | SP_NOT_AVAILABLE | | 1 | UNAVAILABLE (only cmd 1) |
| 2 | GENERIC_FAILURE | | 2 | NOT_READY |
| 3 | REQUEST_NOT_SUPPORTED (incl. posrelay blocks) | | **3** | **READY** |
| 4 | CANCELLED | | 4 | ON |

## 4. SP status codes (`code` in GeneralRsp)

| code | Where | Meaning | Status |
|---|---|---|---|
| `0x0000` | all | success | **[V]** |
| `0xFD43` | MAGCARD_GET_DATA | no swipe yet | **[V]** |
| `0xF319` | PICCARD_DETECT | no card in the field | **[V]** |
| `0xF37A` | PICCARD_REMOVE | card already removed (not an error) | **[V]** |
| `0xF37C` | PICCARD_DETECT | several cards in the field | **[RE]** |
| `0xFDA7` | printer (4146) | no paper | **[RE]** |
| `0xFDA6` | printer (4146) | overheat | **[RE]** |
| `0xFDA5` | printer | parameter error | **[RE]** |
| `0xFDA4` | printer | no black mark | **[RE]** |
| `0x9998` | printer | parameter value | **[RE]** |
| (unknown) | ICCARD_DETECT | no card | **[U]**: treat any non-zero code as "not present" |

## 5. TLVs

Format (`com.pos.sdk.utils.PosTlv`, implemented by `Tlv.java`): 1-byte tag (not `0x00`, not
`0xFF`); length `< 0x80` in one byte, else `0x81 LL` or `0x82 LL LL` (big-endian); values
big-endian. EMV card data (FCI, records) uses BER-TLV instead (`Tlv.walkBer`).

| Context | Tag | Meaning | Value |
|---|---|---|---|
| PRINTER_SET_PARAM | `0x41` | gray (density) | BE16, default 1200 |
| | `0x42` | heat point | 1 byte, default 64 |
| | `0x43` | step (speed) | BE16, default 400 |
| | `0x44`, `0x48` | power-off, red | unused **[RE]** |
| PRINTER_CTRL_FEED | `0x45` | feed | BE32 dot lines |
| | `0x46`, `0x47` | black-mark distance, threshold | **[RE]**, OEM bug; unused |
| PRINTER_CHECK `data[5..]` | `0x01` | printer name | ASCII |
| | `0x02` | temperature | 1 signed byte, °C |
| | `0x03` | paper | 1 = present, 0 = none |
| ICCARD_SELECT_SLOT (after the slot byte) | `0x41` | baud | 17 = 9600, 18 = 19200, 19 = 38400 |
| | `0x42` | voltage | 0 = 5 V, 1 = 1.8 V, 2 = 3 V |
| | `0x43` | WTX | **[RE]** |
| PICCARD_DETECT attribute | `0x41` | ATQA | 2 bytes |
| | `0x42` | SAK (last byte) | |
| | `0x43` | ATS | |
| MSR `data` | `0x01`–`0x03` | track 1 / 2 / 3 | ASCII characters (sensitive) |
| ICCARD_EXEC_MEMORYCARD_CMD | `0x10`–`0x17` | card type, op (1 open, 2 read, 3 write, 4 verify, 5 update), zone, op flag, spec flag, BE16 address, BE16 length (≤ 256), data | **[RE]** |

## 6. Constants

| Constant | Value |
|---|---|
| Socket | `/dev/socket/posrelay`, Android name `posrelay`, RESERVED namespace |
| Max frame payload | 8192 bytes (min 8 from the client) |
| POSIL version | 4 |
| Printer width | 384 dots, 48 bytes per line |
| Printer chunk | ≤ 20 raster lines = ≤ 961 bytes; blank chunk 1 byte, ≤ 127 dots; daemon abort above 4115 bytes |
| Printer gate | paper == 1, temperature < 70 °C (warn ≥ 65) |
| Front display | 172 × 378 portrait, mounted landscape, RGB565 big-endian, 130032-byte frame |
| Front display brightness | 0..100 |
| SCREEN_STATE keepalive | every 20 s during a session (the daemon sleeps the SP after ~30 s idle) |
| Daemon listen delay | about 10 s after `posil-daemon` starts |
| SP reset fallback | assume READY 30 s after event 65532 `data[0] = 0` |
| Polling (app) | PICC detect 1 s, MSR GET_DATA 2 s, ICC detect 300 ms |
| Session windows (app) | PICC 30 s, MSR 30 s, ICC 20 s |
| Reconnect backoff (app) | 1 s doubling to 10 s |
| posrelay's own serials | `0x7F000000 + cmd` (avoid `0x7F000000`–`0x7F00FFFF`) |
| PICC re-open pause | 200 ms after PICCARD_CLOSE |

Timeouts per request: [TRANSPORT.md](TRANSPORT.md) §8.

## 7. Device paths and properties

| Path | Who uses it | Note |
|---|---|---|
| `/dev/socket/posrelay` | **your app** | the only POS entry point |
| `/dev/xcspilcm` | **your app** | front-display frames |
| `/sys/class/sublcm/screen_on`, `/sys/class/sublcm/brightness` | **your app** (from `bd3d3701…`) | ASCII, no newline |
| `/sys/class/sublcm/rgb`, `size` | nobody | never touch |
| `/dev/socket/posild` | posrelay only | **never connect** |
| `/sys/devices/platform/11007000.i2c/i2c-0/0-003c/omnivision_tcm.0/nfc_mode` | posrelay only | NFC/touch coexistence; write-only (reads give EIO) |
| `/sys/devices/platform/sp_pay/nfc_mode` | nobody (alternative proxy node) | |
| `/sys/devices/platform/sp_pay/pay_wakeup` | init (writes 1 at boot) | |
| `/sys/devices/platform/sp_pay/pay_rst` | xc-posild (SP reset) | never write |
| `/dev/ttyS1` | xc-posild (SP UART, 921600) | never open |
| `/system/etc/posrelay.allow` | posrelay | allow list |

| Property | Value | Note |
|---|---|---|
| `posild.libpath` | `/system/lib/lib-xc-posil.so` | set by the image |
| `posild.libargs` | `-d /dev/ttyS1 -c /sys/devices/platform/sp_pay/pay_rst` | set by the image |
| `persist.sys.posil.sp.baudrate`, `sys.posil.sp.baudrate-0` | `921600` | set by the image |
| `persist.sys.tp_nfc_compatible` | `8` | selected the `nfc_mode` node in the OEM service; posrelay hard-codes the path |
| `debug.renderengine.backend` | `skiaglthreaded` | **never change** |
| `dev.pos.bridge` | (unset) | **never set**: it stops the daemon |
| `init.svc.posil-daemon`, `init.svc.posrelay` | `running` | health checks |

## 8. OEM SDK → POSIL map (for porting OEM code)

Names are from the decompiled OEM `com.pos.service` / `com.pos.sdk`, which do not exist on this
image.

| OEM class (method) | POSIL |
|---|---|
| `PosPrinterService` (printer check, `setHwParam`, `printData`, `printEmptyLine`, `setPrintCtrlFeed`) | 48, 49, 50, 50 (blank chunk), 51; result event 4146 |
| `PosIccCardReaderImpl` (open, detect, reset, transmit, close) | 100 `[00]`, 96, 97, 98, 99 |
| `PosPsamCardReader` (slot ≥ 1) | 100 `[slot]`, then 96–99 |
| `PosMemoryCardReaderImpl` | 102 |
| `PosPiccCardReaderImpl` (open, detect, transmit, remove, close) | 64, 65, 66, 67, 68 (+ `nfc_mode`, done by posrelay) |
| `PosMifareCardReaderImpl` | 69–75 **[RE]** |
| `PosMagCardReaderImpl` (open, detect, close) | 33, 35, 34; event 4129 |
| `POSIL.sendScreenState` | 4 |
| OEM front-display component service | direct writes to `/dev/xcspilcm` |
| PED, PIN, key injection | none: out of scope |
