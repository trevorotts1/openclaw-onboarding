"""F26 follow-up wiring: draft, switch on, restore, the review on record, and build_now dispatch.

Mixed into `Skill44Adapter` (adapter.py); the adapter owns the Result helpers, authority and
full-funnel gate checks, and host file helpers this module calls.
"""
from __future__ import annotations

from typing import Any, Optional

from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal

from . import handoff
from .caf import BUILD_SETTINGS, WORKFLOW_SETTINGS, safe_line

WIRING_RECORD = "automation_wiring"
REVIEW_RECORD = "automation_review"
DEPARTMENT = "crm"
P5_STEP = "P5"


class WiringMixin:
    # ---- the wiring prerequisites: published page, hand-off, approved emails, form ----------------
    def _wiring_prereqs(self, scoped: dict, *, page_key: str, form_id: str, emails: Any) -> dict:
        client, run, loc = scoped["client_id"], scoped["run_id"], scoped["location_id"]
        missing, outside = [], []
        handoff_bytes, hdoc = None, None
        handoff_file = handoff.HANDOFF_PATH
        try:
            handoff_bytes = self._fetch(client, run, handoff_file)
        except NotAvailable:
            made = self._handoff_of(scoped, page_key)
            if made:
                handoff_file = f"automation/{_safe_seg(page_key)}/automation-handoff.json"
                self._keep_json(client, run, handoff_file, made)
                handoff_bytes = self._fetch(client, run, handoff_file)
            else:
                missing.append(f"the Skill 71 automation hand-off {handoff.HANDOFF_PATH} is missing, and page.install has "
                               f"not put the page {page_key!r} in Convert & Flow, so there is nothing to make it from")
        if handoff_bytes is not None:
            hdoc, problem = handoff.parse_json_bytes(handoff_bytes)
            if problem:
                missing.append(f"{handoff_file} {problem}")
            else:
                missing.extend(handoff.handoff_reasons(hdoc, location_id=loc))
        intake = None
        try:
            intake_bytes = self._fetch(client, run, handoff.INTAKE_PATH)
        except NotAvailable:
            if handoff_file != handoff.HANDOFF_PATH:  # a page Skill 56 or 49 built has no Skill 71 intake
                intake_bytes = b"{}"
            else:
                missing.append("intake.json is missing; the page's publish target is not known")
                intake_bytes = None
        if intake_bytes is not None:
            intake, problem = handoff.parse_json_bytes(intake_bytes)
            if problem:
                missing.append(f"intake.json {problem}")
            else:
                if handoff_file != handoff.HANDOFF_PATH:  # page.install put this page in Convert & Flow, and page.build names no target
                    intake = {"publish_target": handoff.CONVERT_AND_FLOW, **intake}
                outside.extend(handoff.intake_reasons(intake))
        outside.extend(handoff.outside_host_reasons(hdoc, intake))
        destinations = self.store.find(client, "destination", run_id=run)
        if hdoc is not None:
            missing.extend(handoff.published_page_reasons(
                destinations, page_key=page_key, page_id=hdoc.get("page_id") or "", location_id=loc))
        else:
            dest, page = handoff.find_page(destinations, page_key)
            if dest is None:
                missing.append(f"no destination record for this run names the page {page_key!r}")
            elif page.get("state") != "published":
                missing.append(f"the page {page_key!r} is {page.get('state')!r}, not published to Convert & Flow")
        if hdoc is not None and isinstance(hdoc.get("forms"), list):
            form_ids = [f.get("form_id") for f in hdoc["forms"] if isinstance(f, dict)]
            if form_id not in form_ids:
                missing.append(f"form_id {form_id!r} is not a verified form in the automation hand-off")
        bodies = {}
        for item in emails if isinstance(emails, list) else ():
            if isinstance(item, dict) and isinstance(item.get("body_file"), str):
                try:
                    bodies[item["body_file"]] = self._fetch(client, run, item["body_file"]).decode("utf-8", "replace")
                except NotAvailable:
                    pass
        missing.extend(handoff.email_reasons(emails, bodies))
        return {"missing": _uniq(missing), "outside_host": _uniq(outside), "handoff": hdoc, "handoff_file": handoff_file,
                "handoff_sha256": handoff.sha256_hex(handoff_bytes) if handoff_bytes is not None else None,
                "intake": intake, "bodies": bodies}

    def _handoff_of(self, scoped: dict, page_key: str) -> Optional[dict]:
        """The hand-off of a page this engine installed itself, from its own records: Skill 71 writes one only
        for a page its own install stage put there, and the engine installs through Skill 6 (F25)."""
        client, run = scoped["client_id"], scoped["run_id"]
        page = self.store.get(client, "skill06_current", f"{run}:{page_key}:A")
        if not page:
            return None
        forms = {copy["body"]["form_id"] for copy in self.store.find(client, "form_copy", run_id=run) if copy["body"]["page_key"] == page_key}
        return {"location_id": page["location_id"], "funnel_id": page["body"]["funnel_id"], "page_id": page["body"]["page_id"],
                "forms": [{"form_id": form_id} for form_id in sorted(forms)]}

    def _prereq_result(self, command: dict, ctx: dict):
        if ctx["outside_host"]:
            return self._refused(
                command, "This plan is refused: " + ctx["outside_host"][0], failure_code="unsupported",
                retry="never",
                recovery_action="Use a page published inside Convert & Flow; this product never hosts pages elsewhere.",
                details={"outside_host": ctx["outside_host"][:8]})
        if ctx["missing"]:
            return self._refused(
                command, "Cannot wire this follow-up: " + ctx["missing"][0],
                failure_code="missing_prerequisite", retry="after_owner",
                recovery_action="Fix the missing prerequisite first: " + "; ".join(ctx["missing"]),
                details={"missing": ctx["missing"][:8]})
        return None

    # ---- stored records ----------------------------------------------------------------------------
    def _next_revision(self, client_id: str, kind: str, record_id: str):
        current = self.store.get(client_id, kind, record_id)
        return (current["revision"] + 1 if current else 1), current

    def _put_wiring(self, *, scoped: dict, page_key: str, body: dict) -> dict:
        record_id = f"{scoped['run_id']}:{page_key}"
        revision, _current = self._next_revision(scoped["client_id"], WIRING_RECORD, record_id)
        record = records.new("stored_record", client_id=scoped["client_id"], workspace_id=scoped["workspace_id"],
                             location_id=scoped["location_id"], run_id=scoped["run_id"], kind=WIRING_RECORD,
                             record_id=record_id, revision=revision, body=dict(body, page_key=page_key))
        return self.store.put(WIRING_RECORD, record)

    def _wiring_for_workflow(self, client_id: str, run_id: str, workflow_id: str) -> Optional[dict]:
        for record in self.store.find(client_id, WIRING_RECORD, run_id=run_id):
            if (record.get("body") or {}).get("workflow_id") == workflow_id:
                return record
        return None

    def _receipt_file(self, scoped: dict, page_key: str, body: dict) -> str:
        rel = f"automation/{_safe_seg(page_key)}/receipt.json"
        return self._keep_json(scoped["client_id"], scoped["run_id"], rel, body)

    def _finish_running_job(self, command: dict, result_ref: str) -> None:
        """A claimed job for this same request is finished with the receipt the run produced."""
        try:
            jobs = self.store.jobs(command["client_id"], command["run_id"])
        except Exception:  # noqa: BLE001 — job bookkeeping never undoes a filed receipt
            return
        for job in jobs:
            if job.get("action") != command["action"] or job.get("inputs") != command["inputs"]:
                continue
            if job.get("state") != "running" or not job.get("runner"):
                continue
            try:
                self.store.finish_job(command["client_id"], job["job_id"], job["runner"], "done",
                                      result_ref=result_ref)
            except Refusal:
                pass
            return

    # ---- follow_up.draft: precheck, build as draft, export read-back -----------------------------
    def _follow_up_draft(self, command: dict) -> dict:
        grant, refused = self._grant(command)
        if refused:
            return refused
        mode = handoff.plan_mode_answers(command["inputs"]["re_entry"])
        plan_grant, refused = self._grant(command, "plan_build", needs=(
            "Skill 44's PLAN MODE builds only under a yes of kind plan_build that carries "
            f"publish:{mode['publish_intent']} and reentry:{mode['re_entry']}; automation_write does not count."))
        if refused:
            return refused
        gate, refused = self._p5_gate(command)
        if refused:
            return refused
        client, run, inputs = command["client_id"], command["run_id"], command["inputs"]
        page_key = inputs["page_key"]
        existing = self.store.get(client, WIRING_RECORD, f"{run}:{page_key}")
        if existing and existing["body"].get("state") == "turned_on":
            return self._refused(command, "This follow-up is already switched on; it is not drafted again.",
                                 failure_code="conflict", retry="never",
                                 recovery_action="Restore an earlier follow-up with follow_up.restore instead.")
        ctx = self._wiring_prereqs(command, page_key=page_key, form_id=inputs["form_id"], emails=inputs["emails"])
        refused = self._prereq_result(command, ctx)
        if refused:
            return refused
        plan_yes, refused = self._gate_yes(command, plan_grant)
        if refused:
            return refused
        unsaid = handoff.plan_mode_scope_missing(mode, plan_yes["scope"])
        if unsaid:
            return self._not_authorized(
                command, f"The owner's plan_build yes does not carry {' and '.join(unsaid)}, which Skill 44's "
                         "PLAN MODE looks for in its scope, so nothing was built.", mismatch="scope", retry="never",
                recovery="Command Center has to keep the owner's two answers with a plan_build yes first; "
                         "asking the owner again changes nothing until it does.")
        gate_yes, refused = self._gate_yes(command, grant)
        if refused:
            return refused
        hdoc, bodies, emails, re_entry = ctx["handoff"], ctx["bodies"], inputs["emails"], inputs["re_entry"]
        document, wf_key, wf_name = handoff.build_document(
            run_id=run, page_key=page_key, form_id=inputs["form_id"], start_tag=inputs["start_tag"],
            re_entry=re_entry, emails=emails, bodies=bodies)
        build = document["builds"][0]
        folder = build["workflows"][0]["folder"]
        steps = build["workflows"][0]["steps"]
        base = f"automation/{_safe_seg(page_key)}"
        plan_rel = f"{base}/automation-builds.json"
        plan_ws = self._keep_json(client, run, plan_rel, document)
        plan_sha = handoff.sha256_hex(handoff.canonical_bytes(document))
        model = None
        try:
            connection = self.host.model_connection("writer")
            if isinstance(connection, dict):
                model = connection.get("model")
        except Exception:  # noqa: BLE001 — naming the build model is optional in the plan-mode file
            model = None
        mode_rel = f"{base}/plan-mode.json"
        self._keep_json(client, run, mode_rel, handoff.plan_mode_record(
            approval_id=plan_yes["approval_id"], plan_hash=plan_yes["plan_sha256"], re_entry=re_entry,
            build_model=model))
        pre_rel = f"{base}/precheck-plan.json"
        pre_ws = self._keep_json(client, run, pre_rel, handoff.precheck_plan(
            folder=folder, workflow_key=wf_key, workflow_name=wf_name, start_tag=inputs["start_tag"], steps=steps))
        journal_rel = f"{base}/journal.jsonl"
        run_folder = self.host.run_folder(client, run)
        env = self._write_env(command, gate_yes)

        outcome = self.caf.run_caf(["--experimental", "workflows", "precheck", "--from-plan", pre_rel],
                                   settings=BUILD_SETTINGS, environment=env, folder=run_folder)
        if outcome.timed_out or not outcome.ok:
            return self._child_failed(command, outcome, "checking the workflow's prerequisites")
        report = outcome.data if isinstance(outcome.data, dict) else {}
        not_ready = list(report.get("missing") or []) + list(report.get("unverified") or []) + list(report.get("errors") or [])
        if report.get("ok") is not True or not_ready:
            detail = "; ".join(str(x) for x in not_ready[:4]) or "the precheck report is not ok"
            return self._failed(command, "Skill 44's precheck did not pass: " + detail, failure_code="check_failed",
                                recovery_action="Create the missing prerequisites in Convert & Flow first, then draft again.",
                                details={"precheck": not_ready[:8]})

        outcome = self.caf.run_caf(["--experimental", "workflows", "build", "--from-automation-build", plan_rel,
                                    "--journal", journal_rel, "--plan-mode-file", mode_rel],
                                   settings=BUILD_SETTINGS, environment=env, folder=run_folder)
        if outcome.timed_out or not outcome.ok:
            return self._child_failed(command, outcome, "building the draft follow-up workflow")
        stats = outcome.data if isinstance(outcome.data, dict) else {}
        errors = stats.get("errors") or []
        if errors:
            return self._failed(command, "Skill 44's build reported errors: " + "; ".join(str(e) for e in errors[:3]),
                                failure_code="check_failed",
                                recovery_action="Read the build errors and fix the plan before trying again.",
                                details={"errors": [safe_line(e) for e in errors[:8]]})
        wf_ids = stats.get("workflow_ids") if isinstance(stats.get("workflow_ids"), dict) else {}
        campaign_key = f"{build['id']}__{wf_key}"
        workflow_id = wf_ids.get(campaign_key) or (next(iter(wf_ids.values())) if len(wf_ids) == 1 else None)
        if not workflow_id:
            return self._failed(command, "Skill 44's build answered without a workflow id.", failure_code="check_failed",
                                recovery_action="Read caf workflows list before any retry.")

        export_rel = f"{base}/export.json"
        outcome = self.caf.run_caf(["--experimental", "workflows", "export", "--workflow-id", str(workflow_id),
                                    "--out", export_rel],
                                   settings=WORKFLOW_SETTINGS, environment=env, folder=run_folder)
        if outcome.timed_out:
            return self._unknown(command, "reading the draft workflow back")
        if not outcome.ok:
            return self._failed(command, "The workflow was built but the export read-back failed: "
                                         + (outcome.error or "Skill 44 refused"),
                                failure_code="check_failed",
                                recovery_action="Run caf workflows export for this workflow and check it before any retry.")
        try:
            exported_bytes = self.host.fetch_file(client, run, export_rel)
        except NotAvailable:
            return self._failed(command, "caf workflows export wrote no file in this run.", failure_code="check_failed",
                                recovery_action="Run caf workflows export again and read the workflow back.")
        export_ws = self.host.keep_file(client, run, export_rel, exported_bytes)
        export_doc, problem = handoff.parse_json_bytes(exported_bytes)
        draft_reasons = ([f"export {problem}"] if problem else []) + handoff.draft_export_reasons(export_doc)
        if draft_reasons:
            return self._failed(command, "The draft read-back failed: " + draft_reasons[0],
                                failure_code="check_failed",
                                recovery_action="Read the exported workflow; a draft with an inactive trigger is "
                                                "required before a follow-up is offered.",
                                details={"reasons": draft_reasons[:8]})
        journal_ws = None
        try:
            journal_ws = self.host.keep_file(client, run, journal_rel, self.host.fetch_file(client, run, journal_rel))
        except NotAvailable:
            pass
        prior = dict(existing["body"]) if existing else {}
        body = {**prior, "form_id": inputs["form_id"], "start_tag": inputs["start_tag"], "emails": emails,
                "re_entry": re_entry, "publish_intent": "draft", "handoff_file": ctx["handoff_file"],
                "handoff_sha256": ctx["handoff_sha256"], "handoff_page_id": hdoc["page_id"],
                "workflow_id": str(workflow_id), "workflow_name": wf_name, "folder": folder,
                "build_method": "caf-cli", "draft": True, "switched_on": False, "export_file": export_ws,
                "plan_file": plan_ws, "plan_sha256": plan_sha, "precheck_file": pre_ws,
                "precheck": {"ok": True}, "journal_file": journal_ws,
                "build_stats": {k: stats.get(k) for k in ("workflows_created", "steps_saved", "triggers_created",
                                                          "readback") if k in stats},
                "grant": grant, "gate": gate, "state": "drafted", "drafted_at": self._at()}
        for stale in ("turned_on_at", "export_file_after", "restored_at"):
            body.pop(stale, None)
        stored = self._put_wiring(scoped=command, page_key=page_key, body=body)
        receipt_ws = self._receipt_file(command, page_key, stored["body"])
        self._finish_running_job(command, receipt_ws)
        return self._done(command, "The follow-up was built as a draft with its trigger inactive.",
                          {"workflow_id": str(workflow_id), "switched_on": False, "export_file": export_ws},
                          object_refs=[{"kind": "workflow", "id": command["target"]["id"]}],
                          evidence=receipt_ws, observed_version=stored["revision"])

    # ---- follow_up.turn_on: prerequisites, independent review and authority, then switch on ------
    def _follow_up_turn_on(self, command: dict) -> dict:
        grant, refused = self._grant(command)
        if refused:
            return refused
        write_grant, refused = self._grant(command, "automation_write", needs=(
            "Skill 44's gate lets a write through only under a yes of kind automation_write; publish does not count."))
        if refused:
            return refused
        gate, refused = self._p5_gate(command)
        if refused:
            return refused
        client, run = command["client_id"], command["run_id"]
        workflow_id = command["inputs"]["workflow_id"]
        record = self._wiring_for_workflow(client, run, workflow_id)
        if record is None:
            return self._refused(command, f"No drafted follow-up receipt names workflow {workflow_id!r}.",
                                 failure_code="missing_prerequisite", retry="after_owner",
                                 recovery_action="Draft the follow-up with follow_up.draft first.")
        body = record["body"]
        if body.get("state") == "turned_on" or body.get("switched_on") is True:
            return self._refused(command, "This follow-up is already switched on.", failure_code="conflict",
                                 retry="never",
                                 recovery_action="Read the workflow in Convert & Flow; nothing was sent again.")
        if body.get("state") not in ("drafted", "restored"):
            return self._refused(command, f"The follow-up is {body.get('state')!r}; only a drafted follow-up can be switched on.",
                                 failure_code="missing_prerequisite", retry="after_owner",
                                 recovery_action="Complete follow_up.draft first.")
        page_key = body.get("page_key")
        ctx = self._wiring_prereqs(command, page_key=page_key, form_id=body.get("form_id"),
                                   emails=body.get("emails"))
        if ctx["handoff"] is not None and ctx["handoff"].get("page_id") != body.get("handoff_page_id"):
            ctx["missing"].append("the automation hand-off's page_id has changed since the draft was built")
        refused = self._prereq_result(command, ctx)
        if refused:
            return refused
        review = self.store.get(client, REVIEW_RECORD, f"{run}:{page_key}")
        blocks = handoff.review_reasons(review, workflow_id=workflow_id)
        if blocks:
            return self._refused(command, "Activation is blocked: " + blocks[0],
                                 failure_code="missing_prerequisite", retry="after_owner",
                                 recovery_action="Get the independent review on record first: " + "; ".join(blocks),
                                 details={"review_blocks": blocks[:6]})
        try:
            export_bytes = self._fetch(client, run, body.get("export_file") or "")
        except NotAvailable:
            export_bytes = None
        export_doc, problem = handoff.parse_json_bytes(export_bytes or b"")
        draft_reasons = ([f"export {problem}"] if problem else []) + handoff.draft_export_reasons(export_doc)
        if draft_reasons:
            return self._refused(command, "Activation is blocked: " + draft_reasons[0],
                                 failure_code="missing_prerequisite", retry="after_owner",
                                 recovery_action="Draft the follow-up again and read its draft back before switching it on.",
                                 details={"reasons": draft_reasons[:6]})
        trigger = handoff.trigger_for_activation(export_doc)
        if trigger is None:
            return self._refused(command, "Activation is blocked: the draft export carries no trigger to switch on.",
                                 failure_code="missing_prerequisite", retry="after_owner",
                                 recovery_action="Read the exported workflow and draft it again.")
        base = f"automation/{_safe_seg(page_key)}"
        trigger_rel = f"{base}/trigger-on.json"
        self._keep_json(client, run, trigger_rel, trigger)
        run_folder = self.host.run_folder(client, run)
        gate_yes, refused = self._gate_yes(command, write_grant)
        if refused:
            return refused
        env = self._write_env(command, gate_yes, draft_only=False)
        outcome = self.caf.run_caf(["--experimental", "workflows", "patch-trigger", "--workflow-id", workflow_id,
                                    "--trigger-json", trigger_rel],
                                   settings=WORKFLOW_SETTINGS, environment=env, folder=run_folder)
        if outcome.timed_out or not outcome.ok:
            return self._child_failed(command, outcome, "switching the follow-up on")
        after_rel = f"{base}/export-after.json"
        back = self.caf.run_caf(["--experimental", "workflows", "export", "--workflow-id", workflow_id,
                                 "--out", after_rel],
                                settings=WORKFLOW_SETTINGS, environment=env, folder=run_folder)
        if back.timed_out:
            return self._unknown(command, "reading the switched-on workflow back")
        if not back.ok:
            return self._failed(command, "The switch-on was sent but the read-back export failed: "
                                         + (back.error or "Skill 44 refused"),
                                failure_code="check_failed",
                                recovery_action="Run caf workflows export for this workflow and confirm its trigger before anything else.")
        try:
            after_bytes = self.host.fetch_file(client, run, after_rel)
        except NotAvailable:
            return self._failed(command, "The read-back export wrote no file in this run.", failure_code="check_failed",
                                recovery_action="Run caf workflows export again and confirm the trigger is active.")
        after_ws = self.host.keep_file(client, run, after_rel, after_bytes)
        after_doc, problem = handoff.parse_json_bytes(after_bytes)
        active_reasons = ([f"export {problem}"] if problem else []) + handoff.active_export_reasons(after_doc)
        if active_reasons:
            return self._failed(command, "The switch-on was not observed in the export: " + active_reasons[0],
                                failure_code="check_failed",
                                recovery_action="Read the workflow in Convert & Flow; do not report it on until "
                                                "the export shows the trigger active.",
                                details={"reasons": active_reasons[:6]})
        new_body = {**body, "state": "turned_on", "switched_on": True, "grant": grant,
                    "export_file_after": after_ws, "turned_on_at": self._at()}
        stored = self._put_wiring(scoped=command, page_key=page_key, body=new_body)
        receipt_ws = self._receipt_file(command, page_key, stored["body"])
        return self._done(command, "The follow-up was switched on under the owner's publish approval.",
                          {"workflow_id": workflow_id, "switched_on": True},
                          object_refs=[{"kind": "workflow", "id": command["target"]["id"]}],
                          evidence=receipt_ws, observed_version=stored["revision"])

    # ---- follow_up.restore: put an earlier follow-up back and read it back ------------------------
    def _follow_up_restore(self, command: dict) -> dict:
        grant, refused = self._grant(command)
        if refused:
            return refused
        client, run, inputs = command["client_id"], command["run_id"], command["inputs"]
        workflow_id, snapshot_file = inputs["workflow_id"], inputs["snapshot_file"]
        record = self._wiring_for_workflow(client, run, workflow_id)
        if record is None:
            return self._refused(command, f"No follow-up receipt names workflow {workflow_id!r}.",
                                 failure_code="missing_prerequisite", retry="after_owner",
                                 recovery_action="Draft the follow-up before restoring it.")
        body = record["body"]
        page_key = body["page_key"]
        base = f"automation/{_safe_seg(page_key)}"
        try:
            snap_bytes = self._fetch(client, run, snapshot_file)
        except NotAvailable:
            return self._refused(command, f"snapshot_file {snapshot_file!r} is not in this run's folder.",
                                 failure_code="missing_prerequisite", retry="after_owner",
                                 recovery_action="Restore from a snapshot kept in this run's folder.")
        snap_doc, problem = handoff.parse_json_bytes(snap_bytes)
        if problem or not isinstance(snap_doc, dict) or "name" not in snap_doc or (
                "workflowData" not in snap_doc and not isinstance(snap_doc.get("definition"), dict)):
            return self._refused(command, f"snapshot_file {snapshot_file!r} is not a workflow snapshot.",
                                 failure_code="invalid_input", retry="never",
                                 recovery_action="Use a snapshot caf captured before a change (name and workflowData).")
        snap_rel = f"{base}/restore-source.json"
        self.host.keep_file(client, run, snap_rel, snap_bytes)
        run_folder = self.host.run_folder(client, run)
        gate_yes, refused = self._gate_yes(command, grant)
        if refused:
            return refused
        env = self._write_env(command, gate_yes)
        outcome = self.caf.run_caf(["--experimental", "workflows", "restore", "--workflow-id", workflow_id,
                                    "--snapshot", snap_rel],
                                   settings=WORKFLOW_SETTINGS, environment=env, folder=run_folder)
        if outcome.timed_out or not outcome.ok:
            return self._child_failed(command, outcome, "restoring the earlier follow-up")
        back_rel = f"{base}/restore-readback.json"
        back = self.caf.run_caf(["--experimental", "workflows", "export", "--workflow-id", workflow_id,
                                 "--out", back_rel],
                                settings=WORKFLOW_SETTINGS, environment=env, folder=run_folder)
        if back.timed_out:
            return self._unknown(command, "reading the restored follow-up back")
        if not back.ok:
            return self._failed(command, "The restore was sent but the read-back failed: "
                                         + (back.error or "Skill 44 refused"),
                                failure_code="check_failed",
                                recovery_action="Run caf workflows export and confirm the restored workflow before anything else.")
        try:
            back_bytes = self.host.fetch_file(client, run, back_rel)
        except NotAvailable:
            return self._failed(command, "The read-back export wrote no file in this run.", failure_code="check_failed",
                                recovery_action="Run caf workflows export again and confirm the restored workflow.")
        back_ws = self.host.keep_file(client, run, back_rel, back_bytes)
        back_doc, problem = handoff.parse_json_bytes(back_bytes)
        if problem or not isinstance(back_doc, dict) or not back_doc.get("name"):
            return self._failed(command, "The restored follow-up could not be read back.", failure_code="check_failed",
                                recovery_action="Read the workflow in Convert & Flow before anything else.")
        active = handoff.trigger_active_flag(back_doc)
        new_body = {**body, "state": "restored", "switched_on": bool(active), "grant": grant,
                    "snapshot_file": snapshot_file, "readback_file": back_ws, "restored_at": self._at()}
        stored = self._put_wiring(scoped=command, page_key=page_key, body=new_body)
        receipt_ws = self._receipt_file(command, page_key, stored["body"])
        return self._done(command, "The earlier follow-up was put back and read back.",
                          {"workflow_id": workflow_id, "read_back": True},
                          object_refs=[{"kind": "workflow", "id": command["target"]["id"]}],
                          evidence=receipt_ws, observed_version=stored["revision"])

    # ---- the independent review on record (the quality report the board holds) -------------------
    def record_review(self, client_id: str, run_id: str, page_key: str, review: dict) -> dict:
        """Store the independent review of one drafted follow-up; its decision blocks activation."""
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        if not isinstance(run_id, str) or not run_id or not isinstance(page_key, str) or not page_key:
            raise Refusal("a review names its run_id and page_key")
        if not isinstance(review, dict) or not isinstance(review.get("workflow_id"), str) or not review["workflow_id"]:
            raise Refusal("a review must name its workflow_id")
        builder, reviewer = review.get("builder_model"), review.get("reviewer_model")
        if not (isinstance(builder, str) and builder.strip()) or not (isinstance(reviewer, str) and reviewer.strip()):
            raise Refusal("a review must name the builder's model and the reviewer's model")
        if not isinstance(review.get("passed"), bool):
            raise Refusal("a review must say whether it passed")
        qc = review.get("qc")
        if not isinstance(qc, dict):
            raise Refusal("a review must carry Skill 44's quality report (qc)")
        body = {"page_key": page_key, "workflow_id": review["workflow_id"],
                "builder_model": builder.strip(), "reviewer_model": reviewer.strip(),
                "independent": builder.strip() != reviewer.strip(), "passed": review["passed"],
                "qc": {"script": str(qc.get("script") or "qc-built-workflow.sh"),
                       "exit_code": qc.get("exit_code"), "checklist_complete": qc.get("checklist_complete"),
                       "wf_items": qc.get("wf_items"), "rubric": qc.get("rubric")},
                "recorded_at": records.time_text(self.now())}
        if review.get("notes") is not None:
            body["notes"] = safe_line(review["notes"])
        record_id = f"{run_id}:{page_key}"
        wiring = self.store.get(client_id, WIRING_RECORD, record_id)
        if wiring is None:
            raise Refusal(f"no follow-up wiring record for {page_key!r} in run {run_id!r}; draft it first")
        revision, _ = self._next_revision(client_id, REVIEW_RECORD, record_id)
        record = records.new("stored_record", client_id=client_id, workspace_id=wiring["workspace_id"],
                             location_id=wiring["location_id"], run_id=run_id, kind=REVIEW_RECORD,
                             record_id=record_id, revision=revision, body=body)
        return self.store.put(REVIEW_RECORD, record)

    # ---- build_now: Skill 6's hand-off -> one dispatched job (F26-A1) -----------------------------
    def dispatch_handoff(self, client_id: str, run_id: str, *, page_key: str, form_id: str, start_tag: str,
                         emails: list, re_entry: str, origin: Optional[dict] = None) -> dict:
        """Turn Skill 6's `routing/skill44-handoff.json` build_now automations into ONE due job.

        Returns {"dispatched": True, "job", "job_id", "request_key", "build_now", "record_revision"}
        or {"dispatched": False, "missing": [...], "job": None}. The job's request key is derived
        from the run and the wiring inputs, so a repeated call resumes the same job.
        """
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        inputs = {"page_key": page_key, "form_id": form_id, "start_tag": start_tag, "emails": emails,
                  "re_entry": re_entry}
        broken = validate.problems(inputs, tables.actions()["follow_up.draft"]["inputs"], "actions.json", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        campaign = self.store.get(client_id, "campaign", run_id)
        if campaign is None:
            return {"dispatched": False, "missing": ["no campaign record is stored for this run"], "job": None}
        missing, outside = [], []
        raw, doc = None, None
        try:
            raw = self._fetch(client_id, run_id, handoff.SKILL6_HANDOFF_PATH)
        except NotAvailable:
            missing.append(f"{handoff.SKILL6_HANDOFF_PATH} is missing; Skill 6 writes it when P4 verifies")
        if raw is not None:
            doc, problem = handoff.parse_json_bytes(raw)
            if problem:
                missing.append(f"{handoff.SKILL6_HANDOFF_PATH} {problem}")
        build_now = []
        if doc is not None:
            outside.extend(handoff.outside_host_reasons(doc))
            loc = doc.get("location_id")
            if loc is not None and loc != campaign["location_id"]:
                missing.append(f"the Skill 6 hand-off is for location {loc!r}, not this campaign's location")
            to_build = doc.get("to_build")
            if not isinstance(to_build, list):
                missing.append("the Skill 6 hand-off lists no to_build automations")
            else:
                build_now = [a for a in to_build if isinstance(a, dict) and a.get("build_now") is True]
                if not build_now:
                    missing.append("no build_now automation is listed in routing/skill44-handoff.json")
        gate = None
        try:
            answer = self.full_funnel_gate.may_start(client_id, run_id, P5_STEP)
        except Exception:  # noqa: BLE001 — a gate that cannot answer refuses, nothing starts
            answer = None
        if answer is None:
            missing.append("this run is not known to the full-funnel gate, so P5 does not start")
        else:
            try:
                gate = records.check_shape("gate_answer", answer)
            except records.ContractError:
                missing.append("the full-funnel gate answered in a form this module cannot read")
            else:
                if gate["allowed"] is not True:
                    missing.extend(gate["missing"] or ["a required stage is not complete"])
        ctx = self._wiring_prereqs({"client_id": client_id, "run_id": run_id, "location_id": campaign["location_id"]},
                                   page_key=page_key, form_id=form_id, emails=emails)
        missing.extend(ctx["missing"])
        outside.extend(ctx["outside_host"])
        missing, outside = _uniq(missing), _uniq(outside)
        if outside:
            return {"dispatched": False, "missing": outside, "outside_host": outside, "job": None,
                    "reason": "outside_host"}
        if missing:
            return {"dispatched": False, "missing": missing, "job": None, "reason": "missing_prerequisite"}
        job = self.work_orders.queue_step(campaign, "follow_up.draft", "follow_up.draft", inputs,
                                          doer="agent", department=DEPARTMENT,
                                          origin=origin or campaign.get("origin"))
        record_id = f"{run_id}:{page_key}"
        existing = self.store.get(client_id, WIRING_RECORD, record_id)
        ids = [str(a.get("automation_id")) for a in build_now]
        if existing is not None and existing["body"].get("job_id") == job["job_id"] and \
                existing["body"].get("state") in ("dispatched", "drafted", "turned_on", "restored"):
            return {"dispatched": True, "job": job, "job_id": job["job_id"], "request_key": job["request_key"],
                    "build_now": existing["body"].get("build_now", ids), "record_revision": existing["revision"],
                    "resumed": True}
        prior = dict(existing["body"]) if existing else {}
        body = {**prior, "form_id": form_id, "start_tag": start_tag, "emails": emails, "re_entry": re_entry,
                "publish_intent": "draft", "handoff_file": handoff.SKILL6_HANDOFF_PATH,
                "handoff_sha256": handoff.sha256_hex(raw or b""),
                "handoff_page_id": (ctx["handoff"] or {}).get("page_id"), "build_now": ids,
                "job_id": job["job_id"], "request_key": job["request_key"], "gate": gate,
                "state": "dispatched", "dispatched_at": records.time_text(self.now())}
        revision, _ = self._next_revision(client_id, WIRING_RECORD, record_id)
        record = records.new("stored_record", client_id=client_id, workspace_id=campaign["workspace_id"],
                             location_id=campaign["location_id"], run_id=run_id, kind=WIRING_RECORD,
                             record_id=record_id, revision=revision, body=dict(body, page_key=page_key))
        self.store.put(WIRING_RECORD, record)
        return {"dispatched": True, "job": job, "job_id": job["job_id"], "request_key": job["request_key"],
                "build_now": ids, "record_revision": revision, "resumed": False}


def _uniq(items):
    seen, out = set(), []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _safe_seg(value: str) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value)) or "page"
