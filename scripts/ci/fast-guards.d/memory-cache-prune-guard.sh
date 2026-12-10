#!/usr/bin/env bash
# Folded from .github/workflows/memory-cache-prune-guard.yml (job "memory maintenance prunes dead cache rows and never re-embeds"). Generated once by the CIO002 fold; edit freely.
set -e
cd "$GITHUB_WORKSPACE"
( # step: Syntax-check the scripts
set -e -o pipefail
set -euo pipefail
for f in 31-upgraded-memory-system/install.sh \
         31-upgraded-memory-system/scripts/memory-cache-prune.sh \
         31-upgraded-memory-system/scripts/memory-index-check.sh \
         tests/unit/memory-cache-prune.test.sh; do
  bash -n "$f"
done
echo "bash -n: PASS"
)
( # step: Run the memory maintenance suite
set -e -o pipefail
set -euo pipefail
bash tests/unit/memory-cache-prune.test.sh
echo "memory-cache-prune-guard: PASS"
)
( # step: octet_length fallback stays registered after connect (spec item 2, DEC 10)
set -e -o pipefail
set -euo pipefail
# Schema-45 agent DBs use octet_length() (SQLite >= 3.43); on older SQLite the
# prune's vacuum re-prepares that schema and dies. The prune must register the
# Python fallback immediately after its sqlite3.connect. One connect site only.
test "$(grep -c 'sqlite3.connect' 31-upgraded-memory-system/scripts/memory-cache-prune.sh)" = "1"
grep -A2 'sqlite3.connect' 31-upgraded-memory-system/scripts/memory-cache-prune.sh | grep -q 'create_function("octet_length"'
grep -q 'deterministic=True' 31-upgraded-memory-system/scripts/memory-cache-prune.sh
echo "octet_length fallback guard: PASS"
)
