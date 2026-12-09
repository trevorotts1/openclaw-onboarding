#!/usr/bin/env python3
"""Order Q2 — a shared model is selectable by EVERY agent and subagent.

Trevor, 2026-12-08: "Ergo on the OpenClaw allow list for all agents and
subagents". The audit found the shape that hides: the model sat on the shared
`agents.defaults.models` list, but `main` carried its own 3-entry `models` map
without it, and nothing reported the gap — config validate passes, the model
shows up on the box, and only that one agent is short a model.

The runtime's own precedence (installed 2026.12.5,
dist/model-selection-shared-*.mjs, `resolveConfiguredModelPolicyAllow`):
per-agent `modelPolicy.allow` -> `agents.defaults.modelPolicy.allow` -> the
legacy `agents.defaults.models` key list. A per-agent `models` map is an
ADDITIVE catalog of per-model settings/aliases, never a narrowing list, so it
cannot hide a model.

This test runs the REAL `scripts/verify-model-pins.py` against fixtures:

  * a shared list that holds the model, and every default agent: PASS;
  * the model absent from the shared list: FAIL;
  * an agent whose `modelPolicy.allow` excludes it: FAIL, and names the agent;
  * `provider/*` in `modelPolicy.allow` keeps it selectable: PASS;
  * a per-agent `models` map without it: PASS (additive, not a narrowing list);
  * the shadowing report fires without the flag.

Hermetic: HOME is a temp dir, openclaw is never invoked, no live config read.
Run: python3 tests/unit/q2-ergo-allow-list-every-agent.test.py -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "verify-model-pins.py"
ERGO = "ollama/ergo:cloud"
OTHER = "ollama/glm-5.4:cloud"


def cfg(main_models=None, main_allow=None, shared_has_ergo=True):
    """A box whose shared allow-list carries Ergo, plus an optional private map
    and/or modelPolicy.allow on `main` — the exact audit shape."""
    models = {OTHER: {"params": {}}}
    if shared_has_ergo:
        models[ERGO] = {"params": {"thinking": {"type": "enabled"}}}
    defaults = {
        "models": models,
        "model": {"primary": OTHER, "fallbacks": [ERGO]},
        "subagents": {"model": {"primary": OTHER, "fallbacks": [ERGO]}},
    }
    main = {"model": {"primary": OTHER, "fallbacks": [ERGO]}}
    if main_models is not None:
        main["models"] = {m: {"params": {}} for m in main_models}
    if main_allow is not None:
        main["modelPolicy"] = {"allow": list(main_allow)}
    return {
        "agents": {"defaults": defaults, "entries": {"main": main}},
        "models": {"providers": {"ollama": {"models": [{"id": "ergo:cloud"}]}}},
    }


class ErgoSelectableByEveryAgent(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_script(self, data, *extra):
        p = self.tmp / "openclaw.json"
        p.write_text(json.dumps(data, indent=2))
        env = {k: v for k, v in os.environ.items()
               if k not in ("OC_JSON", "OPENCLAW_CONFIG_PATH")}
        env["HOME"] = str(self.tmp)
        r = subprocess.run([sys.executable, str(SCRIPT), "--config", str(p), "--json", *extra],
                           capture_output=True, text=True, env=env)
        try:
            return r, json.loads(r.stdout)
        except json.JSONDecodeError:
            self.fail(f"not JSON (rc={r.returncode}): {r.stdout!r} {r.stderr!r}")

    # -- every agent can select it ----------------------------------------
    def test_shared_list_holding_the_model_passes_for_every_agent(self):
        r, out = self.run_script(cfg(), "--require-model", ERGO)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(out["required_model_unreachable"], [])

    def test_model_absent_from_the_shared_list_fails(self):
        r, out = self.run_script(cfg(shared_has_ergo=False), "--require-model", ERGO)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertTrue(out["required_model_unreachable"], out)

    # -- a per-agent allow list is the only thing that can narrow ---------
    def test_agent_allow_list_excluding_the_model_fails_and_names_the_agent(self):
        r, out = self.run_script(cfg(main_allow=[OTHER]), "--require-model", ERGO)
        self.assertEqual(r.returncode, 1, r.stdout)
        agents = {row["agent"] for row in out["required_model_unreachable"]}
        self.assertIn("main", agents)

    def test_agent_allow_list_including_the_model_passes(self):
        r, _ = self.run_script(cfg(main_allow=[OTHER, ERGO]), "--require-model", ERGO)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_agent_allow_wildcard_keeps_the_model(self):
        r, _ = self.run_script(cfg(main_allow=[OTHER, "ollama/*"]), "--require-model", ERGO)
        self.assertEqual(r.returncode, 0, r.stdout)

    # -- a private models map is additive, never a narrowing list ---------
    def test_private_models_map_without_it_still_passes(self):
        r, out = self.run_script(cfg(main_models=["openai/gpt-5.6-terra"]), "--require-model", ERGO)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(out["required_model_unreachable"], [])

    # -- the report, with no --require-model ------------------------------
    def test_shadowing_reported_without_the_flag(self):
        r, out = self.run_script(cfg(main_allow=[OTHER]))
        self.assertEqual(r.returncode, 0, "a shadow is a warning, not a fatal pin")
        rows = {(row["agent"], row["model"]) for row in out["shadowed_shared"]}
        self.assertIn(("main", ERGO), rows)

    def test_no_shadowing_on_a_clean_box(self):
        _r, out = self.run_script(cfg())
        self.assertEqual(out["shadowed_shared"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
