#!/usr/bin/env bash
# Folded from .github/workflows/operator-core-notes-guard.yml (job operator-core-notes). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: operator-core-notes
( # step: Both shipped files parse
echo "--- step: "'Both shipped files parse'
set -e
fg_step='Both shipped files parse'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards operator-core-notes-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash -n scripts/operator-core-notes.sh
bash -n shared-utils/operator-notes-blocks.sh
)
( # step: Operator notes reach the canonical core files, and nowhere else
echo "--- step: "'Operator notes reach the canonical core files, and nowhere else'
set -e
fg_step='Operator notes reach the canonical core files, and nowhere else'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards operator-core-notes-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/unit/operator-core-notes.test.sh
)
