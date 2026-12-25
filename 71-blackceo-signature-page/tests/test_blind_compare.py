#!/usr/bin/env python3
"""D19: the blind comparison kit (scripts/blind_compare.py) and its three frozen briefs.

No browser is opened, no model is called, no picture is made or bought and nothing goes online: the
pages are pictured by a stand-in that draws flat pictures, the measured checks answer from a stand-in,
and the sight test and the review receipts are the real ones. The briefs are the fictional teaching
cases of the copy guides, marked TEST-ONLY.
"""
import base64
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from PIL import Image, PngImagePlugin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import blind_compare as bc  # noqa: E402
import launch_context  # noqa: E402
import render_page  # noqa: E402
import validate_design  # noqa: E402
import validate_page  # noqa: E402
import validate_public_copy  # noqa: E402
import visual_check  # noqa: E402
import write_review  # noqa: E402

BRIEFS = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in bc.BRIEFS.glob("*/brief.json")}
LETTERS = json.loads(visual_check.LETTERS.read_text(encoding="utf-8"))
LINES = [x["id"] for x in json.loads(visual_check.STANDARD.read_text(encoding="utf-8"))["lines"]
         if x["id"] != "ad_match"]
REASON = "In section 4 the heading and its picture line up and every word is easy to read."
CLAIM, NOT_PROVEN = "drastically better", "not yet proven"
COLOUR = {"old": (150, 40, 40), "new": (20, 90, 60)}
PREPARER, REVIEWER = "sess-preparer", "sess-reviewer"
MEDIA = "https://media.example.test/fixture/"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def build_run(run, name, version):
    """A finished TEST-ONLY run of one frozen brief: its inputs, twelve small pictures and a page."""
    folder, brief = bc.BRIEFS / name, BRIEFS[name]
    shutil.copytree(folder / "copy", run / "copy")
    write(run / "private" / "brand.json", (folder / "brand.json").read_text(encoding="utf-8"))
    intake = {**brief["intake"], "design_system": 2}
    if version == "old":  # design system 1 records less
        del intake["design_system"], intake["traffic_temperature"]
    write(run / "intake.json", intake)
    write(run / "private" / "receipts" / "responsive-html.json", {"author_session": f"sess-page-{version}"})
    entries, shown = [], []
    for n, entry in enumerate(brief["pictures"]):
        file = run / "image-generation-qc" / f"{entry['id']}.png"
        file.parent.mkdir(exist_ok=True)
        Image.new("RGB", (8, 6), (n * 20, len(name), 90)).save(file)
        entries.append({"id": entry["id"], "asset_file": f"image-generation-qc/{entry['id']}.png",
                        "ghl_media_url": f"{MEDIA}{entry['id']}.png", "sha256": write_review.sha256_file(file),
                        "alt_text": entry["shows"]})
        shown.append(f'<img data-image-slot="{entry["id"]}" src="{MEDIA}{entry["id"]}.png" alt="">')
    write(run / "image-map-upload" / "image-map.json", entries)
    words = "".join(f"<p>{line}</p>" for line in
                    validate_page.copy_candidates((run / "copy" / "public-copy.md").read_text(encoding="utf-8")))
    popup = '<div class="sl-popup-overlay" hidden><form></form></div>' if brief["intake"]["page_kind"] == "opt_in" else ""
    write(run / "responsive-html" / "index.html",
          f'<!doctype html><html lang="en"><head><title>TEST-ONLY</title></head><body data-made="{version}">'
          f'<img src="brand/wordmark.png" alt="">{words}{"".join(shown)}{popup}</body></html>')


def fake_render(argv):
    """render_page.main without a browser: a flat picture of the page's own colour, carrying every
    kind of label a picture file can hold."""
    page, out, width = Path(argv[0]).read_text(encoding="utf-8"), Path(argv[2]), int(argv[4])
    version = "new" if 'data-made="new"' in page else "old"
    label = PngImagePlugin.PngInfo()
    label.add_text("Title", f"{version} page, design system {bc.SYSTEM[version]}")
    out.mkdir(parents=True)
    Image.new("RGB", (width, 1000), COLOUR[version]).save(out / f"{width}.png", pnginfo=label, dpi=(72, 72),
                                                          icc_profile=f"{version} profile".encode())
    return 0


class BlindCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix="d19-")).resolve()
        cls.addClassCleanup(shutil.rmtree, cls.base, True)
        for name in BRIEFS:
            for version in bc.SYSTEM:
                build_run(cls.base / "runs" / name / version, name, version)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="case-", dir=self.base))
        self.failing = {}  # {(brief, version): the line validate_page.py fails it on}
        self.unmeasured = None
        self.asked = []
        for target, name, value in ((render_page, "main", fake_render),
                                    (bc.subprocess, "run", self.fake_check),
                                    (validate_design, "check", self.fake_design)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    # -- stand-ins for the measured checks -------------------------------------------------------
    def fake_check(self, command, **_):
        script, run = Path(command[1]).name, Path(command[-1])
        self.asked.append((script, run.parent.name, run.name))
        line = self.failing.get((run.parent.name, run.name)) if script == "validate_page.py" else None
        if self.unmeasured == script:
            return subprocess.CompletedProcess(command, 2, "", "CANNOT CHECK: no browser\n")
        return subprocess.CompletedProcess(command, int(bool(line)), f"FAIL: {line}\n" if line else "PASS\n", "")

    def fake_design(self, page, brand):
        run = Path(page).parents[1]
        self.asked.append(("validate_design.py", run.parent.name, run.name))
        # The old pages always miss a measured check: that never counts against the new ones.
        return {"failures": ["type: 13px is not a step"] if run.name == "old" else [],
                "not_measured": "no browser" if self.unmeasured == "validate_design.py" else None}

    # -- the command line ------------------------------------------------------------------------
    @contextlib.contextmanager
    def session(self, name):
        with mock.patch.dict(os.environ):
            for var in (*write_review.SESSION_ENV_VARS, write_review.REVIEWER_MODEL_ENV):
                os.environ.pop(var, None)
            if name:
                os.environ["OPENCLAW_SESSION_ID"] = name
            yield

    def cli(self, *args, tool=bc, session=None):
        out = io.StringIO()
        with self.session(session), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = tool.main([str(a) for a in args])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue()

    def refused(self, *args, session=None):
        code, out = self.cli(*args, session=session)
        self.assertEqual(code, 1, out)
        self.assertTrue(out.startswith("REFUSED: "), out)
        return out

    def prepare_args(self, *extra, runs=None):
        runs = runs or self.base / "runs"
        briefs = [part for name in sorted(BRIEFS) for part in ("--brief", name, runs / name / "old", runs / name / "new")]
        return ["prepare", self.tmp / "proof", *briefs, "--builder-session", PREPARER, *extra]

    def prepare(self, *extra):
        code, self.said = self.cli(*self.prepare_args(*extra))
        self.assertEqual(code, 0, self.said)
        return self.tmp / "proof"

    def copied_runs(self):
        shutil.copytree(self.base / "runs", self.tmp / "runs")
        return self.tmp / "runs"

    def key(self):
        """The answer, read by the test around the tool."""
        return json.loads(zlib.decompress(base64.b64decode((self.tmp / "proof" / bc.KEY).read_bytes())))

    # -- voting and looking ----------------------------------------------------------------------
    def vote(self, pair, name, click, voter="Trevor"):
        return self.cli("vote", self.tmp / "proof", pair, "--name", name, "--click", click, "--voter", voter)

    def vote_all(self, lost=(), half=()):
        """Every pair for the new page, but `lost` pairs for the old one and `half` pairs split."""
        for number, pair in self.key()["pairs"].items():
            new = pair["new"]
            old = "right" if new == "left" else "left"
            code, out = self.vote(number, old if int(number) in lost else new,
                                  old if int(number) in (*lost, *half) else new)
            self.assertEqual((code, out), (0, f"RECORDED: pair {number} ({number} of 6)\n"))

    def word(self, folder):
        """The word read off the sight-test picture, dot by dot."""
        with Image.open(folder / "sight-test.png") as im:
            grey = im.convert("L")
        shapes = [["".join("1" if grey.getpixel(((2 + 6 * i + x) * 18 + 9, (2 + y) * 18 + 9)) < 128 else "0"
                           for x in range(5)) for y in range(7)] for i in range((grey.width // 18 - 3) // 6)]
        return "".join(next(k for k, v in LETTERS.items() if v == shape) for shape in shapes)

    def look(self, number, value, session=REVIEWER):
        """One page looked at twice, through the real sight test and the real receipts."""
        page = self.tmp / "proof" / "look" / f"page-{number}"
        folder = visual_check.packet_folder(page, "look-only")
        code, out = self.cli("sight-test", page, "--look-only", "--word", self.word(folder),
                             tool=visual_check, session=session)
        self.assertEqual(code, 0, out)
        for n in (1, 2):
            argv = ["write_review.py", str(page), "look-only", f"visual-check-{n}", "--artifact",
                    "private/visual-check/look-only/packet.json", "--author-session", PREPARER, "--scores",
                    json.dumps({line: {"score": value, "note": REASON} for line in LINES}), "--verdict", "pass",
                    "--performed-check", "Opened every picture in the packet, phone and desktop.",
                    "--next-current-artifact", "the look result of this page"]
            with mock.patch.object(sys, "argv", argv):
                with self.session(session), contextlib.redirect_stdout(io.StringIO()) as said:
                    self.assertEqual(write_review.main(), 0, said.getvalue())

    def look_all(self, new=9, old=7, **briefs):
        """Each page scored by its design; `briefs` holds (new, old) for one brief."""
        for number, page in self.key()["pages"].items():
            pair = briefs.get(page["brief"].replace("-", "_"), (new, old))
            self.look(number, pair[page["version"] == "old"])

    def report(self):
        return self.cli("report", self.tmp / "proof")

    def judged(self, failed):
        """The finished report; `failed` holds the numbers of the conditions that must fail."""
        code, out = self.report()
        for number, condition in enumerate(bc.CONDITIONS, 1):
            self.assertIn(f"{number}. {'FAILED' if number in failed else 'HOLDS'}: {condition}.", out)
        if failed:
            self.assertEqual(code, 1)
            self.assertNotIn(CLAIM, out)
            self.assertIn(f"Verdict: {NOT_PROVEN}. The claim is not made: condition "
                          + " and ".join(map(str, failed)) + " failed.", out)
        self.assertEqual((self.tmp / "proof" / "report.md").read_text(encoding="utf-8"), out)
        self.assertIn(bc.LIMIT, out)
        return code, out


class ShuffledPicturesTest(BlindCase):
    """D19-A1"""

    def test_a1_the_pictures_carry_no_name_text_date_or_label(self):
        proof = self.prepare("--proof-run")
        pictures = sorted(p.relative_to(proof).as_posix() for p in proof.glob("pairs/*/*"))
        self.assertEqual(pictures, sorted(f"pairs/pair-{n}/{side}.png" for n in range(1, 7) for side in ("left", "right")))
        looked_at = sorted(proof.glob("look/*/*.png"))
        self.assertEqual({p.parent.name for p in looked_at}, {f"page-{n}" for n in range(1, 7)})
        for path in [*proof.glob("pairs/*/*.png"), *looked_at, *proof.glob("look/*/private/**/*.png")]:
            data, kinds, at = path.read_bytes(), set(), 8
            while at < len(data):
                size = int.from_bytes(data[at:at + 4], "big")
                kinds.add(data[at + 4:at + 8])
                at += 12 + size
            self.assertEqual(kinds, {b"IHDR", b"IDAT", b"IEND"}, path)
        self.assertEqual({p.stat().st_mtime for p in [*proof.glob("pairs/*/*.png"), *looked_at]}, {0})

    def test_a1_the_two_pictures_of_a_pair_are_the_two_pages_dot_for_dot(self):
        proof, key = self.prepare(), self.key()
        self.assertEqual(sorted((p["brief"], p["device"]) for p in key["pairs"].values()),
                         sorted((name, device) for name in BRIEFS for device in ("phone", "desktop")))
        for number, pair in key["pairs"].items():
            for side in ("left", "right"):
                with Image.open(proof / "pairs" / f"pair-{number}" / f"{side}.png") as im:
                    self.assertEqual(im.size, ({"phone": 390, "desktop": 1440}[pair["device"]], 1000))
                    self.assertEqual(im.getcolors(), [(im.width * im.height,
                                                       COLOUR["new" if side == pair["new"] else "old"])])
        for number, page in key["pages"].items():
            with Image.open(proof / "look" / f"page-{number}" / "full-390.png") as im:
                self.assertEqual(im.getpixel((0, 0)), COLOUR[page["version"]])

    def test_a1_nothing_beside_the_pictures_tells_either(self):
        proof, key = self.prepare(), self.key()
        packets = []
        for number in range(1, 7):
            packet = read(proof / "look" / f"page-{number}" / "private" / "visual-check" / "look-only" / "packet.json")
            packets.append({k: v for k, v in packet.items() if k not in ("made_at", "sight_test", "pictures")})
            # The open form is pictured for both pages of a brief or for neither.
            opened = "form-390" in {p["role"] for p in packet["pictures"]}
            self.assertEqual(opened, BRIEFS[key["pages"][str(number)]["brief"]]["intake"]["page_kind"] == "opt_in")
            packets[-1].pop("open_form")
        self.assertEqual(packets, [packets[0]] * 6)
        self.assertEqual(packets[0]["builder_session"], PREPARER)
        record = (proof / bc.RECORD).read_text(encoding="utf-8")
        for text in (record, self.said):
            for tell in (str(self.base), "design", '"left"', '"right"', '"old"', '"new"', "version"):
                self.assertNotIn(tell, text)
        self.assertEqual(sorted(p.name for p in proof.iterdir()), sorted([bc.KEY, bc.RECORD, "look", "pairs"]))
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["proof"])

    def test_a1_an_open_form_on_one_page_only_is_pictured_for_neither(self):
        runs = self.copied_runs()
        page = runs / "return-to-yourself" / "old" / "responsive-html" / "index.html"
        page.write_text(page.read_text(encoding="utf-8").replace("sl-popup-overlay", "other"), encoding="utf-8")
        code, out = self.cli(*self.prepare_args(runs=runs))
        self.assertEqual(code, 0, out)
        forms = {self.key()["pages"][p.parent.name[5:]]["brief"] for p in (self.tmp / "proof").glob("look/*/form-390.png")}
        self.assertEqual(forms, {"unwritten-chapter"})

    def test_a1_the_shuffle_decides_the_sides_and_the_order(self):
        class Reversed:
            shuffle = staticmethod(list.reverse)

        class Untouched:
            shuffle = staticmethod(lambda items: None)
        sides, orders = [], []
        for fake in (Reversed, Untouched):
            with mock.patch.object(bc.secrets, "SystemRandom", fake):
                self.prepare()
            key = self.key()
            sides.append({p["new"] for p in key["pairs"].values()})
            orders.append([(p["brief"], p["version"]) for p in key["pages"].values()])
            shutil.rmtree(self.tmp / "proof")
        self.assertEqual(sides, [{"left"}, {"right"}])
        self.assertEqual(orders[0], orders[1][::-1])

    def test_a1_a_page_that_names_its_design_is_refused(self):
        runs = self.copied_runs()
        page = runs / "own-your-week" / "new" / "responsive-html" / "index.html"
        plain = page.read_text(encoding="utf-8")
        for words in ("Built with Design System 2", "Version B", "new design", "Skill 71 mockup"):
            page.write_text(plain.replace("</body>", f"<p>{words}</p></body>"), encoding="utf-8")
            out = self.refused(*self.prepare_args(runs=runs))
            self.assertIn("own-your-week, new run: the page shows words that say which page it is", out)
        self.assertFalse((self.tmp / "proof").exists())


class SealedKeyTest(BlindCase):
    """D19-A2"""

    def test_a2_the_fingerprint_is_recorded_before_the_first_vote(self):
        proof = self.prepare("--proof-run")
        record = read(proof / bc.RECORD)
        self.assertEqual(record["key_sha256"], write_review.sha256_file(proof / bc.KEY))
        self.assertIn(record["key_sha256"], self.said)
        self.assertFalse((proof / bc.VOTES).exists())
        self.assertEqual(self.vote(1, "left", "left")[0], 0)
        vote = read(proof / bc.VOTES)["1"]
        self.assertLessEqual(record["key_recorded_at"], vote["at"])
        self.assertEqual(vote["key_sha256"], record["key_sha256"])

        for field in ("key_sha256", "key_recorded_at"):
            write(proof / bc.RECORD, {k: v for k, v in record.items() if k != field})
            code, out = self.vote(2, "left", "left")
            self.assertEqual(code, 1)
            self.assertIn("fingerprint is not recorded", out)
        self.assertEqual(list(read(proof / bc.VOTES)), ["1"])

    def test_a2_the_same_answers_never_give_the_same_fingerprint(self):
        class Untouched:
            shuffle = staticmethod(lambda items: None)
        prints = set()
        for _ in range(2):
            with mock.patch.object(bc.secrets, "SystemRandom", Untouched):
                prints.add(read(self.prepare() / bc.RECORD)["key_sha256"])
            shutil.rmtree(self.tmp / "proof")
        self.assertEqual(len(prints), 2)

    def test_a2_the_key_stays_shut_until_every_vote_and_every_look_is_in(self):
        proof = self.prepare("--proof-run")
        self.assertEqual((proof / bc.KEY).stat().st_mode & 0o777, 0o400)
        key = self.key()

        def shut(*waiting):
            with mock.patch.object(bc.zlib, "decompress", side_effect=AssertionError("the key was opened")):
                code, out = self.report()
                self.assertEqual(code, 1)
                for line in (f"Status: {NOT_PROVEN}. The answer key is still sealed", *waiting):
                    self.assertIn(line, out)
                with self.assertRaises(bc.Refusal):
                    bc.open_key(proof)
            self.assertFalse((proof / bc.OUTCOME).exists() or (proof / "report.md").exists())
            return out

        self.assertNotIn("pair 7", shut(*(f"- pair {n} has no vote" for n in range(1, 7)),
                                        *(f"- look/page-{n} is not scored" for n in range(1, 7))))
        for number in range(1, 6):
            self.look(number, 9)
            self.assertEqual(self.vote(number, "left", "right")[0], 0)
        self.assertNotIn("pair 5", shut("- pair 6 has no vote", "- look/page-6 is not scored"))
        self.look(6, 9)
        shut("- pair 6 has no vote")
        self.assertEqual(self.vote(6, "left", "right")[0], 0)
        self.assertEqual(bc.open_key(proof), key)

    def test_a2_votes_alone_do_not_open_it(self):
        proof = self.prepare("--proof-run")
        self.vote_all()
        with self.assertRaises(bc.Refusal):
            bc.open_key(proof)
        self.assertIn("look/page-1 is not scored", self.report()[1])

    def test_a2_a_changed_key_or_picture_stops_everything(self):
        proof = self.prepare("--proof-run")
        for name in (bc.KEY, "pairs/pair-3/left.png", "look/page-2/full-390.png"):
            path, data = proof / name, (proof / name).read_bytes()
            path.chmod(0o600)
            path.write_bytes(data + b"x")
            for out in (self.vote(1, "left", "left")[1], self.report()[1]):
                self.assertTrue(out.startswith(f"REFUSED: {name} is not the file that was recorded"), out)
            path.write_bytes(data)
        self.assertEqual(self.vote(1, "left", "left")[0], 0)
        # A key and a record changed together no longer fit the votes already cast.
        (proof / bc.KEY).write_bytes((proof / bc.KEY).read_bytes() + b"\n")
        write(proof / bc.RECORD, {**read(proof / bc.RECORD), "key_sha256": write_review.sha256_file(proof / bc.KEY)})
        self.assertIn("pair 1 was voted on under another key", self.report()[1])

    def test_a2_a_vote_is_cast_once_and_in_the_proof_run_by_trevor(self):
        proof = self.prepare("--proof-run")
        code, out = self.vote(1, "left", "left", voter="Someone Else")
        self.assertEqual(code, 1)
        self.assertIn("only Trevor votes", out)
        self.assertEqual(self.vote(1, "left", "right")[0], 0)
        code, out = self.vote(1, "right", "right")
        self.assertEqual(code, 1)
        self.assertIn("pair 1 already has its vote", out)
        vote = read(proof / bc.VOTES)["1"]
        self.assertEqual((vote["name"], vote["click"]), ("left", "right"))
        self.assertEqual(self.cli("vote", proof, "7", "--name", "left", "--click", "left", "--voter", "Trevor")[0], 2)

    def test_a2_a_look_counts_only_on_the_shuffled_pictures_and_from_outside(self):
        proof = self.prepare("--proof-run")
        # The session that built the pages, and the one that prepared the comparison, are not blind.
        self.look(1, 9, session="sess-page-new")
        self.assertIn("look/page-1 is not scored: a session that built or prepared the pages scored it", self.report()[1])
        self.look(2, 9, session=PREPARER)
        self.assertIn("look/page-2 is not scored", self.report()[1])
        # A packet made again from another picture is not the look of this page.
        page = proof / "look" / "page-3"
        Image.new("RGB", (390, 1000), "white").save(page / "other.png")
        code, out = self.cli("packet", page, "--look-only", "--picture", "full-390=other.png", "--picture",
                             "full-1440=full-1440.png", "--builder-session", PREPARER, tool=visual_check)
        self.assertEqual(code, 0, out)
        self.look(3, 9)
        self.assertIn("look/page-3 is not scored: it was scored from other pictures", self.report()[1])


class SameInputsTest(BlindCase):
    """D19-A3"""

    def test_a3_both_pages_of_a_brief_are_held_to_one_copy_brand_and_picture_hash(self):
        record = read(self.prepare() / bc.RECORD)
        self.assertEqual(set(record["built_from"]), set(BRIEFS))
        for name, held in record["built_from"].items():
            for version in bc.SYSTEM:
                run = self.base / "runs" / name / version
                self.assertEqual(held["copy"], {f: write_review.sha256_file(run / f) for f in bc.COPY_FILES})
                self.assertEqual(held["brand"], write_review.sha256_file(run / "private" / "brand.json"))
                self.assertEqual(held["pictures"], {f"IMG-{n:03d}": write_review.sha256_file(
                    run / "image-generation-qc" / f"IMG-{n:03d}.png") for n in range(1, 13)})

    def test_a3_any_input_that_differs_is_refused_by_name_and_nothing_is_written(self):
        runs, name = self.copied_runs(), "own-your-week"
        old, new = runs / name / "old", runs / name / "new"

        def forget_sha(run, slot=None):
            path = run / "image-map-upload" / "image-map.json"
            write(path, [{k: v for k, v in e.items() if k != "sha256"} for e in read(path) if e["id"] != slot])

        def another_picture(run):
            Image.new("RGB", (8, 6), "white").save(run / "image-generation-qc" / "IMG-007.png")

        def swap(_):
            for run in (old, new):
                write(run / "intake.json", {**read(run / "intake.json"), "design_system": 2 if run == old else 1})

        def both_reworded(_):
            for run in (old, new):
                (run / "copy" / "public-copy.md").write_text("Other words.\n", encoding="utf-8")

        changes = (
            (lambda run: (run / "copy" / "public-copy.md").write_bytes(
                (run / "copy" / "public-copy.md").read_bytes() + b" "), "copy/public-copy.md is not the frozen one"),
            (lambda run: (run / "copy" / "internal-manuscript.md").unlink(), "copy/internal-manuscript.md is missing"),
            (lambda run: (run / "private" / "brand.json").write_bytes(
                (run / "private" / "brand.json").read_bytes() + b"\n"), "the brand file is not the frozen one"),
            (another_picture, "picture IMG-007: its file is not the one the image map recorded"),
            (lambda run: (another_picture(run), forget_sha(run)), "hold different pictures: IMG-007"),
            (lambda run: (run / "image-generation-qc" / "IMG-003.png").unlink(),
             "picture IMG-003: its file is not in the run"),
            (lambda run: forget_sha(run, "IMG-012"), "its pictures are not the brief's twelve; missing: IMG-012"),
            (lambda run: write(run / "intake.json", {**read(run / "intake.json"), "copy_version": "long-form"}),
             "intake.json copy_version is 'long-form'; the frozen brief says 'standard'"),
            (swap, "is built by design system"),
            (both_reworded, "copy/public-copy.md is not the frozen one"),
            (lambda run: (run / "responsive-html" / "index.html").unlink(), "there is no built page"),
        )
        for change, said in changes:
            for run in (old, new):
                with self.subTest(said=said, run=run.name):
                    change(run)
                    out = self.refused(*self.prepare_args(runs=runs))
                    self.assertIn(name, out)
                    self.assertIn(said, out)
                    self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["runs"])
                    self.assertEqual(self.asked, [])  # no page was measured or pictured
                    for again in (old, new):
                        shutil.rmtree(again)
                        shutil.copytree(self.base / "runs" / name / again.name, again)

    def test_a3_the_page_itself_shows_the_frozen_words_and_pictures(self):
        runs = self.copied_runs()
        page = runs / "unwritten-chapter" / "new" / "responsive-html" / "index.html"
        plain = page.read_text(encoding="utf-8")
        for before, after, said in (
                ("With warmth", "With thanks", "does not show this line of the frozen copy"),
                (f'src="{MEDIA}IMG-004.png"', 'src="https://media.example.test/other.png"',
                 "a picture that is not one of the frozen ones: 'IMG-004'"),
                ('src="brand/wordmark.png"', 'src="stock/other.png"',
                 "a picture that is not one of the frozen ones: 'stock/other.png'")):
            self.assertIn(before, plain)
            page.write_text(plain.replace(before, after), encoding="utf-8")
            self.assertIn(said, self.refused(*self.prepare_args(runs=runs)))

    def test_a3_two_different_logos_are_refused(self):
        runs = self.copied_runs()
        for version in bc.SYSTEM:
            run = runs / "own-your-week" / version
            write(run / "brand" / "wordmark.png", f"TEST-ONLY {version}")
            path = run / "image-map-upload" / "image-map.json"
            write(path, {"images": read(path), "brand_assets": [{"id": "LOGO-1", "asset_file": "brand/wordmark.png"}]})
        self.assertIn("own-your-week: the old and the new run hold different logos",
                      self.refused(*self.prepare_args(runs=runs)))

    def test_every_brief_once_a_new_folder_and_a_named_session(self):
        args = self.prepare_args()
        self.assertIn("name each frozen brief once", self.refused(*args[:6], *args[-2:]))
        self.assertIn("name each frozen brief once", self.refused(*args[:6], *args[2:6], *args[2:6], *args[-2:]))
        self.assertIn("the session that prepares the comparison is unknown", self.refused(*args[:-2]))
        self.prepare()
        self.assertIn("is already there", self.refused(*args))


class VerdictTest(BlindCase):
    """D19-A4 and D19-A5"""

    def test_a4_all_four_at_the_exact_bars_print_the_claim(self):
        # Five of six pairs, 8.5 on average, 1.5 above the old pages, and only old pages miss a check.
        self.prepare("--proof-run")
        self.vote_all(lost=(4,))
        self.look_all(new=8.5, old=7)
        code, out = self.judged(failed=())
        self.assertEqual(code, 0)
        self.assertIn(CLAIM, out)
        self.assertNotIn(NOT_PROVEN, out)
        self.assertIn("average 8.50, look passed, measured checks passed", out)
        self.assertIn("average 7.00, look failed, measured checks failed (1)", out)

    def test_a4_condition_1_trevors_picks(self):
        self.prepare("--proof-run")
        self.vote_all(lost=(2,), half=(5,))  # one pair lost, one split over the two questions
        self.look_all()
        _, out = self.judged(failed=(1,))
        pair = self.key()["pairs"]
        self.assertIn(f"pair 2, {pair['2']['brief']} on {pair['2']['device']}: name on the old page, click on the old page", out)
        self.assertIn(f"pair 5, {pair['5']['brief']} on {pair['5']['device']}: name on the new page, click on the old page", out)

    def test_a4_condition_2_the_models_preference_on_every_brief(self):
        self.prepare("--proof-run")
        self.vote_all()
        self.look_all(new=9.5, old=6, own_your_week=(8, 8))  # level is not a preference
        _, out = self.judged(failed=(2,))
        self.assertIn("   - own-your-week: new 8.00, old 8.00", out)
        self.assertNotIn("   - return-to-yourself", out)

    def test_a4_condition_3_the_scores(self):
        self.prepare("--proof-run")
        self.vote_all()
        self.look_all(new=8.5, old=7, unwritten_chapter=(7.9, 6))
        _, out = self.judged(failed=(3,))
        self.assertIn("the new pages average 8.30; 8.5 is needed", out)
        self.assertNotIn("1.5 is needed", out)
        self.assertIn("unwritten-chapter: new 7.90, old 6.00", out)
        self.assertIn(f"unwritten-chapter: type scored 7.9: {REASON}", out)  # the line to work on

    def test_a4_condition_3_the_lead_over_the_old_pages(self):
        self.prepare("--proof-run")
        self.vote_all()
        self.look_all(new=9, old=7.6)
        _, out = self.judged(failed=(3,))
        self.assertIn("the new pages are 1.40 points above the old ones (7.60); 1.5 is needed", out)
        self.assertNotIn("8.5 is needed", out)

    def test_a4_condition_4_the_measured_checks_of_the_new_pages(self):
        self.failing = {("own-your-week", "new"): "overflow: the page scrolls sideways at 390",
                        ("return-to-yourself", "old"): "overflow: an old page may"}
        self.prepare("--proof-run")
        checks = ("validate_page.py", "conversion_check.py", "validate_design.py")
        self.assertEqual(sorted(self.asked), sorted((c, b, v) for c in checks for b in BRIEFS for v in bc.SYSTEM))
        self.vote_all()
        self.look_all()
        _, out = self.judged(failed=(4,))
        self.assertIn("own-your-week: validate_page.py: overflow: the page scrolls sideways at 390", out)
        self.assertNotIn("an old page may", out)

    def test_a4_every_failure_is_named_together(self):
        self.failing = {("own-your-week", "new"): "overflow"}
        self.prepare("--proof-run")
        self.vote_all(lost=(1, 2, 3, 4, 5, 6))
        self.look_all(new=6, old=8)
        self.judged(failed=(1, 2, 3, 4))

    def test_a4_a_page_that_was_not_measured_stops_the_comparison(self):
        for name in ("validate_page.py", "conversion_check.py", "validate_design.py"):
            self.unmeasured = name
            self.assertIn(name, self.refused(*self.prepare_args()))
            self.assertEqual(list(self.tmp.iterdir()), [])

    def test_a4_the_comparison_is_judged_once(self):
        proof = self.prepare("--proof-run")
        self.vote_all()
        self.look_all(new=8, old=7)
        _, out = self.judged(failed=(3,))
        self.look_all(new=10, old=5)  # the key is open now, so this look is not blind
        self.assertEqual(self.report(), (1, out))
        self.assertIn("already has its vote", self.vote(1, "left", "left")[1])
        self.assertFalse(read(proof / bc.OUTCOME)["proven"])

    def test_a5_a_rehearsal_never_proves_the_claim(self):
        self.prepare()
        self.assertIn(f"This is a rehearsal: 6 pairs to vote on, 6 pages to look at. Status: {NOT_PROVEN}.", self.said)
        for number, pair in self.key()["pairs"].items():
            self.assertEqual(self.vote(number, pair["new"], pair["new"], voter="A colleague")[0], 0)
        self.look_all(new=10, old=5)
        code, out = self.judged(failed=())
        self.assertEqual(code, 1)
        self.assertIn(f"Verdict: {NOT_PROVEN}. All four conditions held, but this is a rehearsal", out)
        self.assertNotIn(CLAIM, out)

    def test_a5_every_word_before_the_proof_run_says_not_yet_proven(self):
        self.prepare("--proof-run")
        for out in (self.said, self.report()[1]):
            self.assertIn(NOT_PROVEN, out)
            self.assertNotIn(CLAIM, out)
        protocol = (ROOT / "references" / "blind-compare-protocol.md").read_text(encoding="utf-8")
        self.assertIn(f"**Status: {NOT_PROVEN}.**", protocol.split("\n## ")[0])
        for condition in bc.CONDITIONS:
            self.assertIn(condition.casefold(), " ".join(protocol.split()).casefold())
        self.assertIn(bc.LIMIT, " ".join(protocol.split()))


class FrozenBriefsTest(unittest.TestCase):
    def test_three_teaching_cases_cold_warm_and_hot(self):
        self.assertEqual({name: (b["intake"]["page_kind"], b["intake"]["traffic_temperature"]) for name, b in BRIEFS.items()},
                         {"return-to-yourself": ("opt_in", "cold"), "own-your-week": ("sales", "warm"),
                          "unwritten-chapter": ("opt_in", "hot")})
        for name, brief in BRIEFS.items():
            self.assertEqual(brief["id"], name)
            self.assertIn("TEST-ONLY", brief["note"])
            self.assertEqual([p["id"] for p in brief["pictures"]], [f"IMG-{n:03d}" for n in range(1, 13)])
            self.assertNotIn("design_system", brief["intake"])  # the one thing the two builds do not share

    def test_the_frozen_copy_passes_the_copy_checks(self):
        labels = validate_public_copy.load_private_labels()
        for name, brief in BRIEFS.items():
            copy = bc.BRIEFS / name / "copy"
            done = subprocess.run([sys.executable, str(ROOT / "scripts" / "validate_copy_structure.py"),
                                   str(copy / "internal-manuscript.md"), "--spec", str(
                ROOT / "references" / "copy-specs" / f"{brief['intake']['copy_version']}-v6.json")],
                capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(validate_public_copy.scan((copy / "public-copy.md").read_text(encoding="utf-8"), labels),
                             ([], []))

    def test_design_system_2_can_plan_each_brief_without_touching_the_brand_file(self):
        path = launch_context.shared_component_path(
            ROOT, "shared-utils/signature_launch/design/conversion/conversion_plan.py")
        spec = importlib.util.spec_from_file_location("d19_conversion_plan", path)
        conversion_plan = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(conversion_plan)
        for name, brief in BRIEFS.items():
            with tempfile.TemporaryDirectory() as tmp:
                run = Path(tmp)
                shutil.copytree(bc.BRIEFS / name / "copy", run / "copy")
                write(run / "copy" / "copy-manifest.json", {"offer_name": brief["offer"]})
                write(run / "intake.json", {**brief["intake"], "design_system": 2})
                plan = conversion_plan.build_plan(run, reassurance=brief.get("reassurance"))
            self.assertEqual(plan["needs"], [], name)
            self.assertEqual(plan["temperature"], brief["intake"]["traffic_temperature"])
            # Intake sets this flag for design system 2; frozen with it, both runs keep the same bytes.
            self.assertIs(read(bc.BRIEFS / name / "brand.json")["layout_thresholds"]["single_cta_design"], True)


if __name__ == "__main__":
    unittest.main()
