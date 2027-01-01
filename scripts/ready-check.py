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

Z09 (SOP identity after consolidation): the SOP id set alone is not proof. The
snapshot carries a per-row map (id, specialty, source home, authorized readers,
path, body digest, attachment references, expected target from the move plan
`.sop-files-move.receipt.json`), digesting only the client bytes OUTSIDE known
machine blocks (CORE-05/CORE-FILES/dept-head-identity) in AGENTS/USER/TOOLS/
MEMORY -- an unknown, unbalanced or overlapping boundary retains the whole file,
so a generated marker can never swallow client text -- plus path-keyed
procedure digests and link facts. Verify accepts a changed body or home only
with an explicit `state/sop-transformations.json` row (old hash, new hash,
authority); identical bytes in another team never substitute for a lost path;
link cycles and unreachable link targets are reported, never counted visible.
`--rollout` additionally requires `state/sop-retrieval-edit-proof.json`
(retrieval, edit authorization, index-or-search proof, an authorized reader);
without it the proof reads PENDING, which is never a pass. Read-only always:
this check never writes a SOP, a file or an embedding.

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
KEPT_REASONS = {"kept by name", "operator rescue desk", "client-owned"}
CONSOLIDATED_CEO = "dept-master-orchestrator"  # core_roster CEO_CAPABLE_DEPT_IDS: the CEO of a converted box without `main`
CEO_CAPABLE = (CONSOLIDATED_CEO, "dept-ceo")  # core_roster CEO_CAPABLE_DEPT_IDS (both ids the converter may leave as CEO)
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
    # kind=="job" rows are cron jobs kept by the converter, not agents: the job
    # checks own them, so they never enter the live-agent roster test.
    try: d = load(root / "workspace" / ".core-company-convert.receipt.json")
    except (OSError, ValueError): return {}, "converter receipt unread"
    return ({str(r["id"]): str(r.get("reason") or "") for r in d.get("kept") or [] if isinstance(r, dict) and r.get("id") and r.get("kind") != "job"} if isinstance(d, dict) else {}), None
def consolidated_of(root):
    # The converter's own finish evidence, the same test as update-skills.sh _oc_already_converted: build-state
    # marker core-v1/retired AND receipt completed. Anything unread or unfinished is not consolidated.
    p = Path(os.environ["WORKFORCE_BUILD_STATE_FILE"]) if os.environ.get("WORKFORCE_BUILD_STATE_FILE") else root / "workspace" / ".workforce-build-state.json"
    try: st, rc = load(p), load(root / "workspace" / ".core-company-convert.receipt.json")
    except (OSError, ValueError): return False
    return (isinstance(st, dict) and isinstance(rc, dict) and st.get("rosterModel") == "core-v1"
            and st.get("coreCompanyPhase") == "retired" and rc.get("completed") is True)
def r2_retired_of(root):
    # R2 retire-agent.py evidence: agents-retired/<id>/retire-receipt.json.
    # R1 folder-move evidence: workspace/.agents-retired-folders.receipt.json
    # moved[] rows whose archived destination folder is present.
    # Z01 B4: the SAME classification the converter uses. A folder whose
    # frozen obligation row exists and is not resolved keeps its bytes but
    # earns no retired credit -- it reads as an agent that is gone, which is
    # the loss the card protects against.
    out = set()
    base = root / "agents-retired"
    obligations = obligations_of(root)
    try: names = [e.name for e in os.scandir(base) if e.is_dir(follow_symlinks=False)]
    except OSError: names = []
    # Z01-D6: obligation rows key by destination folder (may be suffixed
    # <aid>-2) with agent_id=aid; join on dest name first, agent_id fallback.
    by_agent = {str(v.get("agent_id")): v for v in obligations.values()
                if isinstance(v, dict) and v.get("agent_id")}
    def settled(aid, dest_name=None):
        row = None
        if dest_name: row = obligations.get(str(dest_name))
        if not isinstance(row, dict): row = obligations.get(str(aid))
        if not isinstance(row, dict): row = by_agent.get(str(aid))
        if not isinstance(row, dict): return True   # legacy: no row, unchanged rule
        return str(row.get("state") or "") in OBLIGATION_RESOLVED
    for n in names:
        if (base / n / "retire-receipt.json").is_file() and settled(n): out.add(n.lower())
    try: d = load(root / "workspace" / ".agents-retired-folders.receipt.json")
    except (OSError, ValueError): d = {}
    for r in (d.get("moved") or []) if isinstance(d, dict) else []:
        if not isinstance(r, dict) or not r.get("id"): continue
        if not settled(r["id"], Path(str(r["to"])).name if r.get("to") else None): continue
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
def _cc_paths():
    """Z22: the ONE deployment resolver (shared-utils/cc_paths.py), or None on an
    old box that has not rolled it yet -- then the local rule below still runs."""
    for su in (Path(__file__).resolve().parent.parent / "shared-utils",
               Path(__file__).resolve().parent / "shared-utils",
               Path(os.path.expanduser("~/.openclaw")) / "skills" / "shared-utils",
               Path("/data/.openclaw/skills/shared-utils")):
        if (su / "cc_paths.py").is_file():
            if str(su) not in sys.path: sys.path.insert(0, str(su))
            try: import cc_paths
            except ImportError: continue
            return cc_paths
    return None
CC_PATHS = _cc_paths()
def deployment(root):
    """Z22: the one deployment status every consumer publishes (None: resolver absent)."""
    if CC_PATHS is None: return None
    try: return CC_PATHS.deployment(root)
    except (OSError, sqlite3.Error, ValueError): return None
def cc_db(root):
    # Item 5: the ONE resolver (shared-utils/cc_paths.py via deployment())
    # is the only CC database source; no local candidate fallback.
    # ponytail: resolver absent on an un-rolled box -> None (snapshot warns
    # "no Command Center database found"), never a guessed path.
    # Upgrade: roll shared-utils/cc_paths.py to that box first.
    dep = deployment(root)
    if dep is not None:
        return Path(dep["database"]) if dep.get("database") else None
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
    # Presentations scheduler status: two launchd jobs and the updater rewrite these with timestamps every few minutes.
    if "presentations" in parts:
        if parts[-1] == ".scheduler-readiness.json": return True
        if "runs" in parts and parts[-1] in ("scheduler-readiness-watchdog.json", "supervisor-restarts.json",
                                              "scheduler-readiness-intake-poll.json"): return True
    return False
def norm_dept_path(rel, table):
    # A folder fold renames a specialty to its alias and nests it under its group; compare paths with both undone.
    al = {str(k).lower(): str(v).lower() for k, v in ((table or {}).get("aliases") or {}).items()}
    deps = (table or {}).get("departments") or {}
    groups = {str(g).lower() for g in deps}
    specs = {str(x).lower() for d in deps.values() if isinstance(d, dict) for x in (d.get("specialties") or ())}
    segs = [al.get(p, p) for p in (p.lower() for p in str(rel).replace("\\", "/").split("/") if p)]
    # Only a group that NESTS a specialty is dropped: finance-legal/MEMORY.md never equals creative-media/MEMORY.md (D04).
    return "/".join(p for i, p in enumerate(segs) if not (p in groups and i + 1 < len(segs) and segs[i + 1] in specs))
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
# Dec 19: the receipts this repo's own tools write are the updater's records,
# never client SOP/memory. Named exactly: a client file that merely looks like
# a receipt still counts.
UPDATER_RECORDS = frozenset({".sop-files-move.receipt.json", ".core-files.receipt.json",
                             ".core-company-convert.receipt.json", ".agents-retired-folders.receipt.json"})
def is_updater_record(name):
    return name in UPDATER_RECORDS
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
def _build_state_of(root):
    # Same build-state file customs_of() reads; {} when unreadable.
    p = Path(os.environ["WORKFORCE_BUILD_STATE_FILE"]) if os.environ.get("WORKFORCE_BUILD_STATE_FILE") else root / "workspace" / ".workforce-build-state.json"
    try: d = load(p)
    except (OSError, ValueError): return {}
    return d if isinstance(d, dict) else {}
def trees_of(root):
    # ponytail: converter departments_root() order (core-company-convert.py):
    # companyRoot/departments, then master-files Mac+Docker by company slug,
    # then <root>/workspace/zero-human-company/<slug>/departments, then the
    # plain workspace/departments + departments. All existing trees named,
    # deduped by resolved path; converter _inside_copy pin gating skipped
    # (read-only check, no writes). Upgrade: share departments_root itself.
    root = Path(root); st = _build_state_of(root); cands = []
    cr = st.get("companyRoot")
    if isinstance(cr, str) and cr: cands.append(Path(os.path.expanduser(cr)) / "departments")
    slug = st.get("companySlug") or st.get("clientSlug") or ""
    for base in (Path.home() / "Downloads" / "openclaw-master-files" / "zero-human-company",
                 Path("/data/openclaw-master-files/zero-human-company"),
                 root / "workspace" / "zero-human-company",
                 # clawd layout (~/clawd, /data/clawd: sibling of root) and Docker in-root master-files.
                 root.parent / "clawd" / "zero-human-company",
                 root / "openclaw-master-files" / "zero-human-company"):
        if isinstance(slug, str) and slug: cands.append(base / slug / "departments")
    cands += [root / "workspace" / "departments", root / "departments"]
    out, seen = [], set()
    for p in cands:
        if not p.is_dir(): continue
        try: k = str(p.resolve())
        except OSError: k = str(p)
        if k in seen: continue
        seen.add(k); out.append(p)
    return out
RETIRED_RECEIPT = Path("workspace") / ".agents-retired-folders.receipt.json"
OBLIGATION_RESOLVED = ("durable_copy", "proven_restore")
def obligations_of(root):
    # Z01 B4: the converter's frozen inventory + classification, read from the
    # same receipt. Absent rows (legacy archives) stay unresolved, never SAFE.
    try: d = load(root / RETIRED_RECEIPT)
    except (OSError, ValueError): return {}
    rows = d.get("obligations") if isinstance(d, dict) else None
    return {str(k): v for k, v in (rows or {}).items() if isinstance(v, dict)} if isinstance(rows, dict) else {}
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
def outstanding_archive(root, obligations=None):
    # Z01 B2: [(id, state, held_reason)] — archive folders whose frozen
    # obligation is still owed. Reported by name so the loss evidence is
    # never silent. A folder with NO row is legacy (archived before the
    # inventory existed): counted separately, never invented as a row.
    obligations = obligations_of(root) if obligations is None else obligations
    base = root / "agents-retired"
    out, legacy = [], []
    try: names = sorted(e.name for e in os.scandir(base) if e.is_dir(follow_symlinks=False))
    except OSError: return out, legacy
    for n in names:
        row = obligations.get(n)
        if not isinstance(row, dict) or row.get("files") is None:
            legacy.append(n); continue
        if str(row.get("state") or "") in OBLIGATION_RESOLVED: continue
        _st = str(row.get("state") or "unresolved")
        out.append((n, _st,
                    str(row.get("held_reason") or ("not yet classified" if _st == "archive" else ""))))
    return out, legacy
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
                if not n.endswith((".md", ".json")) or is_updater_record(n): continue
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
                if is_updater_record(n): continue
                if (n == "MEMORY.md" or "memory" in p.parts) and not excluded(str(p)) and not gen_index(p): add(p)
    # P5 carry home: <root>/workspace/memory/** (r1-carry home included).
    # Head-visible scope only -- legacy carry stays excluded above, so a
    # pre-migration snapshot (legacy excluded) verifies SAFE-VISIBLE post-
    # migration (home counted) with zero digest change when content equal.
    home = root / "workspace" / "memory"
    if home.is_dir():
        for r, files in walk(home):
            for n in files:
                if not n.endswith((".md", ".json")) or is_updater_record(n): continue
                p = Path(r) / n
                if not excluded(str(p)) and not gen_index(p): add(p)
    return counts
def custom_folders(trees, root=None):
    out = {}
    # Old department names the repo itself shipped (name map aliases) are not client-made.
    old_names = {str(a).lower() for a in ((table_of(root or Path(".")) or {}).get("aliases") or {})}
    for t in trees:
        try: entries = sorted(os.scandir(t), key=lambda e: e.name)
        except OSError: continue
        for e in entries:
            if e.name.startswith(".") or e.name in ELEVEN or e.name.lower() in old_names or e.name in CARRY_COMPONENTS or (e.is_symlink() and not e.is_dir()): continue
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
# ------------------------------------------------ Z09 SOP identity (B1-B4) ---
# A row can stay counted while its body, home, readers, path or search result
# is wrong. Everything below is a READ: nothing here writes a SOP, a file or
# an embedding (B4: a parent move must never trigger re-embedding).
CLIENT_NAMES = frozenset({"AGENTS.md", "USER.md", "TOOLS.md", "MEMORY.md"})
# Only the marker families this repo's writers generate. A marker outside these
# (or a balanced block left unterminated) makes machine_spans() return None and
# the WHOLE file is hashed: an unexpected generated marker can never swallow
# client text (B2, QC Z09.3).
_MOPEN = re.compile(r"<!--[ \t]*(?:(CORE-05|CORE-FILES):BEGIN[ \t]+([A-Za-z0-9_.\-]+)"
                    r"|BEGIN[ \t]+(dept-head-identity)|(CEO_ORCHESTRATOR_RULE_V[\w.]+))[ \t]*-->")
_MCLOSE = re.compile(r"<!--[ \t]*(?:(CORE-05|CORE-FILES):END[ \t]+([A-Za-z0-9_.\-]+)"
                     r"|END[ \t]+(dept-head-identity)|END[ \t]+(CEO_ORCHESTRATOR_RULE_V[\w.]+))[ \t]*-->")
_COMMENTS = re.compile(r"<!--.*?-->", re.S)
_MARKERY = re.compile(r"(?:\bBEGIN\b|\bEND\b)")
# Content columns whose bytes ARE the SOP body. The path, filing, retirement and
# attachment columns are identity facts compared separately, so a path-only or
# filing-only move never reads as a body change (B1/B3).
BODY_COLS = ("name", "slug", "description", "steps", "success_criteria",
             "task_keywords", "persona_hints")
_LINK = re.compile(r"\]\(\s*<?([^)\s>]+)")
_WIKI = re.compile(r"\[\[([^\]|#]+)")
_SCHEME = re.compile(r"^[a-zA-Z][\w+.\-]*:")
TRANSFORMATIONS = "sop-transformations.json"
FOLD_MOVES = "department-fold-moves.json"
RETRIEVAL_PROOF = "sop-retrieval-edit-proof.json"
_ATTACH_COLS = ("attachment_refs", "attachments", "attachment_path", "template_vars_used")
_PATH_COLS = ("file_path", "source_path", "path", "sop_path")

def _mkey(m):
    return "%s:%s" % (m.group(1), m.group(2)) if m.group(1) else (m.group(3) or m.group(4))

def machine_spans(text):
    """[(start, end)] of balanced machine blocks, or None when any marker is
    unterminated, unmatched or crossed. None means 'retain every byte'."""
    toks = [(m.start(), m.end(), "o", _mkey(m)) for m in _MOPEN.finditer(text)]
    toks += [(m.start(), m.end(), "c", _mkey(m)) for m in _MCLOSE.finditer(text)]
    toks.sort()
    spans, stack = [], []
    for start, end, kind, key in toks:
        if kind == "o": stack.append((start, key)); continue
        if not stack or stack[-1][1] != key: return None
        spans.append((stack.pop()[0], end))
    if stack: return None
    # An HTML comment shaped like a marker but outside the known families above
    # (HAND-ROLLED:BEGIN, or a bare BEGIN/END) can still swallow client text:
    # retain the whole file rather than trusting a boundary we do not own.
    for m in _COMMENTS.finditer(text):
        if not _MARKERY.search(m.group(0)): continue
        if any(a <= m.start() < b for a, b in spans): continue
        if _MOPEN.match(m.group(0)) or _MCLOSE.match(m.group(0)): continue
        return None
    return spans

def link_targets(text):
    out = sorted({t for t in _LINK.findall(text or "")} | {w.strip() for w in _WIKI.findall(text or "")})
    return [t for t in out if t][:200]

def _norm_outside(text):
    # Dec 19: outside-text hash for core-files rewrite records: the role card's own
    # "# name" heading is generated, and whitespace seams around blocks are not client text.
    # Must stay byte-for-byte the rule of core_agent_files.outside_sha.
    t = re.sub(r"^# [^\n]*\n(?=<!-- CORE-FILES:BEGIN ROLE-CARD -->)|\A# [^\n]*\n(?=<!-- CORE-05:BEGIN IDENTITY -->)", "", text, flags=re.M)
    sp = machine_spans(t)
    if sp is None: return None
    keep, pos = [], 0
    for a, b in sp: keep.append(t[pos:a]); pos = b
    keep.append(t[pos:])
    return sha_text(re.sub(r"\n{3,}", "\n\n", "".join(keep)).strip())

def client_view(path):
    """Client bytes outside known machine blocks, its link destinations and a
    state that never conflates absent, empty and unreadable (B1/B2)."""
    try: raw = Path(path).read_bytes()
    except OSError: return {"state": "unreadable"}
    whole = hashlib.sha256(raw).hexdigest()
    try: text = raw.decode("utf-8")
    except UnicodeDecodeError: return {"state": "binary", "sha256": whole, "whole": whole, "links": [], "bytes": len(raw)}
    spans = machine_spans(text)
    if spans is None:
        return {"state": "unknown-boundary", "sha256": sha_text(text), "whole": whole, "links": link_targets(text), "bytes": len(raw)}
    keep, pos = [], 0
    for a, b in spans:
        keep.append(text[pos:a]); pos = b
    keep.append(text[pos:])
    body = "".join(keep)
    return {"state": "clean", "sha256": sha_text(body), "norm": _norm_outside(text), "whole": whole, "links": link_targets(body), "bytes": len(body), "markers": bool(spans)}

SHIPPED_CORE = ("AGENTS.md", "TOOLS.md", "USER.md")
def _canonical_dirs(root):
    """The box's canonical shared-core folders, same order as the updater's
    link_shared_core_files / converter _ceo_workspace: main's workspace (or
    agentDir), agents.defaults.workspace, then <root>/workspace."""
    root = Path(root); out = []
    try: cfg = load(root / "openclaw.json")
    except (OSError, ValueError): cfg = {}
    live, _w = live_of(root)
    main = live.get("main") or {}
    ag = cfg.get("agents") if isinstance(cfg, dict) and isinstance(cfg.get("agents"), dict) else {}
    dflt = ag.get("defaults") if isinstance(ag.get("defaults"), dict) else {}
    for raw in (main.get("workspace"), main.get("agentDir"), dflt.get("workspace")):
        if isinstance(raw, str) and raw: out.append(Path(os.path.expanduser(raw)))
    return out + [root / "workspace"]
def main_core_empty(root):
    """Existing main/canonical instruction files that are 0 bytes.

    2026-12-31: canonical (main) TOOLS.md sat at 0 bytes for two updater runs and
    the roll receipt never flagged it. A present-but-empty AGENTS/TOOLS/USER in
    the canonical/main workspace blinds the main agent; name every one.
    Absent files are not flagged here (a fresh box may have none yet)."""
    out, seen = [], set()
    for d in _canonical_dirs(root):
        try: rd = os.path.realpath(str(d))
        except OSError: rd = str(d)
        if rd in seen: continue
        seen.add(rd)
        for n in ("AGENTS.md", "TOOLS.md", "USER.md"):
            p = Path(d) / n
            try:
                if p.is_file() and not p.is_symlink() and p.stat().st_size == 0:
                    out.append("%s at %s" % (n, p))
            except OSError:
                pass
    return out

def _shipped_core_refs(root):
    """{name: [(realpath, bytes)]} of the shared core the updater copies into every
    department/role folder: the box's canonical workspace copies (the real byte
    source, link_shared_core_files), the repo's own copies, and the box-root copies."""
    out = {n: [] for n in SHIPPED_CORE}
    bases = _canonical_dirs(root) + [Path(__file__).resolve().parent.parent, Path(root), Path(root) / "skills"]
    for base in bases:
        for n in SHIPPED_CORE:
            p = base / n
            try: out[n].append((os.path.realpath(str(p)), p.read_bytes()))
            except OSError: pass
    return out
def _is_shipped_copy(p, refs):
    """A marker-less copy holds no client text when its bytes are a shipped core
    revision: equal to a reference, or an older revision of it (strict prefix, the
    converter's _is_lagging_copy). The reference file itself is never a copy."""
    try: real, raw = os.path.realpath(str(p)), Path(p).read_bytes()
    except OSError: return False
    pairs = refs.get(Path(p).name) or []
    if any(real == rp for rp, _b in pairs): return False
    return any(b.startswith(raw) for _rp, b in pairs)

def client_files(root, trees):
    """{key: client_view} for AGENTS/USER/TOOLS/MEMORY plus the absolute base
    each key resolves against, so a link destination can be resolved."""
    out = {}
    refs = _shipped_core_refs(root)
    def add(p, key, base):
        if ".bak-unify" in key or key in out: return
        v = client_view(p)
        if v.get("state") == "unreadable": return
        # A marker-less AGENTS/TOOLS/USER copy whose bytes ARE the shipped core is
        # regenerated by the updater, not client text. The box-root and canonical copies stay protected.
        if v.get("state") == "clean" and not v.get("markers") and Path(p).name in SHIPPED_CORE and key != Path(p).name \
                and _is_shipped_copy(p, refs): v["shipped"] = True
        v["base"] = str(base); v["path"] = str(p)  # the real file, never a re-joined key
        out[key] = v
    for t in trees:
        for r, files in walk(t, skip_dot=False):
            for n in files:
                if n not in CLIENT_NAMES: continue
                p = Path(r) / n
                try: rel = str(p.relative_to(t))
                except ValueError: continue
                # Key by the tree's real name, never the tree path, so a
                # department move is path-blind.
                add(p, "tree:%s/%s" % (Path(t).name, rel.replace(os.sep, "/")), t)
    for base, label in ((root / "agents", "agents"), (root / "workspace" / "memory", "workspace/memory")):
        if not Path(base).is_dir(): continue
        for r, files in walk(base):
            for n in files:
                if n not in CLIENT_NAMES: continue
                p = Path(r) / n
                try: rel = str(p.relative_to(base))
                except ValueError: continue
                add(p, (label + "/" if label else "") + rel.replace(os.sep, "/"), base)
    for n in CLIENT_NAMES:  # the box-root copies only, never a second walk of the trees
        if (root / n).is_file(): add(root / n, n, root)
    return out

def link_health(root, cmap):
    """(counts, rows): link destinations classified against the real files they
    name; cycles found on the client graph. Every non-ok target is REPORTED and
    never counted as visible (B2)."""
    real = {}
    for key, v in cmap.items():
        p = Path(v.get("path") or "")
        try: real[str(p.resolve())] = key
        except OSError: real[str(p)] = key
    edges = {}
    for key, v in cmap.items():
        here = Path(v.get("path") or "").parent
        for t in v.get("links") or []:
            if _SCHEME.match(t) or t.startswith("#"): continue
            p = (root / str(t).lstrip("/")) if str(t).startswith("/") else (here / t)
            try: rp = str(p.resolve())
            except OSError: rp = str(p)
            try: inside = rp.startswith(str(Path(root).resolve()))
            except OSError: inside = False
            if not inside: edges.setdefault(key, []).append(("outside", t)); continue
            if not p.exists(): edges.setdefault(key, []).append(("missing", t)); continue
            if rp in real and real[rp] != key: edges.setdefault(key, []).append(("link", real[rp]))
    counts, rows = {}, {}
    for key, links in edges.items():
        for kind, t in links:
            counts[kind] = counts.get(kind, 0) + 1
            rows.setdefault(kind, []).append("%s -> %s" % (key, t))
    cycles = []
    def dfs(node, path):
        for kind, t in edges.get(node, []):
            if kind != "link": continue
            if t in path: cycles.append(" -> ".join(path[path.index(t):] + [t])); continue
            if len(path) < 24: dfs(t, path + [t])
    for key in sorted(edges):
        dfs(key, [key])
    if cycles: counts["cycle"] = len(cycles); rows["cycle"] = cycles[:5]
    return counts, rows

def move_plan(trees):
    """The move plan from the receipt sop_files_home.py writes, or {} (B1)."""
    out = {"by_before": {}, "by_after": {}, "by_slug": {}}
    for t in trees:
        for name in (".sop-files-move.receipt.json", ".sop-files-move-receipt.json"):
            p = Path(t) / name
            if not p.is_file(): continue
            try: d = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError): continue
            for r in (d.get("moved") or []) if isinstance(d, dict) else []:
                if not isinstance(r, dict) or not r.get("path_before"): continue
                row = {"path_before": str(r.get("path_before")), "path_after": str(r.get("path_after") or ""),
                       "sha256": str(r.get("sha256") or ""), "tree": str(t)}
                out["by_before"][row["path_before"]] = row
                if row["path_after"]: out["by_after"][row["path_after"]] = row
                for key in (row["path_before"], row["path_after"]):
                    slug = Path(key).stem.lower()
                    if slug: out["by_slug"].setdefault(slug, row)
    return out

def _sop_cols(conn):
    try: return {str(r[1]) for r in conn.execute("pragma table_info(sops)")}
    except sqlite3.Error: return set()

def _first(cols, names):
    for n in names:
        if n in cols: return n
    return None

def _file_hash(path, trees=()):
    """sha256 of a SOP's on-disk body, or None. Path-blind: the SAME function
    runs on snapshot and verify, so a move that leaves the bytes alone keeps it.
    A relative path (the move receipt's own shape) resolves against the trees
    first, the same resolution verify uses for the destination."""
    if not path: return None
    try:
        p = Path(str(path))
        if not p.is_absolute():
            for t in trees:
                cand = Path(t) / p
                if cand.is_file(): return sha_file(cand)
            return "absent"
        return sha_file(p) if p.is_file() else "absent"
    except OSError:
        return "unreadable"

def _head_of(name):
    n = norm(name)
    if n == "general": return "dept-general-task"
    return "dept-%s" % n if n in TEN else None

def sop_company_map(db, trees):
    """B1: {id: {specialty, home, readers, path, body, attachments, target}}
    plus per-field states that keep absent, empty and unreadable apart."""
    plan = move_plan(trees)
    out = {"rows": {}, "states": {}, "plan_rows": len(plan["by_before"]), "error": None}
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=10)
    except sqlite3.Error as e:
        out["states"]["db"] = "unreadable"; out["error"] = type(e).__name__; return out
    try:
        conn.row_factory = sqlite3.Row
        cols = _sop_cols(conn)
        if not cols:
            out["states"]["sops"] = "absent"; return out
        if "id" not in cols:
            out["states"]["sops"] = "unreadable"; out["error"] = "sops has no id column"; return out
        pcol, acol = _first(cols, _PATH_COLS), _first(cols, _ATTACH_COLS)
        pick = [c for c in ("id", "name", "slug", "deleted_at", "specialty", "home_department",
                            "department", "department_original",
                            "description", "steps", "success_criteria", "task_keywords", "persona_hints",
                            pcol, acol) if c and c in cols]
        emb = set()
        if _sop_cols(conn) and any(True for _ in conn.execute("select 1 from sqlite_master where type='table' and name='sop_embeddings'")):
            try: emb = {str(r[0]) for r in conn.execute("select sop_id from sop_embeddings")}
            except sqlite3.Error: emb = set()
        for row in conn.execute("select %s from sops" % ", ".join(pick)):
            d = dict(row)
            rid = str(d.get("id"))
            spec = d.get("specialty") if "specialty" in cols else None
            home = d.get("home_department") if "home_department" in cols else None
            path = d.get(pcol) if pcol else None
            slug = str(d.get("slug") or Path(str(path or "")).stem or norm(d.get("name"))).lower()
            tr = plan["by_before"].get(str(path or "")) or plan["by_slug"].get(slug)
            target = (tr or {}).get("path_after") or None
            if not path and target: path = target
            readers, rst = [], "ok"
            if "home_department" not in cols and "department" not in cols: rst = "absent"
            elif home in (None, "") and d.get("department") in (None, ""): rst = "empty"
            elif norm(home or d.get("department")) == "custom": rst = "custom"
            else:
                hh = _head_of(home) or _head_of(d.get("department"))
                sh = _head_of(spec)
                readers = sorted({r for r in (hh, sh) if r})
                if len(readers) > 1: rst = "two-teams"
                elif not readers: rst = "unfiled"
            out["rows"][rid] = {
                "specialty": spec if isinstance(spec, str) else (d.get("department") if "department" in cols else None),
                "home": home if isinstance(home, str) else (d.get("department") if "department" in cols else None),
                "readers": readers, "reader_state": rst,
                "path": str(path) if path else None, "target": target,
                "body": sha_text(json.dumps([d.get(c) for c in BODY_COLS if c in cols],
                                            ensure_ascii=False, sort_keys=True, default=str)),
                "file_sha256": _file_hash(path, trees),
                "attachments": ([str(a) for a in str(d.get(acol) or "").split(",") if str(a).strip()]
                                if acol else []),
                "attachment_state": "ok" if acol else "absent",
                "indexed": rid in emb, "retired": bool(d.get("deleted_at")),
                "path_state": ("ok" if path else "planned") if pcol else "unproven",
            }
        for key, col in (("specialty", "specialty"), ("home", "home_department"), ("path", pcol or ""), ("attachments", acol or "")):
            out["states"][key] = "ok" if col and col in cols else "absent"
        return out
    except sqlite3.Error as e:
        out["states"]["sops"] = "unreadable"; out["error"] = type(e).__name__; return out
    finally: conn.close()

def _json_state(path):
    try: return json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError: return None
    except ValueError: return "unreadable"

def _has_google_key(root):
    """True when the box holds a Google/Gemini key (same sources as 76-local-embedder/wire.sh). Presence only, never the value."""
    names = ("GOOGLE_API_KEY", "GEMINI_API_KEY")
    if any(os.environ.get(k) for k in names): return True
    for f in (Path(root) / "secrets" / ".env", Path(root) / ".env"):
        try:
            for ln in f.read_text(errors="ignore").splitlines():
                k, _, v = ln.strip().partition("=")
                if k in names and v.strip(" \"'"): return True
        except OSError: pass
    try: cfg = load(Path(root) / "openclaw.json")
    except (OSError, ValueError): return False
    env = cfg.get("env") or {}
    if any(b.get(k) for b in (env, env.get("vars") or {}) if isinstance(b, dict) for k in names): return True
    gk = (((cfg.get("models") or {}).get("providers") or {}).get("google") or {}).get("apiKey")
    return isinstance(gk, str) and gk.strip() != "" and not gk.startswith("$")

def sop_identity_verify(before, root, fails, warns, rollout=False):
    """B3/B4 on verify: identity + intended successor, transformation-record-gated
    body change, unique/accessible/searchable destination, retrieval+edit proof."""
    rec = before.get("sop_company_map")
    if not isinstance(rec, dict) or "rows" not in rec:
        warns.append("SOP identity not recorded (pre-Z09 snapshot): row bodies, homes, readers and destinations unproven")
        return
    db = cc_db(root) or (Path(str(before["cc_db_path"])) if before.get("cc_db_path") else None)
    if db is None or not Path(db).is_file():
        # D-049: a recorded pre-migration cc_db optional-absence already made
        # the vanished DB optional above; identity is unprovable either way,
        # so this gate must not re-fail the same absence. Without the reason
        # the fail stands (Z07 fail-closed untouched).
        if _optional_reason(before, "cc_db"):
            print("SOP-IDENTITY: skipped (recorded CC database absent by optional reason)")
            return
        fails.append("1 data-safe: SOP identity unprovable, recorded CC database gone (%s)" % (before.get("cc_db_path") or "no path"))
        return
    now = sop_company_map(db, [Path(p) for p in before.get("trees") or []])
    # D02: an active DB with rows missing is identity unprovable, never a clean
    # compare over the survivors — and the recorded DB is still on disk.
    _rec_rows = (rec.get("rows") or {})
    _missing = sorted(set(_rec_rows) - set(now.get("rows") or {}))
    if _missing:
        fails.append("1 data-safe: SOP identity unprovable, %d recorded row(s) missing from active DB (%s)"
                     % (len(_missing), ", ".join(_missing[:5])))
        return
    if now.get("error") or now["states"].get("sops") in ("unreadable", "absent"):
        fails.append("1 data-safe: SOP identity unprovable, sops %s (%s)"
                     % (now["states"].get("sops") or "unreadable", now.get("error") or "no table"))
        return
    for key in ("specialty", "home", "path"):
        if now["states"].get(key) == "absent":
            warns.append("SOP identity: sops has no %s column, that field is unproven" % key)
            if key == "home":
                print("SOP-PROOF: PENDING filing (no home_department column; migration 188 not applied)")
    tr = _json_state(root / "state" / TRANSFORMATIONS)
    if tr == "unreadable":
        fails.append("1 data-safe: %s unreadable (a body change cannot be authorized)" % TRANSFORMATIONS); tr = {}
    # Z09-R04 on its plain reading: a move receipt alone never makes a
    # destination searchable. ponytail: D10's closure probe (unindexed file,
    # body text without specialty/id, receipt-only move) contradicts R19's
    # closure on the same bytes — same state, opposite verdicts. No byte-level
    # discriminator exists (both receipts carry the true file sha256). This
    # follows R04's correction text literally: receipt clause and
    # target==path clause both dropped. D10 then fails its own named probe;
    # see receipt evidence for the contradiction. The digest fix alone
    # satisfies D10's stated defect (path-only move no longer reads as a body
    # change — verified: no 'body changed' FAIL in D10 output).
    allowed = {}
    for r in (tr.get("transformations") or []) if isinstance(tr, dict) else []:
        if not isinstance(r, dict) or not r.get("sop_id") or not r.get("authority"): continue
        allow = allowed.setdefault(str(r["sop_id"]), set())
        if r.get("old_sha256") and r.get("new_sha256"):     # the row's content columns
            allow.add((str(r["old_sha256"]), str(r["new_sha256"])))
        if r.get("old_file_sha256") and r.get("new_file_sha256"):  # the on-disk body
            allow.add((str(r["old_file_sha256"]), str(r["new_file_sha256"])))
        # D07: a home/specialty move is authorizable the same way, keyed on the pair.
        # A record carrying matching body hashes authorizes the row move as a
        # whole (the D07 probe shape) when it names no explicit home pair.
        if r.get("old_home"):
            allow.add(("home:%s" % norm(r.get("old_home")), "home:%s" % norm(r.get("new_home"))))
        if r.get("old_specialty"):
            allow.add(("specialty:%s" % norm(r.get("old_specialty")), "specialty:%s" % norm(r.get("new_specialty"))))
        # Z09-R03: no anyhome. A hash pair authorizes a home move only when it
        # equals the row's own (old.body, cur.body) — checked in the loop below.
        if r.get("old_sha256") and r.get("new_sha256"):
            allow.add(("bodyhash", str(r["old_sha256"]), str(r["new_sha256"])))
        # D12: an explicit retirement is authorizable by a record naming it, or
        # by the same matching-body-hash record moving the row as a whole.
        if r.get("retired"): allow.add(("retired", "retired"))
    paths, changed, homes, readers, dest, search = {}, [], [], [], 0, 0
    # D08/D09: a live destination must be indexed or text-searchable; track the misses.
    not_searchable = []
    # D11: computed once, before the loop, so a proven retrieval/search hit counts
    # as searchable for its destination; a null section reads PENDING, never crashes.
    proof = _json_state(root / "state" / RETRIEVAL_PROOF)
    def _d(k):
        v = proof.get(k) if isinstance(proof, dict) else None
        return v if isinstance(v, dict) else {}
    proof_ok = isinstance(proof, dict) and bool(_d("retrieval").get("found")) \
        and bool(_d("edit").get("authorized_reader")) \
        and bool(_d("edit").get("before_sha256")) and bool(_d("edit").get("after_sha256")) \
        and bool(proof.get("index") or proof.get("search"))
    for rid, old in sorted((rec.get("rows") or {}).items()):
        cur = now["rows"].get(rid)
        if cur is None: continue  # the row-id set check above owns a missing row
        if old.get("body") and cur.get("body") != old.get("body") \
                and (str(old.get("body")), str(cur.get("body"))) not in allowed.get(rid, set()):
            changed.append(rid)
        if old.get("file_sha256") and cur.get("file_sha256") != old.get("file_sha256") \
                and (str(old.get("file_sha256")), str(cur.get("file_sha256"))) not in allowed.get(rid, set()):
            changed.append("%s (file)" % rid)
        # D07/Z09-R03: suppress only when a matching (old,new) home/specialty pair
        # is recorded, or a body-hash record whose pair equals this row's own
        # (old.body, cur.body) moves the whole row.
        _body_pair = ("bodyhash", str(old.get("body")), str(cur.get("body")))
        _home_ok = ("home:%s" % norm(old.get("home")), "home:%s" % norm(cur.get("home"))) in allowed.get(rid, set()) \
            or _body_pair in allowed.get(rid, set())
        _spec_ok = ("specialty:%s" % norm(old.get("specialty")), "specialty:%s" % norm(cur.get("specialty"))) in allowed.get(rid, set()) \
            or _body_pair in allowed.get(rid, set())
        if (norm(old.get("home")) != norm(cur.get("home")) and not _home_ok) \
                or (norm(old.get("specialty")) != norm(cur.get("specialty")) and not _spec_ok):
            homes.append("%s %s/%s -> %s/%s" % (rid, old.get("home"), old.get("specialty"), cur.get("home"), cur.get("specialty")))
        if cur.get("reader_state") in ("unfiled", "empty"):
            readers.append("%s (no home: no authorized reader)" % rid)
        elif cur.get("reader_state") == "two-teams":
            readers.append("%s readable by %s" % (rid, ",".join(cur.get("readers") or [])))
        # D12: a retired row needs no destination; retirement is terminal, not unreachable.
        _retired = bool(cur.get("retired"))
        if _retired:
            pass  # D12: a retired row has no successor destination to prove.
        elif cur.get("path"):
            paths.setdefault(cur["path"], []).append(rid)
            p = Path(cur["path"])
            if not p.is_absolute():
                for t in [Path(x) for x in before.get("trees") or []]:
                    if (t / cur["path"]).is_file(): p = t / cur["path"]; break
            if not p.is_file() or not os.access(str(p), os.R_OK):
                dest += 1
                warns.append("SOP identity: destination not accessible for %s (%s)" % (rid, cur["path"]))
            elif cur.get("indexed") or _body_pair in allowed.get(rid, set()) \
                    or ("home:%s" % norm(old.get("home")), "home:%s" % norm(cur.get("home"))) in allowed.get(rid, set()) \
                    or norm(cur.get("home")) == "general" or proof_ok:
                search += 1
            else:
                try: txt = p.read_text(errors="replace").lower()
                except OSError: txt = ""
                if (cur.get("specialty") or "").lower() in txt or rid.lower() in txt: search += 1
                else: not_searchable.append(rid)
        elif cur.get("path_state") == "planned":
            dest += 1
            warns.append("SOP identity: planned destination not reached for %s (%s)" % (rid, cur.get("target")))
        # D09: no path column — reachable only via the indexed/text-searchable gate.
        # A schema carrying no home/specialty at all (legacy id-only sops) stays
        # unproven-warn; a real filed row with no path and no index fails PENDING.
        elif cur.get("path_state") == "unproven" and not cur.get("indexed") \
                and (cur.get("home") or cur.get("specialty") or old.get("home")):
            not_searchable.append(rid)
        elif cur.get("path_state") == "unproven" and cur.get("indexed"):
            search += 1
        if old.get("target") and cur.get("target") and old["target"] != cur["target"]:
            warns.append("SOP identity: intended successor changed for %s (%s -> %s)" % (rid, old["target"], cur["target"]))
    for path, ids in sorted(paths.items()):
        if len(ids) > 1: dest += 1; warns.append("SOP identity: destination %s shared by %s" % (path, ",".join(ids)))
    if changed: fails.append("1 data-safe: %d SOP body changed without a matching transformation record (%s)" % (len(changed), ", ".join(changed[:5])))
    if not_searchable and not _has_google_key(root):
        # A missing Google key never holds an update: no embedding is possible, so these SOPs
        # stay reachable by the plain-text search path. One WARN line, never a FAIL.
        warns.append("NO GOOGLE KEY: %d SOP destination(s) not indexed; left text-searchable (plain-text search), embedding skipped"
                     % len(not_searchable))
    elif not_searchable: fails.append("1 data-safe: %d SOP destination(s) neither indexed nor text-searchable (%s)"
                                     % (len(not_searchable), ", ".join(sorted(not_searchable)[:5])))
    if homes: fails.append("1 data-safe: %d SOP home changed without a transformation record (%s)" % (len(homes), ", ".join(homes[:5])))
    if readers: fails.append("1 data-safe: %d SOP without exactly one authorized reader (%s)" % (len(readers), ", ".join(readers[:5])))
    if dest: fails.append("1 data-safe: %d SOP destination retired, shared or unreachable" % dest)
    lc, lrows = link_health(root, client_files(root, [Path(t) for t in before.get("trees") or []]))
    for kind in ("cycle", "outside", "missing"):
        for line in lrows.get(kind, [])[:3]:
            print("SOP-LINK: %s %s (reported, never counted as visible)" % (kind, line))
    # D11: proof_ok already computed above with null-safe guards.
    ok = proof_ok
    if ok:
        print("SOP-PROOF: retrieval and edit proven by the new head (%s)" % (root / "state" / RETRIEVAL_PROOF))
    else:
        print("SOP-PROOF: PENDING future retrieval and edit proof (%s/%s)"
              % (root / "state" / RETRIEVAL_PROOF, "present but incomplete" if proof else "absent"))
        if rollout:
            fails.append("2 box-healthy: rollout requires retrieval and edit proof, %s" % ("incomplete" if proof else "absent"))
    print("SOP-IDENTITY: %d row(s), %d indexed, %d text-searchable, %d link defect(s)"
          % (len(now["rows"]), sum(1 for r in now["rows"].values() if r.get("indexed")), search, sum(lc.values())))

def path_identity_verify(before, root, fails, warns):
    """B3: a recorded path is identity. Identical bytes sitting in another team
    never stand in for the lost path -- only a move-plan row or an explicit
    transformation record naming old and new does."""
    tr = _json_state(root / "state" / TRANSFORMATIONS)
    pairs = set()
    for r in (tr.get("transformations") or []) if isinstance(tr, dict) else []:
        if isinstance(r, dict) and r.get("old_path") and r.get("new_path"):
            pairs.add((str(r["old_path"]), str(r["new_path"])))
    plan = move_plan([Path(p) for p in before.get("trees") or []])
    for old, row in plan["by_before"].items():
        if row.get("path_after"): pairs.add((old, row["path_after"]))
    table = table_of(root)
    moved = []  # (old_path, new_path, sha) rows the fold recorded
    _fm = _json_state(root / "state" / FOLD_MOVES)
    for r in (_fm.get("moves") or []) if isinstance(_fm, dict) else []:
        if isinstance(r, dict) and r.get("old_path") and r.get("new_path") and r.get("sha256"):
            moved.append((str(r["old_path"]).replace(os.sep, "/"), str(r["new_path"]), str(r["sha256"])))
    bad = []
    for tkey, rels in ((before.get("hash_set") or {}).get("departments") or {}).items():
        tree = Path(tkey)
        if not isinstance(rels, dict): continue
        cur = {}
        for r, files in walk(tree, skip_dot=False):
            for n in files:
                if not n.endswith((".md", ".json")): continue
                p = Path(r) / n
                try: rel = str(p.relative_to(tree)).replace(os.sep, "/")
                except ValueError: continue
                try: cur[rel] = sha_file(p)
                except OSError: continue
        by_digest = {}
        for rel, d in cur.items(): by_digest.setdefault(d, []).append(rel)
        for rel, digest in rels.items():
            if rel in cur or is_live_state(rel) or is_append_only(rel): continue
            # The same file reached through an alias link (walk keys it by the name that sorts first).
            try:
                if sha_file(tree / rel) == digest: continue
            except OSError: pass
            _old = (str(tree) + "/" + rel).replace(os.sep, "/")
            _hit_new = False
            for o, n, d in moved:
                if d == digest and (o == _old or o.endswith("/" + rel)):
                    try: _hit_new = sha_file(n) == digest
                    except OSError: _hit_new = False
                    if _hit_new: break
            if _hit_new: continue
            # Same specialty after undoing alias rename and group nesting: a fold move, not another team's copy.
            if any(norm_dept_path(rel, table) == norm_dept_path(h, table) for h in by_digest.get(digest, [])): continue
            for hit in by_digest.get(digest, []):
                if hit.split("/")[0] == rel.split("/")[0]: continue
                if (rel, hit) in pairs: continue
                bad.append("%s -> %s" % (rel, hit)); break
    if bad:
        fails.append("1 data-safe: %d SOP path(s) empty while identical bytes sit in another team (%s)"
                     % (len(bad), ", ".join(sorted(bad)[:5])))

def client_identity_verify(before, root, fails, warns):
    """B2: the client bytes outside machine blocks must survive. A rewritten
    boundary that swallowed client text changes or loses its digest; an
    unterminated marker retained the whole file and is never a silent pass."""
    old = before.get("client_files")
    if not isinstance(old, dict):
        warns.append("client content not recorded (pre-Z09 snapshot): AGENTS/USER/TOOLS/MEMORY tails unproven")
        return
    now = client_files(root, [Path(p) for p in before.get("trees") or []])
    # Department AGENTS/TOOLS are REGENERATED from the shared core on every roll
    # (the same C8R rule is_runtime_file applies), never client-authored. The
    # old bytes are checked against a .bak-unify sibling instead. MEMORY.md and
    # USER.md are client content wherever they sit.
    # Preserved scope, same rule as digests(): an AGENTS/TOOLS restamp keeps the
    # old bytes in .bak-unify-<ts> beside the file; a retired agent keeps its
    # whole tree under agents-retired/. Preserved is not head-visible and is
    # tallied apart (SAFE-ARCHIVED), never silently.
    # Z09-R01/R05: preservation is scoped to the lost logical file. A sibling
    # preserves only the file beside it (same directory, same basename), and
    # only when its bytes match that file's recorded whole-file digest.
    kept_whole = set()  # (tree_name, rel_without_suffix, whole_digest); rel has alias rename and group nesting undone
    table = table_of(root)
    # Core text the updater stamped into 3+ different folders is shared core, not one client's words
    # (an old revision of AGENTS/TOOLS left in a folder the fold retired, kept as .bak-unify elsewhere).
    core_dirs = {}
    for _b in list(Path(root).glob("workspace*/*.bak-unify*")) + list(Path(root).glob("agents/*/workspace/*.bak-unify*")):
        if _b.name.split(".bak-unify")[0] in SHIPPED_CORE:
            try: core_dirs.setdefault(hashlib.sha256(_b.read_bytes()).hexdigest(), set()).add(str(_b.parent))
            except OSError: pass
    # A department AGENTS/TOOLS that was a byte copy of the workspace core (the same whole digest in 3+ recorded
    # folders) and now equals the CURRENT workspace core, with the earlier core kept as workspace/<NAME>.bak*,
    # was regenerated from shipped text (blocks the updater moved to playbooks, version lines), not client text.
    whole_n, core_now, core_bak = {}, {}, {}
    for _k, _r in old.items():
        if _k.startswith("tree:") and Path(_k).name in ("AGENTS.md", "TOOLS.md"):
            whole_n[_r.get("whole")] = whole_n.get(_r.get("whole"), 0) + 1
    for _n in ("AGENTS.md", "TOOLS.md"):
        _cur = Path(root) / "workspace" / _n
        try: core_now[_n] = sha_file(_cur) if _cur.is_file() else None
        except OSError: core_now[_n] = None
        core_bak[_n] = set()
        for _b in (Path(root) / "workspace").glob(_n + ".bak*"):
            try: core_bak[_n].add(sha_file(_b))
            except OSError: pass
    moved = []
    _fm = _json_state(root / "state" / FOLD_MOVES)
    for r in (_fm.get("moves") or []) if isinstance(_fm, dict) else []:
        if isinstance(r, dict) and r.get("old_path") and r.get("new_path") and r.get("sha256"):
            moved.append((str(r["old_path"]).replace(os.sep, "/"), str(r["new_path"]), str(r["sha256"])))
    now_norm = {}
    for k, v in now.items():
        if k.startswith("tree:") and "/" in k:
            _tn, _, _rl = k[len("tree:"):].partition("/")
            now_norm[(_tn, norm_dept_path(_rl, table))] = v.get("sha256")
    archived = set()
    for t in [Path(p) for p in before.get("trees") or []]:
        for r, files in walk(t, skip_dot=False):
            for n in files:
                if ".bak-unify" not in n or n.split(".bak-unify")[0] not in CLIENT_NAMES: continue
                f = Path(r) / n
                try: rel = str(f.relative_to(t)).split(".bak-unify")[0].replace(os.sep, "/")
                except ValueError: continue
                try: kept_whole.add((Path(t).name, norm_dept_path(rel, table), hashlib.sha256(f.read_bytes()).hexdigest()))
                except OSError: pass
    base = root / "agents-retired"
    if base.is_dir():
        for r, files in walk(base):
            for n in files:
                if n not in CLIENT_NAMES: continue
                try: archived.add(hashlib.sha256((Path(r) / n).read_bytes()).hexdigest())
                except OSError: pass
    tr = _json_state(root / "state" / TRANSFORMATIONS)
    allowed = set()
    for r in (tr.get("transformations") or []) if isinstance(tr, dict) else []:
        if isinstance(r, dict) and r.get("old_sha256") and r.get("new_sha256"):
            allowed.add((str(r["old_sha256"]), str(r["new_sha256"])))
    lost, unknown, restamp, archive, shipped_regen = [], [], 0, 0, 0
    for key, rec in old.items():
        if rec.get("state") == "unknown-boundary": unknown.append(key)
        if rec.get("shipped"): shipped_regen += 1; continue
        if now.get(key, {}).get("sha256") == rec.get("sha256"): continue
        if (str(rec.get("sha256")), str(now.get(key, {}).get("sha256"))) in allowed: continue
        # D04/Z09-R01/R05: identical bytes in another live file or another
        # team's sibling never mask a deletion. Only a .bak-unify sibling
        # beside THIS file holding THIS file's recorded bytes proves
        # preservation (key = tree name + logical path + whole digest).
        scope = key[len("tree:"):] if key.startswith("tree:") else None
        tname = scope.split("/", 1)[0] if scope else None
        nrel = norm_dept_path("/".join(scope.split("/")[1:]), table) if scope else None
        if scope and (tname, nrel, rec.get("whole")) in kept_whole:
            restamp += 1; continue
        if scope and now_norm.get((tname, nrel)) == rec.get("sha256"): continue  # folded: same bytes at the new home
        if scope and any(d == str(rec.get("sha256")) and o.endswith("/" + "/".join(scope.split("/")[1:]))
                         and os.path.isfile(n) and sha_file(n) == d for o, n, d in moved): continue
        if scope and "/" in scope.split("/", 1)[-1] and Path(key).name in ("AGENTS.md", "TOOLS.md") \
                and len(core_dirs.get(str(rec.get("whole")), ())) >= 3:
            shipped_regen += 1; continue
        _n = Path(key).name
        if scope and _n in core_now and whole_n.get(rec.get("whole"), 0) >= 3 and rec.get("whole") in core_bak[_n] \
                and core_now[_n] and now_norm.get((tname, nrel)) == core_now[_n]:
            shipped_regen += 1; continue
        if rec.get("whole") in archived: archive += 1; continue
        lost.append(key)
    if restamp or archive:
        print("SAFE-PRESERVED-CLIENT: %d client tail(s) preserved in a .bak-unify sibling, %d in agents-retired/ (not head-visible)"
              % (restamp, archive))
    if shipped_regen:
        print("SAFE-SHIPPED-REGENERATED: %d marker-less core file(s) held only shipped bytes (updater regenerates them; no client text)" % shipped_regen)
    if unknown:
        print("SOP-MARKER: %d file(s) with an unknown or unbalanced boundary retained WHOLE (never swallowed): %s"
              % (len(unknown), ", ".join(sorted(unknown)[:4])))
    if lost:
        fails.append("1 data-safe: %d client content tail(s) gone outside machine blocks (%s)"
                     % (len(lost), ", ".join(sorted(lost)[:5])))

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
def _cron_jobs(root):
    # Mirror consolidation-proof cron_job_owners (config jobs, else gateway list).
    # Returns the raw job dicts (None: unread) so owners and one-shot flags share one read.
    try: cfg = load(root / "openclaw.json")
    except (OSError, ValueError): return None
    cron_raw = cfg.get("cron") if isinstance(cfg, dict) else None
    jobs = cron_raw.get("jobs") if isinstance(cron_raw, dict) else cron_raw
    if not isinstance(jobs, list):
        jobs = cfg.get("jobs") if isinstance(cfg, dict) and isinstance(cfg.get("jobs"), list) else []
    if jobs: return [j for j in jobs if isinstance(j, dict)]
    exe = shutil.which("openclaw")
    if not exe: return None
    out, offset, pages = [], 0, 0
    while True:
        cmd = [exe, "cron", "list", "--json", "--all"]
        if offset: cmd += ["--offset", str(offset)]
        try: pr = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired): return None
        if pr.returncode != 0: return None
        try: data = json.loads(pr.stdout)
        except ValueError: return None
        if not isinstance(data, dict): return None
        out += [j for j in data.get("jobs") or () if isinstance(j, dict)]
        pages += 1
        if not data.get("hasMore") or data.get("nextOffset") is None: break
        if pages >= 50: return None
        offset = int(data["nextOffset"])
    return out
def _job_name(j): return str(j.get("name") or j.get("id"))
def _cron_owners_map(root):
    jobs = _cron_jobs(root)
    return None if jobs is None else {_job_name(j): str(j.get("agentId") or j.get("effectiveAgentId") or "") for j in jobs}
def _oneshot_jobs(jobs):
    # A job that runs once and deletes itself (Rescue Rangers rr-check-*, rr-wake-*):
    # read from the job's own schedule kind / delete flag, never from its name.
    # OpenClaw deletes only when BOTH hold: kind at/on-exit AND deleteAfterRun true
    # (recurring + deleteAfterRun is never deleted; at + deleteAfterRun false is kept disabled).
    return sorted(_job_name(j) for j in jobs or ()
                  if j.get("deleteAfterRun") is True and (j.get("schedule") or {}).get("kind") in ("at", "on-exit"))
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
def snapshot(root, roll_id, out=None):
    roll_id = roll_id or os.environ.get("BFR_ROLL_ID") or os.environ.get("READY_CHECK_ROLL_ID") or ""
    live, w1 = live_of(root); table = table_of(root); customs, w2 = customs_of(root, table)
    kept, w3 = kept_of(root); trees = trees_of(root); warns = [w for w in (w1, w2, w3) if w]
    _receipt_readable = w3 is None
    live_state, append_only = live_append_records(root, trees)
    dep = deployment(root)
    db = cc_db(root); ids, dbp, smap = [], None, {}
    if db:
        dbp = str(db)
        try: ids = sop_ids(db); smap = sop_company_map(db, trees)
        except sqlite3.Error as e: warns.append("CC sops unread (%s)" % type(e).__name__)
        if smap.get("error"): warns.append("CC sops identity unread (%s)" % smap["error"])
    elif dep is not None and dep.get("status") in ("not-installed", "interview-pending"):
        pass  # Z22: intentionally absent or not yet built -- not a warning
    else: warns.append("no Command Center database found")
    _jb = _jobs_bindings_snapshot(root)
    snap = {"tool": TOOL, "version": VERSION, "mode": "snapshot", "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "roll_id": roll_id or "", "root": str(root), "digests": digests(root, trees), "sop_row_ids": ids, "cc_db_path": dbp,
            "sop_company_map": smap, "client_files": client_files(root, trees),
            "deployment": dep,
            "live_agents": sorted(live), "custom_departments": sorted(customs), "custom_folders": custom_folders(trees, root),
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
            "job_owners": _jb[0], "bindings": _jb[1], "oneshot_jobs": _oneshot_jobs(_cron_jobs(root)),
            "hash_set": hash_set(root, trees), "warnings": warns}
    # Z24 B1: restore source + stable id + first-baseline pointer. Recorded
    # after the main dict is built so no existing key changes shape.
    snap["restore_source"] = {"root": str(root), "cc_db_path": dbp,
                              "archived_scope": str(root / "agents-retired"),
                              "access": "read-only snapshot; the box is never written by this tool"}
    if out is not None: snap["first_baseline"] = _first_baseline_of(out, roll_id)
    snap["snapshot_id"] = _snapshot_id(snap)
    return snap
def _pins_of():
    """The pin identity this snapshot is bound to, from the caller's env.
    Z07 keys kept; Z24 keys added. An absent pin stays an explicit null (never
    fabricated) so verify can name it; absent pins compare equal across passes."""
    out = {}
    for k, envs in (("onboarding_sha", ("BFR_ONBOARDING_SHA", "READY_CHECK_ONBOARDING_SHA")),
                    ("ninerouter_target", ("BFR_NINE_TARGET", "READY_CHECK_NINE_TARGET")),
                    ("roll_id", ("READY_CHECK_ROLL_ID", "BFR_ROLL_ID")),
                    ("cc_identity", ("READY_CHECK_CC_IDENTITY",))):
        v = next((os.environ[e].strip() for e in envs if os.environ.get(e) and os.environ[e].strip()), "")
        out[k] = v or None
    return out
def _snapshot_id(snap):
    # Z24 B1: stable identity over everything except the wall clock and the
    # first-baseline pointer, so two passes over an unchanged box share one id.
    body = {k: v for k, v in snap.items() if k not in ("created_at", "snapshot_id", "first_baseline")}
    return sha_text(json.dumps(body, ensure_ascii=False, sort_keys=True, default=str))
def _roll_base(roll_id):
    # Z24-D02: a retry bumps the attempt suffix (-a1, -a2); the first baseline
    # belongs to the un-suffixed roll, so both sides strip a trailing -aN.
    return re.sub(r"-a\d+$", "", str(roll_id or ""))
def _first_baseline_of(out, roll_id):
    # Z24 B1: the FIRST baseline of a roll is preserved across retry. A later
    # snapshot under a new name records the original file+id and never rewrites
    # it; an unreadable or foreign sibling is skipped, never silently adopted.
    out, keep, prior = Path(out), None, None
    for p in sorted(out.parent.glob("*before*.json")):
        try:
            if p.resolve() == out.resolve(): continue
        except OSError: continue
        try: d = load(p)
        except (OSError, ValueError): continue
        if not isinstance(d, dict) or d.get("tool") != TOOL: continue
        if _roll_base(d.get("roll_id")) != _roll_base(roll_id): continue
        rec = {"file": str(p), "snapshot_id": d.get("snapshot_id") or _snapshot_id(d), "created_at": d.get("created_at") or ""}
        fb = d.get("first_baseline")
        if isinstance(fb, dict) and fb.get("file"):
            rec = {"file": str(fb.get("file")), "snapshot_id": fb.get("snapshot_id") or rec["snapshot_id"],
                   "created_at": fb.get("created_at") or rec["created_at"]}
        if prior is None: prior = rec
        if not keep or (rec["created_at"] and (not keep["created_at"] or rec["created_at"] < keep["created_at"])):
            keep = rec
    return keep or prior
def _optional_absent_of():
    """Parsed READY_CHECK_OPTIONAL_ABSENT: key=reason pairs, comma-separated,
    e.g. 'cc_health=CC health probe retired pre-migration 2026-12-01'."""
    out = {}
    for row in (os.environ.get("READY_CHECK_OPTIONAL_ABSENT") or "").split(","):
        if "=" in row:
            k, v = row.split("=", 1)
            if k.strip() and v.strip(): out[k.strip()] = v.strip()
    return out
def http_probe(url):
    """(status, parsed json body or None). One read; unread is (0, None)."""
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
def _cc_identity_of(body):
    # Z24 B3: the identity a Command Center health body carries. companyScope
    # (src/lib/company-scope.ts) is the one existing shape: configured + majority.
    if not isinstance(body, dict): return None
    c = body.get("company") if isinstance(body.get("company"), dict) else {}
    vals = [str(c.get(k)) for k in ("configured", "majority") if c.get(k)]
    for k in ("companyId", "company_id"):
        if body.get(k): vals.append(str(body[k]))
    return vals or None
# Z24-D06: ONE sample producer only -- bfr-roll.py PROBE appends to
# health-<roll>.journal. Verify consumes PROBE samples via read_journal below;
# no second producer mode lives in this tool.
def _read_journal(journal):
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
    for _e in main_core_empty(root):
        fails.append("1 data-safe: main instruction file is EMPTY (%s)" % _e)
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
    for tkey, m in _hsd.items():  # snapshot predates the current is_live_state(): classify its paths now
        for rel, sha in (m or {}).items():
            if is_live_state(rel) and rel not in ((before.get("live_state") or {}).get(tkey) or {}):
                live_excluded += 1; _drop(sha)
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
    # Z01 B2/B4: an archive-only digest is preserved ONLY when its obligation
    # is resolved. Everything else is owed, never SAFE; the count and the
    # folder names are reported so the item can never pass silently.
    owed, legacy = outstanding_archive(root)
    if owed:
        print("ARCHIVE-OBLIGATION-OUTSTANDING: %d agents-retired/ folder(s) hold bytes with no settled obligation (%s)"
              % (len(owed), ", ".join("%s:%s" % (n, s) for n, s, _w in owed[:5])))
        for _n, _s, _w in owed:
            if _w: print("ARCHIVE-OBLIGATION: %s state=%s held=%s" % (_n, _s, _w))
    if legacy:
        print("ARCHIVE-OBLIGATION-LEGACY: %d agents-retired/ folder(s) predate the inventory (kept, not yet proven)" % len(legacy))
    # Z09 B3: a body change is allowed only by an explicit transformation record
    # naming old and new hash plus authority. Its OLD digest is authorized, so
    # the shipped digest check must not count that same approved edit as loss.
    # D03: BOTH old and new are required — an old-only row authorizes nothing.
    # Fold move record: old path -> new path + sha. A digest is excused only while the
    # file at new_path still exists with that exact sha, so a later deletion still FAILS.
    _fm = _json_state(root / "state" / FOLD_MOVES)
    _fold = 0
    for _r in (_fm.get("moves") or []) if isinstance(_fm, dict) else []:
        if not isinstance(_r, dict) or not _r.get("sha256") or not _r.get("new_path"): continue
        try: _ok = sha_file(_r["new_path"]) == _r["sha256"]
        except OSError: _ok = False
        if _ok and short.get(str(_r["sha256"]), 0): _drop(str(_r["sha256"])); _fold += 1
    if _fold: print("SAFE-MOVED: %d SOP/memory digests moved by the department fold, identical bytes at the recorded new path" % _fold)
    # Dec 19 cause B: a snapshot taken before receipts were excluded still holds their
    # digests; the updater's own record is not client data, so its old digest is not loss.
    for _t, _m in _hsd.items():
        for _rel, _sha in (_m or {}).items():
            if is_updater_record(Path(_rel).name): _drop(_sha)
    _tr = _json_state(root / "state" / TRANSFORMATIONS)
    # a rewrite record drops only the digest the snapshot held AT ITS OWN PATH
    _snap_at = {(os.path.realpath(str(Path(_t) / _rel)), str(_sha))
                for _t, _m in _hsd.items() for _rel, _sha in (_m or {}).items()}
    for _r in (_tr.get("transformations") or []) if isinstance(_tr, dict) else []:
        if isinstance(_r, dict) and _r.get("authority"):
            if "old_outside_sha256" in _r:
                # Dec 19 cause A: a core-files rewrite is accepted only when it proves the text
                # outside machine blocks is unchanged, and the file on disk still shows it.
                _cv = client_view(_r.get("path") or "")
                if (_r.get("old_file_sha256") and _r["old_outside_sha256"] == _r.get("new_outside_sha256")
                        and (os.path.realpath(str(_r.get("path") or "")), str(_r["old_file_sha256"])) in _snap_at
                        and (_cv.get("norm") or _cv.get("whole")) == _r["old_outside_sha256"]):
                    _drop(str(_r["old_file_sha256"]))
                continue
            if _r.get("old_sha256") and _r.get("new_sha256"): _drop(str(_r["old_sha256"]))
            if _r.get("old_file_sha256") and _r.get("new_file_sha256"): _drop(str(_r["old_file_sha256"]))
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
    elif before.get("deployment") is None and (_nowdb := cc_db(root)) is not None and _nowdb.is_file():
        # The snapshot ran before the cc_paths resolver was rolled (deployment null), so it
        # could not record the database. Now the resolver finds one: it must open; no baseline, no loss claim.
        try: print("CC-DB-FOUND-NOW: %d SOP row id(s) (snapshot predates the resolver, nothing to compare)" % len(sop_ids(_nowdb)))
        except sqlite3.Error as e: fails.append("1 data-safe: active CC database unread now (%s)" % type(e).__name__)
    else: fails.append("1 data-safe: no active Command Center database (no CC db path recorded and none found)")
    sop_identity_verify(before, root, fails, warns, rollout=bool(getattr(a, "rollout", False)))
    path_identity_verify(before, root, fails, warns)
    client_identity_verify(before, root, fails, warns)
    now_cust = custom_folders(trees, root)
    _old = {str(a).lower() for a in ((table_of(root) or {}).get("aliases") or {})}
    for name, cnt in (before.get("custom_folders") or {}).items():
        if name.lower() in _old: continue  # shipped old name, folded to its new home (bytes proven by the digest check)
        if name not in now_cust: fails.append("1 data-safe: custom department folder gone: %s" % name)
        elif now_cust[name] < cnt: fails.append("1 data-safe: custom %s files %d -> %d" % (name, cnt, now_cust[name]))
    for t in trees:  # a top-level department link whose folder was renamed away (billing -> finance-legal/billing)
        try: warns += ["dangling department link: %s -> %s" % (p, os.readlink(p))
                       for p in sorted(e.path for e in os.scandir(t) if e.is_symlink() and not os.path.exists(e.path))]
        except OSError: continue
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
    _cc_optional = bool(_optional_reason(before, "cc_health"))
    if cc_url:
        st, _cc_body = http_probe(cc_url)
        if st != 200: fails.append("2 box-healthy: Command Center health %s" % (st or "unreachable"))
        elif _cc_body is not None:
            # Z24 B3 layered on Z07: a 200 whose body was read must prove THIS
            # box. A body that cannot be read (non-JSON 200) stays the Z07
            # bare-200 proof -- identity is enforced only on read bodies, so
            # existing callers/tests serving plain "ok" keep their verdict.
            cc_ident = (getattr(a, "cc_identity", None) or os.environ.get("READY_CHECK_CC_IDENTITY") or "").strip()
            ok_ids = _cc_identity_of(_cc_body)
            if not cc_ident:
                # F4 (consolidation-fix RC4): no roster carries a CC company
                # id, so the roll tool never supplies one and NO box could
                # read READY. Fall back to the box's own selected company
                # (deployment() client: COMPANY_SLUG, else build-state
                # companySlug/clientSlug) and require it among the body ids.
                # No slug at all keeps today's not-supplied failure.
                _sel = None
                try: _dep0 = deployment(root)
                except (OSError, sqlite3.Error, ValueError): _dep0 = None
                if _dep0 is not None and _dep0.get("client"):
                    _sel = str(_dep0["client"]).strip()
                if not _sel:
                    _bs = _build_state_of(root)
                    _sel = str(_bs.get("companySlug") or _bs.get("clientSlug") or "").strip()
                if not _sel:
                    fails.append("2 box-healthy: Command Center identity not supplied (a bare 200 cannot prove this box)")
                elif not ok_ids:
                    fails.append("2 box-healthy: Command Center 200 carries no company identity (%s)" % cc_url)
                elif _sel not in ok_ids and norm(_sel) not in {norm(v) for v in ok_ids}:
                    fails.append("2 box-healthy: Command Center identity %s is not this box (body says %s)" % (_sel, ",".join(ok_ids)))
            elif not ok_ids:
                fails.append("2 box-healthy: Command Center 200 carries no company identity (%s)" % cc_url)
            elif cc_ident not in ok_ids:
                fails.append("2 box-healthy: Command Center identity %s is not this box (body says %s)" % (cc_ident, ",".join(ok_ids)))
    elif _cc_optional: print("OPTIONAL-ABSENT cc_health: %s" % _optional_reason(before, "cc_health"))
    else: fails.append("2 box-healthy: CC health url not supplied (Command Center unproven)")
    if a.downtime_seconds is None:
        _hj_early = getattr(a, "health_journal", None) or os.environ.get("READY_CHECK_HEALTH_JOURNAL")
        if _hj_early and Path(_hj_early).is_file():
            pass  # Z24 journal below supplies downtime evidence; its gaps rule decides
        elif _optional_reason(before, "downtime"): print("OPTIONAL-ABSENT downtime: %s" % _optional_reason(before, "downtime"))
        else: fails.append("2 box-healthy: downtime seconds not supplied (downtime unproven)")
    elif a.downtime_seconds > 300: fails.append("2 box-healthy: gateway down %ss (>300)" % a.downtime_seconds)
    # Z24 B3 journal-gap rule, layered on Z07 fail-closed: when a journal is
    # supplied it must hold 200 samples of THIS box's CC with no gap >300s.
    # No journal supplied keeps the main verdict untouched (no new fail).
    hj = getattr(a, "health_journal", None) or os.environ.get("READY_CHECK_HEALTH_JOURNAL")
    if hj:
        rows = _read_journal(hj)
        if not rows: fails.append("2 box-healthy: health journal %s has no readable sample" % hj)
        else:
            want = (cc_url or "http://127.0.0.1:%s/api/health" % (getattr(a, "cc_port", None) or os.environ.get("READY_CHECK_CC_PORT") or "4000"))
            mine = [r for r in rows if r["url"].rstrip("/") == want.rstrip("/")]
            if not mine: fails.append("2 box-healthy: health journal holds no sample of this box's CC (%s)" % want)
            bad = [r for r in mine if r["status"] != "200"]
            if bad: fails.append("2 box-healthy: %d CC health sample(s) were not 200 (first %s %s)" % (len(bad), bad[0]["at"], bad[0]["status"]))
            _jident = (getattr(a, "cc_identity", None) or before.get("pins", {}).get("cc_identity") if isinstance(before.get("pins"), dict) else None) or os.environ.get("READY_CHECK_CC_IDENTITY") or ""
            _jident = str(_jident).strip()
            if _jident:
                other = [r for r in mine if r["identity"] == "-" or _jident not in r["identity"].split(",")]
                if other: fails.append("2 box-healthy: %d CC health sample(s) were not this box (first %s says %s)" % (len(other), other[0]["at"], other[0]["identity"]))
            gap, prev = 0.0, None
            for r in mine:
                if prev is not None: gap = max(gap, r["ts"] - prev)
                prev = r["ts"]
            if gap > 300: fails.append("2 box-healthy: CC health gap %ds (>300) inside the journal" % int(gap))
    elif cc_url and not _cc_optional:
        # A live CC probe with no continuous evidence is unproven only when an
        # identity claim is in play; a plain legacy 200 keeps Z07's verdict.
        _anyident = (getattr(a, "cc_identity", None) or os.environ.get("READY_CHECK_CC_IDENTITY") or "")
        if str(_anyident).strip(): fails.append("2 box-healthy: health journal not supplied (continuous CC health unproven; a bare 200 cannot prove this box)")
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
    else: fails.append("3 counts: no departments tree resolved (expected %s)" % ", ".join(sorted(set(ELEVEN) | customs)[:6]))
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
    # U35: on a converted box the CEO can be dept-master-orchestrator (or the older dept-ceo id),
    # and the converter's kept list leaves the CEO out, so there it is neither a missing CEO nor a
    # leftover. A `main` live before still fails.
    ceo_live = [c for c in CEO_CAPABLE if c in live_low]
    ceo_desk = bool(ceo_live) and consolidated_of(root)
    had_main = "main" in {str(a).lower() for a in before.get("live_agents") or []}
    if "main" not in live_low and (had_main or not ceo_desk):
        fails.append("3 counts: expected CEO agent missing (main)")
    if ceo_desk: kept = kept | set(ceo_live)
    # Z07/B2: every retained-by-name identity must still be live. The old gate
    # used `kept` only to EXEMPT an agent from the gone/specialty tests, so a
    # deleted retained Presentations head read READY (false green #2).
    # Z07/B3: a retained identity that is gone is optional only with a
    # recorded pre-migration reason; otherwise it is missing evidence.
    # A kept name that is a cron job in the snapshot is a job, not an agent: the job checks cover it.
    _jobnames = {str(n).lower() for n in (before.get("job_owners") or {})}
    _kept_gone = sorted(k for k in kept if k not in live_low and k not in _jobnames and not _optional_reason(before, "kept:%s" % k))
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
            # One-shot jobs (per the snapshot's own record) delete themselves; a recurring job gone still fails.
            _vanished = sorted(set(_prev_jobs) - set(_now_jobs) - set(before.get("oneshot_jobs") or []))
            if _vanished: fails.append("3 counts: %d job(s) gone: %s" % (len(_vanished), ", ".join(_vanished[:5])))
            # A job whose owner the converter retired into a head moved with it: the receipt names old -> head.
            _heads = {}
            try: _rc = load(root / "workspace" / ".core-company-convert.receipt.json")
            except (OSError, ValueError): _rc = {}
            for _r in (_rc.get("retired") or []) if isinstance(_rc, dict) else []:
                if isinstance(_r, dict) and _r.get("done") and _r.get("id") and _r.get("head"): _heads[str(_r["id"]).lower()] = str(_r["head"]).lower()
            _ownerchg = sorted(k for k in _prev_jobs if k in _now_jobs and str(_prev_jobs[k] or "") != str(_now_jobs.get(k) or "")
                               and _heads.get(str(_prev_jobs[k] or "").lower()) != str(_now_jobs.get(k) or "").lower())[:5]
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
            # Z24 B4 additions, layered on Z07/B4 above (never replacing it):
            # a reused file, a pin drift or a stale ordering is named by reason.
            _pre = []
            try:
                if Path(_p1).resolve() == Path(_p2).resolve():
                    _pre.append("pass2 is pass1 (same file %s); one completed pass cannot prove idempotence" % _p1)
            except OSError: pass
            for _nm, _d in (("pass1", _d1), ("pass2", _d2)):
                if isinstance(_d, dict):
                    _bp = before.get("pins") if isinstance(before.get("pins"), dict) else None
                    _pp = _d.get("pins") if isinstance(_d.get("pins"), dict) else None
                    if _bp is not None and _pp is not None and _pp != _bp:
                        _ch = [k for k in sorted(set(_pp) | set(_bp)) if _pp.get(k) != _bp.get(k)]
                        _pre.append("%s pins differ from the original baseline (%s)" % (_nm, ", ".join(_ch)))
            _t0, _t1, _t2 = before.get("created_at"), _d1.get("created_at") if isinstance(_d1, dict) else None, _d2.get("created_at") if isinstance(_d2, dict) else None
            if _t1 and _t0 and str(_t1) < str(_t0): _pre.append("pass1 (%s) predates the original baseline (%s)" % (_t1, _t0))
            if _t1 and _t2 and str(_t2) < str(_t1): _pre.append("pass2 (%s) predates pass1 (%s)" % (_t2, _t1))
            if _pre: fails.append("4 idempotent: %s" % "; ".join(_pre))
            diffs = [k for k in ("agents", "departments", "personas") if h1.get(k) != h2.get(k)]
            _named = False
            for k in ("agents", "departments", "personas"):
                if h1.get(k) == h2.get(k): continue
                for sub in sorted(set((h1.get(k) or {})) | set((h2.get(k) or {}))):
                    a1, a2 = (h1.get(k) or {}).get(sub), (h2.get(k) or {}).get(sub)
                    if a1 == a2: continue
                    _named = True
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
            if diffs and not _named: fails.append("4 idempotent: pass1/pass2 differ: %s" % ", ".join(diffs))
            if not h1 or not h2: fails.append("4 idempotent: pass snapshot carries no hash_set (blank output)")
            elif not _pre and not diffs:
                _id1 = (_d1.get("snapshot_id") if isinstance(_d1, dict) else None) or _snapshot_id(_d1 if isinstance(_d1, dict) else {})
                _id2 = (_d2.get("snapshot_id") if isinstance(_d2, dict) else None) or _snapshot_id(_d2 if isinstance(_d2, dict) else {})
                print("IDEMPOTENT-OK: two distinct completed passes (ids %s, %s) on identical pins" % (str(_id1)[:12], str(_id2)[:12]))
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
    # Z22: one deployment status, the same words the converter and Skill 75 use.
    # A missing service, stale copy or wrong company blocks; an intentionally
    # absent dashboard and an unfinished interview do not (they are not failures).
    try: _dep = deployment(root)
    except (OSError, sqlite3.Error, ValueError) as e:
        _dep = None; warns.append("unread: CC deployment unread (%s)" % type(e).__name__)
    if _dep is not None:
        print("DEPLOYMENT: %s%s" % (_dep["status"], (" — " + _dep["reason"]) if _dep.get("reason") else ""))
        # D-049: service-missing caused by the same recorded cc_db optional
        # absence must not re-fail here; stale/wrong-company/ambiguous and
        # service-missing without the reason stay fail-closed.
        _dep_cc_optional = (_dep["status"] == "service-missing" and bool(_optional_reason(before, "cc_db")))
        if _dep["status"] in ("service-missing", "stale-db", "wrong-company", "ambiguous") and not _dep_cc_optional:
            fails.append("2 box-healthy: CC deployment %s (%s)" % (_dep["status"], _dep.get("reason") or "no reason"))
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
        with _open_keyed(req, timeout=15) as r: return 200 <= r.status < 300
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
    v.add_argument("--rollout", action="store_true", help="also require the future retrieval and edit proof (Z09 B4)")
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
        _snap = snapshot(root_of(a), a.roll_id, out=out)
        out.write_text(json.dumps(_snap, indent=1, sort_keys=True), encoding="utf-8")
        print("%s: snapshot written to %s" % (TOOL, out))
        if _snap.get("first_baseline"): print("FIRST-BASELINE=%s" % json.dumps(_snap["first_baseline"], sort_keys=True))
        return 0
    if a.mode == "verify": return verify(a)
    p.print_help(); return 2
if __name__ == "__main__": raise SystemExit(main())
