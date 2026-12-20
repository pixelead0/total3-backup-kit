"""Unit tests of the backup/verify-backup progress display (lib/kitlib/progress.py). No device, no threads
started: the watcher's tick() is driven by hand with a fake clock."""
import os
import shutil
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
from kitlib import progress  # noqa: E402

MiB = 1 << 20


class FakeStream:
    def __init__(self, tty):
        self.tty, self.text = tty, ""

    def write(self, s):
        self.text += s

    def flush(self):
        pass

    def isatty(self):
        return self.tty


class FakeConsole:
    def __init__(self, transcript, stream):
        self.transcript, self.quiet, self.stream = transcript, False, stream

    def _emit(self, prefix, msg, stream=None):
        self.stream.write(("%s %s" % (prefix, msg) if prefix else msg) + "\n")

    def info(self, msg):
        self._emit("", msg)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ProgressTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kitprog_")
        d = lambda *p: os.path.join(self.tmp, *p)  # noqa: E731
        os.makedirs(d(".chunks"))
        os.makedirs(d(".verify"))
        # the shape backup_plan() makes: a small read, its double read, a chunked partition, boot1 (size unknown)
        self.ops = [
            {"tag": "seccfg", "part": "seccfg", "out": d("seccfg.bin"), "size": 1 * MiB},
            {"tag": "seccfg@verify", "out": d(".verify", "seccfg.bin"), "size": 1 * MiB, "verify_of": d("seccfg.bin")},
            {"tag": "super#0000", "assemble": "super", "out": d(".chunks", "super.0000"), "size": 4 * MiB},
            {"tag": "super#0001", "assemble": "super", "out": d(".chunks", "super.0001"), "size": 4 * MiB},
            {"tag": "super#0002", "assemble": "super", "out": d(".chunks", "super.0002"), "size": 2 * MiB},
            {"tag": "boot1", "out": d("boot1.bin"), "size": None, "optional": True},
        ]
        self.transcript = d("transcript.log")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, i, n):
        with open(self.ops[i]["out"], "wb") as f:
            f.write(b"\0" * n)

    def make(self, tty, every=None):
        stream = FakeStream(tty)
        clock = Clock()
        con = FakeConsole(self.transcript, stream)
        p = progress.Progress(con, "backup", self.ops, every=every, stream=stream, clock=clock)
        return p, stream, clock, con

    def test_labels(self):
        self.assertEqual(progress.labels(self.ops),
                         ["seccfg", "seccfg (2nd read)", "super 1/3", "super 2/3", "super 3/3", "boot1"])

    def test_quiet_until_the_first_byte_then_bar_speed_and_eta(self):
        p, out, clock, _ = self.make(tty=False, every=2)
        p.tick()
        clock.t += 2
        p.tick()
        self.assertEqual(out.text, "", "printed before anything was read (the PLUG IN prompt must stay last)")
        self.put(0, 1 * MiB)
        self.put(1, 1 * MiB)
        self.put(2, 1 * MiB)                       # super piece 1 is being read
        clock.t += 2
        p.tick()
        first = out.text.splitlines()[-1]
        self.assertRegex(first, r"^\[backup\] \[#+\.+\]  18%  0\.0/0\.0 GiB  2/6 reads  \(measuring speed\)  now: super 1/3$")
        self.put(2, 4 * MiB)
        self.put(3, 3 * MiB)
        clock.t += 8
        p.tick()
        last = out.text.splitlines()[-1]
        # 9 MiB read since the last idle sample 10 s ago (the wait for the plug-in is not counted), 7 MiB to go
        self.assertRegex(last, r"\]  56%  0\.0/0\.0 GiB  3/6 reads  0\.9 MB/s  7s left  now: super 2/3$")
        self.assertTrue(os.path.exists(self.transcript))

    def test_terminal_redraws_in_place_and_steps_aside_for_other_output(self):
        p, out, clock, con = self.make(tty=True)
        p._hook_console()
        self.put(0, 1 * MiB)
        clock.t += 2
        p.tick()
        self.assertNotIn("\x1b[1A", out.text)
        clock.t += 2
        self.put(1, MiB // 2)
        p.tick()
        self.assertEqual(out.text.count("\x1b[1A\r\x1b[2K"), 1, "second update must redraw the same line")
        con.info("[runner] caught the unit: hwcode 0x707")    # another line lands under the bar
        clock.t += 2
        self.put(1, 1 * MiB)
        p.tick()
        tail = out.text.split("caught the unit: hwcode 0x707\n", 1)[1]
        self.assertFalse(tail.startswith("\x1b[1A"), "must not overwrite the runner's line")
        self.assertTrue(tail.startswith("[backup] ["), tail)
        p.stop()
        self.assertIs(con._emit.__func__ if hasattr(con._emit, "__func__") else None, FakeConsole._emit)

    def test_final_line_complete_and_interrupted(self):
        p, out, clock, _ = self.make(tty=False, every=30)
        for i, op in enumerate(self.ops):
            self.put(i, op["size"] or 3 * MiB)
        clock.t += 20
        p.stop()
        final = out.text.splitlines()[-1]
        self.assertRegex(final, r"^\[backup\] \[#{24}\] 100%  0\.0/0\.0 GiB  6/6 reads  in \d+s")
        self.assertNotIn("stopped before the end", final)
        self.assertIn(final, open(self.transcript).read())

        for op in self.ops:
            os.remove(op["out"])
        p2, out2, clock2, _ = self.make(tty=False, every=30)
        self.put(0, 1 * MiB)
        clock2.t += 5
        p2.stop()
        self.assertIn("1/6 reads", out2.text)
        self.assertIn("stopped before the end: re-run the same command to resume", out2.text)

    def test_resumed_backup_counts_only_new_bytes_for_speed(self):
        self.put(0, 1 * MiB)
        self.put(1, 1 * MiB)
        p, out, clock, _ = self.make(tty=False, every=2)
        clock.t += 2
        p.tick()
        self.assertEqual(out.text, "", "bytes from an earlier attempt are not 'reading now'")
        self.put(2, 4 * MiB)
        clock.t += 4
        p.tick()
        clock.t += 4
        p.stop()
        # 4 MiB new in ~5 s; the 2 MiB already on disk do not count
        self.assertIn("3/6 reads", out.text.splitlines()[-1])
        self.assertIn("(0.8 MB/s average)", out.text.splitlines()[-1])

    def test_off_and_dry_run(self):
        con = FakeConsole(None, FakeStream(False))
        for ctx in (types.SimpleNamespace(console=con, dry_run=True, progress_every=None),
                    types.SimpleNamespace(console=con, dry_run=False, progress_every=0)):
            self.assertIsInstance(progress.start(ctx, "backup", self.ops), progress._Off)


if __name__ == "__main__":
    unittest.main()
