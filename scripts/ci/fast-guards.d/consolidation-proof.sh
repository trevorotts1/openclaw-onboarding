#!/usr/bin/env bash
# consolidation-proof-guard: the one "is this box consolidated" check exercises
# every check it owns, and each check can flip its own verdict on a fixture.
# A check that cannot be shown to fail is not a check; that is the whole point.
set -euo pipefail
cd "$GITHUB_WORKSPACE"

python3 -I -m py_compile scripts/consolidation-proof.py
echo "py_compile consolidation-proof.py: PASS"

python3 -I tests/unit/consolidation-proof.test.py
echo "consolidation-proof test suite: PASS"

# The second half: A1..A7, S1..S4, E1..E4, F1, F2, C1, K1 on a converted box.
python3 -I tests/unit/consolidation-proof-cores.test.py
echo "consolidation-proof core (agent/stability) suite: PASS"

# The tool must be able to say all four last lines, and only those.
python3 -I scripts/consolidation-proof.py --help >/dev/null
echo "consolidation-proof cli: PASS"

python3 -I tests/unit/fable-f4-ready-check.test.py
echo "fable-f4 ready-check suite: PASS"
# Z24: interruption/rollback and the second-pass evidence.
python3 -I tests/unit/z24-interruption-and-double-pass.test.py
echo "z24 interruption + double-pass suite: PASS"
python3 -I -m py_compile scripts/ready-check.py
echo "py_compile ready-check.py: PASS"

# Z35: the readiness decision map's drift lock. Re-derives the AGREE rows, pins
# the one documented DIVERGE (symlinked CC DB) and the four tools' verdict words.
python3 -I tests/unit/z35-readiness-decision-map.test.py
echo "z35 readiness decision map: PASS"
