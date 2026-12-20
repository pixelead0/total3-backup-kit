"""misc partition: decode, build (normal boot of a chosen slot, or boot into fastbootd), and check
that a misc image is a sane, unit-derived image before it is flashed.

Regions (AOSP bootloader_message.h + MTK):
  0x000..0x7FF  bootloader_message: command[32] status[32] recovery[768] stage[32] reserved[1184]
  0x800..0x81F  bootloader_control (boot_control_ab): suffix[4] magic 'BCAB' version nb_slot:3
                recovery_tries:3 merge_status:3 reserved slot_info[4]x2B reserved1[8] crc32_le
                slot_info: priority:4 tries_remaining:3 successful_boot:1 | verity_corrupted:1
  0x1000        MTK LK "ota-pass" flag (u32); non-zero makes LK clear the seccfg dm-verity state
  0x8000..0x803F misc_virtual_ab_message: version magic(0x56740AB0) merge_status source_slot ...

The normal-boot image follows the image factory's misc_patch() semantics exactly (factory.py):
command/recovery cleared, chosen slot priority 15 / tries 7 / successful, other slot priority 0,
0x1000 = 0, VAB message v2 merge NONE with source_slot = chosen slot. Everything else is kept.
"""
import binascii
import struct

BCB_LEN = 0x800
BC_OFF = 0x800
BC_LEN = 0x20
BOOT_CTRL_MAGIC = 0x42414342
OTA_FLAG_OFF = 0x1000
VAB_OFF = 0x8000
VAB_LEN = 0x40
VAB_MAGIC = 0x56740AB0
FASTBOOTD_RECOVERY = b"recovery\n--fastboot\n"
# Regions the flasher (or the factory) may change; every other byte must equal the unit's backup.
PATCH_REGIONS = [(0, BCB_LEN), (BC_OFF, BC_OFF + BC_LEN), (OTA_FLAG_OFF, OTA_FLAG_OFF + 4),
                 (VAB_OFF, VAB_OFF + VAB_LEN)]


class MiscError(Exception):
    pass


def _cstr(b):
    return b.split(b"\0", 1)[0].decode("ascii", errors="replace")


def decode(d):
    d = bytes(d)
    if len(d) < VAB_OFF + VAB_LEN:
        raise MiscError("misc image too small (0x%x)" % len(d))
    bcb = {"command": _cstr(d[0:32]), "status": _cstr(d[32:64]),
           "recovery": _cstr(d[64:64 + 768]), "stage": _cstr(d[832:864])}
    bc = d[BC_OFF:BC_OFF + BC_LEN]
    magic = struct.unpack("<I", bc[4:8])[0]
    bits = struct.unpack("<H", bc[9:11])[0]
    slots = []
    for i in range(4):
        v = struct.unpack("<H", bc[12 + 2 * i:14 + 2 * i])[0]
        slots.append({"priority": v & 0xF, "tries": (v >> 4) & 7, "successful": (v >> 7) & 1,
                      "verity_corrupted": (v >> 8) & 1})
    nb = bits & 7
    crc_ok = struct.unpack("<I", bc[28:32])[0] == (binascii.crc32(bc[:28]) & 0xFFFFFFFF)
    bootctrl = {"suffix": _cstr(bc[0:4]), "magic_ok": magic == BOOT_CTRL_MAGIC, "version": bc[8],
                "nb_slot": nb, "recovery_tries": (bits >> 3) & 7, "merge_status": (bits >> 6) & 7,
                "slots": slots[:max(nb, 2)], "crc_ok": crc_ok}
    v = d[VAB_OFF:VAB_OFF + VAB_LEN]
    vab = {"version": v[0], "magic_ok": struct.unpack("<I", v[1:5])[0] == VAB_MAGIC,
           "merge_status": v[5], "source_slot": v[6]}
    return {"bcb": bcb, "bootctrl": bootctrl,
            "ota_flag": struct.unpack("<I", d[OTA_FLAG_OFF:OTA_FLAG_OFF + 4])[0], "vab": vab}


def active_slot(info):
    bc = info["bootctrl"]
    best = None
    for i, s in enumerate(bc["slots"][:2]):
        if s["priority"] > 0 and (s["successful"] or s["tries"] > 0):
            if best is None or s["priority"] > bc["slots"][best]["priority"]:
                best = i
    return "ab"[best] if best is not None else None


def build_normal(src, slot, successful=True):
    """Same output as factory.py misc_patch(src, slot, successful)."""
    if slot not in ("a", "b"):
        raise MiscError("slot must be a or b")
    d = bytearray(src)
    if len(d) < VAB_OFF + VAB_LEN:
        raise MiscError("misc image too small")
    idx = "ab".index(slot)
    d[0:BCB_LEN] = b"\0" * BCB_LEN
    bc = bytearray(BC_LEN)
    bc[0:4] = ("_" + slot).encode() + b"\0\0"
    bc[4:8] = struct.pack("<I", BOOT_CTRL_MAGIC)
    bc[8] = 1
    bc[9] = 2
    for i in range(2):
        v = (15 | (7 << 4) | ((1 if successful else 0) << 7)) if i == idx else 0
        bc[12 + 2 * i:14 + 2 * i] = struct.pack("<H", v)
    bc[28:32] = struct.pack("<I", binascii.crc32(bytes(bc[:28])) & 0xFFFFFFFF)
    d[BC_OFF:BC_OFF + BC_LEN] = bc
    d[OTA_FLAG_OFF:OTA_FLAG_OFF + 4] = b"\0\0\0\0"
    v = bytearray(VAB_LEN)
    v[0] = 2
    v[1:5] = struct.pack("<I", VAB_MAGIC)
    v[6] = idx
    d[VAB_OFF:VAB_OFF + VAB_LEN] = v
    return bytes(d)


def with_fastbootd_bcb(normal):
    """The normal image plus the AOSP 'adb reboot fastboot' BCB (init's write_bootloader_message):
    command 'boot-recovery', recovery 'recovery\\n--fastboot\\n', every other BCB byte zero."""
    d = bytearray(normal)
    d[0:BCB_LEN] = b"\0" * BCB_LEN
    d[0:len(b"boot-recovery")] = b"boot-recovery"
    d[64:64 + len(FASTBOOTD_RECOVERY)] = FASTBOOTD_RECOVERY
    return bytes(d)


def check_flashable(img, backup, slot, mode="normal"):
    """Problems (list of str) with a misc image about to be flashed; [] = OK.
    It must be derived from this unit's backup (no byte changed outside PATCH_REGIONS), boot the
    chosen slot, carry no OTA flag and no pending merge."""
    probs = []
    if len(img) != len(backup):
        probs.append("size 0x%x != backup misc size 0x%x" % (len(img), len(backup)))
        return probs
    i, n = 0, len(img)
    while i < n:
        if img[i] != backup[i] and not any(a <= i < b for a, b in PATCH_REGIONS):
            probs.append("byte 0x%x differs from the unit backup outside the misc patch regions" % i)
            break
        i += 1
    info = decode(img)
    bc = info["bootctrl"]
    if not bc["magic_ok"] or not bc["crc_ok"]:
        probs.append("bootloader_control magic/crc invalid")
    if active_slot(info) != slot:
        probs.append("highest-priority bootable slot is %r, wanted %r" % (active_slot(info), slot))
    if bc["merge_status"] != 0 or info["vab"]["merge_status"] != 0:
        probs.append("a merge status is set")
    if info["ota_flag"] != 0:
        probs.append("misc@0x1000 OTA flag is set (would need a key press on the next boot)")
    want_cmd = "" if mode == "normal" else "boot-recovery"
    if info["bcb"]["command"] != want_cmd:
        probs.append("BCB command %r, wanted %r" % (info["bcb"]["command"], want_cmd))
    if mode == "fastbootd" and info["bcb"]["recovery"] != FASTBOOTD_RECOVERY.decode():
        probs.append("BCB recovery args are not 'recovery\\n--fastboot\\n'")
    return probs
