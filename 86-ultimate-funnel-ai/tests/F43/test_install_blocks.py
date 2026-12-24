"""F43-A5 and F43-A8: the chooser goes in through Skill 6's install path, first in the first block, on both versions."""
from __future__ import annotations

import hashlib
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
for entry in (str(ENGINE), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import support  # noqa: E402
from ufa.experiments.assignment import chooser  # noqa: E402
from ufa.experiments.assignment.chooser import Chooser  # noqa: E402

STYLE = "<style>.hero{color:#112233}.close{color:#112233}</style>\n"


def section(name, size):
    body = ("evening class solo owners outline your book " * (size // 27 + 1))[:size]
    return f'<section id="{name}"><h2>Heading {name} for the visitor</h2><p>{body}</p></section>\n'


def big_code(label, count=6, size=70000):
    return STYLE + "".join(section(f"{label}-s{i}", size) for i in range(count))


class TestChooserInstall(unittest.TestCase):
    """F43-A8: a planted main page over 256 KB is cut into blocks, and the chooser is first on both versions."""

    def test_planted_main_page_over_256kb_keeps_the_chooser_first_on_both_versions_and_never_an_outside_host(self):
        World = support.load_f25_world()
        destination = support.example("destination")
        chooser_obj = Chooser()
        chooser_html = chooser_obj.script(destination)
        code_a, code_b = big_code("alpha"), big_code("beta")
        for code in (code_a, code_b):
            self.assertGreater(len(code.encode("utf-8")), 256 * 1024, "the planted page is over 256 KB by itself")
        with World() as w:
            w.seed_page_revision(code_a, page_key="main", version="A")
            w.seed_page_revision(code_b, page_key="main", version="B")
            chooser_path = chooser.write(w.host, "client-a", "run-a", destination, page_key="main")
            self.assertEqual(chooser_html, w.host.fetch_file("client-a", "run-a", chooser_path).decode("utf-8"))
            for version, code, page_id in (("A", code_a, None), ("B", code_b, "page-2")):
                with self.subTest(version=version):
                    before = len(w.recipe_calls("pages.install_code"))
                    result = w.module.handle(w.install_ask(
                        page_key="main", version=version, revision=1, page_id=page_id, funnel_name="Evening class",
                        page_name=f"Main {version}", path=f"/main-{version.lower()}", chooser_file=chooser_path))
                    self.assertEqual("done", result["state"], result["message"])
                    calls = w.recipe_calls("pages.install_code")[before:]
                    self.assertGreaterEqual(len(calls), 2, "the planted page was cut into several code blocks")
                    first = (Path(calls[0]["input_dir"]) / calls[0]["inputs"]["file"]).read_bytes().decode("utf-8")
                    self.assertTrue(first.startswith(chooser_html), "the chooser is the first thing in the first block")
                    self.assertTrue(chooser_obj.carried_by(first))
                    self.assertLess(first.index(chooser_html), first.index("<style"),
                                    "the shared style comes straight after the chooser")
                    self.assertLess(first.index("<style"), first.index("<section"),
                                    "the style comes before the first section")
                    self.assertEqual("main-b01", calls[0]["inputs"]["code_id"])
                    if page_id is None:
                        self.assertEqual([False] + [True] * (len(calls) - 1), [call["inputs"]["append"] for call in calls])
                    else:
                        self.assertTrue(all(call["inputs"]["append"] is False for call in calls),
                                        "version B's page copy is written block by block by name")
                    joined = b""
                    for call, block in zip(calls, result["details"]["blocks"]):
                        data = (Path(call["input_dir"]) / call["inputs"]["file"]).read_bytes()
                        self.assertLess(len(data), 256 * 1024, "each code block is under Skill 6's 256 KB limit")
                        self.assertEqual(block["sha256"], hashlib.sha256(data).hexdigest())
                        joined += data
                    self.assertEqual((chooser_html + code).encode("utf-8"), joined,
                                     "the blocks joined in order give back the chooser and the page byte for byte")
                    operations = [call["operation"] for call in w.recipe_calls()]
                    for forbidden in ("pages.install_embed", "funnels.embed", "pages.install_external"):
                        self.assertNotIn(forbidden, operations)
                    sent = json.dumps(w.fake.requests, sort_keys=True).lower()
                    self.assertNotIn("vercel", sent, "the main page is never sent to an outside host")
                    self.assertNotIn("install_embed", sent)
                    self.assertFalse(result["details"]["published"])

    def test_the_chooser_reaches_a_page_only_through_skill6_install_and_never_publishes_by_itself(self):
        World = support.load_f25_world()
        destination = support.example("destination")
        with World() as w:
            w.seed_page_revision(STYLE + section("hero", 200), page_key="main", version="A")
            chooser_path = chooser.write(w.host, "client-a", "run-a", destination, page_key="main")
            result = w.module.handle(w.install_ask(
                page_key="main", version="A", revision=1, page_id=None, funnel_name="Evening class",
                page_name="Main", path="/main", chooser_file=chooser_path))
            self.assertEqual("done", result["state"], result["message"])
            ops = [request["op"] for request in w.fake.requests]
            self.assertNotIn("require_publish", ops)
            self.assertNotIn("publish_page", ops)
            self.assertFalse(result["details"]["published"])
            self.assertNotIn("publish", [call["operation"] for call in w.recipe_calls()])
            # publishing needs the owner's approval record: without one the publish is refused before any Skill 6 call
            before = len(w.fake.requests)
            publish = w.module.handle(w.publish_ask(page_key="main", version="A", revision=1, page_id="page-1", approval_refs=[]))
            self.assertEqual(("refused", "not_authorized", "after_owner"),
                             (publish["state"], publish["failure_code"], publish["retry"]))
            self.assertEqual(before, len(w.fake.requests))
            self.assertNotIn("publish_page", [request["op"] for request in w.fake.requests])


if __name__ == "__main__":
    unittest.main()
