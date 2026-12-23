"""INT1FU3-A1 to A5: connect the client's one account, and prove what its box can do.

The real script, the real Access, the real composition and Skill 6's real capability probe run here;
only the answer of a live account is played."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
ENGINE = TESTS.parent
ROOT = ENGINE.parent
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.adapters.access import providers  # noqa: E402
from ufa.adapters.access.host import OpenClawHost  # noqa: E402
from ufa.campaign.commands import connect  # noqa: E402
from ufa.campaign.composition import compose  # noqa: E402
from ufa.core.contracts import records, tables  # noqa: E402

CLIENT, LOCATION, DOMAIN, RUN = "client-a", "location-a", "www.example.com", "run-a"
SENTENCE = "Three pages, different angles and audiences, two versions each."
CONNECT_COMMAND = "python3 -m ufa.campaign.commands.run connect --client <id> --location <id> --domain <host>"
SKILL6_ACTIONS = sorted(name for name, action in tables.actions().items() if action["module"] == "skill06")


class Box(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="ufa-f02-connect-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.home = self.folder / "home"
        (self.home / "skills").mkdir(parents=True)
        os.symlink(str(ROOT / "06-ghl-install-pages"), str(self.home / "skills" / "06-ghl-install-pages"))
        self.workspace = self.folder / "workspace"

    def host(self, **settings):
        return OpenClawHost(self.workspace, home=self.home, settings=settings)

    def word(self, host, *argv):
        """Run one word of connect.py over the real composition on `host`, and read its one JSON line."""
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            code = connect.main(list(argv), compose=lambda: compose(host))
        lines = printed.getvalue().splitlines()
        self.assertEqual(1, len(lines), printed.getvalue())
        return code, json.loads(lines[0])

    def connect(self, host, *more):
        return self.word(host, "connect", "--client", CLIENT, "--location", LOCATION, "--domain", DOMAIN, *more)

    def binding(self, host):
        engine = compose(host)
        bindings = engine.store.find(CLIENT, "binding")
        self.assertEqual(1, len(bindings))
        return engine, bindings[0]


class TestTheWords(Box):
    def test_a1_main_takes_the_word_first_returns_the_exit_code_and_prints_one_json_line(self):
        host = self.host()
        for argv, word in (([], None), (["status", "--client", CLIENT], "status"), (["connect", "--client", CLIENT], "connect")):
            code, said = self.word(host, *argv)
            self.assertEqual(3, code, argv)
            self.assertEqual(("refused", word, "invalid_input"), (said["state"], said["word"], said["failure_code"]), argv)
        code, said = self.word(host, "prove", "--client", CLIENT)
        self.assertEqual((3, "refused", "prove"), (code, said["state"], said["word"]))
        self.assertIn(CONNECT_COMMAND, said["message"])
        code, said = self.connect(host)
        self.assertEqual((0, "done", "connect"), (code, said["state"], said["word"]))
        printed = io.StringIO()

        def breaks():
            raise RuntimeError("the store did not open")
        with contextlib.redirect_stdout(printed):
            code = connect.main(["prove", "--client", CLIENT], compose=breaks)
        lines = printed.getvalue().splitlines()
        self.assertEqual((1, 4), (len(lines), code))
        self.assertEqual(("failed", "prove"), (json.loads(lines[0])["state"], json.loads(lines[0])["word"]))


class TestConnect(Box):
    def test_a2_connect_binds_the_account_once_and_refuses_a_second_account_by_name(self):
        host = self.host()
        code, made = self.connect(host)
        self.assertEqual((0, "done", True, f"binding-{LOCATION}"), (code, made["state"], made["changed"], made["binding_id"]))
        engine, binding = self.binding(host)
        self.assertEqual(binding, records.check("binding", binding))
        self.assertEqual((CLIENT, CLIENT, LOCATION, DOMAIN),
                         (binding["workspace_id"], binding["brand_id"], binding["location_id"], binding["domain"]))
        self.assertEqual(sorted(tables.actions()), binding["permitted_operations"])
        # connecting the same account again changes nothing
        code, again = self.connect(host)
        self.assertEqual((0, "done", False, 1), (code, again["state"], again["changed"], again["revision"]))
        self.assertEqual(binding, self.binding(host)[1])
        self.assertEqual(1, len(engine.store.find(CLIENT, "binding")))
        # a second, different account is refused by name: one client, one account
        code, other = self.word(host, "connect", "--client", CLIENT, "--location", "location-b", "--domain", "www.other.example")
        self.assertEqual((3, "refused"), (code, other["state"]))
        self.assertIn("one client, one account", other["message"].lower())
        self.assertIn(LOCATION, other["message"])
        self.assertIn(binding["binding_id"], other["message"])
        self.assertEqual(binding, self.binding(host)[1])

    def test_a2_connect_builds_the_binding_with_records_check_and_calls_access_add_binding(self):
        host = self.host()
        engine = compose(host)
        seen = []
        original = engine.access.add_binding
        engine.access.add_binding = lambda record: seen.append(record) or original(record)
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            code = connect.main(["connect", "--client", CLIENT, "--location", LOCATION, "--domain", DOMAIN],
                                compose=lambda: engine)
        self.assertEqual(0, code, printed.getvalue())
        self.assertEqual(1, len(seen))
        self.assertEqual(seen[0], records.check("binding", seen[0]))
        self.assertEqual(seen[0], engine.access.binding(CLIENT, seen[0]["binding_id"]))

    def test_a2_details_given_by_the_owner_are_kept_when_the_same_account_connects_again(self):
        host = self.host()
        code, made = self.connect(host, "--location-name", "Example Company", "--timezone", "America/New_York",
                                  "--currency", "USD", "--workspace-id", "workspace-a", "--identity-ref", "sign-in-1")
        self.assertEqual((0, "done"), (code, made["state"]))
        engine, binding = self.binding(host)
        self.assertEqual(("Example Company", "America/New_York", "USD", "workspace-a", "sign-in-1"),
                         (binding["location_name"], binding["timezone"], binding["currency"], binding["workspace_id"],
                          binding["identity_ref"]))
        code, again = self.connect(host)
        self.assertEqual((0, False), (code, again["changed"]))
        self.assertEqual(binding, self.binding(host)[1])


class TestTheAccountRead(Box):
    def setUp(self):
        super().setUp()
        os.symlink(str(ROOT / "44-convert-and-flow-operator"), str(self.home / "skills" / "44-convert-and-flow-operator"))

    def played_caf(self, host, location):
        asked = []

        def child(argv, **more):
            asked.append((list(argv), dict(more)))
            answer = {"exit_code": 0, "output": json.dumps({"location": location}), "error_output": "", "timed_out": False}
            return records.check_shape("child_result", answer)
        host.run_child = child
        return asked

    def test_a2_the_locations_own_name_time_zone_and_currency_come_from_the_account(self):
        key = "not-a-real-key-0001"
        host = self.host(GOHIGHLEVEL_API_KEY=key)
        asked = self.played_caf(host, {"id": LOCATION, "name": "Example Company", "timezone": "America/New_York", "currency": "USD"})
        code, made = self.connect(host)
        self.assertEqual((0, "done"), (code, made["state"]))
        self.assertEqual(1, len(asked))
        argv, more = asked[0]
        self.assertTrue(argv[1].replace(os.sep, "/").endswith("44-convert-and-flow-operator/tools/engine/caf"), argv)
        self.assertEqual(["--json", "--location-id", LOCATION, "locations", "get"], argv[2:])
        self.assertEqual(("GOHIGHLEVEL_API_KEY",), more["settings"])
        engine, binding = self.binding(host)
        self.assertEqual(("Example Company", "America/New_York", "USD"),
                         (binding["location_name"], binding["timezone"], binding["currency"]))
        self.assertNotIn(key, json.dumps(made) + json.dumps(binding))

    def test_a2_another_locations_answer_is_never_used(self):
        host = self.host(GOHIGHLEVEL_API_KEY="not-a-real-key-0001")
        self.played_caf(host, {"id": "location-z", "name": "Another Company", "timezone": "Europe/London", "currency": "GBP"})
        code, _made = self.connect(host)
        self.assertEqual(0, code)
        binding = self.binding(host)[1]
        self.assertEqual((LOCATION, "UTC", "USD"), (binding["location_name"], binding["timezone"], binding["currency"]))


class TestCampaignStart(Box):
    def command(self, binding_id, number=1):
        return records.new("command", client_id=CLIENT, workspace_id=CLIENT, location_id=LOCATION, run_id=RUN,
                           command_id=f"command-{number}", request_key=f"request-{number}", source_channel="chat",
                           principal={"kind": "owner", "id": "owner-1"}, binding_id=binding_id,
                           action="campaign.start", target={"kind": "campaign", "id": RUN}, expected_revision=0,
                           inputs={"goal": SENTENCE}, approval_refs=[], origin={"door": "chat"})

    def test_a4_a5_without_connect_campaign_start_is_refused_and_names_the_connect_command(self):
        host = self.host()
        engine = compose(host)
        result = engine.dispatcher.submit(self.command(f"binding-{LOCATION}"))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertEqual("This client's one account is not connected yet, so nothing was started.", result["message"])
        self.assertIn(CONNECT_COMMAND, result["recovery_action"])
        self.assertIn(CONNECT_COMMAND, json.dumps(result))
        self.assertIsNone(engine.store.get(CLIENT, "campaign", RUN))

    def test_a5_connect_then_campaign_start_through_the_real_dispatcher_is_done(self):
        host = self.host()
        code, made = self.connect(host)
        self.assertEqual((0, "done"), (code, made["state"]))
        engine = compose(host)
        result = engine.dispatcher.submit(self.command(made["binding_id"]))
        self.assertEqual("done", result["state"], f"{result['message']} {result['recovery_action']}")
        self.assertEqual({"run_id": RUN}, result["details"])
        campaign = engine.store.get(CLIENT, "campaign", RUN)
        self.assertEqual((SENTENCE, LOCATION, CLIENT), (campaign["goal"], campaign["location_id"], campaign["workspace_id"]))


class TestProve(Box):
    def test_a5_prove_with_the_real_skill6_probe_offline_stores_no_false_proof(self):
        host = self.host()
        code, made = self.connect(host)
        self.assertEqual((0, "done"), (code, made["state"]))
        spawned, original = [], host.run_child

        def watching(argv, **more):
            answer = original(argv, **more)
            spawned.append((list(argv), more.get("input_text", ""), answer))
            return answer
        host.run_child = watching
        code, said = self.word(host, "prove", "--client", CLIENT)
        self.assertEqual((0, "done", []), (code, said["state"], said["proved"]), said)
        self.assertEqual(SKILL6_ACTIONS, said["blocked"])
        self.assertEqual(len(tables.actions()) - len(SKILL6_ACTIONS), said["unknown"])
        self.assertNotIn("GOHIGHLEVEL", json.dumps(said))
        self.assertEqual(1, len(spawned), "the real Skill 6 probe ran once")
        argv, input_text, answer = spawned[0]
        self.assertEqual("ufa-skill6", argv[-1])
        request = json.loads(input_text)
        self.assertEqual("probe", request["op"])
        self.assertTrue(request["skill_folder"].endswith("06-ghl-install-pages"), request["skill_folder"])
        probe = json.loads(answer["output"].splitlines()[-1])
        self.assertTrue(probe["ok"])
        self.assertEqual([], probe["value"]["operationCapabilities"]["transports"]["browser"]["routes"])
        # the report says it honestly: nothing is available or stale, the probed actions are blocked, the rest unknown
        engine, binding = self.binding(host)
        report = engine.access.report(CLIENT, binding["binding_id"])
        self.assertEqual({"blocked", "unknown"}, {row["state"] for row in report["operations"]})
        rows = {row["operation"]: row for row in report["operations"]}
        self.assertEqual(("blocked", providers.NO_BROWSER_STEP), (rows["page.install"]["state"], rows["page.install"]["next_step"]))
        self.assertEqual(("unknown", None), (rows["page.build"]["state"], rows["page.build"]["last_proof_at"]))
        self.assertEqual([], engine.store.find(CLIENT, "operation_proof"))

    def test_a5_a_probe_that_cannot_answer_leaves_every_operation_unknown_and_stores_nothing(self):
        host = self.host()
        code, made = self.connect(host)
        self.assertEqual((0, "done"), (code, made["state"]))
        os.unlink(str(self.home / "skills" / "06-ghl-install-pages"))
        code, said = self.word(host, "prove", "--client", CLIENT)
        self.assertEqual((0, "done", [], [], len(tables.actions())),
                         (code, said["state"], said["proved"], said["blocked"], said["unknown"]))
        engine, binding = self.binding(host)
        report = engine.access.report(CLIENT, binding["binding_id"])
        self.assertEqual({"unknown"}, {row["state"] for row in report["operations"]})
        self.assertEqual([], engine.store.find(CLIENT, "operation_proof"))

    def test_a5_a_stand_in_probe_answer_that_is_proven_is_stored_and_nothing_else(self):
        host = self.host()
        code, made = self.connect(host)
        self.assertEqual((0, "done"), (code, made["state"]))
        engine = compose(host)
        at = records.time_text(engine.now())
        engine.access._probe = lambda client, location, binding: {
            "page.install": {"allowed": True},
            "page.publish": {"allowed": True, "last_proof_at": at},
            "page.put_back": {"allowed": False, "next_step": "no scope"}}
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            code = connect.main(["prove", "--client", CLIENT], compose=lambda: engine)
        lines = printed.getvalue().splitlines()
        self.assertEqual(1, len(lines), printed.getvalue())
        said = json.loads(lines[0])
        self.assertEqual((0, "done"), (code, said["state"]))
        self.assertEqual(["page.install", "page.publish"], said["proved"])
        self.assertEqual(["page.put_back"], said["blocked"])
        self.assertEqual(len(tables.actions()) - 3, said["unknown"])
        binding_id = engine.store.find(CLIENT, "binding")[0]["binding_id"]
        kept = engine.store.get(CLIENT, "operation_proof", f"{binding_id}:page.install")
        self.assertEqual("page.install", kept["body"]["operation"])
        self.assertTrue(kept["body"]["proof_at"] >= at)
        self.assertEqual(at, engine.store.get(CLIENT, "operation_proof", f"{binding_id}:page.publish")["body"]["proof_at"])
        self.assertIsNone(engine.store.get(CLIENT, "operation_proof", f"{binding_id}:page.put_back"))
        rows = {row["operation"]: row for row in engine.access.report(CLIENT, binding_id)["operations"]}
        self.assertEqual(("available", kept["body"]["proof_at"]), (rows["page.install"]["state"], rows["page.install"]["last_proof_at"]))
        self.assertEqual(("available", at), (rows["page.publish"]["state"], rows["page.publish"]["last_proof_at"]))
        self.assertEqual("blocked", rows["page.put_back"]["state"])
        self.assertEqual(("unknown", None), (rows["ads.propose"]["state"], rows["ads.propose"]["last_proof_at"]))


if __name__ == "__main__":
    unittest.main()
