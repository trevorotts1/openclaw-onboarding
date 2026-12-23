"""Fixtures and stand-ins for the F26 tests: a scripted host child, an owner's planted yes, one run.

No real process, network, browser or credential is used: the host stand-in answers `run_child` with
`FakeSkill44`, the authority is F01's `AuthorityStandIn` over a planted approval, and everything
lives in a throwaway folder this process owns.
"""
import copy
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NotAuthorized  # noqa: E402
from ufa.core.contracts.stand_ins import (ApprovalsStandIn, AuthorityStandIn, Clock, ModuleStandIn,
                                            OpenClawHostStandIn, StoreStandIn, WorkOrdersStandIn)  # noqa: E402
from ufa.adapters.skill44 import Skill44Adapter  # noqa: E402

CLIENT, RUN, LOCATION, WORKSPACE = "client-a", "run-a", "location-a", "workspace-a"
SKILL_DIRS = {44: "skills/44-convert-and-flow-operator", 50: "skills/50-email-engine"}
SETTINGS = {
    "GOHIGHLEVEL_API_KEY": "ufa-test-placeholder-pit-value",
    "GOHIGHLEVEL_LOCATION_ID": LOCATION,
    "GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN": "ufa-test-placeholder-refresh-value",
    "MISSION_CONTROL_URL": "http://127.0.0.1:9",
    "MC_API_TOKEN": "ufa-test-placeholder-control-value",
    "COMPANY_SLUG": "company-a",
}
COMMAND_SCOPE = {"client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION, "run_id": RUN}

HANDOFF = {
    "location_id": LOCATION, "funnel_id": "funnel-1", "page_id": "page-1",
    "forms": [{"form_id": "form-1", "form_name": "Class sign-up", "page_section": "hero",
               "optin_fields": ["email"]}],
    "conversational_requirements": {"triggers": ["opt-in"]},
}
INTAKE = {"publish_target": "ghl", "automation_scope": "workflows"}
EMAIL_ITEM = {"subject": "Your seat is saved", "body_file": "runs/run-a/emails/1.html"}
EMAIL_BODY = b"<p>Thanks for signing up. See you Thursday at 7.</p>"
DRAFT_INPUTS = {"page_key": "solo", "form_id": "form-1", "start_tag": "ufa-solo-a",
                "emails": [EMAIL_ITEM], "re_entry": "once"}
SKILL6_HANDOFF = {
    "from": "06-ghl-install-pages (P4 funnel build)",
    "to": "44-convert-and-flow-operator (P5 automation build)",
    "funnel_template_id": "squeeze-page", "location_id": LOCATION,
    "timing": {"timezone": "America/New_York"}, "timing_review_required": True,
    "recommended": True, "mandatory": True,
    "to_build": [
        {"automation_id": "soap-opera-sequence", "category": "welcome-indoctrination", "role": "primary",
         "name": "Soap Opera Sequence", "build_now": True,
         "ref": "automation-templates/welcome-indoctrination/soap-opera-sequence.json"},
        {"automation_id": "daily-seinfeld-sequence", "role": "secondary", "build_now": False},
    ],
    "reference_only": [], "note": "Each to_build automation is a Skill 44 job.", "ts": "2026-12-22T14:30:00Z",
}
DRAFT_EXPORT = {
    "id": "workflow-1", "name": "Skill 86 follow-up: solo", "status": "draft",
    "workflowData": {"templates": [{"id": "e1", "type": "email", "name": "Email 1: Your seat is saved"}]},
    "newTriggers": [{
        "id": "trigger-1", "type": "contact_tag", "workflowId": "workflow-1", "active": False,
        "conditions": [{"operator": "index-of-true", "field": "tagsAdded", "value": "ufa-solo-a",
                        "title": "Tag Added", "type": "select", "id": "tag-added"}],
    }],
}
SNAPSHOT = {
    "name": "Skill 86 follow-up: solo", "version": 1,
    "workflowData": {"templates": [{"id": "e1", "type": "email", "name": "Email 1: Your seat is saved",
                                    "attributes": {"subject": "Your seat is saved", "body": "<p>old</p>",
                                                   "html": "<p>old</p>", "fromName": ""}}]},
    "newTriggers": [{"id": "trigger-1", "type": "contact_tag", "active": False}],
}
REVIEW = {
    "workflow_id": "workflow-1", "builder_model": "builder-model", "reviewer_model": "reviewer-model",
    "passed": True, "qc": {"script": "qc-built-workflow.sh", "exit_code": 0, "checklist_complete": True,
                           "wf_items": "22/22", "rubric": 8.9},
}


class FakeSkill44:
    """A scripted child: the answer a real Skill 44 (`caf`) or Skill 50 entry would give."""

    def __init__(self, world="works"):
        self.world = world
        self.calls = []
        self.active = {}
        self.restored = {}
        self.tags = {}
        self.contact_fields = {}
        self.verified = True
        self.drop_tags = False

    def __call__(self, argv, environment, folder, input_text, timeout_seconds):
        self.calls.append({"argv": list(argv), "environment": dict(environment or {})})
        if self.world == "no_answer":
            return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}
        if self.world == "refuses":
            return {"exit_code": 1, "output": "", "timed_out": False,
                    "error_output": "SAFETY GATE: WRITE REFUSED: approval record does not match this write "
                                    "(kind 'automation_write'); mismatched: plan_sha256."}
        base = os.path.basename(argv[1]) if len(argv) > 1 else ""
        if base == "email-engine-entry.sh":
            run_dir = Path(argv[argv.index("--run-dir") + 1])
            target = run_dir / "working" / "copy" / "emails.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"sequence_id": "ufa-follow-up", "emails": [{
                "subjects": ["Your seat is saved", "Save your seat"],
                "body": "Thanks for signing up. See you Thursday at 7.", "ctas": ["Register"]}]}),
                encoding="utf-8")
            return {"exit_code": 0, "output": "ALL REQUESTED PHASES PASSED", "timed_out": False,
                    "error_output": ""}
        return self._caf(list(argv[3:]), folder)

    # ---- caf answers -------------------------------------------------------------------------------
    def _caf(self, toks, folder):
        if toks and toks[0] == "--experimental":
            toks = toks[1:]
        group = toks[0] if toks else ""
        verb = toks[1] if len(toks) > 1 else ""
        rest = toks[2:]
        if group == "workflows":
            return self._workflows(verb, rest, folder)
        if group == "contacts":
            return self._contacts(verb, rest)
        if group == "custom-fields" and verb == "create":
            name = rest[rest.index("--name") + 1] if "--name" in rest else "field"
            data_type = rest[rest.index("--data-type") + 1] if "--data-type" in rest else "TEXT"
            return self._ok({"id": "field-1", "name": name, "dataType": data_type, "verified": self.verified})
        if group == "locations" and verb == "custom-fields":
            return self._ok({"customFields": [{"id": "field-1", "name": "zhc_ufa_audience"}]})
        if group == "locations" and verb == "tags":
            return self._ok({"tags": [{"id": "tag-1", "name": "ufa-solo-a"}]})
        if group == "forms" and verb == "list":
            return self._ok({"forms": [{"id": "form-1", "name": "Class sign-up"}]})
        if group == "forms" and verb == "submissions":
            form_id = rest[0] if rest else ""
            return self._ok({"submissions": [{"id": "submission-1", "formId": form_id}]})
        return self._err(f"unexpected command: {' '.join(toks)}")

    def _workflows(self, verb, rest, folder):
        if verb == "precheck":
            return self._ok({"workflows": {}, "missing": [], "unverified": [], "ok": True})
        if verb == "build":
            rel = rest[rest.index("--from-automation-build") + 1]
            doc = json.loads((Path(folder) / rel).read_text(encoding="utf-8"))
            build, wf = doc["builds"][0], doc["builds"][0]["workflows"][0]
            wf_id = "workflow-1"
            key = f"{build['id']}__{wf['key']}"
            journal = rest[rest.index("--journal") + 1]
            jp = Path(folder) / journal
            jp.parent.mkdir(parents=True, exist_ok=True)
            with jp.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"unit_key": build["unit_key"], "remote_id": wf_id,
                                         "phase": "create", "status": "ok"}) + "\n")
            return self._ok({"workflows_created": 1, "steps_saved": len(wf["steps"]), "triggers_created": 1,
                             "errors": [], "notes": [], "workflow_ids": {key: wf_id},
                             "readback": {key: {"workflow_id": wf_id, "ok": True}},
                             "incomplete_actions": []})
        if verb == "export":
            wf_id = rest[rest.index("--workflow-id") + 1]
            out = rest[rest.index("--out") + 1]
            target = Path(folder) / out
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(self.export_doc(wf_id)), encoding="utf-8")
            return self._ok({"exported": out, "workflow_id": wf_id})
        if verb == "patch-trigger":
            wf_id = rest[rest.index("--workflow-id") + 1]
            trigger = json.loads((Path(folder) / rest[rest.index("--trigger-json") + 1]).read_text(encoding="utf-8"))
            self.active[wf_id] = trigger.get("active") is True
            return self._ok({"ok": True, "workflow_id": wf_id})
        if verb == "restore":
            wf_id = rest[rest.index("--workflow-id") + 1]
            snap = json.loads((Path(folder) / rest[rest.index("--snapshot") + 1]).read_text(encoding="utf-8"))
            self.restored[wf_id] = snap
            return self._ok({"ok": True, "workflow_id": wf_id, "restored_from": rest[-1]})
        if verb == "get":
            wf_id = rest[rest.index("--workflow-id") + 1]
            return self._ok(self.export_doc(wf_id))
        if verb == "list":
            return self._ok({"workflows": [{"id": "workflow-1", "name": "Skill 86 follow-up: solo"}]})
        return self._err(f"unexpected workflows {verb}")

    def export_doc(self, wf_id):
        if wf_id in self.restored:
            return copy.deepcopy(self.restored[wf_id])
        doc = copy.deepcopy(DRAFT_EXPORT)
        for trigger in doc["newTriggers"]:
            trigger["active"] = bool(self.active.get(wf_id))
        return doc

    def _contacts(self, verb, rest):
        if verb == "get":
            contact_id = rest[0]
            tags = [] if self.drop_tags else list(self.tags.get(contact_id, []))
            return self._ok({"contact": {"id": contact_id, "tags": tags,
                                         **self.contact_fields.get(contact_id, {})}})
        if verb == "add-tag":
            contact_id, tags = rest[0], rest[1:]
            self.tags.setdefault(contact_id, [])
            for tag in tags:
                if tag not in self.tags[contact_id]:
                    self.tags[contact_id].append(tag)
            return self._ok({"tags": tags})
        if verb == "update":
            contact_id = rest[0]
            mapping = {"--email": "email", "--phone": "phone", "--first-name": "firstName",
                       "--last-name": "lastName", "--company": "companyName"}
            fields = self.contact_fields.setdefault(contact_id, {})
            i = 1
            while i + 1 < len(rest):
                if rest[i] in mapping:
                    fields[mapping[rest[i]]] = rest[i + 1]
                i += 2
            return self._ok({"contact": {"id": contact_id, **fields}})
        if verb == "list":
            return self._ok({"contacts": [{"id": "contact-1", "tags": []}]})
        return self._err(f"unexpected contacts {verb}")

    @staticmethod
    def _ok(data):
        return {"exit_code": 0, "output": json.dumps(data), "error_output": "", "timed_out": False}

    @staticmethod
    def _err(message):
        return {"exit_code": 1, "output": "", "error_output": message, "timed_out": False}


class PlantedAuthority:
    """F01's AuthorityStandIn behind an owner's decided yes that matches the action being checked."""

    def __init__(self, now, *, block=False):
        self.now, self.block, self.approvals, self.last = now, block, self, None

    def read_for_write_gate(self, client_id, run_id, approval_id):
        """The planted yes as the approvals part gives it to Skill 44: under Command Center's minted id."""
        return {"approval_id": "launch-approval-1", "action": self.last["action"],
                "object_key": self.last["target"]["id"], "plan_sha256": "a" * 64,
                "scope": ["publish:DRAFT", "reentry:ONCE", "reentry:ALLOW-MULTIPLE"]}

    def check(self, command, kind, object_ref, *, amount=None):
        if self.block:
            raise NotAuthorized("the owner has not given a yes for this action")
        self.last = command
        request = {"kind": kind, "action": command["action"], "object": dict(object_ref),
                   "plan": "Wire the verified page's follow-up automation.", "audience": "Solo owners",
                   "amount": amount, "expires_at": "2027-01-01T00:00:00Z", "undo": "Run follow_up.restore."}
        approvals = ApprovalsStandIn(now=self.now)
        approvals.plant({"approval_id": "approval-1", "client_id": command["client_id"],
                         "location_id": command["location_id"], "run_id": command["run_id"],
                         "request": request, "status": "approved",
                         "decided_by": {"kind": "owner", "id": "owner-1"},
                         "decided_at": records.time_text(self.now()), "decided_in": "chat"})
        return AuthorityStandIn(approvals, now=self.now).check(command, kind, object_ref, amount=amount)

    def interrupt(self, client_id, run_id):
        raise NotImplementedError("interrupt is not part of F26")


class World:
    pass


def _wiring_record(export_ws, revision=1):
    body = {"page_key": "solo", "form_id": "form-1", "start_tag": "ufa-solo-a",
            "emails": [EMAIL_ITEM], "re_entry": "once", "publish_intent": "draft",
            "handoff_file": "handoff/automation-handoff.json", "handoff_page_id": "page-1",
            "workflow_id": "workflow-1", "workflow_name": "Skill 86 follow-up: solo",
            "folder": "launch-ufa-run-a", "build_method": "caf-cli", "draft": True,
            "switched_on": False, "export_file": export_ws, "state": "drafted",
            "drafted_at": "2026-12-22T14:30:00Z"}
    return records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                       run_id=RUN, kind="automation_wiring", record_id="run-a:solo",
                       revision=revision, body=body)


def _review_record(review, revision=1):
    body = {"page_key": "solo", "workflow_id": review["workflow_id"],
            "builder_model": review["builder_model"], "reviewer_model": review["reviewer_model"],
            "independent": review["builder_model"] != review["reviewer_model"],
            "passed": review["passed"], "qc": dict(review["qc"]),
            "recorded_at": "2026-12-22T14:30:00Z"}
    return records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                       run_id=RUN, kind="automation_review", record_id="run-a:solo",
                       revision=revision, body=body)


def seed_run(host, store, *, seed_draft=True, seed_review=True):
    """One prepared run: Skill 71 hand-off, intake, approved email, published destination, campaign."""
    store.put("campaign", contract_tests.example("campaign"))
    store.put("destination", contract_tests.example("destination"))
    host.keep_file(CLIENT, RUN, "handoff/automation-handoff.json", json.dumps(HANDOFF).encode("utf-8"))
    host.keep_file(CLIENT, RUN, "intake.json", json.dumps(INTAKE).encode("utf-8"))
    host.keep_file(CLIENT, RUN, "emails/1.html", EMAIL_BODY)
    host.keep_file(CLIENT, RUN, "workflows/1.json", json.dumps(SNAPSHOT).encode("utf-8"))
    host.keep_file(CLIENT, RUN, "routing/skill44-handoff.json", json.dumps(SKILL6_HANDOFF).encode("utf-8"))
    export_ws = host.keep_file(CLIENT, RUN, "automation/solo/export.json",
                               json.dumps(DRAFT_EXPORT).encode("utf-8"))
    if seed_draft:
        store.put("automation_wiring", _wiring_record(export_ws))
    if seed_review:
        store.put("automation_review", _review_record(REVIEW))
    return export_ws


def build_world(world="works", *, gate_answer=None, gate_callable=None, authority_block=False,
                seed_draft=True, seed_review=True, test_case=None, skills=None):
    """`seed_run` with the scripted child, a planted owner's yes and the full-funnel gate's answer."""
    now = Clock()
    folder = Path(tempfile.mkdtemp(prefix="f26-"))
    if test_case is not None:
        test_case.addCleanup(shutil.rmtree, str(folder), True)
    child = FakeSkill44(world)
    host = OpenClawHostStandIn(folder, settings=SETTINGS, skills=SKILL_DIRS if skills is None else skills,
                               child=child)
    store = StoreStandIn(host=host, now=now)
    authority = PlantedAuthority(now, block=authority_block)
    if gate_callable is not None:
        answers = {"may_start": gate_callable}
    elif gate_answer is not None:
        answers = {"may_start": gate_answer}
    else:
        answers = {"may_start": {"allowed": True, "missing": []}}
    gate = ModuleStandIn("full_funnel_gate", now=now, answers=answers)
    work_orders = WorkOrdersStandIn(store, now=now)
    adapter = Skill44Adapter(host=host, store=store, authority=authority, work_orders=work_orders,
                             full_funnel_gate=gate, now=now)
    export_ws = seed_run(host, store, seed_draft=seed_draft, seed_review=seed_review)
    w = World()
    w.adapter, w.host, w.store, w.child, w.now = adapter, host, store, child, now
    w.authority, w.gate, w.work_orders, w.folder, w.export_ws = authority, gate, work_orders, folder, export_ws
    return w


def command(action, **changes):
    """A valid Command for a skill44 action built from its frozen example."""
    ask = tables.actions()[action]["example"]
    record = contract_tests.example("command", action=action, target=dict(ask["target"]),
                                    inputs=copy.deepcopy(ask["inputs"]), expected_revision=0)
    if tables.actions()[action]["approval"] and "approval_refs" not in changes:
        record["approval_refs"] = ["approval-1"]
    record.update(changes)
    return record


def rewrite_file(host, rel, data):
    content = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
    return host.keep_file(CLIENT, RUN, rel, content)
