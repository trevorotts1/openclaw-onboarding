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

def run(marker, agents, chosen):
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td); oc = root/".openclaw"; ws = oc/"workspace"
        comp = ws/"zero-human-company"/"acme"; (comp/"departments").mkdir(parents=True)
        for d in HEADS:
            (ws/"departments"/d/"general-task").mkdir(parents=True, exist_ok=True)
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

print("test-blocker-b1-zhe-roster PASS")
