"""Write/read planning and the resumable per-op state file.

A plan is an ordered list of ops (dicts). Write ops ('wslice') carry the SHA-256 of exactly the
bytes to write; the device-side command refuses if the source no longer matches, and appends a
journal line after its in-session readback compare. state.json records which ops are verified, so a
dropped session resumes at the first unverified op. A changed plan (new images) resets the state.
"""
import hashlib
import json
import os

from .common import MiB, append_jsonl, now_iso, read_json, read_jsonl, write_json_atomic
from .sparse import open_image

ZERO_SHA = {}


def zero_sha(n):
    if n not in ZERO_SHA:
        h = hashlib.sha256()
        left = n
        chunk = bytes(min(n, 8 * MiB))
        while left:
            k = min(left, len(chunk))
            h.update(chunk[:k])
            left -= k
        ZERO_SHA[n] = h.hexdigest()
    return ZERO_SHA[n]


def _round512(n):
    return (n + 511) // 512 * 512


def _intersects(a, n, ranges):
    return any(a < r0 + rn and r0 < a + n for r0, rn in ranges)


def plan_image(part, part_size, src_path, slice_bytes, tag, coverage=None, metadata_last=False):
    """Slice SRC (raw image) into wslice ops for PART. coverage: [(off,len)] of bytes that matter
    (None = whole image). metadata_last: write the first slice (LP metadata of super) last."""
    img = open_image(src_path)
    if img.kind != "raw":
        raise ValueError("%s is sparse; materialise it to raw first" % src_path)
    size = img.size
    if _round512(size) > part_size:
        raise ValueError("%s (0x%x) does not fit %s (0x%x)" % (src_path, size, part, part_size))
    ops = []
    off, idx = 0, 0
    while off < size:
        ln = min(slice_bytes, size - off)
        ln512 = _round512(ln)
        if coverage is None or _intersects(off, ln, coverage):
            data = img.read(off, ln512)
            ops.append({"kind": "wslice", "tag": "%s#%04d" % (tag, idx), "part": part,
                        "src": os.path.abspath(src_path), "src_off": off, "part_off": off,
                        "length": ln512, "sha256": hashlib.sha256(data).hexdigest()})
        off += ln
        idx += 1
    if metadata_last and ops and ops[0]["part_off"] == 0 and len(ops) > 1:
        ops = ops[1:] + ops[:1]
    return ops, size


def plan_wipe(part, part_size, nbytes, tag):
    n = min(_round512(nbytes), part_size)
    return {"kind": "wslice", "tag": tag, "part": part, "src": "@zero", "src_off": 0, "part_off": 0,
            "length": n, "sha256": zero_sha(n)}


def plan_id(ops):
    keys = [(o["tag"], o.get("part"), o.get("part_off"), o.get("length"), o.get("sha256"), o.get("kind"))
            for o in ops]
    return hashlib.sha256(json.dumps(keys).encode()).hexdigest()[:16]


class OpState:
    def __init__(self, path, ops, max_fails=3):
        self.path, self.ops, self.max_fails = path, ops, max_fails
        self.id = plan_id(ops)
        st = read_json(path, None)
        self.fresh = not (st and st.get("plan_id") == self.id)
        if not self.fresh:
            self.st = st
        else:
            self.st = {"plan_id": self.id, "created": now_iso(), "ops": {}, "attempts": []}
            if st:
                self.st["previous_plan_id"] = st.get("plan_id")
        for o in ops:
            self.st["ops"].setdefault(o["tag"], {"status": "pending", "fails": 0})
        self.save()

    def save(self):
        write_json_atomic(self.path, self.st)

    def status(self, tag):
        return self.st["ops"][tag]["status"]

    def mark(self, tag, status, **kw):
        rec = self.st["ops"][tag]
        rec["status"] = status
        if status == "failed":
            rec["fails"] = rec.get("fails", 0) + 1
        rec.update(kw)
        rec["time"] = now_iso()

    def pending(self):
        return [o for o in self.ops if self.st["ops"][o["tag"]]["status"] != "ok"]

    def exhausted(self):
        return [t for t, r in self.st["ops"].items() if r.get("fails", 0) >= self.max_fails and r["status"] != "ok"]

    def merge_journal(self, journal):
        """Fold the device-side journal into the state. Only lines whose sha256 matches the plan
        count, so a journal from an older plan cannot mark anything verified."""
        want = {o["tag"]: o for o in self.ops}
        n_ok = 0
        for rec in read_jsonl(journal):
            o = want.get(rec.get("tag"))
            if o is None or rec.get("sha256") != o.get("sha256"):
                continue
            if rec.get("status") == "ok":
                if self.status(o["tag"]) != "ok":
                    n_ok += 1
                self.mark(o["tag"], "ok", verified_by="in-session readback sha256")
            elif rec.get("status") == "fail" and self.status(o["tag"]) != "ok":
                self.mark(o["tag"], "failed")
        return n_ok

    def add_attempt(self, rec):
        self.st["attempts"].append(rec)

    def progress(self):
        tot = sum(o.get("length", 0) for o in self.ops)
        done = sum(o.get("length", 0) for o in self.ops if self.status(o["tag"]) == "ok")
        return done, tot, sum(1 for o in self.ops if self.status(o["tag"]) == "ok"), len(self.ops)


def journal_reset(journal):
    if os.path.exists(journal):
        os.replace(journal, journal + ".old")


def append(journal, rec):
    append_jsonl(journal, rec)
