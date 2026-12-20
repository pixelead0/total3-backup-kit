#!/usr/bin/env python3
"""Build the kit's patched mtkclient from the pinned upstream commit (mtkclient/PIN.json).

    python3 mtkclient/build_mtkclient.py                # clone the pinned commit, build build/mtkclient-kit/
    python3 mtkclient/build_mtkclient.py --src DIR      # use an existing checkout or extracted tarball of it
    python3 mtkclient/build_mtkclient.py --verify-only  # re-check an existing build against PIN.json

Steps (every one is checked; the script stops at the first surprise):
  1. Get the upstream source at PIN.commit (git fetch of that exact commit; HEAD must equal it).
  2. Assemble the package the way the proven lab copy was laid out: upstream mtkclient/ plus the
     top-level mtk.py, stage2.py, mtk_gui.py and Tools/ inside it (that is how the distro package that
     the proven copy came from is laid out; the runner calls <pkg>/mtkclient/mtk.py).
  3. The assembled tree must hash to PIN.base_tree_sha256 (so a moved tag or a local edit is caught).
  4. Patch 1 (proven 2026-06-20): MTK_FORCE_BYPASS=1 forces crash -> BROM -> kamakiri even though the
     Total 3 preloader claims SBC is off (Library/DA/mtk_da_handler.py, one line).
  5. Patch 2 (proven 2026-12-18): the Clip extensions (Library/clip_ext.py, Library/clip_seccfg_v4.py),
     their registration in mtk.py, their dispatch in mtk_da_handler.py, and the BLOCK on the stock
     'da seccfg unlock' (it writes seccfg+0x10=1, which makes LK power the unit off on every boot).
  6. The four changed files must hash to PIN.patched_sha256: the exact files of the lab pipeline's
     proven flash/mtkclient_v2 build (CLIP_V2_MANIFEST.json, 2026-12-19).
  7. Atomic replace of build/mtkclient-kit/ and a KIT_MTKCLIENT_MANIFEST.json beside the package.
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

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PIN_PATH = os.path.join(HERE, "PIN.json")
DEFAULT_DST = os.path.join(REPO, "build", "mtkclient-kit")
TOP_FILES = ("mtk.py", "stage2.py", "mtk_gui.py")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".state", "hwparam.json", "logs")

# ---- patch 1: MTK_FORCE_BYPASS (one line) --------------------------------------------------------
BYPASS_OLD = ('        if mtk.config.target_config["sbc"] and not mtk.config.is_brom and '
              'mtk.config.loader is None:\n')
BYPASS_NEW = ('        if (mtk.config.target_config["sbc"] or os.environ.get("MTK_FORCE_BYPASS") == "1") and '
              'not mtk.config.is_brom and mtk.config.loader is None:\n')

# ---- patch 2: the Clip extensions (same anchors and text as the lab's apply_v2.py) -----------------
MTK_ANCHOR = """    da_unlock.add_argument('flag', type=str, help="Needed flag (unlock,lock)")
"""
MTK_ADD = """    # --- Clip Total 3 provisioning extensions (provision/flash/patches/clip_ext.py) ---
    from mtkclient.Library import clip_ext
    clip_ext.add_parsers(da_subs, base)
"""
DAH_ANCHOR = """                print(
                    "Available da cmds are: [peek, poke, generatekeys, seccfg, rpmb, meta, memdump, efuse, dumpbrom, vbmeta]")
                return
"""
DAH_ADD = """            # --- Clip Total 3 provisioning extensions ---
            from mtkclient.Library import clip_ext
            if clip_ext.handles(subcmd):
                return clip_ext.dispatch(self, mtk, args)
"""
SEC_ANCHOR = """            elif subcmd == "seccfg":
                v = mtk.daloader.seccfg(args.flag)
"""
SEC_NEW = """            elif subcmd == "seccfg":
                if args.flag == "unlock" and os.environ.get("CLIP_ALLOW_STOCK_SECCFG_UNLOCK") != "1":
                    self.error("BLOCKED in mtkclient_v2: stock 'da seccfg unlock' writes seccfg+0x10=1, which "
                               "this LK treats as dm-verity corruption (power off in 5 s on every boot). "
                               "Use 'da seccfgclean unlock' instead.")
                    sys.exit(6)
                v = mtk.daloader.seccfg(args.flag)
"""
CHANGED = ("mtk.py", "Library/DA/mtk_da_handler.py", "Library/clip_ext.py", "Library/clip_seccfg_v4.py")


def die(msg):
    sys.exit("build_mtkclient: " + msg)


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def tree_sha256(root):
    """sha256 over 'relpath NUL sha256(file) LF' for every file, sorted; __pycache__/*.pyc ignored."""
    rows = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x != "__pycache__")
        for f in files:
            if f.endswith(".pyc"):
                continue
            p = os.path.join(d, f)
            if os.path.islink(p):
                die("unexpected symlink in the package: %s" % p)
            rows.append("%s\0%s\n" % (os.path.relpath(p, root), sha_file(p)))
    return hashlib.sha256("".join(sorted(rows)).encode()).hexdigest(), len(rows)


def edit(path, anchor, new, mode):
    s = open(path).read()
    if s.count(anchor) != 1:
        die("anchor not found exactly once in %s (wrong upstream version?)" % path)
    s = s.replace(anchor, anchor + new) if mode == "after" else s.replace(anchor, new)
    with open(path, "w") as f:
        f.write(s)


def run(cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        die("command failed (%d): %s\n%s" % (r.returncode, " ".join(cmd), r.stdout.decode(errors="replace")[-2000:]))
    return r.stdout.decode(errors="replace").strip()


def fetch(pin, workdir):
    src = os.path.join(workdir, "upstream")
    os.makedirs(src)
    run(["git", "init", "-q"], src)
    run(["git", "remote", "add", "origin", pin["upstream"]], src)
    print("fetching %s @ %s (%s) ..." % (pin["upstream"], pin["commit"][:12], pin["tag"]), flush=True)
    run(["git", "fetch", "-q", "--depth", "1", "origin", pin["commit"]], src)
    run(["git", "-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD"], src)
    head = run(["git", "rev-parse", "HEAD"], src)
    if head != pin["commit"]:
        die("fetched HEAD %s is not the pinned commit %s" % (head, pin["commit"]))
    return src


def assemble(src, out):
    pkg = os.path.join(out, "mtkclient")
    if not os.path.isfile(os.path.join(src, "mtkclient", "Library", "DA", "mtk_da_handler.py")):
        die("%s does not look like an mtkclient source tree" % src)
    shutil.copytree(os.path.join(src, "mtkclient"), pkg, ignore=IGNORE)
    for f in TOP_FILES:
        shutil.copy2(os.path.join(src, f), os.path.join(pkg, f))
    shutil.copytree(os.path.join(src, "Tools"), os.path.join(pkg, "Tools"), ignore=IGNORE)
    lic = os.path.join(src, "LICENSE")
    if os.path.exists(lic):
        shutil.copy2(lic, os.path.join(out, "LICENSE.mtkclient"))
    return pkg


def patch(pkg):
    lib = os.path.join(pkg, "Library")
    dah = os.path.join(lib, "DA", "mtk_da_handler.py")
    edit(dah, BYPASS_OLD, BYPASS_NEW, "replace")                                        # patch 1
    shutil.copy2(os.path.join(HERE, "patches", "clip_ext.py"), os.path.join(lib, "clip_ext.py"))
    shutil.copy2(os.path.join(REPO, "lib", "kitlib", "seccfg_v4.py"), os.path.join(lib, "clip_seccfg_v4.py"))
    edit(os.path.join(pkg, "mtk.py"), MTK_ANCHOR, MTK_ADD, "after")                      # patch 2
    edit(dah, DAH_ANCHOR, DAH_ADD, "after")
    edit(dah, SEC_ANCHOR, SEC_NEW, "replace")


def check_patched(pkg, pin):
    got = {rel: sha_file(os.path.join(pkg, rel)) for rel in CHANGED}
    bad = [rel for rel in CHANGED if got[rel] != pin["patched_sha256"][rel]]
    return got, bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", help="existing checkout/extract of the pinned commit (default: git fetch it)")
    ap.add_argument("--dst", default=DEFAULT_DST)
    ap.add_argument("--verify-only", action="store_true", help="only check an existing build")
    ap.add_argument("--print-base-hash", action="store_true", help="assemble, print the base tree hash, stop")
    a = ap.parse_args()
    pin = json.load(open(PIN_PATH))

    if a.verify_only:
        pkg = os.path.join(a.dst, "mtkclient")
        if not os.path.isfile(os.path.join(pkg, "mtk.py")):
            die("no build at %s; run without --verify-only" % a.dst)
        got, bad = check_patched(pkg, pin)
        man = json.load(open(os.path.join(a.dst, "KIT_MTKCLIENT_MANIFEST.json")))
        tree, n = tree_sha256(pkg)
        if bad or tree != man.get("patched_tree_sha256"):
            die("build at %s differs from its manifest/PIN: %s" % (a.dst, bad or "tree hash"))
        print("OK %s: pinned %s %s, patched files match the proven lab build, tree %s (%d files)"
              % (a.dst, pin["tag"], pin["commit"][:12], tree[:16], n))
        return

    work = tempfile.mkdtemp(prefix="kit-mtkclient-")
    try:
        src = os.path.abspath(a.src) if a.src else fetch(pin, work)
        if a.src and os.path.isdir(os.path.join(src, ".git")):
            head = run(["git", "rev-parse", "HEAD"], src)
            if head != pin["commit"]:
                die("--src HEAD %s is not the pinned commit %s" % (head, pin["commit"]))
        stage = os.path.join(work, "build")
        pkg = assemble(src, stage)
        base, n = tree_sha256(pkg)
        if a.print_base_hash:
            print(base, n)
            return
        if base != pin["base_tree_sha256"]:
            die("assembled upstream tree hashes to %s, PIN says %s: not the pinned source"
                % (base, pin["base_tree_sha256"]))
        print("upstream tree OK (%d files, %s)" % (n, base[:16]))
        patch(pkg)
        got, bad = check_patched(pkg, pin)
        if bad:
            die("patched files differ from the proven lab build: %s" % ", ".join(bad))
        tree, n2 = tree_sha256(pkg)
        man = {"built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "upstream": pin["upstream"],
               "tag": pin["tag"], "commit": pin["commit"], "base_tree_sha256": base,
               "patched_tree_sha256": tree, "files": n2, "patched_files": got,
               "patches": ["MTK_FORCE_BYPASS gate (mtk_da_handler.py)",
                           "Clip extensions: da expectunit|seccfgclean|wslice|checkpart|reboot",
                           "stock 'da seccfg unlock' blocked (exit 6)"]}
        with open(os.path.join(stage, "KIT_MTKCLIENT_MANIFEST.json"), "w") as f:
            json.dump(man, f, indent=1, sort_keys=True)
            f.write("\n")
        dst = os.path.abspath(a.dst)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = dst + ".new"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(stage, tmp)
        shutil.rmtree(dst, ignore_errors=True)
        os.replace(tmp, dst)
        print("built %s: %s %s + 2 patches; the 4 changed files equal the proven lab build" % (
            dst, pin["tag"], pin["commit"][:12]))
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
