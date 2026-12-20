# Thermal printer

Read [TRANSPORT.md](TRANSPORT.md) first. Reference code: `PrinterProto.java` (encoding, status
decode) and `PrinterController.java` (the job loop) in `research/diag_20261217/app_v2/src/com/clip/postest/`.

## 1. The device

| Property | Value |
|---|---|
| Width | **384 dots per line = 48 bytes per line**, 1 bit per dot |
| Bit order | MSB of each byte = leftmost dot; **1 = black** |
| Page height | continuous roll (PRINTER_CHECK reports `pixelY = 0xFFFF`) **[V]** |
| Model string | `H_H_PRT48GE` **[V]** |
| Sensors | paper present, head temperature (°C) **[V]** |
| Fonts, alignment, spacing | none on the device: you render an image on the host, then send dots |

## 2. Commands

| id | Name | Args | Reply | Status |
|---|---|---|---|---|
| 48 | PRINTER_CHECK | bytes: **`null`** (always) | GeneralRsp, `data` = status | **[V]** |
| 49 | PRINTER_SET_PARAM | bytes: **one** TLV | GeneralRsp | **[V]** |
| 50 | PRINTER_PRINT | print: `int total, int idx, byteArray chunk` | **void** (judge by `error`) | **[V]** |
| 51 | PRINTER_CTRL_FEED | bytes: TLV `45 04 <BE32 dot lines>` | GeneralRsp | **[V]** |
| event 4146 | PRINTER_PRINT_RET | — | GeneralRsp, `code` = result | **[V]** one per chunk |

TLV format: 1-byte tag, 1-byte length (< 0x80), big-endian value ([REFERENCE.md](REFERENCE.md) §5).

## 3. PRINTER_CHECK: status

`data` layout (`PrinterProto.decodeStatus`):

| Bytes | Meaning |
|---|---|
| `data[0]` | printer type; **0 = no printer** |
| `data[1..2]` | BE16 width in dots (384) |
| `data[3..4]` | BE16 height (`0xFFFF` = continuous) |
| `data[5..]` | TLVs: `01` name (ASCII), `02` temperature (1 **signed** byte, °C), `03` paper (1 byte: 1 = present, 0 = none) |

**Gate (OEM rule):** print only if `paper == 1` and `temperature < 70` °C. Warn at 65 °C or more.
App v3 is more lenient: it refuses only on type 0, `paper == 0` or temperature ≥ 70, and prints
anyway if PRINTER_CHECK fails or a field is missing. New code SHOULD apply the strict OEM rule. Live reading: 384 dots, `H_H_PRT48GE`, 31 °C, paper present. **[V]**

## 4. PRINTER_SET_PARAM: darkness and speed

Send **one TLV per request**. The OEM defaults below were verified live and gave good density:

| Tag | Parameter | Value | Default | Bytes |
|---|---|---|---|---|
| `0x41` | gray (density) | BE16 | 1200 | `41 02 04 B0` |
| `0x42` | heat point | 1 byte | 64 | `42 01 40` |
| `0x43` | step (speed) | BE16 | 400 | `43 02 01 90` |

- SHOULD: apply all three once per connection, before the first job (the app re-applies whenever
  the connection id changes). Whether the daemon keeps them across connections is **[U]**.
- Other values are **[U]** (the direction and range of each knob were not measured). Tags 0x44
  (power-off) and 0x48 (red, two-colour) exist in the OEM SDK and are unused **[RE]**.

## 5. Print job protocol

### Chunk format

A job is a list of chunks. Each chunk is one of:

| Chunk | Bytes | Limits |
|---|---|---|
| Raster | `[0x80 \| n]` then `n × 48` bytes | **1 ≤ n ≤ 20** lines, so at most **961 bytes** |
| Blank feed | `[n]` (high bit clear) | 1 ≤ n ≤ 127 dot lines, exactly 1 byte |

- **MUST NOT exceed 20 raster lines per chunk.** The OEM limit is 960 data bytes. Over **4115
  bytes the daemon aborts** (FORTIFY), and you lose the connection. The line field is 7 bits, so
  128 lines would encode as 0 lines.
- `n` MUST NOT be 0 in either form. A raster chunk's length MUST be exactly `1 + n × 48`.
  `PrinterProto.validateChunk` checks all of this; call it on every chunk.

### Sending

1. `total` = the number of chunks in the job (raster and blank). `idx` runs `0 .. total-1` in order.
2. Send **one `PRINTER_PRINT` at a time and wait for its reply** before sending the next. The reply
   is void: `error == 0` means the SP accepted the chunk.
3. `idx == 0` starts a new job and clears the daemon's last print error.
4. After every reply, drain the 4146 events received so far: **any `code != 0` aborts the job.**
5. After the last chunk, wait for completion: the job is done when the number of `code == 0` 4146
   events is at least `total - 1` (OEM rule). The app waits up to `15 s + 0.5 s × total`. Live: one
   4146 per chunk, no errors. **[V]**
6. Feed the paper past the tear bar: either append blank chunks to the job (the app adds 96 dots) or
   send `PRINTER_CTRL_FEED` afterwards (the live script fed 96 dots). Both work. **[V]**

Errors on a `PRINTER_PRINT` reply:

| `error` | Cause | What to do |
|---|---|---|
| 3 | the daemon's "printer present" flag is clear (its own start-up check failed) | Check PRINTER_CHECK; the daemon may need a restart (image-side). |
| 2 at `idx > 0` | the job was already aborted (paper ran out, overheat), or no SP ACK | Stop. Fix the cause, then start a new job at `idx = 0`. |
| 1 | SP not READY | Wait for 4097 = 3. |

Print result codes (`code` in 4146, and sometimes in GeneralRsp replies):

| Code | Meaning |
|---|---|
| `0x0000` | OK / progress |
| `0xFDA7` | **no paper** |
| `0xFDA6` | **overheat** |
| `0xFDA5` | parameter error |
| `0xFDA4` | no black mark (label mode) |
| `0x9998` | parameter value error |

An event 4099 (`CMD_FAILED_BECAUSE_INPIN`) whose `cmd == 50` also aborts the job **[RE]**.

### Complete sequence (verified)

```
SCREEN_STATE [1,1]                         (session start; keepalive every 20 s while printing)
PRINTER_CHECK (null)                       -> paper == 1 and temperature < 70 ?
PRINTER_SET_PARAM 41 02 04B0               (once per connection)
PRINTER_SET_PARAM 42 01 40
PRINTER_SET_PARAM 43 02 0190
PRINTER_PRINT (total=N, idx=0, chunk 0)    -> error 0     (drain 4146)
...
PRINTER_PRINT (total=N, idx=N-1, chunk)    -> error 0     (drain 4146)
wait until >= N-1 events 4146 with code 0
PRINTER_CTRL_FEED 45 04 00000060           (optional if blank chunks were appended)
```

The first live receipt: 150 dot lines = 7 chunks of 20 lines (`0x94`, 961 B) plus 1 chunk of 10
lines (`0x8A`, 481 B), then a 96-dot feed. `PrinterProto.job(new byte[150*48], 96)` produces those
8 raster chunks plus one blank chunk `[0x60]`.

## 6. Rendering on Android

```java
// 1. Draw anything into a bitmap at most 384 px wide (white background, black ink).
Bitmap bmp = Bitmap.createBitmap(384, heightPx, Bitmap.Config.ARGB_8888);
Canvas c = new Canvas(bmp);
c.drawColor(Color.WHITE);
Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
p.setColor(Color.BLACK); p.setTextSize(24f); p.setTypeface(Typeface.MONOSPACE);
c.drawText("TOTAL  $123.45", 0, 30, p);

// 2. Threshold to 1 bpp: luminance <= 127 and alpha >= 128 -> black. Narrower images are centred.
int[] px = new int[bmp.getWidth() * bmp.getHeight()];
bmp.getPixels(px, 0, bmp.getWidth(), 0, 0, bmp.getWidth(), bmp.getHeight());
byte[] raster = PrinterProto.pack1bpp(px, bmp.getWidth(), bmp.getHeight());

// 3. Chunk it (<= 20 lines each) and append a 96-dot feed. Every chunk is validated.
List<byte[]> chunks = PrinterProto.job(raster, 96);

// 4. Send (worker thread; event listener collects 4146 into a queue, see PrinterController).
for (int idx = 0; idx < chunks.size(); idx++) {
    PosilCodec.Rsp r = PosLink.get().printerPrint(chunks.size(), idx, chunks.get(idx));
    if (r.error != 0) { /* abort: see the error table */ break; }
    // drain the 4146 queue here; any code != 0 aborts
}
```

- Thresholding is a hard cut. For photos, dither (for example Floyd–Steinberg) before
  `pack1bpp`; dithering was not tested on this printer **[U]**.
- Text below about 20 px tall is hard to read on the receipt **[U]**; the app uses 20–44 px.
- `pack1bpp` is in `PrinterProto.java`. A raster may be any whole number of 48-byte lines.

## 7. Byte example

One raster line of all-black dots as chunk 0 of a 2-chunk job (serial 0x107):

```
00000048 32000000 07010000 02000000 00000000 31000000 81FFFFFF FFFFFFFF ... FF000000
 length   cmd 50  serial   total=2  idx=0    len=49   0x81 = 1 line, then 48 x FF, 3 pad bytes
```

## 8. Not needed, not supported

- Printer power: `/sys/devices/platform/sp_pay/vprinter_enable` is used only if
  `persist.sys.print_poweron=1`, which is not set. Nothing needs powering before a job. **[RE]**
- Black-mark (label) mode: TLVs 0x45 + 0x46 in CTRL_FEED; the OEM code has a bug in it. Not tested,
  do not use. **[RE]**
- The OEM's battery-dependent parameter tables (3600/3800 mV) are identical for both cases, so
  battery level does not change the parameters. **[RE]**
