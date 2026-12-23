# Where the code comes from

The kit reuses the `total3` lab pipeline's proven code instead of rewriting it. Source: the lab box
`~/clip_total3_backup/provision/` (text copy in the `total3` repo under `research/provision/`), read on
2026-12-19 at ~18:35 UTC. "verbatim" = byte-identical to that source at that time (sha256 prefix shown).
When the pipeline changes one of these, re-copy it, re-run `tests/run_tests.sh`, and update this table.

| Kit file | Source (`provision/…`) | Status | sha256 (16) |
|---|---|---|---|
| lib/kitlib/__init__.py | flash/lib/provlib/__init__.py | verbatim | b3c64852cf65ffb4 |
| lib/kitlib/common.py | flash/lib/provlib/common.py | verbatim (paths come from env vars set by `kit`) | 70723e1b14fdaf8f |
| lib/kitlib/unit.py | flash/lib/provlib/unit.py | verbatim | b5330e481f526b02 |
| lib/kitlib/gpt.py | flash/lib/provlib/gpt.py | verbatim | 3b1741983806d033 |
| lib/kitlib/lp.py | flash/lib/provlib/lp.py | verbatim | 6325c9c12e449a5f |
| lib/kitlib/misctool.py | flash/lib/provlib/misctool.py | verbatim | a89c98d2ed4d1366 |
| lib/kitlib/seccfg_v4.py | flash/lib/provlib/seccfg_v4.py | verbatim (also installed as mtkclient `Library/clip_seccfg_v4.py`) | ff5e94aac269c474 |
| lib/kitlib/battery.py | flash/lib/provlib/battery.py | verbatim | 91e9645b21a152c8 |
| lib/kitlib/redact.py | flash/lib/provlib/redact.py | verbatim | 4a387618a79a608f |
| lib/kitlib/session.py | flash/lib/provlib/session.py | identical to this repo's `provision/flash/lib/provlib/session.py`; changed here 2026-12-22 (K40), pipeline copy was 049609efe4f1f7fc | 9a6546f11ea72de6 |
| lib/kitlib/plan.py | flash/lib/provlib/plan.py | verbatim | 3ac6426b1635b504 |
| lib/kitlib/sparse.py | flash/lib/provlib/sparse.py | verbatim | a3ba201fb082c1bb |
| lib/kitlib/mtkscript.py | flash/lib/provlib/mtkscript.py | verbatim (logo-aware version) | b3b57a85ee6d87f2 |
| lib/kitlib/images.py | flash/lib/provlib/images.py | verbatim (logo-aware version) | 29531a995e095cf3 |
| lib/kitlib/model_k1352_layout.json | flash/lib/provlib/model_k1352_layout.json | verbatim | 96e6578506d10972 |
| lib/parsecheck2.py | flash/lib/parsecheck2.py | verbatim | 93e91ce69eae2134 |
| mtkclient/patches/clip_ext.py | flash/patches/clip_ext.py | verbatim | fe57aa8dd985b150 |
| docs/BACKUP_FORMAT.md | BACKUP_FORMAT.md | verbatim | 283099b2c64b786c |
| tests/fake_tools.py | flash/tests/fake_tools.py | verbatim | 061150886d0ac9d8 |
| lib/kitlib/kitstages.py | flash/lib/provlib/stages.py | derived: deps→doctor, identify (+preloader dump, hardware ids), backup (+KIT_INFO), restore (unchanged in substance, logos included); new verify-backup, copy, status | – |
| mtkclient/build_mtkclient.py | flash/patches/apply_v2.py | derived: same anchors/edits, plus upstream fetch, pin and hash checks, and the MTK_FORCE_BYPASS line (legacy MTKCLIENT_PATCH.md) | – |
| tests/fake_mtkp.py, tests/fixture.py | flash/tests/ | adapted: dumppreloader, target-info lines, synthetic preloader, kitlib imports | – |
| lib/kitlib/cli.py, lib/kitlib/carrier.py, kit, bin/mtkp, setup/*, tests/test_*.py, docs/* | – | new | – |

Upstream mtkclient (GPLv3) is not vendored: `./kit setup` fetches the pinned commit (`mtkclient/PIN.json`).
Its license is copied next to the build (`build/mtkclient-kit/LICENSE.mtkclient`).

## The flasher and its sources (imported 2026-12-20, K18/K19)

Copied from the lab box's working pipeline and workstreams (the `total3` research repo has the same text
under `research/`), then changed only where they named the lab machine:

| Repo path | Came from | Changes |
|---|---|---|
| `provision/` (provision.sh, README, BACKUP_FORMAT, flash/, factory/) | `clip_total3_backup/provision/` | paths → repo/cache (`setup/env.sh`); the OEM POS files come from the unit's own stock system (`factory/extract_unit_parts.sh`); `flash/bin/mtkp2` runs the repo's `bin/mtkp`; tests use the repo's mtkclient build; `deps` runs `setup/check_flasher.sh`. Not copied: `flash/mtkclient_v2/` (the repo builds its own), `flash/patches/` (same patches live in `mtkclient/`), `out/`. |
| `sources/posrelay/` | `clip_total3_backup/diag_20261217/posrelay/` | NDK path → cache. Not copied: `out/`, `verify/` (compiled policies, analysis output), `test/out/`. |
| `sources/app/` | `clip_total3_backup/diag_20261217/app_v2/` (App v3 source) | SDK path → cache; signs with this machine's key (`TOTAL3_APP_KEYSTORE`). Not copied: `out/`, `debug.keystore` (key material). |
| `sources/sepol/` | `clip_total3_backup/diag_20261217/sepol/{mtk_gsi_compat.cil,compat_file_contexts,compat_service_contexts}` | none (the other 22 MB there is analysis output) |
| `setup/selinux/sepol_compute_create.c` | the lab box's tools source | none |
| `provision/factory/third_party/{su,check_seapp}` | AOSP `system/extras/su`, `system/sepolicy/tools/check_seapp.c` (Apache-2.0; see each `SOURCE.txt`) | none |

New here (2026-12-22, K38): `provision/factory/microg/`. `MicrogSignature.smali` follows the rule and carries the
two public certificates of LineageOS 22.1's `ComputerEngine.java` (frameworks/base, Apache-2.0); the rest is new.
`setup/fetch.py --microg` downloads, never into git: microG Services and Companion, Aurora Store, smali/baksmali.

Downloaded by setup, never in git (`setup/flasher-deps.json`, sha256-pinned): the AOSP 15 GSI, Android NDK
r27c, SDK build-tools 37.0.0, platform android-30, SELinux userspace 3.8.1, setools 4.6.0. Taken from each
unit's own backup at build time, never in git or the cache: the OEM POS daemon and its libraries.
