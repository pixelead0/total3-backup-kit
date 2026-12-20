"""Independent pre-flash checks on images (the factory checks too; this is defence in depth)."""
import gzip
import lzma
import os
import struct
import subprocess
import tempfile

from . import lp as lpmod
from .common import sha256_file


def vbmeta_check(path):
    """AVB0 magic and flags. CLAUDE.md rule 5: every vbmeta must stay flags=3."""
    with open(path, "rb") as f:
        h = f.read(256)
    if h[:4] != b"AVB0":
        return {"ok": False, "why": "no AVB0 magic"}
    flags = struct.unpack(">I", h[120:124])[0]
    return {"ok": flags == 3, "flags": flags, "why": "" if flags == 3 else "flags=%d, must be 3" % flags}


def _decompress(rd):
    if rd[:4] == b"\x02\x21\x4c\x18" or rd[:4] == b"\x04\x22\x4d\x18":
        with tempfile.NamedTemporaryFile() as t:
            t.write(rd)
            t.flush()
            try:
                out = subprocess.run(["lz4", "-dc", t.name], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, timeout=60)
                return out.stdout or None, "lz4"
            except (OSError, subprocess.TimeoutExpired):
                return None, "lz4 (no lz4 tool)"
    if rd[:2] == b"\x1f\x8b":
        return gzip.decompress(rd), "gzip"
    if rd[:6] == b"\xfd7zXZ\x00":
        return lzma.decompress(rd), "xz"
    if rd[:6] in (b"070701", b"070702"):
        return rd, "none"
    return None, "unknown"


def initboot_check(path):
    """Magisk/root detection for an init_boot (boot header v4: ramdisk right after the 4 KiB header)."""
    with open(path, "rb") as f:
        img = f.read()
    res = {"sha256": sha256_file(path)}
    if img[:8] != b"ANDROID!":
        res.update(ok=False, why="not an Android boot image")
        return res
    kernel_size, ramdisk_size = struct.unpack("<II", img[8:16])
    page = 4096
    roff = page + ((kernel_size + page - 1) // page) * page
    cpio, comp = _decompress(img[roff:roff + ramdisk_size])
    res["ramdisk_compression"] = comp
    if cpio is None:
        res.update(ok=False, why="cannot decompress the ramdisk (%s)" % comp)
        return res
    markers = [m for m in (b".backup/.magisk", b"magiskinit", b"MagiskInit", b"overlay.d/", b"init.real")
               if m in cpio]
    res.update(ok=not markers, why=("Magisk/root markers: %s" % b",".join(markers).decode()) if markers else "",
               markers=[m.decode() for m in markers])
    return res


def super_check(path_or_image, part_size):
    """Size fits the partition and LP geometry/metadata parse (checksums verified)."""
    img = path_or_image
    size = img.size
    if size > part_size:
        return {"ok": False, "why": "image 0x%x larger than super 0x%x" % (size, part_size)}
    try:
        meta = lpmod.parse_lp(None, image_reader=img.read)
    except lpmod.LpError as e:
        return {"ok": False, "why": "LP metadata: %s" % e}
    names = sorted({p["name"] for s in meta["slots"] for p in s["partitions"] if p["extents"]})
    return {"ok": True, "lp": meta, "partitions": names}


LOGO_MAGIC, LOGO_EXT_MAGIC, LOGO_HDR = 0x58881688, 0x58891689, 0x200
LK_LOGO_MAX = 0x1000000          # LK asserts logo_size <= 16 MiB


def _logo_split(d):
    """MTK logo partition image -> (header, [zlib entries], signature trailer, tail is zero). ValueError
    if it is not that layout. Written separately from the factory's parser on purpose."""
    if len(d) < LOGO_HDR or struct.unpack_from("<I", d, 0)[0] != LOGO_MAGIC or d[8:0x28].rstrip(b"\0") != b"logo":
        raise ValueError("no MTK 'logo' image header")
    dsize = struct.unpack_from("<I", d, 4)[0]
    ext, hsize = struct.unpack_from("<II", d, 0x30)
    align = struct.unpack_from("<I", d, 0x44)[0]
    if ext != LOGO_EXT_MAGIC or hsize != LOGO_HDR or align not in (1, 2, 4, 8, 16, 32, 64, 128, 256, 512):
        raise ValueError("unexpected extended header")
    if dsize > LK_LOGO_MAX or LOGO_HDR + dsize > len(d):
        raise ValueError("payload size %d out of range" % dsize)
    pay = d[LOGO_HDR:LOGO_HDR + dsize]
    count, total = struct.unpack_from("<II", pay, 0)
    if total != dsize or not 1 <= count <= 4096 or 8 + 4 * count >= dsize:
        raise ValueError("bad entry table")
    offs = list(struct.unpack_from("<%dI" % count, pay, 8)) + [total]
    if offs[0] != 8 + 4 * count or any(a >= b for a, b in zip(offs, offs[1:])):
        raise ValueError("entry offsets out of order")
    start = end = (LOGO_HDR + dsize + align - 1) // align * align
    if d[LOGO_HDR + dsize:start].strip(b"\0"):
        raise ValueError("non-zero padding after the payload")
    while end + LOGO_HDR <= len(d) and struct.unpack_from("<I", d, end)[0] == LOGO_MAGIC:
        end = (end + LOGO_HDR + struct.unpack_from("<I", d, end + 4)[0] + align - 1) // align * align
    if end > len(d):
        raise ValueError("signature block past the end")
    return d[:LOGO_HDR], [pay[a:b] for a, b in zip(offs, offs[1:])], d[start:end], d.count(0, end) == len(d) - end


def _inflate1(blob):
    import zlib
    z = zlib.decompressobj()
    out = z.decompress(blob)
    if not z.eof or z.unused_data:
        raise ValueError("not exactly one complete zlib stream")
    return out


def logo_check(path, backup_path, part_size):
    """A logo_a/logo_b artifact against the unit's own backup of the same partition (docs/STATUS.md §3.27):
    fits the partition; same MTK header (but the size field), entry count, per-entry decoded size and
    signature blocks as the backup; zero tail; every entry decodes; and only the boot-logo entries (those
    equal to the backup's entry 0) may differ from the backup."""
    with open(path, "rb") as f:
        new = f.read()
    res = {"sha256": sha256_file(path)}
    if len(new) > part_size:
        res.update(ok=False, why="image is %d bytes, the partition %d" % (len(new), part_size))
        return res
    if not os.path.exists(backup_path):
        res.update(ok=False, why="no backup %s to check it against" % backup_path)
        return res
    with open(backup_path, "rb") as f:
        old = f.read()
    try:
        nh, nb, nt, nz = _logo_split(new)
    except (ValueError, struct.error) as e:
        res.update(ok=False, why="not an MTK logo image: %s" % e)
        return res
    try:
        oh, ob, ot, _ = _logo_split(old)
        oraw = [_inflate1(b) for b in ob]
    except Exception as e:          # ValueError, struct.error, zlib.error
        res.update(ok=False, why="the backup %s is not a readable logo image: %s" % (backup_path, e))
        return res
    boot = [i for i, r in enumerate(oraw) if r == oraw[0]]
    res["boot_entries"] = boot
    probs = []
    if nh[:4] + nh[8:] != oh[:4] + oh[8:]:
        probs.append("MTK header differs from the backup beyond the size field")
    if len(nb) != len(ob):
        probs.append("%d entries, the backup has %d" % (len(nb), len(ob)))
    if nt != ot:
        probs.append("signature blocks differ from the backup's")
    if not nz:
        probs.append("data after the signature blocks")
    changed = []
    for i, (n, o) in enumerate(zip(nb, ob)):
        if n == o:
            continue
        try:
            raw = _inflate1(n)
        except Exception as e:      # zlib.error or ValueError
            probs.append("entry %d does not decode (%s)" % (i, e))
            continue
        if len(raw) != len(oraw[i]):
            probs.append("entry %d decodes to %d bytes, the backup's to %d" % (i, len(raw), len(oraw[i])))
        elif raw != oraw[i]:
            changed.append(i)
    other = [i for i in changed if i not in boot]
    if other:
        probs.append("entries %s differ from the backup; only the boot-logo entries %s may change"
                     % (",".join(map(str, other)), ",".join(map(str, boot))))
    res.update(ok=not probs, why="; ".join(probs), changed=changed, stock=not changed and not probs)
    return res


PL_GFH = b"\x4D\x4D\x4D\x01\x38\x00\x00\x00"


def preloader_from_boot1(data):
    """Extract the preloader image (GFH FILE_INFO, length at +0x20) from an eMMC boot1 dump."""
    i = data.find(PL_GFH)
    if i < 0:
        return None
    length = struct.unpack("<I", data[i + 0x20:i + 0x24])[0]
    if not 0x1000 <= length <= len(data) - i:
        return None
    return data[i:i + length]


def bloader_name(data):
    i = data.find(b"MTK_BLOADER_INFO")
    if i < 0:
        return None
    return data[i + 0x1B:i + 0x1B + 0x30].split(b"\0", 1)[0].decode(errors="replace")


def file_size(path):
    return os.path.getsize(path)
