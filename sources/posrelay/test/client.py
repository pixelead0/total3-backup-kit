#!/usr/bin/env python3
"""client.py - minimal POSIL client used by run_tests.py (also runnable as another uid).

CLI:  client.py probe SOCKET   -> prints JSON {"result": "events"|"eof"|"timeout"|"error", "frames": [hex...]}
"""
import json
import socket
import struct
import sys
import time


def p_int(*vals):
    return b"".join(struct.pack("<i", v) for v in vals)


def frame(payload):
    return struct.pack(">I", len(payload)) + payload


class Client:
    def __init__(self, path, timeout=5.0):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.settimeout(timeout)
        self.s.connect(path)
        self.buf = b""
        self.frames = []          # every raw frame received (bytes, incl. length prefix)

    def close(self):
        self.s.close()

    def send_raw(self, b):
        self.s.sendall(b)

    def send_req(self, cmd, serial, args=b""):
        self.send_raw(frame(p_int(cmd, serial) + args))

    def recv_frame(self, timeout=5.0):
        """Return the next raw frame (with length prefix), or None on EOF. Raises socket.timeout."""
        deadline = time.time() + timeout
        while True:
            if len(self.buf) >= 4:
                (n,) = struct.unpack(">I", self.buf[:4])
                if len(self.buf) >= 4 + n:
                    fr, self.buf = self.buf[:4 + n], self.buf[4 + n:]
                    self.frames.append(fr)
                    return fr
            left = deadline - time.time()
            if left <= 0:
                raise socket.timeout("no frame within %.1fs" % timeout)
            self.s.settimeout(left)
            d = self.s.recv(65536)
            if not d:
                return None
            self.buf += d

    @staticmethod
    def parse(fr):
        p = fr[4:]
        ints = [struct.unpack("<i", p[i:i + 4])[0] for i in range(0, len(p) - len(p) % 4, 4)]
        return ints

    def wait_ready(self, timeout=10.0):
        """Read unsolicited frames until SP_STATE_CHANGED state 3. Returns the frames read."""
        got = []
        deadline = time.time() + timeout
        while True:
            fr = self.recv_frame(max(0.1, deadline - time.time()))
            if fr is None:
                raise EOFError("EOF before READY")
            got.append(fr)
            v = self.parse(fr)
            if len(v) >= 3 and v[0] == 1 and (v[1] & 0x0FFFFFFF) == 4097 and v[2] == 3:
                return got

    def request(self, cmd, serial, args=b"", timeout=5.0):
        """Send a request, return (reply_frame, unsolicited_frames_seen_meanwhile)."""
        self.send_req(cmd, serial, args)
        unsol = []
        deadline = time.time() + timeout
        while True:
            fr = self.recv_frame(max(0.1, deadline - time.time()))
            if fr is None:
                raise EOFError("EOF waiting for reply to cmd %d" % cmd)
            v = self.parse(fr)
            if v[0] == 0 and v[1] == serial:
                return fr, unsol
            unsol.append(fr)


def probe(path):
    out = {"result": "error", "frames": []}
    try:
        c = Client(path, timeout=3.0)
        try:
            fr = c.recv_frame(3.0)
            if fr is None:
                out["result"] = "eof"
            else:
                out["result"] = "events"
                out["frames"].append(fr.hex())
                try:
                    while True:
                        fr = c.recv_frame(0.5)
                        if fr is None:
                            break
                        out["frames"].append(fr.hex())
                except socket.timeout:
                    pass
        except socket.timeout:
            out["result"] = "timeout"
        c.close()
    except OSError as e:
        out["error"] = str(e)
    print(json.dumps(out))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "probe":
        probe(sys.argv[2])
    else:
        print(__doc__)
        sys.exit(2)
