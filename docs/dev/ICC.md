# Contact chip (ICC) and SAM slots

Read [TRANSPORT.md](TRANSPORT.md) first. Reference code: `IccProto.java`, `Apdu.java` and
`IccReaderController.java` in `research/diag_20261217/app_v2/src/com/clip/postest/`.

## 1. Slots

| Slot | What | Status |
|---|---|---|
| **0** | customer contact-chip slot (EMV cards) | **[V]** |
| 1..N | SAM/PSAM sockets | **[U]**: N is unknown. OEM software allows up to 10. The app only probes 1..4 with SELECT_SLOT + DETECT. |

One SP channel serves all slots. The active slot is whatever the last `ICCARD_SELECT_SLOT` chose.

## 2. Commands

| id | Name | Args | Reply | Meaning | Status |
|---|---|---|---|---|---|
| 100 | ICCARD_SELECT_SLOT | bytes `[slot][param TLVs…]` | GeneralRsp | choose slot and parameters | **[V]** |
| 96 | ICCARD_DETECT | void | GeneralRsp | **`code == 0` ⇒ card present** | **[V]** |
| 97 | ICCARD_OPEN | void | GeneralRsp, `data` = **ATR** | power up and reset the card | **[V]** |
| 98 | ICCARD_EXEC_APDU_CMD | bytes = C-APDU | GeneralRsp, `data` = response ‖ SW1 SW2 | send one APDU | **[V]** |
| 99 | ICCARD_CLOSE | void | GeneralRsp | power down | **[V]** |
| 101 | ICCARD_ENABLE_AUTO_GET_RESPONSE | ints `[1, en]` | GeneralRsp | never used by the OEM; not on the app's allowlist | **[RE]** |
| 102 | ICCARD_EXEC_MEMORYCARD_CMD | bytes = TLVs | GeneralRsp | memory cards (SLE44xx etc.); not on the app's allowlist | **[RE]** |

### Slot parameters (optional TLVs after the slot byte)

| Tag | Parameter | Values |
|---|---|---|
| `0x41` | baud rate | 17 = 9600, 18 = 19200, 19 = 38400 |
| `0x42` | voltage | 0 = 5 V, 1 = 1.8 V, 2 = 3 V |
| `0x43` | WTX | **[RE]**, format not known |

The OEM default and the verified form is the bare slot byte: `[00]`. With parameters, slot 0 at
9600 baud and 5 V is `00 41 01 11 42 01 00` (`IccProto.selectSlot(0, 17, 0)`).

## 3. Sequence (verified)

```
SCREEN_STATE [1,1]                    (session start; keepalive every 20 s)
ICCARD_SELECT_SLOT [00]               -> ok
loop every 300 ms (app: up to 20 s):
    ICCARD_DETECT                     -> code 0 = card present; non-zero = no card yet
ICCARD_OPEN                           -> data = ATR (live: 19 bytes)
ICCARD_EXEC_APDU_CMD <C-APDU>         -> data = R-APDU || SW1 SW2   (repeat)
ICCARD_CLOSE                          (always, in finally, if SELECT_SLOT succeeded)
```

- The DETECT code for "no card" was not recorded **[U]**. Treat any non-zero `code` as "not
  present".
- Check `data.length >= 2` before splitting off SW1 SW2 (`Apdu.Resp`).
- Live: `SELECT 1PAY.SYS.DDF01` (contact PSE) returned **`6A82`** on the test card. That is normal:
  many cards have no contact PSE **[V]**. The app then tries the name `2PAY.SYS.DDF01` and a list of
  public payment AIDs (`Apdu.CANDIDATE_AIDS`), SELECT only (no live run of this fallback is
  recorded **[U]**).

### GET RESPONSE

The OEM default (AUTO) does nothing on the host, which suggests the SP handles `61xx`/`6Cxx`
itself, so those status words should not reach you (inferred **[U]**). As a safety net, the app still handles them on the host (`IccReaderController.transceive`,
at most 8 rounds):
- `61 xx` → send `00 C0 00 00 xx` and append the data;
- `6C xx` → resend the original command with `Le = xx`.

### Switching slots

Re-send `ICCARD_SELECT_SLOT` whenever you change slot, before OPEN or an APDU (OEM rule) **[RE]**.
After a SAM probe the app re-selects slot 0. Probe a SAM with SELECT_SLOT + DETECT only: no
power-up and no APDU, unless you know what the SAM is for.

## 4. APDU helpers (`Apdu.java`)

| Helper | Bytes |
|---|---|
| `selectByName("1PAY.SYS.DDF01")` | `00 A4 04 00 0E 31 50 41 59 2E 53 59 53 2E 44 44 46 30 31 00` |
| `selectAid(aid)` | `00 A4 04 00 Lc <aid> 00` |
| `getResponse(le)` | `00 C0 00 00 le` |
| `fciSummary(body)` | DF name (84), AIDs (4F), labels (50), priority (87), preferred name (9F12), SFI (88) |

Frame for the PSE SELECT above (serial 0x10D):
`00000020 62000000 0D010000 14000000 00A40400 0E315041 592E5359 532E4444 46303100`.

## 5. Rules for chip data

- **NEVER send a PIN** to the card (`VERIFY`, INS `0x20`) or any PED/PIN command (README rule 2).
- Directory data (FCI: AIDs, labels, priorities) is not cardholder data; the app shows it.
- If you read records (`READ RECORD`), the **PAN (tag 5A), track 2 equivalent (tag 57) and
  cardholder name (5F20)** are cardholder data: apply the [MSR.md](MSR.md) §5 privacy contract
  (mask to first 6 + last 4, never log or store, zero buffers). The app stops at SELECT, so it never
  reads them.
- Memory-card commands (102) can write to the card. Do not send them unless that is the goal and the
  card is yours.
