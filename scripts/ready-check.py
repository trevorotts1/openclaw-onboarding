#!/usr/bin/env python3
"""ready-check.py -- Fable section 2: four checks, one verdict.

snapshot --out <f> [--roll-id ID]   BEFORE box job, one per roll, never reused.
verify --before <f> [--updater-rc N] [--downtime-seconds N]
       [--health-url URL] [--cc-health-url URL] [--pass1 <f> --pass2 <f>]

FAIL = 1 data-safe (SOP/memory digests present after -- head-visible, or
preserved in agents-retired/ archive scope counted separately as
SAFE-ARCHIVED, never as visible; absent from BOTH = FAIL/loss; live
runtime state rewritten each tick excluded as EXCLUDED-LIVE-STATE, never
silent; append-only PLAYBOOK.md growth SAFE-APPEND only when old bytes
are a byte-prefix of new; links followed, shared-core
AGENTS/TOOLS/USER/ROSTER + .bak-unify excluded; CC SOP row ids in the
ONE recorded DB path; custom folders same set, count not lower),
2 box-healthy (updater rc0, gateway/CC health 200 when supplied, channels
connected, downtime <=300s when supplied), 3 counts (ten+General+customs;
agents = CEO + 11 heads + custom heads + kept-by-name; no shipped specialty
live; non-shipped before agents still exist unless R2/R1-retired with
archived evidence (R2-RETIRED accepted)), 4 idempotent (pass1/pass2
hash sets equal), 5 reasoning (every model entry in openclaw.json +
every per-agent models.json carries reasoning=true, all five levels,
a contextWindow; google/openai skipped). Everything else WARN.
Unreadable = WARN naming it.
Last line: READY-CHECK: READY (exit 0) | NOT READY (<k> failures) (exit 1).
Snapshot holds digests/ids/counts only -- no credentials, env, keys, DB rows.

Provider-health (G5): verify also scans the gateway log for provider
billing/auth/quota failures. A primary model failure that repeats
while successes stay at zero (or below failures) means the box is silently
running on a fallback model; verify prints PROVIDER-HEALTH lines for it.
Warning only, never a READY failure, never a model/config change.
`provider-health` subcommand prints those lines standalone (exit 1 when
any fire, 0 otherwise).
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, sqlite3, subprocess, sys, time, urllib.error, urllib.request
from pathlib import Path
TOOL, VERSION = "ready-check", 2
TEN = "creative-media customer-success finance-legal leadership-planning marketing-growth operations-delivery personal-assistance quality-reliability sales-partnerships technology-automation".split()
ELEVEN = TEN + ["general"]
SHARED = {"AGENTS.md", "TOOLS.md", "USER.md", "ROSTER.md"}
PLACEHOLDER = {"no-custom-teams", "no-custom-team", "none", "n-a", "na", "no-teams", "no-team", "no-custom"}
# Converter kept-by-name reasons, core_roster.py:70-71 (KEPT_REASONS): the desk's
# "operator rescue desk" counts as kept by name (converter receipt, core-company-convert.py:3174).
KEPT_REASONS = {"kept by name", "operator rescue desk"}
KEPT_FALLBACK = {"dept-presentations", "dept-podcast", "dept-master-orchestrator", "dept-rescue-rangers"}  # core_roster KEPT_THREE + DESK_AGENT

def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for c in iter(lambda: fh.read(1 << 20), b""): h.update(c)
    return h.hexdigest()
def sha_text(s): return hashlib.sha256(s.encode("utf-8", "surrogatepass")).hexdigest()
def load(p): return json.loads(Path(p).read_text(encoding="utf-8"))
def root_of(a):
    if getattr(a, "root", None): return Path(a.root)
    for e in ("READY_CHECK_ROOT", "OC_CONFIG"):
        if os.environ.get(e): return Path(os.path.expanduser(os.environ[e]))
    for r in ("/data/.openclaw", "~/.openclaw"):
        if (Path(os.path.expanduser(r)) / "openclaw.json").is_file(): return Path(os.path.expanduser(r))
    return Path(os.path.expanduser("~/.openclaw"))
def norm(v): return re.sub(r"-{2,}", "-", str(v or "").strip().lower().replace("_", "-").replace(" ", "-")).strip("-")
def is_ph(v): return norm(v).removeprefix("dept-").removesuffix("-dept") in PLACEHOLDER
def live_of(root):
    try: cfg = load(root / "openclaw.json")
    except (OSError, ValueError) as e: return {}, "openclaw.json unread (%s)" % type(e).__name__
    ag = cfg.get("agents") if isinstance(cfg, dict) and isinstance(cfg.get("agents"), dict) else {}
    live = {str(k): (v if isinstance(v, dict) else {}) for k, v in (ag.get("entries") or {}).items()} if isinstance(ag.get("entries"), dict) else {}
    for r in ag.get("list") or [] if isinstance(ag.get("list"), list) else []:
        if isinstance(r, dict) and r.get("id"): live.setdefault(str(r["id"]), r)
    return live, None
def table_of(root):
    for p in (Path(__file__).resolve().parent.parent / "23-ai-workforce-blueprint" / "department-groups.json",
              root / "23-ai-workforce-blueprint" / "department-groups.json",
              root / "skills" / "23-ai-workforce-blueprint" / "department-groups.json"):
        try:
            d = load(p)
            if isinstance(d, dict) and isinstance(d.get("departments"), dict): return d
        except (OSError, ValueError): pass
    return None
def shipped(table):
    specs, heads, names = set(), set(), set()
    for dept, row in ((table or {}).get("departments") or {}).items():
        heads.add(str((row or {}).get("agent") or ("dept-%s" % dept)).lower())
        for k in ("specialties", "industry", "library_only", "compatibility"):
            for n in (row or {}).get(k) or (): specs.add(("dept-%s" % n).lower()); names.add(str(n).lower())
    return specs, heads | {"dept-general-task", "main"}, names
def customs_of(root, table):
    p = Path(os.environ["WORKFORCE_BUILD_STATE_FILE"]) if os.environ.get("WORKFORCE_BUILD_STATE_FILE") else root / "workspace" / ".workforce-build-state.json"
    try: st = load(p)
    except (OSError, ValueError): return set(), "build state unread"
    ship = set()
    for dept, row in ((table or {}).get("departments") or {}).items():
        ship.add(str(dept).lower())
        for k in ("specialties", "industry", "library_only", "compatibility"):
            for n in (row or {}).get(k) or (): ship.add(str(n).lower())
    for a, t in ((table or {}).get("aliases") or {}).items(): ship.update({str(a).lower(), str(t).lower()})
    cand = []
    for k in ("customDepartments", "customKeeps"):
        for it in st.get(k) or (): cand.append(str((it.get("slug") or it.get("id")) if isinstance(it, dict) else it or "").strip())
    for r in st.get("departments") or []:
        if isinstance(r, dict) and str(r.get("status", "")).lower() != "removed": cand.append(str(r.get("slug") or r.get("id") or "").strip())
    return {s for s in cand if s and not is_ph(s) and s.lower() not in ship and s not in ELEVEN}, None
def kept_of(root):
    try: d = load(root / "workspace" / ".core-company-convert.receipt.json")
    except (OSError, ValueError): return {}, "converter receipt unread"
    return ({str(r["id"]): str(r.get("reason") or "") for r in d.get("kept") or [] if isinstance(r, dict) and r.get("id")} if isinstance(d, dict) else {}), None
def r2_retired_of(root):
    # R2 retire-agent.py evidence: agents-retired/<id>/retire-receipt.json.
    # R1 folder-move evidence: workspace/.agents-retired-folders.receipt.json
    # moved[] rows whose archived destination folder is present.
    out = set()
    base = root / "agents-retired"
    try: names = [e.name for e in os.scandir(base) if e.is_dir(follow_symlinks=False)]
    except OSError: names = []
    for n in names:
        if (base / n / "retire-receipt.json").is_file(): out.add(n.lower())
    try: d = load(root / "workspace" / ".agents-retired-folders.receipt.json")
    except (OSError, ValueError): d = {}
    for r in (d.get("moved") or []) if isinstance(d, dict) else []:
        if not isinstance(r, dict) or not r.get("id"): continue
        dests = [Path(str(r["to"]))] if r.get("to") else []
        dests.append(base / str(r["id"]))
        if any(p.is_dir() for p in dests): out.add(str(r["id"]).lower())
    return out
def folder_key(name):
    # Mirror core-company-convert.py _folder_key (line 639): strip dept decor.
    return re.sub(r"-{2,}", "-", re.sub(r"^dept[-_]|[-_]dept$", "", str(name or "").strip().lower()).replace("_", "-")).strip("-")
def resolves(slug, dept_now, trees=()):
    # Mirror converter head_folder (core-company-convert.py:652) against scanned names:
    # literal, <slug>-dept, singular-dept/singular, then decor-key match. Placeholder never resolves.
    if not slug or is_ph(slug): return None
    names = sorted(dept_now)
    if slug in dept_now: return slug
    if slug == "general" and any((t / "operations-delivery" / "general-task").is_dir() for t in trees): return "operations-delivery/general-task"
    key = folder_key(slug)
    cands = ["%s-dept" % slug]
    if key.endswith("s") and len(key) > 1: cands += ["%s-dept" % key[:-1], key[:-1]]
    for c in cands:
        if c in dept_now: return c
    targets = {key} | ({key[:-1]} if key.endswith("s") and len(key) > 1 else set())
    for n in names:
        if folder_key(n) in targets: return n
    return None
def cc_db(root):
    dirs = []
    try:
        for ln in (root / "skills" / ".command-center-state").read_text(errors="replace").splitlines():
            if ln.strip().startswith("dir="): dirs.append(Path(os.path.expanduser(ln.strip()[4:])))
    except OSError: pass
    dirs += [root.parent / "projects" / "command-center", root.parent / "projects" / "mission-control", Path("/data/projects/command-center")]
    for d in dirs:
        if not d.is_dir(): continue
        try:
            for ln in (d / ".env.local").read_text(errors="replace").splitlines():
                m = re.match(r"\s*DATABASE_PATH\s*=\s*(.+?)\s*$", ln)
                if m:
                    p = Path(os.path.expanduser(m.group(1).strip().strip('"').strip("'")))
                    if not p.is_absolute(): p = d / p
                    if p.is_file(): return p
        except OSError: pass
        for n in ("mission-control.db", "data/mission-control.db"):
            if (d / n).is_file(): return d / n
    return None
def sop_ids(db):
    c = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=10)
    try: return sorted(str(r[0]) for r in c.execute("select id from sops"))
    finally: c.close()
def walk(base, skip_dot=True):
    seen = set()
    for r, dirs, files in os.walk(str(base), followlinks=True):
        try: real = str(Path(r).resolve())
        except OSError: continue
        if real in seen: dirs[:] = []; continue
        seen.add(real); dirs[:] = sorted(d for d in dirs if not d.startswith(".")) if skip_dot else sorted(dirs)
        yield r, files
CARRY_COMPONENTS = ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan")
def excluded(rel):
    # P5: legacy carry locations stay excluded (never snapshot scope),
    # but the new home <workspace>/memory/r1-carry/** is NOT excluded:
    # it is head-visible via extraPaths, so digests() counts it and a
    # snapshot taken before migration still verifies after (files move
    # legacy -> home; excluded legacy + counted home = zero loss read).
    s = str(rel).replace("\\", "/")
    parts = [p for p in s.split("/") if p]
    low = [p.lower() for p in parts]
    def _legacy_carry():
        for i, p in enumerate(low):
            if p in ("r1-carry-orphan", ".r1-carry", ".r1-carry-orphan"):
                return True
            if p == "r1-carry":
                # home shape: .../workspace/memory/r1-carry/<head>/...
                if i >= 2 and low[i-2] == "workspace" and low[i-1] == "memory":
                    continue
                if len(low) >= 3 and low[-3:-1] == ["workspace", "memory"]:
                    continue
                return True
        return False
    return (not parts or parts[-1] in SHARED or ".bak-unify" in "/".join(parts)
            or _legacy_carry()
            or parts[-1] in ("dispatcher-ready.json", ".lease.json", ".engine-intake.json")
            or ("runs" in parts and ("working" in parts or "workingset" in parts or "checkpoints" in parts)))
def is_live_state(rel):
    # Live runtime state rewritten each tick (verdict 2026-12-13): supervisor
    # state/checkpoint + repair-desk state, only under those trees. Narrow by
    # design: a MEMORY.md loss anywhere else still fails (control test).
    parts = [p for p in str(rel).replace("\\", "/").split("/") if p]
    if not parts: return False
    if parts[-1] == "SUPERVISOR_CHECKPOINT.md" and "recovery-supervisor" in parts: return True
    if parts[-1] == "supervisor-state.json" and "recovery-supervisor" in parts and "state" in parts: return True
    if "repair-desk" in parts and "state" in parts and parts[-1] == "state.json": return True
    return False
def is_append_only(rel):
    parts = [p for p in str(rel).replace("\\", "/").split("/") if p]
    return bool(parts) and parts[-1] == "PLAYBOOK.md" and "repair-desk" in parts
def append_record(p):
    data = Path(p).read_bytes()
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
def append_safe(rec, p):
    # Full-prefix proof: new bytes[:old_size] hash == old full sha256.
    # rec.sha256 already holds full old-file hash (append_record).
    old_size = rec.get("size", 0)
    try:
        if Path(p).stat().st_size < old_size: return False
    except OSError: return False
    h = hashlib.sha256(); left = old_size
    try:
        with open(p, "rb") as fh:
            while left > 0:
                c = fh.read(min(1 << 20, left))
                if not c: return False
                h.update(c); left -= len(c)
    except OSError: return False
    return h.hexdigest() == rec.get("sha256")
def live_append_records(root, trees):
    # Path-keyed {tree:rel -> record} for live-state + append-only packs.
    # Key is the tree-relative rel (str(p.relative_to(t))) so verify can
    # re-locate the file after the roll. Agents scope excluded: verdict
    # files live under department trees only.
    live, app = {}, {}
    for t in trees:
        lm, am = {}, {}
        for r, files in walk(t, skip_dot=False):
            for n in files:
                if not n.endswith((".md", ".json")): continue
                p = Path(r) / n
                try: rel = str(p.relative_to(t))
                except ValueError: continue
                if excluded(rel) or gen_index(p): continue
                too = is_live_state(rel); apo = is_append_only(rel)
                if not (too or apo): continue
                try: rec = append_record(p)
                except OSError: continue
                if too: lm[rel] = rec
                if apo: am[rel] = rec
        if lm: live[str(t)] = lm
        if am: app[str(t)] = am
    return live, app
CORE05_BEGIN = "CORE-05:BEGIN MEMORY"
CORE05_END = "CORE-05:END MEMORY"
def gen_index(p):
    if Path(p).name != "MEMORY.md": return False
    try: t = Path(p).read_text(errors="ignore")
    except OSError: return False
    return CORE05_BEGIN in t and CORE05_END in t
def _core05_parts(p):
    # (generated_block_bytes, outside_bytes) for a CORE-05 MEMORY.md, else None.
    try: data = Path(p).read_bytes()
    except OSError: return None
    if Path(p).name != "MEMORY.md": return None
    txt = data.decode("utf-8", "ignore")
    b, e = txt.find(CORE05_BEGIN), txt.find(CORE05_END)
    if b < 0 or e < 0 or e < b: return None
    e2 = e + len(CORE05_END)
    bidx = len(txt[:b].encode("utf-8", "ignore")); eidx = len(txt[:e2].encode("utf-8", "ignore"))
    return data[bidx:eidx], data[:bidx] + data[eidx:]
def _gen_outside_sha(p):
    parts = _core05_parts(p)
    if parts is None: return None
    return hashlib.sha256(parts[1]).hexdigest() if parts[1] else ""
def trees_of(root):
    return [p for p in (root / "workspace" / "departments", root / "departments") if p.is_dir()]
def archived_digests(root):
    # Preserved scope: <root>/agents-retired/ only. Same walk/exclusions as
    # live digests(), but tallied apart so archive presence never masquerades
    # as head-visible. ponytail: MEMORY.md/memory/** + md/json SOP scope only,
    # matching digests(); upgrade = full archive walk if SOPs ever live there.
    counts, seen = {}, set()
    base = root / "agents-retired"
    if not base.is_dir(): return counts
    def add(p):
        try: real = str(Path(p).resolve())
        except OSError: return
        if real in seen: return
        seen.add(real)
        try: d = sha_file(p)
        except OSError: return
        counts[d] = counts.get(d, 0) + 1
        _s = _gen_outside_sha(p)
        if _s: counts[_s] = counts.get(_s, 0) + 1
    for r, files in walk(base):
        for n in files:
            p = Path(r) / n
            if (n == "MEMORY.md" or "memory" in p.parts) and not excluded(str(p)) and not gen_index(p): add(p)
    return counts
def digests(root, trees):
    counts, seen = {}, set()
    def add(p):
        try: real = str(Path(p).resolve())
        except OSError: return
        if real in seen: return
        seen.add(real)
        try: d = sha_file(p)
        except OSError: return
        counts[d] = counts.get(d, 0) + 1
        # D12: bytes outside the CORE-05 generated block count too, so a
        # truncated learned tail fails even when the block itself is intact.
        _s = _gen_outside_sha(p)
        if _s: counts[_s] = counts.get(_s, 0) + 1
    for t in trees:
        for r, files in walk(t, skip_dot=False):
            for n in files:
                if not n.endswith((".md", ".json")): continue
                p = Path(r) / n
                try: rel = str(p.relative_to(t))
                except ValueError:
                    try: rel = str(p.resolve().relative_to(t.resolve()))
                    except (OSError, ValueError): continue
                if not excluded(rel) and not is_live_state(rel) and not gen_index(p): add(p)
    for b in list(trees) + [root / "agents"]:
        if not Path(b).is_dir(): continue
        for r, files in walk(b):
            for n in files:
                p = Path(r) / n
                if (n == "MEMORY.md" or "memory" in p.parts) and not excluded(str(p)) and not gen_index(p): add(p)
    # P5 carry home: <root>/workspace/memory/** (r1-carry home included).
    # Head-visible scope only -- legacy carry stays excluded above, so a
    # pre-migration snapshot (legacy excluded) verifies SAFE-VISIBLE post-
    # migration (home counted) with zero digest change when content equal.
    home = root / "workspace" / "memory"
    if home.is_dir():
        for r, files in walk(home):
            for n in files:
                if not n.endswith((".md", ".json")): continue
                p = Path(r) / n
                if not excluded(str(p)) and not gen_index(p): add(p)
    return counts
def custom_folders(trees):
    out = {}
    for t in trees:
        try: entries = sorted(os.scandir(t), key=lambda e: e.name)
        except OSError: continue
        for e in entries:
            if e.name.startswith(".") or e.name in ELEVEN or e.name in CARRY_COMPONENTS or (e.is_symlink() and not e.is_dir()): continue
            cnt = sum(1 for _r, fs in walk(Path(e.path), skip_dot=False) for f in fs if f.endswith((".md", ".json")))
            out[e.name] = out.get(e.name, 0) + cnt
    return out
def hash_set(root, trees):
    live, _ = live_of(root)
    agents = {k: sha_text(json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)) for k, v in live.items()}
    depts = {}
    for t in trees:
        m = {}
        for r, files in walk(t, skip_dot=False):
            for n in files:
                if not n.endswith((".md", ".json")): continue
                p = Path(r) / n
                try: rel = str(p.relative_to(t))
                except ValueError: continue
                if not excluded(rel):
                    try: m[rel] = sha_file(p)
                    except OSError: pass
        depts[str(t)] = m
    personas = {}
    for aid, e in live.items():
        base = Path(os.path.expanduser(str(e["workspace"]))) if isinstance(e, dict) and e.get("workspace") else root / "agents" / str(aid)
        sub = {}
        for n in ("IDENTITY.md", "SOUL.md", "MEMORY.md"):
            if (base / n).is_file():
                try: sub[n] = sha_file(base / n)
                except OSError: pass
        if sub: personas[str(aid)] = sub
    return {"agents": agents, "departments": depts, "personas": personas}
def _gen_outside_of(root, trees):
    out = {}
    def _scan(base, keyfn):
        if not Path(base).is_dir(): return
        for r, files in walk(base, skip_dot=(keyfn is not None)):
            for n in files:
                if n != "MEMORY.md": continue
                pp = Path(r) / n
                s = _gen_outside_sha(pp)
                if s is None: continue
                try: k = keyfn(pp)
                except ValueError: continue
                if k: out[k] = s
    for tt in trees:
        _scan(tt, lambda pp, tt=tt: str(pp.relative_to(tt)))
    _scan(root / "agents", lambda pp: str(pp.relative_to(root / "agents")))
    _scan(root / "workspace" / "memory", lambda pp: str(pp.relative_to(root / "workspace" / "memory")))
    return out
def _gen_outside_now(root, trees):
    return _gen_outside_of(root, trees)
def _binding_projection(row):
    # Mirror consolidation-proof.py:3103 (agentId, sha of rest); chat ids never leave the box.
    if not isinstance(row, dict):
        return "", sha_text(json.dumps(row, sort_keys=True, default=str))
    rest = {k: v for k, v in row.items() if k != "agentId"}
    return str(row.get("agentId") or ""), sha_text(json.dumps(rest, ensure_ascii=False, sort_keys=True, default=str))
def _cron_owners_map(root):
    # Mirror consolidation-proof cron_job_owners (config jobs, else gateway list).
    try: cfg = load(root / "openclaw.json")
    except (OSError, ValueError): return None
    cron_raw = cfg.get("cron") if isinstance(cfg, dict) else None
    jobs = cron_raw.get("jobs") if isinstance(cron_raw, dict) else cron_raw
    if not isinstance(jobs, list):
        jobs = cfg.get("jobs") if isinstance(cfg, dict) and isinstance(cfg.get("jobs"), list) else []
    if jobs:
        return {str(j.get("name") or j.get("id")): str(j.get("agentId") or j.get("effectiveAgentId") or "") for j in jobs if isinstance(j, dict)}
    exe = shutil.which("openclaw")
    if not exe: return None
    owners, offset, pages = {}, 0, 0
    while True:
        cmd = [exe, "cron", "list", "--json", "--all"]
        if offset: cmd += ["--offset", str(offset)]
        try: pr = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired): return None
        if pr.returncode != 0: return None
        try: data = json.loads(pr.stdout)
        except ValueError: return None
        if not isinstance(data, dict): return None
        for job in data.get("jobs") or ():
            if isinstance(job, dict): owners[str(job.get("name") or job.get("id"))] = str(job.get("agentId") or job.get("effectiveAgentId") or "")
        pages += 1
        if not data.get("hasMore") or data.get("nextOffset") is None: break
        if pages >= 50: return None
        offset = int(data["nextOffset"])
    return owners
def _jobs_bindings_snapshot(root):
    try: cfg = load(root / "openclaw.json")
    except (OSError, ValueError): cfg = {}
    rows = cfg.get("bindings") if isinstance(cfg, dict) else None
    bindings = [{"agentId": _binding_projection(r)[0], "rest": _binding_projection(r)[1]} for r in rows] if isinstance(rows, list) else None
    return _cron_owners_map(root), bindings
def shared_digests(root):
    # D08: per-file client-byte digest map for SHARED files (Z09 interface:
    # optional env map READY_CHECK_SHARED_DIGESTS=json {"AGENTS.md": sha, ...};
    # absent map = snapshot observes current bytes, verify then compares).
    out = {}
    for t in (root / "workspace" / "departments", root / "departments"):
        if not t.is_dir(): continue
        for r, files in walk(t, skip_dot=False):
            for n in files:
                if n not in SHARED: continue
                pp = Path(r) / n
                try: rel = str(pp.relative_to(t))
                except ValueError: continue
                if ".bak-unify" in rel: continue
                try: out[rel + "|" + n] = sha_file(pp)
                except OSError: pass
    return out
def _env_shared_digests():
    try: d = json.loads(os.environ.get("READY_CHECK_SHARED_DIGESTS") or "{}")
    except ValueError: return {}
    return d if isinstance(d, dict) else {}
def snapshot(root, roll_id):
    roll_id = roll_id or os.environ.get("BFR_ROLL_ID") or os.environ.get("READY_CHECK_ROLL_ID") or ""
    live, w1 = live_of(root); table = table_of(root); customs, w2 = customs_of(root, table)
    kept, w3 = kept_of(root); trees = trees_of(root); warns = [w for w in (w1, w2, w3) if w]
    _receipt_readable = w3 is None
    live_state, append_only = live_append_records(root, trees)
    db = cc_db(root); ids, dbp = [], None
    if db:
        dbp = str(db)
        try: ids = sop_ids(db)
        except sqlite3.Error as e: warns.append("CC sops unread (%s)" % type(e).__name__)
    else: warns.append("no Command Center database found")
    _jb = _jobs_bindings_snapshot(root)
    return {"tool": TOOL, "version": VERSION, "mode": "snapshot", "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "roll_id": roll_id or "", "root": str(root), "digests": digests(root, trees), "sop_row_ids": ids, "cc_db_path": dbp,
            "live_agents": sorted(live), "custom_departments": sorted(customs), "custom_folders": custom_folders(trees),
            "kept_by_name": sorted(k for k, r in kept.items() if r in KEPT_REASONS), "receipt_kept": kept,
            "receipt_readable": _receipt_readable,
            "trees": [str(t) for t in trees], "archived_digests": archived_digests(root),
            "live_state": live_state, "append_only": append_only,
            # Z07/B1: the identity a consumer joins on, and the pins this
            # snapshot was taken under. Recorded here so verify's result can
            # name the client and attempt without re-deriving them.
            "client": os.environ.get("READY_CHECK_CLIENT") or "",
            "pins": _pins_of(),
            # Z07/B3: recorded pre-migration reasons for OPTIONAL absences.
            # An absent service without an entry here is mandatory missing
            # evidence, never silently optional.
            "optional_absent": _optional_absent_of(),
            "gen_outside": _gen_outside_of(root, trees),
            "shared_digests": _env_shared_digests() or shared_digests(root),
            "shared_digests_external": bool(_env_shared_digests()),
            "job_owners": _jb[0], "bindings": _jb[1],
            "hash_set": hash_set(root, trees), "warnings": warns}
def _pins_of():
    """The pin identity this snapshot is bound to, from the caller's env."""
    out = {}
    for k, e in (("onboarding_sha", "READY_CHECK_ONBOARDING_SHA"), ("roll_id", "READY_CHECK_ROLL_ID")):
        v = os.environ.get(e)
        if v: out[k] = v
    return out
def _optional_absent_of():
    """Parsed READY_CHECK_OPTIONAL_ABSENT: key=reason pairs, comma-separated,
    e.g. 'cc_health=CC health probe retired pre-migration 2026-12-01'."""
    out = {}
    for row in (os.environ.get("READY_CHECK_OPTIONAL_ABSENT") or "").split(","):
        if "=" in row:
            k, v = row.split("=", 1)
            if k.strip() and v.strip(): out[k.strip()] = v.strip()
    return out
def http_ok(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r: return r.status
    except urllib.error.HTTPError as e: return e.code
    except (urllib.error.URLError, OSError, ValueError): return 0
def _optional_reason(before, key):
    """Z07/B3: the recorded pre-migration reason for an OPTIONAL absence, or
    None. Absence is optional only when the snapshot carries an explicit
    reason under "optional_absent" (recorder: whoever retired the service);
    an unrecorded absence is missing mandatory proof, never optional."""
    rec = before.get("optional_absent") if isinstance(before, dict) else None
    if not isinstance(rec, dict): return None
    why = str(rec.get(key) or "").strip()
    if not why or why.lower() in ("none", "-", "?"): return None
    return why
def verify(a):
    fails, warns = [], []
    try: before = load(a.before)
    except (OSError, ValueError) as e:
        print("WARN unread: snapshot unread (%s)" % type(e).__name__); print("READY-CHECK: NOT READY (1 failures)"); return 1
    if not isinstance(before, dict) or before.get("tool") != TOOL:
        print("WARN unread: not a ready-check snapshot"); print("READY-CHECK: NOT READY (1 failures)"); return 1
    # P6 fallback for old snapshots (no live_state/append_only keys): derive
    # excluded path sets from hash_set.departments via path patterns.
    # ponytail: old snapshots cannot prefix-prove append-only growth, so those
    # paths are counted separately as OLD-SNAPSHOT-APPEND-UNVERIFIABLE and
    # never counted as lost; new snapshots carry exact records.
    _hs = before.get("hash_set") or {}
    _live_old, _app_old = {}, {}
    for _t, _m in ((_hs.get("departments") or {}).items() if isinstance(_hs, dict) else []):
        if not isinstance(_m, dict): continue
        for _rel in _m:
            if is_live_state(_rel): _live_old.setdefault(str(_t), {})[_rel] = True
            if is_append_only(_rel): _app_old.setdefault(str(_t), {})[_rel] = True
    if "live_state" not in before or "append_only" not in before:
        before = dict(before); before.setdefault("live_state", _live_old); before.setdefault("append_only", _app_old)
        before["_p6_old_snapshot"] = True
    root = root_of(a); warns += ["snapshot: %s" % w for w in before.get("warnings") or []]
    table = table_of(root)
    if table is None: warns.append("unread: department-groups.json unread")
    live, w = live_of(root)
    if w: warns.append("unread: %s" % w)
    trees = [Path(p) for p in before.get("trees") or []] or trees_of(root)
    # 1 data safe: achievable covers = head-visible digests + preserved
    # archive digests, tallied apart. A duplicate leaving live scope for
    # agents-retired/ (agents -> agents-retired move) reads SAFE-ARCHIVED,
    # not loss; a digest absent from BOTH scopes is data loss = FAIL.
    # Never let archive presence mask a file that was never head-visible
    # AND never archived: such a file matches neither counter -> FAIL.
    # (Post-move every archived file IS in the archive, so deletion without
    # archive still fails.)
    have = digests(root, trees); archived_now = archived_digests(root)
    short = {}; archived_only = 0
    for d, n in (before.get("digests") or {}).items():
        vis = min(have.get(d, 0), n); have[d] = have.get(d, 0) - vis
        rem = n - vis
        arc = min(archived_now.get(d, 0), rem); archived_now[d] = archived_now.get(d, 0) - arc
        archived_only += arc
        if rem - arc: short[d] = rem - arc
    # P6: live tick-rewritten state + append-only growth are not loss.
    # Drop their snapshot digests from short; append-only only when the old
    # bytes are still a byte-prefix of the new file (teeth: truncation or
    # rewrite keeps the digest in short -> FAIL below).
    def _drop(digest):
        if digest and short.get(digest, 0):
            short[digest] -= 1
            if short[digest] == 0: del short[digest]
    _hsd = (before.get("hash_set") or {}).get("departments") or {} if isinstance(before.get("hash_set"), dict) else {}
    live_excluded = 0
    for tkey, m in (before.get("live_state") or {}).items():
        for rel, rec in (m or {}).items():
            live_excluded += 1
            _drop(rec.get("sha256") if isinstance(rec, dict) else (_hsd.get(tkey) or {}).get(rel))
    if live_excluded:
        print("EXCLUDED-LIVE-STATE: %d live runtime-state digests excluded (rewritten each tick; changed/missing not counted as loss)" % live_excluded)
    safe_append = 0; unverifiable = 0
    for tkey, m in (before.get("append_only") or {}).items():
        for rel, rec in (m or {}).items():
            if rec is True:  # old snapshot: no prefix record, never silent
                unverifiable += 1; _drop((_hsd.get(tkey) or {}).get(rel)); continue
            p = Path(tkey) / rel
            if p.is_file() and append_safe(rec, p) and p.stat().st_size > rec.get("size", 0):
                safe_append += 1; _drop(rec.get("sha256"))
    if safe_append:
        print("SAFE-APPEND: %d append-only digests grew with prefix intact" % safe_append)
    if unverifiable:
        print("OLD-SNAPSHOT-APPEND-UNVERIFIABLE: %d append-only digests in old snapshot without prefix record (not counted as loss; re-snapshot to verify)" % unverifiable)
    if archived_only:
        print("SAFE-ARCHIVED: %d SOP/memory digests preserved in agents-retired/ only (not head-visible)" % archived_only)
        # D09: archive-only memory needs a retirement receipt, else it is loss.
        if not r2_retired_of(root):
            fails.append("1 data-safe: %d SOP/memory digests archive-only without retirement receipt (r2_retired_of empty)" % archived_only)
    if short: fails.append("1 data-safe: %d SOP/memory digests missing (%s)" % (sum(short.values()), ", ".join(sorted(short)[:5])))
    else: print("SAFE-VISIBLE: %d SOP/memory digests head-visible" % (sum((before.get("digests") or {}).values()) - archived_only - live_excluded - safe_append - unverifiable))
    # Z07/B2: an ACTIVE Command Center database is mandatory evidence. The
    # old code made a vanished recorded DB a WARN - the box read READY with
    # its SOP rows unverifiable. A database that was recorded and is gone now
    # fails unless a pre-migration reason is recorded (Z07/B3 optional
    # absence). No recorded path at all is also a failure, not silence.
    _cc_reason = _optional_reason(before, "cc_db")
    if before.get("cc_db_path"):
        cand = Path(str(before["cc_db_path"]))
        if cand.is_file():
            try:
                miss = sorted(set(before.get("sop_row_ids") or []) - set(sop_ids(cand)))
                if miss: fails.append("1 data-safe: %d CC SOP row ids missing in recorded DB (%s)" % (len(miss), ", ".join(miss[:5])))
            except sqlite3.Error as e: fails.append("1 data-safe: active CC database unread now (%s)" % type(e).__name__)
        elif _cc_reason: print("OPTIONAL-ABSENT cc_db: %s" % _cc_reason)
        else: fails.append("1 data-safe: recorded CC database missing now (%s)" % before["cc_db_path"])
    elif before.get("sop_row_ids"): fails.append("1 data-safe: snapshot SOP ids but no recorded CC db path")
    elif _cc_reason: print("OPTIONAL-ABSENT cc_db: %s" % _cc_reason)
    else: fails.append("1 data-safe: no active Command Center database (no CC db path recorded and none found)")
    now_cust = custom_folders(trees)
    for name, cnt in (before.get("custom_folders") or {}).items():
        if name not in now_cust: fails.append("1 data-safe: custom department folder gone: %s" % name)
        elif now_cust[name] < cnt: fails.append("1 data-safe: custom %s files %d -> %d" % (name, cnt, now_cust[name]))
    # 2 box healthy
    # Z07/B2: missing expected evidence (no updater rc, no CC health url) is
    # NOT a warning any more - absence of proof cannot read READY. The one
    # valid optional exception is a service whose absence carries a recorded
    # pre-migration reason (Z07/B3); everything else fails.
    if a.updater_rc is None:
        if _optional_reason(before, "updater"): print("OPTIONAL-ABSENT updater: %s" % _optional_reason(before, "updater"))
        else: fails.append("2 box-healthy: updater rc not supplied (no success proof; pass --updater-rc)")
    elif a.updater_rc != 0: fails.append("2 box-healthy: updater rc=%s" % a.updater_rc)
    gw = a.health_url or os.environ.get("READY_CHECK_GATEWAY_URL")
    if gw:
        _gw = gw.rstrip("/")
        st = http_ok(_gw if _gw.endswith("/healthz") else _gw + "/healthz")
        if st != 200: fails.append("2 box-healthy: gateway health %s" % (st or "unreachable"))
    else: fails.append("2 box-healthy: gateway health URL not supplied (services unproven)")
    exe = shutil.which("openclaw")
    if exe:
        try:
            pr = subprocess.run([exe, "channels", "status", "--json"], capture_output=True, text=True, timeout=30)
            if pr.returncode != 0: fails.append("2 box-healthy: channels status rc=%s" % pr.returncode)
            else:
                bad = [n for n, r in (json.loads(pr.stdout).get("channels") or {}).items() if isinstance(r, dict) and r.get("configured") and not r.get("connected")]
                if bad: fails.append("2 box-healthy: channels not connected: %s" % ", ".join(sorted(bad)[:5]))
        except (OSError, ValueError) as e: fails.append("2 box-healthy: channels unread (%s)" % type(e).__name__)
    else: fails.append("2 box-healthy: openclaw CLI not on PATH (channels unproven)")
    cc_url = a.cc_health_url or os.environ.get("READY_CHECK_CC_HEALTH_URL")
    if cc_url:
        st = http_ok(cc_url)
        if st != 200: fails.append("2 box-healthy: Command Center health %s" % (st or "unreachable"))
    elif _optional_reason(before, "cc_health"): print("OPTIONAL-ABSENT cc_health: %s" % _optional_reason(before, "cc_health"))
    else: fails.append("2 box-healthy: CC health url not supplied (Command Center unproven)")
    if a.downtime_seconds is None:
        if _optional_reason(before, "downtime"): print("OPTIONAL-ABSENT downtime: %s" % _optional_reason(before, "downtime"))
        else: fails.append("2 box-healthy: downtime seconds not supplied (downtime unproven)")
    elif a.downtime_seconds > 300: fails.append("2 box-healthy: gateway down %ss (>300)" % a.downtime_seconds)
    # 3 counts
    specs, heads, spec_names = shipped(table); customs = set(before.get("custom_departments") or [])
    dept_now = set()
    for t in trees:
        try:
            for e in os.scandir(t):
                if e.is_dir() and not e.name.startswith("."): dept_now.add(e.name)
        except OSError as e: warns.append("unread: departments tree unread (%s)" % type(e).__name__)
    def present(slug):
        return resolves(slug, dept_now, trees) is not None
    if trees:
        miss = [d for d in sorted(set(ELEVEN) | customs) if not present(d)]
        if miss: fails.append("3 counts: departments missing: %s" % ", ".join(miss[:6]))
    else: warns.append("unread: no departments tree resolved")
    live_low = {k.lower(): k for k in live}
    kept_evidenced = True
    kept = {k.lower() for k in before.get("kept_by_name") or []}
    if not kept:
        rk, rw = kept_of(root)
        kept = {k.lower() for k, r in rk.items() if r in KEPT_REASONS}
        if rw: warns.append("unread: %s" % rw)
    if not kept and before.get("receipt_kept") is not None:
        kept = {str(k).lower() for k, r in (before.get("receipt_kept") or {}).items() if k and r in KEPT_REASONS}
    if before.get("receipt_readable") is False and not kept:
        fails.append("3 counts: retained identities unproven (converter receipt unreadable at snapshot; receipt_kept empty)")
    if not kept and before.get("receipt_kept") is None:
        # No receipt in snapshot and none readable now: converter constant
        # fallback. Z07/B2: constants are not evidence, so they exempt an agent
        # from the gone/specialty tests but never prove a retained one survived.
        kept = {k.lower() for k in KEPT_FALLBACK}; kept_evidenced = False
    dept_heads = {str(((table or {}).get("departments") or {}).get(d, {}).get("agent") or ("dept-%s" % d)).lower() for d in ELEVEN}
    miss_heads = sorted(h for h in dept_heads if h not in live_low)
    if miss_heads and table is not None: fails.append("3 counts: department heads missing: %s" % ", ".join(miss_heads[:6]))
    # Z07/B2: the expected CEO is mandatory evidence. The old gate only walked
    # dept heads, so a box with no `main` agent read READY (false green #1).
    # Identity is the converter's own constant, core_roster.py:63 CEO_ID="main".
    if "main" not in live_low:
        fails.append("3 counts: expected CEO agent missing (main)")
    # Z07/B2: every retained-by-name identity must still be live. The old gate
    # used `kept` only to EXEMPT an agent from the gone/specialty tests, so a
    # deleted retained Presentations head read READY (false green #2).
    # Z07/B3: a retained identity that is gone is optional only with a
    # recorded pre-migration reason; otherwise it is missing evidence.
    _kept_gone = sorted(k for k in kept if k not in live_low and not _optional_reason(before, "kept:%s" % k))
    if table is not None and _kept_gone and kept_evidenced:
        fails.append("3 counts: retained identities missing: %s" % ", ".join(_kept_gone[:6]))
    elif table is not None and _kept_gone:
        # Fallback constants only: cannot prove the retained set either way.
        fails.append("3 counts: retained identities unproven (no converter receipt; constant fallback cannot prove %s live)"
                     % ", ".join(_kept_gone[:6]))
    bad = [o for l, o in live_low.items() if l in specs and l not in heads and l not in kept and l != "dept-general-task"]
    if table is not None and bad: fails.append("3 counts: shipped specialty agents still live: %s" % ", ".join(sorted(bad)[:6]))
    retired = r2_retired_of(root)
    gone, accepted = [], 0
    for aid in before.get("live_agents") or []:
        l = str(aid).lower()
        if l in ("main",) or l in dept_heads or l in kept or l in specs: continue
        if l.startswith("dept-") and norm(l[5:]) in spec_names: continue
        if l in retired and l not in live_low: accepted += 1; continue
        if l not in live_low: gone.append(str(aid))
    if accepted: print("R2-RETIRED accepted: %d" % accepted)
    if gone: fails.append("3 counts: non-shipped agents gone: %s" % ", ".join(sorted(gone)[:6]))
    # D05 jobs/bindings + D08 shared digests + D12 gen-outside (Z07 correction)
    _now_jobs, _now_bind = _jobs_bindings_snapshot(root)
    _prev_jobs = before.get("job_owners")
    if isinstance(_prev_jobs, dict) and _prev_jobs:
        if _now_jobs is None:
            fails.append("3 counts: job owners unread now (cron list failed)")
        else:
            _vanished = sorted(set(_prev_jobs) - set(_now_jobs))
            if _vanished: fails.append("3 counts: %d job(s) gone: %s" % (len(_vanished), ", ".join(_vanished[:5])))
            _ownerchg = sorted(k for k in _prev_jobs if k in _now_jobs and str(_prev_jobs[k] or "") != str(_now_jobs.get(k) or ""))[:5]
            if _ownerchg: fails.append("3 counts: job owner(s) changed: %s" % ", ".join(_ownerchg))
    _prev_bind = before.get("bindings")
    if isinstance(_prev_bind, list) and _prev_bind:
        if not isinstance(_now_bind, list):
            fails.append("3 counts: bindings unread now")
        else:
            _proj = lambda rows: sorted((str(r.get("agentId") or "").lower(), str(r.get("rest") or "")) for r in rows if isinstance(r, dict))
            if _proj(_prev_bind) != _proj(_now_bind):
                fails.append("3 counts: bindings changed or lost (%d -> %d)" % (len(_prev_bind), len(_now_bind)))
    _prev_sh = before.get("shared_digests")
    # D08/Z09 interface: fail on mismatch only when an external recorded map
    # (READY_CHECK_SHARED_DIGESTS at snapshot time) defines client bytes.
    # Without it, unify restamps stay not-loss (existing contract) and the
    # observed map is recorded for Z09 to consume.
    if isinstance(_prev_sh, dict) and _prev_sh and before.get("shared_digests_external"):
        _now_sh = shared_digests(root)
        _shbad = sorted(k for k, v in _prev_sh.items() if _now_sh.get(k) != v)[:5]
        if _shbad: fails.append("1 data-safe: overwritten shared-core client bytes: %s" % ", ".join(_shbad))
    _prev_go = before.get("gen_outside")
    if isinstance(_prev_go, dict) and _prev_go:
        _now_go = _gen_outside_now(root, trees)
        _gobad = sorted(k for k, v in _prev_go.items() if _now_go.get(k) != v)[:5]
        if _gobad: fails.append("1 data-safe: CORE-05 outside-block memory changed: %s" % ", ".join(_gobad))
    # 4 idempotent
    # Z07/B4: BOTH pass files are required on the final-call path. The old code
    # made a missing pass1/pass2 a WARN, so an unchecked second pass read READY
    # (false green #4). Both must also be snapshots OF THIS ROLL and must agree.
    _p1, _p2 = a.pass1 or os.environ.get("READY_CHECK_PASS1"), a.pass2 or os.environ.get("READY_CHECK_PASS2")
    if _p1 and _p2:
        try:
            _d1, _d2 = load(_p1), load(_p2)
            h1, h2 = (_d1.get("hash_set") or {}), (_d2.get("hash_set") or {})
            # Live tick-state churn between passes is expected; strip those
            # paths before comparing, or every live box fails idempotent.
            for _h in (h1, h2):
                for _t in list((_h.get("departments") or {}).keys()):
                    _m = _h["departments"][_t]
                    for _rel in list(_m or {}):
                        if is_live_state(_rel): del _m[_rel]
            # Z07/B4: a pass from another roll (or another box) is not this
            # roll's second pass. Wrong attempt cannot produce READY.
            _br = str(before.get("roll_id") or a.roll_id or os.environ.get("READY_CHECK_ROLL_ID") or "")
            _wrong = [n for n, d in (("pass1", _d1), ("pass2", _d2))
                      if not isinstance(d, dict) or d.get("tool") != TOOL
                      or (_br and str(d.get("roll_id") or "") != _br)]
            if not _br and any(isinstance(d, dict) and d.get("roll_id") for d in (_d1, _d2)):
                _ids = {str(d.get("roll_id") or "") for d in (_d1, _d2) if isinstance(d, dict)}
                if len(_ids - {""}) > 1 or _ids - {""}:
                    fails.append("4 idempotent: pass files name roll %s but snapshot names none (wrong schema or attempt)" % ",".join(sorted(_ids - {""}))[:60])
            if _wrong: fails.append("4 idempotent: %s not a %s snapshot of this roll %s (wrong schema or attempt)"
                                    % ("/".join(_wrong), TOOL, _br or "?"))
            diffs = [k for k in ("agents", "departments", "personas") if h1.get(k) != h2.get(k)]
            if diffs: fails.append("4 idempotent: pass1/pass2 differ: %s" % ", ".join(diffs))
            if not h1 or not h2: fails.append("4 idempotent: pass snapshot carries no hash_set (blank output)")
        except (OSError, ValueError) as e: fails.append("4 idempotent: pass snapshots unread (%s)" % type(e).__name__)
    else: fails.append("4 idempotent: pass1/pass2 not supplied (second pass unproven)")
    # 5 reasoning guard (G1/G3): never READY with stripped reasoning.
    # Self-contained check (no import of ensure-reasoning): every entry in
    # openclaw.json models.providers + every per-agent catalog must carry
    # reasoning=true, all five levels, a contextWindow. google/openai
    # skipped (embedding/Codex-runtime profile), matching the guard helper.
    # Catalog path resolves per entry exactly like ensure-reasoning.py:
    # <agentDir>/models.json when agents.entries[].agentDir is set (agent/
    # subdir fallback), else agents/<id>/models.json then
    # agents/<id>/agent/models.json -- a clean default-layout decoy never
    # masks a stripped agentDir catalog.
    _LV5 = {"low", "medium", "high", "xhigh", "max"}
    def _reasoning_gaps(doc, where):
        out = []
        provs = ((doc.get("models") or {}).get("providers") if isinstance(doc, dict) and isinstance(doc.get("models"), dict) else None) or (doc.get("providers") if isinstance(doc, dict) else None) or {}
        for pn, pv in (provs or {}).items():
            if pn in ("google", "openai") or not isinstance(pv, dict): continue
            for m in pv.get("models") or []:
                if not isinstance(m, dict) or not m.get("id"): continue
                compat = m.get("compat") if isinstance(m.get("compat"), dict) else {}
                raw = compat.get("supportedReasoningEfforts")
                have = set(str(x) for x in raw) if isinstance(raw, list) else set(str(x) for x in raw.keys()) if isinstance(raw, dict) else set()
                _want = {"low", "medium", "high", "max"} if pn == "ollama" else _LV5
                miss = [k for k, ok in (("reasoning", m.get("reasoning") is True), ("levels", _want <= have), ("contextWindow", bool(m.get("contextWindow")))) if not ok]
                if miss: out.append("%s %s/%s missing %s" % (where, pn, m["id"], ",".join(miss)))
        return out
    def _catalog_path(_aid, _cfg):
        _ag = _cfg.get("agents") if isinstance(_cfg, dict) and isinstance(_cfg.get("agents"), dict) else {}
        _entry = {}
        _ent = _ag.get("entries")
        if isinstance(_ent, dict) and isinstance(_ent.get(_aid), dict): _entry = _ent[_aid]
        elif isinstance(_ent, list):
            for _v in _ent:
                if isinstance(_v, dict) and _v.get("id") == _aid: _entry = _v; break
        if not _entry and isinstance(_ag.get("list"), list):
            for _v in _ag["list"]:
                if isinstance(_v, dict) and _v.get("id") == _aid: _entry = _v; break
        _ad = _entry.get("agentDir") if isinstance(_entry, dict) else None
        if _ad:
            _base = Path(os.path.expanduser(str(_ad)))
            if not _base.is_absolute(): _base = root / _base
            for _cand in (_base / "models.json", _base / "agent" / "models.json"):
                if _cand.is_file(): return _cand
            return None
        for _cand in (root / "agents" / str(_aid) / "models.json", root / "agents" / str(_aid) / "agent" / "models.json"):
            if _cand.is_file(): return _cand
        return None
    try:
        _cfg_now = load(root / "openclaw.json")
        _rg = _reasoning_gaps(_cfg_now, "openclaw.json")
        _ids = set(live)
        _agents_dir = root / "agents"
        if _agents_dir.is_dir():
            for _sub in _agents_dir.iterdir():
                if _sub.is_dir(): _ids.add(_sub.name)
        for _aid in sorted(_ids):
            _cat = _catalog_path(_aid, _cfg_now)
            if _cat is None: continue
            try: _rg += _reasoning_gaps(load(_cat), "%s (%s)" % (_aid, _cat))
            except (OSError, ValueError): warns.append("unread: %s catalog unread (%s)" % (_aid, _cat))
        if _rg: fails.append("5 reasoning: %d entr%s missing reasoning/levels/contextWindow (%s)" % (len(_rg), "y" if len(_rg) == 1 else "ies", "; ".join(sorted(_rg)[:6])))
        else: print("REASONING-OK: every model entry has reasoning, five levels, context window")
    except (OSError, ValueError) as e:
        warns.append("unread: reasoning check unread (%s)" % type(e).__name__)
    # 6 provider-health (G5): warning only; never flips READY either way.
    for _f in provider_health_of(root):
        print(provider_health_line(_f))
    for f in fails: print("FAIL %s" % f)
    for w in warns: print("WARN %s" % w)
    # Z07/B1: ONE versioned result every consumer (chart, receipt, ledger)
    # reads instead of re-deriving the verdict from the line. Same JSON
    # convention as the snapshot: tool, version, mode, then client, attempt,
    # pins, scope, evidence references, checks, reasons, verdict, pending work.
    _opt_acc = {}
    for _k, _v in (before.get("optional_absent") or {}).items() if isinstance(before.get("optional_absent"), dict) else []:
        if str(_v or "").strip() and str(_v).strip().lower() not in ("none", "-", "?"): _opt_acc[str(_k)] = str(_v)
    result = {
        "tool": TOOL, "version": VERSION, "mode": "verify",
        "optional_absent": _opt_acc,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "client": str(before.get("client") or os.environ.get("READY_CHECK_CLIENT") or ""),
        "attempt": str(before.get("roll_id") or a.roll_id or ""),
        "pins": before.get("pins") if isinstance(before.get("pins"), dict) else {},
        "scope": {"root": str(root), "trees": [str(t) for t in trees],
                  "cc_db_path": before.get("cc_db_path") or "",
                  "pass1": str(_p1 or ""), "pass2": str(_p2 or "")},
        "evidence": {"snapshot": str(a.before),
                     "snapshot_sha256": _safe_sha(a.before),
                     "pass1_sha256": _safe_sha(_p1), "pass2_sha256": _safe_sha(_p2),
                     "live_state_excluded": live_excluded, "safe_append": safe_append,
                     "archived_only": archived_only, "unverifiable": unverifiable},
        "checks": [{"id": i + 1, "reason": f} for i, f in enumerate(fails)],
        "reasons": list(fails),
        "verdict": "NOT READY" if fails else "READY",
        "pending_work": [] if not fails else list(fails),
        "warnings": list(warns),
    }
    if os.environ.get("READY_CHECK_RESULT_OUT"):
        try: Path(os.environ["READY_CHECK_RESULT_OUT"]).write_text(json.dumps(result, indent=1, sort_keys=True), encoding="utf-8")
        except OSError as e: print("WARN unread: could not write result json (%s)" % type(e).__name__)
    if getattr(a, "json", False): print(json.dumps(result, indent=1, sort_keys=True))
    if fails: print("READY-CHECK: NOT READY (%d failures)" % len(fails)); return 1
    print("READY-CHECK: READY"); return 0
def _safe_sha(p):
    """The file digest for the result's evidence block; '' when unread."""
    if not p: return ""
    try: return sha_file(p)
    except (OSError, TypeError, ValueError): return ""
# ---------------------------------------------------------- provider health ---
# ponytail: line-shape detector over gateway.log model-fetch responses only;
# upgrade = structured provider-health probe when gateway exposes one.
_PH_FETCH = re.compile(r"\[model-fetch\].*?provider=(\S+).*?model=(\S+).*?status=(\d{3})")
_PH_TS = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)")
_PH_WINDOW = 7 * 86400
_PH_MIN = 3
_QUOTA_WORDS = ("insufficient_quota", "quota exceeded", "quota_exceeded", "exceeded your current quota", "billing")
def _ph_class(status, line):
    low = line.lower()
    if status == 402 or "insufficient_balance" in low or "insufficient balance" in low or "payment required" in low:
        return "billing"
    if status == 401 or "invalid_api_key" in low or "unauthorized" in low or "authentication" in low:
        return "auth"
    if status == 429 and any(w in low for w in _QUOTA_WORDS):
        return "quota"
    return None
def _ph_epoch(s):
    try:
        import calendar as _cal
        m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(Z|[+-]\d{2}:\d{2})?$", s or "")
        if not m: return None
        t = _cal.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
        off = m.group(2)
        if off and off != "Z":
            sign = 1 if off[0] == "+" else -1
            t -= sign * (int(off[1:3]) * 3600 + int(off[4:6]) * 60)
        return t
    except (ValueError, OverflowError):
        return None
def scan_provider_health(text, now=None):
    """Pure. Returns firing findings sorted by failures desc. A finding is
    {provider, model, class, failures, successes, since}. Rule: >=3 failures
    same provider+model+class inside 7d AND (successes==0 OR failures>successes)."""
    now = time.time() if now is None else now
    agg = {}
    for ln in (text or "").splitlines():
        m = _PH_FETCH.search(ln)
        if not m: continue
        provider, model, status = m.group(1), m.group(2), int(m.group(3))
        tsm = _PH_TS.match(ln)
        ts = _ph_epoch(tsm.group(1)) if tsm else None
        if ts is not None and not (now - _PH_WINDOW <= ts <= now + 3600): continue
        key = (provider, model)
        row = agg.setdefault(key, {"provider": provider, "model": model, "successes": 0, "classes": {}})
        if status == 200:
            row["successes"] += 1; continue
        cls = _ph_class(status, ln)
        if cls is None: continue
        c = row["classes"].setdefault(cls, {"failures": 0, "first": ts})
        c["failures"] += 1
        if ts is not None and (c["first"] is None or ts < c["first"]): c["first"] = ts
    out = []
    for row in agg.values():
        for cls, c in row["classes"].items():
            if c["failures"] >= _PH_MIN and (row["successes"] == 0 or c["failures"] > row["successes"]):
                out.append({"provider": row["provider"], "model": row["model"], "class": cls,
                            "failures": c["failures"], "successes": row["successes"], "since": c["first"]})
    out.sort(key=lambda r: (-r["failures"], r["provider"], r["model"], r["class"]))
    return out
def provider_health_line(f):
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(f["since"])) if f.get("since") else "unknown"
    return ("PROVIDER-HEALTH: %s %s %s x%d successes=%d since=%s - box on fallback"
            % (f["provider"], f["model"], f["class"], f["failures"], f["successes"], since))
def gateway_log_paths(root):
    home = Path.home()
    seen, out = set(), []
    for p in (root / "logs" / "gateway.log", root / "logs" / "gateway.log.1",
              home / ".openclaw" / "logs" / "gateway.log",
              home / "Library" / "Logs" / "openclaw" / "gateway.log"):
        try: rp = str(p.resolve())
        except OSError: rp = str(p)
        if rp in seen: continue
        seen.add(rp)
        if p.is_file(): out.append(p)
    return out
def provider_health_of(root, now=None):
    now = int(os.environ["READY_CHECK_PROVIDER_HEALTH_NOW"]) if os.environ.get("READY_CHECK_PROVIDER_HEALTH_NOW") else (time.time() if now is None else now)
    chunks = []
    for p in gateway_log_paths(root):
        try:
            with open(p, "rb") as fh:
                fh.seek(0, os.SEEK_END); size = fh.tell()
                fh.seek(max(0, size - (8 << 20)))  # tail bound: 8 MiB covers 7d bursts; never whole-log scan
                chunks.append(fh.read().decode("utf-8", "replace"))
        except OSError:
            continue
    if not chunks: return []
    return scan_provider_health("\n".join(chunks), now)
def _ph_send_rescue(msg, root):
    """Existing escalation surface (disk-usage-alert.sh shape): Rescue Rangers
    webhook, only with a resolvable box slug. Never invents a sender."""
    url = os.environ.get("RESCUE_RANGERS_WEBHOOK_URL") or ""
    slug = os.environ.get("FLEET_STANDING_BOX_SLUG") or ""
    if not url or not slug: return False
    import json as _json, urllib.request as _ur
    body = _json.dumps({"action": "escalate", "boxName": slug,
                        "clientName": os.environ.get("FLEET_STANDING_CLIENT_LABEL") or slug,
                        "agent": "provider-health", "message": msg}).encode()
    req = _ur.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    if os.environ.get("RESCUE_RANGERS_WEBHOOK_SECRET"):
        req.add_header("X-Rescue-Secret", os.environ["RESCUE_RANGERS_WEBHOOK_SECRET"])
    try:
        with _ur.urlopen(req, timeout=15) as r: return 200 <= r.status < 300
    except (OSError, ValueError):
        return False
def dispatch_provider_health_alerts(findings, state_dir, now=None, sender=None):
    """Dedupe: same provider+model+class alert once per 24h per box. State file
    <state_dir>/provider-health-alerts.json maps key -> last-sent epoch.
    Returns rows with alert=sent|suppressed-dedupe|skipped-no-surface."""
    now = time.time() if now is None else now
    state_dir = Path(state_dir); state_dir.mkdir(parents=True, exist_ok=True)
    sf = state_dir / "provider-health-alerts.json"
    try: state = json.loads(sf.read_text(encoding="utf-8"))
    except (OSError, ValueError): state = {}
    if not isinstance(state, dict): state = {}
    send = sender or (lambda msg: _ph_send_rescue(msg, None))
    out = []
    for f in findings or []:
        key = "%s|%s|%s" % (f["provider"], f["model"], f["class"])
        row = dict(f); row["key"] = key
        last = state.get(key)
        try: last = float(last)
        except (TypeError, ValueError): last = None
        if last is not None and now - last < 86400:
            row["alert"] = "suppressed-dedupe"; out.append(row); continue
        msg = provider_health_line(f)
        try: ok = bool(send(msg))
        except Exception: ok = False
        if ok:
            state[key] = now; row["alert"] = "sent"
            try: sf.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
            except OSError: pass
        else:
            row["alert"] = "skipped-no-surface"
        out.append(row)
    return out
def main(argv=None):
    p = argparse.ArgumentParser(description="Fable section 2 four-check READY test"); sub = p.add_subparsers(dest="mode")
    s = sub.add_parser("snapshot"); s.add_argument("--out", required=True); s.add_argument("--roll-id", default=""); s.add_argument("--root")
    v = sub.add_parser("verify"); v.add_argument("--before", required=True); v.add_argument("--root")
    v.add_argument("--updater-rc", type=int, default=None); v.add_argument("--downtime-seconds", type=float, default=None)
    v.add_argument("--health-url"); v.add_argument("--cc-health-url"); v.add_argument("--pass1"); v.add_argument("--pass2")
    v.add_argument("--roll-id", default="", help="attempt/roll id both pass files must carry")
    v.add_argument("--json", action="store_true", help="also print the versioned verify result as JSON")
    ph = sub.add_parser("provider-health"); ph.add_argument("--root"); ph.add_argument("--alert", action="store_true", help="also dispatch deduped Rescue Rangers alert")
    a = p.parse_args(argv)
    if a.mode == "provider-health":
        root = root_of(a); findings = provider_health_of(root)
        for f in findings: print(provider_health_line(f))
        if a.alert and findings:
            for r in dispatch_provider_health_alerts(findings, root / "state"):
                print("PROVIDER-HEALTH-ALERT %s alert=%s" % (r["key"], r["alert"]))
        if not findings: print("PROVIDER-HEALTH: ok")
        return 1 if findings else 0
    if a.mode == "snapshot":
        out = Path(a.out)
        if out.exists(): print("%s: snapshot refused, exists (never reused): %s" % (TOOL, out)); return 2
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(snapshot(root_of(a), a.roll_id), indent=1, sort_keys=True), encoding="utf-8")
        print("%s: snapshot written to %s" % (TOOL, out)); return 0
    if a.mode == "verify": return verify(a)
    p.print_help(); return 2
if __name__ == "__main__": raise SystemExit(main())
