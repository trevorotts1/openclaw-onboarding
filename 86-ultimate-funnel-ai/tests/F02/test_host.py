"""F02-A6: the OpenClaw box's host passes F01's HostContract, and stands on no file in the home folder."""
import copy
import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal  # noqa: E402
from ufa.adapters.access import access as access_module  # noqa: E402
from ufa.adapters.access import host as host_module  # noqa: E402
from ufa.adapters.access import providers  # noqa: E402

MODELS = {
    "writer": {"address": "http://127.0.0.1:9001/v1", "wire_format": "openai_chat",
               "key_name": "UFA_TEST_MODEL_KEY", "model": "test-writer", "local": False},
    "reviewer": {"address": "http://127.0.0.1:9002/v1", "wire_format": "openai_chat",
                 "key_name": "UFA_TEST_MODEL_KEY", "model": "test-reviewer", "local": False},
}


class RecordingHTTP:
    def __init__(self, answer=(201, {"ok": True})):
        self.answer, self.requests = answer, []

    def __call__(self, method, url, headers, body):
        self.requests.append({"method": method, "url": url, "headers": dict(headers),
                              "body": json.loads(body) if body else None})
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


class RecordingConnector:
    def __init__(self):
        self.paths = []

    def connect(self, path):
        self.paths.append(path)
        return stand_ins.ConnectionStandIn(path)


class TestOpenClawHost(contract_tests.HostContract, unittest.TestCase):
    """F02-A6: the same contract tests F01's stand-in passes."""

    def make(self, *, settings, view):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        home = folder / "home"
        home.mkdir()
        self.home = home
        counter = itertools.count(1)
        self.http = RecordingHTTP()
        self.connector = RecordingConnector()
        return host_module.OpenClawHost(
            folder / "workspace", home=home, settings=settings, view=view,
            connector=self.connector, store_path=folder / "store" / "ufa.sqlite3", http=self.http,
            message_sender=lambda client_id, text, message_key: "sent",
            worker_starter=lambda client_id, run_id, role, instructions: f"worker-{next(counter)}-{role}",
            models=MODELS, command_center_url="https://cc.example.test")

    def said(self, host):
        return list(host.owner_messages)


class TestHostAnswers(unittest.TestCase):
    """F02-A6: named values in the process's own settings, an empty home folder, stand-in providers."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.home = self.folder / "home"
        self.home.mkdir()

    def host(self, **more):
        settings = {"UFA_TEST_SETTING": "only-for-the-child-7431", "MISSION_CONTROL_URL": "https://cc.example.test",
                    "MC_API_TOKEN": "cc-token-not-real-8f2a", "WEBHOOK_SECRET": "whsec-not-real-31c7",
                    "GOHIGHLEVEL_LOCATION_ID": "location-a"}
        counter = itertools.count(1)
        return host_module.OpenClawHost(self.folder / "workspace", home=self.home, settings=settings,
                                        connector=RecordingConnector(), http=RecordingHTTP(), models=MODELS,
                                        message_sender=lambda client_id, text, key: "sent",
                                        worker_starter=lambda client_id, run_id, role, instructions: f"worker-{next(counter)}-{role}",
                                        **more)

    def test_named_values_and_an_empty_home_leave_the_binding_and_report_working(self):
        """F02-A6: stand-in providers; nothing is read from the home folder and no setting value leaks."""
        host = self.host()
        store = stand_ins.StoreStandIn()
        store.put("binding", contract_tests.example("binding"))
        access = access_module.Access(
            store, host=host, now=stand_ins.Clock(),
            probe=lambda client, location, binding: {"page.install": {"allowed": True, "last_proof_at": "2026-12-22T14:30:00Z"}},
            domain_reader=lambda client, location, binding: {"connected": "yes", "how_read": "Read from the funnel record."},
            view_reader=lambda client, run_id, **kw: copy.deepcopy(tables.examples()["shapes"]["run_view"]),
            prereq_reader=lambda client, location, binding: [])
        binding = records.check("binding", access.binding("client-a", "binding-a"))
        report = records.check_shape("access_report", access.report("client-a", "binding-a"))
        self.assertEqual("location-a", binding["location_id"])
        self.assertTrue(report["app"]["turned_on"] is False and report["command_center"] == "available")
        blob = json.dumps(binding) + json.dumps(report) + repr(host)
        for value in ("only-for-the-child-7431", "cc-token-not-real-8f2a", "whsec-not-real-31c7"):
            self.assertNotIn(value, blob)
        self.assertEqual([], list(self.home.iterdir()), "nothing was read from or written to the home folder")

    def test_with_no_settings_given_the_process_settings_win_over_the_box_settings_file(self):
        os.environ["UFA_TEST_SETTING"] = "from-the-process-5521"
        self.addCleanup(os.environ.pop, "UFA_TEST_SETTING", None)
        (self.home / "openclaw.json").write_text(json.dumps({"env": {"vars": {
            "UFA_TEST_SETTING": "from-the-file-88", "MISSION_CONTROL_URL": "https://file.example.test"}}}))
        host = host_module.OpenClawHost(self.folder / "ws", home=self.home, connector=RecordingConnector(), models=MODELS)
        answer = host.run_child([sys.executable, "-c", "import os; print(os.environ.get('UFA_TEST_SETTING'))"],
                                settings=["UFA_TEST_SETTING"])
        self.assertIn("[hidden]", answer["output"])
        self.assertNotIn("from-the-process-5521", repr(host) + repr(answer))
        self.assertEqual("https://file.example.test", host.setting("MISSION_CONTROL_URL"))
        self.assertIn("[hidden]", host.redact("cc-token-not-real-8f2a and Bearer abc123"))

    def test_store_connection_is_opened_with_the_store_connector_the_host_was_given(self):
        host = self.host()
        connection = host.store_connection()
        host.store_connection().close()
        for part in ("cursor", "commit", "rollback", "close"):
            self.assertTrue(callable(getattr(connection, part, None)), part)
        self.assertEqual(2, len(host._connector.paths))
        self.assertTrue(host._connector.paths[0].endswith("store.sqlite3"))
        self.assertTrue(Path(host._connector.paths[0]).parent.is_dir())
        self.assertTrue(host._connector.paths[0].startswith(str(self.folder)))

    def test_a_skill_is_found_by_its_number_however_the_folder_is_padded(self):
        skills = self.home / "skills"
        (skills / "71-blackceo-signature-page").mkdir(parents=True)
        (skills / "05-ghl-setup").mkdir()
        (skills / "not-a-skill").mkdir()
        host = self.host()
        self.assertEqual(str(skills / "71-blackceo-signature-page"), host.skill_folder(71))
        self.assertEqual(str(skills / "05-ghl-setup"), host.skill_folder(5))
        self.assertEqual(str(skills / "05-ghl-setup"), host.skill_folder("5"))
        self.assertIsNone(host.skill_folder(99))
        self.assertIsNone(host.skill_folder("not-a-number"))

    def test_an_event_goes_to_the_funnel_runs_routes_signed_the_way_cc_board_signs(self):
        host = self.host()
        event = contract_tests.example("step_event")
        answer = records.check_shape("event_answer", host.send_event(event))
        self.assertEqual("sent", answer["state"])
        sent = host._http.requests[-1]
        self.assertEqual(("POST", "https://cc.example.test/api/funnel-runs/run-a/events"), (sent["method"], sent["url"]))
        self.assertEqual(event, sent["body"])
        self.assertTrue(sent["headers"]["Authorization"].startswith("Bearer "))
        self.assertEqual(64, len(sent["headers"]["x-webhook-signature"]))
        self.assertNotIn("cc-token-not-real-8f2a", json.dumps(answer))

    def test_the_run_event_registers_the_campaign_with_the_view(self):
        host = self.host()
        campaign = contract_tests.example("campaign")
        event = records.new("named_event", **{k: campaign[k] for k in records.SCOPE}, event_id="run:run-a",
                            occurred_at="2026-12-22T14:30:00Z", event_type="run", body={"campaign": campaign})
        self.assertEqual("sent", host.send_event(event)["state"])
        sent = host._http.requests[-1]
        self.assertEqual("https://cc.example.test/api/funnel-runs", sent["url"])
        self.assertEqual("run:run-a", sent["body"]["event_id"])
        self.assertEqual(campaign, sent["body"]["campaign"])

    def test_every_command_center_answer_has_its_own_state(self):
        event = contract_tests.example("step_event")
        for status, state in ((201, "sent"), (200, "sent"), (404, "unknown_run"), (409, "refused"),
                              (403, "refused"), (500, "unreachable")):
            host = self.host()
            host._http = RecordingHTTP((status, {}))
            self.assertEqual(state, host.send_event(event)["state"], status)
        host = self.host()
        host._http = RecordingHTTP(OSError("connection refused"))
        self.assertEqual("unreachable", host.send_event(event)["state"])
        self.assertEqual("absent", self.host(view="absent").send_event(event)["state"])
        self.assertEqual("unreachable", self.host(view="down").send_event(event)["state"])
        no_url = host_module.OpenClawHost(self.folder / "ws", home=self.home, settings={}, connector=RecordingConnector())
        self.assertEqual("absent", no_url.send_event(event)["state"])
        with self.assertRaises(records.ContractError):
            host.send_event(contract_tests.example("step_event", step="page.dream"))

    def test_two_workers_never_share_a_session_and_a_repeated_session_is_refused(self):
        host = self.host()
        sessions = set()
        for role in ("builder", "reviewer", "reviewer"):
            worker = records.check_shape("worker", host.start_skill71_worker("client-a", "run-a", role, "Read the packet."))
            self.assertEqual("started", worker["state"])
            sessions.add(worker["session_id"])
        self.assertEqual(3, len(sessions), "each call got its own session")
        same = host_module.OpenClawHost(self.folder / "ws", home=self.home, settings={}, connector=RecordingConnector(),
                                        worker_starter=lambda client_id, run_id, role, instructions: "one-session")
        self.assertEqual("started", same.start_skill71_worker("client-a", "run-a", "builder", "x")["state"])
        second = same.start_skill71_worker("client-a", "run-a", "reviewer", "x")
        self.assertEqual(("unavailable", None), (second["state"], second["session_id"]))
        with self.assertRaises(Refusal):
            host.start_skill71_worker("client-a", "run-a", "manager", "x")
        with self.assertRaises(NoClient):
            host.start_skill71_worker("", "run-a", "builder", "x")
        bare = host_module.OpenClawHost(self.folder / "ws", home=self.home, settings={}, connector=RecordingConnector())
        quiet = bare.start_skill71_worker("client-a", "run-a", "builder", "x")
        self.assertEqual(("unavailable", None), (quiet["state"], quiet["session_id"]))
        self.assertTrue(quiet["line"])

    def test_a_child_never_receives_a_setting_nobody_named_and_a_missing_one_is_named(self):
        host = self.host()
        with self.assertRaises(NotAvailable) as caught:
            host.run_child([sys.executable, "-c", "pass"], settings=["NOT_SET_ANYWHERE"])
        self.assertIn("NOT_SET_ANYWHERE", str(caught.exception))
        out = host.run_child([sys.executable, "-c", "import os; print(os.environ.get('MISSION_CONTROL_URL'))"],
                             settings=["MISSION_CONTROL_URL"])
        self.assertNotIn("cc.example.test", out["output"])
        self.assertIn("[hidden]", out["output"])
        plain = host.run_child([sys.executable, "-c", "import os; print(os.environ.get('MISSION_CONTROL_URL'))"])
        self.assertEqual("None", plain["output"].strip())

    def test_a_file_stays_inside_the_workspace_folder_and_keeps_the_records_path_form(self):
        host = self.host()
        kept = host.keep_file("client-a", "run-a", "solo/r1.html", b"<p>one</p>")
        self.assertEqual("runs/client-a/run-a/solo/r1.html", kept)
        self.assertEqual([], records.shape_problems("page_revision", {**contract_tests.shape("page_revision"), "html_file": kept}))
        self.assertEqual(b"<p>one</p>", host.fetch_file("client-a", "run-a", kept))
        for bad in ("../x", "a/../../x", "/abs", "~x", "", "runs/client-b/run-a/x"):
            with self.assertRaises((Refusal, NotAvailable), msg=bad):
                host.keep_file("client-a", "run-a", bad, b"x")

    def test_the_openclaw_host_writes_pages_and_gives_skill71_its_worker_and_reviewer_commands(self):
        """Skill 86: an OpenClaw box with openclaw ready writes pages; its children get Skill 71's commands only."""
        bare = lambda: host_module.OpenClawHost(self.folder / "ws", home=self.home, settings={})
        self.assertFalse(bare().writes_pages, "an empty home folder has no openclaw, so it writes no pages")
        (self.home / "openclaw.json").write_text("{}", encoding="utf-8")
        with mock.patch("shutil.which", return_value=None):
            self.assertFalse(bare().writes_pages, "no openclaw program, so it writes no pages")
        with mock.patch("shutil.which", return_value="openclaw"):
            ready = bare()
        self.assertTrue(ready.writes_pages)
        other_home = self.folder / "other-home"
        other_home.mkdir()
        with mock.patch("shutil.which", return_value="openclaw"):
            self.assertFalse(host_module.OpenClawHost(self.folder / "ws", home=other_home, settings={}).writes_pages,
                             "no openclaw.json, no openclaw box")

        seen = []

        def fake_run(argv, **kwargs):
            seen.append((list(argv), kwargs["env"]))
            return subprocess.CompletedProcess(argv, 0, "", "")

        with mock.patch.object(host_module.subprocess, "run", fake_run):
            ready.run_child([sys.executable, "/x/swarm_runner.py", "/run"], environment={"KEEP": "yes"})
            ready.run_child([sys.executable, "/x/visual_repair.py", "/run"])
            ready.run_child([sys.executable, "/x/other.py"])
        runner, repair, other = (env for _, env in seen)
        self.assertNotIn("SKILL71_RUNTIME", other)
        self.assertEqual("generic-shell", runner["SKILL71_RUNTIME"])
        self.assertEqual("/usr/bin/env OPENCLAW_SESSION_ID={session_uuid} openclaw agent exec --message-file {brief}",
                         runner["SKILL71_WORKER_CMD"])
        self.assertEqual("yes", runner["KEEP"], "the env the caller gave stays")
        self.assertIn("PATH", runner)
        self.assertEqual("/usr/bin/env OPENCLAW_SESSION_ID={session_uuid} openclaw agent exec --message-file {brief}",
                         repair["SKILL71_REVIEWER_CMD"])
        self.assertNotIn("SKILL71_WORKER_CMD", repair, "the reviewer is not given the writer's command")
        for name in ("SKILL71_RUNTIME", "SKILL71_WORKER_CMD", "SKILL71_REVIEWER_CMD"):
            self.assertNotIn(name, other, "no other child gets Skill 71's commands")


if __name__ == "__main__":
    unittest.main()
