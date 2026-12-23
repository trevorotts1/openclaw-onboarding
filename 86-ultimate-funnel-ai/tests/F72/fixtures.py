"""Test world for F72: a saved F63 quiz draft, a quiet host, a fake Skill 71 look and command builders."""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.contract_tests import shape  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, OpenClawHostStandIn, StoreStandIn  # noqa: E402
from ufa.journeys.quiz import rules  # noqa: E402
from ufa.journeys.quiz.module import Quiz  # noqa: E402
from ufa.studio.quizview import QuizView, preview_file_path  # noqa: E402

CLIENT, RUN, WORKSPACE, LOCATION = "client-a", "run-a", "workspace-a", "location-a"
QUIZ_PAGE = f"{RUN}:{rules.QUIZ_PAGE_KEY}:{rules.VERSION}"
DOMAIN = "www.example.com"
INTRO = "Answer three quick questions."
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


class QuietHost(OpenClawHostStandIn):
    """A host that keeps files and never starts a child, a worker, a model call or a message."""

    def model_connection(self, role):
        raise AssertionError("a model connection was asked for")

    def run_child(self, argv, **more):
        raise AssertionError("a child process was started")

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        raise AssertionError("a Skill 71 worker was started")

    def message_owner(self, client_id, text, *, message_key):
        raise AssertionError("a message was sent")


class FakeSkill71:
    """F22's `page.check` look-only answer used while F63 builds the saved quiz draft."""

    module = "skill71"

    def __init__(self, clock):
        self.clock, self.calls = clock, []

    def handle(self, command):
        records.check("command", command)
        self.calls.append(copy.deepcopy(command))
        inputs = command["inputs"]
        file_rel = (f"runs/{command['client_id']}/{command['run_id']}/{inputs['page_key']}/"
                    f"{inputs['version']}/r{inputs['revision']}-look.json")
        look = shape("look_receipt", file=file_rel)
        details = {"page_key": inputs["page_key"], "version": inputs["version"], "revision": inputs["revision"],
                   "passed": True, "failing_lines": [], "look_receipt": look}
        return records.result_for(command, "done", "The page passed the checks.", records.time_text(self.clock()),
                                  details=details,
                                  object_refs=[{"kind": "page", "id": command["target"]["id"],
                                                "revision": inputs["revision"]}],
                                  observed_version=inputs["revision"])


def audience_row(tag, name):
    page_key = tag.replace("-", "_")
    return {
        "tag": tag, "page_key": page_key, "name": name, "angle": f"angle for {name}",
        "button": name, "for_whom": f"For {name}.", "reason": "Confirmed by the owner.", "sources": [],
        "page_address": f"https://{DOMAIN}/{page_key}",
        "visit_reference": {"field": "visit_ref", "value": f"visit:{tag}:angle", "audience_tag": tag, "angle": "angle"},
        "page_revisions": {"A": {"record_id": f"{RUN}:{page_key}:A", "revision": 1},
                           "B": {"record_id": f"{RUN}:{page_key}:B", "revision": 1}},
        "test": {"experiment_id": f"{RUN}:{page_key}:test"},
        "question_link": f"https://{DOMAIN}/{page_key}?aud={tag}&pick=1",
    }


def plan_body():
    audiences = [audience_row("solo", "Solo founders"), audience_row("creators", "Creators")]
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
                     "added": False, "revision": None, "why_not": "planted plan for F72", "quiz_offered": True},
        "links": [], "set_up_steps": [],
        "restricted_offer": {"marked": False, "category": None, "age_gender_split": False, "why": None},
    }


class World:
    """One client's campaign with F63's saved quiz draft and F72's module over the same store."""

    def __init__(self, case, *, questions=None, title=None, intro=INTRO, build=True, seed_campaign=True):
        self.folder = tempfile.mkdtemp(prefix="f72-")
        case.addCleanup(shutil.rmtree, self.folder, True)
        self.clock = Clock()
        self.host = QuietHost(self.folder)
        self.store = StoreStandIn(host=self.host, now=self.clock)
        self.skill71 = FakeSkill71(self.clock)
        self.quiz_module = Quiz(self.store, host=self.host, skill71=self.skill71, now=self.clock)
        self.quizview = QuizView(self.store, self.host, self.clock)
        self.brand_doc = json.loads((HERE / "fixtures" / "brand.json").read_text(encoding="utf-8"))
        self.store.put("binding", contract_tests.example("binding"))
        if seed_campaign:
            self.store.put("campaign", contract_tests.example("campaign"))
        plan = records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                           run_id=RUN, kind="page_plan", record_id=f"{RUN}:page-plan", revision=1, body=plan_body())
        self.store.put("page_plan", plan)
        self.quiz_id = f"{RUN}:quiz"
        if build:
            self.quiz_module.build(CLIENT, RUN, questions=copy.deepcopy(questions or QUESTIONS),
                                   brand=copy.deepcopy(self.brand_doc), title=title, intro=intro)
        self.look_calls = len(self.skill71.calls)

    # ---- reading stored things ---------------------------------------------------------------------------
    def quiz(self, revision=None):
        return self.store.get(CLIENT, "quiz", self.quiz_id, revision=revision)

    def page_revision(self, revision=None):
        return self.store.get(CLIENT, "page_revision", QUIZ_PAGE, revision=revision)

    def cards(self, kind=None, *, client_id=CLIENT, run_id=RUN):
        found = [event for event in self.store.events(client_id, run_id) if event["event_type"] == "card"]
        return [event for event in found if kind in (None, event.get("card_kind"))]

    def preview_file(self, key, revision=None, quiz_id=None):
        revision = self.quiz()["revision"] if revision is None else revision
        path = preview_file_path(quiz_id or self.quiz_id, key, revision)
        return self.host.fetch_file(CLIENT, RUN, path).decode("utf-8")

    # ---- commands ----------------------------------------------------------------------------------------
    def command(self, action, extra=None, *, revision=None, expected_revision=None, page=None, target_kind="quiz",
                command_id="command-1", request_key="request-1", origin=None, principal=None, client_id=CLIENT,
                run_id=RUN, source_channel="chat"):
        current = self.quiz()
        revision = current["revision"] if revision is None else revision
        page = self.quiz_id if page is None else page
        inputs = {"page": page, "revision": revision}
        inputs.update(extra or {})
        fields = dict(client_id=client_id, workspace_id=WORKSPACE, location_id=LOCATION, run_id=run_id,
                      command_id=command_id, request_key=request_key, source_channel=source_channel,
                      principal=copy.deepcopy(principal) if principal is not None else {"kind": "owner", "id": "owner-1"},
                      binding_id="binding-a", action=action, target={"kind": target_kind, "id": page},
                      expected_revision=revision if expected_revision is None else expected_revision,
                      inputs=inputs, approval_refs=[])
        if origin is not None:
            fields["origin"] = copy.deepcopy(origin)
        return records.new("command", **fields)

    def step_pages_command(self, **more):
        return self.command("quiz.step_pages", None, **more)

    def step_pages(self, **more):
        return self.quizview.handle(self.step_pages_command(**more))

    def change_command(self, block_id, offset, old_words, new_words, *, page=None, revision=None,
                       expected_revision=None, target_kind="quiz", **more):
        return self.command("quiz.change_text",
                            {"block_id": block_id, "offset": offset, "old_words": old_words, "new_words": new_words},
                            revision=revision, expected_revision=expected_revision, page=page,
                            target_kind=target_kind, **more)

    def step_command(self, action, block_id, *, page=None, revision=None, expected_revision=None, **more):
        return self.command(action, {"block_id": block_id}, revision=revision,
                            expected_revision=expected_revision, page=page, **more)

    # ---- reading a preview block map and a word's offset -------------------------------------------------
    def preview_map(self, block_map):
        """The stored preview HTML of a payload block map (page id `quiz_id:key`)."""
        key = block_map["page"].rsplit(":", 1)[1]
        return self.preview_file(key, block_map["revision"])

    def word_spot(self, payload, preview_index, old_words, *, kind=None, block_match=None):
        """(block_id, offset) of `old_words` inside one preview's block map and stored file.

        preview_index 0 is the frame; 1.. are the steps. `block_match` may pick a block by its slice.
        """
        previews = [payload["frame"]["block_map"]] + [step["block_map"] for step in payload["steps"]]
        mapping = previews[preview_index]
        html = self.preview_map(mapping)
        for block in mapping["blocks"]:
            if kind is not None and block["kind"] != kind:
                continue
            if kind is None and block["kind"] == "section":
                continue
            piece = html[block["start"]:block["end"]]
            if block_match is not None and block_match not in piece:
                continue
            at = html.find(old_words, block["start"], block["end"])
            if at >= 0:
                return block["block_id"], at
        raise AssertionError(f"{old_words!r} not found in preview {preview_index}")

    def block_spot(self, payload, preview_index, block_id):
        previews = [payload["frame"]["block_map"]] + [step["block_map"] for step in payload["steps"]]
        mapping = previews[preview_index]
        html = self.preview_map(mapping)
        block = next(item for item in mapping["blocks"] if item["block_id"] == block_id)
        return block, html[block["start"]:block["end"]]

    # ---- planting a corrupted saved draft for refusal tests -----------------------------------------------
    def plant_revision(self, change):
        current = self.quiz()
        body = copy.deepcopy(current["body"])
        change(body)
        record = records.new("stored_record", **{key: current[key] for key in records.SCOPE}, kind="quiz",
                             record_id=current["record_id"], revision=current["revision"] + 1, body=body)
        return self.store.put("quiz", record)

    def snapshot(self):
        return {
            "quiz_revision": self.quiz()["revision"],
            "quiz": copy.deepcopy(self.quiz()),
            "page_revision": copy.deepcopy(self.page_revision()),
            "cards": copy.deepcopy(self.cards()),
            "events": copy.deepcopy(self.store.events(CLIENT, RUN)),
            "notes": copy.deepcopy(self.store.find(CLIENT, "page_history")),
            "releases": copy.deepcopy(self.store.find(CLIENT, "release")),
        }


__all__ = ["CLIENT", "RUN", "WORKSPACE", "LOCATION", "QUIZ_PAGE", "INTRO", "QUESTIONS", "HERE", "ENGINE",
           "World", "QuietHost", "FakeSkill71", "Clock", "StoreStandIn", "OpenClawHostStandIn", "stand_ins",
           "records", "shape", "contract_tests", "rules", "preview_file_path", "QuizView"]
