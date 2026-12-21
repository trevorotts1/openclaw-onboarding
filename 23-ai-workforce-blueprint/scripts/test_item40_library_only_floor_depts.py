#!/usr/bin/env python3
"""Item 40/45: on a core-v1 box a library_only specialty satisfies via its group head.

Stephanie Wall (and LeAnne Dolce) listed client-experience-booking,
founding-member-concierge, launch-operations, product-production in
departments.json; the converter retired their dept-<slug> agents. The head
(customer-success / operations-delivery) must satisfy them; a slug in no group
must still fail by its own name.
Run: python3 -I test_item40_library_only_floor_depts.py
"""
import importlib.util, json, pathlib, tempfile

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("pz_i40", HERE / "prove-zhe.py")
pz = importlib.util.module_from_spec(spec); spec.loader.exec_module(pz)

FOUR = ["client-experience-booking", "founding-member-concierge",
        "launch-operations", "product-production"]
ALL = ["creative-media", "customer-success", "finance-legal", "general",
       "leadership-planning", "marketing-growth", "operations-delivery",
       "personal-assistance", "quality-reliability", "sales-partnerships",
       "technology-automation"]
HEADS = ["dept-" + h for h in ALL]


def run(chosen, agents):
    with tempfile.TemporaryDirectory() as td:
        oc = pathlib.Path(td) / ".openclaw"; ws = oc / "workspace"
        comp = ws / "zero-human-company" / "acme"; (comp / "departments").mkdir(parents=True)
        for d in ALL:
            (ws / "departments" / d / "general-task").mkdir(parents=True, exist_ok=True)
        (comp / "departments.json").write_text(json.dumps(chosen))
        state = {"interviewComplete": True, "rosterModel": "core-v1"}
        (ws / ".workforce-build-state.json").write_text(json.dumps(state))
        (oc / "openclaw.json").write_text(json.dumps({"agents": {"entries": {a: {} for a in agents}}}))
        fs = pz.LocalFS(str(oc))
        folders = pz.discover_departments(fs, str(oc), str(ws), state)
        req, _src, _stray = pz.required_departments(fs, str(oc), str(ws), state, folders)
        return pz.check_depts_registered(fs, str(oc), pz.load_openclaw_config(fs, str(oc)), req, str(ws), state)


def check(label, chosen, agents, ok, missing=None):
    r = run(chosen, agents)
    assert r["pass"] is ok, (label, r)
    if missing is not None:
        assert set(r["files_without_agent"]) == set(missing), (label, r)


# Stephanie Wall's four: the heads satisfy them, no dept-<slug> agent needed.
check("stephanie", FOUR, HEADS + ["main"], True)
# LeAnne Dolce's four (same slugs, different box): same result with extra live agents.
check("leanne", FOUR + ["account-management"], HEADS + ["dept-presentations", "main"], True)
# Head agent missing -> still fails, naming the head not the specialty.
check("head-missing", FOUR, [h for h in HEADS if h != "dept-operations-delivery"] + ["main"], False, ["operations-delivery"])
# A slug in no group and with no own agent still fails by its own name.
check("no-group", FOUR + ["fish-audio"], HEADS + ["main"], False, ["fish-audio"])
print("test_item40_library_only_floor_depts PASS")
