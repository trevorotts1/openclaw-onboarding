#!/usr/bin/env python3
"""G1 fix tests: shipping-path regeneration + agentDir catalog resolution.

Covers (temp fixtures only, no live config):
  A. updater END-step shape (ensure-reasoning.py then
     ensure-reasoning-levels.py against the same temp root, exactly as
     update-skills.sh / apply-fleet-standards.sh invoke them):
     stale alibaba-token-plan + agnes-2.5 gone, chain providers present,
     agentDir catalog regenerated + checked. Base FAIL / head PASS.
  B. default-layout fixture: entry agentDir set, agents/<id>/models.json
     clean decoy, agentDir catalog stripped [low] -> ensure --check and
     ready-check FAIL naming the model; regen fixes the agentDir file.
  C. openclaw.json merge-preserve: unknown fields on surviving entries
     preserved through the step-1 merge; providers absent from the global
     config are NOT resurrected into catalogs.
  D. ollama exception end-to-end (4 levels accepted, no xhigh written).

Run: python3 -I tests/unit/test_g1_agentdir_shipping.py
Base scripts: G1_BASE_DIR env points at a dir holding the pre-fix
ensure-reasoning.py / ensure-reasoning-levels.py / ready-check.py
(rejecting the wiring cases A/B). Absent env: head scripts only.
"""
import json, os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
LV = ["low", "medium", "high", "xhigh", "max"]
FOUR = ["low", "medium", "high", "max"]
FAILURES = []
BASE = Path(os.environ["G1_BASE_DIR"]) if os.environ.get("G1_BASE_DIR") else None


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " :: " + str(extra)[:600]))
    if not cond:
        FAILURES.append(name)


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2) + "\n")


def model(mid, efforts, **extra):
    m = {"id": mid, "name": mid, "reasoning": True, "input": ["text"],
         "contextWindow": 1048576, "maxTokens": 65536,
         "compat": {"supportedReasoningEfforts": list(efforts)}}
    m.update(extra)
    return m


def run_script(script, *args):
    r = subprocess.run([sys.executable, "-I", str(script), *args],
                       capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def global_cfg(agent_dir=None):
    cfg = {"models": {"mode": "replace", "providers": {
        "deepseek": {"baseUrl": "https://example.invalid/deepseek", "api": "openai-completions",
                     "models": [model("deepseek-flash", LV)]},
        "agnes": {"baseUrl": "https://example.invalid/agnes", "api": "openai-completions",
                  "models": [model("agnes-3.0-flash", LV, **{"x-custom-note": "keep"})]},
        "ollama": {"baseUrl": "http://127.0.0.1:11434", "api": "ollama",
                   "models": [model("kimi-k3:cloud", FOUR)]},
    }}, "agents": {"defaults": {"model": {"primary": "deepseek/deepseek-flash",
                                          "fallbacks": ["agnes/agnes-3.0-flash", "ollama/kimi-k3:cloud"]}},
                   "entries": {}}}
    if agent_dir:
        cfg["agents"]["entries"]["dept-presentations"] = {"agentDir": str(agent_dir)}
    return cfg


def stale_catalog():
    return {"providers": {
        "alibaba-token-plan": {"baseUrl": "https://example.invalid/ali",
                               "models": [model("qwen-old", LV)]},
        "agnes": {"baseUrl": "https://example.invalid/agnes-stale",
                  "models": [model("agnes-2.5-flash", LV),
                             model("agnes-3.0-flash", LV, **{"x-custom-note": "keep"})]},
        "ollama": {"baseUrl": "http://127.0.0.1:11434",
                   "models": [model("kimi-k3:cloud", FOUR)]},
    }}


def shipping_step(root, scripts_dir):
    """Updater END step, verbatim shape: merge helper, then regen helper."""
    rc1, out1 = run_script(scripts_dir / "ensure-reasoning.py", "--root", str(root))
    rc2, out2 = run_script(scripts_dir / "ensure-reasoning-levels.py",
                           "--config", str(root / "openclaw.json"),
                           "--agents-root", str(root / "agents"))
    return rc1, rc2, out1 + out2


def case_a(scripts_dir, label):
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        write(root / "openclaw.json", global_cfg())
        cat = root / "agents" / "dept-presentations" / "agent" / "models.json"
        write(cat, stale_catalog())
        rc1, rc2, out = shipping_step(root, scripts_dir)
        doc = json.loads(cat.read_text())
        provs = doc.get("providers") or {}
        ids = {p: [m.get("id") for m in v.get("models") or []] for p, v in provs.items()}
        ok = (rc1 == 0 and rc2 == 0 and "alibaba-token-plan" not in provs
              and ids.get("agnes") == ["agnes-3.0-flash"]
              and "deepseek" in provs and "ollama" in provs)
        check("%s A: shipping step regen drops stale (alibaba/agnes-2.5 gone, chain present)" % label, ok, out)
        ag = (provs.get("agnes", {}).get("models") or [{}])[0]
        check("%s A: unknown field in surviving entry preserved" % label,
              ag.get("x-custom-note") == "keep", str(ag))
        ol = (provs.get("ollama", {}).get("models") or [{}])[0]
        check("%s A: ollama stays 4 levels (no xhigh)" % label,
              ol.get("compat", {}).get("supportedReasoningEfforts") == FOUR, str(ol))
        rc3, out3 = run_script(scripts_dir / "ensure-reasoning-levels.py",
                               "--config", str(root / "openclaw.json"),
                               "--agents-root", str(root / "agents"), "--check")
        check("%s A: regen --check PASS after shipping step" % label, rc3 == 0, out3)


def case_b(scripts_dir, label, expect_fail):
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        agent_dir = root / "agents" / "dept-presentations" / "agent"
        write(root / "openclaw.json", global_cfg(agent_dir=agent_dir))
        # Clean decoy at the default-layout read path.
        write(root / "agents" / "dept-presentations" / "models.json",
              {"providers": {"deepseek": {"models": [model("deepseek-flash", LV)]}}})
        # Real agentDir catalog stripped to [low].
        real = agent_dir / "models.json"
        write(real, {"providers": {"deepseek": {"models": [model("deepseek-flash", ["low"])]}}})
        rc, out = run_script(scripts_dir / "ensure-reasoning.py", "--root", str(root), "--check")
        named = "deepseek-flash" in out and ("levels" in out)
        if expect_fail:
            check("%s B: ensure --check FAILs naming stripped agentDir model" % label,
                  rc == 1 and named, "rc=%s %s" % (rc, out))
        else:
            # Base reads only the clean decoy: rc1 comes from the decoy
            # missing chain providers, never from the stripped agentDir
            # model -- deepseek-flash levels must NOT be named.
            check("%s B: ensure --check blind to stripped agentDir model on base" % label,
                  not named and "deepseek-flash" not in out, "rc=%s %s" % (rc, out))
        # ready-check verify against a fresh snapshot of this root.
        snap = root / "snap.json"
        rc_s, out_s = run_script(scripts_dir / "ready-check.py", "snapshot",
                                 "--out", str(snap), "--root", str(root))
        rc_v, out_v = run_script(scripts_dir / "ready-check.py", "verify",
                                 "--before", str(snap), "--root", str(root))
        if expect_fail:
            check("%s B: ready-check FAILs naming stripped agentDir model" % label,
                  rc_v == 1 and "deepseek-flash" in out_v and "5 reasoning" in out_v,
                  "rc=%s %s %s" % (rc_v, out_s, out_v))
        else:
            check("%s B: ready-check does not name agentDir model on base" % label,
                  "deepseek-flash" not in out_v, out_v)
        if not expect_fail:
            return
        # Regen fixes the agentDir file (shipping step), decoy untouched.
        decoy_before = (root / "agents" / "dept-presentations" / "models.json").read_bytes()
        rc1, rc2, out2 = shipping_step(root, scripts_dir)
        doc = json.loads(real.read_text())
        ds = ((doc.get("providers") or {}).get("deepseek", {}).get("models") or [{}])[0]
        check("%s B: regen fixes agentDir catalog (five levels, chain providers)" % label,
              rc1 == 0 and rc2 == 0
              and ds.get("compat", {}).get("supportedReasoningEfforts") == LV
              and set((doc.get("providers") or {}).keys())
                  == {"deepseek", "agnes", "ollama"},
              "rc=%s/%s %s %s" % (rc1, rc2, out2, doc))
        check("%s B: clean decoy not regenerated (agentDir wins)" % label,
              (root / "agents" / "dept-presentations" / "models.json").read_bytes() == decoy_before)
        rc3, out3 = run_script(scripts_dir / "ensure-reasoning.py", "--root", str(root), "--check")
        check("%s B: ensure --check PASS after regen" % label, rc3 == 0, out3)


def case_c(scripts_dir, label):
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cfg = global_cfg()
        cfg["models"]["providers"]["deepseek"]["models"][0]["x-keep"] = "global-survivor"
        cfg["models"]["providers"]["deepseek"]["models"][0].pop("reasoning", None)
        write(root / "openclaw.json", cfg)
        cat = root / "agents" / "main" / "models.json"
        write(cat, stale_catalog())
        rc1, rc2, out = shipping_step(root, scripts_dir)
        got = json.loads((root / "openclaw.json").read_text())
        ds = got["models"]["providers"]["deepseek"]["models"][0]
        catdoc = json.loads(cat.read_text())
        ok = (rc1 == 0 and rc2 == 0 and ds.get("x-keep") == "global-survivor"
              and ds.get("reasoning") is True
              and "alibaba-token-plan" not in (catdoc.get("providers") or {}))
        check("%s C: openclaw.json merge-preserve + catalog regen split holds" % label, ok, out)


case_a(SCRIPTS, "head")
case_b(SCRIPTS, "head", expect_fail=True)
case_c(SCRIPTS, "head")
if BASE is not None:
    for name in ("ensure-reasoning.py", "ensure-reasoning-levels.py", "ready-check.py"):
        check("base script present: %s" % name, (BASE / name).is_file(), str(BASE / name))
    case_a(BASE, "base")
    case_b(BASE, "base", expect_fail=False)

print("\n%d failure(s)%s" % (len(FAILURES), ": " + ", ".join(FAILURES) if FAILURES else ""))
sys.exit(1 if FAILURES else 0)
