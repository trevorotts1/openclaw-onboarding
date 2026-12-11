#!/usr/bin/env bash
# Folded from .github/workflows/dec6-unit-tests.yml (job dec6-tests). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: dec6-tests
( # step: Install jq (the shell fixtures require it)
echo "--- step: "'Install jq (the shell fixtures require it)'
set -e
fg_step='Install jq (the shell fixtures require it)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
sudo apt-get update -qq && sudo apt-get install -y -qq jq
)
( # step: Prove the required tools are present
echo "--- step: "'Prove the required tools are present'
set -e
fg_step='Prove the required tools are present'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
for t in jq python3 bash curl timeout shasum; do
  command -v "$t" >/dev/null || { echo "missing $t"; exit 1; }
done
jq --version; python3 --version
)
( # step: LINK-F: public link proof
echo "--- step: "'LINK-F: public link proof'
set -e
fg_step='LINK-F: public link proof'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/test_link_f_public_link.py
)
( # step: LINK-G: interview launch
echo "--- step: "'LINK-G: interview launch'
set -e
fg_step='LINK-G: interview launch'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/test_link_g_interview_launch.py
)
( # step: DONE-D: a receipt skips re-judge
echo "--- step: "'DONE-D: a receipt skips re-judge'
set -e
fg_step='DONE-D: a receipt skips re-judge'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/unit/dec6-done-d-receipt-skips-rejudge.test.sh
)
( # step: DONE-E: never erase completion
echo "--- step: "'DONE-E: never erase completion'
set -e
fg_step='DONE-E: never erase completion'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/unit/dec6-done-e-never-erase-completion.test.sh
)
( # step: LINK-H: send my dashboard link
echo "--- step: "'LINK-H: send my dashboard link'
set -e
fg_step='LINK-H: send my dashboard link'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/unit/send-dashboard-link.test.sh
)
( # step: DONE-A: the interview completion receipt
echo "--- step: "'DONE-A: the interview completion receipt'
set -e
fg_step='DONE-A: the interview completion receipt'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -I scripts/test_interview_receipt.py
)
( # step: DONE-C: the receipt backfill
echo "--- step: "'DONE-C: the receipt backfill'
set -e
fg_step='DONE-C: the receipt backfill'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -I 23-ai-workforce-blueprint/scripts/test_backfill_interview_receipt.py
)
( # step: FIN-C: celebration video (MiniMax H3)
echo "--- step: "'FIN-C: celebration video (MiniMax H3)'
set -e
fg_step='FIN-C: celebration video (MiniMax H3)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash 37-zhc-closeout/scripts/test-celebration-video-minimax-h3.sh
)
( # step: FIN-D: closeout status is read-only
echo "--- step: "'FIN-D: closeout status is read-only'
set -e
fg_step='FIN-D: closeout status is read-only'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash 37-zhc-closeout/scripts/test-closeout-status.sh
)
( # step: LINK-B: Cloudflare bypass application
echo "--- step: "'LINK-B: Cloudflare bypass application'
set -e
fg_step='LINK-B: Cloudflare bypass application'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards dec6-unit-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash 77-council-of-wise-elders/scripts/tests/ensure-cc-access-bypass.test.sh
)
