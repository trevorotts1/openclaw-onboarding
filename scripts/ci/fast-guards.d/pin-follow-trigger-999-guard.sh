#!/usr/bin/env bash
# Folded from .github/workflows/pin-follow-trigger-999-guard.yml (job guard). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: guard
( # step: Trigger wiring guard
echo "--- step: "'Trigger wiring guard'
set -e
fg_step='Trigger wiring guard'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards pin-follow-trigger-999-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -I tests/unit/pin-follow-trigger-999.test.py
)
