#!/usr/bin/env bash
# Folded from the five .github/workflows/council-*.yml workflows (Node 22 only; the Node 20 and 24 legs are dropped, see REMOVED-CHECKS.md).
# Step bodies are the workflows' run: blocks, verbatim and in order; each runs in its own subshell. A failing step prints a
# ::error:: annotation naming the guard and the step.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# ---- from .github/workflows/council-bundle-integrity-after-build.yml (Node 22 only)
# job: source-versus-generated
( # step: Committed manifest and archive describe the committed tree
echo "--- step: "'Committed manifest and archive describe the committed tree'
set -e
fg_step='Committed manifest and archive describe the committed tree'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders
node scripts/doctor.mjs
)
( # step: Regenerate deterministic package and verify clean source
echo "--- step: "'Regenerate deterministic package and verify clean source'
set -e
fg_step='Regenerate deterministic package and verify clean source'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders
node scripts/build-bundles.mjs
node scripts/doctor.mjs
node scripts/verify-bundles.mjs
)
( # step: Verify extracted distribution and tamper rejection
echo "--- step: "'Verify extracted distribution and tamper rejection'
set -e
fg_step='Verify extracted distribution and tamper rejection'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders
node --test scripts/tests/bundle-extraction.test.mjs
)
( # step: Build runtime in-place with dependencies
echo "--- step: "'Build runtime in-place with dependencies'
set -e
fg_step='Build runtime in-place with dependencies'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders/runtime
npm ci --no-audit --no-fund
npm run build
node --import tsx --test tests/cli.test.ts tests/cli-doctor-readiness.test.ts tests/cli-composition.test.ts tests/cli-route-composition.test.ts
)
( # step: Built artifacts do not alter source manifest
echo "--- step: "'Built artifacts do not alter source manifest'
set -e
fg_step='Built artifacts do not alter source manifest'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders
node scripts/doctor.mjs
node scripts/verify-bundles.mjs
)
( # step: Changing real source must fail verification
echo "--- step: "'Changing real source must fail verification'
set -eo pipefail
fg_step='Changing real source must fail verification'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders
printf '\ninvalidating source change\n' >> runtime/README.md
if node scripts/verify-bundles.mjs; then
  echo "ERROR: source modification was ignored by integrity verification"
  exit 1
fi
git checkout -- runtime/README.md
node scripts/verify-bundles.mjs
)

# ---- from .github/workflows/council-existing-skill22-persona-audit.yml (Node 22 only)
# job: approved-roster
( # step: Verify nine-seat freeze and existing original Book-to-Persona artifacts
echo "--- step: "'Verify nine-seat freeze and existing original Book-to-Persona artifacts'
set -e
fg_step='Verify nine-seat freeze and existing original Book-to-Persona artifacts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
node --test 77-council-of-wise-elders/scripts/tests/audit-skill22-personas.test.mjs
)
( # step: Produce read-only full SHA-256 provenance inventory
echo "--- step: "'Produce read-only full SHA-256 provenance inventory'
set -e
fg_step='Produce read-only full SHA-256 provenance inventory'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
node 77-council-of-wise-elders/scripts/audit-skill22-personas.mjs --check
node 77-council-of-wise-elders/scripts/audit-skill22-personas.mjs --json > "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/council-existing-skill22.json"
)

# ---- from .github/workflows/council-installed-pack-contract.yml (Node 22 only)
# job: pack-loading
( # step: Install locked Council build dependencies
echo "--- step: "'Install locked Council build dependencies'
set -e
fg_step='Install locked Council build dependencies'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders/runtime
npm ci --no-audit --no-fund
)
( # step: Typecheck, bundle, and run installed pack tests
echo "--- step: "'Typecheck, bundle, and run installed pack tests'
set -e
fg_step='Typecheck, bundle, and run installed pack tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders/runtime
npm run build
node --import tsx --test tests/installed-seat-pack.test.ts tests/cli.test.ts
)

# ---- from .github/workflows/council-runtime-node-preflight.yml (Node 22 only)
# job: runtime-preflight
( # step: Validate standalone runtime version and SQLite preflight
echo "--- step: "'Validate standalone runtime version and SQLite preflight'
set -e
fg_step='Validate standalone runtime version and SQLite preflight'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders
node --test scripts/tests/node-runtime-preflight.test.mjs
)
( # step: Assert isolated preflight behavior and no accidental installation
echo "--- step: "'Assert isolated preflight behavior and no accidental installation'
set -eo pipefail
fg_step='Assert isolated preflight behavior and no accidental installation'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders
if [[ "22" == "20" ]]; then
  if node scripts/install-runtime.mjs --check-prereqs; then
    echo "Node 20 must not pass Council runtime preflight"
    exit 1
  fi
else
  node scripts/install-runtime.mjs --check-prereqs
fi
)

# ---- from .github/workflows/council-wer013-source-qualification.yml (Node 22 only)
# job: evidence-integrity
( # step: Install locked build and audit requirements
echo "--- step: "'Install locked build and audit requirements'
set -e
fg_step='Install locked build and audit requirements'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders/runtime
npm ci --no-audit --no-fund
)
( # step: Check source coverage classifier and fail-closed cases
echo "--- step: "'Check source coverage classifier and fail-closed cases'
set -e
fg_step='Check source coverage classifier and fail-closed cases'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders/runtime
npm run build
node --import tsx --test src/sources/sources.test.ts tests/wer013-primary-coverage.test.ts
)
( # step: Verify Skill 22 legacy books and canonical Council roster are preserved
echo "--- step: "'Verify Skill 22 legacy books and canonical Council roster are preserved'
set -e
fg_step='Verify Skill 22 legacy books and canonical Council roster are preserved'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders/runtime
node --import tsx --test tests/wer013-skill22-preservation.test.ts
node --import tsx scripts/audit-skill22-preservation.ts
node --import tsx scripts/audit-skill22-preservation.ts --json > "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/council-skill22-preservation.json"
)
( # step: Print current nine-seat source gap without faking release acceptance
echo "--- step: "'Print current nine-seat source gap without faking release acceptance'
set -e
fg_step='Print current nine-seat source gap without faking release acceptance'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards council-skill-77: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 77-council-of-wise-elders/runtime
node --import tsx scripts/audit-advisor-sources.ts
node --import tsx scripts/audit-advisor-sources.ts --json > "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/council-source-qualification.json"
)
