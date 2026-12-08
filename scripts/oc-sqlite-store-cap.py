#!/usr/bin/env python3
"""oc-sqlite-store-cap.py -- raise OpenClaw's hard-coded 64 SQLite store cap (FLEETFIX ONB-SQLITECAP).

PROBLEM
    OpenClaw 2026.12.5 admits at most 64 open SQLite stores through its worker broker
    (SqliteWorkerBroker). Every agent has its own agents/<id>/agent/openclaw-agent.sqlite,
    and this fleet gives every box ~54 department agents plus main and others (the operator
    Mac has 70). A model-runtime reload for all agents re-opens every agent database while the
    old runtime generation still holds its handles, so the cap is crossed and every open fails
    with  "SqliteWorkerError: SQLite worker store capacity reached: code=overloaded"
    (15 of them at 11:38:50 AM Eastern, Dec 8 2026). Upstream: openclaw/openclaw #162497 (open,
    P1), #192602 (closed duplicate; a local 64->160 patch for 92 agents worked); the PRs that
    would have made it a setting (#182165, #185767) were closed unmerged.

WHAT THIS DOES (in this order)
    1. If the installed OpenClaw has a real setting for the store budget
       (database.sqlite.maxStores) it sets THAT with `openclaw config set` and patches nothing.
    2. Otherwise it raises the cap in the installed dist by EXACT pattern match only, to a
       budget computed from the box's real need (see budget()). Every site changes or none:
       when the count of patterns differs from what this OpenClaw version is known to carry
       (KNOWN_VERSIONS), or any file is partially patched, it REFUSES, changes nothing and
       prints a plain warning. Writes are atomic (temp file in the same folder, same mode,
       fsync, rename), idempotent (a second run changes nothing), and confined to the
       openclaw dist folder. A small marker (.onboarding-sqlite-cap.json) records the
       version, the budget and the before/after file hashes.
    3. A changed cap needs one gateway restart. It restarts ONLY when something changed, the
       box's normal way, and the gateway must answer /healthz 200 within 5 minutes or the
       files are put back and the gateway is restarted again (Big Fleet Roll SKILL section 7).
       It never runs `openclaw doctor --fix`.
    4. --check changes nothing and reports the current cap against the needed budget.

USAGE
    python3 oc-sqlite-store-cap.py            # apply
    python3 oc-sqlite-store-cap.py --check    # report only (add --json for machine output)
    options: --prefix DIR (the npm prefix the RUNNING gateway uses; default: read from the
             running gateway process, then ~/.npm-global, /home/node/.openclaw/npm-global,
             /data/.npm-global, `npm prefix -g`), --root DIR (OpenClaw state root),
             --agents N (override the agent count), --no-restart.

EXIT CODES
    0  unchanged, applied (and healthy), or applied with the restart deferred to the host
    2  REFUSED (unknown version / pattern counts differ / partial patch): nothing was changed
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

TOOL_VERSION = "1.0.0"
MARKER_NAME = ".onboarding-sqlite-cap.json"
SETTING_KEY = "database.sqlite.maxStores"
STOCK_CAP = 64
FLOOR = 160
SHARED_RESERVE = 32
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
# A file is a broker copy when it holds the reserve call on this.clients/this.stores.
BROKER_MARK = re.compile(r"reserveSqliteWorkerClient\(this\.clients,\s*this\.stores\.values\(\),")

# Two shapes a broker copy can have. Counts of each site, exactly.
SHAPE_CONST = {"const": 1, "max_stores": 0, "reserve": 0, "pending": 0,
               "ref_max_stores": 1, "ref_reserve": 2, "ref_pending": 1}
SHAPE_LITERAL = {"const": 0, "max_stores": 1, "reserve": 2, "pending": 1,
                 "ref_max_stores": 0, "ref_reserve": 0, "ref_pending": 0}

# What each OpenClaw version is KNOWN to carry (verified against the real installed dist).
# 2026.12.5: 15 broker copies = 5 that define MAX_STORES (3 minified, 2 unminified bundles)
# and 10 that hard-code the literal. Sites that change: 5 const + 10 maxStores + 20 reserve
# + 10 pending = 45.
KNOWN_VERSIONS = {
    "2026.12.5": {
        "files": [
            "config-doctor/sqlite-worker-store-BgG679Z5.js",
            "config/sessions/disk-budget.worker-openclaw-state-worker-store-D45SkYNQ.mjs",
            "config/sessions/session-transcript-reconcile.worker.js",
            "cron/store/read-only.worker-openclaw-state-worker-store-BW1rxJTt.mjs",
            "infra/fs-safe-copy.worker-openclaw-state-worker-store-B1MVIxS1.mjs",
            "infra/git-operation.worker-openclaw-state-worker-store-DHUXaNma.mjs",
            "infra/shared-worker-host-sqlite-worker-store-DeQitX4s.mjs",
            "infra/sqlite-readonly-openclaw-state-worker-store-DehR3ljy.mjs",
            "managed-handoff-runtime.mjs",
            "native-hook-relay/sqlite-worker-store-BeUdDsQY.mjs",
            "package-update-activation-recovery.mjs",
            "plugins/plugin-preparation-openclaw-state-worker-store-D4OPCOoq.mjs",
            "process/supervisor/service-child-group-anchor-openclaw-state-worker-store-ci7Mrl0C.mjs",
            "sqlite-worker-store-CdtkVVeH.mjs",
            "state/openclaw-state-lease-heartbeat.worker-openclaw-state-worker-store-CuMPJBQf.mjs",
        ],
        "const_files": 5,
        "literal_files": 10,
        "sites": {"const": 5, "max_stores": 10, "reserve": 20, "pending": 10},
    },
}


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


def running_gateway():
    """[(pid, prefix)] of running gateway processes, read from the process list."""
    rc, out, _ = _run(["ps", "-axo", "pid=,command="])
    found = []
    if rc != 0:
        return found
    for line in out.splitlines():
        line = line.strip()
        if "gateway" not in line or "openclaw" not in line:
            continue
        m = _PREFIX_IN_CMD.search(line)
        if not m:
            continue
        try:
            pid = int(line.split(None, 1)[0])
        except ValueError:
            continue
        found.append((pid, m.group(1)))
    return found


def has_openclaw(prefix):
    return os.path.isfile(os.path.join(prefix, "lib", "node_modules", "openclaw", "package.json"))


def resolve_prefix(explicit=None):
    """The npm prefix the RUNNING gateway uses; first match wins. Returns (prefix, how)."""
    if explicit:
        return explicit, "--prefix"
    env = os.environ.get("OC_SQLITECAP_PREFIX") or os.environ.get("OPENCLAW_NPM_PREFIX")
    if env:
        return env, "environment"
    for _pid, prefix in running_gateway():
        if has_openclaw(prefix):
            return prefix, "running gateway process"
    home = os.path.expanduser("~")
    for cand in (os.path.join(home, ".npm-global"), "/home/node/.openclaw/npm-global", "/data/.npm-global"):
        if has_openclaw(cand):
            return cand, "known prefix"
    rc, out, _ = _run(["npm", "prefix", "-g"])
    if rc == 0 and out.strip() and has_openclaw(out.strip()):
        return out.strip(), "npm prefix -g"
    return None, "not found"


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
    return os.path.join(os.path.expanduser("~"), ".openclaw")


# --------------------------------------------------------------------------- budget

def count_agents(root, override=None):
    """Real agent count: the larger of the agent folders on disk and agents.list in the config."""
    if override is not None:
        return override, "--agents"
    on_disk = 0
    agents_dir = os.path.join(root, "agents")
    try:
        for name in os.listdir(agents_dir):
            if os.path.isdir(os.path.join(agents_dir, name)) and not name.startswith("."):
                on_disk += 1
    except OSError:
        pass
    in_config = 0
    try:
        with open(os.path.join(root, "openclaw.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
        lst = (cfg.get("agents") or {}).get("list")
        if isinstance(lst, list):
            in_config = len(lst)
    except Exception:  # noqa: BLE001 - json5 or unreadable: the folders still count
        pass
    return max(on_disk, in_config), "max(agent folders=%d, agents.list=%d)" % (on_disk, in_config)


def budget(agents):
    """The store budget this box needs.

    needed = max(160, 2 x agents + 32)

    Evidence (OpenClaw 2026.12.5 installed dist, and the operator Mac's running gateway):
      * One broker client per agent database: openclaw-agent.sqlite, opened through
        SqliteWorkerBroker.open() -> reserveSqliteWorkerClient(this.clients, ..., 64, client)
        (managed-handoff-runtime.mjs:102464); path built at managed-handoff-runtime.mjs:68201
        (agents/<id>/agent/openclaw-agent.sqlite) and :76975.
      * The per-agent generation-lock / generation-writer / reindex-lock .sqlite files exist on
        disk (70 each on the operator Mac) but are NOT opened by 2026.12.5: they are weeks old
        (Sep 4 / Oct 22 / Oct 28), no 2026.12.5 code opens them, and the reindex lock is an
        in-process keyed task that only uses the file name in its error text
        (dist/manager-vector-warning-l4ax1ELk.mjs:5, waitForMemoryReindexLock). They are
        therefore not counted; an old build that did open them is covered by the doubling.
      * x2: a model-runtime reload for all agents re-opens every agent database while the old
        runtime generation still holds its handles (managed-handoff-runtime.mjs:102464-102478
        reserve first, reclaim idle second), so peak clients = 2 x agents. That is the exact
        event that failed 15 opens at 64 on Dec 8 11:38:50 AM Eastern (70 agents x 2 = 140).
      * +32: shared stores admitted through the same broker. Live count on the operator Mac's
        gateway (lsof): openclaw.sqlite x18, owner.sqlite x4, openclaw-quarantine.sqlite,
        credentials.sqlite = 24; plus workboard/services/handoff databases opened on demand
        (managed-handoff-runtime.mjs:70245, :175859, :195162).
      * floor 160: the size of the local patch upstream reported working for 92 agents
        (openclaw/openclaw #192602), and the minimum for this fleet's ~54 department agents.
      Same budget for every broker copy: each worker thread has its own broker with its own cap.
    """
    return max(FLOOR, 2 * int(agents) + SHARED_RESERVE)


# --------------------------------------------------------------------------- scanning

def count_sites(text):
    counts = {}
    values = {}
    for name, rx in SITE_PATTERNS.items():
        ms = list(rx.finditer(text))
        counts[name] = len(ms)
        values[name] = [int(m.group(1)) for m in ms]
    for name, rx in REF_PATTERNS.items():
        counts[name] = len(rx.findall(text))
    return counts, values


def iter_dist_files(dist):
    for base, dirs, files in os.walk(dist):
        dirs[:] = [d for d in dirs if d != "node_modules"]
        for fn in files:
            if fn.endswith((".mjs", ".js")):
                yield os.path.join(base, fn)


def scan_dist(dist):
    """Every broker copy under dist: {relpath: {'counts':..., 'values':..., 'shape':...}}."""
    result = {}
    for path in iter_dist_files(dist):
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        if b"reserveSqliteWorkerClient" not in raw:
            continue
        text = raw.decode("utf-8", errors="surrogateescape")
        if not BROKER_MARK.search(text):
            continue
        counts, values = count_sites(text)
        shape = None
        if all(counts[k] == v for k, v in SHAPE_CONST.items()):
            shape = "const"
        elif all(counts[k] == v for k, v in SHAPE_LITERAL.items()):
            shape = "literal"
        result[os.path.relpath(path, dist)] = {"counts": counts, "values": values, "shape": shape,
                                               "sha256": sha256_bytes(raw)}
    return result


def uniform_value(scan):
    """The one number every site carries, or None when sites disagree."""
    vals = set()
    for info in scan.values():
        for lst in info["values"].values():
            vals.update(lst)
    return vals.pop() if len(vals) == 1 else None


def check_known(version, scan):
    """Raise Refused unless the scan matches exactly what this version is known to carry."""
    spec = KNOWN_VERSIONS.get(version)
    if spec is None:
        raise Refused("OpenClaw %s is not a version this fixer knows (known: %s). Nothing was changed. "
                      "The sites must be verified for the new version and added to KNOWN_VERSIONS."
                      % (version, ", ".join(sorted(KNOWN_VERSIONS))))
    got = sorted(scan)
    if got != sorted(spec["files"]):
        missing = sorted(set(spec["files"]) - set(got))
        extra = sorted(set(got) - set(spec["files"]))
        raise Refused("the broker files differ from what %s carries (expected %d, found %d; missing: %s; "
                      "unexpected: %s). Nothing was changed." % (version, len(spec["files"]), len(got),
                                                                 missing or "none", extra or "none"))
    bad = sorted(rel for rel, info in scan.items() if info["shape"] is None)
    if bad:
        raise Refused("pattern counts differ from what %s carries in: %s. Nothing was changed."
                      % (version, ", ".join(bad)))
    tot = {k: sum(i["counts"][k] for i in scan.values()) for k in spec["sites"]}
    if tot != spec["sites"]:
        raise Refused("site totals %s differ from what %s carries %s. Nothing was changed."
                      % (tot, version, spec["sites"]))
    nconst = sum(1 for i in scan.values() if i["shape"] == "const")
    if nconst != spec["const_files"] or len(scan) - nconst != spec["literal_files"]:
        raise Refused("file shapes differ from what %s carries. Nothing was changed." % version)


# --------------------------------------------------------------------------- patching

def patch_text(text, new_value):
    """Rewrite only the number in each known site. Returns (new_text, changed_site_count)."""
    changed = 0
    for rx in SITE_PATTERNS.values():
        def repl(m, _v=str(new_value)):
            nonlocal changed
            if m.group(1) != _v:
                changed += 1
            s, e = m.span(1)
            return m.group(0)[: s - m.start()] + _v + m.group(0)[e - m.start():]
        text = rx.sub(repl, text)
    return text, changed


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


def rewrite_all(dist, rels, new_value):
    """Patch every file to new_value. All-or-none: any failure puts every touched file back."""
    originals = {}
    try:
        for rel in rels:
            path = os.path.join(dist, rel)
            with open(path, "rb") as fh:
                raw = fh.read()
            text = raw.decode("utf-8", errors="surrogateescape")
            new_text, changed = patch_text(text, new_value)
            if changed == 0:
                continue
            originals[rel] = raw
            atomic_write(path, new_text.encode("utf-8", errors="surrogateescape"))
    except BaseException:
        for rel, raw in originals.items():
            try:
                atomic_write(os.path.join(dist, rel), raw)
            except OSError:
                pass
        raise
    return originals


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

def find_openclaw_cli(prefix):
    cand = os.path.join(prefix, "bin", "openclaw")
    if os.access(cand, os.X_OK):
        return cand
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


def restart_gateway(prefix, root):
    """Restart the box's normal way. Returns ('restarted'|'deferred'|'failed', detail)."""
    override = os.environ.get("OC_SQLITECAP_RESTART_CMD")
    if override:
        rc = subprocess.run(override, shell=True, capture_output=True, timeout=180).returncode  # nosec - operator/test supplied
        return ("restarted", "override command") if rc == 0 else ("failed", "override command exit %d" % rc)
    if in_container():
        marker = defer_host_restart(root, "sqlite store cap changed -- host supervises the gateway")
        return "deferred", "container: the host supervises the gateway (marker %s)" % (marker or "NOT WRITABLE")
    if os.environ.get("OPENCLAW_NO_GATEWAY_RESTART") == "1":
        marker = defer_host_restart(root, "OPENCLAW_NO_GATEWAY_RESTART=1")
        return "deferred", "OPENCLAW_NO_GATEWAY_RESTART=1 (marker %s)" % (marker or "NOT WRITABLE")
    cli = find_openclaw_cli(prefix)
    if cli:
        rc, _o, _e = _run([cli, "gateway", "restart"], timeout=180)
        if rc == 0:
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
    prefix, how = resolve_prefix(args.prefix)
    if not prefix or not has_openclaw(prefix):
        return {"status": "no-openclaw", "prefix": prefix, "prefix_source": how}
    pkg = os.path.join(prefix, "lib", "node_modules", "openclaw")
    dist = os.path.join(pkg, "dist")
    with open(os.path.join(pkg, "package.json"), encoding="utf-8") as fh:
        version = json.load(fh).get("version", "unknown")
    root = resolve_root(prefix, args.root)
    agents, agents_how = count_agents(root, args.agents)
    need = budget(agents)
    scan = scan_dist(dist) if os.path.isdir(dist) else {}
    state = {"prefix": prefix, "prefix_source": how, "package": pkg, "dist": dist, "version": version,
             "root": root, "agents": agents, "agents_source": agents_how, "needed": need,
             "formula": "max(%d, 2 x agents + %d)" % (FLOOR, SHARED_RESERVE), "scan": scan,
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
    """Fill state['cap'] (current), state['status'] for --check and apply planning."""
    if state.get("status"):
        return state
    scan = state["scan"]
    need = state["needed"]
    cli = find_openclaw_cli(state["prefix"])
    state["cli"] = cli
    if state["setting_supported"]:
        cur = setting_value(cli, state["root"])
        state["mode"] = "setting"
        state["cap"] = cur if cur is not None else STOCK_CAP
        state["status"] = "ok" if state["cap"] >= need else "needs-setting"
        return state
    state["mode"] = "patch"
    try:
        check_known(state["version"], scan)
    except Refused as exc:
        state["status"] = "refused"
        state["reason"] = str(exc)
        uv = uniform_value(scan) if scan else None
        state["cap"] = uv if uv is not None else "unknown"
        return state
    uv = uniform_value(scan)
    if uv is None:
        state["status"] = "refused"
        state["reason"] = ("the store cap is partly patched (the sites do not all carry the same number); "
                           "refusing to guess. Nothing was changed.")
        state["cap"] = "mixed"
        return state
    marker = state["marker"] or {}
    allowed_prev = {STOCK_CAP, marker.get("budget")}
    state["cap"] = uv
    if uv >= need:
        state["status"] = "ok"
    elif uv not in allowed_prev:
        state["status"] = "refused"
        state["reason"] = ("every site carries %d, which is neither the stock %d nor the budget this fixer "
                           "recorded; someone else changed it. Nothing was changed." % (uv, STOCK_CAP))
    else:
        state["status"] = "needs-patch"
    if state["status"] == "ok" and uv != STOCK_CAP and marker.get("budget") != uv:
        state["note"] = "cap %d is above the need but was not set by this fixer (no matching marker)" % uv
    return state


def public(state):
    keep = ("status", "mode", "version", "prefix", "prefix_source", "root", "agents", "agents_source", "cap",
            "needed", "formula", "reason", "note", "setting_supported", "restart_pending", "result")
    out = {k: state[k] for k in keep if k in state}
    if state.get("scan"):
        out["broker_files"] = len(state["scan"])
        out["sites"] = {k: sum(i["counts"][k] for i in state["scan"].values()) for k in SITE_PATTERNS}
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
        say("WARNING: this box still has OpenClaw's stock 64-store cap; many agents may fail with "
            "'SQLite worker store capacity reached' during a model reload")
        if args.json:
            print(json.dumps(public(state), sort_keys=True))
        return 2
    if state["status"] == "ok":
        say("ok: cap %s already covers the %d needed (%d agents); nothing changed" % (state["cap"], need, state["agents"]))
        if args.json:
            print(json.dumps(public(state), sort_keys=True))
        return 0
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
    say("patching %d broker files: store cap %s -> %d (%d agents; formula %s)"
        % (len(rels), prev, need, state["agents"], state["formula"]))
    rewrite_all(dist, rels, need)
    after = {}
    try:
        post = scan_dist(dist)
        check_known(state["version"], post)
        if uniform_value(post) != need:
            raise Refused("verification after the write did not find every site at %d" % need)
        for rel in rels:
            with open(os.path.join(dist, rel), "rb") as fh:
                after[rel] = sha256_bytes(fh.read())
        write_marker(dist, {
            "tool": "oc-sqlite-store-cap.py", "tool_version": TOOL_VERSION, "openclaw_version": state["version"],
            "budget": need, "previous_cap": prev, "agents": state["agents"], "formula": state["formula"],
            "sites": {k: sum(i["counts"][k] for i in post.values()) for k in SITE_PATTERNS},
            "patched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "patched_epoch": time.time(),
            "files": {rel: {"sha256_before": before[rel], "sha256_after": after[rel]} for rel in rels},
        })
    except BaseException as exc:
        say("WARNING: verification failed (%s); putting every file back" % exc)
        rewrite_all(dist, rels, prev)
        raise
    state["result"] = "patched"
    return finish_restart(args, state, need, prev, health_url, window,
                          rollback=lambda: rollback_patch(dist, rels, prev, before))


def rollback_patch(dist, rels, prev, before):
    rewrite_all(dist, rels, prev)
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
    how, detail = restart_gateway(state["prefix"], state["root"])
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
    how2, detail2 = restart_gateway(state["prefix"], state["root"])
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
    ap.add_argument("--prefix", help="npm prefix the running gateway uses")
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
