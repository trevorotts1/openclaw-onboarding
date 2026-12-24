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
        self.assertEqual(writing.answers(offer(brand_colors="navy", logo_colors="orange")), {"brand_colors": "navy", "logo_colors": "orange"})
        self.assertEqual(writing.answers(offer(logo_colors="orange, navy")), {"brand_colors": "orange, navy", "logo_colors": "orange, navy"})
        said = {**{name: "said" for name in [*needed, "page_pictures"]}, "deliverables": "a class; a workbook; a recipe card, a call\n- a certificate"}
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
            desk.write(run / "writing/facts.json", {"run_id": "run-1", "page_kind": "opt_in", "answers": writing.answers(facts)})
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
                    "page_pictures": "\n".join(f"{address} Bread" for address in list(served)[:4]), "business_name": "Walk Bakery"}})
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
            desk.write(Path(folder) / "writing/facts.json", {"run_id": "run-1", "answers": {"offer_name": "The Class", "business_name": "Walk Bakery"}})
            at_work = desk.Desk(SKILL_71, folder)
            import assemble
            intake = {"copy_version": "long-form", "page_kind": "opt_in", "traffic_temperature": "warm"}
            with mock.patch.multiple(at_work, brand=mock.DEFAULT, layout=lambda: (assemble, intake, {"id": "one"}, []), pictures=lambda: []), \
                    mock.patch.object(assemble.cp, "main_action", return_value={"target": "form-1", "label": "Join"}):
                try:
                    at_work.brief()
                except (KeyError, OSError):
                    pass  # the other guides need a whole run; the copy's is written first
            guide = (Path(folder) / "writing/copy.md").read_text(encoding="utf-8")
        self.assertIn("an item's title and its text are two paragraphs", guide)
        self.assertIn("What the owner did not give is left out, and no line says so", guide)

    def test_the_first_button_is_the_main_one(self):
        with tempfile.TemporaryDirectory() as folder:
            held = Path(folder) / "copy/copy-manifest.json"
            desk.write(held, {"ctas": [{"label": "Join"}, {"label": "Join now", "primary": True}]})
            desk.Desk.primary(Path(folder))
            self.assertEqual(desk.read(held)["ctas"], [{"label": "Join", "primary": True}, {"label": "Join now"}])


if __name__ == "__main__":
    unittest.main()
