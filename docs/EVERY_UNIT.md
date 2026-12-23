# Every unit, start to finish: sealed box → backed up → our AOSP (lab)

The guide to repeat for each Clip Total 3, on any Linux machine where `./kit setup` has run (Arch is the
tested one; see `SETUP_LINUX.md`). You run every command yourself, in a terminal on that machine (the typed
confirmations need one), from the repo folder. About 1.5 hours per unit: ~20 min backup, ~5–10 min build,
~12 min flash, plus charging and checks.

**The one rule: if anything surprises you, stop and ask.** Parts A and B only read the unit and can be
re-run any time. Part D writes it.

**Open incident (2026-12-22): units 1 and 2 stopped turning on after sessions that dropped off USB; cause unknown.
Every plug-in session (Part A too, although it only reads) uses the same entry as those sessions. Until this is
solved: use only a unit you can afford to lose, read its real battery level over adb first (`dumpsys battery`), and
stop at the first drop instead of retrying.**

## Where things are

| What | Where | Does |
|---|---|---|
| `./kit` | this repo | identify, backup, verify, copy, status, carrier, restore to stock (Parts A–B) |
| `./provision.sh` | this repo (code in `provision/`) | build our image from the unit's own backup + the official GSI, flash it, verify it (Parts C–E) |
| Downloads and tools | `~/.cache/total3/` (`./kit setup`) | the AOSP 15 GSI, Android NDK, SDK build-tools, SELinux tools |
| This machine's app key | `~/.config/total3/app-signing.keystore` | signs the POS app; keep it to update the app on units you flashed |
| Per-unit data | `~/clip_units/<unit>/` (0700) | shared by both tools. Never copy it into git. |

Nothing large or proprietary is in the repo: the GSI and the toolchains are downloaded by `./kit setup`
(hash-checked), and the OEM POS daemon is taken from **each unit's own stock firmware** at build time.

Do the whole unit on one machine. If you backed it up on another one, move the unit's folder
(`~/clip_units/<unit>/`, ~11 GB) to the same path here first (never merge two folders of one unit), then
check it: `./kit verify-backup --unit $U --offline`.

## Never

- Never run the stock `mtkp da seccfg unlock` (it bricks the boot into a dm-verity error screen).
- Never start a flash below 50 % battery. BROM sessions do not charge the unit.
- Never run two tools on the cable at once (they share a lock, `~/clip_units/.mtk-runner.lock`).
- Never stop a tool with `pkill -f`. Use `Ctrl-C`, or `kill <pid>` with the exact PID from `ps -eo pid,cmd`.
- Never write ME_ID, SOC_ID, IMEI, IMSI, ICCID, the phone number or MACs into any repo. The unit id
  `k1352-…` is a salted hash and is fine.

## If the machine is remote (SSH)

Run Parts A and D inside `tmux` (`tmux new -s flash`; after a lost connection `tmux attach -t flash`), so that a
dropped SSH connection does not end the command in the middle of a write.

## The plug-in ritual (every BROM session: identify, backup, verify-backup, flash)

1. Unit **OFF**: hold POWER ~10 s if you are not sure. Cable **unplugged from the unit** (the box end stays in).
2. Start the command. Answer its questions.
3. When it prints `>>> HUMAN: PLUG IN the USB cable now`, plug the cable into the unit. **Press no button.**
4. If it prints `Still waiting for the unit`: unplug, **hold POWER ~10 s**, wait 5 s, plug in again.
   (Unit 2, 2026-12-20: the first replug after a session was not seen; this fixed it at once.)
5. Do not touch the unit or the cable until the command says it is done.

## Once per box

- [ ] `./kit setup --install-packages` has run once (`docs/SETUP_LINUX.md`): it ends with
      `flasher check OK` and `doctor OK` (~2 GB of downloads the first time).
- [ ] `./provision.sh deps` ends without FAIL (udev access, ModemManager off, the flasher toolchain).
- [ ] A place for the second copy, ~12 GiB free per unit (for `kit copy`): any folder outside
      `~/clip_units/<unit>/`, for example `~/clip_backups`. An external drive also survives a disk failure.
- [ ] Your logo is on this machine, e.g. `~/logo.png` (PNG at most 720×1600, not interlaced; a smaller
      one is centred on the background colour).

## A. Secure the stock firmware (kit, read-only, ~45 min)

Details and the meaning of every line: `NEW_UNIT_RUNBOOK.md`.

- [ ] **A0 Unbox.** Do not activate it, sign in, or join Wi-Fi. Power it off. Charge it **while off** to 80 %+.
- [ ] **A1** `./kit identify` (2 plug-ins, ~2 min). Write down from its output:
  - the unit id: `identify: unit k1352-…`
  - the slot: `active slot a` or `b`
  - every `WARNING` line. Expected and harmless so far: different hardware ids, a different GPT size (see
    "Known differences" below).
  - `seccfg hash path proven on the device`. Without it, Part D cannot unlock the unit: stop and ask.

  Then set a shell variable for the rest of the guide:
  ```sh
  U=k1352-xxxxxxxxxxxxxxxx    # bash/zsh: the unit id from A1
  ```
  In **fish**: `set U k1352-xxxxxxxxxxxxxxxx`. The slot needs no variable: `./provision.sh` uses the unit's
  own active slot from its backup and prints it (`slot _a: the unit's active slot`); `--slot a|b` overrides.
  Every other command in this guide works the same in fish (`./kit` and `./provision.sh` are bash scripts
  and start bash themselves).
- [ ] **A2** `./kit backup --unit $U` (1 plug-in, ~20 min). A progress bar shows how far it is and the time
  left. Ends with `SHA256SUMS + BACKUP_INFO + KIT_INFO written`.
  Two early USB drops in a row = low battery: it stops; charge, re-run the same command (it resumes).
- [ ] **A3** `./kit verify-backup --unit $U` (1 plug-in, ~3 min). Must say `0 MISMATCH`.
- [ ] **A4** `./kit copy --unit $U --to ~/clip_backups` (a backup of the backup; any folder outside the unit's own)
- [ ] **A5** `./kit status --unit $U` must print `SAFE TO MODIFY THIS UNIT: yes`. **Do not go on without it.**

## B. Carrier (which SIM network, which APN)

- [ ] **B1** Boot the unit (POWER). Dial `*#87233284#` (turns on adb), plug it into the box, tap **Allow** for
      the box's key.
- [ ] **B2** `./kit carrier --unit $U`. It must end with status `decided` and print
      `For the image (required): provision.sh build ... --carrier …/carrier.json`. Note the carrier name,
      MCC/MNC and APN. `carrier.json` is written **whatever the status**: with `unknown-sim`,
      `needs-choice` or `no-stock-entry` the file exists but no build accepts it. Then see `CARRIER.md`
      §3–4 (no adb: give the SIM's MCC+MNC with `--numeric`; several stock APNs: choose with `--apn`) and
      run B2 again.
- [ ] **B3** Power the unit off.

**No `carrier.json` with status `decided`, no build.** There is no default carrier: every build in Part C
is given this unit's `carrier.json` with `--carrier`, whichever carrier it is (AT&T included). Without
`--carrier`, `provision.sh build` stops before the factory runs; with a file that is not `decided`, the
factory stops at its first check. (Unit 2's first image was built before that check, without its
carrier, and booted **without mobile data**: K36.)

## C. Build our image (no device, ~5–10 min)

```sh
grep '"status": "decided"' ~/clip_units/$U/carrier.json   # must print that line (Part B); stop if not
./provision.sh build --unit $U --profile lab --logo ~/logo.png --logo-bg '#000000' \
  --carrier ~/clip_units/$U/carrier.json
```
- **With microG and Aurora Store (optional):** run `python3 setup/fetch.py --microg` once per box, then add
  `--microg` to the build command. The build must print `ok` lines for microG's permissions. No flashed image with
  it has booted yet (2026-12-22): do a lab unit first, and see `MICROG.md` for the checks after the flash.
- `--carrier` is required on every build and every rebuild (also one made only to change the logo); without
  it the build stops before doing anything.
- It prints `build: carrier …/carrier.json`: that must be **this** unit's file. A file from another
  folder gets a `NOTE: --carrier … is not this unit's own …` line: stop and check.
- What it puts together: the official AOSP 15 GSI (from the cache), this unit's own stock vendor/product/
  system_ext/dlkm partitions and its OEM POS daemon (both from its backup, checked against its own signed
  vbmeta), posrelay and the POS app (built by setup), and our policy and config files.
- The lab image pre-authorises this machine's adb key (`~/.android/adbkey.pub`), so adb works after the flash.
  **A lab image gives root to anyone with adb: a lab unit never leaves the lab.**
- [ ] It ends without `ERROR`.
- [ ] `~/clip_units/$U/artifacts/build.log`: the SELinux policy checks are all PASS (incl. seapp/seinfo).
- [ ] `grep -n apns-conf ~/clip_units/$U/artifacts/build.log`: the `ok … apns-conf.xml` lines name **this
      unit's** APN from `carrier.json`. If they name `ott.iot.attmex.mx` and the SIM is not AT&T IoT, the
      wrong carrier file was given: check `carrier.json` (Part B) and build again.
- [ ] Look at `~/clip_units/$U/artifacts/artifacts/logo_preview.png` (open it in any image viewer). That
      is exactly what the unit will show.
- If it stops on a check about the unit's stock firmware (a unit with newer firmware than the ones
  proven), stop and ask: do not work around it.

## D. Flash (writes the unit, ~12 min, 1 plug-in)

- [ ] **D1 Dry run** (writes nothing, touches nothing):
  ```sh
  ./provision.sh flash --unit $U --profile lab --dry-run
  ```
  Read the plan. Expected, in order: `expectunit`, 4× `checkpart`, `seccfgclean unlock` (a locked unit
  goes to (3,0); NOOP if already unlocked), 6 vbmeta, init_boot (the unit's own stock one), the super
  slices, `logo_a` + `logo_b`, misc, metadata/userdata head wipes, power-off.
- [ ] **D2 Charged?** At least 50 % (better 80 %+), charged while off.
- [ ] **D3 The real flash:**
  ```sh
  ./provision.sh flash --unit $U --profile lab
  ```
  It asks `Is the unit charged to more than 50%? Type 'yes'` (no adb to measure it), then
  `DESTRUCTIVE: write … Type 'yes'`. Then the plug-in ritual. Do not touch anything until it prints
  `>>> HUMAN: press POWER …`.
- If an op fails, the script stops before the end. **Re-run the same command**: it resumes with only
  the unverified ops. If the very first write (seccfg) failed, nothing else was written and the unit
  still boots stock.
- [ ] **D4 Boot.** Press POWER 2–3 s. If the screen stays dark, or `lsusb` shows `0e8d:2001` (DA mode),
      hold POWER ~10 s, then press it again. Expect: the orange "unlocked" notice (~5 s), your logo, then
      the first boot runs recovery, which formats the data, then Android starts.

## E. Verify

- [ ] **E1** `./provision.sh verify --unit $U` (over adb, 1–3 min): boot completed, Enforcing, slot, POS
      daemons (xc-posild + posrelay), mobile data, SELinux denials summary.
- [ ] **E2** In the POS Test app: print, chip, swipe, tap, front display.
- [ ] **E3 No mobile data?** First check the build: `build.log` must show this unit's APN (Part C). An image
      built before K37 (without `--carrier`, like unit 2's first image) or from the wrong `carrier.json`
      has no APN for the SIM. The fix is to rebuild with this unit's `carrier.json` and flash again. As a
      stopgap until then, add the APN on the running lab unit as root (the lab `su`; `adb root` does not
      work on this user build), with the values from `carrier.json` (`apn.carrier`, `apn.apn`, `apn.mcc`,
      `apn.mnc`, `apn.type`, `apn.protocol`, `apn.roaming_protocol`):
  ```sh
  adb devices                                  # the unit's serial
  adb -s SERIAL shell 'su 0 content insert --uri content://telephony/carriers \
    --bind name:s:NAME --bind apn:s:APN --bind mcc:s:MCC --bind mnc:s:MNC --bind numeric:s:MCCMNC \
    --bind type:s:TYPE --bind protocol:s:IPV4V6 --bind roaming_protocol:s:IPV4V6 --bind carrier_enabled:i:1'
  adb -s SERIAL shell 'su 0 content query --uri content://telephony/carriers --where "numeric=MCCMNC" --projection _id:apn'
  adb -s SERIAL shell 'dumpsys isub | grep "Logical SIM slot"'                # the SIM's subId (1 on unit 2)
  adb -s SERIAL shell 'su 0 content insert --uri content://telephony/carriers/preferapn/subId/SUBID --bind apn_id:i:ID'   # ID = _id above
  ```
  Data comes up within seconds (`dumpsys connectivity | grep MOBILE`). Read the rows back as root: as `shell`
  the query says `No result found` even when the insert worked. The entry lives in `/data`: a wipe or a
  flash with a data wipe removes it.

## F. Write it down

Append one row per step to `docs/TIMELINE.md` here: date, unit id `k1352-…`, slot, hardware ids,
preloader build stamp, stock firmware build (`kit carrier` prints it), carrier MCC/MNC + APN, what went
differently. Add the unit to "Known differences" below.

## Back to stock, any time

`RESTORE.md` (`kit restore` or `provision.sh restore`, from this unit's own backup; seccfg is relocked last).

## Known differences between units

| | Unit 1 `k1352-6874bf4faf2b075c` | Unit 2 `k1352-e47c62a516d43f54` | Unit 3 `k1352-b743fafd0bcd6ae5` |
|---|---|---|---|
| Active slot | `b` | `a` | `a` (slot `b` all zeros) |
| Preloader build | 20260119-161540 | 20260811-185358 | see its TIMELINE row |
| Hardware ids | var1 0x25 | var1 0x0 (rest equal) | see its TIMELINE row |
| eMMC | `userdata` 48905 MiB | `userdata` 48865 MiB (40 MiB smaller; `mrdump`/`otp`/`flashinfo` shifted; nothing we write moves) | see its TIMELINE row |
| seccfg as delivered | (1,0) in June | (1,0) | (1,0) |
| Carrier | AT&T Mexico IoT, 334/070 | Vialterna/OXIO SIM 334/170, `internet.oxio.com`, roaming on TELCEL 334/020 | see its TIMELINE row |

Units 2 and 3 have only ever used slot `a`: every `_b` partition is all zeros. That is normal for a unit
that never took an OTA. The backup keeps the zeros; the build makes no images for the empty slot and the
flash leaves it alone (K17, K20).

**Proven on unit 2 (2026-12-20, `TIMELINE.md`):** a factory build from newer stock firmware (preloader
20260811), the flasher's clean unlock from a locked (1,0) unit, a flash to slot `a` (91/91 ops) and the
boot into AOSP with adb. The kit's backup, verify-backup and copy have run on a real unit (macOS,
2026-12-20).

**Not yet proven on any unit:** an image built with `--carrier` flashed and seen to attach to mobile data
(unit 2's data works only through the APN added at runtime, K36; its rebuild is pending), and the custom
logo seen on a real screen (not recorded). If one of these stops, that is the place to stop and ask.
