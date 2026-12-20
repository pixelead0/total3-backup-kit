"""Redaction of per-unit identifiers from mtkclient output before anything is written to disk.

mtkclient prints ME_ID, SOC_ID, the eMMC CID, HRID and derived keys at INFO level. The runner keeps
the raw stream in memory only, derives the unit id (a hash), and logs the redacted text.
"""
import hashlib
import re

_KEYS = (r"ME_?ID|MEID|SOC_?ID|SOCID|HRID(?: MD5| SHA256)?|(?:EMMC|UFS) CID|UFS Serial|UFS MID|CID|"
         r"m_sdmmc_cid|DRAM config needed for|Derived rpmb key|rpmb ?key|IMEI\d?|serialno|Serial")
_KV = re.compile(r"(?i)\b(%s)(\s*[:=]\s*|\s+)([^\s\"',}]+)" % _KEYS)
_JSON = re.compile(r'(?i)("(?:meid|socid|cid|hrid|serial)"\s*:\s*")[^"]*(")')
_HEXRUN = re.compile(r"\b[0-9A-Fa-f]{24,}\b")
_IDWORD = re.compile(r"(?i)(id|cid|serial)")
MEID_LINE = re.compile(r"ME_?ID:\s*([0-9A-Fa-f]{32})")


def redact(line):
    if line.startswith("CLIP-"):        # our own DA-extension lines carry only content hashes
        return line
    out = _JSON.sub(r"\1[REDACTED]\2", line)
    out = _KV.sub(lambda m: m.group(1) + m.group(2) + "[REDACTED]", out)
    if _IDWORD.search(out):
        out = _HEXRUN.sub("[REDACTED-HEX]", out)
    return out


def unit_id_from_meid(meid_bytes):
    """Unit id for directory names. Same function as clip_ext.unit_id_from_meid on the DA side."""
    return "k1352-" + hashlib.sha256(b"clip-total3-unit\0" + bytes(meid_bytes)).hexdigest()[:16]
