# Hard rules (never do)

Taken from the `total3` research repo's CLAUDE.md §6, limited to what applies to this kit. Each one was
learned the hard way on the first unit.

1. **Never run mtkclient's stock `da seccfg unlock`.** It writes seccfg+0x10=1 and LK then shows the
   dm-verity EIO screen and powers off on every boot. The kit's mtkclient blocks it (exit 6). Never set
   `CLIP_ALLOW_STOCK_SECCFG_UNLOCK=1`. The old runbooks that prescribe it (`total3/research/legacy/...`)
   are superseded and dangerous.
2. **Never write gpt, preloader, boot1, boot2, otp or flashinfo**, by hand or otherwise. Only `restore`
   writes lk, and only from the unit's own backup, `lk_a`→`lk_a`, `lk_b`→`lk_b`, never crossed.
3. **Never relock (restore seccfg) while any partition is non-stock.** `restore` orders seccfg last and
   proves it validates first; do not reorder it.
4. **Never start a BROM session below 50 % battery or with a doubtful charge.** BROM/DA does not charge.
   Never keep retrying after repeated early USB drops: that is a brownout. Stop and charge.
5. **Never rely on a DA reboot to boot the unit.** Every session ends with a clean power-off; then a human
   presses POWER (or holds it ~10 s when USB shows DA mode `0e8d:2001`).
6. **Never run two mtk runners at once** (the lock is `~/clip_units/.mtk-runner.lock`, shared with
   `provision.sh`). Never stop a process with `pkill -f`/`pgrep -f` patterns (over ssh they match their own
   command line): use the exact PID from `ps -eo pid,cmd`.
7. **No per-unit data or identifiers in git:** ME_ID, SOC_ID, eMMC CID, IMEI, IMSI, ICCID, MSISDN, MACs,
   key material, unit backups, `hwparam.json`, `.state`, `unit.json`, `carrier.json`, any `*.bin`/`*.img`.
   Allowed: the unit id `k1352-…` (a salted, truncated hash), sha256 values we computed, model-level
   values (hwcode, HW subcode/version, firmware build ids), MCC/MNC and APN names. The pre-commit hook
   enforces the obvious cases; you enforce the rest.
8. Hand-made mtkclient runs (`bin/mtkp …`) leave `hwparam.json` and `.state` in the working directory
   with the raw ME_ID/SOC_ID: delete them (`rm -f hwparam.json .state`) and never copy them anywhere.
   The kit's runner scrubs them itself.
9. **Never overwrite a unit's only stock copy** (for the first unit: `~/clip_total3_backup/dump_main/`
   on the lab box). Copies go next to it, never on top of it.
10. Run the kit as your user, never with sudo.
11. Never use a distro or pip mtkclient for this unit, and never update the pin without re-proving it
    (`mtkclient/PIN.json` → `docs/DECISIONS.md`).
12. PED, PIN and key commands are blocked on **clean** images. On **lab** images they are open for testing
    (K44, the user's decision). Some of them erase or replace keys inside the secure processor (138, 157, 241,
    129, 130, 139, 147, 65531, 65535): the kit's backup covers the eMMC, and nothing here shows it can bring
    those keys back. Test cards and test PINs only. Magstripe data is always masked.
