"""Per-unit directory: ~/clip_units/<unitid>/ (mode 0700). Never inside a git tree."""
import os

from .common import UNITS_ROOT, StageError, makedirs_private, now_iso, read_json, write_json_atomic

LAST = os.path.join(UNITS_ROOT, ".last_unit")


class Unit:
    def __init__(self, uid, root=None):
        self.id = uid
        self.root = root or UNITS_ROOT
        self.dir = os.path.join(self.root, uid)

    def p(self, *a):
        return os.path.join(self.dir, *a)

    @property
    def backup(self):
        return self.p("backup")

    @property
    def artifacts(self):
        return self.p("artifacts")

    def ensure(self):
        makedirs_private(self.root)
        for d in ("", "backup", "work", "sessions", "logs", "identify", "preloader"):
            makedirs_private(self.p(d) if d else self.dir)
        return self

    def info(self):
        return read_json(self.p("unit.json"), {}) or {}

    def update_info(self, **kw):
        j = self.info()
        j.update(kw)
        j["unit_id"] = self.id
        write_json_atomic(self.p("unit.json"), j)

    def stages(self):
        return read_json(self.p("stages.json"), {}) or {}

    def stage_done(self, name, **kw):
        s = self.stages()
        s[name] = dict(kw, done=now_iso())
        write_json_atomic(self.p("stages.json"), s)

    def is_done(self, name):
        return name in self.stages()

    def preloader(self, default):
        pl = self.info().get("preloader")
        return pl if pl and os.path.exists(pl) else default

    def remember(self):
        makedirs_private(self.root)
        with open(LAST if self.root == UNITS_ROOT else os.path.join(self.root, ".last_unit"), "w") as f:
            f.write(self.id + "\n")


def resolve(uid=None, root=None):
    root = root or UNITS_ROOT
    if uid:
        u = Unit(uid, root)
        if not os.path.isdir(u.dir):
            raise StageError("unknown unit %s (no %s). Run 'identify' first." % (uid, u.dir))
        return u
    last = os.path.join(root, ".last_unit")
    if os.path.exists(last):
        uid = open(last).read().strip()
        if uid and os.path.isdir(os.path.join(root, uid)):
            return Unit(uid, root)
    units = [d for d in (os.listdir(root) if os.path.isdir(root) else []) if d.startswith("k1352-")]
    if len(units) == 1:
        return Unit(units[0], root)
    raise StageError("no unit selected. Run 'identify' first, or pass --unit <id> (known: %s)."
                     % (", ".join(sorted(units)) or "none"))
