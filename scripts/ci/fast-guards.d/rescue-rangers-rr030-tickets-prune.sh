#!/usr/bin/env bash
# Folded from .github/workflows/rescue-rangers-rr030-tickets-prune.yml (job rescue-rangers-rr030-tickets-prune). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: rescue-rangers-rr030-tickets-prune
( # step: Syntax
echo "--- step: "Syntax
set -e
fg_step=Syntax
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards rescue-rangers-rr030-tickets-prune: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -c "import ast; ast.parse(open('65-rescue-receiver/rr_tickets_prune.py').read())"
bash -n tests/rescue/RR-030/test_rr_tickets_prune.sh
)
( # step: Prune plans, deletes exactly the stale rows, verifies, and fails closed
echo "--- step: "'Prune plans, deletes exactly the stale rows, verifies, and fails closed'
set -e
fg_step='Prune plans, deletes exactly the stale rows, verifies, and fails closed'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards rescue-rangers-rr030-tickets-prune: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/rescue/RR-030/test_rr_tickets_prune.sh
)
