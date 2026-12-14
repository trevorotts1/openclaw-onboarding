#!/usr/bin/env python3
"""oc-sqlite-store-cap.py -- raise OpenClaw's hard-coded 64 SQLite store cap (FLEETFIX ONB-SQLITECAP).

PROBLEM
    OpenClaw admits at most 64 open SQLite stores through its worker broker
    (SqliteWorkerBroker) on every version this fleet runs (2026.11.3 through 2026.12.8). Every
    agent has its own agents/<id>/agent/openclaw-agent.sqlite, and this fleet gives every box
    ~54 department agents plus main and others (the operator Mac has 70; LeAnne Dolce's box has
    84). A model-runtime reload for all agents re-opens every agent database while the
    old runtime generation still holds its handles, so the cap is crossed and every open fails
    with  "SqliteWorkerError: SQLite worker store capacity reached: code=overloaded"
    (15 of them at 11:38:50 AM Eastern, Dec 8 2026; 639 crash-loops on the 84-agent 2026.12.1
    box). Upstream: openclaw/openclaw #162497 (open,
    P1), #192602 (closed duplicate; a local 64->160 patch for 92 agents worked; this fleet uses exactly 200); the PRs that
    would have made it a setting (#182165, #185767) were closed unmerged.

WHAT THIS DOES (in this order)
    1. If the installed OpenClaw has a real setting for the store budget
       (database.sqlite.maxStores) it sets THAT with `openclaw config set` and patches nothing.
    2. Otherwise it raises the cap in the installed dist by EXACT pattern match only, to a
       budget of exactly 200 (Trevor's order, Dec 8 2026, 2:15 PM Eastern: "Raise it to 200.").
       It works on EVERY OpenClaw version in the fleet (2026.11.3, .11.4, .11.5, .11.8,
       .11.10, .11.13, .12.1, .12.2, .12.4, .12.5, .12.6, .12.7, .12.8), not one: what it patches is derived from
       THAT BOX'S OWN DIST. It finds every store-cap site -- `MAX_STORES = <n>;` (spaced or
       minified), `maxStores:<n>}`, `reserveSqliteWorkerClient(this.clients,this.stores.values(),<n>,`,
       `maxPendingOpens:<n>}`, and the minified alias forms (a per-file `yF=64`-style constant used
       at those three places) -- and rewrites every number that still reads 64. Cross-references
       (`maxStores:MAX_STORES`, `stores.values(),MAX_STORES`, `maxPendingOpens:MAX_STORES`, the
       `clients.size>=MAX_STORES` guard) follow their definition and are never rewritten.
       Every site changes or none: if any site of any kind cannot be accounted for and patched,
       or a file cannot be written, it REFUSES, restores every file byte-for-byte and prints a
       plain warning. A site that already reads a value above 64 (a box an earlier run raised to
       200) is LEFT BYTE-IDENTICAL -- never lowered, never churned. The version string alone
       never causes a refusal: a refusal happens only when the scan finds ZERO cap sites (a
       genuinely unknown layout) or when a value makes the rewrite unsafe.
       Writes are atomic (temp file in the same folder, same mode, fsync, rename), idempotent
       (a second run changes nothing), and confined to the openclaw dist folder. A small marker
       (.onboarding-sqlite-cap.json) records the version, the budget and the before/after hashes.

MEASURED SITE COUNTS (read from each version's real npm dist on Dec 9 2026; see
VERSION_SITE_COUNTS for the per-version totals and the ticket for file:line ranges)
    2026.11.3  9 files   9 sites (const only; no reserve call -- guard is clients.size>=MAX_STORES)
    2026.11.4  9 files   9 sites (const only)
    2026.11.5 11 files  29 sites (4 const + 1 alias + 6 maxStores + 12 reserve + 6 pending)
    2026.11.8 13 files  31 sites (6 const + 1 alias + 6 maxStores + 12 reserve + 6 pending)
    2026.11.10/11.13 17 files 50 sites (6 const + 11 maxStores + 22 reserve + 11 pending)
    2026.12.1/.2/.4/.5 15 files 45 sites (5 const + 10 maxStores + 20 reserve + 10 pending)
    2026.12.6/.7/.8 13 files 40 sites (4 const + 9 maxStores + 18 reserve + 9 pending), including
       `infra/shared-worker-host-sqlite-worker-store-*.mjs` (maxStores:64 literal)
    3. A changed cap needs one gateway restart. It restarts ONLY when something changed, the
       box's normal way, and the gateway must answer /healthz 200 within 5 minutes or the
       files are put back and the gateway is restarted again (Big Fleet Roll SKILL section 7).
       It never runs `openclaw doctor --fix`.
    4. --check changes nothing and reports the current cap against the needed budget.

USAGE
    python3 oc-sqlite-store-cap.py            # apply
    python3 oc-sqlite-store-cap.py --check    # report only (add --json for machine output)
    options: --prefix DIR (a wrapper for an npm prefix OR a git-install package dir
             `~/.openclaw/git-install/openclaw`; default: read from the RUNNING gateway process
             first -- git-install wins over any stale npm-global install -- then
             ~/.npm-global, /home/node/.openclaw/npm-global, /data/.npm-global, `npm prefix -g`),
             --git-install DIR (explicit git-install package dir), --root DIR (OpenClaw state root),
             --agents N (override the agent count), --no-restart.

EXIT CODES
    0  unchanged, applied (and healthy), or applied with the restart deferred to the host
    2  REFUSED (zero cap sites of all four kinds / an unaccountable form / a site already
       above 64 but below the budget): nothing was changed
    3  applied, the gateway did not answer /healthz 200 in time, files were put back
    4  nothing to patch: OpenClaw not found
    10 --check only: the cap is below the needed budget
    1  unexpected error

Standard library only. Never prints a secret (it reads no credential and logs no config value
other than the store budget).
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

TOOL_VERSION = "1.1.0"
MARKER_NAME = ".onboarding-sqlite-cap.json"
SETTING_KEY = "database.sqlite.maxStores"
STOCK_CAP = 64
TARGET_CAP = 200  # Trevor's order: the new limit is exactly 200 on every box, never a computed number
SHARED_RESERVE = 32  # used only by real_need(), which is reported, never applied
HEALTH_TIMEOUT_DEFAULT = 300  # Big Fleet Roll SKILL section 7: never more than 5 minutes down

# Exact patterns. Group 1 is always the number that is rewritten; nothing else is touched.
SITE_PATTERNS = {
    # const MAX_STORES=64;  (minified)   /   MAX_STORES = 64;  (unminified bundles)
    "const": re.compile(r"(?<![\w$])MAX_STORES\s*=\s*(\d+)\s*;"),
    # this.lifecycle.acquireSlot(e,{maxWorkers:this.maxWorkers,maxStores:64},...)
    "max_stores": re.compile(r"maxStores:\s*(\d+)\s*\}"),
    # reserveSqliteWorkerClient(this.clients,this.stores.values(),64,client)  (open + reclaim)
    "reserve": re.compile(r"reserveSqliteWorkerClient\(this\.clients,\s*this\.stores\.values\(\),\s*(\d+)\s*,"),
    # new SqliteWorkerInputAdmission({... maxPendingOpens:64})
    "pending": re.compile(r"maxPendingOpens:\s*(\d+)\s*\}"),
}
# The same three uses written as a reference to the constant (files that define MAX_STORES).
REF_PATTERNS = {
    "ref_max_stores": re.compile(r"maxStores:\s*MAX_STORES\b"),
    "ref_reserve": re.compile(r"this\.stores\.values\(\),\s*MAX_STORES\b"),
    "ref_pending": re.compile(r"maxPendingOpens:\s*MAX_STORES\b"),
}
# A minified file may hold the budget in a one-letter binding (11.5/11.8: `yF=64`, used at
# maxStores:, maxPendingOpens: and the reserve call). Each such identifier is resolved to its
# single numeric definition IN THE SAME FILE and rewritten there.
ALIAS_DEF = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*=\s*(\d+)\b")
MS_ALIAS = re.compile(r"maxStores:\s*([A-Za-z_$][\w$]*)\s*\}")
RS_ALIAS = re.compile(
    r"reserveSqliteWorkerClient\(this\.clients,\s*this\.stores\.values\(\),\s*([A-Za-z_$][\w$]*)\s*,")
PD_ALIAS = re.compile(r"maxPendingOpens:\s*([A-Za-z_$][\w$]*)\s*\}")
ALIAS_PATTERNS = {"max_stores": MS_ALIAS, "reserve": RS_ALIAS, "pending": PD_ALIAS}
# 11.3/11.4 have no reserveSqliteWorkerClient call at all: the cap is applied by
#   if (this.clients.size >= MAX_STORES) return Promise.reject(... "overloaded")
# and 11.5/11.8 minified copies apply it through a one-letter binding (clients.size>=yF).
GUARD_REF = re.compile(r"clients\.size\s*>=\s*MAX_STORES\b")
GUARD_ALIAS = re.compile(r"clients\.size\s*>=\s*([A-Za-z_$][\w$]*)\b")
# `var MAX_STORES, MAX_QUEUED_COMMAND_BYTES, ...` -- declared without a value; assigned later.
BARE_DECL = re.compile(r"\b(?:var|let|const)\s+MAX_STORES\s*[,;]")
ANY_CONST = re.compile(r"(?<![\w$])MAX_STORES\b")
# Every form in the file that mentions a cap, used for the closure check. These require the
# value position to hold a number, MAX_STORES, or an identifier and be brace/comma-closed, so a
# schema declaration (`maxStores:z.number().optional()`) is not mistaken for a cap site.
_VAL = r"(?:\d+|MAX_STORES|[A-Za-z_$][\w$]*)"
FORM_PATTERNS = {
    "max_stores": re.compile(r"maxStores\s*:\s*" + _VAL + r"\s*[},]"),
    "reserve": re.compile(r"(?<!function )reserveSqliteWorkerClient\(\s*this\.clients\s*,\s*"
                          r"this\.stores\.values\(\)\s*,\s*" + _VAL + r"\s*,"),
    "pending": re.compile(r"maxPendingOpens\s*:\s*" + _VAL + r"\s*[},]"),
}
BROKER_MARK = re.compile(r"reserveSqliteWorkerClient\(this\.clients,\s*this\.stores\.values\(\),")
# Cheap byte prefilter run before any regex: a dist is ~260 MB and only ~15 files carry a site.
FILE_MARK_BYTES = (b"MAX_STORES", b"maxStores", b"maxPendingOpens")
# A file belongs to the fixer when it defines the cap or uses it in a guard/known form.
FILE_MARK = re.compile(r"(?<![\w$])MAX_STORES\b|\bmaxStores\s*:\s*(?:\d+|MAX_STORES|[A-Za-z_$][\w$]*)\s*\}|"
                       r"\bmaxPendingOpens\s*:\s*(?:\d+|MAX_STORES|[A-Za-z_$][\w$]*)\s*\}|"
                       r"(?<!function )reserveSqliteWorkerClient\(\s*this\.clients\b")

# Two shapes the 2026.12.x broker copies have. Counts of each site, exactly.
SHAPE_CONST = {"const": 1, "max_stores": 0, "reserve": 0, "pending": 0,
               "ref_max_stores": 1, "ref_reserve": 2, "ref_pending": 1}
SHAPE_LITERAL = {"const": 0, "max_stores": 1, "reserve": 2, "pending": 1,
                 "ref_max_stores": 0, "ref_reserve": 0, "ref_pending": 0}

# What each OpenClaw version's real dist carries, measured from the npm tarball on Dec 9 2026.
# These are the EXPECTED totals for --check reporting and for the ticket; the patch itself is
# derived from the box's own dist, so a version absent here is still patched (its counts are
# simply "measured on this box"), and a version here whose dist has drifted is likewise patched
# from the scan. A refusal never happens because of the version string alone.
VERSION_SITE_COUNTS = {
    "2026.11.3": {"files": 9, "sites": {"const": 9, "alias": 0, "max_stores": 0, "reserve": 0, "pending": 0}},
    "2026.11.4": {"files": 9, "sites": {"const": 9, "alias": 0, "max_stores": 0, "reserve": 0, "pending": 0}},
    "2026.11.5": {"files": 11, "sites": {"const": 4, "alias": 1, "max_stores": 6, "reserve": 12, "pending": 6}},
    "2026.11.8": {"files": 13, "sites": {"const": 6, "alias": 1, "max_stores": 6, "reserve": 12, "pending": 6}},
    "2026.11.10": {"files": 17, "sites": {"const": 6, "alias": 0, "max_stores": 11, "reserve": 22, "pending": 11}},
    "2026.11.13": {"files": 17, "sites": {"const": 6, "alias": 0, "max_stores": 11, "reserve": 22, "pending": 11}},
    "2026.12.1": {"files": 15, "sites": {"const": 5, "alias": 0, "max_stores": 10, "reserve": 20, "pending": 10}},
    "2026.12.2": {"files": 15, "sites": {"const": 5, "alias": 0, "max_stores": 10, "reserve": 20, "pending": 10}},
    "2026.12.4": {"files": 15, "sites": {"const": 5, "alias": 0, "max_stores": 10, "reserve": 20, "pending": 10}},
    "2026.12.5": {"files": 15, "sites": {"const": 5, "alias": 0, "max_stores": 10, "reserve": 20, "pending": 10}},
    # Measured Dec 10 2026 from the npm tarballs (and the live git-install 2026.12.8 dist):
    # 13 files, 40 sites -- 4 const-form + 9 literal-form broker copies.
    "2026.12.6": {"files": 13, "sites": {"const": 4, "alias": 0, "max_stores": 9, "reserve": 18, "pending": 9}},
    "2026.12.7": {"files": 13, "sites": {"const": 4, "alias": 0, "max_stores": 9, "reserve": 18, "pending": 9}},
    "2026.12.8": {"files": 13, "sites": {"const": 4, "alias": 0, "max_stores": 9, "reserve": 18, "pending": 9}},
}
FLEET_VERSIONS = tuple(VERSION_SITE_COUNTS)


class Refused(Exception):
    pass


def say(msg):
    print("sqlitecap: " + msg, flush=True)


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


# --------------------------------------------------------------------------- locating OpenClaw

def _run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as exc:  # noqa: BLE001 - report as a failed run
        return 127, "", str(exc)


_PREFIX_IN_CMD = re.compile(r"(/\S*?)/lib/node_modules/openclaw/")
_DIST_IN_CMD = re.compile(r"(/\S*?)/dist/index\.js\b")
_GIT_LAUNCHER = re.compile(r"(/\S*?)/openclaw-launcher\.mjs\b")


def running_gateway():
    """[(pid, kind, value)] of running gateways, read from the process list.

    kind is "npm" (value is the npm prefix) or "git" (value is the git-install
    package dir, e.g. ~/.openclaw/git-install/openclaw). 2026.12.6+ gateways run
    from the git-install, so the old npm-only match found nothing and the fixer
    silently patched a stale npm-global install instead.
    """
    rc, out, _ = _run(["ps", "-axww", "-o", "pid=,command="])
    found = []
    if rc != 0:
        return found
    seen = set()
    for line in out.splitlines():
        line = line.strip()
        if "gateway" not in line or "openclaw" not in line:
            continue
        try:
            pid = int(line.split(None, 1)[0])
        except ValueError:
            continue
        if pid == os.getpid():
            continue
        hit = None
        m = _DIST_IN_CMD.search(line)
        if m:
            pkg = m.group(1)
            if os.path.isfile(os.path.join(pkg, "package.json")):
                hit = ("git", pkg)
        if hit is None:
            m = _GIT_LAUNCHER.search(line)
            if m:
                pkgdir = os.path.join(m.group(1), "openclaw")
                if os.path.isfile(os.path.join(pkgdir, "package.json")):
                    hit = ("git", pkgdir)
        if hit is None:
            m = _PREFIX_IN_CMD.search(line)
            if m:
                hit = ("npm", m.group(1))
        if hit is None or hit in seen:
            continue
        seen.add(hit)
        found.append((pid, hit[0], hit[1]))
    # The live git-install gateway is the truth; an npm hit is only kept when it is
    # the same process tree (launcher + fork). Drop npm hits a git hit supersedes.
    if any(k == "git" for _p, k, _v in found):
        found = [f for f in found if f[1] == "git"]
    return found


def has_openclaw(prefix):
    return os.path.isfile(os.path.join(prefix, "lib", "node_modules", "openclaw", "package.json"))


def has_git_openclaw(pkgdir):
    return os.path.isfile(os.path.join(pkgdir, "package.json"))


def normalize_install(explicit=None, git_explicit=None):
    """(kind, value, how) for an explicit install, or None.

    --git-install takes a package dir (or its parent with openclaw/ inside).
    --prefix keeps accepting an npm prefix, and also a git-install package dir.
    """
    if git_explicit:
        cand = git_explicit
        if has_git_openclaw(cand):
            return "git", cand, "--git-install"
        inner = os.path.join(cand, "openclaw")
        if has_git_openclaw(inner):
            return "git", inner, "--git-install"
        return "git", cand, "--git-install"
    if explicit:
        if has_openclaw(explicit):
            return "npm", explicit, "--prefix"
        if has_git_openclaw(explicit):
            return "git", explicit, "--prefix"
        inner = os.path.join(explicit, "openclaw")
        if has_git_openclaw(inner) and os.path.basename(explicit) == "git-install":
            return "git", inner, "--prefix"
        return "npm", explicit, "--prefix"
    return None


def resolve_install(explicit=None, git_explicit=None):
    """The install the RUNNING gateway uses; first match wins. Returns (kind, value, how).

    Order: explicit flags, env, running gateway (git-install first), known
    git-installs, known npm prefixes, npm prefix -g. Dec 10 lesson: a box can
    hold a stale npm-global 2026.12.5 next to a live git-install 2026.12.8 --
    never patch the stale one.
    """
    hit = normalize_install(explicit, git_explicit)
    if hit:
        return hit
    env = os.environ.get("OC_SQLITECAP_GIT_INSTALL")
    if env:
        return normalize_install(None, env) or ("git", env, "environment")
    env = os.environ.get("OC_SQLITECAP_PREFIX") or os.environ.get("OPENCLAW_NPM_PREFIX")
    if env:
        return normalize_install(env) or ("npm", env, "environment")
    for _pid, kind, value in running_gateway():
        if kind == "git" and has_git_openclaw(value):
            return "git", value, "running gateway process (git-install)"
        if kind == "npm" and has_openclaw(value):
            return "npm", value, "running gateway process"
    home = os.path.expanduser("~")
    for cand in (os.path.join(home, ".openclaw", "git-install", "openclaw"),
                 "/home/node/.openclaw/git-install/openclaw",
                 "/data/.openclaw/git-install/openclaw"):
        if has_git_openclaw(cand):
            return "git", cand, "known git-install"
    for cand in (os.path.join(home, ".npm-global"), "/home/node/.openclaw/npm-global", "/data/.npm-global"):
        if has_openclaw(cand):
            return "npm", cand, "known prefix"
    rc, out, _ = _run(["npm", "prefix", "-g"])
    if rc == 0 and out.strip() and has_openclaw(out.strip()):
        return "npm", out.strip(), "npm prefix -g"
    return None, None, "not found"


def resolve_prefix(explicit=None):
    """Backward-compatible wrapper: (npm_prefix_or_None, how)."""
    kind, value, how = resolve_install(explicit)
    if kind == "npm":
        return value, how
    if kind == "git":
        return value, how + " (git-install package dir)"
    return None, how


def resolve_root(prefix, explicit=None):
    """The OpenClaw state root (agents/, openclaw.json)."""
    if explicit:
        return explicit
    for key in ("OC_ROOT", "OPENCLAW_STATE_DIR", "OC_CONFIG"):
        if os.environ.get(key):
            return os.environ[key]
    if prefix:
        if prefix.startswith("/home/node/.openclaw/"):
            return "/home/node/.openclaw"
        if prefix.startswith("/data/"):
            return "/data/.openclaw"
        parent = os.path.dirname(prefix)
        if os.path.basename(prefix) == "npm-global" and os.path.basename(parent) == ".openclaw":
            return parent
        # git-install package dir ~/.openclaw/git-install/openclaw -> ~/.openclaw
        if os.path.basename(prefix) == "openclaw" and os.path.basename(parent) == "git-install":
            return os.path.dirname(parent)
        if os.path.basename(prefix) == "git-install":
            return parent
    return os.path.join(os.path.expanduser("~"), ".openclaw")


# --------------------------------------------------------------------------- budget

def count_agents(root, override=None):
    """Z21: stores that can open = distinct ids in agents.entries union
    agents.list union agents/<id>/agent/openclaw-agent.sqlite folders.
    Folder must hold its DB (retired folders in agents-retired/ excluded)."""
    if override is not None:
        return override, "--agents"
    ids = set()
    try:
        with open(os.path.join(root, "openclaw.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
        ag = cfg.get("agents") or {}
        ent = ag.get("entries")
        if isinstance(ent, dict):
            ids.update(str(k) for k in ent)
        lst = ag.get("list")
        if isinstance(lst, list):
            ids.update(str(r.get("id")) for r in lst if isinstance(r, dict) and r.get("id"))
    except Exception:  # noqa: BLE001 - folders still count
        pass
    with_db = 0
    agents_dir = os.path.join(root, "agents")
    try:
        names = os.listdir(agents_dir)
    except OSError:
        names = []
    for name in names:
        if name.startswith("."):
            continue
        if os.path.isfile(os.path.join(agents_dir, name, "agent", "openclaw-agent.sqlite")):
            with_db += 1
            ids.add(name)
    return len(ids), "union(entries+list, db folders=%d)=%d" % (with_db, len(ids))


def budget(agents=None):
    """The store budget every box gets: exactly 200 (Trevor, Dec 8 2026 2:15 PM Eastern).

    The agent count is NOT an input. A box that would need more than 200 is reported by
    real_need() in --check output (need_over_200=true); the number written is still 200.
    """
    return TARGET_CAP


def real_need(agents):
    """Reported only, never applied: the peak open-store count a model-runtime reload can reach.

    One broker client per agent database (agents/<id>/agent/openclaw-agent.sqlite, opened through
    SqliteWorkerBroker.open() -> reserveSqliteWorkerClient(this.clients, ..., 64, client),
    managed-handoff-runtime.mjs:102464). A reload for all agents re-opens every agent database
    while the old runtime generation still holds its handles (reserve first, reclaim idle second,
    :102464-102478), so peak = 2 x agents, plus ~32 shared stores (openclaw.sqlite, owner.sqlite,
    quarantine, credentials, workboard/services/handoff). The per-agent generation-lock,
    generation-writer and reindex-lock files are not opened by 2026.12.5.
    """
    return 2 * int(agents) + SHARED_RESERVE


# --------------------------------------------------------------------------- scanning

def count_sites(text):
    """Per-file site counts: numbers this fixer can rewrite, and the references it must not.

    Numeric sites: const defs, minified alias defs, maxStores:<n>}, the reserve call's <n>,
    maxPendingOpens:<n>}. References (MAX_STORES or an alias identifier) are counted separately
    and never rewritten. `unaccounted` names any form the patterns did not fully explain, so a
    file whose shape this fixer does not understand can never be silently half-patched.
    """
    counts = {k: 0 for k in ("const", "alias", "max_stores", "reserve", "pending",
                             "ref_max_stores", "ref_reserve", "ref_pending",
                             "guard_ref", "bare_decl")}
    numeric = []  # (start, end, value, kind)
    unaccounted = []

    for m in SITE_PATTERNS["const"].finditer(text):
        counts["const"] += 1
        numeric.append((m.start(1), m.end(1), int(m.group(1)), "const"))

    alias_uses = {}
    for kind, rx_num, rx_ref, rx_alias in (
            ("max_stores", SITE_PATTERNS["max_stores"], REF_PATTERNS["ref_max_stores"], MS_ALIAS),
            ("reserve", SITE_PATTERNS["reserve"], REF_PATTERNS["ref_reserve"], RS_ALIAS),
            ("pending", SITE_PATTERNS["pending"], REF_PATTERNS["ref_pending"], PD_ALIAS)):
        nnum = nref = nalias = 0
        for m in rx_num.finditer(text):
            nnum += 1
            numeric.append((m.start(1), m.end(1), int(m.group(1)), kind))
        nref = len(rx_ref.findall(text))
        for m in rx_alias.finditer(text):
            ident = m.group(1)
            if ident == "MAX_STORES":
                continue
            nalias += 1
            alias_uses.setdefault(ident, 0)
            alias_uses[ident] += 1
        counts[kind] = nnum
        counts[{"max_stores": "ref_max_stores", "reserve": "ref_reserve",
                "pending": "ref_pending"}[kind]] = nref
        forms = len(FORM_PATTERNS[kind].findall(text))
        if forms != nnum + nref + nalias:
            unaccounted.append("%s: %d forms but %d number + %d MAX_STORES ref + %d alias ref"
                               % (kind, forms, nnum, nref, nalias))

    # Every alias identifier must be bound to one number in the same file; that binding is a site.
    for ident, uses in sorted(alias_uses.items()):
        defs = [m for m in ALIAS_DEF.finditer(text) if m.group(1) == ident]
        if len(defs) == 1:
            counts["alias"] += 1
            numeric.append((defs[0].start(2), defs[0].end(2), int(defs[0].group(2)), "alias"))
            if uses < 1:
                unaccounted.append("alias %r is bound but never used" % ident)
        else:
            unaccounted.append("alias %r used at %d places has %d numeric bindings"
                               % (ident, uses, len(defs)))

    counts["guard_ref"] = len(GUARD_REF.findall(text))
    guard_alias = [m.group(1) for m in GUARD_ALIAS.finditer(text)]
    for ident in guard_alias:
        if ident == "MAX_STORES":
            continue
        if ident not in alias_uses:
            unaccounted.append("clients.size guard uses %r, which no known site references" % ident)
    counts["guard_alias"] = sum(1 for i in guard_alias if i != "MAX_STORES")
    # `var MAX_STORES, MAX_QUEUED_COMMAND_BYTES, ...` -- a declaration without a value.
    counts["bare_decl"] = len(BARE_DECL.findall(text))

    refs = sum(len(REF_PATTERNS[k].findall(text)) for k in REF_PATTERNS)
    total = len(ANY_CONST.findall(text))
    accounted = counts["const"] + counts["guard_ref"] + refs + counts["bare_decl"]
    if total != accounted:
        unaccounted.append("MAX_STORES occurrences %d but %d defs/guards/refs/declarations accounted"
                           % (total, accounted))
    return counts, numeric, unaccounted


def iter_dist_files(dist):
    for base, dirs, files in os.walk(dist):
        dirs[:] = [d for d in dirs if d != "node_modules"]
        for fn in files:
            if fn.endswith((".mjs", ".js")):
                yield os.path.join(base, fn)


def candidate_files(dist):
    """Every .mjs/.js file outside node_modules (the byte prefilter runs in the worker)."""
    return list(iter_dist_files(dist))


def scan_dist(dist):
    """Every file in dist that carries a store-cap site.

    {relpath: {'counts':..., 'numeric':[(start,end,value,kind)], 'values':[...], 'shape':...,
               'unaccounted':[...], 'sha256':...}}
    A shape of 'const' or 'literal' marks the two 2026.12.x broker-copy shapes; 'guard' marks
    2026.11.3/.11.4 (no reserve call, guard only); 'alias' marks the minified 11.5/11.8 anchor.
    """
    result = {}
    paths = candidate_files(dist)
    # Read + prefilter in parallel: a dist is ~11k files and this runs on a slow fleet disk.
    from concurrent.futures import ThreadPoolExecutor
    workers = min(16, (os.cpu_count() or 4) * 2)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        raws = list(pool.map(_read_marked, paths))
    for path, raw in zip(paths, raws):
        if raw is None:
            continue
        text = raw.decode("utf-8", errors="surrogateescape")
        if not FILE_MARK.search(text):
            continue
        counts, numeric, unaccounted = count_sites(text)
        values = sorted({n[2] for n in numeric})
        shape = None
        if BROKER_MARK.search(text):
            if all(counts[k] == v for k, v in SHAPE_CONST.items()):
                shape = "const"
            elif all(counts[k] == v for k, v in SHAPE_LITERAL.items()):
                shape = "literal"
        if shape is None and counts["const"] and counts["guard_ref"] and not counts["max_stores"]:
            shape = "guard"
        if shape is None and counts["alias"] and not counts["const"]:
            shape = "alias"
        result[os.path.relpath(path, dist)] = {
            "counts": counts, "numeric": numeric, "values": values, "shape": shape,
            "unaccounted": unaccounted, "sha256": sha256_bytes(raw),
        }
    return result


def _read_marked(path):
    """Bytes of one dist file, or None when it carries no cap marker (the cheap prefilter)."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    return raw if any(mark in raw for mark in FILE_MARK_BYTES) else None


def uniform_value(scan):
    """The one number every site carries, or None when sites disagree."""
    vals = set()
    for info in scan.values():
        vals.update(info["values"])
    return vals.pop() if len(vals) == 1 else None


SITE_KINDS = ("const", "alias", "max_stores", "reserve", "pending")


def scan_totals(scan):
    return {k: sum(i["counts"][k] for i in scan.values()) for k in SITE_KINDS}


def check_known(version, scan):
    """Refuse only when the layout itself is unknown, never because of the version string.

    Raises Refused when the scan finds zero cap sites of every kind, when any file's forms are
    not fully accounted for, or when no site can be rewritten (all are already above the stock
    cap) yet the box is still below the needed budget. Nothing is changed here.
    """
    if not scan:
        raise Refused("this dist has ZERO store-cap sites of all four kinds (MAX_STORES=, "
                      "maxStores:, reserveSqliteWorkerClient(this.clients,this.stores.values(),N, "
                      "maxPendingOpens:); the layout is unknown, so nothing was changed. This is "
                      "not a version check: %s was scanned on this box." % version)
    bad = sorted(rel for rel, info in scan.items() if info["unaccounted"])
    if bad:
        detail = "; ".join("%s: %s" % (rel, ", ".join(scan[rel]["unaccounted"]))
                           for rel in bad[:4])
        raise Refused("pattern forms this fixer cannot fully account for in %d file(s) (%s). "
                      "Nothing was changed." % (len(bad), detail))
    patchable = sum(1 for i in scan.values() for n in i["numeric"] if n[2] <= STOCK_CAP)
    tot = scan_totals(scan)
    if patchable == 0:
        values = sorted({n[2] for i in scan.values() for n in i["numeric"]})
        if values and min(values) < TARGET_CAP:
            raise Refused("every site already reads above the stock %d but below the needed %d "
                          "(values %s, %d sites in %d files); this fixer never changes a site "
                          "already above %d. Nothing was changed."
                          % (STOCK_CAP, TARGET_CAP, values, sum(tot.values()), len(scan), STOCK_CAP))
        return
    expected = VERSION_SITE_COUNTS.get(version)
    if expected is not None:
        want = sum(expected["sites"].values())
        got = sum(tot.values())
        if got != want or len(scan) != expected["files"]:
            # The dist has drifted from what this version was measured to carry. That is not a
            # refusal: the plan is derived from the scan. It is recorded so the run is legible.
            return {"drift": "measured %d sites in %d files; %s was measured at %d sites in %d files"
                             % (got, len(scan), version, want, expected["files"])}
    return None


# --------------------------------------------------------------------------- patching

def patch_text(text, new_value, only_below=None):
    """Rewrite the number at every site that is still at or below the stock cap.

    Returns (new_text, changed_site_count, left_site_count). A site that already reads a value
    above `only_below` (default STOCK_CAP=64) is LEFT BYTE-IDENTICAL -- that is Trevor's rule:
    never touch a site already above 64. Alias bindings (`yF=64`-style) are rewritten only when
    the identifier is still used by one of the known forms in this same text.
    """
    limit = STOCK_CAP if only_below is None else only_below
    changed = 0
    left = 0

    def sub_exact(rx, text):
        nonlocal changed, left

        def repl(m):
            nonlocal changed, left
            value = int(m.group(1))
            if value > limit:
                left += 1
                return m.group(0)
            s, e = m.span(1)
            if m.group(1) != str(new_value):
                changed += 1
            return m.group(0)[: s - m.start()] + str(new_value) + m.group(0)[e - m.start():]
        return rx.sub(repl, text)

    for kind in ("const", "max_stores", "reserve", "pending"):
        text = sub_exact(SITE_PATTERNS[kind], text)

    # Alias bindings last: only identifiers that a known form in the rewritten text references.
    idents = set()
    for kind, rx in ALIAS_PATTERNS.items():
        for m in rx.finditer(text):
            if m.group(1) != "MAX_STORES":
                idents.add(m.group(1))
    for ident in sorted(idents):
        defs = [m for m in ALIAS_DEF.finditer(text) if m.group(1) == ident]
        if len(defs) != 1:
            continue
        m = defs[0]
        value = int(m.group(2))
        if value > limit:
            left += 1
            continue
        if m.group(2) != str(new_value):
            changed += 1
            text = text[: m.start(2)] + str(new_value) + text[m.end(2):]
    return text, changed, left


def atomic_write(path, data):
    """Temp file in the same folder, same mode (and owner when root), fsync, rename."""
    st = os.stat(path)
    folder = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".sqlitecap-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, st.st_mode & 0o7777)
        if os.geteuid() == 0:
            os.chown(tmp, st.st_uid, st.st_gid)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def rewrite_all(dist, rels, new_value, only_below=None):
    """Patch every file to new_value. All-or-none: any failure puts every touched file back.

    Returns (originals, changed, left). All-or-none is enforced twice: here (any exception puts
    every touched file back byte-for-byte) and again by the caller's post-write verification,
    which compares against the values the scan promised.
    """
    limit = STOCK_CAP if only_below is None else only_below
    originals = {}
    changed = 0
    left = 0
    try:
        for rel in rels:
            path = os.path.join(dist, rel)
            with open(path, "rb") as fh:
                raw = fh.read()
            text = raw.decode("utf-8", errors="surrogateescape")
            new_text, n, nleft = patch_text(text, new_value, limit)
            left += nleft
            if n == 0:
                continue
            changed += n
            originals[rel] = raw
            atomic_write(path, new_text.encode("utf-8", errors="surrogateescape"))
    except BaseException:
        for rel, raw in originals.items():
            try:
                atomic_write(os.path.join(dist, rel), raw)
            except OSError:
                pass
        raise
    return originals, changed, left


def read_marker(dist):
    try:
        with open(os.path.join(dist, MARKER_NAME), encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return None


def write_marker(dist, data):
    atomic_write_new(os.path.join(dist, MARKER_NAME), (json.dumps(data, indent=2, sort_keys=True) + "\n").encode())


def atomic_write_new(path, data):
    folder = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".sqlitecap-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --------------------------------------------------------------------------- setting support

def setting_supported(dist, broker_rels):
    """True when OpenClaw itself reads database.sqlite.maxStores from the config.

    Looks for the config key outside the broker copies: the literal key path, or a `sqlite`
    object that carries maxStores. In 2026.12.5 `maxStores` exists only inside the broker
    copies as an internal limit, so this is False there.
    """
    skip = set(broker_rels)
    rx_obj = re.compile(r"""["']?sqlite["']?\s*:\s*[\w$.()]*\(?\{[^{}]{0,200}\bmaxStores\b""")
    for path in iter_dist_files(dist):
        rel = os.path.relpath(path, dist)
        if rel in skip:
            continue
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        if b"maxStores" not in raw:
            continue
        text = raw.decode("utf-8", errors="replace")
        if SETTING_KEY in text or rx_obj.search(text):
            return True
    return False


# --------------------------------------------------------------------------- gateway

def find_openclaw_cli(prefix, pkg=None):
    cand = os.path.join(prefix, "bin", "openclaw") if prefix else ""
    if cand and os.access(cand, os.X_OK):
        return cand
    if pkg:
        c = os.path.join(pkg, "openclaw.mjs")
        if os.access(c, os.X_OK):
            return c
        # git-install: <root>/git-install/openclaw-launcher.mjs (sibling of package dir)
        launcher = os.path.join(os.path.dirname(pkg), "openclaw-launcher.mjs")
        if os.access(launcher, os.X_OK):
            return launcher
    for d in os.environ.get("PATH", "").split(os.pathsep):
        c = os.path.join(d, "openclaw")
        if os.access(c, os.X_OK):
            return c
    return None


def gateway_port(root):
    if os.environ.get("OPENCLAW_GATEWAY_PORT", "").isdigit():
        return int(os.environ["OPENCLAW_GATEWAY_PORT"])
    try:
        with open(os.path.join(root, "openclaw.json"), encoding="utf-8") as fh:
            port = ((json.load(fh).get("gateway") or {}).get("port"))
        if isinstance(port, int):
            return port
    except Exception:  # noqa: BLE001
        pass
    return 18789


def healthz_ok(url, timeout=5):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # nosec - loopback
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


def wait_healthz(url, seconds, settle=None):
    """Poll until /healthz answers 200 or the budget runs out. Returns (ok, seconds_waited)."""
    start = time.time()
    if settle is None:
        settle = float(os.environ.get("OC_SQLITECAP_SETTLE_SECONDS", "3"))
    time.sleep(settle)  # the old process may still answer while it shuts down
    interval = float(os.environ.get("OC_SQLITECAP_POLL_SECONDS", "3"))
    while True:
        if healthz_ok(url, timeout=min(5, max(1, seconds))):
            return True, time.time() - start
        if time.time() - start >= seconds:
            return False, time.time() - start
        time.sleep(interval)


def in_container():
    return os.path.exists("/.dockerenv") or os.path.isdir("/data/.openclaw") or \
        os.path.isdir("/home/node/.openclaw")


def defer_host_restart(root, reason):
    """Same marker update-skills.sh writes when the host supervises the gateway."""
    marker = os.path.join(root, "fleet-refresh", "needs_host_restart")
    try:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write("reason=%s\nstamped=%s\n" % (reason, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
        return marker
    except OSError:
        return None


def clear_host_restart_marker(root):
    """M5: a restart completed in-process pays any marker debt, stale or fresh."""
    marker = os.path.join(root, "fleet-refresh", "needs_host_restart")
    try:
        os.remove(marker)
    except OSError:
        pass


def restart_gateway(prefix, root, pkg=None):
    """Restart the box's normal way. Returns ('restarted'|'deferred'|'failed', detail)."""
    override = os.environ.get("OC_SQLITECAP_RESTART_CMD")
    if override:
        rc = subprocess.run(override, shell=True, capture_output=True, timeout=180).returncode  # nosec - operator/test supplied
        if rc == 0:
            clear_host_restart_marker(root)
            return "restarted", "override command"
        return "failed", "override command exit %d" % rc
    if in_container():
        marker = defer_host_restart(root, "sqlite store cap changed -- host supervises the gateway")
        return "deferred", "container: the host supervises the gateway (marker %s)" % (marker or "NOT WRITABLE")
    if os.environ.get("OPENCLAW_NO_GATEWAY_RESTART") == "1":
        marker = defer_host_restart(root, "OPENCLAW_NO_GATEWAY_RESTART=1")
        return "deferred", "OPENCLAW_NO_GATEWAY_RESTART=1 (marker %s)" % (marker or "NOT WRITABLE")
    cli = find_openclaw_cli(prefix, pkg)
    if cli:
        rc, _o, _e = _run([cli, "gateway", "restart"], timeout=180)
        if rc == 0:
            clear_host_restart_marker(root)
            return "restarted", "openclaw gateway restart"
    if sys.platform == "darwin":
        label = "ai.openclaw.gateway"
        rc, out, _ = _run(["launchctl", "list"])
        for line in out.splitlines():
            if "openclaw" in line and "gateway" in line:
                label = line.split()[-1]
                break
        rc, _o, _e = _run(["launchctl", "kickstart", "-k", "gui/%d/%s" % (os.getuid(), label)], timeout=60)
        if rc == 0:
            clear_host_restart_marker(root)
            return "restarted", "launchctl kickstart -k %s" % label
    return "failed", "no restart path worked (openclaw CLI: %s)" % (cli or "not found")


def gateway_started_before(epoch):
    """True/False when the running gateway started before `epoch`; None when it cannot be read."""
    try:
        procs = running_gateway()
        if not procs:
            return None
        rc, out, _ = _run(["ps", "-o", "etime=", "-p", str(procs[0][0])])
        if rc != 0 or not out.strip():
            return None
        t = out.strip()
        days = 0
        if "-" in t:
            d, t = t.split("-", 1)
            days = int(d)
        parts = [int(x) for x in t.split(":")]
        while len(parts) < 3:
            parts.insert(0, 0)
        age = days * 86400 + parts[0] * 3600 + parts[1] * 60 + parts[2]
        return (time.time() - age) < epoch
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------- state

def build_state(args):
    kind, value, how = resolve_install(getattr(args, "prefix", None), getattr(args, "git_install", None))
    if not value or (kind == "npm" and not has_openclaw(value)) or (kind == "git" and not has_git_openclaw(value)):
        return {"status": "no-openclaw", "prefix": value, "prefix_source": how, "install_kind": kind}
    if kind == "git":
        pkg = value
        # ~/.openclaw/git-install/openclaw -> prefix ~/.openclaw (two levels up from pkg:
        # pkg -> git-install -> .openclaw). resolve_root() derives the same from pkg.
        prefix = os.path.dirname(os.path.dirname(pkg)) if os.path.basename(os.path.dirname(pkg)) == "git-install" else pkg
    else:
        prefix = value
        pkg = os.path.join(prefix, "lib", "node_modules", "openclaw")
    dist = os.path.join(pkg, "dist")
    with open(os.path.join(pkg, "package.json"), encoding="utf-8") as fh:
        version = json.load(fh).get("version", "unknown")
    root = resolve_root(prefix, args.root)
    agents, agents_how = count_agents(root, args.agents)
    need = budget(agents)
    scan = scan_dist(dist) if os.path.isdir(dist) else {}
    state = {"prefix": prefix, "prefix_source": how, "install_kind": kind, "package": pkg, "dist": dist, "version": version,
             "root": root, "agents": agents, "agents_source": agents_how, "needed": need,
             "formula": "fixed %d" % TARGET_CAP, "real_need": real_need(agents),
             "need_over_200": real_need(agents) > TARGET_CAP, "scan": scan,
             "marker": read_marker(dist)}
    state["setting_supported"] = setting_supported(dist, list(scan)) if os.path.isdir(dist) else False
    return state


def setting_value(cli, root):
    if not cli:
        return None
    env = dict(os.environ)
    env.setdefault("OPENCLAW_STATE_DIR", root)
    try:
        p = subprocess.run([cli, "config", "get", SETTING_KEY], capture_output=True, text=True, timeout=60, env=env)
    except Exception:  # noqa: BLE001
        return None
    if p.returncode != 0:
        return None
    m = re.search(r"\d+", p.stdout or "")
    return int(m.group(0)) if m else None


def summarize(state):
    """Fill state['cap'] (current), state['status'] for --check and apply planning.

    Values above STOCK_CAP are never changed by this fixer. A site carrying a value above 64
    but below the needed budget is a foreign change this fixer will not overwrite or build
    around: that is a named refusal. A site at or above the budget (200) is left alone and the
    rest still patch.
    """
    if state.get("status"):
        return state
    scan = state["scan"]
    need = state["needed"]
    cli = find_openclaw_cli(state["prefix"], state.get("package"))
    state["cli"] = cli
    if state["setting_supported"]:
        cur = setting_value(cli, state["root"])
        state["mode"] = "setting"
        state["cap"] = cur if cur is not None else STOCK_CAP
        state["status"] = "ok" if state["cap"] >= need else "needs-setting"
        return state
    state["mode"] = "patch"
    try:
        drift = check_known(state["version"], scan)
    except Refused as exc:
        state["status"] = "refused"
        state["reason"] = str(exc)
        uv = uniform_value(scan) if scan else None
        state["values"] = sorted({n[2] for i in scan.values() for n in i["numeric"]})
        state["cap"] = uv if uv is not None else "unknown"
        return state
    if isinstance(drift, dict) and drift.get("drift"):
        state["drift"] = drift["drift"]

    values = sorted({n[2] for i in scan.values() for n in i["numeric"]})
    patchable = sum(1 for i in scan.values() for n in i["numeric"] if n[2] <= STOCK_CAP)
    foreign = [v for v in values if STOCK_CAP < v < need]
    state["values"] = values
    state["patchable"] = patchable
    state["cap"] = min(values) if values else "unknown"
    if foreign:
        state["status"] = "refused"
        state["reason"] = ("%d site(s) already carry %s: above the stock %d, below the %d budget. "
                           "This fixer never changes a site already above %d and will not build a "
                           "half-raised dist around a foreign value. Nothing was changed."
                           % (sum(1 for i in scan.values() for n in i["numeric"] if n[2] in foreign),
                              foreign, STOCK_CAP, need, STOCK_CAP))
        return state
    if patchable == 0:
        state["status"] = "ok"
        if min(values) >= need and state.get("marker", {}) and \
                (state["marker"] or {}).get("budget") != min(values):
            state["note"] = "cap %d was not set by this fixer (no matching marker)" % min(values)
        return state
    state["status"] = "needs-patch"
    return state


def public(state):
    keep = ("status", "mode", "version", "prefix", "prefix_source", "install_kind", "package", "root", "agents", "agents_source", "cap",
            "needed", "formula", "real_need", "need_over_200", "reason", "note", "setting_supported",
            "restart_pending", "result", "values", "patchable", "drift")
    out = {k: state[k] for k in keep if k in state}
    if state.get("scan"):
        out["broker_files"] = len(state["scan"])
        out["sites"] = scan_totals(state["scan"])
    return out


# --------------------------------------------------------------------------- commands

def do_check(args):
    state = summarize(build_state(args))
    if state.get("status") == "no-openclaw":
        res = public(state)
        _emit(args, res, "no OpenClaw install found (looked at: %s)" % (state.get("prefix") or "--prefix, env, running gateway, ~/.npm-global, /home/node/.openclaw/npm-global, /data/.npm-global, npm prefix -g"))
        return 4
    marker = state.get("marker")
    if marker and marker.get("patched_epoch"):
        state["restart_pending"] = gateway_started_before(float(marker["patched_epoch"]))
    res = public(state)
    line = ("status=%s mode=%s openclaw=%s cap=%s needed=%s agents=%s" %
            (state["status"], state.get("mode"), state["version"], state["cap"], state["needed"], state["agents"]))
    line += " real_peak_need=%s need_over_200=%s" % (state["real_need"], str(state["need_over_200"]).lower())
    if state.get("restart_pending"):
        line += " restart_pending=true"
    if state.get("reason"):
        line += " reason=" + state["reason"]
    _emit(args, res, line)
    if state["status"] == "refused":
        return 2
    return 0 if state["status"] == "ok" else 10


def _emit(args, res, line):
    if args.json:
        print(json.dumps(res, sort_keys=True))
    else:
        say(line)


def do_apply(args):
    state = summarize(build_state(args))
    if state.get("status") == "no-openclaw":
        say("WARNING: no OpenClaw install found; nothing to do")
        if args.json:
            print(json.dumps(public(state), sort_keys=True))
        return 4
    need = state["needed"]
    if state["status"] == "refused":
        say("WARNING: REFUSED -- %s" % state["reason"])
        say("WARNING: effective cap values=%s (needed=%d); affected installs may fail with "
            "'SQLite worker store capacity reached' during a model reload"
            % (state.get("values"), need))
        if args.json:
            print(json.dumps(public(state), sort_keys=True))
        return 2
    if state["status"] == "ok":
        say("ok: cap %s already covers the %d needed (%d agents); nothing changed" % (state["cap"], need, state["agents"]))
        if args.json:
            print(json.dumps(public(state), sort_keys=True))
        return 0
    if state.get("need_over_200"):
        say("WARNING: this box's real peak need is %d stores (%d agents), above the fixed 200; "
            "applying exactly 200 as ordered" % (state["real_need"], state["agents"]))
    health_url = "http://127.0.0.1:%d/healthz" % gateway_port(state["root"])
    window = float(os.environ.get("OC_SQLITECAP_HEALTH_TIMEOUT", HEALTH_TIMEOUT_DEFAULT))
    if state["mode"] == "setting":
        return apply_setting(args, state, need, health_url, window)
    return apply_patch(args, state, need, health_url, window)


def apply_patch(args, state, need, health_url, window):
    dist = state["dist"]
    scan = state["scan"]
    rels = sorted(scan)
    prev = state["cap"]
    before = {rel: scan[rel]["sha256"] for rel in rels}
    say("patching %d files: store cap %s -> %d at every site still at or below %d (%d agents; formula %s)"
        % (len(rels), prev, need, STOCK_CAP, state["agents"], state["formula"]))
    if state.get("drift"):
        say("note: %s; patching the sites this box actually has" % state["drift"])
    originals, changed, left = rewrite_all(dist, rels, need)
    if changed == 0:
        # Nothing to write: every site already covers the budget (or sits above 64 untouched).
        state["status"] = "ok"
        state["result"] = "unchanged"
        say("nothing changed: every site either already reads %d or above, or is already above %d"
            % (need, STOCK_CAP))
        _final_json(args, state)
        return 0
    after = {}
    try:
        post = scan_dist(dist)
        # All-or-nothing verification against the exact promise the scan made:
        # every site <= 64 became `need`; every site above 64 is byte-identical.
        for rel in rels:
            raw = open(os.path.join(dist, rel), "rb").read()
            text = raw.decode("utf-8", errors="surrogateescape")
            post_counts, post_numeric, post_unacct = count_sites(text)
            if post_unacct:
                raise Refused("after the write %s no longer closes: %s" % (rel, "; ".join(post_unacct)))
            for idx, (start, end, value, kind) in enumerate(post_numeric):
                orig = scan[rel]["numeric"][idx]
                if orig[3] != kind or orig[2] > STOCK_CAP:
                    continue
                if value != need:
                    raise Refused("after the write %s %s site still reads %d (wanted %d)"
                                  % (rel, kind, value, need))
        # and every file whose original sites were all above 64 must be byte-identical
        for rel in rels:
            if all(n[2] > STOCK_CAP for n in scan[rel]["numeric"]):
                if sha256_bytes(open(os.path.join(dist, rel), "rb").read()) != before[rel]:
                    raise Refused("%s had no site at or below %d but changed bytes" % (rel, STOCK_CAP))
        for rel in rels:
            with open(os.path.join(dist, rel), "rb") as fh:
                after[rel] = sha256_bytes(fh.read())
        write_marker(dist, {
            "tool": "oc-sqlite-store-cap.py", "tool_version": TOOL_VERSION, "openclaw_version": state["version"],
            "budget": need, "previous_cap": prev, "agents": state["agents"], "formula": state["formula"],
            "sites": scan_totals(post), "sites_changed": changed, "sites_left_above_64": left,
            "patched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "patched_epoch": time.time(),
            "files": {rel: {"sha256_before": before[rel], "sha256_after": after[rel]} for rel in rels},
        })
    except BaseException as exc:
        say("WARNING: verification failed (%s); putting every file back" % exc)
        rewrite_all(dist, rels, prev)
        raise
    state["result"] = "patched"
    return finish_restart(args, state, need, prev, health_url, window,
                          rollback=lambda: rollback_patch(dist, rels, before, originals))


def rollback_patch(dist, rels, before, originals):
    """Restore every file byte-for-byte from the bytes captured before the write."""
    for rel in rels:
        if rel not in originals:
            continue
        atomic_write(os.path.join(dist, rel), originals[rel])
    ok = all(sha256_bytes(open(os.path.join(dist, r), "rb").read()) == before[r] for r in rels)
    try:
        os.unlink(os.path.join(dist, MARKER_NAME))
    except OSError:
        pass
    return ok


def apply_setting(args, state, need, health_url, window):
    cli = state["cli"]
    if not cli:
        say("WARNING: OpenClaw supports %s but the openclaw command was not found; nothing changed" % SETTING_KEY)
        return 1
    prev = setting_value(cli, state["root"])
    say("setting %s = %d (OpenClaw supports it; no patch)" % (SETTING_KEY, need))
    rc, _o, err = _run([cli, "config", "set", SETTING_KEY, str(need)], timeout=120)
    if rc != 0:
        say("WARNING: openclaw config set failed (exit %d); nothing changed" % rc)
        return 1
    state["result"] = "setting"

    def rollback():
        if prev is None:
            r, _o2, _e2 = _run([cli, "config", "unset", SETTING_KEY], timeout=120)
        else:
            r, _o2, _e2 = _run([cli, "config", "set", SETTING_KEY, str(prev)], timeout=120)
        return r == 0
    return finish_restart(args, state, need, prev if prev is not None else STOCK_CAP, health_url, window, rollback)


def finish_restart(args, state, need, prev, health_url, window, rollback):
    if args.no_restart:
        say("applied cap %d; --no-restart given, the gateway keeps the old cap until it restarts" % need)
        _final_json(args, state)
        return 0
    how, detail = restart_gateway(state["prefix"], state["root"], state.get("package"))
    if how == "deferred":
        say("applied cap %d; restart deferred -- %s" % (need, detail))
        _final_json(args, state)
        return 0
    if how == "restarted":
        ok, waited = wait_healthz(health_url, window)
        if ok:
            say("applied cap %d; gateway restarted (%s) and answered /healthz 200 after %.0fs" % (need, detail, waited))
            _final_json(args, state)
            return 0
        say("WARNING: gateway did not answer /healthz 200 within %.0fs after the restart" % window)
    else:
        say("WARNING: could not restart the gateway (%s)" % detail)
    say("putting the files back and restarting the gateway again")
    restored = rollback()
    how2, detail2 = restart_gateway(state["prefix"], state["root"], state.get("package"))
    ok2 = False
    if how2 == "restarted":
        ok2, waited2 = wait_healthz(health_url, window)
    say("WARNING: ROLLED BACK to cap %s (files restored: %s; second restart: %s; /healthz 200: %s)"
        % (prev, "yes" if restored else "NO", how2, "yes" if ok2 else ("not checked" if how2 != "restarted" else "NO")))
    state["result"] = "rolled-back"
    _final_json(args, state)
    return 3


def _final_json(args, state):
    if args.json:
        print(json.dumps(public(state), sort_keys=True))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Raise OpenClaw's 64 SQLite store cap (see the file header).")
    ap.add_argument("--check", action="store_true", help="report only; change nothing")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--prefix", help="npm prefix OR git-install package dir the running gateway uses")
    ap.add_argument("--git-install", help="git-install package dir (or its git-install parent)")
    ap.add_argument("--root", help="OpenClaw state root (agents/, openclaw.json)")
    ap.add_argument("--agents", type=int, help="override the agent count")
    ap.add_argument("--no-restart", action="store_true", help="apply but do not restart the gateway")
    args = ap.parse_args(argv)
    try:
        return do_check(args) if args.check else do_apply(args)
    except Refused as exc:
        say("WARNING: REFUSED -- %s" % exc)
        return 2
    except Exception as exc:  # noqa: BLE001
        say("ERROR: %s: %s" % (type(exc).__name__, exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
