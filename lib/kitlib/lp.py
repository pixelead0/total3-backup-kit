"""Android dynamic-partition (liblp) metadata: find the byte ranges of super that are actually used.

Used to skip writing super's free space. Live ranges = [0, first_logical_sector*512) (reserved area,
both geometry copies, every primary and backup metadata slot) plus every linear extent of every
partition in EVERY metadata slot (a superset of what either slot can reference).
"""
import hashlib
import struct

GEOM_MAGIC = 0x616C4467
HDR_MAGIC = 0x414C5030
RESERVED = 4096
GEOM_SIZE = 4096
SECTOR = 512


class LpError(Exception):
    pass


def _read(f, off, n):
    f.seek(off)
    return f.read(n)


def parse_lp(path_or_bytes, image_reader=None):
    """Return dict(geometry, slots=[{partitions: [{name, extents:[(off,len)]}]}], first_logical_byte)."""
    if image_reader is None:
        if isinstance(path_or_bytes, (bytes, bytearray)):
            buf = bytes(path_or_bytes)

            def image_reader(off, n):
                return buf[off:off + n]
        else:
            fh = open(path_or_bytes, "rb")

            def image_reader(off, n):
                return _read(fh, off, n)
    g = image_reader(RESERVED, 52)
    if len(g) < 52:
        raise LpError("image too short for LP geometry")
    magic, ssz = struct.unpack("<II", g[:8])
    if magic != GEOM_MAGIC:
        raise LpError("no LP geometry magic at 0x1000")
    gfull = bytearray(image_reader(RESERVED, ssz))
    cks = bytes(gfull[8:40])
    gfull[8:40] = b"\0" * 32
    if hashlib.sha256(bytes(gfull)).digest() != cks:
        raise LpError("LP geometry checksum mismatch")
    max_size, slot_count, lbs = struct.unpack("<III", g[40:52])
    slots = []
    first_logical = None
    for s in range(slot_count):
        off = RESERVED + 2 * GEOM_SIZE + s * max_size
        h = image_reader(off, 256)
        m, maj, mn, hs = struct.unpack("<IHHI", h[:12])
        if m != HDR_MAGIC:
            raise LpError("metadata slot %d: bad header magic" % s)
        hdr = bytearray(image_reader(off, hs))
        hck = bytes(hdr[12:44])
        hdr[12:44] = b"\0" * 32
        if hashlib.sha256(bytes(hdr)).digest() != hck:
            raise LpError("metadata slot %d: header checksum mismatch" % s)
        tsz = struct.unpack("<I", h[44:48])[0]
        tck = h[48:80]
        tables = image_reader(off + hs, tsz)
        if hashlib.sha256(tables).digest() != tck:
            raise LpError("metadata slot %d: tables checksum mismatch" % s)
        desc = [struct.unpack("<III", h[80 + i * 12:92 + i * 12]) for i in range(4)]
        po, pn, pe = desc[0]
        eo, en, ee = desc[1]
        bo, bn, be = desc[3]
        exts = [struct.unpack("<QIQI", tables[eo + i * ee:eo + i * ee + 24]) for i in range(en)]
        parts = []
        for i in range(pn):
            e = tables[po + i * pe:po + (i + 1) * pe]
            name = e[:36].split(b"\0", 1)[0].decode(errors="replace")
            _attr, fe, ne, _gi = struct.unpack("<IIII", e[36:52])
            pex = []
            for j in range(fe, fe + ne):
                nsec, ttype, tdata, tsrc = exts[j]
                if ttype == 0 and tsrc == 0:          # linear extent on the super device itself
                    pex.append((tdata * SECTOR, nsec * SECTOR))
            parts.append({"name": name, "extents": pex})
        bd = tables[bo:bo + be]
        fls = struct.unpack("<Q", bd[:8])[0]
        first_logical = fls * SECTOR if first_logical is None else min(first_logical, fls * SECTOR)
        slots.append({"partitions": parts})
    return {"metadata_max_size": max_size, "slot_count": slot_count, "logical_block_size": lbs,
            "first_logical_byte": first_logical, "slots": slots}


def live_ranges(lp, image_size):
    rs = [(0, lp["first_logical_byte"])]
    for s in lp["slots"]:
        for p in s["partitions"]:
            rs.extend(p["extents"])
    rs = sorted((a, min(a + n, image_size)) for a, n in rs if n > 0 and a < image_size)
    merged = []
    for a, b in rs:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return [(a, b - a) for a, b in merged]
