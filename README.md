# total3-backup-kit

**Back up a Clip Total 3 POS terminal's original firmware, then replace it with the official AOSP 15 GSI
built against that unit's own stock firmware, and be able to put the original back.** Linux (x86_64) is
the reference host and the only one that builds the image; the backup side (`./kit`) also runs on macOS, where
`identify`, `backup`, `verify-backup` and `./provision.sh flash`/`verify` are proven and `restore` is not ([docs/SETUP_MACOS.md](docs/SETUP_MACOS.md)).
One device model only: the Clip "Total 3" (Kozen K1352, MediaTek MT6768, eMMC, Android 15,
Virtual A/B). It is not for the Total 2, the P8 (MT6765) or anything else.

Two tools in one repo, sharing one per-unit folder:
- **`./kit`**: secure a factory-fresh unit first, all read-only (identify, backup, device verify, a second
  copy, the `status` gate), detect the carrier, and restore stock.
- **`./provision.sh`** (code in `provision/`): build our image for one unit from that unit's own backup
  and the official GSI, flash it over BROM, verify it. The OEM's POS daemon comes from the unit's own
  stock system image; the GSI and the toolchains are downloaded by `./kit setup`, checked by hash.
  Nothing proprietary or binary is in the repo.

The step-by-step guide for every unit, from the sealed box to the flashed image: **[docs/EVERY_UNIT.md](docs/EVERY_UNIT.md)**.
With the cable on a Mac and the build on a Linux machine: **[docs/GUIDE_MAC_AND_LINUX.md](docs/GUIDE_MAC_AND_LINUX.md)**.

## Quick start (a new unit, a fresh Linux box)

```sh
git clone <this repo> total3-backup-kit && cd total3-backup-kit
./kit setup --install-packages     # packages (asks before sudo), venv, patched mtkclient, the flasher's
                                   # downloads (~1.7 GB, hash-checked) and builds, checks; --backup-only = kit only
./kit doctor --fix                 # udev rule for USB 0e8d, ModemManager/brltty off (asks before sudo)
# charge the unit to > 50 % on its own charger first; then, unit OFF and UNPLUGGED:
./kit identify                     # 2 plug-ins, ~2 min, read-only
./kit backup                       # 1 plug-in, ~20 min, read-only, ~10.5 GiB
./kit verify-backup                # 1 plug-in, ~2 min, read-only: device vs backup
./kit copy --to ~/clip_backups               # a verified second copy at another path (a backup of the backup)
./kit carrier                      # which carrier/APN (needs the backup; adb optional)
./kit status                       # must say: SAFE TO MODIFY THIS UNIT: yes
# then our image (U = the unit id from identify; the slot defaults to the unit's own active slot):
./provision.sh build --unit $U --profile lab --carrier ~/clip_units/$U/carrier.json [--logo my.png --logo-bg '#000000'] [--microg]
#   --carrier is required: there is no default carrier (K37)
#   --microg (optional; first: python3 setup/fetch.py --microg) adds microG + Aurora Store: docs/MICROG.md
./provision.sh flash --unit $U --profile lab --dry-run      # read the plan, then without --dry-run
./provision.sh verify --unit $U
```

The same steps in order with `make`: `make all TO=/path/on/another/drive` (or `make secure TO=…` after `identify`;
`make help` lists the targets and variables). It only calls `./kit`, stops at the first failure, and has no `restore`.

Then read **[docs/NEW_UNIT_RUNBOOK.md](docs/NEW_UNIT_RUNBOOK.md)**: it is the same list with every
physical step, the expected output and when to stop.

**Taking every unit from the sealed box to our AOSP image (backup, carrier, build, flash, verify):
[docs/EVERY_UNIT.md](docs/EVERY_UNIT.md).** It is the guide to repeat for each unit.

**Apps from Google Play (optional):** `--microg` adds microG and Aurora Store to the image, for apps that need
Google Play services. YouTube ran this way on a lab unit on 2026-12-22, with microG loaded temporarily; a flashed
`--microg` image has not been booted yet. See [docs/MICROG.md](docs/MICROG.md).

On a Mac: `brew install libusb android-platform-tools erofs-utils e2fsprogs lz4`, then
`KIT_BASE_PYTHON=/path/to/a/stable/python3 ./kit setup` (no udev step; mtkclient runs through `lib/mtkp_darwin.py`). See [docs/SETUP_MACOS.md](docs/SETUP_MACOS.md).
The image is built on Linux or in the container, from the unit folder with its `carrier.json`
([docs/SETUP_MACOS.md](docs/SETUP_MACOS.md) §6).

## What it does and does not do

| Command | Touches the unit? | What |
|---|---|---|
| `setup`, `doctor` | no | host setup and checks |
| `identify` | read-only BROM | dumps the unit's own preloader (DRAM setup), reads GPT, seccfg, misc, boot1; unit id = salted hash of the ME_ID (the raw id is never printed or stored) |
| `backup` | read-only BROM | every partition except `userdata`/`mrdump`, plus boot1/boot2 and both GPTs; critical ones read twice; SHA256SUMS, BACKUP_INFO, KIT_INFO; a live progress bar (percent, GiB, speed, time left) |
| `verify-backup` | read-only BROM | a second session re-reads the small partitions, nvram, the modem images and the head of super, and compares (`--full`: everything; `--offline`: only re-hash the files) |
| `copy` | no | copies the backup to another path (any folder outside the unit's own; another disk also survives a disk failure) and verifies every file |
| `carrier` | read-only adb (optional) | SIM MCC/MNC + the stock APN list from the backup → `carrier.json` |
| `status` | no | the gate: backup + device-verified + a verified copy at another path |
| `restore` | **WRITES** | the stock firmware back from the backup, seccfg (relock) last. See [docs/RESTORE.md](docs/RESTORE.md) |

Everything per unit goes to `~/clip_units/<unit-id>/` (mode 0700), shared by `./kit` and `./provision.sh`,
so the flasher takes over from the kit's backup without reading the unit again.
**Nothing per-unit ever goes into git** (see [docs/HARD_RULES.md](docs/HARD_RULES.md); a pre-commit hook enforces it).

## The patched mtkclient

`./kit setup` fetches upstream mtkclient at the pinned commit (`v2.1.4.1`, `5a863ee…`, see
`mtkclient/PIN.json`), checks that the tree is exactly that commit, and applies two patches:
1. `MTK_FORCE_BYPASS=1` forces crash → BROM → kamakiri. The Total 3 preloader claims its security is off
   but still rejects unsigned DAs, and stock mtkclient believes the claim (June 2026).
2. The Clip extensions (`da expectunit | seccfgclean | wslice | checkpart | reboot`) and a **block on the
   stock `da seccfg unlock`**, which bricks this LK into a dm-verity power-off loop (December 2026).

The four changed files must hash to the files of the lab pipeline's proven build, or the build stops.
Checked 2026-12-19: apart from 22 extra upstream helper files, the built package is byte-identical to the
proven lab copy (0 differing files). Details: [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md).

## Status (2026-12-19)

- Offline tests: 13 carrier + 8 end-to-end (fake eMMC, real patched-mtkclient parser, real DA extension
  code) pass on Arch. Clean-room `./kit setup` in Debian 12 and Ubuntu 24.04 containers: see `docs/TIMELINE.md`.
- `carrier --from-backup` was run on the first unit's real June 2026 dump: stock list found (4762 APNs),
  AT&T IoT 334/070 → `ott.iot.attmex.mx`. (Since K37 every build takes the unit's `carrier.json`; there is no
  default carrier.)
- **Not run on a device yet.** The identify/backup/restore code is the lab pipeline's code, proven on the
  first unit (identify 2026-12-18, flash sessions 2026-12-19). `restore` has **never** been run end to end
  by anyone. The preloader dump is the method that unlocked the first unit in June 2026; the kit's wrapper
  around it is new. The first real run will be the new unit: follow the runbook and read every line.

## Map

```
Makefile                 the day-1 steps in order (make help); a wrapper around ./kit, no restore
kit                      entry point (bash): setup | doctor | identify | backup | verify-backup | copy | status | carrier | restore
provision.sh             the flasher's entry point: deps | build | flash | verify | restore (sets the paths, runs provision/)
provision/               the flasher: flash/ (runner, stages, tests), factory/ (the image factory, config, policy, microg, third_party)
sources/                 what the image installs from source: posrelay/ (C, NDK), app/ (the POS Test app, Java), sepol/ (compat policy)
bin/mtkp                 runs the patched mtkclient from build/ (manual use: MTK_FORCE_BYPASS=1 bin/mtkp --preloader PL ...)
setup/                   setup.sh (packages, venv, mtkclient, hooks, flasher, doctor), requirements.txt (pinned),
                         flasher-deps.json + fetch.py (GSI/NDK/SDK/SELinux downloads, sha256-pinned), build_selinux.sh,
                         build_sources.sh, env.sh (cache paths), check_flasher.sh
mtkclient/               PIN.json (upstream commit + expected hashes), build_mtkclient.py, patches/clip_ext.py
lib/kitlib/              the kit: kitstages.py, carrier.py, cli.py + modules copied verbatim from the pipeline (SOURCES.md)
tests/                   offline tests (fake device), run_tests.sh
hooks/pre-commit         blocks per-unit data, ids, binaries
docs/                    EVERY_UNIT, MICROG, SETUP_LINUX, SETUP_MACOS, NEW_UNIT_RUNBOOK, RESTORE, CARRIER, HARD_RULES, TROUBLESHOOTING, HOW_IT_WORKS,
                         BACKUP_FORMAT, TIMELINE, DECISIONS
```
