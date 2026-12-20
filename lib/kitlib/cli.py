"""kit front end: argument parsing and command dispatch."""
import argparse
import os
import signal
import subprocess
import sys
import time
import traceback

from . import carrier, kitstages
from .common import (MTK_PKG_ROOT, MTKP, UNITS_ROOT, Console, RunnerLock, StageError, makedirs_private, read_json,
                     ts_compact)
from .unit import resolve

COMMANDS = ["doctor", "identify", "backup", "verify-backup", "copy", "status", "carrier", "restore"]
DEVICE_COMMANDS = {"identify", "backup", "verify-backup", "restore"}

def _session_child(console):
    """PID of the mtkclient this run started, if it is still alive: the runner writes it to
    <session_dir>/mtkp.pid and puts session_dir into status.json. Exact PID only, never a pattern."""
    st = read_json(console.status_path, {}) or {}
    try:
        with open(os.path.join(st.get("session_dir") or "", "mtkp.pid")) as f:
            pid = int(f.read().strip())
        args = subprocess.run(["ps", "-p", str(pid), "-o", "args="], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=10).stdout.decode(errors="replace")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return pid if "mtk" in args else None


def _on_interrupt(ctx):
    """Ctrl-C reaches the kit but not mtkclient (the runner starts it in its own session), so it used to
    stay behind, still polling USB, and the next run fought with it over the unit (2026-12-20).
    Read-only commands: stop it. restore: leave it alone (stopping a write half-way is worse) and say so."""
    c = ctx.console
    pid = _session_child(c)
    if not pid:
        return
    if ctx.command == "restore":
        c.warn("mtkclient (pid %d) is STILL RUNNING and may be writing. Do not unplug, do not start another kit "
               "command. Wait until 'ps -p %d' shows nothing, then re-run 'kit restore' to resume." % (pid, pid))
        return
    try:
        os.killpg(pid, signal.SIGTERM)
        for _ in range(30):
            time.sleep(0.1)
            os.killpg(pid, 0)
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    c.info("[runner] stopped mtkclient (pid %d) that this run had started" % pid)
    c.human("If the unit was plugged in: UNPLUG it and hold POWER ~10 s so it is off (BROM/DA mode drains "
            "the battery and does not charge).")


HELP = """Clip Total 3 (Kozen K1352 / MT6768) stock-firmware backup kit. Read docs/NEW_UNIT_RUNBOOK.md first.

The day-1 order for a factory-fresh unit (nothing here writes to the unit except 'restore'):
  ./kit setup                    once per machine: venv + the pinned, patched mtkclient (not a python command)
  ./kit doctor [--fix]           host checks; --fix installs the udev rule, disables ModemManager/brltty
  ./kit identify                 2 plug-ins: dump the unit's own preloader, then GPT/seccfg/misc/boot1
  ./kit backup                   1 plug-in, ~20 min: every partition except userdata/mrdump
  ./kit verify-backup            1 plug-in: re-read the small partitions + super head, compare
  ./kit copy --to /some/dir      second, verified copy at another path (a backup of the backup)
  ./kit carrier                  SIM carrier and stock APNs (from adb and/or the backup) -> carrier.json
  ./kit status                   is it SAFE TO MODIFY this unit yet?
  ./kit restore                  DESTRUCTIVE: put the stock firmware back (docs/RESTORE.md)

Lines starting with ">>> HUMAN:" are physical steps (cable, POWER). Unit data: ~/clip_units/<unit>/ (0700).
"""


def build_parser():
    ap = argparse.ArgumentParser(prog="kit", description=HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=COMMANDS)
    ap.add_argument("--unit", help="unit id k1352-... (default: the last identified unit)")
    ap.add_argument("--dry-run", action="store_true", help="print every mtk script and command; execute nothing")
    ap.add_argument("--yes", action="store_true", help="non-interactive: confirm prompts")
    ap.add_argument("--entry", choices=["auto", "human", "adb"], default="auto",
                    help="BROM entry: auto = 'adb reboot' if one adb device is up, else the plug-in ritual")
    ap.add_argument("--mtkp", default=MTKP, help="mtkclient wrapper (env MTKP; tests use a fake)")
    ap.add_argument("--pkg-root", default=MTK_PKG_ROOT, help="patched mtkclient package root (env MTK_PKG_ROOT)")
    ap.add_argument("--preloader", default=None, help="DRAM preloader for the DA (default: the unit's own)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dump-preloader", dest="dump_preloader", action="store_const", const=True, default=None,
                   help="identify: dump the unit's preloader from SRAM first (default unless --preloader is given)")
    g.add_argument("--no-dump-preloader", dest="dump_preloader", action="store_const", const=False,
                   help="identify: do not dump; use --preloader or the reference file")
    ap.add_argument("--max-attempts", type=int, default=6)
    ap.add_argument("--wait-timeout", type=int, default=900, help="seconds to wait for the unit per attempt")
    ap.add_argument("--idle-timeout", type=int, default=300, help="seconds of silence before a session counts as stalled")
    ap.add_argument("--unplug-grace", type=int, default=10, help="--yes: seconds given to unplug")
    ap.add_argument("--progress-every", type=float, default=None, metavar="SECONDS",
                    help="backup/verify-backup: progress bar update interval (default: 2 s redrawn in place on a "
                         "terminal, a line every 30 s otherwise; 0 = off)")
    ap.add_argument("--verify-reads", action="store_true", help="backup: read every small partition twice")
    ap.add_argument("--force", action="store_true", help="backup: redo even if complete")
    ap.add_argument("--full", action="store_true",
                    help="verify-backup: re-read EVERYTHING (~20 min); restore: every backed-up partition")
    ap.add_argument("--offline", action="store_true", help="verify-backup: only re-hash the files on disk")
    ap.add_argument("--backup-dir", help="verify-backup/carrier: work on this backup directory (no unit, no device)")
    ap.add_argument("--keep", action="store_true", help="verify-backup: keep the re-read files")
    ap.add_argument("--to", help="copy: destination directory (any path outside the unit's folder)")
    ap.add_argument("--fix", action="store_true", help="doctor: offer the fixes (sudo for udev/systemctl)")
    # carrier
    ap.add_argument("--adb", dest="carrier_adb", action="store_true", help="carrier: read the SIM over adb only")
    ap.add_argument("--from-backup", dest="carrier_backup", action="store_true",
                    help="carrier: read the stock APN list from the backup only")
    ap.add_argument("--numeric", help="carrier: the SIM's MCC+MNC if you know it (e.g. 334070, 334020)")
    ap.add_argument("--apn", dest="carrier_apn", help="carrier: choose this APN name among the candidates")
    ap.add_argument("--set", dest="carrier_set", action="append", metavar="KEY=VALUE",
                    help="carrier: manual APN entry (mcc= mnc= apn= [type= protocol= carrier= carrier_id=]); repeatable")
    ap.add_argument("--roaming", choices=["auto", "on", "off"], default="auto",
                    help="carrier: data roaming default in the image (auto = on when the SIM's MCC is not 334)")
    # restore (the pipeline's options)
    ap.add_argument("--slice-mib", type=int, default=32, help="restore: write slice size (each verified in-session)")
    ap.add_argument("--wipe-mib", type=int, default=8, help="restore: MiB zeroed at the head of metadata and userdata")
    ap.add_argument("--keep-unlocked", action="store_true", help="restore: do not restore (relock) seccfg")
    ap.add_argument("--with-calibration", action="store_true", help="restore --full: include nvram/nvdata/...")
    ap.add_argument("--reboot-mode", choices=["off", "home", "wdt"], default="off",
                    help="restore: final DA action (off = clean power-off, then press POWER; home/wdt unreliable)")
    ap.add_argument("--min-battery", default="50%,3.8V", help="battery gate for restore (adb 'dumpsys battery')")
    ap.add_argument("--force-low-battery", action="store_true", help="override the battery gate")
    ap.add_argument("--brownout-window", type=int, default=30)
    ap.add_argument("--brownout-drops", type=int, default=2)
    return ap


def main(argv=None):
    ctx = build_parser().parse_args(argv)
    if ctx.entry == "auto":
        ctx.entry = "adb"
    makedirs_private(UNITS_ROOT)
    ctx.staging = makedirs_private(os.path.join(UNITS_ROOT, ".staging"))
    u = None
    if ctx.command not in ("doctor", "identify") and not ctx.backup_dir:
        try:
            u = resolve(ctx.unit)
        except StageError as e:
            if ctx.command != "carrier" or not ctx.carrier_adb:
                print("ERROR: %s" % e, file=sys.stderr)
                return 2
    if u:
        transcript = u.p("logs", "kit_%s_%s.log" % (ctx.command, ts_compact()))
        os.makedirs(u.p("logs"), mode=0o700, exist_ok=True)
        status = u.p("status.json")
    else:
        transcript = os.path.join(ctx.staging, "kit_%s_%s.log" % (ctx.command, ts_compact()))
        status = os.path.join(UNITS_ROOT, "status.json")
    ctx.console = Console(transcript, status)
    ctx.console.status(reset=True, stage="kit " + ctx.command, phase="start", unit=u.id if u else None,
                       dry_run=ctx.dry_run, pid=os.getpid())
    fn = {"doctor": kitstages.stage_doctor, "identify": kitstages.stage_identify, "backup": kitstages.stage_backup,
          "verify-backup": kitstages.stage_verify_backup, "copy": kitstages.stage_copy,
          "status": kitstages.stage_status, "carrier": carrier.stage_carrier,
          "restore": kitstages.stage_restore}[ctx.command]
    try:
        needs_lock = (ctx.command in DEVICE_COMMANDS and not ctx.dry_run and not ctx.offline and not ctx.backup_dir)
        if needs_lock:
            # (the offline tests set KIT_ALLOW_OTHER_MTK=1: they use a fake device and must not depend on the host)
            others = [] if os.environ.get("KIT_ALLOW_OTHER_MTK") == "1" else kitstages._mtk_processes()
            if others:
                raise StageError("another mtkclient is already running (it would fight over the unit):\n  %s\n"
                                 "If it is a leftover of an interrupted run, stop it by its exact PID "
                                 "(kill <pid>), check with './kit doctor', then re-run." % "\n  ".join(others))
        if needs_lock:
            with RunnerLock():
                fn(ctx)
        else:
            fn(ctx)
        ctx.console.status(phase="done")
        return 0
    except StageError as e:
        ctx.console.error(str(e))
        ctx.console.status(phase="failed", error=str(e)[:500])
        return 2
    except KeyboardInterrupt:
        ctx.console.error("interrupted; progress is saved, re-run the same command to resume")
        try:
            _on_interrupt(ctx)
        except KeyboardInterrupt:
            pass
        ctx.console.status(phase="interrupted")
        return 130
    except Exception:
        ctx.console.error("internal error:\n" + traceback.format_exc())
        ctx.console.status(phase="failed", error="internal error")
        return 3


if __name__ == "__main__":
    sys.exit(main())
