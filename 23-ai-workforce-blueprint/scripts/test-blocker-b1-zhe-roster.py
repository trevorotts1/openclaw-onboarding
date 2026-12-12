#!/usr/bin/env python3
"""B1: prove-zhe floor gate accepts consolidated (core-v1) head roster.

Final2 shape: rosterModel=core-v1 box, departments.json + floor name the 26
old specialties, agents.entries holds only the 11 heads (+kept three).
Before fix: 26 required depts not registered (phase 7z prove-zhe rc=1).
After: heads required; missing head / custom dept still fails by name;
no-marker box behavior unchanged.
Run: python3 -I test-blocker-b1-zhe-roster.py
"""
import importlib.util, json, os, pathlib, sys, tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("pz_b1", HERE / "prove-zhe.py")
pz = importlib.util.module_from_spec(spec); spec.loader.exec_module(pz)

import department_layout as _layout  # noqa: E402  (HERE already on sys.path)

HEADS = ["creative-media","customer-success","finance-legal","general",
         "leadership-planning","marketing-growth","operations-delivery",
         "personal-assistance","quality-reliability","sales-partnerships",
         "technology-automation"]
CHOSEN = ["account-management","app-development","audio","bugs","communications",
          "crm","customer-support","engineering","funnels","graphics","healer",
          "legal","marketing","sales","billing-finance","web-development",
          "research","social-media","paid-advertisement","personal-assistant",
          "general-task","project-architecture-office","quality-control",
          "master-orchestrator","presentations","podcast"]

def run(marker, agents, chosen, layout="heads"):
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td); oc = root/".openclaw"; ws = oc/"workspace"
        comp = ws/"zero-human-company"/"acme"; (comp/"departments").mkdir(parents=True)
        if layout == "heads":
            for d in HEADS:
                (ws/"departments"/d/"general-task").mkdir(parents=True, exist_ok=True)
        elif layout == "flat":
            for s in ALL30:
                (ws/"departments"/s).mkdir(parents=True, exist_ok=True)
        elif layout == "nested":
            for s in ALL30:
                (ws/"departments"/_layout.department_of(s)/s).mkdir(
                    parents=True, exist_ok=True)
        else:
            raise ValueError(layout)
        (comp/"departments.json").write_text(json.dumps(chosen))
        state = {"interviewComplete": True}
        if marker: state["rosterModel"] = marker
        (ws/".workforce-build-state.json").write_text(json.dumps(state))
        (oc/"openclaw.json").write_text(json.dumps(
            {"agents": {"entries": {a: {} for a in agents}}}))
        fs = pz.LocalFS(str(oc))
        folders = pz.discover_departments(fs, str(oc), str(ws), state)
        required, _src, _stray = pz.required_departments(fs, str(oc), str(ws), state, folders)
        return pz.check_depts_registered(fs, str(oc),
            pz.load_openclaw_config(fs, str(oc)), required, str(ws), state)

ALL30 = CHOSEN + ["logistics-fulfillment","openclaw-maintenance",
        "scheduling-dispatch","video"]

head_agents = ["dept-"+h for h in HEADS] + [
    "dept-presentations", "dept-podcast", "dept-master-orchestrator", "main"]

r = run("core-v1", head_agents, CHOSEN)
assert r["pass"], r
assert set(r["required_departments"]) == set(HEADS), r["required_departments"]

r = run(None, head_agents, CHOSEN)
assert not r["pass"] and len(r["files_without_agent"]) == 26, r

r = run("core-v1", [a for a in head_agents if a != "dept-marketing-growth"], CHOSEN)
assert not r["pass"] and r["files_without_agent"] == ["marketing-growth"], r

r = run("core-v1", head_agents, CHOSEN + ["fish-audio"])
assert not r["pass"] and r["files_without_agent"] == ["fish-audio"], r

old = ["dept-"+c for c in CHOSEN + ["logistics-fulfillment","openclaw-maintenance",
        "scheduling-dispatch","video"]]
r = run(None, old, CHOSEN)
assert r["pass"], r

# QC FAIL regression: all specialty agents but zero heads must FAIL (lists heads).
specialty_agents = ["dept-"+c for c in CHOSEN + ["logistics-fulfillment",
    "openclaw-maintenance","scheduling-dispatch","video","main"]]
r = run("core-v1", specialty_agents, CHOSEN)
assert not r["pass"], r
assert "general" not in r["files_without_agent"]  # dept-general-task folds; dept-general kept-three
assert set(HEADS) - {"general"} == set(r["files_without_agent"]), r
assert "dept-account-management" in specialty_agents
assert "customer-success" in r["files_without_agent"], r

# One missing head FAILs even when its folded specialty agents are present.
cs_specialties = ["dept-account-management","dept-customer-support"]
one_missing = [a for a in head_agents if a != "dept-customer-success"] + cs_specialties
r = run("core-v1", one_missing, CHOSEN)
assert not r["pass"] and r["files_without_agent"] == ["customer-success"], r

# Any-single-specialty-alone must not satisfy its head.
r = run("core-v1", ["dept-account-management","main"], CHOSEN)
assert not r["pass"] and "customer-success" in r["files_without_agent"], r

# Custom dept with its agent still passes on core-v1 (no-head custom unchanged).
r = run("core-v1", head_agents + ["dept-fish-audio"], CHOSEN + ["fish-audio"])
assert r["pass"], r

# FIX2 (QC round2): real folder layouts yield SPECIALTY slugs, so the folder
# join must not re-add them to required[head]. Flat departments/<specialty>/
# and nested departments/<head>/<specialty>/ both false-greened at 822b0667.
specialty_agents = ["dept-"+c for c in ALL30 + ["main"]]
for layout in ("flat", "nested"):
    r = run("core-v1", specialty_agents, CHOSEN, layout)
    assert not r["pass"], (layout, r)
    assert "general" not in r["files_without_agent"], (layout, r)
    assert set(HEADS) - {"general"} == set(r["files_without_agent"]), (layout, r)

    one_missing = [a for a in head_agents if a != "dept-customer-success"] + cs_specialties
    r = run("core-v1", one_missing, CHOSEN, layout)
    assert not r["pass"] and r["files_without_agent"] == ["customer-success"], (layout, r)

    r = run("core-v1", ["dept-account-management", "main"], CHOSEN, layout)
    assert not r["pass"] and "customer-success" in r["files_without_agent"], (layout, r)

    r = run("core-v1", head_agents, CHOSEN, layout)
    assert r["pass"], (layout, r)

print("test-blocker-b1-zhe-roster PASS")
