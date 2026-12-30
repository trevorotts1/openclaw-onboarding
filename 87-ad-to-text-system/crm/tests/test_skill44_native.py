"""Deferred checks for the managed Skill 44 schema. No network, credentials or CRM."""
import copy
import hashlib
import importlib.util
import json
import os
import re
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from crm import native
from crm.journal import InstallationBlocked, Journal, digest
from crm.skill44 import ASSIGNMENT, TRIGGER, Workflow, bind_reference, compile_draft, definition, render

SKILL44 = Path(__file__).resolve().parents[3] / "44-convert-and-flow-operator"
FIXTURE = SKILL44 / "tests" / "fixtures" / "advanced-canvas-guard-first.json"
STATE = tempfile.TemporaryDirectory()  # stands in for AD_TO_TEXT_CRM_STATE_DIR


class Provider:
    """One saved draft behind the two reads and the writes the driver uses.

    Like the real CRM, an automation made through the API has no status key until the screen or a status
    call sets one.
    """

    def __init__(self, templates, triggers):
        self.row = {"id": "saved", "locationId": "location", "companyId": "company", "type": "workflow",
                    "deleted": False, "version": 1, "name": "Synthetic workflow",
                    "parentId": "folder-id", "allowMultiple": False, "stopOnResponse": False,
                    "autoMarkAsRead": False, "workflowData": {"templates": templates}}
        self.triggers = triggers
        self.transport = SimpleNamespace(request=lambda *args: copy.deepcopy(self.triggers))
        self.on_put = None

    def get_workflow(self, _identifier):
        return SimpleNamespace(ok=True, data=copy.deepcopy(self.row))

    def create_workflow(self, name, parent_id):
        self.row.pop("status", None)
        self.row.update(name=name, parentId=parent_id, workflowData={"templates": []})
        self.triggers = []
        return SimpleNamespace(ok=True, data={"id": "saved"})

    def put_workflow(self, _identifier, body):
        self.row.pop("status", None)
        self.row["workflowData"] = {"templates": self.on_put}
        self.row["allowMultiple"] = body["allowMultiple"]
        return SimpleNamespace(ok=True)

    def create_trigger(self, body):
        self.triggers = [body]
        return SimpleNamespace(ok=True, data={"id": "trigger"})


def fixture_row():
    """The shared canvas fixture, its end steps naming this provider's workflow."""
    row = json.loads(FIXTURE.read_text())
    for step in row["workflowData"]["templates"]:
        if step["type"] == "remove_from_workflow":
            step["attributes"]["workflow_id"] = ["saved"]
    return row


def native_trigger(**changes):
    return {**render(TRIGGER, {"PREFIX": "TEST-"}), "workflow_id": "saved", "location_id": "location",
            "deleted": False, "masterType": "highlevel", "active": False, "schedule_config": {},
            "actions": [{"workflow_id": "saved", "type": "add_to_workflow"}], **changes}


def driver(provider, client=None, recorded=True):
    """recorded: this installation's create() left its record of the automation."""
    reader = Workflow.__new__(Workflow)
    reader.client = client or SimpleNamespace(
        _section={"workflowCapture": {"claimedBranch": "claimed"}}.__getitem__, check_location=lambda: None)
    reader.location = provider.row.get("locationId", "location")
    reader.company, reader.reference = "company", "reference"
    reader.client.state_root = Path(tempfile.mkdtemp(dir=STATE.name))
    if recorded:
        reader.remember("saved", provider.row.get("name"))
    reader.principal_binding, reader.op = None, provider
    reader.paths = SimpleNamespace(trigger_create=lambda _location: "/trigger", BASE_URL="",
                                   workflow_create=lambda _location: "/workflow")
    reader.locks = SimpleNamespace(WriteLock=lambda _location: nullcontext())
    return reader


def advanced(templates):
    """The Advanced Builder's eight-step save of a compiled six-step draft."""
    guard, condition, tag, assign, claimed_end, declined_end = copy.deepcopy(templates)
    condition.pop("branches")
    own = condition["attributes"]
    chosen = own["branches"][0]
    condition.update(nodeType="condition-node", next=[chosen["id"], "no"])
    carrier = {"type": "if_else", "parent": condition["id"], "parentKey": condition["id"]}
    yes = dict(carrier, id=chosen["id"], name=chosen["name"], nodeType="branch-yes", sibling=["no"],
               next=tag["id"], attributes={"branches": [], "conditionName": own["conditionName"], "if": False,
                                           "operator": own["operator"]})
    no = dict(carrier, id="no", name=own["noneBranchName"], nodeType="branch-no", sibling=[chosen["id"]],
              next=declined_end["id"], attributes={"else": True})
    tag["parentKey"], declined_end["parentKey"] = chosen["id"], "no"
    saved = [guard, condition, yes, tag, assign, claimed_end, no, declined_end]
    for item, order in zip(saved, (0, 1, 2, 4, 6, 7, 3, 5)):
        item["order"] = order
    return saved


def real_settings(templates):
    """Add the condition and carrier settings a real save holds and the trimmed fixture leaves out."""
    condition, yes, no = templates[1], templates[2], templates[6]
    condition["attributes"].update(conditionName="Condition", operator="and", noneBranchName="None")
    condition["attributes"]["branches"][0]["name"] = yes["name"] = "claimed"
    yes["attributes"].update(conditionName="Condition", operator="and")
    no["name"] = "None"


def exchange_carrier_roles(templates):
    """The yes path now ends in the decline step while the condition still names the old yes carrier."""
    yes, tag, no, declined = templates[2], templates[3], templates[6], templates[7]
    yes["nodeType"], no["nodeType"] = no["nodeType"], yes["nodeType"]
    yes["attributes"], no["attributes"] = no["attributes"], yes["attributes"]
    yes["next"], no["next"] = declined["id"], tag["id"]
    declined["parentKey"], tag["parentKey"] = yes["id"], no["id"]


@patch.dict(os.environ, {"AD_TO_TEXT_SKILL44_ROOT": str(SKILL44)})
class AdvancedCanvasReadbackTests(unittest.TestCase):
    """The shape HighLevel really saves; needs the Skill 44 version that ships the same fixture."""

    def saved_readback(self, change=None, client=None, **trigger):
        row = fixture_row()
        templates = row["workflowData"]["templates"]
        if change:
            change(templates)
        provider = Provider(templates, [native_trigger(**trigger)])
        return driver(provider, client).observed("saved"), templates

    def observe(self, change=None, **trigger):
        readback, templates = self.saved_readback(change, **trigger)
        return readback["definition"], templates

    def test_saved_canvas_reads_as_the_six_step_graph(self):
        graph, saved = self.observe()
        root = saved[0]["id"]
        self.assertEqual((len(graph["actions"]), len(graph["edges"]), graph["targetActionId"]), (6, 5, root))
        self.assertEqual(sorted(edge["branch"] for edge in graph["edges"] if "branch" in edge), ["claimed", "no"])
        ends = [row["type"] for row in graph["actions"] if row["type"] == "remove_from_workflow"]
        self.assertEqual(len(ends), 2)
        self.assertEqual(self.observe(targetActionId=root)[0], graph)

    def test_wrong_target_malformed_carrier_and_active_draft_block(self):
        cases = {
            "explicit target": dict(targetActionId="elsewhere"),
            "empty target": dict(targetActionId=None),
            "active draft": dict(active=True),
            "another workflow's trigger": dict(workflow_id="other"),
            "another location's trigger": dict(location_id="other"),
            "deleted trigger": dict(deleted=True),
            "missing sibling": dict(change=lambda t: t[2].pop("sibling")),
            "carrier condition": dict(change=lambda t: t[2]["attributes"].update(branches=[{"id": "hidden"}])),
            "execution order": dict(change=lambda t: (t[0].update(order=1), t[1].update(order=0))),
            "unknown key": dict(change=lambda t: t[3].update(surprise=True)),
        }
        for name, case in cases.items():
            with self.subTest(name), self.assertRaises(InstallationBlocked):
                self.observe(**case)

    def test_condition_must_name_exactly_the_yes_carrier(self):
        branches = lambda t: t[1]["attributes"]["branches"]
        cases = {
            "carriers exchange roles": exchange_carrier_roles,
            "names another step": lambda t: branches(t)[0].update(id=t[6]["id"]),
            "second branch": lambda t: branches(t).append({"id": t[6]["id"]}),
            "no branch": lambda t: branches(t).clear(),
            "branch is not a record": lambda t: t[1]["attributes"].update(branches=[t[2]["id"]]),
            "no condition settings": lambda t: t[1].update(attributes=None),
        }
        for name, change in cases.items():
            with self.subTest(name), self.assertRaises(InstallationBlocked):
                self.observe(change)

    def test_dropped_carrier_must_hold_exactly_what_the_builder_writes(self):
        self.observe(real_settings)
        yes, no = (lambda t: t[2]["attributes"]), (lambda t: t[6]["attributes"])
        cases = {
            "attributes swapped": lambda t: (t[2].update(attributes={"else": True}), t[6].update(
                attributes={"branches": [], "conditionName": "Condition", "if": False, "operator": "and"})),
            "conditions on the no carrier": lambda t: no(t).update(segments=[{"conditions": [{}]}]),
            "segments on the yes carrier": lambda t: yes(t).update(segments=[]),
            "if changed": lambda t: yes(t).update({"if": True}),
            "if retyped": lambda t: yes(t).update({"if": 0}),
            "if missing": lambda t: yes(t).pop("if"),
            "operator changed": lambda t: yes(t).update(operator="or"),
            "operator missing": lambda t: yes(t).pop("operator"),
            "condition name changed": lambda t: yes(t).update(conditionName="Other"),
            "condition name missing": lambda t: yes(t).pop("conditionName"),
            "else changed": lambda t: no(t).update({"else": False}),
            "else missing": lambda t: no(t).pop("else"),
            "carrier names swapped": lambda t: (t[2].update(name="None"), t[6].update(name="claimed")),
            "yes attributes null": lambda t: t[2].update(attributes=None),
            "no attributes null": lambda t: t[6].update(attributes=None),
            "attributes not a record": lambda t: t[6].update(attributes=["else"]),
            "empty branch map": lambda t: t[2].update(branches={}),
            "action kind": lambda t: t[6].update(workflowsActionType="INTERNAL"),
            "unknown key": lambda t: t[6].update(surprise=True),
            "go-to": lambda t: t[2].update(goto=True),
            "unknown node type on a kept step": lambda t: t[5].update(nodeType="goto"),
        }
        for name, change in cases.items():
            with self.subTest(name), self.assertRaises(InstallationBlocked):
                self.observe(lambda t: (real_settings(t), change(t)))

    def test_every_spelling_of_the_target_must_be_the_first_step(self):
        root = self.observe()[1][0]["id"]
        for trigger in (dict(target_action_id="elsewhere"), dict(target_action_id=None), dict(target_action_id=""),
                        dict(targetActionId=root, target_action_id="elsewhere")):
            with self.subTest(trigger), self.assertRaises(InstallationBlocked):
                self.observe(**trigger)

    def test_defaulted_target_is_marked_beside_an_identical_definition(self):
        absent, saved = self.saved_readback()
        root = saved[0]["id"]
        self.assertEqual(absent["entryTarget"], "default_root")
        for key in ("targetActionId", "target_action_id"):
            reported = self.saved_readback(**{key: root})[0]
            self.assertEqual(reported["entryTarget"], "reported")
            self.assertEqual(digest(reported["definition"]), digest(absent["definition"]))
        self.assertNotIn("entryTarget", absent["definition"])

    def test_bridge_receipt_carries_the_marker(self):
        from crm.managed import ManagedClient
        from crm.provider import workflow_digest
        row = fixture_row()
        provider = Provider(row["workflowData"]["templates"], [native_trigger()])
        graph = driver(provider).observed("saved")["definition"]
        bridge = ManagedClient.__new__(ManagedClient)
        bridge.routes, bridge._section = {"workflowDriver": "skill44-draft"}, {}.get
        provider.row["status"] = "draft"  # a Pause readback needs a status the CRM really set
        plan = {"locationId": "location", "campaignId": "campaign", "revision": 1}
        with patch("crm.skill44.Workflow", lambda _client: driver(provider)):
            receipt = bridge.observe("workflow-draft", plan,
                                     {"workflowId": "saved", "workflowDigest": workflow_digest(graph)}, "key")
        self.assertEqual((receipt["entryTarget"], receipt["definition"]), ("default_root", graph))

    def test_ambiguous_claim_branch_blocks(self):
        for capture in ({}, {"claimedBranch": "no"}, {"claimedBranch": ""}, {"claimedBranch": 1}):
            client = SimpleNamespace(_section={"workflowCapture": capture}.__getitem__, check_location=lambda: None)
            with self.subTest(capture), self.assertRaisesRegex(InstallationBlocked, "claim branch"):
                self.saved_readback(client=client)

    def test_external_target_is_optional_but_strict(self):
        steps = [{"id": "guard", "type": "custom_webhook", "order": 0, "next": "stop", "attributes": {}},
                 {"id": "stop", "type": "end", "order": 1, "parentKey": "guard"}]

        def read(**trigger):
            return driver(Provider(steps, [native_trigger(**trigger)])).observed("saved", external=True)

        for trigger, source in (({}, "default_root"), ({"targetActionId": "guard"}, "reported"),
                                ({"target_action_id": "guard"}, "reported")):
            readback = read(**trigger)
            self.assertEqual((readback["definition"]["targetActionId"], readback["entryTarget"]), ("guard", source))
        for key in ("targetActionId", "target_action_id"):
            for value in ("stop", None):
                with self.subTest(key=key, value=value), self.assertRaises(InstallationBlocked):
                    read(**{key: value})

    def test_wrapped_export_reply_is_not_read_as_a_workflow(self):
        # The reader asks for the bare GET; the includeTriggers wrapper must never pass as one.
        provider = Provider([], [native_trigger()])
        provider.row = {"workflowData": provider.row, "triggers": provider.triggers,
                        "permissionMeta": {}, "dependentAssets": {}}
        with self.assertRaisesRegex(InstallationBlocked, "identity or status"):
            driver(provider).observed("saved")

    def test_older_skill44_names_the_version_to_install(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "tools").mkdir()
            (Path(temp) / "tools" / "validate_graph.py").write_text("")
            with patch.dict(os.environ, {"AD_TO_TEXT_SKILL44_ROOT": temp}), \
                    self.assertRaisesRegex(InstallationBlocked, "matching Skill 44"):
                self.observe()


@patch.dict(os.environ, {"AD_TO_TEXT_SKILL44_ROOT": str(SKILL44)})
class AdvancedCanvasBuildTests(unittest.TestCase):
    """The real create() path: step save, unfinished-draft check and final digest."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location("claim_fixture", Path(__file__).with_name("test_production.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        f = module.ClaimGraphTests()
        f.setUp()
        f.plan["name"] = "Synthetic workflow"
        f.capture.update(guardBinding=f.guard, driver="skill44-draft", trigger=TRIGGER)
        f.capture["nodes"]["assignment"] = ASSIGNMENT
        f.capture["nodes"]["eligible"]["type"] = "if_else"
        f.capture["nodes"]["eligible"]["attributes"].update(
            branches=[{"id": "yes", "name": "claimed"}], conditionName="Condition", operator="and",
            noneBranchName="None")
        sections = {"skill44": {"workflowFolderId": "folder-id", "reference": {"version": 1}},
                    "workflowCapture": f.capture}
        client = SimpleNamespace(scope=f.guard["scope"], _section=sections.__getitem__,
                                 check_location=lambda: None, workflow_capture=lambda *_: f.capture,
                                 check_workflow_graph=lambda *_, **__: None)
        bindings = dict(f.bindings, workflowApi="managed")
        self.draft = compile_draft(client, f.plan, bindings)
        self.plan, self.bindings, self.client = f.plan, bindings, client

    def create(self, provider, temp, fresh=False, recorded=True):
        intent = {"draft": self.draft}
        reader = driver(provider, self.client, recorded=recorded and not fresh)
        reader.location = self.plan["locationId"]
        reader.degrade = SimpleNamespace(is_write_disabled=lambda: False)
        reader.gate = SimpleNamespace(check_write=lambda *_, **__: None, SafetyRefused=RuntimeError)
        provider.snapshots = []
        reader.snapshots = SimpleNamespace(capture_payload=lambda *args: provider.snapshots.append(args[2]))
        reader.contract = SimpleNamespace(save_steps_body=lambda name, templates, version: {
                                              "workflowData": {"templates": templates}},
                                          trigger_link_body=lambda tr, root: native_trigger(
                                              conditions=tr["conditions"], location_id=reader.location))
        entry = {"fingerprint": digest(intent), "id": "saved", "state": "intent"}
        journal = Journal(Path(temp) / "journal.json",
                          {"scope": {}, "operations": {} if fresh else {"workflow": entry}})
        listed = [{"id": "saved", "name": self.draft["name"]}]
        inventory = lambda *_: [] if fresh and "workflow" not in journal.state["operations"] else listed
        env = {"CAF_DATA_DIR": temp, "CAF_WRITE_ACTION": "workflow-create", "CAF_OBJECT_KEY": self.draft["name"],
               "CAF_PLAN_SHA256": digest(intent), "CAF_DRY_RUN": "", "AD_TO_TEXT_SKILL44_ROOT": str(SKILL44)}
        with patch.dict(os.environ, env), \
                patch("crm.skill44.operator_input", return_value={"intent": intent}), \
                patch("crm.skill44.require_fence"), patch("crm.principal_binding.check_environment"), \
                patch("crm.workflow_inventory.bounded_inventory", inventory), \
                patch("crm.approval.draft_settings"), patch("crm.approval.request_draft", return_value="ok"), \
                patch("crm.approval.live_reader", return_value=nullcontext()), \
                patch("crm.skill44.read_reference", return_value={"version": 1}):
            return reader.create(self.plan, self.bindings, journal)

    def saved(self, templates, triggers):
        provider = Provider(templates, [dict(row, location_id=self.plan["locationId"]) for row in triggers])
        provider.row["locationId"] = self.plan["locationId"]
        provider.row["allowMultiple"] = self.draft["allowMultiple"]
        return provider

    def test_complete_eight_step_save_is_accepted_without_another_write(self):
        provider = self.saved(advanced(self.draft["templates"]),
                              [native_trigger(conditions=self.draft["trigger"]["conditions"])])
        provider.put_workflow = provider.create_trigger = None
        wanted = dict(definition(self.draft["templates"], self.draft["trigger"], self.draft["allowMultiple"]),
                      name=self.draft["name"], folderId="folder-id",
                      targetActionId=self.draft["templates"][0]["id"])
        with tempfile.TemporaryDirectory() as temp:
            result = self.create(provider, temp)
        self.assertEqual((result["workflowDigest"], result["entryTarget"]), (digest(wanted), "default_root"))

    def test_step_save_that_returns_eight_steps_links_the_trigger(self):
        provider = self.saved([], [])
        provider.on_put = advanced(self.draft["templates"])
        with tempfile.TemporaryDirectory() as temp:
            self.create(provider, temp)
        self.assertEqual(len(provider.triggers), 1)

    def test_seven_steps_and_changed_step_still_block(self):
        trigger = [native_trigger(conditions=self.draft["trigger"]["conditions"])]
        seven = advanced(self.draft["templates"])
        del seven[4]
        changed = advanced(self.draft["templates"])
        changed[3]["attributes"] = {"tags": ["other"]}
        crossed = advanced(self.draft["templates"])     # the yes branch now leads to the decline end
        yes, tag, no, declined = crossed[2], crossed[3], crossed[6], crossed[7]
        yes["next"], no["next"] = declined["id"], tag["id"]
        declined["parentKey"], tag["parentKey"] = yes["id"], no["id"]
        for templates in (seven, changed, crossed):
            with tempfile.TemporaryDirectory() as temp, self.assertRaises(InstallationBlocked):
                self.create(self.saved(templates, trigger), temp)
        provider = self.saved([], [])
        provider.on_put = changed
        with tempfile.TemporaryDirectory() as temp, self.assertRaisesRegex(InstallationBlocked, "trigger withheld"):
            self.create(provider, temp)
        self.assertEqual(provider.triggers, [])

    def test_stock_six_step_save_is_unchanged(self):
        provider = self.saved([], [])
        provider.on_put = copy.deepcopy(self.draft["templates"])
        # A stock save never loads the Skill 44 canvas reader.
        with tempfile.TemporaryDirectory() as temp, \
                patch("crm.skill44.spec_from_file_location", side_effect=AssertionError("canvas reader loaded")):
            self.create(provider, temp)
        self.assertEqual(len(provider.triggers), 1)


class StrictProvider(Provider):
    """Refuses a save as HighLevel does: a step's parentKey step must list that step in "next"."""

    def __init__(self, *args, change=None):
        super().__init__(*args)
        self.change, self.refused = change, None

    def put_workflow(self, _identifier, body):
        steps = copy.deepcopy(body["workflowData"]["templates"])
        by_id = {step["id"]: step for step in steps}
        for step in steps:
            parent = step.get("parentKey")
            after = by_id[parent].get("next") if parent else None
            if parent and step["id"] not in (after if isinstance(after, list) else [after]):
                self.refused = ('Workflow structure is invalid: parentKey points to "%s" ("undefined") but that '
                                "node's next does not contain \"%s\"" % (parent, step["id"]))
                return SimpleNamespace(ok=False)
        if self.change:
            self.change(steps)
        self.row["workflowData"] = {"templates": steps}
        self.row["allowMultiple"] = body["allowMultiple"]
        return SimpleNamespace(ok=True)


@patch.dict(os.environ, {"AD_TO_TEXT_SKILL44_ROOT": str(SKILL44)})
class StoredFormSaveTests(unittest.TestCase):
    """The step save sends the eight stored steps, for every campaign goal."""

    create = AdvancedCanvasBuildTests.create

    def compiled(self, goal, base=None):
        from crm.tests.test_templates import PLAN, compile_sample, templates
        self.plan = dict(base or PLAN, goal=goal)
        self.draft = compile_sample(self.plan)
        capture = templates.workflow(self.plan)
        self.bindings = {"agentId": "agent", "workflowApi": "managed", "workflowDriver": "skill44-draft"}
        sections = {"workflowCapture": capture, "skill44": {"reference": {"version": 1}}}
        self.client = SimpleNamespace(scope=None, _section=sections.__getitem__, check_location=lambda: None)

    def empty(self, change=None):
        provider = StrictProvider([], [], change=change)
        provider.row.update(locationId=self.plan["locationId"], allowMultiple=self.draft["allowMultiple"],
                            name=self.draft["name"], parentId=self.draft["folderId"])
        return provider

    def run_create(self, provider):
        with tempfile.TemporaryDirectory() as temp:
            return self.create(provider, temp)

    def test_the_fake_crm_refuses_the_six_step_body(self):
        self.compiled("book")
        provider = self.empty()
        body = {"workflowData": {"templates": self.draft["templates"]}, "allowMultiple": False}
        self.assertFalse(provider.put_workflow("saved", body).ok)
        self.assertRegex(provider.refused, "parentKey points to .* that node's next does not contain")

    def test_every_goal_saves_the_stored_form_and_reads_back_as_the_approved_graph(self):
        from crm.plan import GOALS
        for goal in GOALS:
            with self.subTest(goal=goal):
                self.compiled(goal)
                approved = copy.deepcopy(self.draft["templates"])
                provider = self.empty()
                result = self.run_create(provider)
                self.assertIsNone(provider.refused)
                self.assertEqual(self.draft["templates"], approved)  # the compared form is untouched
                wanted = dict(definition(approved, self.draft["trigger"], self.draft["allowMultiple"]),
                              name=self.draft["name"], folderId=self.draft["folderId"],
                              targetActionId=approved[0]["id"])
                self.assertEqual(result["workflowDigest"], digest(wanted))
                self.assertEqual(len(provider.row["workflowData"]["templates"]), 8)

    def test_after_create_each_end_step_names_the_new_workflow(self):
        self.compiled("book")
        provider = self.empty()
        self.run_create(provider)
        ends = [step["attributes"]["workflow_id"] for step in provider.row["workflowData"]["templates"]
                if step["type"] == "remove_from_workflow"]
        self.assertEqual(ends, [["saved"], ["saved"]])

    def test_a_read_back_naming_another_workflow_is_refused(self):
        self.compiled("book")
        for named in (["other"], ["saved", "other"], [], ["$ATS.THIS_WORKFLOW"], "saved", None):
            def change(steps):
                end = next(step for step in steps if step["type"] == "remove_from_workflow")
                end["attributes"]["workflow_id"] = named
            provider = self.empty(change=change)
            with self.subTest(named=named):
                with self.assertRaisesRegex(InstallationBlocked, "this workflow only"):
                    self.run_create(provider)
                self.assertEqual(provider.triggers, [])  # trigger withheld
                provider.triggers = [native_trigger(conditions=self.draft["trigger"]["conditions"],
                                                    location_id=self.plan["locationId"])]
                reader = driver(provider, self.client)
                reader.location = self.plan["locationId"]
                with self.assertRaisesRegex(InstallationBlocked, "this workflow only"):
                    reader.observed("saved")

    def test_stored_form_matches_the_saved_shape(self):
        self.compiled("book")
        guard, condition, tag, bot, claimed_end, declined_end = self.draft["templates"]
        provider = self.empty()
        self.run_create(provider)
        saved = provider.row["workflowData"]["templates"]
        root, cond, yes, tagged, assigned, done, no, declined = saved
        self.assertEqual([step["order"] for step in saved], [0, 1, 2, 4, 6, 7, 3, 5])
        self.assertNotIn("parentKey", root)
        self.assertEqual(cond["next"], [yes["id"], no["id"]])
        self.assertNotIn("branches", cond)
        self.assertEqual((cond["nodeType"], cond["parentKey"]), ("condition-node", guard["id"]))
        for arm, kind, other, first in ((yes, "branch-yes", no, tag), (no, "branch-no", yes, declined_end)):
            self.assertEqual((arm["type"], arm["nodeType"], arm["parentKey"], arm["parent"], arm["sibling"],
                              arm["next"]), ("if_else", kind, cond["id"], cond["id"], [other["id"]], first["id"]))
        self.assertEqual(yes["id"], condition["attributes"]["branches"][0]["id"])
        self.assertEqual(no["attributes"], {"else": True})
        self.assertEqual([(step["parent"], step["parentKey"]) for step in (tagged, assigned, done, declined)],
                         [(yes["id"], yes["id"]), (yes["id"], tag["id"]), (yes["id"], bot["id"]),
                          (no["id"], no["id"])])
        self.assertFalse(any("next" in step for step in (done, declined)))

    def test_every_stored_step_is_named_and_a_template_name_wins(self):
        from crm.skill44 import stored_steps
        self.compiled("book")
        steps = self.draft["templates"]
        names = [step["name"] for step in stored_steps(steps)]
        self.assertEqual(names, ["Guard webhook", "Condition", "claimed", "Add Tag",
                                 "Update conversation AI bot and status", "Remove from Workflow", "None",
                                 "Remove from Workflow"])
        self.assertEqual(names, [step["name"] for step in stored_steps(copy.deepcopy(steps))])
        self.assertFalse(any("name" in step for step in steps))  # the approved form is untouched
        own = copy.deepcopy(steps)
        own[2]["name"] = "Priority tag"
        self.assertEqual(stored_steps(own)[3]["name"], "Priority tag")
        self.assertEqual(stored_steps([{"id": "a", "type": "wait_reply", "attributes": {}}])[0]["name"],
                         "Wait reply")

    def test_a_name_changed_in_the_crm_is_treated_as_before(self):
        def step_renamed(steps):    # the reader never compared an ordinary step's name
            steps[3]["name"] = "Renamed by hand"

        def branch_renamed(steps):  # it always held the two branch steps to the condition
            steps[2]["name"] = "Renamed by hand"

        self.compiled("guide")
        provider = self.empty(step_renamed)
        self.run_create(provider)
        self.assertEqual(len(provider.triggers), 1)
        self.compiled("guide")
        provider = self.empty(branch_renamed)
        with self.assertRaisesRegex(InstallationBlocked, "changed native branch carrier"):
            self.run_create(provider)
        self.assertEqual(provider.triggers, [])

    def test_guard_fields_differ_from_the_stored_save_only_where_listed(self):
        # Field names of the guard step as HighLevel stores it in a screen-built draft; no values.
        stored = {"authorization", "body", "event", "headers", "method", "parameters", "saveResponse", "url",
                  "webhookResponse"}
        self.compiled("book")
        provider = self.empty()
        self.run_create(provider)
        sent = provider.row["workflowData"]["templates"][0]["attributes"]
        # "connection" names the managed connection and is required while no credential is pinned.
        self.assertEqual((set(sent) - stored, stored - set(sent)), ({"connection"}, set()))
        self.assertEqual(json.loads(sent["body"]["rawData"])["revision"], 2)  # a number there too
        # The stored sample also names a picked contact (selectedContact); the product ships no contact.
        self.assertEqual(set(sent["webhookResponse"]),
                         {"data", "status", "headers", "isSampleRequested", "loading", "recordType"})
        self.assertEqual(set(sent["webhookResponse"]["data"]), {"decision", "campaignId", "revision"})

    def test_the_external_two_steps_stay_guard_then_end(self):
        from crm.skill44 import normalize_external_templates, stored_steps
        saved = stored_steps([{"id": "guard", "type": "custom_webhook", "attributes": {}, "order": 0,
                               "parentKey": None, "next": "end"},
                              {"id": "end", "type": "end", "attributes": {}, "order": 1, "parentKey": "guard"}])
        self.assertEqual([step["order"] for step in normalize_external_templates(saved)], [0, 1])
        self.assertNotIn("parentKey", saved[0])

    def test_a_sample_revision_kept_as_a_number_is_still_the_approved_one(self):
        from crm.managed import ManagedClient
        from crm.provider import workflow_digest
        from crm.tests.test_templates import EXTERNAL, PLAN
        self.assertEqual(PLAN["revision"], 2)

        def sample(steps):
            return steps[0]["attributes"]["webhookResponse"]["data"]

        def rechecks(provider, approved):
            """The observe and handoff compares of the managed client."""
            client = ManagedClient.__new__(ManagedClient)
            client._section, client.scope, client.location = self.client._section, None, self.plan["locationId"]
            client.routes = {"workflowDriver": "skill44-draft", "workflowApi": "managed"}
            reader = driver(provider, client)
            reader.location = self.plan["locationId"]
            bindings = {"workflowId": "saved", "workflowApi": "managed", "workflowFolderId": self.draft["folderId"],
                        "workflowDigest": approved}
            provider.row["status"] = "draft"
            with patch("crm.skill44.Workflow", lambda _client: reader), \
                    patch.object(ManagedClient, "check_workflow_graph", return_value=({}, {})):
                for name in ("workflow-draft", "workflow-handoff"):
                    client.observe(name, self.plan, bindings, "key")

        for base in (PLAN, EXTERNAL):
            for value, accepted in ((2, True), ("2", True), (3, False), ("3", False), (2.0, False), ("02", False)):
                with self.subTest(external=base is EXTERNAL, value=value):
                    self.compiled("guide", base)
                    wanted = dict(definition(self.draft["templates"], self.draft["trigger"],
                                             self.draft["allowMultiple"]),
                                  name=self.draft["name"], folderId=self.draft["folderId"],
                                  targetActionId=self.draft["templates"][0]["id"])
                    self.assertEqual(sample(self.draft["templates"])["revision"], "2")
                    # The step save itself reads back with this value (create).
                    provider = self.empty(change=lambda steps: sample(steps).update(revision=value))
                    if accepted:
                        self.assertEqual(self.run_create(provider)["workflowDigest"], digest(wanted))
                        self.assertIs(sample(provider.row["workflowData"]["templates"])["revision"], value)
                    else:
                        with self.assertRaisesRegex(InstallationBlocked, "trigger withheld"):
                            self.run_create(provider)
                        self.assertEqual(provider.triggers, [])
                    # A person saves the step on screen later: resume and every re-read.
                    provider = self.empty()
                    self.run_create(provider)
                    sample(provider.row["workflowData"]["templates"])["revision"] = value
                    provider.put_workflow = provider.create_trigger = None
                    if accepted:
                        self.assertEqual(self.run_create(provider)["workflowDigest"], digest(wanted))
                        rechecks(provider, workflow_digest(wanted))
                    else:
                        with self.assertRaisesRegex(InstallationBlocked, "differ from the approved graph"):
                            self.run_create(provider)
                        with self.assertRaisesRegex(InstallationBlocked, "could not reconcile|differs from"):
                            rechecks(provider, workflow_digest(wanted))

    def test_a_changed_branch_is_still_caught(self):
        def swapped(steps):
            yes, no, declined, tag = steps[2], steps[6], steps[7], steps[3]
            yes["next"], no["next"] = declined["id"], tag["id"]
            declined["parentKey"], tag["parentKey"] = yes["id"], no["id"]

        def renamed(steps):
            steps[1]["attributes"]["branches"][0]["segments"] = []

        for change in (swapped, renamed):
            with self.subTest(change=change.__name__):
                self.compiled("guide")
                provider = self.empty(change)
                with self.assertRaisesRegex(InstallationBlocked, "trigger withheld"):
                    self.run_create(provider)
                self.assertEqual(provider.triggers, [])


@patch.dict(os.environ, {"AD_TO_TEXT_SKILL44_ROOT": str(SKILL44)})
class ScreenBoundCredentialTests(unittest.TestCase):
    """The operator binds the approved credential in the screen; every later digest check still passes."""

    create, saved = AdvancedCanvasBuildTests.create, AdvancedCanvasBuildTests.saved

    def setUp(self):
        from crm.tests.test_guard_credential import TOKEN, compile_screen, screen_fixture
        f = screen_fixture()
        self.client, self.bindings, self.draft = compile_screen(f)
        self.plan, self.token = f.plan, TOKEN
        self.wanted = dict(definition(self.draft["templates"], self.draft["trigger"], self.draft["allowMultiple"]),
                           name=self.draft["name"], folderId="folder-id",
                           targetActionId=self.draft["templates"][0]["id"])

    def bound(self, token=None):
        templates = advanced(self.draft["templates"])
        templates[0]["attributes"]["authorization"] = {"type": "BEARER_TOKEN",
                                                       "data": {"token": token or self.token}}
        return templates

    def linked(self, templates, **changes):
        return self.saved(templates, [native_trigger(conditions=self.draft["trigger"]["conditions"], **changes)])

    def test_create_recheck_and_resume_accept_the_pinned_binding(self):
        for provider in (self.linked(self.bound()), self.saved(self.bound(), [])):
            with tempfile.TemporaryDirectory() as temp:
                self.assertEqual(self.create(provider, temp)["workflowDigest"], digest(self.wanted))
            self.assertEqual(len(provider.triggers), 1)
            self.assertEqual(provider.row["workflowData"]["templates"], self.bound())  # never written back
            self.assertNotIn(self.token, json.dumps(provider.snapshots))

    def test_create_refuses_another_credential(self):
        provider = self.linked(self.bound("another-invented-id"))
        with tempfile.TemporaryDirectory() as temp, self.assertRaises(InstallationBlocked):
            self.create(provider, temp)

    def managed(self, provider):
        from crm.managed import ManagedClient
        client = ManagedClient.__new__(ManagedClient)
        client.profile = {name: self.client._section(name) for name in ("workflowCapture", "guard")}
        client.scope, client.location = self.client.scope, self.plan["locationId"]
        client.routes = {"workflowDriver": "skill44-draft", "workflowApi": "managed"}
        reader = driver(provider, client)
        reader.location = self.plan["locationId"]
        return client, patch("crm.skill44.Workflow", lambda _client: reader)

    def test_handoff_and_publish_rechecks_accept_only_the_pinned_binding(self):
        from crm.managed import ManagedClient
        bindings = {"workflowId": "saved", "workflowApi": "managed", "workflowFolderId": "folder-id",
                    "workflowDigest": digest(self.wanted)}
        for token, accepted in ((self.token, True), ("another-invented-id", False)):
            provider = self.linked(self.bound(token))
            client, reader = self.managed(provider)
            with reader, patch.object(ManagedClient, "check_workflow_graph", return_value=({}, {})):
                if accepted:
                    client._workflow_handoff(self.plan, bindings, "key")
                else:
                    with self.assertRaises(InstallationBlocked):
                        client._workflow_handoff(self.plan, bindings, "key")
            provider = self.linked(self.bound(token), active=True)
            provider.row["status"] = "published"
            client, reader = self.managed(provider)
            with reader:
                if accepted:
                    client.observe("workflow-published", self.plan, bindings, "key")
                else:
                    with self.assertRaises(InstallationBlocked):
                        client.observe("workflow-published", self.plan, bindings, "key")

    def test_official_api_publish_recheck(self):
        import crm
        graph = definition(self.draft["templates"], self.draft["trigger"], self.draft["allowMultiple"])
        approved = crm.workflow_digest(graph)
        graph["actions"][0]["attributes"]["authorization"] = {"type": "BEARER_TOKEN", "data": {"token": self.token}}
        api = SimpleNamespace(workflow_definition=lambda _: {"definition": graph, "status": "published"})
        bridge = SimpleNamespace(routes={"workflowApi": "v3"}, _section=self.client._section)
        state = SimpleNamespace(apply=lambda op, data, mutate, observe, keys, wid: observe(wid, "key"))
        bindings = {"workflowId": "saved", "workflowDigest": approved}

        def publish():
            return crm._set_workflow(state, api, bridge, self.plan, bindings, True, "v3")

        self.assertEqual(publish()["status"], "published")
        graph["actions"][0]["attributes"]["authorization"]["data"]["token"] = "another-invented-id"
        with self.assertRaises(InstallationBlocked):
            publish()

    def six(self, authorization="missing"):
        templates = json.loads(json.dumps(self.draft["templates"]))
        templates[0]["attributes"].pop("authorization", None)
        if authorization != "missing":
            templates[0]["attributes"]["authorization"] = authorization
        return templates

    def held(self, token=None):
        return {"type": "BEARER_TOKEN", "data": {"token": token or self.token}}

    def test_publish_gate_refuses_every_shape_without_the_approved_credential(self):
        from crm.routes import require_bound_guard
        guard = lambda: self.client._section("guard")
        require_bound_guard(lambda: self.six(self.held()), guard)
        for steps in (self.six(), self.six(None), self.six({"type": "NONE", "data": None}),
                      self.six({"type": "NONE", "data": {}}), self.six({"type": "BEARER_TOKEN"}),
                      self.six(self.held("another-invented-id")), self.six(self.held())[:5], None):
            with self.assertRaisesRegex(InstallationBlocked, "Nothing was published"):
                require_bound_guard(lambda: steps, guard)

        def unreadable():
            raise InstallationBlocked("read failed")

        with self.assertRaisesRegex(InstallationBlocked, "Nothing was published"):
            require_bound_guard(unreadable, guard)

    def test_managed_publish_writes_only_with_the_credential_bound(self):
        from crm.managed import ManagedClient
        plan = dict(self.plan, publish=True)
        bindings = {"workflowId": "saved", "workflowFolderId": "folder-id"}
        for driver_name in ("skill44-draft", None):
            for token, accepted in ((None, False), (self.token, True), ("another-invented-id", False)):
                saved = advanced(self.draft["templates"]) if token is None else self.bound(token)
                client, reader = self.managed(self.linked(saved))
                client.routes["workflowDriver"] = driver_name
                actions = self.six() if token is None else self.six(self.held(token))
                writes = []
                # With no screen record, a Skill 44 unpublish is the CRM's status call.
                client.api = SimpleNamespace(workflow_status=lambda _id, status: writes.append("workflow-" + status))

                def run(_client, name, _plan, _bindings, *, mutate=False):
                    if mutate:
                        writes.append(name)
                    return {"definition": {"actions": actions}}

                with self.subTest(driver=driver_name, token=token), reader, patch("crm.managed.run_capture", run), \
                        patch.object(ManagedClient, "observe", return_value={"id": "saved"}):
                    if accepted:
                        client.mutate("workflow-published", plan, bindings, "key")
                    else:
                        with self.assertRaisesRegex(InstallationBlocked, "Nothing was published"):
                            client.mutate("workflow-published", plan, bindings, "key")
                    self.assertEqual(writes, ["workflow-published"] if accepted else [])
                    client.mutate("workflow-draft", plan, bindings, "key")  # pause is never gated
                    self.assertEqual(writes[-1], "workflow-draft")

    def test_refusal_after_arming_stays_unpublished_and_a_rerun_publishes(self):
        import crm
        from crm.journal import Journal
        graph = definition(json.loads(json.dumps(self.draft["templates"])), self.draft["trigger"],
                           self.draft["allowMultiple"])
        unbound = dict(graph["actions"][0]["attributes"]["authorization"])
        bindings = {"workflowId": "saved", "workflowDigest": crm.workflow_digest(graph)}
        remote = {"status": "draft", "writes": []}

        def change(_identifier, status):
            remote["status"] = status
            remote["writes"].append(status)
            return {"status": status, "workflowId": "saved"}

        api = SimpleNamespace(workflow_definition=lambda _: {"definition": graph, "status": remote["status"]},
                              workflow_status=change)
        bridge = SimpleNamespace(routes={"workflowApi": "v3"}, _section=self.client._section)
        with tempfile.TemporaryDirectory() as temp:
            journal = Journal(Path(temp) / "journal.json", {"scope": {}, "operations": {
                "agent-arm": {"state": "observed"}}})

            def publish(active=True):
                return crm._set_workflow(journal, api, bridge, self.plan, bindings, active, "v3")

            with self.assertRaisesRegex(InstallationBlocked, "Nothing was published"):
                publish()
            self.assertEqual((remote["writes"], remote["status"]), ([], "draft"))
            self.assertNotIn("workflow-published", journal.state["operations"])
            graph["actions"][0]["attributes"]["authorization"] = self.held()
            self.assertEqual(publish()["status"], "published")
            graph["actions"][0]["attributes"]["authorization"] = unbound
            self.assertEqual(publish(False)["status"], "draft")  # pause needs no credential
            journal.state["operations"].clear()
            remote["status"] = "published"
            crm._set_workflow(journal, api, bridge, self.plan, bindings, False, "v3", prior=True)  # rollback
            self.assertEqual(remote["writes"], ["published", "draft", "draft"])

    def test_a_workflow_published_by_hand_needs_the_credential_too(self):
        import crm
        from crm.managed import ManagedClient
        bindings = {"workflowId": "saved", "workflowApi": "managed", "workflowFolderId": "folder-id",
                    "workflowDigest": digest(self.wanted)}
        for token, accepted in ((None, False), (self.token, True)):
            saved = advanced(self.draft["templates"]) if token is None else self.bound(token)
            provider = self.linked(saved, active=True)
            provider.row["status"] = "published"
            client, reader = self.managed(provider)
            with self.subTest(token=token), reader, patch.object(ManagedClient, "check_workflow_graph",
                                                                  return_value=({}, {})):
                for name in ("workflow-published", "workflow-handoff"):
                    if accepted:
                        client.observe(name, self.plan, bindings, "key")
                    else:
                        with self.assertRaisesRegex(InstallationBlocked, "Nothing was published"):
                            client.observe(name, self.plan, bindings, "key")
                client.observe("workflow-draft", self.plan, bindings, "key")  # pause readback is never gated
        client, reader = self.managed(self.linked(advanced(self.draft["templates"])))
        with reader, patch.object(ManagedClient, "check_workflow_graph", return_value=({}, {})):
            client.observe("workflow-handoff", self.plan, bindings, "key")  # an unbound draft may be handed off

        graph = definition(json.loads(json.dumps(self.draft["templates"])), self.draft["trigger"],
                           self.draft["allowMultiple"])
        writes = []
        api = SimpleNamespace(workflow_definition=lambda _: {"definition": graph, "status": "published"},
                              workflow_status=lambda *a: writes.append(a))
        bridge = SimpleNamespace(routes={"workflowApi": "v3"}, _section=self.client._section)
        state = SimpleNamespace(apply=lambda op, data, mutate, observe, keys, wid: observe(wid, "key"))
        v3 = {"workflowId": "saved", "workflowDigest": crm.workflow_digest(graph)}
        with self.assertRaisesRegex(InstallationBlocked, "Nothing was published"):
            crm._set_workflow(state, api, bridge, self.plan, v3, True, "v3")
        self.assertEqual(writes, [])

    def test_captured_create_journal_never_holds_the_saved_credential(self):
        import crm
        from crm.journal import Journal
        from crm.managed import ManagedClient
        client = ManagedClient.__new__(ManagedClient)
        client.profile = {"guard": self.client._section("guard"), "nativeOperations": {"workflow-create": {}}}
        client.scope, client.routes, client.location = self.client.scope, {}, self.plan["locationId"]
        unbound = definition(self.draft["templates"], self.draft["trigger"], self.draft["allowMultiple"])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "journal.json"
            journal = Journal(path, {"scope": {}, "operations": {}})
            # create, resume, refusal on resume
            for token, accepted in ((self.token, True), (self.token, True), ("another-invented-id", False)):
                seen = definition(self.six(self.held(token)), self.draft["trigger"], self.draft["allowMultiple"])
                observed = {"id": "saved", "workflowFolderId": "folder", "definition": seen, "status": "draft"}
                run = lambda *a, mutate=False: None if mutate or not journal.state["operations"] else observed
                with patch("crm.captured.run_capture", run):
                    if accepted:
                        result = client.ensure_guarded_workflow(self.plan, {}, journal)
                        self.assertEqual(result["workflowDigest"], crm.workflow_digest(unbound))
                        self.assertNotIn(token, json.dumps(result))
                    else:
                        with self.assertRaises(InstallationBlocked) as refused:
                            client.ensure_guarded_workflow(self.plan, {}, journal)
                        self.assertNotIn(token, str(refused.exception))
                self.assertNotIn(token, path.read_text())

    def test_a_malformed_credential_pin_refuses(self):
        from crm.routes import required_guard_bindings
        for pin in ("zz", "A" * 64, " " + "a" * 64, "a" * 63, 5, ["a" * 64], ""):
            with self.subTest(pin=pin), self.assertRaises(InstallationBlocked):
                required_guard_bindings({"credentialSha256": pin})
        self.assertIn("CONNECTION_REF", required_guard_bindings({}))
        self.assertNotIn("CONNECTION_REF", required_guard_bindings({"credentialSha256": "a" * 64}))


@patch.dict(os.environ, {"AD_TO_TEXT_SKILL44_ROOT": str(SKILL44)})
class MissingStatusTests(unittest.TestCase):
    """The CRM sends no status for an automation made through the API."""

    setUp, create, saved = (ScreenBoundCredentialTests.setUp, ScreenBoundCredentialTests.create,
                            ScreenBoundCredentialTests.saved)
    linked, managed = ScreenBoundCredentialTests.linked, ScreenBoundCredentialTests.managed

    def made(self):
        return self.linked(advanced(self.draft["templates"]))

    def reader(self, provider, **kwargs):
        reader = driver(provider, self.client, **kwargs)
        reader.location = self.plan["locationId"]
        return reader

    def test_create_accepts_its_own_new_draft(self):
        provider = self.saved([], [])
        provider.on_put = advanced(self.draft["templates"])
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(self.create(provider, temp, fresh=True)["workflowDigest"], digest(self.wanted))
        self.assertNotIn("status", provider.row)
        self.assertEqual(len(provider.triggers), 1)

    def test_retry_finishes_a_draft_the_journal_recorded(self):
        # Stopped before this installation kept a record: the journaled id and approved name are enough.
        for provider in (self.saved([], []), self.saved(advanced(self.draft["templates"]), [])):
            provider.on_put = advanced(self.draft["templates"])
            with tempfile.TemporaryDirectory() as temp:
                self.create(provider, temp, recorded=False)
            self.assertEqual(len(provider.triggers), 1)

    def test_only_its_own_unpublished_automation_reads_as_draft(self):
        row = self.reader(self.made()).read("saved")[0]
        self.assertEqual((row["status"], row["statusUnset"]), ("draft", True))

        def refused(change=lambda p: None, **kwargs):
            provider = self.made()
            reader = self.reader(provider, **kwargs)
            change(provider)
            with self.assertRaisesRegex(InstallationBlocked, "identity or status"):
                reader.read("saved")

        cases = {
            "another name": lambda p: p.row.update(name="Someone else's"),
            "publish date": lambda p: p.row.update(publishedAt="2026-01-01T00:00:00Z"),
            "nested publish mark": lambda p: p.row.update(meta={"isPublished": True}),
            "published trigger": lambda p: p.triggers[0].update(status="published"),
            "live trigger": lambda p: p.triggers[0].update(active=True),
            "unknown trigger state": lambda p: p.triggers[0].pop("active"),
            **{f"status {value!r}": lambda p, value=value: p.row.update(status=value)
               for value in (None, "", "archived", "Draft")},
        }
        for name, change in cases.items():
            with self.subTest(name):
                refused(change)
        refused(recorded=False)  # not made by this installation

    def test_a_named_draft_with_a_live_trigger_still_blocks(self):
        provider = self.linked(advanced(self.draft["templates"]), active=True)
        provider.row["status"] = "draft"
        with self.assertRaisesRegex(InstallationBlocked, "trigger routing or status"):
            self.reader(provider).observed("saved")

    def test_pause_never_reads_a_missing_status_as_stopped(self):
        import crm
        client, reader = self.managed(self.made())
        plan = dict(self.plan)
        for key in crm.IDENTITY:
            plan.setdefault(key, "x-" + key)
        bindings = {"workflowId": "saved", "workflowApi": "managed", "workflowDriver": "skill44-draft",
                    "workflowDigest": digest(self.wanted)}
        with reader, tempfile.TemporaryDirectory() as temp, patch("crm.require_fence"), \
                patch("crm.managed.run_capture", side_effect=AssertionError("clicked")):
            journal = Journal(Path(temp) / "journal.json", {"scope": {}, "operations": {}})
            with self.assertRaisesRegex(InstallationBlocked, "not proven stopped"):
                crm._set_workflow(journal, None, client, plan, bindings, False, "managed")
            self.assertEqual(journal.state["operations"], {})
            # Not published either, and the publish approval can still read the saved guard.
            self.assertEqual(client.observe("workflow-published", plan, bindings, "key")["status"], "draft")
            self.assertEqual(len(client._saved_steps(plan, bindings)), 6)
            # A revision switch is not a Pause: the never-live prior draft is a draft.
            self.assertEqual(client.observe("prior-workflow-draft", plan, bindings, "key")["status"], "draft")

    def test_rollback_does_not_take_a_missing_status_as_paused(self):
        from crm.template_change import verify_held
        client, reader = self.managed(self.made())
        bindings = {"workflowId": "saved", "workflowFolderId": "folder-id", "workflowApi": "managed",
                    "workflowDriver": "skill44-draft", "workflowDigest": digest(self.wanted),
                    "rollbackHeldDigest": "held"}
        api = SimpleNamespace(location=self.plan["locationId"])
        with reader, self.assertRaisesRegex(InstallationBlocked, "recognized paused workflow"):
            verify_held(api, client, self.plan, bindings)


class Skill44NativeTests(unittest.TestCase):
    def setUp(self):
        self.ref = {"schema": "ats.skill44.reference.v1", "workflowId": "reference",
                    "triggerRead": "skill44-managed", "providerCompanyId": "provider",
                    "locationId": "location", "observedAt": 100,
                    "trigger": copy.deepcopy(TRIGGER), "assignment": copy.deepcopy(ASSIGNMENT),
                    "activeValue": "active"}
        self.plan = {"locationId": "location", "folder": "folder", "prefix": "ABCD-", "number": "line"}
        sections = {"target": {"providerCompanyId": "provider"},
                    "skill44": {"reference": self.ref, "scope": self.plan, "line": "line", "prefix": "ABCD-",
                                "formIds": [], "guardDominatesAssignment": True, "soleRoute": True,
                                "captureEvidenceRef": "capture", "folderEvidenceRef": "folder",
                                "workflowFolderId": "folder-id", "workflowFolderName": "folder"}}
        self.client = SimpleNamespace(scope=self.plan, location="location", _section=sections.__getitem__)
        self.capture = {"schema": "ats.ghl.workflow-capture.v1", "locationId": "location",
                        "version": "managed", "nodes": {}}

    @patch("crm.skill44.time.time", return_value=105)
    def test_binds_campaign_not_example(self, _clock):
        native = bind_reference(self.client, self.plan, self.capture)
        trigger = render(native["trigger"], {"PREFIX": self.plan["prefix"]})
        self.assertEqual(trigger["type"], "customer_reply")
        sms, body = trigger["conditions"]
        self.assertEqual((sms["field"], sms["operator"], sms["value"]), ("message.type", "==", 2))
        self.assertEqual((body["field"], body["operator"], body["value"]),
                         ("message.body", "string-contains-any-of", ["ABCD-"]))
        node = render(native["nodes"]["assignment"], {"AGENT_ID": "bound", "ACTIVE": "active"})
        self.assertEqual(node["attributes"]["assignedEmployeeId"], "bound")
        self.assertEqual(node["attributes"]["status"], "active")
        self.assertEqual(TRIGGER["conditions"][1]["value"], ["$ATS.PREFIX"])

    @patch("crm.skill44.time.time", return_value=105)
    def test_unapproved_trigger_or_location_refused(self, _clock):
        for field in ("providerCompanyId", "locationId", "triggerRead", "activeValue"):
            with patch.dict(self.ref, {field: "other"}), self.assertRaises(InstallationBlocked):
                bind_reference(self.client, self.plan, self.capture)
        self.ref["trigger"]["conditions"][0]["value"] = 1
        with self.assertRaises(InstallationBlocked):
            bind_reference(self.client, self.plan, self.capture)

    @patch("crm.skill44.time.time", return_value=86501)
    def test_expired_reference_refused(self, _clock):
        with self.assertRaises(InstallationBlocked):
            bind_reference(self.client, self.plan, self.capture)


class StaleApprovalTests(unittest.TestCase):
    def test_only_a_refused_old_approval_says_that_retry_will_not_clear_it(self):
        from io import BytesIO
        from urllib.error import HTTPError
        from crm.approval import decision
        older = "Review this workflow in Command Center before installing it."
        for code, words, edit in ((409, older, True), (409, "Your work session has ended.", False),
                                  (409, "Review the current plan.", False), (409, None, False), (503, older, False)):
            body = BytesIO(json.dumps({"error": words}).encode() if words else b"<html>")
            error = HTTPError("https://cc.example", code, "refused", {}, body)
            with self.subTest(code=code, words=words), patch("connection.post", side_effect=error), \
                    self.assertRaises(InstallationBlocked) as stopped:
                decision({"runId": "run", "fence": "fence"}, {})
            self.assertIn("current draft approval", str(stopped.exception))
            self.assertEqual("press Edit campaign" in str(stopped.exception), edit)


class ApprovalReaderTests(unittest.TestCase):
    def test_canonical_draft_settings_and_exact_campaign(self):
        from crm.approval import draft_packet, draft_settings, live_reader
        from crm.skill44 import compile_draft
        scope = dict(companyId="org", workspaceId="desk", locationId="loc", campaignId="job", revision=1)
        plan = dict(scope, name="Synthetic draft")
        for changed in (dict(scope, revision=True), dict(scope, campaignId="other"), {"locationId": "loc"}):
            with self.assertRaises(InstallationBlocked):
                compile_draft(SimpleNamespace(scope=changed), plan, {})
        packet = draft_packet("loc", {"scope": scope, "draft": {"name": plan["name"]}})
        self.assertEqual(draft_settings(plan, packet)["CAF_DRAFT_ONLY"], "true")
        for change in (lambda p: p["operatorSettings"].pop("CAF_DRAFT_ONLY"),
                       lambda p: p["operatorSettings"].update(CAF_DRAFT_ONLY="false"),
                       lambda p: p["operatorSettings"].update(CAF_ALLOWED_LOCATION_IDS="other"),
                       lambda p: p["approval"].update(scope="{}"),
                       lambda p: p["intent"]["scope"].update(revision=2)):
            damaged = copy.deepcopy(packet)
            change(damaged)
            with patch("crm.approval.HTTPServer") as server, self.assertRaises(InstallationBlocked):
                with live_reader(plan, damaged, "fixture-approval"):
                    self.fail("Unexpected live bridge")
            server.assert_not_called()

    def test_exact_live_record_required(self):
        from crm.approval import decision
        from crm.journal import digest
        from unittest.mock import Mock
        plan = {"runId": "run", "fence": "lease", "locationId": "loc", "name": "object"}
        intent = {"draft": {"name": "object"}}
        row = {"approval_id": "demo-approval", "kind": "automation_write", "active": True,
               "revoked": False, "action": "workflow-create", "tenant_id": "org",
               "object_key": "object", "location_id": "loc", "plan_sha256": digest(intent)}
        post = Mock(return_value={"status": "pending"})
        with patch.dict("sys.modules", {"connection": SimpleNamespace(post=post)}), \
                patch.dict("os.environ", {"AD_TO_TEXT_TENANT_ID": "org"}, clear=True):
            self.assertIsNone(decision(plan, intent))
            self.assertEqual(post.call_args.args[0], "workflow-approval")
            self.assertIs(post.call_args.kwargs["signed"], True)
            with self.assertRaises(InstallationBlocked):
                decision(plan, intent, row["approval_id"])
            post.return_value = {"status": "approved", "approval": row}
            self.assertEqual(decision(plan, intent, row["approval_id"]), row)
            for changes in ({"active": False}, {"revoked": True}, {"action": "publish"},
                            {"location_id": "elsewhere"}, {"tenant_id": "wrong"},
                            {"plan_sha256": "wrong"}, {"object_key": "other"},
                            {"approval_id": "different-record"}):
                post.return_value = {"status": "approved", "approval": {**row, **changes}}
                with self.assertRaises(InstallationBlocked):
                    decision(plan, intent, row["approval_id"])
            for status in ("changes_requested", "expired", "unknown"):
                post.return_value = {"status": status, "approval": row}
                with self.assertRaises(InstallationBlocked):
                    decision(plan, intent)

class OwnerTabSeoCompareTests(unittest.TestCase):
    """_compare_seo reads the live-proven page-record meta shape (Dec 30 saved records)."""

    def setUp(self):
        self.seo = {"title": "Approved title", "description": "Approved description",
                    "author": "Approved Founder", "canonical": "https://example.test/guide",
                    "keywords": ["alpha", "beta", "gamma", "delta", "epsilon"]}
        self.record = {"_id": "page1", "locationId": "loc", "deleted": False,
                       "meta": {"title": self.seo["title"], "description": self.seo["description"],
                                "author": self.seo["author"],
                                "canonicalMeta": [{"content": self.seo["canonical"]}],
                                "keywords": ", ".join(self.seo["keywords"]),
                                "language": "en", "imageUrl": "", "customMeta": []}}

    def _compare(self, record=None, data=None):
        from crm.owner_tab_page import _compare_seo
        return _compare_seo(self.seo, self.record if record is None else record,
                            {"pageId": "page1"} if data is None else data)

    def test_accepts_live_record_meta_shape(self):
        self._compare()

    def test_seo_meta_is_not_where_the_live_fields_live(self):
        old = dict(self.record["meta"])
        for record, data in (({"pageId": "page1", "seoMeta": old}, {"pageId": "page1"}),
                             ({"pageId": "page1"}, {"pageId": "page1", "seoMeta": old})):
            with self.assertRaisesRegex(InstallationBlocked, "no readable SEO fields"):
                self._compare(record=record, data=data)

    def test_each_changed_field_refuses(self):
        for key in ("title", "description", "author"):
            record = copy.deepcopy(self.record)
            record["meta"][key] = "Other"
            with self.subTest(key=key), self.assertRaisesRegex(InstallationBlocked, f"SEO {key} differs"):
                self._compare(record=record)
        for canonical in ([{"content": "https://example.test/other"}], [], "https://example.test/guide",
                          [{"url": self.seo["canonical"]}]):
            record = copy.deepcopy(self.record)
            record["meta"]["canonicalMeta"] = canonical
            with self.assertRaisesRegex(InstallationBlocked, "SEO canonical differs"):
                self._compare(record=record)
        for keywords in ("alpha, beta, gamma, delta, other", "",
                         ["alpha", "beta", "gamma", "delta", "epsilon"]):
            record = copy.deepcopy(self.record)
            record["meta"]["keywords"] = keywords
            with self.assertRaisesRegex(InstallationBlocked, "SEO keywords differs"):
                self._compare(record=record)

    def test_null_or_missing_meta_refuses(self):
        for record in ({"_id": "page1", "deleted": False}, {"_id": "page1", "meta": None}):
            with self.assertRaisesRegex(InstallationBlocked, "no readable SEO fields"):
                self._compare(record=record)


class _CardState:
    """Minimal journal stand-in that runs the first two reads and reaches the content write card."""

    def __init__(self, path):
        self.path = path

    def apply(self, name, intent, write, observe, receipt_fields, known_id=None):
        if name == "page-content":
            return write("card")
        return observe(None, "card")


class OwnerTabSeoCardTests(unittest.TestCase):
    """Addendum 1 sec4: the 'add the Code block' card names the five exact approved SEO values."""

    LABELS = ("title", "description", "author", "canonical", "keywords")

    def setUp(self):
        self.seo = {"title": "Approved title", "description": "Approved description",
                    "author": "Approved Founder", "canonical": "https://example.test/guide",
                    "keywords": ["alpha", "beta", "gamma"]}
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def card(self):
        from crm import owner_tab_page
        from crm.journal import WriteRefused
        found = {"folderId": "folder1", "folderSource": "owner-tab-read", "funnelId": "funnel1",
                 "stepId": "step1", "stepUrl": "https://app.example.test/step", "pageId": "page1"}
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}), \
                patch.object(owner_tab_page, "mobile_copy_offline", lambda *a: None), \
                patch.object(owner_tab_page, "_read_step", lambda *a, **k: dict(found)), \
                self.assertRaises(WriteRefused) as stopped:
            owner_tab_page.draft_page(
                None, {"folder": "ZHC Ad to Text", "name": "Campaign"}, "<div>approved</div>",
                self.seo, _CardState(Path(self.tmp.name) / "crm.json"),
                location="loc", origin="https://app.example.test", names={"step": "Campaign SMS"},
                page_target=SimpleNamespace(path="/sms"))
        return str(stopped.exception)

    def pasted(self, card):
        import re
        values = {}
        for label in self.LABELS:
            found = re.search(rf'{label} "([^"]*)"', card)
            self.assertIsNotNone(found, f"the card does not name {label}")
            values[label] = found.group(1)
        return values

    def record(self, values):
        return {"_id": "page1", "deleted": False,
                "meta": {"title": values["title"], "description": values["description"],
                         "author": values["author"],
                         "canonicalMeta": [{"content": values["canonical"]}],
                         "keywords": values["keywords"]}}

    def test_card_names_all_five_exact_approved_values(self):
        expected = {**self.seo, "keywords": ", ".join(self.seo["keywords"])}
        self.assertEqual(self.pasted(self.card()), expected)

    def test_pasting_the_card_values_back_passes_compare_seo(self):
        from crm.owner_tab_page import _compare_seo
        _compare_seo(self.seo, self.record(self.pasted(self.card())), {"pageId": "page1"})

    def test_one_changed_character_in_any_field_refuses(self):
        from crm.owner_tab_page import _compare_seo
        values = self.pasted(self.card())
        for field in self.LABELS:
            changed = dict(values)
            changed[field] = changed[field][:-1] + ("Z" if changed[field][-1] != "Z" else "Y")
            with self.subTest(field=field), \
                    self.assertRaisesRegex(InstallationBlocked, f"SEO {field} differs"):
                _compare_seo(self.seo, self.record(changed), {"pageId": "page1"})


class OwnerTabFolderIdTests(unittest.TestCase):
    """Outcome A: _folder_id reads the measured root-list folder answer from the token GET."""

    LOC = "loc"
    FOLDER = "ZHC Ad to Text"
    PLAN = {"folder": "ZHC Ad to Text", "name": "Campaign", "url": "https://example.test/sms"}
    FOLDER_URL = "https://backend.leadconnectorhq.com/funnels/funnel/folder/list?locationId=loc&type=funnel"

    def setUp(self):
        self.client = SimpleNamespace(location=self.LOC)  # no api: the key route must not be called

    def row(self, **changes):
        return {"_id": "folder1", "name": self.FOLDER, "locationId": self.LOC,
                "type": "funnel", "deleted": False, **changes}

    def token_reply(self, url, answer, status=200):
        return SimpleNamespace(
            status=status, url=url, from_service_worker=False,
            request=SimpleNamespace(method="GET", redirected_from=None),
            json=lambda: answer)

    def folder_id(self, answer, status=200):
        from crm import owner_tab_page
        reply = self.token_reply(self.FOLDER_URL, answer, status)
        with patch("crm.token_read.get", return_value=reply) as token_get:
            found = owner_tab_page._folder_id(self.client, self.PLAN)
        token_get.assert_called_once_with(self.client, self.FOLDER_URL)
        return found

    def test_root_list_answer_returns_the_single_exact_folder_id(self):
        rows = [self.row(_id="folder2", name=self.FOLDER + " "), self.row(), self.row(
            _id="folder3", name="Other folder")]
        self.assertEqual(self.folder_id(rows), "folder1")

    def test_refuses_second_same_name_folder(self):
        with self.assertRaisesRegex(InstallationBlocked, "absent or not unique"):
            self.folder_id([self.row(), self.row(_id="folder2")])

    def test_refuses_row_from_another_location_or_wrong_kind(self):
        for change in ({"locationId": "other"}, {"type": "website"}, {"deleted": True}):
            with self.subTest(change=change):
                with self.assertRaisesRegex(InstallationBlocked, "unrecognised row"):
                    self.folder_id([self.row(**change)])

    def test_refuses_unknown_shape(self):
        for answer in ({"folders": [self.row()]}, {"other": []}, {"folders": [], "data": []}, "text", {}):
            with self.subTest(answer=answer):
                with self.assertRaisesRegex(InstallationBlocked, "unknown shape"):
                    self.folder_id(answer)

    def test_refuses_non_200_reply(self):
        for status in (500, 302):
            with self.subTest(status=status):
                with self.assertRaisesRegex(InstallationBlocked,
                                            "did not come directly from the approved native GET"):
                    self.folder_id([self.row()], status=status)

    def test_token_route_refusal_propagates(self):
        from crm import owner_tab_page
        with patch("crm.token_read.get", side_effect=InstallationBlocked(
                "The CRM token read was refused with status 401")):
            with self.assertRaisesRegex(InstallationBlocked, "status 401"):
                owner_tab_page._folder_id(self.client, self.PLAN)

    def test_key_route_not_called(self):
        from crm import owner_tab_page

        class NoApiClient:
            location = self.LOC

            @property
            def api(self):
                raise AssertionError("the key route must not be called")

        client = NoApiClient()
        with patch("crm.token_read.get",
                   return_value=self.token_reply(self.FOLDER_URL, [self.row()])) as token_get:
            self.assertEqual(owner_tab_page._folder_id(client, self.PLAN), "folder1")
        token_get.assert_called_once_with(client, self.FOLDER_URL)

    def test_read_step_returns_folder_id_without_source_label(self):
        from crm import owner_tab_page
        from crm.plan import https
        target = https(self.PLAN["url"])
        funnel_row = {"_id": "funnel1", "name": "Campaign", "type": "funnel", "parentId": "folder1",
                      "domainId": "", "locationId": self.LOC, "deleted": False}
        fetch = {"data": {"_id": "funnel1", "locationId": self.LOC, "name": "Campaign",
                          "deleted": False, "type": "funnel", "parentId": "folder1", "domainId": "",
                          "steps": [{"id": "step1", "name": "Campaign SMS", "url": "/sms",
                                     "pages": ["page1"]}]}}

        def token_get(_client, url):
            if "folder/list" in url:
                return self.token_reply(url, [self.row()])
            return self.token_reply(url, fetch)

        with patch("crm.domain._inventory", lambda _client: {"funnel1": funnel_row}), \
                patch.object(owner_tab_page, "_inventory", lambda _client: {"funnel1": funnel_row}), \
                patch("crm.token_read.get", token_get):
            found = owner_tab_page._read_step(
                SimpleNamespace(location=self.LOC), self.PLAN,
                {"funnel": "Campaign", "step": "Campaign SMS"}, target,
                "https://app.example.test", self.LOC)
        self.assertEqual(found["folderId"], "folder1")
        self.assertEqual(set(found), {"folderId", "funnelId", "stepId", "pageId", "stepUrl"})


class OwnerTabPageStylesTests(unittest.TestCase):
    """Outcome A: general.general.pageStyles is where the editor's Custom CSS box saves.

    Skill 6's full_bleed padding rule round the Code block is the only page-wide CSS a build
    writes; the box read (native.py:259) accepts the text, whitespace stripped, only when it is
    empty or that rule built from this page's own section, row and column ids.
    """

    FRAGMENT = "<a>Text Me Now</a>"
    SECTION, ROW, COL = "section-vdr0-blsjW", "row-Z5JNv0qWiG", "col-V9tbXvjP_J"
    BLOCK = "custom-code-q81UkLincT"
    BOX_RULE = f"#{SECTION}, #{ROW}, #{COL} {{\n  padding: 0 !important\n}}"
    GOLDEN = (Path(__file__).resolve().parents[3] / "06-ghl-install-pages" / "references"
              / "golden" / "funnel-optin.page-data.json")
    PAGE_KEYS = ("sections", "settings", "general", "pageStyles", "trackingCode",
                 "fontsForPreview", "popups", "popupsList")
    SEO = {"title": "Approved title", "description": "Approved description", "author": "Founder",
           "canonical": "https://example.test/sms", "keywords": ["one", "two", "three"]}
    PLAN = {"folder": "ZHC Ad to Text", "name": "Campaign",
            "url": "https://example.test/sms", "publish": True}

    def page_data(self, page_styles):
        """The recorded golden page as a live answer: this page's ids, empty tracking, approved code."""
        data = json.loads(self.GOLDEN.read_text())
        data["trackingCode"] = {key: "" for key in data["trackingCode"]}
        data["general"]["general"]["pageStyles"] = page_styles
        for item in data["sections"][0]["elements"]:
            if item["type"] == "element":
                item["extra"]["customCode"]["value"]["rawCustomCode"] = self.FRAGMENT
        return data

    def draft(self, page_styles, observed=False):
        from crm import owner_tab_page
        from crm.plan import https
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state = Journal(Path(tmp.name) / "crm.json", {"scope": None, "operations": {}})
        bridge = SimpleNamespace()
        data = {**self.page_data(page_styles), "pageId": "page1", "locationId": "loc",
                "funnelId": "funnel1", "stepId": "step1", "traceId": "t"}
        record = {"_id": "page1", "locationId": "loc", "funnelId": "funnel1", "stepId": "step1",
                  "deleted": False, "meta": {
                      "title": self.SEO["title"], "description": self.SEO["description"],
                      "author": self.SEO["author"],
                      "canonicalMeta": [{"content": self.SEO["canonical"]}],
                      "keywords": ", ".join(self.SEO["keywords"])}}
        found = {"folderId": "folder1", "funnelId": "funnel1",
                 "stepId": "step1", "pageId": "page1",
                 "stepUrl": "https://app.example.test/v2/location/loc/funnels-websites/"
                            "funnels/funnel1/steps/step1/overview"}
        names = {"funnel": "Campaign", "step": "Campaign SMS"}
        if observed:  # every later draft is then a retry that reads the already-observed page
            content = hashlib.sha256(self.FRAGMENT.encode()).hexdigest()
            bindings = {"funnelFolderId": "folder1", "funnelId": "funnel1",
                        "stepId": "step1", "pageId": "page1"}
            done = lambda intent, **receipt: {"state": "observed", "fingerprint": digest(intent), **receipt}
            state.state["operations"] = {
                "step": done({"funnelId": "funnel1", "name": names["step"], "path": "/sms"},
                             id="step1", stepUrl=found["stepUrl"]),
                "page-shell": done({"stepId": "step1"}, id="page1",
                                   editorUrl="https://app.example.test/location/loc/page-builder/page1"),
                "page-content": done({**bindings, "digest": digest([content, self.SEO])},
                                     id="page1", contentDigest=content, codeElementId=self.BLOCK)}

        def reply(_client, url):
            body = record if url.endswith("/funnels/page/page1") else data
            return SimpleNamespace(status=200, url=url, from_service_worker=False,
                                   request=SimpleNamespace(method="GET", redirected_from=None),
                                   json=lambda: body)

        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab",
                                     "GOHIGHLEVEL_DRAFT_ONLY": ""}), \
                patch.object(owner_tab_page, "mobile_copy_offline"), \
                patch.object(owner_tab_page, "_read_step", lambda *args: dict(found)), \
                patch.object(owner_tab_page, "_reply", reply):
            result = owner_tab_page.draft_page(
                bridge, self.PLAN, self.FRAGMENT, self.SEO, state, location="loc",
                origin="https://app.example.test", names=names,
                page_target=https(self.PLAN["url"]))
        return result, bridge, data

    def test_empty_page_styles_passes(self):
        result, bridge, data = self.draft("")
        self.assertEqual(bridge.saved_page_data, {key: data[key] for key in self.PAGE_KEYS})
        self.assertEqual(result["pageId"], "page1")
        self.assertEqual(result["codeElementId"], self.BLOCK)
        self.assertEqual(result["pageContentDigest"],
                         hashlib.sha256(self.FRAGMENT.encode()).hexdigest())

    def test_padding_rule_built_from_the_pages_own_ids_passes(self):
        result, bridge, data = self.draft(self.BOX_RULE)
        self.assertEqual(bridge.saved_page_data, {key: data[key] for key in self.PAGE_KEYS})
        self.assertEqual(result["codeElementId"], self.BLOCK)
        self.assertEqual(result["pageContentDigest"],
                         hashlib.sha256(self.FRAGMENT.encode()).hexdigest())

    def test_other_page_styles_refuse(self):
        for styles in ("body{color:red}", f"#other,\n#{self.ROW},\n#{self.COL}{{padding:0!important}}",
                       self.BOX_RULE + "\n#extra{color:red}", [], None):
            with self.subTest(styles=styles), \
                    self.assertRaisesRegex(InstallationBlocked, "page styles the build did not write"):
                self.draft(styles)

    def test_the_css_stop_is_gone_on_a_retry_read(self):
        result, bridge, _data = self.draft(self.BOX_RULE, observed=True)
        self.assertEqual(result["codeElementId"], self.BLOCK)
        self.assertEqual(bridge.saved_page_data["general"]["general"]["pageStyles"], self.BOX_RULE)


class OwnerTabOtherSitesSnapshotTests(unittest.TestCase):
    """Addendum 5: the card-raised other-sites snapshot drives the Retry compare."""

    SCOPE = {"companyId": "company", "workspaceId": "workspace", "locationId": "loc",
             "campaignId": "campaign", "revision": 1}
    ORIGIN = "https://app.example.test"
    HOST = "site.example.test"
    PATH = "/text-test"

    def setUp(self):
        from crm.plan import FOLDER
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.plan = {**self.SCOPE, "url": f"https://{self.HOST}{self.PATH}", "name": "Approved",
                     "folder": FOLDER, "permissionRevision": "grant", "installationId": "install",
                     "publish": True}
        self.bindings = {"funnelFolderId": "folder", "funnelId": "funnel",
                         "stepId": "step", "pageId": "page"}
        self.funnel = {"_id": "funnel", "locationId": "loc", "name": "Approved", "deleted": False,
                       "type": "funnel", "domainId": "", "parentId": "folder", "url": "root-abc",
                       "steps": [{"id": "step", "url": self.PATH, "pages": ["page"]}]}
        self.other = {"_id": "site", "locationId": "loc", "name": "Other", "deleted": False,
                      "type": "website", "domainId": "domain", "url": "site-root",
                      "steps": [{"id": "site-step", "url": "/earlier",
                                 "routeAllRequests": None, "additionalRoutes": None}]}
        self.capture = self._capture()
        self.state = Journal(Path(self.tmp.name) / "crm.json", {
            "scope": self.SCOPE,
            "operations": {name: {"state": "observed", "id": self.bindings[key]}
                           for name, key in (("step", "stepId"), ("page-shell", "pageId"),
                                             ("page-content", "pageId"))}})
        self.client = SimpleNamespace(
            scope=self.SCOPE, origin=self.ORIGIN, location="loc", location_name="Account",
            api=SimpleNamespace(request=self.inventory),
            _section=lambda name: {
                "target": {"providerCompanyId": "agency", "setupApprovalRef": "setup-ok"},
                "pageOperations": {"funnel-domain": self.capture}}[name])

    def _capture(self):
        import time
        from datetime import datetime, timezone
        from crm import domain
        backend, steps = domain._BACKEND, len(self.other["steps"])
        stamp = datetime.now(timezone.utc).isoformat()
        checks = {path: {
            "schema": "ats.ghl.route-observation.v1", "locationId": "loc",
            "providerCompanyId": "agency", "domainId": "domain", "domain": self.HOST,
            "path": path, "collisionObserved": False, "allLinkedObjectIdsCovered": True,
            "matchingRouteCount": 0, "domainRegexCount": 0, "additionalRoutesCount": 0,
            "inventorySteps": steps, "stepsWithIdenticalLookupPath": steps,
            "linkedInventory": {"website": 1, "funnel": 0},
            "lookupIdsDigest": "a" * 64, "evidenceRef": "in-run:token-lookups",
            "observedAt": stamp} for path in ("/root-abc", self.PATH)}
        return {
            **self.bindings, "scope": self.SCOPE, "url": self.plan["url"],
            "permissionRevision": "grant", "installationId": "install",
            "host": self.HOST, "path": self.PATH, "observedAt": time.time(),
            "evidenceRef": "in-run:token-inventory", "approvalRef": "setup-ok", "approved": True,
            "domainId": "domain",
            "canonicalRead": f"{backend}funnel/fetch/funnel",
            "fields": {"funnelPath": "root-abc", "routes": ["data"], "funnel": ["data"]},
            "inventory": {"domains": f"{backend}domain/?locationId=loc",
                          "lookup": f"{backend}lookup/list?funnelId=funnel&locationId=loc",
                          "complete": True, "redirectsClear": True, "noReplacement": True,
                          "draftSafe": domain.ASSUMED, "evidenceRef": "in-run:token-inventory"},
            "settingsUrl": f"{self.ORIGIN}/v2/location/loc/funnels-websites/funnels/funnel/settings",
            "routeChecks": checks}

    def inventory(self, method, route, query):
        if method != "GET":
            raise AssertionError("owner-tab mode sent a non-GET inventory request")
        if route == "/funnels/lookup/redirect/list":
            return {"count": 0, "data": []}
        rows = [self.funnel, self.other]
        return {"count": len(rows), "funnels": rows}

    def read_domain_api(self, client, plan, bindings, before=None):
        """Recorded-shape stand-in for piece D's read_domain_api, calling the real domain.py checks."""
        from crm import domain
        capture = domain.domain_capture(client, plan, bindings)
        domain._sources(client, capture)
        record = {"domains": {"domains": [{"id": "domain", "url": self.HOST, "deleted": False,
                                          "locationId": "loc", "companyId": "agency"}]},
                  "funnel": {"data": copy.deepcopy(self.funnel)}}
        assigned = domain._reconcile(client, plan, capture, record, before)
        if assigned:
            if before:
                domain._others_unchanged(client, before, capture["domainId"])
            return {"id": capture["funnelId"], "domainId": capture["domainId"], "url": capture["url"]}
        return None

    def snapshot_path(self):
        from crm.owner_tab_page import _SNAPSHOT_FILE
        return self.state.path.with_name(_SNAPSHOT_FILE)

    def attach(self):
        from crm import domain, owner_tab_page
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab",
                                     "GOHIGHLEVEL_DRAFT_ONLY": ""}), \
                patch.object(domain, "read_domain_api", create=True, new=self.read_domain_api):
            return owner_tab_page.attach_domain(self.client, self.plan, self.bindings, self.state)

    def test_card_raises_saves_private_snapshot_and_unchanged_retry_passes(self):
        from crm.journal import WriteRefused
        with self.assertRaises(WriteRefused) as caught:
            self.attach()
        self.assertIn(f'choose "{self.HOST}"', str(caught.exception))
        path = self.snapshot_path()
        self.assertEqual(path.parent, self.state.path.parent)
        self.assertTrue(path.is_file())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(path.read_text()),
                         {"site": [["site-step", "/earlier", None, None]]})
        self.assertNotIn("funnel-domain", self.state.state["operations"])
        self.funnel["domainId"] = "domain"
        self.assertEqual(self.attach(),
                         {"id": "funnel", "domainId": "domain", "url": self.plan["url"]})
        self.assertEqual(self.state.state["operations"]["funnel-domain"]["state"], "observed")

    def test_retry_refuses_when_another_site_loses_a_step(self):
        from crm.journal import WriteRefused
        with self.assertRaises(WriteRefused):
            self.attach()
        self.funnel["domainId"] = "domain"
        self.other["steps"] = []
        with self.assertRaises(InstallationBlocked) as caught:
            self.attach()
        self.assertEqual(
            str(caught.exception),
            "Another site on this domain changed while your page was attached; "
            "nothing of ours touched it. Send this to your operator.")
        self.assertNotIn("funnel-domain", self.state.state["operations"])

    def test_missing_snapshot_file_keeps_the_old_behavior(self):
        self.funnel["domainId"] = "domain"
        self.other["steps"] = []
        self.assertEqual(self.attach(),
                         {"id": "funnel", "domainId": "domain", "url": self.plan["url"]})
        self.assertFalse(self.snapshot_path().exists())

    def test_malformed_snapshot_is_refused(self):
        path = self.snapshot_path()
        path.write_text(json.dumps({"site": [["site-step", "/earlier", None]]}))
        os.chmod(path, 0o600)
        self.funnel["domainId"] = "domain"
        with self.assertRaisesRegex(InstallationBlocked, "unknown shape"):
            self.attach()

    def test_mode_off_does_not_touch_the_snapshot(self):
        from crm import native, owner_tab_page
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": ""}), \
                patch("crm.publication.ready"), \
                patch.object(native, "_load_skill6", return_value=(None, SimpleNamespace())), \
                patch.object(native, "managed_page"), \
                patch.object(native, "bind_domain") as bind, \
                patch.object(owner_tab_page, "attach_domain",
                             side_effect=AssertionError("owner-tab attach called in mode off")):
            native.attach_domain(self.client, self.plan, self.bindings, self.state)
        bind.assert_called_once()
        self.assertFalse(self.snapshot_path().exists())


class OwnerTabModeReadTests(unittest.TestCase):
    """Mode name read exact: only the exact value owner-tab turns owner-tab mode on."""

    def test_only_exact_owner_tab_turns_mode_on(self):
        from crm.native import _owner_tab
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}):
            self.assertTrue(_owner_tab())
        for value in (" owner-tab", "owner-tab ", "OWNER-TAB", "Owner-Tab", "owner-tab\n", "", "other"):
            with self.subTest(value=value), patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": value}):
                self.assertFalse(_owner_tab())
        with patch.dict(os.environ):
            os.environ.pop("AD_TO_TEXT_CRM_SCREEN", None)
            self.assertFalse(_owner_tab())

class SavedPageCurrentBaselineTests(unittest.TestCase):
    """Addendum 2: the recorded current-editor page with made-up ids filled in passes; 10 tampers refuse."""

    CURRENT = Path(__file__).resolve().parents[1] / "templates" / "page-data-current.json"
    SECTION, ROW, COL, BLOCK = "section-madeUpA1", "row-madeUpB2", "col-madeUpC3", "custom-code-madeUpD4"
    POPUP, POPUP_LIST = "popup-madeUpE5", "popup-list-madeUpF6"

    def recorded_page(self):
        """page-data-current.json with made-up ids in the ids' places (same walk order, so ID1..ID6 again)."""
        def fill(node):
            if isinstance(node, str):
                return node.replace("ID5", self.POPUP).replace("ID6", self.POPUP_LIST)
            if isinstance(node, list):
                return [fill(item) for item in node]
            if isinstance(node, dict):
                return {key: fill(item) for key, item in node.items()}
            return node

        data = fill(json.loads(self.CURRENT.read_text()))
        section = data["sections"][0]
        section["id"] = section["metaData"]["id"] = section["metaData"]["_id"] = self.SECTION
        row, col, block = section["elements"]
        row.update(id=self.ROW, type="row", meta="row", child=[self.COL])
        col.update(id=self.COL, type="col", meta="col", child=[self.BLOCK])
        block.update(id=self.BLOCK, type="element", meta="custom-code")
        return data

    def assertRefused(self, data, finding):
        self.assertEqual(native._beyond_the_code_block(data), [finding])
        with self.assertRaisesRegex(InstallationBlocked, re.escape(finding)):
            native._refuse_extras(data)

    def test_recorded_current_page_passes(self):
        data = self.recorded_page()
        self.assertEqual(native._check_page_styles(data), "")
        self.assertEqual(native._beyond_the_code_block(data), [])
        self.assertIsNone(native._refuse_extras(data))

    def test_padding_rule_in_the_box_and_page_styles_passes(self):
        data = self.recorded_page()
        rule = f"#{self.SECTION}, #{self.ROW}, #{self.COL} {{\n  padding: 0 !important\n}}"
        data["general"]["general"]["pageStyles"] = rule
        data["pageStyles"] = rule + "\n" + data["pageStyles"]
        self.assertEqual(native._check_page_styles(data), rule)
        self.assertEqual(native._beyond_the_code_block(data), [])

    def test_tamper_1_a_popup_with_one_child_refuses(self):
        data = self.recorded_page()
        data["popups"][0]["child"] = ["made-up-child"]
        self.assertRefused(data, "a popup")

    def test_tamper_2_popups_list_elements_not_as_recorded_refuses(self):
        grown = self.recorded_page()
        grown["popupsList"][0]["elements"].append({"id": self.POPUP_LIST, "meta": self.POPUP})
        empty = self.recorded_page()
        empty["popupsList"][0]["elements"] = []
        for name, data in (("an element added", grown), ("elements empty", empty)):
            with self.subTest(name):
                self.assertRefused(data, "a popup")

    def test_tamper_3_a_popup_width_changed_refuses(self):
        data = self.recorded_page()
        data["popups"][0]["styles"]["width"]["value"] = "800"
        self.assertRefused(data, "a popup")

    def test_tamper_4_a_second_popups_list_entry_refuses(self):
        data = self.recorded_page()
        data["popupsList"].append(copy.deepcopy(data["popupsList"][0]))
        self.assertRefused(data, "a popup")

    def test_tamper_5_tracking_code_head_not_empty_refuses(self):
        data = self.recorded_page()
        data["trackingCode"]["head"] = "<meta name='made-up'>"
        self.assertRefused(data, "tracking code (head)")

    def test_tamper_6_a_second_section_or_item_refuses(self):
        second_section = self.recorded_page()
        second_section["sections"].append(copy.deepcopy(second_section["sections"][0]))
        second_item = self.recorded_page()
        second_item["sections"][0]["elements"].append(
            {"id": self.BLOCK, "type": "element", "meta": "custom-code"})
        for name, data in (("second section", second_section), ("second item", second_item)):
            with self.subTest(name):
                self.assertRefused(data, "sections or items other than the one code block")

    def test_tamper_7_an_extra_rule_appended_to_page_styles_refuses(self):
        data = self.recorded_page()
        data["pageStyles"] += "\n.some-made-up-rule{color:red}"
        self.assertRefused(data, "page styles the build did not write")

    def test_tamper_8_an_editor_rule_rewritten_to_a_foreign_id_refuses(self):
        data = self.recorded_page()
        data["pageStyles"] = data["pageStyles"].replace(self.POPUP, "hl_main_popup-made-up-foreign")
        self.assertRefused(data, "page styles the build did not write")

    def test_tamper_9_other_box_text_saved_in_both_places_refuses(self):
        data = self.recorded_page()
        box = ".some-made-up-box-rule{color:red}"
        data["general"]["general"]["pageStyles"] = box
        data["pageStyles"] = box + "\n" + data["pageStyles"]
        self.assertRefused(data, "page styles the build did not write")

    def test_tamper_10_block_css_background_image_and_extra_field_refuse(self):
        css = self.recorded_page()
        css["sections"][0]["elements"][2]["customCss"] = ["body{color:red}"]
        image = self.recorded_page()
        image["settings"]["settings"]["background"]["bgImage"]["value"]["url"] = "https://example.test/bg.png"
        field = self.recorded_page()
        field["settings"]["settings"]["madeUpField"] = "x"
        for name, data, finding in (("block customCss", css, "item custom CSS"),
                                    ("background image", image, "a background image or video"),
                                    ("made-up field", field, "an unknown field (settings.settings.madeUpField)")):
            with self.subTest(name):
                self.assertRefused(data, finding)
