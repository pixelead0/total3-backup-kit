"""Test fixtures: a scaled-down fake K1352 (real GPT, LP super, seccfg hashed with a fake 'hardware'
key, lz4 init_boot, AVB0 vbmeta) and a fake image factory. All identifiers here are FAKE."""
import binascii
import hashlib
import json
import os
import struct
import subprocess
import sys
import uuid
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
FACTORY_PY = os.path.abspath(os.path.join(HERE, "..", "..", "factory", "lib", "factory.py"))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
from provlib import misctool, seccfg_v4 as sv4  # noqa: E402

SECTOR = 512
MiB = 1 << 20
FAKE_MEID = "00112233445566778899aabbccddeeff"
FAKE_MEID_OTHER = "ffeeddccbbaa99887766554433221100"
FAKE_SOCID = "aa" * 32
FAKE_CID = "11223344556677889900aabbccddeeff"
FAKE_HW_KEY = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"

# names in the real order, scaled sizes
LAYOUT = [("misc", 512 << 10), ("para", 512 << 10), ("expdb", 1 * MiB), ("frp", 256 << 10),
          ("vbmeta_a", 64 << 10), ("vbmeta_system_a", 64 << 10), ("vbmeta_vendor_a", 64 << 10),
          ("vbmeta_b", 64 << 10), ("vbmeta_system_b", 64 << 10), ("vbmeta_vendor_b", 64 << 10),
          ("metadata", 4 * MiB), ("nvdata", 1 * MiB), ("seccfg", 64 << 10), ("lk_a", 512 << 10),
          ("boot_a", 1 * MiB), ("vendor_boot_a", 1 * MiB), ("init_boot_a", 512 << 10), ("dtbo_a", 256 << 10),
          ("tee_a", 256 << 10), ("logo_a", 1 * MiB), ("lk_b", 512 << 10), ("boot_b", 1 * MiB), ("vendor_boot_b", 1 * MiB),
          ("init_boot_b", 512 << 10), ("dtbo_b", 256 << 10), ("tee_b", 256 << 10), ("logo_b", 1 * MiB), ("super", 96 * MiB),
          ("userdata", 16 * MiB), ("mrdump", 1 * MiB), ("otp", 256 << 10)]


def layout():
    out, off = [], 0x8000
    for name, size in LAYOUT:
        out.append({"name": name, "start": off, "size": size})
        off += size
    return out, off + 0x100000


def gpt_bytes(parts, disk_size):
    nsec = disk_size // SECTOR
    ents = bytearray(128 * 128)
    for i, p in enumerate(parts):
        e = bytearray(128)
        e[0:16] = uuid.UUID(int=0x0FC63DAF84834772 << 64 | (i + 1)).bytes_le
        e[16:32] = uuid.uuid4().bytes_le
        e[32:48] = struct.pack("<QQ", p["start"] // SECTOR, (p["start"] + p["size"]) // SECTOR - 1)
        e[56:56 + 72] = p["name"].encode("utf-16le").ljust(72, b"\0")
        ents[i * 128:(i + 1) * 128] = e
    ecrc = binascii.crc32(ents) & 0xFFFFFFFF

    def hdr(cur, alt, elba):
        h = bytearray(92)
        h[0:8] = b"EFI PART"
        struct.pack_into("<IIIIQQQQ", h, 8, 0x10000, 92, 0, 0, cur, alt, 34, nsec - 34)
        h[56:72] = uuid.uuid4().bytes_le
        struct.pack_into("<QIII", h, 72, elba, 128, 128, ecrc)
        struct.pack_into("<I", h, 16, binascii.crc32(bytes(h)) & 0xFFFFFFFF)
        return bytes(h).ljust(SECTOR, b"\0")
    mbr = bytearray(SECTOR)
    mbr[510:512] = b"\x55\xaa"
    primary = bytes(mbr) + hdr(1, nsec - 1, 2) + bytes(ents)
    backup = bytes(ents) + hdr(nsec - 1, 1, nsec - 33)
    return primary, backup


def lp_super(size, parts, slot_count=2, max_size=65536):
    """Raw super image with valid liblp geometry/metadata. parts: [(name, [(off, len)], fill_seed)]."""
    img = bytearray(size)
    geo = bytearray(4096)
    struct.pack_into("<II", geo, 0, 0x616C4467, 52)
    struct.pack_into("<III", geo, 40, max_size, slot_count, 4096)
    g = bytearray(geo[:52])
    struct.pack_into("32s", g, 8, hashlib.sha256(bytes(g)).digest())
    geo[:52] = g
    img[4096:8192] = geo
    img[8192:12288] = geo
    pt, et = bytearray(), bytearray()
    ei = 0
    for name, exts, _seed in parts:
        pt += name.encode().ljust(36, b"\0") + struct.pack("<IIII", 0, ei, len(exts), 0)
        for off, ln in exts:
            et += struct.pack("<QIQI", ln // SECTOR, 0, off // SECTOR, 0)
            ei += 1
    gt = b"default".ljust(36, b"\0") + struct.pack("<IQ", 0, 0)
    bd = struct.pack("<QIIQ", 2048, 0, 0, size) + b"super".ljust(36, b"\0") + struct.pack("<I", 0)
    tables = bytes(pt + et + gt + bd)
    hs = 256
    h = bytearray(hs)
    struct.pack_into("<IHHI", h, 0, 0x414C5030, 10, 2, hs)
    struct.pack_into("<I", h, 44, len(tables))
    struct.pack_into("32s", h, 48, hashlib.sha256(tables).digest())
    descs = [(0, len(parts), 52), (len(pt), ei, 24), (len(pt) + len(et), 1, 48), (len(pt) + len(et) + len(gt), 1, 64)]
    for i, (o, n, s) in enumerate(descs):
        struct.pack_into("<III", h, 80 + i * 12, o, n, s)
    struct.pack_into("32s", h, 12, hashlib.sha256(bytes(h)).digest())
    meta = bytes(h) + tables
    for s in range(slot_count):
        for base in (12288, 12288 + slot_count * max_size):
            img[base + s * max_size:base + s * max_size + len(meta)] = meta
    for name, exts, seed in parts:
        for off, ln in exts:
            blk = hashlib.sha256(("%s%s" % (name, seed)).encode()).digest() * (ln // 32 + 1)
            img[off:off + ln] = blk[:ln]
    return bytes(img)


def bootimg(markers=b""):
    import tempfile
    cpio = b"070701" + b"0" * 104 + b"init\0" + markers + b"TRAILER!!!\0" * 10
    with tempfile.NamedTemporaryFile() as t, tempfile.NamedTemporaryFile() as o:
        t.write(cpio)
        t.flush()
        subprocess.run(["lz4", "-l", "-f", "-q", t.name, o.name], check=True)
        rd = open(o.name, "rb").read()
    h = bytearray(4096)
    h[0:8] = b"ANDROID!"
    struct.pack_into("<II", h, 8, 0, len(rd))
    struct.pack_into("<I", h, 40, 4)
    return bytes(h) + rd + bytes(-len(rd) % 4096)


def vbmeta(flags):
    h = bytearray(4096)
    h[0:4] = b"AVB0"
    struct.pack_into(">I", h, 120, flags)
    return bytes(h)


# ---- boot logo: the real MTK logo.bin layout (docs/STATUS.md §3.27) at a toy screen size
LOGO_W, LOGO_H = 16, 24          # the real K1352 is 720x1600
LOGO_MAGIC, LOGO_EXT = 0x58881688, 0x58891689


def logo_raw(i, w=LOGO_W, h=LOGO_H):
    """Opaque BGRA test pattern number I."""
    return bytes(v for y in range(h) for x in range(w)
                 for v in ((x * 9 + i * 31) & 255, (y * 7 + i * 17) & 255, (i * 53 + x + y) & 255, 255))


def _mtk_hdr(name, dsize):
    h = bytearray(b"\xff" * 0x200)
    struct.pack_into("<II", h, 0, LOGO_MAGIC, dsize)
    h[8:0x28] = name.encode().ljust(32, b"\0")
    struct.pack_into("<8I", h, 0x30, LOGO_EXT, 0x200, 1, 0, 0, 0x10, 0, 0)
    return bytes(h)


def logo_image(entries, slot="b", size=1 * MiB):
    """A logo partition: MTK header, zlib-9 entries, two fake signature blocks (cert2 differs per slot,
    as on the real unit), zero tail."""
    blobs = [zlib.compress(e, 9) for e in entries]
    offs, cur = [], 8 + 4 * len(blobs)
    for b in blobs:
        offs.append(cur)
        cur += len(b)
    pay = struct.pack("<II", len(blobs), cur) + struct.pack("<%dI" % len(blobs), *offs) + b"".join(blobs)
    img = _mtk_hdr("logo", len(pay)) + pay
    img += bytes(-len(img) % 16)
    for name, n in (("cert1", 0x65), ("cert2", 0x3f)):
        data = (hashlib.sha256((name + (slot if name == "cert2" else "")).encode()).digest() * 8)[:n]
        img += _mtk_hdr(name, n) + data
        img += bytes(-len(img) % 16)
    return img.ljust(size, b"\0")


def stock_logo(slot):
    """Entry 0 = the boot logo; entry 3 is a byte-identical copy of it (like the real 0 and 38)."""
    return logo_image([logo_raw(0), logo_raw(1), logo_raw(2, 8, 8), logo_raw(0), logo_raw(4, 4, 4)], slot)


def logo_entry(img, i):
    """Decode entry I of a logo partition image (test helper, independent of the code under test)."""
    dsize = struct.unpack_from("<I", img, 4)[0]
    pay = img[0x200:0x200 + dsize]
    count, total = struct.unpack_from("<II", pay, 0)
    offs = list(struct.unpack_from("<%dI" % count, pay, 8)) + [total]
    return zlib.decompress(pay[offs[i]:offs[i + 1]])


def png_encode(w, h, rows, ct=6, bd=8, filters=(0,), plte=None, trns=None):
    """A PNG from unfiltered row bytes ROWS (already in colour type CT / bit depth BD layout), applying
    the filter types in FILTERS row by row (0 none, 1 sub, 2 up, 3 average, 4 paeth)."""
    chans = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ct]
    bpp = max(1, chans * bd // 8)
    out, prev = bytearray(), bytes(len(rows[0]))
    for y, row in enumerate(rows):
        ft = filters[y % len(filters)]
        f = bytearray(len(row))
        for i, x in enumerate(row):
            a = row[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if ft == 0:
                pr = 0
            elif ft == 1:
                pr = a
            elif ft == 2:
                pr = b
            elif ft == 3:
                pr = (a + b) >> 1
            else:
                pp = a + b - c
                pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                pr = a if pa <= pb and pa <= pc else b if pb <= pc else c
            f[i] = (x - pr) & 255
        out += bytes([ft]) + f
        prev = row

    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", binascii.crc32(t + b) & 0xFFFFFFFF)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, bd, ct, 0, 0, 0))
    if plte is not None:
        data += chunk(b"PLTE", plte)
    if trns is not None:
        data += chunk(b"tRNS", trns)
    return data + chunk(b"IDAT", zlib.compress(bytes(out))) + chunk(b"IEND", b"")


def png_rgba(w, h, rgba, filters=(0, 1, 2, 3, 4)):
    return png_encode(w, h, [rgba[y * w * 4:(y + 1) * w * 4] for y in range(h)], 6, 8, filters)


def hw_backend():
    return sv4.AesCbcBackend("V4", bytes.fromhex(FAKE_HW_KEY), bytes.fromhex("57325A5A125497661254976657325A5A"))


def seccfg(lock, crit, avb_record=False, key_backend=None):
    b = key_backend or hw_backend()
    sec = bytearray(sv4.build_sector(lock, crit, b))
    store = bytearray(0x200)
    store[0:8] = b"\x90\x79\x09\x22\x00\x00\x00\x01"
    if avb_record:
        rec = b"\x90\x79\x08\x04" + struct.pack(">II", 23, 32) + sv4.AVB_KEY + hashlib.sha256(b"x").digest()
        store[0x40:0x40 + len(rec)] = rec
    return bytes(sec + store).ljust(64 << 10, b"\0")


def stock_misc():
    d = bytearray(512 << 10)
    bc = bytearray(32)
    bc[0:4] = b"_a\0\0"
    bc[4:8] = struct.pack("<I", 0x42414342)
    bc[8], bc[9] = 1, 2
    struct.pack_into("<HH", bc, 12, 0x9E, 0x9F)
    struct.pack_into("<I", bc, 28, binascii.crc32(bytes(bc[:28])) & 0xFFFFFFFF)
    d[0x800:0x820] = bc
    d[0x8000:0x8008] = bytes.fromhex("02b00a7456000100")
    d[0x8080:0x8085] = bytes.fromhex("010c11b56a")
    return bytes(d)


SUPER_PREFIX = 94 * MiB
SUPER_STOCK_PARTS = [("system_a", [(1 * MiB, 30 * MiB)], "stockA"), ("vendor_a", [(40 * MiB, 10 * MiB)], "stockVA"),
                     ("system_b", [(52 * MiB, 30 * MiB)], "stockB"), ("vendor_b", [(84 * MiB, 10 * MiB)], "stockVB")]
SUPER_GSI_PARTS = [("system_a", [], ""), ("vendor_a", [], ""),
                   ("system_b", [(1 * MiB, 24 * MiB)], "gsi"), ("vendor_b", [(84 * MiB, 10 * MiB)], "stockVB")]


def make_device(d, meid=FAKE_MEID, seccfg_state=(1, 0), avb_record=False, behaviour=None, power="off",
                seccfg_raw=None, initboot_markers=b""):
    os.makedirs(d, exist_ok=True)
    parts, disk = layout()
    model = {"hwcode": 0x707, "meid": meid, "socid": FAKE_SOCID, "cid": FAKE_CID, "hw_key": FAKE_HW_KEY,
             "layout": parts, "disk_size": disk, "behaviour": behaviour or {}}
    with open(os.path.join(d, "model.json"), "w") as f:
        json.dump(model, f, indent=1)
    with open(os.path.join(d, "state.json"), "w") as f:
        json.dump({"sessions": 0, "power": power, "consumed": [], "writes": []}, f)
    img = os.path.join(d, "emmc.img")
    with open(img, "wb") as f:
        f.truncate(disk)
        prim, back = gpt_bytes(parts, disk)
        f.seek(0)
        f.write(prim)
        f.seek(disk - len(back))
        f.write(back)
        P = {p["name"]: p for p in parts}

        def put(name, data):
            f.seek(P[name]["start"])
            f.write(data[:P[name]["size"]])
        put("misc", stock_misc())
        put("seccfg", seccfg_raw if seccfg_raw is not None else seccfg(*seccfg_state, avb_record=avb_record))
        for v in ("vbmeta_a", "vbmeta_b", "vbmeta_system_a", "vbmeta_system_b", "vbmeta_vendor_a", "vbmeta_vendor_b"):
            put(v, vbmeta(0) + hashlib.sha256(v.encode()).digest() * 8)
        put("init_boot_a", bootimg(initboot_markers))
        put("init_boot_b", bootimg(initboot_markers))
        put("logo_a", stock_logo("a"))
        put("logo_b", stock_logo("b"))
        for n in ("lk_a", "lk_b", "boot_a", "boot_b", "vendor_boot_a", "vendor_boot_b", "dtbo_a", "dtbo_b",
                  "tee_a", "tee_b", "nvdata", "expdb", "para", "frp", "otp"):
            put(n, hashlib.sha256(n.encode()).digest() * (P[n]["size"] // 32))
        put("super", lp_super(96 * MiB, SUPER_STOCK_PARTS))
        put("metadata", b"\x10\x20\xf5\xf2" * (P["metadata"]["size"] // 4))
        put("userdata", b"USERDATA" * (P["userdata"]["size"] // 8))
    pl = open(os.path.join(HERE, "..", "..", "..", "preloader_r2351_kozen_b1_payclip.bin"), "rb").read() \
        if os.path.exists(os.path.join(HERE, "..", "..", "..", "preloader_r2351_kozen_b1_payclip.bin")) else b"PL"
    with open(os.path.join(d, "boot1.img"), "wb") as f:
        f.write((b"EMMC_BOOT\0".ljust(0x800, b"\0") + pl).ljust(4 * MiB, b"\0"))
    with open(os.path.join(d, "gsi_super.img"), "wb") as f:
        f.write(lp_super(96 * MiB, SUPER_GSI_PARTS))
    return model


def read_part(d, name, n=None):
    model = json.load(open(os.path.join(d, "model.json")))
    p = {x["name"]: x for x in model["layout"]}[name]
    with open(os.path.join(d, "emmc.img"), "rb") as f:
        f.seek(p["start"])
        return f.read(n or p["size"])


def fake_factory(backup, out, slot, gsi_super, logo=None, logo_bg="auto"):
    """Stand-in for provision/factory/build_artifacts.sh: flags=3 vbmetas, misc.img, stock init_boot,
    the GSI super, artifacts.json with sha256s. With LOGO (PNG or 'stock'), logo_a/logo_b are made by the
    REAL factory.py 'logo' command, as build_artifacts.sh does."""
    top = out
    out = os.path.join(top, "artifacts")             # like the real factory: canonical files in out/artifacts
    os.makedirs(out, exist_ok=True)
    imgs = {}

    def put(name, fname, data):
        with open(os.path.join(out, fname), "wb") as f:
            f.write(data)
        imgs[name] = {"file": fname, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    other = "a" if slot == "b" else "b"

    def zero(name):
        d = open(os.path.join(backup, name + ".bin"), "rb").read()
        return d.count(0) == len(d)
    # like the real factory: an unused slot (all-zero vbmetas in the backup) gets no vbmeta or logo images
    empty = other if all(zero("%s_%s" % (v, other)) for v in ("vbmeta", "vbmeta_system", "vbmeta_vendor")) else None
    for v in ("vbmeta_a", "vbmeta_b", "vbmeta_system_a", "vbmeta_system_b", "vbmeta_vendor_a", "vbmeta_vendor_b"):
        if v.endswith("_" + str(empty)):
            continue
        put(v, v + ".img", vbmeta(3))
    put("misc", "misc.img", misctool.build_normal(open(os.path.join(backup, "misc.bin"), "rb").read(), slot))
    put("init_boot", "init_boot_%s.img" % slot, open(os.path.join(backup, "init_boot_%s.bin" % slot), "rb").read())
    if slot == "a":                                      # the GSI in slot _a: mirror the slot-_b layout
        parts = [(n[:-1] + ("b" if n.endswith("a") else "a"), ext, tag) for n, ext, tag in SUPER_GSI_PARTS]
        prefix = lp_super(96 * MiB, parts)[:SUPER_PREFIX]
    else:
        prefix = open(gsi_super, "rb").read()[:SUPER_PREFIX]    # used prefix: ends at the last extent
    put("super", "super.img", prefix)
    sysimg = os.path.join(out, "system.img")
    with open(sysimg, "wb") as f:
        f.write(b"GSI-SYSTEM" * 1000)
    order = [v for v in ("vbmeta_b", "vbmeta_system_b", "vbmeta_vendor_b", "vbmeta_a", "vbmeta_system_a", "vbmeta_vendor_a")
             if v in imgs] + ["init_boot", "super", "misc"]
    if logo:
        for s_ in (slot, other):
            if s_ == empty:
                continue
            dst = os.path.join(out, "logo_%s.img" % s_)
            args = ["--stock"] if logo == "stock" else ["--png", logo, "--bg", logo_bg]
            subprocess.run([sys.executable, "-I", FACTORY_PY, "logo", os.path.join(backup, "logo_%s.bin" % s_), dst,
                            "--size", "%dx%d" % (LOGO_W, LOGO_H)] + args, check=True, stdout=subprocess.DEVNULL)
            data = open(dst, "rb").read()
            imgs["logo_" + s_] = {"file": "logo_%s.img" % s_, "sha256": hashlib.sha256(data).hexdigest(),
                                  "bytes": len(data)}
            order.insert(order.index("misc"), "logo_" + s_)
    man = {"schema": "clip-total3-artifacts/1", "slot": slot, "profile": "lab", "images": imgs,
           "super_write_bytes": len(prefix), "write_order": order, "manifest": "artifacts.manifest",
           "fastbootd": {"logical": [{"name": "system", "file": "system.img",
                                      "sha256": hashlib.sha256(open(sysimg, "rb").read()).hexdigest()}]}}
    with open(os.path.join(out, "artifacts.json"), "w") as f:
        json.dump(man, f, indent=1)
    rows = ["# artifacts.manifest (fake factory)", "#order\tfile\ttarget_partition\tbytes\tsha256\twrite_mode\tnote"]
    for p in ("boot_b", "vendor_boot_b", "dtbo_b", "lk_b"):
        d = open(os.path.join(backup, p + ".bin"), "rb").read()
        rows.append("verify\t-\t%s\t%d\t%s\tdo not write\tmust equal the unit backup" % (
            p, len(d), hashlib.sha256(d).hexdigest()))
    with open(os.path.join(out, "artifacts.manifest"), "w") as f:
        f.write("\n".join(rows) + "\n")
    if os.path.exists(os.path.join(top, "artifacts.json")):
        os.remove(os.path.join(top, "artifacts.json"))
    os.link(os.path.join(out, "artifacts.json"), os.path.join(top, "artifacts.json"))


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "factory":
    # fake_factory.sh --unit-dir U --backup B --out O --slot S --profile P --carrier C
    a = dict(zip(sys.argv[2::2], sys.argv[3::2]))
    if not os.path.isfile(a.get("--carrier", "")):
        sys.exit("ERROR: --carrier CARRIER.JSON is required (fake factory)")
    fake_factory(a["--backup"], a["--out"], a["--slot"], os.path.join(os.environ["FAKE_MTK_DIR"], "gsi_super.img"),
                 a.get("--logo"), a.get("--logo-bg", "auto"))
