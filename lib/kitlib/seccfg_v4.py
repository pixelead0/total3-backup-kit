"""MediaTek seccfg V4 parse/build for the Clip Total 3 clean unlock.

Standalone on purpose (stdlib only): this same file is copied into the mtkclient v2 package as
mtkclient/Library/clip_seccfg_v4.py, where the DA-side command uses it with the device's own
hash crypto. Offline it is unit-tested with a software stand-in.

Layout (first 0x3C bytes of the seccfg partition; LK copies exactly these):
  +0x00 magic 'MMMM' (0x4D4D4D4D)   +0x04 version 4    +0x08 size 0x3C
  +0x0C lock_state (1 = locked/default, 3 = unlocked)
  +0x10 LK's dm-verity flag (mtkclient: critical_lock_state). MUST be 0 on this unit.
  +0x14 sboot_runtime (0)           +0x18 end flag 'EEEE' (0x45454545)
  +0x1C 32-byte hash = Encrypt_device(SHA-256(bytes 0x00..0x1B))
  +0x3C..0x1FF zero
  +0x200..     AVB persistent-value store (LK: init_persist_value(ops, "seccfg", 0x200))

The hash key is the SoC's hardware key on this unit (the software-key variant does not decrypt
either known dump), so a valid hash can only be produced on the device, through the DA.

A crypto backend is an object with .name, .encrypt(bytes32) -> bytes32, .decrypt(bytes32) -> bytes32.
"""
import hashlib
import struct

MAGIC = 0x4D4D4D4D
ENDFLAG = 0x45454545
VERSION = 4
SIZE = 0x3C
HDR_LEN = 0x1C
HASH_OFF = 0x1C
HASH_LEN = 0x20
WRITE_LEN = 0x200            # the clean unlock rewrites exactly the first sector, like mtkclient
STORE_OFF = 0x200
STORE_MAGIC = b"\x90\x79\x09\x22"
AVB_KEY = b"avb.managed_verity_mode"
KNOWN_LOCK_STATES = (1, 3)   # 1 = stock locked (June dump), 3 = unlocked
TARGET = (3, 0)              # lock_state=3, +0x10 = 0

# Byte ranges a clean unlock may change inside the first sector: lock_state, +0x10, the hash.
ALLOWED_DIFF = [(0x0C, 0x14), (HASH_OFF, HASH_OFF + HASH_LEN)]


class SeccfgRefuse(Exception):
    """The seccfg content is not the known V4 layout (or not provably valid): do not write."""


class SeccfgV4:
    def __init__(self, buf):
        self.raw = bytes(buf)
        (self.magic, self.version, self.size, self.lock_state, self.crit, self.sboot_runtime,
         self.endflag) = struct.unpack("<7I", self.raw[:HDR_LEN])
        self.enc_hash = self.raw[HASH_OFF:HASH_OFF + HASH_LEN]

    @property
    def header(self):
        return self.raw[:HDR_LEN]

    @property
    def digest(self):
        return hashlib.sha256(self.header).digest()

    def state(self):
        return (self.lock_state, self.crit)

    def summary(self):
        return {"magic_ok": self.magic == MAGIC, "version": self.version, "size": self.size,
                "lock_state": self.lock_state, "dmverity_flag_0x10": self.crit,
                "sboot_runtime": self.sboot_runtime, "endflag_ok": self.endflag == ENDFLAG}


def parse_strict(buf):
    """Parse and refuse anything that is not exactly the known V4 layout."""
    if len(buf) < WRITE_LEN:
        raise SeccfgRefuse("need at least 0x200 bytes of seccfg, got 0x%x" % len(buf))
    s = SeccfgV4(buf)
    if s.magic != MAGIC:
        raise SeccfgRefuse("bad magic 0x%08x (V3 'AND_SECCFG_v' or blank layouts are not handled)" % s.magic)
    if s.version != VERSION:
        raise SeccfgRefuse("seccfg version %d, only V4 is known" % s.version)
    if s.size != SIZE:
        raise SeccfgRefuse("seccfg size 0x%x, expected 0x3C" % s.size)
    if s.endflag != ENDFLAG:
        raise SeccfgRefuse("bad end flag 0x%08x" % s.endflag)
    if s.lock_state not in KNOWN_LOCK_STATES:
        raise SeccfgRefuse("unknown lock_state %d (known: 1 locked, 3 unlocked)" % s.lock_state)
    if s.crit not in (0, 1):
        raise SeccfgRefuse("unknown +0x10 value %d" % s.crit)
    if s.sboot_runtime != 0:
        raise SeccfgRefuse("unexpected sboot_runtime %d" % s.sboot_runtime)
    if s.raw[SIZE:WRITE_LEN].count(0) != WRITE_LEN - SIZE:
        raise SeccfgRefuse("bytes 0x3C..0x1FF are not zero: unknown layout")
    return s


def header_bytes(lock_state, crit, sboot_runtime=0):
    return struct.pack("<7I", MAGIC, VERSION, SIZE, lock_state, crit, sboot_runtime, ENDFLAG)


def build_sector(lock_state, crit, backend, sboot_runtime=0):
    """First 0x200 bytes: header + Encrypt(SHA-256(header)) + zero padding (same as mtkclient's
    SecCfgV4.create, except that the caller chooses +0x10)."""
    hdr = header_bytes(lock_state, crit, sboot_runtime)
    enc = bytes(backend.encrypt(hashlib.sha256(hdr).digest()))
    if len(enc) != HASH_LEN:
        raise SeccfgRefuse("crypto backend %s returned %d bytes" % (backend.name, len(enc)))
    out = hdr + enc
    return out + b"\0" * (WRITE_LEN - len(out))


def hash_valid(s, backend):
    try:
        return bytes(backend.decrypt(s.enc_hash)) == s.digest
    except Exception:
        return False


def detect_backend(s, backends):
    """First backend whose decrypt(hash) == SHA-256(header): mtkclient's own order SW, V3, V4, V2."""
    for b in backends:
        if hash_valid(s, b):
            return b
    return None


def store_info(buf):
    """AVB persistent-value store at 0x200: report the avb.managed_verity_mode record, if any."""
    store = bytes(buf[STORE_OFF:STORE_OFF + 0x200])
    info = {"store_magic": store[:4] == STORE_MAGIC, "managed_verity_record": False}
    k = store.find(AVB_KEY)
    if k >= 12:
        klen, vlen = struct.unpack(">II", store[k - 8:k])
        if klen == len(AVB_KEY) and 0 < vlen <= 64:
            v = store[k + klen:k + klen + vlen]
            info.update({"managed_verity_record": True, "record_offset": STORE_OFF + k - 12,
                         "value_offset": STORE_OFF + k + klen, "value_len": vlen,
                         "value_nonzero": v.count(0) != len(v),
                         "value_sha256_8": hashlib.sha256(v).hexdigest()[:16]})
    return info


def zero_avb_value(buf):
    """Mirror of LK's clear_dm_verity_status(): the record stays, its 32-byte value becomes zero."""
    info = store_info(buf)
    if not info["managed_verity_record"]:
        return None
    b = bytearray(buf)
    a = info["value_offset"]
    b[a:a + info["value_len"]] = b"\0" * info["value_len"]
    return bytes(b)


def diff_ranges(a, b):
    out, i, n = [], 0, min(len(a), len(b))
    while i < n:
        if a[i] != b[i]:
            j = i
            while j < n and a[j] != b[j]:
                j += 1
            out.append((i, j))
            i = j
        else:
            i += 1
    return out


def only_allowed_diffs(old, new):
    for a, b in diff_ranges(old[:WRITE_LEN], new[:WRITE_LEN]):
        if not any(lo <= a and b <= hi for lo, hi in ALLOWED_DIFF):
            return False
    return True


class Plan:
    def __init__(self, action, current, backend=None, new_sector=None, reason=""):
        self.action, self.current, self.backend = action, current, backend
        self.new_sector, self.reason = new_sector, reason

    def to_dict(self):
        d = {"action": self.action, "reason": self.reason}
        if self.current is not None:
            d.update(self.current.summary())
        if self.backend is not None:
            d["hwtype"] = self.backend.name
        if self.new_sector is not None:
            d["new_sector_sha256"] = hashlib.sha256(self.new_sector).hexdigest()
        return d


def plan_clean_unlock(buf, backends):
    """Decide what the clean unlock does with this seccfg (first >= 0x200 bytes).

    noop    already (3, 0) with a valid hash
    write   new_sector = (3, 0) re-hashed with the device crypto (all self-checks passed)
    refuse  (raises SeccfgRefuse) unknown layout, or the hash cannot be validated/reproduced
    """
    s = parse_strict(buf)
    b = detect_backend(s, backends)
    if b is None:
        raise SeccfgRefuse("no crypto backend validates the current hash (tried %s)"
                           % ",".join(x.name for x in backends))
    # Byte-for-byte reproduce check: re-encrypting the current digest must give the stored hash.
    if bytes(b.encrypt(s.digest)) != s.enc_hash:
        raise SeccfgRefuse("%s decrypts the hash but does not reproduce it byte for byte" % b.name)
    if s.state() == TARGET:
        return Plan("noop", s, b, None, "already lock_state=3, +0x10=0")
    new = build_sector(TARGET[0], TARGET[1], b, s.sboot_runtime)
    chk = parse_strict(new + bytes(len(buf) - WRITE_LEN))
    if chk.state() != TARGET or not hash_valid(chk, b):
        raise SeccfgRefuse("self-check failed: the rebuilt sector does not validate")
    if not only_allowed_diffs(s.raw, new):
        raise SeccfgRefuse("self-check failed: rebuilt sector changes bytes outside lock/flag/hash")
    return Plan("write", s, b, new, "lock_state %d->3, +0x10 %d->0" % (s.lock_state, s.crit))


def verify_written(readback, expected_sector, backends_or_backend):
    """After the write: the readback equals what we built and validates as (3, 0)."""
    if bytes(readback[:WRITE_LEN]) != bytes(expected_sector):
        return False, "readback differs from the written sector"
    s = parse_strict(bytes(readback[:WRITE_LEN]))
    b = backends_or_backend
    ok = hash_valid(s, b) if hasattr(b, "decrypt") else detect_backend(s, b) is not None
    if not ok:
        return False, "readback hash does not validate"
    if s.state() != TARGET:
        return False, "readback state %r" % (s.state(),)
    return True, "ok"


# ---------------------------------------------------------------- software stand-ins (tests)
class AesCbcBackend:
    """AES-CBC with a fixed IV over the 32-byte digest. With mtkclient's SW key this is exactly
    mtkclient's 'SW' seccfg type; with a random key it stands in for the hardware engine."""

    def __init__(self, name, key, iv):
        from Cryptodome.Cipher import AES   # pycryptodomex, a mtkclient dependency
        self._aes, self.name, self.key, self.iv = AES, name, key, iv

    def encrypt(self, d):
        return self._aes.new(self.key, self._aes.MODE_CBC, self.iv).encrypt(bytes(d))

    def decrypt(self, d):
        return self._aes.new(self.key, self._aes.MODE_CBC, self.iv).decrypt(bytes(d))


def mtk_sw_backend():
    return AesCbcBackend("SW", b"25A1763A21BC854CD569DC23B4782B63",
                         bytes.fromhex("57325A5A125497661254976657325A5A"))
