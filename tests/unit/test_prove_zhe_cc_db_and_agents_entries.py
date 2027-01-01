"""prove-zhe.py must measure the box's REAL board and REAL agent roster.

Four false FAILs seen at phase 7z on an OpenClaw 2026.9.x Mac box:
  * a stray 0-byte <oc_root>/workspace/mission-control.db sat ahead of the
    Command Center's real DB in the candidate list, so check (c) opened the
    decoy and reported "workspaces table absent";
  * openclaw.json carried the migrated `agents.entries` roster (object keyed by
    agent id) and no `agents.list`, so check (a) saw zero registered agents;
  * the lane check matched folder slugs literally, so folder legal-compliance
    missed its canonical board lane "legal";
  * rescue-rangers (operator-side board) was held to a client board lane.

And a fifth: the required departments came from a folder scan, so role-library
template copies nobody chose (founding-member-concierge, launch-operations, ...)
were held to an agent + lane that no supported path can ever create.
"""
import importlib.util
import json
import os
import shutil
import sqlite3
import sys

import pytest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
_PROVER = os.path.join(_ROOT, "23-ai-workforce-blueprint", "scripts", "prove-zhe.py")


@pytest.fixture
def pz(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("prove_zhe_under_test", _PROVER)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(_PROVER))
    spec.loader.exec_module(mod)
    # Hermetic: no operator secrets, no ambient DB override, a private HOME.
    monkeypatch.setattr(mod, "_SECRETS_CACHE", {})
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    monkeypatch.delenv("DASHBOARD_DB_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return mod


def _oc_root(tmp_path, agents, depts=("marketing", "sales")):
    root = tmp_path / "home" / ".openclaw"
    for d in depts:
        (root / "workspace" / "departments" / d).mkdir(parents=True)
    (root / "openclaw.json").write_text(json.dumps({"agents": agents}))
    return str(root)


def _real_db(path, lanes=("marketing", "sales"), groups=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    c = sqlite3.connect(path)
    if groups is not None:
        c.execute("CREATE TABLE workspaces (slug TEXT, name TEXT, department_group TEXT)")
        c.executemany("INSERT INTO workspaces VALUES (?, ?, ?)",
                      [(s, s.title(), groups.get(s)) for s in lanes])
    else:
        c.execute("CREATE TABLE workspaces (slug TEXT, name TEXT)")
        c.executemany("INSERT INTO workspaces VALUES (?, ?)", [(s, s.title()) for s in lanes])
    c.commit()
    c.close()


# --- check (a): agents registered -------------------------------------------

def test_agents_entries_roster_counts_as_registered(pz, tmp_path):
    root = _oc_root(tmp_path, {"defaults": {}, "entries": {
        "dept-marketing": {"name": "Marketing"}, "dept-sales": {"name": "Sales"}}})
    fs = pz.LocalFS(root)
    r = pz.check_depts_registered(fs, root, pz.load_openclaw_config(fs, root))
    assert r["pass"], r["detail"]
    assert r["registered_as_agents"] == ["marketing", "sales"]


def test_legacy_agents_list_roster_still_counts(pz, tmp_path):
    root = _oc_root(tmp_path, {"list": [{"id": "dept-marketing"}, {"id": "dept-sales"}]})
    fs = pz.LocalFS(root)
    assert pz.check_depts_registered(fs, root, pz.load_openclaw_config(fs, root))["pass"]


def test_unregistered_dept_still_fails_on_entries_roster(pz, tmp_path):
    root = _oc_root(tmp_path, {"entries": {"dept-marketing": {}}})
    fs = pz.LocalFS(root)
    r = pz.check_depts_registered(fs, root, pz.load_openclaw_config(fs, root))
    assert not r["pass"]
    assert r["files_without_agent"] == ["sales"]


# --- check (c): the Command Center DB ---------------------------------------

def test_zero_byte_decoy_ahead_of_real_db_is_skipped(pz, tmp_path):
    root = _oc_root(tmp_path, {"entries": {}})
    decoy = os.path.join(root, "workspace", "mission-control.db")
    open(decoy, "w").close()
    real = str(tmp_path / "home" / "projects" / "command-center" / "mission-control.db")
    _real_db(real)
    r = pz.check_command_center(pz.LocalFS(root), root, ["marketing", "sales"])
    assert r["pass"], r["detail"]
    assert r["db_path"] == real
    assert os.path.getsize(decoy) == 0  # never written to


def test_database_path_env_wins(pz, tmp_path, monkeypatch):
    root = _oc_root(tmp_path, {"entries": {}})
    _real_db(str(tmp_path / "home" / "projects" / "command-center" / "mission-control.db"),
             lanes=("other",))
    live = str(tmp_path / "custom" / "mission-control.db")
    _real_db(live)
    monkeypatch.setenv("DATABASE_PATH", live)
    r = pz.check_command_center(pz.LocalFS(root), root, ["marketing", "sales"])
    assert r["pass"], r["detail"]
    assert r["db_path"] == live


def test_cc_env_local_database_path_wins(pz, tmp_path):
    root = _oc_root(tmp_path, {"entries": {}})
    cc = tmp_path / "home" / "projects" / "command-center"
    _real_db(str(cc / "mission-control.db"), lanes=("other",))
    live = str(tmp_path / "custom" / "mission-control.db")
    _real_db(live)
    (cc / ".env.local").write_text(f'FOO=bar\nDATABASE_PATH="{live}"\n')
    r = pz.check_command_center(pz.LocalFS(root), root, ["marketing", "sales"])
    assert r["pass"], r["detail"]
    assert r["db_path"] == live


def test_only_decoy_present_fails_closed_and_creates_nothing(pz, tmp_path):
    root = _oc_root(tmp_path, {"entries": {}})
    open(os.path.join(root, "workspace", "mission-control.db"), "w").close()
    r = pz.check_command_center(pz.LocalFS(root), root, ["marketing"])
    assert not r["pass"]
    assert not (tmp_path / "home" / "projects").exists()


def test_alias_folder_matches_its_canonical_lane(pz, tmp_path):
    # Folder legal-compliance, board lane "legal" (seeded via canonical_dept_slug).
    root = _oc_root(tmp_path, {"entries": {}}, depts=("legal-compliance",))
    _real_db(str(tmp_path / "home" / "projects" / "command-center" / "mission-control.db"),
             lanes=("legal",))
    r = pz.check_command_center(pz.LocalFS(root), root, ["legal-compliance", "sales"])
    assert r["dept_lanes_missing"] == ["sales"]


def test_rescue_rangers_exempt_from_client_lane_and_agent(pz, tmp_path):
    # Operator-side escalation dept: no client board lane required...
    root = _oc_root(tmp_path, {"entries": {"dept-marketing": {}}},
                    depts=("marketing", "rescue-rangers"))
    _real_db(str(tmp_path / "home" / "projects" / "command-center" / "mission-control.db"),
             lanes=("marketing",))
    fs = pz.LocalFS(root)
    assert pz.check_command_center(fs, root, ["marketing", "rescue-rangers"])["pass"]
    # ...and no client agent either: materialize-dept-agents.sh registers only against
    # a live lane, so an agent-without-lane requirement could never be met.
    r = pz.check_depts_registered(fs, root, pz.load_openclaw_config(fs, root))
    assert r["pass"], r["detail"]
    assert r["operator_board_exempt"] == ["rescue-rangers"]


# --- "~" is expanded for every DB source ------------------------------------
# A receipt showed db_path "~/projects/command-center/mission-control.db" with
# has_workspaces_table=false: the probe opened the literal "~" path.

def test_tilde_layout_candidate_is_expanded(pz, tmp_path):
    root = _oc_root(tmp_path, {"entries": {}})
    real = str(tmp_path / "home" / "projects" / "command-center" / "mission-control.db")
    _real_db(real)
    r = pz.check_command_center(pz.LocalFS(root), root, ["marketing", "sales"])
    assert r["pass"], r["detail"]
    assert r["db_path"] == real


def test_tilde_database_path_env_is_expanded(pz, tmp_path, monkeypatch):
    root = _oc_root(tmp_path, {"entries": {}})
    live = str(tmp_path / "home" / "custom" / "mission-control.db")
    _real_db(live)
    monkeypatch.setenv("DATABASE_PATH", "~/custom/mission-control.db")
    r = pz.check_command_center(pz.LocalFS(root), root, ["marketing", "sales"])
    assert r["pass"], r["detail"]
    assert r["db_path"] == live


def test_tilde_env_local_database_path_is_expanded(pz, tmp_path):
    root = _oc_root(tmp_path, {"entries": {}})
    cc = tmp_path / "home" / "projects" / "command-center"
    _real_db(str(cc / "mission-control.db"), lanes=("other",))
    live = str(tmp_path / "home" / "custom" / "mission-control.db")
    _real_db(live)
    (cc / ".env.local").write_text("DATABASE_PATH=~/custom/mission-control.db\n")
    r = pz.check_command_center(pz.LocalFS(root), root, ["marketing", "sales"])
    assert r["pass"], r["detail"]
    assert r["db_path"] == live


# --- required departments = departments.json + the standard floor ------------
# A client Mac carried six role-library template copies under departments/ that
# are in neither its departments.json nor the floor. The folder scan demanded a
# dept-<folder> agent and a board lane for each; nothing seeds either.

STRAY = ("client-experience-booking", "founding-member-concierge", "launch-operations",
         "product-production", "rescue-rangers")


def _floor(pz):
    df = pz._load_floor_module()
    nm = df.load_naming_map()
    return df.mandatory_ids(nm) + df.universal_primary_vertical_departments(nm)


def _full_box(pz, tmp_path, chosen=(), extra_dirs=(), skip_agents=(), skip_lanes=()):
    """An interview-complete box whose chosen + floor departments all have a folder,
    a dept-<slug> agent and a board lane, except for the ones named in skip_*."""
    depts = list(dict.fromkeys(list(_floor(pz)) + list(chosen)))
    agents = {"entries": {f"dept-{d}": {} for d in depts if d not in skip_agents}}
    root = _oc_root(tmp_path, agents, depts=tuple(depts) + tuple(extra_dirs))
    ws = os.path.join(root, "workspace")
    with open(os.path.join(ws, "departments.json"), "w") as f:
        json.dump([{"id": f"dept-{d}", "slug": d} for d in chosen or depts], f)
    with open(os.path.join(ws, ".workforce-build-state.json"), "w") as f:
        json.dump({"interviewComplete": True}, f)
    _real_db(str(tmp_path / "home" / "projects" / "command-center" / "mission-control.db"),
             lanes=[d for d in depts if d not in skip_lanes])
    return root


def _prove(pz, root):
    r = pz.prove("LOCAL", "", pz.LocalFS(root))
    return r, r["checks"]["floor_depts_registered_as_agents"], r["checks"]["command_center_board"]


def test_stray_template_folders_warn_not_fail(pz, tmp_path):
    root = _full_box(pz, tmp_path, extra_dirs=STRAY)
    r, a, c = _prove(pz, root)
    assert a["pass"], a["detail"]
    assert c["pass"], c["detail"]
    assert a["required_source"] == "departments.json"
    assert a["stray_template_folders"] == sorted(STRAY)
    assert "stray template folder" in r["warnings"][0]
    for d in STRAY:
        assert os.path.isdir(os.path.join(root, "workspace", "departments", d))  # never deleted


def test_chosen_dept_missing_its_lane_still_fails(pz, tmp_path):
    root = _full_box(pz, tmp_path, chosen=_floor(pz) + ["listings"], skip_lanes=("listings",))
    _, a, c = _prove(pz, root)
    assert a["pass"], a["detail"]
    assert not c["pass"]
    assert c["dept_lanes_missing"] == ["listings"]


def test_chosen_dept_missing_its_agent_still_fails(pz, tmp_path):
    root = _full_box(pz, tmp_path, chosen=_floor(pz) + ["listings"], skip_agents=("listings",))
    _, a, _ = _prove(pz, root)
    assert not a["pass"]
    assert a["files_without_agent"] == ["listings"]


def test_floor_dept_left_out_of_departments_json_is_still_required(pz, tmp_path):
    chosen = [d for d in _floor(pz) if d != "sales"]
    root = _full_box(pz, tmp_path, chosen=chosen, skip_agents=("sales",), skip_lanes=("sales",))
    _, a, c = _prove(pz, root)
    assert a["files_without_agent"] == ["sales"]
    assert c["dept_lanes_missing"] == ["sales"]


def test_legal_compliance_alias_checks_the_canonical_agent(pz, tmp_path):
    # Folder legal-compliance beside legal: lane "legal", agent dept-legal. Both checks
    # judge the SAME canonical department; no dept-legal-compliance is demanded.
    root = _full_box(pz, tmp_path, extra_dirs=("legal-compliance",))
    _, a, c = _prove(pz, root)
    assert a["pass"], a["detail"]
    assert c["pass"], c["detail"]
    assert "legal-compliance" not in a["stray_template_folders"]


def test_legal_compliance_alias_without_canonical_agent_fails(pz, tmp_path):
    root = _full_box(pz, tmp_path, extra_dirs=("legal-compliance",), skip_agents=("legal",))
    _, a, _ = _prove(pz, root)
    assert not a["pass"]
    assert a["files_without_agent"] == ["legal"]


def test_variant_spelling_agent_and_lane_satisfy_the_floor_dept(pz, tmp_path):
    # billing-finance chosen and built under its variant "finance": agent dept-finance,
    # lane "finance". The floor dept is met under the spelling it was built as.
    chosen = ["finance" if d == "billing-finance" else d for d in _floor(pz)]
    root = _full_box(pz, tmp_path, chosen=chosen, skip_agents=("billing-finance",),
                     skip_lanes=("billing-finance",))
    _, a, c = _prove(pz, root)
    assert a["pass"], a["detail"]
    assert c["pass"], c["detail"]


def test_rescue_rangers_folder_is_stray_not_required(pz, tmp_path):
    root = _full_box(pz, tmp_path, extra_dirs=("rescue-rangers",))
    _, a, c = _prove(pz, root)
    assert a["pass"] and c["pass"]
    assert a["stray_template_folders"] == ["rescue-rangers"]


def test_no_chosen_list_never_promotes_a_folder_scan(pz, tmp_path):
    # W2 fix: with no resolvable chosen list NOTHING from the folder scan is a
    # hard requirement — every folder is stray/WARN with a NAMED source.
    # Previously every on-disk folder was promoted to a hard requirement
    # (stray=[]), the chronic phase=7z phantom-FAIL class.
    root = _full_box(pz, tmp_path, extra_dirs=("launch-operations",))
    os.remove(os.path.join(root, "workspace", "departments.json"))
    _, a, c = _prove(pz, root)
    assert a["required_source"] == "no chosen list (folder scan is not the requirement)"
    assert "launch-operations" in a["stray_template_folders"]
    assert a["required_departments"] == []
    assert a["files_without_agent"] == []
    assert a["pass"], a["detail"]

def test_resolver_requires_departments_json_not_just_the_folder(pz, tmp_path):
    # The fall-through that caused the phantom mode: <ws>/departments/ existed
    # without <ws>/departments.json, and the resolver returned it as a company
    # dir anyway. It must resolve ONLY a company dir that carries the artifact.
    root = _full_box(pz, tmp_path)
    ws = os.path.join(root, "workspace")
    with open(os.path.join(ws, "departments.json")) as f:
        artifact = f.read()
    os.remove(os.path.join(ws, "departments.json"))
    fs = pz.LocalFS(root)
    assert pz._resolve_company_dirs(fs, ws, root) == (None, None)
    with open(os.path.join(ws, "departments.json"), "w") as f:
        f.write(artifact)
    assert pz._resolve_company_dirs(fs, ws, root) == (ws, os.path.join(ws, "departments"))

def test_zhc_candidate_without_the_artifact_falls_through(pz, tmp_path):
    # A zero-human-company/<co>/ tree with departments/ but no departments.json
    # must NOT win candidate 1 — it has no chosen artifact and would strand the
    # prover without a chosen list.
    root = _full_box(pz, tmp_path)
    ws = os.path.join(root, "workspace")
    with open(os.path.join(ws, "departments.json")) as f:
        artifact = f.read()
    os.remove(os.path.join(ws, "departments.json"))
    co = os.path.join(ws, "zero-human-company", "co")
    os.makedirs(os.path.join(co, "departments"))
    fs = pz.LocalFS(root)
    assert pz._resolve_company_dirs(fs, ws, root) == (None, None)
    with open(os.path.join(co, "departments.json"), "w") as f:
        f.write(artifact)
    assert pz._resolve_company_dirs(fs, ws, root) == (co, os.path.join(co, "departments"))


# --- core-v1 floor depts: alias map and board department_group folds ---------
# 2026-12-31: prove-zhe demanded standalone agents for department slugs the
# converter had folded into core heads (old taxonomy, client customs, legacy).

HEADS = ("creative-media", "customer-success", "finance-legal", "general",
         "leadership-planning", "marketing-growth", "operations-delivery",
         "personal-assistance", "quality-reliability", "sales-partnerships",
         "technology-automation")


def _core_box(pz, tmp_path, extra_chosen=(), board_groups=None, skip_heads=(),
              roster_model="core-v1"):
    """Interview-complete core-v1 box: all heads registered and their board lanes."""
    shutil.rmtree(tmp_path / "home", ignore_errors=True)  # one fresh box per call
    entries = {f"dept-{h}": {} for h in HEADS if h not in skip_heads}
    chosen = ["marketing"] + list(extra_chosen)
    root = _oc_root(tmp_path, {"entries": entries}, depts=tuple(chosen))
    ws = os.path.join(root, "workspace")
    with open(os.path.join(ws, "departments.json"), "w") as f:
        json.dump([{"id": f"dept-{d}", "slug": d} for d in chosen], f)
    state = {"interviewComplete": True}
    if roster_model:
        state["rosterModel"] = roster_model
    with open(os.path.join(ws, ".workforce-build-state.json"), "w") as f:
        json.dump(state, f)
    lanes = list(HEADS) + (list(board_groups) if board_groups else [])
    groups = None
    if board_groups is not None:
        groups = {h: h for h in HEADS}
        groups.update(board_groups)
    _real_db(str(tmp_path / "home" / "projects" / "command-center" / "mission-control.db"),
             lanes=lanes, groups=groups)
    return root


def test_client_custom_alias_slugs_remap_to_core_heads(pz, tmp_path):
    root = _core_box(pz, tmp_path, extra_chosen=(
        "delivery", "leadership-strategy", "tax", "client-experience"))
    _, a, c = _prove(pz, root)
    assert a["pass"], a["detail"]
    assert c["pass"], c["detail"]
    assert not {"delivery", "leadership-strategy", "tax",
                "client-experience"} & set(a["required_departments"])
    assert {"operations-delivery", "leadership-planning", "finance-legal",
            "customer-success"} <= set(a["required_departments"])
    assert a["stray_template_folders"] == []

    # The alias names the head: a missing head fails by the head's own name.
    root = _core_box(pz, tmp_path, extra_chosen=("delivery",),
                     skip_heads=("operations-delivery",))
    _, a, _ = _prove(pz, root)
    assert not a["pass"] and a["files_without_agent"] == ["operations-delivery"]

    # No core-v1 marker: no alias remap (the old behavior is unchanged).
    root = _core_box(pz, tmp_path, extra_chosen=("delivery",), roster_model=None)
    _, a, _ = _prove(pz, root)
    assert not a["pass"] and "delivery" in a["files_without_agent"]

    # A role-library retired template name is never an alias: fish-audio stays
    # its own requirement unless its own agent exists.
    root = _core_box(pz, tmp_path, extra_chosen=("fish-audio",))
    _, a, _ = _prove(pz, root)
    assert not a["pass"] and a["files_without_agent"] == ["fish-audio"]


OLD_TAXONOMY = {
    "business-development": "sales-partnerships",
    "design-creative": "creative-media",
    "facilities-administration": "operations-delivery",
    "it-security": "quality-reliability",
    "quality-assurance": "quality-reliability",
    "product-engineering": "technology-automation",
    "data-analytics": "leadership-planning",
    "strategy-planning": "leadership-planning",
    "research-development": "leadership-planning",
    "finance-accounting": "finance-legal",
    "risk-management": "finance-legal",
    "corporate-communications": "marketing-growth",
    "customer-success-support": "customer-success",
    "sales-revenue": "sales-partnerships",
}


def test_old_taxonomy_slugs_remap_via_board_department_group(pz, tmp_path):
    root = _core_box(pz, tmp_path, extra_chosen=tuple(OLD_TAXONOMY),
                     board_groups=dict(OLD_TAXONOMY))
    _, a, c = _prove(pz, root)
    assert a["pass"] and c["pass"], a
    assert set(a["required_departments"]) == set(HEADS)
    assert a["stray_template_folders"] == []

    # Missing folded head still fails (the board row only names the head).
    root = _core_box(pz, tmp_path, extra_chosen=tuple(OLD_TAXONOMY),
                     board_groups=dict(OLD_TAXONOMY), skip_heads=("sales-partnerships",))
    _, a, _ = _prove(pz, root)
    assert not a["pass"] and a["files_without_agent"] == ["sales-partnerships"]

    # An unknown department_group value never remaps: the slug stays required.
    root = _core_box(pz, tmp_path, extra_chosen=("business-development",),
                     board_groups={"business-development": "not-a-head"})
    _, a, _ = _prove(pz, root)
    assert not a["pass"] and a["files_without_agent"] == ["business-development"]

    # A board table without department_group leaves the slug required (strict).
    root = _core_box(pz, tmp_path, extra_chosen=("business-development",))
    _, a, _ = _prove(pz, root)
    assert not a["pass"] and a["files_without_agent"] == ["business-development"]


def test_legacy_slugs_remap_via_board_rows_and_fail_without_them(pz, tmp_path):
    legacy = {"client-experience": "customer-success",
              "content": "marketing-growth",
              "speaking-opportunities": "marketing-growth",
              "tech-systems": "technology-automation"}
    root = _core_box(pz, tmp_path, extra_chosen=tuple(legacy), board_groups=legacy)
    _, a, c = _prove(pz, root)
    assert a["pass"] and c["pass"], a
    assert set(a["required_departments"]) == set(HEADS)

    # No board evidence: slugs no shipped alias names still demand their own agent.
    root = _core_box(pz, tmp_path,
                     extra_chosen=("speaking-opportunities", "tech-systems"))
    _, a, _ = _prove(pz, root)
    assert not a["pass"]
    assert a["files_without_agent"] == ["speaking-opportunities", "tech-systems"]


def test_client_owned_department_folder_folded_to_board_head(pz, tmp_path):
    root = _core_box(pz, tmp_path, extra_chosen=("tax-services",),
                     board_groups={"tax-services": "finance-legal"})
    _, a, c = _prove(pz, root)
    assert a["pass"] and c["pass"], a
    assert "tax-services" not in a["required_departments"]
    assert "finance-legal" in a["required_departments"]
    assert "tax-services" not in a["stray_template_folders"]

    # Missing folded head fails; the fold never satisfies the head itself.
    root = _core_box(pz, tmp_path, extra_chosen=("tax-services",),
                     board_groups={"tax-services": "finance-legal"},
                     skip_heads=("finance-legal",))
    _, a, _ = _prove(pz, root)
    assert not a["pass"] and a["files_without_agent"] == ["finance-legal"]

    # No alias or board fold: a custom folder is still its own requirement.
    root = _core_box(pz, tmp_path, extra_chosen=("tax-services",))
    _, a, _ = _prove(pz, root)
    assert not a["pass"] and a["files_without_agent"] == ["tax-services"]


def test_tax_folder_alias_answered_by_finance_legal(pz, tmp_path):
    root = _core_box(pz, tmp_path, extra_chosen=("tax",),
                     board_groups={"tax": "finance-legal"})
    _, a, c = _prove(pz, root)
    assert a["pass"] and c["pass"], a
    assert "tax" not in a["required_departments"]
    assert "finance-legal" in a["required_departments"]
    assert "tax" not in a["stray_template_folders"]
