#!/usr/bin/env python3
"""G1 reasoning guard + addenda tests (temp fixtures only, no live config).

Covers: per-agent catalog regeneration from openclaw.json providers
(stale provider blocks / stale model ids dropped, missing providers added,
unknown fields inside surviving entries preserved), ollama 4-level plugin
exception (checker PASS, ensure no-op byte-identical), non-ollama missing
xhigh (checker FAIL, ensure restores), serializer idempotency.
"""
import json, os, subprocess, sys, tempfile

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
SCRIPT = os.path.join(ROOT, "scripts", "ensure-reasoning-levels.py")
FAILURES = []

def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " " + extra))
    if not cond:
        FAILURES.append(name)

def run(*args):
    return subprocess.run([sys.executable, "-I", SCRIPT, *args],
                          capture_output=True, text=True)

def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, indent=2); f.write("\n")

def model(mid, efforts, **extra):
    m = {"id": mid, "name": mid, "reasoning": True, "input": ["text"],
         "contextWindow": 131072, "maxTokens": 8192,
         "compat": {"supportedReasoningEfforts": list(efforts)}}
    m.update(extra); return m

FIVE = ["low", "medium", "high", "xhigh", "max"]
FOUR = ["low", "medium", "high", "max"]

def global_cfg():
    return {"models": {"mode": "replace", "providers": {
        "deepseek": {"baseUrl": "https://example.invalid/deepseek", "api": "openai-completions",
                     "models": [model("deepseek-flash", FIVE)]},
        "agnes": {"baseUrl": "https://example.invalid/agnes", "api": "openai-completions",
                  "models": [model("agnes-3.0-flash", FIVE)]},
        "9router": {"baseUrl": "https://example.invalid/9r", "api": "openai-completions",
                    "models": [model("oc-current", FIVE)]},
        "ollama": {"baseUrl": "http://127.0.0.1:11434", "api": "ollama",
                   "models": [model("kimi-k3:cloud", FOUR)]},
    }}}

def stale_catalog(glob):
    """Catalog with stale provider, stale model ids, one surviving entry
    carrying an unknown field, and a missing deepseek provider."""
    dead = model("agnes-2.5-flash", FIVE)
    live = model("agnes-3.0-flash", FIVE, **{"x-custom-note": "keep-me"})
    old9 = model("oc-old-9router-id", FIVE)
    return {"providers": {
        "alibaba-token-plan": {"baseUrl": "https://example.invalid/ali", "api": "openai-completions",
                               "models": [model("qwen-old", FIVE)]},
        "agnes": {"baseUrl": "https://example.invalid/agnes-stale", "api": "openai-completions",
                  "models": [dead, live], "x-url-note": "survivor-field"},
        "9router": {"baseUrl": "https://example.invalid/9r", "api": "openai-completions",
                    "models": [old9]},
        "ollama": {"baseUrl": "http://127.0.0.1:11434", "api": "ollama",
                   "models": [model("kimi-k3:cloud", FOUR)]},
    }}

def main():
    if not os.path.exists(SCRIPT):
        check("script exists", False, SCRIPT); return 1
    with tempfile.TemporaryDirectory() as td:
        oc = os.path.join(td, "openclaw.json"); write(oc, global_cfg())
        cat_dir = os.path.join(td, "agents", "main", "agent")
        cat = os.path.join(cat_dir, "models.json"); write(cat, stale_catalog(global_cfg()))

        r = run("--config", oc, "--agents-root", os.path.join(td, "agents"), "--check")
        check("stale catalog: checker FAILs before ensure", r.returncode == 1, r.stdout + r.stderr)

        r = run("--config", oc, "--agents-root", os.path.join(td, "agents"))
        check("regenerate exits 0", r.returncode == 0, r.stdout + r.stderr)
        out = json.load(open(cat)); provs = out["providers"]
        check("stale provider alibaba-token-plan dropped",
              "alibaba-token-plan" not in provs, str(sorted(provs)))
        check("missing deepseek provider regenerated", "deepseek" in provs)
        ids = {p: [m["id"] for m in v.get("models", [])] for p, v in provs.items()}
        check("provider set == global providers exactly",
              set(provs) == set(global_cfg()["models"]["providers"]), str(sorted(provs)))
        check("stale agnes-2.5 dropped, agnes-3.0 kept",
              ids.get("agnes") == ["agnes-3.0-flash"], str(ids))
        check("old 9router id dropped, current id present",
              ids.get("9router") == ["oc-current"], str(ids))
        ag = provs["agnes"]["models"][0]
        check("unknown field inside surviving entry preserved",
              ag.get("x-custom-note") == "keep-me", str(ag.get("x-custom-note")))
        check("unknown provider-level field of survivor preserved",
              provs["agnes"].get("x-url-note") == "survivor-field")
        check("global baseUrl wins for surviving provider",
              provs["agnes"].get("baseUrl") == "https://example.invalid/agnes")
        check("ollama entry stays 4 levels (no xhigh written)",
              provs["ollama"]["models"][0]["compat"]["supportedReasoningEfforts"] == FOUR)

        first = open(cat, "rb").read()
        r = run("--config", oc, "--agents-root", os.path.join(td, "agents"))
        check("ensure idempotent: second run byte-identical",
              r.returncode == 0 and open(cat, "rb").read() == first, r.stdout + r.stderr)
        r = run("--config", oc, "--agents-root", os.path.join(td, "agents"), "--check")
        check("regenerated catalog: checker PASS (ollama 4-level accepted)", r.returncode == 0,
              r.stdout + r.stderr)
        check("ollama plugin-limit line logged once",
              "ollama plugin hard-codes" in r.stdout, r.stdout)

        # Non-ollama missing xhigh -> FAIL, then ensure restores.
        out["providers"]["deepseek"]["models"][0]["compat"]["supportedReasoningEfforts"] = FOUR
        write(cat, out)
        r = run("--config", oc, "--agents-root", os.path.join(td, "agents"), "--check")
        check("non-ollama missing xhigh: checker FAIL", r.returncode == 1, r.stdout + r.stderr)
        r = run("--config", oc, "--agents-root", os.path.join(td, "agents"))
        fixed = json.load(open(cat))["providers"]["deepseek"]["models"][0]
        check("ensure restores xhigh for non-ollama",
              fixed["compat"]["supportedReasoningEfforts"] == FIVE, r.stdout + r.stderr)

        # Serializer round-trip: hand-formatted catalog stays byte-identical on no-op run.
        r = run("--config", oc, "--agents-root", os.path.join(td, "agents"))
        again = open(cat, "rb").read()
        r2 = run("--config", oc, "--agents-root", os.path.join(td, "agents"))
        check("clean catalog: ensure is byte-identical no-op",
              r2.returncode == 0 and open(cat, "rb").read() == again)

    print(f"\n{len(FAILURES)} failure(s)" + (": " + ", ".join(FAILURES) if FAILURES else ""))
    return 1 if FAILURES else 0

if __name__ == "__main__":
    sys.exit(main())
