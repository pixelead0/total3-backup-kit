# Guide: from a stock unit to our AOSP image, with a Mac and a Linux build machine

This is the route for when the cable is on a **Mac**. The Mac talks to the unit (backup, flash, verify).
The image is built on a **Linux x86_64 machine**, in a container, because the image factory does not run on
macOS. This route ran on 2026-12-20 on one unit (factory fresh, slot `a` in use, slot `b` never used, a SIM
of a carrier other than AT&T IoT). One difference: that flash ran with `--yes --force-low-battery`, because
there was no adb to measure the battery and the user vouched for the charge. Do not copy those options.

**Open incident (2026-12-22): two units stopped turning on after sessions that dropped off USB; the cause is
unknown.** Until it is solved: use only a unit you can afford to lose, read its real battery level over adb
first (`adb shell dumpsys battery`), and **stop at the first USB drop instead of retrying**
([TROUBLESHOOTING.md](TROUBLESHOOTING.md) §5).

On a Linux machine with the cable, use [EVERY_UNIT.md](EVERY_UNIT.md) instead: everything runs there.
Read [HARD_RULES.md](HARD_RULES.md) once before the first device session; it is binding.

```
 Mac (has the USB cable)                       Linux x86_64 (no device)
 ------------------------                      ------------------------
 1 setup (backup side)                         2 container image + full setup
 3 identify, backup, verify-backup
 4 copy, carrier, status
        unit folder  ───── rsync ─────────────▶
                                               5 build
        artifacts/   ◀──── rsync ─────────────
 6 flash --dry-run, flash
 7 verify
```

Time, with the downloads: about 2 hours the first time, about 1 hour for each further unit.
Of that the unit is in a BROM session three times: 1–2 min, 20 min and 5 min before the flash, then 15 min.
**The battery does not charge during a BROM session.** Start above 50 %, better 80 %, charged while off.

Conventions: `U` is the unit id the kit prints (`k1352-…`, 16 hex digits), `L` is the ssh name of the
Linux machine.

```sh
U=k1352-0123456789abcdef
L=buildbox
```

## The plug-in ritual

Every device session (identify, backup, verify-backup, flash) starts the same way:

1. Unit **off** (hold POWER ~10 s if unsure) and the cable **unplugged from the unit**. The Mac end stays in.
2. Start the command.
3. When it prints `>>> HUMAN: PLUG IN the USB cable now`, plug the cable into the unit. **Press no button.**
4. If it prints `Still waiting for the unit`: unplug, hold POWER ~10 s, wait 5 s, plug in again.
5. Do not touch the unit or the cable until the command says it is done.

## 1. The Mac, once

Details and the reasons: [SETUP_MACOS.md](SETUP_MACOS.md).

```sh
brew install libusb android-platform-tools erofs-utils e2fsprogs lz4
KIT_BASE_PYTHON=/path/to/a/stable/python3 ./kit setup     # not Homebrew's python: its path changes
```

- [ ] It ends with `doctor OK`. Three WARN lines are normal: no reference preloader, `restore` not proven
      on macOS, and the units folder not on an encrypted volume (if FileVault is off).
- On a Mac `./kit setup` installs the backup side only and says so. That is expected.

## 2. The Linux machine, once

It needs Docker (or podman), about 10 GB for the image and the downloads, and about 20 GB per unit.
Nothing is installed on the host itself. Details: [../setup/container/README.md](../setup/container/README.md).

Put a copy of the repo there. Use a fresh copy, not the Mac's checkout: `.venv/` and `build/` are per OS.

```sh
ssh $L 'mkdir -p ~/total3/home/Code ~/total3/home/.android'
git ls-files | rsync -a --files-from=- . $L:total3/home/Code/total3-backup-kit/
rsync -a ~/.android/adbkey.pub $L:total3/home/.android/      # the PUBLIC key only
```

The lab image trusts the adb key it finds at build time. Copying the Mac's public key is what makes adb
work from the Mac after the flash. If the Mac has no `~/.android/adbkey.pub` yet, run `adb keygen
~/.android/adbkey` first.

Then, on the Linux machine, a small wrapper so that the container sees the same home path as the Mac.
The unit's files record absolute paths; with the same path on both sides nothing has to be rewritten.

```sh
ssh $L 'cat > ~/total3/run.sh' <<EOF
#!/usr/bin/env bash
export TOTAL3_HOST_HOME=\$HOME/total3/home TOTAL3_IN_HOME=$HOME
exec "\$HOME/total3/home/Code/total3-backup-kit/setup/container/run.sh" "\$@"
EOF
ssh $L 'chmod +x ~/total3/run.sh && ~/total3/run.sh ./kit setup'
```

The first run builds the image (Arch Linux) and downloads the GSI, the NDK, the SDK parts and the SELinux
sources, each checked against a pinned hash. It takes 10–20 minutes.

- [ ] The log shows `flasher check OK`.
- The run then ends with **one FAIL, `udev access to 0e8d`**, and a non-zero exit. That is expected: there
  is no USB inside the container, and `build` does not need it.
- It also creates the key that signs the POS app, in `~/total3/home/.config/total3/` on the Linux machine.
  **Keep that file.** An image built with another key carries an app that cannot update the old one.

To rebuild the image later: `make image`, or `make image-rebuild` for a build from scratch.

## 3. Read the unit (Mac, read-only)

Each of these is one plug-in ritual. Nothing is written to the unit.

```sh
./kit identify          # two short sessions: the unit's own preloader, then GPT, seccfg, misc
```

- [ ] It prints the unit id. Set `U` to it. Confirm it is the unit you think it is.
- `identify` needs two plug-ins, one per session. Unplug between them when it asks.

```sh
./kit backup --unit $U          # ~20 min, 11 GiB, a progress bar
./kit verify-backup --unit $U   # ~5 min: re-reads the small partitions and compares
```

- [ ] `backup` ends without `ERROR`. A unit that never took an update has an all-zero other slot; the kit
      says so and accepts it.
- [ ] `verify-backup` reports `0 MISMATCH`.
- After each session the unit is off. Leave it off, or press POWER to boot stock again.

## 4. Second copy, carrier, gate (Mac)

```sh
./kit copy --unit $U --to ~/clip_units_copy     # any path outside the unit's folder; hashes re-checked
```

For the carrier the kit needs the SIM's network code. The simplest way is the running stock unit:
boot it, dial `*#87233284#` (this turns adb on), plug it into the Mac, accept the adb key on its screen, then:

```sh
./kit carrier --unit $U
```

- [ ] It prints `status: decided` and the chosen APN, and writes `carrier.json` in the unit's folder.
- `status: unknown-sim` means it could not read the SIM (no adb). Give the code by hand:
  `./kit carrier --unit $U --numeric 334020`. More in [CARRIER.md](CARRIER.md).
- The stock firmware may switch adb off again after a while. Run the command promptly.

```sh
./kit status --unit $U
```

- [ ] `SAFE TO MODIFY THIS UNIT: yes`. Do not go on without it.

## 5. Build the image (Linux machine, no device)

Send the unit's folder, with the staging folder that holds its preloader, and check the hashes there:

```sh
rsync -a ~/clip_units/$U ~/clip_units/.staging $L:total3/home/clip_units/
ssh $L "cd ~/total3/home/clip_units/$U/backup && sha256sum -c --quiet SHA256SUMS && echo backup OK"
```

Build (5 minutes):

```sh
ssh $L "~/total3/run.sh ./provision.sh build --unit $U --profile lab \
  --carrier $HOME/clip_units/$U/carrier.json" | tee build.log
```

- [ ] The last line is `build OK: init_boot, misc, super, vbmeta_…`.
- [ ] `NOTE: carrier from …` near the top shows the APN from your `carrier.json`.
- Two more `NOTE` lines say the app's hash and certificate differ from the reviewed ones. That is this
  machine's own signing key, and expected.
- The slot is the unit's own active slot. For a unit with an empty other slot the log says
  `slot _b is empty … no vbmeta images for it`, and the flash will leave that slot alone.
- `--profile lab` gives root to anyone with adb, and lets every installed app use the card readers, the
  printer, the front display and the PED commands ([POS_APPS.md](POS_APPS.md)). **A lab unit never leaves the lab.** Use `--profile clean`
  for a unit that will.
- If it stops on a check about the unit's stock firmware, stop and ask. Do not work around it.

Bring the result back and check it:

```sh
rsync -aH $L:total3/home/clip_units/$U/artifacts/ ~/clip_units/$U/artifacts/
( cd ~/clip_units/$U/artifacts/artifacts && shasum -a 256 -c SHA256SUMS )
```

- [ ] Every line says `OK`.

## 6. Flash (Mac, writes the unit, ~15 min)

First the plan. This writes nothing and touches nothing:

```sh
./provision.sh flash --unit $U --profile lab --dry-run
```

- [ ] Read it. In order: `expectunit`, four `checkpart` (read-only checks against the backup),
      `seccfgclean unlock`, the vbmeta images of the slot, `init_boot`, the `super` slices, `misc`, the
      head wipes of `metadata` and `userdata`, power-off.
- The two `provision: note:` lines about missing downloads are about `build`. Ignore them on the Mac.

Then the real one. **This erases the unit's data and leaves the bootloader unlocked.**

```sh
./provision.sh flash --unit $U --profile lab
```

It asks two questions (`Is the unit charged to more than 50%?`, then `DESTRUCTIVE: write …`), then runs
the plug-in ritual. If the unit is booted with adb on, it measures the battery and reboots the unit into
BROM itself.

- [ ] `[flash] verified N/N ops` and `device_matches_build=True`.
- If the unit **drops off USB**, stop there: unplug it, answer the prompt with Ctrl-C, and do not start another
  session (the open incident above). For any other failure the same command resumes with the operations that
  were not verified, but read the error first. If the very first write (seccfg) failed, nothing else was written and the unit
  still boots stock.
- It ends by powering the unit off and prints `>>> HUMAN: press POWER`. **Press POWER 2–3 s. If the screen
  stays dark, hold POWER ~10 s, release, and press again.** On the first unit flashed this way the short
  press did nothing and the long one worked.
- Expect an orange "unlocked" notice for ~5 s, then the boot. The first boot formats the data and takes
  1–2 minutes longer.

## 7. Verify (Mac)

Keep the cable in. **Wait about a minute after the home screen appears**, then:

```sh
./provision.sh verify --unit $U --profile lab
```

- [ ] Ten `[OK  ]` lines and `verify OK`: boot completed, SELinux enforcing, slot, lights and health
      services, the serial port, the two POS daemons, mobile data, ping.
- Run too early, `data_connected` and `ping` fail because the modem has not attached yet. Run it again.
- If they still fail after a few minutes, look at the SIM and the APN:
  ```sh
  adb shell getprop gsm.sim.operator.numeric
  adb shell content query --uri content://telephony/carriers/preferapn --projection name:apn:numeric
  ```
  The APN must be the one in `carrier.json`.
- Then, in the POS Test app on the unit: print, chip, swipe, tap, front display.

## 8. Write it down

Append a row per step to [TIMELINE.md](TIMELINE.md): date, what ran, what it printed, what went
differently. No unit ids, serials or other per-unit values in git; the pre-commit hook checks.

## Back to stock

[RESTORE.md](RESTORE.md): `./kit restore` or `./provision.sh restore`, from the unit's own backup.
**`restore` has not run end to end on any host yet.** Until it has, treat the flash as one-way and keep
both copies of the backup.

## Shortcuts

`make help` lists them. The ones for this guide:

| Where | Command | Does |
|---|---|---|
| Mac | `make secure TO=~/clip_units_copy` | backup → verify → copy → carrier → status |
| Mac | `make flash-dry UNIT=$U` | the flash plan, nothing written |
| Linux | `make image` / `make image-rebuild` | build the container image |
| Linux | `make container-setup` | the full setup inside the container |
| Linux | `make container-test` | the kit's and the flasher's offline tests |

`flash` and `restore` have no `make` target on purpose: they write to the unit.
`make container-build` uses the host's own home path inside the container; with the wrapper of step 2
(another home path) call `~/total3/run.sh ./provision.sh build …` as shown in step 5.

## When something goes wrong

| What you see | What it is | What to do |
|---|---|---|
| `Still waiting for the unit` | the unit was not fully off, or the replug was not seen | unplug, hold POWER ~10 s, wait 5 s, plug in |
| `battery gate: …` | adb measured less than 50 % | charge with the unit off, run again |
| the unit drops off USB during a session | unknown (the open incident above) | stop: no more sessions on this unit or another until the cause is known |
| `kit doctor` on the Mac: `other mtkclient running` | a session is still alive | let it finish; never start a second one |
| build: `unrecognized arguments: --carrier` or `unknown argument: --carrier` | an old checkout on the Linux machine | copy the repo again (step 2) |
| build: `avbtool cannot parse vbmeta_b.bin` | the same, before the empty-slot fix | copy the repo again (step 2) |
| container: `udev access to 0e8d` FAIL | no USB in the container | nothing; `flasher check OK` is what counts |
| flasher tests: every session "stopped after 2 consecutive early USB drops" | an old checkout: the fake tools ran with the system python | copy the repo again |
| after the flash the screen stays dark | the short POWER press was not enough | hold POWER ~10 s, release, press again; if still dark, 10–15 min on a wall charger |
| `verify`: `data_connected` FAIL right after boot | the modem has not attached yet | wait a minute, run it again |

More: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
