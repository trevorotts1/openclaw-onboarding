## Z14 — Give every presentation phase an explicit owner and voice rule

**Base:** e2641e650e2c4aa54e22f4721263306609bbb9f4 · **Unit:** Z14 (W5-D008, Muse lane) · Adopted quarantined draft from W5/Z14, verified.

### B1 — Join manifest to policy on exact phase ID
- `policy.py`: added `policy_table()` joining live `PIPELINE-MANIFEST.json` on exact phase id, attaching manifest `owning_role` + `sop_refs`; preserved `NARRATIVE_PHASE_FOR` verbatim.
- `missing_policy_phases()` surfaces drift instead of empty fallback.

### B2 — Brief phases bind media-librarian-ghl-updater, transport approved bytes
- `P-U-BRIEF-SALES` / `P-U-BRIEF-VSL`: `kind=approved-transport`, execution specialist = manifest `media-librarian-ghl-updater`; voice rule = verify digest, never rewrite.
- `page_brief.py`: `audience_topic` block carries run audience/topic verbatim (source named, absent stays absent); `validate_brief` requires the block.

### B3 — Motion audit independent reviewer
- `P8.15-MOTION`: retains manifest `pptx-assembly-specialist` execution owner; `independent_of=P8-ASSEMBLE`, `producer_role` resolved from manifest, `reviewer_roles=(qc-specialist-presentations, qc-specialist-image-presentations)` — producer excluded. Existing `_enforce_qc_independence` in `service.py` already enforces voice differ from producer receipt.

### B4 — Cover all phases exactly once, missing-policy diagnostic, source revision
- Unknown future phase id returns `kind=missing-policy` with named diagnostic, empty specialist (no fabricated owner, no silent voice-off). Empty phase id stays bare-context execution-only.
- `policy_source()` records module + manifest path + sha256 revision over packaged tables for Z16 packaging.
- Human gates stay human (`P-STYLE-PICK` manifest human; `P0A-INTAKE` interview_confirmed gate). No hard-coded 56 total — manifest derives count.
- `service.py` doctor check now fails on missing policies with named phases.
- Fixed `P9-DELIVER` specialist to manifest `audio-demonstration-specialist` (was `delivery-concierge`).

### Tests
- `test_pres053_persona_service.py` + `test_item20_page_brief.py`: 35 passed.
- `test_item21_brief_consumer.py`, `test_pres031_persona_context.py`, `test_pres054_persona_deadline.py`: passed.
- `test_b30_brief_registration.py::test_registration_is_version_neutral` fails on base too (manifest_version 76 vs MIN_MANIFEST_VERSION 75) — pre-existing, unrelated.

No new dependencies. No neighbor-unit files touched (Z16 generated copies remain Z16-owned).

🤖 Generated with [Claude Code](https://claude.com/claude-code)
