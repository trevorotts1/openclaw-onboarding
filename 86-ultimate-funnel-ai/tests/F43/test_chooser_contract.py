"""F43 chooser interface, config and safety: the frozen Chooser contract, plain data, same domain, no outside call."""
from __future__ import annotations

import ast
import importlib.util
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
for entry in (str(ENGINE), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import support  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NoClient  # noqa: E402
from ufa.experiments.assignment import chooser  # noqa: E402
from ufa.experiments.assignment.chooser import Chooser, ChooserError  # noqa: E402


class TestChooserContract(contract_tests.CONTRACT_TESTS["chooser"], unittest.TestCase):
    """The real chooser passes the same class the stand-in passes."""

    def make(self):
        return Chooser()


class TestChooserConfig(unittest.TestCase):
    """The script is one fixed template filled with the destination's published pages on one domain."""

    def test_the_example_destination_makes_one_deterministic_script_with_its_pages(self):
        destination = support.example("destination")
        chooser_obj = Chooser()
        script = chooser_obj.script(destination)
        self.assertEqual(script, chooser_obj.script(destination))
        self.assertIn("https://www.example.com/solo", script)
        self.assertIn("https://www.example.com/class", script)
        self.assertTrue(script.startswith(chooser.MARK))
        self.assertEqual(1, script.count("</script>"), "only the template's own closing tag")
        self.assertEqual(1, script.count("<script"), "only the template's own opening tag")
        config = chooser_obj.config(destination)
        self.assertEqual(["main", "solo"], [p["page_key"] for p in config["pages"]],
                         "a draft page takes no traffic and is not in the chooser's list")
        self.assertEqual("main", config["default_page_key"])
        self.assertEqual("www.example.com", config["host"])
        self.assertEqual(["solo", "creators"], config["approved_tags"])
        for item in config["pages"]:
            self.assertEqual({"page_key", "address", "rules"}, set(item))
        self.assertTrue(chooser_obj.carried_by(script + "<style></style><section>Hello</section>"))
        self.assertFalse(chooser_obj.carried_by("<section>Hello</section>" + script))
        self.assertFalse(chooser_obj.carried_by("<section>Hello</section>"))
        self.assertFalse(chooser_obj.carried_by(None))

    def test_the_main_address_is_the_default_pages_own_address(self):
        self.assertEqual("https://www.example.com/class", chooser.main_address(support.example("destination")))
        self.assertIsNone(chooser.main_address(support.dest([], default=None)))
        draft_default = support.dest([support.page("main", state="draft"), support.page("solo", {"audience_tag": "solo"})])
        self.assertEqual("https://www.example.com/main", chooser.main_address(draft_default),
                         "the default page's own address is the stable main address")
        no_address = support.dest([support.page("main"), support.page("solo", {"audience_tag": "solo"})])
        no_address["pages"][0]["address"] = None
        self.assertIsNone(chooser.main_address(no_address))

    def test_a_draft_or_retired_default_page_is_not_a_live_default(self):
        for state in ("draft", "retired"):
            destination = support.dest([support.page("main", state=state), support.page("solo", {"audience_tag": "solo"})])
            self.assertIsNone(chooser.config_for(destination)["default_page_key"], state)

    def test_a_published_page_without_an_address_is_refused(self):
        destination = support.dest([support.page("main"), support.page("solo", {"audience_tag": "solo"}, address=None)])
        destination["pages"][1]["address"] = None
        with self.assertRaises(ChooserError) as caught:
            chooser.render(destination)
        self.assertIn("published but has no address", str(caught.exception))
        self.assertIn("solo", str(caught.exception))

    def test_a_page_on_another_domain_is_refused_so_only_its_own_domain_is_ever_sent_to(self):
        destination = support.dest([support.page("main"),
                                    support.page("solo", {"audience_tag": "solo"}, address="https://other.example.com/solo")])
        with self.assertRaises(ChooserError) as caught:
            chooser.config_for(destination)
        self.assertIn("other.example.com", str(caught.exception))
        self.assertIn("www.example.com", str(caught.exception))
        draft_elsewhere = support.dest([support.page("main"),
                                        support.page("other", {"keyword": ["x"]}, state="draft", address="https://other.example.com/x")])
        with self.assertRaises(ChooserError):
            chooser.config_for(draft_elsewhere)

    def test_a_destination_with_no_address_at_all_or_a_tampered_one_is_refused(self):
        empty = support.dest([], default=None)
        with self.assertRaises(ChooserError):
            chooser.config_for(empty)
        tampered = support.dest([support.page("main"), support.page("forged", {"audience_tag": "unapproved"})], tags=["solo"])
        with self.assertRaises(records.ContractError):
            chooser.config_for(tampered)

    def test_page_data_in_the_script_cannot_close_the_script_tag(self):
        destination = support.dest([
            support.page("main"),
            support.page("odd", {"campaign": ["</script><script>alert(1)</script>"]}),
        ], tags=())
        script = Chooser().script(destination)
        self.assertEqual(1, script.count("</script>"), "the planted script end was escaped")
        self.assertEqual(1, script.count("<script"), "the planted script start was escaped")
        self.assertIn("\\u003c/script\\u003e", script)
        self.assertIn("</script><script>alert(1)</script>", destination["pages"][1]["rules"]["campaign"][0],
                      "the stored data itself is unchanged")

    def test_write_keeps_the_script_in_the_run_folder_and_starts_no_child(self):
        import tempfile

        destination = support.example("destination")
        checked = []

        def no_child(*args, **kwargs):
            checked.append(args)
            raise AssertionError("the chooser must start no child process")

        with tempfile.TemporaryDirectory() as folder:
            host = stand_ins.OpenClawHostStandIn(folder, child=no_child)
            kept = chooser.write(host, "client-a", "run-a", destination, page_key="main")
            self.assertEqual("runs/client-a/run-a/chooser/main-chooser.html", kept)
            self.assertEqual(Chooser().script(destination), host.fetch_file("client-a", "run-a", kept).decode("utf-8"))
            self.assertEqual([], host.children)
            self.assertEqual([], checked)
            with self.assertRaises(ChooserError):
                chooser.write(host, "client-a", "run-a", destination, page_key="solo")
            with self.assertRaises(NoClient):
                chooser.write(host, "", "run-a", destination)


class TestNoHostingOrProvider(unittest.TestCase):
    """F43-A5: nothing here needs a hosting account or a service outside Convert & Flow."""

    FORBIDDEN = ("vercel", "netlify", "cloudflare", "heroku", "amazonaws", "fetch(", "xmlhttprequest",
                 "sendbeacon", "websocket", "eventsource", "urllib", "requests", "httpx", "socket",
                 "subprocess", "sqlite3", "api_key", "token", "password", "secret", "bearer")
    ALLOWED_IMPORTS = {"__future__", "copy", "json", "re", "hashlib", "pathlib", "ufa"}

    def test_the_owned_source_names_no_host_service_or_credential(self):
        for path in support.owned_source_files():
            text = path.read_text(encoding="utf-8").lower()
            for word in self.FORBIDDEN:
                self.assertNotIn(word, text, f"{word!r} in {path.name}")
            if path.suffix == ".html":
                self.assertIsNone(re.search(r"https?://[a-z0-9]", text),
                                  "the template itself carries no address; addresses come from the destination")

    def test_the_owned_modules_import_only_plain_standard_library_and_contracts(self):
        for path in support.owned_source_files():
            if path.suffix != ".py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            tops = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    tops.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    tops.add(node.module.split(".")[0])
            self.assertTrue(tops <= self.ALLOWED_IMPORTS, f"{path.name} imports {sorted(tops - self.ALLOWED_IMPORTS)}")

    def test_the_chooser_module_calls_no_install_publish_provider_or_network(self):
        tree = ast.parse((ENGINE / "ufa" / "experiments" / "assignment" / "chooser.py").read_text(encoding="utf-8"))
        forbidden = {"open", "run_child", "install", "publish", "handle", "urlopen", "connect", "execute", "request"}
        called = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else None)
                if name:
                    called.add(name)
        self.assertEqual(set(), called & forbidden)
        self.assertIn("keep_file", called, "the one way the script reaches a page's files is the host's own keeper")

    def test_the_rendered_script_names_only_the_main_pages_domain(self):
        destination = support.example("destination")
        script = Chooser().script(destination)
        hosts = {m.group(0) for m in re.finditer(r"https?://[A-Za-z0-9.-]+", script)}
        self.assertEqual({"https://www.example.com"}, hosts, "no other host is named anywhere in the saved script")
        self.assertNotIn("javascript:", script.lower())

    def test_no_special_branch_for_platform_reviewers_or_bots(self):
        template = (ENGINE / "pages" / "chooser" / "chooser.template.html").read_text(encoding="utf-8").lower()
        self.assertIsNone(re.search(r"\b(review|reviewer|bot|crawler|preview|facebookexternalhit)\b", template))
        chooser_source = (ENGINE / "ufa" / "experiments" / "assignment" / "chooser.py").read_text(encoding="utf-8").lower()
        self.assertIsNone(re.search(r"\b(review|reviewer|bot|crawler|preview)\b", chooser_source))


class TestNoIdLikeNumber(unittest.TestCase):
    """F43FU1: GitHub's no-client-names-guard reads a run of 9 or 10 digits as a person's id, so no F43 file holds one."""

    def test_no_line_of_this_feature_breaks_the_guards_own_digit_rule(self):
        spec = importlib.util.spec_from_file_location(
            "_f43_names_guard", ENGINE.parent / "scripts" / "ci" / "no_client_names_guard.py")
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        no_names = {"phrases": (), "tokens_ci": (), "tokens_title": (), "tokens_ident": ()}
        self.assertEqual(["9-10 digit id"], guard.scan_line(f"divided by {2 ** 32}", no_names, ()), "the rule is on")
        own_files = support.owned_source_files() + sorted(HERE.glob("*.py")) + sorted(HERE.glob("*.js"))
        found = [f"{path.name}:{number}" for path in own_files
                 for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                 if guard.scan_line(line, no_names, ())]
        self.assertEqual([], found)


if __name__ == "__main__":
    unittest.main()
