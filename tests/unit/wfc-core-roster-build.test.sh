#!/usr/bin/env bash
# CORE-08: a new build registers the core roster.
#
# Picked up by wfc-consolidation-guard (globs tests/unit/wfc-*.test.sh on every
# pull request), so this file needs no workflow edit.
#
# The proofs (unit card): a standard build registers 15; two custom departments
# 17; one department removed 14; names from agentNames appear; no registered
# agent has a hard tool list without sessions_spawn; a second run adds nothing;
# a state with no rosterModel marker builds exactly as before.
#
# CORE-04's core_roster.py may not be on this branch yet (the build imports it
# under a guard). This test injects a FIXTURE module that implements CORE-04's
# documented contract (eleven departments, the kept three, custom heads, the
# name rule), and separately proves the no-module path is today's behavior.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
exec python3 -I - "$ROOT" <<'PY'
import copy, importlib.util, json, os, sys, tempfile
from pathlib import Path

ROOT = Path(sys.argv[1])
BW_PATH = ROOT / "23-ai-workforce-blueprint" / "scripts" / "build-workforce.py"
FAILS = []

def check(label, cond, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label + ("" if cond else (" — " + str(detail))))
    if not cond:
        FAILS.append(label)

# The eleven departments of the real table (department-groups.json), labels exact.
DEPTS = {
    "creative-media": "Creative & Media", "customer-success": "Customer Success",
    "finance-legal": "Finance & Legal", "general": "General",
    "leadership-planning": "Leadership & Planning", "marketing-growth": "Marketing & Growth",
    "operations-delivery": "Operations & Delivery", "personal-assistance": "Personal Assistance",
    "quality-reliability": "Quality & Reliability", "sales-partnerships": "Sales & Partnerships",
    "technology-automation": "Technology & Automation",
}

# General's head is dept-general-task in the shipped table
# (department-groups.json `general.agent`), so the fixture uses it too. A fixture
# that said dept-general would prove a roster the repository does not ship.
HEAD_IDS = {d: ("dept-general-task" if d == "general" else "dept-%s" % d) for d in DEPTS}

# CORE-04's contract, mirrored: roster(state) -> {ceo, heads, custom_heads,
# kept_agents}; head_display_name; a removed department has no head; a custom
# department keeps its own head with origin client.
FIXTURE_ROSTER = '''
DEPTS = %r
HEAD_IDS = %r

def head_display_name(label, given_name=None):
    given = (given_name or "").strip()
    return "Head Of %%s - %%s" %% (label, given) if given else "Head Of %%s" %% label

def roster(state, live=None, config=None, table=None):
    company = state.get("company") if isinstance(state.get("company"), dict) else {}
    names = company.get("agentNames") if isinstance(company.get("agentNames"), dict) else {}
    removed = set(state.get("removedDepartments") or [])
    heads = [{"id": HEAD_IDS[d], "department": d, "label": lbl,
              "name": head_display_name(lbl, names.get(d)), "origin": "standard"}
             for d, lbl in sorted(DEPTS.items()) if d not in removed]
    customs = [{"id": "dept-%%s" %% c, "department": c, "label": c.replace("-", " ").title(),
                "name": head_display_name(c.replace("-", " ").title(), names.get(c)),
                "origin": "client"}
               for c in sorted(state.get("customDepartments") or []) if c not in removed]
    kept = [{"id": i, "kind": "agent", "reason": "kept for one release"}
            for i in ("dept-presentations", "dept-podcast", "dept-master-orchestrator")]
    return {"ceo": {"id": "main", "name": head_display_name("CEO", names.get("ceo"))},
            "heads": heads, "custom_heads": customs, "kept_agents": kept,
            "kept": kept, "retire_allow_list": []}
''' % (DEPTS, HEAD_IDS)

def load_build(fixture_dir=None, drop_module=False):
    """build-workforce.py with the repo's own path setup, fixture dir first when given."""
    _missing = object()
    _saved = {k: sys.modules.get(k, _missing) for k in ("core_roster", "core_agent_files")}
    if drop_module:
        # A None entry makes `import` raise ImportError: the modules are ABSENT
        # even though CORE-04/CORE-05 now ship them beside build-workforce.py
        # (popping them only made the build import the real files again).
        sys.modules["core_roster"] = None
        sys.modules["core_agent_files"] = None
    if fixture_dir:
        sys.path.insert(0, str(fixture_dir))
    try:
        spec = importlib.util.spec_from_file_location("bw_core08_%d" % len(sys.modules), str(BW_PATH))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        if fixture_dir:
            sys.path.remove(str(fixture_dir))
        if drop_module:
            # Put back exactly what was there before the call (entry or no entry).
            for _k, _v in _saved.items():
                if _v is _missing:
                    sys.modules.pop(_k, None)
                else:
                    sys.modules[_k] = _v

def registry(cfg_path):
    cfg = json.loads(Path(cfg_path).read_text())
    agents = cfg.get("agents") or {}
    rows = []
    if isinstance(agents.get("entries"), dict):
        rows = [dict(v, id=k) for k, v in agents["entries"].items()]
    rows += list(agents.get("list") or [])
    return rows

def ids(cfg_path):
    return {r.get("id") for r in registry(cfg_path)}

def run(bw, state_extra=None, marker=True):
    """One build registration pass: departments first (today's path), then the roster."""
    base = Path(tempfile.mkdtemp())
    depts = base / "workspace" / "company" / "departments"
    for d in list(DEPTS) + ["presentations", "podcast", "master-orchestrator",
                            "grant-writing", "podcast-studio"]:
        (depts / d).mkdir(parents=True, exist_ok=True)
    cfg_path = base / "openclaw.json"
    cfg = {"agents": {"defaults": {"model": {"primary": "ollama/box:cloud"}},
                      "entries": {"main": {"workspace": str(base / "main")}}}}
    cfg_path.write_text(json.dumps(cfg))
    state = {"departments": [{"slug": "marketing-growth", "status": "done"}]}
    if marker:
        state["rosterModel"] = "core-v1"
    state.update(state_extra or {})
    state_path = base / "state.json"
    state_path.write_text(json.dumps(state))
    bw.WORKSPACE_ROOT = str(base / "workspace")
    bw.DEPARTMENTS_DIR = str(depts)
    bw.COMPANY_SLUG = "fixture-co"
    bw.OPENCLAW_CONFIG = str(cfg_path)
    bw._build_state_path = lambda: str(state_path)
    bw._agent_dir_for = lambda aid: str(base / "state" / "agents" / aid / "agent")
    bw.flush_dept_defaults_artifact = lambda: None
    bw._DEPT_DEFAULTS_ACCUM.clear()
    # Model selection is another unit's subject: resolve deterministically.
    bw.resolve_dept_agent_model = lambda dept, existing_entry=None: ("ollama/box:cloud", None)
    bw._resolve_model_for_class = lambda cls, dept: {"model_id": "ollama/independent:cloud"}
    bw._client_configured_default_model = lambda: "ollama/independent:cloud"

    # The departments the build KEEPS: every department minus the ones the
    # owner removed (a removed department never enters selected_departments).
    removed = set(state.get("removedDepartments") or [])
    selected = {d: {"name": lbl, "head": "Head Of " + lbl}
                for d, lbl in DEPTS.items() if d not in removed}
    mode = getattr(bw, "_core_roster_mode", None)
    register = getattr(bw, "register_core_roster", None)
    core = bool(register is not None and mode is not None and mode())
    if core:
        register(cfg, selected_departments=selected)
    for dept_id, dept_info in selected.items():
        # The build's own rule (CORE-08): under the core roster a legacy slug is
        # mapped onto the head the roster named, and a folded specialty gets no
        # agent of its own. Mirror it, or this harness registers dept-general
        # beside dept-general-task and one agent per specialty beside its head —
        # the exact double registration the build must not do.
        _slug = dept_id
        if core:
            _map = getattr(bw, "_core_head_slug", None)
            _slug = _map(dept_id) if _map is not None else dept_id
            if _slug is None:
                continue
        bw.add_agent_to_config(cfg, _slug, dept_info)
    cfg_path.write_text(json.dumps(cfg))
    return cfg, cfg_path, state_path, base

print("== fixture core_roster.py present (the CORE-04 contract)")
fx = Path(tempfile.mkdtemp())
(fx / "core_roster.py").write_text(FIXTURE_ROSTER)
bw = load_build(fx)
has = getattr(bw, "_core_roster", None) is not None
check("build-workforce imports core_roster when present", has)

print("== a standard build registers 15")
cfg, p, st, base = run(bw)
rows = registry(p)
check("15 agents: main + 11 department heads + the kept three", len(rows) == 15, sorted(ids(p)))
check("every department has exactly one head",
      {r["id"] for r in rows if r["id"].startswith("dept-") and r["id"] in
       set(HEAD_IDS.values())} == set(HEAD_IDS.values()))
check("General is dept-general-task and no bogus dept-general exists",
      "dept-general-task" in ids(p) and "dept-general" not in ids(p), sorted(ids(p)))
check("the kept three registered", {"dept-presentations", "dept-podcast",
                                    "dept-master-orchestrator"} <= ids(p), sorted(ids(p)))

print("== two new custom departments: 17")
cfg, p, st, base = run(bw, {"customDepartments": ["grant-writing", "podcast-studio"]})
check("17 agents", len(registry(p)) == 17, sorted(ids(p)))
check("custom heads registered", {"dept-grant-writing", "dept-podcast-studio"} <= ids(p))
check("custom head named Head Of <Name>", any(
    r.get("id") == "dept-grant-writing" and str(r.get("name", "")).startswith("Head Of ")
    for r in registry(p)), [r.get("name") for r in registry(p)])
check("no department dropped", set(HEAD_IDS.values()) <= ids(p))

print("== one department removed: 14")
cfg, p, st, base = run(bw, {"removedDepartments": ["sales-partnerships"]})
check("14 agents", len(registry(p)) == 14, sorted(ids(p)))
check("the removed department has no head", "dept-sales-partnerships" not in ids(p), sorted(ids(p)))
check("every other head still registered",
      {HEAD_IDS[d] for d in DEPTS if d != "sales-partnerships"} <= ids(p), sorted(ids(p)))

print("== names from agentNames appear")
cfg, p, st, base = run(bw, {"company": {"agentNames": {"marketing-growth": "Tom"}}})
check("Head Of Marketing & Growth - Tom", any(
    r.get("id") == "dept-marketing-growth" and r.get("name") == "Head Of Marketing & Growth - Tom"
    for r in registry(p)),
    [r.get("name") for r in registry(p) if r.get("id") == "dept-marketing-growth"])

print("== no registered agent has a hard tool list without sessions_spawn")
cfg, p, st, base = run(bw)
hard = [r for r in registry(p) if isinstance(r.get("tools"), dict)
        and isinstance(r["tools"].get("allow"), list)]
missing = [r["id"] for r in hard if "sessions_spawn" not in r["tools"]["allow"]]
check("no hard list without sessions_spawn", hard and not missing, missing)
def allow_of(agent_id):
    entry = next((r for r in registry(p) if r.get("id") == agent_id), {}) or {}
    tools = entry.get("tools")
    return list(tools.get("allow") or []) if isinstance(tools, dict) else []

check("the creative head has the generation tools AND the subagent tools",
      all(t in allow_of("dept-creative-media") for t in ("image_generate", "sessions_spawn")),
      allow_of("dept-creative-media"))
check("the CEO's office keeps its hard list and gains the subagent tools",
      all(t in allow_of("dept-master-orchestrator") for t in ("exec", "sessions_spawn")),
      allow_of("dept-master-orchestrator"))
check("the quality control rule is keyed by DEPARTMENT (independent model)",
      (bw._DEPT_DEFAULTS_ACCUM.get("quality-reliability") or {}).get("model_id")
      == "ollama/independent:cloud", bw._DEPT_DEFAULTS_ACCUM.get("quality-reliability"))

print("== a second run adds nothing")
cfg, p, st, base = run(bw)
before_rows = copy.deepcopy(registry(p))
before_ids = ids(p)
cfg2 = json.loads(Path(p).read_text())
changed = getattr(bw, "register_core_roster", lambda c: ["missing"])(cfg2)
check("a second roster pass changes no id", changed == [], changed)
check("no second entry for any department", {r.get("id") for r in
      ([dict(v, id=k) for k, v in (cfg2["agents"].get("entries") or {}).items()]
       + list(cfg2["agents"].get("list") or []))} == before_ids)
check("no name was rewritten", {r.get("id"): r.get("name") for r in
      ([dict(v, id=k) for k, v in (cfg2["agents"].get("entries") or {}).items()]
       + list(cfg2["agents"].get("list") or []))}
      == {r.get("id"): r.get("name") for r in before_rows})

print("== no marker on a box still being built: it becomes a core box")
cfg, p, st, base = run(bw, marker=False)
check("no marker, nothing built yet: the roster IS registered",
      "dept-presentations" in ids(p), sorted(ids(p)))

print("== an EXISTING box with no marker builds exactly as before")
for key, value in (("applyStandardEdits", {"appliedAt": "2026-01-01"}),
                   ("buildCompletedAt", "2026-01-01T00:00:00"),
                   ("closeoutStatus", "done"),
                   ("wiringStatus", "ok")):
    cfg, p, st, base = run(bw, {key: value}, marker=False)
    check("no marker + %s: the roster is not registered" % key,
          "dept-presentations" not in ids(p) and bw.OPENCLAW_CONFIG is not None, sorted(ids(p)))
    check("no marker + %s: only the departments' own agents" % key,
          ids(p) == {"main"} | {"dept-%s" % d for d in DEPTS}, sorted(ids(p)))

print("== a prebuilt departments list does NOT make a box existing")
cfg, p, st, base = run(bw, marker=False)  # run() writes a prebuilt departments list
check("a new build with a prebuilt departments list IS a core box",
      getattr(bw, "_core_roster_mode", lambda: False)() is True)

print("== no core_roster.py at all: today's behavior, line for line")
bw2 = load_build(None, drop_module=True)
check("absent module: the import guard leaves it None",
      getattr(bw2, "_core_roster", None) is None,
      getattr(getattr(bw2, "_core_roster", None), "__file__", "none"))
check("absent module: register_core_roster is a no-op",
      getattr(bw2, "register_core_roster", lambda c: [])({}) == [])
check("absent module: core_roster_entries() is None",
      getattr(bw2, "core_roster_entries", lambda: None)() is None)
check("absent module: _core_head_slug registers unchanged, never skips",
      getattr(bw2, "_core_head_slug", lambda d: None)("marketing") == "marketing")

print("== a legacy floor slug in the build state is folded, not registered as a client head")
# A build state records every floor slug it provisioned. core_roster reports the
# ones the table no longer names as client departments; registering them put a
# real new build at 37 agents instead of 15 (the consolidation order defeated).
cfg, p, st, base = run(bw, {"departments": [{"slug": d, "status": "done"}
                                            for d in ("marketing", "graphics", "general-task",
                                                      "personal-assistant", "quality-control",
                                                      "marketing-growth")]})
_rows = registry(p)
check("a legacy floor slug is NOT a head of its own",
      not ({"dept-marketing", "dept-graphics", "dept-quality-control"} & ids(p)), sorted(ids(p)))
check("a legacy floor slug does not defeat the count", len(_rows) == 15, sorted(ids(p)))
check("General keeps the table's own id, and no dept-general exists",
      "dept-general-task" in ids(p) and "dept-general" not in ids(p), sorted(ids(p)))

print("== a team the owner invented still gets its own head")
cfg, p, st, base = run(bw, {"customDepartments": ["grant-writing"]})
check("the owner's own team is registered", "dept-grant-writing" in ids(p), sorted(ids(p)))
check("15 plus the owner's one team", len(registry(p)) == 16, sorted(ids(p)))

print("== the wiring assert expects no agent for a folded specialty")
# Both build lanes compute _expected_dept_agent_ids from selected_departments
# (the 23 floor slugs) UNION the roster heads. A folded specialty must drop
# out of that set, or every core build fails its wiring assert and the
# materialize repair re-creates the specialty agents the roster folded.
# Recompute the set the way the lanes do, from this module's own helpers.
cfg, p, st, base = run(bw, {"customDepartments": ["grant-writing"]})
_selected = dict(DEPTS)
_selected.update({"marketing": {}, "graphics": {}, "general-task": {},
                  "personal-assistant": {}, "quality-control": {},
                  "grant-writing": {}})
_expected = {"dept-%s" % d for d in _selected}
_rows2 = bw.core_roster_entries()
_head_ids = {r["id"] for r in _rows2 if r["kind"] == "head"}
_kept_ids = {r["id"] for r in _rows2 if r["kind"] == "kept"}
_shipped = bw._core_shipped_agent_ids() if bw._core_shipped_agent_ids else set()
_expected |= _head_ids
_expected = {a for a in _expected
             if a in _head_ids or a in _kept_ids
             or (a not in _shipped and a != "dept-general")}
_expected.add("dept-master-orchestrator")
check("no folded specialty is expected by the wiring assert",
      not ({"dept-marketing", "dept-graphics", "dept-quality-control",
            "dept-personal-assistant", "dept-general-task-folded"} & _expected),
      sorted(_expected))
check("heads, master-orchestrator and the client team stay expected",
      (set(HEAD_IDS.values()) | {"dept-master-orchestrator",
                                 "dept-grant-writing"}) <= _expected,
      sorted(_expected))
check("the registered roster satisfies the wiring assert",
      bw._missing_dept_agents(cfg, _expected) == set(),
      sorted(bw._missing_dept_agents(cfg, _expected)))

print()
if FAILS:
    print("FAILED %d: %s" % (len(FAILS), "; ".join(FAILS)))
    sys.exit(1)
print("CORE-08 PASS")
PY
