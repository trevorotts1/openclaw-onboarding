#!/usr/bin/env bash
# ONB-FASTUPDATE: a missing .wired sentinel re-wires only that skill (no full content sync), sentinels
# survive the copy loop for unchanged skills, the content hash is bulk and byte-identical to the old one,
# and 47-movie-producer reports a no-apt container as a platform limitation (exit 78).
set -e
cd "$GITHUB_WORKSPACE"
( # step: ONB-FASTUPDATE contract test
set -e -o pipefail
bash tests/unit/onb-fastupdate.test.sh
)
