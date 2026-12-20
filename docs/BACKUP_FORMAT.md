# BACKUP_FORMAT: unit backup directory contract (flasher backup stage → image factory)

This file is the contract between the flasher's backup stage (it writes the backup) and the image
factory (`factory/extract_unit_parts.sh` and `factory/build_artifacts.sh` read it).
Scope: ONE device model, the Clip Total 3 (Kozen K1352, MT6768, eMMC, 512-byte sectors,
Virtual A/B). The reference example is the first unit's full dump (`dump_main/`), the June 2026
BROM dump, which follows this format exactly.

Version: 1 (2026-12-18). If you change the format, bump the version here and in `BACKUP_INFO`.

## 1. Layout

```
<BACKUP_DIR>/
  gpt.bin              primary GPT as read from the disk: LBA 0 (protective MBR) .. last entry sector.
                       At least LBA0 + LBA1 (header) + all entry sectors (128 x 128 B = 32 sectors),
                       i.e. >= 34 x 512 B. mtkclient's 16896-byte gpt.bin (33 sectors) is accepted
                       as long as it covers every non-empty entry.
  gpt_backup.bin       optional: secondary GPT (not used by the factory).
  <name>.bin           one file per GPT partition, <name> = the GPT partition name exactly
                       (lowercase, with its _a/_b suffix), e.g. super.bin, vbmeta_system_b.bin.
                       Content = the raw partition, byte for byte from its first LBA.
                       Length   = the GPT size of that partition (last_lba - first_lba + 1) x 512,
                       EXCEPT super.bin (see 3).
  SHA256SUMS           strongly recommended: `sha256sum` output for every *.bin, names relative
                       to BACKUP_DIR (format: "<64 hex>  <name>.bin"). The factory verifies every line
                       when the file exists and refuses on any mismatch; if it is missing it warns.
  BACKUP_INFO          optional key=value text (one per line, '#' comments), see 4.
```

Rules:
- Raw images only: no sparse, no compression, no partial files except super.bin as described in 3.
- Do not rename partitions and do not add slot suffixes that the GPT does not have.
- Read-only for the factory: the factory never writes into BACKUP_DIR. It writes everything
  under its own `--out` directory.
- Files that the factory does not need may be absent (for example userdata and mrdump are absent in
  `dump_main/`). A full backup of every partition except userdata is still recommended for restores.

## 2. What the factory needs

| File | Required | Used for |
|---|---|---|
| `gpt.bin` | yes | partition sizes; every other file's length is checked against it |
| `super.bin` | yes | LP metadata (geometry, groups, slots, virtual-ab flag) and the stock logical partitions (lpunpack) |
| `misc.bin` | yes | patched into `misc.img` (bootloader_message, bootloader_control, VAB message, 0x1000 flag) |
| `vbmeta_{a,b}.bin`, `vbmeta_system_{a,b}.bin`, `vbmeta_vendor_{a,b}.bin` | yes | flags=3 copies, and the AVB descriptors used to prove which slot is consistent |
| `init_boot_{a,b}.bin` | yes | stock init_boot for the chosen slot (Magisk-patched images are refused) |
| `boot_{a,b}.bin`, `vendor_boot_{a,b}.bin`, `dtbo_{a,b}.bin` | yes | AVB check that the chosen slot's boot chain is the same build as its super partitions |
| `seccfg.bin` | recommended | sanity report only (lock_state, +0x10 dm-verity flag); never modified |
| `lk_{a,b}.bin` | recommended | reported (sha256) only |
| everything else | recommended | not read by the factory; keep it for full restores |

## 3. super.bin

- Preferred: the whole partition (9 663 676 416 bytes on the reference unit).
- Accepted if the full read is impractical (BROM sessions die after about 30 s): a prefix
  of super, i.e. bytes 0..N with N >= end of the last extent used by the slot that the factory
  selects. The prefix must contain the LP geometry and every metadata slot (all of it lies in the
  first 1 MiB). `extract_unit_parts.sh` checks that every extent it needs is inside the file and
  stops otherwise. Name it `super.bin` all the same and state `super_partial=1` plus
  `super_bytes=N` in BACKUP_INFO. Only the stock partitions the factory takes (vendor, product,
  system_ext, vendor_dlkm, odm_dlkm, system_dlkm of the selected slot) must lie inside the prefix;
  system_<slot> is optional (it is replaced; if it is inside, it is AVB-checked and reported). On the
  reference unit (June dump, slot _b) those partitions end at sector 3 885 720 (about 1.99 GB).
- Never a sparse image, never an lpmake output: the factory needs the unit's own metadata.

## 4. BACKUP_INFO (optional; everything here is per-unit: never commit it)

```
format_version=1
date_utc=2026-12-18T07:00:00Z
method=brom-da            # brom-da | fastbootd | adb-root | other
tool=mtkclient-patched    # free text
storage=emmc
sector_size=512
current_slot=_b           # from misc bootloader_control or ro.boot.slot_suffix, if known
super_partial=0
super_bytes=9663676416
notes=free text
```

## 5. Secrets and handling

A backup holds per-unit secrets and identifiers: `nvram`, `nvdata`, `nvcfg`, `proinfo`, `protect1/2`,
`otp`, `seccfg`, `expdb` (logs), `metadata`, `frp`, `md_udc`, plus the eMMC CID, ME_ID and SOC_ID in
mtkclient's `hwparam.json`/`.state`. Therefore:
- Keep backups outside any git tree (e.g. `~/clip_units/<unit>/backup/`),
  directory mode 0700.
- Factory outputs (`provision/out/`) contain `misc.img` and `super.img` cut from the unit's own data
  (and super carries stock vendor/odm/product), so they are also never committed.
- Never overwrite `dump_main/`; it is the only stock copy of the reference unit.
