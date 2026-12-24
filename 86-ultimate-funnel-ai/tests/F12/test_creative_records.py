"""F12: Skill 48's primary text, headline and art brief become Creative records.

Rows: F12-A1 reads the producers and outputs; F12-A2 counts cannot stand in for actual
words; F12-A3 every headline, body and exact on-image string links back to the selection.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # 86-ultimate-funnel-ai
sys.path.insert(0, str(Path(__file__).resolve().parent))       # _helpers

import _helpers as H  # noqa: E402
from ufa.adapters.skill48 import creative_records  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402


class TestSkill48Creative(contract_tests.CONTRACT_TESTS["skill48_creative"], unittest.TestCase):
    """F12: the real adapter passes the contract test its stand-in passes."""

    def make(self, world):
        return H.contract_module(self, world)


class FeatureCase(unittest.TestCase):
    def start(self, data=None, **more):
        self.module, self.host, self.store, self.now, self.data = H.harness(self, data, **more)
        return self.module

    def ask(self, **changes):
        return H.ask(**changes)

    def result(self, command=None):
        return records.check("result", self.module.handle(command or self.ask()))

    def rewrite(self, path, value, *, client_id=H.CLIENT, run_id=H.RUN):
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        self.host.keep_file(client_id, run_id, path, text.encode("utf-8"))

    def assert_refused(self, result, failure_code=None):
        self.assertIn(result["state"], ("refused", "failed"), result["message"])
        self.assertTrue(result["failure_code"])
        self.assertTrue(result["recovery_action"])
        if failure_code:
            self.assertEqual(failure_code, result["failure_code"])
        self.assertEqual([], self.store.find(H.CLIENT, "creative", run_id=H.RUN))
        self.assertEqual([], self.store.find(H.CLIENT, "art_brief", run_id=H.RUN))


class TestReadsProducersAndOutputs(FeatureCase):
    """F12-A1"""

    def test_reads_the_skill48_receipts_and_stores_one_creative_per_chosen_overlay(self):
        self.start()
        result = self.result()
        self.assertEqual("done", result["state"], result["message"])
        ids = result["details"]["creative_ids"]
        self.assertEqual(10, len(ids))
        self.assertEqual([H.record_id(H.RUN, pick) for pick in H.PICKS], ids)
        self.assertEqual(10, len(self.store.find(H.CLIENT, "creative", run_id=H.RUN)))
        for position, pick in enumerate(H.PICKS):
            creative = self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, pick))
            records.check("creative", creative)
            self.assertEqual(H.overlay_line(pick), creative["overlay"])
            self.assertEqual(H.body_text(position + 1, pick), creative["approved_text"])
            self.assertEqual(H.headline_text(position + 1, pick), creative["headline"])
            self.assertEqual((H.JOB, "promise-1", H.GOAL, H.AUDIENCE, 1, None),
                             (creative["job_id"], creative["promise_id"], creative["goal"],
                              creative["audience"], creative["revision"], creative["image"]))
            self.assertEqual([], creative["destination_ids"])
            brief = self.store.get(H.CLIENT, "art_brief", H.record_id(H.RUN, pick))
            self.assertEqual("art_brief", brief["kind"])
            self.assertEqual(H.prompt_text(position + 1, pick), brief["body"]["text"])
            self.assertEqual(creative["overlay"], brief["body"]["overlay"])
            self.assertEqual(f"creative-{pick}", brief["body"]["selection_creative_id"])
            self.assertEqual(pick, brief["body"]["overlay_index"])
            self.assertEqual(creative["promise_id"], brief["body"]["promise_id"])
            self.assertEqual(["promise-1"], brief["body"]["promise_ids"])
            self.assertEqual(list(H.PROMPT_SECTIONS), brief["body"]["sections"])
        self.assertEqual(10, len(result["object_refs"]))

    def test_skill48s_own_checkers_run_when_skill48_is_on_the_machine(self):
        self.start()
        self.assertEqual("done", self.result()["state"])
        ran = [child["argv"][-1] for child in self.host.children]
        self.assertEqual(list(creative_records.SKILL48_CHECKS), ran)
        self.assertTrue(all(Path(child["argv"][1]).name == "ad_build_check.py" for child in self.host.children))

    def test_the_audience_line_is_read_from_the_profile_or_falls_back_to_its_reference(self):
        self.start()
        self.assertEqual("done", self.result()["state"])
        self.assertEqual(H.AUDIENCE, self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 68))["audience"])
        self.start(H.run_data(audience_text=None))
        self.assertEqual("done", self.result()["state"])
        self.assertEqual(H.AUDIENCE_PROFILE, self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 68))["audience"])

    def test_a_machine_without_skill48_still_reads_the_receipts_with_the_locked_rules(self):
        self.start(skills=False)
        result = self.result()
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([], self.host.children)
        self.assertEqual(10, len(self.store.find(H.CLIENT, "creative", run_id=H.RUN)))


class TestActualWordsNotCounts(FeatureCase):
    """F12-A2"""

    def test_a_counts_only_s2_receipt_never_stands_in_for_the_ten_bodies(self):
        data = H.run_data()
        data["bodies"] = {"body_count": 10, "bodies": [
            {"hook_chars": 110, "cta_count": 3, "emoji_count": 3} for _ in range(10)]}
        self.start(data)
        result = self.result()
        self.assert_refused(result, "check_failed")
        self.assertIn("words", result["message"])

    def test_a_counts_only_s3_receipt_never_stands_in_for_the_ten_headlines(self):
        data = H.run_data()
        data["headlines"]["headlines"] = [{"shape": "how-to"} for _ in range(10)]
        self.start(data)
        self.assert_refused(self.result(), "check_failed")

    def test_a_receipt_count_that_disagrees_with_the_lines_is_refused(self):
        cases = {
            "nine bodies": lambda d: d["bodies"]["bodies"].pop(),
            "body count lie": lambda d: d["bodies"].update(body_count=9),
            "nine headlines": lambda d: d["headlines"]["headlines"].pop(),
            "headline count lie": lambda d: d["headlines"].update(headline_count=9),
            "nine prompts": lambda d: d["briefs"]["prompts"].pop(),
            "prompt count lie": lambda d: d["briefs"].update(prompt_count=9),
            "s1 overlay count lie": lambda d: d["s1_receipt"].update(overlay_count=69),
        }
        for label, mutate in cases.items():
            with self.subTest(label):
                data = H.run_data()
                mutate(data)
                self.start(data)
                self.assert_refused(self.result(), "check_failed")

    def test_the_overlay_count_must_match_the_numbered_overlay_lines(self):
        data = H.run_data()
        data["overlays_text"] = H.overlays_text(69)
        self.start(data)
        result = self.result()
        self.assert_refused(result, "check_failed")
        self.assertIn("70", result["message"])

    def test_placeholder_labels_never_stand_in_for_real_words(self):
        def body(d):
            d["bodies"]["bodies"][0]["text"] = "body 1"

        def headline(d):
            d["headlines"]["headlines"][0]["text"] = "headline 3"

        def prompt(d):
            d["briefs"]["prompts"][0]["text"] = "prompt 2"

        def overlay(d):
            d["overlays_text"] = d["overlays_text"].replace(f"68. {H.overlay_line(68)}", "68. 42")

        for label, mutate in (("body", body), ("headline", headline), ("prompt", prompt), ("overlay", overlay)):
            with self.subTest(label):
                data = H.run_data()
                mutate(data)
                self.start(data)
                result = self.result()
                self.assert_refused(result, "check_failed")
                self.assertIn("placeholder", result["message"].lower())

    def test_skill48s_existing_hook_cta_emoji_shape_and_prompt_checks_refuse_bad_receipts(self):
        cases = {
            "AF-FBAD-BODY-HOOK": lambda d: d["bodies"]["bodies"][2].update(hook_chars=240),
            "AF-FBAD-BODY-CTA": lambda d: d["bodies"]["bodies"][2].update(cta_count=1),
            "AF-FBAD-BODY-EMOJI": lambda d: d["bodies"]["bodies"][2].update(emoji_count=99),
            "AF-FBAD-HEADLINE-SHAPE": lambda d: d["headlines"]["headlines"][4].update(shape="clickbait-shock"),
            "AF-FBAD-PROMPT-ORDER": lambda d: d["briefs"]["prompts"][1].update(sections=["subject"]),
            "AF-FBAD-PROMPT-STYLEBLOCK": lambda d: d["briefs"]["prompts"][1].update(styleblock_ok=False),
        }
        for code, mutate in cases.items():
            with self.subTest(code):
                data = H.run_data()
                mutate(data)
                self.start(data)
                result = self.result()
                self.assert_refused(result, "check_failed")
                self.assertIn(code, result["message"])
                self.assertTrue(self.host.children)

    def test_the_same_locked_rules_apply_when_skill48_is_absent(self):
        cases = {
            "hook": (lambda d: d["bodies"]["bodies"][2].update(hook_chars=240), "hook_chars"),
            "cta": (lambda d: d["bodies"]["bodies"][2].update(cta_count=1), "calls-to-action"),
            "emoji": (lambda d: d["bodies"]["bodies"][2].update(emoji_count=99), "emoji_count"),
            "shape": (lambda d: d["headlines"]["headlines"][4].update(shape="clickbait-shock"), "shape"),
            "sections": (lambda d: d["briefs"]["prompts"][1].update(sections=["subject"]), "build order"),
            "styleblock": (lambda d: d["briefs"]["prompts"][1].update(styleblock_ok=False), "style-block"),
        }
        for label, (mutate, needle) in cases.items():
            with self.subTest(label):
                data = H.run_data()
                mutate(data)
                self.start(data, skills=False)
                result = self.result()
                self.assert_refused(result, "check_failed")
                self.assertIn(needle, result["message"])
                self.assertEqual([], self.host.children)


class TestLinksBackToTheSelection(FeatureCase):
    """F12-A3"""

    def test_every_body_headline_and_on_image_string_links_to_its_pick(self):
        self.start()
        self.assertEqual("done", self.result()["state"])
        for position, pick in enumerate(H.PICKS):
            creative = self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, pick))
            self.assertEqual(H.overlay_line(pick), creative["overlay"])
            self.assertEqual(H.body_text(position + 1, pick), creative["approved_text"])
            self.assertEqual(H.headline_text(position + 1, pick), creative["headline"])
            self.assertNotEqual(str(pick), creative["overlay"])
        self.assertEqual(H.overlay_line(3), self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 3))["overlay"])
        self.assertEqual(H.overlay_line(68), self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 68))["overlay"])
        self.assertEqual(H.body_text(2, 3), self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 3))["approved_text"])
        self.assertEqual(H.body_text(1, 68), self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 68))["approved_text"])

    def test_a_chosen_subset_or_order_still_takes_each_ad_from_its_pick_position(self):
        chosen = ["creative-55", "creative-3", "creative-68"]
        self.start(H.run_data(chosen_ids=chosen))
        result = self.result()
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([H.record_id(H.RUN, pick) for pick in (55, 3, 68)], result["details"]["creative_ids"])
        self.assertEqual(3, len(self.store.find(H.CLIENT, "creative", run_id=H.RUN)))
        for pick, position in ((55, 10), (3, 2), (68, 1)):
            cid = H.record_id(H.RUN, pick)
            creative = self.store.get(H.CLIENT, "creative", cid)
            self.assertEqual((H.overlay_line(pick), H.body_text(position, pick), H.headline_text(position, pick)),
                             (creative["overlay"], creative["approved_text"], creative["headline"]))
            self.assertEqual(H.prompt_text(position, pick), self.store.get(H.CLIENT, "art_brief", cid)["body"]["text"])

    def test_a_choice_or_receipt_that_does_not_match_the_current_selection_is_refused(self):
        def other_ad_set(d):
            d["choice"]["ad_set_id"] = "ads-9"

        def old_selection_revision(d):
            d["choice"]["selection_revision"] = 2

        def old_ad_set_revision(d):
            d["choice"]["ad_set_revision"] = 2

        def swapped_overlays(d):
            rows = d["choice"]["selected_overlays"]
            rows[0], rows[1] = rows[1], rows[0]

        def not_picked(d):
            d["choice"]["creative_ids"] = ["creative-2"]
            d["choice"]["selected_overlays"] = [
                {"creative_id": "creative-2", "overlay_index": 2, "overlay": H.overlay_line(2)}]

        def two_promises(d):
            d["ad_set"]["promise_ids"] = ["promise-1", "promise-2"]

        def no_promise(d):
            d["ad_set"]["promise_ids"] = []

        def no_goal(d):
            d["ad_set"].pop("goal")

        def no_offered_idea(d):
            d["ad_set"]["ideas"] = [row for row in d["ad_set"]["ideas"] if row["creative_id"] != "creative-68"]

        def unbound_ids(d):
            d["pick10"]["selected_ids"][0] = "creative-999"

        def stale_pick10_hash(d):
            d["pick10"]["overlays_sha256"] = "0" * 64

        def stale_choice_hash(d):
            d["choice"]["s1_receipt_sha256"] = "0" * 64

        def stale_ad_set_hash(d):
            d["ad_set"]["overlays_sha256"] = "0" * 64

        def pick10_bound_elsewhere(d):
            d["pick10"]["ad_set_id"] = "ads-9"

        cases = [
            ("choice names another ad set", other_ad_set, "conflict"),
            ("choice bound to an old selection revision", old_selection_revision, "stale_revision"),
            ("choice bound to an old ad set revision", old_ad_set_revision, "stale_revision"),
            ("choice overlay rows swapped", swapped_overlays, "stale_revision"),
            ("choice keeps an unpicked overlay", not_picked, "stale_revision"),
            ("ad set names two promises", two_promises, "missing_prerequisite"),
            ("ad set names no promise", no_promise, "missing_prerequisite"),
            ("ad set names no goal", no_goal, "missing_prerequisite"),
            ("ad set offered no idea for a pick", no_offered_idea, "stale_revision"),
            ("pick10 ids not bound to picks", unbound_ids, "stale_revision"),
            ("pick10 hash stale", stale_pick10_hash, "stale_revision"),
            ("choice hash stale", stale_choice_hash, "stale_revision"),
            ("ad set hash stale", stale_ad_set_hash, "stale_revision"),
            ("pick10 approved another ad set", pick10_bound_elsewhere, "stale_revision"),
        ]
        for label, mutate, code in cases:
            with self.subTest(label):
                data = H.run_data()
                mutate(data)
                self.start(data)
                self.assert_refused(self.result(), code)

    def test_changed_copy_versions_the_same_creative_id_and_unchanged_copy_does_not(self):
        self.start()
        first = self.result()
        self.assertEqual("done", first["state"], first["message"])
        ids = first["details"]["creative_ids"]
        self.assertEqual([H.record_id(H.RUN, pick) for pick in H.PICKS], ids)
        again = self.result()
        self.assertEqual("done", again["state"], again["message"])
        self.assertEqual(ids, again["details"]["creative_ids"])
        self.assertEqual(10, len(self.store.find(H.CLIENT, "creative", run_id=H.RUN)))
        self.assertTrue(all(self.store.get(H.CLIENT, "creative", cid)["revision"] == 1 for cid in ids))

        changed = H.run_data()
        changed["bodies"]["bodies"][0]["text"] = H.body_text(2, H.PICKS[1])
        changed["bodies"]["bodies"][1]["text"] = H.body_text(1, H.PICKS[0])
        changed["bodies"]["bodies"][0]["hook_chars"] = 90  # metadata only: not copy
        changed["headlines"]["headlines"][2]["text"] = "How to change only the third headline"
        changed["briefs"]["prompts"][2]["text"] = "Prompt 3 rewording the third art brief for overlay 61."
        self.rewrite("working/checkpoints/s2-receipt.json", changed["bodies"])
        self.rewrite("working/checkpoints/s3-receipt.json", changed["headlines"])
        self.rewrite("working/checkpoints/s4-receipt.json", changed["briefs"])
        second = self.result()
        self.assertEqual("done", second["state"], second["message"])
        self.assertEqual(ids, second["details"]["creative_ids"], "one stable creative ID per selected overlay")
        moved = self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 68))
        self.assertEqual((2, H.body_text(2, H.PICKS[1])), (moved["revision"], moved["approved_text"]))
        self.assertEqual(H.body_text(1, 68),
                         self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 68), revision=1)["approved_text"])
        self.assertEqual(H.body_text(1, 68),
                         self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 3))["approved_text"])
        self.assertEqual(2, self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 61))["revision"])
        self.assertEqual("How to change only the third headline",
                         self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 61))["headline"])
        self.assertEqual(2, self.store.get(H.CLIENT, "art_brief", H.record_id(H.RUN, 61))["revision"])
        self.assertEqual(1, self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 7))["revision"],
                         "unchanged copy keeps its revision")

        third = self.result()  # the same receipts again: no new revision
        self.assertEqual("done", third["state"], third["message"])
        self.assertEqual(2, self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 68))["revision"])
        self.assertEqual(1, self.store.get(H.CLIENT, "creative", H.record_id(H.RUN, 7))["revision"])
        self.assertEqual(2, self.store.get(H.CLIENT, "art_brief", H.record_id(H.RUN, 61))["revision"])

    def test_two_clients_never_share_their_creatives(self):
        self.start()
        self.assertEqual("done", self.result()["state"])
        other = H.run_data(job_id="fbad-good-b", goal="Bookings", audience_text="Creators who make videos.\n")
        other["bodies"]["bodies"][0]["text"] = H.body_text(1, H.PICKS[0]) + " Another client's words."
        H.write_run(self.host, other, client_id="client-b", run_id="run-b")
        command = self.ask(client_id="client-b", workspace_id="workspace-b", location_id="location-b", run_id="run-b")
        result = records.check("result", self.module.handle(command))
        self.assertEqual("done", result["state"], result["message"])
        mine = self.store.get(H.CLIENT, "creative", H.record_id("run-a", 68))
        theirs = self.store.get("client-b", "creative", H.record_id("run-b", 68))
        self.assertEqual(H.body_text(1, 68), mine["approved_text"])
        self.assertTrue(theirs["approved_text"].endswith("Another client's words."))
        self.assertEqual(("Bookings", "Creators who make videos."), (theirs["goal"], theirs["audience"]))
        self.assertEqual(1, theirs["revision"])

    def test_two_campaigns_of_one_client_keep_separate_creatives(self):
        self.start()
        self.assertEqual("done", self.result()["state"])
        other = H.run_data(job_id="fbad-good-b", goal="Bookings")
        other["bodies"]["bodies"][0]["text"] = H.body_text(1, H.PICKS[0]) + " Another campaign's words."
        H.write_run(self.host, other, client_id=H.CLIENT, run_id="run-b")
        command = self.ask(run_id="run-b")
        result = records.check("result", self.module.handle(command))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([H.record_id("run-b", pick) for pick in H.PICKS], result["details"]["creative_ids"])
        first = self.store.get(H.CLIENT, "creative", H.record_id("run-a", 68))
        second = self.store.get(H.CLIENT, "creative", H.record_id("run-b", 68))
        self.assertEqual((1, H.body_text(1, 68)), (first["revision"], first["approved_text"]))
        self.assertEqual((1, "run-b"), (second["revision"], second["run_id"]))
        self.assertTrue(second["approved_text"].endswith("Another campaign's words."))

    def test_a_missing_receipt_is_a_missing_prerequisite_and_writes_nothing(self):
        self.start()
        run_dir = Path(self.host.run_folder(H.CLIENT, H.RUN))
        (run_dir / "working/checkpoints/s3-receipt.json").unlink()
        result = self.result()
        self.assert_refused(result, "missing_prerequisite")
        self.assertIn("s3-receipt.json", result["message"])

    def test_a_skill48_checker_that_does_not_answer_is_unknown_never_done(self):
        self.start(child=H.no_answer_child)
        result = self.result()
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual([], self.store.find(H.CLIENT, "creative", run_id=H.RUN))
        self.assertEqual([], self.store.find(H.CLIENT, "art_brief", run_id=H.RUN))

    def test_a_creative_id_stays_tied_to_one_overlay(self):
        def record(record_id, selection_id, overlay_index):
            asked = self.ask()
            return records.new("stored_record", **{key: asked[key] for key in records.SCOPE},
                               kind="art_brief", record_id=record_id, revision=1,
                               body={"creative_id": record_id, "selection_creative_id": selection_id,
                                     "overlay_index": overlay_index, "job_id": H.JOB,
                                     "promise_id": "promise-1", "promise_ids": ["promise-1"],
                                     "overlay": H.overlay_line(overlay_index)})

        cases = [
            ("id reused for another overlay",
             record(H.record_id(H.RUN, 68), "creative-68", 3), "already belongs to overlay"),
            ("overlay already under another id",
             record(H.record_id(H.RUN, 999), "creative-999", 68), "already has creative id"),
        ]
        for label, planted, needle in cases:
            with self.subTest(label):
                self.start()
                self.store.put("art_brief", planted)
                result = self.result()
                self.assertIn(result["state"], ("refused", "failed"), result["message"])
                self.assertEqual("conflict", result["failure_code"])
                self.assertIn(needle, result["message"])
                self.assertEqual([], self.store.find(H.CLIENT, "creative", run_id=H.RUN))


if __name__ == "__main__":
    unittest.main()
