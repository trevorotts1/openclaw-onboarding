"""PAGEWRITER: what a page asks its owner is what Skill 71 asks, and its desk hands Skill 71 what its own checks can read."""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ENGINE), str(ENGINE / "tests/F22")]

import rig  # noqa: E402
from ufa.adapters.skill71 import desk, writing  # noqa: E402

SHARED, SKILL_71 = ENGINE.parent / "shared-utils", ENGINE.parent / "71-blackceo-signature-page"


def offer(state="confirmed", **said):
    return {"facts": [{"name": name, "value": value, "state": state} for name, value in said.items()]}


class Writing(unittest.TestCase):
    def test_the_questions_are_skill_71s_own(self):
        bank = {one["id"] for one in json.loads((SHARED / "client_intake/question-bank.json").read_text())["questions"]}
        self.assertEqual({name for name, _ in writing.QUESTIONS + writing.SALES_QUESTIONS + writing.OPTIONAL_QUESTIONS} - bank,
                         {"checkout_url", "checkout_price", "logo_colors", "logo_picture"})

    def test_the_most_pictures_are_the_layouts_own(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "writing").mkdir()
            (Path(folder) / "writing/facts.json").write_text("{}")
            desk.Desk(SKILL_71, folder)  # puts Skill 71's modules where they can be loaded
            import assemble
        shown = {}
        for form in writing.PICTURES:
            counts = []
            for layout in assemble.recipes.load()["layouts"]:
                count = 0
                for row in layout["forms"][form]:
                    slots = assemble.GROUPS[assemble.GROUP_OF[row["block"]]].BLOCKS[row["block"]]["pictures"]
                    count += sum(3 if rule.get("per_entry") else 1 for rule in slots.values()
                                 if rule["treatment"] != "band-light-field" and (rule["required"] or rule["treatment"] == row.get("treatment")))
                counts.append(count)
            shown[form] = max(counts)
        self.assertEqual(shown, writing.PICTURES)

    def test_only_what_the_owner_confirmed_answers_a_question(self):
        names = lambda known, kind, form="standard": [one["name"] for one in writing.missing(known, kind, form) if not one.keys() & {"optional", "only_when"}]  # noqa: E731
        needed = [name for name, _ in writing.QUESTIONS]
        self.assertEqual(names(writing.answers(None), "sales"), [*needed, "price", "checkout_url", "checkout_price", "page_pictures"])
        self.assertEqual(writing.answers(offer("found", offer_name="Class")), {})
        self.assertEqual(writing.answers(offer(audience_profile="Parents")), {"audience": "Parents"})
        colours = {"facts": [{"name": "brand_colour", "value": one, "state": "confirmed"} for one in ("#112233", "#FFFFFF")]}
        self.assertEqual(writing.answers(colours), {"brand_colors": "#112233, #FFFFFF", "logo_colors": "#112233, #FFFFFF"})
        self.assertEqual(writing.answers(offer(brand_colors="navy", logo_colors="orange"))["logo_colors"], "orange")
        said = {name: "said" for name in [*needed, "page_pictures"]}
        self.assertEqual(writing.missing(said, "opt_in", "long-form"), [])
        self.assertEqual(writing.missing(said, None, "standard"), [], "a page that sells asks its own three once its kind is known")
        self.assertEqual(names(said, "sales"), ["price", "checkout_url", "checkout_price"])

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

    def test_the_logo_colours_are_the_clients_or_asked_for(self):
        with tempfile.TemporaryDirectory() as folder:
            told = Path(folder) / "writing/facts.json"
            desk.write(told, {"answers": {"logo_colors": "navy blue, #E4572E and #FAFAFA"}})
            given = desk.Desk(SKILL_71, folder).logo_colours()
            self.assertEqual(given, {"black": "#1B2A4A", "white": "#FAFAFA"})
            desk.write(told, {"answers": {"logo_colors": "the usual"}})
            with self.assertRaisesRegex(desk.Stop, "I need the colors of your logo"):
                desk.Desk(SKILL_71, folder).logo_colours()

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

    def test_the_first_button_is_the_main_one(self):
        with tempfile.TemporaryDirectory() as folder:
            held = Path(folder) / "copy/copy-manifest.json"
            desk.write(held, {"ctas": [{"label": "Join"}, {"label": "Join now", "primary": True}]})
            desk.Desk.primary(Path(folder))
            self.assertEqual(desk.read(held)["ctas"], [{"label": "Join", "primary": True}, {"label": "Join now"}])


if __name__ == "__main__":
    unittest.main()
