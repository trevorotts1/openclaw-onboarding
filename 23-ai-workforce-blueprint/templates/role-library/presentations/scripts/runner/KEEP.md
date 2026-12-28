# Presentation engine retirement keep list

This is a draft for the onboarding part of U41a. Do not merge it as-is: the intake poller and interview bridge still require `presentation_job.launcher`, and canonical entry still looks for `presentation_job.py` before starting the runner.

Keep these files in `presentation_job/`:

- Direct runner imports: `governor.py`, `hardware_budget.py`, `motion.py`.
- Shared helper closure: `__init__.py`, `approvals.py`, `arc_slides.py`, `artifacts.py`, `capacity.py`, `checkpoint.py`, `citation_validator.py`, `defers.py`, `deliverable_floors.py`, `deliverable_paths.py`, `deliverables.py`, `env_store.py`, `execution_stamp.py`, `gate_read_audit.py`, `gates.py`, `governor_store.py`, `lease.py`, `manifest.py`, `model_catalog.py`, `model_router.py`, `oc_paths.py`, `ocr_verify.py`, `pipeline_interp.py`, `preflight_shadow.py`, `priority_shift_items.py`, `relay.py`, `report.py`, `research_web.py`, `resolve_intake.py`, `resource_profile.py`, `result.py`, `retrieval_store.py`, `runfacts.py`, `scan_roots.py`, `scanners.py`, `state.py`, `support_gate.py`, `vocab.py`, `waivers.py`, `watchdog.py`.
- Shared data: `model_catalog.json`, `ocr-deps.json`, `providers.yaml`, `persona_service/`.

The new picture, page, and extras lanes call `governor.acquire` for Kie.ai. Keep that shared pacing path. The new runner uses its own ledger and file locks; its watchdog is `runner/watchdog.py`.

This draft keeps all tests and leaves `runner/engine_switch.py` unchanged. The launch migration, manifest widths, and guidance still need review; the 999 rebuild (U41b) and Command Center retirement (U38) are separate repository changes.
