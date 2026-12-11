#!/usr/bin/env bash
# Folded from .github/workflows/wfc-d08-heldout.yml (job wfc-d08-heldout). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: wfc-d08-heldout
( # step: Repo guard (fixture and test present, shaped, compilable)
echo "--- step: "'Repo guard (fixture and test present, shaped, compilable)'
set -e
fg_step='Repo guard (fixture and test present, shaped, compilable)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-d08-heldout: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export PYTHONDONTWRITEBYTECODE=1
export OPENCLAW_ROUTING_NO_RECORD=1
set -euo pipefail
unset JEV_API_KEY JEV_TYPESAFE_API_KEY OPENROUTER_KEY OPENROUTER_API_KEY TYPESAFE_API_KEY DIRECT_KEY
python3 -I - <<'PY'
import json, sys
from pathlib import Path

fixture = Path("23-ai-workforce-blueprint/scripts/fixtures/eval-route500.fixture.json")
test = Path("23-ai-workforce-blueprint/scripts/test_wfc_jev_heldout_floor.py")
bridge = Path("shared-utils/decision-engine.py")

for p in (fixture, test, bridge):
    if not p.is_file():
        sys.exit(f"repo-guard FAIL: missing {p}")
source = test.read_text(encoding="utf-8")
compile(source, str(test), "exec")
data = json.loads(fixture.read_text(encoding="utf-8"))
cases = data.get("cases") or []
catalog = data.get("_cc_jev_catalog") or []
if len(cases) != 500:
    sys.exit(f"repo-guard FAIL: cases={len(cases)}, want 500")
if len({c.get("id") for c in cases}) != 500:
    sys.exit("repo-guard FAIL: duplicate case ids")
for c in cases:
    if not isinstance(c.get("m"), str) or not c.get("d") or not c.get("id"):
        sys.exit(f"repo-guard FAIL: malformed case {c.get('id')!r}")
if not catalog or not all(c.get("slug") for c in catalog):
    sys.exit("repo-guard FAIL: _cc_jev_catalog empty or unshaped")
print(f"repo-guard OK: fixture cases={len(cases)} catalog={len(catalog)}; test compiles; bridge present")
PY
)
( # step: Held-out floor (heuristic mode, temp HOME, no keys)
echo "--- step: "'Held-out floor (heuristic mode, temp HOME, no keys)'
set -e
fg_step='Held-out floor (heuristic mode, temp HOME, no keys)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-d08-heldout: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export PYTHONDONTWRITEBYTECODE=1
export OPENCLAW_ROUTING_NO_RECORD=1
set -euo pipefail
unset JEV_API_KEY JEV_TYPESAFE_API_KEY OPENROUTER_KEY OPENROUTER_API_KEY TYPESAFE_API_KEY DIRECT_KEY
HOME=$(mktemp -d) python3 -I 23-ai-workforce-blueprint/scripts/test_wfc_jev_heldout_floor.py
)
