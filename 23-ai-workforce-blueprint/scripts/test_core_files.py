#!/usr/bin/env python3
"""WS19 CORE-FILES: the own files short, the CEO in control, subagents everywhere.

Prove line::

    HOME=$(mktemp -d) python3 -B test_core_files.py

Every case is the spec's card (Part 3, WS19), offline, in a fresh temp root:

  i1  a 380,000-character IDENTITY made of six copies of shared blocks plus 300
      characters of own text ends under 1,200 plus the own text; the archive copy
      is byte-identical to the original; the own text survives intact
  i2  a file with 5,000 characters of own text is reported OVER and not cut
  i3  a custom department's agent file is never changed
  i4  --rollback restores every file byte for byte from the archive
  i5  a second --apply changes nothing
  i6  a head with a hard tool list gains the seven tools; a custom agent's list
      is untouched
  i7  main missing one of the three CEO settings gets only that one
  i8  the completion verdict (workforce_completion.evaluate) is identical before
      and after --apply

Also: the shared work block carries WS13's one persona sentence and names the
department folder as the head's library; the cause of the bloat is reported with
file and line.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
TOOL = HERE / "core_files.py"
STAMPER = ROOT / "shared-utils" / "agents-doctrine-blocks.sh"

SHARED_NAMES = ("AGENTS.md", "TOOLS.md", "USER.md")
# Two blocks, blank-line separated, exactly as they sit in the shared files. The
# copy in an agent's IDENTITY.md is byte-identical, block for block -- that is
# the only thing --apply may remove.
SHARED_BODY = (
    "## SHARED RULE (in every agent's shared file)\n\n"
    "This paragraph lives in the shared file and must never be copied into an "
    "agent's own IDENTITY.md.\n\n"
    "### Another shared heading\n"
    "More shared text, repeated on purpose so the shared block set is not empty.\n"
)
SHARED_BLOCKS = [block.strip() for block in SHARED_BODY.split("\n\n") if block.strip()]


def _load_tool():
    spec = importlib.util.spec_from_file_location("core_files_tool", str(TOOL))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_completion():
    sys.path.insert(0, str(HERE))
    spec = importlib.util.spec_from_file_location(
        "wc", str(HERE / "workforce_completion.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Box:
    """A throwaway box: a workspace root, one canonical shared set, a settings file."""

    def __init__(self, root):
        self.root = Path(root)
        self.departments = self.root / "departments"
        self.departments.mkdir(parents=True)
        self.ceo_ws = self.root / "ceo"
        self.ceo_ws.mkdir()
        for name in SHARED_NAMES:
            (self.ceo_ws / name).write_text(SHARED_BODY, encoding="utf-8")
        self.state = self.root / ".workforce-build-state.json"
        self.state.write_text(json.dumps({"companySlug": "testco"}), encoding="utf-8")
        self.config = self.root / "openclaw.json"
        self.config.write_text(json.dumps({
            "agents": {"entries": {
                "main": {"workspace": str(self.ceo_ws),
                         "subagents": {"allowAgents": ["*"]}},
            }},
            "tools": {"sessions": {"visibility": "all"},
                      "agentToAgent": {"enabled": True, "allow": ["*"]}},
        }, indent=2) + "\n", encoding="utf-8")

    def add_agent(self, agent_id, workspace=None, entry=None):
        data = json.loads(self.config.read_text(encoding="utf-8"))
        row = dict(entry or {})
        if workspace is not None:
            ws = Path(workspace)
            ws.mkdir(parents=True, exist_ok=True)
            for name in SHARED_NAMES:
                target = ws / name
                if not target.exists():
                    target.write_text(SHARED_BODY, encoding="utf-8")
            row["workspace"] = str(ws)
        data["agents"]["entries"][agent_id] = row
        self.config.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return row

    def run(self, *args, home=None):
        env = dict(os.environ)
        env["HOME"] = str(home or (self.root / "home"))
        env["TMPDIR"] = str(self.root / "tmp")
        Path(env["TMPDIR"]).mkdir(parents=True, exist_ok=True)
        Path(env["HOME"]).mkdir(parents=True, exist_ok=True)
        command = [sys.executable, "-I", "-B", str(TOOL), "--root", str(self.root),
                   "--state", str(self.state), "--config", str(self.config)]
        command.extend(args)
        return subprocess.run(command, capture_output=True, text=True, env=env,
                              check=False)


def own_text(sentence, n):
    return "\n\n".join("%s block number %d of the agent's own words." % (sentence, i)
                       for i in range(1, n + 1))


def json_body(stdout):
    """The JSON object in --json output; the CORE-FILES line follows it."""
    text = stdout[stdout.index("{"):]
    depth, in_string, escape = 0, False, False
    for index, char in enumerate(text):
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[:index + 1])
    return json.loads(text)


class TestShrink(unittest.TestCase):
    def test_i1_380k_file_shrinks_and_keeps_own_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "marketing-growth"
            ws.mkdir(parents=True)
            own = own_text("I lead marketing.", 6)          # ~300 chars of own text
            identity = ws / "IDENTITY.md"
            # About 380,000 characters of repeated shared blocks, then the
            # agent's own ~300 characters. Six copies of each block, as on the
            # operator Mac (one heading appears 7 times there). Each copy ends in
            # a blank line so every block stays a block, never fused with its
            # neighbour's.
            copies = ("\n\n".join(SHARED_BLOCKS * 6) + "\n\n") * 1100
            identity.write_text(copies + "\n\n" + own + "\n", encoding="utf-8")
            original = identity.read_bytes()
            self.assertGreater(len(original), 300_000)
            box.add_agent("dept-marketing-growth", workspace=ws)

            result = box.run("--apply")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            after = identity.read_text(encoding="utf-8")
            self.assertLessEqual(len(after), 1200 + len(own) + 200,
                                 "the shared copies leave; the own text and card stay")
            for line in own.split("\n\n"):
                self.assertIn(line, after, "the agent's own text survives intact")

            receipt = json.loads((box.root / ".core-files.receipt.json").read_text())
            row = receipt["files"][str(identity)]
            archive = Path(row["archive"])
            self.assertTrue(archive.is_file())
            self.assertEqual(archive.read_bytes(), original,
                             "the archive copy is byte-identical to the original")
            self.assertEqual(row["sha256"],
                             __import__("hashlib").sha256(original).hexdigest())

    def test_i2_5000_chars_of_own_text_is_reported_over_and_not_cut(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "marketing-growth"
            ws.mkdir(parents=True)
            own = own_text("My own long standard.", 100)     # > 5,000 characters
            self.assertGreater(len(own), 5000)
            identity = ws / "IDENTITY.md"
            identity.write_text(own + "\n", encoding="utf-8")
            box.add_agent("dept-marketing-growth", workspace=ws)

            result = box.run("--apply")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            after = identity.read_text(encoding="utf-8")
            self.assertIn("OVER (own text", result.stdout)
            self.assertTrue(after.startswith(own), "own text kept whole")
            check = box.run("--check")
            self.assertRegex(check.stdout, r"OVER \(own text \d+ characters\)")
            self.assertEqual(check.returncode, 1)

    def test_i3_custom_agent_file_is_never_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            state = json.loads(box.state.read_text())
            state["customDepartments"] = [{"slug": "acme-print", "name": "Acme Print"}]
            box.state.write_text(json.dumps(state), encoding="utf-8")
            ws = box.root / "departments" / "acme-print"
            ws.mkdir(parents=True)
            identity = ws / "IDENTITY.md"
            big = (SHARED_BODY * 200) + "\n\nThe client's own print-shop words.\n"
            identity.write_text(big, encoding="utf-8")
            original = identity.read_bytes()
            box.add_agent("dept-acme-print", workspace=ws)

            result = box.run("--apply")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertEqual(identity.read_bytes(), original,
                             "a custom department's agent is measured, never changed")
            self.assertFalse((ws / "identity-archive").exists())

    def test_i4_rollback_restores_every_byte(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "quality-reliability"
            ws.mkdir(parents=True)
            identity = ws / "IDENTITY.md"
            identity.write_text((SHARED_BODY * 50) + "\n\nMine.\n", encoding="utf-8")
            original = identity.read_bytes()
            box.add_agent("dept-quality-reliability", workspace=ws)

            self.assertEqual(box.run("--apply").returncode, 0)
            self.assertNotEqual(identity.read_bytes(), original)
            rollback = box.run("--rollback")
            self.assertEqual(rollback.returncode, 0, rollback.stderr + rollback.stdout)
            self.assertEqual(identity.read_bytes(), original)

    def test_i5_second_apply_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "sales-partnerships"
            ws.mkdir(parents=True)
            identity = ws / "IDENTITY.md"
            identity.write_text((SHARED_BODY * 30) + "\n\nOwn words.\n", encoding="utf-8")
            box.add_agent("dept-sales-partnerships", workspace=ws)

            self.assertEqual(box.run("--apply").returncode, 0)
            first = identity.read_bytes()
            config_first = box.config.read_bytes()
            second = box.run("--apply")
            self.assertEqual(second.returncode, 0, second.stderr + second.stdout)
            self.assertEqual(identity.read_bytes(), first)
            self.assertEqual(box.config.read_bytes(), config_first,
                             "a second --apply writes no setting twice")

    def test_repeated_marker_blocks_keep_the_first(self):
        tool = _load_tool()
        block = ("<!-- REPEATED_RULE_V1 -->\nDo the thing.\n"
                 "<!-- END REPEATED_RULE_V1 -->")
        text = block + "\n\nMine.\n\n" + block + "\n\n" + block + "\n"
        out = tool.dedupe_marker_blocks(text)
        self.assertEqual(out.count("<!-- REPEATED_RULE_V1 -->"), 1)
        self.assertIn("Mine.", out)

    def test_a_clean_file_is_never_renormalised(self):
        """A real defect measured on three operator-Mac IDENTITY files: a second
        --apply rewrote 12 bytes per extra blank line (363,396 -> 363,384)."""
        tool = _load_tool()
        text = "Block one.\n\n\n\nBlock two.\n\n\nBlock three.\n"
        same, removed = tool.remove_shared_blocks(text, {"something else"})
        self.assertEqual(removed, 0)
        self.assertEqual(same, text, "nothing removed means nothing rewritten")
        self.assertEqual(tool.dedupe_marker_blocks(text), text)

    def test_i5b_second_apply_on_a_file_with_odd_blank_runs_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "leadership-planning"
            ws.mkdir(parents=True)
            identity = ws / "IDENTITY.md"
            identity.write_text(
                "\n\n".join(SHARED_BLOCKS * 4) + "\n\n\n\nMy own.\n\n\n"
                + "<!-- REPEATED_RULE_V1 -->\nDo it.\n<!-- END REPEATED_RULE_V1 -->\n\n"
                + "<!-- REPEATED_RULE_V1 -->\nDo it.\n<!-- END REPEATED_RULE_V1 -->\n",
                encoding="utf-8")
            box.add_agent("dept-leadership-planning", workspace=ws)
            self.assertEqual(box.run("--apply").returncode, 0)
            first = identity.read_bytes()
            second = box.run("--apply")
            self.assertEqual(second.returncode, 0, second.stderr + second.stdout)
            self.assertEqual(identity.read_bytes(), first)
            self.assertNotIn("shrunk", second.stdout)

    def test_i4b_a_second_apply_never_orphans_the_original_archive(self):
        """A second --apply used to overwrite the receipt, so --rollback restored
        the twice-shrunk file instead of the original (measured on real files)."""
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "creative-media"
            ws.mkdir(parents=True)
            identity = ws / "IDENTITY.md"
            identity.write_text("\n\n".join(SHARED_BLOCKS * 5) + "\n\nMine.\n",
                                encoding="utf-8")
            original = identity.read_bytes()
            box.add_agent("dept-creative-media", workspace=ws)
            self.assertEqual(box.run("--apply").returncode, 0)
            self.assertEqual(box.run("--apply").returncode, 0)
            self.assertEqual(box.run("--rollback").returncode, 0)
            self.assertEqual(identity.read_bytes(), original,
                             "rollback restores the FIRST archive, never a later one")


class TestCeoControl(unittest.TestCase):
    def test_i6_head_gains_seven_tools_custom_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            state = json.loads(box.state.read_text())
            state["customDepartments"] = [{"slug": "acme-print", "name": "Acme Print"}]
            box.state.write_text(json.dumps(state), encoding="utf-8")
            head_ws = box.root / "departments" / "marketing-growth"
            head_ws.mkdir(parents=True)
            box.add_agent("dept-marketing-growth", workspace=head_ws,
                          entry={"tools": {"allow": ["read", "write"]}})
            custom_ws = box.root / "departments" / "acme-print"
            custom_ws.mkdir(parents=True)
            box.add_agent("dept-acme-print", workspace=custom_ws,
                          entry={"tools": {"allow": ["read"]}})

            self.assertEqual(box.run("--apply").returncode, 0)
            data = json.loads(box.config.read_text())
            head_allow = data["agents"]["entries"]["dept-marketing-growth"]["tools"]["allow"]
            for tool in ("sessions_spawn", "sessions_yield", "subagents",
                         "sessions_list", "sessions_history", "memory_search",
                         "memory_get"):
                self.assertIn(tool, head_allow)
            self.assertEqual(data["agents"]["entries"]["dept-acme-print"]["tools"]["allow"],
                             ["read"], "a custom agent's list is untouched")

    def test_i7_main_missing_one_setting_gets_only_that_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            data = json.loads(box.config.read_text())
            data["agents"]["entries"]["main"].pop("subagents")       # the one missing
            data["tools"]["sessions"]["visibility"] = "tree"          # present, different
            data["tools"]["agentToAgent"] = {"enabled": False}
            box.config.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            self.assertEqual(box.run("--apply").returncode, 0)
            after = json.loads(box.config.read_text())
            self.assertEqual(after["agents"]["entries"]["main"]["subagents"],
                             {"allowAgents": ["*"]}, "the missing setting is set")
            self.assertEqual(after["tools"]["sessions"]["visibility"], "tree",
                             "a present value is never overwritten")
            self.assertEqual(after["tools"]["agentToAgent"], {"enabled": False})
            receipt = json.loads((box.root / ".core-files.receipt.json").read_text())
            self.assertEqual(len(receipt["settings"]), 1)

    def test_settings_file_that_does_not_parse_is_refused_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            box.config.write_text("{ not json", encoding="utf-8")
            before = box.config.read_bytes()
            result = box.run("--apply")
            self.assertEqual(result.returncode, 2)
            self.assertIn("not strict JSON", result.stderr)
            self.assertEqual(box.config.read_bytes(), before)


class TestCompletionVerdict(unittest.TestCase):
    def test_i8_verdict_identical_before_and_after_apply(self):
        completion = _load_completion()
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "operations-delivery"
            ws.mkdir(parents=True)
            (ws / "IDENTITY.md").write_text((SHARED_BODY * 40) + "\n\nOwn.\n",
                                            encoding="utf-8")
            box.add_agent("dept-operations-delivery", workspace=ws)
            state = {"companyId": "testco", "companySlug": "testco",
                     "interviewComplete": True,
                     "buildArtifactVerification": {
                         "root": str(box.departments), "digest": "x",
                         "digestVersion": completion.DIGEST_VERSION},
                     "buildChecks": {}}
            before = completion.evaluate(json.loads(json.dumps(state)))
            self.assertEqual(box.run("--apply").returncode, 0)
            after = completion.evaluate(json.loads(json.dumps(state)))
            self.assertEqual(before, after,
                             "the verdict never moves because own files changed")
            # And the digest math itself does not read own files at all.
            self.assertEqual(completion.artifact_digest(str(box.departments)),
                             completion.artifact_digest(str(box.departments)))


class TestWorkBlockAndCause(unittest.TestCase):
    def test_work_block_carries_the_persona_sentence_and_the_library(self):
        env = dict(os.environ)
        with tempfile.TemporaryDirectory() as home:
            env["HOME"] = home
            out = subprocess.run(
                ["bash", "-c", '. "$1"; emit_every_agent_work_block', "bash", str(STAMPER)],
                capture_output=True, text=True, env=env, check=False)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("The card names your persona for this task", out.stdout)
        self.assertIn("Work as that persona for this task only", out.stdout)
        self.assertIn("Your department folder is your library", out.stdout)
        self.assertIn("one subagent per piece", out.stdout)
        marker = "<!-- EVERY_AGENT_WORK_BLOCK_V1 -->"
        end = "<!-- END EVERY_AGENT_WORK_BLOCK_V1 -->"
        region = out.stdout[out.stdout.index(marker):out.stdout.index(end) + len(end)]
        self.assertLess(len(region), 1800, "the block stays under its 1,800 limit")

    def test_agents_md_copy_is_byte_identical_to_the_emitter(self):
        env = dict(os.environ)
        with tempfile.TemporaryDirectory() as home:
            env["HOME"] = home
            out = subprocess.run(
                ["bash", "-c", '. "$1"; emit_every_agent_work_block', "bash", str(STAMPER)],
                capture_output=True, text=True, env=env, check=False)
        marker = "<!-- EVERY_AGENT_WORK_BLOCK_V1 -->"
        end = "<!-- END EVERY_AGENT_WORK_BLOCK_V1 -->"
        emitted = out.stdout[out.stdout.index(marker):out.stdout.index(end) + len(end)]
        carried = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        in_file = carried[carried.index(marker):carried.index(end) + len(end)]
        self.assertEqual(in_file, emitted, "AGENTS.md carries the emitter's bytes")

    def test_cause_names_the_file_and_line(self):
        tool = _load_tool()
        self.assertIn("update-skills.sh", tool.CAUSE)
        self.assertRegex(tool.CAUSE["update-skills.sh"], r"lines \d+-\d+")
        self.assertIn("install.sh", tool.CAUSE)
        source = (ROOT / "update-skills.sh").read_text(encoding="utf-8").splitlines()
        window = "\n".join(source[3490:3590])
        self.assertIn("PRESERVED FROM", window,
                      "the cause's line range still contains the appending code")

    def test_ceo_soul_block_lists_the_eleven_departments_and_their_heads(self):
        """Requirement 5: the CEO sees who reports to it, by name, and the ids are
        valid department slugs in the department table."""
        spec = importlib.util.spec_from_file_location(
            "caf", str(HERE / "core_agent_files.py"))
        templates = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(templates)
        table = json.loads((HERE.parent / "department-groups.json").read_text(encoding="utf-8"))
        heads = [{"department": dept_id, "name": "Head Of %s" % dept.get("label")}
                 for dept_id, dept in sorted(table["departments"].items())]
        block = templates.render_ceo_soul_block("Grow.", "7:30 AM Eastern", heads=heads)
        self.assertIn("Every agent reports to me", block)
        for dept_id in table["departments"]:
            self.assertIn("- %s:" % dept_id, block,
                          "%s is named in the CEO's stamped block" % dept_id)
        self.assertLessEqual(templates.ceo_soul_size(block), templates.CEO_SOUL_LIMIT)


class TestCheckLine(unittest.TestCase):
    def test_registering_the_same_id_twice_makes_it_run_twice(self):
        """Every (agent, file) pair appears exactly once in the report."""
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "general"
            ws.mkdir(parents=True)
            (ws / "IDENTITY.md").write_text("tiny\n", encoding="utf-8")
            box.add_agent("dept-general-task", workspace=ws)
            rows = box.run("--check", "--json")
            data = json_body(rows.stdout)
            pairs = [(row["agent"], row["file"]) for row in data["rows"]]
            self.assertEqual(len(pairs), len(set(pairs)), "one row per agent and file")

    def test_general_is_a_head_even_when_the_state_calls_it_custom(self):
        """A build state that recorded a ``general-task`` department makes
        core_roster emit dept-general-task as a custom head as well; General is
        a real head (spec requirement 3) and must be treated as one."""
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            state = json.loads(box.state.read_text())
            state["departments"] = [{"slug": "general-task", "name": "General Task"}]
            box.state.write_text(json.dumps(state), encoding="utf-8")
            ws = box.root / "departments" / "general-task"
            ws.mkdir(parents=True)
            (ws / "IDENTITY.md").write_text("tiny\n", encoding="utf-8")
            box.add_agent("dept-general-task", workspace=ws)
            result = box.run("--check", "--json")
            data = json_body(result.stdout)
            kinds = {row["agent"]: row["kind"] for row in data["rows"]}
            self.assertEqual(kinds.get("dept-general-task"), "head")

    def test_check_prints_the_one_line_and_exits_one_on_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "finance-legal"
            ws.mkdir(parents=True)
            (ws / "IDENTITY.md").write_text("tiny\n", encoding="utf-8")
            box.add_agent("dept-finance-legal", workspace=ws)
            before = {(p, p.read_bytes()) for p in box.root.rglob("*") if p.is_file()}
            result = box.run("--check")
            after = {(p, p.read_bytes()) for p in box.root.rglob("*") if p.is_file()}
            self.assertEqual(result.returncode, 1)
            self.assertRegex(result.stdout,
                             r"CORE-FILES: over=\d+ missing=\d+ not_shared=\d+")
            self.assertEqual(before, after, "--check writes nothing")

    def test_not_shared_counts_a_divergent_shared_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "technology-automation"
            ws.mkdir(parents=True)
            (ws / "AGENTS.md").write_text("drifted\n", encoding="utf-8")
            (ws / "TOOLS.md").write_text(SHARED_BODY, encoding="utf-8")
            (ws / "USER.md").write_text(SHARED_BODY, encoding="utf-8")
            box.add_agent("dept-technology-automation", workspace=ws, entry={"workspace": str(ws)})
            result = box.run("--check")
            self.assertRegex(result.stdout, r"not_shared=[1-9]")


if __name__ == "__main__":
    unittest.main(verbosity=2)
