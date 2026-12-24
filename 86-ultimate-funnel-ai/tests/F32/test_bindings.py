"""F32: bind the snapshot to one location, and upgrade it.

The template is F31's own manifest, and the store (F04), the yes (F03) and the client's binding (F02) are
the real modules. Only the owner and Skill 44's child process are played, on a made-up location held in
memory. No network, no credential, no real home folder.

A1: duplicate import, schema and naming conflicts, wrong destination, customizations that were there.
A2: only what this snapshot newly made can be retired. A3: a second install plans no duplicate creates.
"""
import ast
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILL))
from ufa.adapters.access.access import Access  # noqa: E402
from ufa.adapters.approvals.adapter import plan_sha256  # noqa: E402
from ufa.campaign.commands import Dispatcher  # noqa: E402
from ufa.core.authority import Authority  # noqa: E402
from ufa.core.contracts import contract_tests, interfaces, records, stand_ins  # noqa: E402
from ufa.core.store import Store, StoreConnector  # noqa: E402
from ufa.installation import snapshot  # noqa: E402
from ufa.installation.bindings import SnapshotBindings, compare  # noqa: E402
from ufa.installation.bindings.bindings import GIVEN_BY_OWNER, PLAN_KIND, RECORD_KIND  # noqa: E402

PIPELINE = "crm_pipeline:opportunity-pipeline"
NAME = "UFA opportunity-pipeline"
STAGES = ["New", "Registered", "Qualified", "Booked", "Attended", "Won", "Lost"]
SETTINGS = {"GOHIGHLEVEL_API_KEY": "made-up-access-value", "GOHIGHLEVEL_LOCATION_ID": "location-a",
            "MISSION_CONTROL_URL": "http://127.0.0.1:9", "MC_API_TOKEN": "made-up-board-value"}


def gate_values(approvals, client_id, run_id, approval_id):
    """The planted yes as the approvals part gives it to Skill 44: under Command Center's minted id."""
    approval = approvals.read(client_id, approval_id)
    if approval is None or approval["run_id"] != run_id:
        raise interfaces.NotAuthorized("there is no such approval for this client and campaign")
    if approval["status"] != "approved":
        raise interfaces.NotAuthorized(f"the approval is {approval['status']}; a write needs the owner's current yes")
    request = approval["request"]
    return {"approval_id": "minted-" + approval_id, "action": request["action"],
            "object_key": request["object"]["id"],
            "plan_sha256": plan_sha256(approval["client_id"], approval["location_id"], approval["run_id"], request),
            "scope": None}


class Location:
    """One Convert & Flow location behind `caf`. `fault` is what goes wrong with the next pipeline write."""

    def __init__(self, location_id="location-a"):
        self.location_id, self.calls, self.writes, self.fault, self.raw, self.made = location_id, [], [], None, {}, 0
        self.lists = {name: [] for name in ("pipelines", "tags", "customFields", "customValues", "forms", "workflows")}
        self.on_write = lambda: None

    def add(self, kind, name, **more):
        self.made += 1
        row = {"id": f"{kind}-{self.made}", "name": name, "locationId": self.location_id, **more}
        self.lists[kind].append(row)
        return row

    def pipeline(self, name, stages=STAGES):
        return self.add("pipelines", name, stages=[{"id": f"s{i}", "name": s, "position": i} for i, s in enumerate(stages)])

    def __call__(self, argv, environment, folder, input_text, timeout_seconds):
        assert argv[0] == "bash" and argv[1].endswith("tools/engine/caf") and argv[2] == "--json" and argv[3] == "--location-id", argv
        words = argv[5:]
        self.calls.append(words)
        if words[:2] == ["pipelines", "create"]:
            return self._create(argv[4], words[2:], environment)
        key = {("opportunities", "pipelines"): "pipelines", ("locations", "tags"): "tags", ("locations", "custom-fields"): "customFields",
               ("locations", "custom-values"): "customValues", ("forms", "list"): "forms", ("workflows", "list"): "workflows"}[tuple(words[:2])]
        rows = self.lists[key]
        if "--offset" in words:
            start = int(words[words.index("--offset") + 1])
            rows = rows[start:start + int(words[words.index("--limit") + 1])]
        return self._say(self.raw.get(key, {key: rows}))

    def _create(self, location_id, words, environment):
        self.on_write()
        name = words[words.index("--name") + 1]
        stages = [words[i + 1] for i, word in enumerate(words) if word == "--stage"]
        self.writes.append({"location_id": location_id, "name": name, "stages": stages, "environment": environment})
        fault, self.fault = self.fault, None
        if fault == "refused":
            return {"exit_code": 1, "output": "", "error_output": "SAFETY GATE: WRITE REFUSED", "timed_out": False}
        if fault != "lost":
            row = self.pipeline(name, stages)
        if fault in ("lost", "made_no_answer"):
            return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}
        return self._say({"id": row["id"], "name": name, "stages": stages, "verified": True})

    @staticmethod
    def _say(value):
        return {"exit_code": 0, "output": json.dumps(value), "error_output": "", "timed_out": False}


class World(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now, self.here = stand_ins.Clock(), Location()
        database = str(Path(folder.name) / "store.db")
        self.host = stand_ins.OpenClawHostStandIn(Path(folder.name) / "workspace", settings=SETTINGS, child=self.here,
                                                  skills={44: "skills/44"}, connect=lambda: StoreConnector().connect(database))
        self.store = Store(host=self.host, now=self.now)
        self.addCleanup(self.store._conn.close)
        for name in ("binding", "campaign"):
            self.store.put(name, contract_tests.example(name))
        self.approvals = stand_ins.ApprovalsStandIn(now=self.now)
        self.approvals.read_for_write_gate = lambda client_id, run_id, approval_id: gate_values(self.approvals, client_id, run_id, approval_id)
        self.authority = Authority(self.approvals, self.store, self.now)
        self.number = 0
        self.module = self.new_module()

    def new_module(self, manifest=None):
        return SnapshotBindings(host=self.host, store=self.store, authority=self.authority, now=self.now, manifest=manifest,
                                access=Access(self.store, host=self.host, now=self.now))

    # ---- the three actions ----------------------------------------------------------------------------
    def command(self, action, target="binding-a", inputs=None, **changes):
        self.number += 1
        return records.new("command", **{**{name: value for name, value in contract_tests.example("command").items() if name != "schema_version"},
                                         "command_id": f"command-{self.number}", "request_key": f"request-{self.number}", "action": action,
                                         "target": target if isinstance(target, dict) else {"kind": "binding", "id": target}, "expected_revision": 0, "inputs": inputs or {}, **changes})

    def do(self, state, action, *args, **more):
        result = records.check("result", self.module.handle(self.command(action, *args, **more)))
        self.assertEqual(state, result["state"], result["message"])
        return result

    def plan(self, given="nothing", **more):
        """`given`: the owner's lists of what no program can list; by default the owner says there is nothing."""
        given = {name: [] for name in GIVEN_BY_OWNER} if given == "nothing" else given
        return self.do("done", "snapshot.plan", inputs={"given": given} if given is not None else {}, **more)["details"]

    def rows(self, planned):
        return {row["logical_id"]: row for row in self.store.get("client-a", PLAN_KIND, planned["plan_id"])["body"]["rows"]}

    def yes(self, request, status="approved"):
        approval_id = f"approval-{self.number}-{len(self.approvals._approvals)}"
        self.approvals.plant(contract_tests.shape("approval", approval_id=approval_id, request=request, status=status))
        return [approval_id]

    def install(self, planned, state="waiting_on_owner", **more):
        more.setdefault("approval_refs", self.yes(planned["approval_request"]))
        return self.do(state, "snapshot.install", planned["plan_id"], **more)

    def load_by_hand(self, rows, status="draft"):
        """The owner does the steps. Returns the lists only the owner can give, as they are now."""
        given = {name: [] for name in GIVEN_BY_OWNER}
        for number, row in enumerate(rows.values()):
            if row["action"] == "create" and row["class"] in given:
                given[row["class"]].append({"id": f"given-{number}", "name": row["name"]})
            elif row["action"] == "create" and row["class"] != "crm_pipeline":
                kind = {"form_template": "forms", "crm_field": "customFields", "custom_value": "customValues", "crm_tag": "tags",
                        "workflow_skeleton": "workflows"}[row["class"]]
                self.here.add(kind, row["name"], **({"status": status, "version": 1} if kind == "workflows" else {}))
        return given

    def installed(self):
        """A finished first install: the pipeline by program, the rest by the owner's hand, all of it bound."""
        planned = self.plan()
        self.install(planned)
        given = self.load_by_hand(self.rows(planned))
        self.plan(given)
        return given

    def record(self):
        return self.store.get("client-a", RECORD_KIND, "location-a")

    def newer(self, stages=("New", "Registered", "Nurtured", "Won", "Lost")):
        """The template's next version: its pipeline has another stage."""
        manifest = snapshot.build_manifest()
        next(entry for entry in manifest["entries"] if entry["class"] == "crm_pipeline")["stages"] = list(stages)
        self.module = self.new_module(manifest)


class TestThePlan(World):
    def test_a_clean_location_gets_every_asset_of_f31_once_and_nothing_is_changed(self):
        planned = self.plan()
        manifest = snapshot.build_manifest()
        rows = self.rows(planned)
        self.assertEqual([f"{entry['class']}:{item}" for entry in manifest["entries"] for item in entry["items"]], list(rows))
        self.assertEqual({"create": len(rows), "reuse": 0, "skip": 0, "conflict": 0}, planned["counts"])
        self.assertEqual("UFA W01 Web capture", rows["workflow_skeleton:W01"]["name"])
        self.assertEqual("ufa-page-version", rows["crm_tag:ufa-page-version"]["name"], "a tag is its own name")
        self.assertEqual([], self.here.writes)
        self.assertIsNone(self.record(), "a plan binds nothing")
        kept = json.loads(self.host.fetch_file("client-a", "run-a", planned["plan_file"]))
        self.assertEqual(planned["plan_id"], kept["plan_id"])
        request = records.check_shape("approval_request", planned["approval_request"])
        self.assertEqual(("automation_write", "snapshot.install", {"kind": "binding", "id": planned["plan_id"]}),
                         (request["kind"], request["action"], request["object"]))

    def test_the_same_work_keeps_its_plan_and_its_yes_and_other_work_gets_another(self):
        first = self.plan()
        self.now.forward(60)
        self.assertEqual((first["plan_id"], first["approval_request"]), (self.plan()["plan_id"], self.plan()["approval_request"]))
        self.here.pipeline("Client sales", STAGES)
        self.assertNotEqual(first["plan_id"], self.plan()["plan_id"])
        self.now.forward(8 * 86400)
        self.here.lists["pipelines"].clear()
        late = self.plan()
        self.assertEqual(first["plan_id"], late["plan_id"])
        self.assertGreater(late["approval_request"]["expires_at"], records.time_text(self.now()), "a request that ran out is made new")

    def test_a_template_that_holds_one_thing_twice_is_refused(self):
        manifest = snapshot.build_manifest()
        manifest["entries"][4]["items"].append("UFA_Page_Version")
        self.module = self.new_module(manifest)
        self.assertEqual("conflict", self.do("refused", "snapshot.plan")["failure_code"])


class TestA1Conflicts(World):
    def reason(self, logical_id, planned):
        row = self.rows(planned)[logical_id]
        return row["action"], row["reason"]

    def test_schema_conflict_same_name_built_differently(self):
        theirs = self.here.pipeline(NAME, ["New", "Won"])
        planned = self.plan()
        self.assertEqual(("conflict", "schema_conflict"), self.reason(PIPELINE, planned))
        self.assertEqual([theirs["id"]], [c["target_id"] for c in planned["conflicts"]])
        self.install(planned)
        self.assertEqual(([], [theirs]), (self.here.writes, self.here.lists["pipelines"]), "what was there is untouched")

    def test_naming_conflict_almost_the_same_name(self):
        self.here.pipeline("ufa_Opportunity Pipeline")
        self.here.add("tags", "UFA Page Version")
        planned = self.plan()
        self.assertEqual(("conflict", "naming_conflict"), self.reason(PIPELINE, planned))
        self.assertEqual(("conflict", "naming_conflict"), self.reason("crm_tag:ufa-page-version", planned))

    def test_one_that_cannot_be_compared_is_never_taken_for_the_same(self):
        self.here.add("workflows", "UFA W01 Web capture", status="published", version=9)
        self.assertEqual(("conflict", "cannot_compare"), self.reason("workflow_skeleton:W01", self.plan()))

    def test_duplicate_import_in_the_target_is_seen_before_and_after_binding(self):
        self.here.pipeline(NAME)
        extra = self.here.pipeline(NAME)
        self.assertEqual(("conflict", "duplicate_in_target"), self.reason(PIPELINE, self.plan()))
        self.here.lists["pipelines"].remove(extra)
        given = self.installed()
        self.here.add("workflows", "UFA W01 Web capture", status="draft", version=1)
        planned = self.plan(given)
        self.assertEqual(("conflict", "duplicate_in_target"), self.reason("workflow_skeleton:W01", planned))
        self.assertEqual(0, planned["counts"]["create"])

    def test_an_import_loaded_twice_by_hand_binds_neither(self):
        planned = self.plan()
        self.install(planned)
        self.load_by_hand(self.rows(planned))
        self.here.add("workflows", "UFA W01 Web capture", status="draft", version=1)
        again = self.plan()
        self.assertEqual(("conflict", "duplicate_in_target"), self.reason("workflow_skeleton:W01", again))
        self.assertNotIn("workflow_skeleton:W01", self.record()["body"]["assets"])
        self.assertIn("workflow_skeleton:W01", again["still_open"])

    def test_a_clients_own_pipeline_that_fits_is_reused_and_stays_theirs(self):
        theirs = self.here.pipeline("Client sales", ["Inbox", *STAGES, "Archive"])
        planned = self.plan()
        self.assertEqual(("reuse", "fits"), self.reason(PIPELINE, planned))
        self.install(planned)
        self.assertEqual([], self.here.writes)
        bound = self.record()["body"]["assets"][PIPELINE]
        self.assertEqual((theirs["id"], False), (bound["target_id"], bound["owned"]))
        self.assertEqual(theirs["id"], self.module.mapping("client-a", "location-a")[PIPELINE])

    def test_two_pipelines_that_fit_are_not_chosen_between(self):
        self.here.pipeline("Client sales")
        self.here.pipeline("Client events")
        self.assertEqual(("conflict", "ambiguous_reuse"), self.reason(PIPELINE, self.plan()))

    def test_one_real_thing_never_serves_two_logical_ids(self):
        manifest = snapshot.build_manifest()
        next(entry for entry in manifest["entries"] if entry["class"] == "crm_pipeline")["items"].append("second-pipeline")
        self.module = self.new_module(manifest)
        self.here.pipeline("Client sales")
        planned = self.plan()
        self.assertEqual({("conflict", "same_target")}, {self.reason(i, planned) for i in (PIPELINE, "crm_pipeline:second-pipeline")})

    def test_what_nobody_can_list_or_has_not_listed_is_not_called_missing(self):
        planned = self.plan(given=None)
        rows = self.rows(planned)
        self.assertEqual({"not_readable"}, {r["reason"] for r in rows.values() if r["class"] in GIVEN_BY_OWNER})
        self.assertTrue(all(r["action"] == "create" for r in rows.values() if r["class"] not in GIVEN_BY_OWNER))

    def test_an_answer_that_is_not_a_list_is_never_read_as_an_empty_one(self):
        for raw in ({"message": "ok"}, {"pipelines": None}, {"pipelines": [{"id": "x"}]}, "nothing"):
            self.here.raw["pipelines"] = raw
            with self.subTest(raw=raw):
                self.assertEqual("check_failed", self.do("failed", "snapshot.plan")["failure_code"])

    def test_a_long_list_of_forms_is_read_to_its_end(self):
        for number in range(150):
            self.here.add("forms", f"Client form {number}")
        self.here.add("forms", "UFA event-form")
        self.assertEqual(("conflict", "cannot_compare"), self.reason("form_template:event-form", self.plan()))
        self.here.raw["forms"] = {"forms": self.here.lists["forms"][:100]}  # a provider that gives page one for ever
        self.assertEqual(("conflict", "list_incomplete"), self.reason("form_template:event-form", self.plan()))


class TestA1WrongDestination(World):
    def test_a_location_the_client_is_not_bound_to_is_refused_before_anything_is_read(self):
        for change in ({"location_id": "location-b"}, {"client_id": "client-b"}, {"binding_id": "binding-b"}, {"workspace_id": "workspace-b"}):
            with self.subTest(change=change):
                self.assertEqual("not_authorized", self.do("refused", "snapshot.plan", **change)["failure_code"])
        self.assertEqual([], self.here.calls)

    def test_a_list_that_comes_from_another_location_stops_the_plan(self):
        self.here.location_id = "location-b"
        self.here.add("tags", "somebody-elses-tag")
        self.assertEqual("conflict", self.do("refused", "snapshot.plan")["failure_code"])
        self.assertIsNone(self.record())

    def test_every_read_and_write_names_the_clients_own_location(self):
        self.install(self.plan())
        self.assertEqual(["location-a"], [write["location_id"] for write in self.here.writes])
        self.assertEqual({"location-a"}, {child["argv"][4] for child in self.host.children})

    def test_a_plan_is_for_one_campaign_and_a_yes_for_one_location(self):
        planned = self.plan()
        self.store.put("campaign", contract_tests.example("campaign", run_id="run-b"))
        self.assertEqual("missing_prerequisite", self.install(planned, "refused", run_id="run-b")["failure_code"])
        self.approvals.plant(contract_tests.shape("approval", approval_id="other-place", location_id="location-b", request=planned["approval_request"]))
        self.assertEqual("not_authorized", self.install(planned, "refused", approval_refs=["other-place"])["failure_code"])
        self.assertEqual([], self.here.writes)

    def test_another_clients_record_is_never_read(self):
        self.installed()
        self.assertIsNone(self.module.mapping("client-b", "location-a"))
        self.assertIsNone(self.module.mapping("client-a", "location-b"))


class TestA1Customizations(World):
    """Three ways: what was installed, what is there now, and what the template says today."""

    def setUp(self):
        super().setUp()
        self.given = self.installed()
        self.mine = self.here.lists["pipelines"][0]

    def row(self, logical_id=PIPELINE):
        return self.rows(self.plan(self.given))[logical_id]

    def test_an_edit_the_client_made_stays(self):
        self.mine["stages"].append({"name": "Client stage", "position": 9})
        self.assertEqual(("skip", "kept_client_edit"), (self.row()["action"], self.row()["reason"]))
        workflow = self.here.lists["workflows"][3]
        workflow["version"] = 2
        self.assertEqual("kept_client_edit", self.row("workflow_skeleton:W04")["reason"])
        workflow.update(version=1, name="Our own registration")
        self.assertEqual("kept_client_edit", self.row("workflow_skeleton:W04")["reason"], "a new name is an edit too")

    def test_an_edit_and_a_newer_template_is_a_conflict_and_nothing_is_overwritten(self):
        self.mine["stages"].append({"name": "Client stage", "position": 9})
        before = copy.deepcopy(self.here.lists)
        self.newer()
        self.assertEqual(("conflict", "client_edit"), (self.row()["action"], self.row()["reason"]))
        self.assertEqual(before, self.here.lists)

    def test_a_clients_edit_that_already_has_the_new_version_needs_nothing(self):
        self.mine["stages"].insert(2, {"name": "Nurtured", "position": 1})
        self.newer()
        self.assertEqual("already_current", self.row()["reason"])

    def test_what_cannot_be_shown_unchanged_is_not_replaced(self):
        manifest = snapshot.build_manifest()
        manifest["workflows"][0]["sha256"] = "0" * 64
        self.module = self.new_module(manifest)
        self.here.lists["workflows"][0].pop("version")
        self.assertEqual(("conflict", "client_edit"), (self.row("workflow_skeleton:W01")["action"], self.row("workflow_skeleton:W01")["reason"]))

    def test_what_the_client_removed_is_not_put_back_by_itself(self):
        self.here.lists["pipelines"].clear()
        self.assertEqual(("conflict", "removed_in_target"), (self.row()["action"], self.row()["reason"]))
        self.here.pipeline(NAME)
        self.assertEqual("reuse", self.row()["action"], "one the client made again is used, not doubled")

    def test_what_the_new_template_leaves_out_stays(self):
        manifest = snapshot.build_manifest()
        manifest["entries"] = [entry for entry in manifest["entries"] if entry["class"] != "crm_pipeline"]
        self.module = self.new_module(manifest)
        self.assertEqual(("skip", "left_out_of_template"), (self.row()["action"], self.row()["reason"]))


class TestTheInstall(World):
    def test_nothing_changes_without_the_owners_yes_for_this_very_plan(self):
        planned = self.plan()
        other = dict(planned["approval_request"], object={"kind": "binding", "id": "snapshot-plan:another"})
        for refs in ([], self.yes(planned["approval_request"], "pending"), self.yes(planned["approval_request"], "revoked"), self.yes(other)):
            with self.subTest(refs=refs):
                result = self.install(planned, "refused", approval_refs=refs)
                self.assertEqual(("not_authorized", "after_owner"), (result["failure_code"], result["retry"]))
        self.assertEqual(([], None), (self.here.writes, self.record()))

    def test_the_yes_is_asked_for_again_as_each_write_acts(self):
        planned = self.plan()
        refs = self.yes(planned["approval_request"])
        asked, check = [], self.authority.check

        def taken_back_after_one(*args, **more):
            asked.append(args)
            if len(asked) == 2:
                self.approvals.plant({**self.approvals.read("client-a", refs[0]), "status": "revoked"})
            return check(*args, **more)
        self.authority.check = taken_back_after_one
        self.assertEqual("not_authorized", self.install(planned, "refused", approval_refs=refs)["failure_code"])
        self.assertEqual((2, []), (len(asked), self.here.writes))

    def test_the_pipeline_is_made_and_bound_and_the_rest_is_exact_steps(self):
        planned = self.plan()
        refs = self.yes(planned["approval_request"])
        result = self.install(planned, approval_refs=refs)
        details, write = result["details"], self.here.writes[0]
        self.assertEqual((NAME, STAGES), (write["name"], write["stages"]))
        self.assertEqual({PIPELINE: self.here.lists["pipelines"][0]["id"]}, details["bound"])
        self.assertEqual(1 + 26, len(details["by_hand"]), "first the capture that is still to do, then one step for each of the others")
        self.assertIn("capture only the allowlisted objects", details["by_hand"][0])
        self.assertTrue(any("ufa-payment-complete comes into being on first use" in step for step in details["by_hand"]))
        environment = write["environment"]
        self.assertEqual(("snapshot.install", planned["plan_id"], "true"),
                         (environment["CAF_WRITE_ACTION"], environment["CAF_OBJECT_KEY"], environment["CAF_DRAFT_ONLY"]))
        self.assertEqual(snapshot.digest({"client_id": "client-a", "location_id": "location-a", "run_id": "run-a", "request": planned["approval_request"]}),
                         environment["CAF_PLAN_SHA256"], "the plan digest the approval bridge binds")
        self.assertEqual("minted-" + refs[0], environment["CAF_APPROVAL_ID"], "the minted id the gate looks up, not the request id")
        self.assertNotIn("made-up-access-value", json.dumps(result) + json.dumps(self.record()))

    def test_what_was_loaded_by_hand_is_found_bound_and_its_switch_read(self):
        planned = self.plan()
        self.install(planned)
        given = self.load_by_hand(self.rows(planned), status="published")
        after = self.plan(given)
        body = self.record()["body"]
        self.assertEqual((27, {}, []), (len(body["assets"]), body["pending"], after["still_open"]))
        self.assertTrue(all(bound["owned"] for bound in body["assets"].values()))
        self.assertEqual([f"workflow_skeleton:W0{n}" for n in range(1, 9)], after["switched_on"])
        for row in self.here.lists["workflows"]:
            row["status"] = "draft"
        self.assertEqual([], self.plan(given)["switched_on"])

    def test_how_things_were_is_kept_first_and_every_earlier_binding_stays(self):
        self.here.pipeline("Client sales", ["New"])
        first = self.install(self.plan())["details"]
        before = json.loads(self.host.fetch_file("client-a", "run-a", first["before_file"]))
        self.assertIsNone(before["binding"])
        self.assertEqual(["Client sales"], [row["name"] for row in before["inventory"]["crm_pipeline"]["rows"]])
        self.newer()
        rollback = self.install(self.plan())["details"]
        way_back = self.record()["body"]["rollback"]
        self.assertEqual(rollback["before_file"], way_back["before_file"])
        self.assertIn(PIPELINE, self.store.get("client-a", RECORD_KIND, "location-a", revision=way_back["revision"])["body"]["assets"])

    def test_when_that_record_cannot_be_kept_nothing_is_changed(self):
        planned = self.plan()

        def full(*_):
            raise interfaces.NotAvailable("the disk is full")
        self.host.keep_file = full
        self.assertEqual("unavailable", self.install(planned, "refused")["failure_code"])
        self.assertEqual(([], None), (self.here.writes, self.record()))

    def test_a_location_that_changed_since_the_yes_needs_a_new_plan(self):
        planned = self.plan()
        self.here.pipeline("Client sales")
        result = self.install(planned, "refused")
        self.assertEqual(("stale_revision", "after_fresh_diff"), (result["failure_code"], result["retry"]))
        self.assertEqual([], self.here.writes)

    def test_two_installs_at_once_have_one_writer(self):
        planned, inner = self.plan(), []
        second = self.command("snapshot.install", planned["plan_id"], approval_refs=self.yes(planned["approval_request"]))
        self.here.on_write = lambda: inner.append(self.module.handle(second))
        self.install(planned)
        self.assertEqual(["conflict"], [result["failure_code"] for result in inner])
        self.assertEqual(1, len(self.here.writes))


class TestPartlyAppliedWork(World):
    def test_made_but_no_answer_is_found_and_bound_at_once(self):
        self.here.fault = "made_no_answer"
        details = self.install(self.plan())["details"]
        self.assertEqual({PIPELINE: self.here.lists["pipelines"][0]["id"]}, details["bound"])
        self.assertEqual(1, len(self.here.writes))

    def test_no_answer_and_nothing_seen_is_unknown_and_is_looked_at_before_it_is_sent_again(self):
        planned = self.plan()
        self.here.fault = "lost"
        result = self.install(planned, "unknown")
        self.assertEqual(("unknown_outcome", "after_reconcile"), (result["failure_code"], result["retry"]))
        self.assertIn(PIPELINE, self.record()["body"]["pending"])
        late = self.here.pipeline(NAME)  # it arrives after all
        again = self.plan()
        self.assertEqual(late["id"], self.module.mapping("client-a", "location-a")[PIPELINE])
        self.assertEqual("skip", self.rows(again)[PIPELINE]["action"])
        self.assertEqual(1, len(self.here.writes))

    def test_a_refusal_that_cannot_be_checked_is_not_called_a_refusal(self):
        planned = self.plan()
        self.here.fault = "refused"
        self.here.on_write = lambda: self.here.raw.update(pipelines={"message": "try later"})
        self.assertEqual("unknown_outcome", self.install(planned, "unknown")["failure_code"])

    def test_one_that_never_came_into_being_is_made_once_on_the_same_yes(self):
        planned = self.plan()
        refs = self.yes(planned["approval_request"])
        self.here.fault = "refused"
        self.assertEqual("provider_refused", self.install(planned, "failed", approval_refs=refs)["failure_code"])
        again = self.plan()
        self.assertEqual(planned["plan_id"], again["plan_id"])
        self.install(again, approval_refs=refs)
        self.assertEqual((2, 1), (len(self.here.writes), len(self.here.lists["pipelines"])))

    def test_made_but_not_written_down_is_said_to_be_unknown_and_found_by_the_next_plan(self):
        planned = self.plan()
        self.here.on_write = lambda: self.now.forward(3600)  # the lease ran out while it was at work
        self.assertEqual("unknown_outcome", self.install(planned, "unknown")["failure_code"])
        self.here.on_write = lambda: None
        self.plan()
        self.assertEqual(self.here.lists["pipelines"][0]["id"], self.module.mapping("client-a", "location-a")[PIPELINE])


class TestA2OnlyNewlyOwnedCanBeRetired(World):
    def refused(self, *target_ids, why):
        result = self.do("refused", "snapshot.retire", inputs={"target_ids": list(target_ids)})
        self.assertEqual("conflict", result["failure_code"])
        self.assertIn(why, " ".join(result["details"]["not_allowed"].values()))
        self.assertEqual([], (self.record() or {"body": compare.EMPTY})["body"]["retiring"])

    def retire(self, *target_ids):
        asked = self.do("refused", "snapshot.retire", inputs={"target_ids": list(target_ids)})
        self.assertEqual("not_authorized", asked["failure_code"], "it needs a yes of its own")
        return self.do("waiting_on_owner", "snapshot.retire", inputs={"target_ids": list(target_ids)},
                       approval_refs=self.yes(asked["details"]["approval_request"]))["details"]

    def test_what_was_here_before_what_is_reused_and_what_nobody_knows_stays(self):
        theirs, tag = self.here.pipeline("Client sales"), self.here.add("tags", "ufa-page-version")
        other = self.here.add("workflows", "Client workflow", status="published", version=3)
        self.install(self.plan())
        for target_id in (theirs["id"], tag["id"], other["id"], "never-heard-of"):
            with self.subTest(target_id=target_id):
                self.refused(target_id, why="this snapshot did not make it")

    def test_what_the_client_changed_or_may_have_changed_stays(self):
        self.installed()
        mine, workflow = self.here.lists["pipelines"][0], self.here.lists["workflows"][0]
        mine["stages"].append({"name": "Client stage", "position": 9})
        self.refused(mine["id"], why="it was changed here")
        workflow.pop("version")
        self.refused(workflow["id"], why="it cannot be shown to be unchanged")
        self.refused(self.here.lists["forms"][0]["id"], why="it cannot be shown to be unchanged")

    def test_one_that_may_not_go_keeps_all_of_them(self):
        theirs = self.here.pipeline("Client events", ["New"])
        self.installed()
        self.refused(self.here.lists["pipelines"][1]["id"], theirs["id"], why="this snapshot did not make it")

    def test_what_this_snapshot_made_goes_on_a_yes_of_its_own_and_only_when_it_is_gone_is_it_retired(self):
        given = self.installed()
        mine, calls = self.here.lists["pipelines"][0], len(self.here.writes)
        steps = self.retire(mine["id"])["by_hand"]
        self.assertIn(f"Make sure nothing uses {NAME}", steps[0])
        self.assertIn(mine["id"], steps[0])
        self.assertEqual(calls, len(self.here.writes), "no program here deletes anything")
        self.assertIn(PIPELINE, self.record()["body"]["assets"], "it is still there, so it is still bound")
        self.here.lists["pipelines"].clear()
        self.plan(given)
        body = self.record()["body"]
        self.assertNotIn(PIPELINE, body["assets"])
        self.assertEqual(([], [mine["id"]]), (body["retiring"], [entry["target_id"] for entry in body["retired"]]))
        self.do("done", "snapshot.retire", inputs={"target_ids": [mine["id"]]})

    def test_a_yes_to_install_is_no_yes_to_retire(self):
        planned = self.plan()
        refs = self.yes(planned["approval_request"])
        self.install(planned, approval_refs=refs)
        self.assertEqual("not_authorized", self.do("refused", "snapshot.retire", approval_refs=refs, inputs={
            "target_ids": [self.here.lists["pipelines"][0]["id"]]})["failure_code"])

    def test_an_upgrade_keeps_the_old_one_until_it_is_retired_and_retiring_the_new_one_goes_back(self):
        given = self.installed()
        old = self.here.lists["pipelines"][0]
        self.newer()
        self.install(self.plan(given), "done")
        new = self.here.lists["pipelines"][1]
        self.assertEqual((f"{NAME} v2", [old, new]), (new["name"], self.here.lists["pipelines"]), "made beside the old one")
        self.assertEqual([old["id"]], [entry["target_id"] for entry in self.record()["body"]["superseded"]])
        self.retire(new["id"])
        self.here.lists["pipelines"].remove(new)
        self.plan(given)
        self.assertEqual(old["id"], self.module.mapping("client-a", "location-a")[PIPELINE], "the way back")
        self.assertEqual([], self.record()["body"]["superseded"])

    def test_the_old_one_of_an_upgrade_may_go(self):
        given = self.installed()
        old = self.here.lists["pipelines"][0]
        self.newer()
        self.install(self.plan(given), "done")
        self.retire(old["id"])
        self.here.lists["pipelines"].remove(old)
        self.assertEqual(0, self.plan(given)["counts"]["create"])
        self.assertEqual(f"{NAME} v2", self.record()["body"]["assets"][PIPELINE]["name"])


class TestA3ASecondInstallCreatesNothingTwice(World):
    def test_a_second_plan_has_no_creates_with_or_without_the_owners_lists(self):
        given = self.installed()
        before = copy.deepcopy(self.here.lists)
        for lists in (given, None):
            planned = self.plan(lists)
            self.assertEqual({"create": 0, "reuse": 0, "skip": 27, "conflict": 0}, planned["counts"])
            self.assertIsNone(planned["approval_request"], "there is nothing to say yes to")
        revision = self.record()["revision"]
        self.assertEqual("There is nothing to install.", self.install(
            planned, "done", approval_refs=self.yes(self.module._request("snapshot.install", planned["plan_id"], "Nothing.", "Nothing.")))["message"])
        self.assertEqual((before, 1, revision), (self.here.lists, len(self.here.writes), self.record()["revision"]))

    def test_the_same_install_sent_twice_makes_one(self):
        planned = self.plan()
        refs = self.yes(planned["approval_request"])
        self.install(planned, approval_refs=refs)
        self.assertEqual("stale_revision", self.install(planned, "refused", approval_refs=refs)["failure_code"])
        self.assertEqual(1, len(self.here.writes))

    def test_a_second_install_after_half_a_first_one_makes_only_the_rest(self):
        self.install(self.plan())
        planned = self.plan()
        self.assertEqual("skip", self.rows(planned)[PIPELINE]["action"])
        self.install(planned)
        self.assertEqual((1, 1), (len(self.here.writes), len(self.here.lists["pipelines"])))

    def test_even_with_the_binding_record_lost_nothing_is_made_twice(self):
        self.installed()
        self.store = Store(host=stand_ins.OpenClawHostStandIn(self.host.folder, connect=lambda: StoreConnector().connect(":memory:")), now=self.now)
        self.addCleanup(self.store._conn.close)
        self.store.put("binding", contract_tests.example("binding"))
        self.module = self.new_module()
        planned = self.plan(given=None)
        self.assertEqual((0, 4), (planned["counts"]["create"], planned["counts"]["reuse"]), "the pipeline and the three tags are recognised")

    def test_an_upgrade_is_planned_once(self):
        given = self.installed()
        self.newer()
        planned = self.plan(given)
        self.assertEqual({"create": 1, "reuse": 0, "skip": 26, "conflict": 0}, planned["counts"])
        self.assertEqual(("new_version", f"{NAME} v2"), tuple(self.rows(planned)[PIPELINE][name] for name in ("reason", "name")))
        self.install(planned, "done")
        self.assertEqual({"create": 0, "reuse": 0, "skip": 27, "conflict": 0}, self.plan(given)["counts"])

    def test_an_upgrade_the_owner_loads_by_hand_is_bound_beside_the_old_one(self):
        given, old = self.installed(), self.here.lists["workflows"][0]
        manifest = snapshot.build_manifest()
        manifest["workflows"][0]["sha256"] = "0" * 64
        self.module = self.new_module(manifest)
        planned = self.plan(given)
        self.assertEqual((1, "UFA W01 Web capture v2"), (planned["counts"]["create"], self.rows(planned)["workflow_skeleton:W01"]["name"]))
        self.install(planned)
        new = self.here.add("workflows", "UFA W01 Web capture v2", status="draft", version=1)
        self.assertEqual(0, self.plan(given)["counts"]["create"])
        self.assertEqual(new["id"], self.module.mapping("client-a", "location-a")["workflow_skeleton:W01"])
        self.assertEqual([old["id"]], [entry["target_id"] for entry in self.record()["body"]["superseded"]])


class TestTheDoor(World):
    def test_it_is_a_module_and_refuses_what_is_not_its_own(self):
        self.assertEqual([], contract_tests.missing_parts(self.module, interfaces.Module))
        result = self.module.handle(contract_tests.command("page.install"))
        self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]))
        for action, inputs in (("snapshot.plan", {"given": {"crm_tag": []}}), ("snapshot.retire", {}), ("snapshot.install", {"force": True})):
            with self.subTest(action=action), self.assertRaises(records.ContractError):
                self.module.handle(self.command(action, inputs=inputs))
        self.assertEqual([], self.here.calls)

    def test_skill_44_out_of_reach_says_so_and_changes_nothing(self):
        self.host.skills.clear()
        self.assertEqual("unavailable", self.do("failed", "snapshot.plan")["failure_code"])
        self.assertIsNone(self.record())

    def test_through_the_real_dispatcher_from_plan_to_the_owners_yes_to_install(self):
        dispatcher = Dispatcher(self.store, self.now, host=self.host, authority=self.authority, modules=[self.approvals])
        self.module.register(dispatcher)
        given = {name: [] for name in GIVEN_BY_OWNER}
        planned = dispatcher.submit(self.command("snapshot.plan", inputs={"given": given}, expected_revision=1))
        self.assertEqual("done", planned["state"], planned["message"])
        request = planned["details"]["approval_request"]
        asked = dispatcher.submit(self.command("approval.ask", request["object"]["id"], {"request": request}))
        approval_id = asked["details"]["approval_id"]
        act = ({"kind": "approval", "id": approval_id}, {"approval_id": approval_id})
        self.assertEqual("refused", dispatcher.submit(self.command("approval.act", *act))["state"])
        self.approvals.owner_decides("client-a", approval_id, "approved")
        for _ in range(2):
            result = dispatcher.submit(self.command("approval.act", *act))
            self.assertEqual("waiting_on_owner", result["state"], result["message"])
        self.assertEqual(1, len(self.here.writes), "one yes, one install")

    def test_every_caf_command_it_uses_is_one_skill_44_really_has(self):
        self.install(self.plan())
        source = SKILL.parent / "44-convert-and-flow-operator/tools/engine/cli_anything/gohighlevel/gohighlevel_cli.py"
        real, groups = {}, {}
        for node in ast.parse(source.read_text(encoding="utf-8")).body:
            for mark in node.decorator_list if isinstance(node, ast.FunctionDef) else ():
                if isinstance(mark, ast.Call) and isinstance(mark.func, ast.Attribute) and isinstance(mark.func.value, ast.Name):
                    name = mark.args[0].value if mark.args else node.name
                    if mark.func.attr == "group":
                        groups[node.name] = name
                    elif mark.func.attr == "command":
                        real[(groups.get(mark.func.value.id), name)] = {
                            text.value for other in node.decorator_list if isinstance(other, ast.Call) for text in other.args if isinstance(text, ast.Constant)}
        for words in self.here.calls:
            with self.subTest(words=words[:2]):
                self.assertIn(tuple(words[:2]), real)
                self.assertLessEqual({word for word in words if word.startswith("--")}, real[tuple(words[:2])])


if __name__ == "__main__":
    unittest.main()
