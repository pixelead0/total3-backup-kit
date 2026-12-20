"""Shared helpers: paths, hashing, atomic JSON, console output, human prompts, locking."""
import datetime
import errno
import fcntl
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FLASH_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))          # provision/flash
PROV_ROOT = os.path.abspath(os.path.join(FLASH_ROOT, ".."))           # provision/
HOME = os.path.expanduser("~")

UNITS_ROOT = os.environ.get("CLIP_UNITS_ROOT", os.path.join(HOME, "clip_units"))
KNOWN_PRELOADER = os.environ.get(
    "CLIP_PRELOADER", os.path.join(HOME, "clip_total3_backup", "preloader_r2351_kozen_b1_payclip.bin"))
MTKP = os.environ.get("MTKP", os.path.join(FLASH_ROOT, "bin", "mtkp2"))
MTK_PKG_ROOT = os.environ.get("MTK_PKG_ROOT", os.path.join(FLASH_ROOT, "mtkclient_v2"))
FACTORY_BUILD = os.environ.get("CLIP_FACTORY_BUILD",
                               os.path.join(PROV_ROOT, "factory", "build_artifacts.sh"))
ADB = os.environ.get("ADB", "adb")
FASTBOOT = os.environ.get("FASTBOOT", "fastboot")

EXPECTED_HWCODE = 0x707
USB_SYSFS = os.environ.get("CLIP_USB_SYSFS", "/sys/bus/usb/devices")
POLL_SECS = float(os.environ.get("CLIP_POLL_SECS", "3"))


def mtk_usb_ids():
    """idProducts of MediaTek (0e8d) USB devices present: 2000 preloader, 0003 BROM, 2001 DA."""
    out = set()
    try:
        names = os.listdir(USB_SYSFS)
    except OSError:
        return out
    for n in names:
        try:
            with open(os.path.join(USB_SYSFS, n, "idVendor")) as f:
                v = f.read().strip().lower()
            with open(os.path.join(USB_SYSFS, n, "idProduct")) as f:
                p = f.read().strip().lower()
        except OSError:
            continue
        if v == "0e8d":
            out.add(p)
    return out
SECTOR = 512
MiB = 1 << 20


class StageError(Exception):
    """A stage cannot continue; the message tells the human what to do."""


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ts_compact():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(path, offset=0, length=None, bufsize=8 * MiB):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        f.seek(offset)
        left = length
        while True:
            n = bufsize if left is None else min(bufsize, left)
            if n == 0:
                break
            b = f.read(n)
            if not b:
                break
            h.update(b)
            if left is not None:
                left -= len(b)
    return h.hexdigest()


def is_all_zero_file(path, length=None):
    with open(path, "rb") as f:
        left = length
        while True:
            n = 8 * MiB if left is None else min(8 * MiB, left)
            if n == 0:
                return True
            b = f.read(n)
            if not b:
                return True
            if b.count(0) != len(b):
                return False
            if left is not None:
                left -= len(b)


def makedirs_private(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def write_json_atomic(path, obj):
    tmp = path + ".tmp.%d" % os.getpid()
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def append_jsonl(path, obj):
    with open(path, "a") as f:
        f.write(json.dumps(obj, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())


def read_jsonl(path):
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass           # a torn last line after a crash is ignored
    except OSError:
        pass
    return out


def fmt_bytes(n):
    for unit, div in (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
        if n >= div:
            return "%.1f %s" % (n / div, unit)
    return "%d B" % n


def fmt_dur(s):
    s = int(s)
    if s >= 3600:
        return "%dh%02dm" % (s // 3600, (s % 3600) // 60)
    if s >= 60:
        return "%dm%02ds" % (s // 60, s % 60)
    return "%ds" % s


class Console:
    """Console output + a redacted transcript file + status.json for the orchestrator to poll."""

    def __init__(self, transcript=None, status_path=None, quiet=False):
        self.transcript = transcript
        self.status_path = status_path
        self.quiet = quiet

    def _emit(self, prefix, msg, stream=None):
        line = "%s %s" % (prefix, msg) if prefix else msg
        if not self.quiet or prefix in (">>> HUMAN:", "ERROR:"):
            print(line, file=stream or sys.stdout, flush=True)
        if self.transcript:
            try:
                with open(self.transcript, "a") as f:
                    f.write("[%s] %s\n" % (now_iso(), line))
            except OSError:
                pass

    def info(self, msg):
        self._emit("", msg)

    def step(self, msg):
        self._emit("==>", msg)

    def warn(self, msg):
        self._emit("WARNING:", msg)

    def error(self, msg):
        self._emit("ERROR:", msg, sys.stderr)

    def human(self, msg):
        """A physical action for the human. Greppable prefix; also mirrored into status.json."""
        self._emit(">>> HUMAN:", msg)
        self.status(human_prompt=msg, human_prompt_time=now_iso())

    def status(self, reset=False, **kw):
        if not self.status_path:
            return
        st = {} if reset else (read_json(self.status_path, {}) or {})
        st.update(kw)
        st["updated"] = now_iso()
        try:
            write_json_atomic(self.status_path, st)
        except OSError:
            pass


def confirm(console, question, yes):
    """Destructive-step confirmation. --yes skips it; otherwise the human must type 'yes'."""
    if yes:
        console.info("[--yes] %s -> yes" % question)
        return True
    if not sys.stdin.isatty():
        console.error("%s\nNo terminal to ask on. Re-run with --yes to confirm non-interactively." % question)
        return False
    ans = input("%s  Type 'yes' to continue: " % question).strip().lower()
    return ans == "yes"


def wait_enter(console, msg, yes):
    console.human(msg)
    if yes or not sys.stdin.isatty():
        return
    input("    (press Enter when done) ")


class RunnerLock:
    """Only one BROM runner per box: a second one would fight over the USB device."""

    def __init__(self, root=None):
        root = root or UNITS_ROOT
        makedirs_private(root)
        self.path = os.path.join(root, ".mtk-runner.lock")
        self.fd = None

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EACCES):
                other = os.read(self.fd, 64).decode(errors="replace").strip()
                os.close(self.fd)
                raise StageError("another provisioning runner holds %s (pid %s). Wait for it or stop it."
                                 % (self.path, other or "?"))
            raise
        os.ftruncate(self.fd, 0)
        os.write(self.fd, str(os.getpid()).encode())
        return self

    def __exit__(self, *a):
        try:
            os.ftruncate(self.fd, 0)
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
        except OSError:
            pass


def sleep(s):
    time.sleep(s)
