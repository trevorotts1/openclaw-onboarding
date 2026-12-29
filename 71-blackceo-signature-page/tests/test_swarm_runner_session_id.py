#!/usr/bin/env python3
"""D16FU4 and D16FU5: scripts/swarm_runner.py hands claude a session ID that claude accepts, and its brief.

Every test runs the copy stage (work, review, close) of a small fixture run through the real
runner, gate and review writer. The only programs on its PATH are the stand-ins written below:
the real claude and openclaw are never started.

Run: python3 tests/test_swarm_runner_session_id.py
"""
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import page_model  # noqa: E402
import swarm_runner  # noqa: E402

CLAUDE_RUNTIMES = ("claude-nine", "claude-code")
# What an OpenClaw before 2026.8.1, which has no `agent exec`, says to `openclaw agent exec --help`.
OLDER_HELP = "Usage: openclaw agent [options]\n  --message-file <path>\n  --session-id <id>\n  --local"

# As claude it keeps the real program's two rules for --session-id: a valid UUID, and never one
# that was used before on this machine. A claude worker prints its reply and no SESSION line,
# unless its model writes one; the other two print the session they ran in, as their contract says.
PROGRAM_SCRIPT = r'''"""TEST-ONLY worker: writes what the running node of the copy stage needs."""
import json
import os
import sys
import uuid
from pathlib import Path

name, args = sys.argv[1], sys.argv[2:]
if name == "openclaw":  # 2026.8.1 or newer beside a running Gateway, unless the test names older help
    if args == ["models", "status", "--json"]:
        print(os.environ.get("OPENCLAW_MODELS", "{}"))
        sys.exit(0)
    older = os.environ.get("OPENCLAW_OLDER_HELP")
    if args == ["agent", "exec", "--help"]:
        print(older or "Usage: openclaw agent exec [options] [message]")
        sys.exit(0)
    if ("--local" in args) != bool(older):
        sys.exit("refused: agent --local beside a running Gateway, or agent exec on an older OpenClaw")
machine, run = Path(os.environ["SWARM_TEST_MACHINE"]), Path.cwd()
nodes = json.loads((run / "private" / "runner-state.json").read_text(encoding="utf-8"))["nodes"]
kind = next(key.split(":")[1] for key, node in nodes.items() if node["status"] == "running")


def note(file_name, value):
    with open(machine / file_name, "a", encoding="utf-8") as f:
        f.write(json.dumps(value) + "\n")


def refuse(text):
    note("claude.refused", text)
    sys.exit("Error: " + text)


if name == "claude":
    session = args[args.index("--session-id") + 1]
    known = machine / "claude.sessions"
    try:
        uuid.UUID(session)
    except ValueError:
        refuse("Invalid session ID. Must be a valid UUID.")
    if known.is_file() and json.dumps(session) in known.read_text(encoding="utf-8").splitlines():
        refuse(f"Session ID {session} is already in use.")
    if kind == "review":
        print("SESSION: swarm-copy-stage")
else:
    session = f"{name}-{kind}-session"
    if name == "openclaw":
        session = args[args.index("--session-id") + 1] if older else os.environ["OPENCLAW_SESSION_ID"]
    print(f"SESSION: {session}")
note(f"{name}.sessions", session)
note(f"{name}.args", args)
crash = run / "private" / "crash-once"
if crash.is_file():
    crash.unlink()
    sys.exit("it's {note} \"$(cat {brief})\"  `{item}` \\ é")  # exit 1; the retry's brief quotes this line
if kind == "work":
    (run / "copy").mkdir(exist_ok=True)
    for rel in ("internal-manuscript.md", "public-copy.md", "copy-manifest.json"):
        (run / "copy" / rel).write_text("{}\n", encoding="utf-8")
else:
    planned = run / "private" / "review-papers"  # one paper for every start of the reviewer, else a good one
    papers = json.loads(planned.read_text(encoding="utf-8")) if planned.is_file() else []
    paper = papers.pop(0) if papers else json.dumps({
        "verdict": "pass", "criteria": {"craft": {
            "score": 9, "note": "Read the manuscript on disk end to end against the stage rubric."}}})
    planned.write_text(json.dumps(papers), encoding="utf-8")
    if paper:
        (run / "private" / "notes" / "copy-stage-review.md.scores.json").write_text(paper, encoding="utf-8")
'''


class SwarmSessionIdTest(unittest.TestCase):
    def setUp(self):
        self.machine = Path(tempfile.mkdtemp(prefix="d16fu4-")).resolve()
        self.addCleanup(shutil.rmtree, self.machine, True)
        program = self.machine / "program.py"
        program.write_text(PROGRAM_SCRIPT, encoding="utf-8")
        (self.machine / "bin").mkdir()
        for name in ("claude", "openclaw", "custom-worker"):
            path = self.machine / "bin" / name
            path.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(program))} '
                            f'{name} "$@"\n', encoding="utf-8")
            path.chmod(0o755)
        contract = json.loads(swarm_runner.DEFAULT_CONTRACT.read_text(encoding="utf-8"))
        contract["stages"]["copy"]["validators"] = ["gate:noop"]
        self.contract = self.machine / "contract.json"
        self.contract.write_text(json.dumps(contract), encoding="utf-8")

    def new_run(self, name, crash_once=False):
        run = self.machine / name
        (run / "private").mkdir(parents=True)
        (run / "intake.json").write_text('{"copy_version": "standard"}', encoding="utf-8")
        if crash_once:
            (run / "private" / "crash-once").touch()
        return run

    def swarm(self, run, runtime, *args, **env):
        """One runner process for the copy stage; returns (exit code, output)."""
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "swarm_runner.py"), str(run), "--stages", "copy",
             "--runtime", runtime, "--contract", str(self.contract), *args],
            text=True, capture_output=True, timeout=300,
            env={"PATH": str(self.machine / "bin"), "HOME": str(self.machine),
                 "OPENCLAW_DATA_DIR": str(self.machine), "SWARM_TEST_MACHINE": str(self.machine), **env})
        return proc.returncode, proc.stdout + proc.stderr

    def spawn(self, runtime, command, run, brief, note="note.md"):
        """(argument list, result) of one start that times out at once: no program runs."""
        runner = swarm_runner.Runner(run, self.contract, {}, {}, runtime, command, stages=["copy"])
        with mock.patch.object(swarm_runner.governed_runner, "admit"), \
                mock.patch.object(swarm_runner.subprocess, "run",
                                  side_effect=subprocess.TimeoutExpired(command, 1)) as start:
            result = runner.spawn_worker(runner.nodes["copy:work:stage"], brief, note, 1)
        return start.call_args.args[0], result

    def noted(self, file_name):
        path = self.machine / file_name
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] \
            if path.is_file() else []

    def assert_recorded(self, run, work, review):
        """Every place that holds a session holds the given ones, and their readers accept them."""
        private = run / "private"

        def load(rel):
            return json.loads((private / rel).read_text(encoding="utf-8"))
        nodes = load("runner-state.json")["nodes"]
        node = nodes["copy:work:stage"]
        self.assertEqual([a["session"] for a in node["attempts"]], work)
        self.assertEqual(node["session_id"], work[-1])
        node = nodes["copy:review:stage"]
        self.assertEqual([a["session"] for a in node["attempts"]], [review])
        self.assertEqual((node["session_id"], node["assignment"]["session_id"]), (review, review))
        logged = [json.loads(line) for line in
                  (private / "runner-log.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([e["session"] for e in logged if e["event"] == "work_done"], [work[-1]])
        self.assertEqual(load("receipts/copy.json")["author_session"], work[-1])
        written = load("reviews/copy/stage.review.json")
        self.assertEqual((written["author_session"], written["reviewer_session"], written["independent_review"]),
                         (work[-1], review, True))
        self.assertEqual(load("state.json")["stages"]["copy"]["status"], "closed")

    def test_d16fu4_a2_a3_claude_starts_and_the_records_name_the_id_it_got(self):
        for runtime in CLAUDE_RUNTIMES:
            with self.subTest(runtime=runtime):
                before = len(self.noted("claude.sessions"))
                run = self.new_run(runtime)
                code, out = self.swarm(run, runtime)
                self.assertEqual(self.noted("claude.refused"), [])
                self.assertEqual(code, 0, out)
                work, review = self.noted("claude.sessions")[before:]
                self.assertEqual([str(uuid.UUID(x)) for x in (work, review)], [work, review])
                self.assert_recorded(run, [work], review)

    def test_d16fu4_a2_a3_every_start_on_one_machine_has_its_own_id(self):
        first, second = self.new_run("first", crash_once=True), self.new_run("second")
        for run, runtime in zip((first, second), CLAUDE_RUNTIMES):
            code, out = self.swarm(run, runtime)
            self.assertEqual(self.noted("claude.refused"), [])
            self.assertEqual(code, 0, out)
        started = self.noted("claude.sessions")
        self.assertEqual((len(started), len(set(started))), (5, 5))  # the retry is a start of its own
        self.assert_recorded(first, started[:2], started[2])
        self.assert_recorded(second, started[3:4], started[4])

    def test_a_reviewer_whose_paper_alone_is_refused_writes_it_once_more(self):
        """A whole build was thrown out for one short note, with every mark high enough."""
        def paper(score, note, verdict="pass"):
            return json.dumps({"verdict": verdict, "criteria": {"craft": {"score": score, "note": note}}})

        short, long = paper(9, "Good."), "Read the manuscript on disk end to end against the stage rubric."
        for nth, (papers, told) in enumerate((
                ([short], None), (["no JSON"], None),
                ([short, short], "write_review.py refused the review: FAIL"),
                ([short, ""], "review worker produced no scores after 1 retry"),  # the refused paper is not read again
                (["no JSON", "no JSON"], "review scores file is not valid JSON"),
                ([short, paper(8, long)], "the reviewer changed its marks when it was asked only for its paper"),
                ([paper(9, "Bad.", "fail"), paper(9, long)], "the reviewer changed its marks when it was asked only for its paper"))):
            with self.subTest(papers=papers):
                run = self.new_run(f"paper-{nth}")
                (run / "private/review-papers").write_text(json.dumps(papers), encoding="utf-8")
                code, out = self.swarm(run, "claude-nine")
                nodes = json.loads((run / "private/runner-state.json").read_text(encoding="utf-8"))["nodes"]
                review = nodes["copy:review:stage"]
                self.assertEqual((review["status"], len(review["attempts"])), ("blocked" if told else "done", 2), out)
                self.assertIn(told or "", review.get("blocked_reason") or "")
                self.assertEqual(len(nodes["copy:work:stage"]["attempts"]), 1, "the words are not written again")
                brief = (run / "private/briefs/copy-stage-review-attempt2.md").read_text(encoding="utf-8")
                self.assertIn("is not valid JSON" if papers[0] == "no JSON" else "note is 5 characters; at least 40 required"
                              if papers[0] == short else "note is 4 characters", brief)

    def test_the_words_of_a_page_have_30_minutes_and_every_worker_is_told_its_own_time(self):
        """A real first draft was cut off at 15 minutes, with its last file still to write."""
        run = self.new_run("time")
        (run / "brief.md").write_text("The brief.\n", encoding="utf-8")
        runner = swarm_runner.Runner(run, self.contract, {}, {}, "generic-shell", "custom-worker", stages=["copy", "font-action-plan"])
        minutes = {name: runner.timeout_for(node) / 60 for name, node in runner.nodes.items() if node["kind"] != "stageclose"}
        self.assertEqual(minutes, {"copy:work:stage": 30, "copy:review:stage": 10, "font-action-plan:work:stage": 15})
        with mock.patch.object(swarm_runner.governed_runner, "admit"), \
                mock.patch.object(swarm_runner.subprocess, "run", side_effect=subprocess.TimeoutExpired("custom-worker", 1)) as start:
            for name in minutes:
                node = runner.nodes[name]
                runner.spawn_worker(node, run / "brief.md", "note.md", runner.timeout_for(node))
        self.assertEqual([(one.kwargs["timeout"], one.kwargs["env"]["SKILL71_WORKER_SECONDS"]) for one in start.call_args_list],
                         [(1800, "1800"), (600, "600"), (900, "900")])

    def test_d16fu4_a3_a_start_that_times_out_is_recorded_under_its_id(self):
        for runtime in CLAUDE_RUNTIMES:
            with self.subTest(runtime=runtime):
                run = self.new_run(runtime)
                (run / "brief.md").write_text("The brief.\n", encoding="utf-8")
                argv, result = self.spawn(runtime, swarm_runner.RUNTIME_TEMPLATES[runtime], run, run / "brief.md")
                self.assertTrue(result["timed_out"])
                self.assertEqual(result["session"], argv[argv.index("--session-id") + 1])

    def test_openclaw_works_and_reviews_in_two_sessions_beside_the_gateway_and_on_an_older_box(self):
        for name, env in (("exec", {}), ("older", {"OPENCLAW_OLDER_HELP": OLDER_HELP})):
            with self.subTest(name):
                before = len(self.noted("openclaw.args"))
                run = self.new_run(name)
                code, out = self.swarm(run, "openclaw", **env)
                self.assertEqual(code, 0, out)
                work, review = self.noted("openclaw.sessions")[before:]
                self.assertNotEqual(work, review)
                self.assertEqual(self.noted("openclaw.args")[before:], [
                    ["agent", *(["--local", "--session-id", session] if env else ["exec"]), "--message-file",
                     f"{run}/private/briefs/copy-stage-{kind}-attempt1.md"]
                    for kind, session in (("work", work), ("review", review))])
                self.assert_recorded(run, [work], review)

    def test_an_openclaw_that_can_do_neither_says_so(self):
        code, out = self.swarm(self.new_run("run"), "openclaw", OPENCLAW_OLDER_HELP="Usage: openclaw agent [options]\n  --local")
        self.assertEqual((code, self.noted("openclaw.args")), (2, []), out)
        self.assertIn("update OpenClaw to 2026.8.1 or newer", out)

    def test_a_dated_model_id_is_its_family_and_an_unknown_name_is_not(self):
        for dated, family in (
                ("deepseek-v4.1-flash-20261017", "deepseek-flash"), ("deepseek-v4.1-flash-2026-10-17", "deepseek-flash"),
                ("deepseek-v4.1-flash-1017", "deepseek-flash"), ("deepseek-v4-flash-260423", "deepseek-flash"),
                ("deepseek-flash-20261224", "deepseek-flash"), ("deepseek-chat-0324", "deepseek-chat"),
                ("deepseek-v4-" + "pro-20260423:cloud", "deepseek-" + "pro")):
            self.assertEqual(page_model._family(dated), family, dated)
        for name in ("deepseek-v4.1-flash-lite-20261017", "deepseek-v4.1-flash-9999", "deepseek-v4.1-flash-20261017-x",
                     "deepseek-v4.1-flash-2", "deepseek-v5-mini-20261017", "other-flash-20261017"):
            self.assertNotIn(page_model._family(name), {page_model.PROVEN, *page_model.CANNOT}, name)
            self.assertIn("is not proven for pages yet", page_model.words_for(name)[1])

    def test_a_model_that_cannot_make_a_page_is_named_before_the_first_worker(self):
        def box(model, **more):
            return {"OPENCLAW_MODELS": json.dumps({"resolvedDefault": model, **more})}
        (self.machine / ".claude").mkdir()
        cases = (  # runtime, environment, what claude-nine's own settings say, the exit, the words
            ("openclaw", box("deepseek/deepseek-chat"), None, 2, "never passed the page checks. Connect deepseek-flash"),
            ("openclaw", box("deepseek/deepseek-v4-" + "pro"), None, 2, "cannot see pictures"),
            ("openclaw", box("deepseek/deepseek-v4-" + "pro", imageModel="deepseek/deepseek-flash"), None, 0, "not proven for pages yet"),
            ("openclaw", box("some/other-model"), None, 0, "some/other-model, is not proven for pages yet"),
            ("openclaw", box("deepseek/deepseek-flash"), None, 0, None),
            ("openclaw", {"OPENCLAW_MODELS": "no answer"}, None, 0, None),
            ("claude-nine", {}, "ds/deepseek-chat[1m]", 2, "never passed the page checks"),
            ("claude-nine", {"ANTHROPIC_MODEL": "ds/deepseek-flash"}, "ds/deepseek-chat", 0, None),
            ("claude-nine", {}, "deepseek-chain[1m]", 0, "deepseek-chain, is not proven for pages yet"),
            ("openclaw", box("ollama/deepseek-v4.1-flash:cloud"), None, 0, None),
            ("openclaw", box("openrouter/deepseek/deepseek-v4.1-flash"), None, 0, None),
            ("openclaw", box("ollama/deepseek-v4-" + "pro:cloud"), None, 2, "cannot see pictures"),
            ("openclaw", box("deepseek/deepseek-v4-" + "pro-20260423"), None, 2, "cannot see pictures"),
            ("openclaw", box("openrouter/deepseek/deepseek-v4.1-flash-2026-10-17"), None, 0, None))
        for number, (runtime, env, own, expected, words) in enumerate(cases):
            with self.subTest(runtime=runtime, env=env, own=own):
                (self.machine / ".claude" / "settings.json").write_text(json.dumps({"model": own}), encoding="utf-8")
                run = self.new_run(f"model-{number}")
                (run / "intake.json").write_text('{"copy_version": "standard", "design_system": 2}', encoding="utf-8")
                program = "claude" if runtime == "claude-nine" else "openclaw"
                before = len(self.noted(f"{program}.args"))
                code, out = self.swarm(run, runtime, **env)
                self.assertEqual(code, expected, out)
                self.assertEqual(len(self.noted(f"{program}.args")) - before, 0 if expected else 2, out)
                if words:
                    self.assertIn(words, out)
                else:
                    self.assertNotIn("The connected AI model", out)

    def test_a_run_of_design_system_1_and_a_worker_command_of_the_callers_own_go_on(self):
        chat = {"OPENCLAW_MODELS": '{"resolvedDefault": "deepseek/deepseek-chat"}'}
        code, out = self.swarm(self.new_run("one"), "openclaw", **chat)
        self.assertEqual(code, 0, out)
        self.assertIn("never passed the page checks", out)
        run = self.new_run("own")
        (run / "intake.json").write_text('{"copy_version": "standard", "design_system": 2}', encoding="utf-8")
        code, out = self.swarm(run, "openclaw", "--worker-cmd", "custom-worker {brief}", **chat)
        self.assertEqual(code, 0, out)
        self.assertNotIn("The connected AI model", out)

    def test_d16fu4_a3_a_custom_command_is_unchanged(self):
        command = "custom-worker {stage} {item} {kind} {run_dir} {brief} {note}"
        for by_flag in (True, False):
            with self.subTest(by_flag=by_flag):
                run = self.new_run(f"by-flag-{by_flag}")
                before = len(self.noted("custom-worker.args"))
                args, env = (["--worker-cmd", command], {}) if by_flag else ([], {"SKILL71_WORKER_CMD": command})
                code, out = self.swarm(run, "claude-nine", *args, **env)
                self.assertEqual(code, 0, out)
                self.assertEqual(self.noted("custom-worker.args")[before:], [
                    ["copy", "stage", kind, str(run), f"{run}/private/briefs/copy-stage-{kind}-attempt1.md",
                     f"{run}/private/notes/copy-stage-{kind}.md"] for kind in ("work", "review")])
                self.assert_recorded(run, ["custom-worker-work-session"], "custom-worker-review-session")

    def test_d16fu5_a1_claude_gets_the_whole_brief_as_one_argument(self):
        for runtime in CLAUDE_RUNTIMES:
            with self.subTest(runtime=runtime):
                before = len(self.noted("claude.args"))
                run = self.new_run(runtime, crash_once=True)
                code, out = self.swarm(run, runtime)
                self.assertEqual(code, 0, out)
                briefs = [(run / "private" / "briefs" / f"copy-stage-{start}.md").read_bytes().decode("utf-8")
                          for start in ("work-attempt1", "work-attempt2", "review-attempt1")]
                self.assertIn('{note} "$(cat {brief})"', briefs[1])
                started = self.noted("claude.args")[before:]
                self.assertEqual([args[:2] + args[3:] for args in started],
                                 [["--print", "--session-id", brief] for brief in briefs])

    def test_d16fu5_a2_a_run_folder_with_a_space_works_for_every_worker_command(self):
        custom = "custom-worker --run={run_dir} {note} '{stage} of {item}' {brief}"
        for runtime, program, command in (("openclaw", "openclaw", []), ("claude-nine", "claude", []),
                                          ("claude-code", "claude", []),
                                          ("generic-shell", "custom-worker", ["--worker-cmd", custom])):
            with self.subTest(runtime=runtime):
                before = len(self.noted(f"{program}.args"))
                run = self.new_run(f"{runtime} run  folder")
                code, out = self.swarm(run, runtime, *command)
                self.assertEqual(code, 0, out)
                expected = []
                for kind, session in zip(("work", "review"), self.noted(f"{program}.sessions")[before:]):
                    brief = run / "private" / "briefs" / f"copy-stage-{kind}-attempt1.md"
                    expected.append({
                        "openclaw": ["agent", "exec", "--message-file", str(brief)],
                        "claude": ["--print", "--session-id", session, brief.read_text(encoding="utf-8")],
                        "custom-worker": [f"--run={run}", f"{run}/private/notes/copy-stage-{kind}.md",
                                          "copy of stage", str(brief)]}[program])
                self.assertEqual(self.noted(f"{program}.args")[before:], expected)

    def test_d16fu5_a2_a_validator_gets_a_path_with_a_space_as_one_argument(self):
        run = self.new_run("run folder")
        (run / "copy").mkdir()
        (run / "copy" / "public-copy.md").touch()
        runner = swarm_runner.Runner(run, self.contract, {}, {}, "openclaw", "openclaw", stages=["copy"])
        check = "import pathlib, sys; sys.exit([pathlib.Path(a).exists() for a in sys.argv[1:]] != [True, True])"
        runner.contract["stages"]["copy"]["validators"] = [f"python3 -c '{check}' {{file}} {{sauce}} {{run_dir}}"]
        self.assertEqual(runner.run_validators_for("copy", "copy/public-copy.md"), [])
        self.assertEqual(len(runner.run_validators_for("copy", "copy/missing.md")), 1)

    def test_d16fu5_a3_a_command_without_a_space_in_its_paths_is_unchanged(self):
        custom = "worker -x '{stage} {item}' {kind}/{note} --at={run_dir} \"{brief}\" {other} \"\""
        for command, expected in (
                (swarm_runner.RUNTIME_TEMPLATES["openclaw"],
                 ["/usr/bin/env", mock.ANY, "openclaw", "agent", "exec", "--message-file", "runs/a/b.md"]),
                (custom, ["worker", "-x", "copy stage", "work/runs/a/n.md", "--at=runs/a", "runs/a/b.md",
                          "{other}", ""])):
            with self.subTest(command=command):
                self.assertEqual(self.spawn("openclaw", command, "runs/a", "runs/a/b.md", "runs/a/n.md")[0], expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
