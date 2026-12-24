"""F61-A2, F61-A5, F61-A6, F61-A7 and F61-A9: the page plan, the visit reference, two stored revisions
behind one registered test, the one question on the default page, and Version B with its record."""
import copy
import importlib.util
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H  # noqa: E402
from ufa.campaign.personas import rules  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import Conflict, Refusal  # noqa: E402

OUTSIDE_HOSTS = ("vercel", "netlify", "cloudflare", "heroku", "github pages", "install_embed", "vercel_embed")


def walk_keys(value, found=None):
    found = set() if found is None else found
    if isinstance(value, dict):
        found.update(value)
        for item in value.values():
            walk_keys(item, found)
    elif isinstance(value, list):
        for item in value:
            walk_keys(item, found)
    return found


class TestA2ThePlan(unittest.TestCase):
    def test_each_audience_gets_one_page_one_tag_two_versions_one_test_and_its_links(self):
        world = H.World()
        world.propose_and_confirm()
        plan_rec = world.build()
        self.assertEqual(("page_plan", "run-a:page-plan", 1), (plan_rec["kind"], plan_rec["record_id"], plan_rec["revision"]))
        records.check("stored_record", plan_rec)
        plan = plan_rec["body"]
        self.assertEqual(["solo", "contracts", "creators"], [a["tag"] for a in plan["audiences"]])
        destination_id = plan["destination"]["destination_id"]
        destination = world.store.get(H.CLIENT, "destination", destination_id)
        self.assertEqual(2, destination["revision"])  # saved again when the question made a new default page revision
        self.assertEqual(2, plan["destination"]["revision"])
        self.assertEqual(["solo", "contracts", "creators"], destination["approved_tags"])
        self.assertEqual("main", destination["default_page_key"])
        pages = {page["page_key"]: page for page in destination["pages"]}
        self.assertEqual({"main", "solo", "contracts", "creators"}, set(pages))
        self.assertEqual({}, pages["main"]["rules"])
        self.assertEqual("https://www.example.com/", plan["default_page"]["address"])
        self.assertEqual("https://www.example.com/", pages["main"]["address"])
        for audience in plan["audiences"]:
            tag, page_key = audience["tag"], audience["page_key"]
            page = pages[page_key]
            self.assertEqual({"audience_tag": tag}, page["rules"])
            self.assertEqual(f"https://www.example.com/{page_key}", page["address"])
            self.assertEqual(page["address"], audience["page_address"])
            self.assertEqual(["A", "B"], [v["version"] for v in page["versions"]])
            self.assertEqual([1, 1], [v["revision"] for v in page["versions"]])
            self.assertTrue(all(v["page_id"] is None for v in page["versions"]))
            for version in ("A", "B"):
                stored = world.history.page_revision(H.CLIENT, H.RUN, f"run-a:{page_key}:{version}", revision=1)
                self.assertIsNotNone(stored, (tag, version))
                self.assertEqual(audience["page_revisions"][version]["record_id"], stored["record_id"])
                self.assertEqual(audience["page_revisions"][version]["html_file"], stored["body"]["html_file"])
        experiments = world.experiments_stored()
        self.assertEqual(3, len(experiments))
        for audience, experiment in zip(plan["audiences"], experiments):
            self.assertEqual(audience["test"]["experiment_id"], experiment["experiment_id"])
            self.assertEqual({"destination_id": destination_id, "page_key": audience["page_key"]}, experiment["route"])
            self.assertEqual({"version": "A", "revision": 1}, experiment["baseline"])
            self.assertEqual({"version": "B", "revision": 1}, experiment["challenger"])
            self.assertEqual(audience["page_revisions"]["B"]["version_b"], experiment["version_b"])
        self.assertEqual(18, len(plan["links"]))
        for link in plan["links"]:
            records.check_shape("link", link)
        for audience in plan["audiences"]:
            mine = [link for link in plan["links"] if link["page_key"] == audience["page_key"]]
            self.assertEqual(list(rules.PLACES), [link["place"] for link in mine])
            for link in mine:
                self.assertEqual(audience["tag"], link["audience_tag"])
                self.assertTrue(link["address"].startswith(audience["page_address"] + "?aud=" + audience["tag"]))
        self.assertTrue(world.personas.verify_plan(H.CLIENT, H.RUN, plan_rec))

    def test_every_client_gets_this_and_no_plan_names_a_hosting_account(self):
        world = H.World(client_id="client-b")
        world.propose_and_confirm()
        plan_rec = world.build()
        plan = plan_rec["body"]
        self.assertEqual(["solo", "contracts", "creators"], [a["tag"] for a in plan["audiences"]])
        self.assertEqual(3, len(world.experiments_stored()))
        self.assertEqual(6, len([link for link in plan["links"] if link["page_key"] == "solo"]))
        self.assertTrue(all(a["page_address"].startswith("https://www.example.com/") for a in plan["audiences"]))
        text = records.canonical(plan_rec).lower()
        for word in OUTSIDE_HOSTS + ("hosting account", "outside host"):
            self.assertNotIn(word, text)
        for audience in plan["audiences"]:
            for link in [l for l in plan["links"] if l["page_key"] == audience["page_key"]]:
                self.assertTrue(link["address"].startswith("https://www.example.com/"))

    def test_the_plan_sends_only_the_expected_commands_in_the_right_order(self):
        world = H.World()
        world.propose_and_confirm()
        world.build()
        skill_actions = [c["action"] for c in world.skill71.calls]
        self.assertEqual(["page.build"] * 4, [a for a in skill_actions if a == "page.build"])
        self.assertEqual(["page.build_version_b"] * 3, [a for a in skill_actions if a == "page.build_version_b"])
        self.assertEqual(["page.add_question"], [a for a in skill_actions if a == "page.add_question"])
        self.assertEqual("page.build", skill_actions[0])
        self.assertEqual("page.add_question", skill_actions[-1])
        self.assertEqual(["destination.save"] * 2, [c["action"] for c in world.routes.calls])
        self.assertEqual([0, 1], [c["expected_revision"] for c in world.routes.calls])
        self.assertEqual(["test.register"] * 3, [c["action"] for c in world.experiments.calls])
        for command in world.skill71.calls + world.routes.calls + world.experiments.calls:
            self.assertEqual((H.CLIENT, H.RUN), (command["client_id"], command["run_id"]))
            self.assertEqual([], command["approval_refs"])
        built = [c["inputs"] for c in world.skill71.calls if c["action"] == "page.build"]
        self.assertTrue(all(i["design_system"] == 2 and i["picture_limit"] == 0 for i in built))
        destination = world.store.get(H.CLIENT, "destination", "run-a:destination")
        self.assertTrue(all(page["state"] == "draft" for page in destination["pages"]))

    def test_a_repeat_build_returns_the_stored_plan_and_builds_nothing_twice(self):
        world = H.World()
        world.propose_and_confirm()
        first = world.build()
        counts = (len(world.skill71.calls), len(world.routes.calls), len(world.experiments.calls))
        second = world.build()
        self.assertEqual(first, second)
        self.assertEqual(counts, (len(world.skill71.calls), len(world.routes.calls), len(world.experiments.calls)))
        self.assertEqual(1, len(world.store.find(H.CLIENT, "page_plan", run_id=H.RUN)))
        with self.assertRaises(Conflict):
            world.build(promise_id="promise-2")
        self.assertEqual(first, world.personas.plan(H.CLIENT, H.RUN))

    def test_a_refusal_leaves_no_plan_and_names_what_failed(self):
        world = H.World(routes_world="refuses")
        world.propose_and_confirm()
        with self.assertRaises(Refusal) as caught:
            world.build()
        self.assertIn("destination", str(caught.exception))
        self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))
        self.assertEqual([], world.experiments.calls)
        world2 = H.World(experiments_world="refuses")
        world2.propose_and_confirm()
        with self.assertRaises(Refusal) as caught:
            world2.build()
        self.assertIn("registering the test", str(caught.exception))
        self.assertIsNone(world2.personas.plan(H.CLIENT, H.RUN))
        world3 = H.World(experiments_world="no_answer")
        world3.propose_and_confirm()
        with self.assertRaises(Refusal) as caught:
            world3.build()
        self.assertIn("unknown", str(caught.exception))
        self.assertIsNone(world3.personas.plan(H.CLIENT, H.RUN))
        world4 = H.World(skill_world="refuses")
        world4.propose_and_confirm()
        with self.assertRaises(Refusal) as caught:
            world4.build()
        self.assertIn("default page", str(caught.exception))
        self.assertIsNone(world4.personas.plan(H.CLIENT, H.RUN))

    def test_a_retry_after_a_refused_step_repeats_only_that_step(self):
        for which, ask in (("experiments", "test.register"), ("routes", "destination.save")):
            with self.subTest(which=which):
                world = H.World(**{f"{which}_world": "refuses"})
                world.propose_and_confirm()
                with self.assertRaises(Refusal):
                    world.build()
                built = len(world.skill71.calls)
                getattr(world, which).world = "works"
                plan_rec = world.build()
                self.assertEqual(["page.add_question"], [c["action"] for c in world.skill71.calls[built:]])
                self.assertEqual(3, len(world.experiments_stored()))
                for audience in plan_rec["body"]["audiences"]:
                    self.assertEqual([1, 1], [audience["page_revisions"][v]["revision"] for v in ("A", "B")])
                keys = [c["request_key"] for c in getattr(world, which).calls if c["action"] == ask]
                self.assertEqual(len(keys), len(set(keys)))

    def test_a_step_whose_answer_never_came_is_not_sent_again(self):
        world = H.World(experiments_world="no_answer")
        world.propose_and_confirm()
        with self.assertRaises(Refusal):
            world.build()
        world.experiments.world = "works"
        with self.assertRaises(Refusal) as caught:
            world.build()
        self.assertIn("unknown", str(caught.exception))
        self.assertEqual(1, len(world.experiments.calls))
        self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))

    def test_bad_inputs_are_refused_before_anything_is_sent(self):
        world = H.World()
        world.propose_and_confirm()
        for more, words in (({"promise_id": ""}, "promise"),
                            ({"page_kind": "poster"}, "page_kind"),
                            ({"binding_id": "bad id"}, "binding"),
                            ({"binding_id": None}, "binding"),
                            ({"binding_id": "binding-of-another-client"}, "not stored for this client"),
                            ({"principal": {"kind": "robot", "id": "r-1"}}, "principal"),
                            ({"ad_match_brief": {"promise": "x"}}, "ad_match_brief")):
            with self.subTest(words=words):
                with self.assertRaises((Refusal, records.ContractError)) as caught:
                    world.build(**more)
                self.assertIn(words, str(caught.exception))
        self.assertEqual([], world.skill71.calls)
        self.assertEqual([], world.routes.calls)
        self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))


class TestA5VisitReferenceAndNoResult(unittest.TestCase):
    def test_the_tag_and_the_angle_are_written_on_the_visit_reference_and_links(self):
        world = H.World()
        world.propose_and_confirm()
        plan = world.build()["body"]
        for audience in plan["audiences"]:
            reference = audience["visit_reference"]
            self.assertEqual("visit_ref", reference["field"])
            self.assertEqual(audience["tag"], reference["audience_tag"])
            self.assertEqual(audience["angle"], reference["angle"])
            value = reference["value"]
            self.assertIn(audience["tag"], value)
            self.assertIn(rules.slug_angle(audience["angle"]), value)
            self.assertEqual(f"visit:{audience['tag']}:{rules.slug_angle(audience['angle'])}", value)
        for link in plan["links"]:
            query = parse_qs(urlsplit(link["address"]).query)
            self.assertEqual([link["audience_tag"]], query["aud"])
            audience = next(a for a in plan["audiences"] if a["tag"] == link["audience_tag"])
            self.assertEqual([audience["visit_reference"]["value"]], query["visit_ref"])

    def test_the_plan_states_no_result(self):
        world = H.World()
        world.propose_and_confirm()
        plan = world.build()["body"]
        self.assertTrue(plan["no_result_note"])
        banned = {"result", "results", "visits", "sign_ups", "signups", "conversions", "winner", "winners",
                  "lift", "verdict", "decided", "outcome_counts"}
        self.assertEqual(set(), walk_keys(plan) & banned)


class TestA6TwoStoredRevisionsAndOneTest(unittest.TestCase):
    def test_first_test_is_idea_b0_built_by_the_version_b_builder(self):
        world = H.World()
        world.propose_and_confirm()
        plan = world.build()["body"]
        b_calls = [c for c in world.skill71.calls if c["action"] == "page.build_version_b"]
        self.assertEqual(3, len(b_calls))
        for command, audience in zip(b_calls, plan["audiences"]):
            self.assertEqual("B0", command["inputs"]["idea"])
            self.assertEqual(1, command["inputs"]["from_revision"])
            self.assertEqual("registration", command["inputs"]["number_to_move"])
            self.assertIsNone(command["inputs"]["picture_approval_id"])
            self.assertIn(audience["name"], command["inputs"]["reason"])
            self.assertEqual(f"run-a:{audience['page_key']}:B", command["target"]["id"])
            stored_b = world.history.page_revision(
                H.CLIENT, H.RUN, f"run-a:{audience['page_key']}:B", revision=1)
            self.assertEqual("B0", stored_b["body"]["version_b"]["idea"])
            self.assertEqual(audience["page_revisions"]["B"]["version_b"], stored_b["body"]["version_b"])
            self.assertEqual("B0", audience["test"]["idea"])

    def test_the_reason_for_version_b_is_one_sentence_by_skill_71s_own_rule(self):
        path = Path(__file__).resolve().parents[3] / "shared-utils/signature_launch/design/version_b/version_b.py"
        spec = importlib.util.spec_from_file_location("f61_abfix_version_b", str(path))
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        world = H.World(facts=[
            H.fact("offer_name", "Evening class"), H.fact("primary_action", "Register"), H.fact("quality_outcome", "Attended"),
            H.fact("audience_contracts", "People chasing contracts — Stop bidding. Start winning."),
            H.fact("audience_quoted", "Late payers — They said \u201cPay later.\u201d You waited. Why?!"),
            H.fact("audience_city", "St. Louis founders — Save 3.5 hours a week")])
        world.propose_and_confirm()
        world.build()
        reasons = [c["inputs"]["reason"] for c in world.skill71.calls if c["action"] == "page.build_version_b"]
        self.assertEqual(3, len(reasons))
        for reason in reasons:
            self.assertEqual(builder.CP.norm(reason), builder._one_sentence(reason))
        self.assertIn("Second angle for People chasing contracts: Stop bidding, Start winning.", reasons)

    def test_a_first_test_whose_version_b_changes_more_than_the_words_is_refused(self):
        design = {"layout": "split", "direction": "bold-stage", "token_version": "1", "sections": ["hero", "close"],
                  "file": "runs/run-a/x/B/r1-design-record.json", "sha256": "0" * 64}
        for differs, words in (({"form_id": "form-9"}, "the form"), ({"creative_ids": ["ad-9"]}, "the ads behind it"),
                               ({"design_record": design}, "the layout"),
                               ({"design_record": dict(design, layout="cover-story", sections=["hero", "extra", "close"])},
                                "the sections")):
            with self.subTest(words=words):
                world = H.World(b_differs=differs)
                world.propose_and_confirm()
                with self.assertRaises(Refusal) as caught:
                    world.build()
                self.assertTrue(str(caught.exception).endswith(f"version B also changes: {words}"), str(caught.exception))
                self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))

    def test_a_first_test_whose_words_change_outside_the_three_places_is_refused(self):
        for break_name in ("footer", "second_band", "form_body"):
            with self.subTest(break_name=break_name):
                world = H.World(word_scope_break=break_name)
                world.propose_and_confirm()
                with self.assertRaises(Refusal) as caught:
                    world.build()
                self.assertIn("may change only the words", str(caught.exception))
                self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))
                a = world.history.page_revision(H.CLIENT, H.RUN, "run-a:solo:A", revision=1)["body"]
                b = world.history.page_revision(H.CLIENT, H.RUN, "run-a:solo:B", revision=1)["body"]
                self.assertEqual({k: v for k, v in a["design_record"].items() if k != "file"},
                                 {k: v for k, v in b["design_record"].items() if k != "file"})
                for field in ("form_id", "creative_ids", "scripts", "page_kind", "promise_id", "copy_revision"):
                    self.assertEqual(a[field], b[field])

    def test_verify_plan_refuses_stored_words_changed_out_of_scope_after_the_build(self):
        world = H.World()
        world.propose_and_confirm()
        plan_rec = world.build()
        path = world.history.page_revision(H.CLIENT, H.RUN, "run-a:solo:B", revision=1)["body"]["html_file"]
        content = world.host.fetch_file(H.CLIENT, H.RUN, path).decode("utf-8")
        world.host.keep_file(H.CLIENT, H.RUN, path,
                             content.replace("Evening class. All rights reserved.", "Another footer entirely.").encode("utf-8"))
        with self.assertRaises(Refusal) as caught:
            world.personas.verify_plan(H.CLIENT, H.RUN, plan_rec)
        self.assertIn("may change only the words", str(caught.exception))

    def test_a_later_test_changes_words_only_in_the_part_its_idea_names(self):
        ledger = stand_ins.LearningLedgerStandIn()
        ledger.add(H.example("decision"))
        same_words = H.World(ledger=ledger)
        same_words.propose_and_confirm()
        plan = same_words.build()["body"]
        self.assertEqual("B1", plan["audiences"][0]["page_revisions"]["B"]["version_b"]["idea"])
        refused = H.World(ledger=ledger, word_scope_break="hero")
        refused.propose_and_confirm()
        with self.assertRaises(Refusal) as caught:
            refused.build()
        self.assertIn("idea B1", str(caught.exception))
        self.assertIsNone(refused.personas.plan(H.CLIENT, H.RUN))

    def test_later_idea_b4_allows_button_words_and_refuses_outside_words(self):
        ledger = stand_ins.LearningLedgerStandIn()
        for idea in ("B0", "B1", "B2", "B3"):
            ledger.add(H.example("decision", idea=idea))
        allowed = H.World(ledger=ledger)
        allowed.propose_and_confirm()
        plan = allowed.build()["body"]
        self.assertEqual("B4", plan["audiences"][0]["page_revisions"]["B"]["version_b"]["idea"])
        refused = H.World(ledger=ledger, word_scope_break="footer")
        refused.propose_and_confirm()
        with self.assertRaises(Refusal) as caught:
            refused.build()
        self.assertIn("idea B4", str(caught.exception))

    def test_a_later_test_uses_the_one_idea_the_learning_ledger_picks(self):
        ledger = stand_ins.LearningLedgerStandIn()
        ledger.add(H.example("decision"))
        self.assertEqual("B1", ledger.next_idea(H.CLIENT, "opt_in", "cold"))
        world = H.World(ledger=ledger)
        world.propose_and_confirm()
        plan = world.build()["body"]
        for command, audience in zip([c for c in world.skill71.calls if c["action"] == "page.build_version_b"],
                                     plan["audiences"]):
            self.assertEqual("B1", command["inputs"]["idea"])
            self.assertEqual("B1", audience["page_revisions"]["B"]["version_b"]["idea"])

    def test_both_revisions_are_named_in_the_registered_test(self):
        world = H.World()
        world.propose_and_confirm()
        plan_rec = world.build()
        self.assertTrue(world.personas.verify_plan(H.CLIENT, H.RUN, plan_rec))
        self.assertEqual(7, len(world.revisions()))
        for audience, experiment in zip(plan_rec["body"]["audiences"], world.experiments_stored()):
            self.assertEqual({"version": "A", "revision": audience["page_revisions"]["A"]["revision"]}, experiment["baseline"])
            self.assertEqual({"version": "B", "revision": audience["page_revisions"]["B"]["revision"]}, experiment["challenger"])
            self.assertEqual({"destination_id": plan_rec["body"]["destination"]["destination_id"],
                              "page_key": audience["page_key"]}, experiment["route"])

    def test_a_plan_that_names_a_test_with_only_one_stored_revision_is_refused(self):
        world = H.World(store_b=False, experiment_strict=False)
        world.propose_and_confirm()
        with self.assertRaises(Refusal) as caught:
            world.build()
        message = str(caught.exception)
        self.assertIn("two stored revisions", message)
        self.assertIn("only one stored", message)
        self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))
        self.assertEqual(3, len(world.experiments_stored()))

    def test_verify_plan_refuses_a_stored_revision_it_cannot_find(self):
        world = H.World()
        world.propose_and_confirm()
        plan_rec = world.build()
        broken = copy.deepcopy(plan_rec["body"])
        broken["audiences"][0]["page_revisions"]["B"]["revision"] = 9
        with self.assertRaises(Refusal) as caught:
            world.personas.verify_plan(H.CLIENT, H.RUN, broken)
        self.assertIn("two stored revisions", str(caught.exception))

    def test_no_domain_connected_lists_the_setup_step_and_still_builds_both_versions(self):
        for connected in ("no", "unknown"):
            with self.subTest(connected=connected):
                world = H.World(connected=connected)
                world.propose_and_confirm()
                plan = world.build()["body"]
                self.assertEqual(3, len(plan["audiences"]))
                self.assertEqual(3, len(world.experiments_stored()))
                self.assertEqual("connect_domain", plan["set_up_steps"][0]["step"])
                self.assertIn("connect a domain", plan["set_up_steps"][0]["say"])
                for audience in plan["audiences"]:
                    self.assertEqual(1, audience["page_revisions"]["A"]["revision"])
                    self.assertEqual(1, audience["page_revisions"]["B"]["revision"])
                    self.assertTrue(audience["page_address"].startswith("https://www.example.com/"))
                self.assertEqual(18, len(plan["links"]))
                self.assertTrue(world.personas.verify_plan(H.CLIENT, H.RUN, world.personas.plan(H.CLIENT, H.RUN)))
        clean = H.World(connected="yes")
        clean.propose_and_confirm()
        self.assertEqual([], clean.build()["body"]["set_up_steps"])

    def test_with_no_domain_at_all_both_versions_still_build_and_the_step_is_listed(self):
        world = H.World(domain=None, connected="no")
        world.propose_and_confirm()
        plan = world.build()["body"]
        self.assertEqual("connect_domain", plan["set_up_steps"][0]["step"])
        self.assertEqual(3, len(world.experiments_stored()))
        self.assertTrue(all(a["page_address"] is None for a in plan["audiences"]))
        self.assertEqual([], plan["links"])
        destination = world.store.get(H.CLIENT, "destination", plan["destination"]["destination_id"])
        self.assertTrue(all(page["address"] is None for page in destination["pages"]))


class TestWordScopeTable(unittest.TestCase):
    def test_each_idea_allows_only_the_words_it_names(self):
        a = H.page_html()
        allowed = {
            "B0": {"headline": "New hero words.", "why": "A new band sentence.", "form_headline": "A new form headline."},
            "B1": {}, "B2": {},
            "B3": {"headline": "A new opening claim."},
            "B4": {"button": "Join now", "form_button": "Reserve now"},
            "B5": {"offer": "A new offer line."},
            "B6": {"phone_button": "A new phone button."},
            "B7": {},
            "B8": {"proof": "A new proof line."},
        }
        for idea, changes in allowed.items():
            with self.subTest(idea=idea):
                self.assertEqual([], rules.words_beyond_the_idea(idea, a, H.page_html(**changes)))
                self.assertTrue(rules.words_beyond_the_idea(idea, a, H.page_html(footer="Changed footer.")))
        self.assertTrue(rules.words_beyond_the_idea("B0", a, H.page_html(why="One band.", solution="A second band.")))
        self.assertTrue(rules.words_beyond_the_idea("B0", a, H.page_html(form_label="Changed label.")))
        self.assertTrue(rules.words_beyond_the_idea("B0", a, H.page_html(form_button="Changed button.")))


class TestA7TheOneQuestion(unittest.TestCase):
    def test_one_question_with_one_plain_link_per_kept_audience_on_the_default_page_only(self):
        world = H.World()
        world.propose_and_confirm()
        plan = world.build()["body"]
        question = plan["question"]
        self.assertEqual("main", question["for_page_key"])
        self.assertEqual("Which sounds most like you?", question["question"])
        self.assertTrue(question["added"])
        self.assertIsNone(question["why_not"])
        self.assertFalse(question["quiz_offered"])
        self.assertEqual(["solo", "contracts", "creators"], [c["tag"] for c in question["choices"]])
        for choice, audience in zip(question["choices"], plan["audiences"]):
            self.assertEqual(audience["button"], choice["label"])
            self.assertEqual(f"https://www.example.com/{audience['page_key']}?aud={audience['tag']}&pick=1",
                             choice["address"])
            self.assertEqual(choice["address"], audience["question_link"])
        add_calls = [c for c in world.skill71.calls if c["action"] == "page.add_question"]
        self.assertEqual(1, len(add_calls))
        command = add_calls[0]
        self.assertEqual("run-a:main:A", command["target"]["id"])
        self.assertEqual("main", command["inputs"]["page_key"])
        self.assertEqual("A", command["inputs"]["version"])
        self.assertEqual(1, command["inputs"]["revision"])
        self.assertEqual("Which sounds most like you?", command["inputs"]["question"])
        self.assertEqual([{"label": c["label"], "address": c["address"]} for c in question["choices"]],
                         command["inputs"]["choices"])
        self.assertEqual(2, question["revision"])
        # The plan and the destination name the revision that carries the question, and say it needs the look.
        self.assertEqual({"record_id": "run-a:main:A", "revision": 2, "html_file": "runs/run-a/main/A/r2.html",
                          "look_receipt": None, "needs_look": True}, plan["default_page"]["page_revision"])
        destination = world.store.get(H.CLIENT, "destination", plan["destination"]["destination_id"])
        self.assertEqual([{"version": "A", "revision": 2, "page_id": None}], destination["pages"][0]["versions"])
        for audience in plan["audiences"]:
            self.assertNotIn(audience["page_key"], [command["inputs"]["page_key"]])
            self.assertNotIn("question", audience)

    def test_a_block_that_f22_leaves_out_offers_the_quiz_instead(self):
        world = H.World(question_added=False)
        world.propose_and_confirm()
        plan = world.build()["body"]
        question = plan["question"]
        self.assertFalse(question["added"])
        self.assertTrue(question["quiz_offered"])
        self.assertTrue(question["why_not"])
        self.assertIsNone(question["revision"])
        self.assertEqual(3, len(question["choices"]))
        self.assertIsNotNone(world.personas.plan(H.CLIENT, H.RUN))

    def test_one_kept_audience_supplies_its_choice_but_no_question_block_is_added(self):
        world = H.World()
        world.propose_and_confirm([{"tag": "solo", "decision": "keep"}, {"tag": "contracts", "decision": "drop"},
                                   {"tag": "creators", "decision": "drop"}])
        plan = world.build()["body"]
        self.assertEqual(["solo"], [a["tag"] for a in plan["audiences"]])
        question = plan["question"]
        self.assertEqual(1, len(question["choices"]))
        self.assertFalse(question["added"])
        self.assertIn("at least two", question["why_not"])
        self.assertEqual([], [c for c in world.skill71.calls if c["action"] == "page.add_question"])
        self.assertEqual(1, len(world.experiments_stored()))


class TestA9VersionBAndTheLook(unittest.TestCase):
    def test_the_version_b_record_names_one_idea_and_both_versions_pass_the_look(self):
        world = H.World()
        world.propose_and_confirm()
        plan_rec = world.build()
        self.assertTrue(world.personas.verify_plan(H.CLIENT, H.RUN, plan_rec))
        for audience in plan_rec["body"]["audiences"]:
            for version in ("A", "B"):
                receipt = audience["page_revisions"][version]["look_receipt"]
                self.assertEqual("passed", receipt["status"])
                stored = world.history.page_revision(H.CLIENT, H.RUN, f"run-a:{audience['page_key']}:{version}", revision=1)
                self.assertEqual("passed", stored["body"]["look_receipt"]["status"])
                self.assertFalse(stored["body"]["needs_look"])
            record = audience["page_revisions"]["B"]["version_b"]
            self.assertEqual({"idea", "reason", "number_to_move", "unchanged", "file", "sha256"}, set(record))
            self.assertEqual("B0", record["idea"])
            self.assertEqual("registration", record["number_to_move"])
            self.assertTrue(record["unchanged"])

    def test_a_blocked_look_on_version_b_refuses_the_pair_and_stores_no_plan(self):
        world = H.World(look_status={"B": "blocked"})
        world.propose_and_confirm()
        with self.assertRaises(Refusal) as caught:
            world.build()
        self.assertIn("version B", str(caught.exception))
        self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))

    def test_a_blocked_look_on_version_a_refuses_the_pair_and_stores_no_plan(self):
        world = H.World(look_status={"A": "blocked"})
        world.propose_and_confirm()
        with self.assertRaises(Refusal) as caught:
            world.build()
        self.assertIn("did not finish (failed)", str(caught.exception))
        self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))

    def test_a_pair_without_both_passing_look_receipts_is_refused(self):
        for failed_version in ("A", "B"):
            with self.subTest(failed_version=failed_version):
                world = H.World(look_status={failed_version: "blocked"}, lie_about_look=True)
                world.propose_and_confirm()
                with self.assertRaises(Refusal) as caught:
                    world.build()
                message = str(caught.exception)
                self.assertIn("no passing look receipt", message)
                self.assertIn(f"version {failed_version}", message)
                self.assertIsNone(world.personas.plan(H.CLIENT, H.RUN))

    def test_no_plan_is_stored_while_a_stored_revision_needs_the_look(self):
        world = H.World(look_status={"B": "blocked"}, lie_about_look=True)
        world.propose_and_confirm()
        with self.assertRaises(Refusal):
            world.build()
        stored_b = world.history.page_revision(H.CLIENT, H.RUN, "run-a:solo:B", revision=1)
        self.assertEqual("blocked", stored_b["body"]["look_receipt"]["status"])
        self.assertTrue(stored_b["body"]["needs_look"])
        self.assertEqual([], world.store.find(H.CLIENT, "page_plan", run_id=H.RUN))

    def test_idea_b2_needs_its_own_picture_approval_and_without_one_the_next_idea_is_tested(self):
        ledger = stand_ins.LearningLedgerStandIn()
        for idea in ("B0", "B1"):
            ledger.add(H.example("decision", idea=idea))
        self.assertEqual("B2", ledger.next_idea(H.CLIENT, "opt_in", "cold"))
        without = H.World(ledger=ledger)
        without.propose_and_confirm()
        self.assertEqual({"B3"}, {audience["test"]["idea"] for audience in without.build()["body"]["audiences"]})
        self.assertTrue(all(not c["inputs"]["picture_approval_id"] for c in without.skill71.calls if c["action"] == "page.build_version_b"))
        world = H.World(ledger=ledger)
        world.propose_and_confirm()
        approved = world.build(picture_approval_id="approval-9")
        b_calls = [c for c in world.skill71.calls if c["action"] == "page.build_version_b"]
        self.assertEqual(3, len(b_calls))
        self.assertTrue(all(c["inputs"]["picture_approval_id"] == "approval-9" for c in b_calls))
        self.assertEqual("B2", approved["body"]["audiences"][0]["test"]["idea"])


if __name__ == "__main__":
    unittest.main()
