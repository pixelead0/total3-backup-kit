"""Battery gate. BROM/DA does not charge the battery, and a low battery browns out mid-session
(2026-12-19: five failed --delta runs with early USB drops, then the unit would not power on until it
had charged). Write sessions therefore start only on a well-charged unit."""
import re
import subprocess

from .common import ADB, StageError, now_iso

DEFAULT_MIN = "50%,3.8V"
CHARGE_MSG = ("BROM/DA does NOT charge the battery and a low battery browns out mid-session. Charge the unit "
              "to more than 50% first (30-60 min on a good charger).")


def parse_min(spec):
    """'50' / '50%' / '3.8V' / '3800mV' / '50%,3.8V' -> (min_percent or None, min_millivolts or None)."""
    pct = mv = None
    for part in (spec or DEFAULT_MIN).replace(" ", "").split(","):
        if not part:
            continue
        low = part.lower()
        if low.endswith("mv"):
            mv = int(float(low[:-2]))
        elif low.endswith("v"):
            mv = int(round(float(low[:-1]) * 1000))
        else:
            pct = float(low.rstrip("%"))
    return pct, mv


def read_battery(serial, timeout=20):
    """Parse 'adb shell dumpsys battery'. Returns dict or None."""
    try:
        r = subprocess.run([ADB, "-s", serial, "shell", "dumpsys battery"], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    kv = {}
    for line in r.stdout.decode(errors="replace").splitlines():
        m = re.match(r"\s*([A-Za-z][A-Za-z ]+):\s*(.+?)\s*$", line)
        if m:
            kv[m.group(1).strip().lower()] = m.group(2)
    if "level" not in kv:
        return None
    try:
        level, scale = int(kv["level"]), int(kv.get("scale", "100") or 100)
        volt = int(kv["voltage"]) if "voltage" in kv else None
    except ValueError:
        return None
    if volt is not None and volt < 100:           # some HALs report volts
        volt = volt * 1000
    plugged = [k.split()[0] for k in ("ac powered", "usb powered", "wireless powered", "dock powered")
               if kv.get(k, "false") == "true"]
    status = {"1": "unknown", "2": "charging", "3": "discharging", "4": "not charging", "5": "full"}.get(
        kv.get("status", ""), kv.get("status"))
    return {"percent": round(100.0 * level / scale, 1), "voltage_mv": volt, "status": status,
            "plugged": plugged or ["none"], "time": now_iso()}


def gate(ctx, serial, purpose, enforce=True):
    """Refuse a write session on a low battery. With adb: measure. Without adb: strong warning and an
    explicit confirmation (or --yes plus --force-low-battery). enforce=False only logs and warns."""
    c = ctx.console
    min_pct, min_mv = parse_min(ctx.min_battery)
    if ctx.dry_run:
        c.info("battery gate (%s): would read 'dumpsys battery' over adb; minimum %s" % (purpose, ctx.min_battery))
        return None
    if serial:
        b = read_battery(serial)
        if b is None:
            reasons = ["could not read 'dumpsys battery'"]
        else:
            reasons = []
            if min_pct is not None and b["percent"] < min_pct:
                reasons.append("level %.0f%% < %.0f%%" % (b["percent"], min_pct))
            if min_mv is not None and b["voltage_mv"] is not None and b["voltage_mv"] < min_mv:
                reasons.append("voltage %.2f V < %.2f V" % (b["voltage_mv"] / 1000.0, min_mv / 1000.0))
        verdict = "ok" if not reasons else ("forced" if ctx.force_low_battery else ("low" if enforce else "warn"))
        c.status(battery=dict(b or {}, verdict=verdict, purpose=purpose, minimum=ctx.min_battery,
                              reasons=reasons))
        if b:
            c.info("battery: %.0f%%, %s V, %s, plugged: %s -> %s" % (
                b["percent"], ("%.2f" % (b["voltage_mv"] / 1000.0)) if b["voltage_mv"] else "?", b["status"],
                ",".join(b["plugged"]), verdict))
        if not reasons:
            return b
        if ctx.force_low_battery:
            c.warn("battery gate overridden (--force-low-battery): %s. %s" % ("; ".join(reasons), CHARGE_MSG))
            return b
        if not enforce:
            c.warn("battery low (%s). %s" % ("; ".join(reasons), CHARGE_MSG))
            return b
        c.human(CHARGE_MSG)
        raise StageError("battery gate: %s (minimum %s). Charge and re-run, or pass --force-low-battery."
                         % ("; ".join(reasons), ctx.min_battery))
    # no adb: the battery cannot be measured
    c.status(battery={"verdict": "unmeasured", "purpose": purpose, "minimum": ctx.min_battery, "time": now_iso()})
    if not enforce:
        c.warn("battery cannot be measured without adb. " + CHARGE_MSG)
        return None
    c.human(CHARGE_MSG + " (No adb, so the battery cannot be measured.)")
    if ctx.yes and ctx.force_low_battery:
        c.warn("battery unmeasured; proceeding (--yes --force-low-battery)")
        return None
    import sys
    if not ctx.yes and sys.stdin.isatty():
        ans = input("    Is the unit charged to more than 50%%? Type 'yes' to start the %s: " % purpose).strip().lower()
        if ans == "yes":
            return None
    raise StageError("battery gate: no adb to measure the battery. Charge the unit to >50%%, then confirm "
                     "interactively, or pass --yes --force-low-battery.")
