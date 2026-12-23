# Setting up a Mac

The kit detects macOS by itself (`uname -s` = `Darwin`, `sys.platform == "darwin"`) and applies the macOS
branches; nothing changes on Linux. Checked on macOS 27.0.1, Apple silicon (arm64), 2026-12-20.

The whole route for one unit, step by step (Mac for the device, a Linux machine for the build):
[GUIDE_MAC_AND_LINUX.md](GUIDE_MAC_AND_LINUX.md).

**What is proven on macOS and what is not** (2026-12-20)

| | State |
|---|---|
| `./kit setup`, `./kit doctor` | work: `doctor OK` |
| `tests/run_tests.sh` (offline, fake device) | pass |
| `carrier`, `copy`, `status`, `verify-backup --offline` on real backups | host-independent code, covered by the offline tests |
| `identify` (two read-only BROM sessions) | **proven on a unit**: preloader dumped from SRAM in 25 s, DA session in 1 min 06 s (GPT, seccfg, misc, boot1, seccfg hash check) |
| `backup` | **proven on a unit**: 116 reads, 11.0 GiB in 20 min 03 s (about 10 MB/s), one attempt |
| `verify-backup` | **proven on a unit**: 49 reads, 1.2 GiB in 4 min 53 s, 49 identical, 0 mismatch |
| `./provision.sh flash` (writes the unit) | **proven on a unit**: 90 of 90 ops verified, 2.6 GiB in one 15 min 04 s session (clean seccfg unlock, 3 vbmeta, init_boot, `super` in 83 slices, misc, head wipes); the unit booted the image |
| `./provision.sh verify` | **proven on a unit**: all 10 lab checks OK (run it a minute after boot: the first try, seconds after boot, failed only the two mobile-data checks) |
| `./provision.sh build`, the flasher half of `./kit setup` | not on macOS: Linux x86_64. Build on a Linux machine or in the container (`setup/container/README.md`), then copy `artifacts/` back (§6) |
| `restore` | never run end to end on any host; do not make a Mac its first run |

The Linux lab box stays the reference host. `doctor` on macOS prints a WARN line with this state.

## 1. Packages (Homebrew, no sudo)

```sh
brew install libusb android-platform-tools erofs-utils e2fsprogs lz4
```

`./kit setup` checks for them and prints this command; `./kit setup --install-packages` runs it after asking.
`git` comes with the Xcode command line tools. There is no `lsusb` on macOS and none is needed: the kit
reads the USB modes from the I/O Registry (`ioreg`, part of the system).

Two things Homebrew does not put where programs look, both handled by `setup/host_env.sh` (sourced by
`kit`, `bin/mtkp`, `setup/setup.sh` and `tests/run_tests.sh`):
- `libusb` lives in `/opt/homebrew/lib` (Intel: `/usr/local/lib`), which is not always on the dyld search
  path: the file adds it to `DYLD_FALLBACK_LIBRARY_PATH`.
- `e2fsprogs` is keg-only, so `debugfs` is not in `PATH`: the file appends `…/opt/e2fsprogs/sbin`.

## 2. Python

Any Python ≥ 3.9 at a **stable path**. Do not build the venv from Homebrew's Python: its real path is
under `Cellar/<version>/` and changes with every `brew upgrade`, which breaks the venv (setup warns).
Use conda or the python.org installer and point `KIT_BASE_PYTHON` at it:

```sh
conda create -n total3-backup-kit python=3.13
KIT_BASE_PYTHON=/opt/miniconda3/envs/total3-backup-kit/bin/python ./kit setup
```

`KIT_BASE_PYTHON` only matters when `.venv/` is created; afterwards the kit always runs `.venv/bin/python3`.
The pinned packages are the same as on Linux (`setup/requirements.txt`).

## 3. What differs from Linux

| Linux | macOS |
|---|---|
| udev rule for `0e8d` (`doctor --fix`) | none needed: a user process opens the device through libusb |
| ModemManager / brltty must be off | do not exist |
| `lsusb \| grep 0e8d` | `ioreg -p IOUSB -l -w 0 \| grep -B8 -A8 '"idVendor" = 3725'` (3725 = 0x0e8d; `idProduct` 8192 = `2000` preloader, 3 = `0003` BROM, 8193 = `2001` DA) |
| encrypted volume check: `findmnt` (LUKS) | `diskutil info`: FileVault on the volume that holds `~/clip_units` |
| `sudo` for packages | Homebrew, no sudo |
| `doctor --fix` | nothing to fix on macOS |

Never run the kit with sudo on either system.

## 4. Check

```sh
./kit doctor            # must end with: doctor OK
tests/run_tests.sh      # about 3 minutes, no device
```

Expected WARN lines on a Mac: "reference preloader: none" (fine), "BROM sessions on macOS" (the state in the table above), and the encrypted-volume line if FileVault is off.

## 5. Device sessions on a Mac: the interface claim

On macOS `bin/mtkp` starts mtkclient through `lib/mtkp_darwin.py`. Without it the exploit stops like this
(first attempt, 2026-12-20):

```
PLTools - Kamakiri / DA Run
Exploitation - Kamakiri Run
USB CORE ERROR
[Errno 13] Access denied (insufficient permissions)
PLTools - Error on sending payload: …/payloads/generic_preloader_dump_payload.bin
```

The cause is not macOS refusing the exploit. pyusb claims the target interface before every control
transfer addressed to an interface; the unit's CDC control interface (interface 0) belongs to the macOS
serial driver, and a normal user cannot take it, so the claim fails before anything is sent. macOS does
not need the claim for a control transfer. The launcher repeats such a transfer once without the claim,
starting at the exploit's first request (`0xA1`); the handshake before it is left exactly as it is.
With it the log shows one line, `mtkp(macOS): interface claim refused (Errno 13); sending the control
transfer without the claim`, and then `Successfully sent payload`. The pinned mtkclient is not modified.
`KIT_MAC_USB_SHIM=0` runs mtkclient directly (to reproduce the failure).

Practical notes from the first sessions:
- Between two sessions the unit must be **unplugged and off**. If it is still on the cable when the next
  session starts, mtkclient exits at once with `Please disconnect, start mtkclient and reconnect` and the
  runner uses up its attempts in a second. With `--yes`, give yourself time: `--unplug-grace 40`.
- Ctrl-C stops the kit and its mtkclient (read-only commands). A unit left in BROM does not charge:
  unplug it and hold POWER ~10 s.
- Plug the unit directly into the Mac. All of `HARD_RULES.md` applies unchanged.

## 6. Our image for a unit secured on the Mac

**Apple silicon, 2026-12-22:** the container image did not build under OrbStack: pacman's sandbox fails under
emulation (`error restricting syscalls via seccomp: 22`). Use a Linux x86_64 machine there.

The **image factory** (`./provision.sh build`) does not run on macOS (no `lpmake`/`avbtool`/setools packages; the
pinned NDK and SDK build-tools are Linux x86_64 builds); `./provision.sh flash` and `verify` do. On the Mac, take the unit through `./kit carrier --unit $U`: it must
end with status `decided` (`EVERY_UNIT.md` Part B). Its `carrier.json` lies in the unit folder next to the
backup.

Then copy the **whole** unit folder (`~/clip_units/<unit>/`: the backup with its `SHA256SUMS`, and
`carrier.json`) to a Linux x86_64 machine or into the container (`setup/container/README.md`), check it
there with `./kit verify-backup --unit $U --offline`, and build:

```sh
./provision.sh build --unit $U --profile lab --carrier ~/clip_units/$U/carrier.json
```

`--carrier` is required: there is no default carrier (K37). A unit folder copied without `carrier.json`
cannot be built; run `./kit carrier --unit $U` again where the backup is.
