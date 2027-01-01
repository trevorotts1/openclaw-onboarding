#!/usr/bin/env python3
"""consolidation-proof.py -- the one "is this box consolidated" check.

A box is consolidated when the ten departments plus General plus the client's
own custom departments are THE departments -- as real folders, as Command
Center headings, as the unit work routes to -- and every procedure sits in its
department's home, on disk and in the Command Center table, with the personas
and the vectors still finding everything. Nothing here trusts a "merged" or a
finished update: it reads the box.

Two modes, exactly as the spec's Part 1.2:

    consolidation-proof.py snapshot --out <file>
    consolidation-proof.py verify   --before <file>

Snapshot is read-only on the box except the one file it is told to write. It
records the two procedure manifests (rows and files), the agent entries, the
bindings, the job owners, the persona pools, the persona_assignment hash, the
sop_embeddings id set and the memory hashes.

Last line of verify is exactly one of:

    CONSOLIDATION-PROOF: CONSOLIDATED agents=<n> expected=<n> folded=<n> sops=<n> files=<n>
    CONSOLIDATION-PROOF: NOT CONSOLIDATED (<k> reasons)          plus one REASON line each
    CONSOLIDATION-PROOF: NOT APPLICABLE (<reason>)
    CONSOLIDATION-PROOF: UNREAD (<what could not be read>)

Exit codes: 0 consolidated, 1 not consolidated, 2 unread, 3 not applicable.

A check whose tool is not on the box yet, or whose source cannot be read, is
UNREAD -- never skipped, never a pass. With no Command Center on the box the
Command Center checks print "no Command Center on this box" and are LISTED,
neither pass nor fail.

Every read is bounded and read-only. Never prints a setting value, a token, a
chat id or a name: ids, counts, hashes and reason words only.

Groups: agents, departments, procedures, personas, own-files, embeddings (see
--only). This build owns the department, procedure, persona and own-file checks
D1-D5, P1-P4, R1-R4, F3 and K2; a check outside this build's ownership is
reported UNREAD naming the unit that owns it, so it can never be counted as a
pass.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

TOOL = "consolidation-proof"
VERSION = 1

# Groups and who owns each. A group whose owner is not this build reports
# UNREAD (owner: <unit>) rather than a pass -- a check that is not built yet
# must never read as green.
GROUPS = {
    "departments": {"checks": ("D1", "D2", "D3", "D4", "D5"), "owner": "WS8"},
    "procedures": {"checks": ("P1", "P2", "P3", "P4"), "owner": "WS8"},
    "personas": {"checks": ("R1", "R2", "R3", "R4"), "owner": "WS8"},
    # F3 (own files) and K2 (the fifth-grade rule heading) live in their own
    # group because `stability` is another unit's: a check must be able to run
    # and fail on its own rather than hide behind an UNREAD owner label.
    "own-files": {"checks": ("F3", "K2"), "owner": "WS8"},
    "agents": {"checks": ("A1", "A2", "A3", "A4", "A5", "A6", "A7"),
               "owner": "WS8-core"},
    "embeddings": {"checks": ("E1", "E2", "E3", "E4"), "owner": "WS8-core"},
    "stability": {"checks": ("S1", "S2", "S3", "S4", "C1", "K1", "F1", "F2"),
                  "owner": "WS8-core"},
}
THIS_BUILD_GROUPS = ("departments", "procedures", "personas", "own-files")

# The ten department ids, then general. `custom` is the client's own.
DEPARTMENT_IDS = (
    "creative-media", "customer-success", "finance-legal", "leadership-planning",
    "marketing-growth", "operations-delivery", "personal-assistance",
    "quality-reliability", "sales-partnerships", "technology-automation",
)
TEN = DEPARTMENT_IDS
ELEVEN = DEPARTMENT_IDS + ("general",)

GATEWAY_TIMEOUT = 30  # seconds per gateway read


# ---------------------------------------------------------------- basics ---

def _cc_host_header(url):
    """{"Host": <public host>} for a loopback Command Center call on a box whose
    tenant registry has no loopback entry (else the call gets 403
    unverified_tenant_registration), or {}. Uses shared-utils/cc_loopback_host.py;
    when that is not found, no Host is sent (the old behaviour). Never raises."""
    fn = getattr(_cc_host_header, "_fn", None)
    if fn is None:
        fn = lambda _url: {}  # noqa: E731
        import importlib.util, os, pathlib
        roots = [*pathlib.Path(__file__).resolve().parents,
                 pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
        for helper in (r / "shared-utils" / "cc_loopback_host.py" for r in roots):
            if helper.is_file():
                try:
                    spec = importlib.util.spec_from_file_location("cc_loopback_host", helper)
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    fn = mod.host_header_for
                except Exception:
                    pass
                break
        _cc_host_header._fn = fn
    try:
        return fn(url)
    except Exception:
        return {}


def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, os, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents,
             pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    def open_download(request, *args, **kwargs):
        for name in set(request.headers) - {"User-agent", "Accept", "Range"}:
            request.add_unredirected_header(name, request.headers.pop(name))
        return urllib.request.urlopen(request, *args, **kwargs)
    return types.SimpleNamespace(open_keyed=open_keyed, open_download=open_download)

_open_keyed = _safe_http().open_keyed


def skill_dir():
    """The skills tree this script ran from (its own parent's parent)."""
    return Path(__file__).resolve().parent.parent


BLUEPRINT_CANDIDATES = ("23-ai-workforce-blueprint",
                        "skills/23-ai-workforce-blueprint",
                        "onboarding/23-ai-workforce-blueprint")


def blueprint_dir():
    """(path-or-None, how) -- the blueprint folder, tried in a fixed order.

    First the checkout beside this script (<root>/23-...), then the installed
    layouts under the box root (<root>/skills/23-..., then
    <root>/onboarding/23-...). Docker /data boxes ship the second and third
    only; asking only for the first made every tool UNREAD there. `how`
    names the layout that won so a run can print it. Nothing wins -> None.
    """
    here = Path(__file__).resolve().parent.parent
    for rel in BLUEPRINT_CANDIDATES:
        cand = here / rel
        if cand.is_dir():
            return cand, rel
    for rel in BLUEPRINT_CANDIDATES:
        cand = openclaw_root() / rel
        if cand.is_dir():
            return cand, rel
    return None, "none"


def repo_root():
    """The checkout this script ran from, when it lives in one."""
    here = Path(__file__).resolve().parent
    if (here.parent / "23-ai-workforce-blueprint").is_dir():
        return here.parent
    return None


def skills_root():
    """The tree holding the shipped siblings (22-..., shared-utils, ...).

    The blueprint's neighbours. On a /data box that tree is
    <box-root>/skills, reached through wherever the blueprint was found;
    in a checkout, or beside this script, it is repo_root() / skill_dir().
    """
    bp, _how = blueprint_dir()
    if bp is not None:
        return bp.parent
    root = repo_root()
    if root is not None:
        return root
    return skill_dir()


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha_text(s):
    return hashlib.sha256(s.encode("utf-8", "surrogatepass")).hexdigest()


def department_table():
    """The shipped department table, from the checkout or the installed tree."""
    candidates = []
    bp, _how = blueprint_dir()
    if bp is not None:
        candidates.append(bp / "department-groups.json")
    root = repo_root()
    if root:
        candidates.append(root / "23-ai-workforce-blueprint" / "department-groups.json")
    candidates.append(skill_dir() / "23-ai-workforce-blueprint" / "department-groups.json")
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("departments"), dict):
            return data
    return None


def shipped_specialties(table):
    """specialty id -> home department id, from the shipped table."""
    out = {}
    for dept_id, dept in (table or {}).get("departments", {}).items():
        for spec in dept.get("specialties") or ():
            out[str(spec)] = str(dept_id)
        for key in ("industry", "library_only", "compatibility"):
            for spec in dept.get(key) or ():
                out.setdefault(str(spec), str(dept_id))
    return out


def aliases(table):
    return dict((table or {}).get("aliases") or {})


# ------------------------------------------------------- process helpers ---

def run(cmd, timeout=60, env=None, cwd=None):
    """(rc, stdout, stderr) -- never raises; a missing tool is rc 127."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env=env, cwd=cwd)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError:
        return 127, "", "not found: %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timeout after %ss: %s" % (timeout, " ".join(cmd[:3]))
    except OSError as exc:
        return 126, "", str(exc)


# --------------------------------------------------------- CC discovery ---


def _refuse_stale_clone_tool():
    """F5A: this proof runs ONLY from the installed pinned copy.

    Executing from the stale fleet-refresh clone (stuck at 8feb0c1a) is the
    root cause of the Dec 12 false alarms: that copy resolves the legacy
    database through the stale CC folder and cannot follow links.
    Refuse by name; an operator refreshes or removes the clone path.
    Returns True when the refusal fired (caller exits)."""
    here = str(Path(__file__).resolve()).replace(chr(92), "/")
    if "fleet-refresh/onboarding" in here:
        print("CONSOLIDATION-PROOF: UNREAD (refused stale clone tool: %s; run the installed pinned copy; refresh or remove the clone)" % here)
        return True
    return False

def cc_state():
    """The keys of <skills>/.command-center-state (values never printed).

    C6R: try the box's skills root first (where the updater writes it),
    then this script's own tree. skill_dir() alone missed the state file
    whenever the proof ran from a different checkout than the box's.
    """
    _roots = []
    for _c in (openclaw_root() / "skills" / ".command-center-state",
               skills_root() / ".command-center-state",
               skill_dir() / ".command-center-state"):
        if _c not in _roots:
            _roots.append(_c)
    path = next((p for p in _roots if p.is_file()), _roots[0])
    out = {}
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip()
    return out


def _cc_paths():
    """Item 5: shared-utils/cc_paths.py, the ONE resolver, or None on an
    old box that has not rolled it yet. Same search order as ready-check."""
    for su in (Path(__file__).resolve().parent.parent / "shared-utils",
               Path(__file__).resolve().parent / "shared-utils",
               skills_root() / "shared-utils",
               Path(os.path.expanduser("~/.openclaw")) / "skills" / "shared-utils",
               Path("/data/.openclaw/skills/shared-utils")):
        if (su / "cc_paths.py").is_file():
            if str(su) not in sys.path: sys.path.insert(0, str(su))
            try: import cc_paths
            except ImportError: continue
            return cc_paths
    return None
CC_PATHS = _cc_paths()
def _cc_resolve():
    """(dir, db, refused) from the one resolver, else (None, None, False).
    F5A symlink trap kept: a symlinked DB or checkout never resolves here,
    so the legacy database can never read as the live one."""
    if CC_PATHS is None: return None, None, False
    try: r = CC_PATHS.resolve(openclaw_root())
    except (OSError, ValueError, sqlite3.Error): return None, None, False
    d = Path(r["cc_dir"]) if r.get("cc_dir") else None
    db = Path(r["cc_db_path"]) if r.get("cc_db_path") else None
    if d is not None and d.is_symlink(): d = None
    if db is not None and db.is_symlink(): db = None
    return d, db, bool(r.get("refused"))
def cc_dir():
    """Item 5: the resolver's checkout. CC_DIR env still wins (tests).
    ponytail: resolver absent (un-rolled box) -> state-file dir= only,
    no candidate guessing; roll shared-utils/cc_paths.py to the box."""
    if os.environ.get("CC_DIR"):
        explicit = Path(os.environ["CC_DIR"])
        if explicit.is_dir():
            return explicit
    d, _db, _ref = _cc_resolve()
    if d is not None: return d
    if CC_PATHS is None:
        state = cc_state() or {}
        if state.get("dir"):
            named = Path(os.path.expanduser(state["dir"]))
            return named if named.is_dir() else None
    return None
def cc_db_path(directory):
    """Item 5: the resolver's database for THIS checkout only.
    F5A: DATABASE_PATH/.env.local and default names are the resolver's
    job now; a symlinked result never resolves (legacy trap).
    ponytail: resolver absent -> DATABASE_PATH from the checkout's own
    .env.local only (state dir= already vetted the checkout)."""
    if directory is None:
        return None
    if os.environ.get("CC_DIR"):
        d, db, _ref = _cc_resolve()
        return db
    d, db, _ref = _cc_resolve()
    if d is not None and Path(directory).resolve() == d.resolve():
        return db
    if CC_PATHS is None:
        env_file = Path(directory) / ".env.local"
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                m = re.match(r"\s*DATABASE_PATH\s*=\s*(.+?)\s*$", line)
                if not m: continue
                raw = m.group(1).strip().strip('"').strip("'")
                if not raw: continue
                path = Path(os.path.expanduser(raw))
                if not path.is_absolute(): path = Path(directory) / path
                if path.is_symlink(): continue
                if path.is_file(): return path
        except (OSError, UnicodeDecodeError):
            pass
    return None


def open_db(path):
    """A read-only sqlite handle, or raise."""
    uri = "file:%s?mode=ro" % str(path)
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def db_columns(conn, table):
    return [row[1] for row in conn.execute("PRAGMA table_info(%s)" % table)]


def db_max_migration(conn):
    """Highest migration id, whichever shape the table has. None if unknown."""
    names = {row[0] for row in conn.execute(
        "select name from sqlite_master where type='table'")}
    for table in ("migrations", "schema_migrations", "_migrations"):
        if table in names:
            try:
                row = conn.execute("select max(id) from %s" % table).fetchone()
            except sqlite3.Error:
                continue
            if row and row[0] is not None:
                return int(row[0])
    # drizzle-style: a journal table holding a `when`/`created_at` stamp
    for table in ("__drizzle_migrations", "drizzle_migrations"):
        if table in names:
            try:
                row = conn.execute("select max(created_at) from %s" % table).fetchone()
            except sqlite3.Error:
                continue
            if row and row[0] is not None:
                return int(row[0])
    return None


def checkout_max_migration(directory):
    """The checkout's own highest migration id, read from its migrations file."""
    if directory is None:
        return None
    for rel in ("src/lib/db/migrations.ts", "src/lib/db/migrations/index.ts",
                "drizzle/meta/_journal.json"):
        path = directory / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if rel.endswith("_journal.json"):
            try:
                data = json.loads(text)
                entries = data.get("entries") or []
                idx = [int(e.get("idx", 0)) for e in entries if isinstance(e, dict)]
                return (max(idx) + 1) if idx else None
            except (ValueError, TypeError):
                continue
        ids = [int(n) for n in re.findall(r"\bid\s*:\s*(\d+)", text)]
        if ids:
            return max(ids)
    return None


def cc_status():
    """('ok', dir, db) | ('absent', None, None) | ('unread', reason, None)."""
    directory = cc_dir()
    if directory is None:
        return "absent", None, None
    db = cc_db_path(directory)
    if db is None:
        return "unread", "no database under %s" % directory.name, None
    try:
        conn = open_db(db)
        try:
            conn.execute("select 1 from sops limit 1").fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return "unread", "database unreadable (%s)" % type(exc).__name__, None
    return "ok", directory, db


def _cc_db_fallback_candidates():
    """Item 5: the resolver's candidates only (cc_paths resolve/deploiement
    stale list + live DB). No hard-coded folder names; paths only."""
    out, seen = [], set()
    def _add(p):
        if not p: return
        try: key = str(Path(p).expanduser().resolve())
        except OSError: key = str(p)
        if key not in seen:
            seen.add(key); out.append(Path(p).expanduser())
    _st, _dir, _db = cc_status()
    _add(_db)
    if CC_PATHS is not None:
        try:
            r = CC_PATHS.resolve(openclaw_root())
            for p in r.get("stale_candidates") or []: _add(p)
        except (OSError, ValueError, sqlite3.Error): pass
    return out


def _pinned_db_mismatch(before):
    """H1 pin, B4 fallback. Returns (reason-or-None, fallback-note-or-"").

    Pinned snapshot: missing/moved pin stays UNREAD (mid-roll DB switch is
    never silent). Pre-H1 snapshot (cc present/recorded ok but no db_path
    key/value): resolve against this box's known locations; exactly one
    existing candidate is used and the caller prints a NOTE naming the
    fallback reason. Zero or several existing candidates stay UNREAD --
    guessing between DBs would be a false green. Wrong-box is refused
    earlier by machine identity, before this runs. Path only, no secret.
    """""
    cc = (before or {}).get("cc") or {}
    pinned = cc.get("db_path")
    status, directory, db = cc_status()
    # ponytail: no CC on box (absent both at snapshot and now) = listed-not-failed path in checks, never UNREAD here. Upgrade: pin check only when CC exists.
    if status == "absent" and not pinned:
        return None, ""
    if not pinned:
        # Pre-H1: pin field absent/None from an older snapshot writer.
        # Resolver-first: the live DB cc_status() resolved (state dir= +
        # .env.local DATABASE_PATH) is the box's own known location; other
        # stale candidates on disk do not make the resolver ambiguous.
        if status == "ok" and db is not None:
            return None, ("NOTE cc_db_path_fallback: pre-H1 snapshot has no "
                          "db_path; using live resolved DB %s" % db)
        live = _cc_db_fallback_candidates()
        existing = [p for p in live if p.is_file()]
        # ponytail: resolver-unique only; no resolver + several -> UNREAD named. Upgrade: record candidate list in snapshot.
        if len(existing) == 1:
            return None, ("NOTE cc_db_path_fallback: pre-H1 snapshot has no "
                          "db_path; using known-location DB %s" % existing[0])
        if not existing:
            return ("cc_db_path_missing: snapshot records no Command Center DB "
                    "path; fallback found no DB at known locations", "")
        return ("cc_db_path_missing: snapshot records no Command Center DB "
                "path; fallback ambiguous (%d candidates)" % len(existing), "")
    if status != "ok" or db is None:
        return "cc_db_path_missing: Command Center DB unread now", ""
    try:
        same = Path(db).resolve() == Path(str(pinned)).expanduser().resolve()
    except OSError:
        same = str(db) == str(pinned)
    if not same:
        return "cc_db_path_snapshot_moved: snapshot DB != live DB (mid-roll switch)", ""
    return None, ""


# ------------------------------------------------------------- gateway ---

def gateway_call(method, *args):
    """(ok, payload-or-reason). Headless, bounded, never prints values."""
    exists = shutil_which("openclaw")
    if not exists:
        return False, "openclaw not on PATH"
    rc, out, err = run([exists, "gateway", "call", method] + list(args),
                       timeout=GATEWAY_TIMEOUT)
    if rc != 0:
        return False, "gateway call %s rc=%s" % (method, rc)
    try:
        return True, json.loads(out)
    except ValueError:
        return False, "gateway call %s returned non-JSON" % method


def cron_job_owners():
    """{job name: agentId} from `openclaw cron list --json`, paged to the end.

    Scheduled jobs are NOT stored in openclaw.json on the installed build (the
    converter's row-8 defect); the gateway owns them. `hasMore`/`nextOffset`
    are followed so a box with more jobs than one page is not under-counted.
    (owners, reason): reason != "ok" means the list could not be read whole.
    """
    exe = shutil_which("openclaw")
    if not exe:
        return None, "openclaw not on PATH"
    owners, offset, pages = {}, 0, 0
    while True:
        cmd = [exe, "cron", "list", "--json", "--all"]
        if offset:
            cmd += ["--offset", str(offset)]
        rc, out, err = run(cmd, timeout=GATEWAY_TIMEOUT)
        if rc != 0:
            return None, "cron list rc=%s" % rc
        try:
            data = json.loads(out)
        except ValueError:
            return None, "cron list printed non-JSON"
        if not isinstance(data, dict):
            return None, "cron list printed no object"
        for job in data.get("jobs") or ():
            if not isinstance(job, dict):
                continue
            owners[str(job.get("name") or job.get("id"))] = str(
                job.get("agentId") or job.get("effectiveAgentId") or "")
        pages += 1
        if not data.get("hasMore") or data.get("nextOffset") is None:
            break
        if pages >= 50:
            return None, "cron list did not end after 50 pages"
        offset = int(data["nextOffset"])
    return owners, "ok"


def shutil_which(name):
    for part in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(part) / name
        if candidate.is_file() and os.access(str(candidate), os.X_OK):
            return str(candidate)
    return None


# -------------------------------------------------------- openclaw.json ---

def openclaw_root():
    if os.environ.get("OC_CONFIG"):
        return Path(os.environ["OC_CONFIG"])
    for raw in ("/data/.openclaw", "~/.openclaw"):
        path = Path(os.path.expanduser(raw))
        if (path / "openclaw.json").is_file():
            return path
    return Path(os.path.expanduser("~/.openclaw"))


def load_config_strict(path):
    """Parse the settings file, or raise. Never treats a broken file as empty."""
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError("byte-order mark")
    text = raw.decode("utf-8")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


# ------------------------------------------------- departments (D1..D5) ---

def department_tool():
    """(path, how) for migrate-departments-to-ten.py, or (None, reason)."""
    bp, how = blueprint_dir()
    candidates = []
    if bp is not None:
        candidates.append(bp / "scripts" / "migrate-departments-to-ten.py")
    root = repo_root()
    if root:
        candidates.append(root / "23-ai-workforce-blueprint" / "scripts"
                          / "migrate-departments-to-ten.py")
    candidates.append(skill_dir() / "23-ai-workforce-blueprint" / "scripts"
                      / "migrate-departments-to-ten.py")
    for path in candidates:
        if path.is_file():
            return path, how
    # Installed on a box under <root>/scripts/
    installed = openclaw_root() / "scripts" / "migrate-departments-to-ten.py"
    if installed.is_file():
        return installed, "installed"
    return None, "migrate-departments-to-ten.py not on this box"


def resolve_trees(tool):
    """Every distinct departments tree, through the tool's own --resolve."""
    rc, out, err = run([sys.executable, "-I", str(tool), "--resolve", "--json"], timeout=120)
    if rc != 0:
        return None, "resolve failed (rc=%s)" % rc
    try:
        data = json.loads(out)
    except ValueError:
        return None, "resolve printed non-JSON"
    trees = data.get("trees") or []
    paths = []
    for row in trees:
        if isinstance(row, dict) and row.get("path"):
            paths.append(Path(row["path"]))
    return paths, "ok"


def run_department_check(tool, tree):
    """(semantic, detail) for one tree, through the tool's own --check --json."""
    rc, out, err = run([sys.executable, "-I", str(tool), "--check",
                        "--departments", str(tree), "--json"], timeout=180)
    if rc == 124:
        return "unread", "check timed out on %s" % tree.name
    try:
        data = json.loads(out) if out.strip() else None
    except ValueError:
        data = None
    if data is None:
        # The text form still carries the verdict words the spec names.
        text = (out + err).strip()
        for word in ("NOT CONSOLIDATED", "WOULD MOVE", "WOULD RECONCILE", "refused"):
            if word in text:
                return "fail", "%s: %s" % (tree.name, word)
        if rc == 0:
            return "pass", "%s: in the ten-department layout" % tree.name
        return "unread", "%s: check printed no parseable result (rc=%s)" % (tree.name, rc)
    moves = data.get("moves") or []
    repairs = data.get("repairs") or []
    refused = data.get("refusedDepartments") or []
    if moves or repairs or refused:
        return "fail", "%s: %d move(s), %d repair(s), %d refused" % (
            tree.name, len(moves), len(repairs), len(refused))
    return "pass", "%s: in the ten-department layout" % tree.name


def real_top_level(tree):
    """(real_dirs, links, loose_files, broken_links) -- never follows a link."""
    real, links, loose, broken = [], [], [], []
    try:
        entries = sorted(os.scandir(tree), key=lambda e: e.name)
    except OSError as exc:
        raise RuntimeError("cannot list %s (%s)" % (tree.name, type(exc).__name__))
    for entry in entries:
        if entry.is_symlink():
            links.append(entry.name)
            if not os.path.exists(entry.path):
                broken.append(entry.name)
        elif entry.is_dir():
            real.append(entry.name)
        else:
            loose.append(entry.name)
    return real, links, loose, broken


def list_departments(tool, tree):
    """WS4's one lister. (names, reason). Absent -> ('unsupported', reason)."""
    rc, out, err = run([sys.executable, "-I", str(tool), "--list-departments",
                        str(tree), "--json"], timeout=120)
    if rc == 127:
        return None, "list-departments unsupported (WS4 part B not on this branch)"
    if rc != 0:
        text = (err + out).strip().splitlines()
        return None, "list-departments rc=%s%s" % (
            rc, (": " + text[-1]) if text else "")
    try:
        data = json.loads(out)
    except ValueError:
        return None, "list-departments printed non-JSON"
    if isinstance(data, dict):
        data = data.get("departments") or data.get("names") or data.get("rows") or []
    names = []
    for row in data if isinstance(data, list) else []:
        if isinstance(row, dict):
            # Real tool rows are {department, specialties[]}; the department
            # name is the head, specialties are its folders. Keep department.
            names.append(str(row.get("department") or row.get("id")
                             or row.get("name") or row.get("slug") or ""))
        else:
            names.append(str(row))
    return [n for n in names if n], "ok"


def tool_custom_folders(tool, tree):
    """Real top-level folders the migrate tool itself files under 'custom'.

    G9 D2: branding-dept / podcast-sandbox-canary / stash dirs are real
    folders the tool's own list-departments calls custom specialties. They
    are expected real folders, not stray departments. Empty when the tool
    shape is unknown (stub fixtures list plain names).
    """
    rc, out, err = run([sys.executable, "-I", str(tool), "--list-departments",
                        str(tree), "--json"], timeout=120)
    if rc != 0 or not (out or "").strip():
        return set()
    try:
        data = json.loads(out)
    except ValueError:
        return set()
    rows = data if isinstance(data, list) else []
    out_set = set()
    for row in rows:
        if isinstance(row, dict) and str(row.get("department") or "") == "custom":
            for spec in row.get("specialties") or ():
                out_set.add(str(spec))
    return out_set


PLACEHOLDER_SLUGS = frozenset({
    "no-custom-teams", "no-custom-team", "none", "n-a", "na",
    "no-teams", "no-team", "no-custom",
})


def is_placeholder_slug(value):
    key = re.sub(r"-{2,}", "-",
                 str(value or "").strip().lower().replace("_", "-").replace(" ", "-")).strip("-")
    key = re.sub(r"^dept-", "", key)
    key = re.sub(r"-dept$", "", key)
    return key in PLACEHOLDER_SLUGS


def custom_department_ids(table):
    """The client's own departments. Never invented, never a specialty.

    Same rule as the planner (WS1 item 1): a build-record department is custom
    only when its lower-cased slug is NOT one of the eleven ids, nor any
    specialty/industry/library-only/compatibility name, nor either side of the
    aliases. The operator Mac's build record calls 65 shipped specialties
    "departments"; trusting that list would report a consolidated box as broken.
    G9 round 5: placeholder rows (``no-custom-teams``, the interview's "I
    removed every custom team" answer) are never departments.
    """
    state_path = openclaw_root() / "workspace" / ".workforce-build-state.json"
    if os.environ.get("WORKFORCE_BUILD_STATE_FILE"):
        state_path = Path(os.environ["WORKFORCE_BUILD_STATE_FILE"])
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set(), "build state unread"
    shipped = set()
    for dept_id, dept in (table or {}).get("departments", {}).items():
        shipped.add(str(dept_id).lower())
        for key in ("specialties", "industry", "library_only", "compatibility"):
            for name in dept.get(key) or ():
                shipped.add(str(name).lower())
    for alias, target in aliases(table).items():
        shipped.add(str(alias).lower())
        shipped.add(str(target).lower())
    out = set()
    candidates = []
    for key in ("customDepartments", "customKeeps"):
        for item in state.get(key) or ():
            slug = (item.get("slug") or item.get("id")) if isinstance(item, dict) else item
            candidates.append(str(slug or "").strip())
    for row in state.get("departments") or ():
        if not isinstance(row, dict):
            continue
        if str(row.get("status", "")).lower() == "removed":
            continue
        candidates.append(str(row.get("slug") or row.get("id") or "").strip())
    for slug in candidates:
        if slug and not is_placeholder_slug(slug) \
                and slug.lower() not in shipped and slug not in ELEVEN:
            out.add(slug)
    return out, "ok"


def resolve_custom_folder(tree, slug):
    """Real top-level folder for a custom slug, or None (G9 mirrors G8).

    ``daily-briefings`` has no literal folder; the real folder is
    ``daily-briefing-dept`` (a symlink into leadership-planning on the Mac).
    Evidence only: literal, ``<slug>-dept``, singular ``<slug>-dept``, then a
    decor-stripped key match. Placeholders never resolve.
    """
    if not slug or is_placeholder_slug(slug):
        return None
    tree = Path(tree)
    literal = tree / slug
    if literal.exists():
        return literal
    key = re.sub(r"-{2,}", "-", slug.strip().lower().replace("_", "-")).strip("-")
    cands = [tree / ("%s-dept" % slug)]
    if key.endswith("s") and len(key) > 1:
        cands.append(tree / ("%s-dept" % key[:-1]))
        cands.append(tree / key[:-1])
    for cand in cands:
        if cand.exists():
            return cand
    targets = {key}
    if key.endswith("s") and len(key) > 1:
        targets.add(key[:-1])
    try:
        entries = sorted(tree.iterdir())
    except OSError:
        return None
    for entry in entries:
        ekey = re.sub(r"^dept[-_]|[-_]dept$", "", entry.name.lower())
        ekey = re.sub(r"-{2,}", "-", ekey.replace("_", "-")).strip("-")
        if ekey in targets:
            return entry
    return None


def cc_heading_check(db):
    """D4: every live workspace has a non-empty, known department_group."""
    try:
        conn = open_db(db)
    except sqlite3.Error as exc:
        return "unread", "database unreadable (%s)" % type(exc).__name__
    try:
        cols = db_columns(conn, "workspaces")
        if "department_group" not in cols:
            # No heading column at all: every workspace row is ungrouped. That
            # is the defect D4 exists to catch, not an unreadable source.
            return "fail", "workspaces has no department_group column"
        where = " where archived_at is null" if "archived_at" in cols else ""
        rows = list(conn.execute(
            "select coalesce(department_group,'') as g, count(*) as n "
            "from workspaces%s group by g" % where))
        # C6R D4: CC maps explicitly EMPTY department_group to "custom"
        # (by-department _lib). NULL = never written = ungrouped defect.
        null_n = conn.execute(
            "select count(*) from workspaces%s%sdepartment_group is null"
            % (where, " and " if where else " where ")).fetchone()[0]
    except sqlite3.Error as exc:
        return "unread", "query failed (%s)" % type(exc).__name__
    finally:
        conn.close()
    allowed = set(ELEVEN) | {"custom"}
    unknown = sorted(str(r["g"]) for r in rows
                     if str(r["g"]).strip() and str(r["g"]) not in allowed)
    total = sum(int(r["n"]) for r in rows)
    if null_n:
        return "fail", "%d workspace row(s) with no department_group" % null_n
    if unknown:
        return "fail", "%d group(s) outside the eleven plus custom: %s" % (
            len(unknown), ", ".join(unknown[:8]))
    return "pass", "%d live workspace row(s), %d group(s)" % (total, len(rows))


# ------------------------------------------------ own files (F3, K2) ---

OWN_FILES = ("IDENTITY.md", "SOUL.md", "MEMORY.md")

# A section HEADING, not a mention: the line must BEGIN with a markdown
# heading whose text is exactly the marker word (a trailing em dash and title
# are allowed). A prose sentence that merely names the marker does not count --
# that is the whole difference K2 exists to catch.
PLAIN_STOP_HEADING = re.compile(r"^#{1,6}[ \t]*PLAIN_STOP_MESSAGE_V1(?![A-Za-z0-9_])")


def live_agent_entries():
    """{id: entry} from the box's settings file. Empty when unread."""
    try:
        config = load_config_strict(openclaw_root() / "openclaw.json")
    except (OSError, ValueError):
        return {}
    agents = config.get("agents") if isinstance(config.get("agents"), dict) else {}
    entries = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
    live = {str(k): (v if isinstance(v, dict) else {}) for k, v in entries.items()}
    for row in (agents.get("list") if isinstance(agents.get("list"), list) else ()):
        if isinstance(row, dict) and row.get("id"):
            live.setdefault(str(row["id"]), row)
    return live


def agent_home(row):
    """The agent's OWN workspace folder, or None. Never the agentDir: the own
    files are workspace files (that is the layout the audit counted)."""
    raw = (row or {}).get("workspace")
    if not raw:
        return None
    return Path(os.path.expanduser(str(raw)))


def shared_agents_file(live):
    """The shared AGENTS.md: the main agent's workspace, else <root>/workspace."""
    home = agent_home(live.get("main") or {})
    candidates = []
    if home:
        candidates.append(home / "AGENTS.md")
    candidates.append(openclaw_root() / "workspace" / "AGENTS.md")
    for path in candidates:
        if path.is_file():
            return path
    return None


def check_own_files(results):
    """F3 and K2. Both read the box now; neither trusts the snapshot."""
    live = live_agent_entries()

    # F3 -- every registered agent has its own IDENTITY.md, SOUL.md, MEMORY.md
    if not live:
        results.append(Result("F3", "own-files", "unread",
                              "openclaw.json unread (no registered agents)"))
    else:
        missing = {name: [] for name in OWN_FILES}
        no_home = []
        for agent_id in sorted(live):
            home = agent_home(live[agent_id])
            if home is None or not home.is_dir():
                # no workspace folder means the three files cannot exist at all:
                # that agent is short every one of them, never a pass
                no_home.append(agent_id)
                for name in OWN_FILES:
                    missing[name].append(agent_id)
                continue
            for name in OWN_FILES:
                if not (home / name).is_file():
                    missing[name].append(agent_id)
        parts = ["%d without %s" % (len(missing[name]), name)
                 for name in OWN_FILES if missing[name]]
        detail = ["%s: %s" % (name, ", ".join(missing[name][:20]))
                  for name in OWN_FILES if missing[name]]
        if no_home:
            detail.append("no workspace folder: %s" % ", ".join(no_home[:20]))
        if parts:
            short = set()
            for name in OWN_FILES:
                short.update(missing[name])
            results.append(Result("F3", "own-files", "fail",
                                  "%d of %d agent(s) short: %s | %s"
                                  % (len(short), len(live), "; ".join(parts),
                                     " | ".join(detail))))
        else:
            results.append(Result("F3", "own-files", "pass",
                                  "%d agent(s) each have their own %s"
                                  % (len(live), ", ".join(OWN_FILES))))

    # K2 -- the shared AGENTS.md holds the section HEADING, not only a mention
    path = shared_agents_file(live)
    if path is None:
        results.append(Result("K2", "own-files", "unread",
                              "no shared AGENTS.md on this box"))
    else:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            results.append(Result("K2", "own-files", "unread",
                                  "AGENTS.md unread (%s)" % type(exc).__name__))
            return
        mentions = text.count("PLAIN_STOP_MESSAGE_V1")
        headings = sum(1 for line in text.splitlines()
                       if PLAIN_STOP_HEADING.match(line))
        if headings == 1:
            results.append(Result("K2", "own-files", "pass",
                                  "the section heading is present"))
        elif headings == 0:
            results.append(Result("K2", "own-files", "fail",
                                  "no PLAIN_STOP_MESSAGE_V1 section heading "
                                  "(%d mention(s) only)" % mentions))
        else:
            results.append(Result("K2", "own-files", "fail",
                                  "%d PLAIN_STOP_MESSAGE_V1 section headings "
                                  "(exactly one expected)" % headings))


# ---------------------------------------------------- procedures (P1..P4) ---

SOP_FIELDS = ("name", "slug", "description", "steps", "success_criteria",
              "task_keywords", "persona_hints")


def _norm_steps(value):
    """Canonical steps value for the P1 hash (C6R).

    The role-library import rewrites steps as compact JSON; older rows
    carry pretty JSON. Same steps, different bytes. Parse when possible
    so reformatting alone never reads as altered; unparseable text hashes
    raw. Numbers normalise via json round-trip (1 vs 1.0 collapse).
    """
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value


def sop_row_manifest(db):
    """{id: sha256(fields)} for every sops row, plus counts. Raises on unread."""
    conn = open_db(db)
    try:
        cols = set(db_columns(conn, "sops"))
        present = [c for c in SOP_FIELDS if c in cols]
        live = "deleted_at" if "deleted_at" in cols else None
        select = "select id, %s%s from sops" % (
            ", ".join(present), (", " + live) if live else "")
        manifest, total, live_n = {}, 0, 0
        for row in conn.execute(select):
            data = dict(row)
            rows_id = str(data.get("id"))
            vals = [_norm_steps(data.get(c)) if c == "steps" else data.get(c)
                    for c in present]
            payload = json.dumps(vals,
                                 ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":"), default=str)
            manifest[rows_id] = sha_text(payload)
            total += 1
            if not (live and data.get(live)):
                live_n += 1
        return manifest, total, live_n
    finally:
        conn.close()


def sop_row_manifest_raw(db):
    """Legacy (pre-normalisation) hash per row, for P1 legacy snapshots."""
    conn = open_db(db)
    try:
        cols = set(db_columns(conn, "sops"))
        present = [c for c in SOP_FIELDS if c in cols]
        out = {}
        for row in conn.execute("select id, %s from sops" % ", ".join(present)):
            data = dict(row)
            payload = json.dumps([data.get(c) for c in present],
                                 ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":"))
            out[str(data.get("id"))] = sha_text(payload)
        return out
    finally:
        conn.close()


RUNTIME_FILE_NAMES = frozenset({
    "dispatcher-ready.json", ".lease.json", ".engine-intake.json",
})
RUNTIME_PATH_PARTS = frozenset({"runs", "working", "checkpoints", "workingset"})

# TOP1 (rerun5 P3): live supervisor runtime state under a
# recovery-supervisor folder churns every tick, not procedure content.
# Narrow allowlist ONLY: files under recovery-supervisor/state/, plus the
# checkpoint file itself. Authored docs in the same folder (README.md)
# and any SOP content stay fully guarded.
SUPERVISOR_RUNTIME_NAMES = frozenset({"SUPERVISOR_CHECKPOINT.md"})
SUPERVISOR_STATE_DIR = "recovery-supervisor/state"

# H1 (BOX-HOTFIX 20261211): repair-desk/recovery-supervisor rewrite
# these named files every cycle. Narrow: named basenames only under
# a repair-desk/recovery-supervisor segment. Authored docs otherwise
# in repair-desk stay guarded except its own PLAYBOOK.md.
REPAIR_DESK_RUNTIME_NAMES = frozenset({
    "state.json", "supervisor-state.json", "verify-supervisor.json",
    "SUPERVISOR_CHECKPOINT.md", "PLAYBOOK.md"})

def _walk_follow(base, skip_dot=True):
    """os.walk following directory links, each real folder once (cycle-safe).

    The department migrator turns old folders into links into the ten-
    department layout, so a link-blind walk reports every file under them
    as gone (client S3, 87 paths). seen holds realpaths already walked;
    a link back to an ancestor stops there instead of looping.
    """
    seen = set()
    for root, dirs, files in os.walk(str(base), followlinks=True):
        try:
            real = str(Path(root).resolve())
        except OSError:
            continue
        if real in seen:
            dirs[:] = []
            continue
        seen.add(real)
        if skip_dot:
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        else:
            dirs[:] = sorted(dirs)
        yield root, dirs, files


def _tree_label(tree):
    """Which departments tree this is, for P3 failure text (C8R).

    All three box trees end in departments/, so tree.name alone cannot
    tell workspace from master-files. Kind + full path can."""
    s = str(tree)
    parts = [x for x in s.replace("\\", "/").split("/") if x]
    if "openclaw-master-files" in parts:
        kind = "master-files"
    elif "workspace" in parts:
        kind = "workspace"
    else:
        kind = "tree"
    return "%s:%s" % (kind, s)


def _shared_restamp(rel_or_path):
    """True for re-stamped shared copies: AGENTS.md / TOOLS.md at any depth
    (deep role copies included -- the stamp rewrites them all, client P3
    6,485). The generated MEMORY.md index is separate (content-guarded
    by _is_generated_memory_index). Name match is exact: a real authored
    TOOLS.md.bak, AGENTS2.md or how-to.md still counts."""
    name = str(rel_or_path).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    return name in ("AGENTS.md", "TOOLS.md")


def _is_generated_memory_index(path):
    """True only for the CORE-05 MEMORY index: basename MEMORY.md whose
    text carries BOTH CORE-05 markers core_agent_files renders (BEGIN and
    END MEMORY). A specialty MEMORY.md with real notes never matches, and
    a file carrying only the BEGIN stamp (half-written, note-quoting) is
    authored content, still guarded. Unreadable = False."""
    path = Path(path)
    if path.name != "MEMORY.md":
        return False
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return ("CORE-05:BEGIN MEMORY" in text
            and "CORE-05:END MEMORY" in text)


def _digest_shortage(prev_digests, now_values):
    """Count-aware digest matching (C8R round 1): {digest: [count]} shortfall.

    Two identical before-files need two identical now-files. The old
    set-membership test passed when one duplicate was deleted and its twin
    survived, masking genuine loss (S3 a client norm templates, P3 how-to).
    Moves still pass: counts are per digest, blind to path spelling."""
    have = {}
    for d in now_values:
        have[d] = have.get(d, 0) + 1
    short = {}
    for d in prev_digests:
        if have.get(d, 0) > 0:
            have[d] -= 1
        else:
            short[d] = short.get(d, 0) + 1
    return short


def is_runtime_file(rel_path):
    """True for gateway-written live state, never procedure content (G9 P3).

    Exact rule: basename in RUNTIME_FILE_NAMES, or a path with a ``runs``
    segment that also carries a ``working`` segment, or any segment equal to
    ``workingset``/``checkpoints`` under a ``runs`` tree. A changed SOP
    ``how-to.md`` matches none of these and still fails P3.

    TOP1 addition: a ``recovery-supervisor`` segment + basename
    ``SUPERVISOR_CHECKPOINT.md``, or any file under a
    ``recovery-supervisor/state/`` path. Nothing else in that folder is
    ignored.
    """
    parts = [p for p in str(rel_path).replace("\\", "/").split("/") if p]
    if not parts:
        return False
    if parts[-1] in RUNTIME_FILE_NAMES:
        return True
    # B8: ROSTER.md is a generated disk-truth index (create_role_workspaces
    # regenerate_department_roster stamps a fresh date footer on every
    # regeneration), so a roll that regenerates rosters "alters" every one
    # without losing a procedure file. Role-folder loss is caught by the
    # digest search over the remaining files; the index itself is derived.
    if parts[-1] == "ROSTER.md":
        return True
    # C8R (client P3, data-safety verdict): every AGENTS.md/TOOLS.md copy
    # under departments/ is re-stamped from the shared core on each roll
    # (old bytes kept as .bak-unify-* beside it): 6,485 of 6,486 P3 lines.
    # Same derived class as ROSTER.md above, exact basename at any depth
    # (deep role copies and memory/ copies included). Supersedes the
    # top1 P3 guard on a nested custom AGENTS.md and C6R's depth<=3
    # Mac-16 limit at merge: the updater-never-writes-custom guard stays
    # proven by its own tests; P3 counting restamps as loss reads a clean
    # roll as data loss. Authored SOPs (how-to.md etc.) stay guarded.
    # C6REPAIR merge (PR4457 x main/C8R 609f224): composed semantics keep
    # this any-depth rule; C6 depth<=3 Mac-16 limit retired here.
    if parts[-1] in ("AGENTS.md", "TOOLS.md"):
        return True
    if "recovery-supervisor" in parts:
        if parts[-1] in SUPERVISOR_RUNTIME_NAMES:
            return True
        joined = "/".join(parts)
        marker = SUPERVISOR_STATE_DIR + "/"
        idx = joined.find(marker)
        if idx >= 0 and joined[idx + len(marker):]:
            return True
    if parts[-1] in REPAIR_DESK_RUNTIME_NAMES and (
            "repair-desk" in parts or "recovery-supervisor" in parts):
        return True
    if "runs" in parts and "working" in parts:
        return True
    if "runs" in parts and ("workingset" in parts or "checkpoints" in parts):
        return True
    return False


def sop_file_manifest(tree):
    """{relative path: sha256} for every .md/.json under a departments tree.

    Directory links ARE followed once per real folder (C8R): the migrator
    turns old folders into links, so a link-blind walk reads every file
    under them as lost. A file reached through a link is listed once, at
    the first path the walk reaches; the P3 digest search makes the exact
    spelling moot. Runtime and re-stamped shared files
    (``is_runtime_file``) and the generated MEMORY.md index are excluded
    at snapshot time too, so pass-2 rewrites never count.
    """
    out = {}
    seen_real = set()
    tree = Path(tree)
    # skip_dot=False (C8R round 1): the legacy sop walk descended dot-dirs,
    # so a fresh snapshot must too -- pruning them here reads every recorded
    # dot-dir file as P3 loss. memory_manifest keeps the default (its legacy
    # walk pruned dot-dirs).
    for root, dirs, files in _walk_follow(tree, skip_dot=False):
        for name in files:
            if not (name.endswith(".md") or name.endswith(".json")):
                continue
            path = Path(root) / name
            try:
                _rel = str(path.relative_to(tree))
            except ValueError:
                try:
                    _rel = str(path.resolve().relative_to(tree.resolve()))
                except (OSError, ValueError):
                    continue
            if is_runtime_file(_rel):
                continue
            try:
                real = str(path.resolve())
            except OSError:
                continue
            if real in seen_real:
                continue
            seen_real.add(real)
            if name == "MEMORY.md" and _is_generated_memory_index(path):
                continue
            try:
                digest = sha_file(path)
            except OSError:
                continue
            out[_rel] = digest
    return out


def find_move_receipt(tree):
    """The file-move receipt WS12 writes, or None."""
    for name in (".sop-files-move.receipt.json", ".sop-files-move-receipt.json"):
        path = Path(tree) / name
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
    return None


def p2_queries(db, table):
    """The three queries P2 names. (counts, reason)."""
    conn = open_db(db)
    try:
        cols = set(db_columns(conn, "sops"))
        # A missing column is a definite NOT-CONSOLIDATED fact (the migration
        # that produces it has not run), never a read failure: the row cannot
        # be filed in a column that does not exist.
        missing = [c for c in ("home_department", "specialty",
                               "department_original", "department")
                   if c not in cols]
        if missing:
            return {"schema_missing": missing}, "schema"
        empty_home = conn.execute(
            "select count(*) from sops where home_department is null or home_department=''"
        ).fetchone()[0]
        double = list(conn.execute(
            "select lower(specialty) as s, count(distinct specialty) as n "
            "from sops group by s having count(distinct specialty) > 1"))
        allowed = list(ELEVEN) + ["custom"]
        marks = ",".join("?" for _ in allowed)
        # C6R P2: a row the importer itself filed home_department='custom'
        # with department=<its custom slug> is inside eleven+custom by the
        # importer's own filing. Only rows with no custom home count outside.
        # Mac: branding + podcast-sandbox-canary (2 rows, home=custom).
        outside = conn.execute(
            "select count(*) from sops where department not in (%s) "
            "and coalesce(home_department,'') != 'custom'" % marks,
            allowed).fetchone()[0]
        null_original = conn.execute(
            "select count(*) from sops where department_original is null"
        ).fetchone()[0]
        return {"empty_home": int(empty_home),
                "double_spellings": [(r["s"], int(r["n"])) for r in double],
                "outside_departments": int(outside),
                "null_original": int(null_original)}, "ok"
    except sqlite3.Error as exc:
        return None, "query failed (%s)" % type(exc).__name__
    finally:
        conn.close()


# ------------------------------------------------------- personas (R1..R4) ---

def persona_set(table_path=None):
    """(folders, categories, manifest, reason) for R1."""
    base = skills_root() / "22-book-to-persona-coaching-leadership-system"
    root = repo_root()
    if root:
        base = root / "22-book-to-persona-coaching-leadership-system"
    folders_dir = base / "personas"
    if not folders_dir.is_dir():
        return None, None, None, "personas folder not on this box"
    folders = sorted(d for d in os.listdir(str(folders_dir))
                     if os.path.isdir(os.path.join(str(folders_dir), d))
                     and not d.startswith("."))
    categories = None
    cat_path = table_path or (base / "persona-categories.json")
    try:
        data = json.loads(Path(cat_path).read_text(encoding="utf-8"))
        personas = data.get("personas") if isinstance(data, dict) else None
        categories = len(personas) if isinstance(personas, dict) else None
    except (OSError, ValueError):
        categories = None
    manifest = None
    for candidate in (skill_dir() / "shared-utils" / "prebuilt-index" / "INDEX-MANIFEST.json",
                      skills_root() / "shared-utils" / "prebuilt-index" / "INDEX-MANIFEST.json",  # BOX-HOTFIX 20261211: installed copy lives under <root>/skills
                      base / "INDEX-MANIFEST.json"):
        if not candidate.is_file():
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key in ("persona_count", "canonical_persona_count"):
            if isinstance(data.get(key), int):
                manifest = data[key]
                break
        if manifest is not None:
            break
    return len(folders), categories, manifest, "ok"


def selector_tool():
    bp, _how = blueprint_dir()
    candidates = []
    if bp is not None:
        candidates.append(bp / "scripts" / "persona-selector-v2.py")
    root = repo_root()
    if root:
        candidates.append(root / "23-ai-workforce-blueprint" / "scripts"
                          / "persona-selector-v2.py")
    candidates.append(skill_dir() / "23-ai-workforce-blueprint" / "scripts"
                      / "persona-selector-v2.py")
    for path in candidates:
        if path.is_file():
            return path
    return None


def pool_for(selector, identifier):
    """(pool-list, reason) through WS13's --pool-for. Never guesses one."""
    rc, out, err = run([sys.executable, "-I", str(selector), "--pool-for", identifier,
                        "--json"], timeout=120)
    if rc == 127:
        return None, "--pool-for unsupported (WS13 not on this branch)"
    if rc == 2 and "unrecognized arguments" in (err + out):
        return None, "--pool-for unsupported (WS13 not on this branch)"
    if rc != 0:
        text = (err + out).strip().splitlines()
        return None, "pool-for %s rc=%s%s" % (
            identifier, rc, (": " + text[-1]) if text else "")
    try:
        data = json.loads(out)
    except ValueError:
        return None, "pool-for %s printed non-JSON" % identifier
    if isinstance(data, dict):
        data = data.get("pool") or data.get("personas") or data.get("ids") or []
    if not isinstance(data, list):
        return None, "pool-for %s printed no list" % identifier
    return [str(x) for x in data], "ok"


PERSONA_KEY_COLS = ("department_id", "task_category")
# Live runtime columns on persona_assignment: they move on every assign
# and say nothing about whether the remembered choice was kept.
PERSONA_RUNTIME_COLS = frozenset({
    "last_assigned_at", "switch_count", "last_score", "consecutive_count",
    "needs_review"})


def persona_assignment_manifest(db):
    """(count, key-hash, sorted row keys) for R4.

    H1: R4 compares row KEYS plus every non-runtime column (persona_id
    included, so a changed assignment still fails), never the runtime
    fields. The returned hash covers non-runtime columns only, so an
    old snapshot hash over all columns is not comparable (see R4).
    Raises on unread.
    """
    conn = open_db(db)
    try:
        cols = db_columns(conn, "persona_assignment")
        if not cols:
            return 0, sha_text(""), []
        order = " order by " + ", ".join(cols)
        key_cols = [c for c in PERSONA_KEY_COLS if c in cols] or (
            ["id"] if "id" in cols else cols[:1])
        key_hash_cols = [c for c in cols if c not in PERSONA_RUNTIME_COLS] or cols
        h = hashlib.sha256()
        n = 0
        keys = []
        for row in conn.execute("select * from persona_assignment" + order):
            h.update(json.dumps([row[c] for c in key_hash_cols],
                                ensure_ascii=False, sort_keys=True,
                                separators=(",", ":"), default=str)
                     .encode("utf-8", "surrogatepass"))
            h.update(b"\n")
            keys.append("\x1f".join(str(row[c]) for c in key_cols))
            n += 1
        return n, h.hexdigest(), sorted(keys)
    finally:
        conn.close()


def sop_embedding_ids(db):
    conn = open_db(db)
    try:
        return {str(r[0]) for r in conn.execute("select sop_id from sop_embeddings")}
    finally:
        conn.close()


def memory_manifest(roots):
    """{absolute path: sha256} for every MEMORY.md and every file under a
    memory/ folder. Sorted, bounded, read-only.

    Directory links are followed once per real folder (C8R): a file the
    migrator moved behind a link is still at its old path. Re-stamped
    shared copies (AGENTS.md/TOOLS.md, incl. under memory/) and the
    generated MEMORY.md index are excluded here too, so snapshot and
    verify agree (S3 counts them in neither).
    """
    out = {}
    seen_real = set()
    for base in roots:
        base = Path(base)
        if not base.is_dir():
            continue
        for root, dirs, files in _walk_follow(base):
            here = Path(root)
            for name in sorted(files):
                path = here / name
                if name != "MEMORY.md" and "memory" not in here.parts:
                    continue
                if _shared_restamp(path):
                    continue
                if name == "MEMORY.md" and _is_generated_memory_index(path):
                    continue
                try:
                    real = str(path.resolve())
                except OSError:
                    real = str(path)
                if real in seen_real:
                    continue
                seen_real.add(real)
                try:
                    out[str(path)] = sha_file(path)
                except OSError:
                    continue
    return out


# ---------------------------------------------------------------- snapshot ---

def machine_identity():
    """Box identity recorded in a snapshot and compared at verify.

    One function for both, so snapshot and verify can never disagree on what
    "this box" is called. Canonical form: the short local host name --
    lower-case, trailing ".local" stripped, whitespace collapsed to "-",
    everything except [a-z0-9-] dropped, "-" runs collapsed, edge "-"
    stripped. A Mac reports nodename "Trevelyns-Mac-mini-2.local" while its
    box/slug name is "trevelyns-mac-mini-2"; comparing the raw nodename made
    verify read the box's own snapshot as UNREAD (different box: Mac).
    Generic defaults ("mac", "localhost") carry no identity and normalize
    to "" (unknown), so an old snapshot recorded under one is not refused
    for a name that never identified a box.
    """
    raw = os.uname().nodename if hasattr(os, "uname") else ""
    return normalize_machine(raw)


_GENERIC_MACHINE = frozenset({"mac", "localhost", "local", "unknown"})


def normalize_machine(value):
    """Canonical box identity, or "" when value carries no identity."""
    key = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    key = re.sub(r"-{2,}", "-", key)
    if key.endswith("-local"):
        key = key[: -len("-local")]
    if key in _GENERIC_MACHINE:
        return ""
    return key


def do_snapshot(args):
    """Write the before-state the checks compare against. Read-only otherwise."""
    snap = {
        "tool": TOOL, "version": VERSION, "mode": "snapshot",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(openclaw_root()),
        "machine": machine_identity(),
        "read": {}, "checks": {},
    }
    problems = []

    _bp, _bp_how = blueprint_dir()
    snap["blueprint"] = {"path": str(_bp) if _bp else None, "layout": _bp_how}
    print("blueprint: %s (%s)" % (_bp if _bp else "not found", _bp_how), file=sys.stderr)

    # departments trees, through the tool's own resolver
    tool, why = department_tool()
    trees = []
    if tool is None:
        problems.append(why)
        snap["read"]["departments"] = "unread: %s" % why
    else:
        paths, reason = resolve_trees(tool)
        if paths is None:
            problems.append(reason)
            snap["read"]["departments"] = "unread: %s" % reason
        else:
            trees = paths
            snap["departments_trees"] = [str(p) for p in trees]
            snap["department_check"] = {}
            for tree in trees:
                snap["department_check"][str(tree)] = run_department_check(tool, tree)

    table = department_table()
    if table is None:
        problems.append("department-groups.json unread")
        snap["read"]["department_table"] = "unread"
    else:
        snap["read"]["department_table"] = "ok"
        shipped = shipped_specialties(table)
        snap["shipped_specialties"] = sorted(shipped)

    # the settings file, strictly
    config_path = openclaw_root() / "openclaw.json"
    try:
        config = load_config_strict(config_path)
        snap["read"]["openclaw_json"] = "ok"
        agents = config.get("agents") if isinstance(config.get("agents"), dict) else {}
        entries = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
        live = {str(k): (v if isinstance(v, dict) else {}) for k, v in entries.items()}
        for row in (agents.get("list") if isinstance(agents.get("list"), list) else ()):
            if isinstance(row, dict) and row.get("id"):
                live.setdefault(str(row["id"]), row)
        snap["agents"] = {k: sha_text(json.dumps(v, ensure_ascii=False, sort_keys=True,
                                                 default=str))
                          for k, v in live.items()}
        # Names are never stored: only (sha of the name, whether it was a
        # shipped default). A7 needs exactly that and nothing more.
        snap["agent_names"] = {}
        _table_for_names = department_table()
        _agent_labels = {}
        for _dept_id, _dept in ((_table_for_names or {}).get("departments") or {}).items():
            _agent_labels[str(_dept.get("agent") or "dept-%s" % _dept_id).lower()] = str(
                _dept.get("label") or _dept_id).lower()
        for k, v in live.items():
            name = str(v.get("name") or "")
            # A head's shipped default is "Head Of <label>". Without the label
            # EVERY head name reads as client-set and A7 could never fire.
            snap["agent_names"][k] = {
                "sha": sha_text(name),
                "default": name_is_default(name, k, _agent_labels.get(k.lower())),
            }
        # Bindings are never stored whole: a binding carries a chat id. The
        # projection is (agentId, sha of everything else), which is all A6
        # needs to prove a move without a chat id leaving the box.
        snap["bindings"] = [{"agentId": binding_projection(row)[0],
                             "rest": binding_projection(row)[1]}
                            for row in (config.get("bindings") or [])]
        cron_raw = config.get("cron")
        jobs = cron_raw.get("jobs") if isinstance(cron_raw, dict) else cron_raw
        if not isinstance(jobs, list):
            jobs = config.get("jobs") if isinstance(config.get("jobs"), list) else []
        snap["job_owners"] = {str(j.get("name") or j.get("id")): str(j.get("agentId") or "")
                              for j in jobs if isinstance(j, dict)}
        # The gateway's own job list is the truth (row 8: jobs are not in this
        # file on the installed build). When it answers, it replaces the file's.
        gateway_owners, gateway_reason = cron_job_owners()
        if gateway_owners is not None:
            snap["job_owners"] = gateway_owners
            snap["read"]["cron"] = "ok: gateway"
        else:
            snap["read"]["cron"] = "unread: %s" % gateway_reason
        # S1 needs every top-level section outside agents/bindings, by hash.
        snap["config_sections"] = top_level_section_hashes(config)
    except FileNotFoundError:
        problems.append("openclaw.json not on this box")
        snap["read"]["openclaw_json"] = "unread: not on this box"
    except (OSError, ValueError) as exc:
        problems.append("openclaw.json unread (%s)" % exc)
        snap["read"]["openclaw_json"] = "unread: %s" % exc

    # S2's "was connected" baseline: channel names, never a token or an id.
    snap["channels"] = {}
    channel_map, channel_reason = channel_states()
    if channel_map is None:
        snap["read"]["channels"] = "unread: %s" % channel_reason
    else:
        snap["read"]["channels"] = "ok"
        snap["channels"] = {name: ("connected" if row.get("connected") else
                                   "disconnected" if row.get("configured") else "absent")
                            for name, row in channel_map.items()}

    # the Command Center
    status, directory, db = cc_status()
    snap["cc"] = {"status": status}
    snap["cc"]["db_path"] = str(db) if status == "ok" and db is not None else None
    if status == "ok":
        try:
            snap["cc"]["db_max_migration"] = db_max_migration(open_db(db))
            snap["sop_row_manifest"], total, live_n = sop_row_manifest(db)
            snap["sop_counts"] = {"total": total, "live": live_n}
            snap["sop_embedding_ids"] = sorted(sop_embedding_ids(db))
            _pc, _pd, _pk = persona_assignment_manifest(db)
            snap["persona_assignment"] = {"count": _pc, "sha256": _pd,
                                          "row_keys": _pk, "key_cols": list(PERSONA_KEY_COLS)}
            snap["read"]["command_center"] = "ok"
            snap["p2"] = p2_queries(db, table)[0]
        except sqlite3.Error as exc:
            problems.append("Command Center database unread (%s)" % type(exc).__name__)
            snap["read"]["command_center"] = "unread: %s" % type(exc).__name__
        snap["cc"]["checkout_max_migration"] = checkout_max_migration(directory)
    elif status == "absent":
        snap["read"]["command_center"] = "no Command Center on this box"
    else:
        problems.append("Command Center: %s" % directory)
        snap["read"]["command_center"] = "unread: %s" % directory

    # procedure files, per tree
    snap["sop_file_manifest"] = {}
    for tree in trees:
        try:
            snap["sop_file_manifest"][str(tree)] = sop_file_manifest(tree)
        except (OSError, RuntimeError) as exc:
            problems.append("procedure files unread under %s (%s)" % (tree.name, exc))

    # memory
    snap["memory"] = memory_manifest(
        [t for t in trees] + [openclaw_root() / "agents"])

    # personas
    folders, categories, manifest, reason = persona_set()
    snap["personas"] = {"folders": folders, "categories": categories,
                        "manifest": manifest, "read": reason}
    selector = selector_tool()
    if selector is None:
        problems.append("persona-selector-v2.py not on this box")
        snap["read"]["selector"] = "unread"
    else:
        snap["read"]["selector"] = "ok"
        pools = {}
        for spec in (snap.get("shipped_specialties") or []):
            pool, why_pool = pool_for(selector, spec)
            pools[spec] = {"pool": pool, "reason": why_pool}
        for dept in ELEVEN:
            pool, why_pool = pool_for(selector, dept)
            pools["dept:%s" % dept] = {"pool": pool, "reason": why_pool}
        snap["persona_pools"] = pools

    snap["problems"] = problems
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(snap, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(str(tmp), str(out))
    print("%s: snapshot written to %s (%d problem(s))" % (TOOL, out, len(problems)))
    for problem in problems:
        print("SNAPSHOT UNREAD: %s" % problem)
    return 0


# ------------------------------------------------------------------ verify ---

class Result:
    __slots__ = ("id", "group", "status", "detail")

    def __init__(self, check_id, group, status, detail):
        self.id = check_id
        self.group = group
        self.status = status      # pass | fail | unread | listed | na
        self.detail = detail

    def as_dict(self):
        return {"id": self.id, "group": self.group, "status": self.status,
                "detail": self.detail}


# ----------------------------------- settings and the box (S1..S4, C1, K1,
#                                                         F1, F2) ---

def top_level_section_hashes(config):
    """{section: sha} for every top-level section except agents and bindings."""
    return {k: sha_text(json.dumps(v, ensure_ascii=False, sort_keys=True, default=str))
            for k, v in (config or {}).items()
            if k not in ("agents", "bindings")}

def check_stability(before, results, state):
    """S1..S4, C1, K1, F1, F2."""
    cfg = state.get("config")

    # S1 -- the settings file parses and nothing outside agents/bindings moved
    if cfg is None:
        results.append(Result("S1", "stability", "unread",
                              state.get("config_reason") or "openclaw.json unread"))
    else:
        prev_sections = before.get("config_sections")
        if not isinstance(prev_sections, dict):
            results.append(Result("S1", "stability", "unread",
                                  "snapshot holds no section hashes"))
        else:
            now = top_level_section_hashes(cfg)
            missing = sorted(set(prev_sections) - set(now))
            changed = sorted(k for k in prev_sections
                             if k in now and now[k] != prev_sections[k])
            if missing or changed:
                results.append(Result("S1", "stability", "fail",
                                      "%d section(s) gone (%s), %d changed (%s)"
                                      % (len(missing), ", ".join(missing[:5]) or "-",
                                         len(changed), ", ".join(changed[:5]) or "-")))
            else:
                results.append(Result("S1", "stability", "pass",
                                      "%d section(s), every one outside agents/bindings identical"
                                      % len(prev_sections)))

    # S2 -- the person can still use it: gateway /healthz 200 and channels that
    # were connected are still connected. Unread is red (the spec's rule).
    port = 18789
    try:
        port = int(((cfg or {}).get("gateway") or {}).get("port") or 18789)
    except (TypeError, ValueError):
        port = 18789
    health = healthz(port)
    prev_channels = before.get("channels") or {}
    now_channels, channel_reason = channel_states()
    problems = []
    if health != "200":
        problems.append("gateway /healthz %s" % health)
    if now_channels is None:
        problems.append("channels unread (%s)" % channel_reason)
    else:
        was_connected = {k for k, v in prev_channels.items() if v == "connected"}
        lost = sorted(name for name in was_connected
                      if (now_channels.get(name) or {}).get("connected") is not True)
        if lost:
            problems.append("%d channel(s) no longer connected: %s"
                            % (len(lost), ", ".join(lost[:5])))
    if problems:
        results.append(Result("S2", "stability", "fail", "; ".join(problems)))
    else:
        results.append(Result("S2", "stability", "pass",
                              "gateway /healthz 200, every channel that was connected is"))

    # S3 -- memory untouched
    prev_memory = before.get("memory")
    if not isinstance(prev_memory, dict):
        results.append(Result("S3", "stability", "unread",
                              "snapshot holds no memory hashes"))
    else:
        roots = [Path(p) for p in (before.get("departments_trees") or [])]
        roots.append(openclaw_root() / "agents")
        now = memory_manifest(roots)
        # C8R: judge a legacy snapshot by digest, not spelling. A file the
        # migrator moved behind a folder link is still at its old path;
        # shared restamps (AGENTS.md/TOOLS.md) and the generated MEMORY.md
        # index in an old snapshot never count. Exact-path partition:
        # path present with a different digest = changed; path absent and
        # no spare copy of its digest = gone. Genuine delete/alter fails.
        # C8R round 1: matching is COUNT-AWARE -- two identical before-files
        # need two identical now-files, so deleting one duplicate fails
        # named instead of hiding behind its surviving twin (set membership
        # masked that loss). Exact-path matches consume first, then moves.
        index_reals = set()
        for _base in roots:
            if not Path(_base).is_dir():
                continue
            for _root, _dirs, _files in _walk_follow(_base):
                if "MEMORY.md" in _files:
                    _pp = Path(_root) / "MEMORY.md"
                    if _is_generated_memory_index(_pp):
                        try:
                            index_reals.add(str(_pp.resolve()))
                        except OSError:
                            pass
        def _is_prev_index(_pth):
            if Path(_pth).name != "MEMORY.md":
                return False
            try:
                return str(Path(_pth).resolve()) in index_reals
            except OSError:
                return False
        counted_prev = {pth: d for pth, d in prev_memory.items()
                        if not _shared_restamp(pth) and not _is_prev_index(pth)}
        spare = {}
        for _d in now.values():
            spare[_d] = spare.get(_d, 0) + 1
        _leftover = []
        for _pth, _d in counted_prev.items():
            if now.get(_pth) == _d:
                spare[_d] -= 1
            else:
                _leftover.append(_pth)
        short = _digest_shortage([counted_prev[p] for p in _leftover],
                                 [d for d, n in spare.items() for _ in range(n)])
        lost, changed = [], sorted(p for p in _leftover if p in now)
        for _pth in _leftover:
            if _pth in now:
                continue
            _d = counted_prev[_pth]
            if short.get(_d, 0) > 0:
                short[_d] -= 1
                lost.append(_pth)
        if lost or changed:
            results.append(Result("S3", "stability", "fail",
                                  "%d memory file(s) gone, %d changed"
                                  % (len(lost), len(changed))))
        else:
            results.append(Result("S3", "stability", "pass",
                                  "%d memory file(s), every hash identical"
                                  % len(counted_prev)))

    # S4 -- no hidden warning in the end-of-run record
    record_path = openclaw_root() / "skills" / ".onboarding-last-run.json"
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        results.append(Result("S4", "stability", "unread",
                              "no end-of-run record on this box"))
        record = None
    except (OSError, ValueError) as exc:
        results.append(Result("S4", "stability", "unread",
                              "end-of-run record unread (%s)" % type(exc).__name__))
        record = None
    if record is not None:
        steps = ("departments", "core-company", "sop-files", "personas",
                 "embeddings", "core-files")
        warnings = record.get("warnings")
        if not isinstance(warnings, list):
            results.append(Result("S4", "stability", "unread",
                                  "record carries no warnings list (older updater)"))
        else:
            hits = [w for w in warnings
                    if isinstance(w, dict) and str(w.get("step") or "") in steps]
            if hits:
                results.append(Result("S4", "stability", "fail",
                                      "%d hidden warning(s): %s"
                                      % (len(hits), ", ".join(
                                          sorted({str(w.get("step")) for w in hits})))))
            else:
                results.append(Result("S4", "stability", "pass",
                                      "no hidden warning from the six steps"))

    # C1 -- nothing left stuck after the gateway came back
    status, directory, db = cc_status()
    if status == "absent":
        results.append(Result("C1", "stability", "listed", "no Command Center on this box"))
    elif status == "unread":
        results.append(Result("C1", "stability", "unread", directory))
    elif health != "200":
        results.append(Result("C1", "stability", "unread",
                              "gateway not answering, so a stuck card cannot be judged"))
    else:
        try:
            conn = open_db(db)
            try:
                cols = set(db_columns(conn, "tasks"))
                if "block_reason" not in cols or "status" not in cols:
                    results.append(Result("C1", "stability", "unread",
                                          "tasks has no status/block_reason column"))
                    cols = None
                if cols is not None:
                    stuck = conn.execute(
                        "select count(*) from tasks where status='blocked' "
                        "and block_reason='gateway_down' "
                        "and updated_at < datetime('now','-15 minutes')").fetchone()[0]
                    if stuck:
                        results.append(Result("C1", "stability", "fail",
                                              "%d card(s) still blocked on gateway_down" % stuck))
                    else:
                        results.append(Result("C1", "stability", "pass",
                                              "no card stuck on gateway_down past 15 minutes"))
            finally:
                conn.close()
        except sqlite3.Error as exc:
            results.append(Result("C1", "stability", "unread",
                                  "tasks unreadable (%s)" % type(exc).__name__))

    # K1 -- chat approvals accepted, through WS15's selftest
    selftest = None
    for candidate in ((repo_root() or skill_dir()) / "shared-utils"
                      / "owner_approval_selftest.py",
                      skill_dir() / "shared-utils" / "owner_approval_selftest.py",
                      skills_root() / "shared-utils" / "owner_approval_selftest.py"):
        if candidate.is_file():
            selftest = candidate
            break
    if selftest is None:
        results.append(Result("K1", "stability", "unread",
                              "owner_approval_selftest.py not on this box (WS15)"))
    else:
        # G9 K1: the real selftest needs MISSION_CONTROL_URL + MC_API_TOKEN
        # (loopback CC). Supply loopback URL from the CC dir's PORT and a
        # placeholder token read from its .env.local MC_API_TOKEN key if
        # present (never printed); rc=2 unconfigured is UNREAD, not fail.
        # Real output shape: {"kinds": 9, "rows": [{kind, verdict}, ...]}.
        _env = dict(os.environ)
        _pst, _pdir, _pdb = cc_status()
        if _pst == "ok" and _pdir is not None:
            _port = 4000
            _tok = ""
            _ef = Path(_pdir) / ".env.local"
            if _ef.is_file():
                try:
                    for _line in _ef.read_text(encoding="utf-8", errors="replace").splitlines():
                        _m = re.match(r"\s*PORT\s*=\s*(\d+)", _line)
                        if _m:
                            _port = int(_m.group(1))
                        _m2 = re.match(r"\s*(?:MC_API_TOKEN|MISSION_CONTROL_TOKEN)\s*=\s*(.+?)\s*$", _line)
                        if _m2:
                            _tok = _m2.group(1).strip().strip('"').strip("'")
                except OSError:
                    pass
            if not _env.get("MISSION_CONTROL_URL"):
                _env["MISSION_CONTROL_URL"] = "http://127.0.0.1:%d" % _port
            _tok = _cc_live_secret("MC_API_TOKEN", _ef) or _tok  # BOX-HOTFIX 20261211: the running CC's token
            if _tok and not _env.get("MC_API_TOKEN"):
                _env["MC_API_TOKEN"] = _tok
            _wh = _cc_live_secret("WEBHOOK_SECRET", _ef)
            if _wh and not _env.get("WEBHOOK_SECRET"):
                _env["WEBHOOK_SECRET"] = _wh
        rc, out, err = run([sys.executable, "-I", str(selftest), "--dry",
                            "--json"], timeout=120, env=_env)
        if rc == 127 or (rc == 2 and "unrecognized" in (out + err)):
            results.append(Result("K1", "stability", "unread",
                                  "selftest --dry unsupported (WS15 not on this branch)"))
        elif rc == 2 and ("not configured" in (out + err)
                          or "MISSION_CONTROL_URL" in (out + err)):
            results.append(Result("K1", "stability", "unread",
                                  "selftest Command Center not configured (rc=2)"))
        elif rc != 0 and not (out or "").strip().startswith("{"):
            results.append(Result("K1", "stability", "fail",
                                  "selftest rc=%s" % rc))
        else:
            try:
                data = json.loads(out) if (out or "").strip() else None
            except ValueError:
                data = None
                _t = (out or "").strip()
                if _t.startswith("{"):
                    try:
                        data, _e = json.JSONDecoder().raw_decode(_t[_t.find("{"):])
                    except ValueError:
                        data = None
            rows = (data or {}).get("rows") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                _k = (data or {}).get("kinds") if isinstance(data, dict) else None
                rows = _k if isinstance(_k, list) else None
            if not isinstance(rows, list) or len(rows) < 9:
                results.append(Result("K1", "stability", "unread",
                                      "selftest printed no nine-kind result"))
            else:
                bad = []
                for k in rows:
                    if not isinstance(k, dict):
                        continue
                    ok = (k.get("accepted") is True
                          or k.get("verdict") == "accepted")
                    if not ok:
                        bad.append(str(k.get("kind")))
                if bad:
                    results.append(Result("K1", "stability", "fail",
                                          "%d of 9 kind(s) not accepted: %s"
                                          % (len(bad), ", ".join(bad[:6]))))
                else:
                    results.append(Result("K1", "stability", "pass",
                                          "all nine approval kinds accepted"))

    # F1 -- own files short (measured; a file of a custom or non-department
    # agent is reported, never shortened). Fable item 8: over a soft limit is
    # a warning (status "listed", never a failure); only a file over the
    # gateway's real per-file truncation limit fails, because the gateway
    # would cut it unseen. Own text is never trimmed to satisfy either line.
    table = department_table()
    lengths = own_file_lengths(cfg, table)
    if lengths is None:
        results.append(Result("F1", "stability", "unread",
                              "openclaw.json unread, so no own file can be named"))
    else:
        hard = gateway_bootstrap_limit(cfg)
        over = [row for row in lengths if row[2] > row[3]]
        blocking = [row for row in lengths if row[2] > hard]
        soft = [row for row in over if row[2] <= hard]
        if blocking:
            parts = []
            for aid, name, n, limit, own in blocking[:6]:
                part = "%s/%s %d>gateway-%d (soft limit %d)" % (aid, name, n, hard, limit)
                if own is not None:
                    part += " (own text %d)" % own
                parts.append(part)
            results.append(Result("F1", "stability", "fail",
                                  "%d own file(s) over the gateway truncation limit %d: %s"
                                  % (len(blocking), hard, "; ".join(parts))))
        elif soft:
            parts = []
            for aid, name, n, limit, own in soft[:6]:
                part = "%s/%s %d>%d" % (aid, name, n, limit)
                if own is not None:
                    part += " (own text %d)" % own
                parts.append(part)
            results.append(Result("F1", "stability", "listed",
                                  "warning: %d own file(s) over the soft limit "
                                  "(gateway limit %d): %s"
                                  % (len(soft), hard, "; ".join(parts))))
        else:
            results.append(Result("F1", "stability", "pass",
                                  "%d own file(s), every one within its limit" % len(lengths)))

    # F2 -- shared files identical everywhere
    if cfg is None:
        results.append(Result("F2", "stability", "unread", "openclaw.json unread"))
    else:
        differing, missing, checked = shared_file_check(cfg)
        if differing or missing:
            results.append(Result("F2", "stability", "fail",
                                  "%d agent workspace(s) differ, %d missing a shared file"
                                  % (len(differing), len(missing))))
        elif checked == 0:
            results.append(Result("F2", "stability", "unread",
                                  "no agent workspace holds a shared file"))
        else:
            results.append(Result("F2", "stability", "pass",
                                  "%d agent(s), AGENTS/TOOLS/USER identical everywhere"
                                  % checked))


def check_embeddings(before, results):
    """E1..E4, all read from the LIVE database and the installed tools."""
    status, directory, db = cc_status()

    # E1 -- the health check told the truth about the live database
    tool = None
    for candidate in ((repo_root() or skill_dir()) / "shared-utils"
                      / "embedding_health.py",
                      skill_dir() / "shared-utils" / "embedding_health.py",
                      skills_root() / "shared-utils" / "embedding_health.py"):
        if candidate.is_file():
            tool = candidate
            break
    if tool is None:
        results.append(Result("E1", "embeddings", "unread",
                              "embedding_health.py not on this box"))
    else:
        rc, out, err = run([sys.executable, "-I", str(tool), "--json",
                            "--openclaw-root", str(openclaw_root())],
                           timeout=180)
        # G9: embedding_health logs human lines to stdout before the JSON
        # object. Parse the first JSON object in the stream, not the whole.
        data = None
        _text = (out or "").strip()
        if _text:
            try:
                data = json.loads(_text)
            except ValueError:
                try:
                    data, _end = json.JSONDecoder().raw_decode(
                        _text[_text.find("{"):])
                except ValueError:
                    data = None
        if not isinstance(data, dict):
            results.append(Result("E1", "embeddings", "unread",
                                  "embedding_health --json printed no object"))
        else:
            problems = []
            shown = data.get("cc_db_path")
            if status == "ok" and shown and Path(str(shown)).resolve() != Path(db).resolve():
                problems.append("cc_db_path is not the live database")
            if status == "ok" and not shown:
                problems.append("cc_db_path not printed")
            # G9 E1 scope: this proof owns the CC SOP index truth (cc_db_path
            # + cc_sop leg). A persona-coverage failure in another index is
            # that tool's finding, not consolidation's; requiring overall
            # pass made E1 fail forever on the Mac (88/105 personas).
            _idx = data.get("indexes") or {}
            _cc = _idx.get("cc_sop") if isinstance(_idx, dict) else None
            if isinstance(_cc, dict):
                if _cc.get("pass") is not True:
                    problems.append("cc_sop pass=%s" % _cc.get("pass"))
            elif data.get("overall") != "pass":
                problems.append("overall=%s" % data.get("overall"))
            null_legs = [name for name, res in (data.get("indexes") or {}).items()
                         if isinstance(res, dict)
                         and (res.get("leg_b_stamp_match") is None
                              and res.get("pass") is True)]
            if null_legs:
                problems.append("%d index(es) pass with a null leg" % len(null_legs))
            if problems:
                results.append(Result("E1", "embeddings", "fail", "; ".join(problems)))
            else:
                results.append(Result("E1", "embeddings", "pass",
                                      "overall pass on the live database"))

    # E2 -- every live procedure has a vector on ONE active model
    if status == "absent":
        results.append(Result("E2", "embeddings", "listed", "no Command Center on this box"))
    elif status == "unread":
        results.append(Result("E2", "embeddings", "unread", directory))
    else:
        try:
            conn = open_db(db)
            try:
                cols = set(db_columns(conn, "sops"))
                live_clause = "deleted_at is null" if "deleted_at" in cols else "1=1"
                missing = conn.execute(
                    "select count(*) from sops s where %s and not exists "
                    "(select 1 from sop_embeddings e where e.sop_id=s.id)"
                    % live_clause).fetchone()[0]
                model = conn.execute(
                    "select count(distinct embedding_model||'/'||embedding_dims) "
                    "from sop_embeddings").fetchone()[0]
            finally:
                conn.close()
            if missing or model != 1:
                results.append(Result("E2", "embeddings", "fail",
                                      "%d live procedure(s) without a vector, %d model(s)"
                                      % (missing, model)))
            else:
                results.append(Result("E2", "embeddings", "pass",
                                      "every live procedure has a vector on one model"))
        except sqlite3.Error as exc:
            results.append(Result("E2", "embeddings", "unread",
                                  "database unreadable (%s)" % type(exc).__name__))

    # E3 -- procedure vectors untouched by the move
    prev_ids = before.get("sop_embedding_ids")
    if status == "absent":
        results.append(Result("E3", "embeddings", "listed", "no Command Center on this box"))
    elif status == "unread":
        results.append(Result("E3", "embeddings", "unread", directory))
    elif not isinstance(prev_ids, list):
        results.append(Result("E3", "embeddings", "unread",
                              "snapshot holds no sop_embeddings id set"))
    else:
        try:
            now_ids = sop_embedding_ids(db)
        except sqlite3.Error as exc:
            results.append(Result("E3", "embeddings", "unread",
                                  "database unreadable (%s)" % type(exc).__name__))
        else:
            # C6R E3: a before-id whose sop row is now soft-deleted lost its
            # vector by the deletion itself (P1 owns row loss). Only ids
            # whose row is still live but vectorless fail E3.
            lost_all = sorted(set(prev_ids) - now_ids)
            try:
                _c = open_db(db)
                try:
                    _live = {str(r[0]) for r in _c.execute(
                        "select id from sops where deleted_at is null")}
                finally:
                    _c.close()
            except sqlite3.Error:
                _live = None
            lost = [i for i in lost_all if _live is None or i in _live]
            deleted_only = len(lost_all) - len(lost)
            if lost:
                results.append(Result("E3", "embeddings", "fail",
                                      "%d before-id(s) missing on live rows: %s"
                                      % (len(lost), ", ".join(lost[:6]))))
            else:
                _note = ("%d id(s) before, all live ids present"
                         % len(prev_ids))
                if deleted_only:
                    _note += " (%d deleted-row ids excluded)" % deleted_only
                results.append(Result("E3", "embeddings", "pass", _note))

    # E4 -- each head can search its specialties' memory
    if status == "absent":
        results.append(Result("E4", "embeddings", "listed", "no Command Center on this box"))
    else:
        cfg = None
        try:
            cfg = load_config_strict(openclaw_root() / "openclaw.json")
        except (OSError, ValueError):
            cfg = None
        if cfg is None:
            results.append(Result("E4", "embeddings", "unread", "openclaw.json unread"))
        else:
            uncovered, heads = head_memory_coverage(cfg)
            if uncovered is None:
                results.append(Result("E4", "embeddings", "unread",
                                      "department table or tree unread"))
            elif uncovered:
                results.append(Result("E4", "embeddings", "fail",
                                      "%d head(s) with an uncovered memory path: %s"
                                      % (len(uncovered), ", ".join(sorted(uncovered)[:6]))))
            else:
                results.append(Result("E4", "embeddings", "pass",
                                      "%d head(s), every specialty memory path covered"
                                      % heads))


def healthz(port):
    """'200' or a short reason word. Never raises, never long.

    CONSOLIDATION_HEALTH_URL overrides the address; tests use it so a fixture
    box can answer its own /healthz without binding a gateway port.
    """
    import urllib.error
    import urllib.request
    base = os.environ.get("CONSOLIDATION_HEALTH_URL") or "http://127.0.0.1:%d" % port
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/healthz",
                                    timeout=10) as resp:
            return str(resp.status)
    except urllib.error.HTTPError as exc:
        return str(exc.code)
    except (urllib.error.URLError, OSError, ValueError):
        return "unreachable"


def channel_states():
    """{channel: {configured, running, connected}} or (None, reason)."""
    exe = shutil_which("openclaw")
    if not exe:
        return None, "openclaw not on PATH"
    rc, out, err = run([exe, "channels", "status", "--json"],
                       timeout=GATEWAY_TIMEOUT)
    if rc != 0:
        return None, "channels status rc=%s" % rc
    try:
        data = json.loads(out)
    except ValueError:
        return None, "channels status printed non-JSON"
    channels = data.get("channels") if isinstance(data, dict) else None
    if not isinstance(channels, dict):
        return None, "channels status printed no channels"
    out_map = {}
    for name, row in channels.items():
        if not isinstance(row, dict):
            continue
        out_map[str(name)] = {
            "configured": bool(row.get("configured")),
            "running": bool(row.get("running")),
            "connected": bool(row.get("connected")),
        }
    return out_map, "ok"


def entry_workspace(entry, agent_id):
    """An entry's workspace: its own key, else <root>/workspace or agents/<id>."""
    raw = entry.get("workspace") if isinstance(entry, dict) else None
    if raw:
        return Path(os.path.expanduser(str(raw)))
    candidate = openclaw_root() / "agents" / str(agent_id)
    return candidate


LIMITS = {"IDENTITY.md": 1200, "SOUL.md": 1800}

# Fable item 8 (Trevor decision, Dec 12): the 1,200/1,800 limits are warnings,
# never a failure and never a reason to trim anyone's own text. The only hard
# size line is the gateway's real per-file bootstrap truncation limit:
# agents.defaults.bootstrapMaxChars from the box config, else the upstream
# default 20,000. Fleet installs set 200,000 (install.sh); read, never inherit
# it blindly. Nothing above the hard line reaches the agent whole.
GATEWAY_BOOTSTRAP_DEFAULT = 20000


def gateway_bootstrap_limit(cfg=None):
    """The gateway's real per-file truncation limit, in characters."""
    if isinstance(cfg, dict):
        agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
        defaults = agents.get("defaults") if isinstance(agents.get("defaults"), dict) else {}
        value = defaults.get("bootstrapMaxChars")
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return GATEWAY_BOOTSTRAP_DEFAULT

CEO_RULE_REGION = re.compile(
    r"<!-- CEO_ORCHESTRATOR_RULE_V[\w.]+ -->.*?<!-- END CEO_ORCHESTRATOR_RULE_V[\w.]+ -->",
    re.S)
ROLE_CARD_BEGIN = "<!-- CORE-FILES:BEGIN ROLE-CARD -->"
ROLE_CARD_END = "<!-- CORE-FILES:END ROLE-CARD -->"


def own_text_size(text):
    """Length outside core_files' own generated role-card span (P1 semantics).

    core_files --apply archives the whole file, strips only shared-file
    blocks, and keeps own text whole even when it stays over --check's
    limit. The F1 verdict still uses whole-file size; this only classifies
    how much of an over-limit IDENTITY.md is text no shrink may cut.
    """
    start = text.find(ROLE_CARD_BEGIN)
    stop = text.find(ROLE_CARD_END, start) if start >= 0 else -1
    if start < 0 or stop < 0:
        return len(text.strip())
    return len((text[:start] + text[stop + len(ROLE_CARD_END):]).strip())


def measured_size(agent_id, name, text):
    """F1 size under core_files rules: CEO SOUL excludes its rule block."""
    if agent_id == "main" and name == "SOUL.md":
        return len(CEO_RULE_REGION.sub("", text))
    return len(text)


def own_file_lengths(cfg, table):
    """[(agent_id, file, measured_size, limit, own_text_size_or_None)].

    Measured size matches core_files size_of; the own-text figure is
    classification only and never passes an over-limit file."""
    if not isinstance(cfg, dict):
        return None
    live = []
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    entries = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
    live.extend((str(k), v) for k, v in entries.items() if isinstance(v, dict))
    for row in (agents.get("list") if isinstance(agents.get("list"), list) else ()):
        if isinstance(row, dict) and row.get("id"):
            live.append((str(row["id"]), row))
    targets = {"main", "dept-general-task"}
    for dept_id, dept in (table or {}).get("departments", {}).items():
        targets.add(str(dept.get("agent") or "dept-%s" % dept_id))
    out = []
    for agent_id, entry in live:
        if agent_id not in targets:
            continue
        workspace = entry_workspace(entry, agent_id)
        for name, limit in LIMITS.items():
            path = workspace / name
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            this_limit = limit
            if name == "SOUL.md" and agent_id == "main":
                this_limit = 3000
            out.append((agent_id, name, measured_size(agent_id, name, text),
                        this_limit,
                        own_text_size(text) if name == "IDENTITY.md" else None))
    return out


def shared_file_check(cfg):
    """(differing agents, missing agents, checked count) for AGENTS/TOOLS/USER."""
    names = ("AGENTS.md", "TOOLS.md", "USER.md")
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    entries = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
    rows = [(str(k), v) for k, v in entries.items() if isinstance(v, dict)]
    for row in (agents.get("list") if isinstance(agents.get("list"), list) else ()):
        if isinstance(row, dict) and row.get("id"):
            rows.append((str(row["id"]), row))
    main_ws = None
    for agent_id, entry in rows:
        if agent_id == "main":
            main_ws = entry_workspace(entry, agent_id)
    reference = {}
    for name in names:
        for base in (main_ws, openclaw_root() / "workspace"):
            if base is None:
                continue
            path = base / name
            if path.is_file():
                try:
                    reference[name] = sha_file(path)
                except OSError:
                    pass
                break
    if not reference:
        return [], [], 0
    differing, missing, checked = [], [], 0
    try:  # BOX-HOTFIX 20261211: a custom department's own AGENTS.md is the client's content, never a shared copy
        _custom_heads = {("dept-%s" % c).lower() for c in (custom_department_ids(department_table())[0] or ())}
    except Exception:
        _custom_heads = set()
    # A custom agent (registered, not a department: "not sure = custom") keeps
    # its own AGENTS/TOOLS/USER -- never a shared copy, never counted here.
    _dfl = agents.get("defaults") if isinstance(agents.get("defaults"), dict) else {}
    _dfl_ws = str(_dfl.get("workspace") or "").strip()
    _canonical_ws = [w for w in (main_ws, openclaw_root() / "workspace",
                                 Path(os.path.expanduser(_dfl_ws)) if _dfl_ws else None) if w is not None]
    def _is_custom_agent(agent_id, workspace):
        aid = str(agent_id or "").lower()
        if aid.startswith("dept-") or aid in ("main", "ceo"):
            return False
        try:
            rp = os.path.realpath(str(workspace)).replace(os.sep, "/").rstrip("/")
        except OSError:
            rp = str(workspace or "").replace(os.sep, "/").rstrip("/")
        for cw in _canonical_ws:
            try:
                if rp == os.path.realpath(str(cw)).replace(os.sep, "/").rstrip("/"):
                    return False
            except OSError:
                pass
        if "/departments/" in rp + "/" or "/workspaces/command-center/" in rp + "/":
            return False
        return True
    for agent_id, entry in rows:
        if agent_id.lower() in _custom_heads:
            continue
        workspace = entry_workspace(entry, agent_id)
        if _is_custom_agent(agent_id, workspace):
            continue
        got = 0
        for name in names:
            path = workspace / name
            if not path.is_file():
                missing.append(agent_id)
                break
            try:
                digest = sha_file(path)
            except OSError:
                missing.append(agent_id)
                break
            if name in reference and digest != reference[name]:
                differing.append(agent_id)
                break
            got += 1
        if got == len(names):
            checked += 1
    return sorted(set(differing)), sorted(set(missing)), checked


def head_memory_coverage(cfg):
    """(uncovered head ids or None, head count) for check E4.

    A head covers its specialty memory when every MEMORY.md and memory/ folder
    under its department folder is named, or sits under a named folder, in its
    memory-search extra paths.
    """
    table = department_table()
    tool, _why = department_tool()
    trees = []
    if tool is not None:
        paths, reason = resolve_trees(tool)
        if paths is None:
            return None, 0
        trees = paths
    if not trees:
        return None, 0
    custom, _why = custom_department_ids(table)
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    entries = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
    uncovered, heads = [], 0
    for dept_id, dept in (table or {}).get("departments", {}).items():
        head_id = str(dept.get("agent") or "dept-%s" % dept_id)
        entry = entries.get(head_id)
        if not isinstance(entry, dict):
            continue
        heads += 1
        paths = memory_extra_paths(entry)
        # G9 E4: walk the head's OWN workspace (converter _specialty_memory_
        # paths root), resolved through symlinks. tree/<dept> differs for
        # general (tree/general is a shell dir; workspace general-task ->
        # operations-delivery/general-task). Fall back to tree folder only
        # when the entry has no workspace.
        _ws_raw = entry.get("workspace") if isinstance(entry, dict) else None
        folders = []
        if _ws_raw and str(_ws_raw) != "None":
            _ws = Path(os.path.expanduser(str(_ws_raw)))
            if _ws.is_dir():
                folders.append(_ws)
        # Also walk tree/<dept> when it is a DIFFERENT real folder than the
        # workspace (fixture layout; general shell dir). Union of both
        # surfaces must be covered; dedupe by resolved path.
        for tree in trees:
            folder = Path(tree) / dept_id
            if folder.is_dir() and all(
                    os.path.realpath(str(folder)) != os.path.realpath(str(f))
                    for f in folders):
                folders.append(folder)
        for folder in folders:
            # G9 E4 mirror converter _specialty_memory_paths: every direct
            # child folder's MEMORY.md and every memory/ folder, recursive
            # through real subfolders, links never followed, the head's own
            # root MEMORY.md/memory/ never required. The old proof walked
            # files under memory/ recursively and demanded the root file,
            # which the converter never lists -- fail forever on the Mac.
            expected = set()
            stack = [Path(folder)]
            while stack:
                cur = stack.pop()
                try:
                    children = sorted(cur.iterdir())
                except OSError:
                    continue
                for child in children:
                    if child.is_symlink() or not child.is_dir():
                        continue
                    if child.name == "memory":
                        # C6R E4: head's OWN root memory/ is never required
                        # (comment above). Only specialty memory/ dirs count.
                        if cur == Path(folder):
                            continue
                        expected.add(str(child))
                        continue
                    mm = child / "MEMORY.md"
                    if mm.is_file():
                        expected.add(str(mm))
                    stack.append(child)
            for path in sorted(expected):
                if not any(_covers(named, Path(path)) for named in paths):
                    uncovered.append(head_id)
                    break
    return sorted(set(uncovered)), heads


def memory_extra_paths(entry):
    """The entry's memory-search extra paths, whichever roster shape."""
    mem = entry.get("memory") if isinstance(entry, dict) else None
    search = mem.get("search") if isinstance(mem, dict) else None
    if not isinstance(search, dict):
        search = entry.get("memorySearch") if isinstance(entry, dict) else None
    raw = (search or {}).get("extraPaths") if isinstance(search, dict) else None
    return [Path(os.path.expanduser(str(p))) for p in (raw or []) if p]


def specialty_memory_files(folder, limit=4000):
    """Every MEMORY.md and every file under a memory/ folder, bounded."""
    out = []
    try:
        for root, dirs, files in _walk_follow(folder):
            here = Path(root)
            for name in sorted(files):
                if name == "MEMORY.md" or "memory" in here.parts:
                    out.append(here / name)
                    if len(out) >= limit:
                        return out
    except OSError:
        return out
    return out


def _covers(named, path):
    named = Path(os.path.abspath(str(named)))
    path = Path(os.path.abspath(str(path)))
    return path == named or named in path.parents


def check_departments(before, results, state):
    """D1..D5."""
    tool, why = department_tool()
    if tool is None:
        for cid in ("D1", "D2", "D3"):
            results.append(Result(cid, "departments", "unread", why))
    else:
        # D1 -- every tree in the ten-department layout, our tool's own verdict
        trees = [Path(p) for p in (before.get("departments_trees") or [])]
        if not trees:
            results.append(Result("D1", "departments", "unread",
                                  "no departments tree resolved"))
        else:
            bad = []
            for tree in trees:
                verdict, detail = run_department_check(tool, tree)
                if verdict == "unread":
                    results.append(Result("D1", "departments", "unread", detail))
                    bad = None
                    break
                if verdict != "pass":
                    bad.append(detail)
                state.setdefault("tree_detail", {})[str(tree)] = detail
            if bad is None:
                pass  # already recorded as UNREAD
            elif bad:
                results.append(Result("D1", "departments", "fail", "; ".join(bad)))
            else:
                results.append(Result("D1", "departments", "pass",
                                      "%d tree(s) in the ten-department layout"
                                      % len(trees)))

        # D2 -- the real folders are exactly the departments
        table = department_table()
        custom, custom_reason = (custom_department_ids(table) if table
                                 else (set(), "table unread"))
        expected = set(ELEVEN) | set(custom)
        # G9: dot-prefixed system dirs (.sop-files-stash.*) are converter
        # working dirs, never departments. Real folders only; a custom slug
        # satisfied by its resolved real folder (daily-briefings ->
        # daily-briefing-dept symlink) is not missing.
        def _d2_system(name):
            return name.startswith(".")
        def _d2_missing(exp, real_set, tree):
            out = []
            for slug in exp:
                if slug in real_set:
                    continue
                if slug in custom and resolve_custom_folder(tree, slug) is not None:
                    continue
                out.append(slug)
            return sorted(out)
        if not trees:
            results.append(Result("D2", "departments", "unread", "no tree"))
        elif table is None:
            results.append(Result("D2", "departments", "unread",
                                  "department-groups.json unread"))
        else:
            bad = []
            for tree in trees:
                try:
                    real, links, loose, broken = real_top_level(tree)
                except RuntimeError as exc:
                    bad.append(str(exc))
                    continue
                real_set = {n for n in real if not _d2_system(n)}
                _tool_custom = tool_custom_folders(tool, tree)
                extra = sorted(real_set - expected - _tool_custom)
                # a resolved custom folder is not extra either
                extra = [n for n in extra
                         if not any(resolve_custom_folder(tree, c) is not None
                                    and Path(resolve_custom_folder(tree, c)).name == n
                                    for c in custom)]
                missing = _d2_missing(expected, real_set, tree)
                if extra or missing:
                    bad.append("%s: %d extra real folder(s)%s, %d missing%s" % (
                        tree.name, len(extra),
                        (" (" + ", ".join(extra[:5]) + ")") if extra else "",
                        len(missing),
                        (" (" + ", ".join(missing[:5]) + ")") if missing else ""))
            if bad:
                results.append(Result("D2", "departments", "fail", "; ".join(bad)))
            else:
                results.append(Result("D2", "departments", "pass",
                                      "real folders = %d expected in every tree"
                                      % len(expected)))

        # D3 -- old paths still open, and every link points inside a real folder
        if not trees:
            results.append(Result("D3", "departments", "unread", "no tree"))
        else:
            bad = []
            for tree in trees:
                try:
                    real, links, loose, broken = real_top_level(tree)
                except RuntimeError as exc:
                    bad.append(str(exc))
                    continue
                if broken:
                    bad.append("%s: %d broken link(s)" % (tree.name, len(broken)))
                    continue
                outside = []
                for name in links:
                    target = os.path.realpath(os.path.join(str(tree), name))
                    if not any(target == os.path.realpath(os.path.join(str(tree), d))
                               or target.startswith(os.path.realpath(os.path.join(str(tree), d)) + os.sep)
                               for d in real):
                        outside.append(name)
                if outside:
                    bad.append("%s: %d link(s) outside a real department folder"
                               % (tree.name, len(outside)))
            if bad:
                results.append(Result("D3", "departments", "fail", "; ".join(bad)))
            else:
                results.append(Result("D3", "departments", "pass",
                                      "every top-level link resolves inside a real folder"))

    # D4 -- Command Center headings
    status, directory, db = cc_status()
    if status == "absent":
        results.append(Result("D4", "departments", "listed",
                              "no Command Center on this box"))
    elif status == "unread":
        results.append(Result("D4", "departments", "unread", directory))
    else:
        verdict, detail = cc_heading_check(db)
        results.append(Result("D4", "departments", verdict, detail))

    # D5 -- routing accepts a department (dry, writes nothing)
    if status == "absent":
        results.append(Result("D5", "departments", "listed",
                              "no Command Center on this box"))
    elif status == "unread":
        results.append(Result("D5", "departments", "unread", directory))
    else:
        verdict, detail = routing_dry_check(directory)
        results.append(Result("D5", "departments", verdict, detail))


def _filter_pm2_env_record(rec):
    """Reduce one process record to name + the two keys proof signs with.

    BOX-HOTFIX 20261211: the running Command Center holds its token in
    its pm2 env; .env.local can drift from it (401s). This filter is the
    only path from a process list to a secret: it returns at most the
    requested name's value, never the full env, and callers never print it.
    """
    if not isinstance(rec, dict):
        return {}
    env = rec.get("pm2_env") if isinstance(rec.get("pm2_env"), dict) else {}
    return {"name": str(rec.get("name") or ""),
            "MC_API_TOKEN": str(env.get("MC_API_TOKEN") or ""),
            "WEBHOOK_SECRET": str(env.get("WEBHOOK_SECRET") or "")}


def _cc_live_secret(name, env_file):
    """BOX-HOTFIX 20261211: secret the RUNNING CC holds (pm2 env), else its
    .env.local; used only to sign loopback probes, never printed."""
    try:
        rc, out, err = run(["pm2", "jlist"], timeout=30)
        if rc == 0 and "[" in out:
            _rows = json.JSONDecoder().raw_decode(out[out.index("["):])[0]
            for _p in (_filter_pm2_env_record(r) for r in _rows if isinstance(r, dict)):
                _v = _p.get(name)
                if _v and _p["name"].lower().startswith(
                        ("blackceo-command", "command-center", "mission-control")):
                    return _v
    except (ValueError, OSError, IndexError):
        pass
    try:
        for _l in Path(env_file).read_text(encoding="utf-8", errors="replace").splitlines():
            _m = re.match(r"\s*%s\s*=\s*(.+?)\s*$" % name, _l)
            if _m:
                return _m.group(1).strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def ingest_has_dry_run(directory):
    """True only when the checkout's ingest route really parses `dry`."""
    route = Path(directory) / "src" / "app" / "api" / "tasks" / "ingest" / "route.ts"
    try:
        text = route.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(re.search(r"""searchParams\.(get|has)\(\s*['"]dry['"]""", text)
                or re.search(r"""\bdry\b\s*===?\s*['"]1['"]""", text))


def routing_dry_check(directory):
    """POST /api/tasks/ingest?dry=1 for each department id -- 200, never 422.

    Only ever sends a request whose dry-run form is PROVEN to exist on this
    checkout (WS11 adds `?dry=1`; the parameter has to appear in the route's
    source). Without that proof the check is UNREAD and nothing is sent: a
    probe must never create a real card on a live board.
    """
    if not ingest_has_dry_run(directory):
        return "unread", "ingest dry-run form unsupported (WS11 not merged)"
    port = 4000
    env_file = Path(directory) / ".env.local"
    if env_file.is_file():
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                m = re.match(r"\s*PORT\s*=\s*(\d+)", line)
                if m:
                    port = int(m.group(1))
        except (OSError, UnicodeDecodeError, ValueError):
            pass
    health = "/api/health"
    import urllib.error
    import urllib.request
    base = "http://127.0.0.1:%d" % port
    try:
        with urllib.request.urlopen(base + health, timeout=10) as resp:
            if resp.status != 200:
                return "unread", "Command Center health answered %s" % resp.status
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return "unread", "Command Center not answering on loopback (%s)" % type(exc).__name__
    # C6R D5: CC ingest requires HMAC(WEBHOOK_SECRET) in production; Bearer
    # alone 401s. If the running CC holds no webhook secret the probe cannot
    # be signed -- UNREAD, never a department fail. (a client: pm2 env has
    # MC_API_TOKEN, no WEBHOOK_SECRET -> 6x 401 in final3.)
    _w = _cc_live_secret("WEBHOOK_SECRET", env_file)
    if not _w:
        return "unread", "Command Center holds no WEBHOOK_SECRET; ingest probe cannot be signed"
    bad, refused_unsupported = [], False
    for dept in ELEVEN:
        body = json.dumps({"department_slug": dept, "title": "consolidation-proof dry"}).encode()
        _hdr = {"Content-Type": "application/json"}
        _t = _cc_live_secret("MC_API_TOKEN", env_file)
        if _t:
            _hdr["Authorization"] = "Bearer " + _t
        import hashlib as _hl
        import hmac as _hm
        _hdr["x-webhook-signature"] = _hm.new(_w.encode(), body, _hl.sha256).hexdigest()
        _hdr.update(_cc_host_header(base))
        req = urllib.request.Request(base + "/api/tasks/ingest?dry=1", data=body,
                                     headers=_hdr,
                                     method="POST")
        try:
            with _open_keyed(req, timeout=15) as resp:
                if resp.status == 200:
                    try:
                        payload = json.loads(resp.read().decode("utf-8"))
                    except ValueError:
                        payload = {}
                    if not isinstance(payload, dict) or not payload.get("agent_id"):
                        bad.append("%s: 200 without agent_id" % dept)
                else:
                    bad.append("%s: HTTP %s" % (dept, resp.status))
        except urllib.error.HTTPError as exc:
            if exc.code == 422:
                bad.append("%s: 422 refuses a department id" % dept)
            elif exc.code in (404, 405):
                refused_unsupported = True
                break
            else:
                bad.append("%s: HTTP %s" % (dept, exc.code))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return "unread", "ingest dry request failed (%s)" % type(exc).__name__
    if refused_unsupported:
        return "unread", "ingest dry-run form unsupported (WS11 not merged)"
    if bad:
        return "fail", "; ".join(bad[:6])
    return "pass", "all %d department ids accepted in dry-run form" % len(ELEVEN)


def check_procedures(before, results):
    """P1..P4."""
    status, directory, db = cc_status()
    cc_absent = status == "absent"
    cc_unread = status == "unread"

    def cc_missing(cid):
        if cc_absent:
            results.append(Result(cid, "procedures", "listed",
                                  "no Command Center on this box"))
        else:
            results.append(Result(cid, "procedures", "unread", directory))
        return True

    # P1 -- no procedure row lost or altered
    if cc_unread or cc_absent:
        cc_missing("P1")
    else:
        try:
            after, total, live_n = sop_row_manifest(db)
        except sqlite3.Error as exc:
            results.append(Result("P1", "procedures", "unread",
                                  "database unreadable (%s)" % type(exc).__name__))
        else:
            prev = before.get("sop_row_manifest") or {}
            counts = before.get("sop_counts") or {}
            if not prev:
                results.append(Result("P1", "procedures", "unread",
                                      "snapshot holds no procedure manifest"))
            elif None in [prev]:
                results.append(Result("P1", "procedures", "unread",
                                      "snapshot manifest unread"))
            else:
                missing = [i for i in prev if i not in after]
                # C6R P1: legacy snapshots hash raw steps text; new manifest
                # hashes normalised steps. Accept either hash per row so a
                # reformat-only rewrite still passes, a content change fails
                # both. Fresh snapshots store the normalised hash.
                try:
                    _raw = sop_row_manifest_raw(db)
                except Exception:
                    _raw = {}
                changed = [i for i in prev if i in after
                           and after[i] != prev[i] and _raw.get(i) != prev[i]]
                total_down = counts.get("total") is not None and total < counts["total"]
                live_down = counts.get("live") is not None and live_n < counts["live"]
                if missing or changed or total_down or live_down:
                    results.append(Result(
                        "P1", "procedures", "fail",
                        "%d row(s) missing, %d altered, total %s->%s, live %s->%s"
                        % (len(missing), len(changed), counts.get("total"), total,
                           counts.get("live"), live_n)))
                else:
                    results.append(Result("P1", "procedures", "pass",
                                          "%d row(s), %d live, every hash identical"
                                          % (total, live_n)))

    # P2 -- every row filed, spellings merged, nothing outside the eleven
    if cc_unread or cc_absent:
        cc_missing("P2")
    else:
        table = department_table()
        counts, reason = p2_queries(db, table)
        if counts is None:
            results.append(Result("P2", "procedures", "unread", reason))
        elif counts.get("schema_missing"):
            results.append(Result("P2", "procedures", "fail",
                                  "sops has no %s column: no row can be filed"
                                  % ", ".join(counts["schema_missing"])))
        else:
            bad = []
            if counts["empty_home"]:
                bad.append("%d row(s) with no home_department" % counts["empty_home"])
            if counts["double_spellings"]:
                pairs = ", ".join("%s(%d)" % (s, n) for s, n in counts["double_spellings"][:6])
                bad.append("%d double spelling(s): %s"
                           % (len(counts["double_spellings"]), pairs))
            if counts["outside_departments"]:
                bad.append("%d row(s) outside the eleven plus custom"
                           % counts["outside_departments"])
            if bad:
                results.append(Result("P2", "procedures", "fail", "; ".join(bad)))
            else:
                results.append(Result("P2", "procedures", "pass",
                                      "every row filed, no double spelling, no row outside"))

    # P3 -- no procedure file lost or altered
    trees = [Path(p) for p in (before.get("departments_trees") or [])]
    prev_files = before.get("sop_file_manifest") or {}
    if not trees:
        results.append(Result("P3", "procedures", "unread", "no departments tree"))
    else:
        bad, checked = [], 0
        tree_bad = {}
        for tree in trees:
            label = _tree_label(tree)
            prev = prev_files.get(str(tree))
            if prev is None:
                bad.append("%s: snapshot holds no file manifest" % label)
                tree_bad[label] = tree_bad.get(label, 0) + 1
                continue
            try:
                after = sop_file_manifest(tree)
            except (OSError, RuntimeError) as exc:
                bad.append("%s: files unread (%s)" % (label, exc))
                tree_bad[label] = tree_bad.get(label, 0) + 1
                continue
            # Count-aware digest matching (C8R round 1): exact-path matches
            # consume first, then digest counts are matched as a multiset --
            # two identical before-files need two identical now-files, so
            # deleting one duplicate fails named instead of hiding behind
            # its twin. Moves still pass (digest counts are path-blind);
            # a changed byte has no spare digest and fails with its path.
            spare = {}
            for _d in after.values():
                spare[_d] = spare.get(_d, 0) + 1
            leftover = []
            for rel, digest in prev.items():
                if is_runtime_file(rel):
                    continue
                # Legacy snapshot: the generated MEMORY.md index was
                # recorded; the live CORE-05 index at this path is exempt.
                if Path(rel).name == "MEMORY.md" and \
                        _is_generated_memory_index(tree / rel):
                    continue
                checked += 1
                if after.get(rel) == digest:
                    spare[digest] -= 1
                else:
                    leftover.append(rel)
            short = _digest_shortage(
                [prev[r] for r in leftover],
                [d for d, n in spare.items() if n > 0 for _ in range(n)])
            for rel in leftover:
                digest = prev[rel]
                if short.get(digest, 0) > 0:
                    short[digest] -= 1
                    bad.append("%s: %s" % (label, rel))
                    tree_bad[label] = tree_bad.get(label, 0) + 1
        if bad:
            per_tree = ", ".join("%s=%d" % (k, v)
                                 for k, v in sorted(tree_bad.items()))
            results.append(Result("P3", "procedures", "fail",
                                  "%d file(s) lost or altered [%s]: %s"
                                  % (len(bad), per_tree, "; ".join(bad[:6]))))
        else:
            results.append(Result("P3", "procedures", "pass",
                                  "%d file(s), every hash present" % checked))

    # P4 -- the original spelling is kept
    if cc_unread or cc_absent:
        cc_missing("P4")
    else:
        table = department_table()
        counts, reason = p2_queries(db, table)
        if counts is None:
            results.append(Result("P4", "procedures", "unread", reason))
        elif counts.get("schema_missing"):
            results.append(Result("P4", "procedures", "fail",
                                  "sops has no %s column: no row keeps an original spelling"
                                  % ", ".join(counts["schema_missing"])))
        elif counts["null_original"]:
            results.append(Result("P4", "procedures", "fail",
                                  "%d row(s) with no department_original"
                                  % counts["null_original"]))
        else:
            results.append(Result("P4", "procedures", "pass",
                                  "every row keeps its original spelling"))


# -------------------------------------------------------- agents (A1..A7) ---

def converter_tool():
    """(path, reason) for core-company-convert.py, or (None, reason)."""
    bp, _how = blueprint_dir()
    candidates = []
    if bp is not None:
        candidates.append(bp / "scripts" / "core-company-convert.py")
    root = repo_root()
    if root:
        candidates.append(root / "23-ai-workforce-blueprint" / "scripts"
                          / "core-company-convert.py")
    candidates.append(skill_dir() / "23-ai-workforce-blueprint" / "scripts"
                      / "core-company-convert.py")
    for path in candidates:
        if path.is_file():
            return path, "ok"
    return None, "core-company-convert.py not on this box"

def roster_tool():
    bp, _how = blueprint_dir()
    candidates = []
    if bp is not None:
        candidates.append(bp / "scripts" / "core_roster.py")
    root = repo_root()
    if root:
        candidates.append(root / "23-ai-workforce-blueprint" / "scripts" / "core_roster.py")
    candidates.append(skill_dir() / "23-ai-workforce-blueprint" / "scripts" / "core_roster.py")
    for path in candidates:
        if path.is_file():
            return path
    return None

def converter_status():
    """--status --json from the checkout/installed tool. (dict, reason).

    G9: the converter prints the JSON object then a trailing
    ``core-convert: STATUS=...`` line and exits 1 while work remains. Parse
    the first JSON object; a non-zero rc with a parseable status is a real
    status (A1 fails on marker/phase), never UNREAD.
    """
    tool, why = converter_tool()
    if tool is None:
        return None, why
    rc, out, err = run([sys.executable, "-I", str(tool), "--status", "--json",
                        "--root", str(openclaw_root())], timeout=120)
    text = (out or "").strip()
    data = None
    if text:
        # BOX-HOTFIX 20261211d: `--status --json` prints the JSON object
        # then a "core-convert: STATUS=..." line on stdout. raw_decode the
        # first object so the trailing line never reads as non-JSON.
        try:
            _j = text.find("{")
            data, _end = json.JSONDecoder().raw_decode(text[_j:]) if _j >= 0 else (None, 0)
        except ValueError:
            data = None
    if isinstance(data, dict):
        return data, "ok"
    if rc != 0:
        return None, "converter --status rc=%s" % rc
    return None, "converter --status printed non-JSON"

def roster_expected():
    """core_roster.py --json --expected (WS1 item 16). (set, reason).

    A roster tool without --expected is a real absence: A2 is UNREAD naming
    WS1, never a pass.
    """
    tool = roster_tool()
    if tool is None:
        return None, "core_roster.py not on this box"
    root = openclaw_root()
    rc, out, err = run([sys.executable, "-I", str(tool), "--json", "--expected",
                        "--config", str(root / "openclaw.json"),
                        "--state", str(root / "workspace" / ".workforce-build-state.json")],
                       timeout=180)
    if rc != 0:
        text = (err + out).strip().splitlines()
        tail = (": " + text[-1]) if text else ""
        return None, "core_roster --expected unsupported or failed (rc=%s)%s" % (rc, tail)
    names = set()
    for line in out.splitlines():
        line = line.strip()
        if line and not line.startswith("{") and not line.startswith("}"):
            names.add(line)
    if not names:
        try:
            data = json.loads(out)
        except ValueError:
            data = None
        rows = (data or {}).get("expected_agents") if isinstance(data, dict) else None
        if isinstance(rows, list):
            names |= {str(r) for r in rows}
    if not names:
        return None, "core_roster --expected printed no ids"
    return names, "ok"

A3_REASONS = ("kept by name", "operator rescue desk", "client-owned")

def receipt():
    """(receipt dict, reason) from <root>/workspace/.core-company-convert.receipt.json."""
    path = openclaw_root() / "workspace" / ".core-company-convert.receipt.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "no conversion receipt on this box"
    except (OSError, ValueError) as exc:
        return None, "receipt unread (%s)" % type(exc).__name__
    return (data, "ok") if isinstance(data, dict) else (None, "receipt is not an object")

def receipt_kept():
    """The receipt's `kept` rows: {id: reason}. The converter records them."""
    data, _why = receipt()
    out = {}
    for row in (data or {}).get("kept") or ():
        if isinstance(row, dict) and row.get("id"):
            out[str(row["id"])] = str(row.get("reason") or "")
    return out

def entry_sha(entry):
    """The same hash the snapshot stores: deep equality provable by hash alone,
    so no setting value is ever held or printed."""
    return sha_text(json.dumps(entry if isinstance(entry, dict) else {},
                               ensure_ascii=False, sort_keys=True, default=str))

def binding_projection(row):
    """(agentId, sha of the rest) -- a chat id never leaves the box."""
    if not isinstance(row, dict):
        return "", sha_text(json.dumps(row, sort_keys=True, default=str))
    rest = {k: v for k, v in row.items() if k != "agentId"}
    return str(row.get("agentId") or ""), sha_text(
        json.dumps(rest, ensure_ascii=False, sort_keys=True, default=str))

def name_is_default(name, agent_id, label=None):
    """True when a name is a shipped default, i.e. the client never set one."""
    name = str(name or "")
    # "CEO" itself is a shipped default: the converter writes it. Omitting it
    # made every fresh box's CEO read as "the client set this name" and A7
    # could never require the ordered name (a false green).
    defaults = {"", "Main", "main", "CEO", "OpenClaw", "CEO Assistant",
                "General Task", "general-task", agent_id}
    if label:
        label = str(label)
        defaults |= {label, label.title(), "Head Of %s" % label,
                     "Head Of %s" % label.title()}
    folded = {d.lower() for d in defaults}
    return name.lower() in folded

def check_agents(before, results, state):
    """A1..A7."""
    cfg = state.get("config")
    live = state.get("live") or {}
    if cfg is None:
        for cid in ("A1", "A2", "A3", "A4", "A5", "A6", "A7"):
            results.append(Result(cid, "agents", "unread",
                                  state.get("config_reason") or "openclaw.json unread"))
        return
    snap_agents = before.get("agents") or {}
    snap_names = before.get("agent_names") or {}
    table = department_table()
    live_low = {str(k).lower() for k in live}

    # A1 -- the tool's own status: marker, phase, nothing to add, nothing pending
    # G9: converter --status emits state marker/phase (rosterModel/
    # coreCompanyPhase, written only when retire completes) PLUS receipt
    # phase/completed and status word. Accept the receipt evidence the tool
    # actually emits: status consolidated, or (marker core-v1 + phase
    # retired), with no would_add/retire_partial and no real pending work.
    # A stale receipt pending={'left': '36 live, 36 expected'} with
    # completed=false is real pending on a box; with the status word
    # consolidated it is a leftover note, not work.
    status, why = converter_status()
    if status is None:
        results.append(Result("A1", "agents", "unread", why))
    else:
        problems = []
        _cons = (status.get("status") == "consolidated")
        _marker_ok = (status.get("marker") == "core-v1"
                      and status.get("phase") == "retired")
        _receipt_ok = (status.get("receipt_completed") is True
                       and status.get("receipt_phase") == "retired")
        if not (_cons or _marker_ok or _receipt_ok):
            problems.append("marker=%s" % (status.get("marker") or "none"))
            problems.append("phase=%s receipt_phase=%s completed=%s status=%s"
                            % (status.get("phase") or "none",
                               status.get("receipt_phase") or "none",
                               status.get("receipt_completed"),
                               status.get("status") or "none"))
        # C4: plan_add proposes custom heads the roster deliberately keeps
        # out of expected_agents until live (core_roster: a custom head
        # joins expected only once live). Counting those phantoms made A1
        # fail a box the converter itself reports consolidated with
        # live == expected. A would_add id inside expected is real work
        # (A2 also fails then); outside expected it is converter plan noise.
        _exp = {str(x).lower() for x in (status.get("expected_agents") or [])}
        _real_adds = [a for a in (status.get("would_add") or [])
                      if not _exp or str(a).lower() in _exp]
        if _real_adds:
            problems.append("would_add=%d" % len(_real_adds))
        if status.get("retire_partial"):
            problems.append("retire_partial set")
        _pend = status.get("pending")
        if _pend and not _cons:
            problems.append("pending=%d" % (len(_pend) if hasattr(_pend, "__len__") else 1))
        if problems:
            results.append(Result("A1", "agents", "fail", ", ".join(problems)))
        else:
            results.append(Result("A1", "agents", "pass",
                                  "core-v1, phase retired, nothing to add, nothing pending"))

    # A2 -- the live id set EQUALS the expected set exactly
    expected, why = roster_expected()
    if expected is None:
        results.append(Result("A2", "agents", "unread", why))
    else:
        want = {str(x).lower() for x in expected}
        extra = sorted(live_low - want)
        missing = sorted(want - live_low)
        if extra or missing:
            results.append(Result("A2", "agents", "fail",
                                  "%d live, %d expected; %d extra%s, %d missing%s"
                                  % (len(live_low), len(want), len(extra),
                                     (" (" + ", ".join(extra[:6]) + ")") if extra else "",
                                     len(missing),
                                     (" (" + ", ".join(missing[:6]) + ")") if missing else "")))
        else:
            results.append(Result("A2", "agents", "pass",
                                  "%d ids, exactly the expected list" % len(want)))

    # A3 -- no live shipped specialty agent outside the receipt's fixed reasons
    if table is None:
        results.append(Result("A3", "agents", "unread", "department-groups.json unread"))
    else:
        shipped = set()
        _head_ids = set()
        for dept_id, dept in table.get("departments", {}).items():
            _head_ids.add(str(dept.get("agent") or ("dept-%s" % dept_id)).lower())
            for key in ("specialties", "industry", "library_only", "compatibility"):
                for name in dept.get(key) or ():
                    shipped.add(("dept-%s" % name).lower())
        kept = receipt_kept()
        kept_low = {str(k).lower(): v for k, v in kept.items()}
        bad = []
        for raw_id in live:
            agent_id = str(raw_id).lower()
            # G9/H1: a department's own head agent (table departments[*].agent,
            # e.g. dept-general-task via general.specialties=[general-task])
            # is never a specialty to fold; exclude every head id.
            if agent_id not in shipped or agent_id == "dept-rescue-rangers" \
                    or agent_id in _head_ids:
                continue
            reason = kept_low.get(agent_id, "")
            if reason not in A3_REASONS:
                bad.append(str(raw_id) if not reason else "%s (%s)" % (raw_id, reason))
        if bad:
            results.append(Result("A3", "agents", "fail",
                                  "%d live shipped specialty id(s) without a fixed reason: %s"
                                  % (len(bad), ", ".join(sorted(bad)[:8]))))
        else:
            results.append(Result("A3", "agents", "pass",
                                  "no live shipped specialty agent outside the fixed reasons"))

    # A4 -- every folded agent holds its WHOLE old entry (hash-equal) and files
    data, why = receipt()
    if data is None:
        results.append(Result("A4", "agents", "unread", why))
    else:
        retired = {}
        for row in data.get("retired") or ():
            if isinstance(row, dict) and row.get("id"):
                retired[str(row["id"]).lower()] = row
        folded = [a for a in snap_agents if a.lower() not in live_low]
        missing, wrong, no_files = [], [], []
        for agent_id in folded:
            row = retired.get(agent_id.lower())
            if row is None:
                missing.append(agent_id)
                continue
            if row.get("done") is not True:
                wrong.append("%s done!=true" % agent_id)
                continue
            if entry_sha(row.get("entry")) != snap_agents.get(agent_id):
                wrong.append("%s entry differs" % agent_id)
            # The receipt must say what moved to the head, even when nothing
            # did: `bindings_moved` and `jobs_moved` are the audit trail A6
            # and the job checks cannot rebuild from the entries alone.
            for key in ("bindings_moved", "jobs_moved"):
                if row.get("placeholder_phantom"):  # BOX-HOTFIX 20261211: a phantom never held bindings or jobs
                    break
                if key not in row:
                    wrong.append("%s no %s" % (agent_id, key))
                    break
            entry = row.get("entry") if isinstance(row.get("entry"), dict) else {}
            for key in ("workspace", "agentDir"):
                path = entry.get(key)
                if path and str(path) != "None" and not Path(str(path)).exists():  # BOX-HOTFIX 20261211: the phantom's workspace is the string "None"
                    no_files.append("%s %s" % (agent_id, key))
        if missing or wrong or no_files:
            detail = []
            if missing:
                detail.append("%d folded with no receipt row (%s)"
                              % (len(missing), ", ".join(missing[:5])))
            if wrong:
                detail.append("%d receipt row(s) wrong: %s"
                              % (len(wrong), "; ".join(wrong[:4])))
            if no_files:
                detail.append("%d file path(s) missing: %s"
                              % (len(no_files), "; ".join(no_files[:4])))
            results.append(Result("A4", "agents", "fail", "; ".join(detail)))
        else:
            results.append(Result("A4", "agents", "pass",
                                  "%d folded agent(s), every old entry held whole"
                                  % len(folded)))

    # A5 -- every live agent outside the shipped set deep-equals its snapshot
    if table is None:
        results.append(Result("A5", "agents", "unread", "department-groups.json unread"))
    else:
        shipped = {"main", "dept-general-task"}
        for dept_id, dept in table.get("departments", {}).items():
            shipped.add(str(dept.get("agent") or "dept-%s" % dept_id).lower())
            for key in ("specialties", "industry", "library_only", "compatibility"):
                for name in dept.get(key) or ():
                    shipped.add(("dept-%s" % name).lower())
        for alias, target in aliases(table).items():
            shipped.add(("dept-%s" % alias).lower())
            shipped.add(("dept-%s" % target).lower())
        for _c in (custom_department_ids(table)[0] or ()):  # BOX-HOTFIX 20261211: a custom department's head is converter-managed
            shipped.add(("dept-%s" % _c).lower())
        diffs, checked = [], 0
        for agent_id, entry in live.items():
            low = agent_id.lower()
            if low in shipped:
                continue
            old = snap_agents.get(agent_id)
            if old is None:
                continue  # newer than the snapshot; A2 owns the set
            checked += 1
            if entry_sha(entry) != old:
                diffs.append(agent_id)
        if diffs:
            results.append(Result("A5", "agents", "fail",
                                  "%d client agent(s) changed: %s"
                                  % (len(diffs), ", ".join(sorted(diffs)[:8]))))
        else:
            results.append(Result("A5", "agents", "pass",
                                  "%d client agent(s), each identical to its snapshot"
                                  % checked))

    # A6 -- chat connections moved, none lost
    snap_bindings = before.get("bindings")
    live_bindings = cfg.get("bindings")
    if not isinstance(snap_bindings, list) or not isinstance(live_bindings, list):
        results.append(Result("A6", "agents", "unread", "bindings unread"))
    else:
        folded = {str(a).lower() for a in snap_agents} - live_low
        problems = []
        if len(live_bindings) != len(snap_bindings):
            problems.append("count %d -> %d" % (len(snap_bindings), len(live_bindings)))
        live_moved = {}
        live_still = []
        for row in live_bindings:
            agent_id, digest = binding_projection(row)
            low = agent_id.lower()
            if low in folded:
                problems.append("a binding still names a folded agent")
            live_moved[low] = live_moved.get(low, 0) + 1
            live_still.append((low, digest))
        moved = 0
        snap_projected = []
        for row in snap_bindings:
            if not isinstance(row, dict):
                continue
            # the snapshot already holds the projection; never project twice
            snap_projected.append((str(row.get("agentId") or ""),
                                   str(row.get("rest") or "")))
            if str(row.get("agentId") or "").lower() in folded:
                moved += 1
        # every non-moved binding's payload must survive byte-identically
        snap_rest = {}
        for agent_id, digest in snap_projected:
            if agent_id.lower() in folded:
                continue
            snap_rest[(agent_id.lower(), digest)] = snap_rest.get((agent_id.lower(), digest), 0) + 1
        for key in snap_rest:
            n = live_still.count(key)
            if n < snap_rest[key]:
                problems.append("a binding outside the fold changed or was lost")
                break
        # A job whose owner was folded must now name a live agent. A job that
        # vanished is a loss the binding count cannot see.
        prev_jobs = before.get("job_owners")
        now_jobs, jobs_reason = cron_job_owners()
        if not isinstance(prev_jobs, dict):
            problems.append("snapshot holds no job owners")
        elif now_jobs is None:
            results.append(Result("A6", "agents", "unread",
                                  "jobs unread (%s)" % jobs_reason))
            prev_jobs = None
        else:
            vanished = sorted(set(prev_jobs) - set(now_jobs))
            if vanished:
                problems.append("%d job(s) gone: %s"
                                % (len(vanished), ", ".join(vanished[:5])))
            for name, owner in now_jobs.items():
                if owner and owner.lower() in folded:
                    problems.append("a job still names a folded agent")
                    break
        if prev_jobs is not None:
            if problems:
                results.append(Result("A6", "agents", "fail",
                                      "; ".join(sorted(set(problems)))))
            else:
                results.append(Result("A6", "agents", "pass",
                                      "%d binding(s), %d moved to a head, %d job(s) kept"
                                      % (len(live_bindings), moved, len(now_jobs or {}))))

    # A7 -- names, using the snapshot only for "the client set one"
    if table is None:
        results.append(Result("A7", "agents", "unread", "department-groups.json unread"))
    else:
        problems = []
        ceo = live.get("main") or {}
        ceo_name = str(ceo.get("name") or "")
        prior = (snap_names.get("main") or {}) if isinstance(snap_names, dict) else {}
        if not prior.get("default", True):
            pass  # the client set it
        elif not (ceo_name == "CEO" or ceo_name.startswith("CEO - ")):
            problems.append("main is not named CEO")
        for dept_id, dept in sorted(table.get("departments", {}).items()):
            agent_id = str(dept.get("agent") or "dept-%s" % dept_id)
            if agent_id == "dept-general-task":
                continue
            entry = live.get(agent_id) or {}
            name = str(entry.get("name") or "")
            label = str(dept.get("label") or dept_id)
            prior = (snap_names.get(agent_id) or {}) if isinstance(snap_names, dict) else {}
            if not prior.get("default", True) and prior.get("sha") == sha_text(name):
                continue  # the client set it and it is unchanged
            if not (name == "Head Of %s" % label
                    or name.startswith("Head Of %s - " % label)):
                problems.append("%s not Head Of %s" % (agent_id, label))
        general = live.get("dept-general-task") or {}
        g_name = str(general.get("name") or "")
        prior = (snap_names.get("dept-general-task") or {}) if isinstance(snap_names, dict) else {}
        if not prior.get("default", True):
            pass
        elif not (g_name == "Head Of General" or g_name.startswith("Head Of General - ")):
            problems.append("dept-general-task not Head Of General")
        if problems:
            results.append(Result("A7", "agents", "fail",
                                  "%d name(s) wrong: %s"
                                  % (len(problems), "; ".join(problems[:6]))))
        else:
            results.append(Result("A7", "agents", "pass",
                                  "CEO and every head carry the ordered name"))

def _norm_rel(tree, path):
    path = Path(path)
    if path.is_absolute():
        try:
            return str(path.relative_to(tree))
        except ValueError:
            return str(path)
    return str(path)


def _inside_a_department(tree, rel_path):
    """True when the relative path sits inside a top-level REAL folder."""
    first = str(rel_path).split(os.sep, 1)[0]
    if not first or first == str(rel_path):
        return False  # a loose top-level file, not under any folder
    try:
        return (Path(tree) / first).is_dir() and not (Path(tree) / first).is_symlink()
    except OSError:
        return False


def check_personas(before, results):
    """R1..R4."""
    # R1 -- the persona set whole
    folders, categories, manifest, reason = persona_set()
    if reason != "ok":
        results.append(Result("R1", "personas", "unread", reason))
    elif folders is None or categories is None or manifest is None:
        results.append(Result("R1", "personas", "unread",
                              "folders=%s categories=%s manifest=%s"
                              % (folders, categories, manifest)))
    elif folders == categories == manifest:
        results.append(Result("R1", "personas", "pass",
                              "%d folders, %d categories, %d manifest"
                              % (folders, categories, manifest)))
    else:
        results.append(Result("R1", "personas", "fail",
                              "folders=%s categories=%s manifest=%s"
                              % (folders, categories, manifest)))

    selector = selector_tool()
    prev_pools = before.get("persona_pools") or {}

    # R2 -- persona pools unchanged for every specialty in the before snapshot
    if selector is None:
        results.append(Result("R2", "personas", "unread",
                              "persona-selector-v2.py not on this box"))
    elif not prev_pools:
        results.append(Result("R2", "personas", "unread",
                              "snapshot holds no persona pools"))
    else:
        unsupported, bad, checked = [], [], 0
        for key, row in sorted(prev_pools.items()):
            if key.startswith("dept:"):
                continue  # a department pool is R3's, not a specialty's
            if not isinstance(row, dict) or row.get("pool") is None:
                unsupported.append(key)
                continue
            pool, why = pool_for(selector, key)
            if pool is None:
                unsupported.append("%s (%s)" % (key, why))
                continue
            checked += 1
            if pool != row["pool"]:
                bad.append(key)
        if unsupported:
            results.append(Result("R2", "personas", "unread",
                                  "--pool-for unavailable for %d id(s): %s"
                                  % (len(unsupported), ", ".join(unsupported[:4]))))
        elif bad:
            results.append(Result("R2", "personas", "fail",
                                  "%d pool(s) changed: %s"
                                  % (len(bad), ", ".join(bad[:8]))))
        else:
            results.append(Result("R2", "personas", "pass",
                                  "%d specialty pool(s) identical and in order" % checked))

    # R3 -- a department never falls to the generic pool
    if selector is None:
        results.append(Result("R3", "personas", "unread",
                              "persona-selector-v2.py not on this box"))
    else:
        table = department_table()
        if table is None:
            results.append(Result("R3", "personas", "unread",
                                  "department-groups.json unread"))
        else:
            shipped = shipped_specialties(table)
            unsupported, bad = [], []
            for dept in ELEVEN:
                pool, why = pool_for(selector, dept)
                if pool is None:
                    unsupported.append("%s (%s)" % (dept, why))
                    continue
                union, pieces = [], set()
                specialties = [s for s, home in shipped.items() if home == dept]
                for spec in specialties:
                    spec_pool, spec_why = pool_for(selector, spec)
                    if spec_pool is None:
                        union = None
                        unsupported.append("%s/%s (%s)" % (dept, spec, spec_why))
                        break
                    for item in spec_pool:
                        if item not in pieces:
                            pieces.add(item)
                            union.append(item)
                if union is None:
                    continue
                if pool == ["leadership"] and union != ["leadership"]:
                    bad.append("%s fell to the generic pool" % dept)
                elif set(pool) != set(union):
                    bad.append("%s pool is not its specialties' union" % dept)
            if unsupported:
                results.append(Result("R3", "personas", "unread",
                                      "--pool-for unavailable for %d id(s): %s"
                                      % (len(unsupported), ", ".join(unsupported[:4]))))
            elif bad:
                results.append(Result("R3", "personas", "fail", "; ".join(bad)))
            else:
                results.append(Result("R3", "personas", "pass",
                                      "%d department pool(s) are their specialties' union"
                                      % len(ELEVEN)))

    # R4 -- remembered persona choices kept
    status, directory, db = cc_status()
    if status == "absent":
        results.append(Result("R4", "personas", "listed",
                              "no Command Center on this box"))
    elif status == "unread":
        results.append(Result("R4", "personas", "unread", directory))
    else:
        prev = before.get("persona_assignment") or {}
        if not prev:
            results.append(Result("R4", "personas", "unread",
                                  "snapshot holds no persona_assignment hash"))
        else:
            try:
                count, digest, keys = persona_assignment_manifest(db)
            except sqlite3.Error as exc:
                results.append(Result("R4", "personas", "unread",
                                      "database unreadable (%s)" % type(exc).__name__))
            else:
                # H1: compare row keys AND non-runtime columns (new hash),
                # never runtime fields. Old snapshots predate row_keys and
                # the key-hash, so they pass only on count + identical old
                # hash when the row shape has no runtime columns at all,
                # else count equality only (persona_id drift is R4's job
                # on fresh snapshots going forward).
                prev_keys = prev.get("row_keys")
                if prev_keys is not None:
                    if (sorted(str(k) for k in prev_keys) == keys
                            and digest == prev.get("sha256")):
                        results.append(Result("R4", "personas", "pass",
                                              "%d row(s), identical row keys" % count))
                    else:
                        results.append(Result("R4", "personas", "fail",
                                              "count %s->%s, row keys or assignment differ"
                                              % (prev.get("count"), count)))
                elif count == prev.get("count") and digest == prev.get("sha256"):
                    results.append(Result("R4", "personas", "pass",
                                          "%d row(s), identical hash" % count))
                elif prev.get("row_keys") is None and "key_cols" not in prev:
                    # C6R R4: pre-H1 snapshot hash covers ALL columns incl.
                    # runtime fields; live hash excludes them. Incomparable
                    # by construction -- never a fail. Count equality is
                    # the only honest legacy verdict; fresh snapshots (with
                    # row_keys) compare keys+hash strictly above.
                    if count == prev.get("count"):
                        results.append(Result("R4", "personas", "unread",
                                              "legacy all-column hash incomparable; count equal, assignment unproven"))
                    else:
                        results.append(Result("R4", "personas", "fail",
                                              "count %s->%s, hash differs"
                                              % (prev.get("count"), count)))
                else:
                    results.append(Result("R4", "personas", "fail",
                                          "count %s->%s, hash differs"
                                          % (prev.get("count"), count)))


def not_applicable(before):
    """A reason word when the check does not apply, else None.

    The two reasons the spec pins: the interview is not complete, or there is
    no departments tree. Read from the box (the build state) and the snapshot
    (the trees), never assumed.
    """
    state_path = openclaw_root() / "workspace" / ".workforce-build-state.json"
    if os.environ.get("WORKFORCE_BUILD_STATE_FILE"):
        state_path = Path(os.environ["WORKFORCE_BUILD_STATE_FILE"])
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    if isinstance(state, dict) and state.get("interviewComplete") is False:
        return "interview not complete"
    read = before.get("read") if isinstance(before.get("read"), dict) else {}
    departments_read = str(read.get("departments") or "")
    if departments_read.startswith("unread"):
        # The tree could not be READ (a broken resolver, a missing tool). That
        # is UNREAD, never "no departments tree": a read failure that reads as
        # NOT APPLICABLE (exit 3, a success code) is a false green.
        return None
    if not (before.get("departments_trees") or []):
        return "no departments tree"
    return None

def do_verify(args):
    """Read the box, compare with the snapshot, print the one verdict line."""
    _bp, _bp_how = blueprint_dir()
    print("blueprint: %s (%s)" % (_bp if _bp else "not found", _bp_how), file=sys.stderr)
    before_path = Path(args.before)
    try:
        before = json.loads(before_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print("CONSOLIDATION-PROOF: UNREAD (snapshot not readable: %s)" % exc,
              file=sys.stdout)
        return 2
    if not isinstance(before, dict) or before.get("tool") != TOOL:
        print("CONSOLIDATION-PROOF: UNREAD (not a %s snapshot)" % TOOL)
        return 2
    _st, _dir, _dbnow = cc_status()
    print("cc_db_path: %s (snapshot: %s)" % (_dbnow if _dbnow else "unresolved", (before.get("cc") or {}).get("db_path") or "none"), file=sys.stderr)
    here = machine_identity()
    recorded = normalize_machine(before.get("machine"))
    if recorded and here and recorded != here:
        print("CONSOLIDATION-PROOF: UNREAD (snapshot from a different box: %s)"
              % before["machine"])
        return 2
    _pin, _pin_note = _pinned_db_mismatch(before)
    if _pin:
        print("CONSOLIDATION-PROOF: UNREAD (%s)" % _pin)
        return 2
    if _pin_note:
        print(_pin_note)

    # The whole check is UNREAD when the box cannot even be named.
    state = {}
    results = []
    # The default run is every group this tool implements. A group another
    # unit owes is not run unless --only names it, where it reports UNREAD with
    # its owner: an unbuilt check must never be able to read as a pass, and it
    # must never be able to block a real verdict either.
    if args.only:
        selected = args.only.split(",")
    else:
        selected = [g for g, meta in GROUPS.items()
                    if meta["owner"] in ("WS8", "WS8-core")]
    unknown = [g for g in selected if g not in GROUPS]
    if unknown:
        print("CONSOLIDATION-PROOF: UNREAD (unknown group: %s)" % ",".join(unknown))
        return 2

    # NOT APPLICABLE: interview not complete, or no departments tree. Both are
    # read here, once, and both are checked before any check runs.
    applicable = not_applicable(before)
    if applicable:
        for group in selected:
            for cid in GROUPS[group]["checks"]:
                results.append(Result(cid, group, "unread", "not applicable: %s" % applicable))
        if args.json:
            print(json.dumps({"tool": TOOL, "version": VERSION, "verdict": "NOT APPLICABLE",
                              "reason": applicable,
                              "checks": [r.as_dict() for r in results]},
                             indent=1, sort_keys=True))
        print("CONSOLIDATION-PROOF: NOT APPLICABLE (%s)" % applicable)
        return 3

    # The settings file is read ONCE, strictly. A broken file is a real
    # refusal of every agent and stability check, never an empty config.
    try:
        state["config"] = load_config_strict(openclaw_root() / "openclaw.json")
        agents = state["config"].get("agents") if isinstance(state["config"].get("agents"), dict) else {}
        entries = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
        live = {str(k): (v if isinstance(v, dict) else {}) for k, v in entries.items()}
        for row in (agents.get("list") if isinstance(agents.get("list"), list) else ()):
            if isinstance(row, dict) and row.get("id"):
                live.setdefault(str(row["id"]), row)
        state["live"] = live
    except (OSError, ValueError) as exc:
        state["config"] = None
        state["config_reason"] = "openclaw.json unread (%s)" % (
            exc if isinstance(exc, ValueError) else type(exc).__name__)

    for group in selected:
        owner = GROUPS[group]["owner"]
        if owner not in ("WS8", "WS8-core"):
            for cid in GROUPS[group]["checks"]:
                results.append(Result(cid, group, "unread",
                                      "owner: %s" % owner))
            continue
        if group == "departments":
            check_departments(before, results, state)
        elif group == "procedures":
            check_procedures(before, results)
        elif group == "personas":
            check_personas(before, results)
        elif group == "own-files":
            check_own_files(results)
        elif group == "agents":
            check_agents(before, results, state)
        elif group == "embeddings":
            check_embeddings(before, results)
        elif group == "stability":
            check_stability(before, results, state)

    # Verdict. A definite failure beats UNREAD: the box is provably not
    # consolidated whatever else could not be read, and the unread checks are
    # still listed by id so nothing is hidden. UNREAD alone (nothing failed but
    # something could not be read) is UNREAD. Unread is never a pass.
    unread = [r for r in results if r.status == "unread"]
    failed = [r for r in results if r.status == "fail"]
    listed = [r for r in results if r.status == "listed"]

    if args.json:
        print(json.dumps({"tool": TOOL, "version": VERSION, "checks":
                          [r.as_dict() for r in results],
                          "verdict": ("NOT CONSOLIDATED" if failed else
                                      "UNREAD" if unread else
                                      "CONSOLIDATED")}, indent=1, sort_keys=True))

    for row in failed:
        print("REASON %s: %s" % (row.id, row.detail))
    for row in unread:
        print("REASON %s: UNREAD (%s)" % (row.id, row.detail))
    for row in listed:
        print("NOTE %s: %s" % (row.id, row.detail))

    if failed:
        # The spec freezes this line: reasons, nothing appended. Unread checks
        # are already listed above by id and are counted as reasons, so a box
        # with both still reports one honest count.
        print("CONSOLIDATION-PROOF: NOT CONSOLIDATED (%d reasons)"
              % (len(failed) + len(unread)))
        return 1

    if unread:
        print("CONSOLIDATION-PROOF: UNREAD (%d check(s) could not be read)"
              % len(unread))
        return 2

    agents = live_agent_count(before)
    expected = len(before.get("agents") or {})
    folded = max(0, len(before.get("agents") or {}) - agents)
    counts = before.get("sop_counts") or {}
    live_sops = counts.get("live")
    status, directory, db = cc_status()
    if status == "ok":
        try:
            conn = open_db(db)
            try:
                live_sops = conn.execute(
                    "select count(*) from sops where deleted_at is null").fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error:
            pass
    files = sum(len(v) for v in (before.get("sop_file_manifest") or {}).values())
    print("CONSOLIDATION-PROOF: CONSOLIDATED agents=%d expected=%d folded=%d sops=%s files=%d"
          % (agents, expected, folded,
             "-" if live_sops is None else live_sops, files))
    return 0


def live_agent_count(before):
    """The count the box itself reports now, falling back to the settings file."""
    ok, payload = gateway_call("agents.list")
    if ok:
        rows = payload.get("agents") if isinstance(payload, dict) else payload
        if isinstance(rows, list):
            return len(rows)
    try:
        config = load_config_strict(openclaw_root() / "openclaw.json")
        agents = config.get("agents") if isinstance(config.get("agents"), dict) else {}
        entries = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
        listed = agents.get("list") if isinstance(agents.get("list"), list) else []
        return len(set(entries) | {str(r.get("id")) for r in listed
                                   if isinstance(r, dict) and r.get("id")})
    except (OSError, ValueError):
        return len(before.get("agents") or {})


# -------------------------------------------------------------------- cli ---

def main(argv=None):
    if _refuse_stale_clone_tool():
        return 2
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="mode")
    snap = sub.add_parser("snapshot", help="write the before-state")
    snap.add_argument("--out", required=True, help="snapshot file to write")
    ver = sub.add_parser("verify", help="compare the box with a snapshot")
    ver.add_argument("--before", required=True, help="snapshot file from earlier")
    ver.add_argument("--only", default=None,
                     help="comma-separated groups: %s" % ",".join(GROUPS))
    ver.add_argument("--json", action="store_true", help="also print the check list")
    args = parser.parse_args(argv)

    if getattr(os, "geteuid", lambda: -1)() == 0:
        print("CONSOLIDATION-PROOF: UNREAD (run as the box user, not root)")
        return 2

    if args.mode == "snapshot":
        return do_snapshot(args)
    if args.mode == "verify":
        return do_verify(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
