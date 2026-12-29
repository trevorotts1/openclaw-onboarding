"""F25-A6 and F25-A7: several code blocks on one page, the never-outside-host rule and the read-back."""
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

from ufa.adapters.skill06 import blocks  # noqa: E402
from _world import World  # noqa: E402

STYLE = "<style>.hero{color:#112233}.close{color:#112233}</style>\n"
CHOOSER = "<script>/* ufa chooser */ var pages = {};</script>"


def section(name, size):
    body = ("evening class solo owners outline your book " * (size // 27 + 1))[:size]
    return f'<section id="{name}"><h2>Heading {name} for the visitor</h2><p>{body}</p></section>\n'


def big_code(count=6, size=70000):
    return STYLE + "".join(section(f"s{i}", size) for i in range(count))


class TestSeveralBlocks(unittest.TestCase):
    def test_a_planted_page_over_256kb_is_installed_as_named_blocks_in_order(self):
        code = big_code()
        self.assertGreater(len(code.encode()), blocks.MAX_BLOCK_BYTES)
        expected = blocks.plan_blocks(code, "solo")
        with World() as w:
            w.seed_page_revision(code)
            res = w.module.handle(w.install_ask())
            self.assertEqual("done", res["state"], res["message"])
            calls = w.recipe_calls("pages.install_code")
            self.assertEqual([b["name"] for b in expected["blocks"]], [c["inputs"]["code_id"] for c in calls])
            self.assertEqual([False] + [True] * (len(calls) - 1), [c["inputs"]["append"] for c in calls])
            joined = b""
            for call, block, out in zip(calls, expected["blocks"], res["details"]["blocks"]):
                file_path = Path(call["input_dir"]) / call["inputs"]["file"]
                data = file_path.read_bytes()
                self.assertLess(len(data), 256 * 1024)
                self.assertEqual(block["sha256"], hashlib.sha256(data).hexdigest())
                self.assertEqual(out["sha256"], block["sha256"])
                joined += data
            self.assertEqual(code.encode(), joined, "the blocks on the page give back the page's code byte for byte")
            for name in ("pages.install_embed", "funnels.embed", "pages.install_external", "funnels.split_variant"):
                self.assertNotIn(name, [c["operation"] for c in w.recipe_calls()])
            self.assertEqual([], [r for r in w.fake.requests if r["op"] == "run_recipe" and "embed" in r["args"]["operation"]])
            self.assertEqual(["phone", "desktop"], [p["view"] for p in res["details"]["pictures"]])

    def test_an_id_used_twice_refuses_the_plan_before_anything_is_installed(self):
        code = STYLE + section("hero", 100) + section("hero", 100)
        with World() as w:
            w.seed_page_revision(code)
            res = w.module.handle(w.install_ask())
            self.assertEqual(("refused", "invalid_input"), (res["state"], res["failure_code"]))
            self.assertIn("hero", res["message"])
            self.assertEqual([], w.fake.requests)

    def test_a_page_too_rich_for_code_blocks_is_not_installed_and_says_what_to_take_out(self):
        rich = ('<section id="hero"><h1>Outline your book tonight</h1>'
                '<script src="https://cdn.example.com/react.production.min.js"></script></section>')
        app_like = ('<style>.hero{color:#112233}</style><section id="hero"><h1>Class is open</h1>'
                    '<script src="https://cdn.example.com/jquery.min.js"></script>'
                    '<script src="https://cdn.example.com/gsap.min.js"></script>'
                    "<script>fetch('/api/thing');</script></section>")
        for code, words in ((rich, ("react", "outside script framework")),
                            (app_like, ("outside script libraries", "app-like"))):
            with self.subTest(words=words), World() as w:
                w.seed_page_revision(code)
                res = w.module.handle(w.install_ask())
                self.assertEqual(("refused", "check_failed"), (res["state"], res["failure_code"]))
                for word in words:
                    self.assertIn(word, res["message"], res["message"])
                self.assertIn("Take out", res["message"])
                self.assertTrue(res["recovery_action"])
                self.assertEqual([], w.fake.requests, "nothing is sent to Skill 6 for a page that is not direct")

    def test_chooser_is_first_in_the_first_block_and_the_style_comes_before_the_first_section(self):
        code = big_code(count=5, size=70000)
        with World() as w:
            w.seed_page_revision(code, page_key="main", version="A")
            chooser_ws = w.host.keep_file("client-a", "run-a", "main/chooser.js", CHOOSER.encode("utf-8"))
            res = w.module.handle(w.install_ask(page_key="main", page_name="Main", path="/", chooser_file=chooser_ws))
            self.assertEqual("done", res["state"], res["message"])
            calls = w.recipe_calls("pages.install_code")
            self.assertGreaterEqual(len(calls), 2)
            first = (Path(calls[0]["input_dir"]) / calls[0]["inputs"]["file"]).read_bytes().decode("utf-8")
            self.assertTrue(first.startswith(CHOOSER), "the chooser is the first thing in the first block")
            self.assertLess(first.index(CHOOSER), first.index("<style"))
            self.assertLess(first.index("<style"), first.index("<section"))
            joined = b"".join((Path(c["input_dir"]) / c["inputs"]["file"]).read_bytes() for c in calls)
            self.assertEqual((CHOOSER + code).encode("utf-8"), joined)
            self.assertEqual("main-b01", calls[0]["inputs"]["code_id"])

    def test_readback_markers_must_be_found_in_plan_order(self):
        code = big_code(count=5, size=70000)
        with World() as w:
            w.seed_page_revision(code)
            w.fake.readback_override = {"positions": [900, 800, 700]}
            res = w.module.handle(w.install_ask())
            self.assertEqual(("failed", "check_failed"), (res["state"], res["failure_code"]))
            self.assertIn("plan order", res["message"])
            self.assertEqual([], w.skill71.handled, "the look is not asked for after a failed read-back")
            self.assertIsNone(w.store.get("client-a", "skill06_current", "run-a:solo:A"))
            self.assertEqual(1, len(w.readbacks()))
            self.assertEqual(3, len(w.readbacks()[0]["markers"]))

    def test_readback_refuses_ids_doubled_in_the_page_as_served(self):
        with World() as w:
            w.seed_page_revision(STYLE + section("hero", 100))
            w.fake.readback_override = {"duplicate_ids": ["hero"]}
            res = w.module.handle(w.install_ask())
            self.assertEqual(("failed", "check_failed"), (res["state"], res["failure_code"]))
            self.assertIn("ids doubled", res["message"])
            self.assertEqual([], w.skill71.handled)

    def test_readback_refuses_a_missing_marker(self):
        with World() as w:
            w.seed_page_revision(STYLE + section("hero", 100))
            w.fake.readback_override = {"ok": False, "render_errors": ["http 500"], "missing_markers": ["Heading hero for the visitor"]}
            res = w.module.handle(w.install_ask())
            self.assertEqual(("failed", "check_failed"), (res["state"], res["failure_code"]))
            self.assertIn("http 500", res["message"])
            self.assertIn("markers not found", res["message"])

    def test_readback_stores_phone_and_desktop_pictures_and_each_receipt_carries_its_hash(self):
        code = big_code(count=5, size=70000)
        expected = blocks.plan_blocks(code, "solo")
        with World() as w:
            w.seed_page_revision(code)
            res = w.module.handle(w.install_ask())
            self.assertEqual("done", res["state"], res["message"])
            readback = w.readbacks()[0]
            self.assertEqual([b["marker"] for b in expected["blocks"]], readback["markers"])
            self.assertTrue(readback["preview_url"].startswith("https://"))
            self.assertEqual("location-a", readback["location_id"])  # Skill 6 reads the saved page with it
            pictures = res["details"]["pictures"]
            self.assertEqual(["phone", "desktop"], [p["view"] for p in pictures])
            self.assertIn(b"phone", w.host.fetch_file("client-a", "run-a", pictures[0]["file"]))
            self.assertIn(b"desktop", w.host.fetch_file("client-a", "run-a", pictures[1]["file"]))
            for out, block in zip(res["details"]["blocks"], expected["blocks"]):
                receipt = json.loads(w.host.fetch_file("client-a", "run-a", out["receipt"]))
                self.assertEqual(block["sha256"], receipt["sha256"])
                self.assertEqual(block["marker"], receipt["marker"])
                self.assertEqual("RENDERED", receipt["status"])


if __name__ == "__main__":
    unittest.main()
