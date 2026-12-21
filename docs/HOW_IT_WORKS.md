# How it works

## 1. Getting in: crash → BROM → kamakiri → DA (June 2026, first unit)

- In a normal boot the Total 3 exposes only the MediaTek **preloader** over USB (`0e8d:2000`). That
  preloader rejects unsigned Download Agents (`DAA_SIG_VERIFY_FAILED 0x7024`) while reporting SBC, SLA and
  DAA as disabled. The chip's secure-boot fuses really are unblown; the rejection is an OEM software policy.
- The method: crash the preloader with a malformed `SEND_DA` so the SoC falls back to the **BootROM**
  (mask ROM, `0e8d:0003`, cannot be patched), run the **kamakiri** payload to lift BROM's memory-access
  restrictions, then upload mtkclient's DA.
- Stock mtkclient takes the exploit path only when the target claims SBC is on. This preloader claims it
  is off, so stock mtkclient uploads straight to the preloader and fails. **Patch 1** adds
  `or os.environ.get("MTK_FORCE_BYPASS") == "1"` to that test (`Library/DA/mtk_da_handler.py`). The
  kit's runner always sets it.
- Crashing to BROM skips the preloader's DRAM initialisation, and the DA's stage 2 runs from DRAM. So
  mtkclient needs the EMI (DRAM) parameters, which it reads from a preloader image given with
  `--preloader`. The first unit's file was made with `mtk dumppreloader` (a kamakiri payload reads the
  preloader out of SRAM, where BROM loaded it). The kit does exactly that as the first step of
  `identify`, so each unit uses its own RAM settings.
- The crash and the session must happen in the same process, and the unit must be caught as it powers
  up: hence "off, unplugged, start, plug in, no buttons". On a running unit with adb, `adb reboot` does
  the same without a human.

## 2. Patch 2: the Clip extensions (December 2026)

New `da` subcommands in `Library/clip_ext.py` (registered in `mtk.py`, dispatched in `mtk_da_handler.py`):
- `da expectunit <unit-id>`: first line of every write session; exits if a different unit is attached
  (the runner also kills the session as soon as a foreign ME_ID appears).
- `da seccfgclean check|unlock|verifyfile`: seccfg handling through the device's own crypto (the seccfg
  hash is hardware-keyed). The kit uses `check` (identify, read-only) and `verifyfile` (restore, before
  relocking).
- `da wslice`: bounded write + read-back + in-session sha256 compare + journal (restore's only write path).
- `da checkpart`, `da reboot`: used by the pipeline.
- The stock `da seccfg unlock` is **blocked** (exit 6) because it sets seccfg+0x10, LK's dm-verity flag.

## 3. The pin

`mtkclient/PIN.json`: upstream `https://github.com/bkerler/mtkclient`, tag `v2.1.4.1`, commit
`5a863eece86fcaa97cb8325cf747e0aae3c307e4`. `build_mtkclient.py`:
1. fetches exactly that commit and refuses another HEAD;
2. lays it out the way the proven copy was laid out (the distro package it came from puts `mtk.py`,
   `stage2.py`, `mtk_gui.py` and `Tools/` inside the `mtkclient/` package directory);
3. requires that tree to hash to `base_tree_sha256` (sha256 over `path NUL sha256(file) LF`, sorted);
4. applies the patches with anchored edits (aborts if an anchor is not found exactly once);
5. requires the four changed files to hash to `patched_sha256` = the lab pipeline's `flash/mtkclient_v2`
   build that ran every session on the first unit.
Verified on 2026-12-19: the kit's build and the lab copy differ in **0** files; the kit's build has 22
extra upstream files (`Tools/*` and `Library/Exploit/test/DA_BR.bin`) that nothing imports.

## 4. Unit identity and secrets

The unit id is `k1352-` + the first 16 hex digits of sha256("clip-total3-unit\0" + ME_ID). The runner
computes it from mtkclient's ME_ID line and redacts that line (and SOC_ID, CID, …) before anything is
logged. mtkclient's `hwparam.json` / `.state` files (raw ids) are deleted after every session.

## 5. The unit directory (shared with `provision.sh`)

```
~/clip_units/<unit>/            0700
  unit.json                     hwcode, seccfg state, active slot, hardware ids, preloaders, copies
  stages.json                   identify / backup / verify-backup (/ restore) completion records
  identify/                     gpt.bin, seccfg_head.bin, misc.bin, boot1.bin, seccfg_check.json
  preloader/                    preloader_sram_dump.bin (used), preloader_boot1.bin (from eMMC boot1)
  backup/                       <partition>.bin x 52, gpt.bin, gpt_backup.bin, boot1/boot2.bin,
                                SHA256SUMS, BACKUP_INFO, KIT_INFO        (docs/BACKUP_FORMAT.md, v1)
  verify/<time>/report.json     verify-backup results (the re-read data is deleted)
  sessions/<name>/              per-session redacted logs, generated .mtks scripts, journals
  carrier.json, carrier_report.txt
  logs/                         console transcripts
```
`provision.sh` (the `total3` pipeline) reads `unit.json` (preloader), `stages.json` (backup done) and
`backup/` directly, so after the kit it continues at `build`. It takes `carrier.json` only when given as
`build --carrier ~/clip_units/<unit>/carrier.json`, which is required: there is no default carrier (K37).

## 6. Why a second session for verification

`backup` already reads critical small partitions twice in one session. `verify-backup` adds an
independent session: it re-checks the files as they are on disk after assembly (super is assembled from
256 MiB chunks), covers nvram (65 MiB, above the double-read limit) and the modem images, and confirms
that the device was not changed between the sessions.

## 7. What is not backed up

`userdata` (~48 GiB, file-based encrypted with keys bound to the device; a factory reset recreates it)
and `mrdump` (crash dump area). RPMB (the replay-protected eMMC area) is not readable this way and is
never written by anything in this project.
