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
# 'restore' is deliberately not a target: it is the only command that writes to the unit. Run it by hand
# after reading docs/RESTORE.md.

KIT   := ./kit
GRACE ?= 40
UNITOPT := $(if $(UNIT),--unit $(UNIT),)
YESOPT  := $(if $(YES),--yes --unplug-grace $(GRACE),)
RUN = $(KIT) $(1) $(UNITOPT) $(YESOPT) $(ARGS)

.PHONY: help setup doctor test identify backup verify verify-offline copy carrier status secure all

help:
	@sed -n '/^#/!q;p' Makefile | sed 's/^# \{0,1\}//'
	@echo
	@echo "targets: setup doctor test identify backup verify verify-offline copy carrier status secure all"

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
