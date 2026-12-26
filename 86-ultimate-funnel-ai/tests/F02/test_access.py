"""F02-A1 to F02-A5: client binding and the capability report."""
import copy
import importlib.util
import json
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAvailable  # noqa: E402
from ufa.core.store import Store, StoreConnector  # noqa: E402
from ufa.adapters.access import access as access_module  # noqa: E402
from ufa.adapters.access import host as host_module  # noqa: E402
from ufa.adapters.access import providers  # noqa: E402

FRESH = "2026-12-22T14:30:00Z"
OLD = "2026-12-01T00:00:00Z"
RUN_VIEW = tables.examples()["shapes"]["run_view"]
CAPABILITY_PROBE = Path(__file__).resolve().parents[3] / "06-ghl-install-pages" / "tools" / "capability_probe.py"
# Stands beside Skill 6's own ghl_funnels_read.py and plays its access and the network: one page of one funnel, for the
# location asked about, with the access it was given in a field nobody needs.
PLAYED_GHL_MEDIA = '''
import io, json, os, urllib.parse, urllib.request
GHL_SERVICES_ORIGIN = "https://services.example.test"
def resolve_location_pit():
    return os.environ["GOHIGHLEVEL_API_KEY"]
class Answer(io.BytesIO):
    def getcode(self):
        return 200
def urlopen(request, timeout=None):
    if request.get_method() != "GET" or request.data is not None:
        raise RuntimeError("only a read is allowed")
    asked = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request.full_url).query))
    row = {"_id": "funnel-1", "locationId": asked["locationId"], "domainId": "domain-1", "deleted": False, "note": "played-" + request.get_header("Authorization")}
    return Answer(json.dumps({"funnels": [row], "count": 1, "traceId": "trace-1"}).encode())
urllib.request.urlopen = urlopen
_open_keyed = urlopen
'''


def binding_record(**changes):
    return {**copy.deepcopy(tables.examples()["contracts"]["binding"]), **changes}


def two_bindings():
    """Two clients with the same location name, brand, domain and even the same location id."""
    return (binding_record(client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                           binding_id="binding-a", location_name="Example Company", brand_id="brand-a",
                           domain="www.example.com"),
            binding_record(client_id="client-b", workspace_id="workspace-b", location_id="location-a",
                           binding_id="binding-b", location_name="Example Company", brand_id="brand-a",
                           domain="www.example.com"))


def store_of(*bindings):
    store = stand_ins.StoreStandIn()
    for record in bindings:
        store.put("binding", record)
    return store


def view_for(client_id, run_id, *, after=None, location_id=None):
    return copy.deepcopy(RUN_VIEW) if client_id == "client-a" else None


def probe_yes(client_id, location_id, binding):
    return {"page.install": {"allowed": True, "last_proof_at": FRESH}}


def domain_yes(client_id, location_id, binding):
    return {"connected": "yes", "how_read": "Read from the funnel record through Skill 29's funnels read."}


def make_access(store=None, **overrides):
    settings = dict(store=store_of(*two_bindings()) if store is None else store, host=None,
                    now=stand_ins.Clock(), probe=probe_yes, domain_reader=domain_yes, view_reader=view_for,
                    prereq_reader=lambda client, location, binding: [])
    settings.update(overrides)
    return access_module.Access(**settings)


def probe_report(home, *, browser):
    """What Skill 6's own run_probe() answers, with every program it asks for played: agent-browser or nothing."""
    spec = importlib.util.spec_from_file_location("f02_capability_probe", CAPABILITY_PROBE)
    skill6 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(skill6)

    def runner(argv, **more):
        here = browser and "agent-browser" in argv
        return types.SimpleNamespace(returncode=0 if here else 1, stdout="/bin/agent-browser 0.27.0" if here else "", stderr="")
    return skill6.run_probe(runner=runner, env={"HOME": str(home)}, now=FRESH, sys_root=str(home))


def funnel(number, **fields):
    return {"id": f"funnel-{number}", "locationId": "location-a", "name": "Example Funnel", **fields}


def child_answer(value=None, **changes):
    return {"exit_code": 0, "output": json.dumps({"ok": True, "value": value}), "error_output": "", "timed_out": False, **changes}


def op(report, name):
    return next(item for item in report["operations"] if item["operation"] == name)


class TestAccessModule(contract_tests.CONTRACT_TESTS["access"], unittest.TestCase):
    """The real module passes the same contract test class the F01 stand-in passes."""

    def make_ready(self):
        return make_access()


class TestBindingScope(unittest.TestCase):
    def test_a1_two_clients_cannot_share_a_lookup_through_a_name_alone(self):
        access = make_access()
        a = access.binding("client-a", "binding-a")
        b = access.binding("client-b", "binding-b")
        self.assertEqual(("client-a", "client-b"), (a["client_id"], b["client_id"]))
        self.assertEqual((a["location_name"], b["location_name"]), ("Example Company", "Example Company"))
        self.assertEqual(a["location_id"], b["location_id"])
        for client, wanted in (("client-b", "binding-a"), ("client-a", "binding-b"), ("client-c", "binding-a")):
            self.assertIsNone(access.binding(client, wanted), (client, wanted))
            self.assertIsNone(access.report(client, wanted), (client, wanted))
        self.assertEqual("client-a", access.report("client-a", "binding-a")["client_id"])
        self.assertEqual("client-b", access.report("client-b", "binding-b")["client_id"])
        for method in ("binding_by_name", "binding_by_location_name", "find_binding_by_name", "lookup"):
            self.assertFalse(hasattr(access, method), method)

    def test_a2_reads_writes_and_cache_keys_use_the_same_scope(self):
        access = make_access(probe=lambda client, location, binding: {"page.install": {"allowed": True}})
        self.assertEqual(FRESH, access.remember_proof("client-a", "binding-a", "page.install", FRESH))
        report_a = access.report("client-a", "binding-a")
        self.assertEqual(("available", FRESH), (op(report_a, "page.install")["state"], op(report_a, "page.install")["last_proof_at"]))
        report_b = access.report("client-b", "binding-b")
        self.assertEqual(("unknown", None), (op(report_b, "page.install")["state"], op(report_b, "page.install")["last_proof_at"]),
                         "the same location id does not share a client's proof")
        self.assertEqual(report_a, access.cached_report("client-a", "location-a", "binding-a"))
        self.assertEqual(report_b, access.cached_report("client-b", "location-a", "binding-b"))
        self.assertIsNone(access.cached_report("client-b", "location-a", "binding-a"))
        self.assertIsNone(access.cached_report("client-a", "location-b", "binding-a"))
        for client in ("client-a", "client-b"):
            key = access_module.cache_key(client, "location-a", "binding-a")
            self.assertTrue(key.startswith(access_module.scope_key(client, "location-a") + "|"), key)
        self.assertNotEqual(access_module.cache_key("client-a", "location-a", "binding-a"),
                            access_module.cache_key("client-b", "location-a", "binding-a"))
        with self.assertRaises(access_module.Refusal):
            access.remember_proof("client-b", "binding-a", "page.install", FRESH)
        with self.assertRaises(access_module.Refusal):
            access.remember_proof("client-a", "binding-a", "not.an.action", FRESH)
        with self.assertRaises(access_module.Refusal):
            access.remember_proof("client-a", "binding-a", "page.install", "yesterday")
        newer = "2026-12-22T14:31:00Z"
        access.remember_proof("client-a", "binding-a", "page.install", newer)
        self.assertIsNone(access.cached_report("client-a", "location-a", "binding-a"), "this scope's cache is dropped")
        self.assertIsNotNone(access.cached_report("client-b", "location-a", "binding-b"), "another client's cache stays")
        self.assertEqual(newer, op(access.report("client-a", "binding-a"), "page.install")["last_proof_at"])
        access.add_binding(binding_record(client_id="client-c", workspace_id="workspace-c", location_id="location-c",
                                          binding_id="binding-c"))
        self.assertIsNone(access.binding("client-a", "binding-c"))
        self.assertEqual("client-c", access.binding("client-c", "binding-c")["client_id"])
        with self.assertRaises(records.ImplicitDefaultAccount):
            access.add_binding(binding_record(client_id="client-a", binding_id="binding-d", workspace_id="default"))
        self.assertIsNone(access.binding("client-a", "binding-d"))
        for blank in ("", None):
            with self.assertRaises(NoClient):
                access_module.scope_key(blank, "location-a")
            with self.assertRaises(NoClient):
                access_module.cache_key(blank, "location-a", "binding-a")
            with self.assertRaises(NoClient):
                access.binding(blank, "binding-a")
            with self.assertRaises(NoClient):
                access.report(blank, "binding-a")
            with self.assertRaises(NoClient):
                access.run_view(blank, "run-a")


class TestReportRows(unittest.TestCase):
    def test_allowed_operations_are_resolved_one_by_one_with_last_proof_and_next_step(self):
        binding = binding_record(permitted_operations=["page.install", "page.publish", "ads.launch", "ads.read_delivery",
                                                       "follow_up.write"])
        access = make_access(store=store_of(binding), probe=lambda client, location, b: {
            "page.install": {"allowed": True, "last_proof_at": FRESH},
            "page.publish": {"allowed": False, "next_step": "Refused by the account: the token has no publish scope."},
            "ads.launch": {"allowed": True, "last_proof_at": OLD},
            "ads.read_delivery": {"allowed": None, "next_step": "Ask the owner to run one read for this location."},
        })
        report = records.check_shape("access_report", access.report("client-a", "binding-a"))
        states = {name: (op(report, name)["state"], op(report, name)["last_proof_at"]) for name in (
            "page.install", "page.publish", "ads.launch", "ads.read_delivery", "follow_up.write", "ads.propose")}
        self.assertEqual({"page.install": ("available", FRESH), "page.publish": ("blocked", None),
                          "ads.launch": ("stale", OLD), "ads.read_delivery": ("unknown", None),
                          "follow_up.write": ("unknown", None), "ads.propose": ("blocked", None)}, states)
        self.assertIsNone(op(report, "page.install")["next_step"])
        self.assertIn("Refused by the account", op(report, "page.publish")["next_step"])
        self.assertIn("Re-check", op(report, "ads.launch")["next_step"])
        self.assertIn("one read", op(report, "ads.read_delivery")["next_step"])
        self.assertTrue(op(report, "follow_up.write")["next_step"])
        self.assertIn("not permitted", op(report, "ads.propose")["next_step"])
        self.assertEqual(len(tables.actions()), len(report["operations"]))

    def test_a3_secret_values_never_enter_results(self):
        token = "pit-00000000-0000-0000-0000-000000000000"
        bearer = "bearer-should-not-leak-9731"
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        home = folder / "home"
        home.mkdir()
        host = host_module.OpenClawHost(folder / "ws", home=home,
                                        settings={"GOHIGHLEVEL_API_KEY": token, "UFA_TEST_SETTING": "only-for-the-child-7431"})
        self.assertNotIn(token, repr(host))
        access = make_access(host=host,
                             probe=lambda *a: {"page.install": {"allowed": False,
                                                                "next_step": f"Refused: Authorization: Bearer {bearer} key {token}"}},
                             domain_reader=lambda *a: {"connected": "yes",
                                                       "how_read": f"Read with {token} and Bearer {bearer}"},
                             prereq_reader=lambda *a: [f"Missing prerequisite: key {token} rejected."],
                             view_reader=lambda client, run_id, **kw: {**copy.deepcopy(RUN_VIEW),
                                                                       "events": [{"token": "raw-9071"}]})
        report = access.report("client-a", "binding-a", run_id="run-a")
        self.assertIsNone(access.run_view("client-a", "run-a"), "a view carrying a secret is refused, not returned")
        blob = json.dumps(report) + json.dumps(access.binding("client-a", "binding-a")) + json.dumps(
            access.run_view("client-a", "run-a"))
        for secret in (token, bearer, "raw-9071", "pit-0000", "Bearer bearer"):
            self.assertNotIn(secret, blob, secret)
        self.assertIn("[hidden]", json.dumps(report))
        self.assertFalse(report["app"]["turned_on"])
        broken = binding_record(client_id="client-d", binding_id="binding-d")
        broken["api_key"] = "x"
        with self.assertRaises(records.ContractError):
            access.add_binding(broken)
        self.assertIsNone(access.binding("client-a", "binding-d"))

    def test_a4_the_app_comes_from_the_funnel_runs_read_route(self):
        on = {**copy.deepcopy(RUN_VIEW), "app": True, "open_path": "/funnel-runs/run-a"}
        access = make_access(view_reader=lambda client, run_id, **kw: copy.deepcopy(on))
        report = access.report("client-a", "binding-a", run_id="run-a")
        self.assertEqual({"turned_on": True, "open_path": "/funnel-runs/run-a"}, report["app"])
        self.assertEqual("available", report["command_center"])
        self.assertNotIn("Command Center view unavailable", report["flags"])
        off = make_access(view_reader=lambda client, run_id, **kw: {**copy.deepcopy(RUN_VIEW), "app": False})
        answer = off.report("client-a", "binding-a")
        self.assertEqual({"turned_on": False, "open_path": "/funnel-runs/run-a"}, answer["app"])
        self.assertEqual("available", answer["command_center"])

    def test_a4_a_missing_answer_or_an_older_command_center_reads_as_not_turned_on_never_an_error(self):
        def older(client, run_id, **kw):
            raise providers.RouteMissing("not found")
        for label, reader in (("no answer", lambda client, run_id, **kw: None), ("older", older),
                              ("unreachable", lambda client, run_id, **kw: (_ for _ in ()).throw(RuntimeError("down"))),
                              ("old shape", lambda client, run_id, **kw: {"mode": "do_it_for_me"})):
            access = make_access(view_reader=reader)
            report = records.check_shape("access_report", access.report("client-a", "binding-a"))
            self.assertEqual({"turned_on": False, "open_path": None}, report["app"], label)
            self.assertEqual("unavailable", report["command_center"], label)
            self.assertIn("Command Center view unavailable", report["flags"], label)
            self.assertIsNone(access.run_view("client-a", "run-a"), label)

    def test_a5_domain_yes_no_unknown_with_how_read_and_the_setup_step(self):
        cases = (
            ("yes", lambda *a: {"connected": "yes", "how_read": "Read from the funnel record through Skill 29's funnels read."},
             "Read from the funnel record through Skill 29's funnels read.", None),
            ("no", lambda *a: {"connected": "no", "how_read": "Skill 6's split recipe refused: Please add a domain in the settings to see your Funnel live!"},
             "Skill 6's split recipe refused", access_module.CONNECT_DOMAIN_STEP),
            ("unknown", lambda *a: {"connected": "unknown", "how_read": "caf answered nothing about the funnel."},
             "caf answered nothing", access_module.CONNECT_DOMAIN_STEP),
            ("unknown", lambda *a: (_ for _ in ()).throw(RuntimeError("read failed")), "could not be read", access_module.CONNECT_DOMAIN_STEP),
            ("unknown", lambda *a: {"connected": "maybe"}, "could not be read", access_module.CONNECT_DOMAIN_STEP),
        )
        for wanted, reader, how, step in cases:
            access = make_access(domain_reader=reader)
            report = records.check_shape("access_report", access.report("client-a", "binding-a"))
            self.assertEqual(wanted, report["domain"]["connected"])
            self.assertIn(how, report["domain"]["how_read"])
            self.assertEqual(step, report["domain"]["next_step"])
            blob = json.dumps(report).lower()
            self.assertNotIn("no test for this client", blob)
            if wanted in ("no", "unknown"):
                self.assertIn("connect a domain", report["domain"]["next_step"])
                self.assertIn("Convert & Flow's settings", report["domain"]["next_step"])
                self.assertTrue(report["domain"]["how_read"])


class TestTheDefaultReaders(unittest.TestCase):
    """The readers used when a caller names none, over canned child answers; no real probe or funnel read is made here."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def access(self, child, *, skills=None):
        self.host = stand_ins.OpenClawHostStandIn(self.folder, child=child, skills={6: "skills/06"} if skills is None else skills)
        binding = binding_record(permitted_operations=["page.install", "page.publish", "records.read"])
        return access_module.Access(store_of(binding), host=self.host, now=stand_ins.Clock())

    def states(self, access):
        report = records.check_shape("access_report", access.report("client-a", "binding-a"))
        return report, {name: op(report, name)["state"] for name in ("page.install", "page.publish", "records.read", "page.put_back")}

    def skill6(self, funnels):
        """A child that plays both of Skill 6's reads: its probe, and `funnels` for its funnel list."""
        self.asked = []

        def child(argv, environment, folder, input_text, timeout_seconds):
            self.asked.append(json.loads(input_text))
            return child_answer(funnels if self.asked[-1]["op"] == "list_funnels" else probe_report(self.folder, browser=True))
        return child

    def test_the_default_readers_ask_skill6_and_caf(self):
        """The name is the order's. caf has no funnel list, so the funnel record too is read through Skill 6."""
        access = self.access(self.skill6([funnel(1, domainId=""), funnel(2, domainId="domain-1")]))
        access.remember_proof("client-a", "binding-a", "page.install", FRESH)
        report, states = self.states(access)
        self.assertEqual("available", states["page.install"])
        self.assertEqual({"connected": "yes", "how_read": "Read from the funnel record through Skill 6.", "next_step": None}, report["domain"])
        self.assertEqual({"skill_folder": "skills/06", "op": "list_funnels", "args": {"location_id": "location-a"}}, self.asked[-1])

        def raising(*a):
            raise RuntimeError("the child runner broke")
        self.host.child = raising
        report, states = self.states(access)
        self.assertEqual(("unknown", access_module.CONNECT_DOMAIN_STEP), (report["domain"]["connected"], report["domain"]["next_step"]))
        self.assertEqual("unknown", states["page.install"])

    def test_the_funnel_list_says_no_only_when_every_funnel_shows_an_empty_domain(self):
        cases = {
            "all empty": ([funnel(1, domainId=""), funnel(2, domainId=None)], "no", "no funnel of this location has a domain"),
            "field absent": ([funnel(1), funnel(2)], "unknown", "does not say"),
            "one empty, one without the field": ([funnel(1, domainId=""), funnel(2)], "unknown", "does not say"),
            "not a domain id": ([funnel(1, domainId=0), funnel(2, domainId={"id": "domain-1"})], "unknown", "does not say"),
            "blank text": ([funnel(1, domainId="  ")], "unknown", "does not say"),
            "one without the field, one with a domain": ([funnel(1), funnel(2, domainId="domain-1")], "yes", "Read from the funnel record"),
            "no funnel": ([], "unknown", "no funnel yet"),
            "deleted funnel with a domain, live funnel with an empty domain": (
                [funnel(1, domainId="domain-1", deleted=True), funnel(2, domainId="", deleted=False)], "no",
                "no funnel of this location has a domain"),
            "only deleted funnels": ([funnel(1, domainId="domain-1", deleted=True), funnel(2, domainId="", deleted=True)],
                                     "unknown", "no funnel yet"),
            "another location": ([funnel(1, domainId="domain-1", locationId="location-z")], "unknown", "another location"),
            "not a list": ({"funnels": [funnel(1, domainId="domain-1")]}, "unknown", "not readable"),
            "not a funnel": (["domain-1"], "unknown", "not readable"),
        }
        for label, (funnels, connected, how) in cases.items():
            with self.subTest(label):
                report, _ = self.states(self.access(self.skill6(funnels)))
                self.assertEqual(connected, report["domain"]["connected"])
                self.assertIn(how, report["domain"]["how_read"])
                self.assertEqual(None if connected == "yes" else access_module.CONNECT_DOMAIN_STEP, report["domain"]["next_step"])

    def test_a_funnel_list_that_does_not_come_is_unknown_with_the_reason_and_no_secret(self):
        token = "pit-00000000-0000-0000-0000-000000000000"
        good = child_answer([funnel(1, domainId="domain-1")], error_output=f"used {token}")
        refused = json.dumps({"ok": False, "message": f"HTTP 401 for {token}", "value": [funnel(1, domainId="domain-1")]})
        cases = {"timed out": (dict(good, timed_out=True, exit_code=-1), "in time"), "failed": (dict(good, exit_code=1), "could not read"),
                 "refused": (dict(good, output=refused), "could not read"), "nothing": (dict(good, output=""), "not readable"),
                 "no json": (dict(good, output=f"Traceback {token}"), "not readable"), "not an object": (dict(good, output="[]"), "not readable")}
        for label, (answer, how) in cases.items():
            with self.subTest(label):
                host = types.SimpleNamespace(skill_folder=lambda skill: "skills/06", run_child=lambda argv, **more: answer)
                domain = providers.domain_around(host)("client-a", "location-a", {})
                self.assertEqual("unknown", domain["connected"])
                self.assertIn(how, domain["how_read"])
                self.assertNotIn("pit-", json.dumps(domain))
        for host in (None, stand_ins.OpenClawHostStandIn(self.folder, child=self.skill6([funnel(1, domainId="domain-1")]))):
            domain = providers.domain_around(host)("client-a", "location-a", {})
            self.assertEqual("unknown", domain["connected"])
            self.assertIn("Skill 6 is not on this machine", domain["how_read"])
        self.assertEqual([], self.asked, "with no Skill 6 on the machine nothing is started")

    def test_skill6s_own_funnel_list_is_run_for_the_bindings_location_and_hands_back_only_what_is_needed(self):
        """Skill 6's real list_funnels in a real child of the real host; its access and the network are played."""
        home, token = self.folder / "home", "pit-00000000-0000-0000-0000-000000000000"
        tools = home / "skills" / "06-ghl-install-pages" / "tools"
        tools.mkdir(parents=True)
        shutil.copy(CAPABILITY_PROBE.with_name("ghl_funnels_read.py"), tools)
        (tools / "ghl_media.py").write_text(PLAYED_GHL_MEDIA)
        host = host_module.OpenClawHost(self.folder / "ws", home=home, settings={
            "GOHIGHLEVEL_API_KEY": token, "GOHIGHLEVEL_LOCATION_ID": "location-a", "GHL_LOCATION_ID": "location-a"})
        run_child, answers = host.run_child, []
        host.run_child = lambda argv, **more: answers.append(run_child(argv, **more)) or answers[-1]
        for location in ("location-a", "location-z"):
            self.assertEqual({"connected": "yes", "how_read": "Read from the funnel record through Skill 6."},
                             providers.domain_around(host)("client-a", location, {}), location)
            self.assertEqual({"ok": True, "value": [{"locationId": location, "domainId": "domain-1", "deleted": False}]}, json.loads(answers[-1]["output"]))
        bare = host_module.OpenClawHost(self.folder / "ws", home=home, settings={})
        self.assertEqual("unknown", providers.domain_around(bare)("client-a", "location-a", {})["connected"], "no access, no answer")

    def test_the_default_operation_reader_asks_skill6s_own_probe(self):
        asked = []

        def child(argv, environment, folder, input_text, timeout_seconds):
            asked.append(json.loads(input_text))
            return child_answer(probe_report(self.folder, browser=True))
        access = self.access(child)
        report, states = self.states(access)
        self.assertEqual({"skill_folder": "skills/06", "op": "probe", "args": {}}, asked[0])
        self.assertEqual({"page.install": "unknown", "page.publish": "unknown", "records.read": "unknown", "page.put_back": "blocked"},
                         states, "a route on this machine is never a proof")
        self.assertIn("No proof yet", op(report, "page.install")["next_step"])
        access.remember_proof("client-a", "binding-a", "page.install", FRESH)
        access.remember_proof("client-a", "binding-a", "records.read", FRESH)
        report, states = self.states(access)
        self.assertEqual({"page.install": "available", "page.publish": "unknown", "records.read": "unknown", "page.put_back": "blocked"},
                         states, "Skill 6's probe says nothing about records.read, so that one stays unknown")
        self.assertEqual(FRESH, op(report, "page.install")["last_proof_at"])

    def test_a_machine_with_no_browser_for_skill6_blocks_its_operations_and_says_why(self):
        access = self.access(lambda *a: child_answer(probe_report(self.folder, browser=False)))
        access.remember_proof("client-a", "binding-a", "page.install", FRESH)
        report, states = self.states(access)
        self.assertEqual({"page.install": "blocked", "page.publish": "blocked", "records.read": "unknown", "page.put_back": "blocked"}, states)
        self.assertEqual(providers.NO_BROWSER_STEP, op(report, "page.install")["next_step"])

    def test_a_probe_that_cannot_answer_leaves_every_operation_and_the_domain_unknown_without_an_error(self):
        def raising(*a):
            raise RuntimeError("the child runner broke")

        def missing(*a):
            raise NotAvailable("a setting is missing")
        good = child_answer(probe_report(self.folder, browser=True))
        cases = {"raises": raising, "not available": missing, "timed out": lambda *a: dict(good, timed_out=True),
                 "failed": lambda *a: dict(good, exit_code=1), "no json": lambda *a: dict(good, output="Traceback"),
                 "refused": lambda *a: dict(good, output=json.dumps({"ok": False, "message": "no"})),
                 "another shape": lambda *a: child_answer({"operationCapabilities": {"transports": []}}),
                 "routes not a list": lambda *a: child_answer({"operationCapabilities": {"transports": {"browser": {"routes": "agent_browser"}}}})}
        for label, child in cases.items():
            with self.subTest(label):
                report, states = self.states(self.access(child))
                self.assertEqual({"page.install": "unknown", "page.publish": "unknown", "records.read": "unknown", "page.put_back": "blocked"}, states)
                self.assertEqual("unknown", report["domain"]["connected"])
                self.assertEqual({}, providers.operations_around(self.host)("client-a", "location-a", {}))
        self.states(self.access(raising, skills={}))
        self.assertEqual([], self.host.children, "with no Skill 6 on the machine nothing is started")
        self.assertEqual({}, providers.operations_around(None)("client-a", "location-a", {}))


class TestStoredProofs(unittest.TestCase):
    def open_access(self):
        """An Access of a new process: its own store object and its own connection to the one database file."""
        host = types.SimpleNamespace(store_connection=lambda: StoreConnector().connect(str(self.database)))
        store = Store(host=host, now=stand_ins.Clock())
        self.addCleanup(store._conn.close)
        return make_access(store, probe=lambda *a: {"page.install": {"allowed": True}})

    def setUp(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.database = folder / "store.db"

    def proof(self, access, client_id="client-a", binding_id="binding-a"):
        found = op(access.report(client_id, binding_id), "page.install")
        return found["state"], found["last_proof_at"]

    def test_a_proof_survives_a_new_process(self):
        first = self.open_access()
        first.add_binding(two_bindings()[0])
        self.assertEqual(("unknown", None), self.proof(first))
        first.remember_proof("client-a", "binding-a", "page.install", OLD)
        first.remember_proof("client-a", "binding-a", "page.install", FRESH)
        second = self.open_access()
        self.assertEqual(("available", FRESH), self.proof(second))
        self.assertEqual(self.proof(first), self.proof(second))
        newer = "2026-12-22T14:30:01Z"
        second.remember_proof("client-a", "binding-a", "page.install", newer)
        self.assertEqual(newer, self.proof(self.open_access())[1])

    def test_a_stored_proof_stays_with_its_client_its_binding_and_its_location(self):
        first = self.open_access()
        a, b = two_bindings()
        for record in (a, b, {**a, "binding_id": "binding-a2"}):
            first.add_binding(record)
        first.remember_proof("client-a", "binding-a", "page.install", FRESH)
        for access in (first, self.open_access()):
            self.assertEqual(("available", FRESH), self.proof(access))
            self.assertEqual(("unknown", None), self.proof(access, "client-b", "binding-b"))
            self.assertEqual(("unknown", None), self.proof(access, "client-a", "binding-a2"))
        first.add_binding({**a, "revision": 2, "location_id": "location-z"})
        for access in (first, self.open_access()):
            self.assertEqual(("unknown", None), self.proof(access), "a proof made at another location is no proof here")


class TestReads(unittest.TestCase):
    def host(self, *, status=200, body=None):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        home = folder / "home"
        home.mkdir()
        replies = []

        def http(method, url, headers, raw):
            replies.append((method, url))
            return status, copy.deepcopy(body if body is not None else RUN_VIEW)

        host = host_module.OpenClawHost(folder / "ws", home=home,
                                        settings={"MISSION_CONTROL_URL": "https://cc.example.test"}, http=http)
        return host, replies

    def test_the_real_view_reader_reads_the_funnel_runs_route_and_an_old_one_is_route_missing(self):
        host, replies = self.host()
        access = make_access(view_reader=providers.view_around(host))
        view = records.check_shape("run_view", access.run_view("client-a", "run-a"))
        self.assertEqual(RUN_VIEW, view)
        self.assertEqual(("GET", "https://cc.example.test/api/funnel-runs/run-a"), replies[-1])
        self.assertEqual("available", access.report("client-a", "binding-a", run_id="run-a")["command_center"])
        old, _ = self.host(status=404)
        old_access = make_access(view_reader=providers.view_around(old))
        self.assertIsNone(old_access.run_view("client-a", "run-a"))
        report = old_access.report("client-a", "binding-a", run_id="run-a")
        self.assertEqual(("unavailable", False), (report["command_center"], report["app"]["turned_on"]))
        self.assertIn("Command Center view unavailable", report["flags"])

    def test_missing_prerequisites_are_named_in_plain_words_from_the_prereqs_files(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "86-ultimate-funnel-ai").mkdir()
        (root / "86-ultimate-funnel-ai" / "PREREQS.json").write_text(json.dumps({"prerequisites": [
            {"id": "a", "type": "credential", "label": "Location id", "check": {"envVar": "GOHIGHLEVEL_LOCATION_ID"}, "severity": "required"},
            {"id": "b", "type": "credential", "label": "Optional key", "check": {"envVar": "SOME_OPTIONAL_VAR"}, "severity": "optional"},
            {"id": "c", "type": "skill", "label": "Skill 71 - Signature page", "check": {"skill": "71-blackceo-signature-page"}, "severity": "required"},
            {"id": "d", "type": "skill", "label": "Skill 99 - Nowhere", "check": {"skill": "99-nowhere"}, "severity": "required"},
            {"id": "e", "type": "binary", "label": "Shell", "check": {"binary": "sh"}, "severity": "required"},
            {"id": "f", "type": "binary", "label": "No such tool", "check": {"binary": "no-such-tool-xyz-42"}, "severity": "required"},
            {"id": "g", "type": "manual", "label": "Manual note", "check": {"note": "advisory"}, "severity": "required"},
            {"id": "h", "type": "credential", "label": "Set var", "check": {"envVar": "SOME_SET_VAR"}, "severity": "required"},
        ]}))
        home = root / "home"
        (home / "skills" / "71-blackceo-signature-page").mkdir(parents=True)
        host = host_module.OpenClawHost(root / "ws", home=home, settings={})
        lines = providers.missing_prerequisites(host, root=root,
                                                credential_present_fn=lambda name: name == "SOME_SET_VAR")
        self.assertEqual([
            "Missing prerequisite: Location id (GOHIGHLEVEL_LOCATION_ID is not set).",
            "Missing prerequisite: Skill 99 - Nowhere.",
            "Missing prerequisite: No such tool (no-such-tool-xyz-42 is not installed).",
        ], lines)
        with_set = providers.missing_prerequisites(host, root=root, credential_present_fn=lambda name: True)
        self.assertFalse(any("is not set" in line for line in with_set), with_set)
        self.assertIn("Missing prerequisite: Skill 99 - Nowhere.", with_set)
        self.assertIn("Missing prerequisite: No such tool (no-such-tool-xyz-42 is not installed).", with_set)

    def test_credential_present_answers_from_the_process_settings_before_any_file(self):
        host = host_module.OpenClawHost(".", home=".", settings={"GOHIGHLEVEL_LOCATION_ID": "location-a"})
        self.assertTrue(providers.credential_present("GOHIGHLEVEL_LOCATION_ID", host=host))
        empty = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, empty, ignore_errors=True)
        self.assertFalse(providers.credential_present("GOHIGHLEVEL_LOCATION_ID",
                                                      host=host_module.OpenClawHost(".", home=".", settings={}), root=empty))


if __name__ == "__main__":
    unittest.main()
