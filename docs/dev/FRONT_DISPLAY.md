# Front (customer-facing) display

The small display that faces the customer is **not** on the secure processor and **not** an Android
display. It is a raw SPI panel behind a character device: you draw a full frame in memory and write
it in one go. Reference code: `PanelFormat.java` and `FrontDisplayController.java` in
`research/diag_20261217/app_v2/src/com/clip/postest/`.

## 1. The device

| Property | Value |
|---|---|
| Panel | ST77921 controller (per the app source), driver `lcm-spi.ko` |
| Native size | **172 × 378 pixels, portrait**; mounted **landscape** (content is rotated 270°) |
| Pixel format | **RGB565, big-endian byte order** (high byte first) **[V]** |
| Frame size | **130032 bytes** (172 × 378 × 2) |
| Frame node | `/dev/xcspilcm` (`crw-rw-rw- system system`, label `sublcm_device`) |
| Power node | `/sys/class/sublcm/screen_on`: write `0` or `1`; reads `1` |
| Brightness node | `/sys/class/sublcm/brightness`: write `0`..`100`; reads like `100 MAX:100` |
| Android integration | none: `DisplayManager`/`Presentation` do not see it **[U]** (it is a custom SPI panel driver) |

## 2. Access

| Node | App (`pos_client_app`) | Root (lab images) |
|---|---|---|
| `/dev/xcspilcm` | open and write **[V]**; read is allowed by policy but never used (no ioctl: the driver has none) | yes |
| `screen_on`, `brightness` | **[pending]**: works from build `bd3d3701…`, which labels them `sysfs_sublcm_ctl` and chmods them 0666 at boot (`clip_frontdisplay.rc`). On the installed `04668a34…`, the app gets **EACCES**. | verified on the OEM firmware (June); on AOSP **[U]** (the vendor rc makes them `system:system 0664`) |
| `/sys/class/sublcm/rgb`, `size` | **never touch** (`rgb` is a driver test fill) | don't |

## 3. Frame format

Pixel value (standard RGB565 from 8-bit channels):

```
v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
bytes: [v >> 8][v & 0xFF]                 // big-endian: high byte first
pixel (x, y) in the 172-wide portrait buffer -> offset 2 * (y * 172 + x)
```

| Colour | Bytes |
|---|---|
| red | `F8 00` |
| green | `07 E0` |
| blue | `00 1F` |
| white / black | `FF FF` / `00 00` |

**Little-endian packing is the classic bug:** red shows as blue, green as red, blue as green, and
white and black hide it. App v2 had it; App v3 fixed it (verified on the panel). Use the "RGB test"
pattern (red | green | blue bars, left to right) to check your code.

## 4. Writing a frame

- **MUST write the whole 130032-byte frame with a single `write()`.** A split write paints garbage.
  **[V]**
- Open, write, close per frame (the app does this); no ioctl, no mmap.

### Landscape drawing on Android

Draw in a **378 × 172 landscape** coordinate space and let the canvas rotate it into the 172 × 378
portrait buffer:

```java
Bitmap panel = Bitmap.createBitmap(172, 378, Bitmap.Config.ARGB_8888);   // portrait buffer
Canvas c = new Canvas(panel);
c.save();
c.translate(0, 378);          // PH
c.rotate(-90);                // now draw in landscape coordinates: x 0..377, y 0..171
c.drawColor(Color.BLACK);
Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
p.setColor(Color.WHITE); p.setTextSize(44f); p.setTextAlign(Paint.Align.CENTER);
c.drawText("$123.45", 378 / 2f, 172 / 2f + 16, p);
c.restore();

int[] px = new int[172 * 378];
panel.getPixels(px, 0, 172, 0, 0, 172, 378);
byte[] frame = PanelFormat.packFrame(px);              // 130032 bytes, big-endian RGB565
try (FileOutputStream o = new FileOutputStream("/dev/xcspilcm")) {
    o.write(frame);                                    // ONE write
}
```

Do this on a background thread (it is file I/O and a 130 KB conversion).

### Power and brightness (from build `bd3d3701…` for apps)

Write plain ASCII, **no newline**, then read back to confirm:

```java
try (FileOutputStream o = new FileOutputStream("/sys/class/sublcm/screen_on")) {
    o.write("1".getBytes(StandardCharsets.US_ASCII));        // "0" = off
}
try (FileOutputStream o = new FileOutputStream("/sys/class/sublcm/brightness")) {
    o.write(PanelFormat.brightnessValue(80).getBytes(StandardCharsets.US_ASCII)); // clamps 0..100
}
// read back: brightness reads e.g. "80 MAX:100" -> PanelFormat.parseBrightness(...)
```

`PanelFormat.explainIoError` turns `EACCES`/`ENOENT`/`EINVAL` into a plain explanation (EACCES on
the sysfs nodes means the image is older than `bd3d3701…`).

## 5. From a root shell (lab images)

```sh
# frame.bin = 130032 bytes, big-endian RGB565, portrait 172x378
adb push frame.bin /data/local/tmp/frame.bin
adb shell su 0 dd if=/data/local/tmp/frame.bin of=/dev/xcspilcm bs=130032 count=1
# quote the whole remote command: adb joins its arguments unescaped, so an unquoted '>' would be
# run by the outer, non-root shell
adb shell "su 0 sh -c 'echo -n 1 > /sys/class/sublcm/screen_on'"
adb shell "su 0 sh -c 'echo -n 60 > /sys/class/sublcm/brightness'"
```

The box script `~/fd` (text, image, logo, colour, clear) was written for the old Magisk channel and
needs adapting to `adb root` before use (`CLAUDE.md` §2).

## 6. Unknowns

- Refresh rate and maximum frames per second **[U]**. Each frame is one 130 KB SPI transfer.
- Whether the panel keeps the last frame after `screen_on=0` then `1` **[U]**.
- Behaviour across suspend **[U]**.

## Touch (measured 2026-12-23)

The customer-side touch controller is the input device `mtk-tpd-sub` (`/dev/input/event4`, 0666). It **declares** ABS_MT_POSITION_X/Y ranges 0..171 / 0..377 but **reports only 0..39 / 0..87** (about 4.3 times coarser, same aspect). Use 40 x 88 as the real size. Panel coordinates are portrait (172 x 378); the content is drawn landscape rotated -90, so touch y=0 is the LEFT edge in landscape (measured by touching 1..6 in order): landscape x = y/88 * 378 and landscape y = x/40 * 172. An app needs `search` on `/dev/input` and `read` on the node: lab images only (K45, `lab_debug.cil`); on other images the open fails with EACCES.

