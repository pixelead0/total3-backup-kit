# Troubleshooting

Symptom → cause → fix. Device-side checks need a lab image and are the orchestrator's job
(`CLAUDE.md` §3). Log tags: `PosLink posrelay POS_ILD POS_POSIL POS_POSIL_EVENT POS_AT POS_CONTROLLER
POS_MISC`.

## Connecting

| Symptom | Likely cause | Check / fix |
|---|---|---|
| `connect()` fails with ENOENT / "No such file" | posrelay not running. It starts only after boot completes **and** `posil-daemon` runs. | `getprop init.svc.posrelay`, `getprop init.svc.posil-daemon`. Wait for boot; check the daemon log. |
| `connect()` fails with EACCES / "Permission denied" | SELinux: the caller is not in `pos_client_app` (wrong package, wrong signing key, or platform-signed), or it is a non-root `adb shell` | `ps -AZ \| grep <package>`; `dmesg \| grep avc`. See [INTEGRATION.md](INTEGRATION.md) §1, §5. |
| Connected, then **EOF before any frame** | posrelay rejected you: **another client is connected** (or one dropped less than 3 s ago with readers open), or your uid is not allow-listed | `logcat -s posrelay`: `busy: rejecting` or a reject line. Stop the other client (`am force-stop com.clip.postest`); retry with backoff. |
| Connected, no 4096 for many seconds | posild is not listening yet (it listens about 10 s after it starts); posrelay keeps retrying while you wait. If it never comes: the daemon idles forever without `posild.libpath` (`posilLibPath=NULL` in its log) | Wait. Then check `init.svc.posil-daemon`, `getprop posild.libpath` and `logcat -s POS_ILD`. |
| 4097 stays at 1 (UNAVAILABLE) or never reaches 3 | SP handshake failing or SP resetting (event 65532) | `logcat -s POS_AT POS_CONTROLLER`. Image-side cause: missing baud properties (`921600`). |
| 4097 = 0 (OFF) | **Normal for a moment during the daemon's own SP init** (it sets 0, handshakes, then 3; a failed handshake restarts the SP). Clients cannot cause it: posrelay blocks `SP_POWER(0)`. | Wait. If it stays 0 after init, send `SP_POWER [1,1]` (allowed in state 0) and check `logcat -s POS_AT POS_CONTROLLER`. |

## Requests

| Symptom | Likely cause | Check / fix |
|---|---|---|
| Request times out, no reply ever | **reused serial** (`invalid command block for token N` in `POS_POSIL`), or an ints command with count 0 | Unique serials ([TRANSPORT.md](TRANSPORT.md) §7); `PosilCodec.ints()` writes the count. |
| Connection drops in the middle of a print | **chunk > 4115 bytes** aborted the daemon | Chunks ≤ 20 lines (≤ 961 bytes). `PrinterProto.validateChunk`. |
| `error 1` on every request | SP not READY | Wait for 4097 = 3; gate requests on it. |
| `error 3` | command refused: blocked by posrelay (`SP_POWER(0)`, PED ids), unsupported, or printer not present | Do not send blocked ids. For printing, see below. |
| `error 0` but `code != 0` | the SP reports a status | Look the code up in [REFERENCE.md](REFERENCE.md) §4. |
| Reply decodes oddly: extra bytes after a void reply | normal: live void replies carry 20 trailing bytes | Ignore bytes after the fields you need. |
| `IllegalStateException: PosLink.request() on the main thread` | POSIL call on the UI thread | Use a worker thread. |

## Printer

| Symptom | Likely cause | Check / fix |
|---|---|---|
| PRINTER_PRINT `error 3` on chunk 0 | the daemon's start-up printer check failed ("printer present" flag clear) | PRINTER_CHECK. Image-side: daemon restart. |
| PRINTER_PRINT `error 2` on chunk > 0 | job already aborted (paper out or overheat mid-job), or no SP ACK | Drain 4146 for the code; fix; start a new job at `idx 0`. |
| 4146 with `0xFDA7` | no paper | Load paper; PRINTER_CHECK shows `paper = 1`. |
| 4146 with `0xFDA6` | overheat | Wait; PRINTER_CHECK temperature < 70 °C. |
| Prints garbage | wrong bit order (MSB must be the leftmost dot), header/length mismatch, or black = 0 | `PrinterProto.pack1bpp` + `validateChunk`. |
| Prints too light or too dark | parameters not applied on this connection | Send the three SET_PARAM TLVs (1200/64/400) per connection. |
| All chunks accepted but fewer 4146 events than expected | completion events late or lost | The OEM rule needs `total - 1`; time out after `15 s + 0.5 s × total` and report "check the paper". |

## Card readers

| Symptom | Likely cause | Check / fix |
|---|---|---|
| MSR: `0xFD43` forever while swiping | SP asleep: no `SCREEN_STATE [1,1]` keepalive | Send it at open and every 20 s ([MSR.md](MSR.md) §2). |
| MSR: `code 0` but no tracks | not a swipe (seen live) | `MsrProto.hasTrackData`; keep polling. |
| MSR: an event 4129 right after OPEN | ~40-byte status/echo (seen live) | Ignore unless it has track data. |
| PICC: `0xF319` forever with a card on the reader | NFC coexistence node not set (only possible if you bypass posrelay), wrong mode, card too far | Use posrelay; mode 0; hold the card flat and still on the contactless area. |
| PICC: OPEN fails right after CLOSE | posrelay's delayed `nfc_mode=0` raced the OPEN | Wait 200 ms after CLOSE. |
| PICC: REMOVE returns `0xF37A` | card already gone | Not an error. |
| ICC: DETECT never returns 0 | card not inserted fully or chip facing the wrong way; slot not selected | `ICCARD_SELECT_SLOT [00]` first; reinsert. |
| ICC: `6A82` on SELECT `1PAY.SYS.DDF01` | the card has no contact PSE (normal) | Try `2PAY.SYS.DDF01`, then known AIDs. |
| APDU reply shorter than 2 bytes | failed exchange | Check `error`/`code`; close and reopen the reader. |

## Front display

| Symptom | Likely cause | Check / fix |
|---|---|---|
| Red shows as blue (white and black look right) | **little-endian** RGB565 | Pack big-endian (`PanelFormat.packFrame`). |
| Garbage or a partial picture | split write, or wrong frame size | One `write()` of exactly 130032 bytes. |
| Picture sideways | drew in portrait | Draw in 378 × 172 landscape and rotate (`translate(0, 378)`, `rotate(-90)`). |
| EACCES on `/dev/xcspilcm` | app not in `pos_client_app` | [INTEGRATION.md](INTEGRATION.md) §1. |
| EACCES on `screen_on` / `brightness` | image older than `bd3d3701…` | Expected on `04668a34…`. Root can write them. |

## Installing and the image

| Symptom | Likely cause | Check / fix |
|---|---|---|
| `INSTALL_FAILED_UPDATE_INCOMPATIBLE` | your APK's key differs from the system copy of `com.clip.postest` | Sign with the project key ([INTEGRATION.md](INTEGRATION.md) §2). |
| `INSTALL_FAILED_VERSION_DOWNGRADE` | `versionCode` below the system copy | Use ≥ 2 on `04668a34…`, ≥ 3 on `bd3d3701…`. |
| After an image change, system_server loops at boot | a seapp `name=` line without a specific `seinfo` | Add the seinfo and its signer ([INTEGRATION.md](INTEGRATION.md) §3). |
| App runs as `platform_app` | platform-signed | Re-sign with a non-platform key. |
| Root shell: `pm`, `content`, `dumpsys` fail | lab `su` binder fd-passing gap (the fix is in `bd3d3701…` **[pending]**) | Run them before `adb root`, or wait for the new build. |
