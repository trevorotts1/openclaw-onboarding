"""F22-A4 (and F22-A2): a change asked for in words, sorted by the written rule."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.adapters.skill71 import asking  # noqa: E402
from ufa.core.contracts import records, tables  # noqa: E402


def ask(r, instruction=None, **changes):
    command = rig.fresh_command("page.change_by_asking")
    if instruction is not None:
        command["inputs"]["instruction"] = instruction
    command["inputs"].update(changes)
    return r.adapter.handle(command)


class TestTheWrittenRule(unittest.TestCase):
    CASES = (
        ("Shorten the second section.", "words"),
        ("Change the headline to Save my seat.", "words"),
        ("Replace 'Start today' with 'Save my seat'", "words"),
        ("Say it shorter.", "words"),
        ("Tighten the intro paragraph.", "words"),
        ("Make the background maroon", "colour"),
        ("Make the background #112233", "colour"),
        ("Change the button colour to gold", "colour"),
        ("Make the background rgb(17, 34, 51)", "colour"),
        ("Add a new section about proof", "rebuild"),
        ("Use a different picture in the hero", "rebuild"),
        ("Move the form above the story", "rebuild"),
        ("Make the button bigger", "rebuild"),
        ("Use a new layout", "rebuild"),
        ("Make the font bigger", "rebuild"),
        ("Swap section 2 and section 3", "rebuild"),
        ("Make it pop.", "rebuild"),
    )

    def test_each_instruction_is_sorted_by_the_rule(self):
        for instruction, kind in self.CASES:
            with self.subTest(instruction=instruction):
                self.assertEqual(kind, asking.classify(instruction)["kind"])

    def test_colours_are_found_in_hex_rgb_and_named_form(self):
        self.assertEqual(["#112233"], asking.colours_in("make it #112233 please"))
        self.assertEqual(["#800000"], asking.colours_in("make the background maroon"))
        self.assertEqual([], asking.colours_in("shorten the second section"))


class TestChangeByAsking(unittest.TestCase):
    def test_words_only_returns_text_changes_and_changes_nothing(self):
        r = rig.Rig(self)
        before = r.store.find("client-a", "page_revision", run_id="run-a")
        html_before = (Path(r.workspace) / before[0]["body"]["html_file"]).read_bytes()
        result = ask(r, "Shorten the second section.")
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertEqual("text_changes", details["answer"])
        self.assertEqual([{"old_text": "Start today", "new_text": "Save my seat"}], details["changes"])
        self.assertTrue(details["say"])
        self.assertEqual(1, len(r.host.workers))
        self.assertEqual("builder", r.host.workers[0]["role"])
        self.assertIn("Skill 71's own copy rules", r.host.workers[0]["instructions"])
        self.assertEqual([], [a for a in r.called("write_intake.py") if "--help" not in a])
        self.assertEqual(before, r.store.find("client-a", "page_revision", run_id="run-a"))
        self.assertEqual(html_before, (Path(r.workspace) / before[0]["body"]["html_file"]).read_bytes())
        self.assertFalse(any("--allow-paid" in argv for argv in r.argvs()))

    def test_anything_else_is_a_rebuild_that_is_offered_and_makes_no_paid_picture(self):
        r = rig.Rig(self)
        before = copy.deepcopy(r.store.find("client-a", "page_revision", run_id="run-a"))
        for instruction in ("Add a new section about proof.", "Use a different picture in the hero.",
                            "Move the form above the story.", "Make the button bigger."):
            with self.subTest(instruction=instruction):
                result = ask(r, instruction)
                self.assertEqual("done", result["state"], result["message"])
                self.assertEqual("needs_rebuild", result["details"]["answer"])
                self.assertEqual([], result["details"]["changes"])
                self.assertIn("This needs a rebuild of the page", result["details"]["say"])
                self.assertIn("I can rebuild it for you", result["details"]["say"])
        self.assertEqual([], r.host.workers)
        self.assertEqual(["write_intake.py"] * 4, [Path(argv[1]).name for argv in r.argvs()])
        self.assertTrue(all("--help" in argv for argv in r.argvs()), "only the readiness probe ran")
        self.assertEqual(before, r.store.find("client-a", "page_revision", run_id="run-a"))

    def test_a_colour_in_the_confirmed_brand_still_needs_a_rebuild(self):
        r = rig.Rig(self)
        result = ask(r, "Make the background #112233")
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("needs_rebuild", result["details"]["answer"])
        self.assertEqual([], r.host.workers)

    def test_a_colour_outside_the_confirmed_brand_is_refused(self):
        r = rig.Rig(self)
        before = copy.deepcopy(r.store.find("client-a", "page_revision", run_id="run-a"))
        for instruction in ("Make the background #445566", "Make the background maroon",
                            "Change the button colour to gold"):
            with self.subTest(instruction=instruction):
                result = ask(r, instruction)
                self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
                self.assertIn("#112233", result["message"])
                self.assertTrue(result["recovery_action"])
        self.assertEqual([], r.host.workers)
        self.assertEqual(before, r.store.find("client-a", "page_revision", run_id="run-a"))

    def test_an_unconfirmed_brand_colour_does_not_count(self):
        r = rig.Rig(self, store_seed=False)
        r.store.put("campaign", copy.deepcopy(tables.examples()["contracts"]["campaign"]))
        r.store.put("destination", rig.destination_record())
        r.store.put("offer", rig.offer_record(colours=(("#112233", "confirmed"), ("#445566", "unconfirmed"))))
        result = ask(r, "Make the background #445566")
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        inside = ask(r, "Make the background #112233")
        self.assertEqual("done", inside["state"])
        self.assertEqual("needs_rebuild", inside["details"]["answer"])

    def test_a_named_colour_the_confirmed_brand_holds_is_allowed(self):
        r = rig.Rig(self, store_seed=False)
        r.store.put("campaign", copy.deepcopy(tables.examples()["contracts"]["campaign"]))
        r.store.put("destination", rig.destination_record())
        r.store.put("offer", rig.offer_record(colours=(("#800000", "confirmed"),)))
        result = ask(r, "Make the background maroon")
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("needs_rebuild", result["details"]["answer"])

    def test_the_drafted_words_never_carry_a_tag(self):
        r = rig.Rig(self, draft_changes=[{"old_text": "Start today", "new_text": "<b>Save my seat</b>"}])
        result = ask(r, "Change the headline to Save my seat.")
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("tag", result["message"])
        self.assertEqual(1, len(r.store.find("client-a", "page_revision", run_id="run-a")))

    def test_the_old_words_must_be_visible_text_on_the_stored_page(self):
        r = rig.Rig(self, draft_changes=[{"old_text": "Nowhere on the page", "new_text": "Something new"}])
        result = ask(r, "Change the headline to Something new.")
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("not visible text", result["message"])

    def test_words_in_an_attribute_are_not_visible_text(self):
        html = rig.FIXTURE_HTML.replace('<p class="sl-opening-support">Start today</p>',
                                        '<p class="sl-opening-support">Come along</p>').replace('alt="Class picture"', 'alt="Start today"')
        r = rig.Rig(self, html=html)
        result = ask(r)
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("not visible text", result["message"])

    def test_no_draft_back_is_unknown_and_nothing_is_changed(self):
        class SilentWorker(rig.ScriptedSkill71Host):
            def start_skill71_worker(self, client_id, run_id, role, instructions):
                self.workers.append({"role": role})
                return records.check_shape("worker", {"session_id": "skill71-builder-1", "state": "started",
                                                      "line": "The Skill 71 worker has started."})

        r = rig.Rig(self, host_class=SilentWorker)
        result = ask(r, "Shorten the second section.")
        self.assertEqual(("unknown", "after_reconcile"), (result["state"], result["retry"]))
        self.assertEqual(1, len(r.store.find("client-a", "page_revision", run_id="run-a")))

    def test_a_missing_stored_revision_is_refused(self):
        r = rig.Rig(self)
        result = ask(r, revision=7)
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))


if __name__ == "__main__":
    unittest.main()
