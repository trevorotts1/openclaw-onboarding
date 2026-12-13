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
TOOL, VERSION = "ready-check", 1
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
def gen_index(p):
    if Path(p).name != "MEMORY.md": return False
    try: t = Path(p).read_text(errors="ignore")
    except OSError: return False
    return "CORE-05:BEGIN MEMORY" in t and "CORE-05:END MEMORY" in t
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
def pins_of(snapshot_dir=None):
    # Z24 B1/B4: the candidate identity a saved stage belongs to. Every value
    # comes from an existing caller/environment slot; nothing is fabricated --
    # an absent pin stays null and verify names it instead of inventing one.
    out = {}
    for k, envs in (("onboarding_sha", ("BFR_ONBOARDING_SHA", "READY_CHECK_ONBOARDING_SHA")),
                    ("ninerouter_target", ("BFR_NINE_TARGET", "READY_CHECK_NINE_TARGET")),
                    ("roll_tag", ("BFR_ROLL_TAG", "BFR_ROLL_ID")),
                    ("cc_identity", ("READY_CHECK_CC_IDENTITY",))):
        v = next((os.environ[e].strip() for e in envs if os.environ.get(e)), "")
        out[k] = v or None
    return out
def snapshot_id(snap):
    # Stable identity of a saved stage: content hash over everything except the
    # wall clock, so two passes over an unchanged box share one id and a changed
    # second pass names a different one.
    body = {k: v for k, v in snap.items() if k not in ("created_at", "snapshot_id", "first_baseline")}
    return sha_text(json.dumps(body, ensure_ascii=False, sort_keys=True, default=str))
def _roll_base(roll_id):
    # Z24-D02: a retry bumps the attempt suffix (-a1, -a2); the first baseline
    # belongs to the un-suffixed roll, so both sides strip a trailing -aN.
    return re.sub(r"-a\d+$", "", str(roll_id or ""))
def first_baseline_of(out, roll_id):
    # Z24 B1: the FIRST baseline of a roll is preserved across retry. A later
    # snapshot under a new name records the original file+id and never rewrites
    # it; an unreadable sibling is named, never silently skipped.
    out, keep = Path(out), None
    prior = None
    for p in sorted(out.parent.glob("*before*.json")):
        if p.resolve() == out.resolve(): continue
        try: d = load(p)
        except (OSError, ValueError): continue
        if not isinstance(d, dict) or d.get("tool") != TOOL: continue
        if _roll_base(d.get("roll_id")) != _roll_base(roll_id): continue
        rec = {"file": str(p), "snapshot_id": d.get("snapshot_id") or snapshot_id(d), "created_at": d.get("created_at") or ""}
        # A sibling that itself recorded a first baseline points at the true
        # first; follow it so a second retry still names the first file.
        fb = d.get("first_baseline")
        if isinstance(fb, dict) and fb.get("file"):
            rec = {"file": str(fb.get("file")), "snapshot_id": fb.get("snapshot_id") or rec["snapshot_id"],
                   "created_at": fb.get("created_at") or rec["created_at"]}
        if prior is None: prior = rec
        # earliest created_at wins
        if not keep or (rec["created_at"] and (not keep["created_at"] or rec["created_at"] < keep["created_at"])):
            keep = rec
    return keep or prior
def snapshot(root, roll_id, out=None):
    live, w1 = live_of(root); table = table_of(root); customs, w2 = customs_of(root, table)
    kept, w3 = kept_of(root); trees = trees_of(root); warns = [w for w in (w1, w2, w3) if w]
    live_state, append_only = live_append_records(root, trees)
    db = cc_db(root); ids, dbp = [], None
    if db:
        dbp = str(db)
        try: ids = sop_ids(db)
        except sqlite3.Error as e: warns.append("CC sops unread (%s)" % type(e).__name__)
    else: warns.append("no Command Center database found")
    snap = {"tool": TOOL, "version": VERSION, "mode": "snapshot", "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "roll_id": roll_id or "", "root": str(root), "digests": digests(root, trees), "sop_row_ids": ids, "cc_db_path": dbp,
            "live_agents": sorted(live), "custom_departments": sorted(customs), "custom_folders": custom_folders(trees),
            "kept_by_name": sorted(k for k, r in kept.items() if r in KEPT_REASONS), "receipt_kept": kept,
            "trees": [str(t) for t in trees], "archived_digests": archived_digests(root),
            "live_state": live_state, "append_only": append_only,
            "hash_set": hash_set(root, trees), "warnings": warns,
            "pins": pins_of(), "restore_source": {"root": str(root), "cc_db_path": dbp,
                                                 "archived_scope": str(root / "agents-retired"),
                                                 "access": "read-only snapshot; the box is never written by this tool"}}
    if out is not None:
        snap["first_baseline"] = first_baseline_of(out, roll_id)
    snap["snapshot_id"] = snapshot_id(snap)
    return snap
def http_probe(url):
    """(status, parsed json body or None). One read; unread is (0, None) and never a pass."""
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            st, raw = r.status, r.read(65536)
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, OSError, ValueError):
        return 0, None
    try: return st, json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError): return st, None
def http_ok(url):
    return http_probe(url)[0]
def body_identity(body):
    # Z24 B3: the identity a Command Center health body carries. companyScope
    # (src/lib/company-scope.ts) is the one existing shape: configured + majority.
    if not isinstance(body, dict): return None
    c = body.get("company") if isinstance(body.get("company"), dict) else {}
    vals = [str(c.get(k)) for k in ("configured", "majority") if c.get(k)]
    for k in ("companyId", "company_id"):
        if body.get(k): vals.append(str(body[k]))
    return vals or None
# Z24-D06: ONE sample producer only -- bfr-roll.py PROBE appends to
# health-<roll>.journal. The former health-sample mode here had no caller and
# is deleted; verify consumes PROBE samples via read_journal below.
def read_journal(journal):
    rows = []
    try: lines = Path(journal).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError: return rows
    for ln in lines:
        parts = ln.split("|")
        if len(parts) < 4: continue
        try: ts = _epoch_of(parts[0])
        except ValueError: continue
        if ts is None: continue
        rows.append({"ts": ts, "at": parts[0], "url": parts[1], "status": parts[2], "identity": parts[3]})
    return rows
def _epoch_of(s):
    import calendar as _cal
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?Z$", s or "")
    if not m: raise ValueError("ts")
    return _cal.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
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
    if short: fails.append("1 data-safe: %d SOP/memory digests missing (%s)" % (sum(short.values()), ", ".join(sorted(short)[:5])))
    else: print("SAFE-VISIBLE: %d SOP/memory digests head-visible" % (sum((before.get("digests") or {}).values()) - archived_only - live_excluded - safe_append - unverifiable))
    if before.get("cc_db_path"):
        cand = Path(str(before["cc_db_path"]))
        if cand.is_file():
            try:
                miss = sorted(set(before.get("sop_row_ids") or []) - set(sop_ids(cand)))
                if miss: fails.append("1 data-safe: %d CC SOP row ids missing in recorded DB (%s)" % (len(miss), ", ".join(miss[:5])))
            except sqlite3.Error as e: warns.append("unread: CC sops unread now (%s)" % type(e).__name__)
        else: warns.append("unread: recorded CC database missing now (%s)" % before["cc_db_path"])
    elif before.get("sop_row_ids"): warns.append("unread: snapshot SOP ids but no recorded CC db path")
    now_cust = custom_folders(trees)
    for name, cnt in (before.get("custom_folders") or {}).items():
        if name not in now_cust: fails.append("1 data-safe: custom department folder gone: %s" % name)
        elif now_cust[name] < cnt: fails.append("1 data-safe: custom %s files %d -> %d" % (name, cnt, now_cust[name]))
    # 2 box healthy
    if a.updater_rc is None: warns.append("updater rc not supplied")
    elif a.updater_rc != 0: fails.append("2 box-healthy: updater rc=%s" % a.updater_rc)
    gw = a.health_url or os.environ.get("READY_CHECK_GATEWAY_URL")
    if gw:
        st = http_probe(gw.rstrip("/") + "/healthz")[0]
        if st != 200: fails.append("2 box-healthy: gateway health %s" % (st or "unreachable"))
    exe = shutil.which("openclaw")
    if exe:
        try:
            pr = subprocess.run([exe, "channels", "status", "--json"], capture_output=True, text=True, timeout=30)
            if pr.returncode != 0: warns.append("unread: channels status rc=%s" % pr.returncode)
            else:
                bad = [n for n, r in (json.loads(pr.stdout).get("channels") or {}).items() if isinstance(r, dict) and r.get("configured") and not r.get("connected")]
                if bad: fails.append("2 box-healthy: channels not connected: %s" % ", ".join(sorted(bad)[:5]))
        except (OSError, ValueError) as e: warns.append("unread: channels unread (%s)" % type(e).__name__)
    else: warns.append("unread: openclaw CLI not on PATH (channels unchecked)")
    cc_url = a.cc_health_url or os.environ.get("READY_CHECK_CC_HEALTH_URL")
    cc_ident = (a.cc_identity or os.environ.get("READY_CHECK_CC_IDENTITY") or "").strip()
    if cc_url:
        st, body = http_probe(cc_url)
        if st != 200: fails.append("2 box-healthy: Command Center health %s" % (st or "unreachable"))
        else:
            # Z24 B3: a 200 from an unrelated endpoint or another company is not
            # this box's Command Center. The body must carry THIS box's identity.
            ok_ids = body_identity(body)
            if not cc_ident:
                fails.append("2 box-healthy: Command Center identity not supplied (a bare 200 cannot prove this box)")
            elif not ok_ids:
                fails.append("2 box-healthy: Command Center 200 carries no company identity (%s)" % cc_url)
            elif cc_ident not in ok_ids:
                fails.append("2 box-healthy: Command Center identity %s is not this box (body says %s)" % (cc_ident, ",".join(ok_ids)))
    else: warns.append("CC health url not supplied (unchecked)")
    if a.downtime_seconds is not None:
        if a.downtime_seconds > 300: fails.append("2 box-healthy: gateway down %ss (>300)" % a.downtime_seconds)
    else: warns.append("downtime not supplied (gateway outage unproven; pass --downtime-seconds or --health-journal)")
    # Z24 B3: continuous sample evidence. One later 200 cannot prove a start; a
    # gap over 300s, an unrelated endpoint or a missing sample set blocks.
    hj = getattr(a, "health_journal", None) or os.environ.get("READY_CHECK_HEALTH_JOURNAL")
    if hj:
        rows = read_journal(hj)
        if not rows: fails.append("2 box-healthy: health journal %s has no readable sample" % hj)
        else:
            want = (cc_url or "http://127.0.0.1:%s/api/health" % (getattr(a, "cc_port", None) or os.environ.get("READY_CHECK_CC_PORT") or "4000"))
            mine = [r for r in rows if r["url"].rstrip("/") == want.rstrip("/")]
            if not mine: fails.append("2 box-healthy: health journal holds no sample of this box's CC (%s)" % want)
            bad = [r for r in mine if r["status"] != "200"]
            if bad: fails.append("2 box-healthy: %d CC health sample(s) were not 200 (first %s %s)" % (len(bad), bad[0]["at"], bad[0]["status"]))
            if cc_ident:
                other = [r for r in mine if r["identity"] == "-" or cc_ident not in r["identity"].split(",")]
                if other: fails.append("2 box-healthy: %d CC health sample(s) were not this box (first %s says %s)" % (len(other), other[0]["at"], other[0]["identity"]))
            gap, prev = 0.0, None
            for r in mine:
                if prev is not None: gap = max(gap, r["ts"] - prev)
                prev = r["ts"]
            if gap > 300: fails.append("2 box-healthy: CC health gap %ds (>300) inside the journal" % int(gap))
    elif cc_url: fails.append("2 box-healthy: health journal not supplied (continuous CC health unproven; a bare 200 cannot prove this box)")
    else: warns.append("health journal not supplied (continuous CC health unproven)")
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
    kept = {k.lower() for k in before.get("kept_by_name") or []}
    if not kept:
        rk, rw = kept_of(root)
        kept = {k.lower() for k, r in rk.items() if r in KEPT_REASONS}
        if rw: warns.append("unread: %s" % rw)
    if not kept and before.get("receipt_kept") is not None:
        kept = {str(k).lower() for k, r in (before.get("receipt_kept") or {}).items() if r in KEPT_REASONS}
    if not kept and before.get("receipt_kept") is None:
        # No receipt in snapshot and none readable now: converter constant fallback.
        kept = {k.lower() for k in KEPT_FALLBACK}
    dept_heads = {str(((table or {}).get("departments") or {}).get(d, {}).get("agent") or ("dept-%s" % d)).lower() for d in ELEVEN}
    miss_heads = sorted(h for h in dept_heads if h not in live_low)
    if miss_heads and table is not None: fails.append("3 counts: department heads missing: %s" % ", ".join(miss_heads[:6]))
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
    # 4 idempotent
    if a.pass1 and a.pass2:
        # Z24 B4: two DISTINCT completed passes on identical pins, compared against
        # the same original obligations. A reused file, a pass that is really the
        # baseline, a different pin set or a changed roster/plugin state is named
        # by id and reason -- never a silent "differ".
        try:
            d1, d2 = load(a.pass1), load(a.pass2)
            h1, h2 = (d1.get("hash_set") or {}), (d2.get("hash_set") or {})
            # Live tick-state churn between passes is expected; strip those
            # paths before comparing, or every live box fails idempotent.
            for _h in (h1, h2):
                for _t in list((_h.get("departments") or {}).keys()):
                    _m = _h["departments"][_t]
                    for _rel in list(_m or {}):
                        if is_live_state(_rel): del _m[_rel]
            id1, id2 = d1.get("snapshot_id") or snapshot_id(d1), d2.get("snapshot_id") or snapshot_id(d2)
            pre = []
            if Path(a.pass1).resolve() == Path(a.pass2).resolve():
                pre.append("pass2 is pass1 (same file %s); one completed pass cannot prove idempotence" % a.pass1)
            for nm, d in (("pass1", d1), ("pass2", d2)):
                if d.get("tool") != TOOL or d.get("mode") != "snapshot":
                    pre.append("%s is not a completed ready-check snapshot (%s/%s)" % (nm, d.get("tool"), d.get("mode")))
                if str(d.get("roll_id") or "") and str(before.get("roll_id") or "") and str(d.get("roll_id")) != str(before.get("roll_id")):
                    pre.append("%s belongs to roll %s, not %s" % (nm, d.get("roll_id"), before.get("roll_id")))
                p, bp = d.get("pins"), before.get("pins")
                if isinstance(p, dict) and isinstance(bp, dict) and p != bp:
                    ch = [k for k in sorted(set(p) | set(bp)) if p.get(k) != bp.get(k)]
                    pre.append("%s pins differ from the original baseline (%s)" % (nm, ", ".join(ch)))
            # A pass older than the original baseline, or pass2 older than pass1,
            # is a stale artifact presented as a second pass.
            t0, t1, t2 = before.get("created_at"), d1.get("created_at"), d2.get("created_at")
            if t1 and t0 and str(t1) < str(t0): pre.append("pass1 (%s) predates the original baseline (%s)" % (t1, t0))
            if t1 and t2 and str(t2) < str(t1): pre.append("pass2 (%s) predates pass1 (%s)" % (t2, t1))
            if pre: fails.append("4 idempotent: %s" % "; ".join(pre))
            diffs = []
            for k in ("agents", "departments", "personas"):
                if h1.get(k) != h2.get(k):
                    diffs.append(k)
                    for sub in sorted(set((h1.get(k) or {})) | set((h2.get(k) or {}))):
                        a1, a2 = (h1.get(k) or {}).get(sub), (h2.get(k) or {}).get(sub)
                        if a1 == a2: continue
                        if isinstance(a1, dict) and isinstance(a2, dict):
                            moved = sorted(r for r in set(a1) | set(a2) if a1.get(r) != a2.get(r))
                            reason = "roster" if k == "agents" else ("plugin" if any("plugin" in r.lower() for r in moved) else "files")
                            fails.append("4 idempotent: %s changed in %s%s by %s: %s" % (
                                reason, k, (" (" + sub + ")") if k != "agents" else "",
                                "id " + sub if k == "agents" else "path",
                                ", ".join(moved[:5])))
                        else:
                            reason = "roster" if k == "agents" else "files"
                            fails.append("4 idempotent: %s changed: %s entry %s present in one pass only" % (reason, k, sub))
            if diffs and not any(x.startswith("4 idempotent: ") and "by " in x for x in fails):
                fails.append("4 idempotent: pass1/pass2 differ: %s" % ", ".join(diffs))
            if not pre and not diffs: print("IDEMPOTENT-OK: two distinct completed passes (ids %s, %s) on identical pins" % (id1[:12], id2[:12]))
        except (OSError, ValueError) as e: warns.append("unread: pass snapshots unread (%s)" % type(e).__name__)
    else: warns.append("4 idempotent: pass1/pass2 not supplied (skipped)")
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
    if fails: print("READY-CHECK: NOT READY (%d failures)" % len(fails)); return 1
    print("READY-CHECK: READY"); return 0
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
    v.add_argument("--cc-identity"); v.add_argument("--cc-port"); v.add_argument("--health-journal")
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
        snap = snapshot(root_of(a), a.roll_id, out=out)
        out.write_text(json.dumps(snap, indent=1, sort_keys=True), encoding="utf-8")
        print("%s: snapshot written to %s" % (TOOL, out))
        if snap.get("first_baseline"): print("FIRST-BASELINE=%s" % json.dumps(snap["first_baseline"], sort_keys=True))
        return 0
    if a.mode == "verify": return verify(a)
    p.print_help(); return 2
if __name__ == "__main__": raise SystemExit(main())
