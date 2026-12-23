# Carrier: which SIM network the unit uses, and which APN the AOSP image must carry

## 1. Why it matters

On a fresh `/data` (every full flash wipes it) Android takes its APNs from the image's
`apns-conf.xml`. On the first unit, the AOSP GSI's list had several entries competing for AT&T Mexico
(carrier id 1915: `web.iusacellgsm.mx`, `mms/modem/supl.attmex.mx`), Telephony picked a wrong one, and
mobile data stayed down. The fix (pipeline decision D16/D22): drop the competitors and bake exactly one
entry: AT&T IoT, MCC 334 / MNC 070, APN `ott.iot.attmex.mx`, carrier id 1915.

At first that entry was hardcoded in the image factory, so a unit with a SIM from another carrier got no
working data APN. Now each unit's entry is **auto-detected where possible** (`kit carrier`, §2–4) and
**given to every build** (`--carrier`, §5). There is no default carrier (K37), AT&T included.

## 2. What "auto-detect" can and cannot do

- **The stock firmware knows the APNs.** The first unit's stock system image
  (`system_b:/system/etc/apns-conf.xml`, 4762 entries) has exactly one 334/070 entry, the OEM's
  `AT&T ott.iot.attmex.mx`. The OEM puts its carriers there, so a newer unit's stock list most likely
  contains its new carrier too. `kit carrier` extracts this list from the backup (read-only).
- **The SIM decides which entry applies.** Only the SIM's MCC+MNC (e.g. 334/020 Telcel, 334/070 AT&T
  IoT) selects among them. It is not in the backup (`userdata` is encrypted and not backed up). It
  comes from adb on the running unit, or from you.
- The stock list cannot simply replace the GSI's: it has the same AT&T competitors (334/050, 334/090
  under carrier id 1915). One chosen entry per carrier, with its competitors dropped, is the proven method.

## 3. Finding the SIM's MCC+MNC (any one of these)

1. **adb on the unit (recommended, after the backup):** boot, dial `*#87233284#`, tap Allow for the box's
   adb key, then `./kit carrier`. It reads `gsm.sim.operator.numeric`, the operator names, the roaming
   flag and (if readable) the preferred APN. It never queries the IMSI, ICCID or phone number.
   The stock MDM may switch adb off again after a while: just do it promptly.
2. **Another Android phone:** put the SIM in, then `adb shell getprop gsm.sim.operator.numeric`, or the
   phone's SIM status screen / a network-info app (it shows MCC and MNC).
3. **Later, on the AOSP lab image** (root over adb): `getprop gsm.sim.operator.numeric`, then rebuild
   with the right `carrier.json`.

Mexican networks in the stock list: 334/020 Telcel, 334/030 Movistar, 334/050 and 334/090 AT&T
consumer, 334/070 AT&T IoT (first unit), 334/140 Altán, plus MVNOs. An MCC other than 334 means an IoT SIM
from abroad that roams in Mexico (for example a global IoT SIM): see §6.

## 4. Commands

```sh
./kit carrier                              # backup (+ adb if a device is up) -> carrier.json
./kit carrier --numeric 334020             # you know the MCC+MNC
./kit carrier --numeric 334050 --apn web.5g.attmex.mx    # several stock APNs match: choose one
./kit carrier --set mcc=901 --set mnc=28 --set apn=iot.example --set carrier="Global IoT"   # manual entry
./kit carrier --roaming on|off|auto        # data roaming default in the image (auto: on if MCC != 334)
./kit carrier --backup-dir DIR --from-backup --numeric 334070 --dry-run   # inspect any backup, write nothing
```

Decision order: `--set` (manual) > `--apn` (choose among stock entries) > a **known carrier** with a
proven entry (today only AT&T IoT 334/070) >
the single default-type stock APN for that MCC+MNC (2- and 3-digit MNC forms of the same APN count as
one; MVNO entries, which need SIM GID matching, are never chosen automatically). Otherwise the status
says what is missing.

The type set written is the one proven on the first unit, `default,supl,hipri,dun,ia` (`ia` = LTE initial
attach), unless you `--set type=...`. The stock type is recorded as `stock_type`.

## 5. `carrier.json` (format `clip-carrier/1`) and the image factory

```json
{
 "format": "clip-carrier/1", "status": "decided", "name": "AT&T Mexico IoT",
 "sim_numeric": ["334070", "33470"],
 "apn": {"carrier_id": "1915", "carrier": "AT&T IoT", "mcc": "334", "mnc": "070",
         "apn": "ott.iot.attmex.mx", "type": "default,supl,hipri,dun,ia",
         "protocol": "IPV4V6", "roaming_protocol": "IPV4V6"},
 "drop_carrier_id": ["1915"], "drop_numeric": ["334050", "334070"],
 "data_roaming": false, "data_roaming_why": "home network",
 "candidates": [...], "stock_type": "default,xcap", "stock_firmware": {...}, "sources": {...}
}
```

It maps one to one onto options the factory's `build_gsi_system.sh` already has (D16 mechanism):
`--apn 'ATTRS' --apn-drop-carrier-id N... --apn-drop-numeric MCCMNC...` (+ `--set-prop
/system/product/etc/build.prop:ro.com.android.dataroaming=true` when `data_roaming` is true). `kit
carrier` prints that exact option list ("factory options").

**State of the hook (2026-12-20): wired.** `provision/factory/build_artifacts.sh --carrier FILE` reads
`carrier.json` (format `clip-carrier/1`, status `decided`) and passes its entry, its drop lists and its
data-roaming default to `build_gsi_system.sh`; the image check expects exactly one entry, the chosen one,
among those the drop lists name. **`--carrier` is required (K37): there is no default carrier**, AT&T
included; `provision.sh build` and `build_artifacts.sh` stop with an error without it. From the flasher:

```sh
./provision.sh build --unit k1352-… --carrier ~/clip_units/k1352-…/carrier.json
# the older spelling still works: --factory-arg=--carrier --factory-arg=FILE
```

Before K37 a build without `--carrier` silently got the AT&T IoT entry; unit 2 was flashed with such an
image and had no mobile data until its APN was added by hand (K36). Proven by a build for a SIM of another
carrier (one stock entry, roaming default on): the image check passed. The `carrier.json` APN (Vialterna
`internet.oxio.com`, roaming) was seen to attach on unit 2, added at runtime. **An image built with
`--carrier` was proven on another running unit 2026-12-20** (the one flashed from macOS): flashed, the SIM
registered (roaming), the entry is the preferred APN and mobile data connected (`provision.sh verify`:
`data_connected` and `ping` OK).

## 6. Roaming SIMs

If the SIM's MCC is not 334, Android sees the unit as roaming and, by default, refuses mobile data.
`--roaming auto` (the default) sets `data_roaming: true` for such SIMs (and when adb reports roaming),
which becomes `ro.com.android.dataroaming=true` in the image. `--roaming off` forces it off. The
factory's `--set-prop` path for this property has not been exercised on a device yet.
