"""Skill 6 page installation (F25): the one owner of the code block rule.

Every page this product installs goes through this adapter. It calls Skill 6's own entry points
through the host's child runner, asks Skill 6's own classifier before anything is sent, installs
one code block per `pages.install_code` call, reads the served page back, scores the live pictures
with the look, and puts an earlier revision's blocks back by name when one block fails.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from ufa.core.authority import said
from ufa.core.contracts import records, tables
from ufa.core.contracts.interfaces import NotAuthorized, NotAvailable, Refusal
from . import blocks, steps as step_actions
from .bridge import Skill6Bridge, Skill6CallError, clip
from .guards import (APP_ORIGIN, CURRENT_KIND, INSTALL_KIND, LIFTED_BYTES, PUBLISH_KIND, STEP_KIND, SUCCESS,
                     UNFINISHED_KIND, Ctx, ask_what_the_owner_saw, check_direct, https_ok, id_ok, public_at_once, read_back_split, recipe_error,
                     require_id, safe_name, seen_there, seo_payload, steps_of, time_ok, utcnow)

# The same words ufa.studio.quizview marks; it imports this package, so the rule is written here too.
PLACEHOLDER_WORDS = re.compile(r"\bto\s+be\s+written\b", re.I)
# The owner's own form as anyone on the internet gets it. Its page names the account the form is in.
FORM_ADDRESS = "https://api.leadconnectorhq.com/widget/form/"
POPUP_FORM = re.compile(r"<div\b[^>]*\bsl-popup-overlay\b[^>]*>")


class Skill06:
    """The `skill06` module: page installation, publishing gate, put-back and the other Skill 6 calls."""
    module = "skill06"

    def __init__(self, host, store, approvals, authority, skill71=None, *, probes=None, now=None, bridge=None,
                 page_read=None):
        self.host, self.store, self.approvals, self.authority = host, store, approvals, authority
        self.skill71, self.now = skill71, now or utcnow
        self.page_read = page_read  # one address as a visitor gets it, the reader F45 and F46 use
        self.bridge = bridge or Skill6Bridge(host)
        if probes is not None:
            self.bridge._probes = probes

    # ---- one door for every action --------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        spec = tables.actions().get(action)
        at = records.time_text(self.now())
        if not spec or spec["module"] != self.module:
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        try:
            if spec["approval"] and not command["approval_refs"]:
                return records.result_for(command, "refused", "This needs the owner's yes first.", at,
                                          failure_code="not_authorized", retry="after_owner",
                                          recovery_action="Ask the owner.")
            handlers = {"page.install": self._install, "page.publish": self._publish, "page.put_back": self._put_back,
                        "convert_flow.form_step": lambda c, t: step_actions.form_step(self, c, t),
                        "convert_flow.split_step": lambda c, t: step_actions.split_step(self, c, t),
                        "convert_flow.split_read": lambda c, t: step_actions.split_read(self, c, t)}
            return handlers[action](command, at)
        except Skill6CallError as exc:
            more = {"details": exc.details} if exc.details is not None else {}
            return records.result_for(command, exc.state, clip(exc.message), at, failure_code=exc.failure_code,
                                      retry=exc.retry, recovery_action=clip(exc.recovery), **more)
        except NotAuthorized as exc:
            return records.result_for(command, "refused", clip(str(exc)), at, failure_code="not_authorized",
                                      retry="after_owner",
                                      recovery_action="Ask the owner for a yes that covers this exact action.")
        except NotAvailable as exc:
            return records.result_for(command, "failed", clip(str(exc)), at, failure_code="unavailable",
                                      recovery_action="Set up what this machine is missing and try again.")
        except Refusal as exc:
            return records.result_for(command, "refused", clip(str(exc)), at,
                                      failure_code=getattr(exc, "code", "invalid_input"),
                                      recovery_action="Correct the request and send it again.")

    # ---- shared helpers ---------------------------------------------------------------------------------
    def _run_folder(self, ctx):
        return Path(self.host.run_folder(ctx.client_id, ctx.run_id))

    def _context(self, command):
        client_id, run_id = command["client_id"], command["run_id"]
        binding = self.store.get(client_id, "binding", command["binding_id"])
        if not binding:
            raise Skill6CallError("refused", "The client binding for this request is not stored.",
                                  failure_code="missing_prerequisite", retry="never",
                                  recovery="Confirm the client's accounts first, then send the request again.")
        if binding["location_id"] != command["location_id"]:
            raise Skill6CallError("refused", "The client binding names another location.",
                                  failure_code="invalid_input", retry="never",
                                  recovery="Use the location named by the client's own binding.")
        return Ctx(client_id, run_id, self.host.run_folder(client_id, run_id), binding["location_name"])

    def _page_revision(self, ctx, command):
        inputs = command["inputs"]
        record_id = f"{ctx.run_id}:{inputs['page_key']}:{inputs['version']}"
        rec = self.store.get(ctx.client_id, "page_revision", record_id, revision=inputs["revision"])
        if rec is None:
            raise Skill6CallError("refused", f"No stored page revision {inputs['revision']} for {inputs['page_key']} {inputs['version']}.",
                                  failure_code="missing_prerequisite", retry="never",
                                  recovery="Build and store the page revision before installing it.")
        return rec

    def _require_passing_look(self, body):
        if body.get("design_system") != 2:
            return
        look = body.get("look_receipt")
        lines = []
        if isinstance(look, dict):
            lines = [str(x) for x in (look.get("failing_lines") or []) + (look.get("automatic_fails") or [])]
        if not isinstance(look, dict) or look.get("status") != "passed" or lines:
            tail = (" Still failing: " + "; ".join(lines[:4]) + ".") if lines else ""
            raise Skill6CallError("refused", clip("A design system 2 revision is not installed until its look has passed." + tail),
                                  failure_code="missing_prerequisite", retry="never",
                                  recovery="Have Skill 71 finish the look and pass it, then install the revision again.")

    def _paste_code(self, ctx, body):
        """The revision's paste-ready code. A quiz page that still carries placeholder words goes nowhere (F72-A4)."""
        try:
            code = self.host.fetch_file(ctx.client_id, ctx.run_id, body["paste_ready_file"]).decode("utf-8")
        except (Refusal, UnicodeDecodeError):
            raise Skill6CallError("refused", "The stored paste-ready code of this revision cannot be read.",
                                  failure_code="missing_prerequisite", retry="never",
                                  recovery="Store the revision's paste-ready code again before installing it.") from None
        if body["page_kind"] == "quiz" and PLACEHOLDER_WORDS.search(code):
            raise Skill6CallError("refused", "The quiz still carries placeholder words marked 'to be written', so it is not "
                                  "installed or published.", failure_code="missing_prerequisite", retry="never",
                                  recovery="Replace the placeholder words in the quiz, then ask again.")
        return code

    def _require_form_delivers(self, command, code):
        """A page whose pop-up form would reach nobody is never installed or published: the page must hand its entries
        to a form, and Convert & Flow itself must hold that form in this account."""
        popup = POPUP_FORM.search(code)
        if not popup:
            return
        found = re.search(r'\bdata-form-id="([A-Za-z0-9_-]+)"', popup.group(0))
        if not found or "/widget/form/" not in code:
            raise Skill6CallError("refused", "This page's sign-up form reaches nobody: nothing on the page hands its entries to a form "
                                  "in Convert & Flow.", failure_code="missing_prerequisite", retry="never",
                                  recovery="Build the page again with its form's id, then install the new revision.")
        form_id = found.group(1)
        try:
            got = self.page_read(FORM_ADDRESS + form_id) if self.page_read else {}
        except Exception:  # as in _served_live: an address that cannot be read proves nothing
            got = {}
        if got.get("ok") and command["location_id"] in (got.get("body") or ""):
            return
        if got.get("ok") or got.get("status") in (400, 404):
            raise Skill6CallError("refused", "This page's sign-up form reaches nobody: the form it names is not in this Convert & Flow account.",
                                  failure_code="missing_prerequisite", retry="never",
                                  recovery="Make the form with form.prerequisites and form.build, then build the page with that form's id.")
        raise Skill6CallError("failed", "Convert & Flow did not show the page's sign-up form, so nobody knows yet where its entries go.",
                              failure_code="unavailable", retry="same_request",
                              recovery="Send the same request again in a few minutes.")

    def _guard(self, operation, inputs):
        if operation == "pages." + "install" + "_embed":
            raise Skill6CallError("refused", "This adapter never shows a page from an outside host inside a frame.",
                                  failure_code="invalid_input", retry="never",
                                  recovery="Put the page's code into code blocks inside Convert & Flow.")
        if operation.startswith(("funnels.", "pages.", "forms.")) and inputs.get("plain_names") is not True:
            raise Skill6CallError("refused", f"{operation} must carry plain_names true.", failure_code="invalid_input",
                                  retry="never", recovery="Send the call with plain_names true so each name stays as given.")
        if "auth_activation" in inputs:
            raise Skill6CallError("refused", "Fresh account activation needs its own grant; this adapter never passes auth_activation.",
                                  failure_code="not_authorized", retry="after_owner",
                                  recovery="Ask the owner for a separate activation grant before using Skill 6's auth_activation.")
        if inputs.get("publish") not in (None, False):
            raise Skill6CallError("refused", "This adapter only saves pages and never presses Publish; publishing needs its own command and the owner's yes.",
                                  failure_code="invalid_input", retry="never",
                                  recovery="Install without publishing, then ask the owner to publish.")

    def _recipe_result(self, command, ctx, operation, inputs, evidence_rel, timeout=900):
        self._guard(operation, inputs)
        run_folder = self._run_folder(ctx)
        result = self.bridge.run_recipe(ctx.client_id, ctx.run_id, operation, inputs,
                                        evidence_root=run_folder / evidence_rel, input_dir=run_folder.parents[2], timeout=timeout)
        if not isinstance(result, dict):
            raise Skill6CallError("failed", "Skill 6 gave no structured answer.", failure_code="provider_refused",
                                  retry="after_reconcile", recovery="Read what Skill 6 recorded before trying again.")
        status = result.get("status")
        if read_back_split(operation, result):
            return result
        if status not in SUCCESS:
            raise recipe_error(operation, result)
        inner = result.get("result", {}).get("status") if isinstance(result.get("result"), dict) else None
        if inner is not None and inner not in SUCCESS:
            raise recipe_error(operation, {"status": inner, "reason": result["result"].get("reason")})
        return result

    def _write_receipt(self, ctx, rel, payload):
        return self.host.keep_file(ctx.client_id, ctx.run_id, rel,
                                   (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8"))

    def _record(self, ctx, command, kind, record_id, revision, body):
        record = records.new("stored_record", client_id=ctx.client_id, workspace_id=command["workspace_id"],
                             location_id=command["location_id"], run_id=ctx.run_id, kind=kind,
                             record_id=record_id, revision=revision, body=body)
        return self.store.put(kind, record)

    def _save_state(self, ctx, command, kind, record_id, body):
        existing = self.store.get(ctx.client_id, kind, record_id)
        if existing and existing["body"] == body:
            return existing
        revision = existing["revision"] + 1 if existing else 1
        return self._record(ctx, command, kind, record_id, revision, body)

    def _save_current(self, ctx, command, page_key, version, body):
        return self._save_state(ctx, command, CURRENT_KIND, f"{ctx.run_id}:{page_key}:{version}", body)

    def _save_history(self, ctx, command, page_key, version, revision, body):
        return self._save_state(ctx, command, INSTALL_KIND, f"{ctx.run_id}:{page_key}:{version}:r{revision}", body)

    def _save_unfinished(self, ctx, command, page_key, version, body):
        """It counts until the next finished install, which gives this page a newer record than `after`."""
        finished = self.store.get(ctx.client_id, CURRENT_KIND, f"{ctx.run_id}:{page_key}:{version}")
        self._save_state(ctx, command, UNFINISHED_KIND, f"{ctx.run_id}:{page_key}:{version}",
                         {**body, "after": finished["revision"] if finished else 0})

    def _current_body(self, ctx, page_key, version, page_id):
        """The blocks that are on the page now, and whether they are this same version's."""
        record_id = f"{ctx.run_id}:{page_key}:{version}"
        finished = self.store.get(ctx.client_id, CURRENT_KIND, record_id)
        left = self.store.get(ctx.client_id, UNFINISHED_KIND, record_id)
        if left and left["body"]["after"] != (finished["revision"] if finished else 0):
            left = None
        for rec in filter(None, (left, finished)):
            if page_id in (None, rec["body"].get("page_id")):
                return rec["body"], True
        if page_id is not None and version == "B":
            rec = self.store.get(ctx.client_id, CURRENT_KIND, f"{ctx.run_id}:{page_key}:A")
            if rec:
                return rec["body"], False
        return None, False

    def _before_public(self, command, ctx, funnel_id, funnel_name, page_id, path):
        """Convert & Flow serves a page at its public address as soon as its funnel has a domain, with no press of Publish.
        So this comes before any write. Returns who can open the page, in the owner's words; refused when a funnel has a domain,
        or a publish yes already given hands the owner the click that chooses it, and there is no yes to exactly that."""
        funnel = self.bridge.funnel(ctx.client_id, ctx.run_id, command["location_id"], funnel_id=funnel_id, funnel_name=funnel_name)
        if page_id is not None and page_id not in funnel["pages"]:
            raise Skill6CallError("refused", "Nothing was written. Convert & Flow's list does not name this page in its funnel, so nobody knows whether "
                                  "it is public.", failure_code="missing_prerequisite", retry="never",
                                  recovery="Read which funnel holds this page, and send the page id this installer gave.")
        if not funnel["domain"] and not any(rec["body"]["published"] is False and rec["body"]["page_id"] in funnel["pages"]
                                            for rec in self.store.find(ctx.client_id, PUBLISH_KIND)):
            return "Its funnel has no domain, so the page has no public address; whoever has the preview link can open it."
        inputs, says = command["inputs"], public_at_once(path, funnel["domain"])
        page = {"kind": "page", "id": f"{ctx.run_id}:{inputs['page_key']}:{inputs['version']}", "revision": inputs["revision"]}
        for ref in command["approval_refs"]:
            request = (self.approvals.read(ctx.client_id, ref) or {}).get("request") or {"object": {}}
            thing = request["object"]
            if thing != page:  # the test this version B is made for: its yes sends visitors to it
                test = self.store.get(ctx.client_id, "experiment", thing.get("id")) if thing.get("kind") == "experiment" else None
                if not test or inputs["version"] != "B" or (test["route"]["page_key"], test["revision"]) != (inputs["page_key"], thing.get("revision")):
                    continue
            try:
                self.authority.check({**command, "approval_refs": [ref]}, request["kind"], thing)
            except NotAuthorized:
                continue
            # A yes to a larger step says itself that the page is shown; a yes to this one must carry the sentence.
            if request["action"] != command["action"] or says in " ".join(request["plan"].split()):
                return ("Its funnel has a domain, so by your yes anyone may be able to open the page now, without Publish." if funnel["domain"] else
                        "Its funnel has no domain yet; by your yes anyone may be able to open the page as soon as you choose it, without Publish.")
        raise Skill6CallError("refused", clip("Nothing was written. " + says), failure_code="not_authorized", retry="after_owner",
                              recovery="Send it into a new funnel: funnel_id null and a funnel_name not used yet. Or, if the owner wants exactly that, "
                              f"ask with approval.ask: kind automation_write, action {command['action']}, this page and revision, details.plan as the plan.",
                              details={"plan": says})

    def _is_live(self, ctx, page_key, version, page_id):
        for rec in self.store.find(ctx.client_id, PUBLISH_KIND, run_id=ctx.run_id):
            body = rec["body"]
            if (body.get("page_key"), body.get("version"), body.get("page_id"), body.get("published")) == (page_key, version, page_id, True):
                return True
        return False

    def _funnels_url(self, location_id):
        return f"{APP_ORIGIN}/v2/location/{location_id}/funnels-websites/funnels"

    def _builder_url(self, location_id, page_id):
        return f"{APP_ORIGIN}/location/{location_id}/page-builder/{page_id}"  # with /v2 the editor never opens

    def _funnel_name_for(self, ctx, funnel_id):
        for rec in self.store.find(ctx.client_id, INSTALL_KIND, run_id=ctx.run_id):
            if rec["body"].get("funnel_id") == funnel_id and rec["body"].get("funnel_name"):
                return rec["body"]["funnel_name"]
        return None

    # ---- pages.install helpers --------------------------------------------------------------------------
    def _create_page(self, command, ctx, inputs, evidence_base):
        location_id, location_name = command["location_id"], ctx.location_name
        funnel_id, page_id = inputs["funnel_id"], inputs["page_id"]
        funnel_name, editor_url = inputs.get("funnel_name"), None
        if page_id is not None:
            return funnel_id, page_id, self._builder_url(location_id, page_id), funnel_name
        if funnel_id is None:
            if not funnel_name:
                raise Skill6CallError("refused", "A new funnel needs its name.", failure_code="missing_prerequisite",
                                      retry="never", recovery="Send funnel_name for a new funnel, or funnel_id for one that exists.")
            result = self._recipe_result(command, ctx, "funnels.create", {
                "location_id": location_id, "location_name": location_name, "start_url": self._funnels_url(location_id),
                "container_name": funnel_name, "page_name": inputs["page_name"], "path": inputs["path"], "plain_names": True},
                f"{evidence_base}/create-funnel")
        else:
            if not funnel_name:
                raise Skill6CallError("refused", "The funnel's name is not stored for this funnel id.",
                                      failure_code="missing_prerequisite", retry="never",
                                      recovery="Install one page through this installer under this funnel id first, so its name is kept.")
            result = self._recipe_result(command, ctx, "funnels.add_page", {
                "location_id": location_id, "location_name": location_name, "start_url": self._funnels_url(location_id),
                "container_name": funnel_name, "page_name": inputs["page_name"], "path": inputs["path"], "plain_names": True},
                f"{evidence_base}/add-page")
        for step in steps_of(result):
            inner = step.get("result") if isinstance(step.get("result"), dict) else {}
            if step.get("action") == "container" and isinstance(inner.get("container_url"), str):
                match = re.search(r"/funnels-websites/(?:funnels|websites)/([A-Za-z0-9_-]+)", inner["container_url"])
                if match:
                    funnel_id = funnel_id or match.group(1)
            if step.get("action") == "page" and isinstance(inner.get("editor_url"), str):
                editor_url = inner["editor_url"]
        match = re.search(r"/page-builder/([A-Za-z0-9_-]+)", editor_url or "")
        page_id = require_id(match.group(1) if match else None, "a page id")
        funnel_id = require_id(funnel_id, "a funnel id")
        try:
            self.bridge.record_ids(ctx.client_id, ctx.run_id, self._run_folder(ctx) / "skill06" / "id-handoff",
                                   funnel_id=funnel_id, page_id=page_id, page_name=inputs["page_name"],
                                   run_name=ctx.run_id, location_ref=location_id)
        except Skill6CallError:
            raise
        except Refusal as exc:
            raise Skill6CallError("failed", clip("The created IDs could not be recorded: " + str(exc)),
                                  failure_code="check_failed", retry="after_reconcile",
                                  recovery="Record the created IDs through Skill 6's handoff before installing code.") from None
        start_url = self._builder_url(location_id, page_id)
        if editor_url and "/page-builder/" in editor_url:
            start_url = f"{urlsplit(editor_url).scheme}://{urlsplit(editor_url).netloc}{urlsplit(editor_url).path}"
        return funnel_id, page_id, start_url, funnel_name

    def _store_step(self, command, ctx, page_key, funnel_id, page_id):
        """Keep the page's own funnel step, which a split test opens. Returns what is wrong, or None."""
        try:
            step = self.bridge.page_step(ctx.client_id, ctx.run_id, funnel_id, page_id, command["location_id"])
        except Skill6CallError as exc:
            return exc.message
        if not id_ok(step.get("step_id")) or not isinstance(step.get("page_name"), str) or not step["page_name"].strip():
            return "Convert & Flow's page list does not name this page's step."
        self._save_state(ctx, command, STEP_KIND, f"{ctx.run_id}:{page_key}", step)
        return None

    def _html_step(self, result, block):
        step = next((s for s in steps_of(result) if s.get("action") == "html" and isinstance(s.get("result"), dict)), None)
        if step is None:
            raise Skill6CallError("failed", f"Skill 6's receipt for block {block['name']} has no code step.",
                                  failure_code="check_failed", retry="after_reconcile",
                                  recovery="Read the page through Skill 6 and reconcile the block before trying again.")
        inner, faults = step["result"], []
        if inner.get("status") != "RENDERED":
            faults.append(f"status is {inner.get('status')!r}, not 'RENDERED'")
        if inner.get("html_sha256") != block["sha256"]:
            faults.append("the receipt's hash is not this block's hash")
        if inner.get("rendered_marker") != block["marker"]:
            faults.append("the receipt's marker is not this block's marker")
        if step.get("id") != block["name"]:
            faults.append("the receipt names another block")
        if not https_ok(inner.get("preview_url")):
            faults.append("there is no preview address")
        if faults:
            raise Skill6CallError("failed", clip(f"Skill 6's receipt for block {block['name']} is incomplete: " + "; ".join(faults) + "."),
                                  failure_code="check_failed", retry="after_reconcile",
                                  recovery="Read the page through Skill 6 and reconcile the block before trying again.")
        return inner

    def _install_one(self, command, ctx, block, *, start_url, append, file_rel, seo, evidence_rel, receipt_rel):
        inputs = {"location_id": command["location_id"], "location_name": ctx.location_name, "start_url": start_url,
                  "file": file_rel, "marker": block["marker"], "code_id": block["name"], "append": bool(append),
                  "seo": seo, "plain_names": True}
        result = self._recipe_result(command, ctx, "pages.install_code", inputs, evidence_rel, timeout=900)
        inner = self._html_step(result, block)
        receipt = {"block": block["name"], "place": block.get("place"), "bytes": block.get("bytes"),
                   "sha256": block["sha256"], "marker": block["marker"], "html_sha256": inner.get("html_sha256"),
                   "status": inner.get("status"), "preview_url": inner["preview_url"],
                   "element_id": inner.get("element_id"), "section_id": inner.get("section_id")}
        return self._write_receipt(ctx, receipt_rel, receipt), inner["preview_url"]

    def _read_back(self, command, ctx, preview_url, markers, evidence_rel, receipt_step, page_id):
        value = self.bridge.readback(ctx.client_id, ctx.run_id, preview_url, markers,
                                     self._run_folder(ctx) / evidence_rel, receipt_step, page_id,
                                     command["location_id"])
        problems = []
        if not isinstance(value, dict):
            problems.append("Skill 6 gave no read-back answer")
            value = {}
        else:
            if value.get("ok") is not True:
                errors = [str(x) for x in (value.get("render_errors") or []) if str(x).strip()]
                problems.append("Skill 6's render check did not pass (" + ("; ".join(errors[:3]) or "no reason given") + ")")
            if value.get("missing_markers"):
                problems.append("markers not found: " + ", ".join(str(m) for m in value["missing_markers"]))
            if value.get("duplicate_ids"):
                problems.append("ids doubled in the page as served: " + ", ".join(str(x) for x in value["duplicate_ids"]))
            positions = value.get("positions") or []
            if (len(positions) != len(markers) or any(not isinstance(p, int) for p in positions)
                    or any(positions[i] >= positions[i + 1] for i in range(len(positions) - 1))):
                problems.append("each block's marker was not found in plan order")
        if problems:
            raise Skill6CallError("failed", clip("The page read-back failed: " + "; ".join(problems) + "."),
                                  failure_code="check_failed", retry="after_reconcile",
                                  recovery="Read the page through Skill 6, fix what it reports and install the revision again.")
        return value

    def _store_live_pictures(self, command, ctx, rb, page_key, version, revision):
        shots = rb.get("screenshots") if isinstance(rb, dict) else None
        shots = shots if isinstance(shots, dict) else {}
        out = []
        for view, width in (("phone", "390"), ("desktop", "1440")):
            given = shots.get(view)
            if not isinstance(given, str) or not given:
                raise Skill6CallError("failed", f"The read-back did not store the {view} picture for the look.",
                                      failure_code="check_failed", retry="after_reconcile",
                                      recovery="Run the read-back again with Skill 6's browser lane available.")
            try:
                rel = Path(given).relative_to(self._run_folder(ctx)).as_posix()
            except ValueError:
                raise Skill6CallError("failed", f"The read-back's {view} picture is outside the run folder.",
                                      failure_code="check_failed", retry="after_reconcile",
                                      recovery="Run the read-back again inside the run folder.") from None
            try:
                data = self.host.fetch_file(ctx.client_id, ctx.run_id, rel)
            except Refusal:
                raise Skill6CallError("failed", f"The read-back's {view} picture was not stored.",
                                      failure_code="check_failed", retry="after_reconcile",
                                      recovery="Run the read-back again and keep both live pictures.") from None
            kept = self.host.keep_file(ctx.client_id, ctx.run_id,
                                       f"{page_key}/live-{version}-r{revision}-{width}.png", data)
            out.append({"view": view, "file": kept})
        return out

    def _look(self, command, ctx, page_key, version, revision, look_only):
        if self.skill71 is None:
            raise Skill6CallError("refused", "Skill 71's adapter is not attached, so the live pictures cannot be scored by the look.",
                                  failure_code="missing_prerequisite", retry="never",
                                  recovery="Attach Skill 71's page adapter (F22) and install the revision again.")
        suffix = ":look"
        look_command = records.check("command", {
            "schema_version": records.SCHEMA_VERSION,
            **{key: command[key] for key in ("client_id", "workspace_id", "location_id", "run_id", "source_channel",
                                             "principal", "binding_id")},
            "command_id": command["command_id"][:128 - len(suffix)] + suffix,
            "request_key": command["request_key"][:128 - len(suffix)] + suffix,
            "action": "page.check", "target": {"kind": "page", "id": f"{ctx.run_id}:{page_key}:{version}"},
            "expected_revision": revision,
            "inputs": {"page_key": page_key, "version": version, "revision": revision, "with_look": True, "look_only": look_only},
            "approval_refs": []})
        result = self.skill71.handle(look_command)
        if not isinstance(result, dict) or result.get("state") != "done":
            message = result.get("message") if isinstance(result, dict) else "no answer"
            raise Skill6CallError("failed", clip("The look of the live pictures did not finish: " + str(message)),
                                  failure_code="check_failed", retry="after_reconcile",
                                  recovery="Run Skill 71's look on the live pictures again.")
        details = result.get("details") if isinstance(result.get("details"), dict) else {}
        look = details.get("look_receipt") if isinstance(details.get("look_receipt"), dict) else {}
        lines = [str(x) for x in (details.get("failing_lines") or []) + (look.get("failing_lines") or [])
                 + (look.get("automatic_fails") or [])]
        if details.get("passed") is not True or look.get("status") != "passed" or lines:
            shown = "; ".join(dict.fromkeys(lines)) or "the look did not pass"
            raise Skill6CallError("failed", clip("The look of the live pictures failed: " + shown + "."),
                                  failure_code="check_failed", retry="after_owner",
                                  recovery="Fix the lines the look named and run the look again; nobody has pressed Publish.")

    def _send_web_copies(self, command, ctx, page_key, *, required=False):
        rel = "image-map-upload/image-map.json"
        try:
            raw = self.host.fetch_file(ctx.client_id, ctx.run_id, rel)
        except Refusal:
            if required:
                raise Skill6CallError("refused", "The image map for this run is not stored, so the small web copies cannot be sent to Convert & Flow media.",
                                      failure_code="missing_prerequisite", retry="never",
                                      recovery="Run Skill 10's web picture step (D10) before installing a design system 2 page.") from None
            return 0
        try:
            image_map = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise Skill6CallError("failed", "The image map for this run is not readable.", failure_code="check_failed",
                                  retry="never", recovery="Run Skill 10's web picture step again before installing.") from None
        images = image_map.get("images") if isinstance(image_map, dict) else None
        if not isinstance(images, list):
            raise Skill6CallError("failed", "The image map has no images list.", failure_code="check_failed",
                                  retry="never", recovery="Run Skill 10's web picture step again before installing.")
        uploaded, changed = 0, False
        for entry in images:
            if not isinstance(entry, dict):
                continue
            derivatives = entry.get("derivatives") or []
            if not isinstance(derivatives, list):
                raise Skill6CallError("failed", "An image map entry has a malformed derivatives list.", failure_code="check_failed",
                                      retry="never", recovery="Run Skill 10's web picture step again before installing.")
            for d in derivatives:
                if not isinstance(d, dict) or not isinstance(d.get("file"), str) or not isinstance(d.get("sha256"), str):
                    raise Skill6CallError("failed", "An image map derivative row is malformed.", failure_code="check_failed",
                                          retry="never", recovery="Run Skill 10's web picture step again before installing.")
                if d.get("ghl_media_url"):
                    continue
                path = d["file"]
                if path.startswith(("/", "~")) or ".." in Path(path).parts:
                    raise Skill6CallError("refused", f"The web copy {path!r} is outside the run folder.", failure_code="invalid_input",
                                          retry="never", recovery="Run Skill 10's web picture step again so every copy sits in the run folder.")
                try:
                    data = self.host.fetch_file(ctx.client_id, ctx.run_id, path)
                except Refusal:
                    raise Skill6CallError("failed", f"The web copy {path} is missing.", failure_code="missing_prerequisite",
                                          retry="never", recovery="Run Skill 10's web picture step again before installing.") from None
                if hashlib.sha256(data).hexdigest() != d["sha256"]:
                    raise Skill6CallError("failed", f"The web copy {path} does not match its hash.", failure_code="check_failed",
                                          retry="never", recovery="Run Skill 10's web picture step again before installing.")
                name = path.rsplit("/", 1)[-1]
                answer = self.bridge.upload_media(ctx.client_id, ctx.run_id, path, command["location_id"], name)
                url = answer.get("url") if isinstance(answer, dict) else None
                if not https_ok(url):
                    raise Skill6CallError("failed", f"Convert & Flow gave no usable media address for {path}.", failure_code="provider_refused",
                                          retry="after_reconcile", recovery="Check the client's Convert & Flow media connection and send the pictures again.")
                d["ghl_media_url"] = url
                uploaded, changed = uploaded + 1, True
        if changed:
            self.host.keep_file(ctx.client_id, ctx.run_id, rel,
                                (json.dumps(image_map, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        return uploaded

    def _restore_blocks(self, command, ctx, prior_body, *, start_url, seo, evidence_base, tag):
        notes = []
        try:
            for b in prior_body["blocks"]:
                try:
                    raw = self.host.fetch_file(ctx.client_id, ctx.run_id, b["file"])
                except Refusal:
                    return False, f"block {b['name']}'s stored code is missing"
                if hashlib.sha256(raw).hexdigest() != b["sha256"]:
                    return False, f"block {b['name']}'s stored code does not match its hash"
                self._install_one(command, ctx, b, start_url=start_url, append=False, file_rel=b["file"], seo=seo,
                                  evidence_rel=f"{evidence_base}/putback-{tag}/{b['name']}",
                                  receipt_rel=f"skill06/receipts/{safe_name(tag)}-putback-{b['name']}.json")
            self._read_back(command, ctx, prior_body["preview_address"], [b["marker"] for b in prior_body["blocks"]],
                            f"{evidence_base}/putback-{tag}/readback", safe_name(tag), prior_body["page_id"])
            return True, f"the earlier revision's {len(prior_body['blocks'])} blocks were put back on the page by name"
        except Skill6CallError as exc:
            notes.append(exc.message)
        except Refusal as exc:
            notes.append(str(exc))
        return False, "the earlier blocks could not all be put back: " + "; ".join(notes)

    def _install(self, command, at):
        inputs = command["inputs"]
        page_key, version, revision = inputs["page_key"], inputs["version"], inputs["revision"]
        ctx = self._context(command)
        rec = self._page_revision(ctx, command)
        body = rec["body"]
        self._require_passing_look(body)
        code = self._paste_code(ctx, body)
        self._require_form_delivers(command, code)
        prefix = ""
        if inputs.get("chooser_file") is not None:
            try:
                prefix = self.host.fetch_file(ctx.client_id, ctx.run_id, inputs["chooser_file"]).decode("utf-8")
            except (Refusal, UnicodeDecodeError):
                raise Skill6CallError("refused", "The chooser script for the main page cannot be read.",
                                      failure_code="missing_prerequisite", retry="never",
                                      recovery="Store the chooser script in the run folder before installing the main page.") from None
            if not prefix.strip():
                raise Skill6CallError("refused", "The chooser script for the main page is empty.", failure_code="invalid_input",
                                      retry="never", recovery="Write the chooser script (F43) first, then install the main page.")

        current, same_version = self._current_body(ctx, page_key, version, inputs["page_id"])
        if inputs["page_id"] is None and current and "after" in current and inputs.get("funnel_id") in (None, current["funnel_id"]) \
                and (inputs["page_name"], inputs["path"]) == (current["page_name"], current["path"]):
            # the same page asked for again after a failed read-back or look: it goes on the page already made, not on a second one
            inputs = {**inputs, "page_id": current["page_id"], "funnel_id": current["funnel_id"]}
        if inputs["page_id"] is not None and current is None:
            raise Skill6CallError("refused", "The page already holds code blocks, but its block plan is not stored.",
                                  failure_code="missing_prerequisite", retry="never",
                                  recovery="Install the first revision of this page through this installer before changing it.")
        on_existing_page = inputs["page_id"] is not None and current is not None
        existing_blocks = len(current["blocks"]) if on_existing_page else 0
        # A copied version B page goes in block by block by name; only a change of this same version may skip unchanged blocks.
        prior_blocks = current["blocks"] if (on_existing_page and same_version) else []
        earlier = None
        if on_existing_page:
            try:
                earlier = "".join(self.host.fetch_file(ctx.client_id, ctx.run_id, b["file"]).decode("utf-8")
                                  for b in current["blocks"])
            except (Refusal, UnicodeDecodeError):
                earlier = None  # the earlier code cannot be read: the marker choice stays as it was

        whole = prefix + code
        try:
            plan = blocks.plan_blocks(whole, page_key, existing_blocks, earlier=earlier)
        except blocks.BlockPlanError as exc:
            raise Skill6CallError("refused", clip(str(exc)), failure_code="invalid_input", retry="never",
                                  recovery="Fix the page code so it can be cut into code blocks, then send it again.") from None
        check_direct(self.host, whole, "The page is not installed: ", LIFTED_BYTES)
        for b in plan["blocks"]:
            check_direct(self.host, b["code"], f"Block {b['name']} is not installed: ", blocks.MAX_BLOCK_BYTES)

        evidence_base = f"skill06/evidence/{safe_name(command['command_id'])}"
        effective_inputs = dict(inputs)
        if on_existing_page:  # the funnel the page is in, never the one the caller names
            if inputs["funnel_id"] not in (None, current["funnel_id"]):
                raise Skill6CallError("refused", "Nothing was written. This page is in another funnel than the one this request names.",
                                      failure_code="invalid_input", retry="never",
                                      recovery=f"Send funnel_id null or {current['funnel_id']}, the funnel this page was installed in.")
            effective_inputs.update(funnel_id=current["funnel_id"], funnel_name=current.get("funnel_name") or inputs.get("funnel_name"))
        elif inputs["funnel_id"] is not None and not inputs.get("funnel_name"):
            effective_inputs["funnel_name"] = self._funnel_name_for(ctx, inputs["funnel_id"])
        # A new page goes in by the funnel's name, so the name and the id must be one funnel's; a page that exists goes by its own id.
        who_can_open = self._before_public(command, ctx, effective_inputs["funnel_id"], None if on_existing_page else effective_inputs.get("funnel_name"),
                                           inputs["page_id"], inputs["path"])
        self._send_web_copies(command, ctx, page_key, required=body.get("design_system") == 2)
        seo = seo_payload(inputs["seo"], blocks.visible_text(whole))
        funnel_id, page_id, start_url, funnel_name = self._create_page(command, ctx, effective_inputs, evidence_base)
        if not (on_existing_page and same_version):  # kept under its own page id: the domain opens it, also when this install breaks off
            self._save_state(ctx, command, UNFINISHED_KIND, f"{ctx.run_id}:{page_key}:{version}:{page_id}",
                             {"page_key": page_key, "version": version, "page_id": page_id})
        live = self._is_live(ctx, page_key, version, page_id)
        out_blocks, preview_address = [], None
        try:
            for index, b in enumerate(plan["blocks"]):
                prior = prior_blocks[index] if index < len(prior_blocks) else None
                if prior is not None and prior.get("sha256") == b["sha256"] and prior.get("receipt") and prior.get("file"):
                    out_blocks.append({"name": b["name"], "place": b["place"], "bytes": b["bytes"], "sha256": b["sha256"],
                                       "marker": b["marker"], "receipt": prior["receipt"], "file": prior["file"]})
                    continue
                block_rel = f"skill06/blocks/{safe_name(page_key)}-{version}-r{revision}/{b['name']}.html"
                block_ws = self.host.keep_file(ctx.client_id, ctx.run_id, block_rel, b["code"].encode("utf-8"))
                try:
                    receipt_ws, preview = self._install_one(
                        command, ctx, b, start_url=start_url, append=(index >= existing_blocks and index > 0), file_rel=block_ws, seo=seo,
                        evidence_rel=f"{evidence_base}/block-{b['name']}",
                        receipt_rel=f"skill06/receipts/{safe_name(page_key)}-{version}-r{revision}/{b['name']}.json")
                except Skill6CallError as exc:
                    raise Skill6CallError(exc.state, clip(f"Block {b['name']} failed: {exc.message}"), failure_code=exc.failure_code,
                                          retry=exc.retry, recovery=exc.recovery,
                                          details={"failed_block": b["name"], "page_id": page_id, "funnel_id": funnel_id,
                                                   "installed": [x["name"] for x in out_blocks]}) from None
                if preview_address is None:
                    preview_address = preview
                elif preview != preview_address:
                    raise Skill6CallError("failed", "Skill 6 gave different preview addresses for the blocks of one page.",
                                          failure_code="check_failed", retry="after_reconcile",
                                          recovery="Read the page back through Skill 6 and reconcile the blocks before trying again.")
                out_blocks.append({"name": b["name"], "place": b["place"], "bytes": b["bytes"], "sha256": b["sha256"],
                                   "marker": b["marker"], "receipt": receipt_ws, "file": block_ws})

            if preview_address is None and current:
                preview_address = current.get("preview_address")
            if not https_ok(preview_address):
                raise Skill6CallError("failed", "Skill 6 gave no preview address to read the page back from.",
                                      failure_code="check_failed", retry="after_reconcile",
                                      recovery="Read the page through Skill 6 before trying again.")
            self._save_unfinished(ctx, command, page_key, version, {
                "page_key": page_key, "version": version, "page_revision": revision, "funnel_id": funnel_id, "funnel_name": funnel_name,
                "page_id": page_id, "page_name": inputs["page_name"], "path": inputs["path"], "preview_address": preview_address,
                "blocks": out_blocks})
            readback_rel = f"{evidence_base}/readback"
            rb = self._read_back(command, ctx, preview_address, [b["marker"] for b in out_blocks],
                                 readback_rel, f"{safe_name(page_key)}-{version}-r{revision}", page_id)
            pictures = self._store_live_pictures(command, ctx, rb, page_key, version, revision)
            if body.get("design_system") == 2:
                self._look(command, ctx, page_key, version, revision, look_only=True)  # this revision is installed: looked at, never repaired
        except Skill6CallError as exc:
            note = ""
            finished = self.store.get(ctx.client_id, CURRENT_KIND, f"{ctx.run_id}:{page_key}:{version}")
            if live and finished and finished["body"]["page_id"] == page_id:
                restored, why = self._restore_blocks(command, ctx, finished["body"], start_url=start_url, seo=seo,
                                                     evidence_base=evidence_base, tag=f"r{revision}")
                if restored:
                    self._save_unfinished(ctx, command, page_key, version, {
                        **finished["body"], "page_name": inputs["page_name"], "path": inputs["path"]})
                note = (" The page's " + why + ".") if restored else (" " + why + ".")
            details = dict(exc.details) if isinstance(exc.details, dict) else {}
            details.update({"page_id": page_id, "funnel_id": funnel_id, "installed": [x["name"] for x in out_blocks]})
            raise Skill6CallError(exc.state, clip(exc.message + note), failure_code=exc.failure_code,
                                  retry=exc.retry, recovery=exc.recovery, details=details) from None

        state_body = {"page_key": page_key, "version": version, "page_revision": revision, "funnel_id": funnel_id,
                      "funnel_name": funnel_name or self._funnel_name_for(ctx, funnel_id), "page_id": page_id,
                      "preview_address": preview_address, "blocks": out_blocks, "pictures": pictures,
                      "order_ok": True, "look_passed": True, "readback_evidence_dir": readback_rel, "seo": seo,
                      "design_system": body.get("design_system")}
        self._save_history(ctx, command, page_key, version, revision, state_body)
        self._save_current(ctx, command, page_key, version, state_body)
        no_step = self._store_step(command, ctx, page_key, funnel_id, page_id) if version == "A" else None

        out_public = [{key: b[key] for key in ("name", "place", "bytes", "sha256", "receipt")} for b in out_blocks]
        details = {"page_key": page_key, "version": version, "revision": revision, "funnel_id": funnel_id,
                   "page_id": page_id, "preview_address": preview_address, "blocks": out_public,
                   "pictures": pictures, "published": False}
        message = clip(f"Installed {len(out_public)} code block(s) in Convert & Flow; the read-back passed"
                       + (" and the look passed. " if body.get("design_system") == 2 else ". ")
                       + who_can_open
                       + (f" Its funnel step could not be read, so no test can start on it: install it again. {no_step}" if no_step else ""))
        return records.result_for(command, "done", message, at, details=details,
                                  object_refs=[{"kind": "page", "id": f"{ctx.run_id}:{page_key}:{version}", "revision": revision}])

    # ---- page.publish ------------------------------------------------------------------------------------
    def _publish(self, command, at):
        inputs = command["inputs"]
        page_key, version, revision, page_id = inputs["page_key"], inputs["version"], inputs["revision"], inputs["page_id"]
        ctx = self._context(command)
        rec = self.store.get(ctx.client_id, CURRENT_KIND, f"{ctx.run_id}:{page_key}:{version}")
        body = rec["body"] if rec else None
        if not body or body.get("page_revision") != revision or body.get("page_id") != page_id or body.get("page_key") != page_key:
            raise Skill6CallError("refused", "Publishing is refused: this page revision has no completed install plan.",
                                  failure_code="missing_prerequisite", retry="never",
                                  recovery="Install this revision, pass the read-back and the look, then ask to publish.")
        plan_blocks = body.get("blocks") or []
        if not plan_blocks or any(not b.get("receipt") for b in plan_blocks) or body.get("order_ok") is not True:
            raise Skill6CallError("refused", "Publishing is refused: not every code block has its own receipt, or the order check has not passed.",
                                  failure_code="missing_prerequisite", retry="never",
                                  recovery="Install the revision again and pass the read-back before asking to publish.")
        if body.get("look_passed") is not True:
            raise Skill6CallError("refused", "Publishing is refused: the look of the live pictures has not passed.",
                                  failure_code="missing_prerequisite", retry="never",
                                  recovery="Pass the look on the live pictures before asking to publish.")
        self._require_form_delivers(command, self._paste_code(ctx, self._page_revision(ctx, command)["body"]))
        object_ref = {"kind": "page", "id": f"{ctx.run_id}:{page_key}:{version}", "revision": revision}
        grant = self.authority.check(command, "publish", object_ref)
        approval_ref = grant["approval_id"]
        gate = self.approvals.copy_for_publish_gate(ctx.client_id, ctx.run_id, approval_ref, [page_id])
        # Skill 6's gate takes only proof made on this machine, and the yes may come long after the install.
        evidence_rel = f"skill06/evidence/{safe_name(command['command_id'])}/readback"
        self._read_back(command, ctx, body["preview_address"], [b["marker"] for b in plan_blocks], evidence_rel,
                        f"{safe_name(page_key)}-{version}-r{revision}", page_id)
        try:
            self.bridge.require_publish(ctx.client_id, ctx.run_id, gate["approval_ref"], command["location_id"], page_id,
                                        self._run_folder(ctx) / evidence_rel, gate["store_folder"])
        except Skill6CallError as exc:
            if exc.state == "unknown":
                raise
            raise Skill6CallError("refused", clip("Skill 6's publish gate refused: " + exc.message), failure_code="not_authorized",
                                  retry="after_owner",
                                  recovery="Settle the reason Skill 6 gives, then send page.publish again. Nobody publishes this page before the gate passes.") from None
        value = self.bridge.publish_page(ctx.client_id, ctx.run_id, page_id, command["location_id"], body.get("preview_address"))
        if isinstance(value, dict) and value.get("owner_proof_run_required"):
            value, bot_check = self._served_live(ctx, body, at)
            says = seen_there(body["seo"]["canonical"], page_key, version) if bot_check else None
            seen_at = says and said(self.authority, command, "publish", object_ref, says)
            if seen_at and self.holds(command, page_key, version, page_id):
                value = {"address": body["seo"]["canonical"], "read_back_at": None, "seen_by_owner_at": seen_at}
            value = value or self._press_publish(ctx, command, body, approval_ref, says)
        address = value.get("address") if isinstance(value, dict) else None
        read_back_at = value.get("read_back_at") if isinstance(value, dict) else None
        seen = {"seen_by_owner_at": value["seen_by_owner_at"]} if isinstance(value, dict) and time_ok(value.get("seen_by_owner_at")) else {}
        if not https_ok(address) or not (seen or time_ok(read_back_at)):
            raise Skill6CallError("failed", "Skill 6 returned no live address and time for the published page.",
                                  failure_code="check_failed", retry="after_reconcile",
                                  recovery="Read the page back through Skill 6 before claiming it is live.")
        publish_body = {"page_key": page_key, "version": version, "revision": revision, "page_id": page_id,
                        "address": address, "read_back_at": read_back_at, "published": True, "approval_id": approval_ref, **seen}
        self._save_state(ctx, command, PUBLISH_KIND, f"{ctx.run_id}:{page_key}:{version}:r{revision}", publish_body)
        details = {"page_key": page_key, "version": version, "revision": revision, "page_id": page_id,
                   "address": address, "read_back_at": read_back_at, **seen}
        return records.result_for(command, "done", "The page is published after the owner's decided yes. The owner saw it at its address; its domain shows "
                                  "a bot check, so the engine has not read it there and cannot watch it." if seen else
                                  "Published the page after the owner's decided yes and read it back.", at,
                                  details=details, object_refs=[object_ref])

    def _served_live(self, ctx, body, at):
        """The live address and time when a visitor already gets every code block of this revision there, or None; and
        whether a bot check stood in front of the page, so that nobody knows."""
        address = body["seo"]["canonical"]
        try:
            got = self.page_read(address) if self.page_read else {}
        except Exception:  # as in F45 and F46: an address that cannot be read is not live yet
            got = {}
        served = "".join((got.get("body") or "").split())
        codes = ["".join(self.host.fetch_file(ctx.client_id, ctx.run_id, b["file"]).decode("utf-8").split()) for b in body["blocks"]]
        live = {"address": address, "read_back_at": at} if got.get("ok") and all(code in served for code in codes) else None
        return live, got.get("bot_check") is True

    def holds(self, command, page_key, version, page_id):
        """What the account itself says without the public address: the page we put in stands in a funnel that has a domain."""
        installed = self.store.get(command["client_id"], CURRENT_KIND, f"{command['run_id']}:{page_key}:{version}")
        if not installed or installed["body"]["page_id"] != page_id:
            return False
        funnel = self.bridge.funnel(command["client_id"], command["run_id"], command["location_id"], funnel_id=installed["body"]["funnel_id"])
        return funnel["domain"] and page_id in funnel["pages"]

    def _without_a_yes(self, ctx, command, body, pages):
        """The other pages of ours in this funnel with no publish yes to what is on them now: its domain would open them too."""
        waiting = set()
        for rec in (*self.store.find(ctx.client_id, CURRENT_KIND), *self.store.find(ctx.client_id, UNFINISHED_KIND)):
            its = rec["body"]
            if its["page_id"] == body["page_id"] or its["page_id"] not in pages:
                continue
            there = Ctx(ctx.client_id, rec["run_id"], None, ctx.location_name)
            now, _ = self._current_body(there, its["page_key"], its["version"], its["page_id"])
            if not now or now["page_id"] != its["page_id"]:
                waiting.add(f"{its['page_key']} version {its['version']} (a page whose install broke off: delete it there, {its['page_id']})")
                continue
            page = f"{rec['run_id']}:{its['page_key']}:{its['version']}"
            given = self.store.get(ctx.client_id, PUBLISH_KIND, f"{page}:r{now['page_revision']}")
            try:
                self.authority.check({**command, "run_id": rec["run_id"], "approval_refs": [given["body"]["approval_id"]] if given else []}, "publish",
                                     {"kind": "page", "id": page, "revision": now["page_revision"]})
            except NotAuthorized:
                waiting.add(f"{its['page_key']} version {its['version']}")
        return sorted(waiting)

    def _press_publish(self, ctx, command, body, approval_ref, says=None):
        """Skill 6 has no publish operation until its first live proof run: the owner gets the exact clicks.
        Choosing the domain is the first of them, because that alone already makes the page public.
        `says`: what only the owner can say, when a bot check at the address keeps the engine from looking."""
        funnel = self.bridge.funnel(ctx.client_id, ctx.run_id, command["location_id"], funnel_id=body["funnel_id"])
        if not funnel["domain"]:
            page = f"{ctx.run_id}:{body['page_key']}:{body['version']}:r{body['page_revision']}"
            kept = self.store.get(ctx.client_id, PUBLISH_KIND, page)
            if not kept or not kept["body"]["published"]:  # the yes is kept, so the other pages of the funnel can count it
                self._save_state(ctx, command, PUBLISH_KIND, page, {
                    "page_key": body["page_key"], "version": body["version"], "revision": body["page_revision"], "page_id": body["page_id"],
                    "address": None, "read_back_at": None, "published": False, "approval_id": approval_ref})
            others = self._without_a_yes(ctx, command, body, funnel["pages"])
            if others:
                raise Skill6CallError("refused", clip("Your yes is good and kept, but this page needs its funnel's domain, and that opens every page of "
                                      "the funnel to everyone. These have no publish yes yet: " + ", ".join(others) + "."),
                                      failure_code="missing_prerequisite", retry="after_owner",
                                      recovery="Ask the owner for a publish yes to each of them and send page.publish for each. Or put this page into a new funnel of its own.")
        builder, address = self._builder_url(command["location_id"], body["page_id"]), body["seo"]["canonical"]
        by_hand = [clip(line) for line in (
            f"Sign in to Convert & Flow as {ctx.location_name}.",
            *(() if funnel["domain"] else (
                f"Open Sites, Funnels, {body.get('funnel_name') or 'this funnel'}, Settings, choose your domain under Domain and press Save. From that moment "
                "anyone can open every page of this funnel.",)),
            f"Open this page's editor: {builder}",
            "Click the blue Publish button at the top right. If Convert & Flow asks you to confirm, confirm.",
            *((f"Open {address} in a private browser window. This domain shows a bot check to every program, so only you can see the page there.",
               f"Compare it with its preview: {body['preview_address']}",
               "Tell your agent whether it is there. The agent then asks you to confirm just that, and the page is recorded as seen by you.") if says else (
                f"Open {address} in a private browser window and check that the new page shows.",
                "Tell your agent it is published. The agent sends page.publish again with the same yes; the engine then reads the address itself and records the page as live.")))]
        raise Skill6CallError("refused", f"Your yes is good and every check passed. Version {body['version']} of {body['page_key']} waits in Convert & Flow for "
                              + ("your press of Publish. " if funnel["domain"] else "your domain and your press of Publish. Until then it has no public address. ") + "The engine does not press it before an owner-gated proof run.",
                              failure_code="unavailable", retry="after_owner", details={"by_hand": by_hand, **({"plan": says} if says else {})},
                              recovery=ask_what_the_owner_saw("publish", "page.publish", "this page and revision") if says else
                              ("" if funnel["domain"] else "Choose the domain in the funnel's Settings. ") + f"Open {builder} and click Publish at the top right. Then tell your agent, who sends page.publish again.")

    # ---- page.put_back -----------------------------------------------------------------------------------
    def _put_back(self, command, at):
        inputs = command["inputs"]
        page_key, version, revision, page_id = inputs["page_key"], inputs["version"], inputs["revision"], inputs["page_id"]
        ctx = self._context(command)
        rec = self._page_revision(ctx, command)
        self._require_passing_look(rec["body"])
        history = self.store.get(ctx.client_id, INSTALL_KIND, f"{ctx.run_id}:{page_key}:{version}:r{revision}")
        if not history or not history["body"].get("blocks") or not history["body"].get("seo"):
            raise Skill6CallError("refused", "There is no stored block plan for that revision.", failure_code="missing_prerequisite",
                                  retry="never", recovery="Put back a revision that was installed through this installer before.")
        target = history["body"]
        target_blocks = target["blocks"]
        codes = []
        for b in target_blocks:
            try:
                raw = self.host.fetch_file(ctx.client_id, ctx.run_id, b["file"])
            except Refusal:
                raise Skill6CallError("refused", f"The stored code of block {b['name']} is missing.", failure_code="missing_prerequisite",
                                      retry="never", recovery="Install this revision again so its block files are stored.") from None
            if hashlib.sha256(raw).hexdigest() != b["sha256"]:
                raise Skill6CallError("failed", f"The stored code of block {b['name']} does not match its hash.", failure_code="check_failed",
                                      retry="after_reconcile", recovery="Read what was stored for this revision and install it again.")
            codes.append(raw.decode("utf-8"))
        check_direct(self.host, "".join(codes), "The page is not put back: ", LIFTED_BYTES)
        for b, code in zip(target_blocks, codes):
            check_direct(self.host, code, f"Block {b['name']} is not put back: ", blocks.MAX_BLOCK_BYTES)
        who_can_open = self._before_public(command, ctx, target["funnel_id"], None, page_id, urlsplit(target["seo"]["canonical"]).path or "/")
        start_url = self._builder_url(command["location_id"], page_id)
        evidence_base = f"skill06/evidence/{safe_name(command['command_id'])}"
        out_blocks = []
        for b in target_blocks:
            receipt_ws, preview = self._install_one(
                command, ctx, b, start_url=start_url, append=False, file_rel=b["file"], seo=target["seo"],
                evidence_rel=f"{evidence_base}/putback-{b['name']}",
                receipt_rel=f"skill06/receipts/{safe_name(page_key)}-{version}-r{revision}/putback-{b['name']}.json")
            out_blocks.append({"name": b["name"], "place": b["place"], "bytes": b["bytes"], "sha256": b["sha256"],
                               "marker": b["marker"], "receipt": receipt_ws, "file": b["file"]})
        readback_rel = f"{evidence_base}/readback"
        self._read_back(command, ctx, preview, [b["marker"] for b in out_blocks], readback_rel,
                        f"{safe_name(page_key)}-{version}-r{revision}-putback", page_id)
        updated = dict(target, blocks=out_blocks, readback_evidence_dir=readback_rel, order_ok=True,
                       page_revision=revision, page_id=page_id)
        self._save_current(ctx, command, page_key, version, updated)
        blocks_public = [{key: b[key] for key in ("name", "place", "bytes", "sha256", "receipt")} for b in out_blocks]
        details = {"page_key": page_key, "version": version, "revision": revision, "page_id": page_id, "blocks": blocks_public}
        return records.result_for(command, "done", clip(f"Put the earlier revision's {len(blocks_public)} code block(s) back on the page by name. " + who_can_open),
                                  at, details=details,
                                  object_refs=[{"kind": "page", "id": f"{ctx.run_id}:{page_key}:{version}", "revision": revision}])
