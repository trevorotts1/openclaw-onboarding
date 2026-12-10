#!/usr/bin/env bash
# Folded guard (order R9): no third quality-control round.
# Addendum Part F rule 3 / doc C11 / 10.0 rule 9 / 10.10 — "one review, one fix
# round, then ONE referee decision ... No round three". The audit found the rule
# was prose only (one unit carried eight check tickets; six round-three scripts
# existed), so the gate now fails the build on a recorded round above 2 or on a
# round-three artifact file inside QUALITY-CONTROL/tickets/.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: Syntax
echo "--- step: Syntax"
set -e
set -o pipefail
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards qc-round-cap-guard: step \"Syntax\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
python3 -m py_compile scripts/qc-assert-round-cap.py
bash -n tests/unit/qc-assert-round-cap.test.sh
echo "syntax OK"
)
( # step: Control suite (the gate must discriminate)
echo "--- step: Control suite (the gate must discriminate)"
set -e
set -o pipefail
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards qc-round-cap-guard: step \"Control suite\" failed (exit $fg_rc)"' EXIT
set -uo pipefail
bash tests/unit/qc-assert-round-cap.test.sh
rc=$?
if [ "$rc" -ne 0 ]; then
  echo "::error::control suite failed (rc=$rc) — the round cap is not trustworthy yet"
  exit 1
fi
echo "control suite PASSED"
)
( # step: Repo tickets are inside the cap
echo "--- step: Repo tickets are inside the cap"
set -e
set -o pipefail
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards qc-round-cap-guard: step \"Repo tickets are inside the cap\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
python3 scripts/qc-assert-round-cap.py --tickets QUALITY-CONTROL/tickets
echo "QUALITY-CONTROL/tickets carry no round above 2 and no round-three artifact."
)
