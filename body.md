## What this fixes

Z19 (ZH-019, P1): an ad campaign could lose the link between the customer, the approval, the frame selection and the budget when a job resumed. Two proven gaps on the frozen base `e2641e65`:

1. **One picture stood in for two.** `approval_package.build` required an end-picture *file* but never required it to be a *different* picture: a start still copied under `s1-end.png` — or a redo stub handing one file for both roles — approved cleanly, and the approval record bound identical start/end hashes. The provider then makes a still frame and the approval claims an end image the client never chose.
2. **A bare PASS row could stand as the independent review.** `cc_completion._review` accepted any PASS `qc/records.json` row for final-qc/delivery with a reviewer differing from the maker; a producer-authored dict (`{"verdict": "PASS", "reviewer": {...}}`, untyped check, no session, no authority) minted the board's independent-review envelope. The run's own QC gate rejects exactly such records (`qc_gate.validate_record`), so completion evidence was weaker than the gate that produced it.
3. **The created campaign carried no requester mapping.** `cc_sync.enqueue_create` has carried `requester_channel`/`requester_chat_id` (validation.ts 648–650) since S75-033, but no production caller ever passed them, so a delivered campaign card could not be mapped back to the conversation that asked for the work.

## The change

- **`scripts/core/storyboard_director/approval_package.py`** — `build` with end pictures now refuses `END_STILL_SAME_AS_START` when a non-start-only shot's end bytes equal its start bytes. Revision identity already binds both sha256s, so a changed end picture still invalidates exactly its own shot; this adds the distinctness rule the two-picture approval always claimed.
- **`scripts/core/cc_completion.py`** — `_review` additionally validates the PASS record through the run's own `qc_gate.validate_record`; a record the gate would refuse raises `CompletionEvidenceMissing` naming the defect. Real records (session + authority + typed check) pass untouched.
- **`scripts/core/media_campaign_adapter.py`** — `ensure` takes an optional `run_dir` and reads the run's canonical origin through the existing `delivery_outbox.resolve_origin` (the same reader chat and cards share), passing `requester_channel`/`requester_chat_id` to `enqueue_create`. No second origin source; no fields when the run has none.
- **`scripts/core/approval_send.py`** — `park_card` passes its `run_dir` through to `ensure` (one-line).

Fixtures only where the change moved behavior the stub simulated:

- `storyboard_director/test_approval_runner.py` — the redo stub handed the same bytes for both roles, which the new rule forbids; it now writes one file per call, as the shipped `_redo_still` does.
- Two new tests: one approved picture under two names refuses `END_STILL_SAME_AS_START` at the approval and is unreachable at dispatch; a bare PASS row refuses completion evidence naming the defect.
- The F11 card test proves the create body carries the run's origin channel + conversation.

## What already held (verified, unchanged)

- Approval bound to tenant/run scope, exact per-shot revision digest incl. end-still bytes (Z19.1): `approval_bindings` (bidirectional scope, invalidation on changed inputs), `shot_revision`, `_invalidate`, `_presentation_refusal`, `gate_open`.
- One-frame route uses only the valid start input; reference-only rejects frame mixing (`REFERENCE_MIXED_WITH_FRAMES`, `H3_INPUT_ROUTE_MISMATCH`, `END_FRAME_URL_MISSING`, `PROVIDER_FRAME_REQUIRED`) — `frame_support.h3_input_problem` + `provider_frame_refusal`.
- Operation key: ledger `logical_key` is campaign/run+shot+revision-bound through `digest_request` (request carries `shot_id`, storyboard revisions, frame bytes), persisted by `plan` before `reserve` → submit; `unknown-outcome-no-retry` + `_hold_unknown` + `record_provider_lookup` + `RECONCILE_FIRST` gate every resubmission behind recorded provider evidence; recovery is read-only (`job_recovery.recover` mode=ro).
- 999 policy package (skill 75) ships from the separate 999-setup repository; the onboarding source bytes this PR changes are the upstream revision the N package owner carries (no parity bytes changed on O).

## Proof

- `scripts/core/kie_dispatch/test_provider_frame_binding.py`, `scripts/core/storyboard_director/` (9 files), `scripts/core/test_cc_sync_completion_s75_033.py`, `scripts/core/test_dec6_F11_approval_card.py`, `scripts/core/test_cc_sync_outbox.py`, `test_cc_sync_studio.py`, `batch_mode/test_cc_wiring_h3.py`, `intake_preflight/test_stage_machine_w02u1.py`, `test_factory_next.py`, `test_factory_studio.py`, `test_production_process.py`, `kie_dispatch/test_production_process_gate.py`, `tests/test_job_recovery_classification.py`, `scripts/core/test_lane_planner.py`: **267 passed, 0 failed** (6 subtests inside the storyboard count). `approval_bindings.py` self-check: ok.
- No new dependency; stdlib only. No provider call, no spend path touched: the changes only refuse.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
