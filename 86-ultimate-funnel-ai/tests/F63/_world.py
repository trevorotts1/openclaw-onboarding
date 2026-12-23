"""Test world for F63: an in-memory store, a stand-in host, Skill 71's look-only stub and a planted Skill 6."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
REPOSITORY = ENGINE.parent
for entry in (str(ENGINE), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from ufa.adapters.skill06 import Skill06  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.contract_tests import shape  # noqa: E402
from ufa.journeys.quiz import rules  # noqa: E402
from ufa.journeys.quiz.module import Quiz  # noqa: E402

from _fake_skill6 import FakeSkill6  # noqa: E402

CLIENT, RUN, WORKSPACE, LOCATION, BINDING = "client-a", "run-a", "workspace-a", "location-a", "binding-a"
SKILL6_FOLDER = REPOSITORY / "06-ghl-install-pages"
PROBES = {"api_capabilities": {}, "recorded_profiles": [],
          "lanes": {"playwright": {"available": True}, "openclaw_extension": {"available": False},
                    "agent_browser": {"available": False}, "computer_use": {"available": False}}}
DOMAIN = "www.example.com"
QUESTIONS = [
    {"question": "Which sounds most like you?", "options": [
        {"label": "I work alone", "tag": "solo"},
        {"label": "I make videos", "tag": "creators"}]},
    {"question": "What do you need most right now?", "options": [
        {"label": "A simpler plan", "tag": "solo"},
        {"label": "More visibility", "tag": "creators"}]},
    {"question": "How soon do you want to start?", "required": False, "options": [
        {"label": "This week", "tag": "creators"},
        {"label": "When I am ready", "tag": "solo"}]},
]


def audience_row(tag, name, number=1):
    page_key = tag.replace("-", "_")
    return {
        "tag": tag, "page_key": page_key, "name": name, "angle": f"angle for {name}",
        "button": name, "for_whom": f"For {name}.", "reason": "Confirmed by the owner.", "sources": [],
        "page_address": f"https://{DOMAIN}/{page_key}",
        "visit_reference": {"field": "visit_ref", "value": f"visit:{tag}:angle", "audience_tag": tag,
                            "angle": "angle"},
        "page_revisions": {"A": {"record_id": f"{RUN}:{page_key}:A", "revision": 1},
                           "B": {"record_id": f"{RUN}:{page_key}:B", "revision": 1}},
        "test": {"experiment_id": f"{RUN}:{page_key}:test"},
        "question_link": f"https://{DOMAIN}/{page_key}?aud={tag}&pick=1",
    }


def plan_body(audiences=None):
    audiences = [audience_row("solo", "Solo founders", 1), audience_row("creators", "Creators", 2)] \
        if audiences is None else audiences
    return {
        "schema_version": "1.0", "run_id": RUN, "promise_id": "promise-1", "offer_revision": 1,
        "page_kind": "opt_in", "visitor_temperature": "cold",
        "default_page": {"page_key": "main", "address": f"https://{DOMAIN}/",
                         "page_revision": {"record_id": f"{RUN}:main:A", "revision": 1,
                                           "html_file": f"runs/{CLIENT}/{RUN}/main/A/r1.html",
                                           "look_receipt": None, "needs_look": True}},
        "audiences": audiences,
        "destination": {"destination_id": f"{RUN}:destination", "revision": 1,
                        "approved_tags": [a["tag"] for a in audiences], "default_page_key": "main"},
        "question": {"for_page_key": "main", "question": "Which sounds most like you?", "choices": [],
                     "added": False, "revision": None, "why_not": "planted plan for F63", "quiz_offered": True},
        "links": [], "set_up_steps": [],
        "restricted_offer": {"marked": False, "category": None, "age_gender_split": False, "why": None},
    }


class Skill71LookStub:
    """F22's `page.check`, answering the look-only look and the installed-page look for the tests."""

    module = "skill71"

    def __init__(self, now):
        self.now, self.calls = now, []
        self.look = "passed"
        self.install_look = "passed"

    def handle(self, command):
        records.check("command", command)
        at = records.time_text(self.now())
        self.calls.append(copy.deepcopy(command))
        if command["action"] != "page.check":
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        inputs = command["inputs"]
        status = self.look if inputs["look_only"] else self.install_look
        if status == "no_answer":
            return records.result_for(command, "unknown", "Skill 71 did not answer the look.", at)
        if status == "refused":
            return records.result_for(command, "failed", "Skill 71 refused the look.", at,
                                      failure_code="provider_refused",
                                      recovery_action="Read what Skill 71 says, then ask again.")
        base = {"page_key": inputs["page_key"], "version": inputs["version"], "revision": inputs["revision"]}
        file_rel = (f"runs/{command['client_id']}/{command['run_id']}/{inputs['page_key']}/{inputs['version']}/"
                    f"r{inputs['revision']}-look.json")
        if status == "passed":
            look = shape("look_receipt", file=file_rel)
            details = {**base, "passed": True, "failing_lines": [], "look_receipt": look}
            message = "The page passed the checks."
        else:
            word = "blocked" if status == "blocked" else "failed"
            lines = ["line 3 spacing is cramped in section 2"]
            look = shape("look_receipt", status=word, average=7.9, failing_lines=lines, automatic_fails=[],
                         file=file_rel)
            details = {**base, "passed": False, "failing_lines": lines, "look_receipt": look}
            message = "The page did not pass: 1 line(s) failed."
        return records.result_for(command, "done", message, at, details=details,
                                  object_refs=[{"kind": "page", "id": command["target"]["id"],
                                                "revision": inputs["revision"]}],
                                  observed_version=inputs["revision"])


class World:
    def __init__(self, *, look="passed", install_look="passed"):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.now = stand_ins.Clock()
        self.fake = FakeSkill6()
        self.host = stand_ins.OpenClawHostStandIn(self.folder, child=self.fake.child,
                                                  skills={6: str(SKILL6_FOLDER)})
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.now)
        self.approvals = stand_ins.ApprovalsStandIn(now=self.now)
        self.authority = stand_ins.AuthorityStandIn(self.approvals, store=self.store, now=self.now)
        self.skill71 = Skill71LookStub(self.now)
        self.skill71.look, self.skill71.install_look = look, install_look
        self.skill06 = Skill06(self.host, self.store, self.approvals, self.authority, self.skill71,
                               probes=PROBES, now=self.now)
        self.quiz = Quiz(self.store, host=self.host, skill06=self.skill06, skill71=self.skill71, now=self.now)
        self.brand_doc = json.loads((HERE / "fixtures" / "brand.json").read_text(encoding="utf-8"))
        self.questions = copy.deepcopy(QUESTIONS)
        self.store.put("binding", contract_tests.example("binding"))
        self.store.put("campaign", contract_tests.example("campaign"))
        self.host.keep_file(CLIENT, RUN, "image-map-upload/image-map.json", b'{"images": []}\n')
        self.plan_record = self.seed_plan(plan_body())

    def close(self):
        self._tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def seed_plan(self, body):
        record = records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                             run_id=RUN, kind="page_plan", record_id=f"{RUN}:page-plan", revision=1, body=body)
        self.store.put("page_plan", record)
        return record

    def edit_plan(self, change):
        current = self.store.get(CLIENT, "page_plan", f"{RUN}:page-plan")
        body = copy.deepcopy(current["body"])
        change(body)
        record = records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                             run_id=RUN, kind="page_plan", record_id=current["record_id"],
                             revision=current["revision"] + 1, body=body)
        self.store.put("page_plan", record)
        self.plan_record = record
        return record

    def brand(self):
        return copy.deepcopy(self.brand_doc)

    def build(self, **more):
        args = {"questions": copy.deepcopy(self.questions), "brand": self.brand()}
        args.update(more)
        return self.quiz.build(CLIENT, RUN, **args)

    def approve_publish(self, approval_id="approval-1", *, status="approved", revision=2,
                        page_key=rules.QUIZ_PAGE_KEY, version="A", kind="publish", action="page.publish",
                        decided_by=None):
        base = shape("approval")["request"]
        request = {**base, "kind": kind, "action": action,
                   "object": {"kind": "page", "id": f"{RUN}:{page_key}:{version}", "revision": revision}}
        if status == "approved":
            decided_by = decided_by or {"kind": "owner", "id": "owner-1"}
            decided_at = "2026-12-22T14:30:00Z"
        else:
            decided_by, decided_at = None, None
        approval = shape("approval", approval_id=approval_id, status=status, decided_by=decided_by,
                         decided_at=decided_at, request=request)
        self.approvals.plant(approval)
        return approval

    def card_events(self):
        return [event for event in self.store.events(CLIENT, RUN) if event["event_type"] == "card"]

    def page_revisions(self, record_id=None):
        return [record for record in (self.store.find(CLIENT, "page_revision", run_id=RUN) or [])
                if record_id in (None, record["record_id"])]

    def install_click(self, operation=None):
        out = [r["args"] for r in self.fake.requests if r["op"] == "run_recipe"]
        return [a for a in out if operation is None or a["operation"] == operation]

    def readbacks(self):
        return [r["args"] for r in self.fake.requests if r["op"] == "readback"]
