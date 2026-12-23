#!/usr/bin/env python3
"""scripts/web_images.py: the small, fast copies of a page's approved pictures.

Every picture is drawn here (TEST-ONLY, no person, no client); no network, no browser.
"""
import contextlib
import hashlib
import io
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import circle_image  # noqa: E402
import validate_image_manifest  # noqa: E402
import web_images  # noqa: E402

MARKS = ((255, 0, 0), (0, 160, 0), (0, 0, 255), (0, 0, 0))
MARK = 40


def texture(width, height, cell):
    """Smooth colored noise; the smaller the cell, the heavier the file."""
    small = (width // cell + 1, height // cell + 1)
    noise = Image.frombytes("RGB", small, random.Random(7).randbytes(small[0] * small[1] * 3))
    return noise.resize((width, height), Image.BICUBIC)


def photo(width=900, height=600):
    return texture(width, height, 60)


def marked(size, zone):
    """A light picture with a colored square in each corner of the subject zone, just inside it."""
    picture = Image.new("RGB", size, (225, 225, 225))
    x0, y0, x1, y1 = (round(v * size[i % 2] / 100) for i, v in enumerate(zone))
    corners = ((x0, y0), (x1 - MARK, y0), (x0, y1 - MARK), (x1 - MARK, y1 - MARK))
    for color, corner in zip(MARKS, corners):
        picture.paste(color, (*corner, corner[0] + MARK, corner[1] + MARK))
    return picture


def marks_in(picture, scale):
    """How much of each corner square is in the picture, 1.0 being all of it."""
    data = picture.convert("RGB").tobytes()
    pixels = list(zip(data[0::3], data[1::3], data[2::3]))
    return [sum(all(abs(a - b) < 70 for a, b in zip(p, color)) for p in pixels) / (MARK * scale) ** 2
            for color in MARKS]


class RunFolder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.run_dir = Path(temp.name).resolve() / "run"
        self.pictures = self.run_dir / "image-generation-qc"
        self.map_path = self.run_dir / "image-map-upload" / "image-map.json"
        for folder in (self.pictures, self.map_path.parent, self.run_dir / "desktop-wireframe"):
            folder.mkdir(parents=True)
        self.write("intake.json", {"client": "TEST-ONLY", "design_system": 2})
        self.images = []

    def write(self, rel, data):
        (self.run_dir / rel).write_text(json.dumps(data), encoding="utf-8")

    def add(self, picture, **extra):
        """One approved picture and its image-map entry, as the map stage writes it."""
        n = len(self.images) + 1
        path = self.pictures / f"Image-{n:02d}.png"
        picture.save(path)
        entry = {"id": f"IMG-{n:03d}", "job": "TEST-ONLY", "filename": path.name, "status": "ready",
                 "prompt_file": f"IMG-{n:03d}.txt", "alt_text": "TEST-ONLY", "crop_focal": None,
                 "intended_ratio": "1:1" if extra.get("shape") == "circle" else "3:2",
                 "asset_path": f"../image-generation-qc/{path.name}", "qc_status": "passed",
                 "width": picture.width, "height": picture.height, **extra}
        self.images.append(entry)
        return path

    def step(self):
        """(exit code, printed text) of the step on the map as it stands in self.images"""
        self.write("image-map-upload/image-map.json", {"images": self.images})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = web_images.main([str(self.run_dir)])
        return code, out.getvalue()

    def copies(self, code_and_text=None):
        """The derivatives of every entry, after a step that passed"""
        code, text = code_and_text or self.step()
        self.assertEqual(code, 0, text)
        self.images = json.loads(self.map_path.read_text(encoding="utf-8"))["images"]
        return [entry["derivatives"] for entry in self.images]

    def refused(self, *words):
        """The step fails, says every word, and leaves the run as it was"""
        self.write("image-map-upload/image-map.json", {"images": self.images})
        before = self.snapshot()
        code, text = self.step()
        self.assertEqual(code, 1, text)
        for word in words:
            self.assertIn(word, text)
        self.assertEqual(self.snapshot(), before)
        return text

    def snapshot(self):
        return {p.relative_to(self.run_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.run_dir.rglob("*") if p.is_file()}

    def open(self, copy):
        with Image.open(self.run_dir / copy["file"]) as im:
            im.load()
            return im


class ApprovedPictureTest(RunFolder):
    def test_a1_the_approved_files_are_the_same_before_and_after(self):
        self.add(photo())
        self.add(circle_image.make_circle(photo()), shape="circle")
        self.write("image-map-upload/image-map.json", {"images": self.images})
        before = self.snapshot()
        lists = self.copies()
        after = self.snapshot()
        new = {c["file"] for copies in lists for c in copies}
        self.assertEqual(len(new), 8)
        self.assertEqual(set(after) - set(before), new)
        self.assertEqual([k for k in before if after[k] != before[k]], ["image-map-upload/image-map.json"])
        for copies, name in zip(lists, ("Image-01.png", "Image-02.png")):
            self.assertEqual({c["made_from"] for c in copies}, {before[f"image-generation-qc/{name}"]})

    def test_a1_an_approved_file_that_changes_during_the_step_is_a_failure(self):
        path = self.add(photo())
        encode = web_images.encode

        def meddle(*args):
            path.write_bytes(b"changed")
            return encode(*args)
        with mock.patch.object(web_images, "encode", meddle):
            code, text = self.step()
        self.assertEqual(code, 1, text)
        self.assertIn("Image-01.png", text)
        self.assertNotIn("derivatives", self.map_path.read_text(encoding="utf-8"))

    def test_a_file_that_is_not_the_approved_one_is_refused(self):
        self.add(photo(), sha256="0" * 64)
        self.refused("IMG-001", "not the approved file")

    def test_only_a_picture_that_passed_its_qc_gets_copies(self):
        self.add(photo())
        self.add(photo(), qc_status="failed")
        self.refused("IMG-002", "not approved")

    def test_a_picture_that_is_missing_or_outside_the_run_is_refused(self):
        self.add(photo()).unlink()
        self.refused("IMG-001", "no picture on disk")
        photo().save(self.run_dir.parent / "Image-01.png")
        self.images[0]["asset_path"] = str(self.run_dir.parent / "Image-01.png")
        self.refused("IMG-001", "outside the run folder")

    def test_two_pictures_with_one_filename_are_refused(self):
        self.add(photo())
        self.add(photo(), filename="Image-01.png")
        self.refused("IMG-002", "shares its filename")

    def test_the_generated_picture_count_and_the_map_check_still_hold(self):
        self.add(photo())
        self.add(circle_image.make_circle(photo()), shape="circle")
        self.copies()
        # the stage contract counts image-generation-qc/Image-*.png; a round copy is a PNG too
        self.assertEqual(len(list(self.pictures.glob("Image-*.png"))), 2)
        self.assertEqual(validate_image_manifest.validate(
            {"images": self.images}, base_dir=self.map_path.parent, measure=True), [])


class WeightTest(RunFolder):
    HEAVY = (1200, 675, 4)  # 250 to 300 KB at the best quality

    def test_a2_every_copy_is_within_its_limit_and_a_hero_may_weigh_more(self):
        self.add(texture(*self.HEAVY), section_name="Opening claim")
        self.add(texture(*self.HEAVY), section_name="First benefit")
        hero, other = self.copies()
        for copies, limit in ((hero, 250_000), (other, 160_000)):
            for c in copies:
                self.assertLessEqual((self.run_dir / c["file"]).stat().st_size, limit, c)
        self.assertGreater(max(c["bytes"] for c in hero), 160_000)
        self.assertEqual({c["width"] for c in hero if c["device"] == "desktop"}, {1200})
        # the lighter limit is met by a narrower copy, and the list says how wide it really is
        self.assertLess(max(c["width"] for c in other), 1200)
        self.assertGreaterEqual(min(c["width"] for c in other if c["device"] == "desktop"), 600)

    def test_a2_the_hero_is_known_from_the_wireframe_plan_too(self):
        self.add(texture(*self.HEAVY))
        self.write("desktop-wireframe/section-plan.json",
                   [{"section_id": "1", "section_name": "TEST-ONLY", "image_slot_ids": ["IMG-001"]}])
        self.assertGreater(max(c["bytes"] for c in self.copies()[0]), 160_000)

    def test_a2_a_copy_that_cannot_be_made_light_enough_fails_by_name_and_size(self):
        self.add(photo())
        self.add(texture(1600, 1600, 1))
        text = self.refused("IMG-002", "over the 160.0 KB limit", "delivery_px.desktop")
        self.assertRegex(text, r"IMG-002: its desktop copy is still \d{3,}\.\d KB as WEBP at \d+x\d+")
        self.assertNotIn("IMG-001", text)


class SizeTest(RunFolder):
    def test_every_copy_is_listed_as_it_is(self):
        self.add(photo(), delivery_px={"desktop": [600, 400], "mobile": [300, 200]})
        self.add(circle_image.make_circle(photo()), shape="circle")
        for copies in self.copies():
            self.assertEqual([c["device"] for c in copies], ["desktop", "desktop", "mobile", "mobile"])
            for c in copies:
                im = self.open(c)
                data = (self.run_dir / c["file"]).read_bytes()
                self.assertEqual((c["width"], c["height"]), im.size)
                self.assertEqual(c["format"], im.format.lower())
                self.assertEqual((c["bytes"], c["sha256"]), (len(data), hashlib.sha256(data).hexdigest()))
        self.assertEqual({(c["device"], c["width"], c["height"]) for c in self.images[0]["derivatives"]},
                         {("desktop", 600, 400), ("mobile", 300, 200)})

    def test_without_a_delivery_size_a_picture_is_never_enlarged(self):
        self.add(photo(700, 500))
        self.add(photo(2000, 1000))
        small, large = self.copies()
        self.assertEqual({(c["width"], c["height"]) for c in small}, {(700, 500)})
        self.assertEqual({(c["device"], c["width"], c["height"]) for c in large},
                         {("desktop", 1600, 800), ("mobile", 780, 390)})

    def test_a_delivery_size_that_cannot_be_read_is_refused(self):
        self.add(photo(), delivery_px={"mobile": 780})
        self.refused("IMG-001", "delivery_px.mobile")

    def test_a_sideways_phone_photo_comes_out_upright(self):
        path = self.add(photo())
        exif = Image.Exif()
        exif[0x0112] = 6
        photo(600, 900).save(path, format="JPEG", exif=exif)
        for c in self.copies()[0]:
            self.assertGreater(c["width"], c["height"])


class PhoneCropTest(RunFolder):
    def test_a3_the_phone_copy_shows_the_whole_subject(self):
        size, phone = (1600, 900), [390, 520]
        cases = {
            "right, as the hero prompt asks": ((62, 5, 98, 95), None),
            "left edge, focal point far away": ((0, 0, 30, 100), "1.0,0.5"),
            "focal point given in words": ((60, 30, 90, 80), "face"),
            "wider than a phone picture": ((5, 20, 95, 80), "0.5,0.5"),
        }
        for zone, focal in cases.values():
            self.add(marked(size, zone), subject_zone=list(zone), crop_focal=focal,
                     delivery_px={"desktop": [800, 450], "mobile": phone})
        for name, copies in zip(cases, self.copies()):
            for c in copies[2:]:
                with self.subTest(name, format=c["format"]):
                    self.assertEqual(c["device"], "mobile")
                    # every one of these cuts is as tall as the picture
                    for share in marks_in(self.open(c), c["height"] / size[1]):
                        self.assertGreater(share, 0.8)
                    if name == "wider than a phone picture":
                        self.assertGreater(c["width"] / c["height"], 1.59)
                    else:  # and it is a cut, not the whole picture made smaller
                        self.assertEqual([c["width"], c["height"]], phone)

    def test_a3_no_box_ever_leaves_a_part_of_the_subject_out(self):
        rng = random.Random(11)
        for _ in range(5000):
            size = rng.randint(50, 3000), rng.randint(50, 3000)
            x0, x1 = sorted(rng.sample(range(0, 1001), 2))
            y0, y1 = sorted(rng.sample(range(0, 1001), 2))
            zone = x0 / 10, y0 / 10, x1 / 10, y1 / 10
            focal = rng.choice([None, (rng.random(), rng.random())])
            shape = rng.randint(1, 2000), rng.randint(1, 2000)
            left, top, right, bottom = web_images.cut(size, zone, focal, shape)
            case = size, zone, focal, shape, (left, top, right, bottom)
            self.assertTrue(0 <= left < right <= size[0] and 0 <= top < bottom <= size[1], case)
            self.assertLessEqual(left, zone[0] * size[0] / 100 + 1e-6, case)
            self.assertLessEqual(top, zone[1] * size[1] / 100 + 1e-6, case)
            self.assertGreaterEqual(right, zone[2] * size[0] / 100 - 1e-6, case)
            self.assertGreaterEqual(bottom, zone[3] * size[1] / 100 - 1e-6, case)

    def test_a3_the_zone_the_wireframe_recorded_is_used(self):
        zone = [62, 5, 98, 95]
        self.add(marked((1600, 900), zone))
        self.write("desktop-wireframe/section-plan.json",
                   [{"section_id": "2", "image_slot_ids": ["IMG-001"],
                     "slot_labels": {"IMG-001": {"subject_zone": zone}}}])
        phone = self.copies()[0][3]
        self.assertEqual((phone["width"], phone["height"]), (720, 900))  # 4:5, no delivery_px
        self.assertGreater(min(marks_in(self.open(phone), 1)), 0.8)

    def test_a_picture_with_no_subject_zone_is_not_cut(self):
        self.add(photo(), delivery_px={"desktop": [600, 400], "mobile": [300, 400]})
        phone = self.copies()[0][3]
        self.assertEqual((phone["width"], phone["height"]), (300, 200))

    def test_a_zone_that_cannot_be_trusted_is_refused(self):
        for zone in ([0.62, 0.05, 0.98, 0.95], [62, 5, 98], [98, 5, 62, 95], [62, 5, 120, 95], "face"):
            with self.subTest(zone=zone):
                self.images = []
                self.add(photo(), subject_zone=zone)
                self.refused("IMG-001", "subject_zone")


class FormatTest(RunFolder):
    def test_a4_without_webp_the_step_says_so_and_lists_only_what_it_wrote(self):
        self.add(photo())
        self.add(circle_image.make_circle(photo()), shape="circle")
        Image.init()
        with mock.patch.dict(Image.SAVE):
            del Image.SAVE["WEBP"]
            code, text = self.step()
        self.assertIn("cannot write WebP", text)
        self.assertNotIn(" webp ", text)
        lists = self.copies((code, text))
        self.assertEqual([[c["format"] for c in copies] for copies in lists], [["jpeg"] * 2, ["png"] * 2])
        for c in lists[0] + lists[1]:
            self.assertEqual(self.open(c).format.lower(), c["format"])
        self.assertEqual(list(self.run_dir.rglob("*.webp")), [])

    def test_a4_with_webp_both_formats_are_made(self):
        self.add(photo())
        code, text = self.step()
        self.assertNotIn("cannot write WebP", text)
        self.assertEqual([c["format"] for c in self.copies((code, text))[0]], ["webp", "jpeg"] * 2)

    def test_a5_every_copy_of_a_round_picture_keeps_clear_corners(self):
        ring = {"style": "full", "color": "#123456"}
        self.add(circle_image.make_circle(texture(700, 700, 8), ring=ring), shape="circle",
                 subject_zone=[30, 10, 70, 60], delivery_px={"desktop": [800, 800], "mobile": [480, 600]})
        copies = self.copies()[0]
        self.assertEqual([c["format"] for c in copies], ["webp", "png"] * 2)
        for c in copies:
            stats = circle_image.alpha_stats(self.run_dir / c["file"])
            self.assertEqual(set(stats["corner_max_alpha"].values()), {0}, c)
            self.assertEqual(stats["center_min_alpha"], 255, c)
            self.assertEqual(c["width"], c["height"])  # never cut, whatever shape was asked for
            self.assertAlmostEqual(stats["transparent_share"], 0.21, delta=0.02)

    def test_a5_a_copy_that_lost_its_clear_corners_is_refused(self):
        self.add(circle_image.make_circle(photo()), shape="circle")
        encode = web_images.encode
        with mock.patch.object(web_images, "encode",
                               lambda im, *rest: encode(im.convert("RGB").convert("RGBA"), *rest)):
            self.refused("IMG-001", "clear corners")

    def test_a_round_slot_whose_picture_is_a_plain_square_is_refused(self):
        self.add(photo(600, 600), shape="circle")
        self.refused("IMG-001", "not round")

    def test_a_cut_out_picture_keeps_its_clear_parts(self):
        cut_out = photo().convert("RGBA")
        cut_out.paste((0, 0, 0, 0), (0, 0, 300, 600))
        self.add(cut_out)
        for c in self.copies()[0]:
            self.assertEqual(self.open(c).convert("RGBA").getpixel((5, 5))[3], 0, c)


class SwitchAndRepeatTest(RunFolder):
    def test_a_design_system_1_run_is_not_touched(self):
        self.add(photo())
        self.write("image-map-upload/image-map.json", {"images": self.images})
        for value in (None, 1, "1"):
            self.write("intake.json", {} if value is None else {"design_system": value})
            before = self.snapshot()
            code, text = self.step()
            self.assertEqual(code, 0)
            self.assertIn("not applicable", text)
            self.assertEqual(self.snapshot(), before)

    def test_a_second_run_changes_nothing_and_keeps_the_media_address_of_an_unchanged_copy(self):
        path = self.add(photo())
        for n, c in enumerate(self.copies()[0]):
            c["ghl_media_url"] = f"https://media.example.com/{n}"
        first = json.dumps(self.images)
        self.copies()
        self.assertEqual(json.dumps(self.images), first)
        photo(901, 600).save(path)  # a new approved picture: the old addresses would show the old one
        for c in self.copies()[0]:
            self.assertNotIn("ghl_media_url", c)

    def test_the_command_line(self):
        def command(*args):
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "web_images.py"), *args],
                                  text=True, capture_output=True)
        self.add(photo())
        self.write("image-map-upload/image-map.json", {"images": self.images})
        done = command(str(self.run_dir))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("PASS: 4 web copies of 1 approved pictures", done.stdout)
        self.map_path.unlink()
        self.assertEqual(command(str(self.run_dir)).returncode, 1)
        self.assertEqual(command(str(self.run_dir / "nowhere")).returncode, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
