# The flasher in a container

For machines where the flasher side does not run natively: macOS, or a Linux distribution that does not
package `lpmake`/`lpunpack`/`avbtool` (Debian, Ubuntu). The image is Arch Linux, the distribution the
flasher was proven on, and `linux/amd64` only (the pinned Android NDK and SDK build-tools are x86_64).

It is for the steps that need **no device**: `./kit setup` (the full one), `./provision.sh build`, the
offline tests. USB is not passed in: `identify`, `backup`, `flash` and `restore` run on the host.

```sh
setup/container/run.sh ./kit setup                      # builds the image the first time; ~7 GB of downloads
setup/container/run.sh ./provision.sh build --unit k1352-… --profile lab \
    --carrier "$HOME/clip_units/k1352-…/carrier.json"       # required: no default carrier
setup/container/run.sh bash provision/flash/tests/run_tests.sh
```

`run.sh` runs the container as you and mounts the repo, `~/clip_units`, `~/.cache/total3`,
`~/.config/total3` and `~/.android` from the host; nothing per-unit and nothing downloaded lives in the
image. Variables (`TOTAL3_ENGINE`, `TOTAL3_IMAGE`, `TOTAL3_HOST_HOME`, `TOTAL3_IN_HOME`, `TOTAL3_REPO`)
are described at the top of the script.

Things to know:

- On an Apple-silicon Mac with OrbStack the image did **not** build (2026-12-22): pacman's sandbox fails under
  emulation (`error restricting syscalls via seccomp: 22`).
- For `--microg` builds fetch the extra inputs first: `setup/container/run.sh python3 setup/fetch.py --microg`.
- Inside the container `kit doctor` and `provision.sh deps` report **one FAIL, the udev rule**: there is
  no USB in there. `setup/check_flasher.sh` is the check that matters for `build`.
- `.venv/` and `build/` in the repo are per machine **and per OS**: a checkout that was set up on macOS
  must not be shared with the container. Use a separate copy of the repo for the container.
- The lab image trusts `~/.android/adbkey.pub` of the home the container sees. To use adb from another
  machine after the flash, put that machine's `adbkey.pub` there before `build`.
- Building in one place and flashing from another: copy the unit folder there (the backup with its
  `SHA256SUMS`), build, copy `artifacts/` back with `rsync -aH` and check `artifacts/artifacts/SHA256SUMS`.
  The files record absolute paths, so give the container the same home path as the flashing machine
  (`TOTAL3_IN_HOME`).

Proven 2026-12-20 with Docker 29 on an Ubuntu 26.04 x86_64 host: setup (`flasher check OK`), a `build`
of a unit with an empty unused slot, and the kit's and the flasher's offline tests. Not tried: podman,
and Apple `container` on an Apple-silicon Mac (it would run the amd64 image through Rosetta).
