# New unit, day 1: secure the stock firmware before anything else

Goal: a factory-fresh Clip Total 3 goes from "in the box" to "backed up, verified on the device, copied
to a second place", **without anything being written to it**, and preferably without it ever booting
Android first. Budget about 45 minutes, most of it the 20-minute backup.

Rule of the day: **if anything surprises you, stop.** Every command here except `restore` is read-only
and can simply be re-run later; a wrong guess cannot be undone.

## 0. Before the unit arrives

- [ ] `./kit doctor` ends with `doctor OK` (see `SETUP_LINUX.md`; on a Mac `SETUP_MACOS.md`), and
      `tests/run_tests.sh` passes.
- [ ] `df -h ~/clip_units`: at least 40 GiB free. A place for the second copy has 12 GiB free: any folder outside
      `~/clip_units/<unit>/` (another disk also survives a disk failure).
- [ ] No other mtk/provision process is running (`doctor` checks this; never stop one with a pattern,
      only by its exact PID from `ps -eo pid,cmd`).

## 1. Unboxing (no Android boot)

- [ ] Do **not** activate it, sign in, or put it on Wi-Fi. The stock image has an OTA/MDM client and a
      SIM with data, so a first boot can start changing the unit. The backup should capture exactly what
      arrived. (The first unit's June dump already contained a pending A/B update snapshot.)
- [ ] If it arrived **on**, power it off: hold POWER, choose power off (or hold POWER ~10 s).
- [ ] Charge it **while off** on its own charger (or a good USB-C charger) until the charging screen
      shows clearly more than 50 %, ideally 80 %+. BROM sessions do not charge it.
- [ ] Look at the label/box: note the model (K1352), anything that says the carrier, the SIM tray.
      Do not write serials or IMEIs into any repo.

## 2. `./kit identify` (2 plug-ins, ~2 minutes, read-only)

1. Unit **OFF**, USB cable **unplugged** from the unit (keep it plugged into the box).
2. Run `./kit identify`. Press Enter when it asks whether the unit is off and unplugged.
3. When you see `>>> HUMAN: PLUG IN the USB cable now. Do NOT press any button.`, plug it in. No buttons.
4. First session: the unit's own preloader is dumped from SRAM (`dumped preloader: …`).
5. It asks again: **unplug**, make sure the screen is dark (hold POWER ~10 s if not), Enter, plug in when told.
6. Second session: GPT, seccfg, misc and boot1 are read, plus a read-only seccfg hash check.

Expected (read every line):
- `caught the unit: hwcode 0x707`. Anything else is **not a Total 3**: stop.
- `identify: unit k1352-xxxxxxxxxxxxxxxx`: write this unit id down (it is a salted hash, safe to note).
- `seccfg is LOCKED (1): a factory-stock unit` (expected for a new unit).
- `hardware ids match the reference unit`. If it says they **differ**, the method may still work (the
  first unit's ids were HW subcode 0x8a00, HW Ver 0xca00, SW Ver 0x0). Continue only if everything else
  looks normal, and write the difference into `docs/TIMELINE.md`.
- The preloader lines: `sram_dump`, `boot1` (and `reference` on the lab box), with build stamps. A new
  build stamp is normal and interesting: note it.
- `seccfg hash path proven on the device …` is good. A REFUSED/UNKNOWN there does not block the backup;
  it only matters later, for an unlock by `provision.sh`.

Stop conditions and fixes:
- `DRAM setup failed` or `the DA stalled after the catch`: the preloader does not fit this unit's RAM.
  Re-run `./kit identify --dump-preloader`. If that keeps failing, try the reference file:
  `./kit identify --no-dump-preloader --preloader /path/to/preloader_r2351_kozen_b1_payclip.bin`.
- Never caught (`Still waiting for the unit`): see `TROUBLESHOOTING.md` §1 (cable, port, ModemManager, udev).
- `preloader dump failed`: same as above, and see TROUBLESHOOTING §2.

## 3. `./kit backup` (1 plug-in, ~20 minutes, read-only)

Same ritual: unit off, unplugged → `./kit backup` → Enter → plug in when told → **do not touch anything**
until it says `backup complete`. It reads ~10.5 GiB at ~10 MB/s: 52 partitions (all but `userdata` and
`mrdump`), boot1/boot2 and both GPT copies. Critical small partitions are read twice and compared.

- A progress bar shows the percent, GiB read, reads done, speed, time left and the partition being read
  (redrawn in place on a terminal; a line every 30 s in a log; `--progress-every N` changes it, 0 turns it
  off). Nothing appears until the unit is caught, so the PLUG IN prompt stays visible.
- A USB drop mid-way is handled: the runner re-catches the unit and resumes with only the missing reads.
- **Two early drops in a row = low battery.** It stops by itself. Charge 30–60 min and re-run the same command.
- At the end: `SHA256SUMS + BACKUP_INFO + KIT_INFO written`, then `>>> HUMAN: UNPLUG the USB cable.`

Do not boot the unit between `backup` and `verify-backup`.

## 4. `./kit verify-backup` (1 plug-in, ~2–3 minutes, read-only)

A second, independent session re-reads every small partition, nvram, both modem images and the first
64 MiB of super, and compares them with the files on disk (nothing re-read is kept).

Expected: `verify-backup: N identical, 0 volatile changed [], 0 MISMATCH []`.
- `MISMATCH` in a non-volatile partition: **do not modify the unit.** Re-run `./kit backup --force` (a
  complete fresh backup; the old one is kept as `backup.prev-<time>`), then verify again. Investigate
  before going further.
- **Do the backup before you ever boot Android** (`kit carrier` boots it). After a boot, volatile
  partitions (nvdata, nvcfg, misc, …) differ from the backup; that is expected, and `--force` is not needed
  for it.
- `volatile changed` (expdb, misc, nvdata, …): normal only if the unit booted since the backup.
- Paranoid mode: `./kit verify-backup --full` re-reads everything (~20 min).

## 5. `./kit copy --to /some/other/path`

A backup of the backup. Copies the backup, the identify data and the preloaders to `<path>/<unit-id>/`,
re-hashes every file against SHA256SUMS and records the copy. Any folder outside the unit's own folder
counts, on the same disk or not; a copy on another disk also survives a disk failure. Any time later,
without the unit: `./kit verify-backup --backup-dir <path>/<unit-id>/backup`.

## 6. `./kit status`

It must print `SAFE TO MODIFY THIS UNIT: yes`: a backup, verified on the device, plus a verified copy at
another path (step 5).

## 7. `./kit carrier` (which SIM network, which APN)

The new unit reportedly uses a different carrier than the first one (AT&T Mexico IoT, 334/070,
APN `ott.iot.attmex.mx`). `docs/CARRIER.md` explains it all; the short version:

1. `./kit carrier`: reads the stock APN list from the backup and the stock firmware build. Without the
   SIM's MCC+MNC it lists the stock default APNs for Mexico (status `unknown-sim`).
2. Get the SIM's MCC+MNC. Easiest, now that the backup is safe: boot the unit (POWER), dial
   `*#87233284#` to enable adb, plug into the box and tap **Allow** for the box's key, then
   `./kit carrier` again (it reads `gsm.sim.operator.numeric` over adb, read-only).
3. Or pass it yourself: `./kit carrier --numeric 334xxx`.
4. It writes `~/clip_units/<unit>/carrier.json`. Only status `decided` can be built. With `unknown-sim`,
   `needs-choice` or `no-stock-entry` the file is written too, but the build refuses it: do step 2 or 3,
   or choose among the stock APNs with `--apn`, and run it again.
   Every image build needs this file (`provision.sh build --carrier`): there is no default carrier.

## 8. Write down what you learned (no per-unit secrets)

Append to `docs/TIMELINE.md` of this repo: date, unit id `k1352-…`, hardware ids, preloader build
stamps, stock firmware build (`kit carrier` prints it), seccfg state, carrier MCC/MNC + APN, anything
that went differently. Never: ME_ID, SOC_ID, CID, IMEI, IMSI, ICCID, phone number, MACs, backup files.

## 9. Then

The whole path for every unit, including build, flash and verify: **`EVERY_UNIT.md`**.

The unit is secured. Changing it is the `total3` pipeline's job (`provision.sh`, which reads this same
`~/clip_units/<unit>/` directory and skips its own backup). The carrier goes into the image build with
`provision.sh build --carrier ~/clip_units/<unit>/carrier.json` (required; `CARRIER.md` §5). To go back to stock at any time:
`docs/RESTORE.md`.
