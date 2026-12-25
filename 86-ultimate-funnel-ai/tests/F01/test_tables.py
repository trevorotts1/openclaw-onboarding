"""F01-A6 and the index: the frozen tables agree with the repository, with each other and with INDEX.md."""
import ast
import sys
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
REPOSITORY = ENGINE.parent
sys.path.insert(0, str(ENGINE))
from ufa.core.contracts import contract_tests, interfaces, records, stand_ins, tables, validate  # noqa: E402

CONTRACTS = ENGINE / "ufa" / "core" / "contracts"
OUTSIDE_HOSTS = ("vercel", "netlify", "cloudflare", "heroku", "github pages", "install_embed", "vercel_embed")


def names(name):
    return validate.load("common.json")["$defs"][name]["enum"]


class TestWhichSkill(unittest.TestCase):
    def test_every_job_has_one_skill_and_one_entry_point(self):
        rows = tables.skill_rows()
        self.assertEqual(len(rows), len({row["job"] for row in rows}))
        for row in rows:
            self.assertEqual({"job", "what", "skill", "folder", "entry_point", "features"}, set(row))
            self.assertIsInstance(row["skill"], int)
            self.assertTrue(row["folder"].startswith(f"{row['skill']:02d}-"))
            self.assertEqual(row, tables.skill_for(row["job"]))

    def test_every_job_the_engine_asks_for_has_a_row(self):
        for name, action in tables.actions().items():
            for job in action["jobs"]:
                self.assertEqual(job, tables.skill_for(job)["job"], name)

    def test_a_job_with_no_row_is_refused(self):
        for job in ("text_messages", "social_posts", "", None, "LANDING_PAGE"):
            with self.assertRaises(tables.UnknownJob):
                tables.skill_for(job)

    def test_the_table_is_the_specs_table(self):
        self.assertEqual({5, 6, 23, 29, 36, 38, 44, 45, 48, 49, 50, 55, 56, 66, 71, 74, 83}, {row["skill"] for row in tables.skill_rows()})
        self.assertEqual((6, 44, 71, 83), tuple(tables.skill_for(job)["skill"] for job in ("pages_and_forms", "records", "landing_page", "seasonal_sale")))

    def test_every_entry_point_is_really_there(self):
        for row in tables.skill_rows():
            file, _, function = row["entry_point"].partition(":")
            path = REPOSITORY / row["folder"] / file
            self.assertTrue(path.is_file(), f"{row['job']}: {row['folder']}/{file}")
            if function:
                found = {node.name for node in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(node, ast.FunctionDef)}
                self.assertIn(function, found, row["job"])

    def test_nothing_goes_to_a_host_outside_convert_and_flow(self):
        self.assertFalse({8, 62} & {row["skill"] for row in tables.skill_rows()})
        for file in ("which-skill.json", "actions.json", "steps.json"):
            text = (CONTRACTS / file).read_text(encoding="utf-8").lower()
            for host in OUTSIDE_HOSTS:
                self.assertNotIn(host, text, file)


class TestActionsAndSteps(unittest.TestCase):
    def test_every_action_is_whole(self):
        kinds = validate.load("shapes.json")["$defs"]["approval_kind"]["enum"]
        for name, action in tables.actions().items():
            self.assertFalse(validate.problems(name, {"$ref": "#/$defs/action_name"}, "common.json"), name)
            self.assertIn(action["module"], interfaces.INTERFACES)
            self.assertIn(action["approval"], (None, *kinds), name)
            for side in ("inputs", "outputs"):
                validate._known(action[side], name)
            asked = contract_tests.command(name)
            records.check("command", asked)
            records.result_for(asked, "done", "Done.", "2026-12-22T14:30:00Z", details=action["example"]["outputs"])

    def test_what_goes_live_spends_or_sends_needs_a_yes(self):
        need = {name: action["approval"] for name, action in tables.actions().items() if action["approval"]}
        self.assertEqual({"page.publish": "publish", "page.restore": "publish", "follow_up.turn_on": "publish", "ads.launch": "paid_launch",
                          "picture.make": "paid_asset_budget", "split.start": "traffic_routing", "split.finish": "traffic_routing",
                          "convert_flow.split_step": "traffic_routing", "report.send": "report_delivery", "records.write": "automation_write",
                          "form.prerequisites": "automation_write", "follow_up.draft": "automation_write", "follow_up.restore": "automation_write"}, need)

    def test_a_yes_covers_a_smaller_step_of_the_same_kind_only(self):
        covered = {name: tuple(action["covered_by"]) for name, action in tables.actions().items() if action["covered_by"]}
        self.assertEqual({"page.publish": ("page.restore",), "convert_flow.split_step": ("split.start", "split.finish"),
                          "records.write": ("form.prerequisites",),
                          "page.install": ("split.start",), "page.put_back": ("page.restore",)}, covered)
        for name, larger in covered.items():
            self.assertEqual((name, *larger), tables.approved_as(name))
            # Putting a page in needs no yes of its own until the funnel has a domain; then the larger step's yes counts.
            own = {"page.install": "traffic_routing", "page.put_back": "publish"}.get(name) or tables.actions()[name]["approval"]
            self.assertEqual({own}, {tables.actions()[other]["approval"] for other in larger})
        self.assertEqual(("later.added",), tables.approved_as("later.added"))

    def test_the_five_commands_that_need_no_model(self):
        self.assertEqual({"campaign.set_mode", "page.change_text", "page.undo", "approval.ask", "approval.act"}, set(tables.no_model_actions()))

    def test_the_steps_are_the_fixed_list(self):
        self.assertEqual(names("step_name"), list(tables.steps()))
        for step, about in tables.steps().items():
            self.assertEqual({"words", "on_board"}, set(about), step)


class TestIndex(unittest.TestCase):
    """A later worker finds every contract, event, shape, interface, stand-in and test by reading one file."""

    def test_it_names_everything_there_is(self):
        index = (CONTRACTS / "INDEX.md").read_text(encoding="utf-8")
        wanted = {f"`{path.relative_to(CONTRACTS).as_posix()}`" for path in CONTRACTS.rglob("*") if path.is_file() and path.suffix in (".py", ".json")}
        wanted |= {f"`{name}`" for name in (*records.KINDS, *validate.load("shapes.json")["$defs"], *tables.actions())}
        for name, interface in interfaces.INTERFACES.items():
            made = "`, `".join(c.__name__ + (f'("{name}")' if c is stand_ins.ModuleStandIn else "") for c in stand_ins.STAND_INS[name])
            wanted.add(f"| `{name}` | `{interface.protocol.__name__}` | {interface.built_by} | `{made}` | `{contract_tests.CONTRACT_TESTS[name].__name__}` |")
        self.assertEqual([], sorted(entry for entry in wanted if entry not in index))

    def test_no_file_names_a_place_on_one_machine(self):
        roots = ["/" + part for part in ("Users/", "Volumes/", "home/", "data/.")]
        for path in [*CONTRACTS.rglob("*"), *Path(__file__).parent.glob("*")]:
            if path.is_file() and path.suffix != ".pyc":
                text = path.read_text(encoding="utf-8")
                self.assertEqual([], [root for root in roots if root in text], path.name)

    def test_it_runs_on_the_standard_library_alone(self):
        for path in CONTRACTS.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, (ast.Import, ast.ImportFrom)) and not getattr(node, "level", 0):
                    for module in [node.module] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]:
                        self.assertIn(module.split(".")[0], {"__future__", "contextlib", "copy", "datetime", "functools", "hashlib", "inspect", "itertools",
                                                             "json", "math", "os", "pathlib", "re", "subprocess", "sys", "typing"}, path.name)


if __name__ == "__main__":
    unittest.main()
