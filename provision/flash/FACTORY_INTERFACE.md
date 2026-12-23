# Flasher <-> image factory interface

The flasher's `build` stage runs:

```
bash provision/factory/build_artifacts.sh --unit-dir ~/clip_units/<unit> --backup ~/clip_units/<unit>/backup \
     --out ~/clip_units/<unit>/artifacts --slot b --profile lab|clean --carrier ~/clip_units/<unit>/carrier.json
```
(override the script path with env `CLIP_FACTORY_BUILD`). Exit 0 = artifacts ready.

`--carrier` is required (K37, no default carrier). The flasher stops before it runs the factory when
`provision.sh build` is given no `--carrier` (or a file that does not exist); the factory stops when the
file's format is not `clip-carrier/1` or its status is not `decided`. The build record in `stages.json`
names the carrier file used. The backup it
reads follows `provision/BACKUP_FORMAT.md` (written by the flasher's `backup` stage, plus
`BACKUP_INFO` and `SHA256SUMS`).

## Output: `<out>/artifacts.json` (preferred)

```json
{
  "schema": "clip-total3-artifacts/1",
  "unit_id": "k1352-...",              // optional; if present it must match
  "slot": "b",                          // must match --slot
  "profile": "lab",
  "images": {
    "super":           {"file": "super.img",           "sha256": "..."},   // raw or Android-sparse, LP metadata required
    "vbmeta_a":        {"file": "vbmeta_a.img",        "sha256": "..."},   // all six: AVB0, flags = 3
    "vbmeta_b": {}, "vbmeta_system_a": {}, "vbmeta_system_b": {}, "vbmeta_vendor_a": {}, "vbmeta_vendor_b": {},
    "misc":            {"file": "misc.img",            "sha256": "..."},   // optional: else built from backup misc
    "init_boot":       {"file": "init_boot_b.img",     "sha256": "..."},   // optional: else backup init_boot_<slot>
    "logo_b": {"file": "logo_b.img", "sha256": "..."}, "logo_a": {}       // optional (build --logo): both or none
  },
  "fastbootd": {"logical": [{"name": "system", "file": "system.img", "sha256": "..."}]}   // for --super-mode fastbootd
}
```
Without `artifacts.json` the flasher looks for the conventional names in `<out>`: `super.img`,
`vbmeta_{a,b}.img`, `vbmeta_system_{a,b}.img`, `vbmeta_vendor_{a,b}.img`, `misc.img`,
`init_boot_<slot>.img` or `init_boot.img`, `system.img` (fastbootd), verified against `SHA256SUMS`
if present.

## What the flasher checks again before writing (independently of the factory)

- every sha256 listed; logo_a/logo_b (if given): `images.logo_check` against the backup; vbmeta: `AVB0` + flags 3; super: fits the GPT partition, LP geometry/header/
  tables checksums valid, `system_<slot>` populated; init_boot: boot image v4, lz4 ramdisk without
  Magisk markers; misc: identical to the unit's backup misc outside the BCB / bootloader_control /
  0x1000 / VAB regions, chosen slot the only bootable one, BCB empty, no OTA flag, no merge status.
- The flasher writes only the LP-live ranges of super (metadata area + every extent of every
  metadata slot). The factory should therefore make sure every byte it needs lies inside an extent.

## As implemented by the factory (2026-12-18) and consumed by the flasher

- Canonical output: `<out>/artifacts/artifacts.json` (preferred over `<out>/artifacts.json`); file
  names are relative to it.
- `super_write_bytes` (super.img is the used PREFIX): with `--super-coverage auto` the flasher writes
  exactly that prefix from offset 0 and leaves the rest of super alone.
- `write_order` (vbmeta_b, vbmeta_system_b, vbmeta_vendor_b, vbmeta_a, vbmeta_system_a,
  vbmeta_vendor_a, init_boot, super, [logo_b, logo_a,] misc): followed exactly, then the metadata/userdata
  wipes. It must name exactly the images given (the logos only when present).
- microG (2026-12-22, `--microg`): changes only the content of `system` inside `super.img` (about 140 MB larger);
  no extra artifacts and no change to the write order.
- Boot logo (2026-12-19, `--logo`): `logo_<s>.img` = the unit's own `logo_<s>.bin` (full partition
  size) with the entries equal to entry 0 replaced; `logo_preview.png` and `logo_info.json` beside
  them. The flasher's `images.logo_check` compares each with the backup: same MTK header except the
  size field, same entry count, per-entry decoded size and signature blocks, zero tail, and only the
  boot-logo entries may differ.
- `artifacts.manifest` `verify` rows: checked on the device (read-only `da checkpart`) before any write.
- `build_artifacts.sh` sizes backup files without following symlinks, so `backup --import` copies by
  default.
