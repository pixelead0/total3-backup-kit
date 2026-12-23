#!/usr/bin/env python3
"""fetch.py: download and unpack what the flasher needs (setup/flasher-deps.json) into the cache.

    python3 setup/fetch.py [--cache DIR] [--only NAME ...] [--keep-downloads] [--list]
    python3 setup/fetch.py --microg       the optional microG inputs (docs/MICROG.md); never fetched by default
    python3 setup/fetch.py --pin ...      maintainers only: record the sha256 of items that have none yet

Every download is checked against its pinned sha256 (and Google's sha1 where the manifest has one)
before anything is unpacked. Finished items leave a stamp, so re-running is cheap. The cache defaults to
$TOTAL3_CACHE, else ~/.cache/total3. Nothing is installed outside the cache.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEPS = os.path.join(HERE, "flasher-deps.json")
UA = "total3-setup/1"


def say(msg):
    print("==> " + msg, flush=True)


def hashes(path):
    s1, s256 = hashlib.sha1(), hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            s1.update(b)
            s256.update(b)
    return s1.hexdigest(), s256.hexdigest()


def download(url, dest, size=None):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    t0, last, got = time.time(), 0.0, 0
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as w:
        total = size or int(r.headers.get("Content-Length") or 0)
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            w.write(b)
            got += len(b)
            now = time.time()
            if now - last >= 5 or (total and got == total):
                rate = got / max(now - t0, 1e-6)
                left = ((total - got) / rate) if total and rate else 0
                print("    %s  %.0f/%s MiB  %.1f MB/s%s" % (
                    os.path.basename(dest), got / 1048576, ("%.0f" % (total / 1048576)) if total else "?",
                    rate / 1e6, ("  ~%ds left" % left) if left else ""), flush=True)
                last = now
    os.replace(part, dest)


def single_top(tmp):
    entries = [e for e in os.listdir(tmp) if not e.startswith(".")]
    if len(entries) == 1 and os.path.isdir(os.path.join(tmp, entries[0])):
        return os.path.join(tmp, entries[0])
    return tmp


def place(src_dir, target):
    if os.path.lexists(target):
        shutil.rmtree(target) if os.path.isdir(target) and not os.path.islink(target) else os.remove(target)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.move(src_dir, target)


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        sys.exit("fetch: %s failed:\n%s" % (" ".join(cmd), p.stdout.decode(errors="replace")[-2000:]))


def stamp_path(cache, name):
    return os.path.join(cache, "stamps", name + ".done")


def done(cache, name, item):
    try:
        return open(stamp_path(cache, name)).read().split()[0] == item["sha256"]
    except (OSError, IndexError):
        return False


def fetch(cache, name, item, keep, pin, deps):
    if item.get("sha256") and done(cache, name, item):
        say("%s: already in the cache" % name)
        return
    dest = os.path.join(cache, item["file"])
    have = os.path.exists(dest)
    if have and item.get("sha256") and hashes(dest)[1] != item["sha256"]:
        os.remove(dest)
        have = False
    if not have:
        say("%s: downloading %s" % (name, item["url"]))
        download(item["url"], dest, item.get("size"))
    sha1, sha256 = hashes(dest)
    if item.get("size") and os.path.getsize(dest) != item["size"]:
        os.remove(dest)
        sys.exit("fetch: %s has the wrong size (%d, expected %d); deleted" % (dest, os.path.getsize(dest), item["size"]))
    if item.get("sha1") and sha1 != item["sha1"]:
        os.remove(dest)
        sys.exit("fetch: %s sha1 %s differs from Google's %s; deleted" % (dest, sha1, item["sha1"]))
    if not item.get("sha256"):
        if not pin:
            sys.exit("fetch: %s has no pinned sha256 in flasher-deps.json (maintainers: --pin)" % name)
        item["sha256"] = sha256
        with open(DEPS, "w") as f:
            json.dump(deps, f, indent=2)
            f.write("\n")
        say("%s: PINNED sha256 %s" % (name, sha256))
    elif sha256 != item["sha256"]:
        os.remove(dest)
        sys.exit("fetch: %s sha256 %s differs from the pinned %s; deleted" % (dest, sha256, item["sha256"]))
    say("%s: verified (sha256 %s)" % (name, sha256[:16]))

    tmp = tempfile.mkdtemp(prefix=".unpack-", dir=cache)
    try:
        if "extract_member" in item:
            m = item["extract_member"]
            out = os.path.join(cache, m["to"])
            os.makedirs(os.path.dirname(out), exist_ok=True)
            say("%s: extracting %s" % (name, m["member"]))
            with open(out + ".part", "wb") as w:
                p = subprocess.run(["unzip", "-p", dest, m["member"]], stdout=w, stdin=subprocess.DEVNULL)
            if p.returncode != 0:
                sys.exit("fetch: unzip -p %s %s failed" % (dest, m["member"]))
            if os.path.getsize(out + ".part") != m["size"] or hashes(out + ".part")[1] != m["sha256"]:
                os.remove(out + ".part")
                sys.exit("fetch: %s from %s does not match its pinned size/sha256" % (m["member"], dest))
            os.replace(out + ".part", out)
        elif "copy_to" in item:
            out = os.path.join(cache, item["copy_to"])
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copyfile(dest, out + ".part")
            os.replace(out + ".part", out)
        elif "unzip_to" in item:
            say("%s: unpacking into %s" % (name, item["unzip_to"]))
            run(["unzip", "-q", dest, "-d", tmp])
            place(single_top(tmp), os.path.join(cache, item["unzip_to"]))
        elif "untar_to" in item:
            say("%s: unpacking into %s" % (name, item["untar_to"]))
            run(["tar", "-xzf", dest, "-C", tmp, "--no-same-owner"])
            place(single_top(tmp), os.path.join(cache, item["untar_to"]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.dirname(stamp_path(cache, name)), exist_ok=True)
    with open(stamp_path(cache, name), "w") as f:
        f.write("%s %s\n" % (item["sha256"], item["url"]))
    if not keep:
        os.remove(dest)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", default=os.environ.get("TOTAL3_CACHE") or os.path.expanduser("~/.cache/total3"))
    ap.add_argument("--only", nargs="+", metavar="NAME")
    ap.add_argument("--microg", action="store_true", help="fetch the optional microG inputs (only those)")
    ap.add_argument("--keep-downloads", action="store_true", help="keep the archives after unpacking")
    ap.add_argument("--pin", action="store_true", help="maintainers: record missing sha256 values")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    deps = json.load(open(DEPS))
    items = deps["items"]
    # optional items (microG) are fetched only when asked for
    names = a.only or [n for n in items if a.list or items[n].get("optional") == ("microg" if a.microg else None)]
    for n in names:
        if n not in items:
            sys.exit("fetch: unknown item %s (have: %s)" % (n, ", ".join(items)))
    if a.list:
        for n in names:
            i = items[n]
            print("%-12s %-5s %s" % (n, "done" if i.get("sha256") and done(a.cache, n, i) else "-", i["url"]))
        return 0
    for t in ("unzip", "tar"):
        if not shutil.which(t):
            sys.exit("fetch: %s is required" % t)
    os.makedirs(a.cache, mode=0o755, exist_ok=True)
    for n in names:
        fetch(a.cache, n, items[n], a.keep_downloads, a.pin, deps)
    say("cache: %s" % a.cache)
    return 0


if __name__ == "__main__":
    sys.exit(main())
