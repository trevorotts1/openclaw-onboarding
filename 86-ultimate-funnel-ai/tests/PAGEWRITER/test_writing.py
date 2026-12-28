"""PAGEWRITER: what a page asks its owner is what Skill 71 asks, and its desk hands Skill 71 what its own checks can read."""
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ENGINE), str(ENGINE / "tests/F22")]

import rig  # noqa: E402
from ufa.adapters.skill71 import adapter as adapter_module, desk, promise, writing  # noqa: E402

SHARED, SKILL_71 = ENGINE.parent / "shared-utils", ENGINE.parent / "71-blackceo-signature-page"


def offer(state="confirmed", **said):
    return {"facts": [{"name": name, "value": value, "state": state} for name, value in said.items()]}


class Writing(unittest.TestCase):
    def test_the_questions_are_skill_71s_own(self):
        bank = {one["id"] for one in json.loads((SHARED / "client_intake/question-bank.json").read_text())["questions"]}
        self.assertEqual({name for name, _ in writing.QUESTIONS + writing.SALES_QUESTIONS + writing.FORM_QUESTIONS + writing.OPTIONAL_QUESTIONS} - bank,
                         {"checkout_url", "checkout_price", "logo_colors", "logo_picture", "audience_profile", "form_fields", "promise", "founder_name",
                          "form_reassurance"})

    def test_the_groups_of_people_are_asked_with_the_first_questions_and_hold_no_page_back(self):
        first = {one["name"]: one for one in writing.missing({}, None, "standard")}
        self.assertTrue(first["audience_profile"]["optional"])
        self.assertNotIn("audience_profile", {one["name"] for one in writing.missing(writing.answers(offer(audience_profile="Parents")), None, "standard")})
        said = {**{name: "said" for name, _ in writing.QUESTIONS}, "deliverables": "a; b; c; d; e", "page_pictures": "said",
                "form_reassurance": "said"}
        self.assertEqual(writing.missing(said, "opt_in", "standard"), [])

    def test_the_fewest_and_the_most_pictures_are_the_layouts_own(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "writing").mkdir()
            (Path(folder) / "writing/facts.json").write_text("{}")
            desk.Desk(SKILL_71, folder)  # puts Skill 71's modules where they can be loaded
            import assemble
        shown = {form: {} for form in writing.PICTURES}
        for form in writing.PICTURES:
            for layout in assemble.recipes.load()["layouts"]:
                count = 0
                for row in layout["forms"][form]:
                    slots = assemble.GROUPS[assemble.GROUP_OF[row["block"]]].BLOCKS[row["block"]]["pictures"]
                    count += sum(3 if rule.get("per_entry") else 1 for rule in slots.values()
                                 if rule["treatment"] != "band-light-field" and (rule["required"] or rule["treatment"] == row.get("treatment")))
                for look in layout["suits_styles"]:
                    few, most = shown[form].get(look, (count, count))
                    shown[form][look] = min(count, few), max(count, most)
        self.assertEqual(shown, writing.PICTURES)
        self.assertEqual(min(few for looks in shown.values() for few, _ in looks.values()), writing.FEWEST_PICTURES, "fewer would put one picture on every page twice")

    def test_too_few_pictures_are_asked_for_before_the_writing(self):
        lines = [f"https://storage.googleapis.com/msgsndr/here/media/{n}.png Bread {n}" for n in range(11)]
        said = {**{name: "said" for name, _ in writing.QUESTIONS}, "deliverables": "a; b; c; d; e", "design_style": "C",
                "form_reassurance": "said", "page_pictures": "\n".join([*lines, lines[0]])}
        asked = writing.missing(said, "opt_in", "standard")
        self.assertEqual([one["name"] for one in asked if not one.get("optional")], ["page_pictures"])
        self.assertRegex(asked[0]["question"], "^This page needs 12 different pictures at least, because it shows none twice, and you sent 11. Send 1 more. Send the "
                                                 "addresses of your own pictures")
        said["page_pictures"] += "\nhttps://storage.googleapis.com/msgsndr/here/media/11.png Bread 11"
        self.assertEqual(writing.missing(said, "opt_in", "standard"), [])
        # The yes card is asked with no kind of page yet, and page.build with one: the same pictures are enough, or too few, for both.
        for look, places in (("A", 9), ("Block", 9), ("B Circle", 12), ("the hybrid one", 12)):
            for kind, form in (("sales", "standard"), ("opt_in", "long-form"), (None, "long-form")):
                for sent in range(places - 1, 12):
                    with self.subTest(look=look, kind=kind, sent=sent):
                        asked = writing.missing({**said, "design_style": look, "page_pictures": "\n".join(lines[:sent]), "price": "$97",
                                                 "checkout_url": "https://pay.example.com", "checkout_price": "$97"}, kind, form)
                        self.assertEqual([one["name"] for one in asked if not one.get("optional")], ["page_pictures"] if sent < places else [])

    def test_a_page_gets_a_layout_with_room_for_the_pictures_that_were_sent(self):
        """An owner with 12 pictures was refused in a cloud computer for a layout of 14 places, although two of the look's layouts have 12."""
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            run, looks = Path(folder), {"A": "opt_in", "B": "opt_in", "C": "sales"}
            for look, kind in looks.items():
                form = "standard" if kind == "sales" else "long-form"
                for sent in range(writing.PICTURES[form][look][0], writing.PICTURES[form][look][1] + 1):
                    said = {"logo_colors": "#3B2A1E and #FFFFFF", "design_style": look, "price": "$97", "checkout_price": "$97", "offer_name": "Class",
                            "checkout_url": "https://pay.example.com/bread",
                            "page_pictures": "\n".join(f"https://storage.googleapis.com/msgsndr/here/media/{n}.png Bread" for n in range(sent))}
                    desk.write(run / "writing/facts.json", {"run_id": "run-1", "page_kind": kind, "form": form, "answers": said})
                    desk.write(run / "intake.json", {"page_kind": kind, "copy_version": form, "design_style": look, "brand_file": "brand.json",
                                                     "answers_file": "intake/answers.json"})
                    desk.write(run / "brand.json", {})
                    at_work = desk.Desk(SKILL_71, folder)
                    at_work.answers()
                    import assemble
                    for direction in assemble.art_direction.load_directions():
                        if look not in direction["suits_styles"]:
                            continue
                        with self.subTest(look=look, sent=sent, direction=direction["id"]), \
                                mock.patch.object(assemble.art_direction, "choose", lambda *_, one=direction: (one, "")):
                            places = at_work.picture_places(at_work.layout()[3])
                            # Two directions have no sign-up layout of 9 places in look A: the one that lacks a single picture is named, not one of 13.
                            alone = look == "A" and sent == 9 and direction["id"] in ("modern-authority", "street-energy")
                            self.assertLessEqual(places, 10 if alone else sent)

    def test_the_app_tells_the_agent_the_picture_question_before_anything_is_known(self):
        name, asked = writing.picture_question("long-form")  # engine/host/compose.py of the app calls it so
        self.assertEqual(name, "page_pictures")
        self.assertIn("9 different ones at least and 15 at most", asked)
        self.assertIn("writing too small to read on a phone", asked)
        self.assertIn("pictures without writing", asked)

    def test_a_sign_up_page_whose_look_needs_ten_pictures_asks_for_ten_in_the_chat(self):
        lines = "\n".join(f"https://storage.googleapis.com/msgsndr/here/media/{n}.png Picture {n}" for n in range(12))
        said = {**{name: "said" for name, _ in writing.QUESTIONS}, "audience": "Consultants, founders and executives",
                "design_style": "A", "deliverables": "a; b; c; d; e", "form_reassurance": "said",
                "page_pictures": "\n".join(lines.splitlines()[:9])}
        for kind, form in (("opt_in", "long-form"), (None, "long-form")):
            with self.subTest(kind=kind):
                asked = writing.missing(said, kind, form)
                self.assertEqual(["page_pictures"], [one["name"] for one in asked if not one.keys() & {"optional", "only_when"}])
                self.assertRegex(asked[0]["question"], "^This page needs 10 different pictures at least, because it shows none twice, and you "
                                                         "sent 9. Send 1 more. Send the addresses")
        self.assertEqual([], writing.missing({**said, "page_pictures": "\n".join(lines.splitlines()[:10])}, "opt_in", "long-form"))
        for audience, needs in (("Brides and wedding planners", []), ("Young athletes and music creators", ["page_pictures"])):
            with self.subTest(audience=audience):
                self.assertEqual(needs, [one["name"] for one in writing.missing({**said, "audience": audience}, "opt_in", "long-form")
                                         if not one.get("optional")])
        sales = {**said, "price": "$97", "checkout_url": "https://pay.example.com", "checkout_price": "$97"}
        self.assertEqual([], [one["name"] for one in writing.missing(sales, "sales", "standard") if not one.get("optional")],
                         "a sales page in look A takes 9")

    def test_the_chat_asks_for_the_tenth_picture_before_the_yes(self):
        with tempfile.TemporaryDirectory() as folder:
            host = rig.ScriptedSkill71Host(folder)
            host.writes_pages = True
            adapter = rig.Skill71Adapter(host, rig.stand_ins.StoreStandIn(host=host, now=rig.stand_ins.Clock(),
                                                                         stage_reporter=rig.stand_ins.StageReporterStandIn()))
            said = {name: "said" for name, _ in writing.QUESTIONS}
            said.update({"audience": "Consultants, founders and executives", "design_style": "A", "deliverables": "a; b; c; d; e",
                         "page_pictures": "\n".join(f"https://storage.googleapis.com/msgsndr/here/media/{n}.png Picture {n}" for n in range(9))})
            adapter._latest_body = lambda *_: offer(**said)
            told = adapter.page_questions(rig.CLIENT, "run-new")
            self.assertIsNotNone(told)
            self.assertIn("I need 1 answer before this page can be written", told["message"])
            first = told["details"]["questions"][0]
            self.assertEqual("page_pictures", first["name"])
            self.assertRegex(first["question"], "^This page needs 10 different pictures at least, because it shows none twice, and you sent 9. Send 1 more.")

    def test_a_part_of_the_pictures_joins_the_ones_sent_before_and_a_whole_list_takes_their_place(self):
        def lines(*numbers, words="Bread"):
            return "\n".join(f"https://storage.googleapis.com/msgsndr/here/media/{n}.png {words} {n}" for n in numbers)

        first, whole = lines(*range(5)), lines(*range(1, 10))
        self.assertEqual(writing.with_kept_pictures(None, first), (first, ""))
        self.assertEqual(writing.with_kept_pictures(offer(page_pictures=first), lines(*range(5, 10))), (lines(*range(10)), "added to the 5 sent before"))
        self.assertEqual(writing.with_kept_pictures(offer(page_pictures=whole), whole), (whole, ""), "the same list again is no news")
        kept, _ = writing.with_kept_pictures(offer(page_pictures=first), lines(4, words="A better word"))
        self.assertEqual(kept, lines(*range(4)) + "\n" + lines(4, words="A better word"), "one picture is there once, under its newest words")
        self.assertEqual(writing.with_kept_pictures(offer(page_pictures=first), whole), (whole, "in place of 1 sent before"))

    def test_a_layout_with_more_places_than_pictures_stops_before_the_writing(self):
        """The layout is known only to Skill 71; what it needs is said before a model is asked for a word, and before a picture is opened."""
        from unittest import mock

        rows = [{"pictures": {"photo": {}, "cards": {"per_entry": True}}}, {"pictures": {"portrait": {}}}, {"pictures": {}}]
        self.assertEqual(desk.Desk.picture_places(rows), 5)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(desk.urllib.request, "urlopen", side_effect=AssertionError("opened")):
            media = "https://storage.googleapis.com/msgsndr/here/media/%s.png"
            words = ["Loaf one", "Loaf two", "Loaf three", "Loaf four", "Loaf five"]
            desk.write(Path(folder) / "writing/facts.json", {"location_id": "here", "fewest_pictures": 3, "answers": {
                "page_pictures": "\n".join(f"{media % n} {w}" for n, w in zip("abcca", words))}})
            with self.assertRaisesRegex(desk.Stop, "has 5 places for a picture and shows none twice, and you sent 3 different ones. Send 2 more"):
                desk.Desk(SKILL_71, folder).pictures(5)

    def test_only_what_the_owner_confirmed_answers_a_question(self):
        names = lambda known, kind, form="standard": [one["name"] for one in writing.missing(known, kind, form) if not one.keys() & {"optional", "only_when"}]  # noqa: E731
        needed = [name for name, _ in writing.QUESTIONS]
        self.assertEqual(names(writing.answers(None), "sales"), [*needed, "price", "checkout_url", "checkout_price", "page_pictures"])
        self.assertEqual(writing.answers(offer("found", offer_name="Class")), {})
        self.assertEqual(writing.answers(offer(audience_profile="Parents")), {"audience": "Parents", "audience_profile": "Parents"})
        colours = {"facts": [{"name": "brand_colour", "value": one, "state": "confirmed"} for one in ("#112233", "#FFFFFF")]}
        self.assertEqual(writing.answers(colours), {"brand_colors": "#112233, #FFFFFF", "logo_colors": "#112233, #FFFFFF"})
        self.assertEqual(writing.answers(offer(brand_colors="navy", logo_colors="orange")), {"brand_colors": "navy", "logo_colors": "orange"})
        self.assertEqual(writing.answers(offer(logo_colors="orange, navy")), {"brand_colors": "orange, navy", "logo_colors": "orange, navy"})
        said = {**{name: "said" for name in [*needed, "page_pictures"]}, "deliverables": "a class; a workbook; a recipe card, a call\n- a certificate",
                "form_reassurance": "said"}
        self.assertEqual(writing.missing(said, "opt_in", "long-form"), [])
        self.assertEqual(writing.missing(said, None, "standard"), [], "a page that sells asks its own three once its kind is known")
        self.assertEqual(names(said, "sales"), ["price", "checkout_url", "checkout_price"])

    def test_a_list_too_short_for_the_page_is_asked_for_again(self):
        for form in ("standard", "long-form"):
            spec = desk.read(SKILL_71 / f"references/copy-specs/{form}-v6.json")
            counted = [one["min"] for part in spec["sections"] for one in part.get("element_counts", []) if one["element"] == "inclusion_bullets"]
            self.assertEqual(counted, [writing.FEWEST_DELIVERABLES])
        said = {**{name: "said" for name, _ in writing.QUESTIONS}, "page_pictures": "said", "deliverables": "a class; a workbook; a call"}
        asked = writing.missing(said, "opt_in", "long-form")[0]
        self.assertEqual(asked["name"], "deliverables")
        self.assertRegex(asked["question"], "^You named 3 so far, and the page needs 5. What does the buyer actually get")

    def test_a_host_with_no_page_worker_asks_nothing_and_goes_on_as_before(self):
        with tempfile.TemporaryDirectory() as folder:
            host = rig.ScriptedSkill71Host(folder)
            adapter = rig.Skill71Adapter(host, rig.stand_ins.StoreStandIn(host=host, now=rig.stand_ins.Clock(),
                                                                         stage_reporter=rig.stand_ins.StageReporterStandIn()))
            self.assertIsNone(adapter.page_questions(rig.CLIENT, "run-new"))
            host.writes_pages = True
            told = adapter.page_questions(rig.CLIENT, "run-new")
            self.assertIn(writing.QUESTIONS[0][1], told["message"])
            host.keep_file(rig.CLIENT, "run-new", "font-action-plan/font-map.json", rig.FONT_MAP)
            self.assertIsNone(adapter.page_questions(rig.CLIENT, "run-new"), "words somebody else wrote are left alone")

    def test_a_page_for_sign_ups_without_its_form_is_refused_in_the_chat(self):
        """No Skill 71 is on this machine, as in the chat: the refusal comes before a cloud computer is asked for."""
        with tempfile.TemporaryDirectory() as folder:
            host = rig.ScriptedSkill71Host(folder)
            host.writes_pages = True
            host.skill_folder = lambda _number: self.fail("the page was sent off without its form")
            adapter = rig.Skill71Adapter(host, rig.stand_ins.StoreStandIn(host=host, now=rig.stand_ins.Clock(),
                                                                         stage_reporter=rig.stand_ins.StageReporterStandIn()))
            adapter.page_questions = lambda *_: None
            for kind in ("opt_in", "webinar"):
                told = adapter.handle(rig.page_revision_commands({"page_kind": kind, "form_id": None}))
                self.assertEqual((told["state"], told["message"]), ("refused", "This page needs its form first: make the form, then build the page with "
                                                                               "that form's id."))
                self.assertIn("Ask the owner which form", told["recovery_action"])

    def test_words_the_review_refused_are_written_and_reviewed_anew_when_the_page_is_asked_for_again(self):
        with tempfile.TemporaryDirectory() as folder:
            host = rig.ScriptedSkill71Host(folder)
            adapter = rig.Skill71Adapter(host, None)
            adapter._latest_body = lambda *_: offer(offer_name="The Class")
            adapter._desk = lambda *_: None
            command, run = rig.page_revision_commands({"page_kind": "opt_in", "form_id": "form-1"}), Path(host.run_folder(rig.CLIENT, rig.RUN))
            ask = lambda: adapter._answered("", command, run, "opt_in", "long-form", None)  # noqa: E731
            ask()
            state, failed = run / "private/runner-state.json", "review failed after the item's one return: "
            left = {"copy:work:stage": {"status": "blocked", "attempts": [{}, {}], "review_returns": 1,
                                        "blocked_reason": failed + "voice scored 7\n\npromise scored 6"},
                    "copy:review:stage": {"status": "done", "attempts": [{}]}, "copy:stageclose:stage": {"status": "blocked"}}
            desk.write(state, {"nodes": left})
            ask()
            self.assertEqual(desk.read(state)["nodes"], {"copy:work:stage": {
                "status": "pending", "attempts": [], "retry_context": f"\n{adapter_module.RETURNED}\nvoice scored 7\npromise scored 6\n"}})
            self.assertIn(failed, (SKILL_71 / "scripts/swarm_runner.py").read_text(encoding="utf-8"), "the runner's own words")
            desk.write(state, {"nodes": {**left, "copy:work:stage": {"status": "blocked", "blocked_reason": "timeout failure after 1 retry (attempt 2)"}}})
            ask()
            self.assertEqual(desk.read(state)["nodes"], {}, "words that were never finished begin anew, with their review")

    def test_an_owner_reads_why_the_words_did_not_pass_and_the_next_ask_starts_from_it(self):
        """The first real page of a client ended with our own log line, cut off in the middle."""
        from unittest import mock

        said = json.dumps(["1) human_significance_in_benefits / benefit_distinctness: Benefits 2 and 3 collapse into the same Friday payoff. "
                           "2) how_to_final_step: copy/internal-manuscript.md has seven steps. promise scored 7: The promise is not the one the owner gave, i.e. it is weaker"])
        with tempfile.TemporaryDirectory() as folder:
            host = rig.ScriptedSkill71Host(folder)
            adapter = rig.Skill71Adapter(host, None)
            command, run = rig.page_revision_commands({"page_kind": "opt_in", "form_id": "form-1"}), Path(host.run_folder(rig.CLIENT, rig.RUN))
            adapter._latest_body = lambda *_: offer(offer_name="The Class")
            adapter._desk = adapter._pass_on_reports = lambda *_: None
            adapter._answered("", command, run, "opt_in", "long-form", None)
            reason = adapter_module.REVIEW_FAILED + said
            desk.write(run / "private/runner-state.json", {"nodes": {"copy:work:stage": {"status": "blocked", "blocked_reason": reason},
                                                                     "copy:stageclose:stage": {"status": "blocked", "blocked_reason": "FAIL - stage copy"}}})
            adapter._handlers = {**adapter._handlers, command["action"]: lambda _: adapter._write_words(SKILL_71, rig.CLIENT, rig.RUN, run)}
            with mock.patch.object(adapter_module.skill71, "call", return_value={"exit_code": 1, "output": "- blocked: copy:work:stage"}):
                answer = adapter.handle(command)
            self.assertEqual(answer["state"], "failed")
            self.assertEqual(answer["message"], "No page was made: its words did not pass our own review. Benefits 2 and 3 collapse into the same Friday payoff. "
                             "The promise is not the one the owner gave, i.e. it is weaker. Ask for the page again and the writer starts from these remarks.")
            self.assertEqual(answer["details"]["full_text"], "copy:work:stage: " + reason, "the record keeps all of it")
            adapter._answered("", command, run, "opt_in", "long-form", None)
            again = desk.read(run / "private/runner-state.json")["nodes"]
            self.assertEqual(again, {"copy:work:stage": {"status": "pending", "attempts": [], "retry_context": f"\n{adapter_module.RETURNED}\n{said}\n"}})
            # Words that were never finished: the runner's own lines to the next writer stay in the record, and a writer's own reason is said.
            for held, told in (("\n## Retry context (failure class: timeout)\n\nThe previous attempt timed out with no valid partial outputs. Retry once in the retry lane.\n",
                                "No page was made: its words were not finished."),
                               ("\n## Retry context (failure class: validation)\n\nThe previous attempt exited 2. Stderr tail:\n\nThe model refused the key.\n",
                                "No page was made: The model refused the key.")):
                desk.write(run / "private/runner-state.json", {"nodes": {"copy:work:stage": {
                    "status": "blocked", "blocked_reason": "timeout failure after 1 retry (attempt 2)", "retry_context": held}}})
                with mock.patch.object(adapter_module.skill71, "call", return_value={"exit_code": 1, "output": "- blocked: copy:work:stage"}):
                    answer = adapter.handle(command)
                self.assertEqual(answer["message"], told)
                self.assertRegex(answer["details"]["full_text"], "^the writing of the page refused: copy:work:stage: ")
        words = adapter_module.skill71
        quoted = words.remarks_in_words(json.dumps(["1) Remove additions such as 'I did not take a dozen pictures' and 'That is the part I did not say out loud. I loved "
                                                    "those mornings.' Use only the owner's events.; claims scored 4: The letter adds 'I loved it. So did they."]))
        self.assertEqual(quoted, ["Remove additions such as 'I did not take a dozen pictures' and 'That is the part I did not say out loud. I loved those mornings.'",
                                  "Use only the owner's events.", "The letter adds 'I loved it.", "So did they."], "what it quotes stays whole")
        for remarks in ("", "word " * 90, '"one"', "A sentence of the reviewer's. " * 40, " ".join(f"Sentence {n} of the reviewer's." for n in range(40))):
            told = words.review_message(words.remarks_in_words(remarks))
            self.assertEqual(words.line_text(told), told, "it is never cut")
            self.assertTrue(told.endswith("Ask for the page again and the writer starts from these remarks."))

    def test_a_sentence_that_one_file_of_the_words_has_and_another_has_not_goes_back_to_the_writer(self):
        """The review of a real page found seven steps against six, and spent on that the one return meant for the words."""
        manuscript = ("# Private\n\n<!-- An old line. -->\n\n## Section 1: Hero\n\n**Own your week.**\n\nPlan it in *two* hours.\n\n"
                      "**[CTA BUTTON: Claim my week]**\n[CTA MICROCOPY: The workbook is yours.]\n\n## Section 11: Steps\n\n1. Choose your place.\n2. Bring your list.\n")
        public = ("Own your week.\n\nPlan it in two hours.\n\n[Claim my week](#sign-up)\n\nThe workbook is yours.\n\n1. Choose your place.\n\n2. Bring your list.\n\n"
                  "Begin now.\n\nWalk Bakery\n")
        manifest = {"title": "A tab's own title", "copy": {"1": {"headline": "Own your\u00a0week.", "support": ["Plan it in two hours."]},
                                                          "11": {"steps": [{"number": "1.", "text": "Choose your place."}, {"number": "2.", "text": "Bring your list."}]}},
                    "parts": {"closing": {"headline": "Begin now."}, "footer": {"name": "Walk Bakery"}}}

        def told(private=manuscript, page=public, held=manifest, answers=None):
            with tempfile.TemporaryDirectory() as folder:
                desk.write(Path(folder) / "writing/facts.json", {"answers": answers or {}})
                for name, value in (("internal-manuscript.md", private), ("public-copy.md", page), ("copy-manifest.json", held)):
                    desk.write(Path(folder) / "copy" / name, value)
                return desk.Desk(SKILL_71, folder).told_apart()

        self.assertEqual(told(), [])
        line, = told(private=manuscript.replace("Plan it in *two* hours.", "Plan it in one evening. <!-- Plan it in two hours. -->"),
                     page=public.replace("two hours.", "two hours. Plan it in one evening."))
        self.assertIn("section 1, says 'Plan it in two hours.', and copy/internal-manuscript.md does not", line)
        line, = told(private=manuscript + "3. Print the plan.\n")
        self.assertIn("copy/internal-manuscript.md, section 11, says 'Print the plan.', and copy/public-copy.md does not", line)
        line, = told(held={**manifest, "parts": {"closing": {"headline": "Begin today."}}})
        self.assertIn("the closing headline, says 'Begin today.', and copy/public-copy.md does not", line)
        line, = told(answers={"promise": "Own your week, without fail."})
        self.assertIn("does not hold the owner's promise", line)
        self.assertEqual(told(answers={"promise": "plan it in two hours"}) + told(answers={"promise": "None yet."}), [])
        self.assertIn("section 1, says 'Own your day.', and copy/public-copy.md and copy/internal-manuscript.md do not",
                      told(held={**manifest, "copy": {"1": {"headline": "Own your day."}}})[0])

    def test_a_manifest_with_a_slip_goes_back_to_the_writer_with_words(self):
        """A check that breaks says nothing on stdout, and then the page worker ends the build and the writer gets no other try."""
        import contextlib
        from unittest import mock

        slips = {"a comma too many": '{"copy": {"1": {"headline": "Bake."}},}', "copy as a list": {"copy": ["Bake."]}, "a list": ["Bake."],
                 "parts as a text": {"copy": {}, "parts": "Bake."}, "the closing part as a text": {"copy": {}, "parts": {"closing": "Bake."}},
                 "the buttons as a number": {"copy": {}, "ctas": 7}}
        for slip, manifest in slips.items():
            with self.subTest(slip), tempfile.TemporaryDirectory() as folder:
                run = Path(folder)
                desk.write(run / "writing/facts.json", {"page_kind": "opt_in", "answers": {"offer_name": "The Class", "business_name": "Walk Bakery"}})
                desk.write(run / "intake.json", {"page_kind": "opt_in", "copy_version": "long-form", "funnel_handoff": {"form": {"name": "Join", "form_id": "form-1"}}})
                for name, value in (("copy-manifest.json", manifest), ("public-copy.md", "Bake.\n"), ("internal-manuscript.md", "## Section 1: Hero\n\nBake.\n")):
                    desk.write(run / "copy" / name, value)
                desk.Desk(SKILL_71, folder)  # it puts Skill 71's own scripts in reach
                import assemble
                with mock.patch.object(desk.Desk, "layout", lambda _: (assemble, desk.read(run / "intake.json"), {}, [{"section": "1"}])), \
                        contextlib.redirect_stdout(io.StringIO()) as said:
                    self.assertEqual(desk.main("check", SKILL_71, folder, "copy"), 1)
                self.assertIn("copy manifest 'ctas' must be a list of CTA entries" if "buttons" in slip
                              else "copy/copy-manifest.json cannot be compared with the other files of the words: ", said.getvalue())

    def test_the_logo_colours_are_the_clients_or_asked_for(self):
        with tempfile.TemporaryDirectory() as folder:
            told = Path(folder) / "writing/facts.json"
            desk.write(told, {"answers": {"logo_colors": "navy blue, #E4572E and #FAFAFA"}})
            given = desk.Desk(SKILL_71, folder).logo_colours()
            self.assertEqual(given, {"black": "#1B2A4A", "white": "#FAFAFA"})
            desk.write(told, {"answers": {"logo_colors": "the usual"}})
            with self.assertRaisesRegex(desk.Stop, "I need the colors of your logo"):
                desk.Desk(SKILL_71, folder).logo_colours()

    def colours(self, **said):
        """The brand file Skill 71 writes and the page's own color rules, for an owner who said this."""
        import subprocess
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            facts = {**offer(business_name="Walk Bakery", **said)}
            desk.write(run / "writing/facts.json", {"run_id": "run-1", "page_kind": "opt_in", "form": "long-form", "answers": writing.answers(facts)})
            at_work = desk.Desk(SKILL_71, folder)
            at_work.answers()
            desk.write(run / "intake.json", {"brand_owner": "Walk Bakery"})
            told = subprocess.run([sys.executable, str(SKILL_71 / "scripts/brand_colors.py"), "record-answers", folder, "--answers-file",
                                   str(run / "intake/answers.json")], capture_output=True, text=True, timeout=60)
            self.assertEqual(told.returncode, 0, told.stdout + told.stderr)
            at_work.brand()
            brand = desk.read(run / "brand/client-brand.json")
            import assemble
            found = assemble.tokens.resolve_tokens({**brand, "fonts": desk.TRIAL_FONTS}, foundation=True)
            assemble._label_color(found)
            with mock.patch.object(assemble, "_font_imports", lambda _map: ""):
                css = assemble._style_text(found, {})
            self.assertEqual([one for one in found["missing"] if one["field"].startswith(("palette", "logo_only", "readable"))], [])
            checked = assemble.validate_page
            allowed = checked.brand_colors(brand)
            self.assertEqual(checked.check_authored_tokens(checked.authored_css_tokens(f"<style>{css}</style>", run / "page.html"), *allowed), [])
            # Skill 71's own limit for words, on both grounds and on the button; the button's words are never a color of the logo only
            colors, on = found["colors"], found["foundation"]["readable_text"]
            for ground in ("accent", "ground_dark", "ground_light"):
                self.assertGreaterEqual(assemble.composition.contrast_ratio(*(assemble.composition._hex_rgb(one) for one in (on[ground], colors[ground]))),
                                        assemble.composition.library()["thresholds"]["contrast_body_min"], (ground, colors))
                self.assertIn(on[ground], brand["palette"].values())
            for invented in ("#3D5A6C", "#8FA3AF", "#E07A5F", "#1F2933", "#1A1A1A"):  # the intake's own palette and its own ink
                self.assertNotIn(invented, (json.dumps(brand) + css).upper())
            return brand, [colors[one] for one in ("accent", "ground_dark", "ground_light")], css

    def test_the_page_is_painted_in_the_logos_colours_when_no_others_were_given(self):
        brand, page, css = self.colours(logo_colors="#3B2A1E and #FFFFFF")
        self.assertEqual(page, ["#3B2A1E", "#3B2A1E", "#FFFFFF"])
        self.assertEqual(brand["palette_status"], "provided", "every color is the client's own")
        self.assertNotIn("accent", brand["palette_roles"], "a client with no color left for it gets no accent")
        self.assertIn('[data-ground="ground_dark"],\n.sl-story-scrim {\n  --sl-color-accent: var(--sl-color-ground-light);', css, "a brown button on a brown band")
        brand, page, css = self.colours(logo_colors="navy and orange")
        self.assertEqual(page, ["#F77F00", "#1B2A4A", "#FFFFFF"], "white stands behind the words, for neither color is pale")
        self.assertEqual(brand["palette_status"], "suggested", "the white is not the client's word")
        self.assertNotIn(".sl-story-scrim {\n  --sl-color-accent", css)
        # Words in this red cannot be read on this cream: black and white, no made-up color.
        self.assertEqual(self.colours(logo_colors="#D62828, #F5F0E8")[1], ["#D62828", "#000000", "#FFFFFF"])
        self.assertEqual(self.colours(logo_colors="black and #FFEB3B")[1], ["#FFEB3B", "#000000", "#FFFFFF"])

    def test_the_brands_own_colours_come_before_the_logos(self):
        brand, page, _ = self.colours(logo_colors="black and white", brand_colors="background #F5F0E8, primary #7A1F3D, #1B2A4A, #C9A227")
        self.assertEqual(page, ["#7A1F3D", "#1B2A4A", "#F5F0E8"])
        self.assertEqual((brand["palette_status"], brand["palette_roles"]["secondary"]), ("provided", "#C9A227"))
        self.assertEqual(brand["logo_only_colors"], {"black": "#000000", "white": "#FFFFFF"})
        self.assertEqual(self.colours(logo_colors="#3B2A1E, #FFFFFF", brand_colors="none yet")[1], ["#3B2A1E", "#3B2A1E", "#FFFFFF"])
        self.assertEqual(self.colours(logo_colors="#1B2A4A, #FFFFFF", brand_colors="#D62828")[1], ["#D62828", "#1B2A4A", "#FFFFFF"],
                         "one brand color, and the logo gives the other")
        self.assertEqual(self.colours(logo_colors="black", brand_colors="background #111111, #FFFFFF, #C9A227")[1], ["#C9A227", "#FFFFFF", "#111111"])

    def test_any_two_colours_make_a_page_that_can_be_read(self):
        import itertools

        with tempfile.TemporaryDirectory() as folder:
            desk.write(Path(folder) / "writing/facts.json", {})
            desk.Desk(SKILL_71, folder)  # puts Skill 71's modules where they can be loaded
            import assemble
            from client_intake import palette_help
        contrast, refused = assemble.tokens.contrast, set()
        for given in itertools.permutations(sorted(set(palette_help.NAMES.values())), 2):
            places = desk.Desk.places(given, {})
            if not places:
                refused.update(given)
                continue
            main, text, page = (places[one] for one in ("primary", "text", "background"))
            self.assertIn(main, given)
            self.assertTrue({text, page} <= {*given, "#000000", "#FFFFFF"}, places)
            self.assertGreaterEqual(min(contrast(text, page), max(contrast(main, text), contrast(main, page))), 4.5, places)
        self.assertEqual(refused, {"#C0C0C0", "#E8DCC8", "#F5F0E8", "#FFFFFF"}, "only two pale colors leave no button")

    def test_a_colour_the_client_did_not_give_is_asked_for(self):
        for said, asked in (({"logo_colors": "#3B2A1E"}, "I have only one color of yours, #3B2A1E.*What is one more color of your logo"),
                            ({"logo_colors": "dark brown (#3B2A1E)"}, "I have only one color of yours, #3B2A1E"),
                            ({"logo_colors": "#FFFFFF and #F5F0E8"}, "None of your colors .*What is one more color of your logo"),
                            ({}, "I need the colors of your logo before this page can be made"),
                            ({"logo_colors": "the usual"}, "could not read any from this: the usual")):
            with self.assertRaisesRegex(desk.Stop, asked):
                self.colours(**said)

    def test_the_clients_own_logo_goes_on_the_page(self):
        from unittest import mock

        from PIL import Image
        drawn = io.BytesIO()
        Image.new("RGB", (600, 200)).save(drawn, "PNG")
        media = "https://storage.googleapis.com/msgsndr/%s/media/%s.png"
        pictures = "\n".join(f"{media % ('here', n)} Bread {n}" for n in "abcd")
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(desk.urllib.request, "urlopen", lambda *_, **__: io.BytesIO(drawn.getvalue())):
            told = {"location_id": "here", "fewest_pictures": 4, "answers": {"page_pictures": pictures, "business_name": "Walk Bakery"}}
            for logo, shown in ((None, []), (media % ("here", "logo"), [("LOGO-1", "Walk Bakery logo", 600)])):
                desk.write(Path(folder) / "writing/facts.json", {**told, "answers": {**told["answers"], "logo_picture": logo}})
                self.assertEqual(len(desk.Desk(SKILL_71, folder).pictures()), 4)
                kept = desk.read(Path(folder) / "image-map-upload/image-map.json")["brand_assets"]
                self.assertEqual([(one["id"], one["alt_text"], one["width"]) for one in kept], shown)
            desk.write(Path(folder) / "writing/facts.json", {**told, "answers": {**told["answers"], "logo_picture": media % ("elsewhere", "logo")}})
            with self.assertRaisesRegex(desk.Stop, "Your logo is not in your own"):
                desk.Desk(SKILL_71, folder).pictures()

    def test_picture_captions_say_what_each_picture_really_shows_and_fit_the_offer(self):
        """Each picture's words must be its own, true of it and about this offer; a placeholder or a file name is refused, and the review asks two questions."""
        from unittest import mock

        from PIL import Image
        drawn = io.BytesIO()
        Image.new("RGB", (600, 200)).save(drawn, "PNG")
        media = "https://storage.googleapis.com/msgsndr/here/media/%s.png"

        def pictures(*lines):
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(desk.urllib.request, "urlopen", lambda *_, **__: io.BytesIO(drawn.getvalue())):
                desk.write(Path(folder) / "writing/facts.json", {"location_id": "here", "fewest_pictures": 2, "answers": {
                    "page_pictures": "\n".join(lines), "business_name": "Walk Bakery", "offer_name": "Own Your Week"}})
                return desk.Desk(SKILL_71, folder).pictures()

        two = (f"{media % 'a'} A loaf on the cooling rack", f"{media % 'b'} Two bakers at the morning counter")
        self.assertEqual([one["id"] for one in pictures(*two)], ["IMG-001", "IMG-002"], "two distinct true captions pass")
        with self.assertRaisesRegex(desk.Stop, "Two different pictures are captioned the same: 'bread on the plate'"):
            pictures(f"{media % 'a'} Bread on the plate", f"{media % 'b'}  bread on the   plate ")
        for caption in ("photo", "istock-123.jpg", "123"):
            with self.subTest(caption=caption), self.assertRaisesRegex(desk.Stop, "not a file name or a placeholder"):
                pictures(two[0], f"{media % 'b'} {caption}")
        with tempfile.TemporaryDirectory() as folder:
            desk.write(Path(folder) / "writing/facts.json", {"answers": {"offer_name": "Bread Class"}})
            criteria = desk.Desk(SKILL_71, folder).criteria("standard")
        self.assertIn("- picture_captions_true_and_fit:", criteria)
        self.assertIn("Are the words beside it true of the picture? Does the picture fit this offer (Bread Class)?", criteria)

    def test_a_picture_under_the_librarys_new_address_is_looked_up_in_the_accounts_own_library(self):
        """https://files.leadconnectorhq.com/file/<id>/<name> names no account, so only the library's own answer counts."""
        import http.server
        import os
        import threading
        import urllib.parse
        from unittest import mock

        from PIL import Image
        drawn = io.BytesIO()
        Image.new("RGB", (600, 200)).save(drawn, "PNG")
        held = [{"_id": f"id{n}", "altId": "here", "bucketName": "msgsndr", "path": f"here/media/{n}.png", "name": f"My Bread_{n} (1).png"} for n in "abcd"]
        held += [{**held[0], "_id": "moved", "altId": "elsewhere"}, {**held[0], "_id": "odd", "path": "elsewhere/media/a.png"},
                 {**held[0], "_id": "gone", "deleted": True}]
        asked, answers = [], {"status": 200}

        class Library(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
                asked.append((self.path.partition("?")[0], self.headers["Authorization"], query))
                files = [{"_id": "other"}] * 1000 if query.get("offset") == "0" else [one for one in held if query["query"] in one["name"].lower()]
                self.send_response(answers["status"])
                self.send_header("Location", "/stolen")
                self.end_headers()
                self.wfile.write(json.dumps({"files": files}).encode())

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Library)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        new = "https://files.leadconnectorhq.com/file/%s/%s"
        good = [f"{new % ('id' + n, f'my-bread-{n}-1.png')} Bread {n}" for n in "abcd"]
        opened = []

        def pictures(lines, key="the-key", **answered):
            with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"GOHIGHLEVEL_API_KEY": key}), \
                    mock.patch.object(desk, "LIBRARY_LIST", f"http://127.0.0.1:{server.server_port}/medias/files", create=True), \
                    mock.patch.object(desk.urllib.request, "urlopen", lambda address, **_: opened.append(address) or io.BytesIO(drawn.getvalue())):
                desk.write(Path(folder) / "writing/facts.json", {"location_id": "here", "fewest_pictures": 4, "answers": {
                    "page_pictures": "\n".join(lines), "business_name": "Walk Bakery", **answered}})
                return [one["ghl_media_url"] for one in desk.Desk(SKILL_71, folder).pictures()]

        own = "https://storage.googleapis.com/msgsndr/here/media/%s.png"
        self.assertEqual(pictures(good, logo_picture=good[0].partition(" ")[0]), [own % n for n in "abcd"])
        self.assertEqual(opened, [own % n for n in "abcda"], "the logo is looked up the same way")
        self.assertEqual({(path, key, query["altId"]) for path, key, query in asked}, {("/medias/files", "Bearer the-key", "here")})
        for stranger in ("moved", "odd", "gone", "unknown"):  # another account's file, or one the library does not hold
            with self.assertRaisesRegex(desk.Stop, "not in your own Convert & Flow media library"):
                pictures([*good, f"{new % (stranger, 'my-bread-a-1.png')} Bread"])
        with self.assertRaisesRegex(desk.Stop, "Link Convert & Flow again"):
            pictures(good, key="")
        asked.clear()
        for answers["status"] in (302, 401):  # the key is never sent on, and an unread library is not a missing picture
            with self.assertRaisesRegex(desk.Stop, "could not be read"):
                pictures(good)
        self.assertNotIn("/stolen", {path for path, *_ in asked})

    def test_an_owners_heavy_photo_gets_a_light_copy_in_the_same_library_before_anything_is_written(self):
        """validate_design.py allows 160 KB for a picture; a phone gives several thousand."""
        import http.server
        import os
        import random
        import threading
        import urllib.parse
        from email import message_from_bytes
        from unittest import mock

        from PIL import Image

        def photo(seed, size=(3000, 2000)):
            grain = Image.frombytes("RGB", (100, 67), random.Random(seed).randbytes(100 * 67 * 3)).resize(size, Image.BICUBIC)
            turned, out = Image.Exif(), io.BytesIO()
            turned[0x0112] = 6  # held upright: the file lies on its side and says so
            grain.save(out, "JPEG", quality=95, exif=turned)
            return out.getvalue()

        plain = io.BytesIO()
        Image.new("RGB", (600, 200)).save(plain, "PNG")
        media = "https://storage.googleapis.com/msgsndr/here/media/"
        served = {media + "big.jpg": photo(1), **{media + f"{n}.png": plain.getvalue() for n in "bcd"}}
        self.assertGreater(len(served[media + "big.jpg"]), 1_000_000)
        files, sent, answers = [], [], {"status": 200}

        class Library(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def answer(self, status, body):
                self.send_response(status)
                self.send_header("Location", "/stolen")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_GET(self):
                query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
                self.answer(200, {"files": [one for one in files if query["query"] in one["name"]]})

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                sent.append((self.path, self.headers["Authorization"]))
                if answers["status"] != 200:
                    return self.answer(answers["status"], {})
                parts = message_from_bytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body).get_payload()
                given = {one.get_param("name", header="content-disposition"): one.get_payload(decode=True) for one in parts}
                name = given["name"].decode()
                files.append({"_id": "new1", "altId": given["locationId"].decode(), "bucketName": "msgsndr", "path": f"here/media/{name}", "name": name})
                served[media + name] = given["file"]
                self.answer(200, {"fileId": "new1", "url": f"https://files.leadconnectorhq.com/file/new1/{name}"})

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Library)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def pictures():
            with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"GOHIGHLEVEL_API_KEY": "the-key"}), \
                    mock.patch.object(desk, "LIBRARY_LIST", f"http://127.0.0.1:{server.server_port}/medias/files"), \
                    mock.patch.object(desk.urllib.request, "urlopen", lambda address, **_: io.BytesIO(served[address])):
                desk.write(Path(folder) / "writing/facts.json", {"location_id": "here", "fewest_pictures": 4, "answers": {
                    "page_pictures": "\n".join(f"{address} {'Bread' if n == 0 else f'Bread {n}'}" for n, address in enumerate(list(served)[:4])), "business_name": "Walk Bakery"}})
                return desk.Desk(SKILL_71, folder).pictures()

        first = pictures()
        self.assertEqual(sent, [("/medias/upload-file", "Bearer the-key")])
        self.assertEqual([one["ghl_media_url"] for one in first[1:]], [f"{media}{n}.png" for n in "bcd"], "a light picture stays as it is")
        light = served[first[0]["ghl_media_url"]]
        self.assertTrue(first[0]["ghl_media_url"].startswith(media + "light-"))
        self.assertLessEqual(len(light), 160_000)
        self.assertEqual(first[0]["sha256"], hashlib.sha256(light).hexdigest())
        self.assertEqual((first[0]["width"], first[0]["height"]), Image.open(io.BytesIO(light)).size)
        self.assertLess(first[0]["width"], first[0]["height"], "the photo stands upright")
        self.assertGreaterEqual(first[0]["height"], 800)

        self.assertEqual(pictures(), first)
        self.assertEqual(len(sent), 1, "the next page finds the copy that is there")

        served[media + "big.jpg"] = photo(2)
        for answers["status"] in (302, 401):  # the key is never sent on, and the owner hears it before the writing
            with self.assertRaisesRegex(desk.Stop, r"Picture 1 \(Bread\) is [\d,]+ KB, too heavy for a page, and I could not put a lighter copy.*under 160 KB"):
                pictures()
        self.assertEqual({path for path, _ in sent}, {"/medias/upload-file"})

    def test_the_copy_guide_gives_a_title_its_own_paragraph_and_no_missing_fact_a_line(self):
        """assemble.py wants every title as a sentence of its own; 'The Class: a two hour ...' on one line is refused."""
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            desk.write(Path(folder) / "writing/facts.json", {"run_id": "run-1", "answers": {"offer_name": "The Class", "business_name": "Walk Bakery", "proof": "None yet."}})
            at_work = desk.Desk(SKILL_71, folder)
            import assemble
            intake = {"copy_version": "long-form", "page_kind": "opt_in", "traffic_temperature": "warm"}
            with mock.patch.multiple(at_work, brand=mock.DEFAULT, layout=lambda: (assemble, intake, {"id": "one"}, []), pictures=lambda _places: []), \
                    mock.patch.object(assemble.cp, "main_action", return_value={"target": "form-1", "label": "Join"}):
                try:
                    at_work.brief()
                except (KeyError, OSError):
                    pass  # the other guides need a whole run; the copy's is written first
            guide = (Path(folder) / "writing/copy.md").read_text(encoding="utf-8")
        self.assertIn("an item's title and its text are two paragraphs", guide)
        self.assertIn("What the owner did not give is left out, and no line says so", guide)
        self.assertIn("## Finished words", guide)
        self.assertIn(f"## Read\n\n- {desk.SMALL_TEXTS}\n", guide, "the reviewer reads the short texts right after the copy")
        self.assertIn("Every section with items also gets a headline", guide)
        self.assertIn("## What the finished page is graded on", guide)
        self.assertIn("The sign-up popup has a heading and one line of its own", guide)
        self.assertIn('"popup": {', guide)
        self.assertIn("no two of these lines are the same", guide)
        self.assertIn("in a visitor's own words what is asked of them there", guide)
        self.assertNotIn("the button opens a short form", guide, "that order puts 'Opens a short form.' under the button")
        self.assertIn("No proof was given, so the page shows none.", guide)
        self.assertNotIn("None yet", guide)
        self.assertNotIn("checkout page", guide)
        for sales in (False, True):  # the owner is never asked what follows the form or the checkout, so the writer is not either
            for asked in ("what comes after it.", "what happens after", "what happens there"):
                self.assertNotIn(asked, at_work.graded(sales))
        self.assertIn("No picture stands on the page twice", guide)

    def test_an_owner_who_says_there_is_no_proof_gave_none(self):
        with tempfile.TemporaryDirectory() as folder:
            for said, kept in (("none yet", False), ("None", False), ("No.", False), ("N/A", False), ("No other class helped me this much. Ann, Walk Bakery", True)):
                with self.subTest(said=said):
                    desk.write(Path(folder) / "writing/facts.json", {"answers": {"proof": said}})
                    self.assertEqual("proof" in desk.Desk(SKILL_71, folder).facts["answers"], kept)

    def test_the_writer_is_told_every_line_of_the_look_that_words_decide(self):
        """A new line of the standard has to be given to the writer, or named here as the layout's own."""
        lines = {one["id"] for one in desk.read(SKILL_71 / "references/visual-standard.json")["lines"]}
        layouts_own = {"first_impression", "type", "spacing_alignment", "colour_contrast", "depth_layering", "variety_one_family"}
        self.assertEqual(lines - layouts_own, set(desk.LOOK_ASKS))
        told = desk.Desk.graded(None, True)
        for words in ("five seconds", "Button words", "under each button", "pays on the checkout page", "section 7", "makes the next one wanted",
                      "no other company's page", "no word stands alone", "One step runs the whole page", "leave the price out of that one", "in the files once, under its button",
                      "stand in the order in which they happen", "Each step names one thing the visitor does", "Never is our checkout page or the next page all"):
            self.assertIn(words, told)

    def test_the_writer_and_the_reviewer_are_told_that_the_page_is_not_copy_and_words_are_finished(self):
        """'No form; opens the checkout page.' stood under two buttons because the writer was told 'this page has no form' for that very line."""
        self.assertNotIn("has no form, so the lines", desk.Desk.graded(None, True))
        self.assertNotIn("where the button leads", desk.Desk.graded(None, True))
        for sales, wrong in ((True, "'No form; opens the checkout page.'"), (False, "'Opens a short form.'")):
            rule = desk.Desk.finished(sales)
            for words in (wrong, "is an order to you and never copy", "'Missed it; recording yours.'", "No word is left out to save room", desk.SMALL_TEXTS,
                          "criterion named finished_words", "makes it 5 at most and the verdict fail", "only short"):
                self.assertIn(words, rule)
        self.assertNotIn("checkout", desk.Desk.finished(False))

    def test_the_reviewer_gets_the_short_texts_in_a_list_of_their_own(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            desk.write(run / "writing/facts.json", {})
            desk.write(run / "copy/copy-manifest.json", {"copy": {"1": {"eyebrow": "A live class", "headline": "Own your week.", "support": ["A long text. " * 6]},
                                                                  "11": {"steps": [{"number": "1.", "text": "Choose your place."}]}},
                                                         "parts": {"footer": {"name": "Walk Bakery"}}})
            at_work = desk.Desk(SKILL_71, folder)
            import assemble
            plan = {"buttons": [{"section": "1", "label": "Claim my week", "reassurance": "The workbook is yours to keep."}]}
            with mock.patch.object(assemble.cp, "build_plan", return_value=plan):
                at_work.small_texts()
            said = (run / desk.SMALL_TEXTS).read_text(encoding="utf-8")
        self.assertEqual(said.splitlines()[2:], [
            "- section 1, button: Claim my week", "- section 1, line under the button: The workbook is yours to keep.", "- section 1, eyebrow: A live class",
            "- section 1, headline: Own your week.", "- section 11, steps, text: Choose your place.", "- end of the page, footer, name: Walk Bakery"])

    def test_every_check_of_the_copy_guide_is_named_for_the_reviewer(self):
        """The first try of a real page was judged on 15 criteria, the second on 19 others."""
        with tempfile.TemporaryDirectory() as folder:
            desk.write(Path(folder) / "writing/facts.json", {})
            for form in writing.PICTURES:
                said = desk.Desk(SKILL_71, folder).criteria(form)
                line = said.splitlines()[-1]
                self.assertEqual(line, desk.CRITERIA + "opening_promise, felt_recognition, matching_response, conviction_in_the_why, clarity_in_the_what, "
                                 "human_significance_in_benefits, founder_vulnerability_and_rise, reason_to_act, voice_and_continuity, section_writing_tests, steps_in_order, "
                                 "line_under_button, letter_signature, owner_words, promises_agree, time_promises, picture_captions_true_and_fit, finished_words")
                self.assertIn("- human_significance_in_benefits: Three distinct payoffs", said)

    def test_the_letter_is_signed_with_the_founders_own_name_when_the_owner_gave_one(self):
        """A letter that said I and my was signed with the name of the business."""
        from unittest import mock

        self.assertIn("founder_name", [one["name"] for one in writing.missing({}, "sales", "standard") if one.get("optional")])
        rows = [{"section": "12", "block": "letter-portrait-break", "copy": {"signature": {"kind": "paragraphs"}}, "pictures": {}, "drawn": []}]
        founder_wrong = "the letter is not signed with the founder's own name. End it with Ann Baker, in every file"
        business_wrong = "the letter is not signed with the business's name. End it with Walk Bakery, in every file"
        with tempfile.TemporaryDirectory() as folder:
            for given, signed, stopped in (("Ann Baker", "With care, Walk Bakery", founder_wrong),
                                           ("Ann Baker", "With care,\nAnn Baker, Walk Bakery", None), (None, "With care, Walk Bakery", None),
                                           ("none", "With care, Walk Bakery", None), (None, "With care,\nMarla Quince", business_wrong),
                                           ("none", "With care,\nMarla Quince", business_wrong)):
                with self.subTest(given=given, signed=signed):
                    desk.write(Path(folder) / "writing/facts.json", {"answers": {"business_name": "Walk Bakery",
                                                                                  **({"founder_name": given} if given else {})}})
                    desk.write(Path(folder) / "image-map-upload/image-map.json", {"images": []})
                    desk.write(Path(folder) / "copy/copy-manifest.json", {"ctas": [], "copy": {"12": {"signature": [signed]}}, "pictures": {}})
                    at_work = desk.Desk(SKILL_71, folder)
                    import assemble
                    with mock.patch.object(at_work, "layout", lambda: (assemble, {}, {}, rows)), mock.patch.object(assemble, "assemble"), \
                            mock.patch.object(assemble.cp, "build_plan", return_value={"needs": [], "buttons": []}):
                        told = at_work.trial("copy")
                    self.assertEqual(told, [stopped] if stopped else [])
                    self.assertIn("with the founder's own name, Ann Baker" if given == "Ann Baker" else "signed with the business's name, which is no fault",
                                  at_work.criteria("standard"))
            desk.write(Path(folder) / "writing/facts.json", {"answers": {}})
            desk.write(Path(folder) / "image-map-upload/image-map.json", {"images": []})
            desk.write(Path(folder) / "copy/copy-manifest.json", {"ctas": [], "copy": {"12": {"signature": ["With care,", "Marla Quince"]}}, "pictures": {}})
            at_work = desk.Desk(SKILL_71, folder)
            with mock.patch.object(at_work, "layout", lambda: (assemble, {}, {}, rows)), mock.patch.object(assemble, "assemble"), \
                    mock.patch.object(assemble.cp, "build_plan", return_value={"needs": [], "buttons": []}):
                told = at_work.trial("copy")
            self.assertEqual(told, ["the letter is not signed with the business's name. End it with the business name the owner gave, "
                                    "in every file"], "no business name told: a name the owner never gave is not let through")

    def test_the_review_marks_first_person_claims_against_the_owner_s_own_words(self):
        with tempfile.TemporaryDirectory() as folder:
            desk.write(Path(folder) / "writing/facts.json", {"answers": {"founder_name": "Marla Quince"}})
            crit = desk.Desk(SKILL_71, folder).criteria("standard")
        self.assertIn("- owner_words: Every first-person claim, habit, feeling and promise in the copy", crit)
        self.assertIn("against the owner's own words in 'What the owner said (the only facts there are)'", crit)
        self.assertIn("Only what the owner told", crit, "the founder criterion no longer asks for an admission the owner never gave")

    def test_code_refuses_founder_claims_it_can_compare_surely_with_what_the_owner_told(self):
        """An invented owner and offer: a time, a day or a clock time the owner never told, and any first person with no story at all."""
        from unittest import mock
        rows = [{"section": "12", "block": "letter-portrait-break", "copy": {"signature": {"kind": "paragraphs"}}, "pictures": {}, "drawn": []}]
        story = ("I drove a ferry for three years. One stormy morning I stepped off the boat, set my camera on a rail, and waited two minutes. "
                 "That picture still hangs in my hallway.")
        negated = ("I never drove a ferry for six years. I drove it for three years and waited two minutes. That picture still hangs in my hallway.")
        cases = (
            ("faithful", story, ["I drove a ferry for three years. One stormy morning I stepped off the boat, set my camera on a rail, and waited two minutes.",
                                 "That picture still hangs in my hallway.", "Copper Kettle Bakery"], []),
            ("the same in digits", story, ["I drove a ferry for 3 years and waited 2 minutes.", "Copper Kettle Bakery"], []),
            ("a time never told", story, ["I drove a ferry for six years.", "Copper Kettle Bakery"], ["the letter says 'six years', and the owner never told that"]),
            ("a negated sentence never tells a time", negated, ["I drove a ferry for six years.", "Copper Kettle Bakery"],
             ["the letter says 'six years', and the owner never told that"]),
            ("a word inside an untold span", story, ["I drove a ferry for six long years.", "Copper Kettle Bakery"],
             ["the letter says 'six long years', and the owner never told that"]),
            ("a word inside a told span", "I drove a ferry for six years. That picture still hangs in my hallway.",
             ["I drove a ferry for six long years.", "Copper Kettle Bakery"], []),
            ("a told span in other units", story, ["I waited 120 seconds on the rail.", "Copper Kettle Bakery"], []),
            ("a day and a clock time never told", story, ["One Friday I closed the boat at nine.", "Copper Kettle Bakery"],
             ["the letter says 'Friday'", "the letter says 'at nine'"]),
            ("no story, a first-person claim", None, ["I loved those mornings.", "Copper Kettle Bakery"],
             ["the owner gave no founder story, so the letter makes no first-person claim: 'I loved those mornings.'"]),
        )
        for name, told, letter, want in cases:
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                desk.write(Path(folder) / "writing/facts.json", {"page_kind": "opt_in", "answers": {
                    "business_name": "Copper Kettle Bakery", **({"founder_story": told} if told else {})}})
                desk.write(Path(folder) / "image-map-upload/image-map.json", {"images": []})
                desk.write(Path(folder) / "copy/copy-manifest.json", {
                    "ctas": [], "copy": {"12": {"signature": letter}}, "pictures": {},
                    "parts": {"popup": {"heading": "Get the kettle plan", "line": "Your email gets the plan."}}})
                at_work = desk.Desk(SKILL_71, folder)
                import assemble
                with mock.patch.object(at_work, "layout", lambda: (assemble, {}, {}, rows)), mock.patch.object(assemble, "assemble"), \
                        mock.patch.object(assemble.cp, "build_plan", return_value={"needs": [], "buttons": []}):
                    refused = at_work.trial("copy")
                if not want:
                    self.assertEqual(refused, [], name)
                else:
                    for words in want:
                        self.assertTrue(any(words in one for one in refused), (name, words, refused))

    def test_the_review_compares_the_pages_promises_with_the_offer_and_with_one_another(self):
        with tempfile.TemporaryDirectory() as folder:
            desk.write(Path(folder) / "writing/facts.json", {"answers": {}})
            crit = desk.Desk(SKILL_71, folder).criteria("long-form")
        for words in ("- promises_agree: Every promise on the page is compared with what the owner said they offer",
                      "contradicts another sentence of the page", "makes what the owner gives everyone conditional",
                      "promise bigger than the owner's offer", "- time_promises: Every time or duration the page promises",
                      "comes from what the owner said and stands with the thing it promises",
                      "a line under a button answers the doubt of the button above it"):
            self.assertIn(words, crit)

    def test_a_sign_up_page_asks_its_owner_what_the_form_tells_people(self):
        said = {**{name: "said" for name, _ in writing.QUESTIONS}, "deliverables": "a; b; c; d; e", "page_pictures": "said"}
        asked = writing.missing(said, "opt_in", "long-form")
        self.assertEqual([one["name"] for one in asked if not one.get("optional")], ["form_reassurance"])
        self.assertIn("what you do with the email and phone", asked[0]["question"])
        self.assertNotIn("form_reassurance", [one["name"] for one in writing.missing({}, "sales", "standard")])

    def test_the_popup_carries_the_owners_sentence_and_the_look_repair_reaches_it(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            desk.write(run / "writing/facts.json", {"page_kind": "opt_in", "answers": {
                "offer_name": "The Kettle Plan", "business_name": "Copper Kettle Bakery",
                "form_reassurance": "I email the plan as soon as you send the form, and I never text you without asking."}})
            at_work = desk.Desk(SKILL_71, folder)
            import assemble
            rows = [{"section": "1", "block": "hero-bright-photo", "copy": {}, "pictures": {}, "drawn": []}]
            desk.write(run / "image-map-upload/image-map.json", {"images": [{"id": "IMG-001", "alt_text": "Loaf"}]})
            desk.write(run / "copy/copy-manifest.json", {
                "ctas": [], "copy": {"1": {"headline": "Bake one loaf now."}}, "pictures": {},
                "parts": {"popup": {"heading": "Get the kettle plan", "line": "I email the plan as soon as you send the form."}}})
            with mock.patch.object(at_work, "layout", lambda: (assemble, {}, {}, rows)), mock.patch.object(assemble, "assemble"), \
                    mock.patch.object(assemble.cp, "build_plan", return_value={"needs": [], "buttons": []}):
                self.assertEqual(at_work.trial("copy"), [])
            desk.write(run / "copy/copy-manifest.json", {"ctas": [], "copy": {"1": {"headline": "Bake one loaf now."}}, "pictures": {}})
            with mock.patch.object(at_work, "layout", lambda: (assemble, {}, {}, rows)), mock.patch.object(assemble, "assemble"), \
                    mock.patch.object(assemble.cp, "build_plan", return_value={"needs": [], "buttons": []}):
                told = at_work.trial("copy")
            self.assertTrue(any("parts.popup needs the popup's heading and its one line" in one for one in told), told)
            desk.write(run / "image-map-upload/image-map.json", {"images": [{"id": "IMG-001", "alt_text": "Loaf"}]})
            desk.write(run / "copy/copy-manifest.json", {"copy": {"1": {"headline": "Bake one loaf now."}}, "pictures": {"1": {"photo": "IMG-001"}}})
            desk.write(run / "private/visual-check/responsive-html/round-1.json", {"failing_lines": [
                {"look": 1, "line": "form_short_safe", "score": 5, "reason": "Get the details is generic and says nothing about the visitor's details."}]})
            desk.Desk(SKILL_71, folder).look("0")
            defects = desk.read(run / "writing/look-repair.json")["defects"]
        self.assertIn("parts.popup", defects)
        self.assertIn("popup's heading and its one line", defects)
        self.assertNotIn("lines under the first and the last button", defects)

    def test_the_popup_words_stand_in_the_public_copy_and_a_headline_or_step_line_is_finished(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            desk.write(run / "writing/facts.json", {"page_kind": "sales", "answers": {}})
            desk.write(run / "copy/internal-manuscript.md", "## Section 1: Hero\n\nBake one loaf now.\n\nOne loaf: one quiet hour; no fuss.\n\n## Section 11: Steps\n\n1. Choose your flour and start.\n")
            desk.write(run / "copy/public-copy.md", "Bake one loaf now.\n\nOne loaf: one quiet hour; no fuss.\n\n1. Choose your flour and start.\n")
            desk.write(run / "copy/copy-manifest.json", {"ctas": [], "copy": {"1": {"headline": "Bake one loaf now."}},
                                                         "pictures": {"1": {"photo": "IMG-001"}}})
            rows = [{"section": one, "block": "hero-bright-photo", "copy": {}, "pictures": {}, "drawn": []} for one in ("1", "11")]
            desk.write(run / "image-map-upload/image-map.json", {"images": [{"id": "IMG-001"}]})
            at_work = desk.Desk(SKILL_71, folder)
            import assemble

            def refused():
                with mock.patch.object(at_work, "layout", lambda: (assemble, {}, {}, rows)), mock.patch.object(assemble, "assemble"), \
                        mock.patch.object(assemble.cp, "build_plan", return_value={"needs": [], "buttons": []}):
                    return at_work.trial("copy")

            self.assertEqual(refused(), [], "body text keeps its colon and semicolon")
            for headline, step, want in (("Two hours; workbook kept.", "Choose your flour and start.", "the headline: 'Two hours; workbook kept.' is two scraps"),
                                         ("Bake one loaf now.", "Click the button; pay next.", "the step line: 'Click the button; pay next.' is two scraps")):
                desk.write(run / "copy/copy-manifest.json", {"ctas": [], "copy": {"1": {"headline": headline}}, "pictures": {"1": {"photo": "IMG-001"}}})
                desk.write(run / "copy/internal-manuscript.md", f"## Section 1: Hero\n\n{headline}\n\n## Section 11: Steps\n\n1. {step}\n")
                self.assertTrue(any(want in one for one in refused()), (headline, step))

    def test_a_picture_that_holds_words_never_stands_behind_the_pages_own(self):
        """The cover of a workbook, with its title, stood behind a headline: neither could be read."""
        from unittest import mock

        rows = [{"section": one, "block": block, "copy": {}, "pictures": {"photo": {"treatment": treatment}}, "drawn": []} for one, block, treatment in (
            ("1", "hero-type-led", "caption-over-photo"), ("5", "why-dark-photo", "overlay-dark-scrim"), ("8", "benefit-arch", "mask-arch"))]
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            desk.write(run / "writing/facts.json", {"answers": {"offer_name": "Own Your Week"}})
            at_work = desk.Desk(SKILL_71, folder)
            import assemble

            def refused(*orders, places=("IMG-001", "IMG-002", "IMG-003")):
                desk.write(run / "image-map-upload/image-map.json", {"images": [{"id": f"IMG-00{n}", "alt_text": one} for n, one in enumerate(orders, 1)]})
                desk.write(run / "copy/copy-manifest.json", {"ctas": [], "copy": {}, "pictures": {
                    row["section"]: {"photo": one} for row, one in zip(rows, places)}})
                with mock.patch.object(at_work, "layout", lambda: (assemble, {}, {}, rows)), mock.patch.object(assemble, "assemble"), \
                        mock.patch.object(assemble.cp, "build_plan", return_value={"needs": [], "buttons": []}):
                    return at_work.trial("copy")

            for order in ("Our workbook, Own Your Week, beside a coffee", 'A mug that says "Steady"', "The sign over our door", "The book's cover"):
                with self.subTest(order):
                    self.assertRegex(refused("A loaf", order, "A table")[0], "section 5, slot photo has the page's own words on the picture, and IMG-002 holds "
                                     "words already.*change places with one of these: IMG-001, IMG-003")
                    self.assertEqual(refused("A loaf", order, "A table", places=("IMG-002", "IMG-001", "IMG-003")), [], "anywhere else it may stand")
            self.assertEqual(refused("A loaf", "A baker signing up a guest", "A table"), [])
            self.assertEqual(refused("The cover", "A title", "A table"), [], "with too few others no page is lost over it")

    def test_the_last_two_words_of_a_text_stay_on_one_line(self):
        with tempfile.TemporaryDirectory() as folder:
            held = Path(folder) / "copy/copy-manifest.json"
            desk.write(held, {"title": "A page of bread", "ctas": [{"label": "Save my place"}], "copy": {
                "1": {"headline": "Give your week one clear plan.", "support": ["The same pile of work is waiting."]},
                "2": {"headline": "Not just answer everyone else's.", "body": ["Bread, unquestionably extraordinarily made."]},
                "12": {"message": ["I spent six years running my own studio alone.", "Come and bake."], "signature": ["With care"]}, "3": {"headline": "Two words"}},
                "parts": {"closing": {"headline": "Bake one loaf now."}, "footer": {"name": "Walk Street Bakery"}}})
            desk.Desk.together(Path(folder))
            kept = desk.read(held)
        self.assertEqual(kept["copy"]["1"], {"headline": "Give your week one clear\u00a0plan.", "support": ["The same pile of work is\u00a0waiting."]})
        self.assertEqual(kept["copy"]["2"]["headline"], "Not just answer everyone else's.", "together they are wider than a phone's narrowest place")
        self.assertEqual(kept["copy"]["2"]["body"], ["Bread, unquestionably extraordinarily made."])
        self.assertEqual(kept["copy"]["3"], {"headline": "Two words"})
        self.assertEqual(kept["copy"]["12"]["message"], ["I spent six years running my own studio\u00a0alone.", "Come and\u00a0bake."])
        self.assertEqual((kept["parts"], kept["title"]), ({"closing": {"headline": "Bake one loaf\u00a0now."}, "footer": {"name": "Walk Street Bakery"}}, "A page of bread"))

    def test_version_bs_words_hold_together_and_its_button_keeps_its_label(self):
        with tempfile.TemporaryDirectory() as folder:
            desk.write(Path(folder) / "writing/facts.json", {"answers": {}})
            at_work = desk.Desk(SKILL_71, folder)
            for said, kept in (({"copy": {"1": {"headline": "Bake one loaf now."}}, "form_headline": "Take one loaf home."},
                                {"copy": {"1": {"headline": "Bake one loaf\u00a0now."}}, "form_headline": "Take one loaf\u00a0home."}),
                               ({"button_label": "Save my place"}, {"button_label": "Save my place"})):
                desk.write(Path(folder) / "b.json", said)
                at_work.hold("b.json")
                self.assertEqual(desk.read(Path(folder) / "b.json"), kept)

    def test_what_the_page_check_or_the_look_would_refuse_goes_back_to_the_writer_first(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            desk.write(run / "writing/facts.json", {})
            desk.write(run / "image-map-upload/image-map.json", {"images": [{"id": f"IMG-00{n}"} for n in (1, 2)]})
            at_work = desk.Desk(SKILL_71, folder)
            import assemble
            rows = [{"section": one, "block": "hero-bright-photo", "copy": {}, "pictures": {"photo": {}}, "drawn": []} for one in "12"]

            def refused(first, second, *under, letter="", label="Show me my steady week"):
                desk.write(run / "copy/copy-manifest.json", {"ctas": [], "copy": {"2": {"message": [letter]}}, "pictures": {"1": {"photo": first}, "2": {"photo": second}}})
                plan = {"needs": [], "buttons": [{"section": str(n), "label": label, "reassurance": one} for n, one in enumerate(under, 1)]}
                with mock.patch.object(at_work, "layout", lambda: (assemble, {}, {}, rows)), mock.patch.object(assemble.cp, "build_plan", return_value=plan), \
                        mock.patch.object(assemble, "assemble"):
                    return at_work.trial("copy")

            self.assertEqual(refused("IMG-001", "IMG-002", "It takes two hours.", "You keep the workbook."), [])
            self.assertRegex(refused("IMG-001", "IMG-002", "Join the live class.", "Two hours.", "join the live class")[0], "the same in sections 1, 3: each")
            self.assertRegex(refused("IMG-001", "IMG-002", "Name, email and phone; then I send the class link.", "Two hours.")[0], "at most 45 characters: .*link.' .50.$")
            self.assertRegex(refused("IMG-001", "IMG-002", "One.", "Two.", label="Close My Friday Without Guilt")[0], "at most 24 letters.*Guilt' .29.")
            rows[1].update(block="letter-portrait-break", copy={"message": {"kind": "paragraphs"}, "signature": {"kind": "paragraphs"}})
            for size, stopped in ((134, 0), (135, 1)):
                self.assertEqual(len(refused("IMG-001", "IMG-002", "Two hours.", "A workbook.", letter="a" * size)), stopped, "a phone shows it in large letters")
            self.assertRegex(refused("IMG-001", "IMG-001", "Two hours.", "A workbook.")[0], "IMG-001 in more than one place.*Not used yet: IMG-002")
            rows[1].update(block="who-editorial-rows", copy={"headline": {"kind": "text"}, "intro": {"kind": "paragraphs"}, "message": {"kind": "items"}})
            desk.write(run / "copy/internal-manuscript.md", "[CTA MICROCOPY: No form; opens the checkout page.]\n\n[CTA MICROCOPY: Missed it; recording yours.]\n")
            told = refused("IMG-001", "IMG-002", "Two hours.", "A workbook.")
            self.assertRegex(told[0], "section 2 shows a list and nothing above it says what it is")
            self.assertRegex(told[1], "'No form; opens the checkout page.' says how the page is built.*'Missed it; recording yours.' is two scraps")

    def test_a_line_under_a_button_that_names_the_checkout_page_is_refused_by_the_plan_trial(self):
        """The plan trial refuses the four lines that described the button on three real pages, and passes the eight repaired lines."""
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            desk.write(run / "writing/facts.json", {})
            desk.write(run / "image-map-upload/image-map.json", {"images": [{"id": f"IMG-00{n}"} for n in (1, 2)]})
            at_work = desk.Desk(SKILL_71, folder)
            import assemble
            rows = [{"section": one, "block": "hero-bright-photo", "copy": {}, "pictures": {"photo": {}}, "drawn": []} for one in "12"]

            def refused(line):
                desk.write(run / "copy/copy-manifest.json", {"ctas": [], "copy": {}, "pictures": {"1": {"photo": "IMG-001"}, "2": {"photo": "IMG-002"}}})
                desk.write(run / "copy/internal-manuscript.md", f"[CTA MICROCOPY: {line}]\n")
                with mock.patch.object(at_work, "layout", lambda: (assemble, {}, {}, rows)), \
                        mock.patch.object(assemble.cp, "build_plan", return_value={"needs": [], "buttons": []}), mock.patch.object(assemble, "assemble"):
                    return at_work.trial("copy")

            for line in ("Opens the checkout page to join and pay.", "Opens the checkout page to save your place.",
                         "Opens checkout; enter your details.", "Opens checkout to pay and enroll."):
                with self.subTest(line=line):
                    told = refused(line)
                    self.assertEqual(len(told), 1)
                    self.assertIn(f"'{line}' says how the page is built", told[0])
            for line in ("Live class, workbook and recording included.", "Seven pieces, one payment of $97.",
                         "Bring your week. We plan it together.", "Four weeks, on the phone you already have.",
                         "Seven pieces, one payment of $149.", "Your first morning walk starts here.",
                         "Founders ready for one steady week.", "save your four weekly lessons"):
                with self.subTest(line=line):
                    self.assertEqual(refused(line), [])

    def test_a_picture_with_a_middle_as_light_as_the_page_is_kept_out_of_a_round_place(self):
        """A person before a white sun: the page check calls that round picture empty, and a whole good page was lost over it."""
        from unittest import mock

        from PIL import Image, ImageDraw

        def photo(sun):
            picture, out = Image.new("RGB", (900, 600), "#C96A2B"), io.BytesIO()
            if sun:
                ImageDraw.Draw(picture).ellipse((410, 260, 490, 340), fill="white")
            picture.save(out, "PNG")
            return out.getvalue()

        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            desk.write(run / "writing/facts.json", {})
            desk.write(run / "private/brand.json", {"palette": {"gold": "#C96A2B", "navy": "#12343B", "cream": "#FFFFFF"},
                                                    "palette_roles": {"primary": "#C96A2B", "background": ["#FFFFFF"], "text": "#12343B"}})
            desk.write(run / "image-map-upload/image-map.json", {"images": [{"id": f"IMG-00{n}"} for n in (1, 2)]})
            at_work = desk.Desk(SKILL_71, folder)
            import assemble
            intake = {"copy_version": "standard", "brand_file": "private/brand.json"}
            rows = [{"section": one, "block": "hero-circle", "copy": {}, "pictures": {"photo": {"treatment": treatment}}, "drawn": []}
                    for one, treatment in (("1", "mask-circle"), ("2", "split"))]
            asked = lambda ground: at_work.empty_when_round(assemble, intake, {"forms": {"standard": [{"section": "1", "ground": ground}]}}, rows)  # noqa: E731
            at_work.files = {"IMG-001": photo(True), "IMG-002": photo(False)}
            self.assertEqual(asked("ground_dark"), {}, "on a dark page the white sun is seen")
            empty = asked("ground_light")
            self.assertEqual(empty, {"1 photo": ["IMG-001"]})
            desk.write(run / "writing/empty-when-round.json", empty)

            def refused(first, second):
                desk.write(run / "copy/copy-manifest.json", {"ctas": [], "copy": {}, "pictures": {"1": {"photo": first}, "2": {"photo": second}}})
                with mock.patch.object(at_work, "layout", lambda: (assemble, {}, {}, rows)), mock.patch.object(assemble, "assemble"), \
                        mock.patch.object(assemble.cp, "build_plan", return_value={"needs": [], "buttons": []}):
                    return at_work.trial("copy")

            self.assertRegex(refused("IMG-001", "IMG-002")[0], "section 1, slot photo is round, and IMG-001 would look empty.*one of these: IMG-002")
            self.assertEqual(refused("IMG-002", "IMG-001"), [], "in a place that is not round it may stand")
            at_work.files.pop("IMG-002")
            self.assertEqual(asked("ground_light"), {}, "with no other picture the page check decides")

    def refused_look(self, turn, failing, shown=("IMG-001", "IMG-002"), given=2, first=(), fails=(), seen=()):
        with tempfile.TemporaryDirectory() as folder:
            run, notes = Path(folder), lambda names, said: [{"look": 1, "line": name, "score": 5, "reason": f"{said} {name}"} for name in names]  # noqa: E731
            desk.write(run / "writing/facts.json", {})
            desk.write(run / "image-map-upload/image-map.json", {"images": [{"id": f"IMG-00{n}", "alt_text": f"Loaf {n}"} for n in range(1, given + 1)]})
            desk.write(run / "copy/copy-manifest.json", {"copy": {"1": {"headline": "Not just answer everyone else's."}},
                                                         "pictures": {str(n): {"photo": one} for n, one in enumerate(shown)}})
            desk.write(run / "private/visual-check/responsive-html/round-1.json", {"failing_lines": notes([*failing, *first], "At first")})
            desk.write(run / "private/visual-check/responsive-html/round-3.json", {
                "failing_lines": notes(failing, "At last"), "automatic_fails": [{"look": look, "fail": one} for one in fails for look in (1, 2)]})
            desk.write(run / "private/reviews/responsive-html/visual-check-2.review.json", {"specific_defects": ["polish: a mark", *seen]})
            desk.Desk(SKILL_71, folder).look(str(turn))
            return desk.read(run / "writing/look-repair.json")

    def test_a_refused_look_goes_to_the_writer_with_what_it_named(self):
        asked = self.refused_look(0, ["doubts_answered", "polish", "type"], first=["path_down"])
        self.assertEqual(asked["owner"], "")
        self.assertNotIn("\n\n", asked["defects"], "the page worker reads one block")
        self.assertIn("- At last doubts_answered / At first doubts_answered -> Write the line under every button new.", asked["defects"])
        self.assertIn("This one ends with long words: 'Not just answer everyone else's.'", asked["defects"])
        self.assertNotIn("path_down", asked["defects"], "a line that passed since is left alone")
        failed = self.refused_look(0, [], fails=["unreadable_text", "sideways_scroll"], seen=["automatic fail: unreadable_text: tiny notes in the hero picture"])["defects"]
        self.assertEqual(failed.count("\n"), 1, "once for both looks, and nothing for a fail that words cannot end")
        self.assertIn("- unreadable_text: tiny notes in the hero picture -> Make the page's own words", failed)
        self.assertIn("give that place another picture", failed)
        self.assertEqual(self.refused_look(0, ["type", "depth_layering"]), {"owner": "", "defects": ""}, "words cannot help the layout's own lines")

    def test_every_automatic_fail_that_words_can_end_is_the_standards_own(self):
        self.assertLessEqual(set(desk.FAIL_ASKS), {one["id"] for one in desk.read(SKILL_71 / "references/visual-standard.json")["automatic_fails"]})

    def test_refused_pictures_are_changed_for_others_or_asked_for(self):
        self.assertIn("IMG-003 (Loaf 3)", self.refused_look(1, ["pictures"], given=3)["defects"])
        self.assertIn("change places", self.refused_look(0, ["pictures"])["defects"])
        for turn, shown in ((1, ("IMG-001", "IMG-002")), (0, ("IMG-001", "IMG-002", "IMG-001"))):
            asked = self.refused_look(turn, ["pictures", "polish"], shown=shown)
            self.assertEqual(asked["defects"], "")
            self.assertRegex(asked["owner"], r"^The page is not offered, because its pictures .* all 2 you sent are on it already\. Send other pictures .*\.$")
            self.assertLessEqual(len(asked["owner"]), 300)

    def test_version_bs_writer_knows_the_new_promise_stands_once(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            desk.write(Path(folder) / "writing/facts.json", {"answers": {"offer_name": "The Class"}})
            desk.write(Path(folder) / "copy/copy-manifest.json", {"copy": {"1": {"headline": "Bake"}}, "parts": {"closing": {"headline": "Come"}},
                                                                  "ctas": [{"label": "Join", "primary": True}]})
            at_work = desk.Desk(SKILL_71, folder)
            import assemble
            layout = {"id": "one", "forms": {"standard": []}}
            for idea, told in (("B0", True), ("B3", False)):
                with mock.patch.object(at_work, "layout", lambda: (assemble, {"copy_version": "standard"}, layout, [{"section": "1", "copy": {"headline": {"kind": "text"}}}])):
                    at_work.version_b(idea, "Fresh bread every Friday")
                guide = (Path(folder) / "writing/version-b.md").read_text(encoding="utf-8")
                self.assertEqual("The new promise stands once, in the hero's headline." in guide, told, idea)

    def test_the_form_asks_for_what_the_owner_said_and_for_all_four_when_nothing_was_said(self):
        four = ["first_name", "last_name", "email", "phone"]
        for said, fields in ((None, four), ("First name, last name, email, phone", four), ("name and email only", four[:3]),
                             ("just an e-mail address", ["email"]), ("Mobile number, first name, email", ["first_name", "email", "phone"])):
            self.assertEqual(writing.form_fields(said), fields, said)
        for said in ("only their name", "name and email, no phone", "email and company"):  # never guessed at
            with self.assertRaisesRegex(ValueError, "Name only what it should ask for"):
                writing.form_fields(said)
        self.assertNotIn("phone", writing.consent_line(four[:3]))
        self.assertEqual([one["name"] for kind in ("opt_in", "sales") for one in writing.missing({}, kind, "standard") if one["name"] == "form_fields"], ["form_fields"])

    def test_the_page_and_the_accounts_own_form_ask_for_the_same(self):
        from unittest import mock

        def page(*hidden):
            item = '<div id="el_{0}" class="col-12 form-field-wrapper"><div class="form-builder--item field-container{1}"><input name="{0}" data-q="{0}"></div></div>'
            return "".join(item.format(one, " d-none" if one in hidden else "")
                           for one in ("first_name", "last_name", "phone", "email", "zhc_visit_ref", "terms_and_conditions")).encode()

        with tempfile.TemporaryDirectory() as folder:
            def settle(answer, **said):
                desk.write(Path(folder) / "writing/facts.json", {"page_kind": "opt_in", "form_id": "form-1", "answers": said})
                with mock.patch.object(desk.urllib.request, "urlopen", side_effect=lambda *_, **__: io.BytesIO(answer)) as asked:
                    desk.Desk(SKILL_71, folder).form_fields()
                return asked.call_count, desk.read(Path(folder) / "launch/popup-config.json")

            wanted = {"fields": ["first_name", "last_name", "email"], "consent": "By sending this form you agree that we may contact you by email."}
            self.assertEqual(settle(page("phone", "zhc_visit_ref"), form_fields="name and email"), (1, wanted))
            with self.assertRaisesRegex(desk.Stop, "asks for first name, last name and email address, but your sign-up form asks for "
                                                   "first name, last name, email address, phone number. Change that form"):
                settle(page("zhc_visit_ref"), form_fields="name and email")
            # Where the owner said nothing, the form is read too, and its own fields are the ones the words name.
            self.assertEqual(settle(page("zhc_visit_ref")), (1, {"fields": ["first_name", "last_name", "email", "phone"]}))
            self.assertEqual(settle(page("last_name", "phone", "zhc_visit_ref")), (1, {**wanted, "fields": ["first_name", "email"]}))
            self.assertIn("the visitor only leaves first name and email address next", desk.Desk(SKILL_71, folder).graded(False))
            own = page("last_name", "phone", "zhc_visit_ref").replace(b'"terms_and_conditions"', b'"your_shop"')
            self.assertEqual(settle(own), (1, {**wanted, "fields": ["first_name", "email"], "asks": ["first_name", "email", "your_shop"]}))
            self.assertIn("asks only for first name, email address and your shop", desk.Desk(SKILL_71, folder).graded(False))
            # A file the visitor has to send stands on the form without a data-q: it goes by the name the visitor reads there.
            upload = (b'<div id="el_9"><div class="file-upload"><label class="field-label" for>Your <b>logo</b> &amp; font <span>*</span></label>'
                      b'<input id class="file-input" type="file" accept name="Your logo" aria-label="Your logo" aria-required="true"></div></div>')
            settled = settle(page("last_name", "phone", "zhc_visit_ref") + upload)
            self.assertEqual(settled, (1, {**wanted, "fields": ["first_name", "email"], "asks": ["first_name", "email", "Your logo & font"]}))
            self.assertIn("asks only for first name, email address and Your logo & font", desk.Desk(SKILL_71, folder).graded(False))
            with self.assertRaisesRegex(desk.Stop, "but your sign-up form asks for first name, last name, email address, Your logo & font. Change that form"):
                settle(page("phone", "zhc_visit_ref") + upload, form_fields="name and email")
            self.assertEqual(desk.form_asks(upload.replace(b'"file-upload"', b'"file-upload d-none"').decode()), set())
            with self.assertRaisesRegex(desk.Stop, "asks for first name, and it has to ask for an email address too. Add one to it in Convert & Flow"):
                settle(page("last_name", "phone", "email", "zhc_visit_ref"))
            desk.write(Path(folder) / "writing/facts.json", {"page_kind": "opt_in", "form_id": None, "answers": {}})
            with mock.patch.object(desk.urllib.request, "urlopen", side_effect=AssertionError("opened")):
                desk.Desk(SKILL_71, folder).form_fields()

            at_work = desk.Desk(SKILL_71, folder)
            self.assertIn("the form asks only for first name, last name, email address and phone number", at_work.graded(False))
            at_work.facts["answers"]["form_fields"] = "name and email"
            self.assertIn("the visitor only leaves first name, last name and email address next, so", at_work.graded(False))
        for line, asks in (("A short form asks for name, email, phone.", True), ("Enter your name, email address and phone number.", True),
                           ("Your name and the phone settings card.", False), ("Open the email on your phone.", False)):
            self.assertEqual(bool(desk.ASKS_PHONE.search(line)), asks, line)

    def test_a_cleared_form_preference_uses_the_accounts_own_fields_and_needs_its_email(self):
        from unittest import mock

        def page(*shown):
            return "".join(f'<div id="el_{one}"><div class="form-builder--item"><input name="{one}" data-q="{one}"></div></div>'
                           for one in shown).encode()

        with tempfile.TemporaryDirectory() as folder:
            desk.write(Path(folder) / "writing/facts.json",
                       {"page_kind": "opt_in", "form_id": "form-1", "answers": writing.answers(offer())})
            with mock.patch.object(desk.urllib.request, "urlopen", side_effect=lambda *_, **__: io.BytesIO(page("first_name", "email"))):
                desk.Desk(SKILL_71, folder).form_fields()
            self.assertEqual({"fields": ["first_name", "email"],
                              "consent": "By sending this form you agree that we may contact you by email."},
                             desk.read(Path(folder) / "launch/popup-config.json"))
            with mock.patch.object(desk.urllib.request, "urlopen", side_effect=lambda *_, **__: io.BytesIO(page("first_name"))), \
                    self.assertRaisesRegex(desk.Stop, "it has to ask for an email address too"):
                desk.Desk(SKILL_71, folder).form_fields()

    def test_the_accounts_form_is_read_under_our_own_name_and_an_empty_or_unread_one_is_called_that(self):
        """A real request to a front door like Convert & Flow's, which refuses the name of Python itself (403, error code 1010)."""
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread
        from unittest import mock

        from ufa.campaign.intake import website

        item = '<form class="form-builder--wrap"><div id="el_1"><div class="form-builder--item">{}</div></div></form>'
        email, button = item.format('<input name="email" data-q="email">'), item.format('<button type="submit">Send</button>')
        names, answer = [], [200, email]

        class FrontDoor(BaseHTTPRequestHandler):
            def do_GET(self):
                names.append(self.headers["User-Agent"])
                code, body = (403, "error code: 1010") if names[-1].startswith("Python-urllib") else answer
                self.send_response(code)
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *_):
                pass

        server = HTTPServer(("127.0.0.1", 0), FrontDoor)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(desk, "FORM_PAGE", f"http://127.0.0.1:{server.server_port}/widget/form/"):
            desk.write(Path(folder) / "writing/facts.json", {"page_kind": "opt_in", "form_id": "form-1", "answers": {"form_fields": "email"}})
            desk.Desk(SKILL_71, folder).form_fields()
            self.assertEqual(names, [f"{website.AGENT}/1.0 (plain HTTPS request; no browser)"])
            # The name stands in the form's page as Convert & Flow sends it: one list, where every thing says at which places its own values stand.
            named = ('<script type="application/json" data-nuxt-data="nuxt-app" data-ssr="true" id="__NUXT_DATA__">'
                     '[["ShallowReactive",1],{"data":2},{"name":7,"domain":3},"x",{"form":5,"locationId":6,"name":8},{},"location-1","Convert & Flow","THE NAME"]</script>')
            for answer[:], said in (([200, button], "Your sign-up form has no fields yet, so nobody can fill it in. Add email address to it"),
                                    ([200, button + named.replace("THE NAME", "Join | the class")], r'^Your sign-up form "Join \| the class" has no fields yet, so nobody'),
                                    ([200, item.format('<input name="company">') + named.replace("THE NAME", "Form 7")],
                                     'but your sign-up form "Form 7" asks for company. Change that form'),
                                    ([200, item.format('<input name="company">')], "but your sign-up form asks for company. Change that form"),
                                    ([200, item.format('<input name="company" type="hidden">')], "asks for nothing I can read"),
                                    ([200, "<p>One moment</p>"], r"did not show me the sign-up form you named \(it sent another page\).*Open http.*/form-1 in your browser"),
                                    ([403, ""], r"did not show me the sign-up form you named \(it answered 403\).*ask for this page again in a few minutes"),
                                    ([404, ""], "^The sign-up form you named is not in Convert & Flow: its page answers 404. Name a form that is in your account")):
                with self.subTest(said), self.assertRaisesRegex(desk.Stop, said):
                    desk.Desk(SKILL_71, folder).form_fields()

    def test_an_empty_form_stops_the_page_also_when_the_owner_named_no_fields(self):
        """The words of a sign-up page were written first, and its form had no fields."""
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            desk.write(Path(folder) / "writing/facts.json", {"page_kind": "opt_in", "form_id": "form-1", "answers": {}})
            empty = b'<form class="form-builder--wrap"><button type="submit">Send</button></form>'
            with mock.patch.object(desk.urllib.request, "urlopen", side_effect=lambda *_, **__: io.BytesIO(empty)), \
                    self.assertRaisesRegex(desk.Stop, "Your sign-up form has no fields yet, so nobody can fill it in. Add first name, last name, email address and phone number"):
                desk.Desk(SKILL_71, folder).form_fields()

    def test_the_first_button_is_the_main_one(self):
        with tempfile.TemporaryDirectory() as folder:
            held = Path(folder) / "copy/copy-manifest.json"
            desk.write(held, {"ctas": [{"label": "Join"}, {"label": "Join now", "primary": True}]})
            desk.Desk.primary(Path(folder))
            self.assertEqual(desk.read(held)["ctas"], [{"label": "Join", "primary": True}, {"label": "Join now"}])

    def test_what_the_intake_settles_is_set_again_after_every_draft(self):
        """A page the look sent back was lost: its first button was still named the main one, so the copy check asked for a
        button to a form, the writer gave it one, and the page's builder refused that."""
        from unittest import mock

        checkout = "https://pay.example.test/class"
        for kind, right, wrong, link in (("sales", "external_link", "form_pop", checkout), ("opt_in", "form_pop", "external_link", None)):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as folder:
                run = Path(folder)
                desk.write(run / "writing/facts.json", {"answers": {"offer_name": "The Class", "business_name": "Walk Bakery"}})
                desk.write(run / "intake.json", {"page_kind": kind, "copy_version": "long-form", "checkout_url": checkout,
                                                 "funnel_handoff": {"form": {"name": "Join", "form_id": "form-1"}}})
                at_work = desk.Desk(SKILL_71, folder)
                import assemble
                link = link or "#" + assemble.POPUP_PREFIX
                drafted = {"copy_version": "short", "page_version": "short", "offer_name": "Another Class", "cta_destination": "https://other.example.test",
                           "sections": ["9"], "title": "Bread", "copy": {"1": {"headline": "Bake"}}, "pictures": {"1": {"photo": "IMG-002"}},
                           "ctas": [{"section": "1", "label": "Save my place", "handoff_type": wrong, "primary": True,
                                     "destination": "https://other.example.test"}],
                           "parts": {"closing": {"headline": "Come"}, "footer": {"name": "Somebody Else", "small_print": "Baked here."}}}
                desk.write(run / "copy/copy-manifest.json", drafted)
                desk.write(run / "copy/public-copy.md", "Bake.\n\n[**Save my place**](https://other.example.test)\n\n[Read on](#more)\n")
                with mock.patch.object(at_work, "layout", lambda: (assemble, desk.read(run / "intake.json"), {}, [{"section": "1"}, {"section": "2"}])), \
                        mock.patch.object(at_work, "trial", lambda _stage: []), self.assertRaises(desk.Stop):  # the words are no whole page
                    at_work.check("copy")
                self.assertEqual(desk.read(run / "copy/copy-manifest.json"), {
                    **drafted, "copy_version": "long-form", "page_version": "long-form", "offer_name": "The Class", "cta_destination": link,
                    "sections": ["1", "2"], "ctas": [{"section": "1", "label": "Save my place", "handoff_type": right}],
                    "parts": {"closing": {"headline": "Come"}, "footer": {"name": "Walk Bakery", "small_print": "Baked here."}}}, "words and pictures stay")
                self.assertEqual((run / "copy/public-copy.md").read_text(encoding="utf-8"), f"Bake.\n\n[**Save my place**]({link})\n\n[Read on](#more)\n")

                fonts = {"fonts": desk.TRIAL_FONTS, "font_rationale": "They fit.", "fonts_source": "chosen", "stage": "copy"}
                desk.write(run / "font-action-plan/font-map.json", fonts)
                at_work.settle("font-action-plan")
                self.assertEqual(desk.read(run / "font-action-plan/font-map.json"), {**fonts, **desk.FONT_MAP})
                desk.write(run / "copy/copy-manifest.json", "{no json")
                at_work.settle("copy")
                self.assertEqual((run / "copy/copy-manifest.json").read_text(encoding="utf-8"), "{no json", "the checks name a file that cannot be read")

    def test_a_blocked_look_sends_the_words_back_and_the_page_is_looked_at_again(self):
        bad = [rig.look_doc("failed", failing_lines=[("doubts_answered", "The same line stands under every button.")])] * 3
        good = [rig.look_doc("passed")]
        seen = []

        class Host(rig.ScriptedSkill71Host):
            writes_pages = True

            def _child(self, argv, environment, folder, input_text, timeout_seconds):
                name, run = Path(argv[1]).name, Path(folder)
                if name == "desk.py":
                    seen.append(("desk", argv[2], *argv[5:]))
                    if argv[2] == "look":
                        desk.write(run / "writing/look-repair.json", self.asked)
                    return self._answer(0)
                if name == "swarm_runner.py":
                    seen.append(("runner", desk.read(run / "private/runner-state.json")))
                    return self._answer(0)
                if name == "conversion_plan.py":
                    return self._answer(0)
                if name == "visual_repair.py":
                    for one in (run / "private/visual-check/responsive-html").glob("round-*.json"):
                        one.unlink()
                    self.look_plan = self.looks.pop(0)
                    seen.append(("look",))
                return super()._child(argv, environment, folder, input_text, timeout_seconds)

        def build(looks, owner="", defects="Change the words.\n- The same line"):
            seen.clear()
            with tempfile.TemporaryDirectory() as folder:
                host = Host(folder)
                host.looks, host.asked = list(looks), {"owner": owner, "defects": "" if owner else defects}
                adapter = rig.Skill71Adapter(host, rig.stand_ins.StoreStandIn(host=host, now=rig.stand_ins.Clock(),
                                                                             stage_reporter=rig.stand_ins.StageReporterStandIn()))
                run = Path(host.run_folder(rig.CLIENT, rig.RUN))
                for name, body in (("font-action-plan/font-map.json", {}), ("intake.json", {"brand_file": "brand/client-brand.json"}), ("brand/client-brand.json", {})):
                    desk.write(run / name, body)
                ended = adapter._look_and_repair({"command_id": "c-1"}, str(Path(folder) / "skill71"), rig.CLIENT, rig.RUN, run, None, True)
                return ended, [one[0] for one in seen].count("look"), [one[1] for one in seen if one[0] == "runner"]

        ended, looks, runs = build([bad, good])
        self.assertEqual((ended, looks, len(runs)), ("", 2, 1))
        node = runs[0]["nodes"]["copy:work:stage"]
        self.assertEqual((node["status"], node["attempts"]), ("pending", []))
        self.assertIn(f"{adapter_module.RETURNED}\nChange the words.", node["retry_context"])
        self.assertIn(adapter_module.RETURNED, (SKILL_71 / "scripts/swarm_runner.py").read_text(encoding="utf-8"), "the runner's own words")
        self.assertEqual(build([bad] * 3)[1:2], (3,), "two repairs at most")
        self.assertEqual(build([bad], owner="Send other pictures.")[:2], ("Send other pictures.", 1), "nobody writes when only the owner can help")
        self.assertEqual(build([good])[1:], (1, []))

    def test_a_job_cut_off_again_and_again_still_ends_after_two_rewrites(self):
        """Each computer finds only what the one before it had kept when its time was up: Skill 71's own runner is cut while the writer works."""
        import shutil
        import subprocess

        bad = [rig.look_doc("failed", failing_lines=[("doubts_answered", "The same line stands under every button.")])] * 3

        class Host(rig.ScriptedSkill71Host):
            writes_pages = True

            def _child(self, argv, environment, folder, input_text, timeout_seconds):
                name, run = Path(argv[1]).name, Path(folder or self.folder)
                if name in ("desk.py", "conversion_plan.py"):
                    if argv[2] == "look":
                        desk.write(run / "writing/look-repair.json", {"owner": "", "defects": f"Look {argv[5]}.\n- The same line\n- Another"})
                    return self._answer(0)
                if name == "visual_repair.py":
                    self.did.append("look")
                    if self.cut_at == "LOOKING":
                        shutil.copytree(run, self.kept)
                        self.cut_at = None  # what this computer still does after its time was up, nobody gets
                if name == "swarm_runner.py":
                    state = run / "private/runner-state.json"
                    told = (desk.read(state).get("nodes") or {}).get("copy:work:stage", {}).get("retry_context", "")
                    self.did.append(told)
                    if self.cut_at and self.cut_at in told:
                        copies = [sys.executable, "-c", "import shutil, sys; shutil.copytree(*sys.argv[1:])", str(run), str(self.kept)]
                        done = subprocess.run([sys.executable, str(SKILL_71 / "scripts/swarm_runner.py"), str(run), "--stages", "copy,font-action-plan",
                                               "--runtime", "generic-shell", "--worker-cmd", " ".join(f"'{one}'" for one in copies)],
                                              capture_output=True, text=True, timeout=120)
                        return self._answer(done.returncode, done.stdout + done.stderr)
                    desk.write(state, {"nodes": {"copy:work:stage": {"status": "done", "attempts": [{}]}}})
                    desk.write(run / "font-action-plan/font-map.json", {})
                    return self._answer(0)
                return super()._child(argv, environment, folder, input_text, timeout_seconds)

        with tempfile.TemporaryDirectory() as folder:
            computers = []

            def computer(cut_at=None):
                workspace = Path(folder) / str(len(computers))
                run = workspace / "runs" / rig.CLIENT / rig.RUN
                if computers:
                    shutil.copytree(computers[-1].kept, run)
                (workspace / "skill71").mkdir(parents=True)
                host = Host(str(workspace), look_plan=bad)
                host.did, host.cut_at, host.kept = [], cut_at, workspace / "kept"
                computers.append(host)
                adapter = rig.Skill71Adapter(host, rig.stand_ins.StoreStandIn(host=host, now=rig.stand_ins.Clock(),
                                                                             stage_reporter=rig.stand_ins.StageReporterStandIn()))
                said = {**{name: "said" for name, _ in writing.QUESTIONS}, "deliverables": "a; b; c; d; e",
                        "page_pictures": "\n".join(f"https://storage.googleapis.com/msgsndr/here/media/{n}.png Bread" for n in range(13)),
                        "audience_profile": "Parents", "form_reassurance": "said"}
                adapter._latest_body = lambda _client, _run, kind: offer(**said) if kind == "offer" else None
                ended = adapter.handle(rig.page_revision_commands({"page_kind": "opt_in", "form_id": "form-1"}))
                self.assertEqual(host.kept.exists(), bool(cut_at), ended["message"])
                return host.did, ended, run

            first, second = ("\nLook %d.\n- The same line\n- Another\n" % turn for turn in (0, 1))
            did = computer(cut_at="Look 0.")[0]
            self.assertEqual((did[0], did[1], len(did)), ("", "look", 3))
            did = computer(cut_at="Look 1.")[0]
            self.assertTrue(did[0].endswith(adapter_module.RETURNED + first), "the writer hears again what it was sent back for")
            self.assertEqual((did[1], len(did)), ("look", 3))
            did = computer(cut_at="LOOKING")[0]
            self.assertTrue(did[0].endswith(adapter_module.RETURNED + second))
            did, ended, run = computer()
            self.assertEqual(did, ["", "look"], "both rewrites are used, so this look is the last")
            self.assertNotIn("audience_profile", desk.read(run / "writing/facts.json")["answers"], "it plans the pages and is no word of theirs")
            self.assertRegex(ended["message"], "The page is not offered, because the look still marks down")
            self.assertEqual(desk.read(run / adapter_module.LOOK_COUNT), {}, "an ask after the answer starts anew")

            computers.clear()
            shutil.rmtree(folder)
            for _ in range(adapter_module.MOST_LOOKS):
                computer(cut_at="LOOKING")
            did, ended, run = computer()
            self.assertEqual(did, [""], "no fourth look at the same words")
            self.assertEqual(ended["state"], "failed")
            self.assertIn("the look at it was cut off 3 times before it ended", ended["message"])
            self.assertEqual(desk.read(run / adapter_module.LOOK_COUNT), {})

    def test_the_look_is_asked_once_and_the_last_reviewers_reason_is_told(self):
        """Skill 71 starts the second reviewer itself, in every round; one more here would be more tries at the code word."""
        from unittest import mock

        stopped = {"exit_code": 1, "output": "REVIEWER round 1: exit 1 (session r1)\nThe model answer was cut off after 3 tries.\nFAIL: the look is refused"}
        with tempfile.TemporaryDirectory() as folder:
            reviews = Path(folder) / "private/reviews/responsive-html"

            def look(answers, writes=False):
                desk.write(reviews / "visual-check-1.review.json", "an earlier page's")
                left = list(answers)

                def call(*_, **__):
                    self.assertEqual(list(reviews.glob("visual-check-*")), [], "the review of an earlier page is gone first")
                    if writes:
                        desk.write(reviews / "visual-check-1.review.json", "this page's")
                    return left.pop(0)

                adapter = rig.Skill71Adapter(rig.ScriptedSkill71Host(folder), None)
                with mock.patch.object(adapter_module.skill71, "call", call), mock.patch.object(adapter_module.skill71, "script", lambda *_: "s"):
                    return adapter._reviewer_stopped(adapter._look(folder, rig.CLIENT, rig.RUN, Path(folder))), len(left)

            passed = {"exit_code": 0, "output": "REVIEWER round 1: exit 0 (session r1)\nPASS"}
            self.assertEqual(look([stopped, passed]), ("The model answer was cut off after 3 tries.", 1))
            self.assertEqual(look([stopped, passed], writes=True)[1], 1, "a score that was given stands")
            self.assertEqual(look([passed, passed]), ("", 1))
            second = {"exit_code": 0, "output": "REVIEWER round 3: exit 1 (session r3)\nno model here can see pictures\nPACKET: p\n"
                                                "REVIEWER round 3: exit 0 (session r3-second)\nPASS"}
            self.assertEqual(look([second, passed]), ("", 1), "the second reviewer finished")
            silent = {"exit_code": 1, "output": "REVIEWER round 1: exit 0 (session r1)\nPASS\nREVIEWER round 2: exit None (session r2)\nFAIL: the look is no sight"}
            self.assertEqual(look([silent, passed]), ("it gave no reason", 1))

    def test_the_words_set_aside_come_back_once(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            adapter = rig.Skill71Adapter(rig.ScriptedSkill71Host(folder), None)
            adapter.host.writes_pages = True
            words, kept = run / "copy/public-copy.md", run / adapter_module.KEPT_WORDS
            desk.write(words, "Version A.")
            with adapter._words_of(rig.CLIENT, rig.RUN, run, {}):
                desk.write(words, "Version B.")
                stored = {path.relative_to(kept): path.read_bytes() for path in kept.rglob("*") if path.is_file()}
            self.assertEqual(words.read_text(), "Version A.")

            def next_job():
                for name, raw in stored.items():  # the company's store still has the folder
                    (kept / name).parent.mkdir(parents=True, exist_ok=True)
                    (kept / name).write_bytes(raw)
                adapter._put_words_back(run)
                self.assertFalse(kept.exists())
                return words.read_text()

            desk.write(words, "A new page.")
            self.assertEqual(next_job(), "A new page.", "words that are back are never laid over newer ones")
            (run / f"{adapter_module.KEPT_WORDS}-ended").unlink()
            self.assertEqual(next_job(), "Version A.", "after a crash they come back")

    def test_the_reason_a_page_is_not_offered_is_a_whole_sentence(self):
        report = {"failing_lines": [{"line": one, "reason": "x" * 200} for one in ("pictures", "polish", "pictures", "doubts_answered")]}
        said = rig.Skill71Adapter._why_not_offered(SKILL_71, report, {"status": "blocked", "round": 3, "automatic_fails": []})
        self.assertEqual(said, "The page is not offered, because the look still marks down: Pictures; Polish; Doubts are answered at the buttons. "
                               "What it saw is kept with the page.")
        said = rig.Skill71Adapter._why_not_offered(SKILL_71, report, {"status": "refused", "round": 1, "automatic_fails": []})
        self.assertEqual(said, "The page is not offered: a reader's report could not be used. That says nothing against the page. "
                               "Ask for the page again: it is looked at anew.")
        self.assertEqual(adapter_module.skill71.line_text(said), said, "it is never cut")
        every = {"failing_lines": [{"line": one["id"]} for one in desk.read(SKILL_71 / "references/visual-standard.json")["lines"]]}
        said = rig.Skill71Adapter._why_not_offered(SKILL_71, every, {"status": "blocked", "round": 3, "automatic_fails": []})
        self.assertEqual(adapter_module.skill71.line_text(said), said, "it is never cut")
        self.assertEqual(adapter_module.skill71.line_text("One whole sentence that says most of it, " + "and more, " * 14 + "ends here. " + "word " * 60)[-10:], "ends here.")
        self.assertRegex(adapter_module.skill71.line_text("word " * 90), r"word\.\.\.$")

    def test_a_refused_look_names_the_recorded_reason_and_a_retry_only_when_one_is_recorded(self):
        reason = ("visual-check-1: first_impression: its reason names no place on the page "
                  "('section 4', 'part 2' or one of standard.places)")
        final = {"status": "refused", "round": 1, "automatic_fails": []}
        said = rig.Skill71Adapter._why_not_offered(SKILL_71, {"reasons": [reason], "failing_lines": []}, final)
        self.assertIn(reason, said)
        self.assertNotIn("once more", said)
        self.assertTrue(said.endswith("Ask for the page again: it is looked at anew."))
        self.assertLessEqual(len(said), 300)
        again = rig.Skill71Adapter._why_not_offered(
            SKILL_71, {"reasons": [reason], "failing_lines": [], "notes_to_write_again": {"visual-check-1": {"first_impression": reason}}}, final)
        self.assertIn("once more", again)
        self.assertIn("its reason names no place", again)
        self.assertLessEqual(len(again), 300)
        many = {"reasons": [f"visual-check-1: line {n}: its reason names no place on the page ('section 4', 'part 2')" for n in range(30)]}
        lots = rig.Skill71Adapter._why_not_offered(SKILL_71, many, final)
        self.assertIn("more", lots)
        self.assertLessEqual(len(lots), 300)
        self.assertEqual(adapter_module.skill71.line_text(lots), lots)
        safe = rig.Skill71Adapter._why_not_offered(SKILL_71, {"reasons": ["visual-check-1: /home/client/runs/private/visual-check-1.json is not there"]}, final)
        self.assertNotIn("/home/client", safe)
        self.assertIn("is not there", safe)

    def test_a_reviewer_that_stopped_is_told_as_it_is_and_which_look_is_missing(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            host = rig.ScriptedSkill71Host(folder)
            run = Path(host.run_folder(rig.CLIENT, rig.RUN))
            adapter = rig.Skill71Adapter(host, None)

            def look(answer, reasons):
                for number in (1, 2, 3):
                    (run / f"private/visual-check/responsive-html/round-{number}.json").unlink(missing_ok=True)
                desk.write(run / "private/visual-check/responsive-html/round-1.json", {"status": "refused", "reasons": reasons})
                with mock.patch.object(adapter_module.skill71, "call", lambda *_, **__: answer):
                    return adapter._look_and_repair({"command_id": "c-1"}, str(Path(folder) / "skill71"), rig.CLIENT, rig.RUN, run, None, True)

            missing = ["visual-check-2 is missing: the page is looked at twice"]
            after_score = {"exit_code": 1, "output": "REVIEWER round 1: exit 1 (session r1)\nFAIL: refused\n"
                                                     "- visual-check-2 is missing: the page is looked at twice"}
            said = look(after_score, missing)
            self.assertEqual(said, "The page is written and laid out, but its reviewer stopped: it gave no reason. "
                                   "The look recorded: visual-check-2 is missing: the page is looked at twice.")
            stopped_once = {"exit_code": 1, "output": "REVIEWER round 1: exit 1 (session r1)\n"
                                                      "The model answer was cut off after 3 tries.\nFAIL: refused"}
            said = look(stopped_once, missing)
            self.assertIn("The model answer was cut off after 3 tries.", said)
            self.assertIn("visual-check-2 is missing", said)
            self.assertNotIn("stopped twice", said)
            self.assertNotIn("gave a score", said)
            both = ["visual-check-1 is missing: the page is looked at twice", "visual-check-2 is missing: the page is looked at twice"]
            two = {"exit_code": 1, "output": "REVIEWER round 1: exit 1 (session r1)\nFAIL: refused\n"
                                             "REVIEWER round 1: exit 1 (session r1-second)\nFAIL: refused"}
            said = look(two, both)
            self.assertIn("visual-check-1 is missing", said)
            self.assertIn("visual-check-2 is missing", said)
            self.assertNotIn("stopped twice", said)
            self.assertLessEqual(len(said), 300)

    def test_words_quoted_with_a_plain_space_are_found_where_the_last_two_stay_together(self):
        from ufa.releases.history import markup

        html = "<html><body><section><h1>Your own work\u00a0begins.</h1></section></body></html>"
        plan = markup.find_changes(html, "own work begins.", "own work starts.")
        self.assertTrue(plan["ok"], plan)
        self.assertIn("<h1>Your own work starts.</h1>", markup.apply_changes(html, plan["changes"]))
        raw = markup.reworded("copy/public-copy.md", b"Your own work begins.\n", "Your own work\u00a0begins.", "New words.", still_shown=False)
        self.assertEqual(raw, b"New words.\n")
        kept = markup.reworded("copy/copy-manifest.json", json.dumps({"a": ["Your own work\u00a0begins."]}).encode(), "Your own work\u00a0begins.", "New words.", still_shown=False)
        self.assertEqual(json.loads(kept), {"a": ["New words."]})

    def test_a_test_checkout_address_does_not_pass_as_a_finished_page(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            desk.write(run / "writing/facts.json", {"run_id": "run-1", "page_kind": "sales", "form": "standard", "answers": {
                "offer_name": "The Class", "price": "$97", "checkout_price": "$97", "checkout_url": "https://www.example.com/",
                "logo_colors": "#1B2A4A, #FAFAFA"}})
            with self.assertRaisesRegex(desk.Stop, "test address"):
                desk.Desk(SKILL_71, folder).answers()

    def test_a_button_with_a_test_or_empty_address_stops_the_page_as_finished(self):
        page = '<section data-section="1"><a class="sl-cta" href="%s">Join</a></section>'
        for href in ("https://www.example.com/", "", "#"):
            with self.subTest(href=href):
                problems = promise.check(page % href, {"form_id": None}, None, None, None)
                self.assertTrue(any(p.startswith("CTA:") and "test or empty address" in p for p in problems), problems)
        real = promise.check(page % "https://link.convertandflow.com/preview/abc", {"form_id": None}, None, None, None)
        self.assertFalse(any("test or empty address" in p for p in real), real)


if __name__ == "__main__":
    unittest.main()
