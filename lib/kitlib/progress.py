"""Live progress for the long read sessions (backup, verify-backup).

Every planned read has a known output file and size, so progress is measured from the files on disk:
a watcher thread stats them every 2 s. It never talks to the device or to mtkclient, so it cannot
disturb a session. Output:
- on a terminal: one bar, redrawn in place
  [backup] [##########..............]  41%  4.5/11.0 GiB  43/116 reads  9.6 MB/s  12m30s left  now: super 12/40
- elsewhere (nohup, pipes, tests): the same line every 30 s (--progress-every);
- the transcript gets a line a minute, and every run ends with a summary line (also on failure).
Nothing is printed while no byte has been read yet (the unit is not plugged in), so the
'>>> HUMAN: PLUG IN' prompt stays the last line on screen.
"""
import os
import shutil
import sys
import threading
import time
from collections import deque

from .common import MiB, fmt_dur, now_iso

UNKNOWN_SIZE = 4 * MiB          # boot1/boot2: size not known in advance (counted as 4 MiB, like the plan)
BAR = 24
SAMPLE_SECS = 2.0
RATE_WINDOW = 60.0              # speed = bytes over the last minute
TRANSCRIPT_SECS = 60.0
GiB = float(1 << 30)


def _size(o):
    return o["size"] or UNKNOWN_SIZE


def _on_disk(o):
    try:
        return os.path.getsize(o["out"])
    except OSError:
        return 0


def _complete(o, sz):
    return sz > 0 if o["size"] is None else sz == o["size"]


def labels(ops):
    """Human names: 'super 12/40' for a piece of a chunked partition, 'seccfg (2nd read)' for a double read."""
    def key(o):
        return None if o.get("verify_of") else (o.get("assemble") or o.get("part") or o.get("tag"))
    groups = {}
    for i, o in enumerate(ops):
        groups.setdefault(key(o), []).append(i)
    out = []
    for i, o in enumerate(ops):
        name = o.get("assemble") or o.get("part") or o.get("tag") or os.path.basename(o["out"])
        if o.get("verify_of"):
            out.append("%s (2nd read)" % name.replace("@verify", ""))
            continue
        g = groups[key(o)]
        out.append(name if len(g) == 1 else "%s %d/%d" % (name, g.index(i) + 1, len(g)))
    return out


class Progress(threading.Thread):
    def __init__(self, console, name, ops, every=None, stream=None, clock=time.monotonic, is_done=None):
        super().__init__(daemon=True)
        self.c, self.name, self.ops = console, name, ops
        self.is_done = is_done                   # the stage's own notion of a finished read, if it has one
        self.stream = stream or sys.stdout
        self.tty = bool(getattr(self.stream, "isatty", lambda: False)()) and not getattr(console, "quiet", False)
        self.every = float(every) if every is not None else (SAMPLE_SECS if self.tty else 30.0)
        self.sample = min(SAMPLE_SECS, self.every)
        self.clock = clock
        self.total = sum(_size(o) for o in ops) or 1
        self.names = labels(ops)
        self.lock = threading.Lock()
        self._halt = threading.Event()
        self.window = deque()
        self.b0, _, _ = self.snapshot()          # bytes already on disk (a resumed backup)
        self.t0 = self.clock()
        self.t_first = None                      # when reading was first seen
        self.t_print = self.t_log = None
        self.on_screen = False                   # our bar is the last line on the terminal
        self.printed = False
        self._orig_emit = None

    # ------------------------------------------------------------------ measuring
    def snapshot(self):
        b = n = 0
        cur = nxt = None
        for i, o in enumerate(self.ops):
            sz = _on_disk(o)
            if (self.is_done(o) if self.is_done else _complete(o, sz)):
                n += 1
                b += _size(o)
            else:
                b += min(sz, _size(o))
                if cur is None and sz > 0:
                    cur = i
                if nxt is None:
                    nxt = i
        return b, n, (cur if cur is not None else nxt)

    def rate(self, now, b):
        w = self.window
        if w and b < w[-1][1]:                   # a retried read restarted its file: start over
            w.clear()
        w.append((now, b))
        while len(w) > 2 and now - w[0][0] > RATE_WINDOW:
            w.popleft()
        span = now - w[0][0]
        return (b - w[0][1]) / span if span >= 6 and b > w[0][1] else None

    # ------------------------------------------------------------------ formatting
    def line(self, b, n, cur, rate=None, final=False, now=None):
        b = min(b, self.total)
        fill = int(BAR * b / self.total)
        s = "[%s] [%s%s] %3d%%  %.1f/%.1f GiB  %d/%d reads" % (
            self.name, "#" * fill, "." * (BAR - fill), int(100 * b / self.total), b / GiB, self.total / GiB,
            n, len(self.ops))
        if final:
            took = (now or self.clock()) - (self.t_first or self.t0)
            read = b - self.b0
            s += "  in %s" % fmt_dur(took)
            if took > 0 and read > 0:
                s += " (%.1f MB/s average)" % (read / took / 1e6)
            if n < len(self.ops):
                s += "  stopped before the end: re-run the same command to resume"
            return s
        if rate:
            s += "  %.1f MB/s  %s left" % (rate / 1e6, fmt_dur((self.total - b) / rate))
        else:
            s += "  (measuring speed)"
        if cur is not None:
            s += "  now: %s" % self.names[cur]
        return s

    # ------------------------------------------------------------------ output
    def _show(self, text, log):
        with self.lock:
            if self.tty:
                width = max(40, shutil.get_terminal_size((120, 24)).columns - 1)
                text_t = text[:width]                       # never wrap: a wrapped line cannot be redrawn
                up = "\x1b[1A\r\x1b[2K" if self.on_screen else ""
                self.stream.write(up + text_t + "\n")
            elif not getattr(self.c, "quiet", False):
                self.stream.write(text + "\n")
            self.stream.flush()
            self.on_screen = True
            self.printed = True
        if log:
            self._transcript(text)

    def _transcript(self, text):
        path = getattr(self.c, "transcript", None)
        if path:
            try:
                with open(path, "a") as f:
                    f.write("[%s] %s\n" % (now_iso(), text))
            except OSError:
                pass

    def _hook_console(self):
        """Any other console line moves our bar off the last line: the next update prints a new one."""
        orig = self.c._emit

        def emit(prefix, msg, stream=None):
            with self.lock:
                self.on_screen = False
                orig(prefix, msg, stream)
        self._orig_emit = orig
        self.c._emit = emit

    # ------------------------------------------------------------------ thread
    def tick(self):
        now = self.clock()
        b, n, cur = self.snapshot()
        if self.t_first is None and b == self.b0:
            self.window.clear()                             # nothing read yet (waiting for the plug-in):
            self.window.append((now, b))                    # stay quiet, keep the wait out of the speed
            return
        r = self.rate(now, b)
        if self.t_first is None:
            self.t_first = now - self.sample / 2
        if self.t_print is not None and now - self.t_print < self.every - 0.01:
            return
        log = self.t_log is None or now - self.t_log >= TRANSCRIPT_SECS
        self._show(self.line(b, n, cur, r, now=now), log)
        self.t_print = now
        if log:
            self.t_log = now

    def run(self):
        while not self._halt.wait(self.sample):
            try:
                self.tick()
            except Exception:                               # progress must never break a session
                pass

    def start(self):
        self._hook_console()
        super().start()
        return self

    def stop(self):
        self._halt.set()
        if self.is_alive():
            self.join(timeout=10)
        if self._orig_emit is not None:
            self.c._emit = self._orig_emit
            self._orig_emit = None
        b, n, cur = self.snapshot()
        if b != self.b0 or self.printed:
            self._show(self.line(b, n, cur, final=True), True)


class _Off:
    def stop(self):
        pass


def start(ctx, name, ops, is_done=None):
    """The progress display for a read session; a no-op for dry runs and --progress-every 0."""
    every = getattr(ctx, "progress_every", None)
    if getattr(ctx, "dry_run", False) or (every is not None and every <= 0):
        return _Off()
    return Progress(ctx.console, name, ops, every=every, is_done=is_done).start()
