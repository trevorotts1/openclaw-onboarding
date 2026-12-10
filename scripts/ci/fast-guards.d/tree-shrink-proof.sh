#!/usr/bin/env bash
# Order C8: nothing shrinks on the box's own tree. The proof tool's own test
# suite runs on every change; the tool is read-only and ships no behaviour.
set -euo pipefail
cd "${GITHUB_WORKSPACE:-.}"
python3 -I 23-ai-workforce-blueprint/scripts/test_tree_shrink_proof.py
echo "tree-shrink-proof: PASS"
