#!/usr/bin/env python3
"""patch_services.py: add microG-only signature spoofing to the GSI's services.jar (see MicrogSignature.smali).

    patch_services.py --in services.jar --out patched.jar --smali smali.jar --baksmali baksmali.jar --work DIR

Only the dex that defines ComputerEngine changes: it gets the MicrogSignature class and ONE added call. All
other jar entries are copied byte for byte. The input is pinned (--any-input to override) and the result is
disassembled again and compared with the original, so a wrong rebuild stops here and not in a boot loop.
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
KNOWN_INPUT = "42a658ad7fbfe1b9d7197dd044aba09a686b8a6dfa48620318ac9c03aeeca4d9"   # GSI BP1A.250405.005.C1
API = "29"      # writes dex 039, like the GSI (33 writes 040, 35 writes 041)
ENGINE = "com/android/server/pm/ComputerEngine.smali"
HELPER = "com/android/server/pm/MicrogSignature.smali"
CALL = ("    invoke-static {%s, %s}, Lcom/android/server/pm/MicrogSignature;->apply("
        "Lcom/android/server/pm/pkg/AndroidPackage;Landroid/content/pm/PackageInfo;)V\n")
METHOD = re.compile(r"^\.method [^\n]* generatePackageInfo\([^\n]*\)Landroid/content/pm/PackageInfo;\n.*?^\.end method$", re.S | re.M)
# result = PackageInfoUtils.generate({pkg ..}); if (result == null) return ..; :label
SITE = re.compile(
    r"invoke-static/range \{(?P<pkg>v\d+) \.\. v\d+\}, Lcom/android/server/pm/parsing/PackageInfoUtils;->generate\("
    r"Lcom/android/server/pm/pkg/AndroidPackage;[^\n]*\)Landroid/content/pm/PackageInfo;\n"
    r"(?:\s*(?:\.line \d+)?\n)*\s*move-result-object (?P<info>v\d+)\n"
    r"(?:\s*(?:\.line \d+)?\n)*\s*if-nez (?P=info), (?P<label>:\w+)\n"
    r"(?:\s*(?:\.line \d+)?\n)*\s*return-object v\d+\n"
    r"(?:\s*(?:\.line \d+)?\n)*\s*(?P=label)\n", re.S)


def die(msg):
    sys.exit("patch_services: " + msg)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def java(jar, *args):
    p = subprocess.run(["java", "-Xmx3g", "-jar", jar, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if p.returncode:
        die("%s %s failed:\n%s" % (os.path.basename(jar), args[0], p.stdout.decode(errors="replace")[-3000:]))


def patch_engine(text):
    """Add the call to ComputerEngine.generatePackageInfo. Exactly one method and one site, or stop."""
    if "MicrogSignature" in text:
        die("this services.jar is already patched")
    methods = METHOD.findall(text)
    if len(methods) != 1:
        die("expected one generatePackageInfo method, found %d" % len(methods))
    m = METHOD.search(text)
    body = m.group(0)
    sites = list(SITE.finditer(body))
    if len(sites) != 1:
        die("expected one PackageInfoUtils.generate site, found %d (different Android build?)" % len(sites))
    s = sites[0]
    pkg, info = s.group("pkg"), s.group("info")
    if int(pkg[1:]) > 15 or int(info[1:]) > 15 or pkg == info:
        die("unexpected registers %s, %s" % (pkg, info))
    body = body[:s.end()] + CALL % (pkg, info) + body[s.end():]
    return text[:m.start()] + body + text[m.end():]


def tree(d):
    out = {}
    for base, _, files in os.walk(d):
        for f in files:
            p = os.path.join(base, f)
            with open(p, encoding="utf-8") as fh:
                out[os.path.relpath(p, d)] = fh.read()
    return out


def normal(text):
    """Smali text without what a rebuild may legitimately change: label names (they are code offsets; compared
    by order of appearance within each method), explicit default values of fields (= false/null/0 is what an
    absent value means), the jumbo form of const-string, and blank lines."""
    out, names = [], {}
    for x in text.split("\n"):
        if not x.strip():
            continue
        if x.startswith(".method "):
            names = {}
        if x.startswith(".field "):
            x = re.sub(r" = (?:false|null|0x0[LSt]?|0\.0f?|'\\u0000')$", "", x)
        elif not x.lstrip().startswith("const-string"):
            x = re.sub(r":[a-z_]+_[0-9a-f]+\b", lambda m: names.setdefault(m.group(0), ":L%d" % len(names)), x)
        out.append(x.replace("const-string/jumbo", "const-string"))
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for o in ("--in", "--out", "--smali", "--baksmali", "--work"):
        ap.add_argument(o, required=True, dest=o.strip("-") + "_")
    ap.add_argument("--any-input", action="store_true", help="accept a services.jar other than the pinned GSI's")
    a = ap.parse_args()
    raw = open(a.in_, "rb").read()
    if sha(raw) != KNOWN_INPUT and not a.any_input:
        die("services.jar sha256 %s is not the reviewed one (%s)" % (sha(raw), KNOWN_INPUT))
    if os.path.exists(a.work_):
        die("--work %s already exists" % a.work_)
    os.makedirs(a.work_)
    w = lambda *p: os.path.join(a.work_, *p)

    zin = zipfile.ZipFile(a.in_)
    infos = zin.infolist()
    hits = [i.filename for i in infos if re.fullmatch(r"classes\d*\.dex", i.filename)
            and b"Lcom/android/server/pm/ComputerEngine;" in zin.read(i)]
    target = None
    for n in hits:                                   # a dex can also merely refer to the class
        with open(w(n), "wb") as f:
            f.write(zin.read(n))
        java(a.baksmali_, "disassemble", "--api", API, "-o", w("orig_" + n), w(n))
        if os.path.isfile(w("orig_" + n, ENGINE)):
            target = n
            break
    if not target:
        die("no dex defines ComputerEngine")
    src = w("orig_" + target)
    new = w("new")
    shutil.copytree(src, new)
    with open(os.path.join(src, ENGINE), encoding="utf-8") as f:
        engine = patch_engine(f.read())
    with open(os.path.join(new, ENGINE), "w", encoding="utf-8") as f:
        f.write(engine)
    if os.path.exists(os.path.join(new, HELPER)):
        die("the helper class already exists")
    shutil.copy(os.path.join(HERE, "MicrogSignature.smali"), os.path.join(new, HELPER))
    java(a.smali_, "assemble", "--api", API, "-o", w("new.dex"), new)
    dex = open(w("new.dex"), "rb").read()
    old = zin.read(target)
    if dex[:8] != old[:8]:
        die("dex version changed: %r -> %r" % (old[:8], dex[:8]))

    # verify: disassemble the result; every class must equal the original except the two we meant to change
    java(a.baksmali_, "disassemble", "--api", API, "-o", w("check"), w("new.dex"))
    before, after = tree(src), tree(w("check"))
    if set(after) - set(before) != {HELPER} or set(before) - set(after):
        die("the class list changed")
    diff = [n for n in before if before[n] != after[n] and normal(before[n]) != normal(after[n])]
    if diff != [ENGINE]:
        die("unexpected class differences: %s" % diff[:10])
    if normal(after[ENGINE]) != normal(engine):
        die("ComputerEngine is not the original plus one call")

    tmp = a.out_ + ".part"
    with open(tmp, "wb") as fh, zipfile.ZipFile(fh, "w") as zout:
        for i in infos:
            zi = zipfile.ZipInfo(i.filename, (2008, 1, 1, 0, 0, 0))
            zi.compress_type, zi.external_attr = i.compress_type, i.external_attr
            if i.compress_type == zipfile.ZIP_STORED:          # keep dex data 4-byte aligned (ART maps it)
                pad = -(fh.tell() + 30 + len(i.filename.encode())) % 4
                zi.extra = b"\0" * pad
            zout.writestr(zi, dex if i.filename == target else zin.read(i))
    zchk = zipfile.ZipFile(tmp)
    if zchk.testzip() or [i.filename for i in zchk.infolist()] != [i.filename for i in infos]:
        die("the new jar does not read back")
    for i in infos:
        if i.filename != target and zchk.read(i.filename) != zin.read(i):
            die("%s changed" % i.filename)
    os.replace(tmp, a.out_)
    print("services.jar: %s, %d classes unchanged, ComputerEngine +1 call, +MicrogSignature" % (target, len(before) - 1))
    print("services.jar sha256 %s -> %s" % (sha(raw)[:16], sha(open(a.out_, "rb").read())))


if __name__ == "__main__":
    main()
