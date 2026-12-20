# Magstripe reader (MSR)

Read [TRANSPORT.md](TRANSPORT.md) first. Reference code: `MsrProto.java` and
`MsrReaderController.java` in `research/diag_20261217/app_v2/src/com/clip/postest/`.

**§5 (privacy contract) is mandatory for any code that touches swipe data.**

## 1. Commands and event

| id | Name | Args | Reply | Status |
|---|---|---|---|---|
| 33 | MAGCARD_OPEN | void | **void**: judge by `error` only | **[V]** |
| 35 | MAGCARD_GET_DATA | void | GeneralRsp: `code 0` + `data` = track TLVs; **`0xFD43` = no swipe yet** | **[V]** |
| 34 | MAGCARD_CLOSE | void | GeneralRsp | **[V]** |
| event 4129 | MAGCARD_STRIP_INFO_RET | — | GeneralRsp, same `data` format as GET_DATA | seen live only as an echo after OPEN **[V]**; swipe data in it **[RE]** |

The daemon forwards a swipe as event 4129 whenever the SP reports one, so **poll GET_DATA and listen
for 4129 at the same time**; take whichever delivers real track data first.

## 2. Keep the SP awake (required)

Send `SCREEN_STATE [1,1]` when the reader opens and **every 20 s while it is open**. Otherwise the
daemon's go-to-sleep timer (about 30 s idle) puts the SP to sleep and **swipes are missed**. **[V]**
`PosLink.beginSession("msr")` / `endSession("msr")` do this.

## 3. Sequence (verified)

```
SCREEN_STATE [1,1]                    (and every 20 s until CLOSE)
MAGCARD_OPEN                          -> error 0
until a swipe or timeout (app: 30 s):
    every 2 s: MAGCARD_GET_DATA       -> 0xFD43 = nothing yet
    meanwhile: event 4129             -> candidate
    accept ONLY if code == 0 (an event 4129 without a GeneralRsp code, -1, also counts)
    AND at least one of tracks 1..3 is non-empty
MAGCARD_CLOSE                         (always, in finally, if OPEN succeeded)
```

Two traps seen live, neither of them a swipe **[V]**:
- `GET_DATA` can return `code 0` with **three empty tracks**;
- a **~40-byte 4129** status/echo arrives right after `MAGCARD_OPEN`.

`MsrProto.hasTrackData(data)` filters both. Wipe and discard anything that is not a swipe, and any
4129 that arrives while no session is open.

## 4. Data format

`data` is a TLV list (1-byte tag, BER-style length): **tag = track number (1, 2, 3)**, value = the
track characters as ASCII (plain-text mode). Live swipes (read through GET_DATA): track 1 = 76 bytes, track 2 = 32–33 bytes.
Whether start/end sentinels and the LRC are included is **[U]**; `MsrProto` accepts both.

| Track | Standard | Layout (sentinels optional) |
|---|---|---|
| 1 | IATA | `%` `B` PAN `^` NAME `^` YYMM SSS discretionary `?` |
| 2 | ABA | `;` PAN `=` YYMM SSS discretionary `?` |
| 3 | — | rarely present; not parsed |

Encrypted modes (OEM data types 2, 3, 4) were host-side HSM features of the OEM SDK and are out of
scope.

## 5. Privacy contract (MUST)

Swipe data is cardholder data. `CLAUDE.md` §6 rule 9 applies to every line of code, log, file, UI
and commit:

1. **NEVER log track bytes**, a full PAN, the name, the expiry date, the service code or the
   discretionary data. Log lengths only (e.g. `T1=76 T2=33`). `MsrProto.layout()` and
   `Summary.lengthsOnly()` are log-safe.
2. **NEVER store** them (files, databases, preferences, crash reports) or **transmit** them.
3. **Display at most the masked PAN:** first 6 + last 4 digits (`MsrProto.mask`; PANs under 13
   digits show only the last 4).
4. **Zero every buffer** that held track data as soon as it is parsed (`MsrProto.summarize(data,
   true)` zeroes its input), including events you discard.
5. Never turn track data into a `String` (immutable, cannot be wiped). `MsrProto` works on `byte[]`
   and `char[]` only.
6. Hex dumps of replies and events: skip `data` for commands 33–35 and event 4129
   (`PosilConst.isSensitiveReq` / `isSensitiveUnsol`). `posilcmd` redacts them.

The safe pattern:

```java
// worker thread, inside beginSession/endSession
PosilCodec.Rsp g = link.msrGetData();
if (g.error == 0 && g.code == 0 && MsrProto.hasTrackData(g.data)) {
    MsrProto.Summary s = MsrProto.summarize(g.data, true);   // g.data is zeroed here
    Log.i(TAG, "swipe " + s.lengthsOnly());                 // lengths only
    for (String line : s.lines()) show(line);                // masked PAN, lengths, Luhn flag
} else if (g.data != null) {
    java.util.Arrays.fill(g.data, (byte) 0);                 // not a swipe: wipe anyway
}
```

`Summary` holds only lengths, the track-1 format code, the masked PAN, its digit count, a Luhn flag
and "present (hidden)" flags. It never holds the name, expiry or service code.
