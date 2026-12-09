#!/usr/bin/env bash
# later-list-guard — order J4: the industry answer selecting an industry pack stays on
# the "later" list until it is built. Fails when the list loses its entry, when the
# entry's order ids go missing, or when the later list disappears from the repository.
# The build half is pinned by the test: the industry answer still reaches no pack.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: The later list carries the J4 entry, and the item is still not built
echo "--- step: The later list carries the J4 entry, and the item is still not built"
set -euo pipefail
python3 -I tests/unit/later-list-industry-pack.test.py
)
