# Restore: putting the stock firmware back

`./kit restore` is the **only** command in this kit that writes to the unit. It is the lab pipeline's
`provision.sh restore`, carried over unchanged in substance. **It has never been run end to end on a
real unit, by anyone.** Treat the first real restore as an experiment: plan it, charge the unit, read
every line, and keep the June-style full backup safe.

## 1. When

- To return a unit to the exact state it arrived in (sell it, return it, start over).
- After `provision.sh` changed it (the AOSP port) and you want stock back.
- Not as a debugging step: a failed flash is resumed by re-running the same `provision.sh` command.

## 2. What it writes, in order

1. Verifies every backup file against SHA256SUMS (super included). Any mismatch: refuses.
2. Battery gate (`--min-battery 50%,3.8V` via adb; without adb you must confirm the charge).
3. Asks you to type `yes` (DESTRUCTIVE … and RELOCK seccfg).
4. One BROM session (resumable), every write verified in-session (read back + sha256), compare-before-write
   so unchanged slices are skipped:
   - the six `vbmeta*`, `lk_a/b`, `boot_a/b`, `vendor_boot_a/b`, `dtbo_a/b`, `init_boot_a/b`, `tee_a/b`,
     `gz_a/b`, `scp_a/b`, `sspm_a/b`, `spmfw_a/b`, `md1img_a/b`, **`logo_a/b`**, `super`, `misc`;
   - zeroes the first 8 MiB of `metadata` and `userdata` (stock then factory-resets /data on first boot);
   - **`seccfg` last**, and only after `da seccfgclean verifyfile` proved that the backup's seccfg validates
     with this unit's hardware key. That relocks the bootloader (lock_state 1) if the unit came locked.
5. A clean power-off. Then **press POWER** (hold ~10 s first if `lsusb` shows `0e8d:2001`).

Options: `--keep-unlocked` (do not restore seccfg: everything else stock, bootloader stays unlocked),
`--full` (every backed-up partition except gpt/preloader/boot1/boot2/otp/flashinfo/expdb/mrdump/
seccfg/metadata/userdata), `--with-calibration` (with `--full`: also nvram, nvdata, nvcfg, protect1/2,
proinfo; only if those were damaged: they hold the radio calibration and identity), `--dry-run`
(prints every script line, executes nothing: **always do this first**).

Never written by anything: gpt, preloader, boot1, boot2, otp, flashinfo.

## 3. Procedure

```sh
./kit status                       # the backup and its verification
./kit verify-backup --offline      # files still intact
./kit restore --dry-run            # read the plan
# charge the unit > 50 %, then unit OFF and UNPLUGGED:
./kit restore                      # type 'yes'; plug in when told; ~35 min (super is 9 GiB)
```

First boot: the stock firmware formats `/data` (factory reset), then boots normally. If it shows a
dm-verity or "power off in 5 s" screen, do **not** retry blindly: see `total3` docs (PROCEDURES §3) and
TROUBLESHOOTING §6.

## 4. Why seccfg last, and why never the stock unlock

- The preloader enforces signatures only when seccfg says locked. If seccfg were relocked while any
  non-stock partition remained, the unit would refuse to boot. Hence: everything stock first, seccfg last.
- `verifyfile` matters because the seccfg hash is hardware-keyed: a seccfg from another unit (or a corrupt
  one) would not validate and would brick the boot chain.
- **Never run mtkclient's stock `da seccfg unlock`.** It writes seccfg+0x10=1, which this LK reads as
  dm-verity corruption and powers off on every boot. The kit's mtkclient blocks it (exit 6). Unlocking is
  `provision.sh`'s `da seccfgclean unlock`, not this kit's business.

## 5. The first unit (k1352-6874bf4faf2b075c)

Its stock copy is the June 2026 full dump on the lab box (`~/clip_total3_backup/dump_main/`, imported into
its unit directory). That is the only stock copy of that unit: never overwrite it. Its slot A holds no
stock firmware.
