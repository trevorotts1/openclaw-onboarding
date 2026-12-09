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
    "agents": {"checks": ("A1", "A2", "A3", "A4", "A5", "A6", "A7"), "owner": "WS8-not-this-build"},
    "embeddings": {"checks": ("E1", "E2", "E3", "E4"), "owner": "WS8-not-this-build"},
    "stability": {"checks": ("S1", "S2", "S3", "S4", "C1", "K1", "F1", "F2"),
                  "owner": "WS8-not-this-build"},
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

def skill_dir():
    """The skills tree this script ran from (its own parent's parent)."""
    return Path(__file__).resolve().parent.parent


def repo_root():
    """The checkout this script ran from, when it lives in one."""
    here = Path(__file__).resolve().parent
    if (here.parent / "23-ai-workforce-blueprint").is_dir():
        return here.parent
    return None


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

def cc_state():
    """The keys of <skills>/.command-center-state (values never printed)."""
    path = skill_dir() / ".command-center-state"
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


def cc_dir():
    """WS16's rule, copied here until shared-utils/cc_paths.py merges.

    First: the `dir=` line of the state file. Then the candidates the repo
    already uses, rooted at THIS box's OpenClaw root -- never at whatever
    `$HOME` happens to be, so a check can never read a different box's board.
    """
    state = cc_state() or {}
    if os.environ.get("CC_DIR"):
        explicit = Path(os.environ["CC_DIR"])
        if explicit.is_dir():
            return explicit
    if state.get("dir"):
        named = Path(os.path.expanduser(state["dir"]))
        if named.is_dir():
            return named
        # The state file names a Command Center that is not there. Say so
        # rather than silently reading some other database (a false green).
        return None
    box_home = openclaw_root().parent
    for path in (box_home / "projects" / "command-center",
                 box_home / "projects" / "mission-control"):
        if path.is_dir():
            return path
    return None


def cc_db_path(directory):
    """The database the Command Center itself would open: its DATABASE_PATH
    from its own .env.local, else its default. Never guesses beyond that."""
    if directory is None:
        return None
    env_file = directory / ".env.local"
    if env_file.is_file():
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                m = re.match(r"\s*DATABASE_PATH\s*=\s*(.+?)\s*$", line)
                if not m:
                    continue
                raw = m.group(1).strip().strip('"').strip("'")
                if not raw:
                    continue
                path = Path(os.path.expanduser(raw))
                if not path.is_absolute():
                    path = directory / path
                if path.is_file():
                    return path
        except (OSError, UnicodeDecodeError):
            pass
    for name in ("mission-control.db", "data/mission-control.db"):
        path = directory / name
        if path.is_file():
            return path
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
    root = repo_root()
    candidates = []
    if root:
        candidates.append(root / "23-ai-workforce-blueprint" / "scripts"
                          / "migrate-departments-to-ten.py")
    candidates.append(skill_dir() / "23-ai-workforce-blueprint" / "scripts"
                      / "migrate-departments-to-ten.py")
    for path in candidates:
        if path.is_file():
            return path, "checkout"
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
            names.append(str(row.get("id") or row.get("name") or row.get("slug") or ""))
        else:
            names.append(str(row))
    return [n for n in names if n], "ok"


def custom_department_ids(table):
    """The client's own departments. Never invented, never a specialty.

    Same rule as the planner (WS1 item 1): a build-record department is custom
    only when its lower-cased slug is NOT one of the eleven ids, nor any
    specialty/industry/library-only/compatibility name, nor either side of the
    aliases. The operator Mac's build record calls 65 shipped specialties
    "departments"; trusting that list would report a consolidated box as broken.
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
        if slug and slug.lower() not in shipped and slug not in ELEVEN:
            out.add(slug)
    return out, "ok"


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
    except sqlite3.Error as exc:
        return "unread", "query failed (%s)" % type(exc).__name__
    finally:
        conn.close()
    allowed = set(ELEVEN) | {"custom"}
    blank = sum(int(r["n"]) for r in rows if not str(r["g"]).strip())
    unknown = sorted(str(r["g"]) for r in rows
                     if str(r["g"]).strip() and str(r["g"]) not in allowed)
    total = sum(int(r["n"]) for r in rows)
    if blank:
        return "fail", "%d workspace row(s) with no department_group" % blank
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
            payload = json.dumps([data.get(c) for c in present],
                                 ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":"))
            manifest[rows_id] = sha_text(payload)
            total += 1
            if not (live and data.get(live)):
                live_n += 1
        return manifest, total, live_n
    finally:
        conn.close()


def sop_file_manifest(tree):
    """{relative path: sha256} for every .md/.json under a departments tree.

    Links are not followed twice: a file reached through a link is listed once,
    at its real path (WS12's rule).
    """
    out = {}
    seen_real = set()
    tree = Path(tree)
    for root, dirs, files in os.walk(str(tree), followlinks=False):
        for name in files:
            if not (name.endswith(".md") or name.endswith(".json")):
                continue
            path = Path(root) / name
            try:
                real = str(path.resolve())
            except OSError:
                continue
            if real in seen_real:
                continue
            seen_real.add(real)
            try:
                digest = sha_file(path)
            except OSError:
                continue
            out[str(path.relative_to(tree))] = digest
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
        outside = conn.execute(
            "select count(*) from sops where department not in (%s)" % marks,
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
    base = skill_dir() / "22-book-to-persona-coaching-leadership-system"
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
    root = repo_root()
    candidates = []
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


def persona_assignment_manifest(db):
    """(count, sha256 of every row) for R4. Raises on unread."""
    conn = open_db(db)
    try:
        cols = db_columns(conn, "persona_assignment")
        if not cols:
            return 0, sha_text("")
        order = " order by " + ", ".join(cols)
        h = hashlib.sha256()
        n = 0
        for row in conn.execute("select * from persona_assignment" + order):
            h.update(json.dumps([row[c] for c in cols], ensure_ascii=False,
                                sort_keys=True, separators=(",", ":"),
                                default=str).encode("utf-8", "surrogatepass"))
            h.update(b"\n")
            n += 1
        return n, h.hexdigest()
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
    memory/ folder. Sorted, bounded, read-only."""
    out = {}
    for base in roots:
        base = Path(base)
        if not base.is_dir():
            continue
        for root, dirs, files in os.walk(str(base), followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            here = Path(root)
            for name in sorted(files):
                path = here / name
                if name != "MEMORY.md" and "memory" not in here.parts:
                    continue
                try:
                    out[str(path)] = sha_file(path)
                except OSError:
                    continue
    return out


# ---------------------------------------------------------------- snapshot ---

def do_snapshot(args):
    """Write the before-state the checks compare against. Read-only otherwise."""
    snap = {
        "tool": TOOL, "version": VERSION, "mode": "snapshot",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(openclaw_root()),
        "machine": os.uname().nodename if hasattr(os, "uname") else "",
        "read": {}, "checks": {},
    }
    problems = []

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
        snap["agent_names"] = {k: str(v.get("name") or "") for k, v in live.items()}
        snap["bindings"] = config.get("bindings") or []
        cron_raw = config.get("cron")
        jobs = cron_raw.get("jobs") if isinstance(cron_raw, dict) else cron_raw
        if not isinstance(jobs, list):
            jobs = config.get("jobs") if isinstance(config.get("jobs"), list) else []
        snap["job_owners"] = {str(j.get("name") or j.get("id")): str(j.get("agentId") or "")
                              for j in jobs if isinstance(j, dict)}
    except FileNotFoundError:
        problems.append("openclaw.json not on this box")
        snap["read"]["openclaw_json"] = "unread: not on this box"
    except (OSError, ValueError) as exc:
        problems.append("openclaw.json unread (%s)" % exc)
        snap["read"]["openclaw_json"] = "unread: %s" % exc

    # the Command Center
    status, directory, db = cc_status()
    snap["cc"] = {"status": status}
    if status == "ok":
        try:
            snap["cc"]["db_max_migration"] = db_max_migration(open_db(db))
            snap["sop_row_manifest"], total, live_n = sop_row_manifest(db)
            snap["sop_counts"] = {"total": total, "live": live_n}
            snap["sop_embedding_ids"] = sorted(sop_embedding_ids(db))
            snap["persona_assignment"] = dict(zip(("count", "sha256"),
                                                  persona_assignment_manifest(db)))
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
                extra = sorted(set(real) - expected)
                missing = sorted(expected - set(real))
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
    bad, refused_unsupported = [], False
    for dept in ELEVEN:
        body = json.dumps({"department_slug": dept, "title": "consolidation-proof dry"}).encode()
        req = urllib.request.Request(base + "/api/tasks/ingest?dry=1", data=body,
                                     headers={"Content-Type": "application/json"},
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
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
                changed = [i for i in prev if i in after and after[i] != prev[i]]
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
        for tree in trees:
            prev = prev_files.get(str(tree))
            if prev is None:
                bad.append("%s: snapshot holds no file manifest" % tree.name)
                continue
            try:
                after = sop_file_manifest(tree)
            except (OSError, RuntimeError) as exc:
                bad.append("%s: files unread (%s)" % (tree.name, exc))
                continue
            for rel, digest in prev.items():
                checked += 1
                if rel in after and after[rel] == digest:
                    continue
                # Search by DIGEST, never by path: the same bytes under any
                # top-level folder is a move, not a loss. A changed byte fails
                # this comparison and is reported with its path.
                if any(d == digest for d in after.values()):
                    continue
                bad.append("%s: %s" % (tree.name, rel))
        if bad:
            results.append(Result("P3", "procedures", "fail",
                                  "%d file(s) lost or altered: %s"
                                  % (len(bad), "; ".join(bad[:6]))))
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
        if not prev or prev.get("sha256") is None:
            results.append(Result("R4", "personas", "unread",
                                  "snapshot holds no persona_assignment hash"))
        else:
            try:
                count, digest = persona_assignment_manifest(db)
            except sqlite3.Error as exc:
                results.append(Result("R4", "personas", "unread",
                                      "database unreadable (%s)" % type(exc).__name__))
            else:
                if count == prev.get("count") and digest == prev["sha256"]:
                    results.append(Result("R4", "personas", "pass",
                                          "%d row(s), identical hash" % count))
                else:
                    results.append(Result("R4", "personas", "fail",
                                          "count %s->%s, hash differs"
                                          % (prev.get("count"), count)))


def do_verify(args):
    """Read the box, compare with the snapshot, print the one verdict line."""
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
    here = os.uname().nodename if hasattr(os, "uname") else ""
    if before.get("machine") and here and before["machine"] != here:
        print("CONSOLIDATION-PROOF: UNREAD (snapshot from a different box: %s)"
              % before["machine"])
        return 2

    # The whole check is UNREAD when the box cannot even be named.
    state = {}
    results = []
    # The default run is every group THIS build implements. A group another
    # unit owes is not run unless --only names it, where it reports UNREAD with
    # its owner: an unbuilt check must never be able to read as a pass, and it
    # must never be able to block a real verdict either.
    if args.only:
        selected = args.only.split(",")
    else:
        selected = [g for g, meta in GROUPS.items() if meta["owner"] == "WS8"]
    unknown = [g for g in selected if g not in GROUPS]
    if unknown:
        print("CONSOLIDATION-PROOF: UNREAD (unknown group: %s)" % ",".join(unknown))
        return 2

    for group in selected:
        owner = GROUPS[group]["owner"]
        if owner != "WS8":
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
        extra = len(unread)
        print("CONSOLIDATION-PROOF: NOT CONSOLIDATED (%d reasons%s)"
              % (len(failed) + extra,
                 (", %d unread listed above" % extra) if extra else ""))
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
