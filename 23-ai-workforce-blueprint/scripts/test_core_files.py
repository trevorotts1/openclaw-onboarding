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
            # Fable item 8: soft-limit overage warns; --check fails only over
            # the gateway truncation limit (or missing/not_shared/chain).
            self.assertIn("over_hard=0", check.stdout)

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

    def test_p1_older_shared_tail_cut_kept_agent_covered(self):
        """FINAL P1: a head whose over-limit words are only an appended
        older shared copy (PRESERVED tail, blocks in a .bak-unify sibling),
        and a KEPT_THREE non-head (dept-presentations, roster ``kept``)
        with the same shape. Both end at or under 1,200 with the unique
        persona line intact, the whole original archived byte-identical,
        and --check clean on IDENTITY. A genuine own-text tail and a
        custom head stay whole (i2/i3)."""
        old_shared = ("## OLD SHARED RULE v1\n\nOld shared paragraph one.\n\n"
                      "## OLD SHARED RULE v2\n\nOld shared paragraph two.\n")
        marker = ("<!-- PRESERVED FROM %s AGENTS.md "
                  "(unification 20260101T000000Z) blocks=abc123 -->\n")
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            head_ws = box.root / "departments" / "marketing-growth"
            head_ws.mkdir(parents=True)
            (head_ws / "IDENTITY.md").write_text(
                "# Head\n\nUnique persona line HEAD-111.\n\n"
                + (marker % "marketing-growth") + (old_shared * 40) + "\n",
                encoding="utf-8")
            (head_ws / "AGENTS.md.bak-unify-20260101-000000").write_text(
                old_shared, encoding="utf-8")
            head_original = (head_ws / "IDENTITY.md").read_bytes()
            box.add_agent("dept-marketing-growth", workspace=head_ws)

            kept_ws = box.root / "departments" / "creative-media" / "presentations"
            kept_ws.mkdir(parents=True)
            (kept_ws / "IDENTITY.md").write_text(
                "# Pres\n\nUnique persona line KEPT-222.\n\n"
                + (marker % "presentations") + (old_shared * 30) + "\n",
                encoding="utf-8")
            (kept_ws / "AGENTS.md.bak-unify-20260101-000000").write_text(
                old_shared, encoding="utf-8")
            kept_original = (kept_ws / "IDENTITY.md").read_bytes()
            box.add_agent("dept-presentations", workspace=kept_ws)

            result = box.run("--apply")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            for ws, original, line in (
                    (head_ws, head_original, "Unique persona line HEAD-111."),
                    (kept_ws, kept_original, "Unique persona line KEPT-222.")):
                after = (ws / "IDENTITY.md").read_text(encoding="utf-8")
                self.assertLessEqual(len(after), 1200)
                self.assertIn(line, after)
                self.assertNotIn("<!-- PRESERVED FROM", after)
                self.assertNotIn("Old shared paragraph", after)
                receipt = json.loads(
                    (box.root / ".core-files.receipt.json").read_text())
                row = receipt["files"][str(ws / "IDENTITY.md")]
                self.assertEqual(Path(row["archive"]).read_bytes(), original,
                                 "archive holds the whole original byte for byte")
            check = box.run("--check", "--json")
            data = json_body(check.stdout)
            ident = [r for r in data["rows"] if r["file"] == "IDENTITY.md"]
            self.assertTrue(all(r["state"] == "OK" for r in ident),
                            "every IDENTITY.md at or under the limit after apply")
            # Second apply changes nothing.
            first = (kept_ws / "IDENTITY.md").read_bytes()
            self.assertEqual(box.run("--apply").returncode, 0)
            self.assertEqual((kept_ws / "IDENTITY.md").read_bytes(), first)
            # Rollback restores both originals byte for byte.
            self.assertEqual(box.run("--rollback").returncode, 0)
            self.assertEqual((head_ws / "IDENTITY.md").read_bytes(), head_original)
            self.assertEqual((kept_ws / "IDENTITY.md").read_bytes(), kept_original)

    def test_p1_own_text_preserved_tail_is_never_cut(self):
        """A PRESERVED tail carrying genuine own text (no archived block,
        not wholly today's shared blocks) stays whole even over the limit."""
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "marketing-growth"
            ws.mkdir(parents=True)
            own_tail = "\n\n".join(
                "Unique persona passage number %d." % i for i in range(60))
            (ws / "IDENTITY.md").write_text(
                "# Head\n\n<!-- PRESERVED FROM marketing-growth AGENTS.md "
                "(unification 20260101T000000Z) blocks=abc123 -->\n"
                + own_tail + "\n", encoding="utf-8")
            original = (ws / "IDENTITY.md").read_bytes()
            box.add_agent("dept-marketing-growth", workspace=ws)
            self.assertEqual(box.run("--apply").returncode, 0)
            after = (ws / "IDENTITY.md").read_text(encoding="utf-8")
            self.assertIn("Unique persona passage number 59.", after)
            self.assertIn("<!-- PRESERVED FROM", after)
            check = box.run("--check")
            self.assertIn("OVER (own text", check.stdout)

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

    def test_i4c_chain_rewritten_file_survives_apply_apply_rollback_byte_for_byte(self):
        """PR 4218 F2, the exact sequence a roll and the canary produce. The
        fixture carries the old-chain line INSIDE a generated span, so the
        first --apply runs the chain path and archives the untouched bytes;
        the CHAIN archive is the only copy of those bytes anywhere. A second
        --apply used to wipe the chain list from the receipt
        (receipt['chain'] = chain_changes replaced it) and the rollback then
        restored the shrink archive - the POST-rewrite file, 11 bytes short.
        After the fix every byte comes home."""
        with tempfile.TemporaryDirectory() as tmp:
            box = Box(Path(tmp) / "box")
            ws = box.root / "departments" / "marketing-growth"
            ws.mkdir(parents=True)
            identity = ws / "IDENTITY.md"
            identity.write_text("\n\n".join(SHARED_BLOCKS * 5)
                                + "\n\n<!-- BEGIN dept-head-identity -->\n"
                                  "Your chain of command: Trevor (owner) -> "
                                  "OldPersona (AI CEO) -> You.\n"
                                  "<!-- END dept-head-identity -->\n\nMine.\n",
                                encoding="utf-8")
            original = identity.read_bytes()
            self.assertIn(b"OldPersona (AI CEO)", original)
            box.add_agent("dept-marketing-growth", workspace=ws)
            self.assertEqual(box.run("--apply").returncode, 0)
            after_first = identity.read_bytes()
            self.assertNotIn(b"OldPersona (AI CEO)", after_first,
                             "the generated chain line was rewritten")
            self.assertNotEqual(after_first, original)
            self.assertEqual(box.run("--apply").returncode, 0)
            self.assertEqual(identity.read_bytes(), after_first,
                             "a second --apply changes nothing")
            self.assertEqual(box.run("--rollback").returncode, 0)
            self.assertEqual(identity.read_bytes(), original,
                             "rollback restores the ORIGINAL bytes, chain line "
                             "and all, after apply -> apply")
            receipt = json.loads((box.root / ".core-files.receipt.json").read_text())
            self.assertTrue(receipt.get("chain"),
                            "the chain rows are carried forward, not wiped")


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
    """i8, for real this time (PR 4218 F1).

    The downstream chain is apply -> resume-workforce-build.sh's plain
    ``finalize(path)`` (no flag, no refresh, checked on the state file) ->
    ``finalize_closeout``. A rewrite that moved the recorded digest popped
    buildCompletedAt and left closeout 'build-not-verified'.

    Fixture shape, measured: the SAME files --apply rewrites that are IN the
    completion digest, and nothing that is not:
      * a kept shipped agent (``dept-presentations``) at
        ``departments/creative-media/presentations/`` carrying the old-chain
        line inside its legacy generated span -- this path IS hashed (a
        specialty subfolder is not a CORE-07 head file at a department top);
      * the head's own IDENTITY.md at ``departments/creative-media/`` -- a
        CORE-07 skip inside a container; included so a reshuffle of the skip
        rule would show up as a verdict move.

    Two halves:
      * the receipt's ``coreFiles`` row (root, digest, digestVersion) re-stamps
        the verification and the settled build is exactly what it was;
      * an apply that recorded no row (row stripped by hand) cannot keep the
        settled verdict: finalize goes pending honestly.
    """

    def _fixture_box(self, root):
        box = Box(Path(root) / "box")
        # The specialty that --apply WILL rewrite, in the digest.
        specialty = box.departments / "creative-media" / "presentations"
        specialty.mkdir(parents=True)
        (specialty / "IDENTITY.md").write_text(
            "# Presentations\n\n"
            "<!-- BEGIN dept-head-identity -->\n"
            "Your chain of command: Trevor (owner) -> OldPersona (AI CEO) -> You.\n"
            "<!-- END dept-head-identity -->\n",
            encoding="utf-8")
        for name in SHARED_NAMES:
            (specialty / name).write_text(SHARED_BODY, encoding="utf-8")
        box.add_agent("dept-presentations", workspace=specialty)
        # The department head at the container top: CORE-07 skip, not hashed.
        head = box.departments / "creative-media"
        (head / "IDENTITY.md").write_text("# Head Of Creative Media\n",
                                          encoding="utf-8")
        (head / "SOUL.md").write_text("# Head Of Creative Media\nmine.\n",
                                      encoding="utf-8")
        (head / "MEMORY.md").write_text("# memory\n", encoding="utf-8")
        (head / "HEARTBEAT.md").write_text("# heartbeat\n", encoding="utf-8")
        for name in SHARED_NAMES:
            (head / name).write_text(SHARED_BODY, encoding="utf-8")
        box.add_agent("dept-creative-media", workspace=head)
        (box.root / "ceo" / "SOUL.md").write_text("# CEO\n", encoding="utf-8")
        (box.root / "ceo" / "MEMORY.md").write_text("# memory\n", encoding="utf-8")
        (box.root / "ceo" / "IDENTITY.md").write_text("# CEO\n", encoding="utf-8")
        return box

    def _verified_state(self, completion, departments):
        """A state dict exactly like a real finished box's, at the digest's own
        buildId, whose recorded digests are the REAL digests of this state and
        these bytes (the way finalize writes them: input_digest(state) on the
        same dict evaluate() will hash)."""
        state_seed = {"companyId": "testco", "companySlug": "testco",
                      "interviewComplete": True, "confirmationsComplete": True,
                      "interviewAnswers": {}, "interviewCompletedAt": None,
                      "canonicalReconciliation": {}}
        artifact = {"root": str(departments),
                    "digest": completion.artifact_digest(str(departments)),
                    "digestVersion": completion.DIGEST_VERSION,
                    "inputDigest": None,
                    "inputDigestVersion": completion.INPUT_DIGEST_VERSION}
        state = {"companyId": "testco", "companySlug": "testco",
                 "interviewComplete": True, "confirmationsComplete": True,
                 "roleLibraryStatus": "done", "sopLibraryStatus": "done",
                 "commsAutomationStatus": "done",
                 "departments": [{"slug": "creative-media", "status": "done"}],
                 "buildId": "build-19",
                 "buildChecks": {check: {"status": "pass", "buildId": "build-19",
                                         "returnCode": 0}
                                 for check in ("registration", "postBuild", "qc",
                                               "libraries")},
                 "interviewQc": {"status": "pass"},
                 "buildArtifactVerification": artifact,
                 "completionVerification": {
                     "version": 1, "buildId": "build-19", "status": "verified",
                     "companyId": "testco",
                     "unmetRequirements": [],
                     "inputDigest": artifact["inputDigest"],
                     "artifactDigest": artifact["digest"]},
                 "buildCompletedAt": "2026-12-08T18:00:00+00:00",
                 "closeoutStatus": "pending"}
        state.update(state_seed)
        artifact["inputDigest"] = completion.input_digest(state)
        state["completionVerification"]["inputDigest"] = artifact["inputDigest"]
        return state

    def test_i8_settled_build_survives_apply_and_the_resume_tick(self):
        completion = _load_completion()
        with tempfile.TemporaryDirectory() as tmp:
            box = self._fixture_box(tmp)
            departments = box.departments
            state = self._verified_state(completion, departments)
            self.assertIsNotNone(state["buildArtifactVerification"]["digest"],
                                 "the fixture IS in the digest")
            box.state.write_text(json.dumps(state, indent=2), encoding="utf-8")

            before = completion.evaluate(json.loads(json.dumps(state)))
            self.assertEqual(before, [],
                             "the fixture IS a completed build before --apply: %r"
                             % before)

            result = box.run("--apply")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

            # Sanity: the rewrite really moved the digest (the test would be a
            # tautology otherwise, the exact defect i4b/i8 had before).
            fresh = completion.artifact_digest(str(departments))
            self.assertNotEqual(fresh, state["buildArtifactVerification"]["digest"],
                                "the rewritten specialty file is in the digest")

            # The tool's receipt carries the re-derived digest (same version).
            receipt = json.loads((box.root / ".core-files.receipt.json").read_text())
            row = receipt.get("coreFiles")
            self.assertIsInstance(row, dict, "the receipt holds the coreFiles row")
            self.assertEqual(row["digestVersion"], completion.DIGEST_VERSION,
                             "the stamp is at the current DIGEST_VERSION, never dropped")
            self.assertEqual(row["artifactDigest"], fresh,
                             "the recorded digest is the digest of the rewritten bytes")
            self.assertEqual(row["root"], str(departments))

            # 1. The plain next resume tick: finalize(path) with no flag. This
            #    is where the settled receipt is re-stamped from the row.
            self.assertTrue(completion.finalize(str(box.state)),
                            "the resume tick still verifies the box")

            # 2. With the tick's settlement written, the verdict is clean on
            #    the settled state -- the same read a closeout makes.
            settled = json.loads(box.state.read_text(encoding="utf-8"))
            after = completion.evaluate(json.loads(json.dumps(settled)))
            self.assertEqual(after, before,
                             "the verdict never moves because own files changed: %r"
                             % after)
            self.assertEqual(settled.get("completionVerification", {}).get("status"),
                             "verified",
                             "the settled verification is kept through finalise")
            self.assertEqual(settled.get("buildCompletedAt"),
                             "2026-12-08T18:00:00+00:00",
                             "buildCompletedAt was NOT popped")
            self.assertEqual(settled["buildArtifactVerification"]["digest"], fresh)
            self.assertEqual(settled["buildArtifactVerification"]["digestVersion"],
                             completion.DIGEST_VERSION)
            self.assertNotIn("changed-or-missing-artifacts",
                             settled["completionVerification"]["unmetRequirements"])

    def test_i8b_unstamped_apply_cannot_keep_the_settled_verdict(self):
        """Fail-closed: if the receipt carries no coreFiles row, the rewrite
        makes the recorded digest wrong and finalize goes PENDING honestly."""
        completion = _load_completion()
        with tempfile.TemporaryDirectory() as tmp:
            box = self._fixture_box(tmp)
            state = self._verified_state(completion, box.departments)
            box.state.write_text(json.dumps(state, indent=2), encoding="utf-8")
            before = completion.evaluate(json.loads(json.dumps(state)))
            self.assertEqual(before, [])

            self.assertEqual(box.run("--apply").returncode, 0)
            # Simulate "the row never got written": strip it by hand.
            stamp_path = box.root / ".core-files.receipt.json"
            receipt = json.loads(stamp_path.read_text())
            receipt.pop("coreFiles", None)
            stamp_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n",
                                  encoding="utf-8")

            self.assertFalse(completion.finalize(str(box.state)),
                             "finalize is honestly pending without a stamp row")
            settled = json.loads(box.state.read_text(encoding="utf-8"))
            self.assertIn("changed-or-missing-artifacts",
                          settled["completionVerification"]["unmetRequirements"])
            self.assertNotEqual(settled["completionVerification"]["status"], "verified")
            self.assertIsNone(settled.get("buildCompletedAt"))

    def test_i8_final_tautology_check_removed(self):
        """The old i8's final line was artifact_digest(X) == artifact_digest(X),
        a tautology that could never fail. A same-root recomputation is only
        meaningful against a recorded digest it matches or differs from; the
        two cases above assert exactly that: the rewrite really moved the
        digest, and each half is proved against the recorded value."""
        completion = _load_completion()
        self.assertTrue(hasattr(completion, "chain_digest_stamp"),
                        "the verdict side carries its own entry point")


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
        # Item 7a: anchor by symbol/content, never a raw line number (the
        # lines 3926-3947 pin rotted twice as update-skills.sh grew).
        tool = _load_tool()
        self.assertIn("update-skills.sh", tool.CAUSE)
        self.assertIn("install.sh", tool.CAUSE)
        self.assertNotRegex(tool.CAUSE["update-skills.sh"], r"lines \d+-\d+",
                            "CAUSE must not pin a raw line-number range")
        self.assertNotRegex(tool.CAUSE["install.sh"], r"lines \d+-\d+")
        for name in ("update-skills.sh", "install.sh"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("link_shared_core_files", text, name)
            self.assertIn("PRESERVED FROM", text,
                          "the cause's named block still contains the "
                          "appending code in %s" % name)
            self.assertIn("identity-archive/PRESERVED", text, name)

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
                             r"CORE-FILES: over=\d+ over_hard=\d+ "
                             r"gateway_limit=\d+ missing=\d+ not_shared=\d+")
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
