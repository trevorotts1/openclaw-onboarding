"""F22FU1-A2/A3: page.check with look_only against the REAL Skill 71 look scripts.

The host really runs Skill 71's visual_repair.py and visual_check.py as child processes. The only
stand-ins are the browser (render_page.py is replaced by small stand-in pictures written at the
asked widths) and the reviewer (a small script that takes the sight test and writes the two
review receipts through Skill 71's own write_review.py). The measured page checks keep the F22
rig's stand-in answers, as before.
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.core.contracts import records  # noqa: E402

SKILL71 = Path(__file__).resolve().parents[3] / "71-blackceo-signature-page"
SESSION_VARS = ("OPENCLAW_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID")
NOTE = "section 1 of the page is clear, tidy and easy to read at a glance"

REVIEWER_SOURCE = '''
import json
import os
import subprocess
import sys
from pathlib import Path

run_dir = Path(sys.argv[1])
stage = sys.argv[2]
session = sys.argv[3]
round_no = sys.argv[4]
score = float(sys.argv[5])
skill = Path("__SKILL71_ROOT__")
packet = json.loads((run_dir / "private" / "visual-check" / stage / "packet.json").read_text(encoding="utf-8"))
letters = json.loads((skill / "assets" / "visual-standards" / "sight-test" / "letters.json").read_text(encoding="utf-8"))
from PIL import Image
im = Image.open(run_dir / packet["sight_test"]["path"]).convert("L")
cell = 18
glyph = next(iter(letters.values()))
word = ""
for i in range(6):
    grid = []
    for y in range(len(glyph)):
        row = ""
        for x in range(len(glyph[0])):
            px = im.getpixel(((2 + 6 * i + x) * cell + cell // 2, (2 + y) * cell + cell // 2))
            row += "1" if px < 128 else "0"
        grid.append(row)
    word += next((k for k, v in letters.items() if list(v) == grid), "?")
env = dict(os.environ)
env["OPENCLAW_SESSION_ID"] = session
r = subprocess.run([sys.executable, str(skill / "scripts" / "visual_check.py"), "sight-test",
                    str(run_dir), "--look-only", "--word", word], cwd=str(run_dir), env=env,
                   text=True, capture_output=True)
assert r.returncode == 0, r.stdout + r.stderr
scores = {line: {"score": score, "note": "__NOTE__"} for line in packet["lines_to_score"]}
for item in ("visual-check-1", "visual-check-2"):
    r = subprocess.run([sys.executable, str(skill / "scripts" / "write_review.py"), str(run_dir), stage, item,
                        "--artifact", "private/visual-check/" + stage + "/packet.json",
                        "--author-session", packet["builder_session"], "--scores", json.dumps(scores),
                        "--verdict", "pass", "--performed-check", "opened every picture and scored every line",
                        "--next-current-artifact", "the look result"],
                       cwd=str(run_dir), env=env, text=True, capture_output=True)
    assert r.returncode == 0, r.stdout + r.stderr
'''


class RealLookHost(rig.ScriptedSkill71Host):
    """Runs Skill 71's real look scripts; stands in for the browser and the measured checks."""

    def __init__(self, *args, **kw):
        self.reviewer_cmd = ""
        super().__init__(*args, **kw)

    def _render(self, argv):
        from PIL import Image
        out = Path(argv[argv.index("--out") + 1])
        out.mkdir(parents=True, exist_ok=True)
        for width in argv[argv.index("--widths") + 1].split(","):
            width = width.strip()
            Image.new("RGB", (int(width), 120), "white").save(out / f"{width}.png")
        return {"exit_code": 0, "output": "RENDER OK", "error_output": "", "timed_out": False}

    def run_child(self, argv, *, settings=(), optional_settings=(), environment=None, folder=None,
                  input_text=None, timeout_seconds=600):
        self.children.append({"argv": list(argv), "settings": []})
        name = Path(argv[1]).name if len(argv) > 1 else ""
        if name == "render_page.py":
            return self._render(list(argv))
        if name in ("validate_page.py", "validate_design.py", "conversion_check.py"):
            return {"exit_code": 0, "output": "PASS", "error_output": "", "timed_out": False}
        env = {k: v for k, v in os.environ.items() if k not in SESSION_VARS}
        env.update(environment or {})
        env["SKILL71_REVIEWER_CMD"] = self.reviewer_cmd
        try:
            done = subprocess.run(list(argv), cwd=folder, env=env, input=input_text, text=True,
                                  capture_output=True, timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}
        return {"exit_code": done.returncode, "output": done.stdout, "error_output": done.stderr,
                "timed_out": False}


def real_rig(case, score=9):
    case.assertTrue((SKILL71 / "scripts" / "visual_check.py").is_file(), SKILL71)
    r = rig.Rig(case, host_class=RealLookHost)
    r.host.skills[71] = str(SKILL71)
    reviewer = Path(r.workspace) / "reviewer.py"
    reviewer.write_text(REVIEWER_SOURCE.replace("__SKILL71_ROOT__", str(SKILL71)).replace("__NOTE__", NOTE),
                        encoding="utf-8")
    r.host.reviewer_cmd = f"'{sys.executable}' '{reviewer}' {{run_dir}} {{stage}} {{session}} {{round}} {score}"
    run_dir = Path(r.host.run_folder(rig.CLIENT, rig.RUN))
    receipts = run_dir / "private" / "receipts"
    receipts.mkdir(parents=True, exist_ok=True)
    (receipts / "responsive-html.json").write_text(json.dumps({"author_session": "builder-seed-1"}),
                                                    encoding="utf-8")
    (run_dir / "intake.json").write_text(json.dumps({"design_system": 2}), encoding="utf-8")
    return r


def page_check(r, **changes):
    command = rig.fresh_command("page.check")
    command["inputs"].update(changes)
    return r.adapter.handle(command)


class TestRealLookOnly(unittest.TestCase):
    def test_the_real_look_passes_only_when_the_reviewers_receipt_passes(self):
        r = real_rig(self, score=9)
        result = page_check(r, look_only=True)
        self.assertEqual("done", result["state"], result["message"])
        self.assertTrue(result["details"]["passed"], result["details"]["failing_lines"])
        self.assertEqual("passed", result["details"]["look_receipt"]["status"])
        records.check_shape("look_receipt", result["details"]["look_receipt"])
        argv = r.called("visual_repair.py")[0]
        self.assertIn("--look-only", argv)
        self.assertIn("--picture", argv)
        self.assertTrue(any(a.startswith("full-390=") for a in argv), argv)
        self.assertTrue(any(a.startswith("full-1440=") for a in argv), argv)
        render = r.called("render_page.py")
        self.assertEqual(2, len(render))

    def test_a_low_scoring_reviewer_never_passes(self):
        r = real_rig(self, score=5)
        result = page_check(r, look_only=True)
        self.assertEqual("done", result["state"], result["message"])
        self.assertFalse(result["details"]["passed"])
        self.assertNotEqual("passed", (result["details"]["look_receipt"] or {}).get("status"))
        self.assertTrue(result["details"]["failing_lines"])


class TestLookOnlyPictures(unittest.TestCase):
    """A3, on the scripted rig: the pictures are made fresh from the checked revision, or not at all."""

    def test_no_way_to_make_pictures_is_plain_and_never_a_pass(self):
        r = rig.Rig(self, check_failures={"render_page.py": (2, "ERROR: Playwright unavailable")})
        result = page_check(r, look_only=True)
        self.assertEqual("done", result["state"], result["message"])
        self.assertFalse(result["details"]["passed"])
        self.assertIsNone(result["details"]["look_receipt"])
        self.assertTrue(any("could not picture the page at 390 px" in line and "no look was taken" in line
                            for line in result["details"]["failing_lines"]), result["details"]["failing_lines"])
        self.assertEqual([], r.called("visual_repair.py"))

    def test_a_render_that_writes_no_picture_is_plain_and_never_a_pass(self):
        r = rig.Rig(self, check_failures={"render_page.py": (0, "RENDER OK")})
        result = page_check(r, look_only=True)
        self.assertFalse(result["details"]["passed"])
        self.assertTrue(any("made no 390 px picture" in line for line in result["details"]["failing_lines"]),
                        result["details"]["failing_lines"])
        self.assertEqual([], r.called("visual_repair.py"))

    def test_pictures_are_made_fresh_from_the_checked_revision(self):
        r = rig.Rig(self)
        changed = rig.FIXTURE_HTML.replace("Start today", "Begin today")
        rig.seed_page(self, r.host, r.store, html=changed, revision=2)
        picture = Path(r.workspace) / "runs/client-a/run-a/look-only-render/full-390/390.png"
        self.assertTrue(page_check(r, look_only=True)["details"]["passed"])
        first = picture.read_bytes()
        self.assertTrue(page_check(r, look_only=True, revision=2)["details"]["passed"])
        self.assertNotEqual(first, picture.read_bytes())
        for argv in r.called("render_page.py"):
            self.assertTrue(argv[2].endswith("responsive-html/index.html"), argv)
        argv = r.called("visual_repair.py")[-1]
        self.assertIn("full-390=look-only-render/full-390/390.png", argv)
        self.assertIn("full-1440=look-only-render/full-1440/1440.png", argv)


if __name__ == "__main__":
    unittest.main()
