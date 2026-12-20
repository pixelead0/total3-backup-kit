"""GPT parsing (primary header + entries) for 512-byte-sector eMMC."""
import binascii
import json
import os
import struct

SECTOR = 512


class GptError(Exception):
    pass


class Part:
    __slots__ = ("name", "first_lba", "last_lba")

    def __init__(self, name, first_lba, last_lba):
        self.name, self.first_lba, self.last_lba = name, first_lba, last_lba

    @property
    def start(self):
        return self.first_lba * SECTOR

    @property
    def size(self):
        return (self.last_lba - self.first_lba + 1) * SECTOR

    @property
    def end(self):
        return self.start + self.size

    def to_dict(self):
        return {"name": self.name, "start": self.start, "size": self.size}

    def __repr__(self):
        return "Part(%s @0x%x +0x%x)" % (self.name, self.start, self.size)


class Gpt:
    def __init__(self, parts, header=None):
        self.parts = parts
        self.header = header or {}
        self.by_name = {p.name: p for p in parts}

    def get(self, name):
        p = self.by_name.get(name)
        if p is None:
            raise GptError("partition %r not in GPT" % name)
        return p

    def layout(self):
        """Names/offsets/sizes only: no GUIDs (they are per-unit)."""
        return [p.to_dict() for p in self.parts]

    def containing(self, offset, length):
        for p in self.parts:
            if p.start <= offset and offset + length <= p.end:
                return p
        return None


def parse_gpt(data):
    if data[SECTOR:SECTOR + 8] != b"EFI PART":
        raise GptError("no 'EFI PART' signature at LBA1")
    h = data[SECTOR:SECTOR + 92]
    hdr_size = struct.unpack("<I", h[12:16])[0]
    hdr_crc = struct.unpack("<I", h[16:20])[0]
    raw = data[SECTOR:SECTOR + hdr_size]
    calc = binascii.crc32(raw[:16] + b"\0\0\0\0" + raw[20:]) & 0xFFFFFFFF
    cur_lba, alt_lba, first_usable, last_usable = struct.unpack("<QQQQ", h[24:56])
    elba, n, esz, ecrc = struct.unpack("<QIII", h[72:92])
    header = {"header_crc_ok": calc == hdr_crc, "alt_lba": alt_lba, "first_usable": first_usable,
              "last_usable": last_usable, "entries_lba": elba, "num_entries": n, "entry_size": esz}
    if calc != hdr_crc:
        raise GptError("GPT header CRC mismatch")
    ents = data[elba * SECTOR: elba * SECTOR + n * esz]
    if len(ents) == n * esz:
        header["entries_crc_ok"] = (binascii.crc32(ents) & 0xFFFFFFFF) == ecrc
        if not header["entries_crc_ok"]:
            raise GptError("GPT entries CRC mismatch")
    else:
        header["entries_crc_ok"] = None   # mtkclient's 33-sector gpt.bin does not hold all 128 entries
    parts = []
    for i in range(n):
        e = ents[i * esz:(i + 1) * esz]
        if len(e) < 128:
            break
        if e[:16] == b"\0" * 16:
            continue
        first, last = struct.unpack("<QQ", e[32:48])
        name = e[56:128].decode("utf-16le", errors="replace").split("\0", 1)[0]
        parts.append(Part(name, first, last))
    if not parts:
        raise GptError("GPT has no partitions")
    return Gpt(parts, header)


def load_gpt(path):
    with open(path, "rb") as f:
        return parse_gpt(f.read(0x16000))


def load_layout_json(path):
    with open(path) as f:
        j = json.load(f)
    parts = [Part(p["name"], p["start"] // SECTOR, (p["start"] + p["size"]) // SECTOR - 1)
             for p in j["partitions"]]
    return Gpt(parts, {"source": os.path.basename(path)})


def same_layout(a, b):
    return [(p.name, p.start, p.size) for p in a.parts] == [(p.name, p.start, p.size) for p in b.parts]
