#!/usr/bin/env bash
# Folded from .github/workflows/embedding-integrity-guard.yml (job hard-gate). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: hard-gate
( # step: Run embedding-hard-gate tests
echo "--- step: "'Run embedding-hard-gate tests'
set -e
fg_step='Run embedding-hard-gate tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards embedding-integrity-guard--hard-gate: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
chmod +x tests/unit/embedding-hard-gate.test.sh
bash tests/unit/embedding-hard-gate.test.sh
)
( # step: Local Ollama opt-in mode (EMBED-3 per provider, reembed-local, provisioning guards, health)
echo "--- step: "'Local Ollama opt-in mode (EMBED-3 per provider, reembed-local, provisioning guards, health)'
set -e
fg_step='Local Ollama opt-in mode (EMBED-3 per provider, reembed-local, provisioning guards, health)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards embedding-integrity-guard--hard-gate: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -m pip install --quiet numpy
python3 tests/unit/embedding-ollama-local-mode.test.py -v
python3 tests/unit/semantic-task-fit-local-mode.test.py -v
)
( # step: Persona coverage — an index short of the declared personas is not a pass (WS14-a)
echo "--- step: "'Persona coverage — an index short of the declared personas is not a pass (WS14-a)'
set -e
fg_step='Persona coverage — an index short of the declared personas is not a pass (WS14-a)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards embedding-integrity-guard--hard-gate: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 tests/unit/embedding-health-persona-coverage.test.py -v
)
( # step: Section-tagger / indexer agreement (existing invariant)
echo "--- step: "'Section-tagger / indexer agreement (existing invariant)'
set -e
fg_step='Section-tagger / indexer agreement (existing invariant)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards embedding-integrity-guard--hard-gate: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
chmod +x tests/unit/section-tagger-indexer-agreement.test.sh
bash tests/unit/section-tagger-indexer-agreement.test.sh
)
( # step: Book-pipeline provider routing (task-64 bugs 3/4/5 + 1/2 regression)
echo "--- step: "'Book-pipeline provider routing (task-64 bugs 3/4/5 + 1/2 regression)'
set -e
fg_step='Book-pipeline provider routing (task-64 bugs 3/4/5 + 1/2 regression)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards embedding-integrity-guard--hard-gate: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
chmod +x tests/unit/pipeline-provider-routing.test.sh
bash tests/unit/pipeline-provider-routing.test.sh
)
( # step: Structural storm guards (fail-fast / preflight / circuit-breaker / budget)
echo "--- step: "'Structural storm guards (fail-fast / preflight / circuit-breaker / budget)'
set -e
fg_step='Structural storm guards (fail-fast / preflight / circuit-breaker / budget)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards embedding-integrity-guard--hard-gate: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
chmod +x tests/unit/storm-guard.test.sh
bash tests/unit/storm-guard.test.sh
)
( # step: Orphan-process prevention (parent-liveness / group-reap / targeted-reaper / slug-lock)
echo "--- step: "'Orphan-process prevention (parent-liveness / group-reap / targeted-reaper / slug-lock)'
set -e
fg_step='Orphan-process prevention (parent-liveness / group-reap / targeted-reaper / slug-lock)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards embedding-integrity-guard--hard-gate: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
chmod +x tests/unit/orphan-process-prevention.test.sh
bash tests/unit/orphan-process-prevention.test.sh
)
