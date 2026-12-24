"""INT1FU1: the run script is the chat door to the one dispatcher.

The script, the dispatcher, the composition, the host and the store are the real ones, on an empty box."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import ENGINE, example, records, shape, tables, unittest  # noqa: E402

from ufa.adapters.access.host import OpenClawHost  # noqa: E402
from ufa.campaign.commands.run import main  # noqa: E402
from ufa.campaign.composition import compose  # noqa: E402

CLIENT, RUN, FILES = "client-a", "run-a", "ufa.campaign.commands."
WORDS = "my quiet spring plan"
DRIVE = {"working_mode": "drive_it_myself"}


class WatchedHost(OpenClawHost):
    """The box's own host. It writes down every question about a model, a worker or the network."""

    def __init__(self, home):
        self.asked = []
        super().__init__(home=home, settings={}, http=lambda *_: self.asked.append("network"))

    def model_connection(self, role):
        self.asked.append(f"model {role}")

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        self.asked.append(f"worker {role}")


class RunScript(unittest.TestCase):
    def setUp(self):
        warnings.simplefilter("ignore", ResourceWarning)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.home = Path(folder.name), Path(folder.name) / "box"
        self.host = WatchedHost(self.home)
        self.engine = compose(self.host)

    def connect(self, **changes):
        self.engine.access.add_binding(example("binding", permitted_operations=sorted(tables.actions()), **changes))

    def file(self, content):
        path = self.folder / f"file-{len(list(self.folder.iterdir()))}.json"
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        return str(path)

    def child(self, *argv):
        """The script as an agent starts it: a process of its own, which finds its own box."""
        return subprocess.run([sys.executable, "-m", "ufa.campaign.commands.run", *argv], cwd=ENGINE, capture_output=True, text=True, timeout=120,
                              env={"PATH": os.environ["PATH"], "HOME": str(self.folder), "OPENCLAW_ROOT": str(self.home), "PYTHONDONTWRITEBYTECODE": "1"})

    def here(self, *argv, engine=None):
        """(exit code, what it printed, what it said) of the script inside this process."""
        with contextlib.redirect_stdout(io.StringIO()) as printed, contextlib.redirect_stderr(io.StringIO()) as said:
            code = main(list(argv), compose=lambda: engine or self.engine)
        return code, printed.getvalue(), said.getvalue()

    def ask(self, action, inputs, *more, code=0, run=RUN):
        extra = () if run is None else ("--run", run)
        found, printed, said = self.here("--client", CLIENT, *extra, "--action", action, "--inputs-file", self.file(inputs), *more)
        self.assertEqual((code, 1, ""), (found, len(printed.splitlines()), said), printed or said)
        return records.check("result", json.loads(printed))

    def start(self, run=RUN):
        self.connect()
        return self.ask("campaign.start", {"goal": "Fill the class."}, run=run)

    # ---- one dispatcher, one Result ------------------------------------------------------------------------
    def test_a_real_process_and_the_dispatcher_give_the_same_result_for_the_same_command(self):
        self.connect()
        started = self.child("--client", CLIENT, "--action", "campaign.start", "--inputs-file", self.file({"goal": "Fill the class."}))
        self.assertEqual((0, "", 1), (started.returncode, started.stderr, len(started.stdout.splitlines())))
        run_id = json.loads(started.stdout)["details"]["run_id"]
        self.assertEqual({"door": "chat"}, self.engine.store.get(CLIENT, "campaign", run_id)["origin"])
        before = shutil.copytree(self.home, self.folder / "before")
        asked = self.child("--client", CLIENT, "--run", run_id, "--action", "campaign.set_mode", "--inputs-file", self.file(DRIVE))
        self.assertEqual((0, ""), (asked.returncode, asked.stderr))
        result = records.check("result", json.loads(asked.stdout))
        same = example("command", run_id=run_id, command_id=result["command_id"], request_key=result["request_key"],
                       target={"kind": "campaign", "id": run_id}, inputs=DRIVE, origin={"door": "chat"})
        self.assertEqual(result, self.engine.dispatcher.submit(same), "the same box knows the request, so not one part of the command differs")
        direct = compose(WatchedHost(before)).dispatcher.submit(same)
        self.assertEqual({**result, "observed_at": None}, {**direct, "observed_at": None}, "a box that never saw it does the same")
        self.assertEqual("drive_it_myself", self.engine.store.get(CLIENT, "campaign", run_id)["working_mode"])

    def test_an_unknown_action_is_refused_with_exit_3(self):
        self.start()
        self.assertEqual("unsupported", self.ask("campaign.fly", {}, code=3)["failure_code"])

    def test_a_failed_result_exits_4(self):
        self.start()
        asked = shape("approval_request", expires_at="2099-01-01T00:00:00Z")
        self.assertEqual("failed", self.ask("approval.ask", {"request": asked}, code=4)["state"], "this box has no Command Center")

    def test_waiting_exits_0_and_what_is_not_known_or_was_cancelled_never_looks_done(self):
        self.start()
        for state, code in (("waiting_on_owner", 0), ("running", 0), ("cancelled", 4), ("unknown", 4)):
            self.engine.dispatcher.register(f"sample.{state}", {"type": "object"}, lambda asked, state=state: records.result_for(
                asked, state, "Said.", records.time_text(self.engine.now())))
            self.assertEqual(state, self.ask(f"sample.{state}", {}, code=code)["state"])

    def test_chat_speaks_for_the_owner_and_no_model_worker_or_network_is_asked(self):
        self.start()
        self.ask("offer.read_profile", {})
        before = self.engine.intake.offer(CLIENT, RUN)
        self.assertEqual("unavailable", self.ask("offer.answer", {"name": "offer_name", "value": "The evening class"}, code=4)["failure_code"],
                         "the agent does not answer for the owner, and this box has no Command Center to ask the owner in")
        self.assertEqual(before, self.engine.intake.offer(CLIENT, RUN))
        self.ask("campaign.set_mode", DRIVE)
        self.ask("page.publish", {"page_key": "solo", "version": "A", "revision": 1, "page_id": "page-1"}, code=3)  # no yes was given
        self.assertEqual([], self.host.asked)

    # ---- what a command is about ---------------------------------------------------------------------------
    def test_the_target_comes_from_the_inputs_unless_it_is_named(self):
        self.start()
        undo = {"page_key": "solo", "version": "B", "revision": 2, "undo_point": 1}
        named = {"kind": "page", "id": f"{RUN}:creators:A"}
        with mock.patch.object(self.engine.dispatcher, "submit", wraps=self.engine.dispatcher.submit) as submit:
            self.ask("page.undo", undo, code=3)
            self.ask("page.undo", undo, "--target-file", self.file(named), "--approval", "approval-1", "--approval", "approval-2", code=3)
            self.ask("audiences.propose", {"request": "Two groups."}, code=3)
        sent = [call.args[0] for call in submit.call_args_list]
        self.assertEqual([{"kind": "page", "id": f"{RUN}:solo:B"}, named, {"kind": "campaign", "id": RUN}], [c["target"] for c in sent])
        self.assertEqual([[], ["approval-1", "approval-2"], []], [c["approval_refs"] for c in sent])
        self.assertTrue(all(c["origin"] == {"door": "chat"} and c["principal"]["kind"] == "agent" for c in sent))

    def test_without_one_clear_account_nothing_is_done_and_the_next_step_is_said(self):
        first = self.ask("campaign.start", {"goal": "Fill the class."}, run=None, code=3)
        self.assertEqual("missing_prerequisite", first["failure_code"])
        self.assertIn("connect", first["recovery_action"].lower())
        self.start()
        self.connect(binding_id="binding-b")
        self.assertEqual("missing_prerequisite", self.ask("campaign.set_mode", DRIVE, code=3)["failure_code"])
        self.assertEqual("do_it_for_me", self.engine.store.get(CLIENT, "campaign", RUN)["working_mode"])

    def test_with_one_campaign_the_run_may_be_left_out(self):
        self.start()
        self.assertEqual("drive_it_myself", self.ask("campaign.set_mode", DRIVE, run=None)["state"] and
                         self.engine.store.get(CLIENT, "campaign", RUN)["working_mode"])
        self.start(run="run-b")
        code, printed, said = self.here("--client", CLIENT, "--action", "campaign.set_mode", "--inputs-file", self.file(DRIVE))
        self.assertEqual((3, "", "Refused: this client has 2 campaigns; give one with --run\n"), (code, printed, said))

    # ---- the other words, and the help -----------------------------------------------------------------------
    def test_connect_prove_and_count_are_handed_whole_to_their_own_file_and_only_then(self):
        for word, name, other in (("connect", "connect", "count"), ("prove", "connect", "count"), ("count", "count", "connect")):
            heard = []
            own = SimpleNamespace(main=lambda argv, heard=heard: heard.append(argv) or 7)
            with mock.patch.dict(sys.modules, {FILES + name: own, FILES + other: None}):
                self.assertEqual((7, "", ""), self.here(word, "--client", CLIENT))
            self.assertEqual([[word, "--client", CLIENT]], heard)
        with mock.patch.dict(sys.modules, {FILES + "connect": None, FILES + "count": None}):
            self.assertEqual("missing_prerequisite", self.ask("campaign.start", {"goal": "x"}, run=None, code=3)["failure_code"])

    def test_help_names_the_four_forms(self):
        helped = self.child("--help")
        self.assertEqual((0, ""), (helped.returncode, helped.stderr))
        for formula in ("--client <id> --run <id> --action <name> --inputs-file <json> [--target-file <json>] [--approval <id>]",
                        "connect --client <id> --location <id> --domain <host>", "prove --client <id>",
                        "count --client <id> --run <id> --kind sign_up|payment|booking|attendance --file <json>"):
            self.assertIn("python3 -m ufa.campaign.commands.run " + formula, helped.stdout)

    # ---- what is refused before a command exists ---------------------------------------------------------------
    def test_a_broken_request_is_one_plain_line_without_the_clients_words(self):
        self.start()
        before, mode, start, good = self.engine.store.events(CLIENT, RUN), "campaign.set_mode", "campaign.start", self.file(DRIVE)
        client, run = ("--client", CLIENT), ("--run", RUN)
        cases = {
            "--inputs-file is not JSON": (*client, *run, "--action", mode, "--inputs-file", self.file('{"working_mode": "' + WORDS)),
            "--inputs-file is not a JSON object": (*client, *run, "--action", mode, "--inputs-file", self.file([WORDS])),
            "--inputs-file cannot be read": (*client, *run, "--action", mode, "--inputs-file", str(self.folder / WORDS)),
            "--target-file cannot be read": (*client, *run, "--action", mode, "--inputs-file", good, "--target-file", str(self.folder / WORDS)),
            "missing option: --client, --action": ("--inputs-file", good),
            "missing option: --inputs-file": (*client, *run, "--action", mode),
            "an option is not known": (*client, *run, "--action", mode, "--inputs-file", good, "--goal", WORDS),
            "There is no such campaign": (*client, "--run", "run-b", "--action", mode, "--inputs-file", good),
            "inputs.working_mode is not one of": (*client, *run, "--action", mode, "--inputs-file", self.file({"working_mode": WORDS})),
            "inputs.goal is required": (*client, "--action", start, "--inputs-file", self.file({WORDS: 1})),
            "inputs.goal is not in the required form": (*client, "--action", start, "--inputs-file", self.file({"goal": f"{WORDS}\n{WORDS}"})),
            "inputs.goal looks like a secret": (*client, "--action", start, "--inputs-file", self.file({"goal": f"Bearer {WORDS}"})),
            "action is not in the required form": (*client, *run, "--action", WORDS, "--inputs-file", good),
            "target.id is required": (*client, *run, "--action", mode, "--inputs-file", good, "--target-file", self.file({"kind": "campaign"})),
            "target.kind is not one of": (*client, *run, "--action", mode, "--inputs-file", good, "--target-file", self.file({"kind": WORDS, "id": RUN})),
        }
        for expected, argv in cases.items():
            with self.subTest(expected):
                code, printed, said = self.here(*argv)
                self.assertEqual((3, "", 1), (code, printed, len(said.splitlines())), said)
                self.assertTrue(said.startswith("Refused: "), said)
                self.assertIn(expected, said)
                self.assertNotIn(WORDS, said)
        self.assertEqual((before, 1), (self.engine.store.events(CLIENT, RUN), len(self.engine.store.find(CLIENT, "campaign"))))
        real = self.child(*cases["--inputs-file is not JSON"])
        self.assertEqual((3, "", "Refused: --inputs-file is not JSON\n"), (real.returncode, real.stdout, real.stderr))

    def test_an_extra_field_is_refused_without_saying_the_clients_key(self):
        self.connect()
        sentinel = "sentinel-key"
        code, printed, said = self.here("--client", CLIENT, "--action", "campaign.start",
                                        "--inputs-file", self.file({"goal": "Fill the class.", sentinel: 1}))
        self.assertEqual((3, "", 1), (code, printed, len(said.splitlines())), printed or said)
        self.assertTrue(said.startswith("Refused: "), said)
        self.assertIn("is not a field it takes", said)
        self.assertNotIn(sentinel, said)
        self.assertEqual([], self.engine.store.find(CLIENT, "campaign"))

    def test_a_field_named_like_a_secret_is_refused_without_saying_the_clients_key(self):
        self.connect()
        sentinel = "sentinel_password"
        code, printed, said = self.here("--client", CLIENT, "--action", "campaign.start",
                                        "--inputs-file", self.file({"goal": "Fill the class.", sentinel: "x"}))
        self.assertEqual((3, "", 1), (code, printed, len(said.splitlines())), printed or said)
        self.assertTrue(said.startswith("Refused: "), said)
        self.assertNotIn(sentinel, said)
        self.assertEqual([], self.engine.store.find(CLIENT, "campaign"))

    def test_a_break_nobody_foresaw_is_one_line_too_and_says_that_the_outcome_is_not_known(self):
        self.start()
        with mock.patch.object(self.engine.dispatcher, "submit", side_effect=RuntimeError(WORDS)):
            code, printed, said = self.here("--client", CLIENT, "--run", RUN, "--action", "campaign.set_mode", "--inputs-file", self.file(DRIVE))
        self.assertEqual((4, "", 1), (code, printed, len(said.splitlines())))
        self.assertIn("RuntimeError", said)
        self.assertNotIn(WORDS, said)


if __name__ == "__main__":
    unittest.main()
