#!/usr/bin/env python3
"""D16FU4: scripts/swarm_runner.py hands claude a session ID that claude accepts.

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
import swarm_runner  # noqa: E402

CLAUDE_RUNTIMES = ("claude-nine", "claude-code")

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
    print(f"SESSION: {session}")
note(f"{name}.sessions", session)
note(f"{name}.args", args)
crash = run / "private" / "crash-once"
if crash.is_file():
    crash.unlink()
    sys.exit(1)
if kind == "work":
    (run / "copy").mkdir(exist_ok=True)
    for rel in ("internal-manuscript.md", "public-copy.md", "copy-manifest.json"):
        (run / "copy" / rel).write_text("{}\n", encoding="utf-8")
else:
    (run / "private" / "notes" / "copy-stage-review.md.scores.json").write_text(json.dumps({
        "verdict": "pass", "criteria": {"craft": {
            "score": 9, "note": "Read the manuscript on disk end to end against the stage rubric."}}}),
        encoding="utf-8")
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

    def test_d16fu4_a3_a_start_that_times_out_is_recorded_under_its_id(self):
        for runtime in CLAUDE_RUNTIMES:
            with self.subTest(runtime=runtime):
                run = self.new_run(runtime)
                runner = swarm_runner.Runner(run, self.contract, {}, {}, runtime,
                                             swarm_runner.RUNTIME_TEMPLATES[runtime], stages=["copy"])
                with mock.patch.object(swarm_runner.governed_runner, "admit"), \
                        mock.patch.object(swarm_runner.subprocess, "run",
                                          side_effect=subprocess.TimeoutExpired("claude", 1)) as start:
                    result = runner.spawn_worker(runner.nodes["copy:work:stage"], "brief.md", "note.md", 1)
                argv = start.call_args.args[0]
                self.assertTrue(result["timed_out"])
                self.assertEqual(result["session"], argv[argv.index("--session-id") + 1])

    def test_d16fu4_a3_the_openclaw_route_is_unchanged(self):
        run = self.new_run("run")
        code, out = self.swarm(run, "openclaw")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.noted("openclaw.args"), [
            shlex.split(f"agent --local --session-id swarm-copy-stage --message-file "
                        f"{run}/private/briefs/copy-stage-{kind}-attempt1.md") for kind in ("work", "review")])
        self.assert_recorded(run, ["openclaw-work-session"], "openclaw-review-session")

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
                    shlex.split(f"copy stage {kind} {run} {run}/private/briefs/copy-stage-{kind}-attempt1.md "
                                f"{run}/private/notes/copy-stage-{kind}.md") for kind in ("work", "review")])
                self.assert_recorded(run, ["custom-worker-work-session"], "custom-worker-review-session")


if __name__ == "__main__":
    unittest.main(verbosity=2)
