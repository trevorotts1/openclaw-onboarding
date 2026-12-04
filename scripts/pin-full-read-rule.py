#!/usr/bin/env python3
"""pin-full-read-rule.py -- keep the FULL-READ, NO-SKIP RULE first and last in AGENTS.md.

The rule (shared-utils/full-read-no-skip-rule.md) is pinned as the FIRST block
(<!-- FULL-READ-NO-SKIP TOP BEGIN/END -->) and the LAST block
(<!-- FULL-READ-NO-SKIP BOTTOM BEGIN/END -->) of every agent AGENTS.md. Other
writers append or prepend to AGENTS.md between rolls, so this runs after the
last writer of a roll and again on a keeper (launchd on Mac, command cron on
VPS). It is idempotent: a file already pinned is not touched (no write, no backup).

Python 3.9-safe, standard library only.

Usage:
  pin-full-read-rule.py --file PATH [--file PATH ...]
  pin-full-read-rule.py --all
  pin-full-read-rule.py --check [--file PATH ... | --all]   (read-only; exit 1 if unpinned)
  --rule PATH   rule body file (default: shared-utils/full-read-no-skip-rule.md or the
                copy next to this script)

Output: one line per file:  full-read-pin: PINNED|ALREADY|REFUSED|UNPINNED <path>
Exit: 0 ok / no-op, 1 only for --check with an unpinned file, 2 real failure (advisory).
"""
import argparse
import errno
import json
import os
import re
import sys
import tempfile

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

TOP_BEGIN = "<!-- FULL-READ-NO-SKIP TOP BEGIN -->"
TOP_END = "<!-- FULL-READ-NO-SKIP TOP END -->"
BOTTOM_BEGIN = "<!-- FULL-READ-NO-SKIP BOTTOM BEGIN -->"
BOTTOM_END = "<!-- FULL-READ-NO-SKIP BOTTOM END -->"

BLOCK_RE = re.compile(
    r"(?ms)^<!-- FULL-READ-NO-SKIP (TOP|BOTTOM) BEGIN -->[ \t]*\n.*?"
    r"^<!-- FULL-READ-NO-SKIP \1 END -->[ \t]*(?:\n|\Z)"
)
ORPHAN_RE = re.compile(r"(?m)^<!-- FULL-READ-NO-SKIP (?:TOP|BOTTOM) (?:BEGIN|END) -->[ \t]*(?:\n|\Z)")

SKIP_DIRS = {"node_modules", "skills", "departments-archive", ".git"}
WARN_BYTES = 380000


def default_rule_path():
    here = os.path.dirname(os.path.realpath(__file__))
    for cand in (
        os.path.join(here, "full-read-no-skip-rule.md"),
        os.path.join(here, "..", "shared-utils", "full-read-no-skip-rule.md"),
    ):
        if os.path.isfile(cand):
            return cand
    return os.path.join(here, "..", "shared-utils", "full-read-no-skip-rule.md")


def load_body(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    return raw.decode("utf-8", "surrogateescape").strip("\n") + "\n"


def blocks(body):
    top = TOP_BEGIN + "\n" + body + TOP_END + "\n"
    bottom = BOTTOM_BEGIN + "\n" + body + BOTTOM_END + "\n"
    return top, bottom


def pinned_text(text, body):
    """Return text with the rule pinned first and last (pure function)."""
    top, bottom = blocks(body)
    rest = BLOCK_RE.sub("", text)
    if ORPHAN_RE.search(rest):
        rest = ORPHAN_RE.sub("", rest)
        # H2 repair: an unmarked exact copy left next to a swallowed marker.
        while body in rest:
            rest = rest.replace(body, "", 1)
    rest = rest.strip("\n")
    if rest:
        return top + "\n" + rest + "\n\n" + bottom
    return top + "\n" + bottom


def oc_root():
    env = os.environ.get("OC_ROOT")
    if env:
        return env
    if os.path.isdir("/data/.openclaw"):
        return "/data/.openclaw"
    return os.path.join(os.path.expanduser("~"), ".openclaw")


def _skipped(path):
    parts = path.split(os.sep)
    base = os.path.basename(path)
    if ".bak" in base or base.endswith("~"):
        return True
    for p in parts[:-1]:
        if p in SKIP_DIRS or (p.startswith(".") and p not in (".", "..", ".openclaw")):
            return True
    for i, p in enumerate(parts[:-2]):
        if p == "workflows" and "agents" in parts[i + 1:-1]:
            return True
    return False


def discover(root):
    found = []

    def add(p):
        if os.path.isfile(p) and not _skipped(p):
            found.append(p)

    add(os.path.join(root, "AGENTS.md"))
    wss = []
    try:
        with open(os.path.join(root, "openclaw.json"), "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
        agents = cfg.get("agents", {}) if isinstance(cfg, dict) else {}
        d = agents.get("defaults", {})
        if isinstance(d, dict) and d.get("workspace"):
            wss.append(d["workspace"])
        lst = agents.get("list", [])
        if isinstance(lst, list):
            wss += [a["workspace"] for a in lst if isinstance(a, dict) and a.get("workspace")]
        ent = agents.get("entries", {})
        if isinstance(ent, dict):
            wss += [a["workspace"] for a in ent.values() if isinstance(a, dict) and a.get("workspace")]
    except (OSError, ValueError):
        pass
    for ws in wss:
        ws = os.path.expanduser(str(ws))
        add(os.path.join(ws, "AGENTS.md"))
        dep = os.path.join(ws, "departments")
        if os.path.isdir(dep):
            for n in sorted(os.listdir(dep)):
                add(os.path.join(dep, n, "AGENTS.md"))
    for base in (os.path.join(root, "workspaces"),):
        if os.path.isdir(base):
            for dp, dns, fns in os.walk(base):
                dns[:] = [x for x in dns if x not in SKIP_DIRS and not x.startswith(".")]
                if "AGENTS.md" in fns:
                    add(os.path.join(dp, "AGENTS.md"))
    ag = os.path.join(root, "agents")
    if os.path.isdir(ag):
        for n in sorted(os.listdir(ag)):
            add(os.path.join(ag, n, "AGENTS.md"))
    seen, out = set(), []
    for p in found:
        rp = os.path.realpath(p)
        if rp not in seen:
            seen.add(rp)
            out.append(p)
    return out


class _Lock(object):
    def __init__(self, root):
        self.fh = None
        self.path = os.path.join(root, "state", ".full-read-pin.lock")

    def __enter__(self):
        if fcntl is None:
            return self
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self.fh = open(self.path, "a")
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        except OSError:
            self.fh = None
        return self

    def __exit__(self, *a):
        if self.fh:
            try:
                fcntl.flock(self.fh, fcntl.LOCK_UN)
                self.fh.close()
            except OSError:
                pass


def _write(real, data, st):
    d = os.path.dirname(real)
    try:
        fd, tmp = tempfile.mkstemp(prefix=".agents-pin.", dir=d)
    except OSError as exc:
        return _inplace(real, data, exc)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, st.st_mode & 0o7777)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            try:
                os.chown(tmp, st.st_uid, st.st_gid)
            except OSError:
                pass
        try:
            os.replace(tmp, real)
        except OSError as exc:
            if exc.errno in (errno.EXDEV, errno.EBUSY, errno.EPERM, errno.EACCES):
                os.unlink(tmp)
                return _inplace(real, data, exc)
            raise
        return None
    except Exception as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return exc


def _inplace(real, data, why):
    try:
        with open(real, "r+b") as fh:
            fh.seek(0)
            fh.write(data)
            fh.truncate()
            fh.flush()
            os.fsync(fh.fileno())
        return None
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM):
            print("PERMISSION BLOCK: cannot write %s (owned by another user?): %s" % (real, exc),
                  file=sys.stderr)
        return exc


def process(path, body, check, root):
    real = os.path.realpath(path)
    try:
        with open(real, "rb") as fh:
            raw = fh.read()
        st = os.stat(real)
    except OSError as exc:
        print("full-read-pin: REFUSED %s (cannot read: %s)" % (path, exc))
        return "REFUSED"
    text = raw.decode("utf-8", "surrogateescape")
    new = pinned_text(text, body)
    if new == text:
        if not check:
            print("full-read-pin: ALREADY %s" % path)
        return "ALREADY"
    if check:
        print("full-read-pin: UNPINNED %s" % path)
        return "UNPINNED"
    data = new.encode("utf-8", "surrogateescape")
    if len(data) < len(raw) - 4 * len(body.encode("utf-8", "surrogateescape")) - 2048:
        print("full-read-pin: REFUSED %s (new size %d would shrink old %d too far)" % (path, len(data), len(raw)))
        return "REFUSED"
    err = None
    for _ in range(3):
        with _Lock(root):
            st2 = os.stat(real)
            if (st2.st_mtime_ns, st2.st_size) != (st.st_mtime_ns, st.st_size):
                with open(real, "rb") as fh:
                    raw = fh.read()
                st = st2
                data = pinned_text(raw.decode("utf-8", "surrogateescape"), body).encode("utf-8", "surrogateescape")
                continue
            err = _write(real, data, st)
            break
    else:
        err = RuntimeError("file kept changing during pin")
    if err is not None:
        print("full-read-pin: REFUSED %s (%s)" % (path, err))
        return "REFUSED"
    try:
        with open(real, "rb") as fh:
            ok = fh.read() == data
    except OSError:
        ok = False
    if not ok:
        print("full-read-pin: REFUSED %s (read-back mismatch)" % path)
        return "REFUSED"
    if os.path.islink(path) is False and os.path.realpath(path) != real:
        print("full-read-pin: REFUSED %s (link changed)" % path)
        return "REFUSED"
    if len(data) > WARN_BYTES:
        print("full-read-pin: WARN %s is %d bytes; boxes truncate core files near 400000 characters, the BOTTOM copy may be cut off" % (path, len(data)))
    print("full-read-pin: PINNED %s" % path)
    return "PINNED"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--list", action="store_true", help="print the real paths --all would pin (used for launchd WatchPaths)")
    ap.add_argument("--rule", default=None)
    a = ap.parse_args(argv)
    if a.list:
        for t in discover(oc_root()):
            print(os.path.realpath(t))
        return 0
    try:
        body = load_body(a.rule or default_rule_path())
    except OSError as exc:
        print("full-read-pin: cannot read rule file: %s" % exc, file=sys.stderr)
        return 2
    root = oc_root()
    targets = list(a.file)
    if a.all:
        targets += discover(root)
    seen, uniq = set(), []
    for t in targets:
        rp = os.path.realpath(t)
        if rp not in seen:
            seen.add(rp)
            uniq.append(t)
    if not uniq:
        print("full-read-pin: no AGENTS.md files found under %s (nothing to do)" % root)
        # --check with zero files is NOT a pass: nothing was judged (rc 3).
        return 3 if a.check else 0
    results = [process(t, body, a.check, root) for t in uniq]
    if a.check:
        return 1 if "UNPINNED" in results or "REFUSED" in results else 0
    return 2 if "REFUSED" in results else 0


if __name__ == "__main__":
    sys.exit(main())
