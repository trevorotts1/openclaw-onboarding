#!/usr/bin/env bash
# Folded from .github/workflows/skill44-e2e.yml (jobs unit11-e2e-merge-gate, unit11-rollback, unit11-serialization, regression-guard). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: unit11-e2e-merge-gate
( # step: Install dependencies
echo "--- step: "'Install dependencies'
set -e
fg_step='Install dependencies'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
pip install --upgrade pip
pip install -e ".[dev]" 2>/dev/null || pip install -e .
pip install pytest
)
( # step: Event timing intelligence and pre-write refusal (offline)
echo "--- step: "'Event timing intelligence and pre-write refusal (offline)'
set -e
fg_step='Event timing intelligence and pre-write refusal (offline)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
python3 -m pytest tests/test_workflow_timing.py -q
)
( # step: AC 19 — Router picks Tier 0 for nurture intent
echo "--- step: "'AC 19 — Router picks Tier 0 for nurture intent'
set -e
fg_step='AC 19 — Router picks Tier 0 for nurture intent'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac19-router
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_router_picks_tier0_for_nurture_intent" \
  --tb=short \
  -p no:warnings
)
( # step: AC 19 — Router correctly assigns Tier 1 for blogs (not CLI-covered)
echo "--- step: "'AC 19 — Router correctly assigns Tier 1 for blogs (not CLI-covered)'
set -e
fg_step='AC 19 — Router correctly assigns Tier 1 for blogs (not CLI-covered)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac19-router-blog
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_router_picks_tier1_for_blog_intent" \
  --tb=short \
  -p no:warnings
)
( # step: AC 19 — CLI build --from-plan exits 0 (SANDBOX fixture, API mocked)
echo "--- step: "'AC 19 — CLI build --from-plan exits 0 (SANDBOX fixture, API mocked)'
set -e
fg_step='AC 19 — CLI build --from-plan exits 0 (SANDBOX fixture, API mocked)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac19-cli-build
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_cli_build_from_plan_exits_zero or test_cli_build_result_is_json" \
  --tb=short \
  -p no:warnings
)
( # step: AC 19 — Build NEVER auto-publishes (all PUT bodies are DRAFT)
echo "--- step: "'AC 19 — Build NEVER auto-publishes (all PUT bodies are DRAFT)'
set -e
fg_step='AC 19 — Build NEVER auto-publishes (all PUT bodies are DRAFT)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac19-draft-check
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_cli_build_never_auto_publishes or test_cli_build_mock_returns_draft_status" \
  --tb=short \
  -p no:warnings
)
( # step: AC 19 — TRINITY gate stub passes ZHC-prefixed workflow
echo "--- step: "'AC 19 — TRINITY gate stub passes ZHC-prefixed workflow'
set -e
fg_step='AC 19 — TRINITY gate stub passes ZHC-prefixed workflow'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac19-trinity
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "trinity_gate" \
  --tb=short \
  -p no:warnings
)
( # step: AC 19 — 23-key gate stub passes fixture workflow structure
echo "--- step: "'AC 19 — 23-key gate stub passes fixture workflow structure'
set -e
fg_step='AC 19 — 23-key gate stub passes fixture workflow structure'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac19-23key
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "23key_gate" \
  --tb=short \
  -p no:warnings
)
( # step: AC 19 — FULL E2E PIPELINE (authoritative merge gate assertion)
echo "--- step: "'AC 19 — FULL E2E PIPELINE (authoritative merge gate assertion)'
set -e
fg_step='AC 19 — FULL E2E PIPELINE (authoritative merge gate assertion)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac19-full
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_full_e2e_pipeline" \
  --tb=long \
  -p no:warnings
)
# job: unit11-rollback
( # step: Install dependencies
echo "--- step: "'Install dependencies'
set -e
fg_step='Install dependencies'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
pip install --upgrade pip
pip install -e ".[dev]" 2>/dev/null || pip install -e .
pip install pytest
)
( # step: AC 20 — Pre-write snapshot captured before update PUT
echo "--- step: "'AC 20 — Pre-write snapshot captured before update PUT'
set -e
fg_step='AC 20 — Pre-write snapshot captured before update PUT'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac20-snap
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_pre_write_snapshot_captured_before_update_put" \
  --tb=short \
  -p no:warnings
)
( # step: AC 20 — Restore reverses mutation via PUT (body matches snapshot)
echo "--- step: "'AC 20 — Restore reverses mutation via PUT (body matches snapshot)'
set -e
fg_step='AC 20 — Restore reverses mutation via PUT (body matches snapshot)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac20-restore
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_restore_reverses_update" \
  --tb=short \
  -p no:warnings
)
( # step: AC 20 — snapshot_manager.capture() auto-called (not manual)
echo "--- step: "'AC 20 — snapshot_manager.capture() auto-called (not manual)'
set -e
fg_step='AC 20 — snapshot_manager.capture() auto-called (not manual)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac20-auto
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_rollback_snapshot_automatically_captured" \
  --tb=short \
  -p no:warnings
)
( # step: AC 20 — Snapshot precedes mutation in full update cycle
echo "--- step: "'AC 20 — Snapshot precedes mutation in full update cycle'
set -e
fg_step='AC 20 — Snapshot precedes mutation in full update cycle'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac20-precedes
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_snapshot_precedes_mutation_in_full_update_cycle" \
  --tb=short \
  -p no:warnings
)
( # step: AC 20 — Full rollback suite
echo "--- step: "'AC 20 — Full rollback suite'
set -e
fg_step='AC 20 — Full rollback suite'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac20-full
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "TestCriterion20Rollback" \
  --tb=long \
  -p no:warnings
)
# job: unit11-serialization
( # step: Install dependencies
echo "--- step: "'Install dependencies'
set -e
fg_step='Install dependencies'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
pip install --upgrade pip
pip install -e ".[dev]" 2>/dev/null || pip install -e .
pip install pytest
)
( # step: AC 21 — WriteLock serializes two concurrent builds (same location)
echo "--- step: "'AC 21 — WriteLock serializes two concurrent builds (same location)'
set -e
fg_step='AC 21 — WriteLock serializes two concurrent builds (same location)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac21-lock
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_write_lock_serializes_two_concurrent_builds" \
  --tb=short \
  -p no:warnings
)
( # step: AC 21 — Independent locations run concurrently (no deadlock)
echo "--- step: "'AC 21 — Independent locations run concurrently (no deadlock)'
set -e
fg_step='AC 21 — Independent locations run concurrently (no deadlock)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac21-independent
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_independent_locations_run_concurrently" \
  --tb=short \
  -p no:warnings
)
( # step: AC 21 — Step backoff fires between sequential write steps (not only 429)
echo "--- step: "'AC 21 — Step backoff fires between sequential write steps (not only 429)'
set -e
fg_step='AC 21 — Step backoff fires between sequential write steps (not only 429)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=60
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac21-backoff
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_step_backoff_fires_between_sequential_write_steps" \
  --tb=short \
  -p no:warnings
)
( # step: AC 21 — No backoff on first write (step_index=0)
echo "--- step: "'AC 21 — No backoff on first write (step_index=0)'
set -e
fg_step='AC 21 — No backoff on first write (step_index=0)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=200
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac21-first-write
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_no_step_backoff_on_first_write" \
  --tb=short \
  -p no:warnings
)
( # step: AC 21 — Full concurrent build cycle (WriteLock enforced)
echo "--- step: "'AC 21 — Full concurrent build cycle (WriteLock enforced)'
set -e
fg_step='AC 21 — Full concurrent build cycle (WriteLock enforced)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac21-concurrent
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "test_concurrent_builds_same_location_serialized_full_cycle" \
  --tb=long \
  -p no:warnings
)
( # step: AC 21 — Full serialization suite
echo "--- step: "'AC 21 — Full serialization suite'
set -e
fg_step='AC 21 — Full serialization suite'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-e2e-ac21-full
python3 -m pytest tests/test_e2e_unit11.py \
  -v \
  -k "TestCriterion21Serialization" \
  --tb=long \
  -p no:warnings
)
# job: regression-guard
( # step: Install dependencies
echo "--- step: "'Install dependencies'
set -e
fg_step='Install dependencies'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
pip install --upgrade pip
pip install -e ".[dev]" 2>/dev/null || pip install -e .
pip install pytest
)
( # step: Run full test suite (safety gate + adapter probe + unit 2 + unit 11)
echo "--- step: "'Run full test suite (safety gate + adapter probe + unit 2 + unit 11)'
set -e
fg_step='Run full test suite (safety gate + adapter probe + unit 2 + unit 11)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill44-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 44-convert-and-flow-operator/tools/engine
export CAF_ALLOWED_LOCATION_IDS=SANDBOX_LOC_001
export CAF_APPROVAL_TOKEN=ci-sandbox-approval-token
export GHL_FIREBASE_REFRESH_TOKEN=ci-sandbox-refresh-token
export CAF_DRAFT_ONLY=true
export CAF_STEP_BACKOFF_MS=0
export CAF_INTERNAL_STEP_BACKOFF_MS=0
export PYTHONUNBUFFERED=1
export CAF_DATA_DIR=/tmp/ci-regression
python3 -m pytest tests/ \
  -v \
  --tb=short \
  -p no:warnings \
  --junit-xml=test-results.xml
)
