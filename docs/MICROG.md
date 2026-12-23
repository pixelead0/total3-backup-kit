# microG and Aurora Store (optional)

**Status 2026-12-22: proven on a lab unit as a temporary overlay, not yet as a flashed image.** With the patched
`services.jar` and microG mounted over `/system` in memory, the unit booted Android normally (Enforcing) and
Google's YouTube app, which had refused to start before, opened and was used. Still open: a full `--microg`
build flashed to a unit (first-boot compilation, first-boot grants), Google sign-in, push, and the POS checklist.

Off by default: a build without `--microg` contains none of this. Try it on a lab unit first; more apps mean
more attack surface on a payment terminal.

## What it adds

| In the image | What |
|---|---|
| `/system/priv-app/GmsCore` | microG Services (`com.google.android.gms`): sign-in, push, location API |
| `/system/priv-app/Phonesky` | microG Companion (`com.android.vending`): stands in for the Play Store app |
| `/system/app/AuroraStore` | Aurora Store: installs apps from Google Play |
| `/system/framework/services.jar` | patched, see below |
| `/system/etc/{permissions,default-permissions,sysconfig}/…microg.xml` | permission allowlist, first-boot grants, battery exemption |

## Build

```sh
python3 setup/fetch.py --microg          # once: five pinned downloads (~130 MB)
./provision.sh build --unit <id> --carrier <carrier.json> --profile lab --microg
```

Flash it with a **full flash and the normal data wipe** (not `--no-wipe`): the first-boot grants only run on
fresh data. To go back, build without `--microg` and flash again.

## The services.jar patch

Google's apps check that Play services carries Google's signature. `MicrogSignature.smali` lets an app show
that signature only if all three hold (the rule LineageOS 22.1 uses):

1. its package is `com.google.android.gms` or `com.android.vending`;
2. it is signed with microG's own key (sha256 `9bd06727…`);
3. its manifest declares Google's certificate as `fake-signature`.

`patch_services.py` accepts only the pinned GSI's `services.jar`, adds one call to
`ComputerEngine.generatePackageInfo`, disassembles the result and stops if any other class changed. A new GSI
needs a new review and a new pin.

The old compiled files (`services.odex`, `.vdex`, `.art`) and profiles are removed because they no longer match.
Android should compile the jar again on first boot, so expect that boot to take longer.

## Limits

- The bootloader is unlocked: apps that demand Play Integrity (banking, payments, some streaming) may refuse.
- Aurora is an unofficial client. Use its anonymous mode; Google may restrict accounts used with it.
- microG gives apps location from GPS; it is not set up as the system's network location provider.
- `DUMP`, `MANAGE_USB` and `MODIFY_PHONE_STATE` are denied to microG on purpose.

## Checks on the unit

Clean boot and `getenforce` = `Enforcing`; microG Settings → Self-Check (signature lines ticked); YouTube
(`com.google.android.youtube`) installs from Aurora, opens and plays; then the POS checklist: printer, chip,
swipe, tap, mobile data.

Offline tests: `python3 provision/factory/microg/test_microg.py`.
