# Transport: the posrelay socket and the POSIL protocol

Every POS peripheral (printer, contact chip, contactless, magstripe) is driven with **POSIL**
messages on one Unix stream socket, `/dev/socket/posrelay`. This file is the complete client-side
spec. The peripheral files only list commands and sequences.

Evidence tags as in [README.md](README.md). Deep reference: `research/diag_20261217/pos_re/POSIL_PROTOCOL_v2.md`.

## 1. Endpoint and who may connect

| Item | Value |
|---|---|
| Path | `/dev/socket/posrelay` (created by init; `srw-rw-rw- system system`, label `posrelay_socket`) |
| Android | `new LocalSocketAddress("posrelay", LocalSocketAddress.Namespace.RESERVED)` |
| Native | `socket(AF_UNIX, SOCK_STREAM, 0)` + `connect()` to the path above |
| Server | `posrelay` (uid system, `u:r:posrelay:s0`), started by init once `sys.boot_completed=1` and `init.svc.posil-daemon=running` |

A connection passes three gates, in this order:

1. **SELinux** (kernel, at `connect()`): the caller's domain needs `connectto` on `posrelay` and write
   on `posrelay_socket`. Only `pos_client_app` (the allow-listed app) has these rules; on lab images
   the permissive `su` domain also gets through. Every other domain, **including `adb shell`
   (`shell`)**, gets **`EACCES` at `connect()`**.
2. **Busy check** (posrelay, first thing after `accept()`): posrelay serves **one client at a time**.
   While a client is connected, while posrelay is still reaching the daemon for it, and for **up to
   3 s after a client dropped with readers open** (posrelay is closing them), a new client is
   accepted and closed at once (`busy: rejecting …` in `logcat -s posrelay`). It never queues.
3. **Peer uid** (posrelay, `SO_PEERCRED`): uid 0 and 1000 always pass. Any other uid must equal the
   uid (Android user 0) of a package listed in `/system/etc/posrelay.allow`, resolved again from
   `/data/system/packages.list` on every connect. Today the list holds only `com.clip.postest`.

A client rejected by gate 2 or 3 sees **EOF right after connect, before any frame**. After a quick
reconnect, retry with backoff rather than once. [INTEGRATION.md](INTEGRATION.md) explains how to get
an app through these gates.

## 2. Framing

Both directions use the same frame format:

```
[uint32 length, BIG-endian][payload: `length` bytes of android.os.Parcel data]
```

- Payload length from the client: **8..8192 bytes** (posrelay enforces this; 8192 is the daemon's own
  limit). From the daemon: 4..8192. Any other length is a protocol error: posrelay drops the client
  (closing any readers it left open, as in §6) and then the daemon connection.
- posrelay forwards whole frames byte for byte. It never rewrites serials.
- SHOULD: write each frame (header and payload together) with one `write()`. `PosLink` does this.

### Parcel encoding (32-bit little-endian)

| Writer | Bytes |
|---|---|
| `writeInt(v)` | 4 bytes, little-endian |
| `writeLong(v)` | 8 bytes, little-endian |
| `writeByteArray(b)` | `int32 len`, then `len` bytes, zero-padded to a multiple of 4 |
| `writeByteArray(null)` | `int32 -1` (`FF FF FF FF`) |

A Java `android.os.Parcel` from the same Android release is byte-compatible, but the reference code
encodes by hand (`PosilCodec.Out`) so that it can run in host tests.

## 3. Requests

```
int32  word    = (cmd & 0x0FFFFFFF) | (spId << 28)     // spId is always 0: word == cmd
int32  serial  // unique per request (§7)
...    args    // by the command's argument kind
```

| Argument kind | Wire args | Example commands |
|---|---|---|
| void | nothing | 1, 3, 33, 34, 35, 64, 68, 96, 97, 99 |
| ints | `int32 count` (≥ 1), then `count` × `int32` | 2, 4, 65, 67 |
| bytes | one byteArray (may be `null`) | 48, 49, 51, 66, 98, 100 |
| print | `int32 total`, `int32 idx`, byteArray `chunk` | 50 |
| long | `int32 count`, then `count` × `int64` | 6 (unused) |

Conventions used in all files: "ints `[1, on]`" means count 1 followed by `on`; "ints `[2, mode,
channel]`" means count 2 followed by two values. `PosilCodec.ints(a, b)` writes the count for you.

An ints command with count 0 is rejected by the daemon with no reply. The full command table is in
[REFERENCE.md](REFERENCE.md) §1.

## 4. Solicited replies

```
int32  type    = 0
int32  serial  // echo of the request's serial
int32  error   // see the table below
...    payload // depends on the command's reply kind; may be present even when error != 0
```

| `error` | Name | Meaning |
|---|---|---|
| 0 | SUCCESS | The daemon executed the request. For GeneralRsp replies also check `code`. |
| 1 | SP_NOT_AVAILABLE | The SP is not READY (state 1), or the UART channel is down. |
| 2 | GENERIC_FAILURE | Daemon-side failure: no SP ACK, or a print job already aborted (see PRINTER.md). |
| 3 | REQUEST_NOT_SUPPORTED | Unknown or refused command, printer not present, **or blocked by posrelay** (`SP_POWER(0)`, PED ids). |
| 4 | CANCELLED | Cancelled. |

Reply kinds (the kind is fixed per command id; `PosilCodec.replyKind(cmd)`):

| Reply kind | Commands | Payload | Success test |
|---|---|---|---|
| void | 2, 3, 4, 5, 6, **33 MAGCARD_OPEN**, **50 PRINTER_PRINT** | none to decode. **The live daemon appends 20 bytes** `04000000` + 16 zero bytes: ignore them. **[V]** | `error == 0` |
| ints | 1 | `int32 count`, `count` × `int32` | `error == 0` |
| GeneralRsp | every other command in this guide (rare ids 81, 85, 86, 253, 255, 0xFFF8, 0xFFF9 differ; all unused) | 9 fields, below | `error == 0 && code == 0` |

### GeneralRsp layout

Offsets are into the payload (after the 4-byte length):

| Offset | Field | Notes |
|---|---|---|
| 0 | `type` = 0 | |
| 4 | `serial` | |
| 8 | `error` | |
| 12 | `startTag` | SP frame echo; ignore |
| 16 | `packLen` | ignore |
| 20 | `packNo` | ignore |
| 24 | `cmd` | SP frame command. It appears to equal the POSIL request id (MSR replies carry 33–35; event ids are `0x1000 \| SP cmd`, e.g. 4146 = `0x1000 \| 0x32`) **[RE]**. Do not branch on it except for event 4099 |
| 28 | **`code`** | **SP status word: 0 = success.** Non-zero values are listed in [REFERENCE.md](REFERENCE.md) §4 |
| 32 | `data` length | `int32`; −1 = null |
| 36 | **`data`** | the result bytes (ATR, R-APDU, printer status, card UID, track TLVs…), padded to 4 |
| … | `endTag`, `lrc` | two more `int32`; ignore (tolerate their absence) |

`posrelay`'s own refusal (for `SP_POWER(0)` and PED ids) is a void-shaped reply with error 3:
`[0][serial][3][4][0][0][0][0]`.

## 5. Unsolicited events

```
int32  type = 1
int32  word = (id & 0x0FFFFFFF) | (spId << 28)     // spId 0
...    payload
```

Events a client must handle (others can be ignored; the full list is in REFERENCE.md §2):

| id | Name | Payload | Meaning and action |
|---|---|---|---|
| 4096 (0x1000) | POSIL_CONNECTED | ints `[1][4]` | First frame of every connection (version 4). **[V]** |
| 4097 (0x1001) | SP_STATE_CHANGED | bare `int32 state` | Sent right after 4096 and on every change. Wait for **3**. **[V]** |
| 4099 | CMD_FAILED_BECAUSE_INPIN | GeneralRsp | A command was refused because PIN entry is active (should not happen without PED use). If `cmd == 50`, abort the print job. **[RE]** |
| 4121 | SP_SLEEP | none | SP went to sleep. `SCREEN_STATE [1,1]` cancels the daemon's go-to-sleep timer; whether it wakes an SP that is already asleep is **[U]**. **[RE]** |
| 4129 (0x1021) | MAGCARD_STRIP_INFO_RET | GeneralRsp, `data` = track TLVs | Swipe data (**sensitive**, see MSR.md). Seen live only as a ~40-byte echo after MAGCARD_OPEN **[V]**; that it carries real swipes in the GET_DATA format is **[RE]**. |
| 4146 (0x1032) | PRINTER_PRINT_RET | GeneralRsp, `code` = print status | One per chunk; non-zero `code` = print error. **[V]** |
| 65532 (0xFFFC) | SP_RESET_STATUS | GeneralRsp, `data[0]`: 0 = resetting, 1 = back | Treat the SP as unavailable on 0; READY on 1, or 30 s after 0 if nothing else arrives (OEM rule). **[RE]** |

SP states (payload of 4097):

| State | Name | What the daemon accepts |
|---|---|---|
| 0 | OFF | only commands 1 and 2. Recover with `SP_POWER [1,1]`. |
| 1 | UNAVAILABLE | only command 1; everything else gets error 1 |
| 2 | NOT_READY | all |
| **3** | **READY** | **all. The normal state.** |
| 4 | ON | all |

## 6. Session lifecycle

What a correct client does, in order. `PosLink` implements all of it.

1. **Connect.** On failure retry with backoff (the app uses 1 s doubling to 10 s). posrelay starts
   after boot completes, and `xc-posild` only listens about 10 s after it starts. While you are
   connected, posrelay itself retries the daemon (250 ms doubling to 4 s).
2. **Expect 4096 within about 5 s.** EOF before 4096 means you were rejected (§1). Silence means
   posrelay is still reaching the daemon: keep waiting.
3. **Expect 4097 with the current state; wait until it is 3.** Requests sent earlier get error 1.
   The app gives up waiting for a request after 3 s (`READY_GATE_MS`) and keeps the connection.
4. **Send `SCREEN_STATE [1,1]` (command 4) on every transition into READY.** posrelay also sends
   one itself on READY; sending yours too is harmless.
5. **Wrap each reader or print session in a keepalive:** send `SCREEN_STATE [1,1]` at the start of
   the session and **every 20 s while it is open.** Without it, the daemon puts the SP to sleep after
   about 30 s idle and the magstripe reader misses swipes. **[V]** (`PosLink.beginSession` /
   `endSession`.)
6. **Send requests, match replies by serial,** and route events to listeners.
7. **Close readers you opened** (PICC 68, MSR 34, ICC 99) in a `finally` block.
8. **On EOF or I/O error:** fail all pending requests, reconnect, and start again at step 2.

Behaviour of posrelay (51/51 offline tests; the first point is also exercised live by the app):
- **[V]** Each client session gets a **fresh daemon connection**, so 4096 and the current 4097 arrive on
  every connect.
- **[offline-tested]** If your client disappears with readers open, posrelay closes them (PICC 64→68, MSR 33→34,
  ICC 97/100→99) with its own serials, swallows the replies, and resets the NFC coexistence node.
- **[offline-tested]** It never forwards replies to its own requests (serials `0x7F000000 + cmd`).

Never send `SP_POWER [1,0]`. If you see state 0 after startup, send `SP_POWER [1,1]`.

## 7. Serials

- **MUST:** a serial is never reused within a connection. A reused serial makes the daemon log
  `invalid command block for token N` and no reply ever comes. **[V]**
- SHOULD (the app's rule): one process-wide counter, random 30-bit start, incremented per request,
  never reset on reconnect, never reused for retries (`Serials.java`).
- Avoid `0x7F000000`–`0x7F00FFFF`: posrelay reserves that range for its own requests (it logs a
  warning).
- `posilcmd` restarts at 100 on every run and worked across runs, so uniqueness is per connection;
  the process-wide rule is the safe default.

## 8. Timeouts, threading, concurrency

Timeouts App v3 uses per request (the daemon waits for SP ACKs, so they are generous):

| Request | Timeout |
|---|---|
| GET_SP_STATUS, SP_POWER, SCREEN_STATE | 3 s |
| SYS_GET_VERSION, PRINTER_CHECK, PRINTER_SET_PARAM, PICC open/detect/remove/close, ICC select/detect/close, MSR open/get/close | 5 s |
| PRINTER_PRINT (per chunk), PRINTER_CTRL_FEED, ICC open, PICC APDU | 10 s |
| ICC APDU | 15 s |

- One connection per process. A reader thread decodes frames and completes pending requests by
  serial. Event listeners run on that thread: they MUST NOT block and MUST NOT issue requests (hand
  work to another thread).
- `PosLink.request()` throws `IllegalStateException` on the main thread.
- `PosLink` lets several threads send at once; the daemon executes requests one by one against the
  SP. Live tests used **one peripheral at a time [V]**; two peripherals at once is **[U]**. SHOULD:
  run one peripheral session at a time.
- After a timeout, the late reply (if any) arrives for an unknown serial and is dropped (logged).

## 9. Byte-exact examples

Generated with App v3's `PosilCodec` (`encodeFrame`). Words are grouped by 4 bytes; the first word
is the big-endian length, the rest is the little-endian Parcel. Serials are arbitrary examples.

```
SCREEN_STATE [1,1], serial 0x101
  00000010 04000000 01010000 01000000 01000000
GET_SP_STATUS, serial 0x102
  00000008 01000000 02010000
PRINTER_CHECK (null byteArray), serial 0x103
  0000000C 30000000 03010000 FFFFFFFF
PRINTER_SET_PARAM gray=1200 (TLV 41 02 04B0), serial 0x104
  00000010 31000000 04010000 04000000 410204B0
PRINTER_PRINT total=2 idx=1, chunk = [0x18] (blank feed, 24 dots), serial 0x108
  00000018 32000000 08010000 02000000 01000000 01000000 18000000
PRINTER_CTRL_FEED 96 dots (TLV 45 04 00000060), serial 0x109
  00000014 33000000 09010000 06000000 45040000 00600000
ICCARD_SELECT_SLOT [00], serial 0x10A
  00000010 64000000 0A010000 01000000 00000000
ICCARD_APDU SELECT "1PAY.SYS.DDF01", serial 0x10D
  00000020 62000000 0D010000 14000000 00A40400 0E315041 592E5359 532E4444 46303100
PICCARD_DETECT mode 0 (ints [1,0]), serial 0x10E
  00000010 41000000 0E010000 01000000 00000000
PICCARD_REMOVE 'R' channel 0 (ints [2,82,0]), serial 0x10F
  00000014 43000000 0F010000 02000000 52000000 00000000
MAGCARD_OPEN, serial 0x110
  00000008 21000000 10010000
```

Received payloads (length prefix omitted), and how `PosilCodec.decode` reads them:

```
4096 POSIL_CONNECTED     01000000 00100000 01000000 04000000            -> event 4096, ints [4]
4097 SP_STATE_CHANGED    01000000 01100000 03000000                     -> event 4097, state 3 READY
void reply (MAGCARD_OPEN, serial 0x110)
                         00000000 10010000 00000000 04000000 00000000 00000000 00000000 00000000
                                                                        -> error 0, ok (20 trailing bytes ignored)
GeneralRsp (PICCARD_DETECT, serial 0x10E, no card; startTag/packLen/packNo/endTag/lrc values illustrative)
                         00000000 0E010000 00000000 02000000 00000000 00000000 41000000 19F30000 FFFFFFFF 03000000 00000000
                                                                        -> error 0, code 0xF319, data null -> not ok
```

## 10. Writing a client in another language

Port these pieces, in this order, and test each against the hex above:
1. `Out` writer (int, long, byteArray with padding, null = −1) and the frame header.
2. Request encoder: `[cmd][serial][args]`.
3. Frame reader: read exactly 4 bytes, check 1..8192, read exactly `length` bytes, handle EOF.
4. Decoder: `type`, then (`serial`, `error`, payload by the reply kind of the command you sent) or
   (`id`, payload by the event table). Never throw on short or extra bytes; keep leftovers.
5. The lifecycle of §6 and the serial rule of §7.

Existing ports to copy from:
- `research/diag_20261217/livetest/posilcmd.c`: about 50 lines of C (it prints raw replies and
  redacts MSR data).
- `research/diag_20261217/posrelay/test/client.py`: a Python client.
- `research/diag_20261217/posrelay/test/fake_posild.py`: a fake daemon that mimics the live reply
  shapes, for offline tests with no hardware ([INTEGRATION.md](INTEGRATION.md) §7).
