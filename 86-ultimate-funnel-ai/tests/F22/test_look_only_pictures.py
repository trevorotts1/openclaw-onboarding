"""F22FU2: page.check with look_only gives Skill 71's own look the pictures of exactly this page revision.

visual_repair.py, visual_check.py, render_page.py and write_review.py are the real scripts, started as child
processes with nothing in their environment but PATH and the stand-ins' own settings. The stand-ins are the browser
(a package named playwright that draws one flat picture, its colour taken from the page's bytes) and the reviewer (a
script that reads the sight-test word and writes real receipts). The page checks before the look are the rig's.
"""
import hashlib
import json
import shlex
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

SKILL71 = rig.SKILL_ROOT.parent / "71-blackceo-signature-page"
LOOK = "private/visual-check/look-only"

BROWSER = '''"""TEST-ONLY browser: no browser is started, one flat picture is drawn for each page."""
import contextlib
import hashlib
import os
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PIL import Image

MODE = os.environ["TEST_BROWSER"]
if MODE == "missing":
    raise ImportError("TEST-ONLY: there is no browser on this machine")


class Page:
    def goto(self, address, **_):
        self.html = Path(unquote(urlsplit(address).path))

    def set_viewport_size(self, size):
        self.size = size

    def reload(self, **_):
        pass

    def evaluate(self, script, *_):
        return 400 if "scrollHeight" in script else []

    def screenshot(self, path, **_):
        if MODE == "cannot open the form" and self.html.name == "open-form.html":
            raise RuntimeError("TEST-ONLY: the form cannot be pictured")
        colour = tuple(hashlib.sha256(self.html.read_bytes()).digest()[:3])
        Image.new("RGB", (self.size["width"], self.size["height"] + 100), colour).save(path)
        if MODE == "another page lands" and self.size["width"] == 1440:
            self.html.write_text("<p>another page</p>", encoding="utf-8")


class Context:
    def __init__(self):
        self.pages = [Page()]

    def close(self):
        pass


class Browser:
    @property
    def chromium(self):
        return self

    def launch_persistent_context(self, *_, **__):
        return Context()


@contextlib.contextmanager
def sync_playwright():
    yield Browser()
'''

REVIEWER = '''"""TEST-ONLY reviewer: reads the word off the sight-test picture, then writes two real receipts."""
import contextlib
import io
import json
import os
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, os.environ["TEST_SCRIPTS"])
import visual_check
import write_review

scores = json.loads(os.environ["TEST_SCORES"])  # the score of the line "type", one for each round
if not scores:
    sys.exit(0)
stage = sys.argv[1] if not sys.argv[1].isdigit() else "look-only"
score = scores[min(int(sys.argv[-1]), len(scores)) - 1]
run_dir, look = Path.cwd(), f"private/visual-check/{stage}"
packet = json.loads((run_dir / look / "packet.json").read_text(encoding="utf-8"))
letters = json.loads(visual_check.LETTERS.read_text(encoding="utf-8"))
with Image.open(run_dir / look / "sight-test.png") as im:
    grey = im.convert("L")
word = ""
for i in range(6):
    rows = ["".join("1" if grey.getpixel(((2 + 6 * i + x) * 18 + 9, (2 + y) * 18 + 9)) < 128 else "0"
                    for x in range(5)) for y in range(7)]
    word += next(letter for letter, shape in letters.items() if shape == rows)
given = {line: {"score": score if line == "type" else 9,
                "note": "In section 1 the heading and the button line up and every word is easy to read."}
         for line in packet["lines_to_score"]}
passes = score >= 8
with contextlib.redirect_stdout(io.StringIO()):
    sight = ["sight-test", str(run_dir)] + (["--look-only"] if stage == "look-only" else [])
    code = visual_check.main(sight + ["--word", word])
    for number in (1, 2):
        sys.argv = ["write_review.py", str(run_dir), stage, f"visual-check-{number}",
                    "--artifact", f"{look}/packet.json", "--author-session", packet["builder_session"],
                    "--scores", json.dumps(given), "--verdict", "pass" if passes else "fail",
                    "--specific-defects", json.dumps([] if passes else ["the type is too small"]),
                    "--performed-check", "Opened every picture in the packet, phone and desktop.",
                    "--next-current-artifact", "the look result of this page"]
        code = code or write_review.main()
sys.exit(code)
'''


class RealLookHost(rig.ScriptedSkill71Host):
    """The rig's host, with the real Skill 71 for the pictures and the look."""

    def __init__(self, folder, **more):
        super().__init__(folder, skills={71: str(SKILL71)}, **more)
        self.stand_ins = Path(folder) / "stand-ins"
        (self.stand_ins / "playwright").mkdir(parents=True)
        (self.stand_ins / "tmp").mkdir()
        (self.stand_ins / "playwright" / "__init__.py").write_text("", encoding="utf-8")
        (self.stand_ins / "playwright" / "sync_api.py").write_text(BROWSER, encoding="utf-8")
        (self.stand_ins / "reviewer.py").write_text(REVIEWER, encoding="utf-8")
        self.browser, self.scores, self.before_the_look, self.said = "works", [9], None, []

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        name = Path(argv[1]).name
        if name not in ("pictures.py", "visual_repair.py"):
            return super()._child(argv, environment, folder, input_text, timeout_seconds)
        if name == "pictures.py" and self.browser == "says done and draws nothing":
            return self._answer(0)
        if name == "visual_repair.py" and self.before_the_look:
            self.before_the_look()
        answer = stand_ins._real_child(argv, {
            **environment, "PYTHONPATH": str(self.stand_ins), "PYTHONDONTWRITEBYTECODE": "1",
            "TMPDIR": str(self.stand_ins / "tmp"), "TEST_BROWSER": self.browser, "TEST_SCORES": json.dumps(self.scores),
            "TEST_SCRIPTS": str(SKILL71 / "scripts"),
            "SKILL71_REVIEWER_CMD": f"{shlex.quote(sys.executable)} {shlex.quote(str(self.stand_ins / 'reviewer.py'))} {{stage}} {{round}}",
        }, folder, input_text, timeout_seconds)
        self.said.append(f"{name}: exit {answer['exit_code']}: {answer['output']}{answer['error_output']}")
        return answer


@unittest.skipUnless(Image, "Pillow is not installed here; Skill 71's look cuts its pictures with it")
class TestTheRealLookOfOnePageRevision(unittest.TestCase):
    def setUp(self):
        self.r = rig.Rig(self, host_class=RealLookHost)
        self.run_dir = Path(self.r.host.run_folder(rig.CLIENT, rig.RUN))
        self.keep("intake.json", json.dumps({"design_system": 2, "page_kind": "opt_in",
                                             "brand_file": "private/brand.json"}))  # as page.build leaves it

    def keep(self, rel, text):
        self.r.host.keep_file(rig.CLIENT, rig.RUN, rel, text.encode("utf-8"))

    def seed_a_page_with_a_popup_form(self):
        html = rig.FIXTURE_HTML.replace("</body>", '<div class="sl-popup-overlay" hidden><form></form></div></body>')
        rig.seed_page(self, self.r.host, self.r.store, html=html, revision=2)

    def look(self, revision=1):
        command = rig.fresh_command("page.check")
        command["inputs"].update(look_only=True, revision=revision)
        result = self.r.adapter.handle(command)
        records.check("result", result)
        return result

    def passes(self, result):
        said = "\n".join([result["message"], *map(str, (result["details"] or {}).get("failing_lines", [])), *self.r.host.said])
        self.assertEqual("done", result["state"], said)
        self.assertTrue(result["details"]["passed"], said)
        self.assertEqual("passed", result["details"]["look_receipt"]["status"])

    def refused(self, result, code, *said):
        """No pass and no receipt anybody could take for one."""
        self.assertEqual(("failed", code), (result["state"], result["failure_code"]), result["message"])
        self.assertEqual({}, result["details"])
        for words in said:
            self.assertIn(words, result["message"])

    def look_dir(self, revision=1):
        return self.run_dir / f"solo/A/r{revision}-look-only"

    def packet(self, revision=1):
        return json.loads((self.look_dir(revision) / LOOK / "packet.json").read_text(encoding="utf-8"))

    def shown(self, revision=1):
        """{role: (width, height, colour)} of the whole-page pictures and open forms in the packet."""
        found = {}
        for item in self.packet(revision)["pictures"]:
            if item["role"] in ("full-390", "full-1440", "form-390", "form-1440"):
                with Image.open(self.look_dir(revision) / item["path"]) as im:
                    found[item["role"]] = (*im.size, im.convert("RGB").getpixel((0, 0)))
        return found

    @staticmethod
    def colour(html):
        return tuple(hashlib.sha256(html.encode("utf-8")).digest()[:3])

    # ---- F22FU2-A2 ------------------------------------------------------------------------------------

    def test_a2_the_real_look_accepts_the_packet_and_passes_when_the_receipts_pass(self):
        result = self.look()
        self.passes(result)
        page = self.colour(rig.FIXTURE_HTML)
        # page.build's pictures: each page on a screen of its own height (the stand-in adds 100)
        self.assertEqual({"full-390": (390, 944, page), "full-1440": (1440, 1000, page)}, self.shown())
        self.assertEqual("ufa-skill71-command-1", self.packet()["builder_session"])
        receipt = result["details"]["look_receipt"]
        self.assertEqual((1, [], []), (receipt["round"], receipt["failing_lines"], receipt["automatic_fails"]))
        self.assertEqual(hashlib.sha256((Path(self.r.workspace) / receipt["file"]).read_bytes()).hexdigest(), receipt["sha256"])

    def test_a2_no_passing_receipt_no_pass(self):
        for scores, status, line in (([7], "blocked", "type is 7"), ([], "no_sight", "the look is no_sight")):
            with self.subTest(status=status):
                self.r.host.scores = scores
                details = self.look()["details"]
                self.assertEqual((False, status), (details["passed"], details["look_receipt"]["status"]))
                self.assertTrue(any(line in text for text in details["failing_lines"]), details["failing_lines"])

    def test_a2_a_page_of_a_run_in_which_skill_71_built_nothing_is_looked_at_too(self):
        self.keep("intake.json", '{"brand_file": "private/brand.json"}')  # the client's brand is all this run was told (F22FU7)
        self.passes(self.look())

    def test_a2_the_open_form_and_the_ad_match_brief_come_with_it_as_for_a_built_page(self):
        self.seed_a_page_with_a_popup_form()
        brief = rig.fresh_command("page.build")["inputs"]["ad_match_brief"]
        self.keep("page/solo/ad-match.json", json.dumps(brief))
        self.passes(self.look(2))
        self.assertEqual({"full-390", "full-1440", "form-390", "form-1440"}, set(self.shown(2)))
        self.assertEqual(brief, self.packet(2)["ad_match"])
        self.assertIn("ad_match", self.packet(2)["lines_to_score"])

    # ---- F22FU2-A3 ------------------------------------------------------------------------------------

    def test_a3_a_changed_page_is_pictured_again_and_the_old_pictures_are_not_used(self):
        self.passes(self.look(1))
        changed = rig.FIXTURE_HTML.replace("Start today", "Begin today")
        rig.seed_page(self, self.r.host, self.r.store, html=changed, revision=2)
        self.passes(self.look(2))
        self.assertEqual({self.colour(changed)}, {colour for *_, colour in self.shown(2).values()})
        self.assertEqual({self.colour(rig.FIXTURE_HTML)}, {colour for *_, colour in self.shown(1).values()})
        for browser in ("missing", "says done and draws nothing"):
            self.passes(self.look(1))
            self.r.host.browser = browser  # the pictures and the passed look of revision 1 still lie there
            self.refused(self.look(1), "unavailable", "could not be made on this machine")
            self.r.host.browser = "works"

    def test_a3_no_way_to_make_pictures_is_said_in_plain_words_and_nobody_is_asked_to_look(self):
        self.r.host.browser = "missing"
        self.refused(self.look(), "unavailable", "the phone and desktop pictures of this page revision could not be made on this machine",
                     "nobody looked at it", "there is no browser on this machine")
        self.seed_a_page_with_a_popup_form()
        self.r.host.browser = "cannot open the form"
        self.refused(self.look(2), "unavailable", "could not picture open-form.html", "the form cannot be pictured")
        self.assertEqual([], self.r.called("visual_repair.py"))

    def test_a3_a_page_that_changed_after_it_was_pictured_is_refused(self):
        for name, change in (("the page", lambda: setattr(self.r.host, "browser", "another page lands")),
                             ("the stored file", lambda: setattr(self.r.host, "before_the_look",
                                                                 lambda: self.keep("solo/A/r1.html", "<p>another page</p>")))):
            with self.subTest(name):
                self.setUp()
                change()
                self.refused(self.look(), "check_failed", "not pictures of this page revision")

    def test_a3_a_picture_of_another_page_is_refused(self):
        self.r.host.before_the_look = lambda: Image.new("RGB", (390, 944), "white").save(
            self.look_dir() / "render/full-390/390.png")
        self.refused(self.look(), "check_failed", "not pictures of this page revision")

    def test_a3_a_pass_in_a_later_round_on_the_same_pictures_is_not_a_pass(self):
        self.r.host.scores = [7, 9]
        details = self.look()["details"]
        self.assertEqual((False, "failed", 1), (details["passed"], details["look_receipt"]["status"], details["look_receipt"]["round"]))
        self.assertTrue(any("type is 7" in line for line in details["failing_lines"]), details["failing_lines"])

    # ---- F22FU2-A4 ------------------------------------------------------------------------------------

    def test_a4_the_run_folder_of_the_landing_page_is_left_as_it_was(self):
        self.keep("responsive-html/paste-ready.html", rig.FIXTURE_HTML)
        before = {path: path.read_bytes() for path in self.run_dir.rglob("*") if path.is_file()}
        self.r.host.scores = [7]  # three failed rounds: Skill 71's loop looks for something to repair
        self.assertFalse(self.look()["details"]["passed"])
        after = {path: path.read_bytes() for path in self.run_dir.rglob("*")
                 if path.is_file() and self.look_dir() not in path.parents}
        after.pop(self.run_dir / "responsive-html/index.html")  # page.check itself puts the checked revision here
        self.assertEqual(before, after)


class TestTheOtherLooksStayAsTheyWere(unittest.TestCase):
    def test_a4_the_look_at_a_page_skill_71_built_is_asked_for_as_before(self):
        r = rig.Rig(self)
        run_dir = r.host.run_folder(rig.CLIENT, rig.RUN)
        r.host.keep_file(rig.CLIENT, rig.RUN, "page/solo/version-b-changes.json",
                         b'{"form_headline": "Save your place."}')
        for action in ("page.build", "page.build_version_b", "page.check"):
            self.assertEqual("done", r.adapter.handle(rig.fresh_command(action))["state"])
        script = str(r.skill_dir / "scripts" / "visual_repair.py")
        # F22FU3-A4: page.build names its builder session as the look-only look does; the other two looks are unchanged.
        self.assertEqual([[sys.executable, script, run_dir, "--builder-session", "ufa-skill71-command-1"],
                          [sys.executable, script, run_dir], [sys.executable, script, run_dir]],
                         r.called("visual_repair.py"))
        self.assertEqual([], r.called("pictures.py"))


@unittest.skipUnless(Image, "Pillow is not installed here; Skill 71's look cuts its pictures with it")
class TestPageBuildReachesTheRealLook(unittest.TestCase):
    """F22FU3-A4: page.build's look is the real responsive-html look, and it is handed a builder session."""

    def test_a4_the_real_look_accepts_the_packet_of_a_page_page_build_built(self):
        html = rig.FIXTURE_HTML.replace("</body>", '<div class="sl-popup-overlay" hidden><form></form></div></body>')
        r = rig.Rig(self, host_class=RealLookHost, html=html)
        run_dir = Path(r.host.run_folder(rig.CLIENT, rig.RUN))
        r.host.keep_file(rig.CLIENT, rig.RUN, "conversion-plan.json",
                         json.dumps({"schema": "TEST-ONLY plan"}).encode("utf-8"))
        result = r.adapter.handle(rig.fresh_command("page.build"))
        records.check("result", result)
        said = result["message"] + "\n" + "\n".join(r.host.said)
        packet_path = run_dir / "private/visual-check/responsive-html/packet.json"
        self.assertTrue(packet_path.is_file(), said)
        packet = json.loads(packet_path.read_text(encoding="utf-8"))
        self.assertEqual("ufa-skill71-command-1", packet["builder_session"], said)
        self.assertEqual("done", result["state"], said)
        self.assertEqual("passed", result["details"]["look_receipt"]["status"], said)


if __name__ == "__main__":
    unittest.main()
