"""Raw and Android-sparse image access with one API: size, covered ranges, read(offset, length)."""
import os
import struct

SPARSE_MAGIC = 0xED26FF3A
CHUNK_RAW, CHUNK_FILL, CHUNK_DONT_CARE, CHUNK_CRC32 = 0xCAC1, 0xCAC2, 0xCAC3, 0xCAC4


class ImageError(Exception):
    pass


class RawImage:
    kind = "raw"

    def __init__(self, path):
        self.path = path
        self.size = os.path.getsize(path)
        self._f = open(path, "rb")

    def covered(self):
        return [(0, self.size)]

    def read(self, off, n):
        """Bytes [off, off+n); zero-padded past EOF (the planner pads the last slice to 512 B)."""
        self._f.seek(off)
        b = self._f.read(max(0, min(n, self.size - off)))
        return b + b"\0" * (n - len(b))


class SparseImage:
    kind = "sparse"

    def __init__(self, path):
        self.path = path
        self._f = open(path, "rb")
        hdr = self._f.read(28)
        magic, major, minor, fhs, chs, blk, tblk, tchunks, _ck = struct.unpack("<IHHHHIIII", hdr)
        if magic != SPARSE_MAGIC or major != 1:
            raise ImageError("not an Android sparse v1 image")
        self.blk = blk
        self.size = tblk * blk
        self.chunks = []        # (out_off, out_len, type, file_off_or_fill)
        pos, out = fhs, 0
        for _ in range(tchunks):
            self._f.seek(pos)
            ctype, _r, csz, tsz = struct.unpack("<HHII", self._f.read(12))
            data_off = pos + chs
            olen = csz * blk
            if ctype == CHUNK_RAW:
                if tsz - chs != olen:
                    raise ImageError("raw chunk size mismatch")
                self.chunks.append((out, olen, ctype, data_off))
            elif ctype == CHUNK_FILL:
                self._f.seek(data_off)
                self.chunks.append((out, olen, ctype, self._f.read(4)))
            elif ctype == CHUNK_DONT_CARE:
                self.chunks.append((out, olen, ctype, None))
            elif ctype == CHUNK_CRC32:
                olen = 0
            else:
                raise ImageError("unknown sparse chunk type 0x%x" % ctype)
            out += olen
            pos += tsz
        if out != self.size:
            raise ImageError("sparse chunks cover %d bytes, header says %d" % (out, self.size))

    def covered(self):
        rs = []
        for o, n, t, _ in self.chunks:
            if t == CHUNK_DONT_CARE or n == 0:
                continue
            if rs and rs[-1][0] + rs[-1][1] == o:
                rs[-1] = (rs[-1][0], rs[-1][1] + n)
            else:
                rs.append((o, n))
        return rs

    def read(self, off, n):
        out = bytearray(n)
        end = off + n
        for o, ln, t, d in self.chunks:
            a, b = max(o, off), min(o + ln, end)
            if a >= b:
                continue
            if t == CHUNK_RAW:
                self._f.seek(d + (a - o))
                out[a - off:b - off] = self._f.read(b - a)
            elif t == CHUNK_FILL:
                rep = (d * ((b - a) // 4 + 2))
                shift = (a - o) % 4
                out[a - off:b - off] = rep[shift:shift + (b - a)]
        return bytes(out)


def open_image(path):
    with open(path, "rb") as f:
        head = f.read(4)
    if len(head) == 4 and struct.unpack("<I", head)[0] == SPARSE_MAGIC:
        return SparseImage(path)
    return RawImage(path)


def write_sparse(path, data, blk=4096, dont_care_zero=True):
    """Minimal sparse writer (tests only): all-zero blocks become DONT_CARE, the rest RAW."""
    assert len(data) % blk == 0
    chunks = []
    i, nblk = 0, len(data) // blk
    while i < nblk:
        zero = data[i * blk:(i + 1) * blk].count(0) == blk and dont_care_zero
        j = i
        while j < nblk and (data[j * blk:(j + 1) * blk].count(0) == blk and dont_care_zero) == zero:
            j += 1
        if zero:
            chunks.append(struct.pack("<HHII", CHUNK_DONT_CARE, 0, j - i, 12))
        else:
            chunks.append(struct.pack("<HHII", CHUNK_RAW, 0, j - i, 12 + (j - i) * blk) + data[i * blk:j * blk])
        i = j
    with open(path, "wb") as f:
        f.write(struct.pack("<IHHHHIIII", SPARSE_MAGIC, 1, 0, 28, 12, blk, nblk, len(chunks), 0))
        for c in chunks:
            f.write(c)
