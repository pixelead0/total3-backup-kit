"""BROM/DA session runner: one mtkclient process per session, auto-retry with a cap, parse-check,
PID tracking, one redacted log per attempt, hwcode and unit guards, automatic or human BROM entry.

Device entry (how the unit gets into the preloader so mtkclient can crash it to BROM):
  adb       a booted unit with adb: the runner starts mtkclient, waits for its 'Waiting for PreLoader
            VCOM' line, then runs 'adb reboot'; the unit passes through the preloader and is caught.
  fastboot  same, with 'fastboot reboot' (used after the fastbootd fallback).
  human     factory unit: OFF and unplugged -> start -> 'PLUG IN now, no buttons'.
After a dropped session (human entry) the runner stops and tells the human to unplug; the next attempt
starts only after Enter (with --yes: after the unplug grace). No attempt starts next to a leftover mtkclient.
"""
import glob
import os
import re
import signal
import subprocess
import threading
import time

from . import mtkscript
from .common import (ADB, FASTBOOT, KNOWN_PRELOADER, MTK_PKG_ROOT, MTKP, EXPECTED_HWCODE, StageError,
                     fmt_dur, now_iso, write_json_atomic, UNITS_ROOT)
from .redact import MEID_LINE, redact, unit_id_from_meid

RE_WAIT = re.compile(r"Waiting for PreLoader VCOM")
RE_HW = re.compile(r"HW code:\s*0x([0-9A-Fa-f]+)")
RE_DA = re.compile(r"uploaded stage 2|DA Extensions successfully added|Successfully uploaded stage 2")
RE_DRAMFAIL = re.compile(r"(?i)dram setup fail|failed to upload da|error on dram|emi .*fail")
RE_PROGRESS = re.compile(r"(?i)^(read|write|progress|dump)\b.*%|\|\s*[\d.]+%")
RE_DONE = re.compile(r"^CLIP-WSLICE OK|Dumped (sector|partition|offset|\w+ as )|^DaHandler - Dumped ")
DELIBERATE = ("FAIL", "REFUSED", "MISMATCH", "BADARGS", "BOUNDS", "SRCSHA", "NOPART", "UNIT UNKNOWN")
BROWNOUT_MSG = ("repeated early USB drops \u2014 likely low battery. Charge the unit for 30\u201360 min "
                "before retrying.")
SCRUB_NAMES = (".state", "hwparam.json")


class AttemptResult:
    def __init__(self, n):
        self.n = n
        self.rc = None
        self.waiting = self.caught = self.da_ready = self.dram_fail = False
        self.hwcode = None
        self.unit_seen = None
        self.abort = None          # 'hwcode' | 'unit' | None
        self.timeout = None        # 'no-device' | 'stalled' | None
        self.clip = []             # CLIP-* lines (our DA extension's status lines)
        self.progress = 0          # completed reads/verified writes in this session
        self.errors = []
        self.t0 = time.time()
        self.t_caught = None
        self.duration = 0.0
        self.log = None

    def summary(self):
        return {"attempt": self.n, "rc": self.rc, "caught": self.caught, "da_ready": self.da_ready,
                "hwcode": self.hwcode, "abort": self.abort, "timeout": self.timeout,
                "secs": round(self.duration, 1), "clip_lines": len(self.clip), "errors": self.errors[-3:],
                "time": now_iso()}


class Runner:
    def __init__(self, console, sess_dir, *, mtkp=None, preloader=None, pkg_root=None, expect_unit=None,
                 expect_hwcode=EXPECTED_HWCODE, max_attempts=6, wait_timeout=900, idle_timeout=300,
                 entry="human", adb_serial=None, dry_run=False, yes=False, unplug_grace=10,
                 extra_scrub=(), validate_kw=None, env=None, brownout_window=30, brownout_drops=2):
        self.c = console
        self.dir = sess_dir
        self.mtkp = mtkp or MTKP
        self.preloader = preloader or KNOWN_PRELOADER
        self.pkg_root = pkg_root or MTK_PKG_ROOT
        self.expect_unit = expect_unit
        self.expect_hwcode = expect_hwcode
        self.max_attempts = max_attempts
        self.wait_timeout = wait_timeout
        self.idle_timeout = idle_timeout
        self.entry = entry
        self.adb_serial = adb_serial
        self.dry_run = dry_run
        self.yes = yes
        self.unplug_grace = unplug_grace
        self.extra_scrub = set(extra_scrub)
        self.validate_kw = validate_kw or {}
        self.env = env or {}
        self.observed_unit = None
        self.brownout_window = brownout_window
        self.brownout_drops = brownout_drops
        self.early_drops = 0
        os.makedirs(sess_dir, mode=0o700, exist_ok=True)

    # ------------------------------------------------------------------ helpers
    def command(self, script_path):
        cmd = [self.mtkp]
        if self.preloader:
            cmd += ["--preloader", self.preloader]
        return cmd + ["script", script_path]

    def scrub(self, extra_dirs=()):
        for d in {self.dir} | self.extra_scrub | set(extra_dirs):
            for n in SCRUB_NAMES:
                try:
                    os.remove(os.path.join(d, n))
                except OSError:
                    pass

    def _trigger(self, res, first_attempt):
        """Called once the tool is waiting for the preloader."""
        if self.entry == "adb":
            cmd = [ADB] + (["-s", self.adb_serial] if self.adb_serial else []) + ["reboot"]
            try:
                r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20,
                                   stdin=subprocess.DEVNULL)
                self.c.info("[runner] entry: %s -> rc %d" % (" ".join(cmd), r.returncode))
                if r.returncode == 0:
                    return
            except (OSError, subprocess.TimeoutExpired) as e:
                self.c.warn("[runner] adb reboot failed: %s" % e)
            self.c.human("adb could not reboot the unit. Hold POWER ~10 s until it is off, "
                         "then UNPLUG and PLUG IN the USB cable (no buttons).")
        elif self.entry == "fastboot":
            try:
                r = subprocess.run([FASTBOOT, "reboot"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   timeout=30, stdin=subprocess.DEVNULL)
                self.c.info("[runner] entry: fastboot reboot -> rc %d" % r.returncode)
                if r.returncode == 0:
                    return
            except (OSError, subprocess.TimeoutExpired) as e:
                self.c.warn("[runner] fastboot reboot failed: %s" % e)
            self.c.human("fastboot could not reboot the unit. Hold POWER ~10 s until off, then UNPLUG/PLUG IN.")
        else:
            self.c.human("PLUG IN the USB cable now. Do NOT press any button.")

    def _pre_launch(self, first_attempt):
        if self.entry == "human" and not first_attempt:
            # A retry never starts by itself: the unit has dropped off USB, so someone has to look at it first.
            self.c.human("The unit dropped off USB; progress is saved. UNPLUG the cable now. If the screen is on, "
                         "hold POWER ~10 s until it goes dark, then let go. Do not plug it in or press anything "
                         "else until told. (Ctrl-C here stops safely.)")
            if self.yes:
                time.sleep(self.unplug_grace)
            elif os.isatty(0):
                input("    (press Enter when the unit is OFF and UNPLUGGED, to try again) ")
        elif self.entry == "human":
            msg = ("The unit must be OFF and UNPLUGGED before the BROM session starts. If the screen is on "
                   "or it is stuck, hold POWER ~10 s until it goes dark. Then UNPLUG the USB cable.")
            self.c.human(msg)
            if self.yes:
                self.c.info("[runner] (--yes) giving the human %ds to unplug" % self.unplug_grace)
                time.sleep(self.unplug_grace)
            elif os.isatty(0):
                input("    (press Enter when the unit is OFF and UNPLUGGED) ")

    # ------------------------------------------------------------------ one attempt
    def attempt(self, n, script_path, first_attempt):
        res = AttemptResult(n)
        res.log = os.path.join(self.dir, "attempt_%02d.log" % n)
        self.scrub()
        self._pre_launch(first_attempt)
        env = dict(os.environ, MTK_FORCE_BYPASS="1", PYTHONUNBUFFERED="1", **self.env)
        self.c.status(phase="session", attempt=n, session_dir=self.dir, caught=False)
        proc = subprocess.Popen(self.command(script_path), cwd=self.dir, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        with open(os.path.join(self.dir, "mtkp.pid"), "w") as f:
            f.write("%d\n" % proc.pid)
        last_out = [time.time()]
        state = {"triggered": False, "kill": None}
        logf = open(res.log, "w")
        logf.write("# %s attempt %d: %s\n" % (now_iso(), n, " ".join(self.command(script_path))))

        def handle(line):
            last_out[0] = time.time()
            m = MEID_LINE.search(line)
            if m:
                uid = unit_id_from_meid(bytes.fromhex(m.group(1)))
                res.unit_seen = self.observed_unit = uid
                if self.expect_unit and uid != self.expect_unit and not state["kill"]:
                    res.abort = "unit"
                    state["kill"] = "unit"
            m = RE_HW.search(line)
            if m:
                res.hwcode = int(m.group(1), 16)
                if not res.caught:
                    res.caught, res.t_caught = True, time.time()
                    self.c.info("[runner] caught the unit: hwcode 0x%x" % res.hwcode)
                    self.c.status(caught=True)
                if res.hwcode != self.expect_hwcode and not state["kill"]:
                    res.abort = "hwcode"
                    state["kill"] = "hwcode"
            if RE_WAIT.search(line):
                res.waiting = True
                if not state["triggered"]:
                    state["triggered"] = True
                    self._trigger(res, first_attempt)
            if RE_DA.search(line) and not res.da_ready:
                res.da_ready = True
                self.c.info("[runner] DA running")
            if RE_DRAMFAIL.search(line):
                res.dram_fail = True
            if "Reset command was sent" in line:
                res.clip.append("CLIP-REBOOT off sent (stock reset: the unit powers OFF)")
                self.c.info("    " + res.clip[-1])
            if RE_DONE.search(line):
                res.progress += 1
            if line.startswith("CLIP-"):
                res.clip.append(line)
                self.c.info("    " + line)
            if "Traceback" in line or "USB read failure" in line or "disconnected" in line.lower():
                res.errors.append(redact(line)[:200])
            logf.write(redact(line) + "\n")

        def reader():
            buf = b""
            last_prog = 0.0
            while True:
                chunk = proc.stdout.read1(65536) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
                if not chunk:
                    break
                buf += chunk
                parts = re.split(rb"[\r\n]", buf)
                buf = parts.pop()
                for p in parts:
                    s = p.decode("utf-8", errors="replace").rstrip()
                    if not s:
                        continue
                    if RE_PROGRESS.search(s):          # throttle progress bars in the log
                        last_out[0] = time.time()
                        if time.time() - last_prog < 5:
                            continue
                        last_prog = time.time()
                    handle(s)
            if buf.strip():
                handle(buf.decode("utf-8", errors="replace").rstrip())

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        reminded = False
        while proc.poll() is None:
            time.sleep(0.2)
            now = time.time()
            if state["kill"]:
                break
            if not res.caught:
                if self.entry == "human" and not reminded and now - res.t0 > 60:
                    reminded = True
                    self.c.human("Still waiting for the unit. Make sure it is OFF, then UNPLUG and PLUG IN "
                                 "the USB cable (no buttons). Hold POWER ~10 s first if the screen is on.")
                if now - res.t0 > self.wait_timeout:
                    res.timeout = "no-device"
                    state["kill"] = "timeout"
            elif now - last_out[0] > self.idle_timeout:
                res.timeout = "stalled"
                state["kill"] = "stalled"
        if state["kill"] and proc.poll() is None:
            self.c.warn("[runner] stopping mtkclient (%s)" % state["kill"])
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                for _ in range(30):
                    if proc.poll() is not None:
                        break
                    time.sleep(0.1)
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        res.rc = proc.wait()
        t.join(timeout=5)
        res.duration = time.time() - res.t0
        logf.write("# exit rc=%s after %s\n" % (res.rc, fmt_dur(res.duration)))
        logf.close()
        try:
            os.remove(os.path.join(self.dir, "mtkp.pid"))
        except OSError:
            pass
        self.scrub()
        return res

    def check_leftover(self):
        """Refuse to start while an mtkclient from an earlier, interrupted run is alive: it would fight over
        the unit, or run its own script at the next plug-in (2026-12-22). Exact PIDs only."""
        for pat in (("*", "sessions", "*", "mtkp.pid"), (".staging", "mtkp.pid"), (".staging", "*", "mtkp.pid")):
            for path in glob.glob(os.path.join(UNITS_ROOT, *pat)):
                try:
                    with open(path) as f:
                        pid = int(f.read().strip())
                    args = subprocess.run(["ps", "-p", str(pid), "-o", "args="], stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, timeout=10).stdout.decode(errors="replace")
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    continue
                if "mtk" in args:
                    raise StageError("an mtkclient from an earlier run is still alive (pid %d). Nothing was started. "
                                     "If it is not in the middle of a write, UNPLUG the unit, run 'kill %d', then "
                                     "re-run this command." % (pid, pid))

    def early_drop(self, res):
        """A drop within brownout_window s of the unit being caught, with nothing completed (no verified
        write, no finished read), that is not one of our deliberate exits."""
        if res.rc == 0 or res.abort or res.timeout:
            return False
        if any(k in l for l in res.clip for k in DELIBERATE):
            return False
        if res.progress > 0:
            return False
        if not res.t_caught:
            return bool(res.errors)
        return (res.t0 + res.duration - res.t_caught) <= self.brownout_window

    # ------------------------------------------------------------------ the loop
    def run(self, label, make_lines, on_result):
        """make_lines(n) -> script lines for attempt n ([] = nothing left).
        on_result(res) -> 'done' | 'retry' | 'abort:<why>'."""
        self.c.step("%s: BROM session (max %d attempts)" % (label, self.max_attempts))
        if not self.dry_run:
            self.check_leftover()
        # attempt numbers continue across runs of the same stage, so earlier logs are never overwritten
        done_before = [int(m.group(1)) for f in os.listdir(self.dir)
                       for m in [re.match(r"attempt_(\d+)\.mtks$", f)] if m]
        start = max(done_before, default=0) + 1
        for i in range(self.max_attempts):
            n = start + i
            lines = make_lines(n)
            if not lines:
                return "done"
            path = os.path.join(self.dir, ("dryrun_%02d.mtks" if self.dry_run else "attempt_%02d.mtks") % n)
            out = mtkscript.write_and_check(path, lines, self.pkg_root, **self.validate_kw)
            self.c.info("[runner] %s: %d script lines, parse-check: %s" % (os.path.basename(path), len(lines),
                                                                         out.splitlines()[-1]))
            if self.dry_run:
                self.c.info("DRY-RUN command: MTK_FORCE_BYPASS=1 %s" % " ".join(self.command(path)))
                self.c.info("DRY-RUN script %s:\n    %s" % (path, "\n    ".join(lines)))
                return "dry-run"
            res = self.attempt(n, path, first_attempt=(i == 0))
            write_json_atomic(os.path.join(self.dir, "attempt_%02d.json" % n), res.summary())
            self.c.info("[runner] attempt %d ended: rc=%s caught=%s da=%s %s%s in %s" % (
                n, res.rc, res.caught, res.da_ready, ("abort=%s " % res.abort) if res.abort else "",
                ("timeout=%s " % res.timeout) if res.timeout else "", fmt_dur(res.duration)))
            if res.abort == "hwcode":
                raise StageError("wrong SoC: hwcode 0x%x, this pipeline is only for 0x%x (MT6768 K1352). "
                                 "Nothing was written." % (res.hwcode, self.expect_hwcode))
            if res.abort == "unit":
                raise StageError("a DIFFERENT unit is on the cable (%s, expected %s). Nothing was written. "
                                 "Use the right unit or run 'identify'." % (res.unit_seen, self.expect_unit))
            verdict = on_result(res)
            if verdict == "done":
                return "done"
            if verdict.startswith("abort"):
                raise StageError(verdict.split(":", 1)[-1] or "aborted")
            if res.timeout == "no-device":
                raise StageError("no unit appeared within %s. State is saved; re-run the stage to resume."
                                 % fmt_dur(self.wait_timeout))
            if self.early_drop(res):
                self.early_drops += 1
                self.c.warn("[runner] early USB drop %d/%d: the session died %s with nothing completed "
                            "(DA upload/jump or the first reads)" % (
                                self.early_drops, self.brownout_drops,
                                ("%.0f s after the unit was caught" % (res.t0 + res.duration - res.t_caught))
                                if res.t_caught else "before the unit was identified"))
                if self.early_drops >= self.brownout_drops:
                    self.c.human(BROWNOUT_MSG)
                    self.c.status(brownout_suspected=True)
                    raise StageError("stopped after %d consecutive early USB drops (likely battery brownout; "
                                     "BROM/DA does not charge the battery). Nothing more was attempted; progress "
                                     "is saved. Charge the unit for 30-60 min, then re-run the same stage."
                                     % self.early_drops)
            else:
                self.early_drops = 0
            self.c.warn("[runner] session incomplete; re-catching the unit (attempt %d/%d)"
                        % (i + 2, self.max_attempts))
        raise StageError("gave up after %d attempts. Progress is saved; re-run the same stage to resume."
                         % self.max_attempts)
