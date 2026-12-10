#!/usr/bin/env bash
# Retired shared-utils reach boxes, allowlist-only (order N6, Dec 9).
#
# Order N6: "The removed pick-up helper is gone from boxes." Audit finding:
# shared-utils/rescue-supervise.py still on the Mac; the update only printed
# "would quarantine". This guard makes the proof fire on every change that
# could undo it:
#   - the reconciler and its retired ledger are exercised by their pytest
#     suite (an unmodified retired file quarantines, a modified one is
#     reported and kept, a box-authored one is never touched);
#   - the order's own shell test checks the updater call site really passes
#     --apply and --ledger;
#   - the committed ledger is proved to still match canonical history.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: Install pytest
set -e
python3 -m pip install --quiet pytest
)
( # step: Reconciler suite (allowlist: shipped-retired quarantines, modified kept, box-authored untouched)
set -e
python3 -m pytest -q shared-utils/test_reconcile_orphan_shared_utils.py
)
( # step: Order N6 end-to-end (ledger names rescue-supervise.py; updater passes --apply and --ledger)
set -e
bash tests/unit/dec9-n6-retired-shared-utils-really-quarantine.test.sh
)
( # step: The library reconciler's own 75 assertions still hold
set -e
bash 23-ai-workforce-blueprint/scripts/test-reconcile-orphan-library-files.sh
)
