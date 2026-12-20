"""mtkclient 'script' generation and validation.

mtk.py runs each script line as parser.parse_args(line.split(" ")) and one bad line kills the whole
session, so every script is (1) checked here for shape and policy, and (2) parse-checked with the
package's own parser (parsecheck2.py) before any device contact.
"""
import os
import re
import subprocess
import sys

from .common import FLASH_ROOT, MTK_PKG_ROOT, sha256_bytes

PARSECHECK = os.path.join(FLASH_ROOT, "lib", "parsecheck2.py")

# Partitions a provisioning stage may ever write (restore adds the stock boot chain).
FLASH_WRITABLE = {"seccfg", "vbmeta_a", "vbmeta_b", "vbmeta_system_a", "vbmeta_system_b",
                  "vbmeta_vendor_a", "vbmeta_vendor_b", "super", "misc", "init_boot_a", "init_boot_b",
                  "metadata", "userdata",
                  "logo_a", "logo_b"}      # only when the build has --logo artifacts (images.logo_check)
RESTORE_EXTRA = {"lk_a", "lk_b", "boot_a", "boot_b", "vendor_boot_a", "vendor_boot_b", "dtbo_a", "dtbo_b",
                 "tee_a", "tee_b", "gz_a", "gz_b", "scp_a", "scp_b", "sspm_a", "sspm_b", "spmfw_a", "spmfw_b",
                 "md1img_a", "md1img_b", "logo_a", "logo_b", "para", "boot_para", "frp", "xapex", "logo_ext",
                 "md_udc", "nvram", "nvdata", "nvcfg", "protect1", "protect2", "proinfo", "sec1"}
NEVER_WRITE = {"gpt", "preloader", "boot1", "boot2", "otp", "flashinfo", "expdb", "mrdump"}
FORBIDDEN_CMDS = {"e", "es", "ess", "wf", "wl", "fs", "multi", "script", "rf", "rl"}

_TOKEN = re.compile(r"^[A-Za-z0-9_@#%+=:,./-]+$")


class ScriptError(Exception):
    pass


def _hex(n):
    return "0x%x" % n


def _p(path):
    if any(c.isspace() for c in path):
        raise ScriptError("path %r contains whitespace; mtkclient script lines are split on spaces" % path)
    return path


def line_read(part, out, offset=None, length=None, parttype=None):
    s = "r %s %s" % (part, _p(out))
    if offset is not None:
        s += " --offset %s" % _hex(offset)
    if length is not None:
        s += " --length %s" % _hex(length)
    if parttype:
        s += " --parttype %s" % parttype
    return s


def line_ro(offset, length, out):
    return "ro %s %s %s" % (_hex(offset), _hex(length), _p(out))


def line_wo(offset, length, src):
    return "wo %s %s %s" % (_hex(offset), _hex(length), _p(src))


def line_wslice(op, journal):
    return "da wslice %s %s %s %s %s %s --journal %s --tag %s%s" % (
        op["part"], _p(op["src"]), _hex(op["src_off"]), _hex(op["part_off"]), _hex(op["length"]), op["sha256"],
        journal, op["tag"], " --cmpfirst" if op.get("cmpfirst") else "")


def validate(lines, writable=FLASH_WRITABLE, gpt=None, wo_targets=None):
    """Shape + policy checks. wo_targets: {abs_offset: partition name} the planner intended."""
    if not lines:
        raise ScriptError("empty script")
    for n, ln in enumerate(lines, 1):
        if ln != ln.strip() or "  " in ln or "\t" in ln or not ln:
            raise ScriptError("line %d: empty, double space, tab or edge whitespace: %r" % (n, ln))
        toks = ln.split(" ")
        for t in toks:
            if not _TOKEN.match(t):
                raise ScriptError("line %d: token %r has characters a script line cannot carry" % (n, t))
        cmd = toks[0]
        npos = {"r": 2, "w": 2, "ro": 3, "wo": 3}.get(cmd)
        if npos is not None:
            pos = [t for t in toks[1:] if not t.startswith("--")]
            opts = [t for t in toks[1:] if t.startswith("--")]
            if len(pos) != npos + len(opts) - sum(1 for t in opts if t in ("--debugmode",)):
                raise ScriptError("line %d: wrong number of arguments for %r (a path with a space?)" % (n, cmd))
        if cmd in FORBIDDEN_CMDS:
            raise ScriptError("line %d: command %r is not used by provisioning" % (n, cmd))
        if cmd == "da" and len(toks) > 1 and toks[1] == "seccfg":
            raise ScriptError("line %d: stock 'da seccfg' is forbidden (writes seccfg+0x10=1)" % n)
        if cmd == "w":
            for p in toks[1].split(","):
                if p in NEVER_WRITE or p not in writable:
                    raise ScriptError("line %d: write to %r not allowed in this stage" % (n, p))
        if cmd == "da" and len(toks) > 2 and toks[1] == "wslice":
            p = toks[2]
            if p in NEVER_WRITE or p not in writable:
                raise ScriptError("line %d: wslice to %r not allowed in this stage" % (n, p))
        if cmd == "wo":
            off, ln_ = int(toks[1], 16), int(toks[2], 16)
            if gpt is None:
                raise ScriptError("line %d: 'wo' needs the unit GPT for a bounds check" % n)
            part = gpt.containing(off, ln_)
            if part is None or part.name not in writable or part.name in NEVER_WRITE:
                raise ScriptError("line %d: wo 0x%x+0x%x is not inside a writable partition" % (n, off, ln_))
            if wo_targets is not None and wo_targets.get(off) != part.name:
                raise ScriptError("line %d: wo target %s does not match the plan" % (n, part.name))
        if "--parttype" in toks and cmd != "r":
            raise ScriptError("line %d: --parttype only allowed on reads" % n)
    return True


def parsecheck(path, pkg_root=None):
    """Run the package's own parser over the script file. Returns (ok, output)."""
    pkg_root = pkg_root or MTK_PKG_ROOT
    try:
        r = subprocess.run([sys.executable, PARSECHECK, pkg_root, path], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=120, env=dict(os.environ, PYTHONPATH=pkg_root))
    except subprocess.TimeoutExpired:
        return False, "parsecheck timed out"
    out = r.stdout.decode(errors="replace")
    return r.returncode == 0 and "ALL LINES PARSE" in out, out.strip()


_PC_CACHE = {}


def write_and_check(path, lines, pkg_root=None, **vkw):
    validate(lines, **vkw)
    body = "\n".join(lines) + "\n"
    with open(path, "w") as f:
        f.write(body)
    key = (sha256_bytes(body.encode()), pkg_root)
    if key not in _PC_CACHE:
        _PC_CACHE[key] = parsecheck(path, pkg_root)
    ok, out = _PC_CACHE[key]
    if not ok:
        raise ScriptError("parse-check failed for %s:\n%s" % (path, out))
    return out
