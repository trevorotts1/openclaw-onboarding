# Presentation engine retirement keep list

The old engine is removed. The intake poller, the interview bridge and canonical entry start new runs through `runner/engine_switch.py` and need none of the removed files. A run the old engine started (it has a `state.json`) can no longer be resumed; start it again as a new run. With `PRESENTATION_ENGINE=old` every door refuses and says so.

Keep these files in `presentation_job/`:

- Direct runner imports: `governor.py`, `hardware_budget.py`, `motion.py`.
- Shared helper closure: `__init__.py`, `approvals.py`, `arc_slides.py`, `artifacts.py`, `capacity.py`, `checkpoint.py`, `citation_validator.py`, `defers.py`, `deliverable_floors.py`, `deliverable_paths.py`, `deliverables.py`, `env_store.py`, `execution_stamp.py`, `gate_read_audit.py`, `gates.py`, `governor_store.py`, `lease.py`, `manifest.py`, `model_catalog.py`, `model_router.py`, `oc_paths.py`, `ocr_verify.py`, `pipeline_interp.py`, `preflight_shadow.py`, `priority_shift_items.py`, `relay.py`, `report.py`, `research_web.py`, `resolve_intake.py`, `resource_profile.py`, `result.py`, `retrieval_store.py`, `runfacts.py`, `scan_roots.py`, `scanners.py`, `state.py`, `support_gate.py`, `vocab.py`, `waivers.py`, `watchdog.py`.
- Intake poller checks before a start: `credit_preflight.py`, `launch_plan.py`, `model_freshness.py`, `route_honesty.py`.
- The schedule installer's restart check: `recovery_gate.py`.
- Shared data: `model_catalog.json`, `ocr-deps.json`, `providers.yaml`, `persona_service/`.

The new picture, page, and extras lanes call `governor.acquire` for Kie.ai. Keep that shared pacing path. The new runner uses its own ledger and file locks; its watchdog is `runner/watchdog.py`.

`parallel_prompt_worker.py`, `autospawn.py` and `supervisor.py` are removed too: they only served or started removed files. The tests of the removed files are removed with them; manifest widths still need review; the 999 rebuild (U41b) and Command Center retirement (U38) are separate repository changes.
