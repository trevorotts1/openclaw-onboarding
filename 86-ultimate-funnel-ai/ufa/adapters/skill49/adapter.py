"""The Skill 49 adapter (F23): a multi-step page set, one step at a time.

`Skill49Adapter` is the real `skill49` module behind the frozen `Module` interface
(`ufa/core/contracts/interfaces.py`). Its one action is `page_set.build` ("Build a funnel of several
steps"): given a set key, a style, an offer revision and a list of steps it

1. asks the full-funnel gate (F08) whether P4, Web, may start; a run the gate does not know, or a
   run whose earlier stages are not done, starts nothing;
2. reads the step map from Skill 49's own tables (signature) or Skill 56's stage list
   (direct_response) and refuses any step set with a dead end: every path must end at thank-you;
3. reviews the offer across the set on Skill 49's launch record: one currency, an approved price
   for every offer, a repeating price with its interval, an installment schedule that adds up,
   the bump priced when it is on, every offer granting what the buyer gets, and what an offer
   requires granted by an earlier purchase (F23-A1). A sale is counted only from a paid line of
   an order view built from a verified purchase snapshot, never from a thank-you view (F23-A2);
4. builds each step page through its Skill 49 consumer adapter (signature) or Skill 56's front
   door (direct_response), asking Skill 71's wrapper for design system 2 where the wrapper
   accepts it; a page carrying a card, expiry or security-code field is refused (F23-A2);
5. scores every step page with Skill 71's look in its look-only mode (D11), one look folder per
   step page, the reviewer in a session of its own (F23-A4). A step whose look does not pass is
   named and the set is not called finished;
6. keeps the stable step map and prior releases in the store: each built step as a stored record
   of kind `page_revision` that the F25 install path reads, and the set as a stored record of
   kind `page_set` whose next revision keeps the earlier release as its prior.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from ufa.core.contracts import records, tables
from ufa.core.contracts.interfaces import NotAvailable
from ufa.releases.history.history import write_note

from . import builders, checks, look
from . import steps as step_rules
from .steps import SetError, line_text

ACTION = "page_set.build"
MODULE = "skill49"
# The frozen which-skill job that names each style's builder.
JOB_FOR_STYLE = {"signature": "funnel_of_steps", "direct_response": "direct_response_stack"}
DESIGN_SYSTEMS = 2
SCRIPT_SRC = re.compile(r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)


def _scripts(html):
    return [m.group(1) for m in SCRIPT_SRC.finditer(html)]


class Skill49Adapter:
    """The engine's adapter for Skill 49: one multi-step page set (F23)."""

    module = MODULE

    def __init__(self, host, store, *, full_funnel_gate, routes, now=None, timeout=600):
        self.host, self.store = host, store
        self.full_funnel_gate, self.routes = full_funnel_gate, routes
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.timeout = timeout

    # ---- the Module interface ---------------------------------------------------------------------

    def handle(self, command):
        """The checked Result of one checked Command; raises ContractError only for a broken Command."""
        records.check("command", command)
        spec = tables.actions().get(command.get("action"))
        if not spec or spec.get("module") != self.module or command["action"] != ACTION:
            return self._refused(command, "This is not something this part can do.", "unsupported",
                                 "Ask for it in another way.")
        try:
            return self._build_set(command)
        except SetError as exc:
            if exc.state == "unknown":
                return records.result_for(command, "unknown", line_text(exc.message), self._at(),
                                          recovery_action=line_text(exc.recovery))
            return records.result_for(command, exc.state, line_text(exc.message), self._at(),
                                      failure_code=exc.failure_code, retry=exc.retry,
                                      recovery_action=line_text(exc.recovery))
        except NotAvailable as exc:
            return records.result_for(command, "failed", line_text(f"A prerequisite is missing: {exc}"), self._at(),
                                      failure_code="unavailable",
                                      recovery_action="Set up what this machine is missing, then ask again.")

    # ---- small helpers ------------------------------------------------------------------------------

    def _at(self):
        return records.time_text(self.now())

    def _refused(self, command, message, code, recovery, *, retry="never"):
        return records.result_for(command, "refused", line_text(message), self._at(), failure_code=code,
                                  retry=retry, recovery_action=line_text(recovery))

    def _next_revision(self, client_id, record_id):
        number = 1
        while self.store.get(client_id, "page_revision", record_id, revision=number) is not None:
            number += 1
        return number

    # ---- page_set.build ------------------------------------------------------------------------------

    def _build_set(self, command):
        inputs = command["inputs"]
        client_id, run_id, location_id = command["client_id"], command["run_id"], command["location_id"]
        set_key, style, offer_revision = inputs["set_key"], inputs["style"], inputs["offer_revision"]
        requested = list(inputs["steps"])

        campaign = self.store.get(client_id, "campaign", run_id)
        if campaign is None:
            raise SetError("refused", f"There is no campaign record {run_id!r} for this client.",
                           "missing_prerequisite", "Create the campaign, then build its page set.")
        if campaign["offer_revision"] != offer_revision:
            raise SetError("refused",
                           f"The campaign uses offer revision {campaign['offer_revision']}, not the {offer_revision} asked for.",
                           "stale_revision", "Read the campaign's present offer revision first, then ask again.",
                           retry="after_fresh_diff")

        gate = self.full_funnel_gate.may_start(client_id, run_id, "P4")
        if gate is None:
            raise SetError("refused", "The full-funnel gate does not know this run, so nothing starts.",
                           "missing_prerequisite", "Start the run through the full-funnel path and confirm it, then ask again.")
        if not gate.get("allowed"):
            missing = "; ".join(str(x) for x in (gate.get("missing") or [])) or "its turn has not come"
            raise SetError("refused", f"The full-funnel gate does not let the page set start at P4: {missing}.",
                           "missing_prerequisite", "Finish what P4 depends on, then ask again.")

        try:
            job = tables.skill_for(JOB_FOR_STYLE[style])
        except tables.UnknownJob as exc:
            raise SetError("failed", str(exc), "missing_prerequisite",
                           "Update the engine's which-skill table, then ask again.") from None
        skill_number = int(job["skill"])
        skill_folder = self.host.skill_folder(skill_number)
        if not skill_folder:
            raise SetError("failed", f"Skill {skill_number} ({job['folder']}) is not on this machine: missing prerequisite.",
                           "missing_prerequisite", f"Install Skill {skill_number}, then ask again.")
        skill_folder = Path(skill_folder)

        if style == "signature":
            table = step_rules.load_step_map(skill_folder)
            order = table.order
        else:
            table, order = None, step_rules.STEPS
            unsupported = [s for s in step_rules.canonical(requested) if s not in step_rules.DR_STEPS]
            if unsupported:
                raise SetError("refused", "Skill 56's direct-response stack builds no " + ", ".join(unsupported)
                               + " page: it builds main, upsell, downsell and thank_you.", "invalid_input",
                               "Ask for a direct-response set of main, upsell, downsell and thank_you, or use the signature style.")

        problems = step_rules.dead_ends(requested, order)
        if problems:
            raise SetError("refused", "The step set has a dead end: " + "; ".join(problems), "invalid_input",
                           "Add the missing step or remove the optional step that leads nowhere, then ask again.")
        ordered = step_rules.canonical(requested, order)

        # The step map is stable across builds: a prior release's page key first, else <set_key>-<slug>.
        set_record_id = f"{run_id}:{set_key}"
        existing_set = next((r for r in (self.store.find(client_id, "page_set", run_id=run_id) or [])
                             if r.get("record_id") == set_record_id), None)
        prior_steps = {}
        if existing_set:
            prior_steps = {s.get("step"): s for s in (existing_set.get("body", {}).get("steps") or [])
                           if isinstance(s, dict)}
        page_keys = {}
        for step in ordered:
            prior_key = (prior_steps.get(step) or {}).get("page_key")
            key = prior_key if isinstance(prior_key, str) and prior_key else step_rules.page_key_for(set_key, step)
            bad = step_rules.page_key_problem(key)
            if bad:
                raise SetError("refused", bad, "invalid_input", "Use a shorter set_key, then ask again.")
            page_keys[step] = key
        set_revision = (existing_set["revision"] + 1) if existing_set else 1

        run_dir = Path(self.host.run_folder(client_id, run_id))
        work_dir = run_dir / "page-set" / set_key / "work"
        if not work_dir.is_dir():
            raise SetError("failed", f"The run has not staged the page-set work folder (page-set/{set_key}/work).",
                           "missing_prerequisite", "Stage the launch record, the adapter config and the page requests, then ask again.")

        adapters = builders.load_adapters(work_dir) if style == "signature" else None

        launch = None
        launch_path = work_dir / "launch.json"
        if launch_path.is_file():
            try:
                launch = json.loads(launch_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise SetError("failed", f"The launch record cannot be read: {exc}", "check_failed",
                               "Fix page-set/<set_key>/work/launch.json, then ask again.") from None
        elif style == "signature":
            raise SetError("failed", f"The run has no launch record (page-set/{set_key}/work/launch.json): the offer cannot be reviewed.",
                           "missing_prerequisite", "Stage the approved launch record in the run's work folder, then ask again.")
        if launch is not None:
            problems = checks.offer_problems(launch, requested, location_id=location_id)
            if problems:
                raise SetError("failed", "The offer does not hold together across the set: " + "; ".join(problems),
                               "check_failed", "Fix the launch record's prices and fulfillment, then ask again.")
        evidence, sale_problems = checks.sale_evidence(work_dir)
        if launch is not None:
            sale_problems += checks.order_problems(evidence, launch)
        if sale_problems:
            raise SetError("failed", "The sale evidence was refused: " + "; ".join(sale_problems), "check_failed",
                           "Remove the unverified sale claim or restore the verified order view, then ask again.")

        resolved = self.routes.resolve(client_id, run_id, {})
        promise_id, destination_id = resolved.get("promise_id"), resolved.get("destination_id")

        skill71 = self.host.skill_folder(71)
        if not skill71:
            raise SetError("failed", "Skill 71 (the look, D11) is not on this machine: missing prerequisite.",
                           "missing_prerequisite", "Install Skill 71, then ask again.")
        scripts = Path(skill71) / "scripts"
        if not (scripts / "visual_check.py").is_file() or not (scripts / "render_page.py").is_file():
            raise SetError("failed", "Skill 71's visual_check.py or render_page.py is missing: the look cannot be taken.",
                           "missing_prerequisite", "Install or update Skill 71 (D11), then ask again.")

        builder_session = f"ufa-skill49-{command['command_id']}"
        direct_manifest = None
        if style == "direct_response":
            manifest_path = work_dir / "funnel-manifest.json"
            if not manifest_path.is_file():
                raise SetError("failed", "The direct-response run has no funnel manifest (page-set/<set_key>/work/funnel-manifest.json).",
                               "missing_prerequisite", "Stage Skill 56's funnel manifest and page fragments, then ask again.")
            try:
                direct_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise SetError("failed", f"The direct-response funnel manifest cannot be read: {exc}",
                               "missing_prerequisite", "Fix the funnel manifest, then ask again.") from None
            for step in ordered:
                builders.dr_page(work_dir, direct_manifest, step)
            entry = skill_folder / job["entry_point"]
            if not entry.is_file():
                raise SetError("failed", f"Skill 56's entry {job['entry_point']} is not in its folder.",
                               "missing_prerequisite", "Install or update Skill 56, then ask again.")
            answer = self.host.run_child(["bash", str(entry), "--run-dir", str(work_dir)], folder=str(work_dir),
                                         optional_settings=("SP_CONTENT_MODEL", "SP_CONTENT_PROVIDER"),
                                         timeout_seconds=float(self.timeout))
            if answer.get("timed_out") or answer.get("exit_code") in (-1, -9, 124, 137):
                raise SetError("unknown", "Skill 56's front door did not answer in time; read the run folder before asking again.",
                               "unknown_outcome", "Read the direct-response run folder before anything is run again.")
            if answer.get("exit_code") != 0:
                raise SetError("failed",
                               f"Skill 56's front door refused the direct-response stack (exit {answer.get('exit_code')}): "
                               + "; ".join(builders.output_lines(answer)), "provider_refused",
                               "Read what Skill 56 reported, fix its staged inputs, then ask again.")

        items, page_details = [], []
        try:
            for step in ordered:
                if table is not None:
                    entry_row = table[step]
                else:
                    entry_row = {"step": step, "page_type": step, "matrix_slug": step_rules.MATRIX_SLUG[step],
                                 "page_role": None, "page_kind": step_rules.PAGE_KIND[step], "adapter_key": None}
                page_key = page_keys[step]
                design_system = False
                if style == "signature":
                    spec = builders.adapter_for(adapters, entry_row)
                    role_key = entry_row["adapter_key"]
                    request_path = work_dir / f"request-{role_key}.json"
                    if not request_path.is_file() and role_key == "downsell_2" \
                            and (work_dir / "request-downsell_1.json").is_file():
                        raw_request = (work_dir / "request-downsell_1.json").read_bytes()
                        kept = self.host.keep_file(client_id, run_id,
                                                   f"page-set/{set_key}/work/request-downsell_2.json", raw_request)
                        request_path = run_dir / kept
                    if not request_path.is_file():
                        raise SetError("failed",
                                       f"The {step} step has no staged page request (page-set/{set_key}/work/request-{role_key}.json).",
                                       "missing_prerequisite", "Stage the page request for this step, then ask again.")
                    result_path = work_dir / f"result-{role_key}.json"
                    argv = builders.fill_command(
                        spec["command"], request=request_path, result=result_path, work_dir=work_dir,
                        image_inputs=work_dir / "image-inputs.json",
                        landing_pages="sales" if step == "main" else "",
                        page_key=page_key, review=work_dir / f"review-{role_key}.json",
                        role_instance="downsell_2" if step == "downsell_2" else "")
                    if "--design-system" in argv:
                        design_system = True
                    else:
                        design_system = builders.probe_design_system(self.host, argv, timeout=min(self.timeout, 60))
                        if design_system:
                            argv = argv + ["--design-system", str(DESIGN_SYSTEMS)]
                    answer = self.host.run_child(argv, folder=str(work_dir),
                                                 timeout_seconds=float(spec.get("timeout_s", self.timeout)))
                    if answer.get("timed_out") or answer.get("exit_code") in (-1, -9, 124, 137):
                        raise SetError("unknown",
                                       f"The {step} page build did not answer in time; read the run folder before asking again.",
                                       "unknown_outcome", "Read the page builder's run folder before anything else is built.")
                    if answer.get("exit_code") != 0:
                        raise SetError("failed",
                                       f"The {step} page was not built: its wrapper exited {answer.get('exit_code')}: "
                                       + "; ".join(builders.output_lines(answer)), "provider_refused",
                                       "Read what the wrapper reported, fix its staged inputs, then ask again.")
                    result = builders.load_result(result_path)
                    if result is None:
                        raise SetError("failed",
                                       f"The {step} page builder wrote no readable page result (result-{role_key}.json).",
                                       "check_failed", "Read what the wrapper reported, then ask again.")
                    html_path = builders.result_html(result, work_dir, run_dir, entry_row["matrix_slug"])
                    if html_path is None:
                        raise SetError("failed", f"The {step} page left no HTML file to look at.", "check_failed",
                                       "Make the step builder write its page fragment, then ask again.")
                else:
                    html_path, _stage = builders.dr_page(work_dir, direct_manifest, step)
                html_bytes = html_path.read_bytes()
                html_text = html_bytes.decode("utf-8", errors="replace")
                hits = checks.card_field_hits(html_text)
                if hits:
                    raise SetError("failed",
                                   f"The {step} page carries an imitation payment input ({hits[0]}): the payment form is the native order form only.",
                                   "check_failed", "Take the card field out of the page; payments go through the native order form, then ask again.")
                draft, raw_result, pictures = look.score_page(
                    self.host, str(skill71), client_id, run_id, str(run_dir), set_key, page_key, html_path,
                    builder_session, timeout=self.timeout)
                record_id = f"{run_id}:{page_key}:A"
                revision = self._next_revision(client_id, record_id)
                html_file = self.host.keep_file(client_id, run_id, f"page-set/{set_key}/{page_key}/r{revision}.html",
                                                html_bytes)
                paste_file = self.host.keep_file(client_id, run_id, f"page-set/{set_key}/{page_key}/r{revision}-paste.html",
                                                 html_bytes)
                look_file = self.host.keep_file(client_id, run_id, f"page-set/{set_key}/{page_key}/r{revision}-look.json",
                                                raw_result)
                receipt = records.check_shape("look_receipt", {
                    **draft, "file": look_file, "sha256": hashlib.sha256(raw_result).hexdigest()})
                kept_pictures = []
                for view, data in pictures:
                    tag = "390" if view == "phone" else "1440"
                    kept_pictures.append({"view": view, "file": self.host.keep_file(
                        client_id, run_id, f"page-set/{set_key}/{page_key}/r{revision}-{tag}.png", data)})
                temperature = campaign.get("visitor_temperature")
                body = records.check_shape("page_revision", {
                    "page_key": page_key, "version": "A", "page_kind": entry_row["page_kind"],
                    "visitor_temperature": temperature if temperature in ("cold", "warm", "hot") else None,
                    "promise_id": promise_id, "html_file": html_file, "paste_ready_file": paste_file,
                    "pictures": kept_pictures, "copy_revision": offer_revision, "creative_ids": [], "form_id": None,
                    "scripts": _scripts(html_text), "destination_id": destination_id,
                    "design_system": DESIGN_SYSTEMS if design_system else 1, "design_record": None,
                    "look_receipt": receipt, "version_b": None,
                    "undo_point": revision - 1 if revision > 1 else None,
                    "needs_look": receipt["status"] != "passed"})
                record = records.new("stored_record", client_id=client_id, workspace_id=command["workspace_id"],
                                     location_id=location_id, run_id=run_id, kind="page_revision",
                                     record_id=record_id, revision=revision, body=body)
                with self.store.transaction(client_id):
                    self.store.put("page_revision", record)
                    write_note(self.store, command, record_id, body, revision, self._at(),
                               f"Built the {step} step of the page set")
                items.append({"step": step, "page_key": page_key, "revision": revision, "look_receipt": receipt})
                page_details.append({"step": step, "page_key": page_key, "page_type": entry_row["page_type"],
                                     "page_role": entry_row["page_role"], "revision": revision,
                                     "look_status": receipt["status"]})
        except SetError:
            self._write_set_record(command, set_key, style, offer_revision, set_revision=set_revision,
                                   existing_set=existing_set, page_details=page_details, finished=False,
                                   evidence=evidence, stopped=True)
            raise

        finished = all(item["look_receipt"]["status"] == "passed" for item in items)
        self._write_set_record(command, set_key, style, offer_revision, set_revision=set_revision,
                               existing_set=existing_set, page_details=page_details, finished=finished,
                               evidence=evidence, stopped=False)
        refs = [{"kind": "page", "id": f"{run_id}:{item['page_key']}:A", "revision": item["revision"]} for item in items]
        details = {"steps": items, "finished": finished}
        prior_version = existing_set["revision"] if existing_set else None
        if not finished:
            bad = [item for item in items if item["look_receipt"]["status"] != "passed"]
            parts = []
            for item in bad:
                receipt = item["look_receipt"]
                first = (receipt["failing_lines"] or [""])[0]
                parts.append(f"{item['step']} ({receipt['status']}{': ' + first if first else ''})")
            message = "The set is not finished: the look did not pass for " + "; ".join(parts)
            return records.result_for(command, "failed", line_text(message), self._at(), failure_code="check_failed",
                                      recovery_action="Fix the lines the look named, then build the set again.",
                                      details=details, object_refs=refs, prior_version=prior_version,
                                      observed_version=set_revision)
        names = ", ".join(f"{item['step']} {item['page_key']} rev {item['revision']}" for item in items)
        return records.result_for(
            command, "done",
            line_text(f"Built the {len(items)}-step page set {set_key}: {names}. Every step passed the look."),
            self._at(), details=details, object_refs=refs, prior_version=prior_version, observed_version=set_revision)

    def _write_set_record(self, command, set_key, style, offer_revision, *, set_revision, existing_set,
                          page_details, finished, evidence, stopped):
        client_id, run_id = command["client_id"], command["run_id"]
        prior = None
        if existing_set:
            prior = {"revision": existing_set["revision"], "steps": [
                {"step": s.get("step"), "page_key": s.get("page_key"), "revision": s.get("revision"),
                 "look_status": s.get("look_status")}
                for s in (existing_set.get("body", {}).get("steps") or []) if isinstance(s, dict)]}
        body = {"set_key": set_key, "style": style, "offer_revision": offer_revision, "steps": page_details,
                "finished": finished, "stopped": bool(stopped), "prior_release": prior, "sale_evidence": evidence}
        record = records.new("stored_record", client_id=client_id, workspace_id=command["workspace_id"],
                             location_id=command["location_id"], run_id=run_id, kind="page_set",
                             record_id=f"{run_id}:{set_key}", revision=set_revision, body=body)
        with self.store.transaction(client_id):
            self.store.put("page_set", record)
