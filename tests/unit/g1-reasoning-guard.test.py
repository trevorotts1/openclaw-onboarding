#!/usr/bin/env python3
"""G1 reasoning guard: stripped entries restored, full entries untouched.

Run: python3 -I tests/unit/g1-reasoning-guard.test.py
"""
import hashlib, importlib.util, json, subprocess, sys, tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("ensure_reasoning", REPO / "scripts" / "ensure-reasoning.py")
er = importlib.util.module_from_spec(spec); spec.loader.exec_module(er)
LV = ["low", "medium", "high", "xhigh", "max"]


def full(mid, **kw):
    d = {"id": mid, "reasoning": True, "contextWindow": 1048576, "maxTokens": 65536,
         "compat": {"supportsReasoningEffort": True, "supportedReasoningEfforts": list(LV)}}
    d.update(kw); return d


checks = 0
def ok(cond, msg):
    global checks; checks += 1
    assert cond, msg


def box(tmp, cfg, catalogs=None, metadata=None):
    root = Path(tmp); (root / "openclaw.json").write_text(json.dumps(cfg, indent=2) + chr(10))
    for aid, doc in (catalogs or {}).items():
        d = root / "agents" / aid; d.mkdir(parents=True, exist_ok=True)
        (d / "models.json").write_text(json.dumps(doc, indent=2) + chr(10))
    mp = None
    if metadata is not None:
        mp = root / "metadata.json"; mp.write_text(json.dumps(metadata))
    return root, mp


def run(root, mp=None, *extra):
    cmd = [sys.executable, "-I", str(REPO / "scripts" / "ensure-reasoning.py"), "--root", str(root), *extra]
    if mp: cmd += ["--metadata", str(mp)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


# 1. stripped entries restored from fixture metadata; unknown field survives
with tempfile.TemporaryDirectory() as td:
    cfg = {"models": {"mode": "replace", "providers": {
        "deepseek": {"models": [{"id": "deepseek-flash", "customKeep": "yes"}]},
        "ollama": {"models": [{"id": "m1", "contextWindow": 128000, "compat": {"supportedReasoningEfforts": ["low", "high"]}}]},
        "google": {"models": [{"id": "gemini-embedding-2", "contextWindow": 2048}]},
    }}, "agents": {"defaults": {"model": {"primary": "deepseek/deepseek-flash", "fallbacks": ["ollama/m1"]}}, "entries": {}}}
    meta = {"providers": {"deepseek": {"models": [{"id": "deepseek-flash", "contextWindow": 1048576, "maxTokens": 393216}]}}}
    root, mp = box(td, cfg, metadata=meta)
    rc, out = run(root, mp)
    got = json.loads((root / "openclaw.json").read_text())
    ds = got["models"]["providers"]["deepseek"]["models"][0]
    ok(rc == 0, out); ok(ds["reasoning"] is True, ds); ok(ds["customKeep"] == "yes", ds)
    ok(ds["contextWindow"] == 1048576, ds); ok(set(LV) <= set(ds["compat"]["supportedReasoningEfforts"]), ds)
    ol = got["models"]["providers"]["ollama"]["models"][0]
    ok(ol["reasoning"] is True and {"low", "medium", "high", "max"} <= set(ol["compat"]["supportedReasoningEfforts"]) and "xhigh" not in ol["compat"]["supportedReasoningEfforts"], ol)
    ok(ol["contextWindow"] == 128000, "existing window never overwritten: %s" % ol)
    ok(got["models"]["providers"]["google"]["models"][0] == {"id": "gemini-embedding-2", "contextWindow": 2048}, "skip provider untouched")
    # idempotent: second run 0 fixes, byte-identical
    before = (root / "openclaw.json").read_bytes()
    rc2, out2 = run(root, mp)
    ok(rc2 == 0 and "0 fixes" in out2, out2); ok((root / "openclaw.json").read_bytes() == before, "byte-identical second run")

# 2. full entries byte-identical after ensure (config + catalog)
with tempfile.TemporaryDirectory() as td:
    cfg = {"models": {"providers": {"deepseek": {"models": [full("deepseek-flash", custom="keep")]}}},
           "agents": {"defaults": {"model": "deepseek/deepseek-flash"}, "entries": {}}}
    # Catalog running the shipping path (merge step 1 + regen step 2):
    # regen copies the config entry verbatim (global wins), so the clean
    # catalog here carries the same custom field as the config row.
    cat = {"providers": {"deepseek": {"models": [full("deepseek-flash", custom="keep")]}}}
    root, _ = box(td, cfg, {"main": cat})
    b1 = (root / "openclaw.json").read_bytes(); b2 = (root / "agents" / "main" / "models.json").read_bytes()
    rc, out = run(root)
    ok(rc == 0 and "0 fixes" in out, out)
    ok((root / "openclaw.json").read_bytes() == b1, "config byte-identical")
    ok((root / "agents" / "main" / "models.json").read_bytes() == b2, "catalog byte-identical")

# 3. unresolvable window: never invents 128000; --check fails naming model
with tempfile.TemporaryDirectory() as td:
    cfg = {"models": {"providers": {"mystery": {"models": [{"id": "mystery-1"}]}}}, "agents": {"entries": {}}}
    root, _ = box(td, cfg)
    rc, out = run(root, None, "--check")
    ok(rc == 1 and "mystery/mystery-1" in out, out)
    rc2, _o = run(root)
    got = json.loads((root / "openclaw.json").read_text())
    ok(got["models"]["providers"]["mystery"]["models"][0].get("contextWindow") in (None,), "no invented window")
    ok(rc2 == 1, "gaps remain rc1")

# 4. catalog completeness: chain providers copied into per-agent file
with tempfile.TemporaryDirectory() as td:
    cfg = {"models": {"mode": "replace", "providers": {
        "deepseek": {"models": [full("deepseek-flash")]},
        "ollama": {"models": [full("m1")]},
        "openrouter": {"models": [full("or/m1")]},
        "agnes": {"models": [full("agnes-3.0-flash")]},
    }}, "agents": {"defaults": {"model": {"primary": "deepseek/deepseek-flash", "fallbacks": ["agnes/agnes-3.0-flash", "ollama/m1", "openrouter/or/m1"]}}, "entries": {}}}
    cat = {"providers": {"agnes": {"apiKey": "REDACTED-FIXTURE", "models": [full("agnes-3.0-flash")]}}}
    root, _ = box(td, cfg, {"dept-x": cat})
    rc, out = run(root)
    got = json.loads((root / "agents" / "dept-x" / "models.json").read_text())
    ok(rc == 0, out)
    ok(set(got["providers"]) >= {"deepseek", "ollama", "openrouter", "agnes"}, sorted(got["providers"]))
    ok(got["providers"]["agnes"]["apiKey"] == "REDACTED-FIXTURE", "existing provider block preserved")

# 5. converter _put_entry merge: existing model/thinking/custom fields survive
spec2 = importlib.util.spec_from_file_location("convert", REPO / "23-ai-workforce-blueprint" / "scripts" / "core-company-convert.py")
conv = importlib.util.module_from_spec(spec2); spec2.loader.exec_module(conv)
cfg2 = {"agents": {"entries": {"dept-x": {"id": "dept-x", "name": "Old", "model": {"primary": "deepseek/deepseek-flash"}, "thinkingDefault": "max", "customField": 7}}}}
conv._put_entry(cfg2, "dept-x", {"name": "New", "workspace": "/tmp/ws"})
e = cfg2["agents"]["entries"]["dept-x"]
ok(e["model"]["primary"] == "deepseek/deepseek-flash" and e["thinkingDefault"] == "max" and e["customField"] == 7 and e["name"] == "New", e)

# 6. ready-check gate names stripped models (unit-level via helper reuse shape)
# covered end-to-end by ready-check snapshot test suite; here assert module import clean.
ok(hasattr(er, "missing_of") and er.missing_of({"id": "x"}) == ["reasoning", "levels", "contextWindow"], "missing_of shape")

print("G1-REASONING-GUARD: PASS (%d checks)" % checks)
