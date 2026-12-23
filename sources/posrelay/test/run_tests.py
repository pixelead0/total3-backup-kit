#!/usr/bin/env python3
"""run_tests.py - offline functional test of posrelay against fake_posild.py.

usage: run_tests.py OUTDIR CMD...      e.g.  run_tests.py out/x86_64 ../out/test/posrelay_x86_64
                                              run_tests.py out/qemu qemu-aarch64 ../out/test/posrelay_aarch64_static
posrelay is started the way init starts it: the listening socket is created and bound by this
script (0666) and handed over in env ANDROID_SOCKET_posrelay. The posrelay process and the fake
daemon run as the invoking user (uid 1000 here == AID_SYSTEM, so it is the built-in "system"
peer); the rejected/allow-listed app is simulated with `sudo -u nobody` (uid 65534).
"""
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from client import Client, frame, p_int  # noqa: E402

OUT = os.path.abspath(sys.argv[1])
CMD = sys.argv[2:]
os.makedirs(OUT, exist_ok=True)
T = tempfile.mkdtemp(prefix="posrelay_test.")
os.chmod(T, 0o755)
SOCK = os.path.join(T, "posrelay.sock")
PSOCK = os.path.join(T, "posild.sock")
NFC = os.path.join(T, "nfc_mode")
ALLOW = os.path.join(T, "posrelay.allow")
PKGS = os.path.join(T, "packages.list")
FAKELOG = os.path.join(OUT, "fake_posild.jsonl")
RELAYLOG = os.path.join(OUT, "posrelay.log")
shutil.copy(os.path.join(HERE, "client.py"), os.path.join(T, "client.py"))
os.chmod(os.path.join(T, "client.py"), 0o644)
for f in (FAKELOG, RELAYLOG):
    if os.path.exists(f):
        os.unlink(f)
open(NFC, "w").write("0")
os.chmod(NFC, 0o644)
open(ALLOW, "w").write("# posrelay test allow file\ncom.clip.postest\n")
PKG_REJECT = ("com.android.shell 2000 0 /data/user_de/0/com.android.shell platform:privapp:targetSdkVersion=35 3002,3003\n"
              "com.clip.postest 10123 1 /data/user/0/com.clip.postest default:targetSdkVersion=29 3003\n"
              "com.evil.app 65534 0 /data/user/0/com.evil.app default:targetSdkVersion=34 none\n")
PKG_ALLOW = ("com.android.shell 2000 0 /data/user_de/0/com.android.shell platform:privapp:targetSdkVersion=35 3002,3003\n"
             "com.clip.postest 65534 1 /data/user/0/com.clip.postest default:targetSdkVersion=29 3003\n")
open(PKGS, "w").write(PKG_REJECT)
os.chmod(ALLOW, 0o644)
os.chmod(PKGS, 0o644)

results = []
fake = None
relay = None
relay_listen = None


def check(name, cond, detail=""):
    results.append((bool(cond), name, detail))
    print(("PASS " if cond else "FAIL ") + name + ("  [" + detail + "]" if detail else ""), flush=True)
    return cond


def wait_for(fn, timeout=5.0, step=0.02):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return fn()


def fake_events():
    if not os.path.exists(FAKELOG):
        return []
    return [json.loads(l) for l in open(FAKELOG) if l.strip()]


def fake_current():
    ev = fake_events()
    return [e for e in ev if e["pid"] == fake.pid] if fake else []


def fake_last_conn():
    c = [e["conn"] for e in fake_current() if e["ev"] == "accept"]
    return c[-1] if c else 0


RES = 0x7F000000    # posrelay's reserved serial range: 0x7F000000 + cmd
SCRN = RES + 4      # its own SCREEN_STATE [1,1]
RELY, RLMG, RLIC = RES + 68, RES + 34, RES + 99   # its own PICC/MSR/ICC closes
INTERNAL = {SCRN, RELY, RLMG, RLIC}


def fake_sent(conn, with_internal=False):
    return [e["hex"] for e in fake_current() if e["ev"] == "sent" and e["conn"] == conn
            and (with_internal or e.get("serial") != SCRN)]


def void(serial, err=0):
    return frame(p_int(0, serial, err, 4, 0, 0, 0, 0))


def fake_reqs(conn=None):
    return [e for e in fake_current() if e["ev"] == "req" and (conn is None or e["conn"] == conn)]


def relay_log():
    return open(RELAYLOG, errors="replace").read() if os.path.exists(RELAYLOG) else ""


def nfc():
    return open(NFC).read()


def start_fake():
    global fake
    fake = subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "fake_posild.py"), "--sock", PSOCK,
                             "--log", FAKELOG, "--nfc", NFC], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_for(lambda: any(e["ev"] == "listening" for e in fake_current()), 5)


def stop_fake():
    global fake
    if fake:
        fake.send_signal(signal.SIGTERM)
        fake.wait(5)


def start_relay():
    """Like init: create+bind the socket (0666), pass it as ANDROID_SOCKET_posrelay."""
    global relay, relay_listen
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    relay_listen = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    relay_listen.bind(SOCK)
    os.chmod(SOCK, 0o666)
    fd = relay_listen.fileno()
    os.set_inheritable(fd, True)
    env = dict(os.environ, ANDROID_SOCKET_posrelay=str(fd))
    logf = open(RELAYLOG, "a")
    relay = subprocess.Popen(CMD + ["-d", PSOCK, "-a", ALLOW, "-p", PKGS, "-n", NFC, "-e", "-v"],
                             env=env, pass_fds=(fd,), stdout=logf, stderr=logf)
    relay_listen.close()   # posrelay owns it now (init closes its copy too)
    return wait_for(lambda: "using init control socket" in relay_log(), 10)


def as_nobody_probe(uid=None):   # uid: any number, it needs no account (setpriv, util-linux)
    who = ["-u", "nobody"] if uid is None else ["setpriv", "--reuid=%d" % uid, "--regid=%d" % uid, "--clear-groups"]
    r = subprocess.run(["sudo", "-n"] + who + [ "/usr/bin/python3", "-I", os.path.join(T, "client.py"), "probe", SOCK],
                       capture_output=True, text=True, timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {"result": "error", "stdout": r.stdout, "stderr": r.stderr}


def hexes(frames):
    return [f.hex() for f in frames]


def p_bytes(b):
    return p_int(len(b)) + b + b"\0" * ((4 - len(b) % 4) % 4)


def run():
    print("binary:", " ".join(CMD))
    print("tmp:", T)
    start_fake()
    check("T0 posrelay takes the init-style control socket (ANDROID_SOCKET_posrelay)", start_relay())

    # T1 allowed built-in uid + event passthrough
    c = Client(SOCK)
    got = c.wait_ready()
    conn = fake_last_conn()
    sent = fake_sent(conn)
    check("T1a uid 1000 ('system') accepted", "(system) accepted" in relay_log())
    check("T1b unsolicited 4096/4097 passed through byte-identical", hexes(got) == sent and len(got) == 3,
          "%d frames: %s" % (len(got), [Client.parse(f)[:3] for f in got]))

    # T2 request/reply roundtrip
    r1, _ = c.request(1, 101)
    r2, _ = c.request(16, 102)
    sent = fake_sent(conn)
    check("T2a GET_SP_STATUS reply identical to daemon's", r1.hex() in sent, str(Client.parse(r1)))
    check("T2b SYS_GET_VERSION GeneralRsp identical to daemon's", r2.hex() in sent and b"FAKE-SP" in r2)

    # T3 SP_POWER filtering: block only on == 0
    ra, _ = c.request(2, 201, p_int(1, 0))
    c.send_req(2, 202, p_int(0))           # count 0: forwarded, posild rejects it (no reply)
    c.send_req(2, 203, b"")                # no args: count reads as 0, forwarded
    rd, _ = c.request(2 | (0 << 28), 204, p_int(1, 1))
    re_, _ = c.request(2, 205, p_int(2, 0, 1))
    rf, _ = c.request(2, 206, p_int(1))    # count 1, "on" missing -> reads as 0 -> blocked
    syn = lambda s: frame(p_int(0, s, 3, 4, 0, 0, 0, 0))  # noqa: E731
    check("T3a SP_POWER[1,0] blocked, synthetic void-shaped reply [0][serial][3][4][0][0][0][0]", ra == syn(201), ra.hex())
    check("T3b SP_POWER[2,0,1] (on=0) blocked", re_ == syn(205))
    check("T3c SP_POWER[1] (on missing = 0) blocked", rf == syn(206))
    check("T3d SP_POWER[1,1] forwarded, daemon's void reply passed back", rd == void(204))
    sp = sorted(e["serial"] for e in fake_reqs(conn) if e["cmd"] == 2)
    inv = sorted(e["serial"] for e in fake_current() if e["ev"] == "invalid_command_block" and e["conn"] == conn)
    check("T3e daemon saw SP_POWER 202 (count 0), 203 (no args), 204 ([1,1]) and none with on=0",
          sp == [202, 203, 204] and inv == [202, 203], "seen %s, rejected by daemon %s" % (sp, inv))

    # T15 SCREEN_STATE: posrelay sends [1,1] on READY itself; the app's own cmd 4 passes untouched
    scr = [e for e in fake_reqs(conn) if e["cmd"] == 4 and e["serial"] == SCRN]
    check("T15a posrelay sent SCREEN_STATE [1,1] after SP READY", len(scr) == 1 and scr[0]["args"] == p_int(1, 1).hex(),
          str([(hex(e["serial"]), e["args"]) for e in scr]))
    r4, _ = c.request(4, 1501, p_int(1, 0))
    own = [e for e in fake_reqs(conn) if e["cmd"] == 4 and e["serial"] == 1501]
    check("T15b app's SCREEN_STATE [1,0] forwarded unchanged, reply returned", r4 == void(1501) and own and own[0]["args"] == p_int(1, 0).hex())
    check("T15c reply to posrelay's own SCREEN_STATE not forwarded to the app",
          not any(Client.parse(f)[:2] == [0, SCRN] for f in c.frames))

    # T16 PED deny-list (default on)
    ped = (63, 86, 128, 140, 157, 241, 65528, 65530, 65535)
    reps = {cmd: c.request(cmd, 1600 + i, p_int(1, 0))[0] for i, cmd in enumerate(ped)}
    check("T16a PED ids %s answered with the synthetic error, same serial" % (ped,),
          all(reps[cmd] == syn(1600 + i) for i, cmd in enumerate(ped)))
    seen = {e["cmd"] for e in fake_reqs(conn)}
    check("T16b none of them reached the daemon", not (seen & set(ped)), str(sorted(seen & set(ped))))
    r127, _ = c.request(127, 1650)
    r158, _ = c.request(158, 1651)
    seen = {e["cmd"] for e in fake_reqs(conn)}
    check("T16c neighbours 127 and 158 are forwarded", {127, 158} <= seen and Client.parse(r127)[1] == 1650)

    # T4 nfc_mode toggling
    check("T4a nfc_mode initially 0", nfc() == "0")
    c.request(64, 301)
    o = [e for e in fake_reqs(conn) if e["serial"] == 301]
    check("T4b nfc_mode was 1 when PICCARD_OPEN reached the daemon", o and o[0]["nfc"] == "1", str(o and o[0]["nfc"]))
    r, _ = c.request(68, 302)
    t_reply = time.time()
    cl = [e for e in fake_reqs(conn) if e["serial"] == 302]
    check("T4c nfc_mode still 1 when PICCARD_CLOSE reached the daemon", cl and cl[0]["nfc"] == "1")
    wait_for(lambda: nfc() == "0", 3, 0.002)
    dt = (time.time() - t_reply) * 1000
    check("T4d nfc_mode back to 0 ~50 ms after the PICCARD_CLOSE reply", nfc() == "0" and 20 <= dt <= 1000, "%.0f ms" % dt)
    c.request(64, 303)
    c.request(68, 304)
    c.request(64, 305)               # re-opened within the 50 ms window
    time.sleep(0.3)
    check("T4e re-open within 50 ms cancels the pending 0", nfc() == "1")
    c.request(68, 306)
    check("T4f closed again -> 0", wait_for(lambda: nfc() == "0", 3))
    # app_v2 reset pattern: CLOSE, wait 200 ms, OPEN -> the delayed 0 must not land after the 1
    c.request(64, 307)
    c.request(68, 308)            # PICC was open: arms the delayed 0
    time.sleep(0.2)
    c.request(64, 309)
    time.sleep(0.4)
    s1 = nfc()
    c.request(68, 310)            # CLOSE with PICC never opened before it (first-reset case)...
    wait_for(lambda: nfc() == "0", 3)
    c.request(68, 311)            # ...and a second CLOSE while already closed
    time.sleep(0.2)
    c.request(64, 312)
    time.sleep(0.4)
    s2 = nfc()
    o = [e for e in fake_reqs(conn) if e["serial"] in (309, 312)]
    check("T4g CLOSE -> 200 ms -> OPEN ends with nfc_mode=1 (and 1 when OPEN reached posild)",
          s1 == "1" and s2 == "1" and all(e["nfc"] == "1" for e in o) and len(o) == 2, "final %s/%s" % (s1, s2))
    c.request(68, 313)
    wait_for(lambda: nfc() == "0", 3)

    # T5 unsolicited event in the middle of a session (PRINTER_PRINT -> 4146)
    chunk = bytes([0x80 | 1]) + b"\x00" * 48
    r, unsol = c.request(50, 401, p_int(1, 0) + p_bytes(chunk))
    ev = c.recv_frame(3)
    sent = fake_sent(conn)
    check("T5 PRINTER_PRINT void reply + UNSOL 4146 passed through byte-identical",
          r == void(401) and ev is not None and ev.hex() in sent and Client.parse(ev)[1] == 4146)

    # T5b full print job like the live one: 8 chunks (0x94 = 20 lines = 961 B, last 0x8a = 10 lines),
    # PRINTER_PRINT [total, idx, byteArray], void reply + one 4146 per chunk, then CTRL_FEED 45 04 00000060
    chunks = [bytes([0x94]) + bytes([i]) * 960 for i in range(7)] + [bytes([0x8a]) + b"\x55" * 480]
    replies, events = [], []
    for i, ch in enumerate(chunks):               # sequential (wait for each reply)
        r, un = c.request(50, 500 + i, p_int(8, i) + p_bytes(ch))
        replies.append(r); events += un
    feed, un = c.request(51, 520, p_bytes(bytes.fromhex("450400000060")))
    events += un
    sent = fake_sent(conn)
    ev4146 = [f for f in events if Client.parse(f)[:2] == [1, 4146]]
    while len(ev4146) < 8:
        f = c.recv_frame(3)
        if Client.parse(f)[:2] == [1, 4146]:
            ev4146.append(f)
    reqs = [e for e in fake_reqs(conn) if e["cmd"] == 50 and 500 <= e["serial"] < 508]
    check("T5b 8-chunk print job: 8 void replies + 8 x 4146 byte-identical, feed OK",
          all(r == void(500 + i) for i, r in enumerate(replies)) and len(ev4146) == 8 and all(f.hex() in sent for f in ev4146)
          and Client.parse(feed)[:3] == [0, 520, 0] and len(reqs) == 8, "%d replies, %d events" % (len(replies), len(ev4146)))
    # pipelined: all chunks back-to-back, then collect replies and interleaved events
    for i, ch in enumerate(chunks):
        c.send_req(50, 530 + i, p_int(8, i) + p_bytes(ch))
    got = [c.recv_frame(5) for _ in range(16)]
    rs = sorted(Client.parse(f)[1] for f in got if Client.parse(f)[0] == 0)
    es = [f for f in got if Client.parse(f)[:2] == [1, 4146]]
    check("T5c pipelined 8-chunk job: replies and 4146 events interleaved, none lost",
          rs == list(range(530, 538)) and len(es) == 8 and all(f.hex() in fake_sent(conn) for f in got))

    # T6 second client while busy
    c2 = Client(SOCK)
    try:
        f2 = c2.recv_frame(3)
    except socket.timeout:
        f2 = "timeout"
    c2.close()
    check("T6a second concurrent client closed immediately (EOF)", f2 is None, str(f2))
    check("T6b posrelay logged the busy rejection", "busy: rejecting uid" in relay_log())
    r, _ = c.request(1, 601)
    check("T6c first client unaffected", Client.parse(r)[:3] == [0, 601, 0])

    # T7 client drop -> posild released; reconnect -> fresh session
    c.close()
    check("T7a daemon saw EOF after the client dropped", wait_for(lambda: any(e["ev"] == "eof" and e["conn"] == conn for e in fake_current()), 3))
    check("T7c no reader-close requests from posrelay (the client had closed PICC itself)",
          not [e for e in fake_reqs(conn) if e["serial"] in (RELY, RLMG, RLIC)])
    c3 = Client(SOCK)
    got = c3.wait_ready()
    conn3 = fake_last_conn()
    check("T7b reconnect -> new daemon connection with fresh 4096/4097", conn3 == conn + 1 and hexes(got) == fake_sent(conn3),
          "conn %d -> %d, %d frames" % (conn, conn3, len(got)))

    # T8 client vanishes with PICC, MSR and ICC open
    c3.request(64, 801)
    c3.request(33, 802)
    c3.request(100, 803, p_bytes(b"\x00"))
    check("T8a nfc_mode 1 after PICCARD_OPEN", nfc() == "1")
    c3.close()
    ok = wait_for(lambda: any(e["ev"] == "eof" and e["conn"] == conn3 for e in fake_current()), 5)
    internal = [(e["cmd"], e["serial"]) for e in fake_reqs(conn3) if e["serial"] in (RELY, RLMG, RLIC)]
    check("T8b posrelay closed PICC(68), MSR(34) and ICC(99) with its own serials before releasing posild",
          ok and internal == [(68, RELY), (34, RLMG), (99, RLIC)], str([(c_, hex(s_)) for c_, s_ in internal]))
    check("T8c nfc_mode back to 0", wait_for(lambda: nfc() == "0", 3))
    check("T8d posrelay waited for all three replies", "readers closed on its behalf" in relay_log())

    # T9 framing limits
    for tag, payload_len, raw in (("1 MiB length", 0x100000, struct.pack(">I", 0x100000)),
                                  ("length 4 (< 8)", 4, frame(p_int(1))),
                                  ("8196-byte payload", 8196, frame(p_int(50, 903) + b"\0" * 8188))):
        cx = Client(SOCK)
        cx.wait_ready()
        cn = fake_last_conn()
        cx.send_raw(raw)
        try:
            fx = cx.recv_frame(3)
        except socket.timeout:
            fx = "timeout"
        except ConnectionResetError:   # closed with our unread bytes still queued -> RST, i.e. dropped
            fx = None
        cx.close()
        check("T9 %s -> client dropped" % tag, fx is None and wait_for(lambda: any(e["ev"] == "eof" and e["conn"] == cn for e in fake_current()), 3),
              "frame length %d" % payload_len)
    check("T9 protocol errors logged", relay_log().count("protocol error from client") >= 3)
    cx = Client(SOCK)
    cx.wait_ready()
    big = p_int(1, 0) + p_bytes(b"\0" * 8172)
    r, _ = cx.request(50, 904, big)
    check("T9 8192-byte payload (the limit) forwarded", Client.parse(r)[:3] == [0, 904, 0] and
          any(e["serial"] == 904 for e in fake_reqs(fake_last_conn())), "payload %d" % (8 + len(big)))
    cx.recv_frame(3)   # the 4146
    cx.close()
    wait_for(lambda: "session end" in relay_log().splitlines()[-1], 3)

    # T10 uid policy with a non-system uid (nobody = 65534)
    n0 = fake_last_conn()
    pr = as_nobody_probe()
    check("T10a uid 65534 rejected (its package is not allow-listed)", pr["result"] == "eof" and "rejecting uid 65534" in relay_log(), str(pr)[:120])
    check("T10b rejected peer never reached the daemon", fake_last_conn() == n0)
    open(PKGS, "w").write(PKG_ALLOW)        # packages.list re-read on every connect
    pr = as_nobody_probe()
    ok = pr["result"] == "events" and Client.parse(bytes.fromhex(pr["frames"][0]))[:2] == [1, 4096]
    check("T10c uid 65534 accepted once packages.list maps com.clip.postest -> 65534 (no restart)",
          ok and "uid 65534" in relay_log() and "(com.clip.postest) accepted" in relay_log(), str(pr["result"]))
    wait_for(lambda: "session end" in relay_log().splitlines()[-1], 3)
    open(ALLOW, "w").write("# empty allow list\n")
    pr = as_nobody_probe()
    check("T10d same uid rejected again when the allow file no longer lists the package", pr["result"] == "eof")
    # "*" (lab images, K44): every installed app, by uid range; never a non-app uid, never an unknown one
    open(ALLOW, "w").write("*\n")
    pr = as_nobody_probe()
    check("T10e '*': uid 65534 is not an app uid: rejected", pr["result"] == "eof")
    pr = as_nobody_probe(10777)
    check("T10f '*': app uid not in packages.list: rejected", pr["result"] == "eof")
    open(PKGS, "w").write(PKG_ALLOW + "com.example.any 10777 0 /data/user/0/com.example.any default:targetSdkVersion=36 none\n")
    pr = as_nobody_probe(10777)
    check("T10g '*': any installed app accepted, logged by name",
          pr["result"] == "events" and "(com.example.any) accepted" in relay_log(), str(pr["result"]))
    wait_for(lambda: "session end" in relay_log().splitlines()[-1], 3)
    open(ALLOW, "w").write("com.clip.postest\n")
    pr = as_nobody_probe(10777)
    check("T10h without '*' the same app is rejected", pr["result"] == "eof")
    open(ALLOW, "w").write("com.clip.postest\n")

    # T11 posild not up yet -> retry with backoff
    stop_fake()
    t0 = time.time()
    c8 = Client(SOCK)
    time.sleep(2.5)
    start_fake()
    got = c8.wait_ready(15)
    dt = time.time() - t0
    check("T11 client connected while posild was down gets events once posild is up",
          len(got) == 3 and "attempt 1, retrying in 250 ms" in relay_log(), "ready after %.1f s" % dt)

    # T12 posild dies mid-session
    c8.request(64, 1201)
    nf = nfc()
    stop_fake()
    try:
        f = c8.recv_frame(3)
    except socket.timeout:
        f = "timeout"
    check("T12a posild death closes the client", f is None)
    check("T12b nfc_mode reset to 0 on posild death", nf == "1" and wait_for(lambda: nfc() == "0", 3))
    c8.close()
    start_fake()

    # T13 own-bind fallback (no init socket)
    fb = os.path.join(T, "fallback.sock")
    logf = open(os.path.join(OUT, "posrelay_fallback.log"), "w")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANDROID_SOCKET_")}
    p2 = subprocess.Popen(CMD + ["-s", fb, "-d", PSOCK, "-a", ALLOW, "-p", PKGS, "-n", "none", "-e", "-P", "-W"], env=env, stdout=logf, stderr=logf)
    def try_connect():   # the file exists after bind(), connect works only after listen()
        try:
            return Client(fb)
        except (ConnectionRefusedError, FileNotFoundError):
            return None
    cf = wait_for(try_connect, 10, 0.05)
    got = cf.wait_ready()
    rp, _ = cf.request(130, 1301)
    cfn = fake_last_conn()
    cf.close()
    check("T13b -P: PED id 130 forwarded when the deny-list is off; -W: no SCREEN_STATE sent",
          any(e["cmd"] == 130 for e in fake_reqs(cfn)) and not any(e["cmd"] == 4 for e in fake_reqs(cfn)))
    time.sleep(0.3)
    p2.send_signal(signal.SIGTERM)
    rc = p2.wait(5)
    fl = open(os.path.join(OUT, "posrelay_fallback.log")).read()
    check("T13 fallback: binds its own socket (0666) when init passed none",
          "bound own listening socket" in fl and len(got) >= 2 and oct(os.stat(fb).st_mode & 0o777) == "0o666" and rc == 0)

    # T14 SIGTERM with an active PICC session
    c9 = Client(SOCK)
    c9.wait_ready()
    c9.request(64, 1401)
    nf = nfc()
    relay.send_signal(signal.SIGTERM)
    rc = relay.wait(5)
    try:
        f = c9.recv_frame(3)
    except socket.timeout:
        f = "timeout"
    check("T14 SIGTERM: exit 0, client closed, nfc_mode reset", nf == "1" and rc == 0 and f is None and nfc() == "0", "rc=%s" % rc)
    stop_fake()


try:
    run()
except Exception as e:  # report, do not hide
    import traceback
    traceback.print_exc()
    check("harness exception", False, repr(e))
finally:
    for p in (relay, fake):
        if p and p.poll() is None:
            p.kill()
    shutil.rmtree(T, ignore_errors=True)

npass = sum(1 for r in results if r[0])
summary = "%d/%d passed (%s)" % (npass, len(results), " ".join(CMD))
print(summary)
with open(os.path.join(OUT, "results.txt"), "w") as f:
    for ok, name, detail in results:
        f.write(("PASS " if ok else "FAIL ") + name + ("  [" + detail + "]" if detail else "") + "\n")
    f.write(summary + "\n")
sys.exit(0 if npass == len(results) else 1)
