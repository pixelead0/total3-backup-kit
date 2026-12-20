# Makefile: the kit's day-1 steps in order. A thin wrapper around ./kit; it adds no logic of its own.
#
#   make help
#   make all    TO=/some/other/dir                 identify, then everything in 'secure'
#   make secure TO=/some/other/dir                 backup -> verify -> copy -> carrier -> status
#   make backup UNIT=k1352-0123456789abcdef        one step, for one unit
#
# make stops at the first step that fails; re-run the same target to resume (finished steps are skipped
# by the kit itself). The steps are interactive by default: before each device session the kit waits for
# Enter, which is what keeps the unit OFF and UNPLUGGED between sessions. Read the ">>> HUMAN:" lines.
#
# Variables:
#   UNIT=k1352-...   the unit (default: the last identified unit, ~/clip_units/.last_unit)
#   TO=DIR           destination of the second copy: any path outside the unit's folder (needed by copy/secure/all)
#   YES=1            non-interactive (--yes); the kit then gives GRACE seconds to unplug between sessions
#   GRACE=40         seconds for YES=1 (--unplug-grace)
#   ARGS="..."       extra options for ./kit, e.g. ARGS="--dry-run" or ARGS="--full"
#
# The flasher's no-device steps (docs/EVERY_UNIT.md part C):
#   make build UNIT=...           ./provision.sh build with the unit's carrier.json, on this machine
#   make flash-dry UNIT=...       ./provision.sh flash --dry-run: prints the plan, touches nothing
#   make image                    build the flasher container image (setup/container/Containerfile)
#   make image-rebuild            the same from scratch (no cache, fresh base image)
#   make container-setup          the full ./kit setup inside the container
#   make container-build UNIT=... ./provision.sh build inside the container
#   make container-test           the kit's and the flasher's offline tests inside the container
#   PROFILE=lab|clean (default lab), ENGINE=docker|podman (default docker), IMAGE=name
# The container is for hosts where the flasher does not run natively (setup/container/README.md); use a
# checkout that was not set up on macOS.
#
# 'flash' and 'restore' are deliberately not targets: they are the commands that write to the unit. Run
# them by hand after reading docs/EVERY_UNIT.md part D and docs/RESTORE.md.

KIT   := ./kit
GRACE ?= 40
UNITOPT := $(if $(UNIT),--unit $(UNIT),)
YESOPT  := $(if $(YES),--yes --unplug-grace $(GRACE),)
RUN = $(KIT) $(1) $(UNITOPT) $(YESOPT) $(ARGS)
PROFILE ?= lab
ENGINE  ?= docker
IMAGE   ?= total3-flasher:arch
CRUN    := TOTAL3_ENGINE=$(ENGINE) TOTAL3_IMAGE=$(IMAGE) setup/container/run.sh
UNITS_ROOT := $(or $(CLIP_UNITS_ROOT),$(HOME)/clip_units)
UNIT_ID  = $(or $(UNIT),$(shell cat $(UNITS_ROOT)/.last_unit 2>/dev/null))
CARRIER  = $(UNITS_ROOT)/$(UNIT_ID)/carrier.json
BUILDARGS = build --unit $(UNIT_ID) --profile $(PROFILE) --factory-arg=--carrier --factory-arg=$(CARRIER) $(ARGS)

.PHONY: help setup doctor test identify backup verify verify-offline copy carrier status secure all \
        build flash-dry image image-rebuild container-setup container-build container-test need-unit

help:
	@sed -n '/^#/!q;p' Makefile | sed 's/^# \{0,1\}//'
	@echo
	@echo "targets: setup doctor test identify backup verify verify-offline copy carrier status secure all"
	@echo "         build flash-dry image image-rebuild container-setup container-build container-test"

setup:
	$(KIT) setup $(ARGS)

doctor:
	$(KIT) doctor $(ARGS)

test:
	tests/run_tests.sh

# ---- device steps (read-only BROM sessions); each one starts with the host checks
identify: doctor
	$(KIT) identify $(YESOPT) $(ARGS)

backup: doctor
	$(call RUN,backup)

verify: doctor
	$(call RUN,verify-backup)

# ---- no device
verify-offline:
	$(KIT) verify-backup --offline $(UNITOPT) $(ARGS)

copy:
	@test -n "$(TO)" || { echo "copy: set TO=/some/other/dir (the second, verified copy; any path outside the unit's folder)"; exit 2; }
	$(KIT) copy --to "$(TO)" $(UNITOPT) $(ARGS)

carrier:
	$(KIT) carrier $(UNITOPT) $(ARGS)

status:
	$(KIT) status $(UNITOPT) $(ARGS)

# ---- sequences. Sub-makes keep the order strict even with 'make -j'.
secure:
	@test -n "$(TO)" || { echo "secure: set TO=/some/other/dir; without the second copy 'status' will not say SAFE TO MODIFY"; exit 2; }
	$(MAKE) backup
	$(MAKE) verify
	$(MAKE) copy
	$(MAKE) carrier
	$(MAKE) status

all:
	@test -n "$(TO)" || { echo "all: set TO=/some/other/dir"; exit 2; }
	$(MAKE) identify
	$(MAKE) secure

need-unit:
	@test -n "$(UNIT_ID)" || { echo "set UNIT=k1352-... (no last identified unit in $(UNITS_ROOT))"; exit 2; }
	@test -f "$(CARRIER)" || { echo "no $(CARRIER): run 'make carrier' first (the image needs the SIM's APN)"; exit 2; }

build: need-unit
	./provision.sh $(BUILDARGS)

flash-dry: need-unit
	./provision.sh flash --unit $(UNIT_ID) --profile $(PROFILE) --dry-run $(ARGS)

image:
	$(ENGINE) build --platform linux/amd64 -t $(IMAGE) -f setup/container/Containerfile setup/container

image-rebuild:
	$(ENGINE) build --platform linux/amd64 --no-cache --pull -t $(IMAGE) -f setup/container/Containerfile setup/container

container-setup:
	$(CRUN) ./kit setup $(ARGS)

container-build: need-unit
	$(CRUN) ./provision.sh $(BUILDARGS)

container-test:
	$(CRUN) bash tests/run_tests.sh
	$(CRUN) bash provision/flash/tests/run_tests.sh
