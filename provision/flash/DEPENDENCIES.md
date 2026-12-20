# Flasher side: dependencies, the mtkclient change, safety design, live tests

## 1. Host dependencies (checked by `provision.sh deps`)

| Need | Why | On the reference Arch machine (2026-12-18) |
|---|---|---|
| Python >= 3.9 + `pyusb`, `pyserial`, `pycryptodomex` (+ mtkclient's own imports) | mtkclient, seccfg crypto stand-ins | 3.14.7, all present (pacman `mtkclient 2.1.4.1-2`) |
| `adb`, `fastboot` | adb BROM entry, verify, fastbootd fallback | present |
| `udevadm`, `sha256sum`, `timeout`; optional `lz4`, `lsusb` | udev reload; init_boot Magisk check (lz4 ramdisk) | present |
| udev access to USB vendor `0e8d` for the SSH user | preloader/BROM/DA without root | only `TAG+="uaccess"` rules exist (`52-mtkclient-mtk.rules`); `deps` offers `/etc/udev/rules.d/70-clip-provision-mtk.rules` (GROUP `uucp`, the user is a member) |
| ModemManager, brltty inactive | they grab CDC-ACM devices | ModemManager not installed |
| >= 40 GiB free under `~/clip_units` | backup ~11 GiB per unit + artifacts | 149 GiB free |
| `~/clip_total3_backup/preloader_r2351_kozen_b1_payclip.bin` | DRAM (EMI) setup for the DA | present; `identify` switches to the unit's own boot1 preloader when it differs |
| `flash/mtkclient_v2/` | the patched copy (below) | built by `deps` or `python3 flash/patches/apply_v2.py` |

## 2. The mtkclient change (isolated copy; `~/mtk_patched` and `~/mtkp` untouched)

`flash/patches/apply_v2.py` copies `~/mtk_patched/mtkclient` to `flash/mtkclient_v2/mtkclient` and
makes three anchored edits (aborts if an anchor is missing), recorded with sha256 in
`flash/mtkclient_v2/CLIP_V2_MANIFEST.json`:
1. `Library/clip_ext.py` + `Library/clip_seccfg_v4.py` (= `flash/lib/provlib/seccfg_v4.py`) added.
2. `mtk.py`: registers `da expectunit|seccfgclean|wslice|reboot`.
3. `DA/mtk_da_handler.py`: dispatches them; **blocks stock `da seccfg unlock`** (exit 6) unless
   `CLIP_ALLOW_STOCK_SECCFG_UNLOCK=1`.
Wrapper: `flash/bin/mtkp2` (same as `~/mtkp`, different package root). Everything else (crash to
BROM, kamakiri, `MTK_FORCE_BYPASS`, DA upload with `--preloader`) is the proven v1 code.

| Command (one script line) | What it does |
|---|---|
| `da expectunit <unitid>` | exit 5 unless `k1352-`+sha256("clip-total3-unit\0"+ME_ID)[:16] matches. First line of every write session. The runner also kills the process as soon as the ME_ID line shows another unit (before the DA upload). |
| `da seccfgclean check\|unlock\|verifyfile --result F [--file S] [--zero-avb-record]` | clean unlock, below |
| `da wslice PART SRC SRC_OFF PART_OFF LEN SHA256 --journal J --tag T [--retries 1] [--cmpfirst]` | refuses if the source slice's sha256 changed; writes (`writeflash wdata`), reads back (`readflash`), compares sha256 in-session, retries once, appends a fsync'd journal line. On failure **exit 3 ends the script**, so later lines (the final reboot) never run after a bad write. Bounds-checked against the on-device GPT. `SRC=@zero` = zeros. |
| `da reboot [home\|wdt\|off]` | `home`: xflash SHUTDOWN with is_dev_reboot=1 + boot mode 1. `wdt`: TOPRGU `WDT_SWRST` (0x10007014) = 0x1209 via `writeregister`. `off`: stock behaviour. **Live result 2026-12-18/19: `home` powers the K1352 off like `reset`; `wdt` powered it off once and once left it in DA mode (USB 0e8d:2001, needed a 10 s POWER hold). Both are non-default and documented as unreliable; the default final step is a clean power-off (`reset`) plus a POWER prompt.** |
| `da checkpart PART LEN SHA256 [--at OFF]` | read-only: exit 7 unless the range hashes to SHA256. Used for the factory manifest's verify rows (boot_b, vendor_boot_b, dtbo_b, lk_b) before the first write, and by `--delta-verify-base`. |

Why not `wo`/`w` for chunked writes: `w` has no offset/length; `wo OFF LEN FILE` writes from the
**start** of FILE (`writeflash(..., offset=0)`), so every chunk would have to be materialised as a
file (9 GiB of temp files), and a mismatch could only be detected after the session (no way to stop
the script before the final reboot). `r` does support `--offset/--length` (hex) and is used for
chunked backup reads. Also found: `es` has inverted success logic (it stops after the first 2 MiB
and prints "Failed"), so wipes use `wslice ... @zero` instead.

## 2b. Power: battery gate and brownout

BROM/DA does not charge the battery. `flash`/`restore` read `dumpsys battery` over adb when possible
and refuse below `--min-battery` (default `50%,3.8V`; logged in `status.json`); without adb they
require an explicit confirmation or `--yes --force-low-battery`. `identify`/`backup` only log and warn.
The runner treats a non-deliberate drop within `--brownout-window` (30) s of the unit being caught,
with no completed read or verified write, as "early"; `--brownout-drops` (2) consecutive early drops
stop the stage with the charge-the-unit prompt. Deliberate exits (seccfg REFUSED, checkpart/wslice
MISMATCH or FAIL, unit mismatch) never count.

## 3. Clean seccfg unlock (design)

Layout V4 (LK copies the first 0x3C bytes): magic `MMMM`, ver 4, size 0x3C, lock_state @0x0C,
**LK dm-verity flag @0x10** (mtkclient: critical_lock_state), sboot_runtime @0x14, `EEEE` @0x18,
hash @0x1C = Encrypt_device(SHA-256(0x00..0x1B)); AVB persistent store from 0x200.
- **The hash is hardware-keyed.** Neither the June stock dump (1,0) nor the Dec-17 dump (3,1)
  validates with mtkclient's software key (`test_hash_needs_device_crypto`), so it cannot be built or
  reproduced offline. The DA-side command uses mtkclient's own crypto paths in mtkclient's own
  detection order (SW, V3, V4, V2) through `xft.cryptosetup().sej`.
- `parse_strict` refuses anything but: magic, ver 4, size 0x3C, `EEEE`, lock_state in {1,3},
  +0x10 in {0,1}, sboot_runtime 0, bytes 0x3C..0x1FF zero.
- Before writing, on the device: a backend must decrypt the stored hash to SHA-256(header) **and**
  re-encrypting that digest must reproduce the stored hash byte for byte; otherwise REFUSED.
- (3,0) already -> NOOP. Else build (3,0), self-check (decrypts, parses, differs only in
  0x0C..0x13 and the hash), write 0x200 bytes, read back, compare bytes, re-validate the hash. Exit 3
  if any check fails.
- `--zero-avb-record`: zero a non-zero `avb.managed_verity_mode` value (exactly what LK's OTA path
  does). Off by default: new vbmeta images change the digest anyway, so a stale record cannot match.
- seccfg is the **first** write of the flash session: if it is refused or fails, nothing non-stock
  has been written and a factory unit still boots its stock (signed) images.
- Equivalence: with the software key, mtkclient's own `SecCfgV4.create("unlock")` output equals our
  builder with +0x10=1 byte for byte, and the clean unlock differs only at +0x10 and the hash
  (`test_matches_mtkclient_construction`).

## 4. Runner and resume design

- One mtkclient process per session (`mtkp2 --preloader PL script FILE`, `MTK_FORCE_BYPASS=1`,
  `PYTHONUNBUFFERED=1`), cwd = a 0700 session dir; `.state`/`hwparam.json` deleted before and after
  every attempt (they hold ME_ID/SOC_ID; a stale `.state` would also make mtkclient "reinit" a DA that
  is gone).
- Every script is shape/policy-checked (no blank/double-space lines, arity, no whitespace in paths,
  forbidden commands, per-stage writable-partition allowlist, `wo` bounds against the GPT) and then
  parse-checked with the v2 package's own parser (`flash/lib/parsecheck2.py`).
- Live stream: hwcode != 0x707 or a different unit's ME_ID -> process killed, stage aborted, no retry.
  Output is redacted before it reaches disk (ME_ID, SOC_ID, CID, HRID, rpmb key ...).
- State: `sessions/<stage>/state.json` (plan id = hash of all ops; a new plan resets it) + the
  device-side `journal.jsonl`; only journal lines whose sha256 matches the plan count. Each retry's
  script contains only unverified ops. Per-op failure cap 3, attempt cap `--max-attempts` (6).
- Attempt logs: `attempt_NN.{mtks,log,json}`, numbering continues across runs; `mtkp.pid` while
  running; one global flock (`~/clip_units/.mtk-runner.lock`) so two runners never share the USB.
- Super: LP metadata is parsed (checksums verified) and only the union of all metadata slots' extents
  plus the metadata area is written (3.52 GiB of 9 GiB on the June layout); the slice holding the LP
  metadata is written **last**. `--super-coverage full` writes everything.
- Misc: the factory's `misc.img` is flashed only if every byte outside the BCB, bootloader_control,
  0x1000 flag and VAB message equals the unit's backup misc, the chosen slot is the only bootable
  one, no OTA flag, no merge status. Same semantics as `factory.py misc_patch` (tested equal).
- init_boot: refused if the ramdisk carries Magisk markers (the lab unit's current `init_boot_b` is
  refused; pass `--init-boot ~/clip_total3_backup/dump_main/init_boot_b.bin`).
- Wipes: metadata and userdata are `formattable` (f2fs) in the stock `fstab.mt6768`, so zeroing the
  first 8 MiB makes first boot format both.

## 5. Offline tests

`flash/tests/run_tests.sh` (results in `flash/tests/RESULTS.txt`): 25 unit tests (seccfg incl. the
real dumps and mtkclient equivalence, misc incl. the real dumps and factory equivalence, GPT, LP,
sparse, redaction, script validation, real-parser parse-check, planner/state, DA-side command edge
paths: check-mode refusal keeps the session, wslice refusals write nothing) and 10 end-to-end tests
of `provision.sh` against `fake_mtkp.py` (real v2 parser, real `clip_ext.py` over a file-backed eMMC):
full pipeline with a dropped backup session, a corrupted write caught in-session, a torn write in a
dropped flash session and resume; re-run = NOOP; restore/relock; wrong unit; wrong hwcode; unknown
seccfg layout; (3,1)+AVB record -> (3,0); fastbootd fallback; dry-run; retry cap; no-device timeout;
adb entry without a human.

## 6. Needs a live test (in this order; each is safe to stop after)

1. `provision.sh deps` (installs the udev rule with sudo if accepted).
2. `provision.sh identify` on the lab unit (adb entry): read-only, ends with `da reboot home`
   -> **first live test of the DA reboot**; if the unit powers off instead, use `--reboot-mode wdt`
   next time (or `off` + POWER press).
3. (part of step 2) `identify` runs the read-only `da seccfgclean check`. Expect
   `CLIP-SECCFG CHECKED lock_state=3 dmverity_flag_0x10=0 hwtype=<V3|V4|V2>` and the line "hash path
   proven on the device ... reproduced byte for byte": the on-device proof that the crypto path
   rebuilds LK's own hash exactly. Nothing is written. If it says REFUSED, stop: `flash` would refuse.
4. `provision.sh backup` (read-only, ~20 min; also dumps boot1/boot2, which resolves STATUS §6 item 10).
5. `da seccfgclean unlock` on the lab unit = NOOP (already 3,0) -> proves the no-op path live.
6. `provision.sh flash --dry-run`, review, then `provision.sh flash` with a lab-image artifact set
   and `--init-boot ~/clip_total3_backup/dump_main/init_boot_b.bin`; watch the unattended boot.
7. `provision.sh verify`.
8. Only on a sacrificial/factory unit: the real unlock from (1,0) (seccfg WROTE-VERIFIED) and, later,
   `restore` (relock). The relock writes the unit's own stock seccfg only after
   `da seccfgclean verifyfile` proves it validates with this unit's key.
9. Fallback rehearsal: `provision.sh flash --super-mode fastbootd` (recovery must honour the misc
   BCB `boot-recovery` / `recovery\n--fastboot\n`; then `fastboot reboot` re-enters BROM).
