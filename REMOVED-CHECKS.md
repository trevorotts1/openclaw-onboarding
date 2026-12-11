# Removed checks (CHECKS CLEANUP, 2026-12-10)

Every check removed on purpose by the CHECKS-ONB-GUARDS pull request, with the reason. To restore one, take it from git history before this commit (`git show <the parent of the commit that added this file>:<path>`); a deleted guard's tool and unit-test files were left in place, so restoring a guard is its `.json` registration plus its `.sh` script.

Rule going forward: a new protection is a new test file added to an existing suite (`scripts/ci/fast-guards.d/README.md`). No new suite, job or workflow file without Trevor's approval.


## Guards (tests) deleted - duplicates of a check that still runs

- library-lockstep - duplicate: QC static still runs it (step 'Skill 23 library lockstep') - restore from git history before this commit
- version-consistency--check-tag-changelog-full-history - duplicate: job G2-EXT in version-consistency.yml still runs it - restore from git history before this commit
- wave-list-integrity-guard - duplicate: QC static still runs qc-assert-wave-list-integrity.py - restore from git history before this commit

## Guards deleted - police our own build process, not a client box

- batch-required-only-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- binding-laws-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- binding-pair-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- dec6-closeout-r24-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- dec6-tests-wired - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- qc-cost-gate-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- qc-proof-step-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- qc-round-cap-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- qc-summary-provenance-guard--qc-summary-provenance-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- r27-force-push-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box (the daily live audit r27-safety-audit.yml is KEPT, Trevor 2026-12-10: it runs once a day, not on updates) - restore from git history before this commit
- release-ceremony-batching-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- run-record-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- test-install-status-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- unit-lane-laws-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- later-list-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit
- fleet-roll-handoff-guard - polices our own build process (ledgers, round caps, run records, release ceremony, binding laws), not a client box - restore from git history before this commit

## Guards deleted - guard the checks themselves

- wfc-path-filter-coverage - guards the checks themselves, not a client box - restore from git history before this commit
- presentation-release-matrix--live-smoke-refusal - guards the checks themselves, not a client box - restore from git history before this commit

## Guard deleted - runs only on the operator machine

- transcripts-to-drive - runs only on the operator machine, never on a client box - restore from git history before this commit

## Guard deleted - warn-only

- type-f-census-guard - warn-only: it cannot fail on a real finding - restore from git history before this commit

## Guards deleted - the four skill-quality suites (Trevor decision, 2026-12-10: "cut those four")

- anthology-shared-run-dir-guard (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- book-routing-receipt-guard (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- cinematic-forge-delivery-guard (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- content-pipeline-fail-closed-guard--captions-and-storyboards (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- content-pipeline-fail-closed-guard--email-engine-proofs (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- content-pipeline-fail-closed-guard--humanizer-predicate (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- content-pipeline-fail-closed-guard--kie-resume-reconciliation (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- content-pipeline-fail-closed-guard--video-editor-merge (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- design-library-and-credential-disclosure-guards--t1-02-t0-06 (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- gip-band-routing-reconciliation-guard (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- kie-owner-cap-2-6-guard (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- kie-prompt-enforcer-guard (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- records-pipeline-fail-closed-guard (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- silent-success-guards--onb-46-001 (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- silent-success-guards--onb-50-001 (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- social-planner-suite-guard (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- unwired-checks-guard (suite content-skills) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- persona-blend-match-quality-guard (suite personas) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- persona-set-asset-consistency-guard (suite personas) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- persona-task-mode-wiring-guard (suite personas) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- u10-anti-copy-guard (suite personas) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- u11-winner-harvest (suite personas) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- u111-any-content-blend-guard (suite personas) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- u114-no-exemption-blend-governance-conformance-guard (suite personas) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- u14-blueprint-section-map-guard (suite personas) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- u59-devils-advocate-guard (suite personas) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- u98-blend-governs-product-voice-engines-guard (suite personas) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- funnel-automation-libraries-guard (suite funnels-and-launch) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- launch-family-seams (suite funnels-and-launch) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- presentation-deck-intake-driver-workspace-guard (suite presentations) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- presentation-deps-gate (suite presentations) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- presentation-intake-conversation-guard (suite presentations) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- presentation-intake-guard (suite presentations) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- presentation-intelligence-engines-workspace-guard (suite presentations) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- presentation-type-contract-guard (suite presentations) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- presentations-drift-gates--mac (suite presentations) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- presentations-drift-gates--vps (suite presentations) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- presentations-lockstep (suite presentations) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit

## Workflow files deleted - cut with the four skill-quality suites

- .github/workflows/podcast-engine-fail-closed-guard.yml - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/ad-pipeline-lockstep.yml - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/video-pipeline-lockstep.yml - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/signature-page-tests.yml - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/presentation-schedules-guard.yml - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/presentation-release-matrix.yml (the macOS acceptance leg and the two docker legs, Hostinger and Contabo) - Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit

## Workflow files deleted - process-only (build process, not a client box)

- .github/workflows/claim-provenance-advisory.yml - process-only or advisory: polices our own build process (ledgers, run records, turn caps, completion claims), not a client box - restore from git history before this commit
- .github/workflows/dec8-completion-gate.yml - process-only or advisory: polices our own build process (ledgers, run records, turn caps, completion claims), not a client box - restore from git history before this commit
- .github/workflows/fanout-run-record-guard.yml - process-only or advisory: polices our own build process (ledgers, run records, turn caps, completion claims), not a client box - restore from git history before this commit
- .github/workflows/ledger-truth-gate.yml - process-only or advisory: polices our own build process (ledgers, run records, turn caps, completion claims), not a client box - restore from git history before this commit
- .github/workflows/swarm-run-ledger-guard.yml - process-only or advisory: polices our own build process (ledgers, run records, turn caps, completion claims), not a client box - restore from git history before this commit
- .github/workflows/ticket-turn-caps-guard.yml - process-only or advisory: polices our own build process (ledgers, run records, turn caps, completion claims), not a client box - restore from git history before this commit
- .github/workflows/r27-safety-audit.yml, job guard (the per-pull-request offline discrimination suite) - polices our own build process; the file stays as the daily live audit only (schedule and manual run), Trevor 2026-12-10 - restore from git history before this commit

## Workflow files deleted - exact twin of a folded guard (the guard already runs the same steps)

- .github/workflows/agent-browser-lifecycle-guard.yml - exact twin of the folded guard(s) named agent-browser-lifecycle-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/binding-laws-guard.yml - twin of a guard that is itself deleted (see above) - restore from git history before this commit
- .github/workflows/binding-pair-guard.yml - twin of a guard that is itself deleted (see above) - restore from git history before this commit
- .github/workflows/both-paths-delivery-guard.yml - exact twin of the folded guard(s) named both-paths-delivery-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/ceo-fallback-execution-guard.yml - exact twin of the folded guard(s) named ceo-fallback-execution-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/config-injection-shapes-guard.yml - exact twin of the folded guard(s) named config-injection-shapes-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/content-pipeline-fail-closed-guard.yml - twin of folded guards that are cut with the four skill-quality suites (see above); Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/cron-announce-fail-closed-guard.yml - exact twin of the folded guard(s) named cron-announce-fail-closed-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/design-library-and-credential-disclosure-guards.yml - exact twin of the folded guard(s) named design-library-and-credential-disclosure-guards*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/downsell-wrapper-pins.yml - exact twin of the folded guard(s) named downsell-wrapper-pins*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/embedded-python-syntax-guard.yml - exact twin of the folded guard(s) named embedded-python-syntax-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/embedding-integrity-guard.yml - exact twin of the folded guard(s) named embedding-integrity-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/floor-wipe-fix-guard.yml - exact twin of the folded guard(s) named floor-wipe-fix-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/full-env-dump-guard.yml - exact twin of the folded guard(s) named full-env-dump-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/full-funnel-pipeline.yml - exact twin of the folded guard(s) named full-funnel-pipeline*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/gate-added-paths-guard.yml - exact twin of the folded guard(s) named gate-added-paths-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/ghl-activation-resilience-guard.yml - exact twin of the folded guard(s) named ghl-activation-resilience-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/ghl-auth-fallback-guard.yml - exact twin of the folded guard(s) named ghl-auth-fallback-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/gws-credential-preservation-guard.yml - exact twin of the folded guard(s) named gws-credential-preservation-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/hardening-and-fleet-standards-exec-guard.yml - exact twin of the folded guard(s) named hardening-and-fleet-standards-exec-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/hook-enforcement-parity-guard.yml - exact twin of the folded guard(s) named hook-enforcement-parity-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/installer-contracts-guard.yml - exact twin of the folded guard(s) named installer-contracts-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/kie-owner-cap-2-6-guard.yml - twin of folded guards that are cut with the four skill-quality suites (see above); Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/launch-family-seams.yml - twin of folded guards that are cut with the four skill-quality suites (see above); Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/lean-bootstrap-guard.yml - exact twin of the folded guard(s) named lean-bootstrap-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/local-embedder-guard.yml - exact twin of the folded guard(s) named local-embedder-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/persona-set-asset-consistency-guard.yml - twin of folded guards that are cut with the four skill-quality suites (see above); Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/prebuilt-index-section-tagged-guard.yml - exact twin of the folded guard(s) named prebuilt-index-section-tagged-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/presentation-intake-guard.yml - twin of folded guards that are cut with the four skill-quality suites (see above); Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/presentations-drift-gates.yml - twin of folded guards that are cut with the four skill-quality suites (see above); Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/qc-summary-provenance-guard.yml - twin of a guard that is itself deleted (see above) - restore from git history before this commit
- .github/workflows/release-ceremony-batching-guard.yml - twin of a guard that is itself deleted (see above) - restore from git history before this commit
- .github/workflows/rescue-rangers-rr031-gates.yml - exact twin of the folded guard(s) named rescue-rangers-rr031-gates*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/role-workspace-root-collapse-guard.yml - exact twin of the folded guard(s) named role-workspace-root-collapse-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/script-defect-classes-guard.yml - exact twin of the folded guard(s) named script-defect-classes-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/shared-readiness-projection-guard.yml - exact twin of the folded guard(s) named shared-readiness-projection-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/silent-success-guards.yml - twin of folded guards that are cut with the four skill-quality suites (see above); Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/single-update-skills-entrypoint-guard.yml - exact twin of the folded guard(s) named single-update-skills-entrypoint-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/skill23-provisioning-tests.yml - exact twin of the folded guard(s) named skill23-provisioning-tests*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/type-f-census-guard.yml - twin of a guard that is itself deleted (see above) - restore from git history before this commit
- .github/workflows/unit-lane-laws-guard.yml - twin of a guard that is itself deleted (see above) - restore from git history before this commit
- .github/workflows/unwired-checks-guard.yml - twin of folded guards that are cut with the four skill-quality suites (see above); Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit
- .github/workflows/vercel-github-archive-guard.yml - exact twin of the folded guard(s) named vercel-github-archive-guard*; the guard runs the same steps - restore from git history before this commit
- .github/workflows/qmd-bounded-timeout-guard.yml.ARCHIVED-20260723 - dead file (archived 2026-07-23) - restore from git history before this commit

## Workflow files moved into tests (the steps still run, now as a test inside a suite)

- .github/workflows/dec6-unit-tests.yml - moved, not removed: now dec6-unit-tests (core); the job dec6-tests-wired is deleted (see above) - restore from git history before this commit
- .github/workflows/onb-stubmakers-guard.yml - moved, not removed: now onb-stubmakers-guard (core) - restore from git history before this commit
- .github/workflows/onboarding-reliability-contracts.yml - moved, not removed: now onboarding-reliability-contracts (core), run twice: Python 3.9 and the system python3 - restore from git history before this commit
- .github/workflows/box-update-cadence.yml - moved, not removed: now box-update-cadence (updater) - restore from git history before this commit
- .github/workflows/operator-core-notes-guard.yml - moved, not removed: now operator-core-notes-guard (updater) - restore from git history before this commit
- .github/workflows/pin-follow-trigger-999-guard.yml - moved, not removed: now pin-follow-trigger-999-guard (installer-and-pins) - restore from git history before this commit
- .github/workflows/presentation-engine-pin-parity.yml - moved, not removed: now presentation-engine-pin-parity-tests (installer-and-pins); the cross-repository steps moved to external-parity.yml (daily) - restore from git history before this commit
- .github/workflows/launch-family-parity.yml - moved, not removed: now launch-family-parity-tests (installer-and-pins); the cross-repository steps moved to external-parity.yml (daily) - restore from git history before this commit
- .github/workflows/wfc-consolidation-guard.yml - moved, not removed: now wfc-consolidation-guard and wfc-consolidation-e2e (workforce-consolidation) - restore from git history before this commit
- .github/workflows/wfc-d08-heldout.yml - moved, not removed: now wfc-d08-heldout (workforce-consolidation) - restore from git history before this commit
- .github/workflows/onb-stubclean-guard.yml - moved, not removed: now onb-stubclean-guard (workforce-consolidation) - restore from git history before this commit
- .github/workflows/role-howto-completeness-guard.yml - moved, not removed: now role-howto-completeness-guard (workforce-consolidation) - restore from git history before this commit
- .github/workflows/core-files-guard.yml - moved, not removed: now core-files-guard (workforce-consolidation) - restore from git history before this commit
- .github/workflows/core-company-e2e.yml - moved, not removed: now core-company-e2e (workforce-consolidation) - restore from git history before this commit
- .github/workflows/embedding-integrity-guard.yml - moved, not removed: now the hard-gate job is the test embedding-integrity-guard--hard-gate (memory-and-embeddings); the other jobs were already folded - restore from git history before this commit
- .github/workflows/rescue-rangers-rr028-gates.yml - moved, not removed: now rescue-rangers-rr028-gates (rescue-rangers) - restore from git history before this commit
- .github/workflows/rescue-rangers-rr030-tickets-prune.yml - moved, not removed: now rescue-rangers-rr030-tickets-prune (rescue-rangers) - restore from git history before this commit
- .github/workflows/skill44-e2e.yml - moved, not removed: now skill44-e2e (skill-44-ghl-operator); the summary job e2e-gate-passed is deleted - restore from git history before this commit
- .github/workflows/skill44-install-path.yml - moved, not removed: now skill44-install-path (skill-44-ghl-operator); the summary job install-path-gate-passed is deleted - restore from git history before this commit
- .github/workflows/council-bundle-integrity-after-build.yml - moved, not removed: now council-skill-77 (node-skills), Node 22 only - restore from git history before this commit
- .github/workflows/council-existing-skill22-persona-audit.yml - moved, not removed: now council-skill-77 (node-skills), Node 22 only - restore from git history before this commit
- .github/workflows/council-installed-pack-contract.yml - moved, not removed: now council-skill-77 (node-skills), Node 22 only - restore from git history before this commit
- .github/workflows/council-runtime-node-preflight.yml - moved, not removed: now council-skill-77 (node-skills), Node 22 only - restore from git history before this commit
- .github/workflows/council-wer013-source-qualification.yml - moved, not removed: now council-skill-77 (node-skills), Node 22 only - restore from git history before this commit
- .github/workflows/skill72-motion-graphics-tests.yml - moved, not removed: now skill72-motion-graphics-tests (node-skills) - restore from git history before this commit
- .github/workflows/skill6-recipes-portability.yml - moved, not removed: now skill6-recipes-portability (node-skills), Linux leg only - restore from git history before this commit
- .github/workflows/script-defect-classes-guard.yml - moved, not removed: now the bash32-parse job moved to mac-box-checks.yml; the rest was already folded - restore from git history before this commit
- .github/workflows/hardening-and-fleet-standards-exec-guard.yml - moved, not removed: now the live-darwin job moved to mac-box-checks.yml; the rest was already folded - restore from git history before this commit
- .github/workflows/prebuilt-index-section-tagged-guard.yml - moved, not removed: now the artifact-verify job moved to external-parity.yml (daily); the rest was already folded - restore from git history before this commit

## Jobs and matrix legs dropped (dropped duplicate runs, Trevor decision 2026-12-10)

- Skill 75 whole-tree pytest (one process) - job removed from qc-static.yml by CHECKS-ONB-QC-STATIC - third run of the same tests; the per-file run and the empty-home run remain in suite skill-75-drama-factory - restore from git history before this commit
- Skill 6 macOS browser leg (skill6-recipes-portability, matrix os macos-latest) - dropped duplicate run; the Linux leg stays - restore from git history before this commit
- Council tests on Node 20 and 24 (five council-*.yml workflows, matrix node) - dropped duplicate runs; Node 22 stays (the Node 20 leg asserted that Node 20 is refused; that assertion is no longer run) - restore from git history before this commit
- Skill 44 summary jobs e2e-gate-passed and install-path-gate-passed - they only repeated the result of the real jobs - restore from git history before this commit
- binding-pair-guard job audit-history - informational, never fails - restore from git history before this commit
- presentation-release-matrix job macos-acceptance - cut with the presentations suite; Trevor: keep lean; protects skill output quality, not client boxes - restore from git history before this commit

## Assertions removed because the check they named is gone

- 47-movie-producer/qc-movie-producer.sh and 48-facebook-ad-generator/qc-facebook-ad-generator.sh: the "CI workflow present" assertions for video-pipeline-lockstep.yml and ad-pipeline-lockstep.yml - the workflows are cut (Trevor: keep lean; protects skill output quality, not client boxes) - restore from git history before this commit
