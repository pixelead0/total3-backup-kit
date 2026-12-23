# Apps on the POS hardware

- **Lab image: every installed app, nothing to configure** (K44). `adb install` any normally signed app, with any
  package name, key or target SDK, and it can use the readers, the printer, the front display and the PED
  commands. With `--microg`, that includes anything installed from Aurora Store.
- **Clean image: only the apps named at build time**, with `--pos-app` (below). PED commands are blocked.

On both, an app talks POSIL to `/dev/socket/posrelay` ([dev/TRANSPORT.md](dev/TRANSPORT.md)), one client at a
time, and `SP_POWER(0)` is refused.

**PED commands on a lab image.** 138, 157 and 241 erase keys; 129, 130, 139, 147, 65531 and 65535 write or manage
them; 148 and 149 belong to the vendor's remote unlock. The keys live in the secure processor, not in the eMMC the
kit backs up, so do not count on `restore` to bring them back. Use test cards and test PINs only.

# Clean images: `--pos-app`

A clean image lets exactly one app talk to the card readers and the printer: the POS Test app it preinstalls
(`com.clip.postest`). Everything goes through `posrelay`, and three things in the image decide who may
use it:

| Where in the image | What it says |
|---|---|
| `/system/etc/posrelay.allow` | the package names `posrelay` accepts (it resolves each to its uid on every connect and compares it with the peer's) |
| `/system/etc/selinux/plat_mac_permissions.xml` | a `<signer>` with the app's signing certificate, which gives the app a `seinfo` |
| `/system/etc/selinux/plat_seapp_contexts` | a line that puts the package with that `seinfo` in the `pos_client_app` domain, the only app domain the policy lets write to the `posrelay` socket |

An app that is not in all three is an ordinary `untrusted_app`: it can open the socket path and gets
`avc: denied { write }`.

## Adding an app

The factory option `--pos-app PKG:CERTFILE` (repeatable) adds the three entries for one more app. The app
itself is **not** put in the image: install it with `adb install` as usual. Only its identity is.

```sh
./provision.sh build --unit k1352-… --profile clean --carrier ~/clip_units/k1352-…/carrier.json \
  --factory-arg=--pos-app --factory-arg=com.example.reader:/path/to/cert.hex
```

`CERTFILE` holds the app's signing certificate as hex DER on one line. From a signed APK:

```sh
apksigner verify --print-certs-pem app.apk \
  | sed -n '/BEGIN CERTIFICATE/,/END CERTIFICATE/p' | openssl x509 -outform DER | od -An -tx1 | tr -d ' \n' > cert.hex
```

What the factory does with it:

- one `seinfo` per certificate (`posclient2`, `posclient3`, …; `posclient` stays the POS Test app's).
  Several apps signed with the same key share one `seinfo`, and each still needs its own `--pos-app`:
  the package name is part of both the SELinux line and the allow list.
- refuses a certificate that is already a signer in the image (the POS Test app's, or a platform key);
- records each app in `inputs.tsv` and logs a `NOTE` line, and after the build checks that the three
  entries are in the image. `lib/verify_policy.sh` checks the result like any other build.

Without the option the image is the same as before it existed.

## What it gives the app, and what it does not

- The app runs in `pos_client_app` instead of `untrusted_app` and may connect to `posrelay`.
- `posrelay` still serves **one client at a time** (a second one gets EOF at once) and still blocks the
  PIN-pad commands and `SP_POWER(0)` (`sources/posrelay/README.md`).
- Use a **stable signing key**. With a debug key that gets regenerated the certificate changes, and the
  app silently becomes an `untrusted_app` again.
- Changing the list needs a new build and a flash. `./provision.sh flash --delta --no-wipe` writes only
  what changed and keeps `/data` (the installed apps). Proven on a unit on 2026-12-20: 3 of 83 `super`
  slices plus misc, about a minute, and an app with target SDK 35 landed in `pos_client_app`.

A list that changes without a flash would need `posrelay` to admit by something other than the package
name. That is not made.
