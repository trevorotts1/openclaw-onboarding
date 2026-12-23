"""INT1FU2-A1 to A6: the run lines in the skill documents, checked against the real engine.

The action names and the inputs are checked against the engine itself: the real action table
(`ufa.core.contracts.tables.actions()`) and the real dispatcher the composition builds
(`ufa.campaign.composition.Engine(host).dispatcher`), never against another document.
"""
from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2]
ROOT = SKILL.parent
if str(SKILL) not in sys.path:
    sys.path.insert(0, str(SKILL))

from ufa.campaign.composition import Engine  # noqa: E402
from ufa.campaign.workorders.work_orders import WORK_ORDER_TEXT  # noqa: E402
from ufa.core.contracts import stand_ins, tables, validate  # noqa: E402
from ufa.core.store import StoreConnector  # noqa: E402

RUN = "python3 -m ufa.campaign.commands.run"
RUN_LINE = (RUN + " --client <id> --run <id> --action <name> --inputs-file <json> "
            "[--target-file <json>] [--approval <id>]")
FORMS = (
    RUN_LINE,
    RUN + " connect --client <id> --location <id> --domain <host>",
    RUN + " prove --client <id>",
    RUN + " count --client <id> --run <id> --kind sign_up|payment|booking|attendance --file <json>",
)
GROUPS = "23-ai-workforce-blueprint/department-groups"
PROCEDURES = {
    "UFA-01": GROUPS + "/marketing-growth/universal-sops/funnel-optimization/UFA-01-CAMPAIGN-SETUP.md",
    "UFA-02": GROUPS + "/marketing-growth/universal-sops/funnel-optimization/UFA-02-ADS-AND-LAUNCH-GATE.md",
    "UFA-03": GROUPS + "/marketing-growth/universal-sops/funnel-optimization/UFA-03-PAGES-IN-CONVERT-AND-FLOW.md",
    "UFA-04": GROUPS + "/marketing-growth/universal-sops/funnel-optimization/UFA-04-FORMS-FIELDS-TAGS-WORKFLOWS.md",
    "UFA-05": GROUPS + "/marketing-growth/universal-sops/funnel-optimization/UFA-05-TRACKING-TESTS-WEEKLY-REPORT.md",
    "UFA-06": GROUPS + "/marketing-growth/universal-sops/funnel-optimization/UFA-06-ALERTS-UNDO-RECOVERY.md",
    "UFA-07-1": GROUPS + "/technology-automation/universal-sops/signature-page-craft/UFA-07-1-CHOOSE-THE-LOOK.md",
    "UFA-07-2": GROUPS + "/technology-automation/universal-sops/signature-page-craft/UFA-07-2-THE-LOOK-AND-REPAIR.md",
    "UFA-07-3": GROUPS + "/technology-automation/universal-sops/signature-page-craft/UFA-07-3-VERSION-B-AND-LEARNING.md",
}
DOCS = ("SKILL.md", "INSTRUCTIONS.md", "INSTALL.md", "EXAMPLES.md")
WORK_ORDER_MARKERS = ("<!-- WORK-ORDER-TEXT:BEGIN -->", "<!-- END WORK-ORDER-TEXT -->")
FILE_SUFFIXES = (".json", ".md", ".py", ".txt", ".sh", ".html", ".skill", ".yaml", ".yml", ".csv", ".js", ".mjs")
ACTION_SHAPE = re.compile(r"^[a-z][a-z_]*\.[a-z][a-z_]*$")


def full_run_line():
    return re.compile(re.escape(RUN) + r" --client <id> --run <id> --action ([a-z_]+\.[a-z_]+) --inputs-file (\S+)")


def schema_of(dispatcher, action):
    schema = dispatcher._inputs[action]
    while isinstance(schema, dict) and "$ref" in schema:
        schema, _ = validate.resolve(schema["$ref"], "actions.json")
    return schema


class TestRunLinesAgainstTheEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="ufa-int1fu2-")
        cls.addClassCleanup(folder.cleanup)
        path = str(Path(folder.name) / "store.sqlite3")
        host = stand_ins.OpenClawHostStandIn(folder.name, connect=lambda: StoreConnector().connect(path))
        cls.engine = Engine(host)
        cls.dispatcher = cls.engine.dispatcher
        cls.handlers = cls.dispatcher._handlers

    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def section(self, text, heading):
        start = text.index(heading) + len(heading)
        rest = text[start:]
        end = rest.find("\n## ")
        return rest if end < 0 else rest[:end]

    def owned_texts(self):
        for rel in DOCS:
            yield rel, self.read("86-ultimate-funnel-ai/" + rel)
        for name, rel in PROCEDURES.items():
            yield name, self.read(rel)

    # ---- the engine, and that the checks have a control -------------------------------
    def test_a6_the_real_dispatcher_and_action_table_are_what_is_checked(self):
        self.assertTrue(set(tables.actions()) <= set(self.handlers), "every action of actions.json is live")
        for name in ("campaign.start", "page.build", "ads.launch", "campaign.set_mode", "test.register"):
            self.assertIn(name, self.handlers)
        control = "made.up.action"
        self.assertNotIn(control, self.handlers)
        props = schema_of(self.dispatcher, "page.build")["properties"]
        self.assertIn("page_key", props)
        self.assertNotIn("not_an_input", props)

    # ---- A1 and A5: SKILL.md -----------------------------------------------------------
    def test_a1_skill_md_has_how_to_ask_the_engine(self):
        text = self.read("86-ultimate-funnel-ai/SKILL.md")
        self.assertIn("## How to ask the engine", text)
        asking = self.section(text, "## How to ask the engine")
        for form in FORMS:
            self.assertIn(form, asking, form)
        self.assertIn("skill folder", asking)
        self.assertIn("86-ultimate-funnel-ai/", asking)
        self.assertIn("INSTALL.md", asking)
        self.assertIn("one JSON line", asking)
        self.assertIn("`0` done or waiting, `3` refused, `4` failed", asking)
        for state in ("done", "waiting_on_owner", "refused", "failed"):
            self.assertIn(state, asking)

    def test_a5_skill_md_keeps_only_the_still_true_limits_and_no_not_wired_wording(self):
        text = self.read("86-ultimate-funnel-ai/SKILL.md")
        low = text.lower()
        self.assertNotIn("not wired", low)
        self.assertNotIn("f60 will", low)
        self.assertNotIn("will be wired", low)
        limits = self.section(text, "## What stays switched off")
        for phrase in ("PLAi export only", "No page reader", "No report channel", "owner proof run required"):
            self.assertIn(phrase, limits, phrase)
        install = self.read("86-ultimate-funnel-ai/INSTALL.md")
        self.assertNotIn("not wired", install.lower())
        self.assertIn("ufa/campaign/composition/", install)

    # ---- A2: INSTRUCTIONS.md, INSTALL.md, EXAMPLES.md -----------------------------------
    def test_a2_instructions_install_and_examples_carry_the_run_line(self):
        for rel in ("86-ultimate-funnel-ai/INSTRUCTIONS.md", "86-ultimate-funnel-ai/INSTALL.md"):
            text = self.read(rel)
            self.assertIn(RUN_LINE, text, rel)
            for form in FORMS[1:]:
                self.assertIn(form, text, (rel, form))
            self.assertIn("`0` done or waiting, `3` refused, `4` failed", " ".join(text.split()))
        install = " ".join(self.read("86-ultimate-funnel-ai/INSTALL.md").split())
        self.assertIn("`connect` and then `prove` are the first two commands, before `campaign.start`", install)
        examples = self.read("86-ultimate-funnel-ai/EXAMPLES.md")
        concrete = re.findall(re.escape(RUN) + r" --client client-a --run run-a --action ([a-z_]+\.[a-z_]+) --inputs-file \S+", examples)
        self.assertTrue(concrete, "EXAMPLES.md shows a real example with the run line")
        for action in concrete:
            self.assertIn(action, self.handlers)
        self.assertIn("campaign.set_mode", concrete)

    # ---- A3: the procedures ---------------------------------------------------------------
    def test_a3_each_procedure_writes_the_run_line_once_in_full(self):
        for group in ("UFA-01", "UFA-02", "UFA-04", "UFA-05", "UFA-06"):
            text = self.read(PROCEDURES[group])
            found = [m.group(1) for m in full_run_line().finditer(text)]
            self.assertEqual(1, len(found), f"{group} writes the run line once in full: {found}")
            self.assertIn(found[0], self.handlers, group)
            self.assertLessEqual(set(schema_of(self.dispatcher, found[0]).get("required", ())),
                                 set(self._inputs_of_run_line(text)), group)
        steps = [(m.group(1), line) for line in self.read(PROCEDURES["UFA-03"]).splitlines() for m in full_run_line().finditer(line)]
        self.assertEqual(["page.build", "page.install", "page.publish", "split.start", "split.finish"], [action for action, _ in steps],
                         "UFA-03 writes the run line at each of its five engine steps")
        for action, line in steps:
            self.assertEqual(tables.actions()[action]["approval"] is not None, "--approval <id>" in line, line)
        pages = {name: self.read(PROCEDURES[name]) for name in ("UFA-07-1", "UFA-07-2", "UFA-07-3")}
        found = [m.group(1) for text in pages.values() for m in full_run_line().finditer(text)]
        self.assertEqual(["page.build_version_b"], found, "UFA-07 writes the run line once in full, on page 3")
        self.assertEqual([], full_run_line().findall(pages["UFA-07-1"]))
        self.assertEqual([], full_run_line().findall(pages["UFA-07-2"]))

    def _inputs_of_run_line(self, text):
        lines = text.splitlines()
        for index, line in enumerate(lines):
            match = full_run_line().search(line)
            if not match:
                continue
            for near in lines[index + 1:index + 9]:
                taken = re.match(r"^\s*Inputs:\s*(.*)$", near)
                if taken:
                    return self._tokens(taken.group(1))
        return []

    @staticmethod
    def _tokens(text):
        first = text.split(".", 1)[0]
        if first.strip().lower().startswith("none"):
            return []
        return re.findall(r"`([^`]+)`", first)

    # ---- A6: every action name and every input named, against the engine ------------------
    def test_a6_every_action_name_named_in_the_documents_is_a_real_action(self):
        seen = set()
        for label, text in self.owned_texts():
            for token in re.findall(r"`([^`\n]+)`", text):
                if ACTION_SHAPE.match(token) and not token.endswith(FILE_SUFFIXES):
                    self.assertIn(token, self.handlers, f"{label} names {token!r}")
                    seen.add(token)
        for label, text in self.owned_texts():
            for hit in re.finditer(re.escape(RUN) + r" --client \S+ --run \S+ --action (\S+) --inputs-file", text):
                action = hit.group(1)
                if action != "<name>":
                    self.assertIn(action, self.handlers, f"{label} run line names {action!r}")
                    seen.add(action)
        self.assertTrue({"campaign.start", "campaign.set_mode", "test.register", "offer.read_profile",
                         "page.build_version_b"} <= seen)

    def test_a6_every_input_named_with_an_action_is_in_that_actions_real_input_schema(self):
        checked = 0
        for label, raw in self.owned_texts():
            text = raw
            if "WORK-ORDER-TEXT:BEGIN" in text:
                before, rest = text.split(WORK_ORDER_MARKERS[0], 1)
                _, after = rest.split(WORK_ORDER_MARKERS[1], 1)
                text = before + after  # the work-order template is checked in test_work_orders.py
            lines = text.splitlines()
            for index, line in enumerate(lines):
                taken = re.match(r"^\s*Inputs:\s*(.*)$", line)
                action = None
                if taken:
                    for back in range(index - 1, -1, -1):
                        match = full_run_line().search(lines[back])
                        if match:
                            action = match.group(1)
                            break
                else:
                    match = re.search(r"Inputs for `([a-z_]+\.[a-z_]+)`:\s*([^.]+)", line)
                    if match:
                        action, taken = match.group(1), [None, match.group(2)]
                if action is None:
                    continue
                self.assertIn(action, self.handlers, f"{label}: {action!r}")
                schema = schema_of(self.dispatcher, action)
                properties = schema.get("properties", {})
                named = self._tokens(taken[1])
                for name in named:
                    self.assertIn(name, properties, f"{label}: {action} has no input {name!r}")
                missing = [name for name in schema.get("required", ()) if name not in named]
                self.assertEqual([], missing, f"{label}: {action} names its required inputs, missing {missing}")
                checked += 1
        self.assertGreaterEqual(checked, 25, "the inputs of every named action were checked")

    def test_a4_the_work_order_text_carries_the_run_line(self):
        self.assertIn("Exact command: " + RUN + " --client {client_id} --run {run_id} --action {action} "
                      "--inputs-file inputs.json", WORK_ORDER_TEXT)
        self.assertIn("Inputs: {inputs}", WORK_ORDER_TEXT)
        instructions = self.section(self.read("86-ultimate-funnel-ai/INSTRUCTIONS.md"), WORK_ORDER_MARKERS[0])
        self.assertIn("Exact command: " + RUN + " --client <id> --run <id> --action <name> --inputs-file <json>",
                      instructions.split(WORK_ORDER_MARKERS[1])[0])


if __name__ == "__main__":
    unittest.main()
