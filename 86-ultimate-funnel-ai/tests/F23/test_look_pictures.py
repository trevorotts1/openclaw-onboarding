"""F23FU1: the look at a step page sees what Skill 71's own look sees: the same screens and the open popup form.

visual_check.py, render_page.py and write_review.py are the real scripts, started as child processes, and the popup
form is the real shared one. The stand-ins are the browser (a package named playwright that draws one flat picture,
its colour taken from the page's bytes and its height 100 more than the screen's, and that looks for the page's own
stylesheets and images where a browser looks: from the first <base href>, else from the page) and the reviewer (a
script that reads the sight-test word and writes real receipts: 9 for every line, but 5 for the form line when the
page has a form and no picture shows it open, as the written standard says). The pages come from the rig's scripted
builders.
"""
import hashlib
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

SCRIPTS = rig.REPO_ROOT / "71-blackceo-signature-page" / "scripts"
POPUP = rig.REPO_ROOT / "shared-utils" / "signature_launch" / "design" / "interest_popup" / "interest_popup.py"
LOOK = "private/visual-check/look-only"

BROWSER = '''"""TEST-ONLY browser: no browser is started, one flat picture is drawn for each page."""
import contextlib
import hashlib
import os
import time
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urljoin, urlsplit

from PIL import Image

MODE = os.environ["TEST_BROWSER"]
if MODE == "missing":
    raise ImportError("TEST-ONLY: there is no browser on this machine")


class Named(HTMLParser):
    """The first <base href> of a page, and the stylesheets and images it names."""
    base, files = "", ()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "base":
            self.base = self.base or attrs["href"]
        elif tag == "img" or attrs.get("rel") == "stylesheet":
            self.files += ((tag, attrs["src" if tag == "img" else "href"]),)


class Page:
    def goto(self, address, **_):
        self.html, self.never_loaded, named = Path(unquote(urlsplit(address).path)), [], Named()
        named.feed(self.html.read_text(encoding="utf-8"))
        for tag, name in named.files:
            there = Path(unquote(urlsplit(urljoin(urljoin(address, named.base), name)).path)).is_file()
            print("NOTE", self.html.name, "has" if there else "lacks", name)
            if tag == "img" and not there:
                self.never_loaded.append({"src": name, "alt": ""})

    def set_viewport_size(self, size):
        self.size = size

    def reload(self, **_):
        pass

    def evaluate(self, script, *_):
        if "naturalWidth" not in script:
            return 400 if "scrollHeight" in script else []
        if self.never_loaded:
            time.monotonic = lambda: float("inf")  # render_page.py's 30 seconds of waiting are over at once
        return self.never_loaded

    def screenshot(self, path, **_):
        if MODE == f"cannot picture {self.html.name} at {self.size['width']}":
            raise RuntimeError("TEST-ONLY: the browser stopped")
        colour = tuple(hashlib.sha256(self.html.read_bytes()).digest()[:3])
        Image.new("RGB", (self.size["width"], self.size["height"] + 100), colour).save(path)


@contextlib.contextmanager
def sync_playwright():
    context = SimpleNamespace(pages=[Page()], close=lambda: None)
    yield SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=lambda *_, **__: context))
'''

REVIEWER = '''"""TEST-ONLY reviewer: reads the word off the sight-test picture, then writes two real receipts."""
import json
import os
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, os.environ["TEST_SCRIPTS"])
import visual_check
import write_review

look_dir, look = Path(sys.argv[1]), "private/visual-check/look-only"
packet = json.loads((look_dir / look / "packet.json").read_text(encoding="utf-8"))
letters = json.loads(visual_check.LETTERS.read_text(encoding="utf-8"))
with Image.open(look_dir / look / "sight-test.png") as im:
    grey = im.convert("L")
word = ""
for i in range((grey.width // 18 - 3) // 6):
    rows = ["".join("1" if grey.getpixel(((2 + 6 * i + x) * 18 + 9, (2 + y) * 18 + 9)) < 128 else "0"
                    for x in range(5)) for y in range(7)]
    word += next(letter for letter, shape in letters.items() if shape == rows)
if os.environ["TEST_MISREAD"] == "yes":
    word = "QQQQQQQ"
scores = {line: {"score": 9, "note": "In section 1 the heading and the button line up and every word is easy to read."}
          for line in packet["lines_to_score"]}
unseen = os.environ["TEST_HAS_A_FORM"] == "yes" and not {"form-390", "form-1440"} <= {p["role"] for p in packet["pictures"]}
if unseen:
    scores["form_short_safe"] = {"score": 5, "note": "The first button opens a form and no picture in the packet shows it open."}
code = visual_check.main(["sight-test", str(look_dir), "--look-only", "--word", word])
for number in (1, 2):
    sys.argv = ["write_review.py", str(look_dir), "look-only", f"visual-check-{number}", "--artifact", f"{look}/packet.json",
                "--author-session", packet["builder_session"], "--scores", json.dumps(scores),
                "--verdict", "fail" if unseen else "pass",
                "--specific-defects", json.dumps(["the open form is not pictured"] if unseen else []),
                "--performed-check", "Opened every picture in the packet, phone and desktop.",
                "--next-current-artifact", "the look result of this step page"]
    code = code or write_review.main()
sys.exit(code)
'''


def with_popup(html):
    """The page with the real shared popup form, closed as every built page carries it."""
    spec = importlib.util.spec_from_file_location("f23fu1_interest_popup", POPUP)
    popup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(popup)
    return html.replace("</main>", "</main>" + popup.render_interest_popup({"heading": "TEST-ONLY form"}))


class RealLookHost(rig.ScriptedHost):
    """The rig's host, with the real Skill 71 for the pictures and the look. No browser is ever started."""

    def __init__(self, folder, **more):
        super().__init__(folder, **more)
        self.stand_ins = Path(folder) / "stand-ins"
        (self.stand_ins / "playwright").mkdir(parents=True)
        (self.stand_ins / "tmp").mkdir()
        (self.stand_ins / "playwright" / "__init__.py").write_text("", encoding="utf-8")
        (self.stand_ins / "playwright" / "sync_api.py").write_text(BROWSER, encoding="utf-8")
        (self.stand_ins / "reviewer.py").write_text(REVIEWER, encoding="utf-8")
        self.browser, self.pages_with_a_form, self.said = "works", {"class-main"}, []
        self.misread = 0  # how many of the next code words are read wrong

    def real(self, *argv, **environment):
        answer = stand_ins._real_child([sys.executable, *map(str, argv)], {
            "PYTHONPATH": str(self.stand_ins), "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(self.stand_ins / "tmp"),
            "TEST_BROWSER": self.browser, "TEST_SCRIPTS": str(SCRIPTS), **environment}, str(self.folder), None, 120)
        self.said.append(f"{Path(argv[0]).name}: exit {answer['exit_code']}: {answer['output']}{answer['error_output']}")
        return answer

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        # render_page.py: what the look started before F23FU1, so that these tests can be run on that code too.
        if Path(argv[1]).name not in ("pictures.py", "render_page.py", "visual_check.py"):
            return super()._child(argv, environment, folder, input_text, timeout_seconds)
        if self.browser == "does not answer":
            return self._answer(-1, timed_out=True)
        return self.real(*argv[1:], **environment)

    def review(self, look_dir):
        session = f"ufa-reviewer-{len(self.reviewer_calls) + 1}"
        self.reviewer_calls.append((look_dir.name, session))
        misread, self.misread = self.misread > 0, max(0, self.misread - 1)
        self.real(self.stand_ins / "reviewer.py", look_dir, OPENCLAW_SESSION_ID=session, TEST_MISREAD="yes" if misread else "no",
                  TEST_HAS_A_FORM="yes" if look_dir.name in self.pages_with_a_form else "no")
        return session

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        session = self.review(Path(re.search(r"look_dir=(.+)$", instructions, re.M).group(1)))
        return records.check_shape("worker", {"session_id": session, "state": "started",
                                              "line": "The reviewer session has started."})


@unittest.skipUnless(Image, "Pillow is not installed here; Skill 71's look cuts its pictures with it")
class TheLookSeesWhatSkill71SeesTest(unittest.TestCase):
    def setUp(self):
        self.case = rig.Rig(self, host_class=RealLookHost)
        self.host = self.case.host
        self.page = with_popup(rig.page_html("landing"))
        self.host.html_overrides["landing"] = self.page

    def build(self, number=1):
        result = self.case.handle(command_id=f"command-{number}", request_key=f"request-{number}")
        records.check("result", result)
        return result

    def passes(self, result):
        self.assertEqual("done", result["state"], "\n".join([result["message"], *self.host.said]))
        self.assertTrue(result["details"]["finished"])
        self.assertEqual(["passed"] * 2, [s["look_receipt"]["status"] for s in result["details"]["steps"]])

    def not_passed(self, result, *said):
        """The step is named in plain words, has no score and is not offered, and nobody was asked to look at it."""
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]), result["message"])
        self.assertFalse(result["details"]["finished"])
        receipt = result["details"]["steps"][0]["look_receipt"]
        self.assertEqual(("refused", None), (receipt["status"], receipt["average"]))
        for words in ("did not pass for main (refused: the page could not be pictured, so nobody looked at it", *said):
            self.assertIn(words, result["message"])
        self.assertTrue(self.case.paper_revision("class-main")["body"]["needs_look"])

    def packet(self, page_key="class-main"):
        return json.loads((self.case.look_dir(page_key) / LOOK / "packet.json").read_text(encoding="utf-8"))

    def shown(self, page_key="class-main"):
        """{role: (width, height)} of the whole-page pictures and open forms the reviewer was given."""
        return {p["role"]: (p["width"], p["height"]) for p in self.packet(page_key)["pictures"]
                if p["role"] in ("full-390", "full-1440", "form-390", "form-1440")}

    # ---- F23FU1-A2 -----------------------------------------------------------------------------------

    def test_a2_a_good_step_page_with_a_popup_form_passes_and_cannot_without_the_picture_of_it(self):
        self.passes(self.build())
        phone, desktop = (390, 844 + 100), (1440, 900 + 100)
        self.assertEqual({"full-390": phone, "full-1440": desktop, "form-390": (390, 844), "form-1440": (1440, 900)}, self.shown(),
                         "a form is shown as its first screen")
        # The same page and the same reviewer, without the open form: line 16 of the standard is 5 and stops it.
        look_dir = self.case.look_dir("class-main")
        self.host.real(SCRIPTS / "visual_check.py", "packet", look_dir, "--look-only", "--builder-session", "TEST-ONLY",
                       "--picture", "full-390=render/full-390/390.png", "--picture", "full-1440=render/full-1440/1440.png")
        self.host.review(look_dir)
        answer = self.host.real(SCRIPTS / "visual_check.py", "verify", look_dir, "--look-only")
        self.assertEqual(1, answer["exit_code"], answer["output"])
        failing = json.loads((look_dir / LOOK / "result.json").read_text(encoding="utf-8"))["failing_lines"]
        self.assertEqual([("form_short_safe", 5)] * 2, [(x["line"], x["score"]) for x in failing])

    def test_one_misread_code_word_brings_a_second_reviewer_with_a_new_packet_and_a_second_ends_the_look(self):
        self.host.misread = 1
        self.passes(self.build())
        self.assertEqual(["class-main", "class-main"], [key for key, _ in self.host.reviewer_calls][:2])
        self.host.misread, before = 99, len(self.host.reviewer_calls)
        result = self.build(2)
        self.assertFalse(result["details"]["finished"])
        self.assertEqual("no_sight", result["details"]["steps"][0]["look_receipt"]["status"])
        self.assertEqual(2, [key for key, _ in self.host.reviewer_calls[before:]].count("class-main"))

    def test_a2_the_pictures_are_the_ones_skill_71s_own_look_takes_of_the_same_page(self):
        self.build()
        own = Path(self.host.folder) / "own"
        (own / "responsive-html").mkdir(parents=True)
        (own / "intake.json").write_text('{"design_system": 2}', encoding="utf-8")
        (own / "conversion-plan.json").write_text('{"schema": "TEST-ONLY plan"}', encoding="utf-8")
        (own / "responsive-html" / "index.html").write_text(self.page, encoding="utf-8")
        answer = self.host.real(SCRIPTS / "visual_check.py", "packet", own, "--builder-session", "TEST-ONLY")
        self.assertEqual(0, answer["exit_code"], answer["output"])
        theirs = json.loads((own / "private/visual-check/responsive-html/packet.json").read_text(encoding="utf-8"))
        mine = self.packet()
        for packet in (theirs, mine):  # the open form's bytes name its folder, so only its size is compared
            packet["seen"] = [(p["role"], p["width"], p["height"], p["role"].startswith("form") or p["sha256"])
                              for p in packet["pictures"]]
        self.assertEqual(theirs["seen"], mine["seen"])
        self.assertEqual(theirs["open_form"], mine["open_form"])

    # ---- F23FU2: a page with files of its own beside it, as a wrapper leaves it ---------------------------

    def give_the_page_files(self, *there):
        self.host.html_overrides["landing"] = self.page.replace(
            "</head>", '<link rel="stylesheet" href="assets/page.css"></head>').replace(
            "<h1>", '<img src="assets/hero.png" alt="TEST-ONLY"><h1>')
        for name in there:
            (self.case.work_dir / name).parent.mkdir(exist_ok=True)
            (self.case.work_dir / name).write_bytes(b"TEST-ONLY")

    def test_fu2_a2_a_page_with_its_own_stylesheet_and_image_is_pictured_with_its_form_open(self):
        self.give_the_page_files("assets/page.css", "assets/hero.png")
        self.passes(self.build())
        self.assertEqual({"full-390", "full-1440", "form-390", "form-1440"}, set(self.shown()))
        said = self.host.said[0]  # what the browser found for the page and for its open form, at both widths
        for html in ("landing.html", "open-form.html"):
            for name in ("assets/page.css", "assets/hero.png"):
                self.assertEqual(2, said.count(f"NOTE {html} has {name}"), said)
        self.assertNotIn(" lacks ", said)
        self.assertEqual([], list(self.case.work_dir.rglob("open-form.html")))

    def test_fu2_a3_a_page_whose_own_image_is_missing_is_said_and_is_never_a_pass(self):
        self.give_the_page_files("assets/page.css")
        self.not_passed(self.build(), "IMG NEVER LOADED: assets/hero.png")
        self.assertNotIn("class-main", [page_key for page_key, _ in self.host.reviewer_calls])
        self.assertEqual([], list(self.case.run_dir.rglob("open-form.html")))

    def test_fu2_a2_a_page_whose_own_stylesheet_is_missing_is_refused_by_name_before_any_picture(self):
        self.give_the_page_files("assets/hero.png")
        self.not_passed(self.build(), "the page's own stylesheet is missing: assets/page.css")
        self.assertFalse((self.case.look_dir("class-main") / "render").exists())
        self.assertEqual([], self.case.paper_revision("class-main")["body"]["pictures"])
        self.assertNotIn("class-main", [page_key for page_key, _ in self.host.reviewer_calls])

    def test_fu2_a2_only_a_stylesheet_of_its_own_that_is_not_there_is_called_missing(self):
        self.give_the_page_files("assets/page.css", "assets/hero.png", "assets/my page.css")
        links = "".join(f'<link rel="stylesheet" href="{href}">' for href in (
            "https://fonts.example.com/css2?family=TEST-ONLY&amp;display=swap", "//fonts.example.com/test-only.css",
            "data:text/css,h1%7Bcolor:red%7D", "assets/page.css?v=2", "assets/my%20page.css"))
        self.host.html_overrides["landing"] = self.host.html_overrides["landing"].replace("</head>", links + "</head>")
        # A page's own <base href> says where its relative stylesheets are: here, on an outside address.
        self.host.html_overrides["thank_you"] = rig.page_html("thank_you").replace(
            "</head>", '<base href="https://pages.example.com/"><link rel="stylesheet" href="page.css"></head>')
        self.passes(self.build())

    def test_fu2_a3_the_open_form_copy_is_not_left_behind_when_the_pictures_are_made_or_when_they_fail(self):
        self.build()
        copy = self.case.look_dir("class-main") / "open-form.html"
        with self.subTest("the pictures are made"):
            self.assertIn("form-1440", self.shown())
            self.assertFalse(copy.exists())
        with self.subTest("the open form cannot be pictured"):
            self.host.browser = "cannot picture open-form.html at 1440"
            self.not_passed(self.build(2), "could not picture open-form.html at 1440 px")
            self.assertFalse(copy.exists())
        with self.subTest("the picture step is stopped for taking too long, so it cannot tidy up itself"):
            self.host.browser = "does not answer"
            copy.write_text("TEST-ONLY", encoding="utf-8")
            self.not_passed(self.build(3), "no answer in time")
            self.assertFalse(copy.exists())

    # ---- F23FU1-A3 -----------------------------------------------------------------------------------

    def test_a3_a_page_without_a_form_passes_with_its_own_two_pictures_and_none_of_an_earlier_page(self):
        self.build()
        page = rig.page_html("landing", marker="TEST-ONLY second")
        self.host.html_overrides["landing"], self.host.pages_with_a_form = page, set()
        self.passes(self.build(2))
        for page_key in ("class-main", "class-thanks"):
            self.assertEqual({"full-390", "full-1440"}, set(self.shown(page_key)))
        with Image.open(self.case.look_dir("class-main") / "render/full-390/390.png") as im:
            self.assertEqual(tuple(hashlib.sha256(page.encode("utf-8")).digest()[:3]), im.getpixel((0, 0)))

    def test_a3_a_form_that_cannot_be_opened_or_pictured_is_said_and_is_never_a_pass(self):
        self.host.browser = "cannot picture open-form.html at 1440"
        self.not_passed(self.build(), "the browser stopped", "could not picture open-form.html at 1440 px")
        self.host.browser = "works"
        self.host.html_overrides["landing"] = self.page.replace(
            '<div class="sl-popup-overlay" id="sl-interest-overlay" data-state="closed" hidden>',
            '<div hidden class="sl-popup-overlay" id="sl-interest-overlay" data-state="closed">')
        self.not_passed(self.build(2), "the popup form of this page could not be opened")
        self.assertEqual(["class-thanks"] * 2, [page_key for page_key, _ in self.host.reviewer_calls])

    def test_a3_a_machine_that_cannot_make_pictures_says_so_and_an_earlier_pass_does_not_help(self):
        self.build()
        asked = list(self.host.reviewer_calls)
        for number, (browser, said, kept) in enumerate((
                ("missing", "there is no browser on this machine", []), ("does not answer", "no answer in time", []),
                ("cannot picture landing.html at 1440", "could not picture landing.html at 1440 px", ["phone"])), 2):
            with self.subTest(browser=browser):
                self.host.browser = browser
                self.not_passed(self.build(number), said)
                self.assertEqual(kept, [p["view"] for p in self.case.paper_revision("class-main")["body"]["pictures"]])
                self.assertNotIn("class-main", [page_key for page_key, _ in self.host.reviewer_calls[len(asked):]])

    def test_a3_pictures_of_an_earlier_build_that_cannot_be_removed_are_not_looked_at(self):
        self.build()
        with mock.patch("shutil.rmtree"):
            result = self.build(2)
        self.assertEqual("failed", result["state"])
        self.assertIn("(refused: the pictures of an earlier build of this page could not be removed", result["message"])
        self.assertEqual([], self.case.paper_revision("class-main")["body"]["pictures"])


if __name__ == "__main__":
    unittest.main()
