#!/usr/bin/env python3
"""fake_posild.py - stand-in for xc-posild for posrelay's offline tests.

Speaks POSIL framing ([BE32 len][Parcel, int32 LE]) on a unix stream socket and mimics the
daemon behaviour documented in pos_re/POSIL_PROTOCOL_v2.md:
  * one client at a time: no accept() while a client is being served (backlog 4);
  * peer-uid check via SO_PEERCRED (default: uid 0 and 1000, i.e. "root"/"system");
  * on accept: UNSOL 4096 POSIL_CONNECTED [1][4], then UNSOL 4097 SP state (0 -> 3 on the
    first connection of this process, 3 afterwards);
  * replies: void / ints / GeneralRsp per command kind; PRINTER_PRINT (50) also emits UNSOL 4146.
    Void replies use the shape seen on the live K1352: [0][serial][err][4][0][0][0][0].
    An ints command with count <= 0 gets no reply ("invalid command block", as libril).
Every received request and every sent frame is logged as one JSON line (--log), including the
content of the nfc_mode file (--nfc) at the moment the request arrived.
"""
import argparse
import json
import os
import socket
import struct
import sys
import time


def p_int(*vals):
    return b"".join(struct.pack("<i", v) for v in vals)


def p_bytes(b):
    if b is None:
        return p_int(-1)
    return p_int(len(b)) + b + b"\0" * ((4 - len(b) % 4) % 4)


def general_rsp(cmd, code=0, data=b""):
    # startTag, packLen, packNo, cmd, code, byteArray data, endTag, lrc
    return p_int(2, len(data), 0, cmd, code) + p_bytes(data) + p_int(3, 0)


def frame(payload):
    return struct.pack(">I", len(payload)) + payload


VOID = {2, 3, 4, 5, 6, 33, 50, 81, 85, 86}
INTS = {2, 4, 5, 17, 21, 65, 67, 70, 72, 81, 84, 87, 88, 101}


def void_reply(serial, err=0):
    return p_int(0, serial, err, 4, 0, 0, 0, 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sock", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--nfc", default=None)
    ap.add_argument("--allow-uids", default="0,1000")
    a = ap.parse_args()
    allowed = {int(x) for x in a.allow_uids.split(",") if x}
    logf = open(a.log, "a", buffering=1)

    def log(**kw):
        kw["t"] = round(time.time(), 4)
        kw["pid"] = os.getpid()
        logf.write(json.dumps(kw) + "\n")

    if os.path.exists(a.sock):
        os.unlink(a.sock)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(a.sock)
    os.chmod(a.sock, 0o660)
    srv.listen(4)
    log(ev="listening", sock=a.sock)
    sp_state = 0
    conn_no = 0
    while True:
        c, _ = srv.accept()
        conn_no += 1
        pid, uid, gid = struct.unpack("3i", c.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        log(ev="accept", conn=conn_no, peer_uid=uid, peer_pid=pid)
        if uid not in allowed:
            log(ev="reject_uid", conn=conn_no, peer_uid=uid)
            c.close()
            continue

        def send(payload, what, serial=None):
            fr = frame(payload)
            c.sendall(fr)
            log(ev="sent", conn=conn_no, what=what, serial=serial, hex=fr.hex())

        try:
            send(p_int(1, 4096, 1, 4), "unsol 4096 POSIL_CONNECTED [1][4]")
            if sp_state != 3:
                send(p_int(1, 4097, 0), "unsol 4097 state 0")
                time.sleep(0.2)
                sp_state = 3
            send(p_int(1, 4097, 3), "unsol 4097 state 3")
            buf = b""
            while True:
                d = c.recv(65536)
                if not d:
                    break
                buf += d
                while len(buf) >= 4:
                    (n,) = struct.unpack(">I", buf[:4])
                    if n > 8192:
                        log(ev="oversize_frame_closing", conn=conn_no, n=n)
                        raise ConnectionError("frame larger than 8192")
                    if len(buf) < 4 + n:
                        break
                    p, buf = buf[4:4 + n], buf[4 + n:]
                    word, serial = struct.unpack("<ii", p[:8])
                    cmd = word & 0x0FFFFFFF
                    nfc = None
                    if a.nfc:
                        try:
                            nfc = open(a.nfc).read()
                        except OSError as e:
                            nfc = "ERR:" + str(e)
                    log(ev="req", conn=conn_no, cmd=cmd, serial=serial, args=p[8:].hex() if len(p) <= 64 else "%d bytes" % (len(p) - 8), nfc=nfc)
                    if cmd in INTS and (len(p) < 12 or struct.unpack("<i", p[8:12])[0] <= 0):
                        log(ev="invalid_command_block", conn=conn_no, cmd=cmd, serial=serial)
                    elif cmd == 1:
                        send(p_int(0, serial, 0, 1, sp_state), "reply GET_SP_STATUS ints", serial)
                    elif cmd in VOID:
                        send(void_reply(serial), "reply void cmd %d" % cmd, serial)
                        if cmd == 50:
                            send(p_int(1, 4146) + general_rsp(0x32, 0, b""), "unsol 4146 PRINTER_PRINT_RET")
                    elif cmd == 16:
                        send(p_int(0, serial, 0) + general_rsp(0x16, 0, b"FAKE-SP v1.0.29"), "reply SYS_GET_VERSION", serial)
                    elif cmd in (34, 35, 48, 49, 51, 64, 65, 66, 67, 68, 96, 97, 98, 99, 100):
                        send(p_int(0, serial, 0) + general_rsp(cmd, 0, b""), "reply GeneralRsp cmd %d" % cmd, serial)
                    else:
                        send(p_int(0, serial, 3), "reply REQUEST_NOT_SUPPORTED cmd %d" % cmd, serial)
        except (ConnectionError, OSError) as e:
            log(ev="conn_error", conn=conn_no, err=str(e))
        log(ev="eof", conn=conn_no)
        c.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
