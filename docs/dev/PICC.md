# Contactless (PICC)

Read [TRANSPORT.md](TRANSPORT.md) first. Reference code: `PiccProto.java`, `Apdu.java` and
`NfcReaderController.java` in `research/diag_20261217/app_v2/src/com/clip/postest/`.

The contactless reader belongs to the **secure processor** and is reached only through POSIL. Do not
use `android.nfc` for card reading: it is not the path to this reader (whether an Android NFC HAL
exists on the vendor is **[U]**).

## 1. Commands

| id | Name | Args | Reply | Status |
|---|---|---|---|---|
| 64 | PICCARD_OPEN | void | GeneralRsp | **[V]** |
| 65 | PICCARD_DETECT | ints `[1, mode]` | GeneralRsp: `code 0` + `data` = card info | **[V]** (mode 0) |
| 66 | PICCARD_EXEC_APDU_CMD | bytes = C-APDU | GeneralRsp: `data` = response ‖ SW1 SW2 | **[V]** |
| 67 | PICCARD_REMOVE | ints `[2, mode, channel]` | GeneralRsp | **[V]** ('R') |
| 68 | PICCARD_CLOSE | void | GeneralRsp | **[V]** |
| 69–75 | MIFARE / M1 / raw / VICC commands | see `POSIL_PROTOCOL_v2.md` §7 | GeneralRsp | **[RE]**, not on the app's allowlist |

## 2. The NFC / touch coexistence node (handled for you)

The NFC antenna shares space with the touch controller. Before the reader opens, the touch
controller must be told, through
`/sys/devices/platform/11007000.i2c/i2c-0/0-003c/omnivision_tcm.0/nfc_mode`
(`persist.sys.tp_nfc_compatible=8` on this board). Writing `1` is part of the verified sequence
**[V]**; that detection fails without it is inferred, not proven **[U]**.

The node exists only on units with the TD4160 panel. On a unit with the ILI9883C panel (touch driver
`ILITEK_TDDI`) it is absent: posrelay logs `nfc_mode: open … failed: No such file or directory` and
carries on, and a contactless read was seen to work there (2026-12-20) **[V]**.

**posrelay does this; your app MUST NOT try** (SELinux lets only posrelay write the node, and reads
return EIO):
- it writes `1` before it forwards `PICCARD_OPEN`;
- it writes `0` about 50 ms after the reply to `PICCARD_CLOSE` (or 3 s after the close if no reply
  comes), and at the end of every client session.

Consequence: after a `PICCARD_CLOSE`, **wait about 200 ms before the next `PICCARD_OPEN`,** so the
delayed `0` lands first. posrelay also cancels a pending `0` on OPEN, but the app keeps the pause.
While `nfc_mode` is 1, touch behaviour may change **[U]**: close the reader as soon as you are done.

## 3. Sequence (verified)

```
SCREEN_STATE [1,1]                    (session start; keepalive every 20 s)
PICCARD_CLOSE                         (reset; any result is fine)
sleep 200 ms
PICCARD_OPEN                          -> ok
loop about once a second (app: up to 30 s):
    PICCARD_DETECT [1, 0]             -> 0xF319 = no card; 0xF37C = several cards; 0 + data = card
parse data (§4)
PICCARD_EXEC_APDU_CMD SELECT 2PAY.SYS.DDF01   -> SW 9000 + FCI (AIDs, labels)
PICCARD_REMOVE [2, 'R', channel]      -> 0 or 0xF37A (card already gone: not an error)
PICCARD_CLOSE                         (always, in finally, if OPEN succeeded)
```

Live: a Visa debit card answered the PPSE SELECT with AID `A0000000031010`, label "VISA DEBITO". **[V]**
APDUs follow the same `61xx`/`6Cxx` rules as [ICC.md](ICC.md) §3 (the app allows 4 rounds).

### DETECT modes

| Mode (int) | Meaning | Status |
|---|---|---|
| **0** | ISO 14443 (A or B) | **[V]**, the default |
| 1 | EMV | **[U]** (inferred) |
| 65 (`'A'`) | Type A only | **[U]**: the OEM passes the string "A"; the int encoding is a guess |
| 66 (`'B'`) | Type B only | **[U]**: as for 'A' |

The OEM's `detect(String)` was not fully decompilable. It also accepts "10".."13" and "20".."23"
**[RE]**; their int encoding is unknown. Use mode 0.

### REMOVE modes

`'E'` (69) EMV removal, `'H'` (72) halt (OEM default), **`'R'` (82) remove (verified)**, `'S'` (83)
stop. The channel is `data[1]` from DETECT.

## 4. DETECT reply data

Live example, 43 bytes: `41 00 07 <UID 7 B> 20 00 00 41 02 <ATQA> 42 02 xx <SAK> 43 14 <ATS 20 B>`.

| Bytes | Meaning |
|---|---|
| `data[0]` | card type (`0x41` = `'A'`) |
| `data[1]` | logical channel (use it in PICCARD_REMOVE) |
| `data[2]` | UID length L (4..10) |
| `data[3 .. 3+L)` | UID |
| next 3 bytes | not interpreted by the OEM |
| rest | TLVs: `0x41` ATQA, `0x42` (last byte = SAK), `0x43` ATS |

`PiccProto.parseDetect` implements this (with a fallback for other layouts). SAK families
(`CardInfo.sakText`): bit 0x20 = ISO 14443-4 (EMV, DESFire), bit 0x08 = MIFARE Classic family,
`0x00` = Type 2 (Ultralight, NTAG).

## 5. Codes

| `code` | Meaning |
|---|---|
| 0 | card found / OK |
| `0xF319` | no card in the field (DETECT) **[V]** |
| `0xF37C` | more than one card in the field **[RE]** |
| `0xF37A` | card already removed (REMOVE); not an error **[V]** |

## 6. Rules

- The UID and the FCI (AIDs, labels) are not cardholder data. Reading records that contain the PAN
  (tags 5A, 57, 5F20) puts you under the [MSR.md](MSR.md) §5 privacy contract.
- NEVER send a PIN or a PED command. Card emulation (0xFFFA) is blocked by posrelay.
