"""One machine with the real engine (F60's composition) on the real store. Everything outside it is played by
the stand-ins the features' own tests use: Skill 71 (F22), Skill 6 (F25), Command Center's inbox (F53)."""
from __future__ import annotations

import copy
import importlib.util
import itertools
import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
ENGINE = TESTS.parent
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.adapters.approvals import cc_child  # noqa: E402
from ufa.campaign.commands.pending import run_pending  # noqa: E402
from ufa.campaign.composition import Engine  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.store import StoreConnector  # noqa: E402
from ufa.journeys.forms import marks, restrictions  # noqa: E402

CLIENT, RUN, WORKSPACE, LOCATION, BINDING = "client-a", "run-a", "workspace-a", "location-a", "binding-a"
SCOPE = {"client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION, "run_id": RUN}
OWNER = {"kind": "owner", "id": "owner-1"}
SENTENCE = "Three pages, different angles and audiences, two versions each."
PROFILE = """**QID:** company_name
**A:** Example Company
---
**QID:** ideal_customer
**A:** Solo founders — Stop being the whole company; People chasing contracts — Stop bidding and start winning; Creators — Turn your followers into revenue
---
"""
ANSWERS = {"offer_name": "The room where owners grow", "primary_action": "Register", "quality_outcome": "Attended",
           "terms": "Free to join.", "start_date": "2027-02-04", "brand_colour": "#112233"}
TAGS = {"solo-founders": "solo", "people-chasing-contracts": "contracts", "creators": "creators"}
SEO = {"title": "The room where owners grow", "description": "One evening for owners.", "keywords": ["evening class", "outline your book", "register"],
       "author": "Example Company"}


def neighbour(feature, name):
    """A stand-in from another feature's own test folder, under a name of its own."""
    key = f"f60_{feature}_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, TESTS / feature / f"{name}.py")
        sys.modules[key] = module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return sys.modules[key]


rig = neighbour("F22", "rig")
skill6 = neighbour("F25", "_fake_skill6")
inbox = neighbour("F53", "_world")
VERSION_B = rig.FIXTURE_HTML.replace("Outline your book in one evening.", "Outline your whole book tonight.")


class Machine(rig.ScriptedSkill71Host):
    """The OpenClaw box: each child process is answered by the stand-in of the program it would start."""

    def __init__(self, folder, clock, **more):
        super().__init__(folder, settings={"MISSION_CONTROL_URL": inbox.BASE, "MC_API_TOKEN": inbox.TOKEN},
                         skills={71: str(Path(folder) / "skill71"), 6: str(ENGINE.parent / "06-ghl-install-pages")}, **more)
        self.skill6 = skill6.FakeSkill6(page_ids=[f"page-{n}" for n in range(1, 9)])
        self.inbox, self.board = inbox.FakeCommandCenter(clock=clock), []

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        name = Path(argv[1]).name if len(argv) > 1 else ""
        if argv[-1] == "ufa-skill6":
            return self.skill6.child(argv, environment, folder, input_text, timeout_seconds)
        if name == "cc_child.py":
            return self._answer(0, json.dumps(cc_child.execute(input_text, environ=environment, request=self.inbox.request)))
        if name == "post_card.py":
            self.board.append(json.loads(input_text))
            return self._answer(0, json.dumps({"state": "posted", "card_id": f"card-{len(self.board)}"}))
        self.html = VERSION_B if name == "build_version_b.py" else rig.FIXTURE_HTML
        return super()._child(argv, environment, folder, input_text, timeout_seconds)


class NineMachine(Machine):
    """The same answers from a machine that has only claude-nine: one router for every role, and no view."""
    name, view, models = "claude-nine", "absent", stand_ins.ClaudeNineHostStandIn.models


class World(unittest.TestCase):
    machine = Machine
    maxDiff = None

    def setUp(self):
        self.new_box()

    def new_box(self, machine=None, binding=None, **given):
        folder = tempfile.TemporaryDirectory(prefix="ufa-f60-")
        self.addCleanup(folder.cleanup)
        self.now, self.numbers = stand_ins.Clock(), itertools.count(1)
        self.path, self.given, self.queued = str(Path(folder.name) / "store.db"), given, []
        self.host = (machine or self.machine)(folder.name, self.now)
        self.host.connect = lambda: StoreConnector().connect(self.path)
        self.restart()
        self.engine.access.add_binding(records.check("binding", {**contract_tests.example(
            "binding", domain="www.example.com", permitted_operations=sorted(tables.actions())), **(binding or {})}))
        self.host.keep_file(CLIENT, RUN, "profile/workforce-interview-answers.md", PROFILE.encode("utf-8"))
        self.host.keep_file(CLIENT, RUN, "image-map-upload/image-map.json", b'{"images": []}\n')
        self.host.keep_file(CLIENT, RUN, "font-action-plan/font-map.json", rig.FONT_MAP)  # what Skill 71's font stage leaves
        self.host.keep_file(CLIENT, RUN, "intake.json", rig.INTAKE)  # what the client chose at Skill 71's intake
        for page_key in ("solo", "contracts", "creators"):  # the approved words idea B0 needs (F22FU6)
            self.host.keep_file(CLIENT, RUN, f"page/{page_key}/version-b-changes.json",
                                b'{"form_headline": "Save your place."}\n')

    def restart(self):
        """The program ends and starts again: only the store and the workspace are left."""
        self.engine = Engine(self.host, now=self.now, **self.given)
        self.store, access = self.engine.store, self.engine.access
        proof = {"allowed": True, "last_proof_at": records.time_text(self.now()), "next_step": None}
        access._probe = lambda *_: {name: dict(proof) for name in tables.actions()}
        access._domain_reader = lambda *_: {"connected": "yes", "how_read": "Read from the funnel record for this location."}
        access._prereq_reader = lambda *_: []
        access._view_reader = lambda *_, **__: contract_tests.shape("run_view", app=False, open_path=None, pending_actions=copy.deepcopy(self.queued))
        return self.engine

    # ---- the doors ---------------------------------------------------------------------------------------------
    def command(self, action, inputs=None, *, target=None, door="chat", approval_refs=(), principal=OWNER, **changes):
        number, target = next(self.numbers), target or {"kind": "campaign", "id": RUN}
        kind = records.TARGET_RECORDS.get(target["kind"])
        known = self.store.get(CLIENT, kind, target["id"]) if kind else None
        return records.new("command", **{**SCOPE, "command_id": f"command-{number}", "request_key": f"request-{number}",
                                         "source_channel": {"chat": "chat", "claude-nine": "command_line"}.get(door, "command_center"),
                                         "principal": dict(principal), "binding_id": BINDING, "action": action, "target": target,
                                         "expected_revision": known["revision"] if known else 0, "inputs": inputs or {},
                                         "approval_refs": list(approval_refs), "origin": {"door": door}, **changes})

    def ask(self, action, inputs=None, *, state="done", **more):
        result = self.engine.dispatcher.submit(self.command(action, inputs, **more))
        self.assertEqual(state, result["state"], f"{action}: {result['message']} {result['recovery_action']}")
        return result

    def from_queue(self, *commands):
        """What the owner pressed in Command Center: held there, and run by the pending-commands script."""
        self.queued.extend(commands)
        return run_pending(self.engine.dispatcher, CLIENT, RUN)

    def approved(self, action, kind, target, inputs, *, door="chat", via="page", **more):
        """Ask for the owner's yes, the owner decides in Command Center or chat, and the action is sent with it."""
        thing = {**target, **({"revision": inputs["revision"]} if "revision" in inputs else {})}
        asked = self.ask("approval.ask", {"request": {
            "kind": kind, "action": action, "object": thing, "plan": f"Allow {action} for {target['id']}.", "audience": "Everyone who opens it",
            "amount": more.pop("amount", None), "expires_at": "2027-01-10T00:00:00Z", "undo": "It goes back as it was."}}, target=target, door=door)
        approval_id = asked["details"]["approval_id"]
        self.host.inbox.owner_decides(approval_id, via=via)
        return self.ask(action, inputs, target=target, door=door, approval_refs=[approval_id], **more)

    # ---- the way through the example --------------------------------------------------------------------------------
    def start(self, door="chat"):
        self.ask("campaign.start", {"goal": SENTENCE}, door=door)
        self.ask("offer.read_profile", door=door)
        for name, value in ANSWERS.items():
            after = self.ask("offer.answer", {"name": name, "value": value}, door=door)["details"]
        while after["next_question"]:
            after = self.ask("offer.answer", {"name": after["next_question"]["name"]}, door=door)["details"]
        self.assertTrue(after["confirmed"])

    def audiences(self, door="chat"):
        shown = self.ask("audiences.propose", {"request": SENTENCE}, door=door)["details"]["audiences"]
        return self.ask("audiences.decide", {"decisions": [
            {"tag": a["tag"], "decision": "keep"} if TAGS[a["tag"]] == a["tag"] else {"tag": a["tag"], "decision": "change", "new_tag": TAGS[a["tag"]]}
            for a in shown]}, door=door)["details"]["audiences"]

    def plan_pages(self, door="chat"):
        self.start(door)
        self.audiences(door)
        planned = self.ask("pages.plan", {"promise_id": "promise-1"}, door=door)
        self.look_at("main", door=door)
        return planned

    def look_at(self, page_key, version="A", *, door="chat"):
        return self.ask("page.check", {"page_key": page_key, "version": version, "revision": self.page(page_key, version)["revision"],
                                       "with_look": True, "look_only": False}, target=self.page_target(page_key, version), door=door)

    # ---- a stand-in sign-up, through F27's intake and F36's ledger -------------------------------------------------------------------
    def sign_up(self, page_key, version, contact, source, *, audience_tag="solo", at="2026-12-17T12:00:00Z"):
        """One web form submission for one page version, counted through F60's Counting."""
        copy = records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION, run_id=RUN,
                           kind="form_copy", record_id=f"{RUN}:{page_key}:{version}:copy", revision=1,
                           body={"page_key": page_key, "version": version, "form_id": f"form-{page_key}-{version}",
                                 "version_tag": marks.version_tag(page_key, version)})
        self.store.put("form_copy", copy)
        submission = {"client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION, "run_id": RUN,
                      "form_id": f"form-{page_key}-{version}", "source_record_id": source, "channel": restrictions.WEB_CHANNEL,
                      "state": "completed", "environment": "live", "page_key": page_key, "version": version,
                      "contact_id": contact, "audience_tag": audience_tag, "occurred_at": at}
        return self.engine.counting.sign_up(submission, entries=restrictions.entries(
            self.store.find(CLIENT, "form_copy", run_id=RUN)))

    # ---- what is in the store ------------------------------------------------------------------------------------------
    @staticmethod
    def page_target(page_key, version="A"):
        return {"kind": "page", "id": f"{RUN}:{page_key}:{version}"}

    def page(self, page_key, version="A", revision=None):
        return self.store.get(CLIENT, "page_revision", f"{RUN}:{page_key}:{version}", revision=revision)

    def campaign(self):
        return self.store.get(CLIENT, "campaign", RUN)

    def destination(self):
        return self.store.find(CLIENT, "destination", run_id=RUN)[0]

    def events(self, kind=None):
        return [e for e in self.store.events(CLIENT, RUN) if kind in (None, e["event_type"])]
